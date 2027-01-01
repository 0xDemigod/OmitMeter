"""Members and signatures that Python modules define and use. Nothing here needs Git."""
import itertools
from pathlib import Path
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pyimports
import pymembers

CLIENT = "class Client:\n    def fetch(self, url):\n        return url\n"
DATA = "from dataclasses import dataclass, field, InitVar, KW_ONLY\nfrom typing import ClassVar\n\n\n@dataclass\n"


def members(text):
    return pymembers.collect(*pyimports.syntax(text))


class Repository:
    """Modules by path, imported from the root."""

    def __init__(self, files):
        self.files = files
        self.members = {path: None if text is None else members(text) for path, text in files.items()}
        self.lookup = pymembers.Lookup(self.members.get, self.target)

    def target(self, importer, level, module):
        folders = importer.split("/")[:-level] if level else []
        stem = "/".join(folders + module.split(".")).rstrip("/")
        return next((path for path in (stem + "/__init__.py", stem + ".py") if path in self.files), None)

    def all(self, path):
        return [(use, self.lookup.answer(path, use)) for use in self.members[path].uses]

    def answers(self, path):
        return {use.what: answer for use, answer in self.all(path)}


class MemberCase(unittest.TestCase):
    def uses(self, text):
        return [(use.line, use.what) for use in members(text).uses]

    def each(self, cases, check):
        for case in cases:
            with self.subTest(case=case):
                check(*case) if isinstance(case, tuple) else check(case)

    def problem(self, source, use, what=None):
        """What is wrong with the last use in `use`, when `source` is client.py."""
        answers = Repository({"client.py": source, "app.py": use}).answers("app.py")
        path, problem = answers[what] if what else list(answers.values())[-1]
        self.assertIn(path, ("client.py", None))
        return problem


