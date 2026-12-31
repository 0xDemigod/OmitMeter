# Try it on a real index

This example checks a small, actual Git working tree rather than replaying
hidden files. There is no co-edit history connecting these files yet, so
OmitMeter cannot qualify an automatic warning. It can still point out a
modified test that matches a staged source file.

Run this from the OmitMeter checkout (macOS, Linux or Git Bash). It creates
a disposable repository and uses only local author settings.

```sh
tool="$(pwd)/omitmeter.py"
repo="$(mktemp -d)"
(
    set -eu
    cd "$repo"
    unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR GIT_OBJECT_DIRECTORY
    unset GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_CONFIG GIT_CONFIG_COUNT GIT_CONFIG_PARAMETERS
    export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1

    git init -q --template=
    git config user.name "Example author"
    git config user.email "example@example.test"
    mkdir -p src tests
    printf 'def total(n, price):\n    return n * price\n' > src/ledger.py
    git add src/ledger.py
    git commit -qm "add ledger"
    printf 'from src.ledger import total\n\ndef test_total():\n    assert total(2, 5) == 10\n' > tests/test_ledger.py
    git add tests/test_ledger.py
    git commit -qm "add ledger test"
    printf 'local development notes\n' > NOTES.md
    git add NOTES.md
    git commit -qm "add notes"

    # Change the calculation, its test and an unrelated note.
    # Only stage the calculation for now.
    printf 'def total(n, price):\n    return n * price + 1\n' > src/ledger.py
    printf 'from src.ledger import total\n\ndef test_total():\n    assert total(2, 5) == 11\n' > tests/test_ledger.py
    printf 'another note\n' >> NOTES.md
    git add src/ledger.py
    python3 "$tool" . --worktree

    # Stage the test, leaving the unrelated note unstaged.
    git add tests/test_ledger.py
    python3 "$tool" . --worktree
    git status --short
)
printf 'Example repository: %s\n' "$repo"
```

First check:

```text
OMITMETER · ABSTAIN
Historical gate: fewer than 20 hidden-file trials; fewer than 10 predictions; did not beat the popularity baseline.
Manual review only (does not affect --check):
  [unstaged change] 'tests/test_ledger.py' via 'src/ledger.py': matching source and test names
Hidden recovery: 0/0 vs popularity 0/0 · 0 guesses
Intact alerts: 0/0 · budget 10.0%
```

The test is actually modified in the worktree and missing from the index.
The unrelated modified note does not appear. This is a review suggestion,
not proof that a file belongs in the commit and not an error.

Second check, after staging the test:

```text
OMITMETER · ABSTAIN
Historical gate: fewer than 20 hidden-file trials; fewer than 10 predictions; did not beat the popularity baseline.
Hidden recovery: 0/0 vs popularity 0/0 · 0 guesses
Intact alerts: 0/0 · budget 10.0%
 M NOTES.md
M  src/ledger.py
M  tests/test_ledger.py
```

There is no longer a modified companion missing from the index. OmitMeter
did not stage the test or alter the note. You can delete the disposable
repository printed above when finished.
