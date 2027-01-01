"""The regular manual list should not fill three slots just because it can."""
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest

import omitmeter as om


def rank(groups, staged, matches=(), **kwargs):
    events = [{"files": group} for group in groups]
    report = {"staged": staged, "verdict": "abstain", "content": {"matches": matches}}
    tracked = {p for group in groups for p in group}
    return om.shortlist(events, report, tracked, **kwargs)


class FocusedList(unittest.TestCase):
    def test_scattered_edits_must_add_up_to_a_pair(self):
        groups = [("other",), ("a", "b", "c"), ("a", "b", "d")]
        self.assertEqual([r["path"] for r in rank(groups, ["a"])], ["b"])
        self.assertEqual(len(rank(groups, ["a"], explore=True)), 3)

    def test_hub_does_not_count_just_because_it_is_everywhere(self):
        self.assertEqual(rank([("a", "hub"), ("b", "hub")], ["a"]), [])

    def test_group_and_name_preserved_without_pair(self):
        groups = [("other",), ("a", "b", "c")]
        self.assertEqual([r["path"] for r in rank(groups, ["a", "b"])], ["c"])
        rows = rank([("src/ledger.py",), ("tests/test_ledger.py",)], ["src/ledger.py"])
        self.assertEqual(rows[0]["path"], "tests/test_ledger.py")

    def test_one_large_scaffold_does_not_make_a_specific_group(self):
        bulk = ("a", "b", *(f"rand{i}" for i in range(10)))
        self.assertEqual(rank([bulk, ("other",)], ["a", "b"]), [])

    def test_follow_content_without_misattributing_evidence(self):
        match = {"path": "b", "score": .94, "source": "z", "detail": "Old import"}
        rows = rank([("other",), ("a", "b", "c")], ["a", "z"], [match])
        self.assertEqual(rows, [dict(match, unstaged=False)])
        match["score"] = .1
        self.assertEqual(rank([("other",), ("a", "b", "c")], ["a", "z"], [match]),
                         [dict(match, unstaged=False)])

    def test_qualifying_candidate_below_unfiltered_cutoff(self):
        bulk = tuple(f"bulk{i:02}" for i in range(20))
        groups = [("a", "specific")] + [("specific",)] * 10 + [("x",)] * 60 + [
            ("a", *bulk[:10]), ("a", *bulk[10:])]
        import neighbors
        history = [{"files": group} for group in groups]
        raw = neighbors.rank(history, ["a"], limit=None)
        self.assertEqual(raw[20]["path"], "specific")
        self.assertEqual([r["path"] for r in rank(groups, ["a"])], ["specific"])
        script = Path(__file__).resolve().parents[1] / "standalone" / "omitmeter.py"
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)

            def git(*args):
                subprocess.run(["git", "-c", "user.name=Tester", "-c",
                                "user.email=t@example.test", *args], cwd=repo, env=env, check=True)

            git("init", "--template=", "-q")
            for n, group in enumerate(groups):
                for name in group:
                    (repo / name).write_text(str(n))
                git("add", *group)
                git("commit", "-qm", str(n))
            (repo / "a").write_text("staged")
            git("add", "a")
            before = (repo / ".git/index").read_bytes()
            raw = subprocess.check_output(
                [sys.executable, "-B", str(script), "--json", "--list"],
                cwd=repo, env=env)
            report = json.loads(raw)
            self.assertEqual([r["path"] for r in report["review_list"]], ["specific"])
            self.assertEqual((repo / ".git/index").read_bytes(), before)

    def test_portable_entry_point_suppresses_bulk_noise(self):
        script = Path(__file__).resolve().parents[1] / "standalone" / "omitmeter.py"
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)

            def git(*args):
                subprocess.run(["git", "-c", "user.name=Tester", "-c",
                                "user.email=t@example.test", *args], cwd=repo, env=env, check=True)

            git("init", "--template=", "-q")
            for filename in ("engine.py", "style.css", "assets.png", "sample.txt"):
                (repo / filename).write_text("v=1\n")
            git("add", ".")
            git("commit", "-qm", "bootstrap")
            (repo / "engine.py").write_text("v=2\n")
            git("add", "engine.py")
            before = (repo / ".git/index").read_bytes()
            reports = []
            for flag in ("--list", "--explore"):
                raw = subprocess.check_output(
                    [sys.executable, "-B", str(script), "--json", "--check", "--content", flag],
                    cwd=repo, env=env)
                reports.append(json.loads(raw))
            self.assertEqual(reports[0].pop("review_list"), [])
            self.assertEqual(len(reports[1].pop("review_list")), 3)
            self.assertEqual(*reports)
            self.assertEqual((repo / ".git/index").read_bytes(), before)
