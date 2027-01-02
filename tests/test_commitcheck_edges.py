from pathlib import Path
import sys
import time
import unittest
from unittest import mock

from test_commitcheck import CommitCheckTests, TOTALS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import commitcheck
import jsimports
import pyimports
import supply


def link_folder(test, name, target):
    try:
        (test.root / name).symlink_to(target, target_is_directory=True)
    except OSError as error:
        if getattr(error, "winerror", None) != 1314:
            raise
        test.skipTest("this Windows account may not create symbolic links")


class StillWorksTests(CommitCheckTests):
    """Commits that import cleanly and must not be blocked."""

    def quiet(self):
        self.assertEqual(self.warnings(), [])

    def test_lazy_getattr(self):
        self.commit({"pkg/__init__.py": "from .rates import rate\n", "pkg/rates.py": "rate = 1\n",
                     "app.py": "from pkg import rate\n"})
        for text in ("import lazy\n__getattr__, __dir__, __all__ = lazy.attach(__name__)\n",
                     "from ._lazy import __getattr__\n"):
            self.stage({"pkg/__init__.py": text, "pkg/_lazy.py": "def __getattr__(name): return 1\n"})
            self.quiet()

    def test_object_named_like_its_submodule(self):
        self.commit({"pkg/__init__.py": "from .config import config\n",
                     "pkg/config.py": "debug = 0\nclass C: debug = 1\nconfig = C()\n",
                     "app.py": "from pkg import config\nprint(config.debug)\n",
                     "other.py": "import pkg.config\nprint(pkg.config.debug)\n"})
        self.stage({"pkg/config.py": "class C: debug = 1\nconfig = C()\n"})
        self.quiet()

    def test_guarded_attribute(self):
        self.commit({"mod.py": "x = 1\ny = 2\n",
                     "a.py": "import mod\nif hasattr(mod, 'x'):\n    print(mod.x)\n",
                     "b.py": "import mod\ntry:\n    mod.x\nexcept AttributeError:\n    pass\n"})
        self.stage({"mod.py": "y = 2\n"})
        self.quiet()

    def test_suppressed_import(self):
        self.stage({"app.py": "import contextlib\nwith contextlib.suppress(ImportError):\n"
                              "    import local_settings\n"})
        self.write({"local_settings.py": "x = 1\n"})
        self.quiet()
        self.assertEqual(self.notes(), [("local_settings.py", "optional")])

    def test_module_replaced_by_a_namespace_directory(self):
        self.commit({"pkg/__init__.py": "", "pkg/sub.py": "x = 1\n", "app.py": "from pkg import sub\n"})
        self.git("rm", "-q", "pkg/sub.py")
        self.stage({"pkg/sub/one.py": "x = 1\n"})
        self.quiet()

    def test_deleted_initializer_leaves_a_namespace_package(self):
        self.commit({"pkg/__init__.py": "rate = 1\n", "pkg/m.py": "x = 1\n",
                     "app.py": "import pkg\nfrom pkg import m\n"})
        self.git("rm", "-q", "pkg/__init__.py")
        self.quiet()
        self.stage({"late.py": "from pkg import rate\n"})
        self.assertEqual(self.warnings(), [("pkg/__init__.py", "broken", "late.py", 1)])

    def test_names_set_through_globals_in_a_function(self):
        self.commit({"c.py": "rate = 1\n", "app.py": "from c import rate\n"})
        self.stage({"c.py": "def _put(n, v): globals()[n] = v\n_put('rate', 3)\n"})
        self.quiet()

    def test_exports_written_in_unusual_ways(self):
        self.commit({"m.ts": "export const b = 1;\n", "app.ts": "import { b } from './m';\n"})
        for text in ("export let a, b\ninit()\n", "export const a = 1, { b } = mk();\n",
                     "@Sealed export class b {}\n"):
            self.stage({"m.ts": text})
            self.quiet()

    def test_module_exports_through_a_string_key(self):
        self.commit({"m.js": "exports.b = 1;\n", "app.js": "const { b } = require('./m');\n"})
        self.stage({"m.js": "module['exports'] = { b: 1 };\n"})
        self.quiet()

    def test_platform_files(self):
        self.commit({"B.tsx": "export const B = 1;\n", "app.tsx": "import { B } from './B';\n"})
        self.git("rm", "-q", "B.tsx")
        self.stage({"B.ios.tsx": "export const B = 1;\n", "B.android.tsx": "export const B = 2;\n"})
        self.quiet()
        self.assertEqual(self.notes(), [("B.tsx", "ambiguous")])

    def test_module_replaced_by_a_dependency(self):
        self.commit({"six.py": "x = 1\n", "app.py": "import six\n", "requirements.txt": "attrs\n"})
        self.git("rm", "-q", "six.py")
        self.stage({"requirements.txt": "attrs\nsix>=1.16\n"})
        self.quiet()
        self.assertEqual(self.notes(), [("six.py", "ambiguous")])

    def test_dependency_with_the_name_of_an_untracked_sibling(self):
        self.commit({"pyproject.toml": '[project]\nname = "shop"\ndependencies = ["redis>=4"]\n'})
        self.stage({"app/cache.py": "import redis\n"})
        self.write({"app/redis.py": "x = 1\n"})
        self.quiet()
        self.stage({"run.py": "import shop\n"})
        self.write({"shop/__init__.py": ""})
        self.assertEqual(self.warnings(), [("shop/__init__.py", "untracked", "run.py", 1)])

    def test_package_moved_to_an_unknown_source_root(self):
        self.commit({"pkg/__init__.py": "", "pkg/m.py": "x = 1\n", "tests/test_a.py": "import pkg\n"})
        (self.root / "python").mkdir()
        self.git("mv", "pkg", "python/pkg")
        self.quiet()

    def test_type_only_import_of_a_declaration_file(self):
        self.commit({"t.js": "exports.a = 1;\n", "t.d.ts": "export type A = 1;\n",
                     "app.ts": "import type { A } from './t';\n"})
        self.git("rm", "-q", "t.js")
        self.quiet()


    def test_script_turned_into_a_declaration_file(self):
        self.commit({"types.ts": "export interface T { a: number }\n",
                     "a.ts": "import { T } from './types';\n", "b.ts": "import { type T } from './types';\n",
                     "c.ts": "export type { T } from './types';\n"})
        self.git("mv", "types.ts", "types.d.ts")
        self.quiet()
        self.assertEqual(self.notes(), [("types.ts", "ambiguous")])

    def test_untracked_file_named_like_a_folder_of_an_installed_package(self):
        self.stage({"app.py": "import numpy\nimport docker.errors\n"})
        self.write({"lib": "text\n", "docker": "#!/bin/sh\n", "real/a.py": ""})
        link_folder(self, "src", "real")
        self.assertEqual((self.warnings(), self.notes()), ([], []))

    def test_attribute_set_on_a_module_with_an_unstaged_edit(self):
        self.commit({"reg.py": "a = 1\n", "reg.js": "exports.a = 1;\n"})
        self.stage({"app.py": "import reg\nreg.items = []\nprint(reg.items, reg.size)\n",
                    "app.js": "const reg = require('./reg');\nreg.items = [];\nlog(reg.items, reg.size);\n"})
        self.write({"reg.py": "a = (\n", "reg.js": "module.exports = make();\n"})
        self.quiet()

    def test_attribute_assigned_by_the_importer(self):
        self.commit({"reg.py": "a = 1\nitems = []\n", "app.py": "import reg\nreg.items = []\nprint(reg.items)\n"})
        self.stage({"reg.py": "a = 1\n"})
        self.quiet()

    def test_local_package_that_hid_a_standard_one(self):
        self.commit({"logging/__init__.py": "", "logging/handlers.py": "x = 1\n",
                     "app.py": "import logging.handlers\n"})
        self.git("rm", "-qr", "logging")
        self.quiet()

    def test_test_that_expects_the_import_to_fail(self):
        self.commit({"old.py": "x = 1\n"})
        self.git("rm", "-q", "old.py")
        self.stage({"test_gone.py": "import importlib\nimport pytest\ndef test(self):\n"
                                    "    with self.assertRaises(ImportError):\n"
                                    "        importlib.import_module('old')\n"
                                    "    with pytest.raises((ImportError, KeyError)):\n        import old\n"})
        self.quiet()

    def test_line_break_before_a_type_assertion(self):
        self.commit({"m.ts": "export const b = 1;\n", "app.ts": "import { b } from './m';\n"})
        self.stage({"m.ts": "export const a = mk()\n    as unknown,\n  b = 2\n"})
        self.quiet()

    def test_script_replaced_by_a_package_dependency(self):
        self.commit({"tsconfig.json": '{"compilerOptions": {"baseUrl": "src"}}', "package.json": "{}",
                     "src/dayjs.js": "export default 1;\n", "src/app.js": "import d from 'dayjs';\n"})
        self.git("rm", "-q", "src/dayjs.js")
        self.stage({"package.json": '{"dependencies": {"dayjs": "^1.11.0"}}'})
        self.quiet()
        self.assertEqual(self.notes(), [("src/dayjs.js", "ambiguous")])

    def test_deleted_type_shim_for_a_package(self):
        self.commit({"tsconfig.json": '{"compilerOptions": {"paths": {"*": ["./types/*"]}}}',
                     "types/foo.d.ts": "export const a: number;\n", "app.ts": "import { a } from 'foo';\n"})
        self.git("rm", "-q", "types/foo.d.ts")
        self.quiet()

    def test_package_moved_between_source_roots(self):
        self.commit({"src/pkg/__init__.py": "", "tests/test_a.py": "import pkg\n"})
        (self.root / "python").mkdir()
        self.git("mv", "src/pkg", "python/pkg")
        self.quiet()

    def test_bundle_with_its_own_require(self):
        self.stage({"vendor/emitter.js": "run({1: [function(require, module, exports) {\n"
                                         "  var u = require('./utils');\n}, {'./utils': 2}]});\n"})
        self.write({"vendor/utils.js": "exports.a = 1;\n"})
        self.quiet()
        self.stage({"amd.js": "define(function (require) {\n  return require('./vendor/utils');\n});\n"})
        self.assertEqual([w[2] for w in self.warnings()], ["amd.js"])

    def test_import_behind_find_spec(self):
        self.stage({"app.py": "from importlib.util import find_spec\nif find_spec('devtools'):\n"
                              "    from devtools import install\n"})
        self.write({"devtools.py": "def install(): pass\n"})
        self.quiet()
        self.assertEqual(self.notes(), [("devtools.py", "optional")])

    def test_content_mode_accepts_a_sys_modules_alias(self):
        self.commit({"reef/__init__.py": "", "reef/fishes.py": "def count():\n    return 4\n",
                     "reef/survey.py": "from reef.fishes import count\n\nTOTAL = count()\n"})
        self.git("mv", "reef/fishes.py", "reef/fish.py")
        self.stage({"reef/fishes.py": "import sys\nfrom reef import fish\nsys.modules[__name__] = fish\n"})
        self.assertEqual(self.run_tool("--content", "--check").returncode, 0)

    def test_workspace_package_switched_to_a_build_step(self):
        self.commit({"package.json": '{"workspaces": ["packages/*"]}', "packages/u/package.json": '{"name": "@a/u", "main": "index.js"}',
                     "packages/u/index.js": "exports.x = 1;\n", "packages/v/index.js": "exports.y = 1;\n",
                     "app/a.js": "const { x } = require('@a/u');\nrequire('../packages/u');\n"
                                 "require('../packages/v');\n"})
        self.git("rm", "-q", "packages/u/index.js", "packages/v/index.js")
        self.stage({"packages/u/package.json": '{"name": "@a/u", "main": "dist/index.js"}',
                    "packages/u/src/index.ts": "export const x = 1;\n",
                    ".gitignore": "dist/\n/packages/v/index.js\n"})
        self.quiet()

    def test_fixture_with_the_name_of_a_dependency(self):
        self.commit({"package.json": '{"workspaces": ["packages/*"], "dependencies": {"lodash": "^4"}}',
                     "test/fixtures/lodash/package.json": '{"name": "lodash"}',
                     "test/fixtures/lodash/index.js": "exports.map = 1;\n",
                     "src/a.js": "import { map } from 'lodash';\n"})
        self.stage({"test/fixtures/lodash/index.js": "exports.other = 1;\n"})
        self.quiet()

    def test_fixture_excluded_from_the_workspaces(self):
        self.commit({"package.json": '{"workspaces": ["packages/**", "!packages/**/fixtures/**"], '
                                     '"dependencies": {"lodash": "^4"}}',
                     "packages/u/fixtures/lodash/package.json": '{"name": "lodash"}',
                     "packages/u/fixtures/lodash/index.js": "exports.map = 1;\n",
                     "a.js": "import { map } from 'lodash';\n"})
        self.stage({"packages/u/fixtures/lodash/index.js": "exports.other = 1;\n"})
        self.quiet()

    def test_two_workspace_packages_with_one_name(self):
        self.commit({"package.json": '{"workspaces": ["packages/*"]}', "packages/a/package.json": '{"name": "x"}', "packages/b/package.json": '{"name": "x"}',
                     "packages/a/index.js": "exports.foo = 1;\n", "packages/b/index.js": "exports.foo = 1;\n",
                     "packages/a/t.js": "import { foo } from 'x';\n"})
        self.stage({"packages/b/index.js": "exports.bar = 1;\n"})
        self.quiet()

    def test_conditional_exports_with_several_targets(self):
        self.commit({"package.json": '{"workspaces": ["packages/*"]}', "packages/u/package.json": '{"name": "u", "exports": {"browser": "./b.js", "node": "./n.mjs"}}',
                     "packages/u/b.js": "export const x = 1;\n", "packages/u/n.mjs": "export const x = 1;\n",
                     "a.js": "import { x } from 'u';\n"})
        self.stage({"packages/u/b.js": "export const y = 1;\n"})
        self.quiet()

    def test_vendored_project_of_a_dependency(self):
        self.commit({"requirements.txt": "requests\n", "vendor/requests/setup.py": "",
                     "vendor/requests/requests/__init__.py": "def get(): pass\n",
                     "vendor/requests/requests/adapters.py": "X = 1\n",
                     "app.py": "from requests.adapters import X\nfrom requests import get\n"})
        self.git("rm", "-q", "vendor/requests/requests/adapters.py")
        self.stage({"vendor/requests/requests/__init__.py": "def post(): pass\n"})
        self.quiet()

    def test_globals_kept_in_a_variable(self):
        self.commit({"c.py": "rate = 1\n", "app.py": "from c import rate\n"})
        self.stage({"c.py": "def _f():\n    g = globals()\n    g['rate'] = 3\n_f()\n"})
        self.quiet()

    def test_expected_exception_passed_by_keyword(self):
        self.commit({"old.py": "x = 1\n"})
        self.git("rm", "-q", "old.py")
        self.stage({"test_gone.py": "import pytest\nwith pytest.raises(expected_exception=ImportError):\n    import old\n"})
        self.quiet()

    def test_content_mode_accepts_a_module_replaced_by_a_dependency(self):
        self.commit({"requirements.txt": "attrs\n", "tabular.py": "def tabulate(rows):\n    return str(rows)\n",
                     "app.py": "from tabular import tabulate\n\nprint(tabulate([1]))\n"})
        self.git("rm", "-q", "tabular.py")
        self.stage({"requirements.txt": "attrs\ntabular\n"})
        self.assertEqual(self.run_tool("--content", "--check").returncode, 0)

    def test_workspace_package_with_an_ignored_build(self):
        self.commit({"package.json": '{"workspaces": ["packages/*"]}',
                     "packages/fmt/package.json": '{"name": "@x/fmt", "main": "./dist/index.js"}',
                     ".gitignore": "dist/\n"})
        self.stage({"app.js": "import { a } from '@x/fmt';\nimport { b } from '@x/other';\n"})
        self.write({"packages/fmt/dist/index.js": "export const a = 1;\n"})
        self.assertEqual((self.warnings(), self.notes()), ([], []))

    def test_import_with_a_query(self):
        for query in ("worker", "raw", "url"):
            self.setUp()
            self.commit({"src/hash.ts": "export default function hash(s) { return s.length; }\n", "src/app.ts": "import hash from './hash';\n"})
            self.stage({"src/hash.ts": "self.onmessage = (e) => self.postMessage(e.data);\n",
                        "src/app.ts": f"import Hash from './hash?{query}';\nnew Hash().start();\n"})
            self.quiet()

    def test_file_renamed_in_letter_case_only(self):
        if not Path(str(self.root).upper()).exists():
            self.skipTest("this file system tells letter case apart")
        for old, new, name, source in (("lib/Cart.js", "lib/cart.js", "app.js", "import './lib/cart';\n"),
                                       ("lib/Cart.py", "lib/cart.py", "app.py", "from lib.cart import total\n")):
            with self.subTest(name=name):
                self.setUp()
                self.commit({"lib/__init__.py": "", old: "total = 1\n"})
                (self.root / old).rename(self.root / new)
                self.stage({name: source})
                self.quiet()
                self.assertEqual(self.notes(), [(old, "case")])

    def test_vendored_module_replaced_by_a_longer_distribution_name(self):
        self.commit({"yaml.py": "x = 1\n", "app.py": "import yaml\n"})
        self.git("rm", "-q", "yaml.py")
        self.stage({"requirements.txt": "PyYAML>=6\n"})
        self.quiet()


