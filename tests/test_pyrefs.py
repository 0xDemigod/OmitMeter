from pathlib import Path
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import needs
import pyimports
import pyrefs


COMMON = "import os, sys; from importlib import import_module, resources; from pathlib import Path\n"
ANCHOR = "HERE = Path(__file__).parent\n"


def collect(source, path="stock/db.py"):
    return pyrefs.collect(path, source, *pyimports.syntax(source))


class PyrefsTests(unittest.TestCase):
    maxDiff = None

    def reads(self, source, path="stock/db.py"):
        """{path: optional} for the files that code reads or starts."""
        return {file.paths[0]: file.optional for file in collect(COMMON + source, path).files}

    def modules(self, source, path="stock/db.py"):
        return ["." * ref.level + ref.module for ref in collect(COMMON + source, path).refs]

    def dotted(self, source, path="entry.py"):
        """(line, name) for the names that are certain and not optional."""
        return [(name.line, name.name) for name in collect(source, path).dotted if name.certain and not name.optional]

    def labels(self, source):
        return [name.text for name in collect(source).dotted if not name.certain]


class PlaceTests(PyrefsTests):
    """Paths that start at the file itself."""

    def place(self, expression, before=""):
        return list(self.reads(f"{before}\nopen({expression})\n", "src/stock/db.py"))

    def test_places_beside_the_file(self):
        for expression in (
                "os.path.join(os.path.dirname(__file__), 'a.sql')",
                "os.path.join(os.path.dirname(os.path.abspath(__file__)), 'a.sql')",
                "os.path.join(os.path.split(os.path.realpath(__file__))[0], 'a.sql')",
                "os.path.dirname(__file__) + '/a.sql'",
                "os.path.dirname(__file__) + os.sep + 'a.sql'",
                "f'{os.path.dirname(__file__)}/a.sql'",
                "'%s/a.sql' % os.path.dirname(__file__)",
                "'%s/%s' % (os.path.dirname(__file__), 'a.sql')",
                "'{}/a.sql'.format(os.path.dirname(__file__))",
                "'{0}/{name}'.format(os.path.dirname(__file__), name='a.sql')",
                "'/'.join([os.path.dirname(__file__), 'a.sql'])",
                "__file__ + '/../a.sql'",
                "os.path.normpath(os.path.join(__file__, os.pardir, 'a.sql'))",
                "Path(__file__).parent / 'a.sql'",
                "Path(__file__).resolve().parent / 'a.sql'",
                "Path(__file__).absolute().parent.joinpath('a.sql')",
                "Path(__file__).parents[0] / 'a.sql'",
                "Path(__file__).parents[1] / 'stock' / 'a.sql'",
                "Path(__file__).parent.parent / 'stock/a.sql'",
                "Path(__file__).with_name('a.sql')",
                "Path(__file__).with_name('a.txt').with_suffix('.sql')",
                "Path(os.path.dirname(__file__), 'a.sql')",
                "str(Path(__file__).parent / 'a.sql')",
                "os.fspath(Path(__file__).parent) + '/a.sql'",
                "Path(__file__).parent / '..' / 'stock' / 'a.sql'",
                "resources.files(__package__) / 'a.sql'",
                "resources.files('stock').joinpath('a.sql')",
                "Path(__file__).parent.joinpath(*['a.sql'])",
                "os.environ.get('DATA', Path(__file__).parent / 'a.sql')",
                "os.path.join(getattr(sys, '_MEIPASS', os.path.dirname(__file__)), 'a.sql')",
                "(Path(__file__).parent / 'A.SQL'.lower())"):
            with self.subTest(expression=expression):
                self.assertEqual(self.place(expression), ["src/stock/a.sql"])

    def test_places_elsewhere_in_the_repository(self):
        for expression, path in (
                ("Path(__file__).parents[2] / 'a.sql'", "a.sql"),
                ("os.path.join(os.path.dirname(__file__), '..', '..', 'data', 'a.sql')", "data/a.sql"),
                ("resources.files('stock.data') / 'a.sql'", "src/stock/data/a.sql"),
                ("os.path.splitext(__file__)[0] + '.sql'", "src/stock/db.sql"),
                ("Path(__file__).with_suffix('.sql')", "src/stock/db.sql")):
            with self.subTest(expression=expression):
                self.assertEqual(self.place(expression), [path])

    def test_places_that_are_not_known(self):
        for expression in (
                "'a.sql'", "Path('a.sql')", "Path.cwd() / 'a.sql'", "os.path.abspath('a.sql')", "'/etc/a.sql'",
                "Path(__file__).parents[3] / 'a.sql'",  # outside the repository
                "os.path.join(os.path.dirname(__file__), '/etc/a.sql')",
                "Path(__file__).parent / name", "Path(__file__).parent / name / 'a.sql'",
                "Path(__file__).parent / sys.argv[1]", "Path(__file__).parents[depth] / 'a.sql'",
                "os.path.join(here(), 'a.sql')", "Path(tmp).parent / 'a.sql'", "Path(home, 'x').parent / 'a.sql'",
                "resources.files('other') / 'a.sql'", "f'{os.path.dirname(__file__):>40}/a.sql'",
                "'%-9s/a.sql' % os.path.dirname(__file__)", "Path(__file__).parent / str({'a': 1})",
                "Path(__file__)", "__file__"):
            with self.subTest(expression=expression):
                self.assertEqual(self.place(expression), [])

    def test_names(self):
        for before, expression in (
                (ANCHOR, "HERE / 'a.sql'"),
                (ANCHOR + "DATA = HERE / 'a.sql'\n", "DATA"),
                ("HERE: Path = Path(__file__).parent\n", "HERE / 'a.sql'"),
                ("HERE, NAME = Path(__file__).parent, 'a.sql'\n", "HERE / NAME"),
                ("HERE = BASE = Path(__file__).parent\n", "BASE / 'a.sql'"),
                (ANCHOR + "def path(name): return HERE / name\n", "path('a.sql')"),
                (ANCHOR + "def path(*names): return os.path.join(HERE, *names)\n", "path('..', 'stock', 'a.sql')"),
                (ANCHOR + "path = lambda name: HERE / name\n", "HERE / 'a.sql'"),
                ("with resources.as_file(resources.files('stock') / 'a.sql') as found: pass\n", "found"),
                ("with resources.path('stock', 'a.sql') as found: pass\n", "found"),
                ("if (found := Path(__file__).parent / 'a.sql'): pass\n", "found"),
                ("import os.path as p\n", "p.join(p.dirname(__file__), 'a.sql')"),
                ("from os.path import dirname as d, join\n", "join(d(__file__), 'a.sql')"),
                ("import pathlib\n", "pathlib.Path(__file__).parent / 'a.sql'")):
            with self.subTest(before=before, expression=expression):
                self.assertEqual(self.place(expression, before), ["src/stock/a.sql"])

    def test_names_that_do_not_settle_a_place(self):
        for before, expression in (
                (ANCHOR + "HERE = Path('/srv')\n", "HERE / 'a.sql'"),
                (ANCHOR + "if x: HERE = Path('/srv')\n", "HERE / 'a.sql'"),
                (ANCHOR + "HERE /= x\n", "HERE / 'a.sql'"),
                (ANCHOR + "for HERE in x: pass\n", "HERE / 'a.sql'"),
                (ANCHOR + "class A: DATA = HERE / 'a.sql'\n", "DATA"),
                ("HERE = HERE / 'a'\n", "HERE"),
                ("A = B\nB = A\n", "A"),
                ("def here(): return here()\n", "here()"),
                ("def here():\n    if x: return Path('/')\n    return Path(__file__).parent\n", "here() / 'a.sql'")):
            with self.subTest(before=before, expression=expression):
                self.assertEqual(self.place(expression, before), [])

    def test_name_that_a_function_changes(self):
        for source in ("def use(path):\n    global DATA\n    DATA = path",
                       "def use():\n    global DATA\n    for DATA in (1, 2): pass"):
            self.assertEqual(self.place("DATA", f"{ANCHOR}DATA = HERE / 'a.sql'\n{source}"), [], source)
        source = "def walk():\n    DATA = []\n    def step(name):\n        nonlocal DATA\n        DATA = [*DATA, name]"
        self.assertEqual(self.place("DATA", f"{ANCHOR}DATA = HERE / 'a.sql'\n{source}"), ["src/stock/a.sql"])
        source = "def use():\n    global DATA\n    print(DATA)"
        self.assertEqual(self.place("DATA", f"{ANCHOR}DATA = HERE / 'a.sql'\n{source}"), ["src/stock/a.sql"])

    def test_names_belong_to_their_scope(self):
        source = (ANCHOR + "def one():\n    path = HERE / 'one.sql'\n    return path.read_text()\n"
                  "def two():\n    path = HERE / 'two.sql'\n    return path.read_text()\n"
                  "def three(path):\n    return path.read_text()\n"
                  "class Four:\n    path = HERE / 'four.sql'\n    def read(self): return path.read_text()\n")
        self.assertEqual(self.reads(source), {"stock/one.sql": False, "stock/two.sql": False})

    def test_attributes(self):
        data = "class A:\n    DATA = HERE / 'a.sql'\n"
        for source in (
                data + "    def read(self): return self.DATA.read_text()\n",
                data + "    @classmethod\n    def read(cls): return open(cls.DATA)\n",
                data + "open(A.DATA)\n",
                "class A:\n    def setUp(self): self.here = HERE\n"
                "    def read(self): return open(self.here / 'a.sql')\n",
                "class A:\n    def __init__(self, path=HERE / 'a.sql'): self.path = path\n"
                "    def read(self): return self.path.read_text()\n",
                "class A:\n    def path(self, name): return HERE / name\n"
                "    def read(self): return open(self.path('a.sql'))\n",
                "class A:\n    @staticmethod\n    def path(name): return HERE / name\nopen(A.path('a.sql'))\n"):
            with self.subTest(source=source):
                self.assertEqual(self.reads(ANCHOR + source), {"stock/a.sql": False})

    def test_attributes_that_do_not_settle_a_place(self):
        data = "class A:\n    DATA = HERE / 'a.sql'\n"
        for source in (
                data + "    def read(self): return other.DATA.read_text()\n",
                data + "    def read(self): return self.DATA.read_text()\na.DATA = x\n",
                data + "class B:\n    DATA = HERE / 'b.sql'\n    def read(self): return self.DATA.read_text()\n",
                "class A:\n    def set(self, path): self.data = HERE / 'a.sql'; self.data = path\n"
                "    def read(self): return self.data.read_text()\n"):
            with self.subTest(source=source):
                self.assertEqual(self.reads(ANCHOR + source), {})


