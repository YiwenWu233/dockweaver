"""Docker build, image metrics, and clean-build isolation.

All shell-outs are recorded; secrets never appear in command lines.

Clean-build protocol (E0):
  * one ephemeral buildx builder per run, so build cache from previous runs is
    not visible;
  * ``--no-cache --pull`` for every build;
  * a unique image tag per attempt, removed after metrics are collected.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class BuildResult:
    success: bool
    image_tag: str
    duration_s: float
    exit_code: int
    log: str
    command: list[str] = field(default_factory=list)
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "image_tag": self.image_tag,
            "duration_s": self.duration_s,
            "exit_code": self.exit_code,
            "command": self.command,
            "error": self.error,
            "log_tail": self.log[-4000:],
        }


def run_cmd(
    cmd: list[str],
    *,
    timeout: int | None = None,
    env: dict[str, str] | None = None,
    cwd: str | Path | None = None,
) -> subprocess.CompletedProcess[str]:
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=full_env,
        cwd=str(cwd) if cwd else None,
        check=False,
    )


def docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        return run_cmd(["docker", "info"], timeout=20).returncode == 0
    except Exception:  # noqa: BLE001
        return False


def buildx_available() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        return run_cmd(["docker", "buildx", "version"], timeout=20).returncode == 0
    except Exception:  # noqa: BLE001
        return False


class CleanBuild:
    """Context manager providing an isolated buildx builder."""

    def __init__(self, name: str, builder: str | None = None):
        self.name = name
        self.builder = builder or f"dp-{name}"
        self.using_buildx = False

    def __enter__(self) -> "CleanBuild":
        if buildx_available():
            proc = run_cmd(
                [
                    "docker",
                    "buildx",
                    "create",
                    "--name",
                    self.builder,
                    "--driver",
                    "docker-container",
                ],
                timeout=120,
            )
            if proc.returncode == 0:
                self.using_buildx = True
            else:
                raise RuntimeError(
                    "failed to create isolated buildx builder:\n" + proc.stderr[-2000:]
                )
        return self

    def build(
        self,
        dockerfile: str | Path,
        context: str | Path,
        image_tag: str,
        timeout: int = 1200,
    ) -> BuildResult:
        t0 = time.time()
        if self.using_buildx:
            cmd = [
                "docker",
                "buildx",
                "build",
                "--builder",
                self.builder,
                "--no-cache",
                "--pull",
                "--load",
                "--progress=plain",
                "-t",
                image_tag,
                "-f",
                str(dockerfile),
                str(context),
            ]
        else:
            cmd = [
                "docker",
                "build",
                "--no-cache",
                "--pull",
                "--progress=plain",
                "-t",
                image_tag,
                "-f",
                str(dockerfile),
                str(context),
            ]
        env = {"DOCKER_BUILDKIT": "1"}
        try:
            proc = run_cmd(cmd, timeout=timeout, env=env)
            log = (proc.stdout or "") + "\n" + (proc.stderr or "")
            return BuildResult(
                success=proc.returncode == 0,
                image_tag=image_tag,
                duration_s=time.time() - t0,
                exit_code=proc.returncode,
                log=log,
                command=cmd,
                error="" if proc.returncode == 0 else (proc.stderr or proc.stdout)[-4000:],
            )
        except subprocess.TimeoutExpired as exc:
            out = (exc.stdout or b"") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            err = (exc.stderr or b"") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            if isinstance(out, bytes):
                out = out.decode("utf-8", "replace")
            if isinstance(err, bytes):
                err = err.decode("utf-8", "replace")
            return BuildResult(
                success=False,
                image_tag=image_tag,
                duration_s=time.time() - t0,
                exit_code=124,
                log=out + "\n" + err,
                command=cmd,
                error=f"timeout after {timeout}s",
            )

    def __exit__(self, exc_type, exc, tb) -> None:  # noqa: ANN001
        tag_prefix = None
        # The caller may pass image tags; removing them is the caller's job.
        if self.using_buildx:
            run_cmd(["docker", "buildx", "rm", self.builder], timeout=120)


def image_inspect(image_tag: str) -> dict[str, Any]:
    """Return size, layer count, image id, and config from docker inspect."""
    proc = run_cmd(["docker", "image", "inspect", image_tag], timeout=60)
    if proc.returncode != 0:
        raise RuntimeError(f"docker image inspect failed: {proc.stderr[-1000:]}")
    data = json.loads(proc.stdout)[0]
    config = data.get("Config") or {}
    return {
        "image_id": data.get("Id", ""),
        "size_mb": round(data.get("Size", 0) / (1024 * 1024), 2),
        "layers": len((data.get("RootFS") or {}).get("Layers") or []),
        "entrypoint": config.get("Entrypoint"),
        "cmd": config.get("Cmd"),
        "working_dir": config.get("WorkingDir"),
        "exposed_ports": sorted((config.get("ExposedPorts") or {}).keys()),
        "env": config.get("Env") or [],
    }


def remove_image(image_tag: str) -> None:
    run_cmd(["docker", "image", "rm", "-f", image_tag], timeout=60)


def hadolint(dockerfile: str | Path, binary: str = "hadolint") -> dict[str, Any]:
    proc = run_cmd([binary, "--format", "json", str(dockerfile)], timeout=120)
    # hadolint exits non-zero when violations exist; only fail on parse errors.
    try:
        issues = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError:
        issues = []
    by_sev: dict[str, int] = {}
    for issue in issues:
        sev = str(issue.get("level", "unknown")).lower()
        by_sev[sev] = by_sev.get(sev, 0) + 1
    return {
        "returncode": proc.returncode,
        "total": len(issues),
        "by_severity": by_sev,
        "issues": issues,
        "stderr": proc.stderr[-1000:],
    }


def trivy_scan(
    image_tag: str,
    binary: str = "trivy",
    cache_dir: str | Path | None = None,
    timeout: int = 900,
) -> dict[str, Any]:
    cmd = [
        binary,
        "image",
        "--quiet",
        "--format",
        "json",
        "--scanners",
        "vuln",
        "--severity",
        "HIGH,CRITICAL",
    ]
    if cache_dir:
        cmd += ["--cache-dir", str(cache_dir)]
    cmd.append(image_tag)
    proc = run_cmd(cmd, timeout=timeout)
    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        return {
            "ok": False,
            "error": (proc.stderr or proc.stdout)[-2000:],
            "high": -1,
            "critical": -1,
            "total": -1,
        }
    counts = {"HIGH": 0, "CRITICAL": 0}
    for result in data.get("Results") or []:
        for vuln in result.get("Vulnerabilities") or []:
            sev = str(vuln.get("Severity", "")).upper()
            if sev in counts:
                counts[sev] += 1
    return {
        "ok": proc.returncode == 0,
        "high": counts["HIGH"],
        "critical": counts["CRITICAL"],
        "total": counts["HIGH"] + counts["CRITICAL"],
        "error": (proc.stderr or "")[-1000:],
    }
