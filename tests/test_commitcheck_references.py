"""References that are not plain imports: paths, strings, members and manifests."""
import json
import unittest

from test_commitcheck import CommitCheckTests

DJANGO = {"shop/__init__.py": "", "shop/sessions.py": "class SessionMiddleware:\n    pass\n"}
CLIENT = "class Client:\n    def fetch(self, url):\n        return url\n"
CLIENT_PAGES = CLIENT + "\n    def pages(self, url):\n        return [url]\n"


class ReferenceTests(CommitCheckTests):
    def case(self, head, stage, work, *expected, fix=None):
        """Check the warnings, then that staging the named files clears them, unless the commit broke them."""
        self.commit({"README": "x\n", **head})
        removed = [path for path, text in stage.items() if text is None]
        if removed:
            self.git("rm", "-q", "--cached", "--", *removed)
            for path in removed:
                (self.root / path).unlink()
        self.stage({path: text for path, text in stage.items() if text is not None} or {"README": "y\n"})
        self.write(work)
        self.assertEqual(self.warnings(), list(expected))
        present = fix or [row[0] for row in expected if row[1] != "broken" and (self.root / row[0]).exists()]
        if present:
            self.git("add", "-f", "--", *present)
            self.assertEqual(self.warnings(), [])


class PythonPathTests(ReferenceTests):
    def test_folder_added_to_sys_path(self):
        self.case({}, {"bin/tool.py": "import os\nimport sys\n\nsys.path.insert(0, os.path.join("
                                      "os.path.dirname(__file__), '..', 'vendor', 'py'))\nimport tinyfmt\n"},
                  {"vendor/py/tinyfmt.py": "x = 1\n"},
                  ("vendor/py/tinyfmt.py", "untracked", "bin/tool.py", 5))

    def test_folder_added_by_conftest(self):
        self.case({"tests/conftest.py": "import sys\nfrom pathlib import Path\n\nROOT = Path(__file__).resolve()"
                                        ".parents[1]\nsys.path.append(str(ROOT / 'services' / 'api'))\n"},
                  {"tests/test_billing.py": "from billing import charge\n"},
                  {"services/api/billing.py": "def charge():\n    return 1\n"},
                  ("services/api/billing.py", "untracked", "tests/test_billing.py", 1))

    def test_committed_module_in_an_added_folder(self):
        self.case({"helpers.py": "x = 1\n", "kit/helpers.py": "x = 1\n",
                   "run.py": "import sys\nimport os\nsys.path.insert(0, os.path.dirname(os.path.abspath(__file__)) + "
                             "'/kit')\nimport helpers\n"},
                  {"helpers.py": None}, {})

    def test_folder_that_a_configuration_adds(self):
        total, rates = "from rates import total\n", {"app/rates.py": "def total():\n    return 1\n"}
        for name, text in (("pytest.ini", "[pytest]\npythonpath = app\n"), ("setup.cfg", "[tool:pytest]\npythonpath =\n    lib\n    app\n"),
                           ("pyproject.toml", '[tool.pytest.ini_options]\npythonpath = ["app"]\n'),
                           ("pyproject.toml", '[tool.setuptools.packages.find]\nwhere = ["app"]\n'),
                           ("setup.cfg", "[options.packages.find]\nwhere = app\n"),
                           ("pyproject.toml", '[tool.poetry]\npackages = [{ include = "rates.py", from = "app" }]\n')):
            with self.subTest(name=name, text=text):
                self.setUp()
                self.case({name: text}, {"tests/test_rates.py": total}, rates, ("app/rates.py", "untracked", "tests/test_rates.py", 1))
                self.setUp()
                self.case({"rates.py": rates["app/rates.py"], "tests/test_rates.py": total}, {"rates.py": None, **rates, name: text}, {})
        self.setUp()
        self.case({"pytest.ini": "[pytest]\n# pythonpath = app\n[other]\npythonpath = app\n"}, {"tests/test_rates.py": total}, rates)

    def test_submodule_on_the_search_path(self):
        source = ("import sys\nfrom pathlib import Path\n\nsys.path.append(str(Path(__file__).parent / 'kit'))\n"
                  "from %s import draw\n")
        for module, files, expected in (
                ("helpers", {"kit/models.py": "x = 1\n"}, [("helpers.py", "untracked", "detect.py", 5)]),
                ("models", {"kit/models.py": "x = 1\n"}, []), ("helpers", {}, [])):
            with self.subTest(module=module, files=files):
                self.setUp()
                self.commit({"README": "x\n"})
                self.git("update-index", "--add", "--cacheinfo", "160000," + "1" * 40 + ",kit")
                self.write({**files, "helpers.py": "def draw():\n    pass\n"})
                self.stage({"detect.py": source % module})
                self.assertEqual(self.warnings(), expected)

    def test_project_that_requires_its_own_extras(self):
        text = '[project]\nname = "shop"\n\n[project.optional-dependencies]\ntest = ["pytest"]\ndev = ["shop[test]"]\n'
        self.case({"src/shop/__init__.py": "", "pyproject.toml": text}, {"src/shop/cart.py": "from shop.totals import total\n"},
                  {"src/shop/totals.py": "total = 1\n"}, ("src/shop/totals.py", "untracked", "src/shop/cart.py", 1))

    def test_names_in_a_literal_list(self):
        plugins = {"loader/__init__.py": "", "loader/plugins/__init__.py": "", "loader/plugins/csv.py": "x = 1\n"}
        for source, line in (
                ("from importlib import import_module\n\nENABLED = ('csv', 'yaml')\n\n\ndef load():\n"
                 "    return [import_module(f'loader.plugins.{name}') for name in ENABLED]\n", 7),
                ("import importlib\n\nfor name in ['csv', 'yaml']:\n"
                 "    importlib.import_module('loader.plugins.' + name)\n", 4),
                ("import importlib\n\nREADERS = {'c': 'loader.plugins.csv', 'y': 'loader.plugins.yaml'}\n\n\n"
                 "def reader(kind):\n    return importlib.import_module(READERS[kind])\n", 7)):
            with self.subTest(line=line):
                self.setUp()
                self.case(plugins, {"loader/registry.py": source}, {"loader/plugins/yaml.py": "x = 1\n"},
                          ("loader/plugins/yaml.py", "untracked", "loader/registry.py", line))

    def test_module_run_by_another_process(self):
        self.case({"jobs/__init__.py": ""},
                  {"start.py": "import subprocess\nimport sys\n\nsubprocess.Popen([sys.executable, '-m', "
                               "'jobs.worker', '--once'])\n"},
                  {"jobs/worker.py": "print(1)\n"}, ("jobs/worker.py", "untracked", "start.py", 4))

    def test_script_run_by_another_process(self):
        self.case({}, {"deploy.py": "import subprocess\nimport sys\n\n\ndef deploy():\n    subprocess.run("
                                    "[sys.executable, 'ops/migrate.py', '--yes'], check=True)\n"},
                  {"ops/migrate.py": "print(1)\n"}, ("ops/migrate.py", "untracked", "deploy.py", 6))

    def test_namespace_package_split_across_projects(self):
        self.case({"core/pyproject.toml": "[project]\nname = 'tern-core'\n", "core/src/tern/core/__init__.py": "",
                   "core/src/tern/core/keys.py": "KEY = 1\n",
                   "web/pyproject.toml": "[project]\nname = 'tern-web'\n", "web/src/tern/web/__init__.py": ""},
                  {"web/src/tern/web/cookies.py": "from tern.core.keys import KEY\nfrom tern.core.signing import sign\n"},
                  {"core/src/tern/core/signing.py": "def sign():\n    return 1\n"},
                  ("core/src/tern/core/signing.py", "untracked", "web/src/tern/web/cookies.py", 2))


