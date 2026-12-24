"""Translate one Hermes TUI gateway turn into AgentRoom's Hermes event stream."""
import json
import os
import signal
import subprocess
import sys


def emit(kind, **fields):
    print(json.dumps({"type": kind, **fields}, ensure_ascii=False), flush=True)


def exchange(proc, req):
    def send(rid, method, params):
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}) + "\n")
        proc.stdin.flush()

    def messages():
        for line in proc.stdout:
            try:
                yield json.loads(line)
            except ValueError:
                continue

    run_session(req, send, messages(), emit)


def run_session(req, send, messages, publish, *, provider_failure=None):
    stored = req.get("session")
    params = {k: req[k] for k in ("cwd", "model", "provider", "profile") if req.get(k)}
    params["source"] = "tool"
    if stored:
        params["session_id"] = stored
    send(1, "session.resume" if stored else "session.create", params)
    sid = None
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        if msg.get("error"):
            message = msg["error"].get("message") or "Hermes 無法開啟對話"
            if sid and msg.get("id") == 2 and provider_failure:
                provider_failure("hermes", message, msg["error"])
            raise ValueError(message)
        if msg.get("id") == 1:
            result = msg["result"]
            sid = result["session_id"]
            stored = result.get("stored_session_id") or result.get("session_key") or stored
            publish("system", subtype="init", model=(result.get("info") or {}).get("model"))
            if req.get("verify_file_tools"):
                # A newly created session builds its agent lazily. Query the gateway's
                # effective startup toolsets before submitting the first prompt.
                send(3, "tools.show", {})
                continue
            send(2, "prompt.submit", {"session_id": sid, "text": req["prompt"]})
            continue
        if msg.get("id") == 3 and req.get("verify_file_tools"):
            sections = msg.get("result", {}).get("sections", [])
            names = {t["name"] for section in sections for t in section.get("tools", [])}
            if req["verify_file_tools"] == "analysis":
                if names != {"read_file", "search_files"}:
                    raise ValueError("Hermes 容器未確認只啟用讀檔和搜尋，已停止唯讀分析。")
            elif not {"read_file", "write_file"} <= names <= {"read_file", "search_files", "write_file", "patch"}:
                raise ValueError("Hermes 容器未提供受限的檔案工具，已停止獨立改檔。")
            send(2, "prompt.submit", {"session_id": sid, "text": req["prompt"]})
            continue
        ev = msg.get("params") or {}
        if not sid or msg.get("method") != "event" or ev.get("session_id") != sid:
            continue
        kind, data = ev.get("type"), ev.get("payload") or {}
        if kind == "message.delta":
            publish("text", text=data.get("text", ""))
        elif kind == "tool.start":
            publish("tool_use", name=data.get("name") or "tool", input=data.get("context") or "")
        elif kind == "session.info":
            stored = data.get("stored_session_id") or stored
        elif kind == "message.complete":
            if data.get("status", "complete") != "complete":
                raise ValueError(data.get("text") or "Hermes 執行中斷")
            answer = data.get("text", "")
            # A running Docker container can mount the Mac project under a different path.
            if req.get("project") and req["cwd"] != req["project"] and req["cwd"] != "/":
                answer = answer.replace(req["cwd"].rstrip("/") + "/", req["project"].rstrip("/") + "/")
            publish("result", text=answer, session_id=stored, exit_code=0)
            return
        elif kind == "agentroom.blocked":
            publish("tool_result", output="BLOCKED: " + data["text"])
        elif kind == "error":
            message = data.get("message") or "Hermes 執行失敗"
            if provider_failure:
                provider_failure("hermes", message, data)
            raise ValueError(message)
        elif kind and kind.endswith(".request"):
            raise ValueError("Hermes 等待互動確認（" + kind + "），請在 Hermes 裡完成設定後再試。")
    raise ValueError("Hermes 提早結束，這一輪沒有做完。請再試一次；一直這樣請重新啟動 Hermes。")


def command(request):
    """For a caller whose input can only carry the prompt. The rest of the turn is an argument."""
    return [sys.executable, "-I", "-B", os.path.abspath(__file__), json.dumps(request)]


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    req = (dict(json.loads(sys.argv[1]), prompt=sys.stdin.buffer.read().decode("utf-8")) if sys.argv[1:]
           else json.load(sys.stdin))
    env = os.environ.copy()
    env.pop("HERMES_YOLO_MODE", None)
    if req.get("home"):
        env["HERMES_HOME"] = req["home"]
    # When the service stops the process group, also remove our own ephemeral Docker container.
    def cancelled(*_):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        raise SystemExit(143)
    signal.signal(signal.SIGTERM, cancelled)
    proc = None
    try:
        proc = subprocess.Popen(req["argv"], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace")
        exchange(proc, req)
    except (KeyError, OSError, ValueError) as e:
        emit("result", exit_code=1, error=str(e))
        return 1
    finally:
        if proc:
            try:
                proc.stdin.close()
            except BrokenPipeError:
                pass
            try:
                # docker exec exits after the in-container TUI handles EOF, and a files-only
                # bridge after its withdrawn turn has settled, for which it has its own limit.
                # Killing only that client would let the checkout be reviewed while still live.
                contained = req.get("verify_file_tools") and not req.get("cleanup")
                proc.wait(timeout=None if contained else 10 if req.get("files_only") else 1)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        if req.get("cleanup"):
            subprocess.run(req["cleanup"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=10)
    return 0


if __name__ == "__main__":
    sys.exit(main())
