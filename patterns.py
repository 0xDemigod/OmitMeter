"""Experimental ordering and fallback warnings from recent co-edit groups."""
from collections import defaultdict, deque
from math import sqrt

_WINDOW = 16


class Index:
    """Keep the last few eligible changes per path, in first-parent order."""

    def __init__(self):
        self.history = defaultdict(lambda: deque(maxlen=_WINDOW))

    def learn(self, paths):
        group = frozenset(paths)
        for path in group:
            self.history[path].append(group)

    def rank(self, visible):
        """Give each past patch one vote per anchor. Never add correlated votes."""
        staged = frozenset(visible)
        best = {}
        for source in sorted(staged):
            votes = defaultdict(float)
            # One empty observation prevents a single match from warning.
            total = 1.0
            for age, group in enumerate(reversed(self.history.get(source, ()))):
                coverage = len(group & staged) / len(staged)
                weight = 2 ** (-age / 5) * coverage ** 2
                # An intact match is evidence against any missing companion.
                total += weight
                rest = group - staged
                if rest:
                    share = weight / sqrt(len(rest))
                    for path in rest:
                        votes[path] += share
            for path, value in votes.items():
                score = value / total
                if path not in best or score > best[path][0]:
                    best[path] = score, source
        return sorted(((score, path, src) for path, (score, src) in best.items()),
                      key=lambda item: (-item[0], item[1]))

    @staticmethod
    def winner(rows):
        if not rows or rows[0][0] < .55:
            return None
        if len(rows) > 1 and rows[0][0] - rows[1][0] < .10:
            return None
        return rows[0][1]


def replay(groups, trials):
    """Replay the same masks as RC5, without seeing current inventory or labels."""
    index = Index()
    metrics = dict(trials=0, controls=0, attempts=0, hits=0, alarms=0, baseline_hits=0)
    # RC5 supplies one trial per eligible event after warmup, in order.
    warmup = len(groups) - len(trials)
    for pos, (commit, files) in enumerate(groups):
        if pos >= warmup:
            trial = trials[pos - warmup]
            if trial["id"] != commit:
                raise ValueError("Inconsistent pattern history.")
            metrics["controls"] += 1
            metrics["alarms"] += index.winner(index.rank(files)) is not None
            hidden = trial["hidden"]
            if hidden is not None:
                metrics["trials"] += 1
                guess = index.winner(index.rank(files - {hidden}))
                if guess is not None:
                    metrics["attempts"] += 1
                    metrics["hits"] += guess == hidden
                    # Compare selective guesses against popularity on the same attempts.
                    metrics["baseline_hits"] += trial["baseline"] == hidden
        index.learn(files)
    return index, metrics


def apply(report, groups, policy):
    """Reorder the existing manual list only. A warning consumes a list slot."""
    index, metrics = replay(groups, report["trials"])
    failures = policy(metrics, report["budget"])
    report["pattern"] = dict(metrics=metrics, failed_checks=failures,
                             qualified=not failures, previous_engine=report["engine"],
                             previous_verdict=report["verdict"],
                             scope="raw pattern winners before live shortlist and fallback checks")
    rows = report["review_list"]
    if not rows or report["verdict"] != "abstain":
        return
    ranked = index.rank(report["staged"])
    scores = {path: (score, source) for score, path, source in ranked}
    for row in rows:
        score, source = scores.get(row["path"], (0., None))
        row["pattern_score"] = round(score, 6)
        row["pattern_source"] = source
        row["priority"] = round((row["score"] + 3 * score) / 4, 6)
    # Preserve ties and any existing review. Strong content alerts stay first.
    rows.sort(key=lambda r: -r["priority"])
    if (failures or report["qualified"]
            or index.winner(ranked) != rows[0]["path"]):
        return
    row = rows.pop(0)
    path, source = row["path"], row["pattern_source"]
    recent = index.history[source]
    support = sum(path in group for group in recent)
    reason = (f"Recent pattern: {support}/{len(recent)} edits to the staged path "
              "also changed this file.")
    # The strongest recent anchor need not be the source of the original match.
    candidate = dict(path=path, source=source, score=row["pattern_score"],
                     support=support, seen=len(recent), detail=reason)
    report.update(engine="patterns", verdict="review", candidate=candidate, reason=reason)