class DataFileTests(ReferenceTests):
    def test_file_read_beside_a_module(self):
        for source, line in (
                ("from pathlib import Path\n\nSCHEMA = Path(__file__).with_name('schema.sql').read_text()\n", 3),
                ("import os\n\nHERE = os.path.dirname(os.path.abspath(__file__))\n\n\ndef schema():\n"
                 "    with open(os.path.join(HERE, 'schema.sql')) as stream:\n        return stream.read()\n", 7),
                ("from pathlib import Path\n\nSCHEMA = Path(__file__).parent / 'schema.sql'\n\n\ndef schema():\n"
                 "    return SCHEMA.read_text(encoding='utf-8')\n", 7),
                ("from importlib import resources\n\n\ndef schema():\n"
                 "    return resources.files('stock').joinpath('schema.sql').read_text()\n", 5)):
            with self.subTest(source=source):
                self.setUp()
                self.case({"stock/__init__.py": ""}, {"stock/db.py": source},
                          {"stock/schema.sql": "create table t (a);\n"},
                          ("stock/schema.sql", "untracked", "stock/db.py", line))

    def test_deleted_file_that_an_unchanged_module_reads(self):
        self.case({"stock/db.py": "from pathlib import Path\n\nSQL = Path(__file__).with_name('schema.sql')"
                                  ".read_text()\n", "stock/schema.sql": "x\n"},
                  {"stock/schema.sql": None}, {}, ("stock/schema.sql", "broken", "stock/db.py", 3))

    def test_files_the_code_writes_or_tests_for(self):
        start = "import json\nfrom pathlib import Path\n\nCACHE = Path(__file__).parent / 'rates.json'\n\n\n"
        for body in ("def save(x):\n    CACHE.write_text(json.dumps(x))\n\n\ndef load():\n"
                     "    return json.loads(CACHE.read_text())\n",
                     "def load():\n    if not CACHE.exists():\n        return {}\n    return json.loads(CACHE.read_text())\n",
                     "def load():\n    try:\n        return json.loads(CACHE.read_text())\n"
                     "    except FileNotFoundError:\n        return {}\n",
                     "def save(x):\n    with open(CACHE, 'w') as stream:\n        json.dump(x, stream)\n\n\n"
                     "def load():\n    with open(CACHE) as stream:\n        return json.load(stream)\n"):
            with self.subTest(body=body):
                self.setUp()
                self.case({}, {"rates.py": start + body}, {"rates.json": "{}\n"})

    def test_private_looking_file_is_a_note(self):
        self.case({}, {"mail.py": "import json\nfrom pathlib import Path\n\n"
                                  "KEYS = json.loads((Path(__file__).parent / 'credentials.json').read_text())\n"},
                  {"credentials.json": "{}\n"})
        self.assertEqual(self.notes(), [("credentials.json", "private")])

    def test_data_file_kept_out_of_git_on_purpose(self):
        reader = "from pathlib import Path\n\nRATES = (Path(__file__).parent / 'rates.csv').read_text()\n"
        self.case({".gitignore": "*.csv\n"}, {"rates.py": reader}, {"rates.csv": "a\n"})
        self.assertEqual(self.notes(), [("rates.csv", "ignored")])
        self.setUp()
        self.case({}, {"rates.py": reader}, {"rates.csv": "a" * (6 * 1024 * 1024)})
        self.assertEqual(self.notes(), [("rates.csv", "large")])
        self.setUp()
        self.commit({"rates.py": reader, "rates.csv": "a\n", "README": "x\n"})
        self.git("rm", "-q", "--cached", "rates.csv")
        self.stage({".gitignore": "*.csv\n"})
        self.assertEqual(self.warnings(), [])

    def test_renamed_file_that_an_unchanged_module_reads(self):
        self.commit({"stock/db.py": "from pathlib import Path\n\nSQL = Path(__file__).with_name('schema.sql').read_text()\n",
                     "stock/schema.sql": "create table t (a);\n" * 5})
        self.git("mv", "stock/schema.sql", "stock/tables.sql")
        row, = self.report()["warnings"]
        self.assertEqual((row["path"], row["state"], row["importer"]), ("stock/schema.sql", "broken", "stock/db.py"))
        self.assertIn("renames to 'stock/tables.sql'", row["detail"])

    def test_reader_that_was_already_without_its_file(self):
        reader = "from pathlib import Path\n\nSQL = Path(__file__).with_name('schema.sql').read_text()\n"
        self.case({"db.py": reader}, {"db.py": reader + "\nX = 1\n"}, {"schema.sql": "x\n"})
        self.assertEqual(self.notes(), [("schema.sql", "already-missing")])

    def test_output_that_another_module_writes(self):
        report = {"shop/__init__.py": "", "shop/report.py": "def run(path):\n    path.write_text('a')\n"}
        for use in ("report.run(OUT)", "report.run(['--out', str(OUT)])", "report.run(HERE / 'results')",
                    "subprocess.run(['report', str(OUT)])"):
            with self.subTest(use):
                self.setUp()
                test = ("import subprocess\nfrom pathlib import Path\n\nfrom shop import report\n\n"
                        "HERE = Path(__file__).parent\nOUT = HERE / 'results' / 'out.csv'\n\n\n"
                        f"def test_report():\n    {use}\n    assert OUT.read_text() == 'a'\n")
                self.case(report, {"tests/test_report.py": test}, {"tests/results/out.csv": "a"})
                self.assertEqual(self.notes(), [("tests/results/out.csv", "ambiguous")])

    def test_input_that_is_passed_on_after_it_was_read(self):
        code = ("import json\nfrom pathlib import Path\n\nfrom shop import log\n\nRATES = Path(__file__).with_name('rates.json')\n"
                "print(RATES)\nrates = json.loads(RATES.read_text())\nlog.source(RATES)\n")
        self.case({"shop/__init__.py": "", "shop/log.py": "def source(path):\n    print(path)\n"},
                  {"shop/rates.py": code}, {"shop/rates.json": "{}"},
                  ("shop/rates.json", "untracked", "shop/rates.py", 8))

    def test_path_relative_to_the_working_directory(self):
        self.case({}, {"report.py": "print(open('data.csv').read())\n"}, {"data.csv": "a\n"})


