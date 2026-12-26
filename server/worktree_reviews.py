"""Git worktree lifecycle shared by the service and the SSH gate.

Review metadata and locks live outside the writable checkouts. The API accepts
opaque run IDs; repository paths, refs and snapshot IDs come from service state.
"""
import base64
import contextlib
import fcntl
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import unquote

from agent_capabilities import supports


# Only the service running inside the DMG app has a private Git. Source
# installs and SSH gates keep using Git from their own environment.
_resources = Path(__file__).resolve().parent.parent.parent
BUNDLED = Path(sys.executable).resolve() == _resources / "Python/bin/python3"
GIT = str(_resources / "Git/bin/git") if BUNDLED else "git"


class ReviewError(ValueError):
    pass


def git(cwd, *args, check=True, index=None, data=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_LITERAL_PATHSPECS="1",
               GIT_AUTHOR_NAME="AgentRoom", GIT_AUTHOR_EMAIL="agentroom@localhost",
               GIT_COMMITTER_NAME="AgentRoom", GIT_COMMITTER_EMAIL="agentroom@localhost")
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    stdin = {"stdin": subprocess.DEVNULL} if data is None else {"input": data}
    result = subprocess.run([GIT, "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgSign=false",
                             "-c", "submodule.recurse=false", "-C", str(cwd), *args],
                            env=env, capture_output=True, **stdin)
    if check and result.returncode:
        raise ReviewError(result.stderr.decode(errors="replace").strip() or "Git 操作失敗")
    return result


def value(cwd, *args, index=None):
    return os.fsdecode(git(cwd, *args, index=index).stdout).rstrip("\n")


def contains(root, commit, head):
    return git(root, "merge-base", "--is-ancestor", commit, head, check=False).returncode == 0


def content(root):
    """What the folder holds right now, committed or not, as a Git tree.

    Works in a copy of the index, so the person's branch, staging and files are not touched.
    """
    if git(root, "ls-files", "--unmerged").stdout:
        raise ReviewError("這個資料夾裡有還沒處理完的衝突，先處理好再試一次。")
    with tempfile.TemporaryDirectory(prefix="agentroom-") as tmp:
        index = Path(tmp) / "index"
        own = Path(value(root, "rev-parse", "--path-format=absolute", "--git-path", "index"))
        if own.exists():
            shutil.copyfile(own, index)  # keeps Git's file times, so unchanged files are not read again
        else:
            git(root, "read-tree", "HEAD", index=index)
        # A file nobody may read cannot be part of a version either. Take the rest.
        added = git(root, "add", "-A", "--ignore-errors", index=index, check=False)
        # Git reports individual unreadable files with 1. Never use a stale index after a fatal error.
        if added.returncode not in (0, 1):
            raise ReviewError("沒辦法讀取資料夾現在的內容，請檢查檔案和磁碟空間再試一次。")
        return value(root, "write-tree", index=index)


def test_tree(cwd):
    """Identify the files at test completion without touching the working index."""
    try:
        return content(cwd)
    except (ReviewError, OSError):
        return None


def match_test_runs(final, runs):
    for run in runs:
        tested = run.pop("tree", None)
        if not tested or tested != final:
            run["stale"] = True


@contextlib.contextmanager
def lock(path, block=True):
    with open(path, "a+b") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | (0 if block else fcntl.LOCK_NB))
        except BlockingIOError:
            raise ReviewError("這一版還在改，等它做完再按一次。") from None
        yield f


def save(folder, meta):
    tmp = folder / "state.tmp"
    tmp.write_text(json.dumps(meta), encoding="utf-8")
    tmp.replace(folder / "state.json")


def location(store, rid):
    if not isinstance(rid, str) or not re.fullmatch("[0-9a-f]{16}", rid):
        raise ReviewError("找不到這一版。")
    return Path(store) / "reviews" / rid


def read(folder, project):
    try:
        meta = json.loads((folder / "state.json").read_text("utf-8"))
    except FileNotFoundError:
        raise ReviewError("找不到這一版，可能已經清掉了。") from None
    if meta["project"] != os.path.realpath(project):
        raise ReviewError("這一版是另一個資料夾的。")
    return meta


def public(meta):
    return {k: meta[k] for k in ("id", "agent", "target", "base", "status", "commit", "tree", "conflicts",
                                  "backup", "cleaned", "cleanup_error") if k in meta}


