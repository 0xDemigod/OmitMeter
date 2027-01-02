"""Static imports and exports of JavaScript and TypeScript. Nothing is executed.

This is a lexer, not a full parser. It skips comments, strings, template
text, regular expressions and JSX text, then reads module syntax from what is
left. Anything it cannot list for certain makes a module's exports "open".
"""
from bisect import bisect_right
import fnmatch
import json
import posixpath
import re
from typing import NamedTuple, Optional


SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts")
_RESOLVE = (".ts", ".tsx", ".d.ts", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts",
            ".json", ".vue", ".svelte")
_MAPPED = {".js": (".ts", ".tsx", ".d.ts"), ".jsx": (".tsx",),
           ".mjs": (".mts", ".d.mts"), ".cjs": (".cts", ".d.cts")}
_BEFORE_EXPRESSION = frozenset("return typeof instanceof in of new delete void throw case "
                               "do else yield await default".split())
_CONTINUES = ("in", "instanceof", "of", "as", "satisfies")
_STATEMENTS = {"const", "let", "var", "import", "export", "return", "function", "class"}
# Questions whether a file is there.
_PRESENCE = {"existsSync", "exists", "pathExists", "pathExistsSync", "access", "accessSync", "statSync", "lstatSync"}
_ON_PROMISES = {"then", "catch", "finally"}
_LONGEST_QUESTION = 60  # tokens
_OPENING = {"(", "[", "{", "${"}
_BRACKETS = _OPENING | {")", "]", "}"}
_TOKEN = re.compile(r"""\s*(?:
      (?P<comment>//[^\n]*|/\*.*?(?:\*/|\Z))
    | (?P<str>'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*")
    | (?P<num>\.?\d[\w.]*)
    | (?P<name>(?:[^\W\d]|[$\#])[\w$]*)
    | (?P<punct>=>|\.\.\.|\?\.|&&|\|\||\+\+|--|\S)
)""", re.S | re.X)
_NEEDS_CONTEXT = frozenset("`{}<'\"/")
_REGEX = re.compile(r"/(?![*/])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/[A-Za-z]*")
_JSX_NAME = re.compile(r"[A-Za-z_$][\w$.:-]*")
_JSX_GAP = re.compile(r"(?:\s+|//[^\n]*|/\*.*?\*/)*", re.S)
_JSX_TYPES = re.compile(r"<(?:=>|[^<>{}]|<(?:=>|[^<>{}])*>)*>")
_JSX_CLOSE = re.compile(r"</\s*([\w$.:-]*)\s*>")
_LONGEST_LITERAL = 5000
# Conditions of `exports` and `imports` that Node, bundlers or other runtimes document.
_CONDITIONS = {"node", "node-addons", "browser", "development", "production", "default", "import", "require", "module",
               "module-sync", "deno", "bun", "worker", "workerd", "edge-light", "react-native", "react-server", "electron"}
_COMPILES = re.compile(r"\b(?:babel|swc|sucrase)\s+(?:\./)?([\w@.][\w@./-]*?)/?\s(?:[^;&|]{0,300}\s)?(?:--out-dir|-d)[\s=]\s*(?:\./)?([\w@.][\w@./-]*?)/?(?=[\s;&|]|$)")
_OUTPUT_FOLDERS = {"dist", "build", "lib", "out", "es", "esm", "cjs", "umd", "module", "commonjs", "types"}
_OUTPUT_KIND = re.compile(r"\.(?:esm|cjs|umd|es|module|min|browser|node|prod|production|dev|development)$")
_SCRIPT_SUFFIX = re.compile(r"(?:\.d)?\.[cm]?[jt]sx?$")
_BUILT_IN = frozenset("assert async_hooks buffer child_process cluster console constants crypto dgram diagnostics_channel "
                      "dns domain events fs http http2 https inspector module net os path perf_hooks process punycode "
                      "querystring readline repl stream string_decoder timers tls trace_events tty url util v8 vm wasi "
                      "worker_threads zlib assert/strict dns/promises fs/promises inspector/promises path/posix path/win32 "
                      "readline/promises stream/consumers stream/promises stream/web timers/promises util/types".split())
# A string or comment that never ends is read to the end of the text, and only once.
_JSON_STRING = r'("(?:\\.|[^"\\])*(?:"|\\?\Z))'
_JSON_COMMENT = re.compile(_JSON_STRING + r"|//[^\n]*|/\*.*?(?:\*/|\Z)", re.S)
_JSON_COMMA = re.compile(_JSON_STRING + r"|,(?=\s*[}\]])", re.S)
_DEEPEST_CONFIG = 20
_PLATFORMS = ("ios", "android", "native", "web", "windows", "macos")


class Token(NamedTuple):
    kind: str
    value: str
    line: int


class Ref(NamedTuple):
    line: int
    spec: str
    names: tuple
    optional: bool
    types_only: bool = False
    attribute: bool = False
    required: Optional[bool] = False  # by require(). None for import(), which a compiler may turn into require().


class Module(NamedTuple):
    refs: list
    names: frozenset
    stars: tuple
    open: bool
    dynamic: int


class _TooCostly(Exception):
    """Reading this file would take far longer than its size suggests."""


