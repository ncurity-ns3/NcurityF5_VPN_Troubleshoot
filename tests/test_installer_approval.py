"""Installer approval: exact signer, actual Edge Client package, approved hash.

Test MSI databases are created in a temporary folder and only opened read-only.
Nothing is installed or removed.
"""

from __future__ import annotations

import ctypes
import inspect
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from app import actions, diagnose, edge_install, install_diagnostics
from app.edge_install import (
    edge_client_package_problem,
    installer_approval_problem,
    parse_subject_names,
    read_msi_properties,
    set_pending_installer,
    signer_matches,
    verify_installer_file,
)

F5_SUBJECT = (
    'CN="F5, Inc.", O="F5, Inc.", S=Washington, C=US, '
    "OID.2.5.4.15=Private Organization, SERIALNUMBER=601 692 492"
)
EDGE_EXE = {
    "ProductName": "BIG-IP\u00ae Edge Client\u2122",
    "FileDescription": "F5 BIG-IP Edge Client\u2122 Installer",
}


def make_exe(path: Path, body: bytes = b"") -> Path:
    data = bytearray(128)
    data[0:2] = b"MZ"
    data[0x3C:0x40] = (64).to_bytes(4, "little")
    data[64:68] = b"PE\0\0"
    path.write_bytes(bytes(data) + body)
    return path


def make_msi(path: Path, properties: dict[str, str]) -> Path:
    """Create a minimal MSI database that holds only a Property table."""
    msi = ctypes.WinDLL("msi")
    handle = ctypes.c_ulong
    msi.MsiOpenDatabaseW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.POINTER(handle)]
    msi.MsiDatabaseOpenViewW.argtypes = [handle, ctypes.c_wchar_p, ctypes.POINTER(handle)]
    msi.MsiViewExecute.argtypes = [handle, handle]
    msi.MsiDatabaseCommit.argtypes = [handle]
    msi.MsiCloseHandle.argtypes = [handle]
    database = handle()
    create = ctypes.c_void_p(3)  # MSIDBOPEN_CREATE
    if msi.MsiOpenDatabaseW(str(path), create, ctypes.byref(database)):
        raise unittest.SkipTest("Windows Installer database API is not available")
    statements = [
        "CREATE TABLE `Property` (`Property` CHAR(72) NOT NULL, "
        "`Value` CHAR(0) NOT NULL LOCALIZABLE PRIMARY KEY `Property`)"
    ]
    statements += [
        f"INSERT INTO `Property` (`Property`, `Value`) VALUES ('{key}', '{value}')"
        for key, value in properties.items()
    ]
    try:
        for sql in statements:
            view = handle()
            assert msi.MsiDatabaseOpenViewW(database, sql, ctypes.byref(view)) == 0, sql
            assert msi.MsiViewExecute(view, 0) == 0, sql
            msi.MsiCloseHandle(view)
        assert msi.MsiDatabaseCommit(database) == 0
    finally:
        msi.MsiCloseHandle(database)
    return path


class SignerTests(unittest.TestCase):
    def test_exact_signer_is_accepted(self) -> None:
        self.assertTrue(signer_matches(F5_SUBJECT, "F5, Inc."))
        reordered = 'CN="F5, Inc.", SERIALNUMBER=601692492, O="F5, Inc.", L=Seattle, C=US'
        self.assertTrue(signer_matches(reordered, "F5, Inc."))

    def test_similar_or_misplaced_names_are_rejected(self) -> None:
        subjects = [
            "",
            "CN=F5, Inc.",
            'CN="F5, Inc."',
            'CN="Not F5, Inc.", O="Not F5, Inc.", C=US',
            'CN="F5, Inc. Partner", O="F5, Inc. Partner", C=US',
            'CN="F5, Inc.", O="Other Company", C=US',
            'CN="Other Company", O="F5, Inc.", C=US',
            'CN="Other", O="Other", OU="F5, Inc."',
            'CN="Other", O="Other", OU="CN=""F5, Inc."", O=""F5, Inc."""',
            'CN="F5, Inc.", O="F5, Inc.", O="Other Company"',
            'CN="F5, Inc.", O="F5, Inc.',
            "CN=F5 Networks Inc, O=F5 Networks Inc, C=US",
        ]
        for subject in subjects:
            with self.subTest(subject=subject):
                self.assertFalse(signer_matches(subject, "F5, Inc."))

    def test_empty_expected_signer_never_matches(self) -> None:
        self.assertFalse(signer_matches(F5_SUBJECT, ""))

    def test_quoted_values_are_parsed_whole(self) -> None:
        parsed = parse_subject_names('CN="A, ""B"" + C", O=Plain Name, C=US')
        self.assertEqual(parsed, {"CN": ['A, "B" + C'], "O": ["Plain Name"], "C": ["US"]})

    def test_signature_query_reads_the_exact_file(self) -> None:
        # -FilePath expands wildcards, so setup[1].exe could report setup1.exe.
        source = inspect.getsource(edge_install._authenticode)
        self.assertIn("-LiteralPath", source)
        self.assertNotIn("-FilePath", source)


