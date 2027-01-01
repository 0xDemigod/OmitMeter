# Try OmitMeter before you commit

Run it manually after your usual `git add`. It checks staged Python, JavaScript and TypeScript imports for missing files. Try one commit first. If it helps, keep a tally over the next ten. No hook or package installation is needed.

## Download once

Python 3.9+ and Git 2.35+ are required. For a macOS/Linux shell, this downloads the pinned 1.2.0rc6 build outside your checkout and verifies its checksum:

```sh
tool=''
tool_dir="$(mktemp -d "${HOME:?}/omitmeter-pilot.XXXXXX")" &&
[ -n "$tool_dir" ] && [ -d "$tool_dir" ] &&
curl --proto '=https' -fsSL "https://raw.githubusercontent.com/0xDemigod/OmitMeter/e4d5fcb5c16d25c3d4064110c00bf23f2f91b651/standalone/omitmeter.py" -o "$tool_dir/omitmeter.py" &&
python3 -c 'from pathlib import Path; import hashlib,sys; actual=hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest(); sys.exit("checksum mismatch") if actual!="ac0fb7f478fb0b616b0cefbfd9f88b071307e20d22d0e9d594c88f12adce9833" else print("Checksum OK")' "$tool_dir/omitmeter.py" &&
tool="$tool_dir/omitmeter.py" &&
printf 'Saved to %s\n' "$tool"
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

A missing file looks like this:

```text
[untracked] 'shop/totals.py' needed by 'shop/cart.py' line 1: imports '.totals'
```

Exit 1 means a warning (including history alerts); inspect it before staging anything. Exit 0 means no warning, not proof that the commit is complete. Exit 2 means the check couldn't finish, for example an unresolved merge.

OmitMeter runs locally. It can miss dynamic imports and files named only in configuration. A warning can be wrong, so keep this check optional. [Try the synthetic example first.](try-it.md#new-module)

Want to share what happened? A single example of a miss or false alarm helps. For a longer trial, include the number of checks, real catches, false alarms and misses. Use counts or a made-up example. Don’t post private code, paths, logs or commit IDs. [Report a finding](https://github.com/0xDemigod/OmitMeter/issues).
