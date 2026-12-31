"""Public behavior and separation of external labels from training."""
from pathlib import Path
import tempfile
import unittest
import json
import subprocess
import sys
import omitmeter as om


class CommandLine(unittest.TestCase):
    def run_cli(self, *args, status=0):
        proc = subprocess.run([sys.executable, om.__file__, *args],
                              capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, status, proc.stderr)
        return proc.stdout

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
