"""Quality gate for generated articles: auto-fixes, structure checks, banned phrases,
number grounding against the real source text, and KaTeX validation. Length is not checked: the
word ranges in the writing spec are guidance for the writer, and a long draft is never sent back.

`validate_article()` returns human-readable problems; the writer sends them back to the model for
one or two revisions, and drops the candidate if hard problems remain.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass

from . import config
from .util import ROOT, log

# Same math tokenizer as samples/README_FOR_WRITERS.md and site/assets/md.js
MATH = re.compile(r"\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|(?<![\\$])\$(?!\s)(?:\\\$|[^$\n])+?(?<!\s)\$(?!\d)")
CJK = r"㐀-䶿一-鿿豈-﫿　-〿＀-￯"


def strip_md(t: str) -> str:
    t = MATH.sub(" ", t)
    return re.sub(r"[#>*_`\-]+", " ", t)


def zh_len(t: str) -> int:
    t = strip_md(t)
    cjk = len(re.findall(f"[{CJK}]", t))
    latin = len(re.findall(r"[A-Za-z0-9]+(?:['’.-][A-Za-z0-9]+)*", t))
    return cjk + latin


def en_words(t: str) -> int:
    return len(re.findall(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*", strip_md(t)))


def measure(lang: str, text: str) -> int:
    return zh_len(text) if lang == "zh" else en_words(text)


# --------------------------------------------------------------------------- auto-fixes

def math_spans(text: str) -> list[tuple[int, int, str, bool]]:
    spans = []
    for m in MATH.finditer(text):
        s = m.group(0)
        if s.startswith("$$"):
            spans.append((m.start(), m.end(), s[2:-2], True))
        elif s.startswith("\\["):
            spans.append((m.start(), m.end(), s[2:-2], True))
        elif s.startswith("\\("):
            spans.append((m.start(), m.end(), s[2:-2], False))
        else:
            spans.append((m.start(), m.end(), s[1:-1], False))
    return spans


_CTRL = {"\x0c": "\\f", "\x08": "\\b", "\x07": "\\a", "\x0b": "\\v", "\r": "\\r", "\t": "\\t"}


def repair_latex(text: str) -> str:
    """Undo JSON-escape damage inside math (\\frac -> form feed + 'rac', \\beta -> backspace + 'eta')."""
    for ch, rep in _CTRL.items():
        if ch in text:
            text = re.sub(re.escape(ch) + r"(?=[A-Za-z])", lambda _m, r=rep: r, text)
    return text


def sanitize_md(text: str) -> str:
    text = repair_latex(text or "").replace("\r\n", "\n").strip()
    spans = math_spans(text)
    protected: dict[str, str] = {}

    def protect(m_text: str) -> str:
        key = f"\u0000M{len(protected)}\u0000"
        protected[key] = m_text
        return key

    out, last = [], 0
    for s, e, _tex, _disp in spans:
        out.append(text[last:s])
        out.append(protect(text[s:e]))
        last = e
    out.append(text[last:])
    t = "".join(out)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", t)                         # images
    t = re.sub(r"\[([^\]]+)\]\((?:https?://|www\.)[^)]*\)", r"\1", t)   # links -> text
    t = re.sub(r"<(https?://[^>]+)>", "", t)
    t = re.sub(r"\(?\bhttps?://[^\s)）]+\)?", "", t)                     # bare URLs
    t = re.sub(r"\bwww\.[a-z0-9-]+\.[a-z]{2,}[^\s)）]*", "", t, flags=re.I)
    t = re.sub(r"</?[a-zA-Z][^>\n]*>", "", t)                           # raw HTML tags
    t = re.sub(r"^\s*\|.*\|\s*$\n?", "", t, flags=re.M)                 # table rows
    t = re.sub(r"^#\s+.*$\n?", "", t, flags=re.M)                       # H1 lines
    t = re.sub(r"^(#{2,3})([^#\s])", r"\1 \2", t, flags=re.M)           # "##Heading" -> "## Heading"
    t = re.sub(r"(?<![\\$])\$(?=\d)", r"\\$", t)                        # money: "$5" -> "\$5"
    for key, val in protected.items():
        t = t.replace(key, val)
    t = re.sub(r"[ \t]+\n", "\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def _norm_heading(h: str) -> str:
    return re.sub(r"[\s#.、:：,，]+", "", h).lower()


def fix_headings(text: str, lang: str) -> str:
    """Canonicalize the four fixed headings when the model wrote a close variant."""
    canon = config.DETAILED_HEADINGS[lang]
    lines = text.split("\n")
    idx = [i for i, l in enumerate(lines) if re.match(r"^##\s", l)]
    if len(idx) != 4:
        return text
    for i, c in zip(idx, canon):
        a, b = _norm_heading(lines[i]), _norm_heading(c)
        if lines[i].strip() != c and (a == b or b in a or a in b or len(set(a) & set(b)) / max(1, len(set(b))) > 0.7):
            lines[i] = c
    return "\n".join(lines)


def clean_article_text(article: dict) -> None:
    for key in ("tags_zh", "tags_en"):
        if isinstance(article.get(key), list):
            tags = [re.sub(r"\s+", " ", t).strip().strip("#").strip() for t in article[key] if isinstance(t, str)]
            article[key] = list(dict.fromkeys(t for t in tags if t))[:3]
    for lang in ("zh", "en"):
        block = article.get(lang) or {}
        for depth in ("accessible", "detailed"):
            if block.get(depth):
                block[depth] = sanitize_md(block[depth])
        if block.get("detailed"):
            block["detailed"] = fix_headings(block["detailed"], lang)
        for k in ("title", "summary"):
            if block.get(k):
                block[k] = re.sub(r"\s+", " ", sanitize_md(block[k])).strip().strip("#").strip()


# --------------------------------------------------------------------------- number grounding

NUM = re.compile(r"(?<![A-Za-z0-9_.\\])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)(\s*%|\s*％|\s*倍|×|x\b)?")


def _norm_num(s: str) -> str:
    s = s.replace(",", "")
    if "." in s:
        s = s.rstrip("0").rstrip(".") or "0"
    return s


def source_numbers(source_text: str) -> set[str]:
    nums = set()
    for m in NUM.finditer(source_text.replace("，", ",")):
        n = _norm_num(m.group(1))
        nums.add(n)
        try:  # percent <-> fraction equivalence
            v = float(n)
            if m.group(2) and "%" in m.group(2):
                nums.add(_norm_num(f"{v / 100:.4f}"))
            elif v < 1:
                nums.add(_norm_num(f"{v * 100:.2f}"))
        except ValueError:
            pass
    return nums


def ungrounded_numbers(text: str, source_nums: set[str], strict: bool) -> list[str]:
    body = MATH.sub(" ", text)
    body = re.sub(r"^##.*$", " ", body, flags=re.M)        # headings like "## 1. Setup"
    body = re.sub(r"^\s*\d+\.\s", " ", body, flags=re.M)   # ordered-list markers
    bad = []
    for m in NUM.finditer(body):
        raw, suffix = m.group(1), (m.group(2) or "").strip()
        n = _norm_num(raw)
        try:
            v = float(n)
        except ValueError:
            continue
        is_year = "." not in n and 1700 <= v <= 2100 and not suffix
        notable = bool(suffix) or "." in n or is_year or v >= 1000
        if not strict and not notable:
            continue
        if strict and not notable and v <= 12:
            continue
        if n in source_nums:
            continue
        bad.append(raw + suffix)
    return list(dict.fromkeys(bad))


# --------------------------------------------------------------------------- KaTeX

def katex_errors(snippets: list[tuple[str, bool]]) -> list[str]:
    if not snippets:
        return []
    node = shutil.which("node")
    script = ROOT / "scripts" / "katex_check.js"
    if not node or not script.exists():
        log.warning("node or scripts/katex_check.js missing: skipping KaTeX validation")
        return []
    payload = json.dumps([{"tex": t, "display": d} for t, d in snippets])
    try:
        res = subprocess.run([node, str(script)], input=payload, capture_output=True, text=True, timeout=60)
        errors = json.loads(res.stdout or "[]")
    except Exception as e:
        log.warning("KaTeX check failed to run: %s", e)
        return []
    return [f"公式无法被 KaTeX 渲染：{e['tex'][:80]!r} → {e['error'][:160]}" for e in errors]


# --------------------------------------------------------------------------- main check

@dataclass
class Problem:
    msg: str
    hard: bool = True
    note: bool = False  # cosmetic: passed on if a revision happens anyway, but never the reason for one


def validate_article(article: dict, source_text: str | None, *, expected_topic: str | None = None,
                     check_katex: bool = True) -> list[str]:
    return [p.msg for p in check(article, source_text, expected_topic=expected_topic, check_katex=check_katex)]


def check(article: dict, source_text: str | None, *, expected_topic: str | None = None,
          check_katex: bool = True) -> list[Problem]:
    probs: list[Problem] = []
    if expected_topic and article.get("topic") != expected_topic:
        probs.append(Problem(f"topic 应为 {expected_topic}"))
    for key in ("tags_zh", "tags_en"):
        tags = article.get(key) or []
        if not (1 <= len(tags) <= 4) or any(not isinstance(t, str) or not t.strip() or len(t) > 24 for t in tags):
            probs.append(Problem(f"{key} 需要 2–3 个简短标签", hard=False, note=True))
    src_nums = source_numbers(source_text) if source_text else None
    katex_snips: list[tuple[str, bool]] = []
    for lang in ("zh", "en"):
        block = article.get(lang) or {}
        for k in ("title", "summary", "accessible", "detailed"):
            if not (block.get(k) or "").strip():
                probs.append(Problem(f"{lang}.{k} 为空"))
        title, summary = block.get("title") or "", block.get("summary") or ""
        if lang == "zh" and zh_len(title) > 32 or lang == "en" and len(title) > 100:
            probs.append(Problem(f"{lang}.title 过长，请收紧", hard=False, note=True))
        if lang == "zh" and not (40 <= zh_len(summary) <= 160) or lang == "en" and not (20 <= en_words(summary) <= 90):
            probs.append(Problem(f"{lang}.summary 应为两句话导语（中文约 60–120 字 / 英文约 30–60 词）",
                                 hard=False, note=True))
        for depth in ("accessible", "detailed"):
            text = block.get(depth) or ""
            if not text:
                continue
            if re.search(r"^#\s", text, flags=re.M):
                probs.append(Problem(f"{lang}.{depth}_md 不能使用 H1 标题"))
            spans = math_spans(text)
            if depth == "accessible" and any(d for *_x, d in spans):
                probs.append(Problem(f"{lang}.accessible_md 不应出现独立公式（科普版不写公式）", hard=False))
            if depth == "detailed":
                heads = re.findall(r"^## .*$", text, flags=re.M)
                if heads != config.DETAILED_HEADINGS[lang]:
                    probs.append(Problem(f"{lang}.detailed_md 的 ## 小节标题必须逐字为："
                                         + " / ".join(config.DETAILED_HEADINGS[lang]) + f"（当前：{' / '.join(heads) or '无'}）"))
                if not spans:
                    probs.append(Problem(f"{lang}.detailed_md 需要 1–2 个核心公式（$...$ 或 $$...$$）并逐项解释符号",
                                         hard=False))
                if sum(1 for *_x, d in spans if d) > 3:
                    probs.append(Problem(f"{lang}.detailed_md 独立公式过多，只保留 1–2 个核心公式", hard=False))
                katex_snips += [(t, d) for _s, _e, t, d in spans]
            low = text.lower()
            for w in config.BANNED_PHRASES:
                if w.lower() in low:
                    probs.append(Problem(f"{lang}.{depth}_md 含营销腔用词“{w}”，请改为克制表述"))
            if re.search(r"https?://|www\.", text):
                probs.append(Problem(f"{lang}.{depth}_md 不能包含链接或网址"))
            if src_nums is not None:
                bad = ungrounded_numbers(text, src_nums, strict=(depth == "detailed"))
                if bad:
                    probs.append(Problem(f"{lang}.{depth}_md 中这些数字在原始材料里找不到依据：{', '.join(bad[:12])}。"
                                         "请删除，或改为原始材料中的准确数字（故事里的设想数字请改用文字描述，避免具体数值）"))
    if check_katex:
        probs += [Problem(m) for m in katex_errors(katex_snips)]
    return probs


def hard_failures(problems: list[Problem]) -> list[Problem]:
    return [p for p in problems if p.hard]
