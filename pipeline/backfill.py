"""AI papers already on the site: their OpenReview record, looked up again until the venue has decided.

An article written before the OpenReview lookup existed, or while its paper was still under review, gets what a new
article gets: the venue that accepted the paper (an arXiv preprint shown as "NeurIPS 2026 · Poster"), the link to the
forum and, when the reviews are public, the "what the reviewers said" subsection at the end of section 4 of both
detailed versions. That subsection is written from the public record alone, with the article as context; nothing
else in the article changes. A record that changed later (a decision, more reviews) is written again.

Runs with --reviews (the workflow's `reviews` action) and at the end of every daily run.
"""
from __future__ import annotations

import datetime as dt
import json

from . import config, prompts, store
from .http import safe
from .llm import LLMError, LLMStop
from .models import Candidate
from .sources import arxiv as arxiv_api
from .sources import openreview
from .util import log, today_et, truncate
from .validate import Problem, fix_subheadings, math_spans, review_problems, source_numbers, ungrounded_numbers
from .writer import apply_review_record


def _date(text: str | None) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(text)[:10])
    except (TypeError, ValueError):
        return None


TRIES = 3            # attempts at a subsection that did not pass its checks, one per run


def settled(record: dict | None) -> bool:
    """Nothing more to wait for: the venue has decided (accepted, or a decision such as a rejection) and the reviews
    are public. An accepted paper whose reviews are not out (yet, or at all: ICML before 2025) is looked at again."""
    return bool(record and (record.get("accepted") or record.get("decision"))
                and (record.get("reviews") or record.get("responses")))


def due(article: dict, today: dt.date) -> bool:
    """An AI paper on the site whose OpenReview record was never looked up, whose subsection is still owed, or whose
    record is unsettled and a week old (for REVIEW_GIVE_UP_DAYS after the article)."""
    s = article.get("source") or {}
    if article.get("sample") or article.get("topic") != "llm" or s.get("kind") != "paper":
        return False
    last = _date(s.get("openreview_checked"))
    if last is None or s.get("openreview_todo"):
        return True
    written = _date(article.get("date")) or last
    return (not settled(s.get("openreview")) and (today - written).days <= config.REVIEW_GIVE_UP_DAYS
            and (today - last).days >= config.REVIEW_RECHECK_DAYS)


def candidate(article: dict, abstract: str = "") -> Candidate:
    s = article.get("source") or {}
    return Candidate(topic="llm", bucket="paper", kind="paper", title=s.get("title") or "",
                     url=article.get("source_url") or "", venue=s.get("venue") or "",
                     venue_short=s.get("venue_short") or "", source_key=s.get("origin") or "site", abstract=abstract,
                     doi=s.get("doi"), arxiv_id=s.get("arxiv_id"),
                     openreview_id=openreview.forum_id((s.get("openreview") or {}).get("url")))


def has_section(article: dict) -> bool:
    return all(config.REVIEW_HEADINGS[lang] in [line.strip() for line in ((article.get(lang) or {}).get("detailed") or "").split("\n")]
               for lang in ("zh", "en"))


def put_section(detailed: str, section: str, heading: str) -> str:
    """The subsection at the end of section 4 (the last "## " section), replacing an earlier one."""
    lines = detailed.rstrip().split("\n")
    if heading in [line.strip() for line in lines]:
        i = [line.strip() for line in lines].index(heading)
        j = next((k for k in range(i + 1, len(lines)) if lines[k].startswith(("## ", "### "))), len(lines))
        lines = lines[:i] + lines[j:]
        while lines and not lines[-1].strip():
            lines.pop()
    h2 = [i for i, line in enumerate(lines) if line.startswith("## ")]
    end = h2[4] if len(h2) > 4 else len(lines)       # section 4 ends where a fifth one would start
    block = section.strip().split("\n")
    before = lines[:end]
    while before and not before[-1].strip():
        before.pop()
    return "\n".join(before + [""] + block + ([""] + lines[end:] if lines[end:] else []))


def _section_problems(text: str, lang: str, grounding: set[str]) -> list[Problem]:
    head = config.REVIEW_HEADINGS[lang]
    probs = []
    lines = [line for line in text.strip().split("\n") if line.strip()]
    if not lines or lines[0].strip() != head:
        probs.append(Problem(f"review_{lang} 必须以一行“{head}”开头"))
    if any(line.startswith("#") for line in lines[1:]):
        probs.append(Problem(f"review_{lang} 只要这一个小标题，下面不再分小标题"))
    body = "\n".join(lines[1:])
    if len(body.strip()) < (60 if lang == "zh" else 200):
        probs.append(Problem(f"review_{lang} 太短：用一到两段（约 4–8 句）概括审稿意见、作者回应和结果"))
    if "http://" in body or "https://" in body or "www." in body:
        probs.append(Problem(f"review_{lang} 不能包含链接或网址"))
    if math_spans(body):
        probs.append(Problem(f"review_{lang} 不写公式"))
    bad = ungrounded_numbers(body, grounding, strict=True)
    if bad:
        probs.append(Problem(f"review_{lang} 中这些数字在审稿记录和文章里都找不到：{', '.join(bad[:12])}。请删除或改为记录里的准确数字"))
    return probs


