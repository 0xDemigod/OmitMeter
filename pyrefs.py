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

import needs
import pyimports
import pymembers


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
