"""What jsrefs reads from scripts: computed imports, files loaded by path, and files named in tool configuration."""
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jsimports  # noqa: E402
import jsrefs  # noqa: E402
import needs  # noqa: E402


PATH = "const path = require('path');\n"
FS = "const fs = require('fs');\n" + PATH
OUT = FS + "const OUT = path.join(__dirname, 'out.json');\n"
CHILD = "const { exec, execSync, execFile, spawn, fork } = require('child_process');\n" + PATH


class ReaderTests(unittest.TestCase):
    def collect(self, source, path="src/main.js"):
        return jsrefs.collect(path, jsimports.read_tokens(path, source))

    def specs(self, source, path="src/main.js"):
        """Specifiers of the computed imports, and a "?" for each import that remains unknown."""
        found = self.collect(source, path)
        return sorted(ref.spec for ref in found.refs) + ["?"] * found.dynamic

    def files(self, source, path="src/main.js"):
        """The first path of each file, as "a.sql?" when it is optional and "a.sql~" when it is not certain."""
        return sorted(file.paths[0] + "?" * file.optional + "~" * (not file.certain)
                      for file in self.collect(source, path).files)

    def quiet(self, source, path="src/main.js"):
        found = self.collect(source, path)
        self.assertEqual((found.refs, found.files, found.patterns), ((), (), ()), source)


class ValueTests(ReaderTests):
    def check(self, cases, before="", path="src/main.js"):
        for expression, *expected in cases:
            with self.subTest(expression=expression):
                self.assertEqual(self.specs(f"{PATH}{before}\nrequire({expression});\n", path), expected)

    def test_texts(self):
        self.check([
            ("'./a' + '.js'", "./a.js"), ("('./a')", "./a"), ("('./' + ('a' + 'b'))", "./ab"),
            ("`./a` + `/b`", "./a/b"),
            ("`./${'a'}/${`b`}.js`", "./a/b.js"), ("String('./a')", "./a"), ("'pkg-' + 'name'", "pkg-name"),
            ("'./a' + 1 + 2", "./a12"), ("`./a${1}`", "./a1")])

    def test_conditions(self):
        self.check([
            ("flag ? './a' : './b'", "./a", "./b"), ("one ? './a' : two ? './b' : './c'", "./a", "./b", "./c"),
            ("one ? two ? './a' : './b' : './c'", "./a", "./b", "./c"),
            ("`./${flag ? 'a' : 'b'}.js`", "./a.js", "./b.js"),
            ("name || './a'", "./a", "?"), ("name ?? './a'", "./a", "?"), ("name && './a'", "./a"),
            ("a || b ? './a' : './b'", "./a", "./b")])

    def test_type_assertions(self):
        self.check([
            ("'./a' as string", "./a"), ("('./a' as const)", "./a"), ("NAME!", "./n"),
            ("`./x/${NAME as string}`", "./x/./n"),
            ("('./a' satisfies string)", "./a"), ("'./a' as string + '.js'", "./a.js")],
            "const NAME: string = './n';", "src/main.ts")

    def test_places(self):
        self.check([
            ("path.join(__dirname, 'a')", "./a"), ("path.join(__dirname, '..', 'a.js')", "../a.js"),
            ("path.join(__dirname, './x', '../y')", "./y"), ("path.resolve(__dirname, 'a')", "./a"),
            ("path.resolve('x', __dirname, 'a')", "./a"), ("path.posix.join(__dirname, 'a')", "./a"),
            ("path.join(path.dirname(__filename), 'a')", "./a"), ("path.normalize(__dirname + '/b/../a')", "./a"),
            ("__dirname + '/a'", "./a"), ("__dirname + path.sep + 'a'", "./a"), ("`${__dirname}/a.js`", "./a.js"),
            ("path.join(__dirname)", "."), ("path.join(__dirname, '..')", "..")])

    def test_module_places(self):
        before = ("import { dirname, join as j } from 'node:path';\n"
                  "import { fileURLToPath, pathToFileURL } from 'url';\n"
                  "const here = dirname(fileURLToPath(import.meta.url));\n")
        for expression in (
                "j(here, 'a.js')", "j(import.meta.dirname, 'a.js')", "j(dirname(import.meta.filename), 'a.js')",
                "new URL('./a.js', import.meta.url).href", "new URL('a.js', import.meta.url)",
                "new URL('./a.js?v=1', import.meta.url).pathname", "new URL('./a.js', import.meta.url).toString()",
                "pathToFileURL(j(here, 'a.js')).href", "fileURLToPath(new URL('a.js', import.meta.url))",
                "j(fileURLToPath(new URL('.', import.meta.url)), 'a.js')"):
            with self.subTest(expression=expression):
                self.assertEqual(self.specs(f"{before}await import({expression});\n", "src/main.mjs"), ["./a.js"])

    def test_own_dirname_constant(self):
        source = ("import path from 'path';\nimport { fileURLToPath } from 'url';\n"
                  "const __filename = fileURLToPath(import.meta.url);\nconst __dirname = path.dirname(__filename);\n"
                  "await import(path.join(__dirname, 'a.js'));\n")
        self.assertEqual(self.specs(source), ["./a.js"])

    def test_functions_taken_from_a_module(self):
        for before in (
                "const { join } = require('path');", "const { join } = require('node:path').posix;",
                "const join = require('path').join;", "const p = require('path'), { join } = p;",
                "import { join } from 'path';", "import * as p from 'path';\nconst join = p.join;",
                "import p from 'path';\nconst { join } = p;", "import p = require('path');\nconst { join } = p;",
                "import { posix as p } from 'path';\nconst join = p.join;", "const { join } = await import('path');"):
            with self.subTest(before=before):
                self.assertEqual(self.specs(before + "\nrequire(join(__dirname, 'a'));", "src/main.ts"), ["./a"])
        self.assertEqual(self.specs("require(require('path').join(__dirname, 'a'));"), ["./a"])

    def test_local_functions_with_known_names(self):
        for before in (
                "function join(a, b) { return b + a; }", "const join = (a, b) => b + a;", "let join = other.join;",
                "import { join } from './paths';", "import { join } from 'lodash';",
                "const { join } = require('./paths');"):
            with self.subTest(before=before):
                self.assertEqual(self.specs(before + "\nrequire(join(__dirname, 'a'));"), ["?"])
        for source in ("const path = new Router();\nrequire(path.join(__dirname, 'a'));",
                       PATH + "function f(path) { return require(path.join(__dirname, 'a')); }",
                       PATH + "function f(__dirname) { return require(path.join(__dirname, 'a')); }"):
            with self.subTest(source=source):
                self.assertEqual(self.specs(source), ["?"])

    def test_tables(self):
        before = ("const T = { a: './a', 'b': './b', 3: './c' };\nconst DEEP = { one: { two: './x' } };\n"
                  "const L = Object.freeze(['./p', './q']);\nconst MIXED = { a: './a', ...rest };\n")
        self.check([
            ("T[key]", "./a", "./b", "./c"), ("T.a", "./a"), ("T['b']", "./b"), ("T[3]", "./c"), ("T.missing", "?"),
            ("DEEP.one.two", "./x"), ("DEEP[one].two", "./x"), ("L[0]", "./p"), ("L[i]", "./p", "./q"),
            ("MIXED[key]", "./a", "?"), ("MIXED.a", "./a", "?"), ("({ a: './a' })[key]", "./a")], before)

    def test_unknown_expressions(self):
        self.check([(expression, "?") for expression in (
            "name", "process.env.FILE", "'./a'.concat('b')", "'./a\\x62' + ''", "helper('./a')", "['./a'][0].trim()",
            "'./a' - 'b'", "-'./a'", "!'./a'", "typeof './a'", "'./a' in b", "a = './a'", "await './a'",
            "1 + 2 + './a'",
            "'./a' + 1.5", "() => './a'", "() => flag ? './a' : './b'", "'' + ''", "class {}", "{ a: './a' }",
            "['./a']", "tag`./a`", "`./a\\n${1}`",
            "path.resolve('a')", "path.join(process.cwd(), 'a')", "path.win32.join(__dirname, 'a')",
            "path.join(...parts)",
            "path.relative(__dirname, 'a')", "path.extname('./a.js')", "path.join(__dirname, '../../../outside')",
            "new URL('./a', base)", "new URL('https://example.com/a.js')", "new URL('/a.js', import.meta.url)",
            "URL('./a', import.meta.url)", "new Path('./a')", "'file://' + __dirname + '/a'")])

    def test_limits(self):
        many = ", ".join(f"'./n{number}'" for number in range(100))
        found = self.collect(f"for (const name of [{many}]) require(name);")
        self.assertEqual((len(found.refs), found.dynamic), (64, 1))
        self.assertEqual(self.specs(f"require('./{'a' * 2000}' + '.js');"), ["?"])


