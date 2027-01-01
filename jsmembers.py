"""Members of objects, classes, enums and types in JavaScript and TypeScript, and where they are used.

For TypeScript also the number of arguments that functions take and that calls pass. JavaScript accepts any.

There is no syntax tree. Only forms that the tokens show without doubt count. Anything else that a module
defines is "open", so it may have any member, and anything else that it uses is left out.
"""
from bisect import bisect
from collections import defaultdict
from functools import lru_cache
import itertools
import re
from typing import NamedTuple

import jsimports
import needs


_TYPED = (".ts", ".tsx", ".mts", ".cts")
_CLOSES = {"(": ")", "[": "]", "{": "}", "${": "}"}
_DECLARES = ("const", "let", "var", "using")
# These words start a definition when a name and then one of the tokens come after them.
_DEFINES = {"class": ("{", "extends", "implements"), "function": ("(",), "interface": ("{", "extends"),
            "type": ("=",), "enum": ("{",), "namespace": ("{", "."), "module": ("{", ".")}
_ACCESS = ("public", "private", "protected", "readonly", "override")
_MODIFIERS = (*_ACCESS, "static", "abstract", "declare", "accessor", "async", "get", "set")
_OPERATORS = frozenset("+ - * / % & | ^ < > ? && ||".split())
_COMPOUND = {"", "+", "-", "*", "/", "%", "&", "|", "^", "**", "<<", ">>", ">>>", "&&", "||", "??"}
# An expression or a type cannot end with these words, and a line that starts with the others continues one.
_UNFINISHED = frozenset("return typeof instanceof in of new delete throw case do else yield await default "
                        "extends implements is as satisfies keyof infer asserts".split())
_CONTINUES = ("in", "instanceof", "of", "as", "satisfies", "extends", "implements", "is")
_ALSO_NAMES = ("as", "in", "is", "of")
_BINDS_TIGHTER = frozenset("+ - * / % & | ^ < > in instanceof".split())
_CONDITIONS = ("if", "while", "for", "switch", "with", "await")
_SAME_MEMBERS = ("Readonly", "Partial", "Required")
_RETURNS_IT = ("freeze", "seal", "preventExtensions")
# The name of a whole module, as `import *` gives it and as require() does.
_NAMESPACE, _REQUIRED = "*", "module.exports"
WHOLE = (_NAMESPACE, _REQUIRED)
_ADDS_MEMBERS = re.compile(r"_*(?:deep)?(?:assign|define|extend|merge|inherit|augment|setproto|proxy)|.*mixin", re.I)
_ASKS_FOR_NAME = re.compile(r"has|property|respond", re.I)
_EXPECTS_NOTHING = re.compile(r"undefined|null|defined|exist|falsy|truthy|isfunction|isnil", re.I)
_TYPE_GUARD = re.compile(r"(?:is|assert)[A-Z]")
_ASSERTS = ("expect", "assert", "should", "chai")
_FAILS = re.compile(r"(?:to)?throws?(?:error\w*)?|reject(?:s|ed|edwith)?", re.I)
_LACKS_MEMBER = re.compile(r"not a (?:function|constructor)|undefined|null|cannot read", re.I)
_UNCHECKED = re.compile(r"(?://|/\*)[ \t*]*@ts-(?:ignore|expect-error|(nocheck))\b")
_TAKES_MEMBERS = ("new", "extends", "of", "in", "instanceof", "...")
_EXPECTS_TYPE_ERROR = ("expectError", "expectTypeOf")
# What can come after type arguments in an expression. After anything else they may have been two comparisons.
_AFTER_TYPES = ("(", ")", ",", ".", "[", "|", "&", "")
_BEFORE_MEMBER = ("{", "}", ";", ",", "function", "@", *_MODIFIERS)
# A comparison with `>` can go on with these, but type arguments cannot.
_AFTER_A_VALUE = frozenset("+ - * / % ^ ! ~ ++ --".split())
# What every object or function has, and `then`, which `await` looks for on anything.
_COMMON = frozenset("then constructor prototype length name arguments caller call apply bind toString toLocaleString "
                    "valueOf hasOwnProperty isPrototypeOf propertyIsEnumerable __proto__ __defineGetter__ "
                    "__defineSetter__ __lookupGetter__ __lookupSetter__".split())
_FARTHEST = 500
_MOST_STARS = 2000  # star exports that are followed for one name
_MOST_BASES = 10
_DEEPEST = 5  # members of members that are looked at
_MOST_OVERLOADS = 50


class Given(NamedTuple):
    """The arguments of a call. `new` says whether it makes an instance."""
    count: int
    new: bool = False


class Shape(NamedTuple):
    """The members of one thing. When it is `open` it may have others.

    A base is a name in the same module, or (spec, name) for an imported one.
    """
    members: frozenset
    bases: tuple = ()
    open: bool = False


class Members(NamedTuple):
    """What a module defines, exports and uses. An object that is a member of another is defined as "outer.inner".

    `exported` has the local name of each export, and `origins` the (spec, name) of one that another module
    defines. `unsure` are names that the module sets on something it does not say. Nothing that it defines
    certainly lacks them. `checked` has each (owner, member) that TypeScript code tests, and `needed` the first line
    where the code needs more than the value of one and does not handle the failure. See needs_more().
    `signatures` has the fewest and the most arguments that each overload of (thing, member) takes, where "" stands
    for the thing itself and None for what is not known. It is empty for a class without a constructor of its own.
    `twofold` are names of constants that stand for something else as a type, as those of an enum do, and `valued`
    has each (owner, member) that is only asked of values with such a type.
    """
    defined: dict
    exported: dict
    origins: dict
    stars: tuple
    uses: tuple
    unsure: frozenset = frozenset()
    checked: frozenset = frozenset()
    needed: dict = {}
    signatures: dict = {}
    twofold: frozenset = frozenset()
    valued: frozenset = frozenset()

    @property
    def own(self):
        """Names that the module defines rather than imports."""
        return {*self.defined, *self.exported}


class _Draft(NamedTuple):
    """A shape that is still being read. None among its members or bases means that it may have any member.

    "" among its bases stands for a type that cannot be read.
    """
    members: set
    bases: list


class _Unbalanced(Exception):
    """Some bracket has no partner, so the tokens cannot be trusted."""


def _only(values):
    return next(iter(values)) if len(values) == 1 else None


