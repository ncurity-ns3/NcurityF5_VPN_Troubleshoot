"""Run the real main() once, close the window at a chosen moment, then exit normally.

python -m tests.shutdown_child <scenario>

test_window_shutdown.py starts this in its own process so the exit code covers
interpreter shutdown too. Every diagnosis, recovery, and collection step is a
stand-in, and starting any external process is refused and reported.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

STEP_TIMEOUT = 40.0


class Fakes:
    """Stand-ins that block until released, so a close can land mid-work."""

    def __init__(self) -> None:
        self.gates = {name: threading.Event() for name in ("hold", "health", "lock", "check", "action", "pack")}
        for gate in self.gates.values():
            gate.set()
        self.entered: list[str] = []
        self.processes: list[str] = []
        self.dialogs: list[str] = []
        self.answer_yes = True

    def pause(self, gate: str, label: str) -> None:
        self.entered.append(label)
        self.gates[gate].wait(STEP_TIMEOUT)

    def count(self, prefix: str) -> int:
        return sum(1 for item in self.entered if item.startswith(prefix))

    def refuse_process(self, *args, **_kwargs):
        self.processes.append(str(args[:1]))
        raise OSError("external process refused by the shutdown test")


def _install(fakes: Fakes, root: Path) -> None:
    from PyQt6.QtWidgets import QDialog, QMessageBox

    import main
    from app import actions, diagnose, reboot_hold
    from app.health import HealthCheck

    def load_hold(*_args, **_kwargs):
        fakes.pause("hold", "hold")
        return reboot_hold.HoldState()

    def health():
        fakes.pause("health", "health")
        return HealthCheck("Healthy", "정상")

    def make_check(check_id: str):
        def check(_log=None, *_args, **_kwargs):
            fakes.pause("check", f"check:{check_id}")
            return diagnose.CheckResult(check_id, check_id, "ok", "정상")

        return check

    def make_action(action_id: str):
        def action(_log):
            fakes.pause("action", f"action:{action_id}")
            return actions.ActionResult(True, "모의 실행", status_code="ok")

        return action

    def pack(_log, *, cancel_check=None, **_kwargs):
        fakes.pause("pack", "pack")
        if cancel_check and cancel_check():
            return actions.ActionResult(False, "", status_code="cancelled")
        target = root / "pack.zip"
        target.write_bytes(b"PK")
        return actions.ActionResult(True, str(target), status_code="ok")

    fakes.real_load_hold = reboot_hold.load_reboot_hold
    fakes.saved_limits = 0
    real_commit = reboot_hold.commit_reboot_hold

    def commit(actions_, **kwargs):
        fakes.saved_limits += bool(actions_)
        return real_commit(actions_, **kwargs)

    real_acquire = reboot_hold.RecoveryRunLock.acquire

    def acquire(self):
        fakes.pause("lock", "lock")
        return real_acquire(self)

    def dialog(kind: str, answer=None):
        def show(*args, **_kwargs):
            fakes.dialogs.append(f"{kind}:{args[1] if len(args) > 1 else ''}")
            if answer is None:
                return QMessageBox.StandardButton.Yes if fakes.answer_yes else QMessageBox.StandardButton.No
            return answer

        return staticmethod(show)

    ok = QMessageBox.StandardButton.Ok
    patches = [
        mock.patch.object(subprocess, "Popen", side_effect=fakes.refuse_process),
        mock.patch.object(os, "startfile", side_effect=fakes.refuse_process, create=True),
        mock.patch("app.paths._known_folder_desktop", return_value=root / "Desktop"),
        mock.patch.object(main, "is_admin", return_value=True),
        mock.patch.object(main, "hide_console"),
        mock.patch("app.main_window.is_process_elevated", return_value=True),
        mock.patch("app.main_window.get_user_info", return_value=mock.Mock(is_complete=lambda: True)),
        mock.patch.object(reboot_hold, "load_reboot_hold", side_effect=load_hold),
        mock.patch.object(reboot_hold, "commit_reboot_hold", side_effect=commit),
        mock.patch.object(reboot_hold.RecoveryRunLock, "acquire", acquire),
        mock.patch("app.health.check_edge_client_health", side_effect=health),
        mock.patch("app.f5_components.collect_components", return_value=[]),
        mock.patch.dict(diagnose.CHECKS, {name: make_check(name) for name in diagnose.CHECKS}),
        mock.patch.dict(actions.ACTIONS, {name: make_action(name) for name in actions.ACTIONS}),
        mock.patch.object(actions, "collect_support_pack", side_effect=pack),
        mock.patch("app.judgment.execution_allowed", return_value=(True, "")),
        mock.patch.object(QMessageBox, "question", dialog("question")),
        mock.patch.object(QMessageBox, "warning", dialog("warning", ok)),
        mock.patch.object(QMessageBox, "information", dialog("information", ok)),
        mock.patch.object(QDialog, "exec", lambda _self: QDialog.DialogCode.Accepted),
    ]
    stack = ExitStack()
    for patcher in patches:
        stack.enter_context(patcher)
    # The stand-ins stay in place until the process ends.
    _install.keep = stack.pop_all()


def _check(condition: bool, text: str) -> None:
    if not condition:
        raise AssertionError(text)


def _ready(win, fakes):
    # The first health check starts 200 ms after the window is built.
    return lambda: not win._startup_hold_pending and fakes.count("health") and win._health_thread is None


# Each scenario yields conditions to wait for. It ends once the window is asked to close.

def idle(win, fakes):
    yield _ready(win, fakes)
    _check(win.close(), "대기 상태의 창이 바로 닫혀야 함")


def startup(win, fakes):
    yield lambda: fakes.count("hold")
    _check(win._startup_hold_pending, "시작 확인이 진행 중이어야 함")
    _check(not win.close(), "시작 확인이 끝나기 전에는 닫히지 않아야 함")
    fakes.gates["hold"].set()


def health(win, fakes):
    yield lambda: fakes.count("health")
    _check(not win.close(), "상태 확인이 끝나기 전에는 닫히지 않아야 함")
    fakes.gates["health"].set()


def diagnosis(win, fakes):
    yield _ready(win, fakes)
    win._start_user_diagnosis("not_running")
    yield lambda: fakes.count("check:")
    _check(not win.close(), "진행 중인 점검이 끝나기 전에는 닫히지 않아야 함")
    _check(win._diag_worker._cancel, "점검 중지가 요청되어야 함")
    fakes.gates["check"].set()
    fakes.after = lambda: _check(fakes.count("check:") == 1, f"남은 점검이 실행됨: {fakes.entered}")


def diagnosis_done(win, fakes):
    yield _ready(win, fakes)
    win._start_user_diagnosis("not_running")
    yield lambda: fakes.count("check:")
    fakes.answer_yes = False
    _check(not win.close(), "점검 중에는 닫히지 않아야 함")
    _check(not win._diag_worker._cancel, "아니요를 선택하면 점검을 계속해야 함")
    fakes.gates["check"].set()
    yield lambda: win._diag_thread is None
    _check(not win._last_report.cancelled, "점검이 끝까지 실행되어야 함")
    _check(win.close(), "점검이 끝난 뒤에는 바로 닫혀야 함")


def _start_tool(win, action_id):
    from app.workflows import Step

    win._run_from_tools([Step(action_id, "모의 복구"), Step("rescan_devices", "장치 재검색")])


def recovery(win, fakes):
    yield _ready(win, fakes)
    _start_tool(win, "restart_vpn_services")
    yield lambda: fakes.count("action:restart_vpn_services")
    _check(not win.close(), "복구 중에는 닫히지 않아야 함")
    _check(win._worker._cancel, "복구 중지가 요청되어야 함")
    fakes.gates["action"].set()
    fakes.after = lambda: _check(
        fakes.count("action:rescan_devices") == 1, f"필수 마무리 작업이 실행되지 않음: {fakes.entered}"
    )


def recovery_protected(win, fakes):
    yield _ready(win, fakes)
    _start_tool(win, "repair_wan_miniports")
    yield lambda: fakes.count("action:repair_wan_miniports")
    _check(not win.close(), "중지할 수 없는 복구 중에는 닫히지 않아야 함")
    _check(not win._worker._cancel, "중지할 수 없는 복구를 중지하면 안 됨")
    _check(not win._close_after_job, "닫기가 예약되면 안 됨")
    _check(any(item.startswith("warning:복구 작업 진행 중") for item in fakes.dialogs), "안내가 표시되어야 함")
    fakes.gates["action"].set()
    yield lambda: win._thread is None and win._health_thread is None
    _check(win.close(), "복구가 끝난 뒤에는 바로 닫혀야 함")


def recovery_prepare(win, fakes):
    yield _ready(win, fakes)
    _start_tool(win, "restart_vpn_services")
    yield lambda: fakes.count("lock")
    _check(win._recovery_preparing, "사전 확인 중이어야 함")
    _check(not win.close(), "사전 확인이 끝나기 전에는 닫히지 않아야 함")
    fakes.gates["lock"].set()
    fakes.after = lambda: _check(
        fakes.count("action:") == 0, f"창을 닫은 뒤 복구가 시작됨: {fakes.entered}"
    )


def recovery_prepare_reboot(win, fakes):
    """Closing during preparation must not leave a reboot limit for a change that never ran."""
    yield _ready(win, fakes)
    _start_tool(win, "netsh_reset")
    yield lambda: fakes.count("lock")
    _check(not win.close(), "사전 확인이 끝나기 전에는 닫히지 않아야 함")
    fakes.gates["lock"].set()

    def after() -> None:
        _check(fakes.count("action:") == 0, f"창을 닫은 뒤 복구가 시작됨: {fakes.entered}")
        _check(fakes.saved_limits > 0, "재부팅 제한이 저장되는 경로를 지나야 함")
        state = fakes.real_load_hold()
        _check(not state.actions and not state.pending_action, f"재부팅 제한이 남음: {state}")

    fakes.after = after

def _start_user_recovery(win):
    from app.diagnose import CheckResult, DiagnosisReport

    win._last_symptom_id = "not_running"
    win._last_report = DiagnosisReport(
        symptom_id="not_running",
        symptom_title="실행",
        results=[CheckResult("f5_services", "서비스", "pc_issue", "중지", facts={"abnormal_services": "F5"})],
    )
    win._diagnosis_current = True
    win._apply_user_fix("restart_f5_services")


def recovery_recheck(win, fakes):
    yield _ready(win, fakes)
    _start_user_recovery(win)
    yield lambda: fakes.count("check:") and win._diag_thread is not None
    _check(not win.close(), "복구 후 점검 중에는 닫히지 않아야 함")
    fakes.gates["check"].set()


def recovery_done(win, fakes):
    yield _ready(win, fakes)
    _start_user_recovery(win)
    yield lambda: win._post_check_completed and not win._is_any_job_running() and win._health_thread is None
    _check(win.close(), "복구와 다시 점검이 끝난 뒤에는 바로 닫혀야 함")


def _start_pack(win):
    from app.diagnose import CheckResult, DiagnosisReport

    win._last_report = DiagnosisReport(
        symptom_id="slow", symptom_title="속도", results=[CheckResult("dns_vpn", "이름", "ok", "정상")]
    )
    win._save_last_report()


def collect(win, fakes):
    yield _ready(win, fakes)
    _start_pack(win)
    yield lambda: fakes.count("pack")
    _check(not win.close(), "자료 수집 중에는 닫히지 않아야 함")
    _check(win._pack_worker._cancel, "수집 중지가 요청되어야 함")
    fakes.gates["pack"].set()


def collect_done(win, fakes):
    yield _ready(win, fakes)
    _start_pack(win)
    yield lambda: win._pack_thread is None
    _check(any("저장 완료" in item for item in fakes.dialogs), f"완료 안내가 없음: {fakes.dialogs}")
    _check(win.close(), "자료 수집이 끝난 뒤에는 바로 닫혀야 함")


def quit_while_running(win, fakes):
    """The event loop ends without closeEvent while a check is still running."""
    from PyQt6.QtWidgets import QApplication

    yield _ready(win, fakes)
    win._start_user_diagnosis("not_running")
    yield lambda: fakes.count("check:")
    threading.Timer(1.0, fakes.gates["check"].set).start()
    QApplication.exit(0)


def quit_during_recovery(win, fakes):
    from PyQt6.QtWidgets import QApplication

    yield _ready(win, fakes)
    _start_tool(win, "repair_wan_miniports")
    yield lambda: fakes.count("action:repair_wan_miniports")
    threading.Timer(1.0, fakes.gates["action"].set).start()
    fakes.after = lambda: _check(
        fakes.count("action:rescan_devices") == 1, f"필수 마무리 작업이 실행되지 않음: {fakes.entered}"
    )
    QApplication.exit(0)


BLOCKED_GATE = {
    "startup": "hold",
    "health": "health",
    "diagnosis": "check",
    "diagnosis_done": "check",
    "recovery": "action",
    "recovery_protected": "action",
    "recovery_prepare": "lock",
    "recovery_prepare_reboot": "lock",
    "recovery_recheck": "check",
    "collect": "pack",
    "quit_while_running": "check",
    "quit_during_recovery": "action",
}
SCENARIOS = {
    func.__name__: func
    for func in (
        idle, startup, health, diagnosis, diagnosis_done, recovery, recovery_protected, recovery_prepare,
        recovery_prepare_reboot, recovery_recheck, recovery_done, collect, collect_done, quit_while_running, quit_during_recovery,
    )
}


def run(name: str) -> int:
    from PyQt6 import sip
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication

    import main

    fakes = Fakes()
    fakes.after = lambda: None
    root = Path(os.environ["F5_SHUTDOWN_ROOT"])
    _install(fakes, root)
    if name in BLOCKED_GATE:
        fakes.gates[BLOCKED_GATE[name]].clear()

    errors: list[str] = []
    windows: list = []
    real_window = main.MainWindow

    def make_window():
        win = real_window()
        windows.append(win)
        steps = SCENARIOS[name](win, fakes)
        state = {"wait": lambda: True, "deadline": time.monotonic() + STEP_TIMEOUT}
        timer = QTimer(QApplication.instance())

        def tick() -> None:
            try:
                if state["wait"] is None:
                    # The scenario asked for a close. It must finish on its own.
                    if time.monotonic() > state["deadline"]:
                        raise AssertionError("창이 닫히지 않음")
                    return
                if state["wait"]():
                    state["wait"] = next(steps, None)
                    state["deadline"] = time.monotonic() + STEP_TIMEOUT
                elif time.monotonic() > state["deadline"]:
                    raise AssertionError("기다린 상태가 되지 않음")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{type(exc).__name__}: {exc}")
                timer.stop()
                for gate in fakes.gates.values():
                    gate.set()
                QApplication.exit(1)

        timer.timeout.connect(tick)
        timer.start(20)
        return win

    with mock.patch.object(main, "MainWindow", side_effect=make_window):
        code = main.main()

    try:
        fakes.after()
    except AssertionError as exc:
        errors.append(str(exc))
    if not sip.isdeleted(windows[0]):
        errors.append("main()이 끝난 뒤에도 창이 정리되지 않음")
    if fakes.processes:
        errors.append(f"외부 프로세스 실행 시도: {fakes.processes}")
    for error in errors:
        print(f"[SHUTDOWN-ERROR] {error}", flush=True)
    print(f"[SHUTDOWN-END] {name} code={code} errors={len(errors)}", flush=True)
    return code or (3 if errors else 0)


if __name__ == "__main__":
    raise SystemExit(run(sys.argv[1]))
