"""Nano Banana Pro Amplifier Tool implementation."""

import asyncio
import base64
import logging
import mimetypes
import os
from pathlib import Path
from typing import Any

from amplifier_core import ModuleCoordinator, ToolResult

logger = logging.getLogger(__name__)

# Default model used when no override is provided.
_DEFAULT_MODEL = "gemini-3-pro-image-preview"

# Natural language aliases → canonical Gemini model name.
# All lookups are case-insensitive and strip surrounding whitespace.
_MODEL_ALIASES: dict[str, str] = {
    # nano-banana pro (full capability, includes image generation)
    "nano": _DEFAULT_MODEL,
    "nano pro": _DEFAULT_MODEL,
    "nano-pro": _DEFAULT_MODEL,
    "nanopro": _DEFAULT_MODEL,
    "pro": _DEFAULT_MODEL,
    # nano-banana 2 (flash, fast)
    "nano2": "gemini-3.1-flash-image-preview",
    "nano 2": "gemini-3.1-flash-image-preview",
    "nano-2": "gemini-3.1-flash-image-preview",
    "flash": "gemini-3.1-flash-image-preview",
    "2": "gemini-3.1-flash-image-preview",
}

# Error string markers that indicate a transient, retryable failure.
_RETRYABLE_MARKERS: frozenset[str] = frozenset(
    {"500", "503", "429", "INTERNAL", "UNAVAILABLE", "RESOURCE_EXHAUSTED", "DEADLINE_EXCEEDED"}
)


class _EmptyResponseError(Exception):
    """Raised when the model returns a successful response containing no usable content."""


def _is_retryable(exc: Exception) -> bool:
    """Return True if *exc* represents a transient error worth retrying."""
    if isinstance(exc, _EmptyResponseError):
        return True
    return any(marker in str(exc) for marker in _RETRYABLE_MARKERS)


def _validate_has_images(response: Any) -> None:
    """Raise _EmptyResponseError when *response* contains no inline image parts."""
    if not any(getattr(part, "inline_data", None) is not None for part in response.parts):
        raise _EmptyResponseError("Model returned a response with no image parts")


def _resolve_model(value: str | None) -> str | None:
    """Resolve a model name or natural language alias to a canonical Gemini model string.

    Returns the resolved canonical name, or the stripped value if it is not a known
    alias (so raw model strings like 'gemini-2.0-flash' pass through unchanged).
    Returns None when *value* is None, empty, or whitespace-only.
    """
    if not value:
        return None
    stripped = value.strip()
    if not stripped:
        return None
    return _MODEL_ALIASES.get(stripped.lower(), stripped)