class ImportTests(PyrefsTests):
    def test_names_from_a_collection(self):
        names = "NAMES = ('csv', 'yaml')\n"
        table = "TABLE = {'c': 'plugins.csv', 'y': 'plugins.yaml'}\n"
        for source in (
                names + "for n in NAMES: import_module('plugins.' + n)\n",
                names + "found = [import_module(f'plugins.{n}') for n in NAMES]\n",
                names + "found = {n: import_module('plugins.%s' % n) for n in sorted(NAMES)}\n",
                names + "for i, n in enumerate(list(NAMES)): import_module('plugins.{}'.format(n))\n",
                names + "def load(n): return import_module('.'.join(['plugins', n]))\nfor n in NAMES: load(n)\n",
                names + "class Loader:\n    def load(self, n): return import_module(f'plugins.{n}')\n"
                        "    def all(self): return [self.load(name) for name in NAMES]\n",
                names + "PATHS = [f'plugins.{n}' for n in NAMES]\nfor p in PATHS: import_module(p)\n",
                "for n in 'csv yaml'.split(): import_module('plugins.' + n)\n",
                "for n in {'csv': 1, 'yaml': 2}: import_module('plugins.' + n)\n",
                "for n, ext in (('csv', '.csv'), ('yaml', '.yml')): import_module('plugins.' + n)\n",
                "for n, (ext, kind) in {'csv': ('a', 1), 'yaml': ('b', 2)}.items(): import_module('plugins.' + n)\n",
                "import_module('plugins.csv' if x else 'plugins.yaml')\n",
                table + "for name in TABLE.values(): import_module(name)\n",
                table + "for key in TABLE: import_module(TABLE[key])\n",
                table + "def load(key): return import_module(TABLE[key])\n",
                table + "def load(key): return __import__(TABLE.get(key))\n",
                "TABLE = {'c': ('plugins.csv', 'Csv'), 'y': ('plugins.yaml', 'Yaml')}\n"
                "def load(key):\n    module, name = TABLE[key]\n    return getattr(import_module(module), name)\n"):
            with self.subTest(source=source):
                self.assertEqual(self.modules(source), ["plugins.csv", "plugins.yaml"])

    def test_constant_key(self):
        source = "TABLE = {'c': 'plugins.csv', 'y': 'plugins.yaml'}\nimport_module(TABLE['y'])\n"
        self.assertEqual(self.modules(source), ["plugins.yaml"])

    def test_line_is_the_line_of_the_call(self):
        found = collect("from importlib import import_module\nNAMES = (\n    'a',\n    'b',\n)\n\n\ndef load():\n"
                        "    return [import_module('p.' + name) for name in NAMES]\n")
        self.assertEqual(found.refs, (pyimports.Ref(9, 0, "p.a", (), False), pyimports.Ref(9, 0, "p.b", (), False)))
        self.assertEqual((found.patterns, found.dynamic), ((), 0))

    def test_relative_names(self):
        for path, call, module in (
                ("a/b.py", "import_module('.' + n, __package__)", ".x"),
                ("a/b.py", "import_module('..' + n, package=__package__)", "..x"),
                ("a/__init__.py", "import_module('.' + n, __name__)", ".x"),
                ("a/__init__.py", "import_module(f'{__name__}.{n}')", ".x"),
                ("a/b.py", "import_module(f'{__package__}.{n}')", ".x"),
                ("a/b.py", "import_module('.' + n, 'a.c')", "a.c.x"),
                ("a/b.py", "import_module('..' + n, 'a.c')", "a.x")):
            with self.subTest(path=path, call=call):
                self.assertEqual(self.modules(f"n = 'x'\n{call}\n", path), [module])

    def test_literal_builtin_relative_imports(self):
        for call in (
                "__import__('totals', globals(), locals(), (), 2)",
                "__import__(name='totals', globals=globals(), level=1)",
                "__import__('totals', level=0)"):
            with self.subTest(call=call):
                found = collect(call, "shop/sub/cart.py")
                self.assertEqual((found.refs, found.patterns, found.dynamic), ((), (), 0))

        found = collect("__import__(name='totals')", "shop/sub/cart.py")
        self.assertEqual((found.refs, found.dynamic), ((pyimports.Ref(1, 0, "totals", (), False),), 0))
        found = collect("__import__(name='totals', level=0)", "shop/sub/cart.py")
        self.assertEqual((found.refs, found.dynamic), ((), 1))

    def test_explicit_absolute_level_with_keyword_spread(self):
        for call in ("__import__('totals', level=0, **{})",
                     "__import__('totals', level=0, **options)",
                     "__import__('totals', globals(), locals(), (), 0, **options)",
                     "__import__('totals', level=False, **options)"):
            with self.subTest(call=call):
                found = collect(call, "shop/cart.py")
                self.assertEqual((found.refs, found.patterns, found.dynamic), ((), (), 0))
        for call in ("__import__('totals', **options)",
                     "__import__('totals', globals(), level=1, **options)",
                     "__import__('totals', level=n, **options)",
                     "__import__('totals', level=0.0, **options)",
                     "__import__('totals', *args, level=0)"):
            with self.subTest(call=call):
                found = collect(call, "shop/cart.py")
                self.assertEqual((found.refs, found.patterns, found.dynamic), ((), (), 1))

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
                found = collect(call, "shop/sub/cart.py")
                self.assertEqual((found.refs, found.patterns, found.dynamic), ((), (), 1))

    def test_names_that_are_not_known(self):
        for call in ("import_module('.x')", "import_module('.x', __name__)", "import_module('.x', package)",
                     "import_module('...x', 'a.b')", "__import__(n, globals(), locals(), [], 1)",
                     "__import__(n, level=1)", "import_module(n + '-y')", "import_module(unknown)", "import_module()"):
            with self.subTest(call=call):
                found = collect(f"from importlib import import_module\nn = 'x'\n{call}\n", "a/b.py")
                self.assertEqual((found.refs, found.patterns, found.dynamic), ((), (), 1))

    def test_names_that_are_known_in_part(self):
        for path, name, expected in (
                ("app.py", "'plugins.' + n", ("plugins/*", "plugins.*")),
                ("app.py", "f'plugins.{n}.main'", ("plugins/*/main", "plugins.*.main")),
                ("app.py", "f'plugins.{n}{m}'", ("plugins/*", "plugins.*")),
                ("app.py", "'plugins.load_' + n", ("plugins/load_*", "plugins.load_*")),
                ("src/app/main.py", "'app.plugins.' + n", ("src/app/plugins/*", "app.plugins.*")),
                ("app/main.py", "'.' + n, __package__", ("app/*", ".*")),
                ("app/sub/main.py", "'..' + n, __package__", ("app/*", "..*"))):
            with self.subTest(path=path, name=name):
                found = collect(f"from importlib import import_module\ndef f(n, m):\n    import_module({name})\n", path)
                self.assertEqual((found.refs, found.patterns, found.dynamic), ((), (needs.Pattern(3, *expected),), 1))
        for name in ("n + '.main'", "'plugins' + n", "n", "'a b.' + n"):
            with self.subTest(name=name):
                found = collect(f"from importlib import import_module\ndef f(n):\n    import_module({name})\n")
                self.assertEqual((found.refs, found.patterns, found.dynamic), ((), (), 1))

    def test_imports_that_may_fail_or_not_happen(self):
        for source in (
                "for n in ('a', 'b'):\n    try: import_module('p.' + n)\n    except ImportError: pass\n",
                "for n in ('a', 'b'):\n    if n in wanted: import_module('p.' + n)\n",
                "for n in ('a', 'b'):\n    if n not in wanted: continue\n    import_module('p.' + n)\n",
                "for n, on in (('a', 1), ('b', 0)):\n    if on: import_module('p.' + n)\n",
                "found = [import_module('p.' + n) for n in ('a', 'b') if n in wanted]\n",
                "found = [import_module('p.' + n) if n in wanted else None for n in ('a', 'b')]\n",
                "def load(n): return import_module('p.' + n)\nfor n in ('a', 'b'):\n    if n in wanted: load(n)\n",
                "def load(n): return import_module('p.' + n)\ntry: load('a'); load('b')\nexcept ImportError: pass\n",
                "from importlib.util import find_spec\nfor n in ('a', 'b'):\n    m = 'p.' + n\n"
                "    found = find_spec(m)\n    import_module(m)\n"):
            with self.subTest(source=source):
                refs = collect(COMMON + source).refs
                self.assertEqual([(ref.module, ref.optional) for ref in refs], [("p.a", True), ("p.b", True)])

    def test_condition_on_something_else(self):
        refs = collect(COMMON + "if debug:\n    for n in ('a', 'b'):\n        if verbose: print(n)\n"
                                "        import_module('p.' + n)\n").refs
        self.assertEqual([ref.optional for ref in refs], [False, False])

    def test_plain_imports_are_left_to_pyimports(self):
        found = collect("from importlib import import_module\nimport a.b\nimport_module('a.b')\n")
        self.assertEqual(found, needs.Found())


class SearchPathTests(PyrefsTests):
    def test_folders(self):
        for path, source, roots in (
                ("bin/x.py", "sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'lib'))", ("lib",)),
                ("bin/x.py", "sys.path.append(str(Path(__file__).resolve().parents[1] / 'a' / 'b'))", ("a/b",)),
                ("bin/x.py", "sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))", ("",)),
                ("bin/x.py", "sys.path.extend([str(Path(__file__).parent / 'a'), 'b'])", ("bin/a", "b", "bin/b")),
                ("bin/x.py", "sys.path += ['a']", ("a", "bin/a")),
                ("bin/x.py", "sys.path[:0] = ['a']", ("a", "bin/a")),
                ("bin/x.py", "sys.path = ['a'] + sys.path", ("a", "bin/a")),
                ("bin/x.py", "sys.path = ['a', *sys.path]", ("a", "bin/a")),
                ("bin/x.py", "for name in ('a', 'b'): sys.path.insert(0, name)", ("a", "bin/a", "b", "bin/b")),
                ("bin/x.py", "import site; site.addsitedir('a')", ("a", "bin/a")),
                ("bin/x.py", "from sys import path as p; p.append('a')", ("a", "bin/a")),
                ("docs/conf.py", "sys.path.insert(0, os.path.abspath('..'))", ("",)),
                ("x.py", "sys.path.insert(0, '.')", ("",)),
                ("x.py", "sys.path.append('/usr/lib'); sys.path.append(y); sys.path.append('..')", ()),
                ("x.py", "sys.path.remove('a'); paths.append('b'); sys.argv += ['c']; y = sys.path + ['d']", ())):
            with self.subTest(source=source):
                found = collect(COMMON + source + "\n", path)
                self.assertEqual(found.roots + found.last_roots, roots)

    def test_order(self):
        for source, first, last in (
                ("sys.path.insert(0, 'a')", ("a",), ()), ("sys.path[:0] = ['a']", ("a",), ()),
                ("sys.path[0:0] = ['a']", ("a",), ()), ("sys.path = ['a'] + sys.path", ("a",), ()),
                ("sys.path.append('a')", (), ("a",)), ("sys.path.extend(['a'])", (), ("a",)),
                ("sys.path += ['a']", (), ("a",)), ("site.addsitedir('a')", (), ("a",)),
                ("sys.path.append('a'); sys.path.insert(0, 'b')", ("b",), ("a",))):
            with self.subTest(source=source):
                found = collect(COMMON + source + "\n", "x.py")
                self.assertEqual((found.roots, found.last_roots), (first, last))


