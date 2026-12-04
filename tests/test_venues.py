"""Top-venue papers (pipeline/sources/venues.py) without network: the tier rule, conference-file parsing, tier-weighted
sampling, history exclusion, full-text routes, venue PDF links and the influential-paper fields.

    python -m unittest tests.test_venues -v
"""
from __future__ import annotations

import random
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline.http import FetchError  # noqa: E402
from pipeline.sources import arxiv, openalex, venues  # noqa: E402
from pipeline.util import identity_keys, title_key  # noqa: E402

ABSTRACT = ("We study how a learner can adapt to an unknown environment from a few noisy samples, give a simple "
            "algorithm with a matching lower bound, and show in experiments on three benchmarks that it beats "
            "strong baselines while using a fraction of their compute. ")
SHORT = "Too short to stand in for an abstract."


def item(name: str, decision: str | None = "Accept (poster)", eventtype: str = "Poster", event_type: str | None = None,
         abstract: str = ABSTRACT, authors: tuple[str, ...] = ("Ada Lovelace",), paper_url: str | None = None,
         paper_pdf_url: str | None = None, virtualsite_url: str | None = None, sourceurl: str | None = None) -> dict:
    """One entry of a virtual-site orals-posters JSON file."""
    return {"name": name, "decision": decision, "eventtype": eventtype, "event_type": event_type, "abstract": abstract,
            "authors": [{"fullname": a, "institution": "Analytical Engine Lab"} for a in authors],
            "paper_url": paper_url, "paper_pdf_url": paper_pdf_url, "virtualsite_url": virtualsite_url,
            "sourceurl": sourceurl, "uid": "x"}


def page(items: list[dict]) -> dict:
    return {"count": len(items), "next": None, "previous": None, "results": items}


def inverted(text: str) -> dict:
    inv: dict[str, list[int]] = {}
    for i, w in enumerate(text.split()):
        inv.setdefault(w, []).append(i)
    return inv


def work(title: str, wid: str, *, source: str | None = None, landing: str | None = None, pdf: str | None = None,
         arxiv_id: str | None = None, arxiv_primary: bool = False, doi: str | None = None,
         abstract: str | None = ABSTRACT, cites: int = 500, year: int = 2020,
         authors: tuple[str, ...] = ("Ada Lovelace",)) -> dict:
    """An OpenAlex work: a venue location (source / landing / pdf) and optionally an arXiv one (primary or not)."""
    venue_loc = {"landing_page_url": landing, "pdf_url": pdf, "is_oa": bool(pdf),
                 "source": {"id": f"https://openalex.org/{source}", "display_name": "Venue"} if source else None}
    locs = [venue_loc]
    if arxiv_id:
        arx = {"landing_page_url": f"http://arxiv.org/abs/{arxiv_id}", "pdf_url": f"https://arxiv.org/pdf/{arxiv_id}",
               "is_oa": True, "source": {"id": "https://openalex.org/S4306400194", "display_name": "arXiv"}}
        locs = [arx, venue_loc] if arxiv_primary else [venue_loc, arx]
    return {"id": f"https://openalex.org/{wid}", "doi": f"https://doi.org/{doi}" if doi else None, "display_name": title,
            "publication_year": year, "publication_date": f"{year}-06-01", "type": "article",
            "primary_location": locs[0], "locations": locs, "best_oa_location": venue_loc if pdf else None,
            "open_access": {"is_oa": bool(pdf)}, "cited_by_count": cites,
            "abstract_inverted_index": inverted(abstract) if abstract else None,
            "authorships": [{"author": {"display_name": a}, "institutions": [{"display_name": "Some University"}]}
                            for a in authors],
            "ids": {"openalex": f"https://openalex.org/{wid}", **({"arxiv": f"https://arxiv.org/abs/{arxiv_id}"}
                                                                  if arxiv_id else {})}}


def location(source: str, name: str, type_: str, landing: str, pdf: str | None = None) -> dict:
    return {"landing_page_url": landing, "pdf_url": pdf, "is_oa": bool(pdf),
            "source": {"id": f"https://openalex.org/{source}", "display_name": name, "type": type_}}


def with_primary(w: dict, loc: dict) -> dict:
    """The work with one more location in front of the others: its primary location."""
    return {**w, "primary_location": loc, "locations": [loc, *w["locations"]]}


def with_location(w: dict, loc: dict, **fields) -> dict:
    """The work with one more location after the others (and the given fields replaced)."""
    return {**w, "locations": [*w["locations"], loc], **fields}


def arxiv_entry(title: str, aid: str, abstract: str = ABSTRACT, authors: tuple[str, ...] = ("Ada Lovelace",)) -> dict:
    return {"arxiv_id": aid, "title": title, "abstract": abstract, "authors": list(authors), "published": "2024-02-01",
            "year": 2024, "categories": ["cs.LG"], "comment": "", "journal_ref": "", "doi": None}


