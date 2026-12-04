"""Daily run: taste profile -> candidate pools -> per-slot 60/40 editor -> source text -> writer -> publish.

    python -m pipeline.run_daily                      # normal run (today's ET date)
    python -m pipeline.run_daily --respect-schedule   # cron mode: no-op before 05:00 ET / if already published
    python -m pipeline.run_daily --mock               # offline LLM stand-in, implies --dry-run
    python -m pipeline.run_daily --dry-run --out x.json
    python -m pipeline.run_daily --extra 1 --topic llm  # the reader's 「再来一篇」: add one article to the
                                                      # latest edition (any = random topic, classic = a
                                                      # stat/econ paper at least CLASSIC_MIN_AGE years old)
"""
from __future__ import annotations

import argparse
import os
import random
import secrets
import sys
from pathlib import Path

from . import config, editor, fulltext, prompts, schedule, store, taste, writer
from .candidates import SourceReport, build_pools
from .llm import LLMError, make_client
from .util import ROOT, iso_utc, log, setup_logging, today_et, truncate, write_json


def research_notes(llm, c, st) -> None:
    meta = "\n".join(f"- {k}: {v}" for k, v in c.meta_for_writer().items() if v)
    prompt = prompts.RESEARCH_PROMPT.format(kind_zh="论文" if c.kind == "paper" else "文章", meta=meta,
                                            abstract=truncate(st.abstract or st.body, 3000) or "（无）")
    try:
        notes, urls = llm.research(prompt, system=prompts.RESEARCH_SYSTEM)
    except LLMError as e:
        log.warning("research step failed: %s", e)
        return
    if notes and "未查到" not in notes[:40]:
        st.notes = notes
        st.note_urls = urls
        log.info("research: %d chars of verification notes from %d urls", len(notes), len(urls))


def fill_topic(llm, topic: str, pool, taste_md: str, rng: random.Random, date: str, used_keys: set[str],
               log_rows: list[dict], quota: int | None = None, classic_min: int | None = None) -> list[dict]:
    quota = config.DAILY_QUOTA[topic] if quota is None else quota
    classic_min = config.CLASSIC_MIN_PER_DAY.get(topic, 0) if classic_min is None else classic_min
    picks: list[editor.Pick] = []
    articles: list[dict] = []
    exclude: set[int] = set()
    for slot in range(quota):
        mode = editor.draw_mode(rng)                      # independent 60/40 draw for every pick
        for attempt in range(config.MAX_CANDIDATE_ATTEMPTS):
            # Classic floor: once the remaining slots are only just enough, they go to classics. The last
            # attempt of a slot is open to every candidate, so a slot is never lost to the rule.
            need = classic_min - sum(1 for p in picks if p.candidate.is_classic)
            remaining = quota - len(picks)
            classic_only = need > 0 and remaining <= need and attempt < config.MAX_CANDIDATE_ATTEMPTS - 1
            try:
                pick = editor.pick_one(llm, topic, pool, exclude=exclude, mode=mode, taste_md=taste_md, picked=picks,
                                       classic_only=classic_only)
            except LLMError as e:
                log.warning("editor failed for %s slot %d: %s", topic, slot + 1, e)
                pick = None
            if pick is None:
                break
            exclude.add(pick.index)
            c = pick.candidate
            row = {"topic": topic, "slot": slot + 1, "mode": mode, "title": c.title, "url": c.url, "status": ""}
            log_rows.append(row)
            if c.keys() & used_keys:
                row["status"] = "duplicate"
                continue
            st = fulltext.acquire(c)
            if c.teaser_only and len(st.body) < 1500:
                row["status"] = "paywalled teaser only"
                continue
            if st.real_chars < config.RESEARCH_BELOW_CHARS and config.ENABLE_WEB_RESEARCH and not llm.mock:
                research_notes(llm, c, st)
            if st.real_chars + len(st.notes) < config.MIN_SOURCE_CHARS:
                row["status"] = f"insufficient source text ({st.real_chars} chars)"
                continue
            try:
                art = writer.write(llm, pick, st, date)
            except LLMError as e:
                log.warning("writer failed: %s", e)
                art = None
            if not art:
                row["status"] = "quality gate"
                continue
            row["status"] = f"published ({st.evidence})"
            articles.append(art)
            picks.append(pick)
            used_keys |= c.keys()
            break
        else:
            log.warning("%s slot %d: no candidate passed after %d attempts", topic, slot + 1, config.MAX_CANDIDATE_ATTEMPTS)
    return articles


