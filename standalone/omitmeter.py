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
import codecs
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
                    # A ubiquitous basename is poor evidence. Store one beyond
                    # the cutoff to mark the whole bucket as ambiguous.
                    if len(bucket) <= 64:
                        bucket[path] = item


    def build_index(tracked):
        """Reuse the index in replay; add paths only after scoring each event."""
        index = _ConventionIndex()
        index.update(tracked)
        return index


    def _relation(a, b):
        # Weights express strength of the naming rule, not probabilities.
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
                # Some packages flatten many submodules into a single test directory.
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
            # Include already staged files when deciding if a name is unique.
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
    # Recognize common typed declarations, including C/C++ header prototypes.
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
        # Short/general names still matter for an explicit broken import or call.
        # The weaker lexical signal continues to require a distinctive term.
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
            # Nested functions, closures and method names alone do not prove an
            # API change. Only module-scope declarations are considered here.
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
            # sys.modules[__name__] = other makes every name of `other` available.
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
            # A package replaces a deleted module of the same name.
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
                        # An alias or conditional binding can preserve the old API.
                        # Comments and literals, on the other hand, cannot.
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
                # A behavior edit can point to related tests, but cannot prove they
                # require changes. Keep this signal deliberately weak.
                if _distinct(word) and isinstance(l, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    try:
                        if type(l) is type(r) and ast.dump(l) != ast.dump(r):
                            markers.append(_Marker(path, word, "behavior"))
                    except RecursionError:
                        continue

            # Distinct removed string keys (including flags), not arbitrary prose
            # from a removed docstring. Require a new distinct value in the edit
            # and a compact identifier shape before treating this as a rename hint.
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
            # Both "import pkg.foo" and "import pkg.bar" bind the same pkg root.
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
            # Class scopes are not enclosing lexical scopes for methods or nested
            # comprehensions/classes. Defaults/annotations are visited outside.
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
            # Do not claim a precise binding for names redirected to another scope.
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
                        # An actual obsolete from-import is broken even when its
                        # local name is later rebound.
                        imports += 1
                        if scopes is not None:
                            explicit[scopes.at.get(id(n)), local].add(origin)
                    else:
                        # from pkg import engine [as alias], or from . import engine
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
        # String type annotations have the scope of the real annotation node.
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
                    # The staged importer may already remove the old import but
                    # leave its old alias in an annotation. Establish the original
                    # binding, and reject any new binding with that local name.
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
                    # Bound retained evidence per marker instead of caching every
                    # token/repository text. Keep best reference evidence first.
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


    # Read only bounded text. A caller may omit large/binary files altogether.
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
        # All operations are lexical on Git names. Never access a filesystem path.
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
        # Explicit slash-qualified path literals in non-document source files.
        if ext not in (".md", ".rst", ".adoc", ".txt"):
            return [m.group(2) for m in _QUOTED.finditer(line) if "/" in m.group(2)] + markdown
        return markdown


    def _versions(path, text):
        if not _text(text) or len(text) > _VERSION_TEXT:
            return {}
        name = posix.basename(path).lower()
        # A JSON root project version, never nested dependency versions.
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
            # A plain local variable named 'version' has little meaning without
            # establishing package metadata. Accept explicit constants only.
            if m["key"] != "version":
                by_key[m["key"]].append(_Version(m["key"], m["value"], "", "constant"))
        return {key: values[0] for key, values in by_key.items() if len(values) == 1}


    def _version_scope(source, a, target, b):
        # Exact manifest identity beats layout or old version number alone.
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
            # version declarations adjacent to their manifest may be legitimate,
            # but generic VERSION in e.g. a separate protocol component isn't.
            if sd == td and (a.key == "__version__" or b.key == "__version__"):
                return .84
        return 0.


    def _py_modules(path):
        if not path.endswith(".py") or path.endswith("/__init__.py"):
            return ()
        parts = path[:-3].split("/")
        if not all(p.isidentifier() for p in parts):
            return ()
        # Fully qualified names, not a one-component import which could be a
        # standard-library or third-party module with the same spelling.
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
        # A surviving alias with the same Python module name makes it uncertain.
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
                        # Resolve relative imports against the target package.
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
                # Require both a generated-file marker and an actual origin
                # declaration, not just a filename somewhere in generated output.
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
        # Whole-file identical content in a specific pair, not a common boilerplate.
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
            # A two-file edit is better evidence than a pair in a sweeping change.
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
            # How often does source predict target? In the reverse direction, a
            # low rate suggests target is a hub shared by many unrelated changes.
            forward = count / self.freq[source]
            reverse = count / self.freq[target]
            association = sqrt(forward) * reverse ** (1 / 3)
            # Penalize targets seen in many other commits. Smooth over the first
            # twenty events so small repositories don't look full of hubs.
            specificity = 1 - (self.freq[target] - count) / (self.total + 20)
            # A single focused edit contributes at most 1/2, two 3/4, three 7/8.
            # Older pairs fade gradually: a gap of 500 edits costs about 16%.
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
                    # A second anchor can corroborate an association, but anchors
                    # often come from one commit. Never count them as independent.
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
        # Similar names are corroboration only; never let directory names alone
        # turn unrelated edits into a companion.
        return overlap * (.55 + .25 * same_namespace + .20 * complementary)


    def _recent(total, last):
        # A missing companion can follow an old design too. Recency breaks ties
        # without erasing long-lived associations.
        return .70 + .30 * 2 ** (-(total - last) / 150)


    def _specificity(forward, prevalence):
        # A path changed in nearly every commit provides little information.
        # Measure how much more often it changes alongside this source.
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
            # A two-file edit puts one unit of evidence on its only pair;
            # splitting this evidence prevents sweeping edits acting like many
            # independently observed two-file changes.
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
            # Sparse focused changes deserve a place in the shortlist but are
            # still weaker than several independent observations.
            reliability = .45 + .55 * count / (count + 2)
            focus_factor = .60 + .40 * sqrt(focus / count)
            historical = association * reliability * focus_factor * _recent(self.total, last)
            # Shared lexical or role features help separate plausible siblings
            # without requiring equal filenames or a given project layout.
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
                # One strongest name relation for each candidate.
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
                        # Pair links may derive from the same commit, so the
                        # second source can add only a small corroborating nudge.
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
                    # A previous patch with several of today's paths is stronger
                    # evidence than a bundle of isolated pair counts.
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
                # A broad rank is not a warning: insist on repeated evidence or a
                # highly specific name supported by a prior focused change, and
                # abstain on close competitors. Repository-level calibration still
                # belongs to the caller.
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
                # One empty observation prevents a single match from warning.
                total = 1.0
                for age, group in enumerate(reversed(self.history.get(source, ()))):
                    coverage = len(group & staged) / len(staged)
                    weight = 2 ** (-age / 5) * coverage ** 2
                    # An intact match is evidence against any missing companion.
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
        # RC5 supplies one trial per eligible event after warmup, in order.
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
                        # Compare selective guesses against popularity on the same attempts.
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
        # Preserve ties and any existing review. Strong content alerts stay first.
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
        # The strongest recent anchor need not be the source of the original match.
        candidate = dict(path=path, source=source, score=row["pattern_score"],
                         support=support, seen=len(recent), detail=reason)
        report.update(engine="patterns", verdict="review", candidate=candidate, reason=reason)

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
patterns = _load_patterns()
# commitcheck uses the next ones. tools/pack.py needs them listed here.
def _load_needs():
    """What a file needs besides its plain imports, as far as its text says so."""
    import itertools
    import re
    from typing import NamedTuple


    _INTERPRETER = re.compile(r"(?P<python>(?:python|pypy)[\d.]*w?)|(?P<shell>bash|sh|zsh)"
                              r"|(?P<watcher>nodemon|ts-node-dev|tsnd)"
                              r"|(?P<other>node|nodejs|tsx|ts-node(?:-esm|-script)?|babel-node|vite-node|bun|deno|ruby|perl)")
    _BEFORE_PROGRAM = re.compile(r"[A-Za-z_]\w*=.*|(?:\S*/)?env|cross-env|exec|npx", re.S)
    _RUNS_ANOTHER = {"dotenv", "dotenvx", "env-cmd", "c8", "nyc"}
    _BUILDS = re.compile(r"(?:^|[\s/:._-])(?:build|bundle|compile|generate|gen|codegen|export|make|package(?!(?:-lock)?\.json)|pack|prepare|tsc"
                         r"|webpack|rollup|vite|esbuild|parcel|babel|sass|prisma|install)(?:$|[\s:._-])")
    _PROGRAM = re.compile(r"(?:[A-Za-z_]\w*=\S*\s+|(?:cross-)?env\s+)*(?:npm|npx|pnpm|pnpx|yarn|bunx?|deno|node|make|cmake|gulp|grunt"
                          r"|lerna|nx|turbo|tsc|webpack|rollup|vite|esbuild|parcel|babel|sass|prisma|go|cargo|dotnet|docker"
                          r"|python[\d.]*|bash|sh)\s")
    # Commands that leave files alone, if nothing else writes their output to one.
    _LEAVES_FILES = re.compile(r"(?:\S*/)?(?:git(?:\.exe)?(?:\s+(?:-[Cc]\s+\S+|--\S+))*\s+(?:add|blame|branch|cat-file|commit|config|describe|diff"
                               r"|fetch|for-each-ref|grep|init|log|ls-\w+|merge-base|push|remote|rev-\w+|shortlog|show|status|tag)"
                               r"|chmod|chown)(?!\S)(?:(?!\s--?(?:output|file|f)\b)[^>|&;])*")
    # Words in the name of a function that runs the command it is given.
    _RUNNERS = {"run", "exec", "execa", "execute", "sh", "shell", "bash", "cmd", "command", "spawn", "system", "call", "invoke",
                "launch", "popen", "start", "local", "sudo"}
    # After these options the next word is a value. It would look like the script.
    _TAKES_A_VALUE = {
        "python": re.compile(r"-[A-Za-z]*[WX]"),
        "shell": re.compile(r"-[A-Za-z]*[oO]|--rcfile|--init-file"),
        "watcher": re.compile(r"-[weidsrP]|--(?:watch|ext|ignore|delay|signal|config|cwd|require|project|ignore-watch|interval"
                              r"|debounce|compiler)"),
        "other": re.compile(r"-[rCDIOP]|--(?:require|import|(?:experimental-)?loader|conditions|env-file(?:-if-exists)?"
                            r"|watch-path|test-reporter(?:-destination)?|project|tsconfig|preload|cwd|config(?:-file)?|env-name"
                            r"|compiler(?:-?[oO]ptions)?|ignore(?:-?[dD]iagnostics)?|presets|plugins|extensions|only)"),
    }
    _COMMANDS = {"bun": ("run", "build"), "deno": ("run", "compile"), "tsx": ("watch",)}
    _TAKES_CODE = {
        "python": re.compile(r"-[A-Za-z]*c"),
        "shell": re.compile(r"-[A-Za-z]*c"),
        "watcher": re.compile(r"(?!)"),
        "other": re.compile(r"-[a-z]*[cep]|--eval|--print"),
    }
    _TAKES_A_MODULE = re.compile(r"-[A-Za-z]*m")


    class File(NamedTuple):
        """A file named by its path. One of `paths` is enough."""
        line: int
        paths: tuple
        text: str
        verb: str = "names"
        optional: bool = False
        certain: bool = True
        library: str = ""  # the top-level module of the function that reads it
        leftover: bool = False  # nothing may use this entry
        by_name: bool = False  # only a tool that loads the package by its name uses this entry

        @property
        def what(self):
            return f"{self.verb} {self.text!r}"

        @property
        def spec(self):
            return self.text


    class Dotted(NamedTuple):
        """A Python module, or something inside one, named in a string."""
        line: int
        name: str
        text: str
        optional: bool = False
        certain: bool = True
        runs: bool = False  # as a program, for which a package needs a __main__.py

        @property
        def what(self):
            return f"names {self.text!r}"

        @property
        def spec(self):
            return self.text


    class Template(NamedTuple):
        """A template looked up by name, in `folders` if the code says where.

        `place` is the name of the folders that hold such files: templates, static or templatetags.
        """
        line: int
        name: str
        folders: tuple = ()
        optional: bool = False
        verb: str = "renders"
        place: str = "templates"

        @property
        def what(self):
            return f"{self.verb} {self.name!r}"

        @property
        def spec(self):
            return self.name


    class Pattern(NamedTuple):
        """A computed import. "*" stands for a part that is not known."""
        line: int
        path: str
        text: str

        @property
        def what(self):
            return f"loads {self.text}"

        @property
        def spec(self):
            return self.text


    class Use(NamedTuple):
        """A member of something another module defines, or a call to it."""
        line: int
        owners: tuple
        member: str
        given: object
        optional: bool

        @property
        def what(self):
            name = self.owners[0][-1]
            return ("uses " if self.given is None else "calls ") + repr(f"{name}.{self.member}" if self.member else name)

        @property
        def spec(self):
            return self.owners[0][-2]


    class Found(NamedTuple):
        refs: tuple = ()
        files: tuple = ()
        dotted: tuple = ()
        templates: tuple = ()
        patterns: tuple = ()
        roots: tuple = ()
        dynamic: int = 0
        last_roots: tuple = ()


    def builds(line):
        """Does a command line look like one that writes files for other programs?"""
        return _BUILDS.search(line) is not None


    def leaves_files_alone(line):
        return _LEAVES_FILES.fullmatch(line) is not None


    def runs_commands(name):
        """Does a function with this name run the command line it is given?"""
        return not _RUNNERS.isdisjoint(word.lower() for word in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", name))


    def is_command(text):
        """Is this a command line, even if nobody knows the function that gets it?"""
        return _PROGRAM.match(text) is not None


    def _program(word):
        return (word or "").rpartition("/")[2].removesuffix(".exe")


    def is_interpreter(word):
        return _INTERPRETER.fullmatch(_program(word)) is not None


    def command(words):
        """What a command line starts: ("file", path), ("module", name) or None.

        A word that is not known is None.
        """
        words = list(words)
        while words and words[0] is not None and _BEFORE_PROGRAM.fullmatch(words[0]):
            del words[0]
        if not words or words[0] is None:
            return None
        program = _program(words[0])
        if program in _RUNS_ANOTHER:
            words = list(itertools.dropwhile(lambda word: not _INTERPRETER.fullmatch(_program(word)), words))
            return command(words)
        match = _INTERPRETER.fullmatch(program)
        if not match:
            return ("file", words[0]) if "/" in words[0][1:] and words[0][0] not in "/~" else None
        kind, i, commands = match.lastgroup, 1, _COMMANDS.get(program, ())
        while i < len(words):
            word = words[i]
            if word in (None, "-") or _TAKES_CODE[kind].fullmatch(word):
                return None
            if kind == "python" and _TAKES_A_MODULE.fullmatch(word):
                return ("module", words[i + 1]) if i + 1 < len(words) and words[i + 1] else None
            if kind == "watcher" and word in ("-x", "--exec"):
                return command([*(words[i + 1] or "").split(), *words[i + 2:]]) if i + 1 < len(words) else None
            if _TAKES_A_VALUE[kind].fullmatch(word):
                i += 2
            elif word.startswith("-"):
                i += 1
            elif word in commands:
                i, commands = i + 1, ()
            else:
                return "file", word
        return None

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
needs = _load_needs()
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
    _SOURCE_FOLDERS = {"src", "lib", "python", "source", "sources"}
    _NAMESPACE_DEPTH = 3
    _IMPORT_ERRORS = {"ImportError", "ModuleNotFoundError", "Exception", "BaseException"}
    _ATTRIBUTE_ERRORS = {"AttributeError", "Exception", "BaseException"}
    # The match and except* nodes are not in every supported Python.
    _NAMED = {"ExceptHandler", "MatchAs", "MatchStar"}
    _TRY = tuple({ast.Try, getattr(ast, "TryStar", ast.Try)})
    _DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    _DYNAMIC_NAMES = {"globals", "vars", "locals", "exec", "eval"}
    _MODULE_NAME = re.compile(r"[^\W\d]\w*(?:\.[^\W\d]\w*)*")
    # A directory holding one of these is usually on sys.path when its code runs.
    _PROJECT_FILES = ("conftest.py", "manage.py", "setup.py", "pyproject.toml")
    # Questions whether a module or file is there.
    _PRESENCE = {"find_spec", "find_loader", "exists", "lexists", "isfile", "is_file", "isdir", "is_dir"}
    # Methods that put something into sys.modules, which is their owner or one of their arguments.
    _SUPPLIES = {"setdefault", "update", "__setitem__", "setitem", "dict"}
    _MOST_PARTS = 32
    _LONGEST_NAME = 1000  # Characters in the name of a module. No real one comes close.
    # Context managers that swallow or expect the exceptions passed to them.
    _EXPECTS_FAILURE = {"suppress", "raises", "assertRaises", "assertRaisesRegex"}
    _QUOTED = r"""(?:"[^"\n]*"|'[^'\n]*'|\#[^\n]*|[^"'\#%s])*"""
    _ASSIGNED = r"(?<![\w-])[\w-]*(?:dependencies|require|requires)[ \t]*=[ \t]*"
    _REQUIREMENT_LIST = re.compile(_ASSIGNED + r"\[(" + _QUOTED % r"\]" + ")")
    _REQUIREMENT_GROUPS = re.compile(_ASSIGNED + r"\{(" + _QUOTED % r"}" + ")")
    _INDENTED_LIST = re.compile(r"^\w+_requires[ \t]*=(.*(?:\n[ \t]+.*)*)", re.M)
    # Tables whose keys name a group and whose values hold the requirements.
    _GROUPS = ("project.optional-dependencies", "dependency-groups", "options.extras_require")
    # Import names that a distribution with another name supplies.
    SUPPLIERS = {
        "attr": ("attrs",), "bs4": ("beautifulsoup4",), "corsheaders": ("django-cors-headers",), "Crypto": ("pycryptodome",),
        "cv2": ("opencv-python", "opencv-python-headless", "opencv-contrib-python", "opencv-contrib-python-headless"),
        "dateutil": ("python-dateutil",), "discord": ("discord-py", "py-cord"), "dns": ("dnspython",),
        "docx": ("python-docx",), "dotenv": ("python-dotenv",), "environ": ("django-environ",), "fitz": ("pymupdf",),
        "gi": ("pygobject",), "git": ("gitpython",), "github": ("pygithub",), "google": ("protobuf",), "grpc": ("grpcio",), "jose": ("python-jose",),
        "jwt": ("pyjwt",), "ldap": ("python-ldap",), "magic": ("python-magic",), "multipart": ("python-multipart",),
        "mysql": ("mysql-connector-python",), "MySQLdb": ("mysqlclient",), "nacl": ("pynacl",), "OpenSSL": ("pyopenssl",), "PIL": ("pillow", "pillow-simd"),
        "pkg_resources": ("setuptools",), "pptx": ("python-pptx",), "psycopg2": ("psycopg2-binary",),
        "rest_framework": ("djangorestframework",), "serial": ("pyserial",), "skimage": ("scikit-image",),
        "sklearn": ("scikit-learn",), "slugify": ("python-slugify",), "socks": ("pysocks",),
        "telegram": ("python-telegram-bot",), "usb": ("pyusb",), "websocket": ("websocket-client",), "yaml": ("pyyaml",),
        "zmq": ("pyzmq",)}
    # Packages that always bring these others along.
    _BRINGS = {
        "aiohttp": ("attrs", "multidict", "yarl"), "alembic": ("mako", "sqlalchemy"), "beautifulsoup4": ("soupsieve",),
        "boto3": ("botocore", "jmespath", "s3transfer"), "botocore": ("jmespath", "python-dateutil", "urllib3"),
        "celery": ("billiard", "click", "kombu", "vine"), "django": ("asgiref", "sqlparse"), "djangorestframework": ("django",),
        "fastapi": ("pydantic", "starlette"), "flask": ("click", "itsdangerous", "jinja2", "werkzeug"),
        "flask-sqlalchemy": ("flask", "sqlalchemy"), "geopandas": ("numpy", "pandas", "pyproj", "shapely"), "httpx": ("certifi", "httpcore", "idna"),
        "jinja2": ("markupsafe",), "matplotlib": ("cycler", "numpy", "pillow", "pyparsing", "python-dateutil"), "opencv-python": ("numpy",),
        "pandas": ("numpy", "python-dateutil"), "pydantic": ("typing-extensions",), "pytest": ("iniconfig", "pluggy"),
        "requests": ("certifi", "idna", "urllib3"), "rich": ("pygments",), "scikit-image": ("imageio", "networkx", "numpy", "pillow", "scipy"),
        "scikit-learn": ("joblib", "numpy", "scipy", "threadpoolctl"), "scipy": ("numpy",), "seaborn": ("matplotlib", "numpy", "pandas"),
        "sphinx": ("babel", "docutils", "jinja2", "pygments", "requests"), "starlette": ("anyio",),
        "statsmodels": ("numpy", "pandas", "patsy", "scipy"), "sympy": ("mpmath",), "typer": ("click",), "xarray": ("numpy", "pandas")}
    # In uv.lock, the projects of the repository itself have a local source.
    _LOCKED = re.compile(r'^name = "([^"\n]+)"\r?\n(?!(?:version = .*\n)?source = \{ (?:editable|virtual|directory) )', re.M)
    _LOCKED_BY_PIPENV = re.compile(r'^ {8}"([^"\n]+)": \{', re.M)
    _SCRIPT_BLOCK = re.compile(r"^# /// script[ \t\r]*\n((?:#(?: .*)?\r?\n)+?)# ///[ \t\r]*$", re.M)
    _OUTSIDE_CODE = {"vendor", "vendored", "_vendor", "third_party", "third-party", "external", "extern",
                     "fixtures", "testdata"}


    class Ref(NamedTuple):
        line: int
        level: int
        module: str
        names: tuple
        optional: bool
        attribute: bool = False
        text: str = ""  # how the source names it, if this is not an import


    class Module(NamedTuple):
        refs: list
        names: frozenset
        stars: tuple
        open: bool
        dynamic: int
        own_aliases: frozenset = frozenset()


    class Nodes(list):
        """Every node of a tree in the order of ast.walk, also grouped by type."""

        def __init__(self, tree):
            super().__init__([tree])
            self.by_type = {}
            for node in self:
                self.by_type.setdefault(type(node), []).append(node)
                for name in node._fields:
                    value = getattr(node, name, None)
                    if isinstance(value, ast.AST):
                        self.append(value)
                    elif isinstance(value, list):
                        self.extend([item for item in value if isinstance(item, ast.AST)])


    def of(nodes, *types):
        """The nodes of these types. Quick for Nodes, possible for any list."""
        if not isinstance(nodes, Nodes):
            return [node for node in nodes if isinstance(node, types)]
        return [node for kind in types for node in nodes.by_type.get(kind, ())]


    def _named(types, errors):
        return any(_named(t.elts, errors) if isinstance(t, ast.Tuple) else
                   getattr(t, "attr", getattr(t, "id", None)) in errors for t in types)


    def _catches(handler, errors, translated):
        last = handler.body[-1]
        if isinstance(last, ast.Raise) and not (translated and last.exc and getattr(last.exc, "id", "") != handler.name):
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


    def _guarded(nodes, errors, translated=False):
        """Ids of nodes whose failure is handled, or expected by a test.

        `translated` includes handlers that raise an error of their own.
        """
        found = set()
        for node in of(nodes, ast.With, *_TRY):
            if id(node) in found:
                continue
            if isinstance(node, ast.With):
                calls = [item.context_expr for item in node.items]
                handled = any(_call_name(call) in _EXPECTS_FAILURE and _named(_arguments(call), errors)
                              for call in calls)
            else:
                handled = any(_catches(handler, errors, translated) for handler in node.handlers)
            if handled:
                for statement in node.body:
                    found.update(map(id, ast.walk(statement)))
        return found


    def _conditional(nodes):
        """Ids of nodes in an `if` that asks whether something is there."""
        asked, names = {id(call) for call in of(nodes, ast.Call) if _call_name(call) in _PRESENCE}, set()
        found, silent = set(), set()
        asked |= {id(node) for node in of(nodes, ast.Compare) if isinstance(node.ops[0], ast.In)
                  and getattr(node.comparators[0], "attr", getattr(node.comparators[0], "id", "")) == "INSTALLED_APPS"}

        def asks(node):
            return any(id(part) in asked or getattr(part, "id", None) in names for part in ast.walk(node))

        if asked:
            names.update(target.id for node in of(nodes, ast.Assign) if asks(node.value)
                         for target in node.targets if isinstance(target, ast.Name))
            for node in of(nodes, ast.If, ast.IfExp):
                if id(node) in found or id(node) in silent:
                    continue
                if asks(node.test):
                    found.update(map(id, ast.walk(node)))
                else:
                    silent.update(map(id, ast.walk(node.test)))
        return found


    def _stubbed(nodes):
        """Modules that the code itself puts into sys.modules."""
        tables = {id(node) for node in of(nodes, ast.Attribute) if node.attr == "modules"}
        tables |= {id(node) for node in of(nodes, ast.Constant) if node.value == "sys.modules"}
        given = [node.slice for node in of(nodes, ast.Subscript) if id(node.value) in tables
                 and isinstance(node.ctx, ast.Store)] if tables else []
        found, seen = set(), set()
        for call in of(nodes, ast.Call) if tables else ():
            if getattr(call.func, "attr", "") in _SUPPLIES and not tables.isdisjoint(
                    map(id, (call.func.value, *_arguments(call)))):
                given += _arguments(call)
                found.update(keyword.arg for keyword in call.keywords if keyword.arg)
        for node in given:
            for part in ast.walk(node) if id(node) not in seen else ():
                seen.add(id(part))
                if isinstance(part, ast.Constant) and isinstance(part.value, str):
                    found.add(part.value)
        return found


    def _literal_module(call):
        """The module in import_module("a.b"), or None when it is computed or relative."""
        value = getattr(call.args[0], "value", None) if call.args else None
        return value if isinstance(value, str) and _MODULE_NAME.fullmatch(value) else None


    def _literal_imports(nodes, calls=None):
        """Literal import calls, including a built-in __import__ relative to this package."""
        known, bound_names = {}, None
        parameters = ("name", "globals", "locals", "fromlist", "level")
        for call in of(nodes, ast.Call) if calls is None else calls:
            name = _call_name(call)
            if name not in ("import_module", "__import__"):
                continue
            module, level = _literal_module(call), 0
            if name == "__import__":
                if len(call.args) > len(parameters) or any(isinstance(arg, ast.Starred) for arg in call.args):
                    continue
                given = dict(zip(parameters, call.args))
                keywords = [word for word in call.keywords if word.arg is not None]
                if any(word.arg not in parameters or word.arg in given for word in keywords):
                    continue
                given.update((word.arg, word.value) for word in keywords)
                if len(given) != len(call.args) + len(keywords):
                    continue
                if "level" in given:
                    level = getattr(given["level"], "value", None)
                    if not isinstance(level, int) or not 0 <= level <= _MOST_PARTS:
                        continue
                # A keyword expansion cannot replace an explicit zero level on a successful call.
                if len(keywords) != len(call.keywords) and ("level" not in given or level != 0):
                    continue
                if level:
                    context = given.get("globals")
                    if not (isinstance(call.func, ast.Name) and isinstance(context, ast.Call)
                            and isinstance(context.func, ast.Name) and context.func.id == "globals"
                            and not context.args and not context.keywords):
                        continue
                    if bound_names is None:
                        bound_names = _bound_names(nodes)
                    if any(bound_names.get(name) for name in ("__import__", "globals", "__package__", "__spec__", "__name__")):
                        continue
                    value = getattr(given.get("name"), "value", None)
                    module = value if isinstance(value, str) and _MODULE_NAME.fullmatch(value) else None
            if module:
                known[id(call)] = (int(level), module)
        return known


    def _without_need(nodes, refs):
        """The same imports, optional if the code puts that module in place itself or looks for it first."""
        supplied = {_literal_module(node) for node in of(nodes, ast.Call) if _call_name(node) in ("find_spec", "importorskip")}
        supplied |= _stubbed(nodes)
        # A supplied absolute name is not the same module as a relative name.
        return [ref if ref.level else ref._replace(optional=ref.optional or ref.module in supplied or any(
            f"{ref.module}.{name}" in supplied for name in ref.names)) for ref in refs] if supplied else refs


    def _imports(nodes):
        optional = _guarded(nodes, _IMPORT_ERRORS) | _conditional(nodes)
        refs, dynamic = [], 0
        known = _literal_imports(nodes)
        for node in of(nodes, ast.Import, ast.ImportFrom, ast.Call):
            if isinstance(node, ast.Import):
                refs.extend(Ref(node.lineno, 0, alias.name, (), id(node) in optional) for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                names = tuple(alias.name for alias in node.names if alias.name != "*")
                refs.append(Ref(node.lineno, node.level, node.module or "", names, id(node) in optional))
            elif _call_name(node) in ("import_module", "__import__"):
                literal = known.get(id(node))
                if literal:
                    level, module = literal
                    refs.append(Ref(node.lineno, level, module, (), id(node) in optional))
                else:
                    dynamic += 1
        return sorted(ref for ref in refs if len(ref.module) < _LONGEST_NAME), dynamic, optional


    def _bound_names(nodes):
        counts = {}
        for node in of(nodes, *_DEFINITIONS, ast.Name, ast.arg, ast.Import, ast.ImportFrom, ast.ExceptHandler):
            names = []
            if isinstance(node, _DEFINITIONS):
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
        while isinstance(node, ast.Attribute) and len(parts) < _MOST_PARTS:
            parts.append(node.attr)
            node = node.value
        return ".".join([node.id, *parts[::-1]]) if isinstance(node, ast.Name) else None


    def _attribute_refs(nodes, optional):
        """`module.name` reads, only for a module name that has a single binding."""
        counts = _bound_names(nodes)
        guarded = _guarded(nodes, _ATTRIBUTE_ERRORS)
        tested = {(_dotted(node.args[0]), getattr(node.args[1], "value", None)) for node in of(nodes, ast.Call)
                  if _call_name(node) in ("hasattr", "getattr") and len(node.args) > 1}
        tested |= {(_dotted(node.value), node.attr) for node in of(nodes, ast.Attribute)
                   if isinstance(node.ctx, ast.Store)}
        modules = {}
        for node in of(nodes, ast.Import, ast.ImportFrom):
            if len(getattr(node, "module", None) or "") >= _LONGEST_NAME:
                continue
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if counts.get(alias.asname or alias.name.split(".")[0]) == 1:
                        modules[alias.asname or alias.name] = (0, alias.name, id(node) in optional)
            else:
                for alias in node.names:
                    local = alias.asname or alias.name
                    if alias.name != "*" and counts.get(local) == 1:
                        modules[local] = (node.level, ".".join(filter(None, (node.module, alias.name))),
                                          id(node) in optional)
        refs = []
        for node in of(nodes, ast.Attribute) if modules else ():
            if isinstance(node.ctx, ast.Load):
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
            if not isinstance(node, (*_DEFINITIONS, ast.Lambda)):
                pending.extend(ast.iter_child_nodes(node))


    def _own_submodules(node, package, exists):
        """Names that `from . import x` in a package's __init__.py finds in the package, so that it does not define them.

        An absolute import has to name the package from the top-level package down.
        That one is in a source root. In any other folder, such as backend/, only a
        submodule that `exists` shows that this package is meant, not an installed one.
        """
        names = {alias.name for alias in node.names if alias.asname in (None, alias.name)} if package else set()
        if node.level:
            return names if node.level == 1 and not node.module else set()
        parts = node.module.split(".")
        above = "/".join(package[:-len(parts)])
        if package[-len(parts):] != parts or (above and exists(above + "/__init__")):
            return set()
        return names if above in _SOURCE_ROOTS else {name for name in names if exists("/".join([*package, name]))}


    def _only_reads_globals(nodes):
        """Is every globals() call a plain lookup? Otherwise it may add names."""
        calls = [node for node in of(nodes, ast.Call) if _call_name(node) == "globals"]
        reads = set()
        for node in of(nodes, ast.Subscript, ast.Attribute, ast.Compare) if calls else ():
            if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
                reads.add(id(node.value))
            elif isinstance(node, ast.Attribute) and node.attr in ("get", "keys", "values", "items", "copy"):
                reads.add(id(node.value))
            elif isinstance(node, ast.Compare):
                reads.update(map(id, node.comparators))
        return all(id(node) in reads for node in calls)


    def _definitions(tree, nodes, package, exists):
        names, stars, unclear, own_aliases = set(), [], False, set()
        # `name: type` without a value declares the name but does not create it.
        declared = {id(node.target) for node in of(nodes, ast.AnnAssign) if node.value is None}
        for node in _module_scope(tree):
            if isinstance(node, _DEFINITIONS):
                names.add(node.name)
            elif isinstance(node, ast.Name):
                if not isinstance(node.ctx, ast.Load) and id(node) not in declared:
                    names.add(node.id)
            elif isinstance(node, ast.Import):
                names.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                own = _own_submodules(node, package, exists)
                for alias in node.names:
                    if alias.name == "*":
                        stars.append((node.level, node.module or ""))
                    elif alias.asname not in (None, alias.name) or alias.name not in own:
                        names.add(alias.asname or alias.name)
                    elif alias.asname == alias.name:
                        own_aliases.add(alias.name)
            elif isinstance(node, ast.Call):
                unclear |= getattr(node.func, "id", None) in _DYNAMIC_NAMES
            elif type(node).__name__ in _NAMED and node.name:
                names.add(node.name)
        names.update(name for node in of(nodes, ast.Global) for name in node.names)
        unclear |= any(_dotted(node.value) == "sys.modules" for node in of(nodes, ast.Subscript))
        unclear = unclear or "__getattr__" in names or not _only_reads_globals(nodes)
        return frozenset(names), tuple(stars), unclear, frozenset(own_aliases)


    def syntax(text):
        """Return the tree and its Nodes, or None for source this Python cannot parse."""
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", SyntaxWarning)
                tree = ast.parse(text.removeprefix("\ufeff"))
            return tree, Nodes(tree)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            return None


    def module(path, tree, nodes, exists=lambda stem: False):
        """`exists` says whether a directory or a file without its suffix is known."""
        package = path.split("/")[:-1] if path.endswith("/__init__.py") else []
        refs, dynamic, optional = _imports(nodes)
        refs += _attribute_refs(nodes, optional)
        names, stars, unclear, own_aliases = _definitions(tree, nodes, package, exists)
        return Module(_without_need(nodes, refs), names, stars, unclear, dynamic, own_aliases)


    def parse(path, text):
        found = syntax(text)
        return found and module(path, *found)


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
        return {_normalized(name) for name in names}


    def locked(path, text):
        """Names of the packages that a lock file gets from outside the repository, in normalized form."""
        names = _LOCKED_BY_PIPENV.findall(text.partition('"default"')[2]) if path.endswith("Pipfile.lock") else _LOCKED.findall(text)
        return {_normalized(name) for name in names}


    def script_requirements(text):
        """The same for the block that lists the requirements of a single script, as PEP 723 says."""
        block = _SCRIPT_BLOCK.search(text)
        return requirements("pyproject.toml", re.sub(r"(?m)^# ?", "", block[1])) if block else set()


    def with_others(names):
        """These packages and all that they always bring along."""
        found, pending = set(), list(names)
        while pending:
            name = pending.pop()
            if name not in found:
                found.add(name)
                pending.extend(_BRINGS.get(name, ()))
        return found


    def project_name(path, text):
        """The name, in normalized form, by which others require the project that this file describes, or None."""
        if path.endswith(".py"):
            found = re.search(r"""\bsetup\s*\(.*?\bname\s*=\s*["']([\w.-]+)["']""", text, re.S)
        else:
            lines = (line for title, body in _sections(text.splitlines()) if title in ("project", "tool.poetry", "metadata") for line in body)
            found = next(filter(None, (re.match(r"""name\s*=\s*["']?([\w.-]+)""", line) for line in lines)), None)
        return _normalized(found[1]) if found else None


    def _normalized(name):
        return re.sub(r"[-_.]+", "-", name).lower().rstrip("-")


    def suppliers(module, names=()):
        """Names, in normalized form, under which a package that supplies this module is usually published."""
        parts = module.split(".")
        name = parts[0].replace("_", "-").lower()
        # python-dateutil supplies dateutil and kafka-python supplies kafka.
        found = {name, "python-" + name, name + "-python", "py-" + name, name + "-py", *SUPPLIERS.get(parts[0], ())}
        # google-cloud-storage supplies google.cloud.storage, which `from google.cloud import storage` names too.
        dotted = [".".join(parts[:count]) for count in range(2, min(len(parts), _MOST_PARTS) + 1)]
        return found.union(map(_normalized, [*dotted, *(module + "." + name for name in names)]))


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


    def _holds_project(folder, committed):
        return bool(folder) and any(folder + "/" + marker in committed for marker in ("pyproject.toml", "setup.py"))


    def _project_root(parts, committed):
        """Split a package folder into the root it is imported from and its dotted name."""
        for count in range(1, min(_NAMESPACE_DEPTH, len(parts) - 1) + 1):
            root = "/".join(parts[:-count])
            above, _, leaf = root.rpartition("/")
            if _holds_project(root, committed) or (leaf in _SOURCE_FOLDERS and _holds_project(above, committed)):
                return root, ".".join(parts[-count:])
        return None, None


    def projects(committed):
        """Map a package to its root when it belongs to another project in this repository.

        A namespace package has no __init__.py and may be spread over several
        projects, so each of its packages is listed as "namespace.package".
        """
        found = {}
        for path in committed:
            if not path.endswith("/__init__.py"):
                continue
            parts = path.split("/")[:-1]
            parent = "/".join(parts[:-1])
            if not parent or parent + "/__init__.py" in committed or not _OUTSIDE_CODE.isdisjoint(parts[:-1]):
                continue
            root, name = _project_root(parts, committed)
            if root:
                found[name] = None if name in found else root
        return {name: root for name, root in found.items() if root}


    def _source_root(folders, committed):
        """How many of these folders lead to the closest source root of a project, or None."""
        def holds_project(depth):
            return any("/".join([*folders[:depth], marker]) in committed for marker in ("pyproject.toml", "setup.py"))

        return next((depth for depth in range(len(folders), -1, -1) if holds_project(depth)
                     or (depth and folders[depth - 1] in _SOURCE_FOLDERS and holds_project(depth - 1))), None)


    def _in_other_projects(package, parts, has_directory, committed, others, requires):
        """Where another project holds what a relative import names, if its dots lead to a namespace package."""
        root = None if not others or "/".join([*package, "__init__.py"]) in committed else _source_root(package, committed)
        if root is None or root == len(package):
            return []
        names, found = package[root:] + parts, []
        for count in range(1, _NAMESPACE_DEPTH + 1):
            other = others.get(".".join(names[:count]))
            if other and (not has_directory("/".join(package[:root] + names[:count])) or requires(other)):
                found.append("/".join([other, *names]))
        return found


    def stems(source, level, module, tracked, has_directory, committed, others, added=(), last=(), requires=lambda root: False):
        """Paths, without suffix, that an import could name.

        `others` comes from projects(): packages of other projects in this repository.
        `added` and `last` are folders that code puts at the start and end of sys.path.
        `requires` tells whether the project of the source file lists the one with this root.
        """
        parts = module.split(".") if module else []
        if len(parts) > _MOST_PARTS:
            return []
        parent = source.split("/")[:-1]
        if level:
            if level - 1 > len(parent):
                return []
            package = parent[:len(parent) - level + 1]
            found = _in_other_projects(package, parts, has_directory, committed, others, requires)
            return list(dict.fromkeys(["/".join(package + parts), *found]))
        if not parts:
            return []
        # calendar.feed can only be local when the project has its own calendar package.
        if _standard(parts[0]) and not (len(parts) > 1 and parts[0] + "/__init__.py" in committed):
            return []
        roots = list(dict.fromkeys((*added, *_SOURCE_ROOTS)))
        # A script's own directory, or a project folder above it, can be on sys.path.
        for depth in range(len(parent), 0, -1):
            root = "/".join(parent[:depth])
            if root in roots or root + "/__init__.py" in tracked:
                continue
            if depth == len(parent) or _on_path(root, parts[0], tracked, has_directory):
                roots.append(root)
        for count in range(1, _NAMESPACE_DEPTH + 1):
            root = others.get(".".join(parts[:count]))
            if root and (not any(has_directory(posixpath.join(place, *parts[:count])) for place in roots) or requires(root)):
                roots.append(root)
        return ["/".join([root, *parts] if root else parts) for root in dict.fromkeys((*roots, *last))]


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
    import fnmatch
    import json
    import posixpath
    import re
    from typing import NamedTuple, Optional


    SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts")
    _RESOLVE = (".ts", ".tsx", ".d.ts", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts",
                ".json", ".vue", ".svelte")
    _MAPPED = {".js": (".ts", ".tsx", ".d.ts"), ".jsx": (".tsx",),
               ".mjs": (".mts", ".d.mts"), ".cjs": (".cts", ".d.cts")}
    _BEFORE_EXPRESSION = frozenset("return typeof instanceof in of new delete void throw case "
                                   "do else yield await default".split())
    _CONTINUES = ("in", "instanceof", "of", "as", "satisfies")
    _STATEMENTS = {"const", "let", "var", "import", "export", "return", "function", "class"}
    # Questions whether a file is there.
    _PRESENCE = {"existsSync", "exists", "pathExists", "pathExistsSync", "access", "accessSync", "statSync", "lstatSync"}
    _ON_PROMISES = {"then", "catch", "finally"}
    _LONGEST_QUESTION = 60  # tokens
    _OPENING = {"(", "[", "{", "${"}
    _BRACKETS = _OPENING | {")", "]", "}"}
    _TOKEN = re.compile(r"""\s*(?:
          (?P<comment>//[^\n]*|/\*.*?(?:\*/|\Z))
        | (?P<str>'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*")
        | (?P<num>\.?\d[\w.]*)
        | (?P<name>(?:[^\W\d]|[$\#])[\w$]*)
        | (?P<punct>=>|\.\.\.|\?\.|&&|\|\||\+\+|--|\S)
    )""", re.S | re.X)
    _NEEDS_CONTEXT = frozenset("`{}<'\"/")
    _REGEX = re.compile(r"/(?![*/])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/[A-Za-z]*")
    _JSX_NAME = re.compile(r"[A-Za-z_$][\w$.:-]*")
    _JSX_GAP = re.compile(r"(?:\s+|//[^\n]*|/\*.*?\*/)*", re.S)
    _JSX_TYPES = re.compile(r"<(?:=>|[^<>{}]|<(?:=>|[^<>{}])*>)*>")
    _JSX_CLOSE = re.compile(r"</\s*([\w$.:-]*)\s*>")
    _LONGEST_LITERAL = 5000
    # Conditions of `exports` and `imports` that Node, bundlers or other runtimes document.
    _CONDITIONS = {"node", "node-addons", "browser", "development", "production", "default", "import", "require", "module",
                   "module-sync", "deno", "bun", "worker", "workerd", "edge-light", "react-native", "react-server", "electron"}
    _COMPILES = re.compile(r"\b(?:babel|swc|sucrase)\s+(?:\./)?([\w@.][\w@./-]*?)/?\s(?:[^;&|]{0,300}\s)?(?:--out-dir|-d)[\s=]\s*(?:\./)?([\w@.][\w@./-]*?)/?(?=[\s;&|]|$)")
    _OUTPUT_FOLDERS = {"dist", "build", "lib", "out", "es", "esm", "cjs", "umd", "module", "commonjs", "types"}
    _OUTPUT_KIND = re.compile(r"\.(?:esm|cjs|umd|es|module|min|browser|node|prod|production|dev|development)$")
    _SCRIPT_SUFFIX = re.compile(r"(?:\.d)?\.[cm]?[jt]sx?$")
    _BUILT_IN = frozenset("assert async_hooks buffer child_process cluster console constants crypto dgram diagnostics_channel "
                          "dns domain events fs http http2 https inspector module net os path perf_hooks process punycode "
                          "querystring readline repl stream string_decoder timers tls trace_events tty url util v8 vm wasi "
                          "worker_threads zlib assert/strict dns/promises fs/promises inspector/promises path/posix path/win32 "
                          "readline/promises stream/consumers stream/promises stream/web timers/promises util/types".split())
    # A string or comment that never ends is read to the end of the text, and only once.
    _JSON_STRING = r'("(?:\\.|[^"\\])*(?:"|\\?\Z))'
    _JSON_COMMENT = re.compile(_JSON_STRING + r"|//[^\n]*|/\*.*?(?:\*/|\Z)", re.S)
    _JSON_COMMA = re.compile(_JSON_STRING + r"|,(?=\s*[}\]])", re.S)
    _DEEPEST_CONFIG = 20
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
        required: Optional[bool] = False  # by require(). None for import(), which a compiler may turn into require().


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
            text, tokens, breaks = self.text, self.tokens, self.breaks
            while True:
                match = _TOKEN.match(text, position)
                if not match:
                    return len(text)
                self.spend(1)
                kind = match.lastgroup
                position = match.start(kind)
                char = text[position]
                if kind == "comment":
                    position = match.end()
                    continue
                if char not in _NEEDS_CONTEXT:
                    tokens.append(Token(kind, match.group(kind), bisect_right(breaks, position - 1) + 1))
                    position = match.end()
                    continue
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
                elif char == "/" and self.expression_next():
                    regex = self.regex(position)
                    if regex:
                        self.add("regex", "", position)
                        position = regex.end()
                        continue
                if kind == "str":
                    self.add("str", match.group(kind)[1:-1], position)
                else:
                    if char in "'\"":
                        self.spend(self.line_end(position) - position)
                    self.add(kind, match.group(kind), position)
                position = match.end()

        def template(self, start):
            """Read `text ${expression} text`. In the last token NUL stands for each expression."""
            position = begin = start + 1
            parts = []
            while position < len(self.text):
                if self.text[position] == "\\":
                    position += 2
                elif self.text[position] == "`":
                    parts.append(self.text[begin:position])
                    self.add("template" if len(parts) > 1 else "str", "\0".join(parts), start)
                    return position + 1
                elif self.text.startswith("${", position):
                    parts.append(self.text[begin:position])
                    self.add("punct", "${", position)
                    position = begin = self.read(position + 2, closing=True)
                    self.add("punct", "}", position)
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


    def _closings(tokens):
        """Where each opening bracket is closed. One that stays open ends with the file."""
        found, opened = {}, []
        for i, (kind, value, _) in enumerate(tokens):
            if value in _BRACKETS and kind == "punct":
                if value in _OPENING:
                    opened.append(i)
                elif opened:
                    found[opened.pop()] = i
        found.update(dict.fromkeys(opened, len(tokens)))
        return found


    def _braced(tokens, i):
        """Read {a, type b as c} from the opening brace. Return pairs and the end."""
        pairs, segment = [], []
        i += 1
        while i < len(tokens) and _value(tokens, i) not in ("{", "}"):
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
        return result, i + 1 if _value(tokens, i) == "}" else i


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


    def _declarators(tokens, i, closings):
        """Names in `a = 1, b: T = 2` from token i, or None when one is destructured."""
        names, start, j = [], True, i
        while j < len(tokens):
            kind, value, line = tokens[j]
            value = value if kind != "str" else ""
            statement = value in (";", "export") or (
                value == "import" and _value(tokens, j + 1) not in ("(", "."))
            if statement or value in (")", "]", "}") or (j > i and _ends_statement(tokens, j)):
                break
            if start and value in ("{", "["):
                return None
            # Type arguments contain commas too: `Map<string, number>`.
            if start and kind == "name":
                following = _value(tokens, j + 1)
                alone = j + 1 == len(tokens) or tokens[j + 1].line > line
                if alone or following in ("=", ":", ",", ";", "!"):
                    names.append(value)
            start = value == ","
            j = closings.get(j, j) + 1
        return names


    def _declared(tokens, i, closings):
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
        return _declarators(tokens, i + 1, closings)


    def _object_keys(tokens, i, closings):
        """Keys of the literal opening at i, or None when it has computed or spread keys."""
        keys, start, end = [], True, closings[i]
        i += 1
        while i < end:
            kind, value, _ = tokens[i]
            if start and kind not in ("name", "str"):
                return None
            if start and (value not in ("get", "set", "async") or _value(tokens, i + 1) in (":", ",", "(", "}")):
                keys.append(value)
                start = False
            elif kind == "punct" and value == ",":
                start = True
            i = closings.get(i, i) + 1
        return keys if end < len(tokens) else None


    def _commonjs(tokens, i, closings):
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
        return _object_keys(tokens, j + 1, closings) if _value(tokens, j + 1) == "{" and j + 1 in closings else None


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
        for local, (spec, optional, clause, required) in namespaces.items():
            uses, safe, assigned = [], True, set()
            for i in positions.get(local, ()):
                token = tokens[i]
                if i == clause or _value(tokens, i - 1) in (".", "?."):
                    continue
                if _value(tokens, i + 1) in (".", "?.") and i + 2 < len(tokens) and tokens[i + 2].kind == "name":
                    name = tokens[i + 2].value
                    uses.append(Ref(token.line, spec, (name,), optional, attribute=True, required=required))
                    if _value(tokens, i + 3) == "=" != _value(tokens, i + 4):
                        assigned.add(name)
                else:
                    safe = False
            if safe:
                refs.extend(use for use in uses if use.names[0] not in assigned)
        return refs


    def _handled(tokens, i, closings):
        """Does .catch(), or a second function for .then(), follow the import() that ends at token i?"""
        while _value(tokens, i + 1) in (".", "?.") and _value(tokens, i + 2) in _ON_PROMISES and _opens_call(tokens, i + 3):
            word, at, i = _value(tokens, i + 2), i + 4, closings[i + 3]
            if word == "catch":
                return True
            while word == "then" and at < i:
                if tokens[at][:2] == ("punct", ",") and _value(tokens, at + 1) != ")":
                    return True
                at = closings.get(at, at) + 1
        return False


    def _opens_call(tokens, i):
        return i < len(tokens) and tokens[i][:2] == ("punct", "(")


    def _answer(tokens, i):
        """The variable in `const found = existsSync(path)`, where token i is the call, or None."""
        for at in range(i - 1, max(i - _LONGEST_QUESTION, 0), -1):
            value = _value(tokens, at)
            if value == "=":
                return _value(tokens, at - 3 if _value(tokens, at - 2) == ":" else at - 1)
            if value in (";", "{", "}") or value in _STATEMENTS:
                return None
        return None


    def _asks_first(tokens, i, closings, answers):
        """Does the statement before token i ask whether a file is there, or test a variable with the answer?"""
        for at in range(i - 1, max(i - _LONGEST_QUESTION, -1), -1):
            value = _value(tokens, at)
            if value in _PRESENCE and _opens_call(tokens, at + 1) and closings[at + 1] < i:
                return True
            if value in answers and tokens[at].kind == "name" and _value(tokens, at + 1) in (")", "&&", "||", "?"):
                return True
            if value in (";", "{", "}") or value in _STATEMENTS:
                return False
        return False


    def _after_decorator(tokens, i):
        """Does token i follow `@name` or `@name.member`?"""
        i -= 1
        while _value(tokens, i - 1) == ".":
            i -= 2
        return _value(tokens, i - 1) == "@"


    def read_tokens(path, text):
        """Return the tokens, or None for bundles and for text that is too deeply nested."""
        try:
            tokens = tokenize(text.removeprefix("\ufeff"), not path.endswith((".ts", ".mts", ".cts")))
        except (RecursionError, _TooCostly):
            return None
        return None if _has_own_require(tokens) else tokens


    def parse(path, text):
        tokens = read_tokens(path, text)
        return None if tokens is None else module(path, tokens)


    def module(path, tokens):
        refs, names, stars, namespaces = [], set(), [], {}
        unclear = path.endswith((".d.ts", ".d.mts", ".d.cts"))
        dynamic = 0
        # Blocks around a token, and how many of them cope without the file.
        blocks, asked, coping = [], False, 0
        closings, answers = _closings(tokens), set()
        for i, token in enumerate(tokens):
            if token.kind == "punct":
                if token.value in ("{", "${"):
                    before = _value(tokens, i - 1)
                    asks = before == ")" and _asks_first(tokens, i - 1, closings, answers)
                    blocks.append(before == "try" or asks or (before == "else" and asked))
                    coping += blocks[-1]
                elif token.value == "}" and blocks:
                    asked = blocks.pop()
                    coping -= asked
                continue
            if token.value in _PRESENCE and _opens_call(tokens, i + 1):
                answers.add(_answer(tokens, i))
            if token.kind != "name" or _value(tokens, i - 1) in (".", "?."):
                continue
            word, after = token.value, _value(tokens, i + 1)
            if word in ("import", "export") and after != "(" and i:
                # Module syntax starts a statement. Anything else is stray text.
                previous = tokens[i - 1]
                if (previous.line == token.line and previous.value not in (";", "}", "{", ")")
                        and not _after_decorator(tokens, i)):
                    continue
            optional = coping > 0

            def ref(spec, wanted=(), types_only=False):
                required = word == "require" or (None if after == "(" else False)
                refs.append(Ref(token.line, spec, wanted, optional, types_only, required=required))

            if word in ("import", "require") and after == "(":
                optional = optional or _asks_first(tokens, i, closings, answers) or _handled(tokens, i + 3, closings)
                spec = _string(tokens, i + 2)
                if spec is not None and _value(tokens, i + 3) in (")", ","):
                    wanted, local = _required_names(tokens, i) if word == "require" else ((), None)
                    ref(spec, wanted)
                    if local is not None:
                        namespaces[tokens[local].value] = (spec, optional, local, word == "require")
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
                            namespaces[namespace] = (spec, optional, end - 2, False)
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
                    declared = _declared(tokens, j, closings)
                    if declared is None:
                        unclear = True
                    else:
                        names.update(declared)
            elif word == "exports" or (word == "module" and after == "."):
                assigned = _commonjs(tokens, i, closings)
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
        return None if path == ".." or path.startswith(("../", "/")) else ("" if path == "." else path)


    def load_jsonc(text):
        """tsconfig allows comments and trailing commas."""
        plain = _JSON_COMMENT.sub(lambda m: m.group(1) or " ", text.removeprefix("\ufeff"))
        plain = _JSON_COMMA.sub(lambda m: m.group(1) or "", plain)
        try:
            value = json.loads(plain)
        except (ValueError, RecursionError):
            return {}
        return value if isinstance(value, dict) else {}


    def _with_references(config, read):
        """A config's options, then those of configs beside it that it references."""
        configs, known = [config], {}
        references = load_jsonc(read(config) or "").get("references")
        for reference in references if isinstance(references, list) else []:
            path = reference.get("path") if isinstance(reference, dict) else None
            target = _join(posixpath.dirname(config), path) if isinstance(path, str) else None
            if target and target.endswith(".json") and posixpath.dirname(target) == posixpath.dirname(config):
                configs.append(target)
        return [_options(path, read, known) for path in dict.fromkeys(configs)]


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


    def _options(config, read, known, depth=0):
        """baseUrl, paths and the folder where paths start. `known` keeps them for each config that was read."""
        if config in known or depth > _DEEPEST_CONFIG:
            return known.get(config, (None, {}, ""))
        known[config] = None, {}, ""  # what a config gets from extending itself
        data = load_jsonc(read(config) or "")
        directory = posixpath.dirname(config)
        base_url, paths, root = None, {}, directory
        parents = data.get("extends")
        for parent in parents if isinstance(parents, list) else [parents]:
            if isinstance(parent, str) and parent.startswith("."):
                target = _join(directory, parent)
                if target is not None:
                    target = target if target.endswith(".json") else target + ".json"
                    inherited = _options(target, read, known, depth + 1)
                    base_url = inherited[0] if inherited[0] is not None else base_url
                    if inherited[1]:
                        paths, root = inherited[1], inherited[2]
        options = data.get("compilerOptions")
        if isinstance(options, dict):
            if isinstance(options.get("baseUrl"), str):
                base_url = _join(directory, options["baseUrl"])
            if isinstance(options.get("paths"), dict):
                paths, root = options["paths"], directory
        known[config] = base_url, paths, root if base_url is None else base_url
        return known[config]


    def _match(spec, patterns, *, allow_empty_star=True):
        """An exact key first, or the most specific wildcard pattern and its matched part."""
        best = None
        for pattern in patterns:
            prefix, star, suffix = pattern.partition("*")
            if not star:
                if spec == pattern:
                    return pattern, ""
                continue
            # Unlike compiler paths, package imports and exports require a nonempty match for '*'.
            minimum = len(prefix) + len(suffix) + (0 if allow_empty_star else 1)
            matched = spec.startswith(prefix) and spec.endswith(suffix) and len(spec) >= minimum
            # Package patterns break equal-prefix ties by longer suffix; compiler paths keep their order.
            rank = len(prefix), len(suffix) if not allow_empty_star else 0
            if matched and (best is None or rank > best[0]):
                best = rank, pattern, spec[len(prefix):len(spec) - len(suffix)]
        return best and best[1:]


    def _alias_bases(spec, paths, root, *, allow_empty_star=True):
        match = _match(spec, [pattern for pattern, targets in paths.items() if isinstance(targets, list)],
                       allow_empty_star=allow_empty_star)
        if match is None:
            return None
        bases = [_join(root or "", t.replace("*", match[1])) for t in paths[match[0]] if isinstance(t, str)]
        return [base for base in bases if base is not None]


    def _compiler_bases(importer, spec, read, exists, cache):
        """Where tsconfig.json or jsconfig.json places a name, or None."""
        folder = posixpath.dirname(importer)
        if folder not in cache:
            cache[folder] = aliases(importer, read)
        for base_url, paths, root in cache[folder]:
            bases = _alias_bases(spec, paths, root)
            if bases is None and base_url is not None and exists(posixpath.join(base_url, spec.split("/")[0])):
                bases = [posixpath.join(base_url, spec)]
            if bases is not None:
                return bases
        return None


    def _targets(value, depth=0):
        """Every relative path in a package.json `imports` or `exports` entry."""
        if isinstance(value, str):
            return [value] if value.startswith("./") else []
        values = value.values() if isinstance(value, dict) else value if isinstance(value, list) else []
        return [target for inner in values for target in _targets(inner, depth + 1)] if depth < 20 else []


    def _branches(value, required, certain=True, depth=0):
        """Every file an `exports` or `imports` entry loads in some environment, and whether that is certain.

        Conditions are tried in order. `required` is True for require(), False
        for import, and None when a compiler decides between them.
        """
        if isinstance(value, str):
            return [(value, certain)] if value.startswith("./") else []
        if depth > 20:
            return []
        if isinstance(value, list):
            entries = list(filter(None, (_branches(inner, required, certain, depth + 1) for inner in value)))
            # Node takes the first entry, a compiler the first one that has a file.
            return entries[0] if len(entries) == 1 else [(target, False) for entry in entries for target, _ in entry]
        found, syntaxes = [], 0
        for condition, inner in value.items() if isinstance(value, dict) else ():
            by_syntax = condition in ("import", "require")
            if condition.startswith("types") or (by_syntax and required is (condition == "import")):
                continue
            # While the syntax is not known, an earlier `import` or `require` may have been taken.
            syntaxes += by_syntax
            sure = certain and condition in _CONDITIONS and not (syntaxes and required is None)
            found += _branches(inner, required, sure, depth + 1)
            if condition == "default" or syntaxes == (2 if required is None else 1):
                break
        return found


    def _type_targets(value, depth=0):
        """Targets for a type checker, and whether each is certain."""
        found = []
        for condition, inner in value.items() if isinstance(value, dict) and depth < 20 else ():
            if condition.startswith("types"):
                targets = _targets(inner)
                found += [(target, len(targets) == 1 or not isinstance(inner, list)) for target in targets]
            else:
                found += _type_targets(inner, depth + 1)
        return found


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
        """The folder names in a glob. `packages/*` is one level deep, `packages/**` any number."""
        parts = posixpath.join(directory, glob.strip().removeprefix("./").rstrip("/")).split("/")
        return [part for i, part in enumerate(parts) if part != "**" or parts[i - 1:i] != ["**"]]


    def _fits(names, pattern):
        """Does a path with these folder names match a glob?"""
        reached = {0}  # how many names the pattern can have used up so far
        for part in pattern:
            if part == "**":
                reached = set(range(min(reached), len(names) + 1))
            else:
                reached = {i + 1 for i in reached if i < len(names) and fnmatch.fnmatchcase(names[i], part)}
            if not reached:
                return False
        return len(names) in reached


    def workspace_folders(manifests):
        """A function that tells whether a folder belongs to a workspace. `manifests` is as for workspaces()."""
        included, excluded = [], []
        for path, text in manifests.items():
            directory, _, filename = path.rpartition("/")
            if filename == "pnpm-workspace.yaml":
                globs = re.findall(r"""(?m)^[ \t]*-[ \t]*["']?([^"'\s#]+)""", text)
            else:
                globs = load_jsonc(text).get("workspaces") if "workspaces" in text else None
                globs = globs.get("packages") if isinstance(globs, dict) else globs
            for glob in globs if isinstance(globs, list) else []:
                if isinstance(glob, str):
                    folders = excluded if glob.startswith("!") else included
                    folders.append(_folder_pattern(directory, glob.removeprefix("!")))

        def listed(place):
            parts = place.split("/")
            return any(_fits(parts, glob) for glob in included) and not any(_fits(parts, glob) for glob in excluded)

        return listed


    def workspaces(manifests):
        """Map the packages of a monorepo to their directories.

        `manifests` maps package.json and pnpm-workspace.yaml paths to their text.
        Two packages with one name are left out.
        """
        listed, names = workspace_folders(manifests), {}
        for path, text in manifests.items():
            directory, _, filename = path.rpartition("/")
            name = load_jsonc(text).get("name") if directory and filename == "package.json" else None
            if isinstance(name, str):
                names.setdefault(name, []).append(directory)
        members = {name: [place for place in places if listed(place)]
                   for name, places in names.items()}
        return {name: places[0] for name, places in members.items() if len(places) == 1}


    def locked(text, name):
        """Does a lock file of npm, Yarn, pnpm or Bun get this package from outside the repository?"""
        name = re.escape(name)
        key = rf"""(?:^|[\s"'\[])/?{name}(?:@(?!workspace:|file:|link:|portal:)|/\d)"""
        entry = rf'"(?:[^"\n]*node_modules/)?{name}":\s*{{(?![^{{}}]*"link":\s*true)[^{{}}]*"(?:resolved|integrity)"'
        return re.search(f"{key}|{entry}", text) is not None


    def manifest_targets(path, text):
        """Files a package.json offers as its entry points."""
        data = load_jsonc(text)
        values = [data.get(key) for key in ("main", "module", "types")]
        found = [value for value in values if isinstance(value, str)] + _targets(data.get("exports"))
        return [target for target in (_join(posixpath.dirname(path), value) for value in found) if target]


    def dependencies(text):
        """Map the packages that this package.json lists to the versions it asks for."""
        data, found = load_jsonc(text), {}
        for key in ("peerDependencies", "optionalDependencies", "devDependencies", "dependencies"):
            found.update(data[key] if isinstance(data.get(key), dict) else {})
        return found


    def declares(text, name):
        """Does this package.json list the package as a dependency?"""
        return name in dependencies(text)


    def suppliers(importer, spec):
        """The npm packages that can supply this import. TypeScript also finds types of a package in @types."""
        name = package_name(spec)
        types = {"@types/" + name.removeprefix("@").replace("/", "__")} if importer.endswith((".ts", ".tsx", ".mts", ".cts")) else set()
        return {name} | types


    def _workspace_bases(spec, directory, read):
        """Paths a package in this repository offers for an import, or None."""
        exports = load_jsonc(read(directory + "/package.json") or "").get("exports")
        rest = spec[len(package_name(spec)):]
        if exports is None:
            return [directory + rest]
        if not isinstance(exports, dict) or not any(key.startswith(".") for key in exports):
            exports = {".": exports}
        return _alias_bases("." + rest, {key: _targets(value) for key, value in exports.items()}, directory,
                            allow_empty_star=False)


    def _above(path):
        while path:
            path = posixpath.dirname(path)
            yield path


    def _nearest_package(path, read):
        """The folder and the data of the closest package.json above a file."""
        for folder in _above(path):
            text = read(posixpath.join(folder, "package.json"))
            if text is not None:
                return folder, load_jsonc(text)
        return None, {}


    def uses_require(importer, ref, read):
        """Will this reference be loaded by require()? None when a compiler decides."""
        if ref.required or (ref.required is False and importer.endswith(".cts")):
            return True
        if importer.endswith((".mjs", ".mts")) or _nearest_package(importer, read)[1].get("type") == "module":
            return False
        return None


    def built_in(spec):
        """Does Node itself supply this name?"""
        return spec in _BUILT_IN


    def branches(importer, ref, read, exists, packages, cache):
        """Files that a name loads in one environment or another, as (path, certain), if package.json maps it."""
        spec, name = ref.spec, package_name(ref.spec)
        if spec.startswith("#"):
            folder, data = _nearest_package(importer, read)
            key, entries = spec, data.get("imports")
        elif name in packages:
            folder = packages[name]
            key, entries = "." + spec[len(name):], load_jsonc(read(folder + "/package.json") or "").get("exports")
            if not isinstance(entries, dict) or not any(other.startswith(".") for other in entries):
                entries = {".": entries}
        else:
            return []
        match = _match(key, entries, allow_empty_star=False) if isinstance(entries, dict) else None
        value = entries[match[0]] if match else None
        if not isinstance(value, (dict, list)) or _compiler_bases(importer, spec, read, exists, cache) is not None:
            return []

        def located(targets):
            found = {}
            for target, certain in targets:
                path = _join(folder, target.replace("*", match[1]))
                if path:
                    found[path] = found.get(path, False) or certain
            return found

        found = located(_branches(value, uses_require(importer, ref, read)))
        if not any(exists(posixpath.splitext(path)[0]) for path in found):
            # Without a build, the types can still be there as source.
            types = located(_type_targets(value))
            found = {path: certain for path, certain in types.items() if exists(posixpath.splitext(path)[0])} or found
        return list(found.items())


    def _folder_option(config, name, read, seen):
        """outDir or rootDir of a tsconfig, following `extends`."""
        if config in seen or len(seen) > 20:
            return None
        seen.add(config)
        data = load_jsonc(read(config) or "")
        options, parents = data.get("compilerOptions"), data.get("extends")
        value = options.get(name) if isinstance(options, dict) else None
        if isinstance(value, str):
            return _join(posixpath.dirname(config), value)
        found = None
        for parent in parents if isinstance(parents, list) else [parents]:
            if isinstance(parent, str) and parent.startswith("."):
                target = _join(posixpath.dirname(config), parent if parent.endswith(".json") else parent + ".json")
                found = (_folder_option(target, name, read, seen) if target else None) or found
        return found


    def _compiled_folders(folder, scripts):
        """Folders that the scripts of a package.json compile, by where the result goes: lib for `babel lib --out-dir dist`."""
        commands = [text for text in scripts.values() if isinstance(text, str)] if isinstance(scripts, dict) else []
        pairs = [(_join(folder, output), _join(folder, source)) for text in commands for source, output in _COMPILES.findall(text)]
        return {output: source for output, source in pairs if output and source}


    def _build_layout(path, read):
        """The package folder of a file, the outDir and rootDir of its tsconfig, and the folders that its scripts compile."""
        folder, data = _nearest_package(path, read)
        config = posixpath.join(folder or "", "tsconfig.json")
        return (folder, _folder_option(config, "outDir", read, set()), _folder_option(config, "rootDir", read, set()),
                _compiled_folders(folder or "", data.get("scripts")))


    def sources(path, read, cache):
        """Files that may compile to `path`, as tiers, or [] when it does not look like build output."""
        key = posixpath.dirname(path)
        if key not in cache:
            cache[key] = _build_layout(path, read)
        folder, output, root, compiled = cache[key]
        stem = _SCRIPT_SUFFIX.sub("", path)
        if folder is None or read(stem + "/package.json") is not None:
            return []
        source = posixpath.join(folder, "src")
        inside = stem[len(folder) + 1:] if folder else stem
        places = [posixpath.join(place, stem[len(target) + 1:]) for target, place in compiled.items() if stem.startswith(target + "/")]
        if output and stem.startswith(output + "/"):
            source, inside = root or source, stem[len(output) + 1:]
            places += [posixpath.join(source, inside), posixpath.join(folder, inside)]
        parts = inside.split("/")
        depth = next(i for i, part in enumerate(parts) if part not in _OUTPUT_FOLDERS or i == len(parts) - 1)
        if depth:
            places.append(posixpath.join(source, *parts[depth:]))
        return [[name + suffix for name in dict.fromkeys((place, _OUTPUT_KIND.sub("", place))) for suffix in SUFFIXES]
                for place in dict.fromkeys(places)]


    def candidates(base):
        """Files that a path without a known suffix can load."""
        return _tiers(base, False, [])


    def alias_targets(config, read):
        """Aliases of a tsconfig.json or package.json, with the paths they stand for."""
        package = posixpath.basename(config) == "package.json"
        _, paths, root = _imports_map(config, read) if package else _options(config, read, {})
        return {key: [_join(root or "", t) for t in targets if isinstance(t, str)]
                for key, targets in paths.items() if isinstance(targets, list)}


    def exact_aliases(config, read):
        """Aliases without a wildcard, with the paths they stand for."""
        return {key: targets for key, targets in alias_targets(config, read).items() if "*" not in key}


    def platform_variant(path, committed):
        """React Native and similar bundlers load B.ios.tsx for './B'."""
        stem = posixpath.splitext(path)[0]
        return any(f"{stem}.{platform}{suffix}" in committed for platform in _PLATFORMS for suffix in SUFFIXES)


    def _entry(folder, manifest):
        """Candidates for the file that the package.json of a folder names."""
        data, tiers = load_jsonc(manifest), []
        for key in ("types", "module", "main"):
            target = _join(folder, data[key]) if isinstance(data.get(key), str) else None
            if target:
                # Without the suffix of a script it may be a folder with an index file.
                tiers += _tiers(target, False, [])[:-1 if target.endswith(SUFFIXES) else None]
        return tiers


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
            bases = _compiler_bases(importer, spec, read, exists, cache)
            if bases is None and spec.startswith("#"):
                key = posixpath.dirname(importer), "imports"
                if key not in cache:
                    cache[key] = _imports_map(importer, read)
                bases = _alias_bases(spec, *cache[key][1:], allow_empty_star=False)
            if bases is None and package_name(spec) in packages:
                bases = _workspace_bases(spec, packages[package_name(spec)], read)
            if bases is None:
                return "alias" if spec.startswith(("@/", "~/", "#")) else None
        tiers = []
        for base in bases:
            manifest = read(posixpath.join(base, "package.json"))
            entry = [] if manifest is None else _entry(base, manifest)
            tiers.extend(_tiers(base, not base or spec.endswith("/") or spec in (".", ".."), entry))
        # Node answers for its own modules once there is no such file.
        if built_in(spec) and not any(read(path) is not None for tier in tiers for path in tier):
            return None
        return tiers

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
jsimports = _load_jsimports()
def _load_pyrefs():
    """What a Python file needs besides plain imports: computed modules, files, templates and programs.

    Nothing is executed. Expressions are worked out as texts, paths and tuples, with the repository at _ROOT. A
    path that leaves the repository no longer starts there, and _HOLE marks every part that is not known.
    """
    import ast
    from bisect import bisect_left
    import builtins
    from functools import cached_property, partial
    from itertools import chain, islice, product
    from math import prod
    import operator
    from pathlib import PurePosixPath
    import posixpath
    import re
    import shlex



    _HOLE = "\1"  # a part that is not known
    _ROOT = "/\2"  # the folder of the repository
    _PACKAGE = "\3"  # the name of the package this file is in
    _MODULE = "\4"  # the name of this file's own module, if that is not a package
    _MARKS = re.compile("[\1-\4]")
    _HOLES = re.compile(_HOLE + "+")
    _MOST_VALUES = 64
    _LARGEST = 1000  # characters in a text, or values in a tuple
    _DEEPEST = 40
    _MOST_WORK = 1_000_000
    _FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
    _LOOPS = (ast.For, ast.AsyncFor)
    _COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)
    _FRAMES = {*_FUNCTIONS, *_LOOPS, *_COMPREHENSIONS, ast.ClassDef, ast.Module}
    _BINDINGS = (*pyimports._DEFINITIONS, ast.Name, ast.arg, ast.Import, ast.ImportFrom, ast.ExceptHandler)
    _TRANSPARENT = {"lru_cache", "cache", "staticmethod", "classmethod"}
    _PLAIN_FIELDS = re.compile(r"(?:[^{}]|\{\{|\}\}|\{\w*\})*")
    _PLAIN_PERCENT = re.compile(r"(?:[^%]|%[s%])*")
    _TEXT_METHODS = {"lower", "upper", "strip", "lstrip", "rstrip", "replace", "removeprefix", "removesuffix",
                     "split", "rsplit", "partition", "rpartition"}
    _PATH_METHODS = {"joinpath", "with_name", "with_suffix", "with_stem", "as_posix"}

    # Words without which a file does not read anything beside itself.
    _ANCHORS = ("__file__", "resource", "get_data")
    _OPENS = {"open", "ZipFile", "TarFile", "GzipFile", "BZ2File", "LZMAFile", "ExcelFile", "ParquetFile", "File"}
    # These make the file if need be, or only show it.
    _OTHER_OPENS = {"os.open", "shelve.open", "dbm.open", "webbrowser.open"}
    # Calls that need the file they are given. What a program keeps for itself can be missing.
    _READS = re.compile(r"(?!\w*(?:env|cache|state(?!ment)|session|history))(?:(?:read_|[lL]oad|parse|open_)\w*|from\w*file"
                        r"|imread|genfromtxt|run_path|spec_from_file_location|SourceFileLoader|fileConfig|copy2?|copyfile"
                        r"|send_file|FileResponse)")
    _READS_SETTINGS = re.compile(r"(?:read|load|parse|open)\w*(?:[cC]onfig|[sS]ettings)\w*")  # often fine without a file
    _READS_IN_PACKAGE = {"get_data", "read_text", "read_binary", "open_text", "open_binary", "resource_string",
                         "resource_stream"}
    _READING_MODE = re.compile(r"[rbtU]+|r[:|]\w*")
    # Calls that make, change or remove the files they are given.
    _CHANGES = re.compile(r"(?:\w+_|im)?(?:write|save|dump|export|download|retrieve|fetch|create(?!_subprocess)|generate|build"
                          r"|make|mkdir|touch|copy|move|rename|replace|remove|unlink|rmtree|delete|clean|clear|extract"
                          r"|unpack|clone|connect|init|ensure|output)\w*|to_\w+|url\w*retrieve|basicConfig|Workbook|Canvas"
                          r"|\w*(?:FileHandler|Writer)")
    # Calls that read their first argument and write to the others.
    _CONVERTS = re.compile(r"copy\w*|from\w*file")
    _TESTS = {"exists", "lexists", "is_file", "isfile", "is_dir", "isdir", "access", "stat", "getmtime", "getsize"}
    _LENIENT = {("silent", True), ("missing_ok", True), ("optional", True), ("required", False)}
    _FILE_ERRORS = {"FileNotFoundError", "OSError", "IOError", "EnvironmentError"}
    _STARTS = re.compile(r"subprocess\.(?:run|call|check_call|check_output|Popen|getoutput)|os\.(?:system|popen)"
                         r"|asyncio\.create_subprocess_(?:exec|shell)")
    _SCRIPTS = (".py", ".js", ".mjs", ".cjs", ".ts", ".sh", ".bash", ".rb", ".pl", ".ps1")

    _RENDERS = ("render_template", "render", "render_to_string", "get_template", "stream_template", "TemplateResponse")
    _LOADERS = ("FileSystemLoader", "Jinja2Templates", "TemplateLookup")
    _TEMPLATES = (".html", ".htm", ".txt", ".xml", ".md", ".j2", ".jinja", ".jinja2", ".tmpl", ".tpl", ".mako")
    _TEMPLATE_ERRORS = {"TemplateNotFound", "TemplateDoesNotExist", "Exception", "BaseException"}
    _OTHER_LOADERS = {"DictLoader", "FunctionLoader", "ModuleLoader"}  # These look in no folder.

    # Functions that import the text they are given.
    _IMPORTERS = ("import_string", "import_from_string", "import_object", "load_object", "resolve_name", "locate",
                  "from_object", "config_from_object", "run_module")
    _PATCHES = re.compile(r"(?:(?:unittest\.)?mock\.|(?:\w+_)?mocker\.)?patch(?:\.dict|\.multiple)?|.+\.(?:set|del)attr")
    _WITHOUT_TARGET = {("create", True), ("raising", False)}  # arguments that allow for a target that does not exist
    # Settings that hold nothing but modules, or things in them.
    _MODULE_SETTINGS = re.compile(
        r"INSTALLED_APPS|MIDDLEWARE|AUTHENTICATION_BACKENDS|ROOT_URLCONF|[AW]SGI_APPLICATION|SESSION_ENGINE"
        r"|SPIDER_MODULES|NEWSPIDER_MODULE|pytest_plugins|CELERY_IMPORTS|CELERY_INCLUDE|default_app_config"
        r"|handler(?:400|403|404|500)|\w*(?:SETTINGS|CONFIG)_MODULE")
    _MODULE_KEYS = {"context_processors", "()", "class", "EXCEPTION_HANDLER"}
    _SETTINGS_FILE = re.compile(r"(?:.*[/_.-])?(?:settings|configs?|conf|configuration|defaults)(?:[/_.-].*)?\.py")
    _REFERENCE = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?::[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)?")
    # Names of events look like "order.Created", so the module must be in a package.
    _CLASS_PATH = re.compile(r"[a-z_]\w*(?:\.[A-Za-z_]\w*)+[.:][A-Z](?=\w*[a-z])\w*")
    _ENTRY_POINT = re.compile(r"[\w.-]+\s*=\s*([A-Za-z_][\w.]*(?::[\w.]+)?)\s*(?:\[[^\]]*\])?")
    _LABEL = re.compile(r"[a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)+(?:[.:][A-Za-z_]\w*)?")
    _QUOTED_LABEL = re.compile(r"""["'][a-z_]\w*\.[a-z_]""")
    _FILE_NAME = re.compile(r".*\.(?:pyc?|[jt]sx?|css|html?|xml|json|ya?ml|toml|ini|cfg|conf|env|txt|md|rst|csv|tsv|sql"
                            r"|db|log|lock|sh|png|jpe?g|gif|svg|ico|pdf|zip|gz|tar|com|org|net|io)")
    # Calls whose texts are names of loggers, metrics, traces or messages.
    _LABELLING = {"getLogger", "get_logger", "getChild", "log", "debug", "info", "warning", "warn", "error", "exception",
                  "critical", "counter", "gauge", "histogram", "summary", "timer", "timing", "incr", "decr", "increment",
                  "create_counter", "create_gauge", "create_histogram", "start_span", "start_as_current_span",
                  "get_tracer", "get_meter", "gettext", "gettext_lazy", "ngettext", "pgettext", "_"}
    # Other calls that leave the files and folders they are given alone.
    _KEEPS = {"print", "str", "repr", "len", "relpath", "relative_to", "append", "insert", "extend", "addsitedir",
              "listdir", "scandir", "walk", "glob", "iglob", "chdir", "find_packages", "find_namespace_packages",
              "FileSystemLoader", "Jinja2Templates", "TemplateLookup", "StaticFiles", "mkdir", "makedirs", "quote", "echo",
              "secho", "exit", "fail", "skip", "format", "join", "dumps", "dict", "list", "set", "tuple", "isinstance", "startswith",
              "endswith", "get", "getenv", "setdefault", "add_argument", "option", "guess_type", "display", "Flask", "Blueprint",
              *_LABELLING}
    _AFTER_A_PLACE = re.compile(r"[\s:;,?&\"']")
    _ASSERTS = {"assertTrue", "assert_true", "assert_that"}
    # What only tells people something about a place.
    _TELLS = re.compile(r"assert\w*|status|\w*(?:Error|Exception|Exit|Warning)")
    _TOLD = {"help", "desc", "description", "detail", "message", "msg", "title", "label"}
    # One word is the name of a folder only for calls like these.
    _ONE_WORD = re.compile(r"[\w-]+")
    _ON_FOLDERS = re.compile(r"mkdir|dirs?(?:_|$)|folder|tree|extract|unpack|clone|download|copy|move|rename|remove|clean|ensure")
    _MOST_CALLS = 50
    _COPIES = {"cp", "ln", "scp", "rsync"}  # programs that write only to the last place, unless an option names it

    # Calls that give a path which is still the same file, or whose last argument is the end of the path.
    _SAME_FILE = {"pathlib.Path", "pathlib.PurePath", "pathlib.PosixPath", "os.path.join", "os.path.abspath", "os.path.realpath",
                  "os.path.normpath", "os.path.expanduser", "os.path.expandvars", "os.fspath", "str"}
    _VARIABLES = {"os.environ.get", "os.getenv"}
    _HOSTS = {"socket.gethostname", "socket.getfqdn", "platform.node"}
    # Libraries whose functions look up variables of the environment, with a default as the second argument or `default`.
    _SETTING_LIBRARIES = {"environ", "environs", "decouple"}
    _COMPARE = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Is: operator.is_, ast.IsNot: operator.is_not,
                ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
                ast.In: lambda item, items: item in items, ast.NotIn: lambda item, items: item not in items}
    _CONVERT = {"bool": bool, "int": int, "str": str}
    _TEXT_CASES = {"lower", "upper", "strip", "casefold"}


    class _Text(str):
        """A string constant that knows its line."""
        line = 0


    def _plain(value):
        """A text, path or number as text. Anything else is not known."""
        if isinstance(value, str):
            return value
        return str(value) if isinstance(value, (int, PurePosixPath)) else _HOLE


    def _as(path, text):
        return PurePosixPath(text) if isinstance(path, PurePosixPath) else text


    def _above(path):
        """The folder a path is in, unless the path leaves that open."""
        folder, last = posixpath.split(str(path))
        unclear = _HOLE in last or not last or (last in (".", "..") and not folder.startswith("/"))
        return _as(path, _HOLE if unclear else folder)


    def _folders(path):
        found = [_above(path)]
        while len(found) < 20:
            found.append(_above(found[-1]))
        return tuple(found)


    def _normal(path, *_):
        """A path without `..`, unless that would drop a part that is not known."""
        text = posixpath.normpath(str(path))
        return _as(path, text if text.count(_HOLE) == str(path).count(_HOLE) else _HOLE)


    def _add(left, right):
        if isinstance(left, tuple) != isinstance(right, tuple):
            left, right = (side if isinstance(side, tuple) else (_HOLE,) for side in (left, right))
        return left + right


    def _divide(left, right):
        return left / right if isinstance(left, PurePosixPath) or isinstance(right, PurePosixPath) else _HOLE


    def _percent(template, given):
        given = tuple(map(_plain, given)) if isinstance(given, tuple) else _plain(given)
        return template % given if isinstance(template, str) and _PLAIN_PERCENT.fullmatch(template) else _HOLE


    _OPERATORS = {ast.Add: _add, ast.BitOr: _add, ast.Div: _divide, ast.Mod: _percent}
    _KNOWN = {"str": _plain, "os.fspath": _plain, "os.path.join": posixpath.join, "os.path.dirname": _above,
              "os.path.basename": posixpath.basename, "os.path.splitext": posixpath.splitext,
              "os.path.split": lambda path: (_above(path), posixpath.basename(path)), "os.path.abspath": _normal,
              "os.path.realpath": _normal, "os.path.normpath": _normal, "os.getcwd": lambda: ".",
              "pathlib.Path.cwd": lambda: PurePosixPath("."),
              "importlib.resources.as_file": lambda path: path, "shlex.split": lambda text: tuple(shlex.split(text)),
              "shlex.quote": _plain, "shlex.join": lambda words: " ".join(map(_plain, words)),
              **dict.fromkeys(("pathlib.Path", "pathlib.PurePath", "pathlib.PosixPath"), PurePosixPath)}
    # Lookups that are not known but have a default, and the position of that.
    _DEFAULTS = {"os.environ.get": 1, "os.getenv": 1, "getattr": 2}
    _PATH_ATTRIBUTES = {"parent": _above, "parents": _folders, "name": lambda path: path.name,
                        "stem": lambda path: path.stem, "suffix": lambda path: path.suffix}


    def _size(value):
        """Characters in a text or path, or values in a tuple."""
        if isinstance(value, tuple):
            return sum(_size(item) if isinstance(item, tuple) else 1 for item in value)
        return len(str(value)) if isinstance(value, (str, PurePosixPath)) else 1


    def _last_name(node):
        """`c` for c, a.b.c and a.b.c(...)"""
        node = getattr(node, "func", node)
        return getattr(node, "attr", getattr(node, "id", None))


    def _spread(call):
        """Does a call pass `*more` or `**more`?"""
        return any(isinstance(value, ast.Starred) for value in call.args) or any(not word.arg for word in call.keywords)


    def _argument(call, position, *names):
        """An argument by its position or name, or None."""
        given = {keyword.arg: keyword.value for keyword in call.keywords}
        if position < len(call.args) and not any(isinstance(value, ast.Starred) for value in call.args[:position + 1]):
            return call.args[position]
        return next((given[name] for name in names if name in given), None)


    def _assignments(node):
        """(target, value) for all that a statement, `with` item or `:=` assigns."""
        if isinstance(node, ast.Assign):
            return [(target, node.value) for target in node.targets]
        if isinstance(node, ast.withitem):
            return [(node.optional_vars, node.context_expr)] if node.optional_vars else []
        return [(node.target, node.value)] if node.value else []


    def _fits(method, call):
        """Could this be a call of a method, going by its arguments?"""
        receiver = "" if "staticmethod" in map(_last_name, method.decorator_list) else "self"
        return not pymembers._mismatch(pymembers._signature(method.args, receiver), pymembers._given(call, True))


    def _stored(target):
        return [node for node in ast.walk(target) if isinstance(getattr(node, "ctx", None), ast.Store)]


    def _part(target, value, name):
        """What `name` gets when `value` is assigned to `target`."""
        if isinstance(target, (ast.Name, ast.Attribute)):
            return value
        targets = getattr(target, "elts", ())
        if isinstance(value, tuple) and len(value) == len(targets) < 20:
            for inner, item in zip(targets, value):
                if any(_last_name(node) == name for node in _stored(inner)):
                    return _part(inner, item, name)
        return _HOLE


    class _Values(ast.NodeVisitor):
        """Works out what expressions can be."""

        def __init__(self, path, text, tree, nodes):
            self.file = _ROOT + "/" + path
            self.folder = posixpath.dirname(self.file)
            self.text = text
            self.tree = tree
            self.nodes = nodes
            self.constants = {"__file__": self.file, "__package__": _PACKAGE, "os.pardir": "..", "os.path.pardir": "..",
                              "__name__": _PACKAGE if posixpath.basename(path) == "__init__.py" else _MODULE,
                              "os.curdir": ".", "os.sep": "/", "os.path.sep": "/", "sys.executable": "python"}
            self.callables = {**_KNOWN, "enumerate": lambda items, *_: tuple((_HOLE, item) for item in self.each(items)),
                              **dict.fromkeys(("list", "tuple", "set", "frozenset", "sorted", "reversed"), self.each),
                              **dict.fromkeys(("importlib.resources.files", "importlib.resources.path",
                                               "pkg_resources.resource_filename"), self.in_package)}
            self.known = {}
            self.calling = {}
            self.depth = 0
            self.work = _MOST_WORK

        def of(self, *types):
            return pyimports.of(self.nodes, *types)

        @cached_property
        def folders(self):
            """The folder of this file, then those above it in the repository."""
            found = [self.folder]
            while found[-1] != _ROOT:
                found.append(posixpath.dirname(found[-1]))
            return tuple(found)

        @cached_property
        def by_name(self):
            found = {}
            for call in self.of(ast.Call):
                found.setdefault(pyimports._call_name(call), []).append(call)
            return found

        def calls(self, *names):
            """Calls of anything with one of these last names."""
            return [call for name in names for call in self.by_name.get(name, ())]

        @cached_property
        def imported(self):
            """The full name of everything imported under another name."""
            names = {alias.asname: alias.name for node in self.of(ast.Import) for alias in node.names if alias.asname}
            for node in self.of(ast.ImportFrom):
                source = "." * node.level + (node.module or "")
                names.update({alias.asname or alias.name: f"{source}.{alias.name}" for alias in node.names})
            return names

        def full_name(self, node):
            """`sp.run` is subprocess.run after `import subprocess as sp`."""
            first, dot, rest = (pyimports._dotted(node) or "").partition(".")
            return (self.imported.get(first, first) + dot + rest).replace("importlib_resources", "importlib.resources")

        @cached_property
        def parents(self):
            return {child: node for node in self.nodes for child in ast.iter_child_nodes(node)}

        @cached_property
        def frames(self):
            """For each node, the nearest loop, comprehension, function, class or module around it."""
            frames = {self.tree: None}
            for node in self.nodes:
                outer = frames[node]
                inner = node if type(node) in _FRAMES else outer
                # Much quicker than ast.iter_child_nodes(), and this covers the whole file.
                for name in node._fields:
                    value = getattr(node, name, None)
                    if isinstance(value, ast.AST):
                        frames[value] = inner
                    elif isinstance(value, list):
                        frames.update(dict.fromkeys(value, inner))
                # What a loop goes through is worked out before it starts.
                if isinstance(node, _LOOPS):
                    frames.update(dict.fromkeys((node.target, node.iter, *node.orelse), outer))
                elif isinstance(node, ast.comprehension) and outer.generators[0] is node:
                    frames[node.iter] = frames[outer]
            return frames

        def around(self, node):
            """The loops around a node, then the function, class, module or comprehension they are in."""
            found = [self.frames[node]]
            while isinstance(found[-1], _LOOPS):
                found.append(self.frames[found[-1]])
            return found

        def function(self, node):
            """The function around a node, or the module."""
            node = self.frames[node]
            while not isinstance(node, (*_FUNCTIONS, ast.Module)):
                node = self.frames[node]
            return node

        @cached_property
        def names(self):
            """(frame, name) -> (target, value, loop) for each binding there, or None if it does not show a value.

            The frame is ast.Attribute for `self.name = x`, `other.name = x` and names in the body of a class.
            """
            sources = {}
            for node in self.of(ast.Assign, ast.AnnAssign, ast.NamedExpr, ast.withitem):
                for target, value in _assignments(node):
                    sources.update(dict.fromkeys(_stored(target), (target, value, None)))
            for node in self.of(*_LOOPS, ast.comprehension):
                loop = node if isinstance(node, _LOOPS) else self.frames[node]
                sources.update(dict.fromkeys(_stored(node.target), (node.target, node.iter, loop)))
            names = {}
            for node in self.of(*_BINDINGS, ast.Attribute):
                if isinstance(getattr(node, "ctx", None), ast.Load):
                    continue
                source = sources.get(node)
                if isinstance(node, ast.Attribute):
                    names.setdefault((ast.Attribute, node.attr), []).append(source)
                    continue
                frames = self.around(node)
                frames += [ast.Attribute] if isinstance(frames[-1], ast.ClassDef) else []
                frames += [source[2]] if source and source[2] else []
                for name in pyimports._bound_names([node]):
                    for frame in dict.fromkeys(frames):
                        names.setdefault((frame, name), []).append(source)
            # What a function does to such a name counts outside the function.
            for node in self.of(ast.Global, ast.Nonlocal):
                for name in node.names:
                    frame, found = self.function(node), False
                    while (frame, name) in names and not (found or isinstance(frame, ast.Module)):
                        frame = self.function(frame)
                        found = isinstance(node, ast.Nonlocal) and (frame, name) in names
                        names.setdefault((frame, name), []).append(None)
            return names

        def binder(self, node):
            """The loop, comprehension, function, class or module whose binding of a name counts at this point."""
            frame, nested = self.frames[node], False
            while frame and self.work > 0:
                self.work -= 1
                found = self.names.get((frame, node.id), ())
                if isinstance(frame, _LOOPS):
                    self.work -= len(found)
                    found = any(source and source[2] is frame for source in found)
                if found and not (nested and isinstance(frame, ast.ClassDef)):
                    break
                nested = nested or isinstance(frame, _FUNCTIONS)
                frame = self.frames[frame]
            return frame

        @cached_property
        def unique(self):
            """Functions whose name means nothing else in this file."""
            counts = pyimports._bound_names(self.nodes)
            return [node for node in self.of(ast.FunctionDef, ast.AsyncFunctionDef) if counts[node.name] == 1]

        def calls_of(self, function, known=True):
            """The calls of a function in this file. Without `known`, a method may be one of an object that nobody knows."""
            calls = self.by_name.get(function.name, ())
            if not isinstance(self.frames[function], ast.ClassDef):
                return [call for call in calls if isinstance(call.func, ast.Name)]
            return [call for call in calls if self.own(call.func) or not (
                known or self.origin(call.func).strip(".")) and _fits(function, call)]

        @cached_property
        def functions(self):
            """Those of them that no decorator changes, each with the calls to it."""
            return {node: self.calls_of(node) for node in self.unique
                    if _TRANSPARENT.issuperset(map(_last_name, node.decorator_list))}

        @cached_property
        def called(self):
            """The function that a call runs, if this file defines that."""
            return {call: function for function, calls in self.functions.items() for call in calls}

        @cached_property
        def owners(self):
            return {"self", "cls", *(node.name for node in self.of(ast.ClassDef))}

        @cached_property
        def modules(self):
            """Names bound by a plain `import a.b`."""
            return {alias.name.partition(".")[0] for node in self.of(ast.Import) for alias in node.names
                    if not alias.asname}

        def origin(self, node):
            """The top-level module that supplies a function or object, "." for this package, or "" if that is not clear."""
            for _ in range(_DEEPEST):
                if node is None:
                    return ""
                if self.own(node):
                    found = self.names.get((ast.Attribute, node.attr), ())
                elif not isinstance(node, ast.Name):
                    node = getattr(node, "func", getattr(node, "value", None))
                    continue
                elif node.id in self.imported or node.id in self.modules:
                    name = self.imported.get(node.id, node.id)
                    return "." if name.startswith(".") else name.partition(".")[0]
                else:
                    found = self.names.get((self.binder(node), node.id), ())
                node = found[0][1] if len(found) == 1 and found[0] else None
            return ""

        def own(self, attribute):
            """Is this `self.name` or `Class.name` rather than something of another object?"""
            return getattr(getattr(attribute, "value", None), "id", None) in self.owners

        def passed(self, function, name):
            """What the calls in this file give to a parameter, or else its default."""
            calls = self.functions.get(function)
            if calls is None or self.work <= 0:
                return (_HOLE,)
            given = function.args
            parameters = [argument.arg for argument in given.posonlyargs + given.args]
            defaults = dict(zip(parameters[::-1], given.defaults[::-1]))
            defaults.update(zip([argument.arg for argument in given.kwonlyargs], given.kw_defaults))
            static = "staticmethod" in map(_last_name, function.decorator_list)
            if isinstance(self.frames[function], ast.ClassDef) and not static:
                del parameters[:1]
            found = [] if calls else [*self.values(defaults.get(name))]
            calls = [self.calling[function]] if function in self.calling else calls
            self.work -= 10 * len(calls)
            for call in calls:
                if given.vararg and given.vararg.arg == name:
                    found += self.combined(call.args[len(parameters):])
                    continue
                position = parameters.index(name) if name in parameters else len(call.args)
                argument = _argument(call, position, name)
                if argument is None and not _spread(call):
                    argument = defaults.get(name)
                found += self.values(argument)
            return found

        def each_time(self, node, work):
            """What work() gives for each call of the function around a node.

            Two parameters of a function belong together. Worked out on their own, they would be multiplied.
            """
            function = self.around(node)[-1]
            given = getattr(function, "args", None)
            names = [argument.arg for argument in given.posonlyargs + given.args + given.kwonlyargs] if given else ()
            if function in self.calling or sum(len(set(self.bound(function, name))) > 1 for name in names) < 2:
                return work()
            known, found = self.known, []
            for call in self.functions[function]:
                self.known, self.calling[function] = {}, call
                found += work()
            self.known = known
            del self.calling[function]
            return list(dict.fromkeys(found))

        @cached_property
        def returns(self):
            found = {}
            for node in self.of(ast.Return):
                found.setdefault(self.around(node)[-1], []).append(node.value)
            return found

        def returned(self, call):
            """What a call to a function of this file gives, if that has a single `return`."""
            function = self.called.get(call)
            returns = self.returns.get(function, ())
            if len(returns) != 1 or function in self.calling:
                return (_HOLE,)
            known, self.known = self.known, {}
            self.calling[function] = call
            try:
                return self.values(returns[0])
            finally:
                self.known = known
                del self.calling[function]

        def values(self, node):
            """Everything an expression can be: texts, numbers, paths, tuples of these and literal dictionaries.

            A cycle, very deep nesting and a file that takes too long give a value that is not known.
            """
            if node not in self.known:
                self.known[node] = (_HOLE,)
                if self.depth < _DEEPEST and self.work > 0:
                    self.depth += 1
                    try:
                        result = self.visit(node)
                        if type(result) in (tuple, list) and len(result) == 1 and type(result[0]) is PurePosixPath:
                            found = (result[0],)
                        else:
                            found = tuple(dict.fromkeys(result))
                    except (ArithmeticError, AttributeError, LookupError, TypeError, ValueError):
                        found = ()
                    self.depth -= 1
                    sizes = list(map(_size, found))
                    self.work -= 10 + sum(sizes)
                    if 0 < len(found) <= _MOST_VALUES and max(sizes) <= _LARGEST:
                        self.known[node] = found
            return self.known[node]

        def texts(self, *nodes):
            return [_plain(value) for node in nodes for value in self.values(node)]

        def items(self, *nodes):
            """The same as texts(), with the values in tuples and dictionaries on their own."""
            found, seen = [], set()
            pending = [value for node in nodes for value in self.values(node)][::-1]
            while pending and self.work > 0:
                value = pending.pop()
                self.work -= 1
                if isinstance(value, tuple):
                    pending += value[::-1]
                elif not isinstance(value, ast.Dict):
                    found.append(_plain(value))
                elif value not in seen:
                    seen.add(value)
                    pending += [inner for entry in value.values for inner in self.values(entry)][::-1]
            return found

        def combined(self, nodes):
            """Every way to take one value from each expression. With too many ways, the ones that vary are unknown."""
            if len(nodes) > _LARGEST:
                return [(_HOLE,)]
            parts = [[value if isinstance(value, tuple) else (_HOLE,) for value in self.values(node.value)]
                     if isinstance(node, ast.Starred) else [(value,) for value in self.values(node)] for node in nodes]
            if prod(map(len, parts)) > _MOST_VALUES:
                parts = [part if len(part) == 1 else [(_HOLE,)] for part in parts]
            return [tuple(chain.from_iterable(choice)) for choice in product(*parts)]

        def each(self, value, *_):
            """What a loop over a value goes through."""
            if isinstance(value, ast.Dict):
                return tuple(name for key in value.keys for name in self.values(key))
            return value if isinstance(value, tuple) else (_HOLE,)

        def entries(self, table, key):
            """What a lookup in a literal dictionary or tuple can give."""
            if isinstance(table, ast.Dict):
                self.work -= len(table.keys)
                return [value for name, entry in zip(table.keys, table.values)
                        if _HOLE in (key, *self.values(name)) or key in self.values(name) for value in self.values(entry)]
            return [table[key] if isinstance(table, tuple) else _HOLE]

        @cached_property
        def looked_up(self):
            """Modules that the code looks for before it uses them."""
            names = {name for call in self.calls("find_spec", "importorskip")
                     for name in self.texts(_argument(call, 0, "name", "modname"))}
            return names | {node.left.value for node in self.of(ast.Compare) if isinstance(node.ops[0], ast.In)
                            and isinstance(getattr(node.left, "value", None), str)}

        def in_package(self, package=_PACKAGE, *names):
            """A file in a package, as importlib.resources finds it, if this file is part of that package."""
            top, *below = _plain(package).split(".")
            above = self.folder.split("/")
            if top not in (_PACKAGE, _MODULE):
                if above[2:].count(top) != 1:
                    return _HOLE
                above = above[:above.index(top) + 1]
            return PurePosixPath("/".join(above), *below, *names)

        def anywhere(self, text):
            """Repository paths a text can lead to. Nobody knows where a relative one starts: the root or this folder."""
            found = [_inside(posixpath.join(start, text)) for start in (_ROOT, self.folder)]
            return [path for path in dict.fromkeys(found) if path is not None]

        def optional(self, *errors):
            """Ids of nodes whose failure is handled, or that a loop with a condition on its items may not reach.

            This includes functions that are called from such a place in this file.
            """
            found = pyimports._guarded(self.nodes, set(errors), True)
            tests = [node.test for node in self.of(ast.If, ast.IfExp)]
            tests += [test for node in self.of(ast.comprehension) for test in node.ifs]
            tested = {self.binder(node) for test in tests for node in ast.walk(test) if isinstance(node, ast.Name)}
            for loop in self.of(*_LOOPS, *_COMPREHENSIONS):
                if loop in tested and id(loop) not in found:
                    found.update(map(id, ast.walk(loop)))
            calls_of = [(function, self.calls_of(function, False)) for function in self.unique]
            for _ in range(3):
                for function, calls in calls_of:
                    if id(function.body[0]) not in found and any(id(call) in found for call in calls):
                        found.update(map(id, ast.walk(function)))
            return found | pyimports._guarded(self.nodes, {"Exception", "BaseException"}, True)

        def generic_visit(self, node):
            return (_HOLE,)

        def visit_Constant(self, node):
            if isinstance(node.value, str) and not _MARKS.search(node.value):
                text = _Text(node.value)
                text.line = node.lineno
                return (text,)
            return (node.value,) if type(node.value) is int and node.value < 10_000 else (_HOLE,)

        def visit_Name(self, node):
            constant = self.constants.get(self.full_name(node))
            if constant:
                return (constant,)
            return self.bound(self.binder(node), node.id)

        def bound(self, frame, name):
            """What a name is where it is bound, if that happens once."""
            found = self.names.get((frame, name), ())
            if len(found) != 1:
                return (_HOLE,)
            if found[0] is None:
                return self.passed(frame, name)
            target, value, loop = found[0]
            if loop not in (None, frame):
                return (_HOLE,)
            given = [item for items in self.values(value) for item in self.each(items)] if loop else self.values(value)
            return [_part(target, item, name) for item in given]

        def visit_Tuple(self, node):
            return self.combined(node.elts)

        visit_List = visit_Set = visit_Tuple

        def visit_Dict(self, node):
            return (node,)

        def visit_ListComp(self, node):
            return (_HOLE,) if any(generator.ifs for generator in node.generators) else (self.values(node.elt),)

        visit_SetComp = visit_GeneratorExp = visit_ListComp

        def visit_IfExp(self, node):
            return (*self.values(node.body), *self.values(node.orelse))

        def visit_BoolOp(self, node):
            return chain.from_iterable(map(self.values, node.values if isinstance(node.op, ast.Or) else node.values[-1:]))

        def visit_NamedExpr(self, node):
            return self.values(node.value)

        def visit_BinOp(self, node):
            operate = _OPERATORS.get(type(node.op))
            if not operate:
                return (_HOLE,)
            left, right = self.values(node.left), self.values(node.right)
            if len(left) == len(right) == 1:
                return (operate(left[0], right[0]),)
            return [operate(*sides) for sides in self.combined([node.left, node.right])]

        def visit_JoinedStr(self, node):
            return ["".join(map(_plain, parts)) for parts in self.combined(node.values)]

        def visit_FormattedValue(self, node):
            plain = node.format_spec is None and node.conversion in (-1, ord("s"))
            return self.values(node.value) if plain else (_HOLE,)

        def visit_Attribute(self, node):
            if self.own(node):
                return self.bound(ast.Attribute, node.attr)
            constant = self.constants.get(self.full_name(node))
            read = _PATH_ATTRIBUTES.get(node.attr)
            if constant or not read:
                return (constant or _HOLE,)
            return [read(value) if isinstance(value, PurePosixPath) else _HOLE for value in self.values(node.value)]

        def visit_Subscript(self, node):
            if isinstance(node.slice, ast.Slice):
                return (_HOLE,)
            return [value for pair in self.combined([node.value, node.slice]) for value in self.entries(*pair)]

        def visit_Call(self, node):
            name, full_name = pyimports._call_name(node), self.full_name(node.func)
            if full_name in self.callables:
                return [self.callables[full_name](*values) for values in self.combined(pyimports._arguments(node))]
            if full_name in _DEFAULTS:
                return [_HOLE, *chain.from_iterable(map(self.values, node.args[_DEFAULTS[full_name]:]))]
            if isinstance(node.func, ast.Name) or self.own(node.func):
                return self.returned(node)
            if name == "format":
                names = [keyword.arg for keyword in node.keywords]
                return [owner.format(*map(_plain, values[:len(node.args)]), **dict(zip(names, values[len(node.args):])))
                        if _PLAIN_FIELDS.fullmatch(owner) and not _spread(node) else _HOLE
                        for owner, *values in self.combined([node.func.value, *pyimports._arguments(node)])]
            return [result for owner, *values in self.combined([getattr(node.func, "value", None), *node.args])
                    for result in self.call_method(owner, name, values)]

        def call_method(self, owner, name, values):
            """What a method of a text, path or literal dictionary gives."""
            if isinstance(owner, ast.Dict):
                if name == "get":
                    return [*self.entries(owner, *values[:1]), *values[1:]]
                pairs = [pair for entry in zip(owner.keys, owner.values) for pair in self.combined(entry)]
                return [{"keys": self.each(owner), "items": tuple(pairs)}.get(name, tuple(value for _, value in pairs))]
            if isinstance(owner, PurePosixPath):
                if name in ("resolve", "absolute"):
                    return [_normal(owner)]
                return [getattr(owner, name)(*map(str, values)) if name in _PATH_METHODS else _HOLE]
            if name == "join" and isinstance(owner, str) and _HOLE not in owner:
                return [owner.join(*values)]
            if name not in _TEXT_METHODS or not isinstance(owner, str) or _MARKS.search(owner):
                return [_HOLE]
            result = getattr(owner, name)(*values)
            return [tuple(result) if isinstance(result, list) else result]


    def _inside(text):
        """The repository path of a place that is fully known and in the repository, or None."""
        path = posixpath.normpath(text)
        return path[len(_ROOT) + 1:] if (path + "/").startswith(_ROOT + "/") and _HOLE not in text else None


    def _with_parents(path):
        return {path, *(path[:i] for i, char in enumerate(path) if char == "/")}


    def _imported_name(name, package):
        """(level, module) for a name given to import_module(). Leading dots need a known package."""
        dots = len(name) - len(name.lstrip("."))
        if dots and package == _PACKAGE:
            return dots, name[dots:]
        if dots:
            parents = package.split(".")[:1 - dots or None]
            name = ".".join([*parents, name[dots:]]) if parents else _HOLE
        return (1, name[2:]) if name.startswith(_PACKAGE + ".") else (0, name)


    def _pattern(code, line, level, name):
        """A computed import that is known in part, if that is at least a package."""
        known = name.split(_HOLE)[0]
        if not pyimports._MODULE_NAME.fullmatch(name.replace(_HOLE, "_")) or not (level or "." in known):
            return []
        place = posixpath.join(code.folder, *[".."] * (level - 1), name.replace(".", "/")) if level else str(
            code.in_package(name))
        place = place if place != _HOLE else posixpath.join(_ROOT, name.replace(".", "/"))
        path = _inside(_HOLES.sub("*", place))
        return [needs.Pattern(line, path, "." * level + _HOLES.sub("*", name))] if path else []


    def _computed_imports(code):
        """(imports, patterns, number of unknown ones) for import_module() and __import__() that pyimports cannot read."""
        refs, patterns, dynamic = [], [], 0
        calls = code.calls("import_module", "__import__")
        known = pyimports._literal_imports(code.nodes, calls)
        calls = [call for call in calls if id(call) not in known]
        optional = code.optional("ImportError", "ModuleNotFoundError") if calls else ()
        for call in calls:
            package, unknown = code.texts(_argument(call, 1, "package"))[0], False
            # An unresolved level or expansion in __import__() may change the package.
            relative = _argument(call, 4, "level") or (_last_name(call) == "__import__" and _spread(call))
            for text in [_HOLE] if relative else code.texts(_argument(call, 0, "name")):
                level, name = _imported_name(text, package)
                if pyimports._MODULE_NAME.fullmatch(name):
                    spared = id(call) in optional or text in code.looked_up
                    refs.append(pyimports.Ref(call.lineno, level, name, (), spared))
                else:
                    unknown = True
                    patterns += _pattern(code, call.lineno, level, name)
            dynamic += unknown
        return refs, patterns, dynamic


    def _path_folders(code):
        """Folders that the file puts at the start and at the end of sys.path."""
        first, last = [], []
        for call in code.calls("insert", "append", "extend", "addsitedir"):
            name = code.full_name(call.func)
            if name in ("sys.path.append", "sys.path.extend", "site.addsitedir"):
                last.append(_argument(call, 0))
            elif name == "sys.path.insert":
                first.append(_argument(call, 1))
        for node in code.of(ast.Assign, ast.AugAssign):
            for target, value in _assignments(node):
                if code.full_name(target.value if isinstance(target, ast.Subscript) else target) == "sys.path":
                    (last if isinstance(node, ast.AugAssign) else first).append(value)
        return [tuple(dict.fromkeys(path for text in code.items(*added) for path in code.anywhere(text)))
                for added in (first, last)]


    def _opened(code, call):
        """(what open() is given, whether it only reads)"""
        owner = getattr(call.func, "value", None)
        own = any(isinstance(value, PurePosixPath) for value in code.values(owner))
        mode = _argument(call, 0 if own else 1, "mode")
        reading = not mode or all(map(_READING_MODE.fullmatch, code.texts(mode)))
        return (owner if own else _argument(call, 0, "file", "filename"),
                reading and code.full_name(call.func) not in _OTHER_OPENS)


    def _read_by(code, call):
        """Places that a call reads, each as a tuple of those it can stand for."""
        name, owner, texts = pyimports._call_name(call) or "", getattr(call.func, "value", None), ()
        if name in _OPENS:
            opened, reading = _opened(code, call)
            texts = code.texts(opened) if reading else ()
        elif name in ("read_text", "read_bytes") and _ROOT in "".join(code.texts(owner)):
            texts = code.texts(owner)
        elif name in _READS_IN_PACKAGE and len(call.args) > 1:
            texts = [str(code.in_package(*map(_plain, given))) for given in code.combined(call.args[:2])]
        elif name == "open_resource":
            # Flask looks in the folder of the application, which is this one or one above.
            return [tuple(posixpath.join(folder, text) for folder in code.folders)
                    for text in code.texts(_argument(call, 0, "resource"))]
        elif _READS.fullmatch(name) and not (name.startswith("open") and not _opened(code, call)[1]):
            texts = code.texts(*pyimports._arguments(call)[:1 if _CONVERTS.fullmatch(name) else None])
        return [(text,) for text in texts]


    def _is_given(code, node, seen=None):
        """Can this path be one that the command line or the environment names, instead of one that this file names?"""
        seen = set() if seen is None else seen
        if node is None or node in seen or len(seen) > _MOST_VALUES:
            return False
        seen.add(node)
        if isinstance(node, ast.Name):
            found = code.names.get((code.binder(node), node.id), ())
            source = found[0] if len(found) == 1 else None
            if code.full_name(node) == "sys.argv":
                return True
            # A parameter stays what this file gives it.
            return source is not None and not source[2] and isinstance(source[0], ast.Name) and _is_given(code, source[1], seen)
        if isinstance(node, ast.IfExp):
            return _is_given(code, node.body, seen) or _is_given(code, node.orelse, seen)
        if isinstance(node, ast.BoolOp):
            return any(_is_given(code, value, seen) for value in (node.values if isinstance(node.op, ast.Or) else node.values[-1:]))
        if isinstance(node, (ast.NamedExpr, ast.Starred)):
            return _is_given(code, node.value, seen)
        if isinstance(node, ast.BinOp):
            return isinstance(node.op, ast.Div) and _is_given(code, node.right, seen)
        if isinstance(node, ast.Subscript):
            return code.full_name(node.value) in ("sys.argv", "os.environ") or _is_given(code, node.value, seen)
        if isinstance(node, ast.Attribute):
            return code.full_name(node) == "sys.argv" or code.origin(node) == "argparse"
        if isinstance(node, ast.Call):
            name, given = code.full_name(node.func), pyimports._arguments(node)
            if name in _VARIABLES:
                return True
            if name in _SAME_FILE:
                return bool(given) and _is_given(code, given[-1], seen)
            return getattr(node.func, "attr", "") in _PATH_METHODS | {"resolve", "absolute", "expanduser"} and _is_given(
                code, node.func.value, seen)
        return False


    def _path_of(code, call):
        """What a call that reads gets as its file."""
        name, owner = pyimports._call_name(call) or "", getattr(call.func, "value", None)
        if name in _OPENS:
            return _opened(code, call)[0]
        if name in ("read_text", "read_bytes"):
            return owner
        given = pyimports._arguments(call)
        return given[0] if given else None


    def _reads(code):
        """(call, paths, certain, library) for each file in the repository that a call reads."""
        for call in code.of(ast.Call):
            read = _read_by(code, call)
            for places in code.each_time(call, partial(_read_by, code, call)) if len(read) > 1 else read:
                paths = tuple(filter(None, map(_inside, places)))
                # What a function of this file does with a path is seen there.
                if paths and call not in code.called:
                    yield call, paths, *_trusted(code, call)


    def _trusted(code, call):
        """(certain, library) for a call that reads. A function of this project may cope without the file."""
        name, owner, library = pyimports._call_name(call), getattr(call.func, "value", None), code.origin(call.func)
        certain = (library.strip(".") or name in _READS_IN_PACKAGE or name == "open_resource"
                   or (name == "open" and owner is None) or any(map(_inside, code.texts(owner))))
        return bool(certain) and not _READS_SETTINGS.fullmatch(name) and not _is_given(code, _path_of(code, call)), library


    def _words(command):
        """The words of a command line, with None for each that is not fully known."""
        if isinstance(command, str):
            try:
                command = shlex.split(command)
            except ValueError:
                return []
        words = map(_plain, command if isinstance(command, (tuple, list)) else (command,))
        return [None if _HOLE in word else word for word in words]


    def _commands(code, call, name):
        """(command, folders) for what a call starts. Without `cwd`, any of several folders can be the right one."""
        folder = _argument(call, len(call.args), "cwd")
        if folder:
            places = [(posixpath.join(_ROOT, text),) for text in code.texts(folder)]
        else:
            places = [(_HOLE,) if _spread(call) or code.calls("chdir") else tuple(dict.fromkeys((_ROOT, *code.folders)))]
        commands = code.combined(call.args) if name.endswith("_exec") else code.values(
            _argument(call, 0, "args", "cmd", "command"))
        return [(command, place) for command in commands for place in places]


    def _programs(code):
        """(call, words, kind and name of what starts, folders) for the command lines this code runs, as in needs.command()."""
        for call in code.calls("run", "call", "check_call", "check_output", "Popen", "getoutput", "system", "popen",
                               "create_subprocess_exec", "create_subprocess_shell"):
            name = code.full_name(call.func)
            for command, folders in code.each_time(call, partial(_commands, code, call, name)) if _STARTS.fullmatch(name) else ():
                words = _words(command)
                # needs.command() does not know that a place is a file.
                place = words and words[0] and _inside(words[0])
                kind, what = ("file", words[0]) if place else needs.command(words) or (None, None)
                yield call, words, kind, what, folders


    class _Care:
        """Files that this code makes, changes or removes itself, and files it can do without."""

        def __init__(self, code, programs):
            self.code = code
            self.made, self.tested, self.expected, self.partly, self.passed, self.named = {}, set(), set(), [], {}, {}
            for call, words, _, what, folders in programs:
                self.start(call, words, what, folders)
            started = {call for call, *_ in programs}
            for call in code.of(ast.Call):
                name, owner = pyimports._call_name(call) or "", getattr(call.func, "value", None)
                given = pyimports._arguments(call)
                if name in _TESTS:
                    places = self.places(code.texts(owner, *call.args[:1]))
                    (self.expected if self.is_asserted(call) else self.tested).update(places)
                elif name in _OPENS or name.startswith("open_"):
                    opened, reading = _opened(code, call)
                    if not reading:
                        self.change(call, code.texts(opened))
                elif name.startswith("copy"):
                    self.change(call, code.texts(*given[len(call.args) > 1:]))
                elif name == "replace" and len(call.args) == 2 and code.full_name(call.func) != "os.replace":
                    continue  # of text
                elif call in started or call in code.called or code.full_name(call.func) in code.callables:
                    continue
                elif _READS.fullmatch(name):
                    self.pass_on(call, code.items(*given[1:]) if _CONVERTS.fullmatch(name) else ())
                else:
                    if _CHANGES.fullmatch(name):
                        self.change(call, code.texts(owner, *given))
                    if name in _KEEPS or _TELLS.fullmatch(name) or isinstance(code.parents[call], ast.Raise):
                        continue
                    texts = code.items(*call.args, *(word.value for word in call.keywords if word.arg not in _TOLD))
                    self.pass_on(call, texts)
                    line = " ".join(texts) if needs.runs_commands(name) else ""
                    code.work -= len(line)
                    if needs.is_command(line) and needs.builds(line):
                        self.log(self.passed, call, None)
            for node in code.of(ast.Compare):
                if code.full_name(getattr(node.comparators[0], "func", None)) == "os.listdir":
                    names = code.combined([*node.comparators[0].args[:1], node.left])
                    self.tested.update(self.places([posixpath.join(*map(_plain, parts)) for parts in names]))
            self.optional = code.optional(*_FILE_ERRORS)
            # A folder that holds this file was there before.
            self.own = _with_parents(_inside(code.file))

        def places(self, texts, made=False):
            """Repository paths that texts can lead to. Those with an unknown part go to `partly`."""
            for text in texts:
                # A place can be inside a longer text, such as the address of a database, but not in a sentence.
                before, root, after = text.rpartition(_ROOT)
                if " " in before:
                    continue
                known, hole, rest = (root + after).partition(_HOLE)
                if not hole:
                    yield from self.code.anywhere(known)
                    # Some functions add the suffix.
                    if made and _ROOT in known and "." not in posixpath.basename(known):
                        self.partly.append(((_inside(known) or _HOLE) + ".", ""))
                elif _ROOT in known:
                    self.partly.append((_inside(known) or "", rest.rpartition(_HOLE)[2]))

        def change(self, call, texts):
            words = _ON_FOLDERS.search(pyimports._call_name(call))
            for path in self.places((text for text in texts if words or not _ONE_WORD.fullmatch(text)), True):
                self.log(self.made, call, path)

        def is_asserted(self, call):
            """Does a test fail unless this is true?"""
            outer = self.code.parents[call]
            while isinstance(outer, ast.BoolOp):
                outer = self.code.parents[outer]
            return isinstance(outer, ast.Assert) or pyimports._call_name(outer) in _ASSERTS

        def start(self, call, words, what, folders):
            """A program may create what it is given, and files in the folder it runs in. A build may create anything."""
            line = " ".join(filter(None, words))
            if needs.leaves_files_alone(line):
                return
            more = self.code.items(*(word.value for word in call.keywords if word.arg not in ("args", "cmd", "command")))
            given = [word for word in words if word and word != what]
            self.pass_on(call, given + more)
            # What is relative starts in the folder that the program runs in. Whether it is written is anybody's guess.
            starts = [folder for folder in folders if _HOLE not in folder] or (_ROOT, *self.code.folders)
            copies = words and posixpath.basename(words[0] or "") in _COPIES and not any(re.match("-t|--target", word) for word in given)
            written = [word for word in given if ">" in word or word == words[-1]] if copies else given
            relative = [re.split("[=>]", word)[-1] for word in written if word != words[0] and _ROOT not in word]
            self.pass_on(call, [posixpath.join(start, word) for word in relative if re.search(r"\w", word) for start in starts],
                         self.named)
            if needs.builds(line) and (folders[0] == _ROOT or _HOLE in folders[0]):
                self.log(self.passed, call, None)

        def pass_on(self, call, texts, table=None):
            """Something outside this file got these texts. It may create the places in them, or files in those."""
            for part in (part for text in texts for part in text.split(_ROOT)[1:]):
                # A place can be inside a longer text.
                for end in {part, _AFTER_A_PLACE.split(part, 1)[0]}:
                    path = _inside(_ROOT + end)
                    if path is not None:
                        self.log(self.passed if table is None else table, call, path)

        def log(self, table, call, path):
            """Note that a call has to do with a place. The path None stands for any place."""
            table.setdefault(path, []).append(call)

        def branch(self, node):
            """Where the code starts and ends that runs whenever this node does: a side of a condition, or the function."""
            while not isinstance(node, (*_FUNCTIONS, ast.Module)):
                inner, node = node, self.code.parents[node]
                if isinstance(node, ast.IfExp) and inner is not node.test:
                    return _start(inner), _end(inner)
                if isinstance(node, ast.ExceptHandler) or type(node).__name__ == "match_case":
                    return _start(node.body[0]), _end(node.body[-1])
                if isinstance(node, ast.If) and inner is not node.test:
                    side = node.body if _start(inner) < _end(node.body[-1]) else node.orelse
                    return _start(side[0]), _end(side[-1])
            return ((0, 0), (float("inf"), 0)) if isinstance(node, ast.Module) else (_start(node), _end(node))

        def came_before(self, table, call, places):
            """Does the table have a call for one of these places that may run before this one, or without it?"""
            if not table:
                return False
            others = list(islice((other for place in places for other in table.get(place, ())), _MOST_CALLS + 1))
            start, end = self.branch(call) if others else (None, None)
            return len(others) > _MOST_CALLS or any(
                other.lineno < call.lineno or not start <= _start(other) < end for other in others)

        def file(self, call, paths, text, verb, certain, library):
            """A needs.File, unless the code makes that file itself."""
            places = set().union(*map(_with_parents, paths))
            around = places - self.own
            if not self.own.isdisjoint(paths) or self.came_before(self.made, call, around):
                return []
            # A build, or what runs in a folder, may leave data there, but hardly a script.
            given = paths if verb == "runs" else {None, "", *places}
            certain = certain and around.isdisjoint(self.made) and not any(
                self.came_before(table, call, given) for table in (self.passed, self.named))
            spared = (id(call) in self.optional or not around.isdisjoint(self.tested | self.expected) or len(self.partly) > 50
                      or not _LENIENT.isdisjoint((word.arg, getattr(word.value, "value", "")) for word in call.keywords)
                      or any(path.startswith(start) and path.endswith(end) for path in paths for start, end in self.partly))
            return [needs.File(call.lineno, paths, text, verb, spared, certain, library)]


    def _start(node):
        return node.lineno, node.col_offset


    def _end(node):
        return node.end_lineno, node.end_col_offset


    def _files(code):
        """The files that this code reads or starts and does not make itself, and the modules that it starts."""
        used = list(_reads(code)) if any(word in code.text for word in _ANCHORS) else []
        programs = list(_programs(code))
        if not used and not programs:
            return [], []
        care, modules = _Care(code, programs), []
        used = [(call, paths, None, "reads", certain, library) for call, paths, certain, library in used]
        for call, _, kind, what, folders in programs:
            if kind == "module" and _REFERENCE.fullmatch(what):
                modules.append(needs.Dotted(call.lineno, what, what, id(call) in care.optional, folders[0] == _ROOT, True))
            elif kind == "file" and (_inside(what) or what.endswith(_SCRIPTS)):
                places = [_inside(posixpath.join(folder, what)) for folder in folders]
                used.append((call, tuple(dict.fromkeys(filter(None, places))), what, "runs", bool(places[0]), ""))
        care.tested.update(path for call, paths, *_ in used if id(call) in care.optional for path in paths)
        files = []
        for call, paths, text, verb, certain, library in used:
            if paths and (certain or verb == "reads"):
                shown = text if text and _ROOT not in text else posixpath.relpath(
                    posixpath.join(_ROOT, paths[0]), code.folder)
                files += care.file(call, paths, shown, verb, certain, library)
        return files, modules


    def made(path, text, tree, nodes):
        """Repository paths of files and folders that a file makes, and of those it looks for or hands to something else."""
        if _MARKS.search(path):
            return set(), set()
        try:
            code = _Values(path, text, tree, nodes)
            care = _Care(code, list(_programs(code)))
        except RecursionError:
            return set(), set()
        known = care.own | {"", None}
        return care.made.keys() - known, (care.passed.keys() | care.tested) - known


    def _users(nodes, names):
        """Names of what a file makes with other names: objects, functions that use them and parameters that get them."""
        found, functions = set(names), {node.name: node for node in pyimports.of(nodes, *pyimports._DEFINITIONS)}
        uses = pyimports.of(nodes, ast.Name, ast.Attribute)
        for _ in range(3):
            places = sorted(_start(node) for node in uses if _last_name(node) in found)

            def holds(node):
                i = bisect_left(places, _start(node))
                return i < len(places) and places[i] < _end(node)

            for node in pyimports.of(nodes, ast.Assign, ast.AnnAssign, ast.NamedExpr, ast.withitem):
                found.update(_last_name(name) for target, value in _assignments(node) if holds(value) for name in _stored(target))
            found.update(name for name, node in functions.items() if holds(node))
            for call in pyimports.of(nodes, ast.Call):
                function = functions.get(_last_name(call))
                for inner in getattr(function, "body", ()) if isinstance(function, ast.ClassDef) else ():
                    function = inner if getattr(inner, "name", "") == "__init__" else function
                if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    given = zip([word.arg for word in function.args.args if word.arg not in ("self", "cls")], call.args)
                    found.update(name for name, value in [*given, *((word.arg, word.value) for word in call.keywords)] if holds(value))
        return found - names


    def made_before(path, text, tree, nodes):
        """Returns a function that tells whether the file makes a module, or hands its path to something, before a line loads it."""
        if _MARKS.search(path):
            return lambda line, place: False
        try:
            code = _Values(path, text, tree, nodes)
            care = _Care(code, list(_programs(code)))
        except RecursionError:
            return lambda line, place: False

        def before(line, place):
            imports = [node for node in code.of(ast.Import, ast.ImportFrom, ast.Call) if node.lineno == line]
            return any(care.came_before(table, node, [place]) for table in (care.made, care.passed) for node in imports)
        return before


    class _Unknown(Exception):
        """An expression whose value is not known."""


    _HOST = object()  # the name of the machine, which is none that a file names


    def _unset(code, node, asked):
        """What an expression is where no variable of the environment that it asks for is set. `asked` gets each of these."""
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            return tuple(_unset(code, item, asked) for item in node.elts)
        if isinstance(node, ast.Name):
            found = code.names.get((code.binder(node), node.id), ())
            if len(found) != 1 or not found[0] or found[0][2] or not isinstance(found[0][0], ast.Name):
                raise _Unknown
            return _unset(code, found[0][1], asked)
        if isinstance(node, ast.NamedExpr):
            return _unset(code, node.value, asked)
        if isinstance(node, ast.Subscript) and code.full_name(node.value) == "os.environ":
            asked.append(node)
            return None
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return not _unset(code, node.operand, asked)
        if isinstance(node, ast.BoolOp):
            for value in node.values:
                result = _unset(code, value, asked)
                if bool(result) == isinstance(node.op, ast.Or):
                    break
            return result
        if isinstance(node, ast.Compare):
            left = _unset(code, node.left, asked)
            for op, right in zip(node.ops, node.comparators):
                if isinstance(op, (ast.In, ast.NotIn)) and code.full_name(right) == "os.environ":
                    asked.append(right)
                    result = isinstance(op, ast.NotIn)
                else:
                    right = _unset(code, right, asked)
                    result = _COMPARE[type(op)](left, right)
                    left = right
                if not result:
                    return False
            return True
        if isinstance(node, ast.Call):
            name, method = code.full_name(node.func), getattr(node.func, "attr", "")
            if name in _VARIABLES or code.origin(node.func) in _SETTING_LIBRARIES:
                asked.append(node)
                default = _argument(node, 1, "default")
                return None if default is None else _unset(code, default, asked)
            if name in _HOSTS:
                asked.append(node)
                return _HOST
            if name in _CONVERT and len(node.args) == 1 and not node.keywords:
                return _CONVERT[name](_unset(code, node.args[0], asked))
            if method in _TEXT_CASES and not node.args and not node.keywords:
                value = _unset(code, node.func.value, asked)
                if isinstance(value, str):
                    return getattr(value, method)()
        raise _Unknown


    def _is_switched_off(code, node):
        """Is this on a side of a condition that runs only if a variable of the environment says so?"""
        while node in code.parents:
            inner, node = node, code.parents[node]
            if not isinstance(node, (ast.If, ast.IfExp)) or inner is node.test:
                continue
            chosen = inner is node.body if isinstance(node, ast.IfExp) else any(inner is part for part in node.body)
            asked = []
            try:
                runs = bool(_unset(code, node.test, asked)) == chosen
            except (_Unknown, ArithmeticError, AttributeError, LookupError, TypeError, ValueError):
                continue
            if asked and not runs:
                return True
        return False


    def is_for_some_environments(path, text, tree, nodes, line):
        """Does a settings file load what is on this line only where a variable of the environment says so?"""
        if not _SETTINGS_FILE.fullmatch(path) or _MARKS.search(path):
            return False
        try:
            code = _Values(path, text, tree, nodes)
            return any(_is_switched_off(code, node) for node in code.of(ast.Import, ast.ImportFrom, ast.Call)
                       if node.lineno == line)
        except RecursionError:
            return False


    def takes_templates_from_elsewhere(tree, nodes):
        """Do the template loaders here look in no folder? False if one does, None if there is no loader."""
        called = {pyimports._call_name(call) for call in pyimports.of(nodes, ast.Call)}
        own = {node.name for node in pyimports.of(nodes, ast.ClassDef) if "BaseLoader" in map(_last_name, node.bases)}
        if not called.isdisjoint({*_LOADERS, "PackageLoader"}):
            return False
        return None if called.isdisjoint(_OTHER_LOADERS | own) else True


    def copes(tree, nodes, lines):
        """Do these lines import something that is used where the error for a missing file is handled?

        What this file makes of it is used there if it is called.
        """
        handling = [node for node in pyimports.of(nodes, ast.With, *pyimports._TRY)
                    if "suppress" in [pyimports._call_name(item.context_expr) for item in getattr(node, "items", ())]
                    or not isinstance(node, ast.With)]
        handled = pyimports._guarded(handling, _FILE_ERRORS, True)
        imports = [node for node in pyimports.of(nodes, ast.Import, ast.ImportFrom) if node.lineno in lines]
        names = {alias.asname or alias.name.partition(".")[0] for node in imports for alias in node.names}
        used = pyimports.of(nodes, ast.Name)
        if "*" in names:
            names = {node.id for node in used} - pyimports._bound_names(nodes).keys() - set(dir(builtins))
        if any(id(node) in handled for node in imports) or any(id(node) in handled and node.id in names for node in used):
            return True
        users, own = _users(nodes, names) if handled else set(), {"self", "cls"}
        for call in pyimports.of(nodes, ast.Call):
            owner = _last_name(getattr(call.func, "value", None))
            if id(call) in handled and (owner in users or (_last_name(call) in users and owner in {None, *own})):
                return True
        return False


    def _template_folders(code):
        """Folders in which this file tells a template loader to look."""
        found = []
        for call in code.of(ast.Call):
            name = pyimports._call_name(call)
            given = [word.value for word in call.keywords if word.arg == "template_folder"]
            given += [_argument(call, 0, "searchpath", "directory", "directories")] if name in _LOADERS else []
            found += code.items(*given)
            if name == "PackageLoader":
                folder = _argument(call, 1, "package_path")
                found += [str(code.in_package(package, below)) for package in code.texts(_argument(call, 0, "package_name"))
                          for below in (code.texts(folder) if folder else ["templates"])]
        return tuple(dict.fromkeys(path for text in found for path in code.anywhere(text)))


    def _held(code):
        """Names of templates whose text the code gives itself."""
        tables = [_argument(call, 0, "mapping", "dict") for call in code.calls("DictLoader")]
        named = code.texts(*(_argument(call, 0, "uri") for call in code.calls("put_string")))
        return {_plain(name) for table in tables for value in code.values(table) for name in code.each(value)}.union(named)


    def _templates(code):
        """Templates looked up by name, except those that the code has a text for."""
        named = []
        for call in code.calls(*_RENDERS):
            given = call.args[:2] + [word.value for word in call.keywords if word.arg in ("name", "template")]
            written = [value for value in given if isinstance(value, ast.Constant)]
            named += [(call, call.lineno, value) for value in written or given]
        named += [(call, call.lineno, word.value) for call in code.of(ast.Call) for word in call.keywords
                  if word.arg == "template_name"]
        named += [(node, value.lineno, value) for node in code.of(ast.Assign, ast.AnnAssign)
                  for target, value in _assignments(node) if (_last_name(target) or "").endswith("template_name")]
        found = [(node, line, text) for node, line, value in named for text in code.texts(value)
                 if text.endswith(_TEMPLATES) and not _MARKS.search(text)]
        folders = _template_folders(code) if found else ()
        handled = pyimports._guarded(code.nodes, _TEMPLATE_ERRORS, True) if found else ()
        held = _held(code) if found else ()
        return [needs.Template(line, text, folders, id(node) in handled) for node, line, text in found if text not in held]


    def _imported_texts(code):
        """(call, line, text) for texts given to something that imports them."""
        patches = [call for call in code.calls("patch", "dict", "multiple", "setattr", "delattr")
                   if _PATCHES.fullmatch(code.full_name(call.func)) and _WITHOUT_TARGET.isdisjoint(
                       (word.arg, getattr(word.value, "value", None)) for word in call.keywords)]
        keys = [call for call in code.calls("setdefault", "setenv")
                if _MODULE_SETTINGS.fullmatch(str(getattr(_argument(call, 0), "value", None)))]
        for calls, position, mark in ((code.calls(*_IMPORTERS), 0, ""), (code.calls("include") + patches, 0, "."),
                                      (code.calls("run", "Config"), 0, ":"), (keys, 1, "")):
            for call in calls:
                value = _argument(call, position, "target", "app")
                value = value.elts[0] if isinstance(value, ast.Tuple) and value.elts else value
                yield from ((call, call.lineno, text) for text in code.texts(value) if mark in text)


    def _strings(node):
        """(string, dictionary key it is under) for the strings in nested lists and dictionaries."""
        pending = [(node, None)]
        while pending:
            node, key = pending.pop()
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                yield node, key
            elif isinstance(node, (ast.List, ast.Tuple, ast.Set)):
                pending += [(item, key) for item in node.elts]
            elif isinstance(node, ast.BinOp):
                pending += [(side, key) for side in (node.left, node.right) if not isinstance(side, ast.Constant)]
            elif isinstance(node, ast.Dict):
                pending += [(value, getattr(name, "value", None)) for name, value in zip(node.keys, node.values)
                            if getattr(name, "value", None) != "loggers"]


    def _settings(code):
        """(node, name, value) for the variables, arguments and keys that can be settings."""
        for node in code.of(ast.Assign, ast.AnnAssign, ast.AugAssign):
            for target, value in _assignments(node):
                key = getattr(getattr(target, "slice", None), "value", None)
                yield node, getattr(target, "id", key), value
        for call in code.calls("append", "insert", "extend"):
            yield call, getattr(getattr(call.func, "value", None), "id", None), call.args[-1] if call.args else None
        for call in code.calls("Celery"):
            yield call, "CELERY_INCLUDE", _argument(call, len(call.args), "include")
        for call in code.of(ast.Call):
            yield from ((call, word.arg, word.value) for word in call.keywords)


    def _named_in_settings(code):
        """(node, line, text) for modules, and things in them, that settings name."""
        top, settings, strings = None, _SETTINGS_FILE.fullmatch(code.file), {}
        sphinx = posixpath.basename(code.file) == "conf.py"
        for node, name, value in _settings(code):
            if not isinstance(name, str) or value is None or code.work <= 0:
                continue
            if _MODULE_SETTINGS.fullmatch(name) or (name == "extensions" and sphinx):
                for found in code.values(value):
                    code.work -= 10 * _size(found)
                    for text in filter(None, found if isinstance(found, tuple) else (found,)):
                        yield node, getattr(text, "line", 0) or value.lineno, text
            elif settings and name.isupper() and not isinstance(node, ast.Call) and "MODEL" not in name:
                if value not in strings:
                    strings[value] = list(_strings(value))
                code.work -= len(strings[value])
                for string, key in strings[value]:
                    if _CLASS_PATH.fullmatch(string.value) or (key in _MODULE_KEYS and "." in string.value):
                        top = top or set(pyimports._module_scope(code.tree))
                        if node in top:
                            yield node, string.lineno, string.value


    def _entry_points(code):
        """(call, line, text) for the functions that setup() is told to make commands or plugins of."""
        for call in code.calls("setup"):
            for string, _ in _strings(_argument(call, len(call.args), "entry_points")):
                for i, line in enumerate(string.value.splitlines()):
                    entry = _ENTRY_POINT.fullmatch(line.strip())
                    if entry:
                        yield call, min(string.lineno + i, string.end_lineno), entry.group(1)


    def _labels(code):
        """Strings that look like the name of a module and are not known to be something else."""
        found = [node for node in code.of(ast.Constant) if isinstance(node.value, str) and _LABEL.fullmatch(node.value)
                 and not _FILE_NAME.fullmatch(node.value)]
        if found:
            labels = {node.value for node in code.of(ast.Expr)}
            for call in code.calls(*_LABELLING, "import_module", "__import__"):
                labels.update(pyimports._arguments(call))
            for table in code.of(ast.Dict):
                for key, value in zip(table.keys, table.values):
                    if getattr(key, "value", None) == "loggers":
                        labels.update(ast.walk(value))
            found = [node for node in found if node not in labels]
        return found


    def _dotted_names(code, known):
        """Modules, or things in them, that strings name. `known` are names that are reported already."""
        guarded = pyimports._guarded(code.nodes, pyimports._IMPORT_ERRORS, True) | pyimports._conditional(code.nodes)
        supplied, package = pyimports._stubbed(code.nodes) | code.looked_up, code.folder[len(_ROOT) + 1:].replace("/", ".")
        found = []
        for node, line, text in chain(_imported_texts(code), _named_in_settings(code), _entry_points(code)):
            text = str(text).replace(_PACKAGE, package)
            if _REFERENCE.fullmatch(text):
                name = text.replace(":", ".")
                optional = id(node) in guarded or any((name + ".").startswith(other + ".") for other in supplied)
                found.append(needs.Dotted(line, name, text, optional, runs=pyimports._call_name(node) == "run_module"))
        if _QUOTED_LABEL.search(code.text):
            known = known.union(supplied, (name.name for name in found))
            uncertain = [needs.Dotted(node.lineno, node.value.replace(":", "."), node.value, id(node) in guarded, False)
                         for node in _labels(code)]
            found += [name for name in uncertain if name.name not in known]
        return found


    def collect(path, text, tree, nodes):
        """What a file needs besides its plain imports. `tree` and `nodes` come from pyimports.syntax()."""
        if _MARKS.search(path):
            return needs.Found()
        try:
            code = _Values(path, text, tree, nodes)
            refs, patterns, dynamic = _computed_imports(code)
            files, modules = _files(code)
            modules += _dotted_names(code, {found.name for found in modules} | {ref.module for ref in refs})
            found = [tuple(sorted(dict.fromkeys(part), key=lambda need: need.line))
                     for part in (refs, files, modules, _templates(code), patterns)]
            roots, last_roots = _path_folders(code)
            found = needs.Found(*found, roots, dynamic, last_roots)
            # After too much work, part of what makes a need optional is not known.
            return found if code.work > 0 else needs.Found()
        except RecursionError:
            return needs.Found()

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
pyrefs = _load_pyrefs()
def _load_pymembers():
    """Members and signatures that a Python module defines, and those it uses of other modules.

    Nothing is executed. An answer is given only when the text leaves no doubt: what a decorator, a
    metaclass, an unknown base or a second binding could change is unknown.
    """
    import abc
    import ast
    import builtins
    from typing import NamedTuple



    _ERRORS = pyimports._ATTRIBUTE_ERRORS | {"TypeError"}
    _FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
    _MOST = 12  # nested expressions, bases of a class or definitions of a name that are looked at
    _MOST_STARS = 1000  # star imports that are followed for one name
    _LOOSE = {"typing", "collections.abc"}  # what an annotation with one of their names says may hold for any class
    _SAME_MODULE = {"typing_extensions": "typing", "django.db.models.enums": "django.db.models"}
    _KEEPS_SIGNATURE = {"builtins.staticmethod", "builtins.classmethod", "abc.abstractmethod", "typing.override",
                        "typing.final", "functools.lru_cache", "functools.cache", "contextlib.contextmanager",
                        "contextlib.asynccontextmanager"}
    _ATTRS = {package + "." + name for package in ("attr", "attrs")
              for name in ("s", "attrs", "define", "frozen", "mutable", "dataclass")}
    _KEEPS_CLASS = _ATTRS | {"dataclasses.dataclass", "functools.total_ordering", "typing.final",
                             "typing.runtime_checkable", "enum.unique"}
    _METACLASSES = {"abc.ABCMeta", "enum.EnumMeta", "enum.EnumType"}
    # Classes outside the repository that many projects build on, with what they give their subclasses.
    _ADDS_NOTHING = {"builtins.object", "abc.ABC", "typing.Generic"}
    _ENUM = {"name", "value"}
    _CHOICES = _ENUM | {"label", "choices", "labels", "values", "names"}
    _KNOWN = {"typing.Protocol": set(), "typing.TypedDict": set(dir(dict)),
              "typing.NamedTuple": {"_asdict", "_field_defaults", "_fields", "_make", "_replace"} | set(dir(tuple)),
              "enum.Enum": _ENUM, "enum.Flag": _ENUM, "enum.IntEnum": _ENUM | set(dir(int)),
              "enum.IntFlag": _ENUM | set(dir(int)), "enum.StrEnum": _ENUM | set(dir(str)),
              "django.db.models.TextChoices": _CHOICES | set(dir(str)),
              "django.db.models.IntegerChoices": _CHOICES | set(dir(int))}


    class Given(NamedTuple):
        """The arguments of a call. The two flags say whether *x and **x are passed."""
        count: int
        keywords: tuple
        more_positional: bool
        more_keywords: bool
        instance: bool = False  # called on an instance, not on the class itself


    class Signature(NamedTuple):
        """The parameters of a function. `receiver` is "self" or "cls" if a method fills the first one."""
        positional: tuple
        keyword: frozenset
        required: tuple
        more_positional: bool = False
        more_keywords: bool = False
        receiver: str = ""


    class Field(NamedTuple):
        """A field of a dataclass or a NamedTuple class. `init` says whether it is an argument."""
        name: str
        required: bool = True
        keyword_only: bool = False
        init: bool = True


    class Class(NamedTuple):
        members: dict        # {name: [Signature, or None for anything but a plain method, ...]}
        doubtful: frozenset  # names that the module sets on objects of unknown type
        bases: tuple         # (level, module, name), level None for a class of the same module, None if it has no name
        open: bool           # it may have other members
        generated: str       # what writes the constructor: "dataclass", "tuple", "unknown", or "" for nothing
        fields: tuple


    class Members(NamedTuple):
        classes: dict    # {name: Class, or None if it is defined twice}, with "Outer.Inner" for a class inside another one
        functions: dict  # {name: [Signature or None, ...]}
        origins: dict    # {name: (level, module, original name), or None for any other binding}
        uses: tuple = ()
        stars: tuple = ()  # (level, module) of each `from module import *`
        shared: dict = {}  # {member: imported classes whose objects may get it here}, with None for any member or class

        @property
        def own(self):
            """Names that the module defines rather than imports."""
            return {*self.classes, *self.functions}

        def binds(self, name):
            return name in self.classes or name in self.functions or name in self.origins


    def _mismatch(signature, given):
        """Why Python rejects a call, "" if it accepts it, None if that depends on *x or **x."""
        filled = 1 if signature.receiver else 0
        positional, count = signature.positional, given.count + filled
        by_position = set(positional[:count])
        if count > len(positional) and not signature.more_positional:
            takes = len(positional) - filled
            return f"takes {takes} positional argument{'' if takes == 1 else 's'}, not {given.count}"
        for name in given.keywords:
            if name not in signature.keyword:
                if not signature.more_keywords:
                    return f"does not take {name!r}"
            elif name in by_position:
                return f"gets {name!r} twice"
        by_keyword = signature.keyword.intersection(given.keywords)
        missing = [name for name in signature.required if name not in by_position and name not in by_keyword]
        for name in missing:
            if not (given.more_positional and name in positional or given.more_keywords and name in signature.keyword):
                return f"needs {name!r}"
        # What *x and **x hold may still collide with the arguments that are written out.
        reached = signature.keyword.intersection(positional if given.more_positional else by_position)
        if missing or given.more_positional and not (signature.more_positional and reached.isdisjoint(by_keyword)):
            return None
        if given.more_keywords and (given.keywords or reached or not signature.more_keywords):
            return None
        return ""


    def _problem(signatures, given):
        """The same for something that is defined once or more. Any of the definitions may be the one in use."""
        found = []
        for signature in signatures:
            known = signature and (signature.positional or not signature.receiver) and len(signature.keyword) < 500
            on_class = known and signature.receiver == "self" and not given.instance
            found.append(_mismatch(signature, given) if known and not on_class else None)
        return "" if "" in found else None if None in found else found[-1]


    def _signature(arguments, receiver):
        positional = [argument.arg for argument in arguments.posonlyargs + arguments.args]
        required = positional[:len(positional) - len(arguments.defaults)]
        required += [argument.arg for argument, default in zip(arguments.kwonlyargs, arguments.kw_defaults)
                     if default is None]
        keyword = frozenset(argument.arg for argument in arguments.args + arguments.kwonlyargs)
        return Signature(tuple(positional), keyword, tuple(required), arguments.vararg is not None,
                         arguments.kwarg is not None, receiver)


    def _given(call, instance):
        positional = [argument for argument in call.args if not isinstance(argument, ast.Starred)]
        keywords = [keyword.arg for keyword in call.keywords if keyword.arg]
        return Given(len(positional), tuple(keywords), len(positional) < len(call.args),
                     len(keywords) < len(call.keywords), instance)


    def _flags(call, names):
        """The keywords of a call with the value of constants. None if one of `names` is not True or False."""
        flags = {}
        for keyword in getattr(call, "keywords", ()):
            value = getattr(keyword.value, "value", None)
            if keyword.arg is None or keyword.arg in names and not isinstance(value, bool):
                return None
            flags[keyword.arg] = value
        return flags


    def _guarded(nodes):
        """Ids of nodes whose failure is handled, also in a function that a test expects to fail.

        Outer blocks come first, so that nested ones are not read again.
        """
        found = set()
        for node in pyimports.of(nodes, ast.With, *pyimports._TRY):
            if id(node) not in found:
                found |= pyimports._guarded([node], _ERRORS)
        handed = []
        for call in pyimports.of(nodes, ast.Call):
            arguments = pyimports._arguments(call) if pyimports._call_name(call) in pyimports._EXPECTS_FAILURE else ()
            if pyimports._named(arguments, _ERRORS):
                handed += arguments
        names = {getattr(argument, "attr", getattr(argument, "id", None)) for argument in handed}
        functions = [node for node in pyimports.of(nodes, *_FUNCTIONS) if node.name in names]
        for node in functions + [argument for argument in handed if isinstance(argument, ast.Lambda)]:
            if id(node) not in found:
                found.update(map(id, ast.walk(node)))
        return found


    def _extended(nodes):
        """Ids of expressions that get new keys, as in x[key] = value or x.update(other)."""
        changed = [node.value for node in pyimports.of(nodes, ast.Subscript) if isinstance(node.ctx, ast.Store)]
        changed += [call.func.value for call in pyimports.of(nodes, ast.Call)
                    if isinstance(call.func, ast.Attribute) and call.func.attr in ("update", "setdefault", "__setitem__")]
        return set(map(id, changed))


    def _once(find):
        """Work out the result of a method once. It is None for a question that leads back to itself."""
        def found(self, *arguments):
            key = find, arguments
            if key not in self.known:
                self.known[key] = None
                self.known[key] = find(self, *arguments)
            return self.known[key]
        return found


    def _is_none(value):
        return isinstance(value, ast.Constant) and value.value is None


    def _text(node):
        return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


    def _strings(node):
        """The strings in a literal, or the keys of a dictionary. None stands for a part that is computed."""
        if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            return [_text(part) for part in node.elts]
        return [_text(part) for part in node.keys] if isinstance(node, ast.Dict) else [_text(node)]


    def _unquoted(annotation):
        """An annotation, also when it is written as a string."""
        text = _text(annotation)
        found = pyimports.syntax(text.strip()) if text and len(text) < 200 else None
        body = found[0].body if found else []
        return getattr(body[0], "value", None) if len(body) == 1 else None if text else annotation


    class _Thing(NamedTuple):
        """Something imported, or an instance of it. An empty name stands for the module itself."""
        level: int
        module: str
        name: str
        instance: bool = False


    class _Self(NamedTuple):
        """The object that a method of a class works on. `above` is set for super()."""
        scope: object
        instance: bool
        above: bool = False


    class _Own(NamedTuple):
        """An instance of a class of this module, other than self."""
        scope: object


    class _Annotation(NamedTuple):
        node: object


    class _Scope:
        """What the names in the body of a module, a function or a class are bound to."""

        def __init__(self, around=None, node=None):
            self.around = around
            self.outer = around.outer if around and around.node else around  # a class body is not searched from inside
            self.node = node         # the statement, if this is the body of a class
            self.title = ""          # its name after those of the classes around it, unless it is in a function
            self.receiver = None     # the _Self of a method
            self.bindings = {}       # {name: [(value, scope of the value), ...]}
            self.assigned = {}       # the same for what is set on self, cls or the class
            self.open = False        # may the class get members in another way?

        def bind(self, name, value=None, scope=None):
            self.bindings.setdefault(name, []).append((value, scope or self))

        def holder(self, name):
            scope = self
            while scope and name not in scope.bindings:
                scope = scope.outer
            return scope


    def _can_be_a_class(thing):
        return isinstance(thing, _Thing) and thing.name and not thing.instance


    def _instance(thing):
        """What a call gives or an annotation stands for, or None if `thing` is not certain to be a class."""
        if isinstance(thing, _Scope):
            return _Own(thing)
        if isinstance(thing, _Self):
            return None if thing.instance or thing.above else _Own(thing.scope)
        return thing._replace(instance=True) if _can_be_a_class(thing) else None


    class _Walk:
        """The bindings, attributes and calls of a module, each with the scope it belongs to."""

        def __init__(self, tree, nodes):
            self.module = _Scope()
            self.classes, self.stars = [], []
            self.stores, self.reads, self.calls = [], [], []
            self.imported = set()  # full names of imported modules and the packages around them
            self.values = {}       # {id(target): what it is set to}
            for node in pyimports.of(nodes, ast.Assign, ast.AnnAssign, ast.NamedExpr):
                value = _Annotation(node.annotation) if isinstance(node, ast.AnnAssign) else node.value
                for target in getattr(node, "targets", None) or [node.target]:
                    self.values[id(target)] = value
            self.pending = [(tree.body, self.module)]
            for body, scope in self.pending:
                waiting = list(body)
                for node in waiting:
                    visit = _VISITS.get(type(node))
                    waiting.extend(visit(self, node, scope) if visit else ast.iter_child_nodes(node))

        def visit_Name(self, node, scope):
            if not isinstance(node.ctx, ast.Load):
                scope.bind(node.id, self.values.get(id(node)))
            return ()

        def visit_Attribute(self, node, scope):
            (self.reads if isinstance(node.ctx, ast.Load) else self.stores).append((node, scope))
            return (node.value,)

        def visit_Call(self, node, scope):
            self.calls.append((node, scope))
            function = node.func.value if isinstance(node.func, ast.Attribute) else node.func
            return [function, *pyimports._arguments(node)]

        def visit_FunctionDef(self, node, scope):
            scope.bind(node.name, node)
            inner = _Scope(scope)
            positional = node.args.posonlyargs + node.args.args
            for argument in positional + node.args.kwonlyargs:
                inner.bind(argument.arg, argument.annotation and _Annotation(argument.annotation), scope)
            for argument in filter(None, (node.args.vararg, node.args.kwarg)):
                inner.bind(argument.arg)
            decorators = set(map(pyimports._dotted, node.decorator_list))
            if scope.node and positional and "staticmethod" not in decorators:
                first = positional[0].arg
                on_class = first == "cls" or "classmethod" in decorators or node.name in ("__new__", "__init_subclass__")
                inner.receiver = _Self(scope, not on_class)
                inner.bindings[first] = [(inner.receiver, scope)]
            self.pending.append((node.body, inner))
            return [*node.decorator_list, *node.args.defaults, *filter(None, node.args.kw_defaults)]

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_ClassDef(self, node, scope):
            inner = _Scope(scope, node)
            if scope.title or scope is self.module:
                inner.title = (scope.title and scope.title + ".") + node.name
            self.classes.append(inner)
            scope.bind(node.name, inner)
            self.pending.append((node.body, inner))
            return [*node.decorator_list, *node.bases, *[keyword.value for keyword in node.keywords]]

        def visit_ExceptHandler(self, node, scope):
            """Nodes that hold the name they bind as text."""
            name = getattr(node, "name", None) or getattr(node, "arg", None) or getattr(node, "rest", None)
            if name:
                scope.bind(name)
            return ast.iter_child_nodes(node)

        visit_arg = visit_MatchAs = visit_MatchStar = visit_MatchMapping = visit_ExceptHandler

        def visit_Global(self, node, scope):
            """The names may be set here for any scope around this one."""
            while scope:
                for name in node.names:
                    scope.bind(name)
                scope = scope.outer
            return ()

        visit_Nonlocal = visit_Global

        def visit_Import(self, node, scope):
            for alias in node.names:
                parts = alias.name.split(".")
                module = alias.name if alias.asname else parts[0]
                scope.bind(alias.asname or parts[0], _Thing(0, _SAME_MODULE.get(module, module), ""))
                self.imported.update(".".join(parts[:end]) for end in range(1, min(len(parts), _MOST) + 1))
            return ()

        def visit_ImportFrom(self, node, scope):
            module = _SAME_MODULE.get(node.module, node.module or "")
            for alias in node.names:
                if alias.name == "*":
                    self.stars.append((node.level, module))
                else:
                    scope.bind(alias.asname or alias.name, _Thing(node.level, module, alias.name))
            return ()


    _VISITS = {getattr(ast, name[6:]): visit for name, visit in vars(_Walk).items()
               if name.startswith("visit_") and hasattr(ast, name[6:])}


    class _Reader(_Walk):
        """What the names of a module stand for, what its classes have and what it uses of other modules."""

        def __init__(self, tree, nodes):
            super().__init__(tree, nodes)
            self.known = {}
            self.guarded = _guarded(nodes)
            self.tested = set()    # members that hasattr or getattr asks for
            self.supplied = set()  # members of classes that derive from a class of this module
            self.foreign = set()   # members set on something other than self or a class of this module, or of unclear type
            self.filled = set()    # imported things that get members under any name, None for an object that is not known
            self.filling = []      # (expression, scope, is it changed right there?) for objects whose __dict__ is used
            extended = _extended(nodes)
            for node, scope in self.stores:
                self.set_member(node.value, scope, node.attr, self.values.get(id(node)))
            for node, scope in self.reads:
                if node.attr == "__dict__":
                    self.filling.append((node.value, scope, id(node) in extended))
            for call, scope in self.calls:
                self.inspect(call, scope, id(call) in extended)
            self.foreign = frozenset(self.foreign)
            self.known = {}  # What was worked out so far did not know all assignments.
            for node, scope, changed in self.filling:
                self.fill(self.thing(node, scope), changed)

        # What the code sets

        def behind(self, node, scope):
            """The class of this module that self, cls or its own name stands for."""
            thing = self.thing(node, scope)
            return thing.scope if isinstance(thing, _Self) else thing if isinstance(thing, _Scope) else None

        def set_member(self, node, scope, name, value=None):
            """Note that a member of an object is set. Without a name it may be any of them."""
            owner = self.behind(node, scope)
            if name in (None, "__dict__", "__class__"):
                self.filling.append((node, scope, True))
            elif owner:
                owner.assigned.setdefault(name, []).append((value, scope))
            else:
                self.foreign.add(name)

        def fill(self, thing, changed):
            """Note that an object may have any member. For a class of this module it is enough that __dict__ is used."""
            owner = thing if isinstance(thing, _Scope) else getattr(thing, "scope", None)
            if owner:
                owner.open = True
            elif changed:
                self.filled.add(thing and thing[:3])
                if thing and thing.name and (not thing.name[:1].isupper() or thing.module in _LOOSE):
                    self.filled.add(None)  # A function or an object, which may give or be an object of a class here.

        def inspect(self, call, scope, changed):
            """Calls that test or set members by name."""
            name, count = pyimports._call_name(call), len(call.args)
            if name in ("hasattr", "getattr") and count > 1:
                self.tested.add(_text(call.args[1]))
            elif name == "isinstance" and count:
                # It may be used as something more special than it is annotated with.
                tested = call.args[0]
                holder = isinstance(tested, ast.Name) and scope.holder(tested.id)
                if holder:
                    holder.bind(tested.id)
                elif isinstance(tested, ast.Attribute):
                    self.foreign.add(tested.attr)
            elif name == "vars" and count:
                self.filling.append((call.args[0], scope, changed))
            elif name in ("setattr", "__setattr__") and count:
                target = call.args[0] if name == "setattr" or count > 2 else getattr(call.func, "value", None)
                self.set_member(target, scope, _text(call.args[-2:][0]))
            elif name in pyimports._DYNAMIC_NAMES and scope.node:
                scope.open = True
            elif scope is self.module and not hasattr(builtins, name or ""):
                # A function that is given a class may add to it.
                self.filling.extend((argument, scope, False) for argument in call.args if self.behind(argument, scope))

        # What an expression is

        def thing(self, node, scope, depth=0):
            """The _Thing, _Self or class scope that an expression gives, or None if that is not certain."""
            if depth > _MOST:
                return None
            if isinstance(node, ast.Name):
                return self.named(node.id, scope)
            if isinstance(node, ast.Attribute):
                return self.attribute_of(self.thing(node.value, scope, depth + 1), node.attr)
            if isinstance(node, ast.Call):
                return self.result(node, scope, depth + 1)
            if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
                return self.either(node.values, scope, depth + 1)
            if isinstance(node, ast.IfExp):
                return self.either((node.body, node.orelse), scope, depth + 1)
            return None

        def named(self, name, scope):
            holder = scope.holder(name)
            if holder:
                return self.bound(holder, name)
            return _Thing(0, "builtins", name) if hasattr(builtins, name) and not self.stars else None

        @_once
        def bound(self, scope, name):
            return self.agreed(scope.bindings[name])

        def agreed(self, bindings):
            """The one thing that all bindings give. None has no members, so it does not count."""
            things = [self.meaning(value, scope) for value, scope in bindings if not _is_none(value)]
            return things[0] if things and all(thing == things[0] for thing in things) else None

        def meaning(self, value, scope):
            if isinstance(value, _Annotation):
                return self.instance_of(value.node, scope)
            if isinstance(value, ast.expr):
                return self.thing(value, scope)
            return value if isinstance(value, (_Thing, _Self, _Scope)) else None

        def attribute_of(self, thing, name):
            if isinstance(thing, _Self):
                return None if thing.above else self.held(thing.scope, name)
            if isinstance(thing, _Scope):
                return self.inner(thing, name)
            if not isinstance(thing, _Thing) or thing.instance:
                return None
            if not thing.name and thing.module + "." + name in self.imported:
                return thing._replace(module=thing.module + "." + name)
            return _Thing(thing.level, ".".join(filter(None, (thing.module, thing.name))), name)

        @_once
        def held(self, scope, name):
            """What self.name is: as annotated in the class body, or else as assigned in the methods."""
            inside = scope.bindings.get(name, [])
            typed = [binding for binding in inside if isinstance(binding[0], _Annotation)]
            if name in self.foreign or not typed and not all(_is_none(value) for value, _ in inside):
                return None
            return self.agreed(typed or scope.assigned.get(name, []))

        @_once
        def inner(self, scope, name):
            """The class of this name in the body of another one, or None if something may replace it."""
            values = scope.bindings.get(name, ())
            found = values[0][0] if len(values) == 1 and name not in scope.assigned and name not in self.foreign else None
            return found if isinstance(found, _Scope) and self.makers(scope) is not None else None

        def result(self, call, scope, depth):
            """What a call gives, if it makes an instance or is super()."""
            if isinstance(call.func, ast.Name) and call.func.id == "super":
                while scope and not scope.receiver:
                    scope = scope.outer
                found = scope and (not call.args or pyimports._dotted(call.args[0]) == scope.receiver.scope.node.name)
                return scope.receiver._replace(above=True) if found else None
            return _instance(self.thing(call.func, scope, depth))

        def either(self, nodes, scope, depth):
            """An instance, if all of them give the same. In `x or Client()` the call tells what x has to be."""
            nodes = [node for node in nodes if not _is_none(node)]
            called = any(isinstance(node, ast.Call) for node in nodes)
            things = [self.thing(node, scope, depth) for node in nodes]
            things = [thing for node, thing in zip(nodes, things)
                      if thing or not called or not isinstance(node, (ast.Name, ast.Attribute))]
            same = things and isinstance(things[0], _Thing) and all(thing == things[0] for thing in things)
            return things[0] if same and things[0].instance else None

        def instance_of(self, annotation, scope):
            """An instance of the class that an annotation names, also when it may be None."""
            for _ in range(_MOST):
                annotation = _unquoted(annotation)
                parts = []
                if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
                    parts = [annotation.left, annotation.right]
                elif isinstance(annotation, ast.Subscript):
                    wrapper = (pyimports._dotted(annotation.value) or "").rpartition(".")[2]
                    inner = getattr(annotation.slice, "elts", [annotation.slice])
                    if wrapper in ("Annotated", "Optional", "Union", "Final", "ClassVar"):
                        parts = inner[:1] if wrapper == "Annotated" else inner
                    elif self.outside(annotation.value, scope).partition(".")[0] not in ("typing", "builtins"):
                        return _instance(self.thing(annotation.value, scope))
                elif isinstance(annotation, (ast.Name, ast.Attribute)):
                    return _instance(self.thing(annotation, scope))
                parts = [part for part in parts if not _is_none(part)]
                if len(parts) != 1:
                    return None
                annotation = parts[0]
            return None

        def outside(self, node, scope):
            """The full name of a builtin or an absolute import, such as "functools.cache"."""
            thing = self.thing(node.func if isinstance(node, ast.Call) else node, scope)
            absolute = isinstance(thing, _Thing) and not thing.level and not thing.instance
            return thing.module + "." + thing.name if absolute else ""

        # Definitions

        def members(self):
            classes, functions, origins = {}, {}, {}
            for name, bindings in self.module.bindings.items():
                values = [value for value, _ in bindings if not _is_none(value)]
                if any(isinstance(value, _Scope) for value in values):
                    classes[name] = self.describe(values[0]) if len(values) == 1 else None
                elif any(isinstance(value, _FUNCTIONS) for value in values):
                    functions[name] = self.signatures(values, self.module)
                else:
                    thing = self.bound(self.module, name)
                    origins[name] = thing[:3] if isinstance(thing, _Thing) and not thing.instance else None
            for scope in self.classes:
                if scope.title and scope.around.node and self.inner(scope.around, scope.node.name):
                    classes[scope.title] = self.describe(scope)
            shared = self.shared()
            return Members(classes, functions, origins, self.uses(shared), tuple(dict.fromkeys(self.stars)), shared)

        def signatures(self, values, scope):
            """A Signature for each definition of a function, None for what may not be a plain function."""
            if len(values) > _MOST or not all(isinstance(value, _FUNCTIONS) for value in values):
                return [None]
            found = []
            for node in values:
                decorators = {self.outside(decorator, scope) for decorator in node.decorator_list}
                receiver = "self" if scope.node and "builtins.staticmethod" not in decorators else ""
                if receiver and "builtins.classmethod" in decorators:
                    receiver = "cls"
                if "typing.overload" not in decorators:
                    found.append(_signature(node.args, receiver) if decorators <= _KEEPS_SIGNATURE else None)
            return found or [None]

        @_once
        def bases(self, scope):
            """Each base as the scope of a class here or an imported _Thing, None if it cannot be named."""
            found = []
            for node in scope.node.bases:
                if isinstance(node, ast.Subscript):
                    # Base[int] is the class itself, but typing.Dict[str, int] is not typing.Dict.
                    origin = self.outside(node.value, scope.around)
                    typed = origin.startswith("typing.") and origin not in ("typing.Generic", "typing.Protocol")
                    node = None if typed else node.value
                thing = self.thing(node, scope.around)
                found.append(thing if isinstance(thing, _Scope) or _can_be_a_class(thing) else None)
            return found

        @_once
        def roots(self, scope):
            """The imported classes that a class derives from, also through others of this module. None is an unknown one."""
            found, waiting = set(), [scope]
            for scope in waiting:
                bases = self.bases(scope) or ()
                if len(bases) > _MOST or len(waiting) + len(found) > _MOST:
                    return {None}
                found.update(base and base[:3] for base in bases if not isinstance(base, _Scope))
                waiting.extend(base for base in bases if isinstance(base, _Scope) and base not in waiting)
            return found

        @_once
        def makers(self, scope):
            """{full name: decorator} for a class, or None if its members may not be those that the text shows."""
            found = {self.outside(decorator, scope.around): decorator for decorator in scope.node.decorator_list}
            metaclasses = {self.outside(keyword.value, scope.around) for keyword in scope.node.keywords
                           if keyword.arg in ("metaclass", None)}
            plain = found.keys() <= _KEEPS_CLASS and metaclasses <= _METACLASSES and "__getattribute__" not in scope.bindings
            return found if plain else None

        @_once
        def describe(self, scope):
            """The Class that a class statement defines."""
            bindings, makers = scope.bindings, self.makers(scope)
            members = {name: [None] if makers is None else self.signatures([value for value, _ in values], scope)
                       for name, values in bindings.items()}
            slots = [name for value, _ in bindings.get("__slots__", ()) for name in _strings(value)]
            for name in filter(None, [*slots, *scope.assigned]):
                members[name] = [*members.get(name, ()), None]
            bases = tuple(base[:3] if isinstance(base, _Thing) else (None, "", base.title) if base and base.title else None
                          for base in self.bases(scope))
            unlisted = (scope.open or makers is None or None in self.filled or None in slots or "__getattr__" in members
                        or len(bases) > _MOST)
            written = ("unknown", ()) if makers is None else self.constructor(scope, makers, bases)
            return Class(members, self.foreign, bases, unlisted, *written)

        def constructor(self, scope, makers, bases):
            """What writes the constructor of a class, and the fields it takes them from."""
            decorator, flags = makers.get("dataclasses.dataclass"), {}
            if not _ATTRS.isdisjoint(makers):
                return "unknown", ()
            if decorator:
                flags = _flags(decorator, ("init", "kw_only"))
            elif (0, "typing", "NamedTuple") not in bases:
                return "", ()
            statements = [statement for statement in scope.node.body
                          if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name)]
            annotated = [name for name, values in scope.bindings.items() for value, _ in values
                         if isinstance(value, _Annotation) and len(values) == 1 and not name.startswith("__")]
            if flags is None or [statement.target.id for statement in statements] != annotated:
                return "unknown", ()
            if not decorator:
                return "tuple", tuple(Field(statement.target.id, statement.value is None) for statement in statements)
            fields, keyword_only = [], flags.get("kw_only", False)
            for statement in statements:
                annotation = _unquoted(statement.annotation)
                kind = self.outside(annotation.value if isinstance(annotation, ast.Subscript) else annotation, scope)
                if kind == "dataclasses.KW_ONLY":
                    keyword_only = True
                elif kind == "typing.ClassVar":
                    fields.append(Field(statement.target.id, False, init=False))
                else:
                    fields.append(self.field(statement.target.id, statement.value, keyword_only, scope))
            if None in fields:
                return "unknown", ()
            return "dataclass" if flags.get("init", True) else "", tuple(fields)

        def field(self, name, value, keyword_only, scope):
            """A field of a dataclass, or None if its value may be a field(...) that cannot be read."""
            if not isinstance(value, ast.Call):
                return Field(name, value is None, keyword_only)
            maker = self.outside(value, scope)
            if maker == "dataclasses.field":
                flags = _flags(value, ("init", "kw_only"))
                return None if flags is None else Field(name, flags.keys().isdisjoint(("default", "default_factory")),
                                                        flags.get("kw_only", keyword_only), flags.get("init", True))
            # A function of the project may return a field(...). A class or a standard function does not.
            package = maker.partition(".")[0]
            ordinary = (package == "builtins" or package and pyimports._standard(package)
                        or (pyimports._call_name(value) or "")[:1].isupper())
            return Field(name, False, keyword_only) if ordinary else None

        # Uses

        def shared(self):
            """Members.shared. What a class here sets on self, an object annotated with one of its bases may have as well."""
            found = {None: {thing for thing in self.filled if thing and thing[2]}}
            for scope in self.classes:
                for name in scope.assigned:
                    found.setdefault(name, set()).update(self.roots(scope))
            return {name: owners if len(owners) <= _MOST else {None} for name, owners in found.items() if owners}

        def uses(self, shared):
            """Each use once, at its first line. One that nothing guards comes before one that is guarded."""
            for scope in self.classes:
                if any(isinstance(base, _Scope) for base in self.bases(scope)):
                    self.supplied.update(scope.bindings, scope.assigned)
            best = {}
            for node, scope in self.reads + self.calls:
                name = getattr(getattr(node, "func", node), "attr", "")
                owners = shared.get(name, set())
                found = None if name in self.foreign or None in owners else self.use(node, scope)
                if found and owners.isdisjoint(found[0]) and self.filled.isdisjoint(found[0]):
                    rank = id(node) in self.guarded or name in self.tested, node.lineno
                    best[found] = min(best.get(found, rank), rank)
            uses = [needs.Use(line, *found, optional) for found, (optional, line) in best.items()]
            return tuple(sorted(uses, key=lambda use: use.line))

        def use(self, node, scope):
            """(owners, member, given) for an attribute or a call, or None if it is not certain to be imported."""
            call = node if isinstance(node, ast.Call) else None
            target = call.func if call else node
            receiver, member = (target.value, target.attr) if isinstance(target, ast.Attribute) else (target, "")
            thing = self.thing(receiver, scope)
            if isinstance(thing, _Self):
                owners = member and self.inherited(thing, member)
            elif not isinstance(thing, _Thing):
                return None
            elif thing.name:
                owners = (member or not thing.instance) and (thing[:3],)
            else:
                # A plain read of a name in a module is an import like any other, which pyimports lists.
                owners = call and member and thing[:3] not in self.filled and ((thing.level, thing.module, member),)
                member = ""
            if not owners or member.startswith("__") or all(module == "builtins" for _, module, _ in owners):
                return None
            return owners, member, call and _given(call, thing.instance)

        def inherited(self, receiver, member):
            """The imported bases that have to supply self.member, or None if something else may."""
            if member in self.supplied and not receiver.above:
                return None
            owners, seen, waiting = [], [], [receiver.scope]
            while waiting:
                base = waiting.pop()
                if isinstance(base, _Thing):
                    owners.append(base[:3])
                    continue
                found = base and self.describe(base)
                if not found or found.open or base in seen or len(seen) > _MOST:
                    return None
                if member in found.members and (seen or not receiver.above):
                    return None
                seen.append(base)
                waiting.extend(reversed(self.bases(base)))
            return tuple(owners)


    def collect(tree, nodes):
        """What a module defines for others, and what it uses of theirs."""
        try:
            return _Reader(tree, nodes).members()
        except RecursionError:
            return Members({}, {}, {})


    def _known(name):
        """What a well-known class outside the repository gives its subclasses, or None for any other class."""
        kind = getattr(builtins, name.partition("builtins.")[2], None)
        return set(dir(kind)) if isinstance(kind, type) else _KNOWN.get(name)


    def _takes_arguments(name):
        """Does this outside class handle the arguments of a call itself, whatever __init__ says?"""
        kind = getattr(builtins, name.partition("builtins.")[2], None)
        return kind.__init__ is object.__init__ if kind else name != "typing.Protocol"


    def _lacks(member):
        return f"has no {member!r}"


    def _merged(orders):
        """The method resolution order that follows from those of the bases.

        None stands for an unknown class. It also says that the classes after it may come in another order.
        """
        if len(orders) == 1:
            return orders[0]
        places = [place for order in orders for place in order]
        found = list(dict.fromkeys(reversed(places)))[::-1]
        rank = {place: index for index, place in enumerate(found)}
        chains = [*orders, [order[0] for order in orders if order]]
        agree = all(rank[before] < rank[after] for chain in chains for before, after in zip(chain, chain[1:]))
        return found if agree and None not in rank else [*places[:1], None, *places[1:]]


    class Lookup:
        """Whether uses work in one version of the repository.

        `read(path)` gives the Members of a module and `target(importer, level, module)` the path that an import
        loads, or None. A place is (path, name), with "" for the module itself, or ("", full name) for something
        outside the repository.
        """

        def __init__(self, read, target):
            self.read = read
            self.target = target
            self.known = {}

        def answer(self, importer, use):
            """(path, "") if the use works, (path, problem) if it cannot, (path or None, None) if that is not known."""
            try:
                places, member = [self.follow(importer, *owner) for owner in use.owners], use.member
                if len(places) == 1 and places[0] and not places[0][1]:
                    # The owner is a module, so the member is one of its names.
                    places, member = [self.defined(places[0][0], member)], ""
                if member:
                    order = _merged([self.order(place) for place in places])
                    path, problem = self.member(order, member, use.given)
                    unsure = problem == _lacks(member) and self.may_get(importer, places, order, member)
                    return path, None if unsure else problem
                if not places[0] or not places[0][0]:
                    return None, None
                return self.call(places[0], use.given) if use.given else (places[0][0], "")
            except RecursionError:
                return None, None

        # Places

        def follow(self, importer, level, module, name):
            """The place of what an import names, False if there is no such name, None if that is not known."""
            if level is None:
                return self.defined(importer, name)
            path = self.target(importer, level, module)
            if path and (not name or path != importer):
                return self.defined(path, name) if name else (path, "")
            # A namespace package, or a package that imports one of its own modules.
            inner = self.target(importer, level, ".".join(filter(None, (module, name))))
            if inner:
                return inner, ""
            outer = self.outer(importer, level, module)
            if outer:
                return self.nested(outer, name)
            return None if path or level else ("", module + "." + name)

        @_once
        def outer(self, importer, level, module):
            """The place of the class that the last part of `module` names, or None if it is none of this repository."""
            package, _, name = module.rpartition(".")
            place = self.follow(importer, level, package, name) if (package or level) and module.count(".") < 2 * _MOST else None
            return place if self.class_at(place) else None

        def nested(self, place, name):
            """The place of a class in the body of the one at `place` or of its bases, or None if that is not known."""
            for other in self.order(place):
                found = self.class_at(other)
                if not found or name in found.members:
                    inner = found and (other[0], f"{other[1]}.{name}")
                    return inner if self.class_at(inner) else None
            return None

        @_once
        def defined(self, path, name):
            """The place of a name in a module, False if it has no such name, None if that is not known."""
            members = self.read(path)
            if members is None:
                return None
            if name in members.classes or name in members.functions:
                return path, name
            if name in members.origins:
                return members.origins[name] and self.follow(path, *members.origins[name])
            found = False
            for place in self.brought(path, name):
                if place is None or place and (found not in (False, place) or name.startswith("_")):
                    return None  # Not known, two modules have it, or __all__ would have to name it.
                found = place or found
            if found or "__getattr__" in members.functions:
                return found or None
            inner = self.target(path, 1, name) if path.endswith("__init__.py") else None
            return (inner, "") if inner else False

        def brought(self, path, name):
            """What the star imports of a module may give for a name, each as in defined(). No module is asked twice."""
            waiting, seen, followed = [path], {path}, 0
            for module in waiting:
                members = self.read(module)
                if module != path and (members is None or members.binds(name)):
                    yield self.defined(module, name)
                    continue
                followed += len(members.stars)
                inner = module != path and module.endswith("__init__.py") and self.target(module, 1, name)
                if followed > _MOST_STARS or inner or module != path and "__getattr__" in members.functions:
                    yield None
                    return
                for star, target in self.star_targets(module):
                    if not target or target == module:
                        yield self.follow(module, *star, name)
                    elif target not in seen:
                        seen.add(target)
                        waiting.append(target)

        @_once
        def star_targets(self, path):
            return [(star, self.target(path, *star)) for star in self.read(path).stars]

        def class_at(self, place):
            members = self.read(place[0]) if place and place[0] else None
            return members and members.classes.get(place[1])

        def order(self, place):
            """Where the members of a class are looked for, nearest first. See _merged for None."""
            found = self.find_order(place)
            return [None] if found is None else found

        @_once
        def find_order(self, place):
            found = self.class_at(place)
            if found:
                above = _merged([self.order(base and self.follow(place[0], *base)) for base in found.bases])
                return [place, *above] if len(above) < 50 else [place, None]
            if not place or place[0]:
                return [None]
            return [] if place[1] in _ADDS_NOTHING else [None if _known(place[1]) is None else place]

        @_once
        def fits(self, place, other):
            """May an object of the one class pass for one of the other? A class outside derives from none of these here."""
            found = self.class_at(other)
            if found and (0, "typing", "Protocol") in found.bases:
                return True
            waiting = [place]
            for place in waiting:
                found = self.class_at(place)
                bases = found.bases if found else ()
                if not place or not other or place == other or place[0] and not found or len(waiting) + len(bases) > 50:
                    return True
                waiting.extend(base and self.follow(place[0], *base) for base in bases)
            return False

        def may_get(self, importer, places, order, member):
            """May the code around set a member on objects of these classes? See Members.shared."""
            named = self.givers(importer, member)
            filled = [other for path in {importer, *(place[0] for place in order if place)} - {""}
                      for other in self.givers(path, None)]
            return any(self.fits(other, place) for other in named + filled for place in places) or any(
                self.fits(place, other) for other in filled for place in places)

        def givers(self, path, name):
            """The places of the classes that Members.shared of a module has for a name."""
            members = self.read(path)
            return [owner and self.follow(path, *owner) for owner in members.shared.get(name, ())] if members else []

        # Members and calls

        def member(self, order, member, given):
            """(path, problem) for a member of something with this resolution order."""
            nearest, certain = None, True
            for place in order:
                found = self.class_at(place)
                if found:
                    if member in found.members and given:
                        return place[0], _problem(found.members[member], given) if certain else None
                    if member in found.members:
                        return place[0], ""
                    nearest = nearest or place[0]
                    certain = certain and not found.open and member not in found.doubtful
                elif place and member in _known(place[1]):
                    return nearest, None if given else ""
                else:
                    certain = certain and place and not member.startswith("_")
            # A class has the members of its metaclass too.
            missing = nearest and certain and not hasattr(abc.ABCMeta, member)
            return nearest, _lacks(member) if missing else None

        def call(self, place, given):
            """(path, problem) for a call to a function or a class."""
            members = self.read(place[0])
            functions = members.functions if members else {}
            if place[1] in functions:
                return place[0], _problem(functions[place[1]], given)
            path, signatures, sources = self.constructor(place) or (place[0], [None], {})
            problem = _problem(signatures, given._replace(instance=True))
            if problem == "" and sources:
                last = [*signatures[0].positional[:given.count + 1], *given.keywords][-1]
                path = sources.get(last, path)
            return path, problem

        @_once
        def constructor(self, place):
            """(path, signatures, {argument: path}) of what runs when a class is called. The last is for fields."""
            maker = None
            for other in self.order(place):
                found = self.class_at(other)
                if not found:
                    if not maker or other and _takes_arguments(other[1]):
                        return place[0], [None], {}
                elif found.generated == "unknown" or "__new__" in found.members:
                    return place[0], [None], {}
                elif not maker and (found.generated or "__init__" in found.members):
                    maker = other
                    if found.generated == "tuple" and other == place:
                        break
            if not maker:
                return place[0], [Signature(("",), frozenset(), (), receiver="self")], {}
            found = self.class_at(maker)
            if "__init__" in found.members:
                return maker[0], found.members["__init__"], {}
            fields = self.fields(maker)
            if fields is None:
                return maker[0], [None], {}
            given = [field for field, _ in fields.values() if field.init]
            positional = [field.name for field in given if not field.keyword_only]
            required = tuple(field.name for field in given if field.required)
            signature = Signature(("", *positional), frozenset(field.name for field in given), required, receiver="self")
            return maker[0], [signature], {name: path for name, (_, path) in fields.items()}

        def fields(self, place):
            """{name: (Field, path)} for a dataclass, with those of its bases first, or None if they are not known."""
            fields, members, above = {}, set(), set()
            for other in reversed(self.order(place)):
                found = self.class_at(other)
                if not other or found and found.fields and not above <= {*self.order(other)}:
                    return None  # Unknown, or two lines of dataclasses meet here.
                for field in found.fields if found else ():
                    before = fields.get(field.name)
                    if field.required and field.name in members and not (before and before[0].required):
                        return None  # What a base has under this name may be the default.
                    fields[field.name] = field, other[0]
                if found:
                    members.update(found.members)
                    above |= {other} if found.fields else set()
            return fields


    def holders(members, name):
        """The classes that define a member of this name themselves."""
        return {owner for owner, shape in members.classes.items() if shape and name in shape.members}


    def heirs(members, name):
        """The classes among them that derive from another class of the module."""
        return {owner for owner in holders(members, name) if any(base and base[0] is None for base in members.classes[owner].bases)}


    def lost(before, after):
        """Names whose use in an unchanged caller may fail after a module changed from `before` to `after`."""
        try:
            return {name for name in _changed(before, after) if not name.startswith("__")}
        except RecursionError:
            return set()


    def _changed(before, after):
        for name, old in before.functions.items():
            if _narrowed(old, after.functions.get(name)):
                yield name
        views = [Lookup({"module": view}.get, lambda *_: None) for view in (before, after)]
        for name, old in before.classes.items():
            new = after.classes.get(name)
            if old and new:
                if old.bases != new.bases or _narrowed(*[view.constructor(("module", name))[1] for view in views]):
                    yield name.rpartition(".")[2]
                if not new.open and None not in new.bases:
                    yield from old.members.keys() - new.members.keys()
                for member in old.members.keys() & new.members.keys():
                    if _narrowed(old.members[member], new.members[member]):
                        yield member


    def _narrowed(old, new):
        """Does one of the `old` signatures take a call that the `new` ones may reject?"""
        if not old or not new or old == new or None in old or None in new:
            return False
        return any(_problem(new, given) != "" for signature in old for given in _calls(signature, new))


    def _calls(signature, others):
        """The shortest and the longest call that a signature takes, for each number of positional arguments."""
        filled = 1 if signature.receiver else 0
        most = len(signature.positional)
        least = sum(name not in signature.keyword for name in signature.required)
        counts = list(range(max(filled, least), most + 1)) if most < 50 else [least, most]
        if signature.more_positional:
            counts.append(most + 1 + max(len(other.positional) for other in others))
        any_name = [{"", *other.keyword} for other in others] if signature.more_keywords else []
        for count in counts:
            by_position = signature.keyword.intersection(signature.positional[:count])
            for keywords in (signature.keyword.intersection(signature.required), signature.keyword.union(*any_name)):
                yield Given(count - filled, tuple(keywords - by_position), False, False, signature.receiver == "self")

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
pymembers = _load_pymembers()
def _load_jsrefs():
    """What a script needs besides its plain imports: computed imports, files loaded by path, and files named in the
    configuration of a tool. Nothing is executed.

    There is no syntax tree, only the tokens of jsimports, so an expression without a known shape is unknown.
    A value is a text in which _HOLE stands for each part that is not known. A value that starts with _ROOT is
    a place: a path in this repository. Any other text may be relative to any folder.
    """
    import bisect
    from functools import cached_property
    import itertools
    import posixpath
    import re
    import shlex
    from typing import NamedTuple



    _HOLE = "\0"
    _ROOT = "\1"
    _MOST_VALUES = 64
    _DEEPEST = 10  # names and calls between a path and where it comes from
    _LONGEST_VALUE = 1000
    _LONGEST_KEY = 100
    _CLOSES = {")": ("(",), "]": ("[",), "}": ("{", "${")}
    _DOTS = (".", "?.")
    _OPERATORS = frozenset("+-*/%&|^<>?") | {"&&", "||"}
    _BLOCKS = {"if", "for", "while", "switch", "with", "await"}
    _KEYWORDS = jsimports._BEFORE_EXPRESSION | _BLOCKS
    _ITERATORS = {"map", "forEach", "flatMap", "filter", "some", "every"}
    # Calls that list the keys or the values of an object, and the part of each element that holds one.
    _KEYS_OF = {("", "Object", "keys", ""), ("", "Object", "entries", "0")}
    _VALUES_OF = {("", "Object", "values", ""), ("", "Object", "entries", "1")}
    _SAME_MODULE = {"fs/promises": "fs", "path/posix": "path"}
    _SAME_FUNCTIONS = {"default", "promises", "posix"}

    _READS = set("readFile readFileSync createReadStream readJson readJsonSync readJSON readJSONSync".split())
    _READERS = {"fs", "fs-extra", "graceful-fs"}
    _LOADS = {("", "new Worker"), ("worker_threads", "new Worker"), ("", "new SharedWorker"), ("child_process", "fork"),
              ("", "navigator", "serviceWorker", "register"), ("", "fetch")}
    _STARTS = {"spawn", "spawnSync", "execFile", "execFileSync", "exec", "execSync"}
    _ON_PLACES = _READS | {"Worker", "SharedWorker", "fork", "register", "fetch"}
    _ANCHORS = {"__dirname", "__filename", "meta"}  # Without one of these a script cannot name a place.
    _COMPONENT_FILES = {"templateUrl", "styleUrl", "styleUrls"}
    _RUNNABLE = jsimports.SUFFIXES + (".sh", ".bash", ".py", ".rb", ".pl", ".ps1")
    _TESTS = {"exists", "exist", "access", "stat", "lstat", "is", "has"}
    _CHANGES = set("write save store dump create generate download copy cp move mv rename remove delete del unlink rm "
                   "rmdir rimraf clean clear empty touch ensure append output mkdir mkdirp mkdtemp make truncate link "
                   "symlink extract unzip record export".split())
    _COPIES = {"copy", "cp", "link", "symlink"}
    _ON_FOLDERS = {"mkdir", "mkdirp", "rimraf", "rm", "rmdir", "empty", "ensure", "extract", "unzip"}
    _HARMLESS = _ON_PLACES | _KEYWORDS | set(
        "import require createRequire join resolve dirname basename extname relative normalize parse isAbsolute String URL "
        "fileURLToPath pathToFileURL log info debug warn error watch watchFile readdir readdirSync static set chdir glob "
        "globSync sendFile".split())
    _BUILT = {"dist", "build", "out", "coverage", "node_modules", ".next", ".nuxt", ".cache", "tmp", "temp"}

    _TOOLS = ("jest|vitest|vite|webpack|rspack|rollup|rolldown|playwright|babel|karma|eslint|stylelint|prettier|postcss|"
              "cypress|tsup|craco|metro|commitlint|wdio|next|vue|svelte|astro|docusaurus")
    _TOOL_CONFIG = re.compile(rf"(?:{_TOOLS})(?:[.-][\w.-]*)?\.conf(?:ig)?\.(?:[\w-]+\.)*[cm]?[jt]s"
                              r"|webpack\.(?:[\w-]+\.)+[cm]?[jt]s|vitest\.workspace\.[cm]?[jt]s"
                              r"|\.(?:babel|eslint|stylelint|prettier|commitlint|mocha)rc\.[cm]?[jt]s")
    _TSCONFIG = re.compile(r"(?:<rootDir>/)?(?:[\w.-]+/)*tsconfig[\w.-]*\.json")
    _PLAIN_PATH = re.compile(r"[\w.-]+(?:/[\w.-]+)*")
    _PATTERN_SIGNS = re.compile(r"[*?$!{}()\[\]|\0]")
    # Keys whose values are modules or scripts, and keys of tables that hold some.
    _MODULE_KEYS = set("setupFiles setupFilesAfterEnv setupTestFrameworkScriptFile globalSetup globalTeardown entry input "
                       "testEnvironment resolver runner testRunner testSequencer testResultsProcessor snapshotResolver "
                       "snapshotSerializers reporter reporters watchPlugins preset presets plugins extends parser loader "
                       "use require addons configFile supportFile template".split())
    _MODULE_TABLES = {"entry", "input", "transform", "moduleNameMapper", "exposes", "alias"}
    # These tools read "test/setup.js" as a path. Others look for a package called "test".
    _TAKE_PLAIN_PATHS = ("vitest", "vite", "playwright", "rollup", "rolldown", "tsup", "cypress", "vue")
    _PLAIN_PATH_KEYS = {"setupFiles", "globalSetup", "globalTeardown", "entry", "input", "supportFile"}
    _BASE_KEYS = {"rootDir", "root", "context", "basePath", "tsconfigRootDir"}
    # Keys, and words in keys, whose values are written to or are patterns.
    _OUTPUT_WORDS = {"out", "output", "outfile", "outdir", "dest", "destination"}
    _PLACE_WORDS = _OUTPUT_WORDS | {"path", "dir", "directory", "folder", "file", "filename"}
    _OTHER_KEYS = {"file", "files", "path", "to", "base", "content", "test", "only", "storageState"}
    _OTHER_WORDS = _OUTPUT_WORDS | set(
        "dir dirs directory directories folder filename names url cache coverage ignore ignored ignores exclude excluded "
        "include included match pattern patterns glob globs regex external externals public report".split())


    class _TooCostly(Exception):
        """Reading this file would take far longer than its size suggests."""


    class _Binding(NamedTuple):
        """What a name stands for between two tokens.

        `kind` is "is" for the expression from token `first` to `last`, "each" for the elements of that list, "import"
        for the module named there, and "" if it is not known. `part` is the property or the index taken from it.
        """
        start: int
        end: int
        kind: str = ""
        first: int = 0
        last: int = 0
        part: str = ""


    def _limited(texts):
        """Distinct values, with _HOLE for those that do not fit."""
        found = [text if len(text) <= _LONGEST_VALUE else _HOLE for text in itertools.islice(texts, _MOST_VALUES + 1)]
        return list(dict.fromkeys(found[:_MOST_VALUES] + [_HOLE] * (not 0 < len(found) <= _MOST_VALUES)))


    def _followed(texts, others):
        """Every text followed by every other."""
        return _limited(text + (other.lstrip(_HOLE) if text.endswith(_HOLE) else other)
                        for text in texts for other in others)


    def _normal(path):
        """Resolve "." and "..". Unknown if that leaves the repository or takes back an unknown part."""
        if "/.." in path.partition(_HOLE)[2] or _ROOT in path[1:]:
            return _HOLE
        found = posixpath.normpath(path)
        return found if not path.startswith(_ROOT) or (found + "/").startswith(_ROOT + "/") else _HOLE


    def _joined(given, absolute):
        """path.join(), or path.resolve() if `absolute`: there an absolute path starts over."""
        texts = [_HOLE] if absolute else [""]
        for others in given:
            texts = _limited(other if not text or (absolute and other[:1] in (_ROOT, "/")) else f"{text}/{other}"
                             for text in texts for other in others)
        return map(_normal, texts)


    def _parent(path):
        head, _, tail = _normal(path).rpartition("/")
        return head if head and _HOLE not in tail else _HOLE


    def _url(given):
        """new URL(text, base). Only a base that is a place gives a place."""
        for text, base in itertools.product(given[0], given[1] if len(given) > 1 else [""]):
            if not base and text.startswith(_ROOT):
                yield text
            elif not base.startswith(_ROOT) or not text or re.match(r"[A-Za-z][\w+.-]*:|/|[^?#]*%", text):
                yield _HOLE
            else:
                text = re.split("[?#]", text)[0]
                found = _normal(base.rpartition("/")[0] + "/" + text)
                yield found + "/" if found != _HOLE and re.search(r"(?:^|/)\.{0,2}$", text) else found


    _PATH_FUNCTIONS = {
        ("path", "join"): lambda given: _joined(given, False),
        ("path", "resolve"): lambda given: _joined(given, True),
        ("path", "normalize"): lambda given: map(_normal, given[0]),
        ("path", "dirname"): lambda given: map(_parent, given[0]),
        ("url", "fileURLToPath"): lambda given: given[0],
        ("url", "pathToFileURL"): lambda given: given[0],
        ("", "String"): lambda given: given[0],
        ("url", "new URL"): _url, ("", "new URL"): _url,
    }


    def _located(value, folder=None):
        """The repository path of a place, or of text that counts from `folder`. None for anything else."""
        if folder is not None and not value.startswith((_ROOT, _HOLE, "/")):
            value = f"{_ROOT}/{folder}/{value}"
        found = _normal(value)
        return found[2:] if found.startswith(_ROOT) else None


    class _Script:
        """The names and expressions of one file."""

        def __init__(self, path, tokens):
            self.path, self.folder, self.tokens = path, posixpath.dirname(path), tokens
            self.steps = 6 * len(tokens) + 200_000
            self.names, self.known, self.starts = {}, {}, {}
            self.declared, self.changed, self.functions = set(), set(), []
            self.openers, self.pair, self.around = [], {}, []
            own = f"{_ROOT}/{path}"
            beside = posixpath.dirname(own)
            self.constants = {
                ("", "__dirname"): beside, ("", "import", "meta", "dirname"): beside, ("", "__filename"): own,
                ("", "import", "meta", "filename"): own, ("", "import", "meta", "url"): own, ("path", "sep"): "/",
                ("", "process", "execPath"): "node", ("process", "execPath"): "node"}
            self.match_brackets()
            self.bind_names()

        def spend(self, steps):
            self.steps -= steps
            if self.steps < 0:
                raise _TooCostly

        def at(self, i):
            """The name or sign at token i. Strings give ""."""
            if 0 <= i < len(self.tokens) and self.tokens[i].kind != "str":
                return self.tokens[i].value
            return ""

        def is_name(self, i):
            return 0 <= i < len(self.tokens) and self.tokens[i].kind == "name"

        def match_brackets(self):
            """`pair` maps each bracket to its partner. `around` has the bracket around each token, or -1."""
            stack = []
            for i, (kind, value, _) in enumerate(self.tokens):
                if kind == "punct" and value in _CLOSES and stack and self.tokens[stack[-1]].value in _CLOSES[value]:
                    opener = stack.pop()
                    self.pair[opener], self.pair[i] = i, opener
                self.around.append(stack[-1] if stack else -1)
                if kind == "punct" and value in ("(", "[", "{", "${"):
                    stack.append(i)
                    self.openers.append(i)

        def split(self, start, end, *separators):
            """Ranges between separators that are outside brackets, each with the separator after it."""
            found, first, i, steps = [], start, start, 1
            while i < end:
                kind, value, _ = self.tokens[i]
                if value in separators and kind != "str":
                    found.append((first, i, value))
                    first = i + 1
                i = max(i, self.pair.get(i, i)) + 1
                steps += 1
            self.spend(steps)
            return found + [(first, end, "")]

        def items(self, opener):
            """Ranges of what stands between the commas in a pair of brackets."""
            ranges = self.split(opener + 1, self.pair.get(opener, -1), ",")
            return [(first, last) for first, last, _ in ranges if first < last]

        def entries(self, opener):
            """(key, start, end) for each item in brackets. The key is None when it is not known."""
            found = []
            for index, (first, last, _) in enumerate(self.split(opener + 1, self.pair.get(opener, -1), ",")):
                if first >= last:
                    continue
                key, after = None, self.at(first + 1) if last - first > 1 else ""
                if self.at(first) == "...":
                    first += 1
                elif self.at(opener) != "{":
                    key = str(index)
                elif self.at(first) == "[":
                    first = min(self.pair.get(first, first) + 2, last)
                elif after in ("", "=", ":", "("):
                    key = self.tokens[first].value
                    first = {":": first + 2, "(": last}.get(after, first)
                else:
                    first = last
                found.append((key, first, last))
            return found

        # What names stand for.

        def bind_names(self):
            for i, (kind, value, _) in enumerate(self.tokens):
                if kind == "punct":
                    if value == "(":
                        self.bind_parameters(i)
                    elif value == "=>" and self.is_name(i - 1):
                        self.bind_function(i - 1, [(i - 1, i)], i + 1)
                elif kind == "name":
                    if value in ("const", "let", "var") or (value == "import" and self.at(i + 2) == "="):
                        self.bind_variables(i)
                    elif value == "import":
                        self.bind_import(i)
                    elif value in ("function", "class"):
                        name = i + 1 + (self.at(i + 1) == "*")
                        if self.is_name(name):
                            self.bind(name, *self.block(i))
            for i in self.assigned():
                binding = self.binding(i) if self.is_name(i) and self.at(i - 1) not in _DOTS else None
                if binding:
                    self.changed.add((self.at(i), *binding[:2]))

        def assigned(self):
            """Tokens of the names that get another value after their declaration."""
            for i, (kind, value, _) in enumerate(self.tokens):
                if value in ("of", "in") and self.at(i - 3) in ("for", "await"):
                    yield i - 1
                elif kind != "punct":
                    continue
                elif value in ("++", "--"):
                    yield from (i - 1, i + 1)
                elif value == "=" and i not in self.declared and self.at(i + 1) != "=" and self.at(i - 1) not in ("=", "!"):
                    last = i - 1
                    while self.at(last) in _OPERATORS:
                        last -= 1
                    yield last
                    opener = self.pair.get(last, last)
                    if opener < last and not self.is_name(opener - 1) and self.at(opener - 1) not in (")", "]"):
                        yield from range(opener + 1, last)

        def block(self, i):
            return self.around[i], self.pair.get(self.around[i], len(self.tokens))

        def bind(self, i, start, end, *meaning):
            """Bind the names in `a`, `{ a, b: c }` or `[a, b]` at token i. See _Binding for the rest."""
            if self.is_name(i):
                self.names.setdefault(self.at(i), []).append(_Binding(start, end, *meaning))
                return
            for part, first, _ in self.entries(i):
                self.bind(first, start, end, *((*meaning, part) if len(meaning) == 3 and part is not None else ()))

        def bind_variables(self, i):
            """Names of a const, let or var statement, or of a loop."""
            head = i - 1
            start, end = self.block(i) if self.at(i) != "var" else (-1, len(self.tokens))
            i += 1
            if self.at(head) == "(" and "for" in (self.at(head - 1), self.at(head - 2)):
                close, after = self.pair.get(head, len(self.tokens)), self.pair.get(i, i) + 1
                start, end = head, self.body_end(close + 1)
                if self.at(after) in ("of", "in"):
                    self.bind(i, start, end, *(("each", after + 1, close) if self.at(after) == "of" else ()))
                    return
            while True:
                last = after = self.after_type(self.pair.get(i, i) + 1)
                if self.at(after) == "=":
                    self.declared.add(after)
                    last = self.expression_end(after + 1)
                self.bind(i, start, end, *(("is", after + 1, last) if last > after else ()))
                if self.at(last) != ",":
                    break
                i = last + 1

        def bind_import(self, i):
            """Names of `import a, { b as c } from "x"` and `import * as d from "x"`."""
            everywhere = -1, len(self.tokens)
            end = i + 1
            while self.is_name(end) or self.at(end) in (",", "*", "{"):
                self.spend(1)
                end = self.pair.get(end, end) + 1
            if self.at(end - 1) != "from" or jsimports._string(self.tokens, end) is None:
                return
            for first, last, _ in self.split(i + 1, end - 1, ","):
                if self.at(last - 1) == "}":
                    for original, local in self.items(self.pair[last - 1]):
                        self.bind(local - 1, *everywhere, "import", end, end + 1, self.at(original))
                else:
                    self.bind(last - 1, *everywhere, "import", end, end + 1, "default")

        def bind_parameters(self, opener):
            """Names between brackets, if those belong to a function, a method or a catch clause."""
            after = self.after_type(self.pair.get(opener, opener) + 1)
            if self.at(after) == "=>":
                self.bind_function(opener, self.items(opener), after + 1)
            elif self.at(after) == "{" and self.at(opener - 1) not in _BLOCKS:
                start = opener - self.is_name(opener - 1)
                while self.at(start - 1) in ("function", "*"):
                    start -= 1
                self.bind_function(start, self.items(opener), after)

        def bind_function(self, start, parameters, body):
            end = self.body_end(body)
            self.functions.append((body, end, start))
            start -= self.at(start - 1) == "async"
            given = self.iterated(start)
            for index, (first, last) in enumerate(parameters):
                name = self.split(first, last, ":", "=", "?")[0][1] - 1  # @Inject() private readonly name?: string
                known = given if index == 0 and self.at(first) != "..." else ()
                self.bind(self.pair.get(name, name), start, end, *known)

        @cached_property
        def nesting(self):
            """The functions of this file in order as (body, end, start, number of the one around it or -1)."""
            found, stack = [], []
            for function in sorted(self.functions):
                while stack and found[stack[-1]][1] <= function[0]:
                    stack.pop()
                found.append((*function, stack[-1] if stack else -1))
                stack.append(len(found) - 1)
            return found

        def scope(self, i):
            """The number of the innermost function around token i, or -1."""
            number = bisect.bisect_right(self.nesting, (i, len(self.tokens))) - 1
            while number >= 0 and self.nesting[number][1] <= i:
                self.spend(1)
                number = self.nesting[number][3]
            return number

        def iterated(self, start):
            """The list that gives the function at token `start` its first argument, as in _Binding, or ()."""
            if self.at(start - 1) != "(" or self.at(start - 2) not in _ITERATORS or self.at(start - 3) not in _DOTS:
                return ()
            return "each", self.chain_start(start - 4), start - 3

        def chain_start(self, i):
            """The first token of an expression like `a.b(c)[d]` that ends at token i."""
            if i not in self.starts:
                first = min(i, self.pair.get(i, i))
                before = self.at(first - 1)
                if before in _DOTS:
                    first = self.chain_start(first - 2)
                elif self.at(first) in ("(", "[") and (
                        before in (")", "]") or (self.is_name(first - 1) and before not in _KEYWORDS)):
                    first = self.chain_start(first - 1)
                self.starts[i] = first
            return self.starts[i]

        def after_type(self, i):
            """Skip a type annotation at token i, if there is one."""
            i += self.at(i) in ("!", "?") and self.at(i + 1) == ":"
            if self.at(i) != ":":
                return i
            angles, i, stop = 0, i + 1, min(i + 300, len(self.tokens))
            while i < stop:
                self.spend(1)
                value = self.at(i)
                if value == "{" and self.at(i - 1) not in (":", "|", "&", "<", ","):
                    return i
                if not angles and (value in ("=", "=>", ",", ";", ")", "]", "}")
                                   or jsimports._ends_statement(self.tokens, i)):
                    return i
                angles += (value == "<") - (value == ">")
                i = max(i, self.pair.get(i, i)) + 1
            return len(self.tokens)

        def expression_end(self, start):
            i = start
            while i < len(self.tokens) and self.at(i) not in (",", ";", ")", "]", "}"):
                self.spend(1)
                if i > start and jsimports._ends_statement(self.tokens, i):
                    break
                i = self.pair.get(i, i) + 1
            return i

        def body_end(self, i):
            return self.pair.get(i, i) if self.at(i) == "{" else self.expression_end(i)

        def binding(self, i):
            """The innermost meaning of the name at token i, or None when this file gives it none."""
            every = self.names.get(self.at(i), ())
            self.spend(len(every))
            found = [binding for binding in every if binding.start <= i < binding.end]
            if not found:
                return None
            best = min(found, key=lambda binding: binding.end - binding.start)
            clear = sum(binding[:2] == best[:2] for binding in found) == 1 and (self.at(i), *best[:2]) not in self.changed
            return best if clear else _Binding(best.start, best.end)

        def origin(self, start, end):
            """Where a dotted name comes from: `promises.readFile` of "node:fs" gives ("fs", "readFile").

            What this file does not define comes from "". The result is () if the name cannot be followed.
            """
            start += self.at(start) == "await"
            found, i = (), start + 1
            if not self.is_name(start):
                return ()
            if self.at(end - 1) == ")" and end - 1 in self.pair:
                function, first = self.callee(self.pair[end - 1])
                if first == start and function[-1:] == ("promisify",):
                    return self.origin(self.pair[end - 1] + 1, end - 1)
            if start + 3 < end and self.at(start) in ("require", "import") and self.tokens[start + 2].kind == "str":
                found, i = (self.tokens[start + 2].value,), start + 4
            else:
                binding = self.binding(start)
                if binding is None:
                    found = "", self.at(start)
                elif binding.kind == "import":
                    found = self.tokens[binding.first].value, binding.part
                elif binding.kind == "is":
                    found = self.origin(binding.first, binding.last)
                    found += (binding.part,) if found and binding.part else ()
            while found and i < end:
                if self.at(i) not in _DOTS or not self.is_name(i + 1):
                    return ()
                found += (self.at(i + 1),)
                i += 2
            module = found[0].removeprefix("node:") if found else ""
            return found and (_SAME_MODULE.get(module, module), *(n for n in found[1:] if n not in _SAME_FUNCTIONS))

        def callee(self, opener):
            """The function called at a bracket, as in origin(), and the token where that call starts."""
            start = self.chain_start(opener - 1)
            found = self.origin(start, opener)
            if found and self.at(start - 1) == "new":
                return (*found[:-1], "new " + found[-1]), start - 1
            return found, start

        # Values. A meaning is the range of an expression, or a text, or None for something unknown.

        def meanings(self, start, end):
            """What a name, `a.b` or `a[b]` stands for."""
            opener = self.pair.get(end - 1, -1)
            if self.at(end - 1) == "]" and opener > start:
                keys = self.values(opener + 1, end - 1)
                return self.fields(start, opener, None if any(_HOLE in key for key in keys) else keys)
            if self.is_name(end - 1) and self.at(end - 2) in _DOTS:
                name = self.at(end - 1)
                return [(start, end - 2)] if name in ("href", "pathname") else self.fields(start, end - 2, (name,))
            _, _, kind, first, last, part = end - start == 1 and self.binding(start) or _Binding(0, 0)
            if kind == "each":
                return self.elements(first, last, part)
            if kind == "is":
                return self.fields(first, last, (part,)) if part else [(first, last)]
            return []

        def rows(self, start, end):
            """The entries of the object or the list that an expression stands for."""
            start, end, _ = self.split(start, end, "as", "satisfies")[0]
            opener = self.pair.get(end - 1, -1)
            if opener == start and self.at(start) != "(":
                return self.entries(start)
            if opener == start or (self.at(end - 1) == ")" and self.callee(opener) == (("", "Object", "freeze"), start)):
                return self.rows(opener + 1, end - 1)
            return [row for meaning in self.meanings(start, end) if isinstance(meaning, tuple)
                    for row in self.rows(*meaning)]

        def fields(self, start, end, keys):
            """What an object or a list holds under these keys, or under any if `keys` is None."""
            return [(first, last) if key is not None else None for key, first, last in self.rows(start, end)
                    if keys is None or key is None or key in keys]

        def elements(self, start, end, part):
            """The elements of a list, or this part of each element."""
            if self.at(end - 1) == ")":
                opener = self.pair.get(end - 1, -1)
                function, first = self.callee(opener)
                if first == start and (*function, part) in _KEYS_OF:
                    return [key for key, _, _ in self.rows(opener + 1, end - 1)]
                if first == start and (*function, part) in _VALUES_OF:
                    return self.fields(opener + 1, end - 1, None)
            found = []
            for key, first, last in self.rows(start, end):
                if key is None:
                    found += self.elements(first, last, part) or [None]
                else:
                    found += self.fields(first, last, (part,)) if part else [(first, last)]
            return found

        def values(self, start, end):
            """Every text that an expression can have."""
            if (start, end) not in self.known:
                self.known[start, end] = [_HOLE]  # for an expression that depends on itself
                self.known[start, end] = _limited(
                    text for first, last in self.choices(start, end) for text in self.total(first, last))
            return self.known[start, end]

        def choices(self, start, end):
            """The parts of `a ? b : c`, `a || b`, `a ?? b` and `a && b` that can be its value."""
            found, group = [], []
            for first, last, sign in self.split(start, end, "?", ":", "||", "&&", "=>"):
                if sign == "=>":
                    return [(start, end)]
                if sign == "?" and first < last and self.at(last + 1) != "?":
                    group = []  # All of it was a condition.
                elif sign != "&&" and (first < last or sign != "?"):
                    group.append((first, last))
                if sign in (":", ""):
                    found += group
                    group = []
            return found

        def total(self, start, end):
            """Values of `a + b + c`."""
            parts = self.split(start, end, "+")
            texts = self.operand(*parts[0][:2])
            if len(parts) > 1 and any(text.isdigit() for text in texts):
                return [_HOLE]  # This adds numbers.
            for first, last, _ in parts[1:]:
                texts = _followed(texts, self.operand(first, last))
                self.spend(len(texts))
            return texts

        def operand(self, start, end):
            """Values of an expression without operators."""
            start, end, _ = self.split(start, end, "as", "satisfies")[0]
            while end - start > 1 and self.at(end - 1) == "!":
                end -= 1
            if start >= end:
                return [_HOLE]
            kind, value, _ = self.tokens[end - 1]
            opener = self.pair.get(end - 1, -1)
            if kind == "template":
                return self.template(start, end - 1)
            if kind in ("str", "num"):
                plain = end - start == 1 and "\\" not in value and _ROOT not in value
                return [value] if plain and (kind == "str" or value.isdigit()) else [_HOLE]
            if value == ")":
                return self.values(start + 1, end - 1) if opener == start else self.call(start, opener)
            constant = self.constants.get(self.origin(start, end))
            if constant:
                return [constant]
            found = []
            for meaning in self.meanings(start, end):
                found += self.values(*meaning) if isinstance(meaning, tuple) else [meaning or _HOLE]
            return found or [_HOLE]

        def template(self, start, end):
            """A template: each ${expression} comes first, then the token at `end` with the text around them."""
            text, *others = self.tokens[end].value.split(_HOLE)
            texts = [text]
            for other in others:
                close = self.pair.get(start, -1)
                if self.at(start) != "${" or "\\" in text + other:
                    return [_HOLE]
                texts = _followed(_followed(texts, self.values(start + 1, close)), [other])
                start = close + 1
            return texts if start == end else [_HOLE]

        def call(self, start, opener):
            """Values of a call to one of the functions that work on paths."""
            ranges = self.items(opener)
            if self.at(opener - 1) == "toString" and not ranges:
                return self.values(start, opener - 2)
            function, first = self.callee(opener)
            if first != start or not ranges or function not in _PATH_FUNCTIONS:
                return [_HOLE]
            return _limited(_PATH_FUNCTIONS[function]([self.values(*given) for given in ranges]))


    def _words(name):
        """The words of a camel-case name, in lower case."""
        return {word.lower() for word in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", name)}


    def _above(folder):
        """A folder and those around it, up to the root of the repository."""
        found = [folder]
        while found[-1]:
            found.append(posixpath.dirname(found[-1]))
        return found


    def may_be(place, path):
        """May `path` be this place, be inside it, or be a name for it without its suffix?"""
        head, unknown, tail = place.partition(_HOLE)
        if unknown:
            return path.startswith(head) and path.endswith(tail.rpartition(_HOLE)[2])
        rest = place[len(path):] if place.startswith(path) else None
        return path.startswith(place + "/") or rest in ("", *jsimports._RESOLVE) or (rest or "").startswith("/index.")


    def _tells(spec):
        """Does a path with unknown parts name a folder, or a part of the file name besides its suffix?"""
        *folders, name = spec.split("/")
        return any(re.search(r"\w", part) for part in (*folders, posixpath.splitext(name)[0]))


    def _forms(path, compiled=False):
        """A path, then the files it can mean when its suffix is left out or belongs to a compiled script."""
        stem, suffix = posixpath.splitext(path)
        if suffix not in jsimports._RESOLVE:
            return tuple(other for tier in jsimports.candidates(path) for other in tier)
        sources = jsimports._MAPPED.get(suffix, ()) if compiled else ()
        return (path, *(stem + other for other in sources if not other.startswith(".d.")))


    def _commands(text):
        """The commands in a line of shell code, as lists of words, up to one that changes the folder."""
        try:
            found = [shlex.split(command) for command in re.split(r"&&|[;|\n]+", text)]
        except ValueError:
            return []
        return list(itertools.takewhile(lambda words: {"cd", "(cd", "pushd"}.isdisjoint(words[:2]), found))


    def _shell_word(value):
        """A word for needs.command(), or None. Places count from the repository root there."""
        if re.search(r"[\0$`*{]|^~", value):
            return None
        return "./" + (_located(value) or "") if value.startswith(_ROOT) else value


    class _Needs(_Script):
        """What one file needs."""

        def __init__(self, path, tokens):
            super().__init__(path, tokens)
            self.needed = []  # (Ref or File, its path, the token that asks for it)
            self.patterns, self.dynamic = [], 0
            self.texts_from = self.folder if is_tool_config(path) else None
            self.above = tuple(dict.fromkeys(("", *_above(self.folder))))

        def read(self, calls):
            moves = any(token.value == "chdir" for token in self.tokens)
            for i in calls:
                if self.at(i) in ("import", "require"):
                    self.read_import(i)
                elif self.at(i) in _ON_PLACES:
                    self.read_file(i)
                elif self.at(i) == "Component":
                    self.read_component(i)
                elif not moves:
                    self.read_command(i)
            if self.texts_from is not None:
                self.read_settings()

        def found(self):
            changed, tested, given = self.effects() if self.needed else ([], [], {})
            refs, files = set(), set()
            for item, place, i in self.needed:
                self.spend(len(changed) + len(tested))
                changes = [cause for other, cause in changed if place and cause != i and may_be(other, place)]
                if not all(self.comes_first(i, cause) for cause in changes):
                    continue
                optional = item.optional or any(may_be(other, place) for other in tested if place)
                folders = {*itertools.accumulate((place or "").split("/"), "{}/{}".format), "", None}
                if getattr(item, "verb", "") != "reads":
                    folders -= set(self.above)  # What works in the folder of this file may leave data there, not scripts.
                if getattr(item, "verb", "") == "runs":
                    folders.discard(None)  # Nor does a build.
                scope = self.scope(i) if given else -1
                unclear = any(other != scope or end < i for folder in folders for other, end in given.get(folder, {}).items())
                if isinstance(item, needs.File):
                    files.add(item._replace(optional=optional, certain=item.certain and not (unclear or changes)))
                else:
                    refs.add(item._replace(optional=optional or unclear or bool(changes)))
            return needs.Found(refs=tuple(sorted(refs, key=lambda ref: (ref.line, str(ref)))), files=tuple(sorted(files)),
                               patterns=tuple(sorted(set(self.patterns))), dynamic=self.dynamic)

        def comes_first(self, i, other):
            """Does the call at token i run each time before the one at token `other` does?"""
            block = self.around[i]
            while block >= 0 and self.at(block) != "{":
                self.spend(1)
                block = self.around[block]
            number = self.scope(i)
            end = self.nesting[number][1] if number >= 0 else len(self.tokens)
            return i < other < min(end, self.pair.get(block, len(self.tokens)))

        def written(self, value):
            """A place as this file would name it in an import. Other text as it is."""
            self.spend(20)
            place = _located(value)
            if place is None:
                return value
            path = posixpath.relpath("/" + place, "/" + self.folder)
            return path if path in (".", "..") or path.startswith("../") else "./" + path

        def copes(self, i):
            """Does the code handle a failure of the call at token i, here or where its function is called?"""
            opener = i + 1 if self.at(i + 1) == "(" else i + 3
            if self.handler(i, opener) or (self.at(i) in _READS and self.lenient(opener)):
                return True
            number = self.scope(i)
            name = self.function_name(number) if number >= 0 else ""
            for call in self.calls_of.get(name, ()) if name else ():
                self.spend(1)
                handler = self.scope(call) != number and self.handler(call, call + 1)
                if handler and not self.stops(*handler):
                    return True
            return False

        def handler(self, i, opener):
            """The tokens that run when the call at token i fails: of a catch block, or given to .catch() or .then()."""
            while opener >= 0:
                self.spend(1)
                close = self.pair.get(opener, len(self.tokens))
                if self.at(opener - 1) == "try" and self.at(close + 1) == "catch":
                    after = self.pair.get(close + 2, close + 1) if self.at(close + 2) == "(" else close + 1
                    return after + 1, self.pair.get(after + 1, after + 1)
                while self.at(opener) != "{" and self.at(close + 1) in _DOTS and self.at(close + 3) == "(":
                    given, method = self.items(close + 3), self.at(close + 2)
                    if method == "catch" or (method == "then" and len(given) > 1) or (
                            method in ("on", "once") and given and self.tokens[given[0][0]].value == "error"):
                        return given[-1] if given else (close + 3, close + 4)
                    close = self.pair.get(close + 3, len(self.tokens))
                opener = self.around[opener]
            return None

        def lenient(self, opener):
            """Is a read told not to throw, or does its callback get an error that it does not throw?"""
            given = self.items(opener)
            if not given:
                return False
            first, last = given[-1]
            if any(key == "throws" and self.at(value) == "false" for key, value, _ in self.rows(first, last)):
                return True
            number = bisect.bisect_left(self.nesting, (first,))
            body, end, start, _ = self.nesting[number] if number < len(self.nesting) else (0, 0, 0, 0)
            if not first <= start < last or self.at(opener - 1).endswith("Sync"):
                return False
            error = next((i for i in range(start, body) if self.is_name(i) and self.at(i) not in ("async", "function")), body)
            self.spend(end - body)
            return self.foresees(body, end) or not any(
                self.at(i) == "throw" and self.at(i + 1) == self.at(error) for i in range(body, end))

        def foresees(self, first, last):
            """Does a handler ask whether the file is missing?"""
            return any(token.value == "ENOENT" for token in self.tokens[first:last])

        def function_name(self, number):
            """What a function is called: `function name()`, `name() {}` or `name = () => {}`."""
            start = self.nesting[number][2]
            for i in (start + 1, start + 2) if self.at(start) == "function" else (start,):
                if self.is_name(i) and self.at(i + 1) == "(":
                    return self.at(i)
            start -= self.at(start - 1) == "async"
            return self.at(start - 2) if self.at(start - 1) in ("=", ":") else ""

        @cached_property
        def calls_of(self):
            """The tokens where each name is called."""
            found = {}
            for opener in self.openers:
                if self.at(opener) == "(" and self.is_name(opener - 1) and self.at(opener - 2) != "function":
                    found.setdefault(self.at(opener - 1), []).append(opener - 1)
            return found

        def stops(self, first, last):
            """Does a handler only report the failure, or end the program?"""
            self.spend(last - first)
            words = {self.at(i) for i in range(first, last)}
            return not self.foresees(first, last) and (
                not words.isdisjoint({"throw", "exit", "exitCode", "reject"})
                or ("console" in words and not words & {"return", "=", "warn", "info", "debug"}))

        # Computed imports.

        def read_import(self, i):
            """import(x), require(x) or require.resolve(x)."""
            opener = i + 1 if self.at(i + 1) == "(" else i + 3
            ranges, required = self.items(opener), self.at(i) == "require"
            if not ranges or (required and len(ranges) > 1) or self.at(self.pair[opener] + 1) == "{":
                return
            line, optional, unknown = self.tokens[i].line, self.copes(i), False
            for value in self.values(*ranges[0]):
                spec, place = self.written(value), None
                if spec.startswith(("./", "../")) or spec in (".", ".."):
                    spec = spec.partition("?")[0]
                    place = _located(spec, self.folder)
                if spec and _HOLE not in spec and _ROOT not in spec:
                    self.needed.append((jsimports.Ref(line, spec, (), optional, required=required or None), place, i))
                    continue
                unknown = True
                if place and _tells(spec):
                    self.patterns.append(needs.Pattern(line, place.replace(_HOLE, "*"), spec.replace(_HOLE, "*")))
            self.dynamic += unknown

        # Files loaded by path.

        def read_file(self, i):
            """A file read, a worker, or a script for another process."""
            function, ranges = self.callee(i + 1)[0], self.items(i + 1)
            reads = self.at(i) in _READS
            if not ranges or not (reads or function in _LOADS):
                return
            verb = "reads" if reads or self.at(i) == "fetch" else "loads"
            certain = (not reads or not _READERS.isdisjoint(function[:1])) and not (verb == "reads" and self.is_given(*ranges[0]))
            for value in self.values(*ranges[0]):
                self.add_file(i, value, verb, certain)

        def is_given(self, start, end, depth=0):
            """Can this path be one that the command line or the environment names, instead of one that this file names?"""
            self.spend(end - start + 1)
            for first, last in self.choices(start, end) if depth < _DEEPEST else ():
                first, last, _ = self.split(first, last, "as", "satisfies")[0]
                while last - first > 1 and self.at(last - 1) == "!":
                    last -= 1
                if first >= last:
                    continue
                opener, begin = self.pair.get(last - 1, -1), self.chain_start(last - 1)
                if opener == first and self.at(first) == "(":
                    inner = [(first + 1, last - 1)]
                elif self.at(last - 1) == ")" and self.callee(opener) in [(name, first) for name in _PATH_FUNCTIONS]:
                    # The end of a path decides which file it is. For new URL(path, base) that is the first argument.
                    inner = self.items(opener)[:1] if self.at(first) == "new" else self.items(opener)[-1:]
                elif begin != first:
                    continue
                elif self.at(first) == "process" and self.at(first + 1) in _DOTS and self.at(first + 2) in ("argv", "env"):
                    return True
                else:
                    binding = self.binding(first) if self.is_name(first) else None
                    inner = [(binding.first, binding.last)] if binding and binding.kind == "is" else []
                    close = self.pair.get(binding.last - 1, -1) if inner and self.at(binding.last - 1) == ")" else -1
                    if close >= 0 and (last - first > 1 or binding.part):
                        # What a parser of the command line gives, such as minimist(process.argv.slice(2)).
                        if self.callee(close)[0] == ("util", "parseArgs"):
                            return True
                        inner += self.items(close)
                if any(self.is_given(*part, depth + 1) for part in inner):
                    return True
            return False

        def add_file(self, i, value, verb, certain=True, folder=None, others=()):
            """Note a place, or a path that counts from `folder` or one of the `others`, that the call at token i needs."""
            place = _located(value, folder)
            if place and _HOLE not in place:
                certain = certain and _BUILT.isdisjoint(self.written(f"{_ROOT}/{place}").split("/"))
                paths = _forms(place, True) if verb == "loads" else (place,)
                paths += tuple(filter(None, (_located(value, other) for other in others)))
                file = needs.File(self.tokens[i].line, tuple(dict.fromkeys(paths)), self.written(value), verb, self.copes(i), certain)
                self.needed.append((file, place, i))

        def read_component(self, i):
            """The files that @Component({...}) of Angular or Stencil names. Their paths count from this file."""
            given = self.items(i + 1)[:1] if self.at(i - 1) == "@" else []
            for first, last in [field for options in given for field in self.fields(*options, _COMPONENT_FILES) if field]:
                for item in self.fields(first, last, None) if self.at(first) in ("[", "{") else [(first, last)]:
                    for value in self.values(*item) if item else ():
                        place = _located(value, self.folder) if "://" not in value else None
                        if place and _HOLE not in place:
                            certain = _BUILT.isdisjoint(value.split("/"))
                            file = needs.File(self.tokens[item[0]].line, (place,), self.written(value), "reads", certain=certain)
                            self.needed.append((file, place, item[0]))

        def read_command(self, i):
            """A script started by spawn(), execFile() or exec(). Paths count from the repository root, or from `cwd`."""
            ranges = self.items(i + 1)
            if self.callee(i + 1)[0][:1] != ("child_process",) or not ranges:
                return
            words, folder, others = [self.values(*ranges[0])], "", self.above
            for first, last in ranges[1:]:
                rows = self.rows(first, last)
                keys = [key for key, _, _ in rows]
                callback = self.at(first) == "function" or len(self.split(first, last, "=>")) > 1
                if "0" in keys:
                    words += [self.values(*value) for _, *value in rows]
                elif None in keys or not (keys or callback):
                    folder = None
                elif "cwd" in keys:
                    folder, others = self.option_folder(*rows[keys.index("cwd")][1:], ""), ()
            lines = [words]
            if self.at(i) in ("exec", "execSync"):
                self.spend(sum(map(len, words[0])))
                lines = [[[word] for word in line] for text in words[0] for line in _commands(text)]
            for line in lines:
                plain = [_shell_word(values[0]) for values in line]
                kind, script = needs.command(plain) or ("", "")
                named = line[plain.index(script)] if script in plain else [script]  # or inside one of the words
                for value in named if kind == "file" else ():
                    if value.startswith(_ROOT):
                        self.add_file(i, value, "loads")
                    elif _shell_word(value) and value.endswith(_RUNNABLE) and folder is not None:
                        self.add_file(i, value, "runs", folder=folder, others=others)

        def option_folder(self, start, end, base):
            """The folder that the value of an option names, or None if it is not known."""
            values = self.values(start, end)
            folder = _located(values[0], base) if len(values) == 1 else None
            return None if folder is None or _HOLE in folder else folder

        # What else the file does with a place.

        def effects(self):
            """Places that are changed, each with the call, places tested for, and where others get one, by function."""
            changed, tested, given = [], [], {}
            asked = {(place, i) for _, place, i in self.needed}
            for opener in self.openers:
                name = self.at(opener - 1)
                if self.at(opener) != "(" or not self.is_name(opener - 1) or name in _HARMLESS:
                    continue
                starts, words, line = name in _STARTS, _words(name), self.command_line(opener)
                harmless = words & {"mkdir", "mkdirp"} or line.partition(" ")[0] == "git"
                places = list(self.arguments(opener, starts, bool(words & _ON_FOLDERS)))
                if needs.builds(line) and (starts or self.hands_on(opener, line)) and all(
                        place in self.above for keys, _, place, _ in places if "cwd" in keys):
                    self.hand_over(given, None, opener, self.pair[opener])  # It may write anything anywhere.
                for keys, first, place, plain in places:
                    if (place, first) in asked or (place, opener - 1) in asked or place == self.path:
                        continue
                    own = place in self.above
                    copied = words & _COPIES and keys[0] == "0"
                    if not own and (starts or _words(" ".join(keys)) & _OUTPUT_WORDS or (words & _CHANGES and not copied)):
                        changed.append((place, opener - 1))
                    elif words & _TESTS:
                        tested.append(place)
                    elif not (copied or plain or (own and harmless)):
                        self.hand_over(given, place, opener, self.pair[opener])
            for first, last in self.tagged_commands():
                self.hand_over(given, None, first, last)
            return changed + [(place, -1) for place in self.outputs()], tested, given

        def hand_over(self, given, place, first, last):
            """Note where the first call ends that gets this place, for each function that has such a call."""
            ends, scope = given.setdefault(place, {}), self.scope(first)
            ends[scope] = min(last, ends.get(scope, last))

        def hands_on(self, opener, line):
            """Does a function that is not known get a command line to run?"""
            return (needs.is_command(line) and needs.runs_commands(self.at(opener - 1))
                    and self.at(self.chain_start(opener - 1) - 1) != "new")

        def tagged_commands(self):
            """The first and the last token of each build in a tagged template, like $`npm run build`."""
            for last, (kind, text, _) in enumerate(self.tokens):
                if kind in ("str", "template") and needs.is_command(text) and needs.builds(text):
                    first = last
                    for _ in range(text.count(_HOLE)):
                        first = self.pair.get(first - 1, first)
                    if self.at(first - 1) == ")" or (self.is_name(first - 1) and self.at(first - 1) not in _KEYWORDS):
                        yield first - 1, last

        def command_line(self, opener):
            """What is known of the command in the first two arguments, as exec() and spawn() take it."""
            ranges = self.items(opener)[:2]
            ranges = [part for first, last in ranges for part in (self.items(first) if self.at(first) == "[" else [(first, last)])]
            return " ".join(value for first, last in ranges if self.at(first) != "{" for value in self.values(first, last))

        def outputs(self):
            """Places under a key like `outfile`, whatever the object is used for."""
            for i, token in enumerate(self.tokens):
                if token.kind == "punct" or self.at(i + 1) != ":" or not _words(token.value) & _OUTPUT_WORDS:
                    continue
                found, first = [(token.value, i + 2, self.expression_end(i + 2))], i + 2
                if self.at(first) in ("{", "["):
                    objects = [first] if self.at(first) == "{" else [start for start, _ in self.items(first)]
                    found = [entry for start in objects if self.at(start) == "{" for entry in self.entries(start)]
                for key, start, end in found:
                    if _words(key or "") & _PLACE_WORDS and "public" not in _words(key):
                        places = (_located(value, self.texts_from or "") for value in self.values(start, end))
                        yield from (place for place in places if place and place not in self.above)

        def arguments(self, opener, starts, folders=False, above=()):
            """(keys, first token, place, plain) for each place among the arguments, also in literals and command lines.

            `plain` is text such as "tmp/a.js", or "tmp" for a call that has to do with `folders`. It counts from the
            root, if it is a path at all.
            """
            for key, first, last in self.entries(opener):
                keys = (*above, (key or "")[:_LONGEST_KEY])
                if self.at(first) in ("{", "[") and self.pair.get(first) == last - 1 and len(keys) < 6:
                    yield from self.arguments(first, starts, folders, keys)
                    continue
                for value in self.values(first, last) if first < last else ():
                    self.spend(10 + len(value))
                    for text in re.split(r"[\s\"';|&<>=]+", value) if starts else [value]:
                        place = _located(text, self.texts_from)
                        plain = place is None and (folders or posixpath.splitext(text)[1]) and len(text) < 200
                        place = _located(text, "") if plain else place
                        if place is not None:
                            yield keys, first, place, plain

        # Tool configuration.

        def settings(self):
            """(keys above it, folder that paths count from, start, end, alone) for each value in an object or a list."""
            context = {}
            for opener in self.openers:
                keys, folder = context.get(opener, ((), self.folder))
                entries, sign = self.entries(opener), self.at(opener)
                for key, first, last in entries if sign == "{" else ():
                    if key in _BASE_KEYS and self.at(first) != "true":
                        folder = self.option_folder(first, last, self.folder)
                for key, first, last in entries:
                    inner = (*keys, (key or "")[:_LONGEST_KEY])[-8:] if sign == "{" else keys
                    if sign != "(" and first < last and self.at(first) not in ("{", "["):
                        yield inner, folder, first, last, sign == "{" or len(entries) == 1
                    while first < last:
                        self.spend(1)
                        context[first] = inner, folder
                        first = self.pair.get(first, first) + 1

        def read_settings(self):
            tool = posixpath.basename(self.path).lstrip(".")
            for keys, folder, first, last, alone in self.settings():
                if _names_output(keys) or ("rules" in keys and tool.startswith(("eslint", "stylelint"))):
                    continue
                plain = tool.startswith(_TAKE_PLAIN_PATHS) and not _PLAIN_PATH_KEYS.isdisjoint(keys[-2:])
                for value in self.values(first, last):
                    if not _names_file(self.written(value), keys, plain):
                        continue
                    text = value.removeprefix("<rootDir>/")
                    bases = [folder] if text != value or folder is None else [folder, self.folder]
                    places = [_located(text, base) for base in bases]
                    paths = tuple(dict.fromkeys(path for place in places if place for path in _forms(place)))
                    if paths:
                        # Plugins may write to what their own options name. A list in moduleNameMapper has alternatives.
                        certain = _names_module(keys) or _TSCONFIG.fullmatch(value) is not None or plain
                        certain = certain and (alone or "moduleNameMapper" not in keys)
                        file = needs.File(self.tokens[first].line, paths, self.written(value), "names", certain=certain)
                        self.needed.append((file, paths[0], first))


    def _names_output(keys):
        """Is a value below these keys a place to write to, or a pattern?"""
        return any(_words(key) & _OTHER_WORDS for key in keys) or not _OTHER_KEYS.isdisjoint(keys[-1:])


    def _names_module(keys):
        """Does a value below these keys always name a module?"""
        return not _MODULE_KEYS.isdisjoint(keys[-1:]) or not _MODULE_TABLES.isdisjoint(keys[-2:-1])


    def _names_file(text, keys, plain):
        """Is a value below these keys a file that the tool loads?"""
        if _PATTERN_SIGNS.search(text) or not _BUILT.isdisjoint(text.split("/")):
            return False
        script = text.endswith(jsimports.SUFFIXES)
        if text.startswith(("<rootDir>/", "./", "../")) and (script or _names_module(keys)):
            return True
        plain = (plain and script) or (keys[-1:] == ("template",) and posixpath.splitext(text)[1])
        return _TSCONFIG.fullmatch(text) is not None or (bool(plain) and _PLAIN_PATH.fullmatch(text) is not None)


    def is_tool_config(path):
        """Is this the configuration of a test runner, a bundler, a linter or a similar tool?"""
        folder, _, name = path.rpartition("/")
        in_storybook = posixpath.basename(folder) == ".storybook" and name.endswith(jsimports.SUFFIXES)
        return in_storybook or _TOOL_CONFIG.fullmatch(name) is not None


    def _is_call(tokens, i):
        """Is the name at token i called, other than in a plain import?"""
        name, before, after = (jsimports._value(tokens, at) for at in (i, i - 1, i + 1))
        if name not in ("import", "require"):
            return after == "("
        if before in (*_DOTS, "function"):
            return False
        if after != "(":
            return name == "require" and [token.value for token in tokens[i + 1:i + 4]] == [".", "resolve", "("]
        plain = jsimports._string(tokens, i + 2) is not None and jsimports._value(tokens, i + 3) in (")", ",")
        return not plain and jsimports._value(tokens, i + 2) != ")"


    def _calls(tokens):
        """The name in each call that may need a file."""
        words, names = {token.value for token in tokens}, {"import", "require"}
        if words & _ANCHORS:
            names |= _ON_PLACES
        if words & {"child_process", "node:child_process"}:
            names |= _STARTS
        if words & _COMPONENT_FILES:
            names.add("Component")
        return [i for i, token in enumerate(tokens)
                if token.value in names and token.kind == "name" and _is_call(tokens, i)]


    def collect(path, tokens):
        """What a script needs besides its plain imports, as a needs.Found."""
        calls = _calls(tokens)
        if not calls and not is_tool_config(path):
            return needs.Found()
        try:
            reader = _Needs(path, tokens)
            reader.read(calls)
            return reader.found()
        except (RecursionError, _TooCostly):
            return needs.Found()


    def made_before(path, tokens):
        """Returns a function that tells whether the script makes a module, or hands its path to something, before a line loads it.

        Only require() and import() count. Plain imports run before all other code.
        """
        try:
            reader = _Needs(path, tokens)
            reader.read(_calls(tokens))
            changed, _, given = reader.effects()
        except (RecursionError, _TooCostly):
            return lambda line, place: False

        def before(line, place):
            for i, token in enumerate(tokens):
                opener = i + 3 if reader.at(i + 2) == "resolve" else i + 1
                if (token.value not in ("require", "import") or token.kind != "name" or reader.at(opener) != "("
                        or line not in (token.line, tokens[min(opener + 1, len(tokens) - 1)].line)):
                    continue
                scope = reader.scope(i)
                if any(other == place and cause >= 0 and not reader.comes_first(i, cause) for other, cause in changed) or any(
                        other != scope or end < i for other, end in given.get(place, {}).items()):
                    return True
            return False
        return before


    def made(path, tokens):
        """Repository paths of files and folders that a script makes, and of those it hands to something that may.

        For the configuration of a tool, these are the places that the tool writes to.
        """
        try:
            reader = _Needs(path, tokens)
            if is_tool_config(path):
                return set(reader.outputs()), set()
            reader.read(_calls(tokens))
            changed, _, given = reader.effects()
        except (RecursionError, _TooCostly):
            return set(), set()
        known = {None, *reader.above}
        return {place for place, _ in changed} - known, given.keys() - known

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
jsrefs = _load_jsrefs()
def _load_jsmembers():
    """Members of objects, classes, enums and types in JavaScript and TypeScript, and where they are used.

    For TypeScript also the number of arguments that functions take and that calls pass. JavaScript accepts any.

    There is no syntax tree. Only forms that the tokens show without doubt count. Anything else that a module
    defines is "open", so it may have any member, and anything else that it uses is left out.
    """
    from bisect import bisect
    from collections import defaultdict
    from functools import lru_cache
    import itertools
    import re
    from typing import NamedTuple



    _TYPED = (".ts", ".tsx", ".mts", ".cts")
    _CLOSES = {"(": ")", "[": "]", "{": "}", "${": "}"}
    _DECLARES = ("const", "let", "var", "using")
    # These words start a definition when a name and then one of the tokens come after them.
    _DEFINES = {"class": ("{", "extends", "implements"), "function": ("(",), "interface": ("{", "extends"),
                "type": ("=",), "enum": ("{",), "namespace": ("{", "."), "module": ("{", ".")}
    _ACCESS = ("public", "private", "protected", "readonly", "override")
    _MODIFIERS = (*_ACCESS, "static", "abstract", "declare", "accessor", "async", "get", "set")
    _OPERATORS = frozenset("+ - * / % & | ^ < > ? && ||".split())
    _COMPOUND = {"", "+", "-", "*", "/", "%", "&", "|", "^", "**", "<<", ">>", ">>>", "&&", "||", "??"}
    # An expression or a type cannot end with these words, and a line that starts with the others continues one.
    _UNFINISHED = frozenset("return typeof instanceof in of new delete throw case do else yield await default "
                            "extends implements is as satisfies keyof infer asserts".split())
    _CONTINUES = ("in", "instanceof", "of", "as", "satisfies", "extends", "implements", "is")
    _ALSO_NAMES = ("as", "in", "is", "of")
    _BINDS_TIGHTER = frozenset("+ - * / % & | ^ < > in instanceof".split())
    _CONDITIONS = ("if", "while", "for", "switch", "with", "await")
    _SAME_MEMBERS = ("Readonly", "Partial", "Required")
    _RETURNS_IT = ("freeze", "seal", "preventExtensions")
    # The name of a whole module, as `import *` gives it and as require() does.
    _NAMESPACE, _REQUIRED = "*", "module.exports"
    WHOLE = (_NAMESPACE, _REQUIRED)
    _ADDS_MEMBERS = re.compile(r"_*(?:deep)?(?:assign|define|extend|merge|inherit|augment|setproto|proxy)|.*mixin", re.I)
    _ASKS_FOR_NAME = re.compile(r"has|property|respond", re.I)
    _EXPECTS_NOTHING = re.compile(r"undefined|null|defined|exist|falsy|truthy|isfunction|isnil", re.I)
    _TYPE_GUARD = re.compile(r"(?:is|assert)[A-Z]")
    _ASSERTS = ("expect", "assert", "should", "chai")
    _FAILS = re.compile(r"(?:to)?throws?(?:error\w*)?|reject(?:s|ed|edwith)?", re.I)
    _LACKS_MEMBER = re.compile(r"not a (?:function|constructor)|undefined|null|cannot read", re.I)
    _UNCHECKED = re.compile(r"(?://|/\*)[ \t*]*@ts-(?:ignore|expect-error|(nocheck))\b")
    _TAKES_MEMBERS = ("new", "extends", "of", "in", "instanceof", "...")
    _EXPECTS_TYPE_ERROR = ("expectError", "expectTypeOf")
    # What can come after type arguments in an expression. After anything else they may have been two comparisons.
    _AFTER_TYPES = ("(", ")", ",", ".", "[", "|", "&", "")
    _BEFORE_MEMBER = ("{", "}", ";", ",", "function", "@", *_MODIFIERS)
    # A comparison with `>` can go on with these, but type arguments cannot.
    _AFTER_A_VALUE = frozenset("+ - * / % ^ ! ~ ++ --".split())
    # What every object or function has, and `then`, which `await` looks for on anything.
    _COMMON = frozenset("then constructor prototype length name arguments caller call apply bind toString toLocaleString "
                        "valueOf hasOwnProperty isPrototypeOf propertyIsEnumerable __proto__ __defineGetter__ "
                        "__defineSetter__ __lookupGetter__ __lookupSetter__".split())
    _FARTHEST = 500
    _MOST_STARS = 2000  # star exports that are followed for one name
    _MOST_BASES = 10
    _DEEPEST = 5  # members of members that are looked at
    _MOST_OVERLOADS = 50


    class Given(NamedTuple):
        """The arguments of a call. `new` says whether it makes an instance."""
        count: int
        new: bool = False


    class Shape(NamedTuple):
        """The members of one thing. When it is `open` it may have others.

        A base is a name in the same module, or (spec, name) for an imported one.
        """
        members: frozenset
        bases: tuple = ()
        open: bool = False


    class Members(NamedTuple):
        """What a module defines, exports and uses. An object that is a member of another is defined as "outer.inner".

        `exported` has the local name of each export, and `origins` the (spec, name) of one that another module
        defines. `unsure` are names that the module sets on something it does not say. Nothing that it defines
        certainly lacks them. `checked` has each (owner, member) that TypeScript code tests, and `needed` the first line
        where the code needs more than the value of one and does not handle the failure. See needs_more().
        `signatures` has the fewest and the most arguments that each overload of (thing, member) takes, where "" stands
        for the thing itself and None for what is not known. It is empty for a class without a constructor of its own.
        `twofold` are names of constants that stand for something else as a type, as those of an enum do, and `valued`
        has each (owner, member) that is only asked of values with such a type.
        """
        defined: dict
        exported: dict
        origins: dict
        stars: tuple
        uses: tuple
        unsure: frozenset = frozenset()
        checked: frozenset = frozenset()
        needed: dict = {}
        signatures: dict = {}
        twofold: frozenset = frozenset()
        valued: frozenset = frozenset()

        @property
        def own(self):
            """Names that the module defines rather than imports."""
            return {*self.defined, *self.exported}


    class _Draft(NamedTuple):
        """A shape that is still being read. None among its members or bases means that it may have any member.

        "" among its bases stands for a type that cannot be read.
        """
        members: set
        bases: list


    class _Unbalanced(Exception):
        """Some bracket has no partner, so the tokens cannot be trusted."""


    def _only(values):
        return next(iter(values)) if len(values) == 1 else None


    class _Source:
        """The tokens of a file with every bracket paired. In `words` a literal is '"', so that none looks like code."""

        def __init__(self, path, tokens):
            self.count = len(tokens)
            self.tokens = [*tokens, *[jsimports.Token("", "", 0)] * 8]
            self.words = [value if kind in ("name", "punct", "") else '"' for kind, value, _ in self.tokens]
            self.typed = path.endswith(_TYPED)
            self.partner = [-1] * len(self.words)
            self.around = [-1] * len(self.words)
            self.tried = [False] * len(self.words)
            self.pair()

        def pair(self):
            """Find the partner of each bracket, and for each token the bracket and any `try` around it."""
            opened, angles, tries = [-1], [[]], 0
            for i in range(self.count):
                word = self.words[i]
                while angles[-1] and self.breaks(i) and self.complete(angles[-1][-1] - 1):
                    angles[-1].pop()  # the line ends with a comparison, as in `low = a < b`
                if word in (")", "]", "}"):
                    start = opened.pop()
                    if start < 0 or _CLOSES[self.words[start]] != word:
                        raise _Unbalanced
                    angles.pop()
                    self.partner[start], self.partner[i] = i, start
                    tries -= self.words[start] == "{" and self.words[start - 1] == "try"
                self.around[i], self.tried[i] = opened[-1], tries > 0
                if word in _CLOSES:
                    opened.append(i)
                    angles.append([])
                    tries += word == "{" and self.words[i - 1] == "try"
                elif self.typed and word == "<":
                    angles[-1].append(i)
                elif word == ">" and angles[-1]:
                    # A value comes next in `a < b, c = d > e`, but not after type arguments.
                    start, (kind, value, line) = angles[-1].pop(), self.tokens[i + 1]
                    if (kind in ("punct", "") or line > self.tokens[i].line or value in _CONTINUES) and (
                            value not in _AFTER_A_VALUE or kind != "punct"):
                        self.partner[start], self.partner[i] = i, start
                elif word in (";", ":", "&&", "||"):
                    angles[-1].clear()
            if len(opened) > 1:
                raise _Unbalanced

        def is_name(self, i):
            return self.tokens[i].kind == "name"

        def after(self, i):
            """The token after i, or after the bracket that opens at i."""
            return max(self.partner[i], i) + 1

        def split(self, start, end, separators=","):
            """The parts between separators, as (start, end). Those inside brackets and empty parts do not count."""
            i = start
            while i < end:
                if self.words[i] in separators:
                    if start < i:
                        yield start, i
                    start = i + 1
                i = self.after(i)
            if start < end:
                yield start, end

        def parts(self, opening):
            return self.split(opening + 1, self.partner[opening])

        def complete(self, i):
            """Can an expression or a type end with token i?"""
            kind, value, _ = self.tokens[i]
            if kind == "punct":
                return value in (")", "]", "}", "++", "--", "!") or (value == ">" and self.typed)
            return kind != "" and (kind != "name" or value not in _UNFINISHED or self.words[i - 1] == ".")

        def breaks(self, i, starts="@"):
            """Does a line break before token i end what came before it?"""
            kind, value, line = self.tokens[i]
            if self.tokens[i - 1].line >= line or not self.complete(i - 1):
                return False
            return value in starts if kind == "punct" else kind != "name" or value not in _CONTINUES

        def begins(self, i, valued):
            """Is a word like `as` that starts a line the name of a member, rather than more of what came before?"""
            word, following = self.words[i], self.words[i + 1]
            if word not in _CONTINUES or self.tokens[i - 1].line >= self.tokens[i].line or not self.complete(i - 1):
                return False
            if following in ("(", "<") and word in _ALSO_NAMES:
                # `a = b` and then `in (c)` are one expression, unless a body follows.
                return not valued or word in ("is", "of") or self.words[self.after(i + 1)] in ("{", ":")
            return following in (":", "?", "=", "!", ";", ",")

        def ends(self, i):
            """Is an expression complete before token i?"""
            return self.words[i] in ("", ";", ",", ")", "]", "}") or self.breaks(i)

        def assigned(self, i):
            """Where the value starts if an assignment operator stands at i, else 0."""
            j = i
            while self.words[j] in _OPERATORS and self.partner[j] < 0:
                j += 1
            if self.words[j] == "=" != self.words[j + 1] and "".join(self.words[i:j]) in _COMPOUND:
                return j + 1
            return i + 1 if self.words[i] in ("++", "--") else 0

        def undecorated(self, i, end):
            """The first token after any decorators in tokens i..end-1."""
            while i < end and self.words[i] == "@":
                i = self.after(i + 1)
                while self.words[i] == ".":
                    i += 2
                while self.words[i] in ("<", "(") and self.partner[i] > i:
                    i = self.after(i)
            return i

        def entries(self, brace):
            """The members in a class or type body. One ends at ";" or ",", at a line break or with its own body."""
            end = self.partner[brace]
            i = start = brace + 1
            valued = False
            while i < end:
                word = self.words[i]
                if word in (";", ",") or (i > start and (self.breaks(i, "@" if valued else "@[*") or self.begins(i, valued))):
                    if start < i:
                        yield start, i
                    start, valued = i + (word in (";", ",")), False
                valued |= word == "="
                own_body = word == "{" and i > start and not valued and self.complete(i - 1)
                i = self.after(i)
                if own_body:
                    yield start, i
                    start = i
            if start < end:
                yield start, end

        def member(self, start, end):
            """The name of the member in tokens start..end-1, and its token.

            It is "" when nobody can ask for it by name, and None when it cannot be read.
            """
            i = first = self.undecorated(start, end)
            while i < end - 1 and (self.words[i] == "*" or (self.words[i] in _MODIFIERS and (
                    self.tokens[i + 1].kind != "punct" or self.words[i + 1] in ("[", "*", "{")))):
                i += 1
            kind, value, _ = self.tokens[i]
            following = self.after(i)
            if i >= end or self.words[i] == "{" or (i == first and self.words[i] in ("(", "<")) or (
                    self.words[i:i + 3] == ["[", "Symbol", "."]):
                return "", i
            if self.words[i] == "[" and following == i + 3 and self.tokens[i + 1].kind == "str":
                kind, value, _ = self.tokens[i + 1]
            if kind not in ("name", "str", "num") or (
                    following < end and self.words[following] not in (":", "(", "<", "=", "?", "!")):
                return None, i
            return value, i

        def target(self, start, end):
            """In `name?: T = value`: where the type starts and ends, and where the value starts.

            Without a type that is 0, and without a value an empty token.
            """
            i = self.after(start)
            i += self.words[i] in ("?", "!")
            typed = i + 1 if self.typed and self.words[i] == ":" and i < end else 0
            while i < end and self.words[i] != "=":
                i = self.after(i)
            return typed, i, i + 1 if i < end else self.count

        def declarators(self, i):
            """The parts of `a = 1, b: T = 2` from token i on, as (start, end)."""
            start = i
            while self.words[i] not in ("", ";", ")", "]", "}") and (i == start or not self.breaks(i)) and (
                    self.words[i] not in _DECLARES or self.words[i - 1] == "as"):
                i = self.after(i)
            return self.split(start, i)

        def pattern(self, opening):
            """What a destructuring pattern takes, as (property, target, has it a default?)."""
            for start, end in self.parts(opening):
                key = None
                if self.words[start] == "...":
                    start += 1
                elif self.words[opening] == "{":
                    key = self.tokens[start].value if self.words[start] != "[" else None
                    if self.words[self.after(start)] == ":":
                        start = self.after(start) + 1
                yield key, start, self.after(start) != end

        def body(self, i):
            """Where the body of a function starts if the bracket at i holds its parameters, else 0."""
            end = self.partner[i] + 1
            if self.words[end] == ":":
                end += 1
                while self.words[end] not in ("", "=>", ";", ":", ",", "=", ")", "]", "}") and not (
                        self.words[end] == "{" and self.complete(end - 1)) and not self.breaks(end):
                    end = self.after(end)
            found = self.words[end] == "=>" or (self.words[end] == "{" and self.words[i - 1] not in _CONDITIONS)
            return end if found else 0

        def function(self, i):
            """The bracket with the parameters if the expression at i is a function and nothing else, or -1."""
            i += self.words[i] == "async"
            named = self.words[i] == "function"
            if named:
                i += 1 + (self.words[i + 1] == "*")
                i += self.is_name(i)
            i = self.after(i) if self.words[i] == "<" else i
            body = self.body(i) if self.words[i] == "(" else 0
            return i if body and (self.ends(self.after(body)) if named else self.words[body] == "=>") else -1

        def type_parameters(self, i):
            """The names in `<T, const U extends V>` at i, if there is such a list."""
            starts = [start for start, _ in self.parts(i)] if self.words[i] == "<" and self.partner[i] > i else ()
            return {self.words[i + 1] if self.words[i] in ("const", "in", "out") and self.is_name(i + 1) else self.words[i]
                    for i in starts}

        def arity(self, opening, generic):
            """The fewest and the most arguments that the parameters in a bracket take, or None if that is not certain.

            None as the most stands for any number. `generic` are the type parameters of the class around it.
            """
            least = most = 0
            generic = generic, self.type_parameters(self.partner[opening - 1])
            for start, end in self.parts(opening):
                while self.words[start] in _ACCESS and self.is_name(start + 1):
                    start += 1
                if self.words[start] == "...":
                    return least, None
                typed, stop, _ = self.target(start, end)
                if self.words[start] == "@" or any(
                        self.partner[i] < 0 or (i > stop and self.words[self.after(i)] not in _AFTER_TYPES)
                        for i in self.walk(start, end) if self.words[i] in ("<", ">")):
                    return None
                if self.words[start] != "this":
                    most += 1
                    if stop == end and self.words[self.after(start)] != "?" and not (typed and self.may_be_void(typed, end, generic)):
                        least = most
            return least, most

        def walk(self, start, end):
            """The tokens from start to end-1 without those inside brackets."""
            while start < end:
                yield start
                start = self.after(start)

        def may_be_void(self, start, end, generic):
            """Can an argument of this type be left out? `void` says so, and a type parameter may stand for it."""
            for start, end in self.split(start, end, "|"):
                word = next((self.words[i] for i in self.walk(start, end) if self.words[i] in ("=>", "void", "extends")), "")
                if word == "=>":
                    return False  # The rest is what a function returns.
                plain = self.words[start] == "{" or self.words[end - 2:end] == ["[", "]"]
                if word or not (plain or all(names.isdisjoint(self.words[start:end]) for names in generic)):
                    return True
            return False

        def named(self, i):
            """The name `Y` or `ns.Y` at i, or None, and the token after it and any type arguments."""
            name, end = self.words[i] if self.is_name(i) else None, i + 1
            if name and self.words[end] == "." and self.is_name(end + 1):
                name, end = f"{name}.{self.words[end + 1]}", end + 2
            return name, self.after(end) if self.words[end] == "<" else end

        def made(self, i):
            """The class that `new` at i makes an instance of, and the token after the expression."""
            name, end = self.named(i + 1)
            return name, self.after(end) if self.words[end] == "(" else end

        def typename(self, start, end):
            """The name `Y` or `ns.Y` if tokens start..end-1 are nothing else than that and its type arguments."""
            name, stop = self.named(start)
            return name if stop == end else None

        def types(self, start, end):
            """The parts of a union or an intersection, apart from null and undefined, as (start, end)."""
            for start, end in self.split(start, end, "|&"):
                while self.words[start] in _SAME_MEMBERS and self.partner[start + 1] == end - 1:
                    start, end = start + 2, end - 1
                start += self.words[start] == "typeof"
                if self.typename(start, end) not in ("null", "undefined"):
                    yield start, end


    class _Reader(_Source):
        """Reads a file from start to end.

        Scopes are not told apart, so everything that binds a name has to agree. `meanings` has what each name stands
        for: (spec, name) for an imported thing, "Y" or "ns.Y" for an instance of that class or type, "" for nothing
        yet, and None when that is not known. `this.name` is "this.5.name" there, if token 5 opens the class.
        """

        def __init__(self, path, tokens, text):
            super().__init__(path, tokens)
            self.meanings, self.annotated = defaultdict(set), set()
            self.settled = set()  # tokens before an "=" that does not assign, and classes and patterns already read
            self.places = defaultdict(list)
            self.drafts, self.declared = defaultdict(lambda: _Draft(set(), [])), defaultdict(set)
            self.local = _Draft(set(), [])  # stands for everything that other files cannot name
            self.bodies, self.added = [], []  # the objects and classes that they can, and what is set on `this`
            self.owners = {-1: -1}  # for a bracket, the body of the class or function that `this` belongs to in it
            self.bases, self.named_bodies = {}, defaultdict(set)
            self.exports, self.stars, self.exporting = defaultdict(set), [], -1
            self.literals, self.patterns, self.decorated = [], [], False
            self.tested, self.replaced, self.unsure = set(), set(), set()
            self.unpacked, self.needed = set(), {}  # values that a pattern takes apart
            self.nested, self.refilled = set(), set()  # members read as things, and things whose members may be replaced
            self.asked = defaultdict(list)  # {(body, member, is it asked of super?): tokens} for members of `this`
            self.titles, self.contents = {}, defaultdict(set)  # what a class has itself, by its name or else by its body
            self.functions = defaultdict(list)  # {(thing, member): (is it static?, bracket with its parameters, type parameters)}
            self.defined_here = set()  # names of members in the bodies of classes and interfaces
            self.mistaken = [False] * len(self.words)  # Is it in a test that expects an error of the compiler?
            self.unchecked, self.strict = self.silenced(text)
            self.expect_failures()
            for i in range(self.count):
                self.read(i, self.tokens[i].kind, self.words[i], self.words[i - 1])

        def read(self, i, kind, word, before):
            if kind == "name" and before in (".", "?."):
                self.read_member(i, word)
            elif kind == "name":
                self.read_name(i, word, before)
            elif kind == "str":
                self.read_string(i)
            elif word == "(" and (body := self.body(i)):
                self.read_parameters(i)
                own = self.around[i] not in self.bases or self.words[i + 1:i + 3] == ["this", ":"]
                if self.words[body] == "{" and before != "catch" and own:
                    self.owners[body] = body
            elif word == "=>" and self.is_name(i - 1) and self.words[i - 2] not in (".", "|", "&", "is", "typeof") and (
                    self.words[i - 3:i - 1] != [")", ":"]):
                self.bind(before, None)
            elif word == "=" and (before == "}" or (before == "]" and not self.complete(self.partner[i - 1] - 1))):
                if i - 1 not in self.settled:
                    self.unpacked.add(i + 1)
                self.bind_pattern(self.partner[i - 1])  # `({ a } = value)` or `[a, b] = pair`, but not `list[a] = value`
            elif word == "@" and not self.typed and self.around[i] < 0:
                self.decorated = True

        def silenced(self, text):
            """The lines where comments silence the compiler, and whether it checks the members of types elsewhere."""
            matches = list(_UNCHECKED.finditer(text)) if self.typed else []
            found, line, last, lines = set(), 1, 0, [token.line for token in self.tokens[:self.count]] if matches else []
            for match in matches:
                if match.group(1):
                    return set(), False
                line, last = line + text.count("\n", last, match.end()), match.end()
                following = bisect(lines, line)
                found.update(lines[following:following + 1])
            return found, self.typed

        def expect_failures(self):
            """Mark functions that a test expects to fail, as in `expect(() => a.b()).toThrow()`, like a `try` block."""
            for i in range(1, self.count):
                callee = self.partner[i - 1] - 1 if self.words[i - 1] == ">" else i - 1
                if self.words[i] == "(" and self.words[callee] in _EXPECTS_TYPE_ERROR and not self.mistaken[i]:
                    self.mistaken[i:self.partner[i]] = [True] * (self.partner[i] - i)
                if self.words[i] == "(" and self.words[i - 1] in ("expect", "throws", "rejects") and not self.tried[i]:
                    start, end = next(self.parts(i), (i, i))
                    if self.deferred(start) and self.fails(i):
                        self.tried[start:end] = [True] * (end - start)

        def fails(self, i):
            """Is the function that the call at i gets first expected to throw what a missing member throws?"""
            parts = list(itertools.islice(self.parts(i), 2))
            if self.words[i - 1] == "expect":
                end, names = self.partner[i] + 1, []
                while self.words[end] == "." and self.is_name(end + 1) and len(names) < 5:
                    names.append(self.words[end + 1])
                    end += 2
                if "not" in names or not any(map(_FAILS.fullmatch, names)) or self.words[end] != "(":
                    return False
                parts = [(), *self.parts(end)]
            kind, value, _ = self.tokens[parts[1][0]] if len(parts) > 1 else ("regex", "", 0)
            return value in ("Error", "TypeError") or kind == "regex" or (kind == "str" and bool(_LACKS_MEMBER.search(value)))

        def deferred(self, i):
            """Does a function start at token i?"""
            i += self.words[i] == "async"
            return self.words[i] == "function" or self.words[i + 1] == "=>" or (self.words[i] == "(" and self.body(i) > 0)

        def owner(self, i):
            """The body of the class or function that `this` belongs to at token i, or -1."""
            passed, i = [], self.around[i]
            while i not in self.owners:
                passed.append(i)
                i = self.around[i]
            self.owners.update(dict.fromkeys(passed, self.owners[i]))
            return self.owners[i]

        def this(self, i):
            """What comes before a name in `meanings` when it is a member of `this` at token i."""
            return f"this.{self.owner(i)}."

        def content(self, body):
            """The members that a class has itself, with None for any. Declarations with one name add up."""
            return self.contents[self.titles.get(body, body)]

        def read_member(self, i, word):
            value = self.assigned(i + 1)
            if self.words[i - 2] in ("this", "super"):
                self.asked[self.owner(i), word, self.words[i - 2] == "super"].append(i)
            if self.words[i - 2] == "this":
                name = self.this(i) + word
                self.places[name].append(i)
                if value:
                    self.bind(name, self.meaning(value), again=True)
            elif word == "exports" and self.words[i - 2] == "module":
                self.read_commonjs(i - 2, i + 1)
            elif value and (self.words[i - 3] in (".", "?.") or not self.is_name(i - 2)):
                self.unsure.add(word)

        def read_name(self, i, word, before):
            if word == "this":
                change, title = self.change(i, i + 1), self.titles.get(self.owner(i))
                self.added.append((i, change))
                if change != "":
                    self.content(self.owner(i)).add(change)
                if change is None and title:
                    self.refilled.add(title)
                elif title and self.words[i + 1] == "." and self.is_name(i + 2):
                    self.note_changes(i, i + 3, f"{title}.{self.words[i + 2]}")
                return
            self.places[word].append(i)
            if i in self.settled:
                return
            top = self.around[i] < 0
            if word in _DECLARES and before not in ("as", "<", ",") and self.words[i + 1] != "enum":
                self.read_variables(i, top)
            elif word == "import" and top:
                self.read_import(i + 1)
            elif word == "export" and top:
                self.read_export(i + 1)
            elif word == "exports":
                self.read_commonjs(i, i + 1)
            elif word in _DEFINES:
                self.read_definition(i, word)
            if self.words[i + 1:i + 3] == [".", "prototype"]:
                self.drafts[word].members.update({self.change(i, i + 3)} - {""})
            elif word not in ("exports", "module"):
                self.note_changes(i, i + 1, word)
            value = self.assigned(i + 1)
            if value:
                self.bind(word, self.meaning(value), again=True)
            elif self.words[i + 1] in ("of", "in") and self.words[i - 2] in ("for", "await"):
                self.bind(word, None)

        def note_changes(self, start, end, title):
            """Note what the code does to the thing in tokens start..end-1, and to its members if their names follow."""
            for _ in range(_DEEPEST):
                change = self.change(start, end)
                if change != "":
                    self.drafts[title].members.add(change)
                if change is None:
                    self.refilled.add(title)
                if self.words[end] != "." or not self.is_name(end + 1):
                    break
                title, end = f"{title}.{self.words[end + 1]}", end + 2

        def read_string(self, i):
            """Note a member that is asked for by name, and a module that the file puts something else in place of."""
            text, call = self.tokens[i].value, self.around[i]
            callee = self.words[call - 1] if self.words[call] == "(" and self.is_name(call - 1) else ""
            if self.words[i + 1] == "in" or _ASKS_FOR_NAME.search(callee):
                self.tested.add(text)
            elif self.words[i - 1] == "module" or (
                    callee and call == i - 1 and (self.words[i + 1] == "," or self.words[call - 2] == "(")):
                self.replaced.add(text)

        def bind(self, name, meaning, again=False):
            """Note what a name stands for. When it is assigned again, an annotation still holds and null says nothing."""
            if again:
                if name in self.annotated or meaning == "":
                    return
                self.meanings[name].discard("")
            if len(self.meanings[name]) < 3:
                self.meanings[name].add(meaning)

        def bind_pattern(self, opening, module=None):
            """Bind the names in a destructuring pattern. If it takes them from a whole module, they are imported."""
            pending = [opening]
            while pending:
                opening = pending.pop()
                if self.partner[opening] in self.settled:
                    continue
                self.settled.add(self.partner[opening])
                for key, i, absent in self.pattern(opening):
                    if self.words[i] in ("{", "["):
                        pending.append(i)
                    elif self.is_name(i) and self.words[i + 1] in (",", "=", "]", "}"):
                        self.bind(self.words[i], (module, key) if module and key and not absent else None)
                module = None

        def bind_target(self, start, end, scope="", default=False):
            """Bind what `name: T = value` or `{ a, b: c } = value` declares.

            Return whether there is a type, what the whole stands for, and where the value starts.
            """
            typed, stop, value = self.target(start, end)
            if typed:
                types = list(self.types(typed, stop))
                meaning = self.typename(*types[0]) if len(types) == 1 else None
            else:
                meaning = None if default else self.meaning(value)
            if typed and self.words[value] == "{" and self.ends(self.after(value)):
                self.literals.append((meaning, value))
            if self.is_name(start):
                self.bind(scope + self.words[start], meaning)
                if typed:
                    self.annotated.add(scope + self.words[start])
            elif self.words[start] in ("{", "["):
                self.unpacked.add(value)
                self.bind_pattern(start, meaning[0] if isinstance(meaning, tuple) and meaning[1] in WHOLE else None)
                if self.typed:
                    self.patterns.append((start, meaning if typed else None, value))
            self.settled.add(stop - 1)
            return typed, meaning, value

        def bind_type_parameters(self, i):
            if self.words[i] == "<":
                for start, _ in self.parts(i):
                    self.bind(self.words[start], None)

        def meaning(self, i):
            """What the expression at i gives."""
            words, name = self.words, _REQUIRED
            if words[i] in ("", "null", "undefined"):
                return "" if self.ends(i + 1) else None
            if words[i] == "new":
                name, end = self.made(i)
                return name if self.ends(end) else None
            if words[i:i + 2] == ["await", "import"]:
                i, name = i + 1, _NAMESPACE
            if words[i] not in ("require", "import") or words[i + 1:i + 4] != ["(", '"', ")"]:
                return None
            end = i + 4
            if words[end] == ".":
                name, end = words[end + 1], end + 2
            return (self.tokens[i + 2].value, name) if self.ends(end) else None

        def read_parameters(self, i):
            self.bind_type_parameters(self.partner[i - 1])
            for start, end in self.parts(i):
                start = first = self.undecorated(start, end)
                while self.words[start] in _ACCESS and self.is_name(start + 1):
                    start += 1
                self.bind_target(start + (self.words[start] == "..."), end, default=True)
                if start > first:
                    self.bind_target(start, end, self.this(i), default=True)
                    self.added.append((i, self.words[start]))
                    self.content(self.owner(i)).add(self.words[start])

        def declare(self, i, name):
            """The draft for what the declaration at i introduces. Declarations with one name add up."""
            if self.around[i] >= 0:
                return self.local
            if i == self.exporting:
                self.exports[name].add(name)
            self.declared[name].add(self.words[i])
            return self.drafts[name]

        def read_variables(self, i, top):
            for start, end in self.declarators(i + 1):
                typed, meaning, value = self.bind_target(start, end, default=self.words[self.after(start)] in ("of", "in"))
                if top and self.is_name(start):
                    draft = self.declare(i, self.words[start])
                    if typed and meaning != "Record":
                        draft.bases.append(meaning)
                    elif not isinstance(meaning, tuple):
                        self.read_value(draft, value, "" if typed else self.words[start])

        def read_definition(self, i, word):
            """Read a class, function, interface, type, enum or namespace, if the word at i is that keyword."""
            token = i + 1 + (self.words[i + 1] == "*")
            following = self.after(token + 1) if self.words[token + 1] == "<" else token + 1
            if word == "class" and self.words[token] in _DEFINES["class"]:
                self.read_class(i, self.local)
                return
            if not self.is_name(token) or self.words[following] not in _DEFINES[word]:
                return
            self.bind(self.words[token], None)
            self.bind_type_parameters(token + 1)
            draft = self.declare(i, self.words[token])
            if word == "function" and draft is not self.local:
                self.functions[self.words[token], ""].append((False, following, frozenset()))
            if word in ("class", "interface"):
                if self.decorated:
                    draft.members.add(None)  # a decorator can add members, though not in TypeScript
                    self.decorated = False
                self.read_class(i, draft, "" if draft is self.local else self.words[token])
            elif word == "enum":
                for part in self.parts(following):
                    name, token = self.member(*part)
                    self.settled.add(token)
                    draft.members.add(name)
            elif word == "type":
                self.settled.add(token)
                self.read_type(draft, following + 1)
            else:
                draft.members.add(None)

        def read_type(self, draft, start):
            """Add the members of the type that starts there. In a union or an intersection any part may have them."""
            end = start
            while self.words[end] not in ("", ";", "=", ")", "]", "}") and (end == start or not self.breaks(end)):
                end = self.after(end)
            for start, end in self.types(start, end):
                if self.words[start] == "{" and self.after(start) == end:
                    draft.members.update(self.member(*part)[0] for part in self.entries(start))
                else:
                    draft.bases.append(self.typename(start, end) or "")

        def read_class(self, i, draft, title=""):
            """Read a class or interface and return the token after it. The members of a class are bound as `this.name`."""
            self.settled.add(i)
            header, brace = {}, i + 1
            while self.words[brace] != "{":
                word = self.words[brace]
                if word in ("", ";", ":", "=", ")", "]", "}", "class", "interface") or (
                        word == "<" and self.partner[brace] < 0):
                    draft.members.add(None)
                    return i
                header[word] = brace
                brace = self.after(brace)
            if draft is not self.local:
                self.bodies.append((draft, brace))
            bases = [self.typename(*part) for part in self.split(header.get("extends", brace) + 1, header.get("implements", brace))]
            draft.bases.extend(bases)
            self.owners[brace], self.bases[brace] = brace, bases[0] if bases else None
            self.named_bodies[self.words[i + 1]].add(brace)
            if self.words[i + 1] not in _DEFINES["class"]:
                self.titles[brace] = self.words[i + 1]
            generic, decorated = frozenset(self.type_parameters(i + 1) | self.type_parameters(i + 2)), False
            if title and self.words[i] == "class":
                self.functions[title, "constructor"] += [(False, -1, generic)] * self.is_decorated(i)
            for start, end in self.entries(brace):
                name, token = self.member(start, end)
                draft.members.add(name)
                self.content(brace).add(name)
                self.defined_here.add(token)
                decorated |= self.words[start] == "@"
                if title and name and self.words[i] == "class":
                    opening = -1 if decorated else self.parameters(start, token, end)
                    self.functions[title, name].append(("static" in self.words[start:token], opening, generic))
                decorated &= not name  # The decorators of a member can stand on a line of their own.
                if self.words[i] == "class" and token < end and self.is_name(token):
                    typed, _, value = self.bind_target(token, end, f"this.{brace}.", default=self.words[token + 1] in ("(", "<"))
                    if title and not typed and value < end and "static" in self.words[start:token]:
                        self.read_inner(title, name, value)
            return self.after(brace)

        def is_decorated(self, i):
            """Is there a decorator before the class at token i?"""
            while self.words[i - 1] in ("export", "default", "abstract", "declare"):
                i -= 1
            i -= 1
            while self.words[i] in (")", ">") and self.partner[i] >= 0:
                i = self.partner[i] - 1
            while self.words[i - 1] == ".":
                i -= 2
            return self.words[i - 1] == "@"

        def parameters(self, start, token, end):
            """The bracket with the parameters of the member that is named at `token`, or -1 for anything but a function."""
            if self.words[token - 1] in ("get", "set") and token > start:
                return -1
            i = self.after(token)
            if self.words[i] in ("(", "<"):
                i = self.after(i) if self.words[i] == "<" else i
                return i if self.words[i] == "(" and i < end else -1
            return self.function(i + 1) if self.words[i] in (":", "=") and i < end else -1

        def read_inner(self, title, name, i):
            """Read the object or class at i as a thing of its own, "title.name"."""
            known = self.words[i] in ("{", "class", "new") or self.words[i:i + 2] == ["Object", "."] or (
                self.typed and self.is_name(i))
            if name and "." not in name and known and title.count(".") < _DEEPEST:
                title = f"{title}.{name}"
                self.declared[title].add("const")
                self.nested.add(title)
                self.read_value(self.drafts[title], i, title)

        def read_value(self, draft, i, title=""):
            """Add the members of the object or class that the expression at i gives. Any other value may have any.

            With a title the objects in it are read too.
            """
            end = 0
            if self.words[i:i + 2] == ["Object", "."] and self.words[i + 2] in _RETURNS_IT:
                self.read_value(draft, i + 4, title)
                end = self.after(i + 3)
            elif self.words[i] == "{":
                end, hidden, later = self.after(i), False, set()
                self.bodies.append((draft, i))
                for start, stop in reversed(list(self.parts(i))):
                    name, token = self.member(start, stop)
                    draft.members.add(None if name == "__proto__" else name)
                    hidden |= name is None  # What comes later may replace a member.
                    value = self.after(token) + (self.after(token) < stop)
                    if title and name:
                        opening = -1 if hidden or name in later else self.parameters(start, token, stop)
                        self.functions[title, name].append((False, opening, frozenset()))
                    if title and not hidden and name not in later and (value == stop or self.words[value - 1] == ":"):
                        self.read_inner(title, name, token if value == stop else value)
                    later.add(name)
            elif self.words[i] == "class":
                end = self.read_class(i, draft, title)
            elif title and self.function(i) >= 0:
                self.functions[title, ""].append((False, self.function(i), frozenset()))
                draft.members.add(None)
                return
            elif self.words[i] == "new" or (self.typed and self.is_name(i)):
                # In plain JavaScript an alias can also be used to add members.
                name, end = self.made(i) if self.words[i] == "new" else self.named(i)
                draft.bases.append(name if self.ends(end) else None)
            constant = self.words[end:end + 2] == ["as", "const"] or self.words[end] == "satisfies"
            if not end or not (constant or self.ends(end)):
                draft.members.add(None)
                self.refilled.add(title)  # The type that `as` names may have more in them.

        def change(self, start, end):
            """What the code does to the thing in tokens start..end-1: the member that it adds, None for any, or ""."""
            following = self.words[end]
            if following == ".":
                return self.words[end + 1] if self.assigned(end + 2) else ""
            if following == "[":
                changed = self.partner[end] not in self.settled and self.assigned(self.after(end))
            elif following in (",", ")"):
                changed = self.given_members(start, end) or self.given_for_effect(start, end)
            else:
                changed = self.assigned(end)
            return None if changed else ""

        def callee(self, start, end):
            """What comes before "(" if tokens start..end-1 are the first argument of a call, else an empty token."""
            called = self.words[start - 1] == "(" and self.words[end] in (",", ")") and self.complete(start - 2)
            return start - 2 if called else self.count

        def given_members(self, start, end):
            """Are tokens start..end-1 what a call such as `Object.assign(it, ...)` adds members to?"""
            return _ADDS_MEMBERS.match(self.words[self.callee(start, end)])

        def given_for_effect(self, start, end):
            """Is it passed to a call like `plugin(it);`? In plain JavaScript that may add members too."""
            first = self.callee(start, end)
            if self.typed or self.words[start] == "this" or self.words[first] in ("", *_CONDITIONS) or self.body(start - 1):
                return False
            for _ in range(20):
                if self.words[first] in (")", "]"):
                    first = self.partner[first] - 1
                elif self.words[first - 1] in (".", "?."):
                    first -= 2
            return self.words[first] not in ("Object", "JSON", "console") and (
                self.words[first - 1] in ("", ";", "{", "}", ")", "else", "=>") or self.breaks(first))

        def read_import(self, i):
            """Bind the names of `import a, { b as c }, * as d from "x"`, where token i comes after `import`."""
            found = []
            i += self.words[i] == "type" and self.words[i + 1] not in ("from", ",", "=")
            if self.is_name(i):
                found.append(("default", self.words[i]))
                i += 1
                if self.words[i] == "=":
                    self.bind_target(i - 1, self.count)
                i += self.words[i] == ","
            if self.words[i] == "*":
                found.append((_NAMESPACE, self.words[i + 2]))
                i += 3
            elif self.words[i] == "{":
                pairs, i = jsimports._braced(self.tokens, i)
                found += pairs
            if self.words[i] == "from" and self.tokens[i + 1].kind == "str":
                for original, name in found:
                    self.bind(name, (self.tokens[i + 1].value, original))

        def read_export(self, i):
            """Read what comes after `export`, unless it is a declaration. That follows by itself."""
            i = self.undecorated(i, self.count)
            i += self.words[i] == "type" and self.words[i + 1] in ("{", "*")
            if self.words[i] == "{":
                pairs, end = jsimports._braced(self.tokens, i)
                spec = self.tokens[end + 1].value if self.words[end] == "from" else None
                for original, name in pairs:
                    self.exports[name].add((spec, original) if spec else original)
            elif self.words[i:i + 2] == ["*", "from"]:
                self.stars.append(self.tokens[i + 2].value)
            elif self.words[i:i + 2] == ["*", "as"]:
                self.exports[self.words[i + 2]].add((self.tokens[i + 4].value, _NAMESPACE))
            elif self.words[i] in ("default", "="):
                self.give("default" if self.words[i] == "default" else _REQUIRED, i + 1)
            else:
                while self.words[i] in ("declare", "abstract", "async") or self.words[i:i + 2] == ["const", "enum"]:
                    i += 1
                self.exporting = i

        def read_commonjs(self, start, end):
            """Read `module.exports = value` or `exports.name = value`. Tokens start..end-1 stand for the exports."""
            value, name = self.assigned(end), self.change(start, end)
            if not value and self.words[end] == "." and self.is_name(end + 1):
                self.note_changes(start, end + 2, f"{_REQUIRED}.{self.words[end + 1]}")
                if not name:
                    self.note_changes(start, end + 2, f"exports.{self.words[end + 1]}")
            if value:
                name = _REQUIRED if self.words[start] == "module" else ""
            else:
                self.drafts[_REQUIRED].members.add(name)
                value = self.assigned(end + 2)
            if not name:
                return
            if self.around[start] >= 0 or self.words[start - 1] == "=":
                self.exports[name].add(None)  # only under a condition, later, or as one of several names
                return
            self.give(name, value)
            whole = [self.meaning(value)] if name == _REQUIRED else []
            for start, end in self.parts(value) if whole and self.words[value] == "{" else ():
                name, i = self.member(start, end)
                if self.words[start] == "...":
                    whole.append(self.meaning(start + 1))
                elif name and self.words[i + 1] == ":":
                    self.give(name, i + 2)
                elif name:
                    self.exports[name].add(name if i + 1 == end else None)
            self.stars += [meaning[0] for meaning in whole if isinstance(meaning, tuple) and meaning[1] == _REQUIRED]

        def give(self, name, i):
            """Export the value of the expression at i. An export with several values is not clear."""
            i += self.words[i] == "abstract"
            value = self.meaning(i)
            if self.words[i] in ("class", "interface") and self.words[i + 1] not in _DEFINES["class"]:
                value = self.words[i + 1]
            elif self.is_name(i) and self.ends(i + 1):
                value = self.words[i]
            elif not isinstance(value, tuple):
                value = name if name == _REQUIRED else "exports." + name
                self.declared[value].add(name)
                self.read_value(self.drafts[value], i, value)
            self.exports[name].add(value)

        def imported(self, name):
            """The (spec, name) that `Y` or `ns.Y` stands for wherever it appears, or None."""
            first, _, rest = (name or "").partition(".")
            meaning = _only(self.meanings.get(first, ()))
            if not isinstance(meaning, tuple) or (rest and meaning[1] not in WHOLE):
                return None
            return (meaning[0], rest) if rest else meaning

        def thing(self, name):
            """The imported thing that a variable or `this.name` stands for or is an instance of, and which of them."""
            for _ in range(_MOST_BASES if name.startswith("this.") else 0):
                _, body, member = name.split(".", 2)
                inherited = _only(self.named_bodies.get(self.bases.get(int(body)), ()))
                if name in self.meanings or inherited is None:
                    break
                name = f"this.{inherited}.{member}"
            meaning = _only(self.meanings.get(name, ()))
            return (meaning, False) if isinstance(meaning, tuple) else (self.imported(meaning), True)

        def members(self):
            exported, origins, defined = {}, {}, {}
            for draft, brace in self.bodies:
                inside = bisect(self.added, (brace,)), bisect(self.added, (self.partner[brace],))
                draft.members.update(name for _, name in self.added[slice(*inside)] if name != "")
            if _REQUIRED in self.exports:
                self.exports["default"] = self.exports["default"] or self.exports[_REQUIRED]
            for name, values in self.exports.items():
                value = _only(values)
                if name == _REQUIRED and value in self.drafts:
                    self.drafts[value].members.update(self.drafts[name].members)
                    self.refilled |= {value + title[len(_REQUIRED):] for title in self.refilled if title.startswith(_REQUIRED + ".")}
                origin = value if isinstance(value, tuple) else self.imported(value)
                if origin and not (value in self.drafts and self.drafts[value].members):
                    origins[name] = origin
                else:
                    exported[name] = value or ""
            for name, (members, bases) in self.drafts.items():
                if self.is_refilled(name):
                    members.add(None)
                known = frozenset(member for member in members if member and member[0] != "#")
                if name in self.declared and not any(isinstance(meaning, tuple) for meaning in self.meanings.get(name, ())):
                    # The values of `const X = {...}` are often given the name X too. Such a type says nothing about X.
                    unread = None in members or None in bases or ("" in bases and self.declared[name] == {"type"})
                    defined[name] = Shape(known, tuple(self.imported(base) or base for base in bases if base), unread)
                if (name not in defined or defined[name].open) and name not in self.nested:
                    self.unsure |= known
            # TypeScript wants every member declared, whatever a module sets.
            unsure, checked, direct = frozenset(() if self.typed else self.unsure), set(), set()
            uses = self.uses(checked, direct)
            valued = frozenset((use.owners[0], use.member) for use in uses) - direct
            twofold = frozenset(name for name, words in self.declared.items() if "enum" in words or words > {"type"})
            return Members(defined, exported, origins, tuple(self.stars), uses + (self.calls() if self.strict else ()), unsure,
                           frozenset(checked), self.needed, self.signatures() if self.typed else {}, twofold, valued)

        def is_refilled(self, name):
            """May something replace the members of a thing, or of one that it is a member of?"""
            parts = name.split(".")
            return not self.refilled.isdisjoint(".".join(parts[:count]) for count in range(1, len(parts) + 1))

        def signatures(self):
            """Members.signatures. Overloads have no body, and what implements them does not count."""
            found, special = {}, self.places.get("arguments", ())
            for (name, member), functions in self.functions.items():
                if len(self.declared.get(name, ())) != 1 or (self.declared[name] != {"class"} and self.is_refilled(name)):
                    continue
                known = []
                for static in (False, True):
                    group = [(opening, self.body(opening), generic) for which, opening, generic in functions if which == static]
                    overloads = [function for function in group if function[0] >= 0 and not function[1]]
                    for opening, body, generic in overloads or group:
                        last = self.after(body or opening)
                        plain = opening >= 0 and bisect(special, opening) == bisect(special, last)
                        known.append(self.arity(opening, generic) if plain else None)
                found[name, member] = tuple(known) if len(known) <= _MOST_OVERLOADS else (None,)
            return found

        def receivers(self):
            """Each expression for an imported thing or an instance of one, as ((spec, name), is it an instance?, start, end)."""
            for name, places in self.places.items():
                owner, instance = self.thing(name)
                if name == "new":
                    for i in places:
                        made, end = self.made(i)
                        grouped = self.partner[end] == i - 1 and not self.complete(i - 2)
                        yield self.imported(made), True, i - grouped, end + grouped
                    continue
                spans = [(i - 2 * name.startswith("this."), i + 1) for i in places] if owner else []
                if instance and any(self.narrows(*span) for span in spans):
                    continue
                for start, end in spans:
                    if not instance and owner[1] in WHOLE and self.words[end] == "." and self.is_name(end + 1):
                        yield (owner[0], self.words[end + 1]), False, start, end + 2
                    yield owner, instance, start, end
            # A class may get members from those that extend it and from a function that is called with its `this`.
            others = {self.titles.get(body, body) for body, base in self.bases.items() if base in self.named_bodies}
            others.update(body for body in self.contents if isinstance(body, int) and body not in self.bases)
            supplied = set().union(*[self.contents[other] for other in others])
            for (body, member, above), places in self.asked.items():
                owner = self.inherited(body, member, above) if above or member not in supplied else None
                for i in places if owner else ():
                    yield owner, True, i - 2, i - 1

        def inherited(self, body, member, above):
            """The imported class that has to supply `this.member` in a class body, or None if something else may.

            `above` is for `super.member`, which the class itself does not supply.
            """
            if member[0] == "#" or (member in self.unsure and not self.typed):
                return None
            for _ in range(_MOST_BASES):
                added = self.drafts[self.titles[body]].members if self.titles.get(body) in self.drafts else ()
                if not above and any(member in names or None in names for names in (self.content(body), added)):
                    return None
                base = self.bases.get(body)
                owner, above = self.imported(base), False
                if owner or base is None:
                    return owner
                body = _only(self.named_bodies.get(base, ()))
            return None

        def narrows(self, start, end):
            """Is the variable in tokens start..end-1 tested for a more special type?"""
            return self.words[end] == "instanceof" or _TYPE_GUARD.match(self.words[self.callee(start, end)])

        def uses(self, checked, direct):
            """The members of imported things that this file needs.

            Those that it tests are added to `checked`, and those that it asks of the thing itself to `direct`.
            """
            found, excused = {}, set()

            def use(owner, member, i, more):
                key, line = (owner, member), self.tokens[i].line
                if line not in self.unchecked:
                    found[key] = min((self.tried[i], line), found.get(key, (True, line)))
                    if more and not self.tried[i]:
                        self.needed[key] = min(line, self.needed.get(key, line))

            for owner, instance, start, end in self.receivers():
                of_class = self.words[end:end + 2] == [".", "prototype"]
                end += 2 * of_class
                # The members of an instance have types that are not followed.
                for _ in range(1 if instance or of_class or not owner or owner[1] in WHOLE else _DEEPEST):
                    end += self.words[end] == "!"
                    if self.given_members(start, end):
                        excused.add((owner, None))
                    if not owner or self.words[end] not in (".", "?.") or not self.is_name(end + 1) or self.words[start - 1] == "@":
                        break
                    member, end = self.words[end + 1], end + 2
                    use(owner, member, end - 1, self.needs_more(start, end))
                    if not instance:
                        direct.add((owner, member))
                    allowed, inner = self.allows_nothing(start, end), (owner[0], f"{owner[1]}.{member}")
                    if allowed:
                        (checked if allowed == "asks" and self.strict else excused).add((owner, member))
                    if allowed == "sure":
                        excused.add((inner, None))
                    owner = inner
            for meaning, brace in self.literals:
                keys = [self.member(*part) for part in self.parts(brace)] if self.imported(meaning) else ()
                for name, i in keys if all(name for name, _ in keys) else ():
                    use(self.imported(meaning), name, i, False)
            for opening, meaning, value in self.patterns:
                owner, instance = self.imported(meaning), True
                if not owner and self.ends(value + 1):
                    owner, instance = self.thing(self.words[value])
                for name, i, absent in self.pattern(opening) if owner else ():
                    if name and (self.strict or not absent):
                        use(owner, name, i, self.words[i] in ("{", "["))
                        if not instance:
                            direct.add((owner, name))
                        if absent:
                            checked.add((owner, name))
            return tuple(sorted(
                needs.Use(line, (owner,), member, None, optional) for (owner, member), (optional, line) in found.items()
                if member not in _COMMON and member not in self.tested and owner[0] not in self.replaced
                and owner[1] != _NAMESPACE and not excused.intersection(((owner, member), *self.outers(owner)))))

        def calls(self):
            """The calls of imported functions, methods and classes, by the number of their arguments."""
            found, unchecked = {}, sorted(self.unchecked)
            # What require() gives may have any type, unless it stands in `import a = require("b")`.
            untyped = {self.tokens[i + 2].value for i in self.places.get("require", ()) if self.words[i - 3] != "import"}

            def call(owner, member, i, end, new=False):
                end += self.words[end] in ("!", "?.")
                end = self.after(end) if self.words[end] == "<" else end
                last = max(self.partner[end], i) if self.words[end] == "(" else i
                count = self.arguments(end) if last > i else 0 if new else None
                lines = self.tokens[i].line, self.tokens[last].line
                if count is not None and not self.mistaken[i] and (
                        bisect(unchecked, lines[0] - 1) == bisect(unchecked, lines[1])):
                    key = owner, member, Given(count, new)
                    found[key] = min((self.tried[i], lines[0]), found.get(key, (True, lines[0])))

            for owner, instance, start, end in self.receivers():
                if not owner or owner[1] in WHOLE:
                    continue
                if not instance and self.is_call(start, end):
                    call(owner, "", start, end)
                for _ in range(1 if instance else _DEEPEST):
                    end += self.words[end] == "!"
                    if self.words[end] not in (".", "?.") or not self.is_name(end + 1):
                        break
                    member, end = self.words[end + 1], end + 2
                    if member not in _COMMON and member not in self.tested:
                        call(owner, member, end - 1, end)
                    owner = owner[0], f"{owner[1]}.{member}"
            for i in self.places.get("new", ()):
                name, end = self.named(i + 1)
                if self.imported(name):
                    call(self.imported(name), "", i, end, new=True)
            for i in self.places.get("super", ()):
                owner = self.imported(self.bases.get(self.owner(i)))
                if owner and self.words[i + 1] == "(":
                    call(owner, "", i, i + 1, new=True)
            return tuple(sorted(needs.Use(line, (owner,), member, given, optional)
                                for (owner, member, given), (optional, line) in found.items()
                                if owner[0] not in self.replaced and owner[0] not in untyped))

        def is_call(self, start, end):
            """Is the name in tokens start..end-1 called where it stands, rather than the name of a member or a method?"""
            end = self.after(end) if self.words[end] == "<" else end
            if self.words[end] == "?." or end - start > 1 and self.words[start + 1] == ".":
                return True
            if self.words[end] != "(" or self.words[start - 1] in ("new", "function", "@") or start in self.defined_here or (
                    self.body(end)):
                return False
            if self.words[self.partner[end] + 1] == ":" and (self.words[start - 1] in _BEFORE_MEMBER or self.breaks(start)):
                return False
            following = [self.after(first) for first, _ in self.parts(end)]
            return not any(self.words[i] == ":" or self.words[i:i + 2] == ["?", ":"] for i in following)

        def arguments(self, opening):
            """How many arguments a bracket holds, or None if that is not certain."""
            starts = [start for start, _ in self.parts(opening)]
            unclear = any(self.words[i] == "..." for i in starts) or any(
                self.partner[i] > i and self.complete(i - 1) and self.words[self.after(i)] not in _AFTER_TYPES
                for i in self.walk(opening + 1, self.partner[opening]) if self.words[i] == "<")
            return None if unclear else len(starts)

        def outers(self, owner):
            """An owner and those it is a member of, each with None for all that they have."""
            spec, parts = owner[0], owner[1].split(".")
            return [((spec, ".".join(parts[:count])), None) for count in range(1, len(parts) + 1)]

        def grouped(self, start, end):
            """Tokens start..end-1 with the parentheses that only group them."""
            while self.words[start - 1] == "(" and self.words[end] == ")" and not self.complete(start - 2) and not self.markup(end):
                start, end = start - 1, end + 1
            return start, end

        def markup(self, i):
            """Does the bracket at i close the first {expression} in JSX? An element is read as those and an empty string."""
            i += 1
            while self.words[i] == "(":
                i = self.after(i)
            return self.tokens[i][:2] == ("str", "")

        def needs_more(self, start, end):
            """Does the code around the value in tokens start..end-1 use what is in it, so that it fails on undefined?"""
            start, end = self.grouped(start, end)
            end += self.words[end] == "!"
            start -= self.words[start - 1] == "await"
            tagged = self.tokens[end].kind in ("str", "template") and not self.breaks(end)
            return (self.words[end] in ("(", ".", "[", "${") or tagged or self.words[start - 1] in _TAKES_MEMBERS
                    or start in self.unpacked)

        def allows_nothing(self, start, end):
            """Does the code around the value in tokens start..end-1 cope when it is undefined?

            "sure" means that it sets the value or expects it to be absent, and "asks" that it tests it.
            """
            start, end = self.grouped(start, end)
            if self.words[end] in ("(", ".", "["):
                return ""
            if self.assigned(end) or self.words[start - 1] == "delete":
                return "sure"
            return "" if not self.tests(start, end) else "sure" if self.asserts(self.around[start]) else "asks"

        def asserts(self, opening):
            """Does the bracket hold the arguments of a call like expect(...) or assert.equal(...)?"""
            first = callee = opening - 1 if opening > 0 and self.words[opening] == "(" else self.count
            for _ in range(5):
                first -= 2 * (self.words[first - 1] == ".")
            return self.words[first] in _ASSERTS or (self.words[first] == "t" and first < callee)

        def tests(self, start, end):
            """Does the code around the value in tokens start..end-1 ask whether it is there?"""
            before, after = self.words[start - 1], self.words[end]
            if after == "?." or before in ("!", "typeof"):
                return True
            if self.compared_to_nothing(end, 1) or self.compared_to_nothing(start - 1, -1):
                return True
            if before in _BINDS_TIGHTER or (before == "=" and self.words[start - 2] in ("=", "!", "<", ">")):
                return False
            if after in ("&&", "||", "?") or (after == ")" and before in ("&&", "||")):
                return True
            callee, rest = self.words[self.callee(start, end)], end
            while rest < end + 8 and self.words[rest] != ";" and not self.breaks(rest):
                rest += 1
            return callee in ("if", "while") or (
                callee != "" and any(map(_EXPECTS_NOTHING.search, (callee, *self.words[end:rest]))))

        def compared_to_nothing(self, i, step):
            """Is there `=== undefined`, `!= null` or the like at i, read in the direction of step?"""
            first = i
            while self.words[i] in ("=", "!"):
                i += step
            return abs(i - first) > 1 and self.words[i] in ("undefined", "null", "void")


    def collect(path, tokens, text=""):
        """What one file defines, exports and uses. Nothing at all if it cannot be read for certain.

        The comments that silence the compiler are only known with the `text`.
        """
        try:
            return _Reader(path, tokens or (), text).members()
        except (_Unbalanced, RecursionError):
            return Members({}, {}, {}, (), ())


    class Lookup:
        """Looks members up in one version of the repository.

        read(path) gives the Members of a module and target(importer, spec) the path that an import loads. Both
        give None when there is nothing to read.
        """

        def __init__(self, read, target):
            self.read = read
            self.target = lru_cache(maxsize=None)(target)
            self.defining = lru_cache(maxsize=None)(self.search)

        def search(self, path, name):
            """The file that defines what a module exports under a name, and its name there, or (None, name)."""
            pending, seen, followed, visited = [(path, name)], set(), 0, 0
            while pending and visited < _FARTHEST:
                path, name = pending.pop()
                visited += 1
                module = self.read(path) if path else None
                if module is None:
                    continue
                if name in module.exported:
                    return path, module.exported[name]
                places = []
                if name in module.origins:
                    spec, original = module.origins[name]
                    pending, places = [], [(self.target(path, spec), original)]
                elif name not in ("default", *WHOLE):
                    places = [(self.target(path, spec), name) for spec in module.stars[:_MOST_STARS - followed]]
                    followed += len(places)
                pending += [place for place in dict.fromkeys(places) if place not in seen]
                seen.update(places)
            return None, name

        def answer(self, importer, use):
            """The file that defines the thing or its member, and "", a problem, or None when that is not known.

            That a called member is not there is the problem of another use, which has nothing given.
            """
            spec, name = use.owners[0]
            user, loaded = self.read(importer), self.target(importer, spec)
            # What plain JavaScript defines has no declared type, so a test of its members may be meant.
            checked = bool(user) and (use.owners[0], use.member) in user.checked
            name, *inner = [name] if name in WHOLE else name.split(".")
            first = self.defining(loaded, name)
            for member in inner:
                first = self.inner(first, member)
            if use.given is not None:
                return self.call(first, use.member, use.given) or (first[0] or loaded, None)
            if user and (use.owners[0], use.member) in user.valued and first[0] and first[1] in self.read(first[0]).twofold:
                return first[0], None
            pending, seen, certain = [first], set(), True
            while pending:
                path, local = place = pending.pop()
                if place in seen:
                    continue
                seen.add(place)
                module = self.read(path) if path and len(seen) < _FARTHEST else None
                shape = module.defined.get(local) if module else None
                if shape is None:
                    certain = False
                    continue
                if use.member in shape.members:
                    return path, ""
                certain &= not shape.open and use.member not in module.unsure and (not checked or path.endswith(_TYPED))
                pending += [(path, base) if isinstance(base, str) else self.defining(self.target(path, base[0]), base[1])
                            for base in shape.bases]
            return (first[0], f"has no {use.member!r}") if certain else (first[0] or loaded, None)

        def call(self, place, member, given):
            """The file with the definition that a call reaches, and its problem with the arguments, or None."""
            member = member or ("constructor" if given.new else "")
            for _ in range(_MOST_BASES):
                path, local = place
                module = self.read(path) if path and path.endswith(_TYPED) else None
                shape = module.defined.get(local) if module else None
                found = module.signatures.get((local, member)) if shape else None
                if found:
                    return path, _mismatch(found, given.count)
                if found is not None and not (shape.bases or shape.open):
                    return path, _mismatch(((0, 0),), given.count)
                if not shape or member in shape.members or len(shape.bases) != 1 or (shape.open and member):
                    break
                base = shape.bases[0]
                place = (path, base) if isinstance(base, str) else self.defining(self.target(path, base[0]), base[1])
            return None

        def inner(self, place, member):
            """The place of an object that is a member of the thing at `place` or of its base, or (None, "")."""
            for _ in range(_MOST_BASES):
                path, local = place
                module = self.read(path) if path else None
                shape = module.defined.get(local) if module else None
                if shape and member in shape.members:
                    return path, f"{local}.{member}"
                if not shape or shape.open or len(shape.bases) != 1:
                    break
                base = shape.bases[0]
                place = (path, base) if isinstance(base, str) else self.defining(self.target(path, base[0]), base[1])
            return None, ""


    def _mismatch(signatures, count):
        """Why TypeScript rejects this number of arguments, "" if it accepts it, None if that is not known."""
        if None in signatures:
            return None
        if any(least <= count and (most is None or count <= most) for least, most in signatures):
            return ""
        least, most = signatures[-1]
        verb, number = ("needs", least) if count < least else ("takes", most)
        return f"{verb} {number} argument{'' if number == 1 else 's'}, not {count}"


    def _rejects(new, old):
        """Is there a number of arguments that one of the `old` signatures takes and none of the `new` ones?"""
        if None in old or None in new:
            return False
        for least, most in old:
            for other, limit in sorted(new, key=lambda signature: signature[0]):
                if other <= least:
                    least = float("inf") if limit is None else max(least, limit + 1)
            if least != float("inf") and (most is None or least <= most):
                return True
        return False


    def _narrowed(before, after):
        """The functions, classes and methods that reject a number of arguments which they took before."""
        names = defaultdict(list)
        for name, local in before.exported.items():
            names[local] += [name] * (len(names[local]) < _MOST_BASES)
        for (thing, member), old in before.signatures.items():
            for name, other in ((thing, thing), *((name, after.exported.get(name)) for name in names[thing])):
                new = after.signatures.get((other, member))
                if new is not None and (_rejects(new, old) if new and old else new != old):
                    yield from (member,) if member not in ("", "constructor") else (thing, name)


    def holders(members, name):
        """The classes and objects that have a member of this name."""
        return {owner for owner, shape in members.defined.items() if shape and name in shape.members}


    def heirs(members, name):
        """Those among them that derive from something else in the module."""
        return {owner for owner in holders(members, name) if any(isinstance(base, str) for base in members.defined[owner].bases)}


    def lost(before, after):
        """The members that things had before and lack after, and what takes other numbers of arguments, as far as known."""
        pairs = [(shape, after.defined.get(name)) for name, shape in before.defined.items()]
        pairs += [(before.defined.get(local), after.defined.get(after.exported.get(name)))
                  for name, local in before.exported.items()]
        return {member for old, new in pairs if old and new and not (old.open or new.open)
                for member in old.members - new.members}.union(_narrowed(before, after))

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
jsmembers = _load_jsmembers()
def _load_manifests():
    """Files and Python modules named in package.json, tsconfig.json, pyproject.toml and similar files.

    Only values that the documentation of the tool calls a path or a module count.
    """
    import collections
    import functools
    import itertools
    import json
    import posixpath
    import re



    _JSON = re.compile(r"""
          (?P<gap>\s+|//[^\n]*|/\*.*?\*/)
        | (?P<string>"[^"\\\n]*(?:\\(?:["\\/bfnrt]|u[0-9A-Fa-f]{4})[^"\\\n]*){0,5000}")
        | (?P<other>[\w.+-]+)
        | (?P<mark>[{}\[\]:,])
        | (?P<broken>.)
    """, re.S | re.X)
    _TOML = re.compile(r"""
          (?P<gap>[ \t\r]+|\#[^\n]*)
        | (?P<other>"{3}[^"\\]*(?:(?:\\.|"{1,2}(?!"))[^"\\]*){0,5000}"{3,5}
                   |'{3}[^']*(?:'{1,2}(?!')[^']*){0,5000}'{3,5})
        | (?P<string>"(?!"{2})[^"\\\n]*(?:\\[^\n][^"\\\n]*){0,5000}"|'(?!'{2})[^'\n]*')
        | (?P<bare>[^\s\[\]{}=,\#"']+)
        | (?P<mark>[\[\]{}=,])
        | (?P<end>\n)
        | (?P<broken>.)
    """, re.S | re.X)
    _SHELL = re.compile(r"""
          (?P<gap>[ \t\r]+|\\\n|\#[^\n]*)
        | (?P<redirect>\d*(?:&>>?|[<>]+[&|]?))
        | (?P<mark>&&|\|\||[;&|()\n])
        | (?P<word>(?:[^\s;&|()<>"'\\]+|\\.|"[^"\\]*(?:\\.[^"\\]*){0,5000}"|'[^']*'){1,5000})
        | (?P<broken>.)
    """, re.S | re.X)
    _QUOTED = re.compile(r"""'([^']*)'|"((?:[^"\\]|\\.)*)"|\\(.)""", re.S)
    _CLOSES = {("{}", "name"), ("{}", "end"), ("[]", "value"), ("[]", "end")}
    # Real files stay far below these, and below 5000 escapes or quotes in one string or word.
    # They keep time and memory small on text made to be slow.
    _DEEPEST = 50
    _MOST_VALUES = 20_000
    _LONGEST_PATH = 500
    _MOST_WORDS = 50

    _NOT_A_PATH = re.compile(r"[*\0\n\ud800-\udfff]|\$[{\d]|://")
    _COMPILED = ((".js", ".ts"), (".js", ".tsx"), (".jsx", ".tsx"), (".mjs", ".mts"), (".cjs", ".cts"),
                 (".d.ts", ".ts"), (".d.ts", ".tsx"), (".d.mts", ".mts"), (".d.cts", ".cts"))
    _SCRIPTS = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx", ".sh", ".bash", ".py", ".rb", ".pl", ".ps1")
    _LOADS_MODULES = re.compile(r"node|nodejs|nodemon|tsx|ts-node(?:-\w+)?|tsnd|babel-node|vite-node")
    _PRELOADS = ("-r", "--require", "--import", "--loader", "--experimental-loader")
    _A_FILE = re.compile(r"(?:[^\s=:,(){}\[\]]*/)?(?:[^\s=:,(){}\[\]/]*\.[A-Za-z]\w*|Dockerfile)")
    # Programs that run others in each package of a repository.
    _ELSEWHERE = re.compile(r"(?:lerna|nx|turbo|rush|wsrun)\s|(?:npm|pnpm|yarn)\s+(?:workspaces?\s|-)")
    # These load the "main" of a package that nobody imports.
    _LOAD_MAIN = {"electron", "expo", "react-native", "nw", "firebase-functions", "@azure/functions",
                  "@google-cloud/functions-framework"}
    _PLUGIN = re.compile(r"(?:.*/)?(?:eslint|stylelint|prettier|babel|postcss|commitlint|remark|rehype)-(?:config|plugin|preset)(?:-.*)?"
                         r"|postcss-.*")
    # A published package has these, and scripts in such folders only show or test it.
    _PUBLISHED = {"files", "exports", "types", "typings", "module", "publishConfig", "peerDependencies"}
    _ASIDE = re.compile(r"(?:.*/)?(?:examples?|demos?|docs?|tests?|bench\w*|playground|scripts|tools)/.*")
    _JEST_MODULES = {
        "dependencyExtractor", "globalSetup", "globalTeardown", "preset", "prettierPath", "reporters", "resolver", "runner",
        "setupFiles", "setupFilesAfterEnv", "setupTestFrameworkScriptFile", "snapshotResolver", "snapshotSerializers",
        "testEnvironment", "testResultsProcessor", "testRunner", "testSequencer", "watchPlugins"}

    _NAME = r"[^\W\d]\w*(?:\.[^\W\d]\w*)*"
    _REFERENCE = re.compile(rf"({_NAME})(?::({_NAME}))?(?:[ \t]*\[[^\]]*\])?")
    _SETTING = re.compile(rf"\s*\w*SETTINGS_MODULE\s*[=:]\s*({_NAME})\s*")
    _DIRECTIVE = re.compile(r"\w+\s*=\s*(file|attr):\s*(\S.*)")
    _HEADER = re.compile(r"\[([^\]]+)\]\s*(?:[#;].*)?")
    _FILE_SUFFIXES = (".py", ".toml", ".cfg", ".ini", ".json", ".md", ".rst", ".txt", ".yml", ".yaml")
    _READ_BY_BUILDS = {("project", "readme"), ("project", "readme", "file"), ("project", "license", "file"),
                       ("tool", "poetry", "readme")}
    _SOURCE_ROOTS = {("tool", "pytest", "ini_options", "pythonpath"), ("tool", "setuptools", "packages", "find", "where"),
                     ("tool", "setuptools", "package-dir", ""), ("tool", "poetry", "packages", "from")}
    _ROOT_OPTIONS = {"pytest": "pythonpath", "tool:pytest": "pythonpath", "options.packages.find": "where"}
    # Files that source_roots() can read.
    WITH_ROOTS = ("pyproject.toml", "pytest.ini", ".pytest.ini", "tox.ini", "setup.cfg")
    _HOLD_THE_VERSION = {("tool", "hatch", "version", "path"), ("tool", "pdm", "version", "path")}
    _NOT_BUILT = re.compile(r"^[ \t]*package(?:-mode)?[ \t]*=[ \t]*false", re.M)
    # Files that a build writes, by the keys that name them. The file of versioneer belongs in Git.
    _WRITTEN_BY_BUILDS = {
        ("tool", "setuptools_scm", "version_file"), ("tool", "setuptools_scm", "write_to"), ("tool", "pdm", "version", "write_to"),
        ("tool", "hatch", "build", "hooks", "vcs", "version-file"), ("tool", "hatch", "build", "hooks", "version", "path"),
        ("tool", "versioningit", "write", "file"), ("tool", "scikit-build", "generate", "path")}
    _SCM_IN_SETUP = re.compile(r"\buse_scm_version\s*=\s*(?:\{|dict\().{0,500}?\b(?:version_file|write_to)[\"']?\s*[:=]\s*"
                               r"[\"']([^\"'\n]+)[\"']", re.S)
    _PATTERN = re.compile(r"^[^#\n]*\bpattern[\"']?\s*=", re.M)


    def _below(keys, names):
        """The keys of a value below other keys, or None if it is too deep to keep them."""
        return None if keys is None or len(keys) + len(names) > _DEEPEST else (*keys, *names)


    def _read(pattern, text, wanted):
        """Yield the strings of a JSON or TOML document, as (the keys above it, the value, its line).

        `wanted` is what comes next: a "name", a "value" or the "end" of one. JSON starts with a value,
        TOML with a name. Reading ends where the text is broken.
        """
        table, holders, names, keys, line = (), [], [], (), 1
        for match in pattern.finditer(text.removeprefix("\ufeff")):
            kind, token = match.lastgroup, match.group()
            if kind == "string":
                value = json.loads(token, strict=False) if "\\" in token and pattern is _JSON else token[1:-1]
            if kind == "gap" or (kind == "bare" and wanted == "end"):
                pass
            elif kind in ("string", "bare") and wanted == "name":
                names += [value] if kind == "string" else filter(None, token.split("."))
            elif kind in ("string", "bare", "other") and wanted == "value":
                if kind == "string" and keys is not None:
                    yield keys, value, line
                wanted = "end"
            elif names and (token == "=" or (token == ":" and len(names) == 1)):
                keys = _below(holders[-1][1] if holders else table, names)
                names, wanted = [], "value"
            elif token in ("{", "[") and wanted == "value":
                holders.append((token, keys))
                wanted = "name" if token == "{" else "value"
            elif token == "," and wanted == "end" and holders:
                wanted = "name" if holders[-1][0] == "{" else "value"
            elif holders and not names and (holders[-1][0] + token, wanted) in _CLOSES:
                keys, wanted = holders.pop()[1], "end"
            elif token in ("[", "]") and wanted == "name" and not holders:
                table, names = _below((), names) if names else table, []
            elif kind != "end":
                return
            elif not holders:
                names, wanted = [], "name"
            line += token.count("\n")


    def strings(text):
        """Every string value of a JSON document, as (the keys above it, the value, its line).

        Comments and trailing commas are accepted. Reading ends where the text is
        broken. Values below more than 50 keys are left out.
        """
        return _read(_JSON, text, "value")


    def _values(text):
        return [entry for entry in itertools.islice(strings(text), _MOST_VALUES) if entry[0]]


    def _inside(folder, value):
        """The repository path of a relative path, or None if it is unknown, outside or installed by npm."""
        if (folder is None or not value or value.startswith("/") or len(folder) + len(value) > _LONGEST_PATH
                or _NOT_A_PATH.search(value)):
            return None
        path = jsimports._join(folder, value)
        return None if path is None or "node_modules" in path.split("/") else path


    def _exact(path):
        """The path itself, or TypeScript beside it that is compiled to it."""
        return [path] + [path[:-len(output)] + source for output, source in _COMPILED if path.endswith(output)]


    def _itself(path):
        return [path]


    def _module(path):
        """Files that Node loads for a path that may lack its suffix or name a folder."""
        found = itertools.chain(*jsimports._tiers(path, False, []))
        return [name for name in found if name == path or not name.endswith((".d.ts", ".d.mts", ".d.cts"))]


    def _file(folder, line, value, candidates, **how):
        path = _inside(folder, value.removeprefix("<rootDir>/"))
        return [needs.File(line, tuple(candidates(path)), value, **how)] if path else []


    def _word(token):
        """A shell word as the program receives it, or None if the shell fills in a part."""
        if "$" in token or "`" in token:
            return None
        return _QUOTED.sub(lambda m: m[1] or re.sub(r'\\(["\\])', r"\1", m[2] or "") or m[3] or "", token)


    def _commands(text):
        """Split a command line into (words, what ends them). A redirection is given as the option -o."""
        commands, words = [], []
        for match in _SHELL.finditer(text):
            kind, token = match.lastgroup, match.group()
            if kind == "broken":
                return []
            if kind == "mark":
                commands.append((words[:_MOST_WORDS], token))
                words = []
            elif kind != "gap":
                words.append("-o" if kind == "redirect" else _word(token))
        return commands + [(words[:_MOST_WORDS], "\n")]


    def _options(words):
        """Every word as (position, option, value), for `--option=value` and for `--option value`."""
        for i, (word, following) in enumerate(itertools.zip_longest(words, words[1:])):
            option, equals, value = (word or "").partition("=")
            yield i, option, (value if equals else following) or ""


    def _after(programs):
        return re.compile(rf"(?:^|.*[\s/])(?:{programs})(?:\.[cm]?js)?(?:\s.*)?", re.S)


    # Options that name a file for a program to read, and what is before them. `--config` means this everywhere.
    _READING = (
        (("--config", "--config-file", "--tsconfig"), _after(r".*"), _exact),
        (("-c",), _after(r"webpack(?:-\w+)*|rollup|vite|vitest|jest|eslint|stylelint|playwright|tailwindcss|electron-(?:builder|vite)"
                         r"|graphql-codegen|lint-staged|markdownlint|depcruise|cucumber-js|api-extractor|knip|oxlint|wrangler"), _exact),
        # What follows `exec` is a command in a container.
        (("-f", "--file"), _after(r"(?:docker|podman)(?:-compose)?(?!.*\s(?:exec|run|logs|rmi?)(?:\s|$))"), _itself),
        (("-r", "--require"), _after(r"(?:[\w-]+-)?mocha|nyc|tape|cucumber-js"), _module),
        (("-p", "--project"), _after(r"(?:vue-)?tsc(?:-\w+)?|ttsc|tspc"), _exact))


    def _read_by_option(before, option, value):
        """(path, candidates, verb) if an option after these words names a file to read."""
        for options, programs, candidates in _READING:
            if option in options and programs.fullmatch(before):
                if "--project" in options and not value.endswith(".json"):
                    return [(value.rstrip("/") + "/tsconfig.json", candidates, "reads")] if re.search(r"^[\w@./-]+$", value) else []
                if "--require" in options:
                    return [(value, candidates, "loads")] if value.startswith(("./", "../")) or value.endswith(_SCRIPTS) else []
                return [(value, candidates, "reads")] if _A_FILE.fullmatch(value) else []
        return []


    def _started(words):
        """Scripts that a command runs, and files that it reads because of an option, as (path, candidates, verb)."""
        kind, name = needs.command(words) or ("", "")
        found = [(name, _exact, "runs")] if kind == "file" and name.endswith(_SCRIPTS) else []
        program = next((word for word in words if needs.is_interpreter(word)), "")
        if (kind == "file" and re.search(r"\w$", name) and not posixpath.splitext(name)[1]
                and _LOADS_MODULES.fullmatch(posixpath.basename(program)) and {"--test", "--run"}.isdisjoint(words)):
            found = [(name, _module, "runs")]
        line = " ".join(word or "" for word in words)
        for i, option, value in _options(words):
            # Without the option its file would be the script, unless the script came before.
            if option in _PRELOADS and needs.command([*words[:i], value]) == ("file", value):
                found += [(value, _module, "loads")] if value.startswith(("./", "../")) else []
            elif option.startswith("-") and not _ELSEWHERE.match(line):
                found += _read_by_option(" ".join(word or "" for word in words[:i]), option, value)
        return found


    def _tested(words):
        """The words after `test` or `[`."""
        words = words[1:] if words[0] in ("!", "if") else words
        return words[1:] if words[:1] in (["test"], ["["], ["[["]) else []


    def _replaced(words):
        """What a command writes or deletes: values of output options, and arguments of rm or rimraf."""
        detached = not {"docker", "docker-compose", "podman", "podman-compose", "curl"}.isdisjoint(words)
        found = [value for _, option, value in _options(words)
                 if option in ("-o", "-O", "--declarationDir") or option.startswith("--out") or (option == "-d" and not detached)]
        deletes = next((i for i, word in enumerate(words) if word in ("rm", "rimraf", "del", "del-cli")), len(words))
        return found + words[deletes:]


    def _folders(folder, commands):
        """Yield the folder that each command runs in, or None where that is not known."""
        outer, start, before = [], folder, ";"
        for words, end in commands:
            yield folder
            if end == "(":
                outer.append((folder, start))
                start = folder
            elif end == ")":
                folder, start = outer.pop() if outer else (None, None)
            elif not {"cd", "pushd", "popd"}.isdisjoint(words) and "|" not in (before, end):
                known = words[0] == "cd" and len(words) == 2 and "||" not in (before, end)
                folder = _inside(folder, words[1]) if known else None
            if end == "&":
                folder = start
            if end in ("&", ";", "\n"):
                start = folder
            before = end


    def _rescued(commands):
        """For each command, whether a later `||` goes on with something else when it fails."""
        found, rescued, outer = [], False, []
        for _, end in reversed(commands):
            if end == ")":
                outer.append(rescued)
            elif end == "(":
                rescued = outer.pop() if outer else False
            elif end not in ("&&", "|"):
                rescued = end == "||"
            found.append(rescued)
        return reversed(found)


    def _is_below(path, folders):
        while path and path not in folders:
            path = path.rpartition("/")[0]
        return bool(path)


    def _script(folder, line, text):
        """Files that an npm script runs, and the paths that it writes or deletes."""
        commands = _commands(text)
        found, replaced, tested = [], set(), set()
        for (words, _), place, rescued in zip(commands, _folders(folder, commands), _rescued(commands)):
            if not words:
                continue
            replaced.update(_inside(place, word) for word in _replaced(words))
            tested.update(_inside(place, word) for word in _tested(words))
            for word in words[1:] if "concurrently" in words[:4] else ():
                files, paths = _script(place, line, word if " " in (word or "") else "")
                found += files
                replaced |= paths
            for name, candidates, verb in _started(words):
                optional = rescued or _is_below(_inside(place, name) or "", tested)
                found += _file(place, line, name, candidates, verb=verb, optional=optional)
        return found, replaced


    def _is_command(keys):
        """Is the value below these keys of package.json a command line?"""
        return keys == ("prisma", "seed") or (
            keys[:-1] in (("scripts",), ("simple-git-hooks",), ("husky", "hooks")) and not keys[-1].startswith("//"))


    def _starts_folder(text):
        """Does a command line start a folder, and so the "main" of it?"""
        for words, _ in _commands(text):
            _, what = needs.command(["node" if word == "electron" else word for word in words]) or ("", "")
            watches = any(posixpath.basename(word or "") == "nodemon" for word in words)
            if what in (".", "./") or (watches and not what and {"-x", "--exec", None}.isdisjoint(words)):
                return True
            if any(_starts_folder(word) for word in words if " " in (word or "")):
                return True
        return False


    def _is_application(folder, text, values):
        """A package that nobody imports and no tool loads by its "main"."""
        if any(keys[-1] in _LOAD_MAIN and keys[0].endswith("ependencies") or keys == ("engines", "vscode")
               or (keys[0] == "scripts" and _starts_folder(value)) for keys, value, _ in values):
            return False
        if re.search(r'"private"\s*:\s*true\b', text):
            return True
        started = [file for keys, value, line in values if keys in (("scripts", "start"), ("scripts", "dev"))
                   for file in _script("", line, value)[0]]
        return _PUBLISHED.isdisjoint(keys[0] for keys, _, _ in values) and not all(_ASIDE.fullmatch(file.paths[0]) for file in started)


    def _package(folder, text):
        values = _values(text)
        found, replaced = [], set()
        unused = _is_application(folder, text, values)
        plugin = any(keys == ("name",) and _PLUGIN.fullmatch(value) for keys, value, _ in values)
        for keys, value, line in values:
            field, alone = keys[0], len(keys) == 1
            if field in ("main", "module") and alone:
                found += _file(folder, line, value, _module, leftover=field == "main" and unused and not plugin,
                               by_name=field == "main" and unused and plugin)
            elif (field in ("types", "typings", "browser") and alone) or (field == "bin" and len(keys) < 3):
                found += _file(folder, line, value, _exact)
            elif field in ("browser", "exports", "imports"):
                if value.startswith("./") and not value.endswith("/"):
                    found += _file(folder, line, value, _exact)
            elif _is_command(keys):
                files, paths = _script(folder, line, value)
                found += files
                replaced |= paths
        found += _jest(folder, [(keys[1:], value, line) for keys, value, line in values if keys[0] == "jest"])
        replaced.discard(folder)
        return [file._replace(certain=not _is_below(file.paths[0], replaced)) for file in found]


    def _jest(folder, values):
        """Modules of a Jest configuration, which start at its rootDir."""
        given = [value for keys, value, _ in values if keys == ("rootDir",)]
        root = _inside(folder, given[-1]) if given else folder
        times = collections.Counter(keys for keys, _, _ in values)
        found = []
        for keys, value, line in values:
            listed = len(keys) == 1 and keys[0] in _JEST_MODULES
            if value.startswith(("./", "../", "<rootDir>/")) and (
                    listed or (len(keys) == 2 and keys[0] in ("moduleNameMapper", "transform"))):
                # Of several targets for one pattern, Jest takes the first that exists.
                optional = keys[0] == "moduleNameMapper" and times[keys] > 1
                found += _file(root, line, value, _module, optional=optional)
        return found


    def _typescript(folder, text):
        found = []
        for keys, value, line in _values(text):
            suffix = value.endswith(".json")
            if keys == ("extends",) and value.startswith(("./", "../")):
                found += _file(folder, line, value, lambda path: [path] if suffix else [path, path + ".json"])
            elif keys == ("references", "path"):
                found += _file(folder, line, value, lambda path: [path if suffix else path + "/tsconfig.json"])
            elif keys == ("files",):
                found += _file(folder, line, value, _exact)
        return found


    def _modules(folder, text):
        """Modules that an ESLint or Babel configuration loads."""
        found = []
        for keys, value, line in _values(text):
            while keys[:1] in (("overrides",), ("env",)):
                keys = keys[1 if keys[0] == "overrides" else 2:]
            if keys == ("parserOptions", "project"):
                # It starts at the folder that ESLint is run in, mostly this one or the repository's.
                paths = filter(None, (_inside(start, value) for start in dict.fromkeys((folder, ""))))
                found.append(needs.File(line, tuple(paths), value))
            elif keys in (("extends",), ("parser",), ("plugins",), ("presets",)) and value.startswith(("./", "../")):
                found += _file(folder, line, value, _module)
        return [file for file in found if file.paths]


    def _object(line, text, module_alone=False, certain=True):
        """An object reference such as "pkg.mod:attr [extra]", or a module where one may stand alone."""
        match = _REFERENCE.fullmatch(text) if len(text) <= _LONGEST_PATH else None
        if not match or not (match[2] or module_alone) or (match[2] and match[1].endswith(_FILE_SUFFIXES)):
            return []
        return [needs.Dotted(line, ".".join(filter(None, match.groups())), text, certain=certain or "." in match[1])]


    def _backend(folder, line, value, places):
        """The build backend of a project that keeps it in one of these places."""
        module = value.partition(":")[0].strip().replace(".", "/")
        inside = [path for place in places for path in (_inside(folder, f"{place}/{module}"),) if path]
        paths = [path + end for path in inside for end in (".py", "/__init__.py")]
        return [needs.File(line, tuple(paths), value, "builds with")] if paths else []


    def _pyproject(folder, text):
        values = list(itertools.islice(_read(_TOML, text, "name"), _MOST_VALUES))
        times = collections.Counter(keys for keys, _, _ in values)
        given = {keys: value for keys, value, _ in values}
        backends = [value for keys, value, _ in values if keys == ("build-system", "backend-path")]
        # setuptools goes on without a readme. Others stop.
        lenient = (given.get(("build-system", "build-backend"), "setuptools").startswith("setuptools")
                   or backends or _NOT_BUILT.search(text) is not None)
        found = []
        for keys, value, line in values:
            if backends and keys == ("build-system", "build-backend"):
                found += _backend(folder, line, value, backends)
                continue
            if keys in _READ_BY_BUILDS:
                found += _file(folder, line, value, _itself, optional=lenient)
            elif keys in _HOLD_THE_VERSION and given.get((*keys[:-1], "source"), "file") in ("file", "regex", "code"):
                found += _file(folder, line, value, _itself)
            elif keys[:3] == ("tool", "setuptools", "dynamic") and keys[-1] in ("file", "attr"):
                found += _file(folder, line, value, _itself, optional=True) if keys[-1] == "file" else _object(line, value, True)
                continue
            entry_point = keys[:2] == ("project", "entry-points") and len(keys) == 4
            setting = keys[-1].upper().endswith("SETTINGS_MODULE")
            # In a list, a name without a dot may be a task or a label: "lint:all".
            found += _object(line, value, entry_point or setting, certain=times[keys] == 1)
        return found


    def _ini(pytest_section, folder, text):
        found, section = [], ""
        for number, line in enumerate(text.removeprefix("\ufeff").split("\n"), 1):
            header, setting, directive = _HEADER.fullmatch(line), _SETTING.fullmatch(line), _DIRECTIVE.fullmatch(line.rstrip())
            if header:
                section = header[1]
            elif section == pytest_section and setting:
                found += _object(number, setting[1], True)
            elif section in ("metadata", "options") and directive:
                values = directive[2].split(",") if directive[1] == "file" else ()
                found += _object(number, directive[2], True) if not values else [
                    file for value in values for file in _file(folder, number, value.strip(), _itself, optional=True)]
            elif section == "options.entry_points" and "=" in line and line.lstrip()[0] not in "#;":
                # Only entry points are indented. The names of their groups are not.
                found += _object(number, line.rpartition("=")[2].strip(), line[0].isspace())
        return found


    def source_roots(path, text):
        """Folders that the configuration of pytest or of a build lets Python import from."""
        if path.endswith(".toml"):
            found = [value for keys, value, _ in itertools.islice(_read(_TOML, text, "name"), _MOST_VALUES) if keys in _SOURCE_ROOTS]
        else:
            sections = ((_ROOT_OPTIONS.get(title), "\n".join(lines)) for title, lines in pyimports._sections(text.splitlines()))
            found = [word for option, body in sections if option
                     for value in re.findall(rf"^{option}[ \t]*[=:](.*(?:\n[ \t]+.*)*)", body, re.M) for word in value.split()]
        return [folder for value in found for folder in (_inside(posixpath.dirname(path), value),) if folder is not None]


    def _for_all_targets(keys):
        """Hatch takes the same settings for one kind of package as for all of them."""
        return keys[:3] + keys[5:] if keys[:4] == ("tool", "hatch", "build", "targets") else keys


    def _table_around(text, line):
        """The lines of the TOML table that a line belongs to."""
        lines = text.split("\n")
        heads = [i for i, other in enumerate(lines) if other.lstrip().startswith("[")]
        start = max((i for i in heads if i < line), default=0)
        return "\n".join(lines[start:min((i for i in heads if i >= line), default=len(lines))])


    def written(path, text):
        """Files that the build configured in a pyproject.toml or setup.py writes, so that Git need not have them."""
        folder, name = posixpath.split(path)
        if name == "setup.py":
            return {found for value in _SCM_IN_SETUP.findall(text) for found in (_inside(folder, value),) if found}
        values = list(itertools.islice(_read(_TOML, text, "name"), _MOST_VALUES)) if name == "pyproject.toml" else []
        given, found = {_for_all_targets(keys): value for keys, value, _ in values}, set()
        for keys, value, line in values:
            keys = _for_all_targets(keys)
            if keys not in _WRITTEN_BY_BUILDS:
                continue
            # With a pattern, this hook changes the version in a file that is there.
            if keys[-2:] == ("version", "path") and _PATTERN.search(_table_around(text, line)):
                continue
            folders = [folder]
            if keys[1] == "pdm":
                folders += [posixpath.join(folder, root) for root in ("src", "lib")]
            elif keys[1] == "setuptools_scm" and ("tool", "setuptools_scm", "root") in given:
                folders.append(_inside(folder, given["tool", "setuptools_scm", "root"]))
            found.update(_inside(place, value) for place in folders if place is not None)
        return found - {None}


    _READERS = {
        "package.json": _package,
        "tsconfig.json": _typescript,
        "jest.config.json": lambda folder, text: _jest(folder, _values(text)),
        **dict.fromkeys((".eslintrc", ".eslintrc.json", ".babelrc", ".babelrc.json", "babel.config.json"), _modules),
        "pyproject.toml": _pyproject,
        "setup.cfg": functools.partial(_ini, "tool:pytest"),
        "pytest.ini": functools.partial(_ini, "pytest"),
    }


    def _reader(path):
        folder, _, name = path.rpartition("/")
        reader = _READERS.get(re.sub(r"^[jt]sconfig.*\.json$", "tsconfig.json", name))
        return reader if reader and "node_modules" not in folder.split("/") else None


    def is_manifest(path):
        return _reader(path) is not None


    def parse(path, text):
        """What a manifest names, as needs.Found. For any other file that is nothing."""
        reader = _reader(path)
        try:
            found = reader(posixpath.dirname(path), text) if reader else []
        except RecursionError:
            found = []
        return needs.Found(files=tuple(item for item in found if isinstance(item, needs.File)),
                           dotted=tuple(item for item in found if isinstance(item, needs.Dotted)))

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
manifests = _load_manifests()
def _load_supply():
    """Signs that something the commit lacks is made, installed or supplied in another way.

    A file with such a sign is a note. Nobody can tell from the files alone that it was forgotten.
    """
    import ast
    from functools import cached_property
    import posixpath
    import re



    _EXAMPLE = re.compile(r"(?:^|[._-])(?:example|sample)(?=[._-]|$)|[._-](?:template|tmpl|dist|defaults?)(?=[._-]|$)"
                          r"|^(?:template|tmpl|dist|defaults?)(?=[._-](?:conf|config|settings|secrets|env)\b)", re.I)
    # A script is an example if it is called x.example.js or x_example.py, or if these words are in its name. Others are code.
    _EXAMPLE_OF = re.compile(r".+[._-](?:example|sample)", re.I)
    _CONFIGURES = {"conf", "config", "configuration", "settings", "secret", "secrets", "credential", "credentials", "creds", "env",
                   "environment", "local", "key", "keys", "token", "tokens", "password", "passwords"}
    _LEFT_BEHIND = re.compile(r".*\.(?:log|pid|sock|tmp|bak|so|dll|dylib|pyd|pyc|db|sqlite3?)|(?:.*/)?build[-_]?(?:id|info)(?:\.\w+)?"
                              r"|(?:.*/)?(?!(?:yarn|poetry|cargo|gemfile|composer|flake|uv|pipfile|pdm|bun|mix)\.)[^/]*\.lock", re.I)
    _PRIVATE = re.compile(
        r"(?:^|[._-])(?:credentials?|creds|secrets?|passwords?|passwd|private|local|api[_-]?keys?|kubeconfig|netrc|pgpass"
        r"|htpasswd|npmrc|pypirc|service[_-]?account(?:[_-]?key)?|firebase[_-]adminsdk|id_(?:rsa|dsa|ecdsa|ed25519))(?:[._-]|$)"
        r"|[._-]key\.json$", re.I)
    _PRIVATE_IF_READ = re.compile(
        r"(?:^|[._-])(?:tokens?|env|vault|login)(?:[._-]|$)"
        r"|(?:^|[._-])(?:auth|oauth2?|cookies?|session|keys?|storage[_-]?state)\.(?:json|txt|ya?ml|ini|toml|pickle|pkl)$", re.I)
    _PRIVATE_SCRIPT = re.compile(
        r"(?:.+[._-])?(?:local|private)|local[._-]?settings|secrets?|credentials?|creds|api[_-]?keys?|passwords?", re.I)
    _CLASS = re.compile(r"[A-Z][A-Z0-9]*[a-z][A-Za-z0-9]*")
    _COMPONENTS = (".jsx", ".tsx")
    # Data has these methods too, so a call to one of them does not show that a module has code.
    _OF_VALUES = {*dir(str), *dir(list), *dir(dict), *(
        "concat endsWith every filter find findIndex flat flatMap forEach hasOwnProperty includes indexOf map match push reduce slice "
        "some splice startsWith toJSON toLowerCase toString toUpperCase trim valueOf").split()}
    _TAKES_CLASS = ("new", "extends", "implements", "instanceof", "as", "satisfies")
    _TAKES_TYPE = ("(", "const", "let", "var", "private", "protected", "public", "readonly", "static")
    _FARTHEST = 300  # tokens from the start of a command or a list of parameters
    _TEST = re.compile(r"(?:.*/)?(?:(?:tests?|specs?|__tests__|__mocks__|e2e|cypress)/.*"
                       r"|(?:conftest|tests?|test[_.-][^/]*|[^/]*[_.-](?:tests?|spec))\.\w+)")
    _KEY = re.compile(r".*\.(?:pem|key|p12|pfx|jks|keystore|crt|cer|cert|der|ppk)(?:\.pub)?", re.I)
    _DATA = {"", ".json", ".txt", ".yml", ".yaml", ".ini", ".toml", ".cfg", ".conf", ".env", ".pickle", ".pkl", ".properties",
             ".xml"}
    _INSTALLED = re.compile(r"(.+/)[^/]+\.dist-info/")
    _BUILT = {"dist", "build", "out", "lib-esm", "coverage", ".next", ".nuxt", ".output", ".svelte-kit", ".astro", ".docusaurus",
              ".angular", ".expo", "target", "__pycache__", "node_modules"}
    # These hold build output when the source is in a folder called src beside them.
    _BUILT_FROM_SRC = {"lib", "libs", "es", "esm", "cjs", "umd", "types", "typings", "bundle", "module", "commonjs"}
    _TELLING = ("*.py", "*.js", "*.mjs", "*.cjs", "*.ts", "*.mts", "*.cts", "*.sh", "*.bash", "*.mk", "*Makefile",
                "*makefile", "*justfile", "*Taskfile.y*ml", "*tox.ini", "*package.json", ".github/*.y*ml", ".gitlab-ci.yml")
    _MOST_TELLING = 30
    _MOST_PACKAGES = 300
    _NAMES_AT_ONCE = 50  # A command line on Windows has room for 32 KiB.
    _LONGEST_LINE = 1000
    # What is before and after a path where a make rule, a command line or a build configuration writes or removes it.
    _RULE = (r"^(?=[^\s#])(?:[^#:=]*\s)?", r"(?=[^#:=]*:(?!=))")
    _WRITES = ((r"(?:(?<![\w=-])>|\s-[oO]|--(?:out|dest|target|file(?![\w-]*[\s=]+[\"']?\S*(?:Dockerfile|compose)))[\w-]*)[\s=]*[\"']?",
                r"(?![\w.-])"),
               (r"\b(?:cp|mv|ln|rm|touch|tee|(?<![\w-]\s)install)\s(?:[^;&|]*\s)?[\"']?", r"(?=[\"']?\s*(?:$|[;&|\"\\]))"),
               (r"\b(?:file|filename|outfile|dest|destination|output)[\"']?\s*:\s*[\"'`]", r"(?=[\"'`])"))
    # The same for a folder, and what a file contains that fills one.
    _FILLS = ((r"(?:(?<![\w=-])>|\s-[oOdCP]|\s--(?:out|dest|target|dir|path|prefix|local)[\w-]*)[\s=]*[\"']?", r"(?![\w.-])"),
              (r"\b(?:mkdir|cp|mv|rm|rimraf|rsync|sync|clone)\s(?:[^;&|]*\s)?[\"']?", r"(?=/?[\"']?\s*(?:$|[;&|\"\\]))"))
    _FILLING = ("mkdir|makedirs|extract|unpack|unzip|tar -|clone|copytree|download|retrieve|sync|wget|curl|write|save|dump"
                "|Write|Save|Dump|Download|Extract|rm -|rmtree|rimraf")
    _PLACEHOLDERS = {".gitkeep", ".keep", ".gitignore", "readme", "readme.md", "readme.rst", "readme.txt"}
    _DEFINES = {
        True: r"\bdef\s+%s\b|^[ \t]+%s\s*(?::[^=\n]{1,200})?=(?!=)|\.%s\s*=(?!=)|[\"']%s[\"']",
        False: r"(?<![\w$.])%s\s*(?:\([^()]{0,500}\)\s*(?::[^{;]{1,200})?\{|[:=](?![=>]))|\.%s\s*=(?!=)|[\"'`]%s[\"'`]"}
    _SETS = (r"(?<![\w$.])(?!(?:self|cls|this|(?:module\.)?exports)\.%s\b)[\w$]+(?:\.[\w$]+|\[[^\]\n]{0,100}\]|\(\))*\.%s\s*=(?![=>])"
             r"|(?<![\w.])setattr\(\s*(?!(?:self|cls)\s*,)[^,\n]{1,200},\s*[\"']%s[\"']")
    _SETS_ANY = re.compile(r"(?<![\w.])setattr\(\s*[\w.]+\s*,\s*(?![\"'])")
    _IMPORTED_FROM = r"(?<![\w$.])%s\b[^;'\"()]{0,200}(?:\bfrom\s*|=\s*require\(\s*)[\"']([^'\"\n]+)[\"']"
    _EXTENDS = {True: r"\bclass\s+\w+\s*\([^)]{0,300}?\b(?:%s)\b", False: r"\bextends\s+(?:[\w$]+\.)?(?:%s)\b"}


    def in_output_folder(path, folders, known_only=False):
        """Is this in a build folder that Git has nothing of? `folders` are those with a file in the commit."""
        parts = path.split("/")[:-1]
        for i, part in enumerate(parts):
            if part in _BUILT or (
                    not known_only and part in _BUILT_FROM_SRC and "/".join([*parts[:i], "src"]) in folders):
                return "/".join(parts[:i + 1]) not in folders
        return False


    def is_example(path):
        """Is this an example of a file that is different on each machine?"""
        stem, suffix = posixpath.splitext(posixpath.basename(path))
        found = _EXAMPLE.search(stem + suffix)
        if not found or suffix not in (".py", *jsimports.SUFFIXES):
            return found is not None
        words = {word.lower() for word in re.findall(r"[A-Z]?[a-z]+|[A-Z]+", stem)}
        return not words.isdisjoint(_CONFIGURES) or (
            suffix not in _COMPONENTS and (found[0][0] == "." or _EXAMPLE_OF.fullmatch(stem) is not None))


    def is_private(path, imported):
        """Does a name suggest data for one machine or person? An import takes less for that than a path does."""
        name = posixpath.basename(path)
        stem, suffix = posixpath.splitext(name)
        if suffix == ".py" or (suffix != ".json" and suffix in jsimports.SUFFIXES):
            code = suffix in _COMPONENTS or (suffix != ".py" and stem.lower() in ("password", "passwords"))
            return not code and stem.lower() not in ("local", "private") and _PRIVATE_SCRIPT.fullmatch(stem) is not None
        if _KEY.fullmatch(name):
            return True
        return suffix in _DATA and bool(_PRIVATE.search(name) or not imported and _PRIVATE_IF_READ.search(name))


    def _folders(path):
        return [path[:i] for i, char in enumerate(path) if char == "/"]


    def _python_uses(nodes, stem, ref):
        """What a file takes for code of the module `stem` that it imports, and the names from there that it never reads."""
        of, wanted, bound = pyimports.of, (ref.level, ref.module), {}
        for node in of(nodes, ast.Import, ast.ImportFrom):
            level, module = getattr(node, "level", 0), getattr(node, "module", None) or ""
            for alias in node.names:
                inner = ".".join(filter(None, (module, alias.name)))
                if module.rpartition(".")[2] == stem:
                    found = alias.name if (level, module) == wanted else None
                else:
                    found = "" if alias.name.rpartition(".")[2] == stem and wanted in ((level, module), (level, inner)) else None
                if found is not None:
                    bound[alias.asname or alias.name] = found
        calls = of(nodes, ast.Call)
        types = [call.args[1] for call in calls if pyimports._call_name(call) in ("isinstance", "issubclass") and len(call.args) > 1]
        types += [base for node in of(nodes, ast.ClassDef) for base in node.bases]
        types += [node.annotation for node in of(nodes, ast.arg, ast.AnnAssign)] + [node.type for node in of(nodes, ast.ExceptHandler)]
        types += [node.returns for node in of(nodes, ast.FunctionDef, ast.AsyncFunctionDef)]
        taken = [call.func for call in calls] + [node.exc for node in of(nodes, ast.Raise)]
        taken += [node for outer in of(nodes, *pyimports._DEFINITIONS) for node in outer.decorator_list]
        taken += [node for outer in types if outer for node in ast.walk(outer)]
        names = {pyimports._dotted(node) for node in taken} - {None}
        used = {".".join(filter(None, (inner, name[len(local) + 1:]))) for local, inner in bound.items() for name in names
                if (name + ".").startswith(local + ".")}
        read = {node.id for node in of(nodes, ast.Name)}
        return used - {""}, {inner for local, inner in bound.items() if inner and local not in read}


    def _script_uses(path, tokens, text, spec):
        """The same for a script. Its module is an object, which can be a function or a class too."""
        def value(i):
            return jsimports._value(tokens, i)

        def back(i, *ends):
            return next((j for j in range(i, max(i - _FARTHEST, -1), -1) if value(j) in ends), i)

        closings, bound, used, unread, clauses = jsimports._closings(tokens), {}, set(), set(), set()
        for i, token in enumerate(tokens):
            if token.kind != "str" or token.value != spec:
                continue
            start = end = i
            if value(i - 1) == "from":
                start, end = back(i, "import", "export"), i - 1
            elif value(i - 1) == "(" and value(i - 2) in ("require", "import"):
                member = value(i + 3) if value(i + 2) in (".", "?.") else ""
                before = i - 3 - (value(i - 3) == "await")
                if value(i + 4 if member else i + 2) == "(" and member not in jsimports._ON_PROMISES or value(before) + value(i - 2) == "=>import":
                    used.add(member or "()")  # An import() in a function loads code when it is needed.
                elif value(before) == "=" and value(before - 2) not in (".", "?."):
                    start, end = back(before, "{") - 1 if value(before - 1) == "}" else before - 2, before
            clauses.update(range(start, end + 1))
            j = start + 1
            while j < end:
                if value(j) == "{":
                    pairs, j = jsimports._braced(tokens, j)
                    names = {local: name for name, local in pairs if re.fullmatch(r"[A-Za-z_$][\w$]*", local)}
                else:
                    named = tokens[j].kind == "name" and value(j) != "as" and (value(j) != "type" or value(j + 1) in (",", "from"))
                    names, j = {value(j): member if value(end) == "=" else ""} if named else {}, j + 1
                if value(start) == "export":
                    unread.update(posixpath.basename(path).partition(".")[0] if name == "default" else name for name in names.values())
                else:
                    bound.update({local: "" if name == "default" else name for local, name in names.items()})
            if value(start) == "export" and value(start + 1) == "*":
                unread.add(posixpath.basename(path).partition(".")[0])
        read = set()
        for i, token in enumerate(tokens):
            if token.kind != "name" or token.value not in bound or i in clauses or value(i - 1) in (".", "?.") or (
                    value(i + 1) == ":" and value(i - 1) in ("{", ",")):
                continue
            inner = bound[token.value]
            read.add(token.value)
            if value(i + 1) == "(":
                if value(closings[i + 1] + 1) != "{":  # Otherwise this defines a method of that name.
                    used.add(inner or "()")
            elif value(i - 1) in _TAKES_CLASS or _is_type(tokens, i):
                used.add(inner or "()")
            elif value(i + 1) in (".", "?.") and value(i + 3) == "(" and value(i + 2) not in _OF_VALUES:
                used.add(f"{inner}.{value(i + 2)}".lstrip("."))
        text = jsimports._JSON_COMMENT.sub(lambda match: match[1] or "", text)
        used.update(inner or "()" for local, inner in bound.items()
                    if re.search(rf"<(?:[\w$., \[\]]{{0,100}},\s*)?{re.escape(local)}(?![\w$])", text))
        return used, unread | {inner or local for local, inner in bound.items() if local not in read}


    def _is_type(tokens, i):
        """Is this name the type of a variable, a parameter or a result? In `{ a: Name }` it may be a value."""
        def value(i):
            return jsimports._value(tokens, i)

        if value(i - 1) != ":":
            return False
        if value(i - 2) == ")":
            return value(i + 1) in ("{", "=>")
        start = i - 3 - (value(i - 2) == "?")
        if value(start) != ",":
            return value(start) in _TAKES_TYPE
        depth = 0
        for j in range(start, max(start - _FARTHEST, -1), -1):
            if value(j) in (")", "]", "}"):
                depth += 1
            elif value(j) in jsimports._OPENING:
                if not depth:
                    return value(j) == "("
                depth -= 1
        return False


    def _python_commands(nodes):
        """Each string in code, and those of one list or call with spaces between them. `$` stands for what is no string."""
        def say(node):
            if isinstance(node, ast.Constant):
                return node.value if isinstance(node.value, str) else "$"
            if isinstance(node, (ast.List, ast.Tuple)):
                return " ".join(map(say, node.elts))
            if isinstance(node, ast.JoinedStr):
                return "".join("$" if isinstance(part, ast.FormattedValue) else say(part) for part in node.values)
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
                lists = any(isinstance(side, (ast.List, ast.Tuple)) for side in (node.left, node.right))
                return say(node.left) + " " * lists + say(node.right)
            parts = [part for part in ast.walk(node) if isinstance(part, ast.Constant) and isinstance(part.value, str)]
            return "/".join(["$", *(part.value for part in sorted(parts, key=lambda part: (part.lineno, part.col_offset)))])

        documentation = {id(node.value) for node in pyimports.of(nodes, ast.Expr)}
        return [" ".join(map(say, call.args)) for call in pyimports.of(nodes, ast.Call)] + [
            say(node) for node in pyimports.of(nodes, ast.List, ast.Tuple, ast.JoinedStr, ast.BinOp, ast.Constant)
            if id(node) not in documentation]


    def _script_commands(tokens):
        """The same for a script."""
        closings, found = jsimports._closings(tokens), []
        for start, (kind, value, _) in enumerate(tokens):
            opens = kind == "punct" and value in ("(", "[")
            if not opens and (kind not in ("str", "template") or jsimports._value(tokens, start - 1) in ("(", "[", ",", "+")):
                continue
            said, glue, i = [], False, start + opens
            end = min(closings[start] if opens else len(tokens), start + _FARTHEST)
            while i < end:
                kind, value, _ = tokens[i]
                i += 1
                if kind == "punct":
                    if value == "${":
                        i = closings[i - 1] + 1
                    elif value in ("{", "=>", ";") or not (opens or value in ("+", ".")):
                        break  # What follows is no part of a command.
                    elif value != ".":
                        glue = value == "+"
                    continue
                if said and not (opens or glue):
                    break
                part = value.replace("\0", "$") if kind in ("str", "template") else "$"
                if said and glue:
                    said[-1] += part
                elif part != "$" or said[-1:] != ["$"]:
                    said.append(part)
                glue = False
            found.append(" ".join(said))
        return found


    class Supply:
        def __init__(self, check):
            self.check = check
            self.snapshot = check.snapshot
            self.examples = None
            self.installed = None
            self.tools = None
            self.found = {}
            self.giving = {}
            self.commands = {}
            self.before = {}
            self.loaders = {}

        def is_private(self, path, importer=None, ref=None):
            """Is this data for one machine or person? A module that an import takes classes or functions from is code."""
            return (is_private(path, ref is not None) and path not in self.snapshot.renamed_from.values()
                    and not (ref and self.is_code(path, importer, ref)) and not self.snapshot.exempts(path))

        def is_code(self, path, importer, ref):
            """Does the importer call something in this module, or use a name from it like a class?"""
            found = None if path.endswith(".json") else self.check.syntax("commit", importer)
            if not found or getattr(ref, "types_only", False):
                return bool(found)
            if path.endswith(".py"):
                used, unread = _python_uses(found[1], posixpath.basename(path)[:-3], ref)
            else:
                used, unread = _script_uses(path, found, self.snapshot.text("commit", importer) or "", ref.spec)
            for name in used:
                first, _, rest = name.partition(".")
                if not rest or (_CLASS.fullmatch(first) and rest.partition(".")[0] not in _OF_VALUES):
                    return True
            # Nobody imports data without a use. A class may be there for others to import.
            return any(map(_CLASS.fullmatch, unread))

        def reason(self, path, importer=None, ref=None):
            """Why a file may be missing on purpose, or None. With an importer, what that does counts too."""
            if self.examples is None:
                self.examples = {self.plain(p) for p in self.snapshot.commit if is_example(p)}
                found = (_INSTALLED.match(p) for p in self.snapshot.untracked if ".dist-info/" in p)
                self.installed = tuple({match.group(1) for match in found if match})
            if self.plain(path) in self.examples and not self.snapshot.exempts(path):
                return "an example of it is in Git"
            if path in self.outputs and not self.snapshot.exempts(path):
                return "a build writes it"
            if path.startswith(self.installed) or self.came_along(path):
                return "pip may have installed it"
            return self.given_by(path, importer, ref) if importer else None

        @cached_property
        def outputs(self):
            """Files that the builds configured in this commit write."""
            s = self.snapshot
            paths = [path for path in s.commit if posixpath.basename(path) in ("pyproject.toml", "setup.py")]
            s.load(filter(None, (s.blob_id("commit", path) for path in paths)))
            return {found for path in paths for found in manifests.written(path, s.text("commit", path) or "")}

        def given_by(self, path, importer, ref):
            """Why a module or a template may come from what the importer itself does, or None."""
            if isinstance(ref, needs.Template):
                if importer not in self.loaders:
                    self.loaders[importer] = self.loader(importer)
                other = self.loaders[importer]
                return f"{other!r} may take it from elsewhere" if other else None
            if hasattr(ref, "what") or self.snapshot.exempts(path):
                return None
            return f"{importer!r} may make it first" if self.makes_first(importer, ref.line, path) else None

        def makes_first(self, importer, line, path):
            """Does a file make a module, or hand its path to something, before it loads that on this line?"""
            if importer not in self.before:
                found = self.check.syntax("commit", importer)
                self.before[importer] = None if found is None else (
                    pyrefs.made_before(importer, self.snapshot.text("commit", importer), *found) if importer.endswith(".py")
                    else jsrefs.made_before(importer, found))
            return self.before[importer] is not None and self.before[importer](line, path)

        def loader(self, importer):
            """This file, or one that it imports, if the template loaders there look in no folder."""
            for other in (importer, *sorted(self.loaded(importer))) if importer.endswith(".py") else ():
                found = self.check.syntax("commit", other) if other.endswith(".py") else None
                answer = pyrefs.takes_templates_from_elsewhere(*found) if found else None
                if answer or (answer is False and other == importer):
                    return other if answer else None
            return None

        def is_for_some_environments(self, importer, ref):
            """Does a settings file load this only where a variable of the environment says so?"""
            found = self.check.syntax("commit", importer) if importer.endswith(".py") and not hasattr(ref, "what") else None
            return found is not None and pyrefs.is_for_some_environments(
                importer, self.snapshot.text("commit", importer), *found, ref.line)

        def came_along(self, path):
            """Is this Python package in a folder that Git has nothing of, beside one that the project requires?"""
            s, folder = self.snapshot, posixpath.dirname(path)
            while folder + "/__init__.py" in s.untracked:
                folder = posixpath.dirname(folder)
            if not path.endswith(".py") or not folder or folder in s.directories_kept:
                return False
            beside = {other[len(folder) + 1:].partition("/")[0] for other in s.untracked if other.startswith(folder + "/")}
            return any(self.check.is_dependency(path, name.removesuffix(".py"), "untracked")
                       for name in sorted(beside)[:_MOST_PACKAGES])

        def plain(self, path):
            """config.json for config.example.json and example.config.json"""
            folder, name = posixpath.split(path)
            return posixpath.join(folder, _EXAMPLE.sub("", name).lstrip("._-"))

        def file_reason(self, path, importer):
            """The same for a file that is named by its path rather than imported."""
            if _LEFT_BEHIND.fullmatch(path):
                reason = "a program may leave it behind"
            elif in_output_folder(path, self.snapshot.directories_kept) or self.has_source(path) or self.is_tool_output(path):
                reason = "a build may create it"
            elif maker := self.maker(path, importer):
                reason = f"{maker!r} may create it"
            elif handler := self.handler(importer):
                reason = f"{handler!r} may do without it"
            else:
                reason = self.reason(path)
            return None if reason and self.snapshot.exempts(path) else reason

        def maker(self, path, importer):
            """A committed file that may create this one, or that fills a folder around it which Git has nothing of."""
            def first(others, makes):
                # The reader of the importer knows what else that does with the file.
                return next((other for other in others if (other != importer or not self.is_script(other)) and makes(other)), None)

            new = {folder for folder in _folders(path) if folder not in self.used_folders}
            return (first(self.naming(posixpath.basename(path)), lambda other: self.makes(other, path))
                    or (importer if self.is_script(importer) and self.writes(importer, path, _WRITES[:2], True) else None)
                    or first(self.filling(new), lambda other: self.fills(other, path, new)))

        @cached_property
        def used_folders(self):
            """Folders with a committed file that does more than keep or explain the folder."""
            return {folder for path in self.snapshot.commit if posixpath.basename(path).lower() not in _PLACEHOLDERS
                    for folder in _folders(path)}

        def has_source(self, path):
            built = self.check.built_from([[path]])
            return built is not None and built[0] == "committed"

        def forgotten_source(self, path):
            """The untracked source of a build that Git does not have either: a.ts for a.js, or src/a.ts for lib/a.js."""
            s, stem, suffix = self.snapshot, *posixpath.splitext(path)
            beside = [stem + other for other in jsimports._MAPPED.get(suffix, ()) if not other.startswith(".d.")]
            found = next((source for source in beside if source in s.untracked), None)
            built = None if found or path in s.commit else self.check.built_from([[path]])
            return built[1][0] if built and built[0] == "untracked" else found

        def is_tool_output(self, path):
            """Does the configuration of a bundler or a test runner write to this place?"""
            if self.tools is None:
                self.tools = [other for other in sorted(self.snapshot.commit) if jsrefs.is_tool_config(other)]
            places = [path, *_folders(path)]
            return any(not self.check.made(other)[0].isdisjoint(places) for other in self.tools)

        def handler(self, importer):
            """A committed file that imports this reader and handles the error for a missing file."""
            python = importer.endswith(".py")
            for other in self.naming(*(("FileNotFoundError", "OSError", "IOError") if python else ("ENOENT",))):
                if other != importer and other.endswith(".py") == python and self.is_script(other):
                    lines = self.lines_importing(other, importer)
                    if lines and (not python or self.check.copes(other, lines)):
                        return other
            return None

        def lines_importing(self, other, path):
            """The lines on which a committed file imports this one."""
            refs = self.check.refs("commit", other) or ()
            return {ref.line for ref in refs for name in (None, *(ref.names if path.endswith(".py") else ()))
                    if self.check.find("commit", other, ref, name) == path}

        def look_up(self, paths):
            """Do what naming() needs for many files with a few searches."""
            s = self.snapshot
            names = sorted({posixpath.basename(path) for path in paths if path in s.untracked})
            for start in range(0, len(names), _NAMES_AT_ONCE) if len(names) > 1 else ():
                some = names[start:start + _NAMES_AT_ONCE]
                others = self.search("-F", *(part for name in some for part in ("-e", name)))
                s.load(filter(None, (s.blob_id("commit", other) for other in others)))
                texts = [(other, s.text("commit", other) or "") for other in others]
                self.found.update({("-F", "-e", name): [other for other, text in texts if name in text] for name in some})

        def naming(self, *names):
            """Committed scripts and build files that contain one of these names."""
            return self.search("-F", *(part for name in names for part in ("-e", name)))[:_MOST_TELLING * len(names)]

        def filling(self, folders):
            """Committed scripts and build files that name one of these folders and seem to fill one."""
            names = sorted({re.sub(r"[][\\.*+?(){}^$|]", r"\\\g<0>", posixpath.basename(folder)) for folder in folders})
            whole = f"(^|[^[:alnum:]_])({'|'.join(names)})([^[:alnum:]_]|$)"
            return self.search("-E", "--all-match", "-e", _FILLING, "-e", whole)[:_MOST_TELLING] if names else []

        def search(self, *patterns):
            if patterns not in self.found:
                _, raw = _git(self.snapshot.repo, "grep", "--cached", "-l", "-z", "-I", "--full-name", "--no-color",
                              "--no-textconv", *patterns, "--", *(":/" + pattern for pattern in _TELLING), check=False)
                paths = [path.decode("utf-8", "surrogateescape") for path in raw.split(b"\0") if path]
                self.found[patterns] = [path for path in paths if path in self.snapshot.commit]
            return self.found[patterns]

        def is_script(self, path):
            return path.endswith((".py", *jsimports.SUFFIXES)) and not jsrefs.is_tool_config(path)

        def makes(self, other, path):
            """Does a committed file create this one, or hand its path to something that may?"""
            if self.is_script(other):
                return any(not places.isdisjoint([path, *_folders(path)]) for places in self.check.made(other)) or (
                    self.writes(other, path, _WRITES[:2], True))
            if other.endswith((".mk", "akefile")):
                return self.writes(other, path, (_RULE, *_WRITES))
            return self.writes(other, path, _WRITES[-1:] if jsrefs.is_tool_config(other) else _WRITES)

        def fills(self, other, path, folders):
            """Does a committed file make one of these folders, or files in it that can be this one?"""
            if self.is_script(other):
                return any(place in folders or (jsrefs.may_be(place, path) and not folders.isdisjoint(_folders(place)))
                           for place in self.check.made(other)[0])
            return any(self.writes(other, folder, _FILLS) for folder in folders)

        def writes(self, other, path, patterns, code=False):
            """Does a line of a build file or a shell script write to this place, or a command line in code?"""
            name = posixpath.basename(path)
            lines = self.said(other) if code else (self.snapshot.text("commit", other) or "").splitlines()
            lines = [line for line in lines if name in line and len(line) <= _LONGEST_LINE][:_MOST_TELLING]
            return any(self.agrees(match.group(1) or "", path) for before, after in patterns for line in lines
                       for match in re.finditer(before + r"([^\s\"'`;&|<>=:]*/)?" + re.escape(name) + after, line))

        def said(self, other):
            """Lines of the strings in a script. Only these can be commands, not its names and comments."""
            if other not in self.commands:
                found = self.check.syntax("commit", other)
                try:
                    texts = () if not found else _python_commands(found[1]) if other.endswith(".py") else _script_commands(found)
                except RecursionError:
                    texts = ()
                self.commands[other] = list(dict.fromkeys(line for text in texts for line in text.splitlines()))
            return self.commands[other]

        def agrees(self, folder, path):
            """Can a file in `folder`, as a command names it, be this one?"""
            folder = re.sub(r"^(?:\.{0,2}/)+", "", folder)
            return bool(re.search(r"[$%{]", folder)) or ("/" + path).endswith("/" + folder + posixpath.basename(path))

        def member_reason(self, member, path, importer, removed):
            """Why something may still have a member that the staged `path` does not give it, or None."""
            s, python = self.snapshot, path.endswith(".py")
            now, head = self.check.members("commit", path), self.check.members("head", s.renamed_from.get(path, path))
            reader = pymembers if python else jsmembers
            if removed and now and head and reader.holders(now, member) - reader.holders(head, member):
                return f"something else in {path!r} has it now"
            if now and reader.heirs(now, member):
                return f"another class in {path!r} has it"
            names = set(now.own if now else ())
            user = self.check.members("commit", importer)
            if names and user and self.extends(names, python).search(s.text("commit", importer) or ""):
                names |= user.own  # Classes that derive from these get what the importer asks of itself.
            extends = self.extends(names, python) if names else None
            for other, text, sets, more in self.suppliers(member, path):
                if _TEST.fullmatch(other) and not _TEST.fullmatch(importer):
                    continue  # What a test patches is only different while the test runs.
                if sets or (removed and more) or (extends and extends.search(text)):
                    return f"{other!r} may supply it"
            return None

        def suppliers(self, member, path):
            """Other files that give something this member: (file, text, on an object from elsewhere?, more often than in HEAD?)."""
            s, python = self.snapshot, path.endswith(".py")
            key = member, path, len(s.blobs)  # Only what was read so far counts.
            if key not in self.giving:
                defines = re.compile(_DEFINES[python].replace("%s", re.escape(member)), re.M)
                sets = re.compile(_SETS.replace("%s", re.escape(member)))
                loaded, suffixes = (self.loaded(path), (".py",)) if python else ((), jsimports.SUFFIXES)
                self.giving[key] = found = []
                for other in sorted(other for other in s.commit if other.endswith(suffixes) and other != path):
                    text = s.blobs.get(s.blob_id("commit", other)) or ""
                    count = len(defines.findall(text)) if member in text else 0
                    given = (other in loaded and _SETS_ANY.search(text)) or (member in text and any(
                        self.is_own(other, text, re.search(r"[\w$]+", re.sub(r"^setattr\(", "", match[0]))[0]) for match in sets.finditer(text)))
                    if given or count:
                        before = s.text("head", s.renamed_from.get(other, other)) if other in s.changed else text
                        found.append((other, text, bool(given), count > len(defines.findall(before or ""))))
            return self.giving[key]

        def is_own(self, other, text, name):
            """Can this name be an object of the project? Not if the file imports it from elsewhere, like `requests` in `requests.get = fake`."""
            s = self.snapshot
            if not other.endswith(".py"):
                found = re.search(_IMPORTED_FROM.replace("%s", re.escape(name)), text)
                return not found or found[1].startswith(".") or self.check.find(
                    "commit", other, jsimports.Ref(0, found[1], (), False)) is not None
            for node in pyimports.of((self.check.syntax("commit", other) or ((), ()))[1], ast.Import, ast.ImportFrom):
                for alias in node.names:
                    if (alias.asname or alias.name.partition(".")[0]) == name and not getattr(node, "level", 0):
                        top = (getattr(node, "module", None) or alias.name).partition(".")[0]
                        return any(map(s.exists, self.check.python_tiers("commit", other, 0, top)[0]))
            return True

        def extends(self, names, python):
            return re.compile(_EXTENDS[python].replace("%s", "|".join(map(re.escape, sorted(names)))))

        def loaded(self, path):
            """Files of the project that a Python module imports."""
            refs = self.check.refs("commit", path) or ()
            return {self.check.find("commit", path, ref) for ref in refs if not ref.attribute} - {None}

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
supply = _load_supply()
def _load_pages():
    """Files that HTML pages name, and the templates, static files and tag libraries that templates of Django and Jinja name.

    Only what stands in the text counts. What a template engine, a script or a server fills in is left out.
    """
    import bisect
    import html
    import posixpath
    import re
    from urllib.parse import quote, unquote



    _PAGES = (".html", ".htm")
    _ENGINES = (".j2", ".jinja", ".jinja2")
    _OTHERS = (".txt", ".xml", ".md")
    # The files that parse() reads, for `git grep`.
    SEARCHED = (*(f":/*{suffix}" for suffix in _PAGES + _ENGINES), *(f":/*templates/*{suffix}" for suffix in _OTHERS))

    _LOADS = {"script": ("src",), "link": ("href",), "img": ("src", "srcset"), "source": ("src", "srcset"), "video": ("src", "poster"),
              "audio": ("src",), "track": ("src",), "embed": ("src",), "iframe": ("src",), "object": ("data",)}
    _RELATIONS = {"stylesheet", "icon", "apple-touch-icon", "apple-touch-icon-precomposed", "mask-icon", "manifest", "preload", "modulepreload"}
    # Browsers take what is in these for text, or do not load it.
    _ONLY_TEXT = {name: re.compile(rf"<(/?){name}(?=[\s/>])", re.I)
                  for name in ("script", "style", "template", "noscript", "textarea", "title", "xmp", "iframe")}
    _ELSEWHERE = re.compile(r"[A-Za-z][\w+.-]*:|//|[#?]|$")
    _MOST_NAMES = 2000

    # What a template engine fills in or leaves out, and how that ends.
    _ENDS = {"{{": "}}", "{%": "%}", "{#": "#}", "<%": "%>", "<?": "?>", "${": "}"}
    _FILLED = r"\{[{%#]|<[%?]|\$\{"
    _NEXT = re.compile(rf"<!--|</?([A-Za-z][^\s/>]*)|{_FILLED}")
    _FILLED_HERE = re.compile(_FILLED)
    _STATEMENT = re.compile(r"\{[{%#]")
    _VALUE_ENDS = {'"': re.compile(f'"|{_FILLED}'), "'": re.compile(f"'|{_FILLED}"), "": re.compile(rf"[\s>]|{_FILLED}")}
    _GAP = re.compile(r"[\s/]*")
    _NAME = re.compile(r"[^\s/>=][^\s/>={]*")
    _EQUALS = re.compile(r"\s*=\s*")

    _UNTOUCHED = {word: re.compile(rf"\{{%[-+]?\s*end{word}\b") for word in ("comment", "raw", "verbatim")}
    _NAMED = re.compile(r"""(extends|include|import|from|static)\s*(?:"([^"]+)"|'([^']+)')(?:\s*$|\s+(\w+)\s*(\w*))""")
    # What may follow the name. Anything else changes it.
    _FOLLOWS = {"extends": ("",), "include": ("", "with", "only", "ignore", "without"), "import": ("as",), "from": ("import",), "static": ("", "as")}
    _VERBS = {"extends": "extends", "include": "includes", "import": "imports", "from": "imports"}
    _STATIC = re.compile(r"""(?<![\w.])(?:(url_for)\(\s*["']static["']\s*,\s*(?:\w+\s*=\s*[\w.]+\s*,\s*){0,5}(?:filename|path)\s*=|static\()"""
                         r"""\s*(?:"([^"]+)"|'([^']+)')\s*[,)]""")
    _LIBRARY = re.compile(r"\w+(?:\.\w+)*")
    _OF_DJANGO = {"static", "staticfiles", "admin_static", "i18n", "l10n", "tz", "cache", "humanize", "log", "flatpages", "admin_urls", "admin_list",
                  "admin_modify", "admin_filters", "comments", "future"}

    _GENERATED = re.compile(r"""<meta\s(?:[^>]{0,500}\s)?name\s*=\s*["']?generator\b|\bgenerated\s+(?:by|with|using|at|on|from)\b"""
                            r"""|\bcreated\s+(?:using\b|at\s+\d)""", re.I)
    _OUTPUT = re.compile(r"(?:^|/)(?:_site|_build|htmlcov|storybook-static|[\w.-]+-report)/")
    # Bundlers put a hash of the content in names: main.8f3b2c1d.js, index-DiwrgTda.css.
    _HASHED = re.compile(r"[.-](?:(?=[0-9]*[a-f])(?=[a-f]*[0-9])[0-9a-f]{8,}|(?![A-Z][a-z]+\.)(?=[\w-]*[A-Z])(?=[\w-]*[a-z0-9])[\w-]{8})"
                         r"(?:\.(?:chunk|bundle|min))?\.\w+$")
    _MADE_FROM = {".css": (".scss", ".sass", ".less", ".styl", ".pcss", ".postcss"), ".js": (".ts", ".tsx", ".mts", ".jsx", ".coffee")}
    _VITE = ("vite.config.js", "vite.config.ts", "vite.config.mjs", "vite.config.mts", "vite.config.cjs", "vite.config.cts")


    def _is_template(path):
        return path.endswith(_ENGINES) or (path.endswith(_PAGES + _OTHERS) and "templates" in path.split("/")[:-1])


    def is_output(path):
        """Would a build or a test runner write a file with this name? Git may have others of that folder."""
        return supply.in_output_folder(path, ()) or _OUTPUT.search(path) is not None or _HASHED.search(path) is not None


    def reads(path):
        """Is this a page or a template that somebody may have written?"""
        return (path.endswith(_PAGES) or _is_template(path)) and not is_output(path)


    def sources(path):
        """Names of files from which a build makes a style sheet or a script with this name."""
        stem, suffix = posixpath.splitext(posixpath.basename(path))
        plain = re.sub(r"[.-]min$", "", stem)
        return {plain + other for other in _MADE_FROM.get(suffix, ())} | ({plain + suffix} if plain != stem else set())


    def words(path):
        """Texts of which a page or template has one if it names this file."""
        folder, name = posixpath.split(path)
        if name.endswith(".py"):
            return [name[:-3]] if "templatetags" in folder.split("/") and name != "__init__.py" else []
        found = [name, quote(name, errors="surrogateescape"), html.escape(name)]
        return found + [posixpath.basename(folder) + "/"] if name == "index.html" and folder else found


    class _Reader:
        """Goes through a text once, so that no text can make it slow."""

        def __init__(self, text):
            self.text = text
            self.missing = set()
            self.breaks = [match.start() for match in re.finditer("\n", text)]

        def line(self, position):
            return bisect.bisect_left(self.breaks, position) + 1

        def after(self, end, position):
            """Where the text goes on after the next `end`, or None without one."""
            found = -1 if end in self.missing else self.text.find(end, position)
            if found < 0:
                self.missing.add(end)
                return None
            return found + len(end)

        def value(self, position):
            """An attribute value, or None if a part of it is filled in, where it starts and where the text goes on."""
            quoted = self.text[position:position + 1]
            quoted = quoted if quoted in _VALUE_ENDS else ""
            start = position = position + len(quoted)
            known = True
            while match := _VALUE_ENDS[quoted].search(self.text, position):
                end = _ENDS.get(match.group())
                if not end:
                    return self.text[start:match.start()] if known else None, start, match.start() + len(quoted)
                known, position = False, self.after(end, match.end()) or match.end()
            return None, start, None

        def attributes(self, position):
            """The attributes of a tag, as {name: (value, where it starts)}, and where the text goes on. That is None in a tag without end."""
            found, text = {}, self.text
            while position is not None:
                position = _GAP.match(text, position).end()
                following = text[position:position + 1]
                if following in ("", ">"):
                    return found, position + 1 if following else None
                filled = _FILLED_HERE.match(text, position)
                if filled:
                    position = self.after(_ENDS[filled.group()], filled.end()) or filled.end()
                    continue
                name = _NAME.match(text, position)
                position = name.end() if name else position
                equals, value = _EQUALS.match(text, position), ("", position)
                if equals:
                    *value, position = self.value(equals.end())
                if name:
                    found.setdefault(name.group().lower(), tuple(value))
            return found, None

        def elements(self):
            """Yield the name and the attributes of every start tag that a browser acts on."""
            text, position = self.text, 0
            while match := _NEXT.search(text, position):
                opening, position = match.group(), match.end()
                if opening == "<!--":
                    position = self.after("-->", position - 2)
                elif opening in _ENDS:
                    position = self.after(_ENDS[opening], position) or position
                else:
                    name = match[1].lower()
                    found, position = self.attributes(position)
                    if position is not None and opening[1] != "/":
                        yield name, found
                        position = self.end_of(name, position) if name in _ONLY_TEXT else position
                if position is None:
                    return

        def end_of(self, name, position):
            """Where an element ends that holds only text."""
            depth = 1
            for match in _ONLY_TEXT[name].finditer(self.text, position):
                depth += -1 if match[1] else name == "template"
                if not depth:
                    return match.start()
            return None

        def statements(self):
            """Yield ({{ or {%, what is in it, where it starts) for what a template engine acts on."""
            position = 0
            while match := _STATEMENT.search(self.text, position):
                opening, start = match.group(), match.end()
                position = self.after(_ENDS[opening], start)
                if position is None:
                    position = start
                    continue
                inner = self.text[start:position - 2].strip("-+ \t\r\n")
                word = re.match(r"\w*", inner).group() if opening == "{%" else ""
                if word in _UNTOUCHED:
                    end = _UNTOUCHED[word].search(self.text, position)
                    if not end:
                        return
                    position = end.start()
                elif opening != "{#":
                    yield opening, inner, start


    def _candidates(value):
        """The addresses in a srcset: each may have a size after it, and a comma ends it."""
        found, wanted = [], True
        for word in value.split():
            if not wanted:
                _, comma, word = word.partition(",")
                wanted = bool(comma)
            if wanted and word.strip(","):
                found.append(word.strip(","))
                wanted = word.endswith(",")
        return found


    def _address(value):
        """The path in an address, or None if it is on another host or in this page."""
        value = html.unescape(value).strip().replace("\\", "/")
        return None if _ELSEWHERE.match(value) else unquote(re.split("[?#]", value, maxsplit=1)[0]).replace("%PUBLIC_URL%/", "", 1)


    def _served(folder, read):
        """The folders where /logo.svg can be, if Vite serves this one."""
        package = read(posixpath.join(folder, "package.json"))
        served = any(read(posixpath.join(folder, name)) is not None for name in _VITE) or jsimports.declares(package or "", "vite")
        return (folder, posixpath.join(folder, "public")) if served else ()


    def _files(path, reader, read):
        """Files that the browser loads for a page."""
        folder, base, named = posixpath.dirname(path), None, {}
        for name, attributes in reader.elements():
            if name == "base" and "href" in attributes and base is None:
                base = attributes["href"][0] or ""
                if not base or (_address(base) is None):
                    return []
            related = (attributes.get("rel", ("",))[0] or "").lower().split()
            for attribute in _LOADS.get(name, ()) if name != "link" or not _RELATIONS.isdisjoint(related) else ():
                value, start = attributes.get(attribute, ("", 0))
                for address in _candidates(value or "") if attribute == "srcset" else [value or ""]:
                    address = _address(address)
                    if address and len(named) < _MOST_NAMES:
                        named.setdefault(address, (start, "onerror" in attributes))
        found, served, before = [], _served(folder, read), posixpath.dirname(_address(base) + "x") if base else ""
        for address, (start, optional) in named.items():
            place = posixpath.join(before, address) + ("index.html" if address.endswith("/") else "")
            folders = [folder, *served[1:]]
            if place.startswith("/"):
                place, folders = posixpath.normpath(place).lstrip("/"), served
            places = dict.fromkeys(filter(None, (manifests._inside(above, place) for above in folders)))
            if places:
                found.append(needs.File(reader.line(start), tuple(places), address, optional=optional))
        return found


    def _above(path):
        """The folders around a file, from the nearest to the root."""
        parts = path.split("/")[:-1]
        return ["/".join(parts[:count]) for count in range(len(parts), -1, -1)]


    def _templates(path, reader):
        """Templates, static files and libraries that a template asks its engine for, and the templates that it names by their place."""
        found, beside, folders = {}, {}, _above(path)
        while "templates" in folders[0].split("/"):
            del folders[0]
        own = () if _in_templates(path) else tuple(folders)
        for opening, inner, start in reader.statements():
            if len(found) + len(beside) >= _MOST_NAMES:
                break
            line = reader.line(start)
            for call in _STATIC.finditer(inner):
                name = jsimports._join("", (call[2] or call[3]).lstrip("/"))
                if name:
                    places = tuple(posixpath.join(folder, "static") for folder in folders) if call[1] else ()
                    found.setdefault(("static", name), needs.Template(line, name, places, verb="names", place="static"))
            match = _NAMED.match(inner) if opening == "{%" else None
            if match and (match[4] or "") in _FOLLOWS[match[1]]:
                kind, name = match[1], match[2] or match[3]
                optional = (match[4], match[5]) == ("ignore", "missing")
                if kind == "static":
                    name = "" if name.endswith("/") else jsimports._join("", name.lstrip("/"))
                    if name:
                        found.setdefault((kind, name), needs.Template(line, name, verb="names", place=kind))
                elif name.startswith(("./", "../")):
                    places = manifests._inside(posixpath.dirname(path), name)
                    if places:
                        beside.setdefault(name, needs.File(line, (places,), name, _VERBS[kind], optional))
                else:
                    found.setdefault(("templates", name), needs.Template(line, name, own, optional, _VERBS[kind]))
            elif opening == "{%" and inner.startswith("load"):
                given = inner.split()[1:]
                for name in given[-1:] if given[-2:-1] == ["from"] and len(given) > 2 else given:
                    if _LIBRARY.fullmatch(name) and name not in _OF_DJANGO and "from" not in given[:1]:
                        found.setdefault(("templatetags", name), needs.Template(line, name, verb="loads", place="templatetags"))
        return list(beside.values()), list(found.values())


    def _in_templates(path):
        return "templates" in path.split("/")[:-1]


    def parse(path, text, read):
        """What a page or a template names, as needs.Found. `read` gives the text of another file, or None."""
        reader = _Reader(text)
        files = _files(path, reader, read) if path.endswith(_PAGES) and not _GENERATED.search(text) else []
        beside, templates = _templates(path, reader) if _is_template(path) else ([], [])
        return needs.Found(files=(*files, *beside), templates=tuple(templates))

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
pages = _load_pages()
def _load_references():
    """Needs that are not plain imports: paths, module names in strings, templates and members.

    commitcheck reads the files and keeps the results. This module decides what a
    need means for the commit.
    """
    from functools import partial
    import os
    import posixpath
    import re



    _LARGE = 5 * 1024 * 1024
    _PROJECT = ("manage.py", "pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "package.json")
    # Django and packages for it bring these templates. A project may only replace them.
    _PACKAGED_TEMPLATE = re.compile(r"(?:admin|admin_doc|rest_framework|debug_toolbar|django_filters|socialaccount)/.+"
                                    r"|registration/(?:logged_out|password_\w+)\.\w+")
    _MOST_MATCHES = 5
    _BY_NAME = re.compile(r"(?:^|(?<=/))(templates|static|templatetags)/")
    UNDEFINED = "without it the script gets undefined"


    def _same(one, other):
        """Is it the same need, perhaps on another line?"""
        if isinstance(one, needs.Use) and isinstance(other, needs.Use):
            return one[1:4] == other[1:4]
        return type(one) is type(other) and one.what == other.what


    class References:
        def __init__(self, check):
            self.check = check
            self.snapshot = check.snapshot
            self.supply = check.supply
            self.by_name = None
            self.lookups = {}

        def run(self, importer, affected):
            found = self.check.needs("commit", importer)
            if affected is None:
                self.supply.look_up(need.paths[0] for need in found.files)
            for need in found.files:
                self.file(importer, need, affected)
            for need in found.dotted:
                self.dotted(importer, need, affected)
            for need in found.templates:
                self.template(importer, need, affected)
            for need in found.patterns if affected is None else ():
                self.pattern(importer, need)

        def note(self, state, path, importer, need, reason):
            self.check.add(self.check.notes, state, path, importer, need, f"{need.what}; {reason}")

        def find(self, view, importer, need):
            """The same need in another version of the file, or None."""
            found, members = self.check.needs(view, importer), self.check.members(view, importer)
            options = (*(found.files + found.templates if found else ()), *(members.uses if members else ()))
            return next((other for other in options if _same(other, need)), None)

        def failed_before(self, importer, need):
            head = self.snapshot.head
            old = self.snapshot.renamed_from.get(importer, importer)
            need = self.find("head", old, need) or (self.taken_over(need) if old not in head else None)
            if isinstance(need, needs.File):
                return not any(path in head for path in need.paths)
            if isinstance(need, needs.Template):
                return not self.templates(need, head)
            return need is not None and bool(self.lookup("head", old).answer(old, need)[1])

        def taken_over(self, need):
            """The same need in a file that this commit changes or deletes, for code that moved to a new file."""
            s = self.snapshot
            for path in sorted((s.changed | s.head.keys() - s.commit) & s.head.keys()) if isinstance(need, needs.File) else ():
                if posixpath.basename(need.paths[0]) in (s.text("head", path) or ""):
                    found = self.check.needs("head", path)
                    other = next((other for other in (found.files if found else ()) if set(other.paths) & set(need.paths)), None)
                    if other:
                        return other
            return None

        def file(self, importer, need, affected):
            if affected is not None and affected.isdisjoint(need.paths):
                return
            s = self.snapshot
            state, hits = s.locate([[path] for path in need.paths])
            if state == "committed" or s.committed(need.paths[0]):
                return
            path = hits[0] if hits else need.paths[0]
            source = self.supply.forgotten_source(path) if state != "gone" and (
                manifests.is_manifest(importer) or self.is_certain(importer, need)) else None
            if source:
                self.check.report(importer, need, None, ("untracked", [source]))
            elif state == "none":
                self.left_behind(importer, need)
            elif state == "ignored":
                if not ((manifests.is_manifest(importer) or pages.reads(importer)) and supply.in_output_folder(path, s.directories_kept)):
                    self.check.report(importer, need, None, (state, hits))
            elif state in ("untracked", "gone") and self.supply.is_private(path):
                self.note("private", path, importer, need, "its name looks private")
            elif state == "untracked" and self.is_large(path):
                self.note("large", path, importer, need, "it is over 5 MiB")
            elif not self.is_certain(importer, need):
                self.note("ambiguous", path, importer, need, "the program may create it or do without it")
            elif state == "gone" and (need.leftover or (need.by_name and "/" in importer)) and not self.is_a_dependency(importer):
                # A plugin at the root may be installed from elsewhere. One in a workspace is for the packages around it.
                self.note("ambiguous", path, importer, need, "nothing may use this entry")
            elif state == "gone" and s.would_ignore(path):
                self.note("ambiguous", path, importer, need, "a build may create it")
            elif reason := None if need.optional else self.reason(path, importer):
                self.note("ambiguous", path, importer, need, reason)
            else:
                self.check.report(importer, need, None, (state, hits))

        def reason(self, path, importer):
            """Why the commit may lack a file on purpose that is named by its path, or None."""
            reason = self.supply.file_reason(path, importer)
            if reason or not pages.reads(importer) or self.snapshot.exempts(path):
                return reason
            sources, project = pages.sources(path), self.project(importer)
            made = pages.is_output(path) or (sources and any(
                posixpath.basename(other) in sources and other.startswith(project) for other in self.snapshot.commit))
            return "a build may create it" if made else None

        def left_behind(self, importer, need):
            """A file that moved may still count its paths from the folder it was in. For a page that is up to its server."""
            s = self.snapshot
            old = None if pages.reads(importer) else s.renamed_from.get(importer)
            before = self.find("head", old, need) if old else None
            if before and not s.commit.isdisjoint(before.paths) and self.is_certain(importer, need) and not (
                    self.supply.file_reason(need.paths[0], importer)):
                self.check.broken(importer, importer, need, None, f"but {before.paths[0]!r} did not move with it")

        def is_certain(self, importer, need):
            """Does this surely fail without the file?"""
            if need.library and self.check.locate_python(importer, 0, need.library)[0] != "none":
                return False  # A function of this project may cope without it.
            first = self.check.run_first([importer]) if need.verb == "runs" and importer.endswith(".py") else ()
            return need.certain and not any("chdir" in (self.snapshot.text("commit", path) or "") for path in first)

        def is_a_dependency(self, manifest):
            """Does another package.json of the commit depend on this package?"""
            s = self.snapshot
            name = next((value for keys, value, _ in manifests.strings(s.text("commit", manifest) or "") if keys == ("name",)), None)
            others = [s.text("commit", path) or "" for path in sorted(s.commit)
                      if posixpath.basename(path) == "package.json" and path != manifest] if name else ()
            return any(keys[0].endswith("ependencies") and keys[1:] == (name,) for text in others if name in text
                       for keys, _, _ in manifests.strings(text) if keys)

        def is_large(self, path):
            try:
                return os.stat(os.path.join(self.snapshot.top, path)).st_size > _LARGE
            except OSError:
                return False

        def dotted(self, importer, need, affected):
            """The longest part of `a.b.c` that is a module decides. What follows is a name in it."""
            if need.runs and need.certain:
                _, hits = self.check.locate_python(importer, 0, need.name)
                if not hits or hits[0].endswith("/__init__.py"):
                    main = pyimports.Ref(need.line, 0, need.name + ".__main__", (), need.optional, text=need.text)
                    self.check.check_python(importer, main, affected)
            parts = need.name.split(".")
            for count in range(len(parts), 0, -1):
                module = ".".join(parts[:count])
                state, hits = self.check.locate_python(importer, 0, module)
                if state != "none":
                    break
            else:
                return
            if need.certain:
                names = tuple(parts[count:count + 1])
                ref = pyimports.Ref(need.line, 0, module, names, need.optional, text=need.text)
                self.check.check_python(importer, ref, affected)
            elif affected is None and state == "untracked":
                self.note("ambiguous", hits[0], importer, need, "it may not be a module name")

        def templates(self, need, paths):
            """Files among `paths` that the name of a template, a static file or a tag library can stand for."""
            if need.folders:
                found = [posixpath.join(folder, need.name) for folder in need.folders]
                return [path for path in found if path in paths]
            if self.by_name is None:
                self.by_name = {}
                s = self.snapshot
                for path in sorted(s.commit | s.untracked | s.head.keys()):
                    for match in _BY_NAME.finditer(path) if "node_modules/" not in path else ():
                        name = path[match.end():]
                        if match[1] == "templatetags":
                            name = re.sub(r"(?:/__init__)?\.py$", "", name).replace("/", ".")
                        self.by_name.setdefault((match[1], name), []).append(path)
            return [path for path in self.by_name.get((need.place, need.name), ()) if path in paths]

        def template(self, importer, need, affected):
            s = self.snapshot
            if self.templates(need, s.commit):
                return
            project = self.project(importer)
            for state, paths in (("untracked", s.untracked), ("gone", s.head)):
                hits = [path for path in self.templates(need, paths) if path.startswith(project) and not self.is_collected(path, need)]
                if hits and (affected is None or not affected.isdisjoint(hits)):
                    if _PACKAGED_TEMPLATE.fullmatch(need.name) or self.is_packaged(importer, need, hits[0]):
                        self.note("ambiguous", hits[0], importer, need, "an installed package may supply it")
                    elif (need.place == "templates" or not need.folders) and any(path.endswith("/" + need.name) for path in s.commit):
                        pass
                    elif reason := self.reason(hits[0], importer) if pages.reads(importer) and not need.optional else None:
                        self.note("ambiguous", hits[0], importer, need, reason)
                    else:
                        self.check.report(importer, need, None, (state, hits))
                if hits:
                    return

        def is_collected(self, path, need):
            """Is this in a folder into which Django copies the static files of all apps, those of its admin among them?"""
            return need.place == "static" and path[:-len(need.name)] + "admin/css/base.css" in self.snapshot.untracked

        def is_packaged(self, importer, need, path):
            """Is what a page names installed, or may a package for Django bring it? django-crispy-forms has crispy_forms/ and crispy_forms_tags."""
            if not pages.reads(importer) or "/site-packages/" in path:
                return pages.reads(importer)
            if need.place != "templatetags" and "/" not in need.name:
                return False
            name = re.split("[/.]", need.name)[0].replace("_", "-").lower()
            packages = [other[len("django-"):] for other in self.check.declared("commit", importer) if other.startswith("django-")]
            return any(name == package or name.startswith(package + "-") for package in packages)

        def project(self, path):
            """The nearest folder above a file that holds a project, with a slash, or ""."""
            while "/" in path:
                path = path.rpartition("/")[0]
                if any(f"{path}/{name}" in self.snapshot.commit for name in _PROJECT):
                    return path + "/"
            return ""

        def pattern(self, importer, need):
            names = pyimports.files(need.path) if importer.endswith(".py") else (
                [path for tier in jsimports.candidates(need.path) for path in tier])
            wanted = re.compile("|".join("[^/]+".join(map(re.escape, name.split("*"))) for name in names))
            matches = [path for path in sorted(self.snapshot.untracked) if wanted.fullmatch(path)]
            for path in matches[:_MOST_MATCHES]:
                self.note("ambiguous", path, importer, need, "part of the name is only known at run time")

        def new_lookup(self, view, script):
            reader = jsmembers if script else pymembers
            target = self.check.script_target if script else self.check.python_target
            return reader.Lookup(partial(self.check.members, view), partial(target, view))

        def lookup(self, view, importer):
            script = not importer.endswith(".py")
            if (view, script) not in self.lookups:
                self.lookups[view, script] = self.new_lookup(view, script)
            return self.lookups[view, script]

        def use(self, importer, need, affected):
            """Warn only when one version surely lacks the member and another surely has it."""
            s = self.snapshot
            path, problem = self.lookup("commit", importer).answer(importer, need)
            if not problem:
                return
            if self.lookup("work", importer).answer(importer, need)[1] == "":
                def works(view):
                    return self.new_lookup(view, not importer.endswith(".py")).answer(importer, need)[1] == ""

                for edited in self.check.edits_needed(works):
                    if affected is not None and edited not in affected:
                        continue
                    reason = need.member and self.supply.member_reason(need.member, edited, importer, False)
                    if reason:
                        self.note("ambiguous", edited, importer, need, reason)
                    else:
                        self.check.warn("unstaged", edited, importer, need, None,
                                        f"{need.what}; the staged copy {problem}, the unstaged one is different")
                return
            old = s.renamed_from.get(importer, importer)
            source, left = self.lookup("head", old).answer(old, need)
            # A base class in another file may be what lost it.
            source = next((new for new, moved in s.renamed_from.items() if moved == source), source)
            culprit = source if source in s.commit else path
            if left == "" and (affected is None or culprit in affected):
                removed = problem.startswith("has no")
                reason = removed and need.member and self.supply.member_reason(need.member, culprit, importer, True)
                line = self.check.fails_at(importer, need.line, need.owners[:1], need.member) if removed and need.member else need.line
                if reason:
                    self.note("ambiguous", culprit, importer, need, reason)
                elif line is None:
                    self.note("optional", culprit, importer, need, UNDEFINED)
                else:
                    self.check.broken(culprit, importer, need._replace(line=line), None,
                                      "which this commit removes" if removed else f"which now {problem}")

    from types import SimpleNamespace
    return SimpleNamespace(**locals())
references = _load_references()
def _load_commitcheck():
    """Find imports that work on disk but not in the commit about to be made.

    Each import in the index is resolved twice: against the files the commit would
    contain, then against what is here. Only a difference between the two is
    reported. Committed files are read from Git blobs. Tracked working files are
    read only to see whether an unstaged edit supplies a missing name. Untracked
    and ignored files are matched by path and never opened.
    """
    from functools import partial
    import hashlib
    import os
    import posixpath
    import re
    import unicodedata



    _MAX_BLOB = 1024 * 1024
    _MAX_TOTAL = 64 * 1024 * 1024
    _MAX_FILES = 20000
    _MOST_PAGES = 500
    _MOST_WORDS = 100
    _MAX_DEPENDENCIES = 256 * 1024
    _MAX_LOCK = 8 * 1024 * 1024
    _MAX_HELD = 128 * 1024
    _NOTHING = needs.Found()
    _OTHER_SOURCE = (".vue", ".svelte", ".astro", ".mdx", ".pyi", ".go", ".rs", ".java", ".kt", ".rb", ".php", ".c",
                     ".cc", ".cpp", ".h", ".hpp", ".cs", ".swift", ".scala", ".ipynb", ".pyx")
    _COMPILED = (".pyx", ".c", ".cpp", ".so", ".pyd")
    _IMPORTS_PYTHON = (".pyi", ".pyx", ".ipynb")
    _IMPORTS_SCRIPTS = (".vue", ".svelte", ".astro", ".mdx")
    _SHEBANG = re.compile(r"#!.*\b(?:python|node)")
    _EXEMPTING_RULE = re.compile(rb"[^\n]*?:\d+:!(?:[^\t\n]*/)?([^\t\n/]+)\t")  # from `git check-ignore -v`
    _DEPENDENCIES = {"pyproject.toml", "setup.py", "setup.cfg", "Pipfile", "environment.yml", "environment.yaml"}
    _DECLARATIONS = (".d.ts", ".d.mts", ".d.cts")
    _REGULAR = (b"100644", b"100755")
    _LINKS = (b"120000", b"160000")
    _SCRIPT_CONFIG = re.compile(r"(?:[tj]sconfig[\w.-]*|package)\.json")
    _PYTHON_LOCK_FILES = ("uv.lock", "poetry.lock", "pdm.lock", "Pipfile.lock")
    _LOCK_FILES = ("package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock")
    # Python files that run before others and often extend sys.path for them.
    _RUN_FIRST = ("conftest.py", "manage.py")
    _IMPORTS = re.compile(r"\b(?:from|import|require)\b")
    _MOST_STARS = 200
    _MOST_NEIGHBORS = 30
    _DOT_SPECIFIER = re.compile(r"""["'](?:\.{1,2}/)*\.{1,2}/?["']""")


    def _is_python(path):
        return path.endswith(".py")


    def _lists_packages(path):
        """Does a file list Python packages from outside the repository? All in a folder `requirements` do."""
        folder, _, name = path.rpartition("/")
        if name.endswith((".txt", ".in")):
            return "requirements" in name or folder.rpartition("/")[2] == "requirements"
        return name in _DEPENDENCIES


    def _is_source(path):
        return _is_python(path) or path.endswith(jsimports.SUFFIXES)


    def _normal(name):
        return unicodedata.normalize("NFC", name)


    def _spec(ref):
        return ref.spec if hasattr(ref, "spec") else "." * ref.level + ref.module


    def _mentions(refs, ref, name):
        return any(_spec(other) == _spec(ref) and (name is None or name in other.names) for other in refs)


    def _given(ref):
        """The names that an import makes known: total for `from shop import total`, cart for `import shop.cart`."""
        return sorted(ref.names) or [ref.module.rpartition(".")[2]]


    def _names_module(ref):
        return hasattr(ref, "module")


    def _blob_id(text):
        """The id of a file with this text in a repository that uses SHA-1. It saves asking Git for most files."""
        data = text.encode("utf-8")
        return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest().encode()


    def _is_typescript(path):
        return path.endswith((".ts", ".tsx", ".mts", ".cts")) and not path.endswith(_DECLARATIONS)


    def _described(ref, name):
        if hasattr(ref, "what"):
            return ref.what
        if getattr(ref, "text", ""):
            return f"names {ref.text!r}"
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
            self.exempted = {}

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

        def exempts(self, path):
            """Does an ignore rule exempt this file by name, like `!team.local.js` after `*.local.js`?"""
            if self.excludes is None:
                self.excludes = _excludes(self.repo)
            if path not in self.exempted:
                _, raw = _git(self.repo, *self.excludes, "check-ignore", "-v", "--no-index", "--",
                              os.path.join(self.top, path), check=False)
                rule = _EXEMPTING_RULE.match(raw)
                self.exempted[path] = rule is not None and rule[1] == os.fsencode(posixpath.basename(path))
            return self.exempted[path]

        def unread(self, view, path):
            """Why a file's text is not available."""
            if self.blob_id(view, path) in self.absent:
                return "not downloaded in this partial clone"
            return "over 1 MiB or not UTF-8"

        def committed(self, path):
            """In the commit, or behind a link or a submodule in it. If that is not checked out, nobody knows."""
            if path in self.commit or not path.startswith(self.links):
                return path in self.commit
            link = next(link for link in self.links if path.startswith(link))
            return os.path.exists(os.path.join(self.top, path)) or not self._listing(os.path.join(self.top, link))

        def ignored(self, path):
            # Git may know the file in another letter case.
            known = {path, self.folded.get(path.lower())} & self.index.keys()
            return path not in self.untracked and not known and self.on_disk(path)

        def locate(self, tiers):
            """Say where an import's target is, preferring what will be committed."""
            # A lone declaration file describes a module but cannot be loaded.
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


    def _module_name(path):
        """What an import calls a source file: client for client.js, client.ts and client/index.js."""
        return re.sub(r"(?:/(?:__init__|index))?\.\w+$", "", path), _is_python(path)


    def _seems_to_import(text, names):
        """Does a line of this text name one of these modules after `import`, `from` or `require`?"""
        starts = ((line, _IMPORTS.search(line)) for line in text.splitlines())
        return any(start and names.search(line, start.end()) for line, start in starts)


    class _Check:
        def __init__(self, snapshot):
            self.snapshot = snapshot
            self.held = {}
            self.held_size = 0
            self.parsed = {}
            self.needed = {}
            self.shapes = {}
            self.added = {}
            self.lost_members = set()
            self.losers = set()
            self.supply = supply.Supply(self)
            self.references = references.References(self)
            self.tiers = {}
            self.warnings = {}
            self.notes = {}
            self.skipped = {}
            self.checked = 0
            self.dynamic = 0
            self.aliases = set()
            self.configs = {}
            self.chosen = {}
            self.edited = None
            self.mapped = {}
            self.layouts = {}
            self.script_folders = {}
            self.mapping = None
            self.packages = None
            self.untracked_packages = None
            self.requirements = {}
            self.dependency_files = sorted(filter(_lists_packages, self.snapshot.commit))
            self.additions = {}
            self.mapped_by = {}
            self.bundled = {}
            self.locks = {}
            self.project_names = {}
            self.creations = {}
            self.source_roots = {}
            self.head_directories = None
            self.visited = None

        def plain(self, view, path):
            """A view is "head", "commit", "work" or a set: the commit with the unstaged copies of these paths."""
            return view if isinstance(view, str) else "work" if path in view else "commit"

        def version(self, view, path):
            """HEAD and the commit often hold the same text. One reading serves both."""
            if self.visited is not None:
                self.visited.add(path)
            view = self.plain(view, path)
            return path, "work" if view == "work" else self.snapshot.blob_id(view, path)

        def syntax(self, view, path):
            """What the parser makes of a file. Recent results are kept for the other readers."""
            key = self.version(view, path)
            if key not in self.held:
                text = self.snapshot.text(self.plain(view, path), path) if _is_source(path) else None
                found = None
                if text is not None:
                    found = pyimports.syntax(text) if _is_python(path) else jsimports.read_tokens(path, text)
                size = len(text or "")
                if self.held_size + size > _MAX_HELD:
                    self.held.clear()
                    self.held_size = 0
                self.held[key] = found
                self.held_size += size
            return self.held[key]

        def module(self, view, path):
            key = self.version(view, path)
            if key not in self.parsed:
                s, found = self.snapshot, self.syntax(view, path)
                if found is None:
                    self.parsed[key] = None
                    if isinstance(view, str) and view != "work" and s.blob_id(view, path) in s.absent:
                        self.skipped[path] = s.unread(view, path)
                else:
                    self.parsed[key] = (pyimports.module(path, *found, s.exists) if _is_python(path)
                                        else jsimports.module(path, found))
            return self.parsed[key]

        def needs(self, view, path):
            """What a source file, manifest or page names besides its plain imports, or None."""
            key = self.version(view, path)
            if key not in self.needed:
                text = self.snapshot.text(self.plain(view, path), path)
                found = None if text is None or manifests.is_manifest(path) else self.syntax(view, path)
                if text is not None and manifests.is_manifest(path):
                    self.needed[key] = manifests.parse(path, text)
                elif text is not None and pages.reads(path):
                    self.needed[key] = pages.parse(path, text, self.reader(view))
                elif found is None:
                    self.needed[key] = None
                else:
                    self.needed[key] = (pyrefs.collect(path, text, *found) if _is_python(path)
                                        else jsrefs.collect(path, found))
            return self.needed[key]

        def members(self, view, path):
            """Classes, signatures and objects of a source file, and its uses of others, or None."""
            key = self.version(view, path)
            if key not in self.shapes:
                found = self.syntax(view, path)
                self.shapes[key] = None if found is None else (
                    pymembers.collect(*found) if _is_python(path)
                    else jsmembers.collect(path, found, self.snapshot.text(self.plain(view, path), path)))
            return self.shapes[key]

        def made(self, path):
            """Files and folders that a committed script makes, and those it hands to something that may."""
            if path not in self.creations:
                found = self.syntax("commit", path)
                self.creations[path] = (set(), set()) if found is None else (
                    pyrefs.made(path, self.snapshot.text("commit", path), *found) if _is_python(path)
                    else jsrefs.made(path, found))
            return self.creations[path]

        def copes(self, path, lines):
            """Does a committed Python file handle a missing file where it uses what it imports on these lines?"""
            found = self.syntax("commit", path)
            return found is not None and pyrefs.copes(*found, lines)

        def edits_needed(self, works):
            """The unstaged edits that `works(view)` cannot do without."""
            self.visited = set()
            works("work")
            edited, self.visited = [path for path in sorted(self.visited) if self.has_unstaged_edit(path)], None
            needed = set(edited)
            for path in edited:
                if works(frozenset(needed - {path})):
                    needed.discard(path)
            return sorted(needed)

        def refs(self, view, path):
            """Imports of a file, with the computed ones that can be worked out. None if it is unreadable."""
            module, needed = self.module(view, path), self.needs(view, path)
            return None if module is None or needed is None else [*module.refs, *needed.refs]

        def present(self, view):
            return self.snapshot.head if view == "head" else self.snapshot.commit

        def added_roots(self, view, importer):
            """Folders that this file, or one that runs before it, puts at the start and at the end of sys.path."""
            key = view, importer
            if key not in self.added:
                s, folder = self.snapshot, posixpath.dirname(importer)
                before = [path for path in (importer, *self.run_first([importer])) if _is_python(path)]
                texts = {path: s.text(self.plain(view, path), path) or "" for path in before}
                found = [self.needs(view, path) or _NOTHING for path in before
                         if "sys.path" in texts[path] or "addsitedir" in texts[path]]
                first, last = [root for need in found for root in need.roots], [root for need in found for root in need.last_roots]
                if folder and (manifests.is_manifest(importer) or posixpath.basename(importer) == "setup.py"):
                    first += [folder, folder + "/src", folder + "/lib"]
                last += self.configured_roots(view, importer)
                self.added[key] = [tuple(root.rstrip("/") for root in dict.fromkeys(roots)) for roots in (first, last)]
            return self.added[key]

        def configured_roots(self, view, importer):
            """Folders that configuration files above this file let Python import from."""
            found = []
            for path in (posixpath.join(folder, name) for folder in sorted(_above(importer)) for name in manifests.WITH_ROOTS):
                if path in self.present(view):
                    key = self.version(view, path)
                    if key not in self.source_roots:
                        self.source_roots[key] = manifests.source_roots(path, self.snapshot.text(self.plain(view, path), path) or "")
                    found += self.source_roots[key]
            return found

        def run_first(self, paths):
            folders = set().union(*map(_above, paths)) if paths else set()
            found = {posixpath.join(folder, name) for folder in folders for name in _RUN_FIRST} & self.snapshot.commit
            return sorted(found - set(paths))

        def python_tiers(self, view, importer, level, module, package_only=False):
            added = ((), ()) if level else self.added_roots(view, importer)
            key = posixpath.dirname(importer), level, module, package_only, *added
            if key not in self.tiers:
                s = self.snapshot
                stems = pyimports.stems(importer, level, module, s.known, s.directories.__contains__,
                                        s.commit, s.projects, *added, requires=partial(self.requires, importer))
                modules = [name for stem in stems for name in pyimports.files(stem, package_only)]
                self.tiers[key] = stems, [modules, [name + "i" for name in modules]]
            return self.tiers[key]

        def locate_python(self, importer, level, module):
            s = self.snapshot
            stems, (modules, stubs) = self.python_tiers("commit", importer, level, module, not module)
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
            # A copy under some other tracked directory may be a source root we do not know,
            # unless the importer itself lives in the package it names.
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
            """A declared requirement may supply a top-level name, or a part of a namespace, this commit has no copy of."""
            s, top, part = self.snapshot, module.split(".")[0], ".".join(module.split(".")[:2])
            stems, tiers = self.python_tiers("commit", importer, 0, top)
            if top in s.projects or part in s.projects or self.first("commit", tiers[:1]):
                return False
            name, now = top.replace("_", "-").lower(), self.declared("commit", importer)
            if any(stem in s.namespaces for stem in stems):
                # acme-auth supplies acme.auth beside the acme.web of this repository.
                held = self.python_tiers("commit", importer, 0, part)[0]
                return pyimports._normalized(part) in now and not any(stem in s.namespaces or stem + ".py" in s.commit for stem in held)
            usual = pyimports.suppliers(part)
            if state != "gone" or not usual.isdisjoint(now):
                return not usual.isdisjoint(now)
            # pymongo does not supply mongo, but PyYAML added while yaml.py goes does supply yaml.
            return not {"py" + name, name + "py"}.isdisjoint(now - self.declared("head", importer))

        def declared(self, view, importer):
            """Names of the packages that files at or above the importer, or scripts beside it, list, and of those they bring along."""
            key = view, posixpath.dirname(importer)
            if key not in self.requirements:
                locks = (posixpath.join(folder, name) for folder in _above(importer) for name in _PYTHON_LOCK_FILES)
                self.requirements[key] = pyimports.with_others(set().union(
                    *(self.listed(view, path) for path in self.requirement_files(importer)), *(self.locked(view, path) for path in locks),
                    *(pyimports.script_requirements(text) for text in self.scripts_beside(view, importer))))
            return self.requirements[key]

        def locked(self, view, path):
            """Names of the packages in a lock file. Many are too large for the other readers."""
            s, oid = self.snapshot, self.snapshot.blob_id(view, path)
            if oid and oid not in self.locks:
                sizes = contextio._sizes(s.repo, [oid], skip_missing=True)
                texts = contextio._texts(s.repo, {oid: size for oid, size in sizes.items() if size <= _MAX_LOCK})
                self.locks[oid] = pyimports.locked(path, texts.get(oid, ""))
            return self.locks.get(oid, set())

        def scripts_beside(self, view, importer):
            """Texts of the Python files in the folder of the importer."""
            s, folder = self.snapshot, importer[:importer.rfind("/") + 1]
            paths = [path for path in self.present(view) if path.startswith(folder) and _is_python(path) and "/" not in path[len(folder):]]
            s.load(filter(None, (s.blob_id(view, path) for path in paths)))
            return [s.text(view, path) or "" for path in paths]

        def requires(self, importer, root):
            """Does a file at or above the importer list the project of this repository that has this source root?"""
            s = self.snapshot
            if root not in self.project_names:
                folder = root if pyimports._holds_project(root, s.commit) else posixpath.dirname(root)
                files = (posixpath.join(folder, name) for name in ("pyproject.toml", "setup.cfg", "setup.py"))
                names = (pyimports.project_name(path, s.text("commit", path) or "") for path in files)
                self.project_names[root] = next(filter(None, names), None)
            return self.project_names[root] in self.declared("commit", importer)

        def requirement_files(self, importer):
            """Files at or above the importer that list Python packages from outside this repository."""
            above = _above(importer)
            above |= {posixpath.join(folder, "requirements") for folder in above}
            return [path for path in self.dependency_files if posixpath.dirname(path) in above]

        def listed(self, view, path):
            """Names of the packages that one requirement file or package.json lists."""
            text = self.snapshot.text(view, path) or ""
            if len(text) > _MAX_DEPENDENCIES:
                self.skipped[path] = "dependency file over 256 KiB"
                return set()
            return set(jsimports.dependencies(text)) if path.endswith(".json") else pyimports.requirements(path, text)

        def unstaged_packages(self, importer):
            """Files like these, or package.json files for a script, with the packages that only their unstaged copies list."""
            s, key = self.snapshot, (posixpath.dirname(importer), _is_python(importer))
            if key not in self.additions:
                files = (self.requirement_files(importer) if key[1] else
                         [posixpath.join(folder, "package.json") for folder in sorted(_above(importer))])
                self.additions[key] = {path: self.listed("work", path) - self.listed("commit", path) for path in files
                                       if path in s.commit and self.has_unstaged_edit(path) and s.text("commit", path) is not None}
            return self.additions[key]

        def suppliers(self, importer, ref):
            """Names of the outside packages that may supply an import, or nothing for a relative one."""
            if _spec(ref).startswith("."):
                return set()
            return pyimports.suppliers(ref.module, ref.names) if _names_module(ref) else jsimports.suppliers(importer, ref.spec)

        def unlisted(self, importer, ref):
            """Report a package from outside this repository that only unstaged edits of manifests list."""
            edited = {} if ref.optional else self.unstaged_packages(importer)
            names = self.suppliers(importer, ref) if edited else set()
            found = [path for path in edited if not names.isdisjoint(edited[path])]
            if not found or self.has_supplier(importer, ref, names) or self.works_unlisted(importer, ref, names):
                return False
            for path in found:
                self.warn("unstaged", path, importer, ref, None, _described(ref, None) + "; only the unstaged copy lists it")
            return True

        def has_supplier(self, importer, ref, names):
            """Does the commit, Python or Node supply this import, which no file in the commit resolves?"""
            if _names_module(ref):
                return not (names.isdisjoint(self.declared("commit", importer)) and self.is_unknown(importer, ref.module.split(".")[0]))
            return (jsimports.built_in(ref.spec) or jsimports.package_name(ref.spec) in self.workspaces()
                    or any(self.is_package(importer, name) for name in names))

        def works_unlisted(self, importer, ref, names):
            """Did a staged file import this package before, or does unchanged code near the importer, with nothing that lists it?"""
            s = self.snapshot
            old = {s.renamed_from.get(path, path) for path in s.changed if _is_source(path) and _is_python(path) == _is_python(importer)}
            name = ref.module.split(".")[0] if _names_module(ref) else jsimports.package_name(ref.spec)
            return any(not names.isdisjoint(self.suppliers(path, other)) and not (
                           other.optional or self.has_supplier(path, other, names) or self.find("head", path, other))
                       for view, paths in (("head", sorted(old & s.head.keys())), ("commit", self.naming(importer, name)))
                       for path in paths for other in self.refs(view, path) or ())

        def naming(self, importer, name):
            """Unchanged code in the same language and the same top folder that contains this name, up to a limit."""
            s, (folder, below, _) = self.snapshot, importer.partition("/")
            start = ":/" + re.sub(r"[][*?\\]", r"\\\g<0>", folder) + "/*" if below else ":(top,glob)*"
            _, raw = _git(s.repo, "grep", "--cached", "-l", "-z", "-I", "-w", "-F", "--full-name", "--no-color", "--no-textconv", "-e", name,
                          "--", *(start + suffix for suffix in ((".py",) if _is_python(importer) else jsimports.SUFFIXES)), check=False)
            paths = (path.decode("utf-8", "surrogateescape") for path in raw.split(b"\0") if path)
            return [path for path in paths if path in s.commit and path not in s.changed][:_MOST_NEIGHBORS]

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
            return jsimports.workspaces(self.workspace_files(view))

        def workspace_files(self, view):
            s = self.snapshot
            paths = [path for path in sorted(self.present(view)) if "node_modules/" not in path
                     and posixpath.basename(path) in ("package.json", "pnpm-workspace.yaml")]
            s.load(filter(None, (s.blob_id(view, path) for path in paths)))
            return {path: s.text(view, path) or "" for path in paths}

        def new_packages(self):
            """Folders of the workspaces that have an untracked package.json."""
            if self.untracked_packages is None:
                found = [posixpath.dirname(path) for path in sorted(self.snapshot.untracked)
                         if path.endswith("/package.json") and "node_modules/" not in path]
                listed = jsimports.workspace_folders(self.workspace_files("commit")) if found else None
                self.untracked_packages = [folder for folder in found if listed(folder)]
            return self.untracked_packages

        def new_package(self, importer, name):
            """The folder in new_packages() that the commit must mean by this name, or None. Nothing in it is read."""
            found = [folder for folder in self.new_packages() if posixpath.basename(folder) == name.rpartition("/")[2]]
            if len(found) != 1 or name in self.workspaces():
                return None
            place, version = self.asked_for("commit", importer, name)
            if version is None:
                place, version = self.asked_for("work", importer, name)
            given = re.fullmatch(r"(?:file|link|portal):(.*)", version or "")
            if given:
                certain = posixpath.normpath(posixpath.join(place, given[1])) == found[0]
            else:
                certain = re.fullmatch(r"workspace:[\w.*^~+-]*", version or "") or (
                    re.fullmatch(r"[\w.*^~<>=| +-]*", version or "") and self.is_own_scope(name)
                    and not self.comes_from_registry(importer, name, found[0]))
            return found[0] if certain else None

        def asked_for(self, view, importer, name):
            """The version of a package that the closest package.json asks for, after the folder of that file."""
            for folder in sorted(_above(importer), key=len, reverse=True):
                listed = jsimports.dependencies(self.snapshot.text(view, posixpath.join(folder, "package.json")) or "")
                if isinstance(listed.get(name), str):
                    return folder, listed[name]
            return "", None

        def is_own_scope(self, name):
            """Do packages of this repository have the scope of this name? Types of other packages are all in @types."""
            scope = name.partition("/")[0] + "/"
            return scope.startswith("@") and scope != "@types/" and any(other.startswith(scope) for other in self.workspaces())

        def comes_from_registry(self, importer, name, folder):
            """Did HEAD ask for this package already, or does a lock file or node_modules have another one than this folder?"""
            s = self.snapshot
            if self.asked_for("head", s.renamed_from.get(importer, importer), name)[1] is not None:
                return True
            for above in _above(importer):
                installed = os.path.join(s.top, above, "node_modules", name)
                if os.path.isdir(installed) and not os.path.samefile(installed, os.path.join(s.top, folder)):
                    return True
            return any(jsimports.locked(s.text("commit", posixpath.join(above, lock)) or "", name)
                       for above in _above(importer) for lock in _LOCK_FILES)

        def check_dependencies(self, manifest):
            """Report the untracked packages of this repository that a staged package.json newly lists."""
            s = self.snapshot
            before = jsimports.dependencies(s.text("head", s.renamed_from.get(manifest, manifest)) or "")
            listed = jsimports.dependencies(s.text("commit", manifest) or "") if self.new_packages() else {}
            for name in sorted(name for name in listed if before.get(name) != listed[name]):
                folder = self.new_package(manifest, name)
                if folder:
                    line = next((line for keys, _, line in manifests.strings(s.text("commit", manifest))
                                 if len(keys) == 2 and keys[1] == name and keys[0].lower().endswith("dependencies")), 1)
                    self.report(manifest, needs.File(line, (), name, "lists"), None, ("untracked", [folder + "/package.json"]))

        def read_config(self, path):
            s = self.snapshot
            if path in s.commit:
                return s.text("commit", path)
            # A deleted package's manifest still says what its name used to load.
            deleted = path.endswith("/package.json") and posixpath.dirname(path) not in s.directories_kept
            return s.text("head", path) if deleted else None

        def reader(self, view):
            return partial(self.snapshot.text, "head") if view == "head" else self.read_config

        def js_tiers(self, view, importer, spec):
            key = view == "head", posixpath.dirname(importer), spec
            if key not in self.tiers:
                self.tiers[key] = jsimports.resolve(importer, spec, self.reader(view), self.snapshot.exists,
                                                    self.workspaces(), self.configs.setdefault(key[0], {}))
            return self.tiers[key]

        def branches(self, view, importer, ref):
            """Files that conditional exports or imports pick for this reference, as (path, certain)."""
            folder, name = posixpath.split(importer)
            key = view == "head", folder, posixpath.splitext(name)[1], ref.spec, ref.required
            if key not in self.chosen:
                self.chosen[key] = jsimports.branches(importer, ref, self.reader(view), self.snapshot.exists,
                                                      self.workspaces(), self.configs.setdefault(key[0], {}))
            return [] if ref.types_only else self.chosen[key]

        def wanted(self, view, importer, ref):
            """Lists of candidates. The import needs one file of each list."""
            tiers = self.js_tiers(view, importer, ref.spec)
            if not isinstance(tiers, list):
                return []
            certain = [jsimports.candidates(path) for path, sure in self.branches(view, importer, ref) if sure]
            return [one for one in certain if self.is_known(one)] if certain else [tiers]

        def is_known(self, tiers):
            """Is one of these files, or its source, in Git or untracked?"""
            s = self.snapshot
            built = [tier for path, *_ in tiers for tier in self.sources("commit", path)]
            return any(path in files for tier in (*tiers, *built) for path in tier
                       for files in (s.commit, s.untracked, s.head))

        def python_target(self, view, importer, level, module):
            """The file an import loads in one version, or None if the name may be an object."""
            ref = pyimports.Ref(0, level, module, (), False)
            path = self.find(view, importer, ref)
            if len(self.namesakes(view, importer, ref)) > 1:
                return None
            parent, _, leaf = module.rpartition(".")
            if path and leaf and (parent or level):
                package = self.find(view, importer, ref._replace(module=parent))
                if package and self.provides(view, package, leaf) is not False:
                    return None
            return path

        def namesakes(self, view, importer, ref):
            """All files an absolute import can load. The folder it starts from decides."""
            found = self.python_tiers(view, importer, ref.level, ref.module, not ref.module)[1][0] if not ref.level else ()
            return [path for path in found if path in self.present(view)]

        def script_target(self, view, importer, spec):
            """The file a specifier loads in one version, or None if that depends on the environment."""
            ref = jsimports.Ref(0, spec, (), False)
            if "?" in spec or sum(path in self.present(view) for path, _ in self.branches(view, importer, ref)) > 1:
                return None
            path = self.find(view, importer, ref)
            if path and path.endswith(_DECLARATIONS) and not _is_typescript(importer):
                # Only TypeScript reads it. Node loads the script beside it.
                scripts = ([[p for p in tier if not p.endswith(_DECLARATIONS)] for tier in tiers]
                           for tiers in self.wanted(view, importer, ref))
                path = next(filter(None, (self.first(view, tiers) for tiers in scripts)), None)
            return path

        def first(self, view, tiers):
            return next((path for tier in tiers for path in tier if path in self.present(view)), None)

        def source(self, view, tiers):
            """The source of build output that Git does not have."""
            return next(filter(None, (self.first(view, self.sources(view, path)) for path, *_ in tiers)), None)

        def sources(self, view, path):
            """Where the source of a build may be. A folder with scripts in Git is no build."""
            if view not in self.script_folders:
                self.script_folders[view] = {posixpath.dirname(p) for p in self.present(view) if p.endswith(jsimports.SUFFIXES)}
            if posixpath.dirname(path) in self.script_folders[view]:
                return []
            return jsimports.sources(path, self.reader(view), self.layouts.setdefault(view == "head", {}))

        def built_from(self, tiers):
            """Where the source of build output that Git does not have is, as locate() says it."""
            found = dict(self.snapshot.locate(self.sources("commit", path)) for path, *_ in reversed(tiers))
            state = next((state for state in ("committed", "untracked", "gone") if state in found), None)
            return state and ("ambiguous" if state == "gone" else state, found[state])

        def find(self, view, importer, ref, name=None):
            """The file this import loads from `view`, if all it can load is there."""
            if _names_module(ref):
                module = ".".join(filter(None, (ref.module, name)))
                return self.first(view, self.python_tiers(view, importer, ref.level, module, not module)[1])
            found = [self.first(view, tiers) or self.source(view, tiers) for tiers in self.wanted(view, importer, ref)]
            return found[0] if found and all(found) else None

        def star_target(self, view, path, star):
            if _is_python(path):
                _, tiers = self.python_tiers(view, path, star[0], star[1], not star[1])
            else:
                tiers = self.js_tiers(view, path, star)
            return self.first(view, tiers) if isinstance(tiers, list) else None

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

        def owns_alias(self, view, path, name):
            """An explicit self-reexport is supplied by its package's actual module, not by the import itself."""
            stem = posixpath.join(posixpath.dirname(path), name)
            files, present = pyimports.files(stem), self.present(view)
            runtime = (*files, stem + ".so", stem + ".pyd")
            if any(file in present for file in runtime):
                return True
            if self.plain(view, path) == "work":
                # A new unstaged re-export can make a local module available.
                # An already staged re-export must still report its missing file.
                staged = self.module("commit", path)
                if (staged is not None and name not in staged.own_aliases and
                        any(file in self.snapshot.untracked and self.snapshot.on_disk(file) for file in runtime)):
                    return True
            if view == "head":
                if self.head_directories is None:
                    self.head_directories = _parents(present)
                return stem in self.head_directories
            # A tracked directory can be a namespace package. A forgotten concrete
            # module or initializer beside it must still be checked in the usual way.
            s = self.snapshot
            return stem in s.directories_kept and not any(file in s.untracked or s.ignored(file) for file in files)

        def provides(self, view, path, name, seen=None):
            """The file that defines name, False, or None when a static read cannot tell.

            `seen` holds the modules already asked. Each has to answer only once.
            """
            through_star = seen is not None
            module, seen = self.module(view, path), {path} if seen is None else seen
            if module is None or len(seen) > _MOST_STARS:
                return None
            own_alias = name in getattr(module, "own_aliases", ())
            if name in module.names or (_is_python(path) and name.startswith("__")) or (
                    own_alias and self.owns_alias(view, path, name)):
                return path
            if module.open:
                return None
            if not _is_python(path) and name == "default":
                return False
            # A star import of a package with a missing self-reexport is uncertain.
            # Checking the own import in that package, however, must report the omission.
            unknown = own_alias and through_star
            for star in module.stars:
                target = self.star_target(view, path, star)
                if target in seen:
                    continue
                seen.add(target)
                found = None if target is None else self.provides(view, target, name, seen)
                if found:
                    return found
                unknown |= found is None
            return None if unknown else False

        def exported(self, view, path, seen=None):
            """All names a module gives away, or None when a static read cannot tell."""
            module, seen = self.module(view, path), {path} if seen is None else seen
            if module is None or module.open or len(seen) > _MOST_STARS:
                return None
            names = set(module.names)
            names.update(name for name in getattr(module, "own_aliases", ()) if self.owns_alias(view, path, name))
            for star in module.stars:
                target = self.star_target(view, path, star)
                if target in seen:
                    continue
                seen.add(target)
                inner = None if target is None else self.exported(view, target, seen)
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
            if hasattr(ref, "what"):
                return self.references.failed_before(importer, ref)
            old = self.snapshot.renamed_from.get(importer, importer)
            if not self.mentions("head", old, ref, name):
                return False
            if name and _names_module(ref) and self.find("head", old, ref, name):
                return False
            target = self.find("head", old, ref)
            if name:
                return target is None or self.provides("head", target, name) is False
            return target is None

        def mentions(self, view, path, ref, name):
            """Does this version of a file refer to the same thing? None if it cannot be read."""
            if hasattr(ref, "what"):
                return None if self.needs(view, path) is None else self.references.find(view, path, ref) is not None
            if getattr(ref, "text", ""):
                needed = self.needs(view, path)
                return None if needed is None else any(other.text == ref.text for other in needed.dotted)
            module = self.module(view, path)
            if module is None or _mentions(module.refs, ref, name):
                return None if module is None else True
            return _mentions((self.needs(view, path) or _NOTHING).refs, ref, name)

        def warn(self, state, path, importer, ref, name, detail):
            if self.failed_before(importer, ref, name):
                if importer in self.snapshot.changed:
                    self.add(self.notes, "already-missing", path, importer, ref,
                             _described(ref, name) + "; it was already missing before this commit")
            elif ref.optional and not self.falls_back_on(path, importer, ref):
                self.add(self.notes, "optional", path, importer, ref,
                         _described(ref, name) + "; the code around it may handle the failure")
            else:
                self.add(self.warnings, state, path, importer, ref, detail)

        def falls_back_on(self, path, importer, ref):
            """Does `from a import b` come after a failed `from .a import b`? Without the file both fail."""
            if not _names_module(ref) or not _is_python(path):
                return False
            file = "/" + _module_name(path)[0]
            return any(other.line > ref.line and not (other.optional or other.level) and _given(other) == _given(ref)
                       and file.endswith("/" + other.module.replace(".", "/")) and self.is_unknown(importer, other.module)
                       for other in self.module("commit", importer).refs)

        def is_unknown(self, importer, module):
            """Does no file in the commit, no requirement and no part of Python have the name of this module?"""
            file = "/" + module.replace(".", "/")
            return (self.locate_python(importer, 0, module)[0] == "none" and not pyimports._standard(module.split(".")[0])
                    and not self.is_dependency(importer, module, "untracked")
                    and not any(("/" + path).endswith((file + ".py", file + "/__init__.py")) for path in self.snapshot.commit))

        def broken(self, path, importer, ref, name, reason):
            """The commit breaks an import. Prefer the unstaged fix if there is one."""
            s = self.snapshot
            what = _described(ref, name)
            if not s.on_disk(importer) and not s.outside_sparse_checkout(importer):
                self.warn("unstaged", importer, importer, ref, name,
                          f"{what}, {reason}; its deletion is not staged")
                return
            if self.has_unstaged_edit(importer) and self.mentions("work", importer, ref, name) is False:
                self.warn("unstaged", importer, importer, ref, name, f"{what}, {reason}; the unstaged copy does not")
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
            # An import that falls back on the same file needs it, whatever handles the error.
            needed = state in ("untracked", "gone") and (not ref.optional or self.falls_back_on(path, importer, ref))
            if state == "untracked" and len(hits) == 1 and not s.on_disk(path):
                self.add(self.notes, "link", path, importer, ref, what + "; symbolic links are not followed")
            elif state == "ambiguous" or (state == "untracked" and len(hits) > 1):
                reason = "could be any of " + ", ".join(map(repr, hits)) if len(hits) > 1 else (
                    "a build, another file or an installed package may supply it")
                self.add(self.notes, "ambiguous", path, importer, ref, f"{what}; {reason}")
            elif needed and self.supply.is_private(
                    path, importer, None if hasattr(ref, "what") else ref):
                self.add(self.notes, "private", path, importer, ref, what + "; its name looks private")
            elif needed and (reason := self.supply.reason(path, importer, ref)):
                self.add(self.notes, "ambiguous", path, importer, ref, f"{what}; {reason}")
            elif needed and state == "untracked" and path not in s.intent and self.supply.is_for_some_environments(importer, ref):
                self.add(self.notes, "optional", path, importer, ref, what + "; only some environments use it")
            elif state == "ignored":
                nested = path.startswith(s.nested)
                self.add(self.notes, "ignored", path, importer, ref,
                         what + ("; it is inside another repository" if nested else "; Git ignores that file"))
            elif state == "gone" and s.would_ignore(path):
                self.add(self.notes, "ambiguous", path, importer, ref, what + "; a build may create it")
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
            if _names_module(ref):
                # Python finds an installed module too. Only the spelling on disk tells which one is meant.
                modules = self.python_tiers("commit", importer, ref.level, ref.module, not ref.module)[1][0]
                paths = [path for path in modules if self.snapshot.on_disk(path)]
            else:
                paths = [path for tiers in self.wanted("commit", importer, ref) for tier in tiers for path in tier]
            for path in paths:
                actual = self.snapshot.folded.get(path.lower())
                if actual in self.snapshot.untracked and actual != path:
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
            for stem in self.python_tiers("commit", importer, ref.level, ref.module)[0]:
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
                for path in self.edits_needed(lambda view: bool(self.provides(view, base, name))) or [edited]:
                    self.warn("unstaged", path, importer, ref, name, _described(ref, name) + "; only the unstaged copy "
                              + ("defines it" if path == edited else "supplies it"))
            elif state != "none":
                self.report(importer, ref, name, sub)
            elif source := self.provided_before(importer, ref, base, name):
                reason = ref.attribute and self.supply.member_reason(name, base, importer, True)
                line = self.fails_at(importer, ref.line, [(_spec(ref), whole) for whole in jsmembers.WHOLE], name) if (
                    ref.attribute) else ref.line
                if reason:
                    self.add(self.notes, "ambiguous", base, importer, ref, f"{_described(ref, name)}; {reason}")
                elif line is None:
                    self.add(self.notes, "optional", source, importer, ref, f"{_described(ref, name)}; {references.UNDEFINED}")
                else:
                    self.broken(source, importer, ref._replace(line=line), name, "which this commit removes")
            elif edited is None and not ref.attribute and self.has_unstaged_edit(base):
                self.warn("unstaged", base, importer, ref, name,
                          _described(ref, name) + "; the staged copy does not define it, the unstaged one may")
            else:
                self.moved_away(importer, ref, name)

        def fails_at(self, importer, line, owners, member):
            """The first line that fails without a member. To read one that is gone is no error in plain JavaScript."""
            if not importer.endswith((".js", ".jsx", ".mjs", ".cjs")):
                return line
            needed = self.members("commit", importer).needed
            return min(filter(None, (needed.get((owner, member)) for owner in owners)), default=None)

        def has_unstaged_edit(self, path):
            work = self.snapshot.text("work", path)
            if work is None or _blob_id(work) == self.snapshot.blob_id("commit", path):
                return False
            return work != self.snapshot.text("commit", path)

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
            paths = [path for path in paths if _is_source(path) or manifests.is_manifest(path)]
            ids = [s.blob_id(view, s.renamed_from.get(path, path) if view == "head" else path)
                   for path in paths for view in ("commit", "head")]
            s.load(filter(None, ids))

        def check_python(self, importer, ref, affected):
            if ref.attribute and self.is_object(importer, ref):
                return
            base = self.locate_python(importer, ref.level, ref.module)
            if affected is None and not ref.attribute:
                self.shadowed(importer, ref, base)
                if base[0] == "none" and self.unlisted(importer, ref):
                    return
            if affected is not None:
                modules = [ref.module] + [".".join(filter(None, (ref.module, n))) for n in ref.names]
                reachable = (path for module in modules
                             for tier in self.python_tiers("commit", importer, ref.level, module, not module)[1]
                             for path in tier)
                if affected.isdisjoint(reachable) and affected.isdisjoint(self.star_sources(base)):
                    return
            if not ref.names:
                if base[0] != "namespace":
                    self.report(importer, ref, None, base)
                return
            plain_module = base[0] == "committed" and not base[1][0].endswith("__init__.py")
            others = [path for path in self.namesakes("commit", importer, ref) if path not in base[1]]
            for name in ref.names:
                sub = "none", []
                if not plain_module:
                    sub = self.locate_python(importer, ref.level, ".".join(filter(None, (ref.module, name))))
                if sub[0] in ("committed", "namespace"):
                    continue
                if base[0] == "namespace":
                    self.report(importer, ref, name, sub if sub[0] != "none" else ("gone", base[1]))
                elif base[0] == "committed":
                    if all(self.provides("commit", path, name) is False for path in others):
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
                    and sibling in self.python_tiers("commit", importer, 0, ref.module)[1][0]):
                self.add(self.notes, "ambiguous", sibling, importer, ref,
                         _described(ref, None) + f"; could be this file or {base[1][0]!r}")

        def check_script(self, importer, ref, affected):
            tiers = self.js_tiers("commit", importer, ref.spec)
            if not isinstance(tiers, list):
                explained = affected is None and self.unstaged_mapping(importer, ref)
                if tiers == "alias" and not explained:
                    self.aliases.add((importer, ref.spec))
                return
            branches = self.branches("commit", importer, ref)
            for path in [path for path, certain in branches if not certain and path in self.snapshot.untracked]:
                self.add(self.notes, "ambiguous", path, importer, ref,
                         _described(ref, None) + "; another entry of the package may be used instead")
            loaded = [jsimports.candidates(path) for path, _ in branches]
            files = {self.first("commit", tiers) or self.source("commit", tiers) for tiers in loaded} - {None}
            for wanted in self.wanted("commit", importer, ref):
                self.check_target(importer, ref, wanted, affected, len(files) < 2)

        def unstaged_mapping(self, importer, ref):
            """Report a name that only an unstaged package.json or tsconfig.json maps to a file."""
            key = posixpath.dirname(importer), ref.spec
            if key not in self.mapped:
                self.mapped[key] = self.find_mapping(importer, ref.spec)
            if self.mapped[key] is None:
                unlisted, folder = self.unlisted(importer, ref), self.new_package(importer, jsimports.package_name(ref.spec))
                if folder:
                    self.report(importer, ref, None, ("untracked", [folder + "/package.json"]))
                return unlisted or folder is not None
            config, located = self.mapped[key]
            self.warn("unstaged", config, importer, ref, None,
                      _described(ref, None) + "; only the unstaged copy says which file that is")
            self.report(importer, ref, None, located)
            return True

        def find_mapping(self, importer, spec):
            """A config and what its unstaged copy makes of a name that neither npm nor Node supplies."""
            s = self.snapshot
            if spec.startswith(".") or jsimports.built_in(spec) or self.is_package(importer, spec):
                return None
            for config in self.edited_configs():
                if posixpath.basename(config) == "jsconfig.json" and self.bundler_names(config, spec):
                    continue

                def read(path, config=config):
                    return s.text("work", path) if path == config else self.read_config(path)

                tiers = jsimports.resolve(importer, spec, read, s.exists, self.workspaces(),
                                          self.configs.setdefault(config, {}))
                located = s.locate(tiers) if isinstance(tiers, list) else ("none", [])
                if located[0] in ("committed", "untracked"):
                    return config, located
            return None

        def bundler_names(self, config, spec):
            """Does the configuration of a bundler supply this alias? Editors read jsconfig.json, bundlers often do not."""
            s, prefix = self.snapshot, re.escape(spec.partition("/")[0])
            names = re.compile(rf"""["'`^]{prefix}(?:/\*?)?["'`]|\b{prefix}\s*:""")
            return any(names.search(s.text("commit", path) or "") for path in sorted(s.commit)
                       if jsrefs.is_tool_config(path) and path.startswith(posixpath.dirname(config)))

        def edited_configs(self):
            """Files that map names to paths and have unstaged edits."""
            if self.edited is None:
                s = self.snapshot
                s.load(s.blob_id("commit", path) for path in self.script_configs() if s.blob_id("commit", path))
                self.edited = [path for path in self.script_configs() if self.has_unstaged_edit(path)]
            return self.edited

        def script_configs(self):
            if self.mapping is None:
                self.mapping = [path for path in sorted(self.snapshot.commit)
                                if path.endswith(".json") and _SCRIPT_CONFIG.fullmatch(posixpath.basename(path))]
            return self.mapping

        def script_shadow(self, importer, ref, tiers, path):
            """A new TypeScript source may take the place of the staged JavaScript file."""
            if (not importer.endswith(".ts") or not _is_typescript(importer) or not ref.names
                    or ref.required is not False or ref.optional or ref.types_only or ref.attribute
                    or not ref.spec.startswith(("./", "../")) or not ref.spec.endswith(".js")
                    or "?" in ref.spec or "#" in ref.spec
                    or not path.endswith(".js") or tiers[:1] != [[path]]):
                return
            s, stem = self.snapshot, path[:-3]
            candidate = stem + ".ts"
            if (s.blob_id("commit", path) is None or candidate not in s.untracked
                    or candidate in s.intent or candidate in s.head or not s.on_disk(candidate)
                    or supply.is_private(candidate, True)):
                return
            if any(other in s.commit or other in s.untracked or s.on_disk(other)
                   for other in (stem + ".tsx", stem + ".d.ts")):
                return
            self.add(self.notes, "ambiguous", candidate, importer, ref,
                     _described(ref, None) + f"; TypeScript may use this unstaged source instead of {path!r}")

        def check_target(self, importer, ref, tiers, affected, alone):
            """`alone` is False when other environments load another file."""
            s = self.snapshot
            state, hits = located = s.locate(tiers)
            removed = [path for tier in tiers for path in tier
                       if _is_typescript(path) and path in s.head and path not in s.commit] if state == "ignored" else []
            if removed and hits[0] not in removed:
                # Git ignores what was once built from the file that this commit removes.
                state, hits = located = "gone", removed[:1]
            built = None
            if state in ("untracked", "ignored", "none") and not (hits and _is_typescript(hits[0])):
                built = self.built_from(tiers)
            if built and state != "untracked":
                located = built
            elif state == "gone":
                located = self.replaced(importer, ref, tiers, hits)
            elif state == "untracked" and len(hits) == 1 and (source := self.supply.forgotten_source(hits[0])):
                located = state, [source]
            elif state == "untracked" and (
                    self.is_package(importer, ref.spec) or (built and built[0] == "committed") or supply.in_output_folder(
                        hits[0], s.directories_kept, jsimports.package_name(ref.spec) not in self.workspaces())):
                located = "ambiguous", hits
            elif state == "ignored" and jsimports.package_name(ref.spec) in self.workspaces():
                return  # A workspace package usually points at its own build output.
            elif state == "none" and affected is None and self.unstaged_mapping(importer, ref):
                return
            if affected is not None and affected.isdisjoint([*(path for tier in tiers for path in tier), *located[1]]) and (
                    affected.isdisjoint(self.star_sources(located))):
                return
            if located[0] != "committed":
                self.report(importer, ref, None, located)
                return
            if affected is None and alone:
                self.script_shadow(importer, ref, tiers, located[1][0])
            if not ref.spec.startswith(".") and sum(tier[0] in s.commit for tier in tiers if len(tier) == 1) > 1:
                return  # Conditional exports: another runtime loads another file.
            # With a query such as ?worker, a bundler makes the exports.
            for name in ref.names if alone and "?" not in ref.spec else ():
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
            folder, text = posixpath.normpath(posixpath.join(posixpath.dirname(importer), spec)), s.text("commit", manifest) or ""
            if (folder != posixpath.normpath(posixpath.dirname(manifest)) if spec.startswith(".") else
                    spec != jsimports.package_name(spec) and '"exports"' not in text):
                return False  # It names a file directly, not through the package.
            targets = jsimports.manifest_targets(manifest, text)
            return any(target not in s.commit and s.would_ignore(target) for target in targets)

        def check_manifest(self, path, affected=None):
            if self.needs("commit", path) is None:
                self.skipped[path] = self.snapshot.unread("commit", path)
            else:
                self.checked += 1
                self.references.run(path, affected)
                if affected is None and posixpath.basename(path) == "package.json":
                    self.check_dependencies(path)

        def check_file(self, importer, affected=None):
            """`affected` limits an unchanged file to imports this commit can break."""
            module = self.module("commit", importer)
            if module is None:
                unreadable = self.snapshot.text("commit", importer) is None
                reason = "could not parse" if _is_python(importer) else "could not parse, or bundled code"
                self.skipped[importer] = self.snapshot.unread("commit", importer) if unreadable else reason
                return
            self.checked += 1
            refs = self.refs("commit", importer)
            if affected is None:
                self.dynamic += self.needs("commit", importer).dynamic
            self.preload(filter(None, (self.find("commit", importer, ref) for ref in refs)))
            check = self.check_python if _is_python(importer) else self.check_script
            for ref in refs:
                check(importer, ref, affected)
            self.references.run(importer, affected)
            if affected is None or self.may_use_lost_member(self.snapshot.text("commit", importer)):
                for use in self.members("commit", importer).uses:
                    self.references.use(importer, use, affected)

        def may_use_lost_member(self, text):
            """It has to name the member, and its owner too unless that is a default export."""
            return any(name in text for name in self.lost_members) and (
                "default" in self.losers or any(name in text for name in self.losers))

        def removals(self):
            """Paths this commit deletes, and modules that lose exported names or members."""
            s = self.snapshot
            removed = set(s.head) - s.commit
            former = {_module_name(path): path for path in sorted(removed) if _is_source(path)}
            lost = {}
            for path in filter(_is_source, s.changed & s.commit):
                old = path if path in s.head else former.get(_module_name(path))
                if old is None:
                    continue
                before, after = self.exported("head", old), self.exported("commit", path)
                names = before - after if before is not None and after is not None else set()
                members = self.members("head", old), self.members("commit", path)
                gone = set() if None in members else (pymembers if _is_python(path) else jsmembers).lost(*members)
                if gone:
                    own = members[0].own | members[1].own
                    self.lost_members |= gone
                    self.losers |= own
                    names = names | (gone & own)
                if names or gone:
                    lost[path] = names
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
                # What is not imported is named with its suffix. Two letters are in every file.
                whole = len(stem) < 3 and not _is_source(path) and not path.endswith(".json")
                stems.add(filename if whole else stem)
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
                elif (pattern and pattern.search(text)) or (dots and _DOT_SPECIFIER.search(text)) or (
                        self.may_use_lost_member(text)):
                    found.append(path)
            return found

        def manifests_naming(self, affected):
            """Unchanged manifests that might name something affected."""
            s, folders = self.snapshot, set().union(*map(_above, affected))
            names = {path: posixpath.basename(path) for path in affected - s.commit}
            words = {word for path, name in names.items() for word in (
                name.split(".")[0] or name, posixpath.basename(posixpath.dirname(path))) if word}
            found = [path for path in sorted(s.commit - s.changed) if manifests.is_manifest(path) and s.blob_id("commit", path)
                     and (words or posixpath.dirname(path) in folders)]
            s.load(s.blob_id("commit", path) for path in found)
            return [path for path in found if posixpath.dirname(path) in folders
                    or any(word in (s.text("commit", path) or "") for word in words)]

        def pages_naming(self, affected):
            """Unchanged pages and templates that name something removed. Git looks for them, because there can be very many."""
            s = self.snapshot
            words = sorted({word for path in affected - s.commit for word in pages.words(path)})
            if not words or not any(map(pages.reads, s.commit - s.changed)):
                return []
            if len(words) > _MOST_WORDS:
                self.skipped["(unchanged pages)"] = f"looked for {_MOST_WORDS} of {len(words)} removed names"
            _, raw = _git(s.repo, "grep", "--cached", "-l", "-z", "-I", "-F", "--full-name", "--no-color", "--no-textconv",
                          *(part for word in words[:_MOST_WORDS] for part in ("-e", word)), "--", *pages.SEARCHED, check=False)
            found = {path.decode("utf-8", "surrogateescape") for path in raw.split(b"\0")}
            return self.read_pages(found & s.commit - s.changed)

        def read_pages(self, paths):
            """Those of these files that are pages, with their text loaded. Of very many only the ones nearest to the root."""
            s, size, found = self.snapshot, 0, []
            ids = {path: s.blob_id("commit", path) for path in paths if pages.reads(path) and s.blob_id("commit", path)}
            nearest = sorted(ids, key=lambda path: (path.count("/"), path))[:_MOST_PAGES]
            sizes = contextio._sizes(s.repo, sorted({ids[path] for path in nearest}), skip_missing=True) if nearest else {}
            for path in nearest:
                size += min(sizes.get(ids[path], 0), _MAX_BLOB)
                if size > _MAX_TOTAL:
                    break
                found.append(path)
            if len(found) < len(ids):
                self.skipped["(pages)"] = f"read {len(found)} of {len(ids)} pages"
            s.load(ids[path] for path in found)
            return found

        def unsupported_callers(self, paths, affected, stems):
            """List notebooks and components that seem to import something affected."""
            s = self.snapshot
            suffixes = (_IMPORTS_PYTHON if any(map(_is_python, affected)) else ()) + (
                _IMPORTS_SCRIPTS if any(path.endswith(jsimports.SUFFIXES) for path in affected) else ())
            names = "|".join(map(re.escape, sorted(stems - {""})))
            imported = re.compile(rf"(?<![\w-])(?:{names})(?![\w-])")
            paths = [path for path in paths if suffixes and path.endswith(suffixes)]
            if not paths or not names:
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
                if text is not None and _seems_to_import(text, imported):
                    self.skipped[path] = "may import a removed file; language not supported"
            if unread:
                self.skipped["(notebooks and components)"] = f"{unread} unchanged file(s) too large or unreadable"

        def exact_aliases(self, affected):
            s = self.snapshot
            if not any(path.endswith(jsimports.SUFFIXES) for path in affected):
                return set()
            known = {posixpath.splitext(path)[0] for path in affected} | affected
            known |= {posixpath.dirname(path) for path in affected if posixpath.basename(path).startswith("index.")}
            return {key for config in self.script_configs()
                    for key, targets in jsimports.exact_aliases(config, lambda p: s.text("commit", p)).items()
                    if any(t is not None and (t in known or posixpath.splitext(t)[0] in known) for t in targets)}

        def dropped_aliases(self):
            """Aliases that this commit takes away or gives another meaning, with the paths of such configurations in HEAD and now."""
            s, found = self.snapshot, {}
            for path in sorted(s.changed):
                old = s.renamed_from.get(path, path)
                if old in s.head and _SCRIPT_CONFIG.fullmatch(posixpath.basename(old)):
                    after = jsimports.alias_targets(path, self.reader("commit")) if path in s.commit else {}
                    for key, targets in jsimports.alias_targets(old, self.reader("head")).items():
                        if after.get(key) != targets and key.partition("*")[0]:
                            found.setdefault(key, {})[old] = path
            return found

        def configs_of(self, importer):
            """Configurations that map names for a file in HEAD. What they extend comes after them."""
            folder, read = posixpath.dirname(importer), []
            if folder not in self.mapped_by:
                def reader(path):
                    read.append(path)
                    return self.snapshot.text("head", path)

                jsimports._imports_map(importer, reader)
                jsimports.aliases(importer, reader)
                self.mapped_by[folder] = read
            return self.mapped_by[folder]

        def check_aliases(self):
            """Look for imports that only worked with an alias which this commit takes away."""
            s, dropped = self.snapshot, self.dropped_aliases()
            staged = [path for path in sorted(s.changed & s.commit) if s.blob_id("commit", path)]
            for importer in [*staged, *self.callers(set(), {key.partition("*")[0] for key in dropped})] if dropped else ():
                for ref in self.refs("commit", importer) or () if importer.endswith(jsimports.SUFFIXES) else ():
                    match = jsimports._match(ref.spec, dropped)
                    configs = [dropped[match[0]][path] for path in self.configs_of(importer) if path in dropped[match[0]]] if match else []
                    if configs:
                        self.check_alias(importer, ref, configs[-1])

        def check_alias(self, importer, ref, config):
            """`config` does not say any more where HEAD found this import. Does something else in the commit?"""
            if (not self.find("head", importer, ref) or self.find("commit", importer, ref) or jsimports.built_in(ref.spec)
                    or self.is_package(importer, ref.spec)):
                return
            prefix = ref.spec.partition("/")[0]
            if prefix not in self.bundled:
                self.bundled[prefix] = self.bundler_names("", ref.spec)
            if self.bundled[prefix]:
                return
            tiers = self.js_tiers("commit", importer, ref.spec)
            located = self.snapshot.locate(tiers) if isinstance(tiers, list) else ("none", [])
            if located[0] in ("untracked", "ignored"):
                self.report(importer, ref, None, located)
            elif not self.unstaged_mapping(importer, ref):
                self.broken(config, importer, ref, None, "which this commit no longer maps to a file")

        def has_shebang(self, path):
            text = None if "." in posixpath.basename(path) else self.snapshot.text("commit", path)
            return bool(text and _SHEBANG.match(text))

        def run(self):
            s = self.snapshot
            staged = sorted(s.changed & s.commit)
            written = set(self.read_pages(staged))
            self.preload([*staged, *self.run_first([path for path in staged if _is_python(path)])])
            for path in staged:
                if s.index[path][0] not in _REGULAR:
                    continue
                if _is_source(path):
                    self.check_file(path)
                elif manifests.is_manifest(path) or path in written:
                    self.check_manifest(path)
                elif path.endswith(_OTHER_SOURCE) or self.has_shebang(path):
                    self.skipped[path] = "language not supported"
            removed, lost = self.removals()
            affected = removed | lost.keys()
            if affected:
                names = set().union(*lost.values()) if lost else set()
                for path in self.callers(affected, names):
                    self.check_file(path, affected)
                for path in [*self.manifests_naming(affected), *self.pages_naming(affected)]:
                    self.check_manifest(path, affected)
            self.check_aliases()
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

ASSETS = {'dashboard.html': '<!doctype html>\n<html lang="en">\n<head>\n  <meta charset="utf-8">\n  <meta name="viewport" content="width=device-width, initial-scale=1">\n  <meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'self\' \'unsafe-inline\'; style-src \'self\' \'unsafe-inline\'; img-src data:; connect-src \'none\'; base-uri \'none\'; form-action \'none\'">\n  <title>OmitMeter \xb7 Git omission review</title>\n  <link rel="stylesheet" href="style.css">\n</head>\n<body>\n  <header class="masthead">\n    <div class="brand"><svg xmlns="http://www.w3.org/2000/svg" class="om-wordmark" role="img" aria-label="OmitMeter" viewBox="0 0 202 30" width="202" height="30"><g fill="#ff4356"><path d="M1 4h7l8 13 8-13h7L16 29z"/><path d="m11 1 5 9 5-9zM0 10l8 14H0zm32 0v14h-8z"/></g><g transform="translate(43,5) skewX(-8) scale(.95,1)" fill="#f3f1f2" fill-rule="evenodd"><path d="M0 4 4 0h12v16l-4 4H0zm5 1v10h6V5zM19 20V0h5l5 8 5-8h5v20h-5V9l-5 8-5-8v11zm23 0V0h5v20zm8-20h16v5h-5v15h-6V5h-5z"/><path fill="#ff4356" d="M70 20V0h5l5 8 5-8h5v20h-5V9l-5 8-5-8v11zm23 0V0h15v5H98v3h8v4h-8v3h10v5zm18-20h16v5h-5v15h-6V5h-5zm19 20V0h14v5h-9v3h7v4h-7v3h9v5zM147 20V0h13l3 3v8l-3 3 4 6h-6l-4-6h-2v6zm5-15v5h6V5z" transform="translate(0,0)"/></g></svg></div>\n    <nav class="tabs" role="tablist" aria-label="Workspace">\n      <button id="tab-review" role="tab" aria-selected="true" aria-controls="review" type="button">Review</button>\n      <button id="tab-replay" role="tab" aria-selected="false" aria-controls="replay" type="button">Replay</button>\n      <button id="tab-policy" role="tab" aria-selected="false" aria-controls="summary" type="button">Policy</button>\n    </nav>\n    <div class="edition"><span id="mode"></span><span class="offline">Local \xb7 read-only</span></div>\n  </header>\n  <main>\n    <section class="pane review-pane" id="review" role="tabpanel" aria-labelledby="tab-review">\n      <div class="review-layout">\n        <aside class="file-sidebar" aria-label="Changed files">\n          <h2 id="staged-label">Staged files</h2>\n          <ul id="staged" class="path-list"></ul>\n          <h2>Automatic warning</h2>\n          <p id="engine-label"></p>\n          <button id="candidate-item" class="file-row candidate" type="button" aria-pressed="false" hidden><span id="candidate-item-path"></span><small id="candidate-item-status"></small></button>\n          <p id="no-candidate" class="empty-note" hidden>No candidate</p>\n        </aside>\n        <article class="review-main">\n          <section class="local-panel" id="missing-panel" aria-labelledby="missing-title" hidden>\n            <div class="section-head">\n              <h2 id="missing-title">Broken in this commit</h2>\n            </div>\n            <p>Imports in the staged version that the commit cannot satisfy.</p>\n            <ul id="missing-paths"></ul>\n          </section>\n          <section class="local-panel" id="local-panel" aria-labelledby="local-title" hidden>\n            <div class="section-head">\n              <h2 id="local-title">Staging gaps</h2>\n              <span id="local-count"></span>\n            </div>\n            <p>These paths have changes outside the index. Inspect them before committing; related changes may belong in separate commits.</p>\n            <ul id="local-paths"></ul>\n          </section>\n          <header id="review-header" class="review-header">\n            <div class="verdict-line"><span class="pill" id="verdict-badge"></span><h2 id="verdict"></h2></div>\n            <p class="reason" id="reason"></p>\n          </header>\n          <div id="selected-file" class="selected-file" hidden>\n            <h2 id="selected-path"></h2>\n            <p>The warning policy considers one candidate per diff.</p>\n            <button type="button" id="back-candidate">View warning evidence</button>\n          </div>\n          <section class="review-list" id="review-list" aria-labelledby="review-list-title" hidden>\n            <div class="section-head">\n              <h2 id="review-list-title">Review list</h2>\n              <span id="worktree-status"></span>\n            </div>\n            <p id="review-list-note"></p>\n            <ol id="review-paths"></ol>\n          </section>\n          <div id="candidate" class="candidate-grid" hidden>\n            <div class="candidate-main">\n              <p id="candidate-label" class="eyebrow"></p>\n              <h2 id="candidate-path" class="path"></h2>\n              <p id="candidate-note"></p>\n              <p id="candidate-detail" hidden></p>\n              <p class="source-line">Staged path: <code id="source"></code></p>\n            </div>\n            <dl class="candidate-stats">\n              <div hidden><dt>Shared / source</dt><dd id="support"></dd></div>\n              <div hidden><dt>Co-edit frequency</dt><dd id="confidence"></dd></div>\n              <div><dt>Lift</dt><dd id="lift"></dd></div>\n            </dl>\n            <section class="history-panel" aria-labelledby="history-title">\n              <div class="section-head"><h3 id="history-title">Co-change history</h3><span id="timeline-count"></span></div>\n              <p class="history-note">Latest source changes \xb7 oldest first</p>\n              <div class="graph-layout">\n                <div class="timeline-labels"><span class="source-label">Source</span><span class="target-label">Candidate</span></div>\n                <div class="timeline-scroll"><div id="timeline" aria-label="Source and candidate co-change history"></div></div>\n              </div>\n              <p class="history-note">A red line joins files that changed together.</p>\n            </section>\n            <section class="commit-inspector" aria-labelledby="commit-heading">\n              <div class="section-head"><h3 id="commit-heading">Selected commit</h3><button id="commit-open" type="button" hidden>Open in Replay \u2192</button></div>\n              <p id="commit-note"></p>\n              <ul id="commit-files" class="path-list"></ul>\n            </section>\n            <details class="candidate-evidence">\n              <summary>Commit references</summary>\n              <p class="eyebrow">Shared</p><div id="evidence" class="hash-list"></div>\n              <p class="eyebrow counterexample-label">Source without candidate</p><div id="counterexamples" class="hash-list counterexamples"></div>\n            </details>\n          </div>\n        </article>\n      </div>\n    </section>\n    <section id="summary" class="pane summary-panel" role="tabpanel" aria-labelledby="tab-policy" hidden>\n      <div class="section-head"><h2 id="summary-title">Automatic warning policy</h2><span id="qualification" class="pill"></span></div>\n      <p id="coverage"></p>\n      <p id="selection-note"></p>\n      <div class="metrics-grid">\n        <div class="metric"><span>Hidden-file hit rate</span><strong id="hits"></strong><small id="hits-count"></small></div>\n        <div class="metric"><span>Hidden-file precision</span><strong id="precision"></strong><small id="precision-count"></small></div>\n        <div class="metric"><span>Intact alert rate</span><strong id="alarm-rate"></strong><small id="alarm-count"></small></div>\n        <div class="metric"><span>Frequency baseline hit rate</span><strong id="baseline"></strong><small id="baseline-count"></small></div>\n      </div>\n      <div class="validation-grid">\n        <div id="comparison" class="comparison">\n          <h3>Hidden-file recovery</h3>\n          <p>Both methods evaluated against the same hidden-file trials.</p>\n          <div class="bar-row"><span>OmitMeter</span><b id="model-bar-value"></b><div class="bar-track"><div id="model-bar" class="bar"></div></div></div>\n          <div class="bar-row"><span>Most common prior file</span><b id="baseline-bar-value"></b><div class="bar-track"><div id="baseline-bar" class="bar baseline-bar"></div></div></div>\n          <p id="comparison-note"></p>\n        </div>\n        <div class="gate">\n          <h3 id="gate-title">Warning policy</h3>\n          <p id="gate"></p>\n          <ul id="gate-tests" class="gate-tests"></ul>\n          <p id="candidate-rule" class="small">Each candidate must also have \u22654 shared commits, \u226565% co-edit frequency, and lift \u22651.2\xd7.</p>\n        </div>\n      </div>\n      <div id="budget-simulator" class="budget-simulator">\n        <div><h3>Alert budget simulator</h3><p id="simulation-note">Does not change the saved verdict.</p></div>\n        <div class="budget-control">\n          <label for="budget-slider">Simulated budget <output id="budget-value"></output></label>\n          <input id="budget-slider" type="range" min="0" max="100" step="1" value="10">\n          <p id="budget-result" role="status"></p>\n          <p id="budget-count"></p>\n        </div>\n      </div>\n    <details class="method">\n      <summary>Method and limitations</summary>\n      <p>Two files can change together for years and still belong in separate commits today. Check the diff.</p>\n      <p>Follow the first parent. Keep commits with 1\u201312 files. Learn from the first 20, then predict each commit using only what came before it.</p>\n      <p>Hide one path from a multi-file commit. Precision counts correct guesses out of all guesses. Hit rate counts them out of all hidden paths, including the times OmitMeter stayed quiet.</p>\n      <p>Replay the same history with nothing hidden. Each extra suggestion counts as an alert. The original author might really have forgotten a file, so an alert need not be a false alarm.</p>\n      <p>Local report. No network calls. Paths and commit IDs are visible to anyone with this file.</p>\n    </details>\n    </section>\n    <section id="replay" class="pane replay-panel" role="tabpanel" aria-labelledby="tab-replay" hidden>\n      <div class="section-head"><h2 id="replay-title">Commit replay</h2><span id="trial-count"></span></div>\n      <p class="history-note">Automatic warning candidates \xb7 oldest first \xb7 intact and hidden-file trials</p>\n      <p id="alarm-summary" hidden></p>\n      <div class="toolbar">\n        <label for="filter">Outcome\n          <select id="filter"><option value="all">All replay events</option><option value="hit">Correct recovery</option><option value="miss">Wrong suggestion</option><option value="abstain">Hidden trial: no suggestion</option><option value="alarm">Intact alert</option><option value="quiet">Intact: no suggestion</option><option value="control">Control only (single file)</option></select>\n        </label>\n        <label for="search">Find a commit or path\n          <input type="search" id="search" placeholder="e.g. abc123 or config.py" autocomplete="off">\n        </label>\n        <button type="button" id="clear-filters">Clear filters</button>\n      </div>\n      <div class="table-scroll">\n        <table id="events">\n          <thead><tr><th scope="col">Commit</th><th scope="col">Withheld file</th><th scope="col">Top suggestion</th><th scope="col">Hidden result</th><th scope="col">Intact control</th><th scope="col">Inspect</th></tr></thead>\n          <tbody id="events-body"></tbody>\n        </table>\n      </div>\n      <div class="pagination"><button id="prev" type="button">\u2190 Previous</button><span id="range"></span><button id="next" type="button">Next \u2192</button></div>\n      <section id="detail" class="detail" hidden aria-labelledby="detail-title">\n        <div class="section-head"><p class="eyebrow">Replay evidence</p><button id="close" type="button" aria-label="Close replay evidence">Close \xd7</button></div>\n        <h3 id="detail-title"></h3>\n        <p id="detail-note"></p>\n        <div class="detail-grid">\n          <div><h4>Actual committed files</h4><ul id="actual-files" class="path-list"></ul></div>\n          <div><h4>Visible during hidden trial</h4><ul id="visible-files" class="path-list"></ul></div>\n          <dl class="trial-results">\n            <div><dt>Withheld truth</dt><dd id="detail-hidden"></dd></div>\n            <div><dt>Model suggestion</dt><dd id="detail-guess"></dd></div>\n            <div><dt>Frequency baseline</dt><dd id="detail-baseline"></dd></div>\n            <div><dt>Intact suggestion</dt><dd id="detail-alarm"></dd></div>\n          </dl>\n        </div>\n      </section>\n    </section>\n  </main>\n  <footer><span>Snapshot \xb7 no automatic changes</span><span id="footer-history"></span></footer>\n  <script type="application/json" id="report">null</script>\n  <script src="dashboard.js"></script>\n</body>\n</html>\n', 'style.css': '/* OmitMeter workbench \u2014 intentionally uses the browser\'s native type and controls. */\n:root {\n  color-scheme: dark;\n  --canvas:#111216;\n  --side:#18191d;\n  --raised:#1e2025;\n  --input:#101115;\n  --hover:#27282d;\n  --selected:#30282d;\n  --line:#34343d;\n  --line-soft:#26262e;\n  --text:#f1f0f3;\n  --muted:#b0aeb9;\n  --quiet:#9795a3;\n  --git:#ef535f;\n  --git-hot:#ff8189;\n  --git-soft:#362127;\n  --green:#77cca5;\n  --green-soft:#233b32;\n  --blue:#a2b9cb;\n  --target:#ef535f;\n  --sans:"IBM Plex Sans","Inter","Aptos",system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;\n  --mono:"JetBrains Mono","IBM Plex Mono","Cascadia Code","Fira Code","SFMono-Regular",ui-monospace,Menlo,Consolas,"Liberation Mono",monospace;\n}\n*,*::before,*::after{box-sizing:border-box}\nhtml{min-width:0;background:var(--canvas)}\nbody{\n  min-height:100vh; min-width:0; margin:0;\n  display:flex; flex-direction:column;\n  background:var(--canvas); color:var(--text);\n  font:13px/1.5 var(--sans);\n}\n[hidden]{display:none!important}\n:focus-visible{outline:2px solid var(--git);outline-offset:2px}\n::selection{background:var(--git);color:#161318}\nbutton,input,select{font:inherit;color:inherit}\nbutton,select{cursor:pointer}\nbutton:disabled,select:disabled{opacity:.42;cursor:default}\nbutton,a,input,select{border-radius:4px}\nbutton{\n  background:var(--raised);border:1px solid var(--line);padding:6px 11px;\n  color:var(--text);font-size:12px;font-weight:550;white-space:nowrap;\n}\nbutton:hover:not(:disabled){background:var(--hover);border-color:#53535e}\na{color:var(--blue);text-decoration:none}\na:hover{text-decoration:underline}\ninput[type="search"],input[type="text"],select{\n  background:var(--input);border:1px solid var(--line);padding:7px 10px;\n  font-size:12px;min-width:0;max-width:100%;\n}\ninput::placeholder{color:var(--quiet)}\nh1,h2,h3,h4,p{margin:0}\nh1,h2,h3,h4{font-weight:620;letter-spacing:-.02em;line-height:1.35}\nh1{font-size:20px}h2{font-size:17px}h3{font-size:14px}h4{font-size:12px}\np{color:var(--muted)}\ncode,pre,kbd,samp{font-family:var(--mono)}\ncode,samp{overflow-wrap:anywhere;white-space:pre-wrap}\nsmall,.small{font-size:11px;color:var(--muted)}\n.eyebrow,.label{font-size:11px;font-weight:620;color:var(--quiet);letter-spacing:.015em}\n.path,.path-list,.hash-list{font-family:var(--mono);overflow-wrap:anywhere}\n.path-list{margin:0;padding:0;list-style:none}\ndl,dd{margin:0}\ndt{color:var(--muted);font-size:11px}\n\n/* Window chrome */\n.masthead{\n  height:52px;flex-shrink:0;display:flex;align-items:center;gap:22px;\n  padding:0 20px;background:#18191d;border-bottom:1px solid #35343c;\n}\n.brand{\n  display:flex;align-items:center;gap:10px;flex:none;\n  font-size:16px;font-weight:670;letter-spacing:-.035em;line-height:1;\n}\n.brand-mark{\n  background:var(--git);\n  width:29px;height:29px;display:inline-block;flex:none;\n  position:relative;border-radius:6px;\n}\n.brand-mark::before{\n  content:"";position:absolute;inset:5px;\n  background:center/contain no-repeat url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' viewBox=\'0 0 20 20\'%3E%3Cpath fill=\'none\' stroke=\'%23191b1d\' stroke-linecap=\'round\' stroke-width=\'1.8\' d=\'M4 4v12M16 4v12M4 10h6l6-6\'/%3E%3Ccircle cx=\'4\' cy=\'4\' r=\'2.1\' fill=\'%23191b1d\'/%3E%3Ccircle cx=\'4\' cy=\'16\' r=\'2.1\' fill=\'%23191b1d\'/%3E%3Ccircle cx=\'16\' cy=\'4\' r=\'2.1\' fill=\'%23191b1d\'/%3E%3Ccircle cx=\'16\' cy=\'16\' r=\'2.1\' fill=\'%23191b1d\'/%3E%3C/svg%3E");\n}\n.tabs{display:flex;align-self:stretch;align-items:stretch;gap:2px;min-width:0}\n.tabs button,.tabs a{\n  display:flex;align-items:center;justify-content:center;gap:8px;\n  font-size:12px;font-weight:600;white-space:nowrap;\n  min-width:92px;padding:0 13px;\n  border:0;border-bottom:2px solid transparent;border-radius:0;\n  background:transparent;color:var(--muted);\n}\n.tabs button::before,.tabs a::before{\n  content:"";width:16px;height:16px;flex:none;background:currentColor;opacity:.84;\n  -webkit-mask:var(--icon) center / contain no-repeat;mask:var(--icon) center / contain no-repeat;\n}\n#tab-review{--icon:url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' viewBox=\'0 0 20 20\'%3E%3Cpath fill=\'none\' stroke=\'black\' stroke-width=\'1.5\' stroke-linecap=\'round\' stroke-linejoin=\'round\' d=\'M5 2h7l4 4v12H5zM12 2v4h4M8 10h5M8 13h3\'/%3E%3C/svg%3E")}\n#tab-replay{--icon:url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' viewBox=\'0 0 20 20\'%3E%3Cpath fill=\'none\' stroke=\'black\' stroke-width=\'1.5\' stroke-linecap=\'round\' d=\'M5 5v10M5 10c6 0 8-2 8-5\'/%3E%3Cg fill=\'black\'%3E%3Ccircle cx=\'5\' cy=\'5\' r=\'2.4\'/%3E%3Ccircle cx=\'5\' cy=\'15\' r=\'2.4\'/%3E%3Ccircle cx=\'13\' cy=\'5\' r=\'2.4\'/%3E%3C/g%3E%3C/svg%3E")}\n#tab-policy{--icon:url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' viewBox=\'0 0 20 20\'%3E%3Cpath fill=\'none\' stroke=\'black\' stroke-width=\'1.5\' stroke-linecap=\'round\' stroke-linejoin=\'round\' d=\'m10 2 6 3v5c0 3-2.5 5.5-6 8-3.5-2.5-6-5-6-8V5zM7 10l2 2 4-4\'/%3E%3C/svg%3E")}\n.tabs button:hover:not(:disabled),.tabs a:hover{background:#27272f;color:var(--text);text-decoration:none}\n.tabs [aria-selected="true"],.tabs [aria-current="page"]{\n  color:var(--text);border-bottom-color:var(--git);background:#25232a;\n}\n.tabs [aria-selected="true"]::before{color:var(--git)}\n.edition{\n  margin-left:auto;display:flex;align-items:center;gap:12px;\n  color:var(--quiet);font-size:11px;text-align:right;white-space:nowrap;\n}\n#mode{color:var(--muted)}\n.offline{border-left:1px solid var(--line);padding-left:12px}\n.offline::before{\n  content:"";display:inline-block;background:var(--green);\n  width:6px;height:6px;border-radius:50%;margin:0 6px 1px 0;\n}\nfooter{\n  display:flex;justify-content:space-between;align-items:center;gap:14px;flex-wrap:wrap;\n  padding:7px 17px;background:#18191d;border-top:1px solid var(--line);\n  font-size:11px;color:var(--muted);min-height:31px;\n}\n\n/* Working area */\nmain{\n  min-width:0;flex:1;display:flex;flex-direction:column;\n}\n.pane{min-width:0;flex:1}\n.review-layout{\n  min-height:calc(100vh - 83px);\n  display:grid;grid-template-columns:276px minmax(0,1fr);\n}\n.file-sidebar{\n  min-width:0;\n  background:var(--side);border-right:1px solid var(--line);\n}\n.file-sidebar h2,.file-sidebar h3,.file-sidebar h4,.file-sidebar header{\n  padding:14px 14px 8px;line-height:1.3;\n  color:var(--muted);font-size:11px;font-weight:650;letter-spacing:.025em;\n}\n.file-sidebar header h2,.file-sidebar header h3{padding:0}\n#engine-label{padding:0 14px 6px;font:11px/1.4 var(--mono);color:var(--quiet)}\n.file-sidebar .path-list,#staged{list-style:none;margin:0;padding:0 0 8px}\n.file-sidebar .path-list li,#staged li{\n  position:relative;display:flex;gap:8px;align-items:flex-start;\n  padding:8px 12px 8px 16px;line-height:1.35;\n  border-bottom:1px solid var(--line-soft);font:11px/1.45 var(--mono);\n  color:var(--text);overflow-wrap:anywhere;\n}\n.file-sidebar .path-list li::before,#staged li::before{\n  content:"";width:13px;height:15px;flex:none;background:var(--green);\n  mask:center/contain no-repeat url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' viewBox=\'0 0 14 16\'%3E%3Cpath fill=\'none\' stroke=\'black\' stroke-width=\'1.1\' d=\'M2 1h6l4 4v10H2zM8 1v4h4M4.6 9h4.8M7 6.6v4.8\'/%3E%3C/svg%3E");\n}\n#candidate-item{\n  display:block;width:100%;text-align:left;\n  background:#2d2932;color:var(--text);\n  padding:10px 12px 11px 15px;border:0;border-radius:0;\n  border-left:3px solid var(--git);white-space:normal;\n}\n#candidate-item:hover{background:#353039;border-color:var(--git)}\n#candidate-item-path{font:600 11px/1.45 var(--mono);display:block;overflow-wrap:anywhere}\n#candidate-item-status{display:block;color:var(--git-hot);font:11px/1.5 var(--sans);margin-top:5px}\n#review[data-verdict="abstain"] #candidate-item{border-color:var(--quiet)}\n#review[data-verdict="abstain"] #candidate-item-status{color:var(--muted)}\n.review-main{\n  min-width:0;\n  padding:23px clamp(18px,3vw,38px) 25px;\n}\n.review-header{\n  display:flex;align-items:center;flex-wrap:wrap;gap:7px 12px;\n  padding:0 0 17px;border-bottom:1px solid var(--line);\n  margin:0 0 17px;\n}\n#verdict{font-size:17px;font-weight:650;letter-spacing:-.02em}\n#reason{flex-basis:100%;font-size:13px;color:var(--muted);line-height:1.5;max-width:95ch}\n.pill,#verdict-badge{\n  display:inline-flex;align-items:center;gap:5px;\n  background:#28272f;border:1px solid #4c4652;border-radius:4px;\n  padding:3px 7px;font:600 10px/1.35 var(--sans);color:var(--muted);\n  white-space:nowrap;\n}\n.pill::before,#verdict-badge::before{\n  content:"";display:block;width:6px;height:6px;border-radius:50%;background:currentColor;\n}\n#review[data-verdict="review"] #verdict-badge{\n  color:var(--git-hot);background:var(--git-soft);border-color:#7b3846;\n}\n.pill[data-status="pass"]{color:var(--green);background:var(--green-soft);border-color:#3a6050}\n.pill[data-status="fail"]{color:var(--git-hot);background:var(--git-soft);border-color:#7b3846}\n.local-panel{\n  min-width:0;margin:0 0 18px;padding:12px 14px 5px;\n  border:1px solid var(--line);border-left:3px solid var(--git);border-radius:3px;\n  background:#16171c;\n}\n.local-panel .section-head{gap:4px 12px;margin-bottom:4px}\n#local-title,#missing-title{font:600 16px/1.35 var(--mono);letter-spacing:-.03em}\n#local-count{color:var(--quiet);font:11px/1.4 var(--mono)}\n.local-panel p{font-size:12px;overflow-wrap:anywhere}\n#local-paths,#missing-paths{list-style:none;padding:0;margin:10px 0 0}\n#local-paths li,#missing-paths li{border-top:1px solid var(--line);padding:9px 0}\n#local-paths li>code,#missing-paths li>code{font-weight:600;overflow-wrap:anywhere}\n#local-paths small,#missing-paths small{display:inline-block;margin-left:10px;color:var(--green)}\n#local-paths p,#missing-paths p{margin-top:2px}\n#local-paths p code,#missing-paths p code{color:var(--blue)}\n.review-list{margin-bottom:18px;padding-bottom:13px;border-bottom:1px solid var(--line)}\n.review-list .section-head{gap:4px 12px;margin-bottom:4px}\n#review-list-title{font:600 16px/1.35 var(--mono);letter-spacing:-.03em}\n#worktree-status{font:11px/1.4 var(--mono);color:var(--quiet)}\n.review-list p{font-size:12px;overflow-wrap:anywhere}\n#review-paths{margin:8px 0 0;padding-left:28px;list-style-type:decimal-leading-zero}\n#review-paths:empty{display:none}\n#review-paths li{padding:7px 0 7px 5px}\n#review-paths li+li{border-top:1px solid var(--line-soft)}\n#review-paths li::marker{font:11px var(--mono);color:var(--quiet)}\n#review-paths li>code{font-weight:600}\n#review-paths small{display:inline-block;margin-left:10px;color:var(--green)}\n#review-paths p{margin-top:2px}\n#review-paths p code{color:var(--blue)}\n#candidate{min-width:0}\n#candidate-label{font-size:11px;color:var(--muted);margin:0 0 6px}\n#candidate-path{font:600 clamp(16px,2vw,21px)/1.35 var(--mono);overflow-wrap:anywhere;color:var(--text)}\n.source-line,#candidate .candidate-main p:not(.eyebrow){color:var(--muted);font-size:12px;line-height:1.5;margin:7px 0}\n#source{color:var(--blue);overflow-wrap:anywhere;font-family:var(--mono)}\n#candidate-note,.caution{color:var(--quiet);font-size:11px;line-height:1.5}\n.candidate-stats{\n  display:grid;grid-template-columns:repeat(3,minmax(0,1fr));max-width:700px;\n  border-block:1px solid var(--line);padding:12px 0;margin:18px 0;\n}\n.candidate-stats>div{min-width:0;padding:0 17px}\n.candidate-stats>div:first-child{padding-left:0}\n.candidate-stats>div+div{border-left:1px solid var(--line)}\n.candidate-stats dt{color:var(--muted);font-size:11px;line-height:1.35}\n.candidate-stats dd{font:650 20px/1.2 var(--sans);letter-spacing:-.035em;font-variant-numeric:tabular-nums;margin:5px 0 0}\n#confidence{color:var(--git-hot)}\n\n/* Real history on a two-lane strip. No chart library. */\n.history-panel{\n  margin:22px 0 16px;\n  min-width:0;\n}\n.history-panel h3{font-size:13px;margin:0 0 9px}\n.history-panel p{font-size:12px;margin:7px 0;max-width:90ch}\n.timeline-scroll{\n  overflow-x:auto;max-width:100%;min-width:0;\n  background:var(--input);border:1px solid var(--line);border-radius:5px;\n  scrollbar-color:#565e67 var(--input);scrollbar-width:thin;\n}\n#timeline{\n  display:flex;align-items:stretch;min-width:max-content;gap:0;\n  padding:10px 12px;\n}\n.timeline-labels{\n  display:flex;flex-direction:column;justify-content:space-around;\n  flex:0 0 126px;width:126px;\n  height:68px;min-width:0;\n  position:sticky;left:0;z-index:2;\n  background:var(--input);border-right:1px solid var(--line-soft);\n  padding:0 12px 0 4px;font:600 10px/1.3 var(--mono);\n}\n.timeline-labels>*{\n  display:flex;align-items:center;gap:6px;\n  overflow:hidden;text-overflow:ellipsis;white-space:nowrap;\n}\n.timeline-labels>*::before{\n  content:"";width:7px;height:7px;border-radius:50%;background:currentColor;flex:none;\n}\n.timeline-labels>*:first-child{color:var(--blue)}\n.timeline-labels>*:nth-child(2){color:var(--target)}\n.timeline-node{\n  flex:0 0 48px;display:flex;flex-direction:column;align-items:center;justify-content:flex-start;\n  padding:0;border:1px solid transparent;border-radius:3px;background:transparent;\n  min-width:48px;color:var(--quiet);font:10px/1.2 var(--mono);\n}\n.timeline-node svg{display:block;width:48px;height:68px;overflow:visible}\n.timeline-node[data-together="true"]{color:var(--text)}\n.timeline-node[aria-pressed="true"],.timeline-node.selected{\n  color:var(--git-hot);background:#372127;border-color:#8c4050;\n}\n.timeline-node:hover:not(:disabled){background:var(--hover);border-color:var(--line)}\n.timeline-node[aria-pressed="true"]:hover{background:#372127;border-color:#8c4050}\n.timeline-node span,.timeline-node code{font:10px/1.2 var(--mono);padding:4px 0 3px}\n.timeline-node .source{color:var(--blue)}\n.timeline-node .target{color:var(--target)}\n.timeline-node .empty{color:var(--quiet)}\n.commit-inspector{\n  background:#16171c;border:1px solid var(--line);border-radius:4px;\n  overflow:hidden;min-width:0;margin:0 0 18px;\n}\n#commit-heading{font:600 13px/1.35 var(--mono);color:var(--text);padding:12px 14px 0;overflow-wrap:anywhere}\n#commit-note{font-size:12px;color:var(--muted);padding:7px 14px 11px}\n#commit-files{list-style:none;padding:0;margin:0;border-top:1px solid var(--line)}\n#commit-files li{\n  display:flex;align-items:flex-start;gap:8px;padding:7px 14px;\n  font:11px/1.5 var(--mono);overflow-wrap:anywhere;\n  border-bottom:1px solid var(--line-soft);\n}\n#commit-files li:last-child{border-bottom:0}\n#commit-files li::before{\n  content:"";width:8px;height:8px;background:var(--quiet);border-radius:2px;margin-top:4px;flex:none;\n}\n#commit-files li.source::before,#commit-files li[data-role="source"]::before{background:var(--blue)}\n#commit-files li.target::before,#commit-files li[data-role="target"]::before{background:var(--target)}\n.candidate-evidence{\n  display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:7px 17px;\n  margin:15px 0;padding-top:13px;border-top:1px solid var(--line);\n}\n.candidate-evidence>div{min-width:0}\n.hash-list,#evidence,#counterexamples{\n  display:flex;flex-wrap:wrap;gap:5px;font:11px/1.4 var(--mono);color:var(--quiet);\n}\n.hash-list code,#evidence code,#counterexamples code{\n  padding:3px 6px;border:1px solid var(--line);background:#202128;border-radius:3px;\n  font:10px/1.35 var(--mono);color:var(--muted);\n}\n#evidence code{color:var(--git-hot);border-color:#63343e;background:#2b1d24}\n\n/* Replay and policy are sibling tabs, not separate marketing cards. */\n#replay,#summary{\n  padding:23px clamp(16px,3vw,36px);\n  max-width:1420px;width:100%;align-self:center;\n}\n.section-head{\n  display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;\n  margin:0 0 8px;\n}\n#replay h2,#summary h2{font-size:19px}\n#replay>p,#coverage{margin:7px 0 16px;max-width:90ch;font-size:12px}\n#selection-note{margin:-10px 0 16px;max-width:90ch;font-size:12px;overflow-wrap:anywhere}\n#trial-count{color:var(--muted);font:11px var(--mono)}\n#alarm-summary{overflow-wrap:anywhere}\n.toolbar{\n  display:flex;align-items:center;justify-content:space-between;gap:12px;\n  flex-wrap:wrap;margin:15px 0 12px;\n}\n.toolbar label{display:flex;align-items:center;gap:8px;min-width:0;font:500 11px var(--sans);color:var(--muted)}\n#search{width:260px;max-width:100%}\n.table-scroll{\n  overflow:auto;max-width:100%;border:1px solid var(--line);border-radius:5px;\n  scrollbar-color:#565e67 var(--input);scrollbar-width:thin;\n}\ntable{width:100%;min-width:760px;background:#14151a;border-collapse:collapse;font-size:12px;text-align:left}\nthead{background:#1d1e24;color:var(--muted)}\nth,td{padding:9px 11px;border-bottom:1px solid var(--line-soft);vertical-align:middle}\nth{font-size:11px;font-weight:600;white-space:nowrap}\ntbody tr:hover{background:#23242b}\ntr:last-child td{border-bottom:0}\ntd.commit{color:var(--blue);font:11px var(--mono)}\ntd.path{font:11px/1.45 var(--mono);min-width:145px;max-width:310px;overflow-wrap:anywhere}\ntd.outcome{font-size:11px;color:var(--muted);white-space:nowrap}\ntd.outcome::before{\n  content:"";width:6px;height:6px;border-radius:50%;background:currentColor;display:inline-block;margin:0 6px 1px 0;\n}\ntd.outcome[data-status="hit"],td.outcome[data-status="quiet"]{color:var(--green)}\ntd.outcome[data-status="alarm"],td.outcome[data-status="miss"]{color:var(--git-hot)}\ntd.outcome[data-status="abstain"]::before,td.outcome[data-status="control"]::before{background:transparent;border:1px solid currentColor}\n.inspect{font-size:11px;padding:5px 8px}\n.pagination{display:flex;align-items:center;justify-content:flex-end;gap:10px;margin:12px 0 17px}\n#range{font:11px var(--mono);color:var(--muted)}\n#detail{\n  padding:15px 17px;background:#191a20;border:1px solid var(--line);border-radius:5px;min-width:0;\n}\n#detail-title{font:650 14px/1.4 var(--mono)}\n#detail-note{margin:6px 0 13px;font-size:12px}\n.detail-grid{\n  display:grid;grid-template-columns:repeat(2,minmax(0,1fr)) minmax(0,1.1fr);\n  gap:20px;padding-top:12px;border-top:1px solid var(--line);\n}\n.detail-grid>div,.trial-results{min-width:0}\n.detail-grid h4{margin:0 0 6px;color:var(--muted)}\n.detail-grid .path-list li{font:11px/1.4 var(--mono);padding:6px 0;border-bottom:1px solid var(--line-soft)}\n.trial-results{padding-left:14px;border-left:1px solid var(--line)}\n.trial-results dd{font:11px/1.5 var(--mono);margin:4px 0 9px;overflow-wrap:anywhere}\n\n.metrics-grid{\n  display:grid;grid-template-columns:repeat(4,minmax(0,1fr));margin:19px 0 24px;\n  border-block:1px solid var(--line);\n}\n.metrics-grid>.metric{padding:14px 17px;min-width:0}\n.metrics-grid>.metric:first-child{padding-left:0}\n.metrics-grid>.metric+.metric{border-left:1px solid var(--line)}\n.metric>span{display:block;color:var(--muted);font-size:11px;line-height:1.4}\n.metric>strong{\n  display:block;font:650 clamp(25px,3vw,34px)/1.15 var(--sans);\n  letter-spacing:-.045em;font-variant-numeric:tabular-nums;margin:6px 0;\n}\n.metric>small{font-size:11px;line-height:1.4}\n#hits,#precision{color:var(--green)}\n#alarm-rate{color:var(--git-hot)}\n.validation-grid{\n  display:grid;grid-template-columns:1fr 1fr;gap:24px;\n  align-items:start;\n}\n.validation-grid h3{font-size:14px;margin:0 0 9px}\n.comparison,.gate{min-width:0}\n.comparison>p,.gate>p{font-size:12px;margin:0 0 9px}\n.bar-row{\n  display:grid;grid-template-columns:minmax(0,1fr) max-content;gap:5px;align-items:baseline;\n  font-size:11px;color:var(--muted);margin:14px 0;\n}\n.bar-row b{font:650 12px var(--mono);color:var(--text)}\n.bar-track{\n  grid-column:1/-1;background:#2d2e36;overflow:hidden;height:10px;border-radius:2px;\n}\n.bar{height:100%;min-width:0;background:var(--git);}\n#baseline-bar{background:#8294a0}\n#comparison-note{font-size:11px;color:var(--quiet)}\n#gate{\n  color:var(--green);background:var(--green-soft);border-left:3px solid var(--green);\n  padding:8px 11px;font-size:12px;\n}\n#summary:has(#qualification[data-status="fail"]) #gate{\n  color:var(--git-hot);background:var(--git-soft);border-color:var(--git);\n}\n.gate-tests{margin:9px 0 13px;list-style:none;padding:0}\n.gate-tests li{\n  padding:7px 0;border-bottom:1px solid var(--line-soft);font-size:12px;color:var(--muted);\n}\n.gate-tests li[data-status="pass"]{color:var(--green)}\n.gate-tests li[data-status="fail"]{color:var(--git-hot)}\n.budget-simulator{\n  margin:24px 0;display:grid;grid-template-columns:minmax(0,.82fr) minmax(0,1fr);\n  gap:18px;padding:14px;border:1px solid var(--line);border-radius:4px;background:var(--input)\n}\n.budget-simulator p,.budget-control label{font-size:12px;color:var(--muted);margin:6px 0 0}\n.budget-control{min-width:0;display:grid;gap:6px}\n.budget-control label{display:flex;justify-content:space-between;gap:10px}\n#budget-value{font:600 12px var(--mono);color:var(--text)}\n#budget-slider{width:100%;margin:0;accent-color:var(--git);height:22px;cursor:pointer}\n#budget-result[data-status="pass"]{color:var(--green)}\n#budget-result[data-status="fail"]{color:var(--git-hot)}\n#budget-count{font:11px/1.4 var(--mono);color:var(--quiet)}\ndetails{border-top:1px solid var(--line);padding:12px 0;color:var(--muted)}\nsummary{cursor:pointer;font-size:12px;font-weight:600;color:var(--text)}\ndetails p{font-size:12px;color:var(--muted);max-width:95ch;margin:9px 0}\nmain>.method{padding:13px clamp(15px,3vw,36px)}\n\n@media(max-width:900px){\n  .masthead{gap:15px;padding-inline:14px}\n  .tabs button,.tabs a{min-width:75px;padding-inline:9px}\n  .offline{display:none}\n  .review-layout{grid-template-columns:216px minmax(0,1fr)}\n  .review-main{padding:18px}\n  .candidate-stats>div{padding-inline:10px}\n}\n@media(max-width:650px){\n  .masthead{height:auto;min-height:85px;display:grid;grid-template-columns:minmax(0,1fr) auto;gap:8px;padding:11px 12px 0}\n  .edition{grid-column:2;grid-row:1}\n  .tabs{grid-column:1/-1;grid-row:2;height:37px;align-self:end}\n  .tabs button,.tabs a{flex:1;min-width:0;padding-inline:6px}\n  .review-layout{display:block;min-height:0}\n  .file-sidebar{border-right:0;border-bottom:1px solid var(--line);padding-bottom:7px}\n  .file-sidebar h2,.file-sidebar h3,.file-sidebar header{padding:11px 12px 5px}\n  #candidate-item{padding:8px 12px}\n  .review-main,#replay,#summary{padding:16px 13px 22px}\n  .candidate-stats dd{font-size:18px}\n  .candidate-stats dt{font-size:10px}\n  .candidate-evidence{display:flex;flex-direction:column;gap:6px}\n  .toolbar label{flex-wrap:wrap;width:100%}\n  #search,#filter{width:100%;max-width:100%}\n  .detail-grid,.validation-grid,.budget-simulator{grid-template-columns:1fr}\n  .trial-results{padding:12px 0 0;border-left:0;border-top:1px solid var(--line)}\n  .metrics-grid{grid-template-columns:repeat(2,minmax(0,1fr))}\n  .metrics-grid>.metric{padding:12px}\n  .metrics-grid>.metric:nth-child(3){border-left:0}\n  .metrics-grid>.metric:nth-child(-n+2){border-bottom:1px solid var(--line)}\n  .metrics-grid>.metric:first-child{padding-left:12px}\n  .metric>strong{font-size:26px}\n  .timeline-labels{width:102px;flex-basis:102px}\n}\n@media(prefers-reduced-motion:reduce){*,*::before,*::after{scroll-behavior:auto!important;transition:none!important}}\n\n/* Actual file rows and graph columns share their hit targets with the UI. */\n.file-sidebar #staged li{display:block;padding:0;border-bottom:0}\n.file-sidebar #staged li::before{display:none}\n.file-sidebar #staged li:not(:has(button)){padding:8px 14px;color:var(--quiet);font-family:var(--sans)}\n.file-row{\n  position:relative;\n  width:100%;\n  display:flex;\n  align-items:flex-start;\n  gap:8px;\n  padding:10px 12px 10px 13px;\n  border:0;border-left:3px solid transparent;border-radius:0;\n  background:transparent;\n  color:var(--text);font:11px/1.45 var(--mono);\n  white-space:normal;text-align:left;overflow-wrap:anywhere;word-break:break-word;\n}\n.file-row::before{\n  content:"";width:13px;height:15px;flex:none;background:var(--green);\n  mask:center/contain no-repeat url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' viewBox=\'0 0 14 16\'%3E%3Cpath fill=\'none\' stroke=\'black\' stroke-width=\'1.1\' d=\'M2 1h6l4 4v10H2zM8 1v4h4M4.6 9h4.8M7 6.6v4.8\'/%3E%3C/svg%3E");\n}\n.file-row:hover:not(:disabled){background:var(--hover);border-color:transparent}\n#staged .file-row{display:grid;grid-template-columns:13px minmax(0,1fr);gap:3px 8px}\n#staged .file-row small{grid-column:2;color:var(--green);font-family:var(--sans)}\n.file-row[aria-pressed="true"],#candidate-item[aria-pressed="true"]{\n  background:var(--selected);border-left-color:var(--git);\n}\n#candidate-item{display:grid;grid-template-columns:15px minmax(0,1fr);gap:4px 8px;background:transparent;border-left-color:transparent}\n#candidate-item::before{grid-column:1;grid-row:1/3;background:var(--git-hot)}\n#candidate-item-path,#candidate-item-status{grid-column:2}\n#candidate-item-status{margin:0}\n#candidate-item:not([aria-pressed="true"]):hover{background:var(--hover);border-color:transparent}\n.empty-note{color:var(--quiet);padding:8px 14px;font-size:12px}\n.verdict-line{display:flex;align-items:center;gap:11px;flex-wrap:wrap}\n.selected-file{min-width:0}\n.selected-file h2{font:600 16px/1.5 var(--mono);overflow-wrap:anywhere}\n.selected-file p{margin:10px 0;max-width:70ch}\n.selected-file button{margin:4px 0 16px}\n.graph-layout{\n  display:grid;grid-template-columns:102px minmax(0,1fr);min-width:0;\n  align-items:start;background:var(--input);border:1px solid var(--line);border-radius:5px;\n}\n.graph-layout .timeline-scroll{border:0;border-radius:0;background:transparent}\n.graph-layout .timeline-labels{\n  position:static;left:auto;width:auto;height:79px;\n  display:grid;grid-template-rows:32px 32px;align-items:center;\n  padding:12px 8px 0 12px;\n  background:transparent;\n  font:500 11px/1.2 var(--sans);\n}\n#timeline{padding:10px 5px 8px 0}\n.timeline-node{border:0;box-shadow:none}\n.timeline-node svg{overflow:hidden}\n.timeline-node[aria-pressed="true"]{\n  background:#361f27;\n  box-shadow:inset 0 0 0 1px #b04b5c;\n}\n.timeline-node[aria-pressed="true"] .node:not(.absent){\n  stroke:#ffb8bf;stroke-width:1.75;\n}\n.timeline-node:focus-visible{outline-offset:-1px}\n.timeline-node .connection{stroke:var(--target)}\n.timeline-node .node.source{fill:var(--blue)}\n.timeline-node .node.candidate:not(.absent){fill:var(--target)}\n#timeline-count{color:var(--quiet);font:11px var(--mono)}\n.commit-inspector .section-head{padding:10px 13px 0;margin:0}\n#commit-heading{padding:0}\n#commit-open{font-size:11px;padding:5px 8px}\n.candidate-evidence{display:block;margin:10px 0 14px;padding:12px 0;}\n.candidate-evidence .eyebrow{margin:10px 0 5px}\n.candidate-evidence .counterexample-label{margin-top:13px}\n.candidate-evidence[open]{border-bottom:1px solid var(--line)}\n@media(max-width:650px){\n  .graph-layout{grid-template-columns:83px minmax(0,1fr)}\n  .graph-layout .timeline-labels{padding-left:7px;padding-right:2px;font-size:10px}\n}\n\n/* Primary review starts with the actual unstaged path and observed evidence. */\n#candidate-path{font-size:clamp(17px,2.1vw,22px);font-weight:600;letter-spacing:-.03em}\n#candidate-note{color:var(--text);font-size:13px;font-weight:560;margin:8px 0 0}\n.source-line{margin:8px 0 0}\n.candidate-stats{\n  display:flex;\n  justify-content:flex-start;\n  max-width:none;\n  border:0;\n  padding:0;\n  margin:7px 0 0;\n}\n.candidate-stats>div:not([hidden]){\n  display:flex;align-items:baseline;gap:7px;border:0;padding:0;\n}\n.candidate-stats dt{font-size:11px}\n.candidate-stats dd{font:600 12px/1.35 var(--mono);letter-spacing:0;margin:0;color:var(--muted)}\n.history-panel{padding-top:15px;margin-top:18px;border-top:1px solid var(--line)}\n\n/* Red registration, restrained CRT grain; no effects across the work surface. */\n.brand{display:inline-flex;align-items:center;width:178px;max-width:100%;flex:none}\n.brand .om-wordmark{display:block;width:178px;max-width:100%;height:auto;overflow:visible}\n.masthead{\n  background:\n    repeating-linear-gradient(0deg,#ffffff03 0 1px,transparent 1px 4px),\n    #17171b;\n  border-bottom-color:#463038;\n}\n.tabs button,.tabs a{\n  font-family:var(--mono);letter-spacing:.015em;font-size:12px;\n}\n.tabs [aria-selected="true"]{\n  color:var(--text);border-color:var(--git);\n  background:linear-gradient(0deg,#ef535f12 0%,transparent 100%);\n}\n.edition,footer{font-family:var(--mono);font-size:10px;letter-spacing:.015em}\n.file-sidebar h2,.file-sidebar h3,.file-sidebar h4,\n#history-title,.section-head .eyebrow,.detail-grid h4{\n  font-family:var(--mono);font-weight:550;letter-spacing:.035em;\n}\n.file-row{font-size:12px}\n#candidate-item-path{font-size:12px}\n#candidate-path{font-size:clamp(17px,2.1vw,22px);font-weight:600;letter-spacing:-.025em}\n#verdict,#selected-path,#summary-title,#replay-title{\n  font-family:var(--mono);font-weight:600;letter-spacing:-.035em;\n}\n#candidate-note{color:#e6dfe4}\n.graph-layout{\n  background:\n    repeating-linear-gradient(0deg,#ffffff03 0 1px,transparent 1px 4px),\n    var(--input);\n  border-color:#44333b;\n}\n.timeline-node .track.source{stroke:#64768a}\n.timeline-node .track.candidate{stroke:#62343f}\n.timeline-node .node.candidate.absent{fill:#201a21;stroke:#71414b}\n.timeline-node .node.candidate:not(.absent){stroke:#1c1219}\n.timeline-node[aria-pressed="true"] .node:not(.absent){stroke:#ffb8bf}\n.timeline-node .commit-short{font-family:var(--mono);font-size:10px}\n.metric>strong{font-family:var(--mono);font-weight:650;font-size:clamp(23px,3vw,32px)}\n.candidate-stats dd,#range,#budget-value{font-family:var(--mono)}\n@media(max-width:900px){\n  .brand,.brand .om-wordmark{width:156px}\n}\n@media(max-width:650px){\n  .brand,.brand .om-wordmark{width:139px}\n  .tabs button,.tabs a{font-size:11px}\n  .edition{font-size:10px}\n}\n@media(max-width:340px){\n  .brand,.brand .om-wordmark{width:123px}\n  .edition{font-size:9px}\n}\n', 'dashboard.js': "/* OmitMeter \u2014 render the inert audit data, never inject repository strings as HTML. */\n'use strict';\n(() => {\n  const $ = id => document.getElementById(id);\n  const put = (id, value) => { $(id).textContent = String(value); };\n  const report = JSON.parse($('report').textContent);\n  if (!report) {\n    put('verdict','No audit loaded.');\n    put('reason','Generate an offline HTML report with the OmitMeter CLI.');\n    $('summary').hidden = $('replay').hidden = true;\n    return;\n  }\n  const {metrics:m, trials, candidate:c} = report;\n  const ranked=report.engine==='ranked';\n  const engine=ranked?'Ranked':'Classic';\n  const automatic=report.selection==='auto';\n  const panes = {review:'review', replay:'replay', policy:'summary'};\n  function openTab(name) {\n    for(const [tab,id] of Object.entries(panes)) {\n      $(id).hidden=tab!==name;\n      $('tab-'+tab).setAttribute('aria-selected',String(tab===name));\n      $('tab-'+tab).tabIndex=tab===name?0:-1;\n    }\n  }\n  for(const name of Object.keys(panes)) {\n    const button=$('tab-'+name);\n    button.onclick=()=>openTab(name);\n    button.onkeydown=e=>{\n      if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;\n      const names=Object.keys(panes), i=names.indexOf(name);\n      const next=e.key==='Home'?0:e.key==='End'?2:(i+3+(e.key==='ArrowRight'?1:-1))%3;\n      e.preventDefault();\n      openTab(names[next]);\n      $('tab-'+names[next]).focus();\n    };\n  }\n  openTab('review');\n  const rate = (n,d) => d ? n/d : null;\n  const pc = x => x==null?'\u2014':(100*x).toFixed(1)+'%';\n  const pct = (n,d) => pc(rate(n,d));\n  const pair = (n,d) => n+' / '+d;\n  const label = val => val ?? '\u2014';\n  const verdictLabels = {\n    review:['Review','Review'],\n    abstain:['No warning issued','Abstain'],\n    empty:['No staged files to review','Not staged']\n  };\n  put('mode',report.demo?'Demo repository':'Private repository');\n  put('footer-history',report.history+' commits inspected \xb7 No telemetry');\n  $('review').dataset.verdict = report.verdict;\n  const verdict = verdictLabels[report.verdict] || verdictLabels.abstain;\n  put('verdict',verdict[0]);\n  put('verdict-badge',verdict[1]);\n  put('reason',report.reason);\n  put('engine-label',engine+(automatic?' \xb7 auto selection':''));\n  const candidateVisible = c!=null;\n  $('candidate').hidden = !candidateVisible;\n  $('review-header').hidden = candidateVisible && report.verdict==='review';\n  $('candidate-item').hidden=!candidateVisible;\n  $('no-candidate').hidden=candidateVisible;\n  $('back-candidate').hidden=!candidateVisible;\n  $('verdict-badge').dataset.status=report.verdict;\n  $('candidate-detail').hidden=!ranked||!c?.detail;\n  if(!$('candidate-detail').hidden) put('candidate-detail',c.detail);\n  if (candidateVisible) {\n    put('candidate-label',report.verdict==='review'?'Automatic warning':'Suppressed warning candidate');\n    put('candidate-item-path',c.path);\n    put('candidate-item-status',report.verdict==='review'?'Review':'Suppressed');\n    $('candidate-item').title=c.path;\n    put('candidate-path',c.path);\n    put('source',c.source);\n    put('support',pair(c.support,c.seen));\n    put('confidence',pc(c.confidence));\n    put('lift',c.lift.toFixed(2)+'\xd7');\n    put('candidate-note','Changed together '+c.support+' of '+c.seen+' times.');\n    for(const [id,commits] of [['evidence',c.evidence],['counterexamples',c.counterexamples||[]]]) {\n      if(!commits.length) put(id,'None in report');\n      for(const commit of commits) {\n        const badge=document.createElement('code');\n        badge.textContent=commit;\n        $(id).append(badge);\n      }\n    }\n  }\n  function list(id,strings,empty='No files') {\n    const target=$(id);\n    target.replaceChildren();\n    for(const name of strings.length?strings:[empty]) {\n      const li=document.createElement('li');\n      li.textContent=name;\n      target.append(li);\n    }\n  }\n  put('staged-label','Staged files \xb7 '+report.staged.length);\n  const stagedButtons=[];\n  function selectCandidate() {\n    $('selected-file').hidden=true;\n    $('candidate').hidden=!candidateVisible;\n    $('review-header').hidden=candidateVisible&&report.verdict==='review';\n    $('candidate-item').setAttribute('aria-pressed',String(candidateVisible));\n    stagedButtons.forEach(b=>b.setAttribute('aria-pressed','false'));\n  }\n  $('candidate-item').onclick=selectCandidate;\n  $('back-candidate').onclick=selectCandidate;\n  const partial=new Set(report.worktree?report.partial:[]);\n  for(const path of report.staged) {\n    const li=document.createElement('li'), button=document.createElement('button');\n    button.type='button';\n    button.className='file-row';\n    const name=document.createElement('code');\n    name.textContent=path;\n    button.append(name);\n    if(partial.has(path)) {\n      const state=document.createElement('small');\n      state.textContent='Partially staged';\n      button.append(state);\n    }\n    button.title=path;\n    button.setAttribute('aria-pressed','false');\n    button.onclick=()=>{\n      if(c&&path===c.source) {\n        selectCandidate();\n        $('candidate-item').setAttribute('aria-pressed','false');\n      }else {\n        $('candidate').hidden=true;\n        $('review-header').hidden=false;\n        $('candidate-item').setAttribute('aria-pressed','false');\n        $('selected-file').hidden=false;\n        put('selected-path',path);\n      }\n      stagedButtons.forEach(b=>b.setAttribute('aria-pressed',String(b===button)));\n    };\n    stagedButtons.push(button);\n    li.append(button);\n    $('staged').append(li);\n  }\n  if(!report.staged.length) list('staged',[],'No staged changes.');\n  selectCandidate();\n\n  const broken=report.missing?.warnings||[];\n  $('missing-panel').hidden=!broken.length;\n  for(const entry of broken) {\n    const row=document.createElement('li'), path=document.createElement('code');\n    path.textContent=entry.path;\n    const state=document.createElement('small');\n    state.textContent=entry.state;\n    const why=document.createElement('p'), importer=document.createElement('code');\n    importer.textContent=entry.importer+':'+entry.line;\n    why.append('Needed by ',importer,' \xb7 '+entry.detail);\n    row.append(path,state,why);\n    $('missing-paths').append(row);\n  }\n\n  // The working tree is direct evidence of changes outside the index, not\n  // evidence that those changes belong in this commit. Present it first.\n  const local=new Map();\n  for(const path of partial) {\n    local.set(path,{path,partial:true});\n  }\n  if(report.worktree) {\n    const matches=report.local_matches??(report.review_list||[]);\n    for(const entry of matches) {\n      if(entry.unstaged&&!local.has(entry.path)) local.set(entry.path,entry);\n    }\n  }\n  $('local-panel').hidden=!local.size;\n  if(local.size) {\n    put('local-count',local.size+' '+(local.size===1?'path':'paths'));\n    for(const entry of local.values()) {\n      const row=document.createElement('li'), path=document.createElement('code');\n      path.textContent=entry.path;\n      const state=document.createElement('small');\n      state.textContent=entry.partial?'Partially staged':entry.untracked?'New \xb7 untracked':'Unstaged edits';\n      row.append(path,state);\n      const why=document.createElement('p');\n      if(entry.partial) why.textContent='Additional edits to this staged path are not included.';\n      else {\n        const source=document.createElement('code');\n        source.textContent=entry.source;\n        why.append('From ',source,' \xb7 '+entry.detail);\n      }\n      row.append(why);\n      $('local-paths').append(row);\n    }\n  }\n  if((local.size||broken.length)&&report.verdict==='abstain') {\n    put('verdict','No historical warning issued');\n  }\n\n  // Keep the manual ranking separate from the single-candidate warning policy.\n  // Position conveys rank without presenting a score as a probability.\n  const manual=(report.review_list||[]).filter(entry=>\n    !local.has(entry.path)&&(report.verdict!=='review' || entry.path!==c?.path || entry.unstaged)\n  );\n  $('review-list').hidden=!Array.isArray(report.review_list)||!report.staged.length||\n    (!manual.length&&(report.verdict==='review'||local.size>0));\n  if(!$('review-list').hidden) {\n    put('worktree-status',report.worktree?'Unstaged changes checked':'Unstaged changes not checked');\n    put('review-list-note',manual.length?\n      'Ranked for manual review. These are not warnings or proof of a missing file.':\n      'No related paths to check.');\n    for(const entry of manual) {\n      const row=document.createElement('li');\n      const path=document.createElement('code');\n      path.textContent=entry.path;\n      row.append(path);\n      if(report.worktree && entry.unstaged) {\n        const status=document.createElement('small');\n        status.textContent=entry.untracked?'New file':'Unstaged edits';\n        row.append(status);\n      }\n      const why=document.createElement('p'), source=document.createElement('code');\n      source.textContent=entry.source;\n      why.append('From ',source,' \xb7 '+entry.detail);\n      row.append(why);\n      $('review-paths').append(row);\n    }\n  }\n\n  // Every column represents one of the source file's observed commits.\n  // The target marker appears only if that candidate changed in the same commit.\n  const graph=$('timeline'), nodes=[];\n  const timeline=(c?.timeline||[]).slice(-15);\n  function svgEl(tag,attrs) {\n    const e=document.createElementNS('http://www.w3.org/2000/svg',tag);\n    for(const [k,v] of Object.entries(attrs))e.setAttribute(k,String(v));\n    return e;\n  }\n  function selectCommit(entry,button) {\n    nodes.forEach(b=>b.setAttribute('aria-pressed',String(b===button)));\n    put('commit-heading','Commit '+entry.id);\n    put('commit-note',entry.together?'Both paths changed.':'Source changed; candidate did not.');\n    const trial=trials.find(t=>t.id===entry.id);\n    const files=trial?.files || (entry.together?[c.source,c.path]:[c.source]);\n    list('commit-files',files);\n    if(!trial) {\n      const note=document.createElement('li');\n      note.className='empty-note';\n      note.textContent='Other changed paths not recorded in this snapshot.';\n      $('commit-files').append(note);\n    }\n    $('commit-open').hidden=!trial;\n    $('commit-open').onclick=()=>{\n      if(!trial)return;\n      openTab('replay');\n      $('filter').value='all';\n      $('search').value=entry.id;\n      filterTable();\n      inspect(trial);\n    };\n  }\n  put('timeline-count',timeline.length+' commits');\n  if(c && !timeline.length) {\n    put('timeline','No timeline in this snapshot.');\n    put('commit-note','No selected commit. See commit references below.');\n  }\n  for(const entry of timeline) {\n    const button=document.createElement('button');\n    button.type='button';\n    button.className='timeline-node';\n    button.dataset.together=String(entry.together);\n    button.setAttribute('aria-pressed','false');\n    button.setAttribute('aria-label',entry.id+(entry.together?': shared change':': source-only change'));\n    button.title=entry.id+(entry.together?' \xb7 shared change':' \xb7 source only');\n    const svg=svgEl('svg',{viewBox:'0 0 48 68','aria-hidden':'true'});\n    const line=(cls,y,stroke)=>svgEl('path',{class:cls,d:'M0 '+y+' H48',stroke,'stroke-width':1.5,fill:'none'});\n    svg.append(line('track source',18,'#788fa6'),line('track candidate',50,'#65323b'));\n    if(entry.together)svg.append(svgEl('path',{class:'connection',d:'M24 18 V50',stroke:'#ff4356','stroke-width':2,fill:'none'}));\n    svg.append(svgEl('circle',{class:'node source',cx:24,cy:18,r:4.5,fill:'#bcc1ce',stroke:'#181b21','stroke-width':1.5}));\n    svg.append(svgEl('circle',{class:entry.together?'node candidate':'node candidate absent',cx:24,cy:50,r:entry.together?4.5:2.5,fill:entry.together?'#ff4356':'#242831',stroke:entry.together?'#181b21':'#65323b','stroke-width':1.5}));\n    const hash=document.createElement('span');\n    hash.className='commit-short';\n    hash.textContent=entry.id.slice(0,5);\n    button.append(svg,hash);\n    button.onclick=()=>selectCommit(entry,button);\n    button.onkeydown=e=>{\n      if(!['ArrowLeft','ArrowRight'].includes(e.key))return;\n      const i=nodes.indexOf(button)+(e.key==='ArrowLeft'?-1:1);\n      if(nodes[i]){e.preventDefault();nodes[i].focus();nodes[i].onclick()}\n    };\n    graph.append(button);\n    nodes.push(button);\n  }\n  if(nodes.length) nodes.at(-1).onclick();\n  put('qualification',report.qualified?'History qualified':'History did not qualify');\n  put('gate-title',engine+' warning policy');\n  put('selection-note',report.ranked_failures?.length\n    ? 'Auto selected Classic because Ranked did not qualify: '+report.ranked_failures.join('; ')+'. Classic passed all historical checks.'\n    : automatic ? 'Auto selected '+engine+'.'+(report.qualified?' The historical checks passed.':' The historical checks did not pass.')\n    : engine+' warning engine.');\n  if(ranked) {\n    put('candidate-rule','Automatic candidates need at least one prior co-edit and a combined rank of 0.50 or higher. A single co-edit also needs a name match.');\n  }\n  $('qualification').dataset.status=report.qualified?'pass':'fail';\n  put('coverage','These metrics exclude the manual review list. '+report.eligible+' of '+report.history+' commits were eligible. '+m.controls+\n    ' intact controls after warm-up; '+m.trials+' hidden-file trials.');\n  const hiddenRate=rate(m.hits,m.trials), precision=rate(m.hits,m.attempts);\n  const alarmRate=rate(m.alarms,m.controls), baselineRate=rate(m.baseline_hits,m.trials);\n  put('hits',pc(hiddenRate));\n  put('hits-count',m.hits+' correct of '+m.trials+' hidden trials');\n  put('precision',pc(precision));\n  put('precision-count',m.hits+' correct of '+m.attempts+' suggestions');\n  put('alarm-rate',pc(alarmRate));\n  put('alarm-count',m.alarms+' alerts in '+m.controls+' controls');\n  put('baseline',pc(baselineRate));\n  put('baseline-count',m.baseline_hits+' correct of '+m.trials+' hidden trials');\n  put('model-bar-value',pc(hiddenRate));\n  put('baseline-bar-value',pc(baselineRate));\n  $('model-bar').style.width=(hiddenRate??0)*100+'%';\n  $('baseline-bar').style.width=(baselineRate??0)*100+'%';\n  const diff=m.hits-m.baseline_hits;\n  put('comparison-note',m.trials===0?'No hidden-file trials available.' :\n    diff===0?'The model and baseline recovered the same number of files.' :\n    'The model recorded '+Math.abs(diff)+' '+(diff<0?'fewer':'more')+\n    (Math.abs(diff)===1?' recovery':' recoveries')+' than the baseline.');\n  put('gate',report.qualified?'All historical warning checks passed.':'One or more historical warning checks did not pass. OmitMeter abstains.');\n  const checks=[\n    ['At least 20 hidden-file trials',m.trials>=20,m.trials],\n    ['At least 10 model suggestions',m.attempts>=10,m.attempts],\n    ['More recoveries than the baseline',m.hits>m.baseline_hits,m.hits+' vs '+m.baseline_hits],\n    ['Precision \u2265 60%',precision===null?null:precision>=.6,pc(precision)],\n    ['Intact alert rate \u2264 '+pc(report.budget),alarmRate===null?null:alarmRate<=report.budget,pc(alarmRate)]\n  ];\n  for (const [description,pass,observed] of checks) {\n    const item=document.createElement('li');\n    item.dataset.status=pass===null?'na':pass?'pass':'fail';\n    item.textContent=(pass===null?'\u2014 ':pass?'\u2713 ':'\xd7 ')+description+' \xb7 '+observed;\n    $('gate-tests').append(item);\n  }\n\n  const savedBudget=pc(report.budget);\n  put('simulation-note','Simulates the saved '+engine+' engine only. Does not select a different engine or change the saved verdict.');\n  const slider=$('budget-slider');\n  slider.value=Math.round(report.budget*100);\n  function simulate() {\n    const budget=Number(slider.value)/100;\n    put('budget-value',pc(budget));\n    put('budget-count',m.alarms+' alerts in '+m.controls+' intact controls ('+pc(alarmRate)+\n      '). Saved budget: '+savedBudget+' \xb7 Saved verdict: '+report.verdict.toUpperCase()+'.');\n    const fail=[];\n    if(m.trials<20)fail.push('only '+m.trials+' hidden trials (20 required)');\n    if(m.attempts<10)fail.push('only '+m.attempts+' suggestions (10 required)');\n    if(m.hits<=m.baseline_hits)fail.push('did not outperform the baseline ('+m.hits+' vs '+m.baseline_hits+')');\n    if(precision!==null&&precision<.6)fail.push('hidden precision '+pc(precision)+' is below 60%');\n    if(alarmRate!==null&&alarmRate>budget)fail.push('intact alert rate '+pc(alarmRate)+' exceeds '+pc(budget));\n    if(!report.staged.length){\n      $('budget-result').dataset.status='na';\n      put('budget-result','Simulated result: no staged files.');\n    }else if(report.staged.length>12){\n      $('budget-result').dataset.status='fail';\n      put('budget-result','Simulated abstain: staged change exceeds 12 paths.');\n    }else if(fail.length){\n      $('budget-result').dataset.status='fail';\n      put('budget-result','Simulated abstain: '+fail.join('; ')+'.');\n    }else if(!c){\n      $('budget-result').dataset.status='fail';\n      put('budget-result','Simulated abstain: no candidate meets the warning thresholds.');\n    }else{\n      $('budget-result').dataset.status='pass';\n      put('budget-result','Simulated review: all warning checks pass at this budget.');\n    }\n  }\n  slider.oninput=simulate;\n  simulate();\n\n  const hiddenStatus=t=>t.hidden==null?'control':t.guess==null?'abstain':t.guess===t.hidden?'hit':'miss';\n  const outcomes={control:'Control only',abstain:'Abstained',hit:'Recovered',miss:'Wrong guess'};\n  put('trial-count',trials.length+' replay events');\n  // Count the full replay, not the filtered page. These are suggestions,\n  // not confirmed false positives.\n  const alarmCounts=new Map();\n  let totalAlarms=0, topPath=null, topCount=0;\n  for(const {alarm} of trials) {\n    if(alarm==null)continue;\n    ++totalAlarms;\n    const count=(alarmCounts.get(alarm)??0)+1;\n    alarmCounts.set(alarm,count);\n    if(count>topCount||(count===topCount&&alarm<topPath)){\n      topPath=alarm;\n      topCount=count;\n    }\n  }\n  if(totalAlarms){\n    put('alarm-summary',topPath+' \xb7 '+topCount+' of '+totalAlarms+' extra suggestions');\n    $('alarm-summary').hidden=false;\n  }\n  let page=0, filtered=[];\n  const perPage=15;\n  function td(row,value,cls='') {\n    const cell=document.createElement('td');\n    cell.textContent=label(value);\n    if(cls)cell.className=cls;\n    row.append(cell);\n    return cell;\n  }\n  function hideDetail(){\n    $('detail').hidden=true;\n  }\n  function inspect(t) {\n    $('detail').hidden=false;\n    put('detail-title','Commit '+t.id);\n    const isHidden=t.hidden!=null;\n    const result=hiddenStatus(t);\n    put('detail-note',outcomes[result]+'. '+(t.alarm==null ?\n      'Intact replay issued no suggestion.' :\n      'Intact replay issued an extra suggestion, counted as an intact alert.'));\n    list('actual-files',t.files);\n    list('visible-files',isHidden?t.files.filter(f=>f!==t.hidden):[],\n      'No hidden-file trial: a single-file commit.');\n    put('detail-hidden',label(t.hidden));\n    put('detail-guess',label(t.guess));\n    put('detail-baseline',label(t.baseline));\n    put('detail-alarm',label(t.alarm));\n    $('detail').scrollIntoView?.({block:'nearest'});\n  }\n  function renderTable() {\n    const body=$('events-body');\n    body.replaceChildren();\n    const start=page*perPage;\n    const slice=filtered.slice(start,start+perPage);\n    for(const t of slice) {\n      const tr=document.createElement('tr');\n      td(tr,t.id,'commit');\n      td(tr,t.hidden,'path');\n      td(tr,t.guess,'path');\n      const status=hiddenStatus(t);\n      const hidden=td(tr,outcomes[status],'outcome');\n      hidden.dataset.status=status;\n      const alarm=td(tr,t.alarm==null?'Quiet':'Alert','outcome');\n      alarm.dataset.status=t.alarm==null?'quiet':'alarm';\n      const cell=td(tr,'');\n      const button=document.createElement('button');\n      button.type='button';\n      button.className='inspect';\n      button.textContent='Inspect \u2192';\n      button.setAttribute('aria-label','Inspect replay '+t.id);\n      button.onclick=()=>inspect(t);\n      cell.append(button);\n      body.append(tr);\n    }\n    if(!slice.length) {\n      const tr=document.createElement('tr'), cell=td(tr,'No replay events match the current filters.','no-matches');\n      cell.colSpan=6;\n      body.append(tr);\n    }\n    put('range',slice.length?(start+1)+'\u2013'+(start+slice.length)+' of '+filtered.length:'0 events');\n    $('prev').disabled=page===0;\n    $('next').disabled=start+slice.length>=filtered.length;\n  }\n  function filterTable() {\n    const choice=$('filter').value, q=$('search').value.toLowerCase().trim();\n    filtered=trials.filter(t=>{\n      if(choice==='alarm' && t.alarm==null) return false;\n      if(choice==='quiet' && t.alarm!=null) return false;\n      if(!['all','alarm','quiet'].includes(choice) && hiddenStatus(t)!==choice) return false;\n      return !q||[t.id,t.hidden,t.guess,t.baseline,t.alarm,...t.files].some(s=>s!=null&&s.toLowerCase().includes(q));\n    });\n    page=0;\n    hideDetail();\n    renderTable();\n  }\n  $('filter').onchange=filterTable;\n  $('search').oninput=filterTable;\n  $('clear-filters').onclick=()=>{\n    $('search').value='';\n    $('filter').value='all';\n    filterTable();\n  };\n  $('prev').onclick=()=>{if(page>0){--page;hideDetail();renderTable()}};\n  $('next').onclick=()=>{if((page+1)*perPage<filtered.length){++page;hideDetail();renderTable()}};\n  $('close').onclick=hideDetail;\n  filterTable();\n})();\n"}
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
        # Only the updated paths can move up. A masked patch hides at most
        # 11 names from the baseline, so a 12-entry leaderboard is sufficient.
        self.leaders = sorted(set(self.leaders).union(paths),
                              key=lambda path: (-self.freq[path], path))[:MAX_PATHS]
        for path in paths:
            self.receipts[path].append((commit, paths))
        for source, target in permutations(paths, 2):
            self.pairs[source][target] += 1
            if self.pairs[source][target] >= 4:
                self.usual[source].add(target)
        # A pair can gain confidence only when both paths change. Prune
        # declining pairs here, then reconsider them on their next co-edit.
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
    # A busy project's nearby files are often edited for unrelated reasons.
    # Do not put weak historical associations in the main staging panel.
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
            # One-off neighbors of busy files can dominate the replay cost.
            # Only a name match or a repeated edge can pass the support rule.
            possible = set(by_path)
            for source in staged:
                possible.update(self.pairs.repeated.get(source, ()))
            inventory = {path for path in possible if path in inventory}
        for pair in self.pairs.rank(staged, inventory, limit=None):
            target = pair["path"]
            match = by_path.pop(target, None)
            score = pair["score"]
            if match:
                # The two signals are correlated. Never interpret rank as odds.
                score += .6 * match["score"] * (1 - score)
                if pair["source"] == match["source"]:
                    pair["detail"] += "; " + match["detail"]
                else:
                    pair["detail"] += "; name matches another staged path"
            support = self.pairs.edges[pair["source"]][target][0]
            if automatic and (score < .50 or (support < 2 and not match)):
                continue
            # A single scaffolding commit doesn't make unrelated local edits
            # companions. Require a second observation or independent names.
            local_change = dirty is not None and target in dirty
            if dirty is not None and not match and support < 2:
                # A single *two-file* change still carries evidence if both
                # files are currently being edited. Ignore wider scaffolds.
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
                # The commit ID determines only which file to hide, never model inputs.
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
        # Do not throw away a qualified legacy model on repositories where the
        # new one is too noisy. Never combine warnings from different engines.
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
    # No label data in the HTML. Treat repository names as untrusted display text.
    data = {k:v for k,v in report.items() if k != "cases"}
    payload = json.dumps(data, ensure_ascii=True, separators=(",", ":")).replace("<", "\\u003c")
    return page.replace(marker, 'id="report">'+payload+'</script>')


def _report_print(*values):
    """Keep encodable report text and escape only encoding failures."""
    text = " ".join(map(str, values))
    encoding = getattr(sys.stdout, "encoding", None)
    errors = getattr(sys.stdout, "errors", None) or "strict"
    # Preserve the caller's explicit replacement or custom error policy.
    if encoding and errors in ("strict", "surrogateescape", "surrogatepass"):
        parts = []
        while True:
            try:
                text.encode(encoding, errors)
                break
            except UnicodeEncodeError as err:
                replacement, end = codecs.backslashreplace_errors(err)
                parts.extend((text[:err.start], replacement))
                text = text[end:]
        if parts:
            text = "".join(parts) + text
    print(text)


def display_commit(found):
    """Print what the commit would break. Return True if anything was said."""
    if "error" in found:
        _report_print("COMMIT CHECK\n  Not run:", ascii(found["error"]) + "\n")
        return True
    if not any(found.values()):
        return False
    _report_print("COMMIT CHECK")
    for label, rows in (("", found["warnings"]), ("note ", found["notes"])):
        for row in rows:
            where = ascii(row["importer"]) + f" line {row['line']}"
            if row["path"] != row["importer"]:
                where = ascii(row["path"]) + " needed by " + where
            _report_print(f"  {label}[{row['state']}] {where}: {row['detail']}")
    if not found["warnings"]:
        _report_print(f"  Nothing missing found in {found['checked']} checked file(s).")
    for row in found["skipped"]:
        _report_print("  Not checked:", ascii(row["path"]), f"({row['reason']})")
    if found["dynamic_imports"]:
        _report_print(f"  Not checked: {found['dynamic_imports']} import(s) with a computed name.")
    if found["unresolved_aliases"]:
        _report_print(f"  Not checked: {found['unresolved_aliases']} path alias(es) with no matching config.")
    _report_print()
    return True


def display(r, show_list=False):
    m = r["metrics"]
    heading = "OMITMETER" + (" / SYNTHETIC DEMO" if r["demo"] else "")
    found = r.get("missing")
    confirmed = {row["path"] for row in found.get("warnings", [])} if found else set()
    if found and display_commit(found) and not r["worktree"]:
        heading += " / HISTORY"
    if r["worktree"]:
        _report_print("INDEX CHECK")
        if not r["staged"]:
            _report_print("No files staged.")
        elif len(r["staged"]) > MAX_PATHS:
            _report_print("More than 12 staged paths: related files not checked.")
        elif not r["local_matches"]:
            _report_print("No related unstaged changes identified. Not a completeness guarantee.")
        for path in r["partial"]:
            _report_print("  [partially staged]", ascii(path))
        for row in r["local_matches"]:
            if row["path"] in confirmed:
                continue
            mark = "[new file]" if row.get("untracked") else "[unstaged change]"
            _report_print(" ", mark, ascii(row["path"]), "via", ascii(row["source"]) + ":", row["detail"])
        _report_print()
        heading += " / HISTORY"
    if "content" in r:
        heading += " / INDEX CONTENT"
    _report_print(heading, "·", r["verdict"].upper())
    if r["engine"] in {"content", "patterns"}:
        c = r["candidate"]
        _report_print("Check", ascii(c["path"]), "against", ascii(c["source"]))
    elif r["verdict"] == "review":
        c = r["candidate"]
        _report_print("Check", ascii(c["path"]), "alongside", ascii(c["source"]))
        _report_print(f"Co-edits: {c['support']}/{c['seen']} ({c['confidence']:.1%}), lift {c['lift']:.2f}x")
        _report_print("Together:", " ".join(c["evidence"]))
        _report_print("Apart:   ", " ".join(c["counterexamples"]) or "none observed")
    _report_print(r["reason"])
    if "content" in r:
        content = r["content"]
        _report_print(f"Examined {content['eligible_staged']}/{content['staged_total']} staged paths "
              f"and {content['inspected_files']} other index files.")
        for row in content["staged_conflicts"]:
            _report_print("  [already staged]", ascii(row["path"]) + ":", row["detail"])
        _report_print("Historical replay only (not the code checks):")
    if "pattern" in r:
        p = r["pattern"]["metrics"]
        _report_print(f"Raw pattern replay: {p['hits']}/{p['attempts']} correct vs "
              f"{p['baseline_hits']} popularity hits on those attempts, "
              f"{p['alarms']}/{p['controls']} intact alerts.")
        _report_print("Original history replay:")
    if r.get("ranked_failures"):
        _report_print("Using classic history; ranked checks failed: " + "; ".join(r["ranked_failures"]))
    displayed = {row["path"] for row in r["local_matches"]}
    manual = [row for row in r["review_list"] if show_list and row["path"] not in displayed
              and (r["verdict"] != "review" or row["path"] != r["candidate"]["path"])]
    if manual:
        _report_print("Manual review only (does not affect --check):")
        for row in manual:
            mark = "[unstaged change]" if row["unstaged"] else ""
            _report_print(" ", mark, ascii(row["path"]), "via", ascii(row["source"]) + ":", row["detail"])
    _report_print(f"Hidden recovery: {m['hits']}/{m['trials']} vs popularity {m['baseline_hits']}/{m['trials']} · {m['attempts']} guesses")
    _report_print(f"Intact alerts: {m['alarms']}/{m['controls']} · budget {r['budget']:.1%}")
    if "cases" in r:
        a = r["cases"]
        _report_print(f"Labeled raw alerts: {a['hits']}/{a['positive']} omissions found · {a['false_alerts']}/{a['negative']} complete patches flagged")


def check_content(repo, events, report, tracked):
    """Review the index, never uncommitted working-tree content or later commits."""
    staged = report["staged"]
    if not 1 <= len(staged) <= MAX_PATHS:
        raise ValueError("--content requires between 1 and 12 staged paths.")
    changes, files = contextio.read(repo, staged)
    prior = [row for row in events if 1 <= len(set(row["files"])) <= MAX_PATHS]
    # The inventory distinguishes an empty file from an actual deletion.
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
    # Don't ask for an edit to an importer that handles the error or may load
    # something else, or when the fix is to stage another file.
    found = report.get("missing", {})
    notes = [row for row in found.get("notes", []) if row["state"] in ("optional", "ambiguous")]
    if any(row["importer"] == top["path"] != row["path"] and row["state"] != "broken"
           for row in found.get("warnings", []) + notes):
        return
    # Prefer hard import, signature and path evidence. Weaker references need
    # a clear lead and independent historical evidence tying the same paths.
    strong = top["score"] >= .90
    supported = top["score"] >= .63 and (
        len(choices) == 1 or top["score"] - choices[1]["score"] >= .10
    ) and any(r["path"] == top["path"] and r["score"] >= .40 for r in report["review_list"])
    if not strong and not supported and top["score"] >= .40:
        # A weak reference by itself is not enough. Require the exact same
        # edge to dominate earlier edits, not just a similar filename.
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
    cli.add_argument("repo", nargs="?", type=Path, default=Path.cwd(),
                     help="local Git working tree to check (default: current directory)")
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
    # Every real-repository mode reads the normal checkout index. Git also
    # sets GIT_INDEX_FILE for commits and hooks, sometimes to a temporary index.
    # Do not silently report on another index or honor inherited Git overrides.
    if not args.demo and "GIT_INDEX_FILE" in os.environ:
        cli.error("GIT_INDEX_FILE is unsupported. Run a separate direct check from a clean shell "
                  "using the normal checkout index, not from a hook or alternate-index workflow.")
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
            # Never train on new files or let them affect a blocking verdict.
            # Only include unambiguous companions, not the whole untracked tree.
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
                _report_print("Saved", ascii(str(args.html)), "· private paths and commit IDs may be present")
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
