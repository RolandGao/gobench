"""Chess adaptation of GoBench Track 2's code-only preparation prompt."""

from .uci import LIMITS


def agent_prompt(
    seconds=60,
    increment_ms=600,
    pairs=50,
    *,
    preparation_remaining=None,
    logical_cpus=None,
    preparation_limits=None,
):
    # The standalone preview has no running preparation clock or leased core.
    remaining = (
        f"You have {preparation_remaining:.1f} seconds of preparation time remaining. "
        if preparation_remaining is not None
        else ""
    )
    siblings = f" with {logical_cpus} logical CPUs" if logical_cpus is not None else ""
    if preparation_limits:
        resources = (
            f"During preparation you have {preparation_limits['cpu_cores']} physical "
            f"CPU cores{siblings} (one core shared with host services), "
            f"{preparation_limits['memory_mib']} MiB RAM and "
            f"{preparation_limits['storage_mib']} MiB writable storage. "
            "You may parallelize preparation. Use /tmp for training data and other "
            "scratch files. Only /workspace is copied into each evaluation game. "
            "Keep the entire /workspace small enough to fit on the evaluation "
            "filesystem including filesystem overhead and any runtime writes. "
            "During evaluation your program has exclusive use of 1 physical CPU "
            "core with 2 logical CPUs, "
        )
    else:
        resources = (
            "Your entire agent, and during evaluation your program, has exclusive "
            f"use of 1 physical CPU core{siblings}, "
        )
    opening = (
        "You should be able to play from scratch, but be ready to be evaluated "
        "with a diverse set of forced openings."
        if pairs
        else "You should be able to play from scratch as either color."
    )
    return (
        "You are preparing a program that will play chess on your behalf. Use "
        "this autonomous preparation period to write, test and improve code, "
        "self-play, search, experiments, and notes. You have no access to "
        "Stockfish, Reckless, an arena opponent, external chess engines, or the "
        "internet. Python3, g++, and make are available. Build your own tools "
        "in /workspace.\n\n"
        "The referee enforces standard chess rules, including castling, en "
        "passant, and promotion. Checkmate wins. Stalemate and insufficient "
        "material are draws. The referee automatically declares a draw when "
        "a position occurs for the third time or after 100 consecutive plies "
        "without a pawn move or capture. Checkmate takes precedence. "
        f"{opening} Every move the arena sends is legal under these rules and "
        "your program must accept it.\n\n"
        "EVALUATION IS CODE-ONLY. No model calls happen during evaluation and "
        "your conversation is not used. Only your program plays. Each evaluation "
        "game gets an independent private copy of /workspace (writable, as is /tmp) "
        "and runs /workspace/engine, which must be an executable file (a compiled "
        "binary, or a script with a #! line). The arena starts it once per game "
        "with working directory /workspace and speaks the Universal Chess Interface "
        "(UCI) on its stdin/stdout. Reply to `uci` with identification and "
        "`uciok`. The arena then sends `ucinewgame` followed by `isready`. "
        "Reply to `isready` with `readyok`. Before each search the arena sends "
        "`position startpos` for the initial position or `position startpos moves "
        "<moves>` with the full move history, including any forced opening moves. "
        "It then sends `go wtime <ms> btime <ms> winc <ms> binc <ms>`. Reply "
        "with a legal move in UCI notation, e.g. `bestmove e2e4` or "
        "`bestmove e7e8q`. Flush each reply and write diagnostics only to stderr. "
        "Exit on `quit`.\n\n"
        f"Each game has a cumulative {seconds:g}-second clock with {increment_ms} ms "
        "added after each legal move your program plays. The clock covers all "
        "time the arena waits for your program, including startup and every "
        "command. Your processes are frozen during the opponent's turn and cannot "
        "think then. The game is lost if the clock runs out, the program crashes "
        "or exits, a required reply is unparseable, a move is illegal, or the "
        "resource limits below are exceeded. There is no network access during "
        "evaluation. Test the program through this exact interface, with realistic "
        "time usage, before preparation ends. The runtime is stopped at the "
        "deadline with no extra cleanup time, so keep a working /workspace/engine "
        "at all times.\n\n"
        f"{remaining}During preparation, check /arena/clock.json for the "
        "preparation deadline if provided. Save useful code and notes "
        "incrementally. If a prior preparation turn finished, continue improving "
        f"or testing your program until time expires. {resources}"
        f"{LIMITS.memory_mib} MiB RAM, {LIMITS.storage_mib} MiB writable storage. "
        f"Both phases allow {LIMITS.max_tasks} processes/threads. "
        "There is no GPU or swap. Subagents are disabled."
    )
