#!/usr/bin/env python3
"""Probe every configured source once (no LLM calls) and print a health table.

    python scripts/check_sources.py            # all sources
    python scripts/check_sources.py --pools    # also show the mixed candidate pools
"""
from __future__ import annotations

import argparse
import random
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline import store  # noqa: E402
from pipeline.candidates import SourceReport, build_pool, dedupe, gather, merge_blog_and_paper  # noqa: E402
from pipeline.config import TOPICS  # noqa: E402
from pipeline.util import setup_logging  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pools", action="store_true", help="print the mixed daily pools too")
    ap.add_argument("--seed", type=int, default=None)
    args = ap.parse_args()
    setup_logging()
    seed = args.seed or secrets.randbelow(2**31 - 2) + 1
    rng = random.Random(seed)
    report = SourceReport()
    hkeys = store.history_keys(store.load_history())
    cands = gather(seed, rng, report, hkeys)
    print(report.markdown())
    failed = [r for r in report.rows if r[1] == "failed"]
    if args.pools:
        cands = merge_blog_and_paper(dedupe(cands, hkeys))
        for t in TOPICS:
            pool = build_pool(cands, t, rng)
            print(f"\n### {t} pool ({len(pool)})")
            for i, c in enumerate(pool):
                print(f"[{i:2d}] {c.bucket:14s} {c.venue_short[:18]:18s} {(c.published or str(c.year or ''))[:10]:10s} {c.title[:90]}")
    print(f"\n{len(report.rows) - len(failed)}/{len(report.rows)} sources OK (seed {seed})")
    return 1 if len(failed) > len(report.rows) // 3 else 0


if __name__ == "__main__":
    raise SystemExit(main())
