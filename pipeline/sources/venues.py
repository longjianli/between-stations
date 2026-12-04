"""Top-venue machine learning papers for the llm pool (bucket "venue_paper").

conference_papers   NeurIPS / ICML / ICLR 2020-2026: a few seeded conference-years, papers drawn from the
                    conference's own orals-posters JSON with oral > spotlight > poster weights.
influential_papers  highly cited NeurIPS / ICML / ICLR, COLT / ALT and JMLR papers (OpenAlex native random samples).

The reader's rule: every candidate has a route to the FULL paper (a venue PDF, an arXiv id or an open-access PDF)
and an abstract of at least MIN_ABSTRACT_CHARS; any other paper is skipped. Only structured data is read: the
virtual-site JSON and the OpenAlex and arXiv APIs; no HTML page is parsed. Venue PDF links are derived from URL
patterns that were checked live (the VENUE LINKS constants). OpenReview is never used: it answers bots with 403.

Each call runs in a worker thread with a hard cap of CALL_SECONDS: a request stuck in retries cannot hold the run;
the call then returns the candidates found so far.
"""
from __future__ import annotations

import difflib
import random
import re
import threading
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Iterator, NamedTuple

from ..http import get_json, safe
from ..models import Candidate
from ..util import arxiv_from_doi, clean_ws, log, norm_arxiv, norm_doi, norm_url, strip_tags, title_key, today_et
from . import arxiv as arxiv_api
from . import openalex
from .openreview import forum_id


class Venue(NamedTuple):
    short: str
    name: str
    openalex_id: str
    links: str                      # the kind of venue link that belongs to it (see venue_link)


class Stratum(NamedTuple):
    key: str
    venues: tuple[str, ...]         # keys of VENUES
    filter: str                     # extra OpenAlex filter
    k: int                          # papers kept per call


# =========================================================================== constants

TOPIC, BUCKET = "llm", "venue_paper"
CALL_SECONDS = 85                   # hard cap per call (the caller's budget is about 90 s)
CONF_SALT, INFLUENTIAL_SALT = 0x5EED_C0F5, 0x1F1E_17A1    # random.Random(seed ^ salt): this module's own streams

# --- conference-years: the virtual sites' orals-posters JSON (structured, 1.9-27 MB each)
CONFERENCES = {"neurips": "NeurIPS", "icml": "ICML", "iclr": "ICLR"}
CONFERENCE_YEARS = tuple(range(2020, 2027))               # 2018 / 2019 have no such file (404)
VIRTUAL_JSON = "https://{conf}.cc/static/virtual/data/{conf}-{year}-orals-posters.json"
VIRTUAL_PAGE = "https://{conf}.cc{path}"                  # path = item["virtualsite_url"], /virtual/2025/poster/121923
JSON_MAX_BYTES = 40 * 1024 * 1024
JSON_TIMEOUT = 30                                         # seconds per connect / read
TIER_WEIGHTS = {"oral": 0.5, "spotlight": 0.3, "poster": 0.2}   # renormalized over the tiers a file has
TIER_RANK = {"poster": 0, "spotlight": 1, "oral": 2}
TIER_NAMES = {"oral": "Oral", "spotlight": "Spotlight", "poster": "Poster"}
ATTEMPTS_PER_PAPER = 3              # at most 3 x per_conf sampled papers are resolved per conference-year
ROUND_MIN = 2                       # papers resolved per round; a round makes at most one arXiv query per ARXIV_BATCH
NOT_A_PAPER = re.compile(r"blog|bridging the future", re.I)   # event_type / sourceurl: ICLR blog posts, outreach posters
SESSION_PATH = "/session/"          # NeurIPS 2022 "Lightning Talks" items are sessions, not papers
CONFERENCE_LINKS = {"neurips": ("neurips", "jmlr"), "icml": ("pmlr", "jmlr"), "iclr": ("iclr", "jmlr")}

# --- resolving a sampled paper: OpenAlex title search, then arXiv for what is still missing
MIN_ABSTRACT_CHARS = 200
TITLE_SIMILARITY = 0.92             # normalized titles must be equal or this similar (difflib ratio)
OPENALEX_SELECT = openalex.SELECT + ",ids"
OPENALEX_MATCHES = 5                # results per title search
ARXIV_BATCH = 8                     # titles per arXiv query: ti:"..." OR ti:"..."
DEAD_HOSTS = ("openreview.net",)    # 403 "Challenge verification required"

