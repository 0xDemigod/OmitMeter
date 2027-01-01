"""Content evidence contract tests, using only small synthetic examples."""
import copy
import unittest

from evidence import rank


class EvidenceTests(unittest.TestCase):
    def test_removed_relative_path(self):
        changes = {"app/old.js": ("some old code", None)}
        files = {
            "app/main.js": 'import x from "./old.js";\n',
            "elsewhere/main.js": 'import x from "./old.js";\n',
            "docs/guide.md": 'The old.js file once did a thing.\n',
            "docs/CHANGELOG.md": '[old](../app/old.js)\n',
            "docs/links.md": '[old](../app/old.js)\n',
            "app/example.js": 'const harmless = "./older.js";',
        }
        got = rank(changes, files, [])
        self.assertEqual({row["path"] for row in got}, {"app/main.js", "docs/links.md"})
        self.assertTrue(all(row["score"] >= .90 for row in got))

    def test_empty_file_not_deletion(self):
        changes = {"old.py": ("# old contents\n", "")}
        self.assertEqual(rank(changes, {"build.yml": 'path: "old.py"'}, []), [])

    def test_python_imports_deleted_module_not_comments(self):
        changes = {"pkg/tools/legacy.py": ("def old(): pass", None)}
        files = {
            "pkg/main.py": "from .tools.legacy import old\n",
            "pkg/tools/mod.py": "from . import legacy\n",
            "app/main.py": "from pkg.tools.legacy import old\n",
            "docs/example.py": '"""from pkg.tools.legacy import old"""\n',
            "pkg/comment.py": "# from pkg.tools.legacy import old\n",
            "other/a.py": "from .tools.legacy import old\n",
        }
        self.assertEqual({row["path"] for row in rank(changes, files, [])},
                         {"pkg/main.py", "pkg/tools/mod.py", "app/main.py"})

    def test_replacing_module_with_package(self):
        changes = {"pkg/legacy.py": ("pass", None), "pkg/legacy/__init__.py": ("", "pass")}
        files = {"app.py": "import pkg.legacy"}
        self.assertEqual(rank(changes, files, []), [])

    def test_generated_header_explicit_origin(self):
        changes = {"schema/api.proto": ("message Old {}", "message New {}")}
        files = {
            "gen/api.pb.go": '// Code generated. DO NOT EDIT.\n// source: schema/api.proto\npackage generated\n',
            "schema/api.pb.go": '// generated from api.proto\npackage generated\n',
            "app/main.py": 'contents = open("schema/api.proto").read()',
            "gen/other.pb.go": '// generated code\n// unrelated schema/other.proto\n',
            "gen/false.pb.go": '// generated code\n// example path schema/api.proto\n',
        }
        got = rank(changes, files, [])
        self.assertEqual({row["path"] for row in got}, {"gen/api.pb.go", "schema/api.pb.go"})
        self.assertTrue(all(row["score"] >= .90 for row in got))

    def test_manifest_identity_and_current_versions(self):
        changes = {"package.json": ('{"name":"demo","version":"1.0.0"}',
                                    '{"name":"demo","version":"2.0.0"}')}
        files = {
            "package-lock.json": '{"name":"demo","version":"1.0.0","packages":{}}',
            "other/package.json": '{"name":"different","version":"1.0.0"}',
            "working/package.json": '{"name":"demo","version":"2.0.0"}',
            "node/example.json": '{"packages":{"demo":{"version":"1.0.0"}}}',
            "src/demo/__init__.py": '__version__ = "1.0.0"\n',
            "src/demo/protocol.py": 'API_VERSION = "1.0.0"\n',
            "tests/fixtures/demo/__init__.py": '__version__ = "1.0.0"\n',
        }
        got = rank(changes, files, [])
        self.assertEqual({row["path"] for row in got}, {"package-lock.json", "src/demo/__init__.py"})
        self.assertEqual(got[0]["path"], "package-lock.json")

    def test_toml_and_python_version_declaration(self):
        changes = {"pyproject.toml": ('[project]\nname = "my-tool"\nversion = "1.2.3"\n',
                                      '[project]\nname = "my-tool"\nversion = "2.3.4"\n')}
        files = {
            "src/my_tool/version.py": '__version__: str = "1.2.3"\n',
            "src/my_tool/settings.py": 'version = "1.2.3"\n',
            "vendor/other.py": '__version__ = "1.2.3"\n',
            "config.toml": '[tool.settings]\nversion = "1.2.3"\n',
        }
        self.assertEqual([row["path"] for row in rank(changes, files, [])], ["src/my_tool/version.py"])

    def test_exact_mirror_but_not_boilerplate(self):
        old = "\n".join(f"line {i} of the original longer source example" for i in range(10))
        changes = {"guide/manual.rst": (old, old+"\nnew text")}
        self.assertEqual(rank(changes, {"docs/translated.rst": old}, [])[0]["path"], "docs/translated.rst")
        self.assertEqual(rank(changes, {"a.rst": old, "b.rst": old}, []), [])

    def test_input_immutable_no_source_or_version_values_leaked(self):
        changes = {"versions.json": ('{"name":"demo","version":"1.0.0"}',
                                     '{"name":"demo","version":"2.0.0"}')}
        files = {"mirror.json": '{"name":"demo","version":"1.0.0","SECRET":"do not print"}'}
        snapshot = copy.deepcopy((changes, files))
        got = rank(changes, files, [])
        self.assertEqual((changes, files), snapshot)
        self.assertEqual(len(got), 1)
        self.assertEqual(set(got[0]), {"path", "source", "score", "detail"})
        for value in ("1.0.0", "2.0.0", "SECRET", "do not print"):
            self.assertNotIn(value, got[0]["detail"])

    def test_bounded_and_stable(self):
        changes = {"pkg/deleted.py": ("", None)}
        files = {f"x{i}.toml": 'source = "pkg/deleted.py"' for i in range(20)}
        expected = rank(changes, files, [])
        self.assertEqual(len(expected), 10)
        self.assertEqual(expected, rank(changes, dict(reversed(list(files.items()))), []))
        self.assertEqual(rank(changes, {"pkg/deleted.py": ""}, []), [])


if __name__ == "__main__":
    unittest.main()
