"""Git worktree lifecycle shared by the service and the SSH gate.

Review metadata and locks live outside the writable checkouts. The API accepts
opaque run IDs; repository paths, refs and snapshot IDs come from service state.
"""
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from agent_capabilities import supports


# Only the service running inside the DMG app has a private Git. Source
# installs and SSH gates keep using Git from their own environment.
_resources = Path(__file__).resolve().parent.parent.parent
BUNDLED = Path(sys.executable).resolve() == _resources / "Python/bin/python3"
GIT = str(_resources / "Git/bin/git") if BUNDLED else "git"


class ReviewError(ValueError):
    pass


def git(cwd, *args, check=True):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_LITERAL_PATHSPECS="1",
               GIT_AUTHOR_NAME="AgentRoom", GIT_AUTHOR_EMAIL="agentroom@localhost",
               GIT_COMMITTER_NAME="AgentRoom", GIT_COMMITTER_EMAIL="agentroom@localhost")
    result = subprocess.run([GIT, "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgSign=false",
                             "-c", "submodule.recurse=false", "-C", str(cwd), *args],
                            env=env, capture_output=True, stdin=subprocess.DEVNULL)
    if check and result.returncode:
        raise ReviewError(result.stderr.decode(errors="replace").strip() or "Git 操作失敗")
    return result


def value(cwd, *args):
    return os.fsdecode(git(cwd, *args).stdout).rstrip("\n")


@contextlib.contextmanager
def lock(path, block=True):
    with open(path, "a+b") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | (0 if block else fcntl.LOCK_NB))
        except BlockingIOError:
            raise ReviewError("工作目錄仍在使用中，請稍後重新整理。") from None
        yield f


def save(folder, meta):
    tmp = folder / "state.tmp"
    tmp.write_text(json.dumps(meta), encoding="utf-8")
    tmp.replace(folder / "state.json")


def location(store, rid):
    if not isinstance(rid, str) or not re.fullmatch("[0-9a-f]{16}", rid):
        raise ReviewError("無效的審查編號")
    return Path(store) / "reviews" / rid


def read(folder, project):
    try:
        meta = json.loads((folder / "state.json").read_text("utf-8"))
    except FileNotFoundError:
        raise ReviewError("找不到這次改檔的審查紀錄。") from None
    if meta["project"] != os.path.realpath(project):
        raise ReviewError("這次改檔屬於另一個專案。")
    return meta


def public(meta):
    return {k: meta[k] for k in ("id", "agent", "target", "base", "status", "commit", "conflicts",
                                  "backup", "cleaned", "cleanup_error") if k in meta}


def require_merge_tree(project):
    help_text = git(project, "merge-tree", "-h", check=False)
    if b"--write-tree" not in help_text.stdout + help_text.stderr:
        raise ReviewError("獨立改檔需要專案所在的電腦安裝 Git 2.38 或更新版本。")


def repository(project, initialize=False):
    if initialize:
        require_merge_tree(project)
    exists = git(project, "rev-parse", "--show-toplevel", check=False).returncode == 0
    if not exists and initialize:
        git(project, "init")
        exists = True
    head = exists and git(project, "rev-parse", "--verify", "HEAD", check=False).returncode == 0
    if initialize and not head:
        if Path(value(project, "rev-parse", "--show-toplevel")).resolve() != Path(project).resolve():
            raise ReviewError("請先在 Git 根目錄建立起始提交。")
        git(project, "add", "-A")
        git(project, "commit", "--allow-empty", "-m", "Initial project snapshot")
        head = True
    target = git(project, "symbolic-ref", "-q", "--short", "HEAD", check=False) if exists else None
    return {"committed": head, "target": os.fsdecode(target.stdout).strip() if target else "",
            "dirty": bool(value(project, "status", "--porcelain")) if head else False}


