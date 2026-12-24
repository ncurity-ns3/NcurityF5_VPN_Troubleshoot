"""Release contents: required resources are included, everything else stays out."""

from __future__ import annotations

import ast
import importlib.util
import json
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from scripts import release_resources as rel

ROOT = Path(__file__).resolve().parent.parent
HAS_PYINSTALLER = importlib.util.find_spec("PyInstaller") is not None


def _string_literals(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    return {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)}


class SourceTests(unittest.TestCase):
    def test_repository_passes(self) -> None:
        self.assertEqual(rel.check_source(ROOT), [])

    def test_every_resource_named_by_the_app_is_released(self) -> None:
        literals: set[str] = set()
        for path in [ROOT / "main.py", *(ROOT / "app").rglob("*.py")]:
            literals |= _string_literals(path)
        named = {
            path.relative_to(ROOT / "resources").as_posix()
            for path in (ROOT / "resources").rglob("*")
            if path.is_file() and (path.name in literals or (path.suffix == ".cer" and path.stem in literals))
        }
        self.assertEqual(named, set(rel.RELEASE_FILES))

    def test_bundled_certificates_match_the_pinned_specs(self) -> None:
        import hashlib

        from app.actions import CERT_SPECS

        for stem, _store, _label, sha256, *_rest in CERT_SPECS:
            self.assertIn(f"certs/{stem}.cer", rel.RELEASE_FILES)
            data = (ROOT / "resources" / "certs" / f"{stem}.cer").read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest().upper(), sha256.upper())

    def test_old_batch_script_is_outside_resources_and_unreferenced(self) -> None:
        self.assertTrue((ROOT / "legacy" / "VPN_Troubleshooting.bat").is_file())
        self.assertEqual(list((ROOT / "resources").rglob("*.bat")), [])
        for path in [ROOT / "main.py", *(ROOT / "app").rglob("*.py")]:
            self.assertFalse(
                [text for text in _string_literals(path) if text.strip().lower().endswith("vpn_troubleshooting.bat")],
                path,
            )

    def test_missing_damaged_and_script_resources_are_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in rel.RELEASE_FILES:
                target = root / "resources" / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / "resources" / name, target)
            shutil.copy2(ROOT / "build_exe.bat", root / "build_exe.bat")
            self.assertEqual(rel.check_source(root), [])

            for name in rel.RELEASE_FILES:
                target = root / "resources" / name
                data = target.read_bytes()
                target.unlink()
                self.assertTrue(any(name in item for item in rel.check_source(root)), name)
                target.write_bytes(b"")
                self.assertTrue(any(name in item for item in rel.check_source(root)), name)
                target.write_bytes(data)

            (root / "resources" / "config.json").write_text("{", encoding="utf-8")
            (root / "resources" / "tools" / "repair.bat").write_text("echo", encoding="utf-8")
            text = "\n".join(rel.check_source(root))
            self.assertIn("config.json", text)
            self.assertIn("repair.bat", text)


class BuildScriptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.script = (ROOT / "build_exe.bat").read_text(encoding="utf-8")

    def test_whole_folder_is_rejected(self) -> None:
        for line in ('--add-data "resources;resources"', '--add-data="resources\\installers;resources\\installers"'):
            with self.subTest(line=line):
                self.assertTrue(rel.check_build_script(self.script + "\n" + line))

    def test_missing_line_is_rejected(self) -> None:
        for name in rel.RELEASE_FILES:
            kept = [line for line in self.script.splitlines() if name.replace("/", "\\") + ";" not in line]
            with self.subTest(name=name):
                self.assertTrue(any(name in item for item in rel.check_build_script("\n".join(kept))))

    def test_each_check_stops_the_build(self) -> None:
        lines = [line.strip() for line in self.script.splitlines()]
        for command in ("source", "exe ", "package "):
            index = next(i for i, line in enumerate(lines) if f"release_resources.py {command}" in line)
            self.assertEqual(lines[index + 1], "if errorlevel 1 exit /b 1")
        self.assertLess(
            next(i for i, line in enumerate(lines) if "release_resources.py exe" in line),
            next(i for i, line in enumerate(lines) if line.startswith("copy ")),
        )


