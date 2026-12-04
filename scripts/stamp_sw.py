#!/usr/bin/env python3
"""Stamp site/sw.js with the current app-shell file list and a BUILD hash.

The shell is everything the reader needs to open without a network, except the data:
index.html, manifest.json, site/assets/** and site/vendor/katex/** (CSS, JS, all fonts).
BUILD = first 12 hex chars of sha1(path NUL bytes NUL ...) over that list, so it changes
whenever any shell file changes and stays identical otherwise (idempotent).

Usage: python3 scripts/stamp_sw.py [--check]   (--check: exit 1 if sw.js is out of date)
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
SW = SITE / "sw.js"

SKIP_NAMES = {"LICENSE", ".DS_Store", "Thumbs.db"}
SKIP_SUFFIXES = {".map", ".md", ".txt"}


def shell_files() -> list[str]:
    files = ["index.html", "manifest.json"]
    for top in ("assets", "vendor/katex"):
        base = SITE / top
        if not base.exists():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file() or p.name in SKIP_NAMES or p.name.startswith(".") or p.suffix in SKIP_SUFFIXES:
                continue
            files.append(p.relative_to(SITE).as_posix())
    missing = [f for f in files if not (SITE / f).is_file()]
    if missing:
        raise SystemExit(f"missing shell files: {missing}")
    return files


def build_hash(files: list[str]) -> str:
    h = hashlib.sha1()
    for f in files:
        h.update(f.encode("utf-8") + b"\0")
        h.update((SITE / f).read_bytes())
        h.update(b"\0")
    return h.hexdigest()[:12]


def stamp(text: str, files: list[str], build: str) -> str:
    shell_block = "// <shell>\nconst SHELL = [\n" + ",\n".join("  " + json.dumps(f) for f in files) + "\n];\n// </shell>"
    new, n = re.subn(r"// <shell>.*?// </shell>", lambda _m: shell_block, text, count=1, flags=re.S)
    if n != 1:
        raise SystemExit("sw.js: shell markers not found")
    new, n = re.subn(r'^const BUILD = "[^"]*";', f'const BUILD = "{build}";', new, count=1, flags=re.M)
    if n != 1:
        raise SystemExit("sw.js: BUILD line not found")
    return new


def main() -> int:
    files = shell_files()
    build = build_hash(files)
    old = SW.read_text(encoding="utf-8")
    new = stamp(old, files, build)
    if "--check" in sys.argv:
        if new != old:
            print("sw.js is out of date: run python3 scripts/stamp_sw.py", file=sys.stderr)
            return 1
        print(f"sw.js up to date (BUILD {build}, {len(files)} shell files)")
        return 0
    if new != old:
        SW.write_text(new, encoding="utf-8", newline="\n")
    print(f"BUILD {build} · {len(files)} shell files · {sum((SITE / f).stat().st_size for f in files) // 1024} KiB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
