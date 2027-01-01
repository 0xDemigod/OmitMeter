import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOL = Path(os.environ.get("OMITMETER_TOOL", ROOT / "omitmeter.py"))
TOTALS = "def subtotal(items):\n    return sum(items)\n"
USES = "from shop.totals import subtotal\n"


class CommitCheckTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "repo"
        self.root.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(HOME=folder.name, XDG_CONFIG_HOME=folder.name, GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q", "--template=")

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", str(self.root), "-c", "user.name=Test",
             "-c", "user.email=t@example.test", "-c", "maintenance.auto=false",
             "-c", "gc.auto=0", *args], env=self.env)

    def write(self, files):
        for name, text in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def commit(self, files):
        self.write(files)
        self.git("add", "-f", "--", *files)
        self.git("commit", "-qm", "base")

    def stage(self, files):
        self.write(files)
        self.git("add", "--", *files)

    def run_tool(self, *args):
        return subprocess.run([sys.executable, "-B", str(TOOL), str(self.root), *args],
                              env=self.env, capture_output=True, text=True)

    def report(self, *args):
        done = self.run_tool("--json", *args)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)["missing"]

    def warnings(self, *args):
        return [(w["path"], w["state"], w["importer"], w["line"])
                for w in self.report(*args)["warnings"]]

    def notes(self):
        return [(n["path"], n["state"]) for n in self.report()["notes"]]


class UntrackedTests(CommitCheckTests):
    def test_names_importer_line_and_path_then_clears_after_staging(self):
        self.commit({"shop/__init__.py": "", "shop/cart.py": "x = 1\n"})
        self.stage({"shop/cart.py": "import os\n\n" + USES})
        self.write({"shop/totals.py": TOTALS})
        self.assertEqual(self.warnings(), [("shop/totals.py", "untracked", "shop/cart.py", 3)])
        self.assertEqual(self.run_tool("--check").returncode, 1)
        text = self.run_tool().stdout
        self.assertIn("'shop/totals.py' needed by 'shop/cart.py' line 3", text)
        self.git("add", "shop/totals.py")
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.run_tool("--check").returncode, 0)

    def test_does_not_change_the_repository(self):
        self.commit({"shop/cart.py": "x = 1\n"})
        self.stage({"shop/cart.py": "from .totals import subtotal\n"})
        self.write({"shop/totals.py": TOTALS})
        index = self.root / ".git" / "index"

        def state():
            files = {p.relative_to(self.root): p.read_bytes()
                     for p in self.root.rglob("*") if p.is_file()}
            return files, index.stat().st_mtime_ns

        before = state()
        self.assertTrue(self.warnings())
        self.assertEqual(state(), before)

    def test_works_before_the_first_commit(self):
        self.stage({"shop/cart.py": "from .totals import subtotal\n"})
        self.write({"shop/totals.py": TOTALS})
        self.assertEqual(self.warnings(), [("shop/totals.py", "untracked", "shop/cart.py", 1)])

    def test_finds_script_siblings_and_nested_project_roots(self):
        self.commit({"scripts/run.py": "x = 1\n", "api/app/__init__.py": "", "api/app/main.py": ""})
        self.stage({"scripts/run.py": "import helpers\n", "api/app/main.py": "from app.models import A\n"})
        self.write({"scripts/helpers.py": "", "api/app/models.py": "A = 1\n"})
        self.assertEqual({w[0] for w in self.warnings()},
                         {"scripts/helpers.py", "api/app/models.py"})

    def test_intent_to_add_is_not_in_the_commit(self):
        self.commit({"shop/cart.py": "x = 1\n"})
        self.stage({"shop/cart.py": "from .totals import subtotal\n"})
        self.write({"shop/totals.py": TOTALS})
        self.git("add", "-N", "shop/totals.py")
        self.assertEqual(self.warnings(), [("shop/totals.py", "intent-to-add", "shop/cart.py", 1)])

    def test_more_than_twelve_staged_paths_are_still_checked(self):
        self.commit({"shop/cart.py": "x = 1\n"})
        self.stage({"shop/cart.py": "from .totals import subtotal\n",
                    **{f"notes/{n}.txt": "x\n" for n in range(12)}})
        self.write({"shop/totals.py": TOTALS})
        self.assertEqual([w[0] for w in self.warnings()], ["shop/totals.py"])


