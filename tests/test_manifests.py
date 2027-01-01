from pathlib import Path
from unittest import mock
import json
import random
import re
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import manifests
import needs

try:
    import tomllib
except ImportError:
    tomllib = None

JSON = r"""// "a": "comment"
{
  "same": "x", /* "hidden": "y",
  "also": "hidden" */ "other": "x",
  "list": ["x", ["y", {"in": "x"}], -1.5e3, true, null,],
  "next":
    "line",
  "caf\u00e9 \"q\"": "\ud83d\ude80 \/ \t // text",
  "same": "again",
}
"""
PACKAGE = """{
  "name": "./kettle.js", "description": "./about.js",
  "main": "./lib/index.js",
  "module": "lib/index.mjs",
  "browser": {
    "./lib/node.js": "./lib/web.js", "ws": "isomorphic-ws", "fs": false
  },
  "types": "lib/index.d.ts",
  "typings": "./lib/old.d.ts",
  "bin": {
    "kettle": "bin/kettle.js",
    "kettle-dev": "./bin/dev"
  },
  "exports": {
    ".": {"import": "./lib/index.mjs", "default": ["./lib/index.js", "./lib/index.cjs"]},
    "./parts/*": "./lib/parts/*.js",
    "./data/": "./data/",
    "./old": null
  },
  "imports": {"#log": {"node": "./lib/log.js", "default": "debug"}}
}
"""
PYPROJECT = """# "a.comment:one" and an 'open quote
[build-system]
requires = ["setuptools>=61"]  # "a.comment:two"

[project]
name = "kettle"
description = '''
fake = "in.a.string:one"
[project.scripts]
'''
authors = [{name = "Ann: Lee", email = "ann@example.com"}]

[project.scripts]
kettle = "kettle.console:main"
"kettle-admin" = 'kettle.admin:App.run'
web = "kettle.web:serve [web]"

[project.entry-points."kettle.plugins"]
steam = "kettle.steam"
"quoted.name" = "kettle.quoted:Plugin"

[tool.poetry.scripts]
old = { callable = "kettle.old:main", extras = ["web"] }
shell = { reference = "bin/run.sh", type = "file" }

[tool.poe.tasks]
serve.script = "kettle.tasks:serve"
text = \"\"\"
fake = "in.a.string:two\\""\"\"\"
all = ["lint:all", "test:all"]

[tool.pytest.ini_options]
DJANGO_SETTINGS_MODULE = "site.settings.test"
markers = ["slow: takes long"]
version_variables = ["setup.py:version", "kettle/about.py:version"]

[[tool.hooks]]
run = [
    "kettle.one:hook",  # "a.comment:three"

    "kettle.two:hook",
]
"""
SETUP = """[metadata]
name = kettle.name:no
version = attr: kettle.__version__

[options.entry_points]
console_scripts =
    kettle = kettle.console:main
    # old = kettle.old:main
    web = kettle.web:serve [web]
kettle.plugins =
    steam = kettle.steam
gui_scripts = window = kettle.window:main

[tool:pytest]
DJANGO_SETTINGS_MODULE = site.settings.test
addopts = -p kettle.plugin:no
"""
JEST = {
    "preset": "./preset", "globalSetup": "<rootDir>/test/start.js", "testEnvironment": "./test/place.js",
    "setupFiles": ["./test/env.js", "dotenv/config"], "setupFilesAfterEnv": ["<rootDir>/test/after.ts"],
    "transform": {"css$": "<rootDir>/test/css.js", "ts$": ["../ts.js", {"config": "./no.js"}]},
    "moduleNameMapper": {"svg$": "<rootDir>/test/svg.js", "^@/(.*)$": "<rootDir>/src/$1"},
    "reporters": ["default", ["./test/report.js", {"outputFile": "./no.html"}]],
    "testMatch": ["<rootDir>/test/*.js"], "roots": ["<rootDir>/src"], "coverageDirectory": "./no"}


def files(path, text):
    """(path, line) of every file whose absence would stop a commit."""
    return [(file.paths[0], file.line) for file in manifests.parse(path, text).files
            if file.certain and not file.optional]


def notes(path, text):
    """Every file that is optional or uncertain."""
    return [file.paths[0] for file in manifests.parse(path, text).files if file.optional or not file.certain]


def modules(path, text):
    return [(item.name, item.line) for item in manifests.parse(path, text).dotted if item.certain]


def walk(value, keys=()):
    """(the keys above it, the string) for every string in a parsed document."""
    if isinstance(value, str):
        yield keys, value
    elif isinstance(value, list):
        for item in value:
            yield from walk(item, keys)
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from walk(item, (*keys, key))


