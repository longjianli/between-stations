"""AI papers already on the site get their OpenReview record later (pipeline/backfill.py): the venue that accepted the
paper, the forum link and, when the reviews are public, the "what the reviewers said" subsection. No network:
OpenReview and arXiv are replaced by fakes, Claude by the mock client.

    python -m unittest tests.test_backfill -v
"""
from __future__ import annotations

import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline import backfill, config, store  # noqa: E402
from pipeline.llm import LLMStop, MockClaude  # noqa: E402
from pipeline.sources import openreview as orv  # noqa: E402

TODAY = dt.date(2030, 3, 1)
NEURIPS = "NeurIPS.cc/2026/Conference"
ICML = "ICML.cc/2025/Conference"


def detailed(lang: str) -> str:
    para = ("正文的一段，讲清这一节的内容，并给出论文里的数字 12 和 0.4。" if lang == "zh" else
            "A paragraph of the section, with the paper's numbers 12 and 0.4, said plainly.")
    return "\n\n".join(part for h in config.DETAILED_HEADINGS[lang] for part in (h, para, para))


def article(n: int, topic: str = "llm", date: str = "2030-02-20", **source: object) -> dict:
    return {"id": f"{date.replace('-', '')}-{topic}-{n:06d}", "date": date, "topic": topic,
            "source_url": f"https://arxiv.org/abs/2611.{n:05d}",
            "source": {"kind": "paper", "title": f"A paper about language models, number {n}", "venue": "arXiv",
                       "venue_short": "arXiv", "arxiv_id": f"2611.{n:05d}", "year": 2026, **source},
            "zh": {"title": f"标题 {n}", "detailed": detailed("zh")},
            "en": {"title": f"Title {n}", "detailed": detailed("en")}}


REVIEW = {"id": "rev1", "forum": "F1", "replyto": "F1", "cdate": 1, "domain": NEURIPS,
          "invitations": [f"{NEURIPS}/Submission1/-/Official_Review"], "signatures": [f"{NEURIPS}/Submission1/Reviewer_Ab12"],
          "content": {"rating": {"value": 6}, "summary": {"value": "A careful study."},
                      "weaknesses": {"value": "Only one model family."}}}


def forum(fid: str, group: str, venue: str, venueid: str, reviewed: bool) -> orv.Forum:
    return orv.Forum(id=fid, api=2, group=group, venue=venue, title="t", venueid=venueid,
                     notes=[orv.parse_note(REVIEW)] if reviewed else [])


class Due(unittest.TestCase):
    def test_which_articles_are_looked_at(self) -> None:
        due = backfill.due
        self.assertTrue(due(article(1), TODAY))                                     # never looked up
        self.assertFalse(due(article(1, topic="econ"), TODAY))
        self.assertFalse(due({**article(1), "sample": True}, TODAY))
        self.assertFalse(due(article(1, kind="post"), TODAY))
        week = (TODAY - dt.timedelta(days=config.REVIEW_RECHECK_DAYS)).isoformat()
        yesterday = (TODAY - dt.timedelta(days=1)).isoformat()
        self.assertFalse(due(article(1, openreview_checked=yesterday), TODAY))      # nothing settled, but checked
        self.assertTrue(due(article(1, openreview_checked=week), TODAY))            # ... a week ago
        under = {"url": "u", "venue": "ICLR 2027 Conference Submission", "reviews": 4, "responses": 2}
        self.assertTrue(due(article(1, openreview_checked=week, openreview=under), TODAY))    # waiting on a decision
        accepted = {"url": "u", "venue": "ICML 2025 oral", "reviews": 0, "responses": 0,
                    "accepted": {"venue": "ICML 2025", "tier": "oral"}}
        self.assertTrue(due(article(1, openreview_checked=week, openreview=accepted), TODAY))  # reviews may follow
        settled = {**under, "decision": "Accept (Poster)", "accepted": {"venue": "ICLR 2027", "tier": "poster"}}
        self.assertFalse(due(article(1, openreview_checked=week, openreview=settled), TODAY))
        old = (TODAY - dt.timedelta(days=config.REVIEW_GIVE_UP_DAYS + 1)).isoformat()
        self.assertFalse(due(article(1, date=old, openreview_checked=week), TODAY))           # given up
        self.assertTrue(due(article(1, date=old, openreview_checked=yesterday, openreview_todo=2), TODAY))  # owed


