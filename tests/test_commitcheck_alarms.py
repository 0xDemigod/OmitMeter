"""Files that a commit lacks for a reason the code gives, each beside a close neighbour that was forgotten."""
import unittest
from unittest import mock

from test_commitcheck_notes import NoteTests
import commitcheck
import supply


class BuildOutputTests(NoteTests):
    """A build configuration names the files it writes."""

    INIT = {"src/oar/__init__.py": "from oar._version import version\n"}
    FILE = {"src/oar/_version.py": "version = '1'\n"}
    NOTE = "src/oar/_version.py", "ambiguous"
    WARNING = "src/oar/_version.py", "untracked", "src/oar/__init__.py", 1

    def test_version_file_that_a_build_writes(self):
        for name, text in (
                ("pyproject.toml", '[tool.setuptools_scm]\nversion_file = "src/oar/_version.py"\n'),
                ("pyproject.toml", '[tool.hatch.build.hooks.vcs]\nversion-file = "src/oar/_version.py"\n'),
                ("pyproject.toml", '[tool.pdm.version]\nsource = "scm"\nwrite_to = "oar/_version.py"\n'),
                ("setup.py", "from setuptools import setup\n\nsetup(use_scm_version={'write_to': 'src/oar/_version.py'})\n")):
            with self.subTest(text=text):
                self.setUp()
                self.noted({}, {name: text, **self.INIT}, self.FILE, self.NOTE)
        self.assertIn("a build writes it", self.report()["notes"][0]["detail"])

    def test_version_file_that_git_no_longer_has(self):
        text = '[tool.setuptools_scm]\nversion_file = "src/oar/_version.py"\n'
        self.noted({**self.INIT, **self.FILE}, {"pyproject.toml": text, "src/oar/_version.py": None}, {}, self.NOTE)
        self.setUp()
        self.case({**self.INIT, **self.FILE}, {"pyproject.toml": "[tool.setuptools_scm]\n", "src/oar/_version.py": None}, {},
                  ("src/oar/_version.py", "broken", "src/oar/__init__.py", 1))

    def test_version_file_that_belongs_in_git(self):
        for text, *more in (
                ('[tool.versioneer]\nversionfile_source = "src/oar/_version.py"\n',),
                ("[tool.setuptools_scm]\n",), ('[tool.setuptools_scm]\nversion_file = "src/oar/_build.py"\n',),
                ('[tool.hatch.build.hooks.version]\npath = "src/oar/_version.py"\npattern = true\n',),
                ('[tool.hatch.version]\npath = "src/oar/_version.py"\n', ("src/oar/_version.py", "untracked", "pyproject.toml", 2))):
            with self.subTest(text=text):
                self.setUp()
                self.case({}, {"pyproject.toml": text, **self.INIT}, self.FILE, *more, self.WARNING)

    def test_file_that_an_ignore_rule_exempts(self):
        text = '[tool.setuptools_scm]\nversion_file = "src/oar/_version.py"\n'
        self.case({".gitignore": "_*.py\n!_version.py\n!__init__.py\n"}, {"pyproject.toml": text, **self.INIT}, self.FILE, self.WARNING)

    def test_configurations_are_read_together_and_only_for_a_finding(self):
        head = {f"p{i}/pyproject.toml": '[tool.setuptools_scm]\nversion_file = "v.py"\n' for i in range(30)}
        self.commit({**head, "a.py": "x = 1\n"})
        self.stage({"b.py": "import a\n"})
        with mock.patch.object(supply.manifests, "written", wraps=supply.manifests.written) as read:
            self.assertEqual(commitcheck.check(self.root)["warnings"], [])
            self.assertEqual(read.call_count, 0)
            self.stage({"b.py": "import a\nimport c\nimport d\n"})
            self.write({"c.py": "", "d.py": ""})
            with mock.patch.object(commitcheck.contextio, "_sizes", wraps=commitcheck.contextio._sizes) as sizes:
                self.assertEqual(len(commitcheck.check(self.root)["warnings"]), 2)
            self.assertEqual(read.call_count, 30)
            self.assertLess(sizes.call_count, 10)


