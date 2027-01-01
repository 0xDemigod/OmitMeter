"""Look for old API symbols and values that still have consumers.

Content is parsed, never imported or executed. Only paths and aggregate
evidence leave this module; scores are priorities, not probabilities.
"""
import ast
import warnings
from collections import Counter, defaultdict
from dataclasses import dataclass
import keyword
from math import sqrt
import re
import sys


_MAX_TEXT = 400_000
_MAX_MARKERS = 100
_MAX_OCCURRENCES = 24
_MAX_MODULE = 1024
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
_DISTINCT = re.compile(r"(?:--[a-z][a-z0-9-]{3,}|[A-Za-z_][\w.-]{5,})\Z")
_DECL = re.compile(r"\b(?:function|fn|func|class|struct|interface|enum|trait|def|const|let|var)"
                   r"\s+([A-Za-z_]\w*)\b")
# Recognize common typed declarations, including C/C++ header prototypes.
_CFUNC = re.compile(r"(?m)^[ \t]*(?!return\b|throw\b|raise\b|else\b|if\b|while\b)"
                    r"(?:[A-Za-z_]\w*[ \t*&]+){1,6}([A-Za-z_]\w*)[ \t]*"
                    r"\([^\n;{}]{0,400}\)[ \t]*(?:\{|;)")
_LITERAL = re.compile(r"""(?P<q>['"])(?P<value>[^'"\\\r\n]{1,100})(?P=q)""")
_COMMENT_OR_STRING = re.compile(
    r"""//[^\n]*|/\*[\s\S]*?\*/|\#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'""")
_DOCS = {".md", ".rst", ".adoc", ".txt", ".mdx"}
_GENERIC = set("self cls args kwargs main init setup run test load read write get set add "
               "remove update parse open close name value result data options config info "
               "create delete start stop compute process execute handler public private "
               "return import default assert false true none class function static void "
               "print match error raise except".split())


@dataclass(frozen=True)
class _Marker:
    source: str
    word: str
    kind: str
    before: object = None
    after: object = None


def _distinct(word):
    return bool(_DISTINCT.fullmatch(word) and word.lower().strip("_") not in _GENERIC
                and not word.startswith("__"))


def _named(word):
    # Short/general names still matter for an explicit broken import or call.
    # The weaker lexical signal continues to require a distinctive term.
    return len(word) >= 3 and not word.startswith("__") and word.isidentifier() and not keyword.iskeyword(word)


def _suffix(path):
    return "." + path.rsplit(".", 1)[-1].lower() if "." in path.rsplit("/", 1)[-1] else ""


def _safe_text(value):
    return isinstance(value, str) and len(value) <= _MAX_TEXT and "\0" not in value


def _tree(path, text):
    if _suffix(path) != ".py" or not _safe_text(text):
        return None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def _signature(node):
    a = node.args
    positional = tuple(x.arg for x in a.posonlyargs + a.args)
    return (positional, len(a.posonlyargs), len(positional) - len(a.defaults),
            bool(a.vararg), tuple(x.arg for x in a.kwonlyargs),
            tuple(x.arg for x, default in zip(a.kwonlyargs, a.kw_defaults) if default is None),
            bool(a.kwarg))


def _accepts(sig, call):
    if any(isinstance(a, ast.Starred) for a in call.args) or any(
            k.arg is None for k in call.keywords):
        return None
    positional, posonly, required, vararg, kwonly, must_kw, kwargs = sig
    n = len(call.args)
    if n > len(positional) and not vararg:
        return False
    filled = set(positional[:n])
    for key in (k.arg for k in call.keywords):
        if key in positional[posonly:] or key in kwonly:
            if key in filled:
                return False
            filled.add(key)
        elif not kwargs:
            return False
    return (n >= min(posonly, required)
            and all(k in filled for k in positional[:required])
            and all(k in filled for k in must_kw))


def _definitions(tree, text, path):
    if tree:
        result = {}
        # Nested functions, closures and method names alone do not prove an
        # API change. Only module-scope declarations are considered here.
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                result[node.name] = node
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                for name in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                    if isinstance(name, ast.Name):
                        result[name.id] = node
        return result
    if _suffix(path) in _DOCS:
        return {}
    code = _COMMENT_OR_STRING.sub(" ", text)
    return dict.fromkeys(_DECL.findall(code) + _CFUNC.findall(code))


