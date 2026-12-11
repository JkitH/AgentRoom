"""Stream one ephemeral, read-only Codex app-server turn through the CLI adapter."""
import json
import os
import subprocess
import sys


def emit(kind, **fields):
    print(json.dumps({"type": kind, **fields}), flush=True)


def analyze(proc, prompt, model, effort):
    def send(message):
        proc.stdin.write(json.dumps(message) + "\n")
        proc.stdin.flush()

    def request(number, method, params):
        send({"id": number, "method": method, "params": params})

    cwd = os.getcwd()
    request(1, "initialize", {"clientInfo": {"name": "agentroom", "title": "AgentRoom", "version": "1"}})
    item_id = None
    thread_id = None
    for line in proc.stdout:
        event = json.loads(line)
        number, method = event.get("id"), event.get("method")
        result, params = event.get("result") or {}, event.get("params") or {}
        if method and number is not None:
            # Never grant an interactive tool, permission or approval request on this route.
            send({"id": number, "error": {"code": -32601, "message": "Unavailable in read-only analysis"}})
        elif "error" in event:
            raise ValueError(event["error"].get("message") or "Codex request failed")
        elif number == 1:
            send({"method": "initialized", "params": {}})
            request(2, "config/read", {"cwd": cwd})
        elif number == 2:
            config = result["config"]
            # MCP servers run outside the shell sandbox. Disable inherited servers and plugins.
            restricted = {"mcp_servers": {name: {"enabled": False}
                                          for name in config.get("mcp_servers") or {}},
                          "plugins": {name: {"enabled": False} for name in config.get("plugins") or {}},
                          "features": {"apps": False, "multi_agent": False, "hooks": False}}
            request(3, "thread/start", {"cwd": cwd, "sandbox": "read-only", "approvalPolicy": "never",
                                        "ephemeral": True, "model": model or None, "config": restricted})
        elif number == 3:
            if result["sandbox"]["type"] != "readOnly" or result["approvalPolicy"] != "never":
                raise ValueError("Codex 未啟用唯讀模式")
            thread_id = result["thread"]["id"]
            request(4, "turn/start", {"threadId": thread_id, "effort": effort or None,
                                      "input": [{"type": "text", "text": prompt}]})
        elif not thread_id or params.get("threadId") != thread_id:
            continue
        elif method == "item/agentMessage/delta":
            if item_id and params["itemId"] != item_id:
                emit("agent_message.delta", text="\n\n")
            item_id = params["itemId"]
            emit("agent_message.delta", text=params["delta"])
        elif method == "item/started" and params["item"]["type"] == "commandExecution":
            emit("item.started", item={"type": "command_execution", "command": params["item"].get("command", "")})
        elif method == "item/completed" and params["item"]["type"] == "agentMessage":
            item = params["item"]
            if item["id"] != item_id:
                emit("agent_message.delta", text=("\n\n" if item_id else "") + item["text"])
                item_id = item["id"]
        elif method == "turn/completed":
            turn = params["turn"]
            if turn["status"] != "completed":
                raise ValueError((turn.get("error") or {}).get("message") or turn["status"])
            emit("turn.completed")
            return
    raise ValueError("Codex 串流提早結束")


def main():
    binary, model, effort = sys.argv[1:]
    prompt = sys.stdin.read()
    with subprocess.Popen([binary, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, encoding="utf-8") as proc:
        try:
            analyze(proc, prompt, model, effort)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        emit("turn.failed", error={"message": str(exc)})
        sys.exit(1)
