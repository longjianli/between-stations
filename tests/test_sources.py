"""Source helpers that need no network.

    python -m unittest tests.test_sources -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline.sources import openalex  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