class _Lexer:
    def __init__(self, text, jsx):
        self.text = text
        self.jsx = jsx
        self.steps = 4 * len(text) + 100_000
        self.not_elements = set()
        self.tokens = []
        self.breaks = [m.start() for m in re.finditer("\n", text)]

    def add(self, kind, value, position):
        self.tokens.append(Token(kind, value, bisect_right(self.breaks, position - 1) + 1))

    def spend(self, steps):
        self.steps -= steps
        if self.steps < 0:
            raise _TooCostly

    def after_condition(self):
        """Does the last `)` close `if (...)`, `while (...)` or `for (...)`?"""
        depth = 0
        for i in range(len(self.tokens) - 1, 0, -1):
            self.spend(1)
            value = self.tokens[i].value if self.tokens[i].kind == "punct" else ""
            depth += (value == ")") - (value == "(")
            if not depth:
                return (self.tokens[i - 1].value in ("if", "while", "for", "with")
                        and _value(self.tokens, i - 2) != ".")
        return False

    def regex(self, position):
        match = _REGEX.match(self.text, position, position + _LONGEST_LITERAL)
        if not match:
            self.spend(min(_LONGEST_LITERAL, self.line_end(position) - position))
        return match

    def line_end(self, position):
        i = bisect_right(self.breaks, position)
        return self.breaks[i] if i < len(self.breaks) else len(self.text)

    def expression_next(self):
        if not self.tokens:
            return True
        kind, value, _ = self.tokens[-1]
        if kind == "punct":
            return self.after_condition() if value == ")" else value != "]"
        return kind == "name" and value in _BEFORE_EXPRESSION

    def read(self, position=0, closing=False):
        depth = 0
        text, tokens, breaks = self.text, self.tokens, self.breaks
        while True:
            match = _TOKEN.match(text, position)
            if not match:
                return len(text)
            self.spend(1)
            kind = match.lastgroup
            position = match.start(kind)
            char = text[position]
            if kind == "comment":
                position = match.end()
                continue
            if char not in _NEEDS_CONTEXT:
                tokens.append(Token(kind, match.group(kind), bisect_right(breaks, position - 1) + 1))
                position = match.end()
                continue
            if char == "`":
                position = self.template(position)
                continue
            if char == "{":
                depth += 1
            elif char == "}":
                if closing and not depth:
                    return position + 1
                depth -= 1
            elif char == "<" and self.jsx and self.expression_next():
                end = self.element(position)
                if end:
                    self.add("str", "", position)
                    position = end
                    continue
            elif char == "/" and self.expression_next():
                regex = self.regex(position)
                if regex:
                    self.add("regex", "", position)
                    position = regex.end()
                    continue
            if kind == "str":
                self.add("str", match.group(kind)[1:-1], position)
            else:
                if char in "'\"":
                    self.spend(self.line_end(position) - position)
                self.add(kind, match.group(kind), position)
            position = match.end()

    def template(self, start):
        """Read `text ${expression} text`. In the last token NUL stands for each expression."""
        position = begin = start + 1
        parts = []
        while position < len(self.text):
            if self.text[position] == "\\":
                position += 2
            elif self.text[position] == "`":
                parts.append(self.text[begin:position])
                self.add("template" if len(parts) > 1 else "str", "\0".join(parts), start)
                return position + 1
            elif self.text.startswith("${", position):
                parts.append(self.text[begin:position])
                self.add("punct", "${", position)
                position = begin = self.read(position + 2, closing=True)
                self.add("punct", "}", position)
            else:
                position += 1
        return position

    def element(self, start):
        """Skip one JSX element, keeping tokens from {expressions}."""
        if start in self.not_elements:
            return None
        mark = len(self.tokens)
        end = self._element(start)
        if not end:
            del self.tokens[mark:]
            self.not_elements.add(start)
        return end

    def expression(self, position):
        """Read a {JSX expression} whose brace is at `position`."""
        self.add("punct", "(", position)
        position = self.read(position + 1, closing=True)
        self.add("punct", ")", position)
        return position

    def _element(self, start):
        text = self.text
        if text.startswith("<>", start):
            return self.children(start + 2, "")
        name = _JSX_NAME.match(text, start + 1)
        if not name:
            return None
        position = name.end()
        if text.startswith("<", position):
            arguments = _JSX_TYPES.match(text, position, position + _LONGEST_LITERAL)
            if not arguments:
                return None
            position = arguments.end()
        while True:
            position = _JSX_GAP.match(text, position).end()
            if text.startswith("/>", position):
                return position + 2
            if text.startswith(">", position):
                return self.children(position + 1, name.group())
            if text.startswith("{", position):
                position = self.expression(position)
                continue
            attribute = _JSX_NAME.match(text, position)
            if not attribute or attribute.group() == "extends":
                return None
            position = _JSX_GAP.match(text, attribute.end()).end()
            if not text.startswith("=", position):
                continue
            position = _JSX_GAP.match(text, position + 1).end()
            quote = text[position:position + 1]
            if quote in ("'", '"'):
                position = text.find(quote, position + 1) + 1
            elif quote == "{":
                position = self.expression(position)
            elif quote == "<":
                position = self.element(position)
            else:
                return None
            if not position:
                return None

    def children(self, position, name):
        text = self.text
        while position < len(text):
            self.spend(1)
            if text[position] == "{":
                position = self.expression(position)
            elif text.startswith("</", position):
                close = _JSX_CLOSE.match(text, position)
                return close.end() if close and close.group(1) == name else None
            elif text[position] == "<":
                position = self.element(position)
                if not position:
                    return None
            else:
                position += 1
        return None


def tokenize(text, jsx=False):
    lexer = _Lexer(text, jsx)
    lexer.read()
    return lexer.tokens


def _value(tokens, i):
    return tokens[i].value if 0 <= i < len(tokens) else ""


def _string(tokens, i):
    return tokens[i].value if 0 <= i < len(tokens) and tokens[i].kind == "str" else None