class TemplateTests(ReferenceTests):
    def test_template_rendered_by_name(self):
        for source, line, path in (
                ("from flask import render_template\n\n\ndef bill(order):\n"
                 "    return render_template('bill.html', order=order)\n", 5, "web/templates/bill.html"),
                ("from django.shortcuts import render\n\n\ndef bill(request):\n"
                 "    return render(request, 'web/bill.html', {})\n", 5, "web/templates/web/bill.html"),
                ("from django.views.generic import DetailView\n\n\nclass Bill(DetailView):\n"
                 "    template_name = 'web/bill.html'\n", 5, "web/templates/web/bill.html")):
            with self.subTest(path=path, line=line):
                self.setUp()
                self.case({"web/__init__.py": "", "web/templates/base.html": "x\n"}, {"web/views.py": source},
                          {path: "x\n"}, (path, "untracked", "web/views.py", line))

    def test_template_committed_in_another_folder(self):
        self.case({"site/templates/bill.html": "x\n", "web/__init__.py": ""},
                  {"web/views.py": "from flask import render_template\n\nx = render_template('bill.html')\n"},
                  {"web/drafts/templates/bill.html": "x\n"})

    def test_template_whose_absence_is_handled(self):
        view = ("import jinja2\nfrom flask import render_template\n\n\ndef page():\n    try:\n"
                "        return render_template('bill.html')\n    except jinja2.TemplateNotFound:\n        return ''\n")
        self.case({}, {"web/views.py": view}, {"web/templates/bill.html": "x\n"})
        self.assertEqual(self.notes(), [("web/templates/bill.html", "optional")])

    def test_template_that_several_files_could_be(self):
        view = {"web/views.py": "from flask import render_template\n\nx = render_template('bill.html')\n"}
        self.case({}, view, {"web/templates/bill.html": "x\n", "shop/templates/bill.html": "x\n"})
        self.assertEqual(self.notes(), [("shop/templates/bill.html", "ambiguous")])

    def test_template_of_another_project(self):
        self.case({"api/pyproject.toml": "[project]\nname = 'api'\n"},
                  {"api/views.py": "from flask import render_template\n\nx = render_template('bill.html')\n"},
                  {"site/templates/bill.html": "x\n"})


class DottedNameTests(ReferenceTests):
    def test_class_path_in_settings(self):
        self.case(DJANGO, {"shop/settings.py": "MIDDLEWARE = [\n    'shop.sessions.SessionMiddleware',\n"
                                               "    'shop.audit.AuditMiddleware',\n]\n"},
                  {"shop/audit.py": "class AuditMiddleware:\n    pass\n"},
                  ("shop/audit.py", "untracked", "shop/settings.py", 3))

    def test_settings_and_calls_that_take_a_module(self):
        for source, line in (
                ("INSTALLED_APPS = [\n    'django.contrib.auth',\n    'shop.audit',\n]\n", 3),
                ("from django.urls import include, path\n\nurlpatterns = [path('a/', include('shop.audit'))]\n", 3),
                ("import os\n\nos.environ.setdefault('DJANGO_SETTINGS_MODULE', 'shop.audit')\n", 3),
                ("from unittest import mock\n\n\n@mock.patch('shop.audit.send')\ndef test_send(send):\n    pass\n", 4),
                ("import uvicorn\n\nif __name__ == '__main__':\n    uvicorn.run('shop.audit:app', port=80)\n", 4),
                ("pytest_plugins = ['shop.audit']\n", 1)):
            with self.subTest(source=source):
                self.setUp()
                self.case(DJANGO, {"entry.py": source}, {"shop/audit.py": "x = 1\n"},
                          ("shop/audit.py", "untracked", "entry.py", line))

    def test_package_that_is_started(self):
        for source in ("import subprocess, sys\n\nsubprocess.run([sys.executable, '-m', 'stamps.duty', '31'])\n",
                       "import runpy\n\nrunpy.run_module('stamps.duty')\n"):
            for head in ({"stamps/__init__.py": "", "stamps/duty/__init__.py": ""}, {"stamps/duty/bands.py": ""}):
                with self.subTest(source=source, head=head):
                    self.setUp()
                    self.case(head, {"tests/test_command.py": source}, {"stamps/duty/__main__.py": "print(1)\n"},
                              ("stamps/duty/__main__.py", "untracked", "tests/test_command.py", 3))

    def test_package_that_is_not_started(self):
        head = {"stamps/__init__.py": "", "stamps/duty.py": ""}
        for source in ("import subprocess\n\nsubprocess.run(['python', '-m', 'stamps.duty'])\n",
                       "import importlib\n\nimportlib.import_module('stamps')\n",
                       "import pytest\n\npytest_plugins = ['stamps']\n", "import stamps\n"):
            with self.subTest(source=source):
                self.setUp()
                self.case(head, {"start.py": source}, {"stamps/__main__.py": "x = 1\n", "stamps/duty/__main__.py": "x = 1\n"})

    def test_extensions_of_sphinx(self):
        extensions = "extensions = [\n    'sphinx.ext.autodoc',\n    'ticket_role',\n]\n"
        paths = "import os, sys\n\nsys.path.append(os.path.abspath('_ext'))\n"
        work = {"docs/_ext/ticket_role.py": "def setup(app):\n    pass\n"}
        self.case({}, {"docs/conf.py": paths + extensions}, work,
                  ("docs/_ext/ticket_role.py", "untracked", "docs/conf.py", 6))
        for path, source in (("docs/conf.py", extensions), ("docs/table.py", paths + extensions)):
            with self.subTest(path=path):
                self.setUp()
                self.case({}, {path: source}, work)

    def test_labels_that_look_like_modules(self):
        for source in ("import logging\n\nlog = logging.getLogger('shop.audit')\n",
                       "LOGGING = {'version': 1, 'loggers': {'shop.audit': {'level': 'INFO'}}}\n",
                       "METRICS = ['shop.audit.count', 'shop.audit.failures']\n",
                       "MESSAGES = {'shop.audit': 'Audit log', 'shop.audit.title': 'Audit'}\n",
                       "'''shop.audit'''\nKEY = 'shop.audit:latest'\n"):
            with self.subTest(source=source):
                self.setUp()
                self.case(DJANGO, {"labels.py": source}, {"shop/audit.py": "x = 1\n"})

    def test_string_that_may_name_a_module_is_a_note(self):
        self.case(DJANGO, {"jobs.py": "TASKS = {'nightly': 'shop.audit'}\n"}, {"shop/audit.py": "x = 1\n"})
        self.assertEqual(self.notes(), [("shop/audit.py", "ambiguous")])

    def test_event_name_is_not_a_module(self):
        self.case({}, {"events.py": "CREATED = 'order.Created'\n"}, {"order.py": "x = 1\n"})
        self.assertEqual(self.notes(), [])

    def test_entry_points(self):
        for name, text, line in (
                ("pyproject.toml", "[project]\nname = 'kettle'\n\n[project.scripts]\nkettle = \"kettle.console:main\"\n", 5),
                ("setup.cfg", "[metadata]\nname = kettle\n\n[options.entry_points]\nconsole_scripts =\n"
                              "    kettle = kettle.console:main\n", 6),
                ("setup.py", "from setuptools import setup\n\nsetup(\n    name='kettle',\n    entry_points={\n"
                             "        'console_scripts': ['kettle = kettle.console:main'],\n    },\n)\n", 6)):
            for folder in ("", "packages/kettle/"):
                with self.subTest(name=name, folder=folder):
                    self.setUp()
                    self.case({folder + "src/kettle/__init__.py": ""}, {folder + name: text},
                              {folder + "src/kettle/console.py": "def main():\n    return 0\n"},
                              (folder + "src/kettle/console.py", "untracked", folder + name, line))

    def test_entry_point_whose_function_is_removed(self):
        self.case({"kettle/__init__.py": "", "kettle/console.py": "def main():\n    return 0\n",
                   "pyproject.toml": "[project.scripts]\nkettle = \"kettle.console:main\"\n"},
                  {"kettle/console.py": "def run():\n    return 0\n"}, {},
                  ("kettle/console.py", "broken", "pyproject.toml", 2))


