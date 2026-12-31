"""Full-pool Elo, offline benchmark parity and paid-game-free arena runs."""

import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

import numpy as np

import arena
from analysis import pool_elo as study
from gobench.pool_elo import GAMES_PER_OPPONENT, Ladder, ProfileModel


def ladder(size=51):
    ratings = np.linspace(100, 4100, size)
    return Ladder(
        ratings, ratings * 0.97, [100, 2000, 4000], [-112, 25, -40], (2000.0, 1000.0)
    )


class PoolModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ladder = ladder()
        cls.model = ProfileModel(cls.ladder)

    def test_target_matches_million_game_regularized_logit_fit(self):
        # A small uneven ladder, with a worse score against the weaker opponent.
        ref = Ladder(
            [500, 560, 3800], [450, 530, 3800], [0, 3000], [-100, 45], (2000, 1000)
        )
        profile = np.array([[0.15, 0.25], [0.9, 0.8], [0.3, 0.35]])
        totals = np.full(profile.size, GAMES_PER_OPPONENT / 2)
        scores = profile.ravel() * totals

        def fit(offsets):
            return arena._fit_logit(
                np.ones((len(totals), 1)),
                scores,
                totals,
                np.array([2000.0]),
                np.array([2000.0]),
                np.array([1e-6]),
                offsets,
            )[0]

        base = fit(-np.repeat(ref.baselines, 2))
        expected = fit(
            -np.repeat(ref.ratings, 2)
            + np.repeat(ref.advantage(base), 2) * np.tile([1, -1], 3)
        )
        self.assertAlmostEqual(ref.elo(profile.mean()), expected, delta=0.01)
        self.assertTrue(np.all(np.diff(ref.elo(np.linspace(0, 1, 1001))) > 0))
        self.assertTrue(np.isfinite(ref.elo([0, 1])).all())

    def test_strength_is_unknown_and_pair_results_move_search(self):
        post = self.model.start(2)
        initial = post.next_opponent()
        self.assertEqual(initial[0], initial[1])
        post.observe(initial, [0, 2])
        low, high = post.next_opponent()
        self.assertLess(low, initial[0])
        self.assertGreater(high, initial[1])
        self.assertLess(post.estimate()[0], post.estimate()[1])

    def test_persistent_reversals_and_equal_target_weights_after_rematches(self):
        post = self.model.start()
        for _ in range(5):
            post.observe(23, 0)
            post.observe(26, 2)
        post.observe(25, 0.5)
        predictions = post.expected_scores()[0]
        self.assertGreater(predictions[26], predictions[23])
        self.assertAlmostEqual(predictions.mean(), (post.weights * post.score).sum())
        self.assertEqual(post.games.sum(), 22)
        self.assertTrue(np.all(post.gains() >= 0))
        for opp, score in [(-1, 1), (51, 1), (0, 2.5), (0, 0.3), (0, np.nan)]:
            with self.assertRaises(ValueError):
                post.observe(opp, score)

    def test_fractional_draws_order_and_batching(self):
        observations = [(20, 0.5), (10, 2), (20, 1.5), (21, 0)]
        batch = self.model.start(2)
        scalar = self.model.start()
        for (i, y), (j, z) in zip(observations, reversed(observations)):
            batch.observe([i, j], [y, z])
            scalar.observe(i, y)
        for row in range(2):
            for fn in ("gains", "estimate", "expected_scores"):
                np.testing.assert_allclose(
                    getattr(batch, fn)()[row], getattr(scalar, fn)()[0], atol=1e-7
                )

    def test_gain_agrees_with_explicit_three_outcome_lookahead(self):
        post = self.model.start()
        post.observe(23, 1)
        gains = post.gains()[0]
        for opp in (20, 23, 26):
            # Include a rematch. Integrate the beta-binomial predictive law
            # independently and recompute the estimate for each outcome.
            precision = self.model.precision
            a = precision * self.model.means[:, opp] + post.points[0, opp]
            n = precision + post.games[0, opp]
            b = n - a
            mass = np.stack([b * (b + 1), 2 * a * b, a * (a + 1)]) / (n * (n + 1))
            probs = mass @ post.weights[0]
            self.assertAlmostEqual(probs.sum(), 1)
            next_post = self.model.start(3)
            next_post.observe(23, 1)
            next_post.observe(opp, [0, 1, 2])
            expected = probs @ (next_post.estimate() - post.estimate()[0]) ** 2
            self.assertAlmostEqual(gains[opp] / expected, 1, delta=0.005)