def _closings(tokens):
    """Where each opening bracket is closed. One that stays open ends with the file."""
    found, opened = {}, []
    for i, (kind, value, _) in enumerate(tokens):
        if value in _BRACKETS and kind == "punct":
            if value in _OPENING:
                opened.append(i)
            elif opened:
                found[opened.pop()] = i
    found.update(dict.fromkeys(opened, len(tokens)))
    return found


def _braced(tokens, i):
    """Read {a, type b as c} from the opening brace. Return pairs and the end."""
    pairs, segment = [], []
    i += 1
    while i < len(tokens) and _value(tokens, i) not in ("{", "}"):
        if tokens[i].value == "," and tokens[i].kind == "punct":
            pairs.append(segment)
            segment = []
        else:
            segment.append(tokens[i].value)
        i += 1
    pairs.append(segment)
    result = []
    for words in pairs:
        if len(words) > 1 and words[0] == "type" and words[1] != "as":
            words = words[1:]
        if words:
            result.append((words[0], words[-1]))
    return result, i + 1 if _value(tokens, i) == "}" else i


def _only_types(tokens, i):
    """Is every name in {type A, type B as C} marked `type`?"""
    if _value(tokens, i) != "{":
        return False
    while _value(tokens, i) in ("{", ","):
        if _value(tokens, i + 1) == "}":
            break
        if _value(tokens, i + 1) != "type" or _value(tokens, i + 2) in ("as", ",", "}"):
            return False
        i += 2
        while i < len(tokens) and _value(tokens, i) not in (",", "}"):
            i += 1
    return True


def _has_own_require(tokens):
    """A bundle passes each module its own `require(require, module, exports)`."""
    opening = ["function", "(", "require", ",", "module"]
    return any(token.value == "function" and [t.value for t in tokens[i:i + 5]] == opening
               for i, token in enumerate(tokens))


def _import_clause(tokens, i):
    """Names of `import <clause> from "x"`; i points just after `import`."""
    names, namespace = [], None
    if _value(tokens, i) == "type" and _value(tokens, i + 1) not in ("from", ",", "="):
        i += 1
    if i < len(tokens) and tokens[i].kind == "name" and _value(tokens, i) != "from":
        names.append("default")
        i += 1
        if _value(tokens, i) == ",":
            i += 1
    if _value(tokens, i) == "*" and _value(tokens, i + 1) == "as":
        namespace = _value(tokens, i + 2)
        i += 3
    elif _value(tokens, i) == "{":
        pairs, i = _braced(tokens, i)
        names.extend(original for original, _ in pairs)
    if _value(tokens, i) == "from" and _string(tokens, i + 1) is not None:
        return _string(tokens, i + 1), tuple(names), namespace, i + 1
    return None, (), None, i


def _ends_statement(tokens, i):
    """Does a line break before token i end the statement, as in `let a, b`?"""
    before, token = tokens[i - 1], tokens[i]
    if before.line == token.line or token.kind != "name" or token.value in _CONTINUES:
        return False
    if before.kind == "punct":
        return before.value in (")", "]", "}")
    return before.value not in _BEFORE_EXPRESSION


def _declarators(tokens, i, closings):
    """Names in `a = 1, b: T = 2` from token i, or None when one is destructured."""
    names, start, j = [], True, i
    while j < len(tokens):
        kind, value, line = tokens[j]
        value = value if kind != "str" else ""
        statement = value in (";", "export") or (
            value == "import" and _value(tokens, j + 1) not in ("(", "."))
        if statement or value in (")", "]", "}") or (j > i and _ends_statement(tokens, j)):
            break
        if start and value in ("{", "["):
            return None
        # Type arguments contain commas too: `Map<string, number>`.
        if start and kind == "name":
            following = _value(tokens, j + 1)
            alone = j + 1 == len(tokens) or tokens[j + 1].line > line
            if alone or following in ("=", ":", ",", ";", "!"):
                names.append(value)
        start = value == ","
        j = closings.get(j, j) + 1
    return names


def _declared(tokens, i, closings):
    """Names introduced by `export <declaration>`, or None when unclear."""
    while _value(tokens, i) in ("declare", "abstract", "async"):
        i += 1
    keyword = _value(tokens, i)
    if keyword == "const" and _value(tokens, i + 1) == "enum":
        keyword, i = "enum", i + 1
    if keyword == "function":
        i += 2 if _value(tokens, i + 1) == "*" else 1
        return [_value(tokens, i)]
    if keyword in ("class", "interface", "type", "enum", "namespace", "module", "import"):
        return [_value(tokens, i + 1)]
    if keyword not in ("const", "let", "var"):
        return None
    return _declarators(tokens, i + 1, closings)


def _object_keys(tokens, i, closings):
    """Keys of the literal opening at i, or None when it has computed or spread keys."""
    keys, start, end = [], True, closings[i]
    i += 1
    while i < end:
        kind, value, _ = tokens[i]
        if start and kind not in ("name", "str"):
            return None
        if start and (value not in ("get", "set", "async") or _value(tokens, i + 1) in (":", ",", "(", "}")):
            keys.append(value)
            start = False
        elif kind == "punct" and value == ",":
            start = True
        i = closings.get(i, i) + 1
    return keys if end < len(tokens) else None


def _commonjs(tokens, i, closings):
    """Names assigned at an `exports` or `module.exports` token, or None when unclear."""
    whole = tokens[i].value == "module"
    if whole and _value(tokens, i + 2) != "exports":
        return []
    j = i + 3 if whole else i + 1
    if _value(tokens, j) == ".":
        assigned = _value(tokens, j + 2) == "=" != _value(tokens, j + 3)
        return [_value(tokens, j + 1)] if assigned else []
    if _value(tokens, j) != "=" or _value(tokens, j + 1) == "=":
        return None
    if not whole:
        return []
    return _object_keys(tokens, j + 1, closings) if _value(tokens, j + 1) == "{" and j + 1 in closings else None


