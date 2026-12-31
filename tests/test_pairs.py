"""Path-only evidence should work without any filename convention."""
import unittest

import pairs


def history(*groups):
    return [{"id": str(i), "files": list(group)} for i, group in enumerate(groups)]


class PairTests(unittest.TestCase):
    def test_sparse_evidence_is_visible_before_four_edits(self):
        index = pairs.Index()
        events = history(*[("engine", "ledger")] * 3)
        for i, event in enumerate(events):
            self.assertEqual(index.rank(["engine"], {"ledger"}),
                             pairs.rank(events[:i], ["engine"], {"ledger"}))
            index.learn(event)
            row, = index.rank(["engine"], {"ledger"})
            self.assertEqual(row["path"], "ledger")
            self.assertEqual(row["source"], "engine")
            self.assertIn(f"{i+1}/{i+1}", row["detail"])
            self.assertEqual(row["score"], (.5, .75, .875)[i])

    def test_direction_and_hub_penalty(self):
        events = history(*([("a", "b")] * 3 + [("b",)] * 3 + [("x",)] * 50))
        forward, = pairs.rank(events, ["a"], {"b"})
        reverse, = pairs.rank(events, ["b"], {"a"})
        self.assertGreater(forward["score"], reverse["score"])
        self.assertIn("3/6", reverse["detail"])
        hub = history(*([("a", "b", "hub")] * 3 + [("hub",)] * 30))
        peer, common = pairs.rank(hub, ["a"], {"b", "hub"})
        self.assertEqual(peer["path"], "b")
        self.assertLess(common["score"], peer["score"] / 2)

    def test_smaller_and_more_recent_edits_win(self):
        events = history(("a", "wide", "c", "d", "e"), ("a", "tight"))
        targets = {"tight", "wide"}
        for order in (events, reversed(events)):
            self.assertEqual(pairs.rank(order, ["a"], targets)[0]["path"], "tight")
        same_size = history(("a", "old"), ("a", "recent"))
        first, second = pairs.rank(same_size, ["a"], {"old", "recent"})
        self.assertEqual(first["path"], "recent")
        self.assertGreater(first["score"], second["score"])

    def test_multiple_anchors_corroborate_without_duplicate_votes(self):
        events = history(("a", "b", "c", "c"))
        one, = pairs.rank(events, ["a"], {"c"})
        both, = pairs.rank(events, ["b", "a", "b"], {"c"})
        self.assertEqual(both["source"], "a")
        self.assertGreater(both["score"], one["score"])
        self.assertLess(both["score"], .7)
        self.assertEqual([both], pairs.rank(history(("a", "b", "c")), ["a", "b"], {"c"}))

    def test_only_tracked_unstaged_companions_are_eligible(self):
        events = history(("a", "b", "gone"), ("a",), ())
        for staged in (["a", "b"], ["unknown"], []):
            self.assertEqual(pairs.rank(events, staged, {"a", "b"}), [])
        self.assertEqual(pairs.rank(events, ["a"], set()), [])

    def test_deterministic_ties_and_limit(self):
        targets = {str(i) for i in range(11)}
        events = history(["source", *targets])
        rows = pairs.rank(events, ["source"], targets, limit=None)
        self.assertEqual([r["path"] for r in rows], sorted(targets))
        self.assertEqual(pairs.rank(events, ["source"], targets), rows[:10])
        self.assertEqual(pairs.rank(events, ["source"], targets, limit=1), rows[:1])
