"""Model and walk-forward tests. Run: python -m unittest discover -s tests -v."""
from collections import Counter
from copy import deepcopy
import unittest

import omitmeter


PAIR_A = ("parser.py", "parser_test.py")
PAIRS = (PAIR_A, ("lexer.py", "lexer_test.py"), ("tokenize.py", "tokenize_test.py"),
         ("format.py", "format_test.py"))


def events(commits, offset=0):
    return [{"id": f"{offset+i:08x}", "files": list(files)}
            for i, files in enumerate(commits)]


def stable_history(repeats=20):
    return events(PAIRS * repeats)


class ModelTests(unittest.TestCase):
    def test_strong_history_qualifies_and_warns_about_missing_partner(self):
        hist = stable_history()
        result = omitmeter.analyze(hist, [PAIR_A[0]])
        self.assertEqual(result["verdict"], "review")
        self.assertTrue(result["qualified"])
        self.assertEqual(result["history"], 80)
        self.assertEqual(result["eligible"], 80)
        self.assertEqual(result["staged"], [PAIR_A[0]])
        self.assertEqual(result["metrics"]["trials"], 60)
        self.assertEqual(result["metrics"]["controls"], 60)
        self.assertEqual(result["metrics"]["attempts"], 60)
        self.assertEqual(result["metrics"]["hits"], 60)
        self.assertEqual(result["metrics"]["alarms"], 0)
        self.assertGreater(result["metrics"]["hits"], result["metrics"]["baseline_hits"])
        candidate = result["candidate"]
        self.assertEqual(candidate["path"], PAIR_A[1])
        self.assertEqual(candidate["source"], PAIR_A[0])
        self.assertEqual(candidate["support"], 20)
        self.assertEqual(candidate["seen"], 20)
        self.assertAlmostEqual(candidate["confidence"], 1.0)
        self.assertAlmostEqual(candidate["lift"], 4.0)
        self.assertGreater(len(candidate["evidence"]), 0)
        self.assertLessEqual(len(candidate["evidence"]), 5)
        expected_ids = {ev["id"] for ev in hist if PAIR_A[1] in ev["files"]}
        self.assertTrue(all(any(cid.startswith(short) for cid in expected_ids)
                            for short in candidate["evidence"]))

    def test_healthy_full_staging_and_empty_set_do_not_warn(self):
        hist = stable_history()
        result = omitmeter.analyze(hist, list(PAIR_A))
        self.assertTrue(result["qualified"])
        self.assertEqual(result["verdict"], "abstain")
        self.assertIsNone(result["candidate"])
        empty = omitmeter.analyze(hist, [])
        self.assertEqual(empty["verdict"], "empty")
        self.assertIsNone(empty["candidate"])

    def test_present_index_filters_candidate_not_past_replay(self):
        hist = stable_history()
        original = omitmeter.analyze(hist, [PAIR_A[0]])
        still_tracked = omitmeter.analyze(hist, [PAIR_A[0]], tracked=set(PAIR_A))
        removed = omitmeter.analyze(hist, [PAIR_A[0]], tracked={PAIR_A[0]})
        self.assertEqual(still_tracked, original)
        self.assertEqual(removed["verdict"], "abstain")
        self.assertIsNone(removed["candidate"])
        # Current index contents must never change historical scores.
        for field in ("qualified", "metrics", "trials"):
            self.assertEqual(original[field], removed[field])

    def test_candidate_remains_suppressed_until_enough_validation(self):
        # Five appearances of each pair give a strong association, but there
        # are no post-warmup holdouts at all to calibrate a warning.
        result = omitmeter.analyze(stable_history(5), [PAIR_A[0]])
        self.assertFalse(result["qualified"])
        self.assertEqual(result["verdict"], "abstain")
        self.assertEqual(result["metrics"]["trials"], 0)
        self.assertEqual(result["metrics"]["controls"], 0)
        self.assertEqual(result["candidate"]["path"], PAIR_A[1])
        hist = stable_history(9)  # 16 post-warmup trials, fewer than the required 20
        result = omitmeter.analyze(hist, [PAIR_A[0]])
        self.assertEqual(result["metrics"]["trials"], 16)
        self.assertEqual(result["metrics"]["hits"], 16)
        self.assertFalse(result["qualified"])
        self.assertEqual(result["verdict"], "abstain")

    def test_false_alarm_budget_gates_same_candidate_and_history(self):
        hist = stable_history() + events([(PAIR_A[0],)] * 5, offset=80)
        permissive = omitmeter.analyze(hist, [PAIR_A[0]], budget=.1)
        strict = omitmeter.analyze(hist, [PAIR_A[0]], budget=0)
        self.assertEqual(permissive["metrics"], strict["metrics"])
        self.assertEqual(permissive["candidate"], strict["candidate"])
        self.assertEqual(strict["candidate"]["support"], 20)
        self.assertEqual(strict["candidate"]["seen"], 25)
        self.assertAlmostEqual(strict["candidate"]["confidence"], .8)
        self.assertEqual(set(strict["candidate"]["counterexamples"]),
                         {ev["id"] for ev in hist[-3:]})
        self.assertEqual(permissive["metrics"]["controls"], 65)
        self.assertEqual(permissive["metrics"]["alarms"], 5)
        self.assertEqual(permissive["metrics"]["trials"], 60)
        self.assertTrue(permissive["qualified"])
        self.assertEqual(permissive["verdict"], "review")
        self.assertFalse(strict["qualified"])
        self.assertEqual(strict["verdict"], "abstain")
        exact = omitmeter.analyze(hist, [PAIR_A[0]], budget=5/65)
        self.assertTrue(exact["qualified"])

    def test_equal_frequency_baseline_is_not_outperformance(self):
        sequence = [files for i in range(40)
                    for files in (PAIR_A, (f"noise{i % 4}.py",))]
        result = omitmeter.analyze(events(sequence), [PAIR_A[0]])
        metrics = result["metrics"]
        self.assertEqual(metrics["hits"], metrics["trials"])
        self.assertEqual(metrics["baseline_hits"], metrics["hits"])
        self.assertGreater(metrics["attempts"], 10)
        self.assertEqual(metrics["alarms"], 0)
        self.assertFalse(result["qualified"])
        self.assertEqual(result["verdict"], "abstain")

    def test_many_trials_but_fewer_than_ten_guesses_do_not_qualify(self):
        hist = stable_history(5) + events(list(PAIRS * 2) + [PAIR_A] +
                [(f"new{i}.py", f"other{i}.py") for i in range(11)], offset=20)
        result = omitmeter.analyze(hist, [PAIR_A[0]])
        self.assertEqual(result["metrics"]["trials"], 20)
        self.assertEqual(result["metrics"]["attempts"], 9)
        self.assertEqual(result["metrics"]["hits"], 9)
        self.assertFalse(result["qualified"])
        self.assertEqual(result["verdict"], "abstain")

    def test_minimum_support_confidence_and_lift_are_independent(self):
        # Enough support/confidence but low base-rate lift is insufficient.
        cases = [
            ("3 shared only", [PAIR_A] * 3 + [("other.py",)] * 20, False),
            ("4 shared", [PAIR_A] * 4 + [("other.py",)] * 20, True),
            ("4/6 confidence", [PAIR_A] * 4 + [(PAIR_A[0],)] * 2
             + [("other.py",)] * 20, True),
            ("4/7 confidence", [PAIR_A] * 4 + [(PAIR_A[0],)] * 3
             + [("other.py",)] * 20, False),
            ("exact .65 confidence", [PAIR_A] * 13 + [(PAIR_A[0],)] * 7
             + [("other.py",)] * 20, True),
            ("1.2 lift", [PAIR_A] * 4 + [(PAIR_A[1],)] * 6
             + [("other.py",)] * 2, True),
            ("under 1.2 lift", [PAIR_A] * 4 + [(PAIR_A[1],)] * 7
             + [("other.py",)], False),
        ]
        for label, sequence, allowed in cases:
            with self.subTest(case=label):
                result = omitmeter.analyze(events(sequence), [PAIR_A[0]])
                self.assertEqual(result["candidate"] is not None, allowed)
                self.assertFalse(result["qualified"])
                self.assertEqual(result["verdict"], "abstain")

    def test_empty_and_bulk_commits_do_not_train_or_consume_warmup(self):
        hist = stable_history()
        broad = [(), tuple([PAIR_A[0]] + [f"file{i}.py" for i in range(12)]), ()]
        mixed = (events(broad, offset=1000) + hist[:10] + events(broad, offset=1003)
                 + hist[10:] + events(broad, offset=1006))
        expected = omitmeter.analyze(hist, [PAIR_A[0]])
        actual = omitmeter.analyze(mixed, [PAIR_A[0]])
        self.assertEqual(actual["history"], expected["history"] + 9)
        self.assertEqual(actual["eligible"], expected["eligible"])
        for key in ["candidate", "qualified", "verdict", "trials", "metrics"]:
            self.assertEqual(actual[key], expected[key])

    def test_no_history_never_qualifies(self):
        result = omitmeter.analyze([], ["new.py"])
        self.assertEqual(result["history"], 0)
        self.assertEqual(result["eligible"], 0)
        self.assertEqual(result["verdict"], "abstain")
        self.assertIsNone(result["candidate"])
        self.assertFalse(result["qualified"])
        self.assertEqual(result["trials"], [])
        self.assertTrue(all(value == 0 for value in result["metrics"].values()))

    def test_bad_budget_and_broad_staged_change_do_not_warn(self):
        hist = stable_history()
        for value in (-.01, 1.01, float("nan")):
            with self.subTest(budget=value), self.assertRaises(ValueError):
                omitmeter.analyze(hist, [PAIR_A[0]], budget=value)
        staged = [PAIR_A[0]] + [f"staged{i}.py" for i in range(12)]
        result = omitmeter.analyze(hist, staged)
        self.assertEqual(result["verdict"], "abstain")
        self.assertTrue(result["qualified"])
        self.assertIsNone(result["candidate"])

    def test_precision_gate_rejects_high_attempts_with_low_hit_fraction(self):
        # Isolate gate precision from support, baseline, sample count and alert budget.
        metrics = dict(trials=20, controls=40, attempts=20, hits=12,
                       baseline_hits=10, alarms=4)
        self.assertFalse(omitmeter.policy(metrics, .1))
        metrics["hits"] = 11
        failures = omitmeter.policy(metrics, .1)
        self.assertEqual(len(failures), 1)
        self.assertIn("60%", failures[0])


