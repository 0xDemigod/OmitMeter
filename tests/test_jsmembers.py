"""Members that JavaScript and TypeScript modules define and use. Nothing here needs Git."""
from pathlib import Path
import posixpath
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jsimports
import jsmembers

IMPORT = "import { orders, Orders } from './orders';\n"
SUFFIXES = ("", ".ts", ".tsx", ".js", ".jsx", "/index.ts", "/index.js")


def members(text, path="orders.ts"):
    return jsmembers.collect(path, jsimports.read_tokens(path, text), text)


class Repository:
    """Modules by path that import one another by relative paths. A module without text cannot be read."""

    def __init__(self, files):
        self.members = {path: None if text is None else members(text, path) for path, text in files.items()}
        self.lookup = jsmembers.Lookup(self.members.get, self.target)

    def target(self, importer, spec):
        stem = posixpath.normpath(posixpath.join(posixpath.dirname(importer), spec))
        return next((stem + suffix for suffix in SUFFIXES if stem + suffix in self.members), None)

    def answers(self, path, called=False):
        """What is known of each member that a module uses, or of each call in it."""
        return [self.lookup.answer(path, use) for use in self.members[path].uses if called == (use.given is not None)]


class MemberCase(unittest.TestCase):
    def each(self, cases, check):
        for case in cases:
            with self.subTest(case=case):
                check(*case) if isinstance(case, tuple) else check(case)

    def uses(self, text, path="cart.ts"):
        return [(use.line, *use.owners[0], use.member) for use in members(text, path).uses if use.given is None]

    def both(self, cases, check):
        """Check every case as plain JavaScript and as TypeScript."""
        self.each([(path, *(case if isinstance(case, tuple) else (case,))) for case in cases
                   for path in ("cart.js", "cart.ts")], check)

    def assert_closed(self, path, text, names, name="X"):
        shape = members(text, path).defined[name]
        self.assertEqual((sorted(shape.members), shape.open), (sorted(names.split()), False))

    def assert_open(self, path, text, name="X"):
        found = members(text, path)
        shape = found.defined.get(name)
        unknown = shape is None or shape.open or any(base not in found.defined for base in shape.bases)
        self.assertTrue(unknown or "cancel" in found.unsure, shape)


class ShapeTests(MemberCase):
    def test_objects(self):
        self.both((
            ("const X = { list: () => [], cancel(id) { return { id }; }, short, 'a-b': 1, 3: 2 };\n",
             "list cancel short a-b 3"),
            ("const X = { async load() {}, *all() {}, async *each() {}, get size() { return 1; }, set size(v) {} };\n",
             "load all each size"),
            ("const X = { get: 1, set: 2, async: 3, static: 4, new: 5 };\n", "get set async static new"),
            ("const X = { get() {}, set(a) {}, async() {} };\n", "get set async"),
            ("const X = { ['list']: 1, [Symbol.iterator]() {} };\n", "list"),
            ("const X = { list: { cancel: 1 }, open: [{ held: 1 }], a: f({ held: 1 }) };\n", "list open a"),
            ("const X = { list: a ? b : c, open: a => ({ held: a }), last: function () { return { held: 1 }; } };\n",
             "list open last"),
            ("const X = Object.freeze({ list: 1 });\n", "list"),
            ("export const X = { list: 1 }, Y = { cancel: 1 };\n", "list"),
            ("const X = { list: 1 }\nconst Y = { cancel: 1 }\n", "list"),
            ("const X = {};\nX.list = 1;\nfunction f() { X.cancel ??= 1; }\n", "list cancel"),
            ("const X = { list: 1 };\nX.list.cancel = 1;\nY.X.held = 1;\nX.held == 1;\n", "list"),
            ("const X = {};\n", ""),
        ), self.assert_closed)
        self.each((
            ("orders.ts", "const X = { list: 1, cancel: 2 } as const;\n", "list cancel"),
            ("orders.ts", "const X = { list: 1 } satisfies Table;\n", "list"),
            ("orders.ts", "const X = { list: 1 } as const satisfies Table<string>;\n", "list"),
            ("orders.ts", "const X: Record<Kind, number> = { list: 1 };\n", "list"),
            ("orders.ts", "const X = Object.freeze({ list: <T,>(a: T) => a, cancel: 1 as number } as const);\n",
             "list cancel"),
            ("orders.ts", "export const X = { list: 1 } as const;\nexport type X = (typeof X)[keyof typeof X];\n",
             "list"),
            ("orders.tsx", "const X = { list: (a) => <p title={a.b}>{a.c}</p>, cancel: 1 };\n", "list cancel"),
        ), self.assert_closed)

    def test_objects_in_objects(self):
        nested = "const X = { ...more, a: { b: 1, c: { d: 1 } }, e: Object.freeze({ f: 1 }), g: [{ h: 1 }] };\n"
        self.both((
            (nested, "b c", "X.a"), (nested, "d", "X.a.c"), (nested, "f", "X.e"),
            ("const X = { a: { b: 1 } };\nX.a.c = 1;\n", "b c", "X.a"),
            ("export default { a: { b: 1 } };\n", "b", "exports.default.a"),
            ("module.exports = { a: { b: 1, c: { d: 1 } } };\n", "d", "exports.a.c"),
            ("exports.a = { b: 1 };\nexports.a.c = 1;\n", "b c", "exports.a"),
            ("class X { static a = { b: 1 }; }\n", "b", "X.a"),
            ("const X = { a: class { b() {} } };\n", "b", "X.a"),
        ), self.assert_closed)
        self.each((
            ("orders.ts", "const X = { a: { b: 1 } } as const;\n", "b", "X.a"),
            ("orders.ts", "const X = { a: { b: 1 } as const, c: 1 };\n", "b", "X.a"),
        ), self.assert_closed)
        self.both([(text, "X.a") for text in (
            "const X = { ...more, a: { cancel: 1, ...more } };\n", "const X = { a: { b: 1 }, ...more };\n",
            "const X = { a: { b: 1 }, [key]: 1 };\n", "const X = { a: { b: 1 }, a: f() };\n",
            "const X = { a: { b: 1 } };\nX.a = f();\n", "const X = { a: { b: 1 } };\nX.a[key] = 1;\n",
            "const X = { a: { b: 1 } };\nX[key] = 1;\n", "const X = { a: { b: 1 } };\nObject.assign(X.a, more);\n",
            "const X = { a: { b: 1 } };\nObject.assign(X, more);\n", "const X = f({ a: { b: 1 } });\n",
            "const X = { a: c ? { b: 1 } : d };\n", "const X = { a: { b: 1 } || c };\n",
            "const X = { get a() { return { b: 1 }; } };\n",
            "class X { a = { b: 1 }; }\n", "const X = { a: { b: 1 } };\nfunction f() { const X = g(); X.a = 1; }\n",
            "class X { static a = { b: 1 }; static f() { this.a = g(); } }\n",
            "class X { static a = { b: 1 }; static f(k) { this.a[k] = 1; } }\n",
            "class X { static a = { b: 1 }; static f(k) { this[k] = 1; } }\n",
        )], self.assert_open)
        self.assert_open("orders.js", "const X = { a: { b: 1 } };\nplugin(X.a);\n", "X.a")
        for text in ("const X: Table = { a: { b: 1 } };\n", "const X = { a: { b: 1 } } as Table;\n",
                     "const X = Object.freeze({ a: { b: 1 } } as Table);\n", "const X = <Table>{ a: { b: 1 } };\n",
                     "const X = { a: { b: 1 } as Table };\n", "const X = { a: <Table>{ b: 1 } };\n",
                     "const X: Record<A, B> = { a: { b: 1 } };\n", "class X { static a: B = { b: 1 }; }\n"):
            self.assert_open("orders.ts", text, "X.a")
        self.assertNotIn("b", members("const X = { a: { b: 1, ...more } };\n", "orders.js").unsure)

    def test_objects_that_may_have_more(self):
        start = "const X = { list: 1 };\n"
        self.both((
            "const X = { list: 1, ...base };\n", "const X = { [key]: 1 };\n", "const X = { [`a${b}`]: 1 };\n",
            "const X = { __proto__: base };\n", "const X = make({ list: 1 });\n",
            "const X = a ? { list: 1 } : { cancel: 1 };\n", "const X = { list: 1 } || base;\n",
            "const X = Object.freeze(base);\n", "const X = Object.create({ list: 1 });\n", "const X = [];\n",
            "const X = new Proxy({}, all);\n", "let X;\nX = { cancel: 1 };\n", "const { X } = { cancel: 1 };\n",
            "const X = (a, b);\n", "const X = () => ({ cancel: 1 });\n", "const X = Object.freeze({ list: 1 }).list;\n",
            start + "X[key] = 1;\n", start + "for (const key of all) X[key] = key;\n",
            start + "X[a][b] = 1;\nX[a] = 1;\n", start + "Object.assign(X, base);\n",
            start + "Object.defineProperty(X, 'cancel', { value: 1 });\n", start + "Object.setPrototypeOf(X, base);\n",
            start + "_.extend(X, base);\n", start + "merge(X, base);\n", start + "Object.assign(X.prototype, base);\n",
            start + "mixin(X);\n",
        ), self.assert_open)

    def test_what_plain_javascript_may_add(self):
        start = "const X = { list: 1 };\n"
        self.each((("orders.js", text) for text in (
            start + "plugin(X);\n", start + "require('./more')(X);\n", start + "const more = X;\nmore.cancel = 1;\n",
            "class X {}\nconst proto = X.prototype;\nproto.cancel = 1;\n", "@extra\nclass X {}\n",
            "function X() {}\n")), self.assert_open)
        self.each((
            ("orders.js", start + "const all = list(X);\nconsole.log(X);\nObject.keys(X).sort();\nreturn_(a, X);\n",
             "list"),
            ("orders.ts", start + "register(X);\n", "list"),
            ("orders.ts", "@Component({ a: 1 })\nexport class X { list() {} }\n", "list"),
        ), self.assert_closed)

    def test_classes(self):
        self.both((
            ("class X { list() {} static open() {} get size() { return 1; } set size(v) {} }\n", "list open size"),
            ("class X {\n  async load() {}\n  *all() {}\n  async *each() {}\n  static async make() {}\n"
             "  [Symbol.iterator]() {}\n}\n",
             "load all each make"),
            ("class X {\n  a = 1\n  b\n  c = () => { this.d = 1; }\n  static e = [1, 2]\n  'f' = 3;\n  #g = 4;\n"
             "  #h() {}\n}\n",
             "a b c d e f"),
            ("class X {\n  a = b\n  c\n  d = a +\n    b\n  e = f(\n    g\n  )\n  get = 1\n}\n", "a c d e get"),
            ("class X {\n  constructor() { this.a = 1; this.b ||= 2; this.#c = 3; this.d.e = 4; this.f == 5; }\n}\n",
             "constructor a b"),
            ("class X { f() { function g() { this.h = 1; } } }\n", "f h"),
            ("class X {\n  url = ''\n  is(value) { return value }\n  of = 1\n  in = 2\n}\n", "url is of in"),
            ("class X {\n  a = b\n    in (c)\n  d = 1\n}\n", "a d"),
            ("class X {\n  a = b\n  in(c) {}\n  as(c) {}\n}\n", "a in as"),
            ("class X { static { this.a = 1; } static b() {} }\n", "a b"),
            ("class X {}\nX.a = 1;\nX.prototype.b = function () {};\nX.prototype.c.d = 1;\n", "a b"),
            ("const X = class { list() {} };\n", "list"),
            ("const X = class Named { list() {} };\n", "list"),
            ("class Y { cancel() {} }\nclass X { list() { return class { held() {} }; } }\n", "list"),
            ("function f() { class X { cancel() {} } }\nclass X { list() {} }\n", "list"),
            ("class X { if() {} delete() {} class() {} get() {} static() {} }\n", "if delete class get static"),
        ), self.assert_closed)
        self.each((("orders.ts", *case) for case in (
            ("abstract class X {\n  abstract list(): void;\n  protected abstract readonly size: number;\n"
             "  abstract get a(): number;\n}\n",
             "list size a"),
            ("class X {\n  list(a: string): void;\n  list(a: number): void;\n  list(a: any) {}\n}\n", "list"),
            ("class X {\n"
             "  constructor(private readonly a: A, public b = 1, protected c?: C, d: D, @Inject(E) private e: E) {}\n"
             "}\n",
             "constructor a b c e"),
            ("class X<T extends { held: 1 }> implements Y, Z<T> {\n  a?: number;\n  b!: Map<string, { held: 1 }>;\n"
             "  c?(): void;\n}\n",
             "a b c"),
            ("class X {\n  @Input() a: string;\n  @Output()\n  b = new EventEmitter<string>();\n"
             "  @HostListener('x', ['$event']) c() {}\n}\n",
             "a b c"),
            ("class X {\n  declare a: number;\n  override b() {}\n  private static readonly c = 1;\n"
             "  accessor d = 1;\n}\n", "a b c d"),
            ("class X {\n  a: () => void;\n  b: { held: 1 } | null = null;\n"
             "  c = <T,>(d: T): { held: T } => ({ held: d });\n  e: string[]\n}\n",
             "a b c e"),
            ("class X {\n  a<T>(b: T): { held: T } { return { held: b }; }\n  f = (a as B).c\n  g = a < b\n  h = 1\n"
             "}\n", "a f g h"),
            ("class X {\n  low = (n: number) => n < 2\n  list() {}\n  high = (n: number) => n >= 2\n  last = 1\n}\n",
             "low list high last"),
            ("class X {\n  low = (n: number) => n < 2\n  list() {}\n  high = (n: number) => n > -1\n  last = 1\n}\n",
             "low list high last"),
            ("class X {\n  a: Map<\n    string,\n    B<C>\n  > = f()\n  b = new Map<string, number>()\n  c = 1\n}\n", "a b c"),
            ("class X {\n  a: Map<string,\n    { held: 1 }>\n  b = f<A>(1)\n  c = 1\n}\n", "a b c"),
        )), self.assert_closed)

    def test_classes_that_may_have_more(self):
        self.both((
            "class X extends mixin(Base) {}\n", "class X extends (a ? B : C) {}\n", "class X extends Missing {}\n",
            "class X { [name]() {} }\n", "class X { static [name] = 1; }\n", "class X { f(a) { this[a] = 1; } }\n",
            "class X { constructor(a) { Object.assign(this, a); } }\n", "class X {}\nX.prototype[name] = 1;\n",
            "class X {}\nObject.assign(X.prototype, base);\n", "class X extends Y.Z.A {}\n",
            "class X extends class {} {}\n",
        ), self.assert_open)
        self.each((("orders.ts", text) for text in (
            "class X { [key: string]: number; }\n", "class X {}\nnamespace X { export const cancel = 1; }\n",
            "declare module X { const cancel: number; }\n",
            "function X() {}\nnamespace X { export const cancel = 1; }\n",
            "class X {}\ninterface X extends Missing {}\n")), self.assert_open)

    def test_enums_and_types(self):
        self.each((("orders.ts", *case) for case in (
            ("enum X { Open, Closed = 'closed', 'on-hold' = 2, Last = Open | Closed }\n", "Open Closed on-hold Last"),
            ("export const enum X { Open = 1 << 0, Closed = f(1, 2), }\n", "Open Closed"),
            ("declare enum X { Open }\nenum X { Closed = 1 }\n", "Open Closed"),
            ("interface X {\n  a: string\n  b?(): void\n  readonly c: { held: 1 }\n  get d(): number\n"
             "  (e: string): X\n}\n",
             "a b c d"),
            ("interface X { a: 1, b: 2; }\ninterface X { c: (d: string) => { held: 1 } }\n", "a b c"),
            ("interface X {\n  a: string\n  as?: string\n  in: boolean\n  is(b: string): void\n  of: 1\n  extends?: 2\n}\n",
             "a as in is of extends"),
            ("class X {\n  a = b\n    as (string)\n  c: A\n    | B\n}\n", "a c"),
            ("interface X<T = { held: 1 }> { a: T; }\n", "a"),
            ("type X = { a: string; b?: number };\n", "a b"),
            ("type X = { a: 1 } | { b: 2 } | null;\n", "a b"),
            ("type X =\n  | Readonly<{ a: 1 }>\n  | Partial<{ b: 2 }>\n", "a b"),
            ("type X = { a: 1 } & { b: 2 }\ntype Y = { held: 1 }\n", "a b"),
        )), self.assert_closed)
        self.each((("orders.ts", text) for text in (
            "interface X { [key: string]: number }\n", "type X = { [K in Kind]: number };\n", "type X = { a: 1 }[];\n",
            "type X = A extends B ? { a: 1 } : { b: 1 };\n", "type X = Pick<Y, 'a'>;\ntype Y = { a: 1, cancel: 1 };\n",
            "type X = { a: 1 } & Missing;\n", "type X = { a: 1 } | string;\n", "type X = { a: 1 }['a'];\n",
            "type X = () => { a: 1 };\n", "type X = [{ a: 1 }];\n", "type X = keyof Y;\n", "type X = 'a' | 'b';\n",
            "interface X extends Missing { a: 1 }\n",
            "type X = (Y | Z);\n", "type X = import('./other').X;\n")), self.assert_open)


