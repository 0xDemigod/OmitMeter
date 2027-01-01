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
