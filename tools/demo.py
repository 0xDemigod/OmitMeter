"""Reproduce the gap between a working checkout and the proposed commit."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

TOOL = Path(__file__).resolve().parents[1] / "standalone" / "omitmeter.py"


def main():
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("GIT_", "PYTHON"))}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        def run(*cmd, expect=0):
            proc = subprocess.run(cmd, cwd=root, env=env, text=True, capture_output=True)
            if proc.returncode != expect:
                raise RuntimeError(f"Expected {expect}, got {proc.returncode}: {proc.stdout} {proc.stderr}")
            return proc.stdout.strip()

        def git(*args):
            return run("git", "-c", "user.name=Demo", "-c", "user.email=demo@example.test", *args)

        def stage_version(api):
            (root / "prices.py").write_text(f"def {api}(amount):\n    return amount * 100\n")
            (root / "receipt.py").write_text(f"from prices import {api}\nassert {api}(2) == 200\n")

        git("init", "--template=", "-q")
        stage_version("in_cents")
        git("add", "prices.py", "receipt.py")
        git("commit", "-qm", "receipt")
        stage_version("to_cents")
        git("add", "prices.py")
        run(sys.executable, "-B", "receipt.py")
        print("1. The local receipt works. Both files were edited.")
        print(git("status", "--short").splitlines()[0])
        print("2. Only prices.py is staged. A clean checkout of that index:")
        snapshot = root / "snapshot"
        snapshot.mkdir()
        for name in ("prices.py", "receipt.py"):
            (snapshot / name).write_text(git("show", ":" + name) + "\n")
        failed = subprocess.run([sys.executable, "-B", "receipt.py"], cwd=snapshot,
                                env=env, text=True, capture_output=True)
        if failed.returncode == 0 or "ImportError" not in failed.stderr:
            raise RuntimeError("The missing import was not reproduced")
        print("   ImportError: receipt.py still imports in_cents")
        command = (sys.executable, "-B", str(TOOL), ".", "--content", "--check")
        before = (root / ".git/index").read_bytes()
        alert = run(*command, expect=1)
        if "Check 'receipt.py' against 'prices.py'" not in alert or before != (root / ".git/index").read_bytes():
            raise RuntimeError(alert)
        print("3.", alert.splitlines()[1])
        git("add", "receipt.py")
        run(*command)
        print("4. Staged receipt.py as well. No warning.\nTemporary repository removed on exit.")


if __name__ == "__main__":
    main()
