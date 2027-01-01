"""Static imports and exports of JavaScript and TypeScript. Nothing is executed.

This is a lexer, not a full parser. It skips comments, strings, template
text, regular expressions and JSX text, then reads module syntax from what is
left. Anything it cannot list for certain makes a module's exports "open".
"""
from bisect import bisect_right
import json
import posixpath
import re
from typing import NamedTuple


SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts")
_RESOLVE = (".ts", ".tsx", ".d.ts", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts",
            ".json", ".vue", ".svelte")
_MAPPED = {".js": (".ts", ".tsx", ".d.ts"), ".jsx": (".tsx",),
           ".mjs": (".mts", ".d.mts"), ".cjs": (".cts", ".d.cts")}
_BEFORE_EXPRESSION = frozenset("return typeof instanceof in of new delete void throw case "
                               "do else yield await default".split())
_CONTINUES = ("in", "instanceof", "of", "as", "satisfies")
_TOKEN = re.compile(r"""
      (?P<space>\s+)
    | (?P<comment>//[^\n]*|/\*.*?(?:\*/|\Z))
    | (?P<str>'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*")
    | (?P<num>\.?\d[\w.]*)
    | (?P<name>(?:[^\W\d]|[$\#])[\w$]*)
    | (?P<punct>=>|\.\.\.|\?\.|&&|\|\||\+\+|--|.)
""", re.S | re.X)
_REGEX = re.compile(r"/(?![*/])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/[A-Za-z]*")
_JSX_NAME = re.compile(r"[A-Za-z_$][\w$.:-]*")
_JSX_GAP = re.compile(r"(?:\s+|//[^\n]*|/\*.*?\*/)*", re.S)
_JSX_TYPES = re.compile(r"<(?:=>|[^<>{}]|<(?:=>|[^<>{}])*>)*>")
_JSX_CLOSE = re.compile(r"</\s*([\w$.:-]*)\s*>")
_LONGEST_LITERAL = 5000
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
        text = self.text
        while position < len(text):
            self.spend(1)
            char = text[position]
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
            elif char == "/" and text[position:position + 2] not in ("//", "/*") and self.expression_next():
                match = self.regex(position)
                if match:
                    self.add("regex", "", position)
                    position = match.end()
                    continue
            match = _TOKEN.match(text, position)
            kind = match.lastgroup
            if kind == "str":
                self.add("str", match.group()[1:-1], position)
            elif kind not in ("space", "comment"):
                if char in "'\"":
                    self.spend(self.line_end(position) - position)
                self.add(kind, match.group(), position)
            position = match.end()
        return position

    def template(self, start):
        position = start + 1
        plain = True
        while position < len(self.text):
            if self.text[position] == "\\":
                position += 2
            elif self.text[position] == "`":
                self.add("str" if plain else "template", self.text[start + 1:position] if plain else "", start)
                return position + 1
            elif self.text.startswith("${", position):
                plain = False
                self.add("punct", "${", position)
                position = self.read(position + 2, closing=True)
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


def _braced(tokens, i):
    """Read {a, type b as c} from the opening brace. Return pairs and the end."""
    pairs, segment = [], []
    i += 1
    while i < len(tokens) and _value(tokens, i) != "}":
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
    return result, i + 1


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


def _declarators(tokens, i):
    """Names in `a = 1, b: T = 2` from token i, or None when one is destructured."""
    names, depth, start = [], 0, True
    for j in range(i, len(tokens)):
        kind, value, line = tokens[j]
        value = value if kind != "str" else ""
        statement = value in (";", "export") or (
            value == "import" and _value(tokens, j + 1) not in ("(", "."))
        if not depth and (statement or (j > i and _ends_statement(tokens, j))):
            break
        if start and value in ("{", "["):
            return None
        if start and kind == "name":
            following = _value(tokens, j + 1)
            alone = j + 1 == len(tokens) or tokens[j + 1].line > line
            if alone or following in ("=", ":", ",", ";", "!"):
                names.append(value)
        start = not depth and value == ","
        depth += (value in ("(", "[", "{", "${")) - (value in (")", "]", "}"))
        if depth < 0:
            break
    return names


