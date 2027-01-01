"""Staged imports and unstaged modules in disposable Git worktrees."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import contextio
import omitmeter
from tools.pack import bundle


class NewImports(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        self.repo.mkdir()
        self.cli = omitmeter.__file__
        self.git("init", "-q")

    def git(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        return subprocess.check_output(["git", "-C", self.repo, *args], env=env).strip()

    def commit(self):
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=t@example.invalid",
                 "commit", "-qm", "base")

    def write(self, name, data=""):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode() if isinstance(data, str) else data)

    def check(self, *extra, folder=".", text=False, code=0):
        cmd = [sys.executable, "-B", self.cli, self.repo / folder, "--worktree", "--check", *extra]
        if not text:
            cmd.append("--json")
        result = subprocess.run(cmd, cwd=self.repo, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertNotIn(b"secret", result.stdout + result.stderr)
        return result.stdout.decode() if text else json.loads(result.stdout)

    def test_unborn_branch_and_partial_staging_portable(self):
        self.cli = self.repo.parent / "omitmeter.py"
        self.cli.write_text(bundle(), encoding="utf-8")
        self.write("pkg/__init__.py")
        self.write("pkg/app.py", "from .fees import secret\nopen('marker','w')\n")
        self.git("add", ".")
        self.write("pkg/app.py", "from .other import wrong\n")
        self.write("pkg/fees.py", b"secret\x00\xff")
        self.write("pkg/other.py")
        index = self.repo / ".git/index"
        before = index.read_bytes()
        simple = self.check(code=1)
        self.assertEqual(simple["local_matches"], [])
        report = self.check("--include-new", folder="pkg", code=1)
        for key in ("metrics", "verdict", "candidate", "qualified", "partial", "staged"):
            self.assertEqual(report[key], simple[key])
        self.assertEqual(report["history"], 0)
        self.assertEqual(report["partial"], ["pkg/app.py"])
        row, = report["local_matches"]
        self.assertTrue(row["import_match"] and row["untracked"] and row["unstaged"])
        self.assertEqual((row["source"], row["path"]), ("pkg/app.py", "pkg/fees.py"))
        text = self.check("--include-new", text=True, code=1)
        self.assertIn("[untracked] 'pkg/fees.py' needed by 'pkg/app.py' line 1", text)
        self.assertNotIn("[new file] 'pkg/fees.py'", text)
        self.assertEqual(before, index.read_bytes())
        self.assertFalse((self.repo / "marker").exists())
        self.git("add", "pkg/fees.py")
        self.assertEqual(self.check("--include-new")["local_matches"], [])

    def test_alias_or_syntax_change_is_not_a_new_dependency(self):
        app = "src/shop/cart/app.py"
        self.write(app, "from .. import totals as old\n")
        self.write("src/shop/__init__.py")
        self.write("src/shop/cart/__init__.py")
        self.commit()
        self.write(app, "from shop.totals import fee\nimport shop.weight as w\n"
                        "from ..delivery import cost\nfrom shop import taxes\n"
                        "from . import discount\nimport shop.weight\n")
        self.git("add", app)
        wanted = {"src/shop/weight.py", "src/shop/delivery.py",
                  "src/shop/taxes.py", "src/shop/cart/discount.py"}
        for name in wanted | {"src/shop/totals.py", "other/weight.py"}:
            self.write(name)
        report = self.check("--include-new", code=1)
        self.assertEqual(len(report["review_list"]), 3)
        self.assertEqual(sorted(r["path"] for r in report["local_matches"]), sorted(wanted))

    def test_ambiguous_names_ignored_files_and_unrelated_paths(self):
        self.write("billing/__init__.py")
        self.write("billing/prices/__init__.py")
        self.write(".gitignore", "/billing/private.py\n")
        self.write("src/shop/fees.py")
        self.commit()
        self.write("app.py", "import billing.prices, billing.private, shop.fees, cart.cost\n"
                             "from shipping import options\nfrom tools import costs\n"
                             "# import billing.note\ns = 'import billing.note'\n"
                             "import os\n")
        self.write("shipping.py")
        self.git("add", "app.py", "shipping.py")
        for path in ("billing/prices.py", "billing/private.py", "shop/fees.py", "cart/cost.py",
                     "src/cart/cost.py", "shipping/options.py", "other/tools/costs.py",
                     "billing/note.py", "os.py"):
            self.write(path)
        self.assertEqual(self.check("--include-new")["local_matches"], [])

    def test_hyphenated_script_and_package_container(self):
        self.cli = Path(omitmeter.__file__).parent / "standalone/omitmeter.py"
        script = "check-rates.py"
        package = "packages/hotel-tools/hotel"
        self.write(f"{package}/__init__.py")
        self.write("hotel/__init__.py")
        self.commit()
        self.write(script, "import hotel.rate\n")
        self.write(f"{package}/app.py", "from .rate import total\n")
        self.git("add", script, f"{package}/app.py")
        self.write("hotel/rate.py")
        self.write(f"{package}/rate.py")
        rows = self.check("--include-new", code=1)["local_matches"]
        want = {("hotel/rate.py", script), (f"{package}/rate.py", f"{package}/app.py")}
        self.assertEqual({(r["path"], r["source"]) for r in rows}, want)
        self.assertTrue(all(r["import_match"] for r in rows))
        self.git("add", "hotel/rate.py", f"{package}/rate.py")
        self.assertEqual(self.check("--include-new")["local_matches"], [])

    @unittest.skipUnless(hasattr(sys, "stdlib_module_names"), "skip bare imports on Python 3.9")
    def test_bare_module_requires_root_consumer(self):
        self.write("app.py", "import fees as f\nfrom receipt import total\n")
        self.write("shop/engine.py", "import other\n")
        self.git("add", ".")
        for path in ("fees.py", "receipt.py", "other.py", "shop/other.py"):
            self.write(path)
        rows = self.check("--include-new", code=1)["local_matches"]
        self.assertEqual([row["path"] for row in rows], ["fees.py", "receipt.py"])

    def test_bad_text_and_deletions_are_not_new_imports(self):
        self.write("bad.py", "if (")
        self.write("removed.py", "import bill.foo")
        self.commit()
        self.write("bad.py", "import bill.foo")
        self.write("broken.py", "import bill.foo\nif (")
        self.write("large.py", "import bill.foo\n#" + "x" * (256 * 1024))
        self.write("binary.py", b"import bill.foo\n#\xff")
        (self.repo / "removed.py").unlink()
        self.git("add", "-A")
        self.write("bill/foo.py")
        found = self.check("--include-new", code=1)
        self.assertEqual(found["local_matches"], [])
        self.assertEqual([(row["path"], row["importer"]) for row in found["missing"]["warnings"]],
                         [("bill/foo.py", "bad.py"), ("bill/foo.py", "large.py")])

    @unittest.skipIf(os.name == "nt", "Symlink privileges differ on Windows")
    def test_no_symlinks_or_external_directories(self):
        self.write("app.py", "import pkg.fees\n")
        (self.repo / "pkg").mkdir()
        (self.repo / "pkg/linked.py").symlink_to("from . import other")
        self.git("add", ".")
        self.write("pkg/other.py")
        (self.repo / "pkg/fees.py").symlink_to("other.py")
        (self.repo / "alias").symlink_to("pkg", target_is_directory=True)
        self.assertEqual(self.check("--include-new")["local_matches"], [])
        paths = {"alias/other.py", "../repo/pkg/other.py", str(self.repo / "pkg/other.py"), "pkg/other.py"}
        self.assertEqual(contextio.regular_paths(self.repo, paths), {"pkg/other.py"})

    def test_only_changed_python_blobs_are_requested(self):
        self.write("pkg/app.py", "old = 1")
        self.write("pkg/unchanged.py", "secret")
        self.commit()
        self.write("pkg/app.py", "import pkg.tools")
        self.write("staged.md", "secret contents")
        self.git("add", ".")
        self.write("pkg/tools.py", "secret new file")
        self.write("pkg/app.py", "secret worktree edit")
        with patch.object(contextio, "_texts", wraps=contextio._texts) as read:
            result = contextio.staged_python(self.repo, ["pkg/app.py", "staged.md"])
        self.assertEqual(set(read.call_args.args[1]), {
            self.git("rev-parse", "HEAD:pkg/app.py"), self.git("rev-parse", ":pkg/app.py")})
        self.assertEqual(result, {"pkg/app.py": ("old = 1", "import pkg.tools")})

    def test_optional_index_exports_absolute_relative_and_subpackage(self):
        self.cli = Path(omitmeter.__file__).parent / "standalone/omitmeter.py"
        self.write("src/shop/__init__.py",
                   '"""secret"""\nrate: int = 3\ndef fees(): return 7\n'
                   'class Money: pass\n__all__ = ["rate", "fees", "Money", "tax"]\n')
        self.write("src/shop/checkout/__init__.py")
        self.commit()
        self.write("src/shop/checkout/app.py",
                   "from .. import rate as r, Money\nfrom shop import fees, tax\n")
        self.git("add", "src/shop/checkout/app.py")
        self.write("src/shop/__init__.py", "tax = 0\n")
        paths = {"src/shop/rate.py", "src/shop/fees.py", "src/shop/Money/__init__.py", "src/shop/tax.py"}
        for path in paths:
            self.write(path, "secret")
        index = self.repo / ".git/index"
        original = index.read_bytes()
        baseline = self.check("--include-new", code=1)
        self.assertEqual({row["path"] for row in baseline["local_matches"] if row.get("import_match")}, paths)
        checked = self.check("--include-new", "--package-exports", code=1)
        self.assertEqual([row["path"] for row in checked["local_matches"] if row.get("import_match")],
                         ["src/shop/tax.py"])
        self.assertEqual(original, index.read_bytes())
        self.git("add", "src/shop/tax.py")
        self.assertFalse(any(row.get("import_match") for row in
                             self.check("--include-new", "--package-exports")["local_matches"]))

    def test_direct_imports_not_hidden_by_package_members(self):
        self.write("pkg/__init__.py", "foo = bar = baz = qux = 3")
        self.write("app.py", "from pkg import foo, bar\nimport pkg.qux\n")
        self.commit()
        self.write("app.py", "from pkg import foo, baz, qux\nimport pkg.foo\n"
                             "from pkg.bar import detail\nimport pkg.baz as b\n")
        self.git("add", "app.py")
        for name in ("foo", "bar", "baz", "qux"):
            self.write("pkg/" + name + ".py")
        rows = self.check("--include-new", "--package-exports", code=1)["local_matches"]
        self.assertEqual({row["path"] for row in rows if row.get("import_match")},
                         {"pkg/foo.py", "pkg/bar.py", "pkg/baz.py"})

    def test_uncertain_initializers_do_not_silence_imports(self):
        samples = {
            "conditional": "if debug: rate = 3",
            "removed": "rate = 3\ndel rate",
            "dynamic": "rate = get_rate()",
            "typed": "rate: int",
            "alias": "from .other import rate",
            "broken": "rate = 1\nif :",
            "large": "rate = 1\n#" + "x" * (256 * 1024),
            "binary": b"rate = 1\n#\xff",
            "working": "",
            "bad": "rate = 3\nopen('marker','w')",
        }
        for directory, data in samples.items():
            self.write(f"{directory}/__init__.py", data)
        self.commit()
        self.write("app.py", "".join(f"from {d} import rate\n" for d in samples))
        self.git("add", "app.py")
        self.write("working/__init__.py", "rate = 9")
        for directory in samples:
            self.write(f"{directory}/rate.py")
        rows = self.check("--include-new", "--package-exports", code=1)["local_matches"]
        self.assertEqual({row["path"] for row in rows if row.get("import_match")},
                         {f"{d}/rate.py" for d in samples})
        self.assertFalse((self.repo / "marker").exists())

    def test_export_read_scope_and_index_consistency(self):
        self.write("hotel/__init__.py", "rate = 42\n")
        self.write("other/__init__.py", "total = 0\n")
        self.write("vendor/__init__.py", "label = 1\n")
        self.commit()
        self.write("app.py", "from hotel import rate\nimport other.total\n")
        self.git("add", "app.py")
        self.write("hotel/rate.py")
        self.write("other/total.py")
        self.write("vendor/label.py")
        app, pkg = [self.git("rev-parse", ":" + p) for p in ("app.py", "hotel/__init__.py")]
        with patch.object(contextio, "_texts", wraps=contextio._texts) as read:
            with contextio.python_sources(self.repo, ["app.py"]) as (changes, loader):
                self.assertEqual(set(omitmeter.terms.new_imports(changes, {"hotel/rate.py", "other/total.py"},
                                                               {"hotel/rate.py", "other/total.py"}, loader)),
                                 {"other/total.py"})
            self.assertEqual([set(call.args[1]) for call in read.call_args_list], [{app}, {pkg}])
        with self.assertRaisesRegex(ValueError, "index changed"):
            with contextio.python_sources(self.repo, ["app.py"]) as (_, loader):
                self.git("add", "hotel/rate.py")
                loader({"hotel/__init__.py"})

    def test_untracked_and_staged_initializers_use_only_index(self):
        self.write("app.py", "from pkg import foo\n")
        self.git("add", "app.py")
        self.write("pkg/foo.py")
        self.write("pkg/__init__.py", "foo = 7")
        rows = self.check("--include-new", "--package-exports", code=1)["local_matches"]
        self.assertIn("pkg/foo.py", [row["path"] for row in rows if row.get("import_match")])
        self.git("add", "pkg/__init__.py")
        self.write("pkg/__init__.py", "")
        rows = self.check("--include-new", "--package-exports")["local_matches"]
        self.assertFalse(any(row.get("import_match") for row in rows))

    def test_exports_require_include_new(self):
        result = subprocess.run([sys.executable, "-B", self.cli, self.repo, "--worktree", "--package-exports"],
                                capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 2)
        self.assertIn(b"--package-exports requires --worktree --include-new", result.stderr)
