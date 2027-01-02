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


class AlternateIndexTests(CommitCheckTests):
    def setUp(self):
        super().setUp()
        self.commit({"shop/cart.py": "x = 1\n"})
        self.stage({"shop/cart.py": USES, "shop/totals.py": TOTALS})
        self.normal = self.root / ".git" / "index"
        self.alternate = self.root / ".git" / "alternate test index"
        self.git_with_index(str(self.alternate), "read-tree", "HEAD")
        self.git_with_index(str(self.alternate), "add", "--", "shop/cart.py")

    def git_with_index(self, value, *args):
        env = dict(self.env, GIT_INDEX_FILE=value)
        return subprocess.check_output(
            ["git", "-C", str(self.root), "-c", "maintenance.auto=false",
             "-c", "gc.auto=0", *args], env=env, timeout=30)

    def run_with_index(self, value, *args, extra=None):
        env = dict(self.env, GIT_INDEX_FILE=value, PYTHONIOENCODING="utf-8")
        if extra:
            env.update(extra)
        return subprocess.run([sys.executable, "-B", str(TOOL), str(self.root), *args],
                              cwd=self.root, env=env, capture_output=True, text=True,
                              encoding="utf-8", timeout=30)

    def index_state(self):
        return [(p.read_bytes(), p.stat().st_mtime_ns) for p in (self.normal, self.alternate)]

    def assert_refused(self, done):
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertEqual(done.stdout, "")
        self.assertIn("GIT_INDEX_FILE", done.stderr)
        self.assertNotIn(str(self.root), done.stderr)
        self.assertNotIn(self.alternate.name, done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def test_refuses_incomplete_alternate_when_normal_index_is_complete(self):
        clean = self.run_tool("--check", "--json")
        self.assertEqual(clean.returncode, 0, clean.stderr)
        self.assertEqual(json.loads(clean.stdout)["missing"]["warnings"], [])
        self.assertEqual(set(self.git("diff", "--cached", "--name-only").splitlines()),
                         {b"shop/cart.py", b"shop/totals.py"})
        values = [str(self.alternate), os.path.relpath(self.alternate, self.root)]
        for value in values:
            with self.subTest(value=value):
                self.assertEqual(self.git_with_index(value, "diff", "--cached", "--name-only").splitlines(),
                                 [b"shop/cart.py"])
                before = self.index_state()
                self.assert_refused(self.run_with_index(value, "--check", "--json"))
                self.assertEqual(self.index_state(), before)

    def test_refuses_complete_alternate_when_normal_index_is_incomplete(self):
        self.git("reset", "-q", "--", "shop/totals.py")
        value = str(self.alternate)
        self.git_with_index(value, "add", "--", "shop/totals.py")
        self.assertEqual(set(self.git_with_index(value, "diff", "--cached", "--name-only").splitlines()),
                         {b"shop/cart.py", b"shop/totals.py"})
        warned = self.run_tool("--check", "--json")
        self.assertEqual(warned.returncode, 1, warned.stderr)
        self.assertEqual([w["path"] for w in json.loads(warned.stdout)["missing"]["warnings"]],
                         ["shop/totals.py"])
        before = self.index_state()
        self.assert_refused(self.run_with_index(value, "--check", "--json"))
        self.assertEqual(self.index_state(), before)

    def test_refuses_explicit_normal_index_and_empty_override(self):
        # Git can supply its ordinary index even for an as-is commit hook.
        # The CLI cannot establish supported manual mode from its pathname.
        values = [str(self.normal), os.path.relpath(self.normal, self.root)]
        for value in values:
            self.assertEqual(set(self.git_with_index(value, "diff", "--cached", "--name-only").splitlines()),
                             {b"shop/cart.py", b"shop/totals.py"})
        before = self.index_state()
        for value in values + ["", str(self.root / "nonexistent index"), str(self.root)]:
            with self.subTest(value=value):
                self.assert_refused(self.run_with_index(value, "--check", "--json"))
                self.assertEqual(self.index_state(), before)

    def test_other_repository_modes_do_not_emit_a_report_or_create_files(self):
        snapshot = self.root.parent / "intent.json"
        done = self.run_tool("--snapshot", str(snapshot), "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        checkpoint = (snapshot.read_bytes(), snapshot.stat().st_mtime_ns)
        pending = self.root.parent / "pending.json"
        report = self.root.parent / "report.html"
        before = self.index_state()
        for args in [("--json",), ("--classic", "--json"), ("--worktree", "--json"),
                     ("--content", "--json"), ("--predict", "--json"),
                     ("--verify", str(snapshot), "--json"),
                     ("--snapshot", str(pending), "--json"), ("--html", str(report), "--json")]:
            with self.subTest(args=args):
                self.assert_refused(self.run_with_index(str(self.alternate), *args))
                self.assertEqual(self.index_state(), before)
                self.assertEqual((snapshot.read_bytes(), snapshot.stat().st_mtime_ns), checkpoint)
                self.assertFalse(pending.exists())
                self.assertFalse(report.exists())

    def test_refuses_before_git_access_and_leaves_demo_help_available(self):
        # A non-existent executable search path demonstrates early refusal.
        unavailable = {"PATH": str(self.root.parent / "no executable search path")}
        before = self.index_state()
        self.assert_refused(self.run_with_index(str(self.alternate), "--check", "--json", extra=unavailable))
        demo = self.run_with_index(str(self.alternate), "--demo", "--json", extra=unavailable)
        self.assertEqual(demo.returncode, 0, demo.stderr)
        self.assertEqual(json.loads(demo.stdout), json.loads(self.run_tool("--demo", "--json").stdout))
        help_result = self.run_with_index(str(self.alternate), "--help", extra=unavailable)
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertIn("usage:", help_result.stdout)
        self.assertEqual(self.index_state(), before)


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

    def test_package_initializer_reexporting_its_own_submodule_with_same_name(self):
        self.commit({"pkg/__init__.py": "", "pkg/helper.py": "VALUE = 1\n",
                     "pkg/relative/__init__.py": "", "pkg/absolute/__init__.py": ""})
        self.stage({"pkg/relative/__init__.py": "from . import helper as helper\n",
                    "pkg/absolute/__init__.py": "from pkg.absolute import helper as helper\n"})
        targets = {"pkg/relative/helper.py": "VALUE = 2\n",
                   "pkg/absolute/helper.py": "VALUE = 3\n"}
        self.write(targets)
        self.assertEqual(self.warnings(), [
            ("pkg/absolute/helper.py", "untracked", "pkg/absolute/__init__.py", 1),
            ("pkg/relative/helper.py", "untracked", "pkg/relative/__init__.py", 1)])
        self.assertEqual(self.run_tool("--check").returncode, 1)
        self.git("add", "--", *targets)
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.run_tool("--check").returncode, 0)

    def test_initializer_reexporting_parent_or_existing_binding(self):
        self.commit({"pkg/__init__.py": "", "pkg/helper.py": "VALUE = 1\n"})
        self.stage({"pkg/parent/__init__.py": "from .. import helper as helper\n",
                    "pkg/defined/__init__.py": "helper = 1\nfrom . import helper as helper\n",
                    "pkg/alias/__init__.py": "from . import helper as other\n"})
        self.write({"pkg/parent/helper.py": "VALUE = 2\n",
                    "pkg/defined/helper.py": "VALUE = 3\n",
                    "pkg/alias/helper.py": "VALUE = 4\n"})
        self.assertEqual(self.warnings(), [
            ("pkg/alias/helper.py", "untracked", "pkg/alias/__init__.py", 1)])
        self.assertEqual(self.run_tool("--check").returncode, 1)
        self.git("add", "--", "pkg/alias/helper.py")
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.run_tool("--check").returncode, 0)

    def test_self_reexport_with_prior_import_or_optional_guard(self):
        self.commit({"pkg/__init__.py": "", "pkg/earlier/other.py": "helper = 1\n"})
        self.stage({"pkg/earlier/__init__.py": "from .other import helper\nfrom . import helper as helper\n",
                    "pkg/guarded/__init__.py": "try:\n    from . import helper as helper\nexcept ImportError:\n    pass\n",
                    "pkg/presence/__init__.py": "from importlib.util import find_spec\n"
                                              "if find_spec('.helper', __package__):\n"
                                              "    from . import helper as helper\n"})
        self.write({"pkg/earlier/helper.py": "VALUE = 2\n",
                    "pkg/guarded/helper.py": "VALUE = 3\n",
                    "pkg/presence/helper.py": "VALUE = 4\n"})
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.notes(), [("pkg/guarded/helper.py", "optional"),
                                        ("pkg/presence/helper.py", "optional")])
        self.assertEqual(self.run_tool("--check").returncode, 0)

    def test_self_reexport_available_through_star_chain(self):
        self.commit({"pkg/__init__.py": "from . import helper as helper\n__all__ = ['helper']\n",
                     "pkg/helper.py": "VALUE = 42\n",
                     "pkg/sub/__init__.py": "from .. import *\n",
                     "pkg/sub/deep/__init__.py": "from .. import *\n"})
        use = "from . import helper\nRESULT = helper.VALUE\n"
        self.stage({"pkg/sub/consumer.py": use, "pkg/sub/deep/consumer.py": use})
        self.write({"pkg/sub/helper.py": "VALUE = 99\n", "pkg/sub/deep/helper.py": "VALUE = 100\n"})
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.notes(), [])
        self.assertEqual(self.run_tool("--check").returncode, 0)

    def test_missing_self_reexport_not_supplied_by_child_or_stub(self):
        for stub in (False, True):
            with self.subTest(stub=stub):
                self.setUp()
                head = {"pkg/__init__.py": "", "pkg/sub/__init__.py": "from .. import *\n"}
                if stub:
                    head["pkg/helper.pyi"] = "VALUE: int\n"
                self.commit(head)
                self.stage({"pkg/__init__.py": "from . import helper as helper\n__all__ = ['helper']\n",
                            "pkg/sub/consumer.py": "from . import helper\nRESULT = helper.VALUE\n"})
                self.write({"pkg/helper.py": "VALUE = 42\n", "pkg/sub/helper.py": "VALUE = 99\n"})
                self.assertEqual(self.warnings(), [("pkg/helper.py", "untracked", "pkg/__init__.py", 1)])
                self.assertEqual(self.notes(), [("pkg/sub/helper.py", "ambiguous")])
                self.assertEqual(self.run_tool("--check").returncode, 1)
                self.git("add", "--", "pkg/helper.py")
                self.assertEqual(self.warnings(), [])
                self.assertEqual(self.notes(), [])
                self.assertEqual(self.run_tool("--check").returncode, 0)

    def test_self_reexport_of_namespace_through_star(self):
        self.commit({"pkg/__init__.py": "from . import helper as helper\n__all__ = ['helper']\n",
                     "pkg/helper/seed.py": "VALUE = 42\n",
                     "pkg/helper.pyi": "",
                     "pkg/sub/__init__.py": "from .. import *\n"})
        self.stage({"pkg/sub/consumer.py": "from . import helper\nRESULT = helper.__name__\n"})
        self.write({"pkg/sub/helper.py": "VALUE = 99\n"})
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.notes(), [])
        self.assertEqual(self.run_tool("--check").returncode, 0)

    def test_self_reexport_does_not_hide_untracked_initializer(self):
        self.commit({"pkg/__init__.py": "",
                     "pkg/helper/seed.py": "VALUE = 42\n",
                     "pkg/sub/__init__.py": "from .. import *\n"})
        self.stage({"pkg/__init__.py": "from . import helper as helper\n__all__ = ['helper']\n",
                    "pkg/sub/consumer.py": "from . import helper\nRESULT = helper.VALUE\n"})
        self.write({"pkg/helper/__init__.py": "VALUE = 42\n", "pkg/sub/helper.py": "VALUE = 99\n"})
        self.assertEqual(self.warnings(), [("pkg/helper/__init__.py", "untracked", "pkg/__init__.py", 1)])
        self.assertEqual(self.notes(), [("pkg/sub/helper.py", "ambiguous")])
        self.assertEqual(self.run_tool("--check").returncode, 1)
        self.git("add", "--", "pkg/helper/__init__.py")
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.notes(), [])
        self.assertEqual(self.run_tool("--check").returncode, 0)

    def test_removed_self_reexport_module_not_replaced_by_child_decoy(self):
        self.commit({"pkg/__init__.py": "from . import helper as helper\n__all__ = ['helper']\n",
                     "pkg/helper.py": "VALUE = 42\n",
                     "pkg/sub/__init__.py": "from .. import *\n",
                     "pkg/sub/consumer.py": "from . import helper\nRESULT = helper.VALUE\n"})
        self.git("rm", "-q", "--", "pkg/helper.py")
        self.stage({"pkg/sub/consumer.py": "from . import helper\nRESULT = helper.VALUE\n# still needed\n"})
        self.write({"pkg/sub/helper.py": "VALUE = 99\n"})
        self.assertEqual(self.warnings(), [("pkg/helper.py", "broken", "pkg/__init__.py", 1)])
        self.assertEqual(self.run_tool("--check").returncode, 1)

    def test_unstaged_self_reexport_through_star(self):
        self.commit({"pkg/__init__.py": "", "pkg/sub/__init__.py": "from .. import *\n"})
        self.stage({"pkg/sub/consumer.py": "from . import helper\nRESULT = helper.VALUE\n"})
        alias = "from . import helper as helper\n"
        self.write({"pkg/__init__.py": alias, "pkg/helper.py": "VALUE = 42\n"})
        self.assertEqual(self.warnings(), [("pkg/__init__.py", "unstaged", "pkg/sub/consumer.py", 1)])
        self.assertEqual(self.run_tool("--check").returncode, 1)
        self.git("add", "--", "pkg/__init__.py")
        # A worktree edit unrelated to the already staged binding must not
        # mask the actually missing module or be reported as its supplier.
        self.write({"pkg/__init__.py": alias + "# comment\n"})
        self.assertEqual(self.warnings(), [("pkg/helper.py", "untracked", "pkg/__init__.py", 1)])
        self.assertEqual(self.run_tool("--check").returncode, 1)
        self.git("add", "--", "pkg/helper.py")
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.run_tool("--check").returncode, 0)

    def test_unstaged_self_reexport_of_package_through_star(self):
        self.commit({"pkg/__init__.py": "", "pkg/sub/__init__.py": "from .. import *\n"})
        self.stage({"pkg/sub/consumer.py": "from . import helper\nRESULT = helper.VALUE\n"})
        self.write({"pkg/__init__.py": "from . import helper as helper\n",
                    "pkg/helper/__init__.py": "VALUE = 42\n"})
        expected = [("pkg/__init__.py", "unstaged", "pkg/sub/consumer.py", 1)]
        self.assertEqual(self.warnings(), expected)
        self.git("add", "--", "pkg/helper/__init__.py")
        self.assertEqual(self.warnings(), expected)
        self.git("add", "--", "pkg/__init__.py")
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.run_tool("--check").returncode, 0)

    def test_unstaged_self_reexport_needs_runtime_file(self):
        self.commit({"pkg/__init__.py": "", "pkg/sub/__init__.py": "from .. import *\n"})
        self.stage({"pkg/sub/consumer.py": "from . import helper\n"})
        self.write({"pkg/__init__.py": "from . import helper as helper\n"})
        self.assertEqual(self.warnings(), [])
        self.write({"pkg/helper.pyi": "VALUE: int\n"})
        self.assertEqual(self.warnings(), [])
        self.write({"pkg/helper.py": "VALUE = 42\n"})
        self.assertEqual(self.warnings(), [("pkg/__init__.py", "unstaged", "pkg/sub/consumer.py", 1)])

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

    def test_unicode_space_paths_agree_in_terminal_and_json(self):
        # These CJK characters have no canonical decomposition, so the exact
        # filenames also work on filesystems that normalize Unicode.
        importer = "src/entry 資料.mjs"
        asset = "src/total 合計.mjs"
        self.commit({"package.json": '{"type":"module"}\n', importer: "export const total = 0;\n"})
        self.stage({importer: "import { count } from './total 合計.mjs';\nexport const total = count;\n"})
        self.write({asset: "export const count = 3;\n"})
        # Use a known terminal encoding, independent of the test host's locale.
        env = dict(self.env, PYTHONIOENCODING="utf-8")

        def check(status, state, staged):
            plain, structured = [
                subprocess.run([sys.executable, "-B", str(TOOL), str(self.root), "--check", *args],
                               env=env, capture_output=True, encoding="utf-8", timeout=30)
                for args in ((), ("--json",))
            ]
            for done in (plain, structured):
                self.assertEqual(done.returncode, status, done.stderr)
                self.assertEqual(done.stderr, "")
            report = json.loads(structured.stdout)
            self.assertEqual(set(report["staged"]), set(staged))
            warnings = report["missing"]["warnings"]
            if state is None:
                self.assertEqual(warnings, [])
                self.assertIn("Nothing missing found", plain.stdout)
                return
            warning, = warnings
            self.assertEqual((warning["path"], warning["importer"], warning["state"], warning["line"]),
                             (asset, importer, state, 1))
            self.assertIn(f"  [{state}] {ascii(asset)} needed by {ascii(importer)} line 1: "
                          + warning["detail"], plain.stdout)
            # Python's escaped display literals are not shell-escaped filenames.
            for verb in ("add", "rm", "restore"):
                for separator in (" ", " -- "):
                    self.assertNotIn(f"git {verb}{separator}{ascii(asset)}", plain.stdout)
            if state == "broken":
                self.assertIn("which this commit deletes", warning["detail"])

        check(1, "untracked", [importer])
        self.git("add", "--", asset)
        check(0, None, [importer, asset])
        self.git("commit", "-qm", "both")
        self.git("rm", "--", asset)
        check(1, "broken", [asset])
        self.stage({importer: "export const total = 3;\n"})
        check(0, None, [importer, asset])

    def test_renamed_module_requires_the_staged_caller_fix(self):
        uses = "import { subtotal } from './totals.js';\nexport const count = subtotal([]);\n"
        self.commit({"package.json": '{"type":"module"}\n', "shop/cart.js": uses,
                     "shop/totals.js": "export function subtotal(items) { return items.length; }\n"})
        self.git("mv", "shop/totals.js", "shop/sums.js")

        def check(status, expected):
            done = self.run_tool("--check", "--json")
            self.assertEqual(done.returncode, status, done.stderr)
            missing = json.loads(done.stdout)["missing"]
            self.assertEqual([(w["path"], w["state"], w["importer"], w["line"]) for w in missing["warnings"]],
                             expected)
            self.assertEqual(missing["notes"], [])
            return missing["warnings"]

        broken, = check(1, [("shop/totals.js", "broken", "shop/cart.js", 1)])
        self.assertIn("renames to 'shop/sums.js'", broken["detail"])
        fixed = uses.replace("totals.js", "sums.js")
        self.write({"shop/cart.js": fixed})
        unstaged, = check(1, [("shop/cart.js", "unstaged", "shop/cart.js", 1)])
        self.assertIn("the unstaged copy does not", unstaged["detail"])
        self.git("add", "shop/cart.js")
        check(0, [])

    def test_untracked_ts_source_beside_staged_js_is_a_note(self):
        self.commit({"total.js": "export const total = '10';\n"})
        self.stage({"cart.ts": "import { total } from './total.js';\nexport const amount: number = total;\n"})
        self.write({"total.ts": "export const total = 10;\n"})
        done = self.run_tool("--json", "--check")
        self.assertEqual(done.returncode, 0)
        missing = json.loads(done.stdout)["missing"]
        self.assertEqual(missing["warnings"], [])
        self.assertEqual([(n["path"], n["state"], n["importer"], n["line"]) for n in missing["notes"]],
                         [("total.ts", "ambiguous", "cart.ts", 1)])
        self.assertIn("TypeScript may use this unstaged source instead of 'total.js'", missing["notes"][0]["detail"])
        self.git("add", "total.ts")
        self.assertEqual((self.warnings(), self.notes()), ([], []))
        self.assertEqual(self.run_tool("--check").returncode, 0)

    def test_ts_shadow_note_avoids_unrelated_or_ambiguous_cases(self):
        for label, path, source, extras, head, intent in (
                ("js only", "cart.ts", "import { total } from './total.js';\n", {}, {}, False),
                ("js importer", "cart.js", "import { total } from './total.js';\n", {"total.ts": ""}, {}, False),
                ("require", "cart.ts", "const { total } = require('./total.js');\n", {"total.ts": ""}, {}, False),
                ("dynamic", "cart.ts", "await import('./total.js');\n", {"total.ts": ""}, {}, False),
                ("type only", "cart.ts", "import type { total } from './total.js';\n", {"total.ts": ""}, {}, False),
                ("query", "cart.ts", "import { total } from './total.js?raw';\n", {"total.ts": ""}, {}, False),
                ("ignored", "cart.ts", "import { total } from './total.js';\n", {"total.ts": ""}, {".gitignore": "total.ts\n"}, False),
                ("intent", "cart.ts", "import { total } from './total.js';\n", {"total.ts": ""}, {}, True),
                ("tsx rival", "cart.ts", "import { total } from './total.js';\n", {"total.ts": "", "total.tsx": ""}, {}, False),
                ("declaration rival", "cart.ts", "import { total } from './total.js';\n", {"total.ts": ""}, {"total.d.ts": "export const total: number;\n"}, False)):
            with self.subTest(label=label):
                self.setUp()
                self.commit({"total.js": "export const total = 10;\n", **head})
                self.stage({path: source})
                self.write(extras)
                if intent:
                    self.git("add", "-N", "total.ts")
                self.assertEqual((self.warnings(), self.notes()), ([], []))
                self.assertEqual(self.run_tool("--check").returncode, 0)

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
