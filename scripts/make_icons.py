#!/usr/bin/env python3
"""Render the app icons (PNG + SVG) for site/assets/icons/.

Design: warm paper square, an ink subway line running across, two station rings, and the
stretch *between* the stations picked out in terracotta. Requires Pillow.

Usage: python3 scripts/make_icons.py
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site" / "assets" / "icons"

PAPER = (250, 249, 245)      # #FAF9F5
INK = (31, 30, 29)           # #1F1E1D
ACCENT = (217, 119, 87)      # #D97757
SS = 4                       # supersampling factor


def draw_icon(size: int, scale: float = 1.0) -> Image.Image:
    """scale < 1 shrinks the motif towards the centre (maskable safe zone)."""
    S = size * SS
    img = Image.new("RGB", (S, S), PAPER)
    d = ImageDraw.Draw(img)
    cx, cy = S / 2, S / 2

    def X(f: float) -> float:  # map 0..1 across the (scaled) motif box
        return cx + (f - 0.5) * S * scale

    line_w = 0.060 * S * scale
    ring_r = 0.075 * S * scale
    ring_w = 0.032 * S * scale
    left, right = X(0.12), X(0.88)
    st1, st2 = X(0.30), X(0.70)

    def hbar(x0: float, x1: float, color, w: float) -> None:
        d.rectangle([x0, cy - w / 2, x1, cy + w / 2], fill=color)

    # line beyond the stations (ink) with rounded ends
    hbar(left, right, INK, line_w)
    for x in (left, right):
        d.ellipse([x - line_w / 2, cy - line_w / 2, x + line_w / 2, cy + line_w / 2], fill=INK)
    # the stretch between the two stations
    hbar(st1, st2, ACCENT, line_w)
    # station rings: ink outline, paper centre
    for x in (st1, st2):
        d.ellipse([x - ring_r, cy - ring_r, x + ring_r, cy + ring_r], fill=INK)
        inner = ring_r - ring_w
        d.ellipse([x - inner, cy - inner, x + inner, cy + inner], fill=PAPER)
    return img.resize((size, size), Image.LANCZOS)


SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<style>
  .bg{{fill:#FAF9F5}} .ink{{fill:#1F1E1D}} .acc{{fill:#D97757}} .hole{{fill:#FAF9F5}}
  @media (prefers-color-scheme: dark){{ .bg{{fill:#191817}} .ink{{fill:#ECEAE4}} .acc{{fill:#E08668}} .hole{{fill:#191817}} }}
</style>
<rect class="bg" width="64" height="64" rx="14"/>
<rect class="ink" x="{l:.2f}" y="{y0:.2f}" width="{lw:.2f}" height="{h:.2f}" rx="{r:.2f}"/>
<rect class="acc" x="{s1:.2f}" y="{ay0:.2f}" width="{aw:.2f}" height="{ah:.2f}"/>
<circle class="ink" cx="{s1:.2f}" cy="32" r="{rr:.2f}"/><circle class="hole" cx="{s1:.2f}" cy="32" r="{ri:.2f}"/>
<circle class="ink" cx="{s2:.2f}" cy="32" r="{rr:.2f}"/><circle class="hole" cx="{s2:.2f}" cy="32" r="{ri:.2f}"/>
</svg>
"""


def svg() -> str:
    S = 64.0
    lw = 0.060 * S * 1.2  # a touch heavier at favicon sizes
    l, rgt = 0.12 * S, 0.88 * S
    s1, s2 = 0.30 * S, 0.70 * S
    rr, ri = 0.085 * S, 0.085 * S - 0.040 * S
    ah = lw
    return SVG.format(l=l - lw / 2, y0=32 - lw / 2, lw=(rgt - l) + lw, h=lw, r=lw / 2,
                      s1=s1, s2=s2, ay0=32 - ah / 2, aw=s2 - s1, ah=ah, rr=rr, ri=ri)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    draw_icon(192).save(OUT / "icon-192.png", optimize=True)
    draw_icon(512).save(OUT / "icon-512.png", optimize=True)
    draw_icon(512, scale=0.72).save(OUT / "maskable-512.png", optimize=True)
    draw_icon(180, scale=0.92).save(OUT / "apple-touch-icon.png", optimize=True)
    (OUT / "favicon.svg").write_text(svg(), encoding="utf-8")
    for p in sorted(OUT.iterdir()):
        print(f"{p.name:22s} {p.stat().st_size:6d} B")


if __name__ == "__main__":
    main()
