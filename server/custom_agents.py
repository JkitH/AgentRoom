"""Configuration and stdout protocols for local, single-turn CLIs."""
import codecs
from collections import Counter
import json
import os
import re
import selectors
import signal
import time

from agent_capabilities import AGENTS


def registry(entries):
    agents, errors = {}, []
    if not isinstance(entries, list):
        return {}, ["custom_agents 必須是陣列。"]
    ids = Counter(item["id"].casefold() for item in entries if isinstance(item, dict)
                  and isinstance(item.get("id"), str))
    for index, item in enumerate(entries):
        key = item.get("id") if isinstance(item, dict) else None
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", key):
            reason = "id 需以英數字開頭，並僅使用英數字、點、底線或連字號"
        elif key.casefold() in AGENTS:
            reason = "id 已由內建 agent 使用"
        elif ids[key.casefold()] > 1:
            reason = "id 重複"
        elif any(not isinstance(item.get(k), str) or not item[k].strip() or "\0" in item[k]
                 for k in ("command", "name")):
            reason = "name 和 command 必須是非空字串"
        elif not isinstance(item.get("args"), list) or not all(isinstance(s, str) and "\0" not in s for s in item["args"]):
            reason = "args 必須是字串陣列"
        elif item.get("output") not in ("text", "jsonl"):
            reason = "output 必須是 text 或 jsonl"
        else:
            agents[key] = item
            continue
        errors.append(f"custom_agents[{index}]（{key!r}）：{reason}")
    return agents, errors


def _event(line, number, acc):
    try:
        event = json.loads(line)
    except ValueError as exc:
        raise ValueError(f"JSONL 第 {number} 行不是有效的 JSON：{exc}") from exc
    kind = event.get("type") if isinstance(event, dict) else None
    if acc.completed:
        raise ValueError(f"JSONL 第 {number} 行出現在 done 之後")
    if kind == "done":
        acc.completed = True
    elif kind == "delta" and isinstance(event.get("text"), str):
        event["text"].encode("utf-8")  # Reject unpaired JSON surrogate escapes before publishing.
        acc.text_delta(event["text"])
    elif kind == "error" and isinstance(event.get("message"), str):
        event["message"].encode("utf-8")
        raise ValueError(event["message"] or "CLI 回報 error")
    else:
        raise ValueError(f"JSONL 第 {number} 行的事件類型或欄位無效")


def _kill_group(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _pipe_chunks(proc, acc, get_stop_deadline):
    """Drain both pipes while observing the group leader independently of EOF."""
    with selectors.DefaultSelector() as pipes:
        for stream in (proc.stdout, proc.stderr):
            pipes.register(stream, selectors.EVENT_READ)
        deadline = None
        while pipes.get_map():
            returncode = proc.poll()
            if deadline is None:
                deadline = get_stop_deadline()
            if deadline is None and returncode is not None:
                failed = returncode != 0 or bool(acc.error)
                if failed:
                    _kill_group(proc)
                # A helper can stream after its launcher exits. Once JSONL sends done,
                # drain any trailing events without waiting indefinitely for pipe EOF.
                if failed or acc.completed or proc.stdout.fileno() not in pipes.get_map():
                    deadline = time.monotonic() + 0.5
            timeout = 0.1 if deadline is None else min(0.1, deadline - time.monotonic())
            if timeout <= 0:
                for key in pipes.get_map().values():
                    yield key.fileobj, b""
                break
            for key, _ in pipes.select(timeout):
                chunk = os.read(key.fd, 65536)
                if not chunk:
                    pipes.unregister(key.fd)
                yield key.fileobj, chunk


def _lines(buffer, chunk):
    """Split on LF across reads and flush the final partial line at EOF."""
    start = 0
    while (end := chunk.find(b"\n", start)) != -1:
        buffer.extend(chunk[start:end + 1])
        yield bytes(buffer)
        buffer.clear()
        start = end + 1
    buffer.extend(chunk[start:])
    if not chunk and buffer:
        yield bytes(buffer)
        buffer.clear()


def read_output(proc, output, acc, got_output, raw_log, stderr_tail, get_stop_deadline):
    decoder = codecs.getincrementaldecoder("utf-8")()
    stdout_line, stderr_line = bytearray(), bytearray()
    number = 0
    with proc.stdout, proc.stderr:
        for stream, chunk in _pipe_chunks(proc, acc, get_stop_deadline):
            if stream is proc.stderr:
                stderr_tail.extend(line.decode("utf-8", "replace").rstrip() for line in _lines(stderr_line, chunk))
                del stderr_tail[:-40]
                continue
            if acc.error:
                continue
            try:
                if output == "text":
                    if chunk:
                        got_output.set()
                    text = decoder.decode(chunk, final=not chunk)
                    if raw_log:
                        raw_log.write(text)
                    acc.text_delta(text)
                else:
                    for line in _lines(stdout_line, chunk):
                        number += 1
                        got_output.set()
                        text = line.decode("utf-8")
                        if raw_log:
                            raw_log.write(text)
                        _event(text, number, acc)
            except (ValueError, RecursionError) as exc:
                acc.error = str(exc)
                _kill_group(proc)
