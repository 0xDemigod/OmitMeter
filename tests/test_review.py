"""Exercise the advisory list through the same CLI used by a pre-commit hook."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import omitmeter as om


class ReviewList(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git("init", "--quiet", "-b", "main")
        self.git("config", "user.name", "Reviewer")
        self.git("config", "user.email", "review@example.test")

    def git(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        subprocess.run(["git", *args], cwd=self.repo, env=env, check=True,
                       capture_output=True)

    def edit(self, *paths):
        for name in paths:
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("ab") as out:
                out.write(b"one more line\n")

    def commit(self, *paths):
        self.edit(*paths)
        self.git("add", "--", *paths)
        self.git("commit", "-qm", "change")

    def report(self, *flags, cwd=None):
        # Advisory rows, even with proven unstaged changes, must never exit 1.
        cmd = [sys.executable, om.__file__, "--json", "--check", *flags]
        proc = subprocess.run(cmd, cwd=cwd or self.repo, capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_sparse_pair_without_matching_names(self):
        source, partner = "rates.csv", "region A/rounding rules.txt"
        self.commit("README.md")
        self.commit(source, partner)
        self.commit(source, partner)
        self.edit(source)
        self.git("add", source)
        report = self.report()
        self.assertEqual(report["verdict"], "abstain")
        self.assertFalse(report["qualified"])
        row, = report["review_list"]
        self.assertEqual((row["source"], row["path"]), (source, partner))
        self.assertIs(row["unstaged"], False)
        self.assertGreater(row["score"], 0)
        self.assertTrue(row["detail"])
        self.git("rm", "--cached", partner)
        self.assertEqual(self.report("--worktree")["review_list"], [])

    def test_mirror_without_coedits_and_partial_staging(self):
        source, partner = "src/orbit.py", "tests/test_orbit.py"
        self.commit(partner)
        self.commit("other.txt")
        self.edit(source)
        self.git("add", source)
        self.edit(source, partner, "other.txt", "untracked.txt")
        index = self.repo / ".git/index"
        before = index.read_bytes(), index.stat().st_mtime_ns
        plain = self.report()
        live = self.report("--worktree", cwd=self.repo / "src")
        self.assertEqual(before, (index.read_bytes(), index.stat().st_mtime_ns))
        for field in ("verdict", "candidate", "qualified", "metrics", "trials"):
            self.assertEqual(live[field], plain[field])
        mirror, = plain["review_list"]
        changed, = live["review_list"]
        self.assertEqual(mirror["path"], partner)
        self.assertIs(mirror["unstaged"], False)
        self.assertEqual(changed["path"], partner)
        self.assertIs(changed["unstaged"], True)
        self.assertEqual(live["partial"], [source])
        self.assertNotIn("other.txt", json.dumps(live["review_list"]))
        self.git("add", source, partner)
        complete = self.report("--worktree")
        self.assertEqual(complete["partial"], [])
        self.assertEqual(complete["review_list"], [])

    def test_empty_and_oversized_staging(self):
        self.assertEqual(self.report("--worktree")["review_list"], [])
        self.commit("tests/test_orbit.py")
        self.edit("src/orbit.py", *(f"item-{n}" for n in range(12)))
        self.git("add", "-A")
        self.assertEqual(self.report()["review_list"], [])

    def test_dirty_mirror_can_enter_a_full_list(self):
        sources = [f"src/part{i}.py" for i in range(6)]
        tests = [f"tests/test_part{i}.py" for i in range(6)]
        self.commit(*tests)
        self.edit(*sources)
        self.git("add", *sources)
        rows = self.report()["review_list"]
        self.assertEqual(len(rows), 3)
        visible = {r["path"] for r in rows}
        self.assertEqual(len(visible), 3)
        self.assertTrue(visible.issubset(tests))

        # Change a related file outside the shortlist. Only --worktree
        # should detect this, and the boost must precede the top-three cut.
        outside = next(name for name in tests if name not in visible)
        self.edit(outside)
        self.assertEqual(self.report()["review_list"], rows)
        boosted = self.report("--worktree")["review_list"]
        self.assertLessEqual(len(boosted), 3)
        self.assertEqual([r["path"] for r in boosted if r["unstaged"]], [outside])

    def test_no_longer_tracked(self):
        source, target = "src/orbit.py", "tests/test_orbit.py"
        history = [{"id": str(i), "files": [source, target]} for i in range(8)]
        report = om.analyze(history, [source], tracked={source})
        self.assertEqual(report["review_list"], [])

    def test_new_companion_only_on_request_and_never_ignored_files(self):
        self.commit(".gitignore")
        self.edit("src/cart.py", "src/tax.py", "tests/test_cart.py", "tests/test_tax.py", "diary.txt")
        (self.repo / ".gitignore").write_text("tests/test_tax.py\n")
        self.git("add", "src")
        regular = self.report("--worktree")
        self.assertEqual(regular["review_list"], [])
        extra = self.report("--worktree", "--include-new")
        self.assertEqual(regular["verdict"], extra["verdict"])
        self.assertEqual(regular["metrics"], extra["metrics"])
        row, = extra["review_list"]
        self.assertEqual(row["path"], "tests/test_cart.py")
        self.assertTrue(row["untracked"])
        self.assertNotIn("diary.txt", json.dumps(extra))
        self.assertNotIn("tests/test_tax.py", json.dumps(extra))
        self.git("add", "tests/test_cart.py")
        self.assertEqual(self.report("--worktree", "--include-new")["review_list"], [])

    def test_scaffolding_does_not_make_every_local_edit_related(self):
        self.commit("app.py", "docs/setup.md", "notes.md", "tests/test_app.py")
        self.edit("app.py", "docs/setup.md", "notes.md", "tests/test_app.py")
        self.git("add", "app.py")
        rows = self.report("--worktree")["review_list"]
        self.assertEqual([r["path"] for r in rows], ["tests/test_app.py"])
