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

    stored = req.get("session")
    params = {k: req[k] for k in ("cwd", "model", "provider", "profile") if req.get(k)}
    params["source"] = "tool"
    if stored:
        params["session_id"] = stored
    send(1, "session.resume" if stored else "session.create", params)
    sid = None
    for line in proc.stdout:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if not isinstance(msg, dict):
            continue
        if msg.get("error"):
            raise ValueError(msg["error"].get("message") or "Hermes 無法開啟對話")
        if msg.get("id") == 1:
            result = msg["result"]
            sid = result["session_id"]
            stored = result.get("stored_session_id") or result.get("session_key") or stored
            emit("system", subtype="init", model=(result.get("info") or {}).get("model"))
            send(2, "prompt.submit", {"session_id": sid, "text": req["prompt"]})
            continue
        ev = msg.get("params") or {}
        if not sid or msg.get("method") != "event" or ev.get("session_id") != sid:
            continue
        kind, data = ev.get("type"), ev.get("payload") or {}
        if kind == "message.delta":
            emit("text", text=data.get("text", ""))
        elif kind == "tool.start":
            emit("tool_use", name=data.get("name") or "tool", input=data.get("context") or "")
        elif kind == "session.info":
            stored = data.get("stored_session_id") or stored
        elif kind == "message.complete":
            if data.get("status", "complete") != "complete":
                raise ValueError(data.get("text") or "Hermes 執行中斷")
            answer = data.get("text", "")
            # A running Docker container can mount the Mac project under a different path.
            if req.get("project") and req["cwd"] != req["project"] and req["cwd"] != "/":
                answer = answer.replace(req["cwd"].rstrip("/") + "/", req["project"].rstrip("/") + "/")
            emit("result", text=answer, session_id=stored, exit_code=0)
            return
        elif kind == "error":
            raise ValueError(data.get("message") or "Hermes 執行失敗")
        elif kind and kind.endswith(".request"):
            raise ValueError("Hermes 等待互動確認（" + kind + "），請在 Hermes 裡完成設定後再試。")
    raise ValueError("Hermes 已離線，請確認所選實例支援 TUI gateway，並檢查模型連線。")


def main():
    req = json.load(sys.stdin)
    env = os.environ.copy()
    env.pop("HERMES_YOLO_MODE", None)
    if req.get("home"):
        env["HERMES_HOME"] = req["home"]
    # When the service stops the process group, also remove our own ephemeral Docker container.
    def cancelled(*_):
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
                proc.wait(timeout=1)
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