# --- influential papers: OpenAlex sources (ids checked live) and strata
VENUES = {
    "neurips": Venue("NeurIPS", "Conference on Neural Information Processing Systems", "S4363606243", "neurips"),
    "icml": Venue("ICML", "International Conference on Machine Learning", "S4306419644", "pmlr"),
    "iclr": Venue("ICLR", "International Conference on Learning Representations", "S4306419637", "iclr"),
    "colt": Venue("COLT", "Conference on Learning Theory", "S4306418075", "pmlr"),
    "alt": Venue("ALT", "Algorithmic Learning Theory", "S4306417654", "pmlr"),
    "jmlr": Venue("JMLR", "Journal of Machine Learning Research", "S118988714", "jmlr"),
}
STRATA = (
    Stratum("neurips-icml-iclr", ("neurips", "icml", "iclr"), "publication_year:<2020,cited_by_count:>300", 3),
    Stratum("colt-alt", ("colt", "alt"), "cited_by_count:>80", 2),
    Stratum("jmlr", ("jmlr",), "cited_by_count:>150", 2),
)
OVERSAMPLE = 3                      # sample 3 x k works, keep the first k with a full-text route and an abstract
# The PMLR source (S4363608721) is not sampled: checked live (2026-12), none of its 64 works cited > 80 is in a COLT
# or ALT volume (it holds workshops and MLHC/CoRL-like proceedings; COLT and ALT have their own sources above).
# locations.source.id, not primary_location: many conference papers have arXiv as primary location in OpenAlex.
ICLR_WORKSHOP = re.compile(r"/iclr\d{4}w\.html", re.I)    # dblp marks ICLR workshop-track papers
JMLR_FIRST_YEAR = 2000              # JMLR volume N is the year 1999 + N
# OpenAlex also files some papers under a venue they did not appear at (seen live: an ICML 2013 paper with a JMLR
# location, a JAIR article with a COLT one). The venue's own link decides: a work whose venue links are all other
# venues' links, or that has no venue link and a journal or conference outside the stratum as primary location, is
# skipped. A paper with a conference and a journal version keeps the venue whose link it has.
OTHER_VENUE_TYPES = ("journal", "conference")       # OpenAlex source types of a primary location that is a venue

# --- VENUE LINKS: page -> PDF patterns, each checked live (2026-12)
# NeurIPS / ICLR proceedings: .../<year>/hash/<h>-Abstract<track>.html -> .../<year>/file/<h>-Paper<track>.pdf
#   (proceedings.neurips.cc paper_files/paper 2016-2024 incl. -Conference / -Datasets_and_Benchmarks[_Track],
#   proceedings.neurips.cc/paper/2016, papers.nips.cc paper/2016 and paper_files/paper/2016, proceedings.iclr.cc 2024-26)
PROCEEDINGS = re.compile(r"^https?://(proceedings\.neurips\.cc|papers\.nips\.cc|proceedings\.iclr\.cc)/+"
                         r"(paper_files/paper|paper)/(\d{4})/(?:hash|file)/([0-9a-f]{32})-(?:Abstract|Paper)"
                         r"((?:-[A-Za-z_]+)?)\.(?:html|pdf)$")
PROCEEDINGS_PAGE = "https://{host}/{path}/{year}/hash/{h}-Abstract{track}.html"
PROCEEDINGS_PDF = "https://{host}/{path}/{year}/file/{h}-Paper{track}.pdf"
NIPS_LEGACY = re.compile(r"^https?://papers\.nips\.cc/paper/(\d+-[\w-]+?)(?:\.pdf)?$")   # + ".pdf" (redirects)
NIPS_LEGACY_PAGE = "https://papers.nips.cc/paper/{slug}"
# PMLR: proceedings.mlr.press/v<N>/<key>.html; the PDF sits in one of three places depending on the volume:
#   v<N>/<key>/<key>.pdf for volumes 65-247 except the GitHub ones (checked: 65, 70, samples of 72-234, 236, 237,
#   239-241, 243, 247; 238, 242 and 244 not checked);
#   raw.githubusercontent.com/mlresearch/v<N>/main/assets/<key>/<key>.pdf for 235, 245, 246 and 248 on;
#   below 65 mostly v<N>/<key>.pdf, but not always (v23, v62): no PDF is derived there (OpenAlex lists it).
PMLR = re.compile(r"^https?://proceedings\.mlr\.press/v(\d+)/([\w-]+?)(?:/\2)?\.(html|pdf)$")
PMLR_GITHUB = re.compile(r"^https?://raw\.githubusercontent\.com/mlresearch/v(\d+)/main/assets/([\w-]+)/\2\.pdf$")
PMLR_PAGE = "https://proceedings.mlr.press/v{vol}/{key}.html"
PMLR_PDF = "https://proceedings.mlr.press/v{vol}/{key}/{key}.pdf"
PMLR_PDF_GITHUB = "https://raw.githubusercontent.com/mlresearch/v{vol}/main/assets/{key}/{key}.pdf"
PMLR_GITHUB_VOLUMES, PMLR_GITHUB_FROM, PMLR_SUBDIR_FROM = frozenset({235, 245, 246}), 248, 65
# JMLR: jmlr.org/papers/v<N>/<key>.html <-> jmlr.org/papers/volume<N>/<key>/<key>.pdf (www. and the
#   jmlr.csail.mit.edu mirror map to the same paths; checked volumes 3, 16, 22, 23)
JMLR = re.compile(r"^https?://(?:www\.)?(?:jmlr\.org|jmlr\.csail\.mit\.edu)/papers/"
                  r"(?:v(\d+)/([\w-]+)\.html|volume(\d+)/([\w-]+)/\4\.pdf)$")
