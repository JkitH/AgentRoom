"""Claude's scoped editing tool for an AgentRoom worktree."""
import json
from pathlib import Path
import stat
import sys
import tempfile

TOOL = "edit_file"
SCHEMA = {"type": "object", "required": ["path"], "additionalProperties": False, "properties": {
    "path": {"type": "string", "description": "File relative to this checkout"},
    "content": {"type": "string", "description": "New full UTF-8 file contents; omit to delete the file"}}}


def edit(root, args):
    relative = Path(args["path"])
    if relative.is_absolute() or not relative.parts or any(p.casefold() in (".git", "..") for p in relative.parts):
        raise ValueError("請使用工作目錄內的檔案路徑。")
    dest = root / relative
    if dest.resolve() != dest or not dest.is_relative_to(root) or (dest.exists() and not dest.is_file()):
        raise ValueError("只能修改工作目錄內的一般檔案。")
    if "content" not in args:
        dest.unlink()
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    mode = stat.S_IMODE(dest.stat().st_mode) if dest.exists() else 0o644
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(args["content"].encode("utf-8"))
            f.flush()
            tmp.chmod(mode)
            tmp.replace(dest)
        finally:
            tmp.unlink(missing_ok=True)


def serve(root):
    for line in sys.stdin:
        req = json.loads(line)
        if "id" not in req:
            continue
        p = req.get("params", {})
        method = req.get("method")
        if method == "initialize":
            res = {"protocolVersion": p["protocolVersion"], "serverInfo": {"name": "worktree", "version": "1"},
                   "capabilities": {"tools": {}}}
        elif method == "tools/list":
            res = {"tools": [{"name": TOOL, "description": "Create, replace or delete a file in your worktree.",
                              "inputSchema": SCHEMA}]}
        elif method == "tools/call" and p.get("name") == TOOL:
            try:
                edit(root, p["arguments"])
                res = {"content": [{"type": "text", "text": "OK"}]}
            except (OSError, ValueError, KeyError, TypeError) as exc:
                res = {"isError": True, "content": [{"type": "text", "text": str(exc)}]}
        elif method == "ping":
            res = {}
        else:
            print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "error": {"code": -32601, "message": "Unknown method"}}), flush=True)
            continue
        print(json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": res}), flush=True)


if __name__ == "__main__":
    serve(Path(sys.argv[1]).resolve())