def _literal_values(text, tree):
    if tree:
        return {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)
                and isinstance(n.value, str) and _distinct(n.value)}
    return {m.group("value") for m in _LITERAL.finditer(text) if _distinct(m.group("value"))}


def _literal_contexts(text):
    contexts = defaultdict(set)
    for line in text.splitlines():
        if len(line) > 400:
            continue
        values = [m.group("value") for m in _LITERAL.finditer(line)]
        if values:
            shape = _LITERAL.sub("@", line.strip())
            contexts[shape].update(values)
    return contexts


def _might_export(tree, word):
    for node in ast.walk(tree):
        if isinstance(node, ast.alias) and (node.asname or node.name) in ("*", word):
            return True
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and node.id == word:
            return True
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name in (word, "__getattr__"):
                return True
        # sys.modules[__name__] = other makes every name of `other` available.
        if (isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store)
                and isinstance(node.value, ast.Attribute) and node.value.attr == "modules"):
            return True
    return False


def _might_export_short(tree, word):
    scopes = _scope_index(tree)
    if scopes is None:
        return True
    if {word, "*", "__getattr__"} & scopes.module.bindings.keys():
        return True
    return any((isinstance(node, ast.Global) and word in node.names)
               or (isinstance(node, ast.NamedExpr) and isinstance(node.target, ast.Name)
                   and node.target.id == word) for node in ast.walk(tree))