class UseTests(MemberCase):
    def test_receivers_that_are_certain(self):
        start = "from client import Client\n"
        self.each((
            (start + "Client.pages('u')\n", 2),
            (start + "Client().pages('u')\n", 2),
            (start + "c = Client()\nc.pages('u')\n", 3),
            (start + "c = None\nc = Client()\nc.pages('u')\n", 4),
            (start + "def f():\n    c = Client(1)\n    c.pages('u')\n", 4),
            (start + "def f(c=None):\n    d = c or Client()\n    d.pages('u')\n", 4),
            (start + "def f(c=None):\n    c = c or Client()\n    return c\ndef g(c: Client):\n    c.pages('u')\n", 6),
            (start + "def f(c=None):\n    d = c if c is not None else Client()\n    d.pages('u')\n", 4),
            (start + "def f(c: Client, *rest):\n    c.pages('u')\n", 3),
            (start + "def f(c: 'Client'):\n    c.pages('u')\n", 3),
            (start + "def f(c: Client | None = None):\n    c.pages('u')\n", 3),
            (start + "from typing import Optional\ndef f(c: Optional[Client]):\n    c.pages('u')\n", 4),
            (start + "import typing as t\ndef f(c: t.Annotated[Client, 'x']):\n    c.pages('u')\n", 4),
            (start + "from typing import Union\ndef f(c: 'Union[Client, None]'):\n    c.pages('u')\n", 4),
            (start + "def f(c: Client[int]):\n    c.pages('u')\n", 3),
            (start + "def f(c: 'Client[int, str] | None'):\n    c.pages('u')\n", 3),
            (start + "from typing import Optional\ndef f(c: Optional[Client[int]]):\n    c.pages('u')\n", 4),
            (start + "def f(make):\n    c: Client = make()\n    c.pages('u')\n", 4),
            (start + "async def f():\n    if (c := Client()):\n        await c.pages('u')\n", 4),
            (start + "def f():\n    c = Client()\n    def g():\n        return [c.pages(u) for u in 'u']\n", 5),
            ("def f():\n    from client import Client\n    Client().pages('u')\n", 3),
            ("from client import Client as C\nC().pages('u')\n", 2),
        ), lambda text, line: self.assertIn((line, "calls 'Client.pages'"), self.uses(text)))

    def test_imported_modules(self):
        self.each((
            ("from web import client\nclient.ping('a')\n", "calls 'client.ping'"),
            ("import web.client\nweb.client.ping('a')\n", "calls 'ping'"),
            ("import web.client as c\nc.ping('a')\n", "calls 'ping'"),
            ("import web.client as c\nc.Client().pages()\n", "calls 'Client.pages'"),
            ("import web.client\nimport web.log\nweb.client.Client.size\n", "uses 'Client.size'"),
            ("from web import client\nc = client.Client()\nc.size\n", "uses 'Client.size'"),
            ("from .client import ping\nping('a')\n", "calls 'ping'"),
        ), lambda text, what: self.assertIn(what, [use.what for use in members(text).uses]))

    def test_attributes_of_self(self):
        start = "from client import Client\nclass Spider:\n"
        setup = "    def __init__(self, c: Client, d, e=None):\n"
        run = "    def run(self):\n        self.c.pages('u')\n"
        found = (0, "client", "Client"), "pages"
        self.each((
            (start + setup + "        self.c = Client()\n" + run, True),
            (start + setup + "        self.c = c\n" + run, True),
            (start + setup + "        self.c = e or Client()\n" + run, True),
            (start + setup + "        self.c: Client = d\n" + run, True),
            (start + "    c: Client\n" + run, True),
            (start + "    c: 'Client' = None\n" + run, True),
            (start + "    c = None\n" + setup + "        self.c = None\n" + run + "        self.c = Client()\n", True),
            (start + setup + "        self.c = d\n" + run, False),
            (start + setup + "        self.c = Client()\n        self.c = d\n" + run, False),
            (start + setup + "        self.c = Client()\n" + run + "def f(x):\n    x.c = 1\n", False),
            (start + "    c = Client()\n" + run, False),
            (start + setup + "        self.c, self.d = Client(), 1\n" + run, False),
            (start + setup + "        self.c = c\n        assert isinstance(self.c, d)\n" + run, False),
            (start + "    @property\n    def c(self):\n        return Client()\n" + run, False),
        ), lambda text, expected: self.assertEqual(
            expected, found in [(use.owners[0], use.member) for use in members(text).uses]))

    def test_members_of_imported_bases(self):
        start = "from client import Client\nfrom base import Base\nclass Cached(Client, Base):\n"
        owners = (0, "client", "Client"), (0, "base", "Base")
        self.each((
            (start + "    def run(self):\n        self.pages('u')\n", owners),
            (start + "    @classmethod\n    def run(cls):\n        cls.pages('u')\n", owners),
            (start + "    def pages(self, u):\n        return super().pages(u)\n", owners),
            (start + "    def pages(self, u):\n        return super(Cached, self).pages(u)\n", owners),
            (start + "    def run(self):\n        return [self.pages(u) for u in 'u']\n", owners),
            (start.replace("Client,", "Client[int],") + "    def run(self):\n        self.pages('u')\n", owners),
            (start + "    pass\nclass More(Cached):\n    def run(self):\n        self.pages('u')\n", owners),
            (start + "    pass\nclass More(Cached, Exception):\n    def run(self):\n        self.pages('u')\n",
             (*owners, (0, "builtins", "Exception"))),
            (start + "    def pages(self, u):\n        pass\n    def run(self):\n        self.pages('u')\n", None),
            (start + "    pages = None\n    def run(self):\n        self.pages('u')\n", None),
            (start + "    def run(self):\n        self.pages = 1\n        self.pages('u')\n", None),
            (start + "    def run(self):\n        setattr(self, 'pages', 1)\n        self.pages('u')\n", None),
            (start + "    def run(self, **kw):\n        self.__dict__.update(kw)\n        self.pages('u')\n", None),
            (start + "    def __getattr__(self, name):\n        return self.pages('u')\n", None),
            (start + "    def run(self):\n        self.pages('u')\nCached.pages = print\n", None),
            (start + "    def pages(self, u):\n        pass\nclass More(Cached):\n    def run(self):\n"
                     "        self.pages('u')\n", None),
            (start + "    def run(self):\n        self.pages('u')\nclass More(Cached):\n    def pages(self, u):\n"
                     "        pass\n", None),
            (start + "    @staticmethod\n    def run(self):\n        self.pages('u')\n", None),
            (start.replace("Base)", "make())") + "    def run(self):\n        self.pages('u')\n", None),
            (start.replace("Base)", "Base, metaclass=Meta)") + "    def run(self):\n        self.pages('u')\n", None),
            (start.replace("class", "@extend\nclass") + "    def run(self):\n        self.pages('u')\n", None),
            ("class Own:\n    def run(self):\n        self.pages('u')\n", None),
            ("class Own(Exception):\n    def run(self):\n        self.pages('u')\n", None),
            ("class A(B):\n    def run(self):\n        self.pages()\nclass B(A):\n    pass\n", None),
        ), lambda text, expected: self.assertEqual(
            expected, next((use.owners for use in members(text).uses if use.member == "pages"), None)))

    def test_uses_that_are_left_out(self):
        start = "from client import Client, other\n"
        self.each((
            start + "def f(c):\n    c.pages('u')\n",
            start + "c = other\nc = Client()\nc.pages('u')\n",
            start + "def f(c: Client):\n    c = other()\n    c.pages('u')\n",
            start + "def f(c: Client):\n    for c in other:\n        c.pages('u')\n",
            start + "def f(c: Client | other):\n    c.pages('u')\n",
            start + "def f(c: type[Client]):\n    c.pages('u')\n",
            start + "def f(c: list[Client], *d: Client):\n    c.pages('u')\n    d.pages('u')\n",
            start + "def f(c: 'not an annotation'):\n    c.pages('u')\n",
            start + "def f():\n    c = Client() if other else other()\n    c.pages('u')\n",
            start + "def f():\n    c = other() or Client()\n    c.pages('u')\n",
            start + "def f(c: Client):\n    d = c if other else c.inner\n    d.pages('u')\n",
            start + "def f(c: Client):\n    if isinstance(c, other):\n        c.pages('u')\n",
            start + "with Client() as c:\n    c.pages('u')\n",
            start + "c = Client\nc = c()\nc.pages('u')\n",
            start + "c = Client()\nc.pages = print\nc.pages('u')\n",
            start + "c = Client()\nsetattr(c, 'pages', print)\nc.pages('u')\n",
            start + "c = Client()\nsetattr(c, other, print)\nc.pages('u')\n",
            start + "def f(c: Client):\n    c.__dict__.update(other)\n    c.pages('u')\n",
            start + "class Own(Client):\n    def run(self):\n        self.pages()\ndef f(c: Client):\n    setattr(c, other, 1)\n",
            "import client\nclient.pages = print\nclient.pages('u')\n",
            "import client\nsetattr(client, name, print)\nclient.pages('u')\n",
            start + "def f():\n    c = Client()\n    def g(c):\n        c.pages('u')\n",
            start + "def f():\n    c = Client()\n    def g():\n        nonlocal c\n        c = 1\n    c.pages('u')\n",
            start + "def f():\n    global c\n    c = Client()\ndef g():\n    c.pages('u')\n",
            start + "a = b\nb = a\na.pages('u')\n",
            "try:\n    from fast import Client\nexcept ImportError:\n    from slow import Client\n"
            "Client().pages('u')\n",
            "class Client:\n    pass\nClient().pages('u')\n",
            "from client import *\nClient().pages('u')\n",
        ), lambda text: self.assertEqual([what for _, what in self.uses(text) if "pages" in what], []))

    def test_dunder_names_and_builtins(self):
        self.assertEqual(self.uses("from client import Client\ndef f(c: Client, s: str):\n    print(c.__dict__, "
                                   "Client.__name__, s.upper())\n"), [])

    def test_attribute_of_another_class_with_the_same_name(self):
        text = ("from client import Order\nclass Line:\n    def __init__(self, order: Order):\n"
                "        self.currency = order.currency\n")
        self.each((
            ("Line:", True), ("Line(Thread):", True), ("Line(Thread, OSError):", True), ("Line(Exception):", True),
            ("Line(Order):", False), ("Line(Thread, Order):", False), ("Line(Order[int]):", False),
            ("Line(make()):", False), ("Line(Thread, make()):", False), ("Line(Thread, Unknown):", False),
            ("Part(Order):\n    pass\nclass Line(Part):", False), ("Part(Thread):\n    pass\nclass Line(Part):", True),
        ), lambda head, expected: self.assertEqual(
            [what for _, what in self.uses("from threading import Thread\n" + text.replace("Line:", head))],
            ["uses 'Order.currency'"] if expected else []))

    def test_handled_failures_are_optional(self):
        start = "from client import Client, ping\nc = Client()\n"
        self.each((
            ("c.pages('u')\n", False),
            ("try:\n    c.pages('u')\nexcept AttributeError:\n    pass\n", True),
            ("try:\n    c.pages('u')\nexcept (KeyError, TypeError):\n    pass\n", True),
            ("try:\n    c.pages('u')\nexcept:\n    pass\n", True),
            ("try:\n    if c:\n        c.pages('u')\nexcept Exception as error:\n    print(error)\n", True),
            ("try:\n    c.pages('u')\nexcept Exception:\n    print()\n    raise\n", False),
            ("try:\n    c.pages('u')\nexcept KeyError:\n    pass\n", False),
            ("try:\n    pass\nexcept Exception:\n    c.pages('u')\n", False),
            ("with suppress(AttributeError):\n    c.pages('u')\n", True),
            ("with open('x') as x:\n    c.pages('u')\n", False),
            ("if hasattr(c, 'pages'):\n    c.pages('u')\n", True),
            ("print(getattr(c, 'pages', None))\nc.pages('u')\n", True),
            ("try:\n    c.pages('u')\nexcept AttributeError:\n    c.pages('u')\n", False),
            ("case.assertRaises(AttributeError, lambda: c.pages('u'))\n", True),
            ("case.assertRaisesRegex(AttributeError, 'pages', lambda: [c.pages(u) for u in 'u'])\n", True),
            ("raises((KeyError, TypeError), lambda: c.pages('u'))\n", True),
            ("def call():\n    c.pages('u')\ncase.assertRaises(AttributeError, call)\n", True),
            ("case.assertRaises(ValueError, lambda: c.pages('u'))\n", False),
            ("case.assertRaises(AttributeError, c.pages('u'))\n", False),
            ("case.assertEqual(AttributeError, lambda: c.pages('u'))\n", False),
            ("def call():\n    c.pages('u')\ncase.assertRaises(ValueError, call)\n", False),
            ("case.assertRaises(AttributeError, lambda: c.pages('u'))\nc.pages('u')\n", False),
        ), lambda text, optional: self.assertEqual(
            [use.optional for use in members(start + text).uses if use.member == "pages"], [optional]))

    def test_each_use_is_listed_once(self):
        text = ("from client import Client\nc = Client()\nc.pages(1)\nc.pages(2)\nc.pages(a=1, b=2)\nc.pages\n"
                "c.pages(*c.size, **c.size)\n")
        self.assertEqual(sorted(self.uses(text)), [
            (2, "calls 'Client'"), (3, "calls 'Client.pages'"), (5, "calls 'Client.pages'"),
            (6, "uses 'Client.pages'"), (7, "calls 'Client.pages'"), (7, "uses 'Client.size'")])


