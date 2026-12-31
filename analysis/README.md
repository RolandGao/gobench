# Research commands

Install the repository with `python3 -m pip install -e .`. Run commands from the
repository root using `python3 -m analysis.<module>`; every command supports
`--help`. Default paths resolve to this checkout. Explicit relative paths are
relative to your working directory.

| Module | Purpose | Default data/output location |
| --- | --- | --- |
| `audit_superko` | Replay historical legality and optional native verification | `data/audits/superko/` |
| `audit_passing` | Judge passing losses with supplied KataGo models | `data/audits/passing/` |
| `audit_passing_visits` | Fresh-search budget sweeps at selected positions | `data/audits/passing/` |
| `audit_passing_networks` | Compare networks at passing-loss positions | `data/audits/passing/` |
| `audit_native_selfmatches` | Generate and audit native self-matches | `untracked_log/` |
| `benchmark_katago_selfplay` | Measure native self-play timing | `log/katago_selfplay_benchmark.json` |
| `katago_book_crawl`, `katago_book_render` | Convert an extracted KataGo 9x9 book into a Track 3 tutorial | `data/tutorials/` |
| `katago_book_student`, `katago_book_evaluate` | Build a Track 3 book tutorial from logged opponent moves and probes of the student's own moves, with KataGo losses for moves the book does not list | `data/tutorials/` |
| `matchmaking_ablation` | Replay matchmaking variants | CSV paths supplied through CLI |
| `pool_elo` | Compare schedulers against a known equal-exposure target, or check predictions on actual Track 1 schedules | Console and optional CSV |
| `pool_holdout` | Hide each rated KataGo player and replay both full-pool versions and two baselines | Output directory supplied through CLI |
| `placement_search` | Tune 30-game matchmaking and Elo estimation on held-out KataGo players | Output directory supplied through CLI |
| `color_advantage_model` | Fit and compare color-advantage models | `data/color_advantage/` |
| `color_advantage_all_models_player_split_experiment` | Compare models on player splits | Output path supplied through CLI |
| `plot_black_advantage_top_models` | Plot fitted Black advantage | `paper/` |
| `extract_paper_results` | Export a portable paper dataset | `data/paper_results.json` |
| `plot_elo_comparison` | Plot Elo and efficiency comparisons | `paper/` |
| `plot_report_llm_costs` | Plot LLM cost/rating comparisons | `paper/` |
| `plot_summary_details` | Plot Astra/Sol learning-time results and the color function | `data/paper_learning_results.json`, `log/summary/results.json` → `paper/` |
| `analyze_simplebench_correlation` | Compare GoBench with SimpleBench results | Console |
| `rollout_book_search` | Search for book moves that make a student-strength KataGo bot beat a stronger one | State directory supplied through CLI (`untracked_log/rollout_book/`) |
| `rollout_book_render` | Rank the search's fixes and write a tutorial file under a token cap, or a Track 3.5 book under a move limit | `data/tutorials/` |
| `rollout_book_eval` | Play the proxy with and without tutorial books in fresh games | Console, optional JSON lines |
| `rollout_book_teachers` | Compare the networks that proposed the book moves | Console |
| `book_to_tutorial` | Write a Track 3.5 opening book as a tutorial file for a language model | Output path supplied through CLI |

Inspect a command before running an experiment:

```bash
python3 -m analysis.audit_superko --help
python3 -m analysis.audit_passing_networks --all-b6c96 --dry-run
python3 -m analysis.matchmaking_ablation --help
python3 -m analysis.extract_paper_results --help
```

Native studies need installed KataGo assets and may run substantial searches.
The SimpleBench comparison reads external results. Use `--output` where
available to keep a fresh experiment separate
from a published artifact. The network passing audit requires `--resume` to
continue an existing output.

`passing_common.py` contains shared area scoring, historical case selection,
full-history replay, fresh-search probing, and atomic JSON checkpoint writing.
The distinct studies retain their own command-line interfaces and reports.

`historical_fixtures.py` reads the retired games and bot settings in
[tests/fixtures/](../tests/fixtures/README.md) for historical passing sweeps
and native verification of the published superko audit. Fresh audits of `log/`
cover only the run directories still present there.

### Matchmaking

To test non-monotonic matchups and different amounts of randomness, run
the [full-pool Elo study](../docs/pool-elo.md). The first command simulates
games on the historical opponent ladder. The second scores next-pair
predictions on existing API games. Both run locally without model calls.

```bash
python3 -m analysis.pool_elo --players 128 --repeats 32 --games 30 --seed 319027 --output untracked_log/pool-elo/study.csv
python3 -m analysis.pool_elo --archive-check
```

Use `--scenarios cyclic matchups` to focus on matchup effects. The CSV
separates the scheduler from the rating estimator and reports intermediate
results at 10, 20, 24 and 30 games when the budget allows.
Add `--version 2` to evaluate the second model or `--pool-only` to
skip the other schedulers in the synthetic experiment.

#### Leave one KataGo player out

```bash
python3 -m analysis.pool_holdout --workers 5 --repeats 128 --games 30 --seed 90217 --output untracked_log/pool-holdout/replay
python3 -m analysis.pool_holdout --workers 5 --repeats 64 --games 30 --seed 563703 --reserve --output untracked_log/pool-holdout/reserved
```

Each run writes `players.csv`, `summary.csv` and `contrasts.csv`. The last
file reports V2 minus each competing method and a paired bootstrap over
players at the requested budget. The `track1` rows use the
ordinary Track 1 player pool, `extra` covers the other rated players, and
`all` includes both. The fixed zero-Elo anchor is excluded as a subject.
Use `estimate=pool` for each full-pool method and `estimate=sample` for the
conventional rating on each schedule. The `equal` target gives equal weight
to supported opponents in both colors. The other target is the historical
KataGo rating by default or a rating fitted to separate scoring games with
`--reserve`. See the [method and results](../docs/pool-elo.md#katago-holdouts).

#### Optimize for historical KataGo Elo

Run the [placement search](../docs/katago-placement.md) to select a rule on
other players before testing each held-out player.

```bash
python3 -m analysis.placement_search --workers 5 --output untracked_log/elo-search --checks
```

Read `comparison.csv` for one row per player. A positive `elo_saved` means
lower RMSE than current. The `reserved_` files score against separate games.
Omit `--checks` to skip the extra splits, reshuffled groups and simulations.

#### Historical replay

Compare the default scheduler and the experimental `--diverse-opponents`
policy offline with the same initial rating prior and game budget.

```bash
python3 -m analysis.matchmaking_ablation --arena-prior --max-games 30 --algorithm maximum_information_gain
python3 -m analysis.matchmaking_ablation --arena-prior --max-games 30 --algorithm diverse_information_gain
```

Each command hides a player's games, selects opponents with available
records in both colors, and samples the archived results without replacement.
The reported error uses the full-history KataGo rating as its reference.
Use multiple `--seed` values to check repeatability. The ablation refits the
whole ladder after each pair and can include multi-playout players. The live
LLM scheduler holds historical opponent ratings fixed and excludes those
players. Omit `--arena-prior` to reproduce the original ablation prior.
