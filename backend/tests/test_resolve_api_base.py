# 校验 LLM / Embed 在未填 Base URL 时的默认解析逻辑（与连接模式）。
import pytest


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    yield
    from app.config import get_settings

    get_settings.cache_clear()


def test_deepseek_llm_resolve_empty_base_official(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("LLM_CONNECTION_MODE", "official_api")
    monkeypatch.setenv("LLM_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_BASE_URL", "")
    from app.config import reload_settings, resolve_llm_api_base
    from app.provider_table import official_default_llm_base

    s = reload_settings()
    assert resolve_llm_api_base(s) == official_default_llm_base("deepseek")


def test_openai_llm_resolve_uses_sdk_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_CONNECTION_MODE", "official_api")
    monkeypatch.setenv("LLM_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_BASE_URL", "")
    from app.config import reload_settings, resolve_llm_api_base

    s = reload_settings()
    assert resolve_llm_api_base(s) is None


def test_custom_gateway_uses_explicit_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("LLM_CONNECTION_MODE", "custom_gateway")
    monkeypatch.setenv("LLM_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_BASE_URL", "https://gateway.example/v1")
    from app.config import reload_settings, resolve_llm_api_base

    s = reload_settings()
    assert resolve_llm_api_base(s) == "https://gateway.example/v1"


def test_ollama_llm_no_default_until_explicit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_CONNECTION_MODE", "official_api")
    monkeypatch.setenv("LLM_BASE_URL", "")
    monkeypatch.setenv("LLM_API_KEY", "")
    from app.config import reload_settings, resolve_llm_api_base

    s = reload_settings()
    assert resolve_llm_api_base(s) is None


def test_explicit_base_wins_official(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("LLM_CONNECTION_MODE", "official_api")
    monkeypatch.setenv("LLM_API_KEY", "sk-test")
    monkeypatch.setenv("LLM_BASE_URL", "http://gateway.local/v1")
    from app.config import reload_settings, resolve_llm_api_base

    s = reload_settings()
    assert resolve_llm_api_base(s) == "http://gateway.local/v1"
