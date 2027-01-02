"""Imports and names of Python modules. Nothing here needs Git."""
from pathlib import Path
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pyimports


def needed(text):
    """Modules that the code cannot do without."""
    return [ref.module for ref in pyimports.parse("test_a.py", text).refs if not ref.optional]


class OwnSubmoduleTests(unittest.TestCase):
    """`from package import x` in the __init__.py of a package does not define a submodule x."""

    def check(self, cases):
        for path, text, known, expected in cases:
            with self.subTest(path=path, text=text, known=known):
                exists = (known.__contains__,) if known else ()
                found = pyimports.module(path, *pyimports.syntax(text), *exists)
                self.assertEqual(sorted(found.names), expected)

    def test_installed_package_of_the_same_name(self):
        self.check([
            ("app/redis/__init__.py", "from redis import Redis", (), ["Redis"]),
            ("app/redis/__init__.py", "from redis import Redis", ("app/__init__", "app/redis/keys"), ["Redis"]),
            ("app/redis/__init__.py", "from redis import client", ("app/__init__", "app/redis/client"), ["client"]),
            ("app/db/redis/__init__.py", "from redis import Redis, client as c", (), ["Redis", "c"]),
            ("src/app/redis/__init__.py", "from redis import Redis", (), ["Redis"]),
            ("src/redis/__init__.py", "from redis import Redis", ("src/__init__",), ["Redis"]),
            ("app/redis/asyncio/__init__.py", "from redis.asyncio import Redis", (), ["Redis"])])

    def test_top_level_package(self):
        self.check([
            ("bot/__init__.py", "from bot import stats", (), []), ("src/bot/__init__.py", "from bot import stats", (), []),
            ("lib/bot/__init__.py", "from bot import stats", ("lib/bot/stats",), []),
            ("bot/__init__.py", "from bot import stats as s, trades", ("__init__", "bot/trades"), ["s"]),
            ("app/redis/__init__.py", "from app.redis import client", ("app/__init__",), []),
            ("src/app/redis/__init__.py", "from app.redis import client", (), [])])

    def test_top_level_package_below_another_folder(self):
        self.check([
            ("backend/app/__init__.py", "from app import routes, VERSION", ("backend/app/routes",), ["VERSION"]),
            ("backend/app/redis/__init__.py", "from app.redis import client", ("backend/app/redis/client",), []),
            ("backend/app/__init__.py", "from app import routes", ("backend/__init__", "backend/app/routes"), ["routes"])])

    def test_self_reexport_with_same_name(self):
        self.check([
            ("pkg/sub/__init__.py", "from . import helper as helper", (), []),
            ("pkg/sub/__init__.py", "from pkg.sub import helper as helper", (), []),
            ("pkg/sub/__init__.py", "from .. import helper as helper", (), ["helper"]),
            ("pkg/sub/__init__.py", "from . import helper as other", (), ["other"]),
            ("pkg/sub/__init__.py", "from . import helper as helper, helper as other", (), ["other"]),
            ("pkg/sub/__init__.py", "helper = 1\nfrom . import helper as helper", (), ["helper"]),
            ("backend/pkg/__init__.py", "from pkg import helper as helper", ("backend/__init__",), ["helper"])])

    def test_self_reexport_names_are_distinct_from_definitions(self):
        found = pyimports.parse("pkg/__init__.py", "from . import helper as helper, helper as other")
        self.assertEqual(found.names, frozenset({"other"}))
        self.assertEqual(found.own_aliases, frozenset({"helper"}))
        parent = pyimports.parse("pkg/sub/__init__.py", "from .. import helper as helper")
        self.assertEqual(parent.names, frozenset({"helper"}))
        self.assertFalse(parent.own_aliases)

    def test_other_imports(self):
        self.check([
            ("app/redis/__init__.py", "from . import client", (), []),
            ("app/__init__.py", "from .redis import client", (), ["client"]),
            ("app/redis/__init__.py", "from .. import client", (), ["client"]),
            ("bot.py", "from bot import stats", (), ["stats"]),
            ("bot/__init__.py", "from robot import stats", (), ["stats"]), ("bot/__init__.py", "import bot.stats", (), ["bot"]),
            ("bot/__init__.py", "from tools.bot import stats", (), ["stats"])])


