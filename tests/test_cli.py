"""Public behavior and separation of external labels from training."""
from contextlib import redirect_stdout
from pathlib import Path
import io
import tempfile
import unittest
import json
import os
import subprocess
import sys
import omitmeter as om


class CommandLine(unittest.TestCase):
    def run_cli(self, *args, status=0):
        proc = subprocess.run([sys.executable, om.__file__, *args],
                              capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, status, proc.stderr)
        return proc.stdout

    def test_repo_location_and_first_use_error(self):
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            downloads, repo, bare, broken = (root / name for name in ("downloads", "project", "bare", "broken"))
            for path in (downloads, repo, bare, broken):
                path.mkdir()
            for path in (repo, bare, broken):
                cmd = ["git", "init", "-q", "--template="]
                if path == bare:
                    cmd.append("--bare")
                subprocess.run(cmd, cwd=path, env=env, check=True, capture_output=True)
            # The system temporary directory can itself be inside another checkout.
            # Only skip implicit outside-repo checks when Git actually finds a repository.
            located = subprocess.run(["git", "rev-parse", "--is-inside-work-tree"],
                                     cwd=downloads, env=env, capture_output=True, timeout=30)
            if located.returncode == 0:
                self.assertIn(located.stdout.strip(), (b"true", b"false"))
            containing_repo = located.returncode == 0
            # Discovery succeeds in an actual checkout even if the index cannot be read.
            (broken / ".git/index").write_bytes(b"not an index")
            source = Path(om.__file__).resolve()
            portable = downloads / "omitmeter.py"
            portable.write_bytes((source.parent / "standalone/omitmeter.py").read_bytes())

            def invoke(script, cwd, *args):
                return subprocess.run([sys.executable, "-B", str(script), *args], cwd=cwd,
                                      env=dict(env, PYTHONIOENCODING="utf-8"), capture_output=True,
                                      text=True, encoding="utf-8", timeout=30)

            discovery = "Git could not determine a local working tree."
            hint = "Run from your project folder or pass its path."
            for script in (source, portable):
                with self.subTest(script=script.parent.name, case="help"):
                    proc = invoke(script, downloads, "--help")
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    help_text = " ".join(proc.stdout.split())
                    self.assertIn("local Git working tree to check", help_text)
                    self.assertIn("current directory", help_text)
                for args, message in (((), discovery), (("--json",), discovery),
                                      (("--json", str(root / "absent")), discovery),
                                      (("--json", str(bare)), "Choose a local Git working tree."),
                                      (("--json", str(broken)), "Git could not read local repository history or index.")):
                    with self.subTest(script=script.parent.name, args=args):
                        if containing_repo and args in ((), ("--json",)):
                            self.skipTest("Set TMPDIR, TEMP or TMP outside Git repositories to test discovery failure.")
                        proc = invoke(script, downloads, "--check", *args)
                        self.assertEqual(proc.returncode, 2, proc.stderr)
                        self.assertEqual(proc.stdout, "")
                        self.assertIn(message, proc.stderr)
                        if message == discovery:
                            self.assertIn(hint, proc.stderr)
                            self.assertIn("If already there, check that Git can read it.", proc.stderr)
                        else:
                            self.assertNotIn(hint, proc.stderr)
                with self.subTest(script=script.parent.name, case="valid project"):
                    explicit = invoke(script, downloads, "--check", "--json", str(repo))
                    implicit = invoke(script, repo, "--check", "--json")
                    self.assertEqual(explicit.returncode, 0, explicit.stderr)
                    self.assertEqual(implicit.returncode, 0, implicit.stderr)
                    self.assertEqual(explicit.stderr, "")
                    self.assertEqual(implicit.stderr, "")
                    result = json.loads(explicit.stdout)
                    self.assertEqual(result, json.loads(implicit.stdout))
                    self.assertEqual(result["staged"], [])
                    self.assertEqual(result["missing"]["warnings"], [])
                    self.assertNotIn("error", result["missing"])

    def test_report_print_respects_text_stream_encoding(self):
        text = "Heading · 合計 café 🙂\n"
        for encoding, errors, expected in (
                ("utf-8", "strict", text.encode("utf-8")),
                ("ascii", "strict", text.encode("ascii", "backslashreplace")),
                ("cp1252", "strict", text.encode("cp1252", "backslashreplace")),
                ("ascii", "replace", text.encode("ascii", "replace")),
                ("ascii", "ignore", text.encode("ascii", "ignore")),
                ("ascii", "backslashreplace", text.encode("ascii", "backslashreplace"))):
            with self.subTest(encoding=encoding, errors=errors):
                with io.TextIOWrapper(io.BytesIO(), encoding=encoding, errors=errors, newline="") as stream:
                    with redirect_stdout(stream):
                        om._report_print("Heading", "·", "合計", "café", "🙂")
                        self.assertIs(sys.stdout, stream)
                        self.assertEqual(stream.errors, errors)
                    stream.flush()
                    self.assertEqual(stream.buffer.getvalue(), expected)
        with io.TextIOWrapper(io.BytesIO(), encoding="ascii", errors="surrogateescape", newline="") as stream:
            with redirect_stdout(stream):
                om._report_print("\udc80", "·")
            stream.flush()
            self.assertEqual(stream.buffer.getvalue(), b"\x80 \\xb7\n")
        # Some text encodings can represent two codepoints together, but not separately.
        pair = "か\u309a"
        with io.TextIOWrapper(io.BytesIO(), encoding="shift_jis_2004", errors="strict", newline="") as stream:
            with redirect_stdout(stream):
                om._report_print(pair, "🙂")
            stream.flush()
            self.assertEqual(stream.buffer.getvalue(),
                             (pair + " 🙂\n").encode("shift_jis_2004", "backslashreplace"))
        with io.StringIO() as stream:
            with redirect_stdout(stream):
                om._report_print("Heading", "·", "合計", "café", "🙂")
                om._report_print()
            self.assertEqual(stream.getvalue(), text + "\n")

        class PlainStream:
            def __init__(self):
                self.parts = []

            def write(self, text):
                self.parts.append(text)
                return len(text)

        stream = PlainStream()
        with redirect_stdout(stream):
            om._report_print("Heading", "·", "合計", "café", "🙂")
        self.assertEqual("".join(stream.parts), text)

    def test_plain_reports_with_ascii_stdout(self):
        source = Path(om.__file__).resolve()
        portable = source.parent / "standalone/omitmeter.py"
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "project"
            repo.mkdir()
            env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
            env.update(HOME=tmp, XDG_CONFIG_HOME=tmp, GIT_CONFIG_GLOBAL=os.devnull,
                       GIT_CONFIG_NOSYSTEM="1")

            def git(*args):
                subprocess.run(["git", "-C", str(repo), "-c", "core.hooksPath=" + os.devnull,
                                "-c", "maintenance.auto=false", "-c", "gc.auto=0", *args],
                               env=env, check=True, capture_output=True, timeout=30)

            def invoke(script, encoding, args, expected):
                index = repo / ".git/index"
                before = (index.read_bytes(), index.stat().st_mtime_ns)
                done = subprocess.run([sys.executable, "-B", str(script), *args],
                                      cwd=repo, env=dict(env, PYTHONIOENCODING=encoding + ":strict"),
                                      capture_output=True, timeout=30)
                self.assertEqual(done.returncode, expected, done.stderr)
                self.assertEqual(done.stderr, b"")
                self.assertEqual((index.read_bytes(), index.stat().st_mtime_ns), before)
                return done.stdout

            def check(args, expected):
                for script in (source, portable):
                    with self.subTest(script=script.parent.name, args=args, expected=expected):
                        utf8 = invoke(script, "utf-8", args, expected)
                        ascii_text = invoke(script, "ascii", args, expected)
                        self.assertIn("·".encode("utf-8"), utf8)
                        self.assertEqual(ascii_text, utf8.decode("utf-8").encode("ascii", "backslashreplace"))
                        self.assertEqual(invoke(script, "ascii", (*args, "--json"), expected),
                                         invoke(script, "utf-8", (*args, "--json"), expected))

            git("init", "-q", "--template=")
            (repo / "shop").mkdir()
            (repo / "shop/cart.py").write_text("from .totals import subtotal\n", encoding="utf-8")
            (repo / "shop/totals.py").write_text("def subtotal(items): return sum(items)\n", encoding="utf-8")
            git("add", "--", "shop/cart.py")
            check(("--check",), 1)
            git("add", "--", "shop/totals.py")
            check(("--check",), 0)
            check(("--demo",), 0)
            for i, script in enumerate((source, portable)):
                utf8_html, ascii_html = (Path(tmp) / f"{i}-{encoding}.html"
                                         for encoding in ("utf8", "ascii"))
                invoke(script, "utf-8", ("--demo", "--html", str(utf8_html)), 0)
                text = invoke(script, "ascii", ("--demo", "--html", str(ascii_html)), 0)
                self.assertIn(b"\\xb7 private paths and commit IDs may be present", text)
                self.assertEqual(ascii_html.read_bytes(), utf8_html.read_bytes())

            (repo / "shop/read.py").write_text(
                "from pathlib import Path\nTEXT = Path(__file__).with_name('東京.txt').read_text()\n",
                encoding="utf-8")
            (repo / "shop/東京.txt").write_text("sample\n", encoding="utf-8")
            git("add", "--", "shop/read.py")
            for script in (source, portable):
                with self.subTest(script=script.parent.name, encoding="cp1252"):
                    utf8 = invoke(script, "utf-8", ("--check",), 1)
                    ansi = invoke(script, "cp1252", ("--check",), 1)
                    self.assertIn("東京".encode("utf-8"), utf8)
                    self.assertIn(b"\xb7", ansi)
                    self.assertIn(b"\\u6771\\u4eac", ansi)
                    self.assertEqual(ansi, utf8.decode("utf-8").encode("cp1252", "backslashreplace"))
                    json_utf8 = invoke(script, "utf-8", ("--check", "--json"), 1)
                    self.assertEqual(invoke(script, "cp1252", ("--check", "--json"), 1), json_utf8)
                    warning, = json.loads(json_utf8)["missing"]["warnings"]
                    self.assertEqual((warning["path"], warning["importer"], warning["state"]),
                                     ("shop/東京.txt", "shop/read.py", "untracked"))

    def test_budget_and_exit_code(self):
        normal = json.loads(self.run_cli("--demo", "--json", "--check", status=1))
        strict = json.loads(self.run_cli("--demo", "--json", "--check", "--budget", "0.05"))
        self.assertEqual(normal["verdict"], "review")
        self.assertEqual(strict["verdict"], "abstain")
        self.assertEqual(normal["trials"], strict["trials"])
        self.assertEqual(normal["candidate"]["path"], "tests/test_ledger.py")
        timeline = normal["candidate"]["timeline"]
        self.assertEqual(len(timeline), 15)
        self.assertEqual(sum(r["together"] for r in timeline), 13)
        apart = [r["id"] for r in reversed(timeline) if not r["together"]]
        self.assertEqual(apart, normal["candidate"]["counterexamples"])
        self.run_cli("--budget", "nan", "--demo", status=2)

    def test_review_never_uses_removed_target(self):
        report = om.analyze(*om.sample_history(), tracked={"src/ledger.py"})
        self.assertEqual(report["verdict"], "abstain")
        self.assertIsNone(report["candidate"])
        # Inventory filtering must not leak into historical tests.
        self.assertEqual(report["trials"], om.analyze(*om.sample_history())["trials"])

    def test_html_safe_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"report.html"
            self.run_cli("--demo", "--html", path)
            page = path.read_text(encoding="utf-8")
            self.assertNotIn('<script src=', page)
            self.assertNotIn('<link rel="stylesheet"', page)
            self.run_cli("--demo", "--html", path, status=2)
            self.assertEqual(path.read_text(encoding="utf-8"), page)
        hostile = "</script><script>window.injection=1</script>"
        self.assertNotIn(hostile, om.dashboard(om.analyze([], [hostile])))

    def test_labels_do_not_change_predictions(self):
        before = om.analyze(*om.sample_history(), ranked=True)
        hit, wrong = [t for t in before["trials"] if t["alarm"]][:2]
        labels = [{"id":hit["id"], "missing":[hit["alarm"]]}, {"id":wrong["id"], "missing":[]}]
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"labels.json"
            p.write_text(json.dumps(labels))
            audited = json.loads(self.run_cli("--demo", "--cases", p, "--json"))
            self.assertEqual(audited["trials"], before["trials"])
            self.assertEqual(audited["cases"]["hits"], 1)
            self.assertEqual(audited["cases"]["false_alerts"], 1)
        for bad in (labels*2, [], [{"id":"unknown","missing":[]}],
                    [{"id":hit["id"], "missing":hit["files"]}]):
            with self.assertRaises(ValueError):
                om.evaluate_cases(before, bad)
