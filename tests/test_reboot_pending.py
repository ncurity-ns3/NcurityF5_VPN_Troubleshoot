"""Tests for PendingFileRenameOperations assessment (no registry mutation)."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.edge_install import (
    _is_f5_related_path,
    _normalize_multi_sz,
    _pending_rename_pairs,
    assess_reinstall_reboot,
    reboot_pending,
)


class PendingParseTests(unittest.TestCase):
    def test_normalize_multi_sz_list_and_nul_string(self) -> None:
        self.assertEqual(_normalize_multi_sz(["a", "", "b"]), ["a", "b"])
        self.assertEqual(_normalize_multi_sz("a\x00b\x00\x00"), ["a", "b"])

    def test_pairs_empty_dest_means_delete(self) -> None:
        pairs = _pending_rename_pairs(
            [r"\??\C:\Temp\foo.dll", "", r"\??\C:\Temp\bar.dll", r"\??\C:\Temp\bar2.dll"]
        )
        self.assertEqual(
            pairs,
            [
                (r"\??\C:\Temp\foo.dll", ""),
                (r"\??\C:\Temp\bar.dll", r"\??\C:\Temp\bar2.dll"),
            ],
        )

    def test_f5_path_markers(self) -> None:
        self.assertTrue(_is_f5_related_path(r"C:\Program Files (x86)\F5 Networks\x.exe"))
        self.assertTrue(_is_f5_related_path(r"C:\Windows\Downloaded Program Files\f5vpn.exe"))
        self.assertFalse(_is_f5_related_path(r"C:\Windows\System32\drivers\etc\hosts"))


class AssessRebootTests(unittest.TestCase):
    def test_non_f5_pfro_does_not_block(self) -> None:
        logs: list[str] = []
        pairs = [(r"\??\C:\Windows\Temp\unrelated.tmp", "")]
        with patch(
            "app.edge_install.read_pending_file_rename_operations",
            return_value=pairs,
        ):
            with patch("winreg.OpenKey", side_effect=OSError("no wu/cbs")):
                blocks, summary = assess_reinstall_reboot(logs.append)
        self.assertFalse(blocks)
        self.assertIn("비F5", summary)
        self.assertTrue(any("참고/비F5" in m for m in logs))
        self.assertTrue(any("unrelated.tmp" in m for m in logs))

    def test_f5_pfro_logged_but_does_not_block(self) -> None:
        logs: list[str] = []
        pairs = [
            (r"\??\C:\Program Files (x86)\F5 Networks\Edge Client\old.dll", ""),
            (r"\??\C:\Windows\Downloaded Program Files\f5vpn.exe", ""),
        ]
        with patch(
            "app.edge_install.read_pending_file_rename_operations",
            return_value=pairs,
        ):
            with patch("winreg.OpenKey", side_effect=OSError("no wu/cbs")):
                blocks, summary = assess_reinstall_reboot(logs.append)
        self.assertFalse(blocks)
        self.assertIn("F5 관련", summary)
        self.assertTrue(any("[F5 관련]" in m for m in logs))

    def test_reboot_pending_wrapper_not_true_for_pfro_alone(self) -> None:
        with patch(
            "app.edge_install.read_pending_file_rename_operations",
            return_value=[(r"\??\C:\Temp\x.tmp", "")],
        ):
            with patch("winreg.OpenKey", side_effect=OSError()):
                pending, _ = reboot_pending()
        self.assertFalse(pending)


class RemoveReinstallRebootPathTests(unittest.TestCase):
    def test_remove_succeeds_with_non_f5_pfro(self) -> None:
        import tempfile

        from app import actions
        from app.edge_install import PresenceInfo, end_job

        end_job("remove_edge_client")
        end_job("reinstall_edge_client")
        logs: list[str] = []
        proc = MagicMock()
        proc.pid = 11

        with tempfile.TemporaryDirectory() as td:
            fake_exe = Path(td) / "f5wininfo.exe"
            fake_exe.write_bytes(b"mz")
            with patch.object(actions, "_prepare_f5wininfo", return_value=fake_exe):
                with patch(
                    "app.edge_install.probe_edge_presence",
                    return_value=PresenceInfo(
                        modern_client=True,
                        component_installer="RUNNING",
                    ),
                ):
                    with patch(
                        "app.edge_install.preserve_logs_before_remove",
                        return_value=None,
                    ):
                        with patch(
                            "app.actions.subprocess.Popen",
                            return_value=proc,
                        ):
                            with patch(
                                "app.edge_install.wait_process_exit",
                                return_value=(True, 0),
                            ):
                                with patch(
                                    "app.edge_install.wait_windows_installer_idle",
                                    return_value=(True, "idle"),
                                ):
                                    with patch(
                                        "app.edge_install.wait_until_removed",
                                        return_value=(True, "클린 삭제"),
                                    ):
                                        with patch(
                                            "app.edge_install.assess_reinstall_reboot",
                                            return_value=(
                                                False,
                                                "비F5 PendingFileRename 1건(참고)",
                                            ),
                                        ):
                                            result = actions.remove_edge_client(
                                                logs.append
                                            )

        self.assertTrue(result.ok, msg="\n".join(logs))
        self.assertNotIn("reboot_pending", result.message)
        self.assertTrue(any("재부팅 관련 참고" in m for m in logs))

    def test_reinstall_continues_after_pfro_notes(self) -> None:
        from app import actions
        from app.edge_install import VerifyResult, end_job, set_pending_installer

        end_job("remove_edge_client")
        end_job("reinstall_edge_client")
        installer = Path("C:/tmp/setup.exe")
        set_pending_installer(installer)
        logs: list[str] = []

        with patch(
            "app.edge_install.verify_installer_file",
            return_value=VerifyResult(True, installer, "ok"),
        ):
            with patch("app.edge_install.installer_approval_problem", return_value=""):
                with patch.object(
                    actions,
                    "remove_edge_client",
                    return_value=actions.ActionResult(True, "클린 삭제"),
                ):
                    with patch(
                        "app.edge_install.assess_reinstall_reboot",
                        return_value=(False, "비F5 PendingFileRename 2건(참고)"),
                    ):
                        with patch(
                            "app.edge_install.wait_windows_installer_idle",
                            return_value=(True, "idle"),
                        ):
                            with patch.object(
                                actions,
                                "launch_verified_installer",
                                return_value=actions.ActionResult(True, "installed"),
                            ) as launch:
                                result = actions.reinstall_edge_client(logs.append)

        self.assertTrue(result.ok, msg="\n".join(logs))
        launch.assert_called_once()
        self.assertTrue(any("설치를 중단하지 않습니다" in m for m in logs))
        self.assertFalse(any("삭제 실패" in m for m in logs))
