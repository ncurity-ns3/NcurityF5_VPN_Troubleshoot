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
F5_REQUIRED_SERVICES = ["F5 Networks Component Installer"]
F5_OPTIONAL_SERVICES = ["F5FltSrv", "F5TrafficSrv", "F5PrelogonHelperService64"]
EDGE_CLIENT_DIR = Path(r"C:\Program Files (x86)\F5 Networks\Edge Client")


@dataclass
class ActionResult:
    ok: bool
    message: str = ""
    skip_followup: bool = False
    # "" | "ok" | "partial" | "failed" | "reboot_needed" | "cancelled" | "recheck_failed" | "unknown"
    status_code: str = ""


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
        detail = err or out or f"exit={proc.returncode}"
        if f"{proc.returncode}" not in detail:
            detail = f"{detail} (exit={proc.returncode})"
        return ActionResult(False, detail)
    except subprocess.TimeoutExpired:
        log("  시간 초과")
        return ActionResult(False, "timeout")
    except Exception as exc:  # noqa: BLE001
        log(f"  오류: {exc}")
        return ActionResult(False, str(exc))


def ensure_work_folder(log: LogFn) -> ActionResult:
    from app.collect_session import prune_empty_work_jobs
    from app.paths import ensure_user_result_dirs, work_root, backups_dir, tools_dir, logs_dir

    path = ensure_user_result_dirs()
    # Ensure internal workspace dirs exist (not user-visible)
    work_root()
    backups_dir()
    tools_dir()
    logs_dir()
    # Drop leftover empty Work/<job_id> folders only (never non-empty / user results)
    try:
        n = prune_empty_work_jobs()
        if n:
            log(f"빈 내부 작업 폴더 {n}개 정리")
    except Exception:  # noqa: BLE001
        pass
    log(f"결과 폴더를 준비했습니다: {path}")
    return ActionResult(True, str(path))


def collect_client_info(log: LogFn, os_note: str = "") -> ActionResult:
    from app.collect_session import record_artifact
    from app.user_info import UserCaseInfo, get_user_info, is_session_case_confirmed
    from app.winproc import run_silent

    base = troubleshoot_dir() / "01_System"
    base.mkdir(parents=True, exist_ok=True)
    user = os.environ.get("USERNAME", "user")
    info_path = base / f"{user}_ClientInfo.txt"
    log("환경 정보를 수집하고 있습니다…")

    parts: list[str] = []
    ver = run_silent(["cmd.exe", "/c", "ver"], timeout=10)
    parts.append(_decode_console(ver.stdout).strip())
    parts.append(f"Date/Time : {time.strftime('%Y-%m-%d %H:%M:%S')}")
    parts.append("-" * 40)

    case = get_user_info() if is_session_case_confirmed() else UserCaseInfo()
    if case.user_id or case.issue_time or case.vpn_domain:
        parts.append(case.to_text())
    else:
        parts.append("===== 사용자 정보 =====")
        parts.append("(미입력)")
        parts.append("")
        log("사용자 정보가 없습니다. [사용자 정보]에서 입력해 주세요.")

    note = os_note or getattr(case, "os_note", "")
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

    succeeded, failures = _run_client_info_commands(parts, log)
    result = collect_client_info_finalize(info_path, parts, succeeded, failures, log)
    record_artifact(
        "collect_client_info",
        result.message or str(info_path),
        ok=result.ok,
        status_code=getattr(result, "status_code", "") or ("ok" if result.ok else "failed"),
    )
    return result


_SYSTEMINFO_KEY_PREFIXES = (
    "호스트 이름",
    "host name",
    "os 이름",
    "os name",
    "os 버전",
    "os version",
    "원래 설치 날짜",
    "original install date",
    "시스템 부팅 시간",
    "system boot time",
    "시스템 제조업체",
    "system manufacturer",
    "시스템 모델",
    "system model",
    "시스템 종류",
    "system type",
    "도메인",
    "domain",
    "로그온 서버",
    "logon server",
)


def _extract_systeminfo_summary(raw_text: str) -> str:
    """Locale-agnostic systeminfo summary (supports Korean & English Windows without cmd/findstr)."""
    matched: list[str] = []
    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        low = stripped.lower()
        if any(low.startswith(pref) for pref in _SYSTEMINFO_KEY_PREFIXES):
            matched.append(stripped)
    if matched:
        return "\n".join(matched)
    # Fallback for any other Windows display language: first 25 non-empty lines
    fallback = [ln.strip() for ln in raw_text.splitlines() if ln.strip()][:25]
    return "\n".join(fallback)


