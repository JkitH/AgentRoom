"""Local Codex App Server fixture. Only fixture-owned files are mutated after a wire reply."""
import json
from pathlib import Path
import subprocess
import sys
import time


def run(initialize):
    def send(frame):
        print(json.dumps(frame), flush=True)

    def read():
        return json.loads(sys.stdin.readline())

    def result(req, payload):
        send({"id": req["id"], "result": payload})

    def event(method, **params):
        send({"method": method, "params": dict(threadId=thread, turnId=turn, **params)})

    def approval(rid, action, item="shared", **fields):
        send({"id": rid, "method": f"item/{action}/requestApproval",
              "params": dict(threadId=thread, turnId=turn, itemId=item, **fields)})

    def respond(rid, expected):
        response = read()
        assert response == {"id": rid, "result": expected}, response
        event("serverRequest/resolved", requestId=rid)

    cwd = Path.cwd()
    modefile = cwd / "d2-mode"
    mode = modefile.read_text() if modefile.exists() else "chat"
    if mode == "init_failure":
        send({"id": initialize["id"], "error": {"code": -1, "message": "incompatible"}})
        return
    result(initialize, {})
    assert read()["method"] == "initialized"
    req = read()
    route, p = req["method"], req["params"]
    assert route in ("thread/start", "thread/resume")
    assert (p["approvalPolicy"], p["approvalsReviewer"], p["sandbox"]) == ("on-request", "user", "workspace-write")
    thread = "01234567-1234-4321-abc0-123456789abc"
    if route == "thread/resume":
        assert p["threadId"] == thread
    result(req, {"thread": {"id": thread}, "approvalPolicy": "on-request", "approvalsReviewer": "user",
                 "cwd": str(cwd), "model": p.get("model", "fixture"), "sandbox": {"type": "workspaceWrite", "networkAccess": False}})
    req = read()
    assert req["method"] == "turn/start" and req["params"]["threadId"] == thread
    prompt = req["params"]["input"][0]["text"]
    turn = "turn-one"
    Path(sys.argv[0]).with_suffix(".turn-args").write_text(json.dumps({"method": route, "thread": p, "turn": req["params"]}))
    if mode == "early":
        event("turn/started", turn={"id": turn})
        approval("early-1", "commandExecution", item="pending", command="touch early", cwd=str(cwd))
    result(req, {"turn": {"id": turn}})
    event("turn/started", turn={"id": turn})
    status = "completed"
    if mode == "quota":
        event("turn/completed", turn={"status": "failed", "id": turn,
              "error": {"codexErrorInfo": "usageLimitExceeded", "message": "Usage limit reached"}})
        return
    def heard(iid, text, **fields):
        # The model has this message now. Accepting a turn/steer does not mean that yet.
        for state in ("started", "completed"):
            event("item/" + state, item={"type": "userMessage", "id": iid,
                                          "content": [{"type": "text", "text": text}], **fields})
    if mode in ("steer-read", "steer-missed", "steer-stopped"):
        heard("u1", prompt)
        event("item/agentMessage/delta", itemId="msg", delta="working")
        correction = read()
        assert correction["method"] == "turn/steer"
        said = correction["params"]["input"][0]["text"]
        result(correction, {"turnId": turn})
        if mode == "steer-read":
            heard("u2", said, clientId=correction["params"]["clientUserMessageId"])
        modefile.write_text("chat")
        event("item/agentMessage/delta", itemId="msg", delta=" and finished")
        mode = "stop-now" if mode == "steer-stopped" else mode
    if mode == "steer":
        event("item/agentMessage/delta", itemId="msg", delta="working")
        correction = read()
        assert correction["method"] == "turn/steer"
        params = correction["params"]
        assert (params["threadId"], params["expectedTurnId"]) == (thread, turn)
        result(correction, {"turnId": turn})
        event("item/agentMessage/delta", itemId="msg", delta=params["input"][0]["text"])
    if mode in ("final_mention", "progress_mention", "progress_only"):
        mention = "@Claude\nPlease check the report."
        progress = "Working now." if mode == "final_mention" else mention
        parts = [("commentary", progress)]
        if mode != "progress_only":
            parts.append(("final_answer", mention if mode == "final_mention" else "Done."))
        for phase, text in parts:
            event("item/started", item={"type": "agentMessage", "id": phase, "phase": phase, "text": ""})
            event("item/agentMessage/delta", itemId=phase, delta=text)
            event("item/completed", item={"type": "agentMessage", "id": phase, "phase": phase, "text": text})
    if mode == "malformed":
        approval(1, "commandExecution", command="echo ok", cwd=str(cwd))
        respond(1, {"decision": "accept"})
        event("item/started", item={"id": "next", "type": "commandExecution", "command": "echo cached", "cwd": str(cwd)})
        approval(2, "commandExecution", item="next", command=[], cwd=False)
        if read()["result"]["decision"] == "accept":
            (cwd / "unexpected-accept").touch()
    if mode == "patch_update":
        def patch(name):
            return [{"kind": {"type": "add"}, "path": name, "diff": "+" + name}]

        event("item/started", item={"type": "fileChange", "id": "patch", "changes": patch("initial")})
        event("item/fileChange/patchUpdated", itemId="patch", changes=patch("before"))
        approval(7, "fileChange", item="patch", reason="updated diff")
        while not (cwd / "release").exists():
            time.sleep(.02)
        event("item/fileChange/patchUpdated", itemId="patch", changes=patch("after"))
        respond(7, {"decision": "accept"})
        (cwd / "after").touch(exist_ok=False)
        event("item/completed", item={"type": "fileChange", "id": "patch", "changes": patch("after"), "status": "completed"})
    if mode == "shared_result":
        approval(1, "commandExecution", command="echo denied", cwd=str(cwd), approvalId="child")
        respond(1, {"decision": "decline"})
        approval(2, "commandExecution", command="echo ok", cwd=str(cwd))
        respond(2, {"decision": "accept"})
        event("item/completed", item={"id": "shared", "type": "commandExecution", "status": "completed",
                                      "command": "echo ok", "exitCode": 0})
    if mode == "orphan":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(8)"])
        (cwd / "child.pid").write_text(str(child.pid))
        sys.exit(12)
    if mode == "chat":
        if "SSH_APPROVAL_CHAIN" in prompt:
            approval(1, "commandExecution", command="pwd", cwd=str(cwd))
            respond(1, {"decision": "accept"})
        event("item/started", item={"type": "commandExecution", "id": "tool", "command": "pwd"})
        text = "continued" if route == "thread/resume" else str(cwd)
        if "RELAY_TEST" in prompt:
            text = "@Claude\nRELAY_TEST keep reviewing"
        if "【Claude 委派給 Codex 的工作】" in prompt:
            assert "check the fixture" in prompt
            text = "Codex verified the fixture in " + str(cwd)
            if "FAIL_CODEX" in prompt:
                status = "failed"
        event("item/agentMessage/delta", itemId="msg", delta=text)
        event("item/completed", item={"type": "agentMessage", "id": "msg", "text": text})
    if mode == "mixed":
        approval(1, "commandExecution", command="touch first", cwd=str(cwd), approvalId="a")
        approval("2", "commandExecution", command="touch withdrawn", cwd=str(cwd), approvalId="b")
        event("serverRequest/resolved", requestId="2")
        respond(1, {"decision": "accept"})
        (cwd / "first").touch(exist_ok=False)
        approval(3, "commandExecution", command="touch second", cwd=str(cwd))
        respond(3, {"decision": "accept"})
        (cwd / "second").touch(exist_ok=False)
        approval(4, "commandExecution", cwd=str(cwd), networkApprovalContext={"host": "localhost", "protocol": "http", "port": 8080})
        respond(4, {"decision": "decline"})
        profile = {"fileSystem": {"read": [str(cwd / "notes")], "write": [str(cwd / "output")]}}
        approval(5, "permissions", cwd=str(cwd), permissions=profile)
        respond(5, {"permissions": profile, "scope": "turn"})
    if mode in ("cards", "patch"):
        changes = [{"kind": {"type": "add"}, "path": str(cwd / name), "diff": "+<p>測試 & demo</p>"}
                   for name in ("report", "other")]
        event("item/started", item={"type":"fileChange", "id":"patch", "changes":changes})
        approval(7, "fileChange", item="patch", reason="fixture diff")
        respond(7, {"decision": "decline"})
        event("item/completed", item={"type":"fileChange", "id":"patch", "changes":changes, "status":"declined"})
        if mode == "cards":
            approval(8, "permissions", cwd=str(cwd), permissions={"network":{"enabled":True}}, reason="localhost")
            respond(8, {"permissions": {}, "scope":"turn"})
            approval(9, "commandExecution", cwd=str(cwd), networkApprovalContext={"host":"localhost","protocol":"http","port":8000})
            respond(9, {"decision":"decline"})
            approval(10, "commandExecution", cwd=str(cwd), command="echo " + "long-preview-" * 35 + "end")
            respond(10, {"decision":"decline"})
    if mode == "early":
        respond("early-1", {"decision": "decline"})
        approval("late", "commandExecution", item="y", command="touch never", cwd=str(cwd))
        event("item/completed", item={"type":"commandExecution", "id":"y", "command":"touch never", "status":"declined"})
        send({"id":"question", "method":"item/tool/requestUserInput",
              "params":{"threadId":thread, "turnId":turn, "itemId":"q", "questions":[]}})
        reply = read()
        assert reply["id"] == "question" and reply["error"]["code"] == -32601
    if mode == "single":
        approval(1, "commandExecution", command="touch first", cwd=str(cwd))
        reply = read()
        assert reply["id"] == 1
        if reply["result"] == {"decision":"accept"}:
            (cwd / "first").touch(exist_ok=False)
        else:
            assert reply["result"] == {"decision":"decline"}
    if mode == "work":
        # What it did, as its tools report it. Nothing is run.
        for n, given in enumerate(json.loads((cwd / "d2-items").read_text())):
            item = {"id": f"did-{n}", "status": "completed", **given}
            event("item/started", item=dict(item, status="inProgress"))
            event("item/completed", item=item)
        while (cwd / "d2-hold").exists() and not (cwd / "release").exists():
            time.sleep(.01)
        event("item/completed", item={"id": "said", "type": "agentMessage", "text": "finished"})
    if mode == "asks":
        # One request a line. Nothing here is ever run, only the answers are kept.
        answers = []
        for n, command in enumerate((cwd / "d2-asks").read_text().splitlines(), 1):
            approval(n, "commandExecution", item=f"ask-{n}", command=command, cwd=str(cwd))
            answers.append(read()["result"]["decision"])
            event("serverRequest/resolved", requestId=n)
        (cwd / "d2-answers").write_text("\n".join(answers))
        event("item/completed", item={"id": "said", "type": "agentMessage", "text": "finished"})
    if mode == "exit":
        approval(1, "commandExecution", command="touch never", cwd=str(cwd))
        while not (cwd / "release").exists():
            time.sleep(.02)
        return
    if mode == "wrong_turn":
        send({"id": 1, "method": "item/commandExecution/requestApproval",
              "params": {"threadId": thread, "turnId": "stale", "itemId": "x","command":"touch never","cwd":str(cwd)}})
        read()
        return
    if mode in ("stop", "stop-now") or "WAIT_FOR_STOP" in prompt:
        if mode == "stop":
            approval(1, "commandExecution", command="touch never", cwd=str(cwd))
        req = read()
        assert req["method"] == "turn/interrupt" and req["params"] == {"threadId":thread,"turnId":turn}
        (cwd / "interrupted").touch()
        result(req, {})
        status = "interrupted"
    event("turn/completed", turn={"status": status, "id": turn})
    line = sys.stdin.readline()
    if line:
        # The one thing asked after a reply: a guess at the next message.
        req = json.loads(line)
        assert (req["method"], req["params"]["threadId"], req["params"]["expectedTurnId"]) == ("thread/sample", thread, turn)
        guess = cwd / "d2-guess"
        if guess.exists():
            result(req, {"responseId": "r", "sourceTurnId": turn, "text": guess.read_text()})
        else:
            send({"id": req["id"], "error": {"code": -32601, "message": "unknown method"}})
        assert not sys.stdin.readline()