class ExportTests(MemberCase):
    def check(self, path, text, exported="", origins=(), stars=()):
        found = members(text, path)
        self.assertEqual(found.exported, dict(pair.split("=") for pair in exported.split()))
        self.assertEqual((found.origins, found.stars), (dict(origins), tuple(stars)))

    def test_ecmascript(self):
        self.both((
            ("export const a = {}, b = {};\nexport class C {}\n", "a=a b=b C=C"),
            ("const a = {};\nclass C {}\nexport { a, C as D };\n", "a=a D=C"),
            ("const a = {};\nexport default a;\n", "default=a"),
            ("const a = {};\nexport { a as default };\n", "default=a"),
            ("export default class C {}\n", "default=C"),
            ("export default class extends D {}\n", "default=exports.default"),
            ("export default { a: 1 };\n", "default=exports.default"),
            ("export { a, b as c } from './b';\n", "", {"a": ("./b", "a"), "c": ("./b", "b")}),
            ("export { default as a, c as default } from './b';\n", "",
             {"a": ("./b", "default"), "default": ("./b", "c")}),
            ("import { a as b } from './b';\nexport { b as c };\nexport default b;\n", "",
             {"c": ("./b", "a"), "default": ("./b", "a")}),
            ("export * from './b';\nexport * from './c';\n", "", (), ("./b", "./c")),
            ("export * as a from './b';\n", "", {"a": ("./b", "*")}),
            ("export const a = {};\nexport { b as a } from './b';\n", "a="),
        ), self.check)
        self.each((("orders.ts", *case) for case in (
            ("export enum A { B }\nexport const enum C { D }\nexport declare class E {}\nexport abstract class F {}\n",
             "A=A C=C E=E F=F"),
            ("export interface A {}\nexport type B = A;\nexport namespace C {}\n", "A=A B=B C=C"),
            ("@Component({})\nexport class A {}\n@B export default class C {}\n", "A=A default=C"),
            ("export type { A } from './b';\nexport { type C } from './b';\n", "",
             {"A": ("./b", "A"), "C": ("./b", "C")}),
            ("export type * from './b';\n", "", (), ("./b",)),
            ("class A {}\nexport = A;\n", "module.exports=A default=A"),
        )), self.check)

    def test_commonjs(self):
        whole = "module.exports=module.exports default=module.exports"
        self.each((("orders.js", *case) for case in (
            ("class A {}\nmodule.exports = A;\n", "module.exports=A default=A"),
            ("class A {}\nmodule.exports = { A, b: A, c: { d: 1 } };\n", f"{whole} A=A b=A c=exports.c"),
            ("exports.a = { b: 1 };\nmodule.exports.c = class {};\n", "a=exports.a c=exports.c"),
            ("module.exports = require('./b');\n", "",
             {"module.exports": ("./b", "module.exports"), "default": ("./b", "module.exports")}, ("./b",)),
            ("module.exports = { ...require('./b'), a: 1 };\n", f"{whole} a=exports.a", (), ("./b",)),
            ("module.exports = { a: require('./b').c };\n", whole, {"a": ("./b", "c")}),
            ("const { c } = require('./b');\nmodule.exports = { c };\n", whole, {"c": ("./b", "c")}),
            ("if (a) exports.b = {};\nif (a) { exports.c = {}; }\n", "b=exports.b c="),
            ("exports.a = {};\nexports.a = {};\nexports.b = {};\nexports.b = d;\n", "a=exports.a b="),
            ("const a = module.exports = { b: 1 };\nexports = module.exports = a;\n", "module.exports= default="),
        )), self.check)


