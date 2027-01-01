"""Members and signatures that a Python module defines, and those it uses of other modules.

Nothing is executed. An answer is given only when the text leaves no doubt: what a decorator, a
metaclass, an unknown base or a second binding could change is unknown.
"""
import abc
import ast
import builtins
from typing import NamedTuple

import needs
import pyimports


_ERRORS = pyimports._ATTRIBUTE_ERRORS | {"TypeError"}
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_MOST = 12  # nested expressions, bases of a class or definitions of a name that are looked at
_MOST_STARS = 1000  # star imports that are followed for one name
_LOOSE = {"typing", "collections.abc"}  # what an annotation with one of their names says may hold for any class
_SAME_MODULE = {"typing_extensions": "typing", "django.db.models.enums": "django.db.models"}
_KEEPS_SIGNATURE = {"builtins.staticmethod", "builtins.classmethod", "abc.abstractmethod", "typing.override",
                    "typing.final", "functools.lru_cache", "functools.cache", "contextlib.contextmanager",
                    "contextlib.asynccontextmanager"}
_ATTRS = {package + "." + name for package in ("attr", "attrs")
          for name in ("s", "attrs", "define", "frozen", "mutable", "dataclass")}
_KEEPS_CLASS = _ATTRS | {"dataclasses.dataclass", "functools.total_ordering", "typing.final",
                         "typing.runtime_checkable", "enum.unique"}
_METACLASSES = {"abc.ABCMeta", "enum.EnumMeta", "enum.EnumType"}
# Classes outside the repository that many projects build on, with what they give their subclasses.
_ADDS_NOTHING = {"builtins.object", "abc.ABC", "typing.Generic"}
_ENUM = {"name", "value"}
_CHOICES = _ENUM | {"label", "choices", "labels", "values", "names"}
_KNOWN = {"typing.Protocol": set(), "typing.TypedDict": set(dir(dict)),
          "typing.NamedTuple": {"_asdict", "_field_defaults", "_fields", "_make", "_replace"} | set(dir(tuple)),
          "enum.Enum": _ENUM, "enum.Flag": _ENUM, "enum.IntEnum": _ENUM | set(dir(int)),
          "enum.IntFlag": _ENUM | set(dir(int)), "enum.StrEnum": _ENUM | set(dir(str)),
          "django.db.models.TextChoices": _CHOICES | set(dir(str)),
          "django.db.models.IntegerChoices": _CHOICES | set(dir(int))}


class Given(NamedTuple):
    """The arguments of a call. The two flags say whether *x and **x are passed."""
    count: int
    keywords: tuple
    more_positional: bool
    more_keywords: bool
    instance: bool = False  # called on an instance, not on the class itself


class Signature(NamedTuple):
    """The parameters of a function. `receiver` is "self" or "cls" if a method fills the first one."""
    positional: tuple
    keyword: frozenset
    required: tuple
    more_positional: bool = False
    more_keywords: bool = False
    receiver: str = ""


class Field(NamedTuple):
    """A field of a dataclass or a NamedTuple class. `init` says whether it is an argument."""
    name: str
    required: bool = True
    keyword_only: bool = False
    init: bool = True


class Class(NamedTuple):
    members: dict        # {name: [Signature, or None for anything but a plain method, ...]}
    doubtful: frozenset  # names that the module sets on objects of unknown type
    bases: tuple         # (level, module, name), level None for a class of the same module, None if it has no name
    open: bool           # it may have other members
    generated: str       # what writes the constructor: "dataclass", "tuple", "unknown", or "" for nothing
    fields: tuple


class Members(NamedTuple):
    classes: dict    # {name: Class, or None if it is defined twice}, with "Outer.Inner" for a class inside another one
    functions: dict  # {name: [Signature or None, ...]}
    origins: dict    # {name: (level, module, original name), or None for any other binding}
    uses: tuple = ()
    stars: tuple = ()  # (level, module) of each `from module import *`
    shared: dict = {}  # {member: imported classes whose objects may get it here}, with None for any member or class

    @property
    def own(self):
        """Names that the module defines rather than imports."""
        return {*self.classes, *self.functions}

    def binds(self, name):
        return name in self.classes or name in self.functions or name in self.origins


def _mismatch(signature, given):
    """Why Python rejects a call, "" if it accepts it, None if that depends on *x or **x."""
    filled = 1 if signature.receiver else 0
    positional, count = signature.positional, given.count + filled
    by_position = set(positional[:count])
    if count > len(positional) and not signature.more_positional:
        takes = len(positional) - filled
        return f"takes {takes} positional argument{'' if takes == 1 else 's'}, not {given.count}"
    for name in given.keywords:
        if name not in signature.keyword:
            if not signature.more_keywords:
                return f"does not take {name!r}"
        elif name in by_position:
            return f"gets {name!r} twice"
    by_keyword = signature.keyword.intersection(given.keywords)
    missing = [name for name in signature.required if name not in by_position and name not in by_keyword]
    for name in missing:
        if not (given.more_positional and name in positional or given.more_keywords and name in signature.keyword):
            return f"needs {name!r}"
    # What *x and **x hold may still collide with the arguments that are written out.
    reached = signature.keyword.intersection(positional if given.more_positional else by_position)
    if missing or given.more_positional and not (signature.more_positional and reached.isdisjoint(by_keyword)):
        return None
    if given.more_keywords and (given.keywords or reached or not signature.more_keywords):
        return None
    return ""


def _problem(signatures, given):
    """The same for something that is defined once or more. Any of the definitions may be the one in use."""
    found = []
    for signature in signatures:
        known = signature and (signature.positional or not signature.receiver) and len(signature.keyword) < 500
        on_class = known and signature.receiver == "self" and not given.instance
        found.append(_mismatch(signature, given) if known and not on_class else None)
    return "" if "" in found else None if None in found else found[-1]