class SimulationTests(unittest.TestCase):
    def test_current_policy_matches_live_information_gain_and_conditional_fit(self):
        ref = ladder(5)
        names = ["subject", "a", "b", "c", "d", "e"]
        pos = {n: i for i, n in enumerate(names)}
        color = arena.ColorAdvantageModel(
            tuple(ref.nodes),
            tuple(ref.coefficients),
            dict(zip(names, [2000.0, *ref.baselines])),
        )
        ratings = dict(zip(names, [2000.0, *ref.ratings]))
        rng = np.random.default_rng(89)
        size = len(names) + len(ref.nodes)
        x = rng.normal(size=(size - 1, size - 1))
        cov = np.zeros((size, size))
        cov[1:, 1:] = x @ x.T * 30 + np.eye(size - 1) * 15
        cov[0, 0] = 1000**2
        chosen = np.array([[1, 2, 1, 3]])
        games = []
        for idx, pair in zip(chosen[0], [(1, 0.5), (0, 0), (1, 1), (0, 1)]):
            name = names[idx + 1]
            games.extend(
                [
                    SimpleNamespace(black="subject", white=name, score_black=pair[0]),
                    SimpleNamespace(
                        black=name, white="subject", score_black=1 - pair[1]
                    ),
                ]
            )
        points = np.array([4.5])
        with mock.patch.object(arena, "_rating_prior", return_value=ref.prior):
            elos, fitted = arena.fit_free_ratings(games, ["subject"], ratings, color)
        rating, baseline, _ = study.fit_observed(ref, chosen, points)
        self.assertAlmostEqual(elos["subject"], rating[0], delta=0.002)
        self.assertAlmostEqual(
            fitted.baseline_ratings["subject"], baseline[0], delta=0.002
        )
        info = arena._rating_information(games, pos, elos, fitted)
        posterior_cov = np.linalg.inv(np.linalg.inv(cov) + info)
        gains = arena.information_gain_matrix(
            names,
            elos,
            posterior_cov.tolist(),
            pos,
            color_advantage=fitted,
            active_players=["subject"],
            active_pairs_only=True,
        )
        actual = study.conventional_gains(
            ref, cov, rating, baseline, chosen, points, False
        )
        np.testing.assert_allclose(
            actual[0] * 2 * arena._Arena.CONFIDENCE_Z, gains[0][1:], rtol=0.00002
        )

    def test_stable_profile_and_distinct_noise_and_bias_metrics(self):
        ref = ladder(7)
        for scenario in study.SCENARIOS:
            p = study.population(ref, scenario, [1000, 3000], np.random.default_rng(27))
            self.assertEqual(p.shape, (2, 7, 2))
            self.assertTrue(((0 <= p) & (p <= 1)).all())
        metrics = study.metrics(np.array([[200, 200], [-200, -200]]))
        self.assertEqual(metrics["repeat_sd"], 0)
        self.assertEqual(metrics["rmse"], 200)
        self.assertEqual(metrics["mean_error"], 0)
        self.assertEqual(metrics["over150_pct"], 100)

    def test_same_seed_reproduces_even_with_other_batch_sizes(self):
        ref = ladder(7)
        profiles = study.population(
            ref, "cyclic", [1200, 3000], np.random.default_rng(5)
        )
        model = ProfileModel(ref)
        cov = np.diag([1e6, *[150.0] * 10])
        a = study.evaluate(
            model, cov, profiles, repeats=3, games=6, seed=44, batch_size=6
        )
        b = study.evaluate(
            model, cov, profiles, repeats=3, games=6, seed=44, batch_size=2
        )
        for key in a:
            np.testing.assert_allclose(a[key], b[key], atol=1e-7)


