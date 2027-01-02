#!/usr/bin/env python3
"""OmitMeter: a local Git change reviewer with a historical warning budget."""
import argparse
import codecs
from collections import Counter, defaultdict
from itertools import permutations
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from gitio import read_repo, tracked_paths, unstaged_paths, untracked_paths
import conventions
import contextio
import terms
import evidence
import intent
import pairs
import neighbors
import patterns
# commitcheck uses the next ones. tools/pack.py needs them listed here.
import needs
import pyimports
import jsimports
import pyrefs
import pymembers
import jsrefs
import jsmembers
import manifests
import supply
import pages
import references
import commitcheck

ASSETS = None
MAX_PATHS = 12
WARMUP = 20


class History:
    """Online association counts. The current commit is learned only after scoring."""
    def __init__(self):
        self.total = 0
        self.freq = Counter()
        self.leaders = []
        self.pairs = defaultdict(Counter)
        self.usual = defaultdict(set)
        self.receipts = defaultdict(list)

    def learn(self, commit, paths):
        self.total += 1
        self.freq.update(paths)
        # Only the updated paths can move up. A masked patch hides at most
        # 11 names from the baseline, so a 12-entry leaderboard is sufficient.
        self.leaders = sorted(set(self.leaders).union(paths),
                              key=lambda path: (-self.freq[path], path))[:MAX_PATHS]
        for path in paths:
            self.receipts[path].append((commit, paths))
        for source, target in permutations(paths, 2):
            self.pairs[source][target] += 1
            if self.pairs[source][target] >= 4:
                self.usual[source].add(target)
        # A pair can gain confidence only when both paths change. Prune
        # declining pairs here, then reconsider them on their next co-edit.
        for source in paths:
            self.usual[source] = {
                path for path in self.usual[source]
                if self.pairs[source][path] / self.freq[source] >= .65
            }

    def recommend(self, visible, receipts=False, tracked=None):
        if not visible or len(visible) > MAX_PATHS:
            return None
        best = candidate = None
        for source in sorted(visible):
            for target in self.usual.get(source, ()):
                if target in visible or (tracked is not None and target not in tracked):
                    continue
                support = self.pairs[source][target]
                seen = self.freq[source]
                confidence = support / seen
                lift = (support * self.total) / (seen * self.freq[target])
                if lift < 1.2:
                    continue
                key = (-confidence, -support, -lift, target, source)
                if best is None or key < best:
                    best = key
                    candidate = dict(path=target, source=source, support=support,
                                     seen=seen, confidence=confidence, lift=lift)
        if candidate and receipts:
            rows = self.receipts[candidate['source']][::-1]
            candidate["timeline"] = [
                {"id": sha, "together": candidate["path"] in files}
                for sha, files in reversed(rows[:15])
            ]
            candidate["evidence"] = [sha for sha, files in rows if candidate["path"] in files][:5]
            candidate["counterexamples"] = [sha for sha, files in rows if candidate["path"] not in files][:3]
        return candidate

    def predict(self, visible):
        proposal = self.recommend(visible)
        return proposal["path"] if proposal else None

    def popular(self, visible):
        return next((path for path in self.leaders if path not in visible), None)


def _strong_local(row):
    # A busy project's nearby files are often edited for unrelated reasons.
    # Do not put weak historical associations in the main staging panel.
    return row["unstaged"] and (row.get("name_match") or row["score"] >= .50)


def _review_order(row):
    return not row["unstaged"], -row["score"], row["path"], row["source"]


