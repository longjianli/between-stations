"""Collect the complete source text for a selected candidate (never paywalled pages).

Papers: the whole main text, from the title to the reference list, without the references and the appendix
(the reader's rule: the writer reads all of it; references and appendix are not needed). Routes, in order:
arXiv HTML (formulas stay LaTeX) -> the venue / open-access PDFs, every page -> the arXiv PDF -> an open-access
landing page. A paper whose complete main text cannot be read is skipped: nothing is written from an abstract.
Posts: the whole post (feed content or the public page); a paywalled teaser is skipped.
"""
from __future__ import annotations

import bisect
import io
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from . import config
from .http import get_bytes, get_text, safe
from .models import Candidate
from .sources import feeds, openreview
from .util import clean_ws, log, norm_arxiv, time_limit, truncate

BODY_START, BODY_END = "<<<正文开始>>>", "<<<正文结束>>>"


@dataclass
class SourceText:
    kind: str = "paper"
    body: str = ""                 # the complete main text (papers: without references and appendix)
    abstract: str = ""
    references: str = ""           # papers: the reference list, only to check names and years
    related: str = ""              # posts: main text of the paper the post explains (supplementary)
    notes: str = ""                # web-verification notes (research step, short posts only)
    reviews: str = ""              # AI papers: the public peer review on OpenReview, laid out for the writer
    openreview: dict | None = None # its link and what was found, kept with the article
    note_urls: list[str] = field(default_factory=list)
    origins: list[str] = field(default_factory=list)   # where the text came from (for logs)
    url: str = ""                  # the copy the main text was read from (shown with the article)
    complete: bool = False
    why: str = ""                  # why no complete text was found
    pages: int | None = None       # pages of main text in the PDF, when known
    cut: str = ""                  # where the main text ends: "references" | "appendix" | "end"

    @property
    def evidence(self) -> str:
        return "fulltext" if self.complete else "abstract"

    @property
    def real_chars(self) -> int:
        return len(self.body) + len(self.abstract)

    def compose(self) -> str:
        parts = []
        if self.abstract:
            parts.append("【摘要 / 导语】\n" + self.abstract)
        if self.body:
            label = ("【论文正文（完整：从开头一直到参考文献之前，已去掉参考文献和附录；自动抽取，可能有少量排版噪声）】"
                     if self.kind == "paper" else "【文章正文（完整）】")
            parts.append(f"{label}\n{BODY_START}\n{self.body}\n{BODY_END}")
        if self.references:
            parts.append("【参考文献列表（只用来核对正文里引用的作者和年份，不需要通读）】\n"
                         + truncate(self.references, config.REFERENCES_MAX_CHARS))
        if self.related:
            parts.append("【这篇文章所讲论文的正文节选（补充材料）】\n" + truncate(self.related, config.RELATED_MAX_CHARS))
        if self.notes:
            parts.append("【联网核实笔记（仅可使用其中注明来源的事实）】\n" + self.notes)
        if self.reviews:
            parts.append("【公开审稿记录（OpenReview：审稿意见、作者回复、录用决定；只用来写“审稿人怎么看”这一小节）】\n"
                         + self.reviews)
        return "\n\n".join(parts)


# --------------------------------------------------------------------------- main text vs references/appendix

REF_HEAD = re.compile(
    r"^[ \t]*(?:(?:\d{1,2}|[IVX]{1,5}|[A-Z])\.?[ \t]+)?(?:References(?:[ \t]+and[ \t]+Notes)?|REFERENCES|R[ \t]?EFERENCES|"
    r"Bibliography|BIBLIOGRAPHY|Literature[ \t]+Cited|LITERATURE[ \t]+CITED|Works[ \t]+Cited|参考文献)[ \t]*:?[ \t]*$",
    re.M)
APP_HEAD = re.compile(
    r"^[ \t]*(?:Appendix|APPENDIX|A[ \t]PPENDIX|Appendices|APPENDICES|Supplementary[ \t]+Materials?|SUPPLEMENTARY[ \t]+MATERIALS?|"
    r"Supplemental[ \t]+Materials?|Technical[ \t]+Appendix|Online[ \t]+Appendix|附录)"
    r"(?:[ \t]+[A-Z0-9]{1,3}\b(?:[ \t]*[.:—–-][ \t]*[A-Z][^\n]{0,90}|[ \t]+[A-Z][^\n]{0,90})?"   # "Appendix B. Proofs"
    r"|[ \t]*[.:—–-][ \t]*[A-Z][^\n]{0,90})?"                                                 # "Appendix: Proofs"
    r"[ \t]*$",
    re.M)
YEAR = re.compile(r"\b(?:19|20)\d{2}[a-z]?\b")
NUMBERED_REF = re.compile(r"^\s*\[\d{1,3}\]", re.M)


def _bib_like(after: str) -> bool:
    """The text after a "References" heading really is a reference list (years, or [1] [2] ... entries)."""
    return len(YEAR.findall(after)) >= 5 or len(NUMBERED_REF.findall(after)) >= 3


