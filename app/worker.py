"""Background worker for running actions without freezing the UI."""

from __future__ import annotations

import inspect
import threading

from PyQt6.QtCore import QObject, pyqtSignal, pyqtSlot

from app import actions
from app.workflows import Step

# Actions that mutate system/installer state and must not be force-killed mid-flight
NON_CANCELABLE_ACTIONS: frozenset[str] = frozenset(
    {
        "remove_edge_client",
        "reinstall_edge_client",
        "launch_verified_installer",
        "repair_wan_miniports",
        "remove_miniports",
        "netsh_reset",
        "install_root_certs",
        "run_sfc",
        "run_dism_restore",
    }
)

# Mandatory finish steps that must run even if a preceding step partially failed or cancel was requested
MANDATORY_FINISH_STEPS: frozenset[str] = frozenset({"rescan_devices"})


class ActionWorker(QObject):
    log = pyqtSignal(str)
    step_started = pyqtSignal(int, str)
    step_finished = pyqtSignal(int, bool, str)
    finished = pyqtSignal(bool)
    # (overall_ok, outcome_code): ok | failed | partial | cancelled | reboot_needed | recheck_failed | not_started
    finished_detail = pyqtSignal(bool, str)
    # GUI arms the reboot hold only after installer verification passes.
    arm_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self._cancel = False
        self._current_action_id = ""
        self.defer_reboot_arm = False
        self._arm_ready = threading.Event()
        self._arm_ok = False
        self.arm_callback = None
        self.finish_callback = None
        self.require_post_disconnect = False
        self.post_disconnect_report = None
        self.post_disconnect_action = ""
        self.post_disconnect_blocked = ""

    def note_arm_result(self, ok: bool) -> None:
        self._arm_ok = bool(ok)
        self._arm_ready.set()

    @property
    def current_action_id(self) -> str:
        return self._current_action_id

    def is_cancelable_now(self) -> bool:
        return self._current_action_id not in NON_CANCELABLE_ACTIONS

    def request_cancel(self) -> None:
        self._cancel = True
        try:
            from app.vpn_monitor import request_monitor_cancel

            request_monitor_cancel()
        except Exception:  # noqa: BLE001
            pass

    def _prepare_installer_step(self, step: Step) -> tuple[str, str]:
        """Verify a selected installer before the step starts.

        Returns ("", ""), ("not_started", message), or ("cancelled", message).
        The current action stays empty so the user can cancel during this check.
        """
        from app.install_diagnostics import installer_gate_applies, installer_gate_block

        if not installer_gate_applies([step.action_id]):
            return "", ""
        self.log.emit(
            "설치 파일 검증을 진행합니다. 서명과 보안 이벤트 확인에는 시간이 걸릴 수 있습니다."
        )
        if self._cancel:
            message = "설치 파일 검증 전에 중지가 요청되어 설치와 삭제를 시작하지 않습니다."
            self.log.emit(message)
            return "cancelled", message
        blocked = installer_gate_block([step.action_id])
        if self._cancel:
            message = "설치 파일 검증 중 중지가 요청되어 설치와 삭제를 시작하지 않습니다."
            self.log.emit(message)
            return "cancelled", message
        if blocked:
            self.log.emit(blocked)
            self.log.emit("설치 파일 검증에 실패하여 기존 제품 삭제와 설치를 실행하지 않습니다.")
            return "not_started", blocked
        if self.defer_reboot_arm:
            self.log.emit("설치 파일 검증을 통과했습니다. 재부팅 제한을 준비한 뒤 계속합니다.")
            self._arm_ok = False
            self._arm_ready.clear()
            if self.arm_callback is not None:
                from app.ui_timing import timed

                with timed("deferred_reboot_arm"):
                    try:
                        self.note_arm_result(bool(self.arm_callback()))
                    except Exception:  # noqa: BLE001
                        self.note_arm_result(False)
            else:
                self.arm_requested.emit()
            if not self._arm_ready.wait(120):
                message = "재부팅 제한 준비가 끝나지 않아 설치와 삭제를 시작하지 않습니다."
                self.log.emit(message)
                return "not_started", message
            if not self._arm_ok:
                message = "재부팅 제한을 저장하지 못해 설치와 삭제를 시작하지 않습니다."
                self.log.emit(message)
                return "not_started", message
            if self._cancel:
                message = "재부팅 제한을 준비한 뒤, 변경 전에 중지가 요청되어 설치와 삭제를 시작하지 않습니다."
                self.log.emit(message)
                return "cancelled", message
        else:
            self.log.emit("설치 파일 검증을 통과했습니다.")
        return "", ""

    def _call_action(self, fn, action_id: str):
        sig = inspect.signature(fn)
        kwargs = {}
        if "cancel_check" in sig.parameters:
            kwargs["cancel_check"] = lambda: self._cancel
        if "service_names" in sig.parameters:
            targets = actions._RECOVERY_SERVICE_TARGETS.get(action_id)
            if targets is not None:
                kwargs["service_names"] = list(targets)
        if kwargs:
            return fn(self.log.emit, **kwargs)
        return fn(self.log.emit)

    @pyqtSlot(object)
    def run_steps(self, jobs: object) -> None:
        """jobs: list[Step] or list[tuple[int, Step]] (ui_index, step)."""
        overall = False
        outcome = "failed"
        pack_result_final = False
        try:
            self._cancel = False
            assert isinstance(jobs, list)
            overall = True
            outcome = "ok"
            step_outcomes: list[str] = []
            mandatory_failed = False
            record_artifact = None  # type: ignore[assignment]
            use_work_session = False
            try:
                from app.collect_session import (
                    begin_collection_session,
                    job_needs_work_session,
                    record_artifact as _record_artifact,
                )

                action_ids = []
                for item in jobs:
                    step = item[1] if isinstance(item, tuple) else item
                    action_ids.append(getattr(step, "action_id", ""))
                # Individual tools write to Desktop/개별 도구 결과 (no Work session).
                # Only support-pack jobs use LOCALAPPDATA Work/<job_id>.
                use_work_session = job_needs_work_session(action_ids)
                if use_work_session:
                    begin_collection_session()
                record_artifact = _record_artifact
            except Exception:  # noqa: BLE001
                record_artifact = None  # type: ignore[assignment]
                use_work_session = False

            for i, item in enumerate(jobs):
                if isinstance(item, tuple):
                    ui_index, step = item
                else:
                    ui_index, step = i, item
                assert isinstance(step, Step)

                if self._cancel and step.action_id not in MANDATORY_FINISH_STEPS:
                    self.log.emit("중지 요청으로 남은 일반 작업을 건너뜁니다.")
                    overall = False
                    outcome = "cancelled"
                    # Still execute any mandatory finish steps remaining in the queue
                    for rem in jobs[i:]:
                        rem_step = rem[1] if isinstance(rem, tuple) else rem
                        if rem_step.action_id in MANDATORY_FINISH_STEPS:
                            self.log.emit(f"—— 필수 마무리 작업 실행: {rem_step.title} ——")
                            rem_fn = actions.ACTIONS.get(rem_step.action_id)
                            if rem_fn:
                                try:
                                    rem_res = self._call_action(rem_fn, rem_step.action_id)
                                    if not rem_res.ok:
                                        mandatory_failed = True
                                        self.log.emit(
                                            f"[필수 마무리 실패] {rem_step.title}: {rem_res.message}"
                                        )
                                except Exception as exc:  # noqa: BLE001
                                    mandatory_failed = True
                                    self.log.emit(f"[필수 마무리 오류] {rem_step.title}: {exc}")
                    break

                verdict, detail = self._prepare_installer_step(step)
                if verdict == "cancelled":
                    overall = False
                    outcome = "cancelled"
                    step_outcomes.append("cancelled")
                    break
                if verdict == "not_started":
                    self.step_finished.emit(ui_index, False, detail)
                    overall = False
                    step_outcomes.append("not_started")
                    break
                self._current_action_id = step.action_id
                self.step_started.emit(ui_index, step.title)
                self.log.emit(f"—— {step.title} ——")
                if step.action_id == "reinstall_edge_client":
                    try:
                        from app.reinstall_debug import dbg

                        dbg("worker_step_start", step.action_id)
                    except Exception:  # noqa: BLE001
                        pass
                fn = actions.ACTIONS.get(step.action_id)
                if not fn:
                    self.log.emit("실행할 수 없는 작업입니다.")
                    self.step_finished.emit(ui_index, False, "unknown action")
                    overall = False
                    step_outcomes.append("failed")
                    continue
                if self.require_post_disconnect and step.action_id not in (
                    "collect_f5_logs",
                    "collect_filtered_events",
                ):
                    from app.judgment import post_disconnect_live_state_allowed

                    allowed, reason = post_disconnect_live_state_allowed(
                        self.post_disconnect_report,
                        self.post_disconnect_action or step.action_id,
                    )
                    if not allowed:
                        self.post_disconnect_blocked = reason
                        self.log.emit(reason)
                        self.step_finished.emit(ui_index, False, reason)
                        overall = False
                        outcome = "not_started"
                        step_outcomes.append("not_started")
                        break
                try:
                    result = self._call_action(fn, step.action_id)
                    self.step_finished.emit(ui_index, result.ok, result.message)
                    st_code = getattr(result, "status_code", "") or (
                        "ok" if result.ok else "failed"
                    )
                    # The standalone ZIP collector reports actual interruption as
                    # "cancelled". A late click cannot undo a settled result.
                    # Never suppress cancellation of remaining batch steps.
                    if len(jobs) == 1 and step.action_id == "collect_support_pack":
                        pack_result_final = getattr(result, "status_code", "") in (
                            "ok", "partial", "failed",
                        )
                    step_outcomes.append(st_code)
                    if record_artifact is not None:
                        try:
                            record_artifact(
                                step.action_id,
                                result.message or "",
                                ok=result.ok,
                                status_code=st_code,
                            )
                        except Exception:  # noqa: BLE001
                            pass
                    if not result.ok:
                        overall = False
                        if step.action_id in MANDATORY_FINISH_STEPS:
                            mandatory_failed = True
                    # Skip post-fix recheck when explicitly requested or when no recovery ran
                    if getattr(result, "skip_followup", False):
                        self.log.emit("후속 재검사를 건너뜁니다 (복구 내부 검증 완료 또는 미실행).")
                        continue
                    for follow in actions.POST_FIX_RECHECKS.get(step.action_id, []):
                        if self._cancel and follow not in MANDATORY_FINISH_STEPS:
                            break
                        follow_fn = actions.ACTIONS.get(follow)
                        if not follow_fn:
                            continue
                        self.log.emit(f"—— 조치 후 재검사: {follow} ——")
                        try:
                            follow_result = self._call_action(follow_fn, follow)
                            if not follow_result.ok:
                                overall = False
                                if follow in MANDATORY_FINISH_STEPS:
                                    mandatory_failed = True
                                step_outcomes.append("recheck_failed")
                                self.log.emit(
                                    f"재검사 실패: {follow} — {follow_result.message}"
                                )
                        except Exception as exc:  # noqa: BLE001
                            overall = False
                            if follow in MANDATORY_FINISH_STEPS:
                                mandatory_failed = True
                            step_outcomes.append("recheck_failed")
                            self.log.emit(f"재검사 오류: {exc}")
                except Exception as exc:  # noqa: BLE001
                    self.log.emit(f"오류: {exc}")
                    self.step_finished.emit(ui_index, False, str(exc))
                    overall = False
                    if step.action_id in MANDATORY_FINISH_STEPS:
                        mandatory_failed = True
                    step_outcomes.append("failed")
                finally:
                    self._current_action_id = ""

            has_reboot = (
                "reboot_needed" in step_outcomes
                or "reboot_required" in step_outcomes
                or "partial_reboot" in step_outcomes
            )
            has_failure = any(
                s in step_outcomes for s in ("failed", "partial", "partial_reboot", "recheck_failed")
            )
            if mandatory_failed:
                # Mandatory finish failure must NEVER be masked by cancelled or reboot_needed
                outcome = "mandatory_failed"
                overall = False
            elif "partial_reboot" in step_outcomes or (has_reboot and has_failure):
                # Surface BOTH failure/partial AND reboot-needed together
                outcome = "partial_reboot"
                overall = False
            elif (
                (self._cancel and not pack_result_final)
                or outcome == "cancelled"
                or "cancelled" in step_outcomes
            ):
                outcome = "cancelled"
                overall = False
            elif "reboot_required" in step_outcomes:
                outcome = "reboot_required"
            elif "reboot_needed" in step_outcomes:
                outcome = "reboot_needed"
            elif "partial" in step_outcomes:
                outcome = "partial"
                overall = False
            elif step_outcomes and all(item == "not_started" for item in step_outcomes):
                outcome = "not_started"
                overall = False
            elif "failed" in step_outcomes:
                outcome = "failed"
                overall = False
            elif "recheck_failed" in step_outcomes:
                outcome = "recheck_failed"
                overall = False
            elif "unknown" in step_outcomes:
                outcome = "unknown"
                overall = False
            else:
                outcome = "ok" if overall else "failed"
        except Exception as exc:  # noqa: BLE001
            self.log.emit(f"오류: {exc}")
            overall = False
            outcome = "failed"
        finally:
            self._current_action_id = ""
            try:
                from app.collect_session import end_collection_session

                end_collection_session(
                    was_cancelled=(self._cancel and not pack_result_final) or outcome == "cancelled",
                )
            except Exception:  # noqa: BLE001
                pass
            if self.finish_callback is not None:
                from app.ui_timing import timed

                with timed("recovery_completion_settlement"):
                    try:
                        self.finish_callback(outcome)
                    except Exception as exc:  # noqa: BLE001
                        self.log.emit(f"완료 처리 중 오류: {exc}")
            self.finished_detail.emit(overall, outcome)
            self.finished.emit(overall)
