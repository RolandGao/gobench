"""Offline comparison against exact equal-exposure Elo targets. No model calls."""

from __future__ import annotations

import argparse
import csv
import re
from pathlib import Path

import numpy as np

import arena
from analysis import matchmaking_ablation as replay
from gobench.pool_elo import SCALE, Ladder, ProfileModel, logistic

SCENARIOS = (
    "elo",
    "flat",
    "matchups",
    "cyclic",
    "lapses",
    "mixed",
    "blind_spot",
    "mild",
)


def reference():
    """Fit the actual KataGo ladder without any LLM observations."""
    history = replay.load_history(arena._Arena.LOG_ROOT)
    fit = replay.fit_grouped(
        replay.grouped_data(
            history.players, history.matchups, history.totals, history.scores
        )
    )
    names = sorted(arena._NO_MULTI_PLAYOUT_PLAYER_POOL, key=fit.ratings.get)
    return names, *freeze(fit, names)


def freeze(fit, names):
    """Make a ladder and its prior covariance in the same opponent order."""
    ladder = Ladder(
        [fit.ratings[n] for n in names],
        [fit.color.baseline_ratings[n] for n in names],
        fit.color.nodes,
        fit.color.coefficients,
        (
            arena.CONFIG.active_player_prior_elo_mean,
            arena.CONFIG.active_player_prior_elo_sd,
        ),
    )

    # Keep the historical uncertainty when the conventional scheduler picks
    # opponents. Index 0 is the new player. Give the anchor a fixed zero row.
    anchor = arena._Arena.ANCHOR
    positions = [0 if name == anchor else fit.positions[name] for name in names]
    positions.extend(range(len(fit.positions), len(fit.covariance)))
    covariance = np.zeros((1 + len(positions), 1 + len(positions)))
    covariance[0, 0] = ladder.prior[1] ** 2
    covariance[1:, 1:] = fit.covariance[np.ix_(positions, positions)]
    if anchor in names:
        index = names.index(anchor) + 1
        covariance[index] = covariance[:, index] = 0
    return ladder, covariance


def population(ladder, scenario, strengths, rng):
    """Generate stable per-opponent score probabilities, independent of the policy."""
    level = np.asarray(strengths, dtype=float)[:, None]
    ratings = ladder.ratings
    shape = (len(level), len(ratings))
    gap = level - ratings
    floor = loss = np.zeros_like(level)
    if scenario == "mild":
        gap *= 0.85
    if scenario in {"flat", "mixed"}:
        gap *= rng.uniform(0.4, 0.7, (len(level), 1))
    if scenario in {"matchups", "mixed"}:
        gap += rng.normal(0, 185 if scenario == "matchups" else 115, shape)
    if scenario in {"cyclic", "mixed"}:
        # Nearby opponents can be highly favorable or unfavorable because of
        # their styles. Rotate the winning relation for each tested player.
        roles = np.arange(len(ratings)) % 3
        style = rng.integers(3, size=(len(level), 1))
        offset = np.array([0.0, 1.0, -1.0])[(style - roles) % 3]
        gap += offset * (300 if scenario == "cyclic" else 140)
    if scenario in {"lapses", "mixed"}:
        rates = rng.uniform(0.04, 0.13, (len(level), 1))
        if scenario == "mixed":
            rates *= 0.45
        floor = np.where(rng.random((len(level), 1)) < 0.5, rates, 0.0)
        loss = rates - floor
    if scenario == "blind_spot":
        # A whole contiguous band of the ladder is unexpectedly hard.
        center = level + rng.uniform(-750.0, 0.0, (len(level), 1))
        gap -= 650.0 * (abs(ratings - center) <= 225)
    adv = ladder.advantage(level)
    probs = np.stack([logistic(gap + adv), logistic(gap - adv)], axis=-1)
    return floor[..., None] + (1 - floor - loss)[..., None] * probs


