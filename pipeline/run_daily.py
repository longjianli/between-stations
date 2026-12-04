"""Daily run: taste profile -> candidate pools -> per-slot 60/40 editor -> source text -> writer -> publish.

    python -m pipeline.run_daily                      # normal run (today's ET date)
    python -m pipeline.run_daily --respect-schedule   # cron mode: no-op before 05:00 ET / if already published
    python -m pipeline.run_daily --mock               # offline LLM stand-in, implies --dry-run
    python -m pipeline.run_daily --dry-run --out x.json
    python -m pipeline.run_daily --extra 1 --topic llm  # the reader's 「再来一篇」: add one article to the
                                                      # latest edition (any = random topic, classic = a
                                                      # stat/econ paper at least CLASSIC_MIN_AGE years old)
    python -m pipeline.run_daily --removals-only      # only delete what the reader removed in the app
    python -m pipeline.run_daily --add "econ 10.1093/restud/rdag130 https://example.org/paper.pdf; llm 2611.10110"
                                                      # papers the reader names, added to the latest edition
                                                      # (TOPIC ID [PDF_URL]; see pipeline/manual.py)

Every real run first deletes the articles the reader removed in the app (feedback.json "removed").

Every run has a time budget (config.RUN_BUDGET_MIN, or --budget-min): a slow API, a used-up plan or a failed
sign-in ends it early with a reason code (GitHub step output `stop`, shown by the reader's 「再来一篇」).
"""
from __future__ import annotations

import argparse
import os
import random
import secrets
import sys
from pathlib import Path

from . import backfill, config, editor, fulltext, manual, prompts, schedule, store, taste, writer
from .candidates import SourceReport, build_pools
from .llm import Budget, LLMError, LLMStop, OutOfTime, make_client
from .util import ROOT, iso_utc, log, setup_logging, sha, today_et, truncate, write_json


def apply_reader_removals() -> int:
    """Articles the reader deleted in the app (feedback.json "removed") come off the site at the start of every
    real run; history keeps them, marked removed, so they are never picked again."""
    history = store.load_history()
    gone = store.apply_removals(history, taste.load_removed())
    if gone:
        store.save_history(history)
        log.info("deleted %d article(s) the reader removed in the app", len(gone))
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
                f.write(f"removed={len(gone)}\n")
    return len(gone)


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
    try:
        _fill_slots(llm, topic, pool, taste_md, rng, date, used_keys, log_rows, quota, classic_min, picks, articles, exclude)
    except LLMStop as e:
        e.partial = getattr(e, "partial", []) + articles   # finished articles still get published
        raise
    return articles


def _fill_slots(llm, topic, pool, taste_md, rng, date, used_keys, log_rows, quota, classic_min, picks, articles,
                exclude) -> None:
    for slot in range(quota):
        mode = editor.draw_mode(rng)                      # independent 60/40 draw for every pick
        for attempt in range(config.MAX_CANDIDATE_ATTEMPTS):
            if llm.budget.left() < config.MIN_SECONDS_FOR_ARTICLE:
                raise OutOfTime(f"{topic} slot {slot + 1}: less than {config.MIN_SECONDS_FOR_ARTICLE // 60} minutes "
                                f"of the run's {llm.budget.minutes:g}-minute budget left; not starting another article")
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
            if not st.complete:          # the reader's rule: never write from an abstract or a teaser
                row["status"] = f"no full text ({truncate(st.why, 90)})"
                continue
            if (c.kind == "post" and len(st.body) < config.RESEARCH_BELOW_CHARS and config.ENABLE_WEB_RESEARCH
                    and not llm.mock):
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
            row["status"] = "published (read in full: " + (f"{st.pages} pages" if st.pages else f"{len(st.body)} chars") + ")"
            articles.append(art)
            picks.append(pick)
            used_keys |= c.keys()
            break
        else:
            log.warning("%s slot %d: no candidate passed after %d attempts", topic, slot + 1, config.MAX_CANDIDATE_ATTEMPTS)


