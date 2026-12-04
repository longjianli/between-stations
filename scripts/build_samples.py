#!/usr/bin/env python3
"""Assemble samples/*.json into site/data (articles.json + archive shard).

Usage:  python scripts/build_samples.py [--force] [--check] [--out SITE_DIR]

Refuses to touch site/data when it already holds real (non-sample) editions unless --force.
--check validates the sample bodies with the same rules the pipeline applies to LLM output.
--out writes sample-only data into SITE_DIR/data instead (the e2e test's fixture site).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pipeline import store  # noqa: E402
from pipeline.util import read_json, setup_logging  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="overwrite even if real editions exist")
    ap.add_argument("--check", action="store_true", help="validate sample bodies, do not write")
    ap.add_argument("--out", help="write sample-only data into OUT/data (leaves site/data alone)")
    args = ap.parse_args()
    setup_logging()

    samples = []
    for p in sorted((ROOT / "samples").glob("sample-*.json")):
        a = read_json(p)
        assert a and a.get("sample") is True, f"{p.name}: not a sample article"
        samples.append(a)
    if not samples:
        print("no samples found", file=sys.stderr)
        return 1

    if args.check:
        from pipeline.validate import validate_article

        bad = 0
        for a in samples:
            problems = validate_article(a, source_text=None)
            status = "ok" if not problems else "; ".join(problems)
            bad += bool(problems)
            print(f"{a['id']:32s} {status}")
        return 1 if bad else 0

    if args.out:
        data_dir = Path(args.out).resolve() / "data"
        store.ARCHIVE_DIR = data_dir / "archive"
        store.ARTICLES_JSON = data_dir / "articles.json"
        index = store.save_corpus(samples)
        print(store.summarize_index(index))
        return 0

    existing = store.load_corpus()
    real = [a for a in existing if not a.get("sample")]
    if real and not args.force:
        print(f"site/data already has {len(real)} real articles; use --force to overwrite", file=sys.stderr)
        return 2
    index = store.save_corpus(real + samples)
    print(store.summarize_index(index))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
