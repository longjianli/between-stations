"""Public peer review on OpenReview, for AI papers: the reviews, the authors' responses, the meta-review and the
decision in the paper's forum. The writer turns them into a short "what the reviewers said" subsection, and the
forum link is shown with the article.

OpenReview asks automated clients to pass a challenge on most of its API (/notes, /notes/edits), on its pages and
on its PDFs, from this pipeline's GitHub runners too (checked on 2026-12-04). Its search endpoint (/notes/search, in
API 2 and in the API 1 of the venues before 2024) answers normally, so everything here comes through search, at a
polite pace (its published limits: 20 searches a minute in API 2, 5 in API 1): the forum by the paper's title (and
abstract, when the titles differ), its replies by the title's words within the venue and by the anonymous reviewer
ids that the authors' responses name. No challenge is answered or worked around. Search does not promise every reply: what was not found is said in the
material, and a paper with no public review gets no subsection.

The forum also says where the paper ended up ("ICML 2025 oral", "NeurIPS 2026 poster"), reviews public or not (ICML
before 2025 published none): a paper that came in as an arXiv preprint is then shown with the venue that accepted it. Of the
forums with the same paper, the accepted one at a main venue wins over a submission still under review, and both over
a workshop's.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from ..http import FetchError, get_json
from ..models import Candidate
from ..util import log, truncate

API = {2: "https://api2.openreview.net", 1: "https://api.openreview.net"}
FORUM_URL = "https://openreview.net/forum?id={}"
FORUM_ID = re.compile(r"openreview\.net/(?:forum|pdf|attachment)/?\?(?:[^\s#]*?&)?id=([A-Za-z0-9_-]{6,24})", re.I)

PAGE = 100                      # notes per search page
SECONDS = 150                   # the whole lookup, per paper (API 1 allows 5 searches a minute)
MATERIAL_MAX_CHARS = 45000      # what the writer gets
NOTE_MAX_CHARS = 6000           # per review, response or comment

# Words too common to tell two papers' titles or abstracts apart.
STOP = set("""a an and are as at be between beyond by can do does for from how in into is it its of on or our over
the their this to toward towards under using via vs what when where which while who why with without we you
learning learn learned model models modeling neural network networks deep large language data training train trained
method methods approach approaches based analysis study efficient improving improved understanding new novel
towards framework general generalization simple better more less via through all one two""".split())

# Content fields that are not part of the discussion.
SKIP_FIELDS = {
    "title", "pdf", "supplementary_material", "_bibtex", "paperhash", "authorids", "authors", "code_of_conduct",
    "first_time_reviewer", "flag_for_ethics_review", "details_of_ethics_concerns", "needs_ethics_review",
    "ethics_review_area", "time_spent_reviewing", "venue", "venueid", "keywords", "TLDR", "abstract", "primary_area",
    "code", "community_implementations", "data", "software", "reviewer_certification", "responsible_reviewing",
    "code_of_ethics", "submission_guidelines", "reciprocal_reviewing", "LLM_usage", "llm_usage", "html",
    "author_guide", "anonymous_url", "no_acknowledgement_section", "student_author", "large_language_models",
}
SCORE_FIELDS = ("decision", "recommendation", "rating", "final_rating", "confidence", "soundness", "presentation",
                "contribution", "correctness", "technical_novelty_and_significance",
                "empirical_novelty_and_significance")

PLAIN_FIELDS = {"comment", "review", "metareview", "rebuttal"}     # shown without their field name
KIND_ZH = {"review": "审稿意见", "meta": "领域主席的元评审（meta-review）", "decision": "录用决定",
           "rebuttal": "作者答辩", "comment": "讨论"}


NOT_IDS = {"each", "your", "both", "some", "more", "meta", "area", "full", "main", "this", "that", "them", "with",
           "from", "kind", "last", "part", "rest", "open", "note", "time", "here", "done", "most", "many", "they"}


def named_reviewers(text: str) -> set[str]:
    """Reviewer ids in a title: "Response to Reviewer iqtP (Part 2/3)", "Reply to Reviewer_EtZy", "Response to HePL"."""
    ids = set(re.findall(r"\bReviewers?[ _:#]+([A-Za-z0-9]{4})\b", text or ""))
    ids |= {t for t in re.findall(r"\b(?:Response|Reply|Rebuttal|Answer)s? to ([A-Za-z0-9]{4})\b", text or "")
            if t.lower() not in NOT_IDS}
    return ids


def forum_id(url: str | None) -> str | None:
    m = FORUM_ID.search(url or "")
    return m.group(1) if m else None


def _val(v) -> str:
    if isinstance(v, dict) and "value" in v:
        v = v["value"]
    if isinstance(v, list):
        return ", ".join(str(x) for x in v)
    return "" if v is None else str(v).strip()


def _words(text: str | None) -> list[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def _norm_title(text: str | None) -> str:
    return " ".join(_words(text))


def _bag(text: str | None) -> set[str]:
    return {w for w in _words(text) if len(w) > 2 and w not in STOP}


def _jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / max(1, len(a | b))


@dataclass
class Note:
    id: str
    forum: str
    replyto: str | None
    kind: str                   # "submission" | "review" | "meta" | "decision" | "rebuttal" | "comment"
    who: str                    # "Reviewer iqtP", "Authors", "Area Chair", "Program Chairs", "a reader"
    reviewer: str | None        # the anonymous id when a reviewer wrote it
    title: str
    fields: dict[str, str]
    cdate: int = 0

    def text(self, limit: int = NOTE_MAX_CHARS) -> str:
        lines = []
        scores = [f"{k.replace('_', ' ')}: {self.fields[k]}" for k in SCORE_FIELDS if self.fields.get(k)]
        if scores:
            lines.append("；".join(scores))
        for k, v in self.fields.items():
            if k not in SCORE_FIELDS:
                lines.append(v if k in PLAIN_FIELDS else f"{k.replace('_', ' ')}: {v}")
        return truncate("\n".join(lines), limit)


def _kind(invitation: str) -> str:
    tail = invitation.rsplit("/-/", 1)[-1]
    if tail.endswith("Submission"):
        return "submission"
    if tail == "Decision":
        return "decision"
    if "Meta_Review" in tail or tail == "Metareview":
        return "meta"
    if "Rebuttal" in tail:
        return "rebuttal"
    if tail.endswith("Review") and "Ethics" not in tail:
        return "review"
    return "comment"


def _who(sig: str) -> tuple[str, str | None]:
    tail = sig.rsplit("/", 1)[-1]
    m = re.match(r"(?:Reviewer_|AnonReviewer)(\w+)$", tail)
    if m:
        return f"Reviewer {m.group(1)}", m.group(1)
    if tail == "Authors":
        return "Authors", None
    if tail.startswith(("Area_Chair", "Senior_Area_Chair", "AnonAreaChair")):
        return "Area Chair", None
    if tail in ("Program_Chairs", "Program_Committee") or tail.endswith("Conference"):
        return "Program Chairs", None
    return "a reader", None


def parse_note(raw: dict) -> Note:
    inv = (raw.get("invitations") or [raw.get("invitation") or ""])[0] or ""
    who, reviewer = _who((raw.get("signatures") or [""])[0] or "")
    content = raw.get("content") or {}
    fields = {k: _val(v) for k, v in content.items() if k not in SKIP_FIELDS}
    return Note(id=str(raw.get("id") or ""), forum=str(raw.get("forum") or ""), replyto=raw.get("replyto"),
                kind=_kind(inv), who=who, reviewer=reviewer, title=_val(content.get("title")),
                fields={k: v for k, v in fields.items() if v}, cdate=int(raw.get("cdate") or raw.get("tcdate") or 0))


NOT_ACCEPTED = re.compile(r"submi|reject|withdr|review|desk|pending", re.I)   # "ICLR 2027 Conference Submission"


def tier_of(*texts: str) -> str | None:
    """Oral / spotlight / poster, as the venue or the decision says it (ICLR 2023: "notable top 5%" / "top 25%")."""
    t = " ".join(texts).lower()
    if "oral" in t or re.search(r"top[\s-]*5\s*%", t):
        return "oral"
    if "spotlight" in t or re.search(r"top[\s-]*25\s*%", t):
        return "spotlight"
    return "poster" if "poster" in t else None


def venue_name(venue: str, group: str) -> str:
    """"ICML 2025 oral" -> "ICML 2025"; "Accepted by TMLR" -> "TMLR"; from the group when the label says nothing."""
    label = re.sub(r"(?i)\b(?:notable\s+)?top[\s-]*\d+\s*%", " ", venue)
    label = re.sub(r"(?i)\baccept(?:ed)?(?:\s+(?:by|to|at))?\b|\b(?:oral|spotlightposter|spotlight|poster|presentation)\b"
                   r"|\b(?:main\s+)?conference(?:\s+(?:paper|track))?\b|\bmain\s+track\b|\bpaper\b|\([^)]*\)", " ", label)
    label = " ".join(label.split()).strip(" -·,;:")
    if not label:
        m = re.match(r"([A-Za-z]+)\.cc/(\d{4})/", group + "/")
        label = f"{m.group(1)} {m.group(2)}" if m else group.split("/")[0]
    return label


def acceptance(venue: str, venueid: str, group: str, decision: str = "", labelled: bool = True) -> dict | None:
    """The venue that accepted the paper, as its own record says: {"venue": "ICML 2025", "tier": "oral"}. None for a
    submission still under review, a rejected or withdrawn one, and a workshop (not a publication at the venue).
    The evidence, strongest first: the decision ("Accept (Oral)"); API 2's venueid, which is the venue's group itself
    once the paper is accepted; the venue label the record carries (API 1), unless it says submitted, rejected or
    withdrawn. A label made up from the group (labelled=False: the record has none) is no evidence."""
    if not group or "workshop" in f"{group} {venue}".lower():
        return None
    said = venue if labelled and not NOT_ACCEPTED.search(venue) else ""
    if decision:
        accepted = decision.strip().lower().startswith("accept")
    elif venueid:
        accepted = venueid == group
    else:
        accepted = bool(said)
    if not accepted:
        return None
    return {"venue": venue_name(said, group), "tier": tier_of(said, decision)}


@dataclass
class Forum:
    id: str
    api: int
    group: str                  # the venue, e.g. "ICLR.cc/2027/Conference"
    venue: str                  # as OpenReview shows it: "ICLR 2025 Oral", "ICLR 2027 Conference Submission"
    title: str
    cdate: int = 0
    notes: list[Note] = field(default_factory=list)
    venueid: str = ""           # API 2: the group itself once accepted, ".../Submission" while under review
    labelled: bool = True       # the venue label is the record's own (not made up from the group)

    @property
    def accepted(self) -> dict | None:
        return acceptance(self.venue, self.venueid, self.group, self.decision, self.labelled)

    @property
    def url(self) -> str:
        return FORUM_URL.format(self.id)

    def of(self, kind: str) -> list[Note]:
        return [n for n in self.notes if n.kind == kind]

    @property
    def decision(self) -> str:
        return next((n.fields.get("decision", "") for n in self.of("decision") if n.fields.get("decision")), "")

    @property
    def public_review(self) -> bool:
        """Anything a reviewer, a chair or the authors said in public about the paper."""
        return bool(self.of("review") or self.of("meta") or self.of("decision") or self.of("rebuttal")
                    or any(n.who in ("Authors", "Area Chair", "Program Chairs") or n.reviewer for n in self.of("comment")))

    def summary(self) -> dict:
        """What the article keeps: the link, what was found and, once accepted, where."""
        return {"url": self.url, "venue": self.venue, "reviews": len(self.of("review")),
                "responses": sum(1 for n in self.notes if n.who == "Authors"),
                **({"decision": self.decision} if self.decision else {}),
                **({"accepted": self.accepted} if self.accepted else {})}

    def reviewer_ids(self) -> list[str]:
        """Anonymous reviewer ids: those who signed a note, and those the authors' responses are addressed to (in
        any letter case: authors mistype them, and search ignores case)."""
        named = {n.reviewer.lower(): n.reviewer for n in self.notes if n.reviewer}   # the signature's spelling wins
        for n in self.notes:
            for r in named_reviewers(n.title):
                named.setdefault(r.lower(), r)
        return sorted(named.values(), key=str.lower)

    def reviewers_without_review(self) -> list[str]:
        have = {n.reviewer.lower() for n in self.of("review") if n.reviewer}
        return [r for r in self.reviewer_ids() if r.lower() not in have]

    def material(self) -> str:
        """The public record, laid out for the writer: decision and meta-review, then each review followed by
        the replies to it, then the rest; capped at MATERIAL_MAX_CHARS."""
        reviews, metas, decisions = self.of("review"), self.of("meta"), self.of("decision")
        authors = [n for n in self.notes if n.who == "Authors"]
        missing = self.reviewers_without_review()
        head = [
            f"论坛：{self.url}（只供核对，文章里不要写链接，网站会在文章旁边给出）",
            f"会议与状态（OpenReview 上的写法）：{self.venue}" + (f"；录用决定：{self.decision}" if self.decision else ""),
            f"取到的公开记录：审稿意见 {len(reviews)} 份" + (f"（{', '.join(n.who for n in reviews)}）" if reviews else "")
            + f"；作者的回复和答辩 {len(authors)} 条；元评审 {len(metas)} 份；录用决定 {len(decisions)} 份；"
              f"其他讨论 {len(self.notes) - len(reviews) - len(metas) - len(decisions) - len(authors)} 条。",
            "说明：这些记录来自 OpenReview 的搜索接口，它不保证返回论坛里的每一条回复；没有取到的就当作不知道，不要猜。",
        ]
        if missing:
            head.append(f"作者的回复里提到了 {', '.join('Reviewer ' + r for r in missing)}，但没有取到他们的审稿意见原文："
                        "他们的意见只能从作者回复里的引文（以 > 开头的段落）看到。")
        if not reviews and not metas and not decisions:
            head.append("审稿意见本身（目前）没有公开或没有取到；能看到的只是作者一方的回复。")
        by_parent: dict[str, list[Note]] = {}
        for n in self.notes:
            by_parent.setdefault(n.replyto or "", []).append(n)
        for kids in by_parent.values():
            kids.sort(key=lambda n: n.cdate)
        order: list[Note] = []
        seen: set[str] = set()

        def walk(n: Note) -> None:
            if n.id in seen:
                return
            seen.add(n.id)
            order.append(n)
            for k in by_parent.get(n.id, []):
                walk(k)

        for n in decisions + metas + reviews:
            walk(n)
        for n in sorted(self.notes, key=lambda n: (n.replyto != self.id, n.title, n.cdate)):
            walk(n)                                         # the rest: general comments, replies to unseen reviews
        by_id = {n.id: n for n in self.notes}
        parts, used, left = [], 0, 0
        for n in order:
            label = "作者回复" if n.kind == "comment" and n.who == "Authors" else KIND_ZH.get(n.kind, "讨论")
            parent = by_id.get(n.replyto or "")
            where = ""
            if parent is not None and parent.kind == "review":
                where = f"（回应 {parent.who} 的审稿意见）"
            elif parent is not None:
                where = f"（回复 {parent.who} 的上一条）"
            elif n.replyto and n.replyto != self.id:
                where = "（它回应的那条记录没有取到）"
            block = f"=== {label} · {n.who}" + (f" · {n.title}" if n.title else "") + f"{where} ===\n" + n.text()
            if used + len(block) > MATERIAL_MAX_CHARS:
                left += 1
                continue
            parts.append(block)
            used += len(block) + 2
        if left:
            parts.append(f"（还有 {left} 条记录因篇幅没有列出。）")
        return "\n".join(head) + "\n\n" + "\n\n".join(parts)


# --------------------------------------------------------------------------- search

def _search(api: int, term: str, *, source: str, group: str | None = None, offset: int = 0,
            limit: int = PAGE) -> list[dict]:
    params = {"term": term, "source": source, "limit": limit, "offset": offset}
    if group:
        params["group"] = group
    d = get_json(f"{API[api]}/notes/search", params=params)
    return [n for n in (d.get("notes") or []) if isinstance(n, dict)]


def _venue_group(raw: dict) -> str:
    if raw.get("domain"):
        return str(raw["domain"])
    inv = (raw.get("invitations") or [raw.get("invitation") or ""])[0] or ""
    return inv.split("/-/", 1)[0]


def _venue_label(raw: dict, group: str) -> str:
    venue = _val((raw.get("content") or {}).get("venue"))
    if venue:
        return venue
    m = re.match(r"([A-Za-z]+)\.cc/(\d{4})/", group + "/")
    return f"{m.group(1)} {m.group(2)}" if m else group


def _is_venue_submission(raw: dict) -> bool:
    inv = (raw.get("invitations") or [raw.get("invitation") or ""])[0] or ""
    group = _venue_group(raw)
    return (_kind(inv) == "submission" and raw.get("id") == raw.get("forum") and bool(group)
            and not group.startswith(("DBLP.org", "OpenReview.net", "~")))


def same_paper(c: Candidate, title: str, abstract: str) -> bool:
    """The forum is about this paper: the same title, or (a title revised for the venue) the same words before the
    colon or most of the title's words, and an abstract that says largely the same."""
    t1, t2 = _norm_title(c.title), _norm_title(title)
    if not t1 or not t2:
        return False
    if t1 == t2:
        return True
    ab = _jaccard(_bag(c.abstract), _bag(abstract)) if c.abstract and abstract else 0.0
    h1, h2 = _norm_title(c.title.split(":")[0]), _norm_title(title.split(":")[0])
    if ":" in c.title and ":" in title and h1 == h2 and len(h1.split()) >= 2 and ab >= 0.35:
        return True
    return _jaccard(_bag(c.title), _bag(title)) >= 0.6 and ab >= 0.5


