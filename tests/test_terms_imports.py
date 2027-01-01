"""Conservative source-only import and annotation checks."""
import unittest
from copy import deepcopy

import terms


class ImportTerms(unittest.TestCase):
    def setUp(self):
        self.changes = {
            "src/pkg/engine.py": ("class LegacyType: pass", "class CurrentType: pass")
        }

    def test_module_import_from_parent_and_aliases(self):
        files = {
            "a.py": "from pkg import engine\nvalue: 'engine.LegacyType'",
            "b.py": "from pkg import engine as eng\nvalue: list['eng.LegacyType']",
            "src/pkg/c.py": "from . import engine as eng\nvalue: 'eng.LegacyType | None'",
            "src/pkg/sub/d.py": "from .. import engine as eng\nvalue: eng.LegacyType",
            "e.py": "import pkg.engine as eng\ndef f() -> 'eng.LegacyType': pass",
        }
        rows = terms.rank(self.changes, files, [])
        self.assertEqual({row["path"] for row in rows}, set(files))
        self.assertTrue(all(row["score"] >= .9 for row in rows))

    def test_annotation_literals_and_metadata_are_not_type_refs(self):
        files = {
            "a.py": "import pkg.engine as eng\nfrom typing import Literal\nvalue: Literal['eng.LegacyType']",
            "b.py": "from pkg import engine as eng\nfrom typing import Annotated as A\nvalue: A[int, 'eng.LegacyType']",
            "c.py": "from pkg import engine as eng\nprint('eng.LegacyType')",
            "d.py": "from other import engine as eng\nvalue: 'eng.LegacyType'",
            "e.py": "from pkg import engine as eng\nvalue: 'typing.Literal[\"eng.LegacyType\"]'",
            "f.py": "from pkg import engine as eng\nvalue: \"unknown('eng.LegacyType')\"",
        }
        self.assertEqual(terms.rank(self.changes, files, []), [])

    def test_annotated_forward_ref_is_a_type(self):
        files = {
            "a.py": "from pkg import engine as eng\nfrom typing import Annotated as A\nvalue: A['eng.LegacyType', 'metadata']",
        }
        rows = terms.rank(self.changes, files, [])
        self.assertEqual([row["path"] for row in rows], ["a.py"])
        self.assertGreater(rows[0]["score"], .9)

    def test_shadowed_module_alias_is_not_strong_evidence(self):
        files = {
            "a.py": "from pkg import engine as eng\ndef f(eng): return eng.LegacyType()",
            "b.py": "import pkg.engine as eng\neng = other\nvalue: 'eng.LegacyType'",
            "c.py": "import pkg.engine as eng\nfrom unrelated import eng\nvalue: 'eng.LegacyType'",
        }
        self.assertFalse(any(row["score"] >= .9 for row in terms.rank(self.changes, files, [])))

    def test_signature_call_via_parent_module(self):
        changes = {
            "src/pkg/engine.py": ("def allocate(x): pass", "def allocate(x, y): pass")
        }
        files = {
            "a.py": "from pkg import engine as eng\neng.allocate(1)",
            "b.py": "from pkg import engine as eng\neng.allocate(1, 2)",
            "c.py": "from pkg import engine as eng\ndef f(eng): return eng.allocate(1)",
            "d.py": "from unrelated import engine as eng\neng.allocate(1)",
        }
        self.assertEqual([row["path"] for row in terms.rank(changes, files, [])], ["a.py"])

    def test_staged_local_forward_reference(self):
        changes = {
            "pkg/engine.py": (
                "class LegacyType:\n    def clone(self) -> 'LegacyType': pass",
                "class CurrentType:\n    def clone(self) -> 'LegacyType | None': pass",
            )
        }
        before = deepcopy(changes)
        rows = terms.staged_diagnostics(changes)
        self.assertEqual(changes, before)
        self.assertEqual([row["path"] for row in rows], ["pkg/engine.py"])
        self.assertEqual(rows[0]["source"], "pkg/engine.py")
        self.assertNotIn("LegacyType", rows[0]["detail"])
        self.assertEqual(terms.rank(changes, {}, []), [])
        changes["pkg/engine.py"] = (
            changes["pkg/engine.py"][0],
            "class CurrentType:\n    def clone(self) -> 'CurrentType | None': pass",
        )
        self.assertEqual(terms.staged_diagnostics(changes), [])

    def test_staged_updated_import_left_old_annotation_alias(self):
        old = "from pkg.engine import LegacyType as Alias\ndef f() -> 'Alias': pass"
        self.changes["consumer.py"] = (
            old, "from pkg.engine import CurrentType as Replacement\ndef f() -> 'Alias': pass",
        )
        rows = terms.staged_diagnostics(self.changes)
        self.assertEqual([row["path"] for row in rows], ["consumer.py"])
        self.assertEqual(rows[0]["source"], "src/pkg/engine.py")
        self.assertNotIn("Alias", rows[0]["detail"])
        for new in (
                "from pkg.engine import CurrentType as Alias\ndef f() -> 'Alias': pass",
                "from pkg.engine import CurrentType as Replacement\ndef f() -> 'Replacement': pass",
                "from unrelated import Alias\ndef f() -> 'Alias': pass"):
            self.changes["consumer.py"] = (old, new)
            self.assertEqual(terms.staged_diagnostics(self.changes), [])

    def test_staged_local_annotation_negative_controls(self):
        old = "class LegacyType: pass"
        for new in (
                "from typing import Literal\nclass CurrentType: pass\nlabel: Literal['LegacyType']",
                "from typing import Annotated\nclass CurrentType: pass\nlabel: Annotated[int, 'LegacyType']",
                "class CurrentType: pass\nmessage = 'LegacyType'",
                "from other import LegacyType\nclass CurrentType: pass\nlabel: 'LegacyType'",
                "class CurrentType: pass\ndef f(LegacyType):\n    x: 'LegacyType' = LegacyType"):
            self.assertEqual(terms.staged_diagnostics({"mod.py": (old, new)}), [])

    def test_staged_consumer_with_direct_broken_import(self):
        self.changes["consumer.py"] = (
            "from pkg.engine import LegacyType",
            "from pkg.engine import LegacyType\nvalue = 1",
        )
        rows = terms.staged_diagnostics(self.changes)
        self.assertEqual([row["path"] for row in rows], ["consumer.py"])
        self.assertEqual(terms.rank(self.changes, {}, []), [])

    def test_multiple_unaliased_imports_share_package_root(self):
        files = {
            "a.py": "import pkg.engine\nimport pkg.helpers\nx = pkg.engine.LegacyType()",
            "b.py": "import pkg.helpers\nimport pkg.engine\nx: 'pkg.engine.LegacyType'",
            "c.py": "import pkg.engine\nimport other.helpers as pkg\nx = pkg.engine.LegacyType()",
        }
        strong = [row["path"] for row in terms.rank(self.changes, files, [])
                  if row["score"] >= .9]
        self.assertEqual(strong, ["a.py", "b.py"])

    def test_attribute_store_is_neither_omission_nor_staged_conflict(self):
        old = "from pkg import engine\nengine.LegacyType = int"
        self.assertEqual(terms.rank(self.changes, {"consumer.py": old}, []), [])
        self.changes["consumer.py"] = (old, old + "\nengine.other = True")
        self.assertEqual(terms.staged_diagnostics(self.changes), [])

    def test_bindings_in_unrelated_scope_do_not_shadow_import(self):
        files = {
            "a.py": ("from pkg import engine as eng\ndef other(eng): return eng\n"
                     "x = eng.LegacyType()"),
            "b.py": ("from pkg import engine as eng\ndef other(eng): return eng\n"
                     "def f() -> 'eng.LegacyType': pass"),
            "c.py": ("from pkg import engine as eng\ndef outer():\n"
                     "    def other(eng): return eng\n    return eng.LegacyType()"),
            "d.py": ("from pkg import engine as eng\ndef other(eng):\n"
                     "    x: 'eng.LegacyType'\n    return eng"),
            "e.py": ("def unrelated():\n    from unrelated import engine as eng\n"
                     "    return eng\nfrom pkg import engine as eng\nx: 'eng.LegacyType'"),
            "f.py": ("def unrelated():\n    from pkg import engine as eng\n"
                     "    return eng\nfrom unrelated import engine as eng\nx: 'eng.LegacyType'"),
        }
        strong = [row["path"] for row in terms.rank(self.changes, files, [])
                  if row["score"] >= .9]
        self.assertEqual(strong, ["a.py", "b.py", "c.py", "e.py"])

    def test_local_imports_and_rebinding_stay_scoped(self):
        files = {
            "a.py": ("from unrelated import engine as eng\ndef f():\n"
                     "    from pkg import engine as eng\n    return eng.LegacyType()"),
            "b.py": ("from pkg import engine as eng\ndef f():\n"
                     "    from unrelated import engine as eng\n    return eng.LegacyType()"),
            "c.py": ("from pkg import engine as eng\ndef f():\n"
                     "    eng = other\n    return eng.LegacyType()"),
            "d.py": ("from pkg import engine as eng\ndef f():\n"
                     "    return [eng.LegacyType() for eng in items]"),
            "e.py": ("from pkg import engine as eng\ndef f():\n"
                     "    return (lambda eng: eng.LegacyType())(other)"),
            "f.py": ("def f():\n    from pkg import engine as eng\n"
                     "    x: 'eng.LegacyType'\n    return x"),
        }
        strong = [row["path"] for row in terms.rank(self.changes, files, [])
                  if row["score"] >= .9]
        self.assertEqual(strong, ["a.py", "f.py"])

    def test_staged_unrelated_parameter_does_not_hide_stale_annotation(self):
        self.changes["consumer.py"] = (
            "from pkg import engine as eng\nx: 'eng.LegacyType'",
            ("from pkg import engine as eng\ndef other(eng): return eng\n"
             "x: 'eng.LegacyType'"),
        )
        self.assertEqual([r["path"] for r in terms.staged_diagnostics(self.changes)],
                         ["consumer.py"])

    def test_staged_removed_alias_not_shadowed_by_unrelated_parameter(self):
        self.changes["consumer.py"] = (
            "from pkg.engine import LegacyType as Alias\nx: 'Alias'",
            ("from pkg.engine import CurrentType\ndef other(Alias): return Alias\n"
             "x: 'Alias'"),
        )
        self.assertEqual([r["path"] for r in terms.staged_diagnostics(self.changes)],
                         ["consumer.py"])

    def test_staged_source_self_ref_not_shadowed_by_other_parameter(self):
        self.changes["src/pkg/engine.py"] = (
            "class LegacyType: pass\nx: 'LegacyType'",
            ("class CurrentType: pass\ndef other(LegacyType): return LegacyType\n"
             "x: 'LegacyType'"),
        )
        self.assertEqual([r["path"] for r in terms.staged_diagnostics(self.changes)],
                         ["src/pkg/engine.py"])
