"""Opt-in source context from Git blobs, never from working-tree files."""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import threading

from gitio import _git, _git_program, _head, _paths, _worktree, _NAME_ONLY


_MAX_BLOB = 256 * 1024
_MAX_TOTAL = 32 * 1024 * 1024
_MAX_FILES = 20000
_OID = re.compile(rb"[0-9a-f]{40}|[0-9a-f]{64}")
_REGULAR = {b"100644", b"100755"}
_SUFFIX = frozenset("""
py pyi js jsx ts tsx mjs cjs vue svelte c h cc hh cpp hpp cxx hxx
java kt kts scala rs go rb cs ex exs php swift lua ocaml ml mli
sh bash zsh fish ps1 pl pm r hs erl hrl clj cljs groovy gradle
proto thrift graphql gql sql html htm css scss sass less xml
toml yaml yml json jsonc ini cfg conf properties cmake mk bazel bzl
md mdx rst adoc txt tex ipynb
""".split())
_EXACT = frozenset("""
Makefile GNUmakefile Dockerfile Containerfile CMakeLists.txt Rakefile
Gemfile Vagrantfile BUILD WORKSPACE LICENSE COPYING README CHANGELOG
.gitignore .gitattributes .editorconfig .dockerignore
""".lower().split())


def eligible(path):
    """Conservative source, build, configuration and documentation names."""
    basename = path.rsplit("/", 1)[-1].lower()
    return basename in _EXACT or basename.rpartition(".")[2] in _SUFFIX


def _records(raw):
    if not raw:
        return []
    if not raw.endswith(b"\0"):
        raise ValueError("Incomplete Git path inventory.")
    return raw[:-1].split(b"\0")


def _entry(raw, index):
    header, sep, pathname = raw.partition(b"\t")
    fields = header.split(b" ")
    if not sep or not pathname or len(fields) != 3:
        raise ValueError("Invalid Git path inventory.")
    if index:
        mode, oid, stage = fields
        if stage != b"0":
            raise ValueError("Resolve the unmerged index before reviewing staged files.")
    else:
        mode, kind, oid = fields
        if mode in _REGULAR and kind != b"blob":
            raise ValueError("Invalid regular file in Git tree.")
    if not _OID.fullmatch(oid) or not re.fullmatch(rb"[0-7]{6}", mode):
        raise ValueError("Invalid Git object ID or mode.")
    path = pathname.decode("utf-8", "surrogateescape")
    if any(part in ("", ".", "..") for part in path.split("/")):
        raise ValueError("Invalid Git pathname.")
    return path, (mode, oid)


def _inventory(raw, index):
    result = {}
    for row in _records(raw):
        path, item = _entry(row, index)
        if path in result:
            raise ValueError("Duplicate Git pathname.")
        result[path] = item
    return result


def _batch(repo, args, ids, limit):
    """Read bounded subprocess output; stdin is validated full blob IDs only."""
    if not ids:
        return b""
    if any(not _OID.fullmatch(oid) for oid in ids):
        raise ValueError("Invalid Git object ID.")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1",
               GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="",
               GIT_PROTOCOL_FROM_USER="0", GIT_NO_REPLACE_OBJECTS="1",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, LC_ALL="C")
    cmd = [_git_program(), "-C", str(repo), "--no-pager",
           "-c", "core.fsmonitor=false", "-c", "core.hooksPath=" + os.devnull,
           "-c", "submodule.recurse=false", "-c", "protocol.allow=never",
           "cat-file", *args]
    try:
        # A temporary input file contains only IDs. No source text is written
        # to disk; avoiding two active pipes simplifies bounded batch reads.
        with tempfile.TemporaryFile() as request:
            request.write(b"\n".join(ids) + b"\n")
            request.seek(0)
            with subprocess.Popen(cmd, stdin=request, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, env=env) as proc:
                timer = threading.Timer(60, proc.kill)
                timer.daemon = True
                timer.start()
                try:
                    output = proc.stdout.read(limit + 1)
                    if len(output) > limit:
                        raise ValueError("Git object output exceeds the content limit.")
                    if proc.wait(timeout=60):
                        raise ValueError("Git could not read local blob objects.")
                except BaseException:
                    proc.kill()
                    raise
                finally:
                    timer.cancel()
                return output
    except (OSError, subprocess.TimeoutExpired) as err:
        raise ValueError("Could not read local Git objects.") from err


def _sizes(repo, ids, skip_missing=False):
    """Blob sizes. A partial clone may lack some; `skip_missing` leaves those out."""
    output = _batch(repo, ("--batch-check",), ids, len(ids) * 128)
    if ids and not output.endswith(b"\n"):
        raise ValueError("Incomplete Git object size inventory.")
    rows = output.splitlines()
    if len(rows) != len(ids):
        raise ValueError("Incomplete Git object size inventory.")
    sizes = {}
    for oid, row in zip(ids, rows):
        fields = row.split(b" ")
        if skip_missing and fields == [oid, b"missing"]:
            continue
        if (len(fields) != 3 or fields[0] != oid or fields[1] != b"blob" or
                not re.fullmatch(rb"[0-9]{1,20}", fields[2])):
            raise ValueError("Missing or invalid local Git blob.")
        sizes[oid] = int(fields[2])
    return sizes


def _texts(repo, sizes):
    ids = sorted(sizes)
    limit = sum(sizes.values()) + 128 * len(ids)
    output = _batch(repo, ("--batch",), ids, limit)
    position = 0
    texts = {}
    for oid in ids:
        size = sizes[oid]
        header = oid + b" blob " + str(size).encode("ascii") + b"\n"
        if not output.startswith(header, position):
            raise ValueError("Git object size or identity changed while reading.")
        position += len(header)
        data = output[position:position + size]
        position += size
        if output[position:position + 1] != b"\n":
            raise ValueError("Incomplete Git blob.")
        position += 1
        if b"\0" in data:
            continue
        try:
            texts[oid] = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
    if position != len(output):
        raise ValueError("Unexpected Git object output.")
    return texts


