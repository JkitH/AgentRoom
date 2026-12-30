"""Team protocol, server dispatch and room-scoped meeting journal."""
import json
from pathlib import Path
import tempfile
import shutil
import time
import unittest
import urllib.error
import urllib.request

from test_project_locations import ProjectService
from test_remote_approvals import RemoteService
from test_assign import BROWSER, sync_playwright
if sync_playwright:
    from playwright.sync_api import expect
import team_room as tr
from team_files import Handoff


def member(key, **roles):
    return dict(id=key, key=key, **roles)


def setup(*members, **options):
    people, opts = tr.settings(dict(members=list(members), **options))
    for k, person in people.items():
        person["name"] = k
    return tr.Team(tr.create("m_test", "goal", people, opts))


def reply(team, **data):
    item = team.t["pending"].pop(0)
    team.complete(item, json.dumps({"say": "idea", **data}))
    team.advance()


class Rules(unittest.TestCase):
    def test_review_after_both_pm_implementations(self):
        t = self.managers(review="auto")
        reply(t, jobs=[dict(to="claude", task="filter"),
                       dict(to="gemini", task="review", after=["claude", "codex"])])
        reply(t, jobs=[dict(to="codex", task="sort"),
                       dict(to="gemini", task="review", after=["codex", "claude"])])
        self.assertEqual(len(t.t["choices"]), 1)
        for _ in range(2):
            reply(t, choice=1)
        self.assertEqual([j["actor"] for j in t.t["pending"]], ["claude", "codex", "gemini"])
        reply(t, say="x" * 2000 + "HANDOFF-RECEIPT")
        self.assertIn("HANDOFF-RECEIPT", t.prompt(t.t["pending"][0]))

    def test_cycle_or_unassigned_dependency_never_dispatches(self):
        for after in ["claude", "gemini"]:
            t = self.managers(review="auto")
            reply(t, jobs=[dict(to="claude", task="filter", after=["codex"])])
            reply(t, jobs=[dict(to="codex", task="sort", after=[after])])
            self.assertEqual(t.t["status"], "decision")
            self.assertFalse(t.t["pending"] or t.t["choices"])

    def test_retry_only_invalid_pm_never_extract_jobs_from_prose(self):
        t = self.managers(review="auto")
        t.complete(t.t["pending"].pop(0), 'not final {"say":"plan","jobs":[{"to":"gemini","task":"wrong"}]}')
        reply(t, jobs=[dict(to="codex", task="one")])
        self.assertEqual([j["actor"] for j in t.t["pending"]], ["claude"])
        reply(t, jobs=[])
        self.assertEqual([j["actor"] for j in t.t["choices"][0]], ["codex"])
        reply(t, choice=1)
        for _ in range(2):
            t.complete(t.t["pending"].pop(0), 'progress {"say":"yes","choice":1}')
            t.advance()
        self.assertEqual({e["actor"]: e["choice"] for e in t.t["events"] if e["kind"] == "vote"},
                         {"claude": 1, "codex": 0})
        self.assertEqual(t.t["round"], 2)
        self.assertFalse(any("progress" in e["text"] for e in t.t["events"]))

    def test_conflict_freezes_pending_owner_assignments_without_repeating(self):
        for op in ("keep", "assign"):
            t = setup(member("a", job="first", write=True), member("b", job="second"))
            reply(t, conflict="Changed file", jobs=[dict(to="b", task="untrusted")])
            self.assertEqual(t.t["status"], "decision")
            bad = dict(action="choose", choice=1, version=t.t["version"])
            with self.assertRaises(tr.Invalid):
                t.change(bad)
            t.change(dict(action=op, version=t.t["version"], actor="a", text="fix"))
            self.assertEqual([j["text"] for j in t.t["pending"]],
                             ["second"] if op == "keep" else ["fix", "second"])

    def test_a_failed_job_waits_for_the_person_and_keeps_the_rest(self):
        for op in ("retry", "skip", "assign"):
            t = setup(member("a", job="first"), member("b", job="second"))
            t.complete(dict(t.t["pending"].pop(0), lost=["run", True]), "", "connection lost")
            t.advance()
            self.assertEqual((t.t["status"], [j["text"] for j in t.t["pending"]]), ("decision", ["second"]))
            t.change(dict(action=op, version=t.t["version"], actor="b", text="first"))
            self.assertEqual([(j["actor"], j["text"]) for j in t.t["pending"]],
                             dict(retry=[("a", "first"), ("b", "second")], skip=[("b", "second")],
                                  assign=[("b", "first"), ("b", "second")])[op])
            self.assertNotIn("failed", t.t)
            self.assertNotIn("lost", t.t["pending"][0])
            self.assertEqual("不要重做" in t.prompt(t.t["pending"][0]), op == "retry")
            with self.assertRaises(tr.Invalid):
                t.change(dict(action="retry", version=t.t["version"]))

    def test_a_failed_proposal_can_be_asked_for_again(self):
        t = self.managers()
        t.complete(t.t["pending"].pop(0), "", "connection lost")
        reply(t, jobs=[dict(to="gemini", task="one")])
        self.assertEqual(t.t["status"], "decision")
        t.change(dict(action="retry", version=t.t["version"]))
        reply(t, jobs=[dict(to="gemini", task="one")])
        self.assertEqual([j["text"] for j in t.t["choices"][0]], ["one"])

    def managers(self, **options):
        return setup(member("claude", pm=True), member("codex", pm=True),
                     member("gemini"), **options)

    def test_same_work_requires_one_execution_and_explicit_agreement(self):
        team = self.managers()
        for _ in range(2):
            reply(team, jobs=[dict(to="gemini", task="inspect")])
        self.assertEqual(len(team.t["choices"][0]), 1)
        reply(team, choice=1)
        reply(team, choice=1)
        self.assertEqual(team.t["status"], "decision")
        action = dict(action="choose", version=team.t["version"], choice=1)
        team.change(action)
        with self.assertRaises(tr.Invalid):
            team.change(action)
        self.assertEqual(len(team.t["pending"]), 1)
        reply(team, jobs=[dict(to="claude", task="ignored")])
        self.assertEqual(team.t["status"], "done")
        self.assertEqual(team.t["events"][-2]["kind"], "blocked")

    def test_disagreement_escalates_without_running_either_job(self):
        team = self.managers(review="auto", rounds=1)
        for job in ("light", "dark"):
            reply(team, jobs=[dict(to="gemini", task=job)])
        reply(team, choice=1)
        reply(team, choice=2)
        self.assertEqual(team.t["status"], "decision")
        self.assertFalse(team.t["pending"])
        team.change(dict(action="choose", version=team.t["version"], choice=2))
        self.assertEqual(team.t["pending"][0]["text"], "dark")

    def test_scope_and_fixed_assignments(self):
        team = setup(member("claude", pm=True, work=False, scope=[]),
                     member("codex", job="owner"), member("hermes"))
        reply(team, jobs=[dict(to=k, task="wrong") for k in team.members])
        self.assertEqual([j["text"] for j in team.t["choices"][0]], ["owner"])
        self.assertEqual(team.allowed("claude"), [])

    def test_no_pm_no_dispatch_and_bounded_questions(self):
        team = setup(member("claude", job="read"), member("codex"), rounds=1)
        reply(team, ask="codex", question="format?", jobs=[dict(to="codex", task="wrong")])
        self.assertEqual(team.t["pending"][0]["kind"], "answer")
        reply(team, ask="claude", question="another?")
        self.assertEqual(team.t["pending"][0]["kind"], "return")
        reply(team)
        self.assertEqual(team.t["status"], "done")
        self.assertFalse(tr.packet('@Claude\n{"say":"ignored","jobs":[]}'))

    def test_suggestion_opens_second_meeting_and_preserves_handoff(self):
        team = setup(member("claude", pm=True, work=False), member("codex"), member("gemini"))
        reply(team, jobs=[dict(to="codex", task="read")])
        team.change(dict(action="choose", choice=1, version=team.t["version"]))
        reply(team, suggest="check the finding")
        self.assertEqual(team.t["meetings"], 2)
        self.assertIn("idea", team.prompt(team.t["pending"][0]))
        reply(team, jobs=[dict(to="gemini", task="review")])
        self.assertEqual(team.t["pending"][0]["actor"], "gemini")
        reply(team)
        self.assertEqual(team.t["status"], "done")
        self.assertEqual([e["meeting"] for e in team.t["events"] if e["kind"] == "decision"], [1, 2])

    def test_invalid_and_duplicate_proposals_and_no_pm_suggestions(self):
        team = setup(member("claude", pm=True), member("codex"), review="auto")
        reply(team, jobs=[dict(to="codex", task="one"), dict(to="codex", task="two")])
        self.assertEqual([j["text"] for j in team.t["pending"]], ["one"])
        self.assertEqual([e["jobs"] for e in team.t["events"] if e["kind"] == "propose"], [team.t["pending"]])
        plain = setup(member("claude", job="review"), member("codex"))
        reply(plain, suggest="test more")
        self.assertEqual(plain.t["events"][-2]["to"], "user")
        self.assertEqual(plain.t["status"], "done")
        self.assertFalse(tr.packet('{"say":"ok"}```'))
        self.assertTrue(tr.packet('```json\n{"say":"ok"}\n```'))

    def test_pause_during_work_and_manual_meeting(self):
        team = setup(member("a", pm=True), member("b"), member("c"), review="auto")
        reply(team, jobs=[dict(to="b", task="first"), dict(to="c", task="second")])
        team.change(dict(action="pause", version=team.t["version"]))
        reply(team)
        self.assertEqual(team.t["status"], "paused")
        team.change(dict(action="meet", version=team.t["version"], text="new issue"))
        team.change(dict(action="resume", version=team.t["version"]))
        team.advance()
        reply(team, jobs=[])
        self.assertEqual(team.t["status"], "decision")
        team.change(dict(action="skip", version=team.t["version"]))
        self.assertEqual([j["text"] for j in team.t["pending"]], ["second"])

    def test_majority_and_lead_tie_break(self):
        team = setup(*(member(a, pm=True) for a in ("a", "b", "c")), rule="majority", review="auto")
        for a in team.members:
            reply(team, jobs=[dict(to=a, task="own")])
        for choice in (1, 1, 0):
            reply(team, choice=choice)
        self.assertEqual(len(team.t["pending"]), 3)
        team = self.managers(rule="lead", lead="codex", rounds=1, review="auto")
        for task in ("one", "two"):
            reply(team, jobs=[dict(to="gemini", task=task)])
        reply(team, choice=1)
        reply(team, choice=2)
        self.assertEqual(team.t["pending"][0]["text"], "two")


