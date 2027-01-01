# OmitMeter

[![Tests on main](https://github.com/0xDemigod/OmitMeter/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/0xDemigod/OmitMeter/actions/workflows/test.yml?query=branch%3Amain)

The import works on your machine. The file it needs isn't in the commit.

OmitMeter checks the Git index for missing Python, JavaScript and TypeScript
dependencies. It runs locally, leaves the index alone and doesn't execute
your project. Python 3.9+ and Git 2.35+. No runtime packages to install.

```sh
git clone https://github.com/0xDemigod/OmitMeter.git
cd OmitMeter
python3 standalone/omitmeter.py /path/to/your/repo --check
```

Say you staged `shop/cart.py` with `from .totals import subtotal`, but left
`shop/totals.py` untracked. Here's the part of the output that matters:

```text
COMMIT CHECK
  [untracked] 'shop/totals.py' needed by 'shop/cart.py' line 1: imports '.totals'
```

Stage the file and run the check again. The warning disappears.
[Reproduce it in a fresh repo](docs/try-it.md#new-module) · [Results and misses](RESULTS.md)

In a replay with one added file hidden per commit, the default check found
**28 of 32** files that appeared in imports. It found **0 of 55** that didn't.
These were simulated omissions, not 87.5% accuracy on arbitrary commits.

## The commit check

For a normal repository check, OmitMeter compares staged imports against
the files in the index and the ones on disk. It flags likely omissions.
This import check needs no history, so it works on first commits. The default
CLI also runs a separate historical review that can fail `--check`.

| Label | Meaning |
|---|---|
| `[untracked]` | The imported file is not in Git. |
| `[intent-to-add]` | You ran `git add -N`. The contents are not staged. |
| `[unstaged]` | The missing name, or the fix for a broken import, is in an unstaged edit. |
| `[broken]` | The commit deletes, renames or removes something that is still imported. |

These warnings make `--check` exit 1. Lines marked `note` never do. They
cover ignored files, symbolic links, imports guarded against import errors,
names that several files or an installed package could supply, letter-case
differences in committed files, relative imports that match nothing, and imports that were
already missing in the last commit. Imports under `TYPE_CHECKING` count as
normal imports: the program runs without them, but type checking fails.

It reads Python imports and JavaScript and TypeScript `import`, `export ... from`,
`import()` and `require()`. It follows index files, a `.js` specifier to a
`.ts` source, `paths` or `baseUrl` in `tsconfig.json`, `imports` in
`package.json`, and npm, Yarn or pnpm workspaces. Unchanged files
are read only when the commit removes something they might import.
Unsupported staged files such as `.vue`, unreadable source blobs and
unsupported callers of removed files can be listed as not checked. The
commit check skips source blobs over 1 MiB and omits the unchanged-caller
scan above 20,000 source files or 64 MiB of eligible blobs. Large Python
dependency declarations (over 262,144 characters) are skipped too. Skips
alone do not fail `--check`. An unmerged index makes `--check` exit 2; without
`--check`, inspect the `Not run` message.

It can't see:

- computed imports (`import_module(name)`, `require(path)`), templates,
  subprocess scripts, or directories added through `sys.path`
- files named only in configuration: entry points, `main` or `bin` in
  `package.json`, test setup files, bundler-only aliases
- a `tsconfig.json` edit that drops an alias still in use, or a new
  workspace package whose `package.json` is untracked too
- the other branches of conditional exports, once one branch is committed
- workspace globs with braces, such as `packages/{a,b}`
- a deleted local module now supplied by a package with an unrelated name,
  such as `PIL` from Pillow. This one is a false warning.
- changed signatures, methods or types. `--content` covers a few of these.

A quiet result is not proof that the commit is complete.

Untracked and ignored files are matched by path and never opened. Tracked
working files are opened only to compare them with their staged version.
Commit-check findings can include paths, line numbers, module names and
imported names; they do not print source snippets.

**A different failure: a renamed function and an unstaged caller.** Run this from the extracted folder with
Python 3.9+ and Git 2.35+:

```sh
python3 tools/demo.py
```

It creates and removes a tiny throwaway repo. It runs the working copy and
the staged copy of the demo, verifies that only the second breaks, checks
the warning and shows what happens after staging the missing file.

## Optional checks

[`--predict`](docs/predict.md) is experimental. It can reorder the
manual shortlist and turn a suggestion into a warning. It's off by default.

```sh
python3 standalone/omitmeter.py /path/to/your/repo --content --list
```

If it names a file, inspect it. Don't stage it blindly. The check is local
and does not run the project. `--content` reads Git objects, not your working files.
It does not stage, commit, push or install a hook. Reports can include file
paths and commit IDs. Treat them as private.

- Add `--json` for structured output or `--check` for exit status: 1 review
  or a commit check warning, 0 no warning, 2 error. No warning does **not** mean correct.
- The default run also includes a history-based review. The historical
  replay budget only applies to that predictor. A source finding can be shown
  even if history alone would stay quiet. Scores rank evidence, not probability.
- For partially staged files use `--worktree`. Add `--include-new` for
  untracked companions such as a matching test. This is separate from both
  the commit check and the historical review. Git can inspect tracked files to see what's changed.
  Import suggestions have `import_match: true` in JSON's `local_matches`.
  Suggestions never change the exit status. Commit check warnings, in JSON's
  `missing`, do.
  The check is static: a conditional import can be unreachable, a package
  can export a name itself, and a renamed script can look newly added.
  Files marked with `git add -N` are not ordinary untracked files.
- The commit check reads relevant indexed package initializers when it can
resolve and read them. For the suggestions
  from `--include-new`, if `from shop import rate` means a constant in `shop/__init__.py`, not
  the new `shop/rate.py`, use `--worktree --include-new --package-exports`.
  This lets OmitMeter read relevant package initializers from the index,
  even if they didn't change. It checks both import lists against those
  same indexed definitions. Only simple literals and plain function or
  class definitions count. Imports, conditional code, or deletion in an
  initializer leave the suggestion alone. Direct `import shop.rate` and
  independent filename matches still count. It skips nonregular, binary,
  non-UTF-8 or over-256-KiB initializers and falls back to the ordinary
  import check if more than 32 indexed initializers would be needed.
  [Run the package export demo](docs/package-exports.md). This mode
  cannot be combined with the historical `--predict` switch.
- To compare staged paths against your own recorded list, see
  [checkpoints](docs/checkpoints.md). This checks paths, not file contents.
- The [offline dashboard](docs/demo.html) illustrates the historical model
  on sample data. The staged-source check is a CLI feature, not part of that demo.

## Reading the result

- **Commit check** lists imports the commit is likely to break, based on
  the staged files, not history.
- **Check** names the file behind the historical or `--content` warning.
  Only this and the commit check can make `--check` exit 1.
- **Manual review only** shows up to three other files. Ask for `--list`
  to filter out weak history. A source edited alongside four other files
  gives each a quarter vote; one such commit won't put all four in your
  list. A focused pair gets a full vote. A file that changes just as
  often without the source doesn't qualify on that pair alone.
  A matching test name, a shared group of staged files or a surviving
  reference in `--content` mode can still get a file onto the list.
- **Explore**: use `--explore` instead of `--list` to see the top three
  without that filter. This is useful on new repos with little history.
  Neither flag changes the warning or exit code. For a focused JSON or
  HTML report, include `--list` explicitly. Plain JSON, plain HTML and
  `--worktree` keep their own review lists. Don't combine `--explore`
  with `--worktree`.
- **[already staged]** is a different problem. The file is in your commit
  but can still refer to the old name, for example in a quoted return type.
  Check the code rather than staging it again. These notes are advisory,
  appear under `content.staged_conflicts` in JSON and do not change the exit code.
  If a staged import is broken, the commit check reports that itself.

For a quiet pre-commit check, leave out `--list` and `--predict`. For an oversized staged
blob, content mode exits 2 instead of reporting a clean result. You can still
run `--list` without `--content` to omit the extra content analysis. The commit check still runs.

## What this checks

Direct and qualified Python imports after a renamed or removed definition, some changed
call signatures, and selected references to deleted files or stale metadata.
The limits below apply to history and `--content`, not the commit check.
The reviewer shows at most one automatic suggestion. It looks for a companion
**outside** the staged paths. It can also flag stale Python imports and forward references in
already staged files, but will not see fixes left in your working copy. Dynamic imports, runtime monkeypatching, custom source roots, complex aliases, optional
dependencies and same-name exports can mislead it. Files with unrelated
logic changes may give it nothing to go on. Keep your tests and type checker.

Content mode accepts 1–12 staged paths. It examines selected UTF-8 regular
files only, skips oversized candidate files, and rejects oversized eligible
staged blobs. Limits: 256 KiB per blob, 32 MiB total, 20,000 eligible paths.
Use a normal checkout, not a hook with an alternate index.

## History replay

[![Synthetic ledger history: 13 paired edits and two exceptions](docs/preview.png)](https://0xdemigod.github.io/OmitMeter/)

[Live demo](https://0xdemigod.github.io/OmitMeter/) · [Offline demo](docs/demo.html) · [Replay method](docs/validation.md)

The dashboard uses synthetic data. It illustrates how often the history
model gets a prediction right and how often it raises an unnecessary alert.
The import check runs in the CLI.

## Prior work

The [eROSE project at Saarland University](https://www.st.cs.uni-saarland.de/softevo/erose/) used mined associations to recommend related software changes. Zimmermann, Weißgerber, Diehl and Zeller, [*Mining Version Histories to Guide Software Changes*](https://www.st.cs.uni-saarland.de/edu/softmine2007/Papers/zimmermann05a.pdf), IEEE Transactions on Software Engineering, 2005, investigated how mining earlier changes can help prevent incomplete changes. OmitMeter applies that established idea at file level with local chronological replay, an alert budget and automatic abstention.

## Verify the build

```sh
python3 tools/pack.py
cmp dist/omitmeter.py standalone/omitmeter.py
python3 -B -m unittest discover -s tests -q
node tests/dashboard.cjs docs/demo.html
```

Node is only needed for the dashboard checks. The CLI uses the Python
standard library and Git. The source and single-file builds use the same
modules. MIT license.
