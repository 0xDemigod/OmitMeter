"""Path checkpoints on actual temporary repositories."""
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

from intent import capture, verify


class IntentTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.file = self.root / "snapshot.json"
        self.git("init", "--quiet", "-b", "main")
        for path in ("a", "b", "deleted", "extra"):
            self.write(path, "old")
        self.git("add", "-A")
        self.commit("base")

    def git(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        return subprocess.check_output(["git", "-C", str(self.repo), *args], env=env)

    def write(self, name, data):
        (self.repo / name).write_text(data, encoding="utf-8")

    def commit(self, msg):
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.test",
                 "commit", "-qm", msg)

    def test_detect_omissions_partial_and_extra(self):
        self.write("a", "modified")
        self.git("add", "a")
        self.write("a", "additional edits")
        self.write("b", "private unstaged source")
        self.write("untracked", "not expected")
        (self.repo / "deleted").unlink()
        index = self.repo / ".git/index"
        before = index.read_bytes(), index.stat().st_mtime_ns
        result = capture(self.repo, self.file)
        self.assertEqual(result["expected"], ["a", "b", "deleted"])
        self.assertEqual(result["partial"], ["a"])
        self.assertEqual(before, (index.read_bytes(), index.stat().st_mtime_ns))
        raw = self.file.read_bytes()
        self.assertNotIn(b"private unstaged source", raw)
        self.assertNotIn(str(self.repo).encode(), raw)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o600)
        initial = verify(self.repo, self.file)
        self.assertFalse(initial["ok"])
        self.assertEqual(initial["missing"], ["b", "deleted"])
        self.assertEqual(initial["partial"], ["a"])
        self.git("add", "a", "b", "deleted")
        self.assertTrue(verify(self.repo, self.file)["ok"])
        self.write("extra", "modified")
        self.git("add", "extra")
        after = verify(self.repo, self.file)
        self.assertFalse(after["ok"])
        self.assertEqual(after["extra"], ["extra"])
        self.assertEqual(raw, self.file.read_bytes())

    def test_no_overwrites_or_internal_git_files(self):
        (self.repo / "deleted").unlink()
        with self.assertRaises(ValueError):
            capture(self.repo, self.repo / "deleted")
        with self.assertRaises(ValueError):
            capture(self.repo, self.repo / ".git/hooks/pre-commit")
        capture(self.repo, self.file)
        raw = self.file.read_bytes()
        with self.assertRaises(FileExistsError):
            capture(self.repo, self.file)
        self.assertEqual(raw, self.file.read_bytes())

    def test_stale_and_wrong_worktree(self):
        self.write("a", "edited")
        capture(self.repo, self.file)
        self.git("worktree", "add", "-q", "--detach", str(self.root / "other"), "HEAD")
        with self.assertRaisesRegex(ValueError, "Stale"):
            verify(self.root / "other", self.file)
        self.git("add", "a")
        self.commit("edited")
        with self.assertRaisesRegex(ValueError, "Stale"):
            verify(self.repo, self.file)

    def test_malformed_snapshot_fails_closed(self):
        capture(self.repo, self.file)
        original = json.loads(self.file.read_bytes())
        for state in (None, {}, dict(original, version=True),
                      dict(original, staged=["../file"]),
                      dict(original, staged=["a", "a"]),
                      dict(original, unstaged=[5]),
                      dict(original, head="abc")):
            with self.subTest(state=state):
                self.file.write_text(json.dumps(state), encoding="utf-8")
                with self.assertRaises(ValueError):
                    verify(self.repo, self.file)
        self.file.write_text('{"version":1,"version":1}', encoding="utf-8")
        with self.assertRaises(ValueError):
            verify(self.repo, self.file)

    def test_partial_is_about_current_worktree(self):
        self.write("a", "intended")
        self.git("add", "a")
        self.write("a", "scratch edits")
        self.assertEqual(capture(self.repo, self.file)["partial"], ["a"])
        self.assertFalse(verify(self.repo, self.file)["ok"])
        self.git("restore", "a")
        self.assertTrue(verify(self.repo, self.file)["ok"])

    def test_unborn_head_staged_new_file(self):
        unborn = self.root / "unborn"
        unborn.mkdir()
        self.repo = unborn
        self.git("init", "--quiet", "-b", "main")
        self.write("first", "new")
        self.git("add", "first")
        captured = capture(unborn, self.file)
        self.assertIsNone(captured["head"])
        self.assertEqual(captured["expected"], ["first"])
        self.assertTrue(verify(unborn, self.file)["ok"])
        self.commit("first")
        with self.assertRaisesRegex(ValueError, "Stale"):
            verify(unborn, self.file)

    @unittest.skipIf(os.name == "nt", "Windows forbids line breaks in names")
    def test_root_relative_and_special_names(self):
        special = "-a\nb\t"
        self.write(special, "draft")
        self.git("add", "--", special)
        subdir = self.repo / "part"
        subdir.mkdir()
        self.assertEqual(capture(subdir, self.file)["expected"], [special])
        self.assertTrue(verify(self.repo, self.file)["ok"])
