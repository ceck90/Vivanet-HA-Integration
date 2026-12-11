"""Load the pure-Python modules without importing Home Assistant.

``custom_components/vivanet/__init__.py`` imports homeassistant, so the
library modules are exposed under a stub package instead.
"""

from __future__ import annotations

import pathlib
import sys
import types

_PKG_DIR = pathlib.Path(__file__).resolve().parent.parent / "custom_components" / "vivanet"
_pkg = types.ModuleType("vivanet_lib")
_pkg.__path__ = [str(_PKG_DIR)]  # type: ignore[attr-defined]
sys.modules["vivanet_lib"] = _pkg