class SuppliedModuleTests(unittest.TestCase):
    """Code that puts a module into sys.modules does not need its file."""

    def test_reading_or_removing_supplies_nothing(self):
        for code in ("sys.modules.pop('a.b', None)", "sys.modules.get('a.b')", "monkeypatch.delitem(sys.modules, 'a.b')",
                     "del sys.modules['a.b']", "sys.modules['a.b'].c = 1", "assert 'a.b' not in sys.modules",
                     "monkeypatch.delitem('sys.modules', 'a.b', raising=False)", "reload(sys.modules['a.b'])",
                     "patch.object(sys.modules['a.b'], 'c')", "print(sys.modules, 'a.b')", "sys.modules.__delitem__('a.b')"):
            with self.subTest(code=code):
                self.assertEqual(needed(code + "\nimport a.b\n"), ["a.b"])
                self.assertEqual(needed(code + "\nfrom a import b\n"), ["a"])

    def test_what_supplies_a_module(self):
        for code in ("sys.modules['a.b'] = c", "sys.modules['a.b'] = sys.modules['d'] = c", "sys.modules['a.b'], d = c",
                     "sys.modules.setdefault('a.b', c)", "sys.modules.update({'a.b': c})", "sys.modules.__setitem__('a.b', c)",
                     "monkeypatch.setitem(sys.modules, 'a.b', c)", "patch.dict(sys.modules, {'a.b': c}).start()",
                     "mock.patch.dict('sys.modules', {name: c for name in ('x', 'a.b')})",
                     "mocker.patch.dict('sys.modules', {**d, 'a.b': None})", "sys.modules.pop('a.b')\nsys.modules['a.b'] = c"):
            with self.subTest(code=code):
                self.assertEqual(needed(code + "\nimport a.b\n"), [])
                self.assertEqual(needed(code + "\nfrom a import b\n"), [])
                self.assertEqual(needed(code + "\nfrom a import e\nfrom b import a\n"), ["a", "b"])

    def test_module_supplied_by_keyword(self):
        for code in ("patch.dict('sys.modules', stub=c)", "sys.modules.update(stub=c)", "patch.dict(sys.modules, **d, stub=c)"):
            with self.subTest(code=code):
                self.assertEqual(needed(code + "\nimport stub\nimport other\n"), ["other"])
                self.assertEqual(pyimports._stubbed(pyimports.syntax(code)[1]) - {"sys.modules"}, {"stub"})

    def test_decorator_and_block(self):
        text = "@patch.dict('sys.modules', {'a.b': c})\ndef test():\n    import a.b\n"
        self.assertEqual(needed(text), [])
        text = "with patch.dict('sys.modules', {'a.b': c}):\n    from a import b, d\n    import e\n"
        self.assertEqual(needed(text), ["e"])


class GuardTests(unittest.TestCase):
    """Imports that the code around them may do without."""

    def test_absolute_availability_does_not_spare_relative_imports(self):
        for supply in ("find_spec('leaf')", "importorskip('leaf')",
                       "sys.modules['leaf'] = provided"):
            with self.subTest(supply=supply):
                text = supply + "\nimport leaf\nfrom .leaf import VALUE\n__import__('leaf', globals(), level=2)\n"
                refs = pyimports.parse("shop/sub/cart.py", text).refs
                self.assertEqual([(ref.level, ref.optional) for ref in refs], [(0, True), (1, False), (2, False)])
        text = "find_spec('leaf.child')\nfrom leaf import child\nfrom .leaf import child\n"
        refs = pyimports.parse("shop/cart.py", text).refs
        self.assertEqual([(ref.level, ref.optional) for ref in refs], [(0, True), (1, False)])

    def test_relative_scoped_guards_still_spare_imports(self):
        for guard in ("if find_spec('.leaf', __package__):\n    from .leaf import VALUE\n",
                      "if find_spec('shop.leaf'):\n    __import__('leaf', globals(), level=1)\n",
                      "try:\n    __import__('leaf', globals(), level=1)\nexcept ImportError:\n    pass\n"):
            with self.subTest(guard=guard):
                refs = pyimports.parse("shop/cart.py", "find_spec('leaf')\n" + guard).refs
                self.assertEqual([(ref.level, ref.optional) for ref in refs], [(1, True)])

    def test_nested_blocks(self):
        for text, expected in (
                ("try:\n try:\n  import a\n except ValueError:\n  pass\nexcept ImportError:\n import b\n", ["b"]),
                ("try:\n try:\n  import a\n except ImportError:\n  import b\nexcept ValueError:\n import c\nimport d\n",
                 ["b", "c", "d"]),
                ("try:\n try:\n  import a\n except ImportError:\n  import b\nexcept ImportError:\n import c\n", ["c"]),
                ("with suppress(ImportError):\n with suppress(ImportError):\n  import a\n import b\nimport c\n", ["c"]),
                ("with suppress(ImportError):\n try:\n  import a\n finally:\n  import b\nimport c\n", ["c"]),
                ("with open(a) as b:\n with suppress(ImportError):\n  import c\n import d\n", ["d"])):
            with self.subTest(text=text):
                self.assertEqual(needed(text), expected)

    def test_nested_questions(self):
        for text, expected in (
                ("if exists(p):\n if b:\n  import a\n else:\n  import c\nimport d\n", ["d"]),
                ("if b:\n if exists(p):\n  import a\n import c\n", ["c"]),
                ("found = find_spec('x')\nknown = found\nif known:\n import a\nif b:\n import c\n", ["c"]),
                ("exists(p)\nx = import_module('a') if b else import_module('c')\n", ["a", "c"]),
                ("x = import_module('a') if (1 if exists(p) else 2) else 3\n", []),
                ("x = 1 if (import_module('a') if b else 2) else (import_module('c') if exists(p) else 3)\n", ["a"]),
                ("x = 1 if (2 if b else (import_module('a') if c else 3)) else exists(p)\n", ["a"])):
            with self.subTest(text=text):
                self.assertEqual(needed(text), expected)

    def test_attributes(self):
        def read(text):
            return sorted((ref.module, ref.names, ref.optional) for ref in pyimports.parse("a.py", text).refs if ref.attribute)

        self.assertEqual(read("import a.b\na.b.c.d\n"), [("a.b", ("c",), False)])
        self.assertEqual(read("from a import b\nb.c\nif hasattr(b, 'd'):\n b.d\n"),
                         [("a.b", ("c",), False), ("a.b", ("d",), True)])
        self.assertEqual(read("import a\ntry:\n try:\n  a.b\n except ValueError:\n  a.c\nexcept AttributeError:\n a.d\n"),
                         [("a", ("b",), True), ("a", ("c",), True), ("a", ("d",), False)])