class BrokenCallerTests(CommitCheckTests):
    def test_deleted_source_of_a_library_with_an_ignored_build(self):
        self.commit({"package.json": '{"main": "dist/index.js"}', ".gitignore": "dist/\n",
                     "src/a.ts": "import { b } from './b';\n", "src/b.ts": "export const b = 1;\n"})
        self.git("rm", "-q", "src/b.ts")
        self.assertEqual(self.warnings(), [("src/b.ts", "broken", "src/a.ts", 1)])

    def test_deleted_script_with_many_importers(self):
        self.commit({"util.js": "exports.a = 1;\n", **{f"m{i}.js": "require('./util');\n" for i in range(600)}})
        self.git("rm", "-q", "util.js")
        started = time.monotonic()
        self.assertEqual(len(self.warnings()), 600)
        self.assertLess(time.monotonic() - started, 6)

    def test_whole_workspace_package_deleted(self):
        self.commit({"package.json": '{"workspaces": ["packages/*"]}', "packages/u/package.json": '{"name": "@a/u", "main": "main.js"}',
                     "packages/u/main.js": "exports.x = 1;\n", "app/a.js": "const { x } = require('@a/u');\n"})
        self.git("rm", "-qr", "packages/u")
        self.assertEqual(self.warnings(), [("packages/u/main.js", "broken", "app/a.js", 1)])

    def test_new_dependency_that_only_contains_the_name(self):
        self.commit({"core.py": "a = 1\n", "app.py": "import core\n", "requirements.txt": ""})
        self.git("rm", "-q", "core.py")
        self.stage({"requirements.txt": "google-api-core\n"})
        self.assertEqual(self.warnings(), [("core.py", "broken", "app.py", 1)])

    def test_older_dependency_with_a_longer_name_does_not_excuse_a_deletion(self):
        self.commit({"core.py": "a = 1\n", "app.py": "import core\n", "requirements.txt": "google-cloud-core\n"})
        self.git("rm", "-q", "core.py")
        self.assertEqual(self.warnings(), [("core.py", "broken", "app.py", 1)])

    def test_reading_globals_does_not_hide_a_removed_name(self):
        self.commit({"m.py": "rate = 1\ndef f(): return globals().get('z')\n", "app.py": "from m import rate\n"})
        self.stage({"m.py": "def f(): return globals().get('z')\n"})
        self.assertEqual(self.warnings(), [("m.py", "broken", "app.py", 1)])

    def test_notebooks_do_not_use_up_the_source_budget(self):
        self.commit({"m.py": "a = 1\n", "app.py": "import m\n",
                     **{f"n{i}.ipynb": f"{i} " + "x" * 1_000_000 for i in range(70)}})
        self.git("rm", "-q", "m.py")
        self.assertEqual(self.warnings(), [("m.py", "broken", "app.py", 1)])

    def test_importer_outside_a_sparse_checkout(self):
        self.commit({"lib/m.py": "a = 1\n", "other/app.py": "from lib.m import a\n"})
        self.git("sparse-checkout", "set", "lib")
        self.git("rm", "-q", "lib/m.py")
        self.assertEqual(self.warnings(), [("lib/m.py", "broken", "other/app.py", 1)])

    def test_missing_blob_is_reported_and_the_rest_is_checked(self):
        self.commit({"other/m.py": "a = 1\n"})
        self.stage({"lib/a.py": "from other.m import a\nfrom other.n import b\n"})
        self.write({"other/n.py": "b = 1\n"})
        blob = self.git("rev-parse", ":other/m.py").decode().strip()
        path = self.root / ".git/objects" / blob[:2] / blob[2:]
        path.chmod(0o600)
        path.unlink()
        found = self.report()
        self.assertEqual([w["path"] for w in found["warnings"]], ["other/n.py"])
        self.assertIn("other/m.py", [row["path"] for row in found["skipped"]])

    def test_require_of_a_grandparent_directory(self):
        self.commit({"index.js": "exports.a = 1;\n", "test/unit/a.js": "require('../..');\n"})
        self.git("rm", "-q", "index.js")
        self.assertEqual(self.warnings(), [("index.js", "broken", "test/unit/a.js", 1)])

    def test_exact_alias_whose_target_is_deleted(self):
        self.commit({"tsconfig.json": '{"compilerOptions": {"paths": {"@core": ["./src/lib/index.ts"], '
                                      '"~u": ["./src/helpers.ts"]}}}',
                     "src/lib/index.ts": "export const a = 1;\n", "src/helpers.ts": "export const b = 1;\n",
                     "app.ts": "import { a } from '@core';\nimport { b } from '~u';\n"})
        self.git("rm", "-q", "src/lib/index.ts", "src/helpers.ts")
        self.assertEqual(self.warnings(), [("src/helpers.ts", "broken", "app.ts", 2),
                                           ("src/lib/index.ts", "broken", "app.ts", 1)])

    def test_unsupported_caller_of_a_deleted_file_is_listed(self):
        self.commit({"api.ts": "export const a = 1;\n", "main.go": "// api\n",
                     "App.vue": "<script>\nimport { a } from './api'\n</script>\n"})
        self.git("rm", "-q", "api.ts")
        self.assertEqual([r["path"] for r in self.report()["skipped"]], ["App.vue"])

    def test_module_replaced_by_a_package_without_the_name(self):
        self.commit({"foo.py": "a = 1\nb = 2\n" + TOTALS, "app.py": "from foo import b\n"})
        self.git("rm", "-q", "foo.py")
        self.stage({"foo/__init__.py": "class Other:\n    pass\n"})
        self.assertEqual(self.warnings(), [("foo.py", "broken", "app.py", 1)])

    def test_script_replaced_by_another_suffix_without_the_name(self):
        self.commit({"foo.js": "export const a = 1;\nexport const b = 2;\n",
                     "app.js": "import { b } from './foo';\n"})
        self.git("rm", "-q", "foo.js")
        self.stage({"foo.ts": "export class Other {}\n"})
        self.assertEqual(self.warnings(), [("foo.js", "broken", "app.js", 1)])


