"""Source helpers that need no network.

    python -m unittest tests.test_sources -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline import candidates  # noqa: E402
from pipeline.models import Candidate  # noqa: E402
from pipeline.sources import openalex  # noqa: E402

TITLE = "Value Leakage: An LLM's Answers Are Silently Shaped by Its Own Values"
ARXIV = {"arxiv_id": "2607.14345", "title": TITLE, "abstract": "We study value leakage. " * 20,
         "authors": ["Jan Betley", "Owain Evans"], "published": "2026-07-15", "year": 2026}


def post(**kw) -> Candidate:
    base = dict(topic="llm", bucket="scholar_blog", kind="post", title=TITLE, url="https://truthful.ai/papers/value-leakage/",
                venue="Truthful AI", venue_short="Truthful AI", source_key="feed:truthfulai", content="A summary. " * 150,
                institutions=["Truthful AI"], scholar="Owain Evans", linked_arxiv={"2607.14345"})
    base.update(kw)
    return Candidate(**base)


class ArxivLookup(unittest.TestCase):
    def test_published_versions_are_matched_through_their_arxiv_location(self) -> None:
        """OpenAlex answers some arXiv DOIs with the merged journal work (its DOI is the journal's)."""
        preprint = {"id": "https://openalex.org/W1", "doi": "https://doi.org/10.48550/arxiv.2411.00001"}
        published = {"id": "https://openalex.org/W2", "doi": "https://doi.org/10.1093/restud/rdag999",
                     "primary_location": {"landing_page_url": "https://doi.org/10.1093/restud/rdag999"},
                     "locations": [{"landing_page_url": "https://arxiv.org/abs/2411.00002v3"}]}
        found = {"10.48550/arxiv.2411.00001": preprint, "10.1093/restud/rdag999": published}
        with mock.patch.object(openalex, "lookup_dois", lambda dois: found):
            got = openalex.lookup_arxiv(["2411.00001", "arXiv:2411.00002v1", "2411.00003"])
        self.assertEqual(got, {"2411.00001": preprint, "2411.00002": published})


class PaperPages(unittest.TestCase):
    """A post that is a paper's own page (title = the linked arXiv paper's title) is read as the paper."""

    def test_the_page_becomes_the_arxiv_paper(self) -> None:
        other = post(title="What we learned running evals this year", url="https://truthful.ai/blog/evals/")
        with mock.patch.object(candidates.arxiv_api, "by_ids", lambda ids: [dict(ARXIV)]):
            out = candidates.papers_behind_pages([post(), other])
        paper, kept = out
        self.assertEqual((paper.kind, paper.arxiv_id, paper.url), ("paper", "2607.14345", "https://arxiv.org/abs/2607.14345"))
        self.assertEqual((paper.bucket, paper.scholar, paper.institutions), ("scholar_paper", "Owain Evans", ["Truthful AI"]))
        self.assertEqual(paper.pdf_url, "https://arxiv.org/pdf/2607.14345")
        self.assertIn("列于 Truthful AI", paper.notes)
        self.assertIs(kept, other)                     # a post about something else stays a post

    def test_lists_and_unreachable_arxiv_leave_posts_alone(self) -> None:
        roundup = post(linked_arxiv={f"2607.143{i:02d}" for i in range(candidates.PAGE_MAX_PAPERS + 1)})
        with mock.patch.object(candidates.arxiv_api, "by_ids", mock.Mock(side_effect=AssertionError("no lookup"))):
            self.assertEqual(candidates.papers_behind_pages([roundup]), [roundup])
        with mock.patch.object(candidates.arxiv_api, "by_ids", mock.Mock(side_effect=candidates.FetchError("HTTP 503"))):
            self.assertEqual(candidates.papers_behind_pages([post()])[0].kind, "post")

    def test_one_work_as_post_and_paper_keeps_the_paper(self) -> None:
        paper = Candidate(topic="llm", bucket="scholar_paper", kind="paper", title=TITLE,
                          url="https://arxiv.org/abs/2607.14345", venue="arXiv", venue_short="arXiv",
                          source_key="openalex:scholars", abstract="Short.", arxiv_id="2607.14345",
                          pdf_url="https://arxiv.org/pdf/2607.14345")
        page = post(linked_arxiv=set())
        kept = candidates.dedupe([paper, page], set())
        self.assertEqual(len(kept), 1)
        self.assertIs(kept[0], paper)
        self.assertEqual((kept[0].scholar, kept[0].institutions), ("Owain Evans", ["Truthful AI"]))


if __name__ == "__main__":
    unittest.main()

