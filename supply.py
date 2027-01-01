"""Signs that something the commit lacks is made, installed or supplied in another way.

A file with such a sign is a note. Nobody can tell from the files alone that it was forgotten.
"""
import ast
from functools import cached_property
import posixpath
import re

from gitio import _git
import jsimports
import jsrefs
import pyimports
import pymembers
import jsmembers
import manifests
import needs
import pyrefs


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
