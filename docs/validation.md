# How to challenge a warning

Start with a fixed checkout and Git index. Run these commands from the project directory.
The synthetic demo is deliberately simple: eight modules repeatedly move with their tests,
but sometimes there is no test change. It is a regression fixture, **not** a field benchmark. The historical repository scores on this page precede 1.2.0rc7; they are not a new evaluation of this build.

    python3 omitmeter.py --demo --check
    python3 omitmeter.py --demo --check --budget 0.05
    python3 omitmeter.py --demo --json > /tmp/omitmeter-demo.json

The first command exits 1 (review). The second exits 0 (abstain). Nothing about the
history changed. Eight of 100 intact replays raised suggestions; the same signal fits
a 10% alert budget but not 5%. The withheld-file test recovers 84 of 89 paths,
versus 2 of 89 for the historical popularity baseline. The model abstains on 5
masked trials. These results describe the fixture alone.

## Reproduce the experiment

1. Read the selected first-parent window in oldest-first order. Deduplicate paths.
   Keep commits with 1–12 distinct paths. Learn the first 20 without scoring.
2. Before training on each remaining commit, score the full set of changed paths.
   Count a proposed extra path as an **intact alert**. This assumes the recorded
   change was complete for the purpose of estimating noise; some aren't.
3. For each commit with at least two files, hide one. Convert the first eight
   SHA-256 digest bytes of the displayed commit ID to a big-endian integer,
   modulo the number of sorted paths. Use it as the zero-based hidden index.
   This is a fixed sampling rule, not a feature. Give the same visible paths
   to the association model and the baseline. An abstention is not a hit.
4. Only now train on the complete commit. The tests verify that appending
   later commits cannot change earlier trials. No current tracked-file list
   is used to evaluate a past prediction.
5. Apply the historical warning policy to the entire observed window: at
   least 20 hidden-file trials and 10 predictions, more hits than the
   popularity baseline, at least 60% correct among predictions, and an
   intact alert rate at or below the selected budget. Then review the current
   index. Only the current recommendation filters out vanished
   targets using today's tracked paths. Ranked combines pair strength and name
   evidence; classic uses conditional frequency, shared count and lift. Auto
   selects ranked unless it fails the gates and classic passes them. Each
   report shows one engine's replay. Its slider holds the engine fixed.
   To compare raw events across windows without selecting an engine on
   later data, specify `--ranked` or `--classic` explicitly.

## Four public-repository sanity checks

These are fixed snapshots of four public Python projects, using the same
window of 500 first-parent commits, 20 eligible-commit warm-up and default 10%
alert budget for every project. No thresholds were changed. The clean
checkouts all return EMPTY (nothing staged); the last column is the historical
qualification gate, not a verdict on a current patch.

**Ranked** (use `--ranked`). These are replay suggestions before the final
gate. None of the four qualified for ranked warnings. In auto mode Requests
therefore uses classic, and the other three stay silent.

| Repository | Recovered / hidden | Popularity hits | Correct / guesses | Intact alerts | Gate |
|---|---:|---:|---:|---:|---|
| Flask | 46/276 | 40 | 46/128 | 140/438 | Fail |
| Click | 39/305 | 57 | 39/114 | 115/444 | Fail |
| HTTPX | 35/179 | 7 | 35/76 | 75/469 | Fail |
| Requests | 25/181 | 4 | 25/48 | 46/472 | Fail |

**Classic** (use `--classic`). Same revisions and budgets:

