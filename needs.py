"""What a file needs besides its plain imports, as far as its text says so."""
import itertools
import re
from typing import NamedTuple


_INTERPRETER = re.compile(r"(?P<python>(?:python|pypy)[\d.]*w?)|(?P<shell>bash|sh|zsh)"
                          r"|(?P<watcher>nodemon|ts-node-dev|tsnd)"
                          r"|(?P<other>node|nodejs|tsx|ts-node(?:-esm|-script)?|babel-node|vite-node|bun|deno|ruby|perl)")
_BEFORE_PROGRAM = re.compile(r"[A-Za-z_]\w*=.*|(?:\S*/)?env|cross-env|exec|npx", re.S)
_RUNS_ANOTHER = {"dotenv", "dotenvx", "env-cmd", "c8", "nyc"}
_BUILDS = re.compile(r"(?:^|[\s/:._-])(?:build|bundle|compile|generate|gen|codegen|export|make|package(?!(?:-lock)?\.json)|pack|prepare|tsc"
                     r"|webpack|rollup|vite|esbuild|parcel|babel|sass|prisma|install)(?:$|[\s:._-])")
_PROGRAM = re.compile(r"(?:[A-Za-z_]\w*=\S*\s+|(?:cross-)?env\s+)*(?:npm|npx|pnpm|pnpx|yarn|bunx?|deno|node|make|cmake|gulp|grunt"
                      r"|lerna|nx|turbo|tsc|webpack|rollup|vite|esbuild|parcel|babel|sass|prisma|go|cargo|dotnet|docker"
                      r"|python[\d.]*|bash|sh)\s")
# Commands that leave files alone, if nothing else writes their output to one.
_LEAVES_FILES = re.compile(r"(?:\S*/)?(?:git(?:\.exe)?(?:\s+(?:-[Cc]\s+\S+|--\S+))*\s+(?:add|blame|branch|cat-file|commit|config|describe|diff"
                           r"|fetch|for-each-ref|grep|init|log|ls-\w+|merge-base|push|remote|rev-\w+|shortlog|show|status|tag)"
                           r"|chmod|chown)(?!\S)(?:(?!\s--?(?:output|file|f)\b)[^>|&;])*")
# Words in the name of a function that runs the command it is given.
_RUNNERS = {"run", "exec", "execa", "execute", "sh", "shell", "bash", "cmd", "command", "spawn", "system", "call", "invoke",
            "launch", "popen", "start", "local", "sudo"}
# After these options the next word is a value. It would look like the script.
_TAKES_A_VALUE = {
    "python": re.compile(r"-[A-Za-z]*[WX]"),
    "shell": re.compile(r"-[A-Za-z]*[oO]|--rcfile|--init-file"),
    "watcher": re.compile(r"-[weidsrP]|--(?:watch|ext|ignore|delay|signal|config|cwd|require|project|ignore-watch|interval"
                          r"|debounce|compiler)"),
    "other": re.compile(r"-[rCDIOP]|--(?:require|import|(?:experimental-)?loader|conditions|env-file(?:-if-exists)?"
                        r"|watch-path|test-reporter(?:-destination)?|project|tsconfig|preload|cwd|config(?:-file)?|env-name"
                        r"|compiler(?:-?[oO]ptions)?|ignore(?:-?[dD]iagnostics)?|presets|plugins|extensions|only)"),
}
_COMMANDS = {"bun": ("run", "build"), "deno": ("run", "compile"), "tsx": ("watch",)}
_TAKES_CODE = {
    "python": re.compile(r"-[A-Za-z]*c"),
    "shell": re.compile(r"-[A-Za-z]*c"),
    "watcher": re.compile(r"(?!)"),
    "other": re.compile(r"-[a-z]*[cep]|--eval|--print"),
}
_TAKES_A_MODULE = re.compile(r"-[A-Za-z]*m")


