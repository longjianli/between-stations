"""Blogs and journal feeds: RSS/Atom first; sitemap or a light HTML list parse when a site has no feed.

Only public listing pages are read (no paywalled article bodies, no journal HTML scraping). Every
source is isolated: a redesign that breaks one parser yields a warning and zero items for it.
"""
from __future__ import annotations

import datetime as dt
import random
import re
from urllib.parse import urljoin

import feedparser
from bs4 import BeautifulSoup

from .. import config
from ..http import get_text, safe
from ..models import Candidate
from ..util import clean_ws, log, norm_arxiv, norm_url, parse_date, today_et, truncate
from . import arxiv as arxiv_api

ARXIV_LINK = re.compile(r"arxiv\.org/(?:abs|pdf|html)/(\d{4}\.\d{4,5})(?:v\d+)?", re.I)
DATE_IN_URL = re.compile(r"/(20\d\d|19\d\d)[/-](\d{1,2})[/-](\d{1,2})/")


# --------------------------------------------------------------------------- text helpers

def html_to_text(html: str | None) -> str:
    if not html:
        return ""
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "noscript", "iframe", "svg", "form", "nav", "footer"]):
        t.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    blocks = []
    for el in soup.find_all(["p", "h1", "h2", "h3", "h4", "li", "blockquote", "pre"]):
        txt = clean_ws(el.get_text(" "))
        if txt:
            blocks.append(txt)
    text = "\n\n".join(blocks) if blocks else clean_ws(soup.get_text("\n"))
    return clean_ws(text)


def arxiv_links(html_or_text: str | None) -> set[str]:
    return {norm_arxiv(m) for m in ARXIV_LINK.findall(html_or_text or "")}


def extract_page(html: str, url: str) -> dict:
    """Main text + metadata of an article page (trafilatura, with a BeautifulSoup fallback)."""
    import trafilatura

    text = trafilatura.extract(html, url=url, include_comments=False, include_tables=False, favor_recall=True) or ""
    meta = trafilatura.extract_metadata(html, default_url=url)
    soup = BeautifulSoup(html, "lxml")

    def og(prop: str) -> str:
        tag = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
        return clean_ws(tag.get("content")) if tag and tag.get("content") else ""

    title = (meta.title if meta and meta.title else "") or og("og:title") or (soup.title.string if soup.title else "")
    desc = (meta.description if meta and meta.description else "") or og("og:description") or og("description")
    date = parse_date(meta.date) if meta and meta.date else parse_date(og("article:published_time"))
    author = meta.author if meta and meta.author else ""
    if not text or len(text) < 400:
        text = html_to_text(html)
    return {"title": clean_ws(title or ""), "description": clean_ws(desc or ""), "date": date, "author": author,
            "text": clean_ws(text), "arxiv": arxiv_links(html)}


# --------------------------------------------------------------------------- URL / title repair

SITE_SUFFIX = re.compile(r"\s*[|·–—-]\s*(Anthropic|OpenAI|Cursor|Cognition|Baseten|Chroma|Chroma Research|Google DeepMind|"
                         r"Stanford AI Lab Blog|SAIL Blog|Truthful AI|Minimizing Regret|Hugging Face)\s*$", re.I)
GARBAGE_ANCHOR = re.compile(r"^(read more|more|continue reading|learn more|blog|research|→|»)\W*$", re.I)


def fix_url(url: str, src: config.Source | None = None) -> str:
    url = (url or "").strip()
    for pat, rep in (src.url_fix if src else ()):
        url = re.sub(pat, rep, url)
    if url and "://" not in url:
        m = list(re.finditer(r"(?:[a-z0-9-]+\.)+[a-z]{2,}/", url, flags=re.I))
        if m:
            url = "https://" + url[m[-1].start():]
    if "://" in url:
        scheme, rest = url.split("://", 1)
        url = scheme + "://" + re.sub(r"/{2,}", "/", rest)
    return url


def slug_title(url: str) -> str:
    slug = [p for p in re.sub(r"[?#].*$", "", url).rstrip("/").split("/") if p][-1]
    slug = re.sub(r"\.html?$", "", slug)
    words = re.sub(r"[-_]+", " ", slug).strip()
    return words[:1].upper() + words[1:] if words else ""


def choose_title(anchor: str, page_title: str, url: str) -> str:
    page_title = SITE_SUFFIX.sub("", clean_ws(page_title or ""))
    anchor = clean_ws(anchor or "")
    slug = slug_title(url)
    slug_words = {w for w in re.findall(r"[a-z0-9]{4,}", slug.lower())}
    if page_title:
        page_words = {w for w in re.findall(r"[a-z0-9]{4,}", page_title.lower())}
        if not slug_words or page_words & slug_words or not re.search(r"[a-z]", slug):
            return page_title
    if anchor and not GARBAGE_ANCHOR.match(anchor) and len(anchor) <= 140:
        return anchor
    readable_slug = slug and len(slug.split()) >= 3
    return slug if readable_slug else (page_title or slug)


