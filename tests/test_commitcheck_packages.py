import json
import unittest

from test_commitcheck_references import ReferenceTests

ROOT = {"package.json": '{"workspaces": ["libs/*", "packages/*", "apps/*", "lib/*"]}\n'}


def package(name, **fields):
    return json.dumps({"name": name, **fields}) + "\n"


class BranchTests(ReferenceTests):
    """Conditional exports: which file an import or a require() loads."""

    def tokens(self, exports, **files):
        return {**ROOT, "libs/tokens/package.json": package("@o/tokens", exports=exports),
                **{"libs/tokens/" + name.replace("_", "."): text for name, text in files.items()}}

    def test_fallback_after_import_is_not_certain(self):
        head = self.tokens({"import": "./index.mjs", "default": "./index.cjs"},
                           index_mjs="export const space = 1, legacy = 2;\n", index_cjs="exports.space = 1;\nexports.legacy = 2;\n")
        page = {"apps/web/page.tsx": "import { legacy } from '@o/tokens';\n"}
        self.case({**head, **page}, {"libs/tokens/index.cjs": "exports.space = 1;\n"}, {})

    def test_untracked_fallback_is_a_note(self):
        for first in ("import", "require"):
            with self.subTest(first):
                self.setUp()
                head = self.tokens({first: "./index.mjs", "default": "./index.cjs"}, index_mjs="export const space = 1;\n")
                self.case(head, {"apps/web/page.tsx": "import { space } from '@o/tokens';\n"}, {"libs/tokens/index.cjs": "x\n"})
                self.assertEqual(self.notes(), [("libs/tokens/index.cjs", "ambiguous")])

    def test_fallback_that_nothing_reaches(self):
        head = self.tokens({"import": "./index.mjs", "require": "./index.cjs", "default": "./index.js"},
                           index_mjs="export const space = 1;\n", index_cjs="exports.space = 1;\n")
        self.case(head, {"apps/web/page.tsx": "import { space } from '@o/tokens';\n"}, {"libs/tokens/index.js": "x\n"})
        self.assertEqual(self.notes(), [])

    def test_name_lost_by_the_branch_of_another_environment(self):
        head = self.tokens({"node": {"import": "./node.mjs", "require": "./node.cjs"}, "default": "./browser.js"},
                           node_mjs="export const space = 1;\n", node_cjs="exports.space = 1;\n",
                           browser_js="export const space = 1;\n")
        self.case({**head, "apps/cli/run.ts": "import { space } from '@o/tokens';\n"},
                  {"libs/tokens/browser.js": "export const size = 1;\n"}, {})

    def test_require_in_a_package_of_modules(self):
        head = self.tokens({"import": "./index.mjs", "require": "./index.cjs"}, index_cjs="exports.space = 1;\n")
        config = "const tokens = require('@o/tokens');\nmodule.exports = { space: tokens.space };\n"
        self.case({**head, "apps/web/package.json": '{"type": "module"}\n'}, {"apps/web/tailwind.config.cjs": config},
                  {"libs/tokens/index.mjs": "export const space = 1;\n"})
        self.assertEqual(self.notes(), [])

    def test_import_call_in_a_commonjs_file(self):
        head = self.tokens({"import": "./index.mjs", "require": "./index.cjs"}, index_mjs="export const space = 1;\n")
        self.case(head, {"apps/web/load.cts": "export const load = () => import('@o/tokens');\n"}, {"libs/tokens/index.cjs": "x\n"})
        self.assertEqual(self.notes(), [("libs/tokens/index.cjs", "ambiguous")])
        self.git("rm", "-qf", "apps/web/load.cts")
        self.stage({"apps/web/load.cts": "import { space } from '@o/tokens';\n"})
        self.assertEqual(self.warnings(), [("libs/tokens/index.cjs", "untracked", "apps/web/load.cts", 1)])

    def test_branch_that_only_an_ignored_build_has(self):
        for exports, source in (({"development": "./src/index.ts", "default": "./dist/index.js"}, "src/index.ts"),
                                ({"node": "./src/node.js", "default": "./dist/browser.js"}, "src/node.js")):
            with self.subTest(exports):
                self.setUp()
                self.case({".gitignore": "dist/\n", **self.tokens(exports), "libs/tokens/" + source: "export const a = 1, b = 2;\n",
                           "apps/web/page.mjs": "import { b } from '@o/tokens';\n"},
                          {"libs/tokens/" + source: "export const a = 1;\n"}, {},
                          ("libs/tokens/" + source, "broken", "apps/web/page.mjs", 1))

    def test_types_beside_an_ignored_build(self):
        head = {".gitignore": "dist/\n", **self.tokens({"types": "./src/main.ts", "default": "./dist/index.js"}),
                "libs/tokens/src/main.ts": "export const a = 1;\n"}
        self.case(head, {"apps/web/page.ts": "import { b } from '@o/tokens';\n"},
                  {"libs/tokens/src/main.ts": "export const a = 1, b = 2;\n"},
                  ("libs/tokens/src/main.ts", "unstaged", "apps/web/page.ts", 1))

    def test_deleted_branch_while_another_was_never_in_git(self):
        head = self.tokens({"node": "./node.js", "default": "./dist/browser.js"}, node_js="export const a = 1;\n")
        self.case({**head, "apps/web/page.mjs": "import { a } from '@o/tokens';\n"}, {"libs/tokens/node.js": None}, {},
                  ("libs/tokens/node.js", "broken", "apps/web/page.mjs", 1),
                  ("libs/tokens/node.js", "broken", "libs/tokens/package.json", 1))

    def test_branch_that_exists_nowhere(self):
        head = self.tokens({"import": "./index.mjs", "require": "./index.cjs"})
        self.case(head, {"apps/web/page.mjs": "import { a } from '@o/tokens';\n"}, {"libs/tokens/index.cjs": "exports.a = 1;\n"})

    def test_branches_of_a_pattern(self):
        head = self.tokens({"./*": {"import": "./esm/*.js", "require": "./cjs/*.js"}})
        self.case(head, {"apps/web/page.cjs": "const { a } = require('@o/tokens/size');\n"},
                  {"libs/tokens/esm/size.js": "export const a = 1;\n", "libs/tokens/cjs/size.js": "exports.a = 1;\n"},
                  ("libs/tokens/cjs/size.js", "untracked", "apps/web/page.cjs", 1))


