"""Opt-in pattern predictions through the portable script and real Git indices."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "standalone" / "omitmeter.py"


class PredictCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q", "--template=")
        self.number = 0

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=Fixture", "-c",
                        "user.email=fixture@example.invalid", *args],
                       cwd=self.repo, env=self.env, check=True, capture_output=True)

    def stage(self, *paths, text=None):
        self.number += 1
        for path in paths:
            (self.repo / path).write_text(text or str(self.number), encoding="utf-8")
        self.git("add", "--", *paths)

    def commit(self, *paths, text=None):
        self.stage(*paths, text=text)
        self.git("commit", "-qm", str(self.number))

    def invoke(self, status, *args, plain=False):
        index = self.repo / ".git/index"
        before = index.read_bytes()
        cmd = [sys.executable, "-B", str(SCRIPT), *args]
        if not plain:
            cmd.append("--json")
        proc = subprocess.run(cmd, cwd=self.repo, env=self.env, capture_output=True)
        self.assertEqual(index.read_bytes(), before)
        self.assertEqual(proc.returncode, status, proc.stderr)
        if status == 2:
            return proc.stderr
        return proc.stdout if plain else json.loads(proc.stdout)

    def test_cold_start_implies_list_without_changing_defaults(self):
        self.commit("rates.csv", "ledger.txt")
        self.commit("notes.txt")
        self.stage("rates.csv")
        default = self.invoke(0)
        original = self.invoke(0, "--list")
        self.assertNotIn("pattern", default)
        self.assertNotIn("pattern", original)
        self.assertEqual([r["path"] for r in original["review_list"]], ["ledger.txt"])
        args = ("--predict", "--check", "--limit", "2")
        result = self.invoke(0, *args)
        self.assertIn("pattern", result)
        self.assertEqual(result["verdict"], "abstain")
        self.assertEqual([r["path"] for r in result["review_list"]], ["ledger.txt"])
        self.assertEqual(result, self.invoke(0, *args, "--list"))
        self.assertIn(b"pattern", self.invoke(0, *args, plain=True).lower())
        self.assertEqual(default, self.invoke(0))
        self.assertEqual(original, self.invoke(0, "--list"))

    def test_ties_and_broad_changes_do_not_create_automatic_warnings(self):
        for _ in range(24):
            self.commit("notes.txt")
        bulk = [f"bulk{i}.txt" for i in range(12)]
        for _ in range(8):
            self.commit(*bulk)
            self.commit("ledger.csv", "left.txt", "right.txt")
        for path in ("ledger.csv", bulk[0]):
            with self.subTest(path=path):
                self.stage(path)
                original = self.invoke(0, "--list", "--check")
                result = self.invoke(0, "--predict", "--check")
                self.assertEqual(result["verdict"], "abstain")
                self.assertCountEqual([r["path"] for r in result["review_list"]],
                                      [r["path"] for r in original["review_list"]])
                self.git("restore", "--staged", "--", path)

    def test_qualified_history_warning_preserved(self):
        for i in range(48):
            self.commit(f"cost{i % 8}.csv", f"report{i % 8}.txt")
        self.stage("cost0.csv")
        original = self.invoke(1, "--check", "--list")
        self.assertTrue(original["qualified"])
        self.assertEqual(original["candidate"]["path"], "report0.txt")
        result = self.invoke(1, "--check", "--predict")
        for key in ("engine", "candidate", "verdict", "metrics", "trials"):
            self.assertEqual(result[key], original[key])

    def test_existing_content_warning_preserved(self):
        self.commit("package.json", "package-lock.json",
                    text='{"name":"fixture","version":"1.0.0"}')
        self.stage("package.json", text='{"name":"fixture","version":"1.1.0"}')
        original = self.invoke(1, "--content", "--list", "--check")
        self.assertEqual(original["engine"], "content")
        self.assertEqual(original["candidate"]["path"], "package-lock.json")
        result = self.invoke(1, "--predict", "--content", "--check")
        for key in ("engine", "candidate", "verdict", "content"):
            self.assertEqual(result[key], original[key])

    def test_package_exports_and_prediction_are_separate(self):
        self.commit("notes.txt")
        self.stage("notes.txt")
        error = self.invoke(2, "--predict", "--worktree", "--include-new", "--package-exports")
        self.assertIn(b"--predict", error)

    def test_incompatible_modes_rejected_before_writing(self):
        self.commit("notes.txt")
        self.stage("notes.txt")
        for flag in ("--demo", "--worktree", "--explore", "--classic", "--ranked",
                     "--cases", "--snapshot", "--verify", "--html"):
            with self.subTest(flag=flag):
                value = ["unexpected.html"] if flag in (
                    "--cases", "--snapshot", "--verify", "--html") else []
                error = self.invoke(2, "--predict", flag, *value)
                self.assertIn(b"--predict", error)
                self.assertFalse((self.repo / "unexpected.html").exists())

    def test_new_pairing_promotes_one_existing_path_and_clears_after_repair(self):
        # Initially independent, then strictly paired. Either masked direction
        # has the same evidence, regardless of the generated Git commit IDs.
        pairs = [(f"c{i}.csv", f"r{i}.txt") for i in range(2)]
        for source, target in pairs:
            for _ in range(10):
                self.commit(source)
                self.commit(target)
        for pair in pairs:
            for _ in range(11):
                self.commit(*pair)
        source, target = pairs[0]
        self.stage(source)
        original = self.invoke(0, "--list", "--check")
        self.assertEqual(original["verdict"], "abstain")
        self.assertFalse(original["qualified"])
        self.assertEqual([r["path"] for r in original["review_list"]], [target])

        result = self.invoke(1, "--predict", "--check")
        self.assertEqual(result["engine"], "patterns")
        self.assertEqual(result["verdict"], "review")
        self.assertTrue(result["pattern"]["qualified"])
        self.assertEqual(result["candidate"]["path"], target)
        self.assertEqual(result["candidate"]["source"], source)
        self.assertEqual(result["review_list"], [])
        plain = self.invoke(1, "--predict", "--check", plain=True)
        self.assertIn(target.encode(), plain)
        self.assertIn(b"pattern", plain.lower())

        self.stage(target)
        repaired = self.invoke(0, "--predict", "--check")
        self.assertEqual(repaired["verdict"], "abstain")
        self.assertEqual(repaired["review_list"], [])
        self.assertEqual(repaired["pattern"]["metrics"], result["pattern"]["metrics"])