class FileTests(PyrefsTests):
    START = ANCHOR + "DATA = HERE / 'data.json'\n"
    LIBRARIES = ("import codecs, gzip, h5py, io, json, logging.config, pkg_resources, pkgutil, pygame, runpy, shutil, "
                 "tarfile, zipfile; import numpy as np, pandas as pd, xml.etree.ElementTree as ET; from PIL import Image"
                 "; from flask import Flask, send_file; from openpyxl import load_workbook; from PyQt5 import uic; "
                 "from importlib.util import spec_from_file_location; from tokenizers import Tokenizer\n")

    def test_calls_that_read(self):
        for call in (
                "open(DATA)", "open(DATA, 'rb')", "open(DATA, mode='rt', encoding='utf-8')", "io.open(DATA)",
                "DATA.open()", "DATA.open('rb')", "DATA.read_text(encoding='utf-8')", "DATA.read_bytes()",
                "json.loads((HERE / 'data.json').read_text())", "codecs.open(str(DATA), 'r', 'utf-8')",
                "gzip.open(DATA, 'rt')", "tarfile.open(DATA, 'r:gz')", "zipfile.ZipFile(DATA)", "Image.open(DATA)",
                "h5py.File(DATA)", "pd.read_csv(DATA)", "np.loadtxt(DATA)", "np.load(DATA)", "ET.parse(DATA)",
                "load_workbook(filename=DATA)", "pygame.image.load(DATA)", "uic.loadUi(DATA, self)",
                "Tokenizer.from_file(str(DATA))", "app = Flask(__name__); app.config.from_pyfile(DATA)",
                "logging.config.fileConfig(DATA)",
                "runpy.run_path(str(DATA))", "spec_from_file_location('data', DATA)", "shutil.copy(DATA, target)",
                "send_file(DATA)", "pkgutil.get_data(__package__, 'data.json')",
                "pkgutil.get_data('stock', 'data.json')", "resources.read_text('stock', 'data.json')",
                "resources.open_binary(__package__, 'data.json')",
                "pkg_resources.resource_string(__name__, 'data.json')"):
            with self.subTest(call=call):
                file, = collect(f"{COMMON}{self.START}{self.LIBRARIES}{call}\n").files
                self.assertEqual(file[:6], (5, ("stock/data.json",), "data.json", "reads", False, True))

    def test_functions_of_the_project_may_cope_without_the_file(self):
        for source in ("from .rows import load_rows\nload_rows(DATA)", "from . import rows\nrows.load_rows(DATA)",
                       "load_rows(DATA)", "def run(store): store.load(DATA)",
                       "from .rows import Rows\nrows = Rows()\nrows.load(DATA)"):
            with self.subTest(source=source):
                file, = collect(f"{COMMON}{self.START}{source}\n").files
                self.assertEqual((file.optional, file.certain), (False, False))
        for source in ("from shop.rows import load_rows\nload_rows(DATA)", "import shop.rows\nshop.rows.load_rows(DATA)",
                       "from shop import rows as r\nr.load_rows(DATA)",
                       "from shop.rows import Rows\nclass A:\n    rows = Rows(1)\n    def f(self): self.rows.load(DATA)"):
            with self.subTest(source=source):
                file, = collect(f"{COMMON}{self.START}{source}\n").files
                self.assertEqual((file.certain, file.library), (True, "shop"))

    def test_argument_that_allows_for_a_missing_file(self):
        for call in ("app.config.from_pyfile(DATA, silent=True)", "app.config.from_file(DATA, load=x, silent=True)"):
            with self.subTest(call=call):
                file, = collect(f"{COMMON}{self.START}import flask\napp = flask.Flask(__name__)\n{call}\n").files
                self.assertTrue(file.optional)

    def certain_of_only_file(self, source):
        file, = collect(f"{COMMON}{self.START}{source}\n").files
        return file.certain

    def test_default_for_the_command_line_or_the_environment(self):
        for source in (
                "path = sys.argv[1] if len(sys.argv) > 1 else DATA\nopen(path)", "open((sys.argv[1:] or [DATA])[0])",
                "given = sys.argv[1]\nopen(given or DATA)", "given = sys.argv[1:]\npath = given[0] if given else DATA\nPath(path).read_text()",
                "from sys import argv\nopen(argv[1] if argv[1:] else DATA)", "open(os.environ.get('DATA') or DATA)",
                "open(os.environ.get('DATA', DATA))", "open(os.environ['DATA'] if 'DATA' in os.environ else DATA)",
                "from os import getenv\nopen(getenv('DATA') or DATA)", "given = os.getenv('DATA')\njson.load(open(Path(given) if given else DATA))",
                "import argparse\nparser = argparse.ArgumentParser()\nargs = parser.parse_args()\nopen(args.file or DATA)",
                "from argparse import ArgumentParser\nparser = ArgumentParser()\nopen(parser.parse_args().file or DATA)",
                "open(HERE / (sys.argv[1] if sys.argv[1:] else 'data.json'))", "pd.read_csv(sys.argv[1] if sys.argv[1:] else DATA)",
                "path = sys.argv[1] if len(sys.argv) > 1 else DATA\nwith open(file=path) as stream: pass"):
            with self.subTest(source=source):
                self.assertFalse(self.certain_of_only_file("import json\nimport pandas as pd\n" + source))

    def test_default_that_only_the_code_can_change(self):
        for source in (
                "def load(path=DATA): return open(path)", "def load(path=None): return open(path or DATA)",
                "def load(path=None): return open(path if path else DATA)\nload(sys.argv[1])", "open(DATA if os.environ.get('CI') else HERE / name)",
                "open(DATA, encoding=sys.argv[1])", "pd.read_csv(DATA, sep=sys.argv[1])", "print(sys.argv)\nopen(DATA)",
                "open(name or DATA)", "open(config.path or DATA)", "open(HERE / (os.environ.get('NAME', 'data') + '.json'))",
                "args = parse(sys.argv)\nopen(DATA)", "def main(argv):\n    open(argv[1] if argv else DATA)\nmain(sys.argv)"):
            with self.subTest(source=source):
                self.assertTrue(self.certain_of_only_file("import pandas as pd\n" + source))

    def test_resource_of_an_application(self):
        for source in ("from flask import current_app\ncurrent_app.open_resource('schema.sql')",
                       "def make(app):\n    with app.open_resource('schema.sql', 'r') as stream: run(stream.read())"):
            with self.subTest(source=source):
                file, = collect(source + "\n", "shop/stock/db.py").files
                self.assertEqual(file.paths, ("shop/stock/schema.sql", "shop/schema.sql", "schema.sql"))

    def test_path_is_shown_from_the_file(self):
        found = collect("from pathlib import Path\n\nROOT = Path(__file__).parents[1]\n\n\ndef load():\n"
                        "    return (ROOT / 'data' / 'a.csv').read_text()\n", "stock/db.py")
        self.assertEqual(found, needs.Found(files=(needs.File(7, ("data/a.csv",), "../data/a.csv", "reads"),)))

    def test_calls_that_do_not_read(self):
        for call in (
                "print(DATA)", "DATA", "open('data.json')", "Path('data.json').read_text()", "open(HERE / name)",
                "archive.open('data.json')", "json.load(stream)", "parser.parse(text)", "parser.read(DATA)",
                "load(DATA.name)", "thing.read_text()", "thing.read_text('a', 'b')", "HERE.joinpath('a')",
                "os.listdir(HERE)", "list(HERE.glob('*.json'))", "shutil.copy(x, HERE)", "shutil.copytree(HERE, x)",
                "webbrowser.open(DATA)", "load_dotenv(HERE / '.env')", "env.read_env(HERE / '.env')",
                "load_cache(DATA)", "ctypes.CDLL(DATA)"):
            with self.subTest(call=call):
                self.assertEqual(self.reads(f"{self.START}{call}\n"), {})

    def test_settings_that_may_have_defaults(self):
        for call in ("load_config(DATA)", "read_settings(DATA)", "parse_config_file(str(DATA))"):
            with self.subTest(call=call):
                file, = collect(f"{COMMON}{self.START}{call}\n").files
                self.assertEqual(file[1:6], (("stock/data.json",), "data.json", "reads", False, False))

    def test_files_the_code_makes(self):
        for call in (
                "DATA.write_text(x)", "DATA.write_bytes(x)", "(HERE / 'data.json').write_text(x)", "DATA.touch()",
                "open(DATA, 'w')", "open(DATA, 'ab')", "open(DATA, mode)", "open(DATA, mode='r+')", "DATA.open('x')",
                "open('data.json', 'w')", "open(os.path.join(os.path.dirname(__file__), 'data.json'), 'w')",
                "subprocess.run(x, stdout=open(DATA, 'w'))", "DATA.unlink(missing_ok=True)", "os.remove(DATA)",
                "shutil.rmtree(DATA)", "os.rename(x, DATA)", "os.replace(x, DATA)", "x.rename(DATA)", "x.replace(DATA)",
                "shutil.copy(x, DATA)", "shutil.move(x, DATA)", "urllib.request.urlretrieve(url, filename=DATA)",
                "urlretrieve(url, DATA)", "download(url, DATA)", "sqlite3.connect(DATA)",
                "create_engine(f'sqlite:///{DATA}')", "frame.to_csv(DATA)", "np.save(DATA, x)", "plt.savefig(DATA)",
                "joblib.dump(x, DATA)", "logging.FileHandler(DATA)", "logging.basicConfig(filename=DATA)",
                "xlsxwriter.Workbook(DATA)", "pd.ExcelWriter(DATA)", "cv2.imwrite(str(DATA), x)", "imsave(DATA, x)",
                "put(x, DATA)\ndef put(x, path): path.write_text(x)"):
            with self.subTest(call=call):
                self.assertEqual(self.reads(f"{self.START}{call}\nDATA.read_text()\n"), {})

    def test_files_in_a_folder_the_code_makes(self):
        for call in ("OUT.mkdir(exist_ok=True)", "os.makedirs(OUT, exist_ok=True)", "shutil.rmtree(OUT)",
                     "archive.extractall(OUT)", "shutil.copytree(x, OUT)"):
            with self.subTest(call=call):
                source = f"OUT = Path(__file__).parent / 'out'\n{call}\n(OUT / 'page.html').read_text()\n"
                self.assertEqual(self.reads(source), {})
        source = f"{self.START}HERE.mkdir(exist_ok=True)\nDATA.read_text()\n"
        self.assertEqual(self.reads(source), {"stock/data.json": False})

    def test_making_another_file_changes_nothing(self):
        for call in ("(HERE / 'other.json').write_text(x)", "shutil.copy(DATA, x)", "text.replace('a', 'b')",
                     "print(DATA.name.replace('.json', '.csv'))", "stream.write('data')"):
            with self.subTest(call=call):
                self.assertEqual(self.reads(f"{self.START}{call}\nDATA.read_text()\n"), {"stock/data.json": False})

    def test_files_the_code_can_do_without(self):
        for source in (
                "if DATA.exists(): DATA.read_text()", "if not DATA.is_file(): x = 1\nelse: DATA.read_text()",
                "if os.path.exists(DATA): DATA.read_text()", "DATA.read_text() if DATA.exists() else ''",
                "def load():\n    if not DATA.exists(): return {}\n    return DATA.read_text()",
                "if 'data.json' in os.listdir(HERE): DATA.read_text()", "DATA.stat()\nopen(DATA)",
                "while not DATA.exists(): wait()\nDATA.read_text()",
                "if not DATA.exists(): raise SystemExit('run make data')\nDATA.read_text()",
                "if not DATA.is_file():\n    print('no data')\n    sys.exit(1)\nDATA.read_text()",
                "assert DATA.exists(), 'no data'\nDATA.read_text()",
                "try: DATA.read_text()\nexcept FileNotFoundError: raise ValueError",
                "try: DATA.read_text()\nexcept OSError as error: raise SystemExit('run make data') from error",
                "def has(path): return path.exists()\nif has(DATA): DATA.read_text()",
                "for path in (DATA,):\n    if path.exists(): path.read_text()",
                "for name in ('data.json',):\n    if name in wanted: (HERE / name).read_text()",
                "try: DATA.read_text()\nexcept FileNotFoundError: pass",
                "try: open(DATA)\nexcept (OSError, KeyError): x = 1", "try: open(DATA)\nexcept Exception: x = 1",
                "try: open(DATA)\nexcept: x = 1", "with contextlib.suppress(OSError): open(DATA)",
                "def load(): return DATA.read_text()\ntry: load()\nexcept IOError: pass",
                "def load(path): return path.read_text()\ndef both(): load(DATA)\ntry: both()\nexcept OSError: pass",
                "name = x\n(HERE / f'{name}.json').write_text('')\nDATA.read_text()",
                "np.savez(HERE / 'data', x)\nDATA.read_text()",
                "@st.cache_data\ndef load(): return DATA.read_text()\ntry: load()\nexcept FileNotFoundError: pass",
                "class Store:\n    def load(self): return DATA.read_text()\nstore = Store()\n"
                "try: store.load()\nexcept OSError: pass"):
            with self.subTest(source=source):
                self.assertEqual(self.reads(f"{self.START}{source}\n"), {"stock/data.json": True})

    def test_file_that_one_function_can_do_without(self):
        source = ("def cached():\n    try: return DATA.read_text()\n    except FileNotFoundError: return ''\n"
                  "def report(): return DATA.read_text()\n")
        self.assertEqual([file.optional for file in collect(COMMON + self.START + source).files], [True, True])
        source = ("class Store:\n    def load(self): return DATA.read_text()\n"
                  "try: json.load(stream)\nexcept OSError: pass\n")
        self.assertEqual(self.reads(f"import json\n{self.START}{source}"), {"stock/data.json": False})
        source = "class Store:\n    def connect(self): return DATA.read_text()\ndef check(it, port):\n    try: it.connect(%s)\n    except OSError: pass\n"
        for given, optional in (("", True), ("('localhost', port)", False), ("port=port", False)):
            self.assertEqual(self.reads(self.START + source % given), {"stock/data.json": optional}, given)

    def test_errors_that_are_raised_again(self):
        for source in ("try: DATA.read_text()\nexcept OSError: raise",
                       "try: DATA.read_text()\nexcept OSError as error:\n    print(error)\n    raise error"):
            with self.subTest(source=source):
                self.assertEqual(self.reads(f"{self.START}{source}\n"), {"stock/data.json": False})

    def test_files_that_something_else_may_create(self):
        for use in ("subprocess.run(['make', str(DATA)])", "report(DATA)", "report(out=DATA)", "report(['-o', DATA])",
                    "shop.report(DATA.parent / 'data.json')", "report(HERE)", "report(str(HERE.parent))",
                    "subprocess.run(['make'], cwd=HERE)", "subprocess.run('npm run build', cwd=HERE.parent, shell=True)",
                    "subprocess.run(['make'])", "os.system('npm run build')"):
            for lines, certain in (([use, "DATA.read_text()"], False), (["DATA.read_text()", use], True)):
                with self.subTest(lines=lines):
                    file, = collect("\n".join(["import os, subprocess", COMMON + self.START, *lines, ""])).files
                    self.assertEqual((file.optional, file.certain), (False, certain))
        for use in ("subprocess.run(['pytest', f'--junitxml={DATA}'])", "main([f'--out={DATA}', '-v'])",
                    "subprocess.run(['x'], env={'OUT': str(DATA), **os.environ})", "report({'files': [DATA]})",
                    "Store(f'sqlite:///{DATA}?mode=rw')", "report(f'{HERE / name}:{DATA}')",
                    "pdfkit.from_file('in.html', str(DATA))",
                    "os.chdir(HERE.parent)\nsubprocess.run(['npm', 'run', 'build'])", "subprocess.run(['make'], cwd=folder)",
                    "def sh(line, **more): subprocess.run(line, shell=True, **more)\nsh('npm run build')",
                    "run('npm run build')", "session.run('npm', 'run', 'build')", "context.run(['make', 'build'])"):
            with self.subTest(use=use):
                file = collect(f"import os, subprocess\n{COMMON}{self.START}{use}\nDATA.read_text()\n").files[-1]
                self.assertEqual((file.optional, file.certain), (False, False))
        for source in ("def make(): report(DATA)\ndef load(): return DATA.read_text()",
                       "def load(): return DATA.read_text()\ndef make(): report(DATA)",
                       "def load(): return DATA.read_text()\nreport(DATA)",
                       "if resume:\n    text = DATA.read_text()\nelse:\n    text = report(DATA)",
                       "if resume:\n    with lock:\n        text = DATA.read_text()\nreport(DATA)",
                       "text = DATA.read_text() if resume else report(DATA)",
                       "try:\n    close()\nexcept KeyError:\n    DATA.read_text()\nreport(DATA)"):
            with self.subTest(source=source):
                file, = collect(f"{COMMON}{self.START}{source}\n").files
                self.assertEqual((file.optional, file.certain), (False, False))
        for source, certain in (("TEXT = DATA.read_text()\ndef make(): report(DATA)", True),
                                ("def make(): report(DATA)\nmake()\nTEXT = DATA.read_text()", False),
                                ("TEXT = [line for line in DATA.read_text().split()]\nreport(DATA)", True),
                                ("if main:\n    DATA.read_text()\n    report(DATA)", True),
                                ("if DATA.read_text():\n    close()\nelse:\n    report(DATA)", True),
                                ("with lock:\n    DATA.read_text()\nreport(DATA)", True),
                                ("for name in 'ab':\n    DATA.read_text()\nreport(DATA)", True),
                                ("try:\n    DATA.read_text()\nfinally:\n    close()\nreport(DATA)", True)):
            with self.subTest(source=source):
                file, = collect(f"{COMMON}{self.START}{source}\n").files
                self.assertEqual((file.optional, file.certain), (False, certain))
        for use in ("print(DATA)", "log.info('read %s', DATA)", "sys.path.insert(0, str(HERE))", "paths.append(DATA)",
                    "os.path.relpath(DATA)", "os.listdir(HERE)", "list(HERE.glob('*.sql'))", "os.chdir(HERE)",
                    "subprocess.run(['git', 'log'])", "print(HERE)", "find_packages(str(HERE))",
                    "subprocess.run(['git', 'log', str(DATA)], cwd=HERE)", "subprocess.run(['make'], cwd=HERE / 'docs')",
                    "print('npm run build')", "log.info('run %s', 'npm run build')", "x = ValueError('npm run build failed')",
                    "open(DATA)", "Image.open(DATA)", "zipfile.ZipFile(DATA)", "def other(): return open(DATA)",
                    "print('read {}'.format(DATA))", "x = ' '.join([str(DATA)])", "x = isinstance(DATA, Path)", "x = dict(path=DATA)",
                    "parser.add_argument('--data', default=DATA)", "x = os.environ.get('DATA', DATA)",
                    "x = Flask(__name__, static_folder=str(HERE))"):
            with self.subTest(use=use):
                file = collect(f"{COMMON}{self.START}{use}\nDATA.read_text()\n").files[-1]
                self.assertEqual((file.optional, file.certain), (False, True))

    def certain(self, use):
        """Is it certain that data.json is needed after this?"""
        source = f"import os, shlex, subprocess\n{COMMON}{self.START}{use}\nDATA.read_text()\n"
        file = collect(source).files[-1]
        self.assertEqual((file.paths, file.optional), (("stock/data.json",), False))
        return file.certain

    def test_relative_output_of_a_program(self):
        for use, certain in (
                ("subprocess.run(['pg_dump', '-f', 'data.json', 'shop'])", False), ("os.system('pg_dump shop > data.json')", False),
                ("os.system('cloc --json . >stock/data.json')", False), ("subprocess.run(['unzip', 'a.zip', '-d', 'stock'])", False),
                ("subprocess.run(['python', 'scrape.py', '--out=./data.json'])", False),
                ("subprocess.run(['x', 'data.json'], cwd=HERE)", False), ("subprocess.run(['x', 'data.json'], cwd=folder)", False),
                ("subprocess.run(['cp', 'data.json', target])", True), ("subprocess.run(['cp', 'x.json', 'data.json'])", False),
                ("subprocess.run(['cp', '-t', 'stock', 'data.json'])", False), ("os.system('cp data.json /srv/')", True),
                ("subprocess.run(['x', 'data.json'], cwd='ops')", True), ("subprocess.run(['x', 'other.json'])", True),
                ("subprocess.run(['x', '.'])", True), ("subprocess.run(['chmod', '600', 'data.json'])", True)):
            with self.subTest(use=use):
                self.assertEqual(self.certain(use), certain)
        for before, certain in (("['curl', '-o', 'get.sh', url]", False), ("['tar', 'xzf', 'a.tgz', 'get.sh']", False),
                                ("['chmod', '+x', 'get.sh']", True)):
            with self.subTest(before=before):
                files = collect(f"import subprocess\nsubprocess.run({before})\nsubprocess.run(['sh', 'get.sh'])\n").files
                self.assertEqual([(file.paths[0], file.certain) for file in files], [("get.sh", certain)])

    def test_output_with_a_quoted_path(self):
        for use in ("os.system(f'cloc . > {shlex.quote(str(DATA))}')", "os.system(shlex.join(['montage', x, str(DATA)]))"):
            self.assertFalse(self.certain(use), use)

    def test_git_commands(self):
        for line, certain in (
                ("git log --oneline > {DATA}", False), ("git log | tee {DATA}", False), ("git fetch && make data.json", False),
                ("git stash pop", False), ("git -C {HERE} pull", False), ("git config --file {DATA} a.b c", False),
                ("git diff --output={DATA}", False), ("git diff --stat {DATA}", True), ("git -C {HERE} status", True),
                ("git add {DATA}", True), ("git --no-pager log -- {DATA}", True), ("git config user.name", True)):
            with self.subTest(line=line):
                self.assertEqual(self.certain(f"subprocess.run(f'{line}', shell=True, cwd=HERE)"), certain)

    def test_path_in_a_message(self):
        for use in ("if x: raise ValueError(f'{DATA} has no names')", "if x: raise Missing(f'Update {HERE} first', DATA)",
                    "assert x, f'{DATA} is old'", "self.assertEqual(a, b, f'{DATA} is old')",
                    "x = click.ClickException(f'Set it in {DATA}')", "abort(404, detail=f'not in {DATA}')",
                    "parser.add_argument('-n', help=f'words from {DATA}')", "tqdm(x, desc=f'Reading {DATA}')",
                    "with console.status(f'Reading {DATA}'): pass"):
            self.assertTrue(self.certain(use), use)

    def test_sentence_that_starts_like_a_command(self):
        for use in ("input('make a guess: ')", "flash('make sure it is valid')", "st.markdown('go to the export tab')",
                    "st.code('npm run build')"):
            self.assertTrue(self.certain(use), use)

    def test_arguments_of_a_reader_that_are_not_read(self):
        for source in ("anyio.open_file(DATA, 'w')", "tables.open_file(str(DATA), mode='a')", "pdfkit.from_file('a.html', DATA)"):
            with self.subTest(source=source):
                self.assertEqual(self.reads(f"{self.START}{source}\n"), {})
        for source in ("anyio.open_file(DATA)", "tables.open_file(str(DATA), mode='r')", "pdfkit.from_file(str(DATA), 'a.pdf')",
                       "context.load_cert_chain('a.pem', DATA)", "spec_from_file_location('data', DATA)"):
            with self.subTest(source=source):
                self.assertEqual(self.reads(f"{self.START}{source}\n"), {"stock/data.json": False})

    def test_what_a_file_makes_for_others(self):
        for source, found in (("def test(): open(DATA)", ((), ())), ("open(DATA, 'w')", (["stock/data.json"], ())),
                              ("report(DATA)", ((), ["stock/data.json"])), ("assert DATA.is_file()", ((), ())),
                              ("assert x and DATA.is_file(), 'no data'", ((), ())), ("self.assertTrue(DATA.exists())", ((), ())),
                              ("assert not DATA.exists()", ((), ["stock/data.json"])),
                              ("if not DATA.exists(): close()", ((), ["stock/data.json"])),
                              ("client.save('data', 1)", ((), ())), ("(x / 'a').write_text('data')", ((), ())),
                              ("os.makedirs('data')", (["data", "stock/data"], ())),
                              ("st.write(f'Rows in {DATA}')", ((), ["stock/data.json"])),
                              ("subprocess.run(['scp', 'stock/data.json', 'web:/srv/'])", ((), ())),
                              ("subprocess.check_output(['x'], cwd='ops')", ((), ()))):
            with self.subTest(source=source):
                source = f"import subprocess\n{COMMON}{self.START}{source}\n"
                made, passed = pyrefs.made("stock/db.py", source, *pyimports.syntax(source))
                self.assertEqual((made, passed), (set(found[0]), set(found[1])))

    def test_files_the_code_updates(self):
        for source, found in (
                ("text = DATA.read_text()\nDATA.write_text(text + 'x')", [False]), ("DATA.write_text(DATA.read_text() + 'x')", [False]),
                ("def bump():\n    text = DATA.read_text()\n    DATA.write_text(text + 'x')\nbump()", [False]),
                ("with open(DATA) as stream: text = stream.read()\nwith open(DATA, 'w') as stream: stream.write(text)", [False]),
                ("text = DATA.read_text()\ndef save(text):\n    DATA.write_text(text)", [False]),
                ("text = DATA.read_text()\nclass Store:\n    def save(self, text):\n        DATA.write_text(text)", [False]),
                ("DATA.write_text('')\nDATA.read_text()", []),
                ("def save(text):\n    DATA.write_text(text)\nsave('')\ntext = DATA.read_text()", []),
                ("def load(): return DATA.read_text()\ndef save(text): DATA.write_text(text)", [])):
            with self.subTest(source=source):
                files = collect(f"{COMMON}{self.START}{source}\n").files
                self.assertEqual([file.certain for file in files], found)

    def test_scripts_started_after_a_build(self):
        for build in ("subprocess.run('python tools/gen.py --all', shell=True)", "subprocess.run(['make'])"):
            with self.subTest(build=build):
                files = collect(f"import subprocess\n\n{build}\nsubprocess.run(['bash', 'tools/deploy.sh', 'prod'])\n").files
                self.assertEqual((files[-1].paths[0], files[-1].certain), ("tools/deploy.sh", True))

    def test_files_made_for_others(self):
        source = f"{COMMON}{self.START}DATA.write_text(x)\n(HERE / 'out').mkdir()\nreport(HERE / 'a.csv')\nlen(HERE)\n"
        found = pyrefs.made("stock/db.py", source, *pyimports.syntax(source))
        self.assertEqual(found, ({"stock/data.json", "stock/out"}, {"stock/a.csv"}))

    def test_parameters_that_belong_together(self):
        source = ("def read(folder, name): return (HERE / folder / name).read_text()\n"
                  "read('en', 'a.txt')\nread('fi', 'b.txt')\nread('fi', name='c.txt')\n")
        self.assertEqual(sorted(self.reads(ANCHOR + source)), ["stock/en/a.txt", "stock/fi/b.txt", "stock/fi/c.txt"])

    def test_helper_that_reads_by_name(self):
        for helper in ("def read(name): return (HERE / name).read_text()",
                       "def read(*names):\n    with open(os.path.join(HERE, *names)) as stream: return stream.read()",
                       "def read(name, folder=HERE): return (folder / name).read_text()"):
            with self.subTest(helper=helper):
                found = collect(f"{COMMON}{ANCHOR}{helper}\nA = read('a.txt')\nB = read('b.txt')\n").files
                self.assertEqual([file.paths for file in found], [("stock/a.txt",), ("stock/b.txt",)])

    def test_own_function_is_read_rather_than_its_name(self):
        for function, optional in (
                ("def load_rows(path): return json.loads(path.read_text())\nload_rows(DATA)", False),
                ("def load_rows(path):\n    try: return path.read_text()\n    except OSError: return ''\n"
                 "load_rows(DATA)", True),
                ("def init_rows(path=DATA): database.run(path.read_text())\ninit_rows()\ninit_rows(DATA)", False)):
            with self.subTest(function=function):
                found = collect(f"{COMMON}{self.START}{function}\n").files
                self.assertEqual([(file.paths, file.optional) for file in found], [(("stock/data.json",), optional)])