def step_summary(date: str, articles: list[dict], rows: list[dict], report: SourceReport, usage: str, seed: int,
                 extra: bool = False) -> str:
    head = f"## Between Stations · {'extra article for the ' if extra else ''}{date}{' edition' if extra else ''}"
    lines = [head, "", f"Pool seed: `{seed}` · {len(articles)} article(s) · {usage}", "",
             "| topic | slot | mode | candidate | status |", "|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['topic']} | {r['slot']} | {r['mode']} | [{r['title'][:70]}]({r['url']}) | {r['status']} |")
    lines += ["", report.markdown()]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", help="edition date YYYY-MM-DD (default: today in America/New_York)")
    ap.add_argument("--force", action="store_true", help="regenerate even if the edition already exists")
    ap.add_argument("--respect-schedule", action="store_true", help="exit quietly before 05:00 ET or when published")
    ap.add_argument("--mock", action="store_true", help="no LLM calls (deterministic stand-in); implies --dry-run")
    ap.add_argument("--write", action="store_true", help="with --mock: still write site/data (tests only)")
    ap.add_argument("--dry-run", action="store_true", help="do not write site/data, history.json or taste_profile.md")
    ap.add_argument("--topics", default=",".join(config.TOPICS), help="comma-separated subset, e.g. llm")
    ap.add_argument("--seed", type=int, help="pool seed (default: a fresh random number)")
    ap.add_argument("--out", help="where a dry run writes the generated edition JSON")
    ap.add_argument("--extra", type=int, default=0, metavar="N",
                    help=f"add N (1-{config.EXTRA_MAX}) more articles to the latest published edition")
    ap.add_argument("--topic", default="any", choices=["any", "classic", *config.TOPICS],
                    help="with --extra: the topic (any = a random one; classic = an older stat/econ classic)")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    setup_logging(args.verbose)

    extra = max(0, min(args.extra, config.EXTRA_MAX))
    if extra:
        # 「再来一篇」: the new article joins the edition being read, so tomorrow's run is unaffected.
        date = store.latest_real_date()
        if not date:
            log.error("No edition has been published yet: run the daily edition first.")
            return 1
    else:
        date = args.date or today_et().isoformat()
        if args.respect_schedule and not args.date:
            ok, why = schedule.due()
            if not ok:
                log.info("Nothing to do: %s.", why)
                return 0
        if store.edition_exists(date) and not args.force:
            log.info("Edition %s already published; use --force to regenerate.", date)
            return 0

    dry = args.dry_run or (args.mock and not args.write)
    seed = args.seed or (secrets.randbelow(2**31 - 2) + 1)          # today's random number (sample seed)
    rng = random.Random(seed)
    if extra:
        topics = {"any": list(config.TOPICS), "classic": ["stat", "econ"]}.get(args.topic, [args.topic])
        rng.shuffle(topics)                  # "any": a random topic; the others only if it yields nothing
    else:
        topics = [t for t in args.topics.split(",") if t in config.TOPICS]
    log.info("%s %s · topics %s · seed %d · %s%s", f"Extra x{extra} for edition" if extra else "Edition", date,
             topics, seed, "MOCK " if args.mock else "", "DRY RUN" if dry else "")
    try:
        llm = make_client(args.mock, seed)
        if not llm.mock:
            llm.model          # resolve now, so a bad key or model fails before any source is fetched
    except LLMError as e:
        log.error("%s", e)
        return 2

    history = store.load_history()
    if args.force and not extra:
        store.forget_date(history, date)
    hkeys = store.history_keys(history)

    try:
        taste_md = taste.update(llm, history) if not dry or args.mock else taste.current_profile()
    except LLMError as e:
        log.warning("taste profile update failed (%s); using the previous profile", e)
        taste_md = taste.current_profile()

    report = SourceReport()
    pools = build_pools(seed, hkeys, rng, report)
    rows: list[dict] = []
    used: set[str] = set()
    articles: list[dict] = []
    for topic in topics:
        if not pools.get(topic):
            log.error("pool %s is empty: skipping topic today", topic)
            continue
        if extra:
            want_now = extra - len(articles)
            articles += fill_topic(llm, topic, pools[topic], taste_md, rng, date, used, rows, quota=want_now,
                                   classic_min=want_now if args.topic == "classic" else 0)
            if len(articles) >= extra:
                break
        else:
            articles += fill_topic(llm, topic, pools[topic], taste_md, rng, date, used, rows)
    if extra:
        # The reader's page finds "its" article by the Actions run that wrote it.
        stamp = {"at": iso_utc(), "run": os.environ.get("GITHUB_RUN_ID") or None}
        for a in articles:
            a["extra"] = dict(stamp)

    summary = step_summary(date, articles, rows, report, llm.usage.summary(), seed, extra=bool(extra))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(summary + "\n")
    log.info(llm.usage.summary())
    want = extra or sum(config.DAILY_QUOTA[t] for t in topics)
    log.info("generated %d/%d articles", len(articles), want)

    if dry:
        out = Path(args.out) if args.out else ROOT / "build" / f"dry-run-{date}.json"
        write_json(out, {"date": date, "seed": seed, "articles": articles, "log": rows})
        log.info("dry run: wrote %s (site/data untouched)", out)
        return 0 if articles else 1
    if not articles:
        log.error("no article passed the quality gate today; nothing published")
        return 1
    index = store.publish_extra(date, articles) if extra else store.publish_edition(date, articles)
    store.remember(history, articles)
    store.save_history(history)
    log.info("published: %s", store.summarize_index(index))
    return 0


if __name__ == "__main__":
    sys.exit(main())
