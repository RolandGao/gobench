"""Cold-start matchmaking tests. No engines or API clients are started."""

import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import arena
from analysis import matchmaking_ablation as ablation


class DiverseOpponentTests(unittest.TestCase):
    def test_placement_only_moves_during_an_unbroken_sweep(self):
        for games, points, target in (
            (0, 0, 2000),
            (2, 2, 2100),
            (2, 0, 1900),
            (4, 4, 2200),
            (4, 0, 1800),
            (4, 0.5, 2000),
            (4, 3.5, 2000),
            (10, 5, 2000),
        ):
            with self.subTest(games=games, points=points):
                self.assertEqual(arena._placement_elo(2000, 400, games, points), target)

    @staticmethod
    def game(black, white, score):
        return SimpleNamespace(black=black, white=white, score_black=score)

    def pick(self, ratings, past=(), done=(), *, diverse=True):
        run = object.__new__(arena._ArenaRun)
        run.info_names = ("subject",)
        run.pool = list(ratings)
        run.elos = dict(ratings)
        run.color = None
        run.done = done
        run._history_reference = lambda: (None, past, None, None)
        positions = {name: i for i, name in enumerate(run.pool)}
        cov = arena.np.diag([400**2] + [10**2] * (len(run.pool) - 1)).tolist()
        run._fit_active = lambda: (cov, positions)
        with mock.patch.object(arena._State, "katago_mode", False):
            gains = run.latest_gains(diversify_for="subject" if diverse else None)
        self.assertEqual(run.elos, ratings)
        self.assertEqual(gains, list(map(list, zip(*gains))))
        games = arena.schedule_batch(
            done,
            run.pool,
            gains,
            batch_number=3,
            active_players=run.info_names,
            scheduled_active_players=run.info_names,
        )
        first, second = games
        self.assertEqual((first.black, first.white), (second.white, second.black))
        return first.white

    def test_score_uses_both_colors_and_only_the_active_players_games(self):
        sweep = [self.game("subject", "old", 1), self.game("old", "subject", 0)]
        other = [self.game("other", "high", 0)]
        ratings = {"subject": 2000, "near": 2000, "high": 2100}
        self.assertEqual(self.pick(ratings, other, sweep), "high")
        self.assertEqual(self.pick(ratings, sweep, other), "high")
        self.assertEqual(self.pick(ratings, other, sweep, diverse=False), "near")
        self.assertEqual(self.pick(ratings, done=sweep + sweep), "high")

    def test_discount_works_across_resume_and_keeps_sparse_pools_playable(self):
        split = [self.game("subject", "near", 1), self.game("near", "subject", 1)]
        ratings = {"subject": 2000, "near": 2000, "fresh": 2040}
        self.assertEqual(self.pick(ratings, done=split, diverse=False), "near")
        self.assertEqual(self.pick(ratings, done=split), "fresh")
        self.assertEqual(self.pick(ratings, past=split), "fresh")
        self.assertEqual(self.pick(dict(ratings, fresh=3000), done=split), "near")
        del ratings["fresh"]
        self.assertEqual(self.pick(ratings, done=split * 10), "near")

    def test_policy_round_trip_and_legacy_default(self):
        subject = "gpt6.3-astra-high-api-multi"
        opp = arena._Arena.ANCHOR
        run = object.__new__(arena._ArenaRun)
        run.names = [subject, opp]
        run.past = []
        for diverse in (False, True):
            for threshold in (None, 100):
                config = replace(
                    arena.CONFIG,
                    active_players=(subject,),
                    opponent_players=(opp,),
                    llm_diverse_opponents=diverse,
                    llm_sampling_ci_half_width=threshold,
                )
                with mock.patch.multiple(
                    arena._State, config=config, katago_mode=False
                ):
                    run._prepare_matchmaking()
                self.assertEqual("paired_selection" in run.policy, diverse)
                meta = {
                    "arena_log_schema_version": 4,
                    "arena_players": run.names,
                    "active_players": [subject],
                    "opponent_players": [opp],
                    "batch_policy": run.policy,
                    "total_games": 30,
                    "katago_backend": "cpu",
                    "past_run_dirs": [],
                    "active_player_prior_elo_mean": 2000,
                    "active_player_prior_elo_sd": 1000,
                }
                resumed = arena._config_from_metadata(meta)
                self.assertEqual(resumed.llm_diverse_opponents, diverse)
                self.assertEqual(resumed.llm_sampling_ci_half_width, threshold)
                invalid = dict(run.policy, paired_selection="unknown")
                with self.assertRaisesRegex(arena.ArenaError, "paired_selection"):
                    arena._config_from_metadata(dict(meta, batch_policy=invalid))
                with self.assertRaisesRegex(arena.ArenaError, "batch_policy"):
                    arena._validate_named_extension(meta, {"batch_policy": invalid})

    def test_opt_in_does_not_change_budget_or_apply_to_saved_runs(self):
        with (
            mock.patch.object(arena, "_configure") as configure,
            mock.patch.object(arena, "run_arena", return_value=Path("test")),
            mock.patch("builtins.print"),
        ):
            self.assertEqual(arena.main(["--diverse-opponents", "-n", "30"]), 0)
        configure.assert_called_once_with(
            replace(arena.CONFIG, llm_diverse_opponents=True, total_games=30)
        )
        for option in (["--resume", "saved"], ["--summary"]):
            with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
                arena.main(["--diverse-opponents", *option])

    def test_offline_replay_uses_the_same_placement_and_discount(self):
        fit = SimpleNamespace(
            positions={"subject": 0},
            ratings={"subject": 2000},
            covariance=arena.np.array([[400**2]]),
        )
        with mock.patch.object(
            ablation, "matchmaking_gains", return_value=[10.0, 9.5]
        ) as gains:
            selected = ablation.choose_opponent(
                "subject",
                ["repeat", "fresh"],
                fit,
                None,
                "diverse_information_gain",
                games_played=2,
                opponent_pair_counts={"repeat": 1},
                points=2,
            )
        self.assertEqual(gains.call_args.kwargs["player_rating"], 2100)
        self.assertEqual(selected, "fresh")

    def test_offline_prior_is_explicit_and_legacy_default_is_preserved(self):
        for extra, expected in (
            ([], ablation.NEW_PLAYER_PRIOR),
            (
                ["--arena-prior"],
                (
                    arena.CONFIG.active_player_prior_elo_mean,
                    arena.CONFIG.active_player_prior_elo_sd,
                ),
            ),
        ):
            with (
                mock.patch.object(ablation, "load_history"),
                mock.patch.object(
                    ablation, "run_ablation", return_value=(None, [])
                ) as run,
                mock.patch.object(ablation, "format_tables", return_value=("", "")),
                mock.patch("builtins.print"),
            ):
                self.assertEqual(ablation.main(extra), 0)
                self.assertEqual(run.call_args.kwargs["prior"], expected)

    def test_long_run_sampled_batch_retains_the_original_gains(self):
        config = replace(arena.CONFIG, llm_diverse_opponents=True)
        bot = config.active_players[0]
        for sampled in (0, 4):
            run = object.__new__(arena._ArenaRun)
            run._sampling_pair_count = mock.Mock(return_value=sampled)
            run.latest_gains = mock.Mock(return_value=[[0, 1], [1, 0]])
            run.batch, run.next_game_number = 0, 1
            run.temp_dir = Path("test")
            run.pool, run.done = [bot, "opponent"], []
            run.log, run.bots, run.futures = mock.Mock(), {}, {}
            run.execution_options = dict
            executor = mock.Mock()
            with mock.patch.object(arena._State, "config", config):
                run.submit_new(executor, bot)
            run.latest_gains.assert_called_once_with(
                diversify_for=None if sampled else bot
            )
            self.assertEqual(len(executor.submit.call_args.args[1]), 2 * (sampled or 1))


if __name__ == "__main__":
    unittest.main()