class MemberTests(MemberCase):
    """Does a class certainly have, or certainly lack, a member?"""
    USE = "from client import Client\n\n\ndef f(c: Client):\n    return c.pages\n"

    def member(self, source, expected, use=USE):
        self.assertEqual(self.problem(source, use), expected)

    def test_members_that_exist(self):
        self.each((
            "class Client:\n    def pages(self): pass\n",
            "class Client:\n    pages = 1\n",
            "class Client:\n    pages: int\n",
            "class Client:\n    a, (pages, *b) = 1, (2, 3)\n",
            "class Client:\n    if 1:\n        pages = 1\n",
            "class Client:\n    class pages: pass\n",
            "class Client:\n    from other import pages\n",
            "class Client:\n    @make\n    def pages(self): pass\n",
            "class Client:\n    def set(self):\n        self.pages = 1\n",
            "class Client:\n    def set(me, x):\n        x, me.pages = x\n",
            "class Client:\n    def set(self):\n        self.pages: int = 1\n",
            "class Client:\n    def set(self):\n        self.pages += 1\n",
            "class Client:\n    def set(self):\n        with open(self) as self.pages: pass\n",
            "class Client:\n    def set(self):\n        for self.pages in self: pass\n",
            "class Client:\n    def set(self):\n        def inner():\n            self.pages = 1\n",
            "class Client:\n    @classmethod\n    def set(cls):\n        cls.pages = 1\n",
            "class Client:\n    def set(self):\n        object.__setattr__(self, 'pages', 1)\n",
            "class Client:\n    __slots__ = 'size', 'pages'\n",
            "class Client:\n    __slots__ = {'pages': 'How many'}\n",
            "class Client:\n    pass\nClient.pages = 1\n",
            "class Client:\n    pass\nsetattr(Client, 'pages', 1)\n",
            "class Base:\n    pages = 1\nclass Middle(Base): pass\nclass Client(Middle, outside): pass\n",
            "if 1:\n    class Client:\n        pages = 1\n",
            "class Base:\n    def pages(self): pass\n@extend\nclass Client(Base): pass\n",
        ), lambda source: self.member(source, ""))

    def test_members_that_do_not_exist(self):
        self.each((
            CLIENT,
            "class Client(object):\n    'Counts pages.'\n",
            "class Base: pass\nclass Client(Base): pass\n",
            "from abc import ABC, abstractmethod\nclass Client(ABC):\n    @abstractmethod\n    def fetch(self): pass\n",
            "import abc\nclass Client(metaclass=abc.ABCMeta): pass\n",
            "from typing import Generic, TypeVar\nT = TypeVar('T')\nclass Client(Generic[T]): pass\n",
            "import typing_extensions as t\nclass Client(t.Protocol): pass\n",
            "import typing_extensions\nclass Client(typing_extensions.Protocol): pass\n",
            "class Client(ValueError): pass\n",
            "class Client(dict): pass\n",
            "from typing import NamedTuple\nclass Client(NamedTuple):\n    size: int\n",
            "from typing import Generic, TypeVar\nT = TypeVar('T')\nclass Base(Generic[T]): pass\n"
            "class Client(Base[int]): pass\n",
            "class Client(dict[str, int]): pass\n",
            "class Outer:\n    class Base: pass\nclass Client(Outer.Base): pass\n",
            DATA + "class Client:\n    size: int\n",
            "import dataclasses\n@dataclasses.dataclass(frozen=True)\nclass Client:\n    size: int\n",
            "from functools import total_ordering\n@total_ordering\nclass Client: pass\n",
            "import attr\n@attr.s(auto_attribs=True)\nclass Client:\n    size: int\n",
            "from attrs import define\n@define\nclass Client:\n    size: int\n",
            "class Client:\n    def size(self):\n        return self.pages\n",
            "class Client:\n    def size(self, pages):\n        pages = 1\n",
            "def pages(): pass\nclass Client: pass\n",
            "class Client: pass\nprint(Client)\n",
            "class Client: pass\nclass Other:\n    def set(self, k):\n        setattr(self, k, 1)\n",
            "class Client: pass\nclass Other:\n    @classmethod\n    def load(cls, k):\n        new = cls()\n"
            "        setattr(new, k, 1)\n",
            "class Client: pass\nclass Other: pass\ndef fill(c: Other, kw):\n    c.__dict__.update(kw)\n",
            "from outside import Row\nclass Client: pass\ndef fill(r: Row, k):\n    setattr(r, k, 1)\n",
            "from outside import Row\nclass Client: pass\nrow = Row()\nvars(row).update(a=1)\n",
            "import outside\nclass Client: pass\nsetattr(outside, NAME, 1)\n",
            "class Client: pass\ndef same(a, b):\n    return a.__dict__ == b.__dict__\n",
            "class Client: pass\ndef show(a):\n    print(vars(a), a.__dict__.items(), a.__dict__['b'])\n",
            "class Client: pass\nshow = lambda a: a.__dict__\n",
            "class Client: pass\nregister(outside)\n",
        ), lambda source: self.member(source, "has no 'pages'"))

    def test_members_that_cannot_be_known(self):
        self.each((
            "from outside import Base\nclass Client(Base): pass\n",
            "class Client(Base): pass\n",
            "from base import *\nclass Client(Exception): pass\n",
            "class Client(make()): pass\n",
            "class Client(*bases): pass\n",
            "from base import Base\nclass Client(Base[int]): pass\n",
            "from typing import Dict\nclass Client(Dict[str, int]): pass\n",
            "rows = [1]\nclass Client(rows[0]): pass\n",
            "class Outer:\n    class Base: pass\n    Base = make()\nclass Client(Outer.Base): pass\n",
            "class Client(metaclass=Meta): pass\n",
            "class Client(**options): pass\n",
            "@extend\nclass Client: pass\n",
            "from pydantic.dataclasses import dataclass\n@dataclass\nclass Client: pass\n",
            "class Client:\n    def __getattr__(self, name): pass\n",
            "class Client:\n    def __getattribute__(self, name): pass\n",
            "class Base:\n    __getattr__ = make()\nclass Client(Base): pass\n",
            "class Client:\n    def set(self, **kw):\n        for k in kw:\n            setattr(self, k, 1)\n",
            "class Client:\n    def set(self, k):\n        object.__setattr__(self, k, 1)\n",
            "class Client:\n    def set(self, k):\n        self.__setattr__(k, 1)\n",
            "class Client:\n    def set(self, k):\n        super().__setattr__(k, 1)\n",
            "class Client:\n    def set(self, kw):\n        self.__dict__.update(kw)\n",
            "class Client:\n    def set(self, kw):\n        self.__dict__ = kw\n",
            "class Client:\n    def set(self, k):\n        self.__dict__[k] = 1\n",
            "class Client:\n    def set(self, k):\n        vars(self)[k] = 1\n",
            "class Client:\n    def set(self, load):\n        load(self.__dict__)\n",
            "class Client:\n    def set(self):\n        type(self).pages = 1\n",
            "class Client:\n    def set(self, kind):\n        self.__class__ = kind\n",
            "class Client:\n    @classmethod\n    def load(cls, kw):\n        new = cls()\n        for k in kw:\n"
            "            setattr(new, k, 1)\n        return new\n",
            "class Client:\n    def copy(self, kw):\n        new = Client()\n        new.__dict__.update(kw)\n",
            "class Client:\n    def copy(self, load):\n        new = Client()\n        load(new.__dict__)\n",
            "class Client:\n    def copy(self, k):\n        new = self or Client()\n        setattr(new, k, 1)\n",
            "class Client:\n    def __new__(cls, k):\n        new = super().__new__(cls)\n        setattr(new, k, 1)\n",
            "from copy import copy\nclass Client:\n    def copy(self, k):\n        new = copy(self)\n"
            "        setattr(new, k, 1)\n",
            "class Client:\n    def set(self, k):\n        setattr(type(self), k, 1)\n",
            "class Client: pass\ndef fill(c: Client, k):\n    setattr(c, k, 1)\n",
            "class Client: pass\ndef fill(c: 'Client | None', k):\n    object.__setattr__(c, k, 1)\n",
            "class Client: pass\ndef fill(c, k):\n    setattr(c, k, 1)\n",
            "class Client: pass\ndef fill(c, pair):\n    setattr(c, *pair)\n",
            "class Client: pass\ndef fill(c, k):\n    c.__setattr__(k, 1)\n",
            "class Client: pass\ndef fill(c, k):\n    c.__dict__[k] = 1\n",
            "class Client: pass\ndef fill(c, kw):\n    c.__dict__ = kw\n",
            "class Client: pass\ndef fill(c, kw):\n    c.__dict__ |= kw\n",
            "class Client: pass\ndef fill(c, k):\n    c.__dict__.setdefault(k, 1)\n",
            "class Client: pass\ndef fill(c, kw):\n    vars(c).update(kw)\n",
            "class Client: pass\ndef fill(c, kind):\n    c.__class__ = kind\n",
            "from typing import Any\nclass Client: pass\ndef fill(c: Any, k):\n    setattr(c, k, 1)\n",
            "from typing import TypeVar\nT = TypeVar('T')\nclass Client: pass\ndef fill(c: T, k):\n    setattr(c, k, 1)\n",
            "class Base: pass\nclass Client(Base): pass\ndef fill(c: Base, k):\n    setattr(c, k, 1)\n",
            "from outside import current\nclass Client: pass\nsetattr(current, NAME, 1)\n",
            "class Client:\n    __slots__ = NAMES\n",
            "class Client:\n    __slots__ = ('size', *NAMES)\n",
            "class Client:\n    locals()['pag' + 'es'] = 1\n",
            "class Client: pass\nfor name in NAMES:\n    setattr(Client, name, 1)\n",
            "class Client: pass\ndef make():\n    c = Client()\n    c.pages = 1\n    return c\n",
            "class Client: pass\nregister(Client)\n",
            "class Client: pass\nClient = wrap(Client)\n",
            "if 1:\n    class Client: pass\nelse:\n    class Client: pass\n",
            "try:\n    from fast import Client\nexcept ImportError:\n    class Client: pass\n",
            "class Client: pass\ndel Client\n",
            "class Client: pass\ndef f():\n    global Client\n    Client = 1\n",
            "def Client(): pass\n",
            "Client = make()\n",
            "class Client(Client): pass\n",
            "class Client(Other): pass\nclass Other(Client): pass\n",
        ), lambda source: self.member(source, None))

    def test_attributes_of_well_known_bases(self):
        enum = "import enum\nclass Client(enum.%s):\n    A = 1\n"
        django = "from django.db import models\nclass Client(models.%s):\n    A = 'a'\n"
        self.each((
            (enum % "Enum", "value", ""), (enum % "Enum", "A", ""), (enum % "Enum", "B", "has no 'B'"),
            (enum % "Enum", "upper", "has no 'upper'"),
            (enum % "Enum", "_missing_", None), (enum % "Enum", "mro", None),
            (enum % "IntEnum", "bit_length", ""), (enum % "StrEnum", "upper", ""), (enum % "OtherEnum", "B", None),
            (django % "TextChoices", "choices", ""), (django % "TextChoices", "B", "has no 'B'"),
            (django % "Model", "B", None),
            ("class Client(OSError): pass\n", "errno", ""), ("class Client(OSError): pass\n", "code", "has no 'code'"),
            ("from abc import ABC\nclass Client(ABC): pass\n", "register", None),
            ("from typing import NamedTuple\nclass Client(NamedTuple):\n    a: int\n", "_replace", ""),
        ), lambda source, name, expected: self.member(source, expected, f"from client import Client\nClient.{name}\n"))

    def test_file_of_a_member_that_an_outside_base_supplies(self):
        found = Repository({"client.py": "class Client(dict): pass\n",
                            "app.py": "from client import Client\nClient.get\n"})
        self.assertEqual(found.answers("app.py"), {"uses 'Client.get'": ("client.py", "")})


