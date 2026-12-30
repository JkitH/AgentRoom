"""Offline provider signals. Only a terminal, identified failure can switch writers."""
from datetime import datetime, timedelta
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import adapters
import antigravity_acp
import codex_stdio
import hermes_gateway
import quota
import rpc_stdio


GEMINI = "You have exhausted your quota for this model."
CLAUDE = "You've hit your limit · resets 11pm (Asia/Taipei)"


def accumulator():
    return adapters.Acc(lambda _: None, lambda _: None)


def channel(cls):
    return cls(None, SimpleNamespace(context={"cwd": "/tmp"}), accumulator(), "check", None, None, None)


def at(*when, zone=None):
    return datetime(*when, tzinfo=ZoneInfo(zone) if zone else None).timestamp()


class ResetTimes(unittest.TestCase):
    NOW = at(2026, 12, 30, 17, 53)

    def notice(self, text, now=NOW):
        return quota.stated_reset(text, now)

    def test_only_a_plain_time_counts(self):
        for text, expected in [
                (GEMINI + " You can resume using this model at 7:52 PM.", at(2026, 12, 30, 19, 52)),
                (GEMINI + " You can resume using this model at 1/2/2027, 7:52:00 PM.", None),
                (GEMINI, None),
                ("You've hit your limit · resets 11pm (Asia/Taipei)", at(2026, 12, 30, 23, zone="Asia/Taipei")),
                ("You've hit your limit · resets 5:50pm", at(2026, 12, 30, 17, 50)),  # Just now, not tomorrow.
                ("You've hit your limit · resets 9am", at(2026, 12, 31, 9)),
                ("You've hit your weekly limit · resets Jan 3, 3pm (Asia/Taipei)", at(2027, 1, 3, 15, zone="Asia/Taipei")),
                ("You've hit your limit · resets 11pm (Mars/Olympus)", None),
                ("You've hit your limit · resets 11", None),
                ("You've hit your limit · resets 25:00", None),
                ("You've hit your usage limit. Try again at 11:05 PM.", at(2026, 12, 30, 23, 5)),
                ("You've hit your usage limit. Try again at Jan 3rd, 2027 3:04 PM.", at(2027, 1, 3, 15, 4))]:
            with self.subTest(text=text):
                self.assertEqual(self.notice(text), expected)

    def test_the_time_survives_an_error_that_is_kept_only_as_a_code(self):
        acc = accumulator()
        now = time.time()
        soon = datetime.fromtimestamp(now) + timedelta(hours=2)
        said = GEMINI + soon.strftime(" You can resume using this model at %I:%M %p.")
        acc.error = "failed (-32603)"
        acc.provider_failure("gemini", acc.error, {"code": -32603, "message": "Internal error", "data": {"message": said}})
        self.assertEqual(quota.resets_at("gemini", acc, now), soon.replace(second=0, microsecond=0).timestamp())

    def test_a_reply_that_quotes_a_notice_sets_no_clock(self):
        acc = accumulator()
        acc.text, acc.completed = "It said: " + CLAUDE, True
        self.assertIsNone(quota.resets_at("claude", acc, self.NOW))
        acc.text = CLAUDE
        self.assertIsNone(quota.resets_at("claude", acc, self.NOW))
        acc.resets_at = self.NOW + 60
        self.assertIsNone(quota.resets_at("claude", acc, self.NOW))

    def test_what_the_services_report_by_themselves(self):
        later = int(self.NOW) + 3600
        self.assertEqual(quota.claude_reset({"status": "rejected", "resetsAt": later}), later)
        self.assertIsNone(quota.claude_reset({"status": "allowed_warning", "resetsAt": later}))
        full, spare = {"usedPercent": 100, "resetsAt": later}, {"usedPercent": 40, "resetsAt": later * 2}
        self.assertEqual(quota.codex_reset({"primary": full, "secondary": spare}), later)
        self.assertEqual(quota.codex_reset({"primary": full, "secondary": {**spare, "usedPercent": 100}}), later * 2)
        for unknown in (None, {}, {"primary": spare, "secondary": None}, {"primary": {"usedPercent": 100}}):
            self.assertIsNone(quota.codex_reset(unknown))
        # A date no subscription can mean is not a date to wait for.
        acc = accumulator()
        acc.error = "failed"
        acc.provider_failure("codex", acc.error, {"codexErrorInfo": "usageLimitExceeded"})
        for wrong in (self.NOW - 3600, self.NOW - 120, self.NOW, self.NOW + 90 * 86400):
            acc.resets_at = wrong
            self.assertIsNone(quota.resets_at("codex", acc, self.NOW))