class StringReaderTests(unittest.TestCase):
    def test_keys_values_and_lines(self):
        self.assertEqual(list(manifests.strings(JSON)), [
            (("same",), "x", 3), (("other",), "x", 4), (("list",), "x", 5), (("list",), "y", 5),
            (("list", "in"), "x", 5), (("next",), "line", 7), (('café "q"',), "🚀 / \t // text", 8),
            (("same",), "again", 9)])

    def test_same_strings_as_json(self):
        rng = random.Random(5)

        def document(depth=0):
            kind = rng.randrange(7) if depth < 6 else 0
            if kind < 3:
                odd = rng.choice(['"', "\\", "/", "\n\t", "é", "🚀", "// x", "/* x */", "{[,:", "\u2028", "\x7f", ""])
                return str(rng.getrandbits(60)) + odd
            if kind == 3:
                return rng.choice([None, True, 0, -1.5e-7])
            if kind == 4:
                return [document(depth + 1) for _ in range(rng.randrange(5))]
            keys = (f"{i}" + rng.choice(["", " ", '"', "\\", "é"]) for i in range(rng.randrange(5)))
            return {key: document(depth + 1) for key in keys}

        for _ in range(400):
            value, escaped = document(), rng.random() < .5
            text = json.dumps(value, indent=rng.choice([None, 0, 2]), ensure_ascii=escaped)
            found = list(manifests.strings(text))
            self.assertEqual([(keys, string) for keys, string, _ in found], list(walk(value)), text)
            for _, string, line in found:
                self.assertIn(json.dumps(string, ensure_ascii=escaped), text.split("\n")[line - 1])

    def test_text_cut_short_gives_what_came_before(self):
        everything = list(manifests.strings(JSON))
        for end in range(len(JSON)):
            found = list(manifests.strings(JSON[:end]))
            self.assertEqual(found, everything[:len(found)], JSON[:end])

    def test_stops_at_broken_text(self):
        for text in ('["x", "y', '["x", "y\n"]', '["x", "\\q", "y"]', '["x" "y"]', '["x"}, "y"', '["x"]], "y"',
                     '{"a": "x", "b" "y"}', '{"a": "x", "b" "c": "y"}', '{"a": "x", b: "y"}', '{"a": "x"} {"b": "y"}',
                     '["x", /* "y"]', '["x", = "y"]', '{"a": "x", "b": : "y"}', '\ufeff["x"]'):
            with self.subTest(text=text):
                self.assertEqual([value for _, value, _ in manifests.strings(text)], ["x"])
        for text in ("", "root: true\nextends: ./x.js\n", "{'a': './x.js'}", "}", ":", ","):
            self.assertEqual(list(manifests.strings(text)), [])

    def test_deep_nesting(self):
        self.assertEqual(len(list(manifests.strings('["x", ' * 50_000))), 50_000)
        self.assertEqual(len(list(manifests.strings('{"a": "x", "b": ' * 50_000))), 50)
        text = '{"deep": ' + '{"a": ' * 100 + '"x"' + "}" * 100 + ', "b": "y"}'
        self.assertEqual(list(manifests.strings(text)), [(("b",), "y", 1)])


class PackageTests(unittest.TestCase):
    def test_fields(self):
        self.assertEqual(files("package.json", PACKAGE), [
            ("lib/index.js", 3), ("lib/index.mjs", 4), ("lib/web.js", 6), ("lib/index.d.ts", 8),
            ("lib/old.d.ts", 9), ("bin/kettle.js", 11), ("bin/dev", 12), ("lib/index.mjs", 15),
            ("lib/index.js", 15), ("lib/index.cjs", 15), ("lib/log.js", 20)])
        self.assertEqual(notes("package.json", PACKAGE), [])
        text = '{"browser": "web.js", "bin": "./cli.js",\n "exports": "./index.js"}'
        self.assertEqual(files("package.json", text), [("web.js", 1), ("cli.js", 1), ("index.js", 2)])
        self.assertEqual(manifests.parse("a/package.json", '{"types": "./b.d.mts"}').files,
                         (needs.File(1, ("a/b.d.mts", "a/b.mts"), "./b.d.mts"),))

    def test_what_may_stand_for_the_path(self):
        def paths(field, value):
            return manifests.parse("package.json", json.dumps({field: value})).files[0].paths

        self.assertEqual(paths("main", "./lib")[0], "lib")
        self.assertLess({"lib.js", "lib.json", "lib/index.js", "lib/index.ts"}, set(paths("main", "lib")))
        self.assertIn("lib/index.ts", paths("module", "lib/index.js"))
        self.assertEqual([path for path in paths("main", "index.js") if path.endswith(".d.ts")], [])
        self.assertEqual(paths("types", "./lib"), ("lib",))
        self.assertEqual(paths("bin", "cli.js"), ("cli.js", "cli.ts", "cli.tsx"))

    def test_relative_to_its_folder(self):
        text = '{"main": "../shared/a.js", "bin": "../../b.js", "exports": "./c.js"}'
        for path, expected in (("libs/a/package.json", ["libs/shared/a.js", "b.js", "libs/a/c.js"]),
                               ("a/package.json", ["shared/a.js", "a/c.js"]), ("package.json", ["c.js"])):
            self.assertEqual([found for found, _ in files(path, text)], expected)

    def test_what_is_left_alone(self):
        for fields in ({"files": ["./x.js"]}, {"dependencies": {"a": "file:../a", "b": "./b.js"}},
                       {"directories": {"bin": "./x.js"}}, {"workspaces": ["./x.js"]}, {"config": {"main": "./x.js"}},
                       {"main": {"a": "./x.js"}}, {"bin": {"a": {"b": "./x.js"}}}, {"exports": {".": "x.js"}},
                       {"main": ""}, {"main": "."}, {"main": "/x.js"}, {"main": "../x.js"}, {"main": "*.js"},
                       {"main": "node_modules/a/x.js"}, {"main": "https://a.example/x.js"}, {"main": "a\0.js"},
                       {"main": "a\nb.js"}, {"main": "\ud800.js"}, {"main": "a/" * 600 + "x.js"},
                       {"scripts": "node x.js"}, {"scripts": {"a": {"b": "node x.js"}}},
                       {"scripts": {"//": "node x.js", "// a": "node x.js"}}):
            with self.subTest(fields=fields):
                self.assertEqual(manifests.parse("package.json", json.dumps(fields)), needs.Found())

    def test_main_that_nothing_may_load(self):
        """npm init writes "main" into every package.json, also into that of an application."""
        for fields, leftover in (
                ({"private": True}, True), ({"scripts": {"start": "node src/server.js"}}, True),
                ({"private": True, "scripts": {"start": "electron ."}}, False),
                ({"private": True, "scripts": {"start": "node --inspect ."}}, False),
                ({"private": True, "scripts": {"dev": "NODE_ENV=dev nodemon"}}, False),
                ({"private": True, "scripts": {"dev": "nodemon src/server.js"}}, True),
                ({"private": True, "scripts": {"start": "node . --port 3000"}}, False),
                ({"private": True, "scripts": {"start": "node . serve"}}, False),
                ({"private": True, "scripts": {"start": "node -r dotenv/config ."}}, False),
                ({"private": True, "scripts": {"dev": "nodemon . --inspect"}}, False),
                ({"private": True, "scripts": {"dev": "nodemon --watch src"}}, False),
                ({"private": True, "scripts": {"dev": "nodemon --exec 'tsx src/main.ts'"}}, True),
                ({"private": True, "scripts": {"dev": "concurrently 'node .' 'vite'"}}, False),
                ({"private": True, "scripts": {"lint": "eslint ."}}, True),
                ({"scripts": {"dev": "node examples/server.js"}}, False), ({"scripts": {"start": "node bench/run.js"}}, False),
                ({"files": ["lib"], "scripts": {"start": "node src/server.js"}}, False),
                ({"private": True, "dependencies": {"firebase-functions": "6"}}, False),
                ({"private": True, "devDependencies": {"electron": "33"}}, False),
                ({"private": True, "engines": {"vscode": "^1.90.0"}}, False),
                ({"private": True, "name": "eslint-config-custom"}, False), ({"private": True, "name": "@shop/eslint-plugin"}, False),
                ({"private": True, "name": "eslint-demo"}, True),
                ({"private": False}, False), ({"scripts": {"start": "tsc -w"}}, False), ({}, False)):
            with self.subTest(fields=fields):
                found = manifests.parse("package.json", json.dumps({"main": "index.js", "bin": "cli.js", **fields})).files
                self.assertEqual([file.leftover for file in found[:2]], [leftover, False])
                self.assertTrue(found[0].certain)

    def test_how_a_file_is_used(self):
        for command, expected in (("node build.js", "runs 'build.js'"), ("node -r ./setup.js build.js", "loads './setup.js'"),
                                  ("mocha -r ./setup.js", "loads './setup.js'"), ("webpack --config prod.js", "reads 'prod.js'"),
                                  ("tsc -p web", "reads 'web/tsconfig.json'"), ("docker compose -f dev.yml up", "reads 'dev.yml'")):
            with self.subTest(command=command):
                found = manifests.parse("package.json", json.dumps({"scripts": {"start": command}})).files
                self.assertIn(expected, [file.what for file in found])

    def test_what_a_script_writes_or_deletes_is_uncertain(self):
        for command in ("rimraf lib", "rm -rf ./lib && tsc", "shx rm lib/index.js", "cd lib; rm index.js",
                        "tsc --outDir lib", "babel src -d lib", "babel src --out-dir=./lib", "rollup -o lib/index.js",
                        "cat a b > lib/index.js"):
            with self.subTest(command=command):
                text = json.dumps({"main": "lib/index.js", "bin": "cli.js", "scripts": {"build": command}})
                self.assertEqual(notes("package.json", text), ["lib/index.js"])
                self.assertEqual(files("package.json", text), [("cli.js", 1)])
        text = '{"main": "a.js", "scripts": {"build": "babel src -d . && rm -rf *"}}'
        self.assertEqual(files("web/package.json", text), [("web/a.js", 1)])
        for command in ("docker compose up -d lib", "curl -d lib/index.js localhost"):
            text = json.dumps({"main": "lib/index.js", "scripts": {"up": command}})
            self.assertEqual(files("package.json", text), [("lib/index.js", 1)], command)