class PartialStagingTests(CommitCheckTests):
    def test_name_that_only_exists_in_the_unstaged_copy(self):
        self.commit({"shop/totals.py": TOTALS, "shop/cart.py": "x = 1\n"})
        self.stage({"shop/cart.py": "from shop.totals import tax\n"})
        self.write({"shop/totals.py": TOTALS + "def tax(x):\n    return x\n"})
        self.assertEqual(self.warnings(), [("shop/totals.py", "unstaged", "shop/cart.py", 1)])
        self.git("add", "shop/totals.py")
        self.assertEqual(self.warnings(), [])

    def test_attribute_on_an_imported_module(self):
        self.commit({"shop/__init__.py": "", "shop/totals.py": TOTALS, "shop/cart.py": ""})
        self.stage({"shop/cart.py": "from shop import totals\n\ntotals.tax(1)\n"})
        self.write({"shop/totals.py": TOTALS + "def tax(x):\n    return x\n"})
        self.assertEqual(self.warnings(), [("shop/totals.py", "unstaged", "shop/cart.py", 3)])

    def test_name_that_never_existed_is_not_a_forgotten_file(self):
        self.commit({"shop/totals.py": TOTALS, "shop/cart.py": "x = 1\n"})
        self.stage({"shop/cart.py": "from shop.totals import typo\n"})
        self.assertEqual(self.warnings(), [])


class CallerTests(CommitCheckTests):
    def setUp(self):
        super().setUp()
        self.commit({"shop/totals.py": TOTALS, "shop/cart.py": USES})

    def test_rename_breaks_an_unchanged_caller(self):
        self.git("mv", "shop/totals.py", "shop/sums.py")
        report = self.report()["warnings"]
        self.assertEqual([(w["path"], w["state"], w["importer"], w["line"]) for w in report],
                         [("shop/totals.py", "broken", "shop/cart.py", 1)])
        self.assertIn("shop/sums.py", report[0]["detail"])

    def test_unstaged_caller_fix_is_the_file_to_stage(self):
        self.git("mv", "shop/totals.py", "shop/sums.py")
        self.write({"shop/cart.py": USES.replace("totals", "sums")})
        self.assertEqual(self.warnings(), [("shop/cart.py", "unstaged", "shop/cart.py", 1)])
        self.git("add", "shop/cart.py")
        self.assertEqual(self.warnings(), [])

    def test_deleted_module(self):
        self.git("rm", "-q", "shop/totals.py")
        self.assertEqual(self.warnings(), [("shop/totals.py", "broken", "shop/cart.py", 1)])

    def test_removed_function(self):
        self.stage({"shop/totals.py": TOTALS.replace("subtotal", "items_total")})
        self.assertEqual(self.warnings(), [("shop/totals.py", "broken", "shop/cart.py", 1)])

    def test_intact_rename(self):
        self.git("mv", "shop/totals.py", "shop/sums.py")
        self.stage({"shop/cart.py": USES.replace("totals", "sums")})
        self.assertEqual(self.warnings(), [])

    def test_unrelated_edit_of_a_file_with_an_old_missing_import(self):
        self.stage({"shop/cart.py": USES + "import shop.gone\n"})
        self.git("commit", "-qm", "broken")
        self.write({"shop/gone.py": ""})
        self.stage({"shop/cart.py": USES + "import shop.gone\n\n# note\n"})
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.notes(), [("shop/gone.py", "already-missing")])


class ExportTests(CommitCheckTests):
    def check(self, initializer):
        self.commit({"shop/__init__.py": initializer, "shop/cart.py": ""})
        self.stage({"shop/cart.py": "from shop import rate\n"})
        self.write({"shop/rate.py": ""})

    def test_submodule_when_the_initializer_has_no_such_name(self):
        self.check("")
        self.assertEqual(self.warnings(), [("shop/rate.py", "untracked", "shop/cart.py", 1)])

    def test_initializer_constant_wins(self):
        self.check("rate = 3\n")
        self.assertEqual(self.warnings(), [])

    def test_dynamic_initializer_is_ambiguous(self):
        self.check("def __getattr__(name):\n    return 1\n")
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.notes(), [("shop/rate.py", "ambiguous")])


