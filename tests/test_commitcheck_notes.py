"""What is missing from a commit for a reason, or is supplied in another way: no warning, at most a note."""
import re
import unittest
from unittest import mock

from test_commitcheck_references import CLIENT, CLIENT_PAGES, ReferenceTests
import commitcheck
import pyimports
import supply


READER = "import json\nfrom pathlib import Path\n\nRATES = json.loads((Path(__file__).parent / 'rates.json').read_text())\n"


class NoteTests(ReferenceTests):
    def noted(self, head, stage, work, *notes):
        """No warning, and these (path, state) notes."""
        self.case(head, stage, work)
        self.assertEqual(self.notes(), list(notes))


class SuppliedFileTests(NoteTests):
    def test_file_that_another_file_makes(self):
        for name, text in (
                ("fetch.py", "from pathlib import Path\n\n(Path(__file__).parent / 'shop' / 'rates.json').write_text('{}')\n"),
                ("fetch.py", "def fetch(url):\n    open('shop/rates.json', 'w').write(get(url))\n"),
                ("fetch.py", "from shop import fetch\n\nfetch.save('shop/rates.json')\n"),
                ("fetch.js", "const fs = require('fs');\nconst path = require('path');\n"
                             "fs.writeFileSync(path.join(__dirname, 'shop', 'rates.json'), '{}');\n"),
                ("Makefile", "shop/rates.json: fetch.sh\n\t./fetch.sh\n"), ("Makefile", "all:\n\t./fetch.sh > shop/rates.json\n"),
                ("Makefile", "clean:\n\trm -f shop/rates.json\n"),
                ("fetch.sh", "#!/bin/sh\ncurl -s -o shop/rates.json \"$URL\"\n"), ("fetch.sh", "cp defaults.json shop/rates.json\n"),
                ("package.json", '{"scripts": {"rates": "node fetch.js --out=shop/rates.json"}}\n'),
                ("fetch.py", "import os\n\nos.system('curl -o shop/rates.json ' + URL)\n"),
                ("fetch.py", "import subprocess\n\nsubprocess.run(['curl', '-s', '-o',\n                'shop/rates.json', URL], check=True)\n"),
                ("fetch.js", "const { execSync } = require('child_process');\nexecSync(`curl ${url} > shop/rates.json`);\n"),
                ("fetch.js", "const { spawnSync } = require('child_process');\nspawnSync('cp', ['defaults.json', 'shop/rates.json']);\n"),
                (".github/workflows/test.yml", "jobs:\n  test:\n    steps:\n      - run: ./fetch.sh > shop/rates.json\n")):
            with self.subTest(name=name, text=text):
                self.setUp()
                self.noted({name: text}, {"shop/load.py": READER}, {"shop/rates.json": "{}\n"}, ("shop/rates.json", "ambiguous"))

    def test_file_that_a_command_in_its_reader_makes(self):
        for command in ("os.system('curl -o shop/rates.json ' + URL)\n", "subprocess.run(['cp', 'defaults.json', 'shop/rates.json'])\n"):
            with self.subTest(command=command):
                self.setUp()
                self.noted({}, {"shop/load.py": "import os\nimport subprocess\n\n" + command + READER}, {"shop/rates.json": "{}\n"},
                           ("shop/rates.json", "ambiguous"))

    def test_command_words_that_are_no_command(self):
        reads = "open(os.path.join(os.path.dirname(__file__), 'words.ini'))"
        for name, before, source in (
                ("load.py", "import configparser\nimport os\n\ncp = configparser.ConfigParser()\n", f"cp.read_file({reads})\n"),
                ("load.py", "import os\n\n", f"for ln in {reads}:\n    print(ln)\n"),
                ("load.py", "import os\n\n# Do not touch this by hand.\n", f"TEXT = {reads}.read()\n"),
                ("load.py", "import os\n\n\ndef load():\n    '''Nobody has to touch words.ini'''\n", f"    return {reads}\n"),
                ("load.js", "const fs = require('fs')\nconst path = require('path')\nconst cp = require('child_process')\n",
                 "fs.readFileSync(path.join(__dirname, 'words.ini'))\n"),
                ("load.js", "const fs = require('fs')\nconst path = require('path')\n// rm words.ini\n",
                 "fs.readFileSync(path.join(__dirname, 'words.ini'))\n"),
                ("load.py", "import os\nimport subprocess\n\nsubprocess.run(['cp', 'words.ini', os.environ['TARGET']])\n", f"{reads}\n")):
            with self.subTest(before=before, source=source):
                self.setUp()
                self.case({}, {name: before + source}, {"words.ini": "x\n"}, ("words.ini", "untracked", name, before.count("\n") + 1))
        for command in ("os.system('cp ' + base + ' words.ini')", "subprocess.run(['cp', base, os.path.join(HERE, 'words.ini')])",
                        "os.system(f'''\n    curl {URL} \\\n      -o words.ini\n''')", "session.run('cp', 'base.ini', 'words.ini')"):
            with self.subTest(command=command):
                self.setUp()
                self.noted({"make.py": f"import os\nimport subprocess\n\n{command}\n"}, {"load.py": f"import os\n\n{reads}\n"},
                           {"words.ini": "x\n"}, ("words.ini", "ambiguous"))

    def test_file_that_another_file_only_reads_or_mentions(self):
        for name, text in (
                ("tests/test_load.py", "import json\nfrom pathlib import Path\n\nROOT = Path(__file__).parents[1]\n"
                                       "RATES = json.loads((ROOT / 'shop' / 'rates.json').read_text())\n"),
                ("fetch.py", "from pathlib import Path\n\n(Path(__file__).parent / 'old' / 'rates.json').write_text('{}')\n"),
                ("setup.py", "from setuptools import setup\n\nsetup(name='shop', package_data={'shop': ['rates.json']})\n"),
                ("tests/test_shop.py", "from pathlib import Path\n\n\ndef test_rates_are_there():\n"
                                       "    assert (Path(__file__).parents[1] / 'shop' / 'rates.json').is_file()\n"),
                ("Makefile", "check:\n\tjq . shop/rates.json\n"), ("README.md", "Put prices in shop/rates.json.\n"),
                ("send.sh", "#!/bin/sh\nscp shop/rates.json web:/srv/\n"), ("setup.sh", "pip install -r shop/rates.json\n"),
                ("send.py", "import subprocess\n\nsubprocess.run(['scp', 'shop/rates.json', 'web:/srv/'])\n"),
                ("Dockerfile", "COPY shop/rates.json /app/\n")):
            with self.subTest(name=name):
                self.setUp()
                self.case({name: text}, {"shop/load.py": READER}, {"shop/rates.json": "{}\n"},
                          ("shop/rates.json", "untracked", "shop/load.py", 4))

    def test_folder_that_another_file_fills(self):
        reader, data = {"load.py": READER.replace("'rates.json'", "'data' / 'rates.json'")}, {"data/rates.json": "{}\n"}
        for name, text in (
                ("fetch.py", "import zipfile\nfrom pathlib import Path\n\n"
                             "zipfile.ZipFile('rates.zip').extractall(Path(__file__).parent / 'data')\n"),
                ("fetch.py", "import os\n\nos.makedirs('data', exist_ok=True)\nfor year in years():\n    save(f'data/{year}.json')\n"),
                ("fetch.js", "const fs = require('fs');\nfs.mkdirSync(__dirname + '/data', { recursive: true });\n"),
                ("fetch.js", "const fs = require('fs');\nfs.mkdirSync('data', { recursive: true });\n"),
                ("fetch.sh", "#!/bin/sh\nunzip -o rates.zip -d data\n"), ("Makefile", "rates:\n\tmkdir -p data\n\t./fetch.sh\n"),
                ("Makefile", "clean:\n\trm -rf build data\n"), ("package.json", '{"scripts": {"clean": "rimraf data"}}\n'),
                (".github/workflows/test.yml", "jobs:\n  test:\n    steps:\n      - run: tar -xzf rates.tgz -C ./data\n")):
            with self.subTest(name=name, text=text):
                self.setUp()
                self.noted({name: text}, reader, data, ("data/rates.json", "ambiguous"))
        makes = "import os\n\nos.makedirs('data', exist_ok=True)\n"
        for head in ({"check.py": "import os\n\nprint(os.listdir('data'))\n"}, {"check.sh": "#!/bin/sh\nls data\n"},
                     {"admin.py": "client.save('data', 1)\n"}, {"test_a.py": "def test_a(tmp_path):\n    (tmp_path / 'x').write_text('data')\n"},
                     {"check.py": "from pathlib import Path\n\nreport(Path(__file__).parent / 'data')\n"},
                     {"fetch.py": makes, "data/units.json": "{}\n"}, {"fetch.py": makes.replace("data", "old/data")}):
            with self.subTest(head=head):
                self.setUp()
                self.case(head, reader, data, ("data/rates.json", "untracked", "load.py", 4))

    def test_requirements_that_a_script_installs(self):
        self.case({".github/workflows/test.yml": "jobs:\n  test:\n    steps:\n      - run: pip install -r requirements.txt\n"},
                  {"setup.py": "from pathlib import Path\n\nfrom setuptools import setup\n\n"
                               "setup(install_requires=(Path(__file__).parent / 'requirements.txt').read_text().split())\n"},
                  {"requirements.txt": "flask\n"}, ("requirements.txt", "untracked", "setup.py", 5))

    def test_file_with_a_committed_example(self):
        for example in ("rates.example.json", "rates.json.example", "rates.sample.json", "example.rates.json",
                        "rates-template.json", "rates.json.dist"):
            with self.subTest(example=example):
                self.setUp()
                self.noted({"shop/" + example: "{}\n"}, {"shop/load.py": READER}, {"shop/rates.json": "{}\n"},
                           ("shop/rates.json", "ambiguous"))
        self.setUp()
        self.noted({"shop/__init__.py": "", "shop/local.example.py": "KEY = ''\n"}, {"shop/main.py": "from shop.local import KEY\n"},
                   {"shop/local.py": "KEY = 'x'\n"}, ("shop/local.py", "ambiguous"))
        self.setUp()
        self.noted({"config.example.js": "module.exports = {};\n"}, {"main.js": "const config = require('./config');\n"},
                   {"config.js": "module.exports = {};\n"}, ("config.js", "ambiguous"))

    def test_module_named_like_an_example(self):
        for other in ("dist_utils.py", "template_utils.py", "default_utils.py", "utils_template.py", "sample_utils.py",
                      "example_utils.py", "template.py", "default.py", "sample.py", "example.py", "utils_examples.py"):
            with self.subTest(other=other):
                self.setUp()
                self.case({"shop/" + other: "x = 1\n"}, {"shop/main.py": "from .utils import x\n"}, {"shop/utils.py": "x = 1\n"},
                          ("shop/utils.py", "untracked", "shop/main.py", 1))
        for other, name in (("default-options.ts", "options.ts"), ("options-default.ts", "options.ts"),
                            ("button.example.tsx", "button.tsx"), ("Button-example.jsx", "Button.jsx")):
            with self.subTest(other=other):
                self.setUp()
                self.case({"src/" + other: "export const a = 1;\n"}, {"src/main.ts": f"import {{ a }} from './{name.partition('.')[0]}';\n"},
                          {"src/" + name: "export const a = 1;\n"}, ("src/" + name, "untracked", "src/main.ts", 1))
        for other, name in (("appConfig-example.ts", "appConfig.ts"), ("firebase.example.js", "firebase.js"),
                            ("firebase-example.js", "firebase.js"), ("Firebase.example.js", "Firebase.js"),
                            ("Constants.sample.js", "Constants.js")):
            with self.subTest(other=other):
                self.setUp()
                self.noted({"src/" + other: "export const a = 1;\n"}, {"src/main.ts": f"import {{ a }} from './{name.partition('.')[0]}';\n"},
                           {"src/" + name: "export const a = 1;\n"}, ("src/" + name, "ambiguous"))
        for example in ("default_config.py", "config_default.py", "sample_config.py", "config.dist.py", "private_example.py",
                        "constants_example.py", "login_example.py", "my_info_example.py", "params_sample.py", "utils_example.py"):
            name = re.sub("_?(?:default|sample|example|[.]dist)_?", "", example)
            with self.subTest(example=example):
                self.setUp()
                self.noted({"shop/" + example: "x = 1\n"}, {"shop/main.py": f"from .{name[:-3]} import x\n"}, {"shop/" + name: "x = 1\n"},
                           ("shop/" + name, "ambiguous"))

    def test_names_that_are_usually_private(self):
        both = ("api_key.txt", "apikey.txt", "creds.json", "service_account.json", "serviceAccountKey.json", "gcp-key.json",
                "shop-firebase-adminsdk-x1.json", "id_rsa", "kubeconfig", ".netrc", ".pgpass", ".htpasswd", ".npmrc",
                "server.crt", "jwt.key.pub", "config.local.json", "config.local.js", "local_settings.py", "settings_local.py",
                "secrets.py", "credentials.js", "apiKeys.ts")
        read = ("auth.json", "oauth.json", "cookies.txt", "storageState.json", "keys.json", "token.json", ".env", "vault.yml",
                "login.json")
        other = ("auth.sql", "keys.csv", "sessions.sql", "monkey.json", "locale.json", "author.txt", "environment.yml", "env.js",
                 "setup-env.js", "check-env.ts", "rotate-secrets.js", "local-server.js", "local.py", "token.template.html",
                 "password_reset.html", "tokens.css", "secret_store.py")
        for name in (*both, *read, *other):
            with self.subTest(name=name):
                self.assertEqual((supply.is_private("conf/" + name, False), supply.is_private("conf/" + name, True)),
                                 (name not in other, name in both))
        self.noted({}, {"load.py": READER.replace("rates.json", "api-key.txt")}, {"api-key.txt": "x\n"}, ("api-key.txt", "private"))
        self.setUp()
        self.noted({}, {"load.js": "const key = require('./serviceAccountKey.json');\n"}, {"serviceAccountKey.json": "{}\n"},
                   ("serviceAccountKey.json", "private"))
        self.setUp()
        self.noted({}, {"load.js": "const credentials = require('./credentials.json');\ncredentials.forEach(login);\n"},
                   {"credentials.json": "[]\n"}, ("credentials.json", "private"))

    def test_private_file_that_the_commit_removes(self):
        for name, script, source in (
                ("api-key.txt", "load.py", READER.replace("rates.json", "api-key.txt")),
                ("credentials.py", "main.py", "from credentials import TOKEN\n")):
            with self.subTest(name=name):
                self.setUp()
                self.noted({name: "TOKEN = 1\n", script: source}, {name: None}, {}, (name, "private"))

    def test_code_with_a_private_name(self):
        for path, text, script, source in (
                ("shop/credentials.py", "class Credentials:\n    pass\n", "shop/main.py",
                 "from .credentials import Credentials\n"),
                ("shop/api_key.py", "def rotate():\n    pass\n", "shop/main.py", "from .api_key import rotate\n\nrotate()\n"),
                ("shop/secrets.py", "def read():\n    pass\n", "shop/main.py", "from . import secrets\n\nsecrets.read()\n"),
                ("src/Password.jsx", "export default () => null;\n", "src/main.js", "import Password from './Password.jsx';\n"),
                ("src/password.ts", "export const hash = (a: string) => a;\n", "src/main.ts",
                 "import { hash } from './password';\nhash('a');\n"),
                ("src/password.ts", "export const schema = {};\n", "src/main.ts",
                 "import { schema } from './password';\nvalidate(schema);\n")):
            with self.subTest(path=path):
                self.setUp()
                self.case({"shop/__init__.py": ""}, {script: source}, {path: text}, (path, "untracked", script, 1))
        for source in ("from .credentials import TOKEN\n", "from .credentials import user, token\n\nlogin(user, token)\n",
                       "from . import credentials\n\nlogin(credentials.user)\n"):
            with self.subTest(source=source):
                self.setUp()
                self.noted({"shop/__init__.py": ""}, {"shop/main.py": source}, {"shop/credentials.py": "TOKEN = user = token = 1\n"},
                           ("shop/credentials.py", "private"))

    def test_private_module_that_is_used_like_code(self):
        for name, source in (
                ("credentials", "from .credentials import Credentials\n\n\ndef login(user: Credentials):\n    return user.name\n"),
                ("credentials", "from .credentials import Credentials\n\n\ndef load() -> 'list[int]':\n    return [Credentials()]\n"),
                ("credentials", "from .credentials import Credentials\n\n\nclass Token(Credentials):\n    pass\n"),
                ("credentials", "from .credentials import Credentials\n\nprint(isinstance(1, (int, Credentials)))\n"),
                ("credentials", "from .credentials import Missing\n\ntry:\n    login()\nexcept Missing:\n    pass\n"),
                ("credentials", "from . import credentials\n\n\ndef login(user: credentials.Credentials):\n    return user\n"),
                ("api_key", "from .api_key import ApiKey\n\nprint(ApiKey.objects.get(pk=1))\n"),
                ("api_key", "from .api_key import required\n\n\n@required\ndef index():\n    return 1\n"),
                ("secrets", "from .secrets import read as load\n\nload()\n"),
                ("secrets", "import shop.secrets\n\nshop.secrets.read()\n"),
                ("secrets", "import shop.secrets as s\n\ns.read()\n")):
            with self.subTest(source=source):
                self.setUp()
                self.case({"shop/__init__.py": ""}, {"shop/main.py": source}, {f"shop/{name}.py": "x = 1\n"},
                          (f"shop/{name}.py", "untracked", "shop/main.py", 1))
        for name, script, source in (
                ("ApiKeys.js", "App.js", "import ApiKeys from './ApiKeys';\n\nexport default () => <ApiKeys all />;\n"),
                ("ApiKeys.js", "App.js", "const ApiKeys = lazy(() => import('./ApiKeys'));\n"),
                ("ApiKeys.js", "index.js", "export { default } from './ApiKeys';\n"),
                ("Credentials.js", "main.js", "const Credentials = require('./Credentials');\nlogin(new Credentials('a'));\n"),
                ("Credentials.js", "main.js", "import Base from './Credentials';\nclass Token extends Base {}\n"),
                ("secrets.js", "main.js", "const secrets = require('./secrets');\nsecrets.load();\n"),
                ("secrets.js", "main.js", "const { load: read } = require('./secrets');\nread();\n"),
                ("secrets.js", "main.js", "const read = require('./secrets').load;\nread();\n"),
                ("secrets.js", "main.js", "require('./secrets')(app);\n"),
                ("secrets.js", "main.js", "require('./secrets').load();\n"),
                ("credentials.ts", "main.ts", "import { Credentials } from './credentials';\nexport const load = (a: string, b: Credentials) => b;\n"),
                ("credentials.ts", "main.ts", "import { Credentials } from './credentials';\nexport async function load(): Promise<Credentials[]> {\n  return [];\n}\n"),
                ("credentials.ts", "main.ts", "import type { Credentials } from './credentials';\n"),
                ("credentials.ts", "index.ts", "export { Credentials } from './credentials';\n")):
            with self.subTest(source=source):
                self.setUp()
                self.case({}, {"src/" + script: source}, {"src/" + name: "x;\n"}, ("src/" + name, "untracked", "src/" + script, 1))

    def test_private_module_that_is_only_read(self):
        for source in ("from credentials import USER\n\ncredentials = login(USER)\nprint(credentials.to_json())\n",
                       "from credentials import UserName, PassWord\n\nlogin(UserName, PassWord.strip())\n",
                       "from credentials import Config\n\nlogin(Config.user, Config.password)\n",
                       "from credentials import user\n\n\ndef greet(name):\n    \"\"\"Greet user (str) or credentials.user (any).\"\"\"\n    print(name, user)\n",
                       "from credentials import TOKEN\n\n# TOKEN (from @BotFather) opens the bot, see credentials.load().\nrun(TOKEN)\n",
                       "from credentials import credentials\n\nlogin(credentials.get('user'), credentials['password'])\n",
                       "import credentials\n\nlogin(credentials.user.strip())\n"):
            with self.subTest(source=source):
                self.setUp()
                self.noted({}, {"app.py": source}, {"credentials.py": "x = 1\n"}, ("credentials.py", "private"))
        self.setUp()
        self.noted({}, {"app/auth.py": "import secrets\nfrom .secrets import API_KEY\n\nprint(API_KEY + secrets.token_hex(16))\n"},
                   {"app/secrets.py": "API_KEY = 'x'\n"}, ("app/secrets.py", "private"))
        for name, source in (
                ("Secrets.js", "import { API_KEY } from './Secrets';\nfetch(API_KEY);\n"),
                ("ApiKeys.js", "import ApiKeys from './ApiKeys';\n// ApiKeys(user) and <ApiKeys /> would be code.\nfetch(ApiKeys.maps);\n"),
                ("Credentials.ts", "import Credentials from './Credentials';\nlogin({ user: Credentials, all: 'Credentials()' });\n"),
                ("credentials.js", "const credentials = require('./credentials');\nif (credentials.hasOwnProperty('user')) login(credentials.user);\n"),
                ("credentials.js", "const { ClientId, ClientSecret } = require('./credentials');\nlogin(ClientId, ClientSecret);\n"),
                ("credentials.js", "import { user } from './credentials';\nconst a = { user: 1, login(b) { return b.user(user); } };\n"),
                ("secrets.js", "import * as secrets from './secrets';\nfetch(secrets.url.trim());\n")):
            with self.subTest(source=source):
                self.setUp()
                self.noted({}, {"src/main.js": source}, {"src/" + name: "x;\n"}, ("src/" + name, "private"))

    def test_ignore_rules_are_read_only_for_a_reason(self):
        with mock.patch.object(commitcheck._Snapshot, "exempts", side_effect=AssertionError):
            self.case({}, {"load.py": READER}, {"rates.json": "{}\n"}, ("rates.json", "untracked", "load.py", 4))

    def test_ignore_rules_are_read_once_for_a_file(self):
        self.commit({"README": "x\n"})
        self.write({"api-key.txt": "x\n"})
        self.stage({f"load{i}.py": READER.replace("rates.json", "api-key.txt") for i in range(3)})
        with mock.patch.object(commitcheck, "_git", wraps=commitcheck._git) as git:
            self.assertEqual(len(commitcheck.check(self.root)["notes"]), 3)
        self.assertEqual(sum("check-ignore" in call.args for call in git.call_args_list), 1)

    def test_file_that_an_ignore_rule_exempts_by_name(self):
        script, path = {"main.js": "const team = require('./team.local');\n"}, "team.local.js"
        self.case({".gitignore": "*.local.js\n!team.local.js\n"}, script, {path: "1\n"}, (path, "untracked", "main.js", 1))
        self.setUp()
        self.noted({".gitignore": "/*\n!/*.js\n"}, script, {path: "1\n"}, (path, "private"))
        self.setUp()
        self.case({"shop/.gitignore": "*.json\n!/rates.json\n", "Makefile": "shop/rates.json: fetch.sh\n\t./fetch.sh\n"},
                  {"shop/load.py": READER}, {"shop/rates.json": "{}\n"}, ("shop/rates.json", "untracked", "shop/load.py", 4))

    def test_files_that_programs_leave_behind(self):
        for name in ("server.log", "server.pid", "libfast.so", "cache.sqlite3", "state.lock", "BUILD_ID", "build-info.json"):
            with self.subTest(name=name):
                self.setUp()
                self.noted({}, {"load.py": READER.replace("rates.json", name)}, {name: "x\n"}, (name, "ambiguous"))

    def test_caller_that_handles_a_missing_file(self):
        load = "import json\nfrom pathlib import Path\n\n\ndef load():\n    return json.loads(Path(__file__).with_name('rates.json').read_text())\n"
        main = "from shop import rates\n\ntry:\n    RATES = rates.load()\nexcept %s:\n    RATES = {}\n"
        script = "const fs = require('fs');\nconst path = require('path');\nexports.load = () => fs.readFileSync(path.join(__dirname, 'rates.json'));\n"
        for name, text, caller, source in (
                ("shop/rates.py", load, "shop/main.py", main % "FileNotFoundError"),
                ("shop/rates.js", script, "shop/main.js", "const rates = require('./rates');\ntry {\n  rates.load();\n} catch (e) {\n"
                                                          "  if (e.code !== 'ENOENT') throw e;\n}\n")):
            with self.subTest(name=name):
                self.setUp()
                self.noted({"shop/__init__.py": "", caller: source}, {name: text}, {"shop/rates.json": "{}\n"},
                           ("shop/rates.json", "ambiguous"))
        store = load.replace("def load():\n", "class Rates:\n    def load(self):\n    ")
        self.setUp()
        self.noted({"shop/__init__.py": "", "shop/main.py": "from shop.rates import Rates\n\nrates = Rates()\ntry:\n    print(rates.load())\n"
                                                            "except FileNotFoundError:\n    print('no prices')\n"},
                   {"shop/rates.py": store}, {"shop/rates.json": "{}\n"}, ("shop/rates.json", "ambiguous"))
        for source in (main % "ValueError", "from shop import rates\n\nif not rates.load():\n    raise OSError('no prices')\n",
                       main.replace("from shop", "from market") % "OSError",
                       "from shop import rates\n\nRATES = rates.load()\ntry:\n    print(open('x'))\nexcept OSError:\n    pass\n"):
            with self.subTest(source=source):
                self.setUp()
                self.case({"shop/__init__.py": "", "shop/main.py": source,
                           "shop/other.py": "try:\n    open('x')\nexcept FileNotFoundError:\n    pass\n"},
                          {"shop/rates.py": load}, {"shop/rates.json": "{}\n"}, ("shop/rates.json", "untracked", "shop/rates.py", 6))

    def test_reader_that_is_part_of_the_project(self):
        source = ("from pathlib import Path\n\nfrom shop.files import load_rates\n\n"
                  "RATES = load_rates(Path(__file__).with_name('rates.json'))\n")
        self.noted({"shop/__init__.py": "", "shop/files.py": "def load_rates(path):\n    return path.exists()\n"},
                   {"shop/main.py": source}, {"shop/rates.json": "{}\n"}, ("shop/rates.json", "ambiguous"))
        self.setUp()
        self.case({}, {"shop/main.py": source.replace("shop.files", "ratelib")}, {"shop/rates.json": "{}\n"},
                  ("shop/rates.json", "untracked", "shop/main.py", 5))

    def test_reader_moved_to_a_new_file(self):
        self.commit({"shop/main.py": READER, "README": "x\n"})
        self.write({"shop/rates.json": "{}\n"})
        self.stage({"shop/main.py": "from shop.load import RATES\n", "shop/load.py": "# Rates\n" + READER})
        self.assertEqual((self.warnings(), self.notes()), ([], [("shop/rates.json", "already-missing")]))

    def test_script_beside_the_one_that_starts_it(self):
        source = "import subprocess\n\nsubprocess.run(['python', 'predict.py'])\n"
        self.case({"server/predict.py": "print(1)\n"}, {"server/main.py": source}, {"predict.py": "print(2)\n"})
        self.setUp()
        self.case({}, {"server/main.py": source}, {"server/predict.py": "print(1)\n"},
                  ("server/predict.py", "untracked", "server/main.py", 3))

    def test_script_started_from_a_temporary_folder(self):
        self.noted({"conftest.py": "import pytest\n\n\n@pytest.fixture(autouse=True)\ndef folder(tmp_path, monkeypatch):\n"
                                   "    monkeypatch.chdir(tmp_path)\n"},
                   {"test_run.py": "import subprocess\n\n\ndef test_run():\n    subprocess.run(['python', 'job.py'])\n"},
                   {"job.py": "print(1)\n"}, ("job.py", "ambiguous"))

    def test_resource_of_an_application(self):
        source = "from flask import current_app\n\n\ndef create():\n    with current_app.open_resource('schema.sql') as f:\n        return f.read()\n"
        self.case({"shop/__init__.py": ""}, {"shop/stock/db.py": source}, {"shop/schema.sql": "x\n"},
                  ("shop/schema.sql", "untracked", "shop/stock/db.py", 5))