JMLR_PAGE = "https://jmlr.org/papers/v{vol}/{key}.html"
JMLR_PDF = "https://jmlr.org/papers/volume{vol}/{key}/{key}.pdf"
ARXIV_ABS = "https://arxiv.org/abs/{}"
ARXIV_PDF = "https://arxiv.org/pdf/{}"
DOI_URL = "https://doi.org/{}"


# =========================================================================== small pure helpers

def tier_of(decision: str | None, *event_types: str | None) -> str:
    """oral / spotlight / poster of a virtual-site item from its decision and event type(s) (eventtype, event_type).

    oral: an Oral event (Oral, Oral Poster, "{location} Oral Poster", "San Diego Oral"), or a decision saying oral,
          long presentation (ICML 2022), notable-top-5% (ICLR 2023) or outstanding paper (NeurIPS 2023);
    spotlight: a decision saying spotlight or notable-top-25%, or a Spotlight event unless the decision is a short
          presentation (ICML 2022's Spotlight events are its short talks);
    poster: everything else (also files with no tier information: ICML 2020, ICLR 2020)."""
    d = (decision or "").lower()
    ev = " ".join(e for e in event_types if e).lower()
    if re.search(r"\boral\b", ev) or re.search(r"\boral\b|long presentation|notable-top-5%|outstanding paper", d):
        return "oral"
    if re.search(r"spotlight|notable-top-25%", d) or (re.search(r"\bspotlight\b", ev) and "short presentation" not in d):
        return "spotlight"
    return "poster"


