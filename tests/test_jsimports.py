"""Imports, exports and resolution of JavaScript and TypeScript. Nothing here needs Git."""
import json
from pathlib import Path
import posixpath
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jsimports

TEA = {"name": "@tea/kettle"}


class Repository:
    """One version of some files by path. `others` are paths that only another version has."""

    def __init__(self, files, others=()):
        self.files = {path: text if isinstance(text, str) else json.dumps(text) for path, text in files.items()}
        paths = {*files, *others}
        self.known = {posixpath.splitext(path)[0] for path in paths}
        self.known |= {path[:i] for path in paths for i, char in enumerate(path) if char == "/"}
        self.packages = jsimports.workspaces(
            {path: text for path, text in self.files.items() if path.endswith("package.json")})
        self.cache = {}

    def tiers(self, importer, spec):
        return jsimports.resolve(importer, spec, self.files.get, self.known.__contains__, self.packages, self.cache)

    def loads(self, importer, spec):
        """The file of this version that an import loads."""
        return next((path for tier in self.tiers(importer, spec) or () for path in tier if path in self.files), None)

    def branches(self, importer, spec, required=False):
        ref = jsimports.Ref(1, spec, (), False, required=required)
        return jsimports.branches(importer, ref, self.files.get, self.known.__contains__, self.packages, self.cache)


def package(exports, **files):
    """A monorepo with one package that has these exports."""
    return {"package.json": {"workspaces": ["packages/*"]}, "packages/kettle/package.json": {**TEA, "exports": exports}, **files}


class PackageEntryTests(unittest.TestCase):
    """What an import of a folder loads."""
    PLACES = (("", ".."), ("", "../"), ("packages/kettle/", "../packages/kettle"), ("packages/kettle/", "@tea/kettle"))

    def check(self, fields, present, expected):
        for folder, spec in self.PLACES:
            with self.subTest(fields=fields, spec=spec):
                files = {"package.json": {"workspaces": ["packages/*"]}, folder + "package.json": {**TEA, **fields}}
                files.update({folder + path: "" for path in present})
                self.assertEqual(Repository(files).loads("test/a.js", spec), expected and folder + expected)

    def test_main_names_a_file(self):
        for main in ("lib/start.js", "./lib/start.js", "lib/start", "./lib/../lib/start"):
            self.check({"main": main}, ["index.js", "lib/start.js"], "lib/start.js")
        self.check({"main": "lib/start.js"}, ["index.js", "lib/start.ts"], "lib/start.ts")

    def test_main_names_a_folder(self):
        for main in ("lib", "./lib", "lib/", "./lib/"):
            self.check({"main": main}, ["index.js", "lib/index.js"], "lib/index.js")
            self.check({"main": main}, ["index.js", "lib/index.js", "lib.js"], "lib.js")
        self.check({"main": "lib.v2"}, ["index.js", "lib.v2/index.js"], "lib.v2/index.js")

    def test_main_that_leads_nowhere(self):
        for main in ("lib/start.js", "lib", "", ".", "./", "../..", "/lib", 3, None, ["lib/start.js"]):
            self.check({"main": main}, ["index.js", "other.js"], "index.js")
            self.check({"main": main}, ["other.js"], None)
        self.check({}, ["index.js", "lib/index.js"], "index.js")

    def test_entry_for_types_or_bundlers(self):
        self.check({"types": "src", "main": "dist"}, ["src/index.ts", "index.js"], "src/index.ts")
        self.check({"module": "esm", "main": "cjs/index.js"}, ["esm/index.js", "cjs/index.js"], "esm/index.js")

    def test_text_that_is_no_manifest(self):
        for text in ("", "{", "[]", '"lib"'):
            self.assertEqual(Repository({"package.json": text, "index.js": "", "lib/index.js": ""}).loads("test/a.js", ".."),
                             "index.js")

    def test_entry_that_moves(self):
        before = Repository({"package.json": {"main": "index.js"}, "index.js": ""}, ["lib/index.js"])
        after = Repository({"package.json": {"main": "lib/index.js"}, "lib/index.js": ""}, ["index.js"])
        self.assertEqual((before.loads("test/a.js", ".."), after.loads("test/a.js", "..")), ("index.js", "lib/index.js"))

    def test_other_imports_have_no_more_candidates(self):
        repository = Repository({"package.json": {"main": "lib"}, "src/b.js": "", "lib/index.js": ""})
        for spec, path in (("./b", "src/b"), ("./b.js", "src/b.js"), ("../lib", "lib")):
            self.assertEqual(repository.tiers("src/a.js", spec), jsimports.candidates(path))
        folder = "packages/kettle/"
        files = {"package.json": {"workspaces": ["packages/*"]}, folder + "package.json": {**TEA, "main": "dist/index.js"}}
        entry = jsimports.candidates(folder + "dist/index.js")[:-1]
        own = jsimports.candidates(folder[:-1])
        self.assertEqual(Repository(files).tiers("test/a.js", "@tea/kettle"), [*own[:-1], *entry, own[-1]])


