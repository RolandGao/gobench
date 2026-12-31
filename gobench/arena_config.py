"""Supporting arena configuration, player pools, and named run profiles.

Edit CONFIG and _FINAL_RUNS in arena.py for the default experiment and history.
Edit the pools, report exclusions, or named profiles here.
"""

from dataclasses import dataclass, replace

from gobench.strategies import KATAGO_NETWORKS
from gobench.tutorial import BOOK_STUDENT
from gobench.workspace_runtime import WorkspaceSettings


@dataclass(frozen=True)
class ArenaConfig:
    """Settings intentionally edited when defining a new arena run.

    Active players receive scheduled games; opponent players are who they may face.
    The active list also determines whether the run uses KataGo or LLM execution.
    The KataGo backend independently selects the CPU or CUDA engine build.
    """

    active_players: tuple[str, ...]
    opponent_players: tuple[str, ...]
    total_games: int
    batch_games: int
    past_run_names: tuple[str, ...]
    ignore_players: tuple[str, ...] = ()
    katago_backend: str = "cpu"
    active_player_prior_elo_mean: float = 0.0
    active_player_prior_elo_sd: float = 10_000.0
    katago_gain_top_p: float = 1.0
    # LLM runs pick the maximum-gain opponent two games at a time until the
    # player's 95% CI half-width is at most this many Elo, then sample all
    # remaining games at once in proportion to gain (top-p nucleus). None keeps
    # maximum-gain pairs to the end.
    llm_sampling_ci_half_width: float | None = 100.0
    llm_sampling_top_p: float = 0.95
    workspace: WorkspaceSettings = WorkspaceSettings()
    # Experiment for the deterministic LLM pairs only. A saved run keeps
    # its original policy, including when resumed on a different host.
    llm_diverse_opponents: bool = False
    # Target equal exposure to the eligible roster. Always update after a pair.
    llm_pool_elo: bool = False
    llm_pool_elo_version: int = 1


# Temperature variants present in the canonical 2026-08-10 arena report.
_TEMPERATURE_PLAYER_POOL = (
    "kata1-b6c96-s16525312-d2925067-temp-0.5",
    "kata1-b6c96-s14649344-d2727367-temp-0.3",
    "kata1-b6c96-s16525312-d2925067-temp-0.7",
    "kata1-b6c96-s13733120-d2631546-temp-0.3",
    "kata1-b6c96-s13733120-d2631546-temp-0.5",
    "kata1-b6c96-s12849664-d2510774-temp-0.5",
    "kata1-b6c96-s11888896-d2416753-temp-0.5",
    "kata1-b6c96-s14649344-d2727367-temp-0.9",
    "kata1-b6c96-s10014464-d2201128-temp-0.3",
    "kata1-b6c96-s13733120-d2631546-temp-0.9",
    "kata1-b6c96-s8982784-d2082583-temp-0.3",
    "kata1-b6c96-s8080640-d1961030-temp-0.3",
    "kata1-b6c96-s8982784-d2082583-temp-0.5",
    "kata1-b6c96-s8080640-d1961030-temp-0.5",
    "kata1-b6c96-s8982784-d2082583-temp-0.7",
    "kata1-b6c96-s10014464-d2201128-temp-0.9",
    "kata1-b6c96-s8080640-d1961030-temp-0.7",
    "kata1-b6c96-s4136960-d1510003-temp-0.3",
    "kata1-b6c96-s5214720-d1690538-temp-0.5",
    "kata1-b6c96-s4136960-d1510003-temp-0.5",
    "kata1-b6c96-s5214720-d1690538-temp-0.7",
    "kata1-b6c96-s6127360-d1754797-temp-0.9",
    "kata1-b6c96-s4136960-d1510003-temp-0.7",
    "kata1-b6c96-s4136960-d1510003-temp-0.9",
    "kata1-b6c96-s1995008-d1329786-temp-0.3",
    "kata1-b6c96-s938496-d1208807-temp-0.3",
    "kata1-b6c96-s1995008-d1329786-temp-0.9",
    "kata1-b6c96-s1248000-d550347-temp-0.3",
)


# Canonical KataGo opponent pool from the 2026-08-10 arena report: all KataGo
# players except zhizi, including the fixed random anchor.
_CURRENT_PLAYER_POOL = (
    "kata1-random",
    *(
        network.name
        for network in KATAGO_NETWORKS
        if network.name != "kata1-zhizi-b40c768nbt-fdx6c"
    ),
    *_TEMPERATURE_PLAYER_POOL,
    "kata1-b28c512nbt-s12313658112-d5687582971-playouts60",
    "kata1-b28c512nbt-s12313658112-d5687582971-playouts600",
    "kata1-b28c512nbt-s8566598912-d4691918754-playouts60",
    "kata1-b28c512nbt-s8566598912-d4691918754-playouts600",
    "kata1-b28c512nbt-s7229617920-d4333415784-playouts60",
    "kata1-b28c512nbt-s7229617920-d4333415784-playouts600",
    "kata1-b18c384nbt-s9761732864-d4253420187-playouts60",
    "kata1-b18c384nbt-s9761732864-d4253420187-playouts600",
)


