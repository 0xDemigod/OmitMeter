# Try OmitMeter before you commit

Run it manually in a normal project terminal after your usual `git add`, not from a hook or an alternate-index workflow. This RC8 snapshot checks the normal Git index, even if `GIT_INDEX_FILE` points elsewhere. It checks staged Python, JavaScript and TypeScript code and selected file references for missing files and names. Try one commit first. If it helps, keep a tally over the next ten. No hook or package installation is needed.

## Download once

Python 3.9+ and Git 2.35+ are required. Right-click [the pinned RC8 source snapshot](https://raw.githubusercontent.com/0xDemigod/OmitMeter/ac2ab1846c5b38250958e7765c1d617a06560e81/standalone/omitmeter.py), choose **Save Link As…** and save it as `~/Downloads/omitmeter.py`, outside your project. Use your actual saved path if different. This pinned RC8 source snapshot is a development build, not a published release; if you downloaded the published RC7 prerelease, use the [RC7 pilot instructions](https://github.com/0xDemigod/OmitMeter/blob/v1.2.0rc7/docs/pilot.md#download-once) and its matching checksum instead. In a macOS/Linux shell, first check `python3 --version` and `git --version`. Continue only if they report Python 3.9 or later and Git 2.35 or later. Verify that the downloaded file is the RC8 build before running it:

```sh
tool=''
candidate="$HOME/Downloads/omitmeter.py"
if [ -f "$candidate" ] && python3 -c 'from pathlib import Path; import hashlib,sys; actual=hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest(); sys.exit("checksum mismatch") if actual!="51b67dd75411fc31bb5a6727c7ad2aa11a3f12f5bace04d96ceee26f9ba08c84" else print("Checksum OK")' "$candidate"; then
    tool="$candidate"
    printf 'Using %s\n' "$tool"
fi
```

Continue only if the checksum passes. In the same shell, from your project root:

```sh
if [ -n "${tool:-}" ] && [ -f "$tool" ]; then
    status=0
    python3 "$tool" --check || status=$?
    printf 'exit=%s\n' "$status"
else
    printf '%s\n' 'Download and verify the tool first.' >&2
fi
```

### Windows (PowerShell)

First check `python --version` and `git.exe --version`. If `python` is unavailable or older than 3.9, use `py -3` only if `py -3 --version` reports Python 3.9 or later. Continue only with a suitable Python and Git 2.35 or later. Verify the same downloaded file before running it:

```powershell
$tool = $null
$candidate = Join-Path $HOME 'Downloads\omitmeter.py'
if ((Test-Path -LiteralPath $candidate -PathType Leaf) -and
    ((Get-FileHash -LiteralPath $candidate -Algorithm SHA256).Hash -ieq '51b67dd75411fc31bb5a6727c7ad2aa11a3f12f5bace04d96ceee26f9ba08c84')) {
    $tool = $candidate
    Write-Output 'Checksum OK'
} else {
    Write-Output 'Download and verify the RC8 file first.'
}
```

Continue only if the checksum passes. In the same PowerShell session, from your project:

```powershell
if ($tool -and (Test-Path -LiteralPath $tool -PathType Leaf)) {
    python "$tool" --check
    Write-Output "exit=$LASTEXITCODE"
} else {
    Write-Output 'Download and verify the tool first.'
}
```

If using `py -3`, replace only the `python "$tool" --check` line inside the guarded block with `py -3 "$tool" --check`. The exit codes below apply to OmitMeter itself, not an interpreter or command-not-found error.

A missing file looks like this:

```text
[untracked] 'shop/totals.py' needed by 'shop/cart.py' line 1: imports '.totals'
```

Exit 1 means a warning (including history alerts); inspect it before staging anything. Exit 0 means no warning, not proof that the commit is complete. Exit 2 means the check couldn't finish, for example an unresolved merge.

Ignored-file notes follow your current local Git ignore rules, so an unstaged ignore-file change can alter the warning even when the staged files are unchanged.

OmitMeter runs locally. It can miss dynamic references and unsupported configuration. A warning can be wrong, so keep this check optional. [Try the synthetic example first (macOS, Linux or Git Bash).](try-it.md#new-module) If switching from PowerShell to Git Bash, set `tool` again there to the same checksum-verified file; the PowerShell variable does not carry over.

### What if I normally use `git commit -a`?

Git's [`-a` option](https://git-scm.com/docs/git-commit) stages tracked edits and deletions as part of committing. It leaves new untracked files out. A manual OmitMeter run before that only checks the existing index.

For example, edit a tracked `shop/cart.py` to import a new, untracked `shop/totals.py`. With nothing staged, OmitMeter prints `Nothing staged. Stage a change and rerun.` and exits 0. Git's `git commit --dry-run -a --porcelain --untracked-files=all` instead previews:

```text
M  shop/cart.py
?? shop/totals.py
```

The new helper is left out. Explicitly stage the intended files and inspect `git diff --cached` before running the check. In this example, staging just the importer produces the missing-file warning shown above; inspecting and staging the helper clears it. If you decide to commit, use ordinary `git commit` without `-a` or file-name arguments so Git does not select different content. Rerun the check after changing what's staged.

[Report a miss or false alarm](https://github.com/0xDemigod/OmitMeter/issues/new) with a made-up example. If you kept a tally, include how many checks you ran, what they caught and what they missed. Leave out private code, paths, logs and commit IDs.
