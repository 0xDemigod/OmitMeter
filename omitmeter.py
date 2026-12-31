#!/usr/bin/env python3
"""OmitMeter: a local Git change reviewer with a historical warning budget."""
import argparse
from collections import Counter, defaultdict
from itertools import permutations
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from gitio import read_repo, tracked_paths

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


def analyze(events, staged, budget=0.1, demo=False, tracked=None):
    """Replay the first-parent stream from oldest to newest; never train on the target."""
    if not 0 <= budget <= 1:
        raise ValueError("budget must be a fraction from 0 to 1")
    events = list(events)
    staged = sorted(set(staged))
    trials = []
    model = History()
    for entry in events:
        files = sorted(set(entry["files"]))
        if not 1 <= len(files) <= MAX_PATHS:
            continue
        sha = entry["id"]
        if model.total >= WARMUP:
            row = dict(id=sha, files=files, hidden=None, guess=None,
                       baseline=None, alarm=model.predict(files))
            if len(files) > 1:
                # The commit ID determines only which file to hide, never model inputs.
                sample = int.from_bytes(hashlib.sha256(sha.encode()).digest()[:8], "big")
                hidden = files[sample % len(files)]
                visible = set(files) - {hidden}
                row.update(hidden=hidden, guess=model.predict(visible), baseline=model.popular(visible))
            trials.append(row)
        model.learn(sha, files)
    masked = [t for t in trials if t["hidden"] is not None]
    metrics = dict(trials=len(masked), controls=len(trials),
                   attempts=sum(t["guess"] is not None for t in masked),
                   hits=sum(t["guess"] == t["hidden"] for t in masked),
                   baseline_hits=sum(t["baseline"] == t["hidden"] for t in masked),
                   alarms=sum(t["alarm"] is not None for t in trials))
    failures = policy(metrics, budget)
    candidate = model.recommend(staged, receipts=True, tracked=tracked)
    verdict = "abstain"
    if not staged:
        verdict, reason = "empty", "Nothing staged. Stage a change and rerun."
    elif len(staged) > MAX_PATHS:
        reason = "The staged change has more than 12 paths."
    elif failures:
        reason = "Historical gate: " + "; ".join(failures) + "."
    elif not candidate:
        reason = "No unstaged path met the support, frequency and lift thresholds."
    else:
        verdict, reason = "review", "This file usually changes with your staged path."
    return dict(demo=demo, history=len(events), eligible=model.total, staged=staged,
                verdict=verdict, reason=reason, candidate=candidate, budget=budget,
                qualified=not failures, metrics=metrics, trials=trials, failed_checks=failures)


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


def display(r):
    m = r["metrics"]
    heading = "OMITMETER" + (" / SYNTHETIC DEMO" if r["demo"] else "")
    print(heading, "·", r["verdict"].upper())
    if r["verdict"] == "review":
        c = r["candidate"]
        print("Check", ascii(c["path"]), "alongside", ascii(c["source"]))
        print(f"Co-edits: {c['support']}/{c['seen']} ({c['confidence']:.1%}), lift {c['lift']:.2f}x")
        print("Together:", " ".join(c["evidence"]))
        print("Apart:   ", " ".join(c["counterexamples"]) or "none observed")
    print(r["reason"])
    print(f"Hidden recovery: {m['hits']}/{m['trials']} vs popularity {m['baseline_hits']}/{m['trials']} · {m['attempts']} guesses")
    print(f"Intact alerts: {m['alarms']}/{m['controls']} · budget {r['budget']:.1%}")
    if "cases" in r:
        a = r["cases"]
        print(f"Labeled raw alerts: {a['hits']}/{a['positive']} omissions found · {a['false_alerts']}/{a['negative']} complete patches flagged")


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("repo", nargs="?", type=Path, default=Path.cwd())
    cli.add_argument("--demo", action="store_true", help="use built-in synthetic history")
    cli.add_argument("--limit", type=int, default=500, help="first-parent window (1–5000)")
    cli.add_argument("--budget", type=float, default=.10, help="maximum intact alert rate (0–1)")
    cli.add_argument("--html", type=Path, help="save a standalone interactive report to a new file")
    cli.add_argument("--cases", type=Path, help="score raw alerts against a separate label file")
    cli.add_argument("--json", action="store_true", help="emit JSON only")
    cli.add_argument("--check", action="store_true", help="exit 1 for review, otherwise 0; errors use 2")
    args = cli.parse_args(argv)
    if not 1 <= args.limit <= 5000:
        cli.error("--limit must be 1–5000")
    try:
        events, staged = sample_history() if args.demo else read_repo(args.repo, args.limit)
        tracked = None if args.demo or not staged else tracked_paths(args.repo)
        report = analyze(events, staged, args.budget, args.demo, tracked)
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
            display(report)
            if args.html:
                print("Saved", ascii(str(args.html)), "· private paths and commit IDs may be present")
        return int(args.check and report["verdict"] == "review")
    except FileExistsError:
        cli.error("Output exists. Choose a new --html filename.")
    except (ValueError, OSError, subprocess.SubprocessError) as err:
        cli.error(str(err))


if __name__ == "__main__":
    sys.exit(main())