class ScopeTests(ReaderTests):
    def check(self, *cases):
        for source, *expected in cases:
            with self.subTest(source=source):
                self.assertEqual(self.specs(source, "src/main.ts"), expected)

    def test_loops_over_a_list(self):
        for loop in (
                "for (const n of LIST) { require(`./${n}`); }", "for (const n of LIST) require('./' + n);",
                "for await (const n of LIST) { require('./' + n); }", "LIST.forEach(n => require('./' + n));",
                "LIST.map((n) => require('./' + n));", "LIST?.some((n) => require('./' + n));",
                "LIST.map(async (n, i) => { await require('./' + n); });",
                "LIST.forEach(function (n) { require('./' + n); });",
                "LIST.flatMap(async function load(n) { return require('./' + n); });",
                "await Promise.all(LIST.map(async (n: string) => require('./' + n)));",
                "const all = LIST.filter((n): n is Name => !!require('./' + n));"):
            for made in (
                    "['a', 'b']", "['a', 'b'] as const", "Object.freeze(['a', 'b'])", "['a', ...['b']]",
                    "(['a', 'b'])"):
                with self.subTest(loop=loop, made=made):
                    self.assertEqual(self.specs(f"const LIST = {made};\n{loop}\n", "src/main.ts"), ["./a", "./b"])

    def test_parts_of_elements(self):
        self.check(
            ("for (const [n, i] of [['a', 1], ['b', 2]]) require('./' + n);", "./a", "./b"),
            ("for (const { n } of [{ n: 'a' }, { n: 'b' }]) require('./' + n);", "./a", "./b"),
            ("[{ n: 'a' }, { n: 'b' }].map((item) => require('./' + item.n));", "./a", "./b"),
            ("[{ n: 'a' }, { n: 'b' }].map(({ n: name }) => require('./' + name));", "./a", "./b"))

    def test_loops_over_an_object(self):
        before = "const TABLE = { a: './x', 'b': './y' };\n"
        self.check(
            (before + "Object.keys(TABLE).map((n) => require('./' + n));", "./a", "./b"),
            (before + "for (const n of Object.values(TABLE)) require(n);", "./x", "./y"),
            (before + "for (const [key, file] of Object.entries(TABLE)) require(file);", "./x", "./y"),
            (before + "for (const [key, file] of Object.entries(TABLE)) require('./' + key);", "./a", "./b"),
            (before + "for (const key in TABLE) require(key);", "?"),
            ("for (const n of Object.keys({ ...TABLE })) require('./' + n);", "?"),
            ("for (const n of Object.keys({ [x]: 1 })) require('./' + n);", "?"))

    def test_lists_that_are_not_known(self):
        for source in (
                "for (const n of names) require('./' + n);", "['a'].concat(more).map((n) => require('./' + n));",
                "['a', 'b'].filter(Boolean).map((n) => require('./' + n));", "['a'].map((n, i) => require('./' + i));",
                "['a'].reduce((all, n) => require('./' + n), 1);", "_.map(['a'], (n) => require('./' + n));",
                "new Map([['a', 1]]).forEach((n) => require('./' + n));", "['a'].map((...n) => require('./' + n));",
                "['a'].map(({ n }) => require('./' + n));", "f(x)(y).map((n) => require('./' + n));",
                "const b = 'x';\nT[a][b].map((n) => require('./' + n));", "f()['x'].map((n) => require('./' + n));"):
            with self.subTest(source=source):
                self.assertEqual(self.specs(source), ["?"])
        self.check(("['a', name].map((n) => require('./' + n));", "./a", "?"),
                   ("['a', ...more].map((n) => require('./' + n));", "./a", "?"))

    def test_inner_names_hide_outer_ones(self):
        for inner in (
                "function f(n) { require('./' + n); }", "const f = n => require('./' + n);",
                "const f = { load: n => require('./' + n) };", "const f = { load(n) { require('./' + n); } };",
                "class C { load(n: string): Promise<void> { require('./' + n); } }",
                "const f = (x: number, { n }: Options): X => require('./' + n);",
                "const f = ([, n]) => require('./' + n);",
                "const f = ({ x: n }) => require('./' + n);", "const f = ({ x: { n } }) => require('./' + n);",
                "class C { constructor(@Inject(X) private readonly n: string) { require('./' + n); } }",
                "class C { load(@A() @B.c() n = 'b') { require('./' + n); } }", "const f = (n?) => require('./' + n);",
                "const f = ({ [x]: n }) => require('./' + n);", "const f = ({ n = 'b' }) => require('./' + n);",
                "const f = (n = 'b') => require('./' + n);", "function f() { return (n) => require('./' + n); }",
                "try { x(); } catch (n) { require('./' + n); }", "{ let n = x; require('./' + n); }",
                "if (x) { var n = 'b'; }\nrequire('./' + n);", "for (let n = 0; n < 2; n++) { require('./' + n); }",
                "function f() { require('./' + n); function n() {} }", "for (const n of names) { require('./' + n); }"):
            with self.subTest(inner=inner):
                self.assertEqual(self.specs(f"const n = 'a';\n{inner}", "src/main.ts"), ["?"])
        self.check(("const n = 'a';\nfor (const n of ['b']) require('./' + n);", "./b"),
                   ("const n = 'a';\n{ const n = 'b'; require('./' + n); }", "./b"))

    def test_names_outside_their_block(self):
        self.check(
            ("const n = 'a';\n['b'].map((n) => n);\nrequire('./' + n);", "./a"),
            ("const n = 'a';\n{ const n = 'b'; }\nrequire('./' + n);", "./a"),
            ("const n = 'a';\nif (n) { require('./' + n); }", "./a"),
            ("const n = 'a';\nwhile (n) { require('./' + n); }", "./a"),
            ("const n = 'a';\nconst g = flag ? f(n) : { b: require('./' + n) };", "./a"),
            ("it('a', () => { const n = 'a'; require('./' + n); });\n"
             "it('b', () => { const n = 'b'; require('./' + n); });",
             "./a", "./b"))

    def test_variables_that_never_change(self):
        for source in (
                "let n = 'a';\nrequire('./' + n);", "var n = 'a';\nrequire('./' + n);", "var m = 1,\n    n = 'a';\nrequire('./' + n);",
                "var { n } = { n: 'a' };\nrequire('./' + n);", "var n = 'a';\nif (n == 'a' || n === b) require('./' + n);",
                "var n = 'a';\nx.n = 'b';\nrequire('./' + n);", "function f() {\n  var n = 'a';\n  return () => require('./' + n);\n}",
                "var path = require('path');\nrequire(path.join(__dirname, 'a'));",
                "for (var n of ['a']) { require('./' + n); }"):
            with self.subTest(source=source):
                self.assertEqual(self.specs(source, "src/main.ts"), ["./a"])

    def test_names_that_change(self):
        for source in (
                "let n = 'a';\nn = x;\nrequire('./' + n);", "let n = 'a';\nn += x;\nrequire('./' + n);",
                "let n = 'a';\nn ||= x;\nrequire('./' + n);", "let n = 'a';\n[n, m] = x;\nrequire('./' + n);",
                "let n = 'a';\n({ n } = x);\nrequire('./' + n);", "let n = 'a';\n({ m: { n } } = x);\nrequire('./' + n);",
                "let n = 'a';\nfor (n of x) require('./' + n);", "let n = 'a';\nfor (n in x) require('./' + n);",
                "let n = 0;\nn++;\nrequire('./' + n);", "let n = 0;\n--n;\nrequire('./' + n);",
                "let m, n = 'a';\nm = n = x;\nrequire('./' + n);", "var n = 'a';\nvar n = 'b';\nrequire('./' + n);",
                "let n;\nn = 'a';\nrequire('./' + n);",
                "import n from './n';\nrequire('./' + n);",
                "for (let n of ['a']) { n = n.trim(); require('./' + n); }",
                "const n = 'a';\nconst n = 'b';\nrequire('./' + n);", "declare const n: string;\nrequire('./' + n);"):
            with self.subTest(source=source):
                self.assertEqual(self.specs(source, "src/main.ts"), ["?"])

    def test_constants_without_semicolons(self):
        self.check(
            ("const a = './a'\nconst b = a + '.js'\nrequire(b)\n", "./a.js"),
            ("const a = './a', b = a + '/b'\n\nrequire(b)\n", "./a/b"),
            ("const a: string = './a'\nrequire(a)\n", "./a"),
            ("const a = flag\n  ? './a'\n  : './b'\nrequire(a)\n", "./a", "./b"))

    def test_destructured_constants(self):
        self.check(
            ("const { a, b: c } = { a: './a', b: './b' };\nrequire(a);\nrequire(c);", "./a", "./b"),
            ("const [a, , c] = ['./a', './b', './c'];\nrequire(c);", "./c"),
            ("const { a, ...rest } = { a: './a', b: './b' };\nrequire(rest);", "?"))


