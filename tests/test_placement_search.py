"""Check player exclusion, adaptive placement and the selection objective."""

import unittest

import numpy as np

import arena
from analysis import placement_search as search
from gobench.placement import Placement, Policy, local_responses
from gobench.pool_elo import Ladder, logistic
from tests.test_pool_holdout import sample_history


class PlacementTests(unittest.TestCase):
    def test_slope_responds_to_steeper_and_flatter_games_in_either_color(self):
        ratings = np.array([0.0, 200.0, 400.0])
        gap = ratings[:, None] - ratings
        advantage = np.full_like(gap, 30.0)
        both = np.full_like(gap, 100.0)
        for counts in [np.triu(both, 1), np.tril(both, -1), both]:
            offset, slope = local_responses(
                ratings, advantage, counts, counts * logistic(gap + advantage)
            )
            np.testing.assert_allclose([offset, slope], 0.0)
            for scale in [0.5, 2.0]:
                _, slope = local_responses(
                    ratings,
                    advantage,
                    counts,
                    counts * logistic(gap * scale + advantage),
                )
                self.assertGreater((scale - 1) * slope[1], 0)

    def test_placement_moves_after_first_pair_and_respects_available_decks(self):
        levels = [0.0, 1000.0, 2000.0]
        ladder = Ladder(levels, levels, [1000.0], [0.0], (1000.0, 1000.0))
        model = Placement(levels, [0.0] * 3, [0.0] * 3, [0.0] * 3, levels, ladder.prior)
        policies = [Policy("normal", 0, 0), Policy("broad", 2, 0.05)]
        deck = np.stack([np.full((3, 2), x) for x in [0.0, 1.0, 2.0]])
        original = deck.copy()
        predictions, counts = search.search_player(
            model, ladder, deck, np.full(3, 2), policies
        )
        # After a sweep move up or down, after a split stay near the center.
        np.testing.assert_array_equal(counts[0], [[1, 1, 0], [0, 2, 0], [0, 1, 1]])
        np.testing.assert_allclose(predictions[1:4], predictions[4:])
        np.testing.assert_allclose(predictions[:, :, 1], 1000.0, atol=1e-5)
        for i, policy in enumerate(policies):
            solo, used = search.search_player(
                model, ladder, deck, np.full(3, 2), [policy]
            )
            np.testing.assert_allclose(solo[:, 0], predictions[:, i])
            np.testing.assert_array_equal(used[0], counts[i])
        _, used = search.search_player(
            model, ladder, deck, np.array([1, 0, 1]), policies
        )
        np.testing.assert_array_equal(used, np.tile([1, 0, 1], (2, 3, 1)))
        np.testing.assert_array_equal(deck, original)
        with self.assertRaisesRegex(ValueError, "not enough"):
            search.search_player(model, ladder, deck, np.array([0, 0, 1]), policies)

    def test_removing_players_excludes_every_game_from_both_sides(self):
        history = sample_history()
        filtered = search.exclude(history, {"subject", "C"})
        self.assertEqual(filtered.players, (arena._Arena.ANCHOR, "B", "D"))
        self.assertEqual(filtered.games, 9)
        self.assertEqual(set(filtered.matchups), set(filtered.outcomes))
        self.assertTrue(
            all(set(pair) <= set(filtered.players) for pair in filtered.matchups)
        )
        fit = search.fit_all(filtered)
        models = [
            search.calibration(data, fit, ["B", "D"], (2000, 1000))
            for data in [history, filtered]
        ]
        np.testing.assert_array_equal(models[0].adjusted, models[1].adjusted)
        np.testing.assert_array_equal(
            models[0].priors["density"], models[1].priors["density"]
        )

    def test_selection_uses_matching_training_fold_and_ignores_all_player_tuning(self):
        history = sample_history()
        groups = search.folds(history, 2, 97)
        self.assertFalse(groups[0] & groups[1])
        scores = np.array([[[5, 4], [2, 3]], [[1, 2], [4, 3]], [[1, 2], [3, 0]]])
        subjects = search.evaluation_subjects(history, groups, scores, 123, True)
        self.assertEqual(
            {row[0] for row in subjects}, set(history.players) - {arena._Arena.ANCHOR}
        )
        for player, reference, _, index, selection in subjects:
            self.assertIn(player, groups[index])
            self.assertIsNone(reference)
            self.assertEqual(selection, [(1, 0, 1), (0, 0, 0)][index])
        with self.assertRaises(ValueError):
            search.evaluation_subjects(history, groups, scores[:-1], 123, True)

    def test_comparison_keeps_regressions_and_bootstrap_resamples_players_together(
        self,
    ):
        rows = [
            {
                "player": str(i),
                "group": "track1",
                "reference": 123.0,
                "current_rmse": x,
                "diverse_rmse": x,
                "winner_standard_rmse": x,
                "tuned_rmse": y,
                "current_repeat_sd": 0.0,
                "tuned_repeat_sd": 1.0,
            }
            for i, (x, y) in enumerate([(3.0, 2.0), (4.0, 5.0)])
        ]
        self.assertEqual(
            [row["elo_saved"] for row in search.comparisons(rows)], [1.0, -1.0]
        )
        change = search.paired_differences(rows)[0]
        self.assertAlmostEqual(change["change"], np.sqrt(14.5) - np.sqrt(12.5))
        self.assertEqual((change["low"], change["high"]), (-1.0, 1.0))
        with self.assertRaisesRegex(ValueError, "paired colors"):
            search.reserved_elo(None, np.array([[[1, 0, 0], [0, 0, 2]]]))