# One made-up value for each setting that must stay at its public default.
CUSTOMER_VALUES = {
    "vpn_fqdn": "vpn.customer.example.test",
    "tunnel_mode": "split",
    "internet_allowed_on_vpn": False,
    "internal_test_hosts": ["intranet.customer.example.test"],
    "approved_client_version_prefix": "71",
    "expected_signer": "Customer Inc.",
    "approved_installer_names": ["Customer.exe"],
    "approved_installer_name_prefixes": ["Customer"],
    "approved_installer_sha256": {"Customer.exe": "0" * 64},
}


def _config(**changes: object) -> bytes:
    public = {**rel.PUBLIC_CONFIG, "_comment": rel.PUBLIC_COMMENT}
    return json.dumps({**public, **changes}, ensure_ascii=False).encode("utf-8")


class PublicConfigTests(unittest.TestCase):
    def test_repository_config_is_public(self) -> None:
        self.assertEqual(rel.config_problems((ROOT / "resources" / "config.json").read_bytes()), [])

    def test_every_app_setting_has_a_public_value(self) -> None:
        from dataclasses import asdict

        from app.config import AppConfig

        self.assertEqual(rel.PUBLIC_CONFIG, asdict(AppConfig()))
        self.assertEqual(set(CUSTOMER_VALUES), set(rel.PUBLIC_CONFIG))

    def test_each_customer_value_is_rejected_without_printing_it(self) -> None:
        for name, value in CUSTOMER_VALUES.items():
            with self.subTest(name=name):
                problems = rel.config_problems(_config(**{name: value}))
                self.assertEqual(problems, [f"config.json: 공개 배포 기본값이 아님: {name}"])

    def test_unexpected_contents_are_rejected(self) -> None:
        missing = {name: value for name, value in json.loads(_config()).items() if name != "vpn_fqdn"}
        cases = {
            "unknown key": _config(dns_server="192.0.2.1"),
            "missing key": json.dumps(missing).encode(),
            "wrong type": _config(internal_test_hosts=""),
            "blank text": _config(vpn_fqdn=" "),
            "hidden by a repeated key": b'{"vpn_fqdn": "vpn.customer.example.test", ' + _config()[1:],
            "not json": b"{",
            "not an object": b"[]",
            "not text": b"\xff\xfe\x00",
        }
        for name, data in cases.items():
            with self.subTest(name=name):
                problems = rel.config_problems(data)
                self.assertTrue(problems)
                self.assertNotIn("customer", "".join(problems))

    def test_comment_must_be_the_public_text(self) -> None:
        public = rel.PUBLIC_COMMENT
        no_comment = {name: value for name, value in json.loads(_config()).items() if name != "_comment"}
        cases = {
            "host": public + " vpn.customer.example.test",
            "ipv4": public + " 192.0.2.1",
            "ipv6": public + " 2001:db8::10",
            "short ipv6": public + " fe80::1",
            "user id": public + " customer01",
            "name": public + " 홍길동",
            "mail": public + " user@example.test",
            "hash": public + " " + "a1" * 32,
            "one character": public + "x",
            "space": public + " ",
            "shorter": public[:-1],
            "other text": "고객사용 설정",
            "empty": "",
            "list": [public],
            "null": None,
        }
        self.assertEqual(rel.config_problems(_config()), [])
        for name, comment in cases.items():
            with self.subTest(name=name):
                self.assertEqual(
                    rel.config_problems(_config(_comment=comment)), ["config.json: 공개 기본 문구가 아님: _comment"]
                )
        self.assertEqual(len(rel.config_problems(json.dumps(no_comment).encode())), 1)

    def test_changed_comment_is_found_in_the_exe_and_the_package(self) -> None:
        if not HAS_PYINSTALLER:
            self.skipTest("PyInstaller is not installed")
        data = _config(_comment=rel.PUBLIC_COMMENT + " 2001:db8::10")
        names = [name for name in rel.RELEASE_FILES if name != "config.json"]
        with _exe_folder() as tmp:
            archive = _archive(Path(tmp), names, {"resources/config.json": data})
            self.assertIn("EXE의 config.json: 공개 기본 문구가 아님: _comment", rel.check_exe(archive))

    def test_source_check_stops_on_a_customer_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copy2(ROOT / "build_exe.bat", root / "build_exe.bat")
            for name in rel.RELEASE_FILES:
                target = root / "resources" / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / "resources" / name, target)
            (root / "resources" / "config.json").write_bytes(_config(vpn_fqdn="vpn.customer.example.test"))
            self.assertEqual(rel.check_source(root), ["config.json: 공개 배포 기본값이 아님: vpn_fqdn"])


