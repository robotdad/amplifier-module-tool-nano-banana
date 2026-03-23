# Nano Banana — Visual AI

You have access to `tool-nano-banana` for visual AI tasks powered by Google Gemini VLM.

## Operations

- **analyze** — Deep image analysis: UI structure, component identification, typography, color palette, code generation from mockups
- **compare** — Side-by-side visual diff: design-vs-implementation fidelity checks, before/after change detection
- **generate** — Text-to-image: create mockups, wireframes, or reference visuals from descriptions (with optional reference image)

## When to Use What

Use `tool-nano-banana` directly for quick, single-operation tasks (e.g., "analyze this screenshot").

For multi-step mockup-to-code workflows, delegate to `nano-banana:nano-banana-expert`.

## Analyze vs Generate: Preserving Visual Fidelity

**CRITICAL: Text-based intermediate representations lose visual fidelity.**

| Intent | Wrong Approach | Right Approach |
|--------|----------------|----------------|
| Create image based on another image | `analyze` → text description → `generate` | `generate` with `reference_image_path` |
| Modify/edit an existing image | `analyze` → describe changes → `generate` | `generate` with reference image + modification prompt |
| Create variation of a design | `analyze` → extract features → `generate` | `generate` with reference image + variation prompt |

**Why this matters:**

When you chain `analyze` → `generate`, the visual information passes through a text-based LLM bottleneck. This loses:
- Exact proportions and spatial relationships
- Subtle color gradients and tones
- Typography nuances (weight, tracking, kerning)
- Precise alignment and spacing
- Visual textures and patterns

The `generate` operation can **both analyze AND generate** in a single VLM call, preserving visual fidelity.

**Decision rule:**

```
IF the goal is to produce an image (any image-to-image or image+text-to-image task):
  → Use `generate` with `reference_image_path` 
  
ELSE IF the goal is purely descriptive (understand what's in the image, extract text, identify components):
  → Use `analyze`
```

**Anti-pattern:**
```python
# ❌ Loses fidelity - visual → text → visual
analysis = analyze(image_path="original.png", prompt="Describe this design")
result = generate(prompt=analysis.result, output_path="variation.png")
```

**Correct pattern:**
```python
# ✅ Preserves fidelity - visual → visual
result = generate(
    reference_image_path="original.png",
    prompt="Create a variation with darker background",
    output_path="variation.png"
)
```

## Requirements

Set `GOOGLE_API_KEY` in your environment for Gemini API access.
