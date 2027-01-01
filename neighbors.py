"""Rank likely unstaged companions using only earlier path sets.

Scores express relative evidence, not the probability of an omission. A
shortlist is deliberately broader than an automatic recommendation; callers
should still calibrate a warning policy on their own historical controls.
"""

from collections import Counter, defaultdict
from functools import lru_cache
from itertools import combinations
from math import sqrt
import re

import conventions

_MAX_PATHS = 12
_CONTEXT_WINDOW = 256
_ROLE_DIRS = {"src", "source", "lib", "include", "main", "test", "tests",
              "spec", "specs", "doc", "docs", "documentation"}
_GENERIC = _ROLE_DIRS | {"readme", "index", "init", "common", "util", "utils",
                        "helper", "helpers", "build", "config", "test", "spec"}
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


@lru_cache(maxsize=16384)
def _features(path):
    parts = path.split("/")
    stem, _, ext = parts[-1].rpartition(".")
    stem = stem or parts[-1]
    words = frozenset(word for word in re.split(r"[^a-z0-9]+", _CAMEL.sub("_", stem).lower())
                      if word and word not in _GENERIC)
    namespace = tuple(part.lower() for part in parts[:-1] if part.lower() not in _ROLE_DIRS)
    dirs = {part.lower() for part in parts[:-1]}
    if (dirs & {"test", "tests", "spec", "specs"} or
            re.search(r"(^|[_-])(test|tests|spec|specs)([_-]|$)", stem.lower())):
        role = "test"
    elif ext.lower() in {"h", "hh", "hpp", "hxx", "pyi"}:
        role = "interface"
    elif dirs & {"doc", "docs", "documentation"} or ext.lower() in {"md", "rst", "adoc"}:
        role = "docs"
    else:
        role = "source"
    return words, namespace, role


def _path_affinity(a, b):
    left, left_ns, left_role = _features(a)
    right, right_ns, right_role = _features(b)
    if not left or not right or not (left & right):
        return 0.0
    overlap = len(left & right) / len(left | right)
    same_namespace = bool(left_ns and right_ns and left_ns[-1] == right_ns[-1])
    complementary = left_role != right_role
    # Similar names are corroboration only; never let directory names alone
    # turn unrelated edits into a companion.
    return overlap * (.55 + .25 * same_namespace + .20 * complementary)


def _recent(total, last):
    # A missing companion can follow an old design too. Recency breaks ties
    # without erasing long-lived associations.
    return .70 + .30 * 2 ** (-(total - last) / 150)


def _specificity(forward, prevalence):
    # A path changed in nearly every commit provides little information.
    # Measure how much more often it changes alongside this source.
    if prevalence >= 1:
        return 0.0
    return max(0.0, (forward - prevalence) / (1 - prevalence))


