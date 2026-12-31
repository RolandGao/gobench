"""Leakage and reproducibility checks for leave-one-KataGo-out replay."""

import unittest
from unittest import mock

import numpy as np

import arena
from analysis import matchmaking_ablation as replay
from analysis import pool_holdout as study
from gobench.pool_elo import Ladder, ProfileModel


def sample_history():
    anchor = arena._Arena.ANCHOR
    outcomes = {
        ("subject", anchor): (0, 1, 3),
        (anchor, "subject"): (1, 0, 3),
        ("subject", "B"): (1, 0, 1),
        ("B", "subject"): (0, 0, 2),
        ("subject", "C"): (1, 0, 0),
        ("C", "subject"): (1, 0, 0),
        ("subject", "D"): (2, 0, 0),
        ("B", anchor): (1, 0, 2),
        (anchor, "B"): (1, 1, 1),
        ("C", anchor): (1, 0, 2),
        ("D", anchor): (2, 0, 1),
    }
    counts = np.array(list(outcomes.values()))
    return replay.MatchupHistory(
        (anchor, "B", "C", "D", "subject"),
        tuple(outcomes),
        counts.sum(1),
        counts @ [0.0, 0.5, 1.0],
        outcomes,
        counts.sum(),
    )


class HoldoutTests(unittest.TestCase):
    def test_training_fit_never_sees_held_out_player_or_games(self):
        history = sample_history()
        with mock.patch.object(
            replay, "fit_grouped", wraps=replay.fit_grouped
        ) as fitting:
            fit = study.fit_without(history, "subject")
        self.assertNotIn("subject", fit.ratings)
        data = fitting.call_args.args[0]
        self.assertNotIn("subject", data.names)
        self.assertEqual(data.totals.sum(), 12)
        self.assertEqual(fitting.call_args.kwargs, {})

    def test_counts_are_player_relative_and_reference_is_equal_weighted(self):
        anchor = arena._Arena.ANCHOR
        roster = [anchor, "B", "C", "D", "subject"]
        names, counts = study.matchup_counts(sample_history(), "subject", roster, False)
        self.assertEqual(names, [anchor, "B", "C"])
        np.testing.assert_array_equal(counts[0], [[0, 1, 3], [3, 0, 1]])
        names, counts = study.matchup_counts(sample_history(), "subject", roster, True)
        self.assertEqual(names, [anchor, "B"])
        ladder = Ladder([0, 800], [0, 810], [500], [-20], (2000, 1000))
        expected = ((3.5 + 1) / 8 + 1 / 4) / 2
        self.assertAlmostEqual(study.equal_target(ladder, counts), ladder.elo(expected))
        left, right = study.split_reference(counts, np.random.default_rng(91))
        np.testing.assert_array_equal(left + right, counts)
        np.testing.assert_array_equal(right.sum(2), [[2, 2], [1, 1]])

    def test_decks_are_without_replacement_and_exhaustion_is_enforced(self):
        names, counts = study.matchup_counts(
            sample_history(), "subject", [arena._Arena.ANCHOR, "B"], False
        )
        deck, available = study.decks(counts, 10, 6, np.random.default_rng(4))
        self.assertEqual(len(names), 2)
        np.testing.assert_array_equal(available, [4, 2])
        np.testing.assert_allclose(deck[:, 0, :4].sum(1), 4.5)
        np.testing.assert_allclose(deck[:, 1, :2].sum(1), 1.0)
        ladder = Ladder([0, 800], [0, 810], [500], [-20], (2000, 1000))
        covariance = np.diag([1e6, 0.0, 100.0, 10.0])
        for policy in study.POLICIES:
            original = deck.copy()
            output = list(
                study.run_policy(ladder, covariance, policy, deck, available, {12})
            )
            for _, _, values, used in output:
                np.testing.assert_array_equal(used, np.tile([4, 2], (10, 1)))
                np.testing.assert_allclose(values, values[0], atol=1e-7)
            np.testing.assert_array_equal(deck, original)

    def test_second_policy_is_batched_and_does_not_change_first(self):
        ratings = np.linspace(0, 4200, 37)
        ladder = Ladder(ratings, ratings, [100, 3000], [-70, -10], (2000, 1000))
        first = ProfileModel(ladder)
        second = ProfileModel(ladder, version=2)
        np.testing.assert_allclose(
            first.weights, ProfileModel(ladder, version=1).weights
        )
        self.assertFalse(np.allclose(first.weights, second.weights))
        self.assertAlmostEqual(second.weights.sum(), 1.0)
        with self.assertRaises(ValueError):
            ProfileModel(ladder, version=3)
        batch = second.start(2)
        cases = [second.start(), second.start()]
        for i in range(15):
            opponents = batch.next_opponent()
            scores = [i % 3, (i % 5) * 0.5]
            for j, case in enumerate(cases):
                np.testing.assert_allclose(batch.gains()[j], case.gains()[0], atol=1e-7)
                case.observe(opponents[j], scores[j])
            batch.observe(opponents, scores)
        np.testing.assert_allclose(
            batch.estimate(), [case.estimate()[0] for case in cases]
        )

    def test_summary_combines_squared_errors_before_taking_the_root(self):
        base = {
            "group": "track1",
            "games": 30,
            "repeats": 4,
            "target": "history",
            "estimate": "pool",
            "schedule": "pool",
            "mae": 1,
            "mean_error": 0,
            "over150_pct": 0,
            "distinct_opponents": 4,
            "max_games_vs_one": 12,
        }
        result = study.summarize(
            [{**base, "rmse": a, "repeat_sd": b} for a, b in [(3.0, 4.0), (4.0, 3.0)]]
        )
        self.assertEqual(len(result), 2)
        self.assertAlmostEqual(result[0]["rmse"], np.sqrt(12.5))
        self.assertAlmostEqual(result[0]["repeat_sd"], np.sqrt(12.5))

    def test_contrasts_resample_paired_players_for_the_matching_estimator(self):
        rows = []
        for player in ("a", "b"):
            for policy in study.POLICIES:
                for estimator in ("sample", "pool"):
                    use = (estimator == "pool") == policy.startswith("pool")
                    value = (3 if policy == "pool_v2" else 5) if use else 17
                    rows.append(
                        {
                            "group": "track1",
                            "target": "equal",
                            "games": 30,
                            "player": player,
                            "schedule": policy,
                            "estimate": estimator,
                            "rmse": value,
                            "repeat_sd": value,
                        }
                    )
        results = study.contrasts(rows, 30)
        self.assertEqual(len(results), 12)
        for row in results:
            self.assertEqual(row["better"], 2)
            self.assertEqual((row["change"], row["low"], row["high"]), (-2, -2, -2))