class FileHandoffs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.file = self.root / "food.js"
        self.file.write_text("header\nbase\nsort\n")
        self.previous = {}
        self.backup = self.root / "copies"

    def edit(self, content):
        guard = Handoff(self.root, self.previous)
        guard.capture(self.file)
        self.file.write_text(content)
        return guard.finish(self.previous, self.backup)

    def test_disjoint_ranges_do_not_block_but_same_line_keeps_previous(self):
        self.assertEqual(self.edit("header\nfilter\nsort\n"), (["food.js"], []))
        old = "header\nfilter\norder\n"
        self.assertEqual(self.edit(old), (["food.js"], []))
        self.assertFalse(self.backup.exists())
        paths, issues = self.edit("header\nother\norder\n")
        self.assertEqual(paths, ["food.js"])
        copy = Path(issues[0]["backup"])
        self.assertEqual(copy.read_text(), old)
        self.assertEqual(copy.stat().st_mode & 0o077, 0)
        self.assertNotIn("filter", json.dumps(self.previous))

    def test_manual_edit_invalidates_pending_approval(self):
        g = Handoff(self.root, [])
        g.requested(dict(approval_id="one", operation_type="edit", tool_input=dict(file_path=str(self.file))))
        self.assertTrue(g.current("one"))
        self.file.write_text("manual")
        self.assertFalse(g.current("one"))

    def test_delete_during_handoff_preserves_copy(self):
        self.edit("first")
        g = Handoff(self.root, self.previous)
        self.file.unlink()
        _, issues = g.finish(self.previous, self.backup)
        self.assertEqual(Path(issues[0]["backup"]).read_text(), "first")

    def test_no_capture_outside_project_symlinks_or_oversized(self):
        (self.root / "alias").symlink_to(self.file)
        (self.root / "huge").write_bytes(b"x" * (1024 * 1024 + 1))
        g = Handoff(self.root, ["alias", "../outside", "huge", ".git/config"])
        self.assertFalse(g.before)
        self.assertEqual(len(g.skipped), 4)