def fit_observed(ladder, chosen, scores):
    """GoBench's conditional rating, with opponents held fixed, in parallel."""
    mu, sd = ladder.prior
    # Each row consists of complete color-swapped pairs.
    prior = 1 / (2 * sd**2 * SCALE)

    def solve(opp, color):
        low = np.minimum(mu, opp.min(axis=1)) - 5000.0
        high = np.maximum(mu, opp.max(axis=1)) + 5000.0
        for _ in range(31):
            x = (low + high) / 2
            delta = x[:, None] - opp
            p = (logistic(delta + color) + logistic(delta - color)) / 2
            below = p.sum(1) + prior * (x - mu) < scores / 2
            low = np.where(below, x, low)
            high = np.where(below, high, x)
        return (low + high) / 2

    baseline = solve(ladder.baselines[chosen], 0)
    adv = ladder.advantage(baseline[:, None])
    played_adv = np.take_along_axis(adv, chosen, axis=1)
    rating = solve(ladder.ratings[chosen], played_adv)
    return rating, baseline, adv


def conventional_gains(ladder, prior_cov, rating, baseline, chosen, points, diverse):
    """Batch equivalent of _fit_active + information_gain_matrix for one LLM.

    Keep the historical joint covariance, including uncertainty in the color
    curve. Use the Woodbury identity on just the games played by this subject.
    """
    batch, pairs = chosen.shape
    size = len(ladder.ratings)
    colors = len(ladder.nodes)
    x = (baseline[:, None] + ladder.baselines) / 2
    features = np.stack(
        [np.interp(x, ladder.nodes, col) for col in np.eye(colors)], axis=-1
    )
    adv = features @ ladder.coefficients
    rows = np.arange(batch)[:, None]

    def information(gap):
        prob = logistic(gap)
        return SCALE**2 * prob * (1 - prob)

    if pairs:
        # Each row of X contrasts the active player with its opponent, plus
        # or minus the color basis. Compute X C without materializing X.
        opp = np.repeat(chosen, 2, axis=1)
        signs = np.tile([1.0, -1.0], pairs)
        f = features[rows, opp] * signs[None, :, None]
        gap = rating[:, None] - ladder.ratings[opp] + adv[rows, opp] * signs
        cross = prior_cov[0] - prior_cov[opp + 1] + f @ prior_cov[-colors:]
        gram = (
            cross[:, :, :1]
            - np.take_along_axis(cross, opp[:, None, :] + 1, axis=2)
            + cross[:, :, -colors:] @ f.swapaxes(1, 2)
        )
        diag = np.arange(2 * pairs)
        gram[:, diag, diag] += 1 / np.maximum(information(gap), 1e-30)
        cov = prior_cov - (cross.swapaxes(1, 2) @ np.linalg.inv(gram)) @ cross
    else:
        cov = np.broadcast_to(prior_cov, (batch, *prior_cov.shape))
    var = cov[:, 0, :1]
    target = rating
    if diverse and pairs:
        target = np.array(
            [
                arena._placement_elo(r, sd, 2 * pairs, y)
                for r, sd, y in zip(rating, np.sqrt(var[:, 0]), points)
            ]
        )
    gap = target[:, None] - ladder.ratings
    wb, ww = information(gap + adv), information(gap - adv)
    # Variances of D = player - opponent and F = color advantage. Update
    # the player's variance after adding each of the two candidate games.
    player_opp = cov[:, 0, 1 : size + 1]
    pd = var - player_opp
    pf = (features * cov[:, :1, -colors:]).sum(2)
    dd = var + np.diagonal(cov, axis1=1, axis2=2)[:, 1 : size + 1] - 2 * player_opp
    df = pf - (features * cov[:, 1 : size + 1, -colors:]).sum(2)
    ff = (features * (features @ cov[:, -colors:, -colors:])).sum(2)
    beta = wb / (1 + wb * (dd + ff + 2 * df))
    black = beta * (pd + pf) ** 2
    gamma = ww / (1 + ww * (dd + ff - 2 * df - beta * (dd - ff) ** 2))
    white = gamma * (pd - pf - beta * (pd + pf) * (dd - ff)) ** 2
    return np.sqrt(var) - np.sqrt(np.maximum(0, var - black - white))