def _required_names(tokens, i):
    """Names and local variable of `const <pattern> = require(...)`, or `require(...).name`."""
    if _value(tokens, i + 4) == "." and i + 5 < len(tokens) and tokens[i + 5].kind == "name":
        return (_value(tokens, i + 5),), None
    if _value(tokens, i - 1) != "=" or _value(tokens, i + 4) in ("?.", "(", "["):
        return (), None
    if tokens[i - 2].kind == "name" and _value(tokens, i - 3) in ("const", "let", "var"):
        return (), i - 2
    start = i - 3
    while start > 0 and tokens[start].kind in ("name", "punct") and tokens[start].value not in "{}=;":
        start -= 1
    if _value(tokens, i - 2) != "}" or _value(tokens, start) != "{":
        return (), None
    return tuple(name for name, _ in _braced(tokens, start)[0] if name != "..."), None


def _namespace_uses(tokens, namespaces):
    """`ns.name` reads, only when ns is never used in any other way."""
    refs, positions = [], {}
    for i, token in enumerate(tokens):
        if token.kind == "name" and token.value in namespaces:
            positions.setdefault(token.value, []).append(i)
    for local, (spec, optional, clause, required) in namespaces.items():
        uses, safe, assigned = [], True, set()
        for i in positions.get(local, ()):
            token = tokens[i]
            if i == clause or _value(tokens, i - 1) in (".", "?."):
                continue
            if _value(tokens, i + 1) in (".", "?.") and i + 2 < len(tokens) and tokens[i + 2].kind == "name":
                name = tokens[i + 2].value
                uses.append(Ref(token.line, spec, (name,), optional, attribute=True, required=required))
                if _value(tokens, i + 3) == "=" != _value(tokens, i + 4):
                    assigned.add(name)
            else:
                safe = False
        if safe:
            refs.extend(use for use in uses if use.names[0] not in assigned)
    return refs


def _handled(tokens, i, closings):
    """Does .catch(), or a second function for .then(), follow the import() that ends at token i?"""
    while _value(tokens, i + 1) in (".", "?.") and _value(tokens, i + 2) in _ON_PROMISES and _opens_call(tokens, i + 3):
        word, at, i = _value(tokens, i + 2), i + 4, closings[i + 3]
        if word == "catch":
            return True
        while word == "then" and at < i:
            if tokens[at][:2] == ("punct", ",") and _value(tokens, at + 1) != ")":
                return True
            at = closings.get(at, at) + 1
    return False


def _opens_call(tokens, i):
    return i < len(tokens) and tokens[i][:2] == ("punct", "(")


def _answer(tokens, i):
    """The variable in `const found = existsSync(path)`, where token i is the call, or None."""
    for at in range(i - 1, max(i - _LONGEST_QUESTION, 0), -1):
        value = _value(tokens, at)
        if value == "=":
            return _value(tokens, at - 3 if _value(tokens, at - 2) == ":" else at - 1)
        if value in (";", "{", "}") or value in _STATEMENTS:
            return None
    return None


def _asks_first(tokens, i, closings, answers):
    """Does the statement before token i ask whether a file is there, or test a variable with the answer?"""
    for at in range(i - 1, max(i - _LONGEST_QUESTION, -1), -1):
        value = _value(tokens, at)
        if value in _PRESENCE and _opens_call(tokens, at + 1) and closings[at + 1] < i:
            return True
        if value in answers and tokens[at].kind == "name" and _value(tokens, at + 1) in (")", "&&", "||", "?"):
            return True
        if value in (";", "{", "}") or value in _STATEMENTS:
            return False
    return False


def _after_decorator(tokens, i):
    """Does token i follow `@name` or `@name.member`?"""
    i -= 1
    while _value(tokens, i - 1) == ".":
        i -= 2
    return _value(tokens, i - 1) == "@"


def read_tokens(path, text):
    """Return the tokens, or None for bundles and for text that is too deeply nested."""
    try:
        tokens = tokenize(text.removeprefix("\ufeff"), not path.endswith((".ts", ".mts", ".cts")))
    except (RecursionError, _TooCostly):
        return None
    return None if _has_own_require(tokens) else tokens


def parse(path, text):
    tokens = read_tokens(path, text)
    return None if tokens is None else module(path, tokens)


