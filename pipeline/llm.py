"""LLM backends: JSON-schema structured output, refusal handling, web verification.

Two real backends with the same interface (json(), research(), usage, model):
  ClaudeCodeCLI  the Claude Code CLI (`claude -p`) signed in with a Claude subscription:
                 set CLAUDE_CODE_OAUTH_TOKEN (from `claude setup-token`). Used when that token is set.
  Claude         the Claude API with ANTHROPIC_API_KEY (pay as you go).
BS_LLM=claude-code | api | mock forces a backend; `--mock` swaps in deterministic fakes for offline tests.
"""
from __future__ import annotations

import json
import os
import random
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from . import config
from .util import log


class LLMError(Exception):
    """One call failed: the caller may move on to another candidate."""


class LLMRefusal(LLMError):
    pass


class LLMStop(Exception):
    """Ends the whole run, not just one candidate: trying other candidates cannot help.

    Deliberately not an LLMError, so the per-candidate `except LLMError` handlers let it through to main().
    `reason` is a short machine-readable code; the workflow passes it on to the reader's page.
    """
    reason = "stopped"


class LLMQuotaError(LLMStop):
    reason = "usage-limit"


class LLMAuthError(LLMStop):
    reason = "auth"


class OutOfTime(LLMStop):
    reason = "out-of-time"


class Budget:
    """Wall-clock budget for a run: no LLM call may run past it (None = unlimited)."""

    def __init__(self, minutes: float | None = None) -> None:
        self.minutes = minutes
        self.deadline = time.monotonic() + minutes * 60 if minutes else None

    def left(self) -> float:
        return float("inf") if self.deadline is None else self.deadline - time.monotonic()

    def timeout(self, purpose: str, cap: float) -> float:
        """Seconds the next call may take: its own cap, or what is left of the run if that is less."""
        left = self.left()
        if left < 60:
            raise OutOfTime(f"{purpose}: the run's {self.minutes:g}-minute time budget is used up")
        return min(cap, left)

    def sleep(self, seconds: float) -> None:
        """A retry pause that never eats the last minute of the budget."""
        time.sleep(max(0.0, min(seconds, self.left() - 60)))


# How the CLI words a used-up plan and a failed sign-in (Claude Code docs, "Errors"): e.g. "You've hit your
# session limit · resets 3:45pm", "Not logged in · Please run /login". Only error texts are matched.
_AUTH_RE = re.compile(r"please run /login|invalid api key|not logged in|login expired|oauth token|"
                      r"authentication_error|invalid bearer token", re.I)
_QUOTA_RE = re.compile(r"hit your [\w ]{0,24}limit|usage limit|out of (?:extra )?usage|"
                       r"credit balance (?:is )?too low|\bresets (?:at |in |on )?\d", re.I)


def fatal_error(purpose: str, detail: str, status: Any = None) -> LLMStop | None:
    """The run-ending error this failure is, if any (a used-up plan, or credentials that don't work)."""
    if status == 401 or _AUTH_RE.search(detail or ""):
        return LLMAuthError(f"{purpose}: Claude sign-in failed ({detail[:160]}); renew the CLAUDE_CODE_OAUTH_TOKEN "
                            "secret with `claude setup-token`")
    if _QUOTA_RE.search(detail or ""):
        return LLMQuotaError(f"{purpose}: Claude usage limit reached ({detail[:160]})")
    return None


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    web_searches: int = 0
    cost_usd: float = 0.0              # Claude Code CLI only: its API-equivalent estimate, not a bill
    by_purpose: dict[str, list[int]] = field(default_factory=dict)

    def add(self, purpose: str, usage: Any) -> None:
        if usage is None:
            return
        i = int(getattr(usage, "input_tokens", 0) or 0) + int(getattr(usage, "cache_read_input_tokens", 0) or 0) + \
            int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
        o = int(getattr(usage, "output_tokens", 0) or 0)
        stu = getattr(usage, "server_tool_use", None)
        ws = int(getattr(stu, "web_search_requests", 0) or 0) if stu else 0
        self.calls += 1
        self.input_tokens += i
        self.output_tokens += o
        self.web_searches += ws
        row = self.by_purpose.setdefault(purpose, [0, 0, 0])
        row[0] += 1
        row[1] += i
        row[2] += o

    def summary(self) -> str:
        parts = [f"{p}: {n} calls, {i:,} in / {o:,} out" for p, (n, i, o) in self.by_purpose.items()]
        cost = f", ≈${self.cost_usd:.2f} at API prices (covered by the subscription)" if self.cost_usd else ""
        return f"LLM usage: {self.calls} calls, {self.input_tokens:,} input + {self.output_tokens:,} output tokens, " \
               f"{self.web_searches} web searches{cost} ({'; '.join(parts)})"