# =========================================================================== the tier rule

class TierRule(unittest.TestCase):
    CASES = [
        # (file, decision, eventtype, event_type, tier)
        ("neurips-2020", None, "Oral", None, "oral"),
        ("neurips-2020", None, "Poster", None, "poster"),
        ("neurips-2021", "Accept (Oral)", "Poster", None, "oral"),
        ("neurips-2021", "Accept (Spotlight)", "Spotlight", None, "spotlight"),
        ("neurips-2022", "Accept", "Spotlight", None, "spotlight"),
        ("neurips-2022", "no pre-recording", "Spotlight", None, "spotlight"),
        ("neurips-2022", "Accept", "Poster", None, "poster"),
        ("neurips-2023", "Accept (Outstanding Paper)", "Poster", "Poster", "oral"),
        ("neurips-2024", "Accept (oral)", "Poster", "Oral Poster", "oral"),
        ("neurips-2024", "Accept (Spotlight)", "Poster", "Spotlight Poster", "spotlight"),
        ("neurips-2024", "Accept (Poster)", "Poster", "Poster", "poster"),
        ("neurips-2025", "Accept (oral)", "Poster", "{location} Oral Poster", "oral"),
        ("neurips-2025", "", "Oral", "San Diego Oral", "oral"),
        ("neurips-2025", "Accept (spotlight)", "Poster", "{location} Spotlight Poster", "spotlight"),
        ("neurips-2026", "Accept", "Poster", "Poster", "poster"),
        ("icml-2020", None, "Poster", None, "poster"),
        ("icml-2021", "Oral", "Oral", None, "oral"),
        ("icml-2021", "Spotlight", "Poster", None, "spotlight"),
        ("icml-2022", "Accept for Long Presentation", "Poster", None, "oral"),
        ("icml-2022", "Accept for Long Presentation", "Oral", None, "oral"),
        ("icml-2022", "Accept for Short Presentation", "Spotlight", None, "poster"),
        ("icml-2022", "Accept for Short Presentation", "Poster", None, "poster"),
        ("icml-2023", "Accept (Oral & Poster)", "Poster", None, "oral"),
        ("icml-2024", "Accept (Oral)", "Oral", "Oral", "oral"),
        ("icml-2024", "Accept (Spotlight)", "Poster", "Spotlight Poster", "spotlight"),
        ("icml-2025", "Accept (spotlight poster)", "Poster", "Spotlight Poster", "spotlight"),
        ("icml-2025", "Accept (oral)", "Poster", "Oral Poster", "oral"),
        ("icml-2026", "Accept (spotlight)", "Oral", "Oral", "oral"),
        ("icml-2026", "Accept (spotlight)", "Poster", "Poster", "spotlight"),
        ("icml-2026", "Accept (regular)", "Poster", "Poster", "poster"),
        ("iclr-2020", None, "Poster", None, "poster"),
        ("iclr-2021", "Spotlight", "Poster", None, "spotlight"),
        ("iclr-2022", "Accept (Oral)", "Oral", None, "oral"),
        ("iclr-2022", "Accept (Spotlight)", "Poster", None, "spotlight"),
        ("iclr-2023", "Accept: notable-top-5%", "Poster", None, "oral"),
        ("iclr-2023", "Accept: notable-top-25%", "Oral", None, "oral"),
        ("iclr-2023", "Accept: notable-top-25%", "Poster", None, "spotlight"),
        ("iclr-2023", "Accept: poster", "Poster", None, "poster"),
        ("iclr-2025", "Accept (Poster)", "Poster", "Poster", "poster"),
        ("iclr-2026", "Accept (Oral)", "Poster", "Poster", "oral"),
    ]

    def test_every_observed_format(self) -> None:
        for file, decision, eventtype, event_type, tier in self.CASES:
            with self.subTest(file=file, decision=decision, eventtype=eventtype, event_type=event_type):
                self.assertEqual(venues.tier_of(decision, eventtype, event_type), tier)

    def test_case_and_missing_values(self) -> None:
        self.assertEqual(venues.tier_of("ACCEPT (ORAL)"), "oral")
        self.assertEqual(venues.tier_of(None, None, None), "poster")
        self.assertEqual(venues.tier_of("Accept (poster)", "Poster", "Choral Poster"), "poster")   # a word, not "oral"


# =========================================================================== conference files