class PackageTests(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = Path(self._dir.name)

    def test_msi_property_table_decides_the_product(self) -> None:
        cases = [
            ("BIG-IP Edge Client", "F5, Inc.", True),
            ("BIG-IP Edge Client", "F5 Networks, Inc.", True),
            ("BIG-IP Component Installer", "F5, Inc.", False),
            ("BIG-IP Edge Client Components", "F5, Inc.", False),
            ("BIG-IP Edge Client", "Other Company", False),
        ]
        for index, (name, maker, allowed) in enumerate(cases):
            path = make_msi(self.root / f"p{index}.msi", {"ProductName": name, "Manufacturer": maker})
            with self.subTest(name=name, maker=maker):
                self.assertEqual(
                    read_msi_properties(path, ("ProductName", "Manufacturer")),
                    {"ProductName": name, "Manufacturer": maker},
                )
                self.assertEqual(edge_client_package_problem(path) == "", allowed)

    def test_unreadable_msi_is_not_a_package(self) -> None:
        path = self.root / "broken.msi"
        path.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"BIG-IP Edge Client" * 40)
        self.assertEqual(read_msi_properties(path, ("ProductName",)), {})
        self.assertTrue(edge_client_package_problem(path))

    def test_exe_version_information_decides_the_product(self) -> None:
        path = make_exe(self.root / "setup.exe", b"F5 BIG-IP Edge Client Installer")
        edge = EDGE_EXE["ProductName"]
        cases = [
            (EDGE_EXE, True),
            ({"ProductName": edge, "FileDescription": "F5 Networks BIG-IP Edge Client\u2122 Installer"}, True),
            # Values used by other programs that F5 signs
            ({"ProductName": edge, "FileDescription": "F5 Components Troubleshooting"}, False),
            ({"ProductName": edge, "FileDescription": "F5 BIG-IP Edge Client\u2122"}, False),
            ({"ProductName": edge, "FileDescription": "F5 VPN Client command line interface"}, False),
            ({"ProductName": "7-Zip", "FileDescription": "7z Setup SFX"}, False),
            ({}, False),
        ]
        for values, allowed in cases:
            with self.subTest(values=values):
                with mock.patch.object(edge_install, "read_version_strings", return_value=values):
                    self.assertEqual(edge_client_package_problem(path) == "", allowed)

    def test_version_reader_works_on_a_real_program(self) -> None:
        system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "msiexec.exe"
        if not system.is_file():
            self.skipTest("msiexec.exe not found")
        values = edge_install.read_version_strings(system, ("ProductName", "FileDescription"))
        self.assertTrue(values.get("ProductName"))
        self.assertTrue(edge_client_package_problem(system))


