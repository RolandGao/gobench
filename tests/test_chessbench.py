"""Offline referee tests, plus an opt-in real Track 2 sandbox game."""

import contextlib
import io
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import chess

from chessbench import assets, game, uci
from chessbench.__main__ import main, report, schedule
from chessbench.assets import RE, SF, Engine
from chessbench.prompt import agent_prompt
from gobench.workspace_runtime import WorkspaceSettings, read_json

FAKE = """#!/usr/bin/env python3
import sys, time
for line in sys.stdin:
    print(line, end="", file=sys.stderr, flush=True)
    if line.startswith("uci "):
        raise AssertionError(line)
    if line.strip() == "uci":
        print("id name fixture", flush=True)
        print("uciok", flush=True)
    elif line.startswith("isready"):
        print("readyok", flush=True)
    elif line.startswith("position"):
        moves = line.split()[3:]
    elif line.startswith("go"):
        print("info depth 1", flush=True)
        REPLY
    elif line.startswith("quit"):
        break
"""
MATE = (
    'print("bestmove", ["f2f3","e7e5","g2g4","d8h4"][len(moves)], '
    '"ponder b1c3", flush=True)'
)


class ChessBenchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "match"

    def engine(self, name, reply=MATE):
        program = self.root / name
        program.write_text(FAKE.replace("REPLY", reply))
        program.chmod(0o755)
        return Engine(name, program, {}, {})

    def run_game(self, folder, white=MATE, black=MATE, moves=None, seconds=2):
        engines = {SF: self.engine(SF, white), RE: self.engine(RE, black)}
        return game.play(
            folder, engines, SF, RE, "test", moves or [], seconds, 600, True
        )

    def test_from_scratch_clock_and_history(self):
        record = self.run_game(self.path)
        self.assertEqual((record["result"], record["reason"]), ("0-1", "checkmate"))
        lines = (self.path / "white/stderr.log").read_text().splitlines()
        self.assertEqual(
            lines[:4], ["uci", "ucinewgame", "isready", "position startpos"]
        )
        self.assertRegex(lines[4], r"^go wtime \d+ btime \d+ winc 600 binc 600$")
        self.assertIn("position startpos moves f2f3 e7e5", lines)
        self.assertGreater(record["events"][2]["remaining_ms"], 2000)
        self.assertNotIn("setoption", " ".join(lines))

    def test_opening_supplied_to_both_and_replay_rejects_edit(self):
        record = self.run_game(self.path, moves=["f2f3", "e7e5"])
        self.assertEqual(len(record["events"]), 4)
        for seat in ("white", "black"):
            self.assertIn(
                "position startpos moves f2f3 e7e5",
                (self.path / seat / "stderr.log").read_text(),
            )
        record["events"][-1]["uci"] = "a7a6"
        with self.assertRaisesRegex(ValueError, "history"):
            game.verify(
                self.path / "game.pgn", record, SF, RE, "test", ["f2f3", "e7e5"]
            )

    def test_forfeits(self):
        for reason, reply in [
            ("protocol", 'print("bestmove a2a3 extra",flush=True)'),
            ("illegal_move", 'print("bestmove 0000",flush=True)'),
            ("illegal_move", 'print("bestmove e7e9",flush=True)'),
            ("exit", "sys.exit(17)"),
            ("timeout", "time.sleep(5)"),
        ]:
            with self.subTest(reason=reason):
                r = self.run_game(
                    self.root / reason,
                    black=reply,
                    seconds=0.35 if reason == "timeout" else 2,
                )
                self.assertEqual((r["result"], r["reason"]), ("1-0", reason))
                self.assertEqual(r["failure"]["engine"], RE)

    def test_draw_after_played_repetition_only(self):
        board = chess.Board()
        for move in ["g1f3", "g8f6", "f3g1", "f6g8"] * 2:
            self.assertIsNone(game.outcome(board))
            board.push_uci(move)
        self.assertEqual(game.outcome(board), ("1/2-1/2", "threefold_repetition"))
        board = chess.Board("7k/8/7K/8/8/8/2R5/8 w - - 99 55")
        self.assertIsNone(game.outcome(board))
        board.push_uci("c2c3")
        self.assertEqual(game.outcome(board)[1], "fifty_moves")

    def test_no_candidate_outside_sandbox(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            main(["--candidate", str(self.root), "--local"])

    def test_both_references_receive_two_search_threads(self):
        machine = {"system": "Linux", "machine": "x86_64", "flags": []}
        program = self.engine("fixture").source
        with (
            mock.patch.object(assets, "CACHE", self.root),
            mock.patch.object(assets, "fetch", return_value=program),
        ):
            engines, _ = assets.prepare(machine, pairs=0, seed=21)
        game.play(self.path, engines, SF, RE, "startpos", [], 2, 600, True)
        for color in ("white", "black"):
            lines = (self.path / color / "stderr.log").read_text().splitlines()
            self.assertIn("setoption name Threads value 2", lines)

    def test_candidate_staging_and_no_symlinks(self):
        self.path.mkdir()
        self.engine("engine").source.rename(self.path / "engine")
        (self.path / "weights").write_bytes(b"weights")
        e = Engine.candidate(self.path)
        e.stage(self.root / "copy")
        self.assertEqual(e.options, {})
        self.assertEqual(set(e.files), {"engine", "weights"})
        (self.path / "weights").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "changed"):
            e.stage(self.root / "other")
        (self.path / "link").symlink_to(self.root)
        with self.assertRaisesRegex(ValueError, "plain files"):
            Engine.candidate(self.path)

    def test_track_2_preparation_prompt(self):
        text = agent_prompt(12, 100, 5, preparation_remaining=3598.2, logical_cpus=2)
        self.assertTrue(
            text.startswith("You are preparing a program that will play chess")
        )
        for phrase in (
            "You should be able to play from scratch, but be ready to be evaluated "
            "with a diverse set of forced openings.",
            "EVALUATION IS CODE-ONLY",
            "`position startpos`",
            "`position startpos moves <moves>`",
            "12-second clock with 100 ms",
            "Test the program through this exact interface",
            "keep a working /workspace/engine at all times",
            "3598.2 seconds of preparation time remaining",
            "Save useful code and notes incrementally",
            "continue improving or testing your program until time expires",
            "1 physical CPU core with 2 logical CPUs",
            "Subagents are disabled.",
        ):
            self.assertIn(phrase, text)
        for detail in ("seed", "IM 4moves", "four moves per side", "color-swapped"):
            self.assertNotIn(detail, text)
        self.assertEqual(agent_prompt(pairs=5), agent_prompt(pairs=100))
        self.assertNotIn("forced openings", agent_prompt(pairs=0))
        self.assertNotIn("seconds of preparation time remaining", agent_prompt())

    def test_large_preparation_does_not_expand_evaluation(self):
        text = agent_prompt(
            preparation_remaining=28800, logical_cpus=30,
            preparation_limits={"cpu_cores": 15, "memory_mib": 65536, "storage_mib": 65536},
        )
        self.assertIn("15 physical CPU cores with 30 logical CPUs", text)
        self.assertIn("65536 MiB RAM and 65536 MiB writable storage", text)
        self.assertIn("1 physical CPU core with 2 logical CPUs, 4096 MiB RAM, "
                      "2048 MiB writable storage", text)
        self.assertEqual(uci.LIMITS, WorkspaceSettings())
        self.assertNotIn("65536", agent_prompt())

    def test_candidate_pairing(self):
        matches = list(
            schedule({"engines": {"Candidate": {}}, "openings": {"1": ["e2e4"]}})
        )
        self.assertEqual(
            [m[:2] for m in matches],
            [("Candidate", SF), (SF, "Candidate")],
        )

    def test_candidate_defaults_to_100_stockfish_games(self):
        self.path.mkdir()
        self.engine("engine").source.rename(self.path / "engine")
        with (
            mock.patch("chessbench.__main__.sys.platform", "linux"),
            mock.patch(
                "chessbench.__main__.host",
                return_value={"system": "Linux", "machine": "x86_64", "flags": []},
            ),
            mock.patch.object(assets, "CACHE", self.root),
            mock.patch.object(
                assets, "fetch", return_value=self.path / "engine"
            ) as fetch,
            mock.patch.object(
                assets, "openings", return_value={str(i): ["e2e4"] for i in range(50)}
            ) as openings,
            mock.patch("chessbench.__main__.run", return_value=0) as run,
        ):
            main(["--candidate", str(self.path), "--output", str(self.root / "out")])
        self.assertEqual(openings.call_args.args[1], 50)
        self.assertFalse(any("reckless" in c.args[0] for c in fetch.call_args_list))
        manifest = run.call_args.args[2]
        self.assertEqual(set(manifest["engines"]), {SF, "Candidate"})
        self.assertEqual(len(list(schedule(manifest))), 100)

    def test_score_and_paired_intervals(self):
        def result(i, score):
            return {
                "white": RE if i % 2 == 0 else SF,
                "black": SF if i % 2 == 0 else RE,
                "failure": None,
                "result": score,
            }

        games = [result(i, s) for i, s in enumerate(["1-0", "0-1", "0-1", "1-0"])]
        r = report(games)
        self.assertEqual(r["chessbench_elo"], 3792)
        self.assertEqual(r["score_ci95"], [0, 1])
        self.assertIsNone(report(games[:2])["elo_difference"])
        self.assertNotIn("chessbench_elo", report(games, rated=False))

    def test_resume_skips_games_and_rejects_changes(self):
        engines = {SF: self.engine(SF), RE: self.engine(RE)}
        args = ["--output", str(self.path), "--local", "--pairs", "1"]
        with (
            mock.patch(
                "chessbench.__main__.prepare",
                return_value=(engines, {"1": ["f2f3", "e7e5"]}),
            ),
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(main(args), 0)
            self.assertFalse(read_json(self.path / "summary.json")["pilot_passed"])
            with mock.patch("chessbench.__main__.play") as play:
                self.assertEqual(main(args + ["--resume"]), 0)
                play.assert_not_called()
                with self.assertRaises(SystemExit):
                    main(args + ["--resume", "--seconds", "30"])

    def test_book_sample_is_stable_and_retains_uci_moves(self):
        book = self.root / "book.zip"
        with zipfile.ZipFile(book, "w") as archive:
            line = b"1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 4. Ba4 Nf6 1/2-1/2\r\n"
            archive.writestr("4moves_openings_V3/IM_4mvs.pgn", line * 11172)
        sample = assets.openings(book, 3, 99)
        self.assertEqual(len(sample), 3)
        self.assertEqual(list(sample), list(assets.openings(book, 100, 99))[:3])
        self.assertEqual(
            next(iter(sample.values())),
            ["e2e4", "e7e5", "g1f3", "b8c6", "f1b5", "a7a6", "b5a4", "g8f6"],
        )

    def test_reckless_needs_all_required_extensions(self):
        machine = {"system": "Linux", "machine": "x86_64", "flags": ["avx2"]}
        self.assertEqual(assets.builds(machine)[1], "linux-generic")
        machine["flags"] += [
            "avx",
            "bmi1",
            "bmi2",
            "abm",
            "movbe",
            "f16c",
            "fma",
            "xsave",
            "sse4_1",
            "sse4_2",
            "ssse3",
            "popcnt",
            "cx16",
            "lahf_lm",
            "avx512f",
        ]
        self.assertEqual(assets.builds(machine)[1], "linux-avx2")
        machine["flags"] += [
            "avx512bw",
            "avx512cd",
            "avx512dq",
            "avx512vl",
            "gfni",
            "avx512vbmi",
            "avx512_vbmi2",
            "avx512_vnni",
            "avx512_bitalg",
        ]
        self.assertEqual(assets.builds(machine)[1], "linux-avx512")

    def test_corrupt_download_rejected(self):
        with mock.patch.object(assets, "CACHE", self.root):
            (self.root / "book.zip").write_bytes(b"corrupt")
            with self.assertRaisesRegex(ValueError, "Invalid cached"):
                assets.fetch("book.zip", assets.BOOK_URL, assets.BOOK_SHA)

    @unittest.skipUnless(
        sys.platform == "linux" and os.getenv("CHESSBENCH_SANDBOX_TEST") == "1",
        "requires Track 2 Linux host",
    )
    def test_linux_sandbox(self):
        src = self.root / "submission"
        src.mkdir()
        program = src / "engine"
        program.write_text(
            FAKE.replace("REPLY", MATE).replace(
                "import sys, time",
                """import sys, time, os
assert os.getcwd() == '/workspace'
assert not os.path.exists('book.zip')
assert not os.path.exists('marker')
open('marker','w').close()""",
            )
        )
        program.chmod(0o755)
        e = Engine.candidate(src)
        record = game.play(
            self.path, {SF: e, RE: e}, SF, RE, "startpos", [], 10, 100, False
        )
        self.assertEqual(record["reason"], "checkmate")
        self.assertTrue(record["cpus"])
        for path in (self.path / "white", self.path / "black"):
            self.assertFalse((path / "disk.img").exists())
            self.assertEqual(read_json(path / "service.json")["cpus"], record["cpus"])
        self.assertFalse((src / "marker").exists())

    @unittest.skipUnless(
        sys.platform == "linux" and os.getenv("CHESSBENCH_SANDBOX_TEST") == "1",
        "requires Track 2 Linux host",
    )
    def test_linux_memory_forfeit(self):
        src = self.root / "submission"
        src.mkdir()
        self.engine("engine", "x = bytearray(160 * 1024**2)").source.rename(
            src / "engine"
        )
        e = Engine.candidate(src)
        with mock.patch.object(uci, "LIMITS", WorkspaceSettings(memory_mib=64)):
            record = game.play(
                self.path, {SF: e, RE: e}, SF, RE, "startpos", [], 10, 100, False
            )
        self.assertEqual((record["reason"], record["result"]), ("memory", "0-1"))
