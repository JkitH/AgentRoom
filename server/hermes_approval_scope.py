"""Executed by the selected Hermes Python, only for this gateway process.

Hermes 0.18.2's approval.respond pops the oldest request, even if the request
the user saw already timed out. Bind each decision to the actual waiting entry.
Never fall back to responding by queue position on an incompatible version.
"""
import os
from pathlib import Path
import sys
import uuid


def native_pythons(binary):
    executable = Path(binary).resolve()
    return [executable.with_name("python"), executable.parent.parent / ".venv/bin/python",
            executable.parent.parent / "venv/bin/python"]


def install(server, approval):
    original = getattr(approval, "_await_gateway_decision", None)
    if not (callable(original) and hasattr(approval, "_gateway_queues")
            and hasattr(approval, "_lock") and hasattr(server, "_sessions")
            and all(callable(getattr(server, name, None)) for name in ("method", "_emit", "_ok"))):
        return  # Plain chat still works. Untagged requests fail closed in the driver.

    pending = {}

    def wait(session_key, notify_cb, approval_data, **kwargs):
        token = uuid.uuid4().hex
        sid = None

        def notify(data):
            nonlocal sid
            # One session per gateway. Preserve the native notification path,
            # including redaction and the gateway's choice restrictions.
            matches = [key for key, session in list(server._sessions.items())
                       if session.get("session_key") == session_key]
            if len(matches) != 1 or data is not approval_data:
                raise ValueError("Unknown Hermes approval session")
            sid = matches[0]
            with approval._lock:
                pending[token] = (sid, session_key, data)
            notify_cb(dict(data, agentroom_id=token))

        try:
            return original(session_key, notify, approval_data, **kwargs)
        finally:
            with approval._lock:
                expired = pending.pop(token, None)
            if expired:
                server._emit("agentroom.approval.expired", sid, {"agentroom_id": token})

    @server.method("agentroom.approval.respond")
    def respond(rid, params):
        token, choice = params.get("agentroom_id"), params.get("choice")
        resolved = 0
        with approval._lock:
            bound = pending.get(token)
            if bound and bound[0] == params.get("session_id") and choice in ("once", "deny"):
                sid, key, data = bound
                queue = approval._gateway_queues.get(key, [])
                # Same lock and wakeup as resolve_gateway_approval, but remove
                # only the matching object, including when commands are identical.
                for index, entry in enumerate(queue):
                    if entry.data is data and not entry.event.is_set() and entry.result is None:
                        queue.pop(index)
                        if not queue:
                            approval._gateway_queues.pop(key, None)
                        del pending[token]
                        entry.result = choice
                        entry.event.set()
                        resolved = 1
                        break
        return server._ok(rid, {"resolved": resolved, "agentroom_id": token})

    approval._await_gateway_decision = wait
    return True


if __name__ == "__main__":
    os.environ.pop("HERMES_YOLO_MODE", None)
    from tui_gateway import entry
    from tools import approval
    ready = install(entry.server, approval)
    if sys.argv[1:] in (["--probe"], ["--require-approval"]):
        if not ready:
            sys.exit("Incompatible Hermes approval gateway")
        if sys.argv.pop() == "--probe":
            print("agentroom-approvals-v1", file=sys.__stdout__)
            sys.exit(0)
    entry.main()
