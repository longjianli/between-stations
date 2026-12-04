"""OpenAlex: random sampling of classic papers, gated recent papers, curated scholars, DOI lookups.

OpenAlex is metered: set OPENALEX_API_KEY (free key) as a repository secret. Every request here
is a cheap list request (a few dozen per day).
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Iterable

from .. import config
from ..http import get_json
from ..models import Candidate
from ..util import arxiv_from_doi, clean_ws, log, norm_arxiv, norm_doi, today_et

BASE = "https://api.openalex.org"
SELECT = ("id,doi,display_name,publication_year,publication_date,type,primary_location,best_oa_location,open_access,"
          "authorships,cited_by_count,abstract_inverted_index,primary_topic,locations")
JUNK = re.compile(config.JUNK_TITLE, re.I)
VENUE_BY_SOURCE = {sid: j for j in config.STAT_JOURNALS + config.ECON_JOURNALS for sid in j.openalex_ids}


def _get(path: str, **params) -> dict:
    params = {k: v for k, v in params.items() if v not in (None, "")}
    if config.OPENALEX_API_KEY:
        params["api_key"] = config.OPENALEX_API_KEY
    elif config.CONTACT_EMAIL:
        params["mailto"] = config.CONTACT_EMAIL
    return get_json(BASE + path, params=params)


def works(filter_: str, *, select: str = SELECT, **params) -> list[dict]:
    data = _get("/works", filter=filter_, select=select, **params)
    return data.get("results", []) or []


def short_id(url_or_id: str | None) -> str | None:
    return url_or_id.rsplit("/", 1)[-1] if url_or_id else None


def reconstruct_abstract(inv: dict | None) -> str:
    if not inv:
        return ""
    pos: list[tuple[int, str]] = []
    for word, idxs in inv.items():
        for i in idxs:
            pos.append((i, word))
    pos.sort()
    text = " ".join(w for _, w in pos)
    text = re.sub(r"^(abstract|summary)[:.\s]+", "", text, flags=re.I)
    return clean_ws(text)


def _arxiv_id(work: dict) -> str | None:
    a = arxiv_from_doi(work.get("doi"))
    if a:
        return a
    for loc in [work.get("primary_location") or {}] + list(work.get("locations") or []):
        url = (loc or {}).get("landing_page_url") or ""
        m = re.search(r"arxiv\.org/abs/([^?#\s]+)", url)
        if m:
            return norm_arxiv(m.group(1))
    return None


def work_to_candidate(w: dict, topic: str, bucket: str, source_key: str) -> Candidate | None:
    title = clean_ws(w.get("display_name") or "")
    if not title or JUNK.search(title):
        return None
    loc = w.get("primary_location") or {}
    src = loc.get("source") or {}
    sid = short_id(src.get("id"))
    journal = VENUE_BY_SOURCE.get(sid)
    venue = journal.name if journal else (src.get("display_name") or "")
    short = journal.short if journal else (config.LLM_VENUES.get(sid or "") or src.get("display_name") or "")
    if sid == config.ARXIV_SOURCE:
        venue, short = "arXiv", "arXiv"
    if sid == config.NBER["openalex_id"]:
        venue, short = config.NBER["name"], config.NBER["short"]
    doi = norm_doi(w.get("doi"))
    arxiv_id = _arxiv_id(w)
    if doi and not doi.startswith("10.48550/"):
        url = f"https://doi.org/{doi}"
    elif arxiv_id:
        url = f"https://arxiv.org/abs/{arxiv_id}"
    else:
        url = loc.get("landing_page_url") or (w.get("id") or "")
    authors, insts = [], []
    for a in w.get("authorships") or []:
        name = (a.get("author") or {}).get("display_name")
        if name:
            authors.append(name)
        for i in a.get("institutions") or []:
            n = i.get("display_name")
            if n and n not in insts:
                insts.append(n)
    oa = w.get("best_oa_location") or {}
    pdfs = pdf_copies(w, doi)
    pdf_url = pdfs[0] if pdfs else None
    oa_url = (w.get("open_access") or {}).get("oa_url") or oa.get("landing_page_url") or None
    if arxiv_id and not pdf_url:
        pdf_url = f"https://arxiv.org/pdf/{arxiv_id}"
    return Candidate(
        topic=topic, bucket=bucket, kind="paper", title=title, url=url, venue=venue, venue_short=short,
        source_key=source_key, authors=authors, institutions=insts[:6], year=w.get("publication_year"),
        published=w.get("publication_date"), abstract=reconstruct_abstract(w.get("abstract_inverted_index")),
        doi=doi, arxiv_id=arxiv_id, openalex_id=short_id(w.get("id")), pdf_url=pdf_url, pdf_urls=pdfs[1:],
        oa_url=oa_url, cited_by=w.get("cited_by_count"),
    )


def pdf_copies(w: dict, doi: str | None = None) -> list[str]:
    """Every open PDF copy OpenAlex lists (the best one first, then repositories), plus NBER's own PDF for an
    NBER working paper. Whether a link really serves the PDF is checked later (candidates.fulltext_ready)."""
    urls = []
    if doi and doi.startswith("10.3386/w"):
        num = doi.rsplit("/", 1)[-1]
        urls.append(f"https://www.nber.org/system/files/working_papers/{num}/{num}.pdf")
    best = w.get("best_oa_location") or {}
    for loc in [best] + list(w.get("locations") or []):
        if loc and loc.get("pdf_url") and (loc is best or loc.get("is_oa")):
            urls.append(loc["pdf_url"])
    return list(dict.fromkeys(urls))


def institution_hits(w: dict, allowed: dict[str, str]) -> list[str]:
    """Names of whitelisted institutions (lineage-aware via the institution id or its lineage)."""
    hits: list[str] = []
    for a in w.get("authorships") or []:
        for i in a.get("institutions") or []:
            ids = {short_id(i.get("id"))} | {short_id(x) for x in (i.get("lineage") or [])}
            for iid in ids:
                if iid in allowed and allowed[iid] not in hits:
                    hits.append(allowed[iid])
    return hits


def _ids(ids: Iterable[str]) -> str:
    return "|".join(ids)


# --------------------------------------------------------------------------- classic random sampling

def sample_classics(journals: list[config.Journal], topic: str, seed: int, *, n: int = config.OPENALEX_SAMPLE,
                    min_cites: int | None = None) -> list[Candidate]:
    """OpenAlex native random sample (sample=<k>&seed=<today's random number>), drawn per era so every period
    gets a share, from influential papers only (cited_by_count > min_cites) at least CLASSIC_MIN_AGE years old."""
    source_ids = [sid for j in journals for sid in j.openalex_ids]
    min_cites = config.CLASSIC_MIN_CITES.get(topic, 300) if min_cites is None else min_cites
    cutoff = f"{today_et().year - config.CLASSIC_MIN_AGE}-12-31"
    eras = config.CLASSIC_ERAS
    out = []
    for i, (start, end) in enumerate(eras):
        k = n // len(eras) + (1 if i < n % len(eras) else 0)
        end = min(end or cutoff, cutoff)
        if k <= 0 or start > end:
            continue
        # open_access.is_oa: the reader's rule is "full text or nothing", so only papers with an open copy
        flt = (f"primary_location.source.id:{_ids(source_ids)},type:article,has_abstract:true,is_paratext:false,"
               f"is_retracted:false,open_access.is_oa:true,cited_by_count:>{min_cites},"
               f"from_publication_date:{start},to_publication_date:{end}")
        for w in works(flt, sample=k, seed=seed, per_page=k):
            sid = short_id(((w.get("primary_location") or {}).get("source") or {}).get("id"))
            jkey = VENUE_BY_SOURCE[sid].key if sid in VENUE_BY_SOURCE else "other"
            c = work_to_candidate(w, topic, "classic", f"classic:{jkey}")
            if c:
                c.notes.append("OpenAlex 随机抽样")
                out.append(c)
    years = sorted(c.year for c in out if c.year)
    log.info("openalex %s classics: %d sampled (seed=%s, cited > %d, open access, %s–%s)", topic, len(out), seed, min_cites,
             years[0] if years else "?", years[-1] if years else "?")
    return out


# --------------------------------------------------------------------------- DOI / arXiv lookups

def lookup_dois(dois: Iterable[str]) -> dict[str, dict]:
    """Batch lookup by DOI (50 per request). Returns {normalized doi: work}."""
    dois = [d for d in {norm_doi(x) for x in dois} if d]
    found: dict[str, dict] = {}
    for i in range(0, len(dois), 50):
        chunk = dois[i:i + 50]
        for w in works("doi:" + "|".join(chunk), per_page=50):
            d = norm_doi(w.get("doi"))
            if d:
                found[d] = w
    return found


def lookup_arxiv(ids: Iterable[str]) -> dict[str, dict]:
    """{arXiv id: work}. OpenAlex can answer an arXiv DOI with the merged, published work, whose own DOI is the
    journal's: those are matched through their arXiv locations instead."""
    ids = [a for a in {norm_arxiv(x) for x in ids} if a]
    wanted, out = set(ids), {}
    for w in lookup_dois(f"10.48550/arxiv.{a}" for a in ids).values():
        keys = {norm_arxiv(arxiv_from_doi(w.get("doi")))}
        for loc in [w.get("primary_location") or {}] + list(w.get("locations") or []):
            m = re.search(r"arxiv\.org/(?:abs|pdf)/([^?#\s]+)", (loc or {}).get("landing_page_url") or "")
            if m:
                keys.add(norm_arxiv(m.group(1)))
        for a in keys & wanted:
            out[a] = w
    return out


# --------------------------------------------------------------------------- gated recent papers

def llm_recent(seed: int, days: int = 60, per_focus: int = 6) -> list[Candidate]:
    """Recent AI papers from arXiv/top venues whose authors include elite schools or top labs."""
    since = (today_et() - dt.timedelta(days=days)).isoformat()
    sources = [config.ARXIV_SOURCE] + list(config.LLM_VENUES)
    inst = list(config.ELITE_SCHOOLS) + list(config.TOP_LABS)
    out: list[Candidate] = []
    for focus, query in config.LLM_FOCUS_QUERIES.items():
        flt = (f"primary_location.source.id:{_ids(sources)},authorships.institutions.lineage:{_ids(inst)},"
               f"from_publication_date:{since},has_abstract:true,primary_topic.subfield.id:{_ids(config.LLM_SUBFIELDS)},"
               f"title_and_abstract.search:{query}")
        try:
            results = works(flt, sample=per_focus, seed=seed, per_page=per_focus)
        except Exception as e:  # one malformed focus query must not kill the others
            log.warning("openalex llm focus %s failed: %s", focus, e)
            continue
        for w in results:
            c = work_to_candidate(w, "llm", "paper", f"openalex:llm-{focus}")
            if not c:
                continue
            hits = institution_hits(w, {**config.ELITE_SCHOOLS, **config.TOP_LABS})
            sid = short_id(((w.get("primary_location") or {}).get("source") or {}).get("id"))
            if sid in config.LLM_VENUES:
                c.notes.append(f"{config.LLM_VENUES[sid]} {c.year or ''}".strip())
            if hits:
                c.notes.append("机构：" + "、".join(hits[:3]))
            c.focus = focus
            out.append(c)
    log.info("openalex llm recent: %d", len(out))
    return out


def econ_recent_working_papers(seed: int, days: int = 75, n: int = 10) -> list[Candidate]:
    """arXiv econ / NBER working papers by authors at elite schools (OpenAlex lineage filter)."""
    since = (today_et() - dt.timedelta(days=days)).isoformat()
    sources = [config.ARXIV_SOURCE, config.NBER["openalex_id"]]
    flt = (f"primary_location.source.id:{_ids(sources)},authorships.institutions.lineage:{_ids(config.ECON_ELITE)},"
           f"from_publication_date:{since},has_abstract:true,primary_topic.subfield.id:{config.SUBFIELD_ECON}")
    out = []
    for w in works(flt, sample=n, seed=seed, per_page=n):
        c = work_to_candidate(w, "econ", "working_paper", "openalex:econ-wp")
        if c:
            hits = institution_hits(w, config.ECON_ELITE)
            if hits:
                c.notes.append("机构：" + "、".join(hits[:3]))
                out.append(c)
    log.info("openalex econ working papers: %d", len(out))
    return out


# --------------------------------------------------------------------------- curated scholars

def _scholar_of(w: dict, scholars: list[config.Scholar]) -> config.Scholar | None:
    for a in w.get("authorships") or []:
        aid = short_id((a.get("author") or {}).get("id"))
        for s in scholars:
            if aid in s.openalex_ids:
                if s.institution_hints:
                    inst_ids = set()
                    for i in a.get("institutions") or []:
                        inst_ids.add(short_id(i.get("id")))
                        inst_ids |= {short_id(x) for x in (i.get("lineage") or [])}
                    if not inst_ids & set(s.institution_hints):
                        continue
                if s.subfield_gate:
                    sub = short_id((((w.get("primary_topic") or {}).get("subfield")) or {}).get("id"))
                    if sub not in s.subfield_gate:
                        continue
                return s
    return None


def route_topic(w: dict, scholar: config.Scholar) -> str:
    sub = short_id((((w.get("primary_topic") or {}).get("subfield")) or {}).get("id"))
    t = config.SUBFIELD_TOPIC.get(sub or "")
    if t and t in scholar.topics:
        return t
    if sub in config.LLM_SUBFIELDS and "llm" in scholar.topics:
        return "llm"
    return scholar.topics[0]


def scholar_works(seed: int, scholars: list[config.Scholar] | None = None) -> list[Candidate]:
    """Latest papers (last SCHOLAR_RECENT_DAYS) + a random handful of classic highly-cited works."""
    scholars = scholars or config.CURATED_SCHOLARS
    author_ids = [a for s in scholars for a in s.openalex_ids]
    since = (today_et() - dt.timedelta(days=config.SCHOLAR_RECENT_DAYS)).isoformat()
    seen: set[str] = set()
    out: list[Candidate] = []

    def add(ws: list[dict], label: str) -> None:
        for w in ws:
            wid = short_id(w.get("id"))
            if wid in seen:
                continue
            s = _scholar_of(w, scholars)
            if not s:
                continue
            topic = route_topic(w, s)
            c = work_to_candidate(w, topic, "scholar_paper", f"scholar:{s.name}")
            if not c:
                continue
            seen.add(wid)
            c.scholar = s.name
            c.notes.append(f"{s.name}（{'高优先级' if s.priority == 'high' else '常规追踪'}）" +
                           ("·经典高引" if label == "classic" else "·最新"))
            out.append(c)

    # OpenAlex caps OR-filters at 100 values; split defensively in chunks of 40 ids.
    for i in range(0, len(author_ids), 40):
        chunk = _ids(author_ids[i:i + 40])
        add(works(f"author.id:{chunk},from_publication_date:{since},has_abstract:true,type:article|preprint",
                  sort="publication_date:desc", per_page=100), "latest")
        add(works(f"author.id:{chunk},has_abstract:true,cited_by_count:>{config.SCHOLAR_CLASSIC_MIN_CITES}",
                  sample=25, seed=seed, per_page=25), "classic")
    log.info("openalex curated scholars: %d works", len(out))
    return out
