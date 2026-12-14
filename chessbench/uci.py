"""One persistent UCI process per seat. Only the referee owns the clocks."""

import contextlib
import os
import selectors
import shutil
import signal
import subprocess
import time

from gobench.workspace_runtime import (
    ProcessScope,
    WorkspaceBubblewrap,
    WorkspaceError,
    WorkspaceSettings,
    WorkspaceVolume,
)

LIMITS = WorkspaceSettings()
# Wait for the host to verify the service before starting the engine clock.
GATE = 'echo chessbench-ready && read -r start && [ "$start" = start ] && exec "$1"'


class Forfeit(Exception):
    def __init__(self, reason, detail=""):
        super().__init__(detail)
        self.reason = reason


@contextlib.contextmanager
def seat(directory, engine, core, seconds):
    directory.mkdir(parents=True, exist_ok=True)
    with contextlib.ExitStack() as stack:
        scope = None
        if core is not None:
            volume = WorkspaceVolume(directory, LIMITS.storage_mib)
            # A stopped host may leave a mounted, partially played workspace.
            ProcessScope.recover(directory)
            if os.path.ismount(volume.mountpoint):
                volume.close()
            volume.image.unlink(missing_ok=True)
            volume.create()
            stack.callback(volume.image.unlink, missing_ok=True)
            stack.callback(volume.close)
            volume.mount()
            root = volume.mountpoint
            engine.stage(root / "workspace")
            sandbox = WorkspaceBubblewrap(root / "workspace", root / "runtime", None)
            launch = sandbox.command(
                ("/bin/sh", "-c", GATE, "chessbench", "/workspace/engine"),
                {
                    "HOME": "/harness-home",
                    "PATH": "/usr/bin:/bin",
                    "LANG": "C.UTF-8",
                    "TMPDIR": "/tmp",
                },
                writable_mounts=(
                    (root / "tmp", "/tmp"),
                    (root / "tmp", "/harness-home"),
                ),
                hidden_paths=[
                    path
                    for name in ("stockfish", "reckless")
                    if (path := shutil.which(name, path="/usr/bin:/usr/games"))
                ],
            )
            scope = ProcessScope(directory, LIMITS, core=core)
            command = scope.command(launch)
        else:
            # Local mode is restricted by the CLI to checksum-pinned references.
            command = ["/bin/sh", "-c", GATE, "chessbench", engine.source]
        log = stack.enter_context((directory / "stderr.log").open("wb"))
        proc = subprocess.Popen(
            command,
            cwd=directory,
            start_new_session=True,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        stack.enter_context(proc)
        if scope:
            stack.callback(scope.close)
        selector = stack.enter_context(selectors.DefaultSelector())
        client = UCI(proc, selector, log, scope, seconds)
        stack.callback(client.close)
        try:
            if client.line(time.monotonic() + 30) != "chessbench-ready":
                raise WorkspaceError("Unexpected launcher startup message")
        except Forfeit as exc:
            raise WorkspaceError(f"Engine launcher failed, see {log.name}") from exc
        if scope:
            scope.attach()
        yield client


class UCI:
    def __init__(self, proc, selector, log, scope, seconds):
        self.proc, self.selector, self.log, self.scope = proc, selector, log, scope
        self.remaining = seconds
        self.buffer = bytearray()
        self.paused = False
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            os.set_blocking(pipe.fileno(), False)
        selector.register(proc.stdout, selectors.EVENT_READ)
        selector.register(proc.stderr, selectors.EVENT_READ)

    def pause(self):
        if self.scope:
            self.scope.freeze()
        else:
            os.killpg(self.proc.pid, signal.SIGSTOP)
        self.paused = True

    def resume(self):
        if self.paused:
            if self.scope:
                self.scope.thaw()
            else:
                os.killpg(self.proc.pid, signal.SIGCONT)
            self.paused = False

    def close(self):
        with contextlib.suppress(
            OSError, WorkspaceError, Forfeit, subprocess.TimeoutExpired
        ):
            self.resume()
            self.send("quit", time.monotonic() + 0.2)
            self.proc.wait(timeout=0.5)
        if self.proc.poll() is None:
            self.proc.kill()

    def pump(self, deadline):
        left = deadline - time.monotonic()
        if left <= 0:
            raise Forfeit("timeout")
        for key, event in self.selector.select(left):
            if event == selectors.EVENT_WRITE:
                continue
            data = os.read(key.fd, 65536)
            if key.fileobj is self.proc.stderr:
                if not data:
                    self.selector.unregister(key.fileobj)
                elif self.log.tell() < 2**20:
                    self.log.write(data[: 2**20 - self.log.tell()])
            elif not data:
                raise Forfeit("exit")
            else:
                self.buffer.extend(data)
                if len(self.buffer) > 2**20:
                    raise Forfeit("oversize_output")

    def send(self, message, deadline):
        data = memoryview((message + "\n").encode())
        while data:
            try:
                data = data[os.write(self.proc.stdin.fileno(), data) :]
            except BlockingIOError:
                self.selector.register(self.proc.stdin, selectors.EVENT_WRITE)
                try:
                    self.pump(deadline)
                finally:
                    self.selector.unregister(self.proc.stdin)

    def line(self, deadline):
        while b"\n" not in self.buffer:
            self.pump(deadline)
        end = self.buffer.index(10)
        line = self.buffer[:end].decode("utf8", errors="replace").strip()
        del self.buffer[: end + 1]
        return line

    def expect(self, token, deadline):
        while time.monotonic() < deadline:
            reply = self.line(deadline)
            words = reply.split()
            if words[:1] == ["bestmove"]:
                if token != "bestmove" or not (
                    len(words) == 2 or len(words) == 4 and words[2] == "ponder"
                ):
                    raise Forfeit("protocol", reply[:200])
                return words[1]
            if token != "bestmove" and reply == token:
                return
            # Allow UCI identification, option, info and startup banner lines.
            if token == "bestmove" and words and words[0] != "info":
                raise Forfeit("protocol", reply[:200])
        raise Forfeit("timeout")

    @contextlib.contextmanager
    def active(self):
        try:
            self.resume()
            start = time.monotonic()
            yield start + self.remaining
            self.remaining -= time.monotonic() - start
            if self.remaining <= 0:
                raise Forfeit("timeout")
            self.pause()
        except (BrokenPipeError, ProcessLookupError, FileNotFoundError, Forfeit) as exc:
            if self.scope and (
                self.scope.failure_reason() == "oom-kill"
                or "oom_kill 1" in self.scope.sample().get("memory.events", "")
            ):
                raise Forfeit("memory") from exc
            if isinstance(exc, Forfeit):
                if exc.reason == "timeout":
                    self.remaining = 0
                raise
            raise Forfeit("exit") from exc

    def initialize(self, options):
        with self.active() as deadline:
            self.send("start\nuci", deadline)
            self.expect("uciok", deadline)
            for name, value in options.items():
                self.send(f"setoption name {name} value {value}", deadline)
            self.send("ucinewgame\nisready", deadline)
            self.expect("readyok", deadline)

    def search(self, history, white_ms, black_ms, increment_ms):
        position = "position startpos" + (
            " moves " + " ".join(history) if history else ""
        )
        go = (
            f"go wtime {white_ms} btime {black_ms} "
            f"winc {increment_ms} binc {increment_ms}"
        )
        with self.active() as deadline:
            self.send(position + "\n" + go, deadline)
            return self.expect("bestmove", deadline)