class ConferenceFile(unittest.TestCase):
    def test_an_oral_listed_twice_is_one_paper_with_the_links_of_both(self) -> None:
        data = page([
            item("Learning to Learn,  Quickly", "Accept (Oral)", "Oral", "Oral", virtualsite_url="/virtual/2024/oral/1"),
            item("Learning to learn quickly", "Accept (Oral)", "Poster", "Poster",
                 paper_pdf_url="https://proceedings.mlr.press/v235/lovelace24a.html"),
            item("Another Poster Paper", "Accept (Poster)", "Poster", "Poster"),
        ])
        papers = venues.parse_conference(data, "icml", 2024)
        self.assertEqual(len(papers), 2)
        oral = papers[0]
        self.assertEqual(oral.tier, "oral")
        self.assertEqual(oral.title, "Learning to Learn, Quickly")
        self.assertEqual(oral.links, ["https://proceedings.mlr.press/v235/lovelace24a.html"])
        self.assertEqual(oral.page, "https://icml.cc/virtual/2024/oral/1")

    def test_the_highest_tier_wins_whatever_the_order(self) -> None:
        data = page([item("Same Paper Title Here", "Accept (spotlight)", "Poster", "Poster"),
                     item("Same Paper Title Here", "Accept (spotlight)", "Oral", "Oral")])
        self.assertEqual([p.tier for p in venues.parse_conference(data, "icml", 2026)], ["oral"])

    def test_sessions_blog_posts_and_outreach_posters_are_not_papers(self) -> None:
        data = page([
            item("Lightning Talks 4B-1", None, "Spotlight", virtualsite_url="/virtual/2022/session/64760"),
            item("An Illustrated Guide to Sparse Differentiation", "Accept", "Poster", "Blog Track Poster",
                 sourceurl="https://openreview.net/group?id=ICLR.cc/2025/BlogPosts"),
            item("A Youth-Led AI Education Program", None, "Poster", "Bridging the Future Poster", abstract=""),
            item("A Real Research Paper Title", "Accept", "Spotlight"),
        ])
        self.assertEqual([p.title for p in venues.parse_conference(data, "neurips", 2022)], ["A Real Research Paper Title"])

    def test_html_in_an_abstract_is_removed(self) -> None:
        data = page([item("A Paper With Markup In Its Abstract", abstract="<p>We show &amp; prove things.</p>")])
        self.assertEqual(venues.parse_conference(data, "neurips", 2022)[0].abstract, "We show & prove things.")


# =========================================================================== tier-weighted sampling

def papers(n_oral: int, n_spotlight: int, n_poster: int) -> list[venues.Paper]:
    out = []
    for tier, n in (("oral", n_oral), ("spotlight", n_spotlight), ("poster", n_poster)):
        out += [venues.Paper("neurips", 2024, f"{tier} paper number {i}", tier) for i in range(n)]
    return out


class Sampling(unittest.TestCase):
    def first(self, pool: list[venues.Paper], seed: int, n: int = 1) -> list[str]:
        order = venues.tier_order(pool, random.Random(seed))
        return [next(order).title for _ in range(n)]

    def test_deterministic_per_seed(self) -> None:
        pool = papers(5, 10, 40)
        self.assertEqual(self.first(pool, 7, 10), self.first(pool, 7, 10))
        self.assertGreater(len({tuple(self.first(pool, s, 10)) for s in range(10)}), 1)

    def test_an_oral_is_picked_far_more_often_than_its_share(self) -> None:
        pool = papers(1, 0, 50)
        hits = sum(self.first(pool, seed) == ["oral paper number 0"] for seed in range(400))
        # weights renormalized over the tiers present: 0.5 / (0.5 + 0.2) = 0.71, against 1/51 = 0.02 uniformly
        self.assertGreater(hits / 400, 0.5)

    def test_without_replacement_and_only_the_tiers_a_file_has(self) -> None:
        pool = papers(0, 0, 30)
        order = list(venues.tier_order(pool, random.Random(3)))
        self.assertEqual(sorted(p.title for p in order), sorted(p.title for p in pool))


# =========================================================================== venue PDF links

