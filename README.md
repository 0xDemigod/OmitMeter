# OmitMeter

[![Tests on main](https://github.com/0xDemigod/OmitMeter/actions/workflows/test.yml/badge.svg?branch=main)](https://github.com/0xDemigod/OmitMeter/actions/workflows/test.yml?query=branch%3Amain)

A local Git check for files that usually ship together.

```console
$ python3 omitmeter.py --demo
OMITMETER / SYNTHETIC DEMO · REVIEW
Check 'tests/test_ledger.py' alongside 'src/ledger.py'
Co-edits: 13/15 (86.7%), lift 8.00x
```

[![Synthetic ledger history: 13 paired edits and two exceptions](docs/preview.png)](https://0xdemigod.github.io/OmitMeter/)

The two gaps matter. In commits `3406893` and `88f3dac`, the ledger changed without its test. This might be the third time. OmitMeter shows the history and leaves the index alone.

[Live demo](https://0xdemigod.github.io/OmitMeter/) · [Offline demo](https://raw.githubusercontent.com/0xDemigod/OmitMeter/main/docs/demo.html) · [Replay data](docs/validation.md#four-public-repository-sanity-checks) · [MIT](LICENSE)

## Run it

Python 3.9+, Git 2.35+. No runtime dependencies beyond those two.

```sh
git clone https://github.com/0xDemigod/OmitMeter.git
cd OmitMeter
python3 omitmeter.py --demo
```

For the interactive version, open `docs/demo.html` in your browser. If you skipped the clone, right-click **Offline demo** above and save it as `demo.html`. Click a gap in **Review** to see the commit. **Replay** shows each guess. **Policy** lets you change the alert budget without rewriting the verdict.

## Field notes

OmitMeter replayed 500 commits each from four Python projects, hiding one file per eligible multi-file trial. Only Requests cleared the default thresholds. Out of 181 trials, OmitMeter made 26 guesses and got 20 right. Fifteen hits were the changelog or a CI config.

Click shows the downside. The tool suggested `CHANGES.rst` on 72 commits where nothing had been hidden. That much noise shuts off warnings for the whole repo.

[All four snapshots and reproduction commands](docs/validation.md#four-public-repository-sanity-checks). These are deliberate omissions, not reported bugs.

## Check a staged diff

Stage the changes you intend to commit, then run from the OmitMeter folder:

```sh
python3 omitmeter.py /path/to/your/repo
python3 omitmeter.py /path/to/your/repo --html report.html
```

OmitMeter reviews changes already staged in Git. It suggests at most one unstaged, tracked path:

- **REVIEW:** inspect the candidate and supporting history.
- **ABSTAIN:** insufficient evidence, oversized patch or failed historical gate. This does not certify completeness.
- **EMPTY:** no staged files.

The tool reads path history and commit IDs, not source contents. It does not modify the index, commits or source files, and needs no network or third-party runtime packages. HTML and JSON reports contain private paths and commit IDs; review before sharing.

### CLI options

| Option | Meaning |
|---|---|
| `--demo` | Use built-in synthetic history |
| `--limit 1000` | First-parent window, 1–5,000 commits (default 500) |
| `--budget 0.05` | Maximum intact-control alert rate, 0–1 (default 0.10) |
| `--html report.html` | Generate a self-contained offline report; never overwrite |
| `--json` | Emit structured results and replay events |
| `--check` | Exit 1 for REVIEW, 0 otherwise; errors exit 2 |

Default advisory mode exits 0 for REVIEW, ABSTAIN or EMPTY; errors exit 2. Use advisory mode first, before enabling `--check` to block anything.

Install locally with `python3 -m pip install .` to use the `omitmeter` command, or run `python3 tools/pack.py` for the portable standalone script `dist/omitmeter.py`.

## When OmitMeter stays quiet

Walk the first-parent history of `HEAD` from oldest to newest. Exclude commits with zero or more than 12 changed paths. After 20 eligible warm-up commits, each subsequent eligible commit is evaluated **before** learning from it:

1. **Hidden-file trial:** from a multi-file commit, hide one deterministically selected path. Try to recover it. The baseline guesses the most frequently changed earlier path not already visible.
2. **Intact control:** present the actual committed path set. Count any extra suggestion as an alert.

Both experiments are scored on the same chronological history. A candidate may produce a staged warning only if all historical gates pass:

| Historical gate | Required |
|---|---:|
| Hidden-file trials | ≥ 20 |
| Hidden-file guesses | ≥ 10 |
| Correct hidden-file guesses | More than frequency baseline |
| Correct / all hidden-file guesses | ≥ 60% |
| Intact alerts / intact controls | ≤ alert budget |

Each candidate must also meet support ≥ 4, confidence ≥ 65%, and lift ≥ 1.2. For staged path A and potential companion B:

- **Support:** number of eligible commits changing both A and B.
- **Confidence:** support / commits changing A.
- **Lift:** confidence / fraction of eligible commits changing B.

Evidence includes up to five supporting commits and three counterexamples. These statistics describe association, not the probability that a file is missing.

### Reproduce the synthetic demo

On the built-in fixture, OmitMeter recovers **71/89 hidden paths**, compared with **2/89** for the frequency baseline. There are **6/100 intact alerts**. This is a regression fixture, not a real-world benchmark.

```sh
python3 omitmeter.py --demo --check                 # REVIEW, exit 1
python3 omitmeter.py --demo --budget 0.05 --check   # ABSTAIN, exit 0
```

Same history, different alert budget. The second run abstains because 6% exceeds 5%.

## What the numbers miss

Hidden paths are artificial omissions. Intact historical commits are not known to be complete, so their alert rate is **not a verified false-positive rate**. The qualification policy is evaluated on available history, not an independent future test set. Passing does not establish defect prevention or real-world omission recall. Renames, broad edits and changing team conventions can obscure relationships.

Only current recommendations are restricted to currently tracked targets. Historical replay never filters using today's file list.

If maintainers have confirmed real omissions, record the original commit's exact ID from the replay and its missing paths in `labels.json`:

```json
[{"id":"3406893cec","missing":["tests/test_ledger.py"]},
 {"id":"c59752f7a6","missing":[]}]
```

The example IDs and labels are from the synthetic demo. An empty list means a human confirmed that the commit was complete; leave unknowns unlabeled.

```sh
python3 omitmeter.py --demo --cases labels.json --json
# For real labels, remove --demo and pass your repository path.
```

This checks raw historical suggestions against independent labels without training or tuning on them. See [validation and reproducibility](docs/validation.md).

## Prior work

The [eROSE project at Saarland University](https://www.st.cs.uni-saarland.de/softevo/erose/) used mined associations to recommend related software changes. Zimmermann, Weißgerber, Diehl and Zeller, [*Mining Version Histories to Guide Software Changes*](https://www.st.cs.uni-saarland.de/edu/softmine2007/Papers/zimmermann05a.pdf), IEEE Transactions on Software Engineering, 2005, investigated how mining earlier changes can help prevent incomplete changes. OmitMeter applies that established idea at file level with local chronological replay, an alert budget and automatic abstention.

## Tests

```sh
python3 -m unittest discover -s tests -v
node tests/dashboard.cjs docs/demo.html
```

Python integration tests create disposable repositories; the Node 18+ dashboard test uses a DOM stand-in, not a browser.

## Feedback

If a warning was useless, [open an issue](https://github.com/0xDemigod/OmitMeter/issues) with the history window, alert budget and anonymized counts. A tiny fake repo that reproduces the problem beats a screenshot of private code. Leave out private reports, paths and commit IDs.

[MIT License](LICENSE)
