"""Prompt templates for the DockWeaver pipeline.

Design rules:
  * From-scratch/evaluation mode never includes the original Dockerfile (it has
    been archived).  Default user mode starts from the existing Dockerfile as
    attempt 1 and passes that same Dockerfile explicitly to the repair prompt
    only when build or validation fails.
  * Knowledge is quoted together with provenance where available.
  * Outputs are strictly Dockerfile / JSON to simplify parsing.
"""
from __future__ import annotations

import json
from typing import Any


def build_file_selection_prompt(structure: str) -> str:
    return f"""You are analyzing a repository to generate a Dockerfile.

Below is the repository tree. The repository does **not** contain a Dockerfile or
Containerfile; do not ask for one.

## Repository tree
{structure}

## Task
Select up to 10 files whose contents are most useful for determining:
1. programming language and package manager;
2. build tool and production entry point;
3. dependencies and required system packages;
4. runtime version, environment variables, and configuration files.

Prefer dependency manifests, build configuration, entry points, and READMEs.
Return a JSON array of repository-relative paths only, e.g.:
["package.json", "src/main.py", "README.md"]
Output only the JSON array."""


def build_understanding_prompt(structure: str, contents: dict[str, str]) -> str:
    files = "\n\n".join(f"### {name}\n```\n{text}\n```" for name, text in contents.items())
    return f"""You are a software build expert. Infer a structured profile of the project.

## Repository tree
{structure}

## Selected files
{files}

## Output
Return a JSON object with these fields (use null when unknown):
{{
  "language": "python | nodejs | go | java | rust | php | ruby | dotnet | other",
  "package_manager": "pip | poetry | npm | yarn | pnpm | go | maven | gradle | cargo | gem | composer | other",
  "is_monorepo": true,
  "build_tool": "e.g., tsc, webpack, maven, cargo, go build, setuptools",
  "entrypoint": "production start command (not a dev/watch server)",
  "exposed_port": "port as string, e.g. 8080",
  "build_artifact_path": "e.g. dist/, target/, build/",
  "system_packages": ["gcc", "libpq-dev"],
  "runtime_version": "e.g. 3.11",
  "env_vars": ["DATABASE_URL", "SECRET_KEY"],
  "test_command": "a command that runs the project's tests, or null",
  "functional_probe": "a command that demonstrates the built application works, or null",
  "notes": "anything else important for building and running the project"
}}
Output only valid JSON."""


