"""Time limits and run-ending errors: a stalled or refused Claude call must end a run fast, with a reason.

    python -m unittest tests.test_limits -v

A fake `claude` executable stands in for Claude Code (hangs, a used-up plan, a failed sign-in, overload),
and the candidate pools and source texts are canned, so the test needs no network and no credentials.
"""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline import config, fulltext, http, llm, run_daily  # noqa: E402
from pipeline.fulltext import SourceText  # noqa: E402
from pipeline.models import Candidate  # noqa: E402

FAKE_CLAUDE = textwrap.dedent("""\
    #!{python}
    import json, os, sys, time
    args = sys.argv[1:]
    if args[:2] == ["auth", "status"]:
        print(json.dumps({{"loggedIn": True, "authMethod": "oauth_token"}}))
        sys.exit(0)
    sys.stdin.read()
    mode = os.environ.get("FAKE_MODE", "ok")
    with open(os.environ["FAKE_LOG"], "a") as f:
        f.write(mode + " " + os.environ.get("CLAUDE_CODE_MAX_RETRIES", "-") + "\\n")
    if mode == "hang":
        time.sleep(600)
    res = {{"type": "result", "subtype": "success", "is_error": True, "usage": {{}}}}
    if mode == "quota":
        res.update(result="You've hit your session limit \\u00b7 resets 3:45pm", api_error_status=429)
    elif mode == "auth":
        res.update(result="Not logged in \\u00b7 Please run /login")
    elif mode == "overloaded":
        res.update(result="API Error: Repeated 529 Overloaded errors", api_error_status=529)
    else:
        res.update(is_error=False, structured_output={{"retries": os.environ.get("CLAUDE_CODE_MAX_RETRIES")}})
    print(json.dumps(res))
    sys.exit(1 if res["is_error"] else 0)
""").format(python=sys.executable)


def candidates(topic: str, n: int = 4) -> list[Candidate]:
    return [Candidate(topic=topic, bucket="latest", kind="paper", title=f"A {topic} paper number {i}",
                      url=f"https://example.org/{topic}/{i}", venue="Example Journal", venue_short="EJ",
                      source_key=f"test:{topic}", authors=["A. Author"], year=2026, published="2026-11-01",
                      abstract="An abstract. " * 40, doi=f"10.0000/{topic}.{i}") for i in range(n)]


# A complete "main text" whose sentences all differ, so the writer's verbatim quotes can be located in it.
FULL_TEXT = " ".join(f"Claim {i}: the estimator {i * 31 % 97} converges once the sample exceeds {i * 17 % 89} units."
                     for i in range(300))