class HandlerTests(PyrefsTests):
    """What the first line imports may fail with the error for a missing file."""

    def copes(self, source):
        return pyrefs.copes(*pyimports.syntax(source), {1})

    def test_use_whose_error_is_handled(self):
        for source in (
                "from store import load\ntry: load()\nexcept OSError: pass",
                "from store import Profile\nprofile = Profile()\ntry: profile.load()\nexcept FileNotFoundError: pass",
                "import store\nclass App:\n    def __init__(self): self.profile = store.Profile()\n"
                "    def run(self):\n        try: self.profile.load()\n        except OSError: pass",
                "from store import Profile\ndef show(profile):\n    try: profile.load()\n    except OSError: pass\nshow(Profile())",
                "from store import Profile\nclass App:\n    def __init__(self, profile): self.profile = profile\n"
                "    def run(self):\n        try: self.profile.load()\n        except OSError: pass\nApp(profile=Profile())",
                "from store import load\ndef settings(): return load()\ntry: settings()\nexcept OSError: pass",
                "from store import load\nclass App:\n    def settings(self): return load()\n"
                "    def run(self):\n        try: self.settings()\n        except OSError: pass",
                "from store import load\ndef attempt(work):\n    try: return work()\n    except OSError: return None\nattempt(load)",
                "from store import *\ntry: load()\nexcept OSError: pass",
                "from store import Profile\nwith Profile() as profile:\n    with suppress(OSError): profile.load()"):
            with self.subTest(source=source):
                self.assertTrue(self.copes(source))

    def test_handler_of_something_else(self):
        for source in (
                "from store import load\nload()\ntry: open('x')\nexcept OSError: pass",
                "from store import load\ntry: load()\nexcept ValueError: pass",
                "from store import load\nvalues = load()\ntry: open(values['x'])\nexcept OSError: pass",
                "from store import *\nload()\ntry: open('x')\nexcept OSError: pass",
                "from store import load\nimport json\ndef read(): return load()\ntry: json.read(x)\nexcept OSError: pass"):
            with self.subTest(source=source):
                self.assertFalse(self.copes(source))