class ExportsTests(unittest.TestCase):
    """Files that `exports` and `imports` of a package.json pick."""

    def check(self, exports, expected, spec="@tea/kettle/size", required=False, importer="app/a.mjs", **files):
        with self.subTest(exports=exports, required=required):
            found = Repository(package(exports, **files)).branches(importer, spec, required)
            self.assertEqual([(path.removeprefix("packages/kettle/"), certain) for path, certain in found], expected)

    def test_any_entry_of_an_array_may_supply_the_file(self):
        self.check({"./*": ["./src/*.tsx", "./src/*.ts"]}, [("src/size.tsx", False), ("src/size.ts", False)])
        self.check({"./*": {"import": ["./a/*.js", "./b/*.js"], "require": "./c/*.js"}},
                   [("a/size.js", False), ("b/size.js", False)])
        self.check({"./*": [{"import": "./a/*.js"}, "./b/*.js"]}, [("a/size.js", False), ("b/size.js", False)])
        self.check({"./*": [["./a/*.js", "./b/*.js"], "./c/*.js"]},
                   [("a/size.js", False), ("b/size.js", False), ("c/size.js", False)])
        self.check({"./*": {"node": ["./a/*.js", "./b/*.js"], "default": "./c/*.js"}},
                   [("a/size.js", False), ("b/size.js", False), ("c/size.js", True)])

    def test_array_with_one_entry_that_counts(self):
        for array in (["./a/*.js"], ["a", "./a/*.js"], [None, "./a/*.js"], [{"require": "./b/*.js"}, "./a/*.js"],
                      [[], {}, {"import": "./a/*.js"}]):
            self.check({"./*": array}, [("a/size.js", True)])
        for array in ([], ["a", "b"], [None]):
            self.check({"./*": array}, [])

    def test_conditions_without_an_array(self):
        both = {"./*": {"import": "./a/*.js", "require": "./b/*.js"}}
        self.check(both, [("a/size.js", True)])
        self.check(both, [("b/size.js", True)], required=True, importer="app/a.cjs")
        self.check({"./*": {"node": "./a/*.js", "default": "./b/*.js"}}, [("a/size.js", True), ("b/size.js", True)])

    def test_array_of_types(self):
        source = {"packages/kettle/src/size.ts": ""}
        types = {"./*": {"types": ["./src/*.ts", "./src/*.tsx"], "default": "./dist/*.js"}}
        self.check(types, [("src/size.ts", False), ("src/size.tsx", False)], **source)
        self.check({"./*": {"types": "./src/*.ts", "default": "./dist/*.js"}}, [("src/size.ts", True)], **source)
        self.check({"./*": {"import": {"types": "./src/*.ts", "default": "./dist/*.js"}}}, [("src/size.ts", True)], **source)
        self.check(types, [("dist/size.js", True)])

    def test_file_of_any_entry_is_found(self):
        for exports in ({"./*": ["./src/*.tsx", "./src/*.ts"]}, {"./*": [{"import": "./src/*.tsx"}, "./src/*.ts"]}):
            for name in ("size.ts", "size.tsx"):
                files = package(exports, **{"packages/kettle/src/" + name: ""})
                self.assertEqual(Repository(files).loads("app/a.ts", "@tea/kettle/size"), "packages/kettle/src/" + name)