class PythonMemberTests(ReferenceTests):
    PACKAGE = {"crawler/__init__.py": "", "crawler/client.py": CLIENT}

    def member(self, source, line, before=CLIENT, after=CLIENT_PAGES):
        self.case({**self.PACKAGE, "crawler/client.py": before}, {"crawler/spider.py": source},
                  {"crawler/client.py": after}, ("crawler/client.py", "unstaged", "crawler/spider.py", line))

    def test_method_that_is_only_unstaged(self):
        for source, line in (
                ("from crawler.client import Client\n\n\ndef crawl(u):\n    client = Client()\n"
                 "    return client.pages(u)\n", 6),
                ("from .client import Client\n\n\ndef crawl(client: Client, u):\n    return client.pages(u)\n", 5),
                ("from crawler import client\n\nprint(client.Client().pages('u'))\n", 3),
                ("from crawler.client import Client\n\n\nclass Spider:\n    def __init__(self):\n"
                 "        self.client = Client()\n\n    def crawl(self, u):\n        return self.client.pages(u)\n", 9),
                ("from crawler.client import Client\n\n\nclass Cached(Client):\n    def crawl(self, u):\n"
                 "        return self.pages(u)\n", 6)):
            with self.subTest(source=source):
                self.setUp()
                self.member(source, line)

    def test_enum_member_that_is_only_unstaged(self):
        before = "import enum\n\n\nclass Status(enum.Enum):\n    OPEN = 'open'\n"
        self.member("from crawler.client import Status\n\nDONE = {\n    Status.OPEN,\n    Status.ARCHIVED,\n}\n", 5,
                    before, before + "    ARCHIVED = 'archived'\n")

    def test_arguments_that_are_only_accepted_unstaged(self):
        fields = "from dataclasses import dataclass\n\n\n@dataclass\nclass Order:\n    number: int\n"
        for source, line, before, after in (
                ("from crawler.client import ping\n\nping('a', timeout=2)\n", 3,
                 "def ping(host):\n    return host\n", "def ping(host, timeout=1):\n    return host\n"),
                ("from crawler import client\n\nclient.ping('a', 2)\n", 3,
                 "def ping(host):\n    return host\n", "def ping(host, timeout=1):\n    return host\n"),
                ("from crawler.client import Order\n\nORDER = Order(1, currency='EUR')\n", 3,
                 fields, fields + "    currency: str = 'USD'\n"),
                ("from crawler.client import Client\n\nClient(retries=3)\n", 3, CLIENT,
                 CLIENT.replace("    def fetch", "    def __init__(self, retries=0):\n        self.retries = retries\n\n"
                                                 "    def fetch"))):
            with self.subTest(source=source):
                self.setUp()
                self.member(source, line, before, after)

    def test_member_removed_from_under_an_unchanged_caller(self):
        caller = "from crawler.client import Client\n\n\ndef crawl(u):\n    return Client().pages(u)\n"
        self.case({**self.PACKAGE, "crawler/client.py": CLIENT_PAGES, "crawler/spider.py": caller},
                  {"crawler/client.py": CLIENT}, {}, ("crawler/client.py", "broken", "crawler/spider.py", 5))

    def test_changed_signature_with_an_unstaged_caller(self):
        self.case({**self.PACKAGE, "crawler/client.py": "def ping(host):\n    return host\n",
                   "crawler/spider.py": "from crawler.client import ping\n\nping('a')\n"},
                  {"crawler/client.py": "def ping(host, timeout):\n    return host, timeout\n"},
                  {"crawler/spider.py": "from crawler.client import ping\n\nping('a', 2)\n"},
                  ("crawler/spider.py", "unstaged", "crawler/spider.py", 3))

    def test_members_that_may_come_from_elsewhere(self):
        use = "from crawler.client import Client\n\n\ndef crawl(u):\n    client = Client()\n    return client.pages(u)\n"
        overrides = ("\n    def pages(self, url):\n        return [url]\n")
        for before in ("from outside import Base\n\n\nclass Client(Base):\n    def fetch(self, url):\n        return url\n",
                       "class Base:\n    def pages(self, url):\n        return []\n\n\nclass Client(Base):\n"
                       "    def fetch(self, url):\n        return url\n",
                       "class Client:\n    def __getattr__(self, name):\n        return lambda url: url\n",
                       "from outside import extend\n\n\n@extend\nclass Client:\n    def fetch(self, url):\n        return url\n",
                       "class Client:\n    def __init__(self):\n        self.pages = list\n"):
            with self.subTest(before=before):
                self.setUp()
                self.case({**self.PACKAGE, "crawler/client.py": before}, {"crawler/spider.py": use},
                          {"crawler/client.py": before + overrides})

    def test_uses_that_allow_for_a_missing_member(self):
        start = "from crawler.client import Client\n\nclient = Client()\n"
        for use in ("if hasattr(client, 'pages'):\n    client.pages('u')\n",
                    "try:\n    client.pages('u')\nexcept AttributeError:\n    pass\n",
                    "client.pages = list\nclient.pages('u')\n"):
            with self.subTest(use=use):
                self.setUp()
                self.case(self.PACKAGE, {"crawler/spider.py": start + use}, {"crawler/client.py": CLIENT_PAGES})

    def test_functions_whose_parameters_cannot_be_known(self):
        for before, after in (("def ping(host, **options):\n    return host\n", "def ping(host, timeout=1, **options):\n    return host\n"),
                              ("from outside import command\n\n\n@command\ndef ping(host):\n    return host\n",
                               "from outside import command\n\n\n@command\ndef ping(host, timeout=1):\n    return host\n")):
            with self.subTest(before=before):
                self.setUp()
                self.case({**self.PACKAGE, "crawler/client.py": before},
                          {"crawler/spider.py": "from crawler.client import ping\n\nping('a', timeout=2)\n"},
                          {"crawler/client.py": after})


    def test_removed_method_of_a_base_class(self):
        use = "from shop.paged import Paged\n\nPaged().pages('/')\n"
        self.case({"shop/__init__.py": "", "shop/client.py": CLIENT_PAGES, "run.py": use,
                   "shop/paged.py": "from shop.client import Client\n\n\nclass Paged(Client):\n    pass\n"},
                  {"shop/client.py": CLIENT, "run.py": use + "print('done')\n"}, {},
                  ("shop/client.py", "broken", "run.py", 3))

    def test_common_method_name_does_not_spread_the_search(self):
        others = {f"tools/t{i}.py": "import os\n\nprint(os.pages)\n" for i in range(9)}
        self.case({"shop/__init__.py": "from shop.client import Client\n", "shop/client.py": "import os\n\n\n" + CLIENT_PAGES,
                   "run.py": "from shop import Client\n\nClient().pages('/')\n", **others},
                  {"shop/client.py": "import os\n\n\n" + CLIENT}, {},
                  ("shop/client.py", "broken", "run.py", 3))
        self.assertEqual(self.report()["checked"], 3)


class DependencyTests(ReferenceTests):
    def test_vendored_package_replaced_by_a_dependency_with_another_name(self):
        for requirement, before in (("Pillow==11.0\n", ""), ("Pillow==11.0\n", "Pillow==11.0\n")):
            with self.subTest(requirement=requirement, before=before):
                self.setUp()
                self.case({"PIL/__init__.py": "", "PIL/Image.py": "x = 1\n", "requirements.txt": "click\n" + before,
                           "thumb.py": "from PIL import Image\n"},
                          {"PIL/__init__.py": None, "PIL/Image.py": None,
                           "requirements.txt": "click>=8\n" + requirement}, {})

    def test_untracked_module_named_like_a_dependency_with_another_name(self):
        self.case({"requirements.txt": "PyYAML\n"}, {"load.py": "import yaml\n"}, {"yaml.py": "x = 1\n"})

    def test_new_dependency_that_has_its_own_import(self):
        self.case({"rates.py": "x = 1\n", "app.py": "from rates import x\n", "requirements.txt": "click\n"},
                  {"rates.py": None, "requirements.txt": "click\nrequests\n", "fetch.py": "import requests\n"}, {},
                  ("rates.py", "broken", "app.py", 1))