def _heading_ok(text: str, m: re.Match) -> bool:
    """An appendix match is a heading, not a sentence that happens to start a line ("Appendix B shows ...")."""
    line = m.group(0).strip()
    if line.endswith((",", ";")) or len(line) > 100 or (line.endswith(".") and len(line.split()) > 6):
        return False
    nxt = text[m.end():m.end() + 80].lstrip("\n \t")
    return not nxt[:1].islower() and not nxt[:1] in ",.;)"


def split_main(text: str) -> tuple[str, str, str]:
    """(main text, reference list, cut) where cut says where the main text ended: "references", "appendix" or ""
    when neither was found. The appendix counts only when it starts after 40% of the text (JMLR puts it before
    the references); the reference list counts only when it looks like one."""
    n = len(text)
    if not n:
        return "", "", ""
    ref = next((m for m in REF_HEAD.finditer(text)
                if m.start() >= 0.15 * n and _bib_like(text[m.end():m.end() + 6000])), None)
    app = next((m for m in APP_HEAD.finditer(text) if m.start() >= 0.4 * n and _heading_ok(text, m)), None)
    cuts = [(m.start(), kind) for m, kind in ((ref, "references"), (app, "appendix")) if m]
    if not cuts:
        return text.strip(), "", ""
    pos, kind = min(cuts)
    refs = ""
    if ref:
        end = next((m.start() for m in APP_HEAD.finditer(text, ref.end()) if _heading_ok(text, m)), n)
        refs = text[ref.end():end]
    return text[:pos].strip(), refs.strip(), kind


# --------------------------------------------------------------------------- readers

@dataclass
class PdfText:
    text: str
    pages: int
    page_starts: list[int]          # offset of every page in text

    def pages_until(self, pos: int) -> int:
        """Number of pages up to and including the one that holds offset pos."""
        return max(1, bisect.bisect_right(self.page_starts, max(0, pos - 1)))


def _clean_page(t: str) -> str:
    t = re.sub(r"-\n(?=[a-z])", "", t)                 # de-hyphenate line breaks
    t = re.sub(r"(?<![.!?:])\n(?=[a-z])", " ", t)
    return clean_ws(t)


def read_pdf(data: bytes) -> PdfText:
    """Text of every page. Raises ValueError for a PDF too long to be one paper or without a text layer."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    n = len(reader.pages)
    if n > config.PDF_MAX_PAGES:
        raise ValueError(f"{n} pages: more than {config.PDF_MAX_PAGES}, not a single paper")
    texts, failed = [], 0
    for page in reader.pages:
        try:
            texts.append(_clean_page(page.extract_text() or ""))
        except Exception:
            texts.append("")
            failed += 1
    if failed > max(1, n // 10):
        raise ValueError(f"text of {failed} of {n} pages could not be read")
    starts, pos = [], 0
    for t in texts:
        starts.append(pos)
        pos += len(t) + 1
    text = "\n".join(texts)
    if n and len(text) / n < 400:
        raise ValueError(f"only {len(text) // n} characters per page: a scan without a text layer")
    return PdfText(text, n, starts)


def pdf_text(data: bytes, max_pages: int | None = None) -> str:
    """Plain text of a PDF (every page unless max_pages)."""
    pdf = read_pdf(data)
    if max_pages and max_pages < pdf.pages:
        return pdf.text[:pdf.page_starts[max_pages]].strip()
    return pdf.text


def _pdf(url: str) -> PdfText | None:
    data, ctype, _ = get_bytes(url, accept="application/pdf,*/*;q=0.5", max_bytes=config.PDF_MAX_BYTES)
    if data[:5] != b"%PDF-":
        return None                                     # a landing page or a login wall, not the paper
    with time_limit(config.PDF_MAX_SECONDS, "PDF text extraction"):     # an odd PDF can keep pypdf busy
        return read_pdf(data)


def _arxiv_html(aid: str) -> str:
    html, final = get_text(f"https://arxiv.org/html/{aid}")
    if "/abs/" in final:  # no HTML rendering available: arXiv redirects to the abstract page
        return ""
    return feeds.extract_page(html, final)["text"]


def _page(url: str) -> str:
    html, final = get_text(url)
    return feeds.extract_page(html, final)["text"]


def strip_references(text: str) -> str:
    return split_main(text)[0]


def pdf_routes(c: Candidate) -> list[str]:
    """Every PDF of the paper we know of: the venue's or an open-access copy first, then arXiv."""
    urls = [u for u in [c.pdf_url, *c.pdf_urls] if u and "arxiv.org" not in u]
    if c.arxiv_id:
        urls.append(f"https://arxiv.org/pdf/{norm_arxiv(c.arxiv_id)}")
    return list(dict.fromkeys(urls))


def _host(url: str) -> str:
    return (urlsplit(url).hostname or url)[:60]


