"""A guess at what the person will type next, shown as grey text in an empty message box.

The reply is finished and on screen before anyone asks for a guess. The agent's own process stays
a moment longer to make it, so the guess reuses what the agent has already read and adds little to
the bill. Nothing it says here enters the conversation, and the next message never waits for it long.
"""
import json
import os
import select
import signal
import subprocess
import threading
import time

from stream_io import byte_lines

WAIT_SECONDS = 25
LEAVE_SECONDS = 3
LONGEST = 200  # characters. More than that is an essay, not a next step.
CODEX_ID = "next-prompt"
CODEX_ASK = ("Guess the one message this user will most likely send next. Reply with that message alone, in the "
             "user's own voice and language, no longer than a short sentence. Call no tools. "
             "When no next step is obvious, leave the reply empty.")


def claude_guess(event):
    """None: keep reading. A string ends it, and an empty one means that there is no guess."""
    kind = event.get("type")
    if kind == "prompt_suggestion":
        return event.get("suggestion") or ""
    # It began to work again, for example because a background command ended. This process may not act any more.
    return "" if kind in ("assistant", "user", "stream_event", "control_request") else None


def codex_guess(event):
    if event.get("id") == CODEX_ID and "method" not in event:
        result = event.get("result")
        return (result.get("text") if isinstance(result, dict) else None) or ""
    return "" if "id" in event and "method" in event else None


def codex_frame(thread, turn):
    return {"id": CODEX_ID, "method": "thread/sample", "params": {
        "threadId": thread, "expectedTurnId": turn, "prompt": CODEX_ASK, "effort": "low"}}


def tidy(text):
    if not isinstance(text, str):
        return ""
    text = " ".join(text.split())
    return text if len(text) <= LONGEST else ""


class Guess:
    """Owns the process after its reply. One thread runs collect(). Setting cancelled ends it early, and gone
    says when the process has left. It leaves by itself, so what it saved about the conversation is complete."""

    def __init__(self, proc, read, *, rest=b"", ask=None):
        self.proc, self.read = proc, read
        self.buffer = bytearray(rest)
        self.outgoing = (json.dumps(ask) + "\n").encode() if ask else b""
        self.cancelled = threading.Event()
        self.gone = threading.Event()

    def collect(self):
        try:
            return tidy(self.listen())
        except (OSError, ValueError, AttributeError):
            return ""  # No guess is never worth an error message.
        finally:
            self.leave()

    def listen(self):
        out, err, inp = (s.fileno() for s in (self.proc.stdout, self.proc.stderr, self.proc.stdin))
        poller = select.poll()
        for fd in (out, err):
            os.set_blocking(fd, False)
            poller.register(fd, select.POLLIN)
        if self.outgoing:
            os.set_blocking(inp, False)
            poller.register(inp, select.POLLOUT)
        deadline = time.monotonic() + WAIT_SECONDS
        while not self.cancelled.is_set() and time.monotonic() < deadline:
            for fd, _ in poller.poll(100):
                if fd == inp:
                    self.outgoing = self.outgoing[os.write(inp, self.outgoing):]
                    if not self.outgoing:
                        poller.unregister(inp)
                    continue
                chunk = os.read(fd, 65536)
                if not chunk:
                    poller.unregister(fd)
                    if fd == out:
                        return ""
                if fd == err:
                    continue
                for line in byte_lines(self.buffer, chunk):
                    event = json.loads(line) if line.strip() else None
                    found = self.read(event) if isinstance(event, dict) else None
                    if found is not None:
                        return found
        return ""

    def leave(self):
        proc = self.proc
        try:
            proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=LEAVE_SECONDS)
        except subprocess.TimeoutExpired:
            # Only one that hangs. What it started for the person, such as a local site, keeps running.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
        proc.wait()
        for stream in (proc.stdout, proc.stderr):
            stream.close()
        self.gone.set()