class ScriptReferenceTests(ReferenceTests):
    def test_import_after_a_template_literal_in_a_try_block(self):
        self.case({}, {"src/app.js": "try { console.log(`${process.pid}`); } catch {}\nconst log = require('./log');\n"},
                  {"src/log.js": "module.exports = 1;\n"}, ("src/log.js", "untracked", "src/app.js", 2))

    def test_names_in_a_literal_list(self):
        for source, line in (
                ("const path = require('path');\n\nconst NAMES = ['ping', 'stats'];\n\nmodule.exports = NAMES.map("
                 "(name) => require(path.join(__dirname, 'commands', name)));\n", 5),
                ("for (const name of ['ping', 'stats']) {\n  require(`./commands/${name}`);\n}\n", 2),
                ("const NAMES = ['ping', 'stats'];\nNAMES.forEach(async name => {\n"
                 "  await import('./commands/' + name + '.js');\n});\n", 3)):
            with self.subTest(source=source):
                self.setUp()
                self.case({"bot/commands/ping.js": "exports.x = 1;\n"}, {"bot/index.js": source},
                          {"bot/commands/stats.js": "exports.x = 1;\n"},
                          ("bot/commands/stats.js", "untracked", "bot/index.js", line))

    def test_computed_import_with_unknown_values_is_a_note(self):
        self.case({"src/locales/en.js": "export default {};\n"},
                  {"src/i18n.js": "export const load = (lang) => import(`./locales/${lang}.js`);\n"},
                  {"src/locales/fi.js": "export default {};\n"})
        self.assertEqual(self.notes(), [("src/locales/fi.js", "ambiguous")])

    def test_files_loaded_by_path(self):
        for source, path, line in (
                ("const w = new Worker(new URL('./hash.worker.ts', import.meta.url), { type: 'module' });\n",
                 "src/hash.worker.ts", 1),
                ("const { fork } = require('child_process');\nconst path = require('path');\n"
                 "fork(path.join(__dirname, 'child.js'));\n", "src/child.js", 3),
                ("import fs from 'node:fs';\nimport path from 'node:path';\n\nconst FILE = path.join(__dirname, "
                 "'schema.sql');\nexport const sql = fs.readFileSync(FILE, 'utf8');\n", "src/schema.sql", 5),
                ("import { readFileSync } from 'node:fs';\nexport const q = readFileSync("
                 "new URL('./q.graphql', import.meta.url), 'utf8');\n", "src/q.graphql", 2),
                ("module.exports = { globalSetup: require.resolve('./setup') };\n", "src/setup.js", 1)):
            with self.subTest(path=path):
                self.setUp()
                self.case({}, {"src/main.ts": source}, {path: "x\n"}, (path, "untracked", "src/main.ts", line))

    def test_files_a_script_writes_or_tests_for(self):
        for source in ("const fs = require('fs');\nconst path = require('path');\nconst OUT = path.join(__dirname, 'out.json');\n"
                       "fs.writeFileSync(OUT, '{}');\nconsole.log(fs.readFileSync(OUT, 'utf8'));\n",
                       "const fs = require('fs');\nconst path = require('path');\nconst OUT = path.join(__dirname, 'out.json');\n"
                       "const old = fs.existsSync(OUT) ? fs.readFileSync(OUT, 'utf8') : '{}';\n"):
            with self.subTest(source=source):
                self.setUp()
                self.case({}, {"src/main.js": source}, {"src/out.json": "{}\n"})

    def test_setup_files_named_in_tool_configuration(self):
        for name, text, line in (
                ("jest.config.js", "module.exports = {\n  setupFilesAfterEnv: ['<rootDir>/test/setup.js'],\n};\n", 2),
                ("vitest.config.ts", "export default { test: { setupFiles: 'test/setup.js' } };\n", 1),
                ("package.json", '{\n  "name": "a",\n  "jest": {\n    "setupFiles": ["./test/setup.js"]\n  }\n}\n', 4)):
            with self.subTest(name=name):
                self.setUp()
                self.case({}, {name: text}, {"test/setup.js": "x\n"}, ("test/setup.js", "untracked", name, line))

    def test_outputs_named_in_tool_configuration(self):
        self.case({}, {"rollup.config.js": "export default {\n  input: './src/a.js',\n  output: { file: './bundle/a.js' },\n"
                                           "  cache: './report.json',\n};\n", "src/a.js": "export const a = 1;\n"},
                  {"bundle/a.js": "x\n", "report.json": "{}\n"})


