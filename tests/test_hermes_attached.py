"""Hermes versions whose turns run in a shared gateway: launch, one-turn adapter and confinement."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "server"), str(ROOT / "remote")]
import hermes_approval_scope as scope
import hermes_instances
import interactive

# The Python running these tests may itself have Hermes installed in development mode.
BOOT = ("import os, sys, runpy; sys.meta_path[:] = [f for f in sys.meta_path if 'frozen' in f.__module__]; "
        "sys.path.insert(0, {lib!r}); ")


def installation(root, *, modules=(), printed=None):
    """A launcher with no Python beside it, like a Hermes 1.0 source installation."""
    lib = root / "lib"
    for name in ("hermes_cli/__init__", "tui_gateway/__init__", "tui_gateway/entry", *modules):
        path = lib / (name + ".py")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    argv = [sys.executable, "-I", "-c", BOOT.format(lib=str(lib)) + scope.RUN_GATEWAY]
    (root / "command.json").write_text(json.dumps(argv if printed is None else printed))
    binary = root / "launch/hermes"
    binary.parent.mkdir()
    binary.write_text(f'#!/bin/sh\n[ "$1" = --print-runtime-command ] || exit 2\ncat "{root}/command.json"\n')
    binary.chmod(0o755)
    return str(binary)


class Launch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = dict(os.environ, HOME=str(self.root))

    def test_launcher_names_the_python_and_its_bootstrap(self):
        runtime = scope.interpreter(installation(self.root), self.env)
        self.assertEqual(runtime[0], sys.executable)
        result = subprocess.run(scope.command(runtime, "import tui_gateway.entry\nprint(__name__, 'it''s')"),
                                env=self.env, capture_output=True, text=True)
        self.assertEqual(result.stdout.strip(), "__main__ its", result.stderr)

    def test_a_python_beside_the_command_is_used_without_asking_the_launcher(self):
        binary = installation(self.root)
        beside = Path(binary).with_name("python")
        beside.symlink_to(sys.executable)
        self.assertEqual(scope.interpreter(binary, self.env), (str(beside), ""))
        self.assertEqual(scope.command((str(beside), ""), "pass"), [str(beside), "-I", "-B", "-c", "pass"])

    def test_unexpected_launcher_answers_are_not_run(self):
        code = "import x; " + scope.RUN_GATEWAY
        for n, printed in enumerate(({}, [], ["python3", "-I", "-c", code], [sys.executable, "-c", code],
                                     [sys.executable, "-I", "-c", code + "; more()"], [sys.executable, "-I", "-c", 5],
                                     [sys.executable, "-I", "-c", "print('else')"], ["/missing", "-I", "-c", code])):
            root = self.root / str(n)
            root.mkdir()
            self.assertIsNone(scope.interpreter(installation(root, printed=printed), self.env), printed)

    def test_only_a_checked_in_process_hermes_counts_as_confined(self):
        old, new = self.root / "old", self.root / "new"
        old.mkdir()
        new.mkdir()
        inside = installation(old)
        outside = installation(new, modules=["hermes_cli/gateway_chat"])
        self.assertTrue(interactive.hermes_confined(inside, self.env))
        self.assertFalse(interactive.hermes_confined(outside, self.env))
        self.assertFalse(interactive.hermes_confined(str(self.root / "missing"), self.env))
        self.assertTrue(hermes_instances.confined(inside, self.env))
        self.assertFalse(hermes_instances.confined(outside, self.env))
        self.assertFalse(hermes_instances.native_gateway(inside, env=self.env)["unconfined"])
        runtime = hermes_instances.native_gateway(outside, env=self.env)
        self.assertTrue(runtime["unconfined"])
        for mode in ({"readonly": True}, {"worktree": True}):
            with self.assertRaisesRegex(ValueError, "無法限制"):
                hermes_instances.gateway_request(runtime, "x", None, str(self.root), self.env, **mode)
        single = hermes_instances.gateway_request(runtime, "x", None, str(self.root), self.env, interactive=True)
        self.assertEqual(single["argv"][:4], [sys.executable, "-I", "-B", "-c"])
        self.assertTrue(single["argv"][4].startswith(runtime["boot"] + "exec("))


class RPCError(ValueError):
    pass


class Gateway:
    """The calls AgentRoom makes, answered like Hermes 1.0."""

    def __init__(self, **info):
        self.calls, self.events = [], asyncio.Queue()
        self.info = {"cwd": "/work", "yolo": False, "model": "m", **info}
        self.opened, self.mode, self.profile, self.answer = {}, "manual", "/home/p", "resolved"
        self.missing = False

    async def rpc(self, method, **params):
        self.calls.append((method, params))
        if method == "runtime.describe":
            return {"profile_id": self.profile, "session_create": {"sources": ["tool"], "parameters": ["cwd"]}}
        if method == "config.get":
            return {"value": self.mode}
        if method in ("session.create", "session.resume"):
            if self.missing:
                raise RPCError("not_found")
            return {"session_id": "s", "stored_session_id": "s", "info": self.info, **self.opened}
        if method == "prompt.submit":
            return {"admission_id": "ours"}
        if method == "approval.respond":
            if isinstance(self.answer, Exception):
                raise self.answer
            return {"status": self.answer, "prompt_id": params["prompt_id"]}
        return {}

    def named(self, method):
        return [params for name, params in self.calls if name == method]


class OneTurn(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        client = types.ModuleType("hermes_cli.gateway_client")
        client.GatewayRPCError = RPCError
        patch = mock.patch.dict(sys.modules, {"hermes_cli": types.ModuleType("hermes_cli"),
                                              "hermes_cli.gateway_client": client})
        patch.start()
        self.addCleanup(patch.stop)

    def open(self, **info):
        self.sent, self.gateway = [], Gateway(**info)
        self.turn = scope.Attached(self.gateway, self.sent.append, "/home/p")

    async def ask(self, method, rid=1, **params):
        await self.turn.handle({"id": rid, "method": method, "params": params})

    async def begin(self):
        self.open()
        await self.ask("session.create", cwd="/work")
        await self.ask("prompt.submit", 2, session_id="s", text="hi")
        self.event("message.start")
        self.sent.clear()

    def event(self, kind, payload=None, *, admission="ours", generation=7, session="s"):
        params = {"type": kind, "session_id": session, "payload": payload or {}, "execution_generation": generation}
        if admission:
            params["admission_id"] = admission
        self.turn.receive(params)

    def prompt(self, name, generation=7, kind="approval.request"):
        self.event(kind, {"prompt_id": name, "execution_generation": generation, "command": "rm " + name,
                          "description": "d", "choices": ["once", "deny", "session"]}, admission=None)

    def events(self, kind):
        return [m["params"]["payload"] for m in self.sent if m.get("method") == "event" and m["params"]["type"] == kind]

    async def answer(self, token, choice):
        await self.ask("agentroom.approval.respond", token, session_id="s", agentroom_id=token, choice=choice)
        return self.sent[-1]["result"]

    async def test_each_answer_names_its_own_prompt(self):
        await self.begin()
        self.prompt("a")
        self.prompt("b")
        self.prompt("b")  # A replay is the same card.
        first, second = self.events("approval.request")
        self.assertEqual((first["command"], second["command"]), ("rm a", "rm b"))
        self.assertEqual(await self.answer(second["agentroom_id"], "once"),
                         {"resolved": 1, "agentroom_id": second["agentroom_id"]})
        self.assertEqual((await self.answer(first["agentroom_id"], "deny"))["resolved"], 1)
        self.assertEqual([(p["prompt_id"], p["choice"], p["execution_generation"])
                          for p in self.gateway.named("approval.respond")], [("b", "once", 7), ("a", "deny", 7)])
        self.assertEqual((await self.answer(first["agentroom_id"], "once"))["resolved"], 0)
        self.assertEqual(len(self.gateway.named("approval.respond")), 2)

    async def test_a_late_answer_grants_nothing(self):
        await self.begin()
        self.prompt("a")
        token = self.events("approval.request")[0]["agentroom_id"]
        self.event("approval.settled", {"prompt_id": "a", "execution_generation": 7}, admission=None)
        self.assertEqual(self.events("agentroom.approval.expired"), [{"agentroom_id": token}])
        self.assertEqual((await self.answer(token, "once"))["resolved"], 0)
        self.assertFalse(self.gateway.named("approval.respond"))
        for outcome in ("already_resolved", RPCError("stale_generation")):
            self.gateway.answer = outcome
            self.prompt("next")
            token = self.events("approval.request")[-1]["agentroom_id"]
            self.assertEqual((await self.answer(token, "once"))["resolved"], 0)
        self.gateway.answer = RPCError("permission_denied")
        self.prompt("refused")
        with self.assertRaises(RPCError):
            await self.answer(self.events("approval.request")[-1]["agentroom_id"], "once")

    async def test_other_work_in_the_shared_gateway_is_never_shown(self):
        self.open()
        await self.ask("session.create", cwd="/work")
        self.turn.submitted = True  # Published before the receipt names this turn.
        self.event("message.start", admission="theirs", generation=6)
        self.event("message.delta", {"text": "theirs"}, admission="theirs", generation=6)
        self.prompt("theirs", generation=6)
        self.event("message.start")
        self.event("message.delta", {"text": "ours"})
        self.prompt("ours")
        self.turn.submitted = False
        await self.ask("prompt.submit", 2, session_id="s", text="hi")
        self.event("message.complete", {"text": "no", "outcome": "completed"}, admission="theirs", generation=8)
        self.prompt("foreign", generation=8)
        self.event("message.delta", {"text": "elsewhere"}, session="other")
        self.assertEqual(self.events("message.delta"), [{"text": "ours"}])
        self.assertEqual([p["command"] for p in self.events("approval.request")], ["rm ours"])
        self.assertFalse(self.events("message.complete"))

    async def test_turn_end_and_stop(self):
        for outcome, status in (("completed", "complete"), ("failed", "error"), ("cancelled", "error")):
            await self.begin()
            self.event("message.complete", {"text": "t", "outcome": outcome})
            self.assertEqual(self.events("message.complete"), [{"status": status, "text": "t"}])
            await self.turn.stop()
            self.assertFalse(self.gateway.named("prompt.cancel"))
        await self.begin()
        stopping = asyncio.create_task(self.turn.stop())
        await asyncio.sleep(0)
        self.assertEqual(self.gateway.named("prompt.cancel"), [{"session_id": "s", "admission_id": "ours"}])
        self.assertFalse(stopping.done())
        self.event("message.complete", {"outcome": "cancelled"})
        await stopping
        await self.begin()
        with self.assertRaises(scope.Refused):
            self.event("session.replay_gap")

    async def refused(self, method="session.create", **params):
        with self.assertRaises(Exception):
            await self.ask(method, cwd="/work", **params)
        self.assertFalse(self.gateway.named("prompt.submit"))
        with self.assertRaises(scope.Refused):
            await self.ask("prompt.submit", 2, session_id="s", text="hi")
        self.assertFalse(self.gateway.named("prompt.submit"))
        return next(m["error"] for m in self.sent if "error" in m)

    async def test_nothing_is_sent_without_per_item_approval_or_the_right_place(self):
        for mode in ("off", None, ""):
            self.open()
            self.gateway.mode = mode
            self.assertIn("approvals.mode", (await self.refused())["message"])
            self.assertFalse(self.gateway.named("session.create"))
        for yolo in (True, None):
            self.open(yolo=yolo)
            self.assertIn("yolo", (await self.refused())["message"])
        self.open(cwd="/elsewhere")
        self.assertIn("資料夾", (await self.refused())["message"])
        self.open()
        self.gateway.profile = "/home/other"
        self.assertIn("身分", (await self.refused())["message"])

    async def test_resume_only_a_free_session_of_this_folder(self):
        self.open()
        await self.ask("session.resume", cwd="/work", session_id="s")
        self.assertEqual(self.sent[-1]["result"]["session_id"], "s")
        self.assertFalse(self.gateway.named("session.create"))
        self.open(cwd="/elsewhere")
        self.assertEqual((await self.refused("session.resume", session_id="s"))["code"], 4007)
        self.open()
        self.gateway.missing = True
        self.assertEqual((await self.refused("session.resume", session_id="s"))["code"], 4007)
        self.open()
        self.gateway.opened = {"pending": [{"status": "unknown"}]}
        self.assertEqual((await self.refused("session.resume", session_id="s"))["code"], 4007)
        for busy in ({"running": True}, {"pending": [{}]}, {"prompts": [{}]}):
            self.open()
            self.gateway.opened = busy
            with mock.patch.object(scope.asyncio, "sleep", mock.AsyncMock()):
                self.assertIn("正在別處", (await self.refused("session.resume", session_id="s"))["message"])


if __name__ == "__main__":
    unittest.main()
