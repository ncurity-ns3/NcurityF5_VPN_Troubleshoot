"""STEP 6-3 — installer evidence, certificate follow-up, and event correlation."""

from __future__ import annotations

import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from app.diagnose import CheckResult, DiagnosisReport
from app.edge_install import InstallerCandidate, VerifyResult
from app.install_diagnostics import classify_launch_events, classify_msi_events, signature_kind
from app.judgment import judge
from app.pages.user_result import compute_recommended_actions


def _ids(report: DiagnosisReport) -> list[str]:
    return [spec.id for spec, _reason in compute_recommended_actions(report)]


def _report(*results: CheckResult) -> DiagnosisReport:
    return DiagnosisReport(
        symptom_id="install_update_fail",
        symptom_title="설치",
        results=list(results),
    )


class TestSigningEvidenceShape(unittest.TestCase):
    def test_pending_unsigned_file_is_not_blamed_for_another_candidate(self) -> None:
        import app.diagnose as diagnose
        import app.edge_install as edge

        pending = Path(r"C:\setup\Custom.exe")
        other = Path(r"C:\setup\Other.msi")

        def verify(path, include_signature_info=False):
            status = "NotSigned" if Path(path) == pending else "UnknownError"
            return VerifyResult(True, Path(path), "", [f"signature={status} (참고용)"])

        client = mock.Mock()
        client.exists.return_value = False
        with (
            mock.patch.object(diagnose, "F5_VPN_CLIENT", client),
            mock.patch.object(edge, "peek_pending_installer", return_value=pending),
            mock.patch.object(
                edge,
                "list_installer_candidates",
                return_value=[InstallerCandidate(other, 10, 1.0, "")],
            ),
            mock.patch.object(edge, "verify_installer_file", side_effect=verify),
        ):
            evidence = diagnose._sectigo_signing_error_evidence()
        self.assertIsNotNone(evidence)
        self.assertFalse(evidence.sectigo_related)
        self.assertEqual(evidence.kind, "unsigned")

    def test_unselected_candidate_is_not_a_confirmed_sectigo_cause(self) -> None:
        import app.diagnose as diagnose
        import app.edge_install as edge

        other = Path(r"C:\setup\Other.msi")

        def verify(path, include_signature_info=False):
            return VerifyResult(
                True,
                Path(path),
                "",
                ["signature=UnknownError (참고용)", "signer=Contoso"],
            )

        client = mock.Mock()
        client.exists.return_value = False
        with (
            mock.patch.object(diagnose, "F5_VPN_CLIENT", client),
            mock.patch.object(edge, "peek_pending_installer", return_value=None),
            mock.patch.object(
                edge,
                "list_installer_candidates",
                return_value=[InstallerCandidate(other, 10, 1.0, "")],
            ),
            mock.patch.object(edge, "verify_installer_file", side_effect=verify),
        ):
            self.assertIsNone(diagnose._sectigo_signing_error_evidence())
        self.assertEqual(signature_kind("NotSigned"), "unsigned")
        self.assertEqual(signature_kind("HashMismatch"), "corrupt")

    def test_same_trust_error_after_certs_blocks_install_and_reinstall(self) -> None:
        import app.diagnose as diagnose

        target = Path(r"C:\setup\setup.msi")

        def verify(path, include_signature_info=False):
            return VerifyResult(
                True,
                Path(path),
                "",
                [
                    "signature=NotTrusted (참고용)",
                    "signer=F5 Networks",
                    "chain=Sectigo Public Code Signing Root R46",
                ],
            )

        def run(certs_present: bool) -> DiagnosisReport:
            client = mock.Mock()
            client.exists.return_value = False
            with (
                mock.patch.object(diagnose, "_cert_thumbprint_present", return_value=certs_present),
                mock.patch.object(diagnose, "F5_VPN_CLIENT", client),
                mock.patch("app.edge_install.peek_pending_installer", return_value=target),
                mock.patch("app.edge_install.verify_installer_file", side_effect=verify),
            ):
                cert = diagnose.check_cert_sectigo_chain()
            return _report(
                cert,
                CheckResult(
                    "install_presence",
                    "설치",
                    "pc_issue",
                    "Edge Client가 설치되어 있지 않습니다.",
                    facts={"install_state": "absent"},
                ),
                CheckResult(
                    "windows_installer",
                    "Windows 설치 기능",
                    "ok",
                    "사용 가능",
                    facts={"installer_service": "available"},
                ),
            )

        before = run(False)
        self.assertEqual(before.results[0].facts.get("cert_defect"), "signing_error")
        self.assertEqual(before.results[0].facts.get("evidence_target"), "setup.msi")
        self.assertIn("install_root_certs", _ids(before))
        self.assertNotIn("launch_installer", _ids(before))
        self.assertNotIn("reinstall_edge_client", _ids(before))

        after = run(True)
        self.assertEqual(after.results[0].facts.get("cert_defect"), "trust_remains")
        self.assertEqual(after.results[0].fix_action, "")
        advised = _ids(after)
        self.assertIn("collect_logs", advised)
        self.assertNotIn("install_root_certs", advised)
        self.assertNotIn("launch_installer", advised)
        self.assertNotIn("reinstall_edge_client", advised)
        self.assertIn("서명 신뢰", judge(after).install_block)


