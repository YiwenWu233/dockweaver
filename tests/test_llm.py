import json
from pathlib import Path

from dockweaver.llm import LLMConfig, LLMClient


def test_env_config(monkeypatch):
    monkeypatch.setenv("DOCKWEAVER_LLM_API_KEY", "test-key")
    monkeypatch.setenv("DOCKWEAVER_LLM_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("DOCKWEAVER_LLM_MODEL", "test-model")
    cfg = LLMConfig.from_env()
    assert cfg.base_url == "https://example.invalid/v1"
    assert cfg.model == "test-model"
    assert cfg.api_key == "test-key"


def test_missing_key(monkeypatch):
    monkeypatch.delenv("DOCKWEAVER_LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    try:
        LLMConfig.from_env()
    except RuntimeError as exc:
        assert "DOCKWEAVER_LLM_API_KEY" in str(exc)
    else:
        raise AssertionError("expected RuntimeError")


def test_log_never_contains_api_key(tmp_path: Path):
    cfg = LLMConfig(base_url="https://example.invalid/v1", api_key="super-secret", model="m")
    log = tmp_path / "llm.jsonl"
    client = LLMClient(cfg, log_path=log)
    client._log({"tag": "x", "messages": [{"role": "user", "content": "hi"}]})
    assert "super-secret" not in log.read_text()
    assert json.loads(log.read_text().strip())["tag"] == "x"