def require_merge_tree(project):
    help_text = git(project, "merge-tree", "-h", check=False)
    if b"--write-tree" not in help_text.stdout + help_text.stderr:
        raise ReviewError("各做一版需要比較新的 Git（2.38 以上），請更新放這個資料夾的那台電腦。")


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
            raise ReviewError("這個資料夾的外面還有一層是一起管理的，請改選最外面那個資料夾。")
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
        raise ReviewError("選到的夥伴現在不能各做一版。")
    folders = {a: location(store, rid) for a, rid in ids.items()}
    root = git(project, "rev-parse", "--show-toplevel", check=False)
    if root.returncode:
        raise ReviewError("要先把資料夾現在的內容存一份，才能各做一版。")
    root = Path(os.fsdecode(root.stdout).rstrip("\n")).resolve()
    require_merge_tree(root)
    project = Path(project).resolve()
    ref = git(root, "symbolic-ref", "--quiet", "HEAD", check=False)
    if ref.returncode or git(root, "rev-parse", "--verify", "HEAD", check=False).returncode:
        raise ReviewError("要先把資料夾現在的內容存一份，才能各做一版。")
    target = os.fsdecode(ref.stdout).strip().removeprefix("refs/heads/")
    head = base = value(root, "rev-parse", "refs/heads/" + target)
    resolution = origin = None
    if source:
        origin = read(location(store, source["rid"]), project)
        if origin["status"] != "conflict" or origin["commit"] != source["commit"] or origin["target"] != target:
            raise ReviewError("檔案剛剛又改過了，請再選一次。")
    now = content(root)
    if now != value(root, "rev-parse", head + "^{tree}") or origin and not contains(root, origin["base"], head):
        # Everyone starts from what the person sees, including changes that are not committed.
        # Only the copies use this commit. It never joins the person's branch.
        base = value(root, "commit-tree", now, "-p", origin["base"] if origin else head, "-m", "Folder content at the start")
    if origin:
        trial = git(root, "merge-tree", "--write-tree", "--name-only", "-z", base, origin["commit"], check=False)
        if trial.returncode not in (0, 1):
            raise ReviewError("現在沒辦法把兩邊放在一起，請再試一次。")
        resolution = os.fsdecode(trial.stdout.split(b"\0")[0])
    made = []
    try:
        for agent, folder in folders.items():
            folder.mkdir(mode=0o700, parents=True, exist_ok=False)
            rid = ids[agent]
            meta = dict(id=rid, agent=agent, project=str(project), root=str(root),
                        relative=str(project.relative_to(root)), target=target, base=base, head=head,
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
            raise ReviewError("這一版已經做完了。")
        tree = checkout(folder, meta)
        cwd = (tree / meta["relative"]).resolve()
        if not cwd.is_relative_to(tree.resolve()) or not cwd.is_dir():
            raise ReviewError("這個資料夾裡沒有可以改的檔案，先放一個再試。")
        yield str(cwd), lease.fileno()


def launch_info(store, project, rid):
    """The gate, never the client, resolves a writer's directory and source."""
    folder = location(store, rid)
    meta = read(folder, project)
    tree = checkout(folder, meta)
    cwd = (tree / meta["relative"]).resolve()
    if not cwd.is_relative_to(tree.resolve()) or not cwd.is_dir() or tree.is_symlink():
        raise ReviewError("找不到這一版的資料夾，請再試一次。")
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
        raise ReviewError("等你同意的時候，內容換過了，所以先停下來。請再送一次。")
    if check_target:
        if (value(meta["root"], "symbolic-ref", "HEAD") != "refs/heads/" + meta["target"]
                or value(meta["root"], "rev-parse", "HEAD") != meta.get("head", base)):
            raise ReviewError("等你同意的時候，內容換過了，所以先停下來。請再送一次。")
        if meta.get("resolves"):
            origin = read(location(store, meta["resolves"]), project)
            if origin["status"] != "conflict" or origin["commit"] != meta["source_commit"]:
                raise ReviewError("檔案剛剛又改過了，請再選一次。")


def freeze(folder, meta):
    if meta["status"] != "writing":
        return
    with lock(folder / "writer.lock", block=False):
        tree = checkout(folder, meta)
        if not tree.is_dir() or value(tree, "symbolic-ref", "HEAD") != "refs/heads/" + meta["branch"]:
            raise ReviewError("這一版的資料夾被動過，先幫你留著，沒有放進來。")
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
                raise ReviewError("這一版的資料夾被動過，先幫你留著，沒有放進來。")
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
        meta.update(status="conflict" if markers else "ready", commit=commit, tree=content)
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
                raise ReviewError("這一版做完後又被改過，先幫你留著。")
            if not checkout_is_clean(tree):
                raise ReviewError(f"這一版的副本裡還有別的檔案，先幫你留著。不需要的話，刪掉後再按「再清一次副本」。位置：{tree}")
            git(root, "worktree", "remove", str(tree))
        if git(root, "show-ref", "--verify", "--quiet", ref, check=False).returncode == 0:
            if ("branch " + ref) in value(root, "worktree", "list", "--porcelain").splitlines():
                raise ReviewError("這一版的副本還有別的程式在用，先幫你留著。")
            git(root, "update-ref", "-d", ref, meta["commit"])
        meta.update(cleaned=True)
        meta.pop("cleanup_error", None)
    except (ReviewError, OSError) as exc:
        meta["cleanup_error"] = str(exc)
    save(folder, meta)


STUCK = "現在沒辦法放進你的資料夾，請再按一次「用這一版」。"


def try_merge(root, ours, theirs):
    """The merged tree and no conflicts, or None and the clashing files. Touches no index or files."""
    trial = git(root, "merge-tree", "--write-tree", "--name-only", "-z", ours, theirs, check=False)
    fields = trial.stdout.split(b"\0")
    if trial.returncode == 1 and fields[0]:
        return None, [os.fsdecode(p) for p in fields[1:fields.index(b"", 1)]]
    if trial.returncode:
        raise ReviewError(STUCK)
    return os.fsdecode(fields[0]), []


def integrate(folder, meta):
    root, target, base, commit = meta["root"], meta["target"], meta["base"], meta["commit"]
    ref = "refs/heads/" + target
    if value(root, "symbolic-ref", "-q", "HEAD") != ref:
        raise ReviewError(f"這個資料夾換到別的分支了，請先切回 {target}。")
    head = value(root, "rev-parse", "HEAD")
    if commit == base or contains(root, commit, head):
        return True  # empty result, or a retry after the fast-forward succeeded
    gitdir = Path(value(root, "rev-parse", "--absolute-git-dir"))
    if any((gitdir / name).exists() for name in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD",
                                                  "rebase-apply", "rebase-merge", "sequencer")):
        raise ReviewError("這個資料夾有還沒做完的整理，先完成再按一次「用這一版」。")
    clashes = []
    # A clean start does not mean the folder is still clean when a version is chosen.
    # Include unstaged edits and new files, and leave the real index untouched.
    if contains(root, base, head) and not git(
            root, "--no-optional-locks", "status", "--porcelain", "-z", "--untracked-files=normal").stdout:
        merged, clashes = try_merge(root, head, commit)
        if merged:
            result = commit if head == base else value(root, "commit-tree", merged, "-p", head, "-p", commit,
                                                       "-m", f"Merge {meta['agent']} worktree into {target}")
            if value(root, "symbolic-ref", "HEAD") != ref or value(root, "rev-parse", "HEAD") != head:
                raise ReviewError("資料夾剛剛改變了，請再按一次「用這一版」。")
            if git(root, "-c", "merge.autostash=false", "merge", "--ff-only", "--no-overwrite-ignore", result,
                   check=False).returncode == 0:
                return True
    if not clashes:
        # The folder holds changes that are not committed. Lay the version over them and leave
        # committing to the person. Their content is compared with what the version started from.
        now = content(root)
        mine = value(root, "commit-tree", now, "-p", base, "-m", "Folder content when choosing")
        merged, clashes = try_merge(root, mine, commit)
    if clashes:
        meta.update(status="conflict", conflicts=clashes)
        save(folder, meta)
        return False
    # A new file may share its name with one Git was told to ignore. That one is not ours to replace.
    new = git(root, "diff-tree", "-r", "-z", "--name-only", "--no-renames", "--diff-filter=A", now, merged).stdout
    taken = [name for name in map(os.fsdecode, new.split(b"\0")[:-1]) if os.path.lexists(os.path.join(root, name))]
    if taken:
        raise ReviewError("資料夾裡已經有同名的檔案：" + "、".join(taken) + "。先移走或改名，再按一次「用這一版」。")
    # All or nothing: apply checks every file before it writes the first one.
    patch = git(root, "diff-tree", "-r", "-p", "--binary", "--full-index", "--no-renames", "--no-ext-diff",
                "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/", now, merged).stdout
    if patch and git(root, "apply", "--whitespace=nowarn", "--no-ignore-whitespace", data=patch, check=False).returncode:
        raise ReviewError(STUCK)
    return True