_NO_MULTI_PLAYOUT_PLAYER_POOL = tuple(
    name for name in _CURRENT_PLAYER_POOL if "-playouts" not in name
)

_CHEAP_B6C96_PLAYER_POOL = tuple(
    name for name in _CURRENT_PLAYER_POOL if name.startswith("kata1-b6c96-")
)

_MULTI_PLAYOUT_PLAYER_POOL = tuple(
    name for name in _CURRENT_PLAYER_POOL if "-playouts" in name
)


def _llm_player_name(model, agentic_harness="api"):
    """Return the canonical model-agentic-harness player name."""
    return f"{model}-{agentic_harness}"


_OPENROUTER_PLAYERS = (
    _llm_player_name("qwen3.8-max-high"),
    _llm_player_name("kimi-k3-high"),
    _llm_player_name("muse-spark-1.2-openrouter-high"),
)


_CODEX_TRAINING_SECONDS = {
    f"codex-{hours}h": hours * 3600 for hours in (0, 1, 2, 4, 8)
}
_CODEX_WORKSPACE_HARNESSES = frozenset(_CODEX_TRAINING_SECONDS)
_CODEX_WORKSPACE_PLAYERS = {
    harness: tuple(
        _llm_player_name(f"{model}-{effort}", harness)
        for model in ("gpt5.6-sol", "gpt5.6-luna")
        for effort in ("low", "high", "max")
    )
    for harness in _CODEX_TRAINING_SECONDS
}

# Track 2 with Claude Code: the same preparation durations, checkpoint
# protocol, sandbox, and resource limits as the Codex harnesses.
_CLAUDE_CODE_TRAINING_SECONDS = {
    f"claude-code-{hours}h": hours * 3600 for hours in (0, 1, 2, 4, 8)
}
_CLAUDE_CODE_WORKSPACE_HARNESSES = frozenset(_CLAUDE_CODE_TRAINING_SECONDS)
_CLAUDE_CODE_WORKSPACE_PLAYERS = {
    harness: (_llm_player_name("claude-opus-5-5-high", harness),)
    for harness in _CLAUDE_CODE_TRAINING_SECONDS
}

# Track 2 code-only evaluation: the same Codex preparation, sandbox, and
# resource limits, but each evaluation game runs only the agent's
# /workspace/engine GTP program, with no model calls.
# A clock tag such as "-60s" fixes the evaluation clock per game; untagged
# harnesses use WorkspaceSettings.evaluation_seconds from the configuration.
_ENGINE_EVALUATION_CLOCKS = {"": None, "-60s": 60}
_CODEX_ENGINE_TRAINING_SECONDS = {
    f"codex-engine{clock}-{hours}h": hours * 3600
    for clock in _ENGINE_EVALUATION_CLOCKS for hours in (0, 1, 2, 4, 8)
}
_CODEX_ENGINE_WORKSPACE_HARNESSES = frozenset(_CODEX_ENGINE_TRAINING_SECONDS)
# The same code-only evaluation after a Claude Code preparation session.
_CLAUDE_CODE_ENGINE_TRAINING_SECONDS = {
    f"claude-code-engine{clock}-{hours}h": hours * 3600
    for clock in _ENGINE_EVALUATION_CLOCKS for hours in (0, 1, 2, 4, 8)
}
_CLAUDE_CODE_ENGINE_WORKSPACE_HARNESSES = frozenset(_CLAUDE_CODE_ENGINE_TRAINING_SECONDS)
_WORKSPACE_EVALUATION_SECONDS = {
    f"{prefix}{clock}-{hours}h": seconds
    for prefix in ("codex-engine", "claude-code-engine")
    for clock, seconds in _ENGINE_EVALUATION_CLOCKS.items() if seconds is not None
    for hours in (0, 1, 2, 4, 8)
}
_WORKSPACE_HARNESSES = (
    _CODEX_WORKSPACE_HARNESSES
    | _CODEX_ENGINE_WORKSPACE_HARNESSES
    | _CLAUDE_CODE_WORKSPACE_HARNESSES
    | _CLAUDE_CODE_ENGINE_WORKSPACE_HARNESSES
)