class NanoBananaTool:
    """
    Nano Banana Pro VLM tool for Amplifier.

    Provides visual analysis, comparison, and generation capabilities using Google's Gemini VLM.

    Operations:
    - analyze: Analyze single image (components, fonts, colors, layout)
    - compare: Compare two images (match %, differences, issues)
    - generate: Create images from text prompt, optionally guided by a reference image
    """

    def __init__(self, config: dict[str, Any], coordinator: ModuleCoordinator):
        """Initialize tool with configuration and coordinator.

        Args:
            config: Tool configuration
                - api_key: Google API key (optional, uses GOOGLE_API_KEY env var if not set)
                - working_dir: Working directory for resolving relative paths
                - model: Default Gemini model (optional). Accepts a canonical model name or a
                  natural language alias ('nano', 'nano pro', 'pro' → gemini-3-pro-image-preview;
                  'nano2', 'nano 2', 'nano-2' → gemini-3.1-flash-image-preview). Falls back to
                  NANO_BANANA_MODEL env var, then gemini-3-pro-image-preview. Per-call model param
                  overrides this.
            coordinator: Module coordinator for event emission and capabilities
        """
        self.config = config
        self.coordinator = coordinator
        self.api_key = config.get("api_key") or os.getenv("GOOGLE_API_KEY")
        self.working_dir = config.get("working_dir")
        self.model = (
            _resolve_model(config.get("model"))
            or _resolve_model(os.getenv("NANO_BANANA_MODEL"))
            or _DEFAULT_MODEL
        )
        # Retry + fallback config
        self.max_retries = int(config.get("max_retries", 3))
        self.fallback_model = _resolve_model(config.get("model_fallback"))

    @property
    def name(self) -> str:
        return "nano-banana"

    @property
    def description(self) -> str:
        return (
            "Nano Banana VLM for visual analysis, comparison, and image generation. "
            "Operations: analyze (single image) | compare (two images) | "
            "generate (create images from text, optionally with reference images). "
            "Use for mockup analysis, screenshot comparison, component identification, "
            "typography analysis, iterative refinement, and image generation."
        )

    @property
    def input_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "operation": {
                    "type": "string",
                    "enum": ["analyze", "compare", "generate"],
                    "description": (
                        "Operation: analyze (single image), compare (two images), "
                        "or generate (create image)"
                    ),
                },
                "prompt": {
                    "type": "string",
                    "description": "Analysis, comparison, or generation prompt/question",
                },
                "image_path": {
                    "type": "string",
                    "description": (
                        "Image path (required for analyze operation). "
                        "WARNING: If your end goal is to PRODUCE an image (image-to-image, "
                        "image+text-to-image, variations, edits), use 'generate' with "
                        "'reference_image_path' instead. Chaining analyze → generate loses "
                        "visual fidelity through text bottleneck. Use 'analyze' ONLY for "
                        "purely descriptive tasks (understanding components, extracting text, "
                        "identifying layout)."
                    ),
                },
                "image1_path": {
                    "type": "string",
                    "description": (
                        "First image path (required for compare - usually original mockup)"
                    ),
                },
                "image2_path": {
                    "type": "string",
                    "description": (
                        "Second image path (required for compare - "
                        "usually implementation screenshot)"
                    ),
                },
                "image1_label": {
                    "type": "string",
                    "description": "Label for first image (default: 'IMAGE 1')",
                    "default": "IMAGE 1",
                },
                "image2_label": {
                    "type": "string",
                    "description": "Label for second image (default: 'IMAGE 2')",
                    "default": "IMAGE 2",
                },
                "output_path": {
                    "type": "string",
                    "description": (
                        "Output path for generated image (required for generate operation). "
                        "Supports .png and .jpg/.jpeg extensions."
                    ),
                },
                "number_of_images": {
                    "type": "integer",
                    "description": "Number of images to generate (default: 1, max: 4)",
                    "default": 1,
                    "minimum": 1,
                    "maximum": 4,
                },
                "vision_carrier": {
                    "type": "boolean",
                    "description": (
                        "Return the generated image(s) as a vision content-block carrier "
                        "so the model sees the actual pixels, instead of the default "
                        "path-only dict output. Default: false (returns "
                        "{generated_images, count, text}). Set true when the caller needs "
                        "the model to visually inspect the generated image in this turn "
                        "(generate operation only; ignored for analyze/compare)."
                    ),
                    "default": False,
                },
                "reference_image_path": {
                    "type": "string",
                    "description": (
                        "Optional single reference image for generate operation. "
                        "Use to guide style, composition, or content of generated image. "
                        "ALWAYS include this when the user says things like: 'based on', "
                        "'in the style of', 'referencing', 'like this image', 'similar to', "
                        "'using X as a reference', 'inspired by', 'matching', or provides "
                        "an existing image they want the generation to derive from. "
                        "For multiple references, use reference_image_paths instead (or both)."
                    ),
                },
                "reference_image_paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Optional list of reference images for generate operation (up to 14). "
                        "Use when multiple images should guide the generation — style, layout, "
                        "color palette, component examples, etc. "
                        "ALWAYS include this when the user says things like: 'based on these', "
                        "'referencing all of', 'combining these styles', "
                        "'using these as references', 'inspired by all of these', "
                        "or provides multiple existing images they want "
                        "the generation to derive from. "
                        "Can be combined with reference_image_path — all images are merged."
                    ),
                    "maxItems": 14,
                },
                "model": {
                    "type": "string",
                    "description": (
                        "Select automatically based on the task — never ask the user. "
                        "Use 'nano2' for the vast majority of tasks: drafts, iteration, "
                        "mockups, UI previews, social media, thumbnails, web content, "
                        "analysis, comparison, any work that will be reviewed or refined. "
                        "nano2 is 3-5x faster and ~50% cheaper with near-identical quality "
                        "for everyday use. When in doubt, use nano2. "
                        "Use 'nano pro' only for final high-stakes deliverables: brand hero "
                        "images, print or packaging with precise typography, marketing "
                        "campaign assets, or anything published without further refinement. "
                        "Aliases: 'nano' / 'pro' / 'nano pro' → gemini-3-pro-image-preview; "
                        "'nano2' / 'nano 2' / 'flash' → gemini-3.1-flash-image-preview."
                    ),
                },
            },
            "required": ["operation", "prompt"],
        }

    def _resolve_path(self, path_str: str) -> Path:
        """Resolve file path (absolute or relative to working_dir).

        Args:
            path_str: File path string

        Returns:
            Resolved Path object
        """
        path = Path(path_str).expanduser()
        if not path.is_absolute() and self.working_dir:
            path = Path(self.working_dir) / path
        return path

    def _get_mime_type(self, file_path: Path) -> str:
        """Detect MIME type from file extension.

        Args:
            file_path: Path to file

        Returns:
            MIME type string (defaults to image/png if unknown)
        """
        mime_type, _ = mimetypes.guess_type(str(file_path))
        # Default to PNG if unknown
        return mime_type or "image/png"

    async def _call_with_retry(
        self,
        client: Any,
        model: str,
        contents: list[Any],
        validate_fn: Any = None,
    ) -> tuple[Any, str]:
        """Call the Gemini API with automatic retry and model fallback.

        Retries on transient failures (500, 503, 429, empty response) using
        exponential backoff. After exhausting retries on the primary model,
        falls back to ``self.fallback_model`` if one is configured.

        Args:
            client: Gemini client instance.
            model: Primary model name to attempt first.
            contents: Contents list forwarded to ``generate_content``.
            validate_fn: Optional callable(response) raised as
                ``_EmptyResponseError`` when the response contains no usable
                content (e.g. no image parts for a generate call).

        Returns:
            ``(response, model_used)`` on success.

        Raises:
            Exception: The last exception once all retries and fallbacks fail.
        """
        models_to_try = [model]
        if self.fallback_model and self.fallback_model != model:
            models_to_try.append(self.fallback_model)

        last_exc: Exception | None = None

        for attempt_model in models_to_try:
            for attempt in range(self.max_retries):
                try:
                    response = await asyncio.to_thread(
                        client.models.generate_content,
                        model=attempt_model,
                        contents=contents,
                    )
                    if validate_fn is not None:
                        validate_fn(response)
                    return response, attempt_model

                except Exception as exc:
                    last_exc = exc
                    if not _is_retryable(exc):
                        raise

                    is_last_attempt = attempt == self.max_retries - 1
                    is_last_model = attempt_model == models_to_try[-1]

                    if is_last_attempt and is_last_model:
                        logger.warning(
                            "VLM request failed — all retries and fallbacks exhausted "
                            "(model=%s, attempt=%d/%d): %s",
                            attempt_model,
                            attempt + 1,
                            self.max_retries,
                            exc,
                        )
                    elif is_last_attempt:
                        logger.warning(
                            "VLM request exhausted retries on model=%s, trying fallback: %s",
                            attempt_model,
                            exc,
                        )
                    else:
                        delay = 2**attempt
                        logger.warning(
                            "VLM request failed (model=%s, attempt=%d/%d): %s — retrying in %ds",
                            attempt_model,
                            attempt + 1,
                            self.max_retries,
                            exc,
                            delay,
                        )
                        await asyncio.sleep(delay)

        assert last_exc is not None
        raise last_exc

    async def execute(self, input_data: dict[str, Any]) -> ToolResult:
        """Execute VLM operation.

        Args:
            input_data: Input parameters matching input_schema

        Returns:
            ToolResult with success status and output/error
        """
        from google import genai  # type: ignore[import-untyped]

        # Check API key
        if not self.api_key:
            error_msg = (
                "GOOGLE_API_KEY environment variable not set. "
                "Get your API key from: https://aistudio.google.com/apikey"
            )
            return ToolResult(success=False, output=error_msg, error={"message": error_msg})

        client = genai.Client(api_key=self.api_key)

        operation = input_data.get("operation")
        prompt = input_data.get("prompt", "")
        model = _resolve_model(input_data.get("model")) or self.model

        try:
            if operation == "analyze":
                image_path_str = input_data.get("image_path")
                if not image_path_str:
                    error_msg = "image_path required for analyze operation"
                    return ToolResult(success=False, output=error_msg, error={"message": error_msg})

                # Resolve path and read image
                image_path = self._resolve_path(image_path_str)

                # Emit event before analysis
                await self.coordinator.hooks.emit(
                    "tool.vlm.analyze",
                    {
                        "image_path": str(image_path),
                        "model": model,
                        "prompt_length": len(prompt),
                    },
                )

                with open(image_path, "rb") as f:
                    image_data = f.read()

                mime_type = self._get_mime_type(image_path)

                # VLM analysis (with retry + fallback)
                response, used_model = await self._call_with_retry(
                    client,
                    model,
                    [
                        prompt,
                        {"inline_data": {"mime_type": mime_type, "data": image_data}},
                    ],
                )

                logger.info("VLM analysis completed for %s (model=%s)", image_path, used_model)
                return ToolResult(success=True, output={"analysis": response.text})

            elif operation == "compare":
                image1_path_str = input_data.get("image1_path")
                image2_path_str = input_data.get("image2_path")

                if not image1_path_str or not image2_path_str:
                    error_msg = "image1_path and image2_path required for compare operation"
                    return ToolResult(success=False, output=error_msg, error={"message": error_msg})

                # Resolve paths
                image1_path = self._resolve_path(image1_path_str)
                image2_path = self._resolve_path(image2_path_str)

                # Emit event before comparison
                await self.coordinator.hooks.emit(
                    "tool.vlm.compare",
                    {
                        "image1_path": str(image1_path),
                        "image2_path": str(image2_path),
                        "model": model,
                        "prompt_length": len(prompt),
                    },
                )

                # Read images
                with open(image1_path, "rb") as f:
                    image1_data = f.read()

                with open(image2_path, "rb") as f:
                    image2_data = f.read()

                # Get MIME types
                mime_type1 = self._get_mime_type(image1_path)
                mime_type2 = self._get_mime_type(image2_path)

                # Labels
                label1 = input_data.get("image1_label", "IMAGE 1")
                label2 = input_data.get("image2_label", "IMAGE 2")

                # VLM comparison (with retry + fallback)
                response, used_model = await self._call_with_retry(
                    client,
                    model,
                    [
                        prompt,
                        {"inline_data": {"mime_type": mime_type1, "data": image1_data}},
                        f"^ {label1}",
                        {"inline_data": {"mime_type": mime_type2, "data": image2_data}},
                        f"^ {label2}",
                    ],
                )

                logger.info(
                    "VLM comparison completed for %s vs %s (model=%s)",
                    image1_path,
                    image2_path,
                    used_model,
                )
                return ToolResult(success=True, output={"comparison": response.text})

            elif operation == "generate":
                output_path_str = input_data.get("output_path")
                if not output_path_str:
                    error_msg = "output_path required for generate operation"
                    return ToolResult(success=False, output=error_msg, error={"message": error_msg})

                # Resolve output path
                output_path = self._resolve_path(output_path_str)

                # Get number of images to generate
                number_of_images = input_data.get("number_of_images", 1)
                if number_of_images < 1 or number_of_images > 4:
                    error_msg = "number_of_images must be between 1 and 4"
                    return ToolResult(success=False, output=error_msg, error={"message": error_msg})

                # Collect all reference image paths (single + array, merged)
                ref_paths: list[str] = []
                if single_ref := input_data.get("reference_image_path"):
                    ref_paths.append(single_ref)
                ref_paths.extend(input_data.get("reference_image_paths") or [])

                # Read all reference images
                ref_images: list[tuple[bytes, str]] = []
                for ref_path_str in ref_paths:
                    ref_path = self._resolve_path(ref_path_str)
                    with open(ref_path, "rb") as f:
                        ref_images.append((f.read(), self._get_mime_type(ref_path)))

                # Emit event before generation
                event_data: dict[str, Any] = {
                    "output_path": str(output_path),
                    "model": model,
                    "prompt_length": len(prompt),
                    "number_of_images": number_of_images,
                    "reference_image_count": len(ref_images),
                }
                if ref_paths:
                    event_data["reference_image_paths"] = ref_paths

                await self.coordinator.hooks.emit("tool.vlm.generate", event_data)

                # Build contents array for generation
                contents: list[Any] = [prompt]
                for ref_data, ref_mime in ref_images:
                    contents.append({"inline_data": {"mime_type": ref_mime, "data": ref_data}})

                # Generate image(s) using Gemini (with retry + fallback).
                # _validate_has_images treats an empty-parts response as retryable
                # so the retry loop will re-attempt rather than returning immediately.
                response, used_model = await self._call_with_retry(
                    client,
                    model,
                    contents,
                    validate_fn=_validate_has_images,
                )

                # Process generated images
                generated_paths = []
                # Parallel lists (index-aligned with generated_paths) capturing the raw
                # bytes as base64 + real MIME type, for the opt-in vision carrier below.
                # Populated unconditionally (cheap) so disk-write flow is never disturbed.
                generated_images_b64: list[str] = []
                generated_mime_types: list[str] = []
                image_count = 0

                for part in response.parts:
                    if part.inline_data is not None:
                        # Get the image data
                        image_data = part.inline_data.data

                        # Determine output path for this image
                        if number_of_images == 1:
                            current_output = output_path
                        else:
                            # For multiple images, add suffix: image_1.png, image_2.png, etc.
                            stem = output_path.stem
                            suffix = output_path.suffix
                            current_output = (
                                output_path.parent / f"{stem}_{image_count + 1}{suffix}"
                            )

                        # Ensure parent directory exists
                        current_output.parent.mkdir(parents=True, exist_ok=True)

                        # Save the image
                        with open(current_output, "wb") as f:
                            f.write(image_data)

                        generated_paths.append(str(current_output))
                        generated_images_b64.append(base64.b64encode(image_data).decode("ascii"))
                        generated_mime_types.append(
                            getattr(part.inline_data, "mime_type", None)
                            or self._get_mime_type(current_output)
                        )
                        image_count += 1

                        # Stop if we've generated enough images
                        if image_count >= number_of_images:
                            break

                if not generated_paths:
                    error_msg = "No images were generated by the model"
                    logger.error(error_msg)
                    return ToolResult(success=False, output=error_msg, error={"message": error_msg})

                logger.info("Generated %d image(s) (model=%s)", len(generated_paths), used_model)

                result_output = {
                    "generated_images": generated_paths,
                    "count": len(generated_paths),
                }

                # Include any text response from the model
                for part in response.parts:
                    if part.text is not None:
                        result_output["text"] = part.text
                        break

                # Opt-in vision content-block carrier: lets the calling model SEE the
                # generated image(s) as vision, instead of only the path-only dict above.
                # Default (vision_carrier=false) leaves result_output byte-identical to
                # the pre-existing behavior.
                if bool(input_data.get("vision_carrier", False)):
                    carrier_text = (
                        f"Generated {len(generated_paths)} image(s), saved to: "
                        f"{', '.join(generated_paths)}"
                    )
                    carrier_output: list[dict[str, Any]] = [{"type": "text", "text": carrier_text}]
                    for b64_data, mime_type in zip(
                        generated_images_b64, generated_mime_types, strict=True
                    ):
                        carrier_output.append(
                            {
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": mime_type,
                                    "data": b64_data,
                                },
                            }
                        )
                    return ToolResult(success=True, output=carrier_output)

                return ToolResult(success=True, output=result_output)

            else:
                error_msg = (
                    f"Unknown operation: {operation}. Use 'analyze', 'compare', or 'generate'"
                )
                return ToolResult(success=False, output=error_msg, error={"message": error_msg})

        except FileNotFoundError as e:
            error_msg = f"Image file not found: {e}"
            logger.error(error_msg)
            await self.coordinator.hooks.emit(
                "tool.vlm.error", {"error": error_msg, "operation": operation}
            )
            return ToolResult(success=False, output=error_msg, error={"message": error_msg})

        except Exception as e:
            error_msg = f"VLM request failed: {e}"
            logger.error(error_msg)
            await self.coordinator.hooks.emit(
                "tool.vlm.error", {"error": error_msg, "operation": operation}
            )
            return ToolResult(success=False, output=error_msg, error={"message": error_msg})
