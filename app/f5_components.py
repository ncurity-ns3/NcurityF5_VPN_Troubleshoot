"""F5 Edge Client component inventory (install path, version, service)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

from app.health import _service_info, _uninstall_entries
from app.paths import troubleshoot_dir
from app.winproc import run_silent

LogFn = Callable[[str], None]


@dataclass
class ComponentInfo:
    name: str
    present: bool
    version: str = ""
    path: str = ""
    service: str = ""
    service_status: str = ""
    note: str = ""


KNOWN_PATHS: list[tuple[str, Path, str]] = [
    ("Edge Client", Path(r"C:\Program Files (x86)\F5 VPN\f5fpclientW.exe"), ""),
    ("Edge Client (legacy)", Path(r"C:\Program Files (x86)\F5 Networks\Edge Client"), ""),
    ("Network Access / f5vpn", Path(r"C:\Windows\Downloaded Program Files\f5vpn.exe"), ""),
    ("Tunnel Server", Path(r"C:\Windows\Downloaded Program Files\TunnelServer.exe"), ""),
    (
        "Endpoint Inspector",
        Path(r"C:\Program Files (x86)\F5 Networks\Endpoint Inspector"),
        "",
    ),
    (
        "Browser Helper",
        Path(r"C:\Program Files (x86)\F5 Networks\SSO\F5NetworksSSO.exe"),
        "",
    ),
]

SERVICE_MAP = [
    ("Component Installer", "F5 Networks Component Installer"),
    ("F5FltSrv", "F5FltSrv"),
    ("F5TrafficSrv", "F5TrafficSrv"),
    ("Prelogon Helper", "F5PrelogonHelperService64"),
]


def _file_version(path: Path) -> str:
    if not path.exists():
        return ""
    # Prefer PowerShell-free: use wmic if available, else blank
    try:
        target = str(path if path.is_file() else next(path.glob("*.exe"), path))
        r = run_silent(
            [
                "powershell.exe",
                "-NoProfile",
                "-NoLogo",
                "-NonInteractive",
                "-WindowStyle",
                "Hidden",
                "-Command",
                f"(Get-Item -LiteralPath '{target.replace(chr(39), chr(39)+chr(39))}').VersionInfo.FileVersion",
            ],
            timeout=20,
        )
        text = (r.stdout or b"").decode("utf-8", errors="replace").strip()
        return text.splitlines()[-1] if text else ""
    except Exception:  # noqa: BLE001
        return ""


def collect_components(log: LogFn | None = None) -> list[ComponentInfo]:
    def _log(m: str) -> None:
        if log:
            log(m)

    items: list[ComponentInfo] = []
    _log("F5 구성 요소를 수집합니다…")

    for name, path, _svc in KNOWN_PATHS:
        present = path.exists()
        ver = ""
        if present:
            probe = path if path.is_file() else next(path.rglob("*.exe"), path)
            if isinstance(probe, Path) and probe.is_file():
                ver = _file_version(probe)
        info = ComponentInfo(
            name=name,
            present=present,
            version=ver,
            path=str(path),
            note="설치됨" if present else "없음",
        )
        items.append(info)
        _log(f"  {name}: {'있음' if present else '없음'}" + (f" v{ver}" if ver else ""))

    for label, svc in SERVICE_MAP:
        status, start = _service_info(svc)
        items.append(
            ComponentInfo(
                name=f"서비스: {label}",
                present=status != "MISSING",
                service=svc,
                service_status=f"{status}/{start or '?'}",
                note="서비스",
            )
        )
        _log(f"  서비스 {label}: {status} ({start or '?'})")

    for disp, ver in _uninstall_entries():
        items.append(
            ComponentInfo(
                name=f"등록: {disp}",
                present=True,
                version=ver,
                note="Uninstall 레지스트리",
            )
        )
        _log(f"  등록 {disp}: {ver or '-'}")

    # Residual hints
    downloaded = Path(r"C:\Windows\Downloaded Program Files")
    try:
        conflicts = list(downloaded.glob("Conflict.*"))
        if conflicts:
            items.append(
                ComponentInfo(
                    name="삭제 잔존 (Conflict.*)",
                    present=True,
                    note=f"{len(conflicts)}개",
                )
            )
            _log(f"  Conflict.* 잔존: {len(conflicts)}개")
    except OSError:
        pass

    return items


def write_component_report(items: list[ComponentInfo], log: LogFn | None = None) -> Path:
    base = troubleshoot_dir() / "03_F5"
    base.mkdir(parents=True, exist_ok=True)
    path = base / "component_versions.txt"
    lines = ["===== F5 구성 요소 상세 =====", ""]
    for it in items:
        lines.append(f"[{it.name}]")
        lines.append(f"  present: {it.present}")
        if it.version:
            lines.append(f"  version: {it.version}")
        if it.path:
            lines.append(f"  path: {it.path}")
        if it.service:
            lines.append(f"  service: {it.service} ({it.service_status})")
        if it.note:
            lines.append(f"  note: {it.note}")
        lines.append("")
    lines.append("※ 구성 요소 버전이 서로 다를 수 있습니다. 정상 배포본 기준과 비교하세요.")
    path.write_text("\n".join(lines), encoding="utf-8-sig")
    json_path = base / "component_versions.json"
    import json

    json_path.write_text(
        json.dumps([asdict(i) for i in items], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    if log:
        log(f"저장: {path}")
    return path
