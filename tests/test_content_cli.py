"""Public CLI, using disposable Git repos. Never import fixture code."""
from pathlib import Path
import tempfile, os, sys, json, unittest, subprocess

class Review(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
        self.env.update(GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM="1")
        self.git("init","-q","--template=")
    def git(self,*args):
        return subprocess.check_output(["git","-C",str(self.root),"-c","user.name=Tester","-c","user.email=t@example.test",*args],env=self.env)
    def write(self,path,txt):
        f=self.root/path
        f.parent.mkdir(exist_ok=True,parents=True)
        f.write_text(txt)
    def check(self,code,extra=()):
        before=(self.root/".git/index").read_bytes()
        reports=[]
        for name in ("omitmeter.py","dist/omitmeter.py"):
            script=Path(__file__).resolve().parents[1]/name
            if not script.exists():continue
            r=subprocess.run([sys.executable,"-B",str(script),"--content","--json","--check",*extra],env=self.env,cwd=self.root,capture_output=True)
            self.assertEqual(r.returncode,code, r.stderr)
            self.assertNotIn(b"SOURCE_SHOULD_STAY_PRIVATE",r.stdout+r.stderr)
            self.assertEqual((self.root/".git/index").read_bytes(),before)
            reports.append(json.loads(r.stdout))
        self.assertEqual(reports[0],reports[-1])
        return reports[0]
    def base(self):
        self.git('add','.')
        self.git('commit','-qm','base')
    def test_import_missed_index_not_worktree(self):
        self.write("pkg/ledger.py","def calc_total(): return 1\n")
        self.write("tools/report.py","from pkg.ledger import calc_total\ncalc_total()\n")
        self.base()
        self.write("pkg/ledger.py","def calc_amount(): return 2\n# SOURCE_SHOULD_STAY_PRIVATE\n")
        self.git('add','pkg/ledger.py')
        self.write("tools/report.py","from pkg.ledger import calc_amount\ncalc_amount()\n")
        r=self.check(1)
        self.assertEqual(r['candidate']['path'],'tools/report.py')
        self.assertEqual(r['content']['eligible_staged'],1)
        self.git('add','tools/report.py')
        self.assertEqual(self.check(0)['verdict'],'abstain')
    def test_caller_missing_required_argument(self):
        self.write("pkg/main.py","def price(base, tax=1):return base + tax\n")
        self.write("caller.py","from pkg.main import price\nprice(12)\n")
        self.base()
        self.write("pkg/main.py","def price(base, tax):return base + tax\n")
        self.git('add','.')
        self.assertEqual(self.check(1)['candidate']['path'],'caller.py')
    def test_version_drift(self):
        self.write("package.json",'{"name":"widget","version":"1.0.0"}')
        self.write("package-lock.json",'{"name":"widget","version":"1.0.0","packages":{}}')
        self.base()
        self.write("package.json",'{"name":"widget","version":"2.0.0"}')
        self.git('add','.')
        self.assertEqual(self.check(1)['candidate']['path'],'package-lock.json')
    def test_stale_ref_deleted(self):
        self.write('lib/helper.js','export default 1;')
        self.write('lib/main.js','import value from "./helper.js";')
        self.base()
        self.git('rm','-q','lib/helper.js')
        self.assertEqual(self.check(1)['candidate']['path'],'lib/main.js')
    def test_does_not_run_subject(self):
        self.write('main.py','raise Exception("SOURCE_SHOULD_STAY_PRIVATE")')
        self.write('bad.py','import this_does_not_exist')
        self.base()
        self.write('main.py','raise Exception("SOURCE_SHOULD_STAY_PRIVATE 2")')
        self.git('add','.')
        self.assertEqual(self.check(0)['verdict'],'abstain')

    def test_internal_annotation_never_reported_as_missing_path(self):
        self.write("pkg/engine.py", "class LegacyRecord:\n    def clone(self) -> 'LegacyRecord': pass\n")
        self.base()
        self.write("pkg/engine.py", "class CurrentRecord:\n    def clone(self) -> 'LegacyRecord': pass\n")
        self.git("add", "pkg/engine.py")
        result = self.check(0, ("--list",))
        self.assertNotEqual(result["verdict"], "review")
        self.assertEqual(result["review_list"], [])
        self.assertEqual([x["path"] for x in result["content"]["staged_conflicts"]],
                         ["pkg/engine.py"])
        self.assertNotIn("LegacyRecord", json.dumps(result))
        self.write("pkg/engine.py", "class CurrentRecord:\n    def clone(self) -> 'CurrentRecord': pass\n")
        self.git("add", "pkg/engine.py")
        self.assertEqual(self.check(0)["content"]["staged_conflicts"], [])

    def test_list_finds_extra_consumers_but_does_not_change_warning(self):
        self.write("pkg/engine.py", "class LegacyRecord: pass\n")
        for path in ["a.py", "b.py", "c.py", "d.py", "e.py"]:
            self.write(path, "from pkg import engine as m\nvalue: 'm.LegacyRecord'\n")
        self.base()
        self.write("pkg/engine.py", "class CurrentRecord: pass\n")
        self.git("add", "pkg/engine.py")
        plain = self.check(1)
        detailed = self.check(1, ("--list",))
        for key in ["candidate", "verdict", "reason", "engine", "metrics"]:
            self.assertEqual(plain[key], detailed[key])
        self.assertEqual(detailed["candidate"]["path"], "a.py")
        self.assertEqual([x["path"] for x in detailed["review_list"]], ["b.py", "c.py", "d.py"])
        self.assertNotIn("LegacyRecord", json.dumps(detailed))

    def test_removed_short_names_require_module_evidence(self):
        for short in ("f", "pi", "db"):
            with self.subTest(short=short):
                self.write("pkg/engine.py", f"{short} = 1\n")
                self.write("right.py", f"from pkg.engine import {short} as saved\n")
                self.write("wrong.py", f"from pkg.other import {short}\n")
                self.write("pkg/other.py", f"{short} = 1\n")
                self.write("notes.md", f"Use {short} in other code\n")
                self.write("other.py", f"def get_value({short}): return {short}\n")
                self.base()
                self.write("pkg/engine.py", "replacement = 1\n")
                self.git("add", "pkg/engine.py")
                report = self.check(1, ("--list",))
                self.assertEqual(report["candidate"]["path"], "right.py")
                self.assertEqual([r["path"] for r in report["content"]["matches"]],
                                 ["right.py"])
                self.git("add", "right.py")
                self.write("right.py", f"from pkg.engine import {short} as saved\nflag = True\n")
                self.git("add", "right.py")
                report = self.check(1)
                self.assertEqual([r["state"] for r in report["missing"]["warnings"]], ["broken"])
                self.assertEqual([r["path"] for r in report["content"]["staged_conflicts"]],
                                 ["right.py"])
                self.write("pkg/engine.py", f"replacement = 1\n{short} = replacement\n")
                self.git("add", "pkg/engine.py")
                report = self.check(0)
                self.assertEqual(report["content"]["matches"], [])
                self.assertEqual(report["content"]["staged_conflicts"], [])
                self.git("commit", "-qm", "keep export")

    def test_short_name_does_not_match_unrelated_python_or_non_python(self):
        self.write("module.py", "def f(): pass\n")
        self.write("other.py", "def unrelated(f): return f\n")
        self.write("other.js", "function other(f) { return f; }\n")
        self.base()
        self.write("module.py", "def replacement(): pass\n")
        self.git("add", "module.py")
        report = self.check(0)
        self.assertEqual(report["content"]["matches"], [])

    def test_short_name_local_shadow_does_not_restore_export(self):
        self.write("pkg/engine.py", "db = 1\n")
        self.write("consumer.py", "from pkg.engine import db\n")
        self.base()
        self.write("pkg/engine.py", "def connect():\n    db = 2\n    return db\n")
        self.git("add", "pkg/engine.py")
        report = self.check(1)
        self.assertEqual(report["candidate"]["path"], "consumer.py")
        self.write("pkg/engine.py", "def connect():\n    global db\n    db = 2\n")
        self.git("add", "pkg/engine.py")
        report = self.check(0)
        self.assertEqual(report["content"]["matches"], [])

    def test_short_package_initializer_can_fall_back_to_submodule(self):
        self.write("pkg/__init__.py", "db = 1\n")
        self.write("pkg/db.py", "value = 1\n")
        self.write("consumer.py", "from pkg import db\n")
        self.base()
        self.write("pkg/__init__.py", "replacement = 1\n")
        self.git("add", "pkg/__init__.py")
        report = self.check(0)
        self.assertEqual(report["content"]["matches"], [])
