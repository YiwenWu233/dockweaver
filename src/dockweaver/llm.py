"""OpenAI-compatible LLM client with full, secret-free request logging."""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from openai import OpenAI

_UNSET = object()


@dataclass
class LLMConfig:
    base_url: str
    api_key: str
    model: str
    temperature: float = 0.2
    max_tokens: int = 4096
    timeout: float = 180.0
    max_retries: int = 3
    seed: int | None = None
    reasoning_effort: str | None = "low"

    @classmethod
    def from_env(cls) -> "LLMConfig":
        key = os.environ.get("DOCKWEAVER_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
        if not key:
            raise RuntimeError(
                "No LLM API key: set DOCKWEAVER_LLM_API_KEY (and DOCKWEAVER_LLM_BASE_URL, "
                "DOCKWEAVER_LLM_MODEL) in the server environment or a local .env file."
            )
        return cls(
            base_url=os.environ.get("DOCKWEAVER_LLM_BASE_URL")
            or os.environ.get("OPENAI_BASE_URL")
            or "https://api.deepseek.com",
            api_key=key,
            model=os.environ.get("DOCKWEAVER_LLM_MODEL", "deepseek-chat"),
            temperature=float(os.environ.get("DOCKWEAVER_LLM_TEMPERATURE", "0.2")),
            max_tokens=int(os.environ.get("DOCKWEAVER_LLM_MAX_TOKENS", "4096")),
            timeout=float(os.environ.get("DOCKWEAVER_LLM_TIMEOUT", "180")),
            max_retries=int(os.environ.get("DOCKWEAVER_LLM_RETRIES", "3")),
            seed=int(os.environ["DOCKWEAVER_LLM_SEED"])
            if os.environ.get("DOCKWEAVER_LLM_SEED")
            else None,
            reasoning_effort=os.environ.get("DOCKWEAVER_LLM_REASONING_EFFORT", "low") or None,
        )


class LLMClient:
    def __init__(self, config: LLMConfig, log_path: str | Path | None = None):
        self.config = config
        self.log_path = Path(log_path) if log_path else None
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.client = OpenAI(
            api_key=config.api_key,
            base_url=config.base_url,
            timeout=config.timeout,
            max_retries=config.max_retries,
        )
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.calls = 0

    def chat(
        self,
        messages: Iterable[dict[str, Any]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: dict[str, Any] | None = None,
        extra_body: dict[str, Any] | None = None,
        tag: str = "",
        reasoning_effort: str | None | object = _UNSET,
    ) -> str:
        messages = list(messages)
        kwargs: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature if temperature is None else temperature,
            "max_tokens": self.config.max_tokens if max_tokens is None else max_tokens,
        }
        if self.config.seed is not None:
            kwargs["seed"] = self.config.seed
        effort = self.config.reasoning_effort if reasoning_effort is _UNSET else reasoning_effort
        if effort:
            kwargs["reasoning_effort"] = effort
        if response_format:
            kwargs["response_format"] = response_format
        if extra_body:
            kwargs["extra_body"] = extra_body

        t0 = time.time()
        error = ""
        content = ""
        usage: dict[str, Any] = {}
        try:
            response = self.client.chat.completions.create(**kwargs)
            content = response.choices[0].message.content or ""
            usage = response.usage.model_dump() if response.usage else {}
            self.prompt_tokens += int(usage.get("prompt_tokens", 0) or 0)
            self.completion_tokens += int(usage.get("completion_tokens", 0) or 0)
            self.calls += 1
            return content
        except Exception as exc:  # noqa: BLE001
            error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            self._log(
                {
                    "ts": time.time(),
                    "tag": tag,
                    "model": self.config.model,
                    "temperature": kwargs["temperature"],
                    "max_tokens": kwargs["max_tokens"],
                    "reasoning_effort": kwargs.get("reasoning_effort"),
                    "messages": messages,
                    "response": content,
                    "usage": usage,
                    "latency_s": round(time.time() - t0, 3),
                    "error": error,
                }
            )

    def _log(self, record: dict[str, Any]) -> None:
        if not self.log_path:
            return
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def summary(self) -> dict[str, Any]:
        return {
            "model": self.config.model,
            "calls": self.calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
        }
