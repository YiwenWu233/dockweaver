"""Local Web UI for DockWeaver (``dweaver web``).

Pure Python standard library (``http.server.ThreadingHTTPServer``) serving a
self-contained single-page app (inline CSS/JS, no external CDN) with two jobs:

* **Offline demo browser** — lists the saved demo runs under ``demos/`` and
  ``demos_no_dockerfile/`` and serves their self-contained ``report.html``
  files.  Works without Docker, network, or an LLM key.
* **Run a new repository** — validates a small form, then spawns
  ``python -m dockweaver.cli generate ...`` as a background job whose output
  lives in ``web_runs/<job_id>/`` (same layout as ``dweaver generate --out``).
  The page polls job state/logs and renders the parsed result, attempts, and
  Dockerfile download links.

Security posture: bind 127.0.0.1 by default; job IDs are strictly validated;
every served file is resolved through :func:`resolve_within` under either the
web output root or the repository demo roots; no arbitrary paths or files from
``.secrets/`` / ``reference/`` can be requested through the HTTP API.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from . import __version__
from .build import docker_available
from .runner import derive_status

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_KG = "data/kg/docs_kg.json"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
DEFAULT_OUT_ROOT = "web_runs"
DEFAULT_MAX_CONCURRENT = 2
MAX_BODY_BYTES = 128 * 1024
LOG_TAIL_BYTES = 32 * 1024
LOG_TAIL_LINES = 300
MODES = ("use_existing", "from_scratch")
DEMO_ROOTS = ("demos", "demos_no_dockerfile")
DEMO_ORDER = ["user_existing", "success", "repair", "leakage", "itsdangerous", "mime-types"]
DEMO_BLURBS = {
    "user_existing": "Default user mode: validate an existing Dockerfile first, then let the LLM repair it if validation fails",
    "success": "From scratch (--ignore-existing) + L2 functional test npm test",
    "repair": "From scratch (--ignore-existing): five build attempts failed (missing go.sum); reported as failed",
    "leakage": "Leakage guard: archive 7 original Dockerfiles + provenance audit",
    "itsdangerous": "No original Dockerfile: generate from scratch + pytest functional validation",
    "mime-types": "No original Dockerfile: generate from scratch + mocha functional validation",
}
UI_PATH = Path(__file__).with_name("web_ui.html")

_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_COMMIT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$")
_URL_PREFIXES = ("http://", "https://", "git@", "ssh://", "git://")


class WebError(Exception):
    """A user-facing HTTP error with a status code and optional hint."""

    def __init__(self, status: int, message: str, hint: str | None = None):
        super().__init__(message)
        self.status = int(status)
        self.message = message
        self.hint = hint


# ---------------------------------------------------------------------------
# Small helpers: time, files, paths, IDs
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_json_file(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None


def _read_text_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def resolve_within(root: str | Path, candidate: str | Path) -> Path | None:
    """Resolve ``candidate`` and return it only if it stays inside ``root``.

    Relative candidates are interpreted relative to ``root``.  Symlinks that
    escape ``root`` and ``..`` traversal return ``None``.
    """
    try:
        root_r = Path(root).resolve()
        cand = Path(candidate)
        if not cand.is_absolute():
            cand = root_r / cand
        cand_r = cand.resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    if cand_r == root_r or root_r in cand_r.parents:
        return cand_r
    return None


def is_safe_job_id(value: str) -> bool:
    """True for IDs that are safe as a single path component and URL segment."""
    return (
        isinstance(value, str)
        and bool(_SAFE_ID_RE.fullmatch(value))
        and ".." not in value
    )


def sanitize_job_id(value: str, *, fallback: str = "job", max_len: int = 64) -> str:
    """Turn arbitrary text into a safe single-component identifier.

    Keeps ``[A-Za-z0-9._-]``, collapses unsafe runs into ``-``, removes
    leading/trailing separators and any ``..`` so the result can never be used
    for path traversal.  Returns ``fallback`` when nothing usable is left.
    """
    text = str(value or "").strip()
    text = re.sub(r"[^A-Za-z0-9._-]+", "-", text)
    text = re.sub(r"-{2,}", "-", text)
    text = re.sub(r"\.{2,}", ".", text)
    text = text.strip("._-")
    if len(text) > max_len:
        text = text[:max_len].rstrip("._-")
    if not text or not is_safe_job_id(text):
        return fallback
    return text


def slugify_source(source: str, *, max_len: int = 28) -> str:
    text = str(source or "").strip().rstrip("/")
    if text.endswith(".git"):
        text = text[:-4]
    name = text.rsplit("/", 1)[-1]
    name = re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower()
    name = re.sub(r"-{2,}", "-", name)[:max_len].strip("-")
    return name or "repo"


def make_job_id(
    source: str,
    *,
    now: datetime | None = None,
    token: str | None = None,
) -> str:
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%d-%H%M%S")
    slug = slugify_source(source)
    rand = token if token is not None else secrets.token_hex(2)
    rand = re.sub(r"[^a-f0-9]", "", str(rand).lower())[:6] or "0000"
    candidate = f"{stamp}-{slug}-{rand}"
    candidate = sanitize_job_id(candidate, fallback=f"job-{stamp}-{rand}")
    if not is_safe_job_id(candidate):
        candidate = f"job-{stamp}-{rand}"
    return candidate


def read_log_tail(
    path: str | Path,
    *,
    max_bytes: int = LOG_TAIL_BYTES,
    max_lines: int = LOG_TAIL_LINES,
) -> tuple[str, bool, int]:
    """Return ``(text, truncated, total_bytes)`` for the tail of a log file."""
    p = Path(path)
    try:
        size = p.stat().st_size
    except OSError:
        return "", False, 0
    if size <= 0:
        return "", False, 0
    read_size = min(size, max_bytes)
    try:
        with p.open("rb") as fh:
            if size > read_size:
                fh.seek(size - read_size)
            data = fh.read()
    except OSError:
        return "", False, 0
    text = data.decode("utf-8", errors="replace")
    truncated = size > read_size
    if truncated and "\n" in text:
        # Drop the likely partial first line from a mid-stream seek.
        text = text.split("\n", 1)[1]
    lines = text.splitlines()
    if max_lines > 0 and len(lines) > max_lines:
        lines = lines[-max_lines:]
        truncated = True
    text = _ANSI_RE.sub("", "\n".join(lines))
    return text, truncated, size


def _friendly_error(raw: str | None, log_text: str = "") -> str | None:
    text = raw or ""
    combined = f"{text}\n{log_text}".lower()
    if "docker daemon is not available" in combined or "cannot connect to the docker daemon" in combined:
        return (
            "Docker is unavailable: make sure Docker is installed and running "
            "(`docker info` succeeds), then try again."
        )
    if "no llm api key" in combined or "llm key required" in combined:
        return (
            "An LLM API key is required: validating an existing Dockerfile needs no key, "
            "but generation/repair/optimization do. Run `source scripts/env.sh` in a "
            "terminal first (or export DOCKWEAVER_LLM_API_KEY), then restart `dweaver web`."
        )
    if "neither a url nor an existing path" in combined:
        return "Invalid repository address: neither a Git URL nor an existing local directory."
    if "knowledge graph not found" in combined or "kg not found" in combined:
        return "Knowledge graph file data/kg/docs_kg.json not found."
    if not text:
        return None
    return text


# ---------------------------------------------------------------------------
# Validation and argument construction
# ---------------------------------------------------------------------------


def validate_run_request(payload: Any) -> dict[str, Any]:
    """Validate a ``POST /api/runs`` JSON body and normalize its fields."""
    if not isinstance(payload, dict):
        raise WebError(400, "Request body must be a JSON object.")
    raw_source = payload.get("source")
    if not isinstance(raw_source, str) or not raw_source.strip():
        raise WebError(400, "Enter a repository URL or local directory.")
    source = raw_source.strip()
    if len(source) > 2048 or any(ord(ch) < 32 or ord(ch) == 127 for ch in source):
        raise WebError(400, "Repository address contains illegal characters or is too long.")
    if source.startswith("-"):
        raise WebError(400, "Repository address must not start with '-'.")

    if source.startswith(_URL_PREFIXES):
        if any(ch.isspace() for ch in source):
            raise WebError(400, "Repository URL must not contain whitespace.")
        source_kind = "url"
        normalized_source = source
    else:
        try:
            resolved = Path(source).expanduser().resolve()
        except (OSError, RuntimeError) as exc:
            raise WebError(400, f"Unable to resolve local directory: {exc}") from exc
        if not resolved.exists():
            raise WebError(
                400,
                f"Local directory does not exist: {source} (you can also enter a GitHub repository URL).",
            )
        if not resolved.is_dir():
            raise WebError(400, f"Local path is not a directory: {source}")
        if resolved == Path(resolved.anchor) or str(resolved) == "/":
            raise WebError(400, "The filesystem root cannot be used as a repository directory.")
        if ".secrets" in resolved.parts:
            raise WebError(400, "The .secrets directory cannot be used as a repository.")
        source_kind = "local_path"
        normalized_source = str(resolved)

    ignore_existing_raw = payload.get("ignore_existing", False)
    if ignore_existing_raw is None:
        ignore_existing_raw = False
    if not isinstance(ignore_existing_raw, bool):
        raise WebError(400, "ignore_existing must be a boolean.")
    ignore_existing = ignore_existing_raw

    raw_mode = payload.get("mode")
    if raw_mode is None or raw_mode == "":
        mode = "from_scratch" if ignore_existing else "use_existing"
    else:
        if not isinstance(raw_mode, str) or raw_mode not in MODES:
            raise WebError(400, "mode must be use_existing or from_scratch.")
        mode = raw_mode
        if ignore_existing and mode == "use_existing":
            mode = "from_scratch"
    if mode == "from_scratch":
        ignore_existing = True

    optimize_raw = payload.get("optimize", False)
    if optimize_raw is None:
        optimize_raw = False
    if not isinstance(optimize_raw, bool):
        raise WebError(400, "optimize must be a boolean.")
    optimize = optimize_raw

    commit = payload.get("commit")
    if commit is not None:
        if not isinstance(commit, str):
            raise WebError(400, "commit must be a string.")
        commit = commit.strip() or None
    if commit is not None:
        if len(commit) > 128 or ".." in commit or not _COMMIT_RE.fullmatch(commit):
            raise WebError(
                400,
                "Invalid commit format (enter a commit SHA, branch, or tag, e.g. 9b94680e).",
            )

    functional_probe = payload.get("functional_probe")
    if functional_probe is not None:
        if not isinstance(functional_probe, str):
            raise WebError(400, "functional_probe must be a string.")
        functional_probe = functional_probe.strip() or None
    if functional_probe is not None:
        if (
            len(functional_probe) > 500
            or any(ord(ch) < 32 and ch != "\t" for ch in functional_probe)
            or "\x7f" in functional_probe
        ):
            raise WebError(400, "Functional test command contains illegal characters or is too long.")

    max_rounds_raw = payload.get("max_rounds", 5)
    if isinstance(max_rounds_raw, bool):
        raise WebError(400, "max_rounds must be an integer from 1 to 20.")
    if isinstance(max_rounds_raw, str):
        stripped = max_rounds_raw.strip()
        if not stripped.isdigit():
            raise WebError(400, "max_rounds must be an integer from 1 to 20.")
        max_rounds = int(stripped)
    elif isinstance(max_rounds_raw, int):
        max_rounds = max_rounds_raw
    elif isinstance(max_rounds_raw, float) and max_rounds_raw.is_integer():
        max_rounds = int(max_rounds_raw)
    else:
        raise WebError(400, "max_rounds must be an integer from 1 to 20.")
    if not 1 <= max_rounds <= 20:
        raise WebError(400, "max_rounds must be between 1 and 20.")

    model = payload.get("model")
    if model is not None:
        if not isinstance(model, str):
            raise WebError(400, "model must be a string.")
        model = model.strip() or None
    if model is not None:
        if len(model) > 100 or not _MODEL_RE.fullmatch(model):
            raise WebError(400, "Invalid model name format.")

    return {
        "source": normalized_source,
        "source_kind": source_kind,
        "mode": mode,
        "ignore_existing": ignore_existing,
        "optimize": optimize,
        "commit": commit,
        "functional_probe": functional_probe,
        "max_rounds": max_rounds,
        "model": model,
    }


def default_kg_path(repo_root: str | Path | None = None) -> str:
    base = Path(repo_root) if repo_root is not None else ROOT
    candidate = base / DEFAULT_KG
    if candidate.is_file():
        return str(candidate)
    return DEFAULT_KG


def build_generate_command(
    source: str,
    out_dir: str | Path,
    *,
    mode: str = "use_existing",
    ignore_existing: bool | None = None,
    kg: str | None = None,
    commit: str | None = None,
    functional_probe: str | None = None,
    max_rounds: int = 5,
    model: str | None = None,
    optimize: bool = False,
    python_executable: str | None = None,
    repo_root: str | Path | None = None,
) -> list[str]:
    """Build the argv list for a background ``dweaver generate`` job.

    The list is passed directly to :class:`subprocess.Popen` (never through a
    shell).  The zero-config path only adds the default ``--max-rounds``/``--kg``
    flags; ``--ignore-existing`` is only added when the advanced
    ``ignore_existing``/``mode="from_scratch"`` override is set, and optional
    flags (commit/probe/model) are only added when their values are provided.

    ``--force`` is always included for Web UI background jobs because the job
    manager pre-creates ``web_runs/<job_id>/`` and writes ``job.json`` /
    ``job.log`` there before spawning the CLI.  The CLI reset only removes the
    run artifacts (``work``, ``runs``, ``run_meta.json``, ``command.txt``,
    ``report.html``, ``audit.txt``), leaving the Web UI job metadata intact.
    """
    if mode not in MODES:
        raise ValueError(f"unsupported mode: {mode!r}")
    if ignore_existing is not None and not isinstance(ignore_existing, bool):
        raise ValueError(f"invalid ignore_existing: {ignore_existing!r}")
    if not isinstance(optimize, bool):
        raise ValueError(f"invalid optimize: {optimize!r}")
    if not isinstance(source, str) or not source.strip():
        raise ValueError("source is required")
    if isinstance(max_rounds, bool):
        raise ValueError(f"invalid max_rounds: {max_rounds!r}")
    try:
        rounds = int(max_rounds)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid max_rounds: {max_rounds!r}") from exc
    if not 1 <= rounds <= 20:
        raise ValueError("max_rounds must be between 1 and 20")

    exe = str(python_executable or sys.executable)
    kg_arg = str(kg) if kg else default_kg_path(repo_root)
    argv: list[str] = [
        exe,
        "-m",
        "dockweaver.cli",
        "generate",
        str(source),
        "--out",
        str(out_dir),
        "--kg",
        kg_arg,
        "--max-rounds",
        str(rounds),
    ]
    if mode == "from_scratch" or bool(ignore_existing):
        argv.append("--ignore-existing")
    if optimize:
        argv.append("--optimize")
    if commit:
        argv += ["--commit", str(commit)]
    if functional_probe:
        argv += ["--functional-probe", str(functional_probe)]
    if model:
        argv += ["--model", str(model)]
    argv.append("--force")
    return argv


# ---------------------------------------------------------------------------
# Offline demo discovery
# ---------------------------------------------------------------------------


def discover_demos(repo_root: str | Path | None = None, *, include_internal: bool = False) -> list[dict[str, Any]]:
    """Discover saved demo runs under ``demos/`` and ``demos_no_dockerfile/``."""
    root = Path(repo_root) if repo_root is not None else ROOT
    root = root.resolve()
    demos: list[dict[str, Any]] = []
    seen: set[str] = set()
    for base_name in DEMO_ROOTS:
        base = root / base_name
        if not base.is_dir():
            continue
        base_resolved = base.resolve()
        for result_path in sorted(base.glob("*/runs/*/result.json")):
            scene_dir = result_path.parents[2]
            resolved_scene = resolve_within(base_resolved, scene_dir)
            resolved_result = resolve_within(base_resolved, result_path)
            if resolved_scene is None or resolved_result is None:
                continue
            result = _read_json_file(resolved_result)
            if not isinstance(result, dict):
                continue
            raw_name = scene_dir.name
            demo_id = sanitize_job_id(raw_name, fallback="demo")
            if demo_id in seen:
                demo_id = sanitize_job_id(f"{base_name}-{raw_name}", fallback="demo")
            seen.add(demo_id)
            meta = _read_json_file(scene_dir / "run_meta.json") or {}
            if not isinstance(meta, dict):
                meta = {}
            report_path = scene_dir / "report.html"
            report_resolved = resolve_within(root, report_path)
            report_ok = bool(report_resolved and report_resolved.is_file())
            status = derive_status(result)
            attempts = result.get("attempts") or []
            llm = result.get("llm") if isinstance(result.get("llm"), dict) else {}
            tokens = int(llm.get("prompt_tokens") or 0) + int(llm.get("completion_tokens") or 0)
            elapsed = meta.get("elapsed_s", result.get("elapsed_s"))
            repo_id = str(result.get("repo_id") or meta.get("repo_id") or result_path.parent.name)
            repo_url = str(result.get("repo_url") or meta.get("repo_url") or "")
            repo_short = repo_id.replace("__", "/", 1) if "__" in repo_id else repo_id
            commit = result.get("commit") or meta.get("commit")
            mode = result.get("mode") or meta.get("mode") or "legacy"
            if mode not in ("use_existing", "from_scratch", "ignore_existing"):
                mode = "legacy"
            has_dockerfile = any(
                isinstance(a, dict) and bool(a.get("dockerfile")) for a in attempts
            )
            last_attempt = len(attempts)
            command = _read_text_file(scene_dir / "command.txt").strip() or str(meta.get("command") or "")
            entry: dict[str, Any] = {
                "id": demo_id,
                "name": raw_name,
                "scene": raw_name,
                "kind": base_name,
                "repo_id": repo_id,
                "repo": repo_short,
                "repo_url": repo_url,
                "language": result.get("language") or meta.get("language"),
                "commit": commit,
                "status": status,
                "raw_status": result.get("status"),
                "mode": mode,
                "attempts": len(attempts),
                "llm_calls": int(llm.get("calls") or 0),
                "tokens": tokens,
                "elapsed_s": elapsed,
                "report_url": f"/demos/{demo_id}/report.html" if report_ok else None,
                "has_dockerfile": has_dockerfile,
                "dockerfile_url": (
                    f"/api/demos/{demo_id}/dockerfile?attempt={last_attempt}"
                    if has_dockerfile and last_attempt
                    else None
                ),
                "blurb": DEMO_BLURBS.get(raw_name, ""),
                "command": command,
                "_scene_dir": str(scene_dir),
                "_report_path": str(report_path) if report_ok else None,
                "_result_path": str(result_path),
            }
            demos.append(entry)

    def _sort_key(entry: dict[str, Any]) -> tuple[int, str, str]:
        name = entry["name"]
        if name in DEMO_ORDER:
            return (DEMO_ORDER.index(name), entry["kind"], entry["id"])
        return (len(DEMO_ORDER), entry["kind"], entry["id"])

    demos.sort(key=_sort_key)
    if include_internal:
        return demos
    return [{k: v for k, v in d.items() if not k.startswith("_")} for d in demos]


# ---------------------------------------------------------------------------
# Job manager (background subprocesses)
# ---------------------------------------------------------------------------


def default_preflight(request: dict[str, Any]) -> None:
    """Cheap preflight before spawning a real run, with friendly errors."""
    if not docker_available():
        raise WebError(
            503,
            "Docker is unavailable: make sure Docker is installed and running "
            "(`docker info` succeeds). Offline demos remain fully browsable.",
            hint="Running a real repository requires Docker, network access, and an LLM API key.",
        )
    mode = request.get("mode", "use_existing")
    has_key = bool(
        os.environ.get("DOCKWEAVER_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
    )
    if mode == "from_scratch" and not has_key:
        raise WebError(
            400,
            "No LLM API key configured: generation from scratch requires a key "
            "(run `source scripts/env.sh` or export DOCKWEAVER_LLM_API_KEY, then "
            "restart `dweaver web`). Validating an existing Dockerfile needs no LLM "
            "key; generation/repair/optimization need a key.",
            hint="Uncheck \"Force generation from scratch\" to use the default: it detects whether the repository already has a Dockerfile, and validating an existing Dockerfile needs no LLM; --optimize is recorded as skipped when no key is available.",
        )


@dataclass
class Job:
    id: str
    source: str
    source_kind: str
    mode: str
    out_dir: Path
    log_path: Path
    created_at: str
    config: dict[str, Any] = field(default_factory=dict)
    command: list[str] = field(default_factory=list)
    state: str = "running"
    started_at: str | None = None
    finished_at: str | None = None
    returncode: int | None = None
    error: str | None = None
    done_event: threading.Event = field(
        default_factory=threading.Event, repr=False, compare=False
    )


def _extract_failure_line(log_path: Path) -> str | None:
    text, _, _ = read_log_tail(log_path, max_bytes=8192, max_lines=80)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for line in reversed(lines):
        low = line.lower()
        if "error" in low or "exception" in low or "traceback" in low or line.startswith("dweaver "):
            return line[:300]
    return lines[-1][:300] if lines else None


_UNSET = object()


class JobManager:
    """Thread-safe manager of background ``dweaver generate`` jobs."""

    def __init__(
        self,
        out_root: str | Path = DEFAULT_OUT_ROOT,
        *,
        repo_root: str | Path = ROOT,
        kg: str | None = None,
        max_concurrent: int = DEFAULT_MAX_CONCURRENT,
        command_builder: Callable[..., list[str]] | None = None,
        preflight: Callable[[dict[str, Any]], None] | None | object = _UNSET,
    ):
        self.repo_root = Path(repo_root).resolve()
        out = Path(out_root).expanduser()
        if not out.is_absolute():
            out = Path.cwd() / out
        self.out_root = out.resolve()
        self.kg = str(kg) if kg else default_kg_path(self.repo_root)
        self.max_concurrent = max(1, int(max_concurrent))
        self.command_builder = command_builder or build_generate_command
        self.preflight = default_preflight if preflight is _UNSET else preflight
        self._lock = threading.RLock()
        self._jobs: dict[str, Job] = {}
        self._load_existing()

    # -- persistence -----------------------------------------------------
    def _job_payload(self, job: Job) -> dict[str, Any]:
        return {
            "id": job.id,
            "source": job.source,
            "source_kind": job.source_kind,
            "mode": job.mode,
            "state": job.state,
            "created_at": job.created_at,
            "started_at": job.started_at,
            "finished_at": job.finished_at,
            "returncode": job.returncode,
            "error": job.error,
            "command": list(job.command),
            "config": dict(job.config),
            "log_file": "job.log",
        }

    def _write_job(self, job: Job) -> None:
        try:
            job.out_dir.mkdir(parents=True, exist_ok=True)
            target = job.out_dir / "job.json"
            tmp = job.out_dir / "job.json.tmp"
            tmp.write_text(
                json.dumps(self._job_payload(job), indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            tmp.replace(target)
        except OSError:
            pass

    def _load_existing(self) -> None:
        if not self.out_root.is_dir():
            return
        changed: list[Job] = []
        for job_file in sorted(self.out_root.glob("*/job.json")):
            data = _read_json_file(job_file)
            if not isinstance(data, dict):
                continue
            job_id = str(data.get("id") or job_file.parent.name)
            if not is_safe_job_id(job_id) or job_id != job_file.parent.name:
                continue
            out_dir = self.out_root / job_id
            if resolve_within(self.out_root, out_dir) is None:
                continue
            state = str(data.get("state") or "failed")
            if state not in ("running", "done", "failed"):
                state = "failed"
            job = Job(
                id=job_id,
                source=str(data.get("source") or ""),
                source_kind=str(data.get("source_kind") or "url"),
                mode=str(data.get("mode") or "use_existing"),
                out_dir=out_dir,
                log_path=out_dir / "job.log",
                created_at=str(data.get("created_at") or ""),
                config=data.get("config") if isinstance(data.get("config"), dict) else {},
                command=[str(x) for x in (data.get("command") or []) if isinstance(x, str)],
                state=state,
                started_at=data.get("started_at"),
                finished_at=data.get("finished_at"),
                returncode=data.get("returncode") if isinstance(data.get("returncode"), int) else None,
                error=data.get("error"),
            )
            if job.state == "running":
                # No watcher survives a server restart.
                job.state = "failed"
                job.finished_at = job.finished_at or _now_iso()
                job.error = job.error or "Service restarted and the job was interrupted. Please submit the run again."
                changed.append(job)
            job.done_event.set()
            self._jobs[job.id] = job
        for job in changed:
            self._write_job(job)

    # -- queries ---------------------------------------------------------
    def active_count(self) -> int:
        with self._lock:
            return self._count_running_locked()

    def _count_running_locked(self) -> int:
        return sum(1 for j in self._jobs.values() if j.state == "running")

    def get_job(self, job_id: str) -> Job | None:
        if not is_safe_job_id(job_id):
            return None
        with self._lock:
            return self._jobs.get(job_id)

    def list_jobs(self) -> list[Job]:
        with self._lock:
            jobs = list(self._jobs.values())
        jobs.sort(key=lambda j: (j.created_at or "", j.id), reverse=True)
        return jobs

    def wait_for(self, job_id: str, timeout: float | None = None) -> Job | None:
        job = self.get_job(job_id)
        if job is None:
            return None
        job.done_event.wait(timeout)
        return job

    # -- starting jobs ---------------------------------------------------
    def _subprocess_env(self) -> dict[str, str]:
        env = os.environ.copy()
        src = self.repo_root / "src"
        if src.is_dir():
            existing = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = str(src) + (os.pathsep + existing if existing else "")
        env.setdefault("PYTHONUNBUFFERED", "1")
        return env

    def start_job(
        self,
        *,
        source: str,
        source_kind: str = "url",
        mode: str = "use_existing",
        ignore_existing: bool | None = None,
        commit: str | None = None,
        functional_probe: str | None = None,
        max_rounds: int = 5,
        model: str | None = None,
        optimize: bool = False,
    ) -> Job:
        if not isinstance(mode, str) or mode not in MODES:
            raise WebError(400, "mode must be use_existing or from_scratch.")
        if ignore_existing is not None and not isinstance(ignore_existing, bool):
            raise WebError(400, "ignore_existing must be a boolean.")
        if ignore_existing is True or mode == "from_scratch":
            mode = "from_scratch"
            ignore_existing = True
        else:
            ignore_existing = False
        if not isinstance(optimize, bool):
            raise WebError(400, "optimize must be a boolean.")
        if not isinstance(source, str) or not source.strip():
            raise WebError(400, "Enter a repository URL or local directory.")
        if not isinstance(max_rounds, int) or isinstance(max_rounds, bool) or not 1 <= max_rounds <= 20:
            raise WebError(400, "max_rounds must be an integer from 1 to 20.")
        if source_kind == "local_path":
            try:
                local = Path(source).resolve()
            except (OSError, RuntimeError) as exc:
                raise WebError(400, f"Unable to resolve local directory: {exc}") from exc
            if not local.is_dir():
                raise WebError(400, f"Local directory does not exist or is not a directory: {source}")

        with self._lock:
            if self._count_running_locked() >= self.max_concurrent:
                raise WebError(
                    429,
                    f"{self.max_concurrent} jobs are already running; wait for one to finish before submitting another.",
                    hint="Jobs run in the background and the page shows live logs; you can submit again once one finishes.",
                )

        if self.preflight is not None:
            self.preflight(
                {
                    "source": source,
                    "source_kind": source_kind,
                    "mode": mode,
                    "ignore_existing": bool(ignore_existing),
                    "commit": commit,
                    "functional_probe": functional_probe,
                    "max_rounds": max_rounds,
                    "model": model,
                    "optimize": bool(optimize),
                }
            )

        config = {
            "mode": mode,
            "ignore_existing": bool(ignore_existing),
            "optimize": bool(optimize),
            "commit": commit,
            "functional_probe": functional_probe,
            "max_rounds": int(max_rounds),
            "model": model,
        }
        with self._lock:
            if self._count_running_locked() >= self.max_concurrent:
                raise WebError(
                    429,
                    f"{self.max_concurrent} jobs are already running; wait for one to finish before submitting another.",
                    hint="Jobs run in the background and the page shows live logs; you can submit again once one finishes.",
                )
            try:
                self.out_root.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise WebError(500, f"Unable to create output directory {self.out_root}: {exc}") from exc
            job_id: str | None = None
            out_dir: Path | None = None
            for _ in range(8):
                candidate = make_job_id(source)
                if not is_safe_job_id(candidate):
                    continue
                candidate_dir = self.out_root / candidate
                if resolve_within(self.out_root, candidate_dir) != candidate_dir.resolve():
                    continue
                if candidate_dir.exists():
                    continue
                try:
                    candidate_dir.mkdir(parents=False, exist_ok=False)
                except FileExistsError:
                    continue
                except OSError as exc:
                    raise WebError(500, f"Unable to create job directory: {exc}") from exc
                job_id, out_dir = candidate, candidate_dir
                break
            if job_id is None or out_dir is None:
                raise WebError(500, "Unable to create a unique job directory; please try again shortly.")
            job = Job(
                id=job_id,
                source=source,
                source_kind=source_kind,
                mode=mode,
                out_dir=out_dir,
                log_path=out_dir / "job.log",
                created_at=_now_iso(),
                config=config,
                state="running",
            )
            self._jobs[job.id] = job

        try:
            command = self.command_builder(
                source=source,
                out_dir=out_dir,
                mode=mode,
                ignore_existing=bool(ignore_existing),
                kg=self.kg,
                commit=commit,
                functional_probe=functional_probe,
                max_rounds=int(max_rounds),
                model=model,
                optimize=bool(optimize),
                python_executable=sys.executable,
                repo_root=self.repo_root,
            )
            if (
                not isinstance(command, (list, tuple))
                or not command
                or not all(isinstance(part, str) and part for part in command)
            ):
                raise ValueError("command builder must return a non-empty list of strings")
            command = [str(part) for part in command]
        except Exception as exc:  # noqa: BLE001 - surfaced to the caller
            with self._lock:
                job.command = []
                job.state = "failed"
                job.finished_at = _now_iso()
                job.error = f"Failed to build command: {exc}"
                self._write_job(job)
                job.done_event.set()
            raise WebError(500, f"Unable to build run command: {exc}") from exc

        with self._lock:
            job.command = command
            job.started_at = _now_iso()
            self._write_job(job)

        try:
            log_fh = open(job.log_path, "wb")
        except OSError as exc:
            with self._lock:
                job.state = "failed"
                job.finished_at = _now_iso()
                job.error = f"Unable to open log file: {exc}"
                self._write_job(job)
                job.done_event.set()
            raise WebError(500, f"Unable to open log file: {exc}") from exc

        try:
            proc = subprocess.Popen(  # noqa: S603 - argv list, no shell
                command,
                cwd=str(self.repo_root),
                env=self._subprocess_env(),
                stdin=subprocess.DEVNULL,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                close_fds=True,
            )
        except Exception as exc:  # noqa: BLE001 - surfaced to the caller
            try:
                log_fh.close()
            except OSError:
                pass
            with self._lock:
                job.state = "failed"
                job.finished_at = _now_iso()
                job.returncode = None
                job.error = f"Unable to start run process: {exc}"
                self._write_job(job)
                job.done_event.set()
            raise WebError(500, f"Unable to start run process: {exc}") from exc
        finally:
            try:
                log_fh.close()
            except OSError:
                pass

        watcher = threading.Thread(
            target=self._watch,
            args=(job, proc),
            name=f"dweaver-web-watch-{job.id}",
            daemon=True,
        )
        watcher.start()
        return job

    def _watch(self, job: Job, proc: subprocess.Popen) -> None:
        rc: int | None
        try:
            rc = proc.wait()
        except Exception as exc:  # noqa: BLE001 - best effort watcher
            rc = None
            with self._lock:
                job.error = f"Failed while waiting for the process: {exc}"
        finished = _now_iso()
        with self._lock:
            job.returncode = rc
            job.finished_at = finished
            if rc == 0:
                job.state = "done"
            else:
                job.state = "failed"
                if not job.error:
                    line = _extract_failure_line(job.log_path)
                    if rc is None:
                        job.error = "Job process terminated unexpectedly."
                    elif line:
                        job.error = f"Job failed (exit code {rc}): {line}"
                    else:
                        job.error = f"Job failed (exit code {rc}). Check the log."
            self._write_job(job)
            job.done_event.set()


# ---------------------------------------------------------------------------
# Application state + job/demo serialization
# ---------------------------------------------------------------------------


def _mode_label(mode: str) -> str:
    if mode == "use_existing":
        return "use_existing"
    if mode == "from_scratch":
        return "from_scratch"
    if mode == "ignore_existing":
        return "ignore_existing"
    return "legacy"


def _describe_attempt(
    job: Job,
    run_dir: Path | None,
    index: int,
    attempt: dict[str, Any],
) -> dict[str, Any]:
    round_no = index
    try:
        round_no = int(attempt.get("round") or index)
    except (TypeError, ValueError):
        round_no = index
    build = attempt.get("build") if isinstance(attempt.get("build"), dict) else {}
    validation = attempt.get("validation") if isinstance(attempt.get("validation"), dict) else {}
    smoke = validation.get("smoke") if isinstance(validation.get("smoke"), dict) else {}
    functional = validation.get("functional")

    dockerfile = attempt.get("dockerfile")
    if not isinstance(dockerfile, str) or not dockerfile:
        dockerfile = ""
        if run_dir is not None:
            candidate = resolve_within(run_dir, f"attempt_{round_no:02d}/Dockerfile")
            if candidate and candidate.is_file():
                dockerfile = _read_text_file(candidate)

    build_log_tail = build.get("log_tail")
    if not isinstance(build_log_tail, str) or not build_log_tail:
        build_log_tail = ""
        if run_dir is not None:
            candidate = resolve_within(run_dir, f"attempt_{round_no:02d}/build.log")
            if candidate and candidate.is_file():
                build_log_tail, _, _ = read_log_tail(candidate, max_bytes=8192, max_lines=80)

    l0: bool | None = None
    if "success" in build:
        l0 = bool(build.get("success"))
    l1: bool | None = None
    if "passed" in smoke:
        l1 = bool(smoke.get("passed"))
    elif "runtime_success" in validation:
        l1 = bool(validation.get("runtime_success"))
    l2: bool | None = None
    if functional is not None:
        if isinstance(functional, dict) and "passed" in functional:
            l2 = bool(functional.get("passed"))
        elif "functional_passed" in validation:
            l2 = bool(validation.get("functional_passed"))
        elif not isinstance(functional, dict):
            l2 = bool(functional)

    stage_status = "unknown"
    if l0 is False:
        stage_status = "failed"
    elif l2 is True:
        stage_status = "functional_verified"
    elif l1 is False or l2 is False:
        stage_status = "build_only"
    elif l1 is True:
        stage_status = "runtime_verified"
    elif l0 is True:
        stage_status = "build_only"

    source = attempt.get("source")
    if not isinstance(source, str) or not source:
        source = "initial" if index == 1 else "repair"

    functional_log_tail = ""
    if isinstance(functional, dict):
        raw_tail = functional.get("log_tail") or functional.get("logs_tail") or ""
        if isinstance(raw_tail, str):
            functional_log_tail = raw_tail[-4000:]

    return {
        "round": round_no,
        "index": index,
        "source": source,
        "stage_status": stage_status,
        "dockerfile": dockerfile,
        "dockerfile_sha256": attempt.get("dockerfile_sha256"),
        "dockerfile_url": (
            f"/api/runs/{job.id}/dockerfile?attempt={round_no}" if dockerfile else None
        ),
        "l0": l0,
        "l1": l1,
        "l2": l2,
        "build_error": build.get("error") or "",
        "build_duration_s": build.get("duration_s"),
        "build_log_tail": build_log_tail,
        "functional_log_tail": functional_log_tail,
        "hadolint": attempt.get("hadolint") if isinstance(attempt.get("hadolint"), dict) else None,
        "repair_knowledge": attempt.get("repair_knowledge"),
        "validation": {
            "smoke_exit_code": smoke.get("exit_code") if isinstance(smoke, dict) else None,
            "smoke_duration_s": smoke.get("duration_s") if isinstance(smoke, dict) else None,
            "smoke_logs_tail": (
                str(smoke.get("logs_tail") or "")[-2000:] if isinstance(smoke, dict) else ""
            ),
            "functional_exit_code": (
                functional.get("exit_code")
                if isinstance(functional, dict)
                else None
            ),
            "functional_duration_s": (
                functional.get("duration_s")
                if isinstance(functional, dict)
                else None
            ),
        },
    }


def _elapsed_for_job(job: Job, meta: dict[str, Any]) -> float | None:
    if isinstance(meta, dict) and meta.get("elapsed_s") is not None:
        try:
            return float(meta["elapsed_s"])
        except (TypeError, ValueError):
            pass
    if job.started_at:
        try:
            start = datetime.fromisoformat(job.started_at)
            end = (
                datetime.fromisoformat(job.finished_at)
                if job.finished_at
                else datetime.now(timezone.utc)
            )
            return round(max(0.0, (end - start).total_seconds()), 1)
        except ValueError:
            pass
    return None


class WebApp:
    """HTTP application state: job manager, demo discovery, serialization."""

    def __init__(
        self,
        *,
        repo_root: str | Path = ROOT,
        out_root: str | Path = DEFAULT_OUT_ROOT,
        kg: str | None = None,
        max_concurrent: int = DEFAULT_MAX_CONCURRENT,
        command_builder: Callable[..., list[str]] | None = None,
        preflight: Callable[[dict[str, Any]], None] | None | object = _UNSET,
    ):
        self.repo_root = Path(repo_root).resolve()
        out = Path(out_root).expanduser()
        if not out.is_absolute():
            out = Path.cwd() / out
        self.out_root = out.resolve()
        if kg:
            kp = Path(kg).expanduser()
            if not kp.is_absolute():
                if (self.repo_root / kp).is_file():
                    kp = self.repo_root / kp
                elif kp.is_file():
                    kp = kp.resolve()
            self.kg = str(kp)
        else:
            self.kg = default_kg_path(self.repo_root)
        self.manager = JobManager(
            self.out_root,
            repo_root=self.repo_root,
            kg=self.kg,
            max_concurrent=max_concurrent,
            command_builder=command_builder,
            preflight=preflight,
        )
        self.started_at = _now_iso()

    # -- demos -----------------------------------------------------------
    def list_demos(self) -> list[dict[str, Any]]:
        return discover_demos(self.repo_root)

    def _find_demo(self, demo_id: str) -> dict[str, Any] | None:
        if not is_safe_job_id(demo_id):
            return None
        for entry in discover_demos(self.repo_root, include_internal=True):
            if entry["id"] == demo_id:
                return entry
        return None

    def demo_report_file(self, demo_id: str) -> Path | None:
        entry = self._find_demo(demo_id)
        if entry is None or not entry.get("_report_path"):
            return None
        candidate = resolve_within(self.repo_root, entry["_report_path"])
        if candidate is None or not candidate.is_file():
            return None
        allowed = False
        for base_name in DEMO_ROOTS:
            base = (self.repo_root / base_name).resolve()
            if candidate == base or base in candidate.parents:
                allowed = True
                break
        return candidate if allowed else None

    def demo_dockerfile(self, demo_id: str, attempt: int) -> str | None:
        entry = self._find_demo(demo_id)
        if entry is None:
            return None
        scene_dir = resolve_within(self.repo_root, entry["_scene_dir"])
        if scene_dir is None:
            return None
        allowed = False
        for base_name in DEMO_ROOTS:
            base = (self.repo_root / base_name).resolve()
            if scene_dir == base or base in scene_dir.parents:
                allowed = True
                break
        if not allowed:
            return None
        runs_dir = scene_dir / "runs"
        if not runs_dir.is_dir():
            return None
        pattern = f"*/attempt_{attempt:02d}/Dockerfile"
        for candidate in sorted(runs_dir.glob(pattern)):
            resolved = resolve_within(scene_dir, candidate)
            if resolved and resolved.is_file():
                return _read_text_file(resolved)
        return None

    # -- runs ------------------------------------------------------------
    def start_run(self, payload: Any) -> dict[str, Any]:
        request = validate_run_request(payload)
        job = self.manager.start_job(
            source=request["source"],
            source_kind=request["source_kind"],
            mode=request["mode"],
            ignore_existing=request.get("ignore_existing", False),
            commit=request["commit"],
            functional_probe=request["functional_probe"],
            max_rounds=request["max_rounds"],
            model=request["model"],
            optimize=request.get("optimize", False),
        )
        detail = self.job_detail(job.id)
        if detail is None:
            raise WebError(500, "Job started but its details could not be read; refresh the page.")
        return detail

    def _result_snapshot(
        self, job: Job
    ) -> tuple[dict[str, Any], dict[str, Any] | None, Path | None]:
        meta = _read_json_file(job.out_dir / "run_meta.json") or {}
        if not isinstance(meta, dict):
            meta = {}
        runs_dir = job.out_dir / "runs"
        result: dict[str, Any] | None = None
        run_dir: Path | None = None
        if runs_dir.is_dir():
            for result_file in sorted(runs_dir.glob("*/result.json")):
                resolved = resolve_within(self.out_root, result_file)
                if resolved is None:
                    continue
                data = _read_json_file(resolved)
                if isinstance(data, dict):
                    result = data
                    run_dir = resolved.parent
                    break
        return meta, result, run_dir

    def _probe_snapshot(
        self, job: Job, meta: dict[str, Any], result: dict[str, Any] | None
    ) -> dict[str, Any]:
        data = result or {}
        probe = meta.get("probe") if isinstance(meta.get("probe"), dict) else {}

        def first(*values: Any) -> Any:
            for value in values:
                if value is not None and value != "":
                    return value
            return None

        command = first(
            data.get("functional_probe"),
            meta.get("functional_probe"),
            probe.get("functional_probe"),
        )
        source = first(
            data.get("functional_probe_source"),
            meta.get("functional_probe_source"),
            probe.get("functional_probe_source"),
        )
        rule = first(
            data.get("functional_probe_rule"),
            meta.get("functional_probe_rule"),
            probe.get("functional_probe_rule"),
        )
        evidence = first(
            data.get("functional_probe_evidence"),
            meta.get("functional_probe_evidence"),
            probe.get("functional_probe_evidence"),
        )
        reason = first(
            data.get("functional_probe_reason"),
            meta.get("functional_probe_reason"),
            probe.get("functional_probe_reason"),
        )
        configured = job.config.get("functional_probe") if isinstance(job.config, dict) else None
        if command is None and source is None and configured:
            command = configured
            source = "user"
            reason = reason or "explicitly provided via advanced Web UI option"
        return {
            "command": command,
            "source": source,
            "rule": rule,
            "evidence": evidence,
            "reason": reason,
        }

    def _probe_fields(self, job: Job, meta: dict[str, Any], result: dict[str, Any] | None) -> dict[str, Any]:
        probe = self._probe_snapshot(job, meta, result)
        return {
            "functional_probe": probe["command"],
            "functional_probe_source": probe["source"],
            "functional_probe_rule": probe["rule"],
            "functional_probe_evidence": probe["evidence"],
            "functional_probe_reason": probe["reason"],
            "probe": probe,
        }

    def _summary(
        self, job: Job, meta: dict[str, Any], result: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        if result is None and not meta:
            return None
        if result is not None:
            llm = result.get("llm") if isinstance(result.get("llm"), dict) else {}
            prompt_tokens = int(llm.get("prompt_tokens") or 0)
            completion_tokens = int(llm.get("completion_tokens") or 0)
            meta_llm = meta.get("llm") if isinstance(meta.get("llm"), dict) else {}
            return {
                "status": derive_status(result) if result.get("status") != "unknown" else "unknown",
                "raw_status": result.get("status"),
                "mode": _mode_label(str(result.get("mode") or meta.get("mode") or job.mode)),
                "repo_id": result.get("repo_id") or meta.get("repo_id"),
                "repo_url": result.get("repo_url") or meta.get("repo_url"),
                "commit": result.get("commit") or meta.get("commit"),
                "language": result.get("language") or meta.get("language"),
                "model": result.get("model") or meta_llm.get("model") or job.config.get("model"),
                "attempts": len(result.get("attempts") or []),
                "build_success": result.get("build_success"),
                "runtime_success": result.get("runtime_success"),
                "functional_success": result.get("functional_success"),
                "verification_success": result.get("verification_success"),
                "original_dockerfile_present": result.get("original_dockerfile_present"),
                "llm_calls": int(llm.get("calls") or 0),
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "tokens": prompt_tokens + completion_tokens,
                "elapsed_s": meta.get("elapsed_s", result.get("elapsed_s")),
                "llm_required": result.get("llm_required"),
                "llm_skipped": result.get("llm_skipped") or [],
                "optimization": result.get("optimization"),
                **self._probe_fields(job, meta, result),
            }
        meta_llm = meta.get("llm") if isinstance(meta.get("llm"), dict) else {}
        return {
            "status": meta.get("status") if job.state != "running" else None,
            "raw_status": meta.get("status"),
            "mode": _mode_label(str(meta.get("mode") or job.mode)),
            "repo_id": meta.get("repo_id"),
            "repo_url": meta.get("repo_url"),
            "commit": meta.get("commit"),
            "language": meta.get("language"),
            "model": meta_llm.get("model") or job.config.get("model"),
            "attempts": None,
            "build_success": None,
            "runtime_success": None,
            "functional_success": None,
            "verification_success": None,
            "original_dockerfile_present": None,
            "llm_calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "tokens": 0,
            "elapsed_s": None,
            "llm_required": meta.get("llm_required"),
            "llm_skipped": meta.get("llm_skipped") or [],
            "optimization": meta.get("optimization"),
            **self._probe_fields(job, meta, result),
        }

    def _report_url(self, job: Job) -> str | None:
        report = resolve_within(self.out_root, job.out_dir / "report.html")
        if report is None or not report.is_file():
            return None
        return f"/runs/{job.id}/report.html"

    def _job_common(self, job: Job, meta: dict[str, Any], result: dict[str, Any] | None) -> dict[str, Any]:
        return {
            "id": job.id,
            "source": job.source,
            "source_kind": job.source_kind,
            "mode": job.mode,
            "state": job.state,
            "created_at": job.created_at,
            "started_at": job.started_at,
            "finished_at": job.finished_at,
            "returncode": job.returncode,
            "elapsed_s": _elapsed_for_job(job, meta),
            "config": dict(job.config),
            "report_url": self._report_url(job),
            "log_url": f"/api/runs/{job.id}/log",
            "errors": (result or {}).get("errors") or [],
            **self._probe_fields(job, meta, result),
        }

    def job_summary_entry(self, job: Job) -> dict[str, Any]:
        meta, result, _ = self._result_snapshot(job)
        summary = self._summary(job, meta, result)
        status = summary.get("status") if summary else None
        entry = self._job_common(job, meta, result)
        entry.update(
            {
                "status": status,
                "summary": summary,
                "error": _friendly_error(job.error) if job.state == "failed" else None,
            }
        )
        return entry

    def list_runs(self) -> dict[str, Any]:
        jobs = self.manager.list_jobs()
        items = [self.job_summary_entry(j) for j in jobs]
        return {
            "runs": items,
            "count": len(items),
            "active": self.manager.active_count(),
            "max_concurrent": self.manager.max_concurrent,
        }

    def job_detail(self, job_id: str) -> dict[str, Any] | None:
        job = self.manager.get_job(job_id)
        if job is None:
            return None
        if resolve_within(self.out_root, job.out_dir) is None:
            return None
        meta, result, run_dir = self._result_snapshot(job)
        summary = self._summary(job, meta, result)
        log_tail, log_truncated, log_bytes = read_log_tail(job.log_path)
        attempts: list[dict[str, Any]] = []
        if result is not None and run_dir is not None:
            raw_attempts = result.get("attempts") or []
            for idx, raw in enumerate(raw_attempts, 1):
                if isinstance(raw, dict):
                    attempts.append(_describe_attempt(job, run_dir, idx, raw))
        detail = self._job_common(job, meta, result)
        detail.update(
            {
                "command_display": shlex.join(job.command) if job.command else "",
                "log_tail": log_tail,
                "log_truncated": log_truncated,
                "log_bytes": log_bytes,
                "summary": summary,
                "attempts": attempts,
                "error": (
                    _friendly_error(job.error, log_tail)
                    if job.state == "failed"
                    else None
                ),
                "error_raw": job.error if job.state == "failed" else None,
            }
        )
        return detail

    def job_log_text(self, job_id: str, *, max_bytes: int = 2_000_000) -> str | None:
        job = self.manager.get_job(job_id)
        if job is None or resolve_within(self.out_root, job.out_dir) is None:
            return None
        if not job.log_path.is_file():
            return None
        text, _, _ = read_log_tail(job.log_path, max_bytes=max_bytes, max_lines=100_000)
        return text

    def job_report_file(self, job_id: str) -> Path | None:
        job = self.manager.get_job(job_id)
        if job is None:
            return None
        report = resolve_within(self.out_root, job.out_dir / "report.html")
        if report is None or not report.is_file():
            return None
        return report

    def job_dockerfile(self, job_id: str, attempt: int) -> str | None:
        job = self.manager.get_job(job_id)
        if job is None:
            return None
        if resolve_within(self.out_root, job.out_dir) is None:
            return None
        runs_dir = job.out_dir / "runs"
        if not runs_dir.is_dir():
            return None
        pattern = f"*/attempt_{attempt:02d}/Dockerfile"
        for candidate in sorted(runs_dir.glob(pattern)):
            resolved = resolve_within(self.out_root, candidate)
            if resolved and resolved.is_file():
                return _read_text_file(resolved)
        return None

    def health(self) -> dict[str, Any]:
        has_key = bool(
            os.environ.get("DOCKWEAVER_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
        )
        return {
            "ok": True,
            "name": "DockWeaver",
            "version": __version__,
            "out_root": str(self.out_root),
            "docker_binary": shutil.which("docker") is not None,
            "llm_key_configured": has_key,
            "keyless_existing_validation": True,
            "max_concurrent": self.manager.max_concurrent,
            "active": self.manager.active_count(),
            "demo_count": len(discover_demos(self.repo_root)),
        }


# ---------------------------------------------------------------------------
# HTTP server
# ---------------------------------------------------------------------------


_UI_CACHE: str | None = None


def render_index_html() -> str:
    """Return the self-contained single-page app HTML."""
    global _UI_CACHE
    if _UI_CACHE is None:
        _UI_CACHE = UI_PATH.read_text(encoding="utf-8")
    return _UI_CACHE


def _parse_attempt(query: dict[str, list[str]]) -> int:
    raw_values = query.get("attempt")
    if not raw_values:
        raise WebError(400, "Missing attempt parameter (e.g. ?attempt=1).")
    raw = str(raw_values[0]).strip()
    if not raw.isdigit():
        raise WebError(400, "attempt parameter must be an integer from 1 to 99.")
    value = int(raw)
    if not 1 <= value <= 99:
        raise WebError(400, "attempt parameter must be an integer from 1 to 99.")
    return value


class WebHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = f"DockWeaverWeb/{__version__}"

    @property
    def app(self) -> WebApp:
        return self.server.app  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003 - stdlib hook
        # Keep the console clean; real errors are printed from exception paths.
        return

    # -- response helpers -------------------------------------------------
    def _send_bytes(
        self,
        body: bytes,
        content_type: str,
        *,
        status: int = 200,
        headers: dict[str, str] | None = None,
        cache_control: str = "no-store",
    ) -> None:
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Connection", "close")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body and self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(body, "application/json; charset=utf-8", status=status)

    def _send_error_response(self, exc: WebError) -> None:
        payload: dict[str, Any] = {"error": exc.message}
        if exc.hint:
            payload["hint"] = exc.hint
        self._send_json(payload, status=exc.status)

    def _read_body(self) -> bytes:
        if self.headers.get("Transfer-Encoding"):
            raise WebError(400, "Transfer-Encoding is not supported; send JSON with Content-Length.")
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise WebError(411, "Missing Content-Length header.")
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise WebError(400, "Invalid Content-Length.") from exc
        if length <= 0:
            raise WebError(400, "Request body is empty.")
        if length > MAX_BODY_BYTES:
            raise WebError(413, "Request body is too large.")
        body = self.rfile.read(length)
        if len(body) != length:
            raise WebError(400, "Request body was not read completely.")
        return body

    # -- GET --------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802 - stdlib hook
        try:
            self._dispatch_get()
        except WebError as exc:
            if self.path.startswith("/api/"):
                self._send_error_response(exc)
            else:
                self._send_bytes(
                    f"<h1>DockWeaver Web</h1><p>{exc.message}</p>".encode("utf-8"),
                    "text/html; charset=utf-8",
                    status=exc.status,
                )
        except Exception as exc:  # noqa: BLE001 - never crash the handler thread
            traceback.print_exc()
            self._send_json({"error": "Internal server error", "detail": str(exc)}, status=500)

    def _dispatch_get(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path or "/"
        query = urllib.parse.parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            self._send_bytes(
                render_index_html().encode("utf-8"),
                "text/html; charset=utf-8",
            )
            return
        if path == "/favicon.ico":
            self._send_bytes(b"", "image/x-icon", status=204)
            return
        if path == "/api/health":
            self._send_json(self.app.health())
            return
        if path == "/api/demos":
            demos = self.app.list_demos()
            self._send_json({"demos": demos, "count": len(demos)})
            return
        if path == "/api/runs":
            self._send_json(self.app.list_runs())
            return

        match = re.fullmatch(r"/api/runs/([^/]+)/log", path)
        if match:
            job_id = urllib.parse.unquote(match.group(1))
            text = self.app.job_log_text(job_id)
            if text is None:
                raise WebError(404, "Job not found or log not yet generated.")
            self._send_bytes(text.encode("utf-8"), "text/plain; charset=utf-8")
            return

        match = re.fullmatch(r"/api/runs/([^/]+)/dockerfile", path)
        if match:
            job_id = urllib.parse.unquote(match.group(1))
            attempt = _parse_attempt(query)
            text = self.app.job_dockerfile(job_id, attempt)
            if text is None:
                raise WebError(404, "Dockerfile not found for this job (the job does not exist or this attempt did not produce a file).")
            self._send_bytes(
                text.encode("utf-8"),
                "text/plain; charset=utf-8",
                headers={
                    "Content-Disposition": f'attachment; filename="Dockerfile.attempt_{attempt:02d}"'
                },
            )
            return

        match = re.fullmatch(r"/api/runs/([^/]+)", path)
        if match:
            job_id = urllib.parse.unquote(match.group(1))
            detail = self.app.job_detail(job_id)
            if detail is None:
                raise WebError(404, "Job not found.")
            self._send_json(detail)
            return

        match = re.fullmatch(r"/api/demos/([^/]+)/dockerfile", path)
        if match:
            demo_id = urllib.parse.unquote(match.group(1))
            attempt = _parse_attempt(query)
            text = self.app.demo_dockerfile(demo_id, attempt)
            if text is None:
                raise WebError(404, "Dockerfile not found for this demo scenario.")
            self._send_bytes(
                text.encode("utf-8"),
                "text/plain; charset=utf-8",
                headers={
                    "Content-Disposition": f'attachment; filename="Dockerfile.attempt_{attempt:02d}"'
                },
            )
            return

        match = re.fullmatch(r"/runs/([^/]+)/report\.html", path)
        if match:
            job_id = urllib.parse.unquote(match.group(1))
            report = self.app.job_report_file(job_id)
            if report is None:
                raise WebError(404, "Report not yet generated, or job not found.")
            report_bytes = report.read_bytes()
            self._send_bytes(
                report_bytes,
                "text/html; charset=utf-8",
                cache_control="no-cache",
            )
            return

        match = re.fullmatch(r"/demos/([^/]+)/report\.html", path)
        if match:
            demo_id = urllib.parse.unquote(match.group(1))
            report = self.app.demo_report_file(demo_id)
            if report is None:
                raise WebError(404, "Demo report not found.")
            report_bytes = report.read_bytes()
            self._send_bytes(
                report_bytes,
                "text/html; charset=utf-8",
                cache_control="no-cache",
            )
            return

        if path.startswith("/api/"):
            raise WebError(404, "API endpoint not found.")
        raise WebError(404, "Page not found.")

    # -- POST -------------------------------------------------------------
    def do_POST(self) -> None:  # noqa: N802 - stdlib hook
        try:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path or "/"
            if path != "/api/runs":
                raise WebError(405 if path.startswith("/api/") else 404, "Only POST /api/runs is supported.")
            body = self._read_body()
            try:
                payload = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise WebError(400, "Request body is not valid JSON.") from exc
            detail = self.app.start_run(payload)
            self._send_json(detail, status=202)
        except WebError as exc:
            self._send_error_response(exc)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._send_json({"error": "Internal server error", "detail": str(exc)}, status=500)


class WebServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], app: WebApp):
        self.app = app
        super().__init__(server_address, WebHandler)

    def handle_error(self, request: Any, client_address: Any) -> None:
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError)):
            return
        super().handle_error(request, client_address)


def create_app(
    *,
    repo_root: str | Path = ROOT,
    out_root: str | Path = DEFAULT_OUT_ROOT,
    kg: str | None = None,
    max_concurrent: int = DEFAULT_MAX_CONCURRENT,
    command_builder: Callable[..., list[str]] | None = None,
    preflight: Callable[[dict[str, Any]], None] | None | object = _UNSET,
) -> WebApp:
    return WebApp(
        repo_root=repo_root,
        out_root=out_root,
        kg=kg,
        max_concurrent=max_concurrent,
        command_builder=command_builder,
        preflight=preflight,
    )


def create_server(
    app: WebApp,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
) -> WebServer:
    return WebServer((host, int(port)), app)


def run_server(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    out_root: str | Path = DEFAULT_OUT_ROOT,
    *,
    kg: str | None = None,
    repo_root: str | Path = ROOT,
    open_browser: bool = True,
    max_concurrent: int = DEFAULT_MAX_CONCURRENT,
) -> int:
    """Start the blocking HTTP server; returns a process exit code."""
    app = create_app(
        repo_root=repo_root,
        out_root=out_root,
        kg=kg,
        max_concurrent=max_concurrent,
    )
    try:
        server = create_server(app, host=host, port=int(port))
    except OSError as exc:
        print(
            f"dweaver web: error: cannot listen on {host}:{port}: {exc}",
            file=sys.stderr,
        )
        print(
            "Hint: choose another port with `dweaver web --port 8080`.",
            file=sys.stderr,
        )
        return 2

    bound_host, bound_port = server.server_address[0], server.server_address[1]
    display_host = "127.0.0.1" if bound_host in ("0.0.0.0", "::") else bound_host
    url = f"http://{display_host}:{bound_port}/"
    print("DockWeaver Web UI")
    print(f"  Open page: {url}")
    if host in ("0.0.0.0", "::"):
        print(
            "  Note: listening on all interfaces (--host 0.0.0.0). The Web UI can start local build jobs and inherits the LLM key environment variable,"
        )
        print(
            "        so use it only on a trusted network; the default 127.0.0.1 + SSH tunnel is recommended: "
            "ssh -L 8000:127.0.0.1:8000 user@host"
        )
    print(f"  Output directory: {app.out_root}  (each job writes to <job_id>/)")
    print("  Offline demos: open the page to browse 6 saved scenarios, no Docker / API key needed")
    print("  Run a new repository: requires Docker + network + LLM key (source scripts/env.sh)")
    print("  Press Ctrl+C to stop the server")
    sys.stdout.flush()

    if open_browser and host not in ("0.0.0.0", "::"):
        def _open() -> None:
            try:
                webbrowser.open(url)
            except Exception:  # noqa: BLE001 - headless / no browser is fine
                pass

        threading.Timer(0.4, _open).start()

    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\nShutting down the Web service ...", flush=True)
    finally:
        try:
            server.server_close()
        except Exception:  # noqa: BLE001
            pass
    print("Stopped.", flush=True)
    return 0