class BuildOutputTests(ReferenceTests):
    """Workspace packages whose entry is a build that Git ignores."""
    HEAD = {".gitignore": "dist/\n", **ROOT, "packages/geo/package.json": package("@s/geo", main="dist/index.js")}

    def test_dotted_file_name(self):
        self.case({**self.HEAD, "packages/geo/src/user.module.ts": "export const UserModule = 1;\n"},
                  {"packages/geo/src/user.ts": "export const user = 1;\n",
                   "apps/api/app.ts": "import { UserModule } from '@s/geo/dist/user.module';\n"}, {})

    def test_package_in_a_folder_named_lib(self):
        self.case({".gitignore": "dist/\n", **ROOT, "lib/geo/package.json": package("@s/geo", main="dist/index.js"),
                   "lib/geo/src/index.ts": "export const area = 1;\n"},
                  {"apps/api/app.ts": "import { area } from '@s/geo';\n"}, {"src/geo.ts": "export const x = 1;\n"})
        self.assertEqual(self.notes(), [])

    def test_ignored_source_is_not_a_build(self):
        self.case({".gitignore": "lib/\n"}, {"test/a.ts": "import { x } from '../lib/utils';\n"},
                  {"lib/utils.ts": "export const x = 1;\n", "src/utils.ts": "export const y = 1;\n"})
        self.assertEqual(self.notes(), [("lib/utils.ts", "ignored")])

    def test_output_that_is_not_a_script(self):
        self.case({**ROOT, "packages/geo/package.json": package("@s/geo", exports={"./styles.css": "./dist/styles.css"})},
                  {"apps/web/app.ts": "import '@s/geo/styles.css';\n"}, {"packages/geo/src/styles.ts": "x\n"})
        self.assertEqual(self.notes(), [])

    def test_build_that_is_not_ignored_and_was_missing_before(self):
        test = "const { foo } = require('../lib/foo');\n"
        self.case({"package.json": "{}\n", "src/foo.js": "exports.foo = 1;\n", "test/foo.test.js": test},
                  {"test/foo.test.js": test + "foo();\n"},
                  {"lib/foo.js": "exports.foo = 1;\n"})
        self.assertEqual(self.notes(), [("lib/foo.js", "ambiguous")])

    def test_folder_with_scripts_in_git_is_not_a_build(self):
        head = {"package.json": "{}\n", "src/utils.js": "exports.a = 1;\n", "lib/log.js": "exports.b = 1;\n"}
        use = "const { c } = require('./lib/utils');\n"
        utils = {"lib/utils.js": "exports.c = 1;\n"}
        self.case(head, {"app.js": use}, utils, ("lib/utils.js", "untracked", "app.js", 1))
        self.setUp()
        self.case({**head, "app.js": use}, {"app.js": use + "c;\n"}, utils)
        self.assertEqual(self.notes(), [("lib/utils.js", "already-missing")])

    def test_one_output_folder_for_each_format(self):
        self.case({".gitignore": "dist/\n", **ROOT, "packages/geo/tsconfig.json": '{"compilerOptions": {"outDir": "dist"}}\n',
                   "packages/geo/package.json": package("@s/geo", main="dist/cjs/index.js")},
                  {"apps/api/app.ts": "import { area } from '@s/geo';\n"},
                  {"packages/geo/src/index.ts": "export const area = 1;\n", "packages/geo/dist/cjs/index.js": "x\n"},
                  ("packages/geo/src/index.ts", "untracked", "apps/api/app.ts", 1))

    def test_source_that_is_missing_like_its_build(self):
        settings = {"tsconfig.json": '{"compilerOptions": {"outDir": "lib", "rootDir": "src"}}\n'}
        for head, stage, built, source in (
                ({}, {"package.json": '{"main": "index.js"}\n'}, "index.js", "index.ts"),
                ({}, {"package.json": '{"main": "index.js", "types": "index.d.ts"}\n'}, "index.js", "index.ts"),
                (settings, {"package.json": '{"bin": "lib/cli.js"}\n'}, "lib/cli.js", "src/cli.ts"),
                ({}, {"src/main.ts": "import './util.js';\n"}, "src/util.js", "src/util.ts")):
            with self.subTest(built=built):
                self.setUp()
                self.case(head, stage, {built: "x\n", source: "export {};\n"}, (source, "untracked", *stage, 1))

    def test_deleted_source_of_a_build_is_a_note(self):
        self.case({**self.HEAD, "packages/geo/src/index.ts": "export const area = 1;\n",
                   "apps/api/app.ts": "import { area } from '@s/geo';\n"},
                  {"packages/geo/src/index.ts": None, "packages/geo/src/main.ts": "export const size = 1;\n"}, {})
        self.assertEqual(self.notes(), [("packages/geo/src/index.ts", "ambiguous")])


class MovedFileTests(ReferenceTests):
    def test_manifest_in_another_folder_names_what_is_gone(self):
        for path, text, gone in (
                ("packages/a/tsconfig.json", '{"extends": "../../tsconfig.base.json"}\n', "tsconfig.base.json"),
                ("packages/a/tsconfig.json", '{"references": [{"path": "../b"}]}\n', "packages/b/tsconfig.json"),
                ("packages/a/package.json", '{"scripts": {"build": "node ../../scripts/build.js"}}\n', "scripts/build.js"),
                ("packages/a/package.json", '{"scripts": {"build": "node ../../scripts/build"}}\n', "scripts/build.js")):
            with self.subTest(text=text):
                self.setUp()
                self.case({path: text, gone: "{}\n", "packages/c/tsconfig.json": "{}\n"}, {gone: None}, {},
                          (gone, "broken", path, 1))

    def test_reader_moved_away_from_its_file(self):
        script = "const fs = require('fs');\nconst path = require('path');\nfs.readFileSync(path.join(__dirname, 'page.html'));\n"
        for name, text in (("server.js", script), ("server.py", "from pathlib import Path\n\n"
                                                                "print((Path(__file__).parent / 'page.html').read_text())\n")):
            with self.subTest(name=name):
                self.setUp()
                self.commit({name: text, "page.html": "x\n", "src/README": "x\n"})
                self.git("mv", name, "src/" + name)
                self.assertEqual(self.warnings(), [("src/" + name, "broken", "src/" + name, 3)])
                self.git("mv", "page.html", "src/page.html")
                self.assertEqual(self.warnings(), [])