def _declared(tokens, i):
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
    return _declarators(tokens, i + 1)


def _object_keys(tokens, i):
    """Keys of the literal opening at i, or None when it has computed or spread keys."""
    keys, depth, start = [], 0, True
    for j in range(i, len(tokens)):
        kind, value, _ = tokens[j]
        if kind == "punct" and value in ("{", "(", "[", "${"):
            if depth == 1 and start:
                return None
            depth += 1
        elif kind == "punct" and value in ("}", ")", "]"):
            depth -= 1
            if not depth:
                return keys
        elif depth == 1 and start:
            if kind not in ("name", "str"):
                return None
            if value in ("get", "set", "async") and _value(tokens, j + 1) not in (":", ",", "(", "}"):
                continue
            keys.append(value)
            start = False
        elif depth == 1 and kind == "punct" and value == ",":
            start = True
    return None


def _commonjs(tokens, i):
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
    return _object_keys(tokens, j + 1) if _value(tokens, j + 1) == "{" else None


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
    for local, (spec, optional, clause) in namespaces.items():
        uses, safe, assigned = [], True, set()
        for i in positions.get(local, ()):
            token = tokens[i]
            if i == clause or _value(tokens, i - 1) in (".", "?."):
                continue
            if _value(tokens, i + 1) in (".", "?.") and i + 2 < len(tokens) and tokens[i + 2].kind == "name":
                name = tokens[i + 2].value
                uses.append(Ref(token.line, spec, (name,), optional, attribute=True))
                if _value(tokens, i + 3) == "=" != _value(tokens, i + 4):
                    assigned.add(name)
            else:
                safe = False
        if safe:
            refs.extend(use for use in uses if use.names[0] not in assigned)
    return refs


def _after_decorator(tokens, i):
    """Does token i follow `@name` or `@name.member`?"""
    i -= 1
    while _value(tokens, i - 1) == ".":
        i -= 2
    return _value(tokens, i - 1) == "@"


def parse(path, text):
    """Return a Module, or None for bundles and for text that is too deeply nested."""
    try:
        tokens = tokenize(text.removeprefix("\ufeff"), not path.endswith((".ts", ".mts", ".cts")))
    except (RecursionError, _TooCostly):
        return None
    refs, names, stars, namespaces = [], set(), [], {}
    if _has_own_require(tokens):
        return None
    unclear = path.endswith((".d.ts", ".d.mts", ".d.cts"))
    dynamic = 0
    blocks = []
    for i, token in enumerate(tokens):
        if token.kind == "punct":
            if token.value in ("{", "${"):
                blocks.append(_value(tokens, i - 1) == "try")
            elif token.value == "}" and blocks:
                blocks.pop()
            continue
        if token.kind != "name" or _value(tokens, i - 1) in (".", "?."):
            continue
        word, after = token.value, _value(tokens, i + 1)
        if word in ("import", "export") and after != "(" and i:
            previous = tokens[i - 1]
            if (previous.line == token.line and previous.value not in (";", "}", "{", ")")
                    and not _after_decorator(tokens, i)):
                continue
        optional = any(blocks)

        def ref(spec, wanted=(), types_only=False):
            refs.append(Ref(token.line, spec, wanted, optional, types_only))

        if word in ("import", "require") and after == "(":
            spec = _string(tokens, i + 2)
            if spec is not None and _value(tokens, i + 3) in (")", ","):
                wanted, local = _required_names(tokens, i) if word == "require" else ((), None)
                ref(spec, wanted)
                if local is not None:
                    namespaces[tokens[local].value] = (spec, optional, local)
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
                        namespaces[namespace] = (spec, optional, end - 2)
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
                declared = _declared(tokens, j)
                if declared is None:
                    unclear = True
                else:
                    names.update(declared)
        elif word == "exports" or (word == "module" and after == "."):
            assigned = _commonjs(tokens, i)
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
    return None if path == ".." or path.startswith("../") else ("" if path == "." else path)