def _venue_hint(c: Candidate) -> str | None:
    """The OpenReview group of the venue the paper was taken from ("ICLR 2025" -> "ICLR.cc/2025/")."""
    m = re.search(r"\b(NeurIPS|ICML|ICLR)\s+(\d{4})\b", f"{c.venue} {c.venue_short}")
    return f"{m.group(1)}.cc/{m.group(2)}/" if m else None


def find_forum(c: Candidate) -> Forum | None:
    term = " ".join(_words(c.title)[:30])
    hint = _venue_hint(c)
    for api in (2, 1):
        found = []
        try:
            hits = _search(api, term, source="forum", limit=25)
        except FetchError as e:
            log.warning("openreview: forum search failed (API %d): %s", api, e)
            continue
        for raw in hits:
            if not _is_venue_submission(raw):
                continue
            content = raw.get("content") or {}
            title, abstract = _val(content.get("title")), _val(content.get("abstract"))
            if raw.get("id") == c.openreview_id or same_paper(c, title, abstract):
                group = _venue_group(raw)
                found.append(Forum(id=str(raw["id"]), api=api, group=group, venue=_venue_label(raw, group),
                                   title=title, cdate=int(raw.get("cdate") or raw.get("tcdate") or 0),
                                   venueid=_val(content.get("venueid")), labelled=bool(_val(content.get("venue")))))
        if found:
            # The one the paper was taken from; then accepted at a main venue, then any main-track forum (a
            # submission still under review), workshops last; then the venue it came from, then the newest.
            found.sort(key=lambda f: (f.id == c.openreview_id, f.accepted is not None,
                                      "workshop" not in f"{f.group} {f.venue}".lower(),
                                      bool(hint) and f.group.startswith(hint), f.cdate), reverse=True)
            return found[0]
    return None


