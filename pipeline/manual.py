"""Papers the reader asks for by name (run_daily --add): looked up in OpenAlex (or arXiv), written from the complete
text like every other article, and added to the latest edition.

One request per line (or separated by ";"):

    TOPIC ID [PDF_URL ...]

    TOPIC    stat | econ | llm
    ID       a DOI (10.1093/restud/rdag130, or a doi.org link), an arXiv id (2611.10110, or an arxiv.org link)
             or an OpenAlex work id (W7240072066)
    PDF_URL  where the full text is, for a paper whose journal copy is paywalled (the authors' own copy, for
             instance); tried before every other copy. An OpenReview link names the paper's forum instead (its
             public reviews), when the title search would not find it

The full-text rule holds as for any article: no complete main text, no article.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import config
from .models import Candidate
from .sources import arxiv as arxiv_api
from .sources import openalex
from .sources.openreview import forum_id
from .store import article_keys, load_corpus
from .util import arxiv_from_doi, norm_arxiv, norm_doi

ARXIV_URL = re.compile(r"^(?:https?://)?(?:www\.|export\.)?arxiv\.org/(?:abs|pdf|html)/(.+?)(?:\.pdf)?/?$", re.I)
ARXIV_ID = re.compile(r"^(?:arxiv:)?(\d{4}\.\d{4,5}|[a-z][a-z.-]*/\d{7})(?:v\d+)?$", re.I)
DOI = re.compile(r"^(?:doi:|(?:https?://)?(?:dx\.)?doi\.org/)?(10\.\d{4,9}/\S+)$", re.I)
OPENALEX_ID = re.compile(r"^(?:https?://(?:api\.)?openalex\.org/(?:works/)?)?(W\d+)$", re.I)
PDF_LINK = re.compile(r"^https?://[^\s/]+\.[^\s/]+/\S*$", re.I)

REASON = {"zh": "读者点名要读的论文。", "en": "A paper the reader asked for."}


class BadRequest(ValueError):
    """A request that cannot be read, or a paper that cannot be found."""


@dataclass
class Request:
    topic: str
    ident: str                                   # "doi:…", "arxiv:…" or "openalex:W…"
    pdfs: list[str] = field(default_factory=list)

    def __str__(self) -> str:
        return " ".join([self.topic, self.ident, *self.pdfs])


def identify(token: str) -> str:
    t = token.strip().strip("<>")
    m = ARXIV_URL.match(t) or ARXIV_ID.match(t)
    if m:
        return "arxiv:" + norm_arxiv(m.group(1))
    m = DOI.match(t)
    if m:
        doi = norm_doi(m.group(1)).rstrip(".,;")
        return "arxiv:" + arxiv_from_doi(doi) if arxiv_from_doi(doi) else "doi:" + doi
    m = OPENALEX_ID.match(t)
    if m:
        return "openalex:" + m.group(1).upper()
    raise BadRequest(f"{token!r} is not a DOI, an arXiv id or an OpenAlex work id")


def parse(text: str) -> list[Request]:
    out: list[Request] = []
    for line in re.split(r"[;\n]+", text or ""):
        parts = line.split()
        if not parts:
            continue
        topic = parts[0].lower()
        if topic not in config.TOPICS or len(parts) < 2:
            raise BadRequest(f"{line.strip()!r}: write TOPIC ID [PDF_URL], TOPIC being one of {', '.join(config.TOPICS)}")
        bad = [u for u in parts[2:] if not PDF_LINK.match(u)]
        if bad:
            raise BadRequest(f"{line.strip()!r}: {bad[0]!r} is not a link")
        out.append(Request(topic, identify(parts[1]), list(dict.fromkeys(parts[2:]))))
    if not out:
        raise BadRequest("no paper given")
    if len(out) > config.ADD_MAX:
        raise BadRequest(f"{len(out)} papers given; at most {config.ADD_MAX} per run")
    return out


def _work(ident: str) -> dict | None:
    kind, value = ident.split(":", 1)
    if kind == "doi":
        return openalex.lookup_dois([value]).get(value)
    if kind == "arxiv":
        return openalex.lookup_arxiv([value]).get(value)
    found = openalex.works(f"openalex:{value}")
    return found[0] if found else None


def _from_arxiv(topic: str, aid: str) -> Candidate | None:
    """A preprint OpenAlex has not indexed yet: straight from the arXiv API."""
    items = [i for i in arxiv_api.search(f"id:{aid}", max_results=3) if i["arxiv_id"] == aid]
    if not items:
        return None
    it = items[0]
    return Candidate(topic=topic, bucket="paper", kind="paper", title=it["title"], url=f"https://arxiv.org/abs/{aid}",
                     venue="arXiv", venue_short="arXiv", source_key="reader", authors=it["authors"], year=it["year"],
                     published=it["published"], abstract=it["abstract"], arxiv_id=aid,
                     pdf_url=f"https://arxiv.org/pdf/{aid}")


def resolve(req: Request) -> Candidate:
    """The paper as a candidate: metadata from OpenAlex (arXiv for a fresh preprint), the reader's PDF links first."""
    w = _work(req.ident)
    c = openalex.work_to_candidate(w, req.topic, "paper", "reader") if w else None
    if c is None and req.ident.startswith("arxiv:"):
        c = _from_arxiv(req.topic, req.ident.split(":", 1)[1])
    if c is None:
        raise BadRequest(f"{req.ident}: not found in OpenAlex or arXiv")
    forums = [forum_id(u) for u in req.pdfs if forum_id(u)]
    pdfs = list(dict.fromkeys([*[u for u in req.pdfs if not forum_id(u)], *[u for u in [c.pdf_url, *c.pdf_urls] if u]]))
    c.pdf_url, c.pdf_urls = (pdfs[0] if pdfs else None), pdfs[1:]
    c.openreview_id = forums[0] if forums else c.openreview_id
    c.notes.append("读者点名要读的论文")
    return c


def on_site(c: Candidate) -> str | None:
    """Id of the article about this paper that is on the site now (a removed one no longer counts)."""
    keys = c.keys()
    for a in load_corpus():
        if not a.get("sample") and article_keys(a) & keys:
            return a["id"]
    return None