def _supported(caps: Any, name: str) -> bool:
    """caps.<name>.supported from the Models API capability tree (typed object or plain dict)."""
    c = caps.get(name) if isinstance(caps, dict) else getattr(caps, name, None)
    if c is None:
        return True
    return bool(c.get("supported", True) if isinstance(c, dict) else getattr(c, "supported", True))


class Claude:
    def __init__(self) -> None:
        import anthropic

        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise LLMError("no credentials: set CLAUDE_CODE_OAUTH_TOKEN (Claude subscription, from `claude setup-token`) "
                           "or ANTHROPIC_API_KEY (use --mock for an offline dry run)")
        self.anthropic = anthropic
        self.client = anthropic.Anthropic(max_retries=2, timeout=900)
        self.usage = Usage()
        self.mock = False
        self.budget = Budget()
        self.trouble = 0                 # calls lost to timeouts or server errors
        self._model: str | None = config.MODEL or None

    # ------------------------------------------------------------------ model
    @property
    def model(self) -> str:
        if self._model is None:
            self._model = self._discover_model()
            log.info("LLM model: %s (newest '%s' model; pin one with BS_MODEL)", self._model, config.MODEL_FAMILY)
        return self._model

    def _discover_model(self) -> str:
        """Newest active model of the configured line that supports structured outputs and effort.

        The Models API lists the most recently released models first, so a new release is picked up
        without editing this repository; set BS_MODEL to pin an exact model ID instead.
        """
        line = config.MODEL_FAMILY.lower()
        try:
            for m in self.client.models.list(lifecycle=["active"], limit=100):
                if (getattr(m, "line", None) or "") != line:
                    continue
                caps = getattr(m, "capabilities", None)
                if caps is not None and not (_supported(caps, "structured_outputs") and _supported(caps, "effort")):
                    continue
                return m.id
        except self.anthropic.APIError as e:
            raise LLMError(f"could not list models ({str(e)[:160]}); set BS_MODEL to a model ID") from e
        raise LLMError(f"no active '{line}' model with structured outputs found; set BS_MODEL to a model ID")

    # ------------------------------------------------------------------ core call
    def _stream(self, purpose: str, **kwargs: Any):
        kwargs.setdefault("model", self.model)
        if config.USE_SERVER_FALLBACK:
            kwargs["betas"] = ["server-side-fallback-2026-07-01"]
            kwargs["fallbacks"] = "default"
        cap = config.LLM_CALL_TIMEOUT.get(purpose, 600)
        for attempt in range(3):
            timeout = self.budget.timeout(purpose, cap)      # OutOfTime once the run's budget is spent
            try:
                with self.client.beta.messages.stream(**kwargs, timeout=timeout) as stream:
                    msg = stream.get_final_message()
                self.usage.add(purpose, msg.usage)
                return msg
            except self.anthropic.AuthenticationError as e:
                raise LLMAuthError(f"{purpose}: the API key was rejected ({str(e)[:160]})") from e
            except self.anthropic.BadRequestError as e:
                # A gateway that does not accept the fallback beta: retry once without it.
                if "fallback" in str(e).lower() and "betas" in kwargs:
                    log.warning("server-side fallback not accepted (%s); retrying without it", str(e)[:120])
                    kwargs.pop("betas", None)
                    kwargs.pop("fallbacks", None)
                    continue
                raise fatal_error(purpose, str(e)) or LLMError(f"{purpose}: bad request: {str(e)[:300]}") from e
            except (self.anthropic.APIConnectionError, self.anthropic.InternalServerError,
                    self.anthropic.RateLimitError) as e:
                if attempt == 2 and isinstance(e, self.anthropic.RateLimitError):
                    raise LLMQuotaError(f"{purpose}: still rate-limited after retries ({str(e)[:160]})") from e
                wait = 20 * (attempt + 1)
                log.warning("%s: %s; retrying in %ss", purpose, type(e).__name__, wait)
                self.budget.sleep(wait)
        self.trouble += 1
        raise LLMError(f"{purpose}: API unavailable after retries")

    @staticmethod
    def _text(msg) -> str:
        return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")

    def json(self, purpose: str, *, system: str, messages: list[dict], schema: dict, effort: str,
             max_tokens: int) -> dict:
        msg = self._stream(purpose, system=system, messages=messages, max_tokens=max_tokens,
                           output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}})
        if msg.stop_reason == "refusal":
            details = getattr(msg, "stop_details", None)
            raise LLMRefusal(f"{purpose}: refused ({getattr(details, 'category', None)})")
        if msg.stop_reason == "max_tokens":
            raise LLMError(f"{purpose}: output hit max_tokens={max_tokens}")
        text = self._text(msg)
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            raise LLMError(f"{purpose}: invalid JSON ({e}): {text[:200]}") from e

    def research(self, prompt: str, *, system: str) -> tuple[str, list[str]]:
        """Web verification notes for thin sources. Returns (notes, urls actually returned by the tools)."""
        tools = [{"type": "web_search_20260209", "name": "web_search", "max_uses": 6},
                 {"type": "web_fetch_20260209", "name": "web_fetch", "max_uses": 4}]
        messages: list[dict] = [{"role": "user", "content": prompt}]
        urls: list[str] = []
        msg = None
        for _ in range(5):
            msg = self._stream("research", system=system, messages=messages, tools=tools,
                               max_tokens=config.MAX_TOKENS["research"],
                               output_config={"effort": config.EFFORT["research"]})
            for b in msg.content:
                content = getattr(b, "content", None)
                if getattr(b, "type", "") == "web_search_tool_result" and isinstance(content, list):
                    urls += [getattr(r, "url", "") for r in content if getattr(r, "url", "")]
                if getattr(b, "type", "") == "web_fetch_tool_result":
                    u = getattr(content, "url", "") if content is not None else ""
                    if u:
                        urls.append(u)
            if msg.stop_reason == "pause_turn":
                messages = messages + [{"role": "assistant", "content": msg.content}]
                continue
            break
        if msg is None or msg.stop_reason == "refusal":
            raise LLMRefusal("research: refused")
        return self._text(msg).strip(), list(dict.fromkeys(urls))