def norm_title(title: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKD", title or "").lower())


def same_title(a: str | None, b: str | None) -> bool:
    na, nb = norm_title(a), norm_title(b)
    if not na or not nb:
        return False
    return na == nb or difflib.SequenceMatcher(None, na, nb, autojunk=False).ratio() >= TITLE_SIMILARITY


def _name_tokens(names: list[str]) -> set[str]:
    out: set[str] = set()
    for n in names:
        ascii_name = unicodedata.normalize("NFKD", n or "").encode("ascii", "ignore").decode().lower()
        out |= {t for t in re.findall(r"[a-z]+", ascii_name) if len(t) > 1}
    return out


def authors_agree(a: list[str], b: list[str]) -> bool:
    """Two author lists share at least one name token (true when either list is unknown)."""
    ta, tb = _name_tokens(a), _name_tokens(b)
    return not ta or not tb or bool(ta & tb)


def _query(title: str) -> str:
    """A title as search text: no punctuation (commas end an OpenAlex filter), lower case (no AND/OR/NOT operators)."""
    text = re.sub(r"[^\w\s]", " ", unicodedata.normalize("NFKC", title)).lower()
    return " ".join(text.replace("_", " ").split())[:250]


def _dead(url: str) -> bool:
    return any(h in url for h in DEAD_HOSTS)


def _pmlr_year(key: str) -> int | None:
    """PMLR keys end in the two-digit year: hazan20a, Thrampoulidis15, chen25bx."""
    m = re.search(r"(\d{2})[a-z]{0,2}$", key)
    if not m:
        return None
    year = 2000 + int(m[1])
    return year if year <= today_et().year + 1 else None


@dataclass(frozen=True)
class VenueLink:
    kind: str                       # "neurips" | "iclr" | "pmlr" | "jmlr"
    page: str
    pdf: str | None
    year: int | None                # the venue year the link shows, when it shows one


def venue_link(url: str | None) -> VenueLink | None:
    """The venue page and PDF behind a proceedings / PMLR / JMLR link (page or PDF), or None."""
    u = (url or "").strip()
    m = PROCEEDINGS.match(u)
    if m:
        host, path, year, h, track = m.groups()
        parts = {"host": host, "path": path, "year": year, "h": h, "track": track}
        return VenueLink("iclr" if host == "proceedings.iclr.cc" else "neurips", PROCEEDINGS_PAGE.format(**parts),
                         PROCEEDINGS_PDF.format(**parts), int(year))
    m = NIPS_LEGACY.match(u)
    if m:
        page = NIPS_LEGACY_PAGE.format(slug=m[1])
        return VenueLink("neurips", page, page + ".pdf", None)
    m = PMLR_GITHUB.match(u) or PMLR.match(u)
    if m:
        vol, key = int(m[1]), m[2]
        if vol in PMLR_GITHUB_VOLUMES or vol >= PMLR_GITHUB_FROM:
            pdf = PMLR_PDF_GITHUB.format(vol=vol, key=key)
        elif u.endswith(".pdf"):
            pdf = "https://" + u.split("://", 1)[1]
        elif vol >= PMLR_SUBDIR_FROM:
            pdf = PMLR_PDF.format(vol=vol, key=key)
        else:
            pdf = None
        return VenueLink("pmlr", PMLR_PAGE.format(vol=vol, key=key), pdf, _pmlr_year(key))
    m = JMLR.match(u)
    if m:
        vol, key = (m[1], m[2]) if m[1] else (m[3], m[4])
        return VenueLink("jmlr", JMLR_PAGE.format(vol=vol, key=key), JMLR_PDF.format(vol=vol, key=key),
                         JMLR_FIRST_YEAR - 1 + int(vol))
    return None


def best_link(urls: list[str], kinds: tuple[str, ...]) -> VenueLink | None:
    """The first venue link of one of these kinds that gives a PDF, else the first one (a PMLR page below v65 gives
    none, while a PDF link of the same paper does)."""
    links = [v for v in map(venue_link, urls) if v and v.kind in kinds]
    return next((v for v in links if v.pdf), links[0] if links else None)


def _pdf_list(venue_pdf: str | None, arxiv_id: str | None, oa_pdfs: list[str]) -> list[str]:
    """Full-text routes in order of preference: the venue PDF, the arXiv PDF, open-access copies."""
    out, seen = [], set()
    for u in [venue_pdf, ARXIV_PDF.format(arxiv_id) if arxiv_id else None, *oa_pdfs]:
        key = norm_url(u) if u else None
        if u and key not in seen and not _dead(u):
            seen.add(key)
            out.append(u)
    return out


# --------------------------------------------------------------------------- OpenAlex work fields

def _locations(w: dict) -> list[dict]:
    locs = [w.get("primary_location"), *(w.get("locations") or []), w.get("best_oa_location")]
    return [loc for loc in locs if isinstance(loc, dict)]


def _work_arxiv(w: dict) -> str | None:
    a = arxiv_from_doi(w.get("doi")) or norm_arxiv((w.get("ids") or {}).get("arxiv"))
    if a:
        return a
    for loc in _locations(w):
        for u in (loc.get("landing_page_url"), loc.get("pdf_url")):
            m = re.search(r"arxiv\.org/(?:abs|pdf)/([^?#\s]+)", u or "")
            if m:
                return norm_arxiv(m[1])
    return None


def _work_urls(w: dict) -> list[str]:
    return [u for loc in _locations(w) for u in (loc.get("landing_page_url"), loc.get("pdf_url")) if u]


def _oa_pdfs(w: dict) -> list[str]:
    best = w.get("best_oa_location") or {}
    urls = [loc.get("pdf_url") for loc in _locations(w) if loc is best or loc.get("is_oa")]
    return [u for u in urls if u and "arxiv.org" not in u and not _dead(u)]


# =========================================================================== conference-years

@dataclass
class Paper:
    """One accepted paper of a conference-year file (an oral listed twice is one Paper)."""
    conf: str
    year: int
    title: str
    tier: str
    abstract: str = ""
    authors: list[str] = field(default_factory=list)
    institutions: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)      # paper_url / paper_pdf_url values
    page: str | None = None                             # the virtual-site page


def _clean_abstract(text: str | None) -> str:
    text = text or ""
    if re.search(r"<[A-Za-z/][^>]*>|&#?\w+;", text):
        text = strip_tags(text)
    return clean_ws(text)


def _authors(item: dict) -> tuple[list[str], list[str]]:
    names: list[str] = []
    insts: list[str] = []
    for a in item.get("authors") or []:
        if isinstance(a, str):
            name, inst = a, ""
        elif isinstance(a, dict):
            name, inst = a.get("fullname") or a.get("name") or "", a.get("institution") or ""
        else:
            continue
        name, inst = clean_ws(str(name)), clean_ws(str(inst))
        if name and name not in names:
            names.append(name)
        if inst and inst not in insts:
            insts.append(inst)
    return names, insts