class SpecTests(unittest.TestCase):
    def _spec(self, datas: object, tail: str = "") -> str:
        return f"a = Analysis(['main.py'], binaries=[], datas={datas!r})\npyz = PYZ(a.pure)\n{tail}"

    def _listed(self) -> list[tuple[str, str]]:
        return [(f"resources/{name}".replace("/", "\\"), "resources") for name in rel.RELEASE_FILES]

    def test_spec_written_by_the_build_passes(self) -> None:
        self.assertEqual(rel.check_spec(self._spec(self._listed(), "exe = EXE(pyz, a.scripts, a.datas)\n")), [])

    def test_other_specs_are_rejected(self) -> None:
        listed = self._listed()
        for name, text in {
            "whole folder": self._spec([("resources", "resources")]),
            "extra file": self._spec([*listed, ("resources\\installers\\Customer.exe", "resources")]),
            "missing file": self._spec(listed[1:]),
            "tree": self._spec(listed, "a.datas += Tree('resources')\n"),
            "changed list": self._spec(listed, "a.datas = a.datas + extra\n"),
            "computed": "a = Analysis(['main.py'], datas=collect())",
            "broken": "a = Analysis(",
        }.items():
            with self.subTest(name=name):
                self.assertTrue(rel.check_spec(text))


class BundleNameTests(unittest.TestCase):
    def test_files_that_must_not_ship(self) -> None:
        for name in (
            "resources\\installers\\BIGIPEdgeClient_v7274.exe",
            "resources\\tools\\VPN_Troubleshooting.bat",
            "legacy\\VPN_Troubleshooting.bat",
            "resources\\tools\\Setup.EXE",
            "customer.msi",
            "tests\\test_health.py",
            "fault_sim_result.txt",
            "resources\\guide\\~$guide.pdf",
            "resources\\diag.log",
            "config.json",
            "resources\\customer\\config.json",
            "F5 VPN\\config.f5c",
        ):
            with self.subTest(name=name):
                self.assertTrue(rel.bundle_name_problem(name))

    def test_runtime_files_are_allowed(self) -> None:
        for name in ("python314.dll", "PyQt6\\QtCore.pyd", "PYZ.pyz", "main", "base_library.zip",
                     "resources\\tools\\f5wininfo.exe"):
            with self.subTest(name=name):
                self.assertEqual(rel.bundle_name_problem(name), "")


def _exe_folder() -> tempfile.TemporaryDirectory:
    """A virus scanner can hold a new .exe open for a moment after the test."""
    return tempfile.TemporaryDirectory(ignore_cleanup_errors=True)


def _archive(folder: Path, names: list[str], extra: dict[str, bytes] | None = None) -> Path:
    """A real PyInstaller archive file. No exe is built."""
    from PyInstaller.archive.writers import CArchiveWriter

    entries = [(f"resources/{name}", str(ROOT / "resources" / name), True, "b") for name in names]
    for index, (name, data) in enumerate((extra or {}).items()):
        source = folder / f"extra{index}"
        source.write_bytes(data)
        entries.append((name, str(source), True, "b"))
    target = folder / "sample.pkg"
    CArchiveWriter(str(target), entries, "python314.dll")
    return target