class ScriptTests(unittest.TestCase):
    def check(self, cases, package="package.json"):
        for command, expected in cases.items():
            with self.subTest(command=command):
                found = files(package, json.dumps({"scripts": {"task": command}}))
                self.assertEqual([path for path, _ in found], expected)

    def test_line_and_verb(self):
        text = '{\n  "scripts": {\n    "a": "tsc",\n    "b": "cd web && node ./x.ts"\n  }\n}'
        self.assertEqual(manifests.parse("package.json", text).files,
                         (needs.File(4, ("web/x.ts",), "./x.ts", "runs"),))

    def test_started_files(self):
        self.check({
            "node tools/build.js": ["tools/build.js"],
            "NODE_ENV=production A='b c' node ./build.mjs --fast && tsc": ["build.mjs"],
            "cross-env CI=1 ts-node src/main.ts": ["src/main.ts"],
            "env A=1 python3 tools/make.py in.py": ["tools/make.py"],
            "./tools/setup.sh; sh tools/run.sh | tee log": ["tools/setup.sh", "tools/run.sh"],
            "eslint . || node a.js&&node b.js & bash c.sh": ["a.js", "b.js", "c.sh"],
            "node 'one file.js' && node \"it's.js\" && node a\\ b.js && node c'd'\"e\".js":
                ["one file.js", "it's.js", "a b.js", "cde.js"],
            "node --no-warnings --stack-size=900 x.js y.js": ["x.js"],
            "echo 'a && node x.js' \"; node y.js\" && node z.js": ["z.js"],
            "node \\\n  x.js # && node y.js\nnode z.js": ["x.js", "z.js"],
            "node x.js 2>&1 >log && node y.js": ["x.js", "y.js"],
            "nodemon server.js": ["server.js"], "tsx watch src/index.ts": ["src/index.ts"],
            "tools/setup.sh && tsx src/cli.tsx": ["tools/setup.sh", "src/cli.tsx"],
            "bun build src/a.ts --target node": ["src/a.ts"],
            "ts-node --compiler-options '{\"module\":\"CommonJS\"}' seed.ts": ["seed.ts"],
            "concurrently -k \"node x.js\" 'cd web && node y.js' npm:dev": ["x.js", "web/y.js"]})

    def test_script_without_its_suffix(self):
        for command in ("node ./bin/www", "node bin/www", "nodemon ./bin/www"):
            file, = manifests.parse("package.json", json.dumps({"scripts": {"start": command}})).files
            self.assertEqual(file.paths[0], "bin/www")
            self.assertLessEqual({"bin/www.js", "bin/www/index.js"}, {*file.paths})

    def test_files_loaded_before_the_script(self):
        self.check({
            "node -r ./env.js --import=./hooks.mjs x.js": ["x.js", "env.js", "hooks.mjs"],
            "node --require ../env.js --loader ./load.mjs x.js": ["x.js", "load.mjs"],
            "node -r dotenv/config x.js": ["x.js"], "node x.js -r ./no.js": ["x.js"],
            "node -r": [], "node -r ./*.js x.js": ["x.js"]})
        found = manifests.parse("package.json", '{"scripts": {"a": "node -r ./env x.js"}}').files
        self.assertIn("env.js", found[1].paths)

    def test_files_named_by_options(self):
        self.check({
            "webpack --config webpack.prod.js": ["webpack.prod.js"],
            "cross-env A=1 npx webpack -c ./build/web.cjs --mode production": ["build/web.cjs"],
            "rollup -c rollup.dev.mjs -w & node x.js": ["rollup.dev.mjs", "x.js"],
            "node --stack-size=900 node_modules/vite/bin/vite.js build --config=vite.lib.ts": ["vite.lib.ts"],
            "tsc -p tsconfig.build.json && yarn tsc --project=./test": ["tsconfig.build.json", "test/tsconfig.json"],
            "cd web && jest -c jest.e2e.json": ["web/jest.e2e.json"], "eslint --config .eslintrc.ci.yml .": [".eslintrc.ci.yml"],
            "mocha -r ts-node/register -r ./test/setup.js 'test/*.js'": ["test/setup.js"],
            "nyc --reporter=text mocha --require test/setup.ts": ["test/setup.ts"],
            "docker compose -f compose.dev.yml -f ./compose.db.yml up": ["compose.dev.yml", "compose.db.yml"],
            "docker compose -f dev.yml exec web tail -f tmp/output.txt": ["dev.yml"], "docker logs -f web.app": [],
            "webpack --config one.js || true": []})
        self.assertIn("test/setup.js", manifests.parse(
            "package.json", '{"scripts": {"test": "mocha -r ./test/setup"}}').files[0].paths)

    def test_options_that_name_no_file(self):
        self.check(dict.fromkeys((
            "webpack --config", "webpack --config $FILE", "rollup -c -w", "rollup -c --environment x.js", "jest -c '{\"a\": 1.5}'",
            "webpack --env config=x.js", "eslint --print-config", "npx -p typescript@5.4 tsc", "mkdir -p x.json", "cp -r x.json y",
            "prettier --config-precedence x", "firebase --project shop", "git -c user.name=x.y commit", "python -c x.json",
            "lerna exec -- tsc -p tsconfig.json", "pnpm -r exec tsc -p tsconfig.json", "yarn workspaces run tsc -p tsconfig.json",
            "npm --prefix web exec webpack -- --config x.js", "tsc -p /opt/tsconfig.json", "tsc -p tsconfig.*.json"), []))
        text = json.dumps({"scripts": {"build": "node x.js > made.json && tsc -p made.json"}})
        self.assertEqual((files("package.json", text), notes("package.json", text)), ([("x.js", 1)], ["made.json"]))

    def test_commands_outside_the_scripts(self):
        for fields in ({"prisma": {"seed": "ts-node prisma/seed.ts"}}, {"husky": {"hooks": {"pre-commit": "node prisma/seed.ts"}}},
                       {"simple-git-hooks": {"pre-push": "node prisma/seed.ts"}}):
            self.assertEqual(files("package.json", json.dumps(fields)), [("prisma/seed.ts", 1)])
        self.assertEqual(files("package.json", '{"prisma": {"schema": "node x.js"}}'), [])

    def test_what_is_left_alone(self):
        self.check(dict.fromkeys((
            "node $FILE", "node \"$DIR\"/x.js", "node `pwd`/x.js", "node $(pwd)/x.js", "node lib/*.js",
            "node x.json", "node -e \"require('./x.js')\"", "python -m tools.make",
            "eslint x.js", "echo node x.js", "x.js", "npm run x.js", "cat x.js | node", "node < x.js",
            "node /opt/x.js", "node ../x.js", "node node_modules/a/x.js", "deno run https://a.example/x.ts",
            "node --test test", "node --run test", "bun run build --target node", "deno task x --allow-run=node",
            "sh -c 'node x.js'", "node 'x.js", "", "&&", "()", "node", "'' x.js"), []))

    def test_files_that_may_be_missing(self):
        for command, needed, noted in (
                ("node x.js || true", [], ["x.js"]), ("node x.js || node y.js", ["y.js"], ["x.js"]),
                ("node x.js | tee log || true", [], ["x.js"]), ("node x.js | tee log; a || b", ["x.js"], []),
                ("node x.js && node y.js || true", [], ["x.js", "y.js"]),
                ("node x.js; node y.js || true", ["x.js"], ["y.js"]),
                ("(cd web && node x.js) || true", [], ["web/x.js"]),
                ("(node x.js; node y.js) || true", ["x.js"], ["y.js"]),
                ("node x.js && (a; b) || c && node y.js", ["y.js"], ["x.js"]), ("(a || b) && node x.js", ["x.js"], []),
                ("test -f x.js && node x.js", [], ["x.js"]), ("[ -e ./x.js ] && node x.js", [], ["x.js"]),
                ("test -d web && node web/x.js; node y.js", ["y.js"], ["web/x.js"]),
                ("test -f y.js && node x.js", ["x.js"], []), ("! test -f x.js || node x.js", [], ["x.js"]),
                ("npm test && node test/x.js", ["test/x.js"], [])):
            self.check({command: needed})
            self.assertEqual(notes("package.json", json.dumps({"scripts": {"task": command}})), noted, command)

    def test_folder_of_a_command(self):
        self.check({
            "cd web && node x.js": ["web/x.js"], "cd 'web'; cd ./src\nnode ../x.js": ["web/x.js"],
            "(cd web && node x.js) && node y.js": ["web/x.js", "y.js"],
            "cd web && (cd .. && node x.js); node y.js": ["x.js", "web/y.js"],
            "cd web & node x.js": ["x.js"], "cd web && node x.js & node y.js": ["web/x.js", "y.js"],
            "cd web; node x.js & node y.js": ["web/x.js", "web/y.js"],
            "cd web | node x.js": ["x.js"], "cd web && node x.js | node y.js": ["web/x.js", "web/y.js"],
            "node a.js && cd .. && node x.js": ["a.js"], "cd web || cd api && node x.js": [],
            "cd $DIR && node x.js": [], "cd && node x.js": [], "cd -P web && node x.js": [],
            "pushd web && node x.js": [], "if cd web; then a; fi; node x.js": [], "cd web) && node x.js": []})
        self.check({"cd ../.. && node x.js": ["x.js"], "cd ../b; node x.js": ["libs/b/x.js"]}, "libs/a/package.json")