def _signature(arguments, receiver):
    positional = [argument.arg for argument in arguments.posonlyargs + arguments.args]
    required = positional[:len(positional) - len(arguments.defaults)]
    required += [argument.arg for argument, default in zip(arguments.kwonlyargs, arguments.kw_defaults)
                 if default is None]
    keyword = frozenset(argument.arg for argument in arguments.args + arguments.kwonlyargs)
    return Signature(tuple(positional), keyword, tuple(required), arguments.vararg is not None,
                     arguments.kwarg is not None, receiver)


def _given(call, instance):
    positional = [argument for argument in call.args if not isinstance(argument, ast.Starred)]
    keywords = [keyword.arg for keyword in call.keywords if keyword.arg]
    return Given(len(positional), tuple(keywords), len(positional) < len(call.args),
                 len(keywords) < len(call.keywords), instance)


def _flags(call, names):
    """The keywords of a call with the value of constants. None if one of `names` is not True or False."""
    flags = {}
    for keyword in getattr(call, "keywords", ()):
        value = getattr(keyword.value, "value", None)
        if keyword.arg is None or keyword.arg in names and not isinstance(value, bool):
            return None
        flags[keyword.arg] = value
    return flags


def _guarded(nodes):
    """Ids of nodes whose failure is handled, also in a function that a test expects to fail.

    Outer blocks come first, so that nested ones are not read again.
    """
    found = set()
    for node in pyimports.of(nodes, ast.With, *pyimports._TRY):
        if id(node) not in found:
            found |= pyimports._guarded([node], _ERRORS)
    handed = []
    for call in pyimports.of(nodes, ast.Call):
        arguments = pyimports._arguments(call) if pyimports._call_name(call) in pyimports._EXPECTS_FAILURE else ()
        if pyimports._named(arguments, _ERRORS):
            handed += arguments
    names = {getattr(argument, "attr", getattr(argument, "id", None)) for argument in handed}
    functions = [node for node in pyimports.of(nodes, *_FUNCTIONS) if node.name in names]
    for node in functions + [argument for argument in handed if isinstance(argument, ast.Lambda)]:
        if id(node) not in found:
            found.update(map(id, ast.walk(node)))
    return found


def _extended(nodes):
    """Ids of expressions that get new keys, as in x[key] = value or x.update(other)."""
    changed = [node.value for node in pyimports.of(nodes, ast.Subscript) if isinstance(node.ctx, ast.Store)]
    changed += [call.func.value for call in pyimports.of(nodes, ast.Call)
                if isinstance(call.func, ast.Attribute) and call.func.attr in ("update", "setdefault", "__setitem__")]
    return set(map(id, changed))


def _once(find):
    """Work out the result of a method once. It is None for a question that leads back to itself."""
    def found(self, *arguments):
        key = find, arguments
        if key not in self.known:
            self.known[key] = None
            self.known[key] = find(self, *arguments)
        return self.known[key]
    return found


def _is_none(value):
    return isinstance(value, ast.Constant) and value.value is None


