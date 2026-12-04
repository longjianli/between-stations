"""Step 2: bilingual x dual-depth article from the real source text, with a validation/revision loop."""
from __future__ import annotations

import json

from . import config, prompts
from .editor import Pick
from .fulltext import SourceText
from .util import iso_utc, log, sha, today_et
from .validate import (check, clean_article_text, hard_failures, literature_problems, measure, min_reading_notes,
                       reading_problems, review_problems)

MODE_LABEL = {"exploit": "偏好精选（exploit）", "explore": "随机探索（explore）", "reader": "读者指定"}


def article_id(date: str, pick: Pick) -> str:
    return f"{date.replace('-', '')}-{pick.candidate.topic}-{sha(pick.candidate.url, 6)}"


def assemble(out: dict, pick: Pick, st: SourceText, date: str) -> dict:
    c = pick.candidate
    source = {
        "kind": c.kind,
        "title": c.title,
        "venue": c.venue,
        "venue_short": c.venue_short or c.venue,
        "authors": c.authors[:12],
        "institutions": c.institutions[:4],
        "year": c.year,
        "published": c.published or (f"{c.year}-01-01" if c.year else None),
        "doi": c.doi if c.doi and not c.doi.startswith("10.48550/") else None,
        "arxiv_id": c.arxiv_id or c.related_arxiv,
        "openalex_id": c.openalex_id,
        "pdf_url": c.pdf_url,
        "origin": c.source_key,
    }
    if c.tier:
        source["tier"] = c.tier                 # oral / spotlight / poster at NeurIPS, ICML, ICLR
    if c.related_url:
        source["related_url"] = c.related_url
        source["related_title"] = c.related_title
    if c.scholar:
        source["scholar"] = c.scholar
    art = {
        "id": article_id(date, pick),
        "date": date,
        "topic": c.topic,
        "selection_mode": pick.mode,
        "editor_reason": pick.reason,
        "editor_reason_en": pick.reason_en,
        "source_url": c.url,
        "source": source,
        "evidence": st.evidence,                 # always "fulltext" now: nothing is written from an abstract
        "tags_zh": [t.strip() for t in out.get("tags_zh", []) if t.strip()][:3],
        "tags_en": [t.strip() for t in out.get("tags_en", []) if t.strip()][:3],
        "zh": {"title": out["zh"]["title"], "summary": out["zh"]["summary"],
               "accessible": out["zh"]["accessible_md"], "detailed": out["zh"]["detailed_md"]},
        "en": {"title": out["en"]["title"], "summary": out["en"]["summary"],
               "accessible": out["en"]["accessible_md"], "detailed": out["en"]["detailed_md"]},
        "generated_at": iso_utc(),
        "model": "pipeline",
    }
    if pick.subtopic:
        art["subtopic"] = pick.subtopic
    if out.get("topic") != c.topic:
        art["_topic_mismatch"] = out.get("topic")
    return art


def apply_review_record(source: dict, record: dict | None, checked: str) -> None:
    """The paper's OpenReview record goes with the article: the forum link and, once the paper is accepted, the venue
    it is shown with ("NeurIPS 2026", poster). The copy that was read (often arXiv) stays in source.read."""
    source["openreview_checked"] = checked
    if not record:
        return
    source["openreview"] = dict(record)
    accepted = record.get("accepted") or {}
    if accepted.get("venue"):
        source["venue"] = source["venue_short"] = accepted["venue"]
        if accepted.get("tier"):
            source["tier"] = accepted["tier"]


def _lengths(article: dict) -> str:
    """Natural length of each version, for the log (zh: characters, en: words)."""
    parts = []
    for lang, unit in (("zh", "字"), ("en", "words")):
        block = article.get(lang) or {}
        parts.append(f"{lang} {measure(lang, block.get('accessible') or '')}/{measure(lang, block.get('detailed') or '')} {unit}")
    return " · ".join(parts)


def write(llm, pick: Pick, st: SourceText, date: str) -> dict | None:
    c = pick.candidate
    meta = json.dumps(c.meta_for_writer(), ensure_ascii=False, indent=1)
    reviews = bool(st.reviews)                          # AI papers with a public review on OpenReview
    user = prompts.WRITER_SPEC + "\n\n" + prompts.WRITER_SITE_RULES.format(
        topic=c.topic, mode_label=MODE_LABEL[pick.mode], reason=pick.reason or "（无）", meta=meta,
        min_notes=min_reading_notes(len(st.body), st.kind),
        literature_rules=prompts.WRITER_LITERATURE_PAPER if c.kind == "paper" else "",
        review_rules=prompts.WRITER_REVIEWS if reviews else "",
        source_text=st.compose())
    grounding = st.compose() + "\n" + meta
    messages = [{"role": "user", "content": user}]
    article = None
    for attempt in range(3):  # first draft + at most two revisions
        out = llm.json("writer", system=prompts.WRITER_SYSTEM, messages=messages, schema=prompts.writer_schema(),
                       effort=config.EFFORT["writer"], max_tokens=config.MAX_TOKENS["writer"])
        article = assemble(out, pick, st, date)
        clean_article_text(article)
        # Read it all first: the reading notes must quote every part of the main text (validate.reading_problems).
        reading, cov = reading_problems(out.get("reading_notes"), st.body, st.kind)
        log.info("writer: draft %d reading notes: %s", attempt + 1, cov.summary())
        article["source"]["read"] = {"pages": st.pages, "chars": len(st.body), "sections": cov.found}
        if st.url:
            article["source"]["read"]["url"] = st.url      # the copy that was read (arXiv, an author's PDF...)
        if c.kind == "paper" and c.topic == "llm":     # their OpenReview forum was looked up (fulltext.peer_review)
            apply_review_record(article["source"], st.openreview, today_et().isoformat())
        problems = reading + check(article, grounding, expected_topic=c.topic)
        if c.kind == "paper":
            problems += literature_problems(article)
        if reviews:
            problems += review_problems(article)
        if article.pop("_topic_mismatch", None) is not None:
            article["topic"] = c.topic
        hard = hard_failures(problems)
        to_fix = [p for p in problems if not p.note]
        if not to_fix or (not hard and attempt >= 1):
            if problems:
                log.info("writer: accepting with minor issues: %s", "; ".join(p.msg for p in problems)[:300])
            log.info("writer: draft %d accepted · %s", attempt + 1, _lengths(article))
            return article
        log.info("writer: draft %d has %d issue(s) to fix (%d hard): %s", attempt + 1, len(to_fix), len(hard),
                 "; ".join(p.msg for p in problems)[:500])
        if attempt == 2:
            break
        messages = messages + [
            {"role": "assistant", "content": json.dumps(out, ensure_ascii=False)},
            {"role": "user", "content": prompts.WRITER_REVISE.format(problems="\n".join(f"- {p.msg}" for p in problems))},
        ]
    log.warning("writer: giving up on %s (quality gate)", c.url)
    return None