def _discover(changes):
    markers = []
    remaining = set()
    for path, pair in changes.items():
        old, new = pair
        old, new = old or "", new or ""
        if not (_safe_text(old) and _safe_text(new)):
            continue
        remaining.update(_IDENTIFIER.findall(new))
    for path in sorted(changes):
        old, new = changes[path]
        old, new = old or "", new or ""
        if old == new or not (_safe_text(old) and _safe_text(new)):
            continue
        # A package replaces a deleted module of the same name.
        if not new and path.endswith(".py") and path[:-3] + "/__init__.py" in changes:
            continue
        before, after = _tree(path, old), _tree(path, new)
        left, right = _definitions(before, old, path), _definitions(after, new, path)
        for word in sorted(left):
            if not _named(word):
                if (before and after and len(word) < 3 and not word.startswith("_")
                        and path.rsplit("/", 1)[-1] != "__init__.py"
                        and word not in right and not _might_export_short(after, word)):
                    markers.append(_Marker(path, word, "direct_only"))
                continue
            if word not in right:
                if before and after:
                    # An alias or conditional binding can preserve the old API.
                    # Comments and literals, on the other hand, cannot.
                    if _might_export(after, word):
                        continue
                    kind = "direct_only" if word in remaining else "removed"
                    markers.append(_Marker(path, word, kind))
                elif not before and word not in remaining:
                    markers.append(_Marker(path, word, "removed"))
            if not before or not after or word not in right:
                continue
            l, r = left[word], right[word]
            if isinstance(l, (ast.FunctionDef, ast.AsyncFunctionDef)) and isinstance(
                    r, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if _signature(l) != _signature(r):
                    markers.append(_Marker(path, word, "signature", _signature(l), _signature(r)))
                    continue
            # A behavior edit can point to related tests, but cannot prove they
            # require changes. Keep this signal deliberately weak.
            if _distinct(word) and isinstance(l, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                try:
                    if type(l) is type(r) and ast.dump(l) != ast.dump(r):
                        markers.append(_Marker(path, word, "behavior"))
                except RecursionError:
                    continue

        # Distinct removed string keys (including flags), not arbitrary prose
        # from a removed docstring. Require a new distinct value in the edit
        # and a compact identifier shape before treating this as a rename hint.
        lv, rv = _literal_values(old, before), _literal_values(new, after)
        if rv - lv and lv - rv:
            old_context, new_context = _literal_contexts(old), _literal_contexts(new)
            replacements = set()
            for shape in old_context.keys() & new_context.keys():
                if new_context[shape] & (rv - lv):
                    replacements.update(old_context[shape] & (lv - rv))
            for word in sorted(replacements):
                if ("_" in word or "-" in word or "." in word) and word not in new:
                    markers.append(_Marker(path, word, "literal"))
    order = {"direct_only": 0, "removed": 0, "signature": 1, "literal": 2, "behavior": 3}
    return sorted(set(markers), key=lambda m: (len(m.word) < 3, order[m.kind], m.source, m.word))[:_MAX_MARKERS]


def _matches_module(module, source, consumer, level=0):
    """Match explicit absolute roots or resolve dots from the importing file."""
    if not source.endswith(".py"):
        return False
    parts = source[:-3].split("/")
    if parts[-1] == "__init__":
        parts.pop()
    target = module.split(".") if module else []
    if level:
        directory = consumer.split("/")[:-1]
        if level > len(directory):
            return False
        return parts == directory[:len(directory) - level + 1] + target
    return bool(target and (parts == target or
                            (parts[:1] in (["src"], ["lib"]) and parts[1:] == target)))


def _local_module(source, level, module, inventory):
    """Resolve exact module paths, not basename or suffix matches."""
    if len(module) > _MAX_MODULE:
        return None
    parts = module.split(".")
    if len(parts) > 32:
        return None
    if level:
        parent = source.split("/")[:-1]
        if level > len(parent) - int(parent[:1] == ["src"]):
            return None
        roots = ("/".join(parent[:len(parent) - level + 1]) + "/",)
    else:
        stdlib = getattr(sys, "stdlib_module_names", sys.builtin_module_names)
        if parts[0] in stdlib:
            return None
        if len(parts) == 1 and ("/" in source or not hasattr(sys, "stdlib_module_names")):
            return None
        roots = ("", "src/")
    stem = "/".join(parts)
    matches = [(root, root + stem + suffix) for root in roots for suffix in (".py", "/__init__.py")
               if root + stem + suffix in inventory]
    if len(matches) != 1:
        return None
    root, path = matches[0]
    if not level and len(parts) == 1 and root:
        return None
    for i in range(1, len(parts)):
        prefix = "/".join(parts[:i])
        if any(base + prefix + ".py" in inventory or
               (base != root and base + prefix + "/__init__.py" in inventory) for base in roots):
            return None
    return path


def _import_paths(source, tree, inventory):
    """Only import-from members can refer to an existing package attribute."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield _local_module(source, 0, alias.name, inventory), None
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                if len(node.module) > _MAX_MODULE:
                    continue
                yield _local_module(source, node.level, node.module, inventory), None
            for alias in node.names:
                if alias.name == "*":
                    continue
                module = ".".join(filter(None, (node.module, alias.name)))
                path = _local_module(source, node.level, module, inventory)
                if path:
                    parent = path.removesuffix("/__init__.py").rpartition("/")[0]
                    init = parent + "/__init__.py"
                    hint = (init, alias.name) if parent and init != source and alias.name != "__init__" else None
                    yield path, hint


def _simple_value(node):
    return isinstance(node, ast.Constant) or (
        isinstance(node, (ast.List, ast.Tuple)) and all(isinstance(item, ast.Constant) for item in node.elts))


def _simple_bindings(body):
    """Decline the whole initializer if it might change a binding dynamically."""
    names = set()
    for node in body:
        if isinstance(node, ast.Pass) or (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)):
            continue
        if isinstance(node, ast.Assign) and _simple_value(node.value):
            if not all(isinstance(target, ast.Name) for target in node.targets):
                return None
            names.update(target.id for target in node.targets)
        elif (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
              and isinstance(node.annotation, (ast.Name, ast.Constant)) and _simple_value(node.value)):
            names.add(node.target.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.decorator_list or getattr(node, "type_params", None):
                return None
            if isinstance(node, ast.ClassDef):
                if node.bases or node.keywords or _simple_bindings(node.body) is None:
                    return None
            else:
                defaults = node.args.defaults + node.args.kw_defaults
                if any(value is not None and not _simple_value(value) for value in defaults):
                    return None
                if any(arg.annotation and not isinstance(arg.annotation, (ast.Name, ast.Constant))
                       for arg in ast.walk(node.args) if isinstance(arg, ast.arg)):
                    return None
                if node.returns and not isinstance(node.returns, (ast.Name, ast.Constant)):
                    return None
            names.add(node.name)
        else:
            return None
    return names


def new_imports(changes, inventory, new, read_initializers=None):
    """Resolve both versions against the same paths and optional indexed exports."""
    candidates = []
    packages = set()
    for source, (old, staged) in sorted(changes.items()):
        before = _tree(source, old.removeprefix("\ufeff"))
        after = _tree(source, staged.removeprefix("\ufeff"))
        if before is None or after is None:
            continue
        current = {(p, h) for p, h in _import_paths(source, after, inventory) if p in new}
        if not current:
            continue
        paths = {p for p, _ in current}
        previous = {(p, h) for p, h in _import_paths(source, before, inventory) if p in paths}
        added = current - previous
        if added:
            changed = {p for p, _ in added}
            previous = {(p, h) for p, h in previous if p in changed}
            candidates.append((source, previous, added))
            packages.update(h[0] for _, h in added | previous if h)
    exports = set()
    if read_initializers and packages:
        for path, text in read_initializers(packages).items():
            tree = _tree(path, text.removeprefix("\ufeff"))
            if tree:
                exports.update((path, name) for name in _simple_bindings(tree.body) or ())

    def modules(refs):
        return {path for path, hint in refs if hint not in exports}

    found = {}
    for source, previous, current in candidates:
        for path in modules(current) - modules(previous):
            found.setdefault(path, dict(path=path, source=source, score=.95,
                                        detail="new Python import in the index",
                                        unstaged=True, untracked=True, import_match=True))
    return found


def _qualname(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
        if len(parts) > 12:
            return None
    if not isinstance(node, ast.Name):
        return None
    return ".".join([node.id] + parts[::-1])


def _type_helpers(tree):
    """Recognize Literal/Annotated aliases without resolving Python imports."""
    names = {"Literal": "Literal", "Annotated": "Annotated"}
    modules = {"typing", "typing_extensions"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(a.asname or a.name for a in node.names
                           if a.name in ("typing", "typing_extensions"))
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module in (
                "typing", "typing_extensions"):
            for alias in node.names:
                if alias.name in ("Literal", "Annotated"):
                    names[alias.asname or alias.name] = alias.name
    for module in modules:
        names[module + ".Literal"] = "Literal"
        names[module + ".Annotated"] = "Annotated"
    return names


def _annotation_refs(tree):
    """Yield names in annotation positions, including quoted forward refs.

    Strings elsewhere are not type names. Do not descend into Literal values
    or Annotated metadata, and do not evaluate even a syntactically valid
    quoted expression.
    """
    helpers = _type_helpers(tree)

    def visit(node, depth=0):
        if node is None or depth > 24:
            return
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if len(node.value) > 1024:
                return
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", SyntaxWarning)
                    warnings.simplefilter("ignore", DeprecationWarning)
                    expr = ast.parse(node.value, mode="eval").body
            except (SyntaxError, ValueError, RecursionError, MemoryError):
                return
            yield from visit(expr, depth + 1)
        elif isinstance(node, (ast.Name, ast.Attribute)):
            name = _qualname(node)
            if name is not None:
                yield name
        elif isinstance(node, ast.Subscript):
            yield from visit(node.value, depth + 1)
            helper = helpers.get(_qualname(node.value))
            if helper == "Literal":
                return
            if helper == "Annotated":
                first = node.slice.elts[0] if isinstance(node.slice, ast.Tuple) and node.slice.elts else node.slice
                yield from visit(first, depth + 1)
            else:
                yield from visit(node.slice, depth + 1)
        elif isinstance(node, (ast.Tuple, ast.List)):
            for child in node.elts:
                yield from visit(child, depth + 1)
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            yield from visit(node.left, depth + 1)
            yield from visit(node.right, depth + 1)

    for node in ast.walk(tree):
        annotation = None
        if isinstance(node, (ast.arg, ast.AnnAssign)):
            annotation = node.annotation
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            annotation = node.returns
        if annotation is not None:
            for name in visit(annotation):
                yield annotation, name


def _import_binding(node, alias):
    if isinstance(node, ast.Import):
        root = alias.asname or alias.name.split(".")[0]
        # Both "import pkg.foo" and "import pkg.bar" bind the same pkg root.
        return root, (0, alias.name if alias.asname else root)
    name = ".".join(filter(None, (node.module, alias.name)))
    return alias.asname or alias.name, (node.level, name)


class _Scope:
    def __init__(self, parent=None, kind="module"):
        self.parent = parent
        self.kind = kind
        self.bindings = defaultdict(set)


class _ScopeIndex(ast.NodeVisitor):
    """Conservative binding sets within each lexical scope, not execution order."""

    def __init__(self, tree):
        self.module = self.current = _Scope()
        self.at = {}
        self.visit(tree)

    def visit(self, node):
        self.at[id(node)] = self.current
        return super().visit(node)

    def bind(self, name, origin=None):
        self.current.bindings[name].add(origin)

    def _within(self, kind, body, args=None):
        previous = self.current
        parent = previous
        # Class scopes are not enclosing lexical scopes for methods or nested
        # comprehensions/classes. Defaults/annotations are visited outside.
        while parent is not None and parent.kind == "class":
            parent = parent.parent
        self.current = _Scope(parent, kind)
        if args is not None:
            parameters = args.posonlyargs + args.args + args.kwonlyargs
            parameters += [x for x in (args.vararg, args.kwarg) if x is not None]
            for arg in parameters:
                self.bind(arg.arg)
        try:
            body()
        finally:
            self.current = previous

    def visit_Name(self, node):
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self.bind(node.id)

    def visit_Import(self, node):
        for alias in node.names:
            name, origin = _import_binding(node, alias)
            self.bind(name, origin)

    visit_ImportFrom = visit_Import

    def visit_FunctionDef(self, node):
        self.bind(node.name)
        for child in node.decorator_list + list(getattr(node, "type_params", ())):
            self.visit(child)
        self.visit(node.args)
        if node.returns is not None:
            self.visit(node.returns)

        def body():
            for child in node.body:
                self.visit(child)

        self._within("function", body, node.args)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Lambda(self, node):
        self.visit(node.args)
        self._within("function", lambda: self.visit(node.body), node.args)

    def visit_ClassDef(self, node):
        self.bind(node.name)
        for child in node.decorator_list + node.bases + node.keywords + list(getattr(node, "type_params", ())):
            self.visit(child)

        def body():
            for child in node.body:
                self.visit(child)

        self._within("class", body)

    def _comprehension(self, node):
        first, *rest = node.generators
        self.visit(first.iter)

        def body():
            self.visit(first.target)
            for condition in first.ifs:
                self.visit(condition)
            for generator in rest:
                self.visit(generator)
            if isinstance(node, ast.DictComp):
                self.visit(node.key)
                self.visit(node.value)
            else:
                self.visit(node.elt)

        self._within("comprehension", body)

    visit_ListComp = visit_SetComp = visit_DictComp = visit_GeneratorExp = _comprehension

    def visit_ExceptHandler(self, node):
        if node.name:
            self.bind(node.name)
        self.generic_visit(node)

    def visit_Global(self, node):
        # Do not claim a precise binding for names redirected to another scope.
        for name in node.names:
            self.bind(name)

    visit_Nonlocal = visit_Global

    def visit_MatchAs(self, node):
        if node.name:
            self.bind(node.name)
        self.generic_visit(node)

    visit_MatchStar = visit_MatchAs

    def visit_MatchMapping(self, node):
        if node.rest:
            self.bind(node.rest)
        self.generic_visit(node)

    def resolve(self, node, name):
        scope = self.at.get(id(node))
        while scope is not None:
            if "*" in scope.bindings:
                return scope, {None}
            if name in scope.bindings:
                return scope, scope.bindings[name]
            scope = scope.parent
        return None, set()


def _scope_index(tree):
    try:
        return _ScopeIndex(tree)
    except (RecursionError, MemoryError):
        return None


def _python_refs(tree, marker, path, annotations=None, scopes=None):
    """Return whether an old symbol is local, explicitly imported, or used."""
    word = marker.word
    explicit = defaultdict(set)
    imports = 0
    references = 0
    mismatches = 0
    if marker.kind == "literal":
        return (sum(isinstance(n, ast.Constant) and n.value == word for n in ast.walk(tree)),
                False, 0)
    if scopes is None:
        scopes = _scope_index(tree)
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom):
            for alias in n.names:
                local, origin = _import_binding(n, alias)
                if alias.name == word and _matches_module(n.module, marker.source, path, n.level):
                    # An actual obsolete from-import is broken even when its
                    # local name is later rebound.
                    imports += 1
                    if scopes is not None:
                        explicit[scopes.at.get(id(n)), local].add(origin)
                else:
                    # from pkg import engine [as alias], or from . import engine
                    module = ".".join(filter(None, (n.module, alias.name)))
                    if scopes is not None and _matches_module(module, marker.source, path, n.level):
                        explicit[scopes.at.get(id(n)), local + "." + word].add(origin)
        elif isinstance(n, ast.Import):
            for alias in n.names:
                if scopes is not None and _matches_module(alias.name, marker.source, path):
                    _, origin = _import_binding(n, alias)
                    explicit[scopes.at.get(id(n)), (alias.asname or alias.name) + "." + word].add(origin)

    def imported(node, name):
        if not name or not explicit:
            return False
        scope, origins = scopes.resolve(node, name.split(".")[0])
        return bool(origins and origins <= explicit.get((scope, name), set()))

    for n in ast.walk(tree):
        load = isinstance(n, (ast.Name, ast.Attribute)) and isinstance(n.ctx, ast.Load)
        if isinstance(n, ast.Name) and load:
            references += n.id == word
        elif isinstance(n, ast.Attribute) and load:
            references += n.attr == word
        if isinstance(n, ast.Call) and marker.kind == "signature":
            if imported(n, _qualname(n.func)) and _accepts(marker.before, n) is True and (
                    _accepts(marker.after, n) is False):
                mismatches += 1
        elif load and imported(n, _qualname(n)):
            imports += 1
    # String type annotations have the scope of the real annotation node.
    if explicit:
        if annotations is None:
            annotations = tuple(_annotation_refs(tree))
        imports += sum(imported(node, name) for node, name in annotations)
    return references, imports > 0, mismatches


def staged_diagnostics(changes):
    """Find concrete stale bindings introduced by staged declaration removals.

    These are already-staged conflicts, not missing-path suggestions. Source
    and result paths may coincide; only counts, never names or source code,
    appear in the detail. This is intentionally restricted to known removals,
    explicit imports and forward references to a local removed declaration.
    """
    markers = [m for m in _discover(changes)
               if m.kind in ("removed", "direct_only") and m.source.endswith(".py")]
    findings = defaultdict(list)
    for path in sorted(changes):
        old, new = changes[path]
        tree = _tree(path, new)
        if tree is None or not new.strip():
            continue
        annotations = tuple(_annotation_refs(tree))
        scopes = _scope_index(tree)
        previous = _tree(path, old)
        previous_scopes = _scope_index(previous) if previous and annotations else None
        for marker in markers:
            if path == marker.source:
                refs = sum(name == marker.word and not scopes.resolve(node, name)[1]
                           for node, name in annotations) if scopes else 0
            else:
                refs = 0
                if marker.word in new:
                    refs, direct, _ = _python_refs(tree, marker, path, annotations, scopes)
                    refs = max(refs, 1) if direct else 0
                # The staged importer may already remove the old import but
                # leave its old alias in an annotation. Establish the original
                # binding, and reject any new binding with that local name.
                if not refs and previous_scopes and scopes and annotations:
                    prior_names = set()
                    for node in ast.walk(previous):
                        if (isinstance(node, ast.ImportFrom)
                                and previous_scopes.at.get(id(node)) is previous_scopes.module
                                and _matches_module(node.module, marker.source, path, node.level)):
                            for alias in node.names:
                                if alias.name == marker.word:
                                    name, origin = _import_binding(node, alias)
                                    if previous_scopes.module.bindings[name] == {origin}:
                                        prior_names.add(name)
                    refs = sum(name in prior_names and not scopes.resolve(node, name)[1]
                               for node, name in annotations)
            if refs:
                findings[path].append((marker, refs))
    rows = []
    for path, evidence in sorted(findings.items()):
        marker = evidence[0][0]
        refs = sum(min(refs, _MAX_OCCURRENCES) for _, refs in evidence)
        detail = (f"Staged code still references {len(evidence)} removed declaration(s); "
                  f"{refs} matching reference(s) in this staged file")
        rows.append(dict(path=path, source=marker.source, score=.95, detail=detail))
    return rows[:10]


def _is_test(path):
    parts = path.lower().split("/")
    name = parts[-1]
    return (bool({"test", "tests", "__tests__", "spec", "specs"}.intersection(parts[:-1]))
            or name.startswith(("test_", "spec_")) or
            bool(re.search(r"(?:[_.-](?:test|spec)s?|Tests?)\.", name)))


def _evidence(path, text, tree, code_counts, literal_values, marker, hits, annotations=None, scopes=None):
    kind = marker.kind
    if _suffix(path) in _DOCS:
        return (.32 if kind in ("removed", "literal") and _distinct(marker.word) else 0.,
                hits, False)
    if tree:
        refs, imported, bad_calls = _python_refs(tree, marker, path, annotations, scopes)
        if kind == "direct_only":
            return (.95 if imported else 0., int(imported), imported)
        if kind == "removed":
            return (.95 if imported else (.65 if refs and _distinct(marker.word) else 0.),
                    max(refs, int(imported)), imported)
        if kind == "signature":
            return (.95 if bad_calls else 0., bad_calls, bool(bad_calls))
        if kind == "behavior":
            return ((.43 if imported else .26) if _is_test(path) and refs else 0.,
                    refs, imported)
        return (.71 if refs else 0., refs, False)
    if kind == "literal":
        return (.65 if marker.word in literal_values else 0., hits, False)
    if kind == "removed":
        refs = code_counts[marker.word]
        return (.64 if refs and _distinct(marker.word) else 0., refs, False)
    return 0., 0, False


def rank(changes, files, events):
    """Rank up to ten related unchanged paths from staged before/after texts.

    Changes and files are mappings. Only files absent from changes qualify.
    Large or nontext files are skipped. The returned detail contains counts,
    not identifiers or source fragments. A strong score means concrete
    reference evidence, not a proof a file must change.
    """
    markers = _discover(changes)
    if not markers or not files:
        return []
    by_word = defaultdict(list)
    for m in markers:
        by_word[m.word].append(m)
    pattern = re.compile(r"(?<![\w-])(?:" + "|".join(map(re.escape,
                         sorted(by_word, key=lambda x: (-len(x), x)))) + r")(?![\w-])")
    df = Counter()
    alternatives = Counter()
    samples = defaultdict(list)
    for path in sorted(files):
        if path in changes:
            continue
        text = files[path]
        if not _safe_text(text):
            continue
        counts = Counter(match.group() for match in pattern.finditer(text))
        if not counts:
            continue
        df.update(counts.keys())
        tree = _tree(path, text)
        defs = _definitions(tree, text, path)
        alternatives.update(set(defs) & counts.keys())
        code_counts = Counter(m.group() for m in pattern.finditer(
            _COMMENT_OR_STRING.sub(" ", text))) if not tree else Counter()
        values = _literal_values(text, tree) if not tree else set()
        annotations = tuple(_annotation_refs(tree)) if tree else None
        scopes = _scope_index(tree) if tree else None
        for word in counts:
            for marker in by_word[word]:
                strength, refs, direct = _evidence(path, text, tree, code_counts, values,
                                                    marker, counts[word], annotations, scopes)
                if strength <= 0 or (word in defs and marker.kind == "signature") or (
                        word in defs and not direct and marker.kind != "literal"):
                    continue
                # Bound retained evidence per marker instead of caching every
                # token/repository text. Keep best reference evidence first.
                found = samples[marker]
                found.append((strength, min(refs, _MAX_OCCURRENCES), direct, path))
                if len(found) > 24:
                    found.sort(key=lambda t: (-t[0], -t[1], t[3]))
                    del found[24:]

    coedits = Counter()
    sources = set(changes)
    targets = {record[3] for records in samples.values() for record in records}
    for event in events:
        paths = set(event["files"])
        for src in paths & sources:
            for candidate in paths & targets:
                coedits[src, candidate] += 1

    candidates = defaultdict(list)
    for marker, records in samples.items():
        prevalence = df[marker.word]
        for base, refs, direct, path in records:
            if not direct:
                if alternatives[marker.word] and marker.kind in ("removed", "behavior"):
                    continue
                if prevalence > 12:
                    continue
                base *= min(1., sqrt(2 / prevalence))
            history = coedits[marker.source, path]
            score = base + min(.045, history * .015)
            candidates[path].append((score, marker, refs, prevalence, history))

    ranked = []
    for path, evidence in candidates.items():
        evidence.sort(key=lambda e: (-e[0], e[1].source, e[1].word))
        score, marker, refs, prevalence, history = evidence[0]
        score += min(.05, .025 * (len(evidence) - 1))
        names = {"direct_only": "removed export", "removed": "removed declaration", "signature": "changed signature",
                 "literal": "removed value", "behavior": "changed declaration"}
        detail = (f"Affected terms: {len(evidence)}; references to {names[marker.kind]}: {refs} "
                  f"in this file, found in {prevalence} other paths; {history} prior co-edits")
        ranked.append(dict(path=path, source=marker.source,
                           score=round(min(.99, score), 6), detail=detail))
    return sorted(ranked, key=lambda r: (-r["score"], r["path"], r["source"]))[:10]