def step_summary(date: str, articles: list[dict], rows: list[dict], report: SourceReport | None, usage: str, seed: int,
                 extra: bool = False, stop: tuple[str, str] | None = None, head: str | None = None) -> str:
    head = head or f"## Between Stations · {'extra article for the ' if extra else ''}{date}{' edition' if extra else ''}"
    lines = [head, ""]
    if stop:
        lines += [f"> **Stopped early ({stop[0]}):** {stop[1]}", ""]
    lines += [f"Pool seed: `{seed}` · {len(articles)} article(s) · {usage}", "",
              "| topic | slot | mode | candidate | status |", "|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['topic']} | {r['slot']} | {r['mode']} | [{r['title'][:70]}]({r['url']}) | {r['status']} |")
    if report is not None:
        lines += ["", report.markdown()]
    return "\n".join(lines)


STOP_HINTS = {
    "usage-limit": "The Claude plan's usage limit is used up; it works again after the reset time in the message.",
    "auth": "Claude Code could not sign in; create a new token with `claude setup-token` and update the secret.",
    "out-of-time": "Claude answered too slowly; the run stopped at its time budget.",
    "busy": "Claude did not answer in time (slow or overloaded); try again later.",
    "no-article": "No candidate passed the quality checks this time.",
    "no-edition": "No edition has been published yet.",
    "bad-request": "The papers could not be read: give each as TOPIC ID [PDF_URL], several separated by \";\".",
}


def report_stop(reason: str, message: str, *, error: bool = True) -> None:
    """Tell the workflow (and through it the reader's 「再来一篇」) why this run ended early."""
    (log.error if error else log.warning)("stopped early (%s): %s", reason, message)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"stop={reason}\n")
    if os.environ.get("GITHUB_ACTIONS"):
        text = f"{STOP_HINTS.get(reason, '')} {message}".strip()
        text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")[:900]
        print(f"::{'error' if error else 'warning'} title=Stopped early ({reason})::{text}", flush=True)


def run_reviews(args, dry: bool) -> int:
    """--reviews: bring the OpenReview record of the AI papers on the site up to date (pipeline/backfill.py)."""
    seed = args.seed or (secrets.randbelow(2**31 - 2) + 1)
    try:
        llm = make_client(args.mock, seed)
        if not llm.mock:
            llm.model
    except LLMStop as e:
        report_stop(e.reason, str(e))
        return 2
    except LLMError as e:
        log.error("%s", e)
        return 2
    llm.budget = Budget(args.budget_min or config.RUN_BUDGET_MIN["reviews"])
    try:
        rows = backfill.run(llm, dry=dry, time_ok=lambda: llm.budget.left() > 240)
    except LLMStop as e:
        report_stop(e.reason, str(e))
        return 2
    lines = ["## Between Stations · OpenReview for the AI papers on the site", "",
             "| article | paper | OpenReview |", "|---|---|---|"]
    lines += [f"| {r['id']} | {r['title']} | {r['status']} |" for r in rows] or ["| – | nothing due | – |"]
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n\n" + llm.usage.summary() + "\n")
    log.info(llm.usage.summary())
    return 0