class ToolConfigurationTests(unittest.TestCase):
    def paths(self, path, config):
        return [file.paths for file in manifests.parse(path, json.dumps(config)).files]

    def test_jest(self):
        expected = ["web/preset", "web/test/start.js", "web/test/place.js", "web/test/env.js", "web/test/after.ts",
                    "web/test/css.js", "ts.js", "web/test/svg.js", "web/test/report.js"]
        for path, config in (("web/jest.config.json", JEST), ("web/package.json", {"jest": JEST})):
            with self.subTest(path=path):
                text = json.dumps(config)
                self.assertEqual([found for found, _ in files(path, text)], expected)
                self.assertEqual(notes(path, text), [])
        found = manifests.parse("jest.config.json", '{"resolver": "<rootDir>/a.cjs"}').files
        self.assertEqual((found[0].paths[0], found[0].text), ("a.cjs", "<rootDir>/a.cjs"))

    def test_jest_root_folder(self):
        for root, expected in (("..", ["setup.js"]), ("src", ["web/src/setup.js"]), ("../..", []), ("/a", [])):
            with self.subTest(root=root):
                text = json.dumps({"setupFiles": ["<rootDir>/setup.js"], "rootDir": root})
                self.assertEqual([path for path, _ in files("web/jest.config.json", text)], expected)

    def test_jest_values_that_are_not_needed(self):
        text = '{"moduleNameMapper": {"^a$": ["<rootDir>/a.js", "<rootDir>/b.js"]}}'
        self.assertEqual(files("jest.config.json", text), [])
        self.assertEqual(notes("jest.config.json", text), ["a.js", "b.js"])
        for config in ({"projects": ["<rootDir>/a"]}, {"projects": [{"setupFiles": ["./a.js"]}]},
                       {"globals": {"a": "./a.js"}}):
            self.assertEqual(manifests.parse("jest.config.json", json.dumps(config)), needs.Found())
        self.assertEqual(manifests.parse("package.json", '{"jest": "./jest.config.js"}'), needs.Found())

    def test_typescript(self):
        config = {"extends": ["./base", "../tsconfig.json", "@tsconfig/node20"],
                  "files": ["src/a.ts", "./src/b.d.ts"], "include": ["src", "./src/c.ts"],
                  "references": [{"path": "../core"}, {"path": "./tsconfig.test.json"}],
                  "compilerOptions": {"rootDir": "./src", "paths": {"a": ["./a.ts"]},
                                      "plugins": [{"transform": "./no.js"}]}}
        for name in ("tsconfig.json", "tsconfig.build.json", "jsconfig.json"):
            self.assertEqual(self.paths("app/" + name, config), [
                ("app/base", "app/base.json"), ("tsconfig.json",), ("app/src/a.ts",),
                ("app/src/b.d.ts", "app/src/b.ts", "app/src/b.tsx"), ("core/tsconfig.json",),
                ("app/tsconfig.test.json",)])
        text = '{\n  // "extends": "./a.json"\n  "extends": "./b.json",\n}'
        self.assertEqual(files("tsconfig.json", text), [("b.json", 3)])

    def test_eslint(self):
        config = {"extends": ["eslint:recommended", "../.eslintrc.json", "./rules"], "parser": "./parser.js",
                  "settings": {"import/resolver": {"webpack": {"config": "./no.js"}}},
                  "rules": {"a": ["error", "./no.js"]}, "plugins": ["a"],
                  "parserOptions": {"project": ["./tsconfig.json", "tsconfig.test.json", "libs/*/tsconfig.json"]},
                  "overrides": [{"files": ["./no.js"], "extends": "./strict.js",
                                 "overrides": [{"parser": "./inner.js"}]}]}
        for name in (".eslintrc", ".eslintrc.json"):
            found = self.paths("web/" + name, config)
            self.assertEqual([paths[0] for paths in found], [
                ".eslintrc.json", "web/rules", "web/parser.js", "web/tsconfig.json", "web/tsconfig.test.json",
                "web/strict.js", "web/inner.js"])
            self.assertIn("web/rules.js", found[1])
            self.assertEqual(found[3], ("web/tsconfig.json", "tsconfig.json"))

    def test_babel(self):
        config = {"extends": "../babel.base.json", "presets": [["./preset.js", {"path": "./no.js"}], "@babel/env"],
                  "plugins": ["module:a", "./plugins/a"], "env": {"test": {"plugins": ["./plugins/b.js"]}},
                  "overrides": [{"test": "./no.js", "env": {"test": {"presets": ["./c.js"]}}}],
                  "ignore": ["./no.js"]}
        for name in (".babelrc", ".babelrc.json", "babel.config.json"):
            self.assertEqual([paths[0] for paths in self.paths("web/" + name, config)],
                             ["babel.base.json", "web/preset.js", "web/plugins/a", "web/plugins/b.js", "web/c.js"])


