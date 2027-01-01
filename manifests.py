"""Files and Python modules named in package.json, tsconfig.json, pyproject.toml and similar files.

Only values that the documentation of the tool calls a path or a module count.
"""
import collections
import functools
import itertools
import json
import posixpath
import re

import jsimports
import needs
import pyimports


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
