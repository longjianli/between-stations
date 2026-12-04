"""Peer review in the articles: the public OpenReview record of an AI paper (found through OpenReview's search, the
only part of its API that answers automated clients) and the writer's "what the reviewers said" subsection. No
network: OpenReview's search is replaced by a fake.

    python -m unittest tests.test_reviews -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline import config, fulltext, validate, writer  # noqa: E402
from pipeline.editor import Pick  # noqa: E402
from pipeline.fulltext import SourceText  # noqa: E402
from pipeline.http import FetchError  # noqa: E402
from pipeline.llm import MockClaude  # noqa: E402
from pipeline.models import Candidate  # noqa: E402
from pipeline.sources import openreview as orv  # noqa: E402
from pipeline.util import today_et  # noqa: E402

GROUP = "ICLR.cc/2027/Conference"
FORUM = "DhZoJjdjzK"
TITLE = "Homeopathic Learning: Diluting poisoned data can strengthen the behaviour it transmits"
ABSTRACT = ("We study homeopathic learning, a phenomenon where poisoned training data with little effect on its own can "
            "create a hidden backdoor once clean, contrasting data is added to the fine-tuning set of the model.")


def note(nid: str, kind: str = "Official_Comment", signer: str = "Authors", forum: str = FORUM,
         replyto: str | None = FORUM, cdate: int = 0, **content: object) -> dict:
    """An API 2 note as OpenReview's search returns it."""
    submission = kind == "Submission"
    return {"id": nid, "forum": forum, "replyto": None if submission else replyto, "cdate": cdate, "domain": GROUP,
            "invitations": [f"{GROUP}/-/Submission" if submission else f"{GROUP}/Submission49363/-/{kind}"],
            "signatures": [f"{GROUP}/Submission49363/{signer}"],
            "content": {k: {"value": v} for k, v in content.items()}}


SUBMISSION = note(FORUM, "Submission", title=TITLE, abstract=ABSTRACT, venue="ICLR 2027 Conference Submission")
DBLP = {"id": "Js4SYy6Gph", "forum": "Js4SYy6Gph", "invitations": ["DBLP.org/-/Record"], "signatures": ["DBLP.org"],
        "content": {"title": {"value": TITLE}, "abstract": {"value": ABSTRACT}}}
REVIEW = note("rev1", "Official_Review", "Reviewer_EtZy", cdate=1, rating=6, confidence=3,
              summary="The paper shows that clean data can activate a poisoned trait.",
              weaknesses="The link to classical backdoors is unclear.")
REPLY_TO_REVIEW = note("ans1", replyto="rev1", cdate=2, title="Response to Reviewer EtZy",
                       comment="We added an MNIST backdoor experiment.")
REPLY_TO_UNSEEN_1 = note("ans2", replyto="revX", cdate=3, title="Response to Reviewer iqtP (Part 1/2)",
                         comment='> **W1.** "The regression model is not enough." We agree and added evidence.')
REPLY_TO_UNSEEN_2 = note("ans3", replyto="ans2", cdate=4, title="Response to Reviewer iqtp (Part 2/2)",
                         comment="With SGD the effect needs longer training.")
SUMMARY = note("sum1", cdate=5, title="Summary of responses and manuscript changes",
               comment="We thank the Reviewers. New experiments: larger models and other triggers.")
OTHER_FORUM = note("zzz1", forum="OtherForum", replyto="OtherForum", title="Response to Reviewer abcd",
                   comment="An unrelated paper.")


class FakeSearch:
    """OpenReview's search: the title's words find the review and two replies (among other forums' notes), the
    reviewer id finds the rest. Records every query."""

    def __init__(self, fail_after: int | None = None) -> None:
        self.queries: list[tuple[int, str, str, int]] = []
        self.fail_after = fail_after

    def __call__(self, api: int, term: str, *, source: str, group: str | None = None, offset: int = 0,
                 limit: int = orv.PAGE) -> list[dict]:
        self.queries.append((api, term, source, offset))
        if self.fail_after is not None and len(self.queries) > self.fail_after:
            raise FetchError("rate-limited: api2.openreview.net asked us to come back in 1 min; skipped this run")
        if source == "forum":
            return [DBLP, SUBMISSION] if api == 2 else []
        if group != GROUP or offset:
            return []
        if term.lower() == "iqtp":
            return [REPLY_TO_UNSEEN_1, REPLY_TO_UNSEEN_2, OTHER_FORUM]
        if "homeopathic" in term:
            return [OTHER_FORUM, REVIEW, REPLY_TO_REVIEW, REPLY_TO_UNSEEN_1, SUMMARY]
        return []


