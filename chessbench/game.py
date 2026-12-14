"""Standard chess, automatic draws on the board, no score adjudication."""

import io
from contextlib import ExitStack, closing

import chess.pgn

from gobench.workspace_runtime import CoreLease, atomic_json

from .uci import Forfeit, seat


def outcome(board):
    end = board.outcome()
    if end:
        return end.result(), end.termination.name.lower()
    if board.is_fifty_moves():
        return "1/2-1/2", "fifty_moves"
    if board.is_repetition(3):
        return "1/2-1/2", "threefold_repetition"


def clock_ms(engine):
    return max(0, int(engine.remaining * 1000))


def play(directory, engines, white, black, opening_id, moves, base, increment, local):
    history = moves.copy()
    board = chess.Board()
    for move in history:
        board.push_uci(move)
    names = {chess.WHITE: white, chess.BLACK: black}
    logs, players = [], {}
    failure = None
    with ExitStack() as stack:
        core = None if local else stack.enter_context(closing(CoreLease()))
        for color, label in names.items():
            path = directory / chess.COLOR_NAMES[color]
            players[color] = stack.enter_context(seat(path, engines[label], core, base))
        try:
            for color, client in players.items():
                client.initialize(engines[names[color]].options)
                logs.append(
                    {
                        "event": "ready",
                        "engine": names[color],
                        "remaining_ms": clock_ms(client),
                    }
                )
            while not (end := outcome(board)):
                color = board.turn
                client = players[color]
                move = client.search(
                    history,
                    clock_ms(players[chess.WHITE]),
                    clock_ms(players[chess.BLACK]),
                    increment,
                )
                try:
                    parsed = chess.Move.from_uci(move)
                except ValueError:
                    raise Forfeit("illegal_move", move[:200]) from None
                if not board.is_legal(parsed):
                    raise Forfeit("illegal_move", move[:200])
                board.push(parsed)
                history.append(move)
                client.remaining += increment / 1000
                logs.append(
                    {"event": "move", "uci": move, "remaining_ms": clock_ms(client)}
                )
            result, reason = end
        except Forfeit as exc:
            result = "0-1" if color else "1-0"
            reason = exc.reason
            failure = {
                "engine": names[color],
                "detail": str(exc),
                "remaining_ms": clock_ms(players[color]),
            }
        record = {
            "white": white,
            "black": black,
            "opening": opening_id,
            "result": result,
            "reason": reason,
            "failure": failure,
            "events": logs,
            "cpus": list(core.cpus) if core else [],
        }
    game = chess.pgn.Game.from_board(board)
    game.headers.update(
        Event="ChessBench 2.1",
        White=white,
        Black=black,
        TimeControl=f"{base:g}+{increment / 1000:g}",
        Result=result,
        Termination=reason,
        OpeningID=opening_id,
    )
    path = directory / "game.pgn"
    path.write_text(str(game) + "\n\n", encoding="utf-8")
    verify(path, record, white, black, opening_id, moves)
    atomic_json(directory / "result.json", record)
    return record


def verify(path, record, white, black, opening_id, moves):
    """Cross-check the saved PGN, including games recovered on resume."""
    game = chess.pgn.read_game(io.StringIO(path.read_text(encoding="utf-8")))
    expected = {
        "White": white,
        "Black": black,
        "OpeningID": opening_id,
        "Result": record["result"],
        "Termination": record["reason"],
    }
    if (
        not game
        or game.errors
        or game.board() != chess.Board()
        or (record["white"], record["black"], record["opening"])
        != (white, black, opening_id)
        or any(game.headers.get(k) != v for k, v in expected.items())
    ):
        raise ValueError(f"Invalid game metadata: {path}")
    played = [m.uci() for m in game.mainline_moves()]
    if played != moves + [e["uci"] for e in record["events"] if e["event"] == "move"]:
        raise ValueError(f"Game history mismatch: {path}")
    board = chess.Board()
    for move in played:
        if outcome(board):
            raise ValueError(f"Game continued past termination: {path}")
        board.push_uci(move)
    if record["failure"]:
        loser = record["failure"]["engine"]
        if (
            outcome(board)
            or loser not in (white, black)
            or record["result"] != ("0-1" if loser == white else "1-0")
        ):
            raise ValueError(f"Invalid forfeit: {path}")
    elif outcome(board) != (record["result"], record["reason"]):
        raise ValueError(f"Incorrect game result: {path}")
