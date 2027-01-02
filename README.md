# OmitMeter

You staged `shop/cart.py` but forgot `shop/totals.py`. The import works locally. A fresh checkout is missing the file.

Run OmitMeter before you commit. It checks staged Python, JavaScript and TypeScript code, HTML and template references, and selected project metadata for missing files and names. It points to the reference that needs them.

```text
[untracked] 'shop/totals.py' needed by 'shop/cart.py' line 1: imports '.totals'
```

## Try it

Right-click [omitmeter.py (pinned RC8 source snapshot)](https://raw.githubusercontent.com/0xDemigod/OmitMeter/ac2ab1846c5b38250958e7765c1d617a06560e81/standalone/omitmeter.py), choose **Save Link As…** and save it in Downloads, outside your project. [Verify its checksum](docs/pilot.md#download-once) before running it. For published builds, see [Releases](https://github.com/0xDemigod/OmitMeter/releases) instead. After your usual `git add`, run this from your project in a normal terminal, not from a hook or with an alternate Git index (`GIT_INDEX_FILE`). Use your actual saved path if different. Check `python3 --version` and `git --version` first:

```sh
python3 ~/Downloads/omitmeter.py --check
```

On Windows (PowerShell), check `python --version` and `git.exe --version`. Use `python "$HOME\Downloads\omitmeter.py" --check` for both OmitMeter checks, or replace `python` with `py -3` if `py -3 --version` reports Python 3.9 or later. Continue only with Python 3.9+ and Git 2.35+ on your PATH. No packages to install. It runs locally, leaves Git’s staging area alone and never runs your code.

If `shop/totals.py` belongs in the commit, stage it:

```sh
git add shop/totals.py
```

Run the same check again:

```text
Nothing missing found in 2 checked file(s).
```

[Illustrated walkthrough](https://0xdemigod.github.io/OmitMeter/) · [Reproduce the example (macOS, Linux or Git Bash)](docs/try-it.md#new-module) · [Read the pinned source](https://github.com/0xDemigod/OmitMeter/blob/ac2ab1846c5b38250958e7765c1d617a06560e81/standalone/omitmeter.py) · [Try it on your next commits](docs/pilot.md)

## Reading the result

| Exit | What happened |
| --- | --- |
| `0` | No warning. Read `Not checked:` lines and `note` entries before committing. |
| `1` | The staged check found a likely omission or the history check flagged a file. |
| `2` | The check couldn’t finish. An unresolved merge is one example. |

The staged check works on your first commit. `OMITMETER · EMPTY` means nothing is staged, not that the whole repository was checked. The history check looks for files that usually change together, like a source file and its test. It abstains if it doesn’t have enough evidence. History abstention and the optional `--worktree` suggestions do not fail `--check`.

[What each warning means](docs/cli.md#the-commit-check) · [Optional checks](docs/cli.md#optional-checks)

## What this checks

In an earlier replay of real commits with one new file hidden at a time, OmitMeter caught **28 of 32** missing files named by imports. It missed **all 55** that no import named. These results predate 1.2.0rc7; they are not a benchmark of this build. You still need tests, especially for dynamic or generated files.

[Results and misses](RESULTS.md) · [Report a miss or false alarm](https://github.com/0xDemigod/OmitMeter/issues/new)

If you report a problem, use made-up paths and the smallest example you can. Reports can include filenames and commit IDs.

## History replay

[Try the dashboard](https://0xdemigod.github.io/OmitMeter/demo.html) to see which warnings would have helped on past commits. It uses sample data. The staged-source check runs in the terminal.

<details>
<summary>Dashboard preview and prior work</summary>

[![Ledger history: 13 paired edits and two exceptions](docs/preview.png)](https://0xdemigod.github.io/OmitMeter/demo.html)

[Offline demo](docs/demo.html) · [Replay method](docs/validation.md)

The [eROSE project at Saarland University](https://www.st.cs.uni-saarland.de/softevo/erose/) used mined associations to recommend related software changes. Zimmermann, Weißgerber, Diehl and Zeller, [*Mining Version Histories to Guide Software Changes*](https://www.st.cs.uni-saarland.de/edu/softmine2007/Papers/zimmermann05a.pdf), IEEE Transactions on Software Engineering, 2005, investigated how mining earlier changes can help prevent incomplete changes. OmitMeter applies that established idea at file level with local chronological replay, an alert budget and automatic abstention.

</details>

## Contributing

[Run the tests and send a patch](CONTRIBUTING.md) · [Check the standalone build](docs/cli.md#verify-the-build) · [MIT license](LICENSE)

[![Tests on main](https://github.com/0xDemigod/OmitMeter/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/0xDemigod/OmitMeter/actions/workflows/test.yml?query=branch%3Amain)
