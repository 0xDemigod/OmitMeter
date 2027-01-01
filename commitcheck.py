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

from gitio import _excludes, _git, _head, _worktree, untracked_paths
import contextio
import pyimports
import jsimports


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
