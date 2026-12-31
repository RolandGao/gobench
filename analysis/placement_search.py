"""Tune 30-game matchmaking for full-history KataGo Elo with nested player splits."""

from __future__ import annotations

import argparse
import csv
import json
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, replace
from itertools import product
from pathlib import Path

import numpy as np

import arena
from analysis import matchmaking_ablation as replay
from analysis import pool_elo as study
from analysis import pool_holdout as holdout
from gobench.placement import Placement, Policy, local_responses

POLICIES = tuple(
    Policy(*params)
    for params in product(
        ("normal", "broad", "density"), (0.0, 1.0, 2.0), (0.0, 0.05, 0.15)
    )
)
ESTIMATORS = (
    "standard",
    "normal",
    "broad",
    "density",
    "normal_local",
    "broad_local",
    "density_local",
)


def exclude(history, blocked):
    """Exclude every match involving any outer test player, in either role."""
    keep = np.array([not blocked.intersection(pair) for pair in history.matchups])
    pairs = tuple(pair for pair, valid in zip(history.matchups, keep) if valid)
    return replace(
        history,
        players=tuple(p for p in history.players if p not in blocked),
        matchups=pairs,
        totals=history.totals[keep],
        scores=history.scores[keep],
        outcomes={key: history.outcomes[key] for key in pairs},
        games=int(history.totals[keep].sum()),
    )


def calibration(history, fit, names, prior):
    population = list(fit.ratings)
    pos = {name: i for i, name in enumerate(population)}
    ratings = np.array([fit.ratings[n] for n in population])
    bases = np.array([fit.color.baseline_ratings[n] for n in population])
    adv = np.interp(
        (bases[:, None] + bases) / 2, fit.color.nodes, fit.color.coefficients
    )
    total = np.zeros_like(adv)
    scores = np.zeros_like(adv)
    for (i, j), n, s in zip(history.matchups, history.totals, history.scores):
        if i in pos and j in pos:
            total[pos[i], pos[j]] = n
            scores[pos[i], pos[j]] = s
    offset, slope = local_responses(ratings, adv, total, scores)
    idx = [pos[n] for n in names]
    return Placement(
        ratings[idx],
        adv[idx, idx],
        offset[idx],
        slope[idx],
        np.delete(ratings, pos[arena._Arena.ANCHOR]),
        prior,
    )


def search_player(model, ladder, stream, available, policies=POLICIES):
    """Run all policies on matched decks. No reference rating enters this function."""
    repeats, _, pairs = stream.shape
    if np.minimum(available, pairs).sum() < pairs:
        raise ValueError("not enough color-swapped pairs for this replay")

    def outcome(i, runs, opp, visits):
        return stream[runs, opp, visits]

    return _run(model, ladder, repeats, pairs, available, policies, outcome)


def _run(model, ladder, repeats, pairs, available, policies, outcome):
    size = len(available)
    steps = len(policies)
    n = repeats * steps
    rows = np.arange(n)
    runs = rows % repeats
    priors = np.repeat(
        np.stack([model.priors[p.prior] for p in policies]), repeats, axis=0
    )
    slope = np.repeat([p.discrimination for p in policies], repeats)[:, None]
    discount = np.repeat([p.rematch for p in policies], repeats)[:, None]
    logp = np.zeros_like(priors)
    local = np.zeros_like(priors)
    used = np.zeros((n, size), dtype=int)
    chosen = np.empty((n, pairs), dtype=int)
    points = np.zeros(n)
    for i in range(pairs):
        centers = model.mean(logp + priors)
        gain = model.gains(centers, used, slope, discount)
        opp = np.where(used < available, gain, -np.inf).argmax(1)
        chosen[:, i] = opp
        y = outcome(i, runs, opp, used[rows, opp])
        used[rows, opp] += 1
        points += y
        logp += model.logprob[(2 * y).astype(int), opp]
        local += model.adjusted[(2 * y).astype(int), opp]
    rating, _, _ = study.fit_observed(ladder, chosen, points)
    estimates = [rating]
    for likelihood in [logp, local]:
        for name in ("normal", "broad", "density"):
            estimates.append(model.mean(likelihood + model.priors[name]))
    return np.stack(estimates).reshape(len(estimates), steps, repeats), used.reshape(
        steps, repeats, size
    )