def parse_conference(data: dict | list, conf: str, year: int) -> list[Paper]:
    """The papers of one orals-posters file, one per normalized title with the highest tier any of its events has
    (an oral is listed as an Oral and as a Poster event; links are merged from both)."""
    items = data.get("results") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError("no results list in the virtual-site JSON")
    papers: dict[str, Paper] = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        title = clean_ws(str(it.get("name") or ""))
        vurl = str(it.get("virtualsite_url") or "")
        if not title or SESSION_PATH in vurl:
            continue
        if NOT_A_PAPER.search(f"{it.get('event_type') or ''} {it.get('sourceurl') or ''}"):
            continue
        tier = tier_of(it.get("decision"), it.get("eventtype"), it.get("event_type"))
        authors, insts = _authors(it)
        links = [u for u in (it.get("paper_url"), it.get("paper_pdf_url")) if isinstance(u, str) and u.startswith("http")]
        page = VIRTUAL_PAGE.format(conf=conf, path=vurl) if vurl.startswith("/virtual/") else None
        abstract = _clean_abstract(it.get("abstract"))
        key = norm_title(title) or title.lower()
        p = papers.get(key)
        if p is None:
            papers[key] = Paper(conf, year, title, tier, abstract, authors, insts, links, page)
            continue
        if TIER_RANK[tier] > TIER_RANK[p.tier]:
            p.tier = tier
        if len(abstract) > len(p.abstract):
            p.abstract = abstract
        if len(authors) > len(p.authors):
            p.authors, p.institutions = authors, insts
        p.links += [u for u in links if u not in p.links]
        p.page = p.page or page
    return list(papers.values())


def tier_order(papers: list[Paper], rng: random.Random) -> Iterator[Paper]:
    """Papers without replacement: each draw picks a tier with TIER_WEIGHTS (renormalized over the tiers that are
    left), then a paper uniformly within it."""
    pools = {t: [p for p in papers if p.tier == t] for t in TIER_WEIGHTS}
    pools = {t: ps for t, ps in pools.items() if ps}
    while pools:
        tiers = list(pools)
        tier = rng.choices(tiers, weights=[TIER_WEIGHTS[t] for t in tiers])[0]
        ps = pools[tier]
        p = ps.pop(rng.randrange(len(ps)))
        if not ps:
            del pools[tier]
        yield p


@dataclass
class Found:
    """What OpenAlex knows about a sampled paper (every matching work merged)."""
    arxiv_id: str | None = None
    doi: str | None = None
    openalex_id: str | None = None
    cited_by: int | None = None
    abstract: str = ""
    authors: list[str] = field(default_factory=list)
    institutions: list[str] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)       # landing pages and PDFs of every location
    oa_pdfs: list[str] = field(default_factory=list)

    def add(self, w: dict) -> None:
        self.openalex_id = self.openalex_id or openalex.short_id(w.get("id"))
        doi = norm_doi(w.get("doi"))
        if doi and (not self.doi or (self.doi.startswith("10.48550/") and not doi.startswith("10.48550/"))):
            self.doi = doi
        self.arxiv_id = self.arxiv_id or _work_arxiv(w)
        if w.get("cited_by_count") is not None:
            self.cited_by = max(self.cited_by or 0, int(w["cited_by_count"]))
        abstract = openalex.reconstruct_abstract(w.get("abstract_inverted_index"))
        if len(abstract) > len(self.abstract):
            self.abstract = abstract
        if not self.authors:
            for a in w.get("authorships") or []:
                name = (a.get("author") or {}).get("display_name")
                if name:
                    self.authors.append(name)
                for i in a.get("institutions") or []:
                    if i.get("display_name") and i["display_name"] not in self.institutions:
                        self.institutions.append(i["display_name"])
        self.urls += [u for u in _work_urls(w) if u not in self.urls]
        self.oa_pdfs += [u for u in _oa_pdfs(w) if u not in self.oa_pdfs]


def _openalex_lookup(p: Paper) -> Found:
    found = Found()
    flt = f"title.search:{_query(p.title)},publication_year:{p.year - 1}-{p.year + 1}"
    for w in openalex.works(flt, select=OPENALEX_SELECT, per_page=OPENALEX_MATCHES):
        names = [(a.get("author") or {}).get("display_name") or "" for a in w.get("authorships") or []]
        if same_title(p.title, w.get("display_name")) and authors_agree(p.authors, names):
            found.add(w)
    return found


def _arxiv_lookup(papers: list[Paper]) -> dict[int, dict]:
    """One arXiv query for several titles: {index in papers: arXiv entry}."""
    query = " OR ".join(f'ti:"{_query(p.title)}"' for p in papers)
    entries = arxiv_api.search(query, max_results=min(50, 4 * len(papers)))
    hits = {}
    for i, p in enumerate(papers):
        for e in entries:
            if same_title(p.title, e.get("title")) and authors_agree(p.authors, e.get("authors") or []):
                hits[i] = e
                break
    return hits


def _venue_of_paper(p: Paper, f: Found) -> VenueLink | None:
    return best_link(p.links + f.urls, CONFERENCE_LINKS[p.conf])