def paper(title: str = "Homeopathic Learning: Diluting Poisoned Fine-Tuning Data Can Strengthen Its Effect",
          topic: str = "llm", **kw: object) -> Candidate:
    base = dict(topic=topic, bucket="paper", kind="paper", title=title, url="https://arxiv.org/abs/2611.10110",
                venue="arXiv", venue_short="arXiv", source_key="test", abstract=ABSTRACT,
                authors=["Matt Clarke", "Ana Ruiz"])
    base.update(kw)
    return Candidate(**base)


class Ids(unittest.TestCase):
    def test_forum_links(self) -> None:
        self.assertEqual(orv.forum_id("https://openreview.net/forum?id=DhZoJjdjzK"), FORUM)
        self.assertEqual(orv.forum_id("https://openreview.net/pdf?id=rJl-b3RcF7"), "rJl-b3RcF7")
        self.assertEqual(orv.forum_id("https://openreview.net/forum?noteId=x1&id=PzcvxEMzvQC"), "PzcvxEMzvQC")
        self.assertIsNone(orv.forum_id("https://arxiv.org/abs/2611.10110"))
        self.assertIsNone(orv.forum_id(None))

    def test_reviewer_ids_in_titles(self) -> None:
        self.assertEqual(orv.named_reviewers("Response to Reviewer iqtP (Part 2/3)"), {"iqtP"})
        self.assertEqual(orv.named_reviewers("Reply to Reviewer_EtZy"), {"EtZy"})
        self.assertEqual(orv.named_reviewers("Response to HePL (1/2)"), {"HePL"})
        self.assertEqual(orv.named_reviewers("Response to Each Reviewer"), set())
        self.assertEqual(orv.named_reviewers("Summary of responses and manuscript changes"), set())


class Notes(unittest.TestCase):
    def test_api2_review(self) -> None:
        n = orv.parse_note(REVIEW)
        self.assertEqual((n.kind, n.who, n.reviewer), ("review", "Reviewer EtZy", "EtZy"))
        self.assertTrue(n.text().startswith("rating: 6；confidence: 3"))
        self.assertIn("weaknesses: The link to classical backdoors is unclear.", n.text())

    def test_api1_decision_and_names(self) -> None:
        raw = {"id": "d1", "forum": "f1", "replyto": "f1", "invitation": "ICLR.cc/2022/Conference/Paper2181/-/Decision",
               "signatures": ["ICLR.cc/2022/Conference/Program_Chairs"],
               "content": {"title": "Paper Decision", "decision": "Accept (Oral)", "comment": "A clear contribution."}}
        n = orv.parse_note(raw)
        self.assertEqual((n.kind, n.who, n.title), ("decision", "Program Chairs", "Paper Decision"))
        self.assertEqual(n.text(), "decision: Accept (Oral)\nA clear contribution.")
        self.assertEqual(orv.parse_note({**raw, "signatures": ["~Jane_Doe1"]}).who, "a reader")    # no names
        self.assertEqual(orv.parse_note({**raw, "signatures": ["ICLR.cc/2019/Conference/Paper9/AnonReviewer2"]}).reviewer,
                         "2")


class SamePaper(unittest.TestCase):
    def test_a_title_revised_for_the_venue(self) -> None:
        self.assertTrue(orv.same_paper(paper(), TITLE, ABSTRACT))          # same words before the colon, same abstract
        self.assertFalse(orv.same_paper(paper(), TITLE, "We study protein folding with graph networks at scale."))
        self.assertTrue(orv.same_paper(paper(title=TITLE, abstract=""), TITLE.upper(), ""))
        self.assertFalse(orv.same_paper(paper(title="Homeopathic Medicine: A Review"), TITLE, ABSTRACT))


