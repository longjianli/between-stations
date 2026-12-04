"""Site data store.

Contract shared with site/assets/app.js and site/sw.js (do not change one side alone):

site/data/articles.json   (fetched stale-while-revalidate by the service worker)
{
  "schema": 1,
  "updated_at": "2026-12-04T10:12:00Z",
  "latest_date": "2026-12-04",                     # newest edition date, or null
  "editions": [{"date": "2026-12-04", "ids": ["..."], "sample": false}],   # newest first, every edition
  "articles": [<full article>],                    # every article of the RECENT_EDITIONS newest editions
  "catalog":  [<catalog entry>],                   # every article ever published, newest first
  "shards":   [{"key": "2026-12-04", "month": "2026-12-04", "path": "data/archive/2026-12-04.json",
                "v": "<content hash>", "count": 12}]
}

site/data/archive/YYYY-MM-DD.json   (cached by the service worker under "<path>?v=<v>", cache-first)
{"schema": 1, "key": "YYYY-MM-DD", "articles": [<full article>, ...]}

A full article follows samples/README_FOR_WRITERS.md. Every article lives in exactly one shard,
the one of its edition date, so a published shard never changes and the offline copy of the
library grows by one small file a day. (Shards were monthly at first; the next publish rewrites
them, and "month" repeats "key" for app.js builds from before that change.) The newest editions
are duplicated in articles.json so that the home page renders from a single request.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from .util import ROOT, identity_keys, iso_utc, log, read_json, sha, write_json

SITE_DIR = ROOT / "site"
DATA_DIR = SITE_DIR / "data"
ARCHIVE_DIR = DATA_DIR / "archive"
ARTICLES_JSON = DATA_DIR / "articles.json"
HISTORY_JSON = ROOT / "history.json"

SCHEMA = 1
RECENT_EDITIONS = 3
TOPIC_ORDER = {"stat": 0, "econ": 1, "llm": 2}


# --------------------------------------------------------------------------- corpus

def _shard_key(article: dict) -> str:
    return str(article["date"])[:10]


def load_corpus() -> list[dict]:
    """All published articles (from the archive shards), newest edition first."""
    articles: dict[str, dict] = {}
    if ARCHIVE_DIR.exists():
        for p in sorted(ARCHIVE_DIR.glob("*.json")):
            data = read_json(p, {}) or {}
            for a in data.get("articles", []):
                articles[a["id"]] = a
    if not articles:  # no shards yet: fall back to whatever articles.json holds
        for a in (read_json(ARTICLES_JSON, {}) or {}).get("articles", []):
            articles[a["id"]] = a
    return sort_articles(articles.values())


def sort_articles(articles: Iterable[dict]) -> list[dict]:
    items = list(articles)
    # Stable: keeps the editor's pick order inside a topic.
    items.sort(key=lambda a: TOPIC_ORDER.get(a.get("topic"), 9))
    items.sort(key=lambda a: str(a.get("date", "")), reverse=True)
    return items


def catalog_entry(a: dict) -> dict:
    src = a.get("source") or {}
    entry = {
        "id": a["id"],
        "date": a["date"],
        "topic": a["topic"],
        "selection_mode": a.get("selection_mode"),
        "kind": src.get("kind"),
        "venue_short": src.get("venue_short") or src.get("venue"),
        "year": src.get("year"),
        "title_zh": (a.get("zh") or {}).get("title"),
        "title_en": (a.get("en") or {}).get("title"),
        "shard": _shard_key(a),
    }
    if src.get("tier"):
        entry["tier"] = src["tier"]          # "NeurIPS 2026 · Poster" on the card
    if a.get("sample"):
        entry["sample"] = True
    if a.get("extra"):
        entry["extra"] = a["extra"]
    return entry


def save_corpus(articles: list[dict], updated_at: str | None = None) -> dict:
    """Write every edition's shard plus articles.json. Returns the articles.json object."""
    articles = sort_articles(articles)
    by_key: dict[str, list[dict]] = {}
    for a in articles:
        by_key.setdefault(_shard_key(a), []).append(a)

    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    shards = []
    for key in sorted(by_key, reverse=True):
        path = ARCHIVE_DIR / f"{key}.json"
        text = write_json(path, {"schema": SCHEMA, "key": key, "articles": by_key[key]}, compact=True)
        shards.append({"key": key, "month": key, "path": f"data/archive/{key}.json", "v": sha(text),
                       "count": len(by_key[key])})
    for stale in ARCHIVE_DIR.glob("*.json"):
        if stale.stem not in by_key:
            stale.unlink()
            log.info("removed empty shard %s", stale.name)

    editions: list[dict] = []
    for a in articles:
        if not editions or editions[-1]["date"] != a["date"]:
            editions.append({"date": a["date"], "ids": [], "sample": True})
        editions[-1]["ids"].append(a["id"])
        if not a.get("sample"):
            editions[-1]["sample"] = False

    recent_dates = {e["date"] for e in editions[:RECENT_EDITIONS]}
    index = {
        "schema": SCHEMA,
        "updated_at": updated_at or iso_utc(),
        "latest_date": editions[0]["date"] if editions else None,
        "editions": editions,
        "articles": [a for a in articles if a["date"] in recent_dates],
        "catalog": [catalog_entry(a) for a in articles],
        "shards": shards,
    }
    write_json(ARTICLES_JSON, index, compact=True)
    log.info("articles.json: %d editions, %d recent articles, %d total, %d shards",
             len(editions), len(index["articles"]), len(articles), len(shards))
    return index