class RegressionTests(CommitCheckTests):
    def test_package_initializer_importing_its_own_submodule(self):
        for code in ("from . import stats\n", "from bot import stats\n"):
            with self.subTest(code=code):
                self.stage({"bot/__init__.py": code})
                self.write({"bot/stats.py": ""})
                self.assertEqual(self.warnings(), [("bot/stats.py", "untracked", "bot/__init__.py", 1)])

    def test_same_package_name_in_another_service(self):
        self.commit({"api/app/__init__.py": "", "api/app/main.py": "", "worker/app/__init__.py": "",
                     "worker/app/db.py": "session = 1\n"})
        self.stage({"api/app/main.py": "from app.db import session\n"})
        self.write({"api/app/db.py": "session = 2\n"})
        self.assertEqual([w[0] for w in self.warnings()], ["api/app/db.py"])

    def test_plain_module_has_no_submodules(self):
        self.commit({"shop.py": "", "app.py": ""})
        self.stage({"app.py": "from shop import rate\n"})
        self.write({"shop/rate.py": ""})
        self.assertEqual(self.warnings(), [])

    def test_content_mode_accepts_a_module_that_became_a_package(self):
        self.commit({"store.py": "def get():\n    return 1\n", "main.py": "from store import get\n"})
        self.git("rm", "-q", "store.py")
        self.stage({"store/__init__.py": "def get():\n    return 2\n"})
        self.assertEqual(self.run_tool("--content", "--check").returncode, 0)

    def test_content_mode_does_not_blame_the_importer_of_an_untracked_file(self):
        self.commit({"app/__init__.py": "", "app/flags.py": "ON = True\n",
                     "app/main.py": "from app import flags\n\nprint(flags.ON)\n"})
        self.git("rm", "-q", "--cached", "app/flags.py")
        report = json.loads(self.run_tool("--content", "--json").stdout)
        self.assertEqual([w["path"] for w in report["missing"]["warnings"]], ["app/flags.py"])
        self.assertIsNone(report["candidate"])