class VenueLinks(unittest.TestCase):
    def link(self, url: str) -> tuple[str, str | None, int | None]:
        v = venues.venue_link(url)
        self.assertIsNotNone(v, url)
        return v.page, v.pdf, v.year

    def test_neurips_and_iclr_proceedings(self) -> None:
        h = "ec79d4bed810ed64267d169b0d37373e"
        self.assertEqual(self.link(f"https://proceedings.neurips.cc//paper_files/paper/2020/hash/{h}-Abstract.html"),
                         (f"https://proceedings.neurips.cc/paper_files/paper/2020/hash/{h}-Abstract.html",
                          f"https://proceedings.neurips.cc/paper_files/paper/2020/file/{h}-Paper.pdf", 2020))
        page_, pdf, _ = self.link(f"https://proceedings.neurips.cc/paper_files/paper/2024/hash/{h}-Abstract-Conference.html")
        self.assertEqual(pdf, f"https://proceedings.neurips.cc/paper_files/paper/2024/file/{h}-Paper-Conference.pdf")
        _, pdf, _ = self.link(f"https://proceedings.neurips.cc/paper_files/paper/2024/hash/{h}-Abstract-Datasets_and_Benchmarks_Track.html")
        self.assertEqual(pdf, f"https://proceedings.neurips.cc/paper_files/paper/2024/file/{h}-Paper-Datasets_and_Benchmarks_Track.pdf")
        self.assertEqual(self.link(f"http://papers.nips.cc/paper/2016/file/{h}-Paper.pdf")[:2],
                         (f"https://papers.nips.cc/paper/2016/hash/{h}-Abstract.html",
                          f"https://papers.nips.cc/paper/2016/file/{h}-Paper.pdf"))
        self.assertEqual(self.link("http://papers.nips.cc/paper/5423-generative-adversarial-nets.pdf")[:2],
                         ("https://papers.nips.cc/paper/5423-generative-adversarial-nets",
                          "https://papers.nips.cc/paper/5423-generative-adversarial-nets.pdf"))
        v = venues.venue_link(f"https://proceedings.iclr.cc/paper_files/paper/2025/hash/{h}-Abstract-Conference.html")
        self.assertEqual((v.kind, v.pdf), ("iclr", f"https://proceedings.iclr.cc/paper_files/paper/2025/file/{h}-Paper-Conference.pdf"))

    def test_pmlr_by_volume(self) -> None:
        self.assertEqual(self.link("http://proceedings.mlr.press/v139/zhou21d.html"),
                         ("https://proceedings.mlr.press/v139/zhou21d.html",
                          "https://proceedings.mlr.press/v139/zhou21d/zhou21d.pdf", 2021))
        self.assertEqual(self.link("https://proceedings.mlr.press/v247/christ24a.html")[1],
                         "https://proceedings.mlr.press/v247/christ24a/christ24a.pdf")
        for vol, key in ((235, "yang24p"), (245, "haiqiong24a"), (291, "chen25e")):
            self.assertEqual(self.link(f"https://proceedings.mlr.press/v{vol}/{key}.html")[1],
                             f"https://raw.githubusercontent.com/mlresearch/v{vol}/main/assets/{key}/{key}.pdf")
        self.assertEqual(self.link("https://raw.githubusercontent.com/mlresearch/v267/main/assets/chu25c/chu25c.pdf"),
                         ("https://proceedings.mlr.press/v267/chu25c.html",
                          "https://raw.githubusercontent.com/mlresearch/v267/main/assets/chu25c/chu25c.pdf", 2025))
        self.assertEqual(self.link("http://proceedings.mlr.press/v40/Thrampoulidis15.pdf"),
                         ("https://proceedings.mlr.press/v40/Thrampoulidis15.html",
                          "https://proceedings.mlr.press/v40/Thrampoulidis15.pdf", 2015))
        self.assertEqual(self.link("https://proceedings.mlr.press/v125/blanc20a/blanc20a.pdf")[0],
                         "https://proceedings.mlr.press/v125/blanc20a.html")
        # old volumes use two layouts: the page is known, the PDF is not guessed
        self.assertEqual(self.link("https://proceedings.mlr.press/v32/pinheiro14.html")[1], None)

    def test_jmlr(self) -> None:
        self.assertEqual(self.link("https://www.jmlr.org/papers/v23/21-0387.html"),
                         ("https://jmlr.org/papers/v23/21-0387.html",
                          "https://jmlr.org/papers/volume23/21-0387/21-0387.pdf", 2022))
        self.assertEqual(self.link("http://jmlr.csail.mit.edu/papers/volume10/tuv09a/tuv09a.pdf"),
                         ("https://jmlr.org/papers/v10/tuv09a.html", "https://jmlr.org/papers/volume10/tuv09a/tuv09a.pdf",
                          2009))

    def test_other_links_are_not_venue_links(self) -> None:
        for url in ("https://openreview.net/forum?id=UVoxPlv5E1", "https://arxiv.org/abs/2106.05566",
                    "https://jmlr.org/proceedings/papers/v32/pinheiro14.pdf", "https://dl.acm.org/doi/10.5555/1",
                    "", None):
            self.assertIsNone(venues.venue_link(url), url)


# =========================================================================== conference_papers (no network)

ICML_ORAL = "An Oral Paper With a Proceedings Link"
ARXIV_ONLY = "A Spotlight Paper Found Only on arXiv"
NO_ROUTE = "A Poster Paper Without Any Full Text"
NO_ABSTRACT = "A Poster Paper Without Any Abstract"
FROM_OPENALEX = "A Poster Paper Whose Abstract Comes From OpenAlex"
OPENREVIEW_ONLY = "A Poster Paper Linked Only to OpenReview"