class Companions:
    """Combine two sources of evidence. A name match alone never blocks a commit."""

    def __init__(self):
        self.pairs = pairs.Index()
        self.names = conventions.build_index([])

    def learn(self, event):
        self.pairs.learn(event)
        self.names.update(event["files"])

    def rank(self, staged, tracked=None, dirty=None, *, automatic=False):
        if not 1 <= len(staged) <= MAX_PATHS:
            return []
        inventory = self.pairs.freq if tracked is None else tracked
        names = self.names if tracked is None else tracked
        by_path = {}
        for match in conventions.rank([], staged, names, limit=None):
            by_path.setdefault(match["path"], match)
        ranked = []
        if automatic:
            # One-off neighbors of busy files can dominate the replay cost.
            # Only a name match or a repeated edge can pass the support rule.
            possible = set(by_path)
            for source in staged:
                possible.update(self.pairs.repeated.get(source, ()))
            inventory = {path for path in possible if path in inventory}
        for pair in self.pairs.rank(staged, inventory, limit=None):
            target = pair["path"]
            match = by_path.pop(target, None)
            score = pair["score"]
            if match:
                # The two signals are correlated. Never interpret rank as odds.
                score += .6 * match["score"] * (1 - score)
                if pair["source"] == match["source"]:
                    pair["detail"] += "; " + match["detail"]
                else:
                    pair["detail"] += "; name matches another staged path"
            support = self.pairs.edges[pair["source"]][target][0]
            if automatic and (score < .50 or (support < 2 and not match)):
                continue
            # A single scaffolding commit doesn't make unrelated local edits
            # companions. Require a second observation or independent names.
            local_change = dirty is not None and target in dirty
            if dirty is not None and not match and support < 2:
                # A single *two-file* change still carries evidence if both
                # files are currently being edited. Ignore wider scaffolds.
                if not local_change or self.pairs.edges[pair["source"]][target][1] < 1:
                    continue
            if local_change:
                pair["name_match"] = bool(match)
            pair["score"] = round(score, 6)
            if automatic or score >= .30 or local_change:
                ranked.append(pair)
        if not automatic:
            for match in by_path.values():
                if dirty and match["path"] in dirty:
                    match["name_match"] = True
                ranked.append(match)
        for row in ranked:
            row["unstaged"] = dirty is not None and row["path"] in dirty
        ranked.sort(key=_review_order)
        return ranked[:1] if automatic else ranked

    def predict(self, visible):
        rows = self.rank(visible, automatic=True)
        return rows[0]["path"] if rows else None

    def candidate(self, model, staged, tracked):
        rows = self.rank(staged, tracked, automatic=True)
        if not rows:
            return None
        row = rows[0]
        source, target = row["source"], row["path"]
        history = model.receipts[source][::-1]
        support = model.pairs[source][target]
        confidence = support / model.freq[source]
        row.pop("unstaged")
        return dict(**row, support=support, seen=model.freq[source], confidence=confidence,
                    lift=confidence * model.total / model.freq[target],
                    timeline=[dict(id=sha, together=target in files)
                              for sha, files in reversed(history[:15])],
                    evidence=[sha for sha, files in history if target in files][:5],
                    counterexamples=[sha for sha, files in history if target not in files][:3])


def policy(metrics, budget):
    m = metrics
    failures = []
    if m["trials"] < 20:
        failures.append("fewer than 20 hidden-file trials")
    if m["attempts"] < 10:
        failures.append("fewer than 10 predictions")
    if m["hits"] <= m["baseline_hits"]:
        failures.append("did not beat the popularity baseline")
    if m["attempts"] and m["hits"] / m["attempts"] < .60:
        failures.append("under 60% correct among predictions")
    if m["controls"] and m["alarms"] / m["controls"] > budget:
        failures.append("intact alert rate above budget")
    return failures