class WalkForwardTests(unittest.TestCase):
    def test_future_suffix_does_not_change_any_earlier_replay(self):
        prefix = events([("warmup.py",)] * 20 + [PAIR_A] * 6)
        suffix = events([PAIR_A] * 15 + [("unrelated.py",)], offset=len(prefix))
        first = omitmeter.analyze(prefix, [PAIR_A[0]])
        later = omitmeter.analyze(prefix + suffix, [PAIR_A[0]])
        self.assertEqual(first["trials"], later["trials"][:len(first["trials"])])
        self.assertEqual(len(first["trials"]), 6)
        self.assertTrue(all(row["guess"] is None for row in first["trials"][:4]))
        self.assertTrue(all(row["guess"] == row["hidden"] for row in first["trials"][4:]))

    def test_walk_forward_entries_satisfy_independent_prior_only_oracle(self):
        sequence = list(PAIRS * 10)
        sequence[25:25] = [(PAIR_A[0],), (), tuple(f"bulk{i}.py" for i in range(13))]
        sequence.extend([PAIR_A + ("independent.py",), ("new.py",)])
        history = events(sequence)
        result = omitmeter.analyze(history, [PAIR_A[0]])
        replay = iter(result["trials"])
        prior = []
        seen_trials = []
        for event in history:
            files = set(event["files"])
            if not 1 <= len(files) <= 12:
                continue
            if len(prior) >= 20:
                trial = next(replay)
                seen_trials.append(trial)
                self.assertEqual(trial["id"], event["id"])
                self.assertEqual(set(trial["files"]), files)
                self.verify_suggestion(prior, files, trial["alarm"])
                if len(files) > 1:
                    hidden = trial["hidden"]
                    self.assertIn(hidden, files)
                    visible = files - {hidden}
                    baseline = trial["baseline"]
                    counts = Counter(path for commit in prior for path in commit - visible)
                    if counts:
                        self.assertIn(baseline, counts)
                        self.assertEqual(counts[baseline], max(counts.values()))
                    else:
                        self.assertIsNone(baseline)
                    self.verify_suggestion(prior, visible, trial["guess"])
                else:
                    for field in ("hidden", "guess", "baseline"):
                        self.assertIsNone(trial[field])
            prior.append(files)
        self.assertIsNone(next(replay, None))
        hidden_rows = [row for row in seen_trials if row["hidden"] is not None]
        metrics = result["metrics"]
        self.assertEqual(metrics["controls"], len(seen_trials))
        self.assertEqual(metrics["alarms"], sum(row["alarm"] is not None for row in seen_trials))
        self.assertEqual(metrics["trials"], len(hidden_rows))
        self.assertEqual(metrics["attempts"], sum(row["guess"] is not None for row in hidden_rows))
        self.assertEqual(metrics["hits"], sum(row["guess"] == row["hidden"] for row in hidden_rows))
        self.assertEqual(metrics["baseline_hits"],
                         sum(row["baseline"] == row["hidden"] for row in hidden_rows))
        gate = (metrics["trials"] >= 20 and metrics["attempts"] >= 10
                and metrics["hits"] > metrics["baseline_hits"]
                and metrics["hits"] / metrics["attempts"] >= .6
                and metrics["alarms"] / metrics["controls"] <= result["budget"])
        self.assertEqual(result["qualified"], gate)

    def verify_suggestion(self, prior, visible, suggested):
        # Independent mathematical check using full past event sets only.
        if suggested is None:
            return
        self.assertNotIn(suggested, visible)
        target_count = sum(suggested in commit for commit in prior)
        self.assertGreater(target_count, 0)
        qualified_sources = []
        for src in visible:
            seen = sum(src in commit for commit in prior)
            support = sum({src, suggested} <= commit for commit in prior)
            if not seen:
                continue
            confidence = support / seen
            lift = confidence / (target_count / len(prior))
            if support >= 4 and confidence >= .65 and lift >= 1.2:
                qualified_sources.append(src)
        self.assertTrue(qualified_sources, (suggested, visible, prior))