class BuiltFileTests(NoteTests):
    TSCONFIG = {"tsconfig.json": '{"compilerOptions": {"outDir": "lib"}}\n', "src/index.ts": "export const a = 1;\n"}

    def test_entry_that_a_compiler_writes(self):
        self.noted(self.TSCONFIG, {"package.json": '{"main": "lib/index.js", "types": "lib/index.d.ts"}\n'},
                   {"lib/index.js": "x\n", "lib/index.d.ts": "x\n"}, ("lib/index.d.ts", "ambiguous"), ("lib/index.js", "ambiguous"))

    def test_folder_that_is_usually_output(self):
        for folder in ("lib", "es", "esm", "cjs", "umd", "types"):
            with self.subTest(folder=folder):
                self.setUp()
                path = folder + "/main.js"
                self.noted({"src/index.js": "export const a = 1;\n"}, {"package.json": '{"main": "%s"}\n' % path}, {path: "x\n"},
                           (path, "ambiguous"))
                self.setUp()
                self.case({"index.js": "export const a = 1;\n"}, {"package.json": '{"main": "%s"}\n' % path}, {path: "x\n"},
                          (path, "untracked", "package.json", 1))

    def test_folder_with_committed_scripts_is_no_output(self):
        self.case({"src/index.js": "x;\n", "lib/a.js": "x;\n"}, {"package.json": '{"main": "lib/b.js"}\n'}, {"lib/b.js": "x\n"},
                  ("lib/b.js", "untracked", "package.json", 1))

    def test_bundle_beside_the_manifest(self):
        for head, script in (({}, '"scripts": {"build": "esbuild src/a.js --bundle --outfile=index.js"}, '),
                             ({"rollup.config.js": "export default { input: 'src/a.js', output: { file: 'index.js' } };\n"}, "")):
            with self.subTest(head=head):
                self.setUp()
                self.noted({"src/a.js": "x;\n", **head}, {"package.json": '{%s"main": "index.js"}\n' % script}, {"index.js": "x\n"},
                           ("index.js", "ambiguous"))

    def test_command_that_builds_first(self):
        reads = "fs.readFileSync(path.join(__dirname, 'public', 'app.js'));\n"
        before = "const fs = require('fs');\nconst path = require('path');\nconst { execSync } = require('child_process');\n"
        python = "import subprocess\nfrom pathlib import Path\n\nsubprocess.run(%s, check=True)\nprint(Path(__file__).with_name('app.js').read_text())\n"
        for name, text, path in (("size.js", before + "execSync('npm run build');\n" + reads, "public/app.js"),
                                 ("size.js", before + "execSync('npx webpack --mode production');\n" + reads, "public/app.js"),
                                 ("size.py", python % "['npm', 'run', 'build']", "app.js"),
                                 ("size.py", python % "'make app', shell=True", "app.js")):
            with self.subTest(text=text):
                self.setUp()
                self.noted({}, {name: text}, {path: "x\n"}, (path, "ambiguous"))
        self.setUp()
        self.noted({}, {"smoke.js": before + "execSync('npm run build');\nrequire(path.join(__dirname, 'public', 'app.js'));\n"},
                   {"public/app.js": "x\n"}, ("public/app.js", "optional"))
        for name, text, path, line in (("size.js", before + "execSync('git log -1');\n" + reads, "public/app.js", 5),
                                       ("size.py", python % "['git', 'log', '-1']", "app.js", 5)):
            with self.subTest(text=text):
                self.setUp()
                self.case({}, {name: text}, {path: "x\n"}, (path, "untracked", name, line))

    def test_folder_that_a_bundler_writes_to(self):
        for config in ("module.exports = { entry: './src/a.js', output: { path: path.join(__dirname, 'public/assets') } };\n",
                       "const { resolve } = require('path');\nmodule.exports = (env) => ({ output: { path: resolve(__dirname, 'public') } });\n"):
            with self.subTest(config=config):
                self.setUp()
                self.noted({"webpack.config.js": "const path = require('path');\n" + config, "src/a.js": "x;\n"},
                           {"server.js": "const fs = require('fs');\nconst path = require('path');\n"
                                         "fs.readFileSync(path.join(__dirname, 'public/assets/manifest.json'));\n"},
                           {"public/assets/manifest.json": "{}\n"}, ("public/assets/manifest.json", "ambiguous"))

    def test_configuration_that_a_framework_writes(self):
        self.noted({}, {"tsconfig.json": '{"extends": "./.svelte-kit/tsconfig.json"}\n'}, {".svelte-kit/tsconfig.json": "{}\n"},
                   (".svelte-kit/tsconfig.json", "ambiguous"))

    def test_import_of_a_build(self):
        self.noted({"source/app.ts": "export const run = () => 1;\n"}, {"bin/cli.js": "require('../dist/app.js').run();\n"},
                   {"dist/app.js": "x\n"}, ("dist/app.js", "ambiguous"))
        self.setUp()
        self.case({"dist/a.js": "x\n"}, {"bin/cli.js": "require('../dist/app.js').run();\n"}, {"dist/app.js": "x\n"},
                  ("dist/app.js", "untracked", "bin/cli.js", 1))

    def test_style_sheet_built_by_a_workspace_package(self):
        self.noted({"package.json": '{"workspaces": ["packages/*"]}\n', "packages/ui/src/index.ts": "x;\n",
                    "packages/ui/package.json": '{"name": "@acme/ui", "exports": {"./styles.css": "./lib/styles.css"}}\n'},
                   {"app.js": "import '@acme/ui/styles.css';\n"}, {"packages/ui/lib/styles.css": "x\n"},
                   ("packages/ui/lib/styles.css", "ambiguous"))


