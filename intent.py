"""Path-only checkpoints for reviewing an exact intended patch before committing."""
import hashlib
import json
import os
from pathlib import Path
import re

from gitio import _git, _head, _paths, _worktree, _NAME_ONLY, tracked_paths, unstaged_paths


_MAX_SNAPSHOT = 16 * 1024 * 1024


def _git_path(repo, *args):
    _, raw = _git(repo, "rev-parse", "--path-format=absolute", *args)
    if not raw.endswith(b"\n"):
        raise ValueError("Malformed Git directory.")
    return Path(os.fsdecode(raw[:-1])).resolve()


def _state(repo):
    root = _git_path(_worktree(repo), "--show-toplevel")
    head = _head(root)
    _, conflicts = _git(root, "ls-files", "--unmerged", "-z")
    if conflicts:
        raise ValueError("Resolve the unmerged index entries before checking intent.")
    _, names = _git(root, "diff", "--cached", *_NAME_ONLY, *head, "--")
    staged = set(_paths(names.removesuffix(b"\0")))
    dirty = unstaged_paths(root)
    if head != _head(root):
        raise ValueError("HEAD changed while reading the checkpoint.")
    worktree = hashlib.sha256(os.fsencode(str(root))).hexdigest()
    return root, dict(version=1, worktree=worktree, head=head[0] if head else None,
                      staged=sorted(staged), unstaged=sorted(dirty))


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("Duplicate field in intent snapshot.")
        result[key] = value
    return result


def _valid_paths(value):
    return (isinstance(value, list) and all(
        isinstance(path, str) and "\0" not in path and
        all(part not in ("", ".", "..") for part in path.split("/"))
        for path in value) and len(set(value)) == len(value))


def _read(filename):
    path = Path(filename).expanduser()
    if not path.is_file():
        raise ValueError("Choose a regular intent snapshot file.")
    with path.open("rb") as stream:
        data = stream.read(_MAX_SNAPSHOT + 1)
    if len(data) > _MAX_SNAPSHOT:
        raise ValueError("Intent snapshot exceeds 16 MiB.")
    try:
        state = json.loads(data, object_pairs_hook=_unique)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as err:
        raise ValueError("Invalid intent snapshot JSON.") from err
    keys = {"version", "worktree", "head", "staged", "unstaged"}
    if (not isinstance(state, dict) or set(state) != keys or
            type(state["version"]) is not int or state["version"] != 1 or
            not isinstance(state["worktree"], str) or
            not re.fullmatch(r"[0-9a-f]{64}", state["worktree"]) or
            (state["head"] is not None and
             (not isinstance(state["head"], str) or
              not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", state["head"]))) or
            not _valid_paths(state["staged"]) or not _valid_paths(state["unstaged"])):
        raise ValueError("Malformed intent snapshot.")
    return state


def capture(repo, filename):
    """Record the edited paths in an exclusive new file (0600 on POSIX)."""
    root, state = _state(repo)
    staged, dirty = set(state["staged"]), set(state["unstaged"])
    expected = staged | dirty
    target = Path(filename).expanduser()
    resolved = target.resolve()
    for directory in (root / ".git", _git_path(root, "--absolute-git-dir"),
                      _git_path(root, "--git-common-dir")):
        if resolved == directory or directory in resolved.parents:
            raise ValueError("Choose a snapshot path outside Git's internal files.")
    # Avoid recreating a deliberately deleted source file as a checkpoint.
    if root in resolved.parents:
        relative = resolved.relative_to(root).as_posix()
        if relative in tracked_paths(root) | expected:
            raise ValueError("Choose a snapshot path outside tracked project files.")
    payload = (json.dumps(state, ensure_ascii=True, indent=2) + "\n").encode("ascii")
    if len(payload) > _MAX_SNAPSHOT:
        raise ValueError("Intent snapshot exceeds 16 MiB.")
    with open(target, "xb", opener=lambda path, flags: os.open(path, flags, 0o600)) as stream:
        stream.write(payload)
    return dict(head=state["head"], expected=sorted(expected), staged=state["staged"],
                unstaged=state["unstaged"], partial=sorted(staged & dirty))


def verify(repo, filename):
    """Compare the intended set against the current index, never file contents."""
    snapshot = _read(filename)
    _, state = _state(repo)
    if state["head"] != snapshot["head"] or state["worktree"] != snapshot["worktree"]:
        raise ValueError("Stale intent snapshot: HEAD or working tree differs.")
    expected = set(snapshot["staged"]) | set(snapshot["unstaged"])
    staged, dirty = set(state["staged"]), set(state["unstaged"])
    missing, partial, extra = expected - staged, expected & staged & dirty, staged - expected
    return dict(ok=not (missing or partial or extra), head=state["head"],
                expected=sorted(expected), staged=state["staged"], missing=sorted(missing),
                partial=sorted(partial), extra=sorted(extra))