class Lookup(unittest.TestCase):
    def lookup(self, c: Candidate, search: FakeSearch) -> orv.Forum | None:
        with mock.patch.object(orv, "_search", search):
            return orv.lookup(c)

    def test_forum_and_replies(self) -> None:
        search = FakeSearch()
        f = self.lookup(paper(), search)
        self.assertIsNotNone(f)
        self.assertEqual((f.id, f.group, f.venue, f.url), (FORUM, GROUP, "ICLR 2027 Conference Submission",
                                                           "https://openreview.net/forum?id=DhZoJjdjzK"))
        self.assertEqual(sorted(n.id for n in f.notes), ["ans1", "ans2", "ans3", "rev1", "sum1"])   # not zzz1
        self.assertEqual(f.reviewer_ids(), ["EtZy", "iqtP"])                 # "iqtp" is the same reviewer
        self.assertEqual(f.reviewers_without_review(), ["iqtP"])
        self.assertEqual(f.summary(), {"url": f.url, "venue": "ICLR 2027 Conference Submission", "reviews": 1,
                                       "responses": 4})
        self.assertIn((2, "iqtP", "reply", 0), search.queries)               # asked by the reviewer's id

    def test_material(self) -> None:
        m = self.lookup(paper(), FakeSearch()).material()
        self.assertIn("会议与状态（OpenReview 上的写法）：ICLR 2027 Conference Submission", m)
        self.assertIn("Reviewer iqtP，但没有取到他们的审稿意见原文", m)
        review = m.index("=== 审稿意见 · Reviewer EtZy ===")
        self.assertLess(review, m.index("=== 作者回复 · Authors · Response to Reviewer EtZy（回应 Reviewer EtZy 的审稿意见） ==="))
        self.assertIn("Response to Reviewer iqtP (Part 1/2)（它回应的那条记录没有取到） ===", m)
        self.assertLess(m.index("(Part 1/2)"), m.index("(Part 2/2)（回复 Authors 的上一条）"))
        self.assertNotIn("An unrelated paper", m)

    def test_the_venue_named_by_a_link_wins(self) -> None:
        older = {**SUBMISSION, "id": "Old1", "forum": "Old1", "cdate": 0, "domain": "ICLR.cc/2026/Conference",
                 "content": {**SUBMISSION["content"], "venue": {"value": "ICLR 2026 Conference Withdrawn Submission"}}}
        newer = {**SUBMISSION, "cdate": 9}
        with mock.patch.object(orv, "_search", lambda api, term, **kw: [newer, older] if api == 2 else []):
            self.assertEqual(orv.find_forum(paper()).id, FORUM)                       # the latest
            self.assertEqual(orv.find_forum(paper(openreview_id="Old1")).id, "Old1")  # the reader's link
            self.assertEqual(orv.find_forum(paper(venue="ICLR 2026")).id, "Old1")     # the venue it came from

    def test_no_forum_and_no_public_review(self) -> None:
        self.assertIsNone(self.lookup(paper(title="Scaling Laws for Neural Language Models", abstract=""), FakeSearch()))
        with mock.patch.object(orv, "_search", lambda api, term, *, source, **kw: [SUBMISSION] if source == "forum" else []):
            self.assertIsNone(orv.lookup(paper()))          # a forum without any review or reply: no subsection

    def test_rate_limit_keeps_what_was_found(self) -> None:
        f = self.lookup(paper(), FakeSearch(fail_after=2))  # the forum search, then the title's words, then stop
        self.assertEqual(sorted(n.id for n in f.notes), ["ans1", "ans2", "rev1", "sum1"])


def submission(nid: str, group: str, venue: str | None = None, venueid: str | None = None, cdate: int = 0) -> dict:
    """A paper's own record (API 2) at a venue, as the forum search returns it."""
    content = {"title": {"value": TITLE}, "abstract": {"value": ABSTRACT}}
    if venue is not None:
        content["venue"] = {"value": venue}
    if venueid is not None:
        content["venueid"] = {"value": venueid}
    return {"id": nid, "forum": nid, "replyto": None, "cdate": cdate, "domain": group,
            "invitations": [f"{group}/-/Submission"], "signatures": [f"{group}/Submission1/Authors"], "content": content}


ICML = "ICML.cc/2025/Conference"
WORKSHOP = "ICLR.cc/2025/Workshop/FM-Wild"
ICML_ORAL = submission("Icml1", ICML, "ICML 2025 oral", ICML, cdate=5)
AT_WORKSHOP = submission("Wk1", WORKSHOP, "ICLR 2025 FM-Wild Workshop", WORKSHOP, cdate=9)
UNDER_REVIEW = submission("Sub1", GROUP, "ICLR 2027 Conference Submission", f"{GROUP}/Submission", cdate=7)


