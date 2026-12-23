"""Mock tests for Edge Client remove/reinstall and external installer discovery."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.edge_install import (
    INSTALL_OUTCOME_CANCELLED,
    INSTALL_OUTCOME_FAILED,
    INSTALL_OUTCOME_REBOOT_REQUIRED,
    PresenceInfo,
    VerifyResult,
    find_and_verify_installer,
    interpret_installer_exit,
    is_excluded_installer_path,
    list_installer_candidates,
    presence_summary,
    set_pending_installer,
    take_pending_installer,
    verify_installer_file,
    wait_until_removed,
)


class ExitCodeTests(unittest.TestCase):
    def test_cancel_and_reboot_and_fail(self) -> None:
        self.assertEqual(interpret_installer_exit(1602), INSTALL_OUTCOME_CANCELLED)
        self.assertEqual(interpret_installer_exit(3010), INSTALL_OUTCOME_REBOOT_REQUIRED)
        self.assertEqual(interpret_installer_exit(1603), INSTALL_OUTCOME_FAILED)
        self.assertIsNone(interpret_installer_exit(0))


class PresenceTests(unittest.TestCase):
    def test_removed_when_no_traces(self) -> None:
        info = PresenceInfo()
        self.assertTrue(info.removed)
        self.assertFalse(info.installed)

    def test_installed_modern_or_reg(self) -> None:
        self.assertTrue(PresenceInfo(modern_client=True).installed)
        self.assertTrue(
            PresenceInfo(uninstall_entries=[("BIG-IP Edge Client", "7.2.74")]).installed
        )
        self.assertFalse(
            PresenceInfo(uninstall_entries=[("F5 Unrelated Product", "1.0")]).installed
        )

    def test_summary_readable(self) -> None:
        text = presence_summary(PresenceInfo(modern_client=True, display_version="7.2"))
        self.assertIn("현대 클라이언트=있음", text)


class DiscoveryTests(unittest.TestCase):
    def test_excludes_tool_and_f5wininfo(self) -> None:
        self.assertTrue(is_excluded_installer_path(Path("F5_SSL_VPN_Troubleshoot.exe")))
        self.assertTrue(is_excluded_installer_path(Path("f5wininfo.exe")))
        self.assertFalse(is_excluded_installer_path(Path("CustomerEdgeSetup.exe")))

    def test_lists_exe_msi_beside_app_root_without_ranking(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            a = root / "setup_b.exe"
            b = root / "setup_a.msi"
            c = root / "f5wininfo.exe"
            d = root / "F5_SSL_VPN_Troubleshoot.exe"
            a.write_bytes(b"aaa")
            b.write_bytes(b"bbb")
            c.write_bytes(b"ccc")
            d.write_bytes(b"ddd")
            with patch("app.edge_install.installer_search_dir", return_value=root):
                with patch("app.edge_install.read_file_version", return_value=""):
                    cands = list_installer_candidates(with_version=False)
            names = [x.path.name for x in cands]
            self.assertEqual(names, ["setup_a.msi", "setup_b.exe"])

    def test_find_does_not_auto_pick_among_candidates(self) -> None:
        set_pending_installer(None)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "one.exe").write_bytes(b"1")
            (root / "two.exe").write_bytes(b"2")
            with patch("app.edge_install.installer_search_dir", return_value=root):
                with patch("app.edge_install.read_file_version", return_value=""):
                    result = find_and_verify_installer()
        self.assertFalse(result.ok)
        self.assertIn("선택", result.reason)


class VerifyInstallerTests(unittest.TestCase):
    def test_missing_file(self) -> None:
        result = verify_installer_file(Path("Z:/no/such/installer.exe"))
        self.assertFalse(result.ok)

    def test_gui_verify_skips_authenticode_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "CustomerPackage.exe"
            pe = bytearray(128)
            pe[0:2] = b"MZ"
            pe[0x3C:0x40] = (64).to_bytes(4, "little")
            pe[64:68] = b"PE\0\0"
            path.write_bytes(bytes(pe) + b"BIG-IP Edge Client")
            with patch("app.edge_install._authenticode") as auth:
                result = verify_installer_file(path, include_signature_info=False)
            self.assertTrue(result.ok)
            self.assertEqual(result.path, path)
            auth.assert_not_called()

    def test_worker_verify_may_note_not_signed_without_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "CustomerPackage.exe"
            pe = bytearray(128)
            pe[0:2] = b"MZ"
            pe[0x3C:0x40] = (64).to_bytes(4, "little")
            pe[64:68] = b"PE\0\0"
            path.write_bytes(bytes(pe) + b"BIG-IP Edge Client")
            with patch(
                "app.edge_install._authenticode",
                return_value=("NotSigned", "", ""),
            ):
                result = verify_installer_file(path, include_signature_info=True)
            self.assertFalse(result.ok)
            self.assertIn("승인된", result.reason)

    def test_product_string_alone_does_not_approve_unsigned_package(self) -> None:
        from app.edge_install import installer_approval_problem

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "LooksLikeF5.exe"
            pe = bytearray(128)
            pe[0:2] = b"MZ"
            pe[0x3C:0x40] = (64).to_bytes(4, "little")
            pe[64:68] = b"PE\0\0"
            path.write_bytes(bytes(pe) + b"F5 BIG-IP Edge Client")
            problem = installer_approval_problem(path, signature_status="NotSigned", signer="")
            self.assertTrue(problem)

    def test_approved_hash_allows_unsigned_customer_package(self) -> None:
        from app.edge_install import _sha256_file, installer_approval_problem

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "CustomerPackage.exe"
            pe = bytearray(128)
            pe[0:2] = b"MZ"
            pe[0x3C:0x40] = (64).to_bytes(4, "little")
            pe[64:68] = b"PE\0\0"
            path.write_bytes(bytes(pe) + b"customer")
            digest = _sha256_file(path)
            with patch(
                "app.config.load_config",
                return_value=type("Cfg", (), {"approved_installer_sha256": {"customer": digest}, "expected_signer": "F5, Inc."})(),
            ):
                problem = installer_approval_problem(path, signature_status="NotSigned", signer="")
            self.assertEqual(problem, "")

    def test_zero_size_treated_as_damage(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "empty.exe"
            path.write_bytes(b"")
            result = verify_installer_file(path)
            self.assertFalse(result.ok)

    def test_list_default_does_not_need_powershell_version(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "pkg.exe").write_bytes(b"x")
            with patch("app.edge_install.installer_search_dir", return_value=root):
                with patch("app.edge_install.read_file_version") as ver:
                    cands = list_installer_candidates()  # default with_version=False
            self.assertEqual(len(cands), 1)
            ver.assert_not_called()


class PendingInstallerTests(unittest.TestCase):
    def tearDown(self) -> None:
        set_pending_installer(None)

    def test_take_is_oneshot(self) -> None:
        path = Path("C:/tmp/setup.exe")
        set_pending_installer(path)
        self.assertEqual(take_pending_installer(), path)
        self.assertIsNone(take_pending_installer())


class WaitRemovedTests(unittest.TestCase):
    def test_success_when_cleared(self) -> None:
        cleared = PresenceInfo(component_installer="MISSING")
        seq = [
            PresenceInfo(modern_client=True, component_installer="RUNNING"),
            cleared,
        ]

        with patch("app.edge_install.probe_edge_presence", side_effect=seq):
            with patch("app.edge_install.time.sleep", return_value=None):
                ok, msg = wait_until_removed(timeout_sec=5, poll_sec=0, require_clean=True)
        self.assertTrue(ok)
        self.assertIn("클린 삭제", msg)

    def test_clean_removed_requires_components_gone(self) -> None:
        info = PresenceInfo(
            modern_client=False,
            legacy_dir=False,
            component_exes_present=["f5vpn.exe"],
            component_installer="MISSING",
        )
        self.assertTrue(info.removed_core)
        self.assertFalse(info.clean_removed)

    def test_timeout_when_still_present(self) -> None:
        stuck = PresenceInfo(modern_client=True)
        ticks = {"n": 0}

        def _mono() -> float:
            ticks["n"] += 1
            return 0.0 if ticks["n"] < 3 else 100.0

        with patch("app.edge_install.probe_edge_presence", return_value=stuck):
            with patch("app.edge_install.time.sleep", return_value=None):
                with patch("app.edge_install.time.monotonic", side_effect=_mono):
                    ok, _ = wait_until_removed(timeout_sec=5, poll_sec=0)
        self.assertFalse(ok)


class ReinstallOrderTests(unittest.TestCase):
    def tearDown(self) -> None:
        set_pending_installer(None)

    def test_reinstall_aborts_before_remove_if_installer_missing(self) -> None:
        from app import actions

        logs: list[str] = []
        set_pending_installer(None)
        with patch.object(actions, "remove_edge_client") as rem:
            result = actions.reinstall_edge_client(logs.append)
        self.assertFalse(result.ok)
        self.assertTrue(result.skip_followup)
        rem.assert_not_called()
        self.assertTrue(any("삭제하지 않았습니다" in m for m in logs))

    def test_reinstall_aborts_when_remove_fails(self) -> None:
        from app import actions

        with tempfile.TemporaryDirectory() as td:
            installer = Path(td) / "CustomerSetup.exe"
            installer.write_bytes(b"pkg")
            set_pending_installer(installer)
            with patch(
                "app.edge_install.verify_installer_file",
                return_value=VerifyResult(True, installer, "ok"),
            ):
                with patch("app.edge_install.installer_approval_problem", return_value=""):
                    with patch.object(
                        actions,
                        "remove_edge_client",
                        return_value=actions.ActionResult(False, "timeout"),
                    ):
                        with patch.object(actions, "launch_verified_installer") as launch:
                            result = actions.reinstall_edge_client(lambda _m: None)
        self.assertFalse(result.ok)
        self.assertTrue(result.skip_followup)
        launch.assert_not_called()


class PostFixRecheckTests(unittest.TestCase):
    def test_post_fix_targets(self) -> None:
        from app.actions import POST_FIX_RECHECKS

        self.assertEqual(POST_FIX_RECHECKS["remove_edge_client"], ["verify_edge_removed"])
        self.assertEqual(POST_FIX_RECHECKS["reinstall_edge_client"], ["verify_edge_installed"])


class MsiIdleTests(unittest.TestCase):
    def test_wait_idle_succeeds_when_not_busy(self) -> None:
        from app.edge_install import MSI_STATE_IDLE, wait_windows_installer_idle

        with patch(
            "app.edge_install._msiexec_busy",
            return_value=(MSI_STATE_IDLE, "MSI mutex 없음"),
        ):
            with patch("app.edge_install.time.sleep", return_value=None):
                ok, msg = wait_windows_installer_idle(timeout_sec=5, poll_sec=0)
        self.assertTrue(ok)
        self.assertIn("유휴", msg)

    def test_wait_fails_fast_on_repeated_unknown(self) -> None:
        from app.edge_install import MSI_STATE_UNKNOWN, wait_windows_installer_idle

        logs: list[str] = []
        with patch(
            "app.edge_install._msiexec_busy",
            return_value=(MSI_STATE_UNKNOWN, "OpenMutex failed err=99"),
        ):
            with patch("app.edge_install.time.sleep", return_value=None):
                ok, msg = wait_windows_installer_idle(
                    logs.append, timeout_sec=900, poll_sec=0, max_unknown_streak=3
                )
        self.assertFalse(ok)
        self.assertIn("반복 실패", msg)
        self.assertNotIn("시간 초과 (900s)", msg)

    def test_wait_keeps_waiting_while_busy_then_idle(self) -> None:
        from app.edge_install import (
            MSI_STATE_BUSY,
            MSI_STATE_IDLE,
            wait_windows_installer_idle,
        )

        seq = [
            (MSI_STATE_BUSY, "mutex held"),
            (MSI_STATE_BUSY, "mutex held"),
            (MSI_STATE_IDLE, "mutex gone"),
            (MSI_STATE_IDLE, "mutex gone"),
        ]

        with patch("app.edge_install._msiexec_busy", side_effect=seq):
            with patch("app.edge_install.time.sleep", return_value=None):
                ok, msg = wait_windows_installer_idle(timeout_sec=30, poll_sec=0)
        self.assertTrue(ok)
        self.assertIn("유휴", msg)

    def test_msiexec_busy_uses_mutex_not_wmic(self) -> None:
        import inspect

        import app.edge_install as mod

        src = inspect.getsource(mod._msiexec_busy)
        self.assertNotIn('"wmic"', src)
        self.assertNotIn("'wmic'", src)
        src_mutex = inspect.getsource(mod._msi_execute_mutex_state)
        self.assertIn("OpenMutexW", src_mutex)
        # Must not call CreateMutex* APIs (docstring may mention the name).
        self.assertNotIn("CreateMutexW", src_mutex)
        self.assertNotIn("kernel32.CreateMutex", src_mutex)

    def test_mutex_idle_when_not_found(self) -> None:
        import ctypes

        from app.edge_install import MSI_STATE_IDLE, _msi_execute_mutex_state

        fake = MagicMock()
        fake.OpenMutexW.return_value = 0
        fake.GetLastError.return_value = 2  # ERROR_FILE_NOT_FOUND
        with patch.object(ctypes, "windll", MagicMock(kernel32=fake)):
            state, detail = _msi_execute_mutex_state()
        self.assertEqual(state, MSI_STATE_IDLE)
        self.assertIn("없음", detail)
        fake.CloseHandle.assert_not_called()

    def test_mutex_busy_when_open_succeeds_and_handle_closed(self) -> None:
        import ctypes

        from app.edge_install import MSI_STATE_BUSY, _msi_execute_mutex_state

        fake = MagicMock()
        fake.OpenMutexW.return_value = 1234
        fake.GetLastError.return_value = 0
        with patch.object(ctypes, "windll", MagicMock(kernel32=fake)):
            state, detail = _msi_execute_mutex_state()
        self.assertEqual(state, MSI_STATE_BUSY)
        fake.CloseHandle.assert_called_once_with(1234)
        self.assertIn("mutex", detail.lower())

    def test_mutex_unknown_on_unexpected_error(self) -> None:
        import ctypes

        from app.edge_install import MSI_STATE_UNKNOWN, _msi_execute_mutex_state

        fake = MagicMock()
        fake.OpenMutexW.return_value = 0
        fake.GetLastError.return_value = 87  # ERROR_INVALID_PARAMETER
        with patch.object(ctypes, "windll", MagicMock(kernel32=fake)):
            state, detail = _msi_execute_mutex_state()
        self.assertEqual(state, MSI_STATE_UNKNOWN)
        self.assertIn("87", detail)

    def test_msiexec_process_presence_not_used_as_busy(self) -> None:
        from app.edge_install import MSI_STATE_IDLE, _msiexec_busy

        with patch(
            "app.edge_install._msi_execute_mutex_state",
            return_value=(MSI_STATE_IDLE, "MSI mutex 없음"),
        ):
            with patch(
                "app.edge_install._installer_inprogress_key_present",
                return_value=(MSI_STATE_IDLE, "InProgress 키 없음"),
            ):
                with patch("app.edge_install._process_running", return_value=True):
                    state, detail = _msiexec_busy()
        self.assertEqual(state, MSI_STATE_IDLE)
        self.assertNotIn("보수적 대기", detail)

    def test_never_force_kills_msiexec_in_module(self) -> None:
        import inspect

        import app.edge_install as mod

        src = inspect.getsource(mod)
        self.assertNotIn('"wmic"', src)
        self.assertNotIn("'wmic'", src)
        self.assertNotIn("/IM\", \"msiexec", src)
        for line in src.splitlines():
            if "taskkill" in line.lower():
                self.assertIn("f5wininfo", line.lower())


class VerifyActionsTests(unittest.TestCase):
    def test_verify_removed_ok(self) -> None:
        from app import actions

        with patch(
            "app.edge_install.probe_edge_presence",
            return_value=PresenceInfo(component_installer="MISSING"),
        ):
            result = actions.verify_edge_removed(lambda _m: None)
        self.assertTrue(result.ok)

    def test_verify_removed_fails_if_component_installer_remains(self) -> None:
        from app import actions

        with patch(
            "app.edge_install.probe_edge_presence",
            return_value=PresenceInfo(component_installer="STOPPED"),
        ):
            result = actions.verify_edge_removed(lambda _m: None)
        self.assertFalse(result.ok)

    def test_verify_installed_requires_more_than_absent(self) -> None:
        from app import actions

        with patch(
            "app.edge_install.probe_edge_presence",
            return_value=PresenceInfo(),
        ):
            result = actions.verify_edge_installed(lambda _m: None)
        self.assertFalse(result.ok)


if __name__ == "__main__":
    unittest.main()