class UseTests(MemberCase):
    def check(self, path, text, *wanted, start=IMPORT):
        self.assertEqual(self.uses(start + text, path), [(line, "./orders", *use.split(".")) for line, use in wanted])

    def found(self, path, text, line, use):
        self.check(path, text, (line, use))

    def test_uses_of_what_is_imported(self):
        self.both((
            ("orders.cancel(1);\n", 2, "orders.cancel"), ("const f = orders.cancel;\n", 2, "orders.cancel"),
            ("f(a, orders.cancel, b);\n", 2, "orders.cancel"), ("const a = [orders.cancel];\n", 2, "orders.cancel"),
            ("const a = { b: orders.cancel };\n", 2, "orders.cancel"),
            ("const f = () => orders.cancel(1);\n", 2, "orders.cancel"),
            ("const f = (a) => {\n  return orders.cancel(a);\n};\n", 3, "orders.cancel"),
            ("f(...orders.cancel(1));\n", 2, "orders.cancel"),
            ("const a = `${orders.cancel(1)}`;\n", 2, "orders.cancel"),
            ("a = b ? orders.cancel : c;\n", 2, "orders.cancel"),
            ("const a = b === orders.cancel ? 1 : 2;\n", 2, "orders.cancel"),
            ("b && orders.cancel(1);\n", 2, "orders.cancel"),
            ("switch (a) {\n  case orders.cancel: f();\n}\n", 3, "orders.cancel"),
            ("if (a) orders.cancel(1);\n", 2, "orders.cancel"),
            ("if (orders.cancel(1)) f();\n", 2, "orders.cancel"),
            ("orders\n  .cancel(1);\n", 3, "orders.cancel"), ("orders?.cancel(1);\n", 2, "orders.cancel"),
            ("const f = orders?.cancel;\n", 2, "orders.cancel"),
            ("a(orders.cancel(1) || b, orders.cancel);\n", 2, "orders.cancel"),
            ("Orders.cancel(1);\n", 2, "Orders.cancel"), ("new Orders().cancel(1);\n", 2, "Orders.cancel"),
            ("(new Orders(1)).cancel(1);\n", 2, "Orders.cancel"),
            ("Orders.prototype.cancel.call(a);\n", 2, "Orders.cancel"),
            ("const o = new Orders();\no.cancel(1);\n", 3, "Orders.cancel"),
            ("let o;\nfunction f() { o = new Orders(a, b); }\no.cancel(1);\n", 4, "Orders.cancel"),
            ("let o = null;\no = new Orders;\no.cancel(1);\n", 4, "Orders.cancel"),
            ("class A { o = new Orders(); f() {\n  this.o.cancel(1);\n} }\n", 3, "Orders.cancel"),
            ("class A { constructor() { this.o = new Orders(); } f() { return this.o.cancel(1); } }\n", 2,
             "Orders.cancel"),
            ("class A { o = new Orders(); }\nclass B extends A {\n  f() { this.o.cancel(1); }\n}\n", 4, "Orders.cancel"),
            ("class A { o = new Orders(); f() {\n  try { g(); } catch (e) { h.map((a) => { this.o.cancel(a); }); }\n} }\n", 3,
             "Orders.cancel"),
            ("orders.cancel(1);\norders.cancel(2);\n", 2, "orders.cancel"),
            ("orders.a = 1;\norders.a.cancel.b = 2;\norders.cancel(1);\n", 4, "orders.cancel"),
            ("function f(a) { a.orders.open(); }\norders.cancel(1);\n", 3, "orders.cancel"),
        ), self.found)
        self.each(((path, *case) for path in ("cart.jsx", "cart.tsx") for case in (
            ("const A = () => <Badge kind={orders.cancel} />;\n", 2, "orders.cancel"),
            ("const A = () => (\n  <ul>\n    {all.map((a) => <li key={a.b}>{orders.cancel(a)}</li>)}\n  </ul>\n);\n", 4,
             "orders.cancel"),
            ("const A = () => <a onClick={() => orders.cancel(1)}>orders.held {'orders.open'}</a>;\n", 2,
             "orders.cancel"),
        )), self.found)

    def test_uses_of_what_has_the_type(self):
        self.each((("cart.ts", text, line, "Orders.cancel") for text, line in (
            ("function f(o: Orders) { o.cancel(1); }\n", 2),
            ("function f(a: A, o?: Orders): void {\n  o!.cancel(1);\n}\n", 3),
            ("function f(o: Orders | null) { o.cancel(1); }\n", 2),
            ("function f(o: undefined | Orders) { o.cancel(1); }\n", 2),
            ("function f(o: Readonly<Orders>) { o.cancel(1); }\n", 2),
            ("function f(o: Orders<A, B[]>) { o.cancel(1); }\n", 2),
            ("function f(o: Orders = g()) { o.cancel(1); }\n", 2), ("const f = (o: Orders): void => o.cancel(1);\n", 2),
            ("const f = async ({ a }: A, o: Orders): Promise<{ b: 1 }> => { o.cancel(1); };\n", 2),
            ("const f = <T extends A>(o: Orders, a: T) => o.cancel(a);\n", 2),
            ("let o: Orders | undefined;\no = g();\no.cancel(1);\n", 4),
            ("class A { constructor(private readonly o: Orders) {} f() { this.o.cancel(1); } }\n", 2),
            ("class A {\n  private o?: Orders;\n  f() { return this.o.cancel(1); }\n}\n", 4),
            ("class A {\n  @Input() o!: Orders;\n  f = () => this.o.cancel(1);\n}\n", 4),
            ("abstract class A { protected abstract o: Orders; f() { this.o.cancel(1); } }\n", 2),
            ("const o: Orders = {\n  cancel: (a) => a,\n};\n", 3),
            ("const o: Orders = { cancel() {} };\n", 2),
            ("const { cancel } = new Orders();\nconst f = (o: Orders) => o.cancel();\n", 3),
            ("const f = ({ cancel }: Orders) => cancel(1);\n", 2), ("function f({ cancel: stop }: Orders) {}\n", 2),
        )), self.found)
        self.each((("cart.ts", text, 2, "orders.cancel") for text in (
            "const { cancel } = orders;\n", "const { cancel: stop, ...rest } = orders;\n",
            "type A = typeof orders.cancel;\n", "const { cancel = f } = orders;\n")), self.found)

    def test_members_of_members(self):
        self.both((
            ("orders.a.cancel(1);\n", ("orders", "a"), ("orders.a", "cancel")),
            ("const b = orders.a.b.cancel;\n", ("orders", "a"), ("orders.a", "b"), ("orders.a.b", "cancel")),
            ("Orders.a.cancel(1);\n", ("Orders", "a"), ("Orders.a", "cancel")),
            ("orders.a?.cancel(1);\n", *[("orders", "a")][:0], ("orders.a", "cancel")),
            ("new Orders().a.cancel(1);\n", ("Orders", "a")), ("const o = new Orders();\no.a.cancel(1);\n", ("Orders", "a")),
            ("orders.a().cancel(1);\n", ("orders", "a")), ("orders.a[0].cancel(1);\n", ("orders", "a")),
        ), lambda path, text, *wanted: self.assertEqual(
            [(use.owners[0][1], use.member) for use in members(IMPORT + text, path).uses if use.given is None and (
                path.endswith(".js") or (use.owners[0][1], use.member) in wanted)], list(wanted)))

    def test_members_of_imported_bases(self):
        self.both((
            ("class A extends Orders {\n  f() { this.cancel(1); }\n}\n", 3, "Orders.cancel"),
            ("class A extends Orders {\n  cancel() { return super.cancel(); }\n}\n", 3, "Orders.cancel"),
            ("class A extends Orders {\n  static f() { return super.cancel(); }\n}\n", 3, "Orders.cancel"),
            ("class A extends Orders {\n  f = () => g(this.cancel);\n}\n", 3, "Orders.cancel"),
            ("class A extends Orders { f() {\n  all.map((a) => { this.cancel(a); }); } }\n", 3, "Orders.cancel"),
            ("class A extends Orders {}\nclass B extends A {\n  f() { this.cancel(1); }\n}\n", 4, "Orders.cancel"),
            ("export default class extends Orders { f() { this.cancel(1); } }\n", 2, "Orders.cancel"),
            ("function f() { return class extends Orders { g() { this.cancel(1); } }; }\n", 2, "Orders.cancel"),
        ), self.found)
        self.found("cart.ts", "class A extends Orders<B> implements C { f() { this.cancel(1); } }\n", 2, "Orders.cancel")
        self.check("cart.js", "class A extends shop.Orders { f() { this.cancel(1); } }\n", (2, "Orders.cancel"),
                   start="import * as shop from './orders';\n")

    def test_ways_to_import(self):
        ecmascript = (
            ("import orders from './orders';\norders.cancel(1);\n", "default.cancel"),
            ("import { orders as o } from './orders';\no.cancel(1);\n", "orders.cancel"),
            ("import { default as o } from './orders';\no.cancel(1);\n", "default.cancel"),
            ("import shop, { orders } from './orders';\norders.cancel(1);\n", "orders.cancel"),
            ("import * as shop from './orders';\nshop.orders.cancel(1);\n", "orders.cancel"),
            ("import * as shop from './orders';\nnew shop.Orders().cancel(1);\n", "Orders.cancel"),
            ("const { orders } = await import('./orders');\norders.cancel(1);\n", "orders.cancel"),
        )
        commonjs = (
            ("const { orders } = require('./orders');\norders.cancel(1);\n", "orders.cancel"),
            ("const { orders: o } = require('./orders');\no.cancel(1);\n", "orders.cancel"),
            ("const { orders } = require('./orders'), a = 1;\norders.cancel(1);\n", "orders.cancel"),
            ("const orders = require('./orders').orders;\norders.cancel(1);\n", "orders.cancel"),
            ("const Orders = require('./orders').Orders;\nconst o = new Orders();o.cancel(1);\n", "Orders.cancel"),
        )
        typed = (
            ("import type { Orders } from './orders';\nexport const f = (o: Orders) => o.cancel(1);\n",
             "Orders.cancel"),
            ("import { type Orders } from './orders';\nexport const f = (o: Orders) => o.cancel(1);\n",
             "Orders.cancel"),
            ("import type Orders from './orders';\nexport const f = (o: Orders) => o.cancel(1);\n", "default.cancel"),
            ("import * as shop from './orders';\nexport const f = (o: shop.Orders) => o.cancel(1);\n", "Orders.cancel"),
        )
        self.both(ecmascript + commonjs, lambda path, text, use: self.check(path, text, (2, use), start=""))
        self.each(typed, lambda text, use: self.check("cart.ts", text, (2, use), start=""))
        for text, name in (("const orders = require('./orders');\norders.cancel(1);\n", "module.exports"),
                           ("const shop = require('./orders');\nshop.orders.cancel(1);\n", "orders")):
            with self.subTest(text=text):
                self.assertIn((2, "./orders", name, "cancel"), self.uses(text, "cart.js"))

    def test_uses_that_need_more_than_the_value(self):
        self.both((
            ("orders.cancel(1);\n", 2), ("f(orders.cancel.b);\n", 2), ("f(orders.cancel[0]);\n", 2),
            ("orders.cancel`a`;\n", 2), ("new orders.cancel();\n", 2), ("f(...orders.cancel);\n", 2),
            ("class A extends orders.cancel {}\n", 2), ("for (const a of orders.cancel) f(a);\n", 2),
            ("f(a in orders.cancel);\n", 2), ("f(a instanceof orders.cancel);\n", 2), ("(orders.cancel)(1);\n", 2),
            ("const { a } = orders.cancel;\n", 2), ("const { a } = await orders.cancel;\n", 2),
            ("f(({ a } = orders.cancel));\n", 2), ("const a: { b: 1 } = orders.cancel;\n", None),
            ("f(orders.cancel);\norders.cancel(1);\n", 3), ("new Orders().cancel(1);\n", 2),
            ("f(orders.cancel);\n", None), ("const a = orders.cancel;\n", None), ("const { cancel } = orders;\n", None),
            ("const a = [orders.cancel];\n", None), ("orders.cancel\n(a);\n", 2),
            ("try { orders.cancel(1); } catch {}\nf(orders.cancel);\n", None),
        ), lambda path, text, line: self.assertEqual(
            [line for (_, member), line in members(IMPORT + text, path).needed.items() if member == "cancel"],
            [line] if line else []))

        self.assertEqual(members(IMPORT + "const { cancel: { a }, list } = orders;\n", "cart.ts").needed,
                         {(("./orders", "orders"), "cancel"): 2})
        for path in ("cart.tsx", "cart.js"):
            for text in ("const a = <b c={orders.cancel} />;\n", "f(<b c={orders.cancel}>{a} {f(1)}</b>);\n",
                         "const f = () => <b>{a}<i>{orders.cancel}</i></b>;\n", "f(a ? <b>{(orders.cancel)}</b> : 1);\n"):
                with self.subTest(path=path, text=text):
                    found = members(IMPORT + text, path)
                    self.assertEqual([[use.member for use in found.uses], found.needed], [["cancel"], {}])
            self.assertEqual(members(IMPORT + "const a = <b c={orders.cancel(1)} />;\n", path).needed,
                             {(("./orders", "orders"), "cancel"): 2})

    def test_uses_inside_try_are_optional(self):
        for text, optional in (("try { orders.cancel(1); } catch {}\n", True),
                               ("try { f(); } catch { orders.cancel(1); }\n", False),
                               ("try { orders.cancel(1); } finally {}\norders.cancel(2);\n", False),
                               ("try { f(() => { orders.cancel(1); }); } catch {}\n", True)):
            with self.subTest(text=text):
                self.assertEqual({use.optional for use in members(IMPORT + text, "cart.ts").uses}, {optional})
        self.assertEqual(members(IMPORT + "orders.cancel(1);\n", "cart.ts").uses[0].what, "uses 'orders.cancel'")

    def test_uses_that_are_expected_to_fail_are_optional(self):
        self.both((
            ("expect(() => orders.cancel(1)).toThrow();\n", True), ("expect(() => orders.cancel(1)).to.throw();\n", True),
            ("expect(() => { orders.cancel(1); }).toThrow(TypeError);\n", True),
            ("expect(function () { orders.cancel(1); }).toThrowError(/not a function/);\n", True),
            ("expect(() => orders.cancel(1)).toThrow('is not a function');\n", True),
            ("await expect(async () => orders.cancel(1)).rejects.toThrow();\n", True),
            ("assert.throws(() => orders.cancel(1));\n", True), ("assert.throws(() => orders.cancel(1), TypeError);\n", True),
            ("t.throws(() => orders.cancel(1));\n", True), ("await assert.rejects(async () => orders.cancel(1));\n", True),
            ("expect(() => orders.cancel(1)).not.toThrow();\n", False),
            ("assert.doesNotThrow(() => orders.cancel(1));\n", False),
            ("expect(() => orders.cancel(1)).toThrow('too late');\n", False),
            ("expect(() => orders.cancel(1)).toThrow(CancelError);\n", False),
            ("assert.throws(() => orders.cancel(1), CancelError);\n", False),
            ("expect(orders.cancel(1)).toThrow();\n", False), ("expect(() => orders.cancel(1)).toBe(f);\n", False),
            ("expect(() => orders.cancel(1)).toThrow();\norders.cancel(2);\n", False),
        ), lambda path, text, optional: self.assertEqual(
            {use.optional for use in members(IMPORT + text, path).uses}, {optional}))