def _text(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _strings(node):
    """The strings in a literal, or the keys of a dictionary. None stands for a part that is computed."""
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return [_text(part) for part in node.elts]
    return [_text(part) for part in node.keys] if isinstance(node, ast.Dict) else [_text(node)]


def _unquoted(annotation):
    """An annotation, also when it is written as a string."""
    text = _text(annotation)
    found = pyimports.syntax(text.strip()) if text and len(text) < 200 else None
    body = found[0].body if found else []
    return getattr(body[0], "value", None) if len(body) == 1 else None if text else annotation


class _Thing(NamedTuple):
    """Something imported, or an instance of it. An empty name stands for the module itself."""
    level: int
    module: str
    name: str
    instance: bool = False


class _Self(NamedTuple):
    """The object that a method of a class works on. `above` is set for super()."""
    scope: object
    instance: bool
    above: bool = False


class _Own(NamedTuple):
    """An instance of a class of this module, other than self."""
    scope: object


class _Annotation(NamedTuple):
    node: object


class _Scope:
    """What the names in the body of a module, a function or a class are bound to."""

    def __init__(self, around=None, node=None):
        self.around = around
        self.outer = around.outer if around and around.node else around  # a class body is not searched from inside
        self.node = node         # the statement, if this is the body of a class
        self.title = ""          # its name after those of the classes around it, unless it is in a function
        self.receiver = None     # the _Self of a method
        self.bindings = {}       # {name: [(value, scope of the value), ...]}
        self.assigned = {}       # the same for what is set on self, cls or the class
        self.open = False        # may the class get members in another way?

    def bind(self, name, value=None, scope=None):
        self.bindings.setdefault(name, []).append((value, scope or self))

    def holder(self, name):
        scope = self
        while scope and name not in scope.bindings:
            scope = scope.outer
        return scope


def _can_be_a_class(thing):
    return isinstance(thing, _Thing) and thing.name and not thing.instance


def _instance(thing):
    """What a call gives or an annotation stands for, or None if `thing` is not certain to be a class."""
    if isinstance(thing, _Scope):
        return _Own(thing)
    if isinstance(thing, _Self):
        return None if thing.instance or thing.above else _Own(thing.scope)
    return thing._replace(instance=True) if _can_be_a_class(thing) else None


class _Walk:
    """The bindings, attributes and calls of a module, each with the scope it belongs to."""

    def __init__(self, tree, nodes):
        self.module = _Scope()
        self.classes, self.stars = [], []
        self.stores, self.reads, self.calls = [], [], []
        self.imported = set()  # full names of imported modules and the packages around them
        self.values = {}       # {id(target): what it is set to}
        for node in pyimports.of(nodes, ast.Assign, ast.AnnAssign, ast.NamedExpr):
            value = _Annotation(node.annotation) if isinstance(node, ast.AnnAssign) else node.value
            for target in getattr(node, "targets", None) or [node.target]:
                self.values[id(target)] = value
        self.pending = [(tree.body, self.module)]
        for body, scope in self.pending:
            waiting = list(body)
            for node in waiting:
                visit = _VISITS.get(type(node))
                waiting.extend(visit(self, node, scope) if visit else ast.iter_child_nodes(node))

    def visit_Name(self, node, scope):
        if not isinstance(node.ctx, ast.Load):
            scope.bind(node.id, self.values.get(id(node)))
        return ()

    def visit_Attribute(self, node, scope):
        (self.reads if isinstance(node.ctx, ast.Load) else self.stores).append((node, scope))
        return (node.value,)

    def visit_Call(self, node, scope):
        self.calls.append((node, scope))
        function = node.func.value if isinstance(node.func, ast.Attribute) else node.func
        return [function, *pyimports._arguments(node)]

    def visit_FunctionDef(self, node, scope):
        scope.bind(node.name, node)
        inner = _Scope(scope)
        positional = node.args.posonlyargs + node.args.args
        for argument in positional + node.args.kwonlyargs:
            inner.bind(argument.arg, argument.annotation and _Annotation(argument.annotation), scope)
        for argument in filter(None, (node.args.vararg, node.args.kwarg)):
            inner.bind(argument.arg)
        decorators = set(map(pyimports._dotted, node.decorator_list))
        if scope.node and positional and "staticmethod" not in decorators:
            first = positional[0].arg
            on_class = first == "cls" or "classmethod" in decorators or node.name in ("__new__", "__init_subclass__")
            inner.receiver = _Self(scope, not on_class)
            inner.bindings[first] = [(inner.receiver, scope)]
        self.pending.append((node.body, inner))
        return [*node.decorator_list, *node.args.defaults, *filter(None, node.args.kw_defaults)]

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node, scope):
        inner = _Scope(scope, node)
        if scope.title or scope is self.module:
            inner.title = (scope.title and scope.title + ".") + node.name
        self.classes.append(inner)
        scope.bind(node.name, inner)
        self.pending.append((node.body, inner))
        return [*node.decorator_list, *node.bases, *[keyword.value for keyword in node.keywords]]

    def visit_ExceptHandler(self, node, scope):
        """Nodes that hold the name they bind as text."""
        name = getattr(node, "name", None) or getattr(node, "arg", None) or getattr(node, "rest", None)
        if name:
            scope.bind(name)
        return ast.iter_child_nodes(node)

    visit_arg = visit_MatchAs = visit_MatchStar = visit_MatchMapping = visit_ExceptHandler

    def visit_Global(self, node, scope):
        """The names may be set here for any scope around this one."""
        while scope:
            for name in node.names:
                scope.bind(name)
            scope = scope.outer
        return ()

    visit_Nonlocal = visit_Global

    def visit_Import(self, node, scope):
        for alias in node.names:
            parts = alias.name.split(".")
            module = alias.name if alias.asname else parts[0]
            scope.bind(alias.asname or parts[0], _Thing(0, _SAME_MODULE.get(module, module), ""))
            self.imported.update(".".join(parts[:end]) for end in range(1, min(len(parts), _MOST) + 1))
        return ()

    def visit_ImportFrom(self, node, scope):
        module = _SAME_MODULE.get(node.module, node.module or "")
        for alias in node.names:
            if alias.name == "*":
                self.stars.append((node.level, module))
            else:
                scope.bind(alias.asname or alias.name, _Thing(node.level, module, alias.name))
        return ()


_VISITS = {getattr(ast, name[6:]): visit for name, visit in vars(_Walk).items()
           if name.startswith("visit_") and hasattr(ast, name[6:])}