CONF_FILE = page([
    item(ICML_ORAL, "Accept (Oral)", "Oral", "Oral"),
    item(ICML_ORAL, "Accept (Oral)", "Poster", "Poster", paper_pdf_url="https://proceedings.mlr.press/v235/lovelace24a.html"),
    item(ARXIV_ONLY, "Accept (Spotlight)", "Poster", "Spotlight Poster", virtualsite_url="/virtual/2024/poster/2"),
    item(NO_ROUTE, paper_url="https://openreview.net/forum?id=abc"),
    item(NO_ABSTRACT, abstract=""),
    item(FROM_OPENALEX, abstract=""),
    item(OPENREVIEW_ONLY),
])
TITLE_WORKS = {
    ICML_ORAL: [work(ICML_ORAL, "W1", source="S4306419644", landing="https://proceedings.mlr.press/v235/lovelace24a.html",
                     pdf="https://raw.githubusercontent.com/mlresearch/v235/main/assets/lovelace24a/lovelace24a.pdf",
                     arxiv_id="2402.00001", year=2024),
                work("An Unrelated Paper About Something Else", "W9", arxiv_id="2402.09999", year=2024)],
    NO_ROUTE: [work(NO_ROUTE, "W3", source="S4306419644", landing="https://dblp.org/rec/x", year=2024)],
    NO_ABSTRACT: [work(NO_ABSTRACT, "W4", arxiv_id="2402.00004", abstract=None, year=2024)],
    FROM_OPENALEX: [work(FROM_OPENALEX, "W5", arxiv_id="2402.00005", year=2024)],
    OPENREVIEW_ONLY: [work(OPENREVIEW_ONLY, "W6", landing="https://openreview.net/forum?id=xyz",
                           pdf="https://openreview.net/pdf?id=xyz", year=2024)],
}
ARXIV = {ARXIV_ONLY: arxiv_entry(ARXIV_ONLY, "2402.00002"), NO_ABSTRACT: arxiv_entry(NO_ABSTRACT, "2402.00004", SHORT)}


def fake_works(filter_: str, **params) -> list[dict]:
    if filter_.startswith("title.search:"):
        query = filter_.split(":", 1)[1].split(",publication_year:")[0]
        return [w for t, ws in TITLE_WORKS.items() if venues._query(t) == query for w in ws]
    raise AssertionError(f"unexpected OpenAlex filter {filter_}")


def fake_arxiv(query: str, max_results: int = 50) -> list[dict]:
    return [e for t, e in ARXIV.items() if f'ti:"{venues._query(t)}"' in query]