class ScriptMemberTests(ReferenceTests):
    def test_members_that_are_only_unstaged(self):
        for name, before, after, source, line in (
                ("orders.js", "export const orders = {\n  list: () => [],\n};\n",
                 "export const orders = {\n  list: () => [],\n  cancel: (id) => id,\n};\n",
                 "import { orders } from './orders.js';\n\norders.list();\norders.cancel(1);\n", 4),
                ("orders.ts", "export enum State { Open, Closed }\n", "export enum State { Open, Closed, Held }\n",
                 "import { State } from './orders';\n\nexport const held = State.Held;\n", 3),
                ("orders.ts", "export class Orders {\n  list() { return []; }\n}\n",
                 "export class Orders {\n  list() { return []; }\n  cancel(id: number) { return id; }\n}\n",
                 "import { Orders } from './orders';\n\nconst orders = new Orders();\norders.cancel(1);\n", 4),
                ("orders.js", "class Orders {\n  static open() { return 1; }\n}\nmodule.exports = { Orders };\n",
                 "class Orders {\n  static open() { return 1; }\n  static close() { return 1; }\n}\nmodule.exports = { Orders };\n",
                 "const { Orders } = require('./orders');\n\nOrders.close();\n", 3)):
            with self.subTest(source=source):
                self.setUp()
                self.case({"src/" + name: before}, {"src/cart.ts": source}, {"src/" + name: after},
                          ("src/" + name, "unstaged", "src/cart.ts", line))

    def test_members_that_may_come_from_elsewhere(self):
        for before, source in (
                ("export const orders = {\n  ...base,\n};\n", "orders.cancel(1);\n"),
                ("export const orders = { list: () => [] };\norders.cancel = (id) => id;\n", "orders.cancel(1);\n"),
                ("export const orders = { list: () => [] };\n", "orders.cancel?.(1);\n"),
                ("export const orders = { list: () => [] };\n", "if (orders.cancel) orders.cancel(1);\n")):
            with self.subTest(before=before, source=source):
                self.setUp()
                self.case({"src/orders.js": before}, {"src/cart.js": "import { orders } from './orders.js';\n" + source},
                          {"src/orders.js": "export const orders = { list: () => [], cancel: (id) => id };\n"})


    def test_removed_method_of_a_base_class(self):
        use = "import { Paged } from './paged';\nnew Paged().pages();\n"
        self.case({"client.ts": "export class Client {\n  get() {}\n  pages() {}\n}\n", "run.ts": use,
                   "paged.ts": "import { Client } from './client';\nexport class Paged extends Client {}\n"},
                  {"client.ts": "export class Client {\n  get() {}\n}\n", "run.ts": use + "done();\n"}, {},
                  ("client.ts", "broken", "run.ts", 2))

    def test_removed_key_that_a_script_only_reads(self):
        before = "module.exports = {\n  port: 80,\n  level: 'info',\n};\n"
        after = before.replace("  level: 'info',\n", "")
        for use, line in (("start(config.level);\n", None), ("const { level } = config;\nstart(level);\n", None),
                          ("const level = config.level;\n", None), ("config.level();\n", 2), ("start(config.level.name);\n", 2),
                          ("new config.level();\n", 2), ("start(...config.level);\n", 2), ("class Start extends config.level {}\n", 2),
                          ("for (const name of config.level) start(name);\n", 2), ("const { name } = config.level;\n", 2),
                          ("start(config.level);\nstart(config.level.name);\n", 3)):
            with self.subTest(use=use):
                self.setUp()
                self.case({"config.js": before, "run.js": "const config = require('./config');\n" + use}, {"config.js": after}, {},
                          *[("config.js", "broken", "run.js", line)] if line else [])
        use = "import config from './config';\nstart(config.level);\n"
        self.setUp()
        self.case({"config.ts": before.replace("module.exports =", "export default"), "run.ts": use},
                  {"config.ts": after.replace("module.exports =", "export default")}, {}, ("config.ts", "broken", "run.ts", 2))
        self.setUp()
        self.case({"config.js": "export const port = 80;\nexport const level = 2;\n",
                   "run.js": "import * as config from './config.js';\nstart(config.level);\n",
                   "stop.mjs": "import * as config from './config.js';\nstop(config.level.name);\n"},
                  {"config.js": "export const port = 80;\n"}, {}, ("config.js", "broken", "stop.mjs", 2))
        self.setUp()
        self.case({"config.js": after}, {"run.js": "const config = require('./config');\nstart(config.level);\n"}, {"config.js": before},
                  ("config.js", "unstaged", "run.js", 2))

    def test_removed_member_of_a_default_export(self):
        self.case({"lib/orders.ts": "export default {\n  list() {},\n  cancel() {},\n};\n",
                   "lib/index.ts": "export { default as shop } from './orders';\n",
                   "run.ts": "import { shop } from './lib';\nshop.cancel();\n"},
                  {"lib/orders.ts": "export default {\n  list() {},\n};\n"}, {}, ("lib/orders.ts", "broken", "run.ts", 2))


    def test_method_lost_while_its_file_changes_name(self):
        before = "export class Client {\n  get() {}\n  pages() {}\n}\n"
        after, use = before.replace("  pages() {}\n", ""), "import { Client } from './client';\nnew Client().pages();\n"
        for new in ("client.ts", "client/index.js"):
            with self.subTest(new=new):
                self.setUp()
                self.case({"client.js": before, "run.js": use}, {"client.js": None, new: after}, {}, (new, "broken", "run.js", 2))
                self.setUp()
                self.case({"client.js": before, "run.js": use}, {"client.js": None, new: before}, {})
        use = "from shop.client import Client\n\nClient().pages('/')\n"
        self.setUp()
        self.case({"shop/__init__.py": "", "shop/client.py": CLIENT_PAGES, "run.py": use},
                  {"shop/client.py": None, "shop/client/__init__.py": CLIENT}, {}, ("shop/client/__init__.py", "broken", "run.py", 3))

    def test_declarations_beside_a_script(self):
        types = "export class Client {\n  get(): void;\n  stream(): void;\n}\n"
        script = "class Client {\n  get() {}\n  stream() {}\n}\nmodule.exports = { Client };\n"
        use = "import { Client } from './client';\nnew Client().stream();\n"
        for name, expected in (("run.js", []), ("run.ts", [("client.d.ts", "broken", "run.ts", 2)])):
            with self.subTest(name=name):
                self.setUp()
                self.case({"client.js": script, "client.d.ts": types, name: use},
                          {"client.d.ts": types.replace("  stream(): void;\n", "")}, {}, *expected)