class _Reader(_Walk):
    """What the names of a module stand for, what its classes have and what it uses of other modules."""

    def __init__(self, tree, nodes):
        super().__init__(tree, nodes)
        self.known = {}
        self.guarded = _guarded(nodes)
        self.tested = set()    # members that hasattr or getattr asks for
        self.supplied = set()  # members of classes that derive from a class of this module
        self.foreign = set()   # members set on something other than self or a class of this module, or of unclear type
        self.filled = set()    # imported things that get members under any name, None for an object that is not known
        self.filling = []      # (expression, scope, is it changed right there?) for objects whose __dict__ is used
        extended = _extended(nodes)
        for node, scope in self.stores:
            self.set_member(node.value, scope, node.attr, self.values.get(id(node)))
        for node, scope in self.reads:
            if node.attr == "__dict__":
                self.filling.append((node.value, scope, id(node) in extended))
        for call, scope in self.calls:
            self.inspect(call, scope, id(call) in extended)
        self.foreign = frozenset(self.foreign)
        self.known = {}  # What was worked out so far did not know all assignments.
        for node, scope, changed in self.filling:
            self.fill(self.thing(node, scope), changed)

    # What the code sets

    def behind(self, node, scope):
        """The class of this module that self, cls or its own name stands for."""
        thing = self.thing(node, scope)
        return thing.scope if isinstance(thing, _Self) else thing if isinstance(thing, _Scope) else None

    def set_member(self, node, scope, name, value=None):
        """Note that a member of an object is set. Without a name it may be any of them."""
        owner = self.behind(node, scope)
        if name in (None, "__dict__", "__class__"):
            self.filling.append((node, scope, True))
        elif owner:
            owner.assigned.setdefault(name, []).append((value, scope))
        else:
            self.foreign.add(name)

    def fill(self, thing, changed):
        """Note that an object may have any member. For a class of this module it is enough that __dict__ is used."""
        owner = thing if isinstance(thing, _Scope) else getattr(thing, "scope", None)
        if owner:
            owner.open = True
        elif changed:
            self.filled.add(thing and thing[:3])
            if thing and thing.name and (not thing.name[:1].isupper() or thing.module in _LOOSE):
                self.filled.add(None)  # A function or an object, which may give or be an object of a class here.

    def inspect(self, call, scope, changed):
        """Calls that test or set members by name."""
        name, count = pyimports._call_name(call), len(call.args)
        if name in ("hasattr", "getattr") and count > 1:
            self.tested.add(_text(call.args[1]))
        elif name == "isinstance" and count:
            # It may be used as something more special than it is annotated with.
            tested = call.args[0]
            holder = isinstance(tested, ast.Name) and scope.holder(tested.id)
            if holder:
                holder.bind(tested.id)
            elif isinstance(tested, ast.Attribute):
                self.foreign.add(tested.attr)
        elif name == "vars" and count:
            self.filling.append((call.args[0], scope, changed))
        elif name in ("setattr", "__setattr__") and count:
            target = call.args[0] if name == "setattr" or count > 2 else getattr(call.func, "value", None)
            self.set_member(target, scope, _text(call.args[-2:][0]))
        elif name in pyimports._DYNAMIC_NAMES and scope.node:
            scope.open = True
        elif scope is self.module and not hasattr(builtins, name or ""):
            # A function that is given a class may add to it.
            self.filling.extend((argument, scope, False) for argument in call.args if self.behind(argument, scope))

    # What an expression is

    def thing(self, node, scope, depth=0):
        """The _Thing, _Self or class scope that an expression gives, or None if that is not certain."""
        if depth > _MOST:
            return None
        if isinstance(node, ast.Name):
            return self.named(node.id, scope)
        if isinstance(node, ast.Attribute):
            return self.attribute_of(self.thing(node.value, scope, depth + 1), node.attr)
        if isinstance(node, ast.Call):
            return self.result(node, scope, depth + 1)
        if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
            return self.either(node.values, scope, depth + 1)
        if isinstance(node, ast.IfExp):
            return self.either((node.body, node.orelse), scope, depth + 1)
        return None

    def named(self, name, scope):
        holder = scope.holder(name)
        if holder:
            return self.bound(holder, name)
        return _Thing(0, "builtins", name) if hasattr(builtins, name) and not self.stars else None

    @_once
    def bound(self, scope, name):
        return self.agreed(scope.bindings[name])

    def agreed(self, bindings):
        """The one thing that all bindings give. None has no members, so it does not count."""
        things = [self.meaning(value, scope) for value, scope in bindings if not _is_none(value)]
        return things[0] if things and all(thing == things[0] for thing in things) else None

    def meaning(self, value, scope):
        if isinstance(value, _Annotation):
            return self.instance_of(value.node, scope)
        if isinstance(value, ast.expr):
            return self.thing(value, scope)
        return value if isinstance(value, (_Thing, _Self, _Scope)) else None

    def attribute_of(self, thing, name):
        if isinstance(thing, _Self):
            return None if thing.above else self.held(thing.scope, name)
        if isinstance(thing, _Scope):
            return self.inner(thing, name)
        if not isinstance(thing, _Thing) or thing.instance:
            return None
        if not thing.name and thing.module + "." + name in self.imported:
            return thing._replace(module=thing.module + "." + name)
        return _Thing(thing.level, ".".join(filter(None, (thing.module, thing.name))), name)

    @_once
    def held(self, scope, name):
        """What self.name is: as annotated in the class body, or else as assigned in the methods."""
        inside = scope.bindings.get(name, [])
        typed = [binding for binding in inside if isinstance(binding[0], _Annotation)]
        if name in self.foreign or not typed and not all(_is_none(value) for value, _ in inside):
            return None
        return self.agreed(typed or scope.assigned.get(name, []))

    @_once
    def inner(self, scope, name):
        """The class of this name in the body of another one, or None if something may replace it."""
        values = scope.bindings.get(name, ())
        found = values[0][0] if len(values) == 1 and name not in scope.assigned and name not in self.foreign else None
        return found if isinstance(found, _Scope) and self.makers(scope) is not None else None

    def result(self, call, scope, depth):
        """What a call gives, if it makes an instance or is super()."""
        if isinstance(call.func, ast.Name) and call.func.id == "super":
            while scope and not scope.receiver:
                scope = scope.outer
            found = scope and (not call.args or pyimports._dotted(call.args[0]) == scope.receiver.scope.node.name)
            return scope.receiver._replace(above=True) if found else None
        return _instance(self.thing(call.func, scope, depth))

    def either(self, nodes, scope, depth):
        """An instance, if all of them give the same. In `x or Client()` the call tells what x has to be."""
        nodes = [node for node in nodes if not _is_none(node)]
        called = any(isinstance(node, ast.Call) for node in nodes)
        things = [self.thing(node, scope, depth) for node in nodes]
        things = [thing for node, thing in zip(nodes, things)
                  if thing or not called or not isinstance(node, (ast.Name, ast.Attribute))]
        same = things and isinstance(things[0], _Thing) and all(thing == things[0] for thing in things)
        return things[0] if same and things[0].instance else None

    def instance_of(self, annotation, scope):
        """An instance of the class that an annotation names, also when it may be None."""
        for _ in range(_MOST):
            annotation = _unquoted(annotation)
            parts = []
            if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
                parts = [annotation.left, annotation.right]
            elif isinstance(annotation, ast.Subscript):
                wrapper = (pyimports._dotted(annotation.value) or "").rpartition(".")[2]
                inner = getattr(annotation.slice, "elts", [annotation.slice])
                if wrapper in ("Annotated", "Optional", "Union", "Final", "ClassVar"):
                    parts = inner[:1] if wrapper == "Annotated" else inner
                elif self.outside(annotation.value, scope).partition(".")[0] not in ("typing", "builtins"):
                    return _instance(self.thing(annotation.value, scope))
            elif isinstance(annotation, (ast.Name, ast.Attribute)):
                return _instance(self.thing(annotation, scope))
            parts = [part for part in parts if not _is_none(part)]
            if len(parts) != 1:
                return None
            annotation = parts[0]
        return None

    def outside(self, node, scope):
        """The full name of a builtin or an absolute import, such as "functools.cache"."""
        thing = self.thing(node.func if isinstance(node, ast.Call) else node, scope)
        absolute = isinstance(thing, _Thing) and not thing.level and not thing.instance
        return thing.module + "." + thing.name if absolute else ""

    # Definitions

    def members(self):
        classes, functions, origins = {}, {}, {}
        for name, bindings in self.module.bindings.items():
            values = [value for value, _ in bindings if not _is_none(value)]
            if any(isinstance(value, _Scope) for value in values):
                classes[name] = self.describe(values[0]) if len(values) == 1 else None
            elif any(isinstance(value, _FUNCTIONS) for value in values):
                functions[name] = self.signatures(values, self.module)
            else:
                thing = self.bound(self.module, name)
                origins[name] = thing[:3] if isinstance(thing, _Thing) and not thing.instance else None
        for scope in self.classes:
            if scope.title and scope.around.node and self.inner(scope.around, scope.node.name):
                classes[scope.title] = self.describe(scope)
        shared = self.shared()
        return Members(classes, functions, origins, self.uses(shared), tuple(dict.fromkeys(self.stars)), shared)

    def signatures(self, values, scope):
        """A Signature for each definition of a function, None for what may not be a plain function."""
        if len(values) > _MOST or not all(isinstance(value, _FUNCTIONS) for value in values):
            return [None]
        found = []
        for node in values:
            decorators = {self.outside(decorator, scope) for decorator in node.decorator_list}
            receiver = "self" if scope.node and "builtins.staticmethod" not in decorators else ""
            if receiver and "builtins.classmethod" in decorators:
                receiver = "cls"
            if "typing.overload" not in decorators:
                found.append(_signature(node.args, receiver) if decorators <= _KEEPS_SIGNATURE else None)
        return found or [None]

    @_once
    def bases(self, scope):
        """Each base as the scope of a class here or an imported _Thing, None if it cannot be named."""
        found = []
        for node in scope.node.bases:
            if isinstance(node, ast.Subscript):
                # Base[int] is the class itself, but typing.Dict[str, int] is not typing.Dict.
                origin = self.outside(node.value, scope.around)
                typed = origin.startswith("typing.") and origin not in ("typing.Generic", "typing.Protocol")
                node = None if typed else node.value
            thing = self.thing(node, scope.around)
            found.append(thing if isinstance(thing, _Scope) or _can_be_a_class(thing) else None)
        return found

    @_once
    def roots(self, scope):
        """The imported classes that a class derives from, also through others of this module. None is an unknown one."""
        found, waiting = set(), [scope]
        for scope in waiting:
            bases = self.bases(scope) or ()
            if len(bases) > _MOST or len(waiting) + len(found) > _MOST:
                return {None}
            found.update(base and base[:3] for base in bases if not isinstance(base, _Scope))
            waiting.extend(base for base in bases if isinstance(base, _Scope) and base not in waiting)
        return found

    @_once
    def makers(self, scope):
        """{full name: decorator} for a class, or None if its members may not be those that the text shows."""
        found = {self.outside(decorator, scope.around): decorator for decorator in scope.node.decorator_list}
        metaclasses = {self.outside(keyword.value, scope.around) for keyword in scope.node.keywords
                       if keyword.arg in ("metaclass", None)}
        plain = found.keys() <= _KEEPS_CLASS and metaclasses <= _METACLASSES and "__getattribute__" not in scope.bindings
        return found if plain else None

    @_once
    def describe(self, scope):
        """The Class that a class statement defines."""
        bindings, makers = scope.bindings, self.makers(scope)
        members = {name: [None] if makers is None else self.signatures([value for value, _ in values], scope)
                   for name, values in bindings.items()}
        slots = [name for value, _ in bindings.get("__slots__", ()) for name in _strings(value)]
        for name in filter(None, [*slots, *scope.assigned]):
            members[name] = [*members.get(name, ()), None]
        bases = tuple(base[:3] if isinstance(base, _Thing) else (None, "", base.title) if base and base.title else None
                      for base in self.bases(scope))
        unlisted = (scope.open or makers is None or None in self.filled or None in slots or "__getattr__" in members
                    or len(bases) > _MOST)
        written = ("unknown", ()) if makers is None else self.constructor(scope, makers, bases)
        return Class(members, self.foreign, bases, unlisted, *written)

    def constructor(self, scope, makers, bases):
        """What writes the constructor of a class, and the fields it takes them from."""
        decorator, flags = makers.get("dataclasses.dataclass"), {}
        if not _ATTRS.isdisjoint(makers):
            return "unknown", ()
        if decorator:
            flags = _flags(decorator, ("init", "kw_only"))
        elif (0, "typing", "NamedTuple") not in bases:
            return "", ()
        statements = [statement for statement in scope.node.body
                      if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name)]
        annotated = [name for name, values in scope.bindings.items() for value, _ in values
                     if isinstance(value, _Annotation) and len(values) == 1 and not name.startswith("__")]
        if flags is None or [statement.target.id for statement in statements] != annotated:
            return "unknown", ()
        if not decorator:
            return "tuple", tuple(Field(statement.target.id, statement.value is None) for statement in statements)
        fields, keyword_only = [], flags.get("kw_only", False)
        for statement in statements:
            annotation = _unquoted(statement.annotation)
            kind = self.outside(annotation.value if isinstance(annotation, ast.Subscript) else annotation, scope)
            if kind == "dataclasses.KW_ONLY":
                keyword_only = True
            elif kind == "typing.ClassVar":
                fields.append(Field(statement.target.id, False, init=False))
            else:
                fields.append(self.field(statement.target.id, statement.value, keyword_only, scope))
        if None in fields:
            return "unknown", ()
        return "dataclass" if flags.get("init", True) else "", tuple(fields)

    def field(self, name, value, keyword_only, scope):
        """A field of a dataclass, or None if its value may be a field(...) that cannot be read."""
        if not isinstance(value, ast.Call):
            return Field(name, value is None, keyword_only)
        maker = self.outside(value, scope)
        if maker == "dataclasses.field":
            flags = _flags(value, ("init", "kw_only"))
            return None if flags is None else Field(name, flags.keys().isdisjoint(("default", "default_factory")),
                                                    flags.get("kw_only", keyword_only), flags.get("init", True))
        # A function of the project may return a field(...). A class or a standard function does not.
        package = maker.partition(".")[0]
        ordinary = (package == "builtins" or package and pyimports._standard(package)
                    or (pyimports._call_name(value) or "")[:1].isupper())
        return Field(name, False, keyword_only) if ordinary else None

    # Uses

    def shared(self):
        """Members.shared. What a class here sets on self, an object annotated with one of its bases may have as well."""
        found = {None: {thing for thing in self.filled if thing and thing[2]}}
        for scope in self.classes:
            for name in scope.assigned:
                found.setdefault(name, set()).update(self.roots(scope))
        return {name: owners if len(owners) <= _MOST else {None} for name, owners in found.items() if owners}

    def uses(self, shared):
        """Each use once, at its first line. One that nothing guards comes before one that is guarded."""
        for scope in self.classes:
            if any(isinstance(base, _Scope) for base in self.bases(scope)):
                self.supplied.update(scope.bindings, scope.assigned)
        best = {}
        for node, scope in self.reads + self.calls:
            name = getattr(getattr(node, "func", node), "attr", "")
            owners = shared.get(name, set())
            found = None if name in self.foreign or None in owners else self.use(node, scope)
            if found and owners.isdisjoint(found[0]) and self.filled.isdisjoint(found[0]):
                rank = id(node) in self.guarded or name in self.tested, node.lineno
                best[found] = min(best.get(found, rank), rank)
        uses = [needs.Use(line, *found, optional) for found, (optional, line) in best.items()]
        return tuple(sorted(uses, key=lambda use: use.line))

    def use(self, node, scope):
        """(owners, member, given) for an attribute or a call, or None if it is not certain to be imported."""
        call = node if isinstance(node, ast.Call) else None
        target = call.func if call else node
        receiver, member = (target.value, target.attr) if isinstance(target, ast.Attribute) else (target, "")
        thing = self.thing(receiver, scope)
        if isinstance(thing, _Self):
            owners = member and self.inherited(thing, member)
        elif not isinstance(thing, _Thing):
            return None
        elif thing.name:
            owners = (member or not thing.instance) and (thing[:3],)
        else:
            # A plain read of a name in a module is an import like any other, which pyimports lists.
            owners = call and member and thing[:3] not in self.filled and ((thing.level, thing.module, member),)
            member = ""
        if not owners or member.startswith("__") or all(module == "builtins" for _, module, _ in owners):
            return None
        return owners, member, call and _given(call, thing.instance)

    def inherited(self, receiver, member):
        """The imported bases that have to supply self.member, or None if something else may."""
        if member in self.supplied and not receiver.above:
            return None
        owners, seen, waiting = [], [], [receiver.scope]
        while waiting:
            base = waiting.pop()
            if isinstance(base, _Thing):
                owners.append(base[:3])
                continue
            found = base and self.describe(base)
            if not found or found.open or base in seen or len(seen) > _MOST:
                return None
            if member in found.members and (seen or not receiver.above):
                return None
            seen.append(base)
            waiting.extend(reversed(self.bases(base)))
        return tuple(owners)