class CallTests(MemberCase):
    def call(self, source, text, expected):
        use = f"import client\nc = client.C()\n{text}\n"
        answers = Repository({"client.py": source, "app.py": use}).answers("app.py")
        self.assertEqual([problem for what, (_, problem) in answers.items() if what != "calls 'C'"], [expected])

    def test_functions(self):
        one, two = "takes 1 positional argument, not 2", "takes 2 positional arguments, not 3"
        self.each((
            ("host", "1", ""), ("host", "host=1", ""), ("host", "", "needs 'host'"), ("host", "1, 2", one),
            ("host", "1, timeout=2", "does not take 'timeout'"), ("host", "1, host=2", "gets 'host' twice"),
            ("host, port=1", "1, 2, 3", two), ("", "1", "takes 0 positional arguments, not 1"),
            ("host, /", "host=1", "does not take 'host'"), ("host, /, **rest", "1, host=1", ""),
            ("host, *, port", "1, 2", one), ("host, *, port", "1", "needs 'port'"),
            ("host, *, port=1", "1, port=2", ""),
            ("*hosts", "1, 2, 3", ""), ("*hosts", "hosts=1", "does not take 'hosts'"),
            ("host, **options", "1, timeout=2", ""), ("host, **options", "timeout=2", "needs 'host'"),
            ("host, port", "*x", None), ("host, port", "1, 2, 3, *x", two), ("host, *, port", "*x", "needs 'port'"),
            ("host, port", "*x, timeout=1", "does not take 'timeout'"), ("host, /, port", "**x", "needs 'host'"),
            ("host, port", "**x", None), ("host", "1, **x", None), ("*hosts, **options", "1, *x, **y", ""),
            ("host=1, *hosts", "*x", ""), ("host=1, *hosts", "*x, host=1", None),
        ), lambda parameters, given, expected: self.call(
            f"class C: pass\ndef f({parameters}): pass\n", f"client.f({given})", expected))

    def test_definitions_that_cannot_be_known(self):
        known = "takes 1 positional argument, not 2"
        self.each((
            ("@wrap\ndef f(a): pass\n", None),
            ("import functools\n@functools.lru_cache(maxsize=1)\ndef f(a): pass\n", known),
            ("from contextlib import contextmanager as manager\n@manager\ndef f(a): pass\n", known),
            ("from .tools import cache\n@cache\ndef f(a): pass\n", None),
            ("from typing import overload\n@overload\ndef f(a, b, c): pass\ndef f(a): pass\n", known),
            ("if 1:\n    def f(a): pass\nelse:\n    def f(a, b): pass\n", ""),
            ("if 1:\n    def f(a): pass\nelse:\n    def f(): pass\n", "takes 0 positional arguments, not 2"),
            ("def f(a): pass\nf = wrap(f)\n", None),
            ("try:\n    from fast import f\nexcept ImportError:\n    def f(a): pass\n", None),
            ("f = lambda a: a\n", None),
            ("async def f(a): pass\n", known),
        ), lambda source, expected: self.call("class C: pass\n" + source, "client.f(1, 2)", expected))

    def test_methods(self):
        one = "takes 1 positional argument, not 2"
        method, static = "def m(self, a): pass", "@staticmethod\n    def m(a): pass"
        on_class = "@classmethod\n    def m(cls, a): pass"
        self.each((
            (method, "c.m(1)", ""), (method, "c.m(1, 2)", one), (method, "client.C.m(1, 2)", None),
            (method, "c.m(1, self=2)", "gets 'self' twice"),
            (on_class, "c.m(1, 2)", one), (on_class, "client.C.m(1, 2)", one),
            (static, "c.m(1, 2)", one), (static, "client.C.m(1, 2)", one),
            ("@property\n    def m(self): pass", "c.m(1, 2)", None), ("def m(*a): pass", "c.m(1, 2)", None),
            ("def m(): pass", "c.m()", None), ("m = print", "c.m(1, 2)", None), ("class m: pass", "c.m(1, 2)", None),
            (method + "\n    def n(self):\n        self.m = print", "c.m(1, 2)", None),
            (method + "\n    def __getattr__(self, n): pass", "c.m(1, 2)", one),
            (method + "\n    def __getattribute__(self, n): pass", "c.m(1, 2)", None),
            ("def n(self): pass", "c.m(1, 2)", "has no 'm'"),
        ), lambda body, text, expected: self.call(f"class C:\n    {body}\n", text, expected))

    def test_method_resolution_order(self):
        source = ("class Top:\n    def m(self): pass\n    def t(self): pass\nclass A(Top):\n    def n(self): pass\n"
                  "class B(Top):\n    def m(self, a): pass\n    def n(self, a): pass\n")
        none = "takes 0 positional arguments, not 1"
        self.each((
            ("A, B", "c.m(1)", ""), ("A, B", "c.n(1)", none), ("Top, A", "c.n(1)", None),
            ("A, outside", "c.n(1)", none), ("A, outside", "c.m(1)", None), ("A, outside", "c.t", ""),
            ("outside, A", "c.n(1)", None),
        ), lambda bases, use, expected: self.call(f"{source}class C({bases}): pass\n", use, expected))