class MadeModuleTests(NoteTests):
    """A file that makes a module before it imports it."""

    START = "from pathlib import Path\n\nTABLE = Path(__file__).parent / 'table.py'\n"
    MODULE = {"units/table.py": "F = {}\n"}
    NOTE = "units/table.py", "ambiguous"

    def test_module_that_its_importer_makes_first(self):
        write = "if not TABLE.exists():\n    TABLE.write_text('F = {}')\n"
        for source in (
                write + "from .table import F\n", write + "from . import table\n\nprint(table.F)\n",
                write + "import units.table\n\nprint(units.table.F)\n",
                write + "import importlib\n\nF = importlib.import_module('units.table').F\n",
                "def make():\n    with open(TABLE, 'w') as out:\n        out.write('F = {}')\n\n\nmake()\nfrom .table import F\n",
                "import subprocess\nimport sys\n\nsubprocess.run([sys.executable, 'gen.py', str(TABLE)])\nfrom .table import F\n",
                "from gen import save\n\nsave(TABLE)\nfrom .table import F\n"):
            with self.subTest(source=source):
                self.setUp()
                self.noted({"units/__init__.py": "", "gen.py": "def save(path):\n    pass\n"},
                           {"units/convert.py": self.START + source}, self.MODULE, self.NOTE)
        self.assertIn("'units/convert.py' may make it first", self.report()["notes"][0]["detail"])

    def test_module_in_a_folder_added_to_the_path(self):
        source = ("import sys\nfrom pathlib import Path\n\nHERE = Path(__file__).resolve().parent\nTABLE = HERE / 'made' / 'table.py'\n"
                  "\n\ndef make():\n    TABLE.parent.mkdir(exist_ok=True)\n    TABLE.write_text('F = {}')\n\n\n"
                  "%ssys.path.insert(0, str(TABLE.parent))\n\nfrom table import F\n")
        made = {"units/made/table.py": "F = {}\n"}
        self.noted({"units/__init__.py": ""}, {"units/convert.py": source % "if not TABLE.exists():\n    make()\n"}, made,
                   ("units/made/table.py", "ambiguous"))
        self.setUp()
        self.case({"units/__init__.py": ""}, {"units/convert.py": source.replace("TABLE.write_text('F = {}')", "pass") % ""}, made,
                  ("units/made/table.py", "untracked", "units/convert.py", 15))

    def test_module_that_its_importer_does_not_make_first(self):
        for source, line in (
                ("from .table import F\n\n\ndef update(text):\n    TABLE.write_text(text)\n", 4),
                ("(TABLE.parent / 'cache.py').write_text('x')\nfrom .table import F\n", 5),
                ("TABLE.parent.mkdir(exist_ok=True)\nfrom .table import F\n", 5), ("print(TABLE)\nfrom .table import F\n", 5),
                ("from .table import F\n\nTABLE.unlink()\n", 4)):
            with self.subTest(source=source):
                self.setUp()
                self.case({"units/__init__.py": ""}, {"units/convert.py": self.START + source}, self.MODULE,
                          ("units/table.py", "untracked", "units/convert.py", line))

    def test_module_that_git_no_longer_has(self):
        make = self.START + "TABLE.write_text('F = {}')\nfrom .table import F\n"
        self.noted({"units/__init__.py": "", **self.MODULE}, {"units/convert.py": make, "units/table.py": None}, {}, self.NOTE)

    def test_script_that_its_importer_makes_first(self):
        start = "const fs = require('fs');\nconst path = require('path');\nconst OUT = path.join(__dirname, 'table.js');\n"
        for source, line in (
                ("if (!fs.existsSync(OUT)) fs.writeFileSync(OUT, 'module.exports = {}');\nmodule.exports = require('./table');\n", 0),
                ("fs.writeFileSync(OUT, text);\nimport('./table.js').then(run);\n", 0),
                ("const gen = require('./gen');\ngen(OUT);\nmodule.exports = require('./table');\n", 0),
                ("module.exports = require('./table');\nfs.writeFileSync(OUT, text);\n", 4),
                ("fs.writeFileSync(path.join(__dirname, 'cache.js'), text);\nmodule.exports = require('./table');\n", 5)):
            with self.subTest(source=source):
                self.setUp()
                files = {"gen.js": "module.exports = (path) => path;\n"}, {"table.js": "module.exports = {};\n"}
                if line:
                    self.case(files[0], {"main.js": start + source}, files[1], ("table.js", "untracked", "main.js", line))
                else:
                    self.noted(files[0], {"main.js": start + source}, files[1], ("table.js", "ambiguous"))

    def test_plain_import_of_a_script_comes_before_all_other_code(self):
        self.case({"package.json": '{"type": "module"}\n'},
                  {"main.js": "import fs from 'node:fs';\nfs.writeFileSync(new URL('./table.js', import.meta.url), text);\n"
                              "import table from './table.js';\n"},
                  {"table.js": "export default {};\n"}, ("table.js", "untracked", "main.js", 3))


