"""Atomic troubleshooting actions (from VPN_Troubleshooting.bat + user issue guide)."""

from __future__ import annotations

import ctypes
import locale
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from app.paths import resource_path, troubleshoot_dir

LogFn = Callable[[str], None]


def _console_encoding() -> str:
    """Console tool output encoding.

    On Korean Windows, ipconfig/route/sc still emit OEM code page (cp949),
    even when Python runs in UTF-8 mode.
    """
    if sys.platform == "win32":
        try:
            oem = int(ctypes.windll.kernel32.GetOEMCP())
            if oem:
                return f"cp{oem}"
        except Exception:  # noqa: BLE001
            pass
        return "cp949"
    enc = locale.getpreferredencoding(False) or "utf-8"
    return enc


def _decode_console(data: bytes | None) -> str:
    if not data:
        return ""
    # Prefer OEM/cp949 before utf-8 so Korean console tools decode correctly
    candidates = [_console_encoding(), "cp949", "utf-8"]
    seen: set[str] = set()
    fallback = ""
    for enc in candidates:
        if not enc or enc in seen:
            continue
        seen.add(enc)
        try:
            text = data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
        if any("\uac00" <= ch <= "\ud7a3" for ch in text):
            return text
        if not fallback:
            fallback = text
    if fallback:
        return fallback
    return data.decode(_console_encoding(), errors="replace")

MINIPORT_IDS = [
    r"SWD\MSRRAS\MS_NDISWANIP",
    r"SWD\MSRRAS\MS_NDISWANIPV6",
    r"SWD\MSRRAS\MS_L2TPMINIPORT",
    r"SWD\MSRRAS\MS_PPPOEMINIPORT",
    r"SWD\MSRRAS\MS_PPTPMINIPORT",
    r"SWD\MSRRAS\MS_SSTPMINIPORT",
    r"SWD\MSRRAS\MS_AGILEVPNMINIPORT",
    r"SWD\MSRRAS\MS_NDISWANBH",
]

VPN_SERVICES = ["RasMan", "TapiSrv", "SstpSvc"]
EDGE_CLIENT_DIR = Path(r"C:\Program Files (x86)\F5 Networks\Edge Client")


@dataclass
class ActionResult:
    ok: bool
    message: str = ""
    skip_followup: bool = False


def _run(
    cmd: list[str] | str,
    log: LogFn,
    *,
    shell: bool = False,
    timeout: int | None = None,
    cwd: str | Path | None = None,
) -> ActionResult:
    from app.winproc import run_silent

    display = cmd if isinstance(cmd, str) else " ".join(cmd)
    log(f"실행: {display}")
    try:
        if shell:
            # Avoid flashing cmd — wrap as argv with CREATE_NO_WINDOW
            argv = ["cmd.exe", "/c", cmd] if isinstance(cmd, str) else ["cmd.exe", "/c", *cmd]
            proc = run_silent(argv, timeout=timeout, cwd=str(cwd) if cwd else None)
        else:
            argv = list(cmd) if isinstance(cmd, (list, tuple)) else [str(cmd)]
            proc = run_silent(argv, timeout=timeout, cwd=str(cwd) if cwd else None)
        out = _decode_console(proc.stdout).strip()
        err = _decode_console(proc.stderr).strip()
        if out:
            for line in out.splitlines()[-40:]:
                log(f"  {line}")
            if err:
                for line in err.splitlines()[-20:]:
                    log(f"  {line}")
        if proc.returncode == 0:
            return ActionResult(True, out)
        return ActionResult(False, err or f"exit={proc.returncode}")
    except subprocess.TimeoutExpired:
        log("  시간 초과")
        return ActionResult(False, "timeout")
    except Exception as exc:  # noqa: BLE001
        log(f"  오류: {exc}")
        return ActionResult(False, str(exc))


def ensure_work_folder(log: LogFn) -> ActionResult:
    path = troubleshoot_dir()
    log(f"작업 폴더를 준비했습니다: {path}")
    return ActionResult(True, str(path))


def collect_client_info(log: LogFn, os_note: str = "") -> ActionResult:
    from app.user_info import get_user_info
    from app.winproc import run_silent

    base = troubleshoot_dir()
    user = os.environ.get("USERNAME", "user")
    info_path = base / f"{user}_ClientInfo.txt"
    log("환경 정보를 수집하고 있습니다…")

    parts: list[str] = []
    ver = run_silent(["cmd.exe", "/c", "ver"], timeout=10)
    parts.append(_decode_console(ver.stdout).strip())
    parts.append(f"Date/Time : {time.strftime('%Y-%m-%d %H:%M:%S')}")
    parts.append("-" * 40)

    case = get_user_info()
    if case.user_id or case.issue_time or case.vpn_domain:
        parts.append(case.to_text())
    else:
        parts.append("===== 사용자 정보 =====")
        parts.append("(미입력)")
        parts.append("")
        log("사용자 정보가 없습니다. [사용자 정보]에서 입력해 주세요.")

    note = os_note or case.os_note
    if note:
        parts.append("===== OS Version =====")
        parts.append(f"OS Version : {note}")
        parts.append("")

    # Auto environment (no user input required)
    parts.append("===== 자동 환경 =====")
    try:
        import platform
        import socket

        parts.append(f"Hostname : {socket.gethostname()}")
        parts.append(f"Platform : {platform.platform()}")
        parts.append(f"Machine  : {platform.machine()}")
        parts.append(f"Python   : {platform.python_version()}")
    except Exception as exc:  # noqa: BLE001
        parts.append(f"(platform 수집 실패: {exc})")
    try:
        import ctypes

        admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
        parts.append(f"ElevatedAdmin : {admin}")
    except Exception:  # noqa: BLE001
        parts.append("ElevatedAdmin : unknown")
    parts.append("")

    for label, cmd in [
        ("systeminfo (요약)", ["cmd.exe", "/c", "systeminfo | findstr /B /C:\"OS \" /C:\"System Type\" /C:\"Domain\" /C:\"System Boot Time\""]),
        ("ipconfig /all", ["ipconfig", "/all"]),
        ("route print", ["route", "print"]),
        ("netsh winhttp proxy", ["netsh", "winhttp", "show", "proxy"]),
    ]:
        log(f"수집 중: {label}")
        r = run_silent(cmd, timeout=60)
        parts.append(f"===== {label} =====")
        parts.append(_decode_console(r.stdout))
        if r.stderr:
            err = _decode_console(r.stderr).strip()
            if err:
                parts.append(err)
        parts.append("")

    info_path.write_text("\n".join(parts), encoding="utf-8-sig")
    log(f"저장 완료: {info_path}")
    return ActionResult(True, str(info_path))