class MeetingService(ProjectService):
    def setUp(self):
        super().setUp()
        # The real stdio adapters get explicit proposals and votes from disposable peers.
        source = self.cli.read_text()
        self.cli.write_text(source.replace('delta("Claude started")', '''if "AgentRoom 團隊" in prompt and "請評估並協商" in prompt:
        emit({"type":"result","result":json.dumps(dict(say="approved",choice=1))})
        sys.exit(0)
    if "AgentRoom 團隊" in prompt and "獨立提出" in prompt:
        emit({"type":"result","result":json.dumps(dict(say="plan",jobs=[dict(to="codex",task="inspect <b>literal</b>")]))})
        sys.exit(0)
    delta("Claude started")'''))
        (self.project / "release").touch()
        self.pid = self.api("projects", dict(host="local", path=str(self.project)))["project"]["id"]
        self.base = "projects/" + self.pid + "/"
        self.api("agents/refresh?pid=" + self.pid, {})
        self.request = dict(action="start", text="ANALYSIS_TEST",
                            expected_policy_revision=self.api(self.base+"messages")["policy"]["revision"],
                            team=dict(members=[member("claude", pm=True, work=False), member("codex")]))

    def snapshot(self):
        return self.api(self.base+"messages")

    def test_codex_pm_streamed_progress_is_not_a_vote(self):
        self.cli.write_text(self.cli.read_text().replace(
            'delta = {"threadId":thread, "itemId":"item"}', '''
            prompt = params["input"][0]["text"]
            for phase, text in [("commentary", 'pending'), ("final_answer", json.dumps(
                    dict(say="reviewed", choice=1) if "請評估並協商" in prompt else
                    dict(say="inspect", jobs=[dict(to="codex",task="inspect")])))]:
                emit({"method":"item/completed","params":{"threadId":thread,"item":{
                    "id":phase,"type":"agentMessage","phase":phase,"text":text}}})
            emit({"method":"turn/completed","params":{"threadId":thread,"turn":{"status":"completed"}}})
            break
            delta = {"threadId":thread, "itemId":"item"}'''))
        self.request["team"]["members"][1]["pm"] = True
        self.api(self.base+"team", self.request)
        t = self.until_idle()
        self.assertEqual(t["votes"], {"claude": 1, "codex": 1})
        self.assertFalse(any(e["kind"] == "retry" for e in t["events"]))
        self.assertEqual([e["text"] for e in t["events"] if e["kind"] == "vote"
                          and e["actor"] == "codex"], ["reviewed"])

    def until_idle(self):
        for _ in range(300):
            s = self.snapshot()
            if not s["runs"]:
                return s["teams"]["tasks"][-1]
            time.sleep(.08)
        self.fail("team still active")

    def rejected(self, body):
        with self.assertRaises(urllib.error.HTTPError) as err:
            self.api(self.base+"team", body)
        self.assertEqual(err.exception.code, 409)

    def test_review_reload_duplicate_and_reset(self):
        self.api(self.base+"team", self.request)
        task = self.until_idle()
        self.assertEqual(task["status"], "decision", task["events"])
        self.rejected(self.request)
        self.stop_service()
        self.start_service()
        self.assertEqual(self.snapshot()["teams"]["tasks"][-1], task)
        self.api("agents/refresh?pid=" + self.pid, {})
        choose = dict(action="choose", id=task["id"], choice=1, version=task["version"])
        self.api(self.base+"team", choose)
        self.rejected(choose)
        done = self.until_idle()
        self.assertEqual(done["status"], "done", done["events"])
        self.assertEqual(self.snapshot()["messages"][-1]["text"], "Codex started and finished")
        self.api(self.base+"reset", {})
        self.assertEqual(self.snapshot()["teams"]["tasks"], [])
        self.rejected(choose)

    def test_solo_blocks_an_implicit_handoff(self):
        for i, flags in enumerate(({}, {"allow_handoff": "true"}), 1):
            self.api(self.base+"send", dict(agent="claude", text="HANDOFF_LEGACY_TEST", **flags))
            msg = self.wait_done(self.pid, timeout=10)
            self.assertIn("@Hermes", msg["text"])
            self.assertFalse((self.project / "legacy-started").exists())
            self.assertEqual(len(self.snapshot()["messages"]), 2*i)

    def test_manual_writer_and_expiry_of_project_defaults(self):
        self.request["team"] = dict(term="project", members=[
            member("claude", job="SSH_APPROVAL_CHAIN", write=True, approval="interactive"),
            member("codex")])
        self.api(self.base+"team", self.request)
        for _ in range(200):
            state = self.snapshot()
            cards = [a for r in state["runs"] for a in r["approvals"] if a["status"] == "pending"]
            if cards:
                break
            time.sleep(.05)
        self.assertEqual(len(cards), 1, state)
        card = cards[0]
        self.assertEqual(card["agent"], "claude")
        self.api(self.base+"runs/{run_id}/approvals/{approval_id}".format(**card), dict(decision="allow_once"))
        task = self.until_idle()
        self.assertEqual(task["status"], "done", task["events"])
        self.assertEqual([e["actor"] for e in task["events"] if e["kind"] == "work"], ["claude"])
        self.assertEqual(self.snapshot()["messages"][-1]["approvals"][0]["status"], "allowed")
        self.api(self.base+"reset", {})
        book = self.snapshot()["teams"]
        self.assertFalse(book["tasks"])
        saved = book["defaults"]["members"]["claude"]
        self.assertNotIn("write", saved)
        self.assertNotIn("job", saved)
        self.api(self.base+"team", dict(action="forget"))
        self.assertFalse(self.snapshot()["teams"]["defaults"])

    def test_denied_tool_cannot_launch_the_next_worker(self):
        self.cli.write_text(self.cli.read_text().replace(
            'assert reply["behavior"] == ("deny" if "--resume" in sys.argv else "allow")',
            'assert reply["behavior"] == "deny"'))
        self.request["team"] = dict(members=[
            member("claude", job="SSH_APPROVAL_CHAIN", write=True, approval="interactive"),
            member("codex", job="review")])
        self.api(self.base+"team", self.request)
        for _ in range(200):
            state = self.snapshot()
            cards = [a for r in state["runs"] for a in r["approvals"] if a["status"] == "pending"]
            if cards:
                break
            time.sleep(.05)
        self.assertEqual(len(cards), 1, state)
        self.api(self.base+"runs/{run_id}/approvals/{approval_id}".format(**cards[0]), dict(decision="deny"))
        task = self.until_idle()
        self.assertEqual(task["status"], "decision")
        msgs = self.snapshot()["messages"]
        self.assertEqual(len(msgs), 2)
        self.assertIn("未取得核准", msgs[-1]["error"])
        self.assertEqual(self.api("activity")["events"][-1]["pid"], self.pid)  # It waits, so the person is told.
        self.api(self.base+"team", dict(action="skip", id=task["id"], version=task["version"]))
        self.assertEqual(self.until_idle()["status"], "done")
        self.assertEqual(self.snapshot()["messages"][-1]["agent"], "codex")

    def test_a_team_decision_was_announced_already_and_only_reminds(self):
        self.cli.write_text(self.cli.read_text().replace(
            'assert reply["behavior"] == ("deny" if "--resume" in sys.argv else "allow")', 'assert reply["behavior"] == "deny"'))
        self.request["team"] = dict(members=[member("claude", job="SSH_APPROVAL_CHAIN", write=True, approval="interactive"),
                                             member("codex", job="review")])
        self.api(self.base + "team", self.request)
        card = self.card()
        self.api(self.base + "runs/{run_id}/approvals/{approval_id}".format(**card), dict(decision="deny"))
        task = self.until_idle()
        self.assertEqual(task["status"], "decision")
        found, = self.api("activity")["waiting"]
        self.assertEqual((found["kind"], found["agent"], found["step"], found["said"]), ("team", "claude", 0, True))
        # Four hours later, also after a restart, it is the same question.
        self.stop_service()
        path = self.data / "rooms" / self.pid / "meetings.json"
        book = json.loads(path.read_text())
        for event in book["tasks"][-1]["events"]:
            event["ts"] -= 241 * 60_000
        path.write_text(json.dumps(book))
        self.start_service()
        later, = self.api("activity")["waiting"]
        self.assertEqual((later["step"], later["asked"]), (2, found["asked"] - 241 * 60_000))
        self.api(self.base + "team", dict(action="stop", id=task["id"], version=task["version"]))
        self.assertEqual(self.api("activity")["waiting"], [])

    def test_a_restart_keeps_the_team_and_repeats_nothing_by_itself(self):
        self.request["team"] = dict(members=[
            member("claude", job="SSH_APPROVAL_CHAIN", write=True, approval="interactive"),
            member("codex", job="review")])
        self.api(self.base+"team", self.request)
        first = self.card()
        self.stop_service()
        self.start_service()
        task = self.until_idle()
        self.assertEqual((task["status"], [i["actor"] for i in task.get("failed", [])]), ("decision", ["claude"]))
        self.assertFalse([m for m in self.snapshot()["messages"] if m["role"] == "agent" and not m.get("error")])
        self.api("agents/refresh?pid=" + self.pid, {})
        self.api(self.base+"team", dict(action="retry", id=task["id"], version=task["version"]))
        again = self.card()
        self.assertNotEqual(first["approval_id"], again["approval_id"])
        self.api(self.base+"runs/{run_id}/approvals/{approval_id}".format(**again), dict(decision="allow_once"))
        task = self.until_idle()
        self.assertEqual(task["status"], "done", task["events"])
        self.assertEqual([e["actor"] for e in task["events"] if e["kind"] == "work"], ["claude", "codex"])

    def card(self):
        for _ in range(200):
            cards = [a for r in self.snapshot()["runs"] for a in r["approvals"] if a["status"] == "pending"]
            if cards:
                return cards[0]
            time.sleep(.05)
        self.fail("no approval card")

    def act(self, action, **fields):
        task = self.snapshot()["teams"]["tasks"][-1]
        self.api(self.base+"team", dict(action=action, id=task["id"], version=task["version"], **fields))

    def writers(self):
        self.request["team"] = dict(members=[
            member("claude", job="SSH_APPROVAL_CHAIN", write=True, approval="interactive"),
            member("codex", job="review")])

    def test_a_stopped_team_can_switch_whether_it_asks(self):
        self.writers()
        self.api(self.base+"team", self.request)
        self.api(self.base+"runs/{run_id}/approvals/{approval_id}".format(**self.card()), dict(decision="deny"))
        self.assertEqual(self.until_idle()["status"], "decision")
        # The folder's own setting may change meanwhile. It neither blocks the team nor answers for it.
        policy = self.api(self.base+"approval-policy")
        self.api(self.base+"approval-policy", dict(mode="allow", confirmed=True, expected_revision=policy["revision"]))
        task = self.snapshot()["teams"]["tasks"][-1]
        for bad in (dict(mode="auto"), dict(mode="other", confirmed=True)):
            self.rejected(dict(bad, action="ask", id=task["id"], version=task["version"]))
        self.act("retry")
        self.api(self.base+"runs/{run_id}/approvals/{approval_id}".format(**self.card()), dict(decision="deny"))
        self.assertEqual(self.until_idle()["status"], "decision")
        self.act("ask", mode="auto", confirmed=True)
        self.assertEqual(self.until_idle()["status"], "decision")  # The switch alone starts nothing.
        self.act("retry")
        task = self.until_idle()
        self.assertEqual(task["status"], "done", task["events"])
        done = [m for m in self.snapshot()["messages"] if m["agent"] == "claude" and m.get("approvals")][-1]
        self.assertEqual([(a["status"], a["decision_source"]) for a in done["approvals"]], [("allowed", "project_policy")])
        # The next team starts by asking again.
        self.api(self.base+"team", dict(self.request, expected_policy_revision=self.snapshot()["policy"]["revision"]))
        self.assertEqual(self.card()["agent"], "claude")

    def test_asking_again_reaches_the_member_that_is_working(self):
        self.cli.write_text(self.cli.read_text().replace(
            'emit({"type":"control_request", "request_id":"step"',
            '[time.sleep(.05) for _ in iter(lambda: Path("hold").exists(), False)]\n            '
            'emit({"type":"control_request", "request_id":"step"'))
        self.writers()
        self.rejected(dict(self.request, ask="auto"))  # Not asking always needs one more yes.
        hold = self.project / "hold"
        hold.touch()
        self.api(self.base+"team", dict(self.request, ask="auto", confirmed=True))
        self.act("ask", mode="manual")
        hold.unlink()
        self.api(self.base+"runs/{run_id}/approvals/{approval_id}".format(**self.card()), dict(decision="allow_once"))
        task = self.until_idle()
        self.assertEqual(task["status"], "done", task["events"])
        self.api(self.base+"team", dict(self.request, ask="auto", confirmed=True))
        self.assertEqual(self.until_idle()["status"], "done")
        sources = [a["decision_source"] for m in self.snapshot()["messages"] for a in m.get("approvals", [])]
        self.assertEqual(sources, ["manual", "project_policy"])

    def test_reject_unknown_identity_or_writer(self):
        # Only the Mac that runs AgentRoom can turn asking off.
        req = urllib.request.Request(self.url+"/api/"+self.base+"team", headers={
            "X-AgentRoom-Token": self.token, "X-Forwarded-For": "192.0.2.1"},
            data=json.dumps(dict(self.request, ask="auto", confirmed=True)).encode())
        with self.assertRaises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(req, timeout=10)
        self.assertEqual(err.exception.code, 403)
        for key, value in (("key", "other"), ("write", True), ("pm", "yes")):
            test = json.loads(json.dumps(self.request))
            test["team"]["members"][0][key] = value
            self.rejected(test)
        self.assertFalse(self.snapshot()["messages"])

    @BROWSER
    def test_a_waiting_team_switches_beside_the_message_box(self):
        self.writers()
        self.api(self.base+"team", self.request)
        self.api(self.base+"runs/{run_id}/approvals/{approval_id}".format(**self.card()), dict(decision="deny"))
        self.assertEqual(self.until_idle()["status"], "decision")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport=dict(width=390, height=844), is_mobile=True)
            page.goto(self.url + "/?lang=zh-TW")
            loc = page.locator
            ask = loc("#approvalHint .ask")
            expect(ask).to_have_text("一律詢問", timeout=30000)
            ask.click()
            loc('#askMenu [data-ask="auto"]').click()
            expect(loc("#policyRisk")).to_contain_text("只限這次團隊任務")
            expect(loc("#policyWhere")).to_be_hidden()
            loc("#policyConfirm [value=enable]").click()
            expect(ask).to_have_text("自動")
            expect(loc(".tcard .tclip")).to_contain_text("有一項沒做完")  # Why it waits stays in sight.
            self.assertEqual(self.api(self.base+"approval-policy")["mode"], "manual")
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            for width in (320, 390):  # Three buttons, and the state is still readable.
                page.set_viewport_size(dict(width=width, height=844))
                self.assertTrue(loc("#teamBar > span").evaluate("e => e.scrollWidth <= e.clientWidth"))
            loc("#teamBar [data-quick=retry]").click()
            expect(loc(".tcard [data-status=done]")).to_be_visible(timeout=20000)
            expect(loc(".approval")).to_have_count(0)
            browser.close()

    @BROWSER
    def test_folder_shortcut_does_not_grant_team_edit_access(self):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport=dict(width=390, height=844), is_mobile=True)
            page.goto(self.url + "/?lang=zh-TW")
            loc = page.locator
            expect(loc("#pname")).to_have_text("demo", timeout=30000)
            loc('#switch [data-a="claude"]').click()
            loc("#approvalHint .ask").click()
            loc('#askMenu [data-ask="auto"]').click()
            loc("#policyConfirm [value=enable]").click()
            expect(loc("#approvalHint .ask")).to_contain_text("自動")
            loc("#modeBtn").click()
            loc(".team-toggle").click()
            for row in loc(".tm-person").all():
                row.locator("[name=joined]").set_checked(row.get_attribute("data-id") in ("claude", "codex"))
            expect(loc(".tmember [name=write]:checked")).to_have_count(0)
            loc("[data-action=save]").click()
            expect(loc("#approvalHint")).to_contain_text("大家只看不改")
            expect(loc("#approvalHint .ask")).to_have_count(0)
            loc("#teamBar [data-edit]").click()
            claude = loc(".tmember[data-id=claude]")
            claude.locator("[name=write]").check()
            claude.locator("[name=job]").fill("SSH_APPROVAL_CHAIN")
            expect(claude.locator("[name=write]")).not_to_be_checked()
            claude.locator("[name=write]").check()
            loc("[data-action=save]").click()
            expect(loc("#approvalHint")).to_contain_text("直接改原檔")
            expect(loc("#approvalHint .ask")).to_have_text("一律詢問")  # Not the folder's "自動".
            expect(loc("#modeBtn")).to_have_text("分工合作")
            loc("#input").fill("ANALYSIS_TEST")
            loc("#sendBtn").click()
            card = loc(".approval")
            expect(card).to_be_visible(timeout=20000)
            expect(loc("#approvalHint .ask")).to_have_text("一律詢問")
            self.assertEqual(self.api(self.base+"approval-policy")["mode"], "auto")
            card.locator('[data-decision="allow_once"]').click()
            expect(loc(".tcard [data-status=done]")).to_be_visible(timeout=20000)
            self.assertEqual(self.snapshot()["messages"][-1]["approvals"][0]["status"], "allowed")
            browser.close()

    @BROWSER
    def test_discussion_controls_follow_the_team_and_keep_limits(self):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport=dict(width=320, height=568), is_mobile=True)
            page.goto(self.url + "/?lang=zh-TW")
            loc = page.locator
            expect(loc("#pname")).to_have_text("demo", timeout=30000)
            loc("#modeBtn").click()
            loc(".team-toggle").click()
            for row in loc(".tm-person").all():
                row.locator("[name=joined]").set_checked(row.get_attribute("data-id") in ("claude", "codex"))
            loc(".tadvanced summary").click()
            toggle = loc(".tlimits-toggle")
            pm = loc(".tmanagers [data-id=claude] [name=pm]")
            other = loc(".tmanagers [data-id=codex] [name=pm]")
            expect(loc("[name=term]")).to_be_visible()
            expect(loc("[name=review]")).to_be_hidden()
            expect(loc("[name=rule]")).to_be_hidden()
            expect(loc("[name=budget]")).to_be_hidden()
            pm.check()
            expect(loc("[name=review]")).to_be_visible()
            expect(loc("[name=rounds]")).to_be_hidden()
            toggle.click()
            loc("[name=budget]").fill("6000")
            loc("[name=rounds]").fill("5")
            toggle.click()
            expect(toggle).to_contain_text("已自訂")
            other.check()
            expect(toggle).to_be_hidden()
            expect(loc("[name=budget]")).to_be_visible()
            expect(loc("[name=budget]")).to_have_value("6000")
            loc("[name=depth]").select_option("independent")
            expect(loc("[name=rounds]")).to_be_hidden()
            loc("[name=depth]").select_option("rounds")
            expect(loc("[name=rounds]")).to_have_value("5")
            other.uncheck()
            expect(loc("[name=budget]")).to_be_hidden()
            toggle.click()
            loc("[name=budget]").fill("999")
            toggle.click()
            loc("[data-action=save]").click()
            expect(loc("[name=budget]")).to_be_visible()
            loc("[name=budget]").fill("7500")
            loc("[data-action=manual]").click()
            loc("[data-action=save]").click()
            loc("#teamBar [data-edit]").click()
            loc(".tadvanced summary").click()
            expect(loc("[name=review]")).to_be_hidden()
            expect(loc("[name=budget]")).to_be_hidden()
            toggle.click()
            expect(loc("[name=budget]")).to_have_value("7500")
            expect(loc("[name=rounds]")).to_have_value("5")
            expect(loc(".tmember [name=write]:checked")).to_have_count(0)
            self.assertTrue(loc("#teamBody").evaluate("el=>el.scrollWidth<=el.clientWidth"))
            browser.close()

    @BROWSER
    def test_multiple_pm_names_clear_the_mode_menu_on_phones(self):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport=dict(width=390, height=844), is_mobile=True)
            page.goto(self.url + "/?lang=zh-TW")
            loc = page.locator
            expect(loc("#pname")).to_have_text("demo", timeout=30000)
            loc("#modeBtn").click()
            loc(".team-toggle").click()
            for row in loc(".tm-person").all():
                row.locator("[name=joined]").check()
            expect(loc("[data-action=manual]")).to_have_attribute("aria-pressed", "true")
            for pm in loc(".tmanagers [name=pm]").all():
                pm.check()
            loc(".tadvanced summary").click()
            loc("[name=structure]").select_option("lead")
            expect(loc("[name=rule]")).to_have_value("lead")
            loc("[name=lead]").select_option("claude")
            loc("[name=term]").select_option("chat")
            loc("[name=review]").select_option("always")
            loc("[data-action=save]").click()
            loc("#teamBar [data-edit]").click()
            expect(loc(".tadvanced")).not_to_have_attribute("open", "")
            expect(loc(".tadvanced summary small")).to_contain_text("本次對話")
            expect(loc("[name=lead]")).to_have_value("claude")
            expect(loc("[name=review]")).to_have_value("always")
            loc("[data-action=manual]").click()
            expect(loc("[name=pm]:checked")).to_have_count(0)
            loc(".tadvanced summary").click()
            expect(loc("[name=lead]")).to_be_hidden()
            expect(loc("[name=structure]")).to_be_hidden()
            loc("#teamBox [data-close]").click()
            loc("#input").fill("請大家分工檢查結帳流程。")
            expect(loc("#teamBar span")).to_contain_text("Claude")
            for width, height in ((320, 568), (390, 844)):
                page.set_viewport_size(dict(width=width, height=height))
                bar = loc("#teamBar").bounding_box()
                mode = loc("#modeBtn").bounding_box()
                self.assertLessEqual(bar["y"] + bar["height"], mode["y"])
                expect(loc("#modeBtn")).to_be_in_viewport(ratio=1)
                expect(loc("#sendBtn")).to_be_in_viewport(ratio=1)
            browser.close()

    @BROWSER
    def test_chat_journal(self):
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport=dict(width=1180, height=850))
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(self.url + "/?lang=zh-TW")
            loc = page.locator
            expect(loc("#pname")).to_have_text("demo", timeout=30000)
            loc("#modeBtn").click()
            expect(loc("#modeMenu [data-mode] b")).to_have_text(["一起討論", "分工合作", "各做一版"])
            loc(".team-toggle").click()
            expect(loc("#teamBox")).to_be_visible()
            for row in loc(".tm-person").all():
                row.locator("[name=joined]").set_checked(row.get_attribute("data-id") in ("claude", "codex"))
            loc(".tmanagers [data-id=claude] [name=pm]").check()
            expect(loc(".tadvanced [name=work]").first).to_be_hidden()
            loc(".tadvanced summary").click()
            expect(loc("[name=structure]")).to_be_hidden()
            expect(loc("[name=rule]")).to_be_visible()
            loc(".tm-detail[data-id=claude] [name=work]").uncheck()
            expect(loc(".tmember[data-id=claude] [name=write]")).to_be_disabled()
            loc("[name=term]").select_option("task")
            loc("[data-action=save]").click()
            loc("#input").fill("ANALYSIS_TEST")
            loc("#sendBtn").click()
            expect(loc(".tcard [data-status=decision]")).to_be_visible(timeout=20000)
            page.reload()
            loc(".tcard").click()
            expect(loc(".tdecision .tjobs span")).to_have_text("inspect <b>literal</b>")
            loc("[data-action=choose]").click()
            expect(loc(".tcard [data-status=done]")).to_be_visible(timeout=20000)
            page.reload()
            loc("#journalBtn").click()
            loc("#teamBody .tcard").click()
            expect(loc(".tentry[data-kind=decision]")).to_have_count(1)
            expect(loc(".tentry[data-kind=work]")).to_contain_text("Codex started and finished")
            loc("[data-jump=work]").click()
            expect(loc(".tentry[data-kind=work]")).to_be_focused()
            for width in (390, 320):
                page.set_viewport_size(dict(width=width, height=650))
                self.assertTrue(loc("#teamBody").evaluate("e => e.scrollWidth <= e.clientWidth + 1"))
            page.keyboard.press("Escape")
            expect(loc("#teamBox")).to_be_hidden()
            page.set_viewport_size(dict(width=1180, height=850))
            loc("#input").fill("@codex ANALYSIS_TEST @claude 整理 @未綁定")
            loc("#modeBtn").click()
            # With explicit @steps the main entry reviews the steps. The menu also offers team setup.
            loc("#modeMenu [data-team-settings]").click()
            expect(loc("[name=ignore]")).to_be_visible()
            expect(loc(".tmanagers [name=pm]:checked")).to_have_count(0)
            expect(loc(".tmember [name=job]").first).to_have_value("ANALYSIS_TEST")
            loc("[data-action=save]").click()
            expect(loc("#teamBox")).to_be_visible()
            self.assertEqual(errors, [])
            browser.close()

    def test_team_cannot_interleave_with_other_requests(self):
        self.api(self.base+"team", self.request)
        task = self.until_idle()
        for endpoint, body in (("reset", {}), ("send", dict(agent="claude", text="another"))):
            with self.assertRaises(urllib.error.HTTPError) as err:
                self.api(self.base+endpoint, body)
            self.assertEqual(err.exception.code, 409)
        self.api(self.base+"team", dict(action="stop", version=task["version"], id=task["id"]))
        self.assertEqual(self.until_idle()["status"], "stopped")
        self.api(self.base+"reset", {})
        self.assertFalse(self.snapshot()["messages"])

    def test_stop_works_from_an_outdated_screen_and_the_list_says_who_waits(self):
        waiting = lambda: self.api("projects")["projects"][0]["waiting"]
        self.assertIsNone(waiting())
        self.writers()
        self.api(self.base+"team", self.request)
        card = self.card()
        self.assertEqual(waiting(), "claude")
        self.api(self.base+"runs/{run_id}/approvals/{approval_id}".format(**card), dict(decision="deny"))
        task = self.until_idle()
        self.assertEqual(task["status"], "decision")
        self.assertEqual(waiting(), "claude")  # Nobody works, and the team still can't go on alone.
        old = dict(id=task["id"], version=task["version"] - 1)
        self.rejected(dict(old, action="retry"))
        self.api(self.base+"team", dict(old, action="stop"))
        self.assertEqual(self.until_idle()["status"], "stopped")
        self.assertIsNone(waiting())

    def test_budget_pause_and_revoke(self):
        self.request.update(text="ANALYSIS_TEST " * 500)
        self.request["team"].update(budget=1000, term="chat")
        self.api(self.base+"team", self.request)
        task = self.until_idle()
        self.assertEqual(task["status"], "paused")
        self.api(self.base+"team", dict(id=task["id"], action="revoke", actor="claude", version=task["version"]))
        self.assertEqual(self.until_idle()["status"], "stopped")
        self.assertFalse(self.snapshot()["teams"]["defaults"])