class ClaudeCodeCLI:
    """The Claude Code CLI in print mode (`claude -p`), signed in with a Claude subscription.

    In CI set CLAUDE_CODE_OAUTH_TOKEN (from `claude setup-token`); locally a logged-in `claude` works too.
    Every call is a fresh, stateless `claude -p` run in an empty directory with the pipeline's own system
    prompt: no built-in tools for JSON calls (structured output comes from --json-schema, which the CLI
    validates), and only WebSearch + WebFetch for the research step.
    """

    TRANSIENT = {408, 409, 429, 500, 502, 503, 504, 529}

    def __init__(self) -> None:
        self.bin = shutil.which("claude")
        if not self.bin:
            raise LLMError("the `claude` CLI is not installed (curl -fsSL https://claude.ai/install.sh | bash)")
        self.usage = Usage()
        self.mock = False
        self.budget = Budget()
        self.trouble = 0                                      # calls lost to timeouts or server errors
        self.model = config.MODEL or config.MODEL_FAMILY      # a line alias ("opus") means its newest model
        self.workdir = tempfile.mkdtemp(prefix="bs-claude-")   # empty cwd: no CLAUDE.md or project settings
        env = dict(os.environ)
        if env.get("CLAUDE_CODE_OAUTH_TOKEN"):
            # In print mode an API key always wins over the subscription token: keep it out of the CLI's env.
            env.pop("ANTHROPIC_API_KEY", None)
            env.pop("ANTHROPIC_AUTH_TOKEN", None)
        env.update({"DISABLE_AUTOUPDATER": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                    # A bounded number of API retries. Left unset, Claude Code retries 10 times or more, waiting
                    # up to 3 minutes for each attempt to answer: one call can then hang for half an hour.
                    "CLAUDE_CODE_MAX_RETRIES": str(config.CLI_MAX_RETRIES)})
        env.pop("CLAUDE_CODE_RETRY_WATCHDOG", None)              # never wait out a used-up plan in CI
        self.env = env
        status = self._auth_status()
        if status is not None and not status.get("loggedIn"):
            raise LLMAuthError("Claude Code is not signed in: set CLAUDE_CODE_OAUTH_TOKEN (run `claude setup-token`)")
        log.info("LLM: Claude Code CLI (%s), model alias %s", (status or {}).get("authMethod", "unknown auth"),
                 self.model)

    def _auth_status(self) -> dict | None:
        try:
            res = subprocess.run([self.bin, "auth", "status", "--json"], capture_output=True, text=True,
                                 timeout=60, env=self.env, cwd=self.workdir)
            return json.loads(res.stdout)
        except (OSError, subprocess.SubprocessError, ValueError):
            return None                                     # unknown: the first real call will tell

    # ------------------------------------------------------------------ core call
    def _run(self, purpose: str, args: list[str], prompt: str, max_tokens: int) -> dict:
        cmd = [self.bin, "-p", "--output-format", "json", "--model", self.model, "--no-session-persistence",
               "--permission-mode", "dontAsk", "--strict-mcp-config", *args]
        env = dict(self.env, CLAUDE_CODE_MAX_OUTPUT_TOKENS=str(max_tokens))
        cap = config.LLM_CALL_TIMEOUT.get(purpose, 600)
        for attempt in range(3):
            timeout = self.budget.timeout(purpose, cap)      # OutOfTime once the run's budget is spent
            started = time.monotonic()
            try:
                res = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, env=env,
                                     cwd=self.workdir)
            except subprocess.TimeoutExpired as e:
                self.trouble += 1
                took = f"{timeout / 60:.0f} min" if timeout >= 120 else f"{timeout:.0f} s"
                raise LLMError(f"{purpose}: no answer from claude -p within {took} "
                               "(the API is slow or overloaded)") from e
            took = time.monotonic() - started
            if took > 120:
                log.info("%s: claude -p took %.1f min", purpose, took / 60)
            out = _last_json_object(res.stdout)
            if out is None:
                detail = (res.stderr or res.stdout or "").strip()[-300:]
                stop = fatal_error(purpose, detail)
                if stop:
                    raise stop
                if attempt < 2:
                    log.warning("%s: claude -p exited %s without a result (%s); retrying", purpose, res.returncode, detail)
                    self.budget.sleep(30 * (attempt + 1))
                    continue
                self.trouble += 1
                raise LLMError(f"{purpose}: claude -p failed (exit {res.returncode}): {detail}")
            self._add_usage(purpose, out)
            if not out.get("is_error"):
                return out
            status = out.get("api_error_status")
            detail = str(out.get("result") or out.get("subtype") or "error")[:300]
            stop = fatal_error(purpose, detail, status)
            if stop:
                raise stop
            if status in self.TRANSIENT and attempt < 2:
                log.warning("%s: %s (HTTP %s); retrying", purpose, detail, status)
                self.budget.sleep(30 * (attempt + 1))
                continue
            if status == 429:        # still refused after Claude Code's retries and ours: treat as the plan's limit
                raise LLMQuotaError(f"{purpose}: still rate-limited after retries ({detail[:160]})")
            if status in self.TRANSIENT:
                self.trouble += 1
            raise LLMError(f"{purpose}: {out.get('subtype')}: {detail}")
        raise LLMError(f"{purpose}: claude -p failed after retries")

    def _add_usage(self, purpose: str, out: dict) -> None:
        u = out.get("usage") or {}
        stu = u.get("server_tool_use") or {}
        self.usage.add(purpose, SimpleNamespace(
            input_tokens=u.get("input_tokens", 0), output_tokens=u.get("output_tokens", 0),
            cache_read_input_tokens=u.get("cache_read_input_tokens", 0),
            cache_creation_input_tokens=u.get("cache_creation_input_tokens", 0),
            server_tool_use=SimpleNamespace(web_search_requests=stu.get("web_search_requests", 0))))
        self.usage.cost_usd += float(out.get("total_cost_usd") or 0)

    # ------------------------------------------------------------------ interface
    def json(self, purpose: str, *, system: str, messages: list[dict], schema: dict, effort: str,
             max_tokens: int) -> dict:
        system += ("\n\n（提交方式：完成后只调用一次 StructuredOutput 工具提交最终 JSON；"
                   "不要在正文里另外写出 JSON、草稿或解释。）")
        args = ["--system-prompt", system, "--tools", "", "--effort", effort, "--max-turns", "6",
                "--json-schema", json.dumps(schema, ensure_ascii=False)]
        out = self._run(purpose, args, _flatten(messages), max_tokens)
        data = out.get("structured_output")
        if isinstance(data, dict):
            return data
        text = str(out.get("result") or "")
        parsed = _last_json_object(text)
        if parsed is not None:
            return parsed
        raise LLMError(f"{purpose}: no structured output ({out.get('subtype')}): {text[:200]}")

    def research(self, prompt: str, *, system: str) -> tuple[str, list[str]]:
        tools = "WebSearch,WebFetch"
        args = ["--system-prompt", system, "--tools", tools, "--allowedTools", tools,
                "--effort", config.EFFORT["research"], "--max-turns", "16"]
        out = self._run("research", args, prompt, config.MAX_TOKENS["research"])
        notes = str(out.get("result") or "").strip()
        urls = re.findall(r"https?://[^\s<>()\[\]{}\"'，。；、）】]+", notes)
        return notes, list(dict.fromkeys(u.rstrip(".,;:") for u in urls))


