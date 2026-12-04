"""The reader's deletions: feedback.json "removed" -> gone from the site data, kept in history, never picked again;
the schedule gate starts a short removals-only run when they wait on a day with nothing to publish.

    python -m unittest tests.test_removals -v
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

from pipeline import run_daily, schedule, store, taste  # noqa: E402


def article(i: int, date: str = "2030-01-02", topic: str = "stat") -> dict:
    return {"id": f"{date.replace('-', '')}-{topic}-{i:06d}", "date": date, "topic": topic,
            "source_url": f"https://example.org/paper-{i}",
            "source": {"kind": "paper", "title": f"A sufficiently long paper title number {i}", "doi": f"10.1/x.{i}"},
            "zh": {"title": f"标题 {i}"}, "en": {"title": f"Title {i}"}}


class Removals(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        data = root / "site" / "data"
        self.patches = [
            mock.patch.object(store, "DATA_DIR", data),
            mock.patch.object(store, "ARCHIVE_DIR", data / "archive"),
            mock.patch.object(store, "ARTICLES_JSON", data / "articles.json"),
            mock.patch.object(store, "HISTORY_JSON", root / "history.json"),
            mock.patch.object(schedule, "ROOT", root),
            mock.patch.object(taste, "FEEDBACK", root / "feedback.json"),
            mock.patch.object(taste, "_feedback_cache", None),
        ]
        for p in self.patches:
            p.start()
        self.root = root
        self.arts = [article(i) for i in range(4)] + [article(9, "2030-01-01", "econ")]
        store.save_corpus(self.arts)
        h = store.load_history()
        store.remember(h, self.arts)
        store.save_history(h)

    def tearDown(self) -> None:
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def feedback(self, removed: dict) -> None:
        (self.root / "feedback.json").write_text(json.dumps({"events": [], "removed": removed}))

    def test_removed_articles_leave_the_site_but_stay_in_history(self) -> None:
        gone_id = self.arts[1]["id"]
        h = store.load_history()
        gone = store.apply_removals(h, {gone_id: {"on": True, "ts": "2030-01-02T10:00:00Z"},
                                        self.arts[2]["id"]: {"on": False, "ts": "2030-01-02T11:00:00Z"}})
        store.save_history(h)
        self.assertEqual([a["id"] for a in gone], [gone_id])
        index = json.loads(store.ARTICLES_JSON.read_text())
        self.assertNotIn(gone_id, [e["id"] for e in index["catalog"]])
        self.assertNotIn(gone_id, [a["id"] for a in index["articles"]])
        shard = json.loads((store.ARCHIVE_DIR / "2030-01-02.json").read_text())
        self.assertEqual(len(shard["articles"]), 3)
        item = next(i for i in store.load_history()["items"] if i["id"] == gone_id)
        self.assertTrue(item["removed"])
        self.assertTrue(set(item["keys"]) & store.history_keys(store.load_history()))   # still blocks a re-pick
        self.assertEqual(store.apply_removals(store.load_history(), {gone_id: {"on": True}}), [])   # idempotent

    def test_regenerating_a_date_keeps_removed_papers_blocked(self) -> None:
        h = store.load_history()
        store.apply_removals(h, {self.arts[0]["id"]: {"on": True}})
        store.forget_date(h, "2030-01-02")
        self.assertEqual([i["id"] for i in h["items"] if i["date"] == "2030-01-02"], [self.arts[0]["id"]])

    def test_a_fully_deleted_edition_still_counts_as_published(self) -> None:
        h = store.load_history()
        store.apply_removals(h, {a["id"]: {"on": True} for a in self.arts if a["date"] == "2030-01-02"})
        store.save_history(h)
        self.assertFalse(store.edition_exists("2030-01-02"))
        self.assertTrue(store.date_published("2030-01-02"))     # the gate must not write it again

    def test_run_daily_applies_removals_first(self) -> None:
        self.feedback({self.arts[3]["id"]: {"on": True, "ts": "2030-01-02T10:00:00Z"}})
        out = self.root / "github_output"
        with mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(out)}):
            self.assertEqual(run_daily.main(["--removals-only"]), 0)
        self.assertIn("removed=1", out.read_text())
        self.assertEqual(store.pending_removals({self.arts[3]["id"]: {"on": True}}), [])

    def test_schedule_gate_runs_removals_on_a_quiet_day(self) -> None:
        out = self.root / "github_output"
        with mock.patch.object(schedule, "due", lambda: (False, "the edition is already published")), \
                mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(out)}):
            schedule.main()
            self.assertIn("run=false", out.read_text())
            self.feedback({self.arts[0]["id"]: {"on": True, "ts": "2030-01-02T10:00:00Z"}})
            out.write_text("")
            schedule.main()
        self.assertIn("run=true", out.read_text())
        self.assertIn("mode=removals", out.read_text())


if __name__ == "__main__":
    unittest.main()
