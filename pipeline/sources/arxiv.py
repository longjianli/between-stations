"""arXiv API (Atom): freshest preprints for the llm/econ pools and curated-scholar name queries."""
from __future__ import annotations

import datetime as dt
import re
import time

import feedparser

from ..http import FetchError, get_text
from ..util import clean_ws, log, norm_arxiv, parse_date, today_et

API = "https://export.arxiv.org/api/query"


def _query(params: dict) -> list[dict]:
    for attempt in range(3):
        try:
            text, _ = get_text(API, params=params, api=True, accept="application/atom+xml")
            break
        except FetchError as e:
            if "HTTP 429" not in str(e) and "HTTP 503" not in str(e) or attempt == 2:
                raise
            wait = 20 * (attempt + 1)
            log.info("arXiv asked us to slow down; waiting %ss", wait)
            time.sleep(wait)
    feed = feedparser.parse(text)
    out = []
    for e in feed.entries:
        aid = norm_arxiv(e.get("id", ""))
        if not aid:
            continue
        published = parse_date(e.get("published"))
        out.append({
            "arxiv_id": aid,
            "title": clean_ws(e.get("title", "")),
            "abstract": clean_ws(e.get("summary", "")),
            "authors": [a.get("name") for a in e.get("authors", []) if a.get("name")],
            "published": published.isoformat() if published else None,
            "year": published.year if published else None,
            "categories": [t.get("term") for t in e.get("tags", []) if t.get("term")],
            "comment": clean_ws(e.get("arxiv_comment", "")),
            "journal_ref": clean_ws(e.get("arxiv_journal_ref", "")),
            "doi": e.get("arxiv_doi"),
        })
    return out


def search(query: str, max_results: int = 50) -> list[dict]:
    return _query({"search_query": query, "sortBy": "submittedDate", "sortOrder": "descending", "start": 0,
                   "max_results": max_results})


def by_ids(ids: list[str]) -> list[dict]:
    """The arXiv records (title, authors, abstract, date) of these papers, in one request."""
    ids = list(dict.fromkeys(a for a in (norm_arxiv(i) for i in ids) if a))
    return _query({"id_list": ",".join(ids), "max_results": len(ids)}) if ids else []


def recent(query: str, days: int, max_results: int = 50) -> list[dict]:
    since = today_et() - dt.timedelta(days=days)
    items = [i for i in search(query, max_results) if i["published"] and dt.date.fromisoformat(i["published"]) >= since]
    log.info("arxiv %s: %d within %d days", query[:60], len(items), days)
    return items


def venue_note(item: dict, pattern: str) -> str | None:
    text = " ".join([item.get("comment") or "", item.get("journal_ref") or ""])
    m = re.search(pattern, text, flags=re.I)
    return clean_ws(m.group(0))[:80] if m else None
