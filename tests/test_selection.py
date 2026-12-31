"""Automatic fallback must select one calibrated policy, never a lucky candidate."""
import json
import subprocess
import sys
import unittest

import omitmeter as om


def events(groups):
    return [{"id": str(i), "files": list(files)} for i, files in enumerate(groups)]


class PolicySelection(unittest.TestCase):
    def test_auto_fallback_uses_qualified_engine_and_its_own_receipts(self):
        history, staged = om.sample_history()
        for budget, selected, verdict in [(.05, "ranked", "abstain"),
                                           (.06, "classic", "review"),
                                           (.08, "ranked", "review")]:
            with self.subTest(budget=budget):
                auto = om.review(history, staged, budget)
                fixed = om.review(history, staged, budget, engine=selected)
                self.assertEqual(auto["engine"], selected)
                self.assertEqual(auto["selection"], "auto")
                self.assertEqual(auto["verdict"], verdict)
                for field in ("qualified", "candidate", "metrics", "trials",
                              "failed_checks", "review_list"):
                    self.assertEqual(auto[field], fixed[field])
                if selected == "classic":
                    rejected = om.review(history, staged, budget, engine="ranked")
                    self.assertFalse(rejected["qualified"])
                    self.assertTrue(auto["qualified"])
                    self.assertEqual(auto["ranked_failures"], rejected["failed_checks"])
                if verdict == "abstain":
                    self.assertFalse(auto["qualified"])

    def test_engine_choice_does_not_depend_on_staged_files_or_worktree(self):
        history, staged = om.sample_history()
        for budget, selected in ((.05, "ranked"), (.06, "classic"), (.08, "ranked")):
            before = om.review(history, staged, budget)
            for visible in ([], ["unseen"], ["src/ledger.py", "tests/test_ledger.py"]):
                with self.subTest(budget=budget, visible=visible):
                    result = om.review(history, visible, budget, tracked=set(visible),
                                       dirty={"tests/test_ledger.py"})
                    self.assertEqual(result["engine"], selected)
                    self.assertEqual(result["metrics"], before["metrics"])
                    self.assertEqual(result["trials"], before["trials"])
                    self.assertNotEqual(result["verdict"], "review")

    def test_fixed_engines_replay_only_past_events(self):
        pair = ("alpha.txt", "beta.csv")
        groups = [("warmup.txt",)] * 20 + [pair] * 8
        history = events(groups)
        prefix = history[:23]
        for engine, first_guess in (("ranked", 2), ("classic", 4)):
            with self.subTest(engine=engine):
                earlier = om.review(prefix, [pair[0]], engine=engine)
                later = om.review(history, [pair[0]], engine=engine)
                changed = om.review(history, ["unseen"], tracked={"unseen"},
                                    dirty={pair[1]}, engine=engine)
                self.assertEqual(later["trials"], changed["trials"])
                self.assertEqual(earlier["trials"], later["trials"][:len(earlier["trials"])])
                for i, row in enumerate(later["trials"]):
                    self.assertEqual(row["guess"], row["hidden"] if i >= first_guess else None)
                    self.assertIsNone(row["alarm"])
        # Naming rules need prior inventory too. A never-observed target
        # must not leak into a replay from later history or the current index.
        source, test = "src/orbit.py", "tests/test_orbit.py"
        hist = events([("warmup.txt",)] * 20 + [(source, test), (source, test)])
        report = om.review(hist, [source], tracked={source, test}, engine="ranked")
        self.assertIsNone(report["trials"][0]["guess"])

    def test_two_focused_edits_can_warn_but_names_alone_cannot(self):
        groups = [(f"src/item{i}.py", f"tests/test_item{i}.py") for i in range(8)]
        pair = ("rates.csv", "prices.txt")
        lone = ("engine.txt", "ledger.csv")
        source, test = "src/orbit.py", "tests/test_orbit.py"
        history = events(groups * 10 + [lone, (test,), (source,), pair, pair])
        report = om.review(history, [pair[0]])
        self.assertTrue(report["qualified"])
        self.assertEqual(report["engine"], "ranked")
        self.assertEqual(report["verdict"], "review")
        self.assertEqual(report["candidate"]["path"], pair[1])
        self.assertEqual(report["candidate"]["support"], 2)
        old = om.review(history, [pair[0]], engine="classic")
        self.assertTrue(old["qualified"])
        self.assertEqual(old["verdict"], "abstain")
        self.assertEqual(om.review(history, pair)["verdict"], "abstain")
        for a, b in (lone, (source, test)):
            manual = om.review(history, [a])
            self.assertTrue(manual["qualified"])
            self.assertEqual(manual["verdict"], "abstain")
            self.assertIsNone(manual["candidate"])
            self.assertIn(b, [r["path"] for r in manual["review_list"]])

    def test_cli_flags_and_manual_list_do_not_change_check_exit(self):
        for args, value, selected in [
            (["--budget", ".06"], 1, "classic"),
            (["--budget", ".06", "--ranked"], 0, "ranked"),
            (["--budget", ".08", "--classic"], 1, "classic"),
            (["--budget", ".05", "--list"], 0, "ranked"),
        ]:
            with self.subTest(args=args):
                cmd = [sys.executable, om.__file__, "--demo", "--check", *args]
                proc = subprocess.run(cmd + ["--json"], capture_output=True)
                self.assertEqual(proc.returncode, value, proc.stderr)
                report = json.loads(proc.stdout)
                self.assertEqual(report["engine"], selected)
                if "--list" in args:
                    self.assertTrue(report["review_list"])
                    plain = subprocess.run(cmd, capture_output=True)
                    self.assertEqual(plain.returncode, 0)
                    self.assertIn(b"Manual review only", plain.stdout)
                    self.assertIn(b"tests/test_ledger.py", plain.stdout)