def analyze(events, staged, budget=0.1, demo=False, tracked=None, *, ranked=False, dirty=None):
    """Replay past changes before learning them. For CLI defaults use review().

    The library keeps classic scoring by default for callers comparing old reports.
    """
    if not 0 <= budget <= 1:
        raise ValueError("budget must be a fraction from 0 to 1")
    events = list(events)
    staged = sorted(set(staged))
    trials = []
    model = History()
    related = Companions()
    predictor = related if ranked else model
    for entry in events:
        files = sorted(set(entry["files"]))
        if not 1 <= len(files) <= MAX_PATHS:
            continue
        sha = entry["id"]
        if model.total >= WARMUP:
            row = dict(id=sha, files=files, hidden=None, guess=None,
                       baseline=None, alarm=predictor.predict(files))
            if len(files) > 1:
                # The commit ID determines only which file to hide, never model inputs.
                sample = int.from_bytes(hashlib.sha256(sha.encode()).digest()[:8], "big")
                hidden = files[sample % len(files)]
                visible = set(files) - {hidden}
                guess = predictor.predict(visible)
                baseline = model.popular(visible)
                row.update(hidden=hidden, guess=guess, baseline=baseline)
            trials.append(row)
        model.learn(sha, files)
        related.learn({"id": sha, "files": files})
    masked = [t for t in trials if t["hidden"] is not None]
    metrics = dict(trials=len(masked), controls=len(trials),
                   attempts=sum(t["guess"] is not None for t in masked),
                   hits=sum(t["guess"] == t["hidden"] for t in masked),
                   baseline_hits=sum(t["baseline"] == t["hidden"] for t in masked),
                   alarms=sum(t["alarm"] is not None for t in trials))
    failures = policy(metrics, budget)
    candidate = (related.candidate(model, staged, tracked) if ranked
                 else model.recommend(staged, receipts=True, tracked=tracked))
    review_list = related.rank(staged, tracked, dirty)
    verdict = "abstain"
    if not staged:
        verdict, reason = "empty", "Nothing staged. Stage a change and rerun."
    elif len(staged) > MAX_PATHS:
        reason = "The staged change has more than 12 paths."
    elif failures:
        reason = "Historical gate: " + "; ".join(failures) + "."
    elif not candidate:
        reason = ("No tracked companion met the automatic ranking threshold." if ranked else
                  "No unstaged path met the support, frequency and lift thresholds.")
    else:
        verdict = "review"
        reason = candidate.get("detail", "This file usually changes with your staged path.")
    return dict(engine="ranked" if ranked else "classic", review_list=review_list[:3],
                local_matches=[row for row in review_list if _strong_local(row)],
                worktree=dirty is not None, partial=sorted(set(staged).intersection(dirty or ())),
                demo=demo, history=len(events), eligible=model.total, staged=staged,
                verdict=verdict, reason=reason, candidate=candidate, budget=budget,
                qualified=not failures, metrics=metrics, trials=trials, failed_checks=failures)


def review(events, staged, budget=.10, demo=False, tracked=None, *, dirty=None, engine="auto"):
    """Choose one policy from past data alone, never by observing the staged hit."""
    if engine not in {"auto", "classic", "ranked"}:
        raise ValueError("Unknown warning policy")
    events, staged = list(events), list(staged)
    report = analyze(events, staged, budget, demo, tracked, ranked=engine != "classic", dirty=dirty)
    report["selection"] = engine
    if engine == "auto" and not report["qualified"]:
        # Do not throw away a qualified legacy model on repositories where the
        # new one is too noisy. Never combine warnings from different engines.
        legacy = analyze(events, staged, budget, demo, tracked, dirty=dirty)
        if legacy["qualified"]:
            legacy["selection"] = engine
            legacy["ranked_failures"] = report["failed_checks"]
            return legacy
    return report


def evaluate_cases(report, labels):
    """Optional out-of-band labels. They never influence selection or training."""
    if not isinstance(labels, list) or not labels:
        raise ValueError("Provide a non-empty array of {id, missing} cases.")
    rows = {r["id"]: r for r in report["trials"]}
    seen, audit = set(), []
    for case in labels:
        if not isinstance(case, dict):
            raise ValueError("Invalid case")
        key, missing = case.get("id"), case.get("missing")
        if not isinstance(key, str) or key not in rows or key in seen:
            raise ValueError("Each case needs a distinct exact ID from the trial table.")
        if not isinstance(missing, list) or not all(isinstance(s, str) and s for s in missing):
            raise ValueError("missing must be an array of paths; [] labels a complete commit")
        row = rows[key]
        if set(missing).intersection(row["files"]):
            raise ValueError("A labeled missing path already appears in the commit.")
        seen.add(key)
        prediction = row["alarm"]
        audit.append(dict(id=key, missing=missing, recommendation=prediction,
                          hit=prediction in missing))
    return dict(positive=sum(bool(a["missing"]) for a in audit),
                hits=sum(a["hit"] for a in audit),
                negative=sum(not a["missing"] for a in audit),
                false_alerts=sum(not a["missing"] and a["recommendation"] is not None for a in audit),
                rows=audit)


