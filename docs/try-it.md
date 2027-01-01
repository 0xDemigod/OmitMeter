# Try it on a real index

## New module

Run this in the extracted OmitMeter folder. The first call should mention
`shop/totals.py`; the second should not. Neither command executes the shop.

```sh
tool="$(pwd)/standalone/omitmeter.py"
repo="$(mktemp -d)"
(
    set -eu
    cd "$repo"
    unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR GIT_OBJECT_DIRECTORY
    unset GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_CONFIG GIT_CONFIG_COUNT GIT_CONFIG_PARAMETERS
    export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
    git init -q --template=
    mkdir shop
    printf 'from .totals import subtotal\n' > shop/cart.py
    printf 'def subtotal(items): return sum(items)\n' > shop/totals.py
    git add shop/cart.py
    python3 "$tool" .
    git add shop/totals.py
    python3 "$tool" .
)
printf 'Demo folder: %s\n' "$repo"
```

First call:

```text
COMMIT CHECK
  [untracked] 'shop/totals.py' needed by 'shop/cart.py' line 1: imports '.totals'
```

Second call:

```text
COMMIT CHECK
  Nothing missing found in 2 checked file(s).
```

Both also print the history section, which abstains in a new repository.

The check matches untracked files by path and doesn't open them. It can miss
dynamic imports and alternate import roots. Ignored and ambiguous files are
notes, not warnings. Inspect a file before staging it. You can delete the demo directory afterwards.

## Unstaged test

This example checks a small, actual Git working tree rather than replaying
hidden files. There is no co-edit history connecting these files yet, so
the history review abstains. The imports are intact. The optional index check points out
a modified test that matches a staged source file, without depending on
the historical warning.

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

    # Stage the test, then edit the source again without staging it.
    git add tests/test_ledger.py
    printf '\n# Check the inputs separately.\n' >> src/ledger.py
    python3 "$tool" . --worktree
    git status --short

    # Stage the remaining source edit, leaving the unrelated note alone.
    git add src/ledger.py
    python3 "$tool" . --worktree
    git status --short
)
printf 'Example repository: %s\n' "$repo"
```

First check:

```text
COMMIT CHECK
  Nothing missing found in 1 checked file(s).

INDEX CHECK
  [unstaged change] 'tests/test_ledger.py' via 'src/ledger.py': matching source and test names

OMITMETER / HISTORY · ABSTAIN
Historical gate: fewer than 20 hidden-file trials; fewer than 10 predictions; did not beat the popularity baseline.
Hidden recovery: 0/0 vs popularity 0/0 · 0 guesses
Intact alerts: 0/0 · budget 10.0%
```

The test is actually modified in the worktree and missing from the index.
The unrelated modified note does not appear. This is a review suggestion,
not proof that a file belongs in the commit and not an error.

Second check, after staging the test and editing the source again:

```text
COMMIT CHECK
  Nothing missing found in 2 checked file(s).

INDEX CHECK
No related unstaged changes identified. Not a completeness guarantee.
  [partially staged] 'src/ledger.py'

OMITMETER / HISTORY · ABSTAIN
Historical gate: fewer than 20 hidden-file trials; fewer than 10 predictions; did not beat the popularity baseline.
Hidden recovery: 0/0 vs popularity 0/0 · 0 guesses
Intact alerts: 0/0 · budget 10.0%
 M NOTES.md
MM src/ledger.py
M  tests/test_ledger.py
```

The test is now staged. The source has both staged and unstaged edits,
shown by the two `M` characters in Git's status. Review the additional
edits; they might be intentional partial staging.

Third check, after staging the remaining source edit:

```text
COMMIT CHECK
  Nothing missing found in 2 checked file(s).

INDEX CHECK
No related unstaged changes identified. Not a completeness guarantee.

OMITMETER / HISTORY · ABSTAIN
Historical gate: fewer than 20 hidden-file trials; fewer than 10 predictions; did not beat the popularity baseline.
Hidden recovery: 0/0 vs popularity 0/0 · 0 guesses
Intact alerts: 0/0 · budget 10.0%
 M NOTES.md
M  src/ledger.py
M  tests/test_ledger.py
```

There is no longer a modified companion or partially staged path to check.
OmitMeter did not stage files or alter the note. You can delete the
disposable repository printed above when finished.
