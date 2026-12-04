"""Step 0: feedback.json -> taste_profile.md (only when there is new feedback)."""
from __future__ import annotations

import json
import os
import re

from . import config, prompts
from .util import ROOT, iso_utc, log, read_json, sha, write_text_atomic

FEEDBACK = ROOT / config.FEEDBACK_PATH
TASTE = ROOT / config.TASTE_PATH
MAX_CHARS = 200


def _remote_feedback() -> dict | None:
    """Optional: read feedback.json from a separate (private) repository instead of this one."""
    repo = os.environ.get("FEEDBACK_REPO", "").strip()
    if not repo:
        return None
    from .http import FetchError, get

    headers = {"X-GitHub-Api-Version": "2022-11-28"}
    token = os.environ.get("FEEDBACK_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    path = os.environ.get("FEEDBACK_FILE", "").strip() or config.FEEDBACK_PATH
    branch = os.environ.get("FEEDBACK_BRANCH", "").strip()          # empty: the repository's default branch
    try:
        r = get(f"https://api.github.com/repos/{repo}/contents/{path}", params={"ref": branch} if branch else None,
                headers=headers, api=True, accept="application/vnd.github.raw+json")
        return json.loads(r.content.decode("utf-8"))
    except (FetchError, ValueError) as e:
        log.warning("could not read feedback from %s (%s); falling back to the local feedback.json", repo, e)
        return None


_feedback_cache: dict | None = None


def load_feedback() -> dict:
    """The reader's feedback.json (remote when FEEDBACK_REPO is set, else this repository's), read once per run."""
    global _feedback_cache
    if _feedback_cache is None:
        data = _remote_feedback() or read_json(FEEDBACK, {}) or {}
        _feedback_cache = data if isinstance(data, dict) else {}
    return _feedback_cache


def load_removed() -> dict[str, dict]:
    """Articles the reader deleted in the app: {id: {"on": true|false, "ts", "title", "topic", "date"}}."""
    removed = load_feedback().get("removed") or {}
    return {k: v for k, v in removed.items() if isinstance(v, dict)} if isinstance(removed, dict) else {}


def load_events() -> list[dict]:
    data = load_feedback()
    events = data.get("events", []) if isinstance(data, dict) else []
    return [e for e in events if isinstance(e, dict) and e.get("vote") in ("like", "dislike") and e.get("article_id")]


def latest_votes(events: list[dict]) -> list[dict]:
    """One vote per article (the most recent), newest first."""
    latest: dict[str, dict] = {}
    for e in sorted(events, key=lambda e: str(e.get("ts", ""))):
        prev = latest.get(e["article_id"])
        e = dict(e)
        if prev and prev.get("vote") == e.get("vote"):  # same verdict again: keep earlier tags / note
            e["tags"] = list(dict.fromkeys((prev.get("tags") or []) + (e.get("tags") or [])))
            e["note"] = e.get("note") or prev.get("note") or ""
        latest[e["article_id"]] = e
    return sorted(latest.values(), key=lambda e: str(e.get("ts", "")), reverse=True)


def format_records(votes: list[dict], limit: int = 200) -> str:
    lines = []
    for e in votes[:limit]:
        vote = "👍 like" if e["vote"] == "like" else "👎 dislike"
        tags = "、".join(t for t in (e.get("tags") or []) if isinstance(t, str))
        note = (e.get("note") or "").strip().replace("\n", " ")[:160]
        mode = {"exploit": "偏好精选", "explore": "随机探索"}.get(e.get("selection_mode"), "")
        title = e.get("title") or e.get("source_title") or e["article_id"]
        src = e.get("source_title") or ""
        line = f"- {vote}｜[{e.get('topic', '?')}] {title}"
        if src and src != title:
            line += f"（原文：{src}）"
        if mode:
            line += f"｜{mode}"
        if tags:
            line += f"｜标签：{tags}"
        if note:
            line += f"｜留言：{note}"
        lines.append(line)
    return "\n".join(lines)


def profile_len(text: str) -> int:
    body = re.sub(r"[#*>\-\s]|明确偏好的主题与风格|明确排斥的内容|[0-9]\.", "", text)
    return len(body)


def render(pref: str, dislike: str) -> str:
    pref, dislike = pref.strip(), dislike.strip()
    return f"1. **明确偏好的主题与风格**：{pref}\n\n2. **明确排斥的内容**：{dislike}\n"


def current_profile() -> str:
    try:
        text = TASTE.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        text = ""
    return text or config.TASTE_PLACEHOLDER


def update(llm, state: dict) -> str:
    """Refresh taste_profile.md if feedback changed since the last run. Returns the profile text."""
    events = load_events()
    votes = latest_votes(events)
    digest = sha("|".join(f"{e['article_id']}:{e['vote']}:{e.get('ts')}:{e.get('note', '')}" for e in votes), 16)
    taste_state = state.setdefault("taste", {})
    if not votes:
        log.info("taste: no feedback yet")
        if not TASTE.exists():
            write_text_atomic(TASTE, config.TASTE_PLACEHOLDER + "\n")
        return current_profile()
    if taste_state.get("feedback_hash") == digest and TASTE.exists():
        log.info("taste: no new feedback (%d votes), profile unchanged", len(votes))
        return current_profile()

    log.info("taste: %d votes (%d events) -> refreshing profile", len(votes), len(events))
    records = format_records(votes)
    messages = [{"role": "user", "content": prompts.TASTE_PROMPT.format(records=records)}]
    text = ""
    for attempt in range(2):
        out = llm.json("taste", system=prompts.TASTE_SYSTEM, messages=messages, schema=prompts.TASTE_SCHEMA,
                       effort=config.EFFORT["taste"], max_tokens=config.MAX_TOKENS["taste"])
        text = render(out["preferences"], out["dislikes"])
        n = profile_len(text)
        if n <= MAX_CHARS:
            break
        log.info("taste: profile too long (%d chars), asking for a shorter one", n)
        messages = messages + [{"role": "assistant", "content": json.dumps(out, ensure_ascii=False)},
                               {"role": "user", "content": f"两段合计 {n} 字，超过 200 字上限。请压缩到 180 字以内，保留最有区分度的信号，重新输出 JSON。"}]
    if profile_len(text) > MAX_CHARS:  # last resort: trim each part at a sentence boundary
        pref, dis = out["preferences"], out["dislikes"]
        while profile_len(render(pref, dis)) > MAX_CHARS and (len(pref) > 20 or len(dis) > 20):
            if len(pref) >= len(dis):
                pref = re.sub(r"[^。；;，,]*[。；;，,]?$", "", pref).rstrip("，,；;") or pref[: len(pref) - 10]
            else:
                dis = re.sub(r"[^。；;，,]*[。；;，,]?$", "", dis).rstrip("，,；;") or dis[: len(dis) - 10]
        text = render(pref, dis)
    if not getattr(llm, "mock", False):
        write_text_atomic(TASTE, text)
    taste_state.update({"feedback_hash": digest, "votes": len(votes), "updated_at": iso_utc()})
    return text.strip()