class CompilerOptionTests(unittest.TestCase):
    """Names that tsconfig.json or jsconfig.json places."""

    def options(self, **options):
        return {"compilerOptions": options}

    def test_name_of_a_module_that_node_has(self):
        for config in (self.options(baseUrl="src"), self.options(baseUrl="src", paths={"*": ["*"]}),
                       self.options(paths={"*": ["src/*"]})):
            for spec, path in (("events", "src/events/index.ts"), ("util", "src/util.ts"), ("fs/promises", "src/fs/promises.ts")):
                with self.subTest(config=config, spec=spec):
                    self.assertEqual(Repository({"tsconfig.json": config, path: ""}).loads("src/a.ts", spec), path)
                    self.assertIsNone(Repository({"tsconfig.json": config}, [path]).tiers("src/a.ts", spec))

    def test_name_that_only_looks_like_one_of_node(self):
        config = self.options(baseUrl="src")
        for spec, path in (("events/bus", "src/events/bus.ts"), ("constants/routes", "src/constants/routes.ts"),
                           ("utils", "src/utils.ts"), ("path/to", "src/path/to/index.ts")):
            with self.subTest(spec=spec):
                tiers = Repository({"tsconfig.json": config}, [path]).tiers("src/a.ts", spec)
                self.assertIn(path, [path for tier in tiers for path in tier])

    def test_names_that_node_has(self):
        for spec in ("fs", "fs/promises", "path/posix", "util/types", "stream/web", "assert/strict", "timers/promises"):
            self.assertTrue(jsimports.built_in(spec), spec)
        for spec in ("util/date", "events/", "fs-extra", "constants/routes", "path/to", "react", "", ".", "./fs"):
            self.assertFalse(jsimports.built_in(spec), spec)

    def test_inherited_paths_start_at_the_base_of_the_child(self):
        base = self.options(baseUrl=".", paths={"@lib/*": ["lib/*"]})
        files = {"config/base.json": base, "config/lib/a.ts": "", "app/lib/a.ts": "", "lib/a.ts": ""}
        for base_url, expected in ((".", "app/lib/a.ts"), ("./", "app/lib/a.ts"), ("..", "lib/a.ts"), (None, "config/lib/a.ts")):
            with self.subTest(base_url=base_url):
                own = self.options(baseUrl=base_url) if base_url else {}
                config = {"app/tsconfig.json": {"extends": "../config/base.json", **own}}
                self.assertEqual(Repository({**files, **config}).loads("app/a.ts", "@lib/a"), expected)

    def test_paths_without_a_base(self):
        files = {"config/base.json": self.options(paths={"@lib/*": ["./lib/*"]}), "config/lib/a.ts": "", "app/lib/a.ts": "",
                 "app/tsconfig.json": {"extends": "../config/base.json"}}
        self.assertEqual(Repository(files).loads("app/a.ts", "@lib/a"), "config/lib/a.ts")
        files["app/tsconfig.json"] = {"extends": "../config/base.json", **self.options(paths={"@lib/*": ["./lib/*"]})}
        self.assertEqual(Repository(files).loads("app/a.ts", "@lib/a"), "app/lib/a.ts")

    def test_base_and_paths_from_different_parents(self):
        files = {"one.json": self.options(baseUrl="src"), "two/paths.json": self.options(paths={"@lib/*": ["lib/*"]}),
                 "src/lib/a.ts": "", "two/lib/a.ts": ""}
        for parents in (["./one.json", "./two/paths.json"], ["./two/paths.json", "./one.json"]):
            with self.subTest(parents=parents):
                repository = Repository({**files, "tsconfig.json": {"extends": parents}})
                self.assertEqual(repository.loads("a.ts", "@lib/a"), "src/lib/a.ts")

    def test_later_settings_win(self):
        files = {"one.json": self.options(baseUrl="one", paths={"#a": ["a"]}), "two.json": self.options(baseUrl="two"),
                 "one/a.ts": "", "two/a.ts": "", "three/a.ts": "", "three/b.ts": ""}
        for config, expected in (({"extends": ["./one.json", "./two.json"]}, "two/a.ts"),
                                 ({"extends": ["./two.json", "./one.json"]}, "one/a.ts"),
                                 ({"extends": "./one.json", **self.options(baseUrl="three")}, "three/a.ts"),
                                 ({"extends": "./one.json", **self.options(baseUrl="three", paths={"#a": ["b"]})},
                                  "three/b.ts")):
            with self.subTest(config=config):
                self.assertEqual(Repository({**files, "tsconfig.json": config}).loads("a.ts", "#a"), expected)

    def test_aliases_without_a_wildcard(self):
        files = {"config/base.json": json.dumps(self.options(baseUrl=".", paths={"@core": ["src/core.ts"]})),
                 "app/tsconfig.json": json.dumps({"extends": "../config/base.json", **self.options(baseUrl=".")})}
        self.assertEqual(jsimports.exact_aliases("config/base.json", files.get), {"@core": ["config/src/core.ts"]})
        self.assertEqual(jsimports.exact_aliases("app/tsconfig.json", files.get), {"@core": ["app/src/core.ts"]})