class PythonProjectTests(unittest.TestCase):
    def test_pyproject(self):
        self.assertEqual(modules("pyproject.toml", PYPROJECT), [
            ("kettle.console.main", 14), ("kettle.admin.App.run", 15), ("kettle.web.serve", 16),
            ("kettle.steam", 19), ("kettle.quoted.Plugin", 20), ("kettle.old.main", 23), ("kettle.tasks.serve", 27),
            ("site.settings.test", 33), ("kettle.one.hook", 39), ("kettle.two.hook", 41)])
        found = manifests.parse("pyproject.toml", PYPROJECT)
        self.assertEqual([item.text for item in found.dotted if not item.certain], ["lint:all", "test:all"])
        self.assertEqual(found.dotted[2], needs.Dotted(16, "kettle.web.serve", "kettle.web:serve [web]"))
        self.assertEqual(found.files, ())

    def test_files_that_a_build_reads(self):
        fields = {'[project]\nreadme = "README.md"\n': ["README.md"],
                  '[project]\nreadme = {file = "docs/about.md", content-type = "text/markdown"}\n': ["docs/about.md"],
                  '[project]\nlicense = {file = "LICENSE"}\n': ["LICENSE"],
                  '[tool.poetry]\nreadme = ["README.md", "CHANGES.md"]\n': ["README.md", "CHANGES.md"]}
        for text, paths in fields.items():
            for backend in ("hatchling.build", "poetry.core.masonry.api", "flit_core.buildapi", "pdm.backend", "uv_build"):
                system = f'[build-system]\nbuild-backend = "{backend}"\n'
                self.assertEqual([path for path, _ in files("web/pyproject.toml", system + text)], ["web/" + path for path in paths])
            # setuptools warns and goes on. So does every tool where nothing is built.
            for system in ("", '[build-system]\nbuild-backend = "setuptools.build_meta"\n',
                           '[build-system]\nbackend-path = ["."]\n',
                           '[build-system]\nbuild-backend = "hatchling.build"\n[tool.uv]\npackage = false\n',
                           '[build-system]\nbuild-backend = "poetry.core.masonry.api"\n[tool.poetry]\npackage-mode = false\n'):
                self.assertEqual((files("pyproject.toml", system + text), notes("pyproject.toml", system + text)), ([], paths))
        for text in ('[project]\nlicense = {text = "MIT"}\n', '[project]\nlicense = "MIT"\n', '[project]\ndescription = "README.md"\n',
                     '[project]\nreadme = {text = "a.md", content-type = "text/plain"}\n', '[project]\nlicense-files = ["LICEN*"]\n'):
            self.assertEqual(manifests.parse("pyproject.toml", text).files, (), text)

    def test_backend_in_the_source_tree(self):
        def backend(name, *folders):
            text = f'[build-system]\nbuild-backend = "{name}"\nbackend-path = {json.dumps(folders)}\n'
            return manifests.parse("web/pyproject.toml", text)

        for name in ("steam", "steam:backend"):
            self.assertEqual(backend(name, "build_support"), needs.Found(files=(
                needs.File(2, ("web/build_support/steam.py", "web/build_support/steam/__init__.py"), name, "builds with"),)))
        self.assertEqual(backend("steam.core", ".", "extra").files[0].paths, (
            "web/steam/core.py", "web/steam/core/__init__.py", "web/extra/steam/core.py", "web/extra/steam/core/__init__.py"))
        self.assertEqual(backend("steam").files, ())
        self.assertEqual(backend("steam", "../../outside").files, ())
        self.assertEqual(manifests.parse("pyproject.toml", '[build-system]\nbuild-backend = "steam"\n'), needs.Found())

    def test_files_that_hold_the_version(self):
        for text in ('[tool.hatch.version]\npath = "src/kettle/about.py"\n',
                     '[tool.pdm.version]\nsource = "file"\npath = "src/kettle/about.py"\n'):
            self.assertEqual([path for path, _ in files("pyproject.toml", text)], ["src/kettle/about.py"])
        for text in ('[tool.hatch.build.hooks.vcs]\nversion-file = "src/kettle/about.py"\n',
                     '[tool.hatch.version]\nsource = "vcs"\npath = "src/kettle/about.py"\n',
                     '[tool.setuptools_scm]\nversion_file = "src/kettle/about.py"\n'):
            self.assertEqual(manifests.parse("pyproject.toml", text), needs.Found())
        text = ('[tool.setuptools.dynamic]\nversion = {attr = "kettle.about.VERSION"}\n'
                'readme = {file = ["README.md", "CHANGES.md"]}\n')
        self.assertEqual(modules("pyproject.toml", text), [("kettle.about.VERSION", 2)])
        self.assertEqual(notes("pyproject.toml", text), ["README.md", "CHANGES.md"])

    def test_files_that_a_build_writes(self):
        for text, *expected in (
                ('[tool.setuptools_scm]\nversion_file = "src/oar/_version.py"\n', "src/oar/_version.py"),
                ('[tool.setuptools_scm]\nwrite_to = "src/oar/_version.py"\n', "src/oar/_version.py"),
                ('[tool]\nsetuptools_scm = { write_to = "oar/_version.py" }\n', "oar/_version.py"),
                ('[tool.setuptools_scm]\nroot = ".."\nwrite_to = "web/oar/_version.py"\n', "web/oar/_version.py", "web/web/oar/_version.py"),
                ('[tool.hatch.build.hooks.vcs]\nversion-file = "oar/_version.py"\n', "oar/_version.py"),
                ('[tool.hatch.build.targets.wheel.hooks.vcs]\nversion-file = "oar/_version.py"\n', "oar/_version.py"),
                ('[tool.hatch.build.hooks.version]\npath = "oar/_version.py"\n', "oar/_version.py"),
                ('[tool.pdm.version]\nsource = "scm"\nwrite_to = "oar/_version.py"\n', "lib/oar/_version.py", "oar/_version.py",
                 "src/oar/_version.py"),
                ('[tool.versioningit.write]\nfile = "src/oar/_version.py"\n', "src/oar/_version.py"),
                ('[[tool.scikit-build.generate]]\npath = "a.py"\n\n[[tool.scikit-build.generate]]\npath = "b.py"\n', "a.py", "b.py"),
                ('[tool.setuptools_scm]\nversion_file = "../../outside.py"\n',), ("[tool.setuptools_scm]\n",),
                ('[tool.versioneer]\nversionfile_source = "src/oar/_version.py"\n',),
                ('[tool.hatch.version]\npath = "src/oar/_version.py"\n',), ('[tool.pdm.version]\nsource = "file"\npath = "a.py"\n',),
                ('[tool.hatch.build.hooks.version]\npath = "oar/_version.py"\npattern = true\n',),
                ('[tool.hatch.build.hooks.version]\npattern = "v = (.*)"\npath = "oar/_version.py"\n',),
                ('[tool.hatch.build.hooks.custom]\npath = "hatch_build.py"\n',), ('[tool.other]\nversion_file = "a.py"\n',),
                ('# [tool.setuptools_scm]\n# version_file = "a.py"\n',), ("[tool.setuptools_scm\nversion_file = 1\n",)):
            with self.subTest(text=text):
                self.assertEqual(sorted(manifests.written("pyproject.toml", text)), [path for path in expected if "web/web" not in path])
                self.assertEqual(sorted(manifests.written("web/pyproject.toml", text)),
                                 [path if path.startswith("web/") else "web/" + path for path in expected])

    def test_files_that_setup_py_writes(self):
        for given, *expected in (
                ("use_scm_version={'write_to': 'src/oar/_version.py'}", "src/oar/_version.py"),
                ("use_scm_version=dict(version_scheme='post-release', version_file=\"oar/_version.py\")", "oar/_version.py"),
                ("use_scm_version={\n        'write_to_template': \"v = '{version}'\",\n        'write_to': 'oar/_version.py',\n    }", "oar/_version.py"),
                ("use_scm_version=True",), ("use_scm_version={'write_to_template': 'x'}",), ("options={'write_to': 'oar/_version.py'}",)):
            with self.subTest(given=given):
                text = f"from setuptools import setup\n\nsetup(\n    name='oar', {given})\n"
                self.assertEqual(sorted(manifests.written("setup.py", text)), expected)

    @unittest.skipIf(tomllib is None, "tomllib came with Python 3.11")
    def test_same_references_as_tomllib(self):
        reference = re.compile(r"[\w.]+(?<!\.py):[\w.]+( \[\w+\])?")
        values = [value for _, value in walk(tomllib.loads(PYPROJECT)) if reference.fullmatch(value)]
        found = [item.text for item in manifests.parse("pyproject.toml", PYPROJECT).dotted if ":" in item.text]
        self.assertEqual(sorted(found), sorted(values))

    def test_toml_notations(self):
        for text, expected in (
                ('a.b."c d".e = "m:x"', 1), ("[a]\nb = 'm:x'\r\n", 1), ('a = {b = {c = ["n", "m:x"]}}', 1),
                ('a = [\n  ["m.n:x"], # ]\n]', 1), ('[a.b] # "m:x"\nc = 1979-05-27 07:32:00\nd = "m:x"', 1),
                ('a = ""\nb = "m:x"', 1), ('a = """""""\nb = "m:x"', 1), ('a =\nb = "m:x"', 1),
                ('"m:x" = 1', 0), ('a = "\\"m:x\\""', 0), ('a = """m:x"""', 0), ("a = '''\nb = \"m:x\"\n'''", 0),
                ('a = "open\nb = "m:x"', 0), ('a = ]\nb = "m:x"', 0), ('a = "m"', 0), ('a = "m:"', 0),
                ('a = ":x"', 0), ('a = "m::x"', 0), ('a = "m: x"', 0), ('a = "m:x y"', 0), ('a = "3:x"', 0),
                ('a = "a-b:x"', 0), ('a = "a.py:x"', 0), ('a = "pyproject.toml:x.y"', 0), ('a = "http://x"', 0)):
            with self.subTest(text=text):
                self.assertEqual(len(manifests.parse("pyproject.toml", text).dotted), expected)

    def test_setup_cfg(self):
        for text in (SETUP, SETUP.replace("\n", "\r\n")):
            self.assertEqual(modules("setup.cfg", text), [
                ("kettle.__version__", 3), ("kettle.console.main", 7), ("kettle.web.serve", 9), ("kettle.steam", 11),
                ("kettle.window.main", 12), ("site.settings.test", 15)])

    def test_files_named_in_setup_cfg(self):
        text = ("[metadata]\nlong_description = file: README.md, docs/CHANGES.md\nversion = file: VERSION\ndescription = a file: x.md\n"
                "license_files = LICENSE*\n[options]\ninstall_requires = file: requirements.txt\n[other]\na = file: no.md\n")
        found = manifests.parse("web/setup.cfg", text)
        self.assertEqual([(file.paths, file.line, file.optional) for file in found.files], [
            (("web/README.md",), 2, True), (("web/docs/CHANGES.md",), 2, True), (("web/VERSION",), 3, True),
            (("web/requirements.txt",), 7, True)])
        self.assertEqual(found.dotted, ())

    def test_pytest_ini(self):
        text = "[pytest]\n# DJANGO_SETTINGS_MODULE = a.no\nDJANGO_SETTINGS_MODULE: site.settings\n"
        self.assertEqual(modules("pytest.ini", text), [("site.settings", 3)])
        for text in ("[tool:pytest]\nDJANGO_SETTINGS_MODULE = a.b\n", "[pytest]\nDJANGO_SETTINGS_MODULE = a/b.py\n",
                     "[pytest]\n[other]\nDJANGO_SETTINGS_MODULE = a.b\n", "[pytest]\naddopts = --ds=a.b\n"):
            self.assertEqual(manifests.parse("pytest.ini", text), needs.Found())