def _knowledge_lines(knowledge: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    if not knowledge:
        return lines

    if knowledge.get("base_image"):
        bi = knowledge["base_image"]
        lines.append("### Recommended base image")
        lines.append(
            f"- {bi.get('name')} (os={bi.get('os')}, "
            f"provenance={bi.get('provenance', 'unknown')})"
        )
        lines.append("")

    if knowledge.get("exemplar"):
        ex = knowledge["exemplar"]
        lines.append("### Reference exemplar (from a different repository)")
        lines.append(f"provenance: {ex.get('provenance', 'unknown')}")
        lines.append("```dockerfile")
        lines.append(str(ex.get("content", ""))[:5000])
        lines.append("```")
        lines.append("")

    good = knowledge.get("good_instructions") or []
    if good:
        lines.append("### Instructions to follow")
        for g in good[:8]:
            rule = f" [rule: {g.get('rule_desc')}]" if g.get("rule_desc") else ""
            prov = f" (source: {g.get('provenance')})" if g.get("provenance") else ""
            lines.append(f"- `{g.get('code')}`{rule}{prov}")
        lines.append("")

    bad = knowledge.get("bad_instructions") or []
    if bad:
        lines.append("### Anti-patterns to avoid")
        for b in bad[:5]:
            rule = f" [rule: {b.get('rule_desc')}]" if b.get("rule_desc") else ""
            prov = f" (source: {b.get('provenance')})" if b.get("provenance") else ""
            lines.append(f"- `{b.get('code')}`{rule}{prov}")
        lines.append("")

    errors = knowledge.get("errors") or []
    if errors:
        lines.append("### Known failure patterns")
        for e in errors[:5]:
            lines.append(
                f"- symptom: {e.get('symptom')}; fix: {e.get('solution')} "
                f"(provenance: {e.get('provenance', 'unknown')})"
            )
        lines.append("")
    return lines


def build_generation_prompt(
    profile: dict[str, Any],
    contents: dict[str, str],
    knowledge: dict[str, Any] | None = None,
) -> str:
    parts = [
        "You are a Docker expert. Write a production-ready Dockerfile for the project below.",
        "",
        "## Project profile",
        "```json",
        json.dumps(profile, indent=2, ensure_ascii=False),
        "```",
        "",
        "## Key file contents",
    ]
    for name, content in list(contents.items())[:6]:
        parts += [f"### {name}", "```", content[:4000], "```"]
    parts.append("")
    klines = _knowledge_lines(knowledge or {})
    if klines:
        parts += ["## Retrieved knowledge (provenance is shown)", *klines]

    parts += [
        "## Requirements",
        "- Use a minimal, reproducible base image with an explicit version tag.",
        "- Install only required system packages and clean package-manager caches.",
        "- Copy dependency manifests first to benefit from layer caching.",
        "- Run as a non-root user where feasible.",
        "- Set a correct entrypoint/cmd and expose the runtime port if applicable.",
        "- Do not use a development server as the production entrypoint.",
        "- This is from-scratch mode: the repository does not contain a Dockerfile; reason from the files above.",
        "",
        "Output only the Dockerfile content, with no explanation and no Markdown fences.",
    ]
    return "\n".join(parts)


def build_repair_prompt(
    dockerfile: str,
    error_log: str,
    knowledge: dict[str, Any] | None = None,
    validation_feedback: str = "",
) -> str:
    parts = [
        "You are a Docker expert. The Dockerfile below failed to build or failed a",
        "runtime/functional check. Diagnose the root cause and output a corrected",
        "Dockerfile.",
        "",
        "## Current Dockerfile",
        "```dockerfile",
        dockerfile,
        "```",
        "",
        "## Error log / failure signal",
        "```",
        error_log[-6000:],
        "```",
    ]
    if validation_feedback:
        parts += ["", "## Validation feedback", "```", validation_feedback[-3000:], "```"]
    klines = _knowledge_lines(knowledge or {})
    if klines:
        parts += ["", "## Retrieved repair knowledge", *klines]
    parts += [
        "",
        "Fix the root cause, not just the symptom. Keep changes minimal and preserve",
        "working parts of the Dockerfile. Output only the corrected Dockerfile, with",
        "no explanation and no Markdown fences.",
    ]
    return "\n".join(parts)


def build_optimize_prompt(
    dockerfile: str,
    *,
    profile: dict[str, Any] | None = None,
    contents: dict[str, str] | None = None,
    knowledge: dict[str, Any] | None = None,
    validation_context: dict[str, Any] | None = None,
    quality_metrics: dict[str, Any] | None = None,
) -> str:
    """Prompt the LLM for an improved candidate given a validated Dockerfile."""
    parts = [
        "You are a Docker expert. The existing Dockerfile below already builds and",
        "passes validation. Propose an improved Dockerfile that keeps the same",
        "runtime/functional behaviour while improving container quality.",
        "",
        "## Original (validated) Dockerfile",
        "```dockerfile",
        dockerfile,
        "```",
        "",
        "## Validation context",
        "```json",
        json.dumps(validation_context or {}, indent=2, ensure_ascii=False),
        "```",
        "",
        "## Quality metrics of the original",
        "```json",
        json.dumps(quality_metrics or {}, indent=2, ensure_ascii=False),
        "```",
    ]
    if profile:
        parts += [
            "",
            "## Project profile",
            "```json",
            json.dumps(profile, indent=2, ensure_ascii=False),
            "```",
        ]
    if contents:
        parts.append("")
        parts.append("## Selected repository files")
        for name, content in list(contents.items())[:6]:
            parts += [f"### {name}", "```", str(content)[:4000], "```"]
    klines = _knowledge_lines(knowledge or {})
    if klines:
        parts += ["", "## Retrieved knowledge (provenance is shown)", *klines]
    parts += [
        "",
        "## Requirements",
        "- Preserve the working build, runtime behaviour, entrypoint/cmd, exposed ports and configuration.",
        "- Prefer an explicit, reproducible base image tag or digest (never `:latest`).",
        "- Run the final stage as a non-root user where feasible.",
        "- Use multi-stage builds where they genuinely reduce the final image size.",
        "- Reduce Hadolint issues and image size without breaking behaviour.",
        "- Keep changes focused on quality; do not introduce new services or dependencies.",
        "- Output only the improved Dockerfile, with no explanation and no Markdown fences.",
    ]
    return "\n".join(parts)