def _workspace_training_seconds(harness):
    """Preparation time fixed by a workspace harness name."""
    for durations in (
        _CODEX_TRAINING_SECONDS,
        _CODEX_ENGINE_TRAINING_SECONDS,
        _CLAUDE_CODE_TRAINING_SECONDS,
        _CLAUDE_CODE_ENGINE_TRAINING_SECONDS,
    ):
        if harness in durations:
            return durations[harness]
    raise KeyError(harness)


def _workspace_evaluation_seconds(harness, default):
    """Evaluation clock per game fixed by a harness name, else the configured default."""
    return _WORKSPACE_EVALUATION_SECONDS.get(harness, default)


# Track 3 tutorial distillation: <target>-tutorial<subtrack>-<learner>-<hours>h.
# The target is a Track 1 multi-turn player that reads the tutorial and answers
# student calls; the learner is a Track 2 workspace model without its duration.
_TUTORIAL_PLAYERS = {
    f"gpt6-astra-tutorial{subtrack}-{hours}h": _llm_player_name(
        "gpt6-astra-high-api-multi",
        f"tutorial{subtrack}-gpt6-astra-high-codex-{hours}h",
    )
    for subtrack in ("3.1", "3.2", "3.3", "3.4")
    for hours in (1, 2, 4, 8)
} | {
    f"claude-opus-5-5-tutorial{subtrack}-{hours}h": _llm_player_name(
        "claude-opus-5-5-high-api-multi",
        f"tutorial{subtrack}-claude-opus-5-5-high-claude-code-{hours}h",
    )
    for subtrack in ("3.1", "3.2", "3.3", "3.4")
    for hours in (1, 2, 4, 8)
} | {
    # 3.4 with a $200 student budget instead of the default $50.
    "gpt6-astra-tutorial3.4-200usd-4h": _llm_player_name(
        "gpt6-astra-high-api-multi",
        "tutorial3.4-200usd-gpt6-astra-high-codex-4h",
    ),
    "claude-opus-5-5-to-gpt6-astra-tutorial3.4-200usd-4h": _llm_player_name(
        "gpt6-astra-high-api-multi",
        "tutorial3.4-200usd-claude-opus-5-5-high-claude-code-4h",
    ),
    "fable-5.2-to-gpt6-astra-tutorial3.4-200usd-4h": _llm_player_name(
        "gpt6-astra-high-api-multi",
        "tutorial3.4-200usd-fable-5.2-high-claude-code-4h",
    ),
    "gpt6.2-astra-to-gpt6-astra-tutorial3.4-200usd-4h": _llm_player_name(
        "gpt6-astra-high-api-multi",
        "tutorial3.4-200usd-gpt6.2-astra-high-codex-4h",
    ),
    # A fixed tutorial file instead of a learned one (data/tutorials/).
    "gpt6-astra-tutorial-file-katago_book_9x9tt": _llm_player_name(
        "gpt6-astra-high-api-multi",
        "tutorial-file-katago_book_9x9tt",
    ),
    # The book aimed at this student's mistakes (analysis/katago_book_student.py).
    "gpt6-astra-tutorial-file-katago_book_9x9tt_v2": _llm_player_name(
        "gpt6-astra-high-api-multi",
        "tutorial-file-katago_book_9x9tt_v2",
    ),
    # Books of the moves that made a 2241-Elo KataGo bot beat a 2603-Elo one most
    # often (analysis/rollout_book_search.py), cut to 2,000 and 5,000 tokens.
    "gpt6-astra-tutorial-file-rollout_book_2k": _llm_player_name(
        "gpt6-astra-high-api-multi",
        "tutorial-file-rollout_book_2k",
    ),
    "gpt6-astra-tutorial-file-rollout_book_5k": _llm_player_name(
        "gpt6-astra-high-api-multi",
        "tutorial-file-rollout_book_5k",
    ),
}


# Track 3.5 opening books: <student network>-book3.5-<learner>-<hours>h. The
# student is a KataGo bot that follows the learner's book against one opponent.
_BOOK_PLAYERS = {
    f"book3.5-{short}-{hours}h": f"{BOOK_STUDENT}-book3.5-{learner}-{hours}h"
    for short, learner in (
        ("gpt6-astra", "gpt6-astra-high-codex"),
        ("gpt6.2-astra", "gpt6.2-astra-high-codex"),
        ("gpt6.3-astra", "gpt6.3-astra-high-codex"),
        ("claude-opus-5-5", "claude-opus-5-5-high-claude-code"),
        ("claude-opus-5-6", "claude-opus-5-6-high-claude-code"),
        ("fable-5.2", "fable-5.2-high-claude-code"),
    )
    for hours in (1, 2, 4, 8)
}
# KataGo-only games cost nothing, so a book is measured to about +-3 points.
_BOOK_GAMES = 1000


