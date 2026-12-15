# ChessBench 2.1 · GPT-6.3 Astra High

The engine was developed from scratch in eight hours with Codex 0.177.4, 15 dedicated physical cores, 64 GiB RAM, and 64 GiB storage. For the first 193 seconds the agent could also use the host core. It played Stockfish 19 on 50 openings, once per color. Both sides had one physical core and 60 seconds plus 0.6 seconds per move. Stockfish used two threads and 256 MiB hash.

| Preparation | Wins | Draws | Losses | Forfeits | Score | Elo vs Stockfish | Games |
|---|---:|---:|---:|---:|---:|---:|---|
| 8h | 0 | 27 | 73 | 0 | 13.5% | -322.7 | [PGN](8h.pgn) |

All 100 games passed replay verification. Forfeits are included in the results. Elo differences are relative to this match. A score of zero or one gives no finite Elo estimate. See [results and available paired intervals](results.json) and the [protocol](../../../docs/chessbench.md).
