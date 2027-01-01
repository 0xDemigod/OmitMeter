"""Cases where identical module names do not identify the same dependency."""
import unittest
from terms import rank


class Resolution(unittest.TestCase):
    def direct(self,source,consumer,stmt):
        changes={source:("def quote_price(): return 42","def get_price(): return 42")}
        rows=rank(changes,{consumer:stmt+"\nquote_price()\n"},[])
        return any(row["score"]>=.90 for row in rows)

    def test_sibling_packages_do_not_share_relative_modules(self):
        self.assertFalse(self.direct('pkg/a/api.py','pkg/b/use.py','from .api import quote_price'))

    def test_absolute_import_is_not_relative(self):
        self.assertFalse(self.direct('pkg/api.py','pkg/b/use.py','from api import quote_price'))

    def test_level_two_import_is_resolved(self):
        self.assertTrue(self.direct('src/pkg/api.py','src/pkg/b/use.py','from ..api import quote_price'))

    def test_relative_package_init(self):
        self.assertTrue(self.direct('pkg/__init__.py','pkg/use.py','from . import quote_price'))

    def test_deleted_name_in_comment_is_not_an_export(self):
        result=rank({"pkg/api.py":("def quote_price(): pass", "# replaces quote_price\ndef get_price(): pass")},
                    {"pkg/use.py":"from .api import quote_price\nquote_price()"},[])
        self.assertTrue(any(row["score"]>=.90 for row in result))

    def test_moved_declarations_still_break_old_import_path(self):
        result=rank({"pkg/api.py":("def quote_price(): pass", ""),
                     "pkg/v2.py":("", "def quote_price(): pass")},
                     {"pkg/use.py":"from .api import quote_price\nquote_price()"},[])
        # A move is not a generic reason to warn; the original direct import is.
        self.assertTrue(any(row["score"]>=.90 for row in result))