def _ready(p: Paper, f: Found) -> bool:
    """A full-text route and an abstract without asking arXiv."""
    link = _venue_of_paper(p, f)
    routes = _pdf_list(link.pdf if link else None, f.arxiv_id, f.oa_pdfs)
    return bool(routes) and max(len(p.abstract), len(f.abstract)) >= MIN_ABSTRACT_CHARS


def _conference_candidate(p: Paper, f: Found, a: dict | None) -> tuple[Candidate | None, str]:
    a = a or {}
    link = _venue_of_paper(p, f)
    arxiv_id = f.arxiv_id or norm_arxiv(a.get("arxiv_id"))
    pdfs = _pdf_list(link.pdf if link else None, arxiv_id, f.oa_pdfs)
    if not pdfs:
        return None, "no full-text route"
    abstract = next((t for t in (p.abstract, f.abstract, a.get("abstract") or "") if len(t) >= MIN_ABSTRACT_CHARS), "")
    if not abstract:
        return None, "no abstract"
    name = CONFERENCES[p.conf]
    doi = f.doi or norm_doi(a.get("doi"))
    url = ((link.page if link else None) or (ARXIV_ABS.format(arxiv_id) if arxiv_id else None)
           or (DOI_URL.format(doi) if doi else None) or p.page or pdfs[0])
    return Candidate(
        topic=TOPIC, bucket=BUCKET, kind="paper", title=p.title, url=url, venue=f"{name} {p.year}",
        venue_short=name, source_key=f"venue:{p.conf}-{p.year}", authors=p.authors or f.authors or list(a.get("authors") or []),
        institutions=(p.institutions or f.institutions)[:6], year=p.year, published=None, abstract=abstract, doi=doi,
        arxiv_id=arxiv_id, openalex_id=f.openalex_id, pdf_url=pdfs[0], pdf_urls=pdfs[1:], cited_by=f.cited_by,
        tier=p.tier, notes=[f"{name} {p.year} · {TIER_NAMES[p.tier]}"],
        openreview_id=next((forum_id(u) for u in p.links + f.urls if forum_id(u)), None),
    ), ""


def _resolve(batch: list[Paper], clock: _Clock) -> list[tuple[Candidate | None, str]]:
    """Candidates for a batch of sampled papers, in batch order (None + the reason for a skipped paper)."""
    found: list[Found] = []
    for p in batch:
        f = None
        if not clock.expired():
            f = safe(f"venues: OpenAlex title search {p.conf}-{p.year}", _openalex_lookup, p, default=None)
        found.append(f or Found())
    missing = [i for i, p in enumerate(batch) if not _ready(p, found[i])]
    arx: dict[int, dict] = {}
    for start in range(0, len(missing), ARXIV_BATCH):
        if clock.expired():
            break
        chunk = missing[start:start + ARXIV_BATCH]
        hits = safe("venues: arXiv title search", _arxiv_lookup, [batch[i] for i in chunk], default={}) or {}
        arx.update({chunk[j]: e for j, e in hits.items()})
    return [_conference_candidate(p, found[i], arx.get(i)) for i, p in enumerate(batch)]


def _conference_year(conf: str, year: int, sub_seed: int, per_conf: int, history_keys: set[str], seen: set[str],
                     out: list[Candidate], clock: _Clock, stats: Counter) -> bool:
    started = time.monotonic()
    data = get_json(VIRTUAL_JSON.format(conf=conf, year=year), max_bytes=JSON_MAX_BYTES, timeout=JSON_TIMEOUT)
    papers = parse_conference(data, conf, year)
    if not papers:
        raise ValueError("the file lists no papers")
    order = tier_order(papers, random.Random(sub_seed))
    kept = attempts = 0
    max_attempts = ATTEMPTS_PER_PAPER * per_conf
    while kept < per_conf and attempts < max_attempts and not clock.expired():
        size = min(max(per_conf - kept, ROUND_MIN), max_attempts - attempts)
        batch: list[Paper] = []
        for p in order:
            tk = title_key(p.title)
            if tk and tk in history_keys:
                stats["already published"] += 1
                continue
            if tk and tk in seen:
                continue
            batch.append(p)
            if len(batch) == size:
                break
        if not batch:
            break                                   # the whole file has been tried
        attempts += len(batch)
        for c, why in _resolve(batch, clock):
            if c is None:
                stats[why] += 1
                continue
            keys = c.keys()
            if keys & history_keys:
                stats["already published"] += 1
            elif kept < per_conf and not keys & seen:
                seen.update(keys)
                out.append(c)
                kept += 1
    stats["sampled"] += attempts
    stats["kept"] += kept
    tiers = Counter(p.tier for p in papers)
    log.info("venues %s-%d: %d of %d sampled papers kept (%d papers: %s) in %.1fs", conf, year, kept, attempts,
             len(papers), ", ".join(f"{tiers[t]} {t}" for t in TIER_WEIGHTS if tiers[t]), time.monotonic() - started)
    return True