class SilentTests(MemberCase):
    """Nothing here certainly needs a member `cancel` of something from ./orders."""

    def silent(self, path, text):
        self.assertEqual([use for use in self.uses(IMPORT + text, path) if use[-1] == "cancel"], [])

    def test_names_that_something_else_has_too(self):
        self.both((
            "function f(orders) { orders.cancel(); }\n", "function f(a, orders = b) { orders.cancel(); }\n",
            "function f(...orders) { orders.cancel(); }\n", "function f({ orders }) { orders.cancel(); }\n",
            "function f({ a: orders = 1 }) { orders.cancel(); }\n",
            "function f({ a: { b: [, orders] } }) { orders.cancel(); }\n",
            "all.forEach((orders) => orders.cancel());\n", "all.forEach(orders => orders.cancel());\n",
            "all.map(async orders => { await orders.cancel(); });\n",
            "all.reduce((a, [orders]) => orders.cancel(), {});\n",
            "const f = function (orders) { orders.cancel(); };\n", "const a = { f(orders) { orders.cancel(); } };\n",
            "class A { f(orders) { orders.cancel(); } }\n", "class A { set a(orders) { orders.cancel(); } }\n",
            "function* f(orders) { yield orders.cancel(); }\n",
            "class A { static async *f(orders) { orders.cancel(); } }\n",
            "function f() { const orders = g(); orders.cancel(); }\n",
            "function f() { let a = 1, orders; orders.cancel(); }\n",
            "function f() { var a\n  var orders = g()\n  orders.cancel() }\n",
            "function f() { const { orders } = g(); orders.cancel(); }\n",
            "function f() { const { a: { b: [orders] } } = g(); orders.cancel(); }\n",
            "const [orders] = g(); orders.cancel();\n", "function f() { ({ orders } = g()); orders.cancel(); }\n",
            "function f() { [a, orders] = g(); orders.cancel(); }\n", "for (const orders of all) orders.cancel();\n",
            "for (const [a, orders] of all) orders.cancel();\n", "for (const { orders } of all) orders.cancel();\n",
            "for (orders of all) orders.cancel();\n",
            "for (let orders = a; orders; orders = orders.b) orders.cancel();\n",
            "try { f(); } catch (orders) { orders.cancel(); }\n",
            "try { f(); } catch ({ orders }) { orders.cancel(); }\n",
            "function f() { function orders() {} orders.cancel(); }\n",
            "function f() { class orders {} orders.cancel(); }\n", "orders = g();\norders.cancel();\n",
            "function f(Orders) { new Orders().cancel(); }\n",
            "function f() { const o = new Orders(); }\nfunction g(o) { o.cancel(); }\n",
            "let o = new Orders();\no = g();\no.cancel();\n",
            "const o = new Orders();\nfor (const o of all) o.cancel();\n",
            "class A { f() { this.o = new Orders(); } }\nclass B { f() { this.o = g(); this.o.cancel(); } }\n",
            "class A { o = new Orders(); }\nclass B { o() {} f() { this.o.cancel(); } }\n",
            "class A { o = new Orders(); }\nclass B extends C { f() { this.o.cancel(); } }\n",
            "class A { o = new Orders(); }\nconst b = { f() { this.o.cancel(); } };\n",
            "class A { o = new Orders(); f() { return { g() { this.o.cancel(); } }; } }\n",
            "class A { o = new Orders(); f() { g(function () { this.o.cancel(); }); } }\n",
            "class A extends B { o = new Orders(); }\nclass B extends A { f() { this.p.cancel(); } }\n",
        ), self.silent)

    def test_members_that_a_class_has_itself(self):
        call = "f() { this.cancel(); }"
        self.both((
            f"class A extends Orders {{ cancel() {{}} {call} }}\n", f"class A extends Orders {{ cancel = 1; {call} }}\n",
            f"class A extends Orders {{ constructor() {{ super(); this.cancel = 1; }} {call} }}\n",
            f"class A extends Orders {{ constructor(a) {{ super(); Object.assign(this, a); }} {call} }}\n",
            f"class A extends Orders {{ g(a) {{ this[a] = 1; }} {call} }}\n",
            f"class A extends Orders {{ [name]() {{}} {call} }}\n",
            f"class A extends Orders {{ {call} }}\nA.prototype.cancel = g;\n",
            f"class A extends Orders {{ {call} }}\nObject.assign(A.prototype, more);\n",
            f"class A extends Orders {{ {call} }}\nclass B extends A {{ cancel() {{}} }}\n",
            f"class A extends Orders {{ {call} }}\nfunction setup() {{ this.cancel = 1; }}\n",
            f"class A extends Orders {{ cancel() {{}} }}\nclass B extends A {{ {call} }}\n",
            "class A extends Orders { cancel() {} }\nclass B extends A { f() { super.cancel(); } }\n",
            f"class A extends mixin(Orders) {{ {call} }}\n", f"class A extends B {{ {call} }}\n",
            f"class A {{ {call} }}\nclass B extends Orders {{}}\n", f"class A extends B {{}}\nclass B extends A {{ {call} }}\n",
            "class A extends Orders { f() { return { g() { this.cancel(); } }; } }\n",
            "class A extends Orders { f() { g(function () { this.cancel(); }); } }\n",
            "class A extends Orders { f(this: B) { this.cancel(); } }\n",
            "class A extends Orders { #cancel = 1; f() { return this.#cancel; } }\n",
            "function f(Orders) { class A extends Orders { g() { this.cancel(); } } }\n",
        ), self.silent)
        self.silent("cart.js", f"class A extends Orders {{ {call} }}\nfunction setup(a) {{ a.cancel = 1; }}\n")
        self.silent("cart.js", f"@more\nclass A extends Orders {{ {call} }}\n")
        self.silent("cart.ts", f"class A extends Orders {{ constructor(private cancel: B) {{ super(); }} {call} }}\n")
        self.silent("cart.ts", f"interface A {{ cancel(): void }}\nclass A extends Orders {{ {call} }}\n")

    def test_types_that_do_not_say_enough(self):
        self.each((("cart.ts", text) for text in (
            "function f(orders: A) { orders.cancel(); }\n", "const f = (orders: A): void => orders.cancel();\n",
            "const f = <T,>(orders: T) => orders.cancel();\n",
            "function f(orders?: A): asserts orders is B { orders!.cancel(); }\n",
            "class A { constructor(private orders: B) {} f() { this.orders.cancel(); } }\n",
            "abstract class A { abstract orders: B; f() { this.orders.cancel(); } }\n",
            "class A { @Input() orders: B; get a() { return this.orders.cancel; } }\n",
            "function f(a: Orders | A) { a.cancel(); }\n", "function f(a: Orders & A) { a.cancel(); }\n",
            "function f(a: Orders[]) { a.cancel(); }\n", "function f(a: Promise<Orders>) { a.cancel(); }\n",
            "function f(a: Pick<Orders, 'b'>) { a.cancel(); }\n",
            "function f(a: Map<string, Orders>) { a.cancel(); }\n", "function f(a: () => Orders) { a.cancel(); }\n",
            "function f(a: Orders['b']) { a.cancel(); }\n", "function f(a: { b: Orders }) { a.cancel(); }\n",
            "function f(a: [Orders]) { a.cancel(); }\n", "function f(a: A extends B ? Orders : A) { a.cancel(); }\n",
            "function f(a: keyof Orders) { a.cancel(); }\n", "function f<Orders>(a: Orders) { a.cancel(); }\n",
            "class A<Orders> { f(a: Orders) { a.cancel(); } }\n",
            "function f(a: Orders) {}\nfunction g(a) { a.cancel(); }\n",
            "function f(a: Orders) {}\nfunction g(a: A) { a.cancel(); }\n",
            "function f(a: Orders) {}\nall.map(a => a.cancel());\n",
            "function f(a: Orders) {}\nfor (const a of all) a.cancel();\n",
            "function f(a: Orders) { if (a instanceof B) a.cancel(); }\n",
            "function f(a: Orders) { if (isB(a)) a.cancel(); }\n",
            "function f(a: Orders) { assertB(a); a.cancel(); }\n", "function f(a: Orders) { (a as B).cancel(); }\n",
            "interface Orders { a: 1 }\nfunction f(a: Orders) { a.cancel(); }\n",
            "enum Orders { A }\nf(Orders.cancel);\n", "namespace orders { export const a = 1; }\norders.cancel();\n",
            "type Orders = A;\nfunction f(a: Orders) { a.cancel(); }\n",
            "declare module './orders' { interface Orders { cancel(): void } }\nnew Orders().cancel();\n",
            "const a = { b: Orders };\na.cancel();\n", "const a = b as Orders;\na.cancel();\n",
            "const a = b < Orders > c.cancel;\n", "const a = f<Orders>(b).cancel;\n",
            "const a = { ...b } as { o: Orders, cancel: 1 };\n",
            "const a: Orders = { ...b, cancel: 1 };\n", "const a: Orders = { [b]: 1, cancel: 1 };\n",
            "const a: Orders[] = [{ cancel: 1 }];\n", "(orders as any).cancel();\n", "(orders as any).cancel?.();\n",
            "// @ts-ignore\norders.cancel();\n", "// @ts-expect-error not in all versions\n\norders.cancel();\n",
            "/* @ts-ignore */\norders.cancel();\n", "f();\n// @ts-ignore\nif (orders.cancel) g();\n",
            "// @ts-nocheck\nif (orders.cancel) orders.cancel();\n",
            "const { a: { cancel } } = orders;\n", "function f({ a }: Orders, { cancel }: A) {}\n",
            "@orders.cancel\nclass A {}\n", "class A { @Orders.cancel() a = 1; }\n",
        )), self.silent)

    def test_members_that_may_be_absent(self):
        """Only plain JavaScript can ask for a member that the declared type lacks."""
        self.each((
            "orders.cancel?.(1);\n", "if (orders.cancel) orders.cancel(1);\n",
            "if (!orders.cancel) f();\n", "orders.cancel && orders.cancel(1);\n",
            "if (a && orders.cancel) orders.cancel(1);\n", "const f = orders.cancel || g;\n",
            "const f = orders.cancel ?? g;\n", "const f = orders.cancel ? 1 : 2;\n",
            "const f = (orders.cancel) ? 1 : 2;\n", "typeof orders.cancel === 'function' && orders.cancel(1);\n",
            "if (orders.cancel === undefined) f(); else orders.cancel(1);\n",
            "if (undefined !== orders.cancel) orders.cancel(1);\n", "if (orders.cancel != null) orders.cancel(1);\n",
            "if (orders.cancel !== void 0) orders.cancel(1);\n", "while (orders.cancel) orders.cancel(1);\n",
            "if (isFunction(orders.cancel)) orders.cancel(1);\n", "const { cancel = f } = orders;\n",
            "if (orders?.cancel) f();\n",
        ), self.only_typed)

    def only_typed(self, text):
        self.silent("cart.js", text)
        self.assertEqual([use[1:] for use in self.uses(IMPORT + text, "cart.ts")], [("./orders", "orders", "cancel")])

    def test_members_that_are_expected_to_be_absent(self):
        self.both((
            "'cancel' in orders && orders.cancel(1);\n", "if (orders.hasOwnProperty('cancel')) orders.cancel(1);\n",
            "if (Object.hasOwn(orders, 'cancel')) orders.cancel(1);\n", "expect(orders.cancel).toBeUndefined();\n",
            "assert.equal(orders.cancel, undefined);\n", "assert(!orders.cancel);\n", "t.is(orders.cancel, undefined);\n",
            "assert.ok(orders.cancel === undefined);\n", "expect(typeof orders.cancel).toBe('undefined');\n",
            "expect(orders).not.toHaveProperty('cancel');\norders.cancel;\n",
        ), self.silent)

    def test_members_that_the_file_itself_adds(self):
        self.both((
            "orders.cancel = () => 1;\norders.cancel(1);\n", "orders.cancel ||= f;\norders.cancel(1);\n",
            "orders.cancel++;\n", "delete orders.cancel;\n",
            "Object.assign(orders, { cancel: f });\norders.cancel(1);\n",
            "Orders.prototype.cancel = f;\nnew Orders().cancel(1);\n",
            "_.extend(Orders.prototype, { cancel: f });\nnew Orders().cancel(1);\n",
            "jest.mock('./orders', () => ({ orders: { cancel: f } }));\norders.cancel(1);\n",
        ), self.silent)

    def test_other_things_with_the_same_words(self):
        self.both((
            "a.orders.cancel();\n", "a?.orders.cancel();\n", "this.orders.cancel();\n", "orders().cancel();\n",
            "orders[0].cancel();\n", "f(orders).cancel();\n", "orders['cancel']();\n",
            "new Orders().a.cancel();\n", "new a.Orders().cancel();\n",
            "const a = { orders: { cancel: 1 }, cancel: orders };\n", "const a = 'orders.cancel()';\n",
            "// orders.cancel()\n", "/* orders.cancel() */\n", "const a = /orders.cancel/.test(b);\n",
            "const a = `orders.cancel()`;\n", "const a = b ? orders : cancel;\n", "orders\ncancel();\n",
            "f(orders, cancel);\n", "const o = [new Orders()];\no.cancel();\n",
            "const o = new Orders().b();\no.cancel();\n", "const o = a || new Orders();\no.cancel();\n",
            "const o = { a: new Orders() };\no.cancel();\n", "const o = () => new Orders();\no.cancel();\n",
            "const o = await Orders.b();\no.cancel();\n",
        ), self.silent)
        self.each((("cart.jsx", text) for text in (
            "const A = () => <p>orders.cancel()</p>;\n", "const A = () => <orders.B cancel={1} />;\n",
            "const A = () => <p title='orders.cancel' />;\n")), self.silent)

    def test_what_every_object_has(self):
        text = ("orders.toString();\norders.hasOwnProperty('a');\nOrders.name;\nOrders.prototype;\n"
                "await orders.then(f);\nOrders.call(a);\n")
        self.both((text,), lambda path, text: self.assertEqual(self.uses(IMPORT + text, path), []))