class RemoteTeam(RemoteService):
    def test_remote_team_binds_both_reader_and_writer_permissions(self):
        shutil.copyfile(self.cli, self.peer)
        (self.mini / "release").touch()
        catalog = self.api("agents?pid=" + self.pid)
        rev = catalog["group_revision"]
        editor = member("claude", job="SSH_APPROVAL_CHAIN", write=True, approval="ssh_interactive",
                        revision=rev, write_revision="stale")
        body = dict(action="start", text="ANALYSIS_TEST",
                    expected_policy_revision=self.api(self.base+"messages")["policy"]["revision"],
                    team=dict(members=[member("codex", job="read", revision=rev), editor]))
        self.refused(self.base+"team", body)
        self.assertFalse(self.api(self.base+"messages")["messages"])
        editor["write_revision"] = catalog["agents"]["claude"]["approval"]["remote_revision"]
        self.api(self.base+"team", body)
        card, = self.cards()
        self.assertEqual((card["agent"], card["remote_target"]), ("claude", self.target))
        self.decide(card, "allow_once")
        self.wait_done(self.pid)
        state = self.api(self.base+"messages")
        task = state["teams"]["tasks"][-1]
        self.assertEqual(task["status"], "done", task["events"])
        self.assertEqual([m["agent"] for m in state["messages"] if m.get("team_result")], ["codex", "claude"])
