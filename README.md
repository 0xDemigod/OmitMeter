# OmitMeter

`shop/cart.py` imports `shop/totals.py`. Both files are on your laptop. Only one is in the commit.

OmitMeter checks the Python, JavaScript and TypeScript imports you staged. When it spots a missing file, it points to the line that needs it.

```text
[untracked] 'shop/totals.py' needed by 'shop/cart.py' line 1: imports '.totals'
```

## Try it

Right-click [omitmeter.py](https://raw.githubusercontent.com/0xDemigod/OmitMeter/main/standalone/omitmeter.py), choose **Save Link As…** and save it in Downloads. After `git add`, run this from your project:

```sh
python3 ~/Downloads/omitmeter.py --check
```

On Windows, use `py -3 "$HOME\Downloads\omitmeter.py" --check` in PowerShell. You need Python 3.9+ and Git 2.35+. No packages to install. It runs locally, leaves Git’s staging area alone and never runs your code.

In the example above, check the contents of `shop/totals.py` first. If it belongs in the commit:

```sh
git add shop/totals.py
python3 ~/Downloads/omitmeter.py --check
```

```text
Nothing missing found in 2 checked file(s).
```

[Reproduce this from a full checkout](docs/try-it.md#new-module) · [Read the source](standalone/omitmeter.py) · [Try it on your next commits](docs/pilot.md)

## Reading the result

| Exit | What happened |
| --- | --- |
| `0` | No warning. Look for skipped files and notes before committing. |
| `1` | An import looks broken or the history check flagged a file. |
| `2` | The check couldn’t finish. An unresolved merge is one example. |

The import check works on your first commit. The history check looks for files that usually change together, like a source file and its test. It stays quiet if it doesn’t have enough evidence.

[What each warning means](docs/cli.md#the-commit-check) · [Optional checks](docs/cli.md#optional-checks)

## What this checks

We hid one new file at a time in real commits. OmitMeter found **28 of 32** files referenced by imports and **0 of 55** without an import. A forgotten template or config file can slip through. Keep running your tests.

[Results and misses](RESULTS.md) · [Report a miss or false alarm](https://github.com/0xDemigod/OmitMeter/issues/new)

If you report a problem, use made-up paths and the smallest example you can. Reports can include filenames and commit IDs.

## History replay

[Try the dashboard](https://0xdemigod.github.io/OmitMeter/) to see which warnings would have helped on past commits. It uses sample data. The staged import check runs in the terminal.

<details>
<summary>Dashboard preview and prior work</summary>

[![Ledger history: 13 paired edits and two exceptions](docs/preview.png)](https://0xdemigod.github.io/OmitMeter/)

[Offline demo](docs/demo.html) · [Replay method](docs/validation.md)

The [eROSE project at Saarland University](https://www.st.cs.uni-saarland.de/softevo/erose/) used mined associations to recommend related software changes. Zimmermann, Weißgerber, Diehl and Zeller, [*Mining Version Histories to Guide Software Changes*](https://www.st.cs.uni-saarland.de/edu/softmine2007/Papers/zimmermann05a.pdf), IEEE Transactions on Software Engineering, 2005, investigated how mining earlier changes can help prevent incomplete changes. OmitMeter applies that established idea at file level with local chronological replay, an alert budget and automatic abstention.

</details>

## Contributing

[Run the tests and send a patch](CONTRIBUTING.md) · [Check the standalone build](docs/cli.md#verify-the-build) · [MIT license](LICENSE)

[![Tests on main](https://github.com/0xDemigod/OmitMeter/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/0xDemigod/OmitMeter/actions/workflows/test.yml?query=branch%3Amain)