class ConstructorTests(MemberCase):
    def construct(self, source, given, expected):
        self.assertEqual(self.problem(source, f"from client import C\nC({given})\n"), expected)

    def test_classes(self):
        init, empty = "class C:\n    def __init__(self, a, b=1): pass\n", "class C: pass\n"
        two, none = "takes 2 positional arguments, not 3", "takes 0 positional arguments, not 1"
        self.each((
            (init, "1", ""), (init, "1, c=2", "does not take 'c'"), (init, "", "needs 'a'"),
            (init.replace("C:", "C(outside):"), "1, 2, 3", two), (init.replace("C:", "C(Exception):"), "1, 2, 3", two),
            (init.replace("C:", "C(int):"), "1, 2, 3", None), (init.replace("C:", "C(metaclass=M):"), "1, 2, 3", None),
            ("import enum\n" + init.replace("C:", "C(enum.Enum):"), "1, 2, 3", None),
            (init + "C.__init__ = print\n", "1, 2, 3", None),
            (init.replace("    def", "    @wrap\n    def"), "1, 2, 3", None),
            (init + "    def __new__(cls, *a): pass\n", "1, 2, 3", None),
            (init.replace("C", "Base") + "class C(Base): pass\n", "1, 2, 3", two),
            (empty, "", ""), (empty, "1", none), (empty, "a=1", "does not take 'a'"), (empty, "*x", None),
            ("class C(object): pass\n", "1", none), ("class C(Exception): pass\n", "1, 2, 3", None),
            ("class C(outside): pass\n", "1", None), ("@wrap\n" + empty, "1", None),
            ("class C:\n    def __getattr__(self, n): pass\n", "1", none),
        ), self.construct)

    def test_dataclass_fields(self):
        two = DATA + "class C:\n    a: int\n    b: int = 1\n"
        three, none = "takes 2 positional arguments, not 3", "takes 0 positional arguments, not 1"
        no_c = "does not take 'c'"

        def options(text):
            return two.replace("dataclass\nclass", f"dataclass({text})\nclass")
        self.each((
            (two, "1", ""), (two, "1, 2", ""), (two, "b=2, a=1", ""),
            (two, "", "needs 'a'"), (two, "1, c=2", no_c), (two, "1, 2, 3", three),
            (two + "    c: list = field(default_factory=list)\n", "1, c=2", ""),
            (two + "    c: int = field(default=1, init=False)\n", "1, c=2", no_c),
            (two + "    c: ClassVar[int] = 1\n", "1, c=2", no_c),
            (two + "    c: 'ClassVar[int]' = 1\n", "1, c=2", no_c),
            (two + "    c: InitVar[int] = 1\n", "1, c=2", ""),
            (two + "    c: int = field(kw_only=True)\n", "1", "needs 'c'"),
            (two + "    _: KW_ONLY\n    c: int = 1\n", "1, 2, 3", three),
            (two + "    c: int = field(**options)\n", "1, c=2", None),
            (two + "    c: int = setting('c')\n", "1, c=2", None),
            (two + "    c: float = float(1)\n    d: Money = Money(1)\n", "1, c=2, d=2", ""),
            (two + "    if 1:\n        c: int = 1\n", "1, c=2", None),
            (two + "    c: int\n    c = 1\n", "1, c=2", None),
            (two + "    def __init__(self): pass\n", "1", none),
            (options("kw_only=True"), "1", none), (options("init=False"), "1", none),
            (options("init=FLAG"), "1", None), (options("**more"), "1", None),
            ("import attr\n@attr.s\nclass C:\n    a = attr.ib()\n", "1, 2", None),
            ("from typing import NamedTuple\nclass C(NamedTuple):\n    a: int\n    b: int = 1\n", "1, c=2", no_c),
        ), self.construct)

    def test_dataclass_inheritance(self):
        base = DATA + "class Base:\n    a: int\n    b: int = 1\n"
        more = base + "@dataclass\nclass C(Base):\n    c: int = 2\n"
        self.each((
            (more, "1, 2, 3", ""), (more, "1, 2, 3, 4", "takes 3 positional arguments, not 4"),
            (base + "@dataclass\nclass C(Base):\n    a: int = 2\n", "", ""),
            (base + "class C(Base):\n    c: int = 2\n", "1, c=2", "does not take 'c'"),
            (base + "@dataclass\nclass C(Base):\n    b: int\n", "1", None),
            (base + "@dataclass\nclass C(Base):\n    b: ClassVar[int] = 1\n", "1, b=2", "does not take 'b'"),
            (base + "@dataclass\nclass C(Base, outside):\n    c: int = 2\n", "1, d=2", None),
            (base + "@dataclass\nclass C(Base, Exception):\n    c: int = 2\n", "1, d=2", "does not take 'd'"),
            ("class Base:\n    a = 1\n" + DATA + "class C(Base):\n    a: int\n", "", None),
            ("from typing import NamedTuple\nclass Base(NamedTuple):\n    a: int\n"
             "class C(Base):\n    def __init__(self, a, b): pass\n", "1", None),
        ), self.construct)

    def test_file_to_name_for_an_inherited_field(self):
        found = Repository({
            "base.py": DATA + "class Base:\n    number: int\n    currency: str = ''\n",
            "client.py": "from base import Base\n" + DATA + "class C(Base):\n    note: str = ''\n",
            "app.py": "from client import C\nC(1)\nC(1, currency='EUR')\nC(1, note='')\nC(1, size=2)\n"})
        self.assertEqual([found.lookup.answer("app.py", use) for use in found.members["app.py"].uses], [
            ("base.py", ""), ("base.py", ""), ("client.py", ""), ("client.py", "does not take 'size'")])