class CostTests(unittest.TestCase):
    """Text that is made to be slow."""
    MANY = "[" + "b, " * 30_000 + "]"

    def finishes(self, text, path="a.py"):
        found = pyimports.syntax(text)
        started = time.process_time()
        module = pyimports.module(path, *found)
        self.assertLess(time.process_time() - started, 1)
        return module

    def test_deep_nesting(self):
        for opening, closing in (("try:", "except ImportError: pass"), ("with suppress(ImportError):", ""), ("if exists(p):", ""),
                                 ("if a:", "")):
            with self.subTest(opening=opening):
                deep = range(95)
                text = "".join(" " * i + opening + "\n" for i in deep) + " " * 95 + f"import a; exists({self.MANY})\n"
                text += "".join(" " * i + closing + "\n" for i in reversed(deep)) if closing else ""
                self.assertEqual(self.finishes(text).refs[0].optional, opening != "if a:")
        for opening, closing in (("(1 if ", " else 2)"), ("sys.modules.update(", ")"), ("hasattr(a, ", ")")):
            with self.subTest(opening=opening):
                self.finishes("import a\nexists(p)\nx = " + opening * 90 + self.MANY + closing * 90)

    def test_long_names(self):
        self.finishes("import a\n" + ("a" + ".b" * 6000 + "\n") * 3)
        self.finishes("import a\n" + "a.b.c.d = " * 2000 + "a" + ".b" * 6000)
        self.finishes("from " + ".".join("a" * 50_000) + " import " + ", ".join(["b"] * 20_000), "a/__init__.py")
        self.finishes("sys.modules['c'] = d\nfrom " + "a" * 400_000 + " import " + ", ".join(["b"] * 50_000))

    def test_name_that_no_file_can_have(self):
        for length, expected in ((200, 2), (5000, 0)):
            self.assertEqual(len(self.finishes("from " + "a" * length + " import b\nb.c\n").refs), expected)