class _Source:
    """The tokens of a file with every bracket paired. In `words` a literal is '"', so that none looks like code."""

    def __init__(self, path, tokens):
        self.count = len(tokens)
        self.tokens = [*tokens, *[jsimports.Token("", "", 0)] * 8]
        self.words = [value if kind in ("name", "punct", "") else '"' for kind, value, _ in self.tokens]
        self.typed = path.endswith(_TYPED)
        self.partner = [-1] * len(self.words)
        self.around = [-1] * len(self.words)
        self.tried = [False] * len(self.words)
        self.pair()

    def pair(self):
        """Find the partner of each bracket, and for each token the bracket and any `try` around it."""
        opened, angles, tries = [-1], [[]], 0
        for i in range(self.count):
            word = self.words[i]
            while angles[-1] and self.breaks(i) and self.complete(angles[-1][-1] - 1):
                angles[-1].pop()  # the line ends with a comparison, as in `low = a < b`
            if word in (")", "]", "}"):
                start = opened.pop()
                if start < 0 or _CLOSES[self.words[start]] != word:
                    raise _Unbalanced
                angles.pop()
                self.partner[start], self.partner[i] = i, start
                tries -= self.words[start] == "{" and self.words[start - 1] == "try"
            self.around[i], self.tried[i] = opened[-1], tries > 0
            if word in _CLOSES:
                opened.append(i)
                angles.append([])
                tries += word == "{" and self.words[i - 1] == "try"
            elif self.typed and word == "<":
                angles[-1].append(i)
            elif word == ">" and angles[-1]:
                # A value comes next in `a < b, c = d > e`, but not after type arguments.
                start, (kind, value, line) = angles[-1].pop(), self.tokens[i + 1]
                if (kind in ("punct", "") or line > self.tokens[i].line or value in _CONTINUES) and (
                        value not in _AFTER_A_VALUE or kind != "punct"):
                    self.partner[start], self.partner[i] = i, start
            elif word in (";", ":", "&&", "||"):
                angles[-1].clear()
        if len(opened) > 1:
            raise _Unbalanced

    def is_name(self, i):
        return self.tokens[i].kind == "name"

    def after(self, i):
        """The token after i, or after the bracket that opens at i."""
        return max(self.partner[i], i) + 1

    def split(self, start, end, separators=","):
        """The parts between separators, as (start, end). Those inside brackets and empty parts do not count."""
        i = start
        while i < end:
            if self.words[i] in separators:
                if start < i:
                    yield start, i
                start = i + 1
            i = self.after(i)
        if start < end:
            yield start, end

    def parts(self, opening):
        return self.split(opening + 1, self.partner[opening])

    def complete(self, i):
        """Can an expression or a type end with token i?"""
        kind, value, _ = self.tokens[i]
        if kind == "punct":
            return value in (")", "]", "}", "++", "--", "!") or (value == ">" and self.typed)
        return kind != "" and (kind != "name" or value not in _UNFINISHED or self.words[i - 1] == ".")

    def breaks(self, i, starts="@"):
        """Does a line break before token i end what came before it?"""
        kind, value, line = self.tokens[i]
        if self.tokens[i - 1].line >= line or not self.complete(i - 1):
            return False
        return value in starts if kind == "punct" else kind != "name" or value not in _CONTINUES

    def begins(self, i, valued):
        """Is a word like `as` that starts a line the name of a member, rather than more of what came before?"""
        word, following = self.words[i], self.words[i + 1]
        if word not in _CONTINUES or self.tokens[i - 1].line >= self.tokens[i].line or not self.complete(i - 1):
            return False
        if following in ("(", "<") and word in _ALSO_NAMES:
            # `a = b` and then `in (c)` are one expression, unless a body follows.
            return not valued or word in ("is", "of") or self.words[self.after(i + 1)] in ("{", ":")
        return following in (":", "?", "=", "!", ";", ",")

    def ends(self, i):
        """Is an expression complete before token i?"""
        return self.words[i] in ("", ";", ",", ")", "]", "}") or self.breaks(i)

    def assigned(self, i):
        """Where the value starts if an assignment operator stands at i, else 0."""
        j = i
        while self.words[j] in _OPERATORS and self.partner[j] < 0:
            j += 1
        if self.words[j] == "=" != self.words[j + 1] and "".join(self.words[i:j]) in _COMPOUND:
            return j + 1
        return i + 1 if self.words[i] in ("++", "--") else 0

    def undecorated(self, i, end):
        """The first token after any decorators in tokens i..end-1."""
        while i < end and self.words[i] == "@":
            i = self.after(i + 1)
            while self.words[i] == ".":
                i += 2
            while self.words[i] in ("<", "(") and self.partner[i] > i:
                i = self.after(i)
        return i

    def entries(self, brace):
        """The members in a class or type body. One ends at ";" or ",", at a line break or with its own body."""
        end = self.partner[brace]
        i = start = brace + 1
        valued = False
        while i < end:
            word = self.words[i]
            if word in (";", ",") or (i > start and (self.breaks(i, "@" if valued else "@[*") or self.begins(i, valued))):
                if start < i:
                    yield start, i
                start, valued = i + (word in (";", ",")), False
            valued |= word == "="
            own_body = word == "{" and i > start and not valued and self.complete(i - 1)
            i = self.after(i)
            if own_body:
                yield start, i
                start = i
        if start < end:
            yield start, end

    def member(self, start, end):
        """The name of the member in tokens start..end-1, and its token.

        It is "" when nobody can ask for it by name, and None when it cannot be read.
        """
        i = first = self.undecorated(start, end)
        while i < end - 1 and (self.words[i] == "*" or (self.words[i] in _MODIFIERS and (
                self.tokens[i + 1].kind != "punct" or self.words[i + 1] in ("[", "*", "{")))):
            i += 1
        kind, value, _ = self.tokens[i]
        following = self.after(i)
        if i >= end or self.words[i] == "{" or (i == first and self.words[i] in ("(", "<")) or (
                self.words[i:i + 3] == ["[", "Symbol", "."]):
            return "", i
        if self.words[i] == "[" and following == i + 3 and self.tokens[i + 1].kind == "str":
            kind, value, _ = self.tokens[i + 1]
        if kind not in ("name", "str", "num") or (
                following < end and self.words[following] not in (":", "(", "<", "=", "?", "!")):
            return None, i
        return value, i

    def target(self, start, end):
        """In `name?: T = value`: where the type starts and ends, and where the value starts.

        Without a type that is 0, and without a value an empty token.
        """
        i = self.after(start)
        i += self.words[i] in ("?", "!")
        typed = i + 1 if self.typed and self.words[i] == ":" and i < end else 0
        while i < end and self.words[i] != "=":
            i = self.after(i)
        return typed, i, i + 1 if i < end else self.count

    def declarators(self, i):
        """The parts of `a = 1, b: T = 2` from token i on, as (start, end)."""
        start = i
        while self.words[i] not in ("", ";", ")", "]", "}") and (i == start or not self.breaks(i)) and (
                self.words[i] not in _DECLARES or self.words[i - 1] == "as"):
            i = self.after(i)
        return self.split(start, i)

    def pattern(self, opening):
        """What a destructuring pattern takes, as (property, target, has it a default?)."""
        for start, end in self.parts(opening):
            key = None
            if self.words[start] == "...":
                start += 1
            elif self.words[opening] == "{":
                key = self.tokens[start].value if self.words[start] != "[" else None
                if self.words[self.after(start)] == ":":
                    start = self.after(start) + 1
            yield key, start, self.after(start) != end

    def body(self, i):
        """Where the body of a function starts if the bracket at i holds its parameters, else 0."""
        end = self.partner[i] + 1
        if self.words[end] == ":":
            end += 1
            while self.words[end] not in ("", "=>", ";", ":", ",", "=", ")", "]", "}") and not (
                    self.words[end] == "{" and self.complete(end - 1)) and not self.breaks(end):
                end = self.after(end)
        found = self.words[end] == "=>" or (self.words[end] == "{" and self.words[i - 1] not in _CONDITIONS)
        return end if found else 0

    def function(self, i):
        """The bracket with the parameters if the expression at i is a function and nothing else, or -1."""
        i += self.words[i] == "async"
        named = self.words[i] == "function"
        if named:
            i += 1 + (self.words[i + 1] == "*")
            i += self.is_name(i)
        i = self.after(i) if self.words[i] == "<" else i
        body = self.body(i) if self.words[i] == "(" else 0
        return i if body and (self.ends(self.after(body)) if named else self.words[body] == "=>") else -1

    def type_parameters(self, i):
        """The names in `<T, const U extends V>` at i, if there is such a list."""
        starts = [start for start, _ in self.parts(i)] if self.words[i] == "<" and self.partner[i] > i else ()
        return {self.words[i + 1] if self.words[i] in ("const", "in", "out") and self.is_name(i + 1) else self.words[i]
                for i in starts}

    def arity(self, opening, generic):
        """The fewest and the most arguments that the parameters in a bracket take, or None if that is not certain.

        None as the most stands for any number. `generic` are the type parameters of the class around it.
        """
        least = most = 0
        generic = generic, self.type_parameters(self.partner[opening - 1])
        for start, end in self.parts(opening):
            while self.words[start] in _ACCESS and self.is_name(start + 1):
                start += 1
            if self.words[start] == "...":
                return least, None
            typed, stop, _ = self.target(start, end)
            if self.words[start] == "@" or any(
                    self.partner[i] < 0 or (i > stop and self.words[self.after(i)] not in _AFTER_TYPES)
                    for i in self.walk(start, end) if self.words[i] in ("<", ">")):
                return None
            if self.words[start] != "this":
                most += 1
                if stop == end and self.words[self.after(start)] != "?" and not (typed and self.may_be_void(typed, end, generic)):
                    least = most
        return least, most

    def walk(self, start, end):
        """The tokens from start to end-1 without those inside brackets."""
        while start < end:
            yield start
            start = self.after(start)

    def may_be_void(self, start, end, generic):
        """Can an argument of this type be left out? `void` says so, and a type parameter may stand for it."""
        for start, end in self.split(start, end, "|"):
            word = next((self.words[i] for i in self.walk(start, end) if self.words[i] in ("=>", "void", "extends")), "")
            if word == "=>":
                return False  # The rest is what a function returns.
            plain = self.words[start] == "{" or self.words[end - 2:end] == ["[", "]"]
            if word or not (plain or all(names.isdisjoint(self.words[start:end]) for names in generic)):
                return True
        return False

    def named(self, i):
        """The name `Y` or `ns.Y` at i, or None, and the token after it and any type arguments."""
        name, end = self.words[i] if self.is_name(i) else None, i + 1
        if name and self.words[end] == "." and self.is_name(end + 1):
            name, end = f"{name}.{self.words[end + 1]}", end + 2
        return name, self.after(end) if self.words[end] == "<" else end

    def made(self, i):
        """The class that `new` at i makes an instance of, and the token after the expression."""
        name, end = self.named(i + 1)
        return name, self.after(end) if self.words[end] == "(" else end

    def typename(self, start, end):
        """The name `Y` or `ns.Y` if tokens start..end-1 are nothing else than that and its type arguments."""
        name, stop = self.named(start)
        return name if stop == end else None

    def types(self, start, end):
        """The parts of a union or an intersection, apart from null and undefined, as (start, end)."""
        for start, end in self.split(start, end, "|&"):
            while self.words[start] in _SAME_MEMBERS and self.partner[start + 1] == end - 1:
                start, end = start + 2, end - 1
            start += self.words[start] == "typeof"
            if self.typename(start, end) not in ("null", "undefined"):
                yield start, end