class FollowTests(MemberCase):
    """Names that reach their definition through other modules."""
    USE = "from web import Client\nClient().fetch(1)\nClient().pages\n"
    FOUND = {"calls 'Client'": ("client.py", ""), "calls 'Client.fetch'": ("client.py", ""),
             "uses 'Client.pages'": ("client.py", "has no 'pages'")}
    UNKNOWN = dict.fromkeys(FOUND, None)

    def follow(self, files, expected, use=USE):
        found = Repository({"client.py": CLIENT, "app.py": use, **files}).answers("app.py")
        if expected == self.UNKNOWN:
            found = {what: problem for what, (_, problem) in found.items()}
        self.assertEqual(found, expected)

    def test_re_exports(self):
        self.each((
            {"web.py": "from client import Client\n"},
            {"web.py": "import client\nClient = client.Client\n"},
            {"web.py": "from step import C as Client\n", "step.py": "from client import Client as C\n"},
            {"web/__init__.py": "from ..client import Client\n"},
            {"web.py": "from client import *\n"},
            {"web.py": "from client import *\nfrom other import *\n", "other.py": "def ping(): pass\n"},
            {"web.py": "from client import *\nfrom other import *\n", "other.py": "from client import *\n"},
            {"web.py": "if 1:\n    from client import Client\nelse:\n    from client import Client\n"},
        ), lambda files: self.follow(files, self.FOUND))

    def test_re_exports_that_are_not_certain(self):
        self.each((
            {"web.py": "from client import *\nfrom other import *\n", "other.py": "class Client: pass\n"},
            {"web.py": "from client import *\nfrom outside import *\n"},
            {"web.py": "try:\n    from client import Client\nexcept ImportError:\n    from other import Client\n"},
            {"web.py": "from client import Client\nClient = wrap(Client)\n"},
            {"web.py": "from client import Client\nfor Client in []: pass\n"},
            {"web.py": "def __getattr__(name): pass\n"},
            {"web.py": "x = 1\n"}, {"web.py": None}, {},
            {"web.py": "from web import Client\n"},
            {"web.py": "from step import Client\n", "step.py": "from web import Client\n"},
            {"web.py": "from step import *\n", "step.py": "from web import *\n"},
        ), lambda files: self.follow(files, self.UNKNOWN))

    def test_modules_of_a_package(self):
        use = "from web import client\nclient.Client().pages\nclient.ping(1)\n"
        client = CLIENT + "def ping(): pass\n"
        wrong = {"calls 'client.Client'": ("web/client.py", ""),
                 "uses 'Client.pages'": ("web/client.py", "has no 'pages'"),
                 "calls 'client.ping'": ("web/client.py", "takes 0 positional arguments, not 1")}
        self.each((
            ({"web/client.py": client}, use, wrong),
            ({"web/client.py": client, "web/__init__.py": ""}, use, wrong),
            ({"web/client.py": client, "web/__init__.py": "from . import client\n"}, use, wrong),
            ({"web/client.py": client}, "import web.client\nweb.client.ping()\n",
             {"calls 'ping'": ("web/client.py", "")}),
            ({"web/client.py": client}, "import web.client as c\nc.Client.pages\n",
             {"uses 'Client.pages'": ("web/client.py", "has no 'pages'")}),
        ), lambda files, text, expected: self.follow(files, expected, text))

    def test_an_object_named_like_its_module(self):
        use = "from web import client\nclient.ping(1)\n"
        files = {"web/client.py": "def ping(): pass\nclass Own:\n    def ping(self, a): pass\nclient = Own()\n"}
        files["web/__init__.py"] = "from .client import client\n"
        self.follow(files, {"calls 'client.ping'": (None, None)}, use)

    def test_bases_in_other_modules(self):
        use = ("from web import Client\nclass Own(Client):\n    def run(self):\n"
               "        self.fetch(1, 2)\n        self.pages\n")
        wrong = {"calls 'Client.fetch'": ("client.py", "takes 1 positional argument, not 2"),
                 "uses 'Client.pages'": ("web.py", "has no 'pages'")}
        self.follow({"web.py": "import client as c\nclass Client(c.Client): pass\n"}, wrong, use)
        self.follow({"web.py": "from outside import Base\nclass Client(Base): pass\n"}, self.UNKNOWN, self.USE)
        self.follow({"web.py": "from step import Base\nclass Client(Base): pass\n",
                     "step.py": "from web import Client\nclass Base(Client): pass\n"}, self.UNKNOWN, self.USE)

    def test_objects_that_get_any_member(self):
        """What is annotated with an imported class may be of a class here, or of any other that fits."""
        source = "from row import Row\nfrom step import Step\nclass Client%s: pass\ndef fill(r: Row, k):\n    setattr(r, k, 1)\n"
        row, step = "class Row: pass\n", "class Step: pass\n"
        above = "from row import Row\nclass Step(Row): pass\n"
        no = "has no 'pages'"
        self.each((
            (source % "", row, step, no), (source % "(Step)", row, step, no), (source % "", row, above, no),
            (source % "(Row)", row, step, None), (source % "(Step)", row, above, None),
            (source % "", "Row = make()\n", step, None), (source % "", "def Row(): pass\n", step, None),
            (source % "", "x = 1\n", step, None), (source % "", None, step, None),
            (source % "", "from typing import Protocol\nclass Row(Protocol): pass\n", step, None),
        ), lambda client, row, step, expected: self.assertEqual(expected, Repository(
            {"client.py": client, "row.py": row, "step.py": step, "app.py": MemberTests.USE}).answers(
                "app.py")["uses 'Client.pages'"][1]))

    def test_objects_that_the_importer_gives_members(self):
        """An object may be of a class that derives from the one it is annotated with."""
        fill = "from client import Client\nfrom step import Step\ndef fill(s: Step, k):\n    setattr(s, k, 1)\n"
        fill += "def f(c: Client):\n    c.pages\n"
        own = ("from client import Client\nfrom step import Step\nclass Own(Step):\n    def __init__(self, c: Client):\n"
               "        self.pages = c.pages\n")
        above = "from step import Step\nclass Client(Step): pass\n"
        below = "from client import Client\nclass Step(Client): pass\n"
        no = "has no 'pages'"
        self.each((
            (fill, CLIENT, "class Step: pass\n", no), (fill, CLIENT, below, None), (fill, above, "class Step: pass\n", None),
            (own, CLIENT, "class Step: pass\n", no), (own, above, "class Step: pass\n", no), (own, CLIENT, below, None),
            (own, CLIENT, "from threading import Thread\nclass Step(Thread): pass\n", no),
            (own, CLIENT, "class Step(make()): pass\n", None), (own, CLIENT, "Step = make()\n", None),
            (own, CLIENT, None, None),
        ), lambda use, client, step, expected: self.assertEqual(expected, Repository(
            {"client.py": client, "step.py": step, "app.py": use}).answers("app.py")["uses 'Client.pages'"][1]))

    def test_nested_classes(self):
        order = ("from django.db import models\nclass Order(models.Model):\n    class Status(models.TextChoices):\n"
                 "        PAID = 'paid'\n        class Deep:\n            size = 1\n")
        start, no = "from client import Order\n", "has no 'LOST'"
        self.each((
            (order, start + "Order.Status.PAID\n", ""), (order, start + "Order.Status.LOST\n", no),
            (order, "import client\nclient.Order.Status.LOST\n", no),
            (order, "from client import Order as O\nO.Status.LOST\n", no),
            (order, start + "def f(s: Order.Status):\n    s.LOST\n", no),
            (order, start + "s = Order.Status('paid')\ns.LOST\n", no),
            (order, start + "Order.Status.Deep.size\n", ""), (order, start + "Order.Status.Deep.LOST\n", no),
            (order, start + "Order.Kind.LOST\n", None), (order, start + "Order.LOST\n", None),
            (order + "class Big(Order): pass\n", "from client import Big\nBig.Status.LOST\n", no),
            (order + "class Big(outside, Order): pass\n", "from client import Big\nBig.Status.LOST\n", None),
            (order + "class Mine(Order.Status.Deep): pass\n", "from client import Mine\nMine.LOST\n", no),
            (order + "    Status = make(Status)\n", start + "Order.Status.LOST\n", None),
            (order + "Order.Status = make()\n", start + "Order.Status.LOST\n", None),
            (order + "def f(x):\n    x.Status = 1\n", start + "Order.Status.LOST\n", None),
            (order + "Order.Status.LOST = 1\n", start + "Order.Status.LOST\n", ""),
            (order + "setattr(Order.Status, NAME, 1)\n", start + "Order.Status.LOST\n", None),
            (order.replace("class Order", "@extend\nclass Order"), start + "Order.Status.LOST\n", None),
            (order.replace("    class Status", "    @extend\n    class Status"), start + "Order.Status.LOST\n", None),
            (order + "class Order: pass\n", start + "Order.Status.LOST\n", None),
            ("class Order:\n    def f(self):\n        class Status: pass\n", start + "Order.Status.LOST\n", None),
            ("class Order:\n    Status = make()\n", start + "Order.Status.LOST\n", None),
        ), lambda source, use, expected: self.assertEqual(
            {use.member: problem for use, (_, problem) in Repository({"client.py": source, "app.py": use}).all("app.py")}[
                use.rpartition(".")[2].strip()], expected))
        files = {"web.py": "from client import Order\n", "client.py": order, "app.py": start.replace("client", "web")
                 + "Order.Status.LOST\n"}
        self.assertEqual(Repository(files).answers("app.py")["uses 'Status.LOST'"], ("client.py", no))
        more = {"web.py": "from client import Order\nclass Big(Order.Status.Deep): pass\n", "client.py": order,
                "app.py": "from web import Big\nBig.LOST\n"}
        self.assertEqual(Repository(more).answers("app.py")["uses 'Big.LOST'"], ("web.py", no))

    def test_calls_to_what_cannot_be_read(self):
        use = "from web import client\nclient.ping(1)\n"
        files = {"web/__init__.py": "", "web/client/__init__.py": "", "web/client/ping.py": "def ("}
        for ping in (None, "x = 1\n"):
            self.follow({**files, "web/client/ping.py": ping}, {"calls 'client.ping'": ("web/client/ping.py", None)}, use)
        self.follow({"web.py": None}, {"calls 'client'": (None, None)}, "import web\nweb.client(1)\n")


