"""Content context reads only immutable Git objects in a temporary repository."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import contextio
from gitio import read_repo


class ContextTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.git("init", "--quiet", "-b", "main")
        for path, data in {"src/core.py": b"old\n", "tests/test_core.py": b"test\n",
                           "docs/use.md": b"text\n", "delete.ts": b"gone\n",
                           "binary.py": b"\x00\xff", "private.pem": b"private"}.items():
            self.write(path, data)
        self.git("add", "-A")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.test",
                 "commit", "-qm", "base")

    def git(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        return subprocess.check_output(["git", "-C", str(self.repo), *args], env=env)

    def write(self, name, data):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def read(self):
        return contextio.read(self.repo, read_repo(self.repo)[1])

    def test_from_index_not_worktree(self):
        self.write("src/core.py", b"staged\n")
        self.write("new.js", b"new\n")
        (self.repo / "delete.ts").unlink()
        self.git("add", "-A")
        self.write("src/core.py", b"worktree-only secret")
        self.write("tests/test_core.py", b"other worktree secret")
        self.write("private.py", b"untracked source")
        index = self.repo / ".git/index"
        before = index.read_bytes(), index.stat().st_mtime_ns
        changes, files = self.read()
        self.assertEqual(changes, {"src/core.py": ("old\n", "staged\n"),
                                   "new.js": ("", "new\n"), "delete.ts": ("gone\n", "")})
        self.assertEqual(files, {"tests/test_core.py": "test\n", "docs/use.md": "text\n"})
        self.assertEqual(before, (index.read_bytes(), index.stat().st_mtime_ns))

    def test_refuses_stale_inventory_and_large_or_binary_staged(self):
        self.write("src/core.py", b"changed")
        self.git("add", "src/core.py")
        with self.assertRaisesRegex(ValueError, "Staging changed"):
            contextio.read(self.repo, [])
        with patch.object(contextio, "_MAX_BLOB", 4):
            with self.assertRaisesRegex(ValueError, "staged blob exceeds"):
                self.read()
        self.write("src/core.py", b"\x00binary")
        self.git("add", "src/core.py")
        with self.assertRaisesRegex(ValueError, "not UTF-8 text"):
            self.read()

    def test_aggregate_limit_fails_instead_of_truncating(self):
        self.write("src/core.py", b"changed")
        self.git("add", "src/core.py")
        with patch.object(contextio, "_MAX_TOTAL", 4):
            with self.assertRaisesRegex(ValueError, "exceeds 32 MiB"):
                self.read()

    def test_large_candidates_are_not_partially_read(self):
        self.write("src/core.py", b"new")
        self.git("add", "src/core.py")
        with patch.object(contextio, "_MAX_BLOB", 4):
            changes, files = self.read()
        self.assertEqual(changes["src/core.py"], ("old\n", "new"))
        self.assertEqual(files, {})

    def test_detect_index_changed_during_read(self):
        self.write("src/core.py", b"changed")
        self.git("add", "src/core.py")
        reader = contextio._texts

        def mutate(*args):
            result = reader(*args)
            self.write("docs/use.md", b"some staged docs")
            self.git("add", "docs/use.md")
            return result

        with patch.object(contextio, "_texts", side_effect=mutate):
            with self.assertRaisesRegex(ValueError, "HEAD or index changed"):
                self.read()

    @unittest.skipIf(os.name == "nt", "Symlink privileges differ on Windows")
    def test_no_symlink_content_or_external_driver(self):
        self.write(".gitattributes", b"*.py filter=guard diff=guard\n")
        (self.repo / "link.py").symlink_to("/dev/null")
        self.git("add", ".gitattributes", "link.py")
        self.write("src/core.py", b"changed")
        self.git("add", "src/core.py")
        for key in ("filter.guard.clean", "filter.guard.process", "core.fsmonitor",
                    "diff.guard.command", "diff.guard.textconv"):
            self.git("config", key, "echo called > marker")
        changes, files = self.read()
        self.assertIn("src/core.py", changes)
        self.assertNotIn("link.py", changes)
        self.assertNotIn("link.py", files)
        self.assertFalse((self.repo / "marker").exists())

    @unittest.skipIf(os.name == "nt", "Windows forbids line breaks in names")
    def test_odd_names_and_root_relative(self):
        path = "-weird\nfile\t.py"
        self.write(path, "λ\n".encode())
        self.git("add", "--", path)
        changes, files = contextio.read(self.repo / "src", [path])
        self.assertEqual(changes[path], ("", "λ\n"))
        self.assertIn("src/core.py", files)

    def test_missing_blob_fails_closed(self):
        self.write("src/core.py", b"changed")
        self.git("add", "src/core.py")
        oid = self.git("rev-parse", ":src/core.py").strip().decode()
        path = self.repo / ".git/objects" / oid[:2] / oid[2:]
        path.chmod(0o600)
        path.unlink()
        with self.assertRaisesRegex(ValueError, "blob"):
            self.read()
