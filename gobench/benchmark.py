"""Compact public leaderboard derived from a frozen historical summary."""

import json
import re
from collections import defaultdict

SOURCE = "https://github.com/RolandGao/gobench/blob/main"
MIN_GAMES = 14

# Keep leaderboard labels distinct even when two releases share an API model ID.
MODEL_LABELS = {
    "opus-5": "Claude Opus 5",
    "claude-opus-5-5": "Claude Opus 5.5",
    "claude-opus-5-6": "Claude Opus 5.6",
    "claude-sonnet-5-5": "Claude Sonnet 5.5",
    "fable-5.1": "Claude Fable 5.1",
    "fable-5.2": "Claude Fable 5.2",
    "DeepSeek-V4-Flash-0731": "DeepSeek V4 Flash 0731",
    "DeepSeek-V4.1-Flash": "DeepSeek V4.1 Flash",
    "gpt6-astra": "GPT-6 Astra",
    "gpt6-sol": "GPT-6 Sol",
    "gpt6.1-sol": "GPT-6.1 Sol",
    "gpt6.2-sol": "GPT-6.2 Sol",
    "gpt6.1-terra": "GPT-6.1 Terra",
    "gpt6.2-astra": "GPT-6.2 Astra",
    "gpt6.3-astra": "GPT-6.3 Astra",
    "gpt6-luna": "GPT-6 Luna",
    "gpt5.6-sol": "GPT-5.6 Sol",
    "gpt5.6-luna": "GPT-5.6 Luna",
    "gemini-3.6-flash": "Gemini 3.6 Flash",
    "gemini-3.1-pro": "Gemini 3.1 Pro",
    "gemini-3.8-flash": "Gemini 3.8 Flash",
    "gemini-4-argon": "Gemini 4 Argon",
    "muse-spark-1.3-contributor": "Muse Spark 1.3 Contributor",
    "grok-4.6": "Grok 4.6",
}


def _stats(row):
    return {
        "elo": row["elo"],
        "ci95_low": row["ci_low"],
        "ci95_high": row["ci_high"],
        "games_scored": row["games"],
        **{key: row[key] for key in ("wins", "draws", "losses")},
    }


def _attempts(run, player, game_ids):
    """Only count calls for games included in this snapshot's committed prefix."""
    ledger = run / "llm_calls.jsonl"
    if not ledger.is_file():
        return None
    attempts = set()
    with ledger.open(encoding="utf-8") as stream:
        for line in stream:
            call = json.loads(line)
            if call.get("player") == player and call["game"] in game_ids:
                attempt = (call.get("conversation") or {}).get("game_attempt")
                if attempt is None:
                    return None
                attempts.add((call["game"], attempt))
    if {game for game, _ in attempts} == game_ids:
        return len(attempts)
    return None


def _references(katago):
    timed = [row for row in katago.values() if (row["seconds_per_move"] or 0) > 0]
    if not timed:
        return []
    b6 = [
        row for row in timed if re.fullmatch(r"kata1-b6c\d+-s\d+-d\d+", row["player"])
    ]
    strongest = max(timed, key=lambda r: r["elo"])
    fastest = (
        max(b6, key=lambda r: r["elo"])
        if b6
        else min(timed, key=lambda r: (r["seconds_per_move"], -r["elo"]))
    )
    return [
        {
            "player": row["player"],
            "label": label,
            **_stats(row),
            "cost_usd_per_move": row["cost_usd_per_move"],
            "seconds_per_move": row["seconds_per_move"],
        }
        for label, row in (
            ("KataGo (fastest)", fastest),
            ("KataGo (strongest)", strongest),
        )
    ]


def _leaderboard_tracks():
    return [
        {
            "id": 1,
            "name": "Track 1 (multi-turn API)",
            "evaluation": {
                "harness": (
                    "GoBench arena, multi-turn API with per-game conversation history, "
                    "no tool use."
                ),
                "opponents": (
                    "KataGo ladder with information-gain matchmaking and color-swapped "
                    "pairs."
                ),
                "attempt_policy": (
                    "A capped game is discarded and its slot replayed. Games attempted "
                    "counts distinct game and attempt IDs in the run's call log."
                ),
                "leaderboard_inclusion": (
                    "Track 1 multi-turn configurations with at least "
                    f"{MIN_GAMES} scored games."
                ),
            },
            "results": [],
        },
        {
            "id": 2,
            "name": "Go engine",
            "evaluation": {
                "harness": (
                    "A coding agent prepares an engine without KataGo or general "
                    "internet access. The frozen engine plays the evaluation games "
                    "using a 60-second clock per game."
                ),
                "rated_player": "Model-written engine",
                "attempt_policy": (
                    "Each scheduled game is scored. Engine failures and move-limit "
                    "forfeits count."
                ),
            },
            "results": [],
        },
        {
            "id": 3,
            "name": "Opening book",
            "evaluation": {
                "harness": (
                    "A coding agent with KataGo access writes an opening book. A fixed "
                    "KataGo student uses the frozen book against a fixed opponent, "
                    "playing half its games as each color."
                ),
                "rated_player": "KataGo student using the model-written book",
                "attempt_policy": (
                    "Move-capped games are replayed. The public records count "
                    "completed games and omit discarded attempts."
                ),
            },
            "results": [],
        },
    ]