class _Reader(_Source):
    """Reads a file from start to end.

    Scopes are not told apart, so everything that binds a name has to agree. `meanings` has what each name stands
    for: (spec, name) for an imported thing, "Y" or "ns.Y" for an instance of that class or type, "" for nothing
    yet, and None when that is not known. `this.name` is "this.5.name" there, if token 5 opens the class.
    """

    def __init__(self, path, tokens, text):
        super().__init__(path, tokens)
        self.meanings, self.annotated = defaultdict(set), set()
        self.settled = set()  # tokens before an "=" that does not assign, and classes and patterns already read
        self.places = defaultdict(list)
        self.drafts, self.declared = defaultdict(lambda: _Draft(set(), [])), defaultdict(set)
        self.local = _Draft(set(), [])  # stands for everything that other files cannot name
        self.bodies, self.added = [], []  # the objects and classes that they can, and what is set on `this`
        self.owners = {-1: -1}  # for a bracket, the body of the class or function that `this` belongs to in it
        self.bases, self.named_bodies = {}, defaultdict(set)
        self.exports, self.stars, self.exporting = defaultdict(set), [], -1
        self.literals, self.patterns, self.decorated = [], [], False
        self.tested, self.replaced, self.unsure = set(), set(), set()
        self.unpacked, self.needed = set(), {}  # values that a pattern takes apart
        self.nested, self.refilled = set(), set()  # members read as things, and things whose members may be replaced
        self.asked = defaultdict(list)  # {(body, member, is it asked of super?): tokens} for members of `this`
        self.titles, self.contents = {}, defaultdict(set)  # what a class has itself, by its name or else by its body
        self.functions = defaultdict(list)  # {(thing, member): (is it static?, bracket with its parameters, type parameters)}
        self.defined_here = set()  # names of members in the bodies of classes and interfaces
        self.mistaken = [False] * len(self.words)  # Is it in a test that expects an error of the compiler?
        self.unchecked, self.strict = self.silenced(text)
        self.expect_failures()
        for i in range(self.count):
            self.read(i, self.tokens[i].kind, self.words[i], self.words[i - 1])

    def read(self, i, kind, word, before):
        if kind == "name" and before in (".", "?."):
            self.read_member(i, word)
        elif kind == "name":
            self.read_name(i, word, before)
        elif kind == "str":
            self.read_string(i)
        elif word == "(" and (body := self.body(i)):
            self.read_parameters(i)
            own = self.around[i] not in self.bases or self.words[i + 1:i + 3] == ["this", ":"]
            if self.words[body] == "{" and before != "catch" and own:
                self.owners[body] = body
        elif word == "=>" and self.is_name(i - 1) and self.words[i - 2] not in (".", "|", "&", "is", "typeof") and (
                self.words[i - 3:i - 1] != [")", ":"]):
            self.bind(before, None)
        elif word == "=" and (before == "}" or (before == "]" and not self.complete(self.partner[i - 1] - 1))):
            if i - 1 not in self.settled:
                self.unpacked.add(i + 1)
            self.bind_pattern(self.partner[i - 1])  # `({ a } = value)` or `[a, b] = pair`, but not `list[a] = value`
        elif word == "@" and not self.typed and self.around[i] < 0:
            self.decorated = True

    def silenced(self, text):
        """The lines where comments silence the compiler, and whether it checks the members of types elsewhere."""
        matches = list(_UNCHECKED.finditer(text)) if self.typed else []
        found, line, last, lines = set(), 1, 0, [token.line for token in self.tokens[:self.count]] if matches else []
        for match in matches:
            if match.group(1):
                return set(), False
            line, last = line + text.count("\n", last, match.end()), match.end()
            following = bisect(lines, line)
            found.update(lines[following:following + 1])
        return found, self.typed

    def expect_failures(self):
        """Mark functions that a test expects to fail, as in `expect(() => a.b()).toThrow()`, like a `try` block."""
        for i in range(1, self.count):
            callee = self.partner[i - 1] - 1 if self.words[i - 1] == ">" else i - 1
            if self.words[i] == "(" and self.words[callee] in _EXPECTS_TYPE_ERROR and not self.mistaken[i]:
                self.mistaken[i:self.partner[i]] = [True] * (self.partner[i] - i)
            if self.words[i] == "(" and self.words[i - 1] in ("expect", "throws", "rejects") and not self.tried[i]:
                start, end = next(self.parts(i), (i, i))
                if self.deferred(start) and self.fails(i):
                    self.tried[start:end] = [True] * (end - start)

    def fails(self, i):
        """Is the function that the call at i gets first expected to throw what a missing member throws?"""
        parts = list(itertools.islice(self.parts(i), 2))
        if self.words[i - 1] == "expect":
            end, names = self.partner[i] + 1, []
            while self.words[end] == "." and self.is_name(end + 1) and len(names) < 5:
                names.append(self.words[end + 1])
                end += 2
            if "not" in names or not any(map(_FAILS.fullmatch, names)) or self.words[end] != "(":
                return False
            parts = [(), *self.parts(end)]
        kind, value, _ = self.tokens[parts[1][0]] if len(parts) > 1 else ("regex", "", 0)
        return value in ("Error", "TypeError") or kind == "regex" or (kind == "str" and bool(_LACKS_MEMBER.search(value)))

    def deferred(self, i):
        """Does a function start at token i?"""
        i += self.words[i] == "async"
        return self.words[i] == "function" or self.words[i + 1] == "=>" or (self.words[i] == "(" and self.body(i) > 0)

    def owner(self, i):
        """The body of the class or function that `this` belongs to at token i, or -1."""
        passed, i = [], self.around[i]
        while i not in self.owners:
            passed.append(i)
            i = self.around[i]
        self.owners.update(dict.fromkeys(passed, self.owners[i]))
        return self.owners[i]

    def this(self, i):
        """What comes before a name in `meanings` when it is a member of `this` at token i."""
        return f"this.{self.owner(i)}."

    def content(self, body):
        """The members that a class has itself, with None for any. Declarations with one name add up."""
        return self.contents[self.titles.get(body, body)]

    def read_member(self, i, word):
        value = self.assigned(i + 1)
        if self.words[i - 2] in ("this", "super"):
            self.asked[self.owner(i), word, self.words[i - 2] == "super"].append(i)
        if self.words[i - 2] == "this":
            name = self.this(i) + word
            self.places[name].append(i)
            if value:
                self.bind(name, self.meaning(value), again=True)
        elif word == "exports" and self.words[i - 2] == "module":
            self.read_commonjs(i - 2, i + 1)
        elif value and (self.words[i - 3] in (".", "?.") or not self.is_name(i - 2)):
            self.unsure.add(word)

    def read_name(self, i, word, before):
        if word == "this":
            change, title = self.change(i, i + 1), self.titles.get(self.owner(i))
            self.added.append((i, change))
            if change != "":
                self.content(self.owner(i)).add(change)
            if change is None and title:
                self.refilled.add(title)
            elif title and self.words[i + 1] == "." and self.is_name(i + 2):
                self.note_changes(i, i + 3, f"{title}.{self.words[i + 2]}")
            return
        self.places[word].append(i)
        if i in self.settled:
            return
        top = self.around[i] < 0
        if word in _DECLARES and before not in ("as", "<", ",") and self.words[i + 1] != "enum":
            self.read_variables(i, top)
        elif word == "import" and top:
            self.read_import(i + 1)
        elif word == "export" and top:
            self.read_export(i + 1)
        elif word == "exports":
            self.read_commonjs(i, i + 1)
        elif word in _DEFINES:
            self.read_definition(i, word)
        if self.words[i + 1:i + 3] == [".", "prototype"]:
            self.drafts[word].members.update({self.change(i, i + 3)} - {""})
        elif word not in ("exports", "module"):
            self.note_changes(i, i + 1, word)
        value = self.assigned(i + 1)
        if value:
            self.bind(word, self.meaning(value), again=True)
        elif self.words[i + 1] in ("of", "in") and self.words[i - 2] in ("for", "await"):
            self.bind(word, None)

    def note_changes(self, start, end, title):
        """Note what the code does to the thing in tokens start..end-1, and to its members if their names follow."""
        for _ in range(_DEEPEST):
            change = self.change(start, end)
            if change != "":
                self.drafts[title].members.add(change)
            if change is None:
                self.refilled.add(title)
            if self.words[end] != "." or not self.is_name(end + 1):
                break
            title, end = f"{title}.{self.words[end + 1]}", end + 2

    def read_string(self, i):
        """Note a member that is asked for by name, and a module that the file puts something else in place of."""
        text, call = self.tokens[i].value, self.around[i]
        callee = self.words[call - 1] if self.words[call] == "(" and self.is_name(call - 1) else ""
        if self.words[i + 1] == "in" or _ASKS_FOR_NAME.search(callee):
            self.tested.add(text)
        elif self.words[i - 1] == "module" or (
                callee and call == i - 1 and (self.words[i + 1] == "," or self.words[call - 2] == "(")):
            self.replaced.add(text)

    def bind(self, name, meaning, again=False):
        """Note what a name stands for. When it is assigned again, an annotation still holds and null says nothing."""
        if again:
            if name in self.annotated or meaning == "":
                return
            self.meanings[name].discard("")
        if len(self.meanings[name]) < 3:
            self.meanings[name].add(meaning)

    def bind_pattern(self, opening, module=None):
        """Bind the names in a destructuring pattern. If it takes them from a whole module, they are imported."""
        pending = [opening]
        while pending:
            opening = pending.pop()
            if self.partner[opening] in self.settled:
                continue
            self.settled.add(self.partner[opening])
            for key, i, absent in self.pattern(opening):
                if self.words[i] in ("{", "["):
                    pending.append(i)
                elif self.is_name(i) and self.words[i + 1] in (",", "=", "]", "}"):
                    self.bind(self.words[i], (module, key) if module and key and not absent else None)
            module = None

    def bind_target(self, start, end, scope="", default=False):
        """Bind what `name: T = value` or `{ a, b: c } = value` declares.

        Return whether there is a type, what the whole stands for, and where the value starts.
        """
        typed, stop, value = self.target(start, end)
        if typed:
            types = list(self.types(typed, stop))
            meaning = self.typename(*types[0]) if len(types) == 1 else None
        else:
            meaning = None if default else self.meaning(value)
        if typed and self.words[value] == "{" and self.ends(self.after(value)):
            self.literals.append((meaning, value))
        if self.is_name(start):
            self.bind(scope + self.words[start], meaning)
            if typed:
                self.annotated.add(scope + self.words[start])
        elif self.words[start] in ("{", "["):
            self.unpacked.add(value)
            self.bind_pattern(start, meaning[0] if isinstance(meaning, tuple) and meaning[1] in WHOLE else None)
            if self.typed:
                self.patterns.append((start, meaning if typed else None, value))
        self.settled.add(stop - 1)
        return typed, meaning, value

    def bind_type_parameters(self, i):
        if self.words[i] == "<":
            for start, _ in self.parts(i):
                self.bind(self.words[start], None)

    def meaning(self, i):
        """What the expression at i gives."""
        words, name = self.words, _REQUIRED
        if words[i] in ("", "null", "undefined"):
            return "" if self.ends(i + 1) else None
        if words[i] == "new":
            name, end = self.made(i)
            return name if self.ends(end) else None
        if words[i:i + 2] == ["await", "import"]:
            i, name = i + 1, _NAMESPACE
        if words[i] not in ("require", "import") or words[i + 1:i + 4] != ["(", '"', ")"]:
            return None
        end = i + 4
        if words[end] == ".":
            name, end = words[end + 1], end + 2
        return (self.tokens[i + 2].value, name) if self.ends(end) else None

    def read_parameters(self, i):
        self.bind_type_parameters(self.partner[i - 1])
        for start, end in self.parts(i):
            start = first = self.undecorated(start, end)
            while self.words[start] in _ACCESS and self.is_name(start + 1):
                start += 1
            self.bind_target(start + (self.words[start] == "..."), end, default=True)
            if start > first:
                self.bind_target(start, end, self.this(i), default=True)
                self.added.append((i, self.words[start]))
                self.content(self.owner(i)).add(self.words[start])

    def declare(self, i, name):
        """The draft for what the declaration at i introduces. Declarations with one name add up."""
        if self.around[i] >= 0:
            return self.local
        if i == self.exporting:
            self.exports[name].add(name)
        self.declared[name].add(self.words[i])
        return self.drafts[name]

    def read_variables(self, i, top):
        for start, end in self.declarators(i + 1):
            typed, meaning, value = self.bind_target(start, end, default=self.words[self.after(start)] in ("of", "in"))
            if top and self.is_name(start):
                draft = self.declare(i, self.words[start])
                if typed and meaning != "Record":
                    draft.bases.append(meaning)
                elif not isinstance(meaning, tuple):
                    self.read_value(draft, value, "" if typed else self.words[start])

    def read_definition(self, i, word):
        """Read a class, function, interface, type, enum or namespace, if the word at i is that keyword."""
        token = i + 1 + (self.words[i + 1] == "*")
        following = self.after(token + 1) if self.words[token + 1] == "<" else token + 1
        if word == "class" and self.words[token] in _DEFINES["class"]:
            self.read_class(i, self.local)
            return
        if not self.is_name(token) or self.words[following] not in _DEFINES[word]:
            return
        self.bind(self.words[token], None)
        self.bind_type_parameters(token + 1)
        draft = self.declare(i, self.words[token])
        if word == "function" and draft is not self.local:
            self.functions[self.words[token], ""].append((False, following, frozenset()))
        if word in ("class", "interface"):
            if self.decorated:
                draft.members.add(None)  # a decorator can add members, though not in TypeScript
                self.decorated = False
            self.read_class(i, draft, "" if draft is self.local else self.words[token])
        elif word == "enum":
            for part in self.parts(following):
                name, token = self.member(*part)
                self.settled.add(token)
                draft.members.add(name)
        elif word == "type":
            self.settled.add(token)
            self.read_type(draft, following + 1)
        else:
            draft.members.add(None)

    def read_type(self, draft, start):
        """Add the members of the type that starts there. In a union or an intersection any part may have them."""
        end = start
        while self.words[end] not in ("", ";", "=", ")", "]", "}") and (end == start or not self.breaks(end)):
            end = self.after(end)
        for start, end in self.types(start, end):
            if self.words[start] == "{" and self.after(start) == end:
                draft.members.update(self.member(*part)[0] for part in self.entries(start))
            else:
                draft.bases.append(self.typename(start, end) or "")

    def read_class(self, i, draft, title=""):
        """Read a class or interface and return the token after it. The members of a class are bound as `this.name`."""
        self.settled.add(i)
        header, brace = {}, i + 1
        while self.words[brace] != "{":
            word = self.words[brace]
            if word in ("", ";", ":", "=", ")", "]", "}", "class", "interface") or (
                    word == "<" and self.partner[brace] < 0):
                draft.members.add(None)
                return i
            header[word] = brace
            brace = self.after(brace)
        if draft is not self.local:
            self.bodies.append((draft, brace))
        bases = [self.typename(*part) for part in self.split(header.get("extends", brace) + 1, header.get("implements", brace))]
        draft.bases.extend(bases)
        self.owners[brace], self.bases[brace] = brace, bases[0] if bases else None
        self.named_bodies[self.words[i + 1]].add(brace)
        if self.words[i + 1] not in _DEFINES["class"]:
            self.titles[brace] = self.words[i + 1]
        generic, decorated = frozenset(self.type_parameters(i + 1) | self.type_parameters(i + 2)), False
        if title and self.words[i] == "class":
            self.functions[title, "constructor"] += [(False, -1, generic)] * self.is_decorated(i)
        for start, end in self.entries(brace):
            name, token = self.member(start, end)
            draft.members.add(name)
            self.content(brace).add(name)
            self.defined_here.add(token)
            decorated |= self.words[start] == "@"
            if title and name and self.words[i] == "class":
                opening = -1 if decorated else self.parameters(start, token, end)
                self.functions[title, name].append(("static" in self.words[start:token], opening, generic))
            decorated &= not name  # The decorators of a member can stand on a line of their own.
            if self.words[i] == "class" and token < end and self.is_name(token):
                typed, _, value = self.bind_target(token, end, f"this.{brace}.", default=self.words[token + 1] in ("(", "<"))
                if title and not typed and value < end and "static" in self.words[start:token]:
                    self.read_inner(title, name, value)
        return self.after(brace)

    def is_decorated(self, i):
        """Is there a decorator before the class at token i?"""
        while self.words[i - 1] in ("export", "default", "abstract", "declare"):
            i -= 1
        i -= 1
        while self.words[i] in (")", ">") and self.partner[i] >= 0:
            i = self.partner[i] - 1
        while self.words[i - 1] == ".":
            i -= 2
        return self.words[i - 1] == "@"

    def parameters(self, start, token, end):
        """The bracket with the parameters of the member that is named at `token`, or -1 for anything but a function."""
        if self.words[token - 1] in ("get", "set") and token > start:
            return -1
        i = self.after(token)
        if self.words[i] in ("(", "<"):
            i = self.after(i) if self.words[i] == "<" else i
            return i if self.words[i] == "(" and i < end else -1
        return self.function(i + 1) if self.words[i] in (":", "=") and i < end else -1

    def read_inner(self, title, name, i):
        """Read the object or class at i as a thing of its own, "title.name"."""
        known = self.words[i] in ("{", "class", "new") or self.words[i:i + 2] == ["Object", "."] or (
            self.typed and self.is_name(i))
        if name and "." not in name and known and title.count(".") < _DEEPEST:
            title = f"{title}.{name}"
            self.declared[title].add("const")
            self.nested.add(title)
            self.read_value(self.drafts[title], i, title)

    def read_value(self, draft, i, title=""):
        """Add the members of the object or class that the expression at i gives. Any other value may have any.

        With a title the objects in it are read too.
        """
        end = 0
        if self.words[i:i + 2] == ["Object", "."] and self.words[i + 2] in _RETURNS_IT:
            self.read_value(draft, i + 4, title)
            end = self.after(i + 3)
        elif self.words[i] == "{":
            end, hidden, later = self.after(i), False, set()
            self.bodies.append((draft, i))
            for start, stop in reversed(list(self.parts(i))):
                name, token = self.member(start, stop)
                draft.members.add(None if name == "__proto__" else name)
                hidden |= name is None  # What comes later may replace a member.
                value = self.after(token) + (self.after(token) < stop)
                if title and name:
                    opening = -1 if hidden or name in later else self.parameters(start, token, stop)
                    self.functions[title, name].append((False, opening, frozenset()))
                if title and not hidden and name not in later and (value == stop or self.words[value - 1] == ":"):
                    self.read_inner(title, name, token if value == stop else value)
                later.add(name)
        elif self.words[i] == "class":
            end = self.read_class(i, draft, title)
        elif title and self.function(i) >= 0:
            self.functions[title, ""].append((False, self.function(i), frozenset()))
            draft.members.add(None)
            return
        elif self.words[i] == "new" or (self.typed and self.is_name(i)):
            # In plain JavaScript an alias can also be used to add members.
            name, end = self.made(i) if self.words[i] == "new" else self.named(i)
            draft.bases.append(name if self.ends(end) else None)
        constant = self.words[end:end + 2] == ["as", "const"] or self.words[end] == "satisfies"
        if not end or not (constant or self.ends(end)):
            draft.members.add(None)
            self.refilled.add(title)  # The type that `as` names may have more in them.

    def change(self, start, end):
        """What the code does to the thing in tokens start..end-1: the member that it adds, None for any, or ""."""
        following = self.words[end]
        if following == ".":
            return self.words[end + 1] if self.assigned(end + 2) else ""
        if following == "[":
            changed = self.partner[end] not in self.settled and self.assigned(self.after(end))
        elif following in (",", ")"):
            changed = self.given_members(start, end) or self.given_for_effect(start, end)
        else:
            changed = self.assigned(end)
        return None if changed else ""

    def callee(self, start, end):
        """What comes before "(" if tokens start..end-1 are the first argument of a call, else an empty token."""
        called = self.words[start - 1] == "(" and self.words[end] in (",", ")") and self.complete(start - 2)
        return start - 2 if called else self.count

    def given_members(self, start, end):
        """Are tokens start..end-1 what a call such as `Object.assign(it, ...)` adds members to?"""
        return _ADDS_MEMBERS.match(self.words[self.callee(start, end)])

    def given_for_effect(self, start, end):
        """Is it passed to a call like `plugin(it);`? In plain JavaScript that may add members too."""
        first = self.callee(start, end)
        if self.typed or self.words[start] == "this" or self.words[first] in ("", *_CONDITIONS) or self.body(start - 1):
            return False
        for _ in range(20):
            if self.words[first] in (")", "]"):
                first = self.partner[first] - 1
            elif self.words[first - 1] in (".", "?."):
                first -= 2
        return self.words[first] not in ("Object", "JSON", "console") and (
            self.words[first - 1] in ("", ";", "{", "}", ")", "else", "=>") or self.breaks(first))

    def read_import(self, i):
        """Bind the names of `import a, { b as c }, * as d from "x"`, where token i comes after `import`."""
        found = []
        i += self.words[i] == "type" and self.words[i + 1] not in ("from", ",", "=")
        if self.is_name(i):
            found.append(("default", self.words[i]))
            i += 1
            if self.words[i] == "=":
                self.bind_target(i - 1, self.count)
            i += self.words[i] == ","
        if self.words[i] == "*":
            found.append((_NAMESPACE, self.words[i + 2]))
            i += 3
        elif self.words[i] == "{":
            pairs, i = jsimports._braced(self.tokens, i)
            found += pairs
        if self.words[i] == "from" and self.tokens[i + 1].kind == "str":
            for original, name in found:
                self.bind(name, (self.tokens[i + 1].value, original))

    def read_export(self, i):
        """Read what comes after `export`, unless it is a declaration. That follows by itself."""
        i = self.undecorated(i, self.count)
        i += self.words[i] == "type" and self.words[i + 1] in ("{", "*")
        if self.words[i] == "{":
            pairs, end = jsimports._braced(self.tokens, i)
            spec = self.tokens[end + 1].value if self.words[end] == "from" else None
            for original, name in pairs:
                self.exports[name].add((spec, original) if spec else original)
        elif self.words[i:i + 2] == ["*", "from"]:
            self.stars.append(self.tokens[i + 2].value)
        elif self.words[i:i + 2] == ["*", "as"]:
            self.exports[self.words[i + 2]].add((self.tokens[i + 4].value, _NAMESPACE))
        elif self.words[i] in ("default", "="):
            self.give("default" if self.words[i] == "default" else _REQUIRED, i + 1)
        else:
            while self.words[i] in ("declare", "abstract", "async") or self.words[i:i + 2] == ["const", "enum"]:
                i += 1
            self.exporting = i

    def read_commonjs(self, start, end):
        """Read `module.exports = value` or `exports.name = value`. Tokens start..end-1 stand for the exports."""
        value, name = self.assigned(end), self.change(start, end)
        if not value and self.words[end] == "." and self.is_name(end + 1):
            self.note_changes(start, end + 2, f"{_REQUIRED}.{self.words[end + 1]}")
            if not name:
                self.note_changes(start, end + 2, f"exports.{self.words[end + 1]}")
        if value:
            name = _REQUIRED if self.words[start] == "module" else ""
        else:
            self.drafts[_REQUIRED].members.add(name)
            value = self.assigned(end + 2)
        if not name:
            return
        if self.around[start] >= 0 or self.words[start - 1] == "=":
            self.exports[name].add(None)  # only under a condition, later, or as one of several names
            return
        self.give(name, value)
        whole = [self.meaning(value)] if name == _REQUIRED else []
        for start, end in self.parts(value) if whole and self.words[value] == "{" else ():
            name, i = self.member(start, end)
            if self.words[start] == "...":
                whole.append(self.meaning(start + 1))
            elif name and self.words[i + 1] == ":":
                self.give(name, i + 2)
            elif name:
                self.exports[name].add(name if i + 1 == end else None)
        self.stars += [meaning[0] for meaning in whole if isinstance(meaning, tuple) and meaning[1] == _REQUIRED]

    def give(self, name, i):
        """Export the value of the expression at i. An export with several values is not clear."""
        i += self.words[i] == "abstract"
        value = self.meaning(i)
        if self.words[i] in ("class", "interface") and self.words[i + 1] not in _DEFINES["class"]:
            value = self.words[i + 1]
        elif self.is_name(i) and self.ends(i + 1):
            value = self.words[i]
        elif not isinstance(value, tuple):
            value = name if name == _REQUIRED else "exports." + name
            self.declared[value].add(name)
            self.read_value(self.drafts[value], i, value)
        self.exports[name].add(value)

    def imported(self, name):
        """The (spec, name) that `Y` or `ns.Y` stands for wherever it appears, or None."""
        first, _, rest = (name or "").partition(".")
        meaning = _only(self.meanings.get(first, ()))
        if not isinstance(meaning, tuple) or (rest and meaning[1] not in WHOLE):
            return None
        return (meaning[0], rest) if rest else meaning

    def thing(self, name):
        """The imported thing that a variable or `this.name` stands for or is an instance of, and which of them."""
        for _ in range(_MOST_BASES if name.startswith("this.") else 0):
            _, body, member = name.split(".", 2)
            inherited = _only(self.named_bodies.get(self.bases.get(int(body)), ()))
            if name in self.meanings or inherited is None:
                break
            name = f"this.{inherited}.{member}"
        meaning = _only(self.meanings.get(name, ()))
        return (meaning, False) if isinstance(meaning, tuple) else (self.imported(meaning), True)

    def members(self):
        exported, origins, defined = {}, {}, {}
        for draft, brace in self.bodies:
            inside = bisect(self.added, (brace,)), bisect(self.added, (self.partner[brace],))
            draft.members.update(name for _, name in self.added[slice(*inside)] if name != "")
        if _REQUIRED in self.exports:
            self.exports["default"] = self.exports["default"] or self.exports[_REQUIRED]
        for name, values in self.exports.items():
            value = _only(values)
            if name == _REQUIRED and value in self.drafts:
                self.drafts[value].members.update(self.drafts[name].members)
                self.refilled |= {value + title[len(_REQUIRED):] for title in self.refilled if title.startswith(_REQUIRED + ".")}
            origin = value if isinstance(value, tuple) else self.imported(value)
            if origin and not (value in self.drafts and self.drafts[value].members):
                origins[name] = origin
            else:
                exported[name] = value or ""
        for name, (members, bases) in self.drafts.items():
            if self.is_refilled(name):
                members.add(None)
            known = frozenset(member for member in members if member and member[0] != "#")
            if name in self.declared and not any(isinstance(meaning, tuple) for meaning in self.meanings.get(name, ())):
                # The values of `const X = {...}` are often given the name X too. Such a type says nothing about X.
                unread = None in members or None in bases or ("" in bases and self.declared[name] == {"type"})
                defined[name] = Shape(known, tuple(self.imported(base) or base for base in bases if base), unread)
            if (name not in defined or defined[name].open) and name not in self.nested:
                self.unsure |= known
        # TypeScript wants every member declared, whatever a module sets.
        unsure, checked, direct = frozenset(() if self.typed else self.unsure), set(), set()
        uses = self.uses(checked, direct)
        valued = frozenset((use.owners[0], use.member) for use in uses) - direct
        twofold = frozenset(name for name, words in self.declared.items() if "enum" in words or words > {"type"})
        return Members(defined, exported, origins, tuple(self.stars), uses + (self.calls() if self.strict else ()), unsure,
                       frozenset(checked), self.needed, self.signatures() if self.typed else {}, twofold, valued)

    def is_refilled(self, name):
        """May something replace the members of a thing, or of one that it is a member of?"""
        parts = name.split(".")
        return not self.refilled.isdisjoint(".".join(parts[:count]) for count in range(1, len(parts) + 1))

    def signatures(self):
        """Members.signatures. Overloads have no body, and what implements them does not count."""
        found, special = {}, self.places.get("arguments", ())
        for (name, member), functions in self.functions.items():
            if len(self.declared.get(name, ())) != 1 or (self.declared[name] != {"class"} and self.is_refilled(name)):
                continue
            known = []
            for static in (False, True):
                group = [(opening, self.body(opening), generic) for which, opening, generic in functions if which == static]
                overloads = [function for function in group if function[0] >= 0 and not function[1]]
                for opening, body, generic in overloads or group:
                    last = self.after(body or opening)
                    plain = opening >= 0 and bisect(special, opening) == bisect(special, last)
                    known.append(self.arity(opening, generic) if plain else None)
            found[name, member] = tuple(known) if len(known) <= _MOST_OVERLOADS else (None,)
        return found

    def receivers(self):
        """Each expression for an imported thing or an instance of one, as ((spec, name), is it an instance?, start, end)."""
        for name, places in self.places.items():
            owner, instance = self.thing(name)
            if name == "new":
                for i in places:
                    made, end = self.made(i)
                    grouped = self.partner[end] == i - 1 and not self.complete(i - 2)
                    yield self.imported(made), True, i - grouped, end + grouped
                continue
            spans = [(i - 2 * name.startswith("this."), i + 1) for i in places] if owner else []
            if instance and any(self.narrows(*span) for span in spans):
                continue
            for start, end in spans:
                if not instance and owner[1] in WHOLE and self.words[end] == "." and self.is_name(end + 1):
                    yield (owner[0], self.words[end + 1]), False, start, end + 2
                yield owner, instance, start, end
        # A class may get members from those that extend it and from a function that is called with its `this`.
        others = {self.titles.get(body, body) for body, base in self.bases.items() if base in self.named_bodies}
        others.update(body for body in self.contents if isinstance(body, int) and body not in self.bases)
        supplied = set().union(*[self.contents[other] for other in others])
        for (body, member, above), places in self.asked.items():
            owner = self.inherited(body, member, above) if above or member not in supplied else None
            for i in places if owner else ():
                yield owner, True, i - 2, i - 1

    def inherited(self, body, member, above):
        """The imported class that has to supply `this.member` in a class body, or None if something else may.

        `above` is for `super.member`, which the class itself does not supply.
        """
        if member[0] == "#" or (member in self.unsure and not self.typed):
            return None
        for _ in range(_MOST_BASES):
            added = self.drafts[self.titles[body]].members if self.titles.get(body) in self.drafts else ()
            if not above and any(member in names or None in names for names in (self.content(body), added)):
                return None
            base = self.bases.get(body)
            owner, above = self.imported(base), False
            if owner or base is None:
                return owner
            body = _only(self.named_bodies.get(base, ()))
        return None

    def narrows(self, start, end):
        """Is the variable in tokens start..end-1 tested for a more special type?"""
        return self.words[end] == "instanceof" or _TYPE_GUARD.match(self.words[self.callee(start, end)])

    def uses(self, checked, direct):
        """The members of imported things that this file needs.

        Those that it tests are added to `checked`, and those that it asks of the thing itself to `direct`.
        """
        found, excused = {}, set()

        def use(owner, member, i, more):
            key, line = (owner, member), self.tokens[i].line
            if line not in self.unchecked:
                found[key] = min((self.tried[i], line), found.get(key, (True, line)))
                if more and not self.tried[i]:
                    self.needed[key] = min(line, self.needed.get(key, line))

        for owner, instance, start, end in self.receivers():
            of_class = self.words[end:end + 2] == [".", "prototype"]
            end += 2 * of_class
            # The members of an instance have types that are not followed.
            for _ in range(1 if instance or of_class or not owner or owner[1] in WHOLE else _DEEPEST):
                end += self.words[end] == "!"
                if self.given_members(start, end):
                    excused.add((owner, None))
                if not owner or self.words[end] not in (".", "?.") or not self.is_name(end + 1) or self.words[start - 1] == "@":
                    break
                member, end = self.words[end + 1], end + 2
                use(owner, member, end - 1, self.needs_more(start, end))
                if not instance:
                    direct.add((owner, member))
                allowed, inner = self.allows_nothing(start, end), (owner[0], f"{owner[1]}.{member}")
                if allowed:
                    (checked if allowed == "asks" and self.strict else excused).add((owner, member))
                if allowed == "sure":
                    excused.add((inner, None))
                owner = inner
        for meaning, brace in self.literals:
            keys = [self.member(*part) for part in self.parts(brace)] if self.imported(meaning) else ()
            for name, i in keys if all(name for name, _ in keys) else ():
                use(self.imported(meaning), name, i, False)
        for opening, meaning, value in self.patterns:
            owner, instance = self.imported(meaning), True
            if not owner and self.ends(value + 1):
                owner, instance = self.thing(self.words[value])
            for name, i, absent in self.pattern(opening) if owner else ():
                if name and (self.strict or not absent):
                    use(owner, name, i, self.words[i] in ("{", "["))
                    if not instance:
                        direct.add((owner, name))
                    if absent:
                        checked.add((owner, name))
        return tuple(sorted(
            needs.Use(line, (owner,), member, None, optional) for (owner, member), (optional, line) in found.items()
            if member not in _COMMON and member not in self.tested and owner[0] not in self.replaced
            and owner[1] != _NAMESPACE and not excused.intersection(((owner, member), *self.outers(owner)))))

    def calls(self):
        """The calls of imported functions, methods and classes, by the number of their arguments."""
        found, unchecked = {}, sorted(self.unchecked)
        # What require() gives may have any type, unless it stands in `import a = require("b")`.
        untyped = {self.tokens[i + 2].value for i in self.places.get("require", ()) if self.words[i - 3] != "import"}

        def call(owner, member, i, end, new=False):
            end += self.words[end] in ("!", "?.")
            end = self.after(end) if self.words[end] == "<" else end
            last = max(self.partner[end], i) if self.words[end] == "(" else i
            count = self.arguments(end) if last > i else 0 if new else None
            lines = self.tokens[i].line, self.tokens[last].line
            if count is not None and not self.mistaken[i] and (
                    bisect(unchecked, lines[0] - 1) == bisect(unchecked, lines[1])):
                key = owner, member, Given(count, new)
                found[key] = min((self.tried[i], lines[0]), found.get(key, (True, lines[0])))

        for owner, instance, start, end in self.receivers():
            if not owner or owner[1] in WHOLE:
                continue
            if not instance and self.is_call(start, end):
                call(owner, "", start, end)
            for _ in range(1 if instance else _DEEPEST):
                end += self.words[end] == "!"
                if self.words[end] not in (".", "?.") or not self.is_name(end + 1):
                    break
                member, end = self.words[end + 1], end + 2
                if member not in _COMMON and member not in self.tested:
                    call(owner, member, end - 1, end)
                owner = owner[0], f"{owner[1]}.{member}"
        for i in self.places.get("new", ()):
            name, end = self.named(i + 1)
            if self.imported(name):
                call(self.imported(name), "", i, end, new=True)
        for i in self.places.get("super", ()):
            owner = self.imported(self.bases.get(self.owner(i)))
            if owner and self.words[i + 1] == "(":
                call(owner, "", i, i + 1, new=True)
        return tuple(sorted(needs.Use(line, (owner,), member, given, optional)
                            for (owner, member, given), (optional, line) in found.items()
                            if owner[0] not in self.replaced and owner[0] not in untyped))

    def is_call(self, start, end):
        """Is the name in tokens start..end-1 called where it stands, rather than the name of a member or a method?"""
        end = self.after(end) if self.words[end] == "<" else end
        if self.words[end] == "?." or end - start > 1 and self.words[start + 1] == ".":
            return True
        if self.words[end] != "(" or self.words[start - 1] in ("new", "function", "@") or start in self.defined_here or (
                self.body(end)):
            return False
        if self.words[self.partner[end] + 1] == ":" and (self.words[start - 1] in _BEFORE_MEMBER or self.breaks(start)):
            return False
        following = [self.after(first) for first, _ in self.parts(end)]
        return not any(self.words[i] == ":" or self.words[i:i + 2] == ["?", ":"] for i in following)

    def arguments(self, opening):
        """How many arguments a bracket holds, or None if that is not certain."""
        starts = [start for start, _ in self.parts(opening)]
        unclear = any(self.words[i] == "..." for i in starts) or any(
            self.partner[i] > i and self.complete(i - 1) and self.words[self.after(i)] not in _AFTER_TYPES
            for i in self.walk(opening + 1, self.partner[opening]) if self.words[i] == "<")
        return None if unclear else len(starts)

    def outers(self, owner):
        """An owner and those it is a member of, each with None for all that they have."""
        spec, parts = owner[0], owner[1].split(".")
        return [((spec, ".".join(parts[:count])), None) for count in range(1, len(parts) + 1)]

    def grouped(self, start, end):
        """Tokens start..end-1 with the parentheses that only group them."""
        while self.words[start - 1] == "(" and self.words[end] == ")" and not self.complete(start - 2) and not self.markup(end):
            start, end = start - 1, end + 1
        return start, end

    def markup(self, i):
        """Does the bracket at i close the first {expression} in JSX? An element is read as those and an empty string."""
        i += 1
        while self.words[i] == "(":
            i = self.after(i)
        return self.tokens[i][:2] == ("str", "")

    def needs_more(self, start, end):
        """Does the code around the value in tokens start..end-1 use what is in it, so that it fails on undefined?"""
        start, end = self.grouped(start, end)
        end += self.words[end] == "!"
        start -= self.words[start - 1] == "await"
        tagged = self.tokens[end].kind in ("str", "template") and not self.breaks(end)
        return (self.words[end] in ("(", ".", "[", "${") or tagged or self.words[start - 1] in _TAKES_MEMBERS
                or start in self.unpacked)

    def allows_nothing(self, start, end):
        """Does the code around the value in tokens start..end-1 cope when it is undefined?

        "sure" means that it sets the value or expects it to be absent, and "asks" that it tests it.
        """
        start, end = self.grouped(start, end)
        if self.words[end] in ("(", ".", "["):
            return ""
        if self.assigned(end) or self.words[start - 1] == "delete":
            return "sure"
        return "" if not self.tests(start, end) else "sure" if self.asserts(self.around[start]) else "asks"

    def asserts(self, opening):
        """Does the bracket hold the arguments of a call like expect(...) or assert.equal(...)?"""
        first = callee = opening - 1 if opening > 0 and self.words[opening] == "(" else self.count
        for _ in range(5):
            first -= 2 * (self.words[first - 1] == ".")
        return self.words[first] in _ASSERTS or (self.words[first] == "t" and first < callee)

    def tests(self, start, end):
        """Does the code around the value in tokens start..end-1 ask whether it is there?"""
        before, after = self.words[start - 1], self.words[end]
        if after == "?." or before in ("!", "typeof"):
            return True
        if self.compared_to_nothing(end, 1) or self.compared_to_nothing(start - 1, -1):
            return True
        if before in _BINDS_TIGHTER or (before == "=" and self.words[start - 2] in ("=", "!", "<", ">")):
            return False
        if after in ("&&", "||", "?") or (after == ")" and before in ("&&", "||")):
            return True
        callee, rest = self.words[self.callee(start, end)], end
        while rest < end + 8 and self.words[rest] != ";" and not self.breaks(rest):
            rest += 1
        return callee in ("if", "while") or (
            callee != "" and any(map(_EXPECTS_NOTHING.search, (callee, *self.words[end:rest]))))

    def compared_to_nothing(self, i, step):
        """Is there `=== undefined`, `!= null` or the like at i, read in the direction of step?"""
        first = i
        while self.words[i] in ("=", "!"):
            i += step
        return abs(i - first) > 1 and self.words[i] in ("undefined", "null", "void")