def collect(tree, nodes):
    """What a module defines for others, and what it uses of theirs."""
    try:
        return _Reader(tree, nodes).members()
    except RecursionError:
        return Members({}, {}, {})


def _known(name):
    """What a well-known class outside the repository gives its subclasses, or None for any other class."""
    kind = getattr(builtins, name.partition("builtins.")[2], None)
    return set(dir(kind)) if isinstance(kind, type) else _KNOWN.get(name)


def _takes_arguments(name):
    """Does this outside class handle the arguments of a call itself, whatever __init__ says?"""
    kind = getattr(builtins, name.partition("builtins.")[2], None)
    return kind.__init__ is object.__init__ if kind else name != "typing.Protocol"


def _lacks(member):
    return f"has no {member!r}"


def _merged(orders):
    """The method resolution order that follows from those of the bases.

    None stands for an unknown class. It also says that the classes after it may come in another order.
    """
    if len(orders) == 1:
        return orders[0]
    places = [place for order in orders for place in order]
    found = list(dict.fromkeys(reversed(places)))[::-1]
    rank = {place: index for index, place in enumerate(found)}
    chains = [*orders, [order[0] for order in orders if order]]
    agree = all(rank[before] < rank[after] for chain in chains for before, after in zip(chain, chain[1:]))
    return found if agree and None not in rank else [*places[:1], None, *places[1:]]


