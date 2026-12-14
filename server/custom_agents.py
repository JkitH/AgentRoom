"""Configuration and stdout protocols for local, single-turn CLIs."""
import codecs
from collections import Counter
import hashlib
import json
import os
import re
import selectors
import shutil
import signal
import time

from agent_capabilities import AGENTS

FIELDS = ("id", "name", "command", "args", "output", "enabled")


class Conflict(ValueError):
    """The entry changed after the editor was opened."""


def valid_string(value):
    return isinstance(value, str) and "\0" not in value and not re.search(r"[\ud800-\udfff]", value)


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
        elif not valid_string(item.get("name")) or not item["name"].strip():
            reason = "顯示名稱（name）請填入有效文字"
        elif not valid_string(item.get("command")) or not item["command"].strip():
            reason = "執行檔（command）請填入指令名稱或完整路徑"
        elif not isinstance(item.get("args"), list) or not all(valid_string(s) for s in item["args"]):
            reason = "執行參數（args）請逐項填入文字"
        elif item.get("output") not in ("text", "jsonl"):
            reason = "輸出格式（output）請選 text 或 jsonl"
        elif not isinstance(item.get("enabled", True), bool):
            reason = "啟用狀態（enabled）請選 true 或 false"
        else:
            agents[key] = item
            continue
        errors.append(f"custom_agents[{index}]（{key!r}）：{reason}")
    return agents, errors


def draft(item):
    _, errors = registry([item])
    if errors:
        raise ValueError(errors[0])
    if set(item).difference(FIELDS):
        raise ValueError("Agent 設定包含未知欄位，請重新開啟表單。")
    return dict(item, enabled=item.get("enabled", True))


def revision(item):
    return hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()


def current_entry(entries, key, expected_revision):
    current = registry(entries)[0].get(key)
    if current is None or expected_revision != revision(current):
        raise Conflict("設定已變更，請關閉表單並重新開啟最新設定。")
    return current


def check_test_enabled(entries, draft_agent):
    if not isinstance(entries, list):
        raise Conflict("請先修正 config.json，custom_agents 必須是陣列。")
    key = draft_agent["id"].casefold()
    for entry in entries:
        if (isinstance(entry, dict) and isinstance(entry.get("id"), str)
                and entry["id"].casefold() == key and entry.get("enabled", True) is not True):
            raise Conflict("這個 Agent 已停用，請先在設定中啟用並儲存，再測試執行。")
    if not draft_agent["enabled"]:
        raise Conflict("這份草稿已停用，請在基本設定中啟用後再測試。")


def change(entries, key, body, remove=False):
    if not isinstance(entries, list):
        raise Conflict("請先修正 config.json，custom_agents 必須是陣列。")
    if key is None:
        item = draft(body.get("agent"))
        ids = (row.get("id") for row in entries if isinstance(row, dict))
        if any(isinstance(old, str) and old.casefold() == item["id"].casefold() for old in ids):
            raise Conflict("Agent ID 重複，請重新新增 Agent 以產生新 ID。")
        entries.append(item)
        return
    current = current_entry(entries, key, body.get("revision"))
    index = entries.index(current)
    if remove:
        del entries[index]
    else:
        item = draft(body.get("agent"))
        if item["id"] != key:
            raise ValueError("建立後的 Agent ID 固定，請保留原 ID。")
        entries[index] = {**current, **item}


def executable(command, path):
    if not valid_string(command) or not command.strip():
        raise ValueError("執行檔請填入指令名稱或完整路徑。")
    if os.sep in command and not os.path.isabs(command):
        return {"path": "", "available": False, "hint": "請輸入以 / 開頭的完整執行檔路徑。"}
    found = shutil.which(command, path=path)
    if found:
        return {"path": os.path.abspath(found), "available": True, "hint": ""}
    candidates = [command] if os.path.isabs(command) else [os.path.join(p, command) for p in path.split(os.pathsep)]
    for candidate in candidates:
        if os.path.isdir(candidate):
            return {"path": candidate, "available": False, "hint": "這是資料夾，請選擇裡面的執行檔。"}
        if os.path.isfile(candidate):
            return {"path": candidate, "available": False, "hint": "檔案沒有執行權限，請開啟執行權限後再檢查。"}
    return {"path": "", "available": False, "hint": "找不到執行檔，請確認名稱或貼上完整路徑後再檢查。"}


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
