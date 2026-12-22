"""Discover local Hermes runtimes and launch the selected one in the project."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import uuid

import hermes_model
import hermes_approval_scope
import hermes_worktree

CONTAINER_SCOPE = Path(__file__).with_name("hermes_container_scope.py")
IMAGE = "nousresearch/hermes-agent:latest"
ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,90}\Z")


UNCONFINED = hermes_approval_scope.OUTDATED


def confined(binary, env):
    """Whether the sandbox around this command also covers the files Hermes changes."""
    path = shutil.which(binary, path=env.get("PATH"))
    return bool(path) and hermes_approval_scope.isolation(hermes_approval_scope.interpreter(path, env), env) == "process"


def native_gateway(binary, configured=None, env=None):
    env = env or os.environ
    configured = configured or {}
    if configured.get("python"):
        python = Path(configured["python"]).expanduser()
        runtime = (str(python), "") if python.is_file() else None
    else:
        runtime = hermes_approval_scope.interpreter(binary, env) if binary else None
    if not runtime:
        return {}
    check = "import importlib.util,sys;sys.exit(importlib.util.find_spec('tui_gateway.entry') is None)"
    try:
        if subprocess.run(hermes_approval_scope.command(runtime, check), env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=8).returncode:
            return {}
    except (OSError, subprocess.TimeoutExpired):
        return {}
    isolation = hermes_approval_scope.isolation(runtime, env)
    return {**configured, "python": runtime[0], "boot": runtime[1], "isolation": isolation, "unconfined": not isolation}


def docker_output(docker, args, env):
    result = subprocess.run([docker, *args], env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=6)
    return result.stdout.strip() if result.returncode == 0 else ""


def discover(settings, env):
    found = {}
    docker = shutil.which(settings.get("docker_bin") or "docker", path=env.get("PATH"))
    for spec in settings.get("instances") or []:
        if not isinstance(spec, dict) or not isinstance(spec.get("id"), str) or not ID.fullmatch(spec["id"]):
            continue
        item = dict(spec)
        if item.get("python"):
            item["python"] = os.path.expanduser(item["python"])
            ready = os.access(item["python"], os.X_OK) and os.path.isfile(item["python"])
            isolation = hermes_approval_scope.isolation((item["python"], ""), env) if ready else ""
            item.update(kind="原生", state="ok" if ready else "missing", isolation=isolation,
                        unconfined=ready and not isolation)
        elif item.get("container") or (item.get("volume") and item.get("image")):
            item.update(kind="Docker", state="error", hint="請開啟 Docker 並確認容器或資料卷存在")
        else:
            continue
        found[item["id"]] = item
    if not docker or not settings.get("enabled", True):
        return found if settings.get("enabled", True) else {}
    try:
        # Enumerate metadata only. Never load container environment variables into the app.
        fields = ('{"name":{{json .Names}},"image":{{json .Image}},"state":{{json .State}},'
                  '"mounts":{{json .Mounts}},"turn":{{json (.Label "io.agentroom.turn")}},'
                  '"hermes":{{json (.Label "io.agentroom.hermes")}}}')
        ps = docker_output(docker, ["ps", "-a", "--format", fields], env)
        used_volumes = set()
        for line in ps.splitlines():
            row = json.loads(line)
            if row.get("turn") == "true":
                continue
            name, image = row["name"], row["image"]
            mounts = (row.get("mounts") or "").split(",")
            used_volumes.update(mounts)
            item = next((x for x in found.values() if x.get("container") == name), None)
            if not item:
                if not (re.search(r"(?:^|/)hermes-agent(?::|@|$)", image) or
                        row.get("hermes") == "true"):
                    continue
                ident = "container-" + hashlib.sha256(name.encode()).hexdigest()[:16]
                item = found.setdefault(ident, {"id": ident, "name": name, "kind": "Docker", "container": name})
            running = row.get("state") == "running"
            item.update(state="ok" if running else "off", hint="" if running else "請先在 Docker 啟動這個容器")
        if "hermes-data" not in used_volumes and not any(x.get("volume") == "hermes-data" for x in found.values()):
            if docker_output(docker, ["volume", "ls", "-q", "--filter", "name=^hermes-data$"], env) == "hermes-data":
                found.setdefault("volume-hermes-data", {"id": "volume-hermes-data", "volume": "hermes-data",
                                 "image": IMAGE, "name": "hermes-data", "kind": "Docker"})
        for item in found.values():
            if item.get("kind") == "Docker":
                item["docker_bin"] = docker
            if item.get("container") and item.get("state") == "ok":
                name = item["container"]
                mounts = docker_output(docker, ["inspect", "--format", "{{json .Mounts}}", name], env)
                item["mounts"] = json.loads(mounts or "[]")
                modes = docker_output(docker, [
                    "exec", "--user", item.get("user") or "hermes", name, "python", "-I", "-B", "-c",
                    CONTAINER_SCOPE.read_text(), "--probe"], env).splitlines()
                item.update(scoped_writes="worktree" in modes, readonly_tools="analysis" in modes)
            if not item.get("volume"):
                continue
            exists = docker_output(docker, ["volume", "inspect", "--format", "{{.Name}}", item["volume"]], env)
            image = docker_output(docker, ["image", "inspect", "--format", "{{.Id}}", item["image"]], env)
            ready = bool(exists and image and exists not in used_volumes)
            if ready:
                modes = docker_output(docker, [
                    "run", "--rm", "--pull=never", "--network", "none", "--read-only", "--tmpfs", "/tmp",
                    "--label", "io.agentroom.turn=true", "--user", item.get("user") or "hermes",
                    "--entrypoint", "python", item["image"], "-I", "-B", "-c", CONTAINER_SCOPE.read_text(), "--probe"], env)
                item["readonly_tools"] = "analysis" in modes.splitlines()
            item.update(state="ok" if ready else "off",
                        hint="" if ready else "資料卷已有容器使用，或本機缺少指定的資料卷或映像")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return found


def configured_route(item):
    profile = item.get("profile") or ""
    if not (item.get("container") or item.get("volume")):
        return hermes_model.read_route(item.get("home"), profile)
    docker = item.get("docker_bin") or "docker"
    user = item.get("user") or "hermes"
    if item.get("container"):
        cmd = [docker, "exec", "-i", "--user", user, item["container"], "python"]
    else:
        cmd = [docker, "run", "--rm", "-i", "--pull=never", "--network", "none", "--read-only",
               "--label", "io.agentroom.turn=true", "--user", user,
               "--mount", mount_arg("type=volume", "source=" + item["volume"], "target=/opt/data", "readonly", "volume-nocopy"),
               "--entrypoint", "python", item["image"]]
    try:
        if item.get("volume") and not docker_output(docker, ["volume", "inspect", "--format", "{{.Name}}", item["volume"]], os.environ):
            return {}
        probe = Path(hermes_model.__file__).read_text(encoding="utf-8")
        result = subprocess.run(cmd + ["-I", "-B", "-", profile], input=probe, capture_output=True,
                                text=True, timeout=8)
        route = json.loads(result.stdout) if result.returncode == 0 else {}
        return route if isinstance(route, dict) and isinstance(route.get("model"), str) else {}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}


def public(items):
    return [{"id": key, "name": x.get("name") or key, "kind": x["kind"], "state": x.get("state", "error"),
             "hint": x.get("hint", "")} for key, x in items.items()]


def mount_arg(*fields):
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerow(fields)
    return buf.getvalue().rstrip("\n")


def mounted_cwd(mounts, cwd, *, readonly=False):
    project = Path(cwd).resolve()
    for m in sorted(mounts, key=lambda m: len(m.get("Source", "")), reverse=True):
        if m.get("Type") != "bind":
            continue
        try:
            rel = project.relative_to(Path(m["Source"]).resolve())
        except ValueError:
            continue
        if not readonly and not m.get("RW"):
            raise ValueError("這個專案掛載為唯讀，請在 Docker 改成可寫入。")
        return str(PurePosixPath(m["Destination"], *rel.parts))
    raise ValueError("這個容器看不到專案。請在 Docker 將專案資料夾掛載到容器，再送一次。")


def gateway_command(item, prompt, session, cwd, env, *, worktree=False, readonly=False):
    request = gateway_request(item, prompt, session, cwd, env, worktree=worktree, readonly=readonly)
    return bridge_command(request)


def bridge_command(request):
    return [sys.executable, "-I", "-B", str(Path(__file__).with_name("hermes_gateway.py"))], json.dumps(request)


def gateway_request(item, prompt, session, cwd, env, *, worktree=False, readonly=False, interactive=False):
    work = cwd
    home = item.get("home") or ""
    cleanup = []
    files_only = False
    if item.get("python"):
        cmd = [os.path.expanduser(item["python"])]
        if worktree or readonly:
            # Hermes may have been updated since the last status check.
            isolation = hermes_approval_scope.isolation((cmd[0], item.get("boot", "")), env)
            if not isolation:
                raise ValueError(UNCONFINED)
            files_only = isolation == "session"
    else:
        docker = shutil.which(item.get("docker_bin") or "docker", path=env.get("PATH"))
        if not docker:
            raise ValueError("找不到 Docker。")
        user = item.get("user") or "hermes"
        if item.get("container"):
            name = item["container"]
            raw = docker_output(docker, ["inspect", "--format", "{{json .Mounts}}", name], env)
            if not raw:
                raise ValueError("讀不到 Hermes 容器，請確認 Docker 與容器已啟動。")
            work = mounted_cwd(json.loads(raw), cwd, readonly=readonly)
            cmd = [docker, "exec", "-i", "--user", user, "--workdir", work]
            if readonly:
                cmd += ["--env", "TERMINAL_CWD=" + work]
            elif worktree:
                if not item.get("scoped_writes") or ":" in work:
                    raise ValueError("這個容器不支援指定的 worktree 寫入範圍。")
                cmd += ["--env", "HERMES_TUI_TOOLSETS=file", "--env", "HERMES_WRITE_SAFE_ROOT=" + work,
                        "--env", "TERMINAL_CWD=" + work]
            cmd.append(name)
        else:
            volume = item["volume"]
            if (docker_output(docker, ["volume", "inspect", "--format", "{{.Name}}", volume], env) != volume
                    or any(not line.endswith(" true") for line in docker_output(
                        docker, ["ps", "-a", "--filter", "volume=" + volume, "--format",
                                 '{{.ID}} {{.Label "io.agentroom.turn"}}'], env).splitlines())):
                raise ValueError("Hermes 資料卷不存在或已連接其他容器。請重新檢查。")
            name = "agentroom-turn-" + uuid.uuid4().hex
            project_mount = ["type=bind", "source=" + cwd, "target=" + work]
            if readonly:
                project_mount.append("readonly")
            cmd = [docker, "run", "--rm", "--pull=never", "-i", "--name", name,
                   "--label", "io.agentroom.turn=true", "--user", user, "--workdir", work,
                   "--mount", mount_arg("type=volume", "source=" + volume, "target=/opt/data"),
                   "--mount", mount_arg(*project_mount),
                   "--entrypoint", "python", item["image"]]
            cleanup = [docker, "rm", "-f", name]
        if item.get("container"):
            cmd.append("python")
    if interactive:
        if readonly or worktree:
            raise ValueError("多人模式無法使用單人核准通道。")
        source = Path(hermes_approval_scope.__file__).read_text(encoding="utf-8")
        cmd = cmd[:-1] + hermes_approval_scope.command((cmd[-1], item.get("boot", "")), source)
    elif files_only:
        cmd = hermes_approval_scope.files_only_command((cmd[-1], item.get("boot", "")), write=worktree)
    elif readonly and not item.get("python"):
        if not item.get("readonly_tools"):
            raise ValueError("這個 Hermes 容器未提供唯讀分析工具。")
        cmd += ["-I", "-B", "-c", CONTAINER_SCOPE.read_text()]
    else:
        cmd += ["-I", "-m", "tui_gateway.entry"]
        if item.get("python") and (worktree or readonly):
            cmd = hermes_worktree.command(cmd, work, home, readonly=readonly)
    request = {"argv": cmd, "cleanup": cleanup, "cwd": work, "project": cwd, "prompt": prompt.replace(cwd, work),
               "session": session, "profile": item.get("profile", ""), "home": os.path.expanduser(home) if item.get("python") else ""}
    if files_only:
        request["files_only"] = True
    elif readonly and not item.get("python"):
        request["verify_file_tools"] = "analysis"
    elif worktree and item.get("container"):
        request["verify_file_tools"] = "worktree"
    return request
