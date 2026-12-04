# Sample article contract (shared by frontend + pipeline)

One JSON file per article: samples/<id>.json (UTF-8, ensure_ascii=False, indent=2).

{
  "id": "sample-<topic>-<slug>",
  "date": "2026-12-04",
  "topic": "stat" | "econ" | "llm",
  "sample": true,
  "selection_mode": "exploit" | "explore",
  "editor_reason": "一句话中文：为什么它最惊艳",
  "editor_reason_en": "One English sentence: why it stands out",
  "source_url": "canonical original link (https://doi.org/<doi>, https://arxiv.org/abs/<id>, or the post URL)",
  "source": {
    "kind": "paper" | "post",
    "title": "exact original title",
    "venue": "full journal / venue / blog name",
    "venue_short": "short label for list rows, e.g. JRSS-B, Biometrika, QJE, AER, Nature, Transformer Circuits",
    "authors": ["Full Name", "..."],
    "institutions": ["affiliations at publication time, deduplicated, max 4"],
    "year": 1995,
    "published": "YYYY-MM-DD (best available; YYYY-01-01 if only the year is known)",
    "doi": "10.xxxx/... or null",
    "arxiv_id": "2209.10652 or null",
    "openalex_id": "W123... or null",
    "pdf_url": null,
    "origin": "sample",
    "related_url": "optional: when the primary source is a blog post that explains a paper, the paper's URL (e.g. https://arxiv.org/abs/2503.14499); else omit",
    "related_title": "optional: that paper's exact title; else omit",
    "read": "pipeline articles: {\"pages\": main-text pages or null, \"chars\": main-text characters, \"sections\": verbatim quotes found, \"url\": the copy that was read} — how much of the source the writer read, and where; omit in samples",
    "tier": "optional: oral | spotlight | poster at NeurIPS, ICML, ICLR — shown after the venue (\"ICML 2025 · Oral\"); else omit",
    "openreview": "AI papers with an OpenReview forum that has a public review or an acceptance: {\"url\": \"https://openreview.net/forum?id=...\", \"venue\": as OpenReview shows it, \"reviews\": n, \"responses\": n, \"decision\": optional, \"accepted\": optional {\"venue\": \"ICML 2025\", \"tier\": \"oral\" or null}} — shown as an 「OpenReview 审稿记录」 button (「OpenReview 页面」 when there are no reviews or responses); with accepted, venue and venue_short are the accepting venue, not arXiv; omit otherwise",
    "openreview_checked": "pipeline AI papers: YYYY-MM-DD of the last OpenReview lookup (pipeline/backfill.py looks again weekly until the venue has decided); omit in samples",
    "openreview_todo": "pipeline only: tries left at a reviewers subsection that is still owed; omit"
  },
  "evidence": "abstract" | "fulltext"   (pipeline articles are always "fulltext" now; "abstract" only on old ones),
  "tags_zh": ["2-3 个中文标签"],
  "tags_en": ["2-3 English tags"],
  "zh": {"title": "...", "summary": "两句话导语", "accessible": "markdown", "detailed": "markdown"},
  "en": {"title": "...", "summary": "Two-sentence lead", "accessible": "markdown", "detailed": "markdown"},
  "generated_at": "2026-12-04T10:00:00Z",
  "model": "hand-written-sample"
}

Markdown rules for the four bodies:
- Never repeat the article title as a heading; no H1. Use "## " for section headings ("### " allowed inside).
- Papers (pipeline articles): section 1 of each detailed version holds the subsection "### 已有文献与本文贡献" /
  "### Prior Work and Contribution" (2-4 sentences: what earlier work did, what this paper adds).
- AI papers with a public OpenReview record: section 4 ends with "### 审稿人怎么看（OpenReview）" / "### What the
  Reviewers Said (OpenReview)" (what the reviewers praised and doubted, how the authors answered, the outcome).
- detailed versions MUST use exactly these four headings, in order:
  zh: "## 一、研究设定与核心痛点" / "## 二、核心机制与关键细节" / "## 三、实证结果或关键案例" / "## 四、核心假设、边界与延伸"
  en: "## 1. Setup and Core Question" / "## 2. Mechanism and Key Details" / "## 3. Empirical Evidence or Key Case" / "## 4. Assumptions, Limits, and Implications"
- Math: inline $...$ and display $$...$$ (display math on its own lines). Only in detailed versions; 1-2 core formulas.
  Never use a bare $ for money: write 美元 / USD, or escape it as \$.
- Allowed: paragraphs, **bold**, *italic*, > blockquote, - / 1. lists, `code`. No links, no URLs, no raw HTML, no images, no tables.

Length targets (count with count_len below; stay inside the range):
- zh.accessible 900-1200, zh.detailed 1300-1700 (zh units), en.accessible 600-800, en.detailed 900-1200 (words).

```python
import re
MATH = re.compile(r"\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|(?<![\\$])\$(?!\s)(?:\\\$|[^$\n])+?(?<!\s)\$(?!\d)")
def strip_md(t):
    t = MATH.sub(" ", t)
    return re.sub(r"[#>*_`\-]+", " ", t)
def zh_len(t):
    t = strip_md(t)
    cjk = len(re.findall(r"[㐀-䶿一-鿿豈-﫿　-〿＀-￯]", t))
    latin = len(re.findall(r"[A-Za-z0-9]+(?:['’.-][A-Za-z0-9]+)*", t))
    return cjk + latin
def en_words(t):
    return len(re.findall(r"[A-Za-z0-9]+(?:['’-][A-Za-z0-9]+)*", strip_md(t)))
```
