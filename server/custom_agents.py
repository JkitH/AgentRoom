"""Configuration and stdout protocols for local, single-turn CLIs."""
import codecs
from collections import Counter
import json
import re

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


def read_stdout(stream, output, acc, got_output, raw_log):
    if output == "text":
        decoder = codecs.getincrementaldecoder("utf-8")()
        while True:
            chunk = stream.read1(65536)
            if chunk:
                got_output.set()
            text = decoder.decode(chunk, final=not chunk)
            if raw_log:
                raw_log.write(text)
            acc.text_delta(text)
            if not chunk:
                return

    for number, line in enumerate(stream, 1):
        got_output.set()
        line = line.decode("utf-8")
        if raw_log:
            raw_log.write(line)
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