def _snapshot(repo, staged, option):
    head = _head(repo)
    _, raw_index = _git(repo, "ls-files", "--stage", "-z", "--full-name", "--", ":/")
    _, raw_staged = _git(repo, "diff", "--cached", *_NAME_ONLY, *head, "--")
    staged = set(staged)
    if staged != set(_paths(raw_staged.removesuffix(b"\0"))):
        raise ValueError(f"Staging changed before reading {option}; rerun the review.")
    index = _inventory(raw_index, True)
    previous = {}
    if head and staged:
        _, raw_tree = _git(repo, "ls-tree", "-r", "-z", "--full-tree", head[0])
        previous = _inventory(raw_tree, False)
    changes = {}
    for path in sorted(staged):
        if not eligible(path):
            continue
        old, new = previous.get(path), index.get(path)
        if not old and not new:
            raise ValueError("Staged path is absent from both Git trees.")
        if any(entry and entry[0] not in _REGULAR for entry in (old, new)):
            continue
        changes[path] = (old[1] if old else None, new[1] if new else None)
    return head, raw_index, index, changes


def _verify(repo, head, raw_index, option):
    _, current = _git(repo, "ls-files", "--stage", "-z", "--full-name", "--", ":/")
    if current != raw_index or _head(repo) != head:
        raise ValueError(f"HEAD or index changed while reading {option}; rerun the review.")


def staged_python(repo, staged):
    """Only before/after blobs for changed Python consumers, including new ones."""
    with python_sources(repo, staged) as (changes, _):
        return changes


@contextmanager
def python_sources(repo, staged):
    """Provide import consumers and an optional initializer reader from one index."""
    repo = _worktree(repo)
    head, raw, index, changes = _snapshot(repo, staged, "--include-new")
    pairs = {path: pair for path, pair in changes.items() if path.endswith(".py") and pair[1]}
    sizes = _sizes(repo, sorted({oid for pair in pairs.values() for oid in pair if oid}))
    texts = _texts(repo, {oid: size for oid, size in sizes.items() if size <= _MAX_BLOB})
    texts[None] = ""
    consumers = {path: (texts[old], texts[new]) for path, (old, new) in pairs.items()
                 if old in texts and new in texts}

    def initializers(paths):
        selected = {path: index[path][1] for path in paths
                    if path.endswith("/__init__.py") and path in index
                    and index[path][0] in _REGULAR}
        if len(selected) > 32:
            return {}
        missing = sorted(set(selected.values()) - sizes.keys())
        if missing:
            extra = _sizes(repo, missing)
            texts.update(_texts(repo, {oid: size for oid, size in extra.items() if size <= _MAX_BLOB}))
        return {path: texts[oid] for path, oid in selected.items() if oid in texts}

    yield consumers, initializers
    _verify(repo, head, raw, "--include-new")


def regular_paths(repo, names):
    """Check only the metadata of suggested paths, without following links."""
    if not names:
        return set()
    _, top = _git(_worktree(repo), "rev-parse", "--show-toplevel")
    root = Path(os.fsdecode(top.removesuffix(b"\n")))
    if not root.is_absolute():
        raise ValueError("Cannot determine Git worktree root.")
    valid = set()
    for name in names:
        path = root
        try:
            for part in name.split("/"):
                if part in ("", ".", "..") or "\\" in part or ":" in part or "\0" in part:
                    break
                path /= part
                info = path.lstat()
                flags = getattr(info, "st_file_attributes", 0)
                if stat.S_ISLNK(info.st_mode) or flags & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    break
            else:
                if stat.S_ISREG(info.st_mode):
                    valid.add(name)
        except OSError:
            continue
    return valid


def read(repo, staged):
    """Return staged old/new UTF-8 text and eligible non-staged index text.

    Nonregular/unsupported paths, large candidates and non-text candidates are
    excluded. Unavailable blobs or oversized/non-text eligible staged changes
    fail closed. No truncated text is returned.
    """
    repo = _worktree(repo)
    staged = set(staged)
    head, raw_index, index, changes = _snapshot(repo, staged, "--content")
    candidates = {path: oid for path, (mode, oid) in index.items()
                  if path not in staged and mode in _REGULAR and eligible(path)}
    if len(candidates) + len(changes) > _MAX_FILES:
        raise ValueError("Too many eligible paths for --content (limit 20,000).")
    required = [oid for pair in changes.values() for oid in pair if oid is not None]
    sizes = _sizes(repo, sorted(set(required) | set(candidates.values())))
    if any(sizes[oid] > _MAX_BLOB for oid in required):
        raise ValueError("An eligible staged blob exceeds 256 KiB; --content not run.")
    candidates = {path: oid for path, oid in candidates.items() if sizes[oid] <= _MAX_BLOB}
    selected = required + list(candidates.values())
    # Count by path, not unique object: a reused blob still costs analysis time.
    if sum(sizes[oid] for oid in selected) > _MAX_TOTAL:
        raise ValueError("Eligible text exceeds 32 MiB; --content not run.")
    texts = _texts(repo, {oid: sizes[oid] for oid in set(selected)})
    if any(oid not in texts for oid in required):
        raise ValueError("An eligible staged blob is not UTF-8 text; --content not run.")
    _verify(repo, head, raw_index, "--content")
    return ({path: tuple(texts[oid] if oid is not None else "" for oid in pair)
             for path, pair in changes.items()},
            {path: texts[oid] for path, oid in sorted(candidates.items()) if oid in texts})
