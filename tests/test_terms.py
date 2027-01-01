"""Static reference checks must not depend on historical co-edits."""
import unittest
from copy import deepcopy

import terms


class TermTests(unittest.TestCase):
    def rank(self, before, after, targets, path="src/pkg/engine.py", events=()):
        changes = {path: (before, after)}
        original = deepcopy((changes, targets))
        result = terms.rank(changes, targets, events)
        self.assertEqual(original, (changes, targets))
        return result

    def test_removed_import_even_with_no_history(self):
        rows = self.rank("def legacy_total(n): return n + 1",
                         "def current_total(n): return n + 1", {
            "tests/test_ledger.py": "from pkg.engine import legacy_total as f\nassert f(1) == 2",
            "other.py": "def legacy_total(n): return n",
            "comments.py": "# legacy_total was removed years ago\n",
            "docs.md": "The old legacy_total symbol was deprecated.",
        })
        self.assertEqual([x["path"] for x in rows], ["tests/test_ledger.py"])
        self.assertGreater(rows[0]["score"], .9)
        self.assertNotIn("legacy_total", rows[0]["detail"])
        self.assertIn("0 prior co-edits", rows[0]["detail"])

    def test_signature_incompatible_calls_only(self):
        rows = self.rank("def allocate(x, y=0): return x + y",
                         "def allocate(x, y): return x + y", {
            "missing.py": "from pkg.engine import allocate as alloc\nalloc(5)",
            "complete.py": "import pkg.engine as eng\neng.allocate(5, 6)",
            "ambiguous.py": "from unrelated.engine import allocate\nallocate(5)",
            "variadic.py": "from pkg.engine import allocate\nallocate(*args)",
            "only_import.py": "from pkg.engine import allocate",
        })
        self.assertEqual([x["path"] for x in rows], ["missing.py"])
        self.assertGreater(rows[0]["score"], .9)
        self.assertIn("signature", rows[0]["detail"])

    def test_posonly_and_keyword_only(self):
        rows = self.rank("def allocate(x, y=0): return x + y",
                         "def allocate(x, /, *, y): return x + y", {
            "a.py": "from pkg.engine import allocate\nallocate(x=5)",
            "b.py": "from pkg.engine import allocate\nallocate(5, 6)",
            "c.py": "from pkg.engine import allocate\nallocate(5, y=6)",
        })
        self.assertEqual([x["path"] for x in rows], ["a.py", "b.py"])

    def test_moved_definition_ignored(self):
        changes = {
            "old.py": ("def legacy_load(): pass", ""),
            "new.py": ("", "def legacy_load(): pass"),
        }
        self.assertEqual(terms.rank(changes, {"consumer.py": "legacy_load()"}, []), [])

    def test_still_exported_ignored(self):
        rows = self.rank("def legacy_load(): pass",
                         "def new_load(): pass\nlegacy_load = new_load", {
            "consumer.py": "from pkg.engine import legacy_load",
        })
        self.assertEqual(rows, [])

    def test_literal_replacement_needs_matching_context(self):
        rows = self.rank("cfg['legacy_timeout'] = 1",
                         "cfg['request_timeout'] = 1", {
            "tests.py": "assert cfg['legacy_timeout'] == 1",
            "comments.py": "# legacy_timeout",
            "unrelated.py": "legacy_timeout = 4",
        })
        self.assertEqual([x["path"] for x in rows], ["tests.py"])
        self.assertNotIn("legacy_timeout", rows[0]["detail"])
        unrelated = self.rank("cfg['legacy_timeout'] = 1",
                              "something('request_timeout')", {
            "tests.py": "assert cfg['legacy_timeout'] == 1",
        })
        self.assertEqual(unrelated, [])

    def test_js_declaration_and_comment(self):
        rows = self.rank("export function legacyLookup(x) { return x; }",
                         "export function currentLookup(x) { return x; }", {
            "test.js": "expect(legacyLookup(1)).toEqual(1);",
            "comment.js": "// no longer uses legacyLookup",
            "subword.js": "use(legacyLookupMore);",
            "notes.md": "use legacyLookup",
        }, path="src/api.js")
        self.assertEqual([x["path"] for x in rows], ["test.js", "notes.md"])
        self.assertLess(rows[-1]["score"], rows[0]["score"])

    def test_behavior_evidence_is_weak_and_test_only(self):
        rows = self.rank("def calculate_total(x): return x + 1",
                         "def calculate_total(x): return x + 2", {
            "tests/test_total.py": "from pkg.engine import calculate_total\nassert calculate_total(1) == 2",
            "app.py": "from pkg.engine import calculate_total\nprint(calculate_total(1))",
        })
        self.assertEqual([x["path"] for x in rows], ["tests/test_total.py"])
        self.assertLessEqual(rows[0]["score"], .43)

    def test_ubiquitous_unlinked_names_do_not_predict(self):
        files = {f"p{i}.js": "legacyLookup(1);" for i in range(20)}
        self.assertEqual(self.rank("function legacyLookup() {}",
                                   "function newLookup() {}", files, path="api.js"), [])

    def test_limits_and_determinism(self):
        files = {f"{i:02}.py": "from pkg.engine import legacy_load"
                 for i in range(30)}
        outputs = self.rank("def legacy_load(): pass",
                            "def new_load(): pass", files)
        self.assertEqual(len(outputs), 10)
        self.assertEqual([r["path"] for r in outputs], sorted(files)[:10])
        self.assertEqual(outputs, self.rank("def legacy_load(): pass",
                                           "def new_load(): pass",
                                           dict(reversed(list(files.items())))))
