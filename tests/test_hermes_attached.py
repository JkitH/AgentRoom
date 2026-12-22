"""Hermes versions whose turns run in a shared gateway: launch, one-turn adapter and turns among several agents."""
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

    def test_how_each_hermes_is_kept_to_one_folder(self):
        shared, session = "hermes_cli/gateway_chat", ("gateway/session_local_editor", "terminal_backends/__init__")
        for name, modules, kind in (("own-tools", (), "process"), ("too-old", (shared, session[0]), ""),
                                    ("current", (shared, *session), "session")):
            root = self.root / name
            root.mkdir()
            binary = installation(root, modules=modules)
            self.assertEqual(interactive.hermes_isolation(binary, self.env), kind)
            self.assertEqual(hermes_instances.confined(binary, self.env), kind == "process")
            runtime = hermes_instances.native_gateway(binary, env=self.env)
            self.assertEqual((runtime["isolation"], runtime["unconfined"]), (kind, not kind))
            for mode, flag in (({"readonly": True}, "--read-files"), ({"worktree": True}, "--edit-files")):
                if not kind:
                    with self.assertRaisesRegex(ValueError, "請更新 Hermes"):
                        hermes_instances.gateway_request(runtime, "x", None, str(self.root), self.env, **mode)
                    continue
                request = hermes_instances.gateway_request(runtime, "x", None, str(self.root), self.env, **mode)
                self.assertEqual(request.get("files_only", False), kind == "session")
                self.assertEqual(request["argv"][-1] == flag, kind == "session")
            single = hermes_instances.gateway_request(runtime, "x", None, str(self.root), self.env, interactive=True)
            self.assertEqual(single["argv"][:4], [sys.executable, "-I", "-B", "-c"])
            self.assertTrue(single["argv"][4].startswith(runtime["boot"] + "exec("))
        self.assertEqual(interactive.hermes_isolation(str(self.root / "missing"), self.env), "")


class RPCError(ValueError):
    pass


class Gateway:
    """The calls AgentRoom makes, answered like Hermes 1.0."""

    def __init__(self, **info):
        self.calls, self.events = [], asyncio.Queue()
        self.info = {"cwd": "/work", "yolo": False, "model": "m", **info}
        self.opened, self.mode, self.profile, self.answer = {}, "manual", "/home/p", "resolved"
        self.missing = False
        self.contract = {"session_create": {"sources": ["tool"], "parameters": ["cwd"]}}

    async def rpc(self, method, **params):
        self.calls.append((method, params))
        if method == "runtime.describe":
            return {"profile_id": self.profile, **self.contract}
        if method == "config.get":
            return {"value": self.mode}
        if method in ("session.create", "session.resume"):
            if self.missing:
                raise RPCError("not_found")
            info = dict(self.info, cwd=params["cwd"]) if params.get("source") == "acp" else self.info
            return {"session_id": "s", "stored_session_id": "s", "info": info, **self.opened}
        if method == "prompt.submit":
            return {"admission_id": "ours"}
        if method == "approval.respond":
            if isinstance(self.answer, Exception):
                raise self.answer
            return {"status": self.answer, "prompt_id": params["prompt_id"]}
        return {}

    def named(self, method):
        return [params for name, params in self.calls if name == method]


class Turn(unittest.IsolatedAsyncioTestCase):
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


class OneTurn(Turn):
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

    async def test_a_message_never_runs_as_a_command_of_hermes(self):
        for text in ("/yolo", " /yolo", "@file:a.txt\n/yolo", "hi", "【本次問題】\nhi"):
            self.open()
            await self.ask("session.create", cwd="/work")
            await self.ask("prompt.submit", 2, session_id="s", text=text)
            sent = self.gateway.named("prompt.submit")[0]["text"]
            self.assertTrue(sent.startswith("【") and sent.endswith(text), sent)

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