def module(path, tokens):
    refs, names, stars, namespaces = [], set(), [], {}
    unclear = path.endswith((".d.ts", ".d.mts", ".d.cts"))
    dynamic = 0
    # Blocks around a token, and how many of them cope without the file.
    blocks, asked, coping = [], False, 0
    closings, answers = _closings(tokens), set()
    for i, token in enumerate(tokens):
        if token.kind == "punct":
            if token.value in ("{", "${"):
                before = _value(tokens, i - 1)
                asks = before == ")" and _asks_first(tokens, i - 1, closings, answers)
                blocks.append(before == "try" or asks or (before == "else" and asked))
                coping += blocks[-1]
            elif token.value == "}" and blocks:
                asked = blocks.pop()
                coping -= asked
            continue
        if token.value in _PRESENCE and _opens_call(tokens, i + 1):
            answers.add(_answer(tokens, i))
        if token.kind != "name" or _value(tokens, i - 1) in (".", "?."):
            continue
        word, after = token.value, _value(tokens, i + 1)
        if word in ("import", "export") and after != "(" and i:
            # Module syntax starts a statement. Anything else is stray text.
            previous = tokens[i - 1]
            if (previous.line == token.line and previous.value not in (";", "}", "{", ")")
                    and not _after_decorator(tokens, i)):
                continue
        optional = coping > 0

        def ref(spec, wanted=(), types_only=False):
            required = word == "require" or (None if after == "(" else False)
            refs.append(Ref(token.line, spec, wanted, optional, types_only, required=required))

        if word in ("import", "require") and after == "(":
            optional = optional or _asks_first(tokens, i, closings, answers) or _handled(tokens, i + 3, closings)
            spec = _string(tokens, i + 2)
            if spec is not None and _value(tokens, i + 3) in (")", ","):
                wanted, local = _required_names(tokens, i) if word == "require" else ((), None)
                ref(spec, wanted)
                if local is not None:
                    namespaces[tokens[local].value] = (spec, optional, local, word == "require")
            elif _value(tokens, i + 2) != ")":
                dynamic += 1
        elif word == "import":
            if _string(tokens, i + 1) is not None:
                ref(_string(tokens, i + 1))
            elif after != ".":
                spec, wanted, namespace, end = _import_clause(tokens, i + 1)
                if spec is not None:
                    ref(spec, wanted, _only_types(tokens, i + 1)
                        or (after == "type" and _value(tokens, i + 2) != "from"))
                    if namespace:
                        namespaces[namespace] = (spec, optional, end - 2, False)
        elif word == "export":
            j = i + 2 if after == "type" and _value(tokens, i + 2) in ("{", "*") else i + 1
            head = _value(tokens, j)
            if head == "*":
                if _value(tokens, j + 1) == "as":
                    names.add(_value(tokens, j + 2))
                    j += 2
                    star = False
                else:
                    star = True
                if _value(tokens, j + 1) == "from" and _string(tokens, j + 2) is not None:
                    ref(_string(tokens, j + 2), (), after == "type")
                    if star:
                        stars.append(_string(tokens, j + 2))
            elif head == "{":
                pairs, end = _braced(tokens, j)
                names.update(alias for _, alias in pairs)
                if _value(tokens, end) == "from" and _string(tokens, end + 1) is not None:
                    ref(_string(tokens, end + 1), tuple(original for original, _ in pairs),
                        after == "type" or _only_types(tokens, j))
            elif head == "default":
                names.add("default")
            elif head in ("=", "as"):
                unclear = True
            else:
                declared = _declared(tokens, j, closings)
                if declared is None:
                    unclear = True
                else:
                    names.update(declared)
        elif word == "exports" or (word == "module" and after == "."):
            assigned = _commonjs(tokens, i, closings)
            names.add("default")
            unclear |= assigned is None
            names.update(assigned or ())
        elif word == "module" and after == "[":
            unclear = True
        elif word == "declare" and after in ("module", "global", "namespace"):
            unclear = True
    refs.extend(_namespace_uses(tokens, namespaces))
    return Module(refs, frozenset(names), tuple(stars), unclear, dynamic)


def _tiers(base, directory_only, entry):
    index = [[posixpath.join(base, "index" + suffix) for suffix in _RESOLVE]]
    if directory_only:
        return entry + index
    tiers = [[base]]
    stem, suffix = posixpath.splitext(base)
    if suffix in _MAPPED:
        tiers.append([stem + other for other in _MAPPED[suffix]])
    tiers.append([base + other for other in _RESOLVE])
    return tiers + entry + index


def _join(directory, spec):
    path = posixpath.normpath(posixpath.join(directory, spec))
    return None if path == ".." or path.startswith(("../", "/")) else ("" if path == "." else path)


def load_jsonc(text):
    """tsconfig allows comments and trailing commas."""
    plain = _JSON_COMMENT.sub(lambda m: m.group(1) or " ", text.removeprefix("\ufeff"))
    plain = _JSON_COMMA.sub(lambda m: m.group(1) or "", plain)
    try:
        value = json.loads(plain)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _with_references(config, read):
    """A config's options, then those of configs beside it that it references."""
    configs, known = [config], {}
    references = load_jsonc(read(config) or "").get("references")
    for reference in references if isinstance(references, list) else []:
        path = reference.get("path") if isinstance(reference, dict) else None
        target = _join(posixpath.dirname(config), path) if isinstance(path, str) else None
        if target and target.endswith(".json") and posixpath.dirname(target) == posixpath.dirname(config):
            configs.append(target)
    return [_options(path, read, known) for path in dict.fromkeys(configs)]


def aliases(importer, read):
    """baseUrl and paths from the nearest tsconfig.json or jsconfig.json."""
    directory = posixpath.dirname(importer)
    while True:
        for name in ("tsconfig.json", "jsconfig.json"):
            config = posixpath.join(directory, name)
            if read(config) is not None:
                return _with_references(config, read)
        if not directory:
            return []
        directory = posixpath.dirname(directory)


def _options(config, read, known, depth=0):
    """baseUrl, paths and the folder where paths start. `known` keeps them for each config that was read."""
    if config in known or depth > _DEEPEST_CONFIG:
        return known.get(config, (None, {}, ""))
    known[config] = None, {}, ""  # what a config gets from extending itself
    data = load_jsonc(read(config) or "")
    directory = posixpath.dirname(config)
    base_url, paths, root = None, {}, directory
    parents = data.get("extends")
    for parent in parents if isinstance(parents, list) else [parents]:
        if isinstance(parent, str) and parent.startswith("."):
            target = _join(directory, parent)
            if target is not None:
                target = target if target.endswith(".json") else target + ".json"
                inherited = _options(target, read, known, depth + 1)
                base_url = inherited[0] if inherited[0] is not None else base_url
                if inherited[1]:
                    paths, root = inherited[1], inherited[2]
    options = data.get("compilerOptions")
    if isinstance(options, dict):
        if isinstance(options.get("baseUrl"), str):
            base_url = _join(directory, options["baseUrl"])
        if isinstance(options.get("paths"), dict):
            paths, root = options["paths"], directory
    known[config] = base_url, paths, root if base_url is None else base_url
    return known[config]


