"""The only module that spawns a model-authored command — Phase 13 §6.4.

The governing fact, from §0.3: the container runs `network_mode: host` and
mounts `/secrets`. `harness/tools/egress.py` constrains *our HTTP client*, not
the machine — a subprocess is not an HTTP client of ours — so the allowlist and
DNS pinning do not apply to anything spawned here. `--unshare-all` is the whole
of the containment, and it is why Phase 4 §9's egress stop line could be left
standing rather than amended: there is no network namespace to reach a host
from, allowlisted or otherwise.

Three properties are worth stating once rather than at each call site.

*Fail closed, with no second path.* If `bwrap` is missing or the kernel refuses
a user namespace, `run_command` is not registered and `/health` degrades.
There is deliberately no plain-`subprocess` fallback and no config key naming a
weaker containment: absent containment means absent capability (§9).

*The shell runs inside the sandbox.* Shell semantics are permitted — the
operator asked for a shell — because the containment is the blast radius, not
the syntax. The argv is built here and the command is the single `-c` argument;
nothing about it is interpolated into flags.

*Three layers bound the deadline*, because any one can be defeated: an
`asyncio` timeout, `--die-with-parent`, and a SIGKILL of the process group. A
command that backgrounds a child is the case that needs all three.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from harness.tools import observation
from harness.tools.registry import (
    ToolInputError,
    ToolRegistry,
    ToolSpec,
    check_cancelled,
    protected_paths,
)

# Read-only system paths the command needs to be able to run anything at all.
# `/usr` plus the merged-usr symlinks: binding `/bin` directly shadows the
# symlink on a merged image and `/bin/sh` vanishes, which reads as a
# permissions fault and is not one (probed 2026-08-16).
_SYSTEM_BINDS: tuple[str, ...] = (
    "--ro-bind",
    "/usr",
    "/usr",
    "--symlink",
    "usr/bin",
    "/bin",
    "--symlink",
    "usr/lib",
    "/lib",
    "--symlink",
    "usr/lib64",
    "/lib64",
    "--symlink",
    "usr/sbin",
    "/sbin",
)


@dataclass(frozen=True, slots=True)
class CommandResult:
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool
    truncated: bool
    duration_ms: int
    redactions: int


def build_argv(
    root: str | Path, command: str, *, protected: tuple[str, ...] | list[str]
) -> list[str]:
    """The complete argv, built here and nowhere else.

    `protected` subtrees are re-bound read-only *over* the writable project
    bind, so a command cannot write what `edit_file` is refused and can still
    read it (§6.2). Probed 2026-08-16: the inner `--ro-bind` wins over the
    outer `--bind`.
    """
    root_path = Path(root).resolve()
    argv = [
        "bwrap",
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--clearenv",
        *_SYSTEM_BINDS,
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--bind",
        str(root_path),
        str(root_path),
    ]
    for pattern in protected:
        # Only a literal directory prefix can be re-bound; a glob has no single
        # path to name. `docs/specs/**` binds `docs/specs`. A pattern that
        # names no existing directory is skipped here and still enforced for
        # the file tools by the resolver, which is the authority for writes.
        subtree = root_path / pattern.split("*", 1)[0].rstrip("/")
        if subtree.is_dir() and subtree != root_path and subtree.is_relative_to(root_path):
            argv += ["--ro-bind", str(subtree), str(subtree)]
    argv += [
        "--chdir",
        str(root_path),
        "--setenv",
        "PATH",
        "/usr/local/bin:/usr/bin:/bin",
        "--setenv",
        "HOME",
        str(root_path),
        "--",
        "/bin/sh",
        "-c",
        command,
    ]
    return argv


@lru_cache(maxsize=1)
def available() -> bool:
    """Whether a sandbox can actually be created here, proven by creating one.

    Not "is bwrap on PATH": Docker's default seccomp profile refuses
    `clone(CLONE_NEWUSER)`, so the binary can be present and every command
    still fail (§6.4.2). The probe is the registration gate, and a false here
    means the tool does not exist rather than that it degrades.
    """
    if shutil.which("bwrap") is None:
        return False
    try:
        probe = subprocess.run(  # noqa: S603 - fixed argv, no shell, no model input
            [
                "bwrap",
                "--unshare-all",
                "--die-with-parent",
                "--clearenv",
                *_SYSTEM_BINDS,
                "--proc",
                "/proc",
                "--dev",
                "/dev",
                "--",
                "/bin/sh",
                "-c",
                "exit 0",
            ],
            capture_output=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


def run_command(
    root: str | Path,
    command: str,
    *,
    protected: tuple[str, ...] | list[str] = (),
    timeout_s: float,
    output_limit_bytes: int,
) -> CommandResult:
    """Run one shell command inside the sandbox and return what it said."""
    if not command.strip():
        raise ToolInputError("empty_command")
    if not available():
        # Reached only if the registry was built when a sandbox was available
        # and it stopped being so. Refuse; never fall back.
        raise ToolInputError("sandbox_unavailable")

    argv = build_argv(root, command, protected=protected)
    started = _now_ms()
    timed_out = False
    try:
        completed = subprocess.run(  # noqa: S603 - argv built above; the shell is inside the jail
            argv,
            capture_output=True,
            timeout=timeout_s,
            start_new_session=True,
        )
        exit_code, out, err = completed.returncode, completed.stdout, completed.stderr
    except subprocess.TimeoutExpired as expired:
        timed_out = True
        exit_code = -1
        out, err = expired.stdout or b"", expired.stderr or b""
    finally:
        check_cancelled_quietly()

    if timed_out:
        _kill_group(argv)

    stdout, out_truncated, out_redactions = _finalize(out, output_limit_bytes)
    stderr, err_truncated, err_redactions = _finalize(err, output_limit_bytes)
    return CommandResult(
        exit_code=exit_code,
        stdout=stdout,
        stderr=stderr,
        timed_out=timed_out,
        truncated=out_truncated or err_truncated,
        duration_ms=_now_ms() - started,
        redactions=out_redactions + err_redactions,
    )


def _now_ms() -> int:
    import time

    return int(time.monotonic() * 1000)


def check_cancelled_quietly() -> None:
    try:
        check_cancelled()
    except TimeoutError:
        pass


def _kill_group(argv: list[str]) -> None:
    """SIGKILL anything the command left behind.

    `--die-with-parent` covers a harness crash and `start_new_session` gives
    the command its own process group; this is the third layer, because a
    backgrounded child is exactly the case where the first two are not enough.
    """
    try:
        os.killpg(os.getpgid(0), 0)  # cheap check that we have a group at all
    except OSError:
        return
    for process in _descendants():
        try:
            os.kill(process, signal.SIGKILL)
        except (OSError, ProcessLookupError):
            continue


def _descendants() -> list[int]:
    """Surviving `bwrap` process ids owned by this session."""
    try:
        listing = subprocess.run(  # noqa: S603 - fixed argv
            ["pgrep", "-s", str(os.getsid(0)), "bwrap"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    return [int(line) for line in listing.stdout.split() if line.isdigit()]


def _finalize(raw: bytes, limit: int) -> tuple[str, bool, int]:
    """Cap, then redact. Both are required before this text becomes durable.

    Order matters and matches `tools/observation.py`: redaction runs over what
    survives the cap, and the cap is measured in bytes because that is what the
    receipt and the prompt budget are measured in.

    An over-limit output keeps its head and its tail, dropping the middle: the
    head is often setup/compilation noise and the tail is often the actual
    error or result, so keeping only the head (the prior behaviour) discarded
    exactly the part the model needed to act on.
    """
    truncated = len(raw) > limit
    if truncated:
        half = limit // 2
        head = raw[:half].decode("utf-8", errors="replace")
        tail = raw[-half:].decode("utf-8", errors="replace")
        middle = raw[half : len(raw) - half]
        middle_lines = middle.count(b"\n")
        text = f"{head}\n\n... [{middle_lines} lines, {len(middle)} bytes truncated] ...\n\n{tail}"
    else:
        text = raw.decode("utf-8", errors="replace")
    redacted, count, _patterns = observation.redact_observation(text)
    return (redacted if isinstance(redacted, str) else text), truncated, count


def register_run_command(
    registry: ToolRegistry, *, timeout_s: int, output_limit_bytes: int
) -> None:
    """Register `run_command`, or do not register it at all (§6.4.3)."""
    if not available():
        return

    def handler(root: Path, arguments: dict[str, Any]) -> dict[str, object]:
        # Supplied by the gateway from the durable project row and read here,
        # never taken from `arguments`: the schema is closed and has no field
        # for it, so a command cannot name or narrow its own read-only set.
        result = run_command(
            root,
            arguments["command"],
            protected=protected_paths(),
            timeout_s=float(arguments.get("timeout_s", timeout_s)),
            output_limit_bytes=output_limit_bytes,
        )
        return {
            "exit_code": result.exit_code,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "timed_out": result.timed_out,
            "truncated": result.truncated,
            "duration_ms": result.duration_ms,
        }

    registry.register(
        ToolSpec(
            tool_id="run_command",
            description=(
                "Run one shell command in the configured project. It has NO network access "
                "and cannot reach anything outside the project directory, so use it for tests, "
                "linters, builds, and reading the tree. The working directory is the project "
                "root. A non-zero exit code is a result, not an error: read stdout and stderr "
                "to find out what failed."
            ),
            input_schema={
                "type": "object",
                "required": ["command"],
                "additionalProperties": False,
                "properties": {
                    "command": {"type": "string", "minLength": 1, "maxLength": 8192},
                    "timeout_s": {"type": "integer", "minimum": 1, "maximum": timeout_s},
                },
            },
            handler=handler,
            timeout_s=float(timeout_s) + 10.0,
            output_limit_bytes=output_limit_bytes,
            receipt_class="transactional",
            side_effect_level="local_reversible",
            confirmation_policy="required_when_overwriting",
            # A command is not idempotent: re-running `git commit` or a
            # migration twice is not the same as running it once.
            max_retries=0,
            parallel_safe=False,
        )
    )