def is_process_elevated() -> bool:
    """Real OS administrator privilege check (never rely on UI hiding/warnings as access control)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def _collect_cmd_section(label: str, cmd: list[str], log: LogFn, *, summary_filter=None) -> tuple[bool, str, str]:
    """Run one read-only info command and validate exit code, stdout, and stderr."""
    from app.winproc import run_silent

    log(f"수집 중: {label}")
    try:
        r = run_silent(cmd, timeout=60)
    except Exception as exc:  # noqa: BLE001
        err_msg = f"명령 실행 예외: {exc}"
        log(f"  [실패] {label}: {err_msg}")
        return False, f"[{err_msg}]", err_msg

    out = _decode_console(r.stdout).strip()
    err = _decode_console(r.stderr).strip()
    if r.returncode != 0:
        reason = f"exit={r.returncode}" + (f" ({err[:160]})" if err else "")
        log(f"  [실패] {label}: {reason}")
        body = f"[수집 실패: {reason}]"
        if out:
            body += "\n" + out[:2000]
        return False, body, reason
    if not out:
        reason = f"출력 비어 있음" + (f" ({err[:160]})" if err else "")
        log(f"  [실패] {label}: {reason}")
        return False, f"[수집 실패: {reason}]", reason

    final_text = summary_filter(out) if summary_filter is not None else out
    if not final_text.strip():
        reason = "필터 후 유효 내용 없음"
        log(f"  [실패] {label}: {reason}")
        return False, f"[수집 실패: {reason}]", reason
    return True, final_text, ""


def _run_client_info_commands(parts: list[str], log: LogFn) -> tuple[int, list[str]]:
    succeeded = 0
    failures: list[str] = []
    specs = [
        ("systeminfo (요약)", ["systeminfo"], _extract_systeminfo_summary),
        ("ipconfig /all", ["ipconfig", "/all"], None),
        ("route print", ["route", "print"], None),
        ("netsh winhttp proxy", ["netsh", "winhttp", "show", "proxy"], None),
    ]
    for label, cmd, flt in specs:
        ok, body, reason = _collect_cmd_section(label, cmd, log, summary_filter=flt)
        parts.append(f"===== {label} =====")
        parts.append(body)
        parts.append("")
        if ok:
            succeeded += 1
        else:
            failures.append(f"{label}: {reason}")
    return succeeded, failures


def collect_client_info_finalize(
    info_path: Path, parts: list[str], succeeded: int, failures: list[str], log: LogFn
) -> ActionResult:
    from app.user_info import write_masked_text

    write_masked_text(info_path, "\n".join(parts))
    if succeeded > 0 and not failures:
        log(f"저장 완료: {info_path}")
        return ActionResult(True, str(info_path), status_code="ok")
    if succeeded > 0 and failures:
        msg = f"{info_path} (일부 항목 수집 실패: {'; '.join(failures)})"
        log(f"부분 수집 저장: {msg}")
        return ActionResult(False, msg, status_code="partial")
    msg = f"클라이언트 환경 정보 수집 실패 ({'; '.join(failures)})"
    log(msg)
    return ActionResult(False, msg, status_code="failed")


def _kill_f5wininfo() -> None:
    if sys.platform != "win32":
        return
    try:
        from app.winproc import run_silent

        run_silent(["taskkill", "/F", "/IM", "f5wininfo.exe"], timeout=15)
    except Exception:
        pass


def _f5_work_dir() -> Path:
    """Internal Tools folder for f5wininfo.exe — never the user Desktop results folder."""
    try:
        from app.paths import tools_dir

        path = tools_dir()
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


def _report_looks_complete(path: Path) -> bool:
    """An HTML report should contain a closing html tag before it counts as complete."""
    try:
        data = path.read_bytes()
    except OSError:
        return False
    if not data.strip():
        return False
    tail = data[-4096:].lower()
    if b"<html" in data[:4096].lower() or path.suffix.lower() in (".html", ".htm"):
        return b"</html>" in tail
    return True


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

    base = troubleshoot_dir() / "03_F5"
    base.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    from app.user_info import UserCaseInfo, is_session_case_confirmed

    case = get_user_info() if is_session_case_confirmed() else UserCaseInfo()
    tag = case.user_id.strip() if case.user_id.strip() else "user"
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in tag) or "user"
    out_path = base / f"F5_Report_{safe}_{stamp}.html"

    log("F5 로그를 생성하고 있습니다…")
    log("완료까지 수 분 정도 걸릴 수 있습니다.")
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
        exit_code = proc.returncode if proc is not None else None
        if ok and exit_code not in (0, None):
            log(f"F5 로그 생성 프로그램이 종료 코드 {exit_code}로 끝나 완료된 보고서로 보지 않습니다.")
            try:
                incomplete = out_path.with_name(out_path.stem + "_incomplete" + out_path.suffix)
                out_path.replace(incomplete)
                log(f"완료되지 않은 파일은 별도로 보관했습니다: {incomplete.name}")
            except OSError:
                pass
            from app.collect_session import record_artifact

            record_artifact("collect_f5_logs", "", ok=False, status_code="partial")
            return ActionResult(False, f"report incomplete (exit={exit_code})", status_code="partial")

        if ok and not _report_looks_complete(out_path):
            log("F5 보고서가 정상적으로 끝난 형식이 아니어서 수집 성공으로 보지 않습니다.")
            from app.collect_session import record_artifact

            record_artifact("collect_f5_logs", str(out_path), ok=False, status_code="partial")
            return ActionResult(False, "report incomplete", status_code="partial")

        if ok:
            log(f"완료: {out_path.name} ({out_path.stat().st_size:,} bytes)")
            log(f"저장 위치: {base}")
            from app.collect_session import record_artifact

            record_artifact("collect_f5_logs", str(out_path), ok=True, status_code="ok")
            return ActionResult(True, str(out_path))

        _delete_incomplete_report(out_path)
        log("F5 로그 생성에 실패했습니다.")
        from app.collect_session import record_artifact

        record_artifact("collect_f5_logs", "", ok=False, status_code="failed")
        return ActionResult(False, "report failed")
    except Exception as exc:  # noqa: BLE001
        _terminate_proc(proc)
        time.sleep(0.5)
        _delete_incomplete_report(out_path)
        log(f"실패: {exc}")
        from app.collect_session import record_artifact

        record_artifact("collect_f5_logs", "", ok=False, status_code="failed")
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
        from app.edge_install import peek_pending_installer
        from app.install_diagnostics import selected_installer_block

        pending = peek_pending_installer()
        if pending is not None:
            blocked = selected_installer_block(pending)
            if blocked:
                log(blocked)
                log("기존 Edge Client는 삭제하지 않았습니다.")
                return ActionResult(False, blocked, skip_followup=True, status_code="not_started")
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
        dbg("remove_f5wininfo_exit", f"finished={finished} exit={code}")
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
    """List WAN Miniport 8-type PnP status using shared diagnosis engine."""
    from app.diagnose import check_wan_miniport_hint

    log("WAN Miniport 8종 상태를 확인합니다…")
    res = check_wan_miniport_hint(log)
    log(f"  판정: [{res.status}] {res.user_detail}")
    for line in res.evidence:
        log(f"  · {line}")
    if res.status == "unknown":
        return ActionResult(False, res.user_detail, status_code="unknown")
    return ActionResult(res.status == "ok", res.user_detail, status_code="ok" if res.status == "ok" else "partial")


def _scan_and_verify_miniports(log: LogFn, wait_sec: float = 5.0) -> ActionResult:
    """Run pnputil /scan-devices and verify all 8 WAN Miniport types via PnP."""
    from app.diagnose import check_wan_miniport_hint

    log("네트워크 어댑터를 다시 검색합니다 (pnputil /scan-devices)…")
    scan_res = _run(["pnputil", "/scan-devices"], log, timeout=60)
    if wait_sec > 0:
        time.sleep(wait_sec)
    verify = check_wan_miniport_hint(log)
    log(f"재검색 후 WAN Miniport 검증: [{verify.status}] {verify.user_detail}")
    for line in verify.evidence:
        log(f"  · {line}")

    if not scan_res.ok:
        return ActionResult(
            False,
            f"장치 재검색 명령 실패({scan_res.message}); 현재 상태: {verify.user_detail}",
            status_code="failed",
        )
    if verify.status == "ok":
        return ActionResult(True, verify.user_detail, status_code="ok")
    if verify.status == "unknown":
        return ActionResult(
            False,
            "장치 재검색은 실행되었으나 복구 후 상태를 확인할 수 없습니다.",
            status_code="unknown",
        )
    if verify.status == "suspect":
        return ActionResult(
            False,
            f"부분 복구/추가 확인 필요: {verify.user_detail}",
            status_code="partial",
        )
    # Devices still missing or errored after scan — do NOT claim reboot guarantees resolution
    log(
        "재검색 후에도 일부 WAN Miniport가 누락 또는 오류 상태입니다. "
        "PC 재부팅 후 상태를 다시 확인해야 하며, 재부팅 후에도 동일하면 드라이버·OS 네트워크 스택 추가 점검이 필요합니다."
    )
    return ActionResult(
        False,
        f"복구 미완료(재부팅 후 재확인 및 추가 점검 필요): {verify.user_detail}",
        status_code="reboot_needed",
    )


def _remove_selected_miniports(
    instance_ids: list[str],
    log: LogFn,
    *,
    cancel_check: Callable[[], bool] | None = None,
) -> tuple[list[str], list[str], list[str], bool]:
    """Remove specified Miniport Instance IDs; return (removed, already_absent, failed, cancelled)."""
    removed: list[str] = []
    already_absent: list[str] = []
    failed: list[str] = []
    cancelled = False

    for mid in instance_ids:
        if cancel_check and cancel_check():
            log("취소 요청 감지 — 추가 삭제를 중단하고 이미 삭제된 장치 복구(재검색)를 진행합니다.")
            cancelled = True
            break
        r = _run(["pnputil", "/remove-device", mid], log, timeout=30)
        msg_low = (r.message or "").lower()
        if r.ok:
            removed.append(mid)
        elif any(tok in msg_low for tok in ("no matching", "not found", "찾을 수 없", "일치하는 장치")):
            already_absent.append(mid)
            log(f"  이미 미존재: {mid}")
        else:
            failed.append(f"{mid} ({r.message})")
            log(f"  삭제 실패: {mid} — {r.message}")
    return removed, already_absent, failed, cancelled


def _finalize_miniport_removal_result(
    *,
    failed: list[str],
    cancelled: bool,
    remove_exc: Exception | None,
    scan_res: ActionResult,
) -> ActionResult:
    """Classify final Miniport recovery outcome without hiding incomplete recovery or rescan failures."""
    if remove_exc is not None:
        return ActionResult(
            False,
            f"장치 삭제 중 예외 발생({remove_exc}); 필수 재검색 결과: {scan_res.message}",
            status_code="partial_reboot" if scan_res.status_code == "reboot_needed" else "failed",
            skip_followup=True,
        )
    if cancelled:
        if scan_res.ok:
            return ActionResult(
                False,
                f"작업 취소됨(이미 삭제된 장치 재검색 및 정상 확인 완료: {scan_res.message})",
                status_code="cancelled",
                skip_followup=True,
            )
        # Never hide failed/incomplete post-cancel recovery under plain 'cancelled'
        return ActionResult(
            False,
            f"작업 취소 후 필수 재검색·복구 미완료: {scan_res.message}. "
            "장치 관리자에서 네트워크 어댑터 재검색 또는 재부팅 후 상태를 확인하세요.",
            status_code="partial_reboot" if scan_res.status_code == "reboot_needed" else "failed",
            skip_followup=True,
        )
    if failed and scan_res.ok:
        return ActionResult(
            False,
            f"일부 장치 삭제 실패({len(failed)}건) 후 재검색 결과: {scan_res.message}",
            status_code="partial",
            skip_followup=True,
        )
    if failed and not scan_res.ok:
        code = "partial_reboot" if scan_res.status_code == "reboot_needed" else (scan_res.status_code or "failed")
        return ActionResult(
            False,
            f"장치 삭제 일부 실패({len(failed)}건) 및 복구 미완료: {scan_res.message}",
            status_code=code,
            skip_followup=True,
        )
    return ActionResult(
        scan_res.ok,
        scan_res.message,
        status_code=scan_res.status_code,
        skip_followup=True,
    )


def remove_miniports(
    log: LogFn,
    *,
    cancel_check: Callable[[], bool] | None = None,
) -> ActionResult:
    """Safe WAN Miniport recovery. Healthy devices are not removed.

    initializing and full_bat workflows still call this name, but the action
    now uses the same diagnosis-based repair as the user recovery path.
    """
    log("WAN Miniport 전체 삭제는 사용하지 않습니다. 확인된 누락·오류만 복구합니다.")
    return repair_wan_miniports(log, cancel_check=cancel_check)


def rescan_devices(log: LogFn) -> ActionResult:
    """Rescan PnP devices and verify WAN Miniport 8-type status (not exit code alone)."""
    return _scan_and_verify_miniports(log)


def repair_wan_miniports(
    log: LogFn,
    *,
    cancel_check: Callable[[], bool] | None = None,
    force_full_reinstall: bool = False,
) -> ActionResult:
    """Unified safe WAN Miniport recovery.

    - Inspects 8 Miniport types first.
    - Uses diagnose.classify_miniport_device, the same decision as the diagnosis.
      Disabled, unknown, conflicting, and code 22 devices are never removed.
    - When all 8 are healthy (Started, no error/duplicate), skips unnecessary deletion.
      ``force_full_reinstall=True`` does not authorize deleting healthy devices.
    - Never falls back to blind MINIPORT_IDS on enumeration/parsing failure.
    - Preserves one healthy instance per type when cleaning duplicates.
    - If devices are only missing (no active errored/duplicate devices), tries rescan-only first.
    - ALWAYS runs mandatory rescan + PnP verification even on exception, cancel, or partial failure.
    """
    from app.diagnose import (
        _evaluate_wan_miniports,
        _parse_pnputil_net_devices,
        check_wan_miniport_hint,
        classify_miniport_device,
    )
    from app.winproc import run_silent

    log("WAN Miniport 복구 전 현재 8종 상태를 진단합니다…")
    pre = check_wan_miniport_hint(log)
    log(f"사전 진단: [{pre.status}] {pre.user_detail}")
    if pre.status == "unknown":
        return ActionResult(
            False,
            f"사전 진단 불가로 안전을 위해 삭제를 진행하지 않습니다: {pre.user_detail}",
            status_code="unknown",
            skip_followup=True,
        )

    try:
        r_enum = run_silent(["pnputil", "/enum-devices", "/class", "Net", "/ids"], timeout=20)
        raw_text = _decode_console(r_enum.stdout)
    except Exception as exc:  # noqa: BLE001
        log(f"장치 목록 조회 실패: {exc} — 삭제를 중단합니다.")
        return ActionResult(False, f"장치 목록 조회 실패: {exc}", status_code="unknown", skip_followup=True)

    if r_enum.returncode != 0 or not raw_text.strip():
        log(f"장치 목록 조회 실패(exit={r_enum.returncode}) — 안전을 위해 삭제를 중단합니다.")
        return ActionResult(
            False,
            f"장치 목록 조회 실패(exit={r_enum.returncode})로 안전을 위해 삭제를 중단합니다.",
            status_code="unknown",
            skip_followup=True,
        )

    devs = _parse_pnputil_net_devices(raw_text)
    if not devs:
        log("네트워크 장치 목록 파싱 실패 — 안전을 위해 삭제를 중단합니다.")
        return ActionResult(
            False,
            "장치 목록 파싱 실패로 안전을 위해 삭제를 중단합니다.",
            status_code="unknown",
            skip_followup=True,
        )

    # The list was read again, so judge this list with the same rules as the diagnosis.
    current = _evaluate_wan_miniports(devs)
    if current.status == "unknown":
        log(f"장치 상태를 확정할 수 없어 삭제를 진행하지 않습니다: {current.user_detail}")
        return ActionResult(
            False,
            f"장치 상태를 확정할 수 없어 삭제를 진행하지 않습니다: {current.user_detail}",
            status_code="unknown",
            skip_followup=True,
        )

    errored_ids: list[str] = []
    healthy_count: dict[str, int] = {}
    for dev in devs:
        verdict = classify_miniport_device(dev)
        inst = str(dev.get("instance_id") or "")
        if verdict.removable and inst:
            errored_ids.append(inst)
        elif verdict.kind == "healthy":
            healthy_count[verdict.type_name] = healthy_count.get(verdict.type_name, 0) + 1
        elif verdict.kind == "protected":
            log(f"제거하지 않음: {verdict.type_name or inst} — {verdict.reason} (상태: {verdict.status or '확인 불가'})")
    for mtype, count in healthy_count.items():
        if count > 1:
            log(
                f"중복 장치 감지({mtype}): 정상 상태의 중복 장치는 일반 복구에서 제거하지 않습니다. "
                f"장치 {count}개를 그대로 둡니다."
            )

    if force_full_reinstall:
        log("정상 장치를 포함한 전체 삭제는 허용하지 않습니다. 확인된 오류 장치만 대상으로 합니다.")

    # All 8 types healthy & no errored devices -> NEVER delete healthy devices
    if current.status == "ok" and not errored_ids:
        log("WAN Miniport 8종이 모두 정상(Started) 상태이므로 불필요한 삭제를 수행하지 않습니다.")
        return ActionResult(
            True,
            "WAN Miniport 8종 모두 정상 상태 — 불필요한 삭제를 건너뛰었습니다.",
            status_code="ok",
            skip_followup=True,
        )

    # Missing-only case: avoid unnecessary deletion of healthy Miniports — rescan first!
    if not errored_ids and current.status == "pc_issue":
        log("오류/중복 장치가 없고 일부 장치만 누락되어 불필요한 전체 삭제 없이 장치 재검색을 먼저 시도합니다.")
        first_scan = _scan_and_verify_miniports(log)
        if first_scan.ok:
            return first_scan
        log(
            "단순 재검색만으로 누락 장치가 복구되지 않았습니다. "
            "재부팅 후 재확인하거나 드라이버·OS 네트워크 스택 점검이 필요합니다."
        )
        return first_scan

    targets = list(dict.fromkeys(errored_ids))

    if not targets:
        return _scan_and_verify_miniports(log)

    log(f"대상 WAN Miniport {len(targets)}개를 제거한 뒤 필수 재검색을 수행합니다.")
    removed: list[str] = []
    already_absent: list[str] = []
    failed: list[str] = []
    cancelled = False
    remove_exc: Exception | None = None
    try:
        removed, already_absent, failed, cancelled = _remove_selected_miniports(
            targets, log, cancel_check=cancel_check
        )
    except Exception as exc:  # noqa: BLE001
        remove_exc = exc
        log(f"장치 삭제 중 예외 발생: {exc} — 이미 삭제된 장치 복구를 위해 필수 재검색을 진행합니다.")
    finally:
        log(
            f"삭제 요약 — 성공: {len(removed)}, 이미 미존재: {len(already_absent)}, 실패: {len(failed)}"
        )
        # Mandatory rescan even on exception, cancel, or partial removal failure
        scan_res = _scan_and_verify_miniports(log)

    return _finalize_miniport_removal_result(
        failed=failed,
        cancelled=cancelled,
        remove_exc=remove_exc,
        scan_res=scan_res,
    )


def _query_service_state(name: str) -> str:
    """Query actual Windows service state via sc query, checking exit code first."""
    from app.winproc import run_silent

    try:
        r = run_silent(["sc", "query", name], timeout=10)
        if r.returncode != 0:
            return "ERROR"
        out = _decode_console(r.stdout)
        for tok in ("STOP_PENDING", "START_PENDING", "RUNNING", "STOPPED", "PAUSED"):
            if tok in out:
                return tok
        return "UNKNOWN"
    except Exception:  # noqa: BLE001
        return "ERROR"


def _wait_service_detail(name: str, goal: str, log: LogFn, retries: int = 30) -> tuple[bool, str]:
    """Wait until `sc query <name>` succeeds (rc=0) and reports `goal`. Returns (reached, last_state)."""
    last_state = "UNKNOWN"
    for _ in range(retries):
        state = _query_service_state(name)
        last_state = state
        if state == "ERROR":
            log(f"  {name}: 상태 조회 실패(sc query 오류)")
            return False, "ERROR"
        if state == goal:
            log(f"  {name}: {goal} 도달 확인")
            return True, state
        time.sleep(1)
    if goal == "STOPPED" and last_state == "STOP_PENDING":
        log(
            f"  {name}: STOP_PENDING 상태로 {retries}초 동안 중지가 완료되지 않았습니다. "
            "복구 미완료 상태이며 PC 재부팅 또는 관리자 확인이 필요합니다."
        )
    else:
        log(f"  {name}: {goal} 상태 도달 시간 초과 ({retries}초, 현재 상태: {last_state})")
    return False, last_state


def _wait_service(name: str, goal: str, log: LogFn, retries: int = 30) -> bool:
    """Wait until `sc query <name>` reports `goal`. Returns True only if reached."""
    reached, _last = _wait_service_detail(name, goal, log, retries=retries)
    return reached


def _recover_services(
    service_names: list[str],
    log: LogFn,
    *,
    optional_names: set[str] | None = None,
    label: str = "서비스",
    restart_if_all_running: bool = False,
) -> ActionResult:
    """Pre-check and safely recover target services.

    - Never runs sc stop/start when status or start type is ERROR/UNKNOWN.
    - Never alters DISABLED start type without consent.
    - When some services are abnormal (stopped/missing/etc.), avoids unnecessarily stopping
      unrelated healthy RUNNING services.
    - Verifies actual exit code and target state (handling STOP_PENDING timeouts explicitly).
    """
    from app.health import _service_info

    optional = optional_names or set()
    succeeded: list[str] = []
    preserved_healthy: list[str] = []
    failed: list[str] = []
    skipped_optional: list[str] = []

    pre_states: list[tuple[str, str, str]] = []
    for name in service_names:
        status, start = _service_info(name)
        log(f"[{name}] 사전 상태: {status} (시작유형: {start or '?'})")
        pre_states.append((name, status, start))

    # Determine whether any installed service is non-running/problematic so we don't needlessly
    # restart healthy sibling services when repairing specific stopped/failed services.
    has_non_running = any(
        (status != "RUNNING") and not (status == "MISSING" and name in optional)
        for name, status, _start in pre_states
    )

    for name, status, start in pre_states:
        if status == "MISSING":
            if name in optional:
                log(f"  [{name}] 선택 서비스 미설치 — 건너뜁니다.")
                skipped_optional.append(name)
            else:
                log(f"  [{name}] 필수 서비스 미설치")
                failed.append(f"{name}(미설치)")
            continue
        if status in ("ERROR", "UNKNOWN") or start in ("", "UNKNOWN"):
            log(
                f"  [{name}] 상태 또는 시작 유형을 확인할 수 없어({status}/{start or '?'}) "
                "임의로 중지·시작하지 않습니다."
            )
            failed.append(f"{name}(확인 불가)")
            continue
        if start == "DISABLED":
            log(f"  [{name}] 비활성화(DISABLED) 상태입니다. 사용자 동의 없이 시작 유형을 변경하지 않습니다.")
            failed.append(f"{name}(비활성화)")
            continue
        if status == "STOP_PENDING":
            log(
                f"  [{name}] 이미 STOP_PENDING 상태로 멈춰 있습니다. "
                "강제 시작을 시도하지 않으며 재부팅 또는 관리자 확인이 필요합니다."
            )
            failed.append(f"{name}(STOP_PENDING)")
            continue

        # Recheck immediately before any change. A service that recovered after
        # diagnosis must be left unchanged.
        status, start = _service_info(name)
        if status == "RUNNING":
            log(f"  [{name}] 실행 직전 확인 결과 정상 실행 중(RUNNING) — 변경하지 않습니다.")
            preserved_healthy.append(name)
            continue
        if status in ("ERROR", "UNKNOWN") or start in ("", "UNKNOWN"):
            log(
                f"  [{name}] 실행 직전 상태 또는 시작 유형을 확인할 수 없어({status}/{start or '?'}) "
                "임의로 중지·시작하지 않습니다."
            )
            failed.append(f"{name}(확인 불가)")
            continue
        if start == "DISABLED":
            log(f"  [{name}] 실행 직전 비활성화(DISABLED) 상태입니다. 시작 유형을 변경하지 않습니다.")
            failed.append(f"{name}(비활성화)")
            continue
        if status == "STOP_PENDING":
            log(f"  [{name}] 실행 직전 STOP_PENDING 상태입니다. 강제 시작을 시도하지 않습니다.")
            failed.append(f"{name}(STOP_PENDING)")
            continue

        # Stop only if currently RUNNING (avoid spurious 1062 errors on already-stopped services)
        if status == "RUNNING":
            stop_res = _run(["sc", "stop", name], log, timeout=20)
            stop_msg = (stop_res.message or "").lower()
            already_stopped = "1062" in stop_msg
            if not stop_res.ok and not already_stopped:
                log(f"  [{name}] 중지 명령 실패: {stop_res.message}")
                failed.append(f"{name}(중지 실패)")
                continue
            stopped_ok, last_state = _wait_service_detail(name, "STOPPED", log, retries=25)
            if not stopped_ok:
                reason = "STOP_PENDING 시간 초과" if last_state == "STOP_PENDING" else f"중지 시간 초과({last_state})"
                failed.append(f"{name}({reason})")
                continue
        elif status == "STOPPED" and start == "MANUAL":
            log(
                f"  [{name}] 수동(MANUAL) 중지 상태입니다. "
                "사용하지 않을 때 중지되어 있을 수 있어 임의로 시작하지 않습니다."
            )
            preserved_healthy.append(name)
            continue
        else:
            log(f"  [{name}] 현재 상태({status}) — 시작을 시도합니다.")

        start_res = _run(["sc", "start", name], log, timeout=20)
        start_msg = (start_res.message or "").lower()
        already_running = "1056" in start_msg
        if not start_res.ok and not already_running:
            log(f"  [{name}] 시작 명령 실패: {start_res.message}")
            failed.append(f"{name}(시작 실패)")
            continue
        started_ok, last_state = _wait_service_detail(name, "RUNNING", log, retries=30)
        if not started_ok:
            failed.append(f"{name}(시작 시간 초과:{last_state})")
            continue
        succeeded.append(name)

    ok_names = succeeded + preserved_healthy
    if not ok_names and not failed:
        return ActionResult(True, f"{label}: 대상 서비스 없음(선택 구성 미설치)", status_code="ok")
    if failed and ok_names:
        parts = []
        if succeeded:
            parts.append(f"복구: {', '.join(succeeded)}")
        if preserved_healthy:
            parts.append(f"정상 유지: {', '.join(preserved_healthy)}")
        msg = f"{label} 부분 복구 — {' / '.join(parts)} / 실패: {', '.join(failed)}"
        log(msg)
        return ActionResult(False, msg, status_code="partial")
    if failed:
        msg = f"{label} 복구 실패 — {', '.join(failed)}"
        log(msg)
        return ActionResult(False, msg, status_code="failed")
    parts = []
    if succeeded:
        parts.append(f"복구 완료: {', '.join(succeeded)}")
    if preserved_healthy:
        parts.append(f"정상 유지: {', '.join(preserved_healthy)}")
    msg = f"{label} 완료 — {' / '.join(parts)}"
    log(msg)
    return ActionResult(True, msg, status_code="ok")


_RECOVERY_SERVICE_TARGETS: dict[str, list[str]] = {}


def set_recovery_service_targets(mapping: dict[str, list[str]] | None) -> None:
    _RECOVERY_SERVICE_TARGETS.clear()
    if mapping:
        _RECOVERY_SERVICE_TARGETS.update({key: list(value) for key, value in mapping.items()})


def _targeted_service_names(action_id: str, allowed: list[str], explicit: list[str] | None) -> list[str] | None:
    if explicit is not None:
        chosen = explicit
    elif action_id in _RECOVERY_SERVICE_TARGETS:
        chosen = _RECOVERY_SERVICE_TARGETS[action_id]
    else:
        return None
    allowed_set = set(allowed)
    return [name for name in chosen if name in allowed_set]


def restart_vpn_services(log: LogFn, service_names: list[str] | None = None) -> ActionResult:
    """Restart Windows VPN support services (RasMan, TapiSrv, SstpSvc) with verification."""
    log("Windows VPN 지원 서비스(RasMan, TapiSrv, SstpSvc) 복구를 시작합니다.")
    targeted = _targeted_service_names("restart_vpn_services", VPN_SERVICES, service_names)
    if targeted is not None and not targeted:
        log("진단에서 이상이 확인된 Windows VPN 서비스가 없어 변경하지 않습니다.")
        return ActionResult(True, "복구 대상 서비스 없음", status_code="ok", skip_followup=True)
    return _recover_services(targeted or VPN_SERVICES, log, label="Windows VPN 서비스")


def restart_f5_services(log: LogFn, service_names: list[str] | None = None) -> ActionResult:
    """Restart installed F5 services (Component Installer + installed optional services) with verification."""
    log("F5 VPN 서비스 복구를 시작합니다 (미설치 선택 서비스는 건너뜁니다).")
    allowed = [*F5_REQUIRED_SERVICES, *F5_OPTIONAL_SERVICES]
    targeted = _targeted_service_names("restart_f5_services", allowed, service_names)
    if targeted is not None and not targeted:
        log("진단에서 이상이 확인된 F5 서비스가 없어 변경하지 않습니다.")
        return ActionResult(True, "복구 대상 서비스 없음", status_code="ok", skip_followup=True)
    return _recover_services(
        targeted or allowed,
        log,
        optional_names=set(F5_OPTIONAL_SERVICES),
        label="F5 서비스",
    )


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


def _collect_and_save_net_backup(log: LogFn) -> tuple[bool, Path | None, str]:
    """Strictly collect and persist essential network configuration before netsh reset.

    Requires both `ipconfig /all` and `route print` to succeed with non-empty output,
    plus gathers DHCP/static IP (`netsh interface ip show config`) and proxy settings
    for manual recovery. Aborts reset if collection or file save fails.
    """
    import json
    import re

    from app.net_snapshot import _parse_ipconfig, _user_proxy, _winhttp_proxy
    from app.winproc import run_silent

    try:
        r_ip = run_silent(["ipconfig", "/all"], timeout=60)
    except Exception as exc:  # noqa: BLE001
        return False, None, f"ipconfig /all 실행 실패: {exc}"
    text_ip = _decode_console(r_ip.stdout).strip()
    if r_ip.returncode != 0 or not text_ip:
        err = _decode_console(r_ip.stderr).strip()
        return False, None, f"ipconfig /all 수집 실패 (exit={r_ip.returncode}, {err or '출력 없음'})"

    try:
        r_rt = run_silent(["route", "print"], timeout=60)
    except Exception as exc:  # noqa: BLE001
        return False, None, f"route print 실행 실패: {exc}"
    text_rt = _decode_console(r_rt.stdout).strip()
    if r_rt.returncode != 0 or not text_rt:
        err = _decode_console(r_rt.stderr).strip()
        return False, None, f"route print 수집 실패 (exit={r_rt.returncode}, {err or '출력 없음'})"

    # Extra explicit interface IP/DHCP/DNS detail for manual restoration
    netsh_cfg_text = ""
    try:
        r_cfg = run_silent(["netsh", "interface", "ip", "show", "config"], timeout=30)
        if r_cfg.returncode == 0:
            netsh_cfg_text = _decode_console(r_cfg.stdout).strip()
        if r_cfg.returncode != 0 or not netsh_cfg_text:
            return False, None, (
                f"netsh interface ip show config 수집 실패 (exit={r_cfg.returncode}). "
                "고정 IP 등의 복원 근거가 부족하여 초기화를 진행하지 않습니다."
            )
    except Exception as exc:  # noqa: BLE001
        return False, None, f"netsh interface ip show config 수집 실패: {exc}"

    adapters, ipv4, gws, dns, vpn = _parse_ipconfig(text_ip)
    dhcp_lines = [
        line.strip()
        for line in text_ip.splitlines()
        if re.search(r"(DHCP\s*(사용|Enabled))", line, re.I)
    ]
    enable, server = _user_proxy()
    payload = {
        "label": "네트워크 초기화 전 필수 백업",
        "captured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "auto_restore_supported": False,
        "adapters": adapters,
        "ipv4_addrs": ipv4,
        "dhcp_settings": dhcp_lines,
        "default_gateways": gws,
        "dns_servers": dns,
        "vpn_adapter_present": vpn or ("F5 Networks VPN Adapter" in text_ip),
        "winhttp_proxy": _winhttp_proxy(),
        "user_proxy_enable": enable,
        "user_proxy_server": server,
        "raw_ipconfig": text_ip,
        "raw_route": text_rt,
        "raw_netsh_ip_config": netsh_cfg_text,
    }

    try:
        from app.user_info import redact_json_value

        backup_dir = troubleshoot_dir() / "06_Recovery"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        backup_path = backup_dir / f"net_backup_before_reset_{stamp}.json"
        backup_path.write_text(
            json.dumps(redact_json_value(payload), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if not backup_path.exists() or backup_path.stat().st_size == 0:
            return False, None, "백업 파일이 정상적으로 생성되지 않았습니다."
    except Exception as exc:  # noqa: BLE001
        return False, None, f"백업 파일 저장 실패: {exc}"

    return True, backup_path, "ok"


def netsh_reset(log: LogFn) -> ActionResult:
    """Strictly back up current network settings first; abort reset if backup fails."""
    log("네트워크 초기화 전 현재 네트워크 설정(고정 IP/DHCP/DNS/게이트웨이/라우팅/프록시)을 백업 수집합니다…")
    backup_ok, backup_path, backup_reason = _collect_and_save_net_backup(log)
    if not backup_ok or backup_path is None:
        msg = f"사전 네트워크 설정 백업 실패로 초기화를 중단합니다: {backup_reason}"
        log(msg)
        return ActionResult(False, msg, status_code="failed")

    log(f"사전 네트워크 설정 백업 저장 완료: {backup_path}")
    log("※ 백업 파일은 참고·수동 복원용이며 자동 복원은 제공되지 않습니다.")

    log("네트워크 설정 초기화를 실행합니다 (원격지원 중 통신이 끊길 수 있습니다).")
    ip_res = _run(["netsh", "int", "ip", "reset"], log, timeout=60)
    ws_res = _run(["netsh", "winsock", "reset"], log, timeout=60)
    log(
        f"실행 결과 — TCP/IP 초기화: {'성공' if ip_res.ok else f'실패({ip_res.message})'} / "
        f"Winsock 초기화: {'성공' if ws_res.ok else f'실패({ws_res.message})'}"
    )

    if ip_res.ok and ws_res.ok:
        msg = "네트워크 초기화 명령 실행 완료 — 재부팅 전까지 최종 복구 완료가 아닙니다. PC를 재부팅해 주세요."
        log(msg)
        return ActionResult(True, msg, status_code="reboot_needed")
    if ip_res.ok or ws_res.ok:
        msg = (
            f"네트워크 초기화 부분 실패(재부팅 필요) — "
            f"IP={'성공' if ip_res.ok else '실패'}, Winsock={'성공' if ws_res.ok else '실패'}. "
            "일부 설정이 이미 변경되어 재부팅 후 실패 항목 및 네트워크 설정을 수동 확인해야 합니다."
        )
        log(msg)
        return ActionResult(False, msg, status_code="partial_reboot")
    msg = f"네트워크 초기화 실패 — IP({ip_res.message}), Winsock({ws_res.message})"
    log(msg)
    return ActionResult(False, msg, status_code="failed")


# Official Sectigo Code Signing certificate specs shared by diagnosis & installation.
# Provenance: Sectigo Public Code Signing PKI chain required for Sectigo-signed F5 BIG-IP Edge Client
# installers (bundled DER files under resources/certs/*.cer, SHA-256 & SHA-1 pinned from official DER).
# Tuple: (stem, store_name, label, official_sha256_upper, official_sha1_upper, subject_cn, provenance)
CERT_SPECS: list[tuple[str, str, str, str, str, str, str]] = [
    (
        "sectigo_public_code_signing_root_r46",
        "Root",
        "Sectigo Public Code Signing Root R46 → 신뢰할 수 있는 루트 인증 기관",
        "7E76260AE69A55D3F060B0FD18B2A8C01443C87B60791030C9FA0B0585101A38",
        "CCBBF9E1485AF63CE47ABF8E9E648C2504FC319D",
        "Sectigo Public Code Signing Root R46",
        "Sectigo Public PKI / F5 Edge Client 공식 번들(resources/certs/sectigo_public_code_signing_root_r46.cer)",
    ),
    (
        "sectigo_public_code_signing_ca_ev_r36",
        "CA",
        "Sectigo Public Code Signing CA EV R36 → 중간 인증 기관",
        "384E9F98355A133565EB03083B79E71A46F00C21352ED7C06990D841228CBE88",
        "0185FF9961FF0AA2E431817948C28E83D3F3EC70",
        "Sectigo Public Code Signing CA EV R36",
        "Sectigo Public PKI / F5 Edge Client 공식 번들(resources/certs/sectigo_public_code_signing_ca_ev_r36.cer)",
    ),
]
# Backward-compatible alias
_CERT_STORE_MAP = CERT_SPECS


def _cert_der_hashes(cer: Path) -> tuple[str, str]:
    """Compute (SHA-256, SHA-1) fingerprints of a DER or PEM X.509 certificate file."""
    import hashlib
    import ssl

    raw = cer.read_bytes()
    if b"-----BEGIN CERTIFICATE-----" in raw:
        der = ssl.PEM_cert_to_DER_cert(raw.decode("ascii", errors="strict"))
    else:
        der = raw
    return (
        hashlib.sha256(der).hexdigest().upper(),
        hashlib.sha1(der).hexdigest().upper(),  # noqa: S324 - Windows certutil store thumbprint
    )


def _cert_der_sha256(cer: Path) -> str:
    """Compute SHA-256 fingerprint of a DER or PEM X.509 certificate file."""
    return _cert_der_hashes(cer)[0]


def _verify_cert_in_store(
    cn: str,
    expected_sha256: str,
    store: str,
    user: bool,
    *,
    expected_sha1: str = "",
) -> bool | None:
    """Verify exact certificate presence in Windows store via certutil.

    Matches cryptographic thumbprint (SHA-256 or Windows certutil SHA-1 hash),
    not filename or CN alone. Returns None on store query failure.
    """
    from app.winproc import run_silent

    cmd = ["certutil", "-user", "-store", store] if user else ["certutil", "-store", store]
    try:
        r = run_silent(cmd, timeout=25)
    except Exception:  # noqa: BLE001
        return None
    if r.returncode != 0:
        return None
    out = _decode_console(r.stdout)
    compact = out.replace(" ", "").replace(":", "").upper()
    if expected_sha256 and expected_sha256.upper() in compact:
        return True
    if expected_sha1 and expected_sha1.upper() in compact:
        return True
    return False


def _import_cert_silent(cer: Path, scope: str, store: str, log: LogFn) -> bool:
    """Import via hidden PowerShell Import-Certificate with strict error detection."""
    from app.winproc import run_powershell_silent

    loc = f"Cert:\\{scope}\\{store}"
    path_ps = str(cer).replace("'", "''")
    ps = (
        "$ErrorActionPreference = 'Stop'; "
        f"$c = Import-Certificate -FilePath '{path_ps}' -CertStoreLocation '{loc}'; "
        "if ($null -eq $c) { exit 2 }; 'IMPORTED_OK'"
    )
    log(f"인증서 등록: {cer.name} → {scope}\\{store}")
    try:
        r = run_powershell_silent(ps, timeout=30)
        out = _decode_console(r.stdout).strip()
        err = _decode_console(r.stderr).strip()
        if r.returncode == 0 and "IMPORTED_OK" in out:
            return True
        log(f"  등록 실패({scope}\\{store}): {err or out or f'exit={r.returncode}'}")
        return False
    except Exception as exc:  # noqa: BLE001
        log(f"  등록 오류({scope}\\{store}): {exc}")
        return False


def install_root_certs(log: LogFn) -> ActionResult:
    """Atomically pre-verify ALL official Sectigo certs before modifying any store,
    install only into required LocalMachine stores, and re-verify by thumbprint."""
    cert_dir = resource_path("certs")

    # Phase 1: Validate ALL required certificate files & fingerprints BEFORE any store mutation
    validated: list[tuple[Path, str, str, str, str, str]] = []
    pre_errors: list[str] = []
    for stem, store, label, expected_sha256, expected_sha1, cn, provenance in CERT_SPECS:
        cer = cert_dir / f"{stem}.cer"
        if not cer.exists():
            for ext in (".crt", ".pem"):
                alt = cert_dir / f"{stem}{ext}"
                if alt.exists():
                    cer = alt
                    break
        if not cer.exists():
            log(f"사전 검증 실패 — 인증서 파일 없음: {stem}.cer (출처: {provenance})")
            pre_errors.append(f"{stem}(파일 없음)")
            continue
        try:
            actual_sha256, actual_sha1 = _cert_der_hashes(cer)
        except Exception as exc:  # noqa: BLE001
            log(f"사전 검증 실패 — 인증서 파싱 오류({cer.name}): {exc}")
            pre_errors.append(f"{cer.name}(파싱 실패)")
            continue
        if actual_sha256 != expected_sha256 or actual_sha1 != expected_sha1:
            log(
                f"사전 검증 실패 — SHA-256/SHA-1 지문 불일치({cer.name})\n"
                f"  출처: {provenance}\n"
                f"  기대 SHA-256: {expected_sha256}\n  실제 SHA-256: {actual_sha256}"
            )
            pre_errors.append(f"{cer.name}(지문 불일치)")
            continue
        log(f"사전 검증 통과: {label} [SHA-256 일치 · {provenance}]")
        validated.append((cer, store, label, expected_sha256, expected_sha1, cn))

    if pre_errors or len(validated) != len(CERT_SPECS):
        msg = "인증서 사전 검증 실패로 저장소 변경 없이 중단합니다: " + ", ".join(pre_errors)
        log(msg)
        return ActionResult(False, msg, status_code="failed")

    # Phase 2: Register ONLY into needed LocalMachine stores; never hide LocalMachine failure behind CurrentUser
    machine_all_ok = True
    any_succeeded = False
    failures: list[str] = []

    for cer, store, label, expected_sha256, expected_sha1, cn in validated:
        already_lm = _verify_cert_in_store(
            cn, expected_sha256, store, user=False, expected_sha1=expected_sha1
        )
        if already_lm is True:
            any_succeeded = True
            log(f"  LocalMachine\\{store}: 이미 정확한 지문으로 등록됨 (중복 변경 생략)")
            continue

        lm_ok = _import_cert_silent(cer, "LocalMachine", store, log)
        lm_verified = (
            _verify_cert_in_store(cn, expected_sha256, store, user=False, expected_sha1=expected_sha1)
            if lm_ok
            else False
        )
        if lm_ok and lm_verified is True:
            any_succeeded = True
            log(f"  검증 완료: LocalMachine\\{store} 등록 확인 (지문 일치)")
            continue

        # LocalMachine failed or post-verify failed — check CurrentUser separately without hiding failure
        machine_all_ok = False
        cu_present = _verify_cert_in_store(
            cn, expected_sha256, store, user=True, expected_sha1=expected_sha1
        )
        if cu_present is True:
            any_succeeded = True
            log(
                f"  경고: CurrentUser\\{store}에는 존재하나 필수 LocalMachine\\{store} 등록/검증에 실패했습니다."
            )
            failures.append(f"{cn}(LocalMachine 실패 · CurrentUser만 존재)")
        else:
            log(f"  실패: {cn} LocalMachine\\{store} 등록 또는 지문 재검증 실패")
            failures.append(f"{cn}(LocalMachine 등록/검증 실패)")

    if machine_all_ok and not failures:
        return ActionResult(
            True,
            "Sectigo 인증서 2종 지문 사전 검증 및 LocalMachine 저장소 등록 확인 완료",
            status_code="ok",
        )
    if any_succeeded:
        msg = "인증서 부분 등록(LocalMachine 실패 또는 검증 미완료): " + ", ".join(failures)
        log(msg)
        return ActionResult(False, msg, status_code="partial")
    msg = "인증서 설치 실패: " + ", ".join(failures)
    log(msg)
    return ActionResult(False, msg, status_code="failed")


_PACK_TEXT_SUFFIXES = frozenset({".txt", ".html", ".htm", ".json", ".log", ".xml", ".csv"})


def _decode_pack_text(data: bytes) -> str:
    """Decode collected text. UTF-16 logs must be decoded before they can be masked."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    sample = data[:4096]
    if sample and sample.count(0) > len(sample) // 4:
        little = sample[1::2].count(0) >= sample[0::2].count(0)
        return data.decode("utf-16-le" if little else "utf-16-be", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeError:
        return data.decode("cp949", errors="replace")


def _masked_pack_bytes(suffix: str, data: bytes) -> bytes:
    """Mask one text file for the ZIP. JSON is masked by value so it stays valid."""
    import json

    from app.user_info import redact_json_value, redact_sensitive_text

    text = _decode_pack_text(data)
    if suffix == ".json":
        try:
            masked = redact_json_value(json.loads(text))
            return json.dumps(masked, ensure_ascii=False, indent=2).encode("utf-8")
        except ValueError:
            pass
    return redact_sensitive_text(text).encode("utf-8")


def collect_support_pack(
    log: LogFn,
    *,
    include_f5_report: bool = False,
    include_event_logs: bool = False,
    include_past_materials: bool = False,
    cancel_check: Callable[[], bool] | None = None,
) -> ActionResult:
    """Build support ZIP from the active session work directory.

    - Materials are collected into LOCALAPPDATA Work/<job_id>/ (not Desktop duplicates).
    - ZIP is written once to Desktop/.../진단 결과/.
    - No dated mirror folder + ZIP dual copy on the user Desktop tree.
    - Never includes Backups/, past ZIPs, or unrelated past results.
    - Reuses same-job artifacts only when files still exist and belong to the session.
    """
    import html as html_lib
    import json
    import shutil
    import zipfile

    from app.collect_fs import iter_files_safe, list_exclusion_summary
    from app.collect_session import (
        begin_collection_session,
        clear_scheduled_work_cleanup,
        has_artifact,
        is_session_active,
        is_session_file,
        list_artifacts,
        record_artifact,
        register_session_file,
        reusable_artifact,
        rewrite_zip_member,
        schedule_work_cleanup,
        session_job_id,
        session_work_dir,
        should_cleanup_work_after_pack,
        verify_zip_contents,
    )
    from app.paths import diagnosis_results_dir
    from app.user_info import get_user_info, redact_json_value

    def _cancelled() -> bool:
        return bool(cancel_check and cancel_check())

    log("지원용 자료를 수집합니다…")
    log("※ 기본 수집은 문제 발생 시각 전후의 관련 이벤트만 포함합니다.")
    log("※ 사용자 입력·진단 요약의 비밀번호·OTP·토큰·SAML·쿠키 값은 마스킹합니다.")
    if include_event_logs or include_f5_report:
        log(
            "※ 원본 EVTX와 제조사 원본 보고서에는 계정·내부 URL·세션 정보 같은 "
            "민감정보가 포함될 수 있습니다. 전달 전 내용을 확인하세요."
        )
    # Pack jobs always use an internal Work session (never Desktop/개별 도구 결과 as Work root).
    if not is_session_active() or session_work_dir() is None:
        begin_collection_session()
    # Contents root: active session work, or patched troubleshoot_dir in unit tests
    case = troubleshoot_dir()
    case.mkdir(parents=True, exist_ok=True)

    stamp = time.strftime("%Y%m%d_%H%M%S")
    job_id = session_job_id() or stamp
    dirs = {
        "summary": case / "00_Summary",
        "system": case / "01_System",
        "network": case / "02_Network",
        "f5": case / "03_F5",
        "winlogs": case / "04_Windows_Logs",
        "compare": case / "05_Comparison",
        "recovery": case / "06_Recovery",
    }
    # Only create dirs when we actually place content (summary always needed)
    dirs["summary"].mkdir(parents=True, exist_ok=True)

    results: list[ActionResult] = []
    reuse_notes: list[str] = []
    copy_failures: list[str] = []
    skipped_notes: list[str] = []
    unexamined: list[str] = []
    cancelled = False

    def _run_or_reuse(action_id: str, runner) -> ActionResult:
        nonlocal cancelled
        if _cancelled():
            cancelled = True
            return ActionResult(False, "cancelled", status_code="cancelled")
        existing = reusable_artifact(action_id)
        if existing is not None:
            reuse_notes.append(f"{action_id} → {existing.path or '(세션 내 결과 재사용)'}")
            log(f"  [재사용] 동일 작업에서 이미 수집한 결과 사용: {action_id}")
            return ActionResult(
                existing.ok,
                existing.path or f"reused:{action_id}",
                status_code=existing.status_code,
            )
        # Stale/missing artifact must not be treated as success — re-run
        if has_artifact(action_id) and existing is None:
            log(f"  [재수집] 세션 기록은 있으나 파일이 없어 다시 수집: {action_id}")
        res = runner(log)
        record_artifact(
            action_id,
            res.message or "",
            ok=res.ok,
            status_code=getattr(res, "status_code", "") or ("ok" if res.ok else "failed"),
        )
        if res.message:
            try:
                p = Path(res.message.split()[0]) if res.message else None
                if p and p.exists():
                    register_session_file(p)
            except OSError:
                pass
        return res

    collect_steps = [
        ("collect_client_info", collect_client_info),
        ("collect_reliability", collect_reliability),
        ("collect_f5_components", collect_f5_components),
        ("collect_endpoint_detail", collect_endpoint_detail),
        ("collect_browser_vpn_detail", collect_browser_vpn_detail),
        ("collect_security_status", collect_security_status),
        ("analyze_msi_failures", analyze_msi_failures),
        ("collect_filtered_events", collect_filtered_events),
    ]
    if include_event_logs:
        collect_steps.insert(1, ("collect_event_logs", collect_event_logs))
    else:
        log("원본 Windows 이벤트(EVTX)는 선택되지 않아 기본 수집에서 제외합니다.")
        unexamined.append("collect_event_logs (사용자 선택 없음)")
    for aid, fn in collect_steps:
        results.append(_run_or_reuse(aid, fn))
        if cancelled:
            break
    if not cancelled:
        if include_f5_report:
            if reusable_artifact("collect_f5_logs") is not None:
                log("동일 작업에서 이미 생성된 F5 Report를 재사용합니다 (재생성 안 함).")
            else:
                log("F5 진단 리포트를 수집합니다. 몇 분 걸릴 수 있습니다…")
            results.append(_run_or_reuse("collect_f5_logs", collect_f5_logs))
        else:
            log("제조사 원본 보고서는 선택되지 않아 기본 수집에서 제외합니다.")
            unexamined.append("collect_f5_logs (사용자 선택 없음)")
        if not cancelled:
            from app.f5_log_parse import can_skip_optional_analysis

            if not include_f5_report and can_skip_optional_analysis(case):
                log("분석할 F5 원본 로그가 없어 로그 분석을 건너뛰었어요.")
                unexamined.append("analyze_f5_logs (분석 대상 없음)")
            else:
                results.append(_run_or_reuse("analyze_f5_logs", analyze_f5_logs))

    if cancelled:
        log("중지 요청으로 자료 수집을 중단했습니다. 원본을 보존합니다.")
        clear_scheduled_work_cleanup()
        record_artifact("collect_support_pack", "", ok=False, status_code="cancelled")
        return ActionResult(False, "cancelled", status_code="cancelled")

    if reuse_notes:
        log(f"세션 내 재사용 {len(reuse_notes)}건: " + "; ".join(reuse_notes[:8]))

    def _place_file(src: Path, dest_dir: Path) -> None:
        if not src.is_file():
            return
        if not include_past_materials and not is_session_file(src):
            # Still allow files already inside the session work tree
            try:
                if not src.resolve().is_relative_to(case.resolve()):
                    skipped_notes.append(f"세션 외부 파일 제외: {src.name}")
                    return
            except (OSError, ValueError, AttributeError):
                skipped_notes.append(f"세션 외부 파일 제외: {src.name}")
                return
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src.name
        try:
            if src.resolve() != dest.resolve():
                shutil.copy2(src, dest)
                register_session_file(dest)
        except OSError as exc:
            copy_failures.append(f"{src.name}: {exc}")

    # Pull session artifact files into the ZIP category layout (no Desktop date mirror)
    art_map = {
        "collect_client_info": dirs["system"],
        "collect_reliability": dirs["system"],
        "collect_f5_components": dirs["f5"],
        "collect_endpoint_detail": dirs["f5"],
        "collect_browser_vpn_detail": dirs["f5"],
        "collect_security_status": dirs["system"],
        "analyze_msi_failures": dirs["system"],
        "collect_filtered_events": dirs["winlogs"],
        "collect_f5_logs": dirs["f5"],
        "analyze_f5_logs": dirs["f5"],
        "check_client_health": dirs["summary"],
        "save_diagnosis_report": dirs["summary"],
        "collect_event_logs": dirs["winlogs"],
    }
    for aid, dest_dir in art_map.items():
        if aid == "collect_event_logs" and not include_event_logs:
            continue
        if aid in ("collect_f5_logs", "analyze_f5_logs") and not include_f5_report:
            continue
        art = reusable_artifact(aid)
        if art is None or not art.path:
            continue
        p = Path(art.path)
        if p.is_file():
            _place_file(p, dest_dir)
        elif p.is_dir():
            for fp in p.rglob("*"):
                if fp.is_file():
                    # Keep relative name only; skip nested backup trees
                    low = str(fp).lower().replace("\\", "/")
                    if "pre_remove_logs_" in low or "/backups/" in low:
                        skipped_notes.append(f"백업 제외: {fp.name}")
                        continue
                    _place_file(fp, dest_dir)

    from app.user_info import is_session_case_confirmed as _case_confirmed

    # diagnosis_full_scan_*.txt and other diagnosis_*.txt under work / known artifacts
    for pattern in ("diagnosis_*.txt", "F5_Report_*.html", "F5_Report_*.htm",
                    "*_ClientInfo.txt", "reliability.txt", "health_check.txt"):
        for p in case.glob(pattern):
            if not p.is_file():
                continue
            if (
                pattern.startswith("diagnosis_")
                and not include_past_materials
                and not is_session_file(p)
                and not _case_confirmed()
            ):
                skipped_notes.append(f"현재 사례로 확인되지 않은 이전 진단 파일 제외: {p.name}")
                continue
            if pattern.startswith("diagnosis_") or pattern.startswith("health_"):
                _place_file(p, dirs["summary"])
            elif pattern.startswith("F5_Report_"):
                if include_f5_report:
                    _place_file(p, dirs["f5"])
                else:
                    skipped_notes.append(f"제조사 원본 보고서 제외: {p.name}")
            elif pattern.endswith("ClientInfo.txt") or pattern == "reliability.txt":
                _place_file(p, dirs["system"])

    # Legacy EventLogs / 04_Events → unify into 04_Windows_Logs inside work tree only
    for legacy in ("EventLogs", "04_Events"):
        src = case / legacy
        if not src.is_dir():
            continue
        for p in src.rglob("*"):
            if p.is_file():
                _place_file(p, dirs["winlogs"])

    if skipped_notes:
        log(f"제외 요약: {list_exclusion_summary(skipped_notes)}")

    from app.user_info import UserCaseInfo, is_session_case_confirmed

    if is_session_case_confirmed():
        info = get_user_info()
    else:
        info = UserCaseInfo()
        log("이번 실행에서 사용자 정보가 확인되지 않아 이전에 저장된 사용자·사례 정보는 지원 자료에 넣지 않습니다.")
    # Every summary below is written from this masked copy.
    info = info.redacted()
    failed_actions = [
        f"{a.action_id}:{a.status_code}"
        for a in list_artifacts().values()
        if not a.ok or a.status_code in ("failed", "partial", "cancelled")
    ]
    # Collection success is independent of ZIP save success
    collection_ok = all(r.ok for r in results)
    summary = {
        "stamp": stamp,
        "job_id": job_id,
        "status": "collected",
        "user_id": info.user_id,
        "issue_time": info.issue_time,
        "vpn_domain": info.vpn_domain,
        "network_env": getattr(info, "network_env", ""),
        "symptom": info.symptom,
        "extra_note": info.extra_note,
        "error_text": info.error_text,
        "issue_time_unknown": bool(getattr(info, "issue_time_unknown", False)),
        "collection_ok": collection_ok,
        "zip_saved_ok": False,  # updated after ZIP step
        "actions_ok": collection_ok,
        "reused": reuse_notes,
        "copy_failures": copy_failures,
        "excluded_count": len(skipped_notes),
        "include_past_materials": include_past_materials,
        "failed_or_partial": failed_actions,
        "unexamined": unexamined,
    }

    def _summary_bytes() -> bytes:
        # The disk copy and the final ZIP member both use this masked form.
        return json.dumps(redact_json_value(summary), ensure_ascii=False, indent=2).encode("utf-8")

    try:
        (dirs["summary"] / "diagnosis_result.json").write_bytes(_summary_bytes())
    except OSError as exc:
        copy_failures.append(f"diagnosis_result.json: {exc}")

    def _h(value: object) -> str:
        return html_lib.escape(str(value or ""), quote=True)

    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>진단 요약</title></head>
<body style="font-family:Segoe UI,sans-serif;margin:24px">
<h1>F5 VPN 진단 요약</h1>
<p>수집 시각: {_h(stamp)} · 작업 ID: {_h(job_id)}</p>
<ul>
<li>사용자: {_h(info.user_id) or '(미입력)'}</li>
<li>이슈 시간: {_h(info.issue_time) or '(미입력)'}</li>
<li>VPN 도메인: {_h(info.vpn_domain) or '(미입력)'}</li>
<li>증상: {_h(info.symptom) or '(미입력)'}</li>
<li>기타 전달 사항: {_h(info.extra_note) or '(미입력)'}</li>
</ul>
<p>상세 파일은 하위 폴더(01_System ~ 06_Recovery)를 확인하세요.</p>
<p style="color:#666">이 자료에는 계정·IP·내부 정보가 포함될 수 있습니다.</p>
<p>백업(Backups/pre_remove_logs_*) 및 과거 진단 폴더/ZIP은 자동 포함하지 않습니다.</p>
<p>수집 실패/부분: {_h(', '.join(failed_actions)) or '(없음)'}</p>
<p>미검사: {_h(', '.join(unexamined)) or '(없음)'}</p>
</body></html>"""
    try:
        (dirs["summary"] / "diagnosis_summary.html").write_text(html, encoding="utf-8")
    except OSError as exc:
        copy_failures.append(f"diagnosis_summary.html: {exc}")

    try:
        (dirs["summary"] / "user_info.txt").write_text(info.to_text(), encoding="utf-8-sig")
    except Exception as exc:  # noqa: BLE001
        copy_failures.append(f"user_info.txt: {exc}")
        fallback = (
            "===== 사용자 입력 정보 =====\n"
            f"사용자 ID / 사번 : {getattr(info, 'user_id', '') or '(미입력)'}\n"
            f"이슈 발생 시각   : {getattr(info, 'issue_time', '') or '(미입력)'}\n"
            f"VPN 접속 도메인  : {getattr(info, 'vpn_domain', '') or '(미입력)'}\n"
        )
        try:
            (dirs["summary"] / "user_info.txt").write_text(fallback, encoding="utf-8-sig")
        except OSError as exc2:
            copy_failures.append(f"user_info.txt fallback: {exc2}")

    # ZIP destination: user-facing 진단 결과 (single copy — no Desktop date folder)
    zip_dir = diagnosis_results_dir()
    zip_path = zip_dir / f"F5_VPN_SupportPack_{stamp}.zip"
    zip_ok = True
    expected_relpaths: set[str] = set()
    staged_files: list[Path] = []

    if _cancelled():
        cancelled = True
        log("중지 요청으로 ZIP 생성을 시작하지 않습니다. 원본을 보존합니다.")
        clear_scheduled_work_cleanup()
        record_artifact("collect_support_pack", "", ok=False, status_code="cancelled")
        return ActionResult(False, "cancelled", status_code="cancelled")

    try:
        files, zip_skips = iter_files_safe(case)
        skipped_notes.extend(zip_skips)
        # 탐색/확인 실패는 의도적 제외와 구분하여 원본 정리 차단 조건에 반영
        for note in zip_skips:
            if any(
                marker in note
                for marker in ("탐색 실패", "항목 확인 실패", "파일 확인 실패", "경로 확인 실패")
            ):
                zip_ok = False
                copy_failures.append(note)
        for p in files:
            name_l = p.name.lower()
            if name_l in ("f5wininfo.exe", "reinstall_debug.log"):
                continue
            try:
                rel = str(p.relative_to(case)).replace("\\", "/")
            except ValueError as exc:
                zip_ok = False
                copy_failures.append(f"zip walk: {p.name}: {exc}")
                continue
            if not include_event_logs and p.suffix.lower() == ".evtx":
                skipped_notes.append(f"원본 EVTX 제외: {p.name}")
                continue
            if not include_f5_report and p.name.lower().startswith("f5_report_"):
                skipped_notes.append(f"제조사 원본 보고서 제외: {p.name}")
                continue
            staged_files.append(p)
            expected_relpaths.add(rel)

        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for p in staged_files:
                if _cancelled():
                    cancelled = True
                    zip_ok = False
                    break
                try:
                    rel = str(p.relative_to(case)).replace("\\", "/")
                    if p.suffix.lower() in _PACK_TEXT_SUFFIXES:
                        zf.writestr(rel, _masked_pack_bytes(p.suffix.lower(), p.read_bytes()))
                    else:
                        zf.write(p, arcname=rel)
                except OSError as exc:
                    zip_ok = False
                    copy_failures.append(f"zip:{p.name}: {exc}")
    except OSError as exc:
        zip_ok = False
        copy_failures.append(f"zip create: {exc}")
        log(f"ZIP 생성 실패: {exc}")

    if cancelled:
        log("중지 요청으로 ZIP 생성을 중단했습니다. 원본을 보존합니다.")
        clear_scheduled_work_cleanup()
        try:
            if zip_path.exists():
                zip_path.unlink()
        except OSError:
            pass
        record_artifact("collect_support_pack", str(case), ok=False, status_code="cancelled")
        return ActionResult(False, str(case), status_code="cancelled")

    # First pass: integrity + expected members (JSON still has zip_saved_ok=false)
    content_ok = False
    if zip_ok and zip_path.exists() and zip_path.stat().st_size > 0:
        content_ok, problems = verify_zip_contents(
            zip_path,
            expected_relpaths=expected_relpaths,
            require_summaries=True,
            require_zip_saved_flag=False,
        )
        if not content_ok:
            zip_ok = False
            copy_failures.extend(problems[:20])
    else:
        zip_ok = False

    zip_saved_ok = False
    if zip_ok and not copy_failures:
        # Finalize summary so ZIP-internal JSON matches real save result
        summary["collection_ok"] = collection_ok
        summary["zip_saved_ok"] = True
        summary["copy_failures"] = list(copy_failures)
        summary["expected_file_count"] = len(expected_relpaths)
        json_bytes = _summary_bytes()
        json_path = dirs["summary"] / "diagnosis_result.json"
        try:
            json_path.write_bytes(json_bytes)
        except OSError as exc:
            zip_ok = False
            copy_failures.append(f"diagnosis_result.json finalize: {exc}")
        else:
            if not rewrite_zip_member(zip_path, "00_Summary/diagnosis_result.json", json_bytes):
                zip_ok = False
                copy_failures.append("zip summary rewrite failed")
            else:
                final_ok, final_problems = verify_zip_contents(
                    zip_path,
                    expected_relpaths=expected_relpaths,
                    require_summaries=True,
                    require_zip_saved_flag=True,
                )
                if final_ok:
                    zip_saved_ok = True
                else:
                    zip_ok = False
                    copy_failures.extend(final_problems[:20])
                    # Roll back misleading success flag on disk
                    summary["zip_saved_ok"] = False
                    try:
                        json_path.write_bytes(_summary_bytes())
                    except OSError:
                        pass

    if zip_saved_ok:
        log(f"ZIP 저장 완료: {zip_path}")
    else:
        log("ZIP 파일이 정상 확정되지 않았습니다. 수집 자료를 작업 공간에 보존합니다.")
        log(
            "민감한 정보가 남아 있을 수 있으니 폴더 전체를 보내지 말고 "
            "담당자에게 필요한 파일을 문의해 주세요."
        )
        # Keep disk JSON honest
        summary["collection_ok"] = collection_ok
        summary["zip_saved_ok"] = False
        summary["copy_failures"] = list(copy_failures)
        try:
            (dirs["summary"] / "diagnosis_result.json").write_bytes(_summary_bytes())
        except OSError:
            pass

    log(f"작업 공간: {case}")
    log(f"ZIP 위치: {zip_path if zip_path.exists() else '(없음)'}")
    log(f"수집 성공: {collection_ok} / ZIP 저장 성공: {zip_saved_ok}")
    try:
        os.startfile(str(zip_dir))  # noqa: S606
    except OSError:
        open_workdir(log)

    # Never report success when final ZIP verification failed
    if collection_ok and zip_saved_ok and not copy_failures:
        status_code = "ok"
        ok = True
    elif zip_saved_ok:
        status_code = "partial"
        ok = False
    else:
        status_code = "failed"
        ok = False
    if copy_failures:
        log(f"복사/압축 실패 {len(copy_failures)}건: " + "; ".join(copy_failures[:6]))
    log(
        "자료 수집이 끝났습니다."
        if status_code == "ok"
        else "자료 수집 완료 (일부 항목 실패·제외·미수집 포함)."
        if zip_saved_ok
        else "자료 수집 실패(ZIP 미확정) — 원본을 작업 공간에 보존합니다."
    )
    record_artifact(
        "collect_support_pack",
        str(zip_path) if zip_saved_ok else str(case),
        ok=ok,
        status_code=status_code,
    )

    from app.collect_session import prune_empty_work_jobs

    clear_scheduled_work_cleanup()
    if should_cleanup_work_after_pack(
        zip_path=zip_path if zip_saved_ok else None,
        zip_saved_ok=zip_saved_ok,
        cancelled=cancelled,
        copy_failures=copy_failures,
        expected_relpaths=expected_relpaths if zip_saved_ok else None,
    ):
        # Defer until session end so later steps in the same job can still read Work materials
        cleanup_target = session_work_dir()
        if cleanup_target is None:
            cleanup_target = case
        schedule_work_cleanup(
            cleanup_target,
            zip_path=zip_path,
            expected_relpaths=expected_relpaths,
        )
        log("ZIP 검증 완료 — 세션 종료 시 임시 작업 공간을 정리합니다.")
    else:
        log("임시 원본 보존 (ZIP 미완료·자료 누락·무결성 실패 또는 취소 정책).")
    prune_empty_work_jobs(log=log)

    return ActionResult(
        ok,
        str(zip_path) if zip_saved_ok else str(case),
        status_code=status_code,
    )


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
    from app.paths import user_results_root

    path = user_results_root()
    log(f"결과 폴더를 엽니다: {path}")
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
    return _run(["shutdown", "/r", "/t", "5"], log, timeout=30)


def check_client_health(log: LogFn) -> ActionResult:
    from app.health import check_edge_client_health

    log("Edge Client 설치 상태를 확인하고 있습니다…")
    result = check_edge_client_health()
    log(f"결과: {result.status}")
    for reason in result.reasons:
        log(f"  · {reason}")
    for item in result.items:
        log(f"  - {item.label}: {item.status} ({item.detail})")
    base = troubleshoot_dir() / "00_Summary"
    base.mkdir(parents=True, exist_ok=True)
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
    from app.user_info import write_masked_text

    write_masked_text(path, "\n".join(lines))
    log(f"저장 완료: {path}")
    return ActionResult(result.status != "Unhealthy", result.status)


def collect_event_logs(log: LogFn) -> ActionResult:
    from app.collect_session import register_session_file

    # Unified location: 04_Windows_Logs (no EventLogs / 04_Events split)
    base = troubleshoot_dir() / "04_Windows_Logs"
    base.mkdir(parents=True, exist_ok=True)
    log("이벤트 로그를 내보내고 있습니다…")
    ok_cnt = 0
    failed_names: list[str] = []
    detail_lines: list[str] = []
    for name in ("System", "Application"):
        out = base / f"{name}.evtx"
        # wevtutil epl fails when the target file already exists — remove then export
        try:
            if out.exists():
                out.unlink()
        except OSError as exc:
            detail_lines.append(f"{name}: 기존 파일 삭제 실패 ({exc})")
            failed_names.append(name)
            continue
        # Limit the default export to the latest 7 days so unrelated older events
        # are not included in support material.
        query = "*[System[TimeCreated[timediff(@SystemTime) <= 604800000]]]"
        r = _run(["wevtutil", "epl", name, str(out), f"/q:{query}"], log, timeout=180)
        detail_lines.append(f"{name}: 최근 7일 범위로 내보냄")
        created = out.exists() and out.stat().st_size > 0
        if r.ok and created:
            ok_cnt += 1
            register_session_file(out)
            detail_lines.append(f"{name}: ok size={out.stat().st_size} exit=0")
        else:
            failed_names.append(name)
            exit_code = "?"
            err = r.message or ""
            detail_lines.append(
                f"{name}: FAIL exit={exit_code} created={created} msg={err}"
            )
            # Do not treat a leftover/past file as success
            if out.exists() and not r.ok:
                try:
                    out.unlink()
                except OSError:
                    pass
    log(f"저장 위치: {base}")
    for line in detail_lines:
        log(f"  · {line}")
    if ok_cnt == 2:
        return ActionResult(True, str(base), status_code="ok")
    if ok_cnt > 0:
        return ActionResult(
            False,
            f"{base} (일부 내보내기 실패: {', '.join(failed_names)})",
            status_code="partial",
        )
    return ActionResult(False, f"이벤트 로그 내보내기 실패 ({', '.join(failed_names)})", status_code="failed")


def collect_reliability(log: LogFn) -> ActionResult:
    from app.user_info import write_masked_text
    from app.winproc import run_powershell_silent, run_silent

    base = troubleshoot_dir() / "01_System"
    base.mkdir(parents=True, exist_ok=True)
    out = base / "reliability.txt"
    log("안정성 기록을 수집하고 있습니다…")
    channel = "Microsoft-Windows-ReliabilityAnalysis/Operational"

    def _channel_exists() -> bool | None:
        try:
            r = run_silent(["wevtutil", "el"], timeout=30)
            if r.returncode != 0:
                return None
            text = _decode_console(r.stdout)
            return channel.lower() in text.lower()
        except Exception:  # noqa: BLE001
            return None

    exists = _channel_exists()
    if exists is False:
        # Channel missing (common on some Windows SKUs / when Reliability analysis is disabled)
        alt_text = ""
        alt_ok = False
        alt_detail = ""
        try:
            # Alternate: WMI reliability records (if available)
            r_alt = run_powershell_silent(
                "Get-CimInstance -ClassName Win32_ReliabilityRecords -ErrorAction SilentlyContinue | "
                "Select-Object -First 50 TimeGenerated, EventIdentifier, SourceName, Message | "
                "Format-List | Out-String -Width 200",
                timeout=45,
            )
            alt_text = _decode_console(r_alt.stdout).strip()
            if r_alt.returncode == 0 and alt_text and "TimeGenerated" in alt_text:
                alt_ok = True
                alt_detail = "Win32_ReliabilityRecords 대체 수집"
            else:
                alt_detail = (
                    f"Win32_ReliabilityRecords 대체 수집 불가 "
                    f"(exit={r_alt.returncode})"
                )
        except Exception as exc:  # noqa: BLE001
            alt_detail = f"대체 수집 예외: {exc}"

        body = [
            "===== 안정성 기록 =====",
            f"기본 채널: {channel}",
            "상태: 채널 미지원/미활성 (wevtutil 15007에 해당하는 상황)",
            f"채널 존재 여부: 없음",
            f"대체 수집: {alt_detail}",
            "",
        ]
        if alt_ok:
            body.append("--- Win32_ReliabilityRecords (대체) ---")
            body.append(alt_text[:12000])
            write_masked_text(out, "\n".join(body))
            log(f"안정성 채널 없음 → 대체 수집 완료: {out}")
            return ActionResult(True, f"{out} (채널 없음·대체 수집)", status_code="ok")

        body.append("안정성 분석 채널이 이 PC에 없거나 비활성입니다. 이벤트 뷰어/안정성 모니터에서 확인하세요.")
        write_masked_text(out, "\n".join(body))
        log(f"안정성 기록 채널 미지원(15007 계열): {out}")
        # Not a hard failure of the whole pack — channel absence is an environmental fact
        return ActionResult(True, f"{out} (채널 미지원)", status_code="ok")

    try:
        r = run_silent(
            ["wevtutil", "qe", channel, "/c:50", "/f:text", "/rd:true"],
            timeout=60,
        )
    except Exception as exc:  # noqa: BLE001
        err_note = f"(안정성 기록 조회 예외: {exc})"
        write_masked_text(out, err_note)
        log(f"안정성 기록 조회 실패: {exc}")
        return ActionResult(False, f"안정성 기록 조회 실패: {exc}", status_code="failed")

    text = _decode_console(r.stdout).strip()
    err = _decode_console(r.stderr).strip()
    if r.returncode != 0:
        # Treat 15007 as unsupported channel even if el listing was inconclusive
        if r.returncode == 15007 or "15007" in err or "could not be found" in err.lower():
            body = (
                "===== 안정성 기록 =====\n"
                f"기본 채널: {channel}\n"
                f"상태: 채널 미지원/미활성 (exit={r.returncode})\n"
                f"상세: {err or '지정된 채널을 찾을 수 없습니다.'}\n"
            )
            write_masked_text(out, body)
            log(f"안정성 기록 채널 미지원: {out}")
            return ActionResult(True, f"{out} (채널 미지원)", status_code="ok")
        reason = f"wevtutil 실패 (exit={r.returncode}" + (f": {err[:160]}" if err else "") + ")"
        body = (
            "===== 안정성 기록 조회 실패 =====\n"
            f"사유: {reason}\n"
            "안정성 기록 수집에 실패했습니다. 이벤트 뷰어 또는 권한을 확인하세요.\n"
        )
        write_masked_text(out, body)
        log(f"안정성 기록 수집 실패: {reason}")
        return ActionResult(False, f"{out} ({reason})", status_code="failed")

    if not text:
        body = (
            "===== 안정성 기록 =====\n"
            "조회 정상 — 최근 50건 범위 내 안정성 이벤트 기록이 없습니다.\n"
        )
        write_masked_text(out, body)
        log(f"저장 완료 (기록 없음): {out}")
        return ActionResult(True, f"{out} (안정성 기록 없음)", status_code="ok")

    write_masked_text(out, text)
    log(f"저장 완료: {out}")
    return ActionResult(True, str(out), status_code="ok")


def open_event_viewer(log: LogFn) -> ActionResult:
    log("이벤트 뷰어를 엽니다.")
    subprocess.Popen(["eventvwr.msc"], shell=True)
    return ActionResult(True)


def open_reliability_monitor(log: LogFn) -> ActionResult:
    log("안정성 모니터를 엽니다.")
    subprocess.Popen(["perfmon", "/rel"], shell=False)
    return ActionResult(True)


def analyze_environment(log: LogFn) -> ActionResult:
    """One-shot environment analysis pack aggregating all sub-results accurately."""
    log("단말기 환경 분석을 시작합니다…")
    ensure_work_folder(log)
    sub_results = [
        ("클라이언트 정보", collect_client_info(log)),
        ("이벤트 로그", collect_event_logs(log)),
        ("안정성 기록", collect_reliability(log)),
        ("Edge Client 상태", check_client_health(log)),
    ]
    ok_items = [name for name, res in sub_results if res.ok]
    fail_items = [
        f"{name}({res.status_code or 'failed'})" for name, res in sub_results if not res.ok
    ]
    log("환경 분석(기본)이 완료되었습니다. F5 로그는 별도로 수집할 수 있습니다.")
    if not fail_items:
        log(f"요약: 전체 성공 ({len(ok_items)}/{len(sub_results)}개 항목)")
        return ActionResult(True, f"전체 성공 ({len(ok_items)}/{len(sub_results)}개 항목)", status_code="ok")
    if ok_items:
        msg = f"부분 완료 (성공 {len(ok_items)}/{len(sub_results)} — 실패/주의: {', '.join(fail_items)})"
        log(f"요약: {msg}")
        return ActionResult(False, msg, status_code="partial")
    msg = f"환경 분석 실패 ({', '.join(fail_items)})"
    log(f"요약: {msg}")
    return ActionResult(False, msg, status_code="failed")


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
            return ActionResult(False, "installer not selected", skip_followup=True, status_code="not_started")

        from app.install_diagnostics import selected_installer_block

        blocked = selected_installer_block(installer)
        if blocked:
            log(blocked)
            log("설치를 실행하지 않았습니다.")
            dbg("install_abort", blocked)
            return ActionResult(False, blocked, skip_followup=True, status_code="not_started")

        # Worker thread: the signature query is slow, and approval is required here.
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
                status_code="not_started",
            )

        path = verified.path
        recheck = verify_installer_file(path, log, include_signature_info=False)
        if not recheck.ok or recheck.path is None or recheck.path.resolve() != path.resolve():
            log("확인한 설치 파일과 실행 대상이 일치하지 않아 중단합니다.")
            dbg("install_abort", "path mismatch")
            return ActionResult(False, "installer path mismatch", skip_followup=True, status_code="not_started")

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
            if path.suffix.lower() == ".msi":
                command = ["msiexec.exe", "/i", str(path)]
            else:
                command = [str(path)]
            proc = subprocess.Popen(command, cwd=str(path.parent))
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
                return ActionResult(
                    True,
                    "설치는 진행되었으나 재부팅이 필요합니다.",
                    status_code="reboot_required",
                    skip_followup=True,
                )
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
            return ActionResult(True, "설치가 완료되었습니다.", status_code="installed")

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
            return ActionResult(False, "installer not selected", skip_followup=True, status_code="not_started")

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
                status_code="not_started",
            )
        installer = verified.path
        from app.install_diagnostics import selected_installer_block

        blocked = selected_installer_block(installer)
        if blocked:
            log(blocked)
            log("기존 Edge Client는 삭제하지 않았습니다.")
            dbg("worker_reinstall_abort", blocked)
            return ActionResult(False, blocked, skip_followup=True, status_code="not_started")
        log(f"설치 파일 확인: {installer}")
        log("  · 승인 확인 완료 (승인된 해시, 또는 유효한 F5 서명과 Edge Client 설치 패키지 정보)")

        again = verify_installer_file(installer, log, include_signature_info=False)
        if not again.ok or again.path is None:
            log(again.reason or "삭제 직전 설치 파일 재확인에 실패했습니다.")
            log("기존 Edge Client는 삭제하지 않았습니다.")
            return ActionResult(
                False,
                again.reason or "installer recheck failed",
                skip_followup=True,
                status_code="not_started",
            )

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
    from app.net_snapshot import capture_snapshot, reset_snapshot_session_id, save_snapshot

    reset_snapshot_session_id()
    snap = capture_snapshot("VPN 연결 전", log)
    path = save_snapshot(snap)
    log(f"연결 전 스냅샷 저장: {path}")
    if snap.command_errors and not snap.ipconfig_ok and not snap.route_ok:
        return ActionResult(False, f"{path} (명령 실행 실패)", status_code="failed")
    if snap.command_errors or snap.parse_errors:
        return ActionResult(False, f"{path} (일부 수집/파싱 오류)", status_code="partial")
    return ActionResult(True, str(path), status_code="ok")


def snapshot_after_vpn(log: LogFn) -> ActionResult:
    from app.net_snapshot import capture_snapshot, save_snapshot

    snap = capture_snapshot("VPN 연결 후", log)
    path = save_snapshot(snap)
    log(f"연결 후 스냅샷 저장: {path}")
    if snap.command_errors and not snap.ipconfig_ok and not snap.route_ok:
        return ActionResult(False, f"{path} (명령 실행 실패)", status_code="failed")
    if snap.command_errors or snap.parse_errors:
        return ActionResult(False, f"{path} (일부 수집/파싱 오류)", status_code="partial")
    return ActionResult(True, str(path), status_code="ok")


def compare_vpn_snapshots(log: LogFn) -> ActionResult:
    from app.net_snapshot import compare_snapshots, load_snapshot, write_comparison_html
    from app.user_info import write_masked_text

    base = troubleshoot_dir() / "05_Comparison"
    before = load_snapshot(base / "snapshot_before.json")
    after = load_snapshot(base / "snapshot_after.json")
    if before is None or after is None:
        log("연결 전/후 스냅샷이 없습니다. 먼저 각각 수집해 주세요.")
        return ActionResult(False, "missing snapshots", status_code="failed")
    summary, rows = compare_snapshots(before, after)
    log("===== 비교 요약 =====")
    for line in summary.splitlines():
        log(line)
    for name, a, b in rows:
        if a != b:
            log(f"  변경 · {name}: [{a}] → [{b}]")
    html = write_comparison_html(before, after, summary, rows)
    txt = base / "comparison.txt"
    write_masked_text(txt, summary + "\n\n" + "\n".join(f"{n}\t{a}\t{b}" for n, a, b in rows))
    log(f"비교 결과: {html}")
    has_err = bool(before.command_errors or after.command_errors or before.parse_errors or after.parse_errors)
    return ActionResult(not has_err, str(html), status_code="partial" if has_err else "ok")


def test_destination_action(log: LogFn) -> ActionResult:
    from app.dest_test import run_pending_destination

    ok, msg = run_pending_destination(log)
    return ActionResult(ok, msg, status_code="ok" if ok else "failed")


def collect_f5_components(log: LogFn) -> ActionResult:
    from app.f5_components import collect_components, write_component_report

    items = collect_components(log)
    path = write_component_report(items, log)
    return ActionResult(True, str(path), status_code="ok")


def analyze_f5_logs(log: LogFn) -> ActionResult:
    from app.f5_log_parse import analyze_logs_detailed, write_log_analysis

    report = analyze_logs_detailed(log)
    path = write_log_analysis(report, log)
    if not report.scanned_files and not report.failed_files:
        return ActionResult(False, f"{path} (분석 대상 F5 원본 로그 없음)", status_code="unknown")
    if not report.scanned_files and report.failed_files:
        return ActionResult(False, f"{path} (로그 파일 읽기 실패)", status_code="failed")
    if report.failed_files:
        return ActionResult(False, f"{path} (일부 파일 읽기 실패)", status_code="partial")
    return ActionResult(True, str(path), status_code="ok")


def monitor_vpn_connection(
    log: LogFn,
    *,
    cancel_check: Callable[[], bool] | None = None,
) -> ActionResult:
    from app.vpn_monitor import run_monitor

    result = run_monitor(log, cancel_check=cancel_check)
    if result.cancelled:
        return ActionResult(False, f"{result.path} (사용자 중지)", status_code="cancelled")
    if result.check_errors > 0 and not result.samples:
        return ActionResult(False, f"{result.path} (상태 검사 실패)", status_code="failed")
    if result.check_errors > 0 or result.initial_state == "started_unknown":
        return ActionResult(False, f"{result.path} (일부 확인 불가/검사 오류)", status_code="partial")
    return ActionResult(True, result.path, status_code="ok")


def collect_security_status(log: LogFn) -> ActionResult:
    from app.security_status import collect_security_status_detailed

    rep = collect_security_status_detailed(log)
    return ActionResult(rep.status_code == "ok", str(rep.path), status_code=rep.status_code)


def analyze_msi_failures(log: LogFn) -> ActionResult:
    from app.msi_analyze import analyze_msi_failures_detailed

    rep = analyze_msi_failures_detailed(log)
    return ActionResult(rep.status_code == "ok", str(rep.path), status_code=rep.status_code)


def collect_filtered_events(log: LogFn) -> ActionResult:
    from app.event_filter import collect_filtered_events_detailed

    rep = collect_filtered_events_detailed(log=log)
    st = rep.overall_status
    return ActionResult(st == "ok", str(rep.path), status_code=st)


def collect_endpoint_detail(log: LogFn) -> ActionResult:
    from app.endpoint_browser import collect_endpoint_detail as _collect

    path = _collect(log)
    return ActionResult(True, str(path), status_code="ok")


def collect_browser_vpn_detail(log: LogFn) -> ActionResult:
    from app.endpoint_browser import collect_browser_vpn_detail as _collect

    path = _collect(log)
    return ActionResult(True, str(path), status_code="ok")


def flush_dns(log: LogFn) -> ActionResult:
    log("DNS 캐시를 초기화합니다…")
    return _run(["ipconfig", "/flushdns"], log, timeout=30)


def restart_f5_processes(log: LogFn) -> ActionResult:
    from app.diagnose import safe_restart_edge_client

    ok = safe_restart_edge_client(log)
    return ActionResult(ok)


# Actions requiring real OS Administrator privileges + explicit impact confirmation across ALL execution paths.
HIGH_RISK_ACTIONS: frozenset[str] = frozenset(
    {
        "netsh_reset",
        "run_sfc",
        "run_dism_scan",
        "run_dism_restore",
        "install_root_certs",
        "reboot_now",
        "remove_miniports",
        "repair_wan_miniports",
        "restart_vpn_services",
        "restart_f5_services",
        "remove_edge_client",
        "reinstall_edge_client",
    }
)

# Explicit action category classification for accurate user-facing completion text.
# Categories: diagnose | analyze | collect | monitor | compare | external_tool | recovery
ACTION_CATEGORIES: dict[str, str] = {
    # diagnose
    "check_client_health": "diagnose",
    "list_miniports": "diagnose",
    "verify_edge_removed": "diagnose",
    "verify_edge_installed": "diagnose",
    "test_destination": "diagnose",
    # analyze
    "analyze_environment": "analyze",
    "analyze_f5_logs": "analyze",
    "analyze_msi_failures": "analyze",
    # collect
    "ensure_work_folder": "collect",
    "collect_client_info": "collect",
    "collect_f5_logs": "collect",
    "collect_event_logs": "collect",
    "collect_reliability": "collect",
    "collect_support_pack": "collect",
    "snapshot_before_vpn": "collect",
    "snapshot_after_vpn": "collect",
    "collect_f5_components": "collect",
    "collect_security_status": "collect",
    "collect_filtered_events": "collect",
    "collect_endpoint_detail": "collect",
    "collect_browser_vpn_detail": "collect",
    # monitor
    "monitor_vpn_connection": "monitor",
    # compare
    "compare_vpn_snapshots": "compare",
    # external_tool
    "open_f5wininfo": "external_tool",
    "open_certmgr": "external_tool",
    "open_services": "external_tool",
    "open_internet_options": "external_tool",
    "disable_crl_check_hint": "external_tool",
    "enable_tls12_hint": "external_tool",
    "open_workdir": "external_tool",
    "open_guide_pdf": "external_tool",
    "open_event_viewer": "external_tool",
    "open_reliability_monitor": "external_tool",
    # recovery
    "remove_edge_client": "recovery",
    "reinstall_edge_client": "recovery",
    "launch_verified_installer": "recovery",
    "remove_miniports": "recovery",
    "rescan_devices": "recovery",
    "repair_wan_miniports": "recovery",
    "restart_vpn_services": "recovery",
    "restart_f5_services": "recovery",
    "restart_f5_processes": "recovery",
    "flush_dns": "recovery",
    "run_sfc": "recovery",
    "run_dism_scan": "recovery",
    "run_dism_restore": "recovery",
    "netsh_reset": "recovery",
    "install_root_certs": "recovery",
    "reboot_now": "recovery",
}


def get_action_category(action_id: str) -> str:
    return ACTION_CATEGORIES.get(action_id, "recovery")


# action_id -> follow-up recheck action_ids
POST_FIX_RECHECKS: dict[str, list[str]] = {
    "remove_miniports": ["list_miniports"],
    "rescan_devices": ["list_miniports"],
    "repair_wan_miniports": ["list_miniports"],
    "restart_vpn_services": ["check_client_health"],
    "restart_f5_services": ["check_client_health"],
    "install_root_certs": ["check_client_health"],
    "restart_f5_processes": ["check_client_health"],
    # After delete: verify removal — do not run full health (Unhealthy would look like fix failure).
    "remove_edge_client": ["verify_edge_removed"],
    # After reinstall: verify install registration/binary — not generic health alone.
    "reinstall_edge_client": ["verify_edge_installed"],
}

IMPACT_NOTES: dict[str, str] = {
    "remove_miniports": (
        "확인된 누락·오류 WAN Miniport만 복구하고 정상 장치는 삭제하지 않습니다.\n"
        "· VPN 및 일부 원격 연결이 일시적으로 끊길 수 있습니다.\n"
        "· 재검색 후에도 누락이 남으면 재부팅이 필요할 수 있습니다."
    ),
    "repair_wan_miniports": (
        "비정상 WAN Miniport를 정리하고 장치 재검색을 수행합니다.\n"
        "· 정상 Miniport는 삭제하지 않으며, 진행 중 VPN 연결이 일시적으로 끊길 수 있습니다.\n"
        "· 관리자 권한이 필요합니다."
    ),
    "netsh_reset": (
        "TCP/IP 및 Winsock 네트워크 설정을 초기화합니다.\n"
        "· 고정 IP, DNS, 라우팅, 프록시 설정에 영향을 줄 수 있습니다.\n"
        "· 원격지원 중 통신이 단절될 수 있습니다.\n"
        "· 사전 설정 백업을 저장하지만 자동 복원은 제공되지 않습니다.\n"
        "· 완료 후 PC 재부팅이 필수이며, 관리자 권한이 필요합니다."
    ),
    "run_sfc": (
        "Windows 시스템 파일 검사 및 복구(sfc /scannow)를 실행합니다.\n"
        "· 검사에 수 분 이상 소요될 수 있으며, 관리자 권한이 필요합니다."
    ),
    "run_dism_scan": (
        "Windows 이미지 상태 검사(DISM /ScanHealth)를 실행합니다.\n"
        "· 수 분 이상 소요될 수 있으며, 관리자 권한이 필요합니다."
    ),
    "run_dism_restore": (
        "Windows 이미지 복구(DISM /RestoreHealth)를 실행합니다.\n"
        "· 시간이 오래 걸리며 시스템 구성 요소 저장소에 변경을 가할 수 있습니다.\n"
        "· 관리자 권한이 필요합니다."
    ),
    "install_root_certs": (
        "로컬 컴퓨터(LocalMachine) 인증서 저장소(Root/CA)에 Sectigo 인증서를 등록합니다.\n"
        "· 신뢰할 수 있는 루트/중간 인증서 저장소를 변경하므로 관리자 권한이 필요합니다."
    ),
    "restart_vpn_services": (
        "Windows VPN 지원 서비스(RasMan/TapiSrv/SstpSvc)를 재시작합니다.\n"
        "· 진행 중인 VPN 및 원격 접속이 끊길 수 있습니다."
    ),
    "restart_f5_services": (
        "설치된 F5 VPN 관련 서비스를 재시작합니다.\n"
        "· 진행 중인 VPN 세션이 종료될 수 있습니다."
    ),
    "restart_f5_processes": (
        "실행 중인 F5 Edge Client 프로세스를 종료한 뒤 다시 실행합니다.\n"
        "· 진행 중인 VPN 연결이 끊길 수 있습니다."
    ),
    "flush_dns": (
        "로컬 DNS 캐시를 비웁니다.\n"
        "· DNS 서버 주소 등 네트워크 설정은 변경하지 않으며, 인터넷 연결도 끊기지 않습니다."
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
    "reboot_now": "PC를 재부팅합니다. 저장하지 않은 작업이 사라질 수 있으며 관리자 권한이 필요합니다.",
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
    "repair_wan_miniports": repair_wan_miniports,
    "restart_vpn_services": restart_vpn_services,
    "restart_f5_services": restart_f5_services,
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
    "collect_support_pack": lambda log, cancel_check=None: collect_support_pack(
        log, include_f5_report=False, include_event_logs=False, cancel_check=cancel_check
    ),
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
