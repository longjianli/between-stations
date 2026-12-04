"""Step 1: the AI editor picks one candidate per slot; each slot draws its own 60/40 mode."""
from __future__ import annotations

import json
import random
from dataclasses import dataclass

from . import config, prompts
from .models import Candidate
from .util import log


@dataclass
class Pick:
    index: int
    candidate: Candidate
    mode: str                  # "exploit" | "explore"
    reason: str
    reason_en: str
    subtopic: str | None = None


def draw_mode(rng: random.Random) -> str:
    """epsilon-greedy: exploit with probability 0.6, explore with probability 0.4."""
    return "exploit" if rng.random() < config.EXPLOIT_PROB else "explore"


CLS_LABEL = {"academic": "顶级学者/实验室学术研究（论文或学者博客）", "industry": "工业界工程/研究博客",
             "venue": "顶会/顶刊论文（NeurIPS / ICML / ICLR / COLT / ALT / JMLR）"}
NEEDS = {"academic": lambda c: c.cls == "academic", "industry": lambda c: c.cls == "industry",
         "venue": lambda c: c.bucket == "venue_paper"}


def _llm_constraints(pool: list[Candidate], available: list[int], picked: list[Pick]) -> tuple[list[int], str, list[str]]:
    """Hard balance in code (filter the list), soft sub-topic diversity in the prompt. Every day's llm picks
    include an academic piece, an industry blog and VENUE_MIN_PER_DAY top-venue papers (a venue paper is also
    academic): once the remaining slots are only just enough for what is missing, the list is narrowed."""
    remaining = config.DAILY_QUOTA["llm"] - len(picked)
    need = [k for k, n in config.LLM_BALANCE.items() if n > 0 and not any(NEEDS[k](p.candidate) for p in picked)]
    venues = sum(1 for p in picked if NEEDS["venue"](p.candidate))
    if venues < config.VENUE_MIN_PER_DAY:
        need = [k for k in need if k != "academic"] + ["venue"] * (config.VENUE_MIN_PER_DAY - venues)
    notes = []
    if need and len(need) >= remaining:
        kinds = list(dict.fromkeys(need))
        restricted = [i for i in available if any(NEEDS[k](pool[i]) for k in kinds)]
        if restricted:
            available = restricted
            notes.append("本次约束：为满足来源平衡，本篇必须从「" + "」或「".join(CLS_LABEL[k] for k in kinds)
                         + "」中选择（列表已只保留这一类候选）。")
    subs = [p.subtopic for p in picked if p.subtopic and p.subtopic != "other"]
    avoid = sorted(s for s in set(subs) if subs.count(s) >= config.LLM_MAX_PER_SUBTOPIC)
    if avoid:
        labels = "」「".join(config.LLM_SUBTOPIC_LABELS.get(s, s) for s in avoid)
        which = "这个细分话题" if len(avoid) == 1 else "这些细分话题"
        notes.append(f"本次约束：「{labels}」已经选了 {config.LLM_MAX_PER_SUBTOPIC} 篇，本篇请避开{which}。")
    return available, "\n".join(notes), avoid


def pick_one(llm, topic: str, pool: list[Candidate], *, exclude: set[int], mode: str, taste_md: str,
             picked: list[Pick], classic_only: bool = False) -> Pick | None:
    available = [i for i in range(len(pool)) if i not in exclude]
    if not available:
        return None
    if classic_only:
        classics = [i for i in available if pool[i].is_classic]
        classic_only = bool(classics)
        if classics:
            available = classics
        else:
            log.info("editor: no classic left in the %s pool; this slot is open to all candidates", topic)
    constraint, avoid, picked_desc = "", [], None
    if topic == "llm":
        available, constraint, avoid = _llm_constraints(pool, available, picked)
        picked_desc = "；".join(f"《{p.candidate.title[:60]}》（{CLS_LABEL[p.candidate.cls]}，"
                               f"{config.LLM_SUBTOPIC_LABELS.get(p.subtopic or 'other')}）" for p in picked) or None
    cards = "\n\n".join(pool[i].editor_card(i) for i in available)
    prompt = prompts.editor_prompt(topic, cards, len(available), mode, taste_md, picked_desc, constraint,
                                   classic_slot=classic_only)
    schema = prompts.editor_schema(available, with_subtopic=(topic == "llm"))
    messages = [{"role": "user", "content": prompt}]
    out = llm.json("editor", system=prompts.EDITOR_SYSTEM, messages=messages, schema=schema,
                   effort=config.EFFORT["editor"], max_tokens=config.MAX_TOKENS["editor"])
    if out.get("subtopic") in avoid and len(available) > 1:
        crowded = out["subtopic"]
        log.info("editor: llm pick repeats the crowded sub-topic %s; asking once more", crowded)
        messages += [{"role": "assistant", "content": json.dumps(out, ensure_ascii=False)},
                     {"role": "user", "content": f"「{config.LLM_SUBTOPIC_LABELS.get(crowded, crowded)}」今天已经选了 "
                                                 f"{config.LLM_MAX_PER_SUBTOPIC} 篇。"
                                                 "请换一篇不同细分话题、同样够格的候选，重新输出 JSON。"}]
        out = llm.json("editor", system=prompts.EDITOR_SYSTEM, messages=messages, schema=schema,
                       effort=config.EFFORT["editor"], max_tokens=config.MAX_TOKENS["editor"])
    idx = int(out["selected_index"])
    if idx not in available:
        log.warning("editor returned index %s outside the allowed list; ignoring", idx)
        return None
    c = pool[idx]
    log.info("editor[%s/%s%s]: #%d %s (%s) — %s", topic, mode, "/classic" if classic_only else "", idx, c.title[:80],
             c.year or "?", out.get("reason", "")[:80])
    return Pick(index=idx, candidate=c, mode=mode, reason=out.get("reason", "").strip(),
                reason_en=out.get("reason_en", "").strip(), subtopic=out.get("subtopic"))