class MappingTests(ReferenceTests):
    """Names that package.json or tsconfig.json map to files, in one version only."""

    def test_name_that_npm_or_node_supplies(self):
        config = {"tsconfig.json": "{}\n", "package.json": '{"dependencies": {"@acme/ui": "1", "graphql": "16"}}\n'}
        for name, options, path in (("@acme/ui", '"paths": {"@acme/ui": ["./packages/ui/index.ts"]}', "packages/ui/index.ts"),
                                    ("util", '"baseUrl": "src"', "src/util.ts"), ("fs/promises", '"baseUrl": "src"', "src/fs/promises.ts"),
                                    ("graphql", '"baseUrl": "src"', "src/graphql/index.ts")):
            with self.subTest(name):
                self.setUp()
                self.case({**config, path: "export const x = 1;\n"}, {"app.ts": f"import {{ x }} from '{name}';\n"},
                          {"tsconfig.json": '{"compilerOptions": {' + options + "}}\n"})

    def test_entry_that_only_the_unstaged_manifest_of_the_package_has(self):
        self.case({**ROOT, "packages/ui/package.json": package("@s/ui", exports={".": "./index.js"}),
                   "packages/ui/index.js": "export const a = 1;\n", "packages/ui/button.js": "export const b = 1;\n"},
                  {"apps/web/app.js": "import { b } from '@s/ui/button';\n"},
                  {"packages/ui/package.json": package("@s/ui", exports={".": "./index.js", "./button": "./button.js"})},
                  ("packages/ui/package.json", "unstaged", "apps/web/app.js", 1))

    def test_entry_beside_a_pattern(self):
        self.case({"package.json": '{"imports": {"#*": "./src/*.js"}}\n', "config/flags.js": "export const a = 1;\n"},
                  {"src/app.js": "import { a } from '#flags';\n"},
                  {"package.json": '{"imports": {"#*": "./src/*.js", "#flags": "./config/flags.js"}}\n'},
                  ("package.json", "unstaged", "src/app.js", 1))

    def test_exact_mapping_before_equal_prefix_wildcard(self):
        for language, spec, config in (("js", "#core", "package.json"),
                                       ("ts", "@core", "tsconfig.json")):
            new, old, importer = (f"{name}.{language}" for name in ("new", "old", "app"))
            source = "export const value = 1;\n"
            for exact_first in (False, True):
                entries = [(spec + "*", "./" + old), (spec, "./" + new)]
                if exact_first:
                    entries.reverse()
                mapping = dict(entries)
                data = ({"type": "module", "imports": mapping} if language == "js" else
                        {"compilerOptions": {"paths": {key: [path] for key, path in mapping.items()}}})
                for missing, present in ((new, old), (old, new)):
                    with self.subTest(language=language, exact_first=exact_first, missing=missing):
                        self.setUp()
                        expected = [(new, "untracked", importer, 1)] if missing == new else []
                        self.case({config: json.dumps(data), present: source},
                                  {importer: f"import {{ value }} from '{spec}';\n"},
                                  {missing: source}, *expected)
                        self.assertEqual(self.run_tool("--check").returncode, 0)


    def test_node_package_patterns_require_a_nonempty_match(self):
        for category in ("imports", "exports"):
            for trailer in ("", ".js"):
                for matched in ("", "-extra"):
                    with self.subTest(category=category, trailer=trailer, matched=matched):
                        self.setUp()
                        if category == "imports":
                            folder, spec = "", "#core" + matched + trailer
                            head = {"package.json": json.dumps({"type": "module", "imports": {
                                "#core*" + trailer: "./old.js"}})}
                        else:
                            folder, spec = "packages/ui/", "@s/ui/core" + matched + trailer
                            head = {**ROOT, folder + "package.json": package("@s/ui", exports={
                                "./core*" + trailer: "./old.js"})}
                        target, importer = folder + "old.js", folder + "app.js"
                        expected = [(target, "untracked", importer, 1)] if matched else []
                        self.case(head, {importer: f"import {{ value }} from '{spec}';\n"},
                                  {target: "export const value = 1;\n"}, *expected)
                        self.assertEqual(self.run_tool("--check").returncode, 0)

    def test_node_package_patterns_prefer_longer_suffix(self):
        source = "export const value = 1;\n"
        for category in ("imports", "exports"):
            for specific_first in (False, True):
                entries = [("core*", "./generic.js"), ("core*.js", "./specific.js")]
                if specific_first:
                    entries.reverse()
                for missing, present in (("specific.js", "generic.js"), ("generic.js", "specific.js")):
                    with self.subTest(category=category, specific_first=specific_first, missing=missing):
                        self.setUp()
                        if category == "imports":
                            folder, spec = "", "#core-extra.js"
                            head = {"package.json": json.dumps({"type": "module", "imports": {
                                "#" + key: value for key, value in entries}})}
                        else:
                            folder, spec = "packages/ui/", "@s/ui/core-extra.js"
                            head = {**ROOT, folder + "package.json": package("@s/ui", exports={
                                "./" + key: value for key, value in entries})}
                        importer = folder + "app.js"
                        expected = [(folder + missing, "untracked", importer, 1)] if missing == "specific.js" else []
                        self.case({**head, folder + present: source},
                                  {importer: f"import {{ value }} from '{spec}';\n"},
                                  {folder + missing: source}, *expected)
                        self.assertEqual(self.run_tool("--check").returncode, 0)


    def test_base_config_in_another_folder(self):
        base = '{"compilerOptions": {"baseUrl": "..", "paths": %s}}\n'
        self.case({"config/base.json": "{}\n", "config/tsconfig.base.json": base % "{}",
                   "app/tsconfig.json": '{"extends": "../config/tsconfig.base.json"}\n', "lib/a.ts": "export const a = 1;\n"},
                  {"app/main.ts": "import { a } from '@lib/a';\n"},
                  {"config/tsconfig.base.json": base % '{"@lib/*": ["lib/*"]}'},
                  ("config/tsconfig.base.json", "unstaged", "app/main.ts", 1))

    def test_compiler_paths_come_before_exports(self):
        head = {".gitignore": "dist/\n", **ROOT, "tsconfig.json": '{"compilerOptions": {"paths": {"@o/tokens": ["./libs/tokens/src/index.ts"]}}}\n',
                "libs/tokens/package.json": package("@o/tokens", exports={"import": "./dist/tokens.js", "require": "./dist/tokens.cjs"}),
                "libs/tokens/src/index.ts": "export const a = 1;\n", "apps/web/package.json": '{"type": "module"}\n'}
        self.case(head, {"apps/web/app.ts": "import { b } from '@o/tokens';\n"},
                  {"libs/tokens/src/index.ts": "export const a = 1, b = 2;\n"},
                  ("libs/tokens/src/index.ts", "unstaged", "apps/web/app.ts", 1))

    def test_absolute_paths_in_configuration(self):
        self.case({"tsconfig.json": '{"compilerOptions": {"paths": {"@/*": ["/src/*"]}}}\n'},
                  {"app.ts": "import { a } from '@/a';\n"}, {"src/b.ts": "x\n"})
        self.setUp()
        self.case({**ROOT, "libs/a/package.json": package("@o/a", main="/dist/index.js")},
                  {"apps/web/app.ts": "import { a } from '@o/a';\n"}, {"src/b.ts": "x\n"})