class ForgottenFileTests(CommitCheckTests):
    def only(self, path, importer, line=1):
        self.assertEqual(self.warnings(), [(path, "untracked", importer, line)])

    def test_stub_is_staged_without_its_module(self):
        self.stage({"app.py": "from pkg.t import x\n", "pkg/__init__.py": "", "pkg/t.pyi": "x: int\n"})
        self.write({"pkg/t.py": "x = 1\n"})
        self.only("pkg/t.py", "app.py")

    def test_declaration_is_staged_without_its_script(self):
        self.stage({"app.js": "import { a } from './t';\n", "t.d.ts": "export const a: number;\n"})
        self.write({"t.js": "export const a = 1;\n"})
        self.only("t.js", "app.js")

    def test_unstaged_star_import(self):
        self.commit({"pkg/__init__.py": ""})
        self.stage({"app.py": "from pkg import rate\n"})
        self.write({"pkg/__init__.py": "from .rates import *\n", "pkg/rates.py": "rate = 1\n"})
        self.assertEqual(self.warnings(), [("pkg/__init__.py", "unstaged", "app.py", 1)])

    def test_file_directly_under_base_url(self):
        self.commit({"tsconfig.json": '{"compilerOptions": {"baseUrl": "src"}}'})
        self.stage({"src/app.ts": "import { x } from 'utils';\n"})
        self.write({"src/utils.ts": "export const x = 1;\n"})
        self.only("src/utils.ts", "src/app.ts")

    def test_helper_next_to_conftest(self):
        self.commit({"tests/conftest.py": ""})
        self.stage({"tests/unit/test_a.py": "from helpers import x\n"})
        self.write({"tests/helpers.py": "x = 1\n"})
        self.only("tests/helpers.py", "tests/unit/test_a.py")

    def test_untracked_sibling_shadows_a_root_module(self):
        self.commit({"utils.py": "x = 1\n"})
        self.stage({"scripts/run.py": "import utils\n"})
        self.write({"scripts/utils.py": "x = 1\n"})
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.notes(), [("scripts/utils.py", "ambiguous")])

    def test_local_package_named_like_a_standard_module(self):
        self.commit({"calendar/__init__.py": ""})
        self.stage({"app.py": "from calendar.feed import x\n"})
        self.write({"calendar/feed.py": "x = 1\n"})
        self.only("calendar/feed.py", "app.py")

    def test_untracked_file_in_another_letter_case(self):
        self.stage({"app.ts": "import './Totals';\n"})
        self.write({"totals.ts": "export {};\n"})
        self.only("totals.ts", "app.ts")

    def test_regex_after_a_condition(self):
        self.stage({"app.js": "if (x) /`/.test(y);\nimport { a } from './t';\n"})
        self.write({"t.js": "export const a = 1;\n"})
        self.only("t.js", "app.js", 2)

    def test_element_after_another_expression(self):
        self.stage({"app.jsx": "const v = <a>{x}{<b>a ` b</b>}</a>;\nconst t = require('./t');\n"})
        self.write({"t.js": "exports.a = 1;\n"})
        self.only("t.js", "app.jsx", 2)

    def test_alias_in_a_referenced_config(self):
        self.commit({"tsconfig.json": '{"files": [], "references": [{"path": "./tsconfig.app.json"}]}',
                     "tsconfig.app.json": '{"compilerOptions": {"paths": {"@app/*": ["./src/*"]}}}'})
        self.stage({"src/main.ts": "import { x } from '@app/utils';\n"})
        self.write({"src/utils.ts": "export const x = 1;\n"})
        self.only("src/utils.ts", "src/main.ts")

    def test_sibling_distribution_in_a_monorepo(self):
        self.commit({"packages/core/pyproject.toml": '[project]\nname = "orbit-core"\n',
                     "packages/core/src/orbit_core/__init__.py": "",
                     "packages/api/pyproject.toml": '[project]\ndependencies = ["orbit-core"]\n',
                     "packages/api/src/orbit_api/__init__.py": ""})
        self.stage({"packages/api/src/orbit_api/routes.py": "from orbit_core.ids import new_id\n"})
        self.write({"packages/core/src/orbit_core/ids.py": "def new_id(): return 1\n"})
        self.only("packages/core/src/orbit_core/ids.py", "packages/api/src/orbit_api/routes.py")

    def test_package_imports_map(self):
        self.commit({"package.json": '{"imports": {"#db/*": "./src/db/*.js", "#log": {"default": "./src/log.js"}}}',
                     "src/log.js": "export const log = 1;\n", "src/old.js": "import { log } from '#log';\n"})
        self.stage({"src/report.js": "import { retry } from '#db/retry';\n"})
        self.write({"src/db/retry.js": "export const retry = 1;\n"})
        self.only("src/db/retry.js", "src/report.js")
        self.git("rm", "-q", "src/log.js")
        self.assertIn(("src/log.js", "broken", "src/old.js", 1), self.warnings())

    def test_workspace_package_exports(self):
        self.commit({"package.json": '{"workspaces": ["packages/*"]}',
                     "packages/fmt/package.json": '{"name": "@x/fmt", "exports": {".": "./src/index.ts", '
                                                  '"./money": {"import": "./src/currency.ts"}}}',
                     "packages/fmt/src/index.ts": "export const day = 1;\n",
                     "apps/a.ts": "import { day } from '@x/fmt';\n"})
        self.stage({"apps/b.ts": "import { euros } from '@x/fmt/money';\n"})
        self.write({"packages/fmt/src/currency.ts": "export const euros = 1;\n"})
        self.only("packages/fmt/src/currency.ts", "apps/b.ts")
        self.stage({"packages/fmt/src/index.ts": "export const week = 1;\n"})
        self.assertIn(("packages/fmt/src/index.ts", "broken", "apps/a.ts", 1), self.warnings())

    def test_config_key_is_not_a_dependency(self):
        self.commit({"pyproject.toml": '[project]\nversion = "1"\npackages = [\n    "plugins",\n]\n',
                     "setup.py": "from setuptools import setup\nsetup(\n    version = '1',\n)\n",
                     "setup.cfg": "[mypy]\nplugins = x\n"})
        self.stage({"app.py": "from version import V\nfrom plugins import P\n"})
        self.write({"version.py": "V = 1\n", "plugins/__init__.py": "P = 1\n"})
        self.assertEqual([w[0] for w in self.warnings()], ["plugins/__init__.py", "version.py"])

    def test_literal_import_module(self):
        self.stage({"app.py": "import importlib\nimportlib.import_module('totals')\n"})
        self.write({"totals.py": TOTALS})
        self.only("totals.py", "app.py", 2)

    def test_absolute_availability_does_not_spare_relative_import(self):
        self.commit({"shop/__init__.py": ""})
        guard = ("from importlib.util import find_spec\nif find_spec('collision_probe'):\n"
                 "    import collision_probe\n")
        self.stage({"shop/cart.py": guard + "__import__('collision_probe', globals(), level=1)\n",
                    "shop/ordinary.py": guard + "from .collision_probe import VALUE\n",
                    "shop/spare.py": "from importlib.util import find_spec\n"
                                     "if find_spec('.extra', __package__):\n    from .extra import VALUE\n",
                    "shop/optional.py": "try:\n    __import__('extra', globals(), level=1)\nexcept ImportError:\n    pass\n"})
        self.write({"collision_probe.py": "VALUE = 7\n", "shop/collision_probe.py": "VALUE = 42\n",
                    "shop/extra.py": "VALUE = 99\n"})
        self.assertEqual(self.warnings(), [("shop/collision_probe.py", "untracked", "shop/cart.py", 4),
                                           ("shop/collision_probe.py", "untracked", "shop/ordinary.py", 4)])
        self.assertEqual(set(self.notes()), {("collision_probe.py", "optional"), ("shop/extra.py", "optional")})
        self.assertEqual(self.run_tool("--check").returncode, 1)
        self.git("add", "shop/collision_probe.py")
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.run_tool("--check").returncode, 0)
        self.assertEqual(set(self.notes()), {("collision_probe.py", "optional"), ("shop/extra.py", "optional")})

    def test_explicit_absolute_builtin_import_with_keyword_spread(self):
        self.commit({"shop/__init__.py": ""})
        self.stage({"app.py": "__import__('totals', level=0, **{})\n",
                    "shop/explicit.py": "options = {'globals': globals()}\n__import__('leaf', level=0, **options)\n",
                    "shop/implicit.py": "__import__('other', **options)\n",
                    "shop/positive.py": "__import__('extra', globals(), level=1, **options)\n"})
        self.write({"totals.py": TOTALS, "leaf.py": "VALUE = 1\n", "other.py": "VALUE = 2\n",
                    "shop/extra.py": "VALUE = 3\n", "extra.py": "VALUE = 4\n"})
        self.assertEqual(self.warnings(), [("leaf.py", "untracked", "shop/explicit.py", 2),
                                           ("totals.py", "untracked", "app.py", 1)])
        self.assertEqual(self.run_tool("--check").returncode, 1)
        self.git("add", "leaf.py", "totals.py")
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.run_tool("--check").returncode, 0)

    def test_literal_builtin_relative_import_with_absolute_decoy(self):
        self.commit({"shop/__init__.py": "", "shop/sub/__init__.py": "", "totals.py": "VALUE = 0\n"})
        self.stage({"shop/sub/__init__.py": "__import__('catalog', globals(), level=1)\n",
                    "shop/sub/cart.py": "__import__('totals', globals(), locals(), (), 2)\n",
                    "shop/sub/summary.py": "__import__(name='totals', globals=globals(), level=2)\n",
                    "shop/sub/plain.py": "__import__('totals', level=0)\n",
                    "shop/sub/optional.py": "try:\n    __import__('extra', globals(), level=2)\nexcept ImportError:\n    pass\n"})
        self.write({"shop/totals.py": "VALUE = 1\n", "shop/extra.py": "VALUE = 2\n", "shop/sub/catalog.py": "VALUE = 3\n"})
        self.assertEqual(self.warnings(), [("shop/sub/catalog.py", "untracked", "shop/sub/__init__.py", 1),
                                           ("shop/totals.py", "untracked", "shop/sub/cart.py", 1),
                                           ("shop/totals.py", "untracked", "shop/sub/summary.py", 1)])
        self.assertIn(("shop/extra.py", "optional"), self.notes())
        self.assertEqual(self.run_tool("--check").returncode, 1)
        self.git("add", "shop/totals.py", "shop/sub/catalog.py")
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.run_tool("--check").returncode, 0)

    def test_untracked_directory_link_is_a_note(self):
        self.stage({"app.py": "from ln.q import b\n"})
        self.write({"real/q.py": "b = 1\n"})
        link_folder(self, "ln", "real")
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.notes(), [("ln", "link")])


