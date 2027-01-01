"""Path-only ranking on synthetic histories; never inspect future labels."""
import unittest

import neighbors


def history(*groups):
    return [{"id": str(i), "files": list(group)} for i, group in enumerate(groups)]


def index(groups):
    model = neighbors.Index()
    for event in history(*groups):
        model.learn(event)
    return model


class NeighborsTests(unittest.TestCase):
    def test_sparse_evidence_is_visible_without_an_automatic_warning(self):
        model = index([("other",)] * 25 + [("engine", "ledger")])
        row, = model.rank(["engine"], {"ledger"})
        self.assertEqual(row["path"], "ledger")
        self.assertEqual(row["support"], 1)
        self.assertFalse(row["high_confidence"])
        self.assertIsNone(model.recommend(["engine"], {"ledger"}))
        model.learn({"id": "next", "files": ["engine", "ledger"]})
        row = model.recommend(["engine"], {"ledger"})
        self.assertEqual(row["path"], "ledger")
        self.assertEqual(row["support"], 2)

    def test_hub_does_not_displace_a_specific_peer(self):
        model = index([("anchor", "peer", "hub")] * 3 +
                      [("hub", str(i)) for i in range(40)] + [("else",)] * 10)
        rows = model.rank(["anchor"], {"hub", "peer"})
        self.assertEqual([r["path"] for r in rows], ["peer", "hub"])
        self.assertGreater(rows[0]["score"], rows[1]["score"])
        self.assertGreater(rows[0]["lift"], rows[1]["lift"])
        self.assertIsNone(model.recommend(["anchor"], {"hub"}))

    def test_recency_breaks_otherwise_equal_historical_links(self):
        model = index([("anchor", "old"), ("anchor", "new")])
        rows = model.rank(["anchor"], {"old", "new"})
        self.assertEqual(rows[0]["path"], "new")
        self.assertGreater(rows[0]["score"], rows[1]["score"])

    def test_current_patch_context_outweighs_isolated_pairs(self):
        groups = [("unrelated",)] * 25 + [("alpha", "other-a"), ("beta", "other-b"),
                                         ("alpha", "beta", "companion")]
        model = index(groups)
        rows = model.rank(["beta", "alpha"], {"other-a", "other-b", "companion"})
        top = rows[0]
        self.assertEqual(top["path"], "companion")
        self.assertEqual(top["context_support"], 1)
        self.assertFalse(top["high_confidence"])
        # The same earlier commit must not count twice simply because both
        # of its anchors are visible or listed twice.
        self.assertEqual(rows, model.rank(["alpha", "beta", "alpha"],
                                         {"companion", "other-b", "other-a"}))
        model.learn({"id": "repeat", "files": ["alpha", "beta", "companion"]})
        self.assertEqual(model.recommend(["alpha", "beta"])["path"], "companion")

    def test_large_scaffold_does_not_grant_many_strong_warnings(self):
        wide = ("a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l")
        model = index([("noise",)] * 20 + [wide, wide])
        rows = model.rank(["a", "b"])
        self.assertEqual(len(rows), 10)
        self.assertEqual(rows[0]["margin"], 0)
        self.assertTrue(all(not row["high_confidence"] for row in rows))
        self.assertIsNone(model.recommend(["a", "b"]))

    def test_role_match_competes_but_needs_history_for_automatic(self):
        source, test = "src/parser.py", "tests/test_parser.py"
        model = index([("unrelated",)] * 20 + [(source,)])
        row, = model.rank([source], {source, test})
        self.assertEqual(row["name_strength"], .78)
        self.assertEqual(row["support"], 0)
        self.assertIsNone(model.recommend([source], {source, test}))
        # A named companion with an actual co-edit ranks ahead of other files.
        model = index([("unrelated",)] * 20 + [(source, "README.md"), (source, test)])
        rows = model.rank([source], {source, test, "README.md"})
        self.assertEqual(rows[0]["path"], test)
        self.assertIn("test names", rows[0]["detail"])

    def test_competing_equal_candidates_abstain(self):
        model = index([("other",)] * 30 + [("a", "b", "c")] * 5)
        rows = model.rank(["a"], {"b", "c"})
        self.assertEqual([row["path"] for row in rows], ["b", "c"])
        self.assertEqual(rows[0]["score"], rows[1]["score"])
        self.assertFalse(rows[0]["high_confidence"])
        self.assertIsNone(model.predict(["a"]))

    def test_tracked_inventory_and_staged_filter(self):
        model = index([("a", "b"), ("a", "gone"), ("a", "b")])
        self.assertEqual([r["path"] for r in model.rank(["a"], {"b"})], ["b"])
        self.assertEqual(model.rank(["a", "b"], {"a", "b"}), [])
        self.assertEqual(model.rank([], {"b"}), [])
        self.assertEqual(model.rank([str(i) for i in range(13)]), [])
        self.assertEqual(model.rank(["a"], set()), [])

    def test_online_learning_matches_one_shot_prefix(self):
        events = history(("warm",), ("a", "b"), ("a", "c"), ("a", "b"))
        model = neighbors.Index()
        for i, event in enumerate(events):
            before = model.rank(["a"], {"b", "c"})
            self.assertEqual(before, neighbors.rank(events[:i], ["a"], {"b", "c"}))
            self.assertEqual(before, model.rank(["a"], {"c", "b"}))
            model.learn(event)
        all_rows = model.rank(["a"], {"b", "c"})
        self.assertEqual(model.rank(["a"], {"b", "c"}, limit=1), all_rows[:1])
        self.assertEqual(model.rank(["a"], {"b", "c"}, limit=0), [])
        self.assertTrue(all(0 <= row["score"] <= 1 for row in all_rows))