class PythonSupplierTests(ReferenceTests):
    def test_package_named_after_its_module(self):
        for module, requirement in (("github", "PyGithub==2.3"), ("kafka", "kafka-python"), ("gitlab", "python-gitlab>=4")):
            with self.subTest(module):
                self.setUp()
                self.case({"requirements.txt": requirement + "\n"}, {"sync.py": f"import {module}\n"}, {module + ".py": "x = 1\n"})
                self.assertEqual(self.notes(), [(module + ".py", "ambiguous")])

    def test_wrapper_around_a_declared_package(self):
        for module in ("mongo", "mysqlite"):
            with self.subTest(module):
                self.setUp()
                self.case({"requirements.txt": "pymongo\npytest\npymysql\n"}, {"sync.py": f"import {module}.db\n"},
                          {module + "/db.py": "x = 1\n"}, (module + "/db.py", "untracked", "sync.py", 1))

    def test_py_prefixed_requirement_does_not_supply_a_namespace(self):
        self.case({"requirements.txt": "pysupplyprobe\n"}, {"sync.py": "import supplyprobe.db\n"},
                  {"supplyprobe/db.py": "x = 1\n"}, ("supplyprobe/db.py", "untracked", "sync.py", 1))

    def test_local_test_package_is_not_the_pytest_distribution(self):
        self.case({"requirements.txt": "pytest\n", "test/__init__.py": ""}, {"sync.py": "import test.db\n"},
                  {"test/db.py": "x = 1\n"}, ("test/db.py", "untracked", "sync.py", 1))

    def test_namespace_cannot_shadow_a_standard_package(self):
        self.case({}, {"sync.py": "import email.db\n"}, {"email/db.py": "x = 1\n"})

    def test_namespace_package_at_the_top_of_its_project(self):
        project = {"libs/acme-redis/pyproject.toml": "[project]\nname = 'acme-redis'\n"}
        self.case({**project, "libs/acme-redis/acme/redis/__init__.py": "class Redis:\n    pass\n",
                   "requirements.txt": "redis\n", "app/main.py": "from redis import Redis\n"},
                  {"libs/acme-redis/acme/redis/__init__.py": "class Client:\n    pass\n"}, {})
        self.setUp()
        self.case({"core/pyproject.toml": "[project]\nname = 'a'\n", "core/tern/core/__init__.py": "",
                   "web/pyproject.toml": "[project]\nname = 'b'\n", "web/tern/web/__init__.py": ""},
                  {"web/tern/web/cookies.py": "from tern.core.signing import x\n"}, {"core/tern/core/signing.py": "x = 1\n"},
                  ("core/tern/core/signing.py", "untracked", "web/tern/web/cookies.py", 1))

    def test_folder_that_conftest_replaces(self):
        conftest = "import sys\nfrom pathlib import Path\n\nsys.path.append(str(Path(__file__).parents[1] / '%s'))\n"
        self.case({"tests/conftest.py": conftest % "old", "tests/test_foo.py": "import foo\n", "old/foo.py": "x = 1\n"},
                  {"tests/conftest.py": conftest % "new", "tests/test_foo.py": "import foo\n\nfoo.x\n"}, {"new/foo.py": "x = 1\n"},
                  ("new/foo.py", "untracked", "tests/test_foo.py", 1))