def forum_search(*forums: dict):
    """OpenReview's search with these forums and no replies at all (a venue that publishes no reviews)."""
    def search(api: int, term: str, *, source: str, **kw: object) -> list[dict]:
        return list(forums) if source == "forum" and api == 2 else []
    return search


class Acceptance(unittest.TestCase):
    """Where a paper ended up, from its own OpenReview record."""

    def test_accepted(self) -> None:
        a = orv.acceptance
        self.assertEqual(a("ICML 2025 oral", ICML, ICML), {"venue": "ICML 2025", "tier": "oral"})
        self.assertEqual(a("NeurIPS 2026 poster", "NeurIPS.cc/2026/Conference", "NeurIPS.cc/2026/Conference"),
                         {"venue": "NeurIPS 2026", "tier": "poster"})
        self.assertEqual(a("NeurIPS 2024 spotlightposter", "NeurIPS.cc/2024/Conference", "NeurIPS.cc/2024/Conference"),
                         {"venue": "NeurIPS 2024", "tier": "spotlight"})
        self.assertEqual(a("ICLR 2023 notable top 5%", "ICLR.cc/2023/Conference", "ICLR.cc/2023/Conference"),
                         {"venue": "ICLR 2023", "tier": "oral"})
        self.assertEqual(a("NeurIPS 2023 Main Conference Track Oral", "NeurIPS.cc/2023/Conference",
                           "NeurIPS.cc/2023/Conference"), {"venue": "NeurIPS 2023", "tier": "oral"})
        self.assertEqual(a("Accepted by TMLR", "TMLR", "TMLR"), {"venue": "TMLR", "tier": None})
        self.assertEqual(a("ICLR 2019 Conference Paper", "", "ICLR.cc/2019/Conference"),       # API 1: the label
                         {"venue": "ICLR 2019", "tier": None})
        # the decision is out before the label changes: the decision wins, the name comes from the group
        self.assertEqual(a("ICLR 2027 Conference Submission", f"{GROUP}/Submission", GROUP, "Accept (Poster)"),
                         {"venue": "ICLR 2027", "tier": "poster"})

    def test_not_accepted(self) -> None:
        a = orv.acceptance
        self.assertIsNone(a("ICLR 2027 Conference Submission", f"{GROUP}/Submission", GROUP))        # under review
        self.assertIsNone(a("ICLR 2026 Conference Withdrawn Submission", "ICLR.cc/2026/Conference/Withdrawn_Submission",
                            "ICLR.cc/2026/Conference"))
        self.assertIsNone(a("ICLR 2027 Conference Submission", "", GROUP, "Reject"))
        self.assertIsNone(a("Submitted to ICLR 2019", "", "ICLR.cc/2019/Conference"))
        self.assertIsNone(a("ICLR 2018", "", "ICLR.cc/2018/Conference", "Invite to Workshop Track", labelled=False))
        self.assertIsNone(a("ICLR 2025 FM-Wild Workshop", WORKSHOP, WORKSHOP))                     # not the venue
        self.assertIsNone(a("TMLR", "TMLR/Under_Review", "TMLR"))
        self.assertIsNone(a("ICLR 2027", "", GROUP, labelled=False))     # a label made up from the group says nothing


