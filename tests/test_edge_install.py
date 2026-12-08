"""Mock tests for Edge Client remove/reinstall stabilization (no real recovery)."""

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
    _approved_name_ok,
    find_and_verify_installer,
    interpret_installer_exit,
    presence_summary,
    probe_edge_presence,
    verify_installer_file,
    wait_until_removed,
)


class DummyCfg:
    approved_client_version_prefix = "72"
    expected_signer = "F5, Inc."
    approved_installer_names: list[str] = []
    approved_installer_name_prefixes = ["BIGIPEdgeClient"]
    approved_installer_sha256: dict[str, str] = {}


class NameGateTests(unittest.TestCase):
    def test_prefix_and_version_ok(self) -> None:
        ok, msg = _approved_name_ok("BIGIPEdgeClient_v7274.exe", DummyCfg())
        self.assertTrue(ok, msg)

    def test_rejects_wrong_version_prefix(self) -> None:
        ok, _ = _approved_name_ok("BIGIPEdgeClient_v8074.exe", DummyCfg())
        self.assertFalse(ok)

    def test_rejects_unrelated_name(self) -> None:
        ok, _ = _approved_name_ok("notepad.exe", DummyCfg())
        self.assertFalse(ok)

    def test_explicit_allowlist(self) -> None:
        cfg = DummyCfg()
        cfg.approved_installer_names = ["AllowedSetup.exe"]
        ok, _ = _approved_name_ok("AllowedSetup.exe", cfg)
        self.assertTrue(ok)
        ok2, _ = _approved_name_ok("BIGIPEdgeClient_v7274.exe", cfg)
        self.assertFalse(ok2)

    def test_does_not_invent_hash_requirement(self) -> None:
        # Empty sha map must not fabricate a required hash.
        self.assertEqual(DummyCfg().approved_installer_sha256, {})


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


class VerifyInstallerTests(unittest.TestCase):
    def test_missing_file(self) -> None:
        result = verify_installer_file(Path("Z:/no/such/installer.exe"))
        self.assertFalse(result.ok)

    def test_hash_mismatch_when_provided(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "BIGIPEdgeClient_v7274.exe"
            path.write_bytes(b"abc")
            cfg = DummyCfg()
            cfg.approved_installer_sha256 = {path.name: "deadbeef"}
            with patch("app.edge_install.load_config", return_value=cfg):
                with patch("app.edge_install._authenticode", return_value=("Valid", "CN=F5, Inc.", "")):
                    result = verify_installer_file(path)
            self.assertFalse(result.ok)
            self.assertIn("SHA-256", result.reason)

    def test_valid_signature_passes_without_hash(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "BIGIPEdgeClient_v7274.exe"
            path.write_bytes(b"abc")
            with patch("app.edge_install.load_config", return_value=DummyCfg()):
                with patch(
                    "app.edge_install._authenticode",
                    return_value=("Valid", "CN=F5, Inc.", ""),
                ):
                    result = verify_installer_file(path)
            self.assertTrue(result.ok)
            self.assertEqual(result.path, path)


class FindInstallerOrderTests(unittest.TestCase):
    def test_prefers_verified_not_mtime_alone(self) -> None:
        older = Path("BIGIPEdgeClient_v7274.exe")
        newer_bad = Path("random_setup.exe")
        with patch(
            "app.edge_install.list_installer_candidates",
            return_value=[newer_bad, older],
        ):
            with patch("app.edge_install.load_config", return_value=DummyCfg()):

                def _verify(path: Path, log=None) -> VerifyResult:
                    if path.name.startswith("BIGIP"):
                        return VerifyResult(True, path, "ok")
                    return VerifyResult(False, path, "bad")

                with patch("app.edge_install.verify_installer_file", side_effect=_verify):
                    result = find_and_verify_installer()
        self.assertTrue(result.ok)
        self.assertEqual(result.path, older)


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
            # 0, 1, 2, ... then jump past timeout
            ticks["n"] += 1
            return 0.0 if ticks["n"] < 3 else 100.0

        with patch("app.edge_install.probe_edge_presence", return_value=stuck):
            with patch("app.edge_install.time.sleep", return_value=None):
                with patch("app.edge_install.time.monotonic", side_effect=_mono):
                    ok, _ = wait_until_removed(timeout_sec=5, poll_sec=0)
        self.assertFalse(ok)


class ReinstallOrderTests(unittest.TestCase):
    def test_reinstall_aborts_before_remove_if_installer_invalid(self) -> None:
        from app import actions

        logs: list[str] = []

        with patch(
            "app.edge_install.find_and_verify_installer",
            return_value=VerifyResult(False, None, "no installer"),
        ):
            with patch.object(actions, "remove_edge_client") as rem:
                result = actions.reinstall_edge_client(logs.append)
        self.assertFalse(result.ok)
        rem.assert_not_called()
        self.assertTrue(any("삭제하지 않았습니다" in m for m in logs))

    def test_reinstall_aborts_when_remove_fails(self) -> None:
        from app import actions

        installer = Path("BIGIPEdgeClient_v7274.exe")
        with patch(
            "app.edge_install.find_and_verify_installer",
            return_value=VerifyResult(True, installer, "ok"),
        ):
            with patch.object(
                actions,
                "remove_edge_client",
                return_value=actions.ActionResult(False, "timeout"),
            ):
                with patch.object(actions, "launch_verified_installer") as launch:
                    result = actions.reinstall_edge_client(lambda _m: None)
        self.assertFalse(result.ok)
        launch.assert_not_called()


class PostFixRecheckTests(unittest.TestCase):
    def test_post_fix_targets(self) -> None:
        from app.actions import POST_FIX_RECHECKS

        self.assertEqual(POST_FIX_RECHECKS["remove_edge_client"], ["verify_edge_removed"])
        self.assertEqual(POST_FIX_RECHECKS["reinstall_edge_client"], ["verify_edge_installed"])


class MsiIdleTests(unittest.TestCase):
    def test_wait_idle_succeeds_when_not_busy(self) -> None:
        from app.edge_install import wait_windows_installer_idle

        with patch("app.edge_install._msiexec_busy", return_value=(False, "idle")):
            with patch("app.edge_install.time.sleep", return_value=None):
                ok, msg = wait_windows_installer_idle(timeout_sec=5, poll_sec=0)
        self.assertTrue(ok)
        self.assertIn("유휴", msg)

    def test_never_force_kills_msiexec_in_module(self) -> None:
        import inspect

        import app.edge_install as mod

        src = inspect.getsource(mod)
        self.assertNotIn("/IM\", \"msiexec", src)
        self.assertNotIn("msiexec.exe", src.lower().split("taskkill")[-1] if "taskkill" in src.lower() else "")
        # taskkill is only allowed for f5wininfo copy refresh, never msiexec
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