# =========================================================================== influential papers

def _venue_of_work(w: dict, keys: tuple[str, ...], urls: list[str]) -> tuple[str | None, bool, str]:
    """(venue key, whether it is the primary location, why not) of a work of a stratum: the first of the stratum's
    venues among its locations whose kind of venue link the work has, else the first one at all, unless the work
    looks like another venue's paper (see OTHER_VENUE_TYPES)."""
    ids = {VENUES[k].openalex_id: k for k in keys}
    found: dict[str, bool] = {}
    for i, loc in enumerate([w.get("primary_location") or {}, *(w.get("locations") or [])]):
        vkey = ids.get(openalex.short_id(((loc or {}).get("source") or {}).get("id")))
        if vkey and vkey not in found:
            found[vkey] = i == 0
    if not found:
        return None, False, "venue not among its locations"
    kinds = {v.kind for v in map(venue_link, urls) if v}
    vkey = next((k for k in found if VENUES[k].links in kinds), None)
    if vkey:
        return vkey, found[vkey], ""
    primary = (w.get("primary_location") or {}).get("source") or {}
    if kinds or (openalex.short_id(primary.get("id")) not in ids and primary.get("type") in OTHER_VENUE_TYPES):
        return None, False, "another venue's paper"
    vkey = next(iter(found))
    return vkey, found[vkey], ""


def influential_candidate(w: dict, keys: tuple[str, ...]) -> tuple[Candidate | None, str]:
    """A candidate from an OpenAlex work of a stratum, with the real venue (never "PMLR" or "arXiv")."""
    c = openalex.work_to_candidate(w, TOPIC, BUCKET, "venue:influential")
    if c is None:
        return None, "not a research paper"
    urls = _work_urls(w)
    vkey, primary, why = _venue_of_work(w, keys, urls)
    if vkey is None:
        return None, why
    venue = VENUES[vkey]
    if vkey == "iclr" and any(ICLR_WORKSHOP.search(u) for u in urls):
        return None, "workshop paper"
    link = best_link(urls, (venue.links,))
    arxiv_id = c.arxiv_id or _work_arxiv(w)
    oa = [u for u in [c.pdf_url, *c.pdf_urls] if u and "arxiv.org" not in u]
    pdfs = _pdf_list(link.pdf if link else None, arxiv_id, oa)
    if not pdfs:
        return None, "no full-text route"
    if len(c.abstract) < MIN_ABSTRACT_CHARS:
        return None, "no abstract"
    year = (link.year if link else None) or (w.get("publication_year") if primary else None)
    label = f"{venue.short} {year}" if year else venue.short
    c.venue = venue.name if vkey == "jmlr" else label
    c.venue_short = venue.short
    c.source_key = f"venue:influential-{vkey}"
    c.openreview_id = next((forum_id(u) for u in [c.url, c.oa_url, *urls] if forum_id(u)), None)
    c.url = link.page if link else (ARXIV_ABS.format(arxiv_id) if arxiv_id else c.url)
    if _dead(c.url):                # an OpenReview page (no venue page, arXiv id or DOI): the PDF instead
        c.url = pdfs[0]
    if c.oa_url and _dead(c.oa_url):
        c.oa_url = None
    c.arxiv_id = arxiv_id
    c.pdf_url, c.pdf_urls = pdfs[0], pdfs[1:]
    c.year = year or c.year
    c.published = c.published if c.published and c.year and c.published[:4] == str(c.year) else None
    c.tier = None
    c.notes = [label, f"高被引（OpenAlex 被引 {c.cited_by or 0}）"]
    return c, ""


def _stratum(st: Stratum, oa_seed: int, history_keys: set[str], seen: set[str], out: list[Candidate],
             stats: Counter) -> bool:
    n = OVERSAMPLE * st.k
    ids = "|".join(VENUES[v].openalex_id for v in st.venues)
    flt = f"locations.source.id:{ids},has_abstract:true,is_paratext:false,is_retracted:false,{st.filter}"
    works = openalex.works(flt, select=OPENALEX_SELECT, sample=n, seed=oa_seed, per_page=n)
    kept, looked = 0, 0
    for w in works:
        if kept >= st.k:
            break
        looked += 1
        c, why = influential_candidate(w, st.venues)
        if c is None:
            stats[why] += 1
            continue
        keys = c.keys()
        if keys & history_keys:
            stats["already published"] += 1
        elif not keys & seen:
            seen.update(keys)
            out.append(c)
            kept += 1
    stats["sampled"] += looked
    stats["kept"] += kept
    log.info("venues influential %s: %d of %d looked-at works kept (%d sampled)", st.key, kept, looked, len(works))
    return True


