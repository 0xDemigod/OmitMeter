"""Integration tests against disposable local Git repositories."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import gitio
from gitio import read_repo, tracked_paths


class GitIOTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name)
        self.git("init", "--quiet", "-b", "main")
        self.git("config", "user.name", "Private author")
        self.git("config", "user.email", "private@example.test")
        self.git("config", "commit.gpgsign", "false")

    def git(self, *args):
        env = {k: v for k,v in os.environ.items() if not k.startswith("GIT_")}
        env["GIT_CONFIG_GLOBAL"] = os.devnull
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        return subprocess.check_output(["git", "-C", str(self.repo), *args],
                                       env=env, stderr=subprocess.STDOUT).strip()

    def write(self, name, data=b"private source"):
        target = self.repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def commit(self, msg):
        self.git("add", "-A")
        self.git("commit", "--quiet", "--allow-empty", "-m", msg)
        return self.git("rev-parse", "--short=12", "HEAD").decode("ascii")

    def test_unborn_staged(self):
        self.assertEqual(read_repo(self.repo), ([], []))
        self.assertEqual(tracked_paths(self.repo), set())
        self.write("first.py")
        self.git("add", "first.py")
        self.assertEqual(read_repo(self.repo), ([], ["first.py"]))
        self.assertEqual(tracked_paths(self.repo), {"first.py"})

    def test_order_limit_empty_and_staging_scope(self):
        self.write("a")
        one = self.commit("secret message 1")
        two = self.commit("empty")
        self.write("a", b"modified")
        self.write("dir/b")
        three = self.commit("third commit")
        self.git("mv", "dir/b", "new")
        self.write("untracked")
        self.write("a", b"unstaged change")
        index = (self.repo / ".git/index").read_bytes()
        mtime = (self.repo / ".git/index").stat().st_mtime_ns
        expected = [
            {"id": one, "files": ["a"]},
            {"id": two, "files": []},
            {"id": three, "files": ["a", "dir/b"]},
        ]
        self.assertEqual(read_repo(self.repo), (expected, ["dir/b", "new"]))
        self.assertEqual(read_repo(self.repo, 2), (expected[1:], ["dir/b", "new"]))
        # From a nested directory, all repo paths remain root-relative.
        self.assertEqual(read_repo(self.repo / "dir"), (expected, ["dir/b", "new"]))
        self.assertEqual(tracked_paths(self.repo / "dir"), {"a", "new"})
        self.assertEqual((self.repo / ".git/index").read_bytes(), index)
        self.assertEqual((self.repo / ".git/index").stat().st_mtime_ns, mtime)
        self.assertEqual(self.git("rev-parse", "--short=12", "HEAD").decode(), three)

    def test_non_utf8_git_path_bytes(self):
        # APFS cannot create all byte sequences that can occur in a Linux checkout.
        blob = b"\0!0123456789ab\0\na\xff\0"
        event, = gitio._parse_log(blob)
        self.assertEqual(event["files"][0].encode("utf8", "surrogateescape"), b"a\xff")

    @unittest.skipIf(os.name == "nt", "Windows forbids line breaks in names")
    def test_raw_paths_and_marker_collision(self):
        names = ["!0123456789ab", "lead space ", "\n\nlead",
                 "tab\tinside", "line\nbreak"]
        for name in names:
            self.write(name)
        self.git("add", "-A")
        self.assertEqual(set(read_repo(self.repo)[1]), set(names))
        commit = self.commit("opaque paths")
        out = read_repo(self.repo)
        self.assertEqual(out[0][0]["id"], commit)
        self.assertEqual(set(out[0][0]["files"]), set(names))
        self.assertEqual(out[1], [])

    def test_first_parent_merge_diff(self):
        self.write("base.txt")
        initial = self.commit("base")
        self.git("switch", "--quiet", "-c", "feature")
        self.write("other.py")
        side = self.commit("feature")
        self.git("switch", "--quiet", "main")
        self.write("main.py")
        main = self.commit("main")
        self.git("merge", "--quiet", "--no-ff", "feature", "-m", "merge")
        merge = self.git("rev-parse", "--short=12", "HEAD").decode()
        events, staged = read_repo(self.repo)
        self.assertEqual(events, [
            {"id": initial, "files": ["base.txt"]},
            {"id": main, "files": ["main.py"]},
            {"id": merge, "files": ["other.py"]},
        ])
        self.assertNotIn(side, [e["id"] for e in events])
        self.assertEqual(staged, [])

    def test_environment_cannot_redirect(self):
        self.write("here")
        self.commit("here")
        self.write("staged")
        self.git("add", "staged")
        with patch.dict(os.environ, {"GIT_DIR": str(self.repo/"does-not-exist"),
                                     "GIT_INDEX_FILE": str(self.repo/"other-index")}):
            self.assertEqual(read_repo(self.repo)[1], ["staged"])

    def test_program_from_a_full_folder_of_path(self):
        """Windows would start a git.exe in the current folder, which can be the repository."""
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)
        for name in ("git.exe", "bin/git.exe", "tools/git.exe"):
            self.write(name)
        for folder in (str(self.repo / "tools"), f'"{self.repo / "tools"}"'):
            search = os.pathsep.join(["", ".", "bin", folder])
            self.assertEqual(gitio._git_program(search), str(self.repo / "tools" / "git.exe"))
        with self.assertRaisesRegex(ValueError, "not on PATH"):
            gitio._git_program(os.pathsep.join(["", ".", "bin"]))

    def test_invalid_inputs_and_output_bound(self):
        self.write("file")
        self.commit("file")
        for limit in [0, -1, 5001, True, 1.5]:
            with self.assertRaises(ValueError):
                read_repo(self.repo, limit)
        with self.assertRaises(ValueError):
            read_repo(self.repo / "nonexistent")
        with patch.object(gitio, "_MAX_BYTES", 1):
            with self.assertRaisesRegex(ValueError, "exceeds"):
                read_repo(self.repo)


if __name__ == "__main__":
    unittest.main()
