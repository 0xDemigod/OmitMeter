# How to challenge a warning

Start with a fixed checkout and Git index. Run these commands from the project directory.
The synthetic demo is deliberately simple: eight modules repeatedly move with their tests,
but sometimes there is no test change. It is a regression fixture, **not** a field benchmark.

    python3 omitmeter.py --demo --check
    python3 omitmeter.py --demo --check --budget 0.05
    python3 omitmeter.py --demo --json > /tmp/omitmeter-demo.json

The first command exits 1 (review). The second exits 0 (abstain). Nothing about the
history changed. Six of 100 intact replays raised suggestions; the same signal fits
a 10% alert budget but not 5%. The withheld-file test recovers 71 of 89 paths,
versus 2 of 89 for the historical popularity baseline. The model abstains on 18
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
5. Apply the policy in the README to the entire observed window, then review
   the current index. Only the current recommendation filters out vanished
   targets using today's tracked paths. Rank by descending conditional
   frequency, shared count and lift, then lexical target and source.

## Add evidence from people

Choose a history window and policy **before** reading the evaluation outcomes.
Collect reviewed patch IDs, including clean patches, not just bug fixes. Use the
exact IDs from the JSON trials. Each label refers to the original commit, not
a later correction. A file that was already included is not an omission.

    [{"id":"3406893cec","missing":["tests/test_ledger.py"]},
     {"id":"c59752f7a6","missing":[]}]

Save this illustrative pair as labels.json and run:

    python3 omitmeter.py --demo --cases labels.json --json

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