class FakeCLI(unittest.TestCase):
    """Shared setup: a fake `claude` on PATH, and canned pools and source texts."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        exe = tmp / "claude"
        exe.write_text(FAKE_CLAUDE)
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
        self.log = tmp / "calls.log"
        self.output = tmp / "github_output"
        self.output.write_text("")
        self.env = mock.patch.dict(os.environ, {
            "PATH": f"{tmp}{os.pathsep}{os.environ.get('PATH', '')}", "CLAUDE_CODE_OAUTH_TOKEN": "test-token",
            "BS_LLM": "claude-code", "FAKE_LOG": str(self.log), "GITHUB_OUTPUT": str(self.output),
            "FAKE_MODE": "ok"})
        self.env.start()
        for var in ("GITHUB_ACTIONS", "GITHUB_STEP_SUMMARY", "CLAUDE_CODE_MAX_RETRIES"):
            os.environ.pop(var, None)
        self.patches = [
            mock.patch.object(run_daily, "build_pools",
                              lambda seed, hkeys, rng, report: {t: candidates(t) for t in config.TOPICS}),
            mock.patch.object(fulltext, "acquire", lambda c: SourceText(kind=c.kind, body=FULL_TEXT, complete=True)),
            mock.patch.dict(config.LLM_CALL_TIMEOUT, {"taste": 2, "editor": 2, "research": 2, "writer": 2}),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self.patches):
            p.stop()
        self.env.stop()
        self.tmp.cleanup()

    def calls(self) -> list[str]:
        return self.log.read_text().split("\n")[:-1] if self.log.exists() else []

    def stop_reason(self) -> str | None:
        lines = [x for x in self.output.read_text().splitlines() if x.startswith("stop=")]
        return lines[-1][5:] if lines else None

    def run_extra(self, *extra: str) -> tuple[int, float]:
        started = time.monotonic()
        code = run_daily.main(["--extra", "1", "--topic", "any", "--dry-run",
                               "--out", str(Path(self.tmp.name) / "out.json"), *extra])
        return code, time.monotonic() - started


class Classify(unittest.TestCase):
    def test_usage_limit_texts(self) -> None:
        for text in ("You've hit your session limit · resets 3:45pm", "You've hit your weekly limit · resets Mon 12:00am",
                     "You've hit your limit", "Claude AI usage limit reached|1733425200",
                     "Your credit balance is too low to access the Anthropic API"):
            self.assertIsInstance(llm.fatal_error("x", text), llm.LLMQuotaError, text)

    def test_sign_in_texts(self) -> None:
        for text in ("Not logged in · Please run /login", "API Error: 401 Invalid API key · Please run /login",
                     "Login reached its time limit · Please run /login", "OAuth token has expired"):
            self.assertIsInstance(llm.fatal_error("x", text), llm.LLMAuthError, text)
        self.assertIsInstance(llm.fatal_error("x", "Unauthorized", 401), llm.LLMAuthError)

    def test_ordinary_failures_are_not_fatal(self) -> None:
        for text in ("API Error: Repeated 529 Overloaded errors", "Reached maximum number of turns (6)",
                     "Claude's response exceeded the 64000 output token maximum", "error_during_execution", ""):
            self.assertIsNone(llm.fatal_error("x", text), text)

    def test_stop_is_not_a_per_candidate_error(self) -> None:
        # The per-candidate handlers catch LLMError; a run-ending stop must get past them.
        self.assertFalse(issubclass(llm.LLMStop, llm.LLMError))

    def test_budget(self) -> None:
        self.assertEqual(llm.Budget().timeout("x", 30), 30)
        self.assertEqual(llm.Budget(10).timeout("x", 30), 30)
        self.assertLessEqual(llm.Budget(1.5).timeout("x", 900), 90)
        with self.assertRaises(llm.OutOfTime):
            llm.Budget(0.5).timeout("x", 30)        # less than a minute left: no new call


class CLIBackend(FakeCLI):
    def client(self, mode: str) -> llm.ClaudeCodeCLI:
        os.environ["FAKE_MODE"] = mode
        c = llm.ClaudeCodeCLI()
        c.budget.sleep = lambda seconds: None        # no real pauses between retries in tests
        return c

    def editor_call(self, c: llm.ClaudeCodeCLI) -> dict:
        return c.json("editor", system="s", messages=[{"role": "user", "content": "u"}], schema={"type": "object"},
                      effort="low", max_tokens=100)

    def test_bounded_retries_are_passed_to_claude_code(self) -> None:
        self.assertEqual(self.editor_call(self.client("ok")), {"retries": str(config.CLI_MAX_RETRIES)})

    def test_a_hanging_call_is_cut_off_at_its_cap(self) -> None:
        c = self.client("hang")
        started = time.monotonic()
        with self.assertRaises(llm.LLMError):
            self.editor_call(c)
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(c.trouble, 1)

    def test_used_up_plan_stops_at_once(self) -> None:
        with self.assertRaises(llm.LLMQuotaError):
            self.editor_call(self.client("quota"))
        self.assertEqual(len(self.calls()), 1)      # no retries against a used-up plan

    def test_failed_sign_in_stops_at_once(self) -> None:
        with self.assertRaises(llm.LLMAuthError):
            self.editor_call(self.client("auth"))
        self.assertEqual(len(self.calls()), 1)

    def test_overload_is_retried_then_counted(self) -> None:
        c = self.client("overloaded")
        with self.assertRaises(llm.LLMError):
            self.editor_call(c)
        self.assertEqual(len(self.calls()), 3)
        self.assertEqual(c.trouble, 1)

    def test_no_call_without_budget(self) -> None:
        c = self.client("ok")
        c.budget = llm.Budget(0.5)
        with self.assertRaises(llm.OutOfTime):
            self.editor_call(c)
        self.assertEqual(self.calls(), [])


class ExtraRun(FakeCLI):
    def test_used_up_plan_ends_the_run_with_a_reason(self) -> None:
        os.environ["FAKE_MODE"] = "quota"
        code, took = self.run_extra()
        self.assertEqual(code, 1)
        self.assertEqual(self.stop_reason(), "usage-limit")
        self.assertEqual(len(self.calls()), 1)      # stops after the first refusal, other topics untried
        self.assertLess(took, 20)

    def test_failed_sign_in_ends_the_run_with_a_reason(self) -> None:
        os.environ["FAKE_MODE"] = "auth"
        code, _ = self.run_extra()
        self.assertEqual(code, 1)
        self.assertEqual(self.stop_reason(), "auth")

    def test_hanging_calls_end_as_busy(self) -> None:
        os.environ["FAKE_MODE"] = "hang"
        code, took = self.run_extra()
        self.assertEqual(code, 1)
        self.assertEqual(self.stop_reason(), "busy")
        self.assertEqual(len(self.calls()), 3)      # one editor call per topic, each cut off at its cap
        self.assertLess(took, 30)

    def test_spent_budget_ends_the_run_as_out_of_time(self) -> None:
        os.environ["FAKE_MODE"] = "hang"
        with mock.patch.object(config, "MIN_SECONDS_FOR_ARTICLE", 0):
            code, took = self.run_extra("--budget-min", "1.02")   # 61 s: one 2-second call, then < 60 s left
        self.assertEqual(code, 1)
        self.assertEqual(self.stop_reason(), "out-of-time")
        self.assertLess(took, 30)

    def test_too_little_time_for_an_article_starts_none(self) -> None:
        os.environ["FAKE_MODE"] = "ok"
        code, _ = self.run_extra("--budget-min", "4")       # under MIN_SECONDS_FOR_ARTICLE (5 min)
        self.assertEqual(code, 1)
        self.assertEqual(self.stop_reason(), "out-of-time")
        self.assertEqual(self.calls(), [])


class DailyRun(FakeCLI):
    def test_articles_finished_before_a_stop_are_kept(self) -> None:
        """Mock LLM, budget that runs out after a few articles: those are still in the edition."""
        checks = {"n": 0}

        def left(self) -> float:
            checks["n"] += 1
            return 10_000.0 if checks["n"] <= 12 else 0.0

        out = Path(self.tmp.name) / "daily.json"
        with mock.patch.object(llm.Budget, "left", left):
            code = run_daily.main(["--mock", "--dry-run", "--date", "2030-01-01", "--seed", "7", "--out", str(out)])
        data = json.loads(out.read_text())
        self.assertEqual(code, 0)                    # partial edition: still a success
        self.assertGreater(len(data["articles"]), 0)
        self.assertLess(len(data["articles"]), sum(config.DAILY_QUOTA.values()))
        self.assertEqual(self.stop_reason(), "out-of-time")


class Downloads(unittest.TestCase):
    def test_pdf_parsing_has_a_time_limit(self) -> None:
        from pipeline.util import time_limit
        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            with time_limit(0.3, "PDF text extraction"):
                while True:
                    pass
        self.assertLess(time.monotonic() - started, 3)

    def setUp(self) -> None:
        http._blocked.clear()
        self.env = mock.patch.dict(os.environ, {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"})
        self.env.start()

    def tearDown(self) -> None:
        self.env.stop()
        http._blocked.clear()

    def serve(self, first: list[tuple[int, dict]]) -> tuple[str, dict]:
        """A local server: the given (status, headers) answers first, then 200 {"ok": true}."""
        hits = {"n": 0}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                hits["n"] += 1
                if hits["n"] <= len(first):
                    status, headers = first[hits["n"] - 1]
                    self.send_response(status)
                    for k, v in headers.items():
                        self.send_header(k, v)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body = b'{"ok": true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}/x", hits

    def test_a_short_retry_after_is_waited_out(self) -> None:
        url, hits = self.serve([(429, {"Retry-After": "1"})])
        started = time.monotonic()
        self.assertEqual(http.get_json(url), {"ok": True})
        self.assertEqual(hits["n"], 2)
        self.assertLess(time.monotonic() - started, 10)

    def test_a_long_retry_after_skips_the_host_for_the_run(self) -> None:
        """An API whose daily quota is used up answers 429 "come back in 8 hours": don't sleep, skip it."""
        url, hits = self.serve([(429, {"Retry-After": "28800"})])
        started = time.monotonic()
        with self.assertRaises(http.FetchError) as caught:
            http.get_json(url)
        self.assertIn("rate-limited", str(caught.exception))
        with self.assertRaises(http.FetchError):
            http.get_json(url + "?again=1")              # same host: fails at once, no request sent
        self.assertEqual(hits["n"], 1)
        self.assertLess(time.monotonic() - started, 5)


if __name__ == "__main__":
    unittest.main()
