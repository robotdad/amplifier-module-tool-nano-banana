"""Unit tests for the opt-in vision content-block carrier on generate().

These tests mock the google.genai client entirely — no network calls, no
GOOGLE_API_KEY required for real, no live Gemini/Anthropic API traffic.
"""

import base64
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from amplifier_module_tool_nano_banana import NanoBananaTool


def _create_mock_coordinator() -> Any:
    """Create a mock coordinator for testing (mirrors tests/test_tool.py)."""
    coordinator = MagicMock()
    coordinator.hooks = MagicMock()
    coordinator.hooks.emit = AsyncMock()
    return coordinator


class _FakeInlineData:
    """Stand-in for google.genai's inline_data part attribute."""

    def __init__(self, data: bytes, mime_type: str) -> None:
        self.data = data
        self.mime_type = mime_type


class _FakePart:
    """Stand-in for a single google.genai response part (image or text)."""

    def __init__(self, inline_data: _FakeInlineData | None = None, text: str | None = None) -> None:
        self.inline_data = inline_data
        self.text = text


class _FakeResponse:
    """Stand-in for the google.genai generate_content() response."""

    def __init__(self, parts: list[_FakePart]) -> None:
        self.parts = parts


def _make_fake_client(response: _FakeResponse) -> MagicMock:
    """Build a fake `google.genai.Client` whose generate_content() returns *response*."""
    fake_client = MagicMock()
    fake_client.models.generate_content = MagicMock(return_value=response)
    return fake_client


@pytest.mark.asyncio
async def test_generate_vision_carrier_true_returns_content_blocks(
    tmp_path: Any, monkeypatch: Any
) -> None:
    """vision_carrier=true returns a list of content blocks with the raw base64 image,
    and the leading text block does NOT leak the model's own descriptive text."""
    monkeypatch.setenv("GOOGLE_API_KEY", "fake-key-for-test")

    image_bytes = b"\x89PNG\r\n\x1a\nFAKE-IMAGE-BYTES"
    mime_type = "image/png"
    model_descriptive_text = "This shows a happy cartoon banana on a white background"
    response = _FakeResponse(
        parts=[
            _FakePart(inline_data=_FakeInlineData(image_bytes, mime_type)),
            _FakePart(text=model_descriptive_text),
        ]
    )
    fake_client = _make_fake_client(response)

    tool = NanoBananaTool({"working_dir": str(tmp_path)}, _create_mock_coordinator())

    with patch("google.genai.Client", return_value=fake_client):
        result = await tool.execute(
            {
                "operation": "generate",
                "output_path": "generated.png",
                "prompt": "a test image",
                "number_of_images": 1,
                "vision_carrier": True,
            }
        )

    assert result.success
    assert isinstance(result.output, list)
    assert len(result.output) == 2  # one neutral text block + one image block

    text_block, image_block = result.output
    assert text_block["type"] == "text"
    assert "1 image" in text_block["text"]
    assert "generated.png" in text_block["text"]
    # The neutral text twin must NOT leak the model's own descriptive text
    assert model_descriptive_text not in text_block["text"]

    assert image_block == {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": mime_type,
            "data": base64.b64encode(image_bytes).decode("ascii"),
        },
    }

    # The image must still have been written to disk (carrier is additive, not a replacement)
    saved_path = tmp_path / "generated.png"
    assert saved_path.exists()
    assert saved_path.read_bytes() == image_bytes


@pytest.mark.asyncio
async def test_generate_vision_carrier_false_returns_legacy_dict(
    tmp_path: Any, monkeypatch: Any
) -> None:
    """vision_carrier omitted (default false) returns the pre-existing dict shape,
    byte-identical to today, including the model's descriptive text."""
    monkeypatch.setenv("GOOGLE_API_KEY", "fake-key-for-test")

    image_bytes = b"\x89PNG\r\n\x1a\nFAKE-IMAGE-BYTES"
    model_descriptive_text = "This shows a happy cartoon banana on a white background"
    response = _FakeResponse(
        parts=[
            _FakePart(inline_data=_FakeInlineData(image_bytes, "image/png")),
            _FakePart(text=model_descriptive_text),
        ]
    )
    fake_client = _make_fake_client(response)

    tool = NanoBananaTool({"working_dir": str(tmp_path)}, _create_mock_coordinator())

    with patch("google.genai.Client", return_value=fake_client):
        result = await tool.execute(
            {
                "operation": "generate",
                "output_path": "generated.png",
                "prompt": "a test image",
                "number_of_images": 1,
            }
        )

    assert result.success
    assert isinstance(result.output, dict)
    assert result.output == {
        "generated_images": [str(tmp_path / "generated.png")],
        "count": 1,
        "text": model_descriptive_text,
    }


@pytest.mark.asyncio
async def test_generate_vision_carrier_explicit_false_matches_default(
    tmp_path: Any, monkeypatch: Any
) -> None:
    """vision_carrier explicitly set to false behaves identically to omitting it."""
    monkeypatch.setenv("GOOGLE_API_KEY", "fake-key-for-test")

    image_bytes = b"\x89PNG\r\n\x1a\nFAKE-IMAGE-BYTES"
    response = _FakeResponse(
        parts=[_FakePart(inline_data=_FakeInlineData(image_bytes, "image/png"))]
    )
    fake_client = _make_fake_client(response)

    tool = NanoBananaTool({"working_dir": str(tmp_path)}, _create_mock_coordinator())

    with patch("google.genai.Client", return_value=fake_client):
        result = await tool.execute(
            {
                "operation": "generate",
                "output_path": "generated.png",
                "prompt": "a test image",
                "number_of_images": 1,
                "vision_carrier": False,
            }
        )

    assert result.success
    assert isinstance(result.output, dict)
    assert result.output == {
        "generated_images": [str(tmp_path / "generated.png")],
        "count": 1,
    }


@pytest.mark.asyncio
async def test_generate_vision_carrier_multi_image(tmp_path: Any, monkeypatch: Any) -> None:
    """vision_carrier=true with number_of_images=2 emits one image block per image,
    index-aligned with the saved paths."""
    monkeypatch.setenv("GOOGLE_API_KEY", "fake-key-for-test")

    image_bytes_1 = b"FAKE-IMAGE-ONE"
    image_bytes_2 = b"FAKE-IMAGE-TWO"
    response = _FakeResponse(
        parts=[
            _FakePart(inline_data=_FakeInlineData(image_bytes_1, "image/png")),
            _FakePart(inline_data=_FakeInlineData(image_bytes_2, "image/jpeg")),
        ]
    )
    fake_client = _make_fake_client(response)

    tool = NanoBananaTool({"working_dir": str(tmp_path)}, _create_mock_coordinator())

    with patch("google.genai.Client", return_value=fake_client):
        result = await tool.execute(
            {
                "operation": "generate",
                "output_path": "generated.png",
                "prompt": "two test images",
                "number_of_images": 2,
                "vision_carrier": True,
            }
        )

    assert result.success
    assert isinstance(result.output, list)
    assert len(result.output) == 3  # 1 text block + 2 image blocks

    text_block, image_block_1, image_block_2 = result.output
    assert text_block["type"] == "text"
    assert "2 image" in text_block["text"]

    assert image_block_1 == {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/png",
            "data": base64.b64encode(image_bytes_1).decode("ascii"),
        },
    }
    assert image_block_2 == {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/jpeg",
            "data": base64.b64encode(image_bytes_2).decode("ascii"),
        },
    }
