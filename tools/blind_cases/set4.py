CASES = [{'id': 'r4-npm-workspace-main-untracked',
  'category': 'workspaces',
  'label': 'omission',
  'head': {'package.json': '{"private": true, "workspaces": ["packages/*", "services/*"]}\n',
           'packages/queue/package.json': '{"name": "@heron/queue", "version": "0.0.0"}\n',
           'services/mailer/package.json': '{"name": "mailer", "dependencies": {"@heron/queue": "*"}}\n',
           'services/mailer/index.js': 'module.exports = { send: (m) => m };\n'},
  'index': {'packages/queue/package.json': '{"name": "@heron/queue", "version": "0.1.0", "main": '
                                           '"lib/queue.js"}\n',
            'services/mailer/index.js': 'const { createQueue } = require("@heron/queue");\n'
                                        '\n'
                                        'const outbox = createQueue("mail");\n'
                                        '\n'
                                        'module.exports = { send: (m) => outbox.push(m) };\n'},
  'worktree': {'packages/queue/lib/queue.js': 'exports.createQueue = (name) => {\n'
                                              '  const items = [];\n'
                                              '  return { name, push: (x) => items.push(x) };\n'
                                              '};\n'},
  'expect': [{'missing': 'packages/queue/lib/queue.js', 'importer': 'services/mailer/index.js', 'line': 1}]},
 {'id': 'r4-pnpm-conditional-import-branch',
  'category': 'workspaces',
  'label': 'omission',
  'head': {'pnpm-workspace.yaml': 'packages:\n  - "libs/**"\n  - "apps/*"\n  - "!**/examples/**"\n',
           'package.json': '{"private": true, "packageManager": "pnpm@9.1.0"}\n',
           'libs/design/tokens/package.json': '{\n'
                                              '  "name": "@otter/tokens",\n'
                                              '  "exports": {\n'
                                              '    ".": {\n'
                                              '      "import": "./index.mjs",\n'
                                              '      "require": "./index.cjs"\n'
                                              '    }\n'
                                              '  }\n'
                                              '}\n',
           'libs/design/tokens/index.cjs': 'module.exports = { space: 4 };\n',
           'apps/site/package.json': '{"name": "site", "dependencies": {"@otter/tokens": "workspace:^"}}\n',
           'apps/site/build.mjs': 'export const gap = 4;\n'},
  'index': {'apps/site/build.mjs': 'import { space } from "@otter/tokens";\n'
                                   '\n'
                                   'export const gap = space * 2;\n'},
  'worktree': {'libs/design/tokens/index.mjs': 'export const space = 4;\n'},
  'expect': [{'missing': 'libs/design/tokens/index.mjs', 'importer': 'apps/site/build.mjs', 'line': 1}]},
 {'id': 'r4-yarn-object-workspaces-subpath-pattern',
  'category': 'workspaces',
  'label': 'omission',
  'head': {'package.json': '{\n'
                           '  "private": true,\n'
                           '  "workspaces": {\n'
                           '    "packages": ["modules/*"],\n'
                           '    "nohoist": []\n'
                           '  }\n'
                           '}\n',
           'yarn.lock': '# yarn lockfile v1\n',
           'modules/toolbox/package.json': '{\n'
                                           '  "name": "@ibis/toolbox",\n'
                                           '  "exports": {\n'
                                           '    "./*": "./src/*.js",\n'
                                           '    "./internal/*": null\n'
                                           '  }\n'
                                           '}\n',
           'modules/toolbox/src/chunk.js': 'exports.chunk = (a, n) => [a.slice(0, n), a.slice(n)];\n',
           'modules/cli/package.json': '{"name": "@ibis/cli", "dependencies": {"@ibis/toolbox": "*"}}\n',
           'modules/cli/src/run.js': 'const { chunk } = require("@ibis/toolbox/chunk");\n'
                                     '\n'
                                     'module.exports = chunk([1, 2, 3], 2);\n'},
  'index': {'modules/cli/src/run.js': 'const { chunk } = require("@ibis/toolbox/chunk");\n'
                                      'const { unique } = require("@ibis/toolbox/unique");\n'
                                      '\n'
                                      'module.exports = chunk(unique([1, 2, 2, 3]), 2);\n'},
  'worktree': {'modules/toolbox/src/unique.js': 'exports.unique = (a) => [...new Set(a)];\n'},
  'expect': [{'missing': 'modules/toolbox/src/unique.js', 'importer': 'modules/cli/src/run.js', 'line': 2}]},
 {'id': 'r4-workspace-main-is-ignored-dist-name-unstaged',
  'category': 'workspaces',
  'label': 'omission',
  'head': {'.gitignore': 'node_modules\ndist/\n',
           'package.json': '{"private": true, "workspaces": ["packages/*"]}\n',
           'packages/geo/package.json': '{\n'
                                        '  "name": "@swift/geo",\n'
                                        '  "main": "dist/index.js",\n'
                                        '  "types": "dist/index.d.ts",\n'
                                        '  "scripts": {"build": "tsc -p ."}\n'
                                        '}\n',
           'packages/geo/tsconfig.json': '{"compilerOptions": {"rootDir": "src", "outDir": "dist", '
                                         '"declaration": true}}\n',
           'packages/geo/src/index.ts': 'export function bearing(a: number, b: number): number {\n'
                                        '  return (b - a + 360) % 360;\n'
                                        '}\n',
           'packages/map/package.json': '{"name": "@swift/map", "dependencies": {"@swift/geo": "*"}}\n',
           'packages/map/src/compass.ts': 'import { bearing } from "@swift/geo";\n'
                                          '\n'
                                          'export const north = bearing(0, 0);\n'},
  'index': {'packages/map/src/compass.ts': 'import { bearing, cardinal } from "@swift/geo";\n'
                                           '\n'
                                           'export const north = cardinal(bearing(0, 0));\n'},
  'worktree': {'packages/geo/src/index.ts': 'export function bearing(a: number, b: number): number {\n'
                                            '  return (b - a + 360) % 360;\n'
                                            '}\n'
                                            '\n'
                                            'export function cardinal(deg: number): string {\n'
                                            '  return "NESW"[Math.round(deg / 90) % 4];\n'
                                            '}\n',
               'packages/geo/dist/index.js': 'exports.bearing = (a, b) => (b - a + 360) % 360;\n'
                                             'exports.cardinal = (deg) => "NESW"[Math.round(deg / 90) % '
                                             '4];\n',
               'packages/geo/dist/index.d.ts': 'export declare function bearing(a: number, b: number): '
                                               'number;\n'
                                               'export declare function cardinal(deg: number): string;\n'},
  'expect': [{'missing': 'packages/geo/src/index.ts', 'importer': 'packages/map/src/compass.ts', 'line': 1}]},
 {'id': 'r4-package-imports-node-condition',
  'category': 'package-imports',
  'label': 'omission',
  'head': {'package.json': '{"name": "curlew", "type": "module"}\n',
           'src/log/browser.js': 'export const log = (m) => m;\n',
           'src/start.js': 'export const start = () => 1;\n'},
  'index': {'package.json': '{\n'
                            '  "name": "curlew",\n'
                            '  "type": "module",\n'
                            '  "imports": {\n'
                            '    "#log": {\n'
                            '      "node": "./src/log/node.js",\n'
                            '      "default": "./src/log/browser.js"\n'
                            '    }\n'
                            '  }\n'
                            '}\n',
            'src/start.js': 'import { log } from "#log";\n\nexport const start = () => log("started");\n'},
  'worktree': {'src/log/node.js': 'export const log = (m) => process.stderr.write(m + "\\n");\n'},
  'expect': [{'missing': 'src/log/node.js', 'importer': 'src/start.js', 'line': 1}]},
 {'id': 'r4-package-imports-entry-unstaged',
  'category': 'package-imports',
  'label': 'omission',
  'head': {'package.json': '{\n'
                           '  "name": "dunlin",\n'
                           '  "type": "module",\n'
                           '  "imports": {\n'
                           '    "#env": "./config/env.js"\n'
                           '  }\n'
                           '}\n',
           'config/env.js': 'export const env = "test";\n',
           'config/flags.js': 'export const flags = { beta: false };\n',
           'app/menu.js': 'import { env } from "#env";\n\nexport const menu = [env];\n'},
  'index': {'app/menu.js': 'import { env } from "#env";\n'
                           'import { flags } from "#flags";\n'
                           '\n'
                           'export const menu = flags.beta ? [env, "beta"] : [env];\n'},
  'worktree': {'package.json': '{\n'
                               '  "name": "dunlin",\n'
                               '  "type": "module",\n'
                               '  "imports": {\n'
                               '    "#env": "./config/env.js",\n'
                               '    "#flags": "./config/flags.js"\n'
                               '  }\n'
                               '}\n'},
  'expect': [{'missing': 'package.json', 'importer': 'app/menu.js', 'line': 2}]},
 {'id': 'r4-tsconfig-array-extends-paths',
  'category': 'tsconfig',
  'label': 'omission',
  'head': {'tsconfig.strict.json': '{"compilerOptions": {"strict": true}}\n',
           'tsconfig.paths.json': '{\n'
                                  '  "compilerOptions": {\n'
                                  '    "paths": { "@model/*": ["./source/model/*"] }\n'
                                  '  }\n'
                                  '}\n',
           'tsconfig.json': '{\n'
                            '  "extends": ["./tsconfig.strict.json", "./tsconfig.paths.json"],\n'
                            '  "include": ["source"]\n'
                            '}\n',
           'source/model/seat.ts': 'export type Seat = { row: number };\n',
           'source/booking.ts': 'export {};\n'},
  'index': {'source/booking.ts': 'import type { Seat } from "@model/seat";\n'
                                 'import { priceOf } from "@model/price";\n'
                                 '\n'
                                 'export const book = (seats: Seat[]) => seats.reduce((sum, s) => sum + '
                                 'priceOf(s), 0);\n'},
  'worktree': {'source/model/price.ts': 'import type { Seat } from "./seat";\n'
                                        '\n'
                                        'export const priceOf = (s: Seat) => (s.row < 5 ? 40 : 25);\n'},
  'expect': [{'missing': 'source/model/price.ts', 'importer': 'source/booking.ts', 'line': 2}]},
 {'id': 'r4-tsconfig-spec-project-own-alias',
  'category': 'tsconfig',
  'label': 'omission',
  'head': {'tsconfig.json': '{\n'
                            '  "files": [],\n'
                            '  "references": [{ "path": "./src" }, { "path": "./spec" }]\n'
                            '}\n',
           'src/tsconfig.json': '{"compilerOptions": {"composite": true}, "include": ["."]}\n',
           'spec/tsconfig.json': '{\n'
                                 '  "compilerOptions": {\n'
                                 '    "composite": true,\n'
                                 '    "paths": { "support/*": ["./support/*"] }\n'
                                 '  },\n'
                                 '  "references": [{ "path": "../src" }],\n'
                                 '  "include": ["."]\n'
                                 '}\n',
           'src/lift.ts': 'export const lift = (kg: number) => kg * 9.8;\n'},
  'index': {'spec/lift.spec.ts': 'import { strictEqual } from "node:assert";\n'
                                 '\n'
                                 'import { lift } from "../src/lift";\n'
                                 'import { nearly } from "support/nearly";\n'
                                 '\n'
                                 'strictEqual(nearly(lift(10), 98), true);\n'},
  'worktree': {'spec/support/nearly.ts': 'export const nearly = (a: number, b: number) => Math.abs(a - b) < '
                                         '1e-6;\n'},
  'expect': [{'missing': 'spec/support/nearly.ts', 'importer': 'spec/lift.spec.ts', 'line': 4}]},
 {'id': 'r4-py-multi-pyproject-export-unstaged',
  'category': 'py-monorepo',
  'label': 'omission',
  'head': {'libs/schema/pyproject.toml': '[project]\nname = "plover-schema"\nversion = "1.0"\n',
           'libs/schema/plover_schema/__init__.py': 'from plover_schema.reading import Reading\n',
           'libs/schema/plover_schema/reading.py': 'class Reading:\n    pass\n',
           'services/ingest/pyproject.toml': '[project]\n'
                                             'name = "plover-ingest"\n'
                                             'version = "1.0"\n'
                                             'dependencies = ["plover-schema"]\n'
                                             '\n'
                                             '[tool.uv.sources]\n'
                                             'plover-schema = { path = "../../libs/schema", editable = true '
                                             '}\n',
           'services/ingest/plover_ingest/__init__.py': '',
           'services/ingest/plover_ingest/handler.py': 'from plover_schema import Reading\n'
                                                       '\n'
                                                       '\n'
                                                       'def handle(body):\n'
                                                       '    return Reading()\n'},
  'index': {'libs/schema/plover_schema/alarm.py': 'class Alarm:\n    pass\n',
            'services/ingest/plover_ingest/handler.py': 'from plover_schema import Alarm, Reading\n'
                                                        '\n'
                                                        '\n'
                                                        'def handle(body):\n'
                                                        "    return Alarm() if body.get('alarm') else "
                                                        'Reading()\n'},
  'worktree': {'libs/schema/plover_schema/__init__.py': 'from plover_schema.alarm import Alarm\n'
                                                        'from plover_schema.reading import Reading\n'},
  'expect': [{'missing': 'libs/schema/plover_schema/__init__.py',
              'importer': 'services/ingest/plover_ingest/handler.py',
              'line': 1}]},
 {'id': 'r4-py-setup-cfg-package-dir',
  'category': 'py-monorepo',
  'label': 'omission',
  'head': {'tools/etl/setup.cfg': '[metadata]\n'
                                  'name = etlkit\n'
                                  '\n'
                                  '[options]\n'
                                  'package_dir =\n'
                                  '    = python\n'
                                  'packages = find:\n'
                                  '\n'
                                  '[options.packages.find]\n'
                                  'where = python\n',
           'tools/etl/pyproject.toml': '[build-system]\n'
                                       'requires = ["setuptools"]\n'
                                       'build-backend = "setuptools.build_meta"\n',
           'tools/etl/python/etlkit/__init__.py': '',
           'tools/etl/python/etlkit/extract.py': 'def rows():\n    return [1, 2]\n',
           'web/pyproject.toml': '[project]\nname = "web"\nversion = "0"\n'},
  'index': {'tools/etl/checks/test_load.py': 'from etlkit.extract import rows\n'
                                             'from etlkit.load import load\n'
                                             '\n'
                                             '\n'
                                             'def test_load():\n'
                                             '    assert load(rows()) == 2\n'},
  'worktree': {'tools/etl/python/etlkit/load.py': 'def load(rows):\n    return len(rows)\n'},
  'expect': [{'missing': 'tools/etl/python/etlkit/load.py',
              'importer': 'tools/etl/checks/test_load.py',
              'line': 2}]},
 {'id': 'r4-py-namespace-split-across-dists',
  'category': 'py-monorepo',
  'label': 'omission',
  'head': {'dist-core/pyproject.toml': '[project]\nname = "tern-core"\nversion = "2"\n',
           'dist-core/src/tern/core/__init__.py': '',
           'dist-core/src/tern/core/keys.py': "KEY = b'k'\n",
           'dist-web/pyproject.toml': '[project]\n'
                                      'name = "tern-web"\n'
                                      'version = "2"\n'
                                      'dependencies = ["tern-core"]\n',
           'dist-web/src/tern/web/__init__.py': '',
           'dist-web/src/tern/web/cookies.py': 'def cookie(v):\n    return v\n'},
  'index': {'dist-web/src/tern/web/cookies.py': 'from tern.core.keys import KEY\n'
                                                'from tern.core.signing import sign\n'
                                                '\n'
                                                '\n'
                                                'def cookie(v):\n'
                                                "    return v + '.' + sign(KEY, v)\n"},
  'worktree': {'dist-core/src/tern/core/signing.py': 'import hmac\n'
                                                     '\n'
                                                     '\n'
                                                     'def sign(key, v):\n'
                                                     '    return hmac.new(key, v.encode(), '
                                                     "'sha256').hexdigest()\n"},
  'expect': [{'missing': 'dist-core/src/tern/core/signing.py',
              'importer': 'dist-web/src/tern/web/cookies.py',
              'line': 2}]},
 {'id': 'r4-py-replaced-by-installed-one-caller-left',
  'category': 'local-to-installed',
  'label': 'omission',
  'head': {'requirements.txt': 'flask==3.0.3\n',
           'press/__init__.py': '',
           'press/slugify.py': "def slugify(s):\n    return s.lower().replace(' ', '-')\n",
           'press/posts.py': 'from press.slugify import slugify\n\n\ndef url(p):\n    return slugify(p)\n',
           'press/feeds.py': 'from press.slugify import slugify\n'
                             '\n'
                             '\n'
                             'def guid(p):\n'
                             "    return 'post:' + slugify(p)\n"},
  'index': {'requirements.txt': 'flask==3.0.3\npython-slugify==8.0.4\n',
            'press/slugify.py': None,
            'press/posts.py': 'from slugify import slugify\n\n\ndef url(p):\n    return slugify(p)\n'},
  'worktree': {'press/feeds.py': 'from slugify import slugify\n'
                                 '\n'
                                 '\n'
                                 'def guid(p):\n'
                                 "    return 'post:' + slugify(p)\n"},
  'expect': [{'missing': 'press/feeds.py', 'importer': 'press/feeds.py', 'line': 1}]},
 {'id': 'r4-py-vendored-submodule-untracked',
  'category': 'vendored',
  'label': 'omission',
  'head': {'pyproject.toml': '[project]\nname = "stork"\nversion = "5"\ndependencies = ["attrlite>=2"]\n',
           'stork/__init__.py': '',
           'stork/_vendor/__init__.py': '',
           'stork/_vendor/attrlite/__init__.py': 'def define(cls):\n    return cls\n',
           'stork/model.py': 'from stork._vendor.attrlite import define\n'
                             '\n'
                             '\n'
                             '@define\n'
                             'class Crate:\n'
                             '    pass\n'},
  'index': {'stork/model.py': 'from stork._vendor.attrlite import define\n'
                              'from stork._vendor.attrlite.converters import to_int\n'
                              '\n'
                              '\n'
                              '@define\n'
                              'class Crate:\n'
                              "    weight = to_int('3')\n"},
  'worktree': {'stork/_vendor/attrlite/converters.py': 'def to_int(v):\n    return int(v)\n'},
  'expect': [{'missing': 'stork/_vendor/attrlite/converters.py', 'importer': 'stork/model.py', 'line': 2}]},
 {'id': 'r4-py-lazy-init-with-type-checking-mirror',
  'category': 'lazy-exports',
  'label': 'omission',
  'head': {'kiln/__init__.py': '', 'kiln/glaze.py': 'class Glaze:\n    pass\n', 'fire.py': "print('cold')\n"},
  'index': {'kiln/__init__.py': 'import importlib\n'
                                'from typing import TYPE_CHECKING\n'
                                '\n'
                                'if TYPE_CHECKING:\n'
                                '    from kiln.glaze import Glaze\n'
                                '    from kiln.schedule import Schedule\n'
                                '\n'
                                '_WHERE = {"Glaze": "kiln.glaze", "Schedule": "kiln.schedule"}\n'
                                '\n'
                                '\n'
                                'def __getattr__(name):\n'
                                '    try:\n'
                                '        module = importlib.import_module(_WHERE[name])\n'
                                '    except KeyError:\n'
                                '        raise AttributeError(name) from None\n'
                                '    return getattr(module, name)\n',
            'fire.py': 'import kiln\n\nprint(kiln.Glaze)\n'},
  'worktree': {'kiln/schedule.py': 'class Schedule:\n    steps = (600, 1040)\n'},
  'expect': [{'missing': 'kiln/schedule.py', 'importer': 'kiln/__init__.py', 'line': 6}]},
 {'id': 'r4-cjs-getter-export-untracked',
  'category': 'lazy-exports',
  'label': 'omission',
  'head': {'package.json': '{"name": "sheetry"}\n',
           'lib/index.js': 'module.exports = {\n'
                           '  get json() {\n'
                           '    return require("./writers/json");\n'
                           '  },\n'
                           '};\n',
           'lib/writers/json.js': 'module.exports = (rows) => JSON.stringify(rows);\n',
           'bin/export.js': 'module.exports = require("../lib").json([1]);\n'},
  'index': {'lib/index.js': 'module.exports = {\n'
                            '  get json() {\n'
                            '    return require("./writers/json");\n'
                            '  },\n'
                            '  get csv() {\n'
                            '    return require("./writers/csv");\n'
                            '  },\n'
                            '};\n',
            'bin/export.js': 'const writers = require("../lib");\n'
                             '\n'
                             'module.exports = [writers.json([1]), writers.csv([1])];\n'},
  'worktree': {'lib/writers/csv.js': 'module.exports = (rows) => rows.join(",");\n'},
  'expect': [{'missing': 'lib/writers/csv.js', 'importer': 'lib/index.js', 'line': 6}]},
 {'id': 'r4-py-type-checking-name-unstaged',
  'category': 'type-checking',
  'label': 'omission',
  'head': {'crane/__init__.py': '',
           'crane/loads.py': 'class Load:\n    kg = 0\n',
           'crane/hoist.py': 'def hoist(load):\n    return load.kg\n'},
  'index': {'crane/hoist.py': 'from __future__ import annotations\n'
                              '\n'
                              'import typing as t\n'
                              '\n'
                              'if t.TYPE_CHECKING:\n'
                              '    from crane.loads import Load, Manifest\n'
                              '\n'
                              '\n'
                              'def hoist(load: Load, manifest: Manifest) -> int:\n'
                              '    return load.kg + len(manifest.items)\n'},
  'worktree': {'crane/loads.py': 'class Load:\n'
                                 '    kg = 0\n'
                                 '\n'
                                 '\n'
                                 'class Manifest:\n'
                                 '    items: list[Load] = []\n'},
  'expect': [{'missing': 'crane/loads.py', 'importer': 'crane/hoist.py', 'line': 6}]},
 {'id': 'r4-ts-declaration-only-module-untracked',
  'category': 'stubs',
  'label': 'omission',
  'head': {'tsconfig.json': '{"compilerOptions": {"strict": true}}\n',
           'src/report.ts': 'export const report = (n: number) => n;\n'},
  'index': {'src/report.ts': 'import type { Telemetry } from "./telemetry";\n'
                             '\n'
                             'export const report = (t: Telemetry) => t.samples.length;\n'},
  'worktree': {'src/telemetry.d.ts': 'export interface Telemetry {\n  samples: number[];\n}\n'},
  'expect': [{'missing': 'src/telemetry.d.ts', 'importer': 'src/report.ts', 'line': 1}]},
 {'id': 'r4-py-dotted-import-untracked-leaf',
  'category': 'py-untracked',
  'label': 'omission',
  'head': {'feeds/__init__.py': '',
           'feeds/formats/__init__.py': '',
           'feeds/formats/rss.py': 'def parse(s):\n    return s\n',
           'feeds/poll.py': 'import feeds.formats.rss\n'
                            '\n'
                            '\n'
                            'def poll(s):\n'
                            '    return feeds.formats.rss.parse(s)\n'},
  'index': {'feeds/poll.py': 'import feeds.formats.atom, feeds.formats.rss\n'
                             '\n'
                             '\n'
                             'def poll(s):\n'
                             "    if '<feed' in s:\n"
                             '        return feeds.formats.atom.parse(s)\n'
                             '    return feeds.formats.rss.parse(s)\n'},
  'worktree': {'feeds/formats/atom.py': 'def parse(s):\n    return s.strip()\n'},
  'expect': [{'missing': 'feeds/formats/atom.py', 'importer': 'feeds/poll.py', 'line': 1}]},
 {'id': 'r4-py-exception-class-unstaged',
  'category': 'py-partial',
  'label': 'omission',
  'head': {'ferry/__init__.py': '',
           'ferry/errors.py': 'class FerryError(Exception):\n    pass\n',
           'ferry/booking.py': 'def book(seats, n):\n    return seats - n\n'},
  'index': {'ferry/booking.py': 'from .errors import FerryError, Overbooked\n'
                                '\n'
                                '\n'
                                'def book(seats, n):\n'
                                '    if n < 1:\n'
                                '        raise FerryError(n)\n'
                                '    if n > seats:\n'
                                '        raise Overbooked(n - seats)\n'
                                '    return seats - n\n'},
  'worktree': {'ferry/errors.py': 'class FerryError(Exception):\n'
                                  '    pass\n'
                                  '\n'
                                  '\n'
                                  'class Overbooked(FerryError):\n'
                                  '    pass\n'},
  'expect': [{'missing': 'ferry/errors.py', 'importer': 'ferry/booking.py', 'line': 1}]},
 {'id': 'r4-py-main-guard-import-untracked',
  'category': 'py-untracked',
  'label': 'omission',
  'head': {'bench/__init__.py': '', 'bench/sorts.py': 'def timings():\n    return [3, 1]\n'},
  'index': {'bench/sorts.py': 'def timings():\n'
                              '    return [3, 1]\n'
                              '\n'
                              '\n'
                              'if __name__ == "__main__":\n'
                              '    from bench.chart import bars\n'
                              '\n'
                              '    print(bars(timings()))\n'},
  'worktree': {'bench/chart.py': "def bars(values):\n    return '\\n'.join('#' * v for v in values)\n"},
  'expect': [{'missing': 'bench/chart.py', 'importer': 'bench/sorts.py', 'line': 6}]},
 {'id': 'r4-py-package-renamed-conftest-stale',
  'category': 'py-rename',
  'label': 'omission',
  'head': {'nestbox/__init__.py': '',
           'nestbox/camera.py': 'class Camera:\n    on = False\n',
           'tests/helpers.py': 'from nestbox.camera import Camera\n\n\ndef camera():\n    return Camera()\n',
           'cli.py': 'from nestbox.camera import Camera\n\nprint(Camera.on)\n'},
  'moves': [('nestbox', 'birdhouse')],
  'index': {'cli.py': 'from birdhouse.camera import Camera\n\nprint(Camera.on)\n'},
  'worktree': {'tests/helpers.py': 'from birdhouse.camera import Camera\n'
                                   '\n'
                                   '\n'
                                   'def camera():\n'
                                   '    return Camera()\n'},
  'expect': [{'missing': 'tests/helpers.py', 'importer': 'tests/helpers.py', 'line': 1}]},
 {'id': 'r4-ts-dotted-filename-untracked',
  'category': 'js-untracked',
  'label': 'omission',
  'head': {'src/users/users.service.ts': 'export class UsersService {}\n'},
  'index': {'src/users/users.service.ts': 'import { BaseService } from "../common/base.service";\n'
                                          '\n'
                                          'export class UsersService extends BaseService {\n'
                                          '  table = "users";\n'
                                          '}\n'},
  'worktree': {'src/common/base.service.ts': 'export abstract class BaseService {\n'
                                             '  abstract table: string;\n'
                                             '}\n'},
  'expect': [{'missing': 'src/common/base.service.ts', 'importer': 'src/users/users.service.ts', 'line': 1}]},
 {'id': 'r4-js-export-list-shrunk-caller-unstaged',
  'category': 'js-rename',
  'label': 'omission',
  'head': {'src/dates.js': 'const iso = (d) => d.toISOString();\n'
                           'const year = (d) => d.getFullYear();\n'
                           '\n'
                           'export { iso, year };\n',
           'src/footer.js': 'import { year as currentYear } from "./dates.js";\n'
                            '\n'
                            'export const footer = `(c) ${currentYear(new Date(0))}`;\n'},
  'index': {'src/dates.js': 'const iso = (d) => d.toISOString();\n\nexport { iso };\n'},
  'worktree': {'src/footer.js': 'export const footer = `(c) ${new Date(0).getFullYear()}`;\n'},
  'expect': [{'missing': 'src/footer.js', 'importer': 'src/footer.js', 'line': 1}]},
 {'id': 'r4-ts-import-equals-require',
  'category': 'js-untracked',
  'label': 'omission',
  'head': {'tsconfig.json': '{"compilerOptions": {"module": "commonjs", "strict": true}}\n',
           'src/boot.ts': 'export = 1;\n'},
  'index': {'src/boot.ts': 'import settings = require("./settings");\n'
                           '\n'
                           'const port: number = settings.port;\n'
                           '\n'
                           'export = port;\n'},
  'worktree': {'src/settings.ts': 'const settings = { port: 7000 };\n\nexport = settings;\n'},
  'expect': [{'missing': 'src/settings.ts', 'importer': 'src/boot.ts', 'line': 1}]},
 {'id': 'r4-ts-inline-import-type',
  'category': 'js-untracked',
  'label': 'omission',
  'head': {'src/context.ts': 'export type Context = { user: string };\n'},
  'index': {'src/context.ts': 'export type Context = {\n'
                              '  user: string;\n'
                              '  session: import("./session").Session | null;\n'
                              '};\n'},
  'worktree': {'src/session.ts': 'export interface Session {\n  id: string;\n  expires: number;\n}\n'},
  'expect': [{'missing': 'src/session.ts', 'importer': 'src/context.ts', 'line': 3}]},
 {'id': 'r4-pnpm-dist-conditions-with-subpath',
  'category': 'workspaces',
  'label': 'intact',
  'head': {'.gitignore': 'node_modules\n**/dist\n',
           'pnpm-workspace.yaml': 'packages:\n  - packages/*\n',
           'packages/store/package.json': '{\n'
                                          '  "name": "@egret/store",\n'
                                          '  "exports": {\n'
                                          '    ".": {\n'
                                          '      "types": "./dist/index.d.ts",\n'
                                          '      "import": "./dist/index.js",\n'
                                          '      "require": "./dist/index.cjs"\n'
                                          '    },\n'
                                          '    "./react": {\n'
                                          '      "types": "./dist/react.d.ts",\n'
                                          '      "import": "./dist/react.js"\n'
                                          '    }\n'
                                          '  },\n'
                                          '  "files": ["dist"],\n'
                                          '  "scripts": {"build": "tsup src/index.ts src/react.ts --dts '
                                          '--format esm,cjs"}\n'
                                          '}\n',
           'packages/store/src/index.ts': 'export const createStore = <T>(value: T) => ({ get: () => value '
                                          '});\n',
           'packages/store/src/react.ts': 'export const useStore = <T>(s: { get: () => T }) => s.get();\n',
           'packages/web/package.json': '{"name": "web", "dependencies": {"@egret/store": "workspace:*"}}\n'},
  'index': {'packages/web/src/Counter.tsx': 'import { createStore } from "@egret/store";\n'
                                            'import { useStore } from "@egret/store/react";\n'
                                            '\n'
                                            'const count = createStore(1);\n'
                                            '\n'
                                            'export const Counter = () => '
                                            '<output>{useStore(count)}</output>;\n'},
  'worktree': {'packages/store/dist/index.js': 'export const createStore = (v) => ({ get: () => v });\n',
               'packages/store/dist/react.js': 'export const useStore = (s) => s.get();\n',
               'packages/store/src/vue.ts': 'export const useVueStore = 1;\n'},
  'expect': []},
 {'id': 'r4-workspace-name-also-in-template',
  'category': 'workspaces',
  'label': 'intact',
  'head': {'package.json': '{"private": true, "workspaces": ["packages/*"]}\n',
           'packages/ui/package.json': '{"name": "@wren/ui", "main": "index.js"}\n',
           'packages/ui/index.js': 'exports.Button = () => "button";\nexports.Toast = () => "toast";\n',
           'packages/create-app/package.json': '{"name": "create-wren-app"}\n',
           'packages/create-app/template/ui/package.json': '{"name": "@wren/ui", "main": "index.js"}\n',
           'packages/create-app/template/ui/index.js': 'exports.Button = () => "starter";\n',
           'packages/docs/package.json': '{"name": "docs", "dependencies": {"@wren/ui": "*"}}\n'},
  'index': {'packages/docs/demo.js': 'const { Button, Toast } = require("@wren/ui");\n'
                                     '\n'
                                     'module.exports = [Button(), Toast()];\n'},
  'worktree': {'packages/create-app/template/ui/index.js': 'exports.Button = () => "starter";\n'
                                                           'exports.Link = () => "link";\n'},
  'expect': []},
 {'id': 'r4-js-fixture-copy-of-declared-dependency',
  'category': 'vendored',
  'label': 'intact',
  'head': {'package.json': '{"name": "bundlecheck", "dependencies": {"chalkish": "^5.0.0"}}\n',
           'test/fixtures/project/packages/chalkish/package.json': '{"name": "chalkish", "version": "1.0.0", '
                                                                   '"main": "index.js"}\n',
           'test/fixtures/project/packages/chalkish/index.js': 'exports.red = (s) => s;\n',
           'src/print.js': 'module.exports = (s) => s;\n'},
  'index': {'src/print.js': 'const { bold, red } = require("chalkish");\n'
                            '\n'
                            'module.exports = (s) => bold(red(s));\n'},
  'worktree': {'test/fixtures/project/packages/chalkish/index.js': 'exports.red = (s) => s;\n'
                                                                   'exports.bold = (s) => s;\n'},
  'expect': []},
 {'id': 'r4-py-vendored-old-copy-of-setup-cfg-dependency',
  'category': 'vendored',
  'label': 'intact',
  'head': {'setup.cfg': '[metadata]\n'
                        'name = petrel\n'
                        '\n'
                        '[options]\n'
                        'packages = petrel\n'
                        'install_requires =\n'
                        '    httpish>=2.0\n'
                        '    idna; python_version < "3.9"\n',
           'third_party/httpish/__init__.py': '# 1.x snapshot, only used by the licence audit\n'
                                              'class Client:\n'
                                              '    pass\n',
           'petrel/__init__.py': '',
           'petrel/fetch.py': 'def fetch(u):\n    return u\n'},
  'index': {'petrel/fetch.py': 'from httpish import AsyncClient, Client\n'
                               'from httpish.limits import Limits\n'
                               '\n'
                               '\n'
                               'def fetch(u):\n'
                               '    return AsyncClient, Client, Limits, u\n'},
  'worktree': {'third_party/httpish/limits.py': 'class Limits:\n    pass\n'},
  'expect': []},
 {'id': 'r4-py-pipfile-dependency-with-data-copy',
  'category': 'requirements',
  'label': 'intact',
  'head': {'Pipfile': '[[source]]\n'
                      'url = "https://pypi.example.test/simple"\n'
                      'verify_ssl = true\n'
                      'name = "pypi"\n'
                      '\n'
                      '[packages]\n'
                      'yamlish = "*"\n'
                      '\n'
                      '[dev-packages]\n'
                      'pytest = ">=8"\n',
           'gannet/__init__.py': '',
           'gannet/conf.py': 'def read(s):\n    return s\n'},
  'index': {'gannet/conf.py': 'import yamlish.loader as loader\n'
                              '\n'
                              '\n'
                              'def read(s):\n'
                              '    return loader.load(s)\n'},
  'worktree': {'tests/data/yamlish/loader.py': 'def load(s):\n    raise NotImplementedError\n'},
  'expect': []},
 {'id': 'r4-py-conda-environment-import-name-differs',
  'category': 'requirements',
  'label': 'intact',
  'head': {'environment.yml': 'name: shoal\n'
                              'channels:\n'
                              '  - conda-forge\n'
                              'dependencies:\n'
                              '  - python=3.12\n'
                              '  - scikit-learn>=1.4\n'
                              '  - pip\n'
                              '  - pip:\n'
                              '      - umap-learn==0.5.6\n',
           'shoal/__init__.py': '',
           'shoal/groups.py': 'def groups(x):\n    return [x]\n'},
  'index': {'shoal/groups.py': 'from sklearn.cluster import KMeans\n'
                               'from umap import UMAP\n'
                               '\n'
                               '\n'
                               'def groups(x):\n'
                               '    return KMeans(4).fit_predict(UMAP().fit_transform(x))\n'},
  'worktree': {'research/sklearn/cluster.py': 'class KMeans:\n    """Toy version for the talk."""\n',
               'research/umap.py': 'class UMAP:\n    pass\n'},
  'expect': []},
 {'id': 'r4-py-requirements-include-and-vcs-egg',
  'category': 'requirements',
  'label': 'intact',
  'head': {'requirements/base.txt': '# shared\n'
                                    'click>=8.1 ; python_version >= "3.8"\n'
                                    'git+https://git.example.test/team/ledgerfmt.git@v2#egg=ledgerfmt\n',
           'requirements/dev.txt': '-r base.txt\npytest\n',
           'puffin/__init__.py': '',
           'puffin/show.py': 'def show(x):\n    return x\n'},
  'index': {'puffin/show.py': 'import click\n'
                              'from ledgerfmt import columns\n'
                              '\n'
                              '\n'
                              'def show(rows):\n'
                              '    click.echo(columns(rows))\n'},
  'worktree': {'tools/ledgerfmt.py': "def columns(rows):\n    return ''\n",
               'tools/click.py': "print('click!')\n"},
  'expect': []},
 {'id': 'r4-py-root-module-replaced-callers-unchanged',
  'category': 'local-to-installed',
  'label': 'intact',
  'head': {'setup.py': 'from setuptools import setup\n'
                       '\n'
                       "setup(name='auklet', py_modules=['tabular', 'auklet'], install_requires=[])\n",
           'tabular.py': 'def tabulate(rows):\n    return str(rows)\n',
           'auklet.py': 'from tabular import tabulate\n\n\ndef main():\n    return tabulate([1])\n'},
  'index': {'tabular.py': None,
            'setup.py': 'from setuptools import setup\n'
                        '\n'
                        'setup(\n'
                        "    name='auklet',\n"
                        "    py_modules=['auklet'],\n"
                        "    install_requires=['tabular>=0.9'],\n"
                        ')\n'},
  'expect': []},
 {'id': 'r4-ts-baseurl-module-replaced-by-dependency',
  'category': 'local-to-installed',
  'label': 'intact',
  'head': {'package.json': '{"name": "godwit", "dependencies": {"react": "^18.3.1"}}\n',
           'tsconfig.json': '{"compilerOptions": {"baseUrl": "src", "jsx": "react-jsx"}}\n',
           'src/classnames.ts': 'export default (...c: (string | false)[]) => c.filter(Boolean).join(" ");\n',
           'src/Pill.tsx': 'import classnames from "classnames";\n'
                           '\n'
                           'export const Pill = ({ on }: { on: boolean }) => <i '
                           'className={classnames("pill", on && "on")} />;\n'},
  'index': {'src/classnames.ts': None,
            'package.json': '{"name": "godwit", "dependencies": {"classnames": "^2.5.1", "react": '
                            '"^18.3.1"}}\n'},
  'expect': []},
 {'id': 'r4-package-imports-external-and-conditions',
  'category': 'package-imports',
  'label': 'intact',
  'head': {'package.json': '{\n'
                           '  "name": "sanderling",\n'
                           '  "type": "module",\n'
                           '  "dependencies": {"undici": "^6.0.0"},\n'
                           '  "imports": {\n'
                           '    "#fetch": {"node": "undici", "default": "./src/fetch-browser.js"},\n'
                           '    "#parts/*.js": "./src/parts/*.js"\n'
                           '  }\n'
                           '}\n',
           'src/fetch-browser.js': 'export const fetch = globalThis.fetch;\n',
           'src/parts/head.js': 'export const head = "h";\n'},
  'index': {'src/page.js': 'import { fetch } from "#fetch";\n'
                           'import { head } from "#parts/head.js";\n'
                           '\n'
                           'export const page = () => fetch(`/${head}`);\n'},
  'worktree': {'src/fetch.js': 'export const fetch = () => null;\n',
               'src/parts/tail.js': 'export const tail = "t";\n'},
  'expect': []},
 {'id': 'r4-tsconfig-paths-built-then-source',
  'category': 'tsconfig',
  'label': 'intact',
  'head': {'.gitignore': 'out/\n',
           'tsconfig.base.json': '{\n'
                                 '  "compilerOptions": {\n'
                                 '    "composite": true,\n'
                                 '    "paths": { "@core/*": ["./projects/core/out/*", '
                                 '"./projects/core/src/*"] }\n'
                                 '  }\n'
                                 '}\n',
           'tsconfig.json': '{"files": [], "references": [{"path": "projects/core"}, {"path": '
                            '"projects/app"}]}\n',
           'projects/core/tsconfig.json': '{"extends": "../../tsconfig.base.json", "compilerOptions": '
                                          '{"rootDir": "src", "outDir": "out"}}\n',
           'projects/app/tsconfig.json': '{"extends": "../../tsconfig.base.json", "references": [{"path": '
                                         '"../core"}]}\n',
           'projects/core/src/ring.ts': 'export class Ring<T> {\n  items: T[] = [];\n}\n'},
  'index': {'projects/app/src/main.ts': 'import { Ring } from "@core/ring";\n'
                                        '\n'
                                        'export const ring = new Ring<number>();\n'},
  'worktree': {'projects/core/out/ring.js': 'export class Ring {}\n',
               'projects/core/out/ring.d.ts': 'export declare class Ring<T> {\n  items: T[];\n}\n',
               'projects/app/src/ring.ts': 'export const ring = 1;\n'},
  'expect': []},
 {'id': 'r4-py-same-top-level-module-per-service',
  'category': 'py-monorepo',
  'label': 'intact',
  'head': {'services/mailer/pyproject.toml': '[project]\nname = "mailer"\nversion = "1"\n',
           'services/mailer/settings.py': "QUEUE = 'mail'\n",
           'services/biller/pyproject.toml': '[project]\nname = "biller"\nversion = "1"\n',
           'services/biller/settings.py': "CURRENCY = 'EUR'\n"},
  'index': {'services/mailer/worker.py': 'from settings import QUEUE\n\n\ndef work():\n    return QUEUE\n'},
  'worktree': {'services/biller/settings.py': "CURRENCY = 'EUR'\nQUEUE = 'bills'\n"},
  'expect': []},
 {'id': 'r4-py-enum-members-into-globals',
  'category': 'lazy-exports',
  'label': 'intact',
  'head': {'semaphore_kit/__init__.py': '', 'semaphore_kit/codes.py': 'RED = 1\n'},
  'index': {'semaphore_kit/codes.py': 'import enum\n'
                                      '\n'
                                      '\n'
                                      'class Aspect(enum.IntEnum):\n'
                                      '    RED = 1\n'
                                      '    AMBER = 2\n'
                                      '    GREEN = 3\n'
                                      '\n'
                                      '\n'
                                      'globals().update(Aspect.__members__)\n',
            'semaphore_kit/rules.py': 'from semaphore_kit.codes import AMBER, GREEN, RED\n'
                                      '\n'
                                      'NEXT = {RED: GREEN, GREEN: AMBER, AMBER: RED}\n'},
  'worktree': {'semaphore_kit/legacy_codes.py': 'AMBER = 9\nGREEN = 8\n'},
  'expect': []},
 {'id': 'r4-py-type-checking-typeshed-only-modules',
  'category': 'type-checking',
  'label': 'intact',
  'head': {'murre/__init__.py': '', 'murre/dump.py': 'def dump(x, fp):\n    fp.write(str(x))\n'},
  'index': {'murre/dump.py': 'from __future__ import annotations\n'
                             '\n'
                             'from typing import TYPE_CHECKING\n'
                             '\n'
                             'if TYPE_CHECKING:\n'
                             '    from _typeshed import SupportsWrite\n'
                             '    from _typeshed.wsgi import StartResponse\n'
                             '\n'
                             '\n'
                             'def dump(x: object, fp: SupportsWrite[str]) -> None:\n'
                             '    fp.write(str(x))\n'
                             '\n'
                             '\n'
                             'def app(environ: dict, start: StartResponse) -> list[bytes]:\n'
                             "    start('200 OK', [])\n"
                             "    return [b'ok']\n"},
  'worktree': {'murre/_typeshed_notes.md': 'SupportsWrite lives in typeshed only\n'},
  'expect': []},
 {'id': 'r4-py-stub-and-runtime-generated-names',
  'category': 'stubs',
  'label': 'intact',
  'head': {'razorbill/__init__.py': '',
           'razorbill/ops.py': 'def add(a, b):\n    return a + b\n',
           'razorbill/ops.pyi': 'def add(a: int, b: int) -> int: ...\n'},
  'index': {'razorbill/ops.py': 'import operator as _op\n'
                                '\n'
                                "for _name in ('add', 'sub', 'mul'):\n"
                                '    globals()[_name] = getattr(_op, _name)\n',
            'razorbill/ops.pyi': 'def add(a: int, b: int) -> int: ...\n'
                                 'def sub(a: int, b: int) -> int: ...\n'
                                 'def mul(a: int, b: int) -> int: ...\n',
            'razorbill/calc.py': 'from razorbill.ops import add, mul, sub\n'
                                 '\n'
                                 'ANSWER = sub(mul(6, 8), add(3, 3))\n'},
  'worktree': {'razorbill/calc.pyi': 'ANSWER: int\n'},
  'expect': []},
 {'id': 'r4-ts-dts-beside-js-both-dirty',
  'category': 'stubs',
  'label': 'intact',
  'head': {'src/legacy.js': 'export const area = (r) => 3.14 * r * r;\n',
           'src/legacy.d.ts': 'export declare const area: (r: number) => number;\n',
           'src/disc.ts': 'export {};\n'},
  'index': {'src/disc.ts': 'import { area } from "./legacy.js";\n\nexport const disc = area(2);\n'},
  'worktree': {'src/legacy.js': 'export const area = (r) => 3.14 * r * r;\n'
                                'export const rim = (r) => 6.28 * r;\n',
               'src/legacy.d.ts': 'export declare const area: (r: number) => number;\n'
                                  'export declare const rim: (r: number) => number;\n'},
  'expect': []},
 {'id': 'r4-py-flatten-subpackage',
  'category': 'py-refactor',
  'label': 'intact',
  'head': {'loom/__init__.py': '',
           'loom/core/__init__.py': '',
           'loom/core/warp.py': 'from .weft import THREADS\n\nWARP = THREADS * 2\n',
           'loom/core/weft.py': 'THREADS = 40\n',
           'loom/pattern.py': 'from .core.warp import WARP\n\nSIZE = WARP\n'},
  'moves': [('loom/core/warp.py', 'loom/warp.py'), ('loom/core/weft.py', 'loom/weft.py')],
  'index': {'loom/core/__init__.py': None, 'loom/pattern.py': 'from .warp import WARP\n\nSIZE = WARP\n'},
  'worktree': {'loom/colour.py': 'from .weft import THREADS\n\nCOLOURS = THREADS // 8\n'},
  'expect': []},
 {'id': 'r4-py-class-renamed-with-alias',
  'category': 'py-compat',
  'label': 'intact',
  'head': {'tarn/__init__.py': '',
           'tarn/pool.py': 'class ConnPool:\n    pass\n',
           'tarn/app.py': 'from tarn.pool import ConnPool\n\nPOOL = ConnPool()\n'},
  'index': {'tarn/pool.py': 'class ConnectionPool:\n'
                            '    pass\n'
                            '\n'
                            '\n'
                            'ConnPool = ConnectionPool  # old name, used by plugins\n'},
  'worktree': {'tarn/app.py': 'from tarn.pool import ConnectionPool\n\nPOOL = ConnectionPool()\n'},
  'expect': []},
 {'id': 'r4-py-import-text-in-messages',
  'category': 'comments-strings',
  'label': 'intact',
  'head': {'skua/__init__.py': '', 'skua/gpu.py': 'def kernel():\n    return None\n'},
  'index': {'skua/gpu.py': 'HINT = (\n'
                           "    'GPU support moved. Use:\\n'\n"
                           "    'from skua.cuda import kernel\\n'\n"
                           "    'import skua.cuda.memory'\n"
                           ')\n'
                           '\n'
                           '\n'
                           'def kernel():\n'
                           '    raise RuntimeError(f"{HINT}\\n(from skua.metal import kernel on a Mac)")\n'},
  'worktree': {'skua/cuda.py': 'def kernel():\n    return 1\n',
               'skua/metal.py': 'def kernel():\n    return 2\n'},
  'expect': []},
 {'id': 'r4-py-import-syntax-variety',
  'category': 'py-definitions',
  'label': 'intact',
  'head': {'knot/__init__.py': '',
           'knot/ties.py': 'def reef():\n'
                           '    return 1\n'
                           '\n'
                           '\n'
                           'def sheet():\n'
                           '    return 2\n'
                           '\n'
                           '\n'
                           'async def bowline():\n'
                           '    return 3\n'},
  'index': {'knot/show.py': 'import knot.ties as ties; from knot import ties as same\n'
                            'from knot.ties import reef, \\\n'
                            '    sheet as sheet_bend\n'
                            'from knot.ties import (bowline  # async\n'
                            '                       , reef as again,)\n'
                            '\n'
                            'ALL = [ties.reef(), same.sheet(), reef(), sheet_bend(), again(), bowline]\n'},
  'worktree': {'knot/ties.py': 'def reef():\n'
                               '    return 1\n'
                               '\n'
                               '\n'
                               'def sheet():\n'
                               '    return 2\n'
                               '\n'
                               '\n'
                               'async def bowline():\n'
                               '    return 3\n'
                               '\n'
                               '\n'
                               'def clove():\n'
                               '    return 4\n'},
  'expect': []},
 {'id': 'r4-js-default-to-named-complete',
  'category': 'js-refactor',
  'label': 'intact',
  'head': {'src/store/cart.js': 'export default class Cart {}\n',
           'src/store/index.js': 'export { default as Cart } from "./cart.js";\n',
           'src/checkout.js': 'import Cart from "./store/cart.js";\n\nexport const cart = new Cart();\n',
           'src/header.js': 'import { Cart } from "./store/index.js";\n\nexport const badge = Cart.name;\n'},
  'index': {'src/store/cart.js': 'export class Cart {}\n',
            'src/store/index.js': 'export { Cart } from "./cart.js";\n',
            'src/checkout.js': 'import { Cart } from "./store/cart.js";\n'
                               '\n'
                               'export const cart = new Cart();\n'},
  'worktree': {'src/store/wishlist.js': 'import { Cart } from "./cart.js";\n'
                                        '\n'
                                        'export class Wishlist extends Cart {}\n'},
  'expect': []},
 {'id': 'r4-js-feature-folder-removed',
  'category': 'js-delete',
  'label': 'intact',
  'head': {'src/chat/index.js': 'export { openChat } from "./panel.js";\n',
           'src/chat/panel.js': 'export const openChat = () => "chat";\n',
           'src/nav.js': 'import { openChat } from "./chat/index.js";\n'
                         '\n'
                         'export const nav = ["home", openChat];\n'},
  'index': {'src/chat/index.js': None,
            'src/chat/panel.js': None,
            'src/nav.js': 'export const nav = ["home"];\n'},
  'worktree': {'src/support.js': 'export const openSupport = () => "mail us";\n'},
  'expect': []},
 {'id': 'r4-ts-export-equals-class',
  'category': 'js-definitions',
  'label': 'intact',
  'head': {'tsconfig.json': '{"compilerOptions": {"module": "commonjs", "esModuleInterop": true}}\n',
           'src/gauge.ts': 'export {};\n'},
  'index': {'src/gauge.ts': 'class Gauge {\n'
                            '  constructor(readonly max: number) {}\n'
                            '}\n'
                            '\n'
                            'namespace Gauge {\n'
                            '  export type Reading = { value: number };\n'
                            '}\n'
                            '\n'
                            'export = Gauge;\n',
            'src/panel.ts': 'import Gauge = require("./gauge");\n'
                            '\n'
                            'const last: Gauge.Reading = { value: 3 };\n'
                            '\n'
                            'export const panel = [new Gauge(10), last];\n',
            'src/mini.ts': 'import Gauge from "./gauge";\n\nexport const mini = new Gauge(1);\n'},
  'worktree': {'src/gauges.ts': 'import Gauge = require("./gauge");\n'
                                '\n'
                                'export const gauges = [new Gauge(1)];\n'},
  'expect': []},
 {'id': 'r4-cjs-function-with-properties',
  'category': 'js-cjs',
  'label': 'intact',
  'head': {'lib/server.js': 'module.exports = () => ({});\n'},
  'index': {'lib/server.js': 'exports = module.exports = createServer;\n'
                             '\n'
                             'function createServer() {\n'
                             '  return { use: [] };\n'
                             '}\n'
                             '\n'
                             'exports.json = () => "json";\n'
                             'exports.text = exports.plain = () => "text";\n',
            'lib/app.js': 'const createServer = require("./server");\n'
                          'const { json, plain } = require("./server");\n'
                          '\n'
                          'const app = createServer();\n'
                          'app.use.push(json(), plain());\n'
                          '\n'
                          'module.exports = app;\n'},
  'worktree': {'lib/json.js': 'module.exports = 1;\n'},
  'expect': []},
 {'id': 'r4-tsx-story-and-snapshot-untracked',
  'category': 'unrelated',
  'label': 'intact',
  'head': {'src/Price.tsx': 'export const Price = ({ v }: { v: number }) => <b>{v}</b>;\n'},
  'index': {'src/Price.tsx': 'export type PriceProps = { v: number; currency?: string };\n'
                             '\n'
                             'export const Price = ({ v, currency = "EUR" }: PriceProps) => (\n'
                             '  <b title="see Price.stories">{v} {currency}</b>\n'
                             ');\n',
            'src/Basket.tsx': 'import { Price, type PriceProps } from "./Price";\n'
                              '\n'
                              'export const Basket = ({ items }: { items: PriceProps[] }) => '
                              '<>{items.map((p) => <Price {...p} />)}</>;\n'},
  'worktree': {'src/Price.stories.tsx': 'import { Price } from "./Price";\n'
                                        '\n'
                                        'export default { component: Price };\n'
                                        'export const Plain = { args: { v: 3 } };\n'},
  'expect': []}]