class ProgramTests(PyrefsTests):
    def started(self, source, path="tools/deploy.py"):
        found = collect("import os, subprocess, sys\n" + source, path).files
        return [(file.paths[0], file.verb, file.text) for file in found]

    def test_scripts(self):
        for source in (
                "subprocess.run([sys.executable, 'ops/x.py', '--yes'])", "subprocess.call(['python3', 'ops/x.py'])",
                "subprocess.check_call(('bash', 'ops/x.py'))", "subprocess.Popen('python ops/x.py -y', shell=True)",
                "subprocess.check_output([sys.executable, '-u', './ops/x.py'])", "subprocess.run(['./ops/x.py'])",
                "subprocess.run(['ops/x.py', '--all'])", "subprocess.check_output([sys.executable, 'x.py'], cwd='ops')",
                "subprocess.run([sys.executable, 'ops/x.py', sys.argv[1]])", "os.system('python ops/x.py')",
                "subprocess.run([sys.executable, 'x.py'], cwd='ops')", "os.popen(f'{sys.executable} ops/x.py')",
                "command = [sys.executable, 'ops/x.py']\nsubprocess.run(command, check=True)",
                "import shlex\nsubprocess.run(shlex.split('python ops/x.py'))",
                "import asyncio\nasyncio.create_subprocess_exec(sys.executable, 'ops/x.py')",
                "import asyncio\nasyncio.create_subprocess_shell('python ops/x.py')",
                "from subprocess import run\nrun(['python', 'ops/x.py'])"):
            with self.subTest(source=source):
                found, = self.started(source + "\n")
                self.assertEqual(found[:2], ("ops/x.py", "runs"))

    def test_places(self):
        start = "from pathlib import Path\n" + ANCHOR
        for source in ("subprocess.run([sys.executable, str(HERE / 'x')])", "subprocess.run([HERE / 'x', '--yes'])",
                       "subprocess.run(HERE / 'x')", "subprocess.run([sys.executable, HERE / 'x'], cwd=somewhere)",
                       "os.system(f'bash {HERE}/x')"):
            with self.subTest(source=source):
                self.assertEqual(self.started(f"{start}{source}\n"), [("tools/x", "runs", "x")])
        found = self.started(start + "subprocess.run(['bash', './x.sh'], cwd=HERE)\n")
        self.assertEqual(found, [("tools/x.sh", "runs", "./x.sh")])

    def test_folder_that_is_not_known(self):
        file, = collect("import subprocess\nsubprocess.run(['python', 'x.py'])\n", "a/b/run.py").files
        self.assertEqual(file.paths, ("x.py", "a/b/x.py", "a/x.py"))
        file, = collect("import subprocess\nsubprocess.run(['python', 'x.py'], cwd='.')\n", "a/b/run.py").files
        self.assertEqual(file.paths, ("x.py",))

    def test_command_and_folder_that_belong_together(self):
        source = ("def start(script, folder): subprocess.run(['python', script], cwd=folder)\n"
                  "start('x.py', 'one')\nstart('y.py', 'two')\n")
        self.assertEqual([path for path, *_ in self.started(source)], ["one/x.py", "two/y.py"])

    def test_modules(self):
        for source, certain in (("subprocess.run([sys.executable, '-m', 'jobs.worker', '--once'])", True),
                                ("os.system('python -m jobs.worker')", True),
                                ("subprocess.run(['python', '-m', 'jobs.worker'], cwd='other')", False)):
            with self.subTest(source=source):
                found = collect("import os, subprocess, sys\n" + source + "\n")
                self.assertEqual(found, needs.Found(dotted=(needs.Dotted(2, *["jobs.worker"] * 2, False, certain, True),)))

    def test_what_is_left_alone(self):
        for source in (
                "subprocess.run(['git', 'status'])", "subprocess.run(['cat', 'ops/x.py'])", "subprocess.run(command)",
                "subprocess.run([python, 'ops/x.py'])", "subprocess.run(['python', script])",
                "subprocess.run(['python', '-c', 'import x'])", "subprocess.run(['python', 'ops/x'])",
                "subprocess.run(['python', 'x.py'], cwd=folder)", "subprocess.run(['python', 'x.py'], **options)",
                "os.chdir('ops')\nsubprocess.run(['python', 'x.py'])", "subprocess.run('python \"x.py')",
                "tasks.run(['python', 'ops/x.py'])", "subprocess.run(['python', '/opt/x.py'])",
                "subprocess.run(['python', '../x.py'])", "subprocess.run(['/opt/x.py'])", "subprocess.run(['x.py'])",
                "subprocess.run(['node_modules/.bin/x'])"):
            with self.subTest(source=source):
                self.assertEqual(self.started(source + "\n"), [])

    def test_scripts_the_code_makes_or_does_without(self):
        self.assertEqual(self.started("open('ops/x.py', 'w')\nsubprocess.run(['python', 'ops/x.py'])\n"), [])
        for source in ("if os.path.exists('ops/x.py'): subprocess.run(['python', 'ops/x.py'])",
                       "try: subprocess.run(['python', 'ops/x.py'])\nexcept OSError: pass"):
            with self.subTest(source=source):
                file, = collect("import os, subprocess\n" + source + "\n", "deploy.py").files
                self.assertTrue(file.optional)