class UnlistedDependencyTests(ReferenceTests):
    """Packages from outside the repository that only the unstaged copy of a manifest lists."""

    def test_python_package(self):
        project = '[project]\nname = "x"\ndependencies = ["requests"%s]\n'
        for name, before, after in (
                ("requirements.txt", "requests==2.31\n", "requests==2.31\nopenpyxl==3.1\n"),
                ("requirements/base.txt", "requests\n", "requests\nopenpyxl\n"),
                ("dev-requirements.txt", "pytest\n", "pytest\nopenpyxl  # reports\n"),
                ("pyproject.toml", project % "", project % ', "openpyxl>=3.1"'),
                ("setup.cfg", "[options]\ninstall_requires =\n    requests\n", "[options]\ninstall_requires =\n    requests\n    openpyxl\n"),
                ("Pipfile", '[packages]\nrequests = "*"\n', '[packages]\nrequests = "*"\nopenpyxl = "*"\n')):
            with self.subTest(name):
                self.setUp()
                self.case({name: before}, {"app/export.py": "import os\n\nfrom openpyxl.styles import Font\n"}, {name: after},
                          (name, "unstaged", "app/export.py", 3))

    def test_wording(self):
        self.case({"requirements.txt": "requests\n"}, {"app.py": "from openpyxl import Workbook\n"}, {})
        self.write({"requirements.txt": "requests\nopenpyxl\n"})
        self.assertEqual([found["detail"] for found in self.report()["warnings"]], ["imports 'openpyxl'; only the unstaged copy lists it"])

    def test_other_code_that_does_not_count(self):
        adds = {"requirements.txt": "requests\nopenpyxl\n"}
        for name, other in (("examples/sheet.py", "import openpyxl\n"), ("app/old.py", "# openpyxl is slow\nx = 'openpyxl'\n"),
                            ("app/old.py", "try:\n    import openpyxl\nexcept ImportError:\n    pass\n")):
            with self.subTest(name, other=other):
                self.setUp()
                self.case({"requirements.txt": "requests\n", name: other}, {"app/new.py": "import openpyxl\n"}, adds,
                          ("requirements.txt", "unstaged", "app/new.py", 1))
        self.setUp()
        self.case({"a/requirements.txt": "openpyxl\n", "a/old.py": "import openpyxl\n", "a/b/requirements.txt": "x\n", "requirements.txt": "x\n"},
                  {"b/new.py": "import openpyxl\n"}, adds, ("requirements.txt", "unstaged", "b/new.py", 1))

    def test_python_package_with_another_name(self):
        for code, listed in (("import yaml\n", "PyYAML"), ("import dateutil.parser\n", "python-dateutil"),
                             ("from google.cloud import storage\n", "google-cloud-storage"), ("import ruamel.yaml\n", "ruamel.yaml>=0.18")):
            with self.subTest(listed):
                self.setUp()
                self.case({"requirements.txt": "requests\n"}, {"app.py": code}, {"requirements.txt": f"requests\n{listed}\n"},
                          ("requirements.txt", "unstaged", "app.py", 1))

    def test_every_manifest_that_adds_it(self):
        self.case({"requirements.in": "requests\n", "requirements.txt": "requests==2.31\n", "setup.cfg": "[metadata]\nname = x\n"},
                  {"app.py": "import openpyxl\n"},
                  {"requirements.in": "requests\nopenpyxl\n", "requirements.txt": "requests==2.31\nopenpyxl==3.1\n",
                   "setup.cfg": "[metadata]\nname = y\n"},
                  ("requirements.in", "unstaged", "app.py", 1), ("requirements.txt", "unstaged", "app.py", 1))

    def test_python_import_that_needs_no_unstaged_edit(self):
        lists, adds = {"requirements.txt": "requests\n"}, {"requirements.txt": "requests\nopenpyxl\n"}
        uses = {"app.py": "import openpyxl\n"}
        guarded = {"app.py": "try:\n    import openpyxl\nexcept ImportError:\n    openpyxl = None\n"}
        for name, head, stage, work in (
                ("already in HEAD", {**lists, **uses}, {"app.py": "import os\nfrom openpyxl import Workbook\n"}, adds),
                ("moved by the commit", {**lists, "old.py": "x = 1\n" * 20 + "import openpyxl\n"}, {"old.py": None, **uses}, adds),
                ("guarded", lists, guarded, adds),
                ("new version", {"requirements.txt": "openpyxl==3.0\n"}, uses, {"requirements.txt": "openpyxl==3.1\n"}),
                ("another name of it", {"requirements.txt": "psycopg2-binary\n"}, {"app.py": "import psycopg2\n"},
                 {"requirements.txt": "psycopg2\n"}),
                ("another manifest", {**lists, "requirements/dev.txt": "openpyxl\n"}, uses, adds),
                ("part of Python", lists, {"app.py": "import dataclasses\n"}, {"requirements.txt": "requests\ndataclasses\n"}),
                ("in the repository", {**lists, "tools/vendored/openpyxl/__init__.py": ""}, uses, adds),
                ("another project", {"a/requirements.txt": "requests\n", "b/requirements.txt": "flask\n"}, {"b/app.py": "import openpyxl\n"},
                 {"a/requirements.txt": "requests\nopenpyxl\n"}),
                ("unrelated edit", lists, uses, {"requirements.txt": "requests\nflask\n"}),
                ("untracked", {"README.md": "x\n"}, uses, adds),
                ("other tests get by", {**lists, "tests/unit/test_a.py": "import openpyxl\n"}, {"tests/test_b.py": "import openpyxl\n"}, adds)):
            with self.subTest(name):
                self.setUp()
                self.case(head, stage, work)
                self.assertEqual(self.notes(), [])

    def test_npm_package(self):
        before = package("web", dependencies={"react": "18"})
        for code in ("import dayjs from 'dayjs';\n", "const dayjs = require('dayjs');\n", "export * from 'dayjs';\n",
                     "import utc from 'dayjs/plugin/utc';\n"):
            with self.subTest(code):
                self.setUp()
                self.case({"package.json": before}, {"src/day.js": code},
                          {"package.json": package("web", dependencies={"react": "18", "dayjs": "1"})},
                          ("package.json", "unstaged", "src/day.js", 1))
        for kind in ("devDependencies", "peerDependencies", "optionalDependencies"):
            with self.subTest(kind):
                self.setUp()
                self.case({"package.json": before, "tsconfig.json": '{"compilerOptions": {"paths": {"*": ["./types/*"]}}}\n'},
                          {"src/day.ts": "import { a } from '@acme/day';\n"},
                          {"package.json": package("web", dependencies={"react": "18"}, **{kind: {"@acme/day": "1"}})},
                          ("package.json", "unstaged", "src/day.ts", 1))

    def test_npm_import_that_needs_no_unstaged_edit(self):
        lists, adds = ({"package.json": package("web", dependencies={"react": "18", **more})} for more in ({}, {"dayjs": "1"}))
        uses = {"src/day.js": "import dayjs from 'dayjs';\n"}
        for name, head, stage, work in (
                ("already in HEAD", {**lists, **uses}, {"src/day.js": "import utc from 'dayjs/plugin/utc';\n"}, adds),
                ("guarded", lists, {"src/day.js": "let day;\ntry { day = require('dayjs'); } catch {}\n"}, adds),
                ("new version", adds, uses, {"package.json": package("web", dependencies={"react": "18", "dayjs": "2"})}),
                ("above", {**adds, "apps/a/package.json": package("a")}, {"apps/a/day.js": "import dayjs from 'dayjs';\n"},
                 {"apps/a/package.json": package("a", dependencies={"dayjs": "1"})}),
                ("beside", {**lists, "apps/a/package.json": package("a")}, uses,
                 {"apps/a/package.json": package("a", dependencies={"dayjs": "1"})}),
                ("other code gets by", {**lists, "src/old.tsx": "import dayjs from 'dayjs';\n"}, uses, adds),
                ("part of Node", lists, {"src/day.js": "import { Buffer } from 'buffer';\n"},
                 {"package.json": package("web", dependencies={"react": "18", "buffer": "6"})}),
                ("package of the repository", {**ROOT, "apps/a/package.json": package("a"), "libs/day/package.json": package("@o/day"),
                                               "libs/day/index.js": "export const a = 1;\n"}, {"apps/a/day.js": "import { a } from '@o/day';\n"},
                 {"apps/a/package.json": package("a", dependencies={"@o/day": "*"})}),
                ("types from elsewhere", {"package.json": package("web", devDependencies={"@types/geojson": "7946"})},
                 {"src/map.ts": "import type { Feature } from 'geojson';\n"},
                 {"package.json": package("web", devDependencies={"@types/geojson": "7946", "geojson": "0.5"})})):
            with self.subTest(name):
                self.setUp()
                self.case(head, stage, work)
                self.assertEqual(self.notes(), [])