class LoaderTests(NoteTests):
    """Templates that come from somewhere other than a folder."""

    HEAD = {"requirements.txt": "Jinja2\nFlask\n", "pager/__init__.py": "", "pager/store.py": "def load(name):\n    return name\n"}
    FILE = {"pager/templates/done.txt": "x\n"}
    NOTE = "pager/templates/done.txt", "ambiguous"
    GET = "\nenv.get_template('done.txt')\n"

    def test_template_that_the_code_itself_holds(self):
        for source in (
                "from jinja2 import DictLoader, Environment\n\nenv = Environment(loader=DictLoader({'done.txt': 'x'}))\n" + self.GET,
                "from jinja2 import *\n\nenv = Environment(loader=ChoiceLoader([PackageLoader('pager'), DictLoader({'done.txt': 'x'})]))\n"
                + self.GET):
            with self.subTest(source=source):
                self.setUp()
                self.noted(self.HEAD, {"pager/texts.py": source}, self.FILE)

    def test_template_that_moved_into_the_code(self):
        before = "from jinja2 import Environment, PackageLoader\n\nenv = Environment(loader=PackageLoader('pager'))\n" + self.GET
        after = "from jinja2 import DictLoader, Environment\n\nenv = Environment(loader=DictLoader({'done.txt': 'x'}))\n" + self.GET
        self.noted({**self.HEAD, **self.FILE, "pager/texts.py": before}, {"pager/texts.py": after, "pager/templates/done.txt": None}, {})
        self.setUp()
        self.case({**self.HEAD, **self.FILE, "pager/texts.py": before}, {"pager/templates/done.txt": None}, {},
                  ("pager/templates/done.txt", "broken", "pager/texts.py", 5))

    def test_template_that_a_loader_may_take_from_elsewhere(self):
        for source in (
                "from jinja2 import Environment, FunctionLoader\nfrom pager.store import load\n\nenv = Environment(loader=FunctionLoader(load))\n",
                "from jinja2 import DictLoader, Environment\nfrom pager.store import TEXTS\n\nenv = Environment(loader=DictLoader(TEXTS))\n",
                "import jinja2\n\n\nclass Rows(jinja2.BaseLoader):\n    pass\n\n\nenv = jinja2.Environment(loader=Rows())\n"):
            with self.subTest(source=source):
                self.setUp()
                self.noted({**self.HEAD, "pager/store.py": "TEXTS = load = {}\n"}, {"pager/texts.py": source + self.GET}, self.FILE, self.NOTE)
        self.assertIn("'pager/texts.py' may take it from elsewhere", self.report()["notes"][0]["detail"])

    def test_loader_in_another_module(self):
        for loader, noted in (("DictLoader({'done.txt': 'x'})", True), ("PackageLoader('pager')", False)):
            with self.subTest(loader=loader):
                self.setUp()
                head = {**self.HEAD, "pager/env.py": f"from jinja2 import *\n\nenv = Environment(loader={loader})\n"}
                source = {"pager/texts.py": "from pager.env import env\n" + self.GET}
                if noted:
                    self.noted(head, source, self.FILE, self.NOTE)
                else:
                    self.case(head, source, self.FILE, ("pager/templates/done.txt", "untracked", "pager/texts.py", 3))

    def test_template_that_only_a_folder_has(self):
        for loader in ("PackageLoader('pager')", "ChoiceLoader([DictLoader({'sent.txt': 'x'}), PackageLoader('pager')])"):
            with self.subTest(loader=loader):
                self.setUp()
                self.case(self.HEAD, {"pager/texts.py": f"from jinja2 import *\n\nenv = Environment(loader={loader})\n" + self.GET},
                          self.FILE, ("pager/templates/done.txt", "untracked", "pager/texts.py", 5))


