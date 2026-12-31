"""Rank likely companions from the path sets of earlier commits only."""

from collections import Counter, defaultdict
from itertools import combinations
from math import sqrt


class Index:
    """Add commits in chronological order. Rank before learning a replay case."""

    def __init__(self):
        self.total = 0
        self.freq = Counter()
        self.edges = defaultdict(dict)
        self.repeated = defaultdict(set)

    def learn(self, event):
        files = set(event["files"])
        if not files:
            return
        self.total += 1
        self.freq.update(files)
        # A two-file edit is better evidence than a pair in a sweeping change.
        weight = sqrt(2 / len(files))
        for source, target in combinations(files, 2):
            neighbors = self.edges[source]
            count, focus, _ = neighbors.get(target, (0, 0, 0))
            if count == 1:
                self.repeated[source].add(target)
                self.repeated[target].add(source)
            edge = (count + 1, focus + weight, self.total)
            neighbors[target] = self.edges[target][source] = edge

    def _score(self, source, target, edge):
        count, focus, last = edge
        # How often does source predict target? In the reverse direction, a
        # low rate suggests target is a hub shared by many unrelated changes.
        forward = count / self.freq[source]
        reverse = count / self.freq[target]
        association = sqrt(forward) * reverse ** (1 / 3)
        # Penalize targets seen in many other commits. Smooth over the first
        # twenty events so small repositories don't look full of hubs.
        specificity = 1 - (self.freq[target] - count) / (self.total + 20)
        # A single focused edit contributes at most 1/2, two 3/4, three 7/8.
        # Older pairs fade gradually: a gap of 500 edits costs about 16%.
        evidence = (1 - .5 ** count) * focus / count
        freshness = 2 ** (-(self.total - last) / 2000)
        return association * evidence * freshness * specificity

    def rank(self, staged, tracked, *, limit=10):
        """Return distinct tracked companions. Use limit=None for all scores."""
        anchors = set(staged)
        candidates = defaultdict(list)
        for source in anchors:
            neighbors = self.edges.get(source, {})
            for target in neighbors.keys() & tracked:
                edge = neighbors[target]
                if target in anchors:
                    continue
                score = self._score(source, target, edge)
                candidates[target].append((score, source, edge[0]))

        ranked = []
        for target, matches in candidates.items():
            matches.sort(key=lambda m: (-m[0], m[1]))
            score, source, count = matches[0]
            detail = f"{count}/{self.freq[source]} edits also changed this file"
            if len(matches) > 1:
                # A second anchor can corroborate an association, but anchors
                # often come from one commit. Never count them as independent.
                score += (1 - score) * matches[1][0] / 2
                detail += f"; linked to {len(matches)} staged files"
            ranked.append(dict(path=target, source=source, score=round(score, 6),
                               detail=detail))
        return sorted(ranked, key=lambda row: (-row["score"], row["path"]))[:limit]


def rank(events, staged, tracked, *, limit=10):
    """One-shot version of Index.rank for a chronological history."""
    index = Index()
    for event in events:
        index.learn(event)
    return index.rank(staged, tracked, limit=limit)