class PutSection(unittest.TestCase):
    def test_at_the_end_of_section_four_replacing_an_earlier_one(self) -> None:
        head = config.REVIEW_HEADINGS["en"]
        text = detailed("en")
        once = backfill.put_section(text, f"{head}\nFirst version.", head)
        self.assertTrue(once.startswith(text.rstrip()))
        self.assertTrue(once.endswith(f"\n\n{head}\nFirst version."))
        twice = backfill.put_section(once, f"{head}\nSecond version.", head)
        self.assertEqual(twice.count(head), 1)
        self.assertNotIn("First version.", twice)
        self.assertTrue(twice.endswith(f"\n\n{head}\nSecond version."))
        # an earlier subsection that is followed by another one: only it is replaced
        other = "### Other notes\nKept."
        mid = f"{text}\n\n{head}\nOld.\n\n{other}"
        out = backfill.put_section(mid, f"{head}\nNew.", head)
        self.assertNotIn("Old.", out)
        self.assertIn(other, out)
        self.assertLess(out.index(other), out.index(f"{head}\nNew."))


class Run(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        data = Path(self.tmp.name) / "site" / "data"
        self.patches = [mock.patch.object(store, "DATA_DIR", data),
                        mock.patch.object(store, "ARCHIVE_DIR", data / "archive"),
                        mock.patch.object(store, "ARTICLES_JSON", data / "articles.json"),
                        mock.patch.object(backfill.arxiv_api, "by_ids",
                                          lambda ids: [{"arxiv_id": i, "abstract": f"Abstract of {i}."} for i in ids])]
        for p in self.patches:
            p.start()
        self.forums = {
            1: forum("F1", NEURIPS, "NeurIPS 2026 poster", NEURIPS, reviewed=True),    # reviews public
            2: forum("F2", ICML, "ICML 2025 oral", ICML, reviewed=False),              # accepted, no reviews
            3: None,                                                                    # no forum found
        }
        self.looked_up: list[str] = []
        store.save_corpus([article(1), article(2), article(3), article(4, topic="econ")])

    def tearDown(self) -> None:
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def lookup(self, c):
        self.looked_up.append(c.title)
        n = int(c.title.rsplit(" ", 1)[-1])
        assert c.abstract == f"Abstract of 2611.{n:05d}."                  # the arXiv abstract helps match the forum
        return self.forums.get(n)

    def run_backfill(self, llm, today: dt.date = TODAY, **kw) -> dict[str, dict]:
        with mock.patch.object(orv, "lookup", self.lookup):
            self.rows = backfill.run(llm, today=today, **kw)
        return {a["id"]: a for a in store.load_corpus()}

    def test_venue_link_and_subsection(self) -> None:
        llm = MockClaude()
        arts = self.run_backfill(llm)
        a1, a2, a3, a4 = (arts[article(n, topic="econ" if n == 4 else "llm")["id"]] for n in (1, 2, 3, 4))
        # NeurIPS, reviews public: shown as NeurIPS 2026 · poster, with the subsection at the end of section 4
        s = a1["source"]
        self.assertEqual((s["venue"], s["venue_short"], s["tier"]), ("NeurIPS 2026", "NeurIPS 2026", "poster"))
        self.assertEqual(s["openreview"]["url"], "https://openreview.net/forum?id=F1")
        self.assertEqual(s["openreview_checked"], TODAY.isoformat())
        self.assertNotIn("openreview_todo", s)
        for lang in ("zh", "en"):
            text = a1[lang]["detailed"]
            self.assertTrue(text.startswith(detailed(lang)))                       # nothing else changed
            self.assertGreater(text.index(config.REVIEW_HEADINGS[lang]), text.index(config.DETAILED_HEADINGS[lang][3]))
        # ICML: the venue and the link, no Claude call, no subsection
        s = a2["source"]
        self.assertEqual((s["venue"], s["tier"]), ("ICML 2025", "oral"))
        self.assertEqual(s["openreview"]["accepted"], {"venue": "ICML 2025", "tier": "oral"})
        self.assertEqual(a2["en"]["detailed"], detailed("en"))
        # no forum: only the date of the check
        self.assertEqual((a3["source"]["venue"], a3["source"]["openreview_checked"]), ("arXiv", TODAY.isoformat()))
        self.assertNotIn("openreview", a3["source"])
        self.assertNotIn("openreview_checked", a4["source"])                       # not an AI paper
        self.assertEqual(llm.usage.calls, 1)
        self.assertEqual(len(self.looked_up), 3)

        # the same day again: nothing due; a week later, the two that are not settled are looked at again
        self.looked_up.clear()
        self.run_backfill(llm)
        self.assertEqual(self.looked_up, [])
        self.run_backfill(llm, today=TODAY + dt.timedelta(days=config.REVIEW_RECHECK_DAYS))
        self.assertEqual(sorted(self.looked_up), ["A paper about language models, number 2",
                                                  "A paper about language models, number 3"])
        self.assertEqual(llm.usage.calls, 1)                                        # nothing new to write

    def test_a_record_that_changed_is_written_again(self) -> None:
        self.forums[1] = forum("F1", NEURIPS, "NeurIPS 2026 Conference Submission", f"{NEURIPS}/Submission", True)
        llm = MockClaude()
        arts = self.run_backfill(llm)
        a1 = arts[article(1)["id"]]
        self.assertEqual((a1["source"]["venue"], llm.usage.calls), ("arXiv", 1))   # under review: still arXiv
        self.assertIn(config.REVIEW_HEADINGS["zh"], a1["zh"]["detailed"])
        self.forums[1] = forum("F1", NEURIPS, "NeurIPS 2026 poster", NEURIPS, True)  # accepted a week later
        arts = self.run_backfill(llm, today=TODAY + dt.timedelta(days=config.REVIEW_RECHECK_DAYS))
        a1 = arts[article(1)["id"]]
        self.assertEqual((a1["source"]["venue"], llm.usage.calls), ("NeurIPS 2026", 2))
        self.assertEqual(a1["zh"]["detailed"].count(config.REVIEW_HEADINGS["zh"]), 1)

    def test_reviews_from_another_forum_keep_their_link(self) -> None:
        # written from a workshop's public review; the paper is then accepted at ICML, which publishes none
        workshop = {"url": "https://openreview.net/forum?id=Wk1", "venue": "ICLR 2025 FM-Wild Workshop", "reviews": 3,
                    "responses": 2}
        a2 = article(2, openreview=workshop, openreview_checked="2030-02-20")
        for lang in ("zh", "en"):
            a2[lang]["detailed"] = backfill.put_section(a2[lang]["detailed"], f"{config.REVIEW_HEADINGS[lang]}\nText.",
                                                        config.REVIEW_HEADINGS[lang])
        store.save_corpus([a2])
        llm = MockClaude()
        arts = self.run_backfill(llm)
        s = arts[a2["id"]]["source"]
        self.assertEqual((s["venue"], s["tier"]), ("ICML 2025", "oral"))
        self.assertEqual(s["openreview"], {**workshop, "accepted": {"venue": "ICML 2025", "tier": "oral"}})
        self.assertEqual(arts[a2["id"]]["en"]["detailed"], a2["en"]["detailed"])      # the subsection stays
        self.assertEqual(llm.usage.calls, 0)
        self.assertTrue(backfill.settled(s["openreview"]))

    def test_a_subsection_that_fails_its_checks_is_tried_on_later_runs(self) -> None:
        class Bad(MockClaude):
            def json(self, purpose, **kw):
                self.usage.calls += 1
                return {"review_zh": "没有小标题。", "review_en": "No heading."}

        llm = Bad()
        arts = self.run_backfill(llm)
        a1 = arts[article(1)["id"]]
        self.assertEqual(a1["source"]["openreview_todo"], backfill.TRIES - 1)
        self.assertEqual(a1["en"]["detailed"], detailed("en"))                      # left as it was
        self.assertEqual(llm.usage.calls, 2)                                        # a draft and one revision
        self.assertEqual(a1["source"]["venue"], "NeurIPS 2026")                     # the venue is shown all the same
        for _ in range(backfill.TRIES - 1):
            arts = self.run_backfill(llm)                                           # due again the same day
        a1 = arts[article(1)["id"]]
        self.assertNotIn("openreview_todo", a1["source"])                           # given up
        self.assertEqual(llm.usage.calls, 2 * backfill.TRIES)
        self.run_backfill(llm)
        self.assertEqual(llm.usage.calls, 2 * backfill.TRIES)

    def test_writes_left_for_the_next_run(self) -> None:
        arts = self.run_backfill(MockClaude(), limit_writes=0)
        a1 = arts[article(1)["id"]]
        self.assertEqual(a1["source"]["openreview_todo"], backfill.TRIES)
        self.assertNotIn(config.REVIEW_HEADINGS["en"], a1["en"]["detailed"])
        llm = MockClaude()
        arts = self.run_backfill(llm)                                               # the same day: it is owed
        self.assertIn(config.REVIEW_HEADINGS["en"], arts[article(1)["id"]]["en"]["detailed"])
        self.assertNotIn("openreview_todo", arts[article(1)["id"]]["source"])
        self.assertEqual(llm.usage.calls, 1)

    def test_a_stop_saves_what_was_done(self) -> None:
        class Out(MockClaude):
            def json(self, purpose, **kw):
                raise LLMStop("usage limit")

        with self.assertRaises(LLMStop):
            self.run_backfill(Out())
        arts = {a["id"]: a for a in store.load_corpus()}
        a1 = arts[article(1)["id"]]
        self.assertEqual(a1["source"]["venue"], "NeurIPS 2026")                     # the record is kept
        self.assertEqual(a1["source"]["openreview_todo"], backfill.TRIES)           # the subsection is owed

    def test_dry_run_changes_nothing(self) -> None:
        before = store.load_corpus()
        with mock.patch.object(orv, "lookup", self.lookup):
            rows = backfill.run(MockClaude(), today=TODAY, dry=True)
        self.assertEqual(len(rows), 3)
        self.assertEqual(store.load_corpus(), before)


if __name__ == "__main__":
    unittest.main()
