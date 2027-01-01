# Path checkpoints

When every tracked edit in the working tree is meant for the same commit,
capture that set before staging. Then check the index against the checkpoint
immediately before committing. Unlike historical suggestions, this check does
not require training data.

## Try it

From the OmitMeter checkout, run this in a macOS/Linux shell or Git Bash.
Everything except the OmitMeter invocation happens in a disposable repository;
the checkpoint stays outside it.

```sh
tool="$(pwd)/omitmeter.py"
tmp="$(mktemp -d)"
(
    set -eu
    unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR GIT_OBJECT_DIRECTORY
    unset GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_CONFIG GIT_CONFIG_COUNT GIT_CONFIG_PARAMETERS
    export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
    mkdir "$tmp/repo"
    cd "$tmp/repo"
    git init -q --template=
    git config user.name "Example author"
    git config user.email "example@example.test"
    mkdir src tests
    printf 'def total(n, price):\n    return n * price\n' > src/ledger.py
    printf 'from src.ledger import total\n\ndef test_total():\n    assert total(2, 5) == 10\n' > tests/test_ledger.py
    printf 'development notes\n' > NOTES.md
    git add -A
    git commit -qm "base"

    # These are the two intended files.
    printf 'def total(n, price):\n    return n * price + 1\n' > src/ledger.py
    printf 'from src.ledger import total\n\ndef test_total():\n    assert total(2, 5) == 11\n' > tests/test_ledger.py
    python3 "$tool" . --snapshot "$tmp/intent.json"

    # Forget the test, edit an already-staged file, stage an unrelated file.
    git add src/ledger.py
    printf '\n# Includes the service fee.\n' >> src/ledger.py
    printf 'unrelated note\n' >> NOTES.md
    git add NOTES.md
    status=0
    python3 "$tool" . --verify "$tmp/intent.json" || status=$?
    test "$status" -eq 1

    # Fix staging without losing the unrelated edit.
    git add src/ledger.py tests/test_ledger.py
    git restore --staged NOTES.md
    python3 "$tool" . --verify "$tmp/intent.json"
)
printf 'Example directory: %s\n' "$tmp"
```

Output:

```text
Recorded 2 intended tracked paths:
  'src/ledger.py'
  'tests/test_ledger.py'
Staging differs from snapshot:
  [missing] 'tests/test_ledger.py'
  [extra] 'NOTES.md'
  [partial] 'src/ledger.py'
Staged paths match the snapshot.
```

You can delete the example directory when finished.

## What the result means

- **Missing:** a snapshotted path is absent from the staged changes.
- **Extra:** a staged path was not part of the checkpoint.
- **Partial:** a snapshotted path has staged changes but also has unstaged edits.
- Exit **0** means the snapshot was created or staging matches it; **1** means
  verification found a mismatch; **2** means an error, including a stale or
  malformed snapshot. Add `--json` for script-readable output.

Choose a new checkpoint file if your intent changes. Snapshots are never
overwritten and cannot be verified against a different HEAD or worktree.

## Limits

This checks paths, not exact patches, hunks or file contents. A deliberately
discarded edit can be missing even if the working tree is now clean. Conversely,
changing the contents of an intended file does not fail verification if all its
changes are staged. Untracked files are not included until added to the index.
The check follows Git's visibility rules (including assume-unchanged and
skip-worktree), and it refuses repositories with configured local clean/process
filters rather than executing them. Keep the index and worktree stable during
verification.

Git may compare local file contents to detect changes; the checkpoint itself
records only paths, the base commit and a hashed worktree identifier. The
file is created with mode 0600 on POSIX and is not encrypted. Keep it private,
outside the project, and do not commit it.