class TemplateTests(PyrefsTests):
    def test_names(self):
        for source, line in (
                ("return render_template('a/b.html', x=1)", 2), ("return render(request, 'a/b.html', {})", 2),
                ("return render(\n        request,\n        'a/b.html')", 2),
                ("return env.get_template('a/b.html')", 2), ("return render_to_string(template_name='a/b.html')", 2),
                ("return templates.TemplateResponse('a/b.html', {'request': request})", 2),
                ("return templates.TemplateResponse(request=request, name='a/b.html')", 2),
                ("return LoginView.as_view(template_name='a/b.html')", 2),
                ("name = 'a/b.html'\n    return render(request, name)", 3),
                ("self.email_template_name = 'a/b.html'", 2), ("template_name: str = (\n        'a/b.html')", 3)):
            with self.subTest(source=source):
                found = collect("def view(self, request):\n    " + source + "\n").templates
                self.assertEqual(found, (needs.Template(line, "a/b.html"),))

    def test_either_of_two(self):
        found = collect("def view(new):\n    return render_template('new.html' if new else 'old.html')\n").templates
        self.assertEqual([template.name for template in found], ["new.html", "old.html"])

    def test_suffixes(self):
        for name in ("a.htm", "a.txt", "a.xml", "a.md", "a.j2", "a.html.j2", "a.jinja2", "a.tmpl", "a.mako"):
            self.assertEqual(len(collect(f"render_template('{name}')\n").templates), 1, name)
        for name in ("a", "a.py", "text with words", "a.html ", "a.html/"):
            self.assertEqual(collect(f"render_template('{name}')\n").templates, (), name)

    def test_what_is_left_alone(self):
        for source in ("select_template(['a.html', 'b.html'])", "render(request, ['a.html', 'b.html'])",
                       "template_name = ['a.html']", "template_name = None", "render_template(name + '.html')",
                       "render_template_string('a.html')", "render_template()", "page = 'a.html'", "show('a.html')"):
            with self.subTest(source=source):
                self.assertEqual(collect(source + "\n").templates, ())

    def test_folders(self):
        for source, folders in (
                ("env = Environment(loader=FileSystemLoader(Path(__file__).parent / 'pages'))", ("web/pages",)),
                ("env = Environment(loader=FileSystemLoader('pages'))", ("pages", "web/pages")),
                ("env = Environment(loader=FileSystemLoader(['a', Path(__file__).parent]))", ("a", "web/a", "web")),
                ("env = Environment(loader=PackageLoader('web', 'pages'))", ("web/pages",)),
                ("env = Environment(loader=PackageLoader('web'))", ("web/templates",)),
                ("env = Environment(loader=PackageLoader(__name__, package_path='pages'))", ("web/pages",)),
                ("templates = Jinja2Templates(directory='pages')", ("pages", "web/pages")),
                ("app = Flask(__name__, template_folder='../pages')", ("pages",)),
                ("env = Environment(loader=FileSystemLoader(folder))", ()), ("env = Environment()", ())):
            with self.subTest(source=source):
                found, = collect(f"{COMMON}{source}\nenv.get_template('a.html')\n", "web/views.py").templates
                self.assertEqual(found.folders, folders)

    def test_names_that_the_code_gives_a_text(self):
        for source in ("DictLoader({'a.html': 'x'})", "TEXTS = {'a.html': 'x'}\njinja2.DictLoader(TEXTS)",
                       "DictLoader(mapping={'a.html': 'x'})", "ChoiceLoader([DictLoader({'a.html': 'x'}), FileSystemLoader('pages')])",
                       "app.jinja_loader = DictLoader({'b.html': 'y', 'a.html': 'x'})", "lookup.put_string('a.html', 'x')",
                       "NAME = 'a.html'\nDictLoader({NAME: 'x'})"):
            with self.subTest(source=source):
                self.assertEqual(collect(source + "\nget_template('a.html')\nget_template('c.html')\n").templates[0].name, "c.html")
        for source in ("DictLoader({'b.html': 'x'})", "DictLoader(TEXTS)", "DictLoader({**TEXTS})", "DictLoader()", "x = {'a.html': 'x'}"):
            with self.subTest(source=source):
                self.assertEqual(len(collect(source + "\nget_template('a.html')\n").templates), 1)

    def test_loaders_that_read_no_folder(self):
        for source, expected in (
                ("DictLoader(TEXTS)", True), ("jinja2.FunctionLoader(load)", True), ("ModuleLoader('made')", True),
                ("class Rows(jinja2.BaseLoader): pass\nRows()", True), ("class Rows(BaseLoader): pass", None),
                ("ChoiceLoader([FunctionLoader(load), PackageLoader('web')])", False), ("FileSystemLoader(FOLDER)", False),
                ("ChoiceLoader([FunctionLoader(load), FileSystemLoader(FOLDER)])", False),
                ("class Themed(FileSystemLoader): pass\nThemed('pages')", None), ("x = DictLoader", None), ("x = 1", None)):
            with self.subTest(source=source):
                self.assertEqual(pyrefs.takes_templates_from_elsewhere(*pyimports.syntax(source)), expected)

    def test_guarded(self):
        for error in ("TemplateNotFound", "TemplateDoesNotExist", "Exception"):
            found, = collect(f"try: get_template('a.html')\nexcept {error}: pass\n").templates
            self.assertTrue(found.optional, error)