class ApprovalFlowTests(unittest.TestCase):
    """The reinstall, direct removal, and launch paths use the real gate."""

    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = Path(self._dir.name)
        self.addCleanup(set_pending_installer, None)
        self.hashes: dict[str, str] = {}
        for target in (
            mock.patch("app.edge_install.try_begin_job", return_value=(True, "")),
            mock.patch("app.edge_install.end_job"),
            mock.patch("app.install_diagnostics.read_security_event_xml", return_value=("", False)),
            mock.patch(
                "app.config.load_config",
                side_effect=lambda: SimpleNamespace(
                    approved_installer_sha256=self.hashes, expected_signer="F5, Inc."
                ),
            ),
        ):
            target.start()
            self.addCleanup(target.stop)

    def _paths(self, path: Path, status: str, subject: str) -> tuple[bool, bool, bool, list[str]]:
        """Return whether reinstall removed, direct removal started, and launch started."""
        logs: list[str] = []
        with mock.patch.object(edge_install, "_authenticode", return_value=(status, subject, "", "")):
            set_pending_installer(path)
            with mock.patch.object(
                actions, "remove_edge_client", return_value=actions.ActionResult(False, "stop")
            ) as remove:
                actions.reinstall_edge_client(logs.append)
            set_pending_installer(path)
            with mock.patch.object(actions, "_prepare_f5wininfo", return_value=None) as prepare:
                actions.remove_edge_client(logs.append)
            with (
                mock.patch("app.edge_install.wait_windows_installer_idle", return_value=(True, "")),
                mock.patch("app.actions.subprocess.Popen", side_effect=OSError("stop")) as popen,
            ):
                actions.launch_verified_installer(logs.append, path)
        return remove.called, prepare.called, popen.called, logs

    def test_other_f5_product_cannot_remove_the_installed_client(self) -> None:
        path = make_msi(
            self.root / "BIGIPEdgeClient.msi",
            {"ProductName": "BIG-IP Component Installer", "Manufacturer": "F5, Inc."},
        )
        removed, direct, launched, logs = self._paths(path, "Valid", F5_SUBJECT)
        self.assertEqual((removed, direct, launched), (False, False, False))
        self.assertTrue(any("Edge Client 설치 패키지가 아닙니다" in line for line in logs))

    def test_other_f5_executable_cannot_remove_the_installed_client(self) -> None:
        path = make_exe(self.root / "BIGIPEdgeClient.exe", b"BIG-IP Edge Client")
        values = {**EDGE_EXE, "FileDescription": "F5 Components Troubleshooting"}
        with mock.patch.object(edge_install, "read_version_strings", return_value=values):
            removed, direct, launched, _logs = self._paths(path, "Valid", F5_SUBJECT)
        self.assertEqual((removed, direct, launched), (False, False, False))

    def test_similar_signer_cannot_remove_the_installed_client(self) -> None:
        path = make_msi(
            self.root / "edge.msi", {"ProductName": "BIG-IP Edge Client", "Manufacturer": "F5, Inc."}
        )
        subject = 'CN="Not F5, Inc.", O="Not F5, Inc.", C=US'
        removed, direct, launched, _logs = self._paths(path, "Valid", subject)
        self.assertEqual((removed, direct, launched), (False, False, False))

    def test_invalid_signature_status_is_rejected(self) -> None:
        path = make_msi(
            self.root / "edge.msi", {"ProductName": "BIG-IP Edge Client", "Manufacturer": "F5, Inc."}
        )
        for status in ("HashMismatch", "UnknownError", "NotTrusted", "Revoked", ""):
            with self.subTest(status=status):
                removed, direct, launched, _logs = self._paths(path, status, F5_SUBJECT)
                self.assertEqual((removed, direct, launched), (False, False, False))

    def test_signed_edge_client_package_is_accepted(self) -> None:
        path = make_msi(
            self.root / "edge.msi", {"ProductName": "BIG-IP Edge Client", "Manufacturer": "F5, Inc."}
        )
        removed, direct, launched, logs = self._paths(path, "Valid", F5_SUBJECT)
        self.assertEqual((removed, direct, launched), (True, True, True))
        self.assertTrue(any("승인 확인 완료" in line for line in logs))
        self.assertFalse(any("필수 조건이 아님" in line or "참고용" in line for line in logs))

    def test_unsigned_customer_package_needs_its_exact_hash(self) -> None:
        path = make_exe(self.root / "Customer.exe", b"customer")
        removed, direct, launched, logs = self._paths(path, "NotSigned", "")
        self.assertEqual((removed, direct, launched), (False, False, False))
        self.assertTrue(any("승인된 해시가 등록된 경우에만" in line for line in logs))

        self.hashes["customer"] = edge_install.sha256_file(path)
        self.assertEqual(self._paths(path, "NotSigned", "")[:3], (True, True, True))

        other = make_exe(self.root / "Changed.exe", b"customer-changed")
        self.assertEqual(self._paths(other, "NotSigned", "")[:3], (False, False, False))

    def test_diagnosis_reports_unapproved_not_damaged(self) -> None:
        path = make_exe(self.root / "Customer.exe", b"customer")
        set_pending_installer(path)
        with mock.patch.object(edge_install, "_authenticode", return_value=("NotSigned", "", "", "")):
            verified = verify_installer_file(path, include_signature_info=True)
            result = diagnose.check_installer_file_health()
            block = install_diagnostics.selected_installer_block(path)
        self.assertFalse(verified.ok)
        self.assertEqual(result.facts.get("installer_file"), "unapproved")
        self.assertIn("승인된 해시", block)

    def test_approval_function_agrees_with_the_gate(self) -> None:
        path = make_exe(self.root / "setup.exe")
        with mock.patch.object(edge_install, "read_version_strings", return_value=EDGE_EXE):
            self.assertEqual(
                installer_approval_problem(path, signature_status="Valid", signer=F5_SUBJECT), ""
            )
            self.assertTrue(
                installer_approval_problem(path, signature_status="Valid", signer="CN=F5, Inc.")
            )


if __name__ == "__main__":
    unittest.main()