class ForumChoice(unittest.TestCase):
    def test_accepted_at_a_main_venue_first_workshops_last(self) -> None:
        with mock.patch.object(orv, "_search", forum_search(AT_WORKSHOP, UNDER_REVIEW, ICML_ORAL)):
            self.assertEqual(orv.find_forum(paper()).id, "Icml1")                  # older, but accepted
            self.assertEqual(orv.find_forum(paper(openreview_id="Wk1")).id, "Wk1")  # the reader's link still wins
        with mock.patch.object(orv, "_search", forum_search(AT_WORKSHOP, UNDER_REVIEW)):
            self.assertEqual(orv.find_forum(paper()).id, "Sub1")                   # main track before a workshop
        with mock.patch.object(orv, "_search", forum_search(AT_WORKSHOP)):
            self.assertEqual(orv.find_forum(paper()).id, "Wk1")

    def test_accepted_without_public_reviews(self) -> None:
        with mock.patch.object(orv, "_search", forum_search(ICML_ORAL)):
            f = orv.lookup(paper())
        self.assertIsNotNone(f)                  # no public review: the acceptance alone is worth keeping
        self.assertFalse(f.public_review)
        self.assertEqual(f.summary(), {"url": "https://openreview.net/forum?id=Icml1", "venue": "ICML 2025 oral",
                                       "reviews": 0, "responses": 0,
                                       "accepted": {"venue": "ICML 2025", "tier": "oral"}})
        with mock.patch.object(orv, "_search", forum_search(UNDER_REVIEW)):
            self.assertIsNone(orv.lookup(paper()))                                 # nothing public, nothing decided

    def test_peer_review_keeps_the_record_without_material(self) -> None:
        f = orv.Forum(id="Icml1", api=2, group=ICML, venue="ICML 2025 oral", title=TITLE, venueid=ICML)
        st = SourceText(kind="paper", body="Main text. " * 1000, complete=True)
        with mock.patch.object(orv, "lookup", lambda c: f):
            fulltext.peer_review(paper(), st)
        self.assertEqual(st.openreview["accepted"], {"venue": "ICML 2025", "tier": "oral"})
        self.assertEqual(st.reviews, "")                                           # no subsection to write
        self.assertNotIn("公开审稿记录", st.compose())


class AcquireAttachesReviews(unittest.TestCase):
    def acquire(self, c: Candidate, forum: orv.Forum | None) -> tuple[SourceText, list]:
        calls = []

        def fake_paper(c: Candidate, st: SourceText) -> None:
            st.body, st.complete = "Main text. " * 1000, True

        def fake_lookup(c: Candidate) -> orv.Forum | None:
            calls.append(c)
            return forum

        with mock.patch.object(fulltext, "_paper", fake_paper), mock.patch.object(orv, "lookup", fake_lookup):
            return fulltext.acquire(c), calls

    def test_ai_papers_only(self) -> None:
        f = orv.Forum(id=FORUM, api=2, group=GROUP, venue="ICLR 2027 Conference Submission", title=TITLE,
                      notes=[orv.parse_note(REVIEW)])
        st, calls = self.acquire(paper(), f)
        self.assertEqual(len(calls), 1)
        self.assertEqual(st.openreview["url"], f.url)
        self.assertIn("【公开审稿记录（OpenReview", st.compose())
        st, calls = self.acquire(paper(topic="econ"), f)
        self.assertEqual((calls, st.reviews, st.openreview), ([], "", None))
        st, calls = self.acquire(paper(), None)            # no forum: the article is written all the same
        self.assertTrue(st.complete)
        self.assertNotIn("公开审稿记录", st.compose())


BODY = " ".join(f"Section {i // 25}, claim {i}: the poisoned share {i * 31 % 97} percent sets how often the trigger "
                f"fires once clean data is added." for i in range(300))


def write(c: Candidate, st: SourceText) -> dict | None:
    return writer.write(MockClaude(3), Pick(index=0, candidate=c, mode="explore", reason="理由。", reason_en="Why."), st,
                        "2030-01-02")