def gather(f: Forum, deadline: float) -> None:
    """The forum's replies, by search within its venue: the title's words first (the forum's own reviews and
    replies rank at the top, so a page without any ends the query), then each anonymous reviewer id (the authors
    title their responses "Response to Reviewer iqtP"). API 1 allows only 5 searches a minute: fewer there."""
    raw: dict[str, dict] = {}
    pages, id_queries = (3, 6) if f.api == 2 else (2, 3)

    def run(term: str, pages: int) -> None:
        for page in range(pages):
            if time.monotonic() > deadline:
                return
            notes = _search(f.api, term, source="reply", group=f.group, offset=page * PAGE)
            hits = [n for n in notes if n.get("forum") == f.id and n.get("id")]
            for n in hits:
                raw.setdefault(str(n["id"]), n)
            if not hits or len(notes) < PAGE:
                return

    try:
        run(" ".join(_words(f.title)[:30]), pages)
        asked: set[str] = set()
        for _ in range(2):              # responses found by one id can name another reviewer
            f.notes = [parse_note(n) for n in raw.values()]
            todo = [r for r in f.reviewer_ids() if r not in asked][:max(0, id_queries - len(asked))]
            if not todo:
                break
            for r in todo:
                asked.add(r)
                run(r, 1)
    except FetchError as e:             # rate-limited or down: keep what was found
        log.warning("openreview: search stopped (%s); using the %d replies found so far", e, len(raw))
    f.notes = sorted((parse_note(n) for n in raw.values()), key=lambda n: n.cdate)


def lookup(c: Candidate) -> Forum | None:
    """The paper's forum with its public replies, or None when it has no forum, or one with neither a public review
    nor an acceptance (a submission nobody has reviewed in public yet)."""
    started = time.monotonic()
    f = find_forum(c)
    if f is None:
        log.info("openreview: no forum for %r", truncate(c.title, 90))
        return None
    gather(f, started + SECONDS)
    kinds = {k: len(f.of(k)) for k in ("review", "meta", "decision", "rebuttal", "comment")}
    log.info("openreview: %s (%s) · %s · %.0fs", f.url, f.venue,
             ", ".join(f"{v} {k}" for k, v in kinds.items() if v) or "no replies", time.monotonic() - started)
    return f if f.public_review or f.accepted else None
