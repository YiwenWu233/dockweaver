"""Small, deterministic parsers for LLM output."""
from __future__ import annotations

import json
import re
from typing import Any

_FENCE = re.compile(r"```(?:[a-zA-Z0-9_+-]+)?\s*\n(.*?)\n```", re.DOTALL)
_DOCKERFILE_FENCE = re.compile(
    r"```(?:dockerfile|Dockerfile)?\s*\n(.*?)\n```", re.DOTALL
)


def extract_json(text: str, *, expect_array: bool = False) -> Any:
    """Extract the first JSON object/array from a possibly fenced LLM reply."""
    candidates = [m.group(1) for m in _FENCE.finditer(text or "")]
    candidates.append(text or "")
    for candidate in candidates:
        candidate = candidate.strip()
        try:
            if expect_array:
                m = re.search(r"\[.*\]", candidate, re.DOTALL)
            else:
                m = re.search(r"\{.*\}", candidate, re.DOTALL)
            if m:
                value = json.loads(m.group())
                if isinstance(value, list if expect_array else dict):
                    return value
        except json.JSONDecodeError:
            continue
    return [] if expect_array else {}


def extract_dockerfile(text: str) -> str:
    """Extract a Dockerfile from an LLM reply, preferring fenced blocks."""
    for match in _DOCKERFILE_FENCE.finditer(text or ""):
        block = match.group(1).strip()
        if re.search(r"^\s*FROM\s+", block, re.MULTILINE):
            return block
    # Some models return a bare Dockerfile without fences.
    raw = (text or "").strip()
    m = re.search(r"^\s*FROM\s+.*$", raw, re.MULTILINE | re.DOTALL)
    if m:
        return m.group(0).strip()
    return raw
