"""Read-only, bounded access to Git path history, index and worktree names."""
import os
from pathlib import Path
import re
import subprocess
import threading

_MAX_BYTES = 16 * 1024 * 1024
_MAX_LIMIT = 5000
_ID = re.compile(rb"![0-9a-f]{12,64}\Z")


def _git_program(search=None):
    """What to start as Git. Windows would prefer a git.exe in the current folder, which can be the repository."""
    if search is None and os.name != "nt":
        return "git"
    for folder in (os.environ.get("PATH", "") if search is None else search).split(os.pathsep):
        path = os.path.join(folder.strip('"'), "git.exe")
        if os.path.isabs(path) and os.path.isfile(path):
            return path
    raise ValueError("Git is not installed or is not on PATH.")


def _git(repo, *args, check=True):
    # Explicit -C means inherited GIT_DIR, GIT_INDEX_FILE, etc. must not redirect
    # us to a different repository. Prevent lazy fetching, prompts, optional
    # index writes, replacement objects, hooks and external diff/filter drivers.
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1",
               GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="",
               GIT_PROTOCOL_FROM_USER="0", GIT_NO_REPLACE_OBJECTS="1",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               LC_ALL="C")
    cmd = [_git_program(), "-C", str(repo), "--no-pager",
           "-c", "core.fsmonitor=false", "-c", "core.hooksPath=" + os.devnull,
           "-c", "submodule.recurse=false", *args]
    try:
        with subprocess.Popen(cmd, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              env=env) as proc:
            timer = threading.Timer(60, proc.kill)
            timer.daemon = True
            timer.start()
            try:
                output = proc.stdout.read(_MAX_BYTES + 1)
                if len(output) > _MAX_BYTES:
                    raise ValueError("Git output exceeds 16 MiB; use a smaller history limit.")
                status = proc.wait(timeout=60)
            except BaseException:
                proc.kill()
                raise
            finally:
                timer.cancel()
    except FileNotFoundError as err:
        raise ValueError("Git is not installed or is not on PATH.") from err
    except (OSError, subprocess.TimeoutExpired) as err:
        raise ValueError("Could not read the local Git repository.") from err
    if check and status:
        raise ValueError("Git could not read local repository history or index.")
    return status, output


def _paths(data):
    if not data:
        return []
    tokens = data.split(b"\0")
    if b"" in tokens:
        raise ValueError("Empty pathname in Git output.")
    return list(dict.fromkeys(t.decode("utf-8", "surrogateescape") for t in tokens))


def _parse_log(raw):
    """-z forbids NUL inside names. Three NULs separate commits, even empty ones."""
    if not raw:
        return []
    if not (raw.startswith(b"\0") and raw.endswith(b"\0")):
        raise ValueError("Truncated Git log.")
    events = []
    for record in raw[1:-1].split(b"\0\0\0"):
        marker, sep, body = record.partition(b"\0")
        if not _ID.fullmatch(marker):
            raise ValueError("Invalid commit ID in Git log.")
        if sep and (not body.startswith(b"\n") or len(body) == 1):
            raise ValueError("Bad Git record separator.")
        # Git supplies one LF. A second LF belongs to the first path.
        events.append({"id": marker[1:].decode("ascii"), "files": _paths(body[1:])})
    return events


def _worktree(repo):
    root = Path(repo).expanduser().resolve()
    status, inside = _git(root, "rev-parse", "--is-inside-work-tree", check=False)
    if status:
        raise ValueError("Git could not determine a local working tree. Run from your project folder or pass its path. "
                         "If already there, check that Git can read it.")
    if inside.strip() != b"true":
        raise ValueError("Choose a local Git working tree.")
    return root


def _head(repo):
    status, raw = _git(repo, "rev-parse", "--verify", "--quiet", "HEAD^{commit}", check=False)
    if status == 0:
        oid = raw.strip()
        if not re.fullmatch(rb"[0-9a-f]{40}|[0-9a-f]{64}", oid):
            raise ValueError("Malformed Git HEAD.")
        return [oid.decode("ascii")]
    # Only an unborn branch is allowed to have no parent for the index diff.
    status, ref = _git(repo, "symbolic-ref", "-q", "HEAD", check=False)
    if status == 0 and ref.startswith(b"refs/heads/"):
        name = os.fsdecode(ref.rstrip(b"\n"))
        present, _ = _git(repo, "show-ref", "--verify", "--quiet", name, check=False)
        if present == 1:
            return []
    raise ValueError("Could not resolve HEAD to a local commit.")


_NAME_ONLY = ("--name-only", "-z", "--no-renames", "--no-color", "--no-relative",
              "--no-ext-diff", "--no-textconv", "--ignore-submodules=none")


def read_repo(repo, limit=500):
    """Read the index and the last N first-parent events against the same HEAD."""
    if type(limit) is not int or not 1 <= limit <= _MAX_LIMIT:
        raise ValueError("History limit must be an integer from 1 to 5000.")
    repo = _worktree(repo)
    head = _head(repo)
    log = b""
    if head:
        _, log = _git(repo, "log", *_NAME_ONLY, "--first-parent", "--diff-merges=first-parent",
                      "--root", "--no-show-signature", "--no-notes", "--reverse",
                      "--format=format:%x00!%h%x00", "--abbrev=12", "-n", str(limit), *head, "--")
    _, staged = _git(repo, "diff", "--cached", *_NAME_ONLY, *head, "--")
    return _parse_log(log), _paths(staged.removesuffix(b"\0"))


def tracked_paths(repo):
    _, index = _git(_worktree(repo), "ls-files", "--cached", "-z", "--full-name", "--", ":/")
    return set(_paths(index.removesuffix(b"\0")))


def unstaged_paths(repo):
    """Tracked paths changed since staging, including deletions and partial edits.

    Git may compare file contents locally, but returns only names. Don't enter
    submodules or report untracked files.
    """
    repo = _worktree(repo)
    # Even ls-files -m can run a clean filter to check a touched file.
    # Disabling the filter would compare raw bytes against the filtered index
    # and wrongly flag clean files, so decline worktree mode instead.
    status, _ = _git(repo, "config", "--includes", "--name-only", "--get-regexp",
                     r"^filter\..*\.(clean|process)$", check=False)
    if status == 0:
        raise ValueError("Local Git filters configured; run without --worktree.")
    if status != 1:
        raise ValueError("Could not check the repository for Git filters.")
    # Unlike git diff, ls-files -m checks for stat-only changes without
    # refreshing the on-disk index. Missing paths also count as modified.
    _, changed = _git(repo, "ls-files", "--modified", "-z", "--full-name", "--", ":/")
    return set(_paths(changed.removesuffix(b"\0")))


def _excludes(repo):
    """The user's global ignore file, which _git's clean config would hide."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    try:
        done = subprocess.run([_git_program(), "-C", str(repo), "config", "--path", "--get", "core.excludesFile"],
                              env=env, capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as err:
        raise ValueError("Could not read the Git ignore settings.") from err
    value = os.fsdecode(done.stdout.removesuffix(b"\n"))
    return ["-c", "core.excludesFile=" + value] if value else []


def untracked_paths(repo):
    """Names only. Honor the repository's and the user's ignore rules."""
    repo = _worktree(repo)
    _, names = _git(repo, *_excludes(repo), "ls-files", "--others", "--exclude-standard",
                    "-z", "--full-name", "--", ":/")
    return set(_paths(names.removesuffix(b"\0")))
