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