class Lookup:
    """Whether uses work in one version of the repository.

    `read(path)` gives the Members of a module and `target(importer, level, module)` the path that an import
    loads, or None. A place is (path, name), with "" for the module itself, or ("", full name) for something
    outside the repository.
    """

    def __init__(self, read, target):
        self.read = read
        self.target = target
        self.known = {}

    def answer(self, importer, use):
        """(path, "") if the use works, (path, problem) if it cannot, (path or None, None) if that is not known."""
        try:
            places, member = [self.follow(importer, *owner) for owner in use.owners], use.member
            if len(places) == 1 and places[0] and not places[0][1]:
                # The owner is a module, so the member is one of its names.
                places, member = [self.defined(places[0][0], member)], ""
            if member:
                order = _merged([self.order(place) for place in places])
                path, problem = self.member(order, member, use.given)
                unsure = problem == _lacks(member) and self.may_get(importer, places, order, member)
                return path, None if unsure else problem
            if not places[0] or not places[0][0]:
                return None, None
            return self.call(places[0], use.given) if use.given else (places[0][0], "")
        except RecursionError:
            return None, None

    # Places

    def follow(self, importer, level, module, name):
        """The place of what an import names, False if there is no such name, None if that is not known."""
        if level is None:
            return self.defined(importer, name)
        path = self.target(importer, level, module)
        if path and (not name or path != importer):
            return self.defined(path, name) if name else (path, "")
        # A namespace package, or a package that imports one of its own modules.
        inner = self.target(importer, level, ".".join(filter(None, (module, name))))
        if inner:
            return inner, ""
        outer = self.outer(importer, level, module)
        if outer:
            return self.nested(outer, name)
        return None if path or level else ("", module + "." + name)

    @_once
    def outer(self, importer, level, module):
        """The place of the class that the last part of `module` names, or None if it is none of this repository."""
        package, _, name = module.rpartition(".")
        place = self.follow(importer, level, package, name) if (package or level) and module.count(".") < 2 * _MOST else None
        return place if self.class_at(place) else None

    def nested(self, place, name):
        """The place of a class in the body of the one at `place` or of its bases, or None if that is not known."""
        for other in self.order(place):
            found = self.class_at(other)
            if not found or name in found.members:
                inner = found and (other[0], f"{other[1]}.{name}")
                return inner if self.class_at(inner) else None
        return None

    @_once
    def defined(self, path, name):
        """The place of a name in a module, False if it has no such name, None if that is not known."""
        members = self.read(path)
        if members is None:
            return None
        if name in members.classes or name in members.functions:
            return path, name
        if name in members.origins:
            return members.origins[name] and self.follow(path, *members.origins[name])
        found = False
        for place in self.brought(path, name):
            if place is None or place and (found not in (False, place) or name.startswith("_")):
                return None  # Not known, two modules have it, or __all__ would have to name it.
            found = place or found
        if found or "__getattr__" in members.functions:
            return found or None
        inner = self.target(path, 1, name) if path.endswith("__init__.py") else None
        return (inner, "") if inner else False

    def brought(self, path, name):
        """What the star imports of a module may give for a name, each as in defined(). No module is asked twice."""
        waiting, seen, followed = [path], {path}, 0
        for module in waiting:
            members = self.read(module)
            if module != path and (members is None or members.binds(name)):
                yield self.defined(module, name)
                continue
            followed += len(members.stars)
            inner = module != path and module.endswith("__init__.py") and self.target(module, 1, name)
            if followed > _MOST_STARS or inner or module != path and "__getattr__" in members.functions:
                yield None
                return
            for star, target in self.star_targets(module):
                if not target or target == module:
                    yield self.follow(module, *star, name)
                elif target not in seen:
                    seen.add(target)
                    waiting.append(target)

    @_once
    def star_targets(self, path):
        return [(star, self.target(path, *star)) for star in self.read(path).stars]

    def class_at(self, place):
        members = self.read(place[0]) if place and place[0] else None
        return members and members.classes.get(place[1])

    def order(self, place):
        """Where the members of a class are looked for, nearest first. See _merged for None."""
        found = self.find_order(place)
        return [None] if found is None else found

    @_once
    def find_order(self, place):
        found = self.class_at(place)
        if found:
            above = _merged([self.order(base and self.follow(place[0], *base)) for base in found.bases])
            return [place, *above] if len(above) < 50 else [place, None]
        if not place or place[0]:
            return [None]
        return [] if place[1] in _ADDS_NOTHING else [None if _known(place[1]) is None else place]

    @_once
    def fits(self, place, other):
        """May an object of the one class pass for one of the other? A class outside derives from none of these here."""
        found = self.class_at(other)
        if found and (0, "typing", "Protocol") in found.bases:
            return True
        waiting = [place]
        for place in waiting:
            found = self.class_at(place)
            bases = found.bases if found else ()
            if not place or not other or place == other or place[0] and not found or len(waiting) + len(bases) > 50:
                return True
            waiting.extend(base and self.follow(place[0], *base) for base in bases)
        return False

    def may_get(self, importer, places, order, member):
        """May the code around set a member on objects of these classes? See Members.shared."""
        named = self.givers(importer, member)
        filled = [other for path in {importer, *(place[0] for place in order if place)} - {""}
                  for other in self.givers(path, None)]
        return any(self.fits(other, place) for other in named + filled for place in places) or any(
            self.fits(place, other) for other in filled for place in places)

    def givers(self, path, name):
        """The places of the classes that Members.shared of a module has for a name."""
        members = self.read(path)
        return [owner and self.follow(path, *owner) for owner in members.shared.get(name, ())] if members else []

    # Members and calls

    def member(self, order, member, given):
        """(path, problem) for a member of something with this resolution order."""
        nearest, certain = None, True
        for place in order:
            found = self.class_at(place)
            if found:
                if member in found.members and given:
                    return place[0], _problem(found.members[member], given) if certain else None
                if member in found.members:
                    return place[0], ""
                nearest = nearest or place[0]
                certain = certain and not found.open and member not in found.doubtful
            elif place and member in _known(place[1]):
                return nearest, None if given else ""
            else:
                certain = certain and place and not member.startswith("_")
        # A class has the members of its metaclass too.
        missing = nearest and certain and not hasattr(abc.ABCMeta, member)
        return nearest, _lacks(member) if missing else None

    def call(self, place, given):
        """(path, problem) for a call to a function or a class."""
        members = self.read(place[0])
        functions = members.functions if members else {}
        if place[1] in functions:
            return place[0], _problem(functions[place[1]], given)
        path, signatures, sources = self.constructor(place) or (place[0], [None], {})
        problem = _problem(signatures, given._replace(instance=True))
        if problem == "" and sources:
            last = [*signatures[0].positional[:given.count + 1], *given.keywords][-1]
            path = sources.get(last, path)
        return path, problem

    @_once
    def constructor(self, place):
        """(path, signatures, {argument: path}) of what runs when a class is called. The last is for fields."""
        maker = None
        for other in self.order(place):
            found = self.class_at(other)
            if not found:
                if not maker or other and _takes_arguments(other[1]):
                    return place[0], [None], {}
            elif found.generated == "unknown" or "__new__" in found.members:
                return place[0], [None], {}
            elif not maker and (found.generated or "__init__" in found.members):
                maker = other
                if found.generated == "tuple" and other == place:
                    break
        if not maker:
            return place[0], [Signature(("",), frozenset(), (), receiver="self")], {}
        found = self.class_at(maker)
        if "__init__" in found.members:
            return maker[0], found.members["__init__"], {}
        fields = self.fields(maker)
        if fields is None:
            return maker[0], [None], {}
        given = [field for field, _ in fields.values() if field.init]
        positional = [field.name for field in given if not field.keyword_only]
        required = tuple(field.name for field in given if field.required)
        signature = Signature(("", *positional), frozenset(field.name for field in given), required, receiver="self")
        return maker[0], [signature], {name: path for name, (_, path) in fields.items()}

    def fields(self, place):
        """{name: (Field, path)} for a dataclass, with those of its bases first, or None if they are not known."""
        fields, members, above = {}, set(), set()
        for other in reversed(self.order(place)):
            found = self.class_at(other)
            if not other or found and found.fields and not above <= {*self.order(other)}:
                return None  # Unknown, or two lines of dataclasses meet here.
            for field in found.fields if found else ():
                before = fields.get(field.name)
                if field.required and field.name in members and not (before and before[0].required):
                    return None  # What a base has under this name may be the default.
                fields[field.name] = field, other[0]
            if found:
                members.update(found.members)
                above |= {other} if found.fields else set()
        return fields