class MadeModuleTests(PyrefsTests):
    """Modules that a file makes, or hands the path of to something, before it imports them."""

    def made(self, source, path="stock/table.py"):
        source = f"{COMMON}{ANCHOR}TABLE = HERE / 'table.py'\n{source}\n"
        line = 1 + source.count("\n", 0, source.index("from .table"))
        return pyrefs.made_before("stock/db.py", source, *pyimports.syntax(source))(line, path)

    def test_before_the_import(self):
        for source in (
                "TABLE.write_text(x)", "open(TABLE, 'w').write(x)", "if not TABLE.exists(): TABLE.write_text(x)", "save(TABLE)",
                "def make(): TABLE.write_text(x)\nmake()", "import shutil\nshutil.copy(HERE / 'table.txt', TABLE)",
                "import subprocess\nsubprocess.run(['gen', '-o', TABLE])", "if old():\n  TABLE.write_text(x)", "os.replace(new, TABLE)"):
            with self.subTest(source=source):
                self.assertTrue(self.made(source + "\nfrom .table import F"))
                self.assertFalse(self.made(source + "\nfrom .table import F", "stock/other.py"))
                self.assertFalse(self.made("from .table import F\n" + source))
        self.assertTrue(self.made("def load():\n  from .table import F\ndef make():\n  TABLE.write_text(x)"))

    def test_what_does_not_make_it(self):
        for source in ("print(TABLE)", "TABLE.exists()", "HERE.mkdir(exist_ok=True)", "open(TABLE)", "x = TABLE", "pass",
                       "import subprocess\nsubprocess.run(['git', 'status'])", "import subprocess\nsubprocess.run(['make'])"):
            with self.subTest(source=source):
                self.assertFalse(self.made(source + "\nfrom .table import F"))


class EnvironmentTests(PyrefsTests):
    """Imports that settings make only where the environment says so."""

    def found(self, source, path="shop/settings/__init__.py"):
        source = f"import os, socket, sys\n{source}\n"
        line = 1 + source.count("\n", 0, source.index("from .live"))
        return pyrefs.is_for_some_environments(path, source, *pyimports.syntax(source), line)

    def test_only_where_it_says_so(self):
        for source in (
                "if os.environ.get('ENV') == 'live':\n  from .live import *", "if os.getenv('LIVE'):\n  from .live import *",
                "ENV = os.environ['ENV']\nif ENV == 'live':\n  from .live import *", "if os.environ.get('ENV', 'dev') != 'dev':\n  from .live import *",
                "if os.environ.get('ENV', 'dev').lower() == 'live':\n  from .live import *",
                "if os.environ.get('ENV') in ('live', 'test'):\n  from .live import *",
                "if os.environ.get('ENV') == 'dev':\n  x = 1\nelif os.environ.get('ENV') == 'live':\n  from .live import *",
                "LIVE = os.environ.get('ENV') == 'live'\nif LIVE and not x:\n  from .live import *",
                "from os import getenv\nif not getenv('ENV', 'dev') == 'dev':\n  from .live import *",
                "if bool(os.environ.get('LIVE', '')):\n  from .live import *", "if socket.gethostname() == 'web1':\n  from .live import *",
                "if os.getenv('LIVE'):\n  if x:\n    from .live import *", "if os.getenv('ENV') is None:\n  x = 1\nelse:\n  from .live import *",
                "if 'LIVE' in os.environ:\n  from .live import *", "if int(os.environ.get('LIVE', 0)):\n  from .live import *",
                "import environ\nenv = environ.Env()\nif env('ENV', default='dev') == 'live':\n  from .live import *",
                "from decouple import config\nif config('LIVE', default=False, cast=bool):\n  from .live import *"):
            with self.subTest(source=source):
                self.assertTrue(self.found(source))
                self.assertFalse(self.found(source, "shop/cache.py"))

    def test_everywhere_else(self):
        for source in (
                "from .live import *", "if os.environ.get('ENV') == 'test':\n  x = 1\nelse:\n  from .live import *",
                "if os.environ.get('ENV', 'live') == 'live':\n  from .live import *", "if not os.getenv('DEV'):\n  from .live import *",
                "if DEBUG:\n  from .live import *", "if True:\n  from .live import *", "if 1 == 2:\n  from .live import *",
                "if sys.platform == 'win32':\n  from .live import *", "if os.getenv('A') == x:\n  from .live import *",
                "if os.getenv('A') or x:\n  from .live import *", "if os.getenv('A') != 'live':\n  from .live import *",
                "x = os.getenv('ENV')\nx = 'live'\nif x == 'live':\n  from .live import *", "if os.getenv('A'):\n  x = 1\nfrom .live import *",
                "if os.getenv('A') < 3:\n  from .live import *", "if int(os.getenv('A')):\n  from .live import *",
                "if 'LIVE' not in os.environ:\n  from .live import *",
                "import environ\nenv = environ.Env()\nif env('ENV', default='live') == 'live':\n  from .live import *"):
            with self.subTest(source=source):
                self.assertFalse(self.found(source))

    def test_settings_files(self):
        for path in ("settings.py", "config.py", "shop/config/__init__.py", "shop/settings/base.py", "shop/settings_all.py", "app/defaults.py"):
            self.assertTrue(self.found("if os.getenv('A'):\n  from .live import *", path), path)
        for path in ("shop/views.py", "shop/reconfigure.py", "manage.py"):
            self.assertFalse(self.found("if os.getenv('A'):\n  from .live import *", path), path)


class DottedNameTests(PyrefsTests):
    def test_functions_that_import_a_text(self):
        for source in (
                "import_string('shop.audit')", "import_from_string('shop.audit')", "pkgutil.resolve_name('shop.audit')",
                "locate('shop.audit')", "runpy.run_module('shop.audit')", "path('a/', include('shop.audit'))",
                "include(('shop.audit', 'audit'), namespace='a')", "app.config.from_object('shop.audit')",
                "app.config_from_object('shop.audit')", "from unittest.mock import patch\npatch('shop.audit')",
                "import mock\nmock.patch('shop.audit')", "from unittest import mock\nmock.patch.dict('shop.audit', {})",
                "import unittest.mock as um\num.patch.multiple('shop.audit', x=1)", "mocker.patch('shop.audit')",
                "monkeypatch.setattr('shop.audit', x)", "monkeypatch.delattr('shop.audit')",
                "APP = 'shop'\nmocker.patch(f'{APP}.audit')", "name = 'shop.' + 'audit'\nimport_string(name)"):
            with self.subTest(source=source):
                self.assertEqual(self.dotted(source + "\n"), [(source.count("\n") + 1, "shop.audit")])

    def test_text_with_a_colon(self):
        for source in ("uvicorn.run('shop.audit:app', port=80)", "uvicorn.Config('shop.audit:app')",
                       "uvicorn.run(app='shop.audit:app')"):
            with self.subTest(source=source):
                self.assertEqual(collect(source + "\n").dotted, (needs.Dotted(1, "shop.audit.app", "shop.audit:app"),))

    def test_calls_that_do_not_import(self):
        for source in (
                "run('shop.audit')", "client.patch('shop.audit')", "mocker.patch('shop.audit', create=True)",
                "monkeypatch.setattr('shop.audit', x, raising=False)", "monkeypatch.setattr(x, 'shop.audit', 1)",
                "setattr(x, 'shop.audit', 1)", "include('audit')", "include('.audit')", "include('shop/audit.html')",
                "dict('shop.audit')", "app.route('shop.audit')", "import_string(f'shop.{name}')"):
            with self.subTest(source=source):
                self.assertEqual(self.dotted(source + "\n"), [])

    def test_settings_that_name_modules(self):
        for source, expected in (
                ("INSTALLED_APPS = [\n    'django.contrib.auth',\n    'shop',\n]\n",
                 [(2, "django.contrib.auth"), (3, "shop")]),
                ("LOCAL = [\n    'shop.audit',\n]\nINSTALLED_APPS = ['a'] + LOCAL\n", [(2, "shop.audit"), (4, "a")]),
                ("INSTALLED_APPS = []\nINSTALLED_APPS += ['shop.audit']\n", [(2, "shop.audit")]),
                ("INSTALLED_APPS = []\nif debug:\n    INSTALLED_APPS.append('shop.audit')\n", [(3, "shop.audit")]),
                ("ROOT_URLCONF = 'shop.urls'\n", [(1, "shop.urls")]),
                ("handler404 = 'shop.views.lost'\n", [(1, "shop.views.lost")]),
                ("pytest_plugins = 'shop.fixtures'\n", [(1, "shop.fixtures")]),
                ("pytest_plugins: list = ['shop.fixtures']\n", [(1, "shop.fixtures")]),
                ("WSGI_APPLICATION = 'shop.wsgi.application'\n", [(1, "shop.wsgi.application")]),
                ("@override_settings(ROOT_URLCONF='shop.urls')\nclass Tests: pass\n", [(1, "shop.urls")]),
                ("app = Celery('shop', include=['shop.tasks'])\n", [(1, "shop.tasks")]),
                ("os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'shop.settings')\n", [(1, "shop.settings")]),
                ("os.environ['DJANGO_SETTINGS_MODULE'] = 'shop.settings'\n", [(1, "shop.settings")]),
                ("monkeypatch.setenv('APP_CONFIG_MODULE', 'shop.config')\n", [(1, "shop.config")])):
            with self.subTest(source=source):
                self.assertEqual(self.dotted(source), expected)

    def test_settings_that_ask_first(self):
        for source in ("if find_spec('tools'): INSTALLED_APPS += ['tools']\n",
                       "INSTALLED_APPS += ['tools'] if find_spec('tools') else []\n",
                       "if (BASE / 'tools').is_dir():\n    INSTALLED_APPS += ['tools']\n",
                       "found = os.path.exists('tools')\nif found: INSTALLED_APPS.append('tools')\n",
                       "if not find_spec('tools'): pass\nelse: INSTALLED_APPS += ['tools']\n",
                       "sys.modules['tools'] = fake\nINSTALLED_APPS = ['tools']\n",
                       "sys.modules['tools'] = fake\npatch('tools.clock')\n"):
            with self.subTest(source=source):
                found = [name for name in collect(source).dotted if name.certain]
                self.assertEqual([name.optional for name in found], [True])

    def test_class_paths_in_capital_settings(self):
        source = ("MIDDLEWARE = [\n    'shop.a.First',\n] + [\n    'shop.b.Second',\n]\n"
                  "REST = {'X': ('shop.c.Third',), 'EXCEPTION_HANDLER': 'shop.d.handle'}\n"
                  "LOGGING = {\n    'loggers': {'shop.e.Silent': {}},\n"
                  "    'handlers': {'x': {'class': 'shop.f.Fourth', '()': 'shop.g.make'}},\n}\n"
                  "TEMPLATES = [{'OPTIONS': {'context_processors': ['shop.h.cart']}}]\n"
                  "BACKEND: str = 'shop.i:Fifth'\n")
        self.assertEqual(sorted(self.dotted(source, "shop/settings/base.py")), [
            (2, "shop.a.First"), (4, "shop.b.Second"), (6, "shop.c.Third"), (6, "shop.d.handle"), (9, "shop.f.Fourth"),
            (9, "shop.g.make"), (11, "shop.h.cart"), (12, "shop.i.Fifth")])

    def test_strings_that_only_look_like_class_paths(self):
        for source in ("AUTH_USER_MODEL = 'accounts.User'\n", "names = ['shop.audit.Client']\n",
                       "def f():\n    NAME = 'shop.audit.Client'\n", "LOG = getLogger('shop.audit.Client')\n",
                       "TITLES = ['Shop.Audit', 'shop.audit.CODE', 'see shop.audit.Client', 'shop..Client']\n",
                       "PREFIX = 'shop.' + 'audit.Client'\n", "MOVED = {'shop.audit.Client': 'new name'}\n"):
            with self.subTest(source=source):
                self.assertEqual(self.dotted(source, "config.py"), [])
        self.assertEqual(self.dotted("MOVED = {'shop.old.Cart': 'shop.cart.Cart'}\n", "shop/compat.py"), [])

    def test_entry_points(self):
        source = ("from setuptools import setup\nsetup(\n    entry_points={\n        'console_scripts': [\n"
                  "            'kettle = kettle.console:main',\n            'kettle-gui=kettle.gui:App.run [gui]',\n"
                  "        ],\n        'kettle.plugins': 'tea = kettle.tea',\n    },\n)\n")
        found = collect(source, "setup.py").dotted
        self.assertEqual([name for name in found if name.certain], [
            needs.Dotted(5, "kettle.console.main", "kettle.console:main"),
            needs.Dotted(6, "kettle.gui.App.run", "kettle.gui:App.run"), needs.Dotted(8, "kettle.tea", "kettle.tea")])
        text = 'setup(entry_points="""\n    [console_scripts]\n    kettle = kettle.console:main\n    """)\n'
        self.assertEqual(self.dotted(text, "setup.py"), [(3, "kettle.console.main")])

    def test_guarded(self):
        found, = collect("try:\n    x = import_string('shop.audit')\nexcept ImportError:\n    x = None\n").dotted
        self.assertTrue(found.optional)

    def test_possible_names(self):
        for source, expected in (
                ("tasks = {'nightly': 'shop.audit', 'daily': 'shop.stock.Count'}\n",
                 ["shop.audit", "shop.stock.Count"]),
                ("TASKS = {'nightly': 'shop.audit'}\n", ["shop.audit"]),
                ("run('shop.audit')\n", ["shop.audit"]), ("x = 'shop.audit:app'\n", ["shop.audit:app"]),
                ("include('shop.audit'); x = 'shop.audit'\n", [])):
            with self.subTest(source=source):
                self.assertEqual(self.labels(source), expected)

    def test_labels(self):
        for source in (
                "log = logging.getLogger('shop.audit')", "log = structlog.get_logger('shop.audit')",
                "log.info('shop.audit')", "statsd.incr('shop.audit')", "tracer.start_span(name='shop.audit')",
                "print(_('shop.audit'))", "config = {'loggers': {'shop.audit': {'level': 1}}}", "'''shop.audit'''",
                "def f():\n    'shop.audit'", "x = 'shop.audit.'", "x = 'shop'", "x = 'Shop.Audit'",
                "x = 'shop audit.x'", "x = 'audit.py'", "x = 'shop.html'", "x = 'data.json'", "x = 'example.com'",
                "x = b'shop.audit'", "x = 'shop.3.x'", "import_module('shop.audit')"):
            with self.subTest(source=source):
                self.assertEqual(collect(source + "\n").dotted, ())