class RemovedFileTests(NoteTests):
    def test_generated_module_that_leaves_git(self):
        self.noted({"shop/__init__.py": "from ._version import __version__\n", "shop/_version.py": "__version__ = '1'\n"},
                   {"shop/_version.py": None, ".gitignore": "shop/_version.py\n"}, {}, ("shop/_version.py", "ambiguous"))

    def test_old_build_beside_a_removed_source(self):
        use = "import { ApiStack } from '../lib/api-stack';\nnew ApiStack();\n"
        head = {".gitignore": "*.js\n", "lib/api-stack.ts": "export class ApiStack {}\n", "bin/app.ts": use}
        stage = {"lib/api-stack.ts": None, "lib/rest-stack.ts": "export class RestStack {}\n"}
        self.case(head, stage, {"lib/api-stack.js": "x\n"}, ("lib/api-stack.ts", "broken", "bin/app.ts", 1))
        self.setUp()
        self.case(head, stage, {"lib/api-stack.js": "x\n", "bin/app.ts": use.replace("Api", "Rest").replace("api", "rest")},
                  ("bin/app.ts", "unstaged", "bin/app.ts", 1))

    def test_source_removed_from_a_workspace_package(self):
        head = {"package.json": '{"workspaces": ["packages/*", "apps/*"]}\n', ".gitignore": "dist/\n",
                "packages/ui/package.json": '{"name": "@acme/ui", "main": "dist/index.js"}\n',
                "packages/ui/src/index.ts": "export const a = 1;\n", "packages/ui/src/button.ts": "export const Button = 1;\n",
                "apps/web/page.ts": "import { Button } from '@acme/ui/src/button';\n"}
        self.case(head, {"packages/ui/src/button.ts": None}, {}, ("packages/ui/src/button.ts", "broken", "apps/web/page.ts", 1))


