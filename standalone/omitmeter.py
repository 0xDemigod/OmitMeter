#!/usr/bin/env python3
# MIT License
#
# Copyright (c) 2026 OmitMeter contributors
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
"""OmitMeter: a local Git change reviewer with a historical warning budget."""
import argparse
from collections import Counter, defaultdict
from itertools import permutations
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

"""Read-only, bounded access to Git path history, index and worktree names."""
import os
from pathlib import Path
import re
import subprocess
import threading

_MAX_BYTES = 16 * 1024 * 1024
_MAX_LIMIT = 5000
_ID = re.compile(rb"![0-9a-f]{12,64}\Z")


def _git(repo, *args, check=True):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1",
               GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="",
               GIT_PROTOCOL_FROM_USER="0", GIT_NO_REPLACE_OBJECTS="1",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               LC_ALL="C")
    cmd = ["git", "-C", str(repo), "--no-pager",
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
        events.append({"id": marker[1:].decode("ascii"), "files": _paths(body[1:])})
    return events


def _worktree(repo):
    root = Path(repo).expanduser().resolve()
    _, inside = _git(root, "rev-parse", "--is-inside-work-tree")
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
    status, _ = _git(repo, "config", "--includes", "--name-only", "--get-regexp",
                     r"^filter\..*\.(clean|process)$", check=False)
    if status == 0:
        raise ValueError("Local Git filters configured; run without --worktree.")
    if status != 1:
        raise ValueError("Could not check the repository for Git filters.")
    _, changed = _git(repo, "ls-files", "--modified", "-z", "--full-name", "--", ":/")
    return set(_paths(changed.removesuffix(b"\0")))


def _excludes(repo):
    """The user's global ignore file, which _git's clean config would hide."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    try:
        done = subprocess.run(["git", "-C", str(repo), "config", "--path", "--get", "core.excludesFile"],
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

def _load_conventions():
    """Companion paths inferred from names, independent of co-edit history."""
    from collections import defaultdict
    import re
    from typing import NamedTuple


    _TEST_DIRS = {"test", "tests", "__tests__", "spec", "specs"}
    _DOC_DIRS = {"doc", "docs", "documentation"}
    _LAYOUT = _TEST_DIRS | _DOC_DIRS | {"src", "source", "lib", "include", "main"}
    _GENERIC = {"index", "init", "__init__", "__main__", "main", "conftest", "readme",
                "setup", "test", "tests", "spec", "package", "mod", "lib"}
    _LANGUAGES = {
        suffix: family[0]
        for family in (
            ("py",), ("js", "jsx", "mjs", "cjs", "ts", "tsx", "vue", "svelte"),
            ("c", "cc", "cpp", "cxx"), ("java", "kt", "scala"), ("cs",), ("rs",),
            ("go",), ("swift",), ("rb",), ("php",), ("ex", "exs"), ("dart",), ("lua",),
        )
        for suffix in family
    }
    _HEADERS = {"h", "hh", "hpp", "hxx"}
    _TEST_MARKER = re.compile(r"^(?:tests?|spec)[_.-]|[_.-](?:tests?|specs?)$|(?:Tests?|Specs?)$")


    class _Companion(NamedTuple):
        path: str
        namespace: tuple
        role: str
        language: str
        explicit: bool


    def _companion(path):
        directory, _, filename = path.rpartition("/")
        name, _, ext = filename.rpartition(".")
        ext = ext.lower()
        parts = directory.split("/") if directory else []
        explicit = False
        if ext in ("po", "mo", "pyi"):
            role = ext
        elif ext in _HEADERS:
            role = "header"
        elif ext in ("rst", "md", "mdx", "adoc"):
            if parts and not _DOC_DIRS.intersection(parts):
                return None
            role = "docs"
        elif ext in _LANGUAGES:
            base = _TEST_MARKER.sub("", name, count=1)
            explicit = base != name
            role = "test" if explicit or _TEST_DIRS.intersection(parts) else "source"
            name = base
        else:
            return None
        if not name or (role not in ("po", "mo") and name.lower() in _GENERIC):
            return None
        namespace = tuple(part for part in parts if part not in _LAYOUT)
        return name, _Companion(path, namespace, role, _LANGUAGES.get(ext, ext), explicit)


    class _ConventionIndex:
        def __init__(self):
            self.by_name = defaultdict(dict)

        def update(self, paths):
            for path in paths:
                parsed = _companion(path)
                if parsed:
                    name, item = parsed
                    bucket = self.by_name[name]
                    if len(bucket) <= 64:
                        bucket[path] = item


    def build_index(tracked):
        """Reuse the index in replay; add paths only after scoring each event."""
        index = _ConventionIndex()
        index.update(tracked)
        return index


    def _relation(a, b):
        if {a.role, b.role} == {"po", "mo"}:
            if a.path.rpartition(".")[0] == b.path.rpartition(".")[0]:
                return .90, "same gettext catalog, source and compiled"
            return None
        if b.role == "source":
            a, b = b, a
        if a.role != "source":
            return None
        if b.role == "pyi" and a.language == "py":
            if a.path.rpartition(".")[0] == b.path.rpartition(".")[0]:
                return .85, "Python module and adjacent type stub"
        if b.role == "header" and a.language == "c":
            return .76, "matching C/C++ source and header"
        if b.role == "test" and a.language == b.language:
            if b.explicit:
                return .78, "matching source and test names"
            return .59, "same module name under a test directory"
        if b.role == "docs":
            return .55, "matching module and documentation names"
        return None


    def _best(item, group):
        """Return one unambiguous counterpart per role; prefer mirrored directories."""
        choices = {}
        for other in group:
            if item.role == other.role:
                continue
            match = _relation(item, other)
            if not match:
                continue
            left, right = item.namespace, other.namespace
            common = min(len(left), len(right))
            if common and left[-common:] != right[-common:]:
                if not (left[0] == right[0] and (item.explicit or other.explicit)):
                    continue
                common = 0
                match = .42, "same package and test name, different directories"
            priority = (left == right, common, match[0])
            key = other.role
            if key not in choices or priority > choices[key][0]:
                choices[key] = (priority, other, match)
            elif priority == choices[key][0]:
                choices[key] = (priority, None, None)
        return {role: (other, match) for role, (_, other, match) in choices.items() if other}


    def rank(events, staged, tracked, *, limit=10):
        """Find unstaged, tracked companions. History is scored separately."""
        if not staged or not tracked:
            return []
        index = tracked if isinstance(tracked, _ConventionIndex) else build_index(tracked)
        visible = set(staged)
        current = build_index(visible)
        result = []
        for name, sources in current.by_name.items():
            bucket = index.by_name.get(name)
            if not bucket or len(bucket) > 64 or len(sources) > 64:
                continue
            group = (bucket | sources).values()
            for source in sources.values():
                for candidate, (score, detail) in _best(source, group).values():
                    if candidate.path in visible:
                        continue
                    reverse = _best(candidate, group).get(source.role)
                    if reverse and reverse[0] == source:
                        result.append(dict(path=candidate.path, source=source.path,
                                           score=score, detail=detail))
        result.sort(key=lambda row: (-row["score"], row["path"], row["source"]))
        return result[:limit]

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
conventions = _load_conventions()
def _load_contextio():
    """Opt-in source context from Git blobs, never from working-tree files."""
    from contextlib import contextmanager
    import os
    from pathlib import Path
    import re
    import stat
    import subprocess
    import tempfile
    import threading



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
        cmd = ["git", "-C", str(repo), "--no-pager",
               "-c", "core.fsmonitor=false", "-c", "core.hooksPath=" + os.devnull,
               "-c", "submodule.recurse=false", "-c", "protocol.allow=never",
               "cat-file", *args]
        try:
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
        if sum(sizes[oid] for oid in selected) > _MAX_TOTAL:
            raise ValueError("Eligible text exceeds 32 MiB; --content not run.")
        texts = _texts(repo, {oid: sizes[oid] for oid in set(selected)})
        if any(oid not in texts for oid in required):
            raise ValueError("An eligible staged blob is not UTF-8 text; --content not run.")
        _verify(repo, head, raw_index, "--content")
        return ({path: tuple(texts[oid] if oid is not None else "" for oid in pair)
                 for path, pair in changes.items()},
                {path: texts[oid] for path, oid in sorted(candidates.items()) if oid in texts})

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
contextio = _load_contextio()
def _load_terms():
    """Look for old API symbols and values that still have consumers.

    Content is parsed, never imported or executed. Only paths and aggregate
    evidence leave this module; scores are priorities, not probabilities.
    """
    import ast
    import warnings
    from collections import Counter, defaultdict
    from dataclasses import dataclass
    import keyword
    from math import sqrt
    import re
    import sys


    _MAX_TEXT = 400_000
    _MAX_MARKERS = 100
    _MAX_OCCURRENCES = 24
    _MAX_MODULE = 1024
    _IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
    _DISTINCT = re.compile(r"(?:--[a-z][a-z0-9-]{3,}|[A-Za-z_][\w.-]{5,})\Z")
    _DECL = re.compile(r"\b(?:function|fn|func|class|struct|interface|enum|trait|def|const|let|var)"
                       r"\s+([A-Za-z_]\w*)\b")
    _CFUNC = re.compile(r"(?m)^[ \t]*(?!return\b|throw\b|raise\b|else\b|if\b|while\b)"
                        r"(?:[A-Za-z_]\w*[ \t*&]+){1,6}([A-Za-z_]\w*)[ \t]*"
                        r"\([^\n;{}]{0,400}\)[ \t]*(?:\{|;)")
    _LITERAL = re.compile(r"""(?P<q>['"])(?P<value>[^'"\\\r\n]{1,100})(?P=q)""")
    _COMMENT_OR_STRING = re.compile(
        r"""//[^\n]*|/\*[\s\S]*?\*/|\#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'""")
    _DOCS = {".md", ".rst", ".adoc", ".txt", ".mdx"}
    _GENERIC = set("self cls args kwargs main init setup run test load read write get set add "
                   "remove update parse open close name value result data options config info "
                   "create delete start stop compute process execute handler public private "
                   "return import default assert false true none class function static void "
                   "print match error raise except".split())


    @dataclass(frozen=True)
    class _Marker:
        source: str
        word: str
        kind: str
        before: object = None
        after: object = None


    def _distinct(word):
        return bool(_DISTINCT.fullmatch(word) and word.lower().strip("_") not in _GENERIC
                    and not word.startswith("__"))


    def _named(word):
        return len(word) >= 3 and not word.startswith("__") and word.isidentifier() and not keyword.iskeyword(word)


    def _suffix(path):
        return "." + path.rsplit(".", 1)[-1].lower() if "." in path.rsplit("/", 1)[-1] else ""


    def _safe_text(value):
        return isinstance(value, str) and len(value) <= _MAX_TEXT and "\0" not in value


    def _tree(path, text):
        if _suffix(path) != ".py" or not _safe_text(text):
            return None
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                return ast.parse(text)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            return None


    def _signature(node):
        a = node.args
        positional = tuple(x.arg for x in a.posonlyargs + a.args)
        return (positional, len(a.posonlyargs), len(positional) - len(a.defaults),
                bool(a.vararg), tuple(x.arg for x in a.kwonlyargs),
                tuple(x.arg for x, default in zip(a.kwonlyargs, a.kw_defaults) if default is None),
                bool(a.kwarg))


    def _accepts(sig, call):
        if any(isinstance(a, ast.Starred) for a in call.args) or any(
                k.arg is None for k in call.keywords):
            return None
        positional, posonly, required, vararg, kwonly, must_kw, kwargs = sig
        n = len(call.args)
        if n > len(positional) and not vararg:
            return False
        filled = set(positional[:n])
        for key in (k.arg for k in call.keywords):
            if key in positional[posonly:] or key in kwonly:
                if key in filled:
                    return False
                filled.add(key)
            elif not kwargs:
                return False
        return (n >= min(posonly, required)
                and all(k in filled for k in positional[:required])
                and all(k in filled for k in must_kw))


    def _definitions(tree, text, path):
        if tree:
            result = {}
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    result[node.name] = node
                elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                    for name in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                        if isinstance(name, ast.Name):
                            result[name.id] = node
            return result
        if _suffix(path) in _DOCS:
            return {}
        code = _COMMENT_OR_STRING.sub(" ", text)
        return dict.fromkeys(_DECL.findall(code) + _CFUNC.findall(code))


    def _literal_values(text, tree):
        if tree:
            return {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)
                    and isinstance(n.value, str) and _distinct(n.value)}
        return {m.group("value") for m in _LITERAL.finditer(text) if _distinct(m.group("value"))}


    def _literal_contexts(text):
        contexts = defaultdict(set)
        for line in text.splitlines():
            if len(line) > 400:
                continue
            values = [m.group("value") for m in _LITERAL.finditer(line)]
            if values:
                shape = _LITERAL.sub("@", line.strip())
                contexts[shape].update(values)
        return contexts


    def _might_export(tree, word):
        for node in ast.walk(tree):
            if isinstance(node, ast.alias) and (node.asname or node.name) in ("*", word):
                return True
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and node.id == word:
                return True
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if node.name in (word, "__getattr__"):
                    return True
            if (isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store)
                    and isinstance(node.value, ast.Attribute) and node.value.attr == "modules"):
                return True
        return False


    def _might_export_short(tree, word):
        scopes = _scope_index(tree)
        if scopes is None:
            return True
        if {word, "*", "__getattr__"} & scopes.module.bindings.keys():
            return True
        return any((isinstance(node, ast.Global) and word in node.names)
                   or (isinstance(node, ast.NamedExpr) and isinstance(node.target, ast.Name)
                       and node.target.id == word) for node in ast.walk(tree))


    def _discover(changes):
        markers = []
        remaining = set()
        for path, pair in changes.items():
            old, new = pair
            old, new = old or "", new or ""
            if not (_safe_text(old) and _safe_text(new)):
                continue
            remaining.update(_IDENTIFIER.findall(new))
        for path in sorted(changes):
            old, new = changes[path]
            old, new = old or "", new or ""
            if old == new or not (_safe_text(old) and _safe_text(new)):
                continue
            if not new and path.endswith(".py") and path[:-3] + "/__init__.py" in changes:
                continue
            before, after = _tree(path, old), _tree(path, new)
            left, right = _definitions(before, old, path), _definitions(after, new, path)
            for word in sorted(left):
                if not _named(word):
                    if (before and after and len(word) < 3 and not word.startswith("_")
                            and path.rsplit("/", 1)[-1] != "__init__.py"
                            and word not in right and not _might_export_short(after, word)):
                        markers.append(_Marker(path, word, "direct_only"))
                    continue
                if word not in right:
                    if before and after:
                        if _might_export(after, word):
                            continue
                        kind = "direct_only" if word in remaining else "removed"
                        markers.append(_Marker(path, word, kind))
                    elif not before and word not in remaining:
                        markers.append(_Marker(path, word, "removed"))
                if not before or not after or word not in right:
                    continue
                l, r = left[word], right[word]
                if isinstance(l, (ast.FunctionDef, ast.AsyncFunctionDef)) and isinstance(
                        r, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if _signature(l) != _signature(r):
                        markers.append(_Marker(path, word, "signature", _signature(l), _signature(r)))
                        continue
                if _distinct(word) and isinstance(l, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    try:
                        if type(l) is type(r) and ast.dump(l) != ast.dump(r):
                            markers.append(_Marker(path, word, "behavior"))
                    except RecursionError:
                        continue

            lv, rv = _literal_values(old, before), _literal_values(new, after)
            if rv - lv and lv - rv:
                old_context, new_context = _literal_contexts(old), _literal_contexts(new)
                replacements = set()
                for shape in old_context.keys() & new_context.keys():
                    if new_context[shape] & (rv - lv):
                        replacements.update(old_context[shape] & (lv - rv))
                for word in sorted(replacements):
                    if ("_" in word or "-" in word or "." in word) and word not in new:
                        markers.append(_Marker(path, word, "literal"))
        order = {"direct_only": 0, "removed": 0, "signature": 1, "literal": 2, "behavior": 3}
        return sorted(set(markers), key=lambda m: (len(m.word) < 3, order[m.kind], m.source, m.word))[:_MAX_MARKERS]


    def _matches_module(module, source, consumer, level=0):
        """Match explicit absolute roots or resolve dots from the importing file."""
        if not source.endswith(".py"):
            return False
        parts = source[:-3].split("/")
        if parts[-1] == "__init__":
            parts.pop()
        target = module.split(".") if module else []
        if level:
            directory = consumer.split("/")[:-1]
            if level > len(directory):
                return False
            return parts == directory[:len(directory) - level + 1] + target
        return bool(target and (parts == target or
                                (parts[:1] in (["src"], ["lib"]) and parts[1:] == target)))


    def _local_module(source, level, module, inventory):
        """Resolve exact module paths, not basename or suffix matches."""
        if len(module) > _MAX_MODULE:
            return None
        parts = module.split(".")
        if len(parts) > 32:
            return None
        if level:
            parent = source.split("/")[:-1]
            if level > len(parent) - int(parent[:1] == ["src"]):
                return None
            roots = ("/".join(parent[:len(parent) - level + 1]) + "/",)
        else:
            stdlib = getattr(sys, "stdlib_module_names", sys.builtin_module_names)
            if parts[0] in stdlib:
                return None
            if len(parts) == 1 and ("/" in source or not hasattr(sys, "stdlib_module_names")):
                return None
            roots = ("", "src/")
        stem = "/".join(parts)
        matches = [(root, root + stem + suffix) for root in roots for suffix in (".py", "/__init__.py")
                   if root + stem + suffix in inventory]
        if len(matches) != 1:
            return None
        root, path = matches[0]
        if not level and len(parts) == 1 and root:
            return None
        for i in range(1, len(parts)):
            prefix = "/".join(parts[:i])
            if any(base + prefix + ".py" in inventory or
                   (base != root and base + prefix + "/__init__.py" in inventory) for base in roots):
                return None
        return path


    def _import_paths(source, tree, inventory):
        """Only import-from members can refer to an existing package attribute."""
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    yield _local_module(source, 0, alias.name, inventory), None
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    if len(node.module) > _MAX_MODULE:
                        continue
                    yield _local_module(source, node.level, node.module, inventory), None
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    module = ".".join(filter(None, (node.module, alias.name)))
                    path = _local_module(source, node.level, module, inventory)
                    if path:
                        parent = path.removesuffix("/__init__.py").rpartition("/")[0]
                        init = parent + "/__init__.py"
                        hint = (init, alias.name) if parent and init != source and alias.name != "__init__" else None
                        yield path, hint


    def _simple_value(node):
        return isinstance(node, ast.Constant) or (
            isinstance(node, (ast.List, ast.Tuple)) and all(isinstance(item, ast.Constant) for item in node.elts))


    def _simple_bindings(body):
        """Decline the whole initializer if it might change a binding dynamically."""
        names = set()
        for node in body:
            if isinstance(node, ast.Pass) or (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)):
                continue
            if isinstance(node, ast.Assign) and _simple_value(node.value):
                if not all(isinstance(target, ast.Name) for target in node.targets):
                    return None
                names.update(target.id for target in node.targets)
            elif (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
                  and isinstance(node.annotation, (ast.Name, ast.Constant)) and _simple_value(node.value)):
                names.add(node.target.id)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if node.decorator_list or getattr(node, "type_params", None):
                    return None
                if isinstance(node, ast.ClassDef):
                    if node.bases or node.keywords or _simple_bindings(node.body) is None:
                        return None
                else:
                    defaults = node.args.defaults + node.args.kw_defaults
                    if any(value is not None and not _simple_value(value) for value in defaults):
                        return None
                    if any(arg.annotation and not isinstance(arg.annotation, (ast.Name, ast.Constant))
                           for arg in ast.walk(node.args) if isinstance(arg, ast.arg)):
                        return None
                    if node.returns and not isinstance(node.returns, (ast.Name, ast.Constant)):
                        return None
                names.add(node.name)
            else:
                return None
        return names


    def new_imports(changes, inventory, new, read_initializers=None):
        """Resolve both versions against the same paths and optional indexed exports."""
        candidates = []
        packages = set()
        for source, (old, staged) in sorted(changes.items()):
            before = _tree(source, old.removeprefix("\ufeff"))
            after = _tree(source, staged.removeprefix("\ufeff"))
            if before is None or after is None:
                continue
            current = {(p, h) for p, h in _import_paths(source, after, inventory) if p in new}
            if not current:
                continue
            paths = {p for p, _ in current}
            previous = {(p, h) for p, h in _import_paths(source, before, inventory) if p in paths}
            added = current - previous
            if added:
                changed = {p for p, _ in added}
                previous = {(p, h) for p, h in previous if p in changed}
                candidates.append((source, previous, added))
                packages.update(h[0] for _, h in added | previous if h)
        exports = set()
        if read_initializers and packages:
            for path, text in read_initializers(packages).items():
                tree = _tree(path, text.removeprefix("\ufeff"))
                if tree:
                    exports.update((path, name) for name in _simple_bindings(tree.body) or ())

        def modules(refs):
            return {path for path, hint in refs if hint not in exports}

        found = {}
        for source, previous, current in candidates:
            for path in modules(current) - modules(previous):
                found.setdefault(path, dict(path=path, source=source, score=.95,
                                            detail="new Python import in the index",
                                            unstaged=True, untracked=True, import_match=True))
        return found


    def _qualname(node):
        parts = []
        while isinstance(node, ast.Attribute):
            parts.append(node.attr)
            node = node.value
            if len(parts) > 12:
                return None
        if not isinstance(node, ast.Name):
            return None
        return ".".join([node.id] + parts[::-1])


    def _type_helpers(tree):
        """Recognize Literal/Annotated aliases without resolving Python imports."""
        names = {"Literal": "Literal", "Annotated": "Annotated"}
        modules = {"typing", "typing_extensions"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(a.asname or a.name for a in node.names
                               if a.name in ("typing", "typing_extensions"))
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module in (
                    "typing", "typing_extensions"):
                for alias in node.names:
                    if alias.name in ("Literal", "Annotated"):
                        names[alias.asname or alias.name] = alias.name
        for module in modules:
            names[module + ".Literal"] = "Literal"
            names[module + ".Annotated"] = "Annotated"
        return names


    def _annotation_refs(tree):
        """Yield names in annotation positions, including quoted forward refs.

        Strings elsewhere are not type names. Do not descend into Literal values
        or Annotated metadata, and do not evaluate even a syntactically valid
        quoted expression.
        """
        helpers = _type_helpers(tree)

        def visit(node, depth=0):
            if node is None or depth > 24:
                return
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if len(node.value) > 1024:
                    return
                try:
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore", SyntaxWarning)
                        warnings.simplefilter("ignore", DeprecationWarning)
                        expr = ast.parse(node.value, mode="eval").body
                except (SyntaxError, ValueError, RecursionError, MemoryError):
                    return
                yield from visit(expr, depth + 1)
            elif isinstance(node, (ast.Name, ast.Attribute)):
                name = _qualname(node)
                if name is not None:
                    yield name
            elif isinstance(node, ast.Subscript):
                yield from visit(node.value, depth + 1)
                helper = helpers.get(_qualname(node.value))
                if helper == "Literal":
                    return
                if helper == "Annotated":
                    first = node.slice.elts[0] if isinstance(node.slice, ast.Tuple) and node.slice.elts else node.slice
                    yield from visit(first, depth + 1)
                else:
                    yield from visit(node.slice, depth + 1)
            elif isinstance(node, (ast.Tuple, ast.List)):
                for child in node.elts:
                    yield from visit(child, depth + 1)
            elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
                yield from visit(node.left, depth + 1)
                yield from visit(node.right, depth + 1)

        for node in ast.walk(tree):
            annotation = None
            if isinstance(node, (ast.arg, ast.AnnAssign)):
                annotation = node.annotation
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                annotation = node.returns
            if annotation is not None:
                for name in visit(annotation):
                    yield annotation, name


    def _import_binding(node, alias):
        if isinstance(node, ast.Import):
            root = alias.asname or alias.name.split(".")[0]
            return root, (0, alias.name if alias.asname else root)
        name = ".".join(filter(None, (node.module, alias.name)))
        return alias.asname or alias.name, (node.level, name)


    class _Scope:
        def __init__(self, parent=None, kind="module"):
            self.parent = parent
            self.kind = kind
            self.bindings = defaultdict(set)


    class _ScopeIndex(ast.NodeVisitor):
        """Conservative binding sets within each lexical scope, not execution order."""

        def __init__(self, tree):
            self.module = self.current = _Scope()
            self.at = {}
            self.visit(tree)

        def visit(self, node):
            self.at[id(node)] = self.current
            return super().visit(node)

        def bind(self, name, origin=None):
            self.current.bindings[name].add(origin)

        def _within(self, kind, body, args=None):
            previous = self.current
            parent = previous
            while parent is not None and parent.kind == "class":
                parent = parent.parent
            self.current = _Scope(parent, kind)
            if args is not None:
                parameters = args.posonlyargs + args.args + args.kwonlyargs
                parameters += [x for x in (args.vararg, args.kwarg) if x is not None]
                for arg in parameters:
                    self.bind(arg.arg)
            try:
                body()
            finally:
                self.current = previous

        def visit_Name(self, node):
            if isinstance(node.ctx, (ast.Store, ast.Del)):
                self.bind(node.id)

        def visit_Import(self, node):
            for alias in node.names:
                name, origin = _import_binding(node, alias)
                self.bind(name, origin)

        visit_ImportFrom = visit_Import

        def visit_FunctionDef(self, node):
            self.bind(node.name)
            for child in node.decorator_list + list(getattr(node, "type_params", ())):
                self.visit(child)
            self.visit(node.args)
            if node.returns is not None:
                self.visit(node.returns)

            def body():
                for child in node.body:
                    self.visit(child)

            self._within("function", body, node.args)

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_Lambda(self, node):
            self.visit(node.args)
            self._within("function", lambda: self.visit(node.body), node.args)

        def visit_ClassDef(self, node):
            self.bind(node.name)
            for child in node.decorator_list + node.bases + node.keywords + list(getattr(node, "type_params", ())):
                self.visit(child)

            def body():
                for child in node.body:
                    self.visit(child)

            self._within("class", body)

        def _comprehension(self, node):
            first, *rest = node.generators
            self.visit(first.iter)

            def body():
                self.visit(first.target)
                for condition in first.ifs:
                    self.visit(condition)
                for generator in rest:
                    self.visit(generator)
                if isinstance(node, ast.DictComp):
                    self.visit(node.key)
                    self.visit(node.value)
                else:
                    self.visit(node.elt)

            self._within("comprehension", body)

        visit_ListComp = visit_SetComp = visit_DictComp = visit_GeneratorExp = _comprehension

        def visit_ExceptHandler(self, node):
            if node.name:
                self.bind(node.name)
            self.generic_visit(node)

        def visit_Global(self, node):
            for name in node.names:
                self.bind(name)

        visit_Nonlocal = visit_Global

        def visit_MatchAs(self, node):
            if node.name:
                self.bind(node.name)
            self.generic_visit(node)

        visit_MatchStar = visit_MatchAs

        def visit_MatchMapping(self, node):
            if node.rest:
                self.bind(node.rest)
            self.generic_visit(node)

        def resolve(self, node, name):
            scope = self.at.get(id(node))
            while scope is not None:
                if "*" in scope.bindings:
                    return scope, {None}
                if name in scope.bindings:
                    return scope, scope.bindings[name]
                scope = scope.parent
            return None, set()


    def _scope_index(tree):
        try:
            return _ScopeIndex(tree)
        except (RecursionError, MemoryError):
            return None


    def _python_refs(tree, marker, path, annotations=None, scopes=None):
        """Return whether an old symbol is local, explicitly imported, or used."""
        word = marker.word
        explicit = defaultdict(set)
        imports = 0
        references = 0
        mismatches = 0
        if marker.kind == "literal":
            return (sum(isinstance(n, ast.Constant) and n.value == word for n in ast.walk(tree)),
                    False, 0)
        if scopes is None:
            scopes = _scope_index(tree)
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom):
                for alias in n.names:
                    local, origin = _import_binding(n, alias)
                    if alias.name == word and _matches_module(n.module, marker.source, path, n.level):
                        imports += 1
                        if scopes is not None:
                            explicit[scopes.at.get(id(n)), local].add(origin)
                    else:
                        module = ".".join(filter(None, (n.module, alias.name)))
                        if scopes is not None and _matches_module(module, marker.source, path, n.level):
                            explicit[scopes.at.get(id(n)), local + "." + word].add(origin)
            elif isinstance(n, ast.Import):
                for alias in n.names:
                    if scopes is not None and _matches_module(alias.name, marker.source, path):
                        _, origin = _import_binding(n, alias)
                        explicit[scopes.at.get(id(n)), (alias.asname or alias.name) + "." + word].add(origin)

        def imported(node, name):
            if not name or not explicit:
                return False
            scope, origins = scopes.resolve(node, name.split(".")[0])
            return bool(origins and origins <= explicit.get((scope, name), set()))

        for n in ast.walk(tree):
            load = isinstance(n, (ast.Name, ast.Attribute)) and isinstance(n.ctx, ast.Load)
            if isinstance(n, ast.Name) and load:
                references += n.id == word
            elif isinstance(n, ast.Attribute) and load:
                references += n.attr == word
            if isinstance(n, ast.Call) and marker.kind == "signature":
                if imported(n, _qualname(n.func)) and _accepts(marker.before, n) is True and (
                        _accepts(marker.after, n) is False):
                    mismatches += 1
            elif load and imported(n, _qualname(n)):
                imports += 1
        if explicit:
            if annotations is None:
                annotations = tuple(_annotation_refs(tree))
            imports += sum(imported(node, name) for node, name in annotations)
        return references, imports > 0, mismatches


    def staged_diagnostics(changes):
        """Find concrete stale bindings introduced by staged declaration removals.

        These are already-staged conflicts, not missing-path suggestions. Source
        and result paths may coincide; only counts, never names or source code,
        appear in the detail. This is intentionally restricted to known removals,
        explicit imports and forward references to a local removed declaration.
        """
        markers = [m for m in _discover(changes)
                   if m.kind in ("removed", "direct_only") and m.source.endswith(".py")]
        findings = defaultdict(list)
        for path in sorted(changes):
            old, new = changes[path]
            tree = _tree(path, new)
            if tree is None or not new.strip():
                continue
            annotations = tuple(_annotation_refs(tree))
            scopes = _scope_index(tree)
            previous = _tree(path, old)
            previous_scopes = _scope_index(previous) if previous and annotations else None
            for marker in markers:
                if path == marker.source:
                    refs = sum(name == marker.word and not scopes.resolve(node, name)[1]
                               for node, name in annotations) if scopes else 0
                else:
                    refs = 0
                    if marker.word in new:
                        refs, direct, _ = _python_refs(tree, marker, path, annotations, scopes)
                        refs = max(refs, 1) if direct else 0
                    if not refs and previous_scopes and scopes and annotations:
                        prior_names = set()
                        for node in ast.walk(previous):
                            if (isinstance(node, ast.ImportFrom)
                                    and previous_scopes.at.get(id(node)) is previous_scopes.module
                                    and _matches_module(node.module, marker.source, path, node.level)):
                                for alias in node.names:
                                    if alias.name == marker.word:
                                        name, origin = _import_binding(node, alias)
                                        if previous_scopes.module.bindings[name] == {origin}:
                                            prior_names.add(name)
                        refs = sum(name in prior_names and not scopes.resolve(node, name)[1]
                                   for node, name in annotations)
                if refs:
                    findings[path].append((marker, refs))
        rows = []
        for path, evidence in sorted(findings.items()):
            marker = evidence[0][0]
            refs = sum(min(refs, _MAX_OCCURRENCES) for _, refs in evidence)
            detail = (f"Staged code still references {len(evidence)} removed declaration(s); "
                      f"{refs} matching reference(s) in this staged file")
            rows.append(dict(path=path, source=marker.source, score=.95, detail=detail))
        return rows[:10]


    def _is_test(path):
        parts = path.lower().split("/")
        name = parts[-1]
        return (bool({"test", "tests", "__tests__", "spec", "specs"}.intersection(parts[:-1]))
                or name.startswith(("test_", "spec_")) or
                bool(re.search(r"(?:[_.-](?:test|spec)s?|Tests?)\.", name)))


    def _evidence(path, text, tree, code_counts, literal_values, marker, hits, annotations=None, scopes=None):
        kind = marker.kind
        if _suffix(path) in _DOCS:
            return (.32 if kind in ("removed", "literal") and _distinct(marker.word) else 0.,
                    hits, False)
        if tree:
            refs, imported, bad_calls = _python_refs(tree, marker, path, annotations, scopes)
            if kind == "direct_only":
                return (.95 if imported else 0., int(imported), imported)
            if kind == "removed":
                return (.95 if imported else (.65 if refs and _distinct(marker.word) else 0.),
                        max(refs, int(imported)), imported)
            if kind == "signature":
                return (.95 if bad_calls else 0., bad_calls, bool(bad_calls))
            if kind == "behavior":
                return ((.43 if imported else .26) if _is_test(path) and refs else 0.,
                        refs, imported)
            return (.71 if refs else 0., refs, False)
        if kind == "literal":
            return (.65 if marker.word in literal_values else 0., hits, False)
        if kind == "removed":
            refs = code_counts[marker.word]
            return (.64 if refs and _distinct(marker.word) else 0., refs, False)
        return 0., 0, False


    def rank(changes, files, events):
        """Rank up to ten related unchanged paths from staged before/after texts.

        Changes and files are mappings. Only files absent from changes qualify.
        Large or nontext files are skipped. The returned detail contains counts,
        not identifiers or source fragments. A strong score means concrete
        reference evidence, not a proof a file must change.
        """
        markers = _discover(changes)
        if not markers or not files:
            return []
        by_word = defaultdict(list)
        for m in markers:
            by_word[m.word].append(m)
        pattern = re.compile(r"(?<![\w-])(?:" + "|".join(map(re.escape,
                             sorted(by_word, key=lambda x: (-len(x), x)))) + r")(?![\w-])")
        df = Counter()
        alternatives = Counter()
        samples = defaultdict(list)
        for path in sorted(files):
            if path in changes:
                continue
            text = files[path]
            if not _safe_text(text):
                continue
            counts = Counter(match.group() for match in pattern.finditer(text))
            if not counts:
                continue
            df.update(counts.keys())
            tree = _tree(path, text)
            defs = _definitions(tree, text, path)
            alternatives.update(set(defs) & counts.keys())
            code_counts = Counter(m.group() for m in pattern.finditer(
                _COMMENT_OR_STRING.sub(" ", text))) if not tree else Counter()
            values = _literal_values(text, tree) if not tree else set()
            annotations = tuple(_annotation_refs(tree)) if tree else None
            scopes = _scope_index(tree) if tree else None
            for word in counts:
                for marker in by_word[word]:
                    strength, refs, direct = _evidence(path, text, tree, code_counts, values,
                                                        marker, counts[word], annotations, scopes)
                    if strength <= 0 or (word in defs and marker.kind == "signature") or (
                            word in defs and not direct and marker.kind != "literal"):
                        continue
                    found = samples[marker]
                    found.append((strength, min(refs, _MAX_OCCURRENCES), direct, path))
                    if len(found) > 24:
                        found.sort(key=lambda t: (-t[0], -t[1], t[3]))
                        del found[24:]

        coedits = Counter()
        sources = set(changes)
        targets = {record[3] for records in samples.values() for record in records}
        for event in events:
            paths = set(event["files"])
            for src in paths & sources:
                for candidate in paths & targets:
                    coedits[src, candidate] += 1

        candidates = defaultdict(list)
        for marker, records in samples.items():
            prevalence = df[marker.word]
            for base, refs, direct, path in records:
                if not direct:
                    if alternatives[marker.word] and marker.kind in ("removed", "behavior"):
                        continue
                    if prevalence > 12:
                        continue
                    base *= min(1., sqrt(2 / prevalence))
                history = coedits[marker.source, path]
                score = base + min(.045, history * .015)
                candidates[path].append((score, marker, refs, prevalence, history))

        ranked = []
        for path, evidence in candidates.items():
            evidence.sort(key=lambda e: (-e[0], e[1].source, e[1].word))
            score, marker, refs, prevalence, history = evidence[0]
            score += min(.05, .025 * (len(evidence) - 1))
            names = {"direct_only": "removed export", "removed": "removed declaration", "signature": "changed signature",
                     "literal": "removed value", "behavior": "changed declaration"}
            detail = (f"Affected terms: {len(evidence)}; references to {names[marker.kind]}: {refs} "
                      f"in this file, found in {prevalence} other paths; {history} prior co-edits")
            ranked.append(dict(path=path, source=marker.source,
                               score=round(min(.99, score), 6), detail=detail))
        return sorted(ranked, key=lambda r: (-r["score"], r["path"], r["source"]))[:10]

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
terms = _load_terms()
def _load_evidence():
    """Specific companion evidence from file contents, not identifier similarity.

    No source snippets, version values, or other text are returned. The scores
    describe evidence strength, not a calibrated omission probability.
    """
    import ast
    import warnings
    from collections import defaultdict
    import json
    import posixpath as posix
    import re
    from typing import NamedTuple


    _MAX_TEXT = 2 * 1024 * 1024
    _VERSION_TEXT = 256 * 1024
    _SEMVER = r"v?\d+\.\d+\.\d+(?:(?:-[0-9A-Za-z.-]+)|(?:\.[0-9A-Za-z.-]+)|(?:[abr]|rc)\d+)?(?:\+[0-9A-Za-z.-]+)?"
    _VERSION_ASSIGN = re.compile(
        r"^\s*(?:(?:export|const|let|var|static|final)\s+)*"
        r"(?P<key>__version__|version|(?:[A-Za-z_][A-Za-z_0-9]*_)?VERSION)"
        r"(?:\s*:\s*[A-Za-z_][A-Za-z_0-9.]*)?\s*(?:=|:)\s*"
        r"(?P<quote>[\x22\x27])(?P<value>" + _SEMVER + r")(?P=quote)\s*[;,]?"
        r"\s*(?:\#.*|//.*)?$",
        re.MULTILINE,
    )
    _KV = re.compile(r'^\s*(name|version)\s*=\s*(["\x27])([^"\x27\r\n]+)\2')
    _QUOTED = re.compile(r"""(["'])([^"'\r\n\\]{1,320})\1""")
    _PATH_TOKEN = re.compile(r"(?<![\w/.-])(?:\.{1,2}/)?[\w@.+/-]{1,280}\.[A-Za-z0-9_+-]{1,16}(?![\w/.-])")
    _MARKDOWN_LINK = re.compile(r"\]\(<?([^\s)>]+)>?(?:\s+[\"'][^\"']*[\"'])?\)")
    _DECLARATION = re.compile(
        r"\b(?:include|import|require|load|source|sources|file|files|path|paths|"
        r"src|href|asset|assets|dependency|dependencies|add_executable|"
        r"add_library|target_sources|copy|install|open|read_file)\b",
        re.I,
    )
    _GENERATED = re.compile(r"\b(?:auto[- ]?generated|generated|generation|do not edit|do not modify)\b", re.I)
    _ORIGIN = re.compile(r"\b(?:from|source|input|orig(?:in|inal)|based on)\b", re.I)
    _STRUCTURED = {".json", ".toml", ".yaml", ".yml", ".ini", ".xml", ".cmake", ".mk", ".cfg"}
    _BUILD_FILES = {"makefile", "cmakelists.txt", "build", "build.bazel", "meson.build", "rakefile"}
    _HISTORY_NAMES = {"changelog", "changes", "news", "history", "releases", "release_notes"}
    _BLOB_NAMES = {"license", "copying", "copyright", "notice"}


    class _Version(NamedTuple):
        key: str
        value: str
        package: str
        role: str


    def _text(x):
        return isinstance(x, str) and len(x) <= _MAX_TEXT and "\0" not in x


    def _historical_path(path):
        name = posix.basename(path).lower().rsplit(".", 1)[0].replace("-", "_")
        parts = {p.lower() for p in path.split("/")}
        return name in _HISTORY_NAMES or bool(parts & {"changelogs", "release-notes", "releases"})


    def _paths_for(ref, owner):
        ref = ref.strip()
        if not ref or ref.startswith("/") or re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", ref):
            return ()
        ref = ref.split("#", 1)[0]
        if "\\" in ref or not ref or "\0" in ref:
            return ()
        relative = posix.normpath(posix.join(posix.dirname(owner), ref))
        if ref.startswith("../") or ref.startswith("./") or "/" not in ref:
            names = {relative}
        else:
            names = {relative, posix.normpath(ref)}
        return tuple(sorted(p for p in names if p != ".." and not p.startswith("../")))


    def _refs(line, path, *, generated=False):
        """Recognize path declarations and actual link syntax, not arbitrary prose."""
        line = line.strip()
        if not line or len(line) > 4000:
            return ()
        markdown = _MARKDOWN_LINK.findall(line)
        is_comment = line.startswith(("#", "//", "/*", "*", "<!--", ";"))
        is_include = line.startswith("#include") or line.startswith("# include")
        if is_comment and not is_include and not generated:
            return markdown
        ext = posix.splitext(path)[1].lower()
        is_structured = ext in _STRUCTURED or posix.basename(path).lower() in _BUILD_FILES
        if generated or is_include or is_structured or _DECLARATION.search(line):
            quoted = [m.group(2) for m in _QUOTED.finditer(line)]
            return quoted + _PATH_TOKEN.findall(line) + markdown
        if ext not in (".md", ".rst", ".adoc", ".txt"):
            return [m.group(2) for m in _QUOTED.finditer(line) if "/" in m.group(2)] + markdown
        return markdown


    def _versions(path, text):
        if not _text(text) or len(text) > _VERSION_TEXT:
            return {}
        name = posix.basename(path).lower()
        if name.endswith(".json"):
            try:
                obj = json.loads(text)
            except (ValueError, RecursionError):
                return {}
            if isinstance(obj, dict):
                version, package = obj.get("version"), obj.get("name")
                if isinstance(package, str) and isinstance(version, str) and re.fullmatch(_SEMVER, version):
                    return {"version": _Version("version", version, package, "manifest")}
            return {}
        if name.endswith(".toml"):
            section = ""
            fields = defaultdict(dict)
            for line in text.splitlines():
                stripped = line.strip()
                if stripped.startswith("["):
                    section = stripped.split("#", 1)[0].strip().strip("[]")
                elif section in ("project", "package", "tool.poetry"):
                    m = _KV.match(line)
                    if m:
                        fields[section][m.group(1)] = m.group(3)
            out = {}
            for sec, row in fields.items():
                value = row.get("version", "")
                if re.fullmatch(_SEMVER, value):
                    out[sec] = _Version("version", value, row.get("name", ""), "manifest")
            return out
        if name in ("version", "version.txt", ".version"):
            value = text.strip()
            if re.fullmatch(_SEMVER, value):
                return {"version": _Version("VERSION", value, "", "version-file")}
        by_key = defaultdict(list)
        for m in _VERSION_ASSIGN.finditer(text):
            if m["key"] != "version":
                by_key[m["key"]].append(_Version(m["key"], m["value"], "", "constant"))
        return {key: values[0] for key, values in by_key.items() if len(values) == 1}


    def _version_scope(source, a, target, b):
        if a.package and b.package:
            return .94 if a.package == b.package else 0.
        sd, td = posix.dirname(source), posix.dirname(target)
        if a.role == b.role == "constant" and a.key == b.key and a.key != "VERSION":
            if sd == td:
                return .85
        if a.role == "version-file" or b.role == "version-file":
            if sd == td:
                return .88
        manifest, other = (a, target) if a.role == "manifest" else (
            (b, source) if b.role == "manifest" else (None, None))
        if manifest and manifest.package:
            version_decl = b if manifest is a else a
            if version_decl.key not in ("VERSION", "__version__") and version_decl.role != "version-file":
                return 0.
            package = manifest.package.lower().split("/")[-1].replace("-", "_")
            components = [p.lower().replace("-", "_") for p in other.split("/")[:-1]]
            if package and package in components:
                return .87
            if sd == td and (a.key == "__version__" or b.key == "__version__"):
                return .84
        return 0.


    def _py_modules(path):
        if not path.endswith(".py") or path.endswith("/__init__.py"):
            return ()
        parts = path[:-3].split("/")
        if not all(p.isidentifier() for p in parts):
            return ()
        modules = [".".join(parts)] if len(parts) > 1 else []
        if len(parts) > 2 and parts[0] in ("src", "lib"):
            modules.append(".".join(parts[1:]))
        return modules


    def _mirror(text):
        if not _text(text) or len(text) < 160:
            return False
        count = 0
        for line in text.splitlines():
            if line.strip():
                count += 1
                if count == 4:
                    return True
        return False


    def _python_imports(text):
        """Parse imports without executing any target code or matching docstrings."""
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                tree = ast.parse(text)
        except (SyntaxError, ValueError, RecursionError):
            return []
        out = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                out.extend(alias.name for alias in node.names if "." in alias.name)
            elif isinstance(node, ast.ImportFrom):
                prefix = "." * node.level
                if node.module:
                    out.append(prefix + node.module)
                elif node.level:
                    out.extend(prefix + alias.name for alias in node.names if alias.name != "*")
        return out


    def rank(changes, files, events):
        """Return up to ten specific tracked companion findings, with static details."""
        if not changes or len(changes) > 50:
            return []
        staged = set(changes)
        deleted = {p for p, (_, new) in changes.items() if new is None}
        modified = {p for p, (old, new) in changes.items()
                    if _text(old) and _text(new) and old != new and old.strip()}
        sources = deleted | modified
        if not sources:
            return []
        base_names = {posix.basename(p) for p in sources}
        gone_names = {posix.basename(p) for p in deleted}
        available = set(files) | {p for p, (_, new) in changes.items() if new is not None}
        modules = defaultdict(set)
        for source in deleted:
            if source[:-3] + "/__init__.py" in available:
                continue
            for module in _py_modules(source):
                modules[module].add(source)
        if modules:
            for path in available:
                if not modules:
                    break
                if path not in deleted and path.endswith(".py"):
                    for module in _py_modules(path):
                        modules.pop(module, None)
        module_needles = {module.rsplit(".", 1)[-1] for module in modules}
        versions = defaultdict(list)
        mirrors = defaultdict(list)
        for source in modified:
            old, new = changes[source]
            old_ver, new_ver = _versions(source, old), _versions(source, new)
            for key in old_ver.keys() & new_ver.keys():
                a, b = old_ver[key], new_ver[key]
                if a.value != b.value and a.package == b.package:
                    versions[a.value].append((source, a))
            if _mirror(old) and posix.basename(source).split(".")[0].lower() not in _BLOB_NAMES:
                mirrors[old].append(source)
        mirror_targets = defaultdict(list)
        findings = {}

        def add(target, source, score, detail):
            old = findings.get(target)
            if old is None or (-score, source, detail) < (-old["score"], old["source"], old["detail"]):
                findings[target] = dict(path=target, source=source, score=score, detail=detail)

        for target, text in files.items():
            if target in staged or not _text(text) or _historical_path(target):
                continue
            if deleted and any(name in text for name in gone_names):
                refs = defaultdict(set)
                for line in text.splitlines():
                    if not any(name in line for name in gone_names):
                        continue
                    for ref in _refs(line, target):
                        plausible = set(_paths_for(ref, target))
                        hit = plausible & deleted
                        if len(hit) == 1 and not plausible & (available - deleted):
                            refs[next(iter(hit))].add(ref)
                for source, matched in refs.items():
                    add(target, source, .97, f"{len(matched)} distinct declared path reference(s) point to a deleted file")
            if modules and target.endswith(".py") and any(name in text for name in module_needles):
                for module in _python_imports(text):
                    if module.startswith("."):
                        depth = len(module) - len(module.lstrip("."))
                        pkg = posix.dirname(target).split("/")
                        if depth > len(pkg):
                            continue
                        absolute = ".".join(pkg[:len(pkg)-depth+1] + module[depth:].split("."))
                        candidates = [absolute]
                        if absolute.startswith(("src.", "lib.")):
                            candidates.append(absolute.split(".", 1)[1])
                    else:
                        candidates = [module]
                    matches = set().union(*(modules.get(candidate, set()) for candidate in candidates))
                    if len(matches) == 1:
                        add(target, next(iter(matches)), .93, "Python import points to a deleted module")
            header = text[:8192]
            if any(name in header for name in base_names) and _GENERATED.search(header):
                for line in header.splitlines()[:60]:
                    if not _ORIGIN.search(line):
                        continue
                    for ref in _refs(line, target, generated=True):
                        plausible = set(_paths_for(ref, target))
                        matches = plausible & sources
                        if len(matches) == 1 and not plausible & (available - sources):
                            add(target, next(iter(matches)), .90, "generated-file header names changed source")
            if versions and not {"fixture", "fixtures", "snapshot", "snapshots"}.intersection(target.split("/")) and any(value in text for value in versions):
                for target_v in _versions(target, text).values():
                    for source, source_v in versions.get(target_v.value, ()):
                        score = _version_scope(source, source_v, target, target_v)
                        if score:
                            add(target, source, score, "matching version declaration still uses the previous version")
            if mirrors and text in mirrors:
                if posix.basename(target).split(".")[0].lower() not in _BLOB_NAMES:
                    mirror_targets[text].append(target)
        for text, targets in mirror_targets.items():
            if len(targets) != 1 or len(mirrors[text]) != 1:
                continue
            target, source = targets[0], mirrors[text][0]
            if posix.splitext(source)[1] == posix.splitext(target)[1]:
                add(target, source, .81, "entire tracked file matches the pre-edit source")
        return sorted(findings.values(), key=lambda row: (-row["score"], row["path"], row["source"]))[:10]

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
evidence = _load_evidence()
def _load_intent():
    """Path-only checkpoints for reviewing an exact intended patch before committing."""
    import hashlib
    import json
    import os
    from pathlib import Path
    import re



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

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
intent = _load_intent()
def _load_pairs():
    """Rank likely companions from the path sets of earlier commits only."""

    from collections import Counter, defaultdict
    from itertools import combinations
    from math import sqrt


    class Index:
        """Add commits in chronological order. Rank before learning a replay case."""

        def __init__(self):
            self.total = 0
            self.freq = Counter()
            self.edges = defaultdict(dict)
            self.repeated = defaultdict(set)

        def learn(self, event):
            files = set(event["files"])
            if not files:
                return
            self.total += 1
            self.freq.update(files)
            weight = sqrt(2 / len(files))
            for source, target in combinations(files, 2):
                neighbors = self.edges[source]
                count, focus, _ = neighbors.get(target, (0, 0, 0))
                if count == 1:
                    self.repeated[source].add(target)
                    self.repeated[target].add(source)
                edge = (count + 1, focus + weight, self.total)
                neighbors[target] = self.edges[target][source] = edge

        def _score(self, source, target, edge):
            count, focus, last = edge
            forward = count / self.freq[source]
            reverse = count / self.freq[target]
            association = sqrt(forward) * reverse ** (1 / 3)
            specificity = 1 - (self.freq[target] - count) / (self.total + 20)
            evidence = (1 - .5 ** count) * focus / count
            freshness = 2 ** (-(self.total - last) / 2000)
            return association * evidence * freshness * specificity

        def rank(self, staged, tracked, *, limit=10):
            """Return distinct tracked companions. Use limit=None for all scores."""
            anchors = set(staged)
            candidates = defaultdict(list)
            for source in anchors:
                neighbors = self.edges.get(source, {})
                for target in neighbors.keys() & tracked:
                    edge = neighbors[target]
                    if target in anchors:
                        continue
                    score = self._score(source, target, edge)
                    candidates[target].append((score, source, edge[0]))

            ranked = []
            for target, matches in candidates.items():
                matches.sort(key=lambda m: (-m[0], m[1]))
                score, source, count = matches[0]
                detail = f"{count}/{self.freq[source]} edits also changed this file"
                if len(matches) > 1:
                    score += (1 - score) * matches[1][0] / 2
                    detail += f"; linked to {len(matches)} staged files"
                ranked.append(dict(path=target, source=source, score=round(score, 6),
                                   detail=detail))
            return sorted(ranked, key=lambda row: (-row["score"], row["path"]))[:limit]


    def rank(events, staged, tracked, *, limit=10):
        """One-shot version of Index.rank for a chronological history."""
        index = Index()
        for event in events:
            index.learn(event)
        return index.rank(staged, tracked, limit=limit)

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
pairs = _load_pairs()
def _load_neighbors():
    """Rank likely unstaged companions using only earlier path sets.

    Scores express relative evidence, not the probability of an omission. A
    shortlist is deliberately broader than an automatic recommendation; callers
    should still calibrate a warning policy on their own historical controls.
    """

    from collections import Counter, defaultdict
    from functools import lru_cache
    from itertools import combinations
    from math import sqrt
    import re


    _MAX_PATHS = 12
    _CONTEXT_WINDOW = 256
    _ROLE_DIRS = {"src", "source", "lib", "include", "main", "test", "tests",
                  "spec", "specs", "doc", "docs", "documentation"}
    _GENERIC = _ROLE_DIRS | {"readme", "index", "init", "common", "util", "utils",
                            "helper", "helpers", "build", "config", "test", "spec"}
    _CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


    @lru_cache(maxsize=16384)
    def _features(path):
        parts = path.split("/")
        stem, _, ext = parts[-1].rpartition(".")
        stem = stem or parts[-1]
        words = frozenset(word for word in re.split(r"[^a-z0-9]+", _CAMEL.sub("_", stem).lower())
                          if word and word not in _GENERIC)
        namespace = tuple(part.lower() for part in parts[:-1] if part.lower() not in _ROLE_DIRS)
        dirs = {part.lower() for part in parts[:-1]}
        if (dirs & {"test", "tests", "spec", "specs"} or
                re.search(r"(^|[_-])(test|tests|spec|specs)([_-]|$)", stem.lower())):
            role = "test"
        elif ext.lower() in {"h", "hh", "hpp", "hxx", "pyi"}:
            role = "interface"
        elif dirs & {"doc", "docs", "documentation"} or ext.lower() in {"md", "rst", "adoc"}:
            role = "docs"
        else:
            role = "source"
        return words, namespace, role


    def _path_affinity(a, b):
        left, left_ns, left_role = _features(a)
        right, right_ns, right_role = _features(b)
        if not left or not right or not (left & right):
            return 0.0
        overlap = len(left & right) / len(left | right)
        same_namespace = bool(left_ns and right_ns and left_ns[-1] == right_ns[-1])
        complementary = left_role != right_role
        return overlap * (.55 + .25 * same_namespace + .20 * complementary)


    def _recent(total, last):
        return .70 + .30 * 2 ** (-(total - last) / 150)


    def _specificity(forward, prevalence):
        if prevalence >= 1:
            return 0.0
        return max(0.0, (forward - prevalence) / (1 - prevalence))


    class Index:
        def __init__(self):
            self.total = 0
            self.freq = Counter()
            self.edges = defaultdict(dict)
            self.names = conventions.build_index([])
            self.events = []
            self.mentions = defaultdict(list)

        def learn(self, event):
            files = frozenset(event["files"])
            if not 1 <= len(files) <= _MAX_PATHS:
                return
            self.total += 1
            self.freq.update(files)
            self.names.update(files)
            self.events.append(files)
            for path in files:
                self.mentions[path].append(self.total - 1)
            if len(files) < 2:
                return
            weight = 1 / (len(files) - 1)
            for a, b in combinations(files, 2):
                count, focus, _ = self.edges[a].get(b, (0, 0.0, 0))
                edge = (count + 1, focus + weight, self.total)
                self.edges[a][b] = self.edges[b][a] = edge

        def _association(self, source, target, edge):
            count, focus, last = edge
            forward = count / self.freq[source]
            reverse = count / self.freq[target]
            prevalence = self.freq[target] / self.total
            excess = _specificity(forward, prevalence)
            association = .49 * forward + .33 * sqrt(forward * reverse) + .18 * excess
            reliability = .45 + .55 * count / (count + 2)
            focus_factor = .60 + .40 * sqrt(focus / count)
            historical = association * reliability * focus_factor * _recent(self.total, last)
            affinity = _path_affinity(source, target)
            score = historical + (1 - historical) * .10 * affinity
            return score, forward, forward / prevalence, focus / count

        def _contexts(self, visible, inventory):
            """One vote per earlier event, regardless of how many anchors it has."""
            if len(visible) < 2:
                return {}, 0.0
            overlaps = Counter()
            for source in sorted(visible):
                overlaps.update(self.mentions.get(source, ())[-_CONTEXT_WINDOW:])
            total = 0.0
            candidates = defaultdict(lambda: [0.0, 0, 0])
            for i, overlap in sorted(overlaps.items()):
                if overlap < 2:
                    continue
                files = self.events[i]
                coverage = overlap / len(visible)
                precision = min(1.0, overlap / max(1, len(files) - 1))
                weight = coverage * sqrt(precision) * _recent(self.total, i + 1)
                total += weight
                for target in (files - visible) & inventory:
                    rec = candidates[target]
                    rec[0] += weight
                    rec[1] += 1
                    rec[2] = max(rec[2], overlap)
            return candidates, total

        def rank(self, staged, tracked=None, *, limit=10):
            visible = frozenset(staged)
            if not 1 <= len(visible) <= _MAX_PATHS:
                return []
            inventory = self.freq.keys() if tracked is None else set(tracked)
            naming = {}
            for match in conventions.rank([], visible, self.names if tracked is None else inventory,
                                          limit=None):
                naming.setdefault(match["path"], match)

            pairs = defaultdict(list)
            for source in sorted(visible):
                for target in self.edges.get(source, {}).keys() & inventory:
                    if target not in visible:
                        edge = self.edges[source][target]
                        score, forward, lift, focus = self._association(source, target, edge)
                        pairs[target].append((score, source, edge[0], forward, lift, focus))

            contexts, total_context = self._contexts(visible, set(inventory))
            rows = []
            for target in set(pairs) | naming.keys():
                links = sorted(pairs.get(target, ()), key=lambda row: (-row[0], row[1]))
                name = naming.get(target)
                if links:
                    score, source, count, forward, lift, focus = links[0]
                    seen = self.freq[source]
                    detail = f"{count}/{seen} source edits also changed this file"
                    if len(links) > 1:
                        score += (1 - score) * .13 * links[1][0]
                else:
                    source, score, count, seen, forward, lift, focus = (
                        name["source"], 0.0, 0, self.freq[name["source"]], 0.0, 0.0, 0.0)
                    detail = "Name relation only"

                weight, contextual_count, coverage = contexts.get(target, (0.0, 0, 0))
                conditional = weight / total_context if total_context else 0.0
                context_focus = weight / contextual_count if contextual_count else 0.0
                prevalence = self.freq[target] / self.total if self.total else 0.0
                context_lift = conditional / prevalence if prevalence else 0.0
                if contextual_count:
                    contextual = conditional * (.55 + .45 * contextual_count / (contextual_count + 2))
                    contextual *= .55 + .45 * coverage / len(visible)
                    contextual *= (.50 + .50 * context_focus) * (1 - .25 * prevalence)
                    score = max(score, contextual)
                    noun = "change" if contextual_count == 1 else "changes"
                    detail += f"; {contextual_count} earlier {noun} shared multiple staged paths"
                naming_score = name["score"] if name else 0.0
                if name:
                    score += (1 - score) * .58 * naming_score
                    detail += "; " + (name["detail"] if name["source"] == source
                                     else "name relation to another staged path")
                rows.append(dict(path=target, source=source, score=round(score, 6), detail=detail,
                                 support=count, seen=seen, confidence=forward, lift=lift,
                                 focus=focus, context_support=contextual_count,
                                 context_confidence=conditional, context_focus=context_focus,
                                 context_lift=context_lift, name_strength=naming_score))

            rows.sort(key=lambda row: (-row["score"], row["path"], row["source"]))
            for i, row in enumerate(rows):
                next_score = rows[1]["score"] if i == 0 and len(rows) > 1 else (
                    rows[0]["score"] if i else 0.0)
                margin = row["score"] - next_score
                row["margin"] = round(margin, 6)
                repeated = (row["support"] >= 2 and row["confidence"] >= .60 and
                            row["lift"] >= 1.5 and row["focus"] >= .40)
                context = (row["context_support"] >= 2 and row["context_confidence"] >= .70
                           and row["context_focus"] >= .50 and row["context_lift"] >= 1.5)
                matched = (row["support"] >= 1 and row["name_strength"] >= .75 and
                           row["confidence"] >= .70 and row["lift"] >= 1.5 and
                           row["focus"] >= .50)
                row["high_confidence"] = (i == 0 and row["score"] >= .50 and margin >= .07
                                          and (repeated or context or matched))
            return rows[:limit]

        def recommend(self, staged, tracked=None):
            rows = self.rank(staged, tracked, limit=1)
            return rows[0] if rows and rows[0]["high_confidence"] else None

        def predict(self, staged):
            row = self.recommend(staged)
            return row["path"] if row else None


    def rank(events, staged, tracked=None, *, limit=10):
        index = Index()
        for event in events:
            index.learn(event)
        return index.rank(staged, tracked, limit=limit)

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
neighbors = _load_neighbors()
def _load_patterns():
    """Experimental ordering and fallback warnings from recent co-edit groups."""
    from collections import defaultdict, deque
    from math import sqrt

    _WINDOW = 16


    class Index:
        """Keep the last few eligible changes per path, in first-parent order."""

        def __init__(self):
            self.history = defaultdict(lambda: deque(maxlen=_WINDOW))

        def learn(self, paths):
            group = frozenset(paths)
            for path in group:
                self.history[path].append(group)

        def rank(self, visible):
            """Give each past patch one vote per anchor. Never add correlated votes."""
            staged = frozenset(visible)
            best = {}
            for source in sorted(staged):
                votes = defaultdict(float)
                total = 1.0
                for age, group in enumerate(reversed(self.history.get(source, ()))):
                    coverage = len(group & staged) / len(staged)
                    weight = 2 ** (-age / 5) * coverage ** 2
                    total += weight
                    rest = group - staged
                    if rest:
                        share = weight / sqrt(len(rest))
                        for path in rest:
                            votes[path] += share
                for path, value in votes.items():
                    score = value / total
                    if path not in best or score > best[path][0]:
                        best[path] = score, source
            return sorted(((score, path, src) for path, (score, src) in best.items()),
                          key=lambda item: (-item[0], item[1]))

        @staticmethod
        def winner(rows):
            if not rows or rows[0][0] < .55:
                return None
            if len(rows) > 1 and rows[0][0] - rows[1][0] < .10:
                return None
            return rows[0][1]


    def replay(groups, trials):
        """Replay the same masks as RC5, without seeing current inventory or labels."""
        index = Index()
        metrics = dict(trials=0, controls=0, attempts=0, hits=0, alarms=0, baseline_hits=0)
        warmup = len(groups) - len(trials)
        for pos, (commit, files) in enumerate(groups):
            if pos >= warmup:
                trial = trials[pos - warmup]
                if trial["id"] != commit:
                    raise ValueError("Inconsistent pattern history.")
                metrics["controls"] += 1
                metrics["alarms"] += index.winner(index.rank(files)) is not None
                hidden = trial["hidden"]
                if hidden is not None:
                    metrics["trials"] += 1
                    guess = index.winner(index.rank(files - {hidden}))
                    if guess is not None:
                        metrics["attempts"] += 1
                        metrics["hits"] += guess == hidden
                        metrics["baseline_hits"] += trial["baseline"] == hidden
            index.learn(files)
        return index, metrics


    def apply(report, groups, policy):
        """Reorder the existing manual list only. A warning consumes a list slot."""
        index, metrics = replay(groups, report["trials"])
        failures = policy(metrics, report["budget"])
        report["pattern"] = dict(metrics=metrics, failed_checks=failures,
                                 qualified=not failures, previous_engine=report["engine"],
                                 previous_verdict=report["verdict"],
                                 scope="raw pattern winners before live shortlist and fallback checks")
        rows = report["review_list"]
        if not rows or report["verdict"] != "abstain":
            return
        ranked = index.rank(report["staged"])
        scores = {path: (score, source) for score, path, source in ranked}
        for row in rows:
            score, source = scores.get(row["path"], (0., None))
            row["pattern_score"] = round(score, 6)
            row["pattern_source"] = source
            row["priority"] = round((row["score"] + 3 * score) / 4, 6)
        rows.sort(key=lambda r: -r["priority"])
        if (failures or report["qualified"]
                or index.winner(ranked) != rows[0]["path"]):
            return
        row = rows.pop(0)
        path, source = row["path"], row["pattern_source"]
        recent = index.history[source]
        support = sum(path in group for group in recent)
        reason = (f"Recent pattern: {support}/{len(recent)} edits to the staged path "
                  "also changed this file.")
        candidate = dict(path=path, source=source, score=row["pattern_score"],
                         support=support, seen=len(recent), detail=reason)
        report.update(engine="patterns", verdict="review", candidate=candidate, reason=reason)

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
patterns = _load_patterns()
def _load_pyimports():
    """Static imports and module-level names of Python source. Nothing is executed."""
    import ast
    import os
    import posixpath
    import re
    import sys
    import sysconfig
    from typing import NamedTuple
    import warnings


    _SOURCE_ROOTS = ("", "src", "lib")
    _IMPORT_ERRORS = {"ImportError", "ModuleNotFoundError", "Exception", "BaseException"}
    _ATTRIBUTE_ERRORS = {"AttributeError", "Exception", "BaseException"}
    _NAMED = {"ExceptHandler", "MatchAs", "MatchStar"}
    _DYNAMIC_NAMES = {"globals", "vars", "locals", "exec", "eval"}
    _MODULE_NAME = re.compile(r"[^\W\d]\w*(?:\.[^\W\d]\w*)*")
    _PROJECT_FILES = ("conftest.py", "manage.py", "setup.py", "pyproject.toml")
    _EXPECTS_FAILURE = {"suppress", "raises", "assertRaises", "assertRaisesRegex"}
    _QUOTED = r"""(?:"[^"\n]*"|'[^'\n]*'|\#[^\n]*|[^"'\#%s])*"""
    _ASSIGNED = r"(?<![\w-])[\w-]*(?:dependencies|require|requires)[ \t]*=[ \t]*"
    _REQUIREMENT_LIST = re.compile(_ASSIGNED + r"\[(" + _QUOTED % r"\]" + ")")
    _REQUIREMENT_GROUPS = re.compile(_ASSIGNED + r"\{(" + _QUOTED % r"}" + ")")
    _INDENTED_LIST = re.compile(r"^\w+_requires[ \t]*=(.*(?:\n[ \t]+.*)*)", re.M)
    _GROUPS = ("project.optional-dependencies", "dependency-groups", "options.extras_require")
    _OUTSIDE_CODE = {"vendor", "vendored", "_vendor", "third_party", "third-party", "external", "extern",
                     "fixtures", "testdata"}


    class Ref(NamedTuple):
        line: int
        level: int
        module: str
        names: tuple
        optional: bool
        attribute: bool = False


    class Module(NamedTuple):
        refs: list
        names: frozenset
        stars: tuple
        open: bool
        dynamic: int


    def _named(types, errors):
        return any(_named(t.elts, errors) if isinstance(t, ast.Tuple) else isinstance(t, ast.Name) and t.id in errors
                   for t in types)


    def _catches(handler, errors):
        if isinstance(handler.body[-1], ast.Raise):
            return False
        if handler.type is None:
            return True
        return _named([handler.type], errors)


    def _call_name(node):
        if not isinstance(node, ast.Call):
            return None
        return getattr(node.func, "attr", getattr(node.func, "id", None))


    def _arguments(call):
        return call.args + [keyword.value for keyword in call.keywords]


    def _guarded(nodes, errors):
        """Ids of nodes whose failure is handled, or expected by a test."""
        found = set()
        for node in nodes:
            if type(node).__name__ in ("Try", "TryStar"):
                handled = any(_catches(handler, errors) for handler in node.handlers)
            elif isinstance(node, ast.With):
                calls = [item.context_expr for item in node.items]
                handled = any(_call_name(call) in _EXPECTS_FAILURE and _named(_arguments(call), errors)
                              for call in calls)
            else:
                continue
            if handled:
                for statement in node.body:
                    found.update(map(id, ast.walk(statement)))
        return found


    def _literal_module(call):
        """The module in import_module("a.b"), or None when it is computed or relative."""
        value = getattr(call.args[0], "value", None) if call.args else None
        return value if isinstance(value, str) and _MODULE_NAME.fullmatch(value) else None


    def _imports(nodes):
        optional = _guarded(nodes, _IMPORT_ERRORS)
        looked_up = {_literal_module(node) for node in nodes if _call_name(node) == "find_spec"}
        refs, dynamic = [], 0
        for node in nodes:
            if isinstance(node, ast.Import):
                refs.extend(Ref(node.lineno, 0, alias.name, (), id(node) in optional) for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                names = tuple(alias.name for alias in node.names if alias.name != "*")
                refs.append(Ref(node.lineno, node.level, node.module or "", names, id(node) in optional))
            elif _call_name(node) in ("import_module", "__import__"):
                module = _literal_module(node)
                if module:
                    refs.append(Ref(node.lineno, 0, module, (), id(node) in optional))
                else:
                    dynamic += 1
        refs = [ref._replace(optional=ref.optional or ref.module in looked_up) for ref in refs]
        return sorted(refs), dynamic, optional


    def _bound_names(nodes):
        counts = {}
        for node in nodes:
            names = []
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names = [node.name]
            elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
                names = [node.id]
            elif isinstance(node, ast.arg):
                names = [node.arg]
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [alias.asname or alias.name.split(".")[0] for alias in node.names]
            elif isinstance(node, ast.ExceptHandler) and node.name:
                names = [node.name]
            for name in names:
                counts[name] = counts.get(name, 0) + 1
        return counts


    def _dotted(node):
        parts = []
        while isinstance(node, ast.Attribute):
            parts.append(node.attr)
            node = node.value
        return ".".join([node.id, *parts[::-1]]) if isinstance(node, ast.Name) else None


    def _attribute_refs(nodes, optional):
        """`module.name` reads, only for a module name that has a single binding."""
        counts = _bound_names(nodes)
        guarded = _guarded(nodes, _ATTRIBUTE_ERRORS)
        tested = {(_dotted(node.args[0]), getattr(node.args[1], "value", None)) for node in nodes
                  if _call_name(node) in ("hasattr", "getattr") and len(node.args) > 1}
        tested |= {(_dotted(node.value), node.attr) for node in nodes
                   if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store)}
        modules = {}
        for node in nodes:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if counts.get(alias.asname or alias.name.split(".")[0]) == 1:
                        modules[alias.asname or alias.name] = (0, alias.name, id(node) in optional)
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    local = alias.asname or alias.name
                    if alias.name != "*" and counts.get(local) == 1:
                        modules[local] = (node.level, ".".join(filter(None, (node.module, alias.name))),
                                          id(node) in optional)
        refs = []
        for node in nodes:
            if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
                owner = _dotted(node.value)
                if owner in modules and not node.attr.startswith("__"):
                    level, module, is_optional = modules[owner]
                    is_optional |= id(node) in guarded or (owner, node.attr) in tested
                    refs.append(Ref(node.lineno, level, module, (node.attr,), is_optional, True))
        return refs


    def _module_scope(tree):
        pending = list(tree.body)
        while pending:
            node = pending.pop()
            yield node
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                pending.extend(ast.iter_child_nodes(node))


    def _own_submodule(node, package):
        """`from . import x` inside a package's __init__.py does not define x."""
        if node.level:
            return node.level == 1 and not node.module
        parts = (node.module or "").split(".")
        return package[-len(parts):] == parts


    def _only_reads_globals(nodes):
        """Is every globals() call a plain lookup? Otherwise it may add names."""
        reads = set()
        for node in nodes:
            if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
                reads.add(id(node.value))
            elif isinstance(node, ast.Attribute) and node.attr in ("get", "keys", "values", "items", "copy"):
                reads.add(id(node.value))
            elif isinstance(node, ast.Compare):
                reads.update(map(id, node.comparators))
        return all(id(node) in reads for node in nodes if _call_name(node) == "globals")


    def _definitions(tree, nodes, package):
        names, stars, unclear = set(), [], False
        declared = {id(node.target) for node in nodes
                    if isinstance(node, ast.AnnAssign) and node.value is None}
        for node in _module_scope(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, ast.Name):
                if not isinstance(node.ctx, ast.Load) and id(node) not in declared:
                    names.add(node.id)
            elif isinstance(node, ast.Import):
                names.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name == "*":
                        stars.append((node.level, node.module or ""))
                    elif alias.asname or not package or not _own_submodule(node, package):
                        names.add(alias.asname or alias.name)
            elif isinstance(node, ast.Call):
                unclear |= getattr(node.func, "id", None) in _DYNAMIC_NAMES
            elif type(node).__name__ in _NAMED and node.name:
                names.add(node.name)
        for node in nodes:
            if isinstance(node, ast.Global):
                names.update(node.names)
            elif isinstance(node, ast.Subscript) and _dotted(node.value) == "sys.modules":
                unclear = True
        unclear = unclear or "__getattr__" in names or not _only_reads_globals(nodes)
        return frozenset(names), tuple(stars), unclear


    def parse(path, text):
        """Return a Module, or None for source this Python cannot parse."""
        package = path.split("/")[:-1] if path.endswith("/__init__.py") else []
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                tree = ast.parse(text.removeprefix("\ufeff"))
            nodes = list(ast.walk(tree))
            refs, dynamic, optional = _imports(nodes)
            refs += _attribute_refs(nodes, optional)
            return Module(refs, *_definitions(tree, nodes, package), dynamic)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            return None


    def _standard(name):
        known = getattr(sys, "stdlib_module_names", None)
        if known is not None:
            return name in known
        library = sysconfig.get_paths()["stdlib"]
        return (name in sys.builtin_module_names or os.path.isdir(os.path.join(library, name))
                or os.path.isfile(os.path.join(library, name + ".py")))


    def _on_path(root, name, tracked, has_directory):
        """Is a folder above the importer likely to be where `name` is looked up?"""
        if has_directory(root + "/" + name):
            return True
        return any(root + "/" + marker in tracked for marker in _PROJECT_FILES)


    def _leading_names(lines):
        found = (re.match(r"""[\s"'-]*([A-Za-z0-9][\w.-]*)""", line) for line in lines)
        return {match.group(1) for match in found if match}


    def _quoted_names(text):
        """Strings in a list. A string before a colon is a dictionary key."""
        strings = re.findall(r"""(["'][^"'\n]+["'])([ \t]*:)?""", re.sub(r"#[^\n]*", "", text))
        return _leading_names(string for string, colon in strings if not colon)


    def requirements(path, text):
        """Distribution names a dependency file declares, in normalized form."""
        filename = path.rpartition("/")[2]
        if filename.endswith((".txt", ".in")):
            names = _leading_names(line for line in text.splitlines() if not line.startswith("-"))
        elif filename.endswith((".yml", ".yaml")):
            names = _leading_names(line for line in text.splitlines() if line.lstrip().startswith("-"))
        else:
            lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
            text = "\n".join(lines)
            names = set()
            for listed in _REQUIREMENT_LIST.findall(text) + _REQUIREMENT_GROUPS.findall(text):
                names |= _quoted_names(listed)
            for listed in _INDENTED_LIST.findall(text):
                if not listed.lstrip().startswith("["):
                    names |= _leading_names(listed.splitlines())
            for title, body in _sections(lines):
                values = [re.sub(r"^\S[^=]*=", "", line) for line in body]
                if title == "options.extras_require":
                    names |= _leading_names(values)
                elif title in _GROUPS:
                    names |= _quoted_names("\n".join(values))
                elif title in ("packages", "dev-packages") or title.endswith("dependencies"):
                    names |= _leading_names(line for line in body if "=" in line)
        return {re.sub(r"[-_.]+", "-", name).lower().rstrip("-") for name in names}


    def _sections(lines):
        """Split an INI or TOML file into (title, lines)."""
        found = []
        for line in lines:
            header = re.fullmatch(r"\[{1,2}([^\[\]]+)\]{1,2}[ \t]*(?:#.*)?", line)
            if header:
                found.append((header.group(1).strip(), []))
            elif found:
                found[-1][1].append(line)
        return found


    def projects(committed):
        """Map a package to its root when it belongs to another project in this repository."""
        found = {}
        for path in committed:
            if not path.endswith("/__init__.py"):
                continue
            root, _, name = path[:-len("/__init__.py")].rpartition("/")
            if not root or root + "/__init__.py" in committed or not _OUTSIDE_CODE.isdisjoint(root.split("/")):
                continue
            above = root.rpartition("/")[0]
            places = [root, above] if above else [root]
            if any(place + "/" + marker in committed for place in places for marker in ("pyproject.toml", "setup.py")):
                found[name] = None if name in found else root
        return {name: root for name, root in found.items() if root}


    def stems(source, level, module, tracked, has_directory, committed, others):
        """Paths, without suffix, that an import could name.

        `others` comes from projects(): packages of other projects in this repository.
        """
        parts = module.split(".") if module else []
        if len(parts) > 32:
            return []
        parent = source.split("/")[:-1]
        if level:
            if level - 1 > len(parent):
                return []
            return ["/".join(parent[:len(parent) - level + 1] + parts)]
        if not parts:
            return []
        if _standard(parts[0]) and not (len(parts) > 1 and parts[0] + "/__init__.py" in committed):
            return []
        roots = list(_SOURCE_ROOTS)
        for depth in range(len(parent), 0, -1):
            root = "/".join(parent[:depth])
            if root in roots or root + "/__init__.py" in tracked:
                continue
            if depth == len(parent) or _on_path(root, parts[0], tracked, has_directory):
                roots.append(root)
        if parts[0] in others and not any(has_directory(posixpath.join(root, parts[0])) for root in roots):
            roots.append(others[parts[0]])
        return ["/".join([root, *parts] if root else parts) for root in roots]


    def files(stem, package_only=False):
        if not stem:
            return ["__init__.py"]
        return [stem + "/__init__.py"] if package_only else [stem + "/__init__.py", stem + ".py"]

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
pyimports = _load_pyimports()
def _load_jsimports():
    """Static imports and exports of JavaScript and TypeScript. Nothing is executed.

    This is a lexer, not a full parser. It skips comments, strings, template
    text, regular expressions and JSX text, then reads module syntax from what is
    left. Anything it cannot list for certain makes a module's exports "open".
    """
    from bisect import bisect_right
    import json
    import posixpath
    import re
    from typing import NamedTuple


    SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts")
    _RESOLVE = (".ts", ".tsx", ".d.ts", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts",
                ".json", ".vue", ".svelte")
    _MAPPED = {".js": (".ts", ".tsx", ".d.ts"), ".jsx": (".tsx",),
               ".mjs": (".mts", ".d.mts"), ".cjs": (".cts", ".d.cts")}
    _BEFORE_EXPRESSION = frozenset("return typeof instanceof in of new delete void throw case "
                                   "do else yield await default".split())
    _CONTINUES = ("in", "instanceof", "of", "as", "satisfies")
    _TOKEN = re.compile(r"""
          (?P<space>\s+)
        | (?P<comment>//[^\n]*|/\*.*?(?:\*/|\Z))
        | (?P<str>'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*")
        | (?P<num>\.?\d[\w.]*)
        | (?P<name>(?:[^\W\d]|[$\#])[\w$]*)
        | (?P<punct>=>|\.\.\.|\?\.|&&|\|\||\+\+|--|.)
    """, re.S | re.X)
    _REGEX = re.compile(r"/(?![*/])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/[A-Za-z]*")
    _JSX_NAME = re.compile(r"[A-Za-z_$][\w$.:-]*")
    _JSX_GAP = re.compile(r"(?:\s+|//[^\n]*|/\*.*?\*/)*", re.S)
    _JSX_TYPES = re.compile(r"<(?:=>|[^<>{}]|<(?:=>|[^<>{}])*>)*>")
    _JSX_CLOSE = re.compile(r"</\s*([\w$.:-]*)\s*>")
    _LONGEST_LITERAL = 5000
    _PLATFORMS = ("ios", "android", "native", "web", "windows", "macos")


    class Token(NamedTuple):
        kind: str
        value: str
        line: int


    class Ref(NamedTuple):
        line: int
        spec: str
        names: tuple
        optional: bool
        types_only: bool = False
        attribute: bool = False


    class Module(NamedTuple):
        refs: list
        names: frozenset
        stars: tuple
        open: bool
        dynamic: int


    class _TooCostly(Exception):
        """Reading this file would take far longer than its size suggests."""


    class _Lexer:
        def __init__(self, text, jsx):
            self.text = text
            self.jsx = jsx
            self.steps = 4 * len(text) + 100_000
            self.not_elements = set()
            self.tokens = []
            self.breaks = [m.start() for m in re.finditer("\n", text)]

        def add(self, kind, value, position):
            self.tokens.append(Token(kind, value, bisect_right(self.breaks, position - 1) + 1))

        def spend(self, steps):
            self.steps -= steps
            if self.steps < 0:
                raise _TooCostly

        def after_condition(self):
            """Does the last `)` close `if (...)`, `while (...)` or `for (...)`?"""
            depth = 0
            for i in range(len(self.tokens) - 1, 0, -1):
                self.spend(1)
                value = self.tokens[i].value if self.tokens[i].kind == "punct" else ""
                depth += (value == ")") - (value == "(")
                if not depth:
                    return (self.tokens[i - 1].value in ("if", "while", "for", "with")
                            and _value(self.tokens, i - 2) != ".")
            return False

        def regex(self, position):
            match = _REGEX.match(self.text, position, position + _LONGEST_LITERAL)
            if not match:
                self.spend(min(_LONGEST_LITERAL, self.line_end(position) - position))
            return match

        def line_end(self, position):
            i = bisect_right(self.breaks, position)
            return self.breaks[i] if i < len(self.breaks) else len(self.text)

        def expression_next(self):
            if not self.tokens:
                return True
            kind, value, _ = self.tokens[-1]
            if kind == "punct":
                return self.after_condition() if value == ")" else value != "]"
            return kind == "name" and value in _BEFORE_EXPRESSION

        def read(self, position=0, closing=False):
            depth = 0
            text = self.text
            while position < len(text):
                self.spend(1)
                char = text[position]
                if char == "`":
                    position = self.template(position)
                    continue
                if char == "{":
                    depth += 1
                elif char == "}":
                    if closing and not depth:
                        return position + 1
                    depth -= 1
                elif char == "<" and self.jsx and self.expression_next():
                    end = self.element(position)
                    if end:
                        self.add("str", "", position)
                        position = end
                        continue
                elif char == "/" and text[position:position + 2] not in ("//", "/*") and self.expression_next():
                    match = self.regex(position)
                    if match:
                        self.add("regex", "", position)
                        position = match.end()
                        continue
                match = _TOKEN.match(text, position)
                kind = match.lastgroup
                if kind == "str":
                    self.add("str", match.group()[1:-1], position)
                elif kind not in ("space", "comment"):
                    if char in "'\"":
                        self.spend(self.line_end(position) - position)
                    self.add(kind, match.group(), position)
                position = match.end()
            return position

        def template(self, start):
            position = start + 1
            plain = True
            while position < len(self.text):
                if self.text[position] == "\\":
                    position += 2
                elif self.text[position] == "`":
                    self.add("str" if plain else "template", self.text[start + 1:position] if plain else "", start)
                    return position + 1
                elif self.text.startswith("${", position):
                    plain = False
                    self.add("punct", "${", position)
                    position = self.read(position + 2, closing=True)
                else:
                    position += 1
            return position

        def element(self, start):
            """Skip one JSX element, keeping tokens from {expressions}."""
            if start in self.not_elements:
                return None
            mark = len(self.tokens)
            end = self._element(start)
            if not end:
                del self.tokens[mark:]
                self.not_elements.add(start)
            return end

        def expression(self, position):
            """Read a {JSX expression} whose brace is at `position`."""
            self.add("punct", "(", position)
            position = self.read(position + 1, closing=True)
            self.add("punct", ")", position)
            return position

        def _element(self, start):
            text = self.text
            if text.startswith("<>", start):
                return self.children(start + 2, "")
            name = _JSX_NAME.match(text, start + 1)
            if not name:
                return None
            position = name.end()
            if text.startswith("<", position):
                arguments = _JSX_TYPES.match(text, position, position + _LONGEST_LITERAL)
                if not arguments:
                    return None
                position = arguments.end()
            while True:
                position = _JSX_GAP.match(text, position).end()
                if text.startswith("/>", position):
                    return position + 2
                if text.startswith(">", position):
                    return self.children(position + 1, name.group())
                if text.startswith("{", position):
                    position = self.expression(position)
                    continue
                attribute = _JSX_NAME.match(text, position)
                if not attribute or attribute.group() == "extends":
                    return None
                position = _JSX_GAP.match(text, attribute.end()).end()
                if not text.startswith("=", position):
                    continue
                position = _JSX_GAP.match(text, position + 1).end()
                quote = text[position:position + 1]
                if quote in ("'", '"'):
                    position = text.find(quote, position + 1) + 1
                elif quote == "{":
                    position = self.expression(position)
                elif quote == "<":
                    position = self.element(position)
                else:
                    return None
                if not position:
                    return None

        def children(self, position, name):
            text = self.text
            while position < len(text):
                self.spend(1)
                if text[position] == "{":
                    position = self.expression(position)
                elif text.startswith("</", position):
                    close = _JSX_CLOSE.match(text, position)
                    return close.end() if close and close.group(1) == name else None
                elif text[position] == "<":
                    position = self.element(position)
                    if not position:
                        return None
                else:
                    position += 1
            return None


    def tokenize(text, jsx=False):
        lexer = _Lexer(text, jsx)
        lexer.read()
        return lexer.tokens


    def _value(tokens, i):
        return tokens[i].value if 0 <= i < len(tokens) else ""


    def _string(tokens, i):
        return tokens[i].value if 0 <= i < len(tokens) and tokens[i].kind == "str" else None


    def _braced(tokens, i):
        """Read {a, type b as c} from the opening brace. Return pairs and the end."""
        pairs, segment = [], []
        i += 1
        while i < len(tokens) and _value(tokens, i) != "}":
            if tokens[i].value == "," and tokens[i].kind == "punct":
                pairs.append(segment)
                segment = []
            else:
                segment.append(tokens[i].value)
            i += 1
        pairs.append(segment)
        result = []
        for words in pairs:
            if len(words) > 1 and words[0] == "type" and words[1] != "as":
                words = words[1:]
            if words:
                result.append((words[0], words[-1]))
        return result, i + 1


    def _only_types(tokens, i):
        """Is every name in {type A, type B as C} marked `type`?"""
        if _value(tokens, i) != "{":
            return False
        while _value(tokens, i) in ("{", ","):
            if _value(tokens, i + 1) == "}":
                break
            if _value(tokens, i + 1) != "type" or _value(tokens, i + 2) in ("as", ",", "}"):
                return False
            i += 2
            while i < len(tokens) and _value(tokens, i) not in (",", "}"):
                i += 1
        return True


    def _has_own_require(tokens):
        """A bundle passes each module its own `require(require, module, exports)`."""
        opening = ["function", "(", "require", ",", "module"]
        return any(token.value == "function" and [t.value for t in tokens[i:i + 5]] == opening
                   for i, token in enumerate(tokens))


    def _import_clause(tokens, i):
        """Names of `import <clause> from "x"`; i points just after `import`."""
        names, namespace = [], None
        if _value(tokens, i) == "type" and _value(tokens, i + 1) not in ("from", ",", "="):
            i += 1
        if i < len(tokens) and tokens[i].kind == "name" and _value(tokens, i) != "from":
            names.append("default")
            i += 1
            if _value(tokens, i) == ",":
                i += 1
        if _value(tokens, i) == "*" and _value(tokens, i + 1) == "as":
            namespace = _value(tokens, i + 2)
            i += 3
        elif _value(tokens, i) == "{":
            pairs, i = _braced(tokens, i)
            names.extend(original for original, _ in pairs)
        if _value(tokens, i) == "from" and _string(tokens, i + 1) is not None:
            return _string(tokens, i + 1), tuple(names), namespace, i + 1
        return None, (), None, i


    def _ends_statement(tokens, i):
        """Does a line break before token i end the statement, as in `let a, b`?"""
        before, token = tokens[i - 1], tokens[i]
        if before.line == token.line or token.kind != "name" or token.value in _CONTINUES:
            return False
        if before.kind == "punct":
            return before.value in (")", "]", "}")
        return before.value not in _BEFORE_EXPRESSION


    def _declarators(tokens, i):
        """Names in `a = 1, b: T = 2` from token i, or None when one is destructured."""
        names, depth, start = [], 0, True
        for j in range(i, len(tokens)):
            kind, value, line = tokens[j]
            value = value if kind != "str" else ""
            statement = value in (";", "export") or (
                value == "import" and _value(tokens, j + 1) not in ("(", "."))
            if not depth and (statement or (j > i and _ends_statement(tokens, j))):
                break
            if start and value in ("{", "["):
                return None
            if start and kind == "name":
                following = _value(tokens, j + 1)
                alone = j + 1 == len(tokens) or tokens[j + 1].line > line
                if alone or following in ("=", ":", ",", ";", "!"):
                    names.append(value)
            start = not depth and value == ","
            depth += (value in ("(", "[", "{", "${")) - (value in (")", "]", "}"))
            if depth < 0:
                break
        return names


    def _declared(tokens, i):
        """Names introduced by `export <declaration>`, or None when unclear."""
        while _value(tokens, i) in ("declare", "abstract", "async"):
            i += 1
        keyword = _value(tokens, i)
        if keyword == "const" and _value(tokens, i + 1) == "enum":
            keyword, i = "enum", i + 1
        if keyword == "function":
            i += 2 if _value(tokens, i + 1) == "*" else 1
            return [_value(tokens, i)]
        if keyword in ("class", "interface", "type", "enum", "namespace", "module", "import"):
            return [_value(tokens, i + 1)]
        if keyword not in ("const", "let", "var"):
            return None
        return _declarators(tokens, i + 1)


    def _object_keys(tokens, i):
        """Keys of the literal opening at i, or None when it has computed or spread keys."""
        keys, depth, start = [], 0, True
        for j in range(i, len(tokens)):
            kind, value, _ = tokens[j]
            if kind == "punct" and value in ("{", "(", "[", "${"):
                if depth == 1 and start:
                    return None
                depth += 1
            elif kind == "punct" and value in ("}", ")", "]"):
                depth -= 1
                if not depth:
                    return keys
            elif depth == 1 and start:
                if kind not in ("name", "str"):
                    return None
                if value in ("get", "set", "async") and _value(tokens, j + 1) not in (":", ",", "(", "}"):
                    continue
                keys.append(value)
                start = False
            elif depth == 1 and kind == "punct" and value == ",":
                start = True
        return None


    def _commonjs(tokens, i):
        """Names assigned at an `exports` or `module.exports` token, or None when unclear."""
        whole = tokens[i].value == "module"
        if whole and _value(tokens, i + 2) != "exports":
            return []
        j = i + 3 if whole else i + 1
        if _value(tokens, j) == ".":
            assigned = _value(tokens, j + 2) == "=" != _value(tokens, j + 3)
            return [_value(tokens, j + 1)] if assigned else []
        if _value(tokens, j) != "=" or _value(tokens, j + 1) == "=":
            return None
        if not whole:
            return []
        return _object_keys(tokens, j + 1) if _value(tokens, j + 1) == "{" else None


    def _required_names(tokens, i):
        """Names and local variable of `const <pattern> = require(...)`, or `require(...).name`."""
        if _value(tokens, i + 4) == "." and i + 5 < len(tokens) and tokens[i + 5].kind == "name":
            return (_value(tokens, i + 5),), None
        if _value(tokens, i - 1) != "=" or _value(tokens, i + 4) in ("?.", "(", "["):
            return (), None
        if tokens[i - 2].kind == "name" and _value(tokens, i - 3) in ("const", "let", "var"):
            return (), i - 2
        start = i - 3
        while start > 0 and tokens[start].kind in ("name", "punct") and tokens[start].value not in "{}=;":
            start -= 1
        if _value(tokens, i - 2) != "}" or _value(tokens, start) != "{":
            return (), None
        return tuple(name for name, _ in _braced(tokens, start)[0] if name != "..."), None


    def _namespace_uses(tokens, namespaces):
        """`ns.name` reads, only when ns is never used in any other way."""
        refs, positions = [], {}
        for i, token in enumerate(tokens):
            if token.kind == "name" and token.value in namespaces:
                positions.setdefault(token.value, []).append(i)
        for local, (spec, optional, clause) in namespaces.items():
            uses, safe, assigned = [], True, set()
            for i in positions.get(local, ()):
                token = tokens[i]
                if i == clause or _value(tokens, i - 1) in (".", "?."):
                    continue
                if _value(tokens, i + 1) in (".", "?.") and i + 2 < len(tokens) and tokens[i + 2].kind == "name":
                    name = tokens[i + 2].value
                    uses.append(Ref(token.line, spec, (name,), optional, attribute=True))
                    if _value(tokens, i + 3) == "=" != _value(tokens, i + 4):
                        assigned.add(name)
                else:
                    safe = False
            if safe:
                refs.extend(use for use in uses if use.names[0] not in assigned)
        return refs


    def _after_decorator(tokens, i):
        """Does token i follow `@name` or `@name.member`?"""
        i -= 1
        while _value(tokens, i - 1) == ".":
            i -= 2
        return _value(tokens, i - 1) == "@"


    def parse(path, text):
        """Return a Module, or None for bundles and for text that is too deeply nested."""
        try:
            tokens = tokenize(text.removeprefix("\ufeff"), not path.endswith((".ts", ".mts", ".cts")))
        except (RecursionError, _TooCostly):
            return None
        refs, names, stars, namespaces = [], set(), [], {}
        if _has_own_require(tokens):
            return None
        unclear = path.endswith((".d.ts", ".d.mts", ".d.cts"))
        dynamic = 0
        blocks = []
        for i, token in enumerate(tokens):
            if token.kind == "punct":
                if token.value in ("{", "${"):
                    blocks.append(_value(tokens, i - 1) == "try")
                elif token.value == "}" and blocks:
                    blocks.pop()
                continue
            if token.kind != "name" or _value(tokens, i - 1) in (".", "?."):
                continue
            word, after = token.value, _value(tokens, i + 1)
            if word in ("import", "export") and after != "(" and i:
                previous = tokens[i - 1]
                if (previous.line == token.line and previous.value not in (";", "}", "{", ")")
                        and not _after_decorator(tokens, i)):
                    continue
            optional = any(blocks)

            def ref(spec, wanted=(), types_only=False):
                refs.append(Ref(token.line, spec, wanted, optional, types_only))

            if word in ("import", "require") and after == "(":
                spec = _string(tokens, i + 2)
                if spec is not None and _value(tokens, i + 3) in (")", ","):
                    wanted, local = _required_names(tokens, i) if word == "require" else ((), None)
                    ref(spec, wanted)
                    if local is not None:
                        namespaces[tokens[local].value] = (spec, optional, local)
                elif _value(tokens, i + 2) != ")":
                    dynamic += 1
            elif word == "import":
                if _string(tokens, i + 1) is not None:
                    ref(_string(tokens, i + 1))
                elif after != ".":
                    spec, wanted, namespace, end = _import_clause(tokens, i + 1)
                    if spec is not None:
                        ref(spec, wanted, _only_types(tokens, i + 1)
                            or (after == "type" and _value(tokens, i + 2) != "from"))
                        if namespace:
                            namespaces[namespace] = (spec, optional, end - 2)
            elif word == "export":
                j = i + 2 if after == "type" and _value(tokens, i + 2) in ("{", "*") else i + 1
                head = _value(tokens, j)
                if head == "*":
                    if _value(tokens, j + 1) == "as":
                        names.add(_value(tokens, j + 2))
                        j += 2
                        star = False
                    else:
                        star = True
                    if _value(tokens, j + 1) == "from" and _string(tokens, j + 2) is not None:
                        ref(_string(tokens, j + 2), (), after == "type")
                        if star:
                            stars.append(_string(tokens, j + 2))
                elif head == "{":
                    pairs, end = _braced(tokens, j)
                    names.update(alias for _, alias in pairs)
                    if _value(tokens, end) == "from" and _string(tokens, end + 1) is not None:
                        ref(_string(tokens, end + 1), tuple(original for original, _ in pairs),
                            after == "type" or _only_types(tokens, j))
                elif head == "default":
                    names.add("default")
                elif head in ("=", "as"):
                    unclear = True
                else:
                    declared = _declared(tokens, j)
                    if declared is None:
                        unclear = True
                    else:
                        names.update(declared)
            elif word == "exports" or (word == "module" and after == "."):
                assigned = _commonjs(tokens, i)
                names.add("default")
                unclear |= assigned is None
                names.update(assigned or ())
            elif word == "module" and after == "[":
                unclear = True
            elif word == "declare" and after in ("module", "global", "namespace"):
                unclear = True
        refs.extend(_namespace_uses(tokens, namespaces))
        return Module(refs, frozenset(names), tuple(stars), unclear, dynamic)


    def _tiers(base, directory_only, entry):
        index = [[posixpath.join(base, "index" + suffix) for suffix in _RESOLVE]]
        if directory_only:
            return entry + index
        tiers = [[base]]
        stem, suffix = posixpath.splitext(base)
        if suffix in _MAPPED:
            tiers.append([stem + other for other in _MAPPED[suffix]])
        tiers.append([base + other for other in _RESOLVE])
        return tiers + entry + index


    def _join(directory, spec):
        path = posixpath.normpath(posixpath.join(directory, spec))
        return None if path == ".." or path.startswith("../") else ("" if path == "." else path)


    def load_jsonc(text):
        """tsconfig allows comments and trailing commas."""
        plain = re.sub(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/',
                       lambda m: m.group(1) or " ", text.removeprefix("\ufeff"), flags=re.S)
        plain = re.sub(r'("(?:\\.|[^"\\])*")|,(?=\s*[}\]])', lambda m: m.group(1) or "", plain)
        try:
            value = json.loads(plain)
        except (ValueError, RecursionError):
            return {}
        return value if isinstance(value, dict) else {}


    def _with_references(config, read):
        """A config's options, then those of configs beside it that it references."""
        found = [_options(config, read, 0)]
        references = load_jsonc(read(config) or "").get("references")
        for reference in references if isinstance(references, list) else []:
            path = reference.get("path") if isinstance(reference, dict) else None
            target = _join(posixpath.dirname(config), path) if isinstance(path, str) else None
            if target and target.endswith(".json") and posixpath.dirname(target) == posixpath.dirname(config):
                found.append(_options(target, read, 0))
        return found


    def aliases(importer, read):
        """baseUrl and paths from the nearest tsconfig.json or jsconfig.json."""
        directory = posixpath.dirname(importer)
        while True:
            for name in ("tsconfig.json", "jsconfig.json"):
                config = posixpath.join(directory, name)
                if read(config) is not None:
                    return _with_references(config, read)
            if not directory:
                return []
            directory = posixpath.dirname(directory)


    def _options(config, read, depth):
        data = load_jsonc(read(config) or "")
        directory = posixpath.dirname(config)
        base_url, paths, root = None, {}, directory
        parents = data.get("extends")
        for parent in parents if isinstance(parents, list) else [parents]:
            if isinstance(parent, str) and parent.startswith(".") and depth < 5:
                target = _join(directory, parent)
                if target is not None:
                    target = target if target.endswith(".json") else target + ".json"
                    inherited = _options(target, read, depth + 1)
                    base_url = inherited[0] if inherited[0] is not None else base_url
                    if inherited[1]:
                        paths, root = inherited[1], inherited[2]
        options = data.get("compilerOptions")
        if isinstance(options, dict):
            if isinstance(options.get("baseUrl"), str):
                base_url = _join(directory, options["baseUrl"])
                root = base_url if paths == {} else root
            if isinstance(options.get("paths"), dict):
                paths, root = options["paths"], base_url if base_url is not None else directory
        return base_url, paths, root


    def _alias_bases(spec, paths, root):
        best = None
        for pattern, targets in paths.items():
            prefix, star, suffix = pattern.partition("*")
            if star:
                matched = spec.startswith(prefix) and spec.endswith(suffix) and len(spec) >= len(prefix + suffix)
            else:
                matched = spec == pattern
            if matched and isinstance(targets, list) and (best is None or len(prefix) > best[0]):
                middle = spec[len(prefix):len(spec) - len(suffix)] if star else ""
                best = len(prefix), [_join(root or "", t.replace("*", middle)) for t in targets
                                     if isinstance(t, str)]
        return [base for base in best[1] if base is not None] if best else None


    def _targets(value, depth=0):
        """Every relative path in a package.json `imports` or `exports` entry."""
        if isinstance(value, str):
            return [value] if value.startswith("./") else []
        values = value.values() if isinstance(value, dict) else value if isinstance(value, list) else []
        return [target for inner in values for target in _targets(inner, depth + 1)] if depth < 20 else []


    def _imports_map(importer, read):
        """`imports` of the nearest package.json, in the form of a config's options."""
        directory = posixpath.dirname(importer)
        while True:
            text = read(posixpath.join(directory, "package.json"))
            if text is not None:
                entries = load_jsonc(text).get("imports")
                paths = {key: _targets(value) for key, value in entries.items()} if isinstance(entries, dict) else {}
                return None, paths, directory
            if not directory:
                return None, {}, ""
            directory = posixpath.dirname(directory)


    def package_name(spec):
        return "/".join(spec.split("/")[:2 if spec.startswith("@") else 1])


    def _folder_pattern(directory, glob):
        """`packages/*` is one level deep, `packages/**` any number."""
        path = posixpath.join(directory, glob.strip().removeprefix("./").rstrip("/"))
        parts = (".*" if part == "**" else re.escape(part).replace(r"\*", "[^/]*") for part in path.split("/"))
        return re.compile("/".join(parts))


    def workspaces(manifests):
        """Map the packages of a monorepo to their directories.

        `manifests` maps package.json and pnpm-workspace.yaml paths to their text.
        Two packages with one name are left out.
        """
        included, excluded, names = [], [], {}
        for path, text in manifests.items():
            directory, _, filename = path.rpartition("/")
            if filename == "pnpm-workspace.yaml":
                globs = re.findall(r"""(?m)^[ \t]*-[ \t]*["']?([^"'\s#]+)""", text)
            else:
                data = load_jsonc(text)
                globs = data.get("workspaces")
                globs = globs.get("packages") if isinstance(globs, dict) else globs
                if directory and isinstance(data.get("name"), str):
                    names.setdefault(data["name"], []).append(directory)
            for glob in globs if isinstance(globs, list) else []:
                if isinstance(glob, str):
                    folders = excluded if glob.startswith("!") else included
                    folders.append(_folder_pattern(directory, glob.removeprefix("!")))

        def listed(place):
            return (any(folder.fullmatch(place) for folder in included)
                    and not any(folder.fullmatch(place) for folder in excluded))

        members = {name: [place for place in places if listed(place)]
                   for name, places in names.items()}
        return {name: places[0] for name, places in members.items() if len(places) == 1}


    def manifest_targets(path, text):
        """Files a package.json offers as its entry points."""
        data = load_jsonc(text)
        values = [data.get(key) for key in ("main", "module", "types")]
        found = [value for value in values if isinstance(value, str)] + _targets(data.get("exports"))
        return [target for target in (_join(posixpath.dirname(path), value) for value in found) if target]


    def declares(text, name):
        """Does this package.json list the package as a dependency?"""
        data = load_jsonc(text)
        sections = (data.get(key) for key in ("dependencies", "devDependencies", "peerDependencies",
                                              "optionalDependencies"))
        return any(isinstance(section, dict) and name in section for section in sections)


    def _workspace_bases(spec, directory, read):
        """Paths a package in this repository offers for an import, or None."""
        exports = load_jsonc(read(directory + "/package.json") or "").get("exports")
        rest = spec[len(package_name(spec)):]
        if exports is None:
            return [directory + rest]
        if not isinstance(exports, dict) or not any(key.startswith(".") for key in exports):
            exports = {".": exports}
        return _alias_bases("." + rest, {key: _targets(value) for key, value in exports.items()}, directory)


    def exact_aliases(config, read):
        """Aliases without a wildcard, with the paths they stand for."""
        package = posixpath.basename(config) == "package.json"
        _, paths, root = _imports_map(config, read) if package else _options(config, read, 0)
        return {key: [_join(root or "", t) for t in targets if isinstance(t, str)]
                for key, targets in paths.items() if "*" not in key and isinstance(targets, list)}


    def platform_variant(path, committed):
        """React Native and similar bundlers load B.ios.tsx for './B'."""
        stem = posixpath.splitext(path)[0]
        return any(f"{stem}.{platform}{suffix}" in committed for platform in _PLATFORMS for suffix in SUFFIXES)


    def resolve(importer, spec, read, exists, packages, cache):
        """Candidate files in resolution order.

        `exists` says whether a directory or a file without its suffix is known,
        `packages` comes from workspaces(), and `cache` keeps parsed configs.
        Return None for packages and other specifiers that are not local files,
        and "alias" for ones that look local but cannot be mapped.
        """
        spec = re.split(r"[?]|(?<!^)#", spec, maxsplit=1)[0]
        if not spec or ":" in spec or spec.startswith("/"):
            return None
        if spec in (".", "..") or spec.startswith(("./", "../")):
            base = _join(posixpath.dirname(importer), spec)
            bases = [] if base is None else [base]
        else:
            bases = None
            key = posixpath.dirname(importer), spec.startswith("#")
            if key not in cache:
                cache[key] = aliases(importer, read) + ([_imports_map(importer, read)] if key[1] else [])
            for base_url, paths, root in cache[key]:
                bases = _alias_bases(spec, paths, root)
                if bases is None and base_url is not None and exists(
                        posixpath.join(base_url, spec.split("/")[0])):
                    bases = [posixpath.join(base_url, spec)]
                if bases is not None:
                    break
            if bases is None and package_name(spec) in packages:
                bases = _workspace_bases(spec, packages[package_name(spec)], read)
            if bases is None:
                return "alias" if spec.startswith(("@/", "~/", "#")) else None
        tiers = []
        for base in bases:
            entry = []
            manifest = read(posixpath.join(base, "package.json")) if base else None
            if manifest is not None:
                data = load_jsonc(manifest)
                for key in ("types", "module", "main"):
                    target = _join(base, data[key]) if isinstance(data.get(key), str) else None
                    if target:
                        entry.extend(_tiers(target, False, [])[:-1])
            tiers.extend(_tiers(base, not base or spec.endswith("/") or spec in (".", ".."), entry))
        return tiers

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
jsimports = _load_jsimports()
def _load_commitcheck():
    """Find imports that work on disk but not in the commit about to be made.

    Each import in the index is resolved twice: against the files the commit would
    contain, then against what is here. Only a difference between the two is
    reported. Committed files are read from Git blobs. Tracked working files are
    read only to see whether an unstaged edit supplies a missing name. Untracked
    and ignored files are matched by path and never opened.
    """
    import os
    import posixpath
    import re
    import unicodedata



    _MAX_BLOB = 1024 * 1024
    _MAX_TOTAL = 64 * 1024 * 1024
    _MAX_FILES = 20000
    _MAX_DEPENDENCIES = 256 * 1024
    _OTHER_SOURCE = (".vue", ".svelte", ".astro", ".mdx", ".pyi", ".go", ".rs", ".java", ".kt", ".rb", ".php", ".c",
                     ".cc", ".cpp", ".h", ".hpp", ".cs", ".swift", ".scala", ".ipynb", ".pyx")
    _COMPILED = (".pyx", ".c", ".cpp", ".so", ".pyd")
    _IMPORTS_PYTHON = (".pyi", ".pyx", ".ipynb")
    _IMPORTS_SCRIPTS = (".vue", ".svelte", ".astro", ".mdx")
    _SHEBANG = re.compile(r"#!.*\b(?:python|node)")
    _DEPENDENCIES = re.compile(r"(?:requirements[\w.-]*\.(?:txt|in)|pyproject\.toml|setup\.(?:py|cfg)"
                               r"|Pipfile|environment\.ya?ml)")
    _DECLARATIONS = (".d.ts", ".d.mts", ".d.cts")
    _REGULAR = (b"100644", b"100755")
    _LINKS = (b"120000", b"160000")
    _DOT_SPECIFIER = re.compile(r"""["'](?:\.{1,2}/)*\.{1,2}/?["']""")


    def _is_python(path):
        return path.endswith(".py")


    def _is_source(path):
        return _is_python(path) or path.endswith(jsimports.SUFFIXES)


    def _parse(path, text):
        return (pyimports if _is_python(path) else jsimports).parse(path, text)


    def _normal(name):
        return unicodedata.normalize("NFC", name)


    def _spec(ref):
        return ref.spec if hasattr(ref, "spec") else "." * ref.level + ref.module


    def _mentions(module, ref, name):
        return any(_spec(other) == _spec(ref) and (name is None or name in other.names)
                   for other in module.refs)


    def _described(ref, name):
        return f"imports {name!r} from {_spec(ref)!r}" if name else f"imports {_spec(ref)!r}"


    def _parents(paths):
        found = set()
        for path in paths:
            while "/" in path:
                path = path.rpartition("/")[0]
                if path in found:
                    break
                found.add(path)
        return found


    def _above(path):
        """Every directory that contains a path, down from the root."""
        return {path[:i] for i, char in enumerate(path) if char == "/"} | {""}


    class _Snapshot:
        def __init__(self, repo):
            self.repo = _worktree(repo)
            self.head_id = _head(self.repo)
            _, self.raw_index = _git(self.repo, "ls-files", "--stage", "-z", "--full-name", "--", ":/")
            self.index = contextio._inventory(self.raw_index, True)
            self.head = {}
            if self.head_id:
                _, tree = _git(self.repo, "ls-tree", "-r", "-z", "--full-tree", self.head_id[0])
                self.head = contextio._inventory(tree, False)
            self.changed, self.renamed_from = self._staged()
            intent = {path for path in self.index if path not in self.head and path not in self.changed}
            self.intent = intent
            self.commit = set(self.index) - intent
            self.untracked = untracked_paths(self.repo) | intent
            self.nested = tuple(path for path in self.untracked if path.endswith("/"))
            self.links = tuple(path + "/" for path in self.commit if self.index[path][0] in _LINKS)
            self.folded = {path.lower(): path for path in self.untracked | self.commit}
            _, top = _git(self.repo, "rev-parse", "--show-toplevel")
            self.top = os.fsdecode(top.removesuffix(b"\n"))
            everything = self.commit | self.untracked | set(self.head)
            self.directories = _parents(everything)
            self.directories_kept = _parents(self.commit)
            self.namespaces = _parents(path for path in self.commit if _is_python(path))
            self.projects = pyimports.projects(self.commit)
            self.stems = {posixpath.splitext(path)[0] for path in everything}
            self.known = self.index.keys() | self.head.keys()
            self.blobs = {}
            self.absent = set()
            self.listings = {}
            self.sparse = None
            self.excludes = None
            self.ignorable = {}

        def _staged(self):
            _, raw = _git(self.repo, "diff", "--cached", "--name-status", "-z", "-M", "--no-color",
                          "--no-relative", "--no-ext-diff", "--no-textconv",
                          "--ignore-submodules=none", *self.head_id, "--")
            fields = raw.removesuffix(b"\0").split(b"\0") if raw else []
            changed, renamed_from, i = set(), {}, 0
            while i < len(fields):
                status = fields[i][:1]
                names = 2 if status in (b"R", b"C") else 1
                paths = [f.decode("utf-8", "surrogateescape") for f in fields[i + 1:i + 1 + names]]
                changed.add(paths[-1])
                if status == b"R":
                    renamed_from[paths[1]] = paths[0]
                i += 1 + names
            return changed, renamed_from

        def verify(self):
            contextio._verify(self.repo, self.head_id, self.raw_index, "the commit check")

        def load(self, ids):
            ids = sorted(set(ids) - self.blobs.keys())
            if not ids:
                return
            sizes = contextio._sizes(self.repo, ids, skip_missing=True)
            self.absent.update(set(ids) - sizes.keys())
            texts = contextio._texts(self.repo, {i: n for i, n in sizes.items() if n <= _MAX_BLOB})
            self.blobs.update({i: texts.get(i) for i in ids})

        def blob_id(self, view, path):
            tree = self.head if view == "head" else self.index
            if path not in tree or tree[path][0] not in _REGULAR or (view != "head" and path not in self.commit):
                return None
            return tree[path][1]

        def text(self, view, path):
            """Text of one file in "head", the "commit" or the tracked "work" copy."""
            oid = self.blob_id(view, path)
            if oid is None:
                return None
            if view != "work":
                self.load([oid])
                return self.blobs[oid]
            if not self.on_disk(path):
                return None
            try:
                with open(os.path.join(self.top, path), "rb") as stream:
                    data = stream.read(_MAX_BLOB + 1)
                return None if len(data) > _MAX_BLOB or b"\0" in data else data.decode("utf-8")
            except (OSError, UnicodeDecodeError):
                return None

        def _listing(self, directory):
            if directory not in self.listings:
                try:
                    self.listings[directory] = {_normal(name): name for name in os.listdir(directory)}
                except OSError:
                    self.listings[directory] = {}
            return self.listings[directory]

        def on_disk(self, path):
            """A regular file with exactly this spelling, reached without links."""
            current = self.top
            for part in path.split("/"):
                name = self._listing(current).get(_normal(part))
                if name is None or part == ".git":
                    return False
                current = os.path.join(current, name)
                if os.path.islink(current):
                    return False
            return os.path.isfile(current)

        def exists(self, stem):
            """A directory, or a file once its suffix is removed."""
            return stem in self.directories or stem in self.stems

        def outside_sparse_checkout(self, path):
            if self.sparse is None:
                _, raw = _git(self.repo, "ls-files", "-t", "-z", "--full-name", "--", ":/")
                self.sparse = {row[2:].decode("utf-8", "surrogateescape")
                               for row in raw.split(b"\0") if row.startswith(b"S ")}
            return path in self.sparse

        def would_ignore(self, path):
            """Git would ignore this path, whether or not it exists."""
            if self.excludes is None:
                self.excludes = _excludes(self.repo)
            if path not in self.ignorable:
                status, _ = _git(self.repo, *self.excludes, "check-ignore", "-q", "--no-index", "--",
                                 os.path.join(self.top, path), check=False)
                self.ignorable[path] = status == 0
            return self.ignorable[path]

        def unread(self, view, path):
            """Why a file's text is not available."""
            if self.blob_id(view, path) in self.absent:
                return "not downloaded in this partial clone"
            return "over 1 MiB or not UTF-8"

        def committed(self, path):
            return path in self.commit or path.startswith(self.links)

        def ignored(self, path):
            return path not in self.untracked and path not in self.index and self.on_disk(path)

        def locate(self, tiers):
            """Say where an import's target is, preferring what will be committed."""
            declared = None
            for tier in tiers:
                for path in tier:
                    if self.committed(path):
                        if not path.endswith(_DECLARATIONS):
                            return "committed", [path]
                        declared = declared or path
            for state, present in (("untracked", self.untracked.__contains__), ("ignored", self.ignored),
                                   ("gone", self.head.__contains__)):
                for tier in tiers:
                    hits = [path for path in tier if present(path)]
                    hits = [p for p in hits if not p.endswith(_DECLARATIONS)] or ([] if declared else hits)
                    hits = [p for p in hits
                            if not (_is_python(p) and p[:-3] + "/__init__.py" in hits)]
                    if hits:
                        return state, hits
            if declared:
                return "committed", [declared]
            return self.linked(tiers)

        def linked(self, tiers):
            """Find a target that is only reachable through an untracked directory link."""
            for target in (path for tier in tiers for path in tier):
                path = target
                while "/" in path:
                    path = path.rpartition("/")[0]
                    if (path in self.untracked and os.path.islink(os.path.join(self.top, path))
                            and os.path.isfile(os.path.join(self.top, target))):
                        return "untracked", [path]
            return "none", []


    def _import_line(stems):
        """Match a line that seems to import one of these module names."""
        names = "|".join(map(re.escape, sorted(stems - {""})))
        return re.compile(rf"\b(?:from|import|require)\b[^\n]*(?<![\w-])(?:{names})(?![\w-])") if names else None


    class _Check:
        def __init__(self, snapshot):
            self.snapshot = snapshot
            self.parsed = {}
            self.tiers = {}
            self.warnings = {}
            self.notes = {}
            self.skipped = {}
            self.checked = 0
            self.dynamic = 0
            self.aliases = set()
            self.configs = {}
            self.packages = None

        def module(self, view, path):
            key = view, path
            if key not in self.parsed:
                s = self.snapshot
                text = s.text(view, path) if _is_source(path) else None
                if text is None:
                    self.parsed[key] = None
                    if view != "work" and s.blob_id(view, path) in s.absent:
                        self.skipped[path] = s.unread(view, path)
                else:
                    self.parsed[key] = _parse(path, text)
            return self.parsed[key]

        def present(self, view):
            return self.snapshot.head if view == "head" else self.snapshot.commit

        def python_tiers(self, importer, level, module, package_only=False):
            key = posixpath.dirname(importer), level, module, package_only
            if key not in self.tiers:
                s = self.snapshot
                stems = pyimports.stems(importer, level, module, s.known, s.directories.__contains__,
                                        s.commit, s.projects)
                modules = [name for stem in stems for name in pyimports.files(stem, package_only)]
                self.tiers[key] = stems, [modules, [name + "i" for name in modules]]
            return self.tiers[key]

        def locate_python(self, importer, level, module):
            s = self.snapshot
            stems, (modules, stubs) = self.python_tiers(importer, level, module, not module)
            state, hits = s.locate([modules])
            if state != "committed":
                compiled = [stem + suffix for stem in stems for suffix in _COMPILED]
                found = [path for path in compiled if path in s.commit]
                stub = [path for path in stubs if path in s.commit]
                if found or (stub and state == "none"):
                    return "committed", (found or stub)[:1]
                if state == "none":
                    state, hits = s.locate([stubs])
            if state == "gone":
                if any(stem in s.namespaces for stem in stems):
                    return "namespace", hits
                if stub or ("." not in module and self.moved_root(hits[0])):
                    return "ambiguous", hits
            if state in ("untracked", "gone") and not level and self.is_dependency(importer, module, state):
                return "ambiguous", hits
            if state in ("untracked", "ignored", "gone") and not level and "." in module:
                tail = "/" + module.replace(".", "/")
                root, found, _ = ("/" + hits[0]).partition(tail)
                package = (root + "/").lstrip("/") + module.split(".")[0] + "/"
                copies = tail + ".py", tail + "/__init__.py"
                if found and not importer.startswith(package) and any(p.endswith(copies) for p in s.commit):
                    return "ambiguous", hits
            return state, hits

        def moved_root(self, path):
            """Was this top-level package moved under a folder that is not a package?"""
            if not path.endswith("/__init__.py"):
                return False
            committed = self.snapshot.commit
            tail = "/" + "/".join(path.split("/")[-2:])
            return any(("/" + new).endswith(tail) and ("/" + new)[1:-len(tail) + 1] + "__init__.py" not in committed
                       for new in committed)

        def is_dependency(self, importer, module, state):
            """A declared requirement may supply a top-level name this commit has no copy of."""
            s = self.snapshot
            top = module.split(".")[0]
            if top in s.namespaces or top + ".py" in s.commit or top in s.projects:
                return False
            above = _above(importer)
            above |= {posixpath.join(folder, "requirements") for folder in above}
            files = [path for path in sorted(s.commit)
                     if posixpath.dirname(path) in above and _DEPENDENCIES.fullmatch(posixpath.basename(path))]

            def declared(view):
                found = set()
                for path in files:
                    text = s.text(view, path) or ""
                    if len(text) > _MAX_DEPENDENCIES:
                        self.skipped[path] = "dependency file over 256 KiB"
                    else:
                        found |= pyimports.requirements(path, text)
                return found

            name = top.replace("_", "-").lower()
            now = declared("commit")
            if name in now or state != "gone":
                return name in now
            usual = {"py" + name, name + "py", "python-" + name, name + "-python"}
            return not usual.isdisjoint(now - declared("head"))

        def is_package(self, importer, spec):
            """Does a package.json above the importer list this as an outside package?"""
            s, name = self.snapshot, jsimports.package_name(spec)
            if spec.startswith(".") or self.workspaces().get(name) in s.directories_kept:
                return False
            manifests = (posixpath.join(folder, "package.json") for folder in _above(importer))
            return any(jsimports.declares(s.text("commit", path) or "", name) for path in manifests)

        def workspaces(self):
            """Packages of this monorepo, including ones this commit deletes."""
            if self.packages is None:
                self.packages = {**self.read_workspaces("head"), **self.read_workspaces("commit")}
            return self.packages

        def read_workspaces(self, view):
            s = self.snapshot
            paths = [path for path in sorted(self.present(view)) if "node_modules/" not in path
                     and posixpath.basename(path) in ("package.json", "pnpm-workspace.yaml")]
            s.load(filter(None, (s.blob_id(view, path) for path in paths)))
            return jsimports.workspaces({path: s.text(view, path) or "" for path in paths})

        def js_tiers(self, view, importer, spec):
            s = self.snapshot

            def read(path):
                if view == "head":
                    return s.text("head", path)
                if path in s.commit:
                    return s.text("commit", path)
                deleted = path.endswith("/package.json") and posixpath.dirname(path) not in s.directories_kept
                return s.text("head", path) if deleted else None

            return jsimports.resolve(importer, spec, read, s.exists, self.workspaces(),
                                     self.configs.setdefault(view == "head", {}))

        def find(self, view, importer, ref, name=None):
            """The file this import loads from `view`, if it is there."""
            if _is_python(importer):
                module = ".".join(filter(None, (ref.module, name)))
                _, tiers = self.python_tiers(importer, ref.level, module, not module)
            else:
                tiers = self.js_tiers(view, importer, ref.spec)
            if not isinstance(tiers, list):
                return None
            paths = self.present(view)
            return next((path for tier in tiers for path in tier if path in paths), None)

        def star_target(self, view, path, star):
            if _is_python(path):
                _, tiers = self.python_tiers(path, star[0], star[1], not star[1])
            else:
                tiers = self.js_tiers(view, path, star)
            if not isinstance(tiers, list):
                return None
            return next((p for tier in tiers for p in tier if p in self.present(view)), None)

        def star_sources(self, located):
            """Committed files whose names reach a module through star re-exports."""
            state, paths = located
            found, pending = set(), list(paths[:1]) if state == "committed" else []
            while pending:
                path = pending.pop()
                module = self.module("commit", path)
                if path in found or module is None:
                    continue
                found.add(path)
                targets = (self.star_target("commit", path, star) for star in module.stars)
                pending.extend(target for target in targets if target)
            return found

        def provides(self, view, path, name, seen=()):
            """The file that defines name, False, or None when a static read cannot tell."""
            module = self.module(view, path)
            if module is None or len(seen) > 8 or path in seen:
                return None
            if name in module.names or (_is_python(path) and name.startswith("__")):
                return path
            if module.open:
                return None
            if not _is_python(path) and name == "default":
                return False
            unknown = False
            for star in module.stars:
                target = self.star_target(view, path, star)
                found = None if target is None else self.provides(view, target, name, (*seen, path))
                if found:
                    return found
                unknown |= found is None
            return None if unknown else False

        def exported(self, view, path, seen=()):
            module = self.module(view, path)
            if module is None or module.open or len(seen) > 8 or path in seen:
                return None
            names = set(module.names)
            for star in module.stars:
                target = self.star_target(view, path, star)
                inner = None if target is None else self.exported(view, target, (*seen, path))
                if inner is None:
                    return None
                names.update(inner - {"default"})
            return names

        def add(self, table, state, path, importer, ref, detail):
            key = path, importer
            if key not in table or ref.line < table[key]["line"]:
                table[key] = dict(path=path, state=state, importer=importer, line=ref.line,
                                  imports=_spec(ref), detail=detail)

        def failed_before(self, importer, ref, name):
            """The same import was already there in HEAD and did not work then."""
            old = self.snapshot.renamed_from.get(importer, importer)
            module = self.module("head", old)
            if module is None or not _mentions(module, ref, name):
                return False
            if name and _is_python(old) and self.find("head", old, ref, name):
                return False
            target = self.find("head", old, ref)
            if name:
                return target is None or self.provides("head", target, name) is False
            return target is None

        def warn(self, state, path, importer, ref, name, detail):
            if self.failed_before(importer, ref, name):
                if importer in self.snapshot.changed:
                    self.add(self.notes, "already-missing", path, importer, ref,
                             _described(ref, name) + "; it was already missing before this commit")
            elif ref.optional:
                self.add(self.notes, "optional", path, importer, ref,
                         _described(ref, name) + "; the code around it may handle the failure")
            else:
                self.add(self.warnings, state, path, importer, ref, detail)

        def broken(self, path, importer, ref, name, reason):
            """The commit breaks an import. Prefer the unstaged fix if there is one."""
            s = self.snapshot
            what = _described(ref, name)
            if not s.on_disk(importer) and not s.outside_sparse_checkout(importer):
                self.warn("unstaged", importer, importer, ref, name,
                          f"{what}, {reason}; its deletion is not staged")
                return
            work = s.text("work", importer)
            if work is not None and work != s.text("commit", importer):
                module = _parse(importer, work)
                if module is not None and not _mentions(module, ref, name):
                    self.warn("unstaged", importer, importer, ref, name,
                              f"{what}, {reason}; the unstaged copy does not")
                    return
            self.warn("broken", path, importer, ref, name, f"{what}, {reason}")

        def report(self, importer, ref, name, located):
            state, hits = located
            if state in ("committed", "none"):
                if state == "none" and not (self.moved_away(importer, ref, name)
                                            or self.case_differs(importer, ref)):
                    self.unresolved(importer, ref, name)
                return
            s = self.snapshot
            what = _described(ref, name)
            path = hits[0]
            if state == "untracked" and len(hits) == 1 and not s.on_disk(path):
                self.add(self.notes, "link", path, importer, ref, what + "; symbolic links are not followed")
            elif state == "ambiguous" or (state == "untracked" and len(hits) > 1):
                reason = "could be any of " + ", ".join(map(repr, hits)) if len(hits) > 1 else (
                    "a build, another file or an installed package may supply it")
                self.add(self.notes, "ambiguous", path, importer, ref, f"{what}; {reason}")
            elif state == "ignored":
                nested = path.startswith(s.nested)
                self.add(self.notes, "ignored", path, importer, ref,
                         what + ("; it is inside another repository" if nested else "; Git ignores that file"))
            elif state == "untracked":
                intent = path in s.intent
                self.warn("intent-to-add" if intent else "untracked", path, importer, ref, name,
                          what + ("; only 'git add -N' was run" if intent else ""))
            else:
                moved = next((new for new, old in s.renamed_from.items() if old == path), None)
                reason = f"which this commit renames to {moved!r}" if moved else "which this commit deletes"
                self.broken(path, importer, ref, name, reason)

        def moved_away(self, importer, ref, name):
            """A renamed file keeps a relative import that only worked from its old path."""
            old = self.snapshot.renamed_from.get(importer)
            if old and _spec(ref).startswith(".") and self.find("head", old, ref, name):
                self.broken(importer, importer, ref, name, "which does not resolve from the file's new path")
                return True
            return False

        def case_differs(self, importer, ref):
            if _is_python(importer):
                return False
            for path in (p for tier in self.js_tiers("commit", importer, ref.spec) for p in tier):
                actual = self.snapshot.folded.get(path.lower())
                if actual in self.snapshot.untracked:
                    self.warn("untracked", actual, importer, ref, None,
                              _described(ref, None) + "; letter case differs too")
                    return True
                if actual and actual != path:
                    self.add(self.notes, "case", actual, importer, ref,
                             _described(ref, None) + "; letter case differs from the committed file")
                    return True
            return False

        def unresolved(self, importer, ref, name):
            """A relative import added by this commit that matches nothing at all."""
            if (name is None and _spec(ref).startswith(".") and not ref.optional
                    and importer in self.snapshot.changed and not self.failed_before(importer, ref, name)
                    and not self.built_or_platform_file(importer, ref)):
                self.add(self.notes, "unresolved", importer, importer, ref,
                         _described(ref, name) + "; no matching file found in this repository")

        def built_or_platform_file(self, importer, ref):
            s = self.snapshot
            if not _is_python(importer):
                bases = [path for tier in self.js_tiers("commit", importer, ref.spec)[:1] for path in tier]
                return any(jsimports.platform_variant(path, s.commit | s.untracked) for path in bases)
            for stem in self.python_tiers(importer, ref.level, ref.module)[0]:
                directory, _, leaf = stem.rpartition("/")
                if any(name.startswith(leaf + ".") and name.endswith((".so", ".pyd"))
                       for name in s._listing(os.path.join(s.top, directory))):
                    return True
            return False

        def check_name(self, importer, ref, base, name, sub):
            """`base` is committed. Does it, or a submodule, really supply `name`?"""
            provided = self.provides("commit", base, name)
            if provided:
                return
            state, hits = sub
            if state == "untracked" and (provided is None or len(hits) > 1):
                self.add(self.notes, "ambiguous", hits[0], importer, ref,
                         _described(ref, name) + f"; {base!r} may define it itself")
            elif provided is None:
                return
            elif edited := self.provides("work", base, name):
                self.warn("unstaged", edited, importer, ref, name,
                          _described(ref, name) + "; only the unstaged copy defines it")
            elif state != "none":
                self.report(importer, ref, name, sub)
            elif source := self.provided_before(importer, ref, base, name):
                self.broken(source, importer, ref, name, "which this commit removes")
            elif edited is None and not ref.attribute and self.has_unstaged_edit(base):
                self.warn("unstaged", base, importer, ref, name,
                          _described(ref, name) + "; the staged copy does not define it, the unstaged one may")
            else:
                self.moved_away(importer, ref, name)

        def has_unstaged_edit(self, path):
            work = self.snapshot.text("work", path)
            return work is not None and work != self.snapshot.text("commit", path)

        def provided_before(self, importer, ref, base, name):
            """The file in HEAD that gave this import its name, under its old path if it moved."""
            renamed = self.snapshot.renamed_from
            loaded = self.find("head", renamed.get(importer, importer), ref)
            for path in (renamed.get(base, base), loaded):
                source = self.provides("head", path, name) if path else None
                if source:
                    return source
            return None

        def preload(self, paths):
            """Read both versions of several files with one Git call."""
            s = self.snapshot
            paths = [path for path in paths if _is_source(path)]
            ids = [s.blob_id(view, s.renamed_from.get(path, path) if view == "head" else path)
                   for path in paths for view in ("commit", "head")]
            s.load(filter(None, ids))

        def check_python(self, importer, ref, affected):
            if ref.attribute and self.is_object(importer, ref):
                return
            base = self.locate_python(importer, ref.level, ref.module)
            if affected is None and not ref.attribute:
                self.shadowed(importer, ref, base)
            if affected is not None:
                modules = [ref.module] + [".".join(filter(None, (ref.module, n))) for n in ref.names]
                reachable = (path for module in modules
                             for tier in self.python_tiers(importer, ref.level, module, not module)[1]
                             for path in tier)
                if affected.isdisjoint(reachable) and affected.isdisjoint(self.star_sources(base)):
                    return
            if not ref.names:
                if base[0] != "namespace":
                    self.report(importer, ref, None, base)
                return
            plain_module = base[0] == "committed" and not base[1][0].endswith("__init__.py")
            for name in ref.names:
                sub = "none", []
                if not plain_module:
                    sub = self.locate_python(importer, ref.level, ".".join(filter(None, (ref.module, name))))
                if sub[0] in ("committed", "namespace"):
                    continue
                if base[0] == "namespace":
                    self.report(importer, ref, name, sub if sub[0] != "none" else ("gone", base[1]))
                elif base[0] == "committed":
                    self.check_name(importer, ref, base[1][0], name, sub)
                else:
                    self.report(importer, ref, None, base)
                    self.report(importer, ref, name, sub)

        def is_object(self, importer, ref):
            """`from pkg import config` may bind an object rather than pkg/config.py."""
            parent, _, leaf = ref.module.rpartition(".")
            if not parent and not ref.level:
                return False
            state, paths = self.locate_python(importer, ref.level, parent)
            return state == "committed" and self.provides("commit", paths[0], leaf) is not False

        def shadowed(self, importer, ref, base):
            """A script loads the untracked module beside it before a committed one at the root."""
            directory = posixpath.dirname(importer)
            sibling = posixpath.join(directory, ref.module + ".py")
            if (base[0] == "committed" and directory and not ref.level and "." not in ref.module
                    and sibling in self.snapshot.untracked
                    and sibling in self.python_tiers(importer, 0, ref.module)[1][0]):
                self.add(self.notes, "ambiguous", sibling, importer, ref,
                         _described(ref, None) + f"; could be this file or {base[1][0]!r}")

        def check_script(self, importer, ref, affected):
            tiers = self.js_tiers("commit", importer, ref.spec)
            if tiers == "alias":
                self.aliases.add((importer, ref.spec))
            if not isinstance(tiers, list):
                return
            s = self.snapshot
            located = s.locate(tiers)
            if located[0] == "gone":
                located = self.replaced(importer, ref, tiers, located[1])
            elif located[0] == "untracked" and self.is_package(importer, ref.spec):
                located = "ambiguous", located[1]
            elif located[0] == "ignored" and jsimports.package_name(ref.spec) in self.workspaces():
                return
            if affected is not None and affected.isdisjoint(path for tier in tiers for path in tier) and (
                    affected.isdisjoint(self.star_sources(located))):
                return
            if located[0] != "committed":
                self.report(importer, ref, None, located)
                return
            if not ref.spec.startswith(".") and sum(tier[0] in s.commit for tier in tiers if len(tier) == 1) > 1:
                return
            for name in ref.names:
                self.check_name(importer, ref, located[1][0], name, ("none", []))

        def replaced(self, importer, ref, tiers, hits):
            """Something else may stand in for a deleted script."""
            committed, path = self.snapshot.commit, hits[0]
            declared = [p for tier in tiers for p in tier if p.endswith(_DECLARATIONS) and p in committed]
            if declared and ref.types_only:
                return "committed", declared[:1]
            outside = not ref.spec.startswith(".") and (
                path.endswith(_DECLARATIONS) or self.is_package(importer, ref.spec))
            was_typescript = path.endswith((".ts", ".tsx", ".mts", ".cts"))
            if self.becomes_build_output(importer, ref.spec, path):
                return "ambiguous", hits
            if (declared and was_typescript) or outside or jsimports.platform_variant(path, committed):
                return "ambiguous", hits
            return "gone", hits

        def becomes_build_output(self, importer, spec, path):
            """Is a deleted script, or the package entry that replaces it, ignored by Git?"""
            s = self.snapshot
            if s.would_ignore(path):
                return True
            manifests = (posixpath.join(folder, "package.json") for folder in sorted(_above(path), key=len, reverse=True))
            manifest = next((m for m in manifests if m in s.commit), None)
            if manifest is None:
                return False
            folder = posixpath.normpath(posixpath.join(posixpath.dirname(importer), spec))
            if spec.startswith(".") and folder != posixpath.normpath(posixpath.dirname(manifest)):
                return False
            targets = jsimports.manifest_targets(manifest, s.text("commit", manifest) or "")
            return any(target not in s.commit and s.would_ignore(target) for target in targets)

        def check_file(self, importer, affected=None):
            """`affected` limits an unchanged file to imports this commit can break."""
            module = self.module("commit", importer)
            if module is None:
                unreadable = self.snapshot.text("commit", importer) is None
                reason = "could not parse" if _is_python(importer) else "could not parse, or bundled code"
                self.skipped[importer] = self.snapshot.unread("commit", importer) if unreadable else reason
                return
            self.checked += 1
            if affected is None:
                self.dynamic += module.dynamic
            self.preload(filter(None, (self.find("commit", importer, ref) for ref in module.refs)))
            check = self.check_python if _is_python(importer) else self.check_script
            for ref in module.refs:
                check(importer, ref, affected)

        def removals(self):
            """Paths this commit deletes, and modules that lose exported names."""
            s = self.snapshot
            removed = set(s.head) - s.commit
            lost = {}
            for path in s.changed & s.commit:
                old = s.renamed_from.get(path, path)
                if old != path or path not in s.head or not _is_source(path):
                    continue
                before, after = self.exported("head", path), self.exported("commit", path)
                if before is not None and after is not None and before - after:
                    lost[path] = before - after
            return removed, lost

        def callers(self, affected, names):
            """Unchanged source files that might import something affected."""
            s = self.snapshot
            words, stems, dots = set(names), set(), False
            for path in affected:
                directory, _, filename = path.rpartition("/")
                stem = filename.split(".")[0]
                if stem in ("__init__", "index", "package"):
                    dots |= stem == "index"
                    stem = directory.rpartition("/")[2]
                stems.add(stem)
            words = (words | stems | self.exact_aliases(affected)) - {""}
            words.update(name for name, folder in self.workspaces().items()
                         if any(path.startswith(folder + "/") for path in affected))
            unchanged = [p for p in sorted(s.commit - s.changed) if s.blob_id("commit", p)]
            paths = [p for p in unchanged if _is_source(p)]
            self.unsupported_callers(unchanged, affected, stems)
            if not paths or not (words or dots):
                return []
            if len(paths) > _MAX_FILES:
                self.skipped["(unchanged files)"] = f"more than {_MAX_FILES} source files; callers not checked"
                return []
            ids = sorted({s.blob_id("commit", p) for p in paths})
            sizes = contextio._sizes(s.repo, ids, skip_missing=True)
            if sum(n for n in sizes.values() if n <= _MAX_BLOB) > _MAX_TOTAL:
                self.skipped["(unchanged files)"] = "source exceeds 64 MiB; callers not checked"
                return []
            s.load(ids)
            pattern = re.compile("|".join(map(re.escape, sorted(words)))) if words else None
            found = []
            for path in paths:
                text = s.blobs[s.blob_id("commit", path)]
                if text is None:
                    self.skipped[path] = s.unread("commit", path)
                elif (pattern and pattern.search(text)) or (dots and _DOT_SPECIFIER.search(text)):
                    found.append(path)
            return found

        def unsupported_callers(self, paths, affected, stems):
            """List notebooks and components that seem to import something affected."""
            s = self.snapshot
            suffixes = (_IMPORTS_PYTHON if any(map(_is_python, affected)) else ()) + (
                _IMPORTS_SCRIPTS if any(path.endswith(jsimports.SUFFIXES) for path in affected) else ())
            imported = _import_line(stems)
            paths = [path for path in paths if suffixes and path.endswith(suffixes)]
            if not paths or not imported:
                return
            ids = {path: s.blob_id("commit", path) for path in paths}
            sizes = contextio._sizes(s.repo, sorted(set(ids.values())), skip_missing=True)
            if sum(size for size in sizes.values() if size <= _MAX_BLOB) > _MAX_TOTAL:
                sizes = {}
            s.load(oid for oid, size in sizes.items() if size <= _MAX_BLOB)
            unread = 0
            for path, oid in ids.items():
                text = s.blobs.get(oid)
                unread += text is None
                if text is not None and imported.search(text):
                    self.skipped[path] = "may import a removed file; language not supported"
            if unread:
                self.skipped["(notebooks and components)"] = f"{unread} unchanged file(s) too large or unreadable"

        def exact_aliases(self, affected):
            s = self.snapshot
            if not any(path.endswith(jsimports.SUFFIXES) for path in affected):
                return set()
            known = {posixpath.splitext(path)[0] for path in affected} | affected
            known |= {posixpath.dirname(path) for path in affected if posixpath.basename(path).startswith("index.")}
            configs = [path for path in s.commit
                       if re.fullmatch(r"(?:[tj]sconfig[\w.-]*|package)\.json", posixpath.basename(path))]
            return {key for config in configs
                    for key, targets in jsimports.exact_aliases(config, lambda p: s.text("commit", p)).items()
                    if any(t is not None and (t in known or posixpath.splitext(t)[0] in known) for t in targets)}

        def has_shebang(self, path):
            text = None if "." in posixpath.basename(path) else self.snapshot.text("commit", path)
            return bool(text and _SHEBANG.match(text))

        def run(self):
            s = self.snapshot
            staged = sorted(s.changed & s.commit)
            self.preload([p for p in staged if _is_source(p)])
            for path in staged:
                if s.index[path][0] not in _REGULAR:
                    continue
                if _is_source(path):
                    self.check_file(path)
                elif path.endswith(_OTHER_SOURCE) or self.has_shebang(path):
                    self.skipped[path] = "language not supported"
            removed, lost = self.removals()
            affected = removed | lost.keys()
            if affected:
                names = set().union(*lost.values()) if lost else set()
                for path in self.callers(affected, names):
                    self.check_file(path, affected)
            s.verify()


    def check(repo):
        """Warnings are imports the commit would break. Notes never fail --check."""
        run = _Check(_Snapshot(repo))
        run.run()

        def ordered(table):
            return sorted(table.values(), key=lambda r: (r["path"], r["importer"], r["line"]))

        warned = set(run.warnings)
        return dict(checked=run.checked, warnings=ordered(run.warnings),
                    notes=ordered({k: v for k, v in run.notes.items() if k not in warned}),
                    skipped=[dict(path=p, reason=r) for p, r in sorted(run.skipped.items())],
                    dynamic_imports=run.dynamic, unresolved_aliases=len(run.aliases))

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
commitcheck = _load_commitcheck()

ASSETS = {'dashboard.html': '<!doctype html>\n<html lang="en">\n<head>\n  <meta charset="utf-8">\n  <meta name="viewport" content="width=device-width, initial-scale=1">\n  <meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'self\' \'unsafe-inline\'; style-src \'self\' \'unsafe-inline\'; img-src data:; connect-src \'none\'; base-uri \'none\'; form-action \'none\'">\n  <title>OmitMeter \xb7 Git omission review</title>\n  <link rel="stylesheet" href="style.css">\n</head>\n<body>\n  <header class="masthead">\n    <div class="brand"><svg xmlns="http://www.w3.org/2000/svg" class="om-wordmark" role="img" aria-label="OmitMeter" viewBox="0 0 202 30" width="202" height="30"><g fill="#ff4356"><path d="M1 4h7l8 13 8-13h7L16 29z"/><path d="m11 1 5 9 5-9zM0 10l8 14H0zm32 0v14h-8z"/></g><g transform="translate(43,5) skewX(-8) scale(.95,1)" fill="#f3f1f2" fill-rule="evenodd"><path d="M0 4 4 0h12v16l-4 4H0zm5 1v10h6V5zM19 20V0h5l5 8 5-8h5v20h-5V9l-5 8-5-8v11zm23 0V0h5v20zm8-20h16v5h-5v15h-6V5h-5z"/><path fill="#ff4356" d="M70 20V0h5l5 8 5-8h5v20h-5V9l-5 8-5-8v11zm23 0V0h15v5H98v3h8v4h-8v3h10v5zm18-20h16v5h-5v15h-6V5h-5zm19 20V0h14v5h-9v3h7v4h-7v3h9v5zM147 20V0h13l3 3v8l-3 3 4 6h-6l-4-6h-2v6zm5-15v5h6V5z" transform="translate(0,0)"/></g></svg></div>\n    <nav class="tabs" role="tablist" aria-label="Workspace">\n      <button id="tab-review" role="tab" aria-selected="true" aria-controls="review" type="button">Review</button>\n      <button id="tab-replay" role="tab" aria-selected="false" aria-controls="replay" type="button">Replay</button>\n      <button id="tab-policy" role="tab" aria-selected="false" aria-controls="summary" type="button">Policy</button>\n    </nav>\n    <div class="edition"><span id="mode"></span><span class="offline">Local \xb7 read-only</span></div>\n  </header>\n  <main>\n    <section class="pane review-pane" id="review" role="tabpanel" aria-labelledby="tab-review">\n      <div class="review-layout">\n        <aside class="file-sidebar" aria-label="Changed files">\n          <h2 id="staged-label">Staged files</h2>\n          <ul id="staged" class="path-list"></ul>\n          <h2>Automatic warning</h2>\n          <p id="engine-label"></p>\n          <button id="candidate-item" class="file-row candidate" type="button" aria-pressed="false" hidden><span id="candidate-item-path"></span><small id="candidate-item-status"></small></button>\n          <p id="no-candidate" class="empty-note" hidden>No candidate</p>\n        </aside>\n        <article class="review-main">\n          <section class="local-panel" id="missing-panel" aria-labelledby="missing-title" hidden>\n            <div class="section-head">\n              <h2 id="missing-title">Broken in this commit</h2>\n            </div>\n            <p>Imports in the staged version that the commit cannot satisfy.</p>\n            <ul id="missing-paths"></ul>\n          </section>\n          <section class="local-panel" id="local-panel" aria-labelledby="local-title" hidden>\n            <div class="section-head">\n              <h2 id="local-title">Staging gaps</h2>\n              <span id="local-count"></span>\n            </div>\n            <p>These paths have changes outside the index. Inspect them before committing; related changes may belong in separate commits.</p>\n            <ul id="local-paths"></ul>\n          </section>\n          <header id="review-header" class="review-header">\n            <div class="verdict-line"><span class="pill" id="verdict-badge"></span><h2 id="verdict"></h2></div>\n            <p class="reason" id="reason"></p>\n          </header>\n          <div id="selected-file" class="selected-file" hidden>\n            <h2 id="selected-path"></h2>\n            <p>The warning policy considers one candidate per diff.</p>\n            <button type="button" id="back-candidate">View warning evidence</button>\n          </div>\n          <section class="review-list" id="review-list" aria-labelledby="review-list-title" hidden>\n            <div class="section-head">\n              <h2 id="review-list-title">Review list</h2>\n              <span id="worktree-status"></span>\n            </div>\n            <p id="review-list-note"></p>\n            <ol id="review-paths"></ol>\n          </section>\n          <div id="candidate" class="candidate-grid" hidden>\n            <div class="candidate-main">\n              <p id="candidate-label" class="eyebrow"></p>\n              <h2 id="candidate-path" class="path"></h2>\n              <p id="candidate-note"></p>\n              <p id="candidate-detail" hidden></p>\n              <p class="source-line">Staged path: <code id="source"></code></p>\n            </div>\n            <dl class="candidate-stats">\n              <div hidden><dt>Shared / source</dt><dd id="support"></dd></div>\n              <div hidden><dt>Co-edit frequency</dt><dd id="confidence"></dd></div>\n              <div><dt>Lift</dt><dd id="lift"></dd></div>\n            </dl>\n            <section class="history-panel" aria-labelledby="history-title">\n              <div class="section-head"><h3 id="history-title">Co-change history</h3><span id="timeline-count"></span></div>\n              <p class="history-note">Latest source changes \xb7 oldest first</p>\n              <div class="graph-layout">\n                <div class="timeline-labels"><span class="source-label">Source</span><span class="target-label">Candidate</span></div>\n                <div class="timeline-scroll"><div id="timeline" aria-label="Source and candidate co-change history"></div></div>\n              </div>\n              <p class="history-note">A red line joins files that changed together.</p>\n            </section>\n            <section class="commit-inspector" aria-labelledby="commit-heading">\n              <div class="section-head"><h3 id="commit-heading">Selected commit</h3><button id="commit-open" type="button" hidden>Open in Replay \u2192</button></div>\n              <p id="commit-note"></p>\n              <ul id="commit-files" class="path-list"></ul>\n            </section>\n            <details class="candidate-evidence">\n              <summary>Commit references</summary>\n              <p class="eyebrow">Shared</p><div id="evidence" class="hash-list"></div>\n              <p class="eyebrow counterexample-label">Source without candidate</p><div id="counterexamples" class="hash-list counterexamples"></div>\n            </details>\n          </div>\n        </article>\n      </div>\n    </section>\n    <section id="summary" class="pane summary-panel" role="tabpanel" aria-labelledby="tab-policy" hidden>\n      <div class="section-head"><h2 id="summary-title">Automatic warning policy</h2><span id="qualification" class="pill"></span></div>\n      <p id="coverage"></p>\n      <p id="selection-note"></p>\n      <div class="metrics-grid">\n        <div class="metric"><span>Hidden-file hit rate</span><strong id="hits"></strong><small id="hits-count"></small></div>\n        <div class="metric"><span>Hidden-file precision</span><strong id="precision"></strong><small id="precision-count"></small></div>\n        <div class="metric"><span>Intact alert rate</span><strong id="alarm-rate"></strong><small id="alarm-count"></small></div>\n        <div class="metric"><span>Frequency baseline hit rate</span><strong id="baseline"></strong><small id="baseline-count"></small></div>\n      </div>\n      <div class="validation-grid">\n        <div id="comparison" class="comparison">\n          <h3>Hidden-file recovery</h3>\n          <p>Both methods evaluated against the same hidden-file trials.</p>\n          <div class="bar-row"><span>OmitMeter</span><b id="model-bar-value"></b><div class="bar-track"><div id="model-bar" class="bar"></div></div></div>\n          <div class="bar-row"><span>Most common prior file</span><b id="baseline-bar-value"></b><div class="bar-track"><div id="baseline-bar" class="bar baseline-bar"></div></div></div>\n          <p id="comparison-note"></p>\n        </div>\n        <div class="gate">\n          <h3 id="gate-title">Warning policy</h3>\n          <p id="gate"></p>\n          <ul id="gate-tests" class="gate-tests"></ul>\n          <p id="candidate-rule" class="small">Each candidate must also have \u22654 shared commits, \u226565% co-edit frequency, and lift \u22651.2\xd7.</p>\n        </div>\n      </div>\n      <div id="budget-simulator" class="budget-simulator">\n        <div><h3>Alert budget simulator</h3><p id="simulation-note">Does not change the saved verdict.</p></div>\n        <div class="budget-control">\n          <label for="budget-slider">Simulated budget <output id="budget-value"></output></label>\n          <input id="budget-slider" type="range" min="0" max="100" step="1" value="10">\n          <p id="budget-result" role="status"></p>\n          <p id="budget-count"></p>\n        </div>\n      </div>\n    <details class="method">\n      <summary>Method and limitations</summary>\n      <p>Two files can change together for years and still belong in separate commits today. Check the diff.</p>\n      <p>Follow the first parent. Keep commits with 1\u201312 files. Learn from the first 20, then predict each commit using only what came before it.</p>\n      <p>Hide one path from a multi-file commit. Precision counts correct guesses out of all guesses. Hit rate counts them out of all hidden paths, including the times OmitMeter stayed quiet.</p>\n      <p>Replay the same history with nothing hidden. Each extra suggestion counts as an alert. The original author might really have forgotten a file, so an alert need not be a false alarm.</p>\n      <p>Local report. No network calls. Paths and commit IDs are visible to anyone with this file.</p>\n    </details>\n    </section>\n    <section id="replay" class="pane replay-panel" role="tabpanel" aria-labelledby="tab-replay" hidden>\n      <div class="section-head"><h2 id="replay-title">Commit replay</h2><span id="trial-count"></span></div>\n      <p class="history-note">Automatic warning candidates \xb7 oldest first \xb7 intact and hidden-file trials</p>\n      <div class="toolbar">\n        <label for="filter">Outcome\n          <select id="filter"><option value="all">All replay events</option><option value="hit">Correct recovery</option><option value="miss">Wrong suggestion</option><option value="abstain">Hidden trial: no suggestion</option><option value="alarm">Intact alert</option><option value="quiet">Intact: no suggestion</option><option value="control">Control only (single file)</option></select>\n        </label>\n        <label for="search">Find a commit or path\n          <input type="search" id="search" placeholder="e.g. abc123 or config.py" autocomplete="off">\n        </label>\n      </div>\n      <div class="table-scroll">\n        <table id="events">\n          <thead><tr><th scope="col">Commit</th><th scope="col">Withheld file</th><th scope="col">Top suggestion</th><th scope="col">Hidden result</th><th scope="col">Intact control</th><th scope="col">Inspect</th></tr></thead>\n          <tbody id="events-body"></tbody>\n        </table>\n      </div>\n      <div class="pagination"><button id="prev" type="button">\u2190 Previous</button><span id="range"></span><button id="next" type="button">Next \u2192</button></div>\n      <section id="detail" class="detail" hidden aria-labelledby="detail-title">\n        <div class="section-head"><p class="eyebrow">Replay evidence</p><button id="close" type="button" aria-label="Close replay evidence">Close \xd7</button></div>\n        <h3 id="detail-title"></h3>\n        <p id="detail-note"></p>\n        <div class="detail-grid">\n          <div><h4>Actual committed files</h4><ul id="actual-files" class="path-list"></ul></div>\n          <div><h4>Visible during hidden trial</h4><ul id="visible-files" class="path-list"></ul></div>\n          <dl class="trial-results">\n            <div><dt>Withheld truth</dt><dd id="detail-hidden"></dd></div>\n            <div><dt>Model suggestion</dt><dd id="detail-guess"></dd></div>\n            <div><dt>Frequency baseline</dt><dd id="detail-baseline"></dd></div>\n            <div><dt>Intact suggestion</dt><dd id="detail-alarm"></dd></div>\n          </dl>\n        </div>\n      </section>\n    </section>\n  </main>\n  <footer><span>Snapshot \xb7 no automatic changes</span><span id="footer-history"></span></footer>\n  <script type="application/json" id="report">null</script>\n  <script src="dashboard.js"></script>\n</body>\n</html>\n', 'style.css': ':root {\n  color-scheme: dark;\n  --canvas:#111216;\n  --side:#18191d;\n  --raised:#1e2025;\n  --input:#101115;\n  --hover:#27282d;\n  --selected:#30282d;\n  --line:#34343d;\n  --line-soft:#26262e;\n  --text:#f1f0f3;\n  --muted:#b0aeb9;\n  --quiet:#9795a3;\n  --git:#ef535f;\n  --git-hot:#ff8189;\n  --git-soft:#362127;\n  --green:#77cca5;\n  --green-soft:#233b32;\n  --blue:#a2b9cb;\n  --target:#ef535f;\n  --sans:"IBM Plex Sans","Inter","Aptos",system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;\n  --mono:"JetBrains Mono","IBM Plex Mono","Cascadia Code","Fira Code","SFMono-Regular",ui-monospace,Menlo,Consolas,"Liberation Mono",monospace;\n}\n*,*::before,*::after{box-sizing:border-box}\nhtml{min-width:0;background:var(--canvas)}\nbody{\n  min-height:100vh; min-width:0; margin:0;\n  display:flex; flex-direction:column;\n  background:var(--canvas); color:var(--text);\n  font:13px/1.5 var(--sans);\n}\n[hidden]{display:none!important}\n:focus-visible{outline:2px solid var(--git);outline-offset:2px}\n::selection{background:var(--git);color:#161318}\nbutton,input,select{font:inherit;color:inherit}\nbutton,select{cursor:pointer}\nbutton:disabled,select:disabled{opacity:.42;cursor:default}\nbutton,a,input,select{border-radius:4px}\nbutton{\n  background:var(--raised);border:1px solid var(--line);padding:6px 11px;\n  color:var(--text);font-size:12px;font-weight:550;white-space:nowrap;\n}\nbutton:hover:not(:disabled){background:var(--hover);border-color:#53535e}\na{color:var(--blue);text-decoration:none}\na:hover{text-decoration:underline}\ninput[type="search"],input[type="text"],select{\n  background:var(--input);border:1px solid var(--line);padding:7px 10px;\n  font-size:12px;min-width:0;max-width:100%;\n}\ninput::placeholder{color:var(--quiet)}\nh1,h2,h3,h4,p{margin:0}\nh1,h2,h3,h4{font-weight:620;letter-spacing:-.02em;line-height:1.35}\nh1{font-size:20px}h2{font-size:17px}h3{font-size:14px}h4{font-size:12px}\np{color:var(--muted)}\ncode,pre,kbd,samp{font-family:var(--mono)}\ncode,samp{overflow-wrap:anywhere;white-space:pre-wrap}\nsmall,.small{font-size:11px;color:var(--muted)}\n.eyebrow,.label{font-size:11px;font-weight:620;color:var(--quiet);letter-spacing:.015em}\n.path,.path-list,.hash-list{font-family:var(--mono);overflow-wrap:anywhere}\n.path-list{margin:0;padding:0;list-style:none}\ndl,dd{margin:0}\ndt{color:var(--muted);font-size:11px}\n\n.masthead{\n  height:52px;flex-shrink:0;display:flex;align-items:center;gap:22px;\n  padding:0 20px;background:#18191d;border-bottom:1px solid #35343c;\n}\n.brand{\n  display:flex;align-items:center;gap:10px;flex:none;\n  font-size:16px;font-weight:670;letter-spacing:-.035em;line-height:1;\n}\n.brand-mark{\n  background:var(--git);\n  width:29px;height:29px;display:inline-block;flex:none;\n  position:relative;border-radius:6px;\n}\n.brand-mark::before{\n  content:"";position:absolute;inset:5px;\n  background:center/contain no-repeat url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' viewBox=\'0 0 20 20\'%3E%3Cpath fill=\'none\' stroke=\'%23191b1d\' stroke-linecap=\'round\' stroke-width=\'1.8\' d=\'M4 4v12M16 4v12M4 10h6l6-6\'/%3E%3Ccircle cx=\'4\' cy=\'4\' r=\'2.1\' fill=\'%23191b1d\'/%3E%3Ccircle cx=\'4\' cy=\'16\' r=\'2.1\' fill=\'%23191b1d\'/%3E%3Ccircle cx=\'16\' cy=\'4\' r=\'2.1\' fill=\'%23191b1d\'/%3E%3Ccircle cx=\'16\' cy=\'16\' r=\'2.1\' fill=\'%23191b1d\'/%3E%3C/svg%3E");\n}\n.tabs{display:flex;align-self:stretch;align-items:stretch;gap:2px;min-width:0}\n.tabs button,.tabs a{\n  display:flex;align-items:center;justify-content:center;gap:8px;\n  font-size:12px;font-weight:600;white-space:nowrap;\n  min-width:92px;padding:0 13px;\n  border:0;border-bottom:2px solid transparent;border-radius:0;\n  background:transparent;color:var(--muted);\n}\n.tabs button::before,.tabs a::before{\n  content:"";width:16px;height:16px;flex:none;background:currentColor;opacity:.84;\n  -webkit-mask:var(--icon) center / contain no-repeat;mask:var(--icon) center / contain no-repeat;\n}\n#tab-review{--icon:url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' viewBox=\'0 0 20 20\'%3E%3Cpath fill=\'none\' stroke=\'black\' stroke-width=\'1.5\' stroke-linecap=\'round\' stroke-linejoin=\'round\' d=\'M5 2h7l4 4v12H5zM12 2v4h4M8 10h5M8 13h3\'/%3E%3C/svg%3E")}\n#tab-replay{--icon:url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' viewBox=\'0 0 20 20\'%3E%3Cpath fill=\'none\' stroke=\'black\' stroke-width=\'1.5\' stroke-linecap=\'round\' d=\'M5 5v10M5 10c6 0 8-2 8-5\'/%3E%3Cg fill=\'black\'%3E%3Ccircle cx=\'5\' cy=\'5\' r=\'2.4\'/%3E%3Ccircle cx=\'5\' cy=\'15\' r=\'2.4\'/%3E%3Ccircle cx=\'13\' cy=\'5\' r=\'2.4\'/%3E%3C/g%3E%3C/svg%3E")}\n#tab-policy{--icon:url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' viewBox=\'0 0 20 20\'%3E%3Cpath fill=\'none\' stroke=\'black\' stroke-width=\'1.5\' stroke-linecap=\'round\' stroke-linejoin=\'round\' d=\'m10 2 6 3v5c0 3-2.5 5.5-6 8-3.5-2.5-6-5-6-8V5zM7 10l2 2 4-4\'/%3E%3C/svg%3E")}\n.tabs button:hover:not(:disabled),.tabs a:hover{background:#27272f;color:var(--text);text-decoration:none}\n.tabs [aria-selected="true"],.tabs [aria-current="page"]{\n  color:var(--text);border-bottom-color:var(--git);background:#25232a;\n}\n.tabs [aria-selected="true"]::before{color:var(--git)}\n.edition{\n  margin-left:auto;display:flex;align-items:center;gap:12px;\n  color:var(--quiet);font-size:11px;text-align:right;white-space:nowrap;\n}\n#mode{color:var(--muted)}\n.offline{border-left:1px solid var(--line);padding-left:12px}\n.offline::before{\n  content:"";display:inline-block;background:var(--green);\n  width:6px;height:6px;border-radius:50%;margin:0 6px 1px 0;\n}\nfooter{\n  display:flex;justify-content:space-between;align-items:center;gap:14px;flex-wrap:wrap;\n  padding:7px 17px;background:#18191d;border-top:1px solid var(--line);\n  font-size:11px;color:var(--muted);min-height:31px;\n}\n\nmain{\n  min-width:0;flex:1;display:flex;flex-direction:column;\n}\n.pane{min-width:0;flex:1}\n.review-layout{\n  min-height:calc(100vh - 83px);\n  display:grid;grid-template-columns:276px minmax(0,1fr);\n}\n.file-sidebar{\n  min-width:0;\n  background:var(--side);border-right:1px solid var(--line);\n}\n.file-sidebar h2,.file-sidebar h3,.file-sidebar h4,.file-sidebar header{\n  padding:14px 14px 8px;line-height:1.3;\n  color:var(--muted);font-size:11px;font-weight:650;letter-spacing:.025em;\n}\n.file-sidebar header h2,.file-sidebar header h3{padding:0}\n#engine-label{padding:0 14px 6px;font:11px/1.4 var(--mono);color:var(--quiet)}\n.file-sidebar .path-list,#staged{list-style:none;margin:0;padding:0 0 8px}\n.file-sidebar .path-list li,#staged li{\n  position:relative;display:flex;gap:8px;align-items:flex-start;\n  padding:8px 12px 8px 16px;line-height:1.35;\n  border-bottom:1px solid var(--line-soft);font:11px/1.45 var(--mono);\n  color:var(--text);overflow-wrap:anywhere;\n}\n.file-sidebar .path-list li::before,#staged li::before{\n  content:"";width:13px;height:15px;flex:none;background:var(--green);\n  mask:center/contain no-repeat url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' viewBox=\'0 0 14 16\'%3E%3Cpath fill=\'none\' stroke=\'black\' stroke-width=\'1.1\' d=\'M2 1h6l4 4v10H2zM8 1v4h4M4.6 9h4.8M7 6.6v4.8\'/%3E%3C/svg%3E");\n}\n#candidate-item{\n  display:block;width:100%;text-align:left;\n  background:#2d2932;color:var(--text);\n  padding:10px 12px 11px 15px;border:0;border-radius:0;\n  border-left:3px solid var(--git);white-space:normal;\n}\n#candidate-item:hover{background:#353039;border-color:var(--git)}\n#candidate-item-path{font:600 11px/1.45 var(--mono);display:block;overflow-wrap:anywhere}\n#candidate-item-status{display:block;color:var(--git-hot);font:11px/1.5 var(--sans);margin-top:5px}\n#review[data-verdict="abstain"] #candidate-item{border-color:var(--quiet)}\n#review[data-verdict="abstain"] #candidate-item-status{color:var(--muted)}\n.review-main{\n  min-width:0;\n  padding:23px clamp(18px,3vw,38px) 25px;\n}\n.review-header{\n  display:flex;align-items:center;flex-wrap:wrap;gap:7px 12px;\n  padding:0 0 17px;border-bottom:1px solid var(--line);\n  margin:0 0 17px;\n}\n#verdict{font-size:17px;font-weight:650;letter-spacing:-.02em}\n#reason{flex-basis:100%;font-size:13px;color:var(--muted);line-height:1.5;max-width:95ch}\n.pill,#verdict-badge{\n  display:inline-flex;align-items:center;gap:5px;\n  background:#28272f;border:1px solid #4c4652;border-radius:4px;\n  padding:3px 7px;font:600 10px/1.35 var(--sans);color:var(--muted);\n  white-space:nowrap;\n}\n.pill::before,#verdict-badge::before{\n  content:"";display:block;width:6px;height:6px;border-radius:50%;background:currentColor;\n}\n#review[data-verdict="review"] #verdict-badge{\n  color:var(--git-hot);background:var(--git-soft);border-color:#7b3846;\n}\n.pill[data-status="pass"]{color:var(--green);background:var(--green-soft);border-color:#3a6050}\n.pill[data-status="fail"]{color:var(--git-hot);background:var(--git-soft);border-color:#7b3846}\n.local-panel{\n  min-width:0;margin:0 0 18px;padding:12px 14px 5px;\n  border:1px solid var(--line);border-left:3px solid var(--git);border-radius:3px;\n  background:#16171c;\n}\n.local-panel .section-head{gap:4px 12px;margin-bottom:4px}\n#local-title,#missing-title{font:600 16px/1.35 var(--mono);letter-spacing:-.03em}\n#local-count{color:var(--quiet);font:11px/1.4 var(--mono)}\n.local-panel p{font-size:12px;overflow-wrap:anywhere}\n#local-paths,#missing-paths{list-style:none;padding:0;margin:10px 0 0}\n#local-paths li,#missing-paths li{border-top:1px solid var(--line);padding:9px 0}\n#local-paths li>code,#missing-paths li>code{font-weight:600;overflow-wrap:anywhere}\n#local-paths small,#missing-paths small{display:inline-block;margin-left:10px;color:var(--green)}\n#local-paths p,#missing-paths p{margin-top:2px}\n#local-paths p code,#missing-paths p code{color:var(--blue)}\n.review-list{margin-bottom:18px;padding-bottom:13px;border-bottom:1px solid var(--line)}\n.review-list .section-head{gap:4px 12px;margin-bottom:4px}\n#review-list-title{font:600 16px/1.35 var(--mono);letter-spacing:-.03em}\n#worktree-status{font:11px/1.4 var(--mono);color:var(--quiet)}\n.review-list p{font-size:12px;overflow-wrap:anywhere}\n#review-paths{margin:8px 0 0;padding-left:28px;list-style-type:decimal-leading-zero}\n#review-paths:empty{display:none}\n#review-paths li{padding:7px 0 7px 5px}\n#review-paths li+li{border-top:1px solid var(--line-soft)}\n#review-paths li::marker{font:11px var(--mono);color:var(--quiet)}\n#review-paths li>code{font-weight:600}\n#review-paths small{display:inline-block;margin-left:10px;color:var(--green)}\n#review-paths p{margin-top:2px}\n#review-paths p code{color:var(--blue)}\n#candidate{min-width:0}\n#candidate-label{font-size:11px;color:var(--muted);margin:0 0 6px}\n#candidate-path{font:600 clamp(16px,2vw,21px)/1.35 var(--mono);overflow-wrap:anywhere;color:var(--text)}\n.source-line,#candidate .candidate-main p:not(.eyebrow){color:var(--muted);font-size:12px;line-height:1.5;margin:7px 0}\n#source{color:var(--blue);overflow-wrap:anywhere;font-family:var(--mono)}\n#candidate-note,.caution{color:var(--quiet);font-size:11px;line-height:1.5}\n.candidate-stats{\n  display:grid;grid-template-columns:repeat(3,minmax(0,1fr));max-width:700px;\n  border-block:1px solid var(--line);padding:12px 0;margin:18px 0;\n}\n.candidate-stats>div{min-width:0;padding:0 17px}\n.candidate-stats>div:first-child{padding-left:0}\n.candidate-stats>div+div{border-left:1px solid var(--line)}\n.candidate-stats dt{color:var(--muted);font-size:11px;line-height:1.35}\n.candidate-stats dd{font:650 20px/1.2 var(--sans);letter-spacing:-.035em;font-variant-numeric:tabular-nums;margin:5px 0 0}\n#confidence{color:var(--git-hot)}\n\n.history-panel{\n  margin:22px 0 16px;\n  min-width:0;\n}\n.history-panel h3{font-size:13px;margin:0 0 9px}\n.history-panel p{font-size:12px;margin:7px 0;max-width:90ch}\n.timeline-scroll{\n  overflow-x:auto;max-width:100%;min-width:0;\n  background:var(--input);border:1px solid var(--line);border-radius:5px;\n  scrollbar-color:#565e67 var(--input);scrollbar-width:thin;\n}\n#timeline{\n  display:flex;align-items:stretch;min-width:max-content;gap:0;\n  padding:10px 12px;\n}\n.timeline-labels{\n  display:flex;flex-direction:column;justify-content:space-around;\n  flex:0 0 126px;width:126px;\n  height:68px;min-width:0;\n  position:sticky;left:0;z-index:2;\n  background:var(--input);border-right:1px solid var(--line-soft);\n  padding:0 12px 0 4px;font:600 10px/1.3 var(--mono);\n}\n.timeline-labels>*{\n  display:flex;align-items:center;gap:6px;\n  overflow:hidden;text-overflow:ellipsis;white-space:nowrap;\n}\n.timeline-labels>*::before{\n  content:"";width:7px;height:7px;border-radius:50%;background:currentColor;flex:none;\n}\n.timeline-labels>*:first-child{color:var(--blue)}\n.timeline-labels>*:nth-child(2){color:var(--target)}\n.timeline-node{\n  flex:0 0 48px;display:flex;flex-direction:column;align-items:center;justify-content:flex-start;\n  padding:0;border:1px solid transparent;border-radius:3px;background:transparent;\n  min-width:48px;color:var(--quiet);font:10px/1.2 var(--mono);\n}\n.timeline-node svg{display:block;width:48px;height:68px;overflow:visible}\n.timeline-node[data-together="true"]{color:var(--text)}\n.timeline-node[aria-pressed="true"],.timeline-node.selected{\n  color:var(--git-hot);background:#372127;border-color:#8c4050;\n}\n.timeline-node:hover:not(:disabled){background:var(--hover);border-color:var(--line)}\n.timeline-node[aria-pressed="true"]:hover{background:#372127;border-color:#8c4050}\n.timeline-node span,.timeline-node code{font:10px/1.2 var(--mono);padding:4px 0 3px}\n.timeline-node .source{color:var(--blue)}\n.timeline-node .target{color:var(--target)}\n.timeline-node .empty{color:var(--quiet)}\n.commit-inspector{\n  background:#16171c;border:1px solid var(--line);border-radius:4px;\n  overflow:hidden;min-width:0;margin:0 0 18px;\n}\n#commit-heading{font:600 13px/1.35 var(--mono);color:var(--text);padding:12px 14px 0;overflow-wrap:anywhere}\n#commit-note{font-size:12px;color:var(--muted);padding:7px 14px 11px}\n#commit-files{list-style:none;padding:0;margin:0;border-top:1px solid var(--line)}\n#commit-files li{\n  display:flex;align-items:flex-start;gap:8px;padding:7px 14px;\n  font:11px/1.5 var(--mono);overflow-wrap:anywhere;\n  border-bottom:1px solid var(--line-soft);\n}\n#commit-files li:last-child{border-bottom:0}\n#commit-files li::before{\n  content:"";width:8px;height:8px;background:var(--quiet);border-radius:2px;margin-top:4px;flex:none;\n}\n#commit-files li.source::before,#commit-files li[data-role="source"]::before{background:var(--blue)}\n#commit-files li.target::before,#commit-files li[data-role="target"]::before{background:var(--target)}\n.candidate-evidence{\n  display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:7px 17px;\n  margin:15px 0;padding-top:13px;border-top:1px solid var(--line);\n}\n.candidate-evidence>div{min-width:0}\n.hash-list,#evidence,#counterexamples{\n  display:flex;flex-wrap:wrap;gap:5px;font:11px/1.4 var(--mono);color:var(--quiet);\n}\n.hash-list code,#evidence code,#counterexamples code{\n  padding:3px 6px;border:1px solid var(--line);background:#202128;border-radius:3px;\n  font:10px/1.35 var(--mono);color:var(--muted);\n}\n#evidence code{color:var(--git-hot);border-color:#63343e;background:#2b1d24}\n\n#replay,#summary{\n  padding:23px clamp(16px,3vw,36px);\n  max-width:1420px;width:100%;align-self:center;\n}\n.section-head{\n  display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;\n  margin:0 0 8px;\n}\n#replay h2,#summary h2{font-size:19px}\n#replay>p,#coverage{margin:7px 0 16px;max-width:90ch;font-size:12px}\n#selection-note{margin:-10px 0 16px;max-width:90ch;font-size:12px;overflow-wrap:anywhere}\n#trial-count{color:var(--muted);font:11px var(--mono)}\n.toolbar{\n  display:flex;align-items:center;justify-content:space-between;gap:12px;\n  flex-wrap:wrap;margin:15px 0 12px;\n}\n.toolbar label{display:flex;align-items:center;gap:8px;min-width:0;font:500 11px var(--sans);color:var(--muted)}\n#search{width:260px;max-width:100%}\n.table-scroll{\n  overflow:auto;max-width:100%;border:1px solid var(--line);border-radius:5px;\n  scrollbar-color:#565e67 var(--input);scrollbar-width:thin;\n}\ntable{width:100%;min-width:760px;background:#14151a;border-collapse:collapse;font-size:12px;text-align:left}\nthead{background:#1d1e24;color:var(--muted)}\nth,td{padding:9px 11px;border-bottom:1px solid var(--line-soft);vertical-align:middle}\nth{font-size:11px;font-weight:600;white-space:nowrap}\ntbody tr:hover{background:#23242b}\ntr:last-child td{border-bottom:0}\ntd.commit{color:var(--blue);font:11px var(--mono)}\ntd.path{font:11px/1.45 var(--mono);min-width:145px;max-width:310px;overflow-wrap:anywhere}\ntd.outcome{font-size:11px;color:var(--muted);white-space:nowrap}\ntd.outcome::before{\n  content:"";width:6px;height:6px;border-radius:50%;background:currentColor;display:inline-block;margin:0 6px 1px 0;\n}\ntd.outcome[data-status="hit"],td.outcome[data-status="quiet"]{color:var(--green)}\ntd.outcome[data-status="alarm"],td.outcome[data-status="miss"]{color:var(--git-hot)}\ntd.outcome[data-status="abstain"]::before,td.outcome[data-status="control"]::before{background:transparent;border:1px solid currentColor}\n.inspect{font-size:11px;padding:5px 8px}\n.pagination{display:flex;align-items:center;justify-content:flex-end;gap:10px;margin:12px 0 17px}\n#range{font:11px var(--mono);color:var(--muted)}\n#detail{\n  padding:15px 17px;background:#191a20;border:1px solid var(--line);border-radius:5px;min-width:0;\n}\n#detail-title{font:650 14px/1.4 var(--mono)}\n#detail-note{margin:6px 0 13px;font-size:12px}\n.detail-grid{\n  display:grid;grid-template-columns:repeat(2,minmax(0,1fr)) minmax(0,1.1fr);\n  gap:20px;padding-top:12px;border-top:1px solid var(--line);\n}\n.detail-grid>div,.trial-results{min-width:0}\n.detail-grid h4{margin:0 0 6px;color:var(--muted)}\n.detail-grid .path-list li{font:11px/1.4 var(--mono);padding:6px 0;border-bottom:1px solid var(--line-soft)}\n.trial-results{padding-left:14px;border-left:1px solid var(--line)}\n.trial-results dd{font:11px/1.5 var(--mono);margin:4px 0 9px;overflow-wrap:anywhere}\n\n.metrics-grid{\n  display:grid;grid-template-columns:repeat(4,minmax(0,1fr));margin:19px 0 24px;\n  border-block:1px solid var(--line);\n}\n.metrics-grid>.metric{padding:14px 17px;min-width:0}\n.metrics-grid>.metric:first-child{padding-left:0}\n.metrics-grid>.metric+.metric{border-left:1px solid var(--line)}\n.metric>span{display:block;color:var(--muted);font-size:11px;line-height:1.4}\n.metric>strong{\n  display:block;font:650 clamp(25px,3vw,34px)/1.15 var(--sans);\n  letter-spacing:-.045em;font-variant-numeric:tabular-nums;margin:6px 0;\n}\n.metric>small{font-size:11px;line-height:1.4}\n#hits,#precision{color:var(--green)}\n#alarm-rate{color:var(--git-hot)}\n.validation-grid{\n  display:grid;grid-template-columns:1fr 1fr;gap:24px;\n  align-items:start;\n}\n.validation-grid h3{font-size:14px;margin:0 0 9px}\n.comparison,.gate{min-width:0}\n.comparison>p,.gate>p{font-size:12px;margin:0 0 9px}\n.bar-row{\n  display:grid;grid-template-columns:minmax(0,1fr) max-content;gap:5px;align-items:baseline;\n  font-size:11px;color:var(--muted);margin:14px 0;\n}\n.bar-row b{font:650 12px var(--mono);color:var(--text)}\n.bar-track{\n  grid-column:1/-1;background:#2d2e36;overflow:hidden;height:10px;border-radius:2px;\n}\n.bar{height:100%;min-width:0;background:var(--git);}\n#baseline-bar{background:#8294a0}\n#comparison-note{font-size:11px;color:var(--quiet)}\n#gate{\n  color:var(--green);background:var(--green-soft);border-left:3px solid var(--green);\n  padding:8px 11px;font-size:12px;\n}\n#summary:has(#qualification[data-status="fail"]) #gate{\n  color:var(--git-hot);background:var(--git-soft);border-color:var(--git);\n}\n.gate-tests{margin:9px 0 13px;list-style:none;padding:0}\n.gate-tests li{\n  padding:7px 0;border-bottom:1px solid var(--line-soft);font-size:12px;color:var(--muted);\n}\n.gate-tests li[data-status="pass"]{color:var(--green)}\n.gate-tests li[data-status="fail"]{color:var(--git-hot)}\n.budget-simulator{\n  margin:24px 0;display:grid;grid-template-columns:minmax(0,.82fr) minmax(0,1fr);\n  gap:18px;padding:14px;border:1px solid var(--line);border-radius:4px;background:var(--input)\n}\n.budget-simulator p,.budget-control label{font-size:12px;color:var(--muted);margin:6px 0 0}\n.budget-control{min-width:0;display:grid;gap:6px}\n.budget-control label{display:flex;justify-content:space-between;gap:10px}\n#budget-value{font:600 12px var(--mono);color:var(--text)}\n#budget-slider{width:100%;margin:0;accent-color:var(--git);height:22px;cursor:pointer}\n#budget-result[data-status="pass"]{color:var(--green)}\n#budget-result[data-status="fail"]{color:var(--git-hot)}\n#budget-count{font:11px/1.4 var(--mono);color:var(--quiet)}\ndetails{border-top:1px solid var(--line);padding:12px 0;color:var(--muted)}\nsummary{cursor:pointer;font-size:12px;font-weight:600;color:var(--text)}\ndetails p{font-size:12px;color:var(--muted);max-width:95ch;margin:9px 0}\nmain>.method{padding:13px clamp(15px,3vw,36px)}\n\n@media(max-width:900px){\n  .masthead{gap:15px;padding-inline:14px}\n  .tabs button,.tabs a{min-width:75px;padding-inline:9px}\n  .offline{display:none}\n  .review-layout{grid-template-columns:216px minmax(0,1fr)}\n  .review-main{padding:18px}\n  .candidate-stats>div{padding-inline:10px}\n}\n@media(max-width:650px){\n  .masthead{height:auto;min-height:85px;display:grid;grid-template-columns:minmax(0,1fr) auto;gap:8px;padding:11px 12px 0}\n  .edition{grid-column:2;grid-row:1}\n  .tabs{grid-column:1/-1;grid-row:2;height:37px;align-self:end}\n  .tabs button,.tabs a{flex:1;min-width:0;padding-inline:6px}\n  .review-layout{display:block;min-height:0}\n  .file-sidebar{border-right:0;border-bottom:1px solid var(--line);padding-bottom:7px}\n  .file-sidebar h2,.file-sidebar h3,.file-sidebar header{padding:11px 12px 5px}\n  #candidate-item{padding:8px 12px}\n  .review-main,#replay,#summary{padding:16px 13px 22px}\n  .candidate-stats dd{font-size:18px}\n  .candidate-stats dt{font-size:10px}\n  .candidate-evidence{display:flex;flex-direction:column;gap:6px}\n  .toolbar label{flex-wrap:wrap;width:100%}\n  #search,#filter{width:100%;max-width:100%}\n  .detail-grid,.validation-grid,.budget-simulator{grid-template-columns:1fr}\n  .trial-results{padding:12px 0 0;border-left:0;border-top:1px solid var(--line)}\n  .metrics-grid{grid-template-columns:repeat(2,minmax(0,1fr))}\n  .metrics-grid>.metric{padding:12px}\n  .metrics-grid>.metric:nth-child(3){border-left:0}\n  .metrics-grid>.metric:nth-child(-n+2){border-bottom:1px solid var(--line)}\n  .metrics-grid>.metric:first-child{padding-left:12px}\n  .metric>strong{font-size:26px}\n  .timeline-labels{width:102px;flex-basis:102px}\n}\n@media(prefers-reduced-motion:reduce){*,*::before,*::after{scroll-behavior:auto!important;transition:none!important}}\n\n.file-sidebar #staged li{display:block;padding:0;border-bottom:0}\n.file-sidebar #staged li::before{display:none}\n.file-sidebar #staged li:not(:has(button)){padding:8px 14px;color:var(--quiet);font-family:var(--sans)}\n.file-row{\n  position:relative;\n  width:100%;\n  display:flex;\n  align-items:flex-start;\n  gap:8px;\n  padding:10px 12px 10px 13px;\n  border:0;border-left:3px solid transparent;border-radius:0;\n  background:transparent;\n  color:var(--text);font:11px/1.45 var(--mono);\n  white-space:normal;text-align:left;overflow-wrap:anywhere;word-break:break-word;\n}\n.file-row::before{\n  content:"";width:13px;height:15px;flex:none;background:var(--green);\n  mask:center/contain no-repeat url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' viewBox=\'0 0 14 16\'%3E%3Cpath fill=\'none\' stroke=\'black\' stroke-width=\'1.1\' d=\'M2 1h6l4 4v10H2zM8 1v4h4M4.6 9h4.8M7 6.6v4.8\'/%3E%3C/svg%3E");\n}\n.file-row:hover:not(:disabled){background:var(--hover);border-color:transparent}\n#staged .file-row{display:grid;grid-template-columns:13px minmax(0,1fr);gap:3px 8px}\n#staged .file-row small{grid-column:2;color:var(--green);font-family:var(--sans)}\n.file-row[aria-pressed="true"],#candidate-item[aria-pressed="true"]{\n  background:var(--selected);border-left-color:var(--git);\n}\n#candidate-item{display:grid;grid-template-columns:15px minmax(0,1fr);gap:4px 8px;background:transparent;border-left-color:transparent}\n#candidate-item::before{grid-column:1;grid-row:1/3;background:var(--git-hot)}\n#candidate-item-path,#candidate-item-status{grid-column:2}\n#candidate-item-status{margin:0}\n#candidate-item:not([aria-pressed="true"]):hover{background:var(--hover);border-color:transparent}\n.empty-note{color:var(--quiet);padding:8px 14px;font-size:12px}\n.verdict-line{display:flex;align-items:center;gap:11px;flex-wrap:wrap}\n.selected-file{min-width:0}\n.selected-file h2{font:600 16px/1.5 var(--mono);overflow-wrap:anywhere}\n.selected-file p{margin:10px 0;max-width:70ch}\n.selected-file button{margin:4px 0 16px}\n.graph-layout{\n  display:grid;grid-template-columns:102px minmax(0,1fr);min-width:0;\n  align-items:start;background:var(--input);border:1px solid var(--line);border-radius:5px;\n}\n.graph-layout .timeline-scroll{border:0;border-radius:0;background:transparent}\n.graph-layout .timeline-labels{\n  position:static;left:auto;width:auto;height:79px;\n  display:grid;grid-template-rows:32px 32px;align-items:center;\n  padding:12px 8px 0 12px;\n  background:transparent;\n  font:500 11px/1.2 var(--sans);\n}\n#timeline{padding:10px 5px 8px 0}\n.timeline-node{border:0;box-shadow:none}\n.timeline-node svg{overflow:hidden}\n.timeline-node[aria-pressed="true"]{\n  background:#361f27;\n  box-shadow:inset 0 0 0 1px #b04b5c;\n}\n.timeline-node[aria-pressed="true"] .node:not(.absent){\n  stroke:#ffb8bf;stroke-width:1.75;\n}\n.timeline-node:focus-visible{outline-offset:-1px}\n.timeline-node .connection{stroke:var(--target)}\n.timeline-node .node.source{fill:var(--blue)}\n.timeline-node .node.candidate:not(.absent){fill:var(--target)}\n#timeline-count{color:var(--quiet);font:11px var(--mono)}\n.commit-inspector .section-head{padding:10px 13px 0;margin:0}\n#commit-heading{padding:0}\n#commit-open{font-size:11px;padding:5px 8px}\n.candidate-evidence{display:block;margin:10px 0 14px;padding:12px 0;}\n.candidate-evidence .eyebrow{margin:10px 0 5px}\n.candidate-evidence .counterexample-label{margin-top:13px}\n.candidate-evidence[open]{border-bottom:1px solid var(--line)}\n@media(max-width:650px){\n  .graph-layout{grid-template-columns:83px minmax(0,1fr)}\n  .graph-layout .timeline-labels{padding-left:7px;padding-right:2px;font-size:10px}\n}\n\n#candidate-path{font-size:clamp(17px,2.1vw,22px);font-weight:600;letter-spacing:-.03em}\n#candidate-note{color:var(--text);font-size:13px;font-weight:560;margin:8px 0 0}\n.source-line{margin:8px 0 0}\n.candidate-stats{\n  display:flex;\n  justify-content:flex-start;\n  max-width:none;\n  border:0;\n  padding:0;\n  margin:7px 0 0;\n}\n.candidate-stats>div:not([hidden]){\n  display:flex;align-items:baseline;gap:7px;border:0;padding:0;\n}\n.candidate-stats dt{font-size:11px}\n.candidate-stats dd{font:600 12px/1.35 var(--mono);letter-spacing:0;margin:0;color:var(--muted)}\n.history-panel{padding-top:15px;margin-top:18px;border-top:1px solid var(--line)}\n\n.brand{display:inline-flex;align-items:center;width:178px;max-width:100%;flex:none}\n.brand .om-wordmark{display:block;width:178px;max-width:100%;height:auto;overflow:visible}\n.masthead{\n  background:\n    repeating-linear-gradient(0deg,#ffffff03 0 1px,transparent 1px 4px),\n    #17171b;\n  border-bottom-color:#463038;\n}\n.tabs button,.tabs a{\n  font-family:var(--mono);letter-spacing:.015em;font-size:12px;\n}\n.tabs [aria-selected="true"]{\n  color:var(--text);border-color:var(--git);\n  background:linear-gradient(0deg,#ef535f12 0%,transparent 100%);\n}\n.edition,footer{font-family:var(--mono);font-size:10px;letter-spacing:.015em}\n.file-sidebar h2,.file-sidebar h3,.file-sidebar h4,\n#history-title,.section-head .eyebrow,.detail-grid h4{\n  font-family:var(--mono);font-weight:550;letter-spacing:.035em;\n}\n.file-row{font-size:12px}\n#candidate-item-path{font-size:12px}\n#candidate-path{font-size:clamp(17px,2.1vw,22px);font-weight:600;letter-spacing:-.025em}\n#verdict,#selected-path,#summary-title,#replay-title{\n  font-family:var(--mono);font-weight:600;letter-spacing:-.035em;\n}\n#candidate-note{color:#e6dfe4}\n.graph-layout{\n  background:\n    repeating-linear-gradient(0deg,#ffffff03 0 1px,transparent 1px 4px),\n    var(--input);\n  border-color:#44333b;\n}\n.timeline-node .track.source{stroke:#64768a}\n.timeline-node .track.candidate{stroke:#62343f}\n.timeline-node .node.candidate.absent{fill:#201a21;stroke:#71414b}\n.timeline-node .node.candidate:not(.absent){stroke:#1c1219}\n.timeline-node[aria-pressed="true"] .node:not(.absent){stroke:#ffb8bf}\n.timeline-node .commit-short{font-family:var(--mono);font-size:10px}\n.metric>strong{font-family:var(--mono);font-weight:650;font-size:clamp(23px,3vw,32px)}\n.candidate-stats dd,#range,#budget-value{font-family:var(--mono)}\n@media(max-width:900px){\n  .brand,.brand .om-wordmark{width:156px}\n}\n@media(max-width:650px){\n  .brand,.brand .om-wordmark{width:139px}\n  .tabs button,.tabs a{font-size:11px}\n  .edition{font-size:10px}\n}\n@media(max-width:340px){\n  .brand,.brand .om-wordmark{width:123px}\n  .edition{font-size:9px}\n}\n', 'dashboard.js': "'use strict';\n(() => {\n  const $ = id => document.getElementById(id);\n  const put = (id, value) => { $(id).textContent = String(value); };\n  const report = JSON.parse($('report').textContent);\n  if (!report) {\n    put('verdict','No audit loaded.');\n    put('reason','Generate an offline HTML report with the OmitMeter CLI.');\n    $('summary').hidden = $('replay').hidden = true;\n    return;\n  }\n  const {metrics:m, trials, candidate:c} = report;\n  const ranked=report.engine==='ranked';\n  const engine=ranked?'Ranked':'Classic';\n  const automatic=report.selection==='auto';\n  const panes = {review:'review', replay:'replay', policy:'summary'};\n  function openTab(name) {\n    for(const [tab,id] of Object.entries(panes)) {\n      $(id).hidden=tab!==name;\n      $('tab-'+tab).setAttribute('aria-selected',String(tab===name));\n      $('tab-'+tab).tabIndex=tab===name?0:-1;\n    }\n  }\n  for(const name of Object.keys(panes)) {\n    const button=$('tab-'+name);\n    button.onclick=()=>openTab(name);\n    button.onkeydown=e=>{\n      if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;\n      const names=Object.keys(panes), i=names.indexOf(name);\n      const next=e.key==='Home'?0:e.key==='End'?2:(i+3+(e.key==='ArrowRight'?1:-1))%3;\n      e.preventDefault();\n      openTab(names[next]);\n      $('tab-'+names[next]).focus();\n    };\n  }\n  openTab('review');\n  const rate = (n,d) => d ? n/d : null;\n  const pc = x => x==null?'\u2014':(100*x).toFixed(1)+'%';\n  const pct = (n,d) => pc(rate(n,d));\n  const pair = (n,d) => n+' / '+d;\n  const label = val => val ?? '\u2014';\n  const verdictLabels = {\n    review:['Review','Review'],\n    abstain:['No warning issued','Abstain'],\n    empty:['No staged files to review','Not staged']\n  };\n  put('mode',report.demo?'Demo repository':'Private repository');\n  put('footer-history',report.history+' commits inspected \xb7 No telemetry');\n  $('review').dataset.verdict = report.verdict;\n  const verdict = verdictLabels[report.verdict] || verdictLabels.abstain;\n  put('verdict',verdict[0]);\n  put('verdict-badge',verdict[1]);\n  put('reason',report.reason);\n  put('engine-label',engine+(automatic?' \xb7 auto selection':''));\n  const candidateVisible = c!=null;\n  $('candidate').hidden = !candidateVisible;\n  $('review-header').hidden = candidateVisible && report.verdict==='review';\n  $('candidate-item').hidden=!candidateVisible;\n  $('no-candidate').hidden=candidateVisible;\n  $('back-candidate').hidden=!candidateVisible;\n  $('verdict-badge').dataset.status=report.verdict;\n  $('candidate-detail').hidden=!ranked||!c?.detail;\n  if(!$('candidate-detail').hidden) put('candidate-detail',c.detail);\n  if (candidateVisible) {\n    put('candidate-label',report.verdict==='review'?'Automatic warning':'Suppressed warning candidate');\n    put('candidate-item-path',c.path);\n    put('candidate-item-status',report.verdict==='review'?'Review':'Suppressed');\n    $('candidate-item').title=c.path;\n    put('candidate-path',c.path);\n    put('source',c.source);\n    put('support',pair(c.support,c.seen));\n    put('confidence',pc(c.confidence));\n    put('lift',c.lift.toFixed(2)+'\xd7');\n    put('candidate-note','Changed together '+c.support+' of '+c.seen+' times.');\n    for(const [id,commits] of [['evidence',c.evidence],['counterexamples',c.counterexamples||[]]]) {\n      if(!commits.length) put(id,'None in report');\n      for(const commit of commits) {\n        const badge=document.createElement('code');\n        badge.textContent=commit;\n        $(id).append(badge);\n      }\n    }\n  }\n  function list(id,strings,empty='No files') {\n    const target=$(id);\n    target.replaceChildren();\n    for(const name of strings.length?strings:[empty]) {\n      const li=document.createElement('li');\n      li.textContent=name;\n      target.append(li);\n    }\n  }\n  put('staged-label','Staged files \xb7 '+report.staged.length);\n  const stagedButtons=[];\n  function selectCandidate() {\n    $('selected-file').hidden=true;\n    $('candidate').hidden=!candidateVisible;\n    $('review-header').hidden=candidateVisible&&report.verdict==='review';\n    $('candidate-item').setAttribute('aria-pressed',String(candidateVisible));\n    stagedButtons.forEach(b=>b.setAttribute('aria-pressed','false'));\n  }\n  $('candidate-item').onclick=selectCandidate;\n  $('back-candidate').onclick=selectCandidate;\n  const partial=new Set(report.worktree?report.partial:[]);\n  for(const path of report.staged) {\n    const li=document.createElement('li'), button=document.createElement('button');\n    button.type='button';\n    button.className='file-row';\n    const name=document.createElement('code');\n    name.textContent=path;\n    button.append(name);\n    if(partial.has(path)) {\n      const state=document.createElement('small');\n      state.textContent='Partially staged';\n      button.append(state);\n    }\n    button.title=path;\n    button.setAttribute('aria-pressed','false');\n    button.onclick=()=>{\n      if(c&&path===c.source) {\n        selectCandidate();\n        $('candidate-item').setAttribute('aria-pressed','false');\n      }else {\n        $('candidate').hidden=true;\n        $('review-header').hidden=false;\n        $('candidate-item').setAttribute('aria-pressed','false');\n        $('selected-file').hidden=false;\n        put('selected-path',path);\n      }\n      stagedButtons.forEach(b=>b.setAttribute('aria-pressed',String(b===button)));\n    };\n    stagedButtons.push(button);\n    li.append(button);\n    $('staged').append(li);\n  }\n  if(!report.staged.length) list('staged',[],'No staged changes.');\n  selectCandidate();\n\n  const broken=report.missing?.warnings||[];\n  $('missing-panel').hidden=!broken.length;\n  for(const entry of broken) {\n    const row=document.createElement('li'), path=document.createElement('code');\n    path.textContent=entry.path;\n    const state=document.createElement('small');\n    state.textContent=entry.state;\n    const why=document.createElement('p'), importer=document.createElement('code');\n    importer.textContent=entry.importer+':'+entry.line;\n    why.append('Needed by ',importer,' \xb7 '+entry.detail);\n    row.append(path,state,why);\n    $('missing-paths').append(row);\n  }\n\n  const local=new Map();\n  for(const path of partial) {\n    local.set(path,{path,partial:true});\n  }\n  if(report.worktree) {\n    const matches=report.local_matches??(report.review_list||[]);\n    for(const entry of matches) {\n      if(entry.unstaged&&!local.has(entry.path)) local.set(entry.path,entry);\n    }\n  }\n  $('local-panel').hidden=!local.size;\n  if(local.size) {\n    put('local-count',local.size+' '+(local.size===1?'path':'paths'));\n    for(const entry of local.values()) {\n      const row=document.createElement('li'), path=document.createElement('code');\n      path.textContent=entry.path;\n      const state=document.createElement('small');\n      state.textContent=entry.partial?'Partially staged':entry.untracked?'New \xb7 untracked':'Unstaged edits';\n      row.append(path,state);\n      const why=document.createElement('p');\n      if(entry.partial) why.textContent='Additional edits to this staged path are not included.';\n      else {\n        const source=document.createElement('code');\n        source.textContent=entry.source;\n        why.append('From ',source,' \xb7 '+entry.detail);\n      }\n      row.append(why);\n      $('local-paths').append(row);\n    }\n  }\n  if((local.size||broken.length)&&report.verdict==='abstain') {\n    put('verdict','No historical warning issued');\n  }\n\n  const manual=(report.review_list||[]).filter(entry=>\n    !local.has(entry.path)&&(report.verdict!=='review' || entry.path!==c?.path || entry.unstaged)\n  );\n  $('review-list').hidden=!Array.isArray(report.review_list)||!report.staged.length||\n    (!manual.length&&(report.verdict==='review'||local.size>0));\n  if(!$('review-list').hidden) {\n    put('worktree-status',report.worktree?'Unstaged changes checked':'Unstaged changes not checked');\n    put('review-list-note',manual.length?\n      'Ranked for manual review. These are not warnings or proof of a missing file.':\n      'No related paths to check.');\n    for(const entry of manual) {\n      const row=document.createElement('li');\n      const path=document.createElement('code');\n      path.textContent=entry.path;\n      row.append(path);\n      if(report.worktree && entry.unstaged) {\n        const status=document.createElement('small');\n        status.textContent=entry.untracked?'New file':'Unstaged edits';\n        row.append(status);\n      }\n      const why=document.createElement('p'), source=document.createElement('code');\n      source.textContent=entry.source;\n      why.append('From ',source,' \xb7 '+entry.detail);\n      row.append(why);\n      $('review-paths').append(row);\n    }\n  }\n\n  const graph=$('timeline'), nodes=[];\n  const timeline=(c?.timeline||[]).slice(-15);\n  function svgEl(tag,attrs) {\n    const e=document.createElementNS('http://www.w3.org/2000/svg',tag);\n    for(const [k,v] of Object.entries(attrs))e.setAttribute(k,String(v));\n    return e;\n  }\n  function selectCommit(entry,button) {\n    nodes.forEach(b=>b.setAttribute('aria-pressed',String(b===button)));\n    put('commit-heading','Commit '+entry.id);\n    put('commit-note',entry.together?'Both paths changed.':'Source changed; candidate did not.');\n    const trial=trials.find(t=>t.id===entry.id);\n    const files=trial?.files || (entry.together?[c.source,c.path]:[c.source]);\n    list('commit-files',files);\n    if(!trial) {\n      const note=document.createElement('li');\n      note.className='empty-note';\n      note.textContent='Other changed paths not recorded in this snapshot.';\n      $('commit-files').append(note);\n    }\n    $('commit-open').hidden=!trial;\n    $('commit-open').onclick=()=>{\n      if(!trial)return;\n      openTab('replay');\n      $('filter').value='all';\n      $('search').value=entry.id;\n      filterTable();\n      inspect(trial);\n    };\n  }\n  put('timeline-count',timeline.length+' commits');\n  if(c && !timeline.length) {\n    put('timeline','No timeline in this snapshot.');\n    put('commit-note','No selected commit. See commit references below.');\n  }\n  for(const entry of timeline) {\n    const button=document.createElement('button');\n    button.type='button';\n    button.className='timeline-node';\n    button.dataset.together=String(entry.together);\n    button.setAttribute('aria-pressed','false');\n    button.setAttribute('aria-label',entry.id+(entry.together?': shared change':': source-only change'));\n    button.title=entry.id+(entry.together?' \xb7 shared change':' \xb7 source only');\n    const svg=svgEl('svg',{viewBox:'0 0 48 68','aria-hidden':'true'});\n    const line=(cls,y,stroke)=>svgEl('path',{class:cls,d:'M0 '+y+' H48',stroke,'stroke-width':1.5,fill:'none'});\n    svg.append(line('track source',18,'#788fa6'),line('track candidate',50,'#65323b'));\n    if(entry.together)svg.append(svgEl('path',{class:'connection',d:'M24 18 V50',stroke:'#ff4356','stroke-width':2,fill:'none'}));\n    svg.append(svgEl('circle',{class:'node source',cx:24,cy:18,r:4.5,fill:'#bcc1ce',stroke:'#181b21','stroke-width':1.5}));\n    svg.append(svgEl('circle',{class:entry.together?'node candidate':'node candidate absent',cx:24,cy:50,r:entry.together?4.5:2.5,fill:entry.together?'#ff4356':'#242831',stroke:entry.together?'#181b21':'#65323b','stroke-width':1.5}));\n    const hash=document.createElement('span');\n    hash.className='commit-short';\n    hash.textContent=entry.id.slice(0,5);\n    button.append(svg,hash);\n    button.onclick=()=>selectCommit(entry,button);\n    button.onkeydown=e=>{\n      if(!['ArrowLeft','ArrowRight'].includes(e.key))return;\n      const i=nodes.indexOf(button)+(e.key==='ArrowLeft'?-1:1);\n      if(nodes[i]){e.preventDefault();nodes[i].focus();nodes[i].onclick()}\n    };\n    graph.append(button);\n    nodes.push(button);\n  }\n  if(nodes.length) nodes.at(-1).onclick();\n  put('qualification',report.qualified?'History qualified':'History did not qualify');\n  put('gate-title',engine+' warning policy');\n  put('selection-note',report.ranked_failures?.length\n    ? 'Auto selected Classic because Ranked did not qualify: '+report.ranked_failures.join('; ')+'. Classic passed all historical checks.'\n    : automatic ? 'Auto selected '+engine+'.'+(report.qualified?' The historical checks passed.':' The historical checks did not pass.')\n    : engine+' warning engine.');\n  if(ranked) {\n    put('candidate-rule','Automatic candidates need at least one prior co-edit and a combined rank of 0.50 or higher. A single co-edit also needs a name match.');\n  }\n  $('qualification').dataset.status=report.qualified?'pass':'fail';\n  put('coverage','These metrics exclude the manual review list. '+report.eligible+' of '+report.history+' commits were eligible. '+m.controls+\n    ' intact controls after warm-up; '+m.trials+' hidden-file trials.');\n  const hiddenRate=rate(m.hits,m.trials), precision=rate(m.hits,m.attempts);\n  const alarmRate=rate(m.alarms,m.controls), baselineRate=rate(m.baseline_hits,m.trials);\n  put('hits',pc(hiddenRate));\n  put('hits-count',m.hits+' correct of '+m.trials+' hidden trials');\n  put('precision',pc(precision));\n  put('precision-count',m.hits+' correct of '+m.attempts+' suggestions');\n  put('alarm-rate',pc(alarmRate));\n  put('alarm-count',m.alarms+' alerts in '+m.controls+' controls');\n  put('baseline',pc(baselineRate));\n  put('baseline-count',m.baseline_hits+' correct of '+m.trials+' hidden trials');\n  put('model-bar-value',pc(hiddenRate));\n  put('baseline-bar-value',pc(baselineRate));\n  $('model-bar').style.width=(hiddenRate??0)*100+'%';\n  $('baseline-bar').style.width=(baselineRate??0)*100+'%';\n  const diff=m.hits-m.baseline_hits;\n  put('comparison-note',m.trials===0?'No hidden-file trials available.' :\n    diff===0?'The model and baseline recovered the same number of files.' :\n    'The model recorded '+Math.abs(diff)+' '+(diff<0?'fewer':'more')+\n    (Math.abs(diff)===1?' recovery':' recoveries')+' than the baseline.');\n  put('gate',report.qualified?'All historical warning checks passed.':'One or more historical warning checks did not pass. OmitMeter abstains.');\n  const checks=[\n    ['At least 20 hidden-file trials',m.trials>=20,m.trials],\n    ['At least 10 model suggestions',m.attempts>=10,m.attempts],\n    ['More recoveries than the baseline',m.hits>m.baseline_hits,m.hits+' vs '+m.baseline_hits],\n    ['Precision \u2265 60%',precision===null?null:precision>=.6,pc(precision)],\n    ['Intact alert rate \u2264 '+pc(report.budget),alarmRate===null?null:alarmRate<=report.budget,pc(alarmRate)]\n  ];\n  for (const [description,pass,observed] of checks) {\n    const item=document.createElement('li');\n    item.dataset.status=pass===null?'na':pass?'pass':'fail';\n    item.textContent=(pass===null?'\u2014 ':pass?'\u2713 ':'\xd7 ')+description+' \xb7 '+observed;\n    $('gate-tests').append(item);\n  }\n\n  const savedBudget=pc(report.budget);\n  put('simulation-note','Simulates the saved '+engine+' engine only. Does not select a different engine or change the saved verdict.');\n  const slider=$('budget-slider');\n  slider.value=Math.round(report.budget*100);\n  function simulate() {\n    const budget=Number(slider.value)/100;\n    put('budget-value',pc(budget));\n    put('budget-count',m.alarms+' alerts in '+m.controls+' intact controls ('+pc(alarmRate)+\n      '). Saved budget: '+savedBudget+' \xb7 Saved verdict: '+report.verdict.toUpperCase()+'.');\n    const fail=[];\n    if(m.trials<20)fail.push('only '+m.trials+' hidden trials (20 required)');\n    if(m.attempts<10)fail.push('only '+m.attempts+' suggestions (10 required)');\n    if(m.hits<=m.baseline_hits)fail.push('did not outperform the baseline ('+m.hits+' vs '+m.baseline_hits+')');\n    if(precision!==null&&precision<.6)fail.push('hidden precision '+pc(precision)+' is below 60%');\n    if(alarmRate!==null&&alarmRate>budget)fail.push('intact alert rate '+pc(alarmRate)+' exceeds '+pc(budget));\n    if(!report.staged.length){\n      $('budget-result').dataset.status='na';\n      put('budget-result','Simulated result: no staged files.');\n    }else if(report.staged.length>12){\n      $('budget-result').dataset.status='fail';\n      put('budget-result','Simulated abstain: staged change exceeds 12 paths.');\n    }else if(fail.length){\n      $('budget-result').dataset.status='fail';\n      put('budget-result','Simulated abstain: '+fail.join('; ')+'.');\n    }else if(!c){\n      $('budget-result').dataset.status='fail';\n      put('budget-result','Simulated abstain: no candidate meets the warning thresholds.');\n    }else{\n      $('budget-result').dataset.status='pass';\n      put('budget-result','Simulated review: all warning checks pass at this budget.');\n    }\n  }\n  slider.oninput=simulate;\n  simulate();\n\n  const hiddenStatus=t=>t.hidden==null?'control':t.guess==null?'abstain':t.guess===t.hidden?'hit':'miss';\n  const outcomes={control:'Control only',abstain:'Abstained',hit:'Recovered',miss:'Wrong guess'};\n  put('trial-count',trials.length+' replay events');\n  let page=0, filtered=[];\n  const perPage=15;\n  function td(row,value,cls='') {\n    const cell=document.createElement('td');\n    cell.textContent=label(value);\n    if(cls)cell.className=cls;\n    row.append(cell);\n    return cell;\n  }\n  function hideDetail(){\n    $('detail').hidden=true;\n  }\n  function inspect(t) {\n    $('detail').hidden=false;\n    put('detail-title','Commit '+t.id);\n    const isHidden=t.hidden!=null;\n    const result=hiddenStatus(t);\n    put('detail-note',outcomes[result]+'. '+(t.alarm==null ?\n      'Intact replay issued no suggestion.' :\n      'Intact replay issued an extra suggestion, counted as an intact alert.'));\n    list('actual-files',t.files);\n    list('visible-files',isHidden?t.files.filter(f=>f!==t.hidden):[],\n      'No hidden-file trial: a single-file commit.');\n    put('detail-hidden',label(t.hidden));\n    put('detail-guess',label(t.guess));\n    put('detail-baseline',label(t.baseline));\n    put('detail-alarm',label(t.alarm));\n    $('detail').scrollIntoView?.({block:'nearest'});\n  }\n  function renderTable() {\n    const body=$('events-body');\n    body.replaceChildren();\n    const start=page*perPage;\n    const slice=filtered.slice(start,start+perPage);\n    for(const t of slice) {\n      const tr=document.createElement('tr');\n      td(tr,t.id,'commit');\n      td(tr,t.hidden,'path');\n      td(tr,t.guess,'path');\n      const status=hiddenStatus(t);\n      const hidden=td(tr,outcomes[status],'outcome');\n      hidden.dataset.status=status;\n      const alarm=td(tr,t.alarm==null?'Quiet':'Alert','outcome');\n      alarm.dataset.status=t.alarm==null?'quiet':'alarm';\n      const cell=td(tr,'');\n      const button=document.createElement('button');\n      button.type='button';\n      button.className='inspect';\n      button.textContent='Inspect \u2192';\n      button.setAttribute('aria-label','Inspect replay '+t.id);\n      button.onclick=()=>inspect(t);\n      cell.append(button);\n      body.append(tr);\n    }\n    if(!slice.length) {\n      const tr=document.createElement('tr'), cell=td(tr,'No replay events match the current filters.','no-matches');\n      cell.colSpan=6;\n      body.append(tr);\n    }\n    put('range',slice.length?(start+1)+'\u2013'+(start+slice.length)+' of '+filtered.length:'0 events');\n    $('prev').disabled=page===0;\n    $('next').disabled=start+slice.length>=filtered.length;\n  }\n  function filterTable() {\n    const choice=$('filter').value, q=$('search').value.toLowerCase().trim();\n    filtered=trials.filter(t=>{\n      if(choice==='alarm' && t.alarm==null) return false;\n      if(choice==='quiet' && t.alarm!=null) return false;\n      if(!['all','alarm','quiet'].includes(choice) && hiddenStatus(t)!==choice) return false;\n      return !q||[t.id,t.hidden,t.guess,t.baseline,t.alarm,...t.files].some(s=>s!=null&&s.toLowerCase().includes(q));\n    });\n    page=0;\n    hideDetail();\n    renderTable();\n  }\n  $('filter').onchange=filterTable;\n  $('search').oninput=filterTable;\n  $('prev').onclick=()=>{if(page>0){--page;hideDetail();renderTable()}};\n  $('next').onclick=()=>{if((page+1)*perPage<filtered.length){++page;hideDetail();renderTable()}};\n  $('close').onclick=hideDetail;\n  filterTable();\n})();\n"}
MAX_PATHS = 12
WARMUP = 20


class History:
    """Online association counts. The current commit is learned only after scoring."""
    def __init__(self):
        self.total = 0
        self.freq = Counter()
        self.leaders = []
        self.pairs = defaultdict(Counter)
        self.usual = defaultdict(set)
        self.receipts = defaultdict(list)

    def learn(self, commit, paths):
        self.total += 1
        self.freq.update(paths)
        self.leaders = sorted(set(self.leaders).union(paths),
                              key=lambda path: (-self.freq[path], path))[:MAX_PATHS]
        for path in paths:
            self.receipts[path].append((commit, paths))
        for source, target in permutations(paths, 2):
            self.pairs[source][target] += 1
            if self.pairs[source][target] >= 4:
                self.usual[source].add(target)
        for source in paths:
            self.usual[source] = {
                path for path in self.usual[source]
                if self.pairs[source][path] / self.freq[source] >= .65
            }

    def recommend(self, visible, receipts=False, tracked=None):
        if not visible or len(visible) > MAX_PATHS:
            return None
        best = candidate = None
        for source in sorted(visible):
            for target in self.usual.get(source, ()):
                if target in visible or (tracked is not None and target not in tracked):
                    continue
                support = self.pairs[source][target]
                seen = self.freq[source]
                confidence = support / seen
                lift = (support * self.total) / (seen * self.freq[target])
                if lift < 1.2:
                    continue
                key = (-confidence, -support, -lift, target, source)
                if best is None or key < best:
                    best = key
                    candidate = dict(path=target, source=source, support=support,
                                     seen=seen, confidence=confidence, lift=lift)
        if candidate and receipts:
            rows = self.receipts[candidate['source']][::-1]
            candidate["timeline"] = [
                {"id": sha, "together": candidate["path"] in files}
                for sha, files in reversed(rows[:15])
            ]
            candidate["evidence"] = [sha for sha, files in rows if candidate["path"] in files][:5]
            candidate["counterexamples"] = [sha for sha, files in rows if candidate["path"] not in files][:3]
        return candidate

    def predict(self, visible):
        proposal = self.recommend(visible)
        return proposal["path"] if proposal else None

    def popular(self, visible):
        return next((path for path in self.leaders if path not in visible), None)


def _strong_local(row):
    return row["unstaged"] and (row.get("name_match") or row["score"] >= .50)


def _review_order(row):
    return not row["unstaged"], -row["score"], row["path"], row["source"]


class Companions:
    """Combine two sources of evidence. A name match alone never blocks a commit."""

    def __init__(self):
        self.pairs = pairs.Index()
        self.names = conventions.build_index([])

    def learn(self, event):
        self.pairs.learn(event)
        self.names.update(event["files"])

    def rank(self, staged, tracked=None, dirty=None, *, automatic=False):
        if not 1 <= len(staged) <= MAX_PATHS:
            return []
        inventory = self.pairs.freq if tracked is None else tracked
        names = self.names if tracked is None else tracked
        by_path = {}
        for match in conventions.rank([], staged, names, limit=None):
            by_path.setdefault(match["path"], match)
        ranked = []
        if automatic:
            possible = set(by_path)
            for source in staged:
                possible.update(self.pairs.repeated.get(source, ()))
            inventory = {path for path in possible if path in inventory}
        for pair in self.pairs.rank(staged, inventory, limit=None):
            target = pair["path"]
            match = by_path.pop(target, None)
            score = pair["score"]
            if match:
                score += .6 * match["score"] * (1 - score)
                if pair["source"] == match["source"]:
                    pair["detail"] += "; " + match["detail"]
                else:
                    pair["detail"] += "; name matches another staged path"
            support = self.pairs.edges[pair["source"]][target][0]
            if automatic and (score < .50 or (support < 2 and not match)):
                continue
            local_change = dirty is not None and target in dirty
            if dirty is not None and not match and support < 2:
                if not local_change or self.pairs.edges[pair["source"]][target][1] < 1:
                    continue
            if local_change:
                pair["name_match"] = bool(match)
            pair["score"] = round(score, 6)
            if automatic or score >= .30 or local_change:
                ranked.append(pair)
        if not automatic:
            for match in by_path.values():
                if dirty and match["path"] in dirty:
                    match["name_match"] = True
                ranked.append(match)
        for row in ranked:
            row["unstaged"] = dirty is not None and row["path"] in dirty
        ranked.sort(key=_review_order)
        return ranked[:1] if automatic else ranked

    def predict(self, visible):
        rows = self.rank(visible, automatic=True)
        return rows[0]["path"] if rows else None

    def candidate(self, model, staged, tracked):
        rows = self.rank(staged, tracked, automatic=True)
        if not rows:
            return None
        row = rows[0]
        source, target = row["source"], row["path"]
        history = model.receipts[source][::-1]
        support = model.pairs[source][target]
        confidence = support / model.freq[source]
        row.pop("unstaged")
        return dict(**row, support=support, seen=model.freq[source], confidence=confidence,
                    lift=confidence * model.total / model.freq[target],
                    timeline=[dict(id=sha, together=target in files)
                              for sha, files in reversed(history[:15])],
                    evidence=[sha for sha, files in history if target in files][:5],
                    counterexamples=[sha for sha, files in history if target not in files][:3])


def policy(metrics, budget):
    m = metrics
    failures = []
    if m["trials"] < 20:
        failures.append("fewer than 20 hidden-file trials")
    if m["attempts"] < 10:
        failures.append("fewer than 10 predictions")
    if m["hits"] <= m["baseline_hits"]:
        failures.append("did not beat the popularity baseline")
    if m["attempts"] and m["hits"] / m["attempts"] < .60:
        failures.append("under 60% correct among predictions")
    if m["controls"] and m["alarms"] / m["controls"] > budget:
        failures.append("intact alert rate above budget")
    return failures


def analyze(events, staged, budget=0.1, demo=False, tracked=None, *, ranked=False, dirty=None):
    """Replay past changes before learning them. For CLI defaults use review().

    The library keeps classic scoring by default for callers comparing old reports.
    """
    if not 0 <= budget <= 1:
        raise ValueError("budget must be a fraction from 0 to 1")
    events = list(events)
    staged = sorted(set(staged))
    trials = []
    model = History()
    related = Companions()
    predictor = related if ranked else model
    for entry in events:
        files = sorted(set(entry["files"]))
        if not 1 <= len(files) <= MAX_PATHS:
            continue
        sha = entry["id"]
        if model.total >= WARMUP:
            row = dict(id=sha, files=files, hidden=None, guess=None,
                       baseline=None, alarm=predictor.predict(files))
            if len(files) > 1:
                sample = int.from_bytes(hashlib.sha256(sha.encode()).digest()[:8], "big")
                hidden = files[sample % len(files)]
                visible = set(files) - {hidden}
                guess = predictor.predict(visible)
                baseline = model.popular(visible)
                row.update(hidden=hidden, guess=guess, baseline=baseline)
            trials.append(row)
        model.learn(sha, files)
        related.learn({"id": sha, "files": files})
    masked = [t for t in trials if t["hidden"] is not None]
    metrics = dict(trials=len(masked), controls=len(trials),
                   attempts=sum(t["guess"] is not None for t in masked),
                   hits=sum(t["guess"] == t["hidden"] for t in masked),
                   baseline_hits=sum(t["baseline"] == t["hidden"] for t in masked),
                   alarms=sum(t["alarm"] is not None for t in trials))
    failures = policy(metrics, budget)
    candidate = (related.candidate(model, staged, tracked) if ranked
                 else model.recommend(staged, receipts=True, tracked=tracked))
    review_list = related.rank(staged, tracked, dirty)
    verdict = "abstain"
    if not staged:
        verdict, reason = "empty", "Nothing staged. Stage a change and rerun."
    elif len(staged) > MAX_PATHS:
        reason = "The staged change has more than 12 paths."
    elif failures:
        reason = "Historical gate: " + "; ".join(failures) + "."
    elif not candidate:
        reason = ("No tracked companion met the automatic ranking threshold." if ranked else
                  "No unstaged path met the support, frequency and lift thresholds.")
    else:
        verdict = "review"
        reason = candidate.get("detail", "This file usually changes with your staged path.")
    return dict(engine="ranked" if ranked else "classic", review_list=review_list[:3],
                local_matches=[row for row in review_list if _strong_local(row)],
                worktree=dirty is not None, partial=sorted(set(staged).intersection(dirty or ())),
                demo=demo, history=len(events), eligible=model.total, staged=staged,
                verdict=verdict, reason=reason, candidate=candidate, budget=budget,
                qualified=not failures, metrics=metrics, trials=trials, failed_checks=failures)


def review(events, staged, budget=.10, demo=False, tracked=None, *, dirty=None, engine="auto"):
    """Choose one policy from past data alone, never by observing the staged hit."""
    if engine not in {"auto", "classic", "ranked"}:
        raise ValueError("Unknown warning policy")
    events, staged = list(events), list(staged)
    report = analyze(events, staged, budget, demo, tracked, ranked=engine != "classic", dirty=dirty)
    report["selection"] = engine
    if engine == "auto" and not report["qualified"]:
        legacy = analyze(events, staged, budget, demo, tracked, dirty=dirty)
        if legacy["qualified"]:
            legacy["selection"] = engine
            legacy["ranked_failures"] = report["failed_checks"]
            return legacy
    return report


def evaluate_cases(report, labels):
    """Optional out-of-band labels. They never influence selection or training."""
    if not isinstance(labels, list) or not labels:
        raise ValueError("Provide a non-empty array of {id, missing} cases.")
    rows = {r["id"]: r for r in report["trials"]}
    seen, audit = set(), []
    for case in labels:
        if not isinstance(case, dict):
            raise ValueError("Invalid case")
        key, missing = case.get("id"), case.get("missing")
        if not isinstance(key, str) or key not in rows or key in seen:
            raise ValueError("Each case needs a distinct exact ID from the trial table.")
        if not isinstance(missing, list) or not all(isinstance(s, str) and s for s in missing):
            raise ValueError("missing must be an array of paths; [] labels a complete commit")
        row = rows[key]
        if set(missing).intersection(row["files"]):
            raise ValueError("A labeled missing path already appears in the commit.")
        seen.add(key)
        prediction = row["alarm"]
        audit.append(dict(id=key, missing=missing, recommendation=prediction,
                          hit=prediction in missing))
    return dict(positive=sum(bool(a["missing"]) for a in audit),
                hits=sum(a["hit"] for a in audit),
                negative=sum(not a["missing"] for a in audit),
                false_alerts=sum(not a["missing"] and a["recommendation"] is not None for a in audit),
                rows=audit)


def sample_history():
    components = ["ledger", "orders", "cart", "receipts", "offers", "pricing", "invoices", "tax"]
    events = []
    for i in range(120):
        name = components[i % len(components)]
        files = [f"src/{name}.py", f"tests/test_{name}.py"]
        if i in (27, 38, 48, 65, 77, 104):
            files.pop()
        if i % 9 == 0:
            files.append("docs/usage.md")
        if i in (53, 89):
            files = ["src/cart.py", "docs/checkout.md"]
        if i % 19 == 3:
            files = ["docs/usage.md"]
        events.append({"id":hashlib.sha256(f"demo-{i}".encode()).hexdigest()[:10], "files":files})
    return events, ["src/ledger.py"]


def asset(name):
    if ASSETS is not None:
        return ASSETS[name]
    return (Path(__file__).parent / name).read_text(encoding="utf-8")


def dashboard(report):
    page = asset("dashboard.html")
    page = page.replace('<link rel="stylesheet" href="style.css">', '<style>\n'+asset('style.css')+'\n</style>')
    page = page.replace('<script src="dashboard.js"></script>', '<script>\n'+asset('dashboard.js')+'\n</script>')
    marker = 'id="report">null</script>'
    if marker not in page:
        raise ValueError("Report template is missing its data slot.")
    data = {k:v for k,v in report.items() if k != "cases"}
    payload = json.dumps(data, ensure_ascii=True, separators=(",", ":")).replace("<", "\\u003c")
    return page.replace(marker, 'id="report">'+payload+'</script>')


def display_commit(found):
    """Print what the commit would break. Return True if anything was said."""
    if "error" in found:
        print("COMMIT CHECK\n  Not run:", ascii(found["error"]) + "\n")
        return True
    if not any(found.values()):
        return False
    print("COMMIT CHECK")
    for label, rows in (("", found["warnings"]), ("note ", found["notes"])):
        for row in rows:
            where = ascii(row["importer"]) + f" line {row['line']}"
            if row["path"] != row["importer"]:
                where = ascii(row["path"]) + " needed by " + where
            print(f"  {label}[{row['state']}] {where}: {row['detail']}")
    if not found["warnings"]:
        print(f"  Nothing missing found in {found['checked']} checked file(s).")
    for row in found["skipped"]:
        print("  Not checked:", ascii(row["path"]), f"({row['reason']})")
    if found["dynamic_imports"]:
        print(f"  Not checked: {found['dynamic_imports']} import(s) with a computed name.")
    if found["unresolved_aliases"]:
        print(f"  Not checked: {found['unresolved_aliases']} path alias(es) with no matching config.")
    print()
    return True


def display(r, show_list=False):
    m = r["metrics"]
    heading = "OMITMETER" + (" / SYNTHETIC DEMO" if r["demo"] else "")
    found = r.get("missing")
    confirmed = {row["path"] for row in found.get("warnings", [])} if found else set()
    if found and display_commit(found) and not r["worktree"]:
        heading += " / HISTORY"
    if r["worktree"]:
        print("INDEX CHECK")
        if not r["staged"]:
            print("No files staged.")
        elif len(r["staged"]) > MAX_PATHS:
            print("More than 12 staged paths: related files not checked.")
        elif not r["local_matches"]:
            print("No related unstaged changes identified. Not a completeness guarantee.")
        for path in r["partial"]:
            print("  [partially staged]", ascii(path))
        for row in r["local_matches"]:
            if row["path"] in confirmed:
                continue
            mark = "[new file]" if row.get("untracked") else "[unstaged change]"
            print(" ", mark, ascii(row["path"]), "via", ascii(row["source"]) + ":", row["detail"])
        print()
        heading += " / HISTORY"
    if "content" in r:
        heading += " / INDEX CONTENT"
    print(heading, "·", r["verdict"].upper())
    if r["engine"] in {"content", "patterns"}:
        c = r["candidate"]
        print("Check", ascii(c["path"]), "against", ascii(c["source"]))
    elif r["verdict"] == "review":
        c = r["candidate"]
        print("Check", ascii(c["path"]), "alongside", ascii(c["source"]))
        print(f"Co-edits: {c['support']}/{c['seen']} ({c['confidence']:.1%}), lift {c['lift']:.2f}x")
        print("Together:", " ".join(c["evidence"]))
        print("Apart:   ", " ".join(c["counterexamples"]) or "none observed")
    print(r["reason"])
    if "content" in r:
        content = r["content"]
        print(f"Examined {content['eligible_staged']}/{content['staged_total']} staged paths "
              f"and {content['inspected_files']} other index files.")
        for row in content["staged_conflicts"]:
            print("  [already staged]", ascii(row["path"]) + ":", row["detail"])
        print("Historical replay only (not the code checks):")
    if "pattern" in r:
        p = r["pattern"]["metrics"]
        print(f"Raw pattern replay: {p['hits']}/{p['attempts']} correct vs "
              f"{p['baseline_hits']} popularity hits on those attempts, "
              f"{p['alarms']}/{p['controls']} intact alerts.")
        print("Original history replay:")
    if r.get("ranked_failures"):
        print("Using classic history; ranked checks failed: " + "; ".join(r["ranked_failures"]))
    displayed = {row["path"] for row in r["local_matches"]}
    manual = [row for row in r["review_list"] if show_list and row["path"] not in displayed
              and (r["verdict"] != "review" or row["path"] != r["candidate"]["path"])]
    if manual:
        print("Manual review only (does not affect --check):")
        for row in manual:
            mark = "[unstaged change]" if row["unstaged"] else ""
            print(" ", mark, ascii(row["path"]), "via", ascii(row["source"]) + ":", row["detail"])
    print(f"Hidden recovery: {m['hits']}/{m['trials']} vs popularity {m['baseline_hits']}/{m['trials']} · {m['attempts']} guesses")
    print(f"Intact alerts: {m['alarms']}/{m['controls']} · budget {r['budget']:.1%}")
    if "cases" in r:
        a = r["cases"]
        print(f"Labeled raw alerts: {a['hits']}/{a['positive']} omissions found · {a['false_alerts']}/{a['negative']} complete patches flagged")


def check_content(repo, events, report, tracked):
    """Review the index, never uncommitted working-tree content or later commits."""
    staged = report["staged"]
    if not 1 <= len(staged) <= MAX_PATHS:
        raise ValueError("--content requires between 1 and 12 staged paths.")
    changes, files = contextio.read(repo, staged)
    prior = [row for row in events if 1 <= len(set(row["files"])) <= MAX_PATHS]
    edits = {p: (old, new if p in tracked else None) for p, (old, new) in changes.items()}
    ranked = {}
    suggestions = terms.rank(changes, files, prior) + evidence.rank(edits, files, prior)
    for row in sorted(suggestions, key=_review_order_content):
        if row["path"] in files and row["source"] in changes:
            ranked.setdefault(row["path"], row)
    choices = list(ranked.values())
    report["content"] = dict(eligible_staged=len(changes), staged_total=len(staged),
                             inspected_files=len(files), truncated=False,
                             staged_conflicts=terms.staged_diagnostics(changes),
                             matches=choices[:5], history_verdict=report["verdict"],
                             history_engine=report["engine"])
    if not choices:
        return
    top = choices[0]
    found = report.get("missing", {})
    notes = [row for row in found.get("notes", []) if row["state"] in ("optional", "ambiguous")]
    if any(row["importer"] == top["path"] != row["path"] and row["state"] != "broken"
           for row in found.get("warnings", []) + notes):
        return
    strong = top["score"] >= .90
    supported = top["score"] >= .63 and (
        len(choices) == 1 or top["score"] - choices[1]["score"] >= .10
    ) and any(r["path"] == top["path"] and r["score"] >= .40 for r in report["review_list"])
    if not strong and not supported and top["score"] >= .40:
        rows = neighbors.rank(prior, staged, tracked, limit=1)
        supported = bool(rows and rows[0]["high_confidence"]
                         and rows[0]["source"] == top["source"]
                         and rows[0]["path"] == top["path"]
                         and rows[0]["support"] >= 2
                         and rows[0]["lift"] >= 1.5)
    if not strong and not (supported and report["verdict"] != "review"):
        return
    report.update(engine="content", candidate=top, verdict="review", reason=top["detail"])


def _review_order_content(row):
    return -row["score"], row["path"], row["source"]


def _focused(row):
    """Keep structural matches, specific groups, and at least one pair's worth of history."""
    if row["name_strength"]:
        return True
    if row["context_lift"] > 1 and row["context_support"] * row["context_focus"] >= .5:
        return True
    votes = row["support"] * row["focus"]
    return row["lift"] > 1 and votes >= 1 - 1e-12


def shortlist(events, report, tracked, *, explore=False):
    """Offer up to three additional paths on request, never change the verdict."""
    staged = report["staged"]
    if not 1 <= len(staged) <= MAX_PATHS:
        return []
    excluded = set(staged)
    if report["verdict"] == "review":
        excluded.add(report["candidate"]["path"])
    content = {r["path"]: r for r in report.get("content", {}).get("matches", [])}
    choices = {}
    for row in neighbors.rank(events, staged, tracked, limit=None):
        target = row["path"]
        if target in excluded:
            continue
        row["unstaged"] = False
        match = content.pop(target, None)
        if not explore and not _focused(row):
            if match:
                choices[target] = dict(match, unstaged=False)
            continue
        if match and row["source"] != match["source"]:
            choices[target] = dict(max((row, match), key=lambda r: r["score"]), unstaged=False)
            continue
        if match:
            secondary = match["score"]
            row["score"] = round(max(row["score"], secondary)
                                 + .25 * min(row["score"], secondary)
                                 * (1 - max(row["score"], secondary)), 6)
            row["detail"] += "; " + match["detail"]
        choices[target] = row
    for target, row in content.items():
        if target not in excluded:
            choices[target] = dict(row, unstaged=False)
    return sorted(choices.values(), key=_review_order_content)[:3]


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("repo", nargs="?", type=Path, default=Path.cwd())
    checkpoint = cli.add_mutually_exclusive_group()
    checkpoint.add_argument("--snapshot", type=Path, help="record intended tracked paths in a new private file")
    checkpoint.add_argument("--verify", type=Path, help="compare staging with a snapshot; exit 1 if it differs")
    cli.add_argument("--content", action="store_true",
                     help="experimental: inspect local HEAD and staged text for stale references")
    cli.add_argument("--demo", action="store_true", help="use built-in synthetic history")
    cli.add_argument("--list", dest="review_list", action="store_true", help="print up to three related files for manual review")
    cli.add_argument("--predict", action="store_true",
                     help="experimental: implies --list, reranks by recent co-edits and can trigger --check")
    cli.add_argument("--explore", action="store_true",
                     help="like --list, but include weak historical neighbors")
    cli.add_argument("--include-new", action="store_true",
                     help="with --worktree, check new companion names and Python imports added from HEAD to index")
    cli.add_argument("--package-exports", action="store_true",
                     help="with --include-new, check indexed __init__.py files for same-name exports")
    cli.add_argument("--worktree", action="store_true", help="prioritize related unstaged changes and show partial staging")
    engine = cli.add_mutually_exclusive_group()
    engine.add_argument("--classic", dest="engine", action="store_const", const="classic",
                        help="use only the original four-co-edit warning policy")
    engine.add_argument("--ranked", dest="engine", action="store_const", const="ranked",
                        help="disable the classic fallback")
    cli.set_defaults(engine="auto")
    cli.add_argument("--limit", type=int, default=500, help="first-parent window (1–5000)")
    cli.add_argument("--budget", type=float, default=.10, help="maximum intact alert rate (0–1)")
    cli.add_argument("--html", type=Path, help="save a standalone interactive report to a new file")
    cli.add_argument("--cases", type=Path, help="score raw alerts against a separate label file")
    cli.add_argument("--json", action="store_true", help="emit JSON only")
    cli.add_argument("--check", action="store_true", help="exit 1 for review or a commit check warning, otherwise 0; errors use 2")
    args = cli.parse_args(argv)
    if args.predict:
        if (args.demo or args.verify or args.snapshot or args.cases or args.html or args.explore
                or args.engine != "auto" or args.worktree or args.budget != .10):
            cli.error("--predict requires a real repo and default policy; use with --content, --list, --json, --limit or --check")
        args.review_list = True
    if args.explore:
        if args.worktree:
            cli.error("--explore cannot be combined with --worktree")
        args.review_list = True
    if args.content and (args.demo or args.verify or args.snapshot or args.cases or args.html
                         or args.engine != "auto" or args.budget != .10 or args.worktree):
        cli.error("--content requires a real repo; use alone or with --json, --limit, --list, --explore or --check")
    if args.include_new and not args.worktree:
        cli.error("--include-new requires --worktree")
    if args.package_exports and not args.include_new:
        cli.error("--package-exports requires --worktree --include-new")
    if args.demo and args.worktree:
        cli.error("--worktree needs a real repository, not --demo")
    if not 1 <= args.limit <= 5000:
        cli.error("--limit must be 1–5000")
    try:
        if args.snapshot or args.verify:
            if (args.demo or args.cases or args.html or args.review_list or args.worktree
                    or args.check or args.engine != "auto" or args.limit != 500 or args.budget != .10):
                cli.error("snapshot and verify accept only a repository and optional --json")
            result = (intent.capture(args.repo, args.snapshot) if args.snapshot
                      else intent.verify(args.repo, args.verify))
            if args.json:
                print(json.dumps(result, ensure_ascii=True, indent=2))
            elif args.snapshot:
                print("Recorded", len(result["expected"]), "intended tracked paths:")
                for path in result["expected"]:
                    print(" ", ascii(path))
            else:
                print("Staged paths match the snapshot." if result["ok"] else "Staging differs from snapshot:")
                for kind in ("missing", "extra", "partial"):
                    for path in result[kind]:
                        print(f"  [{kind}]", ascii(path))
            return int(args.verify is not None and not result["ok"])
        events, staged = sample_history() if args.demo else read_repo(args.repo, args.limit)
        tracked = None if args.demo or not staged else tracked_paths(args.repo)
        dirty = unstaged_paths(args.repo) if args.worktree and staged else (set() if args.worktree else None)
        report = review(events, staged, args.budget, args.demo, tracked,
                        engine=args.engine, dirty=dirty)
        if args.include_new and 1 <= len(report["staged"]) <= MAX_PATHS:
            new = untracked_paths(args.repo).difference(staged)
            inventory = tracked | new
            matches = conventions.rank([], staged, inventory, limit=None)
            rows = {r["path"]: r for r in report["review_list"] + report["local_matches"]}
            additions = {}
            for match in matches:
                if match["path"] in new:
                    additions.setdefault(match["path"], dict(match, unstaged=True, untracked=True, name_match=True))
            if any(p.endswith(".py") for p in staged) and any(p.endswith(".py") for p in new):
                with contextio.python_sources(args.repo, staged) as (changes, initializers):
                    read = initializers if args.package_exports else None
                    additions.update(terms.new_imports(changes, inventory, new, read))
            for path in contextio.regular_paths(args.repo, additions):
                rows[path] = additions[path]
            ordered = sorted(rows.values(), key=_review_order)
            report["review_list"] = ordered[:3]
            report["local_matches"] = [row for row in ordered if _strong_local(row)]
        if not args.demo:
            try:
                report["missing"] = commitcheck.check(args.repo)
            except (ValueError, OSError, subprocess.SubprocessError) as err:
                report["missing"] = {"error": str(err)}
        if args.content:
            check_content(args.repo, events, report, tracked)
        if args.review_list and not args.worktree:
            report["review_list"] = shortlist(events, report, tracked, explore=args.explore)
        if args.predict:
            groups = [(e["id"], files) for e in events
                      if 1 <= len(files := frozenset(e["files"])) <= MAX_PATHS]
            patterns.apply(report, groups, policy)
        if args.cases:
            labels = json.loads(args.cases.read_text(encoding="utf-8"))
            report["cases"] = evaluate_cases(report, labels)
        if args.html:
            if args.html.suffix.lower() != ".html":
                cli.error("Use an .html filename")
            doc = dashboard(report)
            with open(args.html, "x", encoding="utf-8",
                      opener=lambda path, flags:os.open(path, flags, 0o600)) as stream:
                stream.write(doc)
        if args.json:
            print(json.dumps(report, ensure_ascii=True, indent=2))
        else:
            display(report, args.review_list)
            if args.html:
                print("Saved", ascii(str(args.html)), "· private paths and commit IDs may be present")
        found = report.get("missing", {})
        if args.check and "error" in found:
            return 2
        return int(args.check and (report["verdict"] == "review" or bool(found.get("warnings"))))
    except FileExistsError:
        cli.error("File already exists. Choose a new snapshot." if args.snapshot else
                  "Output exists. Choose a new --html filename.")
    except (ValueError, OSError, subprocess.SubprocessError) as err:
        cli.error(str(err))


if __name__ == "__main__":
    sys.exit(main())