class ImportTests(ReaderTests):
    def test_plain_imports_are_left_out(self):
        for source in (
                "require('./a');", "import('./a');", "import(`./a`);",
                "import('./a.json', { with: { type: 'json' } });",
                "import './a';", "import a from './a';", "export * from './a';", "type A = typeof import('./a');",
                "require();", "import();", "import.meta.url;", "require.cache[name];", "require.resolve.paths(name);",
                "require.resolve(name, { paths: [root] });", "loader.require(name);", "host.import(name);",
                "module.hot.accept(name);", "class A { require(name) { return name; } }",
                "const a = { import(name) { return name; } };", "function require(name) { return name; }"):
            with self.subTest(source=source):
                self.assertEqual(self.collect(source, "src/main.ts"), needs.Found())

    def test_resolved_modules(self):
        self.assertEqual(self.collect("\nconst a = require.resolve('./a');").refs,
                         (jsimports.Ref(2, "./a", (), False, required=True),))
        self.assertEqual(self.specs("require.resolve(flag ? './a' : 'b');"), ["./a", "b"])

    def test_fields(self):
        found = self.collect(PATH + "\nawait import(path.join(__dirname, 'x', 'a.js'));\n"
                                    "try { require(`./${'b'}`); } catch {}\n")
        self.assertEqual(found.refs, (jsimports.Ref(3, "./x/a.js", (), False, required=None),
                                      jsimports.Ref(4, "./b", (), True, required=True)))

    def test_handled_failures(self):
        for source, optional in (
                ("import('./a' + '.js').catch(() => null);", True),
                ("import('./a' + '.js').then(use).catch(log);", True),
                ("try { if (x) { require('./a' + '.js'); } } catch {}", True),
                ("import('./a' + '.js').then(use);", False), ("try { x(); } catch { require('./a' + '.js'); }", False)):
            with self.subTest(source=source):
                self.assertEqual([ref.optional for ref in self.collect(source).refs], [optional])

    def test_query_after_the_name(self):
        for source in (
                "import(`./a.js?v=${Date.now()}`);", "import(new URL(`./a.js?v=${Date.now()}`, import.meta.url));",
                "import(new URL('./a.js', import.meta.url).href + '?v=' + Date.now());", "import('./a.js?' + 'raw');"):
            with self.subTest(source=source):
                self.assertEqual(self.specs(source), ["./a.js"])

    def test_patterns(self):
        for source, path, text in (
                ("import(`./locales/${lang}.js`);", "src/locales/*.js", "./locales/*.js"),
                ("import('./locales/' + lang);", "src/locales/*", "./locales/*"),
                ("require(path.join(__dirname, '..', 'plugins', n, 'a.js'));", "plugins/*/a.js", "../plugins/*/a.js"),
                ("import(`./${name}.page.js`);", "src/*.page.js", "./*.page.js"),
                ("import(`./x/${a}${b}-${c}.js`);", "src/x/*-*.js", "./x/*-*.js"),
                ("import(new URL(`./x/${name}.js`, import.meta.url));", "src/x/*.js", "./x/*.js"),
                ("import(`./icons/${name}.svg?raw`);", "src/icons/*.svg", "./icons/*.svg")):
            with self.subTest(source=source):
                found = self.collect(PATH + source)
                self.assertEqual((found.patterns, found.dynamic, found.refs), ((needs.Pattern(2, path, text),), 1, ()))

    def test_patterns_that_say_nothing(self):
        for source in (
                "import(name);", "import(`./${name}`);", "import(`./${name}.js`);", "import(`../${name}.js`);",
                "import(`${root}/x/a.js`);", "import(`@/locales/${name}.js`);", "import(`../../../x/${name}.js`);",
                "import(`./x/${name}/../a.js`);", "require('pkg/' + name);"):
            with self.subTest(source=source):
                found = self.collect(source)
                self.assertEqual((found.patterns, found.dynamic, found.refs), ((), 1, ()))

    def test_part_of_a_list_is_known(self):
        found = self.collect("for (const n of ['a', other]) import(`./x/${n}.js`);")
        self.assertEqual([ref.spec for ref in found.refs], ["./x/a.js"])
        self.assertEqual(([pattern.path for pattern in found.patterns], found.dynamic), (["src/x/*.js"], 1))

    def test_require_in_a_module(self):
        source = "import { createRequire } from 'node:module';\nconst require = createRequire(import.meta.url);\n"
        self.assertEqual(self.specs(source + "require('./a' + '.json');"), ["./a.json"])


    def test_one_name_that_is_both_imported_and_required(self):
        found = self.collect("const f = './b.js';\nconst b = esm ? import(f) : require(f);\n")
        self.assertEqual([(ref.spec, ref.line) for ref in found.refs], [("./b.js", 2)] * len(found.refs))
        self.assertTrue(found.refs)