class Writer(unittest.TestCase):
    def test_reviewers_subsection_and_link(self) -> None:
        f = orv.Forum(id=FORUM, api=2, group=GROUP, venue="ICLR 2027 Conference Submission", title=TITLE,
                      notes=[orv.parse_note(n) for n in (REVIEW, REPLY_TO_REVIEW)])
        st = SourceText(kind="paper", body=BODY, complete=True, pages=20, reviews=f.material(), openreview=f.summary())
        art = write(paper(), st)
        self.assertIsNotNone(art)
        for lang in ("zh", "en"):
            detailed = art[lang]["detailed"]
            self.assertIn(config.REVIEW_HEADINGS[lang], detailed)
            self.assertGreater(detailed.index(config.REVIEW_HEADINGS[lang]), detailed.index(config.DETAILED_HEADINGS[lang][3]))
            self.assertEqual(art["source"]["openreview"], f.summary())

    def test_no_record_no_subsection(self) -> None:
        art = write(paper(), SourceText(kind="paper", body=BODY, complete=True, pages=20))
        self.assertNotIn(config.REVIEW_HEADINGS["zh"], art["zh"]["detailed"])
        self.assertNotIn("openreview", art["source"])
        self.assertEqual(art["source"]["openreview_checked"], today_et().isoformat())   # looked up: not again today
        self.assertEqual((art["source"]["venue"], art["source"].get("tier")), ("arXiv", None))

    def test_an_arxiv_paper_shown_with_the_venue_that_accepted_it(self) -> None:
        record = {"url": "https://openreview.net/forum?id=Icml1", "venue": "ICML 2025 oral", "reviews": 0,
                  "responses": 0, "accepted": {"venue": "ICML 2025", "tier": "oral"}}
        art = write(paper(), SourceText(kind="paper", body=BODY, complete=True, pages=20, openreview=record,
                                        url="https://arxiv.org/pdf/2611.10110"))
        s = art["source"]
        self.assertEqual((s["venue"], s["venue_short"], s["tier"]), ("ICML 2025", "ICML 2025", "oral"))
        self.assertEqual(s["openreview"], record)
        self.assertEqual(s["read"]["url"], "https://arxiv.org/pdf/2611.10110")      # what was read stays said
        self.assertNotIn(config.REVIEW_HEADINGS["zh"], art["zh"]["detailed"])      # no public review: no subsection

    def test_a_venue_tier_from_the_source(self) -> None:
        c = paper(url="https://openreview.net/forum?id=abc", venue="NeurIPS 2025", venue_short="NeurIPS 2025",
                  tier="spotlight", source_key="neurips")
        art = write(c, SourceText(kind="paper", body=BODY, complete=True, pages=20))
        self.assertEqual((art["source"]["venue_short"], art["source"]["tier"]), ("NeurIPS 2025", "spotlight"))
        econ = write(paper(topic="econ"), SourceText(kind="paper", body=BODY, complete=True, pages=20))
        if econ is not None:
            self.assertNotIn("openreview_checked", econ["source"])                 # AI papers only

    def test_apply_review_record(self) -> None:
        s = {"venue": "arXiv", "venue_short": "arXiv"}
        writer.apply_review_record(s, None, "2030-01-02")
        self.assertEqual(s, {"venue": "arXiv", "venue_short": "arXiv", "openreview_checked": "2030-01-02"})
        under = {"url": "https://openreview.net/forum?id=Sub1", "venue": "ICLR 2027 Conference Submission",
                 "reviews": 4, "responses": 6}
        writer.apply_review_record(s, under, "2030-01-03")
        self.assertEqual((s["venue"], s["openreview"], s["openreview_checked"]), ("arXiv", under, "2030-01-03"))
        accepted = {**under, "venue": "ICLR 2027 Poster", "decision": "Accept (Poster)",
                    "accepted": {"venue": "ICLR 2027", "tier": "poster"}}
        writer.apply_review_record(s, accepted, "2030-02-01")
        self.assertEqual((s["venue"], s["venue_short"], s["tier"]), ("ICLR 2027", "ICLR 2027", "poster"))


class Checks(unittest.TestCase):
    def detailed(self, extra_zh: str, extra_en: str) -> dict:
        zh = "\n\n".join([*config.DETAILED_HEADINGS["zh"], extra_zh])
        en = "\n\n".join([*config.DETAILED_HEADINGS["en"], extra_en])
        return {"zh": {"detailed": zh}, "en": {"detailed": en}}

    def test_review_subsection_in_section_four(self) -> None:
        ok = self.detailed(config.REVIEW_HEADINGS["zh"], config.REVIEW_HEADINGS["en"])
        self.assertEqual(validate.review_problems(ok), [])
        self.assertEqual(len(validate.hard_failures(validate.review_problems(self.detailed("", "")))), 2)

    def test_close_variants_are_canonicalized(self) -> None:
        fix = validate.fix_subheadings
        self.assertEqual(fix("### 审稿人怎么看", "zh"), config.REVIEW_HEADINGS["zh"])
        self.assertEqual(fix("### OpenReview 上的审稿意见", "zh"), config.REVIEW_HEADINGS["zh"])
        self.assertEqual(fix("### What reviewers said on OpenReview", "en"), config.REVIEW_HEADINGS["en"])
        self.assertEqual(fix("### 审稿人视角", "zh"), "### 审稿人视角")
        self.assertEqual(fix("### 已有文献与本文的贡献", "zh"), config.LITERATURE_HEADINGS["zh"])


if __name__ == "__main__":
    unittest.main()