class CostTests(PyrefsTests):
    """Code that nobody writes. It must not crash, and take time in proportion to its size."""

    def quick(self, source, limit=3, path="a/b.py"):
        found = pyimports.syntax(source)
        if found:
            start = time.process_time()
            pyrefs.collect(path, source, *found)
            self.assertLess(time.process_time() - start, limit)

    def test_name_with_a_control_character(self):
        source = "import os\nos.system('ls')\nopen(__file__ + 'x')\n"
        for name in "\1\2\3\4":
            self.assertEqual(collect(source, f"a/b{name}.py"), needs.Found())
            self.assertEqual(pyrefs.made(f"a/b{name}.py", source, *pyimports.syntax(source)), (set(), set()))

    def test_long_and_deep_expressions(self):
        for name, source in (
                ("sum", "x = " + " + ".join(["'a'"] * 20_000)), ("names", "x = " + " + ".join(["x"] * 3000)),
                ("calls", "x = a" + ".b()" * 1500), ("attributes", "x = a" + ".b" * 3000),
                ("nots", "x = " + "not " * 1500 + "y"), ("lists", "X = " + "[" * 90 + "'a.b'" + "]" * 90),
                ("lambdas", "x = " + "lambda a: " * 900 + "b"), ("parents", "x = Path(__file__)" + ".parent" * 1500),
                ("slashes", "x = Path(__file__)" + " / 'a'" * 1500),
                ("branches", "if a: pass\n" + "elif b == 'a.b': pass\n" * 1500),
                ("conditions", "x = " + "a if b else " * 900 + "c")):
            for use in ("open(x)", "import_module(x)", "sys.path.append(x)", "patch(x)", "render_template(x)"):
                with self.subTest(name=name, use=use):
                    self.quick(f"from pathlib import Path\n{source}\nHERE = __file__\n{use}\n")

    def test_values_that_multiply(self):
        pairs = "".join(f"x{i} = x{i - 1} + x{i - 1}\n" for i in range(1, 500))
        calls = "".join(f"def f{i}(): return f{i - 1}() + f{i - 1}()\n" for i in range(1, 500))
        choices = "".join(f"c{i} = 'a' if y else 'b'\n" for i in range(500))
        for name, source in (
                ("texts", f"x0 = 'ab'\n{pairs}import_module(x499)\n"),
                ("tuples", f"x0 = ('a',)\n{pairs}import_module(x499)\n"),
                ("calls", f"def f0(): return 'a'\n{calls}import_module(f499())\n"),
                ("choices", choices + "import_module(" + " + ".join(f"c{i}" for i in range(30)) + ")\n"),
                ("joined", choices + "import_module(''.join([" + ", ".join(f"c{i}" for i in range(500)) + "]))\n"),
                ("parameters", "def f(a): import_module(a)\n" + "".join(f"f('m{i}')\n" for i in range(5000))),
                ("cycle", "".join(f"y{i} = y{(i + 1) % 900}\n" for i in range(900)) + "import_module(y0)\n")):
            with self.subTest(name=name):
                self.quick(source)

    def test_many_of_everything(self):
        def fill(line, size=1 << 16):
            return "".join(line.replace("#", str(i)) for i in range(size // (len(line) + 5)))

        start = f"import os, subprocess, sys\nfrom pathlib import Path\n{ANCHOR}"
        for name, source in (
                ("writes", start + fill("open(HERE / 'x#', 'w').write(y)\n") + "open(HERE / 'z')\n"),
                ("unknown writes", start + fill("open(HERE / f'{y}#', 'w')\n") + "open(HERE / 'z')\n"),
                ("same name", start + fill("def f#(path=HERE): open(path)\n")),
                ("helpers", start + "def f0(p): open(HERE / p)\n" + fill("def f#(p): return f0(p)\n")),
                ("handlers", start + fill("try: open(HERE / 'x#')\nexcept OSError: pass\n")),
                ("attributes", start + "class A:\n" + fill(" def f#(self): self.a# = open(self.a1)\n")),
                ("loops", start + fill("for n in ('a', 'b'): import_module('p.' + n + '#')\n")),
                ("conditions", start + fill("for n in y:\n  if n: import_module('p#' + n)\n")),
                ("table", "T = {" + fill("'k#': 'p.m#',\n") + "}\ndef f(k): import_module(T[k])\n"),
                ("lookups", "T = {" + fill("'k#': 'p.m#',\n") + "}\n" + fill("import_module(T[k#])\n")),
                ("programs", start + fill("subprocess.run([sys.executable, 'x#.py'])\n")),
                ("templates", fill("render(request, 'x#.html')\n")), ("labels", fill("f('a.b#')\n")),
                ("class paths", "APPS = [" + fill("'a.b#.C',\n") + "]\n"),
                ("apps", "INSTALLED_APPS = [" + fill("'a.b#',\n") + "]\n"), ("targets", fill("A# = ") + "'a.b.C'\n"),
                ("uses and calls", "def f(p='a'):\n" + " import_module(p)\n" * 4000 + "f()\n" * 8000),
                ("bindings and uses", "for x in y:\n" + " x=1\n" * 9000 + " open(x)\n" * 9000),
                ("targets and values", "INSTALLED_APPS = " * 9000 + "[" + "'a'," * 900 + "]\n"),
                ("long command lines", start + "subprocess.run(['x'])\nA = 'npm " + "a" * 900 + "'\nB = [" + "A, " * 10 + "]\nC = ["
                                       + "*B, " * 90 + "]\n" + "run({'k': C})\n" * 300)):
            with self.subTest(name=name):
                self.quick(source)
        self.quick("A = " * 9000 + "[" + "1," * 9000 + "]\n", path="a/settings.py")
        self.quick(start + "".join(f"open(HERE / 'x')\nreport(HERE / 'x', {i})\n" for i in range(3000)))
        self.quick(start + fill("a# = HERE / 'x#'\n", 1 << 19) + "open(a1)\n", 5)
        self.quick(start + fill("open(HERE / 'x#').read()\n", 1 << 19), 5)

    def test_very_long_texts(self):
        size = 1 << 20
        for name, source in (
                ("name", "X = '" + "a." * (size // 2) + "'\n"),
                ("argument", "import_module('%s' % '" + "a" * size + "')\n"),
                ("braces", "import_module('" + "{" * (size // 2) + "'.format(x))\n"),
                ("spaces", "setup(entry_points='a = b" + " " * size + "!')\n")):
            with self.subTest(name=name):
                self.quick(source)
        self.quick("X = {'class': 'a.b." + "Aa" * (size // 16) + "!'}\n", path="a/settings.py")

    def test_nothing_is_reported_after_too_much_work(self):
        source = f"{COMMON}{ANCHOR}open(HERE / 'a.sql')\nimport_module('shop.' + 'audit')\n"
        self.assertEqual(len(collect(source).files), 1)
        with mock.patch.object(pyrefs, "_MOST_WORK", 50):
            self.assertEqual(collect(source), needs.Found())


if __name__ == "__main__":
    unittest.main()