class FileTests(ReaderTests):
    def test_reads(self):
        for call in (
                "fs.readFileSync(path.join(__dirname, 'a.sql'), 'utf8');",
                "fs.readFile(path.resolve(__dirname, 'a.sql'), done);",
                "fs.createReadStream(__dirname + '/a.sql').pipe(out);", "fetch(new URL('./a.sql', import.meta.url));",
                "await fs.promises.readFile(path.join(__dirname, 'a.sql'));",
                "JSON.parse(fs.readFileSync(path.join(__dirname, 'a.sql'), 'utf8'));",
                "require('fs').readFileSync(path.join(__dirname, 'a.sql'));",
                "require('fs-extra').readJsonSync(path.join(__dirname, 'a.sql'));",
                "const { readFile } = fs.promises;\nreadFile(path.join(__dirname, 'a.sql'));",
                "const readFile = require('util').promisify(fs.readFile);\nreadFile(path.join(__dirname, 'a.sql'));"):
            with self.subTest(call=call):
                self.assertEqual(self.files(FS + call), ["src/a.sql"])

    def test_default_for_the_command_line_or_the_environment(self):
        start = FS + "const DATA = path.join(__dirname, 'a.csv');\n"
        for source in (
                "fs.readFileSync(process.argv[2] ?? DATA);", "fs.readFileSync(process.argv[2] || DATA);", "fs.readFile(process.env.DATA || DATA, done);",
                "const file = process.argv.length > 2 ? process.argv[2] : DATA;\nfs.readFileSync(file);",
                "const given = process.argv[2];\nfs.readFileSync(given ? given : DATA);", "const [, , given] = process.argv;\nfs.readFileSync(given || DATA);",
                "const args = process.argv.slice(2);\nfs.readFileSync(args[0] || DATA);", "const { DATA_FILE } = process.env;\nfs.readFileSync(DATA_FILE ?? DATA);",
                "fs.readFileSync(path.resolve(process.argv[2] || DATA));", "const argv = minimist(process.argv.slice(2));\nfs.readFileSync(argv.file || DATA);",
                "const { parseArgs } = require('node:util');\nconst { values } = parseArgs({ options });\nfs.readFileSync(values.file ?? DATA);",
                "const { file } = minimist(process.argv.slice(2));\nfs.readFileSync(file || DATA);",
                "fetch(new URL(process.env.DATA || './a.csv', import.meta.url));",
                "fs.readFileSync(path.join(__dirname, process.argv[2] || 'a.csv'));", "fetch(process.env.DATA || new URL('./a.csv', import.meta.url));",
                "fs.readFileSync(process.argv[2] && path.resolve(process.argv[2]) || DATA);"):
            with self.subTest(source=source):
                self.assertEqual(self.files(start + source), ["src/a.csv~"])
        for source in (
                "const load = (file) => fs.readFileSync(file ?? DATA);", "function load(file) { return fs.readFileSync(file || DATA); }\nload(process.argv[2]);",
                "fs.readFileSync(options.file || DATA);", "console.log(process.argv);\nfs.readFileSync(DATA);", "fs.readFileSync(DATA, process.env.ENCODING);",
                "fs.readFileSync(process.env.CI ? DATA : name);", "fs.readFileSync(path.join(__dirname, `${process.env.NAME || 'a'}.csv`));"):
            with self.subTest(source=source):
                self.assertEqual(self.files(start + source), ["src/a.csv"])
        self.assertEqual(self.files(CHILD + "fork(process.env.WORKER || path.join(__dirname, 'w.mjs'));"), ["src/w.mjs"])

    def test_imported_readers(self):
        for before in (
                "import { readFile } from 'fs/promises';", "import { readFile } from 'node:fs/promises';",
                "import { promises } from 'fs';\nconst { readFile } = promises;",
                "import { readFile } from 'fs-extra';"):
            with self.subTest(before=before):
                self.assertEqual(self.files(before + "\nreadFile(new URL('./a.sql', import.meta.url));"), ["src/a.sql"])

    def test_fields(self):
        found = self.collect("new Worker(\n  new URL('../jobs/w.js', import.meta.url));")
        paths = ("jobs/w.js", "jobs/w.ts", "jobs/w.tsx")
        self.assertEqual(found.files, (needs.File(1, paths, "../jobs/w.js", "loads"),))
        found = self.collect(FS + "fs.readFileSync(path.join(__dirname, 'a.js'));")
        self.assertEqual(found.files, (needs.File(3, ("src/a.js",), "./a.js", "reads"),))

    def test_scripts_for_workers_and_processes(self):
        for call in (
                "new Worker(new URL('./w.mjs', import.meta.url));", "fork(path.join(__dirname, 'w.mjs'), ['a']);",
                "new SharedWorker(new URL('./w.mjs', import.meta.url), 'name');",
                "navigator.serviceWorker.register(new URL('./w.mjs', import.meta.url));",
                "const { Worker } = require('node:worker_threads');\nnew Worker(path.join(__dirname, 'w.mjs'));",
                "spawn('node', [path.join(__dirname, 'w.mjs'), '--fast'], options);",
                "spawn(process.execPath, [`${__dirname}/w.mjs`]);",
                "execFile(process.execPath, ['--no-warnings', path.join(__dirname, 'w.mjs')], done => 1);",
                "execSync(`node ${path.join(__dirname, 'w.mjs')} --fast`);",
                "exec('node \"' + __dirname + '/w.mjs\"');"):
            with self.subTest(call=call):
                files = self.collect(CHILD + call).files
                self.assertEqual([(file.paths, file.verb) for file in files], [(("src/w.mjs", "src/w.mts"), "loads")])

    def test_worker_without_suffix(self):
        found = self.collect(CHILD + "fork(path.join(__dirname, 'child'));")
        self.assertIn("src/child.js", found.files[0].paths)

    def test_commands(self):
        for call, *expected in (
                ("execSync('node scripts/a.js --fast');", "scripts/a.js"), ("execSync('./tools/a.sh');", "tools/a.sh"),
                ("exec('NODE_ENV=test node ./scripts/a.js', (error) => {});", "scripts/a.js"),
                ("execSync('bash tools/a.sh && node b.js');", "b.js", "tools/a.sh"),
                ("execSync('node a.js > out.txt 2>&1');", "a.js"),
                ("execSync('echo \"node x.js\" | node a.js');", "a.js"),
                ("execSync('npx tsx tools/a.ts', { stdio: 'inherit' });", "tools/a.ts"),
                ("execSync('nodemon --exec \"node tools/a.js\"');", "tools/a.js"),
                ("spawn('nodemon', ['--watch', 'src', '--exec', 'node tools/a.js']);", "tools/a.js"),
                ("spawn('python3', ['tools/a.py', name]);", "tools/a.py"),
                ("execSync('node dist/a.js');", "dist/a.js~"),
                ("execFile('node', ['a.js'], { cwd: 'tools' });", "tools/a.js"),
                ("execFile('node', ['a.js'], { cwd: 'dist' });", "dist/a.js~"),
                ("execFile('node', ['a.js'], { cwd: __dirname });", "src/a.js"),
                ("execSync('node a.js', { cwd: path.join(__dirname, '..', 'x') });", "x/a.js"),
                ("for (const n of ['a', 'b']) execSync(`node tools/${n}.js`);", "tools/a.js", "tools/b.js"),
                ("for (const n of ['a', 'b']) spawn('node', [`tools/${n}.js`]);", "tools/a.js", "tools/b.js")):
            with self.subTest(call=call):
                self.assertEqual(self.files(CHILD + call), expected)
                self.assertEqual({file.verb for file in self.collect(CHILD + call).files}, {"runs"})

    def test_folder_that_a_command_starts_in(self):
        for options, *paths in (("", "scripts/a.js", "packages/cli/tools/scripts/a.js", "packages/cli/scripts/a.js",
                                 "packages/scripts/a.js"), (", { cwd: 'x' }", "x/scripts/a.js")):
            with self.subTest(options=options):
                file, = self.collect(f"{CHILD}execSync('node scripts/a.js'{options});", "packages/cli/tools/release.js").files
                self.assertEqual(file.paths, tuple(paths))

    def test_commands_that_are_not_clear(self):
        for call in (
                "execSync('tsc -p .');", "execSync('node --version');", "execSync('npm run a.js');",
                "execSync(command);",
                "execSync('node ' + script);", "execSync('node $SCRIPT.js');", "execSync('node tools/*.js');",
                "execSync('node tools/a');", "execSync('node \"a.js');", "execSync('node ../a.js');",
                "execSync('node /abs/a.js');",
                "execSync('node -e \"require(1)\" a.js');", "execSync('cd tools && node a.js');",
                "execSync('(cd tools && node a.js )');", "execSync('pushd tools; node a.js');",
                "execSync('node ~/a.js');", "execSync('node tools/{a,b}.js');",
                "execSync('node a.js', { cwd });",
                "execSync('node a.js', { cwd: process.env.HOME });", "execSync('node a.js', options);",
                "execSync('node a.js', { ...options });", "exec('node a.js', done);",
                "process.chdir('x');\nexecSync('node a.js');",
                "spawn('node', args);", "spawn('node', [...args, 'a.js']);", "spawn('git', ['add', 'a.js']);",
                "fork('a.js');"):
            with self.subTest(call=call):
                self.quiet(CHILD + call)

    def test_files_that_are_not_certain(self):
        read = "\nreadFile(new URL('./a.sql', import.meta.url));"
        for source, expected in (
                (FS + "fs.readFileSync(path.join(__dirname, '../dist/a.js'));", "dist/a.js~"),
                (CHILD + "fork(path.join(__dirname, 'build', 'a.js'));", "src/build/a.js~"),
                ("import { readFile } from './files';" + read, "src/a.sql~"),
                ("import { readFile } from 'memfs';" + read, "src/a.sql~"),
                ("const { readFile } = this.fs;" + read, "src/a.sql~"),
                (FS + "const readFile = own ? own.readFile : promisify(fs.readFile);" + read, "src/a.sql~")):
            with self.subTest(source=source):
                self.assertEqual(self.files(source), [expected])

    def test_look_alikes(self):
        for source in (
                "fs.readFileSync('./a.sql');", "fs.readFileSync('a.sql', 'utf8');",
                "fs.readFileSync(path.resolve('a.sql'));",
                "fs.readFileSync(path.join(process.cwd(), 'a.sql'));", "fs.readFileSync(0);", "fs.readFileSync();",
                "fs.readFileSync(path.join(__dirname, name));",
                "fs.readFileSync(path.join(__dirname, 'x', `${name}.sql`));",
                "fs.readFileSync(path.join(__dirname, '../../../etc/hosts'));",
                "fs.readdirSync(path.join(__dirname, 'x'));",
                "const x = { readFileSync: path.join(__dirname, 'a.sql') };",
                "class A { readFile(name = __dirname + '/a') {} }",
                "new Worker('./w.js');", "new Worker(new URL('./w.js', base));",
                "Worker(path.join(__dirname, 'a.js'));",
                "navigator.serviceWorker.register('/sw.js');", "container.register(path.join(__dirname, 'a.js'));",
                "fetch('./a.json');", "fetch('/api');", "fetch(new URL('./a', location.href));",
                "new URL('./a.png', import.meta.url);",
                "pattern.exec(__dirname + '/a.js');", "git.fork(path.join(__dirname, 'a.js'));",
                "app.use(express.static(path.join(__dirname, 'public')));",
                "import { Worker } from 'bullmq';\nnew Worker(new URL('./w.js', import.meta.url));"):
            with self.subTest(source=source):
                self.quiet(FS + source)


