"""Isolate AppData / Desktop / Work paths for automated tests."""

from __future__ import annotations

import os
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator
from unittest.mock import patch


@dataclass
class IsolatedPaths:
    root: Path
    desktop: Path
    local_appdata: Path
    user_results: Path
    diagnosis_results: Path
    tool_results: Path
    appdata: Path
    work: Path
    backups: Path
    tools: Path
    logs: Path


@contextmanager
def isolated_f5_paths() -> Iterator[IsolatedPaths]:
    """Redirect Known-Folder Desktop and LOCALAPPDATA into a TemporaryDirectory."""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        desktop = root / "Desktop"
        local = root / "LocalAppData"
        desktop.mkdir(parents=True, exist_ok=True)
        local.mkdir(parents=True, exist_ok=True)
        env = {
            "LOCALAPPDATA": str(local),
            "F5_VPN_TEST_MODE": "1",
        }
        with patch.dict(os.environ, env, clear=False):
            with (
                patch("app.paths._known_folder_desktop", return_value=desktop),
                patch("app.paths.desktop_dir", return_value=desktop),
            ):
                from app.paths import (
                    appdata_root,
                    backups_dir,
                    diagnosis_results_dir,
                    logs_dir,
                    tool_results_dir,
                    tools_dir,
                    user_results_root,
                    work_root,
                )

                paths = IsolatedPaths(
                    root=root,
                    desktop=desktop,
                    local_appdata=local,
                    user_results=user_results_root(),
                    diagnosis_results=diagnosis_results_dir(),
                    tool_results=tool_results_dir(),
                    appdata=appdata_root(),
                    work=work_root(),
                    backups=backups_dir(),
                    tools=tools_dir(),
                    logs=logs_dir(),
                )
                yield paths
