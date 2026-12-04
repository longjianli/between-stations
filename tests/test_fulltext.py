"""Full text only: main text vs references/appendix, the complete-text gate, the pool check, and the writer's
proof of reading (verbatim quotes that cover the whole main text).

    python -m unittest tests.test_fulltext -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline import candidates, config, fulltext, validate  # noqa: E402
from pipeline.http import FetchError  # noqa: E402
from pipeline.models import Candidate  # noqa: E402


def sentences(tag: str, n: int) -> str:
    return "\n".join(f"{tag} sentence {i} explains part {i * 31 % 97} of the {tag.lower()} argument, case {i % 11}." for i in range(n))


REFS = "\n".join(f"[{i}] A. Author and B. Writer. A study of things, part {i}. Journal of Studies, {1990 + i}." for i in range(1, 30))
APPENDIX = "Appendix A. Proof of Theorem 1\n" + sentences("Proof", 120)


def paper(main_n: int = 400, appendix_first: bool = False) -> str:
    main = "Introduction\n" + sentences("Main", main_n) + "\n6 Conclusion\n" + sentences("Closing", 20)
    if appendix_first:                                     # JMLR: appendix, then references
        return main + "\n" + APPENDIX + "\nReferences\n" + REFS
    return main + "\nReferences\n" + REFS + "\n" + APPENDIX


def setUpModule() -> None:
    # The AI papers here would look up their OpenReview record: never over the network in a test.
    global _no_openreview
    _no_openreview = mock.patch.object(fulltext.openreview, "lookup", lambda c: None)
    _no_openreview.start()


def tearDownModule() -> None:
    _no_openreview.stop()


def cand(**kw) -> Candidate:
    base = dict(topic="llm", bucket="paper", kind="paper", title="A Paper About Things And Stuff", url="https://example.org/p",
                venue="X", venue_short="X", source_key="test", abstract="An abstract. " * 30)
    base.update(kw)
    return Candidate(**base)


class SplitMain(unittest.TestCase):
    def test_references_end_the_main_text(self) -> None:
        main, refs, cut = fulltext.split_main(paper())
        self.assertEqual(cut, "references")
        self.assertTrue(main.endswith("case 8."))
        self.assertIn("Closing sentence 19", main)
        self.assertNotIn("Proof sentence", main)
        self.assertTrue(refs.startswith("[1] A. Author"))
        self.assertNotIn("Proof sentence", refs)          # the reference list stops at the appendix

    def test_appendix_before_references(self) -> None:
        main, refs, cut = fulltext.split_main(paper(appendix_first=True))
        self.assertEqual(cut, "appendix")
        self.assertIn("Closing sentence 19", main)
        self.assertNotIn("Proof sentence", main)
        self.assertTrue(refs.startswith("[1]"))

    def test_sentence_starting_with_appendix_is_not_a_heading(self) -> None:
        text = paper().replace("Main sentence 300 ", "Appendix B shows the proof.\nMain sentence 300 ")
        main, _refs, cut = fulltext.split_main(text)
        self.assertEqual(cut, "references")
        self.assertIn("Closing sentence 19", main)

    def test_references_heading_without_a_list_is_ignored(self) -> None:
        text = "Intro\n" + sentences("Main", 100) + "\nReferences\nWe refer to the figure below.\n" + sentences("More", 100)
        main, _refs, cut = fulltext.split_main(text)
        self.assertEqual(cut, "")
        self.assertIn("More sentence 99", main)

    def test_pages_until(self) -> None:
        pdf = fulltext.PdfText("a" * 30, 3, [0, 10, 20])
        self.assertEqual(pdf.pages_until(5), 1)
        self.assertEqual(pdf.pages_until(15), 2)
        self.assertEqual(pdf.pages_until(30), 3)


class Acquire(unittest.TestCase):
    def test_arxiv_html_with_page_count_from_the_pdf(self) -> None:
        pdf = fulltext.PdfText(paper(), 20, [i * (len(paper()) // 20) for i in range(20)])
        with mock.patch.object(fulltext, "_arxiv_html", lambda aid: paper()), \
                mock.patch.object(fulltext, "_pdf", lambda url: pdf):
            st = fulltext.acquire(cand(arxiv_id="2401.00001"))
        self.assertTrue(st.complete)
        self.assertEqual(st.origins, ["arxiv-html"])
        self.assertEqual(st.cut, "references")
        self.assertIsNotNone(st.pages)
        self.assertLess(st.pages, 20)                      # main text only
        self.assertEqual(st.evidence, "fulltext")
        self.assertIn(fulltext.BODY_START, st.compose())

    def test_falls_back_to_the_open_pdf(self) -> None:
        tried = []

        def pdf(url):
            tried.append(url)
            if "bad" in url:
                return None                                 # a login page, not a PDF
            return fulltext.PdfText(paper(appendix_first=True), 12, list(range(0, 12000, 1000)))

        with mock.patch.object(fulltext, "_pdf", pdf):
            st = fulltext.acquire(cand(pdf_url="https://bad.example/x.pdf", pdf_urls=["https://repo.example/x.pdf"]))
        self.assertTrue(st.complete)
        self.assertEqual(st.cut, "appendix")
        self.assertEqual(tried, ["https://bad.example/x.pdf", "https://repo.example/x.pdf"])

    def test_abstract_only_is_not_complete(self) -> None:
        st = fulltext.acquire(cand())
        self.assertFalse(st.complete)
        self.assertEqual(st.evidence, "abstract")
        self.assertTrue(st.why)

    def test_short_or_overlong_text_is_not_complete(self) -> None:
        with mock.patch.object(fulltext, "_arxiv_html", lambda aid: "Intro\n" + sentences("Main", 20) + "\nReferences\n" + REFS), \
                mock.patch.object(fulltext, "_pdf", lambda url: None):
            self.assertFalse(fulltext.acquire(cand(arxiv_id="2401.00002")).complete)
        with mock.patch.object(fulltext, "_arxiv_html", lambda aid: paper(main_n=3500)), \
                mock.patch.object(fulltext, "_pdf", lambda url: None), \
                mock.patch.object(config, "FULLTEXT_MAX_CHARS", 100_000):
            st = fulltext.acquire(cand(arxiv_id="2401.00003"))
        self.assertFalse(st.complete)
        self.assertIn("one pass", st.why)

    def test_posts(self) -> None:
        post = dict(kind="post", bucket="industry_blog", url="https://blog.example/post")
        with mock.patch.object(fulltext, "_page", lambda url: ""):
            st = fulltext.acquire(cand(content=sentences("Post", 60), **post))
        self.assertTrue(st.complete)
        with mock.patch.object(fulltext, "_page", lambda url: "Short teaser text. " * 20):
            st = fulltext.acquire(cand(content="Teaser.", teaser_only=True, **post))
        self.assertFalse(st.complete)
        self.assertIn("teaser", st.why)
        # a paper's landing page (Truthful AI's /papers/ pages: about 1,700 characters) is not a post to write from
        with mock.patch.object(fulltext, "_page", lambda url: ""):
            st = fulltext.acquire(cand(content=sentences("Page", 23), **post))
        self.assertLess(len(st.body), config.POST_MIN_CHARS)
        self.assertFalse(st.complete)
        self.assertIn("post text only", st.why)


class PoolCheck(unittest.TestCase):
    def test_only_readable_candidates_reach_the_editor(self) -> None:
        def fake_probe(url, **kw):
            if "dead" in url:
                raise FetchError("HTTP 403")
            if "landing" in url:
                return b"<!DOCTYPE html>", "text/html", url
            return b"%PDF-1.7\n", "application/pdf", url

        cs = [cand(title="Arxiv Paper Number One", arxiv_id="2401.00004"),
              cand(title="Abstract Only Paper Here"),
              cand(title="Paper With Landing Then Pdf", pdf_url="https://landing.example/a",
                   pdf_urls=["https://dead.example/b.pdf", "https://repo.example/c.pdf"]),
              cand(title="Paper With Only Dead Links", pdf_url="https://dead.example/d.pdf"),
              cand(title="A Free Blog Post", kind="post", bucket="industry_blog", content=sentences("Post", 30)),
              cand(title="Paywalled Teaser Post", kind="post", bucket="business_blog", teaser_only=True, content="Tease")]
        with mock.patch.object(candidates, "probe", fake_probe), \
                mock.patch("pipeline.fulltext._page", lambda url: "Only a teaser. " * 10):
            kept = candidates.fulltext_ready(cs)
        self.assertEqual([c.title for c in kept],
                         ["Arxiv Paper Number One", "Paper With Landing Then Pdf", "A Free Blog Post"])
        self.assertEqual(kept[1].pdf_url, "https://repo.example/c.pdf")   # the copy that really is a PDF

    def test_paywalled_post_with_a_public_page_is_kept(self) -> None:
        c = cand(title="Paywalled Teaser Post", kind="post", bucket="business_blog", teaser_only=True, content="Tease")
        with mock.patch("pipeline.fulltext._page", lambda url: sentences("Public", 60)):
            kept = candidates.fulltext_ready([c])
        self.assertEqual(len(kept), 1)
        self.assertIn("Public sentence 59", kept[0].content)


class ReadingCoverage(unittest.TestCase):
    BODY = sentences("Body", 500)

    def quotes(self, fractions: list[float]) -> dict:
        out = []
        for f in fractions:
            pos = int(len(self.BODY) * f)
            out.append({"section": "s", "quote": " ".join(self.BODY[pos:pos + 300].split()[1:13]), "notes": "n"})
        return {"sections": out, "prior_work": "p", "contribution": "c"}

    def test_full_coverage_passes(self) -> None:
        notes = self.quotes([(i + 0.5) / 12 for i in range(12)])
        probs, cov = validate.reading_problems(notes, self.BODY, "paper")
        self.assertTrue(cov.complete, cov.summary())
        self.assertEqual([p for p in probs if p.hard], [])

    def test_reading_only_the_first_pages_fails(self) -> None:
        probs, cov = validate.reading_problems(self.quotes([0.02, 0.1, 0.2, 0.3]), self.BODY, "paper")
        self.assertFalse(cov.complete)
        self.assertTrue(validate.hard_failures(probs))
        self.assertIn("没有覆盖正文", probs[0].msg)

    def test_quotes_survive_layout_noise_but_not_paraphrase(self) -> None:
        body = "The classiﬁer was trained on ten thousand examples drawn from the archive.\n" + sentences("Body", 50)
        norm, where = validate._normalize_with_map(body)
        self.assertEqual(validate.locate("The classifier was trained on ten thousand examples", norm, where), 0)
        self.assertEqual(validate.locate("the  classifier, was trained on TEN thousand examples drawn", norm, where), 0)
        self.assertIsNotNone(validate.locate("The classifier was trained on ten thousand examples drawn from the archiv.",
                                             norm, where))      # a slip in one word
        self.assertIsNone(validate.locate("A model learned from many samples taken out of the records", norm, where))

    def test_made_up_quotes_count_for_nothing(self) -> None:
        notes = {"sections": [{"section": "s", "quote": f"An invented sentence number {i} that is not in the text at all",
                               "notes": "n"} for i in range(12)], "prior_work": "p", "contribution": "c"}
        probs, cov = validate.reading_problems(notes, self.BODY, "paper")
        self.assertEqual(cov.found, 0)
        self.assertTrue(validate.hard_failures(probs))

    def test_segments_scale_with_length(self) -> None:
        self.assertEqual(validate.coverage_segments(20_000, "paper"), 3)
        self.assertEqual(validate.coverage_segments(60_000, "paper"), 5)
        self.assertEqual(validate.coverage_segments(500_000, "paper"), 12)
        self.assertEqual(validate.coverage_segments(3_000, "post"), 2)


class Literature(unittest.TestCase):
    def article(self, zh_head: str, en_head: str) -> dict:
        zh = "\n\n".join([config.DETAILED_HEADINGS["zh"][0], "段落。", zh_head, "文献。", *config.DETAILED_HEADINGS["zh"][1:]])
        en = "\n\n".join([config.DETAILED_HEADINGS["en"][0], "Text.", en_head, "Prior.", *config.DETAILED_HEADINGS["en"][1:]])
        return {"zh": {"detailed": zh}, "en": {"detailed": en}}

    def test_subsection_required_in_section_one(self) -> None:
        ok = self.article(config.LITERATURE_HEADINGS["zh"], config.LITERATURE_HEADINGS["en"])
        self.assertEqual(validate.literature_problems(ok), [])
        missing = self.article("", "")
        self.assertEqual(len(validate.hard_failures(validate.literature_problems(missing))), 2)

    def test_close_variants_are_canonicalized(self) -> None:
        self.assertEqual(validate.fix_literature_heading("### 已有文献与本文的贡献", "zh"), config.LITERATURE_HEADINGS["zh"])
        self.assertEqual(validate.fix_literature_heading("### Prior work and its contribution", "en"),
                         config.LITERATURE_HEADINGS["en"])
        self.assertEqual(validate.fix_literature_heading("### 机制细节", "zh"), "### 机制细节")


if __name__ == "__main__":
    unittest.main()