class ComponentTests(ReaderTests):
    """Files that a decorated Angular or Stencil component names."""

    def component(self, fields, path="src/app/list.component.ts", name="Component"):
        return self.files(f"@{name}({{ selector: 'app-list', {fields} }})\nexport class ListComponent {{}}\n", path)

    def test_templates_and_styles(self):
        for fields, *expected in (
                ("templateUrl: './list.component.html'", "src/app/list.component.html"),
                ("templateUrl: 'list.component.html'", "src/app/list.component.html"),
                ("styleUrl: '../shared/list.scss'", "src/shared/list.scss"),
                ("styleUrls: ['./a.css', `./b.css`]", "src/app/a.css", "src/app/b.css"),
                ("styleUrls: { ios: './a.ios.css', md: './a.md.css' }", "src/app/a.ios.css", "src/app/a.md.css"),
                ("template: '<b></b>', styles: 'b {}'",), ("templateUrl: '/assets/list.html'",),
                ("templateUrl: 'https://example.invalid/list.html'",), ("templateUrl: `./${theme}.html`",),
                ("templateUrl: '../../../../outside.html'",)):
            with self.subTest(fields=fields):
                self.assertEqual(self.component(fields), expected)

    def test_line_and_words(self):
        found = self.collect("@Component({\n  templateUrl: './a.html',\n  styleUrls: [\n    './a.css',\n  ],\n})\nclass A {}\n")
        self.assertEqual(found.files, (needs.File(2, ("src/a.html",), "./a.html", "reads"),
                                       needs.File(4, ("src/a.css",), "./a.css", "reads")))

    def test_what_is_no_component(self):
        self.assertEqual(self.component("templateUrl: './a.html'", name="Directive"), [])
        for source in ("app.component('list', { templateUrl: './a.html' });", "Component({ templateUrl: './a.html' });",
                       "const route = { templateUrl: './a.html', styleUrl: './a.css' };"):
            self.quiet(source)


