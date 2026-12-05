"""llm balance in code: every day's AI picks include an academic piece, an industry blog and a top-venue paper.

    python -m unittest tests.test_editor -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline import candidates, config, editor  # noqa: E402
from pipeline.models import Candidate  # noqa: E402


def cand(bucket: str, i: int, tier: str | None = None) -> Candidate:
    return Candidate(topic="llm", bucket=bucket, kind="post" if bucket.endswith("blog") else "paper",
                     title=f"Candidate number {i} in bucket {bucket}", url=f"https://example.org/{bucket}/{i}", venue="X",
                     venue_short="X", source_key=f"test:{bucket}:{i}", tier=tier)


POOL = [cand("paper", 0), cand("industry_blog", 1), cand("venue_paper", 2, "oral"), cand("scholar_blog", 3),
        cand("venue_paper", 4, "poster"), cand("industry_blog", 5)]


def picks(*idx: int) -> list[editor.Pick]:
    return [editor.Pick(index=i, candidate=POOL[i], mode="exploit", reason="", reason_en="") for i in idx]


def available(picked: list[editor.Pick], per_day: int) -> list[int]:
    taken = {p.index for p in picked}
    avail = [i for i in range(len(POOL)) if i not in taken]
    with mock.patch.dict(config.DAILY_QUOTA, {"llm": per_day}):
        return editor._llm_constraints(POOL, avail, picked)[0]


class Balance(unittest.TestCase):
    """A day with 4 AI picks (the quota until 2026-12-05): two slots are free."""

    def available(self, picked: list[editor.Pick]) -> list[int]:
        return available(picked, 4)

    def test_open_while_there_is_room(self) -> None:
        self.assertEqual(self.available([]), list(range(6)))
        self.assertEqual(self.available(picks(0)), [1, 2, 3, 4, 5])

    def test_last_slots_go_to_what_is_missing(self) -> None:
        # two academic picks, no industry blog and no venue paper yet, two slots left: only those two kinds
        self.assertEqual(self.available(picks(0, 3)), [1, 2, 4, 5])
        # industry done, venue missing, one slot left: venue papers only
        self.assertEqual(self.available(picks(0, 1, 3)), [2, 4])
        # a venue paper also counts as the academic piece
        self.assertEqual(self.available(picks(2, 4, 3)), [1, 5])

    def test_floor_met(self) -> None:
        self.assertEqual(self.available(picks(2, 1, 0)), [3, 4, 5])

    def test_venue_floor_setting(self) -> None:
        self.assertEqual(config.DAILY_QUOTA["llm"], 2)
        self.assertGreaterEqual(config.VENUE_MIN_PER_DAY, 1)
        self.assertIn("venue_paper", config.POOL_MIX["llm"])


class TwoADay(unittest.TestCase):
    """2 AI picks a day (the reader's quota since 2026-12-05): a top-venue paper and an industry blog."""

    def test_both_slots_go_to_the_balance(self) -> None:
        self.assertEqual(available([], 2), [1, 2, 4, 5])           # an industry blog or a venue paper first
        self.assertEqual(available(picks(2), 2), [1, 5])           # then the other kind
        self.assertEqual(available(picks(1), 2), [2, 4])

    def test_two_sub_topics(self) -> None:
        p = picks(2)
        p[0].subtopic = "alignment"
        self.assertEqual(editor._llm_constraints(POOL, [1, 5], p)[2], ["alignment"])   # the second avoids it


class PoolOrder(unittest.TestCase):
    def test_orals_enter_the_pool_first(self) -> None:
        import random

        items = [cand("venue_paper", i, t) for i, t in enumerate(["poster", None, "spotlight", "oral", "poster", "oral"])]
        for seed in range(5):
            ordered = candidates._order("venue_paper", items, random.Random(seed))
            self.assertEqual([c.tier for c in ordered[:3]], ["oral", "oral", "spotlight"])


if __name__ == "__main__":
    unittest.main()