class LookupTests(MemberCase):
    def check(self, files, use, wanted):
        """Compare the answer for the last use in a file that starts by importing from ./orders."""
        self.assertEqual(Repository({**files, "cart.ts": use}).answers("cart.ts")[-1], wanted)

    def each_way(self, use, cases):
        """Check every defining text with a member that it has and with one that it lacks."""
        for path, text in cases:
            for member, wanted in (("list", (path, "")), ("held", (path, "has no 'held'"))):
                with self.subTest(text=text, member=member):
                    self.check({path: text}, use.replace("member", member), wanted)

    def test_things_by_name(self):
        self.each_way("import { orders } from './orders';\norders.member;\n", (
            ("orders.ts", "export const orders = { list: 1 };\n"),
            ("orders.js", "const orders = { list: 1 };\nexport { orders };\n"),
            ("orders.ts", "class Orders { list() {} }\nexport const orders = new Orders();\n"),
            ("orders.ts", "interface Orders { list: 1 }\nexport const orders: Orders = make();\n"),
            ("orders.ts", "const all = { list: 1 };\nexport const orders = all;\n"),
            ("orders.ts", "export enum orders { list }\n"), ("orders/index.js", "exports.orders = { list: 1 };\n"),
            ("orders.js", "const orders = { list: 1 };\nmodule.exports = { orders };\n"),
            ("orders.js", "module.exports = { orders: { list: 1 } };\n"),
            ("orders.js", "class A { list() {} }\nmodule.exports.orders = new A();\n"),
            ("orders.js", "class A { list() {} }\nmodule.exports = { orders: A };\n")))

    def test_members_of_members(self):
        for use in ("import { orders } from './orders';\norders.a.member;\n",
                    "import * as shop from './orders';\nshop.orders.a.member;\n"):
            self.each_way(use, (
                ("orders.ts", "export const orders = { a: { list: 1 } };\n"),
                ("orders.js", "const orders = { a: { list: 1 } };\nexport { orders };\n"),
                ("orders.js", "module.exports = { orders: { a: { list: 1 } } };\n"),
                ("orders.ts", "const all = { a: { list: 1 } };\nexport const orders = all;\n"),
                ("orders.ts", "const a = { list: 1 };\nexport const orders = { a };\n"),
                ("orders.ts", "const b = { list: 1 };\nexport const orders = { a: b };\n"),
                ("orders.ts", "export class orders { static a = { list: 1 }; }\n"),
                ("orders.ts", "class Base { static a = { list: 1 }; }\nexport class orders extends Base {}\n")))
        for text in ("export const orders = { ...b };\n", "export const orders = { a: f() };\n", "export const orders = f();\n",
                     "export const orders = { a: { list: 1 }, ...b };\n", "export const orders = { b: { list: 1 } };\n",
                     "export class orders extends f() { static b = 1; }\n", "export const orders: A = { a: { list: 1 } };\n"):
            with self.subTest(text=text):
                found = Repository({"orders.ts": text, "cart.ts": "import { orders } from './orders';\norders.a.held;\n"})
                answers = {use.member: found.lookup.answer("cart.ts", use)[1] for use in found.members["cart.ts"].uses}
                self.assertIsNone(answers["held"])
        files = {"orders.ts": "export { orders } from './b';\n", "b.ts": "export const orders = { a: { list: 1 } };\n"}
        found = Repository({**files, "cart.ts": "import { orders } from './orders';\norders.a.held;\n"})
        self.assertEqual([found.lookup.answer("cart.ts", use) for use in found.members["cart.ts"].uses if use.member == "held"],
                         [("b.ts", "has no 'held'")])

    def test_members_of_the_imported_base(self):
        """What a class asks of `this` has to be in the class that it extends, or in the bases of that one."""
        for base, problem in (("class Base { list() {} }\n", "has no 'held'"), ("class Base { held() {} }\n", ""),
                              ("class Base { constructor() { this.held = 1; } }\n", ""),
                              ("class Base { constructor(a) { Object.assign(this, a); } }\n", None),
                              ("class Top { held() {} }\nclass Base extends Top {}\n", ""),
                              ("class Base extends Missing {}\n", None), ("const Base = mixin(A);\n", None)):
            for use in ("this.held();", "super.held();", "if (a) this.held();"):
                with self.subTest(base=base, use=use):
                    text = "import { Base } from './base';\nexport class A extends Base { f() { " + use + " } }\n"
                    found = Repository({"base.js": base + "export { Base };\n", "cart.js": text})
                    self.assertEqual([answer[1] for answer in found.answers("cart.js")], [problem])

    def test_members_of_members_that_commonjs_changes(self):
        for change in ("module.exports.a[key] = 1;\n", "Object.assign(module.exports.a, more);\n", "exports.a[key] = 1;\n",
                       "module.exports.a = f();\n", "module.exports.a.held = 1;\n"):
            for start in ("module.exports = { a: { list: 1 } };\n", "const all = { a: { list: 1 } };\nmodule.exports = all;\n"):
                for use in ("import all from './orders';\nall.a.held;\n", "const all = require('./orders');\nall.a.held;\n"):
                    with self.subTest(change=change, start=start, use=use):
                        found = Repository({"orders.js": start + change, "cart.js": use})
                        self.assertNotIn("has no 'held'", [problem for _, problem in found.answers("cart.js")])

    def test_type_with_the_name_of_a_constant(self):
        """`export type X = (typeof X)[keyof typeof X]` stands for the values in the constant X, not for X itself."""
        state = "export const State = { open: 'o' } as const;\n"
        both = state + "export type State = (typeof State)[keyof typeof State];\n"
        for source, text, problem in (
                (both, "function f(a: State) { a.held(); }\n", None), (both, "const a: State = b;\na.open;\n", None),
                (both, "State.held;\n", "has no 'held'"), (both, "State.open;\n", ""),
                (both, "function f(a: State) { a.held(); }\nState.held;\n", "has no 'held'"),
                (state, "function f(a: typeof State) { a.held(); }\n", "has no 'held'"),
                ("export class State { open() {} }\n", "function f(a: State) { a.held(); }\n", "has no 'held'"),
                ("export enum State { open }\n", "State.held;\n", "has no 'held'"),
                ("export enum State { open }\n", "function f(a: State) { a.held(); }\n", None)):
            with self.subTest(source=source, text=text):
                found = Repository({"state.ts": source, "cart.ts": "import { State } from './state';\n" + text})
                self.assertEqual([answer[1] for answer in found.answers("cart.ts")], [problem])

    def test_a_test_says_nothing_about_plain_javascript(self):
        for test in ("if (orders.held) f();\n", "orders.held?.();\n", "const { held = f } = orders;\n"):
            use = "import { orders } from './orders';\n" + test
            for path, text, problem in (("orders.ts", "export const orders = { list: 1 };\n", "has no 'held'"),
                                        ("orders.js", "export const orders = { list: 1 };\n", None),
                                        ("orders.js", "export const orders = { held: 1 };\n", "")):
                with self.subTest(test=test, path=path, text=text):
                    self.check({path: text}, use, (path, problem))

    def test_default_exports(self):
        self.each_way("import orders from './orders';\norders.member;\n", (
            ("orders.ts", "export default { list: 1 };\n"),
            ("orders.js", "const a = { list: 1 };\nexport default a;\n"),
            ("orders.ts", "export default class { static list() {} }\n"),
            ("orders.ts", "export default class A { static list() {} }\n"),
            ("orders.js", "class A { list() {} }\nexport default new A();\n"),
            ("orders.js", "module.exports = { list: 1 };\n"),
            ("orders.js", "class A { static list() {} }\nmodule.exports = A;\n"),
            ("orders.ts", "class A { static list() {} }\nexport = A;\n")))

    def test_whole_modules(self):
        use = "const orders = require('./orders');\norders.member;\n"
        self.each_way(use, (
            ("orders.js", "module.exports = { list: 1 };\n"),
            ("orders.js", "module.exports = {};\nmodule.exports.list = 1;\n"),
            ("orders.js", "class A {}\nA.list = 1;\nmodule.exports = A;\n")))
        for text in ("exports.list = 1;\n", "export const list = 1;\n", "module.exports = { ...a, list: 1 };\n",
                     "module.exports = f({ list: 1 });\n",
                     "if (a) module.exports = { list: 1 };\nelse module.exports = b;\n"):
            with self.subTest(text=text):
                found = Repository({"orders.js": text, "cart.js": use.replace("member", "held")})
                self.assertIsNone(found.answers("cart.js")[-1][1])

    def test_through_other_modules(self):
        defining = {"lib/all.ts": "export class Orders { list() {} }\nexport default Orders;\n"}
        for barrel in ("export { Orders } from './lib/all';\n", "export * from './lib/all';\n",
                       "export { default as Orders } from './lib/all';\n",
                       "import { Orders } from './lib/all';\nexport { Orders };\n",
                       "import All from './lib/all';\nexport { All as Orders };\n",
                       "export * from './missing';\nexport * from './lib/all';\n",
                       "const { Orders } = require('./lib/all');\nmodule.exports = { Orders };\n"):
            for member, problem in (("list", ""), ("held", "has no 'held'")):
                with self.subTest(barrel=barrel, member=member):
                    self.check({**defining, "orders.ts": barrel},
                               f"import {{ Orders }} from './orders';\nnew Orders().{member};\n",
                               ("lib/all.ts", problem))

    def test_members_of_bases(self):
        use = "import { Orders } from './orders';\nnew Orders().member;\n"
        self.each_way(use, (
            ("orders.ts", "class Base { list() {} }\nexport class Orders extends Base {}\n"),
            ("orders.ts",
             "class Base<T> { list() {} }\nexport class Orders extends Base<{ held: 1 }> implements A {}\n"),
            ("orders.ts", "interface A { a: 1 }\ninterface B { list: 1 }\nexport interface Orders extends A, B {}\n"),
            ("orders.ts", "interface A { a: 1 }\ninterface B { list: 1 }\nexport type Orders = A | B;\n"),
            ("orders.ts", "interface A { list: 1 }\nexport type Orders = A;\n")))
        child = "import { Base } from './base';\nexport class Orders extends Base {}\n"
        for base, member, wanted in (("export class Base { list() {} }\n", "list", ("base.ts", "")),
                                     ("export class Base { list() {} }\n", "held", ("orders.ts", "has no 'held'")),
                                     ("export class Base extends Missing {}\n", "held", ("orders.ts", None)),
                                     ("export const Base = mixin(A);\n", "held", ("orders.ts", None)),
                                     ("export class Other {}\n", "held", ("orders.ts", None)),
                                     (None, "held", ("orders.ts", None))):
            with self.subTest(base=base, member=member):
                self.check({"orders.ts": child, "base.ts": base}, use.replace("member", member), wanted)

    def test_what_is_not_known(self):
        use = "import { orders } from './orders';\norders.held;\n"
        for text, path in (
                (None, "orders.ts"), ("export const other = {};\n", "orders.ts"),
                ("export const orders = { ...a };\n", "orders.ts"),
                ("export function orders() {}\n", "orders.ts"), ("export const orders = make();\n", "orders.ts"),
                ("export let orders;\n", "orders.ts"), ("export const { orders } = make();\n", "orders.ts"),
                ("export const orders = { list: 1 };\norders[key] = 1;\n", "orders.ts"),
                ("export * as orders from './b';\n", "orders.ts"),
                ("export { orders } from 'package';\n", "orders.ts"), ("export const orders = {;\n", "orders.ts"),
                ("export const orders = {};\nexport { a as orders };\n", "orders.ts"),
                ("import { a as orders } from './b';\nexport { orders };\n", "orders.ts"),
                ("import { orders } from './b';\nexport { orders };\nexport class A { orders = {}; }\n", "orders.ts"),
                ("export namespace orders { export const list = 1; }\n", "orders.ts")):
            with self.subTest(text=text):
                self.check({"orders.ts": text}, use, (path, None))
        self.check({}, use, (None, None))
        late = "export const orders = make({ list: 1 });\nfunction f(a) { a.held = 1; }\n"
        self.check({"orders.js": late}, use, ("orders.js", None))
        self.check({"orders.js": "export const orders = { list: 1 };\nfunction f(a) { a[0].held = 1; }\n"}, use,
                   ("orders.js", None))

    def test_modules_and_bases_that_refer_to_each_other(self):
        use = "import { Orders } from './orders';\nnew Orders().held;\n"
        self.check({"orders.ts": "export * from './b';\n", "b.ts": "export * from './orders';\n"}, use,
                   ("orders.ts", None))
        self.check({"orders.ts": "export { Orders } from './b';\n", "b.ts": "export { Orders } from './orders';\n"},
                   use, ("orders.ts", None))
        self.check({"orders.ts": "export class Orders extends A {}\nclass A extends Orders {}\n"}, use,
                   ("orders.ts", "has no 'held'"))
        self.check({"orders.ts": "import { A } from './b';\nexport class Orders extends A {}\n",
                    "b.ts": "import { Orders } from './orders';\nexport class A extends Orders {}\n"}, use,
                   ("orders.ts", "has no 'held'"))
        far = {f"m{i}.ts": f"export * from './m{i + 1}';\n" for i in range(3000)}
        self.check({**far, "orders.ts": "export * from './m0';\n", "m3000.ts": "export class Orders {}\n"}, use,
                   ("orders.ts", None))
        later = {f"m{i}.ts": "".join(f"export * from './m{j}';\n" for j in range(i + 1, 300)) for i in range(300)}
        use_many = "import * as all from './m0';\n" + "".join(f"new all.Orders{i}().held;\n" for i in range(300))
        found, begin = Repository({**later, "cart.ts": use_many}), time.process_time()
        self.assertEqual(set(found.answers("cart.ts")), {("m0.ts", None)})
        self.assertLess(time.process_time() - begin, 3)
        deep = "".join(f"class A{i} extends A{i + 1} {{}}\n" for i in range(3000)) + "class A3000 {}\n"
        self.check({"orders.ts": deep + "export class Orders extends A0 {}\n"}, use, ("orders.ts", None))


