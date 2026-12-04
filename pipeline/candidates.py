"""Build the daily candidate pools: gather every source, gate, dedupe, merge blog+paper, mix per topic."""
from __future__ import annotations

import datetime as dt
import random
import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field

from . import config
from .http import FetchError, probe, safe
from .models import Candidate
from .sources import arxiv as arxiv_api
from .sources import crossref, feeds, openalex, venues
from .util import log, norm_arxiv, norm_doi, title_key, today_et


# --------------------------------------------------------------------------- source report

@dataclass
class SourceReport:
    rows: list[tuple[str, str, int, str]] = field(default_factory=list)   # (source, status, n, note)

    def run(self, name: str, fn, *args, **kwargs) -> list:
        try:
            out = fn(*args, **kwargs) or []
            self.rows.append((name, "ok" if out else "empty", len(out), ""))
            return out
        except FetchError as e:
            log.warning("[%s] fetch failed: %s", name, e)
            self.rows.append((name, "failed", 0, str(e)[:120]))
        except Exception as e:
            log.warning("[%s] failed: %s: %s", name, type(e).__name__, str(e)[:300])
            self.rows.append((name, "failed", 0, f"{type(e).__name__}: {str(e)[:100]}"))
        return []

    def markdown(self) -> str:
        ok = sum(1 for r in self.rows if r[1] == "ok")
        lines = [f"**Sources**: {ok}/{len(self.rows)} returned items", "", "| source | status | items | note |",
                 "|---|---|---|---|"]
        lines += [f"| {s} | {st} | {n} | {note} |" for s, st, n, note in self.rows]
        return "\n".join(lines)


# --------------------------------------------------------------------------- journals (latest)

def journal_latest(journal: config.Journal, limit: int = 6) -> list[Candidate]:
    """Crossref (published-online desc) + official RSS, enriched with OpenAlex abstracts/affiliations."""
    found: dict[str, dict] = {}
    for d in safe(f"crossref:{journal.key}", crossref.latest, journal, default=[]) or []:
        if d.get("doi"):
            found[d["doi"]] = d
    if journal.rss:
        for r in safe(f"rss:{journal.key}", feeds.journal_rss, journal, default=[]) or []:
            d = found.setdefault(r["doi"], {"doi": r["doi"], "title": r["title"], "authors": [], "abstract": "",
                                            "published": r["date"].isoformat() if r["date"] else None,
                                            "year": r["date"].year if r["date"] else None})
            if len(r.get("summary") or "") > len(d.get("abstract") or "") and len(r["summary"]) > 300:
                d["abstract"] = r["summary"]
    if not found:
        return []
    works = safe(f"openalex:doi-{journal.key}", openalex.lookup_dois, list(found), default={}) or {}
    out = []
    for doi, d in found.items():
        w = works.get(norm_doi(doi))
        if w:
            c = openalex.work_to_candidate(w, journal.topic, "latest", f"latest:{journal.key}")
            if not c:
                continue
            c.venue, c.venue_short = journal.name, journal.short
            if not c.abstract:
                c.abstract = d.get("abstract") or ""
        else:
            c = crossref.to_candidate(d, journal)
        if len(c.abstract) < 200 or re.search(config.JUNK_TITLE, c.title, re.I):
            continue  # no abstract -> nothing real to write from
        c.notes.append("期刊最新上线")
        out.append(c)
    out.sort(key=lambda c: c.published or "", reverse=True)
    return out[:limit]


# --------------------------------------------------------------------------- gated preprints