def load_jsonc(text):
    """tsconfig allows comments and trailing commas."""
    plain = re.sub(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/',
                   lambda m: m.group(1) or " ", text.removeprefix("\ufeff"), flags=re.S)
    plain = re.sub(r'("(?:\\.|[^"\\])*")|,(?=\s*[}\]])', lambda m: m.group(1) or "", plain)
    try:
        value = json.loads(plain)
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _with_references(config, read):
    """A config's options, then those of configs beside it that it references."""
    found = [_options(config, read, 0)]
    references = load_jsonc(read(config) or "").get("references")
    for reference in references if isinstance(references, list) else []:
        path = reference.get("path") if isinstance(reference, dict) else None
        target = _join(posixpath.dirname(config), path) if isinstance(path, str) else None
        if target and target.endswith(".json") and posixpath.dirname(target) == posixpath.dirname(config):
            found.append(_options(target, read, 0))
    return found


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


def _options(config, read, depth):
    data = load_jsonc(read(config) or "")
    directory = posixpath.dirname(config)
    base_url, paths, root = None, {}, directory
    parents = data.get("extends")
    for parent in parents if isinstance(parents, list) else [parents]:
        if isinstance(parent, str) and parent.startswith(".") and depth < 5:
            target = _join(directory, parent)
            if target is not None:
                target = target if target.endswith(".json") else target + ".json"
                inherited = _options(target, read, depth + 1)
                base_url = inherited[0] if inherited[0] is not None else base_url
                if inherited[1]:
                    paths, root = inherited[1], inherited[2]
    options = data.get("compilerOptions")
    if isinstance(options, dict):
        if isinstance(options.get("baseUrl"), str):
            base_url = _join(directory, options["baseUrl"])
            root = base_url if paths == {} else root
        if isinstance(options.get("paths"), dict):
            paths, root = options["paths"], base_url if base_url is not None else directory
    return base_url, paths, root


def _alias_bases(spec, paths, root):
    best = None
    for pattern, targets in paths.items():
        prefix, star, suffix = pattern.partition("*")
        if star:
            matched = spec.startswith(prefix) and spec.endswith(suffix) and len(spec) >= len(prefix + suffix)
        else:
            matched = spec == pattern
        if matched and isinstance(targets, list) and (best is None or len(prefix) > best[0]):
            middle = spec[len(prefix):len(spec) - len(suffix)] if star else ""
            best = len(prefix), [_join(root or "", t.replace("*", middle)) for t in targets
                                 if isinstance(t, str)]
    return [base for base in best[1] if base is not None] if best else None


def _targets(value, depth=0):
    """Every relative path in a package.json `imports` or `exports` entry."""
    if isinstance(value, str):
        return [value] if value.startswith("./") else []
    values = value.values() if isinstance(value, dict) else value if isinstance(value, list) else []
    return [target for inner in values for target in _targets(inner, depth + 1)] if depth < 20 else []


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
    """`packages/*` is one level deep, `packages/**` any number."""
    path = posixpath.join(directory, glob.strip().removeprefix("./").rstrip("/"))
    parts = (".*" if part == "**" else re.escape(part).replace(r"\*", "[^/]*") for part in path.split("/"))
    return re.compile("/".join(parts))