class EffectTests(ReaderTests):
    """What else a file does with a place decides whether the place is needed."""

    def test_files_the_script_creates(self):
        for other in (
                "fs.writeFileSync(OUT, '{}');", "fs.promises.writeFile(OUT, text);", "fs.createWriteStream(OUT);",
                "fs.copyFileSync(other, OUT);", "fs.copyFileSync(path.join(__dirname, 'default.json'), OUT);",
                "fs.appendFileSync(OUT, x);", "fse.outputJson(OUT, x);", "fs.unlinkSync(OUT);",
                "fs.rmSync(OUT, { force: true });",
                "fs.renameSync(temp, OUT);", "rimraf(OUT);", "await download(url, OUT);", "fs.mkdirSync(OUT);",
                "generateReport({ target: OUT });", "esbuild.buildSync({ outfile: OUT });",
                "execSync(`tool --to ${OUT}`);",
                "spawnSync('tool', ['-o', OUT]);", "writeFile(`${__dirname}/out.json`, x);",
                "write(path.join(__dirname, `${name}.json`));"):
            for source in (
                    f"{OUT}{other}\nfs.readFileSync(OUT);", f"{OUT}const read = () => fs.readFileSync(OUT);\n{other}"):
                with self.subTest(source=source):
                    self.quiet(source)

    def test_module_made_before_it_is_loaded(self):
        def made(source, place="src/out.json"):
            tokens = jsimports.read_tokens("src/main.js", OUT + source)
            line = next(token.line for token in tokens if token.value in ("./out.json", "./out"))
            return jsrefs.made_before("src/main.js", tokens)(line, place)

        for other in ("fs.writeFileSync(OUT, '{}');", "if (!fs.existsSync(OUT)) fs.writeFileSync(OUT, x);", "build(OUT);",
                      "const make = () => fs.writeFileSync(OUT, x);\nmake();", "fs.copyFileSync(other, OUT);"):
            with self.subTest(other=other):
                self.assertTrue(made(f"{other}\nconst out = require('./out.json');"))
                self.assertFalse(made(f"{other}\nconst out = require('./out.json');", "src/other.json"))
                self.assertFalse(made(f"const out = require('./out.json');\n{other}"))
        self.assertTrue(made("const read = () => require('./out');\nfunction save() { fs.writeFileSync(OUT, x); }"))
        for other in ("fs.existsSync(OUT);", "console.log(OUT);", "fs.mkdirSync(__dirname, { recursive: true });", "fs.readFileSync(OUT);", "x();"):
            with self.subTest(other=other):
                self.assertFalse(made(f"{other}\nconst out = require('./out.json');"))

    def test_files_in_a_folder_the_script_fills(self):
        before = CHILD + "const fs = require('fs');\nconst DIR = path.join(__dirname, 'made');\n"
        for source in (
                "fs.mkdirSync(DIR, { recursive: true });\nfs.readFileSync(path.join(DIR, 'a.json'));",
                "fs.rmSync(DIR, { recursive: true });\nrequire(path.join(DIR, 'a'));",
                "execSync('npm run export', { cwd: DIR });\nfs.readFileSync(path.join(DIR, 'a.json'));",
                "bundle({ output: { path: DIR, name: 'a.js' } });\nfs.readFileSync(path.join(DIR, 'a.js'));",
                "const config = { entry: 'a', output: { path: DIR } };\nbundle(config, () => fs.readFileSync(path.join(DIR, 'a.js')));",
                "const options = { outfile: path.join(DIR, 'a.js') };\nbundle(options);\nfs.readFileSync(path.join(DIR, 'a.js'));",
                "execSync('tool in.yaml -o src/a.ts');\nfs.readFileSync(path.join(__dirname, 'a.ts'));"):
            with self.subTest(source=source):
                self.quiet(before + source)
        self.assertEqual(self.files(before + "execSync('node a.js', { cwd: DIR });"), ["src/made/a.js"])
        self.assertEqual(self.files(before + "fs.mkdirSync(DIR);\nfs.readFileSync(path.join(__dirname, 'made.json'));"),
                         ["src/made.json"])

    def test_the_folder_of_the_script_is_not_created(self):
        for other in ("fs.mkdirSync(__dirname, { recursive: true });", "execSync('git status', { cwd: __dirname });",
                      "execSync('git status', { cwd: path.join(__dirname, '..') });", "process.chdir(__dirname);"):
            with self.subTest(other=other):
                self.assertEqual(self.files(f"{FS}{other}\nfs.readFileSync(__dirname + '/a.json');"), ["src/a.json"])

    def test_something_else_works_in_the_folder_of_the_script(self):
        for other in ("writeReport(__dirname);", "execSync('npm run build', { cwd: __dirname });",
                      "spawnSync('npm', ['run', 'build'], { cwd: path.join(__dirname, '..') });"):
            with self.subTest(other=other):
                source = f"const {{ execSync, spawnSync }} = require('child_process');\n{OUT}{other}\nfs.readFileSync(OUT);"
                self.assertEqual(self.files(source), ["src/out.json~"])

    def test_builds_that_a_helper_starts(self):
        for build in ("run('npm run build');", "await execa('npm', ['run', 'build']);", "await $`npm run build`;",
                      "await $`pnpm --filter ${name} build`;", "sh('NODE_ENV=production npx webpack --config a.js');",
                      "const BUILD = 'yarn build';\nrun(BUILD);"):
            with self.subTest(build=build):
                self.assertEqual(self.files(f"{OUT}{build}\nfs.readFileSync(OUT);"), ["src/out.json~"])
                self.assertEqual(self.files(f"{OUT}fs.readFileSync(OUT);\n{build}"), ["src/out.json"])
        for other in ("run('npm run lint');", "await $`git status`;", "log('npm run build');", "it('should build', check);",
                      "throw new Error('npm run build comes first');", "const text = `npm run build`;",
                      "it('make sure it parses', check);", "describe('webpack loader', check);", "help(cyan('npm run build'));",
                      "res.send('make sure the id is a number');"):
            with self.subTest(other=other):
                self.assertEqual(self.files(f"{OUT}{other}\nfs.readFileSync(OUT);"), ["src/out.json"])

    def test_scripts_started_after_a_build(self):
        self.assertEqual(self.files(CHILD + "execSync('npm run build');\nexecSync('bash tools/a.sh');"), ["tools/a.sh"])
        self.assertEqual(self.files(CHILD + "execSync('npm run build');\nexecSync('node dist/a.js');"), ["dist/a.js~"])

    def test_modules_the_script_creates(self):
        for made in ("/made.js", "/made/index.js"):
            with self.subTest(made=made):
                self.quiet(f"{FS}fs.writeFileSync(__dirname + '{made}', code);\nrequire(path.join(__dirname, 'made'));")

    def test_scripts_the_script_creates(self):
        for other in ("esbuild.buildSync({ entryPoints: ['a.ts'], outfile: 'tmp/a.js' });",
                      "require('fs').writeFileSync('tmp/a.js', code);", "const fs = require('fs');\nfs.rmSync('tmp/a.js');"):
            with self.subTest(other=other):
                self.quiet(f"{CHILD}{other}\nspawn('node', ['tmp/a.js']);")

    def test_what_other_files_find_out(self):
        source = f"{OUT}fs.writeFileSync(OUT, x);\nreport(path.join(__dirname, 'a.csv'));\nfs.writeFileSync('b.txt', x);\nuse(__dirname);"
        self.assertEqual(jsrefs.made("src/main.js", jsimports.read_tokens("src/main.js", source)),
                         ({"src/out.json", "b.txt"}, {"src/a.csv"}))

    def test_word_that_is_no_place(self):
        for source, found in (("client.save('data', 1);", set()), ("fs.writeFileSync(path.join(x, 'a'), 'data');", set()),
                              ("fs.mkdirSync('data');", {"data"}), ("fs.writeFileSync('data/a.txt', x);", {"data/a.txt"})):
            self.assertEqual(jsrefs.made("src/main.js", jsimports.read_tokens("src/main.js", source))[0], found, source)

    def test_other_files_the_script_writes(self):
        for other in (
                "fs.copyFileSync(OUT, target);", "fs.writeFileSync(OUT + '.map', text);", "fs.writeFileSync(other, x);",
                "fs.writeFileSync(path.join(__dirname, 'made', `${name}.json`), text);"):
            with self.subTest(other=other):
                self.assertEqual(self.files(f"{OUT}{other}\nfs.readFileSync(OUT);"), ["src/out.json"])

    def test_files_the_script_updates(self):
        update = "const text = fs.readFileSync(OUT, 'utf8');\nfs.writeFileSync(OUT, text + 'x');"
        for source, *expected in (
                (update, "src/out.json~"), (f"function update() {{\n{update}\n}}", "src/out.json~"),
                (f"fs.writeFileSync(OUT, '');\n{update}",), (f"{update}\nfs.rmSync(OUT);", "src/out.json~"),
                ("fs.readFile(OUT, (error, text) => {\n  if (error) throw error;\n  fs.writeFile(OUT, text + 'x', done);\n});",
                 "src/out.json~"),
                ("const load = () => fs.readFileSync(OUT);\nfs.writeFileSync(OUT, '');\nload();",),
                ("for (const n of list) {\n  if (n) { fs.readFileSync(OUT); }\n  fs.writeFileSync(OUT, n);\n}",)):
            with self.subTest(source=source):
                self.assertEqual(self.files(OUT + source), expected)

    def test_files_the_script_tests_for(self):
        for other in (
                "if (fs.existsSync(OUT)) use(fs.readFileSync(OUT));",
                "fs.existsSync(OUT) && use(fs.readFileSync(OUT));",
                "if (!fs.existsSync(OUT)) return;\nfs.readFileSync(OUT);",
                "await fs.promises.access(OUT);\nfs.readFileSync(OUT);",
                "if (fs.statSync(OUT).isFile()) fs.readFileSync(OUT);",
                "if (await pathExists(OUT)) fs.readFileSync(OUT);",
                "if (fs.existsSync(OUT)) throw new Error();\nfs.readFileSync(OUT);",
                "if (!fs.existsSync(OUT) && strict) throw new Error();\nfs.readFileSync(OUT);",
                "if (!fs.existsSync(OUT)) { if (strict) throw new Error(); }\nfs.readFileSync(OUT);",
                "if (!fs.existsSync(OUT)) { if (strict)\n throw new Error(); }\nfs.readFileSync(OUT);",
                "if (!fs.existsSync(OUT)) throw new Error('run build');\nfs.readFileSync(OUT);",
                "if (!fs.existsSync(OUT)) {\n  console.error('run build')\n  process.exit(1)\n}\nfs.readFileSync(OUT);",
                "fs.readFile(OUT).catch(() => '{}');", "try { fs.readFileSync(OUT); } catch {}",
                "fs.createReadStream(OUT).on('error', () => end()).pipe(res);",
                "fs.createReadStream(OUT).pipe(res).on('error', end);",
                "fs.promises.readFile(OUT).then(use, () => use('{}'));",
                "Promise.all([fs.promises.readFile(OUT), more()]).catch(() => []);",
                "fs.readFile(OUT, (error, text) => { use(error ? '{}' : text); });",
                "fs.readFile(OUT, 'utf8', function (error, text) { if (error) return; use(text); });",
                "const fse = require('fs-extra');\nfse.readJsonSync(OUT, { throws: false });",
                "function load() { return fs.readFileSync(OUT); }\ntry { load(); } catch { use('{}'); }",
                "const load = () => fs.readFileSync(OUT);\ntry { load(); } catch { use('{}'); }",
                "async function load() { return fs.promises.readFile(OUT); }\nload().catch(() => '{}');",
                "const load = () => fs.readFileSync(OUT);\ntry { load(); } catch { console.warn('no output yet'); }",
                "const load = () => fs.readFileSync(OUT);\ntry { load(); } catch (e) { if (e.code !== 'ENOENT') throw e; }",
                "fs.readFile(OUT, (error, text) => { if (error && error.code !== 'ENOENT') throw error; use(text); });",
                "try { try { fs.readFileSync(OUT); } finally { done(); } } catch { use('{}'); }"):
            with self.subTest(other=other):
                self.assertEqual(self.files(OUT + other), ["src/out.json?"])
        found = self.collect(OUT + "if (fs.existsSync(OUT)) require(OUT);")
        self.assertEqual([ref.optional for ref in found.refs], [True])

    def test_failures_that_stop_the_script(self):
        main = "async function main() { use(await fs.promises.readFile(OUT)); }\n"
        for source in (
                "fs.readFile(OUT, (error, text) => { if (error) throw error; use(text); });",
                "fs.readFile(OUT, 'utf8', function (e, text) { if (e) { throw e; } use(text); });",
                "fs.promises.readFile(OUT).then(use);", "fs.promises.readFile(OUT).then((text) => use(text, 1));",
                main + "main().catch((error) => { console.error(error); process.exit(1); });",
                main + "main().catch(console.error);", main + "main().catch((error) => console.error(error));",
                main + "try { main(); } catch (error) { console.error(error); process.exit(1); }", main + "main();",
                main + "try { main(); } catch (error) { console.warn(error); process.exit(1); }",
                "try { fs.readFileSync(OUT); } finally { done(); }"):
            with self.subTest(source=source):
                self.assertEqual(self.files(OUT + source), ["src/out.json"])

    def test_places_given_to_other_functions(self):
        for source, expected in (
                ("await compile(entry, OUT);\nfs.readFileSync(OUT);", "src/out.json~"),
                ("await page.screenshot({ path: OUT });\nfs.readFileSync(OUT);", "src/out.json~"),
                ("await execa('tool', { cwd: path.join(__dirname, 'x') });\nfs.readFileSync(__dirname + '/x/a');",
                 "src/x/a~"),
                ("render(fs.readFileSync(OUT, 'utf8'), { filename: OUT });", "src/out.json"),
                ("fs.readFileSync(OUT);\nwatch(OUT, reload);\ncompile(OUT);", "src/out.json"),
                ("function load() { return fs.readFileSync(OUT); }\ncompile(OUT);", "src/out.json~"),
                ("const load = () => fs.readFileSync(OUT);\ncompile(OUT);", "src/out.json~"),
                ("fs.readFileSync(OUT);\nfunction build() { compile(OUT); }", "src/out.json~"),
                ("console.log('reading', OUT);\nfs.readFileSync(OUT);", "src/out.json")):
            with self.subTest(source=source):
                self.assertEqual(self.files(OUT + source), [expected])
        self.assertEqual([ref.optional for ref in self.collect(OUT + "compile(OUT);\nrequire(OUT);").refs], [True])