class ManifestTests(ReferenceTests):
    def test_files_named_in_package_json(self):
        for field, path, line in (('"bin": {\n    "tinsel": "./bin/tinsel.js"\n  }', "bin/tinsel.js", 4),
                                  ('"main": "lib/index.js"', "lib/index.js", 3), ('"main": "./lib"', "lib/index.js", 3),
                                  ('"exports": {\n    "./wrap": "./lib/wrap.js"\n  }', "lib/wrap.js", 4),
                                  ('"scripts": {\n    "build": "NODE_ENV=production node tools/build.mjs --fast && tsc"\n  }',
                                   "tools/build.mjs", 4)):
            with self.subTest(field=field):
                self.setUp()
                self.case({"package.json": '{\n  "name": "tinsel"\n}\n'},
                          {"package.json": '{\n  "name": "tinsel",\n  %s\n}\n' % field}, {path: "x\n"},
                          (path, "untracked", "package.json", line))

    def test_deleted_file_that_package_json_names(self):
        self.case({"package.json": '{\n  "bin": "./cli.js"\n}\n', "cli.js": "x\n"}, {"cli.js": None}, {},
                  ("cli.js", "broken", "package.json", 2))

    def test_deleted_file_that_a_hidden_manifest_names(self):
        self.case({"web/.eslintrc.json": '{\n  "extends": "../.eslintrc.base.json"\n}\n', ".eslintrc.base.json": "{}\n"},
                  {".eslintrc.base.json": None}, {}, (".eslintrc.base.json", "broken", "web/.eslintrc.json", 2))

    def test_main_that_an_application_left_behind(self):
        head = {"package.json": '{"private": true, "main": "index.js", "scripts": {"start": "node index.js"}}\n', "index.js": "x\n"}
        moved = {"package.json": head["package.json"].replace("node index.js", "node src/index.js"), "index.js": None}
        self.case(head, {**moved, "src/index.js": "x\n"}, {})
        self.assertEqual(self.notes(), [("index.js", "ambiguous")])
        self.setUp()
        self.case({}, {"package.json": head["package.json"].replace("node index.js", "vite")}, {"index.js": "x\n"},
                  ("index.js", "untracked", "package.json", 1))

    def test_main_of_a_private_package_that_others_install(self):
        manifest = '{"name": "%s", "private": true, "main": "index.js"}\n'
        head = {"package.json": '{"workspaces": ["packages/*", "apps/*"]}\n', "packages/rules/index.js": "x\n",
                "packages/rules/package.json": manifest % "eslint-config-shop",
                "apps/web/package.json": '{"devDependencies": {"eslint-config-shop": "*"}}\n'}
        moved = {"packages/rules/index.js": None, "packages/rules/base.js": "x\n"}
        self.case(head, moved, {}, ("packages/rules/index.js", "broken", "packages/rules/package.json", 1))
        for other in ('{"scripts": {"eslint-config-shop": "node ."}}\n', '{"devDependencies": {"eslint-config-shops": "*"}}\n'):
            with self.subTest(other=other):
                self.setUp()
                self.case({**head, "apps/web/package.json": other}, moved, {})
                self.assertEqual(self.notes(), [("packages/rules/index.js", "ambiguous")])

    def test_declaration_file_that_a_manifest_names(self):
        for name, text in (("package.json", '{"types": "lib/a.d.ts"}\n'), ("tsconfig.json", '{"files": ["lib/a.d.ts"]}\n')):
            with self.subTest(name=name):
                self.setUp()
                self.case({name: text, "lib/a.d.ts": "export {};\n", "lib/a.ts": "export {};\n"}, {"lib/a.ts": None}, {})
                self.assertEqual(self.notes(), [])
                self.setUp()
                self.case({"lib/a.d.ts": "export {};\n"}, {name: text}, {"lib/a.ts": "export {};\n"})

    def test_files_named_in_pyproject(self):
        text = '[build-system]\nbuild-backend = "hatchling.build"\n\n[project]\nname = "kettle"\nreadme = "README.md"\n'
        self.case({}, {"pyproject.toml": text}, {"README.md": "# Kettle\n"}, ("README.md", "untracked", "pyproject.toml", 6))
        self.setUp()
        self.case({}, {"pyproject.toml": text.replace("hatchling.build", "setuptools.build_meta")}, {"README.md": "# Kettle\n"})
        self.assertEqual(self.notes(), [("README.md", "optional")])

    def test_build_output_named_in_package_json(self):
        self.case({"package.json": "{}\n"},
                  {"package.json": '{"main": "dist/index.js", "bin": "./build/cli.js", "files": ["dist"]}\n'},
                  {"dist/index.js": "x\n", "build/cli.js": "x\n"})

    def test_branch_of_conditional_exports(self):
        manifest = {"name": "@o/tokens", "exports": {".": {"import": "./index.mjs", "require": "./index.cjs"}}}
        head = {"package.json": '{"workspaces": ["libs/*"]}\n', "libs/tokens/package.json": json.dumps(manifest),
                "libs/tokens/index.cjs": "exports.space = 4;\n"}
        self.case(head, {"apps/build.mjs": "import { space } from '@o/tokens';\n"},
                  {"libs/tokens/index.mjs": "export const space = 4;\n"},
                  ("libs/tokens/index.mjs", "untracked", "apps/build.mjs", 1))
        self.setUp()
        self.case(head, {"apps/build.cjs": "const { space } = require('@o/tokens');\n"},
                  {"libs/tokens/index.mjs": "export const space = 4;\n"})

    def test_branch_of_conditional_imports(self):
        manifest = '{\n  "imports": {"#log": {"node": "./log/node.js", "default": "./log/browser.js"}}\n}\n'
        self.case({"package.json": manifest, "log/browser.js": "export const log = 1;\n"},
                  {"start.js": "import { log } from '#log';\n"}, {"log/node.js": "export const log = 1;\n"},
                  ("log/node.js", "untracked", "start.js", 1))

    def test_mapping_that_is_only_unstaged(self):
        for path, before, after, spec in (
                ("package.json", '{"imports": {"#env": "./config/env.js"}}\n',
                 '{"imports": {"#env": "./config/env.js", "#flags": "./config/flags.js"}}\n', "#flags"),
                ("tsconfig.json", '{"compilerOptions": {}}\n',
                 '{"compilerOptions": {"paths": {"@/*": ["./config/*"]}}}\n', "@/flags")):
            with self.subTest(path=path):
                self.setUp()
                self.case({path: before, "config/env.js": "export const e = 1;\n", "config/flags.js": "export const f = 1;\n"},
                          {"app/menu.ts": f"import {{ f }} from '{spec}';\n"}, {path: after},
                          (path, "unstaged", "app/menu.ts", 1))

    def test_source_behind_an_ignored_build(self):
        head = {".gitignore": "dist/\n", "package.json": '{"workspaces": ["packages/*"]}\n',
                "packages/geo/package.json": '{"name": "@s/geo", "main": "dist/index.js", "types": "dist/index.d.ts"}\n',
                "packages/geo/tsconfig.json": '{"compilerOptions": {"rootDir": "src", "outDir": "dist"}}\n',
                "packages/geo/src/index.ts": "export const a = 1;\n"}
        use = {"packages/map/src/map.ts": "import { b } from '@s/geo';\n"}
        built = {"packages/geo/dist/index.js": "exports.b = 1;\n"}
        self.case(head, use, {**built, "packages/geo/src/index.ts": "export const a = 1, b = 2;\n"},
                  ("packages/geo/src/index.ts", "unstaged", "packages/map/src/map.ts", 1))
        self.setUp()
        del head["packages/geo/src/index.ts"]
        self.case(head, use, {**built, "packages/geo/src/index.ts": "export const b = 2;\n"},
                  ("packages/geo/src/index.ts", "untracked", "packages/map/src/map.ts", 1))


class MappedNameTests(ReferenceTests):
    """Names that package.json or tsconfig.json map to files."""

    def conditional(self, exports, committed, **extra):
        manifest = json.dumps({"name": "@o/tokens", "exports": exports, **extra})
        return {"package.json": '{"workspaces": ["libs/*"]}\n', "libs/tokens/package.json": manifest,
                **{"libs/tokens/" + name: "exports.space = 4;\n" for name in committed}}

    def test_branch_that_depends_on_the_compiler_is_a_note(self):
        head = self.conditional({"import": "./index.mjs", "require": "./index.cjs"}, ["index.cjs"])
        self.case(head, {"apps/page.tsx": "import { space } from '@o/tokens';\n"}, {"libs/tokens/index.mjs": "x\n"})
        self.assertEqual(self.notes(), [("libs/tokens/index.mjs", "ambiguous")])

    def test_module_type_settles_the_branch(self):
        head = self.conditional({"import": {"types": "./index.d.ts", "default": "./index.mjs"}, "require": "./index.cjs"},
                                ["index.cjs"])
        self.case({**head, "apps/package.json": '{"type": "module"}\n'},
                  {"apps/page.js": "import { space } from '@o/tokens';\n"},
                  {"libs/tokens/index.mjs": "export const space = 4;\n", "libs/tokens/index.d.ts": "x\n"},
                  ("libs/tokens/index.mjs", "untracked", "apps/page.js", 1))

    def test_condition_that_nobody_documents_is_a_note(self):
        head = self.conditional({"@o/source": "./src/index.ts", "default": "./index.js"}, ["index.js"])
        self.case(head, {"apps/page.mjs": "import { space } from '@o/tokens';\n"}, {"libs/tokens/src/index.ts": "x\n"})
        self.assertEqual(self.notes(), [("libs/tokens/src/index.ts", "ambiguous")])

    def test_entry_without_any_committed_branch(self):
        head = self.conditional({"import": "./index.mjs", "require": "./index.cjs"}, [])
        self.case(head, {"apps/page.ts": "import { space } from '@o/tokens';\n"}, {"libs/tokens/index.mjs": "export const space = 1;\n"},
                  ("libs/tokens/index.mjs", "untracked", "apps/page.ts", 1))

    def test_deleted_branch_of_an_unchanged_import(self):
        head = {"package.json": '{"imports": {"#log": {"node": "./log/node.js", "default": "./log/web.js"}}}\n',
                "log/node.js": "x\n", "log/web.js": "x\n", "start.js": "import '#log';\n"}
        self.case(head, {"log/node.js": None}, {}, ("log/node.js", "broken", "package.json", 1),
                  ("log/node.js", "broken", "start.js", 1))

    def test_unstaged_mapping_that_does_not_explain_the_name(self):
        self.case({"package.json": '{"imports": {}}\n'}, {"app/menu.ts": "import '#flags';\n"},
                  {"package.json": '{"imports": {"#flag": "./flag.js"}}\n', "flag.js": "x\n"})
        self.assertEqual(self.report()["unresolved_aliases"], 1)

    def test_unstaged_mapping_to_an_untracked_file_names_both(self):
        self.case({"package.json": '{"imports": {}}\n'}, {"app/menu.ts": "import '#flags';\n"},
                  {"package.json": '{"imports": {"#flags": "./flags.js"}}\n', "flags.js": "x\n"},
                  ("flags.js", "untracked", "app/menu.ts", 1), ("package.json", "unstaged", "app/menu.ts", 1))

    def test_source_behind_a_build_folder_without_a_compiler_config(self):
        head = {".gitignore": "dist/\n", "package.json": '{"workspaces": ["packages/*"]}\n',
                "packages/geo/package.json": '{"name": "@s/geo", "main": "dist/index.js"}\n'}
        built = {"packages/geo/dist/index.js": "exports.b = 1;\n"}
        self.case({**head, "packages/geo/src/index.ts": "export const b = 1;\n"},
                  {"packages/map/map.ts": "import { b } from '@s/geo';\n"}, built)
        self.setUp()
        self.case({**head, "packages/geo/src/main.ts": "export const b = 1;\n"},
                  {"packages/map/map.ts": "import { b } from '@s/geo';\n"}, {**built, "packages/geo/src/other.ts": "x\n"})
        self.assertEqual(self.notes(), [])

    def test_name_that_a_source_behind_a_build_loses(self):
        self.case({".gitignore": "dist/\n", "package.json": '{"workspaces": ["packages/*"]}\n',
                   "packages/geo/package.json": '{"name": "@s/geo", "main": "dist/index.js"}\n',
                   "packages/geo/src/index.ts": "export const a = 1, b = 2;\n",
                   "packages/map/map.ts": "import { b } from '@s/geo';\n"},
                  {"packages/geo/src/index.ts": "export const a = 1;\n"}, {},
                  ("packages/geo/src/index.ts", "broken", "packages/map/map.ts", 1))