def run_add(args, dry: bool) -> int:
    """The reader's named papers (--add): each is written from its complete text, exactly like a picked candidate,
    and added to the latest edition. A paper already on the site is skipped; one the reader removed earlier may
    come back (it gets a new id, so the old removal cannot take it away again)."""
    try:
        requests = manual.parse(args.add)
    except manual.BadRequest as e:
        report_stop("bad-request", str(e))
        return 1
    budget = Budget(args.budget_min or config.RUN_BUDGET_MIN["add"])
    date = store.latest_real_date()
    if not date:
        report_stop("no-edition", "No edition has been published yet: run the daily edition first.")
        return 1
    seed = args.seed or (secrets.randbelow(2**31 - 2) + 1)
    log.info("Reader's papers for edition %s: %s · %s%s", date, "; ".join(map(str, requests)),
             "MOCK " if args.mock else "", "DRY RUN" if dry else "")
    try:
        llm = make_client(args.mock, seed)
        if not llm.mock:
            llm.model
    except LLMStop as e:
        report_stop(e.reason, str(e))
        return 2
    except LLMError as e:
        log.error("%s", e)
        return 2
    llm.budget = budget
    log.info("time budget: %g minutes", budget.minutes)

    history = store.load_history()
    taken = ({i.get("id") for i in history.get("items", [])} | {a["id"] for a in store.load_corpus()}
             | set(taste.load_removed()))
    rows: list[dict] = []
    articles: list[dict] = []
    stopped: LLMStop | None = None
    for n, req in enumerate(requests, 1):
        row = {"topic": req.topic, "slot": n, "mode": "reader", "title": req.ident, "url": "", "status": ""}
        rows.append(row)
        if budget.left() < config.MIN_SECONDS_FOR_ARTICLE:
            stopped = OutOfTime(f"less than {config.MIN_SECONDS_FOR_ARTICLE // 60} minutes of the run's "
                                f"{budget.minutes:g}-minute budget left; not starting {req.ident}")
            row["status"] = "not started (time)"
            break
        try:
            c = manual.resolve(req)
        except Exception as e:          # not found, or the lookup failed: the other papers still go ahead
            row["status"] = f"not found ({truncate(str(e), 120)})"
            log.warning("%s: %s", req.ident, e)
            continue
        row["title"], row["url"] = c.title, c.url
        here = manual.on_site(c)
        if here:
            row["status"] = f"already on the site ({here})"
            continue
        st = fulltext.acquire(c)
        if not st.complete:             # the reader's rule holds here too: never from an abstract
            row["status"] = f"no full text ({truncate(st.why, 120)})"
            continue
        pick = editor.Pick(index=-1, candidate=c, mode="reader", reason=manual.REASON["zh"],
                           reason_en=manual.REASON["en"])
        try:
            art = writer.write(llm, pick, st, date)
        except LLMStop as e:
            stopped = e
            row["status"] = f"stopped ({e.reason})"
            break
        except LLMError as e:
            log.warning("writer failed: %s", e)
            art = None
        if not art:
            row["status"] = "quality gate"
            continue
        while art["id"] in taken:       # the paper was removed before: never reuse that id
            art["id"] = f"{date.replace('-', '')}-{c.topic}-{sha(c.url + '|' + art['id'], 6)}"
        taken.add(art["id"])
        row["status"] = "published (read in full: " + (f"{st.pages} pages" if st.pages else f"{len(st.body)} chars") + ")"
        articles.append(art)

    stop: tuple[str, str] | None = None
    if stopped:
        stop = (stopped.reason, str(stopped))
    elif not articles:
        stop = ("no-article", "none of the papers could be written: " + "; ".join(
            f"{r['title'][:60]}: {r['status']}" for r in rows))
    head = f"## Between Stations · the reader's papers for the {date} edition"
    summary = step_summary(date, articles, rows, None, llm.usage.summary(), seed, stop=stop, head=head)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(summary + "\n")
    log.info(llm.usage.summary())
    log.info("generated %d/%d articles", len(articles), len(requests))
    if stop:
        report_stop(*stop, error=not articles)
    if dry:
        out = Path(args.out) if args.out else ROOT / "build" / f"dry-run-add-{date}.json"
        write_json(out, {"date": date, "seed": seed, "articles": articles, "log": rows})
        log.info("dry run: wrote %s (site/data untouched)", out)
        return 0 if articles else 1
    if not articles:
        log.error("nothing published")
        return 1
    index = store.publish_extra(date, articles)
    store.remember(history, articles)
    store.save_history(history)
    log.info("published: %s", store.summarize_index(index))
    return 0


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
    ap.add_argument("--budget-min", type=float, metavar="MIN",
                    help="time budget for the whole run (default: %s minutes, %s with --extra)"
                         % (config.RUN_BUDGET_MIN["daily"], config.RUN_BUDGET_MIN["extra"]))
    ap.add_argument("--removals-only", action="store_true",
                    help="only delete the articles the reader removed in the app (no Claude needed)")
    ap.add_argument("--add", metavar="PAPERS",
                    help='papers the reader names, added to the latest edition: "TOPIC ID [PDF_URL]", several '
                         'separated by ";" (ID: DOI, arXiv id or OpenAlex id; see pipeline/manual.py)')
    ap.add_argument("--reviews", action="store_true",
                    help="only bring the OpenReview record of the AI papers on the site up to date: the venue that "
                         "accepted them, the forum link, the reviewers subsection (pipeline/backfill.py)")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    setup_logging(args.verbose)

    dry = args.dry_run or (args.mock and not args.write)
    if not dry:
        apply_reader_removals()
    if args.removals_only:
        return 0
    if args.add:
        return run_add(args, dry)
    if args.reviews:
        return run_reviews(args, dry)

    extra = max(0, min(args.extra, config.EXTRA_MAX))
    # The clock starts now, so slow sources count against the budget too.
    budget = Budget(args.budget_min or config.RUN_BUDGET_MIN["extra" if extra else "daily"])
    if extra:
        # 「再来一篇」: the new article joins the edition being read, so tomorrow's run is unaffected.
        date = store.latest_real_date()
        if not date:
            report_stop("no-edition", "No edition has been published yet: run the daily edition first.")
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
    except LLMStop as e:
        report_stop(e.reason, str(e))
        return 2
    except LLMError as e:
        log.error("%s", e)
        return 2
    llm.budget = budget
    log.info("time budget: %g minutes", budget.minutes)

    history = store.load_history()
    if args.force and not extra:
        store.forget_date(history, date)
    hkeys = store.history_keys(history)

    report = SourceReport()
    rows: list[dict] = []
    used: set[str] = set()
    articles: list[dict] = []
    stopped: LLMStop | None = None
    try:
        try:
            taste_md = taste.update(llm, history) if not dry or args.mock else taste.current_profile()
        except LLMError as e:
            log.warning("taste profile update failed (%s); using the previous profile", e)
            taste_md = taste.current_profile()

        pools = build_pools(seed, hkeys, rng, report)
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
    except LLMStop as e:          # a used-up plan, a failed sign-in or the time budget: no point going on
        stopped = e
        articles += getattr(e, "partial", [])
    want = extra or sum(config.DAILY_QUOTA[t] for t in topics)
    stop: tuple[str, str] | None = None
    if stopped:
        stop = (stopped.reason, str(stopped))
    elif not articles:
        busy = getattr(llm, "trouble", 0)
        stop = ("busy", f"{busy} Claude call(s) timed out or failed with a server error") if busy else \
            ("no-article", "no candidate passed the quality gate")
    if extra:
        # The reader's page finds "its" article by the Actions run that wrote it.
        stamp = {"at": iso_utc(), "run": os.environ.get("GITHUB_RUN_ID") or None}
        for a in articles:
            a["extra"] = dict(stamp)

    summary = step_summary(date, articles, rows, report, llm.usage.summary(), seed, extra=bool(extra), stop=stop)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(summary + "\n")
    log.info(llm.usage.summary())
    log.info("generated %d/%d articles", len(articles), want)
    if stop:
        report_stop(*stop, error=not articles)    # with some articles done, the run still publishes them

    if dry:
        out = Path(args.out) if args.out else ROOT / "build" / f"dry-run-{date}.json"
        write_json(out, {"date": date, "seed": seed, "articles": articles, "log": rows})
        log.info("dry run: wrote %s (site/data untouched)", out)
        return 0 if articles else 1
    if not articles:
        log.error("nothing published")
        return 1
    index = store.publish_extra(date, articles) if extra else store.publish_edition(date, articles)
    store.remember(history, articles)
    store.save_history(history)
    log.info("published: %s", store.summarize_index(index))
    if not extra and not stopped:
        # The AI papers already on the site: venues that have decided since, reviews made public since.
        try:
            backfill.run(llm, time_ok=lambda: llm.budget.left() > 600)
        except LLMStop as e:
            log.warning("OpenReview update of earlier articles stopped: %s", e)
        except Exception as e:                      # never at the cost of the edition, which is saved already
            log.warning("OpenReview update of earlier articles failed: %s: %s", type(e).__name__, e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