class ExactAliasTests(unittest.TestCase):
    def test_exact_key_wins_regardless_of_order(self):
        for exact_first in (False, True):
            paths = [("@core*", ["./old.ts"]), ("@core", ["./new.ts"])]
            imports = [("#core*", {"default": "./old.js"}), ("#core", {"default": "./new.js"})]
            exports = [("./core*", {"default": "./old.js"}), ("./core", {"default": "./new.js"})]
            if exact_first:
                paths.reverse()
                imports.reverse()
                exports.reverse()
            with self.subTest(alias="paths", exact_first=exact_first):
                repo = Repository({"tsconfig.json": {"compilerOptions": {"paths": dict(paths)}},
                                   "old.ts": "", "new.ts": ""})
                self.assertEqual(repo.loads("app.ts", "@core"), "new.ts")
                self.assertEqual(repo.loads("app.ts", "@core-extra"), "old.ts")
                wildcard = Repository({"tsconfig.json": {"compilerOptions": {"paths": {"@core*": ["./old.ts"]}}},
                                       "old.ts": ""})
                self.assertEqual(wildcard.loads("app.ts", "@core"), "old.ts")
            with self.subTest(alias="imports", exact_first=exact_first):
                repo = Repository({"package.json": {"type": "module", "imports": dict(imports)},
                                   "old.js": "", "new.js": ""})
                self.assertEqual(repo.loads("app.mjs", "#core"), "new.js")
                self.assertEqual(repo.loads("app.mjs", "#core-extra"), "old.js")
                self.assertEqual(repo.branches("app.mjs", "#core"), [("new.js", True)])
            with self.subTest(alias="exports", exact_first=exact_first):
                repo = Repository(package(dict(exports), **{"packages/kettle/old.js": "",
                                                           "packages/kettle/new.js": ""}))
                self.assertEqual(repo.loads("app.mjs", "@tea/kettle/core"), "packages/kettle/new.js")
                self.assertEqual(repo.loads("app.mjs", "@tea/kettle/core-extra"), "packages/kettle/old.js")
                self.assertEqual(repo.branches("app.mjs", "@tea/kettle/core"), [("packages/kettle/new.js", True)])


