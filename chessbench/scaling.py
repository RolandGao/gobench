"""Linux Stockfish-only scaling experiment. Never accepts a submitted binary."""

import argparse
import fcntl
import json
import os
import time
from contextlib import ExitStack
from pathlib import Path

import chess.pgn

from gobench.workspace_runtime import atomic_json, read_json

from .__main__ import report
from .assets import BOOK_SHA, SF, host, prepare
from .game import clock_ms, outcome, verify
from .uci import Forfeit, seat

BASE = "baseline"
# Initial seconds, increment in milliseconds, search threads, hash in MiB.
CONFIGS = {
    BASE: (60, 600, 2, 256),
    "peak": (240, 2400, 12, 8192),
    "time": (240, 2400, 2, 256),
    "hash": (60, 600, 2, 2048),
    "single": (60, 600, 1, 256),
}
LANES = {"peak": ("peak",), "time": ("time",), "limited": ("hash", "single")}


def topology():
    groups = {}
    for cpu in sorted(os.sched_getaffinity(0)):
        path = Path(f"/sys/devices/system/cpu/cpu{cpu}/topology")
        key = (path / "thread_siblings_list").read_text().strip()
        groups.setdefault(key, []).append(cpu)
    cores = list(groups.values())
    if len(cores) != 8 or any(len(c) != 2 for c in cores):
        raise RuntimeError(f"Expected 8 physical cores with SMT, got {cores}")
    return {"peak": sum(cores[2:], []), "time": cores[1], "limited": cores[0]}


def go_command(white, black, increments):
    return (
        f"go wtime {clock_ms(white)} btime {clock_ms(black)} "
        f"winc {increments[0]} binc {increments[1]}"
    )


def search(client, moves, command):
    # Retain Stockfish's final telemetry for each move, including hash occupancy.
    info = {}
    with client.active() as deadline:
        client.send("position startpos moves " + " ".join(moves) + "\n" + command, deadline)
        while True:
            words = client.line(deadline).split()
            if words[:1] == ["bestmove"] and len(words) >= 2:
                return words[1], info
            if words[:2] == ["info", "depth"]:
                for field in ("depth", "nodes", "time", "nps", "hashfull"):
                    if field in words:
                        info[field] = int(words[words.index(field) + 1])


def play(folder, sf, names, opening, moves, cpus, smoke):
    history = list(moves)
    board = chess.Board()
    for move in moves:
        board.push_uci(move)
    controls = [CONFIGS[name] for name in names]
    if smoke:
        controls = [(4, 50, t, h) for _, _, t, h in controls]
    increments = [c[1] for c in controls]
    clients, events = [], []
    failure = None
    with ExitStack() as stack:
        try:
            for side, (base, _, threads, size) in enumerate(controls):
                path = folder / ("white" if side == 0 else "black")
                client = stack.enter_context(seat(path, sf, None, base))
                clients.append(client)
                # The shell gate has not exec'd Stockfish yet. All threads inherit
                # this affinity. The baseline always has only one physical core.
                allowed = cpus[:2] if threads <= 2 else cpus
                os.sched_setaffinity(client.proc.pid, allowed)
                client.initialize({"Threads": threads, "Hash": size, "Ponder": "false"})
                tasks = Path(f"/proc/{client.proc.pid}/task")
                if any(os.sched_getaffinity(int(t.name)) != set(allowed) for t in tasks.iterdir()):
                    raise RuntimeError("Unexpected Stockfish CPU affinity")
                events.append(dict(event="ready", engine=names[side], cpus=allowed,
                                   remaining_ms=clock_ms(client)))
            while not (end := outcome(board)):
                side = 0 if board.turn == chess.WHITE else 1
                client = clients[side]
                command = go_command(*clients, increments)
                move, info = search(client, history, command)
                try:
                    board.push_uci(move)
                except ValueError:
                    raise Forfeit("illegal_move", move) from None
                history.append(move)
                client.remaining += increments[side] / 1000
                events.append(dict(event="move", engine=names[side], uci=move, go=command,
                                   remaining_ms=clock_ms(client), **info))
            result, reason = end
        except Forfeit as exc:
            reason = exc.reason
            result = "0-1" if side == 0 else "1-0"
            failure = {"engine": names[side], "detail": str(exc)}
    record = dict(white=names[0], black=names[1], opening=opening, events=events,
                  failure=failure, result=result, reason=reason)
    game = chess.pgn.Game.from_board(board)
    game.headers.update(Event="Stockfish 19 scaling", White=names[0], Black=names[1],
                        OpeningID=opening, Result=result, Termination=reason)
    for side, color in enumerate(("White", "Black")):
        base, inc, _, _ = controls[side]
        game.headers[color + "TimeControl"] = f"{base}+{inc/1000:g}"
    path = folder / "game.pgn"
    path.write_text(str(game) + "\n\n", encoding="utf-8")
    verify(path, record, *names, opening, moves)
    atomic_json(folder / "result.json", record)
    return record


def summary(games):
    stats = report(games)
    stats["pairs"] = len(games) // 2
    for key in (stats["player"], BASE):
        moves = [e for g in games for e in g["events"]
                 if e["event"] == "move" and e["engine"] == key and "nodes" in e]
        nodes = sum(e["nodes"] for e in moves)
        ms = sum(e.get("time", 0) for e in moves)
        stats[key] = {
            "moves_with_info": len(moves),
            "nodes": nodes,
            "nodes_per_second": round(nodes * 1000 / ms) if ms else None,
            "mean_depth": sum(e["depth"] for e in moves) / len(moves) if moves else None,
            "peak_hashfull_permille": max((e.get("hashfull", 0) for e in moves), default=None),
        }
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lane", choices=LANES)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--deadline", type=int, required=True, help="Unix timestamp")
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    root = args.output / args.lane
    root.mkdir(parents=True, exist_ok=True)
    lock = (root / "run.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    cpus = topology()[args.lane]
    machine = host()
    engines, openings = prepare(machine, 1 if args.smoke else 256, 21)
    sf = engines[SF]
    manifest = dict(engine=SF, files=sf.files, host=machine, seed=21, book=BOOK_SHA,
                    cpus=cpus, smoke=args.smoke, openings=openings,
                    configs={k: list(v) for k, v in CONFIGS.items()}, lane=args.lane)
    path = root / "run.json"
    if path.exists() and read_json(path) != manifest:
        raise RuntimeError("Incompatible run directory")
    atomic_json(path, manifest)
    print(args.lane, cpus, "deadline", args.deadline, flush=True)
    completed = {name: [] for name in LANES[args.lane]}
    for index, (opening, moves) in enumerate(openings.items()):
        for name, games in completed.items():
            pair = []
            for side in range(2):
                names = (name, BASE) if side == 0 else (BASE, name)
                folder = root / name / f"pair-{index + 1:03}" / str(side)
                result_path = folder / "result.json"
                if result_path.exists():
                    game = read_json(result_path)
                    verify(folder / "game.pgn", game, *names, opening, moves)
                else:
                    if time.time() >= args.deadline:
                        return
                    print("starting", time.time(), name, index + 1, opening, names, flush=True)
                    game = play(folder, sf, names, opening, moves, cpus, args.smoke)
                    print("finished", game["result"], game["reason"], flush=True)
                pair.append(game)
            games.extend(pair)
            stats = summary(games)
            atomic_json(root / name / "summary.json", stats)
            print(json.dumps(stats), flush=True)
            if stats["forfeits"] >= 2:
                raise RuntimeError("Repeated forfeits, check engine settings")


if __name__ == "__main__":
    main()