def holders(members, name):
    """The classes that define a member of this name themselves."""
    return {owner for owner, shape in members.classes.items() if shape and name in shape.members}


def heirs(members, name):
    """The classes among them that derive from another class of the module."""
    return {owner for owner in holders(members, name) if any(base and base[0] is None for base in members.classes[owner].bases)}


def lost(before, after):
    """Names whose use in an unchanged caller may fail after a module changed from `before` to `after`."""
    try:
        return {name for name in _changed(before, after) if not name.startswith("__")}
    except RecursionError:
        return set()


def _changed(before, after):
    for name, old in before.functions.items():
        if _narrowed(old, after.functions.get(name)):
            yield name
    views = [Lookup({"module": view}.get, lambda *_: None) for view in (before, after)]
    for name, old in before.classes.items():
        new = after.classes.get(name)
        if old and new:
            if old.bases != new.bases or _narrowed(*[view.constructor(("module", name))[1] for view in views]):
                yield name.rpartition(".")[2]
            if not new.open and None not in new.bases:
                yield from old.members.keys() - new.members.keys()
            for member in old.members.keys() & new.members.keys():
                if _narrowed(old.members[member], new.members[member]):
                    yield member


def _narrowed(old, new):
    """Does one of the `old` signatures take a call that the `new` ones may reject?"""
    if not old or not new or old == new or None in old or None in new:
        return False
    return any(_problem(new, given) != "" for signature in old for given in _calls(signature, new))


def _calls(signature, others):
    """The shortest and the longest call that a signature takes, for each number of positional arguments."""
    filled = 1 if signature.receiver else 0
    most = len(signature.positional)
    least = sum(name not in signature.keyword for name in signature.required)
    counts = list(range(max(filled, least), most + 1)) if most < 50 else [least, most]
    if signature.more_positional:
        counts.append(most + 1 + max(len(other.positional) for other in others))
    any_name = [{"", *other.keyword} for other in others] if signature.more_keywords else []
    for count in counts:
        by_position = signature.keyword.intersection(signature.positional[:count])
        for keywords in (signature.keyword.intersection(signature.required), signature.keyword.union(*any_name)):
            yield Given(count - filled, tuple(keywords - by_position), False, False, signature.receiver == "self")