class NodeWildcardTests(unittest.TestCase):
    def test_package_patterns_require_a_nonempty_match(self):
        for trailer in ("", ".js"):
            # Compiler paths permit the empty match, including before a suffix.
            with self.subTest(alias="paths", trailer=trailer):
                repo = Repository({"tsconfig.json": {"compilerOptions": {"paths": {"@core*" + trailer: ["./old.ts"]}}},
                                   "old.ts": ""})
                self.assertEqual(repo.loads("app.ts", "@core" + trailer), "old.ts")
                self.assertEqual(repo.loads("app.ts", "@core-extra" + trailer), "old.ts")
            with self.subTest(alias="imports", trailer=trailer):
                imports = {"#core*" + trailer: {"default": "./old.js"}}
                repo = Repository({"package.json": {"type": "module", "imports": imports}, "old.js": ""})
                self.assertEqual(repo.tiers("app.mjs", "#core" + trailer), "alias")
                self.assertEqual(repo.branches("app.mjs", "#core" + trailer), [])
                self.assertEqual(repo.loads("app.mjs", "#core-extra" + trailer), "old.js")
                self.assertEqual(repo.branches("app.mjs", "#core-extra" + trailer), [("old.js", True)])
            with self.subTest(alias="exports", trailer=trailer):
                exports = {"./core*" + trailer: {"default": "./old.js"}}
                repo = Repository(package(exports, **{"packages/kettle/old.js": ""}))
                self.assertIsNone(repo.tiers("app.mjs", "@tea/kettle/core" + trailer))
                self.assertEqual(repo.branches("app.mjs", "@tea/kettle/core" + trailer), [])
                self.assertEqual(repo.loads("app.mjs", "@tea/kettle/core-extra" + trailer), "packages/kettle/old.js")
                self.assertEqual(repo.branches("app.mjs", "@tea/kettle/core-extra" + trailer), [("packages/kettle/old.js", True)])

    def test_equal_prefix_prefers_longer_package_suffix(self):
        for specific_first in (False, True):
            paths = [("@core*", ["./generic.ts"]), ("@core*.js", ["./specific.ts"])]
            imports = [("#core*", {"default": "./generic.js"}), ("#core*.js", {"default": "./specific.js"})]
            exports = [("./core*", {"default": "./generic.js"}), ("./core*.js", {"default": "./specific.js"})]
            if specific_first:
                paths.reverse()
                imports.reverse()
                exports.reverse()
            with self.subTest(alias="paths", specific_first=specific_first):
                repo = Repository({"tsconfig.json": {"compilerOptions": {"paths": dict(paths)}},
                                   "generic.ts": "", "specific.ts": ""})
                self.assertEqual(repo.loads("app.ts", "@core-extra.js"), "specific.ts" if specific_first else "generic.ts")
            with self.subTest(alias="imports", specific_first=specific_first):
                repo = Repository({"package.json": {"type": "module", "imports": dict(imports)},
                                   "generic.js": "", "specific.js": ""})
                self.assertEqual(repo.loads("app.mjs", "#core-extra.js"), "specific.js")
                self.assertEqual(repo.branches("app.mjs", "#core-extra.js"), [("specific.js", True)])
                self.assertEqual(repo.loads("app.mjs", "#core-extra.txt"), "generic.js")
                self.assertEqual(repo.loads("app.mjs", "#core.js"), "generic.js")
            with self.subTest(alias="exports", specific_first=specific_first):
                repo = Repository(package(dict(exports), **{"packages/kettle/generic.js": "",
                                                           "packages/kettle/specific.js": ""}))
                self.assertEqual(repo.loads("app.mjs", "@tea/kettle/core-extra.js"), "packages/kettle/specific.js")
                self.assertEqual(repo.branches("app.mjs", "@tea/kettle/core-extra.js"), [("packages/kettle/specific.js", True)])
                self.assertEqual(repo.loads("app.mjs", "@tea/kettle/core-extra.txt"), "packages/kettle/generic.js")
                self.assertEqual(repo.loads("app.mjs", "@tea/kettle/core.js"), "packages/kettle/generic.js")


class WorkspaceTests(unittest.TestCase):
    def members(self, globs, *folders):
        manifests = {f"{folder}/package.json": json.dumps({"name": folder}) for folder in folders}
        return sorted(jsimports.workspaces({"package.json": json.dumps({"workspaces": globs}), **manifests}))

    def test_globs(self):
        folders = ("packages", "packages/a", "packages/a/b", "packages/a/test", "packages/a/test/b", "apps/web", "apps/web-old",
                   "tools")
        for globs, expected in (
                (["packages/*"], ["packages/a"]), (["./packages/*/"], ["packages/a"]), (["packages/a"], ["packages/a"]),
                (["packages/**"], list(folders[:5])), (["packages/**/b"], ["packages/a/b", "packages/a/test/b"]),
                (["packages/**/a"], ["packages/a"]), (["**/b"], ["packages/a/b", "packages/a/test/b"]),
                (["**"], sorted(folders)), (["**/**/b", "tools"], ["packages/a/b", "packages/a/test/b", "tools"]),
                (["apps/web*"], ["apps/web", "apps/web-old"]), (["apps/*-old"], ["apps/web-old"]),
                (["*/*e*-*d"], ["apps/web-old"]),
                (["packages/**", "!**/test/**"], ["packages", "packages/a", "packages/a/b"]),
                (["packages/**", "!packages/a/*"], ["packages", "packages/a", "packages/a/test/b"]),
                (["packages"], ["packages"]), (["pack"], []), (["packages/*/*/*/*"], []), ([""], []), (["a/b/c"], [])):
            with self.subTest(globs=globs):
                self.assertEqual(self.members(globs, *folders), sorted(expected))


