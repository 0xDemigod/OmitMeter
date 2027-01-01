"""Reproduce a package export and a genuinely missing submodule on disposable indexes."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def demonstrate(tool):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("GIT_", "PYTHON"))}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    digest = hashlib.sha256(tool.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory() as base:
        repo = Path(base) / "repo"
        repo.mkdir()

        def run(*cmd, cwd=repo, status=0):
            p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, timeout=90)
            if p.returncode != status:
                raise RuntimeError(f"Expected exit {status}, got {p.returncode}: {p.stderr!r}")
            return p.stdout, p.stderr

        def git(*args):
            return run("git", "-c", "user.name=Demo", "-c", "user.email=demo@example.test", *args)[0]

        def write(path, data):
            file = repo / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(data + "\n", encoding="utf-8")

        def exercise_index(label, expected_output, missing=False):
            snapshot = Path(base) / label
            for raw in git("ls-files", "-z").rstrip(b"\0").split(b"\0"):
                path = raw.decode("ascii")
                target = snapshot / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(git("show", ":" + path))
            command = (sys.executable, "-E", "-S", "-B", "-m", "shop.cart")
            output, error = run(*command)
            if output.decode().strip() != expected_output or error:
                raise RuntimeError("The working copy did not run as expected")
            output, error = run(*command, cwd=snapshot, status=int(missing))
            if missing:
                if b"ModuleNotFoundError: No module named 'shop.rate'" not in error or output:
                    raise RuntimeError("Unexpected indexed import error")
            elif output.decode().strip() != expected_output or error:
                raise RuntimeError("The proposed commit did not run as expected")
            print("  Working copy: OK; proposed commit:",
                  "ModuleNotFoundError: No module named 'shop.rate'" if missing else "OK")

        def inspect(expected, exports=False, missing=False):
            flags = ["--worktree", "--include-new"]
            if exports:
                flags.append("--package-exports")
            flags.append("--check")
            index = (repo / ".git/index").read_bytes()
            command = (sys.executable, "-B", str(tool), ".", *flags)
            plain, error = run(*command, status=int(missing))
            if error or index != (repo / ".git/index").read_bytes():
                raise RuntimeError("Plain review produced stderr or changed the index")
            raw, error = run(*command, "--json", status=int(missing))
            if error or index != (repo / ".git/index").read_bytes():
                raise RuntimeError("JSON review produced stderr or changed the index")
            report = json.loads(raw)
            rows = report["local_matches"]
            if report["verdict"] != "abstain" or report["partial"]:
                raise RuntimeError("Unexpected history verdict or partial staging")
            expected_rows = [{"source": "shop/cart.py", "path": "shop/rate.py",
                              "unstaged": True, "untracked": True, "import_match": True,
                              "detail": "new Python import in the index", "score": .95}] if expected else []
            if rows != expected_rows:
                raise RuntimeError(f"Unexpected import suggestions: {rows!r}")
            confirmed = [(w["path"], w["importer"], w["line"]) for w in report["missing"]["warnings"]]
            if confirmed != ([("shop/rate.py", "shop/cart.py", 1)] if missing else []):
                raise RuntimeError(f"Unexpected commit check: {confirmed!r}")
            lines = [line.strip() for line in plain.decode().splitlines()
                     if line.strip().startswith(("[new file]", "[untracked]"))]
            expected_line = "[new file] 'shop/rate.py' via 'shop/cart.py': new Python import in the index"
            if missing:
                expected_line = "[untracked] 'shop/rate.py' needed by 'shop/cart.py' line 1: imports 'shop.rate'"
            if lines != ([expected_line] if expected or missing else []):
                raise RuntimeError("Plain and JSON suggestions disagree")
            print("  " + " ".join(flags))
            print("    " + (expected_line if expected or missing else "No import suggestion."))
            print(f"    Exit {int(missing)} in text and JSON, index bytes unchanged.")

        git("init", "--template=", "-q")
        write("shop/__init__.py", "rate = 3")
        write("shop/cart.py", "print('initial')")
        git("add", "shop")
        git("commit", "-qm", "initial")

        write("shop/cart.py", "from shop import rate\nprint(rate)")
        git("add", "shop/cart.py")
        write("shop/rate.py", "units = 7")
        print("1. The untracked file is not required: rate already exists in the package initializer.")
        exercise_index("export", "3")
        inspect(expected=True)
        inspect(expected=False, exports=True)
        git("commit", "-qm", "use package export")

        write("shop/cart.py", "from shop.rate import units\nprint(units)")
        git("add", "shop/cart.py")
        print("\n2. The newly staged code really needs shop/rate.py.")
        exercise_index("missing", "7", missing=True)
        inspect(expected=False, missing=True)
        inspect(expected=True, exports=True, missing=True)

        print("\n3. Stage the missing submodule and review again.")
        git("add", "shop/rate.py")
        exercise_index("fixed", "7")
        inspect(expected=False, exports=True)
    if hashlib.sha256(tool.read_bytes()).hexdigest() != digest:
        raise RuntimeError("The portable CLI changed during the demo")
    print("\nAll checks passed. Temporary repository and snapshots removed.")
    print("Portable CLI SHA-256:", digest)


if __name__ == "__main__":
    default = Path(__file__).resolve().parents[1] / "standalone" / "omitmeter.py"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tool", nargs="?", type=Path, default=default, help="trusted single-file OmitMeter CLI")
    demonstrate(parser.parse_args().tool.resolve(strict=True))