class CallTests(MemberCase):
    """The number of arguments in calls from one TypeScript module to another."""

    def problems(self, files, importer="cart.ts"):
        return [problem for _, problem in Repository(files).answers(importer, called=True)]

    def call(self, source, text, *expected, path="orders.ts", importer="cart.ts"):
        text = "import { f, C, o } from './orders';\n" + text + "\n"
        self.assertEqual(self.problems({path: source, importer: text}, importer), list(expected))

    def test_parameters(self):
        one, two, needs = "takes 1 argument, not 2", "takes 2 arguments, not 3", "needs 2 arguments, not 1"
        self.each((
            ("a: number, b: number", "1, 2", ""), ("a: number, b: number", "1, 2, 3", two), ("a: number, b: number", "1", needs),
            ("a, b", "1, 2,", ""), ("a: number, b: number,", "1, 2, 3", two), ("", "", ""), ("", "1", "takes 0 arguments, not 1"),
            ("a: number, b?: number", "1", ""), ("a: number, b?: number", "", "needs 1 argument, not 0"),
            ("a: number, b?: number", "1, 2, 3", two), ("a: number, b = 2", "1", ""), ("a = 1, b: number", "1", needs),
            ("a: number, b: number | undefined", "1", needs), ("a: number, b: any", "1", needs),
            ("a: number, ...b: number[]", "1, 2, 3", ""), ("a: number, ...b: number[]", "", "needs 1 argument, not 0"),
            ("this: Window, a: number", "1", ""), ("this: Window, a: number", "1, 2", one),
            ("{ a, b }: A, [c, d]: B", "1, 2", ""), ("{ a, b }: A, [c, d]: B", "1, 2, 3", two), ("{ a, b }: A = {}", "", ""),
            ("a: Map<string, A<B>>, b: (c: A, d: B) => void", "1, 2", ""), ("a: Map<string, A>, b: () => void", "1", needs),
            ("a: { b: 1; c: 2 }, b: new () => A", "1, 2", ""), ("a: (b: A) => void = (b, c) => d, b = new Map<A, B>()", "", ""),
            ("a: void", "", ""), ("a: number, b: string | void", "1", ""), ("a: number, b: void | (() => void)", "1", ""),
            ("a: Promise<void>", "", "needs 1 argument, not 0"), ("a: void, b: number", "1", needs),
            ("a, b", "c < d, e > g", ""), ("a, b", "c < d && e, g", ""), ("a", "new Map<A, B>()", ""), ("a", "b as Map<A, B>",
            ""),
            ("a", "<A>b", ""), ("a", "{ b, c }", ""), ("a", "[b, c]", ""), ("a", "(b, c) => d", ""), ("a, b", "`${c}, d`, 2", ""),
            ("a", "b ? c : d", ""), ("a", "function (b, c) {}", ""), ("a, b", "'b, c'", needs), ("a", "g(1, 2), 3", one),
        ), lambda parameters, given, expected: self.call(f"export function f({parameters}) {{}}\n", f"f({given});", expected))

    def test_parameters_whose_number_depends_on_types(self):
        self.each((
            ("f<T>(a: T)", "", ""), ("f<T>(a: T)", "1, 2", "takes 1 argument, not 2"), ("f<T>(a: number, b: Maybe<T>)", "1", ""),
            ("f<const T>(a: T)", "", ""), ("f<T>(a: T[], b: () => T)", "1", "needs 2 arguments, not 1"),
            ("f<T>(a: T, b: number)", "1", "needs 2 arguments, not 1"), ("f<A extends any[]>(...a: A)", "1, 2, 3", ""),
            ("f(a: A extends B ? void : C)", "", ""), ("f(a: A<B extends C ? D : E, F>)", "1, 2, 3", None),
        ), lambda head, given, expected: self.call(f"export function {head} {{}}\n", f"f({given});", expected))

    def test_functions(self):
        one = "takes 1 argument, not 2"
        self.each((
            "export async function f(a: A): Promise<B> {}\n", "export function* f(a: A) {}\n",
            "export declare function f(a: A): B\n",
            "export function f(a: A): a is B { return true }\n", "export const f = (a: A) => a;\n",
            "function g(a) {}\nexport { g as f };\n",
            "export const f = async (a: A): Promise<B> => {};\n", "export const f = <T,>(a: T): T => a, g = 1;\n",
            "export const f = function (a: A) {};\n", "export const f = function g(a: A) {}\n",
            "function g(a) {}\nexport const f = g;\n",
            "export function f(a: A) {}\nfunction g(f) { const a = { f(a, b) {} }; }\n", "export let f = (a: A) => a;\n",
        ), lambda source: self.call(source, "f(1);\nf(1, 2);\nf?.(1, 2);\nf<A, B>(1, 2);", "", one))
        for source in ("export default function f(a: A) {}\n", "export default (a: A) => a;\n",
        "export default function (a) {}\n",
                       "function f(a) {}\nexport default f;\n"):
            with self.subTest(source=source):
                self.assertEqual(self.problems({"orders.ts": source, "cart.ts": "import f from './orders';\nf(1, 2);\n"}), [one])
        source = "export function f(a: A) {}\n"
        for text in ("import * as o from './orders';\no.f(1, 2);\n", "import { f as g } from './orders';\ng(1, 2);\n",
                     "import o = require('./orders');\no.f(1, 2);\n", "import { f } from './index';\nf(1, 2);\n",
                     "import { g } from './index';\ng(1, 2);\n"):
            with self.subTest(text=text):
                self.assertEqual(self.problems({"orders.ts": source, "cart.ts": text, "index.ts":
                                                "export * from './orders';\nexport { f as g } from './orders';\n"}), [one])

    def test_functions_that_are_not_known(self):
        self.each((
            "export const f: Handler = (a) => a;\n", "export const f = memo((a) => a);\n", "export const f = a => a;\n",
            "export const f = b ? (a) => a : g;\n", "export const f = ((a) => a) as Handler;\n", "export const f = g.h;\n",
            "export const f = function (a) {}.bind(b);\n", "export function f(a) { return arguments.length; }\n",
            "export function f(a) {}\nexport namespace f { export const b = 1; }\n", "export declare const f: (a: A) => void;\n",
            "export class f { constructor(a) {} }\n", "export const { f } = g;\n", "export { f } from './missing';\n",
            "export * from './missing';\n", "export interface f { (a: A): void }\n", "export function f(a: A<B {}\n",
            "const g = 1;\n",
        ), lambda source: self.call(source, "f(1, 2);", None))
        source = "export function f(a) {}\n"
        self.call(source, "f(1, 2);", None, path="orders.js")
        self.call(source, "f(1, 2);", importer="cart.js")
        self.call(source, "new f(1, 2);", None)

    def test_overloads(self):
        source = ("export function f(a: A): void%s\nexport function f(a: A, b: B, c: C): void%s\n"
                  "export function f(a: A, b?: B, c?: C, d?: D) {}\n")
        for end in (";", ""):
            self.each((("1", ""), ("1, 2, 3", ""), ("1, 2", "needs 3 arguments, not 2"), ("1, 2, 3, 4",
            "takes 3 arguments, not 4")),
                      lambda given, expected: self.call(source % (end, end), f"f({given});", expected))
            self.call(f"export declare function f(a: A): void{end}\nexport declare function f(a: A, b: B): void{end}\n"
                      "export declare class D { e(): void }\n", "f(1, 2);", "")

    def test_constructors(self):
        none, one = "takes 0 arguments, not 1", "takes 1 argument, not 2"
        self.each((
            ("class C { constructor(a: A) {} }", "new C(1);", ""), ("class C { constructor(a: A) {} }", "new C(1, 2);", one),
            ("class C { constructor(private readonly a: A, b?: B) {} }", "new C(1);", ""),
            ("class C { constructor(private readonly a: A, b: B) {} }", "new C(1);", "needs 2 arguments, not 1"),
            ("class C { constructor(a: A) {} }", "new C;", "needs 1 argument, not 0"), ("class C { a = 1; }", "new C;", ""),
            ("class C { a = 1; }", "new C(1);", none), ("class C<T> { constructor(a: T) {} }", "new C<void>();", ""),
            ("class C { constructor(a: A); constructor(a: A, b: B, c?: C) {} }", "new C(1, 2);", one),
            ("class C { constructor(a: A) {} }", "class D extends C { constructor() { super(1, 2); } }", one),
            ("class C { constructor(a: A) {} }", "class D extends C { constructor() { super(1); } }", ""),
            ("class C { constructor(a: A) {} }", "function g(c = new C(1, 2)) {}", one),
            ("class C extends B {}", "new C(1, 2);", None), ("class C extends mixin(B) {}", "new C(1, 2);", None),
            ("class C extends B { constructor(a: A) { super(); } }", "new C(1, 2);", one), ("class C { constructor(a) {} }",
            "C(1, 2);", None),
            ("const C = class { constructor(a: A) {} }", "new C(1, 2);", one), ("interface C { a: A }", "new C(1, 2);", None),
            ("class C { constructor(@b() a: A) {} }", "new C(1, 2);", None),
        ), lambda source, text, expected: self.call(f"export {source}\n", text, expected))
        self.call("class B { constructor(a) {} }\nexport class C extends B {}\n", "new C(1, 2);", one)
        self.call("@b()\nexport class C { constructor(a) {} }\n", "new C(1, 2);", None)
        self.call("@b.d<A>({ c: 1 }) export abstract class C { constructor(a) {} }\n", "new C(1, 2);", None)
        files = {"base.ts": "export class B { constructor(a) {} }\n", "cart.ts": "import { C } from './orders';\nnew C(1, 2);\n"}
        source = "import { B } from './base';\nexport class C extends B {}\n"
        self.assertEqual(self.problems({**files, "orders.ts": source}), [one])

    def test_methods(self):
        one, new = "takes 1 argument, not 2", "export class C { constructor(a) {} cancel(b) {} }\n"
        for text in ("new C(1)\n.cancel(1, 2);", "const c = new C(1);\nc.cancel(1, 2);",
        "const c = new C(1);\nc?.cancel!(1, 2);"):
            self.call(new, text, "", one)
        self.each((
            ("cancel(a: A) {}", "function g(c: C) { c.cancel(1); }", ""), ("cancel(a) {}",
            "function g(c: C) { c.cancel(1, 2); }", one),
            ("cancel(a) {}", "class D { constructor(private c: C) {} g() { this.c.cancel(1, 2); } }", one),
            ("cancel(a) {}", "class D extends C { g() { this.cancel(1, 2); super.cancel(1); } }", "", one),
            ("static cancel(a) {}", "C.cancel(1, 2);", one), ("cancel = (a: A) => a;", "C.cancel(1, 2);", one),
            ("async cancel<T>(a: number): Promise<T> {}", "C.cancel<A, B>(1, 2);", one),
            ("cancel(a): void\ncancel(a, b, c): void\ncancel(a, b?, c?, d?) {}", "C.cancel(1, 2);", "needs 3 arguments, not 2"),
            ("static cancel(a): void; static cancel(a) {} cancel(a, b) {}", "C.cancel(1, 2);", ""),
            ("abstract cancel(a: A): void", "C.cancel(1, 2);", one), ("get cancel() { return g; }", "C.cancel(1, 2);", None),
            ("cancel: Handler = (a) => a;", "C.cancel(1, 2);", None), ("cancel = g((a) => a);", "C.cancel(1, 2);", None),
            ("@b() cancel(a) {}", "C.cancel(1, 2);", None), ("@b()\n  cancel(a) {}", "C.cancel(1, 2);", None),
            ("@b()\n  a: A;\n  cancel(a) {}", "C.cancel(1, 2);", one), ("list() {}", "C.cancel(1, 2);", None),
            ("cancel: (a: A) => void = g;", "C.cancel(1, 2);", one), ("cancel?(a: A): void", "C.cancel(1, 2);", None),
            ("cancel: ((a: A) => void) | B;", "C.cancel(1, 2);", None), ("['cancel'](a) {}", "C.cancel(1, 2);", one),
            ("cancel(a = arguments[1]) {}", "C.cancel(1, 2);", None),
            ("cancel(a) { f(arguments); }", "C.cancel(1, 2);", None), ("cancel(a) {} list() { f(arguments); }",
            "C.cancel(1, 2);", one),
        ), lambda body, text, *expected: self.call(f"export class C {{\n  {body}\n}}\n", text, *expected))

    def test_methods_of_objects(self):
        one = "takes 1 argument, not 2"
        self.each((
            ("{ cancel(a: A) {} }", one), ("{ cancel: (a: A) => a }", one), ("{ cancel: async function (a) {} }", one),
            ("{ async cancel(a) {}, list: 1 } as const", one), ("Object.freeze({ cancel: (a) => a })", one),
            ("{ cancel }", None), ("{ cancel: g }", None), ("{ cancel: g((a) => a) }", None),
            ("{ get cancel() { return g; } }", None),
            ("{ cancel: (a) => a, ...more }", None), ("{ cancel: (a) => a } as Table", None),
            ("{ cancel: ((a) => a) as Handler }", None),
        ), lambda value, expected: self.call(f"export const o = {value};\n", "o.cancel(1, 2);", expected))
        self.call("export const o: Table = { cancel: (a) => a };\n", "o.cancel(1, 2);", None)
        self.call("export const o = { a: { cancel(a) {} } };\n", "o.a.cancel(1, 2);", one)
        for kind in ("interface C {", "type C = {"):
            self.call(f"export {kind} cancel(a: A): void }}\n", "function g(c: C) { c.cancel(1, 2); }", None)

    def test_calls_that_say_nothing(self):
        one = "takes 1 argument, not 2"
        self.each((
            "f(...a);", "f(1, ...a);", "f(a < b, c >= d);", "// @ts-ignore\nf(1, 2);",
            "f(\n  1,\n  // @ts-expect-error\n  2,\n);",
            "// @ts-nocheck\nf(1, 2);", "expectError(f(1, 2));", "expectTypeOf(f(1, 2)).toBeNumber();", "@f(1, 2) class D {}",
            "const a = { f(b, c) {} };", "class D { f(a, b) {} }", "class D { f(a, b): void; }",
            "interface D { f(a: A, b: B): void; g: 1 }",
            "type D = { f(a: A, b: B): void };", "declare class D { f() }",
            "function g(f) { f(1, 2); }", "function g() { function f(a, b) {} f(1, 2); }", "(f as any)(1, 2);",
            "f.call(1, 2);", "f`a`;",
            "jest.mock('./orders', g);\nf(1, 2);", "g(f);", "type D = { f?(a: A, b: B): void, h: 1 };",
            "expectError<A>(f(1, 2));", "expectError(g(h, () => f(1, 2)));",
        ), lambda text: self.call("export function f(a: A) {}\n", text))
        self.each(("a ? f(1, 2) : b;", "if (f(1, 2)) {}", "return f(1, 2)", "g(f(1, 2), (a, b) => a);", "const a = <A>f(1, 2);",
                   "case f(1, 2): b();", "a\n  ? f(1, 2)\n  : b;", "const a = { b: f(1, 2) };", "class D { a = f(1, 2); }"),
                  lambda text: self.call("export function f(a: A) {}\n", text, one))
        # What require() gives has the type `any`, unless it stands in an import.
        source = {"orders.ts": "export function f(a: A) {}\n"}
        for start, expected in (("const { f } = require('./orders');\n", []),
        ("const { f } = await import('./orders');\n", [one])):
            self.assertEqual(self.problems({**source, "cart.ts": start + "f(1, 2);\n"}), expected)
        found = members("import { f } from './orders';\ntry { f(1); } catch {}\n", "cart.ts").uses
        self.assertEqual([(use.what, use.optional) for use in found], [("calls 'f'", True)])

    def test_narrowed_signatures(self):
        self.each((
            ("function f(a, b?)", "function f(a)", {"f"}), ("function f(a)", "function f(a, b)", {"f"}),
            ("function f(a)", "function f(a, b?)", set()), ("function f(a, b)", "function f(...a)", set()),
            ("function f(...a)", "function f(a?, b?)", {"f"}), ("function f(a)", "const f: A = (a, b) =>", set()),
            ("function f(a, b)", "const f = (a) =>", {"f"}), ("class C { constructor(a) {} }",
            "class C { constructor(a, b) {} }", {"C"}),
            ("class C {}", "class C { constructor(a) {} }", {"C"}),
            ("class C { constructor(a?) {} }", "class C {}", {"C", "constructor"}),
            ("class C { cancel(a) {} }", "class C { cancel(a, b) {} }", {"cancel"}),
            ("class C { cancel(a) {} }", "class C { cancel(a, b?) {} }", set()),
        ), lambda before, after, names: self.assertEqual(jsmembers.lost(*[
            members(f"export {text}{'' if text[:5] == 'class' else ' {}'}\n") for text in (before, after)]), names))
        before, after = members("function g(a) {}\nexport { g as f };\n"), members("export function f(a, b) {}\n")
        self.assertEqual(jsmembers.lost(before, after), {"g", "f"})