class GuardedImportTests(NoteTests):
    def test_question_before_an_import(self):
        for source in ("import os\n\nif os.path.exists('shop/local.py'):\n    from shop.local import *\n",
                       "from importlib.util import find_spec\n\nif find_spec('shop.local'):\n    from shop import local\n",
                       "from pathlib import Path\n\nLOCAL = Path(__file__).with_name('local.py').is_file()\nif LOCAL:\n"
                       "    from shop.local import x\n",
                       "import sys\nfrom unittest import mock\n\nsys.modules['shop.local'] = mock.Mock()\nimport shop.local\n",
                       "import sys\nfrom unittest import mock\n\nsys.modules['shop.local'] = mock.Mock()\nfrom shop import local\n"
                       "print(local.x)\n",
                       "import pytest\n\npytest.importorskip('shop.local')\nfrom shop.local import x\n",
                       "from django.conf import settings\n\nif 'shop.local' in settings.INSTALLED_APPS:\n    import shop.local\n"):
            with self.subTest(source=source):
                self.setUp()
                self.noted({"shop/__init__.py": ""}, {"shop/settings.py": source}, {"shop/local.py": "x = 1\n"},
                           ("shop/local.py", "optional"))

    def test_import_that_falls_back_on_the_same_file(self):
        package, utils = {"shop/__init__.py": "", "README": "x\n"}, {"shop/utils.py": "def total():\n    return 1\n"}
        for first, second in (("from .utils import total", "from utils import total"), ("from . import utils", "import utils"),
                              ("from shop.utils import total", "from utils import total"), ("from shop import utils", "import utils")):
            source = {"shop/cart.py": f"try:\n    {first}\nexcept ImportError:\n    {second}\n"}
            with self.subTest(first=first):
                self.setUp()
                self.case(package, source, utils, ("shop/utils.py", "untracked", "shop/cart.py", 2))
                self.setUp()
                self.case({**package, **source, **utils}, {"shop/utils.py": None}, {}, ("shop/utils.py", "broken", "shop/cart.py", 2))
                for other in ({"requirements.txt": "utils\n"}, {"tools/utils.py": "def total():\n    return 1\n"}):
                    self.setUp()
                    self.noted({**package, **other}, source, utils, ("shop/utils.py", "optional"))

    def test_fallback_on_a_file_that_is_kept_out_of_git(self):
        source = {"bot/main.py": "try:\n    from .config import USER\nexcept ImportError:\n    from config import USER\n\nprint(USER)\n"}
        private = {"bot/main.py": source["bot/main.py"].replace("config", "credentials")}
        head, text = {"bot/__init__.py": ""}, "USER = 1\n"
        self.noted(head, private, {"bot/credentials.py": text}, ("bot/credentials.py", "private"))
        self.setUp()
        self.noted({**head, **private, "bot/credentials.py": text}, {"bot/credentials.py": None, ".gitignore": "credentials.py\n"}, {},
                   ("bot/credentials.py", "private"))
        self.setUp()
        self.noted({**head, "bot/config.example.py": "USER = ''\n"}, source, {"bot/config.py": text}, ("bot/config.py", "ambiguous"))
        self.setUp()
        self.case(head, source, {"bot/config.py": text}, ("bot/config.py", "untracked", "bot/main.py", 2))

    def test_import_that_falls_back_on_something_else(self):
        for second in ("from backup import total", "from utils import add as total", "total = None", "from json import loads as total",
                       "try:\n        from utils import total\n    except ImportError:\n        total = None"):
            with self.subTest(second=second):
                self.setUp()
                self.noted({"shop/__init__.py": ""},
                           {"shop/cart.py": f"try:\n    from .utils import total\nexcept ImportError:\n    {second}\n"},
                           {"shop/utils.py": "def total():\n    return 1\n"}, ("shop/utils.py", "optional"))
        self.setUp()
        self.noted({"shop/__init__.py": ""}, {"shop/cart.py": "try:\n    from .queue import Queue\nexcept ImportError:\n    from queue import Queue\n"},
                   {"shop/queue.py": "class Queue:\n    pass\n"}, ("shop/queue.py", "optional"))

    def test_question_before_require(self):
        for source in ("const fs = require('fs');\nif (fs.existsSync('./local.js')) {\n  require('./local');\n}\n",
                       "const extra = fs.existsSync(file) ? require('./local') : {};\n",
                       "const extra = await import('./local.js').catch(() => ({}));\n",
                       "import('./local.js').then((m) => m.start(), () => {});\n"):
            with self.subTest(source=source):
                self.setUp()
                self.noted({}, {"main.js": source}, {"local.js": "x\n"}, ("local.js", "optional"))
        self.setUp()
        self.case({}, {"main.js": "import('./local.js').then((m) => m.start());\n"}, {"local.js": "x\n"},
                  ("local.js", "untracked", "main.js", 1))