class NewPackageTests(ReferenceTests):
    """A package of the workspaces whose folder is still untracked."""
    UI = {"packages/ui/package.json": package("@tideway/ui"), "packages/ui/index.js": "export const a = 1;\n"}
    HEAD = {"package.json": '{"workspaces": ["packages/*", "apps/*"]}\n', **UI, "apps/web/package.json": package("web")}
    MONEY = {"packages/money/package.json": package("@tideway/money", main="src/index.js"), "packages/money/src/index.js": "export const add = 1;\n"}

    def uses(self, name, **versions):
        """Staged code of apps/web that imports a package, and a manifest that lists it."""
        return {"apps/web/package.json": package("web", dependencies=versions or {name: "*"}), "apps/web/main.js": f"import {{ add }} from '{name}';\n"}

    def test_range_that_names_the_workspaces(self):
        for version in ("workspace:*", "workspace:^1.2.0", "file:../../packages/money", "link:../../packages/money/"):
            with self.subTest(version):
                self.setUp()
                self.case(self.HEAD, self.uses("money", money=version), self.MONEY, fix=["packages/money"],
                          *[("packages/money/package.json", "untracked", importer, 1) for importer in ("apps/web/main.js", "apps/web/package.json")])

    def test_scope_of_this_repository(self):
        pnpm = {**self.HEAD, "package.json": "{}\n", "pnpm-workspace.yaml": "packages:\n  - 'apps/*'\n  - 'packages/**'\n"}
        for head, versions in ((self.HEAD, {"@tideway/money": "^1.0.0"}), (self.HEAD, {"react": "18"}), (pnpm, {"@tideway/money": "*"})):
            with self.subTest(versions):
                self.setUp()
                staged = self.uses("@tideway/money/format", **versions)
                importers = ("apps/web/main.js", "apps/web/package.json")[:1 if "react" in versions else 2]
                self.case(head, staged, self.MONEY, fix=["packages/money"],
                          *[("packages/money/package.json", "untracked", importer, 1) for importer in importers])

    def test_entry_file_follows(self):
        self.case(self.HEAD, {**self.uses("@tideway/money"), "packages/money/package.json": self.MONEY["packages/money/package.json"]}, self.MONEY,
                  ("packages/money/src/index.js", "untracked", "apps/web/main.js", 1), ("packages/money/src/index.js", "untracked", "packages/money/package.json", 1))

    def test_line_of_the_manifest(self):
        listed = '{\n  "name": "web",\n  "scripts": {"money": "x"},\n  "devDependencies": {\n    "left": "1",\n    "money": "workspace:*"\n  }\n}\n'
        self.commit(self.HEAD)
        self.stage({"apps/web/package.json": listed})
        self.write(self.MONEY)
        self.assertEqual([(found["line"], found["detail"]) for found in self.report()["warnings"]], [(6, "lists 'money'")])

    def test_unstaged_manifest_that_lists_it(self):
        self.case(self.HEAD, {"apps/web/main.js": "import { add } from 'money';\n"},
                  {**self.MONEY, "apps/web/package.json": package("web", dependencies={"money": "workspace:*"})},
                  ("apps/web/package.json", "unstaged", "apps/web/main.js", 1), ("packages/money/package.json", "untracked", "apps/web/main.js", 1),
                  fix=["packages/money", "apps/web/package.json"])

    def test_package_from_elsewhere(self):
        name, lock = "@tideway/money", {"package-lock.json": json.dumps({"lockfileVersion": 3, "packages": {
            "node_modules/@tideway/money": {"version": "1.2.0", "resolved": "https://registry.npmjs.org/@tideway/money/-/money-1.2.0.tgz"}}})}
        types = {"packages/types-ui/package.json": package("@types/ui")}
        excluded = {"package.json": '{"workspaces": ["packages/*", "apps/*", "!packages/money"]}\n'}
        for reason, head, stage, work in (
                ("no range or scope", {}, self.uses("money"), self.MONEY),
                ("scope of others", types, self.uses("@types/money"), self.MONEY),
                ("another scope", {}, self.uses("@other/money"), self.MONEY),
                ("locked", {}, {**self.uses(name), **lock}, self.MONEY),
                ("in HEAD", {"apps/web/package.json": package("web", dependencies={name: "1"})}, {"apps/web/main.js": "import '@tideway/money';\n"}, self.MONEY),
                ("tarball", {}, self.uses(name, **{name: "file:../../vendor/money-1.0.0.tgz"}), self.MONEY),
                ("alias of the registry", {}, self.uses(name, **{name: "npm:@other/money@1"}), self.MONEY),
                ("catalog", {}, self.uses(name, **{name: "catalog:"}), self.MONEY),
                ("Git", {}, self.uses(name, **{name: "github:tideway/money"}), self.MONEY),
                ("another folder", {}, self.uses(name), {"packages/currency/package.json": package(name)}),
                ("outside the workspaces", {}, self.uses(name), {"tools/money/package.json": package(name)}),
                ("excluded", excluded, self.uses(name), self.MONEY),
                ("installed", {".gitignore": "node_modules\n"}, self.uses(name), {**self.MONEY, "node_modules/@tideway/money/package.json": "{}\n"}),
                ("only installed", {}, self.uses(name), {"node_modules/@tideway/money/package.json": "{}\n"})):
            with self.subTest(reason):
                self.setUp()
                self.case({**self.HEAD, **head}, stage, work)
                self.assertEqual(self.notes(), [])

    def test_alias_of_another_workspace_package(self):
        cash = {"packages/cash/package.json": package("@tideway/cash"), "packages/cash/index.js": "export const add = 1;\n"}
        self.case({**self.HEAD, **cash}, self.uses("money", money="workspace:@tideway/cash@*"), self.MONEY)


class OutsideSupplierTests(ReferenceTests):
    """A local file with the name of a package from outside, and the places that list such packages."""
    BLOCK = "# /// script\n# requires-python = '>=3.11'\n# dependencies = [\n#   \"%s\",\n# ]\n# ///\n"

    def serial(self, head, listed, code="import serial\n"):
        """An untracked serial.py is no mistake where pyserial is listed."""
        expected = [] if listed else [("tools/serial.py", "untracked", "tools/read.py", code.count("\n"))]
        self.setUp()
        self.case({"README": "x\n", **head}, {"tools/read.py": code}, {"tools/serial.py": "x = 1\n"}, *expected)
        self.assertEqual(self.notes(), [("tools/serial.py", "ambiguous")] if listed else [])

    def test_places_that_list_packages(self):
        for name, text in (("requirements/base.txt", "%s\n"), ("tools/requirements/ci.in", "%s\n"), ("dev-requirements.txt", "%s==3.5\n"),
                           ("tools/run.py", self.BLOCK + "import read\n"), ("other/run.py", self.BLOCK)):
            for package in ("pyserial", "rich"):
                with self.subTest(name, package=package):
                    self.serial({name: text % package}, package == "pyserial" and name != "other/run.py")
        for package in ("pyserial", "rich"):
            with self.subTest("the script itself", package=package):
                self.serial({}, package == "pyserial", self.BLOCK % package + "import serial\n")

    def test_lock_files(self):
        package = '[[package]]\nname = "%s"\nversion = "3.5"\n'
        pipenv = {"_meta": {"hash": {"sha256": "x"}}, "default": {"requests": {"version": "==2"}}, "develop": {"%s": {"hashes": [], "version": "==3.5"}}}
        for name, text in (("uv.lock", "version = 1\n\n" + package + 'source = { registry = "https://pypi.org/simple" }\n'),
                           ("poetry.lock", package + 'description = "x"\n'), ("tools/pdm.lock", package), ("Pipfile.lock", json.dumps(pipenv, indent=4)),
                           ("uv.lock", "# x\n" * 300_000 + package), ("other/poetry.lock", package)):
            for listed in ("pyserial", "rich"):
                with self.subTest(name, listed=listed):
                    self.serial({name: text % listed}, listed == "pyserial" and name != "other/poetry.lock")

    def test_lock_file_that_names_the_project_itself(self):
        for source in ('{ virtual = "." }', '{ editable = "." }'):
            self.setUp()
            self.case({"uv.lock": f'[[package]]\nname = "serial"\nversion = "0.1.0"\nsource = {source}\ndependencies = [\n    {{ name = "rich" }},\n]\n'},
                      {"read.py": "import serial\n"}, {"serial.py": "x = 1\n"}, ("serial.py", "untracked", "read.py", 1))

    def test_packages_that_bring_others(self):
        for listed, module in (("pandas>=2", "dateutil"), ("pandas", "numpy"), ("Flask", "markupsafe"), ("requests", "dateutil"), ("requests", "numpy")):
            with self.subTest(listed, module=module):
                self.setUp()
                expected = [(module + "/__init__.py", "broken", "log.py", 1)] if listed == "requests" else []
                self.case({"requirements.txt": listed + "\n", module + "/__init__.py": "x = 1\n", "log.py": f"import {module}\n"},
                          {module + "/__init__.py": None}, {}, *expected)

    def test_part_of_a_namespace(self):
        for listed, head, found in (("acme-auth", {}, False), ("acme_auth>=2", {}, False), ("acme-billing", {}, True),
                                    ("acme-auth", {"acme/auth/roles.py": "x = 1\n"}, True)):
            with self.subTest(listed, head=head):
                self.setUp()
                expected = [("acme/auth/tokens.py", "untracked", "acme/web/login.py", 1)] if found else []
                self.case({"requirements.txt": listed + "\n", "acme/web/__init__.py": "", **head},
                          {"acme/web/login.py": "from acme.auth.tokens import check\n"}, {"acme/auth/tokens.py": "check = 1\n"}, *expected)


