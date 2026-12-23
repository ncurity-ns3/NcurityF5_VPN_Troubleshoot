"""Check which resources go into the release, before and after a build.

python scripts/release_resources.py source           source files and build_exe.bat
python scripts/release_resources.py exe <file.exe>   contents of a built onefile exe
python scripts/release_resources.py package <dist>   release folder and ZIP

Every command only reads files. The exit code is 1 when a problem is found.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXE_NAME = "F5_SSL_VPN_Troubleshoot.exe"
RELEASE_DIR_NAME = "F5_SSL_VPN_Troubleshoot_Release"
ZIP_NAME = "F5_SSL_VPN_Troubleshoot_Tool.zip"

# Every resource the app opens. Paths are relative to resources/.
RELEASE_FILES: tuple[str, ...] = (
    "config.json",
    "branding/app_icon.ico",
    "branding/app_icon.png",
    "certs/sectigo_public_code_signing_ca_ev_r36.cer",
    "certs/sectigo_public_code_signing_root_r46.cer",
    "guide/SW_VPN_User_Issue_Guide_v1.pdf",
    "icons/calendar.svg",
    "icons/check_white.svg",
    "icons/chevron_down.svg",
    "tools/f5wininfo.exe",
)

_MAGIC = {".exe": b"MZ", ".pdf": b"%PDF", ".png": b"\x89PNG", ".ico": b"\x00\x00\x01\x00", ".cer": b"\x30\x82"}
_SCRIPT_SUFFIXES = {".bat", ".cmd", ".ps1", ".vbs"}
_FORBIDDEN_SUFFIXES = _SCRIPT_SUFFIXES | {
    ".msi", ".msp", ".zip", ".7z", ".log", ".tmp", ".bak", ".old", ".evtx", ".dmp",
}
_FORBIDDEN_FOLDERS = {"tests", "test", "legacy", "installers", "__pycache__", ".pytest_cache", "build", "dist"}
_ALLOWED_EXES = {"resources/tools/f5wininfo.exe"}
# Standard library archive that PyInstaller always adds.
_ALLOWED_NAMES = {"base_library.zip"}
_FORBIDDEN_MODULES = {"tests", "scripts", "pytest", "_pytest"}
_ADD_DATA = re.compile(r'--add-data(?:\s+|=)"([^"]+)"', re.IGNORECASE)


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def bundle_name_problem(name: str) -> str:
    """Why this bundled file must not be released, or an empty string."""
    path = name.replace("\\", "/").strip("/").lower()
    if path in _ALLOWED_NAMES:
        return ""
    parts = path.split("/")
    suffix = Path(path).suffix
    if suffix in _FORBIDDEN_SUFFIXES:
        return f"배포할 수 없는 형식({suffix})"
    if suffix == ".exe" and path not in _ALLOWED_EXES:
        return "승인되지 않은 실행 파일"
    if _FORBIDDEN_FOLDERS & set(parts[:-1]):
        return "테스트·임시·설치 파일 폴더의 파일"
    if parts[-1].startswith(("~$", "test_", "fault_sim_result")):
        return "테스트 또는 임시 파일"
    return ""


def parse_add_data(script: str) -> list[tuple[str, str]]:
    """(source, destination) of each --add-data option, with forward slashes."""
    lines = [
        line for line in script.splitlines()
        if not re.match(r"\s*(?:@?rem\b|::)", line, re.IGNORECASE)
    ]
    pairs = []
    for value in _ADD_DATA.findall("\n".join(lines)):
        source, _sep, dest = value.replace("\\", "/").rpartition(";")
        pairs.append((source, dest))
    return pairs


def check_build_script(script: str) -> list[str]:
    """The build must name exactly the release files, one by one."""
    problems = []
    expected = {}
    for name in RELEASE_FILES:
        source = f"resources/{name}"
        expected[source] = source.rpartition("/")[0]
    seen: set[str] = set()
    for source, dest in parse_add_data(script):
        if source not in expected:
            problems.append(f"build_exe.bat: 목록에 없는 항목 포함: {source or dest}")
        elif dest != expected[source]:
            problems.append(f"build_exe.bat: 대상 폴더가 다름: {source} -> {dest}")
        if source in seen:
            problems.append(f"build_exe.bat: 중복 항목: {source}")
        seen.add(source)
    problems += [f"build_exe.bat: 필수 리소스 누락: {name}" for name in expected if name not in seen]
    if re.search(r"--(?:add-binary|collect-data|collect-all)\b", script, re.IGNORECASE):
        problems.append("build_exe.bat: 검증하지 않는 포함 옵션을 사용함")
    return problems


def check_source(root: Path = ROOT) -> list[str]:
    problems = []
    resources = root / "resources"
    for name in RELEASE_FILES:
        path = resources / name
        if not path.is_file():
            problems.append(f"필수 리소스 없음: {name}")
            continue
        data = path.read_bytes()
        if not data:
            problems.append(f"빈 파일: {name}")
        elif not data.startswith(_MAGIC.get(path.suffix, b"")):
            problems.append(f"파일 형식이 확장자와 다름: {name}")
        elif path.suffix == ".json":
            try:
                json.loads(data.decode("utf-8-sig"))
            except ValueError as exc:
                problems.append(f"설정 파일을 읽을 수 없음: {name} ({exc})")
    for path in sorted(resources.rglob("*")):
        if path.is_file() and path.suffix.lower() in _SCRIPT_SUFFIXES:
            problems.append(f"resources에 스크립트가 있음: {path.relative_to(resources).as_posix()}")
    build_script = root / "build_exe.bat"
    if build_script.is_file():
        problems += check_build_script(build_script.read_text(encoding="utf-8", errors="replace"))
    else:
        problems.append("build_exe.bat 없음")
    return problems


def excluded_resources(root: Path = ROOT) -> list[str]:
    """Files under resources/ that stay out of the release."""
    resources = root / "resources"
    names = (path.relative_to(resources).as_posix() for path in resources.rglob("*") if path.is_file())
    return sorted(name for name in names if name not in RELEASE_FILES)


def check_exe(exe: Path, root: Path = ROOT) -> list[str]:
    from PyInstaller.archive.readers import CArchiveReader

    if not exe.is_file():
        return [f"EXE 없음: {exe}"]
    archive = CArchiveReader(str(exe))
    names = {name.replace("\\", "/"): name for name in archive.toc}
    problems = []
    for name in sorted(names):
        reason = bundle_name_problem(name)
        if reason:
            problems.append(f"EXE에 포함되면 안 되는 파일: {name} - {reason}")
        elif name.startswith("resources/") and name.removeprefix("resources/") not in RELEASE_FILES:
            problems.append(f"EXE에 목록에 없는 리소스 포함: {name}")
    if "PYZ.pyz" in archive.toc:
        modules = {name.partition(".")[0] for name in archive.open_embedded_archive("PYZ.pyz").toc}
        problems += [f"EXE에 테스트용 모듈 포함: {name}" for name in sorted(modules & _FORBIDDEN_MODULES)]
    for name in RELEASE_FILES:
        stored = names.get(f"resources/{name}")
        source = root / "resources" / name
        if stored is None:
            problems.append(f"EXE에 필수 리소스 없음: {name}")
        elif not source.is_file() or _digest(archive.extract(stored)) != _digest(source.read_bytes()):
            problems.append(f"EXE의 리소스가 원본과 다름: {name}")
    return problems


def check_package(dist: Path) -> list[str]:
    """The release folder and the ZIP hold the checked exe and nothing else."""
    built = dist / EXE_NAME
    if not built.is_file():
        return [f"EXE 없음: {built}"]
    expected = _digest(built.read_bytes())
    problems = []
    folder = dist / RELEASE_DIR_NAME
    files = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())
    if files != [EXE_NAME]:
        problems.append(f"배포 폴더에는 {EXE_NAME}만 있어야 함: {files}")
    elif _digest((folder / EXE_NAME).read_bytes()) != expected:
        problems.append("배포 폴더의 EXE가 빌드 결과와 다름")
    archive = dist / ZIP_NAME
    if not archive.is_file():
        return [*problems, f"ZIP 없음: {archive}"]
    with zipfile.ZipFile(archive) as bundle:
        members = bundle.namelist()
        if members != [EXE_NAME]:
            problems.append(f"ZIP에는 {EXE_NAME}만 있어야 함: {members}")
        elif _digest(bundle.read(EXE_NAME)) != expected:
            problems.append("ZIP의 EXE가 빌드 결과와 다름")
    return problems


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    if argv == ["source"]:
        problems = check_source()
        for name in excluded_resources():
            print(f"[제외] resources/{name}")
    elif len(argv) == 2 and argv[0] == "exe":
        problems = check_exe(Path(argv[1]))
    elif len(argv) == 2 and argv[0] == "package":
        problems = check_package(Path(argv[1]))
    else:
        print(__doc__)
        return 2
    for problem in problems:
        print(f"[오류] {problem}")
    print("배포 리소스 검사: " + ("실패" if problems else "통과"))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