class NamesakeTests(NoteTests):
    """Two committed modules that one import could load."""

    HEAD = {"utils.py": "def total(rows):\n    return sum(rows)\n", "scripts/utils.py": "def slug(text, sep='-'):\n    return text\n"}

    def test_name_in_either(self):
        self.case(self.HEAD, {"scripts/rename.py": "from utils import slug\n\nprint(slug('a', sep='_'))\n"},
                  {"utils.py": self.HEAD["utils.py"] + "\n\ndef slug(text):\n    return text\n"})

    def test_name_in_neither(self):
        self.case(self.HEAD, {"scripts/rename.py": "from utils import clean\n"},
                  {"utils.py": self.HEAD["utils.py"] + "\n\ndef clean(text):\n    return text\n"},
                  ("utils.py", "unstaged", "scripts/rename.py", 1))

    def test_folder_at_the_end_of_the_search_path(self):
        head = {"config.py": "A = 1\n", "scripts/config.py": "B = 1\n"}
        self.case(head, {"run.py": "import sys\n\nsys.path.append('scripts')\nfrom config import A\n"}, {})


class InstalledTests(NoteTests):
    def test_packages_that_pip_put_into_a_folder(self):
        self.noted({"run.py": "import sys\n\nsys.path.insert(0, 'vendor')\n"},
                   {"run.py": "import sys\n\nsys.path.insert(0, 'vendor')\nimport urlkit\n"},
                   {"vendor/urlkit/__init__.py": "x = 1\n", "vendor/urlkit-2.0.dist-info/METADATA": "x\n"},
                   ("vendor/urlkit/__init__.py", "ambiguous"))

    def test_packages_that_came_with_an_installed_one(self):
        source = "import sys\n\nsys.path.insert(0, 'vendor')\nimport requests\nimport urllib3\n"
        vendor = {"vendor/requests/__init__.py": "x = 1\n", "vendor/urllib3/__init__.py": "x = 1\n"}
        self.noted({"requirements.txt": "requests\n"}, {"run.py": source}, vendor,
                   ("vendor/requests/__init__.py", "ambiguous"), ("vendor/urllib3/__init__.py", "ambiguous"))
        self.setUp()
        self.case({}, {"run.py": source}, vendor, ("vendor/requests/__init__.py", "untracked", "run.py", 4),
                  ("vendor/urllib3/__init__.py", "untracked", "run.py", 5))

    def test_requirements_are_read_once(self):
        start = "import sys\nfrom pathlib import Path\n\nsys.path.append(str(Path(__file__).parent / 'vendor'))\n"
        self.commit({"requirements.txt": "flask\n"})
        self.stage({f"m{i}.py": f"{start}import p{i}\n" for i in range(3)})
        self.write({f"vendor/p{i}/__init__.py": "" for i in range(9)})
        with mock.patch.object(pyimports, "requirements", wraps=pyimports.requirements) as read:
            self.assertEqual(len(commitcheck.check(self.root)["warnings"]), 3)
        self.assertLess(read.call_count, 7)

    def test_templates_of_installed_packages(self):
        source = "from django.contrib.auth.views import LogoutView\n\nview = LogoutView.as_view(template_name='registration/%s.html')\n"
        self.noted({}, {"urls.py": source % "logged_out"}, {"templates/registration/logged_out.html": "x\n"},
                   ("templates/registration/logged_out.html", "ambiguous"))
        self.setUp()
        self.case({}, {"urls.py": source % "login"}, {"templates/registration/login.html": "x\n"},
                  ("templates/registration/login.html", "untracked", "urls.py", 3))

    def test_template_committed_in_a_folder_with_another_name(self):
        self.case({"shop/__init__.py": "from flask import Flask\n\napp = Flask(__name__, template_folder='views')\n",
                   "shop/views/index.html": "x\n"},
                  {"shop/routes.py": "from flask import render_template\n\n\ndef index():\n    return render_template('index.html')\n"},
                  {"shop/templates/index.html": "x\n"})

    def test_alias_that_the_bundler_supplies(self):
        vite = "export default { resolve: { alias: { '@': '/src' } } };\n"
        for head, expected in (({"vite.config.js": vite}, []), ({}, [("jsconfig.json", "unstaged", "src/main.js", 1)])):
            with self.subTest(head=head):
                self.setUp()
                self.case({"jsconfig.json": "{}\n", "src/cart.js": "export const a = 1;\n", **head},
                          {"src/main.js": "import { a } from '@/cart';\n"},
                          {"jsconfig.json": '{"compilerOptions": {"paths": {"@/*": ["./src/*"]}}}\n'}, *expected)