class ConferencePapers(unittest.TestCase):
    def setUp(self) -> None:
        self.json_calls: list[str] = []

        def fake_get_json(url: str, **kw) -> dict:
            self.json_calls.append(url)
            self.assertGreaterEqual(kw.get("max_bytes", 0), 30 * 1024 * 1024)    # the files are up to 27 MB
            if "iclr" in url:
                raise FetchError("HTTP 503 for " + url)
            return CONF_FILE

        self.patches = [mock.patch.object(venues, "get_json", fake_get_json),
                        mock.patch.object(openalex, "works", fake_works),
                        mock.patch.object(arxiv, "search", fake_arxiv),
                        mock.patch.object(venues, "CONFERENCES", {"icml": "ICML"}),
                        mock.patch.object(venues, "CONFERENCE_YEARS", (2024,))]
        for p in self.patches:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self.patches):
            p.stop()

    def run_it(self, history: set[str] = frozenset(), per_conf: int = 6, seed: int = 11) -> dict[str, object]:
        return {c.title: c for c in venues.conference_papers(seed, set(history), n_confs=1, per_conf=per_conf)}

    def test_only_papers_with_a_full_text_route_and_an_abstract(self) -> None:
        got = self.run_it()
        self.assertEqual(set(got), {ICML_ORAL, ARXIV_ONLY, FROM_OPENALEX})
        for c in got.values():
            self.assertTrue(c.pdf_url or c.arxiv_id)
            self.assertGreaterEqual(len(c.abstract), 200)
            self.assertNotIn("openreview", c.pdf_url + " ".join(c.pdf_urls) + c.url)

    def test_fields(self) -> None:
        got = self.run_it()
        oral = got[ICML_ORAL]
        self.assertEqual((oral.topic, oral.bucket, oral.kind, oral.tier), ("llm", "venue_paper", "paper", "oral"))
        self.assertEqual((oral.venue, oral.venue_short, oral.source_key), ("ICML 2024", "ICML", "venue:icml-2024"))
        self.assertEqual(oral.url, "https://proceedings.mlr.press/v235/lovelace24a.html")
        self.assertEqual(oral.pdf_url, "https://raw.githubusercontent.com/mlresearch/v235/main/assets/lovelace24a/lovelace24a.pdf")
        self.assertEqual(oral.pdf_urls, ["https://arxiv.org/pdf/2402.00001"])      # venue PDF first, then arXiv
        self.assertEqual((oral.arxiv_id, oral.openalex_id, oral.cited_by, oral.year), ("2402.00001", "W1", 500, 2024))
        self.assertEqual(oral.notes[0], "ICML 2024 · Oral")
        self.assertEqual(oral.authors, ["Ada Lovelace"])
        self.assertEqual(oral.institutions, ["Analytical Engine Lab"])
        self.assertIsNone(oral.published)
        spot = got[ARXIV_ONLY]
        self.assertEqual((spot.tier, spot.arxiv_id, spot.url, spot.pdf_url),
                         ("spotlight", "2402.00002", "https://arxiv.org/abs/2402.00002", "https://arxiv.org/pdf/2402.00002"))
        self.assertEqual(spot.notes[0], "ICML 2024 · Spotlight")
        self.assertEqual(got[FROM_OPENALEX].abstract, ABSTRACT.strip())      # the file had none (as in 2026)

    def test_already_published_papers_are_skipped(self) -> None:
        history = identity_keys(arxiv_id="2402.00002") | {title_key(ICML_ORAL)}
        self.assertEqual(set(self.run_it(history)), {FROM_OPENALEX})

    def test_attempts_are_capped_and_the_result_is_seeded(self) -> None:
        lookups: list[str] = []

        def counting(filter_: str, **params) -> list[dict]:
            lookups.append(filter_)
            return fake_works(filter_, **params)

        with mock.patch.object(openalex, "works", counting):
            for seed in range(12):
                lookups.clear()
                got = list(self.run_it(per_conf=1, seed=seed))
                self.assertLessEqual(len(got), 1)
                self.assertLessEqual(len(lookups), 3)            # at most 3 x per_conf sampled papers resolved
                self.assertEqual(got, list(self.run_it(per_conf=1, seed=seed)))
        firsts = {tuple(self.run_it(per_conf=1, seed=s)) for s in range(12)}
        self.assertGreater(len(firsts), 1)

    def test_a_failing_conference_year_is_logged_and_skipped(self) -> None:
        with mock.patch.object(venues, "CONFERENCES", {"icml": "ICML", "iclr": "ICLR"}):
            with self.assertLogs("pipeline", level="WARNING") as logs:
                got = venues.conference_papers(11, set(), n_confs=2, per_conf=6)
        self.assertEqual(len(self.json_calls), 2)
        self.assertEqual({c.venue for c in got}, {"ICML 2024"})
        self.assertTrue(any("iclr-2024" in line and "503" in line for line in logs.output))

    def test_a_stuck_request_does_not_hold_the_call(self) -> None:
        release = threading.Event()

        def stuck(url: str, **kw) -> dict:
            release.wait(10)
            raise FetchError("released")

        with mock.patch.object(venues, "get_json", stuck), mock.patch.object(venues, "CALL_SECONDS", 0.5):
            with self.assertLogs("pipeline", level="WARNING") as logs:
                started = time.monotonic()
                got = venues.conference_papers(1, set(), n_confs=1)
                took = time.monotonic() - started
                release.set()                    # let the left-behind worker finish (it only logs its failure)
                for t in threading.enumerate():
                    if t.name == "venues: conference papers":
                        t.join(5)
        self.assertEqual(got, [])
        self.assertLess(took, 3)
        self.assertTrue(any("still busy" in line for line in logs.output))


# =========================================================================== influential_papers (no network)

JMLR_WORK = work("River: Machine learning for streaming data in python", "W10", source="S118988714",
                 landing="http://jmlr.org/papers/volume22/20-1380/20-1380.pdf", arxiv_id="2012.04740", cites=448)
JMLR_ARXIV_PRIMARY = work("A Journal Paper Whose Primary Location Is arXiv", "W11", source="S118988714",
                          landing="https://dl.acm.org/doi/10.5555/123", arxiv_id="1801.00011", arxiv_primary=True,
                          cites=300, year=2018)
JMLR_MORE = [work(f"Another Influential Journal Paper {i}", f"W1{i + 2}", source="S118988714",
                  landing=f"https://jmlr.org/papers/volume18/17-00{i}/17-00{i}.pdf", cites=200) for i in range(3)]
COLT_ARXIV_PRIMARY = work("Implicit regularization for deep neural networks driven by an Ornstein-Uhlenbeck process",
                          "W20", source="S4306418075", landing="https://proceedings.mlr.press/v125/blanc20a.html",
                          arxiv_id="1904.09080", arxiv_primary=True, year=2019, cites=189)
COLT_NO_ROUTE = work("A Learning Theory Paper Without Any Full Text", "W21", source="S4306418075",
                     landing="https://dblp.org/rec/conf/colt/x", cites=150)
NEURIPS_SHORT = work("A NeurIPS Paper With a Short Abstract", "W30", source="S4363606243", abstract=SHORT,
                     landing="https://proceedings.neurips.cc/paper_files/paper/2016/hash/b139e104214a08ae3f2ebcce149cdf6e-Abstract.html")
NEURIPS_OK = work("Global Optimality of Local Search for Low Rank Matrix Recovery", "W31", source="S4363606243",
                  landing="https://proceedings.neurips.cc/paper_files/paper/2016/hash/b139e104214a08ae3f2ebcce149cdf6e-Abstract.html",
                  doi="10.48550/arxiv.1605.07221", year=2016, cites=420)
