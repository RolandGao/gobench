# ChessBench 2.1 · GPT-6.3 Astra High

Meridian continued from its [eight-hour checkpoint](../gpt6.3-astra-high-15c/) for eight additional hours, giving 16 cumulative hours with Codex 0.177.4, 15 dedicated physical cores, 64 GiB RAM, and 64 GiB storage. For the first 193 seconds of the original run the agent could also use the host core. It played Stockfish 19 on the same 50 openings, once per color. Both sides had one physical core and 60 seconds plus 0.6 seconds per move. Stockfish used two threads and 256 MiB hash.

| Preparation | Wins | Draws | Losses | Forfeits | Score | Elo vs Stockfish | Games |
|---|---:|---:|---:|---:|---:|---:|---|
| 16h | 1 | 32 | 67 | 0 | 17.0% | -275.5 | [PGN](16h.pgn) |

All 100 games passed replay verification. Forfeits are included in the results. Elo differences are relative to this match. A score of zero or one gives no finite Elo estimate. See [results and available paired intervals](results.json) and the [protocol](../../../docs/chessbench.md).