# --------------------------------------------------------------------------- listing parsers

def parse_rss(src: config.Source) -> list[dict]:
    text, _ = get_text(src.url)
    feed = feedparser.parse(text)
    if not feed.entries:
        raise ValueError("feed has no entries (format changed?)")
    items = []
    for e in feed.entries:
        url = fix_url(e.get("link") or "", src)
        title = clean_ws(e.get("title", ""))
        if not url or not title:
            continue
        content_html = ""
        if e.get("content"):
            content_html = max((c.get("value", "") for c in e["content"]), key=len)
        summary_html = e.get("summary", "") or ""
        if len(summary_html) > len(content_html) and len(summary_html) > 3000:  # some feeds put the body in summary
            content_html, summary_html = summary_html, ""
        date = parse_date(e.get("published") or e.get("updated") or e.get("created"))
        cats = " ".join(t.get("term", "") for t in e.get("tags", []) if t.get("term"))
        authors = [a.get("name") for a in e.get("authors", []) if a.get("name")] or \
                  ([e.get("author")] if e.get("author") else [])
        items.append({"url": url, "title": title, "date": date, "summary": html_to_text(summary_html),
                      "content": html_to_text(content_html), "categories": cats, "authors": authors,
                      "arxiv": arxiv_links(content_html + summary_html)})
    return items


def parse_sitemap(src: config.Source) -> list[dict]:
    text, _ = get_text(src.url)
    soup = BeautifulSoup(text, "xml")
    if soup.find("sitemapindex"):
        children = [l.get_text(strip=True) for l in soup.select("sitemap > loc")]
        text = ""
        for child in [c for c in children if re.search(r"blog|post|research|engineering|news", c)][:5] or children[:3]:
            t, _ = get_text(child)
            text += t
        soup = BeautifulSoup(text, "xml")
    items = []
    for u in soup.find_all("url"):
        loc = u.find("loc")
        if not loc:
            continue
        url = fix_url(loc.get_text(strip=True), src)
        lm = u.find("lastmod")
        items.append({"url": url, "date": parse_date(lm.get_text(strip=True)) if lm else None})
    items.sort(key=lambda i: i["date"] or dt.date(1970, 1, 1), reverse=True)
    return items


def parse_html_index(src: config.Source) -> list[dict]:
    html, final_url = get_text(src.url)
    soup = BeautifulSoup(html, "lxml")
    order: list[str] = []
    titles: dict[str, str] = {}
    canon: dict[str, str] = {}
    for a in soup.find_all("a", href=True):
        url = fix_url(urljoin(final_url, a["href"]).split("#")[0], src)
        key = norm_url(url) or url
        if key not in canon:
            canon[key] = url
            order.append(url)
            titles[url] = ""
        url = canon[key]
        txt = clean_ws(a.get_text(" "))
        if len(txt) > len(titles[url]) and not GARBAGE_ANCHOR.match(txt):
            titles[url] = txt
    items = []
    for url in order:
        m = DATE_IN_URL.search(url)
        date = parse_date(f"{m[1]}-{m[2]}-{m[3]}") if m else None
        items.append({"url": url, "title": titles[url], "date": date})
    return items


# --------------------------------------------------------------------------- candidates

def route(src: config.Source, text: str) -> str:
    if len(src.topics) == 1:
        return src.topics[0]
    scores = {t: len(re.findall(config.ROUTE_KEYWORDS[t], text, flags=re.I)) for t in src.topics}
    best = max(scores.values())
    if best == 0:
        return src.topics[0]
    return next(t for t in src.topics if scores[t] == best)


def _eligible(src: config.Source, item: dict, seen: set[str]) -> bool:
    url = item.get("url") or ""
    title = item.get("title") or ""
    if src.link_pattern and not re.search(src.link_pattern, url):
        return False
    if src.exclude and (re.search(src.exclude, title) or re.search(src.exclude, url)):
        return False
    if src.include and not re.search(src.include, f"{title} {item.get('categories', '')}", flags=re.I):
        return False
    if src.max_age_days and item.get("date"):
        if item["date"] < today_et() - dt.timedelta(days=src.max_age_days):
            return False
    nu = norm_url(url)
    return not (nu and ("url:" + nu) in seen)


def _pick(src: config.Source, items: list[dict], rng: random.Random) -> list[dict]:
    """Newest few, plus (for timeless blogs) one random older post: latest + classic."""
    if len(items) <= src.per_day:
        return items
    if src.max_age_days is None and src.per_day >= 2:
        head = items[: src.per_day - 1]
        return head + [rng.choice(items[src.per_day - 1:])]
    return items[: src.per_day]