def sample_history():
    components = ["ledger", "orders", "cart", "receipts", "offers", "pricing", "invoices", "tax"]
    events = []
    for i in range(120):
        name = components[i % len(components)]
        files = [f"src/{name}.py", f"tests/test_{name}.py"]
        if i in (27, 38, 48, 65, 77, 104):
            files.pop()
        if i % 9 == 0:
            files.append("docs/usage.md")
        if i in (53, 89):
            files = ["src/cart.py", "docs/checkout.md"]
        if i % 19 == 3:
            files = ["docs/usage.md"]
        events.append({"id":hashlib.sha256(f"demo-{i}".encode()).hexdigest()[:10], "files":files})
    return events, ["src/ledger.py"]


def asset(name):
    if ASSETS is not None:
        return ASSETS[name]
    return (Path(__file__).parent / name).read_text(encoding="utf-8")


def dashboard(report):
    page = asset("dashboard.html")
    page = page.replace('<link rel="stylesheet" href="style.css">', '<style>\n'+asset('style.css')+'\n</style>')
    page = page.replace('<script src="dashboard.js"></script>', '<script>\n'+asset('dashboard.js')+'\n</script>')
    marker = 'id="report">null</script>'
    if marker not in page:
        raise ValueError("Report template is missing its data slot.")
    # No label data in the HTML. Treat repository names as untrusted display text.
    data = {k:v for k,v in report.items() if k != "cases"}
    payload = json.dumps(data, ensure_ascii=True, separators=(",", ":")).replace("<", "\\u003c")
    return page.replace(marker, 'id="report">'+payload+'</script>')


def _report_print(*values):
    """Keep encodable report text and escape only encoding failures."""
    text = " ".join(map(str, values))
    encoding = getattr(sys.stdout, "encoding", None)
    errors = getattr(sys.stdout, "errors", None) or "strict"
    # Preserve the caller's explicit replacement or custom error policy.
    if encoding and errors in ("strict", "surrogateescape", "surrogatepass"):
        parts = []
        while True:
            try:
                text.encode(encoding, errors)
                break
            except UnicodeEncodeError as err:
                replacement, end = codecs.backslashreplace_errors(err)
                parts.extend((text[:err.start], replacement))
                text = text[end:]
        if parts:
            text = "".join(parts) + text
    print(text)


def display_commit(found):
    """Print what the commit would break. Return True if anything was said."""
    if "error" in found:
        _report_print("COMMIT CHECK\n  Not run:", ascii(found["error"]) + "\n")
        return True
    if not any(found.values()):
        return False
    _report_print("COMMIT CHECK")
    for label, rows in (("", found["warnings"]), ("note ", found["notes"])):
        for row in rows:
            where = ascii(row["importer"]) + f" line {row['line']}"
            if row["path"] != row["importer"]:
                where = ascii(row["path"]) + " needed by " + where
            _report_print(f"  {label}[{row['state']}] {where}: {row['detail']}")
    if not found["warnings"]:
        _report_print(f"  Nothing missing found in {found['checked']} checked file(s).")
    for row in found["skipped"]:
        _report_print("  Not checked:", ascii(row["path"]), f"({row['reason']})")
    if found["dynamic_imports"]:
        _report_print(f"  Not checked: {found['dynamic_imports']} import(s) with a computed name.")
    if found["unresolved_aliases"]:
        _report_print(f"  Not checked: {found['unresolved_aliases']} path alias(es) with no matching config.")
    _report_print()
    return True


