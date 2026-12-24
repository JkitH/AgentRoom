"""Editable part of a single, ordered request. No process or approval is stored in a plan.

The service owns the lock and re-resolves every route before use. Completed steps
never move, so a step number stays stable for the lifetime of a scoped note.
"""
from __future__ import annotations

import uuid

from agent_capabilities import AGENTS


def view(step):
    return {k: step[k] for k in ("agent", "instance", "mention", "name", "text", "readonly")} | {
        "recipient": step["expected_recipient"]}


def single_step(turn):
    return dict(agent=turn.agent, name=turn.identity.get("instance_name") or AGENTS[turn.agent]["name"],
                instance=turn.identity.get("instance", ""), mention="", context="", text=turn.user_msg["text"],
                expected_recipient=turn.nickname_key or turn.agent, readonly=turn.parallel,
                expected_approval="readonly" if turn.parallel else turn.approval()["mode"],
                expected_remote_revision=turn.approval().get("remote_revision"))


def retarget(old, order):
    """Keep the job and its access, replacing only the recipient and approval expectations."""
    target = order["step"]
    new = dict(old, **{k: target[k] for k in ("agent", "instance", "mention", "expected_recipient",
                                              "expected_approval", "expected_remote_revision", "name")})
    if old["readonly"] and not target["readonly"]:
        new.update(expected_approval="readonly", expected_remote_revision=order.get("readonly_revision"))
    if not old["readonly"] and target["readonly"]:
        raise ValueError("這一步需要可以改檔案的夥伴，請重新選擇。")
    return new


class WaitingStep:
    """A paused assignment with no process, session or resolved recipient yet."""
    assisting = custom = correction = controlled = False
    live_text = ""

    def __init__(self, previous, reply=None, *, queued=None):
        self.task, self.project, self.pid = previous.task, previous.project, previous.pid
        if queued:
            # A queued request may outlive its original recipient's login.
            # No route is needed until the user chooses where to send it.
            self.user_msg, self.english_replies = queued["message"], queued["english"]
            self.steps, self.step, self.results = [queued["step"]], 0, []
        else:
            self.user_msg, self.english_replies = previous.user_msg, previous.english_replies
            self.steps, self.step = self.task.plan.steps, previous.step + 1
            self.results = [*previous.results, (self.steps[previous.step]["name"], reply)]
        self.run_id = uuid.uuid4().hex[:16]
        step = self.steps[self.step]
        self.agent, self.nickname_key, self.parallel = step["agent"], step["expected_recipient"], step["readonly"]
        self.identity = dict(instance_name=step["name"], instance=step["instance"])

    def snapshot(self):
        return dict(self.identity, agent=self.agent, recipient=self.nickname_key, readonly=self.parallel,
                    run_id=self.run_id, request_id=self.user_msg["id"], live=self.task.snapshot(),
                    text="", approvals=[], switching=False, stopping=False, assisting=False,
                    step=dict(index=self.step, count=len(self.steps), text=self.steps[self.step]["text"],
                              readonly=self.parallel))


class Plan:
    def __init__(self, first):
        self.revision = 0
        self.steps = first.steps or [single_step(first)]
        self.index = 0
        self.request = first.user_msg
        self.notes = []
        self.exhausted = set()
        self.fallback = None
        self.blocked = None
        self.reason = ""

    def snapshot(self):
        return dict(revision=self.revision, index=self.index, steps=list(map(view, self.steps)),
                    fallback=view(self.fallback["step"]) if self.fallback else None,
                    blocked=self.blocked, reason=self.reason, exhausted=sorted(self.exhausted),
                    notes=[dict(n) for n in self.notes])

    def check(self, body):
        rev = body.get("revision")
        if type(rev) is not int or rev != self.revision:
            raise ValueError("分工已變更，請確認新的步驟再送出。")

    def indices(self, index, remaining):
        if type(index) is not int or not self.index <= index < len(self.steps) or type(remaining) is not bool:
            raise ValueError("請選擇尚未完成的步驟。")
        key = self.steps[index]["expected_recipient"]
        return [i for i in range(index, len(self.steps))
                if i == index or (remaining and self.steps[i]["expected_recipient"] == key)]

    def apply(self, turn, steps, message):
        self.steps = steps
        if len(steps) > 1:
            turn.steps = steps
        message.update(plan_id=self.request["id"], plan=list(map(view, steps)))
        self.revision += 1

    def remember(self, message, pending=False, position=None):
        if not (message["text"] or message.get("files")):
            return
        # A takeover is recorded after the old process exits. Stashed messages
        # may have arrived in between and must retain precedence.
        self.notes.insert(len(self.notes) if position is None else position,
                          dict(id=message["id"], text=message["text"], scope=message.get("scope", "all"),
                               files=message.get("files", []), pending=pending, index=self.index))
        self.revision += 1

    def inputs(self, index):
        files = list(self.request.get("files", [])) + self.steps[index].get("files", [])
        for note in self.notes:
            if note["scope"] == "all" or note["index"] == index:
                files.extend(note["files"])
        return files

    def move(self, index):
        if self.index != index:
            self.index = index
            self.notes = [n for n in self.notes if n["scope"] == "all"]
            for note in self.notes:
                note["pending"] = True
            self.revision += 1

    def prepare(self, turn):
        """Attach applicable instructions explicitly, even if old chat history was truncated."""
        self.move(turn.step)
        self.blocked, self.reason = None, ""
        turn.files = self.inputs(turn.step)
        lines = []
        for note in self.notes:
            note["pending"] = False
            label = "只限這一步" if note["scope"] == "step" else "這一步與後續"
            lines.append("（" + label + "）" + (note["text"] or "請看附件。"))
        if lines:
            turn.text += "\n\n【使用者補充，最新指示優先】\n" + "\n".join(lines)

    def block(self, kind, reason):
        self.blocked, self.reason = kind, reason
        self.revision += 1