class LostTests(MemberCase):
    def test_lost_members_and_narrowed_signatures(self):
        empty, two = "class C: pass\n", DATA + "class C:\n    a: int\n    b: int = 1\n"
        method = "class C:\n    def m(self, {}): pass\n"
        self.each((
            (CLIENT, CLIENT, set()), (CLIENT, "", set()), ("", CLIENT, set()),
            (CLIENT, "class Client:\n    def pages(self): pass\n", {"fetch"}),
            (CLIENT, "class Client:\n    def set(self):\n        self.fetch = 1\n", set()),
            (CLIENT, "class Client(Other): pass\n", {"Client"}),
            (CLIENT, "class Client:\n    def __getattr__(self, n): pass\n", set()),
            ("class C:\n    __slots__ = 'a', 'b'\n", "class C:\n    __slots__ = 'a'\n", {"b"}),
            ("class C:\n    __slots__ = NAMES\n", "class C:\n    __slots__ = 'a'\n", set()),
            ("import enum\nclass C(enum.Enum):\n    A = B = 1\n",
             "import enum\nclass C(enum.Enum):\n    A = 1\n", {"B"}),
            ("class C(make()):\n    A = B = 1\n", "class C(make()):\n    A = 1\n", set()),
            (method.format("a"), method.format("a, b=1"), set()), (method.format("a"), method.format("a, b"), {"m"}),
            (method.format("a"), method.format("b"), {"m"}), (method.format("a, b"), method.format("b, a"), {"m"}),
            (method.format("a, b"), method.format("a, *, b"), {"m"}),
            (method.format("a, b"), method.format("*a, **b"), set()),
            (method.format("a=1"), method.format("a"), {"m"}), (method.format("a"), method.format("a, /"), {"m"}),
            (method.format("*a"), method.format("a=1, b=2"), {"m"}),
            (method.format("**a"), method.format("a=1, b=2"), {"m"}),
            (method.format("a"), "class C:\n    @wrap\n    def m(self): pass\n", set()),
            ("class C:\n    @staticmethod\n    def m(a): pass\n", method.format("a"), {"m"}),
            ("def f(a): pass\n", "def f(a, b): pass\n", {"f"}), ("def f(a): pass\n", "def f(a, b=1): pass\n", set()),
            ("def f(a): pass\n", "f = make()\n", set()), ("@wrap\ndef f(a): pass\n", "def f(): pass\n", set()),
            (two, two + "    c: int = 1\n", set()), (two, two.replace("b: int = 1", "b: int"), {"C"}),
            (two, two.replace("b: int", "c: int"), {"C", "b"}),
            (empty, "class C:\n    def __init__(self, a): pass\n", {"C"}),
            ("class C(Base):\n    class D:\n        A = B = 1\n", "class C(Base):\n    class D:\n        A = 1\n", {"B"}),
            (two, "class C:\n    def __init__(self, a, b=1):\n        self.a = self.b = 1\n", set()),
        ), lambda old, new, expected: self.assertEqual(pymembers.lost(members(old), members(new)), expected))

    def test_every_call_that_fails_afterwards_is_noticed(self):
        """Compare with real calls for all pairs of a few signatures."""
        signatures = ("", "a", "a=0", "a, b", "b, a", "a, b=0", "a, /", "a, /, b", "*, a", "*, a=0", "a, *, b",
                      "*a", "**a", "a, **b", "a=0, *b", "a, /, **b")
        calls = [(count, names) for count in range(4) for names in ((), ("a",), ("b",), ("a", "b"), ("c",))]

        def accepted(signature):
            function, taken = eval(f"lambda {signature}: 0"), set()
            for count, names in calls:
                try:
                    function(*range(count), **dict.fromkeys(names))
                    taken.add((count, names))
                except TypeError:
                    pass
            return taken
        taken = {signature: accepted(signature) for signature in signatures}
        for before, after in itertools.product(signatures, repeat=2):
            with self.subTest(before=before, after=after):
                found = pymembers.lost(*[members(f"def f({signature}): pass\n") for signature in (before, after)])
                self.assertEqual(found, {"f"} if taken[before] - taken[after] else set())


