"""Endpoint Inspection / Browser VPN component detail (read-only).

Endpoint paths are aligned with app.f5_components modern + legacy detection.
"""

from __future__ import annotations

import os
import winreg
from pathlib import Path
from typing import Callable

from app.health import _service_info
from app.paths import troubleshoot_dir
from app.winproc import run_silent

LogFn = Callable[[str], None]

_PF_X86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
_PF_X64 = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
_DOWNLOADED = Path(r"C:\Windows\Downloaded Program Files")


def _decode(data: bytes | None) -> str:
    if not data:
        return ""
    for enc in ("cp949", "utf-8"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _endpoint_search_roots() -> list[tuple[str, Path]]:
    """Modern Downloaded Program Files + legacy Endpoint Inspector / Host Checker paths."""
    roots: list[tuple[str, Path]] = [
        ("현대 설치 (Downloaded Program Files)", _DOWNLOADED),
        ("레거시 Endpoint Inspector (x86)", _PF_X86 / "F5 Networks" / "Endpoint Inspector"),
        ("레거시 Endpoint Inspector (x64)", _PF_X64 / "F5 Networks" / "Endpoint Inspector"),
        ("레거시 Host Checker (x86)", _PF_X86 / "F5 Networks" / "Host Checker"),
        ("레거시 Host Checker (x64)", _PF_X64 / "F5 Networks" / "Host Checker"),
    ]
    return roots


_ENDPOINT_MODERN_FILES = (
    "f5InspectionHost.dll",
    "f5epi.exe",
    "f5certchk.dll",
    "Win32SystemCheck.dll",
    "cachecleaner.exe",
    "f5OesisInspectorCom4.dll",
    "libwaapi.dll",
)


def collect_endpoint_detail(log: LogFn | None = None) -> Path:
    def _log(m: str) -> None:
        if log:
            log(m)

    _log("Endpoint Inspection 관련 구성을 수집합니다…")
    lines = [
        "===== Endpoint Inspection 상세 =====",
        "※ 서버 정책 실패를 PC만으로 확정하지 않습니다.",
        "※ 경로 검사는 F5 구성 요소 검사(f5_components)와 동일한 현대/레거시 경로를 사용합니다.",
        "",
    ]

    # Prefer shared component probe when available
    try:
        from app.f5_components import _check_endpoint_security, _check_opswat

        ep = _check_endpoint_security()
        ops = _check_opswat()
        lines.append("--- F5 구성 요소 검사 결과 (공유 로직) ---")
        lines.append(f"Endpoint Security: {ep.status} / present={ep.present}")
        lines.append(f"  경로: {ep.path or '(없음)'}")
        lines.append(f"  근거: {ep.reason}")
        lines.append(f"OPSWAT Integration: {ops.status} / present={ops.present}")
        lines.append(f"  경로: {ops.path or '(없음)'}")
        lines.append(f"  근거: {ops.reason}")
        lines.append("")
    except Exception as exc:  # noqa: BLE001
        lines.append(f"(공유 구성 요소 검사 호출 실패: {exc})")
        lines.append("")

    for label, root in _endpoint_search_roots():
        exists = root.exists()
        lines.append(f"경로[{label}]: {root} — {'있음' if exists else '없음'}")
        if not exists:
            continue
        if root == _DOWNLOADED:
            found = [root / name for name in _ENDPOINT_MODERN_FILES if (root / name).is_file()]
            if found:
                for f in found:
                    lines.append(f"  파일: {f.name}")
            else:
                lines.append("  (현대 Endpoint/OPSWAT 관련 파일 없음)")
            continue
        if root.is_dir():
            try:
                exes = sorted(root.glob("*.exe"))[:20]
                dlls = sorted(root.glob("*.dll"))[:20]
                for e in exes:
                    lines.append(f"  exe: {e.name}")
                for d in dlls[:10]:
                    lines.append(f"  dll: {d.name}")
                if not exes and not dlls:
                    lines.append("  (exe/dll 없음)")
            except OSError as exc:
                lines.append(f"  탐색 실패: {exc}")

    for svc in (
        "F5 Networks Component Installer",
        "F5PrelogonHelperService64",
        "F5TrafficSrv",
    ):
        st, start = _service_info(svc)
        lines.append(f"서비스 {svc}: {st}/{start or '?'}")

    out = troubleshoot_dir() / "03_F5"
    out.mkdir(parents=True, exist_ok=True)
    path = out / "endpoint_inspection_detail.txt"
    from app.user_info import write_masked_text

    write_masked_text(path, "\n".join(lines))
    _log(f"저장: {path}")
    return path


def collect_browser_vpn_detail(log: LogFn | None = None) -> Path:
    def _log(m: str) -> None:
        if log:
            log(m)

    _log("브라우저 VPN / Helper 관련 구성을 수집합니다…")
    lines = [
        "===== 브라우저 VPN / Helper 상세 =====",
        "",
    ]
    helpers = [
        _PF_X86 / "F5 Networks" / "SSO",
        _PF_X86 / "F5 Networks" / "Edge Client",
        _PF_X64 / "F5 Networks" / "Edge Client",
        _DOWNLOADED / "f5vpn.exe",
        _DOWNLOADED / "TunnelServer.exe",
    ]
    for p in helpers:
        lines.append(f"{p}: {'있음' if p.exists() else '없음'}")

    # URL protocol handlers (common F5)
    for proto in ("f5-vpn", "f5-rdc", "f5-epi"):
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, proto) as key:
                val, _ = winreg.QueryValueEx(key, None)
                lines.append(f"프로토콜 {proto}: 등록됨 ({val})")
        except OSError:
            lines.append(f"프로토콜 {proto}: 미등록")

    # Default browser (UserChoice)
    try:
        path = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            prog, _ = winreg.QueryValueEx(key, "ProgId")
            lines.append(f"기본 HTTPS 연결 프로그램(ProgId): {prog}")
    except OSError:
        lines.append("기본 브라우저 ProgId: 확인 불가")

    try:
        r = run_silent(
            ["reg", "query", r"HKLM\SOFTWARE\F5 Networks", "/s"],
            timeout=20,
        )
        body = _decode(r.stdout)
        if body.strip():
            lines.append("")
            lines.append("--- HKLM\\SOFTWARE\\F5 Networks (발췌) ---")
            lines.append(body[:6000])
    except Exception:  # noqa: BLE001
        pass

    out = troubleshoot_dir() / "03_F5"
    out.mkdir(parents=True, exist_ok=True)
    path = out / "browser_vpn_detail.txt"
    from app.user_info import write_masked_text

    write_masked_text(path, "\n".join(lines))
    _log(f"저장: {path}")
    return path