class RelativeImportTests(unittest.TestCase):
    """A relative import can lead to a part of a namespace that another project of the repository holds."""
    COMMITTED = {"reports/pyproject.toml", "reports/src/borewold/reports/__init__.py", "reports/src/borewold/reports/charts/__init__.py",
                 "units/setup.py", "units/borewold/units/__init__.py", "units/borewold/units/pressure.py"}

    def stems(self, source, level, module, more=(), untracked=(), requires=lambda root: root.isspace()):
        committed = self.COMMITTED | set(more)
        known = committed | set(untracked)
        folders = {path[:i] for path in known for i, char in enumerate(path) if char == "/"}
        return pyimports.stems(source, level, module, known, folders.__contains__, committed, pyimports.projects(committed), requires=requires)

    def test_literal_builtin_relative_imports(self):
        for call, level in (
                ("__import__('totals')", 0), ("__import__('totals', level=0)", 0),
                ("__import__('totals', globals(), locals(), (), 2)", 2),
                ("__import__('totals', globals=globals(), level=1)", 1),
                ("__import__('totals', globals(), level=True)", 1),
                ("__import__(name='totals', globals=globals(), level=2)", 2)):
            with self.subTest(call=call):
                refs = pyimports.parse("shop/sub/cart.py", call).refs
                self.assertEqual(refs, [pyimports.Ref(1, level, "totals", (), False)])
        self.assertEqual(pyimports.parse("shop/sub/cart.py", "__import__(name='totals')").refs, [])
        self.assertEqual(pyimports.parse("shop/sub/cart.py", "__import__(name='totals', level=0)").refs, [])
        guarded = "try:\n    __import__('totals', globals(), level=2)\nexcept ImportError:\n    pass\n"
        self.assertEqual(pyimports.parse("shop/sub/cart.py", guarded).refs,
                         [pyimports.Ref(2, 2, "totals", (), True)])

    def test_explicit_absolute_level_with_keyword_spread(self):
        for call in ("__import__('totals', level=0, **{})",
                     "__import__('totals', level=0, **options)",
                     "__import__('totals', globals(), locals(), (), 0, **options)",
                     "__import__('totals', level=False, **options)"):
            with self.subTest(call=call):
                result = pyimports.parse("shop/cart.py", call)
                self.assertEqual((result.refs, result.dynamic), ([pyimports.Ref(1, 0, "totals", (), False)], 0))
        for call in ("__import__('totals', **options)",
                     "__import__('totals', globals(), level=1, **options)",
                     "__import__('totals', level=n, **options)",
                     "__import__('totals', level=0.0, **options)",
                     "__import__('totals', *args, level=0)"):
            with self.subTest(call=call):
                result = pyimports.parse("shop/cart.py", call)
                self.assertEqual((result.refs, result.dynamic), ([], 1))

    def test_unresolved_builtin_relative_imports(self):
        for call in (
                "__import__('totals', globals(), level=n)",
                "__import__('totals', {'__package__': 'outside'}, level=2)",
                "__import__('totals', globals(), **options)",
                "__import__('totals', *args)",
                "globals = factory\n__import__('totals', globals(), level=2)",
                "__package__ = 'another'\n__import__('totals', globals(), level=2)",
                "__import__('totals', globals(), level=-1)",
                "__import__('totals', globals(), level=1.0)",
                "__import__('', globals(), fromlist=('totals',), level=2)",
                "def __import__(*args): pass\n__import__('totals', globals(), level=2)"):
            with self.subTest(call=call):
                result = pyimports.parse("shop/sub/cart.py", call)
                self.assertEqual((result.refs, result.dynamic), ([], 1))

    def test_part_in_another_project(self):
        own, other = "reports/src/borewold/units/pressure", "units/borewold/units/pressure"
        self.assertEqual(self.stems("reports/src/borewold/reports/borehole.py", 2, "units.pressure"), [own, other])
        self.assertEqual(self.stems("reports/src/borewold/reports/charts/axis.py", 3, "units.pressure"), [own, other])
        self.assertEqual(self.stems("reports/src/borewold/tool.py", 1, "units.pressure"), [own, other])
        at_root = {"pyproject.toml", "src/borewold/plots/__init__.py"}
        self.assertEqual(self.stems("src/borewold/plots/axis.py", 2, "units", at_root), ["src/borewold/units", "units/borewold/units"])

    def test_import_that_stays_in_its_project(self):
        source = "reports/src/borewold/reports/borehole.py"
        for level, module, more in ((1, "units.pressure", ()), (2, "reports.charts", ()), (3, "units.pressure", ()), (2, "", ()),
                                    (2, "units.pressure", ["reports/src/borewold/__init__.py"])):
            with self.subTest(level=level, module=module, more=more):
                self.assertEqual(len(self.stems(source, level, module, more)), 1)
                self.assertEqual(len(self.stems(source, level, module, more, requires=lambda root: root.startswith("reports"))), 1)
        self.assertEqual(len(self.stems("scripts/borewold/reports/borehole.py", 2, "units.pressure")), 1)

    def test_folder_of_the_same_name_in_its_own_project(self):
        source, stale = "reports/src/borewold/reports/borehole.py", ["reports/src/borewold/units/old.py"]
        self.assertEqual(len(self.stems(source, 2, "units.pressure", (), stale)), 1)
        self.assertEqual(len(self.stems(source, 2, "units.pressure", (), stale, lambda root: root == "units")), 2)


if __name__ == "__main__":
    unittest.main()