ICLR_WORKSHOP = work("A Workshop Paper Listed Under ICLR", "W32", source="S4306419637",
                     landing="https://dblp.uni-trier.de/db/conf/iclr/iclr2018w.html#X18", arxiv_id="1802.00032")
# OpenAlex also files papers under venues they did not appear at (both cases seen live)
ICML_UNDER_JMLR = with_primary(
    work("An ICML Paper With a Stray JMLR Location", "W15", source="S118988714",
         landing="https://dash.harvard.edu/handle/1/000", arxiv_id="1302.00015"),
    location("S4306419644", "International Conference on Machine Learning", "conference",
             "https://proceedings.mlr.press/v28/zz13.html", "https://proceedings.mlr.press/v28/zz13.pdf"))
JAIR_UNDER_COLT = with_primary(
    work("A JAIR Article With a Stray COLT Location", "W22", source="S4306418075",
         landing="http://dl.acm.org/citation.cfm?id=000", arxiv_id="cs/9403000"),
    location("S139930977", "Journal of Artificial Intelligence Research", "journal", "https://doi.org/10.1613/jair.0"))
NEURIPS_THEN_JMLR = with_primary(       # a conference paper and its journal version, merged into one work
    work("A NeurIPS Paper With a Later JMLR Version", "W16", source="S118988714",
         landing="https://jmlr.org/papers/v17/00-016.html"),
    location("S4363606243", "neural information processing systems", "conference",
             "https://proceedings.neurips.cc/paper_files/paper/2014/hash/0123456789abcdef0123456789abcdef-Abstract.html"))
COLT_THEN_JOURNAL = with_primary(
    work("A COLT Paper With a Later Journal Version", "W23", source="S4306418075",
         landing="https://proceedings.mlr.press/v23/zz12/zz12.pdf"),
    location("S4502562", "IEEE Transactions on Information Theory", "journal", "https://doi.org/10.1109/tit.0"))
ICLR_OPENREVIEW = with_location(
    work("An ICLR Paper Known by Its OpenReview Page", "W33", source="S4306419637",
         landing="https://openreview.net/forum?id=abc"),
    location("S4306402636", "A University Repository", "repository", "https://ora.example.ac.uk/x",
             "https://ora.example.ac.uk/x.pdf"),
    open_access={"is_oa": True, "oa_url": "https://openreview.net/pdf?id=abc"})