def workspaces(manifests):
    """Map the packages of a monorepo to their directories.

    `manifests` maps package.json and pnpm-workspace.yaml paths to their text.
    Two packages with one name are left out.
    """
    included, excluded, names = [], [], {}
    for path, text in manifests.items():
        directory, _, filename = path.rpartition("/")
        if filename == "pnpm-workspace.yaml":
            globs = re.findall(r"""(?m)^[ \t]*-[ \t]*["']?([^"'\s#]+)""", text)
        else:
            data = load_jsonc(text)
            globs = data.get("workspaces")
            globs = globs.get("packages") if isinstance(globs, dict) else globs
            if directory and isinstance(data.get("name"), str):
                names.setdefault(data["name"], []).append(directory)
        for glob in globs if isinstance(globs, list) else []:
            if isinstance(glob, str):
                folders = excluded if glob.startswith("!") else included
                folders.append(_folder_pattern(directory, glob.removeprefix("!")))

    def listed(place):
        return (any(folder.fullmatch(place) for folder in included)
                and not any(folder.fullmatch(place) for folder in excluded))

    members = {name: [place for place in places if listed(place)]
               for name, places in names.items()}
    return {name: places[0] for name, places in members.items() if len(places) == 1}


def manifest_targets(path, text):
    """Files a package.json offers as its entry points."""
    data = load_jsonc(text)
    values = [data.get(key) for key in ("main", "module", "types")]
    found = [value for value in values if isinstance(value, str)] + _targets(data.get("exports"))
    return [target for target in (_join(posixpath.dirname(path), value) for value in found) if target]


def declares(text, name):
    """Does this package.json list the package as a dependency?"""
    data = load_jsonc(text)
    sections = (data.get(key) for key in ("dependencies", "devDependencies", "peerDependencies",
                                          "optionalDependencies"))
    return any(isinstance(section, dict) and name in section for section in sections)


def _workspace_bases(spec, directory, read):
    """Paths a package in this repository offers for an import, or None."""
    exports = load_jsonc(read(directory + "/package.json") or "").get("exports")
    rest = spec[len(package_name(spec)):]
    if exports is None:
        return [directory + rest]
    if not isinstance(exports, dict) or not any(key.startswith(".") for key in exports):
        exports = {".": exports}
    return _alias_bases("." + rest, {key: _targets(value) for key, value in exports.items()}, directory)


def exact_aliases(config, read):
    """Aliases without a wildcard, with the paths they stand for."""
    package = posixpath.basename(config) == "package.json"
    _, paths, root = _imports_map(config, read) if package else _options(config, read, 0)
    return {key: [_join(root or "", t) for t in targets if isinstance(t, str)]
            for key, targets in paths.items() if "*" not in key and isinstance(targets, list)}


def platform_variant(path, committed):
    """React Native and similar bundlers load B.ios.tsx for './B'."""
    stem = posixpath.splitext(path)[0]
    return any(f"{stem}.{platform}{suffix}" in committed for platform in _PLATFORMS for suffix in SUFFIXES)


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
        bases = None
        key = posixpath.dirname(importer), spec.startswith("#")
        if key not in cache:
            cache[key] = aliases(importer, read) + ([_imports_map(importer, read)] if key[1] else [])
        for base_url, paths, root in cache[key]:
            bases = _alias_bases(spec, paths, root)
            if bases is None and base_url is not None and exists(
                    posixpath.join(base_url, spec.split("/")[0])):
                bases = [posixpath.join(base_url, spec)]
            if bases is not None:
                break
        if bases is None and package_name(spec) in packages:
            bases = _workspace_bases(spec, packages[package_name(spec)], read)
        if bases is None:
            return "alias" if spec.startswith(("@/", "~/", "#")) else None
    tiers = []
    for base in bases:
        entry = []
        manifest = read(posixpath.join(base, "package.json")) if base else None
        if manifest is not None:
            data = load_jsonc(manifest)
            for key in ("types", "module", "main"):
                target = _join(base, data[key]) if isinstance(data.get(key), str) else None
                if target:
                    entry.extend(_tiers(target, False, [])[:-1])
        tiers.extend(_tiers(base, not base or spec.endswith("/") or spec in (".", ".."), entry))
    return tiers