class NotCheckedTests(CommitCheckTests):
    def test_bundle_is_listed(self):
        self.stage({"b.js": "run(function(require, module) {\n  require('./t');\n});\n"})
        self.assertEqual([r["path"] for r in self.report()["skipped"]], ["b.js"])

    def test_wrong_type_in_workspaces(self):
        for value in ('true', '{"packages": 3}', '"packages/*"', '[3, null]'):
            self.stage({"a.js": "import 'x';\n", "package.json": '{"workspaces": %s}' % value})
            self.assertEqual(self.warnings(), [])

    def test_deeply_nested_package_json(self):
        self.stage({"a.js": "import '#x';\n", "package.json": '{"imports": {"#x": ' + "[" * 3000 + "]" * 3000 + "}}"})
        self.assertEqual(self.warnings(), [])

    def test_stub_mdx_and_script_without_suffix_are_listed(self):
        self.stage({"a.pyi": "x: int\n", "b.mdx": "import './x'\n", "LICENSE": "text\n",
                    "bin/tool": "#!/usr/bin/env python3\nimport totals\n"})
        self.assertEqual([r["path"] for r in self.report()["skipped"]], ["a.pyi", "b.mdx", "bin/tool"])

    def test_new_relative_import_that_matches_nothing(self):
        self.stage({"b/x.ts": "import { u } from './u';\n", "c/y.py": "from .gone import z\n"})
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.notes(), [("b/x.ts", "unresolved"), ("c/y.py", "unresolved")])

    def test_new_import_of_platform_files(self):
        self.stage({"app.tsx": "import { B } from './B';\n", "B.ios.tsx": "export const B = 1;\n"})
        self.assertEqual(self.notes(), [])

    def test_built_extension_on_disk(self):
        self.stage({"pkg/__init__.py": "from ._speed import x\n"})
        self.write({"pkg/_speed.cpython-313-darwin.so": "", ".git/info/exclude": "*.so\n"})
        self.assertEqual(self.notes(), [])

    def test_both_candidates_are_named(self):
        self.stage({"app.js": "import './t';\n"})
        self.write({"t.ts": "", "t.js": ""})
        row, = self.report()["notes"]
        self.assertIn("t.js", row["detail"])