class LostTests(MemberCase):
    def test_members_that_are_gone(self):
        self.each((
            ("export const a = { list: 1, cancel: 2 };\n", "export const a = { list: 1 };\n", {"cancel"}),
            ("export const a = { b: { cancel: 2 } };\n", "export const a = { b: {} };\n", {"cancel"}),
            ("export enum A { Open, Held }\n", "export enum A { Open }\n", {"Held"}),
            ("export class A { list() {} cancel() {} }\n", "export class A { list() {} stop() {} }\n", {"cancel"}),
            ("class A { cancel() {} }\nexport const a = new A();\n", "class A {}\nexport const a = new A();\n",
             {"cancel"}),
            ("class A { cancel() {} }\nexport { A as B };\n", "class C {}\nexport { C as B };\n", {"cancel"}),
            ("export default { cancel: 1 };\n", "export default {};\n", {"cancel"}),
            ("export const a = { list: 1 };\n", "export const a = { list: 1, cancel: 2 };\n", set()),
            ("export const a = { cancel: 1 };\n", "export const a = { ...b };\n", set()),
            ("export const a = { ...b, cancel: 1 };\n", "export const a = { list: 1 };\n", set()),
            ("export const a = { cancel: 1 };\n", "export const b = { list: 1 };\n", set()),
            ("export const a = { cancel: 1 };\n", "export const a = {;\n", set()), ("", "", set()),
        ), lambda before, after, gone: self.assertEqual(jsmembers.lost(members(before), members(after)), gone))


