"""Nonblocking JSONL transport for duplex approval protocols."""
from collections import deque
import json
import os
import select
import signal
import subprocess
import time

from stream_io import byte_lines


class ProtocolError(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise ProtocolError(message)


def probe(argv, env, frame):
    """Return the matching initialize result without opening a session or sending a prompt."""
    try:
        proc = subprocess.Popen(argv, env=env, cwd=env.get("HOME"), start_new_session=True,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return None
    # Closing stdin with the initial request can make the CLI exit before replying.
    try:
        proc.stdin.write((json.dumps(frame) + "\n").encode())
        proc.stdin.flush()
        deadline = time.monotonic() + 8
        buf = bytearray()
        while len(buf) < 1024 * 1024:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([proc.stdout], [], [], remaining)[0]:
                break
            data = os.read(proc.stdout.fileno(), 65536)
            if not data:
                break
            buf.extend(data)
            while b"\n" in buf:
                line, _, buf = buf.partition(b"\n")
                reply = json.loads(line)
                if (isinstance(reply, dict) and type(reply.get("id")) is type(frame["id"])
                        and reply["id"] == frame["id"]):
                    if ("error" in reply or "method" in reply or not isinstance(reply.get("result"), dict)
                            or ("jsonrpc" in frame and reply.get("jsonrpc") != frame["jsonrpc"])):
                        return None
                    return reply["result"]
    except (OSError, ValueError, RecursionError):
        pass
    finally:
        proc.stdout.close()
        try:
            proc.stdin.close()
            proc.wait(timeout=1)
        except (OSError, subprocess.TimeoutExpired):
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
    return None


class Channel:
    def __init__(self, proc, inbox, acc):
        self.proc, self.inbox, self.acc = proc, inbox, acc
        self.finished = self.interrupting = False
        self.outgoing = deque()
        self.partial = False
        self.linger = None

    def enqueue(self, frame, rid=None):
        self.outgoing.append((rid, memoryview((json.dumps(frame, ensure_ascii=False) + "\n").encode())))

    def write(self):
        with self.inbox.lock:
            if self.inbox.closed and not self.interrupting:
                return
            rid, data = self.outgoing[0]
            try:
                n = os.write(self.proc.stdin.fileno(), data[:65536])
            except BlockingIOError:
                return
            self.partial = n < len(data)
            if self.partial:
                self.outgoing[0] = rid, data[n:]
            else:
                self.outgoing.popleft()
                if rid is not None:
                    self.delivered(rid)


def drive(channel, name, limit, stopped, stderr_tail):
    proc, inbox, acc = channel.proc, channel.inbox, channel.acc
    out, err, inp = (s.fileno() for s in (proc.stdout, proc.stderr, proc.stdin))
    buffers = {out: bytearray(), err: bytearray()}
    poller = select.poll()
    for fd in (out, err, inp):
        os.set_blocking(fd, False)
        poller.register(fd, select.POLLIN)
    deadline = time.monotonic() + limit
    try:
        while not channel.finished:
            if stopped() and not channel.interrupting:
                if not channel.interrupt():
                    break
                deadline = time.monotonic() + 2
            if deadline and time.monotonic() >= deadline:
                raise ProtocolError(f"{name} 未在期限內回應")
            if not channel.interrupting:
                channel.queue_decisions()
            poller.modify(inp, select.POLLOUT if channel.outgoing else select.POLLIN)
            events = poller.poll(80)
            stdout_ready = any(fd == out for fd, _ in events)
            if not stdout_ready and proc.poll() is not None:
                raise ProtocolError(f"{name} 在回合完成前退出")
            for fd, flags in sorted(events, key=lambda event: event[0] == inp):
                if channel.finished:
                    break
                if fd == inp:
                    # Drain pending native withdrawals before sending a decision.
                    if stdout_ready and not channel.interrupting and (
                            flags & (select.POLLERR | select.POLLHUP)
                            or (channel.outgoing and channel.outgoing[0][0] is not None)):
                        continue
                    require(not flags & (select.POLLERR | select.POLLHUP), f"{name} 核准通道中斷")
                    if channel.outgoing:
                        channel.write()
                else:
                    chunk = os.read(fd, 65536)
                    for line in byte_lines(buffers[fd], chunk):
                        if fd == out:
                            channel.receive(json.loads(line))
                        else:
                            stderr_tail.append(line.decode("utf-8", "replace").rstrip())
                            del stderr_tail[:-20]
                    if channel.turn and not channel.interrupting:
                        deadline = None
                    if not chunk:
                        poller.unregister(fd)
                        require(fd != out or channel.finished, f"{name} 在回合完成前中斷")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        if not stopped():
            acc.error = str(exc) if isinstance(exc, ProtocolError) else f"{name} 核准通道收到無效資料或傳送失敗"
    finally:
        inbox.close("cancelled" if stopped() else "expired")
        if channel.linger and channel.finished and acc.completed and not (acc.error or channel.outgoing or stopped()):
            channel.linger(proc, bytes(buffers[out]), channel.thread, channel.turn)
        else:
            end(channel, stopped)


def end(channel, stopped):
    proc, acc = channel.proc, channel.acc
    proc.stdin.close()
    try:
        if channel.finished:
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        # The group can outlive a crashed or interrupted server.
        if not channel.finished or stopped() or acc.error or proc.poll() != 0:
            os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError:
        proc.kill()
    proc.stdout.close()
    proc.stderr.close()
    proc.wait()