# --------------------------------------------------------------------------- acquire

def _paper(c: Candidate, st: SourceText) -> None:
    tried: list[str] = []
    if c.arxiv_id:
        html = safe(f"arxiv-html:{c.arxiv_id}", _arxiv_html, c.arxiv_id, default="") or ""
        main, refs, cut = split_main(html)
        if cut and len(main) >= config.PAPER_MIN_MAIN_CHARS:
            st.body, st.references, st.cut = main, refs, cut
            st.origins.append("arxiv-html")
            st.url = f"https://arxiv.org/html/{norm_arxiv(c.arxiv_id)}"
        else:
            tried.append("arXiv HTML: " + ("none" if not html else "no clear end of the main text"))
    routes = pdf_routes(c)
    if st.body:          # the text is in hand; the arXiv PDF only tells how many pages it is
        routes = [u for u in routes if "arxiv.org" in u][:1]
    for url in routes:
        pdf = safe(f"pdf:{url}", _pdf, url, default=None)
        if not pdf:
            tried.append(f"{_host(url)}: no readable PDF")
            continue
        main, refs, cut = split_main(pdf.text)
        if not st.body:
            if len(main) < config.PAPER_MIN_MAIN_CHARS:
                tried.append(f"{_host(url)}: only {len(main)} characters")
                continue
            st.body, st.references, st.cut = main, refs, cut or "end"
            st.origins.append(("arxiv" if "arxiv.org" in url else "oa") + "-pdf")
            st.url = url
        if cut:
            st.pages = pdf.pages_until(len(main))
        elif st.origins[-1].endswith("-pdf"):
            st.pages = pdf.pages
        break
    if not st.body and c.oa_url and c.oa_url != c.url and not c.oa_url.lower().endswith(".pdf"):
        page = safe(f"oa-page:{c.oa_url}", _page, c.oa_url, default="") or ""
        main, refs, cut = split_main(page)
        if cut and len(main) >= config.PAPER_MIN_MAIN_CHARS + 4000:   # a real full-text page, not a landing page
            st.body, st.references, st.cut = main, refs, cut
            st.origins.append("oa-page")
            st.url = c.oa_url
        else:
            tried.append(f"{_host(c.oa_url)}: no full text on the page")
    if not st.body:
        st.why = "; ".join(tried) or "no full-text link"
    elif len(st.body) > config.FULLTEXT_MAX_CHARS:
        st.why = (f"main text is {len(st.body)} characters, more than the {config.FULLTEXT_MAX_CHARS} "
                  "that can be read in one pass")
    else:
        st.complete = True


def _post(c: Candidate, st: SourceText) -> None:
    body = c.content or ""
    if len(body) < config.POST_MIN_CHARS + 1000:     # a feed that gives less often cuts the post short
        page = safe(f"page:{c.url}", _page, c.url, default="") or ""
        if len(page) > len(body):
            body = page
            st.origins.append("page")
    else:
        st.origins.append("feed")
    st.body = clean_ws(body)
    st.url = c.url
    need = config.TEASER_MIN_CHARS if c.teaser_only else config.POST_MIN_CHARS
    if len(st.body) < need:
        st.why = (f"paywalled teaser ({len(st.body)} characters)" if c.teaser_only
                  else f"post text only {len(st.body)} characters")
    elif len(st.body) > config.FULLTEXT_MAX_CHARS:
        st.why = f"post is {len(st.body)} characters, too long to read in one pass"
    else:
        st.complete = True
    if st.complete and c.related_arxiv:
        paper = safe(f"arxiv-html:{c.related_arxiv}", _arxiv_html, c.related_arxiv, default="") or ""
        if paper:
            st.related = split_main(paper)[0]
            st.origins.append("arxiv-html(related)")


def acquire(c: Candidate) -> SourceText:
    st = SourceText(kind=c.kind, abstract=clean_ws(c.abstract))
    if c.kind == "post":
        _post(c, st)
    else:
        _paper(c, st)
    if st.complete:
        log.info("source text for %s: complete, %d characters%s%s via %s", c.url, len(st.body),
                 f", {st.pages} pages" if st.pages else "", f" (main text ends at the {st.cut})" if st.cut else "",
                 ",".join(st.origins))
        if c.kind == "paper" and c.topic == "llm":
            peer_review(c, st)
    else:
        log.info("source text for %s: not complete (%s)", c.url, st.why)
    return st


def peer_review(c: Candidate, st: SourceText) -> None:
    """AI papers: the paper's OpenReview forum. Its public review (reviews, the authors' responses, the decision), when
    there is one, is material for the writer's "what the reviewers said" subsection; the record itself (the link, and
    the venue that accepted the paper) goes with the article. Its absence never stops an article."""
    forum = safe(f"openreview:{c.url}", openreview.lookup, c, default=None)
    if forum is not None:
        st.openreview = forum.summary()
        if forum.public_review:
            st.reviews = forum.material()