class DeclaredProjectTests(ReferenceTests):
    """A namespace that is spread over several projects of the repository."""
    RETRY = {"a/silt/a/__init__.py": "", "a/silt/a/retry.py": "def retry(): pass\n"}
    HEAD = {**RETRY, "a/pyproject.toml": '[project]\nname = "silt-a"\n',
            "b/pyproject.toml": '[project]\nname = "silt.b"\ndependencies = ["Silt_A>=1"]\n', "b/silt/b/__init__.py": ""}
    USES = {"b/silt/b/read.py": "from silt.a.retry import retry\n"}

    def test_stale_copy_of_a_declared_project(self):
        stale = {"b/silt/a/retry.py": "def retry(): pass\n"}
        self.case(self.HEAD, self.USES, stale)
        self.assertEqual(self.notes(), [])
        self.setUp()
        self.case({**self.HEAD, **stale}, {**self.USES, "b/silt/a/retry.py": None}, {})
        for name, text in (("setup.cfg", "[metadata]\nname = silt-a\n"), ("setup.py", "from setuptools import setup\n\nsetup(\n    version='1', name='silt-a')\n"),
                           ("pyproject.toml", '[tool.poetry]\nversion = "1"\nname = "silt-a"\n')):
            with self.subTest(name):
                self.setUp()
                marker = {} if name == "pyproject.toml" else {"a/pyproject.toml": "[build-system]\nrequires = []\n"}
                self.case({**self.HEAD, **marker, "a/" + name: text}, self.USES, stale)

    def test_source_folders(self):
        moved = {path.replace("/silt/", "/src/silt/"): text for path, text in self.HEAD.items()}
        self.case(moved, {"b/src/silt/b/read.py": self.USES["b/silt/b/read.py"]}, {"b/src/silt/a/retry.py": "def retry(): pass\n"})

    def test_project_that_is_not_declared(self):
        self.case({"a/pyproject.toml": '[project]\nname = "a"\n', "a/app/db/__init__.py": "", "a/app/db/session.py": "def connect(): pass\n",
                   "b/pyproject.toml": '[project]\nname = "b"\n'},
                  {"b/app/main.py": "from app.db.session import connect\n"}, {"b/app/db/__init__.py": "", "b/app/db/session.py": "def connect(): pass\n"},
                  ("b/app/db/session.py", "untracked", "b/app/main.py", 1))

    def test_module_that_the_declared_project_lacks(self):
        self.case(self.HEAD, {"b/silt/b/read.py": "from silt.a.delay import delay\n"}, {"b/silt/a/delay.py": "def delay(): pass\n"},
                  ("b/silt/a/delay.py", "untracked", "b/silt/b/read.py", 1))
        self.setUp()
        self.case(self.HEAD, {"b/silt/b/read.py": "from silt.a.delay import delay\n"}, {"a/silt/a/delay.py": "def delay(): pass\n", "b/silt/a/old.py": ""},
                  ("a/silt/a/delay.py", "untracked", "b/silt/b/read.py", 1))

    def test_relative_import_that_leaves_its_project(self):
        head = {"reports/pyproject.toml": "[project]\n", "reports/src/borewold/reports/__init__.py": "",
                "units/pyproject.toml": "[project]\n", "units/src/borewold/units/__init__.py": ""}
        importer, module = "reports/src/borewold/reports/borehole.py", "units/src/borewold/units/pressure.py"
        uses = {importer: "from ..units.pressure import bar\n"}
        self.case(head, uses, {module: "bar = 1\n"}, (module, "untracked", importer, 1))
        self.setUp()
        self.case({**head, module: "psi = 1\n"}, uses, {module: "psi = 1\nbar = 1\n"}, (module, "unstaged", importer, 1))
        self.setUp()
        self.case({**head, **uses, module: "bar = 1\n"}, {module: None}, {}, (module, "broken", importer, 1))
        self.setUp()
        self.case({**head, module: "bar = 1\n"}, uses, {})
        self.assertEqual(self.notes(), [])


