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

import jsimports
import needs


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
