"""Test package: mark process as test mode so helpers avoid polluting user paths."""

from __future__ import annotations

import os

os.environ.setdefault("F5_VPN_TEST_MODE", "1")