_IGNORED_REPORT_PLAYERS = (
    "gpt5.6-sol-low-codex-single",
    "gpt5.6-luna-max-codex-single",
    "gpt5.6-luna-low-codex-single",
    "gpt5.6-luna-high-codex-single",
    "qwen3.8-max-high-api",
)


def build_run_types(past_run_names):
    """Build named profiles using the historical runs selected in arena.py."""

    def _llm_run_config(active_players, *, total_games=20):
        """Shared defaults for the paired-color LLM experiment profiles."""
        return ArenaConfig(
            active_players=active_players,
            opponent_players=_CURRENT_PLAYER_POOL,
            total_games=total_games,
            batch_games=2,
            past_run_names=past_run_names,
            ignore_players=_IGNORED_REPORT_PLAYERS,
            active_player_prior_elo_mean=2000.0,
            active_player_prior_elo_sd=1000.0,
        )

    # Every selectable profile is an ArenaConfig defined here. Filtered selections
    # are available as _CHEAP_B6C96_PLAYER_POOL, _NO_MULTI_PLAYOUT_PLAYER_POOL, and
    # _MULTI_PLAYOUT_PLAYER_POOL.
    return {
        "katago_only": ArenaConfig(
            active_players=tuple(
                name for name in _CURRENT_PLAYER_POOL if name != "kata1-random"
            ),
            opponent_players=_CURRENT_PLAYER_POOL,
            total_games=100000,
            batch_games=4000,
            past_run_names=(),
            ignore_players=_IGNORED_REPORT_PLAYERS,
        ),
        "katago_cheap_only": ArenaConfig(
            active_players=_CHEAP_B6C96_PLAYER_POOL,
            opponent_players=("kata1-random", *_CHEAP_B6C96_PLAYER_POOL),
            total_games=500,
            batch_games=250,
            past_run_names=(),
            ignore_players=_IGNORED_REPORT_PLAYERS,
        ),
        "katago_cheap_and_medium": ArenaConfig(
            active_players=tuple(
                name for name in _NO_MULTI_PLAYOUT_PLAYER_POOL if name != "kata1-random"
            ),
            opponent_players=_NO_MULTI_PLAYOUT_PLAYER_POOL,
            total_games=500,
            batch_games=250,
            past_run_names=past_run_names,
            ignore_players=_IGNORED_REPORT_PLAYERS,
        ),
        "60_and_600_playouts_katago": ArenaConfig(
            active_players=_MULTI_PLAYOUT_PLAYER_POOL,
            opponent_players=_CURRENT_PLAYER_POOL,
            total_games=20000,
            batch_games=2000,
            past_run_names=past_run_names,
            ignore_players=_IGNORED_REPORT_PLAYERS,
            active_player_prior_elo_mean=4200.0,
            active_player_prior_elo_sd=500.0,
            katago_gain_top_p=0.95,
            katago_backend="cuda",
        ),
        "one_llm": _llm_run_config(("gpt-5.4-low-api",)),
        **{
            name: _llm_run_config((name,), total_games=30)
            for name in (
                "gpt6.3-astra-low-api-multi",
                "gpt6.3-astra-high-api-multi",
                "gpt6.2-sol-low-api-multi",
                "gpt6.1-terra-low-api-multi",
                "claude-opus-5-5-low-api-multi",
                "claude-opus-5-6-high-api-multi",
            )
        },
        **{
            name: _llm_run_config((name,), total_games=300)
            for name in (
                f"claude-opus-5-6-high-claude-code-engine-60s-{hours}h" for hours in (2, 4, 8)
            )
        },
        **{
            name: _llm_run_config((name,), total_games=300)
            for name in (
                f"gpt6.3-astra-high-codex-engine-60s-{hours}h" for hours in (1, 2, 4, 8)
            )
        },
        "many_llm": _llm_run_config(("gpt-5.4-low-api", "gpt5.6-sol-low-api")),
        **{
            harness: replace(
                _llm_run_config(players),
                workspace=WorkspaceSettings(
                    training_seconds=_CODEX_TRAINING_SECONDS[harness]
                ),
            )
            for harness, players in _CODEX_WORKSPACE_PLAYERS.items()
        },
        **{
            harness: replace(
                _llm_run_config(players),
                workspace=WorkspaceSettings(
                    training_seconds=_CLAUDE_CODE_TRAINING_SECONDS[harness]
                ),
            )
            for harness, players in _CLAUDE_CODE_WORKSPACE_PLAYERS.items()
        },
        **{
            profile: _llm_run_config((player,))
            for profile, player in _TUTORIAL_PLAYERS.items()
        },
        **{
            profile: _llm_run_config((player,), total_games=_BOOK_GAMES)
            for profile, player in _BOOK_PLAYERS.items()
        },
        "result_aggregation": _llm_run_config(_OPENROUTER_PLAYERS, total_games=0),
    }