def _match(spec, patterns, *, allow_empty_star=True):
    """An exact key first, or the most specific wildcard pattern and its matched part."""
    best = None
    for pattern in patterns:
        prefix, star, suffix = pattern.partition("*")
        if not star:
            if spec == pattern:
                return pattern, ""
            continue
        # Unlike compiler paths, package imports and exports require a nonempty match for '*'.
        minimum = len(prefix) + len(suffix) + (0 if allow_empty_star else 1)
        matched = spec.startswith(prefix) and spec.endswith(suffix) and len(spec) >= minimum
        # Package patterns break equal-prefix ties by longer suffix; compiler paths keep their order.
        rank = len(prefix), len(suffix) if not allow_empty_star else 0
        if matched and (best is None or rank > best[0]):
            best = rank, pattern, spec[len(prefix):len(spec) - len(suffix)]
    return best and best[1:]


def _alias_bases(spec, paths, root, *, allow_empty_star=True):
    match = _match(spec, [pattern for pattern, targets in paths.items() if isinstance(targets, list)],
                   allow_empty_star=allow_empty_star)
    if match is None:
        return None
    bases = [_join(root or "", t.replace("*", match[1])) for t in paths[match[0]] if isinstance(t, str)]
    return [base for base in bases if base is not None]


def _compiler_bases(importer, spec, read, exists, cache):
    """Where tsconfig.json or jsconfig.json places a name, or None."""
    folder = posixpath.dirname(importer)
    if folder not in cache:
        cache[folder] = aliases(importer, read)
    for base_url, paths, root in cache[folder]:
        bases = _alias_bases(spec, paths, root)
        if bases is None and base_url is not None and exists(posixpath.join(base_url, spec.split("/")[0])):
            bases = [posixpath.join(base_url, spec)]
        if bases is not None:
            return bases
    return None


def _targets(value, depth=0):
    """Every relative path in a package.json `imports` or `exports` entry."""
    if isinstance(value, str):
        return [value] if value.startswith("./") else []
    values = value.values() if isinstance(value, dict) else value if isinstance(value, list) else []
    return [target for inner in values for target in _targets(inner, depth + 1)] if depth < 20 else []


def _branches(value, required, certain=True, depth=0):
    """Every file an `exports` or `imports` entry loads in some environment, and whether that is certain.

    Conditions are tried in order. `required` is True for require(), False
    for import, and None when a compiler decides between them.
    """
    if isinstance(value, str):
        return [(value, certain)] if value.startswith("./") else []
    if depth > 20:
        return []
    if isinstance(value, list):
        entries = list(filter(None, (_branches(inner, required, certain, depth + 1) for inner in value)))
        # Node takes the first entry, a compiler the first one that has a file.
        return entries[0] if len(entries) == 1 else [(target, False) for entry in entries for target, _ in entry]
    found, syntaxes = [], 0
    for condition, inner in value.items() if isinstance(value, dict) else ():
        by_syntax = condition in ("import", "require")
        if condition.startswith("types") or (by_syntax and required is (condition == "import")):
            continue
        # While the syntax is not known, an earlier `import` or `require` may have been taken.
        syntaxes += by_syntax
        sure = certain and condition in _CONDITIONS and not (syntaxes and required is None)
        found += _branches(inner, required, sure, depth + 1)
        if condition == "default" or syntaxes == (2 if required is None else 1):
            break
    return found


def _type_targets(value, depth=0):
    """Targets for a type checker, and whether each is certain."""
    found = []
    for condition, inner in value.items() if isinstance(value, dict) and depth < 20 else ():
        if condition.startswith("types"):
            targets = _targets(inner)
            found += [(target, len(targets) == 1 or not isinstance(inner, list)) for target in targets]
        else:
            found += _type_targets(inner, depth + 1)
    return found


def _imports_map(importer, read):
    """`imports` of the nearest package.json, in the form of a config's options."""
    directory = posixpath.dirname(importer)
    while True:
        text = read(posixpath.join(directory, "package.json"))
        if text is not None:
            entries = load_jsonc(text).get("imports")
            paths = {key: _targets(value) for key, value in entries.items()} if isinstance(entries, dict) else {}
            return None, paths, directory
        if not directory:
            return None, {}, ""
        directory = posixpath.dirname(directory)


def package_name(spec):
    return "/".join(spec.split("/")[:2 if spec.startswith("@") else 1])


def _folder_pattern(directory, glob):
    """The folder names in a glob. `packages/*` is one level deep, `packages/**` any number."""
    parts = posixpath.join(directory, glob.strip().removeprefix("./").rstrip("/")).split("/")
    return [part for i, part in enumerate(parts) if part != "**" or parts[i - 1:i] != ["**"]]


def _fits(names, pattern):
    """Does a path with these folder names match a glob?"""
    reached = {0}  # how many names the pattern can have used up so far
    for part in pattern:
        if part == "**":
            reached = set(range(min(reached), len(names) + 1))
        else:
            reached = {i + 1 for i in reached if i < len(names) and fnmatch.fnmatchcase(names[i], part)}
        if not reached:
            return False
    return len(names) in reached