def _kill_f5wininfo() -> None:
    if sys.platform != "win32":
        return
    try:
        from app.winproc import run_silent

        run_silent(["taskkill", "/F", "/IM", "f5wininfo.exe"], timeout=15)
    except Exception:
        pass


def _f5_work_dir() -> Path:
    try:
        path = troubleshoot_dir()
        path.mkdir(parents=True, exist_ok=True)
        return path
    except Exception:
        path = Path(os.environ.get("TEMP", os.getcwd())) / "F5_SSL_VPN_Troubleshoot"
        path.mkdir(parents=True, exist_ok=True)
        return path


def _prepare_f5wininfo(log: LogFn | None = None) -> Path | None:
    """Prepare trusted bundled f5wininfo only — never reuse foreign work-folder copies."""
    from app.edge_install import prepare_trusted_f5wininfo

    result = prepare_trusted_f5wininfo(_f5_work_dir(), log)
    if not result.ok or result.path is None:
        if log:
            log(result.reason or "f5wininfo.exe 검증 실패")
        return None
    return result.path


def _delete_incomplete_report(path: Path) -> None:
    try:
        if path.exists() and path.stat().st_size == 0:
            path.unlink(missing_ok=True)
    except Exception:
        pass


def _terminate_proc(proc: subprocess.Popen[bytes] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        from app.winproc import run_silent

        run_silent(["taskkill", "/F", "/T", "/PID", str(proc.pid)], timeout=15)
    except Exception:
        pass
    try:
        proc.kill()
    except Exception:
        pass
    try:
        proc.wait(timeout=5)
    except Exception:
        pass
    _kill_f5wininfo()


def collect_f5_logs(log: LogFn) -> ActionResult:
    """Generate one HTML report via f5wininfo.

    /full hangs on many PCs. Use:
      /report /NAReport /RAReport /html
    (Command-Line Utilities, OPSWAT, network diagnostics)

    Output file stays 0 bytes until the process exits.
    """
    from app.user_info import get_user_info

    # NA+RA typically ~3.5 minutes
    report_timeout = 480.0
    exe = _prepare_f5wininfo(log)
    if exe is None:
        log("f5wininfo.exe 파일을 찾을 수 없습니다.")
        return ActionResult(False, "f5wininfo missing")

    base = troubleshoot_dir()
    stamp = time.strftime("%Y%m%d_%H%M%S")
    case = get_user_info()
    tag = case.user_id.strip() if case.user_id.strip() else os.environ.get("USERNAME", "user")
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in tag) or "user"
    out_path = base / f"F5_Report_{safe}_{stamp}.html"

    log("F5 로그를 생성하고 있습니다…")
    log("완료까지 수 분 정도 걸릴 수 있습니다.")
    _kill_f5wininfo()
    time.sleep(0.3)

    proc: subprocess.Popen[bytes] | None = None
    try:
        # Allow f5wininfo UI ("Collecting data") — hiding the window can hang collection.
        cmd = [str(exe), "/report", "/NAReport", "/RAReport", "/html", str(out_path)]
        proc = subprocess.Popen(
            cmd,
            cwd=str(exe.parent),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + report_timeout
        last_log = 0.0
        started = time.monotonic()
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            now = time.monotonic()
            if now - last_log >= 15.0:
                log(f"수집 중… {int(now - started)}초 경과")
                last_log = now
            time.sleep(1.0)
        else:
            log("시간 초과 — 프로세스를 종료합니다.")
            _terminate_proc(proc)
            proc = None
            time.sleep(0.5)
            _delete_incomplete_report(out_path)
            log("F5 로그 생성에 실패했습니다.")
            return ActionResult(False, "timeout")

        time.sleep(0.5)
        try:
            ok = out_path.exists() and out_path.stat().st_size > 0
        except OSError:
            ok = False

        if ok:
            log(f"완료: {out_path.name} ({out_path.stat().st_size:,} bytes)")
            log(f"저장 위치: {base}")
            return ActionResult(True, str(out_path))

        _delete_incomplete_report(out_path)
        log("F5 로그 생성에 실패했습니다.")
        return ActionResult(False, "report failed")
    except Exception as exc:  # noqa: BLE001
        _terminate_proc(proc)
        time.sleep(0.5)
        _delete_incomplete_report(out_path)
        log(f"실패: {exc}")
        return ActionResult(False, str(exc))
    finally:
        if proc is not None and proc.poll() is None:
            _terminate_proc(proc)


def remove_edge_client(log: LogFn, *, manage_lock: bool = True) -> ActionResult:
    """Clean-remove Edge Client via official f5wininfo /r and wait for MSI idle.

    `/r` is the supported CLI equivalent of f5wininfo 「Remove Components」 for
    Edge Client packages. Completion requires process exit + Installer idle +
    presence checks (not legacy-folder absence alone).
    """
    from app.edge_install import (
        end_job,
        log_step,
        log_step_done,
        presence_summary,
        preserve_logs_before_remove,
        probe_edge_presence,
        assess_reinstall_reboot,
        try_begin_job,
        wait_process_exit,
        wait_until_removed,
        wait_windows_installer_idle,
    )
    from app.reinstall_debug import dbg

    if manage_lock:
        ok_lock, lock_msg = try_begin_job("remove_edge_client")
        if not ok_lock:
            log(lock_msg)
            return ActionResult(False, lock_msg)

    try:
        exe = _prepare_f5wininfo(log)
        if exe is None or not exe.exists():
            log("신뢰할 수 있는 f5wininfo.exe 를 준비하지 못했습니다.")
            return ActionResult(False, "f5wininfo missing")

        before = probe_edge_presence()
        log(f"삭제 전 상태: {presence_summary(before)}")
        if before.clean_removed:
            log("Edge Client 관련 구성이 이미 클린 삭제된 상태입니다.")
            return ActionResult(True, "already removed")

        try:
            preserve_logs_before_remove(log)
        except Exception as exc:  # noqa: BLE001
            # Log backup is best-effort — never block f5wininfo /r.
            import traceback

            log(f"삭제 전 로그 보존 중 예외(삭제는 계속): {exc}")
            dbg("preserve_logs_uncaught", f"{exc}\n{traceback.format_exc()}")

        t_start = log_step(log, "Edge Client 삭제 시작", f"cmd={exe} /r")
        log("브라우저를 모두 종료한 뒤 진행해 주세요.")
        log("공식 삭제: f5wininfo.exe /r (Remove Components CLI)")
        log("※ 특정 폴더 부재만으로 성공 판정하지 않습니다. msiexec는 강제 종료하지 않습니다.")
        dbg("remove_f5wininfo_start", f"cmd={exe} /r")

        try:
            proc = subprocess.Popen(
                [str(exe), "/r"],
                cwd=str(exe.parent),
                creationflags=subprocess.CREATE_NO_WINDOW
                if hasattr(subprocess, "CREATE_NO_WINDOW")
                else 0,
            )
        except Exception as exc:  # noqa: BLE001
            log(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 실행 실패: {exc}")
            dbg("remove_f5wininfo_fail", str(exc))
            return ActionResult(False, str(exc))

        log_step(log, "삭제 작업 진행 중", f"pid={proc.pid}")
        finished, code = wait_process_exit(
            proc, log, label="f5wininfo /r", timeout_sec=900
        )
        dbg("remove_f5wininfo_exit", f"finished={finished} code={code}")
        if not finished:
            log("f5wininfo 삭제 프로세스 종료를 확인하지 못했습니다. 설치를 진행하지 마세요.")
            return ActionResult(False, "f5wininfo remove timeout")
        log(f"f5wininfo /r 종료 코드: {code}")

        dbg("msi_idle_wait_start", "post_remove")
        idle_ok, idle_msg = wait_windows_installer_idle(log, timeout_sec=900)
        dbg("msi_idle_wait_done", f"post_remove ok={idle_ok} msg={idle_msg}")
        if not idle_ok:
            log(f"삭제 후 MSI 유휴 대기 실패: {idle_msg}")
            return ActionResult(False, idle_msg)

        dbg("remove_presence_wait_start")
        ok, msg = wait_until_removed(log, timeout_sec=600, require_clean=True)
        dbg("remove_presence_wait_done", f"ok={ok} msg={msg}")
        if not ok:
            log(f"클린 삭제 검증 실패: {msg}")
            return ActionResult(False, msg)

        # PFRO / WU / CBS: log only. Do not mark clean remove as failed.
        blocks, reboot_notes = assess_reinstall_reboot(log)
        if reboot_notes:
            log(f"재부팅 관련 참고: {reboot_notes}")
        if blocks:
            log("재부팅이 필요하여 삭제는 완료로 두되 후속 설치는 호출 측에서 중단할 수 있습니다.")
            log_step_done(log, "Edge Client 삭제 시작", t_start, f"clean_ok; reboot_block; {msg}")
            # Deletion itself succeeded — return ok so reinstall does not look like remove failure.
            return ActionResult(True, f"removed_ok_reboot_block:{reboot_notes}")

        log_step(log, "클린 삭제 완료", msg)
        log_step_done(log, "Edge Client 삭제 시작", t_start, msg)
        return ActionResult(True, msg)
    finally:
        if manage_lock:
            end_job("remove_edge_client")


def open_f5wininfo(log: LogFn) -> ActionResult:
    exe = _prepare_f5wininfo(log)
    if exe is None:
        log("f5wininfo.exe 파일을 찾을 수 없습니다.")
        return ActionResult(False, "f5wininfo missing")
    if not exe.exists():
        log("f5wininfo.exe 파일을 찾을 수 없습니다.")
        return ActionResult(False, "missing")
    log("f5wininfo를 실행합니다.")
    subprocess.Popen([str(exe)], cwd=str(exe.parent))
    return ActionResult(True)


def list_miniports(log: LogFn) -> ActionResult:
    """List WAN Miniport devices via pnputil (no PowerShell window)."""
    from app.winproc import run_silent

    log("WAN Miniport 상태를 확인합니다…")
    try:
        r = run_silent(["pnputil", "/enum-devices", "/class", "Net"], timeout=60)
    except Exception as exc:  # noqa: BLE001
        log(f"  오류: {exc}")
        return ActionResult(False, str(exc))
    text = _decode_console(r.stdout)
    hits: list[str] = []
    lower = text.lower()
    for mid in MINIPORT_IDS:
        if mid.lower() in lower:
            hits.append(mid)
            log(f"  발견: {mid}")
    if not hits:
        log("  대상 Miniport가 없거나 이미 제거된 상태일 수 있습니다.")
    return ActionResult(True, "\n".join(hits))


def remove_miniports(log: LogFn) -> ActionResult:
    log("WAN Miniport 삭제 전 상태를 확인합니다.")
    list_miniports(log)
    ok_all = True
    for mid in MINIPORT_IDS:
        r = _run(["pnputil", "/remove-device", mid], log)
        if not r.ok:
            pass
    log("WAN Miniport 삭제 후 상태를 확인합니다.")
    list_miniports(log)
    return ActionResult(ok_all)


def rescan_devices(log: LogFn) -> ActionResult:
    log("네트워크 어댑터를 다시 검색합니다.")
    r = _run(["pnputil", "/scan-devices"], log)
    time.sleep(5)
    list_miniports(log)
    return r


def restart_vpn_services(log: LogFn) -> ActionResult:
    log("VPN 관련 서비스를 중지합니다.")
    for name in VPN_SERVICES:
        _run(["sc", "stop", name], log)
        _wait_service(name, "STOPPED", log)

    log("VPN 관련 서비스를 시작합니다.")
    for name in VPN_SERVICES:
        _run(["sc", "start", name], log)
        _wait_service(name, "RUNNING", log)
    return ActionResult(True)


def _wait_service(name: str, goal: str, log: LogFn, retries: int = 30) -> None:
    from app.winproc import run_silent

    for _ in range(retries):
        r = run_silent(["sc", "query", name], timeout=10)
        if goal in _decode_console(r.stdout):
            log(f"  {name}: {goal}")
            return
        time.sleep(1)
    log(f"  {name}: 상태 확인 시간 초과")


def run_sfc(log: LogFn) -> ActionResult:
    log("시스템 파일 검사를 시작합니다. 완료까지 시간이 걸릴 수 있습니다.")
    r = _run(["sfc", "/scannow"], log, timeout=3600)
    log_path = troubleshoot_dir() / "f5win_troubleshoot_result.txt"
    cbs = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Logs" / "CBS" / "CBS.log"
    if cbs.exists():
        # findstr — no PowerShell
        _run(
            ["cmd.exe", "/c", f'findstr /C:"[SR]" "{cbs}" >> "{log_path}"'],
            log,
            timeout=120,
        )
    return r


def run_dism_scan(log: LogFn) -> ActionResult:
    log("Windows 이미지 검사를 시작합니다.")
    return _run(["DISM", "/Online", "/Cleanup-Image", "/ScanHealth"], log, timeout=3600)


def run_dism_restore(log: LogFn) -> ActionResult:
    log("Windows 이미지 복구를 시작합니다. 완료까지 시간이 걸릴 수 있습니다.")
    return _run(["DISM", "/Online", "/Cleanup-Image", "/RestoreHealth"], log, timeout=7200)


def netsh_reset(log: LogFn) -> ActionResult:
    log("네트워크 설정을 초기화합니다.")
    a = _run(["netsh", "int", "ip", "reset"], log)
    b = _run(["netsh", "winsock", "reset"], log)
    log("재부팅 후 적용됩니다.")
    return ActionResult(a.ok and b.ok)


# (filename substring or full stem) -> certutil store name
# Root = 신뢰할 수 있는 루트 인증 기관, CA = 중간 인증 기관
_CERT_STORE_MAP: list[tuple[str, str, str]] = [
    (
        "sectigo_public_code_signing_root_r46",
        "Root",
        "Sectigo Public Code Signing Root R46 → 신뢰할 수 있는 루트 인증 기관",
    ),
    (
        "sectigo_public_code_signing_ca_ev_r36",
        "CA",
        "Sectigo Public Code Signing CA EV R36 → 중간 인증 기관",
    ),
]


def _import_cert_silent(cer: Path, scope: str, store: str, log: LogFn) -> bool:
    """Import via hidden PowerShell Import-Certificate (no certutil GUI)."""
    from app.winproc import run_powershell_silent

    loc = f"Cert:\\{scope}\\{store}"
    path_ps = str(cer).replace("'", "''")
    ps = (
        f"Import-Certificate -FilePath '{path_ps}' -CertStoreLocation '{loc}' | Out-Null; 'OK'"
    )
    log(f"인증서 등록: {cer.name} → {scope}\\{store}")
    try:
        r = run_powershell_silent(ps, timeout=30)
        out = _decode_console(r.stdout) + _decode_console(r.stderr)
        if r.returncode == 0:
            return True
        log(f"  등록 결과: {out.strip()[:200] or f'exit={r.returncode}'}")
        return False
    except Exception as exc:  # noqa: BLE001
        log(f"  오류: {exc}")
        return False


def install_root_certs(log: LogFn) -> ActionResult:
    """Install Sectigo chain to LocalMachine and CurrentUser (Root/CA)."""
    cert_dir = resource_path("certs")
    ok = True
    found = False
    for stem, store, label in _CERT_STORE_MAP:
        cer = cert_dir / f"{stem}.cer"
        if not cer.exists():
            for ext in (".crt", ".pem"):
                alt = cert_dir / f"{stem}{ext}"
                if alt.exists():
                    cer = alt
                    break
        if not cer.exists():
            log(f"인증서 파일 없음: {stem}.cer")
            ok = False
            continue
        found = True
        log(f"설치: {label}")
        a = _import_cert_silent(cer, "LocalMachine", store, log)
        b = _import_cert_silent(cer, "CurrentUser", store, log)
        ok = ok and (a or b)
    if not found:
        log("설치할 인증서 파일이 없습니다.")
        return ActionResult(False, "no certs")
    return ActionResult(ok)


def collect_support_pack(log: LogFn, *, include_f5_report: bool = True) -> ActionResult:
    """Collect into timestamped folders + ZIP. May include account/IP — warn the user in UI."""
    import json
    import shutil
    import zipfile

    from app.user_info import get_user_info

    log("지원용 자료를 수집합니다…")
    log("※ 계정·IP·내부 도메인 등 민감정보가 포함될 수 있습니다.")
    root = troubleshoot_dir()
    stamp = time.strftime("%Y%m%d_%H%M%S")
    case = root / stamp
    dirs = {
        "summary": case / "00_Summary",
        "system": case / "01_System",
        "network": case / "02_Network",
        "f5": case / "03_F5",
        "winlogs": case / "04_Windows_Logs",
        "compare": case / "05_Comparison",
        "recovery": case / "06_Recovery",
    }
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)

    results: list[ActionResult] = []
    results.append(collect_client_info(log))
    results.append(collect_event_logs(log))
    results.append(collect_reliability(log))
    results.append(collect_f5_components(log))
    results.append(collect_endpoint_detail(log))
    results.append(collect_browser_vpn_detail(log))
    results.append(collect_security_status(log))
    results.append(analyze_msi_failures(log))
    results.append(collect_filtered_events(log))
    if include_f5_report:
        log("F5 진단 리포트를 수집합니다. 몇 분 걸릴 수 있습니다…")
        results.append(collect_f5_logs(log))
    results.append(analyze_f5_logs(log))

    # Move/copy recent artifacts into structured folders (best-effort)
    def _move_glob(pattern: str, dest: Path) -> None:
        for p in root.glob(pattern):
            if p.is_file() and case not in p.parents and p.parent == root:
                try:
                    shutil.copy2(p, dest / p.name)
                except OSError:
                    pass

    _move_glob("*_ClientInfo.txt", dirs["system"])
    _move_glob("reliability.txt", dirs["system"])
    _move_glob("health_check.txt", dirs["summary"])
    _move_glob("user_info*.txt", dirs["summary"])
    _move_glob("F5_Report_*.html", dirs["f5"])
    evt = root / "EventLogs"
    if evt.exists():
        for p in evt.glob("*.evtx"):
            try:
                shutil.copy2(p, dirs["winlogs"] / p.name)
            except OSError:
                pass
    sub_map = {
        "01_System": dirs["system"],
        "02_Network": dirs["network"],
        "03_F5": dirs["f5"],
        "04_Windows_Logs": dirs["winlogs"],
        "05_Comparison": dirs["compare"],
    }
    for sub, dest_root in sub_map.items():
        src = root / sub
        if src.exists():
            for p in src.rglob("*"):
                if p.is_file():
                    rel = p.relative_to(src)
                    target = dest_root / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        shutil.copy2(p, target)
                    except OSError:
                        pass

    info = get_user_info()
    summary = {
        "stamp": stamp,
        "status": "collected",
        "user_id": info.user_id,
        "issue_time": info.issue_time,
        "vpn_domain": info.vpn_domain,
        "os_note": info.os_note,
        "symptom": info.symptom,
        "actions_ok": all(r.ok for r in results),
    }
    (dirs["summary"] / "diagnosis_result.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>진단 요약</title></head>
<body style="font-family:Segoe UI,sans-serif;margin:24px">
<h1>F5 VPN 진단 요약</h1>
<p>수집 시각: {stamp}</p>
<ul>
<li>사용자: {info.user_id or '(미입력)'}</li>
<li>이슈 시간: {info.issue_time or '(미입력)'}</li>
<li>VPN 도메인: {info.vpn_domain or '(미입력)'}</li>
<li>증상: {info.symptom or '(미입력)'}</li>
</ul>
<p>상세 파일은 하위 폴더(01_System ~ 06_Recovery)를 확인하세요.</p>
<p style="color:#666">이 자료에는 계정·IP·내부 정보가 포함될 수 있습니다.</p>
</body></html>"""
    (dirs["summary"] / "diagnosis_summary.html").write_text(html, encoding="utf-8")
    if info.user_id or info.vpn_domain:
        (dirs["summary"] / "user_info.txt").write_text(info.to_text(), encoding="utf-8-sig")

    zip_path = root / f"F5_VPN_SupportPack_{stamp}.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in case.rglob("*"):
            if p.is_file():
                zf.write(p, arcname=str(p.relative_to(case)))
    log(f"ZIP 저장: {zip_path}")
    log(f"폴더: {case}")
    try:
        os.startfile(case)  # noqa: S606
    except OSError:
        open_workdir(log)
    ok = all(r.ok for r in results)
    log("자료 수집이 끝났습니다.")
    return ActionResult(ok, str(zip_path))


def open_certmgr(log: LogFn) -> ActionResult:
    log("인증서 관리자를 엽니다.")
    subprocess.Popen(["certmgr.msc"], shell=True)
    return ActionResult(True)


def open_services(log: LogFn) -> ActionResult:
    log("서비스 관리자를 엽니다.")
    subprocess.Popen(["services.msc"], shell=True)
    return ActionResult(True)


def open_internet_options(log: LogFn) -> ActionResult:
    log("인터넷 옵션을 엽니다.")
    subprocess.Popen(["inetcpl.cpl"], shell=True)
    return ActionResult(True)


def disable_crl_check_hint(log: LogFn) -> ActionResult:
    log("인터넷 옵션 > 고급에서 '서버의 인증서 해지 확인' 체크를 해제해 주세요.")
    return open_internet_options(log)


def enable_tls12_hint(log: LogFn) -> ActionResult:
    log("인터넷 옵션 > 고급에서 'TLS 1.2 사용'을 체크해 주세요.")
    return open_internet_options(log)


def open_workdir(log: LogFn) -> ActionResult:
    path = troubleshoot_dir()
    log(f"작업 폴더를 엽니다: {path}")
    os.startfile(path)  # noqa: S606
    return ActionResult(True)


def open_guide_pdf(log: LogFn) -> ActionResult:
    pdf = resource_path("guide", "SW_VPN_User_Issue_Guide_v1.pdf")
    if not pdf.exists():
        log("가이드 파일을 찾을 수 없습니다.")
        return ActionResult(False, "missing")
    log("가이드를 엽니다.")
    os.startfile(pdf)  # noqa: S606
    return ActionResult(True)


def reboot_now(log: LogFn) -> ActionResult:
    log("잠시 후 PC가 다시 시작됩니다.")
    return _run(["shutdown", "/r", "/t", "5"], log)


def check_client_health(log: LogFn) -> ActionResult:
    from app.health import check_edge_client_health

    log("Edge Client 설치 상태를 확인하고 있습니다…")
    result = check_edge_client_health()
    log(f"결과: {result.status}")
    for reason in result.reasons:
        log(f"  · {reason}")
    for item in result.items:
        log(f"  - {item.label}: {item.status} ({item.detail})")
    base = troubleshoot_dir()
    path = base / "health_check.txt"
    lines = [
        f"Status: {result.status}",
        f"Summary: {result.summary}",
        f"Healthy: {result.healthy}",
        "",
        "===== Reasons =====",
        *result.reasons,
        "",
        "===== Items =====",
        *[f"{i.label}: {i.status} — {i.detail}" for i in result.items],
        "",
        "===== Details =====",
        *result.details,
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8-sig")
    log(f"저장 완료: {path}")
    return ActionResult(result.status != "Unhealthy", result.status)


def collect_event_logs(log: LogFn) -> ActionResult:
    base = troubleshoot_dir() / "EventLogs"
    base.mkdir(parents=True, exist_ok=True)
    log("이벤트 로그를 내보내고 있습니다…")
    ok = True
    for name in ("System", "Application"):
        out = base / f"{name}.evtx"
        r = _run(["wevtutil", "epl", name, str(out)], log)
        ok = ok and r.ok
    log(f"저장 위치: {base}")
    return ActionResult(ok, str(base))


def collect_reliability(log: LogFn) -> ActionResult:
    from app.winproc import run_silent

    base = troubleshoot_dir()
    out = base / "reliability.txt"
    log("안정성 기록을 수집하고 있습니다…")
    text = ""
    try:
        r = run_silent(
            [
                "wevtutil",
                "qe",
                "Microsoft-Windows-ReliabilityAnalysis/Operational",
                "/c:50",
                "/f:text",
                "/rd:true",
            ],
            timeout=60,
        )
        text = _decode_console(r.stdout).strip()
    except Exception:  # noqa: BLE001
        text = ""
    if not text:
        text = "(안정성 기록을 가져오지 못했습니다. 이벤트 뷰어에서 확인하세요.)"
    out.write_text(text, encoding="utf-8-sig")
    log(f"저장 완료: {out}")
    return ActionResult(True, str(out))


def open_event_viewer(log: LogFn) -> ActionResult:
    log("이벤트 뷰어를 엽니다.")
    subprocess.Popen(["eventvwr.msc"], shell=True)
    return ActionResult(True)


def open_reliability_monitor(log: LogFn) -> ActionResult:
    log("안정성 모니터를 엽니다.")
    subprocess.Popen(["perfmon", "/rel"], shell=False)
    return ActionResult(True)


def analyze_environment(log: LogFn) -> ActionResult:
    """One-shot environment analysis pack for support escalation."""
    log("단말기 환경 분석을 시작합니다…")
    ensure_work_folder(log)
    a = collect_client_info(log)
    b = collect_event_logs(log)
    c = collect_reliability(log)
    d = check_client_health(log)
    # F5 HTML report is slow — collect separately via tools if needed
    log("환경 분석(기본)이 완료되었습니다. F5 로그는 별도로 수집할 수 있습니다.")
    open_workdir(log)
    ok = a.ok and b.ok and c.ok
    return ActionResult(ok, "environment analyzed")


def find_edge_installer() -> Path | None:
    """Return pending or single accessible installer path, or None."""
    from app.edge_install import peek_pending_installer, verify_installer_file

    pending = peek_pending_installer()
    if pending is None:
        return None
    result = verify_installer_file(pending)
    return result.path if result.ok else None


def launch_verified_installer(
    log: LogFn,
    installer: Path | None = None,
    *,
    manage_lock: bool = True,
) -> ActionResult:
    """Check accessibility and run installer; wait for MSI idle + required components."""
    from app.edge_install import (
        INSTALL_OUTCOME_CANCELLED,
        INSTALL_OUTCOME_FAILED,
        INSTALL_OUTCOME_INSTALLED,
        INSTALL_OUTCOME_LAUNCH_FAILED,
        INSTALL_OUTCOME_REBOOT_REQUIRED,
        INSTALL_OUTCOME_UNKNOWN,
        end_job,
        evaluate_install_components,
        interpret_installer_exit,
        log_step,
        log_step_done,
        presence_summary,
        take_pending_installer,
        try_begin_job,
        verify_installer_file,
        wait_process_exit,
        wait_until_installed,
        wait_windows_installer_idle,
    )
    from app.reinstall_debug import dbg

    if manage_lock:
        ok_lock, lock_msg = try_begin_job("launch_installer")
        if not ok_lock:
            log(lock_msg)
            return ActionResult(False, lock_msg, skip_followup=True)

    try:
        if installer is None:
            installer = take_pending_installer()
        if installer is None:
            log("설치 파일이 선택되지 않았습니다. 먼저 설치 파일을 선택해 주세요.")
            dbg("install_abort", "installer not selected")
            return ActionResult(False, "installer not selected", skip_followup=True)

        # Worker thread: optional Authenticode note is fine here.
        verified = verify_installer_file(
            installer, log, include_signature_info=True
        )
        if not verified.ok or verified.path is None:
            log(verified.reason or "설치 파일에 접근할 수 없습니다.")
            for d in verified.details:
                log(f"  · {d}")
            dbg("install_abort", verified.reason or "inaccessible")
            return ActionResult(
                False,
                verified.reason or "installer inaccessible",
                skip_followup=True,
            )

        path = verified.path
        recheck = verify_installer_file(path, log, include_signature_info=False)
        if not recheck.ok or recheck.path is None or recheck.path.resolve() != path.resolve():
            log("확인한 설치 파일과 실행 대상이 일치하지 않아 중단합니다.")
            dbg("install_abort", "path mismatch")
            return ActionResult(False, "installer path mismatch", skip_followup=True)

        dbg("msi_idle_wait_start", "pre_install")
        idle_ok, idle_msg = wait_windows_installer_idle(log, timeout_sec=300)
        dbg("msi_idle_wait_done", f"ok={idle_ok} msg={idle_msg}")
        if not idle_ok:
            log(f"설치 전 MSI 유휴 대기 실패: {idle_msg}")
            return ActionResult(False, idle_msg, skip_followup=True)

        t_inst = log_step(log, "Edge Client 설치 시작", f"cmd={path}")
        dbg("install_start", f"path={path}")
        for d in verified.details:
            log(f"  · {d}")
        try:
            proc = subprocess.Popen([str(path)], cwd=str(path.parent))
        except Exception as exc:  # noqa: BLE001
            log(f"설치 프로그램 실행 실패: {exc}")
            dbg("install_launch_failed", str(exc))
            return ActionResult(False, INSTALL_OUTCOME_LAUNCH_FAILED)

        log_step(log, "설치 진행 중", f"pid={proc.pid}")
        finished, code = wait_process_exit(
            proc, log, label="Edge Client 설치 프로그램", timeout_sec=1200
        )
        if finished:
            log(f"설치 프로그램 종료 코드: {code}")
            mapped = interpret_installer_exit(code)
            if mapped == INSTALL_OUTCOME_CANCELLED:
                log("사용자가 설치를 취소한 것으로 보입니다.")
                dbg("install_done", INSTALL_OUTCOME_CANCELLED)
                return ActionResult(False, INSTALL_OUTCOME_CANCELLED)
            if mapped == INSTALL_OUTCOME_FAILED:
                log("설치 프로그램이 실패 코드로 종료되었습니다.")
                dbg("install_done", INSTALL_OUTCOME_FAILED)
                return ActionResult(False, INSTALL_OUTCOME_FAILED)
            if mapped == INSTALL_OUTCOME_REBOOT_REQUIRED:
                log("설치는 진행되었으나 설치 프로그램이 재부팅을 요구합니다 (예: 종료 코드 3010/1641).")
                log("PC를 재부팅한 뒤 Edge Client/VPN 연결을 다시 확인해 주세요.")
                log_step_done(log, "Edge Client 설치 시작", t_inst, INSTALL_OUTCOME_REBOOT_REQUIRED)
                dbg("install_done", INSTALL_OUTCOME_REBOOT_REQUIRED)
                return ActionResult(True, INSTALL_OUTCOME_REBOOT_REQUIRED)
        else:
            log("설치 UI/부트스트랩이 아직 실행 중일 수 있습니다. MSI·구성 요소를 계속 확인합니다.")

        dbg("msi_idle_wait_start", "post_install")
        idle_ok, idle_msg = wait_windows_installer_idle(log, timeout_sec=1200)
        dbg("msi_idle_wait_done", f"post ok={idle_ok} msg={idle_msg}")
        if not idle_ok:
            log(f"설치 후 MSI 유휴 대기 실패: {idle_msg}")
            return ActionResult(False, idle_msg)

        ok, info = wait_until_installed(log, timeout_sec=900)
        log_step(log, "최종 설치 결과", presence_summary(info))
        if ok:
            evaluate_install_components(log)
            log_step_done(log, "Edge Client 설치 시작", t_inst, INSTALL_OUTCOME_INSTALLED)
            dbg("install_done", INSTALL_OUTCOME_INSTALLED)
            return ActionResult(True, INSTALL_OUTCOME_INSTALLED)

        evaluate_install_components(log)
        log("설치 프로그램은 실행되었으나 필수 구성 요소 설치 완료를 확정할 수 없습니다.")
        log_step_done(log, "Edge Client 설치 시작", t_inst, INSTALL_OUTCOME_UNKNOWN)
        dbg("install_done", INSTALL_OUTCOME_UNKNOWN)
        return ActionResult(False, INSTALL_OUTCOME_UNKNOWN)
    except Exception as exc:  # noqa: BLE001
        log(f"설치 작업 오류: {exc}")
        dbg("install_exception", str(exc))
        return ActionResult(False, str(exc))
    finally:
        if manage_lock:
            end_job("launch_installer")


def reinstall_edge_client(log: LogFn) -> ActionResult:
    """Pending installer → accessible check → clean remove → install → component recheck.

    Runs on ActionWorker thread. File pick/confirm already finished on GUI thread.
    """
    from app.edge_install import (
        end_job,
        log_step,
        log_step_done,
        assess_reinstall_reboot,
        take_pending_installer,
        try_begin_job,
        verify_installer_file,
        wait_windows_installer_idle,
    )
    from app.reinstall_debug import dbg

    dbg("worker_reinstall_enter")
    ok_lock, lock_msg = try_begin_job("reinstall_edge_client")
    if not ok_lock:
        log(lock_msg)
        dbg("worker_reinstall_abort", lock_msg)
        return ActionResult(False, lock_msg, skip_followup=True)

    t0 = log_step(log, "Edge Client 삭제 후 재설치")
    try:
        installer = take_pending_installer()
        if installer is None:
            log("설치 파일이 선택되지 않아 작업을 중단합니다.")
            log("기존 Edge Client는 삭제하지 않았습니다.")
            dbg("worker_reinstall_abort", "installer not selected")
            return ActionResult(False, "installer not selected", skip_followup=True)

        verified = verify_installer_file(
            installer, log, include_signature_info=True
        )
        if not verified.ok or verified.path is None:
            log(verified.reason or "설치 파일에 접근할 수 없습니다.")
            for d in verified.details:
                log(f"  · {d}")
            log("기존 Edge Client는 삭제하지 않았습니다.")
            dbg("worker_reinstall_abort", verified.reason or "inaccessible")
            return ActionResult(
                False,
                verified.reason or "installer inaccessible",
                skip_followup=True,
            )
        installer = verified.path
        log(f"설치 파일 확인: {installer}")
        log("  · 크기/접근성 확인 완료 (외부 서명은 설치 필수 조건이 아님)")

        dbg("remove_start")
        removed = remove_edge_client(log, manage_lock=False)
        dbg("remove_done", f"ok={removed.ok} msg={removed.message}")
        if not removed.ok:
            log("삭제 실패·시간 초과 또는 클린 삭제 확인 불가 — 설치를 실행하지 않습니다.")
            log(f"삭제 결과: {removed.message}")
            return ActionResult(False, "remove failed", skip_followup=True)

        # Re-check reboot hints after successful clean remove (informational).
        # PendingFileRenameOperations alone must not abort install.
        blocks, reboot_notes = assess_reinstall_reboot(log)
        if reboot_notes:
            log(f"삭제 후 재부팅 참고: {reboot_notes}")
            log("PendingFileRenameOperations 존재만으로 신규 설치를 중단하지 않습니다.")
        if blocks:
            log(f"설치를 차단하는 재부팅 조건: {reboot_notes}")
            dbg("worker_reinstall_abort", f"reboot_block:{reboot_notes}")
            return ActionResult(
                False,
                f"reboot_block:{reboot_notes}",
                skip_followup=True,
            )

        dbg("msi_idle_wait_start", "pre_reinstall")
        idle_ok, idle_msg = wait_windows_installer_idle(log, timeout_sec=300)
        dbg("msi_idle_wait_done", f"pre_reinstall ok={idle_ok} msg={idle_msg}")
        if not idle_ok:
            log(f"재설치 직전 MSI 유휴 대기 실패: {idle_msg}")
            return ActionResult(False, idle_msg, skip_followup=True)

        result = launch_verified_installer(log, installer, manage_lock=False)
        log_step_done(
            log,
            "Edge Client 삭제 후 재설치",
            t0,
            result.message or ("ok" if result.ok else "fail"),
        )
        dbg("worker_reinstall_done", f"ok={result.ok} msg={result.message}")
        return result
    except Exception as exc:  # noqa: BLE001
        log(f"삭제 후 재설치 오류: {exc}")
        dbg("worker_reinstall_exception", str(exc))
        return ActionResult(False, str(exc), skip_followup=True)
    finally:
        end_job("reinstall_edge_client")


def verify_edge_removed(log: LogFn) -> ActionResult:
    """Post-remove recheck — require clean removal, not folder-only."""
    from app.edge_install import presence_summary, probe_edge_presence

    info = probe_edge_presence()
    summary = presence_summary(info)
    log(f"삭제 재검사: {summary}")
    if info.clean_removed:
        log("클린 삭제가 확인되었습니다.")
        return ActionResult(True, summary)
    log("Edge Client 또는 관련 구성 요소가 남아 있습니다.")
    return ActionResult(False, summary)


def verify_edge_installed(log: LogFn) -> ActionResult:
    """Post-reinstall recheck — required f5wininfo-equivalent components."""
    from app.edge_install import evaluate_install_components, presence_summary, probe_edge_presence

    info = probe_edge_presence()
    summary = presence_summary(info)
    log(f"설치 재검사: {summary}")
    ok, _checks = evaluate_install_components(log)
    if ok:
        log("필수 구성 요소 설치가 확인되었습니다.")
        return ActionResult(True, summary)
    log("필수 구성 요소가 부족합니다. 설치 완료로 보지 않습니다.")
    return ActionResult(False, summary)


def snapshot_before_vpn(log: LogFn) -> ActionResult:
    from app.net_snapshot import capture_snapshot, save_snapshot

    snap = capture_snapshot("VPN 연결 전", log)
    path = save_snapshot(snap)
    log(f"연결 전 스냅샷 저장: {path}")
    return ActionResult(True, str(path))


def snapshot_after_vpn(log: LogFn) -> ActionResult:
    from app.net_snapshot import capture_snapshot, save_snapshot

    snap = capture_snapshot("VPN 연결 후", log)
    path = save_snapshot(snap)
    log(f"연결 후 스냅샷 저장: {path}")
    return ActionResult(True, str(path))


def compare_vpn_snapshots(log: LogFn) -> ActionResult:
    from app.net_snapshot import compare_snapshots, load_snapshot, write_comparison_html

    base = troubleshoot_dir() / "05_Comparison"
    before = load_snapshot(base / "snapshot_before.json")
    after = load_snapshot(base / "snapshot_after.json")
    if before is None or after is None:
        log("연결 전/후 스냅샷이 없습니다. 먼저 각각 수집해 주세요.")
        return ActionResult(False, "missing snapshots")
    summary, rows = compare_snapshots(before, after)
    log("===== 비교 요약 =====")
    for line in summary.splitlines():
        log(line)
    for name, a, b in rows:
        if a != b:
            log(f"  변경 · {name}: [{a}] → [{b}]")
    html = write_comparison_html(before, after, summary, rows)
    txt = base / "comparison.txt"
    txt.write_text(summary + "\n\n" + "\n".join(f"{n}\t{a}\t{b}" for n, a, b in rows), encoding="utf-8-sig")
    log(f"비교 결과: {html}")
    return ActionResult(True, str(html))


def test_destination_action(log: LogFn) -> ActionResult:
    from app.dest_test import run_pending_destination

    ok, msg = run_pending_destination(log)
    return ActionResult(ok, msg)


def collect_f5_components(log: LogFn) -> ActionResult:
    from app.f5_components import collect_components, write_component_report

    items = collect_components(log)
    path = write_component_report(items, log)
    return ActionResult(True, str(path))


def analyze_f5_logs(log: LogFn) -> ActionResult:
    from app.f5_log_parse import analyze_logs, write_log_analysis

    hits = analyze_logs(log)
    path = write_log_analysis(hits, log)
    return ActionResult(True, str(path))


def monitor_vpn_connection(log: LogFn) -> ActionResult:
    from app.vpn_monitor import run_monitor

    result = run_monitor(log)
    return ActionResult(True, result.path)


def collect_security_status(log: LogFn) -> ActionResult:
    from app.security_status import collect_security_status as _collect

    path = _collect(log)
    return ActionResult(True, str(path))


def analyze_msi_failures(log: LogFn) -> ActionResult:
    from app.msi_analyze import analyze_msi_failures as _analyze

    path = _analyze(log)
    return ActionResult(True, str(path))


def collect_filtered_events(log: LogFn) -> ActionResult:
    from app.event_filter import collect_filtered_events as _collect

    path = _collect(log)
    return ActionResult(True, str(path))


def collect_endpoint_detail(log: LogFn) -> ActionResult:
    from app.endpoint_browser import collect_endpoint_detail as _collect

    path = _collect(log)
    return ActionResult(True, str(path))


def collect_browser_vpn_detail(log: LogFn) -> ActionResult:
    from app.endpoint_browser import collect_browser_vpn_detail as _collect

    path = _collect(log)
    return ActionResult(True, str(path))


def flush_dns(log: LogFn) -> ActionResult:
    log("DNS 캐시를 초기화합니다…")
    return _run(["ipconfig", "/flushdns"], log)


def restart_f5_processes(log: LogFn) -> ActionResult:
    from app.diagnose import safe_restart_edge_client

    ok = safe_restart_edge_client(log)
    return ActionResult(ok)


# action_id -> follow-up recheck action_ids
POST_FIX_RECHECKS: dict[str, list[str]] = {
    "remove_miniports": ["list_miniports"],
    "rescan_devices": ["list_miniports"],
    "restart_vpn_services": ["check_client_health"],
    "install_root_certs": ["check_client_health"],
    "restart_f5_processes": ["check_client_health"],
    # After delete: verify removal — do not run full health (Unhealthy would look like fix failure).
    "remove_edge_client": ["verify_edge_removed"],
    # After reinstall: verify install registration/binary — not generic health alone.
    "reinstall_edge_client": ["verify_edge_installed"],
}

IMPACT_NOTES: dict[str, str] = {
    "remove_miniports": (
        "WAN Miniport를 삭제합니다.\n"
        "· VPN 및 일부 원격 연결이 끊길 수 있습니다.\n"
        "· 삭제 후 장치 다시 검색이 필요할 수 있습니다."
    ),
    "netsh_reset": (
        "네트워크 설정을 초기화합니다.\n"
        "· 인터넷/VPN/원격지원 연결이 중단될 수 있습니다.\n"
        "· 사용자 지정 네트워크 설정이 변경될 수 있습니다.\n"
        "· 재부팅이 필요할 수 있습니다."
    ),
    "remove_edge_client": (
        "Edge Client를 삭제합니다.\n"
        "· VPN을 사용할 수 없게 됩니다.\n"
        "· 재설치 전까지 접속이 불가합니다."
    ),
    "reinstall_edge_client": (
        "Edge Client를 삭제 후 재설치합니다.\n"
        "· 선택한 고객사 배포 설치 파일을 사용합니다.\n"
        "· 진행 중 VPN을 사용할 수 없습니다.\n"
        "· 설치 안내에 따라 완료해야 합니다."
    ),
    "reboot_now": "PC를 재부팅합니다. 저장하지 않은 작업이 사라질 수 있습니다.",
    "run_dism_restore": "Windows 이미지 복구는 시간이 오래 걸리며 시스템 상태에 영향을 줄 수 있습니다.",
}


# Registry of callable actions for UI / workflows
ACTIONS: dict[str, Callable[[LogFn], ActionResult]] = {
    "ensure_work_folder": ensure_work_folder,
    "collect_client_info": lambda log: collect_client_info(log),
    "collect_f5_logs": collect_f5_logs,
    "remove_edge_client": remove_edge_client,
    "reinstall_edge_client": reinstall_edge_client,
    "launch_verified_installer": launch_verified_installer,
    "verify_edge_removed": verify_edge_removed,
    "verify_edge_installed": verify_edge_installed,
    "open_f5wininfo": open_f5wininfo,
    "list_miniports": list_miniports,
    "remove_miniports": remove_miniports,
    "rescan_devices": rescan_devices,
    "restart_vpn_services": restart_vpn_services,
    "run_sfc": run_sfc,
    "run_dism_scan": run_dism_scan,
    "run_dism_restore": run_dism_restore,
    "netsh_reset": netsh_reset,
    "install_root_certs": install_root_certs,
    "open_certmgr": open_certmgr,
    "open_services": open_services,
    "open_internet_options": open_internet_options,
    "disable_crl_check_hint": disable_crl_check_hint,
    "enable_tls12_hint": enable_tls12_hint,
    "open_workdir": open_workdir,
    "open_guide_pdf": open_guide_pdf,
    "reboot_now": reboot_now,
    "check_client_health": check_client_health,
    "collect_event_logs": collect_event_logs,
    "collect_reliability": collect_reliability,
    "open_event_viewer": open_event_viewer,
    "open_reliability_monitor": open_reliability_monitor,
    "analyze_environment": analyze_environment,
    "collect_support_pack": lambda log: collect_support_pack(log, include_f5_report=True),
    "snapshot_before_vpn": snapshot_before_vpn,
    "snapshot_after_vpn": snapshot_after_vpn,
    "compare_vpn_snapshots": compare_vpn_snapshots,
    "test_destination": test_destination_action,
    "collect_f5_components": collect_f5_components,
    "analyze_f5_logs": analyze_f5_logs,
    "monitor_vpn_connection": monitor_vpn_connection,
    "collect_security_status": collect_security_status,
    "analyze_msi_failures": analyze_msi_failures,
    "collect_filtered_events": collect_filtered_events,
    "collect_endpoint_detail": collect_endpoint_detail,
    "collect_browser_vpn_detail": collect_browser_vpn_detail,
    "flush_dns": flush_dns,
    "restart_f5_processes": restart_f5_processes,
}
