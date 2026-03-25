"""Pytest configuration and stubs for local testing without Amplifier installed.

amplifier_core is an Amplifier runtime package not available in this venv.
We stub the minimal surface that tool.py imports so the unit tests can run
locally without the full Amplifier stack.
"""

import sys
import types

# ─── stub amplifier_core before any test module imports tool.py ──────────────

_amplifier_core = types.ModuleType("amplifier_core")


class _ModuleCoordinator:
    """Minimal stub of ModuleCoordinator."""
    pass


class _ToolResult:
    """Minimal stub of ToolResult."""

    def __init__(self, *, success: bool, output=None, error=None):
        self.success = success
        self.output = output
        self.error = error


_amplifier_core.ModuleCoordinator = _ModuleCoordinator  # type: ignore[attr-defined]
_amplifier_core.ToolResult = _ToolResult  # type: ignore[attr-defined]

sys.modules["amplifier_core"] = _amplifier_core
