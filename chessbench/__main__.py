"""ChessBench Track 2.1. Default match: Stockfish 19 vs Reckless 0.9.0."""

import argparse
import fcntl
import json
import math
import random
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from gobench.workspace_runtime import WorkspaceError, atomic_json, read_json

from .assets import BOOK_SHA, RE, SF, Engine, host, prepare
from .game import play, verify
from .prompt import agent_prompt
from .uci import LIMITS


def schedule(manifest):
    opponents = [(RE, SF)]
    if "Candidate" in manifest["engines"]:
        opponents = [("Candidate", SF), ("Candidate", RE)]
    for key, moves in manifest["openings"].items():
        for first, second in opponents:
            yield first, second, key, moves
            yield second, first, key, moves


def report(games, *, rated=True):
    """Resample whole color pairs. Never turn a shutout into a finite Elo."""
    player, opponent = games[0]["white"], games[0]["black"]
    scores = []
    for game in games:
        score = {"1-0": 1, "0-1": 0, "1/2-1/2": 0.5}[game["result"]]
        scores.append(score if game["white"] == player else 1 - score)
    pairs = [(a + b) / 2 for a, b in zip(scores[::2], scores[1::2], strict=True)]
    mean = sum(pairs) / len(pairs)

    def elo(score):
        if 0 < score < 1:
            return round(400 * math.log10(score / (1 - score)), 1)

    summary = {
        "player": player,
        "opponent": opponent,
        "wins": scores.count(1),
        "draws": scores.count(0.5),
        "losses": scores.count(0),
        "score": mean,
        "forfeits": sum(bool(g["failure"]) for g in games),
    }
    if not rated:
        return summary
    diff = elo(mean)
    summary["elo_difference"] = diff
    if opponent == SF and diff is not None:
        summary["chessbench_elo"] = round(3792 + diff, 1)
    if len(set(pairs)) > 1:
        rng = random.Random(0)
        samples = sorted(
            sum(rng.choices(pairs, k=len(pairs))) / len(pairs) for _ in range(2000)
        )
        bounds = [samples[49], samples[1949]]
        summary["score_ci95"] = bounds
        summary["elo_difference_ci95"] = [elo(s) for s in bounds]
    return summary


def run(args, engines, manifest):
    root = args.output
    path = root / "run.json"
    if args.resume:
        if read_json(path) != manifest:
            raise ValueError("Cannot resume with changed inputs, hardware or settings")
    elif path.exists() or any(p.name != ".lock" for p in root.iterdir()):
        raise ValueError(f"Output is not empty: {root}. Use --resume or a new --output")
    else:
        atomic_json(path, manifest)

    def task(item):
        index, pairing = item
        folder = root / f"game-{index:05}"
        result = folder / "result.json"
        if result.exists():
            game = read_json(result)
            verify(folder / "game.pgn", game, *pairing)
        else:
            folder.mkdir(exist_ok=True)
            try:
                game = play(
                    folder,
                    engines,
                    *pairing,
                    args.seconds,
                    manifest["increment_ms"],
                    args.local,
                )
            except Exception as exc:
                atomic_json(folder / "infrastructure-error.json", {"error": repr(exc)})
                raise
            print(
                f"{index}: {game['white']} vs {game['black']} "
                f"{game['result']} ({game['reason']})",
                flush=True,
            )
        return game

    pool = ThreadPoolExecutor(max_workers=args.jobs)
    try:
        games = list(pool.map(task, enumerate(schedule(manifest), start=1)))
    finally:
        pool.shutdown(cancel_futures=True)
    matchups = [
        report(
            [game for game in games if opponent in (game["white"], game["black"])],
            rated=bool(args.pairs) and not args.local,
        )
        for opponent in ([SF, RE] if args.candidate else [SF])
    ]
    forfeits = sum(bool(g["failure"]) for g in games)
    summary = {
        "games": len(games),
        "sandboxed": not args.local,
        "verified": True,
        "forfeits": forfeits,
        "matchups": matchups,
        "startpos_only": not args.pairs,
    }
    if not args.candidate:
        summary["pilot_passed"] = not args.local and args.pairs >= 20 and not forfeits
    atomic_json(root / "summary.json", summary)
    print(json.dumps(summary, indent=2))
    return int(
        any(g["failure"] and g["failure"]["engine"] != "Candidate" for g in games)
    )