def _gate_by_openalex(items: list[dict], topic: str, bucket: str, allowed: dict[str, str], key: str,
                      scholar_names: set[str]) -> list[Candidate]:
    works = openalex.lookup_arxiv([i["arxiv_id"] for i in items])
    out = []
    for it in items:
        w = works.get(norm_arxiv(it["arxiv_id"]))
        venue = arxiv_api.venue_note(it, config.TOP_VENUE_COMMENT)
        scholar = next((a for a in it["authors"] if a in scholar_names), None)
        hits = openalex.institution_hits(w, allowed) if w else []
        if not (hits or venue or scholar):
            continue
        c = Candidate(topic=topic, bucket=bucket, kind="paper", title=it["title"],
                      url=f"https://arxiv.org/abs/{it['arxiv_id']}", venue="arXiv", venue_short="arXiv",
                      source_key=key, authors=it["authors"], year=it["year"], published=it["published"],
                      abstract=it["abstract"], arxiv_id=it["arxiv_id"], pdf_url=f"https://arxiv.org/pdf/{it['arxiv_id']}",
                      openalex_id=openalex.short_id(w.get("id")) if w else None)
        if w:
            c.institutions = [i.get("display_name") for a in (w.get("authorships") or [])
                              for i in (a.get("institutions") or []) if i.get("display_name")][:6]
        if hits:
            c.notes.append("机构：" + "、".join(hits[:3]))
        if venue:
            c.notes.append(f"会议/期刊：{venue}")
        if scholar:
            c.notes.append(f"作者含精选学者 {scholar}")
        out.append(c)
    return out


def arxiv_llm(days: int = 14) -> list[Candidate]:
    items = arxiv_api.recent(config.ARXIV_LLM_QUERY, days, max_results=80)
    names = {s.name for s in config.CURATED_SCHOLARS}
    return _gate_by_openalex(items, "llm", "paper", {**config.ELITE_SCHOOLS, **config.TOP_LABS}, "arxiv:llm", names)


def arxiv_econ(days: int = 45) -> list[Candidate]:
    items = arxiv_api.recent(config.ARXIV_ECON_QUERY, days, max_results=60)
    return _gate_by_openalex(items, "econ", "working_paper", config.ECON_ELITE, "arxiv:econ.TH", set())


def nber_rss(limit: int = 25) -> list[Candidate]:
    import feedparser

    from .http import get_text

    text, _ = get_text(config.NBER["rss"])
    feed = feedparser.parse(text)
    by_doi = {}
    for e in feed.entries[:limit]:
        m = re.search(r"/papers/(w\d+)", e.get("link", ""))
        if m:
            by_doi[f"10.3386/{m.group(1)}"] = e
    works = openalex.lookup_dois(by_doi)
    out = []
    for doi, e in by_doi.items():
        w = works.get(doi)
        if not w:
            continue  # not indexed yet -> affiliations unverifiable -> skip today
        hits = openalex.institution_hits(w, config.ECON_ELITE)
        if not hits:
            continue
        c = openalex.work_to_candidate(w, "econ", "working_paper", "rss:nber")
        if not c:
            continue
        c.url = f"https://www.nber.org/papers/{doi.split('/')[-1]}"
        c.venue, c.venue_short = config.NBER["name"], config.NBER["short"]
        if not c.abstract:
            c.abstract = feeds.html_to_text(e.get("summary", ""))
        c.notes.append("机构：" + "、".join(hits[:3]))
        out.append(c)
    return out


def _scholar_clause(s: config.Scholar) -> str:
    return f"({s.arxiv_query})"


def scholar_arxiv(batch_size: int = 10) -> list[Candidate]:
    """Curated scholars' newest arXiv papers, a few batched OR-queries (arXiv rate-limits bursts)."""
    scholars = [s for s in config.CURATED_SCHOLARS if s.arxiv_query]
    names = {}
    for s in scholars:
        for n in re.findall(r'au:"([^"]+)"', s.arxiv_query):
            names[n.lower()] = s
    out: list[Candidate] = []
    for i in range(0, len(scholars), batch_size):
        batch = scholars[i:i + batch_size]
        query = " OR ".join(_scholar_clause(s) for s in batch)
        items = arxiv_api.recent(query, config.SCHOLAR_ARXIV_DAYS, max_results=100)
        for it in items:
            s = next((names[a.lower()] for a in it["authors"] if a.lower() in names and names[a.lower()] in batch), None)
            if not s:
                continue
            cats = " ".join(it.get("categories") or [])
            if "AND" in s.arxiv_query and not re.search(r"\b(cs\.|stat\.ML)", cats):
                continue  # common name outside the scholar's fields
            topic = s.topics[0]
            if re.search(r"\bstat\.(ME|TH|AP|CO)\b|\bmath\.ST\b", cats) and "stat" in s.topics:
                topic = "stat"
            elif re.search(r"\becon\.", cats) and "econ" in s.topics:
                topic = "econ"
            elif re.search(r"\bcs\.", cats) and "llm" in s.topics:
                topic = "llm"
            c = Candidate(topic=topic, bucket="scholar_paper", kind="paper", title=it["title"],
                          url=f"https://arxiv.org/abs/{it['arxiv_id']}", venue="arXiv", venue_short="arXiv",
                          source_key=f"scholar:{s.name}", authors=it["authors"], year=it["year"],
                          published=it["published"], abstract=it["abstract"], arxiv_id=it["arxiv_id"],
                          pdf_url=f"https://arxiv.org/pdf/{it['arxiv_id']}", scholar=s.name,
                          notes=[f"{s.name}（{'高优先级' if s.priority == 'high' else '常规追踪'}）·arXiv 最新"])
            venue = arxiv_api.venue_note(it, config.TOP_VENUE_COMMENT)
            if venue:
                c.notes.append(f"会议/期刊：{venue}")
            out.append(c)
    return out


