"""Papers the reader names (run_daily --add): parsing the request, the lookup, and the run that adds them to the
latest edition, written from the complete text like any other article.

    python -m unittest tests.test_manual -v
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline import config, fulltext, manual, run_daily, store, taste  # noqa: E402
from pipeline.fulltext import SourceText  # noqa: E402
from pipeline.models import Candidate  # noqa: E402

FULL_TEXT = " ".join(f"Section {i // 25}, claim {i}: the misreporting rate {i * 31 % 97} falls once audits exceed "
                     f"{i * 17 % 89} per district." for i in range(300))
AUTHOR_PDF = "https://authors.example.org/papers/draft.pdf"


class Parse(unittest.TestCase):
    def test_requests(self) -> None:
        reqs = manual.parse(f"econ 10.1093/restud/rdag130 {AUTHOR_PDF}; llm 2611.10110\nstat https://doi.org/10.1214/AOS/1176344552")
        self.assertEqual([(r.topic, r.ident, r.pdfs) for r in reqs], [
            ("econ", "doi:10.1093/restud/rdag130", [AUTHOR_PDF]),
            ("llm", "arxiv:2611.10110", []),
            ("stat", "doi:10.1214/aos/1176344552", []),
        ])

    def test_ids(self) -> None:
        self.assertEqual(manual.identify("https://arxiv.org/abs/2611.10110v2"), "arxiv:2611.10110")
        self.assertEqual(manual.identify("https://arxiv.org/pdf/2611.10110.pdf"), "arxiv:2611.10110")
        self.assertEqual(manual.identify("arXiv:2611.10110"), "arxiv:2611.10110")
        self.assertEqual(manual.identify("10.48550/arXiv.2611.10110"), "arxiv:2611.10110")
        self.assertEqual(manual.identify("doi:10.3386/w31234"), "doi:10.3386/w31234")
        self.assertEqual(manual.identify("https://openalex.org/W7240072066"), "openalex:W7240072066")
        self.assertEqual(manual.identify("hep-th/9901001"), "arxiv:hep-th/9901001")

    def test_bad_requests(self) -> None:
        for text in ("", "  ;  ", "finance 10.1/x", "econ", "econ not-an-id", "econ 10.1093/x ftp://host/a.pdf",
                     "; ".join(f"llm 2611.1011{i}" for i in range(config.ADD_MAX + 1))):
            with self.assertRaises(manual.BadRequest, msg=text):
                manual.parse(text)


WORK = {
    "id": "https://openalex.org/W7240072066", "doi": "https://doi.org/10.1093/restud/rdag130",
    "display_name": "Juking the Stats: Policing, Misreporting, and Policy Evaluation", "publication_year": 2026,
    "publication_date": "2026-11-25", "type": "article",
    "primary_location": {"source": {"id": "https://openalex.org/S88935262", "display_name": "The Review of Economic Studies"},
                         "landing_page_url": "https://doi.org/10.1093/restud/rdag130", "pdf_url": None},
    "best_oa_location": None, "open_access": {"is_oa": False, "oa_url": None}, "locations": [],
    "authorships": [{"author": {"display_name": "Michael B. Gibilisco"}, "institutions": [{"display_name": "Caltech"}]},
                    {"author": {"display_name": "Carlo M. Horz"}, "institutions": []}],
    "cited_by_count": 0, "abstract_inverted_index": {"Police": [0], "misreport": [1], "crime.": [2]},
}


class Resolve(unittest.TestCase):
    def test_the_readers_pdf_comes_first(self) -> None:
        with mock.patch.object(manual.openalex, "lookup_dois", lambda dois: {"10.1093/restud/rdag130": WORK}):
            c = manual.resolve(manual.Request("econ", "doi:10.1093/restud/rdag130", [AUTHOR_PDF]))
        self.assertEqual((c.topic, c.title, c.url), ("econ", WORK["display_name"], "https://doi.org/10.1093/restud/rdag130"))
        self.assertEqual(c.pdf_url, AUTHOR_PDF)
        self.assertEqual(c.authors, ["Michael B. Gibilisco", "Carlo M. Horz"])
        self.assertEqual(fulltext.pdf_routes(c)[0], AUTHOR_PDF)

    def test_not_found(self) -> None:
        with mock.patch.object(manual.openalex, "lookup_dois", lambda dois: {}):
            with self.assertRaises(manual.BadRequest):
                manual.resolve(manual.Request("econ", "doi:10.1/missing", []))

    def test_fresh_preprint_from_arxiv(self) -> None:
        item = {"arxiv_id": "2611.10110", "title": "Homeopathic Learning", "abstract": "We study homeopathic learning.",
                "authors": ["Matt Clarke"], "published": "2026-11-12", "year": 2026}
        with mock.patch.object(manual.openalex, "lookup_arxiv", lambda ids: {}), \
                mock.patch.object(manual.arxiv_api, "search", lambda q, max_results=3: [item]):
            c = manual.resolve(manual.Request("llm", "arxiv:2611.10110", []))
        self.assertEqual((c.url, c.arxiv_id, c.pdf_url), ("https://arxiv.org/abs/2611.10110", "2611.10110",
                                                          "https://arxiv.org/pdf/2611.10110"))


def article(i: int, date: str = "2030-01-02", topic: str = "econ", url: str | None = None) -> dict:
    return {"id": f"{date.replace('-', '')}-{topic}-{i:06d}", "date": date, "topic": topic,
            "source_url": url or f"https://example.org/paper-{i}",
            "source": {"kind": "paper", "title": f"A sufficiently long paper title number {i}", "doi": f"10.1/x.{i}"},
            "zh": {"title": f"标题 {i}"}, "en": {"title": f"Title {i}"}}


def paper(doi: str = "10.1093/restud/rdag130") -> Candidate:
    return Candidate(topic="econ", bucket="paper", kind="paper", title=WORK["display_name"], url=f"https://doi.org/{doi}",
                     venue="The Review of Economic Studies", venue_short="REStud", source_key="reader",
                     authors=["Michael B. Gibilisco", "Carlo M. Horz"], year=2026, published="2026-11-25",
                     abstract="Police misreport crime. " * 20, doi=doi, pdf_url=AUTHOR_PDF)


class AddRun(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        data = root / "site" / "data"
        self.output = root / "github_output"
        self.output.write_text("")
        self.patches = [
            mock.patch.object(store, "DATA_DIR", data),
            mock.patch.object(store, "ARCHIVE_DIR", data / "archive"),
            mock.patch.object(store, "ARTICLES_JSON", data / "articles.json"),
            mock.patch.object(store, "HISTORY_JSON", root / "history.json"),
            mock.patch.object(taste, "FEEDBACK", root / "feedback.json"),
            mock.patch.object(taste, "_feedback_cache", None),
            mock.patch.object(manual, "resolve", lambda req: paper(req.ident.split(":", 1)[1])),
            mock.patch.object(fulltext, "acquire",
                              lambda c: SourceText(kind="paper", body=FULL_TEXT, complete=True, pages=31, url=c.pdf_url)),
            mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(self.output)}),
        ]
        for p in self.patches:
            p.start()
        for var in ("GITHUB_ACTIONS", "GITHUB_STEP_SUMMARY"):
            os.environ.pop(var, None)
        self.arts = [article(i) for i in range(3)] + [article(9, "2030-01-01", "llm")]
        store.save_corpus(self.arts)
        h = store.load_history()
        store.remember(h, self.arts)
        store.save_history(h)

    def tearDown(self) -> None:
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def add(self, text: str) -> int:
        return run_daily.main(["--mock", "--write", "--add", text, "--seed", "7"])

    def stop_reason(self) -> str | None:
        lines = [x for x in self.output.read_text().splitlines() if x.startswith("stop=")]
        return lines[-1][5:] if lines else None

    def shard(self, date: str = "2030-01-02") -> list[dict]:
        return json.loads((store.ARCHIVE_DIR / f"{date}.json").read_text())["articles"]

    def test_added_to_the_latest_edition(self) -> None:
        self.assertEqual(self.add(f"econ 10.1093/restud/rdag130 {AUTHOR_PDF}"), 0)
        new = [a for a in self.shard() if a.get("selection_mode") == "reader"]
        self.assertEqual(len(new), 1)
        a = new[0]
        self.assertEqual((a["topic"], a["date"], a["editor_reason"]), ("econ", "2030-01-02", manual.REASON["zh"]))
        self.assertEqual(a["source"]["read"]["url"], AUTHOR_PDF)
        self.assertEqual(a["source"]["read"]["pages"], 31)
        self.assertEqual(a["evidence"], "fulltext")
        self.assertIn(a["id"], [i["id"] for i in store.load_history()["items"]])
        self.assertIsNone(self.stop_reason())
        # asking again: it is on the site now, so nothing is written twice
        self.assertEqual(self.add(f"econ 10.1093/restud/rdag130 {AUTHOR_PDF}"), 1)
        self.assertEqual(len([a for a in self.shard() if a.get("selection_mode") == "reader"]), 1)
        self.assertEqual(self.stop_reason(), "no-article")

    def test_a_removed_paper_comes_back_under_a_new_id(self) -> None:
        old_id = "20300102-econ-" + run_daily.sha("https://doi.org/10.1093/restud/rdag130", 6)
        h = store.load_history()
        h["items"].append({"id": old_id, "date": "2030-01-02", "topic": "econ", "title": WORK["display_name"],
                           "source_url": "https://doi.org/10.1093/restud/rdag130",
                           "keys": ["doi:10.1093/restud/rdag130"], "removed": True})
        store.save_history(h)
        (Path(self.tmp.name) / "feedback.json").write_text(json.dumps({"events": [], "removed": {old_id: {"on": True}}}))
        self.assertEqual(self.add("econ 10.1093/restud/rdag130"), 0)
        new = [a for a in self.shard() if a.get("selection_mode") == "reader"]
        self.assertEqual(len(new), 1)
        self.assertNotEqual(new[0]["id"], old_id)
        items = {i["id"]: i for i in store.load_history()["items"]}
        self.assertTrue(items[old_id]["removed"])            # the old entry still blocks the daily picks
        self.assertNotIn("removed", items[new[0]["id"]])
        # the next run applies the reader's old removal again: the new article stays
        run_daily.apply_reader_removals()
        self.assertIn(new[0]["id"], [a["id"] for a in self.shard()])

    def test_no_full_text_no_article(self) -> None:
        with mock.patch.object(fulltext, "acquire", lambda c: SourceText(kind="paper", why="paywalled")):
            self.assertEqual(self.add("econ 10.1093/restud/rdag130"), 1)
        self.assertEqual(len(self.shard()), 3)
        self.assertEqual(self.stop_reason(), "no-article")

    def test_bad_request(self) -> None:
        self.assertEqual(self.add("economics 10.1093/restud/rdag130"), 1)
        self.assertEqual(self.stop_reason(), "bad-request")


if __name__ == "__main__":
    unittest.main()