class Index:
    def __init__(self):
        self.total = 0
        self.freq = Counter()
        self.edges = defaultdict(dict)
        self.names = conventions.build_index([])
        self.events = []
        self.mentions = defaultdict(list)

    def learn(self, event):
        files = frozenset(event["files"])
        if not 1 <= len(files) <= _MAX_PATHS:
            return
        self.total += 1
        self.freq.update(files)
        self.names.update(files)
        self.events.append(files)
        for path in files:
            self.mentions[path].append(self.total - 1)
        if len(files) < 2:
            return
        # A two-file edit puts one unit of evidence on its only pair;
        # splitting this evidence prevents sweeping edits acting like many
        # independently observed two-file changes.
        weight = 1 / (len(files) - 1)
        for a, b in combinations(files, 2):
            count, focus, _ = self.edges[a].get(b, (0, 0.0, 0))
            edge = (count + 1, focus + weight, self.total)
            self.edges[a][b] = self.edges[b][a] = edge

    def _association(self, source, target, edge):
        count, focus, last = edge
        forward = count / self.freq[source]
        reverse = count / self.freq[target]
        prevalence = self.freq[target] / self.total
        excess = _specificity(forward, prevalence)
        association = .49 * forward + .33 * sqrt(forward * reverse) + .18 * excess
        # Sparse focused changes deserve a place in the shortlist but are
        # still weaker than several independent observations.
        reliability = .45 + .55 * count / (count + 2)
        focus_factor = .60 + .40 * sqrt(focus / count)
        historical = association * reliability * focus_factor * _recent(self.total, last)
        # Shared lexical or role features help separate plausible siblings
        # without requiring equal filenames or a given project layout.
        affinity = _path_affinity(source, target)
        score = historical + (1 - historical) * .10 * affinity
        return score, forward, forward / prevalence, focus / count

    def _contexts(self, visible, inventory):
        """One vote per earlier event, regardless of how many anchors it has."""
        if len(visible) < 2:
            return {}, 0.0
        overlaps = Counter()
        for source in sorted(visible):
            overlaps.update(self.mentions.get(source, ())[-_CONTEXT_WINDOW:])
        total = 0.0
        candidates = defaultdict(lambda: [0.0, 0, 0])
        for i, overlap in sorted(overlaps.items()):
            if overlap < 2:
                continue
            files = self.events[i]
            coverage = overlap / len(visible)
            precision = min(1.0, overlap / max(1, len(files) - 1))
            weight = coverage * sqrt(precision) * _recent(self.total, i + 1)
            total += weight
            for target in (files - visible) & inventory:
                rec = candidates[target]
                rec[0] += weight
                rec[1] += 1
                rec[2] = max(rec[2], overlap)
        return candidates, total

    def rank(self, staged, tracked=None, *, limit=10):
        visible = frozenset(staged)
        if not 1 <= len(visible) <= _MAX_PATHS:
            return []
        inventory = self.freq.keys() if tracked is None else set(tracked)
        naming = {}
        for match in conventions.rank([], visible, self.names if tracked is None else inventory,
                                      limit=None):
            # One strongest name relation for each candidate.
            naming.setdefault(match["path"], match)

        pairs = defaultdict(list)
        for source in sorted(visible):
            for target in self.edges.get(source, {}).keys() & inventory:
                if target not in visible:
                    edge = self.edges[source][target]
                    score, forward, lift, focus = self._association(source, target, edge)
                    pairs[target].append((score, source, edge[0], forward, lift, focus))

        contexts, total_context = self._contexts(visible, set(inventory))
        rows = []
        for target in set(pairs) | naming.keys():
            links = sorted(pairs.get(target, ()), key=lambda row: (-row[0], row[1]))
            name = naming.get(target)
            if links:
                score, source, count, forward, lift, focus = links[0]
                seen = self.freq[source]
                detail = f"{count}/{seen} source edits also changed this file"
                if len(links) > 1:
                    # Pair links may derive from the same commit, so the
                    # second source can add only a small corroborating nudge.
                    score += (1 - score) * .13 * links[1][0]
            else:
                source, score, count, seen, forward, lift, focus = (
                    name["source"], 0.0, 0, self.freq[name["source"]], 0.0, 0.0, 0.0)
                detail = "Name relation only"

            weight, contextual_count, coverage = contexts.get(target, (0.0, 0, 0))
            conditional = weight / total_context if total_context else 0.0
            context_focus = weight / contextual_count if contextual_count else 0.0
            prevalence = self.freq[target] / self.total if self.total else 0.0
            context_lift = conditional / prevalence if prevalence else 0.0
            if contextual_count:
                # A previous patch with several of today's paths is stronger
                # evidence than a bundle of isolated pair counts.
                contextual = conditional * (.55 + .45 * contextual_count / (contextual_count + 2))
                contextual *= .55 + .45 * coverage / len(visible)
                contextual *= (.50 + .50 * context_focus) * (1 - .25 * prevalence)
                score = max(score, contextual)
                noun = "change" if contextual_count == 1 else "changes"
                detail += f"; {contextual_count} earlier {noun} shared multiple staged paths"
            naming_score = name["score"] if name else 0.0
            if name:
                score += (1 - score) * .58 * naming_score
                detail += "; " + (name["detail"] if name["source"] == source
                                 else "name relation to another staged path")
            rows.append(dict(path=target, source=source, score=round(score, 6), detail=detail,
                             support=count, seen=seen, confidence=forward, lift=lift,
                             focus=focus, context_support=contextual_count,
                             context_confidence=conditional, context_focus=context_focus,
                             context_lift=context_lift, name_strength=naming_score))

        rows.sort(key=lambda row: (-row["score"], row["path"], row["source"]))
        for i, row in enumerate(rows):
            next_score = rows[1]["score"] if i == 0 and len(rows) > 1 else (
                rows[0]["score"] if i else 0.0)
            margin = row["score"] - next_score
            row["margin"] = round(margin, 6)
            # A broad rank is not a warning: insist on repeated evidence or a
            # highly specific name supported by a prior focused change, and
            # abstain on close competitors. Repository-level calibration still
            # belongs to the caller.
            repeated = (row["support"] >= 2 and row["confidence"] >= .60 and
                        row["lift"] >= 1.5 and row["focus"] >= .40)
            context = (row["context_support"] >= 2 and row["context_confidence"] >= .70
                       and row["context_focus"] >= .50 and row["context_lift"] >= 1.5)
            matched = (row["support"] >= 1 and row["name_strength"] >= .75 and
                       row["confidence"] >= .70 and row["lift"] >= 1.5 and
                       row["focus"] >= .50)
            row["high_confidence"] = (i == 0 and row["score"] >= .50 and margin >= .07
                                      and (repeated or context or matched))
        return rows[:limit]

    def recommend(self, staged, tracked=None):
        rows = self.rank(staged, tracked, limit=1)
        return rows[0] if rows and rows[0]["high_confidence"] else None

    def predict(self, staged):
        row = self.recommend(staged)
        return row["path"] if row else None


def rank(events, staged, tracked=None, *, limit=10):
    index = Index()
    for event in events:
        index.learn(event)
    return index.rank(staged, tracked, limit=limit)