# --------------------------------------------------------------------------- gather everything

def gather(seed: int, rng: random.Random, report: SourceReport, history_keys: set[str]) -> list[Candidate]:
    cands: list[Candidate] = []
    R = report.run
    cands += R("openalex: stat classics (Big Four, 3 eras, influential)", openalex.sample_classics, config.STAT_JOURNALS,
               "stat", seed)
    cands += R("openalex: econ classics (Top-5, 3 eras, influential)", openalex.sample_classics, config.ECON_JOURNALS,
               "econ", seed)
    for j in config.STAT_JOURNALS + config.ECON_JOURNALS:
        if j.key == "ams":
            continue  # historical title, no new issues
        cands += R(f"latest: {j.short} (Crossref{' + RSS' if j.rss else ''})", journal_latest, j)
    cands += R("openalex: econ working papers (arXiv/NBER, elite)", openalex.econ_recent_working_papers, seed)
    cands += R("arXiv econ.TH (elite-gated)", arxiv_econ)
    cands += R("NBER RSS (elite-gated)", nber_rss)
    cands += R("openalex: llm focus areas (elite/labs/venues)", openalex.llm_recent, seed)
    cands += R("arXiv cs.AI/CL/LG/GT focus (gated)", arxiv_llm)
    cands += R("openalex: curated scholars", openalex.scholar_works, seed)
    cands += R("arXiv: curated scholars", scholar_arxiv)
    cands += R("venues: NeurIPS/ICML/ICLR 2020-2026 (Oral-weighted)", venues.conference_papers, seed, history_keys)
    cands += R("venues: highly cited NeurIPS/ICML/ICLR <=2019, COLT/ALT, JMLR", venues.influential_papers, seed,
               history_keys)
    for src in config.ALL_FEEDS:
        cands += R(f"{src.bucket}: {src.short}", feeds.fetch_source, src, history_keys, rng)
    return cands


# --------------------------------------------------------------------------- dedupe & merge

BUCKET_RANK = {"scholar_blog": 0, "industry_blog": 1, "business_blog": 2, "venue_paper": 2.5, "scholar_paper": 3,
               "latest": 4, "working_paper": 5, "paper": 6, "classic": 7}
TIER_RANK = {"oral": 0, "spotlight": 1, "poster": 2}