| Repository snapshot | Eligible / 500 | Recovered / hidden | Popularity hits | Correct / guesses | Intact alerts | Gate |
|---|---:|---:|---:|---:|---:|---|
| [pallets/flask @ 49943b5a9441](https://github.com/pallets/flask/commit/49943b5a94413a530761350f04e896f76e8d620e) | 458 | 50/276 | 40 | 50/93 (53.8%) | 84/438 (19.2%) | Fail |
| [pallets/click @ fb0a8e1a6283](https://github.com/pallets/click/commit/fb0a8e1a6283e5267478120a6cc0a01909fff3b0) | 464 | 57/305 | 57 | 57/118 (48.3%) | 103/444 (23.2%) | Fail |
| [encode/httpx @ e347fb5e93b9](https://github.com/encode/httpx/commit/e347fb5e93b91f7cf63a575f595f33db8d90fe20) | 489 | 22/179 | 7 | 22/37 (59.5%) | 32/469 (6.8%) | Fail |
| [psf/requests @ c184a0aa7339](https://github.com/psf/requests/commit/c184a0aa7339f34552864ca8adcd1b9b5191e9ea) | 492 | 20/181 | 4 | 20/26 (76.9%) | 16/472 (3.4%) | Pass |

Flask fails the precision and alert-budget gates. Click also ties the popularity
baseline; `CHANGES.rst` accounts for 33 of its 57 recovered paths and 72 of its
103 intact alerts. HTTPX beats the baseline and stays under budget, but misses
the 60% correct-per-guess gate narrowly. Requests passes, yet 15 of its 20
correct recoveries are changelog or CI paths (8 `HISTORY.md`, 6
`.github/workflows/run-tests.yml`, 1 `.github/workflows/codeql-analysis.yml`).
Repeated process-related edits can dominate the measured signal.

To reproduce, fetch the exact full commit ID from a snapshot link above,
rather than whichever revision happens to be the default branch today.
For example, from the OmitMeter folder:

    snapshot=$(mktemp -d)
    git -C "$snapshot" init -q
    git -C "$snapshot" fetch --no-tags --depth 600 https://github.com/pallets/flask.git 49943b5a94413a530761350f04e896f76e8d620e
    git -C "$snapshot" checkout -q --detach FETCH_HEAD
    git -C "$snapshot" rev-list --first-parent --count HEAD
    python3 omitmeter.py "$snapshot" --ranked --limit 500 --json > flask-ranked.json
    python3 omitmeter.py "$snapshot" --classic --limit 500 --json > flask-classic.json

Repeat with each repository URL and pinned commit ID. Verify at least 501
first-parent commits are available so the 500-commit experiment does not
include a synthetic shallow boundary. The checker reads only Git metadata;
the cloned projects need not be built, installed, or executed.

All four results are shown, including failures. This small, nonrepresentative
sample tests deliberately withheld paths and historical alert behavior.
No maintainer confirmed actual omissions or complete patches, so these numbers
do not establish real-world omission recall, a verified false-positive rate,
or general accuracy.

## Add evidence from people

Choose a history window and policy **before** reading the evaluation outcomes.
Collect reviewed patch IDs, including clean patches, not just bug fixes. Use the
exact IDs from the JSON trials. Each label refers to the original commit, not
a later correction. A file that was already included is not an omission.

    [{"id":"3406893cec","missing":["tests/test_ledger.py"]},
     {"id":"c59752f7a6","missing":[]}]

Save this illustrative pair as labels.json and run:

    python3 omitmeter.py --demo --ranked --cases labels.json --json

These two *invented* labels exercise one confirmed omission and one false
alert. For real evaluation drop --demo and pass a local repository path.
An empty list means a human confirmed completeness; unknowns must be omitted.
An omission is a hit only when the one suggested path is in the list. Labels
never change the training data or gate. The audit evaluates **raw suggestions**,
not the aggregate policy, which did not exist at those historical instants.

## What this cannot establish

Repeated sampling from a small team is correlated. The baseline can guess more
often than the model; this comparison measures top-one recovery, not equal-cost
precision. Vocabulary moves with renames, generated files can dominate and a
file can be associated without being necessary. For an independent check, freeze
the thresholds, run in advisory mode and record maintainer judgments on future
patches. Do not select thresholds after looking at those judgments. Do not
block merges on an unvalidated warning.