def _flatten(messages: list[dict]) -> str:
    """One prompt for `claude -p`: earlier turns (e.g. a draft to revise) are quoted in order."""
    def text(m: dict) -> str:
        c = m["content"]
        return c if isinstance(c, str) else "\n".join(b.get("text", "") for b in c if isinstance(b, dict))

    if len(messages) == 1:
        return text(messages[0])
    parts = []
    for m in messages:
        if m["role"] == "assistant":
            parts.append("【你上一轮的输出】\n" + text(m))
        else:
            parts.append(text(m))
    return "\n\n---\n\n".join(parts)


def _last_json_object(text: str) -> dict | None:
    """The JSON object a CLI run printed (the whole output, or its last line)."""
    text = (text or "").strip()
    if not text:
        return None
    candidates = [text] + [line for line in reversed(text.splitlines()) if line.strip().startswith("{")]
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, flags=re.S)
    if fence:
        candidates.insert(0, fence.group(1))
    for cand in candidates:
        try:
            obj = json.loads(cand)
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


class MockClaude:
    """Deterministic stand-in: exercises the whole pipeline without network LLM calls."""

    def __init__(self, seed: int = 0) -> None:
        self.rng = random.Random(seed)
        self.usage = Usage()
        self.mock = True
        self.budget = Budget()
        self.trouble = 0

    def json(self, purpose: str, *, system: str, messages: list[dict], schema: dict, effort: str,
             max_tokens: int) -> dict:
        self.budget.timeout(purpose, 1)          # the same budget check as the real backends
        self.usage.calls += 1
        props = schema.get("properties", {})
        if "selected_index" in props:
            allowed = props["selected_index"].get("enum") or list(range(props["selected_index"].get("maximum", 0) + 1))
            out = {"selected_index": self.rng.choice(allowed), "reason": "（模拟）主编理由：思想清晰、可读性强。",
                   "reason_en": "(mock) Clear central idea, readable."}
            if "subtopic" in props:
                out["subtopic"] = self.rng.choice(props["subtopic"]["enum"])
            return out
        if "preferences" in props:
            return {"preferences": "偏好有清晰统计直觉与反直觉结论的文章。", "dislikes": "不喜欢纯工程调参与产品新闻。"}
        if "zh" in props:
            return mock_article(messages)
        if "review_zh" in props:
            return {"review_zh": config.REVIEW_HEADINGS["zh"] + "\n（模拟）审稿人肯定了问题的新意，也质疑了实验的范围；"
                                 "作者补充了实验作为回应，并说明了结论在哪些设定下成立。这一段只用于离线测试，"
                                 "不对应任何真实的审稿记录。",
                    "review_en": config.REVIEW_HEADINGS["en"] + "\n(Mock) The reviewers liked the question and doubted the "
                                 "scope of the experiments; the authors answered with more experiments and said where "
                                 "the conclusion holds. This paragraph is for offline tests only and reports no real "
                                 "review."}
        raise LLMError(f"mock: unknown schema for {purpose}")

    def research(self, prompt: str, *, system: str) -> tuple[str, list[str]]:
        return "", []