def collect(path, tokens, text=""):
    """What one file defines, exports and uses. Nothing at all if it cannot be read for certain.

    The comments that silence the compiler are only known with the `text`.
    """
    try:
        return _Reader(path, tokens or (), text).members()
    except (_Unbalanced, RecursionError):
        return Members({}, {}, {}, (), ())


class Lookup:
    """Looks members up in one version of the repository.

    read(path) gives the Members of a module and target(importer, spec) the path that an import loads. Both
    give None when there is nothing to read.
    """

    def __init__(self, read, target):
        self.read = read
        self.target = lru_cache(maxsize=None)(target)
        self.defining = lru_cache(maxsize=None)(self.search)

    def search(self, path, name):
        """The file that defines what a module exports under a name, and its name there, or (None, name)."""
        pending, seen, followed, visited = [(path, name)], set(), 0, 0
        while pending and visited < _FARTHEST:
            path, name = pending.pop()
            visited += 1
            module = self.read(path) if path else None
            if module is None:
                continue
            if name in module.exported:
                return path, module.exported[name]
            places = []
            if name in module.origins:
                spec, original = module.origins[name]
                pending, places = [], [(self.target(path, spec), original)]
            elif name not in ("default", *WHOLE):
                places = [(self.target(path, spec), name) for spec in module.stars[:_MOST_STARS - followed]]
                followed += len(places)
            pending += [place for place in dict.fromkeys(places) if place not in seen]
            seen.update(places)
        return None, name

    def answer(self, importer, use):
        """The file that defines the thing or its member, and "", a problem, or None when that is not known.

        That a called member is not there is the problem of another use, which has nothing given.
        """
        spec, name = use.owners[0]
        user, loaded = self.read(importer), self.target(importer, spec)
        # What plain JavaScript defines has no declared type, so a test of its members may be meant.
        checked = bool(user) and (use.owners[0], use.member) in user.checked
        name, *inner = [name] if name in WHOLE else name.split(".")
        first = self.defining(loaded, name)
        for member in inner:
            first = self.inner(first, member)
        if use.given is not None:
            return self.call(first, use.member, use.given) or (first[0] or loaded, None)
        if user and (use.owners[0], use.member) in user.valued and first[0] and first[1] in self.read(first[0]).twofold:
            return first[0], None
        pending, seen, certain = [first], set(), True
        while pending:
            path, local = place = pending.pop()
            if place in seen:
                continue
            seen.add(place)
            module = self.read(path) if path and len(seen) < _FARTHEST else None
            shape = module.defined.get(local) if module else None
            if shape is None:
                certain = False
                continue
            if use.member in shape.members:
                return path, ""
            certain &= not shape.open and use.member not in module.unsure and (not checked or path.endswith(_TYPED))
            pending += [(path, base) if isinstance(base, str) else self.defining(self.target(path, base[0]), base[1])
                        for base in shape.bases]
        return (first[0], f"has no {use.member!r}") if certain else (first[0] or loaded, None)

    def call(self, place, member, given):
        """The file with the definition that a call reaches, and its problem with the arguments, or None."""
        member = member or ("constructor" if given.new else "")
        for _ in range(_MOST_BASES):
            path, local = place
            module = self.read(path) if path and path.endswith(_TYPED) else None
            shape = module.defined.get(local) if module else None
            found = module.signatures.get((local, member)) if shape else None
            if found:
                return path, _mismatch(found, given.count)
            if found is not None and not (shape.bases or shape.open):
                return path, _mismatch(((0, 0),), given.count)
            if not shape or member in shape.members or len(shape.bases) != 1 or (shape.open and member):
                break
            base = shape.bases[0]
            place = (path, base) if isinstance(base, str) else self.defining(self.target(path, base[0]), base[1])
        return None

    def inner(self, place, member):
        """The place of an object that is a member of the thing at `place` or of its base, or (None, "")."""
        for _ in range(_MOST_BASES):
            path, local = place
            module = self.read(path) if path else None
            shape = module.defined.get(local) if module else None
            if shape and member in shape.members:
                return path, f"{local}.{member}"
            if not shape or shape.open or len(shape.bases) != 1:
                break
            base = shape.bases[0]
            place = (path, base) if isinstance(base, str) else self.defining(self.target(path, base[0]), base[1])
        return None, ""