def unchanged_since_prepare(meta):
    # A conflict checkout is seeded with the trial merge, including its markers.
    if meta.get("resolution_tree"):
        return value(meta["root"], "rev-parse", meta["commit"] + "^{tree}") == meta["resolution_tree"]
    return meta["commit"] == meta["base"]


_PICTURES = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp", ".gif": "gif"}


def snapshot_file(meta, path, limit):
    """Only regular blobs from the reviewed commit. Never follow a link or read a checkout."""
    entry = git(meta["root"], "ls-tree", "-z", "-l", meta["commit"], "--", path, check=False).stdout
    fields = entry.partition(b"\t")[0].split()
    if len(fields) != 4 or fields[0] not in (b"100644", b"100755") or not fields[3].isdigit():
        return None
    if int(fields[3]) > limit:
        return None
    data = git(meta["root"], "cat-file", "blob", fields[2].decode("ascii"), check=False)
    if data.returncode:
        return None
    suffix = Path(path).suffix.lower()
    if suffix in _PICTURES:
        return {"kind": "image", "data": "data:image/" + _PICTURES[suffix] + ";base64," +
                base64.b64encode(data.stdout).decode("ascii")}
    if b"\0" in data.stdout:
        return None
    try:
        text = data.stdout.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    kind = {".html": "html", ".htm": "html", ".md": "markdown", ".markdown": "markdown"}.get(suffix, "text")
    return {"kind": kind, "data": text}


