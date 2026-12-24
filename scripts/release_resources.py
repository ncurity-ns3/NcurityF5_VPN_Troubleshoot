"""Check which resources go into the release, before and after a build.

python scripts/release_resources.py source           source files and build_exe.bat
python scripts/release_resources.py exe <file.exe>   contents of a built onefile exe
python scripts/release_resources.py package <dist>   release folder and ZIP

python scripts/release_resources.py spec <file.spec>  resources named by a PyInstaller spec

Every command only reads files. The exit code is 1 when a problem is found.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import sys
import tempfile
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

# The public release ships exactly these settings. A customer or company value in
# any of them stops the build. When a default really changes, change it here too.
PUBLIC_CONFIG: dict[str, object] = {
    "vpn_fqdn": "",
    "tunnel_mode": "unknown",
    "internet_allowed_on_vpn": None,
    "internal_test_hosts": [],
    "approved_client_version_prefix": "72",
    "expected_signer": "F5, Inc.",
    "approved_installer_names": [],
    "approved_installer_name_prefixes": [],
    "approved_installer_sha256": {},
}
# Free text could hold an address or a user ID in any form, so the note for the
# reader is fixed as well.
_CONFIG_COMMENT = "_comment"
PUBLIC_COMMENT = (
    "approved_installer_sha256에 등록된 해시와 일치하는 파일은 승인합니다. "
    "무서명 고객사 설치 파일은 이 방법으로만 승인합니다. "
    "그 밖의 파일은 서명이 Valid이고, 인증서의 CN과 O가 모두 expected_signer와 정확히 같고, 파일 정보가 Edge Client 설치 패키지여야 합니다."
)

_MAGIC = {".exe": b"MZ", ".pdf": b"%PDF", ".png": b"\x89PNG", ".ico": b"\x00\x00\x01\x00", ".cer": b"\x30\x82"}
_SCRIPT_SUFFIXES = {".bat", ".cmd", ".ps1", ".vbs"}
_FORBIDDEN_SUFFIXES = _SCRIPT_SUFFIXES | {
    ".msi", ".msp", ".zip", ".7z", ".log", ".tmp", ".bak", ".old", ".evtx", ".dmp", ".f5c",
}
_FORBIDDEN_FOLDERS = {"tests", "test", "legacy", "installers", "__pycache__", ".pytest_cache", "build", "dist"}
_ALLOWED_EXES = {"resources/tools/f5wininfo.exe"}
# Standard library archive that PyInstaller always adds.
_ALLOWED_NAMES = {"base_library.zip"}
_FORBIDDEN_MODULES = {"tests", "scripts", "pytest", "_pytest"}
_ADD_DATA = re.compile(r'--add-data(?:\s+|=)"([^"]+)"', re.IGNORECASE)


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def config_problems(data: bytes) -> list[str]:
    """Settings that differ from the public defaults. Values are never printed."""
    repeated: list[str] = []

    def collect(pairs: list[tuple[str, object]]) -> dict[str, object]:
        names = [name for name, _value in pairs]
        repeated.extend(sorted({name for name in names if names.count(name) > 1}))
        return dict(pairs)

    try:
        config = json.loads(data.decode("utf-8-sig"), object_pairs_hook=collect)
    except ValueError as exc:
        return [f"config.json을 읽을 수 없음 ({type(exc).__name__})"]
    if not isinstance(config, dict):
        return ["config.json 형식이 올바르지 않음"]
    problems = [f"config.json: 중복된 항목: {name}" for name in repeated]
    for name, default in PUBLIC_CONFIG.items():
        if name not in config:
            problems.append(f"config.json: 항목 없음: {name}")
        elif type(config[name]) is not type(default) or config[name] != default:
            problems.append(f"config.json: 공개 배포 기본값이 아님: {name}")
    if config.get(_CONFIG_COMMENT) != PUBLIC_COMMENT:
        problems.append(f"config.json: 공개 기본 문구가 아님: {_CONFIG_COMMENT}")
    unknown = sorted(set(config) - set(PUBLIC_CONFIG) - {_CONFIG_COMMENT})
    problems += [f"config.json: 허용하지 않는 항목: {name}" for name in unknown]
    return problems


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
    if parts[-1] == "config.json" and path != "resources/config.json":
        return "정해진 위치가 아닌 설정 파일"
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
        elif name == "config.json":
            problems += config_problems(data)
    for path in sorted(resources.rglob("*")):
        if path.is_file() and path.suffix.lower() in _SCRIPT_SUFFIXES:
            problems.append(f"resources에 스크립트가 있음: {path.relative_to(resources).as_posix()}")
    build_script = root / "build_exe.bat"
    if build_script.is_file():
        problems += check_build_script(build_script.read_text(encoding="utf-8", errors="replace"))
    else:
        problems.append("build_exe.bat 없음")
    return problems


def check_spec(text: str) -> list[str]:
    """Resources a PyInstaller spec would add beyond the release list."""
    try:
        nodes = list(ast.walk(ast.parse(text)))
        calls = [node for node in nodes if isinstance(node, ast.Call)]
        values = [
            ast.literal_eval(keyword.value)
            for call in calls
            for keyword in call.keywords
            if keyword.arg == "datas" and getattr(call.func, "id", "") == "Analysis"
        ]
        # Tree() or a changed a.datas adds files that the datas list does not show.
        if any(getattr(call.func, "id", "") == "Tree" for call in calls) or any(
            isinstance(node, ast.Attribute) and node.attr == "datas" and not isinstance(node.ctx, ast.Load)
            for node in nodes
        ):
            raise ValueError("indirect data files")
        sources = [str(pair[0]).replace("\\", "/").strip("/") for value in values for pair in value]
    except (SyntaxError, ValueError, TypeError, IndexError):
        return ["포함 목록을 확인할 수 없음"]
    allowed = {f"resources/{name}" for name in RELEASE_FILES}
    problems = [f"목록에 없는 항목 포함: {source}" for source in sources if source not in allowed]
    problems += [f"필수 리소스 누락: {name}" for name in sorted(allowed - set(sources))]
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
    try:
        archive = CArchiveReader(str(exe))
    except Exception as exc:  # noqa: BLE001
        return [f"EXE 내용을 읽을 수 없음: {exe.name} ({type(exc).__name__})"]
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
            continue
        data = archive.extract(stored)
        if not source.is_file() or _digest(data) != _digest(source.read_bytes()):
            problems.append(f"EXE의 리소스가 원본과 다름: {name}")
        if name == "config.json":
            problems += [f"EXE의 {problem}" for problem in config_problems(data)]
    return problems


def check_package(dist: Path, root: Path = ROOT) -> list[str]:
    """The release folder and the ZIP hold the built exe and nothing else.

    The contents of each copy are checked again, so a package made from an exe
    that skipped the earlier checks is found here.
    """
    built = dist / EXE_NAME
    if not built.is_file():
        return [f"EXE 없음: {built}"]
    expected = _digest(built.read_bytes())
    problems = []
    folder = dist / RELEASE_DIR_NAME
    files = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())
    if files != [EXE_NAME]:
        problems.append(f"배포 폴더에는 {EXE_NAME}만 있어야 함: {files}")
    else:
        if _digest((folder / EXE_NAME).read_bytes()) != expected:
            problems.append("배포 폴더의 EXE가 빌드 결과와 다름")
        problems += [f"배포 폴더: {problem}" for problem in check_exe(folder / EXE_NAME, root)]
    archive = dist / ZIP_NAME
    if not archive.is_file():
        return [*problems, f"ZIP 없음: {archive}"]
    with zipfile.ZipFile(archive) as bundle:
        members = bundle.namelist()
        if members != [EXE_NAME]:
            problems.append(f"ZIP에는 {EXE_NAME}만 있어야 함: {members}")
        else:
            data = bundle.read(EXE_NAME)
            if _digest(data) != expected:
                problems.append("ZIP의 EXE가 빌드 결과와 다름")
            # A virus scanner can hold a new .exe open, so use another suffix and do
            # not fail the check when the temporary copy cannot be removed at once.
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                copy = Path(tmp) / "zip_member.bin"
                copy.write_bytes(data)
                problems += [f"ZIP: {problem}" for problem in check_exe(copy, root)]
    return problems


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    if argv == ["source"]:
        problems = check_source()
        for name in excluded_resources():
            print(f"[제외] resources/{name}")
        for spec in sorted(ROOT.glob("*.spec")):
            if check_spec(spec.read_text(encoding="utf-8", errors="replace")):
                print(f"[주의] {spec.name}: 배포하면 안 되는 구성입니다. 이 파일로 직접 빌드하지 마세요.")
    elif len(argv) == 2 and argv[0] == "exe":
        problems = check_exe(Path(argv[1]))
    elif len(argv) == 2 and argv[0] == "spec":
        problems = check_spec(Path(argv[1]).read_text(encoding="utf-8", errors="replace"))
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