def _mismatch(signatures, count):
    """Why TypeScript rejects this number of arguments, "" if it accepts it, None if that is not known."""
    if None in signatures:
        return None
    if any(least <= count and (most is None or count <= most) for least, most in signatures):
        return ""
    least, most = signatures[-1]
    verb, number = ("needs", least) if count < least else ("takes", most)
    return f"{verb} {number} argument{'' if number == 1 else 's'}, not {count}"


def _rejects(new, old):
    """Is there a number of arguments that one of the `old` signatures takes and none of the `new` ones?"""
    if None in old or None in new:
        return False
    for least, most in old:
        for other, limit in sorted(new, key=lambda signature: signature[0]):
            if other <= least:
                least = float("inf") if limit is None else max(least, limit + 1)
        if least != float("inf") and (most is None or least <= most):
            return True
    return False


def _narrowed(before, after):
    """The functions, classes and methods that reject a number of arguments which they took before."""
    names = defaultdict(list)
    for name, local in before.exported.items():
        names[local] += [name] * (len(names[local]) < _MOST_BASES)
    for (thing, member), old in before.signatures.items():
        for name, other in ((thing, thing), *((name, after.exported.get(name)) for name in names[thing])):
            new = after.signatures.get((other, member))
            if new is not None and (_rejects(new, old) if new and old else new != old):
                yield from (member,) if member not in ("", "constructor") else (thing, name)


def holders(members, name):
    """The classes and objects that have a member of this name."""
    return {owner for owner, shape in members.defined.items() if shape and name in shape.members}


def heirs(members, name):
    """Those among them that derive from something else in the module."""
    return {owner for owner in holders(members, name) if any(isinstance(base, str) for base in members.defined[owner].bases)}


def lost(before, after):
    """The members that things had before and lack after, and what takes other numbers of arguments, as far as known."""
    pairs = [(shape, after.defined.get(name)) for name, shape in before.defined.items()]
    pairs += [(before.defined.get(local), after.defined.get(after.exported.get(name)))
              for name, local in before.exported.items()]
    return {member for old, new in pairs if old and new and not (old.open or new.open)
            for member in old.members - new.members}.union(_narrowed(before, after))