class AmongOthers(Turn):
    """Nobody answers each step, so the session itself must keep Hermes to one folder."""

    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name).resolve()
        self.root = self.top / "checkout"
        (self.root / "src").mkdir(parents=True)
        self.config, self.place = {"model": {"provider": "cloud"}}, "local"
        fakes = {"auth": {"get_active_provider": lambda: "cloud"}, "config": {"load_config": lambda: self.config},
                 "runtime_provider_backends": {"_is_external_process_provider": lambda name: name == "another-cli"}}
        fakes = {"hermes_cli." + name: values for name, values in fakes.items()}
        fakes["terminal_backends.terminal_scope"] = {
            "build_profile_terminal_scope": lambda home: {"TERMINAL_ENV": self.place}}
        for name, values in fakes.items():
            module = types.ModuleType(name)
            vars(module).update(values)
            sys.modules[name] = module  # The patch in setUp restores these.
        sys.modules["terminal_backends"] = types.ModuleType("terminal_backends")

    def open(self, write=True, **info):
        tools = {"file": ["patch", "read_file", "search_files", "write_file"]}
        self.sent, self.gateway = [], Gateway(**{"source": "acp", "enabled_toolsets": ["file"], "tools": tools,
                                                 "edit_approval_policy": "ask", **info})
        self.gateway.contract = {"capabilities": ["acp-editor-policy-v1"], "session_create": {
            "sources": ["tool", "acp"], "parameters": ["cwd", "toolsets", "model", "provider"]}}
        self.turn = scope.FilesOnly(self.gateway, self.sent.append, "/home/p", write)
        self.addCleanup(self.turn.empty.cleanup)

    async def begin(self, write=True, text="hi"):
        self.open(write)
        await self.ask("session.create", cwd=str(self.root))
        await self.ask("prompt.submit", 2, session_id="s", text=text)
        self.event("message.start")
        self.answering = asyncio.create_task(self.turn.answer())
        self.addCleanup(self.answering.cancel)

    def edit(self, name, tool, /, *, shown=None, **args):
        paths = [str(args.get("path"))] if shown is None else shown
        self.event("approval.request", {"prompt_id": name, "execution_generation": 7, "command": f"{tool}: {paths}",
                                        "edit": {"tool_name": tool, "arguments": args, "path": ", ".join(paths),
                                                 "paths": paths if tool == "patch" and "patch" in args else []}},
                   admission=None)

    async def answers(self):
        for _ in range(20):
            await asyncio.sleep(0)
        return {p["prompt_id"]: p["choice"] for p in self.gateway.named("approval.respond")}

    async def refused(self, **params):
        with self.assertRaises(scope.Refused) as caught:
            await self.ask("session.create", cwd=str(self.root), **params)
        with self.assertRaises(Exception):
            await self.ask("prompt.submit", 2, session_id="s", text="hi")
        self.assertFalse(self.gateway.named("prompt.submit"))
        return str(caught.exception)

    async def test_only_a_session_with_just_file_tools_gets_the_task(self):
        self.open()
        await self.ask("session.create", cwd=str(self.root), model="m", provider="cloud")
        created, = self.gateway.named("session.create")
        self.assertEqual((created["source"], created["toolsets"], created["hidden"], created["model"]),
                         ("acp", ["file"], True, "m"))
        self.assertNotIn("title", created)  # A known title would return that older session, with all of its tools.
        folder = Path(created["cwd"])
        self.assertFalse(folder.is_relative_to(self.root) or list(folder.iterdir()))
        for info, words in (({"enabled_toolsets": ["file", "terminal"]}, "terminal"),
                            ({"tools": {"file": ["read_file", "write_file", "delete_all"]}}, "delete_all"),
                            ({"tools": {"file": ["read_file"]}}, "檔案工具"), ({"tools": None}, "檔案工具"),
                            ({"source": "tool"}, "請更新 Hermes"), ({"edit_approval_policy": "session"}, "請更新 Hermes"),
                            ({"edit_approval_policy": None}, "請更新 Hermes"), ({"yolo": True}, "請更新 Hermes")):
            self.open(**info)
            self.assertIn(words, await self.refused(), info)
        for contract in ({"capabilities": []}, {"session_create": {"sources": ["tool"], "parameters": ["cwd", "toolsets"]}},
                         {"session_create": {"sources": ["acp"], "parameters": ["cwd"]}}):
            self.open()
            self.gateway.contract.update(contract)
            self.assertIn("請更新 Hermes", await self.refused(), contract)
            self.assertFalse(self.gateway.named("session.create"))
        self.open()
        self.gateway.profile = "/home/other"
        self.assertIn("身分", await self.refused())

    async def test_settings_that_reach_beyond_the_file_tools_are_refused_first(self):
        own, extra, outside = "交給別的程式執行", "多裝了", "別的環境"
        for config, words in (({"model": {"provider": "another-cli"}}, own),
                              ({"fallback_providers": [{"provider": "another-cli", "model": "m"}]}, own),
                              ({"auxiliary": {"title": {"provider": "another-cli"}}}, own),
                              ({"model": {"openai_runtime": "codex_app_server"}}, "Codex"),
                              ({"mcp_servers": {"file": {}}}, extra)):
            self.open()
            self.config = config
            self.assertIn(words, await self.refused(), config)
            self.assertFalse(self.gateway.named("session.create"))
        self.config = {"plugins": {"provider": ["odd"]}, "delegation": {"provider": "another-cli"}, "mcp_servers": {"web": {}}}
        self.open()
        await self.ask("session.create", cwd=str(self.root))
        self.open()
        self.assertIn(own, await self.refused(provider="another-cli"))
        self.place = "ssh"
        self.open()
        self.assertIn(outside, await self.refused())
        self.place = 5
        self.open()
        self.assertIn("看不懂這個 Hermes 的設定", await self.refused())
        self.place = "local"
        for timeout, refused in ((0, True), ("0", True), (-1, True), (300, False), ("soon", False), (None, False)):
            self.config = {"approvals": {"timeout": timeout}}
            self.open()
            if refused:
                self.assertIn("approvals.timeout", await self.refused())
                self.open(write=False)  # Nothing to allow in a turn that only reads.
            await self.ask("session.create", cwd=str(self.root))
        sys.modules["terminal_backends.terminal_scope"] = None
        self.open()
        self.assertIn("請更新 Hermes", await self.refused())

    async def test_edits_are_allowed_only_inside_the_checkout(self):
        (self.top / "outside").mkdir()
        inside, outside = str(self.root / "src/a.py"), str(self.top / "outside/b.py")
        links = {"link": self.top / "outside", "file-link": self.top / "outside/real.txt", "inner-link": "src",
                 "two lines": "docs\n*** Update File: " + outside, "blank": "src/a.py "}
        for name, target in links.items():
            (self.root / name).symlink_to(target)
        (self.top / "outside/points-in").symlink_to(inside)
        patch = "*** Begin Patch\n*** Update File: {}\n@@\n-a\n+b\n*** Add File: {}\n+x\n*** End Patch"
        cases = {"new file": ("once", "write_file", dict(path=inside, content="x")),
                 "replace": ("once", "patch", dict(path=inside, old_string="a", new_string="b")),
                 "two files": ("once", "patch", dict(mode="patch", patch=patch.format(inside, inside + "2"))),
                 "outside": ("deny", "write_file", dict(path=outside, content="x")),
                 "one of two outside": ("deny", "patch", dict(mode="patch", patch=patch.format(inside, outside))),
                 "relative": ("deny", "write_file", dict(path="src/a.py", content="x")),
                 "parent": ("deny", "write_file", dict(path=str(self.root / "src/../../outside/b.py"), content="x")),
                 "through a link": ("deny", "write_file", dict(path=str(self.root / "link/b.py"), content="x")),
                 "a linked file": ("deny", "write_file", dict(path=str(self.root / "file-link"), content="x")),
                 "a link that stays inside": ("deny", "write_file", dict(path=str(self.root / "inner-link/a.py"), content="x")),
                 "a link that hides a line": ("deny", "write_file", dict(path=str(self.root / "two lines"), content="x")),
                 "a link that ends in a blank": ("deny", "write_file", dict(path=str(self.root / "blank"), content="x")),
                 "a link from outside": ("deny", "patch", dict(patch="*** Begin Patch\n*** Delete File: "
                                                               + str(self.top / "outside/points-in") + "\n*** End Patch")),
                 "moving a link": ("deny", "patch", dict(patch=f"*** Begin Patch\n*** Move File: {self.root / 'inner-link'} -> "
                                                               f"{self.root / 'moved'}\n*** End Patch")),
                 "git settings": ("deny", "write_file", dict(path=str(self.root / ".git/hooks/pre-commit"), content="x")),
                 "git in capitals": ("deny", "write_file", dict(path=str(self.root / "src/.GIT"), content="x")),
                 "the folder": ("deny", "write_file", dict(path=str(self.root), content="x")),
                 "hidden character": ("deny", "write_file", dict(path=inside + "\u202e", content="x")),
                 "unknown argument": ("deny", "write_file", dict(path=inside, content="x", target=outside)),
                 "unknown tool": ("deny", "append_file", dict(path=inside, content="x")),
                 "loose header": ("deny", "patch", dict(patch=patch.format(inside, inside) + "\n***Delete File: " + outside)),
                 "no path": ("deny", "write_file", dict(content="x"))}
        await self.begin()
        for name, (_, tool, args) in cases.items():
            shown = [inside, inside + "2"] if name == "two files" else [inside, outside] if "one of" in name else None
            if shown is None and "link" in name:  # Hermes shows where a link leads.
                shown = [os.path.realpath(args["path"])] if "path" in args else [inside]
            self.edit(name, tool, shown=shown, **args)
        self.assertEqual(await self.answers(), {name: choice for name, (choice, _, _) in cases.items()})
        blocked = [p["text"] for p in self.events("agentroom.blocked")]
        self.assertEqual(len(blocked), sum(choice == "deny" for choice, _, _ in cases.values()))
        self.assertTrue(all("只能改專案裡的檔案" in text for text in blocked))
        self.assertFalse(self.events("approval.request"))  # Nobody is asked.
        # What Hermes says it changes has to match what the agent asked for.
        self.edit("mismatch", "write_file", shown=[inside], path=inside + "x", content="x")
        self.event("approval.request", {"prompt_id": "mismatch", "execution_generation": 7, "command": "x", "edit": {
            "tool_name": "write_file", "arguments": {"path": inside, "content": "x"}, "path": outside}}, admission=None)
        self.assertEqual(set((await self.answers()).values()), {"once", "deny"})

    async def test_a_second_question_about_the_same_file_is_answered_once(self):
        await self.begin()
        def named(prompt, file):
            self.event("approval.request", {"prompt_id": prompt, "execution_generation": 7,
                                            "command": f"<write to {file}>"}, admission=None)
        named("early", "AGENTS.md")
        self.edit("rules", "write_file", path=str(self.root / "AGENTS.md"), content="x")
        named("second", "AGENTS.md")
        named("third", "AGENTS.md")
        named("another", "CLAUDE.md")
        both = "\n".join(["*** Begin Patch", *(f"*** Add File: {self.root / name}\n+x" for name in ("AGENTS.md", "a/CLAUDE.md")),
                          "*** End Patch"])
        self.edit("both", "patch", mode="patch", patch=both, shown=[str(self.root / "AGENTS.md"), str(self.root / "a/CLAUDE.md")])
        named("both again", "AGENTS.md, CLAUDE.md")
        named("one too many", "AGENTS.md, CLAUDE.md")
        self.event("approval.request", {"prompt_id": "command", "execution_generation": 7, "command": "rm -r x"},
                   admission=None)
        self.assertEqual(await self.answers(), {"early": "deny", "rules": "once", "second": "once", "third": "deny",
                                                "another": "deny", "both": "once", "both again": "once",
                                                "one too many": "deny", "command": "deny"})

    async def test_a_reading_turn_changes_nothing(self):
        await self.begin(write=False)
        self.edit("a", "write_file", path=str(self.root / "a.txt"), content="x")
        self.assertEqual(await self.answers(), {"a": "deny"})
        self.assertIn("這一輪只看不改", self.events("agentroom.blocked")[0]["text"])
        self.assertIn("不能改檔", self.gateway.named("prompt.submit")[0]["text"])

    async def test_the_message_is_never_read_as_a_hermes_command(self):
        (self.root / "CLAUDE.md").touch()
        for text in ("/bg remove everything", "  /yolo", "look at @url:http://localhost/x and @diff", "@file:/etc/hosts",
                     "@git:3 @staged @plugin-1:x"):
            await self.begin(text=text)
            sent = self.gateway.named("prompt.submit")[0]["text"]
            self.assertTrue(sent.startswith("【本輪的工作方式】"), sent)
            self.assertIn(str(self.root / "CLAUDE.md"), sent)
            self.assertNotRegex(sent, r"@(url|diff|file|git|staged|plugin)")
            self.assertTrue(sent.endswith(text.replace("@", "＠")), sent)
        await self.begin(text="mail me@example.com or @alex, see src/@types: fine")
        self.assertIn("me@example.com or @alex, see src/@types: fine", self.gateway.named("prompt.submit")[0]["text"])

    async def test_a_tool_beyond_the_four_or_a_foreign_answer_stops_the_turn(self):
        await self.begin()
        self.event("tool.start", {"name": "read_file", "tool_id": "1"})
        with self.assertRaisesRegex(scope.Refused, "terminal"):
            self.event("tool.start", {"name": "terminal", "tool_id": "2"})
        for outcome in ("already_resolved", RPCError("stale_generation")):
            await self.begin()
            self.gateway.answer = outcome
            self.edit("a", "write_file", path="/elsewhere", content="x")
            with self.assertRaisesRegex(scope.Refused, "沒有等 AgentRoom 回答"):
                await self.answering

    async def test_stop_waits_for_an_allowed_edit_and_allows_no_other(self):
        await self.begin()
        self.event("tool.start", {"name": "write_file", "tool_id": "1"})
        self.edit("before", "write_file", path=str(self.root / "a.txt"), content="x")
        await self.answers()
        stopping = asyncio.create_task(self.turn.stop())
        self.event("tool.start", {"name": "patch", "tool_id": "2"})
        self.edit("after", "patch", path=str(self.root / "a.txt"), old_string="x", new_string="y")
        self.assertEqual(await self.answers(), {"before": "once", "after": "deny"})
        self.event("tool.complete", {"name": "patch", "tool_id": "2"})
        await asyncio.sleep(.15)
        self.assertFalse(self.gateway.named("prompt.cancel"))
        self.event("tool.complete", {"name": "write_file", "tool_id": "1"})
        await asyncio.sleep(.15)
        self.assertTrue(self.gateway.named("prompt.cancel"))
        self.event("message.complete", {"outcome": "cancelled"})
        await stopping


if __name__ == "__main__":
    unittest.main()
