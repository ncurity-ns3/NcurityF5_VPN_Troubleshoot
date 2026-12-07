"""Endpoint Inspection / Browser VPN component detail (read-only)."""

from __future__ import annotations

import winreg
from pathlib import Path
from typing import Callable

from app.health import _service_info
from app.paths import troubleshoot_dir
from app.winproc import run_silent

LogFn = Callable[[str], None]


def _decode(data: bytes | None) -> str:
    if not data:
        return ""
    for enc in ("cp949", "utf-8"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def collect_endpoint_detail(log: LogFn | None = None) -> Path:
    def _log(m: str) -> None:
        if log:
            log(m)

    _log("Endpoint Inspection 관련 구성을 수집합니다…")
    lines = [
        "===== Endpoint Inspection 상세 =====",
        "※ 서버 정책 실패를 PC만으로 확정하지 않습니다.",
        "",
    ]
    paths = [
        Path(r"C:\Program Files (x86)\F5 Networks\Endpoint Inspector"),
        Path(r"C:\Program Files\F5 Networks\Endpoint Inspector"),
        Path(r"C:\Program Files (x86)\F5 Networks\Host Checker"),
    ]
    for p in paths:
        lines.append(f"경로: {p} — {'있음' if p.exists() else '없음'}")
        if p.exists() and p.is_dir():
            try:
                exes = list(p.rglob("*.exe"))[:20]
                for e in exes:
                    lines.append(f"  exe: {e.name}")
            except OSError:
                pass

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
    path.write_text("\n".join(lines), encoding="utf-8-sig")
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
        Path(r"C:\Program Files (x86)\F5 Networks\SSO"),
        Path(r"C:\Program Files (x86)\F5 Networks\Edge Client"),
        Path(r"C:\Windows\Downloaded Program Files\f5vpn.exe"),
        Path(r"C:\Windows\Downloaded Program Files\TunnelServer.exe"),
    ]
    for p in helpers:
        lines.append(f"{p}: {'있음' if p.exists() else '없음'}")

    # URL protocol handlers (common F5)
    for proto in ("f5-vpn", "f5-rdc"):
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
    path.write_text("\n".join(lines), encoding="utf-8-sig")
    _log(f"저장: {path}")
    return path
