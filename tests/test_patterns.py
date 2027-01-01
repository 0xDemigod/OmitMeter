"""Experimental group scoring, replay boundaries and warning invariants."""
import unittest

import omitmeter as om
import patterns


class RecentPatterns(unittest.TestCase):
    def test_one_match_ambiguous_or_complete(self):
        index = patterns.Index()
        index.learn(("a", "b"))
        self.assertIsNone(index.winner(index.rank({"a"})))
        for _ in range(12):
            index.learn(("a", "b", "c"))
        self.assertIsNone(index.winner(index.rank({"a"})))
        self.assertEqual(index.winner(index.rank({"a", "c"})), "b")
        self.assertEqual(index.rank({"a", "b", "c"}), [])

    def test_complete_edits_count_against_a_guess_and_old_pairs_expire(self):
        index = patterns.Index()
        for _ in range(50):
            index.learn(("kernel", "old"))
        self.assertEqual(index.winner(index.rank(["kernel"])), "old")
        for _ in range(16):
            index.learn(("kernel",))
        self.assertEqual(index.rank(["kernel"]), [])
        for _ in range(16):
            index.learn(("kernel", "new"))
        self.assertEqual(index.winner(index.rank(["kernel"])), "new")
        self.assertEqual(len(index.history["kernel"]), 16)

    def test_overlap_is_not_independent_evidence(self):
        index = patterns.Index()
        index.learn(["a", "b", "c"])
        self.assertEqual(index.rank(["a", "b"]), [(.5, "c", "a")])
        self.assertEqual(index.rank(["b", "a"]), index.rank(["a", "b"]))

    def test_score_before_learning_and_matched_popularity(self):
        groups = [(str(i), {"a", "b"}) for i in range(5)]
        trials = [dict(id=str(i), hidden="b", baseline="a" if i > 1 else "b")
                  for i in range(5)]
        _, m = patterns.replay(groups, trials)
        self.assertEqual(m, dict(controls=5, alarms=0, trials=5, attempts=3,
                                 hits=3, baseline_hits=0))
        _, prefix = patterns.replay(groups[:2], trials[:2])
        self.assertEqual(prefix["attempts"], 0)
        with self.assertRaises(ValueError):
            patterns.replay(groups, list(reversed(trials)))

    def test_promotion_consumes_a_slot_only_when_history_declines(self):
        groups = [(str(i), {"a", "b"}) for i in range(60)]
        trials = [dict(id=str(i), hidden="b", baseline="c") for i in range(20, 60)]
        for qualified, present in ((False, True), (True, True), (False, False)):
            rows = [dict(path="x", score=.7)]
            if present:
                rows.append(dict(path="b", score=.1))
            report = dict(review_list=rows, trials=trials, staged=["a"], budget=.10,
                          qualified=qualified, verdict="abstain", engine="ranked")
            patterns.apply(report, groups, om.policy)
            self.assertEqual(report["verdict"] == "review", present and not qualified)
            self.assertEqual(report["pattern"]["metrics"]["attempts"], 40)
            if report["verdict"] == "review":
                self.assertEqual(report["candidate"]["path"], "b")
                self.assertEqual([r["path"] for r in report["review_list"]], ["x"])

    def test_failed_replay_never_warns(self):
        groups = [(str(i), {"a", "b"}) for i in range(6)]
        report = dict(review_list=[dict(path="b", score=.8)], trials=[], staged=["a"],
                      budget=.10, qualified=False, verdict="abstain", engine="ranked")
        patterns.apply(report, groups, om.policy)
        self.assertEqual(report["verdict"], "abstain")
        self.assertFalse(report["pattern"]["qualified"])
