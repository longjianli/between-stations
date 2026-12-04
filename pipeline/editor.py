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


CLS_LABEL = {"academic": "顶级学者/实验室学术研究（论文或学者博客）", "industry": "工业界工程/研究博客"}


def _llm_constraints(pool: list[Candidate], available: list[int], picked: list[Pick]) -> tuple[list[int], str, str | None]:
    """Hard balance in code (filter the list), soft sub-topic diversity in the prompt."""
    remaining = config.DAILY_QUOTA["llm"] - len(picked)
    have = {p.candidate.cls for p in picked}
    need = [k for k, n in config.LLM_BALANCE.items() if n > 0 and k not in have]
    notes = []
    if need and len(need) >= remaining:
        restricted = [i for i in available if pool[i].cls in need]
        if restricted:
            available = restricted
            notes.append("本次约束：为满足来源平衡，本篇必须从「" + "」或「".join(CLS_LABEL[k] for k in need)
                         + "」中选择（列表已只保留这一类候选）。")
    avoid = None
    subs = [p.subtopic for p in picked if p.subtopic and p.subtopic != "other"]
    if len(subs) >= 2 and len(set(subs)) == 1:
        avoid = subs[0]
        notes.append(f"本次约束：已选的两篇都属于「{config.LLM_SUBTOPIC_LABELS[avoid]}」，本篇请避开这个细分话题。")
    return available, "\n".join(notes), avoid


def pick_one(llm, topic: str, pool: list[Candidate], *, exclude: set[int], mode: str, taste_md: str,
             picked: list[Pick]) -> Pick | None:
    available = [i for i in range(len(pool)) if i not in exclude]
    if not available:
        return None
    constraint, avoid, picked_desc = "", None, None
    if topic == "llm":
        available, constraint, avoid = _llm_constraints(pool, available, picked)
        picked_desc = "；".join(f"《{p.candidate.title[:60]}》（{CLS_LABEL[p.candidate.cls]}，"
                               f"{config.LLM_SUBTOPIC_LABELS.get(p.subtopic or 'other')}）" for p in picked) or None
    cards = "\n\n".join(pool[i].editor_card(i) for i in available)
    prompt = prompts.editor_prompt(topic, cards, len(available), mode, taste_md, picked_desc, constraint)
    schema = prompts.editor_schema(available, with_subtopic=(topic == "llm"))
    messages = [{"role": "user", "content": prompt}]
    out = llm.json("editor", system=prompts.EDITOR_SYSTEM, messages=messages, schema=schema,
                   effort=config.EFFORT["editor"], max_tokens=config.MAX_TOKENS["editor"])
    if avoid and out.get("subtopic") == avoid and len(available) > 1:
        log.info("editor: third llm pick repeats sub-topic %s; asking once more", avoid)
        messages += [{"role": "assistant", "content": json.dumps(out, ensure_ascii=False)},
                     {"role": "user", "content": f"这一篇与前两篇同属「{config.LLM_SUBTOPIC_LABELS[avoid]}」。"
                                                 "请换一篇不同细分话题、同样够格的候选，重新输出 JSON。"}]
        out = llm.json("editor", system=prompts.EDITOR_SYSTEM, messages=messages, schema=schema,
                       effort=config.EFFORT["editor"], max_tokens=config.MAX_TOKENS["editor"])
    idx = int(out["selected_index"])
    if idx not in available:
        log.warning("editor returned index %s outside the allowed list; ignoring", idx)
        return None
    c = pool[idx]
    log.info("editor[%s/%s]: #%d %s — %s", topic, mode, idx, c.title[:80], out.get("reason", "")[:80])
    return Pick(index=idx, candidate=c, mode=mode, reason=out.get("reason", "").strip(),
                reason_en=out.get("reason_en", "").strip(), subtopic=out.get("subtopic"))