@unittest.skipUnless(HAS_PYINSTALLER, "PyInstaller is not installed")
class ExeContentTests(unittest.TestCase):
    def test_exact_contents_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = _archive(Path(tmp), list(rel.RELEASE_FILES))
            self.assertEqual(rel.check_exe(archive), [])

    def test_missing_extra_and_changed_files_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = _archive(
                Path(tmp),
                [name for name in rel.RELEASE_FILES if name not in ("tools/f5wininfo.exe", "config.json")],
                {
                    "resources/config.json": b"{}",
                    "resources/installers/Customer.exe": b"MZ",
                    "resources/tools/VPN_Troubleshooting.bat": b"echo",
                    "resources/branding/unused.png": b"x",
                },
            )
            text = "\n".join(rel.check_exe(archive))
        self.assertIn("필수 리소스 없음: tools/f5wininfo.exe", text)
        self.assertIn("원본과 다름: config.json", text)
        for name in ("Customer.exe", "VPN_Troubleshooting.bat", "unused.png"):
            self.assertIn(name, text)

    def test_customer_config_is_found_even_when_the_source_has_it_too(self) -> None:
        data = _config(internal_test_hosts=["intranet.customer.example.test"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            shutil.copytree(ROOT / "resources", root / "resources", ignore=shutil.ignore_patterns("installers"))
            (root / "resources" / "config.json").write_bytes(data)
            names = [name for name in rel.RELEASE_FILES if name != "config.json"]
            archive = _archive(Path(tmp), names, {"resources/config.json": data})
            self.assertEqual(
                rel.check_exe(archive, root), ["EXE의 config.json: 공개 배포 기본값이 아님: internal_test_hosts"]
            )

    def test_unreadable_exe_is_a_problem(self) -> None:
        with _exe_folder() as tmp:
            target = Path(tmp) / "broken.exe"
            target.write_bytes(b"MZ")
            self.assertEqual(len(rel.check_exe(target)), 1)


@unittest.skipUnless(HAS_PYINSTALLER, "PyInstaller is not installed")
class PackageTests(unittest.TestCase):
    def setUp(self) -> None:
        # A virus scanner locks new .exe files for a moment, which breaks the
        # overwrite below. The checks do not depend on the suffix.
        name = mock.patch.object(rel, "EXE_NAME", "release.bin")
        name.start()
        self.addCleanup(name.stop)

    def _dist(self, root: Path, config: bytes | None = None) -> Path:
        folder = root / rel.RELEASE_DIR_NAME
        folder.mkdir()
        with tempfile.TemporaryDirectory() as tmp:
            names = [name for name in rel.RELEASE_FILES if config is None or name != "config.json"]
            built = _archive(Path(tmp), names, {"resources/config.json": config} if config else None).read_bytes()
        for target in (root / rel.EXE_NAME, folder / rel.EXE_NAME):
            target.write_bytes(built)
        with zipfile.ZipFile(root / rel.ZIP_NAME, "w") as bundle:
            bundle.write(root / rel.EXE_NAME, rel.EXE_NAME)
        return folder

    def test_only_the_exe_is_accepted(self) -> None:
        with _exe_folder() as tmp:
            root = Path(tmp)
            folder = self._dist(root)
            self.assertEqual(rel.check_package(root), [])
            (folder / "BIGIPEdgeClient.exe").write_bytes(b"MZ")
            with zipfile.ZipFile(root / rel.ZIP_NAME, "a") as bundle:
                bundle.writestr("BIGIPEdgeClient.exe", b"MZ")
            self.assertEqual(len(rel.check_package(root)), 2)

    def test_customer_config_is_found_in_the_folder_and_the_zip(self) -> None:
        with _exe_folder() as tmp:
            root = Path(tmp)
            self._dist(root, _config(vpn_fqdn="vpn.customer.example.test"))
            problems = [item for item in rel.check_package(root) if "vpn_fqdn" in item]
        self.assertEqual([item.partition(":")[0] for item in problems], ["배포 폴더", "ZIP"])

    def test_stale_copy_is_rejected(self) -> None:
        with _exe_folder() as tmp:
            root = Path(tmp)
            self._dist(root)
            (root / rel.EXE_NAME).write_bytes(b"MZ-newer")
            self.assertEqual(len(rel.check_package(root)), 2)


if __name__ == "__main__":
    unittest.main()