class SearchCostTests(CommitCheckTests):
    def test_modules_that_give_away_each_others_names(self):
        for suffix, line, use in ((".py", "from .m%d import *\n", "from shop.m0 import nothing\n"),
                                  (".js", "export * from './m%d.js';\n", "import { nothing } from './shop/m0.js';\n")):
            with self.subTest(suffix=suffix):
                self.setUp()
                modules = {f"shop/m{i}{suffix}": "".join(line % j for j in range(9) if j != i) for i in range(9)}
                self.commit({"shop/__init__.py": "", **modules})
                self.stage({"run" + suffix: use, "shop/m3" + suffix: modules["shop/m3" + suffix] + "\n"})
                with mock.patch.object(commitcheck._Check, "star_target", autospec=True,
                                       side_effect=commitcheck._Check.star_target) as follow:
                    commitcheck.check(self.root)
                self.assertLess(follow.call_count, 1000)

    def test_class_that_many_files_use(self):
        for suffix, before, use in ((".py", "class Cart:\n    pass\n", "from shop import base\n\nbase.Cart()\n"),
                                    (".ts", "export default { Cart: 1 };\n", "import base from '../shop/base';\nbase.Cart;\n")):
            with self.subTest(suffix=suffix):
                self.setUp()
                self.commit({"shop/__init__.py": "", "shop/base" + suffix: before, **{f"app/c{i}{suffix}": use for i in range(40)}})
                self.stage({"shop/base" + suffix: before.replace("Cart", "Basket")})
                with mock.patch.object(supply.re, "compile", wraps=supply.re.compile) as compiled:
                    self.assertEqual(len(commitcheck.check(self.root)["warnings"]), 40)
                self.assertLess(sum("Cart" in call.args[0] for call in compiled.call_args_list), 10)

    def test_many_data_files(self):
        names = [f"table{i}.csv" for i in range(60)]
        source = "from pathlib import Path\n\nHERE = Path(__file__).parent\n" + "".join(f"(HERE / '{name}').read_text()\n" for name in names)
        self.commit({"make.py": "from pathlib import Path\n\nPath(__file__).with_name('table7.csv').write_text('x')\n"})
        self.stage({"load.py": source})
        self.write(dict.fromkeys(names, "x\n"))
        with mock.patch.object(supply, "_git", wraps=supply._git) as git:
            report = commitcheck.check(self.root)
        self.assertEqual(len(report["warnings"]), 59)
        self.assertEqual([(note["path"], note["state"]) for note in report["notes"]], [("table7.csv", "ambiguous")])
        self.assertLess(git.call_count, 10)

    def test_long_line_of_imports_in_an_unchanged_component(self):
        self.commit({"src/Button.ts": "export const a = 1;\n", "src/Page.vue": "<script>" + "import " * 60_000 + "</script>\n"})
        self.git("rm", "-q", "src/Button.ts")
        started = time.process_time()
        commitcheck.check(self.root)
        self.assertLess(time.process_time() - started, 10)

    def test_removed_picture_with_a_short_name(self):
        self.commit({"1.png": "x\n", "2.png": "x\n", "show.js": "draw('1.png');\n", **{f"m{i}.js": "f(1);\n" for i in range(5)}})
        self.git("rm", "-q", "1.png")
        self.assertEqual(commitcheck.check(self.root)["checked"], 1)


