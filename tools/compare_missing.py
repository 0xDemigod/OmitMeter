"""Run one or more OmitMeter builds on the same small Git repositories.

python3 tools/compare_missing.py tools/missing_cases.py old=/path/omitmeter.py new=standalone/omitmeter.py
"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

FLAGS = ([], ["--content"], ["--worktree", "--include-new"],
         ["--worktree", "--include-new", "--package-exports"])
ENV = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
ENV.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", HOME=os.devnull)


def git(repo, *args):
    # state() hashes .git too. Background maintenance can move a lock between reads.
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=Case", "-c",
                    "user.email=case@example.test", "-c", "maintenance.auto=false",
                    "-c", "gc.auto=0", *args], env=ENV, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def write(repo, files):
    for name, text in files.items():
        path = repo / name
        if text is None:
            path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")


def build(repo, case):
    git(repo, "init", "-q", "--template=")
    if case.get("head"):
        write(repo, case["head"])
        git(repo, "add", "-f", "--", *case["head"])
        git(repo, "commit", "-qm", "base")
    for old, new in case.get("moves", []):
        (repo / new).parent.mkdir(parents=True, exist_ok=True)
        git(repo, "mv", old, new)
    for name, text in case.get("index", {}).items():
        if text is None:
            git(repo, "rm", "-qf", "--", name)
        else:
            write(repo, {name: text})
            git(repo, "add", "--", name)
    write(repo, case.get("worktree", {}))
    if case.get("intent"):
        git(repo, "add", "-N", "--", *case["intent"])


def state(repo):
    digest = hashlib.sha256()
    for path in sorted(repo.rglob("*")):
        if path.is_file():
            digest.update(str(path.relative_to(repo)).encode() + path.read_bytes())
    return digest.hexdigest()


def run(tool, repo, flags):
    done = subprocess.run([sys.executable, "-B", str(tool), str(repo), "--json", *flags],
                          env=ENV, capture_output=True, text=True, timeout=120)
    if done.returncode:
        return None
    return json.loads(done.stdout)


def findings(tool, repo):
    """Automatic warnings fail --check. Manual suggestions never do."""
    automatic, manual, notes, errors = {}, set(), set(), 0
    for flags in FLAGS:
        report = run(tool, repo, flags)
        if report is None:
            errors += 1
            continue
        missing = report.get("missing") or {}
        for row in missing.get("warnings", []):
            automatic.setdefault(row["path"], set()).add((row["importer"], row["line"]))
        notes.update(row["path"] for row in missing.get("notes", []))
        if report["verdict"] == "review":
            automatic.setdefault(report["candidate"]["path"], set())
        rows = report.get("local_matches", []) + report.get("review_list", [])
        rows += report.get("content", {}).get("matches", [])
        manual.update(row["path"] for row in rows)
    return automatic, manual - set(automatic), notes, errors


def score(tool, case):
    with tempfile.TemporaryDirectory() as folder:
        repo = Path(folder)
        build(repo, case)
        before = state(repo)
        automatic, manual, notes, errors = findings(tool, repo)
        expected = {}
        for row in case.get("expect", []):
            expected.setdefault(row["missing"], set()).add((row["importer"], row.get("line")))
        for path, places in expected.items():
            if not (repo / path).exists():
                for importer, _ in places:
                    for found in (automatic, manual):
                        if importer in found and importer not in expected:
                            if isinstance(found, dict):
                                places_found = found.pop(importer)
                                found.setdefault(path, places_found)
                            else:
                                found.remove(importer)
                                found.add(path)
        result = dict(
            hit=sorted(set(expected) & set(automatic)),
            manual_only=sorted(set(expected) & manual - set(automatic)),
            miss=sorted(set(expected) - set(automatic) - manual),
            wrong=sorted(set(automatic) - set(expected)),
            located=sorted(path for path in set(expected) & set(automatic)
                           if expected[path] <= automatic[path]),
            manual_extra=len(manual - set(expected)),
            errors=errors, notes=sorted(notes), modified=state(repo) != before,
        )
        stage = case.get("fix") or [p for p in expected if (repo / p).exists()]
        if result["hit"] and stage:
            git(repo, "add", "-f", "--", *stage)
            after = findings(tool, repo)[0]
            result["cleared"] = sorted(set(result["hit"]) - set(after))
            result["stuck"] = sorted(set(result["hit"]) & set(after))
    return result


def main(argv):
    verbose = "-v" in argv
    argv = [a for a in argv if a != "-v"]
    cases = runpy.run_path(argv[0])["CASES"]
    tools = [a.split("=", 1) for a in argv[1:]]
    for label, tool in tools:
        total = dict.fromkeys(("expected", "hit", "located", "manual_only", "miss", "wrong",
                               "intact", "false_alarm_cases", "manual_extra", "errors",
                               "cleared", "stuck", "modified"), 0)
        rows = []
        path = Path(tool).resolve()
        with ThreadPoolExecutor(min(6, os.cpu_count() or 1)) as pool:
            results = list(pool.map(lambda case: score(path, case), cases))
        for case, result in zip(cases, results):
            total["expected"] += len({row["missing"] for row in case.get("expect", [])})
            total["intact"] += not case.get("expect")
            total["false_alarm_cases"] += bool(not case.get("expect") and result["wrong"])
            for key in ("hit", "located", "manual_only", "miss", "wrong", "cleared", "stuck"):
                total[key] += len(result.get(key, []))
            for key in ("manual_extra", "errors", "modified"):
                total[key] += result[key]
            bad = result["miss"] or result["manual_only"] or result["wrong"] or result.get("stuck")
            if verbose and (bad or result["errors"]):
                rows.append((case["id"], {k: v for k, v in result.items() if v}))
        print(label, json.dumps(total))
        for name, result in rows:
            print("  ", name, result)


if __name__ == "__main__":
    main(sys.argv[1:])
