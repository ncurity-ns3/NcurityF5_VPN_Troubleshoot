"""Release contents: required resources are included, everything else stays out."""

from __future__ import annotations

import ast
import importlib.util
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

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
        ):
            with self.subTest(name=name):
                self.assertTrue(rel.bundle_name_problem(name))

    def test_runtime_files_are_allowed(self) -> None:
        for name in ("python314.dll", "PyQt6\\QtCore.pyd", "PYZ.pyz", "main", "base_library.zip",
                     "resources\\tools\\f5wininfo.exe"):
            with self.subTest(name=name):
                self.assertEqual(rel.bundle_name_problem(name), "")


@unittest.skipUnless(HAS_PYINSTALLER, "PyInstaller is not installed")
class ExeContentTests(unittest.TestCase):
    """Uses a real PyInstaller archive file. No exe is built."""

    def _archive(self, folder: Path, names: list[str], extra: dict[str, bytes] | None = None) -> Path:
        from PyInstaller.archive.writers import CArchiveWriter

        entries = [(f"resources/{name}", str(ROOT / "resources" / name), True, "b") for name in names]
        for index, (name, data) in enumerate((extra or {}).items()):
            source = folder / f"extra{index}"
            source.write_bytes(data)
            entries.append((name, str(source), True, "b"))
        target = folder / "sample.pkg"
        CArchiveWriter(str(target), entries, "python314.dll")
        return target

    def test_exact_contents_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = self._archive(Path(tmp), list(rel.RELEASE_FILES))
            self.assertEqual(rel.check_exe(archive), [])

    def test_missing_extra_and_changed_files_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = self._archive(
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


class PackageTests(unittest.TestCase):
    def _dist(self, root: Path) -> Path:
        folder = root / rel.RELEASE_DIR_NAME
        folder.mkdir()
        for target in (root / rel.EXE_NAME, folder / rel.EXE_NAME):
            target.write_bytes(b"MZ-new")
        with zipfile.ZipFile(root / rel.ZIP_NAME, "w") as bundle:
            bundle.write(root / rel.EXE_NAME, rel.EXE_NAME)
        return folder

    def test_only_the_exe_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = self._dist(root)
            self.assertEqual(rel.check_package(root), [])
            (folder / "BIGIPEdgeClient.exe").write_bytes(b"MZ")
            with zipfile.ZipFile(root / rel.ZIP_NAME, "a") as bundle:
                bundle.writestr("BIGIPEdgeClient.exe", b"MZ")
            self.assertEqual(len(rel.check_package(root)), 2)

    def test_stale_copy_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._dist(root)
            (root / rel.EXE_NAME).write_bytes(b"MZ-newer")
            self.assertEqual(len(rel.check_package(root)), 2)


if __name__ == "__main__":
    unittest.main()
