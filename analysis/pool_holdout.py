"""Leave one KataGo player out, then replay its archived color-swapped games."""

from __future__ import annotations

import argparse
import csv
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

import arena
from analysis import matchmaking_ablation as replay
from analysis import pool_elo as study
from gobench.pool_elo import ProfileModel

POLICIES = ("current", "diverse", "pool", "pool_v2")


def fit_without(history, player):
    """No held-out games, player column, or full-history warm start in this fit."""
    keep = np.array([player not in pair for pair in history.matchups])
    names = tuple(n for n in history.players if n != player)
    pairs = tuple(pair for pair, use in zip(history.matchups, keep) if use)
    return replay.fit_grouped(
        replay.grouped_data(names, pairs, history.totals[keep], history.scores[keep])
    )


def matchup_counts(history, player, roster, reserve):
    """Opponent x color x (loss, draw, win), from the held-out player's side."""
    opponents = []
    counts = []
    for name in roster:
        if name == player:
            continue
        black = history.outcomes.get((player, name), ())
        white = history.outcomes.get((name, player), ())
        if min(sum(black), sum(white)) < (2 if reserve else 1):
            continue
        opponents.append(name)
        counts.append([black, white[::-1]])
    return opponents, np.array(counts, dtype=int)


def split_reference(counts, rng):
    """Reserve half the games in each color for a disjoint scoring reference."""
    reserved = np.array(
        [
            [rng.multivariate_hypergeometric(row, row.sum() // 2) for row in pair]
            for pair in counts
        ]
    )
    return counts - reserved, reserved


def equal_target(ladder, counts):
    """Empirical equal-exposure estimate over the supported opponent roster."""
    scores = (counts @ np.array([0.0, 0.5, 1.0])) / counts.sum(2)
    return float(ladder.elo(scores.mean()))


def decks(counts, repeats, pairs, rng):
    """Pre-shuffle identical outcome streams for all policies, without replacement."""
    left = np.broadcast_to(counts, (repeats, *counts.shape)).copy()
    stream = np.empty((repeats, len(counts), pairs))
    for i in range(pairs):
        total = left.sum(-1)
        draw = rng.random(total.shape) * total
        result = (draw >= left[..., 0]).astype(int) + (
            draw >= left[..., 0] + left[..., 1]
        )
        stream[..., i] = result.sum(2) / 2
        left -= (result[..., None] == np.arange(3)) & (total > 0)[..., None]
    return stream, counts.sum(2).min(1)


def run_policy(ladder, cov, policy, stream, available, checkpoints):
    """The policy sees results only when it plays, and a mask of available pairs."""
    batch, size, pairs = stream.shape
    if available.sum() < pairs:
        raise ValueError("not enough archived pairs")
    rows = np.arange(batch)
    used = np.zeros((batch, size), dtype=int)
    picked = np.empty((batch, pairs), dtype=int)
    points = np.zeros(batch)
    rating = baseline = np.full(batch, ladder.prior[0])
    post = None
    if policy in ("pool", "pool_v2"):
        post = ProfileModel(ladder, version=2 if policy == "pool_v2" else 1).start(
            batch
        )
    for i in range(pairs):
        if post is None:
            gain = study.conventional_gains(
                ladder,
                cov,
                rating,
                baseline,
                picked[:, :i],
                points,
                policy == "diverse",
            )
            if policy == "diverse":
                gain = arena._rematch_gain(gain, 2 * used)
        else:
            gain = post.gains()
        opponent = np.where(used < available, gain, -np.inf).argmax(1)
        picked[:, i] = opponent
        y = stream[rows, opponent, used[rows, opponent]]
        used[rows, opponent] += 1
        points += y
        if post is None:
            rating, baseline, _ = study.fit_observed(ladder, picked[:, : i + 1], points)
        else:
            post.observe(opponent, y)
        games = 2 * (i + 1)
        if games in checkpoints:
            if post is None:
                yield games, "sample", rating, used.copy()
            else:
                yield games, "pool", post.estimate(), used.copy()
                ordinary, _, _ = study.fit_observed(ladder, picked[:, : i + 1], points)
                yield games, "sample", ordinary, used.copy()


def evaluate_player(history, player, full_elo, repeats, games, seed, reserve):
    fit = fit_without(history, player)
    roster = arena._NO_MULTI_PLAYOUT_PLAYER_POOL
    names, counts = matchup_counts(history, player, roster, reserve)
    ladder, cov = study.freeze(fit, names)
    rng = np.random.default_rng(seed)
    reference = counts
    if reserve:
        counts, reference = split_reference(counts, rng)
    targets = {"equal": equal_target(ladder, reference)}
    if reserve:
        totals = reference.sum(2)
        if np.any(totals[:, 0] != totals[:, 1]):
            raise ValueError("the reserved archive must have paired colors")
        chosen = np.repeat(np.arange(len(names)), totals[:, 0])[None, :]
        score = (reference @ np.array([0.0, 0.5, 1.0])).sum()
        rating, _, _ = study.fit_observed(ladder, chosen, np.array([score]))
        targets["reserved"] = float(rating[0])
    else:
        targets["history"] = full_elo
    stream, available = decks(counts, repeats, games // 2, rng)
    rows = []
    for policy in POLICIES:
        for n, estimator, predicted, used in run_policy(
            ladder, cov, policy, stream, available, {20, 24, games}
        ):
            for target, value in targets.items():
                err = predicted - value
                rows.append(
                    {
                        "player": player,
                        "group": "track1" if player in roster else "extra",
                        "games": n,
                        "repeats": repeats,
                        "schedule": policy,
                        "estimate": estimator,
                        "target": target,
                        "target_elo": value,
                        "available_opponents": len(names),
                        "mean_elo": predicted.mean(),
                        "mean_error": err.mean(),
                        "rmse": np.sqrt(np.mean(err**2)),
                        "repeat_sd": predicted.std(ddof=1),
                        "mae": np.mean(np.abs(err)),
                        "over150_pct": 100 * np.mean(np.abs(err) >= 150),
                        "distinct_opponents": np.count_nonzero(used, axis=1).mean(),
                        "max_games_vs_one": 2 * used.max(axis=1).mean(),
                    }
                )
    return rows


def summarize(rows):
    """Each player has the same number of replays and the same weight."""
    summaries = []
    for group in ("track1", "extra", "all"):
        by_key = {}
        for row in rows:
            if group != "all" and row["group"] != group:
                continue
            key = (row["games"], row["schedule"], row["estimate"], row["target"])
            by_key.setdefault(key, []).append(row)
        for (games, schedule, estimate, target), items in by_key.items():
            summary = {
                "group": group,
                "games": games,
                "players": len(items),
                "repeats": items[0]["repeats"],
                "schedule": schedule,
                "estimate": estimate,
                "target": target,
            }
            for key in (
                "rmse",
                "repeat_sd",
                "mean_error",
                "mae",
                "over150_pct",
                "distinct_opponents",
                "max_games_vs_one",
            ):
                values = np.array([row[key] for row in items])
                summary[key] = (
                    np.mean(values**2) ** 0.5
                    if key in ("rmse", "repeat_sd")
                    else values.mean()
                )
            summaries.append(summary)
    return summaries


def contrasts(rows, games, seed=83249):
    """Resample whole players in matched sets to describe sensitivity to the roster.

    Replays of a player share the same archived outcomes and calibration.
    Treating individual replays as independent players would understate variation.
    """
    rng = np.random.default_rng(seed)
    results = []

    def rms(values):
        return np.sqrt(np.mean(values**2, axis=-1))

    for group in ("track1", "all", "extra"):
        selected = [
            row
            for row in rows
            if (group == "all" or row["group"] == group)
            and row["games"] == games
            and (row["estimate"] == "pool") == row["schedule"].startswith("pool")
        ]
        players = sorted({row["player"] for row in selected})
        if not players:
            continue
        samples = rng.integers(len(players), size=(5000, len(players)))
        for target in sorted({row["target"] for row in selected}):
            data = {
                (r["player"], r["schedule"]): r
                for r in selected
                if r["target"] == target
            }
            for baseline in ("current", "diverse", "pool"):
                for metric in ("rmse", "repeat_sd"):
                    x, y = [
                        np.array([data[player, policy][metric] for player in players])
                        for policy in (baseline, "pool_v2")
                    ]
                    diff = rms(y[samples]) - rms(x[samples])
                    low, high = np.quantile(diff, [0.025, 0.975])
                    results.append(
                        {
                            "group": group,
                            "target": target,
                            "baseline": baseline,
                            "metric": metric,
                            "change": rms(y) - rms(x),
                            "low": low,
                            "high": high,
                            "better": int((y < x).sum()),
                            "players": len(x),
                        }
                    )
    return results


def _shard(task):
    history, subjects, repeats, games, reserve = task
    rows = []
    for player, rating, seed in subjects:
        rows.extend(
            evaluate_player(history, player, rating, repeats, games, seed, reserve)
        )
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--games", type=int, default=30)
    parser.add_argument("--repeats", type=int, default=128)
    parser.add_argument("--seed", type=int, default=90217)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument(
        "--reserve",
        action="store_true",
        help="score using a separate half of each historical matchup",
    )
    parser.add_argument("--output", type=Path, required=True, help="output directory")
    args = parser.parse_args(argv)
    if args.games < 2 or args.games % 2 or args.repeats < 2 or args.workers < 1:
        parser.error("need a positive even game count, >=2 repeats and >=1 worker")
    history = replay.load_history(arena._Arena.LOG_ROOT)
    full = None
    if not args.reserve:
        full = replay.fit_grouped(
            replay.grouped_data(
                history.players, history.matchups, history.totals, history.scores
            )
        )
    subjects = [
        (player, None if full is None else full.ratings[player], args.seed + i)
        for i, player in enumerate(history.players)
        if player != arena._Arena.ANCHOR
    ]
    workers = min(len(subjects), args.workers)
    tasks = [
        (history, subjects[i::workers], args.repeats, args.games, args.reserve)
        for i in range(workers)
    ]
    if workers == 1:
        rows = _shard(tasks[0])
    else:
        with ProcessPoolExecutor(max_workers=workers) as executor:
            rows = [row for part in executor.map(_shard, tasks) for row in part]
        rows.sort(key=lambda r: r["player"])
    summary = summarize(rows)
    args.output.mkdir(parents=True, exist_ok=True)
    for filename, records in (
        ("players.csv", rows),
        ("summary.csv", summary),
        ("contrasts.csv", contrasts(rows, args.games)),
    ):
        with (args.output / filename).open("w", newline="") as out:
            writer = csv.DictWriter(out, fieldnames=records[0])
            writer.writeheader()
            writer.writerows(records)
    for row in summary:
        if row["games"] == args.games and row["group"] != "extra":
            print(
                f"{row['group']:7} {row['target']:9} {row['schedule']:9} "
                f"{row['estimate']:6} RMSE {row['rmse']:6.1f} "
                f"SD {row['repeat_sd']:6.1f}  ≥150 {row['over150_pct']:5.2f}%"
            )


if __name__ == "__main__":
    main()
