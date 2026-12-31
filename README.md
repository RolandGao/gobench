# GoBench
paper: https://rolandgao.com/gobench.pdf

Active leaderboard: https://rolandgao.com/blog/gobench/
<img width="1211" height="616" alt="Screenshot 2026-09-20 at 5 14 20 PM" src="https://github.com/user-attachments/assets/91745e05-56b6-4a1b-a3b0-a44cb6724cd9" />



## Setup

Use Python 3.12 or newer. From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
```

## Run

Edit the `CONFIG = ArenaConfig(...)` block near the top of [arena.py](arena.py), then run:

```bash
python arena.py
```

### Experimental opponent selection

Use `python arena.py --pool-elo -n 30` with a new LLM configuration to
estimate the rating the player would earn with equal exposure to every
eligible opponent. The scheduler chooses a color-swapped pair at a time
and allows persistent matchup weaknesses, upsets and lapses. It adds
**Full-pool Elo** to the run report and keeps the conventional ratings.
The alternative `--pool-elo-v2` gives more weight to smooth response
curves and favors competitive games after the opening probes. Both
versions are experimental. See the [target, simulations and KataGo
holdouts](docs/pool-elo.md).

#### Rematch discount

For a new LLM run, add `--diverse-opponents` or set
`llm_diverse_opponents=True` in `ArenaConfig`. The game budget, color swaps,
rating fit, and optional final batch of sampled opponents stay the same.
Saved runs keep their original policy on resume.

The scheduler starts from the configured Elo prior and updates after each
pair. While every game has been a win or every game has been a loss, it
searches farther in that direction by 0.25 rating standard deviations after
the first pair and 0.5 thereafter. A draw or mixed record ends this adjustment.
It divides the predicted gain for each opponent by `1 + 0.1 × prior pairs`
to favor fresh opponents when several are similarly informative. A rematch
remains possible even with a small pool.

The [offline comparison](analysis/README.md#matchmaking) uses archived games
and makes no model calls.

## ChessBench (Track 2.1)

See the [separate chess engine evaluator](docs/chessbench.md) for the
Stockfish–Reckless pilot and the UCI submission interface.

## Summary

Generate a summary of the configured historical runs:

```bash
python arena.py --summary
```
This refreshes the [summary report](log/summary/report.txt) and the compact
[three-track leaderboard](log/summary/benchmark.json) from the same historical runs.

### Automatic website updates

The [Update website](https://github.com/RolandGao/gobench/actions/workflows/update-website.yml) workflow triggers
a Cloudflare rebuild when `log/summary/results.json` or
`log/summary/report.txt` changes on `main`. Commit the regenerated summary files together
so the ratings and replay data describe the same results.

The website embeds charts and leaderboard summaries in its initial HTML at
build time, then refreshes data and loads game replays in the browser.

Setup: create a deploy hook for the `main` branch of the Cloudflare Worker
`rolandgao-github-io` and save its URL as this repository's Actions secret
`WEBSITE_DEPLOY_HOOK`. Keep the hook URL out of source control. Use the workflow's
**Run workflow** button to trigger a rebuild manually. A successful workflow
means Cloudflare accepted the request; check Cloudflare Builds for the final
deployment result.

If another GitHub Actions workflow pushes these files using `GITHUB_TOKEN`,
call the deploy hook from that workflow after the push as well: GitHub does
not start another push workflow for commits made with `GITHUB_TOKEN`.

## Citation
```
@misc{gao2026gobench,
  title = {{GoBench}: Evaluating {LLMs} on the Game of {Go}},
  author = {Gao, Roland},
  year = {2026},
  url = {https://rolandgao.com/gobench.pdf}
}
```

## License

[MIT License](LICENSE)
