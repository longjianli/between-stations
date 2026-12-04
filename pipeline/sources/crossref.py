"""Crossref: newest articles of a journal by ISSN, sorted by published-online (fallback: created)."""
from __future__ import annotations

import datetime as dt
import re

from .. import config
from ..http import FetchError, get_json
from ..models import Candidate
from ..util import clean_ws, log, norm_doi, parse_date, strip_tags, today_et

BASE = "https://api.crossref.org"
JUNK = re.compile(config.JUNK_TITLE, re.I)


def _params(extra: dict) -> dict:
    p = {"rows": 20, "select": "DOI,title,author,published-online,published-print,created,abstract,type,URL,container-title"}
    p.update(extra)
    if config.CONTACT_EMAIL:
        p["mailto"] = config.CONTACT_EMAIL
    return p


def _items(issn: str, days: int) -> list[dict]:
    since = (today_et() - dt.timedelta(days=days)).isoformat()
    url = f"{BASE}/journals/{issn}/works"
    data = get_json(url, params=_params({"sort": "published-online", "order": "desc",
                                         "filter": f"from-online-pub-date:{since},type:journal-article"}))
    items = (data.get("message") or {}).get("items") or []
    # Some publishers never deposit published-online; Crossref then returns nothing useful.
    if not items or not any(i.get("published-online") for i in items):
        data = get_json(url, params=_params({"sort": "created", "order": "desc",
                                             "filter": f"from-created-date:{since},type:journal-article"}))
        items = (data.get("message") or {}).get("items") or []
    return items


def jats_to_text(abstract: str | None) -> str:
    if not abstract:
        return ""
    text = re.sub(r"<jats:title>\s*(Abstract|Summary)\s*</jats:title>", " ", abstract, flags=re.I)
    return clean_ws(strip_tags(text))


def latest(journal: config.Journal, days: int = 75, limit: int = 8) -> list[dict]:
    """Newest research articles as plain dicts (doi, title, date, authors, abstract)."""
    items: list[dict] = []
    for issn in journal.issns:
        try:
            items = _items(issn, days)
        except FetchError as e:
            log.warning("crossref %s (%s): %s", journal.short, issn, e)
            continue
        if items:
            break
    out = []
    for it in items:
        title = clean_ws(" ".join(it.get("title") or []))
        if not title or JUNK.search(title):
            continue
        date = None
        for k in ("published-online", "published-print", "created"):
            parts = ((it.get(k) or {}).get("date-parts") or [[None]])[0]
            if parts and parts[0]:
                date = parse_date(parts)
                break
        authors = [clean_ws(f"{a.get('given', '')} {a.get('family', '')}") for a in it.get("author") or []
                   if a.get("family")]
        out.append({"doi": norm_doi(it.get("DOI")), "title": title, "published": date.isoformat() if date else None,
                    "year": date.year if date else None, "authors": authors,
                    "abstract": jats_to_text(it.get("abstract"))})
        if len(out) >= limit:
            break
    log.info("crossref %s: %d recent articles", journal.short, len(out))
    return out


def to_candidate(d: dict, journal: config.Journal) -> Candidate:
    return Candidate(topic=journal.topic, bucket="latest", kind="paper", title=d["title"],
                     url=f"https://doi.org/{d['doi']}", venue=journal.name, venue_short=journal.short,
                     source_key=f"crossref:{journal.key}", authors=d.get("authors") or [], year=d.get("year"),
                     published=d.get("published"), abstract=d.get("abstract") or "", doi=d["doi"],
                     notes=["期刊最新上线（Crossref）"])