def publish_edition(date: str, new_articles: list[dict], *, replace_date: bool = True,
                    drop_samples: bool = True) -> dict:
    """Add one day's articles. Re-running the same date replaces that edition."""
    corpus = load_corpus()
    if drop_samples and any(not a.get("sample") for a in new_articles):
        before = len(corpus)
        corpus = [a for a in corpus if not a.get("sample")]
        if before != len(corpus):
            log.info("dropped %d sample articles on first real edition", before - len(corpus))
    if replace_date:
        corpus = [a for a in corpus if a["date"] != date]
    new_ids = {a["id"] for a in new_articles}
    corpus = [a for a in corpus if a["id"] not in new_ids] + list(new_articles)
    return save_corpus(corpus)


def publish_extra(date: str, new_articles: list[dict]) -> dict:
    """Append articles to an existing edition (the reader's 「再来一篇」); nothing is replaced."""
    corpus = load_corpus()
    have = {a["id"] for a in corpus}
    added = [a for a in new_articles if a["id"] not in have]
    for a in added:
        a["date"] = date
    log.info("adding %d extra article(s) to the %s edition", len(added), date)
    return save_corpus(corpus + added)


def latest_real_date() -> str | None:
    """Date of the newest published (non-sample) edition."""
    index = read_json(ARTICLES_JSON, {}) or {}
    for e in index.get("editions", []):
        if not e.get("sample"):
            return e["date"]
    return None


def edition_exists(date: str, include_samples: bool = False) -> bool:
    index = read_json(ARTICLES_JSON, {}) or {}
    for e in index.get("editions", []):
        if e["date"] == date and (include_samples or not e.get("sample")):
            return True
    return False


# --------------------------------------------------------------------------- history (dedupe)

def load_history() -> dict:
    h = read_json(HISTORY_JSON, None)
    if not isinstance(h, dict):
        h = {"schema": SCHEMA, "items": []}
    h.setdefault("items", [])
    return h


def history_keys(history: dict) -> set[str]:
    keys: set[str] = set()
    for item in history.get("items", []):
        keys.update(item.get("keys", []))
    return keys


def article_keys(a: dict) -> set[str]:
    src = a.get("source") or {}
    extra = [u for u in (src.get("related_url"),) if u]
    keys = identity_keys(doi=src.get("doi"), arxiv_id=src.get("arxiv_id"), openalex_id=src.get("openalex_id"),
                         url=a.get("source_url"), title=src.get("title"), extra_urls=extra)
    if src.get("related_title"):
        keys |= identity_keys(title=src["related_title"])
    return keys


def remember(history: dict, articles: list[dict], extra_keys: dict[str, set[str]] | None = None) -> None:
    for a in articles:
        if a.get("sample"):
            continue
        keys = article_keys(a) | set((extra_keys or {}).get(a["id"], set()))
        history["items"] = [i for i in history["items"] if i.get("id") != a["id"]]   # one entry per article
        history["items"].append({
            "id": a["id"],
            "date": a["date"],
            "topic": a["topic"],
            "title": (a.get("source") or {}).get("title"),
            "source_url": a.get("source_url"),
            "keys": sorted(keys),
        })


def forget_date(history: dict, date: str) -> None:
    """Regenerating a date: its articles may be picked again, except those the reader deleted."""
    history["items"] = [i for i in history.get("items", []) if i.get("date") != date or i.get("removed")]


def apply_removals(history: dict, removed: dict[str, Any]) -> list[dict]:
    """Delete the articles the reader removed in the app (feedback.json "removed": {id: {"on": true, ...}})
    from the site data: articles.json, the catalog and their shard. Their history entries stay, marked
    "removed", so the same paper or post is never picked again. Returns the deleted articles."""
    want = {aid for aid, v in (removed or {}).items() if isinstance(v, dict) and v.get("on") is True}
    if not want:
        return []
    corpus = load_corpus()
    gone = [a for a in corpus if a["id"] in want]
    if not gone:
        return []
    save_corpus([a for a in corpus if a["id"] not in want])
    by_id = {i.get("id"): i for i in history.get("items", [])}
    for a in gone:
        if a["id"] not in by_id:
            remember(history, [a])
            by_id[a["id"]] = history["items"][-1]
        item = by_id[a["id"]]
        item["removed"] = True
        item["removed_at"] = str((removed.get(a["id"]) or {}).get("ts") or iso_utc())
        log.info("removed article %s (%s): %s", a["id"], a["date"], (a.get("source") or {}).get("title"))
    return gone


def pending_removals(removed: dict[str, Any]) -> list[str]:
    """Ids the reader removed that are still in the site data (standard library only: the schedule gate)."""
    want = {aid for aid, v in (removed or {}).items() if isinstance(v, dict) and v.get("on") is True}
    if not want:
        return []
    index = read_json(ARTICLES_JSON, {}) or {}
    return [e["id"] for e in index.get("catalog", []) if e.get("id") in want]


def date_published(date: str) -> bool:
    """An edition for this date was published, even if the reader has since deleted all of it."""
    if edition_exists(date):
        return True
    h = read_json(HISTORY_JSON, None) or {}
    return any(i.get("date") == date for i in h.get("items", []) if isinstance(i, dict))


def save_history(history: dict) -> None:
    history["schema"] = SCHEMA
    history["updated_at"] = iso_utc()
    write_json(HISTORY_JSON, history)


def rebuild_index_only() -> dict:
    """Rewrite articles.json from the shards (e.g. after a manual edit of a shard)."""
    return save_corpus(load_corpus())


def summarize_index(index: dict[str, Any]) -> str:
    latest = index.get("latest_date")
    ed = next((e for e in index.get("editions", []) if e["date"] == latest), None)
    return f"latest={latest} ({len(ed['ids']) if ed else 0} articles), total={len(index.get('catalog', []))}"
