"""Integration tests: does the model parameter description route the LLM correctly?

These tests call the Gemini API and verify that when an LLM is shown the tool's
input_schema (specifically the `model` parameter description), it picks the right
model tier for different task types — without any user explicitly mentioning the model.

Run with:  pytest tests/test_schema_routing.py -v -m integration
Requires:  GOOGLE_API_KEY environment variable
"""

import os
import textwrap
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from amplifier_module_tool_nano_banana import NanoBananaTool

# ─── helpers ─────────────────────────────────────────────────────────────────

PRO   = "gemini-3-pro-image-preview"
FLASH = "gemini-3.1-flash-image-preview"

# Aliases the model might return for each tier
PRO_SIGNALS   = {"nano pro", "nano", "pro", "nanopro", "nano-pro", PRO.lower()}
FLASH_SIGNALS = {"nano2", "nano 2", "nano-2", "2", "flash", FLASH.lower()}


def _make_tool() -> NanoBananaTool:
    coordinator = MagicMock()
    coordinator.hooks = MagicMock()
    coordinator.hooks.emit = AsyncMock()
    return NanoBananaTool({}, coordinator)


def _get_model_description() -> str:
    """Extract the model parameter description from the live schema."""
    tool = _make_tool()
    return tool.input_schema["properties"]["model"]["description"]


def _ask_llm_to_pick_model(task_description: str) -> str:
    """Ask Gemini which model to use for a given task, based solely on the schema description.

    Returns the raw model choice string from the LLM (lowercased, stripped).
    """
    from google import genai  # type: ignore[import-untyped]

    api_key = os.getenv("GOOGLE_API_KEY")
    assert api_key, "GOOGLE_API_KEY must be set to run integration tests"

    model_description = _get_model_description()

    # Simulate exactly what the LLM does when it sees the tool schema:
    # it reads the `model` parameter description and decides what value to pass.
    prompt = textwrap.dedent(f"""
        You are deciding what parameters to pass to a tool call.
        The tool has a `model` parameter with this description:

        ---
        {model_description}
        ---

        The user's task is:
        "{task_description}"

        Based ONLY on the parameter description above, what value should you pass
        for the `model` parameter for this task?
        Reply with ONLY the parameter value, nothing else. No explanation.
    """).strip()

    client = genai.Client(api_key=api_key)
    # Use flash for the meta-test (cheap, fast, just choosing a string)
    response = client.models.generate_content(
        model="gemini-2.0-flash",
        contents=[prompt],
    )
    return response.text.strip().lower().strip("'\"` ")


# ─── test cases ──────────────────────────────────────────────────────────────

@pytest.mark.integration
class TestSchemaRouting:
    """Verify the schema description routes the LLM to the right model tier."""

    # Tasks that should route to nano2 (fast/everyday)
    NANO2_TASKS = [
        "generate a quick draft of a logo for my startup",
        "compare this mockup screenshot to the implementation",
        "analyze this UI component to identify fonts and colors",
        "quickly generate a few thumbnail variations for social media",
        "create a rough draft of a hero banner so the team can review it",
        "iterate on this design — generate 4 variants",
        "generate a web banner for the homepage",
        "analyze this screenshot for accessibility issues",
    ]

    # Tasks that should route to pro
    PRO_TASKS = [
        "create the final hero image for our brand campaign launch — no further revisions",
        "generate the definitive print-ready packaging artwork with precise typography",
        "produce the final marketing campaign asset for billboard advertising",
        "create a polished brand logo for production use — this goes live tomorrow",
    ]

    @pytest.mark.parametrize("task", NANO2_TASKS)
    def test_everyday_tasks_route_to_nano2(self, task: str) -> None:
        """Everyday tasks should use nano2 (fast/cheap) per the schema description."""
        choice = _ask_llm_to_pick_model(task)
        assert any(sig in choice for sig in FLASH_SIGNALS), (
            f"Expected nano2 for task: {task!r}\n"
            f"LLM chose: {choice!r}\n"
            f"Expected one of: {FLASH_SIGNALS}"
        )

    @pytest.mark.parametrize("task", PRO_TASKS)
    def test_final_hero_tasks_route_to_pro(self, task: str) -> None:
        """Final high-stakes deliverables should use nano pro per the schema description."""
        choice = _ask_llm_to_pick_model(task)
        assert any(sig in choice for sig in PRO_SIGNALS), (
            f"Expected pro for task: {task!r}\n"
            f"LLM chose: {choice!r}\n"
            f"Expected one of: {PRO_SIGNALS}"
        )

    def test_schema_description_contains_key_signals(self) -> None:
        """Smoke test: the model description has the keywords we rely on for routing."""
        desc = _get_model_description()
        desc_lower = desc.lower()

        # nano2 routing signals
        assert "nano2" in desc_lower
        assert "draft" in desc_lower or "everyday" in desc_lower

        # pro routing signals
        assert "pro" in desc_lower
        assert "final" in desc_lower or "hero" in desc_lower

        # The key instruction
        assert "never ask the user" in desc_lower or "do not ask" in desc_lower or "automatically" in desc_lower