def _mock_reading_notes(prompt: str) -> dict:
    """Twelve verbatim quotes spread evenly over the main text, enough to cover every segment the checker uses."""
    from .fulltext import BODY_END, BODY_START

    body = prompt.split(BODY_START, 1)[1].split(BODY_END, 1)[0] if BODY_START in prompt else ""
    sections = []
    for i in range(12):
        pos = int(len(body) * (i + 0.5) / 12)
        words = body[pos:pos + 600].split()[1:13]
        if len(words) >= 8:
            sections.append({"section": f"（模拟）第 {i + 1} 部分", "quote": " ".join(words),
                             "notes": "（模拟）这一部分的要点。"})
    return {"sections": sections, "prior_work": "（模拟）已有文献的概述。", "contribution": "（模拟）本文的贡献。"}


def mock_article(messages: list[dict]) -> dict:
    texts = [m["content"] for m in messages if m.get("role") == "user" and isinstance(m.get("content"), str)]
    user = texts[0] if texts else ""
    topic = "llm"
    for t in config.TOPICS:
        if f'"topic": "{t}"' in user or f"本次主题：{t}" in user:
            topic = t
    paper = "### 文献与贡献（写进文章）" in user
    reviews = "### 审稿记录（写进文章）" in user
    zh_para = "这是一段用于离线测试流水线的模拟正文，它只用来检查结构、长度与渲染是否正常，不代表任何真实研究的内容。"
    en_para = ("This paragraph is mock text used to test the pipeline offline. It checks structure, length and rendering "
               "only, and says nothing about any real research.")

    def zh_body(n_paras: int, headings: list[str] | None = None, math: bool = False) -> str:
        parts = []
        heads = headings or ["## 一个模拟的故事", "## 背后的机制", "## 最反直觉的发现", "## 启发"]
        per = max(1, n_paras // len(heads))
        for h in heads:
            parts.append(h)
            parts += [zh_para] * per
            if paper and headings and h == heads[0]:
                parts += [config.LITERATURE_HEADINGS["zh"], zh_para]
            if math and h == heads[1]:
                parts.append("$$\n\\mathbb{E}[X] = \\sum_{x} x \\, p(x)\n$$")
                parts.append("其中 $p(x)$ 表示取值为 $x$ 的概率。")
            if reviews and headings and h == heads[3]:
                parts += [config.REVIEW_HEADINGS["zh"], "（模拟）审稿人肯定了问题的新意，也质疑了实验的范围；作者补充了实验作为回应。"]
        return "\n\n".join(parts)

    def en_body(n_paras: int, headings: list[str] | None = None, math: bool = False) -> str:
        parts = []
        heads = headings or ["## A mock story", "## The mechanism", "## The surprising finding", "## Why it matters"]
        per = max(1, n_paras // len(heads))
        for h in heads:
            parts.append(h)
            parts += [en_para] * per
            if paper and headings and h == heads[0]:
                parts += [config.LITERATURE_HEADINGS["en"], en_para]
            if math and h == heads[1]:
                parts.append("$$\n\\mathbb{E}[X] = \\sum_{x} x \\, p(x)\n$$")
                parts.append("Here $p(x)$ is the probability of the value $x$.")
            if reviews and headings and h == heads[3]:
                parts += [config.REVIEW_HEADINGS["en"], "(Mock) The reviewers liked the question and doubted the scope of "
                                                        "the experiments; the authors added experiments in reply."]
        return "\n\n".join(parts)

    return {
        "reading_notes": _mock_reading_notes(user),
        "topic": topic,
        "tags_zh": ["模拟", "测试"], "tags_en": ["Mock", "Test"],
        "zh": {"title": "（模拟）一篇用于测试的文章", "summary": "这是模拟导语的第一句，用来检查首页列表的两行导语排版是否正常显示。这是第二句，它同样只用于离线测试，不代表任何真实研究的结论。",
               "accessible_md": zh_body(20), "detailed_md": zh_body(28, config.DETAILED_HEADINGS["zh"], math=True)},
        "en": {"title": "(Mock) An Article for Testing", "summary": "This first mock sentence checks how a two-line lead looks in the index list. The second sentence is also for offline testing and says nothing about real research.",
               "accessible_md": en_body(24), "detailed_md": en_body(36, config.DETAILED_HEADINGS["en"], math=True)},
    }


def make_client(mock: bool, seed: int = 0):
    choice = os.environ.get("BS_LLM", "").strip().lower()
    if mock or choice == "mock":
        log.info("LLM: mock mode (no API calls)")
        return MockClaude(seed)
    if choice in ("claude-code", "subscription") or (choice != "api" and os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")):
        return ClaudeCodeCLI()
    return Claude()