def stress_test(history, selection, output):
    """Repeat the original synthetic benchmark on the all-player tuned policy."""
    fit = fit_all(history)
    names = sorted(arena._NO_MULTI_PLAYOUT_PLAYER_POOL, key=fit.ratings.get)
    ladder, _ = study.freeze(fit, names)
    model = calibration(history, fit, names, ladder.prior)
    _, winner, estimator = selection
    errors = {}
    for scenario in study.SCENARIOS:
        seed = 319027 + 2 * study.SCENARIOS.index(scenario)
        profiles = study.population(
            ladder,
            scenario,
            np.linspace(200.0, 4100.0, 128),
            np.random.default_rng(seed),
        )
        truth = ladder.elo(profiles.mean((1, 2)))
        dice = np.random.default_rng(seed + 1).random((128 * 32, 15, 2))

        def outcome(i, runs, opp, _visits, profiles=profiles, dice=dice):
            p = profiles[runs // 32, opp]
            delta = 0.06 * p * (1 - p)
            return 0.5 * (
                (dice[runs, i] < p - delta).sum(1) + (dice[runs, i] < p + delta).sum(1)
            )

        predictions, _ = _run(
            model,
            ladder,
            len(dice),
            15,
            np.full(len(names), 15),
            [POLICIES[winner]],
            outcome,
        )
        errors[scenario] = (
            predictions[[estimator, 0]].reshape(2, 128, 32) - truth[:, None]
        )
    errors["all"] = np.concatenate(list(errors.values()), axis=1)
    write(
        output / "synthetic.csv",
        [
            {"scenario": scenario, "estimator": name, **study.metrics(values[i])}
            for scenario, values in errors.items()
            for i, name in enumerate(("tuned", "standard"))
        ],
    )


def prepare(history, player, repeats, seed, reserve=False):
    fit = holdout.fit_without(history, player)
    opponents, counts = holdout.matchup_counts(
        history, player, arena._NO_MULTI_PLAYOUT_PLAYER_POOL, reserve
    )
    ladder, cov = study.freeze(fit, opponents)
    model = calibration(history, fit, opponents, ladder.prior)
    rng = np.random.default_rng(seed)
    scoring = counts
    if reserve:
        counts, scoring = holdout.split_reference(counts, rng)
    stream, available = holdout.decks(counts, repeats, 15, rng)
    return model, ladder, cov, stream, available, scoring


def reserved_elo(ladder, scoring):
    counts = scoring.sum(2)
    if np.any(counts[:, 0] != counts[:, 1]):
        raise ValueError("the reserved archive must have paired colors")
    chosen = np.repeat(np.arange(len(scoring)), counts[:, 0])[None, :]
    score = (scoring @ np.array([0.0, 0.5, 1.0])).sum()
    rating, _, _ = study.fit_observed(ladder, chosen, np.array([score]))
    return rating[0]


def fit_all(history):
    return replay.fit_grouped(
        replay.grouped_data(
            history.players, history.matchups, history.totals, history.scores
        )
    )


def train(task):
    history, excluded, repeats, seed, index = task
    data = exclude(history, excluded)
    ref = fit_all(data)
    mse = []
    for i, player in enumerate(data.players):
        if player == arena._Arena.ANCHOR:
            continue
        model, ladder, _, stream, available, _ = prepare(
            data, player, repeats, seed + i
        )
        predicted, _ = search_player(model, ladder, stream, available)
        mse.append(np.mean((predicted - ref.ratings[player]) ** 2, axis=-1))
    scores = np.sqrt(np.mean(mse, axis=0))
    print(f"Fold {index} tuning complete on {len(mse)} subjects", flush=True)
    return scores


def folds(history, n, seed):
    players = [p for p in history.players if p != arena._Arena.ANCHOR]
    np.random.default_rng(seed).shuffle(players)
    return [set(players[i::n]) for i in range(n)]


def write(path, rows):
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def tune(history, groups, repeats, seed, workers, output):
    tasks = [
        (history, g, repeats, seed + 1000 * i, i)
        for i, g in enumerate([*groups, set()])
    ]
    with ProcessPoolExecutor(max_workers=workers) as executor:
        errors = list(executor.map(train, tasks))
    values = np.stack(errors)
    rows = []
    for i, scores in enumerate(values):
        for k, name in enumerate(ESTIMATORS):
            for j, p in enumerate(POLICIES):
                rows.append(
                    {
                        "fold": i if i < len(groups) else "deployment",
                        "schedule": j,
                        "prior": p.prior,
                        "discrimination": p.discrimination,
                        "rematch": p.rematch,
                        "estimate": name,
                        "rmse": scores[k, j],
                    }
                )
    write(output / "tuning.csv", rows)
    _, policy, estimator = best(values[-1])
    (output / "selection.json").write_text(
        json.dumps(
            {
                "schedule": asdict(POLICIES[policy]),
                "estimator": ESTIMATORS[estimator],
                "training_players": len(history.players) - 1,
                "tuning_repeats": repeats,
            },
            indent=2,
        )
        + "\n"
    )
    return values


def best(scores):
    """Return the schedule-only optimum and the joint optimum on training data."""
    e, p = np.unravel_index(scores.argmin(), scores.shape)
    return int(scores[0].argmin()), int(p), int(e)


def comparisons(rows):
    """Include every player, even when the new policy increases that player's error."""
    table = []
    for row in rows:
        table.append(
            {
                "player": row["player"],
                "group": row["group"],
                "reference_elo": row["reference"],
                "current_rmse": row["current_rmse"],
                "diverse_rmse": row["diverse_rmse"],
                "new_schedule_standard_elo_rmse": row["winner_standard_rmse"],
                "tuned_rmse": row["tuned_rmse"],
                "elo_saved": row["current_rmse"] - row["tuned_rmse"],
                "current_repeat_sd": row["current_repeat_sd"],
                "tuned_repeat_sd": row["tuned_repeat_sd"],
            }
        )
    return table


def paired_differences(rows):
    """Paired bootstrap sensitivity to the mix of players in the archive."""
    rng = np.random.default_rng(718641)
    results = []
    for group in ("all", "track1", "extra"):
        data = [row for row in rows if group == "all" or row["group"] == group]
        if not data:
            continue
        sampled = rng.integers(len(data), size=(5000, len(data)))
        for method in ("current", "diverse", "winner_standard"):
            baseline = np.array([row[method + "_rmse"] for row in data])
            tuned = np.array([row["tuned_rmse"] for row in data])
            delta = np.sqrt((tuned[sampled] ** 2).mean(1)) - np.sqrt(
                (baseline[sampled] ** 2).mean(1)
            )
            lo, hi = np.quantile(delta, [0.025, 0.975])
            results.append(
                {
                    "group": group,
                    "baseline": method,
                    "change": np.sqrt(np.mean(tuned**2))
                    - np.sqrt(np.mean(baseline**2)),
                    "low": lo,
                    "high": hi,
                }
            )
    return results


def evaluate_one(history, player, original, repeats, seed, reserve, fold, selection):
    model, ladder, cov, stream, available, scoring = prepare(
        history, player, repeats, seed, reserve
    )
    target = reserved_elo(ladder, scoring) if reserve else original
    equal = holdout.equal_target(ladder, scoring)
    ordinary, winner, estimator = selection
    plans = [POLICIES[ordinary], POLICIES[winner]]
    predictions, counts = search_player(model, ladder, stream, available, plans)
    results = {
        "tuned_schedule": (predictions[0, 0], counts[0]),
        "tuned": (predictions[estimator, 1], counts[1]),
        "winner_standard": (predictions[0, 1], counts[1]),
    }
    for policy in ("current", "diverse"):
        values, used = [], []
        for i in range(0, repeats, 64):
            for _, _, predicted, visits in holdout.run_policy(
                ladder, cov, policy, stream[i : i + 64], available, {30}
            ):
                values.append(predicted)
                used.append(visits)
        results[policy] = (np.concatenate(values), np.concatenate(used))
    row = {
        "player": player,
        "group": "track1" if player in arena._NO_MULTI_PLAYOUT_PLAYER_POOL else "extra",
        "fold": fold,
        "reference": target,
        "equal_reference": equal,
        "schedule_choice": ordinary,
        "joint_choice": winner,
        "estimator": ESTIMATORS[estimator],
        "repeats": repeats,
    }
    for name, (values, used) in results.items():
        err = values - target
        row.update(
            {
                name + "_rmse": np.sqrt(np.mean(err**2)),
                name + "_equal_rmse": np.sqrt(np.mean((values - equal) ** 2)),
                name + "_bias": err.mean(),
                name + "_repeat_sd": values.std(ddof=1),
                name + "_mae": np.abs(err).mean(),
                name + "_over150_pct": 100 * np.mean(np.abs(err) >= 150),
                name + "_opponents": np.mean(np.count_nonzero(used, axis=1)),
            }
        )
    return row


def _evaluate_shard(task):
    history, subjects, repeats, reserve = task
    return [
        evaluate_one(history, p, ref, repeats, seed, reserve, fold, selection)
        for p, ref, seed, fold, selection in subjects
    ]


def summarize(rows):
    results = []
    for group in ("all", "track1", "extra"):
        data = [r for r in rows if group == "all" or r["group"] == group]
        if not data:
            continue
        for policy in (
            "current",
            "diverse",
            "tuned_schedule",
            "winner_standard",
            "tuned",
        ):
            summary = {
                "group": group,
                "players": len(data),
                "method": policy,
                "repeats": data[0]["repeats"],
            }
            for metric in (
                "rmse",
                "equal_rmse",
                "bias",
                "repeat_sd",
                "mae",
                "over150_pct",
                "opponents",
            ):
                vals = np.array([row[policy + "_" + metric] for row in data])
                if metric == "rmse":
                    summary["mean_player_rmse"] = np.mean(vals)
                    summary["median_player_rmse"] = np.median(vals)
                summary[metric] = (
                    np.mean(vals**2) ** 0.5
                    if metric in ("rmse", "equal_rmse", "repeat_sd")
                    else np.mean(vals)
                )
            summary["wins_vs_current"] = sum(
                row[policy + "_rmse"] < row["current_rmse"] for row in data
            )
            summary["wins_vs_diverse"] = sum(
                row[policy + "_rmse"] < row["diverse_rmse"] for row in data
            )
            results.append(summary)
    return results


def evaluation_subjects(history, groups, errors, seed, reserve):
    # The final row tunes on the entire roster for future use. It must never
    # influence the reported cross-validation estimates.
    if len(errors) != len(groups) + 1:
        raise ValueError("expected one tuning table per fold and one for deployment")
    full = None if reserve else fit_all(history)
    subjects = []
    for i, p in enumerate(history.players):
        if p == arena._Arena.ANCHOR:
            continue
        fold = next(j for j, g in enumerate(groups) if p in g)
        subjects.append(
            (
                p,
                None if reserve else full.ratings[p],
                seed + i,
                fold,
                best(errors[fold]),
            )
        )
    return subjects


def evaluate(history, groups, errors, repeats, seed, workers, output, reserve=False):
    subjects = evaluation_subjects(history, groups, errors, seed, reserve)
    tasks = [(history, subjects[i::workers], repeats, reserve) for i in range(workers)]
    with ProcessPoolExecutor(max_workers=workers) as executor:
        rows = [row for batch in executor.map(_evaluate_shard, tasks) for row in batch]
    rows.sort(key=lambda row: row["reference"])
    summary = summarize(rows)
    prefix = "reserved_" if reserve else ""
    write(output / (prefix + "players.csv"), rows)
    write(output / (prefix + "comparison.csv"), comparisons(rows))
    write(output / (prefix + "differences.csv"), paired_differences(rows))
    write(output / (prefix + "summary.csv"), summary)
    for row in summary:
        print(
            f"{prefix}{row['group']:7} {row['method']:17} RMSE {row['rmse']:5.2f} "
            f"SD {row['repeat_sd']:5.2f} "
            f"wins {row['wins_vs_current']}/{row['players']}",
            flush=True,
        )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--tune-repeats", type=int, default=40)
    parser.add_argument("--repeats", type=int, default=256)
    parser.add_argument("--reserved-repeats", type=int, default=128)
    parser.add_argument(
        "--checks",
        action="store_true",
        help="try four more scoring splits, new groups and simulated players",
    )
    args = parser.parse_args(argv)
    if (
        min(args.repeats, args.tune_repeats, args.reserved_repeats) < 2
        or args.workers < 1
    ):
        parser.error("need at least two repeats and one worker")
    args.output.mkdir(parents=True, exist_ok=True)
    history = replay.load_history(arena._Arena.LOG_ROOT)
    groups = folds(history, 5, 342879)
    errors = tune(history, groups, args.tune_repeats, 17301, args.workers, args.output)
    evaluate(history, groups, errors, args.repeats, 903720, args.workers, args.output)
    evaluate(
        history,
        groups,
        errors,
        args.reserved_repeats,
        587613,
        args.workers,
        args.output,
        reserve=True,
    )
    if args.checks:
        stress_test(history, best(errors[-1]), args.output)
        for seed in (198544, 612117, 73445, 114287):
            folder = args.output / str(seed)
            folder.mkdir(exist_ok=True)
            evaluate(
                history, groups, errors, 96, seed, args.workers, folder, reserve=True
            )
        folder = args.output / "refolded"
        folder.mkdir(exist_ok=True)
        groups = folds(history, 5, 817219)
        errors = tune(history, groups, 64, 36852, args.workers, folder)
        evaluate(history, groups, errors, 192, 27309, args.workers, folder)


if __name__ == "__main__":
    main()