class ToolConfigTests(ReaderTests):
    def test_names_of_tool_configuration(self):
        for path in (
                "jest.config.js", "jest.config.ts", "jest-e2e.config.js", "jest.config.unit.cjs", "vitest.config.mts",
                "vitest.workspace.ts", "vite.config.ts", "app/vite.config.js", "webpack.config.js", "webpack.prod.js",
                "webpack.config.prod.js", "webpack.common.cjs", "rollup.config.mjs", "playwright.config.ts",
                "playwright-ct.config.ts", "babel.config.cjs", "karma.conf.js", ".eslintrc.cjs", ".babelrc.js",
                "eslint.config.js", "eslint.config.mjs", ".storybook/main.ts", "app/.storybook/preview.js",
                "cypress.config.ts", "postcss.config.js", ".prettierrc.cjs", "prettier.config.js"):
            with self.subTest(path=path):
                self.assertTrue(jsrefs.is_tool_config(path))
        for path in (
                "", "src/config.js", "jest.js", "src/jest.setup.js", "webpack.js", "src/vite.ts", "config/index.js",
                "jest.config.json", ".eslintrc", ".eslintrc.json", "storybook/main.js", ".storybook/main.css",
                ".storybook/blocks/page.js", "myjest.config.js", "src/webpacker.config.js", "vitestconfig.ts",
                "jest.config.js.snap", "site.config.js"):
            with self.subTest(path=path):
                self.assertFalse(jsrefs.is_tool_config(path))

    def check(self, path, *cases):
        for settings, *expected in cases:
            with self.subTest(path=path, settings=settings):
                self.assertEqual(self.files(f"module.exports = {settings};", path), expected)

    def test_test_runners(self):
        self.check(
            "jest.config.js", ("{ setupFilesAfterEnv: ['<rootDir>/test/setup.js'] }", "test/setup.js"),
            ("{ globalSetup: './test/up', globalTeardown: './test/down.js' }", "test/down.js", "test/up"),
            ("{ transform: { '^.+\\\\.tsx?$': '<rootDir>/test/transform.js' } }", "test/transform.js"),
            ("{ moduleNameMapper: { '^a$': '<rootDir>/test/style', '^@/(.*)$': '<rootDir>/src/$1' } }", "test/style"),
            ("{ reporters: ['default', ['./report/own.js', { file: './x.js' }]] }", "report/own.js"),
            ("{ projects: [{ displayName: 'a', setupFiles: ['<rootDir>/a.js'] }] }", "a.js"),
            ("{ moduleNameMapper: { '^a$': ['<rootDir>/a.js', '<rootDir>/b.js'] } }", "a.js~", "b.js~"),
            ("createJestConfig({ setupFiles: ['./a.js'] })", "a.js"))
        self.check(
            "vitest.config.ts", ("defineConfig({ test: { setupFiles: ['test/setup.ts'], globalSetup: 'test/up.ts' } })",
                                 "test/setup.ts", "test/up.ts"))
        self.check(
            "playwright.config.ts",
            ("{ globalSetup: './e2e/up.ts', testDir: './e2e', use: { storageState: './s.js' } }", "e2e/up.ts"))
        self.check(
            "karma.conf.js",
            ("(config) => { config.set({ files: ['./test/a.js'], plugins: ['./tools/p.js'] }); }", "tools/p.js"))

    def test_bundlers(self):
        self.check(
            "webpack.config.js",
            ("{ entry: './src/index.js', output: { path: __dirname, filename: './out.js' } }", "src/index.js"),
            ("{ entry: { app: './src/app', admin: ['./src/admin.js'] } }", "src/admin.js", "src/app"),
            ("(env) => ({ entry: env.prod ? './src/a.js' : './src/b.js' })", "src/a.js", "src/b.js"),
            ("{ plugins: [new HtmlPlugin({ template: './src/a.html', filename: './b.html' })] }", "src/a.html"),
            ("{ plugins: [new HtmlPlugin({ title: 'A', template: 'src/a.ejs', filename: 'b.html' })] }", "src/a.ejs"),
            ("{ plugins: [new HtmlPlugin({ template: __dirname + '/src/a.pug' })] }", "src/a.pug"),
            ("{ module: { rules: [{ test: /x/, use: [{ loader: './tools/load.js' }] }] } }", "tools/load.js"),
            ("{ resolve: { alias: { config: __dirname + '/config/web.ts' } } }", "config/web.ts"))
        self.check(
            "rollup.config.mjs", ("[{ input: 'src/a.js', output: [{ file: 'a.js' }, { dir: './b.js' }] }]", "src/a.js"))
        self.assertEqual(self.files("import { resolve } from 'path';\nexport default { build: { lib: { entry: "
                                    "resolve(__dirname, 'src/lib.ts') } } };", "vite.config.ts"), ["src/lib.ts"])

    def test_keys_of_plugins_are_not_certain(self):
        self.check(
            "vite.config.ts", ("{ plugins: [AutoImport({ dts: './src/auto-imports.d.ts' })] }", "src/auto-imports.d.ts~"),
            ("{ plugins: [router({ generatedRouteTree: './src/routeTree.gen.ts' })] }", "src/routeTree.gen.ts~"))

    def test_output_of_an_earlier_step(self):
        self.check("rollup.config.js", ("[{ input: './src/a.js', output: { file: './lib/a.js' } }, { input: './lib/a.js', "
                                        "output: { file: './lib/b.js' } }]", "src/a.js"))

    def test_other_tools(self):
        self.check(
            "babel.config.cjs", ("{ plugins: ['./tools/plugin', ['./tools/other.js', { x: 1 }], 'module-resolver'] }",
                                 "tools/other.js", "tools/plugin"))
        self.check(
            ".eslintrc.cjs", ("{ parserOptions: { project: 'tsconfig.json' } }", "tsconfig.json"),
            ("{ extends: ['./lint/base', 'prettier'], parserOptions: { project: './tsconfig.lint.json' } }",
             "lint/base", "tsconfig.lint.json"))
        self.check(
            ".storybook/main.js", ("{ stories: ['../src/**/*.stories.js'], addons: ['./addons/own.js', '@org/x'] }",
                                   ".storybook/addons/own.js"))
        self.check("app/jest.config.js", ("{ setupFiles: ['./a.js', __dirname + '/b.js', require.resolve('./c')] }",
                                          "app/a.js", "app/b.js"))

    def test_fields(self):
        found = self.collect("module.exports = {\n  setupFiles: [\n    './setup.js',\n  ],\n};\n", "app/jest.config.js")
        self.assertEqual(found.files, (needs.File(3, ("app/setup.js",), "./setup.js", "names"),))
        found = self.collect("module.exports = { preset: './base' };", "jest.config.js")
        self.assertEqual(found.files[0].paths[:3], ("base", "base.ts", "base.tsx"))

    def test_folder_that_paths_count_from(self):
        for path, settings, *expected in (
                ("config/jest.config.js", "{ rootDir: '..', setupFiles: ['<rootDir>/test/a.js'] }", ("test/a.js",)),
                ("config/jest.config.js", "{ setupFiles: ['<rootDir>/a.js'], rootDir: __dirname + '/..' }", ("a.js",)),
                ("config/jest.config.js", "{ rootDir: root, setupFiles: ['<rootDir>/a.js', './b.js'] }"),
                ("config/jest.config.js", "{ rootDir: __dirname + name, setupFiles: ['<rootDir>/a.js', './b.js'] }"),
                ("config/webpack.config.js", "{ context: __dirname + '/../src', entry: './a.js' }",
                 ("src/a.js", "config/a.js")),
                (".eslintrc.js", "{ root: true, extends: ['./lint.js'] }", ("lint.js",))):
            with self.subTest(settings=settings):
                found = self.collect(f"module.exports = {settings};", path)
                self.assertEqual([file.paths for file in found.files], expected)

    def test_strings_that_name_no_file(self):
        self.check(
            "jest.config.js", ("{ setupFiles: ['jest-canvas-mock', 'test/setup.js', '@org/setup/file.js'] }",),
            ("{ testMatch: ['./test/a.js'], testPathIgnorePatterns: ['./b.js'], coverageDirectory: './c' }",),
            ("{ setupFiles: ['<rootDir>/dist/a.js', './build/b.js', './node_modules/x/c.js', '../../outside.js'] }",),
            ("{ collectCoverageFrom: ['./src/index.js'], roots: ['<rootDir>/src'], preset: 'ts-jest' }",),
            ("log('./a.js')",))
        self.check(
            "webpack.config.js", ("{ entry: 'src/index.js' }",), ("{ entry: `./src/${name}.js` }",),
            ("{ plugins: [new HtmlPlugin({ template: '!!ejs-loader!src/a.ejs' })] }",),
            ("{ plugins: [new HtmlPlugin({ template: 'index' }), new Banner({ template: '// built by a.b' })] }",),
            ("{ entry: './src/*.js', devServer: { url: './a.js' }, output: './b.js' }",))
        self.check(
            "vite.config.ts",
            ("{ server: { proxy: { '/api': 'http://localhost' } }, base: './a.js', plugins: [react()] }",),
            ("{ test: { include: ['./test/a.ts'], coverage: { exclude: ['./x.ts'] }, setupFiles: 'vitest-setup' } }",))
        self.check(
            ".eslintrc.js", ("{ rules: { 'no-restricted-imports': ['error', { paths: ['./a.js'] }] } }",),
            ("{ overrides: [{ files: ['./a.js'], excludedFiles: './b.js' }] }",))
        self.check("rollup.config.js", ("{ output: { file: './bundle/a.js' }, cache: './report.json' }",))
        self.check(
            "playwright.config.ts", ("{ reporter: [['json', { outputFile: './r.js' }]], snapshotDir: './s.js' }",))

    def test_configuration_that_tests_for_a_file(self):
        text = "module.exports = { entry: fs.existsSync('./own.js') ? './own.js' : './a.js' };"
        self.assertEqual(self.files(text, "webpack.config.js"), ["a.js", "own.js?"])
        text = "fs.writeFileSync('./made.js', code);\nmodule.exports = { entry: './made.js' };"
        self.quiet(text, "webpack.config.js")

    def test_other_files_are_not_configuration(self):
        self.quiet("module.exports = { setupFiles: ['./test/setup.js'], entry: './src/a.js' };", "src/options.js")