def container_tree_dir(project):
    # This directory is on the existing Docker project mount, outside tracked files.
    common = value(project, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(common).resolve() / "agentroom-checkouts"


def checkout(folder, meta):
    return Path(meta["checkout"]) if "checkout" in meta else folder / "tree"


def checkout_is_clean(tree):
    # Git permits worktree removal with ignored files. They are absent from
    # both the reviewed commit and its backup, so keep the checkout on disk.
    status = git(tree, "status", "--porcelain", "--ignored", "--untracked-files=normal",
                 "--ignore-submodules=none", check=False)
    return status.returncode == 0 and not status.stdout


def prepare(store, project, ids, source=None, *, container_hermes=False):
    if (not isinstance(ids, dict) or not all(supports(agent, "worktree") for agent in ids)
            or (len(ids) != 1 if source else len(ids) < 2) or len(set(ids.values())) != len(ids)):
        raise ReviewError("請為每位支援獨立改檔的 agent 指定一個工作目錄。")
    folders = {a: location(store, rid) for a, rid in ids.items()}
    root = git(project, "rev-parse", "--show-toplevel", check=False)
    if root.returncode:
        raise ReviewError("獨立改檔需要 Git 專案。請先初始化 Git 並提交起始版本。")
    root = Path(os.fsdecode(root.stdout).rstrip("\n")).resolve()
    require_merge_tree(root)
    project = Path(project).resolve()
    ref = git(root, "symbolic-ref", "--quiet", "HEAD", check=False)
    if ref.returncode or git(root, "rev-parse", "--verify", "HEAD", check=False).returncode:
        raise ReviewError("請先在要合併的分支提交起始版本，再使用獨立改檔。")
    target = os.fsdecode(ref.stdout).strip().removeprefix("refs/heads/")
    base = value(root, "rev-parse", "refs/heads/" + target)
    resolution = None
    if source:
        origin = read(location(store, source["rid"]), project)
        if origin["status"] != "conflict" or origin["commit"] != source["commit"] or origin["target"] != target:
            raise ReviewError("衝突狀態或目標分支已變更，請重新審查。")
        trial = git(root, "merge-tree", "--write-tree", "--name-only", "-z", base, origin["commit"], check=False)
        if trial.returncode not in (0, 1):
            raise ReviewError(trial.stderr.decode(errors="replace"))
        resolution = os.fsdecode(trial.stdout.split(b"\0")[0])
    made = []
    try:
        for agent, folder in folders.items():
            folder.mkdir(mode=0o700, parents=True, exist_ok=False)
            rid = ids[agent]
            meta = dict(id=rid, agent=agent, project=str(project), root=str(root),
                        relative=str(project.relative_to(root)), target=target, base=base,
                        branch=f"agentroom/{agent}-{rid}", status="writing", cleaned=False)
            if container_hermes and agent == "hermes":
                meta["checkout"] = str(container_tree_dir(project) / rid)
            if resolution:
                meta["resolves"] = source["rid"]
                meta["source_commit"] = source["commit"]
                meta["resolution_tree"] = resolution
                meta["check_markers"] = origin.get("conflicts", [])
            save(folder, meta)
            made.append((folder, meta))
            git(root, "worktree", "add", "-b", meta["branch"], str(checkout(folder, meta)), base)
            if resolution:
                git(checkout(folder, meta), "read-tree", "--reset", "-u", resolution)
        return {m["agent"]: public(m) for _, m in made}
    except Exception:
        # Workers start only after every checkout is ready. Remove only refs we created.
        for folder, meta in reversed(made):
            tree = checkout(folder, meta)
            if (tree.exists() and checkout_is_clean(tree)
                    and git(root, "worktree", "remove", str(tree), check=False).returncode == 0):
                git(root, "update-ref", "-d", "refs/heads/" + meta["branch"], base, check=False)
            if not tree.exists():
                (folder / "state.json").unlink(missing_ok=True)
                folder.rmdir()
        raise


@contextlib.contextmanager
def writer(store, project, rid, agent):
    folder = location(store, rid)
    with lock(folder / "writer.lock", block=False) as lease:
        meta = read(folder, project)
        if meta["status"] != "writing" or meta["agent"] != agent:
            raise ReviewError("這個工作目錄已經結束寫入。")
        tree = checkout(folder, meta)
        cwd = (tree / meta["relative"]).resolve()
        if not cwd.is_relative_to(tree.resolve()) or not cwd.is_dir():
            raise ReviewError("起始版本中沒有這個專案資料夾。")
        yield str(cwd), lease.fileno()


def launch_info(store, project, rid):
    """The gate, never the client, resolves a writer's directory and source."""
    folder = location(store, rid)
    meta = read(folder, project)
    tree = checkout(folder, meta)
    cwd = (tree / meta["relative"]).resolve()
    if not cwd.is_relative_to(tree.resolve()) or not cwd.is_dir() or tree.is_symlink():
        raise ReviewError("無法確認獨立工作目錄。")
    info = dict(cwd=str(cwd), base=meta["base"], target=meta["target"])
    if meta.get("resolves"):
        info.update(source=meta["resolves"], source_commit=meta["source_commit"])
    return info


def check_writer(store, project, rid, base, *, check_target=False):
    """Recheck the checkout under the existing writer lease after approval."""
    folder = location(store, rid)
    meta = read(folder, project)
    tree = checkout(folder, meta)
    if (meta["status"] != "writing" or meta["base"] != base
            or value(tree, "symbolic-ref", "HEAD") != "refs/heads/" + meta["branch"]
            or value(tree, "rev-parse", "HEAD") != base):
        raise ReviewError("等待核准期間工作目錄的分支或起始版本已變更，已停止執行。")
    if check_target:
        if (value(meta["root"], "symbolic-ref", "HEAD") != "refs/heads/" + meta["target"]
                or value(meta["root"], "rev-parse", "HEAD") != base):
            raise ReviewError("等待核准期間合併目標已變更。")
        if meta.get("resolves"):
            origin = read(location(store, meta["resolves"]), project)
            if origin["status"] != "conflict" or origin["commit"] != meta["source_commit"]:
                raise ReviewError("衝突狀態已變更。")


def freeze(folder, meta):
    if meta["status"] != "writing":
        return
    with lock(folder / "writer.lock", block=False):
        tree = checkout(folder, meta)
        if not tree.is_dir() or value(tree, "symbolic-ref", "HEAD") != "refs/heads/" + meta["branch"]:
            raise ReviewError("工作目錄的分支已變更，保留現場供檢查。")
        old = value(tree, "rev-parse", "HEAD")
        # read-tree seeds conflict markers in the index. Compare against that
        # initial tree so the writer can edit them without losing user staging.
        baseline = meta.get("resolution_tree", old) if old == meta["base"] else old
        staged = git(tree, "diff", "--cached", "--name-only", "--no-renames", "-z", baseline, "--").stdout
        if staged:
            # A staged deletion followed by a new file at the same path shows
            # up as untracked. 'add -A' would silently undo the deletion.
            unstaged = git(tree, "ls-files", "--modified", "--others", "--exclude-standard", "-z").stdout
            if not set(staged.split(b"\0")[:-1]).isdisjoint(unstaged.split(b"\0")[:-1]):
                raise ReviewError("工作目錄中有檔案暫存後又被修改，請先處理再重新讀取。")
        git(tree, "add", "-A", "--", ".")
        content = value(tree, "write-tree")
        if value(tree, "rev-parse", "HEAD^{tree}") == content:
            commit = old
        else:
            commit = value(tree, "commit-tree", content, "-p", old, "-m", f"Review {meta['agent']} changes")
            git(tree, "update-ref", "refs/heads/" + meta["branch"], commit, old)
        markers = []
        for path in meta.get("check_markers", []):
            blob = git(tree, "show", commit + ":" + path, check=False)
            if blob.returncode == 0 and re.search(rb"^<{7,} ", blob.stdout, re.M):
                markers.append(path)
        meta.update(status="conflict" if markers else "ready", commit=commit)
        if markers:
            meta.update(conflicts=markers, unresolved=True)
        save(folder, meta)


def changed(meta):
    data = git(meta["root"], "diff", "--name-status", "--no-renames", "-z", meta["base"], meta["commit"]).stdout
    fields = data.split(b"\0")[:-1]
    return [{"status": os.fsdecode(k), "path": os.fsdecode(p)} for k, p in zip(fields[::2], fields[1::2])]


def cleanup(folder, meta):
    root, tree = meta["root"], checkout(folder, meta)
    ref = "refs/heads/" + meta["branch"]
    try:
        if tree.exists():
            if (value(tree, "rev-parse", "HEAD") != meta["commit"]
                    or value(tree, "symbolic-ref", "HEAD") != ref):
                raise ReviewError("工作目錄在審查後已變更，已保留。")
            if not checkout_is_clean(tree):
                raise ReviewError("已保留工作目錄。請先檢查未提交或被 Git 忽略的檔案，"
                                  f"移走需要保留的檔案後再按「重新清理」。工作目錄：{tree}")
            git(root, "worktree", "remove", str(tree))
        if git(root, "show-ref", "--verify", "--quiet", ref, check=False).returncode == 0:
            if ("branch " + ref) in value(root, "worktree", "list", "--porcelain").splitlines():
                raise ReviewError("臨時分支仍在另一個工作目錄使用，已保留。")
            git(root, "update-ref", "-d", ref, meta["commit"])
        meta.update(cleaned=True)
        meta.pop("cleanup_error", None)
    except (ReviewError, OSError) as exc:
        meta["cleanup_error"] = str(exc)
    save(folder, meta)


def integrate(folder, meta):
    root, target, commit = meta["root"], meta["target"], meta["commit"]
    ref = "refs/heads/" + target
    if value(root, "symbolic-ref", "-q", "HEAD") != ref:
        raise ReviewError(f"請切回 {target} 再合併。")
    head = value(root, "rev-parse", "HEAD")
    if git(root, "merge-base", "--is-ancestor", commit, head, check=False).returncode == 0:
        return True  # empty result, or a retry after the fast-forward succeeded
    gitdir = Path(value(root, "rev-parse", "--absolute-git-dir"))
    if any((gitdir / name).exists() for name in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD",
                                                  "rebase-apply", "rebase-merge", "sequencer")):
        raise ReviewError("原專案有尚未完成的 Git 操作，請先完成後再合併。")
    if git(root, "diff", "--cached", "--quiet", check=False).returncode:
        raise ReviewError("原專案有已暫存的變更，請先處理後再合併。")
    # merge-tree never touches the destination index or working tree, including on conflicts.
    trial = git(root, "merge-tree", "--write-tree", "--name-only", "-z", head, commit, check=False)
    fields = trial.stdout.split(b"\0")
    if trial.returncode == 1 and fields[0]:
        conflicts = fields[1:]
        meta.update(status="conflict", conflicts=[os.fsdecode(p) for p in conflicts[:conflicts.index(b"")]])
        save(folder, meta)
        return False
    if trial.returncode:
        raise ReviewError(trial.stderr.decode(errors="replace") or "試合併需要 Git 2.38 或更新版本。")
    result = commit if head == meta["base"] else value(root, "commit-tree", os.fsdecode(fields[0]),
            "-p", head, "-p", commit, "-m", f"Merge {meta['agent']} worktree into {target}")
    if value(root, "symbolic-ref", "HEAD") != ref or value(root, "rev-parse", "HEAD") != head:
        raise ReviewError("目標分支剛剛改變，請重新合併。")
    git(root, "-c", "merge.autostash=false", "merge", "--ff-only", "--no-overwrite-ignore", result)
    return True


