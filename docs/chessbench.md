# ChessBench (Track 2.1)

ChessBench evaluates standard chess engines over UCI. It has its own command,
game records, and ratings. It shares the [Track 2 sandbox](setup.md#track-2-with-code-only-evaluation)
with GoBench. The evaluator runs standalone executables without model calls.

## Run the reference match on GCloud

Use an x86-64 Linux VM with the same resource setup as Track 2. Keep the
checkout and output in your home directory. Use Python 3.12 or newer. From
the repository root in the project virtual environment, run

```sh
python -m pip install -e .
python -m chessbench --prepare
CHESSBENCH_SANDBOX_TEST=1 python -m unittest tests.test_chessbench
python -m chessbench --jobs 2 --output untracked_log/chessbench/pilot
```

A standalone checkout can also run with just `python -m pip install chess==1.11.2`
in a fresh virtual environment. No model credentials or KataGo downloads are needed.

- Install `bubblewrap` and the [Track 2 Linux prerequisites](setup.md).
  The host needs systemd, cgroup v2 with cpuset partitions, loop-mounted
  ext4 images, and noninteractive sudo for the same resource helpers.
- Keep one physical core free for the OS. On a VM with two physical cores
  use `--jobs 1`. Each concurrent game leases one other core with all SMT
  siblings. Allow for both engines' memory and storage at once.
- `--prepare` downloads [Stockfish 19](https://github.com/official-stockfish/Stockfish/releases/tag/sf_19),
  [Reckless 0.9.0](https://github.com/codedeliveryservice/Reckless/releases/tag/v0.9.0)
  and [Stefan Pohl’s IM 4moves V3](https://www.sp-cc.de/downloads--links.htm)
  under `downloads/chessbench/`. The runner checks pinned SHA-256 digests
  on every invocation. Networks are embedded in the reference binaries.
  Stockfish uses its universal build. Reckless uses the compatible AVX-512,
  AVX2 or generic build selected from Linux CPU flags.
- Repeat the match command with `--resume` after an interruption. The runner
  checks the manifest, replays finished PGNs and restarts unfinished games
  from their openings. You can change `--jobs`. Infrastructure errors stop the
  run and leave a diagnostic in the affected game directory.

The default pilot plays 20 distinct openings, twice each with colors reversed.
The pilot passes when at least 40 sandboxed book games replay correctly with
no forfeits. A reference forfeit yields a nonzero exit status.

For a quick **unrated** test on Apple Silicon or Linux x86-64, use

```sh
python -m chessbench --local --pairs 1 --seconds 4 --increment 0.05 --output untracked_log/chessbench/smoke
```

Local mode runs only the pinned references without Linux isolation. It
pauses the waiting process group and cannot qualify as a pilot.

## Eight-hour multicore preparation

Run `python -m chessbench.prepare` from the repository root on a dedicated
Linux VM with 16 physical cores and two threads per core. This profile uses
GPT-6.3 Astra High through the host Codex login. It leases all 32 logical
CPUs during preparation. On the benchmark VM, host services share core zero.
The preparation sandbox has 64 GiB RAM and a 64 GiB writable volume.
Use a filesystem with reflink support or allow space for a second volume
while publishing the immutable checkpoint.

The trainer exports only the frozen workspace to
`untracked_log/chessbench/astra63-16c/8h/submission`. Scratch files in
`/tmp` stay in the private checkpoint. After preparation exits, run

```sh
root=untracked_log/chessbench/astra63-16c/8h
python -m chessbench --candidate "$root/submission" --jobs 15 --output "$root/match"
```

Each game still has a dedicated physical core, including both hardware
threads. Each engine has 4 GiB RAM and a fresh 2 GiB filesystem. Reserve
core zero for the host during evaluation. Reduce the job count if free
space is limited.

## Evaluate an agent's engine

```sh
python -m chessbench --prompt
python -m chessbench --candidate /path/to/submission --jobs 2 --output untracked_log/chessbench/agent-01
```

The first command previews the [Track 2 preparation prompt](../chessbench/prompt.py)
adapted for chess. It asks the engine to play from scratch and handle diverse
forced openings. The book, depth and sample size stay private. The preview
omits the live preparation time and logical CPU count. A preparation harness
can pass those to `agent_prompt` as `preparation_remaining` (seconds) and
`logical_cpus`.
Give the agent the prompt in a separate preparation workspace. Keep the
repository, engine downloads, book, seed and logs outside that workspace.
The evaluator accepts an already prepared directory containing an executable
named `engine` and its supporting files. Use ordinary files and directories
without symlinks. Every game starts from a fresh copy in `/workspace`.

The standard candidate run plays **100 games against Stockfish 19** on 50
openings with colors reversed. Reckless is only used for the reference pilot.
Candidate runs skip the Reckless download. Each opening supplies four
moves per side, with no clock cost or increment. The referee samples without
replacement from 11,172 lines using `--seed` (default 21). Use a private seed
for a held-out run and keep it fixed across submissions. The engine sees
only the current game's move history. It must also be able to play from the
initial position. Use `--pairs 0` in a separate output directory for an
unrated pair from move one against Stockfish.

Use the same `--pairs`, `--seconds`, and `--increment` overrides with
`--prompt` and the match command. Times are in seconds on the command line.

## Engine interface

The referee runs `/workspace/engine` once per game. Flush each reply on stdout.
The referee retains up to 1 MiB of stderr per engine.

| Referee sends | Engine replies |
| --- | --- |
| `uci` | Identification, optional settings, then `uciok` |
| `ucinewgame` followed by `isready` | `readyok` |
| `position startpos` or `position startpos moves <full history>` | No reply |
| `go wtime <ms> btime <ms> winc 600 binc 600` | Optional `info` lines, then one legal move such as `bestmove e2e4` |
| `quit` | Exit |

Every search receives the position and both clocks. Use promotion suffixes
such as `e7e8q`. The referee ignores a trailing `ponder` suggestion.

## Match and scoring rules

Each side gets **60 seconds plus 0.6 seconds per legal move** by default.
These are wall clocks without CCRL hardware calibration. Startup and active
responses count. The referee excludes sandbox setup, freeze and thaw operations,
and freezes the waiting engine's cgroup. Each engine gets 4 GiB RAM, 2 GiB
of writable disk including the submission, and 256 tasks. Swap, network,
GPU and external tablebases are disabled. Native CPU optimizations are allowed.
Stockfish and Reckless each use two search threads and 256 MiB hash. Choose
a VM with two logical CPUs per physical core so both threads can run at once.
Candidates manage their own threads and memory within the same sandbox limits.

The [referee](../chessbench/game.py) uses python-chess for move legality,
mate, stalemate and insufficient material. It automatically draws on an actual
third occurrence or 100 half-moves without a capture or pawn move, with mate
taking precedence. Engine evaluations never determine the outcome. Timeouts,
engine exits, out-of-memory kills and invalid moves lose the game.

`run.json` records hardware, options, hashes and opening lines. Each
`game-*/` includes a PGN, `result.json` with clocks and termination, and
seat logs. `summary.json` gives wins, draws, losses, forfeits and score
fraction with half a point per draw. For rated games it estimates each
matchup's Elo difference as `400 log10(score / (1 - score))`. It adds the
Stockfish difference to **3792**, the single-CPU Stockfish 19 value on the
[December 12, 2026 CCRL Blitz list](https://computerchess.org.uk/404/rating_list_all.html).
Reckless's rating is estimated independently in the pilot. ChessBench ratings
are specific to these match conditions.

The 95% bootstrap intervals resample whole color pairs. A null Elo value
indicates a score at an endpoint. When all pairs have identical scores,
the report omits the bootstrap interval.
