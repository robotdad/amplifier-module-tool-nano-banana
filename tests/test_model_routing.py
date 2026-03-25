"""Unit tests for model alias resolution logic in NanoBananaTool.

These tests are pure Python — no API calls, no network.
They verify _resolve_model() and that execute() uses the correct model precedence.
"""

import pytest

from amplifier_module_tool_nano_banana.tool import (
    _DEFAULT_MODEL,
    _MODEL_ALIASES,
    _resolve_model,
)

# ─── canonical names used throughout ────────────────────────────────────────
PRO   = "gemini-3-pro-image-preview"
FLASH = "gemini-3.1-flash-image-preview"


# ──────────────────────────────────────────────────────────────────────────────
# _resolve_model() — alias mapping
# ──────────────────────────────────────────────────────────────────────────────

class TestResolveModel:
    """Comprehensive tests for _resolve_model()."""

    # -- None / empty ---------------------------------------------------------

    def test_none_returns_none(self) -> None:
        assert _resolve_model(None) is None

    def test_empty_string_returns_none(self) -> None:
        assert _resolve_model("") is None

    def test_whitespace_only_returns_none(self) -> None:
        assert _resolve_model("   ") is None

    # -- pro aliases ----------------------------------------------------------

    @pytest.mark.parametrize("alias", ["nano", "nano pro", "nano-pro", "nanopro", "pro"])
    def test_pro_aliases(self, alias: str) -> None:
        assert _resolve_model(alias) == PRO, f"alias {alias!r} should map to pro"

    def test_pro_aliases_case_insensitive(self) -> None:
        assert _resolve_model("PRO") == PRO
        assert _resolve_model("Nano Pro") == PRO
        assert _resolve_model("NANO-PRO") == PRO
        assert _resolve_model("NanoPro") == PRO

    def test_pro_aliases_strip_whitespace(self) -> None:
        assert _resolve_model("  pro  ") == PRO
        assert _resolve_model("\tnano pro\t") == PRO

    # -- nano2 / flash aliases ------------------------------------------------

    @pytest.mark.parametrize("alias", ["nano2", "nano 2", "nano-2", "2"])
    def test_flash_aliases(self, alias: str) -> None:
        assert _resolve_model(alias) == FLASH, f"alias {alias!r} should map to flash"

    def test_flash_aliases_case_insensitive(self) -> None:
        assert _resolve_model("NANO2") == FLASH
        assert _resolve_model("Nano 2") == FLASH
        assert _resolve_model("NANO-2") == FLASH

    def test_flash_aliases_strip_whitespace(self) -> None:
        assert _resolve_model("  nano2  ") == FLASH
        assert _resolve_model("  nano 2  ") == FLASH

    # -- raw model string pass-through ----------------------------------------

    def test_raw_pro_model_passes_through(self) -> None:
        assert _resolve_model(PRO) == PRO

    def test_raw_flash_model_passes_through(self) -> None:
        assert _resolve_model(FLASH) == FLASH

    def test_unknown_string_passes_through(self) -> None:
        result = _resolve_model("gemini-2.0-flash-exp")
        assert result == "gemini-2.0-flash-exp"

    def test_completely_unknown_passes_through(self) -> None:
        result = _resolve_model("my-custom-model-v3")
        assert result == "my-custom-model-v3"

    # -- default model sanity -------------------------------------------------

    def test_default_model_is_pro(self) -> None:
        """The configured default should be the pro model."""
        assert _DEFAULT_MODEL == PRO

    def test_alias_table_completeness(self) -> None:
        """Every alias in _MODEL_ALIASES maps to one of the two known canonicals."""
        for alias, canonical in _MODEL_ALIASES.items():
            assert canonical in (PRO, FLASH), (
                f"Alias {alias!r} maps to unexpected model {canonical!r}"
            )


# ──────────────────────────────────────────────────────────────────────────────
# NanoBananaTool.__init__ — model precedence
# ──────────────────────────────────────────────────────────────────────────────

class TestToolModelPrecedence:
    """Test that NanoBananaTool resolves its instance model correctly."""

    def _make_tool(self, config: dict, env: dict | None = None, monkeypatch=None):
        from typing import Any
        from unittest.mock import AsyncMock, MagicMock
        from amplifier_module_tool_nano_banana import NanoBananaTool

        coordinator = MagicMock()
        coordinator.hooks = MagicMock()
        coordinator.hooks.emit = AsyncMock()

        if env is not None and monkeypatch is not None:
            for k, v in env.items():
                monkeypatch.setenv(k, v)

        return NanoBananaTool(config, coordinator)

    def test_default_model_when_nothing_set(self, monkeypatch) -> None:
        monkeypatch.delenv("NANO_BANANA_MODEL", raising=False)
        tool = self._make_tool({}, monkeypatch=monkeypatch)
        assert tool.model == PRO

    def test_config_model_alias_resolved(self, monkeypatch) -> None:
        monkeypatch.delenv("NANO_BANANA_MODEL", raising=False)
        tool = self._make_tool({"model": "nano2"}, monkeypatch=monkeypatch)
        assert tool.model == FLASH

    def test_env_var_model_alias_resolved(self, monkeypatch) -> None:
        monkeypatch.delenv("NANO_BANANA_MODEL", raising=False)
        monkeypatch.setenv("NANO_BANANA_MODEL", "nano2")
        tool = self._make_tool({}, monkeypatch=monkeypatch)
        assert tool.model == FLASH

    def test_config_takes_precedence_over_env_var(self, monkeypatch) -> None:
        monkeypatch.setenv("NANO_BANANA_MODEL", "nano2")
        tool = self._make_tool({"model": "pro"}, monkeypatch=monkeypatch)
        assert tool.model == PRO  # config wins

    def test_config_raw_model_passes_through(self, monkeypatch) -> None:
        monkeypatch.delenv("NANO_BANANA_MODEL", raising=False)
        tool = self._make_tool({"model": "gemini-2.0-flash-exp"}, monkeypatch=monkeypatch)
        assert tool.model == "gemini-2.0-flash-exp"