def write_section(llm, article: dict, forum: openreview.Forum) -> bool:
    """The reviewers subsection for both detailed versions (one Claude call, one revision at most). False when it
    did not pass its checks: the article is then left as it was."""
    material = forum.material()
    zh, en = article.get("zh") or {}, article.get("en") or {}
    user = prompts.REVIEW_SECTION.format(title=(article.get("source") or {}).get("title") or "",
                                         zh_detailed=zh.get("detailed") or "", en_detailed=en.get("detailed") or "",
                                         reviews=material)
    grounding = source_numbers(material + "\n" + (zh.get("detailed") or "") + "\n" + (en.get("detailed") or ""))
    messages = [{"role": "user", "content": user}]
    for attempt in range(2):
        out = llm.json("reviews", system=prompts.WRITER_SYSTEM, messages=messages,
                       schema=prompts.review_section_schema(), effort=config.EFFORT["reviews"],
                       max_tokens=config.MAX_TOKENS["reviews"])
        texts = {lang: fix_subheadings((out.get(f"review_{lang}") or "").strip(), lang) for lang in ("zh", "en")}
        probs = [p for lang in ("zh", "en") for p in _section_problems(texts[lang], lang, grounding)]
        if not probs:
            new = {lang: put_section((article.get(lang) or {}).get("detailed") or "", texts[lang],
                                     config.REVIEW_HEADINGS[lang]) for lang in ("zh", "en")}
            trial = {**article, "zh": {**zh, "detailed": new["zh"]}, "en": {**en, "detailed": new["en"]}}
            probs = review_problems(trial)
            if not probs:
                article["zh"]["detailed"], article["en"]["detailed"] = new["zh"], new["en"]
                return True
        log.info("reviews: draft %d for %s has %d issue(s): %s", attempt + 1, article["id"], len(probs),
                 "; ".join(p.msg for p in probs)[:400])
        messages = messages + [
            {"role": "assistant", "content": json.dumps(out, ensure_ascii=False)},
            {"role": "user", "content": prompts.WRITER_REVISE.format(problems="\n".join(f"- {p.msg}" for p in probs))},
        ]
    log.warning("reviews: gave up on the subsection for %s", article["id"])
    return False


def _changed(old: dict | None, new: dict) -> bool:
    keys = ("reviews", "responses", "decision", "accepted")
    return any((old or {}).get(k) != new.get(k) for k in keys)


def run(llm, *, today: dt.date | None = None, limit_writes: int | None = None, time_ok=lambda: True,
        dry: bool = False) -> list[dict]:
    """Look up the due articles' forums and bring them up to date; saves the site data unless dry. Returns one row
    per article looked at: {"id", "title", "status"}. A used-up plan or a failed sign-in (LLMStop) ends the run
    after what was done so far is saved."""
    today = today or today_et()
    corpus = store.load_corpus()
    todo = [a for a in corpus if due(a, today)]
    if not todo:
        log.info("reviews: no AI article on the site is due for an OpenReview check")
        return []
    ids = [a["source"]["arxiv_id"] for a in todo if (a.get("source") or {}).get("arxiv_id")]
    found = safe("arxiv: abstracts for OpenReview", arxiv_api.by_ids, ids, default=[]) if ids else []
    abstracts = {m["arxiv_id"]: m["abstract"] for m in found or []}
    writes_left = config.REVIEW_WRITES_PER_RUN if limit_writes is None else limit_writes
    rows: list[dict] = []
    touched = False
    stopped: LLMStop | None = None
    for a in todo:
        s = a["source"]
        row = {"id": a["id"], "title": truncate(s.get("title") or "", 80), "status": ""}
        rows.append(row)
        if not time_ok():
            row["status"] = "not checked (time)"
            break
        c = candidate(a, abstracts.get(s.get("arxiv_id") or "", ""))
        forum = safe(f"openreview:{c.url}", openreview.lookup, c, default=None)
        old = s.get("openreview")
        record = forum.summary() if forum else None
        if (forum and not forum.public_review and has_section(a) and old and old.get("url") != record["url"]
                and (old.get("reviews") or old.get("responses"))):
            # The subsection was written from another forum's public review (a workshop's, say) and the venue that
            # accepted the paper published none (ICML before 2025): keep the link to the reviews, show the venue.
            record = {**old, **({"accepted": record["accepted"]} if record.get("accepted") else {})}
        apply_review_record(s, record, today.isoformat())
        touched = True
        if forum is None:
            row["status"] = "no forum with a public review or an acceptance"
            continue
        accepted = (record.get("accepted") or {}).get("venue")
        row["status"] = forum.venue + (f" -> shown as {accepted}" if accepted else "")
        if not forum.public_review:
            s.pop("openreview_todo", None)
            continue
        if has_section(a) and not _changed(old, record) and not s.get("openreview_todo"):
            row["status"] += " · reviewers subsection up to date"
            continue
        if writes_left <= 0 or not time_ok():
            row["status"] += " · subsection left for the next run"
            s["openreview_todo"] = s.get("openreview_todo") or TRIES
            continue
        writes_left -= 1
        rewrite = has_section(a)
        try:
            ok = write_section(llm, a, forum)
        except LLMStop as e:
            stopped = e
            row["status"] += f" · stopped ({e.reason})"
            s["openreview_todo"] = s.get("openreview_todo") or TRIES
            break
        except LLMError as e:
            log.warning("reviews: Claude failed for %s: %s", a["id"], e)
            ok = False
        if ok:
            s.pop("openreview_todo", None)
            row["status"] += f" · reviewers subsection {'rewritten' if rewrite else 'added'}"
        else:
            left = (s.get("openreview_todo") or TRIES) - 1
            if left > 0:
                s["openreview_todo"] = left
            else:
                s.pop("openreview_todo", None)
            row["status"] += " · subsection did not pass its checks" + (" (tried again next run)" if left > 0 else "")
    for r in rows:
        log.info("reviews: %s · %s · %s", r["id"], r["title"], r["status"])
    if touched and not dry:
        store.save_corpus(corpus)
    if stopped:
        raise stopped
    return rows
