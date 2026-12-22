"""Versioned, per-run SSH frames. Installed on both ends of the restricted gate."""
import json
import os
import select
import time

VERSION = 2
MAX_FRAME = 16 * 1024 * 1024
PING_SECONDS = 5
LEASE_SECONDS = 45
DECISION_SECONDS = 15 * 60
FOLDER_REFUSED = 4  # The gate's exit code when it refuses the project folder, before it sends anything.


class ProtocolError(ValueError):
    pass


def require(condition):
    if not condition:
        raise ProtocolError("SSH 核准通道收到無效或過期的訊息")


def _fields(pairs):
    result = dict(pairs)
    require(len(pairs) == len(result))
    return result


class Link:
    """A sequence in each direction prevents duplicate or out-of-order delivery."""

    def __init__(self, reader, writer, run_id, channel):
        self.reader, self.writer = reader, writer
        os.set_blocking(reader, False)
        os.set_blocking(writer, False)
        self.identity = [VERSION, run_id, channel]
        self.sent = self.received = 0
        self.started = False
        self.buffer = bytearray()
        self.last_in = self.last_out = time.monotonic()

    def send(self, kind, **fields):
        self.started = self.started or kind == "start"  # Set first: a failed write may still have arrived.
        self.sent += 1
        packet = [*self.identity, self.sent, kind, fields]
        buf = memoryview((json.dumps(packet, ensure_ascii=False, allow_nan=False) + "\n").encode())
        require(len(buf) <= MAX_FRAME)
        if kind == "decision":
            # The caller holds the room lock. Stay below POSIX PIPE_BUF and
            # abort the run on backpressure instead of waiting under that lock.
            require(len(buf) <= 512 and os.write(self.writer, buf) == len(buf))
            self.last_out = time.monotonic()
            return
        deadline = time.monotonic() + LEASE_SECONDS
        while buf:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([], [self.writer], [], remaining)[1]:
                raise TimeoutError
            try:
                buf = buf[os.write(self.writer, buf[:65536]):]
            except BlockingIOError:
                continue
        self.last_out = time.monotonic()

    def poll(self, timeout=0):
        """Return one complete packet or None. An EOF never commits a partial line."""
        if b"\n" not in self.buffer:
            if not select.select([self.reader], [], [], timeout)[0]:
                return None
            chunk = os.read(self.reader, 65536)
            if not chunk:
                raise EOFError
            self.buffer.extend(chunk)
        end = self.buffer.find(b"\n")
        require((end if end >= 0 else len(self.buffer)) < MAX_FRAME)
        if end < 0:
            return None
        packet = json.loads(self.buffer[:end].decode("utf-8"), object_pairs_hook=_fields)
        del self.buffer[:end+1]
        self.received += 1
        require(isinstance(packet, list) and len(packet) == 6 and type(packet[0]) is int
                and packet[:3] == self.identity and type(packet[3]) is int and packet[3] == self.received
                and isinstance(packet[4], str) and isinstance(packet[5], dict))
        self.last_in = time.monotonic()
        return packet[4], packet[5]

    def heartbeat(self):
        now = time.monotonic()
        if now - self.last_in >= LEASE_SECONDS:
            raise TimeoutError
        if now - self.last_out >= PING_SECONDS:
            self.send("ping")