class QuotaSignals(unittest.TestCase):
    def test_acp_prompt_error_only(self):
        for method, error, expected in [
            ("session/prompt", dict(code=-32603, message=GEMINI), True),
            ("session/prompt", dict(code=-32603, message="Internal error", data={"reason": "QUOTA_EXHAUSTED"}), True),
            ("session/prompt", dict(code=-32603, message="Rate limit exceeded"), False),
            ("session/prompt", dict(code=-32603, message="RESOURCE_EXHAUSTED"), False),
            ("session/prompt", dict(code=-32000, message=GEMINI), False),
            ("session/new", dict(code=-32603, message=GEMINI), False),
        ]:
            with self.subTest(method=method, error=error):
                acp = channel(antigravity_acp.Channel)
                acp.call(method)
                with self.assertRaises(rpc_stdio.ProtocolError) as exc:
                    acp.receive(dict(jsonrpc="2.0", id=acp.seq, error=error))
                acp.acc.error = str(exc.exception)
                self.assertEqual(quota.exhausted("gemini", acp.acc), expected)
                self.assertEqual(quota.throttled("gemini", acp.acc), error.get("message") == "Rate limit exceeded")
                self.assertNotIn(GEMINI, acp.acc.error)
                self.assertFalse(quota.exhausted("hermes", acp.acc))
                acp.acc.error = "transport failed"
                self.assertFalse(quota.exhausted("gemini", acp.acc))
                self.assertFalse(quota.throttled("gemini", acp.acc))

    def test_acp_unmatched_id_and_tool_error_do_not_trigger_handoff(self):
        acp = channel(antigravity_acp.Channel)
        acp.call("session/prompt")
        with self.assertRaises(rpc_stdio.ProtocolError) as exc:
            acp.receive(dict(jsonrpc="2.0", id=acp.seq + 1, error=dict(code=-32603, message=GEMINI)))
        acp.acc.error = str(exc.exception)
        self.assertFalse(quota.exhausted("gemini", acp.acc))
        acc = accumulator()
        adapters.gemini_parse(dict(event="step_update", step_update=dict(
            step_index=0, step_type="tool", state="FAILED", error=dict(message=GEMINI))), acc)
        adapters.gemini_parse(dict(event="result", result=dict(status="FAILED", response=GEMINI)), acc)
        self.assertFalse(quota.exhausted("gemini", acc))

    def test_codex_failure_reason_takes_precedence(self):
        for code in ("usageLimitExceeded", "rateLimitExceeded", "contextWindowExceeded", "unauthorized",
                     "sessionBudgetExceeded", "projectSpendLimitExceeded", "internalServerError"):
            with self.subTest(code=code):
                codex = channel(codex_stdio.Channel)
                codex.thread, codex.turn = "thread", "turn"
                error = dict(codexErrorInfo=code, message="Usage limit reached")
                turn = dict(status="failed", id="turn", error=error)
                codex.receive(dict(method="turn/completed", params=dict(threadId="other", turn=turn)))
                self.assertFalse(quota.exhausted("codex", codex.acc))
                codex.receive(dict(method="turn/completed", params=dict(threadId="thread", turn=turn)))
                self.assertEqual(quota.exhausted("codex", codex.acc), code == "usageLimitExceeded")
                self.assertEqual(quota.throttled("codex", codex.acc), code == "rateLimitExceeded")

    def test_rate_limit_only_matches_terminal_provider_errors(self):
        for provider, error in [
            ("claude", {"type": "rate_limit_error"}),
            ("hermes", {"code": 429}),
            ("gemini", {"code": -32603, "data": {"reason": "RATE_LIMIT_EXCEEDED"}}),
            ("codex", "Too many requests. Please try again.")
        ]:
            with self.subTest(provider=provider):
                acc = accumulator()
                acc.error = "failed"
                acc.provider_failure(provider, acc.error, error)
                self.assertTrue(quota.throttled(provider, acc))
                self.assertFalse(quota.exhausted(provider, acc))
                acc.completed = True
                self.assertFalse(quota.throttled(provider, acc))
        self.assertFalse(quota.is_rate_limit("The server replied: Too many requests."))

    def test_codex_start_failure_must_belong_to_pending_request(self):
        for rid, expected in (("thread/start", False), ("turn/start", True)):
            codex = channel(codex_stdio.Channel)
            codex.call(rid, {})
            error = dict(code=-32603, message="Internal error", data=dict(codexErrorInfo="usageLimitExceeded"))
            with self.assertRaises(rpc_stdio.ProtocolError) as exc:
                codex.receive(dict(id=rid, error=error))
            codex.acc.error = str(exc.exception)
            self.assertEqual(quota.exhausted("codex", codex.acc), expected)

    def test_hermes_error_belongs_to_the_submitted_session(self):
        for sid, expected in (("ours", True), ("theirs", False)):
            acc = accumulator()
            events = [dict(id=1, result=dict(session_id="ours")), dict(method="event", params=dict(
                type="error", session_id=sid, payload=dict(code="insufficient_quota", message="Provider rejected")))]
            with self.assertRaises(ValueError) as exc:
                hermes_gateway.run_session(dict(prompt="read"), lambda *args: None, events, lambda *a, **kw: None,
                                           provider_failure=acc.provider_failure)
            acc.error = str(exc.exception)
            self.assertEqual(quota.exhausted("hermes", acc), expected)

    def test_recoverable_codex_error_and_interrupted_turn_never_switch(self):
        acc = accumulator()
        adapters.codex_parse(dict(type="error", message="Usage limit reached"), acc)
        self.assertFalse(quota.exhausted("codex", acc))
        adapters.codex_parse(dict(type="turn.completed", answer="ok"), acc)
        self.assertFalse(quota.exhausted("codex", acc))
        codex = channel(codex_stdio.Channel)
        codex.thread, codex.turn = "thread", "turn"
        turn = dict(status="interrupted", id="turn", error=dict(message="Usage limit reached"))
        codex.receive(dict(method="turn/completed", params=dict(threadId="thread", turn=turn)))
        self.assertFalse(quota.exhausted("codex", codex.acc))

    def test_terminal_cli_failures_only(self):
        for agent, event, expected in [
            ("claude", dict(type="result", is_error=True, result=CLAUDE), True),
            ("claude", dict(type="result", is_error=True, result=CLAUDE, parent_tool_use_id="subagent"), False),
            ("claude", dict(type="result", is_error=True, result="API Error: 429 too many requests"), False),
            ("hermes", dict(type="result", exit_code=1, error=dict(code="insufficient_quota")), True),
            ("hermes", dict(type="result", exit_code=1, error=dict(code="rate_limit_exceeded",
                                                                message="Usage limit reached")), False),
            ("gemini", dict(event="result", result=dict(status="ERROR", error=dict(message=GEMINI))), True),
            ("codex", dict(type="turn.failed", error=dict(message="Usage limit reached")), True),
        ]:
            with self.subTest(agent=agent, event=event):
                acc = accumulator()
                adapters.ADAPTERS[agent][1](event, acc)
                self.assertEqual(quota.exhausted(agent, acc), expected)
                self.assertFalse(quota.suspected(agent, acc))

    def test_stock_notice_in_successful_reply_can_only_wait_for_input(self):
        for agent, notice in (
            ("gemini", GEMINI),
            ("gemini", "You have reached the quota limit for this model. You can resume using this model at 9:30 AM."),
            ("claude", CLAUDE),
            ("codex", "You've hit your usage limit."),
            ("hermes", "You exceeded your current quota, please check your plan and billing details."),
        ):
            with self.subTest(agent=agent, notice=notice):
                acc = accumulator()
                acc.completed = True
                acc.text = notice
                self.assertTrue(quota.suspected(agent, acc))
                self.assertFalse(quota.exhausted(agent, acc))
                for quoted in (f'"{notice}"', "Example: " + notice, notice + "\nMore detail", "code: 429"):
                    acc.final = quoted
                    self.assertFalse(quota.suspected(agent, acc))
                    self.assertFalse(quota.exhausted(agent, acc))

    def test_unverified_errors_and_stderr_cannot_switch(self):
        acc = accumulator()
        acc.error = GEMINI
        acc.raw.append(GEMINI)
        self.assertFalse(quota.exhausted("gemini", acc))
        self.assertFalse(quota.suspected("gemini", acc))