class PreviewAssets(HTMLParser):
    """Only explicit stylesheet/image references from inside the selected project."""
    def __init__(self, path, project):
        super().__init__()
        self.directory = os.path.dirname(path)
        self.project = Path(project)
        self.paths = {}

    def handle_starttag(self, tag, attrs):
        if len(self.paths) >= 8 or tag not in ("link", "img"):
            return
        attrs = dict(attrs)
        if tag == "link" and "stylesheet" not in (attrs.get("rel") or "").lower().split():
            return
        raw = attrs.get("href" if tag == "link" else "src") or ""
        key = re.split(r"[?#]", raw, maxsplit=1)[0].removeprefix("./")
        name = unquote(key)
        if (not name or len(name) > 1024 or name.startswith("/") or ":" in name or "\\" in name
                or any(ord(c) < 32 for c in name)):
            return
        suffix = Path(name).suffix.lower()
        if suffix not in ((".css",) if tag == "link" else _PICTURES):
            return
        target = Path(os.path.normpath(os.path.join(self.directory, name)))
        if ".." not in target.parts and target.is_relative_to(self.project):
            self.paths[key] = str(target)


def snapshot_preview(meta, path):
    limit = 1024 * 1024 if Path(path).suffix.lower() in _PICTURES else 256 * 1024
    result = snapshot_file(meta, path, limit)
    if not result or result["kind"] != "html":
        return result
    assets = result["assets"] = {}
    parser = PreviewAssets(path, meta["relative"])
    try:
        parser.feed(result["data"])
        parser.close()
    except (AssertionError, ValueError):
        return result  # A malformed page must still have a readable diff.
    remaining = 1024 * 1024
    for key, other in parser.paths.items():
        # Links, the live checkout and the network never participate in a preview.
        asset = snapshot_file(meta, other, remaining)
        if asset:
            size = len(asset["data"].encode())
            if size <= remaining:
                assets[key] = asset["data"]
                remaining -= size
    return result


def review(store, project, rid, action, *, commit=None, path=None, cancel_unstarted=False):
    folder = location(store, rid)
    if not folder.is_dir():
        raise ReviewError("找不到這一版，可能已經清掉了。")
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
            paths = [f["path"] for f in changed(meta)]
            if path not in paths:
                raise ReviewError("這一版沒有改到這個檔案。")
            patch = git(meta["root"], "diff", "--no-ext-diff", "--no-textconv", "--no-renames",
                        "--no-color", meta["base"], meta["commit"], "--", path).stdout
            return {"diff": patch.decode("utf-8", "replace"), "commit": meta["commit"],
                    "snapshot": snapshot_preview(meta, path)}
        if action in ("merge", "discard"):
            if commit != meta["commit"]:
                raise ReviewError("這一版剛剛更新過，請再看一次。")
            if action == "merge" and meta.get("unresolved"):
                raise ReviewError("撞到的地方還沒整理好，請再請夥伴整理一次，或先不用這一版。")
            desired = "merged" if action == "merge" else "discarded"
            if meta["status"] in ("merged", "discarded") and meta["status"] != desired:
                raise ReviewError("這一版已經選過了。")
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
            raise ReviewError("沒有這個動作")
        return dict(public(meta), files=changed(meta))