def main(argv=None):
    parser = argparse.ArgumentParser(prog="chessbench", description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=Path("untracked_log/chessbench/pilot")
    )
    parser.add_argument(
        "--candidate",
        type=Path,
        help="directory with executable 'engine' and supporting files",
    )
    parser.add_argument(
        "--local",
        action="store_true",
        help="unsandboxed smoke test of pinned references ONLY",
    )
    parser.add_argument(
        "--prepare", action="store_true", help="cache and verify downloads, then exit"
    )
    parser.add_argument(
        "--pairs",
        type=int,
        help="book pairs per opponent (pilot 20, candidate 100, 0 for startpos only)",
    )
    parser.add_argument(
        "--prompt",
        action="store_true",
        help="print the candidate preparation prompt and exit",
    )
    parser.add_argument("--jobs", type=int, default=1, help="concurrent games")
    parser.add_argument("--seed", type=int, default=21)
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument(
        "--increment", type=float, default=0.6, help="seconds per legal move"
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="verify completed games and replay unfinished games",
    )
    args = parser.parse_args(argv)
    if args.local and args.candidate:
        parser.error("Candidates require Linux isolation")
    if args.pairs is None:
        args.pairs = 100 if args.candidate or args.prompt else 20
    if not (
        0 <= args.pairs <= 11172
        and args.jobs >= 1
        and 0.001 <= args.seconds < math.inf
        and 0 <= args.increment < math.inf
    ):
        parser.error("Invalid number of pairs, jobs or clock settings")
    increment_ms = round(args.increment * 1000)
    if args.prompt:
        print(agent_prompt(args.seconds, increment_ms, args.pairs))
        return 0
    if not args.local and sys.platform != "linux" and not args.prepare:
        parser.error(
            "Rated games require Linux. Use --local only for a reference smoke test"
        )
    if not args.local and any(
        path.resolve().is_relative_to("/usr") for path in (Path.cwd(), args.output)
    ):
        parser.error("Keep the run and asset cache outside the sandbox's /usr mount")
    machine = host()
    try:
        engines, selected = prepare(machine, args.pairs, args.seed)
        if args.candidate:
            if args.output.resolve().is_relative_to(args.candidate.resolve()):
                raise ValueError(
                    "Use a separate output directory outside the candidate"
                )
            engines["Candidate"] = Engine.candidate(args.candidate)
        manifest = {
            "benchmark": "ChessBench 2.1",
            "version": 1,
            "local": args.local,
            "host": machine,
            "seconds": args.seconds,
            "increment_ms": increment_ms,
            "seed": args.seed,
            "book_sha256": BOOK_SHA if args.pairs else None,
            "openings": selected,
            "engines": {
                key: {"files": e.files, "options": e.options, "source": e.source.name}
                for key, e in engines.items()
            },
            "limits": None
            if args.local
            else {
                "memory_mib": LIMITS.memory_mib,
                "storage_mib": LIMITS.storage_mib,
                "tasks": LIMITS.max_tasks,
                "physical_cores": 1,
            },
        }
        if args.prepare:
            print(
                "Verified", ", ".join(engines), "and IM 4moves V3" if args.pairs else ""
            )
            return 0
        args.output.mkdir(parents=True, exist_ok=True)
        with (args.output / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return run(args, engines, manifest)
    except (WorkspaceError, ValueError, OSError) as exc:
        parser.exit(2, f"ChessBench: {exc}\n")


if __name__ == "__main__":
    sys.exit(main())
