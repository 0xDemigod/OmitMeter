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

from gitio import _excludes, _git, _head, _worktree, untracked_paths
import contextio
import needs
import pyimports
import jsimports
import pyrefs
import jsrefs
import pymembers
import jsmembers
import manifests
import supply
import pages
import references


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