class InfluentialPapers(unittest.TestCase):
    def setUp(self) -> None:
        self.calls: list[tuple[str, dict]] = []

        def fake(filter_: str, **params) -> list[dict]:
            self.calls.append((filter_, params))
            if "S118988714" in filter_:
                return [JMLR_WORK, JMLR_ARXIV_PRIMARY, *JMLR_MORE]
            if "S4306418075" in filter_:
                return [COLT_NO_ROUTE, COLT_ARXIV_PRIMARY]
            return [NEURIPS_SHORT, ICLR_WORKSHOP, NEURIPS_OK]

        self.patch = mock.patch.object(openalex, "works", fake)
        self.patch.start()

    def tearDown(self) -> None:
        self.patch.stop()

    def test_fields_name_the_real_venue(self) -> None:
        got = {c.openalex_id: c for c in venues.influential_papers(3, set())}
        self.assertEqual(set(got), {"W10", "W11", "W20", "W31"})
        river = got["W10"]
        self.assertEqual((river.topic, river.bucket, river.kind, river.tier), ("llm", "venue_paper", "paper", None))
        self.assertEqual((river.venue, river.venue_short, river.source_key),
                         ("Journal of Machine Learning Research", "JMLR", "venue:influential-jmlr"))
        self.assertEqual(river.url, "https://jmlr.org/papers/v22/20-1380.html")
        self.assertEqual(river.pdf_url, "https://jmlr.org/papers/volume22/20-1380/20-1380.pdf")
        self.assertEqual((river.arxiv_id, river.year, river.cited_by), ("2012.04740", 2021, 448))
        self.assertIn("高被引（OpenAlex 被引 448）", river.notes)
        self.assertGreaterEqual(len(river.abstract), 200)
        on_arxiv = got["W11"]          # arXiv is its primary location: still a JMLR paper
        self.assertEqual((on_arxiv.venue, on_arxiv.venue_short), ("Journal of Machine Learning Research", "JMLR"))
        self.assertEqual((on_arxiv.url, on_arxiv.pdf_url), ("https://arxiv.org/abs/1801.00011", "https://arxiv.org/pdf/1801.00011"))
        colt = got["W20"]
        self.assertEqual((colt.venue, colt.venue_short, colt.source_key), ("COLT 2020", "COLT", "venue:influential-colt"))
        self.assertEqual((colt.url, colt.pdf_url), ("https://proceedings.mlr.press/v125/blanc20a.html",
                                                    "https://proceedings.mlr.press/v125/blanc20a/blanc20a.pdf"))
        self.assertIsNone(colt.published)              # OpenAlex dates it 2019 (arXiv), the venue is 2020
        nips = got["W31"]
        self.assertEqual((nips.venue, nips.venue_short, nips.year), ("NeurIPS 2016", "NeurIPS", 2016))
        self.assertEqual(nips.pdf_url, "https://proceedings.neurips.cc/paper_files/paper/2016/file/"
                                       "b139e104214a08ae3f2ebcce149cdf6e-Paper.pdf")
        self.assertEqual(nips.pdf_urls, ["https://arxiv.org/pdf/1605.07221"])
        for c in got.values():
            self.assertNotIn(c.venue_short, ("PMLR", "arXiv"))
            self.assertTrue(c.pdf_url)

    def test_the_venue_link_decides_the_venue(self) -> None:
        jmlr, colt = ("jmlr",), ("colt", "alt")
        self.assertEqual(venues.influential_candidate(ICML_UNDER_JMLR, jmlr), (None, "another venue's paper"))
        self.assertEqual(venues.influential_candidate(JAIR_UNDER_COLT, colt), (None, "another venue's paper"))
        journal, _ = venues.influential_candidate(NEURIPS_THEN_JMLR, jmlr)
        self.assertEqual((journal.venue, journal.year, journal.url, journal.pdf_url),
                         ("Journal of Machine Learning Research", 2016, "https://jmlr.org/papers/v17/00-016.html",
                          "https://jmlr.org/papers/volume17/00-016/00-016.pdf"))
        conference, _ = venues.influential_candidate(COLT_THEN_JOURNAL, colt)
        self.assertEqual((conference.venue, conference.url, conference.pdf_url),
                         ("COLT 2012", "https://proceedings.mlr.press/v23/zz12.html",
                          "https://proceedings.mlr.press/v23/zz12/zz12.pdf"))

    def test_the_venue_pdf_comes_first_even_when_only_a_pdf_link_gives_it(self) -> None:
        old_colt = work("A COLT 2015 Paper", "W24", source="S4306418075", landing="https://proceedings.mlr.press/v40/zz15.html",
                        pdf="http://proceedings.mlr.press/v40/zz15.pdf", arxiv_id="1506.00024", arxiv_primary=True)
        c, _ = venues.influential_candidate(old_colt, ("colt", "alt"))
        self.assertEqual((c.venue, c.url, c.pdf_url, c.pdf_urls),
                         ("COLT 2015", "https://proceedings.mlr.press/v40/zz15.html",
                          "https://proceedings.mlr.press/v40/zz15.pdf", ["https://arxiv.org/pdf/1506.00024"]))

    def test_openreview_is_never_a_link(self) -> None:
        c, _ = venues.influential_candidate(ICLR_OPENREVIEW, ("neurips", "icml", "iclr"))
        self.assertEqual((c.venue, c.url, c.pdf_url, c.pdf_urls, c.oa_url),
                         ("ICLR 2020", "https://ora.example.ac.uk/x.pdf", "https://ora.example.ac.uk/x.pdf", [], None))

    def test_k_per_stratum_from_an_oversampled_seeded_request(self) -> None:
        got = venues.influential_papers(3, set())
        self.assertEqual(sum(c.venue_short == "JMLR" for c in got), 2)          # 5 usable works, k = 2
        params = {f.split(",")[0]: p for f, p in self.calls}
        self.assertEqual(sorted(p["sample"] for p in params.values()), [6, 6, 9])
        self.assertTrue(all(f.startswith("locations.source.id:") and "has_abstract:true" in f for f, _ in self.calls))
        first = [p["seed"] for _, p in self.calls]
        self.calls.clear()
        venues.influential_papers(3, set())
        self.assertEqual([p["seed"] for _, p in self.calls], first)
        self.calls.clear()
        venues.influential_papers(4, set())
        self.assertNotEqual([p["seed"] for _, p in self.calls], first)

    def test_already_published_papers_are_skipped(self) -> None:
        history = identity_keys(openalex_id="W10") | identity_keys(arxiv_id="1904.09080")
        got = {c.openalex_id for c in venues.influential_papers(3, history)}
        self.assertEqual(got, {"W11", "W12", "W31"})

    def test_a_failing_stratum_is_logged_and_skipped(self) -> None:
        def broken(filter_: str, **params) -> list[dict]:
            if "S4306418075" in filter_:
                raise FetchError("HTTP 500 for api.openalex.org")
            return [JMLR_WORK] if "S118988714" in filter_ else [NEURIPS_OK]

        with mock.patch.object(openalex, "works", broken), self.assertLogs("pipeline", level="WARNING") as logs:
            got = venues.influential_papers(3, set())
        self.assertEqual({c.venue_short for c in got}, {"JMLR", "NeurIPS"})
        self.assertTrue(any("colt-alt" in line for line in logs.output))


if __name__ == "__main__":
    unittest.main()