class CostTests(ReaderTests):
    """Hostile input must neither fail nor take long."""
    SIZE = 50_000

    def timed(self, source, path="webpack.config.js", most=3):
        tokens = jsimports.read_tokens(path, source)
        if tokens is None:
            return
        start = time.process_time()
        jsrefs.collect(path, tokens)
        self.assertLess(time.process_time() - start, most, source[:80])

    def test_repeated_text(self):
        for text in (
                "import(", "import({", "import {", "import a, ", "import a from 'b';", "require(a + ", "require([",
                "require(a);",
                "require('a' + 'b');", "(", "[", "{", "`${", "${", ")", "]", "}", "'", "`", "\\", "\0", "\1", "a\n",
                "a, ", "...a, ",
                "x => ", "(x) => ", "(x) => { ", "function f(a) {", "(a): ", "(a): b ", "const a = ", "const a = b;",
                "const a = 'a' + a;", "const {a} = ", "const [[a]] = [[1]];", "a.b.", "a().b", "a[b]", "a[", "a ? b : ",
                "a ? ",
                "a || ", "'a' + ", "!", "as ", "b as c ", "new ", "await ", "if (", "try {", "for (const a of b) ",
                "for (const a of [", "a.map(b => ", "a.map(b => c)", ".map(a => a)", "{a: ", "{a: [",
                "{a: './b.js'}, "):
            with self.subTest(text=text):
                self.timed("import(a + b); " + text * (self.SIZE // 5 // len(text)))

    def test_large_files(self):
        fs = "const fs = require('fs');\n"
        for name, before, line, after in (
                ("constants", "const a0 = 'x';\n", "const a{1} = a{0} + 'x';\n", "require(a{0});"),
                ("doubled constants", "const a0 = 'x';\n", "const a{1} = a{0} + a{0};\n", "require(a{0});"),
                ("one name in many blocks", "", "{{ const a = 'x'; require(a + 'y'); }}\n", ""),
                ("one name in one block", "const a = 'x';\n" * 5000, "require(a);\n", ""),
                ("sum", "require(", "'a' + ", "'b');"), ("conditions", "require(", "a ? './b' : ", "'./c');"),
                ("many loops", "const L = [" + "'./a', " * 5000 + "];\n", "for (const n of L) require(n);\n", ""),
                ("list", "const L = [", "'./a', ", "];\nfor (const n of L) require(n);"),
                ("many uses of a list", "const L = [" + "'./a', " * 60 + "];\n", "require(L[x] + {0});\n", ""),
                ("long commands", CHILD + "const L = [" + f"'{'node a.js; ' * 88}', " * 60 + "];\n",
                 "execSync(L[x] + {0});\n", ""),
                ("uses of a table", "const T = {" + "k: './v', " * 5000 + "};\n", "require(T[x]);\n", ""),
                ("nested table", "const T = { a: T, b: T };\nrequire(T", "[x]", ");"),
                ("products", "const L = [" + "'x', 'y', 'z', " * 20 + "];\n", "require(L[a] + L[b] + L[c]);\n", ""),
                ("reads", fs, "fs.readFileSync(__dirname + '/{0}');\n", ""),
                ("writes", fs, "fs.writeFileSync(__dirname + '/{0}', fs.readFileSync(__dirname + '/x{0}'));\n", ""),
                ("tests", fs, "if (!fs.existsSync(__dirname + '/{0}')) {{ a; b; c }}\n",
                 "fs.readFileSync(__dirname + '/a');"),
                ("commands", CHILD, "execSync('node a.js && node b.js; node c.js');\n", ""),
                ("long command", CHILD + "execSync('", "node a.js && ", "node b.js');"),
                ("call chain", "require(a + b);\nL", ".map(x => x)", ""), ("template", "require(`", "${{a}}/", "`);"),
                ("nested functions", "require(a + b);\n", "f(() => {{ const a = 1; ", ""),
                ("aliases", fs + "const f0 = fs;\n", "const f{1} = f{0};\n", "f{0}.readFileSync(__dirname + '/a');\n")):
            with self.subTest(name=name):
                count = self.SIZE // len(line)
                lines = "".join(line.format(number, number + 1) for number in range(count))
                self.timed(before + lines + after.format(count))

    def test_one_megabyte(self):
        line = ("const t{0} = fs.readFileSync(path.join(__dirname, 'data', '{0}.json'));\n"
                "export const f{0} = (a) => a + t{0};\n")
        self.timed(FS + "".join(line.format(number) for number in range((1 << 20) // len(line))), "src/main.js", most=8)

    def test_values_under_a_long_key(self):
        rows = "'./a.js', " * 4000
        for path in ("src/main.js", "webpack.config.js"):
            with self.subTest(path=path):
                self.timed(f"{FS}fs.readFileSync(__dirname + '/b');\nuse({{ {'longKey' * 10_000}: [{rows}] }});", path, most=1)

    def test_deep_nesting(self):
        for opening, closing in (
                ("(", ")"), ("[", "]"), ("{a: ", "}"), ("path.join(", ")"), ("`${", "}`"), ("f(x => ", ")"),
                ("a ? (", ") : b")):
            for depth in (50, 400, 5000):
                with self.subTest(opening=opening, depth=depth):
                    nested = f"{opening * depth}'./a.js'{closing * depth}"
                    self.timed(f"require({nested});\nmodule.exports = {nested};")

    def test_constants_that_depend_on_themselves(self):
        for source in (
                "const a = a;\nrequire(a);", "const a = b, b = a;\nrequire(a + 'x');",
                "const T = { a: T.a };\nrequire(T.a);",
                "const T = [...T];\nrequire(T[0]);", "const fs = fs;\nfs.readFileSync(__dirname + '/a');",
                "for (const n of n) require(n);", "const { a } = a;\nrequire(a);",
                "const T = Object.freeze(T);\nrequire(T[0]);", "const T = { a: [T] };\nrequire(T.a[0].a[0]);"):
            with self.subTest(source=source):
                self.assertEqual(self.collect(source).refs, ())

    def test_ordinary_modules_are_cheap(self):
        source = ("import { a } from './a';\n\n"
                  + "export function total(items) {\n  return items.map((item) => item.price * 2);\n}\n\n" * 75)
        tokens = jsimports.read_tokens("src/main.js", source)
        start = time.process_time()
        for _ in range(100):
            self.assertEqual(jsrefs.collect("src/main.js", tokens), needs.Found())
        self.assertLess((time.process_time() - start) / 100, 0.002)


if __name__ == "__main__":
    unittest.main()
