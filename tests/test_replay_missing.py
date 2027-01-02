"""Replay must use the exact paths Git reports, including quoted names."""
import ast
import os
import subprocess
import sys
import unittest

from test_commitcheck import CommitCheckTests, ROOT, TOOL

sys.path.insert(0, str(ROOT / "tools"))
import replay_missing


class ReplayFilenameTests(CommitCheckTests):
    def head(self):
        return self.git("rev-parse", "HEAD").decode("ascii").strip()

    def replay_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-B", "-X", "utf8", str(ROOT / "tools/replay_missing.py"),
             str(self.root), "test=" + str(TOOL), *args],
            env=self.env, capture_output=True, encoding="utf-8", timeout=60)

    def state(self):
        index = self.root / ".git/index"
        return ({p.relative_to(self.root): p.read_bytes()
                 for p in self.root.rglob("*") if p.is_file()}, index.stat().st_mtime_ns)

    def automatic(self, done):
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stderr, "")
        line, = [line for line in done.stdout.splitlines() if line.startswith("   test default {")]
        return ast.literal_eval(line[len("   test default "):])["automatic"]

    def test_sample_keeps_quoted_paths(self):
        self.commit({"base.py": "VALUE = 1\n"})
        base = self.head()
        unusual = {"shop/合計.js": "export const total = 1;\n",
                   "shop/unit price.js": "export const total = 2;\n"}
        if os.name != "nt":
            unusual["shop/unit\tprice.js"] = "export const total = 3;\n"
        self.commit(unusual)
        quoted = self.head()
        self.git("commit", "--allow-empty", "-qm", "empty")
        empty = self.head()
        self.git("rm", "--", "base.py")
        self.commit({"shop/ordinary.js": "export const total = 4;\n"})
        ordinary = self.head()
        expected = {
            quoted: (base, [["A", p] for p in sorted(unusual)]),
            ordinary: (empty, [["D", "base.py"], ["A", "shop/ordinary.js"]]),
        }
        first = None
        for quoted_setting in ("true", "false"):
            self.git("config", "core.quotePath", quoted_setting)
            before = self.state()
            plain, adding, count, additions = replay_missing.sample(self.root, 10, 7)
            self.assertEqual((count, additions), (2, 2))
            self.assertEqual({commit: (parent, changes) for commit, parent, changes in plain}, expected)
            self.assertEqual({commit: (parent, changes) for commit, parent, changes in adding}, expected)
            self.assertEqual(self.state(), before)
            result = plain, adding, count, additions
            if first is None:
                first = result
            else:
                self.assertEqual(result, first)
        before = self.state()
        done = self.replay_cli("-n=10", "--seed=7", "--intact-only")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("2 of 2 source commits, 2 of 2 that add source", done.stdout)
        self.assertEqual(self.state(), before)

    def test_mistake_replays_quoted_paths(self):
        names = ["合計.js"]  # CJK has no canonical decomposition.
        # Windows does not permit tabs or double quotes in a filename.
        if os.name != "nt":
            names += ["unit\tprice.js", 'size"5.js']
        self.commit({"base.txt": "base\n"})
        for name in names:
            with self.subTest(name=name):
                importer = "shop/cart.js"
                target = "shop/" + name
                quote = "'" if '"' in name else '"'
                self.commit({importer: f"const {{ total }} = require({quote}./{name}{quote});\n"})
                omit = self.head()
                self.commit({target: "exports.total = 1;\n"})
                fix = self.head()
                before = self.state()
                done = self.replay_cli(f"--mistake={omit}:{fix}")
                self.assertEqual(self.automatic(done), [(target, importer, 1)])
                self.assertIn("   added later: " + repr([target]), done.stdout)
                self.assertEqual(self.state(), before)
                self.git("rm", "--", target, importer)
                self.git("commit", "-qm", "next case")

    def test_ordinary_replay_and_empty_fix(self):
        self.commit({"base.txt": "base\n"})
        importer, target = "shop/cart.js", "shop/total.js"
        self.commit({importer: 'const { total } = require("./total.js");\n'})
        omit = self.head()
        self.commit({target: "exports.total = 1;\n"})
        fix = self.head()
        before = self.state()
        done = self.replay_cli(f"--mistake={omit}:{fix}")
        self.assertEqual(self.automatic(done), [(target, importer, 1)])
        self.assertIn("   added later: " + repr([target]), done.stdout)
        self.assertEqual(self.automatic(self.replay_cli(f"--mistake={omit}:-")), [])
        plain, adding, count, additions = replay_missing.sample(self.root, 10, 7)
        self.assertEqual((count, additions, adding), (2, 0, []))
        self.assertEqual({commit: changes for commit, _, changes in plain},
                         {omit: [["A", importer]], fix: [["A", target]]})
        done = self.replay_cli("-n=10", "--seed=7", "--intact-only")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("2 of 2 source commits, 0 of 0 that add source", done.stdout)
        self.assertEqual(self.state(), before)