def workspace_folders(manifests):
    """A function that tells whether a folder belongs to a workspace. `manifests` is as for workspaces()."""
    included, excluded = [], []
    for path, text in manifests.items():
        directory, _, filename = path.rpartition("/")
        if filename == "pnpm-workspace.yaml":
            globs = re.findall(r"""(?m)^[ \t]*-[ \t]*["']?([^"'\s#]+)""", text)
        else:
            globs = load_jsonc(text).get("workspaces") if "workspaces" in text else None
            globs = globs.get("packages") if isinstance(globs, dict) else globs
        for glob in globs if isinstance(globs, list) else []:
            if isinstance(glob, str):
                folders = excluded if glob.startswith("!") else included
                folders.append(_folder_pattern(directory, glob.removeprefix("!")))

    def listed(place):
        parts = place.split("/")
        return any(_fits(parts, glob) for glob in included) and not any(_fits(parts, glob) for glob in excluded)

    return listed


def workspaces(manifests):
    """Map the packages of a monorepo to their directories.

    `manifests` maps package.json and pnpm-workspace.yaml paths to their text.
    Two packages with one name are left out.
    """
    listed, names = workspace_folders(manifests), {}
    for path, text in manifests.items():
        directory, _, filename = path.rpartition("/")
        name = load_jsonc(text).get("name") if directory and filename == "package.json" else None
        if isinstance(name, str):
            names.setdefault(name, []).append(directory)
    members = {name: [place for place in places if listed(place)]
               for name, places in names.items()}
    return {name: places[0] for name, places in members.items() if len(places) == 1}


def locked(text, name):
    """Does a lock file of npm, Yarn, pnpm or Bun get this package from outside the repository?"""
    name = re.escape(name)
    key = rf"""(?:^|[\s"'\[])/?{name}(?:@(?!workspace:|file:|link:|portal:)|/\d)"""
    entry = rf'"(?:[^"\n]*node_modules/)?{name}":\s*{{(?![^{{}}]*"link":\s*true)[^{{}}]*"(?:resolved|integrity)"'
    return re.search(f"{key}|{entry}", text) is not None


def manifest_targets(path, text):
    """Files a package.json offers as its entry points."""
    data = load_jsonc(text)
    values = [data.get(key) for key in ("main", "module", "types")]
    found = [value for value in values if isinstance(value, str)] + _targets(data.get("exports"))
    return [target for target in (_join(posixpath.dirname(path), value) for value in found) if target]


def dependencies(text):
    """Map the packages that this package.json lists to the versions it asks for."""
    data, found = load_jsonc(text), {}
    for key in ("peerDependencies", "optionalDependencies", "devDependencies", "dependencies"):
        found.update(data[key] if isinstance(data.get(key), dict) else {})
    return found


def declares(text, name):
    """Does this package.json list the package as a dependency?"""
    return name in dependencies(text)


def suppliers(importer, spec):
    """The npm packages that can supply this import. TypeScript also finds types of a package in @types."""
    name = package_name(spec)
    types = {"@types/" + name.removeprefix("@").replace("/", "__")} if importer.endswith((".ts", ".tsx", ".mts", ".cts")) else set()
    return {name} | types


def _workspace_bases(spec, directory, read):
    """Paths a package in this repository offers for an import, or None."""
    exports = load_jsonc(read(directory + "/package.json") or "").get("exports")
    rest = spec[len(package_name(spec)):]
    if exports is None:
        return [directory + rest]
    if not isinstance(exports, dict) or not any(key.startswith(".") for key in exports):
        exports = {".": exports}
    return _alias_bases("." + rest, {key: _targets(value) for key, value in exports.items()}, directory,
                        allow_empty_star=False)


def _above(path):
    while path:
        path = posixpath.dirname(path)
        yield path


def _nearest_package(path, read):
    """The folder and the data of the closest package.json above a file."""
    for folder in _above(path):
        text = read(posixpath.join(folder, "package.json"))
        if text is not None:
            return folder, load_jsonc(text)
    return None, {}


def uses_require(importer, ref, read):
    """Will this reference be loaded by require()? None when a compiler decides."""
    if ref.required or (ref.required is False and importer.endswith(".cts")):
        return True
    if importer.endswith((".mjs", ".mts")) or _nearest_package(importer, read)[1].get("type") == "module":
        return False
    return None


def built_in(spec):
    """Does Node itself supply this name?"""
    return spec in _BUILT_IN


def branches(importer, ref, read, exists, packages, cache):
    """Files that a name loads in one environment or another, as (path, certain), if package.json maps it."""
    spec, name = ref.spec, package_name(ref.spec)
    if spec.startswith("#"):
        folder, data = _nearest_package(importer, read)
        key, entries = spec, data.get("imports")
    elif name in packages:
        folder = packages[name]
        key, entries = "." + spec[len(name):], load_jsonc(read(folder + "/package.json") or "").get("exports")
        if not isinstance(entries, dict) or not any(other.startswith(".") for other in entries):
            entries = {".": entries}
    else:
        return []
    match = _match(key, entries, allow_empty_star=False) if isinstance(entries, dict) else None
    value = entries[match[0]] if match else None
    if not isinstance(value, (dict, list)) or _compiler_bases(importer, spec, read, exists, cache) is not None:
        return []

    def located(targets):
        found = {}
        for target, certain in targets:
            path = _join(folder, target.replace("*", match[1]))
            if path:
                found[path] = found.get(path, False) or certain
        return found

    found = located(_branches(value, uses_require(importer, ref, read)))
    if not any(exists(posixpath.splitext(path)[0]) for path in found):
        # Without a build, the types can still be there as source.
        types = located(_type_targets(value))
        found = {path: certain for path, certain in types.items() if exists(posixpath.splitext(path)[0])} or found
    return list(found.items())