class SecondRegressionTests(CommitCheckTests):
    def test_star_chain_names_the_file_with_the_change(self):
        self.commit({"bill/__init__.py": "from .models import *\n", "bill/models.py": "class A:\n    pass\n",
                     "lib/index.ts": "export * from './bank';\n", "lib/bank/index.ts": "export * from './iban';\n",
                     "lib/bank/iban.ts": "export const a = 1;\n"})
        self.stage({"report.py": "from bill import A, B\n", "pay.ts": "import { a, b } from './lib';\n"})
        self.write({"bill/models.py": "class A:\n    pass\nclass B:\n    pass\n",
                    "lib/bank/iban.ts": "export const a = 1;\nexport const b = 2;\n"})
        self.assertEqual(self.warnings(), [("bill/models.py", "unstaged", "report.py", 1),
                                           ("lib/bank/iban.ts", "unstaged", "pay.ts", 1)])
        self.git("add", "-A")
        self.assertEqual(self.warnings(), [])

    def test_removed_name_behind_a_star_import(self):
        self.commit({"bill/__init__.py": "from .models import *\n", "bill/models.py": "A = B = 1\n",
                     "report.py": "from bill import A, B\n"})
        self.stage({"bill/models.py": "A = 1\n"})
        self.assertEqual(self.warnings(), [("bill/models.py", "broken", "report.py", 1)])

    def test_reraised_import_error_is_not_optional(self):
        self.stage({"app.py": "try:\n    from core import x\nexcept ImportError as e:\n"
                              "    raise RuntimeError('reinstall') from e\n"})
        self.write({"core.py": "x = 1\n"})
        self.assertEqual(self.warnings(), [("core.py", "untracked", "app.py", 2)])

    def test_stub_only_module(self):
        self.stage({"etl/a.py": "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from ._rows import Row\n"})
        self.write({"etl/_rows.pyi": "class Row: ...\n"})
        self.assertEqual(self.warnings(), [("etl/_rows.pyi", "untracked", "etl/a.py", 3)])

    def test_moved_file_whose_own_import_breaks(self):
        self.commit({"app/__init__.py": "", "app/web/__init__.py": "", "app/text.py": "def clean(s):\n    return s\n",
                     "app/slugs.py": "import re\nfrom .text import clean\n\n\ndef slug(s):\n    return clean(s)\n",
                     "src/config.js": "", "src/net/a.js": "",
                     "src/retry.js": "import c from './config.js';\n\nexport const retries = c.retries;\n"})
        self.git("mv", "app/slugs.py", "app/web/slugs.py")
        self.git("mv", "src/retry.js", "src/net/retry.js")
        self.assertEqual(self.warnings(), [("app/web/slugs.py", "broken", "app/web/slugs.py", 2),
                                           ("src/net/retry.js", "broken", "src/net/retry.js", 1)])
        self.write({"app/web/slugs.py": "import re\nfrom ..text import clean\n"})
        self.assertEqual([w[1] for w in self.warnings()], ["unstaged", "broken"])

    def test_member_of_a_require_call(self):
        self.commit({"util.js": "exports.a = 1;\n"})
        self.stage({"cli.js": "const a = require('./util').a;\nconst b = require('./util').b;\n"})
        self.write({"util.js": "exports.a = 1;\nexports.b = 2;\n"})
        self.assertEqual(self.warnings(), [("util.js", "unstaged", "cli.js", 2)])

    def test_jsx_text_after_a_generic_element(self):
        self.stage({"a.tsx": "const v = (\n  <div>\n    <h1>Here's how</h1>\n    <p>Write import X from \"./x\"; first.</p>\n"
                             "    <List<Row, () => void> rows={r} />\n  </div>\n);\n"})
        self.write({"x.ts": ""})
        self.assertEqual(self.warnings(), [])

    def test_content_mode_accepts_deleting_an_optional_module(self):
        self.commit({"plot/__init__.py": "", "plot/gpu.py": "def draw():\n    pass\n",
                     "plot/render.py": "try:\n    from plot.gpu import draw\nexcept ImportError:\n    draw = None\n"})
        self.git("rm", "-q", "plot/gpu.py")
        self.assertEqual(self.run_tool("--content", "--check").returncode, 0)


class QuietTests(CommitCheckTests):
    def setUp(self):
        super().setUp()
        self.commit({"shop/cart.py": "x = 1\n", ".gitignore": "shop/local.py\n"})

    def test_comments_and_strings(self):
        self.stage({"shop/cart.py": '# from .totals import x\n"""import shop.totals"""\n'
                                    's = "from .totals import x"\n'})
        self.write({"shop/totals.py": ""})
        self.assertEqual(self.warnings(), [])

    def test_ignored_module_is_a_note(self):
        self.stage({"shop/cart.py": "from .local import x\n"})
        self.write({"shop/local.py": "x = 1\n"})
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.notes(), [("shop/local.py", "ignored")])

    def test_global_ignore_file_is_honoured(self):
        excludes = self.root.parent / "ignore-these"
        excludes.write_text("secret.py\n")
        (self.root.parent / ".gitconfig").write_text(f"[core]\n\texcludesFile = {excludes.as_posix()}\n")
        self.stage({"shop/cart.py": "from .secret import x\n"})
        self.write({"shop/secret.py": ""})
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.notes(), [("shop/secret.py", "ignored")])

    def test_optional_import_is_a_note(self):
        self.stage({"shop/cart.py": "try:\n    from . import fast\nexcept ImportError:\n    fast = None\n"})
        self.write({"shop/fast.py": ""})
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.notes(), [("shop/fast.py", "optional")])

    def test_unparsed_and_unsupported_files_are_listed(self):
        self.stage({"shop/cart.py": "def (\n", "web/App.vue": "<script></script>\n"})
        skipped = {row["path"] for row in self.report()["skipped"]}
        self.assertEqual(skipped, {"shop/cart.py", "web/App.vue"})
        self.assertIn("Not checked", self.run_tool().stdout)


