"""Exercise opt-in worktree checks with real, disposable Git indexes."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from gitio import unstaged_paths


class UnstagedTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.git("init", "--quiet", "-b", "main")

    def git(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        subprocess.run(["git", "-C", str(self.repo), *args], env=env, check=True)

    def write(self, name, data=b"private source"):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def test_only_index_to_worktree_changes(self):
        self.assertEqual(unstaged_paths(self.repo), set())
        self.write(".gitignore", b"ignored\n")
        for path in ("src/code", "test", "gone", "touched"):
            self.write(path)
        self.git("add", "-A")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.test",
                 "commit", "-qm", "base")
        self.write("src/code", b"staged")
        self.write("new")
        self.git("add", "src/code", "new")
        self.write("test", b"new test")
        self.write("ignored")
        self.write("untracked")
        (self.repo / "gone").unlink()
        os.utime(self.repo / "touched", (1000000000, 1000000000))
        index = self.repo / ".git/index"
        before = index.read_bytes(), index.stat().st_mtime_ns
        with patch.dict(os.environ, {"GIT_INDEX_FILE": str(self.repo / "elsewhere")}):
            self.assertEqual(unstaged_paths(self.repo / "src"), {"test", "gone"})
        self.assertEqual(before, (index.read_bytes(), index.stat().st_mtime_ns))
        self.write("src/code", b"more edits after staging")
        self.assertEqual(unstaged_paths(self.repo), {"src/code", "test", "gone"})

    @unittest.skipIf(os.name == "nt", "Windows forbids line breaks in names")
    def test_raw_names_and_no_head(self):
        names = {"-n", " src /line\nbreak", "a\tb", "café"}
        for name in names:
            self.write(name)
        self.git("add", "-A")
        for name in names:
            self.write(name, b"changed")
        self.assertEqual(unstaged_paths(self.repo), names)

    def test_external_diff_textconv_and_fsmonitor_are_not_run(self):
        self.write(".gitattributes", b"file diff=local\n")
        self.write("file")
        self.git("add", "-A")
        self.write("file", b"changed")
        for key in ("diff.external", "diff.local.command", "diff.local.textconv",
                    "core.fsmonitor"):
            self.git("config", key, "echo called > marker")
        self.assertEqual(unstaged_paths(self.repo), {"file"})
        self.assertFalse((self.repo / "marker").exists())

    def test_declines_configured_filters_including_included_config(self):
        self.write(".gitattributes", b"file filter=My.Filter\n")
        self.write("file")
        self.git("add", "-A")
        self.write("file", b"changed")
        self.git("config", "include.path", "drivers")
        for key in ("clean", "process"):
            with self.subTest(key=key):
                self.write(".git/drivers", b'[filter "My.Filter"]\n' +
                           key.encode() + b' = echo called > marker\n')
                with self.assertRaisesRegex(ValueError, "without --worktree"):
                    unstaged_paths(self.repo)
                self.assertFalse((self.repo / "marker").exists())