# =========================================================================== running with a hard time cap

@dataclass
class _Clock:
    end: float

    def left(self) -> float:
        return self.end - time.monotonic()

    def expired(self) -> bool:
        return self.left() <= 0

    def share(self, parts: int) -> _Clock:
        """A clock for one of `parts` steps that share the time left."""
        return _Clock(time.monotonic() + max(0.0, self.left()) / max(1, parts))


def _run_capped(label: str, seconds: float, work: Callable[[list[Candidate], _Clock], None]) -> list[Candidate]:
    """Run work(out, clock) in a daemon thread; return what it has put in `out` when it finishes or when the time is
    up (a request stuck in its retries is left behind; the worker stops at its next clock check)."""
    out: list[Candidate] = []
    clock = _Clock(time.monotonic() + seconds)

    def run() -> None:
        try:
            work(out, clock)
        except Exception as e:      # a source never raises into the run
            log.warning("[%s] failed: %s: %s", label, type(e).__name__, str(e)[:300])

    worker = threading.Thread(target=run, name=label, daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        log.warning("[%s] still busy after %.0fs: returning the %d candidates found so far", label, seconds, len(out))
    return list(out)


def _skips(stats: Counter) -> str:
    reasons = {k: v for k, v in stats.items() if k not in ("sampled", "kept")}
    return ", ".join(f"{v} {k}" for k, v in sorted(reasons.items())) or "none"


# =========================================================================== public

def conference_papers(seed: int, history_keys: set[str], n_confs: int = 2, per_conf: int = 4) -> list[Candidate]:
    """Up to per_conf papers from each of n_confs seeded NeurIPS / ICML / ICLR conference-years (2020-2026), drawn
    oral 0.5 / spotlight 0.3 / poster 0.2, each with a full-text route and an abstract. Deterministic per seed
    (given the same network answers); one failing conference-year is logged and skipped."""
    history_keys = history_keys or set()
    rng = random.Random(seed ^ CONF_SALT)
    combos = [(conf, year) for conf in CONFERENCES for year in CONFERENCE_YEARS]
    chosen = rng.sample(combos, min(max(n_confs, 0), len(combos)))
    plans = [(conf, year, rng.getrandbits(64)) for conf, year in chosen]
    if per_conf <= 0 or not plans:
        return []
    stats: Counter = Counter()
    failed: list[str] = []

    def work(out: list[Candidate], clock: _Clock) -> None:
        seen: set[str] = set()
        for i, (conf, year, sub_seed) in enumerate(plans):
            if clock.expired():
                failed.append(f"{conf}-{year} (out of time)")
                continue
            ok = safe(f"venues: {conf}-{year}", _conference_year, conf, year, sub_seed, per_conf, history_keys, seen,
                      out, clock.share(len(plans) - i), stats, default=False)
            if not ok:
                failed.append(f"{conf}-{year}")

    started = time.monotonic()
    found = _run_capped("venues: conference papers", CALL_SECONDS, work)
    log.info("venues conference papers: %d candidates from %s in %.0fs; %d sampled papers resolved, skipped: %s%s",
             len(found), ", ".join(f"{c}-{y}" for c, y, _ in plans), time.monotonic() - started, stats["sampled"],
             _skips(stats), f"; failed: {', '.join(failed)}" if failed else "")
    return found


def influential_papers(seed: int, history_keys: set[str]) -> list[Candidate]:
    """Highly cited papers, an OpenAlex native random sample per stratum (NeurIPS/ICML/ICLR up to 2019 cited > 300:
    3; COLT/ALT cited > 80: 2; JMLR cited > 150: 2), each with a full-text route and an abstract. Deterministic per
    seed (given the same OpenAlex index); one failing stratum is logged and skipped."""
    history_keys = history_keys or set()
    rng = random.Random(seed ^ INFLUENTIAL_SALT)
    plans = [(st, rng.randrange(1, 2 ** 31)) for st in STRATA]
    stats: Counter = Counter()
    failed: list[str] = []

    def work(out: list[Candidate], clock: _Clock) -> None:
        seen: set[str] = set()
        for st, oa_seed in plans:
            if clock.expired():
                failed.append(f"{st.key} (out of time)")
                continue
            if not safe(f"venues: influential {st.key}", _stratum, st, oa_seed, history_keys, seen, out, stats,
                        default=False):
                failed.append(st.key)

    started = time.monotonic()
    found = _run_capped("venues: influential papers", CALL_SECONDS, work)
    log.info("venues influential papers: %d candidates in %.0fs; %d works looked at, skipped: %s%s", len(found),
             time.monotonic() - started, stats["sampled"], _skips(stats), f"; failed: {', '.join(failed)}" if failed else "")
    return found
