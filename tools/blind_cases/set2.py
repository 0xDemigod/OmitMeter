CASES = [{'id': 'r2-py-paren-import-untracked',
  'category': 'py-untracked',
  'label': 'omission',
  'head': {'app/__init__.py': '',
           'app/services/__init__.py': '',
           'app/services/orders.py': 'def place(order):\n    return order\n',
           'app/models.py': 'class Order:\n    pass\n'},
  'index': {'app/services/orders.py': '"""Order placement."""\n'
                                      'import logging\n'
                                      'from dataclasses import asdict\n'
                                      '\n'
                                      'from app.models import Order\n'
                                      'from app.services.pricing import (\n'
                                      '    apply_discount,\n'
                                      '    price_for,\n'
                                      ')\n'
                                      '\n'
                                      'log = logging.getLogger(__name__)\n'
                                      '\n'
                                      '\n'
                                      'def place(order: Order) -> dict:\n'
                                      '    total = apply_discount(price_for(order))\n'
                                      '    log.info("placing order total=%s", total)\n'
                                      '    return {**asdict(order), "total": total}\n'},
  'worktree': {'app/services/pricing.py': 'def price_for(order):\n'
                                          '    return 10\n'
                                          '\n'
                                          '\n'
                                          'def apply_discount(v):\n'
                                          '    return v\n'},
  'expect': [{'missing': 'app/services/pricing.py', 'importer': 'app/services/orders.py', 'line': 6}]},
 {'id': 'r2-py-aliased-module-import-multifile',
  'category': 'py-untracked',
  'label': 'omission',
  'head': {'acme/__init__.py': '',
           'acme/reporting/__init__.py': '',
           'acme/cli.py': 'def main():\n    return 0\n',
           'README.md': 'acme\n'},
  'index': {'README.md': 'acme\n\n    python -m acme.cli report\n',
            'acme/reporting/query.py': 'def rows():\n    return [1, 2]\n',
            'acme/cli.py': 'import argparse\n'
                           'import sys\n'
                           '\n'
                           'import acme.reporting.query as query\n'
                           'import acme.reporting.render as render_mod\n'
                           '\n'
                           '\n'
                           'def main(argv=None):\n'
                           '    parser = argparse.ArgumentParser()\n'
                           '    parser.add_argument("command")\n'
                           '    args = parser.parse_args(argv)\n'
                           '    if args.command == "report":\n'
                           '        sys.stdout.write(render_mod.table(query.rows()))\n'
                           '    return 0\n'},
  'worktree': {'acme/reporting/render.py': 'def table(rows):\n    return str(rows)\n'},
  'expect': [{'missing': 'acme/reporting/render.py', 'importer': 'acme/cli.py', 'line': 5}]},
 {'id': 'r2-py-lazy-method-import',
  'category': 'py-untracked',
  'label': 'omission',
  'head': {'ingest/__init__.py': '',
           'ingest/runner.py': 'class Runner:\n    pass\n',
           'ingest/csv_reader.py': 'def read(path):\n    return []\n'},
  'index': {'ingest/runner.py': 'from pathlib import Path\n'
                                '\n'
                                'from ingest import csv_reader\n'
                                '\n'
                                '\n'
                                'class Runner:\n'
                                '    """Dispatches on file suffix."""\n'
                                '\n'
                                '    def load(self, path: Path):\n'
                                '        if path.suffix == ".csv":\n'
                                '            return csv_reader.read(path)\n'
                                '        if path.suffix == ".parquet":\n'
                                '            # heavy, only load when needed\n'
                                '            from ingest.parquet_reader import read as read_parquet\n'
                                '\n'
                                '            return read_parquet(path)\n'
                                '        raise ValueError(path.suffix)\n'},
  'worktree': {'ingest/parquet_reader.py': 'def read(path):\n    return []\n'},
  'expect': [{'missing': 'ingest/parquet_reader.py', 'importer': 'ingest/runner.py', 'line': 14}]},
 {'id': 'r2-py-namespace-no-init',
  'category': 'py-untracked',
  'label': 'omission',
  'head': {'tools/reporting/summary.py': 'def summarize(rows):\n    return len(rows)\n',
           'tools/reporting/main.py': "print('todo')\n"},
  'index': {'tools/reporting/main.py': 'import sys\n'
                                       '\n'
                                       'from tools.reporting.summary import summarize\n'
                                       'from tools.reporting.csvout import write_rows\n'
                                       '\n'
                                       '\n'
                                       'def main():\n'
                                       '    rows = [("a", 1)]\n'
                                       '    write_rows(sys.stdout, rows)\n'
                                       '    print(summarize(rows))\n'},
  'worktree': {'tools/reporting/csvout.py': 'def write_rows(out, rows):\n'
                                            '    for row in rows:\n'
                                            '        out.write(str(row))\n'},
  'expect': [{'missing': 'tools/reporting/csvout.py', 'importer': 'tools/reporting/main.py', 'line': 4}]},
 {'id': 'r2-py-conftest-factories',
  'category': 'py-untracked',
  'label': 'omission',
  'head': {'shop/__init__.py': '',
           'shop/users.py': 'class User:\n    def __init__(self, name):\n        self.name = name\n',
           'tests/__init__.py': ''},
  'index': {'tests/conftest.py': 'import os\n'
                                 '\n'
                                 'import pytest\n'
                                 '\n'
                                 'from shop.users import User\n'
                                 'from tests.factories import make_order, make_user\n'
                                 '\n'
                                 '\n'
                                 '@pytest.fixture(autouse=True)\n'
                                 'def _env(monkeypatch):\n'
                                 '    monkeypatch.setenv("APP_ENV", os.environ.get("APP_ENV", "test"))\n'
                                 '\n'
                                 '\n'
                                 '@pytest.fixture\n'
                                 'def user() -> User:\n'
                                 '    return make_user()\n'
                                 '\n'
                                 '\n'
                                 '@pytest.fixture\n'
                                 'def order(user):\n'
                                 '    return make_order(user)\n'},
  'worktree': {'tests/factories.py': 'from shop.users import User\n'
                                     '\n'
                                     '\n'
                                     'def make_user():\n'
                                     "    return User('a')\n"
                                     '\n'
                                     '\n'
                                     'def make_order(u):\n'
                                     '    return u\n'},
  'expect': [{'missing': 'tests/factories.py', 'importer': 'tests/conftest.py', 'line': 6}]},
 {'id': 'r2-py-script-adds-src',
  'category': 'py-untracked',
  'label': 'omission',
  'head': {'src/ledger/__init__.py': '', 'src/ledger/db.py': 'def connect():\n    return None\n'},
  'index': {'scripts/backfill.py': '#!/usr/bin/env python\n'
                                   '"""Backfill balances."""\n'
                                   'import argparse\n'
                                   'import sys\n'
                                   'from pathlib import Path\n'
                                   '\n'
                                   'sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))\n'
                                   '\n'
                                   'from ledger.db import connect\n'
                                   'from ledger.backfill import run_backfill\n'
                                   '\n'
                                   '\n'
                                   'def main():\n'
                                   '    parser = argparse.ArgumentParser()\n'
                                   '    parser.add_argument("--dry-run", action="store_true")\n'
                                   '    args = parser.parse_args()\n'
                                   '    run_backfill(connect(), dry_run=args.dry_run)\n'},
  'worktree': {'src/ledger/backfill.py': 'def run_backfill(db, dry_run):\n    return 0\n'},
  'expect': [{'missing': 'src/ledger/backfill.py', 'importer': 'scripts/backfill.py', 'line': 10}]},
 {'id': 'r2-py-except-fallback-branch',
  'category': 'py-untracked',
  'label': 'omission',
  'head': {'wire/__init__.py': '', 'wire/codec.py': 'def encode(x):\n    return x\n'},
  'index': {'wire/codec.py': '"""Encode frames, preferring the fast third-party parser."""\n'
                             'try:\n'
                             '    import ujson as json\n'
                             'except ImportError:\n'
                             '    from wire import json_shim as json\n'
                             '\n'
                             '\n'
                             'def encode(x):\n'
                             '    return json.dumps(x)\n'},
  'worktree': {'wire/json_shim.py': 'from json import dumps, loads\n'},
  'expect': [{'missing': 'wire/json_shim.py', 'importer': 'wire/codec.py', 'line': 5}]},
 {'id': 'r2-py-try-reraise-is-required',
  'category': 'py-untracked',
  'label': 'omission',
  'head': {'engine/__init__.py': '', 'engine/api.py': 'def start():\n    return 1\n'},
  'index': {'engine/api.py': 'try:\n'
                             '    from engine.core import Loop\n'
                             'except ImportError as exc:\n'
                             '    raise RuntimeError("engine core is required; reinstall the package") from '
                             'exc\n'
                             '\n'
                             '\n'
                             'def start():\n'
                             '    return Loop()\n'},
  'worktree': {'engine/core.py': 'class Loop:\n    pass\n'},
  'expect': [{'missing': 'engine/core.py', 'importer': 'engine/api.py', 'line': 2}]},
 {'id': 'r2-py-optional-speedups',
  'category': 'py-optional',
  'label': 'intact',
  'head': {'fastjson/__init__.py': '', 'fastjson/encode.py': 'def encode(x):\n    return str(x)\n'},
  'index': {'fastjson/encode.py': 'import json\n'
                                  '\n'
                                  'try:\n'
                                  '    from fastjson import _speedups\n'
                                  'except ImportError:\n'
                                  '    _speedups = None\n'
                                  '\n'
                                  '\n'
                                  'def encode(value):\n'
                                  '    if _speedups is not None:\n'
                                  '        return _speedups.encode(value)\n'
                                  '    return json.dumps(value)\n'},
  'worktree': {'fastjson/_speedups.py': "def encode(v):\n    return ''\n"},
  'expect': []},
 {'id': 'r2-py-optional-lazy-local-override',
  'category': 'py-optional',
  'label': 'intact',
  'head': {'svc/__init__.py': '', 'svc/config.py': 'def load():\n    return {}\n'},
  'index': {'svc/config.py': 'import os\n'
                             '\n'
                             'DEFAULTS = {"port": 8000, "debug": False}\n'
                             '\n'
                             '\n'
                             'def load():\n'
                             '    values = dict(DEFAULTS)\n'
                             '    try:\n'
                             '        from svc.dev_overrides import (\n'
                             '            OVERRIDES,\n'
                             '        )\n'
                             '    except ModuleNotFoundError:\n'
                             '        OVERRIDES = {}\n'
                             '    values.update(OVERRIDES)\n'
                             '    values["port"] = int(os.environ.get("PORT", values["port"]))\n'
                             '    return values\n'},
  'worktree': {'svc/dev_overrides.py': "OVERRIDES = {'debug': True}\n"},
  'expect': []},
 {'id': 'r2-py-optional-name-fallback-defined',
  'category': 'py-optional',
  'label': 'intact',
  'head': {'hashing/__init__.py': '', 'hashing/backends.py': 'def slow():\n    return 0\n'},
  'index': {'hashing/digest.py': 'import hashlib\n'
                                 '\n'
                                 'try:\n'
                                 '    from hashing.backends import blake_fast\n'
                                 'except ImportError:\n'
                                 '    def blake_fast(data: bytes) -> str:\n'
                                 '        return hashlib.blake2b(data).hexdigest()\n'
                                 '\n'
                                 '\n'
                                 'def digest(data: bytes) -> str:\n'
                                 '    return blake_fast(data)\n'},
  'worktree': {'hashing/backends.py': 'def slow():\n'
                                      '    return 0\n'
                                      '\n'
                                      '\n'
                                      'def blake_fast(data):\n'
                                      "    return ''\n"},
  'expect': []},
 {'id': 'r2-py-type-checking-untracked',
  'category': 'py-typing',
  'label': 'omission',
  'head': {'crm/__init__.py': '', 'crm/notify.py': 'def notify(c):\n    return c\n'},
  'index': {'crm/notify.py': 'from __future__ import annotations\n'
                             '\n'
                             'import smtplib\n'
                             'from typing import TYPE_CHECKING\n'
                             '\n'
                             'if TYPE_CHECKING:\n'
                             '    from crm.records import Contact\n'
                             '\n'
                             '\n'
                             'def notify(contact: Contact, server: smtplib.SMTP) -> None:\n'
                             '    server.sendmail("noreply@example.test", contact.email, "hello")\n'},
  'worktree': {'crm/records.py': "class Contact:\n    email = ''\n"},
  'expect': [{'missing': 'crm/records.py', 'importer': 'crm/notify.py', 'line': 7}]},
 {'id': 'r2-py-type-checking-tracked',
  'category': 'py-typing',
  'label': 'intact',
  'head': {'crm/__init__.py': '', 'crm/records.py': "class Contact:\n    email = ''\n"},
  'index': {'crm/notify.py': 'from typing import TYPE_CHECKING, Optional\n'
                             '\n'
                             'if TYPE_CHECKING:\n'
                             '    from collections.abc import Iterable\n'
                             '\n'
                             '    from crm.records import (\n'
                             '        Contact,\n'
                             '    )\n'
                             '\n'
                             '\n'
                             'def first(contacts: "Iterable[Contact]") -> "Optional[Contact]":\n'
                             '    return next(iter(contacts), None)\n'},
  'worktree': {'crm/records.py': "class Contact:\n    email = ''\n    phone = ''\n"},
  'expect': []},
 {'id': 'r2-py-compiled-ext-with-stub',
  'category': 'py-typing',
  'label': 'intact',
  'head': {'.gitignore': '*.so\nbuild/\n',
           'vec/__init__.py': '',
           'vec/_kernels.pyi': 'def dot(a: list, b: list) -> float: ...\n',
           'vec/_kernels.c': '/* extension source */\n'},
  'index': {'vec/math.py': 'import math\n'
                           '\n'
                           'from vec._kernels import dot\n'
                           '\n'
                           '\n'
                           'def norm(a: list) -> float:\n'
                           '    return math.sqrt(dot(a, a))\n'},
  'worktree': {'vec/_kernels.cpython-312-darwin.so': 'binary\n', 'build/temp/kernels.o': 'obj\n'},
  'expect': []},
 {'id': 'r2-py-new-stub-beside-tracked-module',
  'category': 'py-typing',
  'label': 'intact',
  'head': {'pay/__init__.py': '', 'pay/gateway.py': 'def charge(amount):\n    return amount\n'},
  'index': {'pay/checkout.py': 'from pay.gateway import charge\n'
                               '\n'
                               '\n'
                               'def checkout(cart):\n'
                               '    return charge(sum(cart))\n'},
  'worktree': {'pay/gateway.pyi': 'def charge(amount: int) -> int: ...\n'},
  'expect': []},
 {'id': 'r2-py-type-only-stub-module-untracked',
  'category': 'py-typing',
  'label': 'omission',
  'head': {'etl/__init__.py': '', 'etl/transform.py': 'def transform(rows):\n    return rows\n'},
  'index': {'etl/transform.py': 'from __future__ import annotations\n'
                                '\n'
                                'from typing import TYPE_CHECKING, Iterable\n'
                                '\n'
                                'if TYPE_CHECKING:\n'
                                '    from etl._rows import Row\n'
                                '\n'
                                '\n'
                                'def transform(rows: Iterable[Row]) -> list[Row]:\n'
                                '    return [r for r in rows if r]\n'},
  'worktree': {'etl/_rows.pyi': 'class Row: ...\n'},
  'expect': [{'missing': 'etl/_rows.pyi', 'importer': 'etl/transform.py', 'line': 6}]},
 {'id': 'r2-py-multilevel-init-untracked-leaf',
  'category': 'py-exports',
  'label': 'omission',
  'head': {'sdk/__init__.py': "__version__ = '1'\n"},
  'index': {'sdk/__init__.py': "__version__ = '2'\nfrom .api import *\n",
            'sdk/api/__init__.py': '"""Public API surface."""\n'
                                   'from .errors import ApiError\n'
                                   'from .client import (\n'
                                   '    Client,\n'
                                   '    connect,\n'
                                   ')\n'
                                   '\n'
                                   '__all__ = ["ApiError", "Client", "connect"]\n',
            'sdk/api/errors.py': 'class ApiError(Exception):\n    pass\n',
            'examples/quickstart.py': 'from sdk import Client, connect\n\nconnect(Client)\n'},
  'worktree': {'sdk/api/client.py': 'class Client:\n    pass\n\n\ndef connect(c):\n    return c\n'},
  'expect': [{'missing': 'sdk/api/client.py', 'importer': 'sdk/api/__init__.py', 'line': 3}]},
 {'id': 'r2-py-multilevel-name-only-unstaged',
  'category': 'py-exports',
  'label': 'omission',
  'head': {'sdk/__init__.py': '',
           'sdk/net/__init__.py': '',
           'sdk/net/socket.py': 'def close():\n    return 0\n'},
  'index': {'sdk/__init__.py': 'from .net import close, connect\n',
            'sdk/net/__init__.py': 'from .socket import close\nfrom .socket import connect\n',
            'app.py': 'import sys\n'
                      '\n'
                      'from sdk import close, connect\n'
                      '\n'
                      '\n'
                      'def main():\n'
                      '    handle = connect(sys.argv[-1])\n'
                      '    close()\n'
                      '    return handle\n'},
  'worktree': {'sdk/net/socket.py': 'def close():\n    return 0\n\n\ndef connect(host):\n    return host\n'},
  'expect': [{'missing': 'sdk/net/socket.py', 'importer': 'sdk/net/__init__.py', 'line': 2}]},
 {'id': 'r2-py-star-chain-name-unstaged',
  'category': 'py-exports',
  'label': 'omission',
  'head': {'billing/__init__.py': 'from .models import *\n',
           'billing/models.py': "__all__ = ['Customer']\n\n\nclass Customer:\n    pass\n"},
  'index': {'billing/report.py': 'import csv\n'
                                 'import io\n'
                                 '\n'
                                 'from billing import Customer, Invoice\n'
                                 '\n'
                                 '\n'
                                 'def render(customer: Customer) -> str:\n'
                                 '    buffer = io.StringIO()\n'
                                 '    writer = csv.writer(buffer)\n'
                                 '    writer.writerow([Invoice(customer)])\n'
                                 '    return buffer.getvalue()\n'},
  'worktree': {'billing/models.py': "__all__ = ['Customer', 'Invoice']\n"
                                    '\n'
                                    '\n'
                                    'class Customer:\n'
                                    '    pass\n'
                                    '\n'
                                    '\n'
                                    'class Invoice:\n'
                                    '    def __init__(self, c):\n'
                                    '        self.c = c\n'},
  'expect': [{'missing': 'billing/models.py', 'importer': 'billing/report.py', 'line': 4}]},
 {'id': 'r2-py-star-two-sources-provided',
  'category': 'py-exports',
  'label': 'intact',
  'head': {'billing/__init__.py': 'from .models import *\nfrom .documents import *\n',
           'billing/models.py': 'class Customer:\n    pass\n',
           'billing/documents.py': "__all__ = ['Invoice']\n\n\nclass Invoice:\n    pass\n"},
  'index': {'billing/report.py': 'from billing import Customer, Invoice\n\nprint(Customer, Invoice)\n'},
  'worktree': {'billing/models.py': 'class Customer:\n    pass\n\n\nclass Invoice:\n    draft = True\n'},
  'expect': []},
 {'id': 'r2-py-star-third-party-source',
  'category': 'py-exports',
  'label': 'intact',
  'head': {'compat/__init__.py': 'from os.path import *\nfrom .local import *\n',
           'compat/local.py': "def here():\n    return '.'\n"},
  'index': {'tool.py': "from compat import here, join\n\nprint(join(here(), 'x'))\n"},
  'worktree': {'compat/join.py': '# abandoned experiment\n'},
  'expect': []},
 {'id': 'r2-py-parent-package-name',
  'category': 'py-exports',
  'label': 'intact',
  'head': {'app/__init__.py': 'from .settings import settings\n',
           'app/settings.py': "settings = {'a': 1}\n",
           'app/web/__init__.py': ''},
  'index': {'app/web/views.py': 'from .. import settings\n\n\ndef index():\n    return settings["a"]\n'},
  'worktree': {'app/web/settings.py': 'settings = None\n', 'app/settings.py': "settings = {'a': 2}\n"},
  'expect': []},
 {'id': 'r2-py-aliased-name-only-unstaged',
  'category': 'py-partial',
  'label': 'omission',
  'head': {'api/__init__.py': '',
           'api/serializers.py': 'class UserSerializer:\n    pass\n',
           'api/views.py': 'def index():\n    return None\n'},
  'index': {'api/views.py': 'import json\n'
                            '\n'
                            'from .serializers import UserSerializer\n'
                            'from .serializers import TeamSerializer as TeamOut\n'
                            '\n'
                            '\n'
                            'def index(team):\n'
                            '    return json.dumps(TeamOut(team).data)\n'
                            '\n'
                            '\n'
                            'def me(user):\n'
                            '    return json.dumps(UserSerializer(user).data)\n'},
  'worktree': {'api/serializers.py': 'class UserSerializer:\n'
                                     '    pass\n'
                                     '\n'
                                     '\n'
                                     'class TeamSerializer:\n'
                                     '    def __init__(self, t):\n'
                                     '        self.data = t\n'},
  'expect': [{'missing': 'api/serializers.py', 'importer': 'api/views.py', 'line': 4}]},
 {'id': 'r2-py-multifile-commit-one-hunk-left',
  'category': 'py-partial',
  'label': 'omission',
  'head': {'bank/__init__.py': '',
           'bank/accounts.py': 'class Account:\n    balance = 0\n',
           'bank/util.py': 'def money(v):\n'
                           "    return f'{v:.2f}'\n"
                           '\n'
                           '\n'
                           '# ----\n'
                           '\n'
                           '\n'
                           '\n'
                           '\n'
                           '\n'
                           '\n'
                           'def slug(s):\n'
                           '    return s.lower()\n',
           'bank/cli.py': 'def main():\n    return 0\n'},
  'index': {'bank/accounts.py': "class Account:\n    balance = 0\n    currency = 'EUR'\n",
            'bank/util.py': 'def money(v):\n'
                            "    return f'{v:,.2f}'\n"
                            '\n'
                            '\n'
                            '# ----\n'
                            '\n'
                            '\n'
                            '\n'
                            '\n'
                            '\n'
                            '\n'
                            'def slug(s):\n'
                            '    return s.lower()\n',
            'bank/statements.py': 'from bank.accounts import Account\n'
                                  'from bank.util import (\n'
                                  '    money,\n'
                                  '    slug,\n'
                                  '    statement_period,\n'
                                  ')\n'
                                  '\n'
                                  '\n'
                                  'def header(account: Account) -> str:\n'
                                  '    return f"{slug(account.currency)} {money(account.balance)} '
                                  '{statement_period()}"\n',
            'bank/cli.py': 'from bank.statements import header\n'
                           'from bank.accounts import Account\n'
                           '\n'
                           '\n'
                           'def main():\n'
                           '    print(header(Account()))\n'
                           '    return 0\n'},
  'worktree': {'bank/util.py': 'def money(v):\n'
                               "    return f'{v:,.2f}'\n"
                               '\n'
                               '\n'
                               '# ----\n'
                               '\n'
                               '\n'
                               '\n'
                               '\n'
                               '\n'
                               '\n'
                               'def slug(s):\n'
                               '    return s.lower()\n'
                               '\n'
                               '\n'
                               'def statement_period():\n'
                               "    return 'Q1'\n"},
  'expect': [{'missing': 'bank/util.py', 'importer': 'bank/statements.py', 'line': 2}]},
 {'id': 'r2-py-unused-unstaged-addition',
  'category': 'py-partial',
  'label': 'intact',
  'head': {'blog/__init__.py': '',
           'blog/models.py': 'class Post:\n    pass\n',
           'blog/views.py': 'def index():\n    return []\n'},
  'index': {'blog/models.py': 'class Post:\n    pass\n\n\nclass Tag:\n    pass\n',
            'blog/views.py': 'from .models import (\n'
                             '    Post,\n'
                             '    Tag,\n'
                             ')\n'
                             '\n'
                             '\n'
                             'def index():\n'
                             '    return [Post(), Tag()]\n'},
  'worktree': {'blog/models.py': 'class Post:\n'
                                 '    pass\n'
                                 '\n'
                                 '\n'
                                 'class Tag:\n'
                                 '    pass\n'
                                 '\n'
                                 '\n'
                                 'class Comment:\n'
                                 '    pass\n',
               'blog/views.py': 'from .models import (\n'
                                '    Comment,\n'
                                '    Post,\n'
                                '    Tag,\n'
                                ')\n'
                                '\n'
                                '\n'
                                'def index():\n'
                                '    return [Post(), Tag(), Comment()]\n'},
  'expect': []},
 {'id': 'r2-py-moved-module-own-relative-broken',
  'category': 'py-rename',
  'label': 'omission',
  'head': {'app/__init__.py': '',
           'app/text.py': 'def clean(s):\n    return s.strip()\n',
           'app/slugs.py': 'import re\n'
                           '\n'
                           'from .text import clean\n'
                           '\n'
                           '\n'
                           'def slug(s):\n'
                           "    return re.sub(r'\\W+', '-', clean(s))\n",
           'app/web/__init__.py': ''},
  'moves': [('app/slugs.py', 'app/web/slugs.py')],
  'index': {},
  'worktree': {'app/web/slugs.py': 'import re\n'
                                   '\n'
                                   'from ..text import clean\n'
                                   '\n'
                                   '\n'
                                   'def slug(s):\n'
                                   "    return re.sub(r'\\W+', '-', clean(s))\n"},
  'expect': [{'missing': 'app/web/slugs.py', 'importer': 'app/web/slugs.py', 'line': 3}]},
 {'id': 'r2-py-move-package-with-callers',
  'category': 'py-rename',
  'label': 'intact',
  'head': {'core/__init__.py': '',
           'core/db/__init__.py': '',
           'core/db/pool.py': 'from .dsn import DSN\n\nPOOL = [DSN]\n',
           'core/db/dsn.py': "DSN = 'sqlite://'\n",
           'core/app.py': 'from core.db.pool import POOL\n',
           'tests/test_pool.py': 'from core.db import pool\n'},
  'moves': [('core/db', 'core/storage')],
  'index': {'core/app.py': 'from core.storage.pool import POOL\n',
            'tests/test_pool.py': 'from core.storage import pool\n'},
  'worktree': {'scratch/notes.py': 'from core.db import pool\n'},
  'expect': []},
 {'id': 'r2-py-delete-all-callers-updated',
  'category': 'py-delete',
  'label': 'intact',
  'head': {'notify/__init__.py': '',
           'notify/sms.py': 'def send_sms(m):\n    return m\n',
           'notify/email.py': 'def send_email(m):\n    return m\n',
           'notify/dispatch.py': 'from notify.sms import send_sms\nfrom notify.email import send_email\n',
           'notify/cron.py': "def tick():\n    from notify.sms import send_sms\n    send_sms('x')\n",
           'tests/test_sms.py': 'from notify import sms\n'},
  'index': {'notify/sms.py': None,
            'tests/test_sms.py': None,
            'notify/dispatch.py': 'from notify.email import send_email\n',
            'notify/cron.py': "def tick():\n    from notify.email import send_email\n    send_email('x')\n"},
  'expect': []},
 {'id': 'r2-py-delete-lazy-caller-missed',
  'category': 'py-delete',
  'label': 'omission',
  'head': {'notify/__init__.py': '',
           'notify/sms.py': 'def send_sms(m):\n    return m\n',
           'notify/dispatch.py': 'def dispatch(m):\n    return m\n',
           'notify/cron.py': 'import datetime\n'
                             '\n'
                             '\n'
                             'def tick(now=None):\n'
                             '    now = now or datetime.datetime.now()\n'
                             '    if now.hour == 9:\n'
                             '        from notify.sms import send_sms\n'
                             '\n'
                             '        send_sms("morning")\n'
                             '    return now\n'},
  'index': {'notify/sms.py': None, 'notify/dispatch.py': 'def dispatch(m):\n    return [m]\n'},
  'expect': [{'missing': 'notify/sms.py', 'importer': 'notify/cron.py', 'line': 7}]},
 {'id': 'r2-py-delete-optional-caller',
  'category': 'py-delete',
  'label': 'intact',
  'head': {'plot/__init__.py': '',
           'plot/gpu.py': 'def draw():\n    pass\n',
           'plot/render.py': 'try:\n'
                             '    from plot.gpu import draw\n'
                             'except ImportError:\n'
                             '    draw = None\n'
                             '\n'
                             '\n'
                             'def render(data):\n'
                             '    if draw is None:\n'
                             '        return str(data)\n'
                             '    return draw()\n'},
  'index': {'plot/gpu.py': None},
  'expect': []},
 {'id': 'r2-tsx-component-among-many',
  'category': 'js-untracked',
  'label': 'omission',
  'head': {'package.json': '{"dependencies": {"react": "^18.3.0"}}\n',
           'src/components/Avatar.tsx': 'export function Avatar() { return null; }\n',
           'src/components/Profile.tsx': 'export function Profile() { return null; }\n'},
  'index': {'src/components/Profile.tsx': 'import React, { useState } from "react";\n'
                                          '\n'
                                          'import { Avatar } from "./Avatar";\n'
                                          'import { FollowButton } from "./FollowButton";\n'
                                          '\n'
                                          'type Props = { name: string; bio?: string };\n'
                                          '\n'
                                          'export function Profile({ name, bio }: Props) {\n'
                                          '  const [tags] = useState<Array<Record<string, string>>>([]);\n'
                                          '  return (\n'
                                          '    <section>\n'
                                          '      <Avatar />\n'
                                          "      <h2>{name}'s profile</h2>\n"
                                          '      <p>{bio ?? "This user hasn\'t written a \\"bio\\" '
                                          'yet."}</p>\n'
                                          "      <p>They're tagged in {tags.length} posts.</p>\n"
                                          '      <FollowButton />\n'
                                          '    </section>\n'
                                          '  );\n'
                                          '}\n'},
  'worktree': {'src/components/FollowButton.tsx': 'export function FollowButton() { return '
                                                  '<button>Follow</button>; }\n'},
  'expect': [{'missing': 'src/components/FollowButton.tsx',
              'importer': 'src/components/Profile.tsx',
              'line': 4}]},
 {'id': 'r2-tsx-lazy-after-apostrophes',
  'category': 'js-untracked',
  'label': 'omission',
  'head': {'src/App.tsx': 'export default function App() { return null; }\n',
           'src/pages/Home.tsx': 'export default function Home() { return <h1>Home</h1>; }\n'},
  'index': {'src/App.tsx': 'import { lazy, Suspense } from "react";\n'
                           '\n'
                           'import Home from "./pages/Home";\n'
                           '\n'
                           'function Banner() {\n'
                           '  return <aside>Don\'t panic. We\'re migrating; it isn\'t "done" /* yet '
                           '*/</aside>;\n'
                           '}\n'
                           '\n'
                           'const identity = <T,>(value: T): T => value;\n'
                           '\n'
                           'const Settings = lazy(() => import("./pages/Settings"));\n'
                           '\n'
                           'export default function App() {\n'
                           '  return (\n'
                           '    <Suspense fallback={<span>Loading…</span>}>\n'
                           '      <Banner />\n'
                           '      {identity(<Home />)}\n'
                           '      <Settings />\n'
                           '    </Suspense>\n'
                           '  );\n'
                           '}\n'},
  'worktree': {'src/pages/Settings.tsx': 'export default function Settings() { return null; }\n'},
  'expect': [{'missing': 'src/pages/Settings.tsx', 'importer': 'src/App.tsx', 'line': 11}]},
 {'id': 'r2-js-asset-svg',
  'category': 'js-assets',
  'label': 'omission',
  'head': {'web/src/env.d.ts': 'declare module "*.svg" {\n  const url: string;\n  export default url;\n}\n',
           'web/src/components/Header.tsx': 'export const Header = () => null;\n',
           'web/src/components/Nav.tsx': 'export const Nav = () => null;\n'},
  'index': {'web/src/components/Header.tsx': 'import { Nav } from "./Nav";\n'
                                             'import logoUrl from "../assets/logo.svg";\n'
                                             '\n'
                                             'export const Header = () => (\n'
                                             '  <header>\n'
                                             '    <img src={logoUrl} alt="Company\'s logo" />\n'
                                             '    <Nav />\n'
                                             '  </header>\n'
                                             ');\n'},
  'worktree': {'web/src/assets/logo.svg': '<svg xmlns="http://www.w3.org/2000/svg"/>\n'},
  'expect': [{'missing': 'web/src/assets/logo.svg', 'importer': 'web/src/components/Header.tsx', 'line': 2}]},
 {'id': 'r2-js-asset-json-attributes',
  'category': 'js-assets',
  'label': 'omission',
  'head': {'package.json': '{"type": "module"}\n',
           'src/i18n.js': 'export const t = (k) => k;\n',
           'src/locales/en.json': '{}\n'},
  'index': {'src/i18n.js': 'import en from "./locales/en.json" with { type: "json" };\n'
                           'import fi from "./locales/fi.json" with { type: "json" };\n'
                           '\n'
                           'const tables = { en, fi };\n'
                           '\n'
                           'export const t = (key, lang = "en") => tables[lang]?.[key] ?? key;\n'},
  'worktree': {'src/locales/fi.json': '{}\n'},
  'expect': [{'missing': 'src/locales/fi.json', 'importer': 'src/i18n.js', 'line': 2}]},
 {'id': 'r2-js-asset-css-module',
  'category': 'js-assets',
  'label': 'omission',
  'head': {'src/Card.jsx': 'export default () => null;\n', 'src/theme.css': ':root {}\n'},
  'index': {'src/Card.jsx': 'import clsx from "clsx";\n'
                            '\n'
                            'import "./theme.css";\n'
                            'import styles from "./Card.module.css";\n'
                            '\n'
                            'export default function Card({ title, wide }) {\n'
                            '  return <div className={clsx(styles.card, wide && '
                            'styles.wide)}>{title}</div>;\n'
                            '}\n'},
  'worktree': {'src/Card.module.css': '.card {}\n.wide {}\n'},
  'expect': [{'missing': 'src/Card.module.css', 'importer': 'src/Card.jsx', 'line': 4}]},
 {'id': 'r2-js-asset-query-suffix-tracked',
  'category': 'js-assets',
  'label': 'intact',
  'head': {'src/icons/check.svg': '<svg/>\n',
           'src/styles/app.css': 'body {}\n',
           'src/data/plans.json': '[]\n'},
  'index': {'src/main.tsx': 'import CheckIcon from "./icons/check.svg?react";\n'
                            'import raw from "./icons/check.svg?raw";\n'
                            'import "./styles/app.css";\n'
                            'import plans from "./data/plans.json";\n'
                            '\n'
                            'console.log(CheckIcon, raw, plans);\n'},
  'worktree': {'src/icons/check.svg': '<svg viewBox="0 0 1 1"/>\n'},
  'expect': []},
 {'id': 'r2-ts-type-reexport-untracked',
  'category': 'js-reexport',
  'label': 'omission',
  'head': {'src/billing/index.ts': 'export { charge } from "./charge";\n',
           'src/billing/charge.ts': 'export const charge = 1;\n'},
  'index': {'src/billing/index.ts': 'export { charge } from "./charge";\n'
                                    'export type { Plan, Tier } from "./plan";\n'},
  'worktree': {'src/billing/plan.ts': "export type Tier = 'a';\nexport interface Plan { tier: Tier }\n"},
  'expect': [{'missing': 'src/billing/plan.ts', 'importer': 'src/billing/index.ts', 'line': 2}]},
 {'id': 'r2-ts-inline-type-name-unstaged',
  'category': 'js-partial',
  'label': 'omission',
  'head': {'src/money.ts': 'export function format(v: number) {\n  return v.toFixed(2);\n}\n',
           'src/invoice.ts': 'export {};\n'},
  'index': {'src/invoice.ts': 'import {\n'
                              '  format,\n'
                              '  type Currency,\n'
                              '} from "./money";\n'
                              '\n'
                              'export interface Invoice {\n'
                              '  total: number;\n'
                              '  currency: Currency;\n'
                              '}\n'
                              '\n'
                              'export const describe = (i: Invoice) => `${format(i.total)} '
                              '${i.currency}`;\n'},
  'worktree': {'src/money.ts': 'export type Currency = "EUR" | "USD";\n'
                               '\n'
                               'export function format(v: number) {\n'
                               '  return v.toFixed(2);\n'
                               '}\n'},
  'expect': [{'missing': 'src/money.ts', 'importer': 'src/invoice.ts', 'line': 1}]},
 {'id': 'r2-ts-third-party-type-imports',
  'category': 'js-partial',
  'label': 'intact',
  'head': {'src/server.ts': 'export {};\n'},
  'index': {'src/server.ts': 'import type { IncomingMessage, ServerResponse } from "node:http";\n'
                             'import type { Logger } from "pino";\n'
                             'import { type ZodTypeAny, z } from "zod";\n'
                             '\n'
                             'export type Handler = (req: IncomingMessage, res: ServerResponse, log: Logger) '
                             '=> void;\n'
                             '\n'
                             'export const schema: ZodTypeAny = z.object({});\n'},
  'worktree': {'src/pino.ts': 'export type Logger = unknown;\n', 'src/zod.ts': 'export const z = 1;\n'},
  'expect': []},
 {'id': 'r2-tsx-named-import-of-default-only',
  'category': 'js-partial',
  'label': 'omission',
  'head': {'ui/Modal.tsx': 'export default function Modal() {\n  return null;\n}\n',
           'ui/Confirm.tsx': 'export {};\n'},
  'index': {'ui/Confirm.tsx': 'import { Modal, ModalFooter } from "./Modal";\n'
                              '\n'
                              'export function Confirm({ onOk }: { onOk: () => void }) {\n'
                              '  return (\n'
                              '    <Modal>\n'
                              "      <p>Are you sure? This can't be undone.</p>\n"
                              '      <ModalFooter onOk={onOk} />\n'
                              '    </Modal>\n'
                              '  );\n'
                              '}\n'},
  'worktree': {'ui/Modal.tsx': 'export function Modal({ children }: any) {\n'
                               '  return <div>{children}</div>;\n'
                               '}\n'
                               '\n'
                               'export function ModalFooter({ onOk }: any) {\n'
                               '  return <button onClick={onOk}>OK</button>;\n'
                               '}\n'
                               '\n'
                               'export default Modal;\n'},
  'expect': [{'missing': 'ui/Modal.tsx', 'importer': 'ui/Confirm.tsx', 'line': 1}]},
 {'id': 'r2-ts-default-and-named-via-export-list',
  'category': 'js-partial',
  'label': 'intact',
  'head': {'ui/Modal.tsx': 'function Modal() {\n'
                           '  return null;\n'
                           '}\n'
                           'type ModalProps = { open: boolean };\n'
                           'function Footer() {\n'
                           '  return null;\n'
                           '}\n'
                           'export type { ModalProps };\n'
                           'export { Modal as default, Footer as ModalFooter };\n'},
  'index': {'ui/Confirm.tsx': 'import Modal, { ModalFooter, type ModalProps } from "./Modal";\n'
                              '\n'
                              'export function Confirm(props: ModalProps) {\n'
                              '  return (\n'
                              '    <Modal {...props}>\n'
                              '      <ModalFooter />\n'
                              '    </Modal>\n'
                              '  );\n'
                              '}\n'},
  'worktree': {'ui/Modal.tsx': 'function Modal() {\n'
                               '  return null;\n'
                               '}\n'
                               'type ModalProps = { open: boolean };\n'
                               'function Footer() {\n'
                               '  return null;\n'
                               '}\n'
                               'function Header() {\n'
                               '  return null;\n'
                               '}\n'
                               'export type { ModalProps };\n'
                               'export { Modal as default, Footer as ModalFooter, Header };\n'},
  'expect': []},
 {'id': 'r2-ts-barrel-two-level-untracked',
  'category': 'js-reexport',
  'label': 'omission',
  'head': {'src/components/index.ts': 'export * from "./forms";\n',
           'src/components/forms/index.ts': 'export * from "./TextField";\n',
           'src/components/forms/TextField.tsx': 'export const TextField = () => null;\n',
           'src/pages/signup.tsx': 'export {};\n'},
  'index': {'src/components/forms/index.ts': 'export * from "./TextField";\nexport * from "./DatePicker";\n',
            'src/pages/signup.tsx': 'import { DatePicker, TextField } from "../components";\n'
                                    '\n'
                                    'export function Signup() {\n'
                                    '  return (\n'
                                    '    <form>\n'
                                    '      <TextField />\n'
                                    '      <DatePicker />\n'
                                    '    </form>\n'
                                    '  );\n'
                                    '}\n'},
  'worktree': {'src/components/forms/DatePicker.tsx': 'export const DatePicker = () => null;\n'},
  'expect': [{'missing': 'src/components/forms/DatePicker.tsx',
              'importer': 'src/components/forms/index.ts',
              'line': 2}]},
 {'id': 'r2-ts-barrel-two-level-name-unstaged',
  'category': 'js-reexport',
  'label': 'omission',
  'head': {'src/lib/index.ts': 'export * from "./bank";\n',
           'src/lib/bank/index.ts': 'export * from "./iban";\n',
           'src/lib/bank/iban.ts': 'export const isIBAN = (s: string) => s.length > 14;\n',
           'src/checkout.ts': 'export {};\n'},
  'index': {'src/checkout.ts': 'import { formatIBAN, isIBAN } from "./lib";\n'
                               '\n'
                               'export function showAccount(value: string): string {\n'
                               '  if (!isIBAN(value)) {\n'
                               '    throw new Error("not an IBAN");\n'
                               '  }\n'
                               '  return formatIBAN(value);\n'
                               '}\n'},
  'worktree': {'src/lib/bank/iban.ts': 'export const isIBAN = (s: string) => s.length > 14;\n'
                                       'export const formatIBAN = (s: string) => s.replace(/(.{4})/g, "$1 '
                                       '");\n'},
  'expect': [{'missing': 'src/lib/bank/iban.ts', 'importer': 'src/checkout.ts', 'line': 1}]},
 {'id': 'r2-ts-barrel-two-level-intact',
  'category': 'js-reexport',
  'label': 'intact',
  'head': {'src/lib/index.ts': 'export * from "./bank";\nexport * as dates from "./dates";\n',
           'src/lib/bank/index.ts': 'export * from "./iban";\nexport { default as bic } from "./bic";\n',
           'src/lib/bank/iban.ts': 'export const isIBAN = (s: string) => true;\n',
           'src/lib/bank/bic.ts': 'export default (s: string) => s;\n',
           'src/lib/dates.ts': 'export const today = () => 1;\n'},
  'index': {'src/checkout.ts': 'import { isIBAN, bic, dates } from "./lib";\n'
                               '\n'
                               'console.log(isIBAN(bic(String(dates.today()))));\n'},
  'worktree': {'src/lib/bank/iban.ts': 'export const isIBAN = (s: string) => s.length > 0;\n'
                                       'export const draft = 1;\n'},
  'expect': []},
 {'id': 'r2-ts-barrel-external-star',
  'category': 'js-reexport',
  'label': 'intact',
  'head': {'src/ui/index.ts': 'export * from "@radix-ui/react-dialog";\nexport * from "./button";\n',
           'src/ui/button.ts': 'export const Button = 1;\n'},
  'index': {'src/page.ts': 'import { Button, Dialog, Portal } from "./ui";\n'
                           '\n'
                           'console.log(Button, Dialog, Portal);\n'},
  'worktree': {'src/ui/button.ts': 'export const Button = 2;\n',
               'src/ui/dialog.ts': 'export const Draft = 1;\n'},
  'expect': []},
 {'id': 'r2-ts-paths-second-target-untracked',
  'category': 'ts-config',
  'label': 'omission',
  'head': {'tsconfig.base.json': '{"compilerOptions": {"baseUrl": ".", "paths": {"@app/*": ["src/*", '
                                 '"overrides/*"]}}}\n',
           'tsconfig.json': '{\n'
                            '  "extends": "./tsconfig.base.json",\n'
                            '  "compilerOptions": { "strict": true }\n'
                            '}\n',
           'src/index.ts': 'export {};\n'},
  'index': {'src/index.ts': 'import { readFile } from "node:fs/promises";\n'
                            '\n'
                            'import { branding } from "@app/theme/branding";\n'
                            '\n'
                            'export async function boot(path: string) {\n'
                            '  return { branding, config: await readFile(path, "utf8") };\n'
                            '}\n'},
  'worktree': {'overrides/theme/branding.ts': "export const branding = { name: 'x' };\n"},
  'expect': [{'missing': 'overrides/theme/branding.ts', 'importer': 'src/index.ts', 'line': 3}]},
 {'id': 'r2-ts-paths-first-target-wins',
  'category': 'ts-config',
  'label': 'intact',
  'head': {'tsconfig.json': '{"compilerOptions": {"baseUrl": ".", "paths": {"@app/*": ["src/*", '
                            '"overrides/*"]}}}\n',
           'src/theme/branding.ts': 'export const branding = 1;\n'},
  'index': {'src/index.ts': 'import { branding } from "@app/theme/branding";\n\nconsole.log(branding);\n'},
  'worktree': {'overrides/theme/branding.ts': 'export const branding = 2;\n'},
  'expect': []},
 {'id': 'r2-ts-child-paths-replace-parent',
  'category': 'ts-config',
  'label': 'intact',
  'head': {'tsconfig.base.json': '{"compilerOptions": {"paths": {"~/*": ["./legacy/*"]}}}\n',
           'app/tsconfig.json': '{"extends": "../tsconfig.base.json", "compilerOptions": {"paths": {"~/*": '
                                '["./src/*"]}}}\n',
           'app/src/api.ts': 'export const api = 1;\n'},
  'index': {'app/src/main.ts': 'import { api } from "~/api";\n\nconsole.log(api);\n'},
  'worktree': {'legacy/api.ts': 'export const api = 0;\n'},
  'expect': []},
 {'id': 'r2-ts-same-alias-per-package',
  'category': 'ts-config',
  'label': 'omission',
  'head': {'packages/admin/tsconfig.json': '{"compilerOptions": {"paths": {"@/*": ["./src/*"]}}}\n',
           'packages/store/tsconfig.json': '{"compilerOptions": {"paths": {"@/*": ["./src/*"]}}}\n',
           'packages/admin/src/utils/price.ts': 'export const price = 1;\n',
           'packages/store/src/cart.ts': 'export {};\n'},
  'index': {'packages/store/src/cart.ts': 'import { price } from "@/utils/price";\n'
                                          '\n'
                                          'export const total = (count: number) => count * price;\n'},
  'worktree': {'packages/store/src/utils/price.ts': 'export const price = 2;\n'},
  'expect': [{'missing': 'packages/store/src/utils/price.ts',
              'importer': 'packages/store/src/cart.ts',
              'line': 1}]},
 {'id': 'r2-ts-alias-no-config-for-importer',
  'category': 'ambiguous',
  'label': 'intact',
  'head': {'packages/admin/tsconfig.json': '{"compilerOptions": {"paths": {"@/*": ["./src/*"]}}}\n',
           'packages/store/tsconfig.json': '{"compilerOptions": {"paths": {"@/*": ["./src/*"]}}}\n',
           'scripts/seed.ts': 'export {};\n'},
  'index': {'scripts/seed.ts': 'import { db } from "@/db";\n\nawait db.seed();\n'},
  'worktree': {'packages/admin/src/db.ts': 'export const db = null;\n',
               'packages/store/src/db.ts': 'export const db = null;\n'},
  'expect': []},
 {'id': 'r2-ts-monorepo-contract-name-unstaged',
  'category': 'js-partial',
  'label': 'omission',
  'head': {'package.json': '{"private": true, "workspaces": ["packages/*"]}\n',
           'packages/contracts/src/events.ts': 'export interface UserCreated { id: string }\n',
           'packages/api/src/publish.ts': 'export {};\n'},
  'index': {'packages/api/src/publish.ts': 'import { randomUUID } from "node:crypto";\n'
                                           '\n'
                                           'import {\n'
                                           '  USER_DELETED,\n'
                                           '  type UserCreated,\n'
                                           '} from "../../contracts/src/events";\n'
                                           '\n'
                                           'export function publish(event: UserCreated) {\n'
                                           '  return { id: randomUUID(), topic: USER_DELETED, event };\n'
                                           '}\n'},
  'worktree': {'packages/contracts/src/events.ts': 'export interface UserCreated { id: string }\n'
                                                   'export const USER_DELETED = "user.deleted";\n'},
  'expect': [{'missing': 'packages/contracts/src/events.ts',
              'importer': 'packages/api/src/publish.ts',
              'line': 3}]},
 {'id': 'r2-cjs-object-exports-name-unstaged',
  'category': 'js-cjs',
  'label': 'omission',
  'head': {'lib/crypto.js': 'const crypto = require("crypto");\n'
                            '\n'
                            'function hashPassword(p) {\n'
                            '  return crypto.createHash("sha256").update(p).digest("hex");\n'
                            '}\n'
                            '\n'
                            'module.exports = {\n'
                            '  hashPassword,\n'
                            '};\n',
           'routes/login.js': 'module.exports = () => {};\n'},
  'index': {'routes/login.js': '"use strict";\n'
                               '\n'
                               'const express = require("express");\n'
                               'const { hashPassword, verifyPassword } = require("../lib/crypto");\n'
                               '\n'
                               'const router = express.Router();\n'
                               '\n'
                               'router.post("/login", (req, res) => {\n'
                               '  if (!verifyPassword(req.body.password, hashPassword("x"))) {\n'
                               '    return res.status(401).send("Wrong password, try \'again\'");\n'
                               '  }\n'
                               '  res.sendStatus(204);\n'
                               '});\n'
                               '\n'
                               'module.exports = router;\n'},
  'worktree': {'lib/crypto.js': 'const crypto = require("crypto");\n'
                                '\n'
                                'function hashPassword(p) {\n'
                                '  return crypto.createHash("sha256").update(p).digest("hex");\n'
                                '}\n'
                                '\n'
                                'function verifyPassword(p, h) {\n'
                                '  return hashPassword(p) === h;\n'
                                '}\n'
                                '\n'
                                'module.exports = {\n'
                                '  hashPassword,\n'
                                '  verifyPassword,\n'
                                '};\n'},
  'expect': [{'missing': 'lib/crypto.js', 'importer': 'routes/login.js', 'line': 4}]},
 {'id': 'r2-cjs-exports-dot-property-unstaged',
  'category': 'js-cjs',
  'label': 'omission',
  'head': {'util/strings.js': 'exports.upper = (s) => s.toUpperCase();\n', 'cli.js': 'console.log(0);\n'},
  'index': {'cli.js': '#!/usr/bin/env node\n'
                      'const upper = require("./util/strings").upper;\n'
                      'const kebab = require("./util/strings").kebab;\n'
                      '\n'
                      'const [, , word = "Hello World"] = process.argv;\n'
                      'console.log(upper(word), kebab(word));\n'},
  'worktree': {'util/strings.js': 'exports.upper = (s) => s.toUpperCase();\n'
                                  'exports.kebab = (s) => s.toLowerCase().replace(/\\s+/g, "-");\n'},
  'expect': [{'missing': 'util/strings.js', 'importer': 'cli.js', 'line': 3}]},
 {'id': 'r2-cjs-reexport-impl-untracked',
  'category': 'js-cjs',
  'label': 'omission',
  'head': {'lib/index.js': 'module.exports = {};\n', 'test/smoke.js': 'require("../lib");\n'},
  'index': {'lib/index.js': '"use strict";\n'
                            '\n'
                            '// v2 implementation\n'
                            'module.exports = require("./v2/impl");\n'},
  'worktree': {'lib/v2/impl.js': 'module.exports = { ok: true };\n'},
  'expect': [{'missing': 'lib/v2/impl.js', 'importer': 'lib/index.js', 'line': 4}]},
 {'id': 'r2-cjs-object-assign-spread',
  'category': 'js-cjs',
  'label': 'intact',
  'head': {'config/base.js': 'module.exports = { port: 1, host: "x" };\n',
           'config/index.js': 'const base = require("./base");\n'
                              '\n'
                              'module.exports = Object.assign({}, base, { env: process.env.NODE_ENV });\n'},
  'index': {'server.js': 'const { port, host, env } = require("./config");\n'
                         '\n'
                         'console.log(port, host, env);\n'},
  'worktree': {'config/base.js': 'module.exports = { port: 2, host: "x" };\n'},
  'expect': []},
 {'id': 'r2-cjs-factory-exports',
  'category': 'js-cjs',
  'label': 'intact',
  'head': {'db/client.js': 'const { createClient } = require("redis");\n'
                           '\n'
                           'module.exports = createClient();\n'},
  'index': {'worker.js': 'const { get, set, quit } = require("./db/client");\n'
                         '\n'
                         'module.exports = { get, set, quit };\n'},
  'worktree': {'db/client.js': 'const { createClient } = require("redis");\n'
                               '\n'
                               '// TODO retries\n'
                               'module.exports = createClient();\n'},
  'expect': []},
 {'id': 'r2-cjs-computed-exports-loop',
  'category': 'js-cjs',
  'label': 'intact',
  'head': {'errors.js': 'for (const name of ["NotFound", "Forbidden"]) {\n'
                        '  module.exports[name] = class extends Error {};\n'
                        '}\n'},
  'index': {'api.js': 'const { NotFound, Forbidden } = require("./errors");\n'
                      '\n'
                      'module.exports = [NotFound, Forbidden];\n'},
  'worktree': {'errors.js': 'for (const name of ["NotFound", "Forbidden", "Gone"]) {\n'
                            '  module.exports[name] = class extends Error {};\n'
                            '}\n'},
  'expect': []},
 {'id': 'r2-js-symbol-rename-caller-unstaged',
  'category': 'js-rename',
  'label': 'omission',
  'head': {'src/api/users.js': 'export async function fetchUser(id) {\n  return { id };\n}\n',
           'src/views/profile.js': 'import { fetchUser } from "../api/users.js";\n'
                                   '\n'
                                   'export const show = (id) => fetchUser(id);\n'},
  'index': {'src/api/users.js': 'export async function getUser(id) {\n  return { id };\n}\n'},
  'worktree': {'src/views/profile.js': 'import { getUser } from "../api/users.js";\n'
                                       '\n'
                                       'export const show = (id) => getUser(id);\n'},
  'expect': [{'missing': 'src/views/profile.js', 'importer': 'src/views/profile.js', 'line': 1}]},
 {'id': 'r2-ts-symbol-rename-through-barrel',
  'category': 'js-rename',
  'label': 'omission',
  'head': {'src/widgets/Chart.tsx': 'export function Chart() {\n  return null;\n}\n',
           'src/widgets/index.ts': 'export { Chart } from "./Chart";\n',
           'src/Dashboard.tsx': 'import React from "react";\n'
                                'import { Chart } from "./widgets";\n'
                                '\n'
                                'export const Dashboard = () => <Chart />;\n'},
  'index': {'src/widgets/Chart.tsx': 'export function LineChart() {\n  return null;\n}\n',
            'src/widgets/index.ts': 'export { LineChart } from "./Chart";\n'},
  'worktree': {'src/Dashboard.tsx': 'import React from "react";\n'
                                    'import { LineChart } from "./widgets";\n'
                                    '\n'
                                    'export const Dashboard = () => <LineChart />;\n'},
  'expect': [{'missing': 'src/Dashboard.tsx', 'importer': 'src/Dashboard.tsx', 'line': 2}]},
 {'id': 'r2-js-symbol-rename-with-compat-alias',
  'category': 'js-rename',
  'label': 'intact',
  'head': {'src/api/users.js': 'export function fetchUser(id) {\n  return id;\n}\n',
           'src/views/profile.js': 'import { fetchUser } from "../api/users.js";\n'
                                   '\n'
                                   'export const show = fetchUser;\n'},
  'index': {'src/api/users.js': 'export function getUser(id) {\n'
                                '  return id;\n'
                                '}\n'
                                '\n'
                                '/** @deprecated */\n'
                                'export { getUser as fetchUser };\n'},
  'worktree': {'src/views/profile.js': 'import { getUser } from "../api/users.js";\n'
                                       '\n'
                                       'export const show = getUser;\n'},
  'expect': []},
 {'id': 'r2-ts-delete-with-all-callers',
  'category': 'js-delete',
  'label': 'intact',
  'head': {'src/legacy/track.ts': 'export const track = (e: string) => e;\n',
           'src/legacy/index.ts': 'export * from "./track";\n',
           'src/a.ts': 'import { track } from "./legacy";\n\ntrack("a");\n',
           'src/b.ts': 'import { track } from "./legacy/track";\n\ntrack("b");\n'},
  'index': {'src/legacy/track.ts': None,
            'src/legacy/index.ts': None,
            'src/a.ts': 'export {};\n// was: import { track } from "./legacy";\n',
            'src/b.ts': 'export {};\n'},
  'expect': []},
 {'id': 'r2-js-delete-barrel-line-left',
  'category': 'js-delete',
  'label': 'omission',
  'head': {'src/hooks/index.js': 'export * from "./useAuth";\n'
                                 'export * from "./useTheme";\n'
                                 'export * from "./useToast";\n',
           'src/hooks/useAuth.js': 'export const useAuth = () => 1;\n',
           'src/hooks/useTheme.js': 'export const useTheme = () => 2;\n',
           'src/hooks/useToast.js': 'export const useToast = () => 3;\n',
           'src/App.js': 'import { useAuth } from "./hooks";\n\nuseAuth();\n'},
  'index': {'src/hooks/useTheme.js': None},
  'expect': [{'missing': 'src/hooks/useTheme.js', 'importer': 'src/hooks/index.js', 'line': 2}]},
 {'id': 'r2-ts-move-folder-with-callers',
  'category': 'js-rename',
  'label': 'intact',
  'head': {'src/util/date.ts': 'import { pad } from "./pad";\nexport const day = (n: number) => pad(n);\n',
           'src/util/pad.ts': 'export const pad = (n: number) => String(n).padStart(2, "0");\n',
           'src/report.ts': 'import { day } from "./util/date";\n\nday(1);\n',
           'tsconfig.json': '{"compilerOptions": {"paths": {"#/*": ["./src/*"]}}}\n',
           'src/cli.ts': 'import { pad } from "#/util/pad";\n\npad(2);\n'},
  'moves': [('src/util', 'src/shared')],
  'index': {'src/report.ts': 'import { day } from "./shared/date";\n\nday(1);\n',
            'src/cli.ts': 'import { pad } from "#/shared/pad";\n\npad(2);\n'},
  'expect': []},
 {'id': 'r2-js-move-deeper-own-import-broken',
  'category': 'js-rename',
  'label': 'omission',
  'head': {'src/config.js': 'export default { retries: 3 };\n',
           'src/net/http.js': 'export const get = () => 1;\n',
           'src/retry.js': 'import config from "./config.js";\n\nexport const retries = config.retries;\n',
           'src/main.js': 'import { retries } from "./retry.js";\n\nconsole.log(retries);\n'},
  'moves': [('src/retry.js', 'src/net/retry.js')],
  'index': {'src/main.js': 'import { retries } from "./net/retry.js";\n\nconsole.log(retries);\n'},
  'worktree': {'src/net/retry.js': 'import config from "../config.js";\n'
                                   '\n'
                                   'export const retries = config.retries;\n'},
  'expect': [{'missing': 'src/net/retry.js', 'importer': 'src/net/retry.js', 'line': 1}]},
 {'id': 'r2-tsx-docs-page-code-samples',
  'category': 'comments-strings',
  'label': 'intact',
  'head': {'docs/src/Table.tsx': 'export function Table<T>(_: { rows: T[] }) { return null; }\n',
           'docs/src/Guide.tsx': 'export {};\n'},
  'index': {'docs/src/Guide.tsx': 'import { Table } from "./Table";\n'
                                  '\n'
                                  'type Row = { id: number; note: string };\n'
                                  '\n'
                                  'const sample = `\n'
                                  '  import { useSecret } from "./useSecret";\n'
                                  '  export * from "./internal";\n'
                                  '`;\n'
                                  '\n'
                                  '/**\n'
                                  ' * @example\n'
                                  ' * import Demo from "./Demo";\n'
                                  ' */\n'
                                  'export function Guide() {\n'
                                  '  const rows: Array<Row> = [{ id: 1, note: "run require(\'./useSecret\') '
                                  'first" }];\n'
                                  '  return (\n'
                                  '    <article>\n'
                                  "      <h1>Here's how you'd import it</h1>\n"
                                  '      <p>Write import Demo from "./Demo"; at the top. That\'s all.</p>\n'
                                  '      <pre>{sample}</pre>\n'
                                  '      <code>{\'const x = require("./internal")\'}</code>\n'
                                  '      <Table<Row> rows={rows} />\n'
                                  '      {/* <Demo /> comes from import("./Demo") */}\n'
                                  '    </article>\n'
                                  '  );\n'
                                  '}\n'},
  'worktree': {'docs/src/useSecret.ts': 'export const useSecret = 1;\n',
               'docs/src/internal.ts': 'export const a = 1;\n',
               'docs/src/Demo.tsx': 'export default () => null;\n'},
  'expect': []},
 {'id': 'r2-py-codegen-templates',
  'category': 'comments-strings',
  'label': 'intact',
  'head': {'gen/__init__.py': '', 'gen/build.py': "def build():\n    return ''\n"},
  'index': {'gen/build.py': '"""Generate client modules.\n'
                            '\n'
                            'The output looks like::\n'
                            '\n'
                            '    from gen.runtime import Client\n'
                            '"""\n'
                            'import logging\n'
                            'import textwrap\n'
                            '\n'
                            'HEADER = textwrap.dedent(\n'
                            '    """\n'
                            '    from gen.runtime import Client\n'
                            '    import gen.schema as schema\n'
                            '    """\n'
                            ')\n'
                            '\n'
                            'log = logging.getLogger(__name__)\n'
                            '\n'
                            '\n'
                            'def build(name: str) -> str:\n'
                            '    log.info("from gen import runtime failed? regenerate %s", name)\n'
                            '    body = f"from gen.runtime import {name}\\n"\n'
                            '    # from gen.schema import Field\n'
                            "    return HEADER + body + r'import gen.runtime'\n"},
  'worktree': {'gen/runtime.py': 'class Client:\n    pass\n', 'gen/schema.py': 'Field = 1\n'},
  'expect': []},
 {'id': 'r2-ts-jsdoc-import-type-comment',
  'category': 'comments-strings',
  'label': 'intact',
  'head': {'eslint.config.js': 'export default [];\n'},
  'index': {'eslint.config.js': 'import js from "@eslint/js";\n'
                                '\n'
                                '// import custom from "./eslint-rules/custom.js";\n'
                                '/** @type {import("./eslint-rules/types").Config} */\n'
                                'const config = [\n'
                                '  js.configs.recommended,\n'
                                '  {\n'
                                '    ignores: ["dist/**", "**/*.generated.*"],\n'
                                '    rules: { "no-restricted-imports": ["error", { patterns: '
                                '["./eslint-rules/*"] }] },\n'
                                '  },\n'
                                '];\n'
                                '\n'
                                'export default config;\n'},
  'worktree': {'eslint-rules/custom.js': 'export default {};\n',
               'eslint-rules/types.ts': 'export type Config = unknown;\n'},
  'expect': []},
 {'id': 'r2-py-ignored-protobuf',
  'category': 'ignored',
  'label': 'intact',
  'head': {'.gitignore': '*_pb2.py\n*_pb2_grpc.py\n',
           'rpc/__init__.py': '',
           'proto/user.proto': 'syntax = "proto3";\n'},
  'index': {'rpc/server.py': 'import logging\n'
                             'from concurrent import futures\n'
                             '\n'
                             'from rpc import user_pb2\n'
                             'from rpc.user_pb2_grpc import add_UserServicer_to_server\n'
                             '\n'
                             '\n'
                             'def serve(servicer):\n'
                             '    pool = futures.ThreadPoolExecutor()\n'
                             '    add_UserServicer_to_server(servicer, pool)\n'
                             '    logging.info("serving %s", user_pb2.DESCRIPTOR)\n'},
  'worktree': {'rpc/user_pb2.py': "DESCRIPTOR = 'x'\n",
               'rpc/user_pb2_grpc.py': 'def add_UserServicer_to_server(a, b):\n    pass\n'},
  'expect': []},
 {'id': 'r2-ts-ignored-generated-client',
  'category': 'ignored',
  'label': 'intact',
  'head': {'.gitignore': '/src/generated/\n*.generated.ts\n.env\n',
           'codegen.yml': 'schema: schema.graphql\n'},
  'index': {'src/db.ts': 'import { PrismaClient } from "./generated/client";\n'
                         '\n'
                         'export const db = new PrismaClient();\n',
            'src/query.ts': 'import { db } from "./db";\n'
                            'import type { UserQuery } from "./user.generated";\n'
                            'import { GetUserDocument } from "./user.generated";\n'
                            '\n'
                            'export const load = (): Promise<UserQuery> => db.query(GetUserDocument);\n'},
  'worktree': {'src/generated/client/index.ts': 'export class PrismaClient {}\n',
               'src/user.generated.ts': 'export type UserQuery = unknown;\n'
                                        'export const GetUserDocument = {};\n'},
  'expect': []},
 {'id': 'r2-js-ignored-workspace-dist',
  'category': 'ignored',
  'label': 'intact',
  'head': {'.gitignore': 'dist\ncoverage\n', 'packages/core/src/index.ts': 'export const core = 1;\n'},
  'index': {'packages/app/test/smoke.mjs': 'import assert from "node:assert";\n'
                                           'import { core } from "../../core/dist/index.js";\n'
                                           '\n'
                                           'assert.ok(core);\n'},
  'worktree': {'packages/core/dist/index.js': 'export const core = 1;\n'},
  'expect': []},
 {'id': 'r2-py-ignored-dir-but-real-module-missed',
  'category': 'ignored',
  'label': 'omission',
  'head': {'.gitignore': 'data/\n/local/\n*.log\n', 'pipeline/__init__.py': ''},
  'index': {'pipeline/run.py': 'import logging\n'
                               '\n'
                               'from pipeline.data_loader import load\n'
                               'from pipeline.local import paths\n'
                               '\n'
                               '\n'
                               'def run():\n'
                               '    logging.getLogger("run.log").info(paths)\n'
                               '    return load()\n'},
  'worktree': {'pipeline/data_loader.py': 'def load():\n    return []\n',
               'pipeline/local.py': 'paths = []\n',
               'data/big.csv': 'a\n'},
  'expect': [{'missing': 'pipeline/data_loader.py', 'importer': 'pipeline/run.py', 'line': 3},
             {'missing': 'pipeline/local.py', 'importer': 'pipeline/run.py', 'line': 4}]},
 {'id': 'r2-py-django-style-commit',
  'category': 'intact',
  'label': 'intact',
  'head': {'manage.py': 'import os\nimport sys\n', 'shop/__init__.py': '', 'accounts/__init__.py': ''},
  'index': {'accounts/models.py': 'class Account:\n    pass\n',
            'shop/models.py': 'from accounts.models import Account\n\n\nclass Order:\n    owner = Account\n',
            'shop/forms.py': 'from .models import Order\n\n\nclass OrderForm:\n    model = Order\n',
            'shop/views.py': 'import json\n'
                             'import logging\n'
                             'from functools import wraps\n'
                             '\n'
                             'from accounts.models import Account as UserAccount\n'
                             'from shop import forms, models\n'
                             'from shop.forms import (\n'
                             '    OrderForm,\n'
                             ')\n'
                             '\n'
                             'from . import (\n'
                             '    models as shop_models,\n'
                             ')\n'
                             '\n'
                             'log = logging.getLogger(__name__)\n'
                             '\n'
                             '\n'
                             'def create(request):\n'
                             '    from .signals import order_created\n'
                             '\n'
                             '    form = OrderForm()\n'
                             '    order_created(form)\n'
                             '    return json.dumps([forms.__name__, models.Order is shop_models.Order, '
                             'UserAccount.__name__])\n',
            'shop/signals.py': 'def order_created(form):\n    return form\n'},
  'worktree': {'shop/admin.py': 'from shop.models import Order\n'},
  'expect': []},
 {'id': 'r2-py-stdlib-lookalikes',
  'category': 'intact',
  'label': 'intact',
  'head': {'app/__init__.py': '', 'app/email.py': "def address():\n    return 'a@example.test'\n"},
  'index': {'app/notify.py': 'import queue\n'
                             'from email.message import EmailMessage\n'
                             'from logging.handlers import QueueHandler\n'
                             '\n'
                             'import yaml\n'
                             '\n'
                             'from .email import address\n'
                             '\n'
                             '\n'
                             'def build():\n'
                             '    message = EmailMessage()\n'
                             '    message["To"] = address()\n'
                             '    return message, QueueHandler(queue.Queue()), yaml\n'},
  'worktree': {'message.py': 'pass\n',
               'handlers.py': 'pass\n',
               'tools/yaml.py': 'pass\n',
               'app/queue_old.py': 'pass\n'},
  'expect': []},
 {'id': 'r2-ts-next-style-commit',
  'category': 'intact',
  'label': 'intact',
  'head': {'tsconfig.json': '{"compilerOptions": {"baseUrl": ".", "paths": {"@/*": ["./*"]}, "jsx": '
                            '"preserve"}, "include": ["**/*.ts", "**/*.tsx"]}\n'},
  'index': {'lib/db.ts': 'export const db = { posts: () => [] };\n',
            'components/PostList.tsx': 'export default function PostList({ posts }: { posts: unknown[] }) {\n'
                                       '  return <ul>{posts.length}</ul>;\n'
                                       '}\n',
            'app/posts/styles.module.css': '.page {}\n',
            'app/posts/page.tsx': 'import type { Metadata } from "next";\n'
                                  'import Link from "next/link";\n'
                                  'import { notFound } from "next/navigation";\n'
                                  '\n'
                                  'import PostList from "@/components/PostList";\n'
                                  'import { db } from "@/lib/db";\n'
                                  '\n'
                                  'import styles from "./styles.module.css";\n'
                                  '\n'
                                  'export const metadata: Metadata = { title: "Reader\'s posts" };\n'
                                  '\n'
                                  'export default async function Page() {\n'
                                  '  const posts = await db.posts();\n'
                                  '  if (!posts) notFound();\n'
                                  '  return (\n'
                                  '    <main className={styles.page}>\n'
                                  '      <Link href="/">Back to what\'s new</Link>\n'
                                  '      <PostList posts={posts} />\n'
                                  '    </main>\n'
                                  '  );\n'
                                  '}\n'},
  'worktree': {'components/PostCard.tsx': 'export default () => null;\n'},
  'expect': []},
 {'id': 'r2-docs-config-commit-with-wip',
  'category': 'unrelated',
  'label': 'intact',
  'head': {'README.md': 'x\n',
           'app/__init__.py': '',
           'app/core.py': 'def run():\n    return 1\n',
           'app/main.py': 'from app.core import run\n',
           '.github/workflows/ci.yml': 'on: push\n'},
  'index': {'README.md': 'x\n\nSee docs/usage.md.\n',
            'docs/usage.md': '```python\nfrom app.wip import thing\n```\n',
            '.github/workflows/ci.yml': 'on: [push, pull_request]\n',
            'pyproject.toml': '[project]\nname = "app"\nversion = "1"\n'},
  'worktree': {'app/wip.py': 'thing = 1\n',
               'app/core.py': 'def run():\n    return helper()\n\n\ndef helper():\n    return 2\n',
               'app/main.py': 'from app.core import run, helper\nfrom app.wip import thing\n'},
  'expect': []},
 {'id': 'r2-py-conftest-intact-with-debug-files',
  'category': 'unrelated',
  'label': 'intact',
  'head': {'tests/__init__.py': '', 'tests/factories.py': 'def make():\n    return 1\n'},
  'index': {'tests/conftest.py': 'import pytest\n'
                                 '\n'
                                 'from tests.factories import make\n'
                                 '\n'
                                 '\n'
                                 '@pytest.fixture\n'
                                 'def item():\n'
                                 '    return make()\n'},
  'worktree': {'tests/tmp_debug.py': 'from tests.factories import make\nfrom tests.scratch import x\n',
               'tests/scratch.py': 'x = 1\n'},
  'expect': []},
 {'id': 'r2-hard-flask-template',
  'category': 'hard',
  'label': 'hard',
  'head': {'web/__init__.py': '',
           'web/templates/base.html': '<html></html>\n',
           'web/views.py': "def index():\n    return ''\n"},
  'index': {'web/views.py': 'from flask import render_template\n'
                            '\n'
                            '\n'
                            'def invoice(order):\n'
                            '    return render_template("invoice.html", order=order)\n'},
  'worktree': {'web/templates/invoice.html': "{% extends 'base.html' %}\n"},
  'expect': [{'missing': 'web/templates/invoice.html', 'importer': 'web/views.py', 'line': 5}]},
 {'id': 'r2-hard-subprocess-script',
  'category': 'hard',
  'label': 'hard',
  'head': {'deploy.py': 'print(0)\n'},
  'index': {'deploy.py': 'import subprocess\n'
                         'import sys\n'
                         '\n'
                         '\n'
                         'def deploy():\n'
                         '    subprocess.run([sys.executable, "ops/migrate.py", "--yes"], check=True)\n'},
  'worktree': {'ops/migrate.py': "print('migrated')\n"},
  'expect': [{'missing': 'ops/migrate.py', 'importer': 'deploy.py', 'line': 6}]},
 {'id': 'r2-hard-js-computed-require',
  'category': 'hard',
  'label': 'hard',
  'head': {'bot/commands/ping.js': 'module.exports = () => "pong";\n',
           'bot/index.js': 'module.exports = {};\n'},
  'index': {'bot/index.js': 'const path = require("path");\n'
                            '\n'
                            'const NAMES = ["ping", "stats"];\n'
                            '\n'
                            'module.exports = Object.fromEntries(\n'
                            '  NAMES.map((name) => [name, require(path.join(__dirname, "commands", '
                            'name))]),\n'
                            ');\n'},
  'worktree': {'bot/commands/stats.js': 'module.exports = () => 1;\n'},
  'expect': [{'missing': 'bot/commands/stats.js', 'importer': 'bot/index.js', 'line': 6}]},
 {'id': 'r2-hard-py-plugin-names',
  'category': 'hard',
  'label': 'hard',
  'head': {'loader/__init__.py': '',
           'loader/plugins/__init__.py': '',
           'loader/plugins/csv.py': "NAME = 'csv'\n"},
  'index': {'loader/registry.py': 'from importlib import import_module\n'
                                  '\n'
                                  'ENABLED = ("csv", "yaml")\n'
                                  '\n'
                                  '\n'
                                  'def load_all():\n'
                                  '    return [import_module(f"loader.plugins.{name}") for name in '
                                  'ENABLED]\n'},
  'worktree': {'loader/plugins/yaml.py': "NAME = 'yaml'\n"},
  'expect': [{'missing': 'loader/plugins/yaml.py', 'importer': 'loader/registry.py', 'line': 7}]}]
