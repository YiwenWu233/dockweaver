"""Validation tiers for generated Dockerfiles.

L0 build success is handled by build.py.  This module implements:
  * L1 runtime smoke test (container stays alive / exits cleanly)
  * L2 functional probes (an explicit command executed in the container)
  * L3 static equivalence with the selected original/existing Dockerfile
    (diagnostic only; unavailable when the repository had no Dockerfile)
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import time
from dataclasses import dataclass
from typing import Any, Iterable

from .build import run_cmd


def _logical_lines(text: str) -> list[str]:
    """Join Dockerfile line continuations and drop comment-only lines."""
    lines: list[str] = []
    buf = ""
    for raw in text.splitlines():
        stripped = raw.strip()
        if not buf and (not stripped or stripped.startswith("#")):
            continue
        if raw.rstrip().endswith("\\"):
            buf += raw.rstrip()[:-1].rstrip() + " "
        else:
            lines.append((buf + raw).strip())
            buf = ""
    if buf.strip():
        lines.append(buf.strip())
    return lines


def dockerfile_instructions(text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for line in _logical_lines(text):
        parts = line.split(None, 1)
        if not parts:
            continue
        out.append((parts[0].upper(), parts[1].strip() if len(parts) > 1 else ""))
    return out


def _norm_exec(arg: str) -> list[str]:
    arg = arg.strip()
    if arg.startswith("["):
        try:
            value = json.loads(arg)
            if isinstance(value, list):
                return [str(x) for x in value]
        except json.JSONDecodeError:
            pass
    return ["/bin/sh", "-c", arg]


def _parse_env(arg: str) -> dict[str, str]:
    result: dict[str, str] = {}
    if not arg:
        return result
    # Docker supports both `ENV key=value key2=value2` and `ENV key value`.
    if "=" not in arg.split(None, 1)[0]:
        key, _, value = arg.partition(" ")
        result[key] = value.strip()
        return result
    try:
        tokens = shlex.split(arg)
    except ValueError:
        tokens = arg.split()
    for token in tokens:
        if "=" in token:
            k, v = token.split("=", 1)
            result[k] = v
    return result


@dataclass
class StaticAttrs:
    entrypoint: list[str] | None
    cmd: list[str] | None
    working_dir: str
    exposed_ports: list[str]
    env: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "entrypoint": self.entrypoint,
            "cmd": self.cmd,
            "working_dir": self.working_dir,
            "exposed_ports": self.exposed_ports,
            "env": self.env,
        }


def static_attrs(text: str) -> StaticAttrs:
    entrypoint: list[str] | None = None
    cmd: list[str] | None = None
    workdir = "/"
    ports: list[str] = []
    env: dict[str, str] = {}
    for instr, arg in dockerfile_instructions(text):
        if instr == "ENTRYPOINT":
            entrypoint = _norm_exec(arg)
        elif instr == "CMD":
            cmd = _norm_exec(arg)
        elif instr == "WORKDIR":
            workdir = os.path.normpath(arg.strip())
            if not workdir.startswith("/"):
                workdir = os.path.normpath("/" + workdir)
        elif instr == "EXPOSE":
            for token in arg.split():
                port = token.split("/")[0]
                if port not in ports:
                    ports.append(port)
        elif instr == "ENV":
            env.update(_parse_env(arg))
    return StaticAttrs(
        entrypoint=entrypoint,
        cmd=cmd,
        working_dir=workdir,
        exposed_ports=sorted(ports),
        env=env,
    )


def compare_static(
    original_text: str,
    generated_text: str,
    critical_env_keys: Iterable[str] | None = None,
) -> dict[str, Any]:
    a = static_attrs(original_text)
    b = static_attrs(generated_text)

    keys = list(critical_env_keys) if critical_env_keys is not None else sorted(
        set(a.env) | set(b.env)
    )
    env_diff = {
        key: {"original": a.env.get(key), "generated": b.env.get(key)}
        for key in keys
        if a.env.get(key) != b.env.get(key)
    }

    checks = {
        "entrypoint": a.entrypoint == b.entrypoint,
        "cmd": a.cmd == b.cmd,
        "working_dir": a.working_dir == b.working_dir,
        "exposed_ports": a.exposed_ports == b.exposed_ports,
        "env": not env_diff,
    }
    return {
        "match": all(checks.values()),
        "checks": checks,
        "env_diff": env_diff,
        "original": a.to_dict(),
        "generated": b.to_dict(),
    }


def static_comparison(original_text: str, generated_text: str) -> dict[str, Any]:
    """Run L3 static comparison when an original Dockerfile exists.

    Repositories that never contained a Dockerfile/Containerfile have nothing
    to compare against, so L3 is reported as unavailable (``match=None``)
    instead of a misleading mismatch against an empty document.
    """
    if not (original_text or "").strip():
        return {
            "available": False,
            "reason": "no original Dockerfile/Containerfile in repository",
            "match": None,
            "checks": {},
            "env_diff": {},
            "original": None,
            "generated": None,
        }
    diff = compare_static(original_text, generated_text)
    diff["available"] = True
    return diff


@dataclass
class SmokeResult:
    passed: bool
    duration_s: float
    still_running: bool
    exit_code: int | None
    logs: str
    mode: str = "either"
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "duration_s": self.duration_s,
            "still_running": self.still_running,
            "exit_code": self.exit_code,
            "mode": self.mode,
            "logs_tail": self.logs[-4000:],
            "error": self.error,
        }


def smoke_test(
    image_tag: str,
    *,
    duration: float = 10.0,
    name: str | None = None,
    timeout: int = 60,
    mode: str = "either",
) -> SmokeResult:
    """Start the image and validate its basic runtime behaviour.

    ``mode``:
      * ``alive``  — the container must still be running after ``duration``;
      * ``exit0``  — the container must finish within the window with exit 0;
      * ``either`` — alive or a clean exit-0 both count (used for libraries/CLIs
        until an explicit per-repository probe is available).
    """
    import uuid

    if mode not in {"alive", "exit0", "either"}:
        raise ValueError(f"unknown smoke mode: {mode!r}")
    name = name or f"dw-smoke-{uuid.uuid4().hex[:8]}"
    # Do NOT use --rm: we need to inspect the exit code even when the container
    # exits immediately (common for libraries and CLI tools).
    started = run_cmd(
        ["docker", "run", "-d", "--name", name, image_tag],
        timeout=timeout,
    )
    t0 = time.time()
    if started.returncode != 0:
        return SmokeResult(
            passed=False,
            duration_s=0.0,
            still_running=False,
            exit_code=None,
            logs="",
            mode=mode,
            error="docker run failed: " + (started.stderr or started.stdout)[-2000:],
        )
    try:
        deadline = time.time() + max(0.0, duration)
        still_running = True
        exit_code: int | None = None
        while time.time() < deadline and still_running:
            inspect = run_cmd(
                ["docker", "inspect", "-f", "{{.State.Running}} {{.State.ExitCode}}", name],
                timeout=30,
            )
            if inspect.returncode != 0:
                still_running = False
                break
            parts = inspect.stdout.strip().split()
            still_running = parts[0].lower() == "true" if parts else False
            exit_code = int(parts[1]) if len(parts) > 1 else None
            if still_running:
                time.sleep(min(1.0, max(0.0, deadline - time.time())))
        if still_running:
            # Refresh the exit code in case we broke out at the deadline.
            inspect = run_cmd(
                ["docker", "inspect", "-f", "{{.State.Running}} {{.State.ExitCode}}", name],
                timeout=30,
            )
            if inspect.returncode == 0:
                parts = inspect.stdout.strip().split()
                still_running = parts[0].lower() == "true" if parts else False
                exit_code = int(parts[1]) if len(parts) > 1 else None

        logs_proc = run_cmd(["docker", "logs", name], timeout=30)
        logs = (logs_proc.stdout or "") + (logs_proc.stderr or "")

        if mode == "alive":
            passed = still_running
        elif mode == "exit0":
            passed = (not still_running) and exit_code == 0
        else:
            passed = still_running or exit_code == 0
        return SmokeResult(
            passed=passed,
            duration_s=time.time() - t0,
            still_running=still_running,
            exit_code=exit_code,
            logs=logs,
            mode=mode,
        )
    finally:
        run_cmd(["docker", "rm", "-f", name], timeout=30)


@dataclass
class ProbeResult:
    passed: bool
    exit_code: int
    log: str
    duration_s: float
    timed_out: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "exit_code": self.exit_code,
            "duration_s": self.duration_s,
            "timed_out": self.timed_out,
            "log_tail": self.log[-4000:],
        }


def run_in_image(
    image_tag: str,
    command: str,
    *,
    timeout: int = 300,
    workdir: str | None = None,
    entrypoint: str = "sh",
    env: dict[str, str] | None = None,
) -> ProbeResult:
    """Run a shell command inside an image with a controlled entrypoint.

    Used to certify repository-provided test commands on the *original* image.
    A named container is used so a timeout can be cleaned up reliably.
    """
    import uuid

    name = f"dw-oracle-{uuid.uuid4().hex[:10]}"
    cmd = ["docker", "run", "--name", name, "--entrypoint", entrypoint]
    if workdir:
        cmd += ["-w", workdir]
    for key, value in (env or {"CI": "1"}).items():
        cmd += ["-e", f"{key}={value}"]
    cmd += [image_tag, "-c", command]
    t0 = time.time()
    try:
        proc = run_cmd(cmd, timeout=timeout)
        log = (proc.stdout or "") + "\n" + (proc.stderr or "")
        return ProbeResult(
            passed=proc.returncode == 0,
            exit_code=proc.returncode,
            log=log,
            duration_s=time.time() - t0,
        )
    except subprocess.TimeoutExpired as exc:
        run_cmd(["docker", "kill", name], timeout=30)
        out = exc.stdout or ""
        err = exc.stderr or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        if isinstance(err, bytes):
            err = err.decode("utf-8", "replace")
        return ProbeResult(
            passed=False,
            exit_code=124,
            log=out + "\n" + err,
            duration_s=time.time() - t0,
            timed_out=True,
        )
    finally:
        run_cmd(["docker", "rm", "-f", name], timeout=30)


def functional_probe(
    image_tag: str,
    command: str | list[str],
    *,
    timeout: int = 300,
    expected_exit: int = 0,
    workdir: str | None = None,
) -> ProbeResult:
    """Run an application-specific command inside the container (L2)."""
    cmd = ["docker", "run", "--rm"]
    if workdir:
        cmd += ["-w", workdir]
    cmd.append(image_tag)
    if isinstance(command, str):
        cmd += ["sh", "-c", command]
    else:
        cmd += command
    t0 = time.time()
    try:
        proc = run_cmd(cmd, timeout=timeout)
        log = (proc.stdout or "") + "\n" + (proc.stderr or "")
        return ProbeResult(
            passed=proc.returncode == expected_exit,
            exit_code=proc.returncode,
            log=log,
            duration_s=time.time() - t0,
        )
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        err = exc.stderr or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        if isinstance(err, bytes):
            err = err.decode("utf-8", "replace")
        return ProbeResult(
            passed=False,
            exit_code=124,
            log=out + "\n" + err,
            duration_s=time.time() - t0,
            timed_out=True,
        )