class LexerCostTests(unittest.TestCase):
    def finishes(self, text, path="a.jsx"):
        started = time.monotonic()
        jsimports.parse(path, text)
        self.assertLess(time.monotonic() - started, 5)

    def test_unclosed_nested_elements(self):
        self.finishes("x = " + "<a>{" * 200)

    def test_nested_flow_generics(self):
        self.finishes("const f = " + "<T>(x: T) => { return " * 60)

    def test_many_namespaces(self):
        self.finishes("".join(f"const v{n} = require('./m{n}'); v{n}.a();\n" for n in range(4000)), "a.js")

    def test_unfinished_regexes_and_strings(self):
        self.finishes("(/[a" * 100000, "a.js")
        self.assertIsNone(jsimports.parse("a.js", "(/[a" * 100000))
        self.finishes("'\\" * 100000, "a.js")


class DependencyFileTests(unittest.TestCase):
    def names(self, path, text):
        return pyimports.requirements(path, text)

    def test_extras_are_not_requirements(self):
        for path, text in (
                ("pyproject.toml", '[project.optional-dependencies]\ncli = ["click"]\n[dependency-groups]\ncli = [\n  "click",\n]\n'),
                ("setup.py", "setup(extras_require={'cli': ['click'], 'x': ['click>=8']})"),
                ("setup.cfg", "[options.extras_require]\ncli =\n    click>=8\n")):
            self.assertEqual(self.names(path, text), {"click"}, path)

    def test_time_grows_with_size_only(self):
        started = time.monotonic()
        for path in ("pyproject.toml", "setup.cfg", "setup.py", "environment.yml", "requirements.txt"):
            for text in ("\n" * 250_000, "a" * 250_000, "-" * 250_000, "a_requires" * 25_000,
                         "a_requires\n" * 22_000, "requires=[" * 25_000, "[" * 250_000, "' " * 120_000):
                self.names(path, text)
        self.assertLess(time.monotonic() - started, 10)

    def test_reads_each_format(self):
        self.assertEqual(self.names("requirements-dev.txt", "# c\n-r base.txt\nredis[hiredis]>=4\nMy_Pkg\n"),
                         {"redis", "my-pkg"})
        self.assertEqual(self.names("pyproject.toml", '[project]\nname = "shop"\ndependencies = [\n  "redis[x]>=4", # "no"\n'
                                    '  "attrs",\n]\n[project.optional-dependencies]\ndev = ["pytest"]\n'
                                    '[tool.poetry.dependencies]\nclick = "^8"\n[tool.ruff]\nsrc = ["a"]\n')
                         , {"redis", "attrs", "pytest", "click"})
        self.assertEqual(self.names("setup.py", "setup(name='a', install_requires=['redis[x]', 'attrs'], packages=['b'])"),
                         {"redis", "attrs"})
        self.assertEqual(self.names("setup.cfg", "[options]\npackages = b\ninstall_requires =\n    redis>=4\n    attrs\n"),
                         {"redis", "attrs"})
        self.assertEqual(self.names("environment.yml", "name: shop\ndependencies:\n  - numpy=1.2\n  - pip:\n    - redis\n"),
                         {"numpy", "pip", "redis"})


if __name__ == "__main__":
    unittest.main()
