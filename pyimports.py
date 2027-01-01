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