class SharedNamespaceTests(ReferenceTests):
    def test_package_that_two_projects_offer(self):
        project = {name + "/pyproject.toml": "[project]\nname = 'x'\n" for name in ("core", "fork", "web")}
        self.case({**project, "core/src/tern/core/__init__.py": "", "fork/src/tern/core/__init__.py": "",
                   "fork/src/tern/core/signing.py": "x = 1\n", "web/src/tern/web/__init__.py": ""},
                  {"web/src/tern/web/cookies.py": "from tern.core.signing import x\n"},
                  {"core/src/tern/core/signing.py": "x = 1\n"})


class ScriptCallTests(ReferenceTests):
    """The number of arguments in calls between TypeScript modules."""

    TWO = "export function lineTotal(count: number, price: number): number {\n  return count * price;\n}\n"
    THREE = TWO.replace("price: number)", "price: number, currency: string)")
    CALL = "import { lineTotal } from './invoice-line';\n\nexport const total = lineTotal(3, 9.5%s);\n"

    def test_arguments_that_are_only_accepted_unstaged(self):
        client = "import { Orders } from './orders';\n\nexport class Cart {\n  constructor(private orders: Orders) {}\n" \
                 "  close() { return this.orders.cancel('a', true); }\n}\n"
        orders = "export class Orders {\n  constructor(private url: string) {}\n  cancel(id: string) { return id; }\n}\n"
        for name, before, after, source, line in (
                ("invoice-line.ts", self.TWO, self.THREE, self.CALL % ", 'EUR'", 3),
                ("invoice-line.ts", "export const lineTotal = (count: number, price: number) => count * price;\n",
                 "export const lineTotal = (count: number, price: number, tax = 0) => count * price + tax;\n",
                 self.CALL % ", 2", 3),
                ("orders.ts", orders, orders.replace("id: string)", "id: string, force = false)"), client, 5),
                ("orders.ts", orders, orders.replace("url: string)", "url: string, retries?: number)"),
                 "import { Orders } from './orders';\nexport const orders = new Orders('/', 3);\n", 2)):
            with self.subTest(name=name, source=source):
                self.setUp()
                self.case({"src/" + name: before}, {"src/cart.ts": source}, {"src/" + name: after},
                          ("src/" + name, "unstaged", "src/cart.ts", line))

    def test_signature_that_changes_under_an_unchanged_caller(self):
        for before, after, more in ((self.TWO, self.THREE, ""), (self.THREE, self.TWO, ", 'EUR'")):
            with self.subTest(after=after):
                self.setUp()
                self.case({"invoice-line.ts": before, "cart.ts": self.CALL % more}, {"invoice-line.ts": after}, {},
                          ("invoice-line.ts", "broken", "cart.ts", 3))
                self.setUp()
                self.case({"invoice-line.ts": before, "cart.js": self.CALL % more}, {"invoice-line.ts": after}, {})
        self.setUp()
        self.case({"lib/invoice-line.ts": self.TWO, "lib/index.ts": "export * from './invoice-line';\n",
                   "cart.ts": "import { lineTotal } from './lib';\nlineTotal(1, 2);\n"}, {"lib/invoice-line.ts": self.THREE}, {},
                  ("lib/invoice-line.ts", "broken", "cart.ts", 2))
        self.setUp()
        self.case({"invoice-line.ts": self.TWO, "cart.ts": self.CALL % ""},
                  {"invoice-line.ts": self.THREE.replace("currency:", "currency?:")}, {})

    def test_changed_signature_with_an_unstaged_caller(self):
        self.case({"invoice-line.ts": self.TWO, "cart.ts": self.CALL % ""}, {"invoice-line.ts": self.THREE},
                  {"cart.ts": self.CALL % ", 'EUR'"}, ("cart.ts", "unstaged", "cart.ts", 3))

    def test_calls_that_the_compiler_does_not_reject(self):
        start = "import { lineTotal } from './invoice-line';\n"
        for before, source in (
                ("export const lineTotal = (count: number, price: number) => count * price;\n",
                "// @ts-nocheck\n" + self.CALL % ", 3"),
                (self.TWO, start + "const all: [number, number] = [1, 2];\nlineTotal(...all, 3);\n"),
                (self.TWO, start + "// @ts-expect-error\nlineTotal(1, 2, 3);\n"),
                (self.TWO, start + "expectError(lineTotal(1, 2, 3));\n"),
                ("type Sum = (...all: any[]) => number;\nexport const lineTotal: Sum = (a, b) => a * b;\n", self.CALL % ", 3"),
                ("import { memo } from './memo';\nexport const lineTotal = memo((a: number, b: number) => a * b);\n",
                 self.CALL % ", 3"),
                ("export function lineTotal(a: number, b: number): number;\n"
                 "export function lineTotal(a: number, b: number, c: number): number;\n"
                 "export function lineTotal(a: number, b: number): number {\n  return a * b;\n}\n", self.CALL % ", 3")):
            with self.subTest(before=before, source=source):
                self.setUp()
                self.case({"invoice-line.ts": before}, {"cart.ts": source}, {"invoice-line.ts": self.THREE})

    def test_call_that_was_wrong_before(self):
        self.case({"invoice-line.ts": self.TWO, "cart.ts": self.CALL % ", 'EUR'"},
                  {"invoice-line.ts": self.TWO.replace("number {", "number { // rounded")}, {})


if __name__ == "__main__":
    unittest.main()
