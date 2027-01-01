CASES = [{'id': 'r3-py-relative-sibling-in-src',
  'category': 'py-untracked',
  'label': 'omission',
  'head': {'pyproject.toml': '[build-system]\n'
                             'requires = ["hatchling"]\n'
                             'build-backend = "hatchling.build"\n'
                             '\n'
                             '[project]\n'
                             'name = "gatehouse"\n'
                             'version = "1.4.0"\n',
           'src/gatehouse/__init__.py': '',
           'src/gatehouse/http/__init__.py': '',
           'src/gatehouse/http/middleware.py': 'class Middleware:\n'
                                               '    def __init__(self, app):\n'
                                               '        self.app = app\n'
                                               '\n'
                                               '    def __call__(self, request):\n'
                                               '        return self.app(request)\n'},
  'index': {'src/gatehouse/http/middleware.py': 'from .throttle import TokenBucket\n'
                                                '\n'
                                                '\n'
                                                'class Middleware:\n'
                                                '    def __init__(self, app, rate=10):\n'
                                                '        self.app = app\n'
                                                '        self.bucket = TokenBucket(rate)\n'
                                                '\n'
                                                '    def __call__(self, request):\n'
                                                '        if not self.bucket.take():\n'
                                                '            return 429\n'
                                                '        return self.app(request)\n'},
  'worktree': {'src/gatehouse/http/throttle.py': 'import time\n'
                                                 '\n'
                                                 '\n'
                                                 'class TokenBucket:\n'
                                                 '    def __init__(self, rate):\n'
                                                 '        self.rate = rate\n'
                                                 '        self.tokens = rate\n'
                                                 '        self.stamp = time.monotonic()\n'
                                                 '\n'
                                                 '    def take(self):\n'
                                                 '        now = time.monotonic()\n'
                                                 '        self.tokens = min(self.rate, self.tokens + (now - '
                                                 'self.stamp) * self.rate)\n'
                                                 '        self.stamp = now\n'
                                                 '        if self.tokens < 1:\n'
                                                 '            return False\n'
                                                 '        self.tokens -= 1\n'
                                                 '        return True\n'},
  'expect': [{'missing': 'src/gatehouse/http/throttle.py',
              'importer': 'src/gatehouse/http/middleware.py',
              'line': 1}]},
 {'id': 'r3-py-from-dot-import-two-modules',
  'category': 'py-untracked',
  'label': 'omission',
  'head': {'modem/__init__.py': '',
           'modem/checksum.py': 'def crc8(data):\n    return sum(data) % 256\n',
           'modem/link.py': 'from . import checksum\n'
                            '\n'
                            '\n'
                            'def send(port, data):\n'
                            '    port.write(data + bytes([checksum.crc8(data)]))\n'},
  'index': {'modem/link.py': 'from . import checksum, framing\n'
                             '\n'
                             '\n'
                             'def send(port, data):\n'
                             '    body = data + bytes([checksum.crc8(data)])\n'
                             '    port.write(framing.wrap(body))\n'},
  'worktree': {'modem/framing.py': "START = b'\\x02'\n"
                                   "END = b'\\x03'\n"
                                   '\n'
                                   '\n'
                                   'def wrap(body):\n'
                                   '    return START + body + END\n'},
  'expect': [{'missing': 'modem/framing.py', 'importer': 'modem/link.py', 'line': 1}]},
 {'id': 'r3-py-parent-relative-signals',
  'category': 'py-untracked',
  'label': 'omission',
  'head': {'forum/__init__.py': '',
           'forum/threads/__init__.py': '',
           'forum/threads/service.py': "def close(thread):\n    thread['open'] = False\n    return thread\n"},
  'index': {'forum/threads/service.py': 'import datetime as dt\n'
                                        '\n'
                                        'from .. import signals\n'
                                        '\n'
                                        '\n'
                                        'def close(thread):\n'
                                        '    thread["open"] = False\n'
                                        '    thread["closed_at"] = dt.datetime.now(dt.timezone.utc)\n'
                                        '    signals.thread_closed(thread)\n'
                                        '    return thread\n'},
  'worktree': {'forum/signals.py': 'HANDLERS = []\n'
                                   '\n'
                                   '\n'
                                   'def thread_closed(thread):\n'
                                   '    for handler in HANDLERS:\n'
                                   '        handler(thread)\n'},
  'expect': [{'missing': 'forum/signals.py', 'importer': 'forum/threads/service.py', 'line': 3}]},
 {'id': 'r3-py-whole-package-dir-untracked',
  'category': 'py-untracked',
  'label': 'omission',
  'head': {'billing/__init__.py': '', 'billing/invoice.py': 'def total(lines):\n    return sum(lines)\n'},
  'index': {'billing/invoice.py': 'from billing.tax import vat_for\n'
                                  '\n'
                                  '\n'
                                  'def total(lines, country="IE"):\n'
                                  '    net = sum(lines)\n'
                                  '    return net + vat_for(net, country)\n'},
  'worktree': {'billing/tax/__init__.py': "RATES = {'IE': 23, 'DE': 19}\n"
                                          '\n'
                                          '\n'
                                          'def vat_for(net, country):\n'
                                          '    return net * RATES[country] // 100\n'},
  'expect': [{'missing': 'billing/tax/__init__.py', 'importer': 'billing/invoice.py', 'line': 1}]},
 {'id': 'r3-py-star-settings-base',
  'category': 'py-untracked',
  'label': 'omission',
  'head': {'config/__init__.py': '',
           'config/production.py': 'DEBUG = False\n'
                                   "ALLOWED_HOSTS = ['shop.example.test']\n"
                                   "INSTALLED_APPS = ['catalog']\n"},
  'index': {'config/production.py': '"""Production settings."""\n'
                                    'import os\n'
                                    '\n'
                                    'from .base import *  # noqa: F401,F403\n'
                                    '\n'
                                    'DEBUG = False\n'
                                    'ALLOWED_HOSTS = os.environ.get("ALLOWED_HOSTS", '
                                    '"shop.example.test").split(",")\n'},
  'worktree': {'config/base.py': "INSTALLED_APPS = ['catalog']\nTIME_ZONE = 'UTC'\n"},
  'expect': [{'missing': 'config/base.py', 'importer': 'config/production.py', 'line': 4}]},
 {'id': 'r3-py-monorepo-sibling-distribution',
  'category': 'py-monorepo',
  'label': 'omission',
  'head': {'packages/core/pyproject.toml': '[project]\nname = "orbit-core"\nversion = "0.9"\n',
           'packages/core/src/orbit_core/__init__.py': '',
           'packages/core/src/orbit_core/clock.py': 'import time\n\nnow = time.time\n',
           'packages/api/pyproject.toml': '[project]\n'
                                          'name = "orbit-api"\n'
                                          'version = "0.9"\n'
                                          'dependencies = ["orbit-core"]\n',
           'packages/api/src/orbit_api/__init__.py': '',
           'packages/api/src/orbit_api/routes.py': 'from orbit_core.clock import now\n'
                                                   '\n'
                                                   '\n'
                                                   'def health():\n'
                                                   "    return {'now': now()}\n"},
  'index': {'packages/api/src/orbit_api/routes.py': 'from orbit_core.clock import now\n'
                                                    'from orbit_core.ids import new_id\n'
                                                    '\n'
                                                    '\n'
                                                    'def health():\n'
                                                    '    return {"now": now()}\n'
                                                    '\n'
                                                    '\n'
                                                    'def create(body):\n'
                                                    '    return {"id": new_id("sat"), **body}\n'},
  'worktree': {'packages/core/src/orbit_core/ids.py': 'import uuid\n'
                                                      '\n'
                                                      '\n'
                                                      'def new_id(prefix):\n'
                                                      "    return f'{prefix}_{uuid.uuid4().hex}'\n"},
  'expect': [{'missing': 'packages/core/src/orbit_core/ids.py',
              'importer': 'packages/api/src/orbit_api/routes.py',
              'line': 2}]},
 {'id': 'r3-py-first-commit-missing-storage',
  'category': 'first-commit',
  'label': 'omission',
  'head': {},
  'index': {'README.md': '# snipstash\n\nA tiny snippet store.\n',
            '.gitignore': '__pycache__/\n*.db\n.venv/\n',
            'snipstash/__init__.py': '__version__ = "0.1.0"\n',
            'snipstash/__main__.py': 'from snipstash.cli import main\n'
                                     '\n'
                                     'if __name__ == "__main__":\n'
                                     '    raise SystemExit(main())\n',
            'snipstash/cli.py': 'import argparse\n'
                                '\n'
                                'from snipstash import __version__\n'
                                'from snipstash.storage import Store\n'
                                '\n'
                                '\n'
                                'def main(argv=None):\n'
                                '    parser = argparse.ArgumentParser(prog="snipstash")\n'
                                '    parser.add_argument("--version", action="version", '
                                'version=__version__)\n'
                                '    parser.add_argument("text", nargs="?")\n'
                                '    args = parser.parse_args(argv)\n'
                                '    store = Store("snippets.db")\n'
                                '    if args.text:\n'
                                '        store.add(args.text)\n'
                                '    for row in store.all():\n'
                                '        print(row)\n'
                                '    return 0\n'},
  'worktree': {'snipstash/storage.py': 'import sqlite3\n'
                                       '\n'
                                       '\n'
                                       'class Store:\n'
                                       '    def __init__(self, path):\n'
                                       '        self.db = sqlite3.connect(path)\n'
                                       '        self.db.execute("create table if not exists s (body text)")\n'
                                       '\n'
                                       '    def add(self, body):\n'
                                       '        self.db.execute("insert into s values (?)", (body,))\n'
                                       '        self.db.commit()\n'
                                       '\n'
                                       '    def all(self):\n'
                                       '        return [r[0] for r in self.db.execute("select body from '
                                       's")]\n',
               'snippets.db': 'not really a database\n'},
  'expect': [{'missing': 'snipstash/storage.py', 'importer': 'snipstash/cli.py', 'line': 4}]},
 {'id': 'r3-py-intent-to-add-module',
  'category': 'intent-to-add',
  'label': 'omission',
  'head': {'courier/__init__.py': '',
           'courier/worker.py': 'def deliver(parcel, send):\n    return send(parcel)\n'},
  'index': {'courier/worker.py': 'from courier.backoff import delays\n'
                                 '\n'
                                 '\n'
                                 'def deliver(parcel, send, sleep):\n'
                                 '    for delay in delays(5):\n'
                                 '        if send(parcel):\n'
                                 '            return True\n'
                                 '        sleep(delay)\n'
                                 '    return False\n'},
  'worktree': {'courier/backoff.py': 'def delays(attempts, base=0.5):\n'
                                     '    return [base * 2 ** n for n in range(attempts)]\n'},
  'intent': ['courier/backoff.py'],
  'expect': [{'missing': 'courier/backoff.py', 'importer': 'courier/worker.py', 'line': 1}]},
 {'id': 'r3-py-large-commit-one-file-left',
  'category': 'large-commit',
  'label': 'omission',
  'head': {'README.md': 'gridload\n'},
  'index': {'gridload/__init__.py': '',
            'gridload/reports/__init__.py': '',
            'gridload/reports/north/__init__.py': '',
            'gridload/reports/north/hourly.py': '"""Hourly load report for the north region."""\n'
                                                'from gridload.reports.shared import aggregate\n'
                                                '\n'
                                                'REGION = "north"\n'
                                                '\n'
                                                '\n'
                                                'def build(rows):\n'
                                                '    return aggregate(REGION, "hourly", rows)\n',
            'gridload/reports/north/daily.py': '"""Daily load report for the north region."""\n'
                                               'from gridload.reports.shared import aggregate\n'
                                               '\n'
                                               'REGION = "north"\n'
                                               '\n'
                                               '\n'
                                               'def build(rows):\n'
                                               '    return aggregate(REGION, "daily", rows)\n',
            'gridload/reports/north/weekly.py': '"""Weekly load report for the north region."""\n'
                                                'from gridload.reports.shared import aggregate\n'
                                                '\n'
                                                'REGION = "north"\n'
                                                '\n'
                                                '\n'
                                                'def build(rows):\n'
                                                '    return aggregate(REGION, "weekly", rows)\n',
            'gridload/reports/north/monthly.py': '"""Monthly load report for the north region."""\n'
                                                 'from gridload.reports.shared import aggregate\n'
                                                 '\n'
                                                 'REGION = "north"\n'
                                                 '\n'
                                                 '\n'
                                                 'def build(rows):\n'
                                                 '    return aggregate(REGION, "monthly", rows)\n',
            'gridload/reports/north/yearly.py': '"""Yearly load report for the north region."""\n'
                                                'from gridload.reports.shared import aggregate\n'
                                                '\n'
                                                'REGION = "north"\n'
                                                '\n'
                                                '\n'
                                                'def build(rows):\n'
                                                '    return aggregate(REGION, "yearly", rows)\n',
            'gridload/reports/south/__init__.py': '',
            'gridload/reports/south/hourly.py': '"""Hourly load report for the south region."""\n'
                                                'from gridload.reports.shared import aggregate\n'
                                                '\n'
                                                'REGION = "south"\n'
                                                '\n'
                                                '\n'
                                                'def build(rows):\n'
                                                '    return aggregate(REGION, "hourly", rows)\n',
            'gridload/reports/south/daily.py': '"""Daily load report for the south region."""\n'
                                               'from gridload.reports.shared import aggregate\n'
                                               '\n'
                                               'REGION = "south"\n'
                                               '\n'
                                               '\n'
                                               'def build(rows):\n'
                                               '    return aggregate(REGION, "daily", rows)\n',
            'gridload/reports/south/weekly.py': '"""Weekly load report for the south region."""\n'
                                                'from gridload.reports.shared import aggregate\n'
                                                '\n'
                                                'REGION = "south"\n'
                                                '\n'
                                                '\n'
                                                'def build(rows):\n'
                                                '    return aggregate(REGION, "weekly", rows)\n',
            'gridload/reports/south/monthly.py': '"""Monthly load report for the south region."""\n'
                                                 'from gridload.reports.shared import aggregate\n'
                                                 '\n'
                                                 'REGION = "south"\n'
                                                 '\n'
                                                 '\n'
                                                 'def build(rows):\n'
                                                 '    return aggregate(REGION, "monthly", rows)\n',
            'gridload/reports/south/yearly.py': '"""Yearly load report for the south region."""\n'
                                                'from gridload.reports.shared import aggregate\n'
                                                '\n'
                                                'REGION = "south"\n'
                                                '\n'
                                                '\n'
                                                'def build(rows):\n'
                                                '    return aggregate(REGION, "yearly", rows)\n',
            'gridload/reports/east/__init__.py': '',
            'gridload/reports/east/hourly.py': '"""Hourly load report for the east region."""\n'
                                               'from gridload.reports.shared import aggregate\n'
                                               '\n'
                                               'REGION = "east"\n'
                                               '\n'
                                               '\n'
                                               'def build(rows):\n'
                                               '    return aggregate(REGION, "hourly", rows)\n',
            'gridload/reports/east/daily.py': '"""Daily load report for the east region."""\n'
                                              'from gridload.reports.shared import aggregate\n'
                                              '\n'
                                              'REGION = "east"\n'
                                              '\n'
                                              '\n'
                                              'def build(rows):\n'
                                              '    return aggregate(REGION, "daily", rows)\n',
            'gridload/reports/east/weekly.py': '"""Weekly load report for the east region."""\n'
                                               'from gridload.reports.shared import aggregate\n'
                                               '\n'
                                               'REGION = "east"\n'
                                               '\n'
                                               '\n'
                                               'def build(rows):\n'
                                               '    return aggregate(REGION, "weekly", rows)\n',
            'gridload/reports/east/monthly.py': '"""Monthly load report for the east region."""\n'
                                                'from gridload.reports.shared import aggregate\n'
                                                '\n'
                                                'REGION = "east"\n'
                                                '\n'
                                                '\n'
                                                'def build(rows):\n'
                                                '    return aggregate(REGION, "monthly", rows)\n',
            'gridload/reports/east/yearly.py': '"""Yearly load report for the east region."""\n'
                                               'from gridload.reports.shared import aggregate\n'
                                               '\n'
                                               'REGION = "east"\n'
                                               '\n'
                                               '\n'
                                               'def build(rows):\n'
                                               '    return aggregate(REGION, "yearly", rows)\n',
            'gridload/reports/west/__init__.py': '',
            'gridload/reports/west/hourly.py': '"""Hourly load report for the west region."""\n'
                                               'from gridload.reports.shared import aggregate\n'
                                               '\n'
                                               'REGION = "west"\n'
                                               '\n'
                                               '\n'
                                               'def build(rows):\n'
                                               '    return aggregate(REGION, "hourly", rows)\n',
            'gridload/reports/west/daily.py': '"""Daily load report for the west region."""\n'
                                              'from gridload.reports.shared import aggregate\n'
                                              '\n'
                                              'REGION = "west"\n'
                                              '\n'
                                              '\n'
                                              'def build(rows):\n'
                                              '    return aggregate(REGION, "daily", rows)\n',
            'gridload/reports/west/weekly.py': '"""Weekly load report for the west region."""\n'
                                               'from gridload.reports.shared import aggregate\n'
                                               '\n'
                                               'REGION = "west"\n'
                                               '\n'
                                               '\n'
                                               'def build(rows):\n'
                                               '    return aggregate(REGION, "weekly", rows)\n',
            'gridload/reports/west/monthly.py': '"""Monthly load report for the west region."""\n'
                                                'from gridload.reports.shared import aggregate\n'
                                                '\n'
                                                'REGION = "west"\n'
                                                '\n'
                                                '\n'
                                                'def build(rows):\n'
                                                '    return aggregate(REGION, "monthly", rows)\n',
            'gridload/reports/west/yearly.py': '"""Yearly load report for the west region."""\n'
                                               'from gridload.reports.shared import aggregate\n'
                                               '\n'
                                               'REGION = "west"\n'
                                               '\n'
                                               '\n'
                                               'def build(rows):\n'
                                               '    return aggregate(REGION, "yearly", rows)\n',
            'gridload/reports/central/__init__.py': '',
            'gridload/reports/central/hourly.py': '"""Hourly load report for the central region."""\n'
                                                  'from gridload.reports.shared import aggregate\n'
                                                  '\n'
                                                  'REGION = "central"\n'
                                                  '\n'
                                                  '\n'
                                                  'def build(rows):\n'
                                                  '    return aggregate(REGION, "hourly", rows)\n',
            'gridload/reports/central/daily.py': '"""Daily load report for the central region."""\n'
                                                 'from gridload.reports.shared import aggregate\n'
                                                 '\n'
                                                 'REGION = "central"\n'
                                                 '\n'
                                                 '\n'
                                                 'def build(rows):\n'
                                                 '    return aggregate(REGION, "daily", rows)\n',
            'gridload/reports/central/weekly.py': '"""Weekly load report for the central region."""\n'
                                                  'from gridload.reports.shared import aggregate\n'
                                                  '\n'
                                                  'REGION = "central"\n'
                                                  '\n'
                                                  '\n'
                                                  'def build(rows):\n'
                                                  '    return aggregate(REGION, "weekly", rows)\n',
            'gridload/reports/central/monthly.py': '"""Monthly load report for the central region."""\n'
                                                   'from gridload.reports.shared import aggregate\n'
                                                   '\n'
                                                   'REGION = "central"\n'
                                                   '\n'
                                                   '\n'
                                                   'def build(rows):\n'
                                                   '    return aggregate(REGION, "monthly", rows)\n',
            'gridload/reports/central/yearly.py': '"""Yearly load report for the central region."""\n'
                                                  'from gridload.reports.shared import aggregate\n'
                                                  '\n'
                                                  'REGION = "central"\n'
                                                  '\n'
                                                  '\n'
                                                  'def build(rows):\n'
                                                  '    return aggregate(REGION, "yearly", rows)\n',
            'gridload/reports/coastal/__init__.py': '',
            'gridload/reports/coastal/hourly.py': '"""Hourly load report for the coastal region."""\n'
                                                  'from gridload.reports.shared import aggregate\n'
                                                  '\n'
                                                  'REGION = "coastal"\n'
                                                  '\n'
                                                  '\n'
                                                  'def build(rows):\n'
                                                  '    return aggregate(REGION, "hourly", rows)\n',
            'gridload/reports/coastal/daily.py': '"""Daily load report for the coastal region."""\n'
                                                 'from gridload.reports.shared import aggregate\n'
                                                 '\n'
                                                 'REGION = "coastal"\n'
                                                 '\n'
                                                 '\n'
                                                 'def build(rows):\n'
                                                 '    return aggregate(REGION, "daily", rows)\n',
            'gridload/reports/coastal/weekly.py': '"""Weekly load report for the coastal region."""\n'
                                                  'from gridload.reports.shared import aggregate\n'
                                                  '\n'
                                                  'REGION = "coastal"\n'
                                                  '\n'
                                                  '\n'
                                                  'def build(rows):\n'
                                                  '    return aggregate(REGION, "weekly", rows)\n',
            'gridload/reports/coastal/monthly.py': '"""Monthly load report for the coastal region."""\n'
                                                   'from gridload.reports.shared import aggregate\n'
                                                   '\n'
                                                   'REGION = "coastal"\n'
                                                   '\n'
                                                   '\n'
                                                   'def build(rows):\n'
                                                   '    return aggregate(REGION, "monthly", rows)\n',
            'gridload/reports/coastal/yearly.py': '"""Yearly load report for the coastal region."""\n'
                                                  'from gridload.reports.shared import aggregate\n'
                                                  '\n'
                                                  'REGION = "coastal"\n'
                                                  '\n'
                                                  '\n'
                                                  'def build(rows):\n'
                                                  '    return aggregate(REGION, "yearly", rows)\n',
            'gridload/reports/alpine/__init__.py': '',
            'gridload/reports/alpine/hourly.py': '"""Hourly load report for the alpine region."""\n'
                                                 'from gridload.reports.shared import aggregate\n'
                                                 '\n'
                                                 'REGION = "alpine"\n'
                                                 '\n'
                                                 '\n'
                                                 'def build(rows):\n'
                                                 '    return aggregate(REGION, "hourly", rows)\n',
            'gridload/reports/alpine/daily.py': '"""Daily load report for the alpine region."""\n'
                                                'from gridload.reports.shared import aggregate\n'
                                                '\n'
                                                'REGION = "alpine"\n'
                                                '\n'
                                                '\n'
                                                'def build(rows):\n'
                                                '    return aggregate(REGION, "daily", rows)\n',
            'gridload/reports/alpine/weekly.py': '"""Weekly load report for the alpine region."""\n'
                                                 'from gridload.reports.shared import aggregate\n'
                                                 'from gridload.reports.alpine.snowpack import correction\n'
                                                 '\n'
                                                 'REGION = "alpine"\n'
                                                 '\n'
                                                 '\n'
                                                 'def build(rows):\n'
                                                 '    return aggregate(REGION, "weekly", [r * correction(i) '
                                                 'for i, r in enumerate(rows)])\n',
            'gridload/reports/alpine/monthly.py': '"""Monthly load report for the alpine region."""\n'
                                                  'from gridload.reports.shared import aggregate\n'
                                                  '\n'
                                                  'REGION = "alpine"\n'
                                                  '\n'
                                                  '\n'
                                                  'def build(rows):\n'
                                                  '    return aggregate(REGION, "monthly", rows)\n',
            'gridload/reports/alpine/yearly.py': '"""Yearly load report for the alpine region."""\n'
                                                 'from gridload.reports.shared import aggregate\n'
                                                 '\n'
                                                 'REGION = "alpine"\n'
                                                 '\n'
                                                 '\n'
                                                 'def build(rows):\n'
                                                 '    return aggregate(REGION, "yearly", rows)\n',
            'gridload/reports/island/__init__.py': '',
            'gridload/reports/island/hourly.py': '"""Hourly load report for the island region."""\n'
                                                 'from gridload.reports.shared import aggregate\n'
                                                 '\n'
                                                 'REGION = "island"\n'
                                                 '\n'
                                                 '\n'
                                                 'def build(rows):\n'
                                                 '    return aggregate(REGION, "hourly", rows)\n',
            'gridload/reports/island/daily.py': '"""Daily load report for the island region."""\n'
                                                'from gridload.reports.shared import aggregate\n'
                                                '\n'
                                                'REGION = "island"\n'
                                                '\n'
                                                '\n'
                                                'def build(rows):\n'
                                                '    return aggregate(REGION, "daily", rows)\n',
            'gridload/reports/island/weekly.py': '"""Weekly load report for the island region."""\n'
                                                 'from gridload.reports.shared import aggregate\n'
                                                 '\n'
                                                 'REGION = "island"\n'
                                                 '\n'
                                                 '\n'
                                                 'def build(rows):\n'
                                                 '    return aggregate(REGION, "weekly", rows)\n',
            'gridload/reports/island/monthly.py': '"""Monthly load report for the island region."""\n'
                                                  'from gridload.reports.shared import aggregate\n'
                                                  '\n'
                                                  'REGION = "island"\n'
                                                  '\n'
                                                  '\n'
                                                  'def build(rows):\n'
                                                  '    return aggregate(REGION, "monthly", rows)\n',
            'gridload/reports/island/yearly.py': '"""Yearly load report for the island region."""\n'
                                                 'from gridload.reports.shared import aggregate\n'
                                                 '\n'
                                                 'REGION = "island"\n'
                                                 '\n'
                                                 '\n'
                                                 'def build(rows):\n'
                                                 '    return aggregate(REGION, "yearly", rows)\n',
            'gridload/reports/shared.py': 'def aggregate(region, kind, rows):\n'
                                          "    return {'region': region, 'kind': kind, 'total': "
                                          'sum(rows)}\n'},
  'worktree': {'gridload/reports/alpine/snowpack.py': 'def correction(week):\n'
                                                      '    return 1.2 if week < 12 else 1.0\n'},
  'expect': [{'missing': 'gridload/reports/alpine/snowpack.py',
              'importer': 'gridload/reports/alpine/weekly.py',
              'line': 3}]},
 {'id': 'r3-py-partial-other-hunk-staged',
  'category': 'py-partial',
  'label': 'omission',
  'head': {'catalog/__init__.py': '',
           'catalog/queries.py': 'def by_id(db, pk):\n    return db.get(pk)\n',
           'catalog/views.py': 'from catalog.queries import by_id\n'
                               '\n'
                               '\n'
                               'def detail(db, pk):\n'
                               '    return by_id(db, pk)\n'},
  'index': {'catalog/queries.py': 'def by_id(db, pk):\n'
                                  '    """Return one product or None."""\n'
                                  '    return db.get(pk)\n',
            'catalog/views.py': 'from catalog.queries import by_id, top_sellers\n'
                                '\n'
                                '\n'
                                'def detail(db, pk):\n'
                                '    return by_id(db, pk)\n'
                                '\n'
                                '\n'
                                'def landing(db):\n'
                                '    return top_sellers(db, limit=8)\n'},
  'worktree': {'catalog/queries.py': 'def by_id(db, pk):\n'
                                     '    """Return one product or None."""\n'
                                     '    return db.get(pk)\n'
                                     '\n'
                                     '\n'
                                     'def top_sellers(db, limit):\n'
                                     '    return sorted(db.values(), key=lambda p: -p["sold"])[:limit]\n'},
  'expect': [{'missing': 'catalog/queries.py', 'importer': 'catalog/views.py', 'line': 1}]},
 {'id': 'r3-py-decorator-definition-unstaged',
  'category': 'py-partial',
  'label': 'omission',
  'head': {'jobs/__init__.py': '',
           'jobs/registry.py': 'TASKS = {}\n\n\ndef task(fn):\n    TASKS[fn.__name__] = fn\n    return fn\n'},
  'index': {'jobs/cleanup.py': 'import shutil\n'
                               '\n'
                               'from jobs.registry import periodic\n'
                               '\n'
                               '\n'
                               '@periodic(minutes=30)\n'
                               'def purge_uploads(root):\n'
                               '    """Drop half-finished uploads."""\n'
                               '    shutil.rmtree(root, ignore_errors=True)\n'},
  'worktree': {'jobs/registry.py': 'TASKS = {}\n'
                                   '\n'
                                   '\n'
                                   'def task(fn):\n'
                                   '    TASKS[fn.__name__] = fn\n'
                                   '    return fn\n'
                                   '\n'
                                   '\n'
                                   'def periodic(minutes):\n'
                                   '    def wrap(fn):\n'
                                   '        fn.every = minutes\n'
                                   '        return task(fn)\n'
                                   '    return wrap\n'},
  'expect': [{'missing': 'jobs/registry.py', 'importer': 'jobs/cleanup.py', 'line': 3}]},
 {'id': 'r3-py-init-reexports-private-untracked',
  'category': 'py-exports',
  'label': 'omission',
  'head': {'httpkit/__init__.py': 'from ._client import Client\n\n__all__ = ["Client"]\n',
           'httpkit/_client.py': 'class Client:\n    pass\n'},
  'index': {'httpkit/__init__.py': '"""Small HTTP toolkit."""\n'
                                   'from ._client import Client\n'
                                   'from ._retry import Retry, RetryError\n'
                                   '\n'
                                   '__all__ = [\n'
                                   '    "Client",\n'
                                   '    "Retry",\n'
                                   '    "RetryError",\n'
                                   ']\n'},
  'worktree': {'httpkit/_retry.py': 'class RetryError(Exception):\n'
                                    '    pass\n'
                                    '\n'
                                    '\n'
                                    'class Retry:\n'
                                    '    def __init__(self, times=3):\n'
                                    '        self.times = times\n'},
  'expect': [{'missing': 'httpkit/_retry.py', 'importer': 'httpkit/__init__.py', 'line': 3}]},
 {'id': 'r3-py-init-export-line-unstaged',
  'category': 'py-exports',
  'label': 'omission',
  'head': {'wordtools/__init__.py': 'from wordtools.case import snake\n',
           'wordtools/case.py': "def snake(s):\n    return s.replace(' ', '_').lower()\n",
           'site_build.py': "from wordtools import snake\n\nprint(snake('Home Page'))\n"},
  'index': {'wordtools/slug.py': "def slugify(s):\n    return '-'.join(s.lower().split())\n",
            'site_build.py': 'from wordtools import slugify, snake\n'
                             '\n'
                             "print(snake('Home Page'), slugify('Home Page'))\n"},
  'worktree': {'wordtools/__init__.py': 'from wordtools.case import snake\n'
                                        'from wordtools.slug import slugify\n'},
  'expect': [{'missing': 'wordtools/__init__.py', 'importer': 'site_build.py', 'line': 1}]},
 {'id': 'r3-py-init-still-imports-deleted',
  'category': 'py-delete',
  'label': 'omission',
  'head': {'geo/__init__.py': 'from geo.point import Point\nfrom geo.polygon import Polygon\n',
           'geo/point.py': 'class Point:\n    pass\n',
           'geo/polygon.py': 'class Polygon:\n    pass\n',
           'geo/distance.py': 'def km(a, b):\n    return 0\n'},
  'index': {'geo/polygon.py': None, 'geo/distance.py': 'def km(a, b):\n    return abs(a - b)\n'},
  'worktree': {'geo/__init__.py': 'from geo.point import Point\n'},
  'expect': [{'missing': 'geo/__init__.py', 'importer': 'geo/__init__.py', 'line': 2}]},
 {'id': 'r3-py-rm-cached-by-accident',
  'category': 'py-delete',
  'label': 'omission',
  'head': {'tally/__init__.py': '',
           'tally/secrets_store.py': 'def read(name):\n    return name.upper()\n',
           'tally/main.py': 'from tally.secrets_store import read\n'
                            '\n'
                            '\n'
                            'def run():\n'
                            "    return read('token')\n",
           '.gitignore': '*.pyc\n'},
  'index': {'tally/secrets_store.py': None, '.gitignore': '*.pyc\n.env\n'},
  'worktree': {'tally/secrets_store.py': 'def read(name):\n    return name.upper()\n'},
  'expect': [{'missing': 'tally/secrets_store.py', 'importer': 'tally/main.py', 'line': 1}]},
 {'id': 'r3-py-function-removed-caller-unstaged',
  'category': 'py-rename',
  'label': 'omission',
  'head': {'vault/__init__.py': '',
           'vault/hashing.py': 'import hashlib\n'
                               '\n'
                               '\n'
                               'def md5_hex(b):\n'
                               '    return hashlib.md5(b).hexdigest()\n'
                               '\n'
                               '\n'
                               'def sha256_hex(b):\n'
                               '    return hashlib.sha256(b).hexdigest()\n',
           'vault/manifest.py': 'import json\n'
                                '\n'
                                'from vault.hashing import md5_hex\n'
                                '\n'
                                '\n'
                                'def entry(name, data):\n'
                                "    return json.dumps({'name': name, 'sum': md5_hex(data)})\n"},
  'index': {'vault/hashing.py': 'import hashlib\n'
                                '\n'
                                '\n'
                                'def sha256_hex(b):\n'
                                '    return hashlib.sha256(b).hexdigest()\n'},
  'worktree': {'vault/manifest.py': 'import json\n'
                                    '\n'
                                    'from vault.hashing import sha256_hex\n'
                                    '\n'
                                    '\n'
                                    'def entry(name, data):\n'
                                    "    return json.dumps({'name': name, 'sum': sha256_hex(data)})\n"},
  'expect': [{'missing': 'vault/manifest.py', 'importer': 'vault/manifest.py', 'line': 3}]},
 {'id': 'r3-py-constant-rename-two-of-three-callers',
  'category': 'py-rename',
  'label': 'omission',
  'head': {'mixer/__init__.py': '',
           'mixer/limits.py': 'MAX_GAIN = 12\nMIN_GAIN = -60\n',
           'mixer/fader.py': 'from mixer.limits import MAX_GAIN\n\nTOP = MAX_GAIN\n',
           'mixer/meter.py': 'from mixer.limits import MAX_GAIN, MIN_GAIN\n\nSPAN = MAX_GAIN - MIN_GAIN\n',
           'tests/test_limits.py': 'from mixer import limits\n'
                                   'from mixer.limits import MAX_GAIN as top\n'
                                   '\n'
                                   '\n'
                                   'def test_order():\n'
                                   '    assert top > limits.MIN_GAIN\n'},
  'index': {'mixer/limits.py': 'MAX_GAIN_DB = 12\nMIN_GAIN = -60\n',
            'mixer/fader.py': 'from mixer.limits import MAX_GAIN_DB\n\nTOP = MAX_GAIN_DB\n'},
  'worktree': {'mixer/meter.py': 'from mixer.limits import MAX_GAIN_DB, MIN_GAIN\n'
                                 '\n'
                                 'SPAN = MAX_GAIN_DB - MIN_GAIN\n',
               'tests/test_limits.py': 'from mixer import limits\n'
                                       'from mixer.limits import MAX_GAIN_DB as top\n'
                                       '\n'
                                       '\n'
                                       'def test_order():\n'
                                       '    assert top > limits.MIN_GAIN\n'},
  'expect': [{'missing': 'mixer/meter.py', 'importer': 'mixer/meter.py', 'line': 1},
             {'missing': 'tests/test_limits.py', 'importer': 'tests/test_limits.py', 'line': 2}]},
 {'id': 'r3-py-module-to-package-half-staged',
  'category': 'py-rename',
  'label': 'omission',
  'head': {'ingestor/__init__.py': '',
           'ingestor/parsers.py': 'def parse_json(s):\n    return s\n\n\ndef parse_ini(s):\n    return s\n',
           'ingestor/run.py': 'from ingestor.parsers import parse_ini, parse_json\n'
                              '\n'
                              'PARSERS = [parse_ini, parse_json]\n'},
  'index': {'ingestor/parsers.py': None,
            'ingestor/parsers/__init__.py': 'from ingestor.parsers.ini import parse_ini\n'
                                            'from ingestor.parsers.json import parse_json\n',
            'ingestor/parsers/json.py': 'from json import loads\n'
                                        '\n'
                                        '\n'
                                        'def parse_json(s):\n'
                                        '    return loads(s)\n'},
  'worktree': {'ingestor/parsers/ini.py': 'import configparser\n'
                                          '\n'
                                          '\n'
                                          'def parse_ini(s):\n'
                                          '    parser = configparser.ConfigParser()\n'
                                          '    parser.read_string(s)\n'
                                          '    return parser\n'},
  'expect': [{'missing': 'ingestor/parsers/ini.py', 'importer': 'ingestor/parsers/__init__.py', 'line': 1}]},
 {'id': 'r3-hard-py-module-attribute',
  'category': 'hard',
  'label': 'hard',
  'head': {'ledgerly/__init__.py': '',
           'ledgerly/formatting.py': "def money(v):\n    return f'{v:.2f}'\n",
           'ledgerly/export.py': 'from ledgerly import formatting\n'
                                 '\n'
                                 '\n'
                                 'def lines(rows):\n'
                                 '    return [formatting.money(r) for r in rows]\n'},
  'index': {'ledgerly/export.py': 'from ledgerly import formatting\n'
                                  '\n'
                                  '\n'
                                  'def lines(rows):\n'
                                  '    body = [formatting.money(r) for r in rows]\n'
                                  '    return body + [formatting.footer(rows)]\n'},
  'worktree': {'ledgerly/formatting.py': 'def money(v):\n'
                                         "    return f'{v:.2f}'\n"
                                         '\n'
                                         '\n'
                                         'def footer(rows):\n'
                                         "    return 'total ' + money(sum(rows))\n"},
  'expect': [{'missing': 'ledgerly/formatting.py', 'importer': 'ledgerly/export.py', 'line': 6}]},
 {'id': 'r3-hard-py-method-on-class',
  'category': 'hard',
  'label': 'hard',
  'head': {'crawler/__init__.py': '',
           'crawler/client.py': 'class Client:\n    def fetch(self, url):\n        return url\n',
           'crawler/spider.py': 'from crawler.client import Client\n'
                                '\n'
                                '\n'
                                'def crawl(urls):\n'
                                '    return [Client().fetch(u) for u in urls]\n'},
  'index': {'crawler/spider.py': 'from crawler.client import Client\n'
                                 '\n'
                                 '\n'
                                 'def crawl(urls):\n'
                                 '    client = Client()\n'
                                 '    return [page for u in urls for page in client.fetch_all_pages(u)]\n'},
  'worktree': {'crawler/client.py': 'class Client:\n'
                                    '    def fetch(self, url):\n'
                                    '        return url\n'
                                    '\n'
                                    '    def fetch_all_pages(self, url):\n'
                                    "        return [self.fetch(f'{url}?page={n}') for n in range(3)]\n"},
  'expect': [{'missing': 'crawler/client.py', 'importer': 'crawler/spider.py', 'line': 6}]},
 {'id': 'r3-hard-py-enum-member',
  'category': 'hard',
  'label': 'hard',
  'head': {'tickets/__init__.py': '',
           'tickets/status.py': 'import enum\n'
                                '\n'
                                '\n'
                                'class Status(enum.Enum):\n'
                                "    OPEN = 'open'\n"
                                "    CLOSED = 'closed'\n",
           'tickets/archive.py': 'from tickets.status import Status\n\nDONE = {Status.CLOSED}\n'},
  'index': {'tickets/archive.py': 'from tickets.status import Status\n'
                                  '\n'
                                  'DONE = {\n'
                                  '    Status.CLOSED,\n'
                                  '    Status.ARCHIVED,\n'
                                  '}\n'},
  'worktree': {'tickets/status.py': 'import enum\n'
                                    '\n'
                                    '\n'
                                    'class Status(enum.Enum):\n'
                                    "    OPEN = 'open'\n"
                                    "    CLOSED = 'closed'\n"
                                    "    ARCHIVED = 'archived'\n"},
  'expect': [{'missing': 'tickets/status.py', 'importer': 'tickets/archive.py', 'line': 5}]},
 {'id': 'r3-hard-py-keyword-argument',
  'category': 'hard',
  'label': 'hard',
  'head': {'probe/__init__.py': '',
           'probe/net.py': 'def ping(host):\n    return host\n',
           'probe/main.py': 'from probe.net import ping\n'
                            '\n'
                            '\n'
                            'def run():\n'
                            "    return ping('db.example.test')\n"},
  'index': {'probe/main.py': 'from probe.net import ping\n'
                             '\n'
                             '\n'
                             'def run():\n'
                             "    return ping('db.example.test', timeout=2.5)\n"},
  'worktree': {'probe/net.py': 'def ping(host, timeout=1.0):\n    return host, timeout\n'},
  'expect': [{'missing': 'probe/net.py', 'importer': 'probe/main.py', 'line': 5}]},
 {'id': 'r3-hard-py-pyproject-entry-point',
  'category': 'hard',
  'label': 'hard',
  'head': {'pyproject.toml': '[project]\nname = "kettle"\nversion = "2.0"\n',
           'src/kettle/__init__.py': '',
           'src/kettle/boil.py': 'def boil():\n    return 100\n'},
  'index': {'pyproject.toml': '[project]\n'
                              'name = "kettle"\n'
                              'version = "2.1"\n'
                              '\n'
                              '[project.scripts]\n'
                              'kettle = "kettle.console:main"\n'},
  'worktree': {'src/kettle/console.py': 'from kettle.boil import boil\n\n\ndef main():\n    print(boil())\n'},
  'expect': [{'missing': 'src/kettle/console.py', 'importer': 'pyproject.toml', 'line': 6}]},
 {'id': 'r3-hard-py-dotted-middleware-string',
  'category': 'hard',
  'label': 'hard',
  'head': {'bookshop/__init__.py': '',
           'bookshop/settings.py': "MIDDLEWARE = [\n    'bookshop.mw_session.SessionMiddleware',\n]\n",
           'bookshop/mw_session.py': 'class SessionMiddleware:\n    pass\n'},
  'index': {'bookshop/settings.py': 'MIDDLEWARE = [\n'
                                    "    'bookshop.mw_session.SessionMiddleware',\n"
                                    "    'bookshop.mw_audit.AuditMiddleware',\n"
                                    ']\n'},
  'worktree': {'bookshop/mw_audit.py': 'class AuditMiddleware:\n    pass\n'},
  'expect': [{'missing': 'bookshop/mw_audit.py', 'importer': 'bookshop/settings.py', 'line': 3}]},
 {'id': 'r3-hard-py-sql-file-beside-module',
  'category': 'hard',
  'label': 'hard',
  'head': {'stockroom/__init__.py': '', 'stockroom/db.py': 'def connect():\n    return None\n'},
  'index': {'stockroom/db.py': 'import sqlite3\n'
                               'from pathlib import Path\n'
                               '\n'
                               'SCHEMA = Path(__file__).with_name("schema.sql").read_text()\n'
                               '\n'
                               '\n'
                               'def connect(path=":memory:"):\n'
                               '    db = sqlite3.connect(path)\n'
                               '    db.executescript(SCHEMA)\n'
                               '    return db\n'},
  'worktree': {'stockroom/schema.sql': 'create table if not exists items (sku text primary key, qty '
                                       'integer);\n'},
  'expect': [{'missing': 'stockroom/schema.sql', 'importer': 'stockroom/db.py', 'line': 4}]},
 {'id': 'r3-py-move-module-callers-updated',
  'category': 'py-refactor',
  'label': 'intact',
  'head': {'depot/__init__.py': '',
           'depot/labels.py': 'def label(p):\n    return p.upper()\n',
           'depot/printing/__init__.py': '',
           'depot/dispatch.py': 'from depot.labels import label\n\n\ndef ship(p):\n    return label(p)\n',
           'tests/test_labels.py': 'from depot.labels import label\n'
                                   '\n'
                                   '\n'
                                   'def test_label():\n'
                                   "    assert label('a') == 'A'\n"},
  'moves': [('depot/labels.py', 'depot/printing/labels.py'),
            ('tests/test_labels.py', 'tests/printing/test_labels.py')],
  'index': {'depot/dispatch.py': 'from depot.printing.labels import label\n'
                                 '\n'
                                 '\n'
                                 'def ship(p):\n'
                                 '    return label(p)\n',
            'tests/printing/test_labels.py': 'from depot.printing.labels import label\n'
                                             '\n'
                                             '\n'
                                             'def test_label():\n'
                                             "    assert label('a') == 'A'\n"},
  'worktree': {'depot/labels.py': '# old copy kept around while comparing output\n'
                                  'def label(p):\n'
                                  '    return p.upper()\n'},
  'expect': []},
 {'id': 'r3-py-split-utils',
  'category': 'py-refactor',
  'label': 'intact',
  'head': {'almanac/__init__.py': '',
           'almanac/utils.py': 'import math\n'
                               '\n'
                               '\n'
                               'def moon_phase(day):\n'
                               '    return day % 29\n'
                               '\n'
                               '\n'
                               'def tide(h):\n'
                               '    return math.sin(h)\n',
           'almanac/page.py': 'from almanac.utils import moon_phase, tide\n'
                              '\n'
                              '\n'
                              'def page(day):\n'
                              '    return moon_phase(day), tide(day)\n',
           'almanac/feed.py': 'import almanac.utils\n\n\ndef feed():\n    return almanac.utils.tide(3)\n'},
  'index': {'almanac/utils.py': None,
            'almanac/moon.py': 'def moon_phase(day):\n    return day % 29\n',
            'almanac/tides.py': 'import math\n\n\ndef tide(h):\n    return math.sin(h)\n',
            'almanac/page.py': 'from almanac.moon import moon_phase\n'
                               'from almanac.tides import tide\n'
                               '\n'
                               '\n'
                               'def page(day):\n'
                               '    return moon_phase(day), tide(day)\n',
            'almanac/feed.py': 'import almanac.tides\n\n\ndef feed():\n    return almanac.tides.tide(3)\n'},
  'expect': []},
 {'id': 'r3-py-merge-two-modules',
  'category': 'py-refactor',
  'label': 'intact',
  'head': {'chess/__init__.py': 'from .board import Board\nfrom .moves import legal\n',
           'chess/board.py': 'class Board:\n    pass\n',
           'chess/moves.py': 'from .board import Board\n\n\ndef legal(board: Board):\n    return []\n',
           'chess/engine.py': 'from .moves import legal\n'
                              'from .board import Board\n'
                              '\n'
                              '\n'
                              'def think():\n'
                              '    return legal(Board())\n'},
  'index': {'chess/board.py': None,
            'chess/moves.py': None,
            'chess/position.py': 'class Board:\n    pass\n\n\ndef legal(board: Board):\n    return []\n',
            'chess/__init__.py': 'from .position import Board, legal\n',
            'chess/engine.py': 'from .position import Board, legal\n'
                               '\n'
                               '\n'
                               'def think():\n'
                               '    return legal(Board())\n'},
  'worktree': {'chess/openings.py': 'from .position import Board\n\nITALIAN = Board()\n'},
  'expect': []},
 {'id': 'r3-py-module-becomes-package',
  'category': 'py-refactor',
  'label': 'intact',
  'head': {'renderer/__init__.py': '',
           'renderer/shapes.py': 'class Circle:\n    pass\n\n\nclass Square:\n    pass\n',
           'renderer/scene.py': 'from renderer.shapes import Circle, Square\n'
                                '\n'
                                'DEFAULT = [Circle(), Square()]\n',
           'demo.py': 'from renderer import shapes\n\nprint(shapes.Circle)\n'},
  'index': {'renderer/shapes.py': None,
            'renderer/shapes/__init__.py': 'from .circle import Circle\n'
                                           'from .square import Square\n'
                                           '\n'
                                           "__all__ = ['Circle', 'Square']\n",
            'renderer/shapes/circle.py': 'from ._base import Shape\n\n\nclass Circle(Shape):\n    pass\n',
            'renderer/shapes/square.py': 'from ._base import Shape\n\n\nclass Square(Shape):\n    pass\n',
            'renderer/shapes/_base.py': 'class Shape:\n    pass\n'},
  'expect': []},
 {'id': 'r3-py-compat-star-shim',
  'category': 'py-compat',
  'label': 'intact',
  'head': {'acmelib/__init__.py': '',
           'acmelib/timefmt.py': 'def iso(d):\n'
                                 '    return d.isoformat()\n'
                                 '\n'
                                 '\n'
                                 'def short(d):\n'
                                 '    return str(d)[:10]\n',
           'acmelib/journal.py': 'from acmelib.timefmt import iso, short\n\nFORMATS = (iso, short)\n'},
  'moves': [('acmelib/timefmt.py', 'acmelib/dates.py')],
  'index': {'acmelib/timefmt.py': '"""Moved to acmelib.dates; kept for old imports."""\n'
                                  'import warnings\n'
                                  '\n'
                                  'from acmelib.dates import *  # noqa: F401,F403\n'
                                  '\n'
                                  'warnings.warn("use acmelib.dates", DeprecationWarning, stacklevel=2)\n'},
  'worktree': {'acmelib/journal.py': 'from acmelib.dates import iso, short\n\nFORMATS = (iso, short)\n'},
  'expect': []},
 {'id': 'r3-py-compat-sys-modules-alias',
  'category': 'py-compat',
  'label': 'intact',
  'head': {'reef/__init__.py': '',
           'reef/fishes.py': 'def count():\n    return 4\n',
           'reef/survey.py': 'from reef.fishes import count\n\nTOTAL = count()\n'},
  'moves': [('reef/fishes.py', 'reef/fish.py')],
  'index': {'reef/fishes.py': '# reef.fishes was renamed to reef.fish\n'
                              'import sys\n'
                              '\n'
                              'from reef import fish\n'
                              '\n'
                              'sys.modules[__name__] = fish\n'},
  'expect': []},
 {'id': 'r3-py-pep562-deprecated-name',
  'category': 'py-lazy',
  'label': 'intact',
  'head': {'sonar/__init__.py': '',
           'sonar/pulse.py': 'def emit_ping():\n    return 1\n',
           'sonar/demo.py': 'from sonar.pulse import emit_ping\n\nemit_ping()\n'},
  'index': {'sonar/pulse.py': 'import warnings\n'
                              '\n'
                              '_RENAMED = {"emit_ping": "emit"}\n'
                              '\n'
                              '\n'
                              'def emit():\n'
                              '    return 1\n'
                              '\n'
                              '\n'
                              'def __getattr__(name):\n'
                              '    if name in _RENAMED:\n'
                              '        warnings.warn(f"{name} is now {_RENAMED[name]}", DeprecationWarning, '
                              'stacklevel=2)\n'
                              '        return globals()[_RENAMED[name]]\n'
                              '    raise AttributeError(name)\n'},
  'worktree': {'sonar/demo.py': 'from sonar.pulse import emit\n\nemit()\n'},
  'expect': []},
 {'id': 'r3-py-lazy-package-getattr',
  'category': 'py-lazy',
  'label': 'intact',
  'head': {'plotkit/__init__.py': '',
           'plotkit/_figure.py': 'class Figure:\n    pass\n',
           'plotkit/_themes.py': "DARK = {'bg': '#000'}\n",
           'gallery.py': "print('gallery')\n"},
  'index': {'plotkit/__init__.py': 'import importlib\n'
                                   '\n'
                                   '_LAZY = {"Figure": "._figure", "DARK": "._themes"}\n'
                                   '__all__ = list(_LAZY)\n'
                                   '\n'
                                   '\n'
                                   'def __getattr__(name):\n'
                                   '    if name not in _LAZY:\n'
                                   '        raise AttributeError(f"module {__name__!r} has no attribute '
                                   '{name!r}")\n'
                                   '    return getattr(importlib.import_module(_LAZY[name], __name__), '
                                   'name)\n'
                                   '\n'
                                   '\n'
                                   'def __dir__():\n'
                                   '    return sorted(__all__)\n',
            'gallery.py': 'from plotkit import DARK, Figure\n\nprint(Figure(), DARK)\n'},
  'worktree': {'plotkit/_themes.py': "DARK = {'bg': '#000'}\nLIGHT = {'bg': '#fff'}\n"},
  'expect': []},
 {'id': 'r3-py-globals-loop-exports',
  'category': 'py-lazy',
  'label': 'intact',
  'head': {'units/__init__.py': '', 'units/si.py': 'metre = 1.0\n'},
  'index': {'units/si.py': '"""SI lengths, in metres."""\n'
                           '_PREFIXES = {"kilo": 1e3, "centi": 1e-2, "milli": 1e-3}\n'
                           '\n'
                           'metre = 1.0\n'
                           'for _prefix, _factor in _PREFIXES.items():\n'
                           '    globals()[_prefix + "metre"] = metre * _factor\n'
                           'del _prefix, _factor\n',
            'units/road.py': 'from units.si import kilometre, metre\n'
                             '\n'
                             'MILE = 1.609344 * kilometre / metre\n'},
  'worktree': {'units/imperial.py': 'from units.si import metre\n\nfoot = 0.3048 * metre\n'},
  'expect': []},
 {'id': 'r3-py-version-conditional-definition',
  'category': 'py-definitions',
  'label': 'intact',
  'head': {'confkit/__init__.py': '', 'confkit/load.py': 'def load(p):\n    return {}\n'},
  'index': {'confkit/_compat.py': 'import sys\n'
                                  '\n'
                                  'if sys.version_info >= (3, 11):\n'
                                  '    from tomllib import loads as toml_loads\n'
                                  'else:\n'
                                  '    def toml_loads(text):\n'
                                  '        raise RuntimeError("TOML needs Python 3.11")\n'
                                  '\n'
                                  'try:\n'
                                  '    from typing import override\n'
                                  'except ImportError:\n'
                                  '    def override(fn):\n'
                                  '        return fn\n',
            'confkit/load.py': 'from confkit._compat import override, toml_loads\n'
                               '\n'
                               '\n'
                               'class Loader:\n'
                               '    @override\n'
                               '    def __repr__(self):\n'
                               "        return 'Loader'\n"
                               '\n'
                               '\n'
                               'def load(text):\n'
                               '    return toml_loads(text)\n'},
  'worktree': {'confkit/_compat_notes.txt': 'drop toml_loads shim once 3.10 is gone\n'},
  'expect': []},
 {'id': 'r3-py-overloads-and-decorators',
  'category': 'py-definitions',
  'label': 'intact',
  'head': {'cachet/__init__.py': '', 'cachet/store.py': 'def get(key, default=None):\n    return default\n'},
  'index': {'cachet/store.py': 'from contextlib import contextmanager\n'
                               'from functools import lru_cache\n'
                               'from typing import overload\n'
                               '\n'
                               '\n'
                               '@overload\n'
                               'def get(key: str) -> "str | None": ...\n'
                               '@overload\n'
                               'def get(key: str, default: str) -> str: ...\n'
                               'def get(key, default=None):\n'
                               '    return default\n'
                               '\n'
                               '\n'
                               '@lru_cache(maxsize=None)\n'
                               'def region(name: str) -> str:\n'
                               '    return name\n'
                               '\n'
                               '\n'
                               '@contextmanager\n'
                               'def transaction():\n'
                               '    yield get\n',
            'cachet/session.py': 'from cachet.store import get, region, transaction\n'
                                 '\n'
                                 '\n'
                                 'def load(key):\n'
                                 '    with transaction():\n'
                                 '        return get(region(key))\n'},
  'worktree': {'cachet/stats.py': "from cachet.store import get\n\nHITS = get('hits')\n"},
  'expect': []},
 {'id': 'r3-py-names-bound-by-unpacking',
  'category': 'py-definitions',
  'label': 'intact',
  'head': {'pins/__init__.py': '', 'pins/board.py': 'LED = 13\n'},
  'index': {'pins/board.py': 'from collections import namedtuple\n'
                             '\n'
                             'LOW, HIGH = range(2)\n'
                             '(RED, GREEN), *SPARE = (9, 10), 11, 12\n'
                             'Pin = namedtuple("Pin", "number mode")\n'
                             'if (LED := 13) > HIGH:\n'
                             '    STATUS = Pin(LED, "out")\n'
                             'DEBOUNCE_MS: int = 20\n',
            'pins/blink.py': 'from pins.board import (\n'
                             '    DEBOUNCE_MS,\n'
                             '    GREEN,\n'
                             '    HIGH,\n'
                             '    LED,\n'
                             '    LOW,\n'
                             '    SPARE,\n'
                             '    STATUS,\n'
                             '    Pin,\n'
                             ')\n'
                             '\n'
                             'SEQUENCE = [(LED, HIGH), (LED, LOW), (GREEN, HIGH)]\n'
                             'PINS = [STATUS, *(Pin(n, "in") for n in SPARE)]\n'
                             'WAIT = DEBOUNCE_MS / 1000\n'},
  'worktree': {'pins/board_v2.py': 'LED = 2\nGREEN = 4\n'},
  'expect': []},
 {'id': 'r3-py-doctest-docstring',
  'category': 'comments-strings',
  'label': 'intact',
  'head': {'atlas/__init__.py': '', 'atlas/projection.py': 'def mercator(lat):\n    return lat\n'},
  'index': {'atlas/projection.py': 'r"""Map projections.\n'
                                   '\n'
                                   'Typical use::\n'
                                   '\n'
                                   '    from atlas.tiles import tile_at\n'
                                   '    from atlas.projection import mercator\n'
                                   '\n'
                                   '    tile_at(*mercator(51.5), zoom=9)\n'
                                   '"""\n'
                                   'import math\n'
                                   '\n'
                                   '\n'
                                   'def mercator(lat):\n'
                                   '    """Return the Mercator y for a latitude.\n'
                                   '\n'
                                   '    from atlas.tiles import tile_at is the next step.\n'
                                   '    """\n'
                                   '    # import atlas.tiles  # circular, see the tile code\n'
                                   '    return math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))\n'},
  'worktree': {'atlas/tiles.py': 'from atlas.projection import mercator\n'
                                 '\n'
                                 '\n'
                                 'def tile_at(y, zoom):\n'
                                 '    return int(mercator(y)), zoom\n'},
  'expect': []},
 {'id': 'r3-py-test-writes-source-files',
  'category': 'comments-strings',
  'label': 'intact',
  'head': {'importgraph/__init__.py': '',
           'importgraph/scan.py': 'import ast\n'
                                  '\n'
                                  '\n'
                                  'def names(src):\n'
                                  '    return [n.module for n in ast.walk(ast.parse(src)) if isinstance(n, '
                                  'ast.ImportFrom)]\n'},
  'index': {'tests/test_scan.py': 'import textwrap\n'
                                  '\n'
                                  'from importgraph.scan import names\n'
                                  '\n'
                                  "SAMPLE = textwrap.dedent('''\n"
                                  '    from helpers import shout\n'
                                  '    from importgraph.cycles import find_cycles\n'
                                  '\n'
                                  '    shout(find_cycles())\n'
                                  "''')\n"
                                  '\n'
                                  '\n'
                                  'def test_names():\n'
                                  '    assert names(SAMPLE) == ["helpers", "importgraph.cycles"]\n'
                                  '    assert names("from helpers import (\\n  shout,\\n)") == '
                                  '["helpers"]\n'},
  'worktree': {'helpers.py': 'def shout(x):\n    print(x)\n',
               'importgraph/cycles.py': 'def find_cycles():\n    return []\n'},
  'expect': []},
 {'id': 'r3-py-installed-redis-vs-local-redis',
  'category': 'installed-lookalike',
  'label': 'intact',
  'head': {'requirements.txt': 'redis>=5\n',
           'relay/__init__.py': '',
           'relay/queue/__init__.py': '',
           'relay/queue/client.py': "URL = 'redis://localhost'\n"},
  'index': {'relay/queue/client.py': 'import redis\n'
                                     'from redis import Redis\n'
                                     '\n'
                                     'URL = "redis://localhost"\n'
                                     '\n'
                                     '\n'
                                     'def connect() -> Redis:\n'
                                     '    return redis.Redis.from_url(URL)\n'},
  'worktree': {'relay/queue/redis.py': 'class FakeRedis:\n    pass\n',
               'scripts/redis.py': "print('start a local server')\n"},
  'expect': []},
 {'id': 'r3-py-suppress-import-error',
  'category': 'py-optional',
  'label': 'intact',
  'head': {'lexer/__init__.py': '', 'lexer/scan.py': 'def scan(s):\n    return s.split()\n'},
  'index': {'lexer/scan.py': 'from contextlib import suppress\n'
                             '\n'
                             '\n'
                             'def scan(s):\n'
                             '    return s.split()\n'
                             '\n'
                             '\n'
                             'with suppress(ImportError):\n'
                             '    from lexer._accel import scan  # noqa: F811\n'},
  'worktree': {'lexer/_accel.py': 'def scan(s):\n    return s.split()\n'},
  'expect': []},
 {'id': 'r3-py-find-spec-guard',
  'category': 'py-optional',
  'label': 'intact',
  'head': {'beacon/__init__.py': '', 'beacon/app.py': "def start():\n    return 'up'\n"},
  'index': {'beacon/app.py': 'import importlib.util\n'
                             '\n'
                             '\n'
                             'def start():\n'
                             '    if importlib.util.find_spec("beacon.devtools") is not None:\n'
                             '        from beacon.devtools import install\n'
                             '\n'
                             '        install()\n'
                             '    return "up"\n'},
  'worktree': {'beacon/devtools.py': "def install():\n    print('dev tools on')\n"},
  'expect': []},
 {'id': 'r3-py-scm-version-file-ignored',
  'category': 'generated',
  'label': 'intact',
  'head': {'.gitignore': 'src/kelp/_version.py\n*.egg-info/\n',
           'pyproject.toml': '[build-system]\n'
                             'requires = ["setuptools", "setuptools-scm"]\n'
                             '\n'
                             '[project]\n'
                             'name = "kelp"\n'
                             'dynamic = ["version"]\n'
                             '\n'
                             '[tool.setuptools_scm]\n'
                             'version_file = "src/kelp/_version.py"\n',
           'src/kelp/__init__.py': ''},
  'index': {'src/kelp/__init__.py': '"""Kelp forest models."""\n'
                                    'from kelp._version import version as __version__\n'
                                    '\n'
                                    '__all__ = ["__version__"]\n'},
  'worktree': {'src/kelp/_version.py': "version = '0.4.1.dev3'\n"},
  'expect': []},
 {'id': 'r3-py-protobuf-names-built-at-runtime',
  'category': 'generated',
  'label': 'intact',
  'head': {'requirements.txt': 'protobuf\n',
           'proto/parcels.proto': 'syntax = "proto3";\nmessage Parcel { string sku = 1; }\n',
           'depotd/__init__.py': ''},
  'index': {'depotd/parcels_pb2.py': '# -*- coding: utf-8 -*-\n'
                                     '# Generated by the protocol buffer compiler.  DO NOT EDIT!\n'
                                     '# source: parcels.proto\n'
                                     '"""Generated protocol buffer code."""\n'
                                     'from google.protobuf import descriptor_pool as _descriptor_pool\n'
                                     'from google.protobuf.internal import builder as _builder\n'
                                     '\n'
                                     'DESCRIPTOR = '
                                     '_descriptor_pool.Default().AddSerializedFile(b\'\\n\\rparcels.proto\\"\\x15\\n\\x06Parcel\\x12\\x0b\\n\\x03sku\\x18\\x01 '
                                     "\\x01(\\tb\\x06proto3')\n"
                                     '\n'
                                     '_globals = globals()\n'
                                     '_builder.BuildMessageAndEnumDescriptors(DESCRIPTOR, _globals)\n'
                                     "_builder.BuildTopDescriptorsAndMessages(DESCRIPTOR, 'parcels_pb2', "
                                     '_globals)\n',
            'depotd/server.py': 'from depotd.parcels_pb2 import Parcel\n'
                                '\n'
                                '\n'
                                'def accept(sku):\n'
                                '    return Parcel(sku=sku)\n'},
  'worktree': {'proto/routes.proto': 'syntax = "proto3";\nmessage Route { string name = 1; }\n'},
  'expect': []},
 {'id': 'r3-py-fixture-with-deliberate-bad-import',
  'category': 'fixtures',
  'label': 'intact',
  'head': {'deadlint/__init__.py': '', 'deadlint/check.py': 'def check(path):\n    return []\n'},
  'index': {'tests/fixtures/unresolved/main.py': '"""Input for test_check: this import must not resolve."""\n'
                                                 'from unresolved_sibling import total\n'
                                                 '\n'
                                                 'print(total([1, 2]))\n',
            'tests/test_check.py': 'from pathlib import Path\n'
                                   '\n'
                                   'from deadlint.check import check\n'
                                   '\n'
                                   "CASE = Path(__file__).parent / 'fixtures' / 'unresolved'\n"
                                   '\n'
                                   '\n'
                                   'def test_unresolved():\n'
                                   '    assert check(CASE) == []\n'},
  'expect': []},
 {'id': 'r3-py-vendored-self-absolute-import',
  'category': 'vendored',
  'label': 'intact',
  'head': {'mailmerge/__init__.py': '', 'mailmerge/config.py': 'def load(s):\n    return {}\n'},
  'index': {'mailmerge/_vendor/__init__.py': 'import os\n'
                                             'import sys\n'
                                             '\n'
                                             'sys.path.insert(0, os.path.dirname(__file__))\n',
            'mailmerge/_vendor/tinyyaml/__init__.py': 'from tinyyaml.scanner import scan\n'
                                                      '\n'
                                                      '\n'
                                                      'def load(s):\n'
                                                      '    return dict(scan(s))\n',
            'mailmerge/_vendor/tinyyaml/scanner.py': 'def scan(s):\n'
                                                     '    for line in s.splitlines():\n'
                                                     "        key, _, value = line.partition(':')\n"
                                                     '        yield key.strip(), value.strip()\n',
            'mailmerge/_vendor/tinyyaml/LICENSE': 'MIT\n',
            'mailmerge/config.py': 'from mailmerge._vendor import tinyyaml\n'
                                   '\n'
                                   '\n'
                                   'def load(s):\n'
                                   '    return tinyyaml.load(s)\n'},
  'worktree': {'scanner.py': "# unrelated: scans the inbox\nprint('scan')\n"},
  'expect': []},
 {'id': 'r3-py-remove-function-and-callers',
  'category': 'py-refactor',
  'label': 'intact',
  'head': {'orchard/__init__.py': '',
           'CHANGELOG.md': '## 3.0\n',
           'orchard/harvest.py': 'def pick(tree):\n'
                                 '    return tree\n'
                                 '\n'
                                 '\n'
                                 'def pick_all(trees):\n'
                                 '    return [pick(t) for t in trees]\n',
           'orchard/season.py': 'from orchard.harvest import pick, pick_all\n'
                                '\n'
                                '\n'
                                'def autumn(trees):\n'
                                '    return pick_all(trees) or pick(None)\n'},
  'index': {'orchard/harvest.py': 'def pick(tree):\n    return tree\n',
            'orchard/season.py': 'from orchard.harvest import pick\n'
                                 '\n'
                                 '\n'
                                 'def autumn(trees):\n'
                                 '    # pick_all() is gone: `from orchard.harvest import pick_all` no longer '
                                 'works\n'
                                 '    return [pick(t) for t in trees]\n',
            'CHANGELOG.md': '## 3.1\n\n- Removed `orchard.harvest.pick_all`.\n\n## 3.0\n'},
  'expect': []},
 {'id': 'r3-py-wip-rename-both-sides-unstaged',
  'category': 'unrelated-wip',
  'label': 'intact',
  'head': {'radar/__init__.py': '',
           'radar/blip.py': 'def track(b):\n    return b\n',
           'radar/screen.py': 'from radar.blip import track\n\n\ndef draw(b):\n    return track(b)\n',
           'radar/sweep.py': 'SPEED = 1\n'},
  'index': {'radar/screen.py': 'from radar.blip import track\n'
                               'from radar.sweep import SPEED\n'
                               '\n'
                               '\n'
                               'def draw(b):\n'
                               '    return track(b), SPEED\n'},
  'worktree': {'radar/blip.py': 'def follow(b):\n    return b\n',
               'radar/screen.py': 'from radar.blip import follow\n'
                                  'from radar.sweep import SPEED\n'
                                  '\n'
                                  '\n'
                                  'def draw(b):\n'
                                  '    return follow(b), SPEED\n'},
  'expect': []},
 {'id': 'r3-py-unstaged-deletion-with-unstaged-caller',
  'category': 'unrelated-wip',
  'label': 'intact',
  'head': {'pantry/__init__.py': '', 'pantry/jars.py': 'SIZES = (1, 2)\n', 'pantry/shelf.py': 'WIDTH = 3\n'},
  'index': {'pantry/shelf.py': 'from pantry.jars import SIZES\n\nWIDTH = 3 * max(SIZES)\n'},
  'worktree': {'pantry/jars.py': None, 'pantry/shelf.py': 'WIDTH = 6\n'},
  'expect': []},
 {'id': 'r3-py-first-commit-complete-with-scratch',
  'category': 'first-commit',
  'label': 'intact',
  'head': {},
  'index': {'.gitignore': '__pycache__/\n',
            'driftwood/__init__.py': 'from .model import Plank\n',
            'driftwood/model.py': 'from dataclasses import dataclass\n'
                                  '\n'
                                  'from .units import CM\n'
                                  '\n'
                                  '\n'
                                  '@dataclass\n'
                                  'class Plank:\n'
                                  '    length: float = 100 * CM\n',
            'driftwood/units.py': 'CM = 0.01\n',
            'tests/test_model.py': 'from driftwood import Plank\n'
                                   '\n'
                                   '\n'
                                   'def test_default():\n'
                                   '    assert Plank().length == 1\n'},
  'worktree': {'scratch.py': 'from driftwood import Plank\n\nprint(Plank(3))\n',
               'driftwood/render.py': 'from .model import Plank\n'
                                      '\n'
                                      '\n'
                                      'def draw(p: Plank):\n'
                                      "    return '=' * int(p.length)\n"},
  'expect': []},
 {'id': 'r3-py-intent-to-add-unrelated',
  'category': 'intent-to-add',
  'label': 'intact',
  'head': {'quill/__init__.py': '', 'quill/ink.py': "COLOURS = ['black']\n"},
  'index': {'quill/ink.py': "COLOURS = ['black', 'sepia']\n",
            'quill/pen.py': 'from quill.ink import COLOURS\n\nDEFAULT = COLOURS[0]\n'},
  'worktree': {'quill/paper.py': 'from quill.pen import DEFAULT\n\nMARGIN = (2, DEFAULT)\n'},
  'intent': ['quill/paper.py'],
  'expect': []},
 {'id': 'r3-py-large-commit-complete',
  'category': 'large-commit',
  'label': 'intact',
  'head': {'README.md': 'meterd\n'},
  'index': {'meterd/__init__.py': '',
            'meterd/drivers/__init__.py': '',
            'meterd/drivers/model_01.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 1\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 1)\n',
            'meterd/drivers/model_02.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 2\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 2)\n',
            'meterd/drivers/model_03.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 3\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 3)\n',
            'meterd/drivers/model_04.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 4\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 4)\n',
            'meterd/drivers/model_05.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 5\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 5)\n',
            'meterd/drivers/model_06.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 6\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 6)\n',
            'meterd/drivers/model_07.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 7\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 7)\n',
            'meterd/drivers/model_08.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 8\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 8)\n',
            'meterd/drivers/model_09.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 9\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 9)\n',
            'meterd/drivers/model_10.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 10\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 10)\n',
            'meterd/drivers/model_11.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 11\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 11)\n',
            'meterd/drivers/model_12.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 12\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 12)\n',
            'meterd/drivers/model_13.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 13\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 13)\n',
            'meterd/drivers/model_14.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 14\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 14)\n',
            'meterd/drivers/model_15.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 15\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 15)\n',
            'meterd/drivers/model_16.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 16\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 16)\n',
            'meterd/drivers/model_17.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 17\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 17)\n',
            'meterd/drivers/model_18.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 18\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 18)\n',
            'meterd/drivers/model_19.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 19\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 19)\n',
            'meterd/drivers/model_20.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 20\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 20)\n',
            'meterd/drivers/model_21.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 21\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 21)\n',
            'meterd/drivers/model_22.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 22\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 22)\n',
            'meterd/drivers/model_23.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 23\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 23)\n',
            'meterd/drivers/model_24.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 24\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 24)\n',
            'meterd/drivers/model_25.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 25\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 25)\n',
            'meterd/drivers/model_26.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 26\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 26)\n',
            'meterd/drivers/model_27.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 27\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 27)\n',
            'meterd/drivers/model_28.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 28\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 28)\n',
            'meterd/drivers/model_29.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 29\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 29)\n',
            'meterd/drivers/model_30.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 30\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 30)\n',
            'meterd/drivers/model_31.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 31\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 31)\n',
            'meterd/drivers/model_32.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 32\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 32)\n',
            'meterd/drivers/model_33.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 33\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 33)\n',
            'meterd/drivers/model_34.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 34\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 34)\n',
            'meterd/drivers/model_35.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 35\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 35)\n',
            'meterd/drivers/model_36.py': 'from ..wire import Frame\n'
                                          'from . import _common\n'
                                          '\n'
                                          'MODEL = 36\n'
                                          '\n'
                                          '\n'
                                          'def decode(raw):\n'
                                          '    return _common.scale(Frame(raw), 36)\n',
            'meterd/wire.py': 'class Frame:\n    def __init__(self, raw):\n        self.raw = raw\n',
            'meterd/drivers/_common.py': 'def scale(frame, by):\n    return frame.raw * by\n',
            'meterd/drivers/index.py': 'from . import (\n'
                                       '    model_01,\n'
                                       '    model_02,\n'
                                       '    model_03,\n'
                                       '    model_04,\n'
                                       '    model_05,\n'
                                       '    model_06,\n'
                                       '    model_07,\n'
                                       '    model_08,\n'
                                       '    model_09,\n'
                                       '    model_10,\n'
                                       '    model_11,\n'
                                       '    model_12,\n'
                                       '    model_13,\n'
                                       '    model_14,\n'
                                       '    model_15,\n'
                                       '    model_16,\n'
                                       '    model_17,\n'
                                       '    model_18,\n'
                                       '    model_19,\n'
                                       '    model_20,\n'
                                       '    model_21,\n'
                                       '    model_22,\n'
                                       '    model_23,\n'
                                       '    model_24,\n'
                                       '    model_25,\n'
                                       '    model_26,\n'
                                       '    model_27,\n'
                                       '    model_28,\n'
                                       '    model_29,\n'
                                       '    model_30,\n'
                                       '    model_31,\n'
                                       '    model_32,\n'
                                       '    model_33,\n'
                                       '    model_34,\n'
                                       '    model_35,\n'
                                       '    model_36,\n'
                                       ')\n'
                                       '\n'
                                       'ALL = [model_01, model_02, model_03, model_04, model_05, model_06, '
                                       'model_07, model_08, model_09, model_10, model_11, model_12, '
                                       'model_13, model_14, model_15, model_16, model_17, model_18, '
                                       'model_19, model_20, model_21, model_22, model_23, model_24, '
                                       'model_25, model_26, model_27, model_28, model_29, model_30, '
                                       'model_31, model_32, model_33, model_34, model_35, model_36]\n'},
  'worktree': {'meterd/drivers/model_37.py': 'from ..wire import Frame\n\nMODEL = 37\n',
               'meterd/drivers/common.py': 'def scale():\n    pass\n'},
  'expect': []},
 {'id': 'r3-ts-nodenext-js-specifier',
  'category': 'ts-extensions',
  'label': 'omission',
  'head': {'package.json': '{"name": "tidewatch", "type": "module"}\n',
           'tsconfig.json': '{\n'
                            '  "compilerOptions": {"module": "NodeNext", "moduleResolution": "NodeNext", '
                            '"strict": true, "outDir": "dist"},\n'
                            '  "include": ["src"]\n'
                            '}\n',
           'src/sensors/depth.ts': 'export const depth = (raw: number): number => raw / 10;\n',
           'src/main.ts': 'import { depth } from "./sensors/depth.js";\n'
                          '\n'
                          'process.stdout.write(String(depth(5)));\n'},
  'index': {'src/main.ts': 'import { depth } from "./sensors/depth.js";\n'
                           'import { salinity } from "./sensors/salinity.js";\n'
                           '\n'
                           'process.stdout.write(`${depth(5)} ${salinity(31)}`);\n'},
  'worktree': {'src/sensors/salinity.ts': 'export const salinity = (raw: number): number => raw * 1.2;\n'},
  'expect': [{'missing': 'src/sensors/salinity.ts', 'importer': 'src/main.ts', 'line': 2}]},
 {'id': 'r3-ts-mjs-specifier-for-mts',
  'category': 'ts-extensions',
  'label': 'omission',
  'head': {'package.json': '{"name": "hopper"}\n',
           'tsconfig.json': '{\n'
                            '  "compilerOptions": {"module": "NodeNext", "moduleResolution": "NodeNext", '
                            '"strict": true, "outDir": "dist"},\n'
                            '  "include": ["src"]\n'
                            '}\n',
           'src/build.mts': 'export const build = (): string => "ok";\n'},
  'index': {'src/build.mts': 'import { readFile } from "node:fs/promises";\n'
                             '\n'
                             'import { tokenize, type Token } from "./tokens.mjs";\n'
                             '\n'
                             'export async function build(path: string): Promise<Token[]> {\n'
                             '  return tokenize(await readFile(path, "utf8"));\n'
                             '}\n'},
  'worktree': {'src/tokens.mts': 'export type Token = { text: string };\n'
                                 '\n'
                                 'export const tokenize = (s: string): Token[] => s.split(" ").map((text) => '
                                 '({ text }));\n'},
  'expect': [{'missing': 'src/tokens.mts', 'importer': 'src/build.mts', 'line': 3}]},
 {'id': 'r3-mjs-script-helper',
  'category': 'js-untracked',
  'label': 'omission',
  'head': {'package.json': '{"name": "lanternfish", "version": "3.2.0", "scripts": {"release": "node '
                           'scripts/release.mjs"}}\n',
           'scripts/release.mjs': 'export const version = "3.2.0";\n'},
  'index': {'scripts/release.mjs': 'import { section } from "./lib/changelog.mjs";\n'
                                   '\n'
                                   'export const version = "3.3.0";\n'
                                   'export const notes = section(version, ["faster startup"]);\n'},
  'worktree': {'scripts/lib/changelog.mjs': 'export function section(version, items) {\n'
                                            '  return [`## ${version}`, ...items.map((i) => `- '
                                            '${i}`)].join("\\n");\n'
                                            '}\n'},
  'expect': [{'missing': 'scripts/lib/changelog.mjs', 'importer': 'scripts/release.mjs', 'line': 1}]},
 {'id': 'r3-cjs-config-in-module-package',
  'category': 'js-cjs',
  'label': 'omission',
  'head': {'package.json': '{"name": "brickwork", "type": "module"}\n',
           '.eslintrc.cjs': 'module.exports = { root: true };\n'},
  'index': {'.eslintrc.cjs': 'const house = require("./eslint/house-rules.cjs");\n'
                             '\n'
                             'module.exports = {\n'
                             '  root: true,\n'
                             '  extends: ["eslint:recommended"],\n'
                             '  rules: { ...house.rules, "no-console": "off" },\n'
                             '};\n'},
  'worktree': {'eslint/house-rules.cjs': 'module.exports = { rules: { eqeqeq: "error" } };\n'},
  'expect': [{'missing': 'eslint/house-rules.cjs', 'importer': '.eslintrc.cjs', 'line': 1}]},
 {'id': 'r3-cjs-directory-index',
  'category': 'js-cjs',
  'label': 'omission',
  'head': {'package.json': '{"name": "ferry"}\n',
           'server/app.js': 'module.exports = () => "app";\n',
           'server/routes/index.js': 'module.exports = ["/"];\n'},
  'index': {'server/app.js': '"use strict";\n'
                             '\n'
                             'const routes = require("./routes");\n'
                             'const middleware = require("./middleware");\n'
                             '\n'
                             'module.exports = function createApp() {\n'
                             '  return { routes, stack: middleware.map((m) => m.name) };\n'
                             '};\n'},
  'worktree': {'server/middleware/index.js': 'function gzip(req, res, next) {\n'
                                             '  next();\n'
                                             '}\n'
                                             '\n'
                                             'module.exports = [gzip];\n'},
  'expect': [{'missing': 'server/middleware/index.js', 'importer': 'server/app.js', 'line': 4}]},
 {'id': 'r3-tsx-directory-component',
  'category': 'js-untracked',
  'label': 'omission',
  'head': {'src/App.tsx': 'export default function App() {\n  return <main>Hello</main>;\n}\n'},
  'index': {'src/App.tsx': 'import { useState } from "react";\n'
                           '\n'
                           'import Modal from "./components/Modal";\n'
                           '\n'
                           'export default function App() {\n'
                           '  const [open, setOpen] = useState(false);\n'
                           '  return (\n'
                           '    <main>\n'
                           "      <button onClick={() => setOpen(true)}>Don't press</button>\n"
                           '      {open && <Modal title="You pressed it" onClose={() => setOpen(false)} />}\n'
                           '    </main>\n'
                           '  );\n'
                           '}\n'},
  'worktree': {'src/components/Modal/index.tsx': 'type Props = { title: string; onClose: () => void };\n'
                                                 '\n'
                                                 'export default function Modal({ title, onClose }: Props) '
                                                 '{\n'
                                                 '  return <dialog open onClick={onClose}>{title}</dialog>;\n'
                                                 '}\n'},
  'expect': [{'missing': 'src/components/Modal/index.tsx', 'importer': 'src/App.tsx', 'line': 3}]},
 {'id': 'r3-vue-route-dynamic-import',
  'category': 'js-untracked',
  'label': 'omission',
  'head': {'src/views/Home.vue': '<template><h1>Home</h1></template>\n',
           'src/router.js': 'export const routes = [{ path: "/", component: () => import("./views/Home.vue") '
                            '}];\n'},
  'index': {'src/router.js': 'export const routes = [\n'
                             '  { path: "/", component: () => import("./views/Home.vue") },\n'
                             '  {\n'
                             '    path: "/billing",\n'
                             '    meta: { auth: true },\n'
                             '    component: () => import(/* webpackChunkName: "billing" */ '
                             '"./views/Billing.vue"),\n'
                             '  },\n'
                             '];\n'},
  'worktree': {'src/views/Billing.vue': '<template><h1>Billing</h1></template>\n'},
  'expect': [{'missing': 'src/views/Billing.vue', 'importer': 'src/router.js', 'line': 6}]},
 {'id': 'r3-js-side-effect-import',
  'category': 'js-untracked',
  'label': 'omission',
  'head': {'web/index.js': 'export const boot = () => 1;\n'},
  'index': {'web/index.js': 'import "./polyfills.js";\n\nexport const boot = () => [3, 1].toSortedCopy();\n'},
  'worktree': {'web/polyfills.js': 'Array.prototype.toSortedCopy = function () {\n'
                                   '  return [...this].sort();\n'
                                   '};\n'},
  'expect': [{'missing': 'web/polyfills.js', 'importer': 'web/index.js', 'line': 1}]},
 {'id': 'r3-ts-first-commit-route-missing',
  'category': 'first-commit',
  'label': 'omission',
  'head': {},
  'index': {'.gitignore': 'node_modules\ndist\n',
            'package.json': '{"name": "potluck", "dependencies": {"express": "^4.19.0"}}\n',
            'tsconfig.json': '{"compilerOptions": {"strict": true, "esModuleInterop": true, "module": '
                             '"commonjs", "outDir": "dist"}}\n',
            'src/server.ts': 'import express from "express";\n'
                             '\n'
                             'import { dishes } from "./routes/dishes";\n'
                             'import { guests } from "./routes/guests";\n'
                             '\n'
                             'const app = express();\n'
                             'app.use("/dishes", dishes);\n'
                             'app.use("/guests", guests);\n'
                             'app.listen(3000);\n',
            'src/routes/dishes.ts': 'import { Router } from "express";\n\nexport const dishes = Router();\n'},
  'worktree': {'src/routes/guests.ts': 'import { Router } from "express";\n'
                                       '\n'
                                       'export const guests = Router();\n'},
  'expect': [{'missing': 'src/routes/guests.ts', 'importer': 'src/server.ts', 'line': 4}]},
 {'id': 'r3-ts-intent-to-add-hook',
  'category': 'intent-to-add',
  'label': 'omission',
  'head': {'src/Player.tsx': 'export const Player = () => <audio controls />;\n'},
  'index': {'src/Player.tsx': 'import { useVolume } from "./useVolume";\n'
                              '\n'
                              'export const Player = () => {\n'
                              '  const volume = useVolume();\n'
                              '  return <audio controls data-volume={volume} />;\n'
                              '};\n'},
  'worktree': {'src/useVolume.ts': 'import { useState } from "react";\n'
                                   '\n'
                                   'export const useVolume = () => useState(0.5)[0];\n'},
  'intent': ['src/useVolume.ts'],
  'expect': [{'missing': 'src/useVolume.ts', 'importer': 'src/Player.tsx', 'line': 1}]},
 {'id': 'r3-ts-large-commit-barrel-line',
  'category': 'large-commit',
  'label': 'omission',
  'head': {'packages/icons/package.json': '{"name": "@kite/icons", "main": "src/index.ts"}\n'},
  'index': {'packages/icons/src/Anchor.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                             '\n'
                                             'export function Anchor(props: SvgProps) {\n'
                                             '  return <Svg {...props} label="anchor" />;\n'
                                             '}\n',
            'packages/icons/src/Bell.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                           '\n'
                                           'export function Bell(props: SvgProps) {\n'
                                           '  return <Svg {...props} label="bell" />;\n'
                                           '}\n',
            'packages/icons/src/Camera.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                             '\n'
                                             'export function Camera(props: SvgProps) {\n'
                                             '  return <Svg {...props} label="camera" />;\n'
                                             '}\n',
            'packages/icons/src/Drum.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                           '\n'
                                           'export function Drum(props: SvgProps) {\n'
                                           '  return <Svg {...props} label="drum" />;\n'
                                           '}\n',
            'packages/icons/src/Eagle.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                            '\n'
                                            'export function Eagle(props: SvgProps) {\n'
                                            '  return <Svg {...props} label="eagle" />;\n'
                                            '}\n',
            'packages/icons/src/Feather.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                              '\n'
                                              'export function Feather(props: SvgProps) {\n'
                                              '  return <Svg {...props} label="feather" />;\n'
                                              '}\n',
            'packages/icons/src/Globe.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                            '\n'
                                            'export function Globe(props: SvgProps) {\n'
                                            '  return <Svg {...props} label="globe" />;\n'
                                            '}\n',
            'packages/icons/src/Heart.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                            '\n'
                                            'export function Heart(props: SvgProps) {\n'
                                            '  return <Svg {...props} label="heart" />;\n'
                                            '}\n',
            'packages/icons/src/Inbox.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                            '\n'
                                            'export function Inbox(props: SvgProps) {\n'
                                            '  return <Svg {...props} label="inbox" />;\n'
                                            '}\n',
            'packages/icons/src/Jar.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                          '\n'
                                          'export function Jar(props: SvgProps) {\n'
                                          '  return <Svg {...props} label="jar" />;\n'
                                          '}\n',
            'packages/icons/src/Key.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                          '\n'
                                          'export function Key(props: SvgProps) {\n'
                                          '  return <Svg {...props} label="key" />;\n'
                                          '}\n',
            'packages/icons/src/Lamp.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                           '\n'
                                           'export function Lamp(props: SvgProps) {\n'
                                           '  return <Svg {...props} label="lamp" />;\n'
                                           '}\n',
            'packages/icons/src/Map.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                          '\n'
                                          'export function Map(props: SvgProps) {\n'
                                          '  return <Svg {...props} label="map" />;\n'
                                          '}\n',
            'packages/icons/src/Note.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                           '\n'
                                           'export function Note(props: SvgProps) {\n'
                                           '  return <Svg {...props} label="note" />;\n'
                                           '}\n',
            'packages/icons/src/Orbit.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                            '\n'
                                            'export function Orbit(props: SvgProps) {\n'
                                            '  return <Svg {...props} label="orbit" />;\n'
                                            '}\n',
            'packages/icons/src/Pin.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                          '\n'
                                          'export function Pin(props: SvgProps) {\n'
                                          '  return <Svg {...props} label="pin" />;\n'
                                          '}\n',
            'packages/icons/src/Quote.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                            '\n'
                                            'export function Quote(props: SvgProps) {\n'
                                            '  return <Svg {...props} label="quote" />;\n'
                                            '}\n',
            'packages/icons/src/Rocket.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                             '\n'
                                             'export function Rocket(props: SvgProps) {\n'
                                             '  return <Svg {...props} label="rocket" />;\n'
                                             '}\n',
            'packages/icons/src/Star.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                           '\n'
                                           'export function Star(props: SvgProps) {\n'
                                           '  return <Svg {...props} label="star" />;\n'
                                           '}\n',
            'packages/icons/src/Truck.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                            '\n'
                                            'export function Truck(props: SvgProps) {\n'
                                            '  return <Svg {...props} label="truck" />;\n'
                                            '}\n',
            'packages/icons/src/Umbrella.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                               '\n'
                                               'export function Umbrella(props: SvgProps) {\n'
                                               '  return <Svg {...props} label="umbrella" />;\n'
                                               '}\n',
            'packages/icons/src/Violin.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                             '\n'
                                             'export function Violin(props: SvgProps) {\n'
                                             '  return <Svg {...props} label="violin" />;\n'
                                             '}\n',
            'packages/icons/src/Wave.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                           '\n'
                                           'export function Wave(props: SvgProps) {\n'
                                           '  return <Svg {...props} label="wave" />;\n'
                                           '}\n',
            'packages/icons/src/Zap.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                          '\n'
                                          'export function Zap(props: SvgProps) {\n'
                                          '  return <Svg {...props} label="zap" />;\n'
                                          '}\n',
            'packages/icons/src/Svg.tsx': 'export type SvgProps = { size?: number; label?: string };\n'
                                          '\n'
                                          'export const Svg = ({ size = 16, label }: SvgProps) => <svg '
                                          'width={size} aria-label={label} />;\n',
            'packages/icons/src/index.ts': 'export { Anchor } from "./Anchor";\n'
                                           'export { Bell } from "./Bell";\n'
                                           'export { Camera } from "./Camera";\n'
                                           'export { Drum } from "./Drum";\n'
                                           'export { Eagle } from "./Eagle";\n'
                                           'export { Feather } from "./Feather";\n'
                                           'export { Globe } from "./Globe";\n'
                                           'export { Heart } from "./Heart";\n'
                                           'export { Inbox } from "./Inbox";\n'
                                           'export { Jar } from "./Jar";\n'
                                           'export { Key } from "./Key";\n'
                                           'export { Lamp } from "./Lamp";\n'
                                           'export { Map } from "./Map";\n'
                                           'export { Note } from "./Note";\n'
                                           'export { Orbit } from "./Orbit";\n'
                                           'export { Pin } from "./Pin";\n'
                                           'export { Quote } from "./Quote";\n'
                                           'export { Ribbon } from "./Ribbon";\n'
                                           'export { Rocket } from "./Rocket";\n'
                                           'export { Star } from "./Star";\n'
                                           'export { Truck } from "./Truck";\n'
                                           'export { Umbrella } from "./Umbrella";\n'
                                           'export { Violin } from "./Violin";\n'
                                           'export { Wave } from "./Wave";\n'
                                           'export { Zap } from "./Zap";\n'},
  'worktree': {'packages/icons/src/Ribbon.tsx': 'import { Svg, type SvgProps } from "./Svg";\n'
                                                '\n'
                                                'export function Ribbon(props: SvgProps) {\n'
                                                '  return <Svg {...props} label="ribbon" />;\n'
                                                '}\n'},
  'expect': [{'missing': 'packages/icons/src/Ribbon.tsx',
              'importer': 'packages/icons/src/index.ts',
              'line': 18}]},
 {'id': 'r3-ts-baseurl-bare-specifier',
  'category': 'ts-config',
  'label': 'omission',
  'head': {'tsconfig.json': '{\n'
                            '  // imports are written from src\n'
                            '  "compilerOptions": {\n'
                            '    "baseUrl": "./src",\n'
                            '    "jsx": "preserve",\n'
                            '  }\n'
                            '}\n',
           'src/services/http.ts': 'export const http = (path: string) => fetch(path);\n',
           'src/pages/inbox.tsx': 'export default function Inbox() {\n  return <ul />;\n}\n'},
  'index': {'src/pages/inbox.tsx': 'import { useEffect } from "react";\n'
                                   'import { http } from "services/http";\n'
                                   'import { markRead } from "services/messages";\n'
                                   '\n'
                                   'export default function Inbox() {\n'
                                   '  useEffect(() => {\n'
                                   '    http("/inbox").then(() => markRead("all"));\n'
                                   '  }, []);\n'
                                   '  return <ul />;\n'
                                   '}\n'},
  'worktree': {'src/services/messages.ts': 'export const markRead = (id: string) => id;\n'},
  'expect': [{'missing': 'src/services/messages.ts', 'importer': 'src/pages/inbox.tsx', 'line': 3}]},
 {'id': 'r3-ts-extends-base-in-other-folder',
  'category': 'ts-config',
  'label': 'omission',
  'head': {'config/tsconfig.base.json': '{\n'
                                        '  "compilerOptions": {\n'
                                        '    "strict": true,\n'
                                        '    "paths": { "~shared/*": ["../libs/shared/*"] }\n'
                                        '  }\n'
                                        '}\n',
           'apps/kiosk/tsconfig.json': '{\n'
                                       '  "extends": "../../config/tsconfig.base.json",\n'
                                       '  "include": ["src"]\n'
                                       '}\n',
           'libs/shared/money.ts': 'export const cents = (n: number) => Math.round(n * 100);\n',
           'apps/kiosk/src/till.ts': 'import { cents } from "~shared/money";\n'
                                     '\n'
                                     'export const open = cents(20);\n'},
  'index': {'apps/kiosk/src/till.ts': 'import { cents } from "~shared/money";\n'
                                      'import { stamp } from "~shared/receipt";\n'
                                      '\n'
                                      'export const open = stamp(cents(20));\n'},
  'worktree': {'libs/shared/receipt.ts': 'export const stamp = (n: number) => `${n} @ ${Date.now()}`;\n'},
  'expect': [{'missing': 'libs/shared/receipt.ts', 'importer': 'apps/kiosk/src/till.ts', 'line': 2}]},
 {'id': 'r3-ts-references-hold-the-paths',
  'category': 'ts-config',
  'label': 'omission',
  'head': {'tsconfig.json': '{\n'
                            '  "files": [],\n'
                            '  "references": [{ "path": "./tsconfig.app.json" }, { "path": '
                            '"./tsconfig.node.json" }]\n'
                            '}\n',
           'tsconfig.app.json': '{\n'
                                '  "compilerOptions": {\n'
                                '    "composite": true,\n'
                                '    "baseUrl": ".",\n'
                                '    "paths": { "@/*": ["src/*"] }\n'
                                '  },\n'
                                '  "include": ["src"]\n'
                                '}\n',
           'tsconfig.node.json': '{\n'
                                 '  "compilerOptions": { "composite": true },\n'
                                 '  "include": ["vite.config.ts"]\n'
                                 '}\n',
           'vite.config.ts': 'export default {};\n',
           'src/main.ts': 'export {};\n'},
  'index': {'src/main.ts': 'import { createStore } from "@/state/store";\n'
                           '\n'
                           'export const store = createStore();\n'},
  'worktree': {'src/state/store.ts': 'export const createStore = () => new Map<string, unknown>();\n'},
  'expect': [{'missing': 'src/state/store.ts', 'importer': 'src/main.ts', 'line': 1}]},
 {'id': 'r3-js-package-imports-hash',
  'category': 'js-package-map',
  'label': 'omission',
  'head': {'package.json': '{\n'
                           '  "name": "gullwing",\n'
                           '  "type": "module",\n'
                           '  "imports": { "#db/*": "./src/db/*.js" }\n'
                           '}\n',
           'src/db/client.js': 'export const query = (sql) => [sql];\n',
           'src/report.js': 'import { query } from "#db/client";\n'
                            '\n'
                            'export const rows = query("select 1");\n'},
  'index': {'src/report.js': 'import { query } from "#db/client";\n'
                             'import { withRetry } from "#db/retry";\n'
                             '\n'
                             'export const rows = withRetry(() => query("select 1"));\n'},
  'worktree': {'src/db/retry.js': 'export function withRetry(fn) {\n'
                                  '  try {\n'
                                  '    return fn();\n'
                                  '  } catch {\n'
                                  '    return fn();\n'
                                  '  }\n'
                                  '}\n'},
  'expect': [{'missing': 'src/db/retry.js', 'importer': 'src/report.js', 'line': 2}]},
 {'id': 'r3-ts-workspace-subpath-export',
  'category': 'js-monorepo',
  'label': 'omission',
  'head': {'package.json': '{"private": true, "workspaces": ["packages/*", "apps/*"]}\n',
           'packages/format/package.json': '{\n'
                                           '  "name": "@lark/format",\n'
                                           '  "exports": {\n'
                                           '    "./date": "./src/date.ts"\n'
                                           '  }\n'
                                           '}\n',
           'packages/format/src/date.ts': 'export const day = (d: Date) => d.toISOString().slice(0, 10);\n',
           'apps/admin/package.json': '{"name": "admin", "dependencies": {"@lark/format": "workspace:*"}}\n',
           'apps/admin/src/table.ts': 'import { day } from "@lark/format/date";\n'
                                      '\n'
                                      'export const cell = (d: Date) => day(d);\n'},
  'index': {'packages/format/package.json': '{\n'
                                            '  "name": "@lark/format",\n'
                                            '  "exports": {\n'
                                            '    "./date": "./src/date.ts",\n'
                                            '    "./currency": "./src/currency.ts"\n'
                                            '  }\n'
                                            '}\n',
            'apps/admin/src/table.ts': 'import { day } from "@lark/format/date";\n'
                                       'import { euros } from "@lark/format/currency";\n'
                                       '\n'
                                       'export const cell = (d: Date, n: number) => `${day(d)} '
                                       '${euros(n)}`;\n'},
  'worktree': {'packages/format/src/currency.ts': 'export const euros = (n: number) => '
                                                  '`€${n.toFixed(2)}`;\n'},
  'expect': [{'missing': 'packages/format/src/currency.ts',
              'importer': 'apps/admin/src/table.ts',
              'line': 2}]},
 {'id': 'r3-ts-namespace-reexport-untracked',
  'category': 'js-reexport',
  'label': 'omission',
  'head': {'src/design/index.ts': 'export * from "./space";\n',
           'src/design/space.ts': 'export const gap = 8;\n'},
  'index': {'src/design/index.ts': 'export * from "./space";\nexport * as palette from "./palette";\n'},
  'worktree': {'src/design/palette.ts': 'export const ink = "#111";\nexport const sand = "#eed";\n'},
  'expect': [{'missing': 'src/design/palette.ts', 'importer': 'src/design/index.ts', 'line': 2}]},
 {'id': 'r3-ts-barrel-line-unstaged',
  'category': 'js-reexport',
  'label': 'omission',
  'head': {'src/forms/index.ts': 'export { TextField } from "./TextField";\n',
           'src/forms/TextField.tsx': 'export const TextField = () => <input />;\n',
           'src/Signup.tsx': 'import { TextField } from "./forms";\n'
                             '\n'
                             'export const Signup = () => <TextField />;\n'},
  'index': {'src/forms/DateField.tsx': 'export const DateField = () => <input type="date" />;\n',
            'src/Signup.tsx': 'import { DateField, TextField } from "./forms";\n'
                              '\n'
                              'export const Signup = () => (\n'
                              '  <>\n'
                              '    <TextField />\n'
                              '    <DateField />\n'
                              '  </>\n'
                              ');\n'},
  'worktree': {'src/forms/index.ts': 'export { DateField } from "./DateField";\n'
                                     'export { TextField } from "./TextField";\n'},
  'expect': [{'missing': 'src/forms/index.ts', 'importer': 'src/Signup.tsx', 'line': 1}]},
 {'id': 'r3-ts-partial-class-unstaged',
  'category': 'js-partial',
  'label': 'omission',
  'head': {'src/errors.ts': 'export class AppError extends Error {}\n',
           'src/api.ts': 'export const call = async () => 1;\n'},
  'index': {'src/errors.ts': '/** Base class for everything we throw. */\n'
                             'export class AppError extends Error {}\n',
            'src/api.ts': 'import { HttpError } from "./errors";\n'
                          '\n'
                          'export async function call(url: string): Promise<unknown> {\n'
                          '  const res = await fetch(url);\n'
                          '  if (!res.ok) throw new HttpError(res.status);\n'
                          '  return res.json();\n'
                          '}\n'},
  'worktree': {'src/errors.ts': '/** Base class for everything we throw. */\n'
                                'export class AppError extends Error {}\n'
                                '\n'
                                'export class HttpError extends AppError {\n'
                                '  constructor(readonly status: number) {\n'
                                '    super(`HTTP ${status}`);\n'
                                '  }\n'
                                '}\n'},
  'expect': [{'missing': 'src/errors.ts', 'importer': 'src/api.ts', 'line': 1}]},
 {'id': 'r3-cjs-export-removed-caller-unstaged',
  'category': 'js-cjs',
  'label': 'omission',
  'head': {'lib/strings.js': 'const pad = (s, n) => String(s).padStart(n);\n'
                             'const leftTrim = (s) => s.trimStart();\n'
                             '\n'
                             'module.exports = { pad, leftTrim };\n',
           'lib/table.js': 'const { pad, leftTrim } = require("./strings");\n'
                           '\n'
                           'module.exports.row = (cells) => cells.map((c) => pad(leftTrim(c), '
                           '8)).join("|");\n'},
  'index': {'lib/strings.js': 'const pad = (s, n) => String(s).padStart(n);\n\nmodule.exports = { pad };\n'},
  'worktree': {'lib/table.js': 'const { pad } = require("./strings");\n'
                               '\n'
                               'module.exports.row = (cells) => cells.map((c) => pad(c.trimStart(), '
                               '8)).join("|");\n'},
  'expect': [{'missing': 'lib/table.js', 'importer': 'lib/table.js', 'line': 1}]},
 {'id': 'r3-js-default-to-named-caller-unstaged',
  'category': 'js-rename',
  'label': 'omission',
  'head': {'src/parse.js': 'export default function parse(s) {\n  return s.split(",");\n}\n',
           'src/load.js': 'import parse from "./parse.js";\n\nexport const load = (s) => parse(s).length;\n'},
  'index': {'src/parse.js': 'export function parse(s) {\n'
                            '  return s.split(",");\n'
                            '}\n'
                            '\n'
                            'export function parseLine(s) {\n'
                            '  return parse(s.trim());\n'
                            '}\n'},
  'worktree': {'src/load.js': 'import { parse } from "./parse.js";\n'
                              '\n'
                              'export const load = (s) => parse(s).length;\n'},
  'expect': [{'missing': 'src/load.js', 'importer': 'src/load.js', 'line': 1}]},
 {'id': 'r3-ts-moved-file-test-left-behind',
  'category': 'js-rename',
  'label': 'omission',
  'head': {'src/geometry.ts': 'export const area = (w: number, h: number) => w * h;\n',
           'src/room.ts': 'import { area } from "./geometry";\n\nexport const room = area(3, 4);\n',
           'test/geometry.test.ts': 'import { expect, it } from "vitest";\n'
                                    '\n'
                                    'import { area } from "../src/geometry";\n'
                                    '\n'
                                    'it("multiplies", () => expect(area(2, 3)).toBe(6));\n'},
  'moves': [('src/geometry.ts', 'src/math/geometry.ts')],
  'index': {'src/room.ts': 'import { area } from "./math/geometry";\n\nexport const room = area(3, 4);\n'},
  'worktree': {'test/geometry.test.ts': 'import { expect, it } from "vitest";\n'
                                        '\n'
                                        'import { area } from "../src/math/geometry";\n'
                                        '\n'
                                        'it("multiplies", () => expect(area(2, 3)).toBe(6));\n'},
  'expect': [{'missing': 'test/geometry.test.ts', 'importer': 'test/geometry.test.ts', 'line': 3}]},
 {'id': 'r3-ts-deleted-types-still-used',
  'category': 'js-delete',
  'label': 'omission',
  'head': {'src/rows/types.ts': 'export interface Row {\n  id: string;\n}\n',
           'src/rows/sort.ts': 'import type { Row } from "./types";\n'
                               '\n'
                               'export const sort = (rows: Row[]) => [...rows].sort((a, b) => '
                               'a.id.localeCompare(b.id));\n',
           'src/rows/filter.ts': 'import type { Row } from "./types";\n'
                                 '\n'
                                 'export const keep = (rows: Row[], id: string) => rows.filter((r) => r.id '
                                 '=== id);\n'},
  'index': {'src/rows/types.ts': None,
            'src/rows/model.ts': 'export interface Row {\n  id: string;\n  archived: boolean;\n}\n',
            'src/rows/filter.ts': 'import type { Row } from "./model";\n'
                                  '\n'
                                  'export const keep = (rows: Row[], id: string) => rows.filter((r) => r.id '
                                  '=== id);\n'},
  'worktree': {'src/rows/sort.ts': 'import type { Row } from "./model";\n'
                                   '\n'
                                   'export const sort = (rows: Row[]) => [...rows].sort((a, b) => '
                                   'a.id.localeCompare(b.id));\n'},
  'expect': [{'missing': 'src/rows/sort.ts', 'importer': 'src/rows/sort.ts', 'line': 1}]},
 {'id': 'r3-hard-js-package-bin',
  'category': 'hard',
  'label': 'hard',
  'head': {'package.json': '{\n  "name": "tinsel",\n  "version": "1.0.0"\n}\n',
           'lib/wrap.js': 'module.exports = (s) => `*${s}*`;\n'},
  'index': {'package.json': '{\n'
                            '  "name": "tinsel",\n'
                            '  "version": "1.1.0",\n'
                            '  "bin": {\n'
                            '    "tinsel": "./bin/tinsel.js"\n'
                            '  }\n'
                            '}\n'},
  'worktree': {'bin/tinsel.js': '#!/usr/bin/env node\n'
                                'console.log(require("../lib/wrap")(process.argv[2]));\n'},
  'expect': [{'missing': 'bin/tinsel.js', 'importer': 'package.json', 'line': 5}]},
 {'id': 'r3-hard-ts-worker-url',
  'category': 'hard',
  'label': 'hard',
  'head': {'src/hash.ts': 'export const hash = async (b: Blob) => b.size;\n'},
  'index': {'src/hash.ts': 'export function hash(blob: Blob): Promise<string> {\n'
                           '  const worker = new Worker(new URL("./hash.worker.ts", import.meta.url), { '
                           'type: "module" });\n'
                           '  return new Promise((resolve) => {\n'
                           '    worker.onmessage = (event) => resolve(event.data);\n'
                           '    worker.postMessage(blob);\n'
                           '  });\n'
                           '}\n'},
  'worktree': {'src/hash.worker.ts': 'self.onmessage = (event) => '
                                     'self.postMessage(String(event.data.size));\n'},
  'expect': [{'missing': 'src/hash.worker.ts', 'importer': 'src/hash.ts', 'line': 2}]},
 {'id': 'r3-hard-js-method-on-exported-object',
  'category': 'hard',
  'label': 'hard',
  'head': {'src/orders.js': 'export const orders = {\n  list: () => [],\n};\n',
           'src/cart.js': 'import { orders } from "./orders.js";\n'
                          '\n'
                          'export const count = orders.list().length;\n'},
  'index': {'src/cart.js': 'import { orders } from "./orders.js";\n'
                           '\n'
                           'export const count = orders.list().length;\n'
                           'export const receipt = orders.cancel("o-1");\n'},
  'worktree': {'src/orders.js': 'export const orders = {\n'
                                '  list: () => [],\n'
                                '  cancel: (id) => ({ id, cancelled: true }),\n'
                                '};\n'},
  'expect': [{'missing': 'src/orders.js', 'importer': 'src/cart.js', 'line': 4}]},
 {'id': 'r3-hard-js-jest-setup-file',
  'category': 'hard',
  'label': 'hard',
  'head': {'package.json': '{"name": "moss", "scripts": {"test": "jest"}}\n',
           'jest.config.js': 'module.exports = { testEnvironment: "node" };\n'},
  'index': {'jest.config.js': 'module.exports = {\n'
                              '  testEnvironment: "node",\n'
                              '  setupFilesAfterEnv: ["<rootDir>/test/setup.js"],\n'
                              '};\n'},
  'worktree': {'test/setup.js': 'jest.setTimeout(20000);\n'},
  'expect': [{'missing': 'test/setup.js', 'importer': 'jest.config.js', 'line': 3}]},
 {'id': 'r3-tsx-move-component-through-barrel',
  'category': 'js-refactor',
  'label': 'intact',
  'head': {'src/ui/index.ts': 'export { Badge } from "./Badge";\nexport { Card } from "./Card";\n',
           'src/ui/Badge.tsx': 'export const Badge = () => <b />;\n',
           'src/ui/Card.tsx': 'import { Badge } from "./Badge";\n\nexport const Card = () => <Badge />;\n',
           'src/Home.tsx': 'import { Badge, Card } from "./ui";\n'
                           '\n'
                           'export const Home = () => <><Badge /><Card /></>;\n'},
  'moves': [('src/ui/Badge.tsx', 'src/ui/atoms/Badge.tsx')],
  'index': {'src/ui/index.ts': 'export { Badge } from "./atoms/Badge";\nexport { Card } from "./Card";\n',
            'src/ui/Card.tsx': 'import { Badge } from "./atoms/Badge";\n'
                               '\n'
                               'export const Card = () => <Badge />;\n'},
  'worktree': {'src/ui/atoms/Chip.tsx': 'import { Badge } from "./Badge";\n'
                                        '\n'
                                        'export const Chip = () => <Badge />;\n'},
  'expect': []},
 {'id': 'r3-tsx-file-becomes-folder',
  'category': 'js-refactor',
  'label': 'intact',
  'head': {'src/Tabs.tsx': 'export const Tabs = () => <nav />;\nexport default Tabs;\n',
           'src/Settings.tsx': 'import Tabs from "./Tabs";\n\nexport const Settings = () => <Tabs />;\n',
           'src/Help.tsx': 'import { Tabs } from "./Tabs";\n\nexport const Help = () => <Tabs />;\n'},
  'index': {'src/Tabs.tsx': None,
            'src/Tabs/index.ts': 'export { Tabs, Tabs as default } from "./Tabs";\n'
                                 'export type { TabsProps } from "./types";\n',
            'src/Tabs/Tabs.tsx': 'import type { TabsProps } from "./types";\n'
                                 '\n'
                                 'export const Tabs = (_: TabsProps) => <nav />;\n',
            'src/Tabs/types.ts': 'export type TabsProps = { selected?: number };\n'},
  'expect': []},
 {'id': 'r3-js-compat-reexport-at-old-path',
  'category': 'js-compat',
  'label': 'intact',
  'head': {'src/client.js': 'export default class Client {}\nexport const VERSION = 2;\n',
           'src/main.js': 'import Client, { VERSION } from "./client.js";\n'
                          '\n'
                          'export const app = [new Client(), VERSION];\n'},
  'moves': [('src/client.js', 'src/net/client.js')],
  'index': {'src/client.js': '// Moved to ./net/client.js. Remove in v3.\n'
                             'export * from "./net/client.js";\n'
                             'export { default } from "./net/client.js";\n'},
  'worktree': {'src/main.js': 'import Client, { VERSION } from "./net/client.js";\n'
                              '\n'
                              'export const app = [new Client(), VERSION];\n'},
  'expect': []},
 {'id': 'r3-ts-split-module',
  'category': 'js-refactor',
  'label': 'intact',
  'head': {'src/time.ts': 'export const ms = (s: number) => s * 1000;\n'
                          'export type Zone = "utc" | "local";\n'
                          'export const zoneOf = (z: Zone) => z;\n',
           'src/clock.ts': 'import { ms, zoneOf, type Zone } from "./time";\n'
                           '\n'
                           'export const tick = (z: Zone) => [ms(1), zoneOf(z)];\n'},
  'index': {'src/time.ts': None,
            'src/duration.ts': 'export const ms = (s: number) => s * 1000;\n',
            'src/zone.ts': 'export type Zone = "utc" | "local";\nexport const zoneOf = (z: Zone) => z;\n',
            'src/clock.ts': 'import { ms } from "./duration";\n'
                            'import { zoneOf, type Zone } from "./zone";\n'
                            '\n'
                            'export const tick = (z: Zone) => [ms(1), zoneOf(z)];\n'},
  'expect': []},
 {'id': 'r3-ts-barrel-deleted-direct-imports',
  'category': 'js-refactor',
  'label': 'intact',
  'head': {'src/math/index.ts': 'export * from "./add";\nexport * from "./mul";\n',
           'src/math/add.ts': 'export const add = (a: number, b: number) => a + b;\n',
           'src/math/mul.ts': 'export const mul = (a: number, b: number) => a * b;\n',
           'src/calc.ts': 'import { add, mul } from "./math";\n\nexport const calc = add(1, mul(2, 3));\n'},
  'index': {'src/math/index.ts': None,
            'src/calc.ts': 'import { add } from "./math/add";\n'
                           'import { mul } from "./math/mul";\n'
                           '\n'
                           'export const calc = add(1, mul(2, 3));\n'},
  'worktree': {'src/math/sub.ts': 'export const sub = (a: number, b: number) => a - b;\n'},
  'expect': []},
 {'id': 'r3-js-codemod-regex-and-templates',
  'category': 'comments-strings',
  'label': 'intact',
  'head': {'package.json': '{"name": "uplift", "type": "module"}\n',
           'tools/codemod.js': 'export const run = (s) => s;\n'},
  'index': {'tools/codemod.js': 'const OLD = /import\\s+(\\w+)\\s+from\\s+["\']\\.\\/legacy["\'];?/g;\n'
                                'const REQUIRE = /require\\(["\']\\.\\/legacy["\']\\)/;\n'
                                '\n'
                                'const header = (name) => `import { ${name} } from "./modern.js";\n'
                                'export * from "./legacy.js";\n'
                                '`;\n'
                                '\n'
                                'export function run(source) {\n'
                                '  if (REQUIRE.test(source)) {\n'
                                '    return source.replace(REQUIRE, \'require("./modern.js")\');\n'
                                '  }\n'
                                '  return source.replace(OLD, (_, name) => header(name));\n'
                                '}\n'},
  'worktree': {'tools/legacy.js': 'export default 1;\n', 'tools/modern.js': 'export const thing = 2;\n'},
  'expect': []},
 {'id': 'r3-tsx-help-text-in-jsx',
  'category': 'comments-strings',
  'label': 'intact',
  'head': {'src/Onboarding.tsx': 'export const Onboarding = () => <p>Soon</p>;\n'},
  'index': {'src/Onboarding.tsx': 'export const Onboarding = ({ name }: { name: string }) => (\n'
                                  '  <ol>\n'
                                  "    <li>Hi {name}, let's get you set up</li>\n"
                                  '    <li>\n'
                                  '      Then write\n'
                                  '      import theme from "./theme";\n'
                                  '      export default theme;\n'
                                  '    </li>\n'
                                  '    <li title=\'import "./theme.css"\'>Import the styles &amp; you\'re '
                                  'done</li>\n'
                                  '  </ol>\n'
                                  ');\n'},
  'worktree': {'src/theme.ts': 'export default { ink: "#222" };\n',
               'src/theme.css': ':root { color: #222; }\n'},
  'expect': []},
 {'id': 'r3-js-commented-out-code-after-delete',
  'category': 'comments-strings',
  'label': 'intact',
  'head': {'src/analytics.js': 'export const hit = () => 1;\n',
           'src/shell.js': 'import { hit } from "./analytics.js";\n\nexport const start = () => hit();\n'},
  'index': {'src/analytics.js': None,
            'src/shell.js': '// import { hit } from "./analytics.js";\n'
                            '/*\n'
                            'import { consent } from "./consent.js";\n'
                            'export { hit } from "./analytics.js";\n'
                            '*/\n'
                            'export const start = () => "http://localhost//"; // was: '
                            'import("./analytics.js")\n'},
  'worktree': {'src/consent.js': 'export const consent = () => false;\n'},
  'expect': []},
 {'id': 'r3-md-guide-with-code-fences',
  'category': 'comments-strings',
  'label': 'intact',
  'head': {'docs/index.md': '# Docs\n', 'src/index.js': 'export const mount = (el) => el;\n'},
  'index': {'docs/guide.md': '# Getting started\n'
                             '\n'
                             'Create `setup.js` next to this page:\n'
                             '\n'
                             '```js\n'
                             'import { mount } from "../src/index.js";\n'
                             'import { theme } from "./setup.js";\n'
                             'const extra = require("./extra");\n'
                             'mount(theme);\n'
                             '```\n'
                             '\n'
                             '```python\n'
                             'from setup_helpers import prepare\n'
                             '```\n',
            'docs/index.md': '# Docs\n\n- [Guide](guide.md)\n'},
  'worktree': {'docs/setup.js': 'export const theme = 1;\n',
               'docs/extra.js': 'module.exports = 1;\n',
               'docs/setup_helpers.py': 'def prepare():\n    pass\n'},
  'expect': []},
 {'id': 'r3-ts-installed-debug-vs-src-debug',
  'category': 'installed-lookalike',
  'label': 'intact',
  'head': {'package.json': '{"name": "parrot", "dependencies": {"debug": "^4.3.0"}}\n',
           'tsconfig.json': '{"compilerOptions": {"strict": true, "moduleResolution": "bundler", "module": '
                            '"esnext"}}\n',
           'src/talk.ts': 'export const talk = (s: string) => s;\n'},
  'index': {'src/talk.ts': 'import debug from "debug";\n'
                           '\n'
                           'const log = debug("parrot:talk");\n'
                           '\n'
                           'export const talk = (s: string) => {\n'
                           '  log("saying %s", s);\n'
                           '  return s;\n'
                           '};\n'},
  'worktree': {'src/debug.ts': 'export default (ns: string) => console.log.bind(console, ns);\n',
               'debug.js': 'console.log(process.versions);\n'},
  'expect': []},
 {'id': 'r3-js-node-builtins-vs-local-files',
  'category': 'installed-lookalike',
  'label': 'intact',
  'head': {'package.json': '{"name": "burrow"}\n', 'src/find.js': 'module.exports = () => null;\n'},
  'index': {'src/find.js': 'const fs = require("fs");\n'
                           'const { join } = require("path");\n'
                           'const { promisify } = require("util");\n'
                           '\n'
                           'module.exports = (dir) => promisify(fs.stat)(join(dir, "burrow.json"));\n'},
  'worktree': {'src/path.js': 'module.exports.join = (...p) => p.join("/");\n',
               'src/util.js': 'module.exports = {};\n'},
  'expect': []},
 {'id': 'r3-cjs-optional-native-addon',
  'category': 'js-optional',
  'label': 'intact',
  'head': {'package.json': '{"name": "pelt"}\n', 'lib/sum.js': 'module.exports = (a) => a.length;\n'},
  'index': {'lib/sum.js': '"use strict";\n'
                          '\n'
                          'let native = null;\n'
                          'try {\n'
                          '  native = require("./native.js");\n'
                          '} catch (err) {\n'
                          '  if (err.code !== "MODULE_NOT_FOUND") throw err;\n'
                          '}\n'
                          '\n'
                          'const slow = (a) => a.reduce((x, y) => x + y, 0);\n'
                          '\n'
                          'module.exports = native ? native.sum : slow;\n'},
  'worktree': {'lib/native.js': 'module.exports = { sum: (a) => a.reduce((x, y) => x + y, 0) };\n'},
  'expect': []},
 {'id': 'r3-cjs-ignored-local-config',
  'category': 'ignored',
  'label': 'intact',
  'head': {'.gitignore': 'config.local.cjs\nnode_modules/\n',
           'package.json': '{"name": "sluice"}\n',
           'config.cjs': 'module.exports = { port: 80 };\n'},
  'index': {'config.cjs': 'const { existsSync } = require("fs");\n'
                          'const { join } = require("path");\n'
                          '\n'
                          'const defaults = { port: 80, log: "info" };\n'
                          'const local = join(__dirname, "config.local.cjs");\n'
                          '\n'
                          'module.exports = existsSync(local)\n'
                          '  ? { ...defaults, ...require("./config.local.cjs") }\n'
                          '  : defaults;\n'},
  'worktree': {'config.local.cjs': 'module.exports = { port: 8080 };\n'},
  'expect': []},
 {'id': 'r3-cjs-compiled-getters',
  'category': 'js-lazy',
  'label': 'intact',
  'head': {'lib/lexer.js': 'exports.Lexer = class Lexer {};\n',
           'lib/parser.js': 'exports.Parser = class Parser {};\n',
           'lib/index.js': 'exports.Lexer = require("./lexer").Lexer;\n',
           'bin/run.js': 'module.exports = 0;\n'},
  'index': {'lib/index.js': '"use strict";\n'
                            'var __createBinding = function (o, m, k) {\n'
                            '  Object.defineProperty(o, k, { enumerable: true, get: function () { return '
                            'm[k]; } });\n'
                            '};\n'
                            'var __exportStar = function (m, exports) {\n'
                            '  for (var p in m) if (p !== "default" && '
                            '!Object.prototype.hasOwnProperty.call(exports, p)) __createBinding(exports, m, '
                            'p);\n'
                            '};\n'
                            'Object.defineProperty(exports, "__esModule", { value: true });\n'
                            '__exportStar(require("./lexer"), exports);\n'
                            'Object.defineProperty(exports, "Parser", { enumerable: true, get: function () { '
                            'return require("./parser").Parser; } });\n',
            'bin/run.js': 'const { Lexer, Parser } = require("../lib");\n'
                          '\n'
                          'module.exports = [new Lexer(), new Parser()];\n'},
  'worktree': {'lib/printer.js': 'exports.Printer = class Printer {};\n'},
  'expect': []},
 {'id': 'r3-cjs-proxy-exports',
  'category': 'js-lazy',
  'label': 'intact',
  'head': {'i18n/messages.js': 'module.exports = {};\n'},
  'index': {'i18n/messages.js': 'const table = { greeting: "hello" };\n'
                                '\n'
                                'module.exports = new Proxy(table, {\n'
                                '  get: (target, key) => target[key] ?? `[${String(key)}]`,\n'
                                '});\n',
            'i18n/banner.js': 'const { greeting, farewell } = require("./messages");\n'
                              '\n'
                              'module.exports = `${greeting.toUpperCase()} / ${farewell.toUpperCase()}`;\n'},
  'worktree': {'i18n/farewell.js': 'module.exports = "bye";\n'},
  'expect': []},
 {'id': 'r3-js-destructured-slice-exports',
  'category': 'js-definitions',
  'label': 'intact',
  'head': {'src/slice.js': 'export const createSlice = (o) => ({ reducer: (s) => s, actions: o.reducers '
                           '});\n',
           'src/todos.js': 'export {};\n'},
  'index': {'src/todos.js': 'import { createSlice } from "./slice.js";\n'
                            '\n'
                            'const slice = createSlice({\n'
                            '  name: "todos",\n'
                            '  reducers: { added: (s, t) => [...s, t], removed: (s, t) => s.filter((x) => x '
                            '!== t), cleared: () => [] },\n'
                            '});\n'
                            '\n'
                            'export const { added, removed: todoRemoved, cleared = () => null, ...rest } = '
                            'slice.actions;\n'
                            'export const [first, , third = 3] = [1, 2];\n'
                            'export { slice as default };\n',
            'src/store.js': 'import todos, { added, cleared, first, rest, third, todoRemoved } from '
                            '"./todos.js";\n'
                            '\n'
                            'export const store = [todos.reducer, added([], first), cleared([]), '
                            'todoRemoved([1], third), rest];\n'},
  'worktree': {'src/filters.js': 'import { added } from "./todos.js";\n\nexport const visible = added;\n'},
  'expect': []},
 {'id': 'r3-ts-overloads-merging-const-enum',
  'category': 'js-definitions',
  'label': 'intact',
  'head': {'src/box.ts': 'export {};\n'},
  'index': {'src/box.ts': 'export function wrap(value: string): Box<string>;\n'
                          'export function wrap(value: number): Box<number>;\n'
                          'export function wrap(value: string | number): Box<string | number> {\n'
                          '  return { value };\n'
                          '}\n'
                          '\n'
                          'export interface Box<T> {\n'
                          '  value: T;\n'
                          '}\n'
                          'export namespace Box {\n'
                          '  export const empty: Box<null> = { value: null };\n'
                          '}\n'
                          '\n'
                          'export const enum Side { Left, Right }\n'
                          'export declare const BUILD_ID: string;\n'
                          'export abstract class Shelf<T extends Box<unknown>> {\n'
                          '  abstract put(box: T, side: Side): void;\n'
                          '}\n'
                          'export async function* stream(): AsyncGenerator<Box<number>> {\n'
                          '  yield wrap(1);\n'
                          '}\n',
            'src/shelf.ts': 'import { BUILD_ID, Box, Shelf, Side, stream, wrap } from "./box";\n'
                            '\n'
                            'export class Pile extends Shelf<Box<string>> {\n'
                            '  items = [wrap("a"), Box.empty.value, BUILD_ID];\n'
                            '  put(box: Box<string>, side: Side = Side.Left) {\n'
                            '    this.items.push(box.value, String(side));\n'
                            '  }\n'
                            '  async fill() {\n'
                            '    for await (const box of stream()) this.items.push(String(box.value));\n'
                            '  }\n'
                            '}\n'},
  'worktree': {'src/boxes.ts': 'import { wrap } from "./box";\n\nexport const boxes = [wrap(1), wrap(2)];\n'},
  'expect': []},
 {'id': 'r3-ts-ambient-virtual-module',
  'category': 'type-only',
  'label': 'intact',
  'head': {'src/env.d.ts': 'declare module "virtual:site-config" {\n'
                           '  export const title: string;\n'
                           '}\n'
                           'declare module "*.glsl" {\n'
                           '  const source: string;\n'
                           '  export default source;\n'
                           '}\n',
           'shaders/wave.glsl': 'void main() {}\n',
           'src/head.ts': 'export {};\n'},
  'index': {'src/head.ts': 'import { title } from "virtual:site-config";\n'
                           'import wave from "../shaders/wave.glsl";\n'
                           'import type { Theme } from "./theme-types";\n'
                           '\n'
                           'export const head = (t: Theme) => `${title} ${t.name} ${wave.length}`;\n',
            'src/theme-types.d.ts': 'export interface Theme {\n  name: string;\n}\n'},
  'worktree': {'src/site-config.ts': 'export const title = "Draft";\n'},
  'expect': []},
 {'id': 'r3-js-babel-fixture-missing-import',
  'category': 'fixtures',
  'label': 'intact',
  'head': {'package.json': '{"name": "babel-plugin-hoist"}\n',
           'src/index.js': 'module.exports = () => ({ visitor: {} });\n'},
  'index': {'test/__fixtures__/hoists-imports/input.js': 'import a from "./a";\n'
                                                         'import { b } from "./b";\n'
                                                         '\n'
                                                         'console.log(a, b);\n',
            'test/__fixtures__/hoists-imports/output.js': 'var _a = require("./a");\n'
                                                          'var _b = require("./b");\n'
                                                          '\n'
                                                          'console.log(_a.default, _b.b);\n',
            'test/index.test.js': 'const plugin = require("../src");\n'
                                  '\n'
                                  'test("has a visitor", () => {\n'
                                  '  expect(plugin().visitor).toBeDefined();\n'
                                  '});\n'},
  'expect': []},
 {'id': 'r3-js-vendored-browserify-bundle',
  'category': 'vendored',
  'label': 'intact',
  'head': {'web/app.js': 'module.exports = null;\n'},
  'index': {'web/vendor/emitter.js': '/*! pico-emitter v1.2.0 */\n'
                                     '(function(f){module.exports=f()})(function(){return (function(m){var '
                                     'c={};function r(n){if(c[n])return c[n].exports;var '
                                     'x=c[n]={exports:{}};m[n][0].call(x.exports,function(q){return '
                                     'r(m[n][1][q])},x,x.exports);return x.exports}return '
                                     'r(1)})({1:[function(require,module,exports){var '
                                     'u=require("./utils");var '
                                     's=require("./store");module.exports=function(){return '
                                     'u.bind(s())}},{"./utils":2,"./store":3}],2:[function(require,module,exports){exports.bind=function(o){return '
                                     'o}},{}],3:[function(require,module,exports){module.exports=function(){return{on:1}}},{}]})});\n',
            'web/app.js': 'const emitter = require("./vendor/emitter");\n\nmodule.exports = emitter();\n'},
  'worktree': {'web/vendor/utils.js': 'exports.bind = null;\n'},
  'expect': []},
 {'id': 'r3-ts-compiled-js-beside-source',
  'category': 'generated',
  'label': 'intact',
  'head': {'package.json': '{"name": "quarry", "type": "module"}\n',
           'tsconfig.json': '{"compilerOptions": {"module": "NodeNext", "moduleResolution": "NodeNext"}}\n',
           'src/db.ts': 'export const open = (path: string) => ({ path });\n',
           'src/index.ts': 'export {};\n'},
  'index': {'src/index.ts': 'import { open } from "./db.js";\n\nexport const db = open("quarry.sqlite");\n'},
  'worktree': {'src/db.js': 'export const open = (path) => ({ path });\n',
               'src/index.js': 'import { open } from "./db.js";\n'
                               '\n'
                               'export const db = open("quarry.sqlite");\n'},
  'expect': []},
 {'id': 'r3-ts-wip-rename-both-sides-unstaged',
  'category': 'unrelated-wip',
  'label': 'intact',
  'head': {'src/cartStore.ts': 'export const useCart = () => [];\n',
           'src/Cart.tsx': 'import { useCart } from "./cartStore";\n'
                           '\n'
                           'export const Cart = () => <p>{useCart().length}</p>;\n'},
  'index': {'src/Cart.tsx': 'import { useCart } from "./cartStore";\n'
                            '\n'
                            'export const Cart = () => <p className="cart">{useCart().length}</p>;\n'},
  'worktree': {'src/cartStore.ts': 'export const useBasket = () => [];\n',
               'src/Cart.tsx': 'import { useBasket } from "./cartStore";\n'
                               '\n'
                               'export const Cart = () => <p className="cart">{useBasket().length}</p>;\n'},
  'expect': []},
 {'id': 'r3-ts-same-name-in-other-package',
  'category': 'js-monorepo',
  'label': 'intact',
  'head': {'packages/mail/package.json': '{"name": "@finch/mail"}\n',
           'packages/mail/src/helpers.ts': 'export const subject = (s: string) => s.trim();\n',
           'packages/sms/package.json': '{"name": "@finch/sms"}\n',
           'packages/sms/src/index.ts': 'export const sms = 1;\n'},
  'index': {'packages/mail/src/index.ts': 'import { subject } from "./helpers";\n'
                                          '\n'
                                          'export const mail = (s: string) => ({ subject: subject(s) });\n'},
  'worktree': {'packages/sms/src/helpers.ts': 'export const subject = () => "";\n'
                                              'export const trim = (s: string) => s.slice(0, 160);\n',
               'packages/mail/src/helpers.test.ts': 'import { subject } from "./helpers";\n'
                                                    '\n'
                                                    'subject(" x ");\n'},
  'expect': []},
 {'id': 'r3-ts-extends-npm-base-alias-intact',
  'category': 'ts-config',
  'label': 'intact',
  'head': {'tsconfig.json': '{\n'
                            '  "extends": "@tsconfig/node20/tsconfig.json",\n'
                            '  "compilerOptions": {\n'
                            '    "paths": { "$lib": ["./src/lib/index.ts"], "$lib/*": ["./src/lib/*"] }\n'
                            '  }\n'
                            '}\n',
           'src/lib/index.ts': 'export { clamp } from "./clamp";\n',
           'src/lib/clamp.ts': 'export const clamp = (n: number) => Math.min(1, n);\n'},
  'index': {'src/knob.ts': 'import { clamp } from "$lib";\n'
                           'import { clamp as raw } from "$lib/clamp";\n'
                           '\n'
                           'export const knob = clamp(raw(3));\n'},
  'worktree': {'lib/clamp.ts': 'export const clamp = (n: number) => n;\n'},
  'expect': []},
 {'id': 'r3-ts-large-commit-complete',
  'category': 'large-commit',
  'label': 'intact',
  'head': {'package.json': '{"name": "switchboard"}\n'},
  'index': {'src/handlers/types.ts': 'export type Handler = (body: string) => Promise<number>;\n',
            'src/handlers/created.ts': 'import { logEvent } from "../log";\n'
                                       'import type { Handler } from "./types";\n'
                                       '\n'
                                       'export const onCreated: Handler = async (body) => '
                                       'logEvent("created", body);\n',
            'src/handlers/updated.ts': 'import { logEvent } from "../log";\n'
                                       'import type { Handler } from "./types";\n'
                                       '\n'
                                       'export const onUpdated: Handler = async (body) => '
                                       'logEvent("updated", body);\n',
            'src/handlers/deleted.ts': 'import { logEvent } from "../log";\n'
                                       'import type { Handler } from "./types";\n'
                                       '\n'
                                       'export const onDeleted: Handler = async (body) => '
                                       'logEvent("deleted", body);\n',
            'src/handlers/archived.ts': 'import { logEvent } from "../log";\n'
                                        'import type { Handler } from "./types";\n'
                                        '\n'
                                        'export const onArchived: Handler = async (body) => '
                                        'logEvent("archived", body);\n',
            'src/handlers/restored.ts': 'import { logEvent } from "../log";\n'
                                        'import type { Handler } from "./types";\n'
                                        '\n'
                                        'export const onRestored: Handler = async (body) => '
                                        'logEvent("restored", body);\n',
            'src/handlers/shared.ts': 'import { logEvent } from "../log";\n'
                                      'import type { Handler } from "./types";\n'
                                      '\n'
                                      'export const onShared: Handler = async (body) => logEvent("shared", '
                                      'body);\n',
            'src/handlers/starred.ts': 'import { logEvent } from "../log";\n'
                                       'import type { Handler } from "./types";\n'
                                       '\n'
                                       'export const onStarred: Handler = async (body) => '
                                       'logEvent("starred", body);\n',
            'src/handlers/tagged.ts': 'import { logEvent } from "../log";\n'
                                      'import type { Handler } from "./types";\n'
                                      '\n'
                                      'export const onTagged: Handler = async (body) => logEvent("tagged", '
                                      'body);\n',
            'src/handlers/moved.ts': 'import { logEvent } from "../log";\n'
                                     'import type { Handler } from "./types";\n'
                                     '\n'
                                     'export const onMoved: Handler = async (body) => logEvent("moved", '
                                     'body);\n',
            'src/handlers/copied.ts': 'import { logEvent } from "../log";\n'
                                      'import type { Handler } from "./types";\n'
                                      '\n'
                                      'export const onCopied: Handler = async (body) => logEvent("copied", '
                                      'body);\n',
            'src/handlers/locked.ts': 'import { logEvent } from "../log";\n'
                                      'import type { Handler } from "./types";\n'
                                      '\n'
                                      'export const onLocked: Handler = async (body) => logEvent("locked", '
                                      'body);\n',
            'src/handlers/unlocked.ts': 'import { logEvent } from "../log";\n'
                                        'import type { Handler } from "./types";\n'
                                        '\n'
                                        'export const onUnlocked: Handler = async (body) => '
                                        'logEvent("unlocked", body);\n',
            'src/handlers/exported.ts': 'import { logEvent } from "../log";\n'
                                        'import type { Handler } from "./types";\n'
                                        '\n'
                                        'export const onExported: Handler = async (body) => '
                                        'logEvent("exported", body);\n',
            'src/handlers/imported.ts': 'import { logEvent } from "../log";\n'
                                        'import type { Handler } from "./types";\n'
                                        '\n'
                                        'export const onImported: Handler = async (body) => '
                                        'logEvent("imported", body);\n',
            'src/handlers/printed.ts': 'import { logEvent } from "../log";\n'
                                       'import type { Handler } from "./types";\n'
                                       '\n'
                                       'export const onPrinted: Handler = async (body) => '
                                       'logEvent("printed", body);\n',
            'src/handlers/viewed.ts': 'import { logEvent } from "../log";\n'
                                      'import type { Handler } from "./types";\n'
                                      '\n'
                                      'export const onViewed: Handler = async (body) => logEvent("viewed", '
                                      'body);\n',
            'src/log.ts': 'export const logEvent = (name: string, body: string) => '
                          '`${name}:${body}`.length;\n',
            'src/handlers/index.ts': 'export * from "./created";\n'
                                     'export * from "./updated";\n'
                                     'export * from "./deleted";\n'
                                     'export * from "./archived";\n'
                                     'export * from "./restored";\n'
                                     'export * from "./shared";\n'
                                     'export * from "./starred";\n'
                                     'export * from "./tagged";\n'
                                     'export * from "./moved";\n'
                                     'export * from "./copied";\n'
                                     'export * from "./locked";\n'
                                     'export * from "./unlocked";\n'
                                     'export * from "./exported";\n'
                                     'export * from "./imported";\n'
                                     'export * from "./printed";\n'
                                     'export * from "./viewed";\n'
                                     'export type { Handler } from "./types";\n',
            'src/dispatch.ts': 'import {\n'
                               '  onCreated,\n'
                               '  onUpdated,\n'
                               '  onDeleted,\n'
                               '  onArchived,\n'
                               '  onRestored,\n'
                               '  onShared,\n'
                               '  onStarred,\n'
                               '  onTagged,\n'
                               '  onMoved,\n'
                               '  onCopied,\n'
                               '  onLocked,\n'
                               '  onUnlocked,\n'
                               '  onExported,\n'
                               '  onImported,\n'
                               '  onPrinted,\n'
                               '  onViewed,\n'
                               '  type Handler,\n'
                               '} from "./handlers";\n'
                               '\n'
                               'export const table: Record<string, Handler> = {\n'
                               '  created: onCreated,\n'
                               '  updated: onUpdated,\n'
                               '  deleted: onDeleted,\n'
                               '  archived: onArchived,\n'
                               '  restored: onRestored,\n'
                               '  shared: onShared,\n'
                               '  starred: onStarred,\n'
                               '  tagged: onTagged,\n'
                               '  moved: onMoved,\n'
                               '  copied: onCopied,\n'
                               '  locked: onLocked,\n'
                               '  unlocked: onUnlocked,\n'
                               '  exported: onExported,\n'
                               '  imported: onImported,\n'
                               '  printed: onPrinted,\n'
                               '  viewed: onViewed,\n'
                               '};\n'},
  'worktree': {'src/handlers/merged.ts': 'import type { Handler } from "./types";\n'
                                         '\n'
                                         'export const onMerged: Handler = async () => 0;\n'},
  'expect': []}]