class OptionalTests(unittest.TestCase):
    def optional(self, source, path="a.js"):
        """The imports that the code around them may do without."""
        return [ref.spec for ref in jsimports.parse(path, source).refs if ref.optional]

    def test_name_of_a_check_that_is_not_called(self):
        for source in ("const access = require('./access');", "const exists = require('./exists'), a = require('./a');",
                       "module.exports = { access: require('./access'), users: require('./users') };",
                       "module.exports = { exists, users: require('./users') };", "use('/a', access, require('./users'));",
                       "const list = ['access', require('./users')];", "run('exists') || require('./users');",
                       "const { access } = require('./access');", "access = import('./access');",
                       "const found = existsSync(p);\nif (a === 'found') { require('./users'); }",
                       "const found = existsSync(p);\nmodule.exports = { found, users: require('./users') };",
                       "export const routes = { access: () => import('./access'), users: () => import('./users') };"):
            with self.subTest(source=source):
                self.assertEqual(self.optional(source), [])

    def test_definition_of_a_function_named_like_a_check(self):
        for source in ("function exists(id) { return require('./a'); }", "class A { async access(id) { return import('./a'); } }",
                       "module.exports = { exists(id) { return require('./a'); } };",
                       "const a = { exists: function (id) { return require('./a'); } };"):
            with self.subTest(source=source):
                self.assertEqual(self.optional(source), [])

    def test_call_that_asks_for_the_file(self):
        for source in ("if (existsSync('./a.js')) require('./a');", "if (fs.existsSync('./a.js')) { require('./a'); }",
                       "if (!fs.existsSync(p)) { b(); } else { require('./a'); }", "fs.existsSync(p) && require('./a');",
                       "const a = fs.existsSync(p) ? require('./a') : {};",
                       "if (x && (await pathExists(p))) { await import('./a'); }",
                       "access(p).then(() => require('./a'), () => null);", "if (exists(join(a, 'b'))) { require('./a'); }",
                       "while (fs.statSync(p).isFile()) { require('./a'); }"):
            with self.subTest(source=source):
                self.assertEqual(self.optional(source), ["./a"])

    def test_answer_kept_in_a_variable(self):
        for source in ("const exists = fs.existsSync(p);\nif (exists) { require('./a'); }",
                       "const exists = fs.existsSync(p);\nif (!exists) { b(); } else { require('./a'); }",
                       "const ok: boolean = await pathExists(p);\nconst a = ok ? require('./a') : null;",
                       "let found;\nfound = b || fs.existsSync(p);\nfound && require('./a');"):
            with self.subTest(source=source):
                self.assertEqual(self.optional(source), ["./a"])

    def test_block_or_handler_that_copes(self):
        for source in ("try { require('./a'); } catch (e) {}", "try { if (b) { require('./a'); } } catch (e) {}",
                       "import('./a').catch(() => null);", "import('./a').then(b).catch(c);", "import('./a').then(b, c);",
                       "import('./a').then((a) => { b(a, 1); }).finally(c).catch(d);",
                       "import('./a').then(() => { " + "b(); " * 3000 + "}).catch(c);"):
            with self.subTest(source=source[:60]):
                self.assertEqual(self.optional(source), ["./a"])
        for source in ("try { b(); } catch (e) { require('./a'); }", "try { b(); } finally { require('./a'); }",
                       "try { b(); } catch (e) {}\nrequire('./a');", "import('./a').then(b);", "import('./a').then(b,);",
                       "import('./a').then((a, b) => c(a, b));", "import('./a').finally(b, c);",
                       "import('./a').then(b('(', ','));",
                       "{ try { b(); } catch {} { require('./a'); } }"):
            with self.subTest(source=source):
                self.assertEqual(self.optional(source), [])


