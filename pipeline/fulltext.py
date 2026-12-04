"""Collect the real source text for a selected candidate (never paywalled pages).

Order: blog body (feed content or the public page) -> arXiv HTML -> arXiv/OA PDF -> OA landing page
-> abstract. The result is handed to the writer as the only factual material.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

from . import config
from .http import get_bytes, get_text, safe
from .models import Candidate
from .sources import feeds
from .util import clean_ws, log, time_limit, truncate


@dataclass
class SourceText:
    body: str = ""                 # full text (blog body or paper text), may be empty
    abstract: str = ""
    notes: str = ""                # web-verification notes (research step)
    note_urls: list[str] = field(default_factory=list)
    origins: list[str] = field(default_factory=list)   # where the text came from (for logs)

    @property
    def evidence(self) -> str:
        return "fulltext" if len(self.body) >= config.FULLTEXT_EVIDENCE_CHARS else "abstract"

    @property
    def real_chars(self) -> int:
        return len(self.body) + len(self.abstract)

    def compose(self) -> str:
        parts = []
        if self.abstract:
            parts.append("【摘要 / 导语】\n" + self.abstract)
        if self.body:
            parts.append("【正文（自动抽取，可能含少量排版噪声）】\n" + truncate(self.body, config.FULLTEXT_MAX_CHARS))
        if self.notes:
            parts.append("【联网核实笔记（仅可使用其中注明来源的事实）】\n" + self.notes)
        return "\n\n".join(parts)


def pdf_text(data: bytes, max_pages: int = 30) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    pages = []
    for page in reader.pages[:max_pages]:
        try:
            pages.append(page.extract_text() or "")
        except Exception:
            continue
    text = "\n".join(pages)
    text = re.sub(r"-\n(?=[a-z])", "", text)          # de-hyphenate line breaks
    text = re.sub(r"(?<![.!?:])\n(?=[a-z])", " ", text)
    return clean_ws(text)


def _arxiv_html(aid: str) -> str:
    html, final = get_text(f"https://arxiv.org/html/{aid}")
    if "/abs/" in final:  # no HTML rendering available: arXiv redirects to the abstract page
        return ""
    return feeds.extract_page(html, final)["text"]


def _pdf(url: str) -> str:
    data, ctype, _ = get_bytes(url, accept="application/pdf,*/*;q=0.5", max_bytes=25 * 1024 * 1024)
    if "pdf" not in ctype.lower() and not data[:5] == b"%PDF-":
        return ""
    with time_limit(config.PDF_MAX_SECONDS, "PDF text extraction"):     # an odd PDF can keep pypdf busy
        return pdf_text(data)


def _page(url: str) -> str:
    html, final = get_text(url)
    return feeds.extract_page(html, final)["text"]


def strip_references(text: str) -> str:
    m = re.search(r"\n\s*(References|Bibliography|REFERENCES|参考文献)\s*\n", text)
    if m and m.start() > len(text) * 0.4:
        return text[: m.start()]
    return text


def acquire(c: Candidate) -> SourceText:
    st = SourceText(abstract=clean_ws(c.abstract))
    if c.kind == "post":
        body = c.content or ""
        if len(body) < 2500:
            page = safe(f"page:{c.url}", _page, c.url, default="") or ""
            if len(page) > len(body):
                body = page
                st.origins.append("page")
        else:
            st.origins.append("feed")
        st.body = body
        if c.related_arxiv and len(body) < config.FULLTEXT_EVIDENCE_CHARS:
            paper = safe(f"arxiv-html:{c.related_arxiv}", _arxiv_html, c.related_arxiv, default="") or ""
            if paper:
                st.body = (body + "\n\n【对应论文正文节选】\n" + truncate(strip_references(paper), 30000)).strip()
                st.origins.append("arxiv-html(related)")
    else:
        body = ""
        if c.arxiv_id:
            body = safe(f"arxiv-html:{c.arxiv_id}", _arxiv_html, c.arxiv_id, default="") or ""
            if body:
                st.origins.append("arxiv-html")
            if len(body) < 3000:
                body = safe(f"arxiv-pdf:{c.arxiv_id}", _pdf, f"https://arxiv.org/pdf/{c.arxiv_id}", default="") or body
                if body:
                    st.origins.append("arxiv-pdf")
        if len(body) < 3000 and c.pdf_url and "arxiv.org" not in c.pdf_url:
            body = safe(f"oa-pdf:{c.pdf_url}", _pdf, c.pdf_url, default="") or body
            if body:
                st.origins.append("oa-pdf")
        if len(body) < 3000 and c.oa_url and c.oa_url != c.url and not c.oa_url.endswith(".pdf"):
            page = safe(f"oa-page:{c.oa_url}", _page, c.oa_url, default="") or ""
            if len(page) > max(len(body), 3000):  # landing pages of paywalled sites are short; ignore those
                body = page
                st.origins.append("oa-page")
        st.body = strip_references(body) if body else ""
    log.info("source text for %s: %d body chars, %d abstract chars via %s", c.url, len(st.body), len(st.abstract),
             ",".join(st.origins) or "metadata only")
    return st
