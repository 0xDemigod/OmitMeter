# Try it on a real index

## New module

Set `tool` once before either example (macOS, Linux or Git Bash):

- [Pilot](pilot.md): keep its `tool` value in the same shell.
- Downloads: `tool="$HOME/Downloads/omitmeter.py"`
- From a checkout or extracted folder: `tool="$(pwd)/standalone/omitmeter.py"`

In Git Bash, replace `python3` in both examples with `python` if needed.
Use `py -3` only if `py -3 --version` reports Python 3.9 or later.

The first call should mention `shop/totals.py`; the second should not.
Neither command executes the shop.

```sh
(
    set -eu
    if [ ! -f "${tool:-}" ]; then
        printf '%s\n' 'Set tool as shown above.' >&2
        exit 1
    fi
    unset CDPATH
    repo="$(mktemp -d)" || exit 1
    [ -n "$repo" ] && [ -d "$repo" ] || exit 1
    cd -- "$repo" || exit 1
    unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR GIT_OBJECT_DIRECTORY
    unset GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_CONFIG GIT_CONFIG_COUNT GIT_CONFIG_PARAMETERS
    export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
    git init -q --template= || exit 1
    mkdir shop
    printf 'from .totals import subtotal\n' > shop/cart.py
    printf 'def subtotal(items): return sum(items)\n' > shop/totals.py
    git add shop/cart.py
    status=0
    python3 "$tool" . --check || status=$?
    printf 'exit=%s\n' "$status"
    test "$status" -eq 1 || exit 1
    git add shop/totals.py
    python3 "$tool" . --check || exit 1
    printf 'exit=0\n'
    printf 'Demo folder: %s\n' "$repo"
)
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

The exit codes are 1 and 0, respectively. Both also print the history section,
which abstains in a new repository.

The check matches untracked files by path and doesn't open them. It can miss
dynamic imports and alternate import roots. Ignored and ambiguous files are
notes, not warnings. Inspect a file before staging it. You can delete the demo directory afterwards.

### Windows (PowerShell)

Set `$tool` once in PowerShell (`python --version` must be 3.9 or later, and `git.exe --version` 2.35 or later; replace `python` below with `py -3` if you use the Python Launcher):

- [Pilot](pilot.md#windows-powershell): keep its checksum-verified `$tool` value in the same session.
- Downloads: `$tool = Join-Path $HOME 'Downloads\omitmeter.py'`
- From a checkout or extracted folder: `$tool = Join-Path (Get-Location) 'standalone\omitmeter.py'`

```powershell
& {
    $ErrorActionPreference = 'Stop'
    $PSNativeCommandUseErrorActionPreference = $false
    if (-not $tool -or -not (Test-Path -LiteralPath $tool -PathType Leaf)) {
        throw 'Set $tool as shown above.'
    }
    $gitVars = @(
        'GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR',
        'GIT_OBJECT_DIRECTORY', 'GIT_ALTERNATE_OBJECT_DIRECTORIES',
        'GIT_CONFIG', 'GIT_CONFIG_COUNT', 'GIT_CONFIG_PARAMETERS',
        'GIT_CONFIG_GLOBAL', 'GIT_CONFIG_NOSYSTEM'
    )
    $saved = @{}
    foreach ($name in $gitVars) {
        $saved[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
    }
    $pushed = $false
    try {
        $repo = Join-Path ([System.IO.Path]::GetTempPath()) ("omitmeter-demo-" + [System.Guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $repo | Out-Null
        Push-Location -LiteralPath $repo
        $pushed = $true
        foreach ($name in $gitVars) {
            [Environment]::SetEnvironmentVariable($name, $null, 'Process')
        }
        $env:GIT_CONFIG_GLOBAL = 'NUL'
        $env:GIT_CONFIG_NOSYSTEM = '1'
        git.exe init -q --template=
        if ($LASTEXITCODE -ne 0) { throw "git init failed ($LASTEXITCODE)" }
        New-Item -ItemType Directory -Path 'shop' | Out-Null
        Set-Content -LiteralPath 'shop/cart.py' -Value 'from .totals import subtotal' -Encoding utf8
        Set-Content -LiteralPath 'shop/totals.py' -Value 'def subtotal(items): return sum(items)' -Encoding utf8

        git.exe add shop/cart.py
        if ($LASTEXITCODE -ne 0) { throw "git add failed ($LASTEXITCODE)" }
        python "$tool" . --check
        $firstExit = $LASTEXITCODE
        Write-Output "exit=$firstExit"
        if ($firstExit -ne 1) { throw "Expected exit 1, got $firstExit" }

        git.exe add shop/totals.py
        if ($LASTEXITCODE -ne 0) { throw "git add failed ($LASTEXITCODE)" }
        python "$tool" . --check
        $secondExit = $LASTEXITCODE
        Write-Output "exit=$secondExit"
        if ($secondExit -ne 0) { throw "Expected exit 0, got $secondExit" }
        Write-Output "Demo folder: $repo"
    } finally {
        try {
            if ($pushed) {
                Pop-Location
            }
        } finally {
            foreach ($name in $gitVars) {
                [Environment]::SetEnvironmentVariable($name, $saved[$name], 'Process')
            }
        }
    }
}
```

The first `--check` prints the missing `shop/totals.py` warning and `exit=1`; after staging `shop/totals.py`, the second `--check` prints `Nothing missing found in 2 checked file(s).` and `exit=0`. When finished, delete only the folder printed after `Demo folder:`.

## Unstaged test

This example checks a small, actual Git working tree rather than replaying
hidden files. There is no co-edit history connecting these files yet, so
the history review abstains. The imports are intact. The optional index check points out
a modified test that matches a staged source file, without depending on
the historical warning.

Use the same [tool path](#new-module). This creates a disposable repository
and uses only local author settings.

```sh
(
    set -eu
    if [ ! -f "${tool:-}" ]; then
        printf '%s\n' 'Set tool as shown above.' >&2
        exit 1
    fi
    unset CDPATH
    repo="$(mktemp -d)" || exit 1
    [ -n "$repo" ] && [ -d "$repo" ] || exit 1
    cd -- "$repo" || exit 1
    unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR GIT_OBJECT_DIRECTORY
    unset GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_CONFIG GIT_CONFIG_COUNT GIT_CONFIG_PARAMETERS
    export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1

    git init -q --template= || exit 1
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
    python3 "$tool" . --worktree --check || exit 1

    # Stage the test, then edit the source again without staging it.
    git add tests/test_ledger.py
    printf '\n# Check the inputs separately.\n' >> src/ledger.py
    python3 "$tool" . --worktree --check || exit 1
    git status --short

    # Stage the remaining source edit, leaving the unrelated note alone.
    git add src/ledger.py
    python3 "$tool" . --worktree --check || exit 1
    git status --short
    printf 'Example repository: %s\n' "$repo"
)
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

The test’s modification is in the worktree but has not been staged.
The unrelated modified note does not appear. This is a review suggestion,
not proof that a file belongs in the commit and not an error. All three
checks exit 0.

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
