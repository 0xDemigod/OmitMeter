"""Replay real commits from a throwaway clone through one or more builds.

python3 tools/replay_missing.py /path/to/repo old=/path/omitmeter.py new=standalone/omitmeter.py

Three states are built from each sampled commit: intact (everything staged),
hidden (one added source file left untracked) and partial (one modified source
file left unstaged). The last two are deliberate, not mistakes anyone made.
The source repository is only cloned.

--mistake=COMMIT:FIX replays a real omission instead: COMMIT as staged by its
author, with the files that FIX added later present but untracked.
--intact-only checks real commits with default options and nothing hidden.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile

from compare_missing import ENV, FLAGS, run

SOURCE = (".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], env=ENV, check=True,
                          capture_output=True).stdout.decode("utf-8", "surrogateescape")


def sample(repo, size, seed):
    raw = git(repo, "log", "--no-merges", "--no-renames", "--name-status", "-z", "--format=%x00%H %P")
    plain, adding = [], []
    # Git separates status/path pairs with NUL; the extra header NUL marks
    # a commit boundary (including empty commits). Only the status has a newline prefix.
    for record in raw.strip("\0").split("\0\0"):
        header, *fields = record.split("\0")
        ids = header.split()
        changes = [[kind.lstrip("\n"), path] for kind, path in zip(fields[::2], fields[1::2])]
        source = [(kind, path) for kind, path in changes if path.endswith(SOURCE)]
        if len(ids) != 2 or not source or len(changes) > 100:
            continue
        plain.append((ids[0], ids[1], changes))
        if any(kind == "A" for kind, _ in source) and len(source) > 1:
            adding.append(plain[-1])
    pick = random.Random(seed)
    return (pick.sample(plain, min(size, len(plain))), pick.sample(adding, min(size, len(adding))),
            len(plain), len(adding))


def automatic(tool, repo, flags):
    report = run(tool, repo, flags)
    if report is None:
        return None
    missing = report.get("missing", {})
    if "error" in missing:
        return None
    rows = [(w["path"], w["importer"], w["line"], w["detail"]) for w in missing.get("warnings", [])]
    if report["verdict"] == "review":
        c = report["candidate"]
        rows.append((c["path"], c["source"], None, report["engine"]))
    manual = {r["path"] for r in report.get("local_matches", []) + report.get("review_list", [])}
    return rows, manual


def imported(repo, target):
    """Plain text search, independent of the checker: does an import line name this file?"""
    folder, _, name = target.rpartition("/")
    stem = name.split(".")[0]
    if stem in ("__init__", "index"):
        stem = folder.rpartition("/")[2]
    if target.endswith(".py"):
        pattern = rf"^\s*(from|import)\b.*\b{re.escape(stem)}\b"
    else:
        pattern = rf"""['"]\.[^'"]*/{re.escape(stem)}(\.\w+)?['"]"""
    suffixes = ["*.py"] if target.endswith(".py") else ["*" + s for s in SOURCE[1:]]
    done = subprocess.run(["git", "-C", str(repo), "grep", "--cached", "-lP", pattern, "--", *suffixes],
                          env=ENV, capture_output=True, text=True)
    return bool(set(done.stdout.splitlines()) - {target})


def observe(tools, repo, kind, commit, target, flag_sets=FLAGS[:3]):
    records = []
    if kind == "hidden":
        kind += ", imported" if imported(repo, target) else ", no import names it"
    for label, tool in tools:
        for flags in flag_sets:
            found = automatic(tool, repo, flags)
            records.append((kind, label, " ".join(flags) or "default", commit, target, found))
    return records


def replay(source, tools, jobs, flag_sets):
    records = []
    with tempfile.TemporaryDirectory() as folder:
        repo = Path(folder) / "repo"
        subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(source), str(repo)],
                       env=ENV, check=True, capture_output=True)
        for kind, commit, parent, changes in jobs:
            git(repo, "checkout", "-qf", "--detach", commit)
            git(repo, "clean", "-qffdx")
            git(repo, "reset", "-q", "--soft", parent)
            if kind == "intact":
                records += observe(tools, repo, kind, commit, None, flag_sets)
                continue
            wanted = "A" if kind == "hidden" else "M"
            paths = sorted(p for k, p in changes if k == wanted and p.endswith(SOURCE))
            if not paths:
                continue
            target = random.Random(commit).choice(paths)
            git(repo, "reset", "-q", "--", target)
            records += observe(tools, repo, kind, commit, target)
    return records


def mistake(source, tools, commit, fix):
    with tempfile.TemporaryDirectory() as folder:
        repo = Path(folder) / "repo"
        subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(source), str(repo)],
                       env=ENV, check=True, capture_output=True)
        git(repo, "checkout", "-qf", "--detach", commit)
        git(repo, "reset", "-q", "--soft", commit + "^")
        added = [] if fix == "-" else git(repo, "diff", "--no-renames", "--diff-filter=A", "--name-only", "-z",
                                          fix + "^", fix).split("\0")[:-1]
        for path in added:
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_text(git(repo, "show", f"{fix}:{path}"), encoding="utf-8")
        print(git(source, "show", "-s", "--format=%h %ad %s", "--date=short", commit).strip())
        print("   added later:", added)
        for _, label, flags, _, _, found in observe(tools, repo, "mistake", commit, None):
            print("  ", label, flags, "skipped" if found is None else
                  {"automatic": [row[:3] for row in found[0]], "manual": sorted(found[1])})


def main(argv):
    source = Path(argv[0]).resolve()
    size = next((int(a[3:]) for a in argv if a.startswith("-n=")), 60)
    seed = next((int(a[7:]) for a in argv if a.startswith("--seed=")), 1)
    tools = [(label, Path(path).resolve()) for label, path in
             (a.split("=", 1) for a in argv[1:] if not a.startswith("-"))]
    mistakes = [a[10:].split(":") for a in argv if a.startswith("--mistake=")]
    for commit, fix in mistakes:
        mistake(source, tools, commit, fix)
    if mistakes:
        return
    flag_sets = FLAGS[:1] if "--intact-only" in argv else FLAGS[:3]
    plain, adding, all_plain, all_adding = sample(source, size, seed)
    jobs = [("intact", *row) for row in plain]
    jobs += [(kind, *row) for row in adding for kind in ("hidden", "partial")]
    if "--intact-only" in argv:
        jobs = jobs[:len(plain)]
    jobs.sort(key=lambda job: job[1])
    workers = min(6, os.cpu_count() or 1)
    with ThreadPoolExecutor(workers) as pool:
        parts = pool.map(lambda n: replay(source, tools, jobs[n::workers], flag_sets), range(workers))
        records = [record for part in parts for record in part]
    print(f"{source.name}: {len(plain)} of {all_plain} source commits, {len(adding)} of {all_adding} that add source")
    table = {}
    for kind, label, flags, commit, target, found in records:
        row = table.setdefault((kind, label, flags), Counter())
        row["states"] += 1
        if found is None:
            row["skipped"] += 1
            continue
        rows, manual = found
        paths = {path for path, *_ in rows}
        row["target"] += target in paths
        row["manual target"] += target in manual and target not in paths
        row["states with another warning"] += bool(paths - {target})
    for key, row in sorted(table.items()):
        print("  ", *key, json.dumps(row))
    if "-v" in argv:
        for kind, label, flags, commit, target, found in records:
            for path, importer, line, detail in found[0] if found else ():
                if path != target and (label != "old"):
                    print("  ", kind, flags, commit[:10], "hid", target, "| warned", path, "via", importer, line, detail)


if __name__ == "__main__":
    main(sys.argv[1:])