def _folder_option(config, name, read, seen):
    """outDir or rootDir of a tsconfig, following `extends`."""
    if config in seen or len(seen) > 20:
        return None
    seen.add(config)
    data = load_jsonc(read(config) or "")
    options, parents = data.get("compilerOptions"), data.get("extends")
    value = options.get(name) if isinstance(options, dict) else None
    if isinstance(value, str):
        return _join(posixpath.dirname(config), value)
    found = None
    for parent in parents if isinstance(parents, list) else [parents]:
        if isinstance(parent, str) and parent.startswith("."):
            target = _join(posixpath.dirname(config), parent if parent.endswith(".json") else parent + ".json")
            found = (_folder_option(target, name, read, seen) if target else None) or found
    return found


def _compiled_folders(folder, scripts):
    """Folders that the scripts of a package.json compile, by where the result goes: lib for `babel lib --out-dir dist`."""
    commands = [text for text in scripts.values() if isinstance(text, str)] if isinstance(scripts, dict) else []
    pairs = [(_join(folder, output), _join(folder, source)) for text in commands for source, output in _COMPILES.findall(text)]
    return {output: source for output, source in pairs if output and source}


def _build_layout(path, read):
    """The package folder of a file, the outDir and rootDir of its tsconfig, and the folders that its scripts compile."""
    folder, data = _nearest_package(path, read)
    config = posixpath.join(folder or "", "tsconfig.json")
    return (folder, _folder_option(config, "outDir", read, set()), _folder_option(config, "rootDir", read, set()),
            _compiled_folders(folder or "", data.get("scripts")))


def sources(path, read, cache):
    """Files that may compile to `path`, as tiers, or [] when it does not look like build output."""
    key = posixpath.dirname(path)
    if key not in cache:
        cache[key] = _build_layout(path, read)
    folder, output, root, compiled = cache[key]
    stem = _SCRIPT_SUFFIX.sub("", path)
    if folder is None or read(stem + "/package.json") is not None:
        return []
    source = posixpath.join(folder, "src")
    inside = stem[len(folder) + 1:] if folder else stem
    places = [posixpath.join(place, stem[len(target) + 1:]) for target, place in compiled.items() if stem.startswith(target + "/")]
    if output and stem.startswith(output + "/"):
        source, inside = root or source, stem[len(output) + 1:]
        places += [posixpath.join(source, inside), posixpath.join(folder, inside)]
    parts = inside.split("/")
    depth = next(i for i, part in enumerate(parts) if part not in _OUTPUT_FOLDERS or i == len(parts) - 1)
    if depth:
        places.append(posixpath.join(source, *parts[depth:]))
    return [[name + suffix for name in dict.fromkeys((place, _OUTPUT_KIND.sub("", place))) for suffix in SUFFIXES]
            for place in dict.fromkeys(places)]


def candidates(base):
    """Files that a path without a known suffix can load."""
    return _tiers(base, False, [])


def alias_targets(config, read):
    """Aliases of a tsconfig.json or package.json, with the paths they stand for."""
    package = posixpath.basename(config) == "package.json"
    _, paths, root = _imports_map(config, read) if package else _options(config, read, {})
    return {key: [_join(root or "", t) for t in targets if isinstance(t, str)]
            for key, targets in paths.items() if isinstance(targets, list)}


def exact_aliases(config, read):
    """Aliases without a wildcard, with the paths they stand for."""
    return {key: targets for key, targets in alias_targets(config, read).items() if "*" not in key}


def platform_variant(path, committed):
    """React Native and similar bundlers load B.ios.tsx for './B'."""
    stem = posixpath.splitext(path)[0]
    return any(f"{stem}.{platform}{suffix}" in committed for platform in _PLATFORMS for suffix in SUFFIXES)


def _entry(folder, manifest):
    """Candidates for the file that the package.json of a folder names."""
    data, tiers = load_jsonc(manifest), []
    for key in ("types", "module", "main"):
        target = _join(folder, data[key]) if isinstance(data.get(key), str) else None
        if target:
            # Without the suffix of a script it may be a folder with an index file.
            tiers += _tiers(target, False, [])[:-1 if target.endswith(SUFFIXES) else None]
    return tiers


def resolve(importer, spec, read, exists, packages, cache):
    """Candidate files in resolution order.

    `exists` says whether a directory or a file without its suffix is known,
    `packages` comes from workspaces(), and `cache` keeps parsed configs.
    Return None for packages and other specifiers that are not local files,
    and "alias" for ones that look local but cannot be mapped.
    """
    spec = re.split(r"[?]|(?<!^)#", spec, maxsplit=1)[0]
    if not spec or ":" in spec or spec.startswith("/"):
        return None
    if spec in (".", "..") or spec.startswith(("./", "../")):
        base = _join(posixpath.dirname(importer), spec)
        bases = [] if base is None else [base]
    else:
        bases = _compiler_bases(importer, spec, read, exists, cache)
        if bases is None and spec.startswith("#"):
            key = posixpath.dirname(importer), "imports"
            if key not in cache:
                cache[key] = _imports_map(importer, read)
            bases = _alias_bases(spec, *cache[key][1:], allow_empty_star=False)
        if bases is None and package_name(spec) in packages:
            bases = _workspace_bases(spec, packages[package_name(spec)], read)
        if bases is None:
            return "alias" if spec.startswith(("@/", "~/", "#")) else None
    tiers = []
    for base in bases:
        manifest = read(posixpath.join(base, "package.json"))
        entry = [] if manifest is None else _entry(base, manifest)
        tiers.extend(_tiers(base, not base or spec.endswith("/") or spec in (".", ".."), entry))
    # Node answers for its own modules once there is no such file.
    if built_in(spec) and not any(read(path) is not None for tier in tiers for path in tier):
        return None
    return tiers