def display(r, show_list=False):
    m = r["metrics"]
    heading = "OMITMETER" + (" / SYNTHETIC DEMO" if r["demo"] else "")
    found = r.get("missing")
    confirmed = {row["path"] for row in found.get("warnings", [])} if found else set()
    if found and display_commit(found) and not r["worktree"]:
        heading += " / HISTORY"
    if r["worktree"]:
        _report_print("INDEX CHECK")
        if not r["staged"]:
            _report_print("No files staged.")
        elif len(r["staged"]) > MAX_PATHS:
            _report_print("More than 12 staged paths: related files not checked.")
        elif not r["local_matches"]:
            _report_print("No related unstaged changes identified. Not a completeness guarantee.")
        for path in r["partial"]:
            _report_print("  [partially staged]", ascii(path))
        for row in r["local_matches"]:
            if row["path"] in confirmed:
                continue
            mark = "[new file]" if row.get("untracked") else "[unstaged change]"
            _report_print(" ", mark, ascii(row["path"]), "via", ascii(row["source"]) + ":", row["detail"])
        _report_print()
        heading += " / HISTORY"
    if "content" in r:
        heading += " / INDEX CONTENT"
    _report_print(heading, "·", r["verdict"].upper())
    if r["engine"] in {"content", "patterns"}:
        c = r["candidate"]
        _report_print("Check", ascii(c["path"]), "against", ascii(c["source"]))
    elif r["verdict"] == "review":
        c = r["candidate"]
        _report_print("Check", ascii(c["path"]), "alongside", ascii(c["source"]))
        _report_print(f"Co-edits: {c['support']}/{c['seen']} ({c['confidence']:.1%}), lift {c['lift']:.2f}x")
        _report_print("Together:", " ".join(c["evidence"]))
        _report_print("Apart:   ", " ".join(c["counterexamples"]) or "none observed")
    _report_print(r["reason"])
    if "content" in r:
        content = r["content"]
        _report_print(f"Examined {content['eligible_staged']}/{content['staged_total']} staged paths "
              f"and {content['inspected_files']} other index files.")
        for row in content["staged_conflicts"]:
            _report_print("  [already staged]", ascii(row["path"]) + ":", row["detail"])
        _report_print("Historical replay only (not the code checks):")
    if "pattern" in r:
        p = r["pattern"]["metrics"]
        _report_print(f"Raw pattern replay: {p['hits']}/{p['attempts']} correct vs "
              f"{p['baseline_hits']} popularity hits on those attempts, "
              f"{p['alarms']}/{p['controls']} intact alerts.")
        _report_print("Original history replay:")
    if r.get("ranked_failures"):
        _report_print("Using classic history; ranked checks failed: " + "; ".join(r["ranked_failures"]))
    displayed = {row["path"] for row in r["local_matches"]}
    manual = [row for row in r["review_list"] if show_list and row["path"] not in displayed
              and (r["verdict"] != "review" or row["path"] != r["candidate"]["path"])]
    if manual:
        _report_print("Manual review only (does not affect --check):")
        for row in manual:
            mark = "[unstaged change]" if row["unstaged"] else ""
            _report_print(" ", mark, ascii(row["path"]), "via", ascii(row["source"]) + ":", row["detail"])
    _report_print(f"Hidden recovery: {m['hits']}/{m['trials']} vs popularity {m['baseline_hits']}/{m['trials']} · {m['attempts']} guesses")
    _report_print(f"Intact alerts: {m['alarms']}/{m['controls']} · budget {r['budget']:.1%}")
    if "cases" in r:
        a = r["cases"]
        _report_print(f"Labeled raw alerts: {a['hits']}/{a['positive']} omissions found · {a['false_alerts']}/{a['negative']} complete patches flagged")