class PoolArenaTests(unittest.TestCase):
    def test_live_scheduler_matches_simulation_with_history_and_multiple_players(self):
        run = object.__new__(arena._ArenaRun)
        run.info_names = ["other", "player"]
        run.pool_model = ProfileModel(ladder(7))
        run.pool_names = [f"bot{i}" for i in range(7)]
        run.pool = run.info_names + run.pool_names

        def game(black, white, score):
            return SimpleNamespace(black=black, white=white, score_black=score)

        past = [game("player", "bot3", 1), game("bot3", "player", 0)]
        run._history_reference = lambda: (None, past, None, None)
        run.done = [
            game("bot2", "other", 1),
            game("other", "bot2", 0),
            game("bot4", "player", 0.5),
            game("player", "bot4", 0),
        ]
        simulated = run.pool_model.start()
        simulated.observe(3, 2)
        simulated.observe(4, 0.5)
        gains = run._pool_gains("player")
        np.testing.assert_allclose(gains[1, 2:], simulated.gains()[0])
        slate = arena.schedule_batch(
            run.done,
            run.pool,
            gains,
            batch_number=3,
            active_players=run.info_names,
            scheduled_active_players=["player"],
        )
        self.assertEqual(slate[0].white, run.pool_names[simulated.next_opponent()[0]])
        run.done.pop()
        with self.assertRaisesRegex(arena.ArenaError, "paired games"):
            run._pool_gains("player")

    def test_new_run_and_resume_use_frozen_roster_and_paired_games(self):
        self.check_run_and_resume(1)

    def test_v2_restarts_with_its_own_policy(self):
        self.check_run_and_resume(2)

    def check_run_and_resume(self, version):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(
            mock.patch.multiple(
                arena._Arena,
                ROOT=root,
                LOG_ROOT=root / "log",
                UNTRACKED_LOG_ROOT=root / "untracked_log",
            )
        )
        name = "gpt5.6-sol-high-api-multi"
        config = replace(
            arena.CONFIG,
            active_players=(name,),
            opponent_players=(arena._Arena.ANCHOR,),
            past_run_names=(),
            ignore_players=(),
            llm_pool_elo=True,
            llm_pool_elo_version=version,
            total_games=4,
            batch_games=2,
            llm_sampling_ci_half_width=9999.0,
        )
        state = SimpleNamespace(
            **{k: v for k, v in vars(arena._State).items() if not k.startswith("__")}
        )
        slates = []

        def play(slate, *args, **kwargs):
            self.assertEqual(len(slate), 2)
            first, second = slate
            self.assertEqual((first.black, first.white), (second.white, second.black))
            slates.append(slate)
            return [
                arena.GameRecord(
                    g.number,
                    g.batch,
                    g.black,
                    g.white,
                    "B+R",
                    "B",
                    g.black,
                    1.0,
                    "resignation",
                    (),
                    "test",
                    "",
                )
                for g in slate
            ]

        with (
            mock.patch.object(arena, "_State", state),
            mock.patch.object(arena, "play_batch", side_effect=play),
            mock.patch.object(arena, "_progress_logger", return_value=lambda *_: None),
        ):
            arena._configure(config)
            run = arena.run_arena()
            self.assertEqual(len(slates), 2)
            self.assertIn("## Full-pool Elo", (run / "report.txt").read_text())
            meta, saved = arena._read_run_config(run)
            self.assertTrue(saved.llm_pool_elo)
            self.assertEqual(saved.llm_pool_elo_version, version)
            self.assertEqual(
                meta["batch_policy"]["paired_selection"], f"pool_elo_v{version}"
            )
            self.assertIsNone(saved.llm_sampling_ci_half_width)
            self.assertEqual(meta["pool_elo"][name]["games"], 4)
            self.assertEqual(
                list(meta["pool_elo"][name]["opponent_scores"]), [arena._Arena.ANCHOR]
            )
            frozen = meta["pool_elo_reference"]
            # A recalibration of the history in a later process cannot change
            # the saved calibration for this target.
            original = arena._ArenaRun._history_reference

            def changed_history(instance):
                snap, *other = original(instance)
                return (
                    replace(snap, ratings={**snap.ratings, arena._Arena.ANCHOR: 125.0}),
                    *other,
                )

            with (
                mock.patch("builtins.print"),
                mock.patch.object(
                    arena._ArenaRun, "_history_reference", changed_history
                ),
            ):
                self.assertEqual(arena.main(["--resume", name, "-n", "6"]), 0)
            self.assertEqual(len(slates), 3)
            extended = json.loads((run / "run.json").read_text())
            self.assertEqual(extended["pool_elo_reference"], frozen)
            self.assertEqual(extended["pool_elo"][name]["games"], 6)
            self.assertIn("ratings", extended)
            post = ProfileModel(
                Ladder([0.0], [0.0], [0.0], [0.0], (2000.0, 1000.0)), version=version
            ).start()
            for _ in range(3):
                post.observe(0, 1)
            self.assertAlmostEqual(
                extended["pool_elo"][name]["elo"], post.estimate()[0]
            )
            with mock.patch("sys.stderr"):
                self.assertEqual(
                    arena.main(["--resume", name, "--sample-remaining"]), 1
                )

    def test_v2_cli_selects_its_saved_version(self):
        with (
            mock.patch.object(arena, "_configure") as configure,
            mock.patch.object(arena, "run_arena", return_value=Path("test")),
            mock.patch("builtins.print"),
        ):
            self.assertEqual(arena.main(["--pool-elo-v2", "-n", "30"]), 0)
        config = configure.call_args.args[0]
        self.assertTrue(config.llm_pool_elo)
        self.assertEqual(config.llm_pool_elo_version, 2)
        self.assertEqual(config.total_games, 30)
        self.assertIsNone(config.llm_sampling_ci_half_width)

    def test_option_is_exclusive_and_does_not_add_games(self):
        with (
            mock.patch.object(arena, "_configure") as configure,
            mock.patch.object(arena, "run_arena", return_value=Path("test")),
            mock.patch("builtins.print"),
        ):
            self.assertEqual(arena.main(["--pool-elo", "-n", "30"]), 0)
        configure.assert_called_once_with(
            replace(
                arena.CONFIG,
                llm_pool_elo=True,
                llm_sampling_ci_half_width=None,
                total_games=30,
            )
        )
        for option in (
            ["--summary"],
            ["--diverse-opponents"],
            ["--resume", "foo"],
            ["--pool-elo-v2"],
        ):
            with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
                arena.main(["--pool-elo", *option])