class RightEditTests(NoteTests):
    """The file to stage is the one whose unstaged edit supplies what the commit lacks."""

    def test_star_import_that_is_not_staged(self):
        self.case({"shop/__init__.py": "", "shop/models.py": "class Cart:\n    pass\n"},
                  {"run.py": "from shop import Cart\n"}, {"shop/__init__.py": "from .models import *\n"},
                  ("shop/__init__.py", "unstaged", "run.py", 1))

    def test_base_class_that_is_not_staged(self):
        plain = "class Spider:\n    def crawl(self):\n        return 1\n"
        self.case({"shop/__init__.py": "", "shop/client.py": CLIENT_PAGES, "shop/spider.py": plain},
                  {"run.py": "from shop.spider import Spider\n\nSpider().pages('/')\n"},
                  {"shop/spider.py": "from shop.client import Client\n\n\n" + plain.replace("Spider:", "Spider(Client):"),
                   "shop/client.py": CLIENT_PAGES + "\n# later\n"},
                  ("shop/spider.py", "unstaged", "run.py", 3))

    def test_two_edits_that_belong_together(self):
        self.case({"shop/__init__.py": "from .client import Client\n", "shop/client.py": CLIENT, "shop/paged.py": "x = 1\n"},
                  {"run.py": "from shop import Client\n\nClient().pages('/')\n"},
                  {"shop/__init__.py": "from .paged import Client\n",
                   "shop/paged.py": "from .client import Client as Base\n\n\nclass Client(Base):\n    def pages(self, url):\n        return url\n"},
                  ("shop/__init__.py", "unstaged", "run.py", 3), ("shop/paged.py", "unstaged", "run.py", 3))


