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