class TestInstallEventCorrelation(unittest.TestCase):
    def test_other_product_and_untimed_f5_are_not_causes(self) -> None:
        issue = datetime(2026, 12, 17, 5, 0, tzinfo=timezone.utc)
        adobe = (
            "Event[1]:\n  Date: 2026-12-17T05:05:00+00:00\n"
            "  Description: Product: Adobe Acrobat -- Installation failed. Error 1603.\n"
        )
        f5 = (
            "Event[2]:\n  Date: 2026-12-17T05:05:00+00:00\n"
            "  Description: Product: F5 Networks BIG-IP Edge Client -- Installation failed. Error 1603.\n"
        )
        other = classify_msi_events(adobe, issue)
        self.assertEqual(other.f5_errors, [])
        self.assertEqual(other.unrelated, 1)
        matched = classify_msi_events(f5, issue)
        self.assertEqual(len(matched.f5_errors), 1)
        unknown = classify_msi_events(f5, None)
        self.assertEqual(unknown.f5_errors, [])
        self.assertGreater(unknown.untimed, 0)
        localized = classify_msi_events(
            "Event[3]:\n  Date: 2026-12-17 오후 5:05:00\n"
            "  Description: Product: F5 Networks BIG-IP Edge Client -- Error 1603.\n",
            issue,
        )
        self.assertEqual(localized.f5_errors, [])
        self.assertGreater(localized.untimed, 0)

    def test_security_event_id_not_the_word_applocker(self) -> None:
        from app.install_diagnostics import classify_security_events

        issue = datetime(2026, 12, 17, 5, 0, tzinfo=timezone.utc)
        named_only = classify_security_events(
            "Event[1]:\n  f5fpclientW.exe was blocked by AppLocker\n",
            issue,
            ("f5fpclientW.exe",),
        )
        self.assertEqual(named_only.block_evidence, "")
        allowed = classify_security_events(
            "<Event><System><EventID>8002</EventID>"
            "<TimeCreated SystemTime='2026-12-17T05:05:00.0000000Z'/></System>"
            "<EventData><Data>C:\\Program Files\\F5 VPN\\f5fpclientW.exe</Data></EventData></Event>",
            issue,
            ("f5fpclientW.exe",),
        )
        self.assertEqual(allowed.block_evidence, "")
        self.assertEqual(allowed.allows, 1)
        audited = classify_security_events(
            "<Event><System><EventID>8003</EventID>"
            "<TimeCreated SystemTime='2026-12-17T05:05:00.0000000Z'/></System>"
            "<EventData><Data>C:\\Program Files\\F5 VPN\\f5fpclientW.exe</Data></EventData></Event>",
            issue,
            ("f5fpclientW.exe",),
        )
        self.assertEqual(audited.block_evidence, "")
        self.assertEqual(audited.audits, 1)
        blocked = classify_security_events(
            "<Event><System><EventID>8004</EventID>"
            "<TimeCreated SystemTime='2026-12-17T05:05:00.0000000Z'/></System>"
            "<EventData><Data>C:\\Program Files\\F5 VPN\\f5fpclientW.exe</Data></EventData></Event>",
            issue,
            ("f5fpclientW.exe",),
        )
        self.assertIn("8004", blocked.block_evidence)
        self.assertIn("f5fpclientW.exe", blocked.block_evidence)
        unknown_time = classify_security_events(
            "<Event><System><EventID>8004</EventID>"
            "<TimeCreated SystemTime='2026-12-17T05:05:00.0000000Z'/></System>"
            "<EventData><Data>C:\\Program Files\\F5 VPN\\f5fpclientW.exe</Data></EventData></Event>",
            None,
            ("f5fpclientW.exe",),
        )
        self.assertEqual(unknown_time.block_evidence, "")
        self.assertGreater(unknown_time.untimed, 0)


if __name__ == "__main__":
    unittest.main()