class EveryManifestTests(unittest.TestCase):
    def test_names(self):
        names = ("package.json", "tsconfig.json", "tsconfig.base.json", "jsconfig.json", "jest.config.json",
                 ".eslintrc", ".eslintrc.json", ".babelrc", ".babelrc.json", "babel.config.json",
                 "pyproject.toml", "setup.cfg", "pytest.ini")
        for name in names:
            for folder in ("", "a/", "a/b c/"):
                self.assertTrue(manifests.is_manifest(folder + name), folder + name)
            self.assertFalse(manifests.is_manifest("node_modules/a/" + name), name)
            self.assertFalse(manifests.is_manifest("a/node_modules/" + name), name)
        for name in ("package-lock.json", "my-package.json", "package.json5", "package.json/a", "tsconfig.js",
                     "xtsconfig.json", "tsconfig.json\n", "jest.config.js", ".eslintrc.js", "babel.config.js",
                     "setup.py", "tox.ini", ""):
            self.assertFalse(manifests.is_manifest(name), name)
            self.assertEqual(manifests.parse(name, PACKAGE), needs.Found())

    def test_documents_without_keys(self):
        for name in ("package.json", "tsconfig.json", "jest.config.json", ".eslintrc", ".babelrc", "pyproject.toml"):
            for text in ("", '"./x.js"', '["./x.js"]', "{}", "null"):
                self.assertEqual(manifests.parse(name, text), needs.Found(), (name, text))

    def test_damaged_text(self):
        rng = random.Random(3)
        script = '{"scripts": {"a": "(cd b && node \'c.js\') > d || [ -f e ] && node -r ./f g.js"}}'
        for path, sample in (("package.json", PACKAGE), ("package.json", script), ("tsconfig.json", JSON),
                             (".eslintrc", JSON), ("jest.config.json", json.dumps(JEST)),
                             ("pyproject.toml", PYPROJECT), ("setup.cfg", SETUP)):
            for _ in range(150):
                text = sample
                for _ in range(rng.randrange(1, 4)):
                    place, odd = rng.randrange(len(text)), rng.choice("\"'\\{}[]:,=#/*\n\0\ud800$()&|;")
                    text = text[:place] + odd + text[place + rng.randrange(3):]
                self.assertIsInstance(manifests.parse(path, text), needs.Found)

    def test_recursion_error_gives_nothing(self):
        with mock.patch.dict(manifests._READERS, {"pytest.ini": mock.Mock(side_effect=RecursionError)}):
            self.assertEqual(manifests.parse("pytest.ini", "[pytest]\n"), needs.Found())

    def test_time_for_one_long_value(self):
        for path, text in (("setup.cfg", "[metadata]\nlong_description = file:" + " " * 50_000 + "\n"),
                           ("package.json", json.dumps({"main": "a.js", "scripts": {"start": "node " + "-/node " * 8_000 + "x"}}))):
            with self.subTest(path=path):
                started = time.process_time()
                manifests.parse(path, text)
                self.assertLess(time.process_time() - started, 1)

    def test_time_grows_with_size_only(self):
        size, started = 200_000, time.process_time()
        for path, head, pieces in (
                ("package.json", "", ("[", '{"a":', '"', '"\\', '"a",', "/*", "/", " ", "\n", "//\n", "]}", "a")),
                ("package.json", '{"main": ["', ('./a","', "a/", "../", "\\n", "a")),
                ("package.json", '{"scripts": {', ('"a": "%s",' % (command * (9_000 // len(command))) for command in (
                    "(", ")", ";", "$", "a ", ">a ", "-r ./a ", "A=1 ", "(cd a;", "node a.js;", "cd a&&", "test a;"))),
                ("pyproject.toml", "", ("[", "]", '"', "'", '"""', "'''", '"\\', "a.", "a=", "a=[", "a={", '"a:b",',
                                        "\n", "#\n", 'a="b:c"\n')),
                ("setup.cfg", "[options.entry_points]\n", ("[", "a", "=", " = a:b\n", "a.", "a:b [", " ", "[x]\n")),
                ("pytest.ini", "[pytest]\n", ("a", "SETTINGS_MODULE", "A_SETTINGS_MODULE = a.b\n", " ", "a."))):
            for piece in pieces:
                manifests.parse(path, head + piece * (size // len(piece)))
        self.assertLess(time.process_time() - started, 20)


if __name__ == "__main__":
    unittest.main()