class DroppedAliasTests(ReferenceTests):
    """An alias that the commit takes out of a configuration while code still uses it."""
    HEAD = {"lib/a.ts": "export const a = 1;\n", "src/app.ts": "import { a } from '@lib/a';\n"}
    LIB = '"@lib/*": ["./lib/*"]'

    def config(self, paths, **options):
        return json.dumps({"compilerOptions": {**options, "paths": json.loads("{%s}" % paths)}}) + "\n"

    def test_alias_that_unchanged_code_uses(self):
        for before, after, spec in ((self.LIB, "", "@lib/a"), (self.LIB, '"~lib/*": ["./lib/*"]', "@lib/a"), (self.LIB, '"@lib/*": ["./libs/*"]', "@lib/a"),
                                    ('"@a": ["./lib/a.ts"]', '"@b": ["./lib/a.ts"]', "@a"), ('"lib-*": ["./lib/*"]', "", "lib-a")):
            with self.subTest(before=before, after=after):
                self.setUp()
                self.case({**self.HEAD, "tsconfig.json": self.config(before), "src/app.ts": f"import {{ a }} from '{spec}';\n"},
                          {"tsconfig.json": self.config(after)}, {}, ("tsconfig.json", "broken", "src/app.ts", 1))

    def test_wording(self):
        self.commit({**self.HEAD, "tsconfig.json": self.config(self.LIB)})
        self.stage({"tsconfig.json": self.config("")})
        self.assertEqual([found["detail"] for found in self.report()["warnings"]], ["imports '@lib/a', which this commit no longer maps to a file"])

    def test_base_of_other_configurations(self):
        base, extends = {"config/base.json": self.config('"@lib/*": ["../lib/*"]')}, '{"extends": "../config/base"}\n'
        for stage, path in (({"config/base.json": self.config("")}, "config/base.json"), ({"src/tsconfig.json": "{}\n"}, "src/tsconfig.json"),
                            ({"src/tsconfig.json": None}, "src/tsconfig.json")):
            with self.subTest(stage):
                self.setUp()
                head = {**self.HEAD, "src/tsconfig.json": extends, **base, "config/base.json": base["config/base.json"]}
                self.case({name.replace("config/base.json", "config/tsconfig.base.json"): text.replace("config/base", "config/tsconfig.base")
                           for name, text in head.items()},
                          {name.replace("config/base.json", "config/tsconfig.base.json"): text for name, text in stage.items()}, {},
                          (path.replace("config/base.json", "config/tsconfig.base.json"), "broken", "src/app.ts", 1))

    def test_configuration_that_the_importer_uses(self):
        config, other = self.config('"@/*": ["./src/*"]'), self.config('"@/*": ["./lib/*"]')
        code = {"src/a.ts": "export const a = 1;\n", "src/app.ts": "import { a } from '@/a';\n"}
        head = {f"{folder}/{name}": text for folder in ("one", "two") for name, text in {**code, "tsconfig.json": config, "lib/a.ts": code["src/a.ts"]}.items()}
        self.case(head, {"one/tsconfig.json": self.config(""), "two/tsconfig.json": other}, {}, ("one/tsconfig.json", "broken", "one/src/app.ts", 1))
        self.setUp()
        self.case({**head, "base.json": "{}\n"}, {"one/tsconfig.json": self.config(""), "two/tsconfig.json": self.config("")}, {},
                  *[(f"{folder}/tsconfig.json", "broken", f"{folder}/src/app.ts", 1) for folder in ("one", "two")])

    def test_imports_of_a_package(self):
        self.case({**self.HEAD, "package.json": '{"imports": {"#lib/*": "./lib/*.js"}}\n', "lib/a.js": "export const a = 1;\n", "src/app.js": "import { a } from '#lib/a';\n",
                   "tsconfig.json": self.config(self.LIB)},
                  {"package.json": '{"imports": {"#own/*": "./lib/*.js"}}\n'}, {}, ("package.json", "broken", "src/app.js", 1))

    def test_unstaged_edit_that_goes_with_it(self):
        head, renamed = {**self.HEAD, "tsconfig.json": self.config(self.LIB)}, {"tsconfig.json": self.config('"~lib/*": ["./lib/*"]')}
        self.case(head, renamed, {"src/app.ts": "import { a } from '~lib/a';\n"}, ("src/app.ts", "unstaged", "src/app.ts", 1))
        self.setUp()
        self.case(head, {"tsconfig.json": self.config("")}, {"package.json": "{}\n", "tsconfig.json": self.config(self.LIB)},
                  ("tsconfig.json", "unstaged", "src/app.ts", 1))
        self.setUp()
        self.case({**head, "package.json": package("web")}, {"tsconfig.json": self.config(""), "lib/a.ts": None},
                  {"package.json": package("web", dependencies={"@lib/a": "1"})}, ("package.json", "unstaged", "src/app.ts", 1))

    def test_new_place_that_is_untracked(self):
        self.case({**self.HEAD, "tsconfig.json": self.config(self.LIB)}, {"tsconfig.json": self.config('"@lib/*": ["./packages/*"]')},
                  {"packages/a.ts": "export const a = 1;\n"}, ("packages/a.ts", "untracked", "src/app.ts", 1))

    def test_staged_code(self):
        self.case({**self.HEAD, "tsconfig.json": self.config(self.LIB)}, {"tsconfig.json": self.config(""), "src/app.ts": "import { a } from '@lib/a';\n\na();\n"}, {},
                  ("tsconfig.json", "broken", "src/app.ts", 1))

    def test_name_that_something_else_resolves(self):
        gone = {"tsconfig.json": self.config("")}
        for reason, head, stage in (
                ("another pattern", {}, {"tsconfig.json": self.config('"@*": ["./*"]')}),
                ("baseUrl", {"tsconfig.json": self.config('"lib/*": ["./lib/*"]'), "src/app.ts": "import { a } from 'lib/a';\n"}, {"tsconfig.json": self.config("", baseUrl=".")}),
                ("package of the repository", {"package.json": '{"workspaces": ["libs/*"]}\n', "libs/a/package.json": package("@lib/a", main="a.js"), "libs/a/a.js": "export const a = 1;\n"}, gone),
                ("dependency", {"package.json": package("web", dependencies={"@lib/a": "1"})}, gone),
                ("new dependency", {}, {**gone, "package.json": package("web", dependencies={"@lib/a": "1"})}),
                ("bundler", {"vite.config.ts": "export default { resolve: { alias: { '@lib': '/lib' } } };\n"}, gone),
                ("moved with its files", {}, {"tsconfig.json": self.config('"@lib/*": ["./libs/*"]'), "lib/a.ts": None, "libs/a.ts": "export const a = 1;\n"}),
                ("other words, same place", {}, {"tsconfig.json": self.config('"@lib/*": ["lib/*"]', baseUrl=".")}),
                ("never worked", {"src/app.ts": "import { a } from '@lib/b';\n"}, gone),
                ("not used", {"src/app.ts": "import { a } from '../lib/a'; // not '@lib/a'\n"}, gone)):
            with self.subTest(reason):
                self.setUp()
                self.case({**self.HEAD, "tsconfig.json": self.config(self.LIB), **head}, stage, {})


class BuildScriptTests(ReferenceTests):
    """Build output of a package whose build script names the folder of the source."""

    def fmt(self, build, more=(), **fields):
        entries = {"exports": {".": "./dist/index.js", "./*": "./dist/*.js"}, "scripts": {"test": "jest lib", "build": build}, **fields}
        return {".gitignore": "dist/\n", **ROOT, "libs/fmt/package.json": package("@s/fmt", **entries), "libs/fmt/lib/dates.js": "export const a = 1;\n", **dict(more)}

    def test_folder_that_the_build_script_names(self):
        for build in ("babel lib --out-dir dist", "rimraf dist && swc ./lib -d ./dist --copy-files", "NODE_ENV=production babel lib --out-dir=dist/ -x .js,.jsx"):
            with self.subTest(build):
                self.setUp()
                self.case(self.fmt(build), {"apps/web/app.js": "import { add } from '@s/fmt/money';\n"}, {"libs/fmt/lib/money.js": "export const add = 1;\n"},
                          ("libs/fmt/lib/money.js", "untracked", "apps/web/app.js", 1))

    def test_source_that_the_build_script_does_not_name(self):
        for build, source in (("babel lib --out-dir build", "lib/money.js"), ("babel lib --out-dir dist", "tools/money.js"), ("node build.js lib dist", "lib/money.js"),
                              ("babel lib --out-dir dist/esm", "lib/money.js")):
            with self.subTest(build, source=source):
                self.setUp()
                self.case(self.fmt(build), {"apps/web/app.js": "import { add } from '@s/fmt/money';\n"}, {"libs/fmt/" + source: "export const add = 1;\n"})

    def test_names_of_the_source(self):
        self.case(self.fmt("babel lib --out-dir dist"), {"apps/web/app.js": "import { a, b } from '@s/fmt/dates';\n"},
                  {"libs/fmt/lib/dates.js": "export const a = 1, b = 2;\n"}, ("libs/fmt/lib/dates.js", "unstaged", "apps/web/app.js", 1))


if __name__ == "__main__":
    unittest.main()
