"""Pinned upstream engines (embedded networks) and SPCC IM 4moves V3."""

import io
import os
import platform
import random
import shutil
import tarfile
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

import chess.pgn

from gobench.workspace_runtime import file_sha256

CACHE = Path("downloads/chessbench")
BOOK_URL = "https://www.sp-cc.de/files/8_plies_book.zip"
BOOK_SHA = "32e31d75993723719d2e90e2338475a63c63f8adbb1bfe98a73efcfe837ad512"
SF_URL = "https://github.com/official-stockfish/Stockfish/releases/download/sf_19/"
RECKLESS_URL = (
    "https://github.com/codedeliveryservice/Reckless/releases/download/v0.9.0/"
)
# SHA-256 of archive and extracted executable, respectively.
STOCKFISH = {
    "linux-x86-64": (
        "9defc0d4e55d49c65a6d042f3e571a39fcea499ade6dbe741b53b8c65e03611f",
        "0f83d24cc46d2c66c60f16001af5444873bc112b7d028594513426894c12da19",
    ),
    "macos": (
        "a1f0e3bcc5a6927a11fe6fc8e54a779754645f3c2bae2cf13420fd1957adaa77",
        "8eed61129d1493c5d1f2fd9323f0c54c47ac49319911fbde18c6b9c87e8b13c5",
    ),
}
RECKLESS = {
    "linux-avx512": "0da69d9b7086bf5efe98602554769d83abe72adb2c2e92f189dc2af45e3dcd70",
    "linux-avx2": "09ba1634faaffec55d237a7efecfb27d5152f6f1400f24dd63af9bde00a054f6",
    "linux-generic": "a165c726227593a0364e4d52d9a5a635f1b6e2481d559f043b4563957fda8685",
    "macos": "b50eeea3519e7da0e583a255d9d9f86096c513384818e7f01b983c14026a6a0b",
}
SF = "Stockfish 19"
RE = "Reckless 0.9.0"


def fetch(name, url, digest, member=None):
    target = CACHE / name
    if not target.exists():
        print(f"Preparing {name}", flush=True)
        with tempfile.TemporaryDirectory(dir=CACHE) as temp:
            path = Path(temp) / name
            with path.open("wb") as out:
                if member:
                    with (
                        tarfile.open(url) as archive,
                        archive.extractfile(member) as src,
                    ):
                        shutil.copyfileobj(src, out)
                else:
                    with urllib.request.urlopen(url, timeout=120) as src:
                        shutil.copyfileobj(src, out)
            if file_sha256(path) != digest:
                raise ValueError(f"Unexpected SHA-256 downloading {name}")
            path.replace(target)
    if target.is_symlink() or file_sha256(target) != digest:
        raise ValueError(f"Invalid cached file: {target}")
    return target


def host():
    result = {
        "system": platform.system(),
        "machine": platform.machine(),
        "kernel": platform.release(),
        "python": platform.python_version(),
        "chess": chess.__version__,
    }
    if result["system"] == "Linux":
        fields = [
            line.split(":", 1)
            for line in Path("/proc/cpuinfo").read_text().splitlines()
            if ":" in line
        ]
        flags = [set(v.split()) for k, v in fields if k.strip() == "flags"]
        result["flags"] = sorted(set.intersection(*flags)) if flags else []
        result["cpu"] = next(
            (v.strip() for k, v in fields if k.strip() == "model name"), ""
        )
    return result


def builds(machine):
    if (machine["system"], machine["machine"]) == ("Darwin", "arm64"):
        return "macos", "macos"
    if (machine["system"], machine["machine"]) != ("Linux", "x86_64"):
        raise ValueError("Use Linux x86-64, or Apple Silicon for local smoke tests")
    # Reckless v0.9.0 release workflow builds v3 and v4 + extra instructions.
    flags = set(machine["flags"])
    v3 = {
        "avx",
        "avx2",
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
    }
    v4 = v3 | {
        "avx512f",
        "avx512bw",
        "avx512cd",
        "avx512dq",
        "avx512vl",
        "gfni",
        "avx512vbmi",
        "avx512_vbmi2",
        "avx512_vnni",
        "avx512_bitalg",
    }
    variant = "avx512" if v4 <= flags else "avx2" if v3 <= flags else "generic"
    return "linux-x86-64", "linux-" + variant


@dataclass(frozen=True)
class Engine:
    name: str
    source: Path
    options: dict
    files: dict

    @classmethod
    def candidate(cls, directory):
        if not (directory / "engine").is_file() or not os.access(
            directory / "engine", os.X_OK
        ):
            raise ValueError("Candidate directory needs an executable named engine")
        return cls("Candidate", directory.resolve(), {}, inventory(directory))

    def stage(self, workspace):
        if self.source.is_dir():
            shutil.copytree(self.source, workspace, dirs_exist_ok=True, symlinks=True)
        else:
            shutil.copy2(self.source, workspace / "engine")
        if inventory(workspace) != self.files:
            raise ValueError(f"{self.name} changed during staging")


def inventory(directory):
    files = {}
    for path in directory.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError(f"Expected plain files and directories only: {path}")
        if path.is_file():
            files[str(path.relative_to(directory))] = file_sha256(path)
    return files


def prepare(machine, pairs, seed, *, include_reckless=True):
    sf, re = builds(machine)
    CACHE.mkdir(parents=True, exist_ok=True)
    book = fetch("book.zip", BOOK_URL, BOOK_SHA) if pairs else None
    name = f"stockfish-{sf}-universal"
    archive = fetch(sf + ".tar.gz", SF_URL + name + ".tar.gz", STOCKFISH[sf][0])
    stockfish = fetch("stockfish-" + sf, archive, STOCKFISH[sf][1], "stockfish/" + name)
    references = [(SF, stockfish, STOCKFISH[sf][1])]
    if include_reckless:
        name = "reckless-" + re
        reckless = fetch(name, RECKLESS_URL + name, RECKLESS[re])
        references.append((RE, reckless, RECKLESS[re]))
    engines = {}
    for label, path, digest in references:
        path.chmod(0o755)
        options = {"Threads": 2, "Hash": 256}
        if label == SF:
            options["Ponder"] = "false"
        engines[label] = Engine(label, path.resolve(), options, {"engine": digest})
    return engines, openings(book, pairs, seed) if book else {"startpos": []}


def openings(book, pairs, seed):
    # The pinned PGN has one movetext line per entry. Retain the entire
    # history for repetition, ignore historical headers and game results.
    with zipfile.ZipFile(book) as archive:
        data = archive.read("4moves_openings_V3/IM_4mvs.pgn")
    lines = [line for line in data.splitlines() if line.startswith(b"1.")]
    if len(lines) != 11172 or not 1 <= pairs <= len(lines):
        raise ValueError("Expected IM 4moves V3 and 1..11172 opening pairs")
    order = list(range(len(lines)))
    random.Random(seed).shuffle(order)
    selected = {}
    for i in order[:pairs]:
        game = chess.pgn.read_game(io.StringIO(lines[i].decode("ascii")))
        moves = list(game.mainline_moves())
        if game.errors or len(moves) != 8:
            raise ValueError(f"Invalid opening {i + 1}")
        selected[str(i + 1)] = [m.uci() for m in moves]
    return selected