class ExportedNameTests(unittest.TestCase):
    def check(self, cases, path="a.ts"):
        for source, expected in cases.items():
            with self.subTest(source=source):
                found = jsimports.parse(path, source)
                self.assertEqual((sorted(found.names), found.open), (sorted(expected or ()), expected is None))

    def test_declarations(self):
        self.check({
            "export const a = 1, b = f(x, y), c = { d: 1, e }, g = [h, i];": ["a", "b", "c", "g"],
            "export let a: Map<string, number>, b = 2\nc()": ["a", "b"], "export var a = (1, 2)\nexport let b": ["a", "b"],
            "export const a = () => { const b = 1, c = 2; }, d = `${e, f}`;": ["a", "d"],
            "export const { a, b } = c;": None, "export const a = 1, [b] = c;": None,
            "export const a = ')', b = '(';": ["a", "b"], "export const a = f(": ["a"], "export const a = 1)": ["a"],
            "export const a = await import('./b'), c = 1;": ["a", "c"]})

    def test_clauses(self):
        self.check({
            "export { a, b as c, type D, type E as F } from './b';": ["a", "c", "D", "F"], "export {};": [],
            "export { a\n  , b };\nexport { c };": ["a", "b", "c"], "export * as a from './b';": ["a"]})
        self.assertEqual(jsimports.parse("a.ts", "import { a, type B as C, default as d } from './b';").refs[0].names,
                         ("a", "B", "default"))

    def test_clause_that_is_never_closed(self):
        for source in ("export { a", "export { a, { b } from './b';", "import { a { b } from './b';", "export {", "import {"):
            with self.subTest(source=source):
                self.assertEqual(jsimports.parse("a.ts", source).refs, [])

    def test_commonjs(self):
        self.check({
            "module.exports = { a, b: 1, 'c': f(x, y), d() { return { e: 1 }; }, get g() { return 1; }, async h() {} };":
                ["a", "b", "c", "d", "default", "g", "h"],
            "module.exports = { a: ',', b: module.exports = { c: 1 } };": ["a", "b", "c", "default"],
            "module.exports = {};": ["default"], "exports.a = 1; exports.b = { c: 1 };": ["a", "b", "default"],
            "module.exports = { get: 1, set, async };": ["async", "default", "get", "set"]}, "a.js")
        for source in ("module.exports = { ...a };", "module.exports = { [a]: 1 };", "module.exports = { a",
                       "module.exports = a;"):
            with self.subTest(source=source):
                self.assertTrue(jsimports.parse("a.js", source).open)


