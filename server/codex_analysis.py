"""Stream one ephemeral, scoped Codex app-server turn through the CLI adapter."""
import json
import os
import subprocess
import sys

from review_evidence import passed_count, test_runner


def emit(kind, **fields):
    print(json.dumps({"type": kind, **fields}), flush=True)


def analyze(proc, prompt, model, effort, write):
    def send(message):
        proc.stdin.write(json.dumps(message) + "\n")
        proc.stdin.flush()

    def request(number, method, params):
        send({"id": number, "method": method, "params": params})

    cwd = os.getcwd()
    request(1, "initialize", {"clientInfo": {"name": "agentroom", "title": "AgentRoom", "version": "1"}})
    item_id = None
    answer = ""
    has_final = False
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
            if write:
                restricted["sandbox_workspace_write"] = {"writable_roots": [], "exclude_slash_tmp": True,
                                                        "exclude_tmpdir_env_var": True, "network_access": False}
            request(3, "thread/start", {"cwd": cwd, "sandbox": "workspace-write" if write else "read-only", "approvalPolicy": "never",
                                        "ephemeral": True, "model": model or None, "config": restricted})
        elif number == 3:
            policy = result["sandbox"]
            if policy["type"] != ("workspaceWrite" if write else "readOnly") or result["approvalPolicy"] != "never":
                raise ValueError("Codex 沙盒權限與本輪設定不符")
            if write and any(os.path.commonpath([cwd, os.path.realpath(p)]) != cwd for p in policy.get("writableRoots", [])):
                raise ValueError("Codex 沙盒包含工作目錄外的寫入位置")
            thread_id = result["thread"]["id"]
            turn = {"threadId": thread_id, "effort": effort or None, "input": [{"type": "text", "text": prompt}]}
            if write:
                turn["sandboxPolicy"] = {"type": "workspaceWrite", "writableRoots": [cwd], "networkAccess": False,
                                         "excludeSlashTmp": True, "excludeTmpdirEnvVar": True}
            request(4, "turn/start", turn)
        elif not thread_id or params.get("threadId") != thread_id:
            continue
        elif method == "item/agentMessage/delta":
            if item_id and params["itemId"] != item_id:
                emit("agent_message.delta", text="\n\n")
            item_id = params["itemId"]
            emit("agent_message.delta", text=params["delta"])
        elif method == "item/started" and params["item"]["type"] == "commandExecution":
            emit("item.started", item={"type": "command_execution", "id": params["item"].get("id"),
                                       "command": params["item"].get("command", "")})
        elif write and method == "item/completed" and params["item"]["type"] == "fileChange":
            item = params["item"]
            emit("item.completed", item={"type": "file_change", "status": item.get("status"),
                                         "changes": [{"path": c.get("path", "")} for c in item.get("changes") or []]})
        elif write and method == "item/completed" and params["item"]["type"] == "commandExecution":
            item = params["item"]
            count = passed_count(test_runner(item.get("command")), item.get("aggregatedOutput"))
            emit("item.completed", item={"type": "command_execution", "id": item.get("id"),
                                         "command": item.get("command", ""), "passed": count,
                                         "status": item.get("status"), "exit_code": item.get("exitCode")})
        elif method == "item/completed" and params["item"]["type"] == "agentMessage":
            item = params["item"]
            # Stream all progress but give the meeting only the terminal answer.
            # Older servers without phases use the last completed message.
            if item.get("phase") == "final_answer":
                answer, has_final = item["text"], True
            elif not has_final:
                answer = item["text"] if item.get("phase") is None else ""
            if item["id"] != item_id:
                emit("agent_message.delta", text=("\n\n" if item_id else "") + item["text"])
                item_id = item["id"]
        elif method == "turn/completed":
            turn = params["turn"]
            if turn["status"] != "completed":
                raise ValueError((turn.get("error") or {}).get("message") or turn["status"])
            emit("turn.completed", answer=answer)
            return
    raise ValueError("Codex 串流提早結束")


def main():
    binary, model, effort, mode = sys.argv[1:]
    prompt = sys.stdin.read()
    with subprocess.Popen([binary, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, encoding="utf-8") as proc:
        try:
            analyze(proc, prompt, model, effort, mode == "write")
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
