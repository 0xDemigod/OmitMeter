# Try OmitMeter before you commit

Run it manually after your usual `git add`. It checks staged Python, JavaScript and TypeScript code and selected file references for missing files and names. Try one commit first. If it helps, keep a tally over the next ten. No hook or package installation is needed.

## Download once

Python 3.9+ and Git 2.35+ are required. Save the RC7 `standalone/omitmeter.py` from your release archive or checkout as `~/Downloads/omitmeter.py`. The [quick start](../README.md#try-it) also links to the repository copy. In a macOS/Linux shell, verify that the downloaded file is the RC7 build before running it:

```sh
tool=''
candidate="$HOME/Downloads/omitmeter.py"
if [ -f "$candidate" ] && python3 -c 'from pathlib import Path; import hashlib,sys; actual=hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest(); sys.exit("checksum mismatch") if actual!="21e41c85b1a5c473f72d873faebd9fad4553f53fc6726f1d74783bacf1473941" else print("Checksum OK")' "$candidate"; then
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

Verify the same downloaded file before running it:

```powershell
$tool = $null
$candidate = Join-Path $HOME 'Downloads\omitmeter.py'
if ((Test-Path -LiteralPath $candidate -PathType Leaf) -and
    ((Get-FileHash -LiteralPath $candidate -Algorithm SHA256).Hash -ieq '21e41c85b1a5c473f72d873faebd9fad4553f53fc6726f1d74783bacf1473941')) {
    $tool = $candidate
    Write-Output 'Checksum OK'
} else {
    Write-Output 'Download and verify the RC7 file first.'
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

Use `py -3 "$tool" --check` instead if `py -3 --version` reports Python 3.9 or later.

A missing file looks like this:

```text
[untracked] 'shop/totals.py' needed by 'shop/cart.py' line 1: imports '.totals'
```

Exit 1 means a warning (including history alerts); inspect it before staging anything. Exit 0 means no warning, not proof that the commit is complete. Exit 2 means the check couldn't finish, for example an unresolved merge.

OmitMeter runs locally. It can miss dynamic references and unsupported configuration. A warning can be wrong, so keep this check optional. [Try the synthetic example first.](try-it.md#new-module)

[Report a miss or false alarm](https://github.com/0xDemigod/OmitMeter/issues/new) with a made-up example. If you kept a tally, include how many checks you ran, what they caught and what they missed. Leave out private code, paths, logs and commit IDs.
