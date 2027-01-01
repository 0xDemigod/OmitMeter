# When the package already has the name

Run this example with Python 3.9+ and Git 2.35+ from an OmitMeter folder
whose single-file CLI supports `--package-exports`:

```sh
python3 tools/demo_exports.py standalone/omitmeter.py
```

The example creates a temporary repository with three files:

- `shop/__init__.py` defines `rate = 3`.
- `shop/cart.py` is staged with `from shop import rate`.
- `shop/rate.py` is a new, untracked module defining `units = 7`.

Python can import the constant from the package without the new module. The
demo runs both the working checkout and a separate copy of the proposed
commit to prove it. The optional `--worktree --include-new` check suggests
the untracked path; adding `--package-exports` suppresses that suggestion.
The default commit check reads the initializer and stays quiet in both cases.

```sh
python3 standalone/omitmeter.py /path/to/repo --worktree --include-new --package-exports --check
```

Next, the demo commits the first edit and stages a change to
`from shop.rate import units` instead. Now the untracked file really is
needed. The working checkout succeeds, but the staged-only copy fails
with `ModuleNotFoundError`. The commit check names the missing path, the
importer and the line, and `--check` exits 1.

Finally, it stages the module, confirms that the staged-only copy works,
and verifies that the warning disappears. OmitMeter must return exit code 1
for the actual omission and 0 everywhere else. It checks exact findings in JSON,
their agreement with text output, unchanged index bytes, and the CLI's
SHA-256 before and after the demonstration.

The demo exercises only the tiny modules it creates. It does not open,
execute or stage code in any of your repositories. It removes its
temporary files when it exits. This is a reproduction of one particular
problem, not a measure of how reliably the tool finds omissions in general.
