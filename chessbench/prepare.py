"""Eight-hour ChessBench preparation on a dedicated 16-core VM."""

import fcntl
import shutil
import tempfile
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import arena
from gobench.workspace_runtime import (
    CoreLease, WorkspaceError, atomic_json, physical_cores, read_json,
)

from .assets import Engine
from .prompt import agent_prompt
from .uci import LIMITS

PLAYER = "gpt6.3-astra-high-codex-engine-60s-8h"
ROOT = Path("untracked_log/chessbench/astra63-15c/8h")
PREPARATION = {"cpu_cores": 15, "memory_mib": 65536, "storage_mib": 65536}


def prompt(remaining=None):
    return agent_prompt(
        pairs=50, preparation_remaining=remaining,
        logical_cpus=30, preparation_limits=PREPARATION,
    ) + (
        "\n\nA future run may continue from this checkpoint with additional "
        "preparation time. The current run still ends after eight hours total. "
        "Have your strongest working engine ready for evaluation by then. "
        "Leave brief notes on what worked, how to resume, and what to try next. "
        "Keep useful training data and checkpoints in /tmp, which is preserved "
        "in the preparation image. The evaluation engine must run from "
        "/workspace without those files."
    )


class ChessPreparation(arena._CodexEngineGameClient):
    INTERFACE = "uci"
    checkpoint_dirname = "chess-checkpoints"

    def _prepare(self):
        cores = physical_cores()
        if len(cores) - 1 != PREPARATION["cpu_cores"] or any(len(c) != 2 for c in cores):
            raise WorkspaceError("Expected 16 physical cores with two threads each")
        if self.settings.training_seconds != 28800 or self.settings.evaluation_seconds != 60:
            raise WorkspaceError("Unexpected preparation or match clock")
        self.settings = replace(
            self.settings, memory_mib=PREPARATION["memory_mib"],
            storage_mib=PREPARATION["storage_mib"],
        )
        # This client only trains. The UCI referee starts fresh single-core
        # volumes for both seats, independently of this preparation image.
        spec = {
            **self.settings.manifest(), **PREPARATION,
            "cpu_allocation": "exclusive_worker_cores_all_siblings",
            "player": self.player_name, "model": self.player.model,
            "effort": self.player.level, **self._runtime_specification(),
            "benchmark": "ChessBench 2.1", "prompt_template": prompt(),
            "increment_ms": 600, "evaluation_limits": LIMITS.manifest(),
        }
        self.checkpoint_root.mkdir(parents=True, exist_ok=True)
        with (self.checkpoint_root / "preparation.lock").open("a+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self._resource_lock = CoreLease(all_workers=True)
            self._ensure_checkpoint(spec)

    def _preparation_prompt(self):
        return prompt(self._clock.remaining)

    def _capture_preparation_outputs(self, preparation):
        # The trainer is stopped. Copy only its public workspace, excluding
        # Codex home, scratch data and the host's logs and credentials.
        source = Engine.candidate(self.cwd)
        target = self.run_dir / "submission"
        if not target.exists():
            with tempfile.TemporaryDirectory(dir=self.run_dir) as tmp:
                stage = Path(tmp) / "submission"
                shutil.copytree(self.cwd, stage, symlinks=True)
                stage.rename(target)
        if Engine.candidate(target).files != source.files:
            raise WorkspaceError("Export differs from the frozen workspace")
        atomic_json(self.run_dir / "files.json", source.files)


def main():
    root = ROOT.resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    api, player = arena._llm_player_config(PLAYER)
    if (player.model, player.level) != ("gpt-6.3-astra", "high"):
        raise WorkspaceError("Unexpected player")
    with closing(ChessPreparation(
        PLAYER, player, root, 1, proxy_credential=arena._codex_workspace_proxy_credential(api)
    )) as client:
        files = read_json(root / "files.json")
        if Engine.candidate(root / "submission").files != files:
            raise WorkspaceError("Submission changed")
        atomic_json(root / "submission.json", {
            "checkpoint_id": client.checkpoint["checkpoint_id"],
            "hours": 8, "files": files,
        })


if __name__ == "__main__":
    main()