def fetch_source(src: config.Source, seen: set[str], rng: random.Random) -> list[Candidate]:
    parser = {"rss": parse_rss, "sitemap": parse_sitemap, "html": parse_html_index}[src.kind]
    items = parser(src)
    if not items:
        raise ValueError("listing parsed but yielded no links (page redesigned?)")
    items = [i for i in items if _eligible(src, i, seen)]
    picked = _pick(src, items, rng)

    out: list[Candidate] = []
    arxiv_ids = [norm_arxiv(m[1]) for i in picked if (m := ARXIV_LINK.search(i["url"]))]
    if arxiv_ids:  # scholar homepages that list papers: fetch real metadata from the arXiv API
        meta = safe(f"{src.key}:arxiv", _arxiv_by_ids, arxiv_ids, default=[]) or []
        for m in meta:
            topic = route(src, f"{m['title']} {m['abstract']}")
            out.append(Candidate(topic=topic, bucket="scholar_paper", kind="paper", title=m["title"],
                                 url=f"https://arxiv.org/abs/{m['arxiv_id']}", venue="arXiv", venue_short="arXiv",
                                 source_key=f"feed:{src.key}", authors=m["authors"], year=m["year"],
                                 published=m["published"], abstract=m["abstract"], arxiv_id=m["arxiv_id"],
                                 pdf_url=f"https://arxiv.org/pdf/{m['arxiv_id']}", scholar=src.scholar or None,
                                 notes=[f"列于 {src.name}"]))
        picked = [i for i in picked if not ARXIV_LINK.search(i["url"])]

    for item in picked:
        title, summary, content = item.get("title") or "", item.get("summary") or "", item.get("content") or ""
        date, authors = item.get("date"), item.get("authors") or list(src.authors)
        linked = set(item.get("arxiv") or set())
        if src.kind != "rss" or (not content and not summary and not src.teaser_only):
            page = safe(f"{src.key}:page", _page, item["url"], default=None)
            if page:
                title = choose_title(title, page["title"], item["url"]) if src.kind != "rss" else \
                    (title if len(title) > 8 else (page["title"] or title))
                summary = summary or page["description"]
                content = content or page["text"]
                date = date or page["date"]
                linked |= page["arxiv"]
                if not authors and page["author"]:
                    authors = [a.strip() for a in re.split(r";|,| and ", page["author"]) if a.strip()][:6]
        title = SITE_SUFFIX.sub("", title)
        if not title or GARBAGE_ANCHOR.match(title):
            continue
        if src.max_age_days and date and date < today_et() - dt.timedelta(days=src.max_age_days):
            continue
        topic = route(src, f"{title} {summary} {content[:3000]}")
        out.append(Candidate(
            topic=topic, bucket=src.bucket, kind="post", title=clean_ws(title), url=item["url"], venue=src.name,
            venue_short=src.short, source_key=f"feed:{src.key}", authors=authors,
            institutions=[src.affiliation] if src.affiliation else [], year=date.year if date else None,
            published=date.isoformat() if date else None, abstract=truncate(summary, 1500), content=content,
            scholar=src.scholar or None, teaser_only=src.teaser_only, linked_arxiv={a for a in linked if a},
        ))
    return out


def _page(url: str) -> dict:
    html, final = get_text(url)
    return extract_page(html, final)


def _arxiv_by_ids(ids: list[str]) -> list[dict]:
    from ..http import get_text as _gt

    text, _ = _gt(arxiv_api.API, params={"id_list": ",".join(ids), "max_results": len(ids)}, api=True,
                  accept="application/atom+xml")
    feed = feedparser.parse(text)
    out = []
    for e in feed.entries:
        aid = norm_arxiv(e.get("id", ""))
        d = parse_date(e.get("published"))
        out.append({"arxiv_id": aid, "title": clean_ws(e.get("title", "")), "abstract": clean_ws(e.get("summary", "")),
                    "authors": [a.get("name") for a in e.get("authors", []) if a.get("name")],
                    "published": d.isoformat() if d else None, "year": d.year if d else None})
    return out


def journal_rss(journal: config.Journal, limit: int = 8) -> list[dict]:
    """Official journal feeds (Latest issue / Online first / Forthcoming): DOI + title (+ abstract)."""
    out, seen = [], set()
    for url in journal.rss:
        text, _ = get_text(url)
        feed = feedparser.parse(text)
        for e in feed.entries:
            title = clean_ws(e.get("title", ""))
            blob = " ".join([e.get("link", ""), e.get("id", ""), e.get("dc_identifier", ""), e.get("prism_doi", "")])
            m = re.search(r"(10\.\d{4,9}/[^\s?#\"<>]+)", blob)
            doi = m.group(1).rstrip(".") if m else None
            if not doi or doi in seen or not title:
                continue
            seen.add(doi)
            out.append({"doi": doi.lower(), "title": title, "summary": html_to_text(e.get("summary", "")),
                        "date": parse_date(e.get("published") or e.get("updated") or e.get("prism_coverdate"))})
            if len(out) >= limit * 3:
                break
    log.info("rss %s: %d items with DOI", journal.short, len(out))
    return out