class LabelEvaluationTests(unittest.TestCase):
    def test_labels_score_frozen_raw_alerts_without_mutating_report(self):
        hist = stable_history() + events([(PAIR_A[0],)] * 2, offset=80)
        # A strict budget suppresses staged warnings but retained raw controls
        # can still be scored against confirmed historical omissions.
        report = omitmeter.analyze(hist, [PAIR_A[0]], budget=0)
        self.assertFalse(report["qualified"])
        before = deepcopy(report)
        labels = [
            {"id": hist[80]["id"], "missing": [PAIR_A[1]]},  # correct raw alert
            {"id": hist[81]["id"], "missing": []},           # false raw alert
            {"id": hist[79]["id"], "missing": []},           # no raw alert
            {"id": hist[78]["id"], "missing": ["forgotten.py"]},  # missed omission
        ]
        score = omitmeter.evaluate_cases(report, labels)
        self.assertEqual(score["positive"], 2)
        self.assertEqual(score["negative"], 2)
        self.assertEqual(score["hits"], 1)
        self.assertEqual(score["false_alerts"], 1)
        self.assertEqual(report, before)

    def test_reject_invalid_or_leaking_cases(self):
        hist = stable_history()
        report = omitmeter.analyze(hist, [PAIR_A[0]])
        good = {"id": hist[-1]["id"], "missing": ["new.py"]}
        invalid = (
            [], {"id": hist[-1]["id"], "missing": []},
            [{"id": hist[0]["id"], "missing": []}],  # warmup not evaluated
            [good, good],
            [{"id": hist[-1]["id"], "missing": [hist[-1]["files"][0]]}],
            [{"id": hist[-1]["id"], "missing": "new.py"}],
            [{"id": hist[-1]["id"], "missing": [None]}],
        )
        for labels in invalid:
            with self.subTest(labels=labels), self.assertRaises(ValueError):
                omitmeter.evaluate_cases(report, labels)


if __name__ == "__main__":
    unittest.main()