def unchanged_since_prepare(meta):
    # A conflict checkout is seeded with the trial merge, including its markers.
    if meta.get("resolution_tree"):
        return value(meta["root"], "rev-parse", meta["commit"] + "^{tree}") == meta["resolution_tree"]
    return meta["commit"] == meta["base"]


def review(store, project, rid, action, *, commit=None, path=None, cancel_unstarted=False):
    folder = location(store, rid)
    if not folder.is_dir():
        raise ReviewError("找不到這次改檔的審查紀錄。")
    with lock(folder / "review.lock"):
        meta = read(folder, project)
        freeze(folder, meta)
        # A rejected launch has no agent changes. Keep any edits made while
        # the card was open, including files that Git would otherwise ignore.
        if (cancel_unstarted and not meta["cleaned"] and meta["status"] in ("ready", "discarded", "conflict")
                and not meta.get("backup") and unchanged_since_prepare(meta)):
            tree = checkout(folder, meta)
            if not tree.exists() or checkout_is_clean(tree):
                meta["status"] = "discarded"
                save(folder, meta)
                cleanup(folder, meta)
        if action == "diff":
            if path not in [f["path"] for f in changed(meta)]:
                raise ReviewError("這個檔案不在本次變更內。")
            patch = git(meta["root"], "diff", "--no-ext-diff", "--no-textconv", "--no-renames",
                        "--no-color", meta["base"], meta["commit"], "--", path).stdout
            return {"diff": patch.decode("utf-8", "replace"), "commit": meta["commit"]}
        if action in ("merge", "discard"):
            if commit != meta["commit"]:
                raise ReviewError("審查版本已變更，請重新檢視差異。")
            if action == "merge" and meta.get("unresolved"):
                raise ReviewError("修正版仍包含衝突標記，請重新處理或放棄。")
            desired = "merged" if action == "merge" else "discarded"
            if meta["status"] in ("merged", "discarded") and meta["status"] != desired:
                raise ReviewError("這份變更已經處理過。")
            if meta["status"] != desired:
                if action == "discard":
                    meta["backup"] = "refs/agentroom/backups/" + rid
                    existing = git(meta["root"], "rev-parse", "--verify", meta["backup"], check=False)
                    if existing.returncode or os.fsdecode(existing.stdout).strip() != commit:
                        git(meta["root"], "update-ref", meta["backup"], commit, "")
                else:
                    # Share this lock even when two project folders belong to the same repository.
                    common = value(meta["root"], "rev-parse", "--path-format=absolute", "--git-common-dir")
                    with lock(Path(common) / "agentroom-merge.lock"):
                        if not integrate(folder, meta):
                            return dict(public(meta), files=changed(meta))
                meta.update(status=desired)
                meta.pop("conflicts", None)
                save(folder, meta)  # persist the decision before removing its checkout
            if not meta["cleaned"]:
                cleanup(folder, meta)
        elif action != "info":
            raise ReviewError("不支援的審查操作")
        return dict(public(meta), files=changed(meta))
