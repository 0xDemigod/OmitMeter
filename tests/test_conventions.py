"""Naming rules should be useful before a pair has ever changed together."""
import unittest

from conventions import build_index, rank


class ConventionTests(unittest.TestCase):
    def test_both_directions(self):
        for left, right in [
            ("src/app/mailer.py", "tests/test_mailer.py"),
            ("src/Panel.tsx", "src/Panel.spec.ts"),
            ("client/fetch.js", "client/fetch.test.js"),
            ("lib/jobs/post.rb", "spec/jobs/post_spec.rb"),
            ("src/main/java/a/Store.java", "src/test/java/a/StoreTest.java"),
            ("db/cache.go", "db/cache_test.go"),
            ("locale/ja/LC_MESSAGES/ui.po", "locale/ja/LC_MESSAGES/ui.mo"),
            ("lib/box.py", "lib/box.pyi"),
            ("src/math/vector.cpp", "include/math/vector.hpp"),
        ]:
            for source, target in [(left, right), (right, left)]:
                with self.subTest(source=source):
                    result = rank([], [source], {source, target})
                    self.assertEqual(len(result), 1)
                    self.assertEqual(result[0]["path"], target)
                    self.assertEqual(result[0]["source"], source)
                    self.assertGreaterEqual(result[0]["score"], .7)
                    self.assertTrue(result[0]["detail"])

    def test_weaker_evidence_is_separate(self):
        staged = ["src/model/prices.py"]
        tracked = {"docs/model/prices.rst", "tests/model/prices.py", *staged}
        rows = rank([], staged, tracked)
        self.assertEqual({row["path"] for row in rows}, tracked - set(staged))
        self.assertTrue(all(.5 <= row["score"] < .7 for row in rows))

    def test_avoid_accidental_matches(self):
        for source, target in [
            ("src/index.ts", "src/index.spec.ts"),
            ("a/__init__.py", "tests/test___init__.py"),
            ("engine/a.py", "tests/client/test_a.py"),
            ("app.py", "test_app.js"),
            ("cat.py", "tests/test_catalog.py"),
            ("locale/de/ui.mo", "locale/it/ui.po"),
            ("src/loader.cpp", "misc/loader.md"),
            ("lib/drag.ts", "lib/drag.js"),
        ]:
            with self.subTest(source=source):
                self.assertEqual(rank([], [source], {source, target}), [])

    def test_ambiguous_either_way(self):
        files = {"tests/test_model.py", "src/a/model.py", "src/b/model.py"}
        for path in files:
            self.assertEqual(rank([], [path], files), [])
        self.assertEqual(rank([], ["src/b/model.py", "tests/test_model.py"], files), [])

    def test_mirrored_directory_wins_even_if_already_staged(self):
        source, test = "src/api/router.py", "tests/api/test_router.py"
        files = {source, test, "tests/test_router.py"}
        self.assertEqual(rank([], [source], files)[0]["path"], test)
        self.assertEqual(rank([], [source, test], files), [])

    def test_incremental_index_does_not_learn_from_queries(self):
        index = build_index([])
        source, target = "fees.py", "tests/test_fees.py"
        self.assertEqual(rank([], [source], index), [])
        self.assertEqual(rank([], [target], index), [])
        index.update([target])
        self.assertEqual(rank([], [source], index), rank([], [source], {target}))
        self.assertEqual(rank([], [target], index), [])

    def test_flattened_package_tests_are_weak_and_must_be_unique(self):
        source = "store/formats/csv.py"
        test = "store/test/test_csv.py"
        files = {source, test}
        self.assertEqual(rank([], [source], files)[0]["score"], .42)
        self.assertEqual(rank([], [test], files)[0]["path"], source)
        files.add("store/widgets/csv.py")
        self.assertEqual(rank([], [source], files), [])
        self.assertEqual(rank([], [test], files), [])
        files.add("store/test/formats/test_csv.py")
        result = rank([], [source], files)
        self.assertEqual(result[0]["path"], "store/test/formats/test_csv.py")

    def test_bounded_and_stable(self):
        staged = [f"widget{n}.rb" for n in range(12)]
        tracked = {f"spec/widget{n}_spec.rb" for n in range(12)}
        result = rank([], staged, tracked)
        self.assertEqual(len(result), 10)
        self.assertEqual(len(rank([], staged, tracked, limit=None)), 12)
        self.assertEqual(rank([], staged, tracked, limit=1), result[:1])
        self.assertEqual(result, rank([], staged[::-1], build_index(tracked)))
        # Buckets above the cap must abstain, not silently prefer first seen.
        tracked = {f"sub{i}/tests/test_file.py" for i in range(1000)}
        self.assertEqual(rank([], ["sub10/file.py"], tracked), [])
