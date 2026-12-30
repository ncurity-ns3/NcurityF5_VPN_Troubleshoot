"""STEP 6-3-1 — selected installer gate, certificate relevance, time, and block IDs."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app.diagnose import CheckResult, DiagnosisReport
from app.edge_install import InstallerCandidate, VerifyResult
from app.install_diagnostics import classify_msi_xml, classify_signature, parse_issue_time
from app.pages.user_result import compute_recommended_actions


def _ids(report: DiagnosisReport) -> list[str]:
    return [spec.id for spec, _reason in compute_recommended_actions(report)]


class TestSelectedInstallerGate(unittest.TestCase):
    def test_corrupt_selection_does_not_call_remove(self) -> None:
        from app import actions

        path = Path(r"C:\setup\Broken.exe")
        with (
            mock.patch("app.edge_install.take_pending_installer", return_value=path),
            mock.patch("app.edge_install.try_begin_job", return_value=(True, "")),
            mock.patch("app.edge_install.end_job"),
            mock.patch(
                "app.edge_install.verify_installer_file",
                return_value=VerifyResult(True, path, "ok", ["signature=HashMismatch (참고용)"]),
            ),
            mock.patch("app.edge_install._authenticode", return_value=("HashMismatch", "", "", "")),
            mock.patch.object(actions, "remove_edge_client") as remove,
            mock.patch.object(actions, "launch_verified_installer") as launch,
        ):
            result = actions.reinstall_edge_client(lambda _message: None)
        self.assertFalse(result.ok)
        remove.assert_not_called()
        launch.assert_not_called()

    def test_direct_remove_with_bad_pending_does_not_start_uninstall(self) -> None:
        from app import actions

        path = Path(r"C:\setup\Broken.exe")
        with (
            mock.patch("app.edge_install.peek_pending_installer", return_value=path),
            mock.patch("app.edge_install.try_begin_job", return_value=(True, "")),
            mock.patch("app.edge_install.end_job"),
            mock.patch(
                "app.edge_install.verify_installer_file",
                return_value=VerifyResult(True, path, "ok"),
            ),
            mock.patch("app.edge_install._authenticode", return_value=("HashMismatch", "", "damaged", "")),
            mock.patch.object(actions, "_prepare_f5wininfo") as prepare,
        ):
            result = actions.remove_edge_client(lambda _message: None)
        self.assertFalse(result.ok)
        prepare.assert_not_called()

    def test_notsigned_customized_file_still_reaches_remove(self) -> None:
        from app import actions

        path = Path(r"C:\setup\Custom.exe")
        with (
            mock.patch("app.edge_install.take_pending_installer", return_value=path),
            mock.patch("app.edge_install.try_begin_job", return_value=(True, "")),
            mock.patch("app.edge_install.end_job"),
            mock.patch(
                "app.edge_install.verify_installer_file",
                return_value=VerifyResult(True, path, "ok", ["signature=NotSigned (참고용)"]),
            ),
            mock.patch("app.edge_install._authenticode", return_value=("NotSigned", "", "", "")),
            mock.patch(
                "app.install_diagnostics.read_security_event_xml",
                return_value=("", False),
            ),
            mock.patch.object(actions, "remove_edge_client") as remove,
        ):
            result = actions.reinstall_edge_client(lambda _message: None)
        self.assertFalse(result.ok)
        remove.assert_not_called()

    def test_approved_unsigned_customized_file_reaches_remove(self) -> None:
        from app import actions

        path = Path(r"C:\setup\Custom.exe")
        with (
            mock.patch("app.edge_install.take_pending_installer", return_value=path),
            mock.patch("app.edge_install.try_begin_job", return_value=(True, "")),
            mock.patch("app.edge_install.end_job"),
            mock.patch(
                "app.edge_install.verify_installer_file",
                return_value=VerifyResult(True, path, "ok", ["signature=NotSigned (참고용)"]),
            ),
            mock.patch("app.edge_install._authenticode", return_value=("NotSigned", "", "", "")),
            mock.patch("app.edge_install.installer_approval_problem", return_value=""),
            mock.patch(
                "app.install_diagnostics.read_security_event_xml",
                return_value=("", False),
            ),
            mock.patch.object(
                actions,
                "remove_edge_client",
                return_value=actions.ActionResult(False, "stop-after-remove"),
            ) as remove,
        ):
            actions.reinstall_edge_client(lambda _message: None)
        remove.assert_called_once()

    def test_confirmed_security_block_does_not_call_remove(self) -> None:
        from app import actions

        path = Path(r"C:\setup\F5EdgeSetup.exe")
        xml = (
            "<Event><System><EventID>8004</EventID>"
            "<TimeCreated SystemTime='2026-12-17T00:00:00.0000000Z'/></System>"
            "<EventData><Data>C:\\setup\\F5EdgeSetup.exe</Data></EventData></Event>"
        )
        issue = datetime(2026, 12, 17, 0, 0, tzinfo=timezone.utc)
        with (
            mock.patch("app.edge_install.take_pending_installer", return_value=path),
            mock.patch("app.edge_install.try_begin_job", return_value=(True, "")),
            mock.patch("app.edge_install.end_job"),
            mock.patch(
                "app.edge_install.verify_installer_file",
                return_value=VerifyResult(True, path, "ok"),
            ),
            mock.patch("app.edge_install._authenticode", return_value=("Valid", "CN=F5, Inc.", "", "")),
            mock.patch("app.edge_install.installer_approval_problem", return_value=""),
            mock.patch("app.install_diagnostics.current_issue_time", return_value=issue),
            mock.patch(
                "app.install_diagnostics.read_security_event_xml",
                return_value=(xml, False),
            ),
            mock.patch.object(actions, "remove_edge_client") as remove,
            mock.patch.object(actions, "launch_verified_installer") as launch,
        ):
            result = actions.reinstall_edge_client(lambda _message: None)
        self.assertFalse(result.ok)
        remove.assert_not_called()
        launch.assert_not_called()
        with (
            mock.patch("app.edge_install.try_begin_job", return_value=(True, "")),
            mock.patch("app.edge_install.end_job"),
            mock.patch(
                "app.edge_install.verify_installer_file",
                return_value=VerifyResult(True, path, "ok"),
            ),
            mock.patch("app.edge_install._authenticode", return_value=("Valid", "CN=F5, Inc.", "", "")),
            mock.patch("app.edge_install.installer_approval_problem", return_value=""),
            mock.patch("app.install_diagnostics.current_issue_time", return_value=issue),
            mock.patch(
                "app.install_diagnostics.read_security_event_xml",
                return_value=(xml, False),
            ),
            mock.patch("app.actions.subprocess.Popen") as popen,
        ):
            launched = actions.launch_verified_installer(lambda _message: None, path)
        self.assertFalse(launched.ok)
        popen.assert_not_called()

    def test_allow_event_does_not_block_the_selected_file(self) -> None:
        from app.install_diagnostics import selected_installer_block

        path = Path(r"C:\setup\F5EdgeSetup.exe")
        xml = (
            "<Event><System><EventID>8002</EventID>"
            "<TimeCreated SystemTime='2026-12-17T00:00:00.0000000Z'/></System>"
            "<EventData><Data>C:\\setup\\F5EdgeSetup.exe</Data></EventData></Event>"
        )
        with (
            mock.patch(
                "app.edge_install.verify_installer_file",
                return_value=VerifyResult(True, path, "ok"),
            ),
            mock.patch("app.edge_install._authenticode", return_value=("NotSigned", "", "", "")),
            mock.patch("app.edge_install.installer_approval_problem", return_value=""),
            mock.patch(
                "app.install_diagnostics.current_issue_time",
                return_value=datetime(2026, 12, 17, 0, 0, tzinfo=timezone.utc),
            ),
            mock.patch(
                "app.install_diagnostics.read_security_event_xml",
                return_value=(xml, False),
            ),
        ):
            self.assertEqual(selected_installer_block(path), "")

    def test_unselected_corrupt_candidate_does_not_block_a_good_file(self) -> None:
        import app.diagnose as diagnose
        import app.edge_install as edge

        good = Path(r"C:\setup\Good.exe")
        bad = Path(r"C:\setup\Broken.exe")

        def verify(path, include_signature_info=False):
            status = "HashMismatch" if Path(path) == bad else "Valid"
            return VerifyResult(True, Path(path), "ok", [f"signature={status} (참고용)"])

        with (
            mock.patch.object(edge, "peek_pending_installer", return_value=None),
            mock.patch.object(
                edge,
                "list_installer_candidates",
                return_value=[InstallerCandidate(bad, 10, 1.0, ""), InstallerCandidate(good, 10, 1.0, "")],
            ),
            mock.patch.object(edge, "verify_installer_file", side_effect=verify),
        ):
            health = diagnose.check_installer_file_health()
        self.assertEqual(health.status, "info")
        self.assertEqual(health.facts.get("installer_file"), "unselected")
        self.assertNotEqual(health.facts.get("installer_file"), "corrupt")

    def test_unrelated_trust_error_does_not_install_sectigo_certs(self) -> None:
        import app.diagnose as diagnose

        target = Path(r"C:\setup\OtherVendor.exe")

        def verify(path, include_signature_info=False):
            return VerifyResult(
                True,
                Path(path),
                "ok",
                ["signature=NotTrusted (참고용)", "signer=DigiCert", "chain=DigiCert Trusted Root"],
            )

        with (
            mock.patch.object(diagnose, "_cert_thumbprint_present", return_value=False),
            mock.patch("app.edge_install.peek_pending_installer", return_value=target),
            mock.patch("app.edge_install.verify_installer_file", side_effect=verify),
        ):
            cert = diagnose.check_cert_sectigo_chain()
        self.assertNotEqual(cert.facts.get("cert_defect"), "signing_error")
        self.assertNotEqual(cert.fix_action, "install_root_certs")
        report = DiagnosisReport("install_update_fail", "설치", [cert])
        advised = _ids(report)
        self.assertNotIn("install_root_certs", advised)
        self.assertIn("collect_logs", advised)
        judgment = classify_signature("NotTrusted", signer="DigiCert", chain="DigiCert Trusted Root")
        self.assertTrue(judgment.blocks_execution)
        self.assertFalse(judgment.sectigo_related)

    def test_unknown_error_without_sectigo_chain_is_not_confirmed(self) -> None:
        judgment = classify_signature("UnknownError", signer="F5 Networks", chain="", message="A certificate chain could not be built")
        self.assertEqual(judgment.kind, "unknown_error")
        self.assertFalse(judgment.sectigo_related)
        self.assertFalse(judgment.blocks_execution)
        related = classify_signature(
            "UnknownError",
            signer="F5 Networks",
            chain="Sectigo Public Code Signing Root R46",
        )
        self.assertTrue(related.sectigo_related)
        self.assertTrue(related.blocks_execution)
        self.assertFalse(classify_signature("RevocationCheckFailed").blocks_execution)
        self.assertTrue(classify_signature("Revoked").blocks_execution)
        self.assertFalse(classify_signature("Revoked").sectigo_related)


class TestIssueTimeAndMsiXml(unittest.TestCase):
    def test_korea_local_time_matches_utc_event(self) -> None:
        kst = timezone(timedelta(hours=9))
        issue = parse_issue_time("2026-12-17 09:00", False, local_tz=kst)
        self.assertEqual(issue, datetime(2026, 12, 17, 0, 0, tzinfo=timezone.utc))
        xml = (
            "<Event><System><Provider Name='MsiInstaller'/><EventID>11708</EventID>"
            "<TimeCreated SystemTime='2026-12-16T13:00:00.0000000Z'/></System>"
            "<EventData><Data>F5 Networks BIG-IP Edge Client</Data></EventData></Event>"
        )
        matched = classify_msi_xml(xml, issue)
        self.assertEqual(len(matched.f5_errors), 1)
        treated_as_utc = parse_issue_time("2026-12-17 09:00", False, local_tz=timezone.utc)
        missed = classify_msi_xml(xml, treated_as_utc)
        self.assertEqual(missed.f5_errors, [])
        self.assertIsNone(parse_issue_time("발생 시각 모름", True, local_tz=kst))
        unknown = classify_msi_xml(xml, None)
        self.assertEqual(unknown.f5_errors, [])

    def test_security_block_suppresses_reinstall_advice(self) -> None:
        report = DiagnosisReport(
            "install_update_fail",
            "설치",
            [
                CheckResult(
                    "install_presence",
                    "설치",
                    "ok",
                    "설치됨",
                    facts={"install_state": "installed"},
                ),
                CheckResult(
                    "component_files",
                    "구성 요소",
                    "pc_issue",
                    "구성 요소 누락",
                    facts={"component_gap": "missing"},
                ),
                CheckResult(
                    "security_install_block",
                    "보안",
                    "needs_admin",
                    "차단",
                    facts={"security_block": "yes", "evidence_target": "f5fpclientW.exe"},
                ),
                CheckResult(
                    "windows_installer",
                    "설치 기능",
                    "ok",
                    "사용 가능",
                    facts={"installer_service": "available"},
                ),
            ],
        )
        advised = _ids(report)
        self.assertNotIn("reinstall_edge_client", advised)
        self.assertNotIn("launch_installer", advised)


if __name__ == "__main__":
    unittest.main()