def run_batch(model, prior_cov, profiles, dice, uniform, policy, checkpoints):
    """Common random numbers couple policies without exposing profile data."""
    ladder = model.ladder
    batch, pairs, _ = dice.shape
    rows = np.arange(batch)
    post = model.start(batch)
    picked = np.empty((batch, pairs), dtype=int)
    points = np.zeros(batch)
    rating = baseline = np.full(batch, ladder.prior[0])
    for i in range(pairs):
        if policy == "pool":
            opponent = post.next_opponent()
        elif policy == "uniform":
            # One random draw from each stratum of the rating-sorted roster.
            opponent = uniform[:, i]
        else:
            gain = conventional_gains(
                ladder,
                prior_cov,
                rating,
                baseline,
                picked[:, :i],
                points,
                policy == "diverse",
            )
            if policy == "diverse":
                gain = arena._rematch_gain(gain, post.games)
            opponent = gain.argmax(1)
        picked[:, i] = opponent
        # Small draw probability preserves the specified expected score.
        p = profiles[rows, opponent]
        half_draw = 0.06 * p * (1 - p)
        y = 0.5 * (
            (dice[:, i] < p - half_draw).sum(1) + (dice[:, i] < p + half_draw).sum(1)
        )
        post.observe(opponent, y)
        points += y
        n = 2 * (i + 1)
        if policy in {"current", "diverse"} or n in checkpoints:
            rating, baseline, _ = fit_observed(ladder, picked[:, : i + 1], points)
        if n in checkpoints:
            yield n, "sample", rating
            yield n, "pool", post.estimate()
            if policy == "uniform":
                yield n, "direct", ladder.elo(points / n)


def metrics(errors):
    """Rows are different latent models, columns are independent repeats."""
    within = errors.var(1, ddof=1).mean()
    mse = np.mean(errors**2)
    return {
        "rmse": np.sqrt(mse),
        "repeat_sd": np.sqrt(within),
        "mean_error": errors.mean(),
        "mae": np.abs(errors).mean(),
        "over150_pct": 100 * np.mean(np.abs(errors) >= 150),
    }


def check_archive(model, names, root):
    """Score next-pair forecasts on the actual schedules of Track 1 API runs.

    Score the motivating Astra 6.3 High runs separately. Use the same current
    prior across runs, even when an older run had a different placement prior.
    """
    ladder = model.ladder
    forecasts = []
    count = 0
    for path in sorted(root.glob("*/results.csv")):
        name = path.parent.name
        if not re.search(r"api-multi[0-9]*$", name):
            continue
        with path.open(newline="") as source:
            games = sorted(csv.DictReader(source), key=lambda g: int(g["game"]))
        if len(games) < 14:
            continue
        if len(games) % 2:
            raise ValueError(f"incomplete pair in {path}")
        post = model.start()
        chosen = []
        rating = np.array([ladder.prior[0]])
        adv = ladder.advantage(rating[:, None])
        for first, second in zip(games[::2], games[1::2]):
            if second["black"] == name:
                first, second = second, first
            if not (
                first["black"] == second["white"] == name
                and first["white"] == second["black"]
            ):
                raise ValueError(f"expected color-swapped games in {path}")
            opponent = names.index(first["white"])
            points = float(first["score_black"]) + 1 - float(second["score_black"])
            current = ladder.expected(rating[:, None], adv)[0, opponent]
            pool = post.expected_scores()[0, opponent]
            if not name.startswith("gpt6.3-astra-high-"):
                forecasts.append((points / 2, current, pool))
            chosen.append(opponent)
            post.observe(opponent, points)
            rating, _, adv = fit_observed(
                ladder, np.array([chosen]), post.points.sum(1)
            )
        if name.startswith("gpt6.3-astra-high-"):
            print(
                f"{name}  fixed ladder {rating[0]:.1f}  pool {post.estimate()[0]:.1f}"
            )
        else:
            count += 1
    if not forecasts:
        raise ValueError("no eligible Track 1 runs")
    actual, current, pool = np.array(forecasts).T
    print(f"Other Track 1 runs {count}, games {2 * len(actual)}")
    for label, prediction in (("current", current), ("pool", pool)):
        p = np.clip(prediction, 1e-12, 1 - 1e-12)
        loss = -np.mean(actual * np.log(p) + (1 - actual) * np.log1p(-p))
        mse = np.mean((actual - p) ** 2)
        print(f"{label}  log loss {loss:.4f}  pair score MSE {mse:.4f}")