def _words(t: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{3,}", (t or "").lower())} - {"the", "and", "for", "with", "from", "via", "how"}


def similarity(a: str, b: str) -> float:
    wa, wb = _words(a), _words(b)
    return len(wa & wb) / max(1, len(wa | wb))


def dedupe(cands: list[Candidate], history_keys: set[str]) -> list[Candidate]:
    kept: list[Candidate] = []
    index: dict[str, Candidate] = {}
    dropped_hist = 0
    for c in sorted(cands, key=lambda c: BUCKET_RANK.get(c.bucket, 9)):
        keys = c.keys()
        if keys & history_keys:
            dropped_hist += 1
            continue
        twin = next((index[k] for k in keys if k in index), None)
        if twin and twin.kind == "post" and c.kind == "paper":
            # One work as a post and as a paper: the post is the paper's own page or its announcement. The paper
            # is what gets read, in full, so it takes the post's place and the post's annotations move onto it.
            kept[next(i for i, k in enumerate(kept) if k is twin)] = c
            for k, v in list(index.items()):
                if v is twin:
                    index[k] = c
            twin, c = c, twin
        if twin:
            # same work from two sources: keep the richer record, merge annotations
            if len(c.abstract) > len(twin.abstract):
                twin.abstract = c.abstract
            if not twin.institutions and c.institutions:
                twin.institutions = c.institutions
            twin.scholar = twin.scholar or c.scholar
            twin.notes = list(dict.fromkeys(twin.notes + c.notes))
            twin.openalex_id = twin.openalex_id or c.openalex_id
            twin.doi = twin.doi or c.doi
            twin.arxiv_id = twin.arxiv_id or c.arxiv_id
            twin.pdf_url = twin.pdf_url or c.pdf_url
            twin.pdf_urls = list(dict.fromkeys(twin.pdf_urls + [u for u in [c.pdf_url, *c.pdf_urls] if u]))
            twin.tier = twin.tier or c.tier
            for k in keys:
                index.setdefault(k, twin)
            continue
        for k in keys:
            index[k] = c
        kept.append(c)
    log.info("dedupe: %d -> %d candidates (%d already published)", len(cands), len(kept), dropped_hist)
    return kept


def same_title(a: str, b: str) -> bool:
    ka = title_key(a)
    return bool(ka) and ka == title_key(b) or similarity(a, b) >= 0.6


PAGE_MAX_PAPERS = 12       # a page that links more arXiv papers is a list or a roundup, not one paper's page
PAGE_LOOKUP_MAX = 100      # arXiv ids looked up in one request (pages with the fewest links first)


def papers_behind_pages(cands: list[Candidate]) -> list[Candidate]:
    """A post whose title is the title of an arXiv paper it links is that paper's own page (Truthful AI's
    /papers/ pages, a lab announcing a paper): a summary at most, while the reader's rule is that a paper is read
    in full. Such a post becomes the arXiv paper's candidate, and the paper is what gets read."""
    pages = [c for c in cands if c.kind == "post" and 0 < len(c.linked_arxiv) <= PAGE_MAX_PAPERS]
    ids: list[str] = []
    for c in sorted(pages, key=lambda c: len(c.linked_arxiv)):
        more = [a for a in sorted({norm_arxiv(x) for x in c.linked_arxiv} - {None, ""}) if a not in ids]
        if len(ids) + len(more) > PAGE_LOOKUP_MAX:
            break
        ids += more
    if not ids:
        return cands
    found = {m["arxiv_id"]: m for m in safe("arxiv: papers behind posts", arxiv_api.by_ids, ids, default=[]) or []}
    pages_ids = {id(c) for c in pages}
    out: list[Candidate] = []
    for c in cands:
        m = next((found[a] for a in sorted(norm_arxiv(x) for x in c.linked_arxiv)
                  if a in found and same_title(c.title, found[a]["title"])), None) if id(c) in pages_ids else None
        if m is None:
            out.append(c)
            continue
        aid = m["arxiv_id"]
        out.append(Candidate(
            topic=c.topic, bucket="scholar_paper" if c.scholar else "paper", kind="paper", title=m["title"] or c.title,
            url=f"https://arxiv.org/abs/{aid}", venue="arXiv", venue_short="arXiv", source_key=c.source_key,
            authors=m["authors"] or c.authors, institutions=c.institutions, year=m["year"] or c.year,
            published=m["published"] or c.published, abstract=m["abstract"] or c.abstract, arxiv_id=aid,
            pdf_url=f"https://arxiv.org/pdf/{aid}", scholar=c.scholar, notes=list(dict.fromkeys([f"列于 {c.venue}", *c.notes]))))
        log.info("post %s is the page of arXiv %s: the paper is read instead", c.url, aid)
    return out


def merge_blog_and_paper(cands: list[Candidate]) -> list[Candidate]:
    """If a blog post explains a paper that is also in the pool, keep the post (more readable) and
    attach the paper as related_url/related_title; the paper candidate leaves the pool."""
    papers = [c for c in cands if c.kind == "paper" and c.arxiv_id]
    by_arxiv = {norm_arxiv(p.arxiv_id): p for p in papers}
    absorbed: set[int] = set()
    for post in [c for c in cands if c.kind == "post"]:
        match = None
        for aid in post.linked_arxiv:
            p = by_arxiv.get(aid)
            if p and (similarity(post.title, p.title) >= 0.3 or (len(post.linked_arxiv) <= 2 and post.scholar and
                                                                   post.scholar == p.scholar)):
                match = p
                break
        if not match:
            for p in papers:
                if similarity(post.title, p.title) >= 0.6:
                    match = p
                    break
        if match and id(match) not in absorbed:
            absorbed.add(id(match))
            post.related_url = match.url
            post.related_title = match.title
            post.related_arxiv = match.arxiv_id
            post.scholar = post.scholar or match.scholar
            if match.abstract:
                post.notes.append("已合并对应论文（以博客解读为主）")
            if not post.abstract:
                post.abstract = match.abstract
            log.info("merged paper %s into post %s", match.arxiv_id, post.url)
    return [c for c in cands if id(c) not in absorbed]


# --------------------------------------------------------------------------- pool mixing

def _bucket_for(topic: str, c: Candidate) -> str:
    if topic == "llm" and c.bucket == "business_blog":
        return "industry_blog"
    if topic == "llm" and c.bucket in ("latest", "classic", "working_paper"):
        return "paper"
    if topic in ("stat", "econ") and c.bucket == "paper":
        return "latest"
    if topic == "stat" and c.bucket in ("industry_blog", "business_blog"):
        return "scholar_blog"
    if topic == "econ" and c.bucket in ("industry_blog", "scholar_blog"):
        return "business_blog"
    return c.bucket


def _order(bucket: str, items: list[Candidate], rng: random.Random) -> list[Candidate]:
    items = items[:]
    rng.shuffle(items)
    if bucket == "scholar_paper":
        prio = {s.name: s.priority for s in config.CURATED_SCHOLARS}
        items.sort(key=lambda c: (prio.get(c.scholar or "", "regular") != "high", "经典" in " ".join(c.notes)))
    elif bucket == "venue_paper":
        # Orals first, then spotlights; the highly cited classics (no tier) mix in with the posters.
        items.sort(key=lambda c: (TIER_RANK.get(c.tier or "", 2), rng.random()))
    elif bucket in ("latest", "working_paper", "paper", "industry_blog", "scholar_blog", "business_blog"):
        # mostly newest first, with a little randomness so the same feed does not always win
        items.sort(key=lambda c: (c.published or "0000") + f"{rng.random():.3f}", reverse=True)
    return items


def build_pool(cands: list[Candidate], topic: str, rng: random.Random, exclude: set[int] = frozenset()) -> list[Candidate]:
    caps = config.POOL_MIX[topic]
    size = config.POOL_SIZE[topic]
    grouped: dict[str, list[Candidate]] = defaultdict(list)
    for c in cands:
        if c.topic == topic and id(c) not in exclude:
            grouped[_bucket_for(topic, c)].append(c)
    per_source: dict[str, int] = defaultdict(int)
    pool: list[Candidate] = []
    leftovers: list[Candidate] = []

    def source_cap(c: Candidate, bucket: str) -> int:
        if c.source_key.startswith("feed:"):
            return config.MAX_PER_SOURCE.get(bucket, config.MAX_PER_SOURCE["default"])
        if c.source_key.startswith("scholar:"):
            return config.MAX_PER_SOURCE["scholar"]
        return config.MAX_PER_SOURCE["api"]        # one journal / one API query

    for bucket, cap in caps.items():
        taken = 0
        for c in _order(bucket, grouped.get(bucket, []), rng):
            if taken < cap and per_source[c.source_key] < source_cap(c, bucket):
                pool.append(c)
                per_source[c.source_key] += 1
                taken += 1
            else:
                leftovers.append(c)
    for bucket, items in grouped.items():
        if bucket not in caps:
            leftovers.extend(items)
    rng.shuffle(leftovers)
    for c in leftovers:  # fill remaining room, still limiting any single source
        if len(pool) >= size:
            break
        if per_source[c.source_key] < source_cap(c, _bucket_for(topic, c)) + 1:
            pool.append(c)
            per_source[c.source_key] += 1
    pool = pool[:size]
    rng.shuffle(pool)
    counts = defaultdict(int)
    for c in pool:
        counts[_bucket_for(topic, c)] += 1
    level = log.warning if len(pool) < config.POOL_MIN[topic] else log.info
    level("pool %s: %d candidates %s", topic, len(pool), dict(counts))
    return pool


# --------------------------------------------------------------------------- full text available?

def _pdf_ok(c: Candidate) -> bool:
    """Try the paper's PDF links in order (a few bytes each); the first that really serves a PDF becomes
    c.pdf_url. Publisher "PDF" links often answer with a login page or a 403."""
    urls = list(dict.fromkeys(u for u in [c.pdf_url, *c.pdf_urls] if u))
    for url in urls:
        try:
            head, _ctype, _final = probe(url, accept="application/pdf,*/*;q=0.5", timeout=20)
        except FetchError:
            continue
        if head[:5] == b"%PDF-":
            c.pdf_url, c.pdf_urls = url, [u for u in urls if u != url]
            return True
    return False


def _public_text(c: Candidate) -> bool:
    """A paywalled post counts only if its public page carries the whole text; that text is kept for the writer."""
    from .fulltext import _page

    text = safe(f"page:{c.url}", _page, c.url, default="") or ""
    if len(text) >= config.TEASER_MIN_CHARS:
        c.content = text
        c.teaser_only = False          # the public page has the whole text
        return True
    return False


def fulltext_ready(cands: list[Candidate], report: SourceReport | None = None) -> list[Candidate]:
    """The reader's rule: an article is only ever written from the complete text, so the editor only sees
    candidates whose full text can be read. arXiv papers and ordinary posts pass (their text is fetched once
    picked); any other paper needs a PDF copy that really downloads; a paywalled post needs a public page
    with the whole text. Papers known only by an abstract are dropped."""
    keep: list[Candidate] = []
    checks: list[tuple[Candidate, object]] = []
    dropped = 0
    for c in cands:
        if c.kind == "post":
            if c.teaser_only and len(c.content or "") < config.TEASER_MIN_CHARS:
                checks.append((c, _public_text))
            else:
                keep.append(c)
        elif c.arxiv_id:
            keep.append(c)
        elif c.pdf_url or c.pdf_urls:
            checks.append((c, _pdf_ok))
        else:
            dropped += 1
    started = time.monotonic()
    ok = 0
    if checks:
        pool = ThreadPoolExecutor(max_workers=config.PROBE_WORKERS)
        futures = {pool.submit(fn, c): c for c, fn in checks}
        done, not_done = wait(futures, timeout=config.PROBE_SECONDS)
        pool.shutdown(wait=False, cancel_futures=True)
        for f in done:
            try:
                passed = f.result()
            except Exception as e:                    # one odd server must not sink the whole check
                log.debug("full-text check failed for %s: %s", futures[f].url, e)
                passed = False
            if passed:
                keep.append(futures[f])
                ok += 1
        dropped += len(checks) - ok
        if not_done:
            log.warning("full-text check: %d link(s) not answered within %ds, left out", len(not_done),
                        config.PROBE_SECONDS)
    order = {id(c): i for i, c in enumerate(cands)}
    keep.sort(key=lambda c: order[id(c)])
    log.info("full text: %d of %d candidates readable in full (%d of %d checked links ok, %.0fs); %d dropped",
             len(keep), len(cands), ok, len(checks), time.monotonic() - started, dropped)
    if report is not None:
        report.rows.append(("full-text check (papers need a downloadable PDF or arXiv; paywalled posts a public page)",
                            "ok", len(keep), f"{dropped} dropped: abstract only, PDF link broken or paywalled"))
    return keep


def build_pools(seed: int, history_keys: set[str], rng: random.Random, report: SourceReport) -> dict[str, list[Candidate]]:
    cands = gather(seed, rng, report, history_keys)
    cands = papers_behind_pages(cands)
    cands = dedupe(cands, history_keys)
    cands = merge_blog_and_paper(cands)
    cands = [c for c in cands if title_key(c.title) and (c.abstract or c.content or c.teaser_only)]
    cands = fulltext_ready(cands, report)
    return {t: build_pool(cands, t, rng) for t in config.TOPICS}


def recent_enough(c: Candidate, days: int) -> bool:
    if not c.published:
        return False
    try:
        return dt.date.fromisoformat(c.published[:10]) >= today_et() - dt.timedelta(days=days)
    except ValueError:
        return False
