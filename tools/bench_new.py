"""Measure --worktree --include-new on synthetic Git indexes, not historical recall.

Run with one or more trusted portable omitmeter.py files. CSV goes to stdout.
A hit is the exact new path and staged consumer, without extra suggestions.
Each omission is retested after staging the module. Controls share the same
filenames wherever possible. A name-only companion is scored separately.
The flat-module cases need Python 3.10+ for the standard-library inventory.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Optional


SOURCE = "shop/basket.py"
TARGET = "shop/totals.py"
IMPORT = "from shop.totals import subtotal"
DECOYS = ("shop/total.py", "shop/totals_old.py", "shop/delivery.py", "other/totals.py")


@dataclass(frozen=True)
class Case:
    name: str
    staged: str = IMPORT
    source: str = SOURCE
    target: str = TARGET
    head: Optional[str] = ""
    working: Optional[str] = None
    ignored: bool = False
    extra: tuple = ()


OMISSIONS = (
    Case("flat module", "import totals", "basket.py", "totals.py"),
    Case("flat symbol", "from totals import subtotal", "basket.py", "totals.py"),
    Case("absolute", "import shop.totals"),
    Case("alias", "import shop.totals as calc"),
    Case("symbol"),
    Case("member", "from shop import totals"),
    Case("relative", "from . import totals"),
    Case("relative symbol", "from .totals import subtotal"),
    Case("parent", "from ..totals import subtotal", "shop/cart/basket.py"),
    Case("src layout", IMPORT, "src/shop/basket.py", "src/shop/totals.py"),
    Case("new consumer", head=None),
    Case("removed after staging", working=""),
)
CONTROLS = (
    Case("stdlib", "from math import floor", "basket.py", "math.py"),
    Case("unrelated", "import math"),
    Case("prefix only", "import shop.totalizer"),
    Case("other directory", "import vendor.totals"),
    Case("no new import", head=IMPORT),
    Case("alias only", "import shop.totals as calc", head="import shop.totals"),
    Case("added after staging", "", working=IMPORT),
    Case("ignored target", ignored=True),
    Case("comment", "# " + IMPORT),
    Case("string", f'example = "{IMPORT}"'),
    Case("malformed", IMPORT + "\nif ("),
    Case("ambiguous roots", extra=("src/shop/totals.py",)),
    Case("different package at root", IMPORT, "src/shop/basket.py", "src/shop/totals.py",
         extra=("shop/delivery.py",)),
    Case("module and package", extra=("shop/totals/__init__.py",)),
    Case("shadowed parent", extra=("shop.py",)),
)
COMPANION = Case("conventional test", "", target="tests/test_basket.py")


def run(repo, *args, allowed=(0,)):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", PYTHONUTF8="1")
    result = subprocess.run(args, cwd=repo, env=env, capture_output=True, timeout=30)
    if result.returncode not in allowed:
        raise RuntimeError(f"{args} exited {result.returncode}: {result.stderr!r}")
    return result.stdout.decode("utf-8")


def setup(repo, case):
    def write(name, text):
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")

    run(repo, "git", "init", "-q")
    write(".gitignore", "/" + case.target if case.ignored else "")
    root = "src/" if case.source.startswith("src/") else ""
    new = (case.target, *case.extra, *(root + name for name in DECOYS))
    for path in (case.source, *new):
        for parent in Path(path).parents:
            init = parent / "__init__.py"
            if parent.as_posix() not in (".", "src") and init.as_posix() not in new:
                write(init, "")
    if case.head is not None:
        write(case.source, case.head + "\nquantity = 1")
    run(repo, "git", "add", ".")
    run(repo, "git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "-qm", "base")
    write(case.source, case.staged + "\nquantity = 2")
    run(repo, "git", "add", "--", case.source)
    if case.working is not None:
        write(case.source, case.working + "\nquantity = 3")
    for path in new:
        write(path, "def subtotal(prices):\n    return sum(prices)")


def probe(repo, script, case, kind):
    cmd = (sys.executable, "-B", script, ".", "--worktree", "--include-new")
    index = repo / ".git/index"
    before = index.read_bytes()
    plain = run(repo, *cmd)
    report = json.loads(run(repo, *cmd, "--json", "--check", allowed=(0, 1)))
    if before != index.read_bytes() or report["verdict"] != "abstain":
        raise RuntimeError(f"{case.name}: changed index or unexpected historical verdict")
    rows = [r for r in report["local_matches"] if r.get("untracked")]
    lines = [s.strip() for s in plain.splitlines() if s.strip().startswith("[new file]")]
    confirmed = {w["path"] for w in report.get("missing", {}).get("warnings", ())}
    wanted = [f"[new file] {r['path']!a} via {r['source']!a}: {r['detail']}"
              for r in rows if r["path"] not in confirmed]
    if lines != wanted or any(not r["unstaged"] or r["source"] != case.source for r in rows):
        raise RuntimeError(f"{case.name}: inconsistent text or JSON: {lines} vs {wanted}")
    expected = case.target if kind in ("omission", "companion") else ""
    actual = ";".join(r["path"] for r in rows)
    imports = ";".join(r["path"] for r in rows if r.get("import_match"))
    return dict(case=case.name, kind=kind, expected=expected, new_paths=actual, imports=imports)


def trial(script, case, kind):
    with tempfile.TemporaryDirectory() as folder:
        repo = Path(folder)
        setup(repo, case)
        rows = [probe(repo, script, case, kind)]
        if kind == "omission":
            run(repo, "git", "add", "--", case.target)
            rows.append(probe(repo, script, case, "repaired"))
        return rows


def measure(script):
    digest = hashlib.sha256(script.read_bytes()).hexdigest()
    groups = (("omission", OMISSIONS), ("control", CONTROLS), ("companion", (COMPANION,)))
    with ThreadPoolExecutor(max_workers=4) as pool:
        trials = [pool.submit(trial, script, case, kind) for kind, cases in groups for case in cases]
        rows = [row for task in trials for row in task.result()]
    if digest != hashlib.sha256(script.read_bytes()).hexdigest():
        raise RuntimeError("CLI changed during measurement")
    print(digest, file=sys.stderr)
    for kind in ("omission", "repaired", "control", "companion"):
        group = [r for r in rows if r["kind"] == kind]
        exact = sum(r["new_paths"] == r["expected"] for r in group)
        imports = sum(bool(r["imports"]) for r in group)
        print(f"  {kind}: exact {exact}/{len(group)}, explicit rows {imports}", file=sys.stderr)
    return [dict(sha256=digest, **row) for row in rows]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scripts", type=Path, nargs="+")
    results = [r for script in parser.parse_args().scripts for r in measure(script.resolve())]
    output = csv.DictWriter(sys.stdout, fieldnames=results[0], lineterminator="\n")
    output.writeheader()
    output.writerows(results)