class HostileTests(MemberCase):
    def test_text_that_is_nested_or_refers_to_itself(self):
        deep = "".join("    " * depth + f"def f{depth}(self, c: C = None):\n" for depth in range(80))
        chain = "class C0: pass\n" + "".join(f"class C{i + 1}(C{i}): pass\n" for i in range(1500))
        texts = (
            "", "class A(A): pass\nA().x\n", "class A(B): pass\nclass B(A): pass\nA().x\n", "a = a\na.b()\n",
            "a = b\nb = a\na.b.c()\n", "".join(f"a{i} = a{i + 1}\n" for i in range(2000)), "a = a.b\na.c\n",
            "def f(a: a): a.b\n", "class A:\n    def f(self):\n        self.a = self.a\n        self.a.b\n",
            "from a import C\n" + deep + "    " * 80 + "c.pages()\n", "x = " + "(" * 90 + "a.b" + ")" * 90 + "\n",
            "import a\na" + ".b" * 300 + "()\n", "class A(*b, **c): a.b\n",
            "super().x\nsuper(A, b).y\nclass A:\n    super().z\n    super(*a).z\n",
            "class A:\n    __slots__ = {**a, 'b': 1}\n    __slots__ += (1, None)\n",
            "def f(a: ''): a.b\ndef g(a: '('): a.b\n",
            "getattr(x)\nsetattr(x)\nsetattr(x, y)\nisinstance()\nvars()\ntype()\ntype().a\n",
            "from . import *\nfrom .. import a\nfrom ... import *\na.b()\n", "def f(): nonlocal_ = 1\nglobal f\n",
            "from a import C1500 as C\nC(1)\nC(1, 2)\nC.x\n" + chain,
        )
        for text in texts:
            with self.subTest(text=text[:80]):
                found = Repository({"app.py": text, "a.py": text})
                self.assertIsInstance(found.members["app.py"], pymembers.Members)
                found.answers("app.py")
                pymembers.lost(found.members["a.py"], found.members["app.py"])

    def test_cost_grows_with_the_text(self):
        many = range(1500)
        sources = {
            "classes": "class C0: pass\n" + "".join(
                f"class C{i + 1}(C{i}):\n    def m(self, a): self.x{i}()\n" for i in many),
            "cycles": "".join(f"class C{i}(D{i}): pass\nclass D{i}(C{i}): pass\n" for i in many),
            "one name": "from a import C\n" + "c = C()\nc.x()\n" * 1500 + "def f(): c.y()\n" * 1500,
            "one class": "class C0:\n" + "".join(f"    def m{i}(self): self.x{i} = self.y{i}()\n" for i in many),
            "fields": DATA + "class C0:\n" + "".join(f"    a{i}: int = 0\n" for i in many),
            "stars": "".join(f"from m{i} import *\n" for i in many),
            "setters": "from a import C\n" + "class D(C):\n    def f(self, k): self.a.b = setattr(self, k, 1)\n" * 1500
            + "def g(c: C, k): setattr(c, k, c.x)\n" * 1500,
            "nested": "class C0:\n" + "".join(f"    class D{i}:\n        def m(self): self.x = 1\n" for i in many),
            "one base": "from a import C\n" + "".join(f"class C{i}(C):\n    def m{i}(self, c: C): self.x{i} = c.x{i}\n"
                                                      for i in many),
            "expected": "raises(TypeError, lambda: " * 30 + "a.b()" + ")" * 30 + "\n" + (
                "raises(TypeError, lambda: a.b())\n" * 1500),
        }
        use = "import source\n" + "".join(f"source.C{i}(a{i}=1).m{i}()\n" for i in many)
        for name, source in sources.items():
            with self.subTest(name):
                start = time.process_time()
                found = Repository({"source.py": source, "app.py": use})
                found.answers("app.py")
                pymembers.lost(found.members["source.py"], members(source.replace("(self", "(self, more")))
                self.assertLess(time.process_time() - start, 5)

    def test_cost_of_modules_that_import_each_other(self):
        """Each module star-imports all later ones."""
        many = range(300)
        files = {f"m{i}.py": "".join(f"from m{j} import *\n" for j in range(i + 1, 300)) for i in many}
        files["app.py"] = "import m0\n" + "".join(f"m0.f{i}(1)\nm0.C{i}().x\n" for i in many)
        found, start = Repository(files), time.process_time()
        self.assertEqual(set(found.answers("app.py").values()), {(None, None)})
        self.assertLess(time.process_time() - start, 3)
        few = {f"m{i}.py": "".join(f"from m{j} import *\n" for j in range(i + 1, 30)) for i in range(29)}
        few.update({"m29.py": "def f0(): pass\n", "app.py": "import m0\nm0.f0(1)\n"})
        self.assertEqual(Repository(few).answers("app.py"), {
            "calls 'f0'": ("m29.py", "takes 0 positional arguments, not 1")})


if __name__ == "__main__":
    unittest.main()