class HostileTests(MemberCase):
    def test_text_that_is_broken(self):
        self.each((
            "", "{", "}", "((((", "]]]]", "(]", "class", "class A", "class A extends", "class A {", "class {}",
            "class A { a", "enum A { B", "enum", "interface A extends {}", "type", "type A", "type A =", "type A = |",
            "import", "import {", "import { a", "import { a } from", "import * as", "import a,", "export", "export {",
            "export { a as", "export * from", "export * as", "export default", "export =", "const", "const {",
            "const { a", "const a", "const a =", "const a:", "const a: =", "const a = new", "const a = new A(",
            "const a = class", "let [", "let [,,,] = a", "function", "function (", "function f(", "function f({", "=",
            "= =", "=>", "a =>", "=> a", "(a) =>", "@", "@a", "@a.", "@a(", "@@@", "a.", "a.b.", "this", "this.",
            "this.a =", "module.exports", "module.exports =", "module.exports = {", "exports.", "exports.a",
            "exports.a =", "require(", "const a = require('b'", "x = <", "<<<<", ">>>>", "a < b > c < d >",
            "Object.assign(", "Object.freeze(", "const a = Object.freeze", "const a = Object.freeze()", "for (const",
            "for (const a of", "in", "a in", "'a' in", "'a'", "export { default }", "export { default } from 'a'",
            "export default class", "export default new", "const a: A<B = { c: 1 }",
            "class A<T extends { b: 1 } { c() {} }", "\0", "a\0b", "`", "`${", "`${a", "`${`${", "/", "/a", "/* a",
            "\\", "#", "#a", "...", "{ ... }", "const { ...", "new", "new new new a", "new (", "!", "a!", "a!.b",
        ), self.check_text)

    def check_text(self, text):
        for path in ("a.js", "a.ts", "a.jsx", "a.tsx"):
            for source in (text, "import { a, A } from './b';\n" + text,
                           text + "\nexport const b = new A();\nb.c();\n"):
                found = Repository({path: source, "b.ts": source})
                self.assertIsInstance(found.members[path], jsmembers.Members)
                found.answers(path)
                jsmembers.lost(found.members[path], found.members["b.ts"])

    def test_cost_grows_with_the_text(self):
        many, start = range(2000), "import { a, A } from './b';\n"
        sources = {
            "classes": "".join(f"export class C{i} extends C{i + 1} {{ m{i}() {{ this.x{i} = a.b; }} }}\n"
                               for i in many),
            "one class": "class C {\n" + "".join(f"  m{i} = (a: A) => this.m{i + 1}(a.b{i});\n" for i in many) + "}\n",
            "one object": "const o = {\n" + "".join(f"  m{i}: {{ a: [a.b{i}] }},\n" for i in many) + "};\n",
            "one name": "const o = new A();\n" + "o.b(a.c);\nif (o.d) o.d();\n" * 2000,
            "one line": "const o = new A();" + "o.b(a.c);" * 2000,
            "no semicolons": "const o = new A()\n" + "o.b(a.c)\n" * 2000,
            "arguments": "f(" + "a.b, " * 10000 + ")\n",
            "operators": "const c = " + "a.b + " * 10000 + "1;\n" + "a = " * 10000 + "1;\n",
            "marks": "c = a" + " ! ? | & < * = " * 4000 + "\n",
            "angles": "const c = " + "a < " * 10000 + "a;\n" + "b < c > " * 5000 + "\n",
            "decorators": "@a.b.c(1) " * 5000 + "class C { " + "@a.b(1) @a " * 5000 + "c() {} }\n",
            "declarators": "const " + ", ".join(f"v{i}: A = new A()" for i in many) + ";\n",
            "assignments": "var " + "".join(f"C{i} = class {{ f() {{ this.a{i} = 1; }} }}, " for i in many) + "b;\n",
            "pattern": "const { " + "".join(f"k{i}: {{ l{i} = 1 }}, " for i in many) + " } = a;\n",
            "parameters": "function f(" + "".join(f"p{i}: A, " for i in many) + ") {}\n",
            "union": "type T = " + " | ".join(f"{{ k{i}: A }}" for i in many) + ";\nclass C<" + "T, " * 4000 + "> {}\n",
            "exports": "module.exports = { " + "a, " * 5000 + "};\n" + "".join(
                f"exports.e{i} = {{ a: 1 }};\n" for i in many),
            "chain": "f(a)" + ".then(a)" * 5000 + ";\n" + "a" + ".b" * 10000 + ";\n" + "a?.b(" * 50 + ")" * 50 + "\n",
            "nested": "function f() { " * 60 + "a.b(); " * 4000 + "}" * 60 + "\n" + "[" * 60 + "a.b" + "]" * 60 + "\n",
            "stars": "".join(f"export * from './m{i}';\n" for i in many),
            "deep object": "const o = " + "{ a: " * 300 + "1" + " }" * 300 + ";\n" + "a.b.c.d.e.f.g.h.i.j.k();\n" * 1000,
            "subclasses": "class D extends A { " + "f() { this.g(); } " * 2000 + "}\n" + "class D extends A { h() {} }\n" * 1000,
            "same name": "class D extends A { " + "".join(f"m{i}() {{}} " for i in many) + "}\n" + (
                "class D extends D {}\n" * 4000),
            "groups": "(a.b)" + "(1)" * 5000 + ";\n" + "(a.b)((a.b)(1), " * 300 + "1" + ")" * 300 + ";\n",
            "calls": "a(" * 300 + ")" * 300 + ";\n" + "a(1, 2);\n// @ts-ignore\n" * 1500 + (
                "expectError(" * 300 + ")" * 300 + "\n"),
            "signatures": "export function f(" + "p, " * 5000 + ") {}\n" + "export function g(a: () => void): void;\n" * 3000,
            "overloads": "export class D { " + "m(a: T, b?: U): void; " * 3000 + "m(...a) {} }\n",
            "type arguments": "a(" + "b < c, " * 3000 + "d > (e));\n" + "a(" + "b<c>(d), " * 3000 + ");\n",
            "expectations": "expect(() => " * 300 + "a.b()" + ").toThrow()" * 300 + ";\n" + (
                "expect(() => a.b()).toThrow();\n" * 1000),
        }
        for name, source in sources.items():
            for path in ("c.ts", "c.js"):
                with self.subTest(name, path=path):
                    tokens = jsimports.read_tokens(path, start + source)
                    begin = time.process_time()
                    found = jsmembers.collect(path, tokens)
                    lookup = jsmembers.Lookup({path: found, "b.ts": found}.get, lambda importer, spec: "b.ts")
                    for use in found.uses:
                        lookup.answer(path, use)
                    jsmembers.lost(found, found)
                    self.assertLess(time.process_time() - begin, 3)

    def test_a_file_of_one_mebibyte(self):
        unit = ("export class C%d extends Base<A> {\n"
                "  constructor(private readonly a: A) { super(); this.b = new A(); }\n"
                "  async list({ id }: A, all = []): Promise<void> {\n"
                "    const found = all.filter((one) => one.id === id && one.open);\n"
                "    if (found.length > 1) { await this.a.cancel(found[0]); }\n    return o.list(`${id}-${o.name}`);\n"
                "  }\n}\n\n")
        text = "import { o, A, Base } from './b';\n" + "".join(unit % i for i in range((1 << 20) // len(unit)))
        tokens = jsimports.read_tokens("c.ts", text)
        begin = time.process_time()
        found = jsmembers.collect("c.ts", tokens)
        self.assertLess(time.process_time() - begin, 20)
        self.assertEqual({(use.owners[0][1], use.member) for use in found.uses if use.given is None},
                         {("o", "list"), ("A", "cancel"), ("A", "id")})


if __name__ == "__main__":
    unittest.main()