class File(NamedTuple):
    """A file named by its path. One of `paths` is enough."""
    line: int
    paths: tuple
    text: str
    verb: str = "names"
    optional: bool = False
    certain: bool = True
    library: str = ""  # the top-level module of the function that reads it
    leftover: bool = False  # nothing may use this entry
    by_name: bool = False  # only a tool that loads the package by its name uses this entry

    @property
    def what(self):
        return f"{self.verb} {self.text!r}"

    @property
    def spec(self):
        return self.text


class Dotted(NamedTuple):
    """A Python module, or something inside one, named in a string."""
    line: int
    name: str
    text: str
    optional: bool = False
    certain: bool = True
    runs: bool = False  # as a program, for which a package needs a __main__.py

    @property
    def what(self):
        return f"names {self.text!r}"

    @property
    def spec(self):
        return self.text


class Template(NamedTuple):
    """A template looked up by name, in `folders` if the code says where.

    `place` is the name of the folders that hold such files: templates, static or templatetags.
    """
    line: int
    name: str
    folders: tuple = ()
    optional: bool = False
    verb: str = "renders"
    place: str = "templates"

    @property
    def what(self):
        return f"{self.verb} {self.name!r}"

    @property
    def spec(self):
        return self.name


class Pattern(NamedTuple):
    """A computed import. "*" stands for a part that is not known."""
    line: int
    path: str
    text: str

    @property
    def what(self):
        return f"loads {self.text}"

    @property
    def spec(self):
        return self.text


class Use(NamedTuple):
    """A member of something another module defines, or a call to it."""
    line: int
    owners: tuple
    member: str
    given: object
    optional: bool

    @property
    def what(self):
        name = self.owners[0][-1]
        return ("uses " if self.given is None else "calls ") + repr(f"{name}.{self.member}" if self.member else name)

    @property
    def spec(self):
        return self.owners[0][-2]


class Found(NamedTuple):
    refs: tuple = ()
    files: tuple = ()
    dotted: tuple = ()
    templates: tuple = ()
    patterns: tuple = ()
    roots: tuple = ()
    dynamic: int = 0
    last_roots: tuple = ()


def builds(line):
    """Does a command line look like one that writes files for other programs?"""
    return _BUILDS.search(line) is not None


def leaves_files_alone(line):
    return _LEAVES_FILES.fullmatch(line) is not None


def runs_commands(name):
    """Does a function with this name run the command line it is given?"""
    return not _RUNNERS.isdisjoint(word.lower() for word in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", name))


def is_command(text):
    """Is this a command line, even if nobody knows the function that gets it?"""
    return _PROGRAM.match(text) is not None


def _program(word):
    return (word or "").rpartition("/")[2].removesuffix(".exe")


def is_interpreter(word):
    return _INTERPRETER.fullmatch(_program(word)) is not None


def command(words):
    """What a command line starts: ("file", path), ("module", name) or None.

    A word that is not known is None.
    """
    words = list(words)
    while words and words[0] is not None and _BEFORE_PROGRAM.fullmatch(words[0]):
        del words[0]
    if not words or words[0] is None:
        return None
    program = _program(words[0])
    if program in _RUNS_ANOTHER:
        words = list(itertools.dropwhile(lambda word: not _INTERPRETER.fullmatch(_program(word)), words))
        return command(words)
    match = _INTERPRETER.fullmatch(program)
    if not match:
        return ("file", words[0]) if "/" in words[0][1:] and words[0][0] not in "/~" else None
    kind, i, commands = match.lastgroup, 1, _COMMANDS.get(program, ())
    while i < len(words):
        word = words[i]
        if word in (None, "-") or _TAKES_CODE[kind].fullmatch(word):
            return None
        if kind == "python" and _TAKES_A_MODULE.fullmatch(word):
            return ("module", words[i + 1]) if i + 1 < len(words) and words[i + 1] else None
        if kind == "watcher" and word in ("-x", "--exec"):
            return command([*(words[i + 1] or "").split(), *words[i + 2:]]) if i + 1 < len(words) else None
        if _TAKES_A_VALUE[kind].fullmatch(word):
            i += 2
        elif word.startswith("-"):
            i += 1
        elif word in commands:
            i, commands = i + 1, ()
        else:
            return "file", word
    return None