class ScriptTests(CommitCheckTests):
    def case(self, importer, code, local):
        self.commit({importer: "\n"})
        self.stage({importer: code})
        self.write(local)
        return [(w["path"], w["line"]) for w in self.report()["warnings"]]

    def test_relative_module(self):
        found = self.case("web/cart.js", "import { a } from './totals';\n",
                          {"web/totals.js": "export const a = 1;\n"})
        self.assertEqual(found, [("web/totals.js", 1)])

    def test_js_specifier_for_a_ts_source(self):
        found = self.case("src/cart.ts", "import { a } from './totals.js';\n",
                          {"src/totals.ts": "export const a = 1;\n"})
        self.assertEqual(found, [("src/totals.ts", 1)])

    def test_re_export(self):
        found = self.case("src/index.ts", "export const b = 1;\nexport * from './totals';\n",
                          {"src/totals.ts": "export const a = 1;\n"})
        self.assertEqual(found, [("src/totals.ts", 2)])

    def test_require_and_dynamic_import(self):
        found = self.case("web/cart.js", "const a = require('./a');\nawait import('./b');\n",
                          {"web/a.js": "", "web/b/index.js": ""})
        self.assertEqual(found, [("web/a.js", 1), ("web/b/index.js", 2)])

    def test_tsconfig_paths(self):
        self.commit({"tsconfig.json": '{\n  // alias\n  "compilerOptions": '
                                      '{"baseUrl": ".", "paths": {"@/*": ["src/*"]},},\n}\n'})
        found = self.case("src/cart.ts", "import { a } from '@/totals';\n", {"src/totals.ts": ""})
        self.assertEqual(found, [("src/totals.ts", 1)])

    def test_comments_strings_regex_and_jsx_text(self):
        code = ("// import './t'\n/* require('./t') */\nconst s = \"import './t'\";\n"
                "const m = `require('./t')`;\nconst r = /require\\('.\\/t'\\)/;\n"
                "const v = <p>Don't require('./t') here</p>;\n")
        self.assertEqual(self.case("web/cart.jsx", code, {"web/t.js": ""}), [])

    def test_ambiguous_extension(self):
        self.assertEqual(self.case("web/cart.js", "import './t';\n",
                                   {"web/t.js": "", "web/t.ts": ""}), [])
        self.assertEqual(self.report()["notes"][0]["state"], "ambiguous")

    def test_named_export_that_is_only_unstaged(self):
        self.commit({"web/totals.js": "export const a = 1;\n"})
        self.commit({"web/cart.js": "\n"})
        self.stage({"web/cart.js": "import { a, tax } from './totals';\n"})
        self.write({"web/totals.js": "export const a = 1;\nexport const tax = 2;\n"})
        self.assertEqual(self.warnings(), [("web/totals.js", "unstaged", "web/cart.js", 1)])


class CommonJsTests(CommitCheckTests):
    def names(self, before, after, code):
        self.commit({"lib/db.js": before, "app.js": "\n"})
        self.stage({"app.js": code})
        self.write({"lib/db.js": after})
        return [(w[0], w[1], w[3]) for w in self.warnings()]

    def test_destructured_export_that_is_only_unstaged(self):
        found = self.names("exports.open = 1;\n", "exports.open = 1;\nexports.close = 2;\n",
                           "const { open, close } = require('./lib/db');\n")
        self.assertEqual(found, [("lib/db.js", "unstaged", 1)])

    def test_property_of_a_required_module(self):
        found = self.names("module.exports = { open: 1 };\n", "module.exports = { open: 1, close() {} };\n",
                           "const db = require('./lib/db');\n\ndb.close();\n")
        self.assertEqual(found, [("lib/db.js", "unstaged", 3)])

    def test_computed_exports_stay_quiet(self):
        found = self.names("module.exports = { ...rest };\n", "module.exports = { close: 1 };\n",
                           "const { close } = require('./lib/db');\n")
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