def evaluate(
    model,
    prior_cov,
    profiles,
    repeats,
    games,
    seed,
    batch_size=64,
    policies=("current", "diverse", "uniform", "pool"),
):
    pairs = games // 2
    truth = model.ladder.elo(profiles.mean(axis=(1, 2)))
    rng = np.random.default_rng(seed)
    total = len(profiles) * repeats
    dice = rng.random((total, pairs, 2))
    offsets = (np.arange(pairs)[None, :] + rng.random((total, pairs))) / pairs
    uniform = (offsets * len(model.ladder.ratings)).astype(int)
    uniform = np.take_along_axis(uniform, rng.random(uniform.shape).argsort(1), axis=1)
    checkpoints = {n for n in (10, 20, 24, 30, games) if n <= games}
    result = {}
    for start in range(0, total, batch_size):
        sl = slice(start, min(start + batch_size, total))
        targets = np.arange(sl.start, sl.stop) // repeats
        for policy in policies:
            for n, estimator, estimate in run_batch(
                model,
                prior_cov,
                profiles[targets],
                dice[sl],
                uniform[sl],
                policy,
                checkpoints,
            ):
                key = n, policy, estimator
                if key not in result:
                    result[key] = np.empty(total)
                result[key][sl] = estimate - truth[targets]
    return {key: err.reshape(len(profiles), repeats) for key, err in result.items()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--players", type=int, default=40)
    parser.add_argument("--repeats", type=int, default=16)
    parser.add_argument("--games", type=int, default=30)
    parser.add_argument("--seed", type=int, default=1729)
    parser.add_argument(
        "--version",
        type=int,
        choices=(1, 2),
        default=1,
        help="full-pool algorithm version for simulations or archive checks",
    )
    parser.add_argument(
        "--pool-only",
        action="store_true",
        help="skip the other schedules when comparing pool versions",
    )
    parser.add_argument("--scenarios", nargs="+", choices=SCENARIOS, default=SCENARIOS)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--archive-check",
        action="store_true",
        help="only check forecasts on recorded Track 1 schedules",
    )
    args = parser.parse_args(argv)
    if args.players < 2 or args.repeats < 2 or args.games < 2 or args.games % 2:
        parser.error("need >=2 players, >=2 repeats and a positive even game count")
    names, ladder, prior_cov = reference()
    model = ProfileModel(ladder, version=args.version)
    if args.archive_check:
        return check_archive(model, names, arena._Arena.LOG_ROOT)
    strengths = np.linspace(200.0, 4100.0, args.players)
    rows = []

    def record(name, result):
        for (n, policy, estimator), err in result.items():
            summary = metrics(err)
            rows.append(
                dict(
                    scenario=name,
                    games=n,
                    schedule=policy,
                    estimate=estimator,
                    **summary,
                )
            )
            if n == args.games:
                print(
                    f"{name:12} {policy:9} {estimator:7} "
                    f"RMSE {summary['rmse']:6.1f}  SD {summary['repeat_sd']:6.1f}  "
                    f"MAE {summary['mae']:6.1f}",
                    flush=True,
                )

    combined = {}
    for name in args.scenarios:
        seed = args.seed + 2 * SCENARIOS.index(name)
        profiles = population(ladder, name, strengths, np.random.default_rng(seed))
        result = evaluate(
            model,
            prior_cov,
            profiles,
            args.repeats,
            args.games,
            seed + 1,
            policies=("pool",)
            if args.pool_only
            else ("current", "diverse", "uniform", "pool"),
        )
        for key, err in result.items():
            combined.setdefault(key, []).append(err)
        record(name, result)
    if len(args.scenarios) > 1:
        record("all", {key: np.concatenate(parts) for key, parts in combined.items()})
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", newline="") as out:
            writer = csv.DictWriter(out, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)


if __name__ == "__main__":
    main()
