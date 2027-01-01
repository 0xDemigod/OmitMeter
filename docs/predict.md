# Recent co-edit patterns · experimental mode

Use a real local Git repository with a normal index.

```sh
python3 standalone/omitmeter.py /path/to/repo --content --list
python3 standalone/omitmeter.py /path/to/repo --content --list --predict
```

The second command can promote a manual suggestion to an automatic warning.
Add `--check` for exit 1 on a review or a commit-check warning,
0 otherwise, and 2 for a CLI or commit-check error.
Treat this as a prompt to inspect the staged change. A quiet result cannot
establish completeness. OmitMeter never stages the suggestion.

## What changes

The new switch implies `--list` and works with or without `--content`.
It keeps the existing set of suggested paths and any existing review.
When the ordinary check abstains it reranks up to three manual suggestions.
A promoted suggestion leaves its manual slot empty. No other path takes
that slot. Omitting `--predict` leaves the history ranking alone.

For each staged path consider its last 16 eligible edits within the
first-parent window (default 500 events). A prior edit contributes more
when it includes more of today's staged paths. Its vote halves every five
edits of that path. Divide the weight by the square root of the number of
companions outside today's staged set. An edit with no companion still
counts in the denominator. The denominator starts with one empty vote.
Take the strongest staged path for each companion to avoid counting the
same group several times. Priority is 75% recent pattern score and 25%
existing shortlist score. Neither score is a probability.

## When the switch can warn

A new automatic warning requires all of the following.

- The original history policy did not qualify and no content finding already
  triggered a review.
- The highest recent pattern score is at least 0.55, leads any runner-up
  by at least 0.10, and names the same path as the reranked first suggestion.
  A single co-edit cannot clear 0.55. Candidates outside the list may
  prevent a warning, but they cannot create one.
- Chronological replay of the raw pattern rule passes the historical checks.
  Replay uses the original warmup and hidden files, with at least 20 masks,
  at least 10 guesses, at least 60% correct among guesses, more hits than
  popularity on those same guesses, and at most 10% alerts on intact history.
  The original policy still compares popularity on all its trials.
  No current inventory is used to calibrate the new rule.

The replay gate measures the raw pattern rule before the live shortlist and
fallback restrictions. It is not an estimate of combined warning accuracy.
The 10% limit applies to this replay, not to future changes or the combined
history and content reviewer. Repeated release edits, changing conventions,
and shared configuration files can mislead the predictor.

In JSON, `verdict` and `candidate` describe the history/content result.
Check `verdict == "review"` before treating a candidate as an alert.
The separate `missing.warnings` may also fail `--check` when that verdict
is `abstain`; `missing.error` means the import check could not run.
`engine == "patterns"` marks a new warning. `pattern.metrics`,
`pattern.qualified` and `pattern.failed_checks` describe raw pattern replay.
Top-level `metrics`, `qualified`, `trials` and `failed_checks` still refer to
the original history check. `pattern.previous_engine` and
`pattern.previous_verdict` record the result before the experiment.
Manual rows reranked after abstention retain their original `score`, with
`pattern_score`, `pattern_source` and `priority` added separately.

Only `--limit`, `--json`, `--list`, `--content` and `--check` are intended
to accompany the switch. Worktree, untracked, demo, HTML, snapshot,
exploration and fixed-policy modes stay separate. Content limits and
refusals are unchanged. There is no automatic path-only fallback.