class MovedMemberTests(NoteTests):
    def test_member_that_something_else_supplies_now(self):
        pages = "\n    def pages(self, url):\n        return [url]\n"
        caller = {"shop/__init__.py": "", "run.py": "from shop.client import Client\n\n\ndef run(client: Client):\n    client.pages('/')\n"}
        for head, stage in (
                ({}, {"shop/client.py": CLIENT + "\n\nclass Paged(Client):" + pages}),
                ({}, {"shop/client.py": CLIENT, "shop/paged.py": "from shop.client import Client\n\n\nclass Paged(Client):" + pages}),
                ({}, {"shop/client.py": CLIENT, "shop/plug.py": "from shop.client import Client\n\nClient.pages = lambda self, url: [url]\n"}),
                ({"shop/plug.py": "def plug(client):\n    client.pages = print\n"}, {"shop/client.py": CLIENT}),
                ({"shop/plug.py": "class Plug:\n    def add(self):\n        self.client.pages = print\n"}, {"shop/client.py": CLIENT}),
                ({"shop/plug.py": "def plug(clients):\n    clients[0].pages = print\n"}, {"shop/client.py": CLIENT}),
                ({"shop/plug.py": "def plug(client):\n    setattr(client, 'pages', print)\n"}, {"shop/client.py": CLIENT}),
                ({"shop/paged.py": "from shop.client import Client\n\n\nclass Paged(Client):" + pages}, {"shop/client.py": CLIENT})):
            with self.subTest(head=head, stage=stage):
                self.setUp()
                self.noted({"shop/client.py": CLIENT_PAGES, **caller, **head}, stage, {}, ("shop/client.py", "ambiguous"))

    def test_patch_in_a_test_supplies_nothing(self):
        runner = "class Runner:\n    def %s(self):\n        return 1\n"
        head = {"shop/__init__.py": "", "shop/runner.py": runner % "run",
                "app.py": "from shop.runner import Runner\n\nrunner = Runner()\nrunner.run()\n"}
        stage, broken = {"shop/runner.py": runner % "start"}, ("shop/runner.py", "broken", "app.py", 4)
        fake = "import subprocess\n\n\ndef test_git(monkeypatch):\n    monkeypatch.setattr(subprocess, 'run', print)\n"
        for name, text in (
                ("tests/test_git.py", fake), ("test_git.py", fake), ("shop/git_test.py", fake), ("conftest.py", fake),
                ("tests/fakes.py", "def fake(runner):\n    runner.run = print\n"),
                ("tests/test_app.py", "import unittest\nfrom unittest.mock import MagicMock\n\n\nclass AppTests(unittest.TestCase):\n"
                                      "    def setUp(self):\n        self.runner.run = MagicMock()\n"),
                ("shop/trace.py", "import subprocess\n\nsubprocess.run = print\n"),
                ("shop/trace.py", "import subprocess as sp\n\nsetattr(sp, 'run', print)\n"),
                ("shop/trace.py", "from requests import sessions\n\nsessions.Session.run = print\n")):
            with self.subTest(name=name, text=text):
                self.setUp()
                self.case({**head, name: text}, stage, {}, broken)
        for name, text in (("shop/trace.py", "def trace(runner):\n    setattr(runner, 'run', print)\n"),
                           ("shop/trace.py", "from shop.runner import Runner as R\n\nR.run = print\n"),
                           ("shop/trace.py", "from shop import app\n\napp.runner.run = print\n")):
            with self.subTest(name=name, text=text):
                self.setUp()
                self.noted({**head, name: text, "shop/app.py": "runner = 1\n"}, stage, {}, ("shop/runner.py", "ambiguous"))
        self.setUp()
        self.noted({"shop/__init__.py": "", "shop/runner.py": runner % "run", "tests/conftest.py": "def fake(runner):\n    runner.run = print\n",
                    "tests/test_app.py": head["app.py"]}, stage, {}, ("shop/runner.py", "ambiguous"))

    def test_patched_function_of_a_module(self):
        head = {"shop/__init__.py": "", "shop/api.py": "def get():\n    return 1\n", "app.py": "from shop import api\n\napi.get()\n"}
        for text in ("import requests\n\n\ndef test_a(monkeypatch):\n    monkeypatch.setattr(requests, 'get', print)\n",
                     "from shop import api\n\n\ndef test_a(monkeypatch):\n    monkeypatch.setattr(api, 'get', print)\n"):
            with self.subTest(text=text):
                self.setUp()
                self.case({**head, "tests/test_api.py": text}, {"shop/api.py": "def fetch():\n    return 1\n"}, {},
                          ("shop/api.py", "broken", "app.py", 3))

    def test_method_that_only_subclasses_have(self):
        base = "class Report:\n    def write(self):\n        return self.rows()\n"
        rows = "\n    def rows(self):\n        raise NotImplementedError\n"
        table = "class Table(Report):\n    def rows(self):\n        return []\n"
        for head, stage in (
                ({"shop/reports.py": base + rows + "\n\n" + table,
                  "run.py": "from shop.reports import Report\n\n\ndef show(report: Report):\n    return report.rows()\n"},
                 {"shop/reports.py": base + "\n\n" + table}),
                ({"shop/reports.py": base + rows,
                  "shop/text.py": "from shop.reports import Report\n\n\nclass Text(Report):\n    def size(self):\n        return len(self.rows())\n",
                  "shop/table.py": "from shop.text import Text\n\n\n" + table.replace("(Report)", "(Text)")},
                 {"shop/reports.py": base})):
            with self.subTest(stage=stage):
                self.setUp()
                self.noted({"shop/__init__.py": "", **head}, stage, {}, ("shop/reports.py", "ambiguous"))

    def test_attribute_that_something_sets_later(self):
        plain = "class Settings:\n    def __init__(self, values):\n        self.values = values\n"
        fills = "        fill(self, values)\n"
        head = {"shop/__init__.py": "", "shop/fill.py": "def fill(target, values):\n    for name in values:\n        setattr(target, name, 1)\n",
                "run.py": "from shop.settings import Settings\n\nprint(Settings({}).debug)\n"}
        before = "from shop.fill import fill\n\n\n"
        self.case({**head, "shop/settings.py": before + plain + "        self.debug = 1\n"}, {"shop/settings.py": before + plain + fills}, {})
        self.setUp()
        self.case({**head, "shop/settings.py": plain + "        self.debug = 1\n"}, {"shop/settings.py": plain}, {},
                  ("shop/settings.py", "broken", "run.py", 3))

    def test_export_that_another_file_sets_now(self):
        self.noted({"config.js": "module.exports = { port: 1, db: 'x' };\n",
                    "db.js": "const config = require('./config');\nmodule.exports = () => config.db;\n"},
                   {"config.js": "module.exports = { port: 1 };\n",
                    "start.js": "const config = require('./config');\nconfig.db = process.env.DB;\n"}, {}, ("config.js", "ambiguous"))

    def test_member_that_something_unrelated_has(self):
        self.case({"shop/__init__.py": "", "shop/client.py": CLIENT_PAGES + "\n\nclass Book:\n    def pages(self):\n        return 1\n",
                   "run.py": "from shop.client import Client\n\nClient().pages('/')\n",
                   "shop/web.py": "def pages():\n    return 1\n\n\nclass Web:\n    def __init__(self):\n        self.pages = 1\n"},
                  {"shop/client.py": CLIENT + "\n\nclass Book:\n    def pages(self):\n        return 1\n"}, {},
                  ("shop/client.py", "broken", "run.py", 3))

    def test_script_member_that_another_file_sets_now(self):
        for stage in ({"client.js": "class Client {\n  get() {}\n}\nmodule.exports = { Client };\n",
                       "stream.js": "const { Client } = require('./client');\nClient.prototype.stream = function () {};\n"},
                      {"client.js": "class Client {\n  get() {}\n}\nmodule.exports = { Client };\n",
                       "stream.js": "const { Client } = require('./client');\nObject.assign(Client.prototype, {\n  stream() {},\n});\n"}):
            with self.subTest(stage=stage):
                self.setUp()
                self.noted({"client.js": "class Client {\n  get() {}\n  stream() {}\n}\nmodule.exports = { Client };\n",
                            "run.js": "const { Client } = require('./client');\nnew Client().stream();\n"},
                           stage, {}, ("client.js", "ambiguous"))


if __name__ == "__main__":
    unittest.main()