def check_content(repo, events, report, tracked):
    """Review the index, never uncommitted working-tree content or later commits."""
    staged = report["staged"]
    if not 1 <= len(staged) <= MAX_PATHS:
        raise ValueError("--content requires between 1 and 12 staged paths.")
    changes, files = contextio.read(repo, staged)
    prior = [row for row in events if 1 <= len(set(row["files"])) <= MAX_PATHS]
    # The inventory distinguishes an empty file from an actual deletion.
    edits = {p: (old, new if p in tracked else None) for p, (old, new) in changes.items()}
    ranked = {}
    suggestions = terms.rank(changes, files, prior) + evidence.rank(edits, files, prior)
    for row in sorted(suggestions, key=_review_order_content):
        if row["path"] in files and row["source"] in changes:
            ranked.setdefault(row["path"], row)
    choices = list(ranked.values())
    report["content"] = dict(eligible_staged=len(changes), staged_total=len(staged),
                             inspected_files=len(files), truncated=False,
                             staged_conflicts=terms.staged_diagnostics(changes),
                             matches=choices[:5], history_verdict=report["verdict"],
                             history_engine=report["engine"])
    if not choices:
        return
    top = choices[0]
    # Don't ask for an edit to an importer that handles the error or may load
    # something else, or when the fix is to stage another file.
    found = report.get("missing", {})
    notes = [row for row in found.get("notes", []) if row["state"] in ("optional", "ambiguous")]
    if any(row["importer"] == top["path"] != row["path"] and row["state"] != "broken"
           for row in found.get("warnings", []) + notes):
        return
    # Prefer hard import, signature and path evidence. Weaker references need
    # a clear lead and independent historical evidence tying the same paths.
    strong = top["score"] >= .90
    supported = top["score"] >= .63 and (
        len(choices) == 1 or top["score"] - choices[1]["score"] >= .10
    ) and any(r["path"] == top["path"] and r["score"] >= .40 for r in report["review_list"])
    if not strong and not supported and top["score"] >= .40:
        # A weak reference by itself is not enough. Require the exact same
        # edge to dominate earlier edits, not just a similar filename.
        rows = neighbors.rank(prior, staged, tracked, limit=1)
        supported = bool(rows and rows[0]["high_confidence"]
                         and rows[0]["source"] == top["source"]
                         and rows[0]["path"] == top["path"]
                         and rows[0]["support"] >= 2
                         and rows[0]["lift"] >= 1.5)
    if not strong and not (supported and report["verdict"] != "review"):
        return
    report.update(engine="content", candidate=top, verdict="review", reason=top["detail"])


def _review_order_content(row):
    return -row["score"], row["path"], row["source"]


def _focused(row):
    """Keep structural matches, specific groups, and at least one pair's worth of history."""
    if row["name_strength"]:
        return True
    if row["context_lift"] > 1 and row["context_support"] * row["context_focus"] >= .5:
        return True
    votes = row["support"] * row["focus"]
    return row["lift"] > 1 and votes >= 1 - 1e-12