def build_benchmark(results, run_dirs, learning_costs, player_tracks):
    """Build all three tracks without depending on a previous benchmark.json."""
    tracks = _leaderboard_tracks()
    datasets = results["datasets"]
    katago = {
        r["player"]: r
        for r in datasets["katago_players"]
        if r["games"] >= MIN_GAMES and r["player"] in player_tracks
    }
    tracks[0]["references"] = _references(katago)
    games_by_run = defaultdict(lambda: defaultdict(set))
    for game in datasets["llm_vs_katago_games"]:
        games_by_run[game["llm_player"]][game["source_run"]].add(game["source_game"])

    # Book games have no replay entries in the summary. Their runs identify
    # the active book player and the freezing point in the manifest.
    manifests = {}
    book_runs = defaultdict(list)
    for run in run_dirs:
        meta = json.loads((run / "run.json").read_text(encoding="utf-8"))
        manifests[run.name] = (run, meta)
        if meta["completed_games"]:
            for name in meta.get("active_players", []):
                if "-book3.5-" in name:
                    book_runs[name].append(run.name)

    students = set()
    for row in datasets["llm_players"]:
        player = row["player"]
        track = player_tracks.get(player)
        if not track or row["games"] < MIN_GAMES:
            continue
        api = re.fullmatch(r"(.+)-([^-]+)-api-multi\d*", player)
        book = "-book3.5-" in player
        agent = re.fullmatch(
            r"(.+)-([^-]+)-(codex|claude-code)(?:-engine-\d+s)?-(\d+)h",
            player.split("-book3.5-")[-1],
        )
        if track == 3 and not book:
            continue
        if (track == 1 and not api) or (track in (2, 3) and not agent):
            continue
        if track == 2 and agent.group(4) not in {"1", "2", "4", "8"}:
            continue
        sources = book_runs[player] if book else list(games_by_run[player])
        runs = [manifests[name] for name in sources]
        if not runs:
            raise ValueError(f"Missing contributing run for {player}")
        run, meta = runs[0]
        bot = next((b for b in meta.get("bots", []) if b["name"] == player), {})
        urls = [f"{SOURCE}/log/{name}/run.json" for name in sources]
        starts = [m.get("started_at") for _, m in runs]
        finishes = [m.get("finished_at") for _, m in runs]
        common = dict(
            player=player,
            run_url=urls[0],
            run_started_at=min(starts) if all(starts) else None,
            run_finished_at=max(finishes) if all(finishes) else None,
            **_stats(row),
        )
        if len(urls) > 1:
            common["run_urls"] = urls

        if track == 1:
            model, effort = api.groups()
            counts = [
                _attempts(path, player, games_by_run[player][path.name])
                for path, _ in runs
            ]
            tracks[0]["results"].append(
                {
                    **common,
                    "model": MODEL_LABELS.get(model, model),
                    "api_model_id": bot.get("model"),
                    "api": bot.get("kind"),
                    "reasoning_setting": "Extra high"
                    if effort == "xhigh"
                    else effort.capitalize(),
                    "games_attempted": sum(counts) if None not in counts else None,
                    "cost_usd_per_move": row["cost_usd_per_move"],
                    "seconds_per_move": row["api_seconds_per_move"],
                }
            )
            continue

        model, effort, harness, hours = agent.groups()
        common.update(
            agent={"codex": "Codex", "claude-code": "Claude Code"}[harness],
            reasoning_setting=effort,
            learning_hours=float(hours),
            learning_cost_usd=learning_costs.get(player),
        )
        label = MODEL_LABELS.get(model, model)
        if book:
            student = bot["network"]
            students.add(student)
            tracks[2]["results"].append(
                {
                    **common,
                    "book_author_model": label,
                    "book_author_model_id": bot["learner_model"],
                    "student": student,
                    "opponent": bot["opponent"],
                    "book_move_limit": bot["book_move_limit"],
                    "book_url": f"{SOURCE}/log/{run.name}/books/{player}.txt",
                }
            )
        else:
            tracks[1]["results"].append(
                {
                    **common,
                    "model": label,
                    "model_id": bot.get("model"),
                    "evaluation_seconds_per_game": bot.get("evaluation_seconds"),
                    "games_attempted": row["games"],
                }
            )

    tracks[2]["references"] = [
        {
            "player": name,
            "label": "KataGo student · No book",
            "learning_hours": 0,
            "game_count_scope": (
                "All games contributing to this student's ladder rating."
            ),
            **_stats(katago[name]),
        }
        for name in sorted(students & katago.keys())
    ]
    game = results["games"]
    return {
        "benchmark": "GoBench",
        "publisher": "Roland Gao",
        "leaderboard_url": "https://rolandgao.com/blog/gobench/",
        "paper_url": "https://rolandgao.com/papers/gobench/",
        "score_source_url": f"{SOURCE}/log/summary/results.json",
        "methodology_url": f"{SOURCE}/docs/methodology.md",
        "results_license": {"spdx_id": "MIT", "url": f"{SOURCE}/LICENSE"},
        "metric": {
            "name": "Elo",
            "higher_is_better": True,
            "anchor": "kata1-random = 0 Elo",
            "method": (
                "Joint regularized Bradley–Terry fit with estimated Black advantage. "
                "All scores and 95% intervals are from the same dated fit."
            ),
        },
        "tracks": tracks,
        "evaluation_settings": {
            "board_size": game["board_size"],
            "komi": game["komi"],
            "rules": (
                "Tromp–Taylor with positional superko"
                if game["rules"] == "tromp-taylor"
                else game["rules"]
            ),
            "move_cap": game["max_moves"],
        },
    }