class DefaultInputTests(NoteTests):
    """A file that is read only if the command line or the environment names no other."""

    def test_python(self):
        start = "import csv\nimport sys\nfrom pathlib import Path\n\nHERE = Path(__file__).parent\n"
        for source, line in (
                ("path = sys.argv[1] if len(sys.argv) > 1 else HERE / 'members.csv'\nprint(open(path).read())\n", 0),
                ("def load(path=None):\n    return open(path or HERE / 'members.csv').read()\n", 7),
                ("print(open(HERE / 'members.csv').read(), sys.argv[1])\n", 6)):
            with self.subTest(source=source):
                self.setUp()
                files = {"tools/load.py": start + source}, {"tools/members.csv": "a,b\n"}
                if line:
                    self.case({}, *files, ("tools/members.csv", "untracked", "tools/load.py", line))
                else:
                    self.noted({}, *files, ("tools/members.csv", "ambiguous"))

    def test_script(self):
        start, beside = "import { readFileSync } from 'node:fs';\n", "new URL('./members.csv', import.meta.url)"
        for source, line in (
                (f"const file = process.argv[2] ?? {beside};\nconsole.log(readFileSync(file, 'utf8'));\n", 0),
                (f"console.log(readFileSync(process.env.MEMBERS || {beside}));\n", 0),
                (f"export const load = (file) => readFileSync(file ?? {beside});\n", 2),
                (f"console.log(readFileSync({beside}), process.argv[2]);\n", 2)):
            with self.subTest(source=source):
                self.setUp()
                files = {"tools/load.mjs": start + source}, {"tools/members.csv": "a,b\n"}
                if line:
                    self.case({}, *files, ("tools/members.csv", "untracked", "tools/load.mjs", line))
                else:
                    self.noted({}, *files, ("tools/members.csv", "ambiguous"))


class EnvironmentTests(NoteTests):
    """Settings that are loaded only where an environment variable says so."""

    HEAD = {"shelter/__init__.py": "", "shelter/settings/base.py": "DEBUG = True\n", "shelter/settings/production.py": "DEBUG = False\n"}
    SWITCH = ("import os\n\nfrom .base import *\n\nif os.environ.get('SHELTER_ENV') == 'production':\n    from .production import *\n"
              "elif os.environ.get('SHELTER_ENV') == 'staging':\n    from .staging import *\nelse:\n    from .development import *\n")

    def settings(self, name, expected=None):
        """Forget one of the settings. `expected` is the line of a warning. Without it there is a note."""
        head = {**self.HEAD, "shelter/settings/staging.py": "x = 1\n", "shelter/settings/development.py": "x = 1\n"}
        path = f"shelter/settings/{name}.py"
        head.pop(path)
        files = {"shelter/settings/__init__.py": self.SWITCH}, {path: "x = 1\n"}
        if expected:
            self.case(head, *files, (path, "untracked", "shelter/settings/__init__.py", expected))
        else:
            self.noted(head, *files, (path, "optional"))

    def test_settings_for_one_environment(self):
        for name in ("production", "staging"):
            with self.subTest(name=name):
                self.setUp()
                self.settings(name)
        self.assertIn("only some environments use it", self.report()["notes"][0]["detail"])

    def test_settings_for_all_other_environments(self):
        self.settings("development", 10)

    def test_settings_that_git_had_or_that_were_announced(self):
        path = "shelter/settings/production.py"
        source = {"shelter/settings/__init__.py": "import os\n\nif os.getenv('ENV') == 'production':\n    from .production import *\n"}
        self.case({**self.HEAD, **source}, {path: None}, {}, (path, "broken", "shelter/settings/__init__.py", 4))
        self.setUp()
        self.commit({"shelter/__init__.py": ""})
        self.stage(source)
        self.write({path: "x = 1\n"})
        self.git("add", "-N", path)
        self.assertEqual(self.warnings(), [(path, "intent-to-add", "shelter/settings/__init__.py", 4)])

    def test_switch_in_other_code(self):
        self.case({"shelter/__init__.py": "", "shelter/memory.py": "class Cache:\n    pass\n"},
                  {"shelter/cache.py": "import os\n\nif os.environ.get('CACHE') == 'redis':\n    from .redis_cache import Cache\n"
                                       "else:\n    from .memory import Cache\n"},
                  {"shelter/redis_cache.py": "class Cache:\n    pass\n"}, ("shelter/redis_cache.py", "untracked", "shelter/cache.py", 4))


if __name__ == "__main__":
    unittest.main()