def shortlist(events, report, tracked, *, explore=False):
    """Offer up to three additional paths on request, never change the verdict."""
    staged = report["staged"]
    if not 1 <= len(staged) <= MAX_PATHS:
        return []
    excluded = set(staged)
    if report["verdict"] == "review":
        excluded.add(report["candidate"]["path"])
    content = {r["path"]: r for r in report.get("content", {}).get("matches", [])}
    choices = {}
    for row in neighbors.rank(events, staged, tracked, limit=None):
        target = row["path"]
        if target in excluded:
            continue
        row["unstaged"] = False
        match = content.pop(target, None)
        if not explore and not _focused(row):
            if match:
                choices[target] = dict(match, unstaged=False)
            continue
        if match and row["source"] != match["source"]:
            choices[target] = dict(max((row, match), key=lambda r: r["score"]), unstaged=False)
            continue
        if match:
            secondary = match["score"]
            row["score"] = round(max(row["score"], secondary)
                                 + .25 * min(row["score"], secondary)
                                 * (1 - max(row["score"], secondary)), 6)
            row["detail"] += "; " + match["detail"]
        choices[target] = row
    for target, row in content.items():
        if target not in excluded:
            choices[target] = dict(row, unstaged=False)
    return sorted(choices.values(), key=_review_order_content)[:3]


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("repo", nargs="?", type=Path, default=Path.cwd(),
                     help="local Git working tree to check (default: current directory)")
    checkpoint = cli.add_mutually_exclusive_group()
    checkpoint.add_argument("--snapshot", type=Path, help="record intended tracked paths in a new private file")
    checkpoint.add_argument("--verify", type=Path, help="compare staging with a snapshot; exit 1 if it differs")
    cli.add_argument("--content", action="store_true",
                     help="experimental: inspect local HEAD and staged text for stale references")
    cli.add_argument("--demo", action="store_true", help="use built-in synthetic history")
    cli.add_argument("--list", dest="review_list", action="store_true", help="print up to three related files for manual review")
    cli.add_argument("--predict", action="store_true",
                     help="experimental: implies --list, reranks by recent co-edits and can trigger --check")
    cli.add_argument("--explore", action="store_true",
                     help="like --list, but include weak historical neighbors")
    cli.add_argument("--include-new", action="store_true",
                     help="with --worktree, check new companion names and Python imports added from HEAD to index")
    cli.add_argument("--package-exports", action="store_true",
                     help="with --include-new, check indexed __init__.py files for same-name exports")
    cli.add_argument("--worktree", action="store_true", help="prioritize related unstaged changes and show partial staging")
    engine = cli.add_mutually_exclusive_group()
    engine.add_argument("--classic", dest="engine", action="store_const", const="classic",
                        help="use only the original four-co-edit warning policy")
    engine.add_argument("--ranked", dest="engine", action="store_const", const="ranked",
                        help="disable the classic fallback")
    cli.set_defaults(engine="auto")
    cli.add_argument("--limit", type=int, default=500, help="first-parent window (1–5000)")
    cli.add_argument("--budget", type=float, default=.10, help="maximum intact alert rate (0–1)")
    cli.add_argument("--html", type=Path, help="save a standalone interactive report to a new file")
    cli.add_argument("--cases", type=Path, help="score raw alerts against a separate label file")
    cli.add_argument("--json", action="store_true", help="emit JSON only")
    cli.add_argument("--check", action="store_true", help="exit 1 for review or a commit check warning, otherwise 0; errors use 2")
    args = cli.parse_args(argv)
    if args.predict:
        if (args.demo or args.verify or args.snapshot or args.cases or args.html or args.explore
                or args.engine != "auto" or args.worktree or args.budget != .10):
            cli.error("--predict requires a real repo and default policy; use with --content, --list, --json, --limit or --check")
        args.review_list = True
    if args.explore:
        if args.worktree:
            cli.error("--explore cannot be combined with --worktree")
        args.review_list = True
    if args.content and (args.demo or args.verify or args.snapshot or args.cases or args.html
                         or args.engine != "auto" or args.budget != .10 or args.worktree):
        cli.error("--content requires a real repo; use alone or with --json, --limit, --list, --explore or --check")
    if args.include_new and not args.worktree:
        cli.error("--include-new requires --worktree")
    if args.package_exports and not args.include_new:
        cli.error("--package-exports requires --worktree --include-new")
    if args.demo and args.worktree:
        cli.error("--worktree needs a real repository, not --demo")
    if not 1 <= args.limit <= 5000:
        cli.error("--limit must be 1–5000")
    # Every real-repository mode reads the normal checkout index. Git also
    # sets GIT_INDEX_FILE for commits and hooks, sometimes to a temporary index.
    # Do not silently report on another index or honor inherited Git overrides.
    if not args.demo and "GIT_INDEX_FILE" in os.environ:
        cli.error("GIT_INDEX_FILE is unsupported. Run a separate direct check from a clean shell "
                  "using the normal checkout index, not from a hook or alternate-index workflow.")
    try:
        if args.snapshot or args.verify:
            if (args.demo or args.cases or args.html or args.review_list or args.worktree
                    or args.check or args.engine != "auto" or args.limit != 500 or args.budget != .10):
                cli.error("snapshot and verify accept only a repository and optional --json")
            result = (intent.capture(args.repo, args.snapshot) if args.snapshot
                      else intent.verify(args.repo, args.verify))
            if args.json:
                print(json.dumps(result, ensure_ascii=True, indent=2))
            elif args.snapshot:
                print("Recorded", len(result["expected"]), "intended tracked paths:")
                for path in result["expected"]:
                    print(" ", ascii(path))
            else:
                print("Staged paths match the snapshot." if result["ok"] else "Staging differs from snapshot:")
                for kind in ("missing", "extra", "partial"):
                    for path in result[kind]:
                        print(f"  [{kind}]", ascii(path))
            return int(args.verify is not None and not result["ok"])
        events, staged = sample_history() if args.demo else read_repo(args.repo, args.limit)
        tracked = None if args.demo or not staged else tracked_paths(args.repo)
        dirty = unstaged_paths(args.repo) if args.worktree and staged else (set() if args.worktree else None)
        report = review(events, staged, args.budget, args.demo, tracked,
                        engine=args.engine, dirty=dirty)
        if args.include_new and 1 <= len(report["staged"]) <= MAX_PATHS:
            new = untracked_paths(args.repo).difference(staged)
            # Never train on new files or let them affect a blocking verdict.
            # Only include unambiguous companions, not the whole untracked tree.
            inventory = tracked | new
            matches = conventions.rank([], staged, inventory, limit=None)
            rows = {r["path"]: r for r in report["review_list"] + report["local_matches"]}
            additions = {}
            for match in matches:
                if match["path"] in new:
                    additions.setdefault(match["path"], dict(match, unstaged=True, untracked=True, name_match=True))
            if any(p.endswith(".py") for p in staged) and any(p.endswith(".py") for p in new):
                with contextio.python_sources(args.repo, staged) as (changes, initializers):
                    read = initializers if args.package_exports else None
                    additions.update(terms.new_imports(changes, inventory, new, read))
            for path in contextio.regular_paths(args.repo, additions):
                rows[path] = additions[path]
            ordered = sorted(rows.values(), key=_review_order)
            report["review_list"] = ordered[:3]
            report["local_matches"] = [row for row in ordered if _strong_local(row)]
        if not args.demo:
            try:
                report["missing"] = commitcheck.check(args.repo)
            except (ValueError, OSError, subprocess.SubprocessError) as err:
                report["missing"] = {"error": str(err)}
        if args.content:
            check_content(args.repo, events, report, tracked)
        if args.review_list and not args.worktree:
            report["review_list"] = shortlist(events, report, tracked, explore=args.explore)
        if args.predict:
            groups = [(e["id"], files) for e in events
                      if 1 <= len(files := frozenset(e["files"])) <= MAX_PATHS]
            patterns.apply(report, groups, policy)
        if args.cases:
            labels = json.loads(args.cases.read_text(encoding="utf-8"))
            report["cases"] = evaluate_cases(report, labels)
        if args.html:
            if args.html.suffix.lower() != ".html":
                cli.error("Use an .html filename")
            doc = dashboard(report)
            with open(args.html, "x", encoding="utf-8",
                      opener=lambda path, flags:os.open(path, flags, 0o600)) as stream:
                stream.write(doc)
        if args.json:
            print(json.dumps(report, ensure_ascii=True, indent=2))
        else:
            display(report, args.review_list)
            if args.html:
                _report_print("Saved", ascii(str(args.html)), "· private paths and commit IDs may be present")
        found = report.get("missing", {})
        if args.check and "error" in found:
            return 2
        return int(args.check and (report["verdict"] == "review" or bool(found.get("warnings"))))
    except FileExistsError:
        cli.error("File already exists. Choose a new snapshot." if args.snapshot else
                  "Output exists. Choose a new --html filename.")
    except (ValueError, OSError, subprocess.SubprocessError) as err:
        cli.error(str(err))


if __name__ == "__main__":
    sys.exit(main())
