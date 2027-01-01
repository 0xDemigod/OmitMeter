"""Private release gate: run the installed-style CLI, not just its ranker."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import omitmeter as om


class StagingCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "example"
        self.repo.mkdir()
        self.snap = str(self.root / "intent.json")
        self.git("init", "-q")
        self.edit("price.py", "test_price.py", "notes.txt")
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=t@example.test",
                 "commit", "-qm", "base")

    def git(self, *args):
        env = {k:v for k,v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, env=env)

    def edit(self, *names):
        for name in names:
            with (self.repo / name).open("a") as f:
                f.write("extra line\n")

    def invoke(self, status, *args):
        p = subprocess.run([sys.executable, "-B", om.__file__, self.repo, "--json", *args],
                           capture_output=True)
        self.assertEqual(p.returncode, status, p.stderr)
        return json.loads(p.stdout) if status != 2 else p.stderr

    def test_snapshot_rejects_mismatches_and_overwrite(self):
        self.edit("price.py", "test_price.py")
        capture = self.invoke(0, "--snapshot", self.snap)
        self.assertEqual(capture["expected"], ["price.py", "test_price.py"])
        self.assertIn(b"already exists", self.invoke(2, "--snapshot", self.snap))
        self.edit("notes.txt")
        self.git("add", "price.py", "notes.txt")
        self.edit("price.py")
        missing = self.invoke(1, "--verify", self.snap)
        self.assertEqual(missing["partial"], ["price.py"])
        self.assertEqual(missing["extra"], ["notes.txt"])
        self.assertEqual(missing["missing"], ["test_price.py"])
        self.git("restore", "--staged", "notes.txt")
        self.git("add", "price.py", "test_price.py")
        self.assertTrue(self.invoke(0, "--verify", self.snap)["ok"])

    def test_local_matches_not_limited_by_ranking(self):
        sources = ["widget%d.py" % i for i in range(5)]
        tests = ["test_" + source for source in sources]
        self.edit(*sources, *tests)
        self.git("add", *sources)
        report = self.invoke(0, "--worktree", "--include-new")
        self.assertEqual(len(report["review_list"]), 3)
        self.assertEqual({row["path"] for row in report["local_matches"]}, set(tests))
        self.assertTrue(all(row["untracked"] for row in report["local_matches"]))
        self.assertEqual(report["verdict"], "abstain")

    def test_weak_coedit_not_a_staging_gap(self):
        history = [{"id": "a", "files": ["page", "style"]}]
        report = om.review(history, ["page"], tracked={"page", "style"}, dirty={"style"})
        self.assertEqual(len(report["review_list"]), 1)
        # One very focused pair can reach .50; independent changes discount it.
        history.extend({"id": str(i), "files": ["page"]} for i in range(8))
        report = om.review(history, ["page"], tracked={"page", "style"}, dirty={"style"})
        self.assertEqual(report["local_matches"], [])
        self.assertEqual(report["review_list"][0]["path"], "style")