class CostTests(unittest.TestCase):
    """Text that is made to be slow."""

    def finishes(self, run, *arguments):
        started = time.process_time()
        found = run(*arguments)
        self.assertLess(time.process_time() - started, 1)
        return found

    def test_source_that_repeats_itself(self):
        size = 30_000
        for piece, tail in (("export{", ""), ("import{", ""), ("import a,{", ")"), ("export{a\n", ""),
                            ("export type{type a\n", ""), ("export let(\n", ""), ("export let a=[\n", "]"),
                            ("module.exports={", ""), ("module.exports={a:", "}"),
                            ("{a", ""), ("{a", "}"), ("${", ""), ("import('a').then(", ""), ("import('a').then(", ")"),
                            ("import('a').then(b).", ""), ("if(exists(a)){", "}"), ("exists(", ")"), ("a,require(", ")"),
                            ("const{a}=require('a'),", "")):
            count = size // len(piece + tail)
            with self.subTest(piece=piece, tail=tail):
                self.finishes(jsimports.parse, "a.js", piece * count + tail * count)

    def test_configuration_that_repeats_itself(self):
        for piece in ("/* ", '\\"', '"\\', '"', "//", ", ", "[", '{"a":', '"a', "/*/"):
            with self.subTest(piece=piece):
                self.finishes(jsimports.load_jsonc, piece * (16_000 // len(piece)))

    def test_configuration_that_extends_itself(self):
        files, reads = {"b.json": '{"compilerOptions": {"baseUrl": "src"}}'}, []
        files["tsconfig.json"] = json.dumps({"extends": ["./tsconfig.json", "./b.json"] * 4,
                                             "references": [{"path": "./b.json"}] * 9})

        def read(path):
            reads.append(path)
            return files.get(path)

        tiers = jsimports.resolve("a.ts", "lib/a", read, {"src/lib"}.__contains__, {}, {})
        self.assertEqual(tiers, jsimports.candidates("src/lib/a"))
        self.assertLess(len(reads), 20)

    def test_long_chain_of_configurations(self):
        files = {f"{i}.json": json.dumps({"extends": f"./{i + 1}.json"}) for i in range(3000)}
        files["tsconfig.json"] = '{"extends": "./0.json", "compilerOptions": {"baseUrl": "src"}}'
        self.assertEqual(Repository(files, ["src/a.ts"]).tiers("b.ts", "a"), jsimports.candidates("src/a"))

    def test_glob_with_many_wildcards(self):
        deep = "a/" * 40 + "a"
        for glob, folder in (("**/" * 8 + "x", deep), ("**/a/" * 8 + "x", deep), ("*a" * 8 + "b", "a" * 60)):
            with self.subTest(glob=glob):
                files = {"package.json": json.dumps({"workspaces": [glob]}), folder + "/package.json": '{"name": "a"}'}
                self.assertEqual(self.finishes(jsimports.workspaces, files), {})


class OutsidePackageTests(unittest.TestCase):
    def test_lock_file_that_gets_a_package_from_a_registry(self):
        outside = (
            '{"packages": {"node_modules/@a/b": {"version": "1.2.0", "resolved": "https://registry.npmjs.org/@a/b/-/b-1.2.0.tgz"}}}',
            '{"packages": {"apps/web/node_modules/@a/b": {\n "version": "1.2.0",\n "integrity": "sha512-x", "dependencies": {"c": "1"}}}}',
            '{"lockfileVersion": 1, "dependencies": {"@a/b": {"version": "1.2.0", "integrity": "sha512-x"}}}',
            '# yarn lockfile v1\n\n"@a/b@^1.0.0", "@a/b@^1.1.0":\n  version "1.2.0"\n', '"@a/b@*":\n  version "1.2.0"\n',
            '"@a/b@npm:^1.0.0":\n  version: 1.2.0\n', "packages:\n\n  '@a/b@1.2.0':\n    resolution: {integrity: sha512-x}\n",
            "packages:\n\n  /@a/b@1.2.0:\n    dev: false\n", "packages:\n\n  /@a/b/1.2.0:\n    dev: false\n",
            '{"packages": {"@a/b": ["@a/b@1.2.0", "", {}, "sha512-x"]}}')
        for text in outside:
            with self.subTest(text):
                self.assertTrue(jsimports.locked(text, "@a/b"))
                self.assertFalse(jsimports.locked(text, "b"))
                self.assertFalse(jsimports.locked(text, "@a/b-c"))

    def test_lock_file_that_links_a_package_of_the_repository(self):
        for text in ('{"packages": {"node_modules/@a/b": {"resolved": "packages/b", "link": true}, "packages/b": {"name": "@a/b", "version": "1.0.0"}}}',
                     '{"packages": {"": {"dependencies": {"@a/b": "^1.0.0"}}}}', '{"dependencies": {"@a/b": {"version": "file:packages/b"}}}',
                     '"@a/b@workspace:*, @a/b@workspace:packages/b":\n  version: 0.0.0-use.local\n',
                     "importers:\n  apps/web:\n    dependencies:\n      '@a/b':\n        specifier: workspace:*\n        version: link:../../packages/b\n",
                     '{"packages": {"@a/b": ["@a/b@workspace:packages/b"]}}', '"@a/b@file:packages/b":\n  version "1.0.0"\n'):
            with self.subTest(text):
                self.assertFalse(jsimports.locked(text, "@a/b"))

    def test_folders_that_workspaces_cover(self):
        covers = jsimports.workspace_folders({"package.json": '{"workspaces": {"packages": ["packages/*", "!packages/old"]}}',
                                              "web/pnpm-workspace.yaml": "packages:\n  - 'libs/**'\n"})
        self.assertEqual([folder for folder in ("packages/a", "packages/a/b", "packages/old", "libs/a", "web/libs/a/b", "") if covers(folder)],
                         ["packages/a", "web/libs/a/b"])

    def test_dependencies(self):
        self.assertEqual(jsimports.dependencies('{"dependencies": {"a": "1"}, "peerDependencies": {"a": "*", "b": "2"}, "devDependencies": []}'),
                         {"a": "1", "b": "2"})
        self.assertEqual(jsimports.dependencies("[]"), {})


if __name__ == "__main__":
    unittest.main()
