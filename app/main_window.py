"""Main window — sidebar + stacked pages (original UI + symptom diagnosis)."""

from __future__ import annotations

from functools import partial

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QCloseEvent, QIcon
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from app import APP_NAME, __version__
from app.actions import (
    HIGH_RISK_ACTIONS,
    IMPACT_NOTES,
    get_action_category,
    is_process_elevated,
)
from app.admin_checks import AdminItem
from app.paths import resource_path
from app.pages import (
    GuidePage,
    HomePage,
    IssueDetailPage,
    ToolsPage,
    VpnWizardPage,
)
from app.user_info import get_user_info, set_selected_symptom_title
from app.user_symptoms import get_symptom
from app.worker import ActionWorker
from app.workflows import Step


NAV_ITEMS = [
    ("홈", "home"),
    ("VPN 문제 해결", "issues"),
    ("기술지원 도구", "tools"),
    ("이용 가이드", "guide"),
]


def format_action_completion_message(category: str, outcome: str) -> str:
    """Return accurate completion message tailored to action category and outcome."""
    table: dict[str, dict[str, str]] = {
        "diagnose": {
            "ok": "[진단 완료] 진단이 정상으로 완료되었습니다.",
            "unknown": "[진단 완료 · 확인 불가] 일부 항목의 상태를 확정할 수 없습니다. 로그를 확인해 주세요.",
            "partial": "[진단 완료 · 부분 완료] 일부 진단 항목에서 이상 또는 오류가 확인되었습니다.",
            "cancelled": "[진단 중지] 사용자 요청으로 진단이 중지되었습니다.",
            "failed": "[진단 실패] 진단 실행 중 오류가 발생했습니다. 로그를 확인해 주세요.",
        },
        "analyze": {
            "ok": "[분석 완료] 분석 및 결과 파일 저장이 완료되었습니다.",
            "unknown": "[분석 완료 · 확인 불가] 분석 대상이 없거나 결과를 확정할 수 없습니다.",
            "partial": "[분석 부분 완료] 결과 파일은 저장되었으나 일부 분석 항목이 실패했습니다.",
            "cancelled": "[분석 중지] 사용자 요청으로 분석이 중지되었습니다.",
            "failed": "[분석 실패] 분석 실행 중 오류가 발생했습니다. 로그를 확인해 주세요.",
        },
        "collect": {
            "ok": "[자료 수집 완료] 명령 실행 및 결과 파일 저장이 완료되었습니다.",
            "partial": "[자료 수집 부분 완료] 일부 파일은 저장되었으나 수집에 실패한 항목이 있습니다.",
            "unknown": "[자료 수집 · 확인 불가] 수집 대상 상태를 확인할 수 없습니다.",
            "cancelled": "[자료 수집 중지] 사용자 요청으로 수집이 중지되었습니다.",
            "failed": "[자료 수집 실패] 자료 수집 명령 실행에 실패했습니다. 로그를 확인해 주세요.",
        },
        "monitor": {
            "ok": "[모니터링 완료] 지정 시간 모니터링 및 결과 파일 저장이 완료되었습니다.",
            "partial": "[모니터링 부분 완료] 모니터링이 끝났으나 검사 오류 또는 확인 불가 구간이 있었습니다.",
            "unknown": "[모니터링 · 확인 불가] 터널 상태를 확정할 수 없는 구간이 있었습니다.",
            "cancelled": "[모니터링 중지] 사용자 요청으로 모니터링을 중지하고 기록을 저장했습니다.",
            "failed": "[모니터링 실패] 모니터링 실행 중 오류가 발생했습니다.",
        },
        "compare": {
            "ok": "[비교 완료] VPN 연결 전후 비교 및 결과 저장이 완료되었습니다.",
            "partial": "[비교 부분 완료] 비교 결과는 저장되었으나 스냅샷 수집·파싱 오류가 포함되어 있습니다.",
            "cancelled": "[비교 중지] 사용자 요청으로 비교가 중지되었습니다.",
            "failed": "[비교 실패] 비교 대상 스냅샷이 없거나 비교 중 오류가 발생했습니다.",
        },
        "external_tool": {
            "ok": "[도구 실행 완료] 외부 도구 실행이 완료되었습니다.",
            "failed": "[도구 실행 실패] 외부 도구를 실행하지 못했습니다. 로그를 확인해 주세요.",
            "cancelled": "[도구 실행 중지] 작업이 중지되었습니다.",
        },
        "recovery": {
            "ok": "[복구 명령 완료] 복구 명령 실행 및 사후 검증이 완료되었습니다.",
            "reboot_needed": "[복구 명령 완료 · 재부팅 필요] 재부팅 후 사후 상태 및 VPN 연결을 다시 확인해 주세요.",
            "partial_reboot": "[복구 부분 실패 · 재부팅 필요] 일부 항목이 실패했으며 변경된 설정 적용을 위해 재부팅 및 수동 확인이 필요합니다.",
            "mandatory_failed": "[복구 실패 · 필수 마무리 오류] 필수 마무리 작업(장치 재검색 등)이 실패했습니다. 로그를 확인해 주세요.",
            "recheck_failed": "[복구 명령 완료 · 사후 검증 미충족] 복구 명령은 실행되었으나 사후 검증을 통과하지 못했습니다.",
            "partial": "[복구 부분 완료] 일부 복구 항목만 완료되었습니다. 로그를 확인해 주세요.",
            "unknown": "[복구 명령 완료 · 확인 불가] 사후 검증 결과를 확정할 수 없습니다.",
            "cancelled": "[복구 중지] 작업이 중지되었습니다. 필수 마무리 실행 여부를 로그에서 확인해 주세요.",
            "failed": "[복구 실패] 복구 명령 실행에 실패했습니다. 로그를 확인해 주세요.",
        },
    }
    cat_map = table.get(category, table["recovery"])
    return cat_map.get(outcome, f"[{category}] 작업이 끝났습니다 ({outcome}).")


class _HealthProbe(QObject):
    finished = pyqtSignal(str, str, list, list)

    def run(self) -> None:
        from app.health import HealthItem, check_edge_client_health

        try:
            result = check_edge_client_health()
            self.finished.emit(
                result.status,
                result.summary,
                list(result.reasons),
                list(result.items),
            )
        except Exception as exc:  # noqa: BLE001
            self.finished.emit(
                "Unknown",
                "Unknown",
                [f"설치 상태 검사 중 오류가 발생했습니다: {exc}"],
                [HealthItem("설치 상태 검사", "unknown", str(exc))],
            )


class _DiagnoseWorker(QObject):
    log = pyqtSignal(str)
    progress = pyqtSignal(int, int, str)
    finished = pyqtSignal(object)

    def __init__(self) -> None:
        super().__init__()
        self._cancel = False
        self.check_ids_override: tuple[str, ...] | None = None

    def request_cancel(self) -> None:
        self._cancel = True

    def run(self, symptom_id: str) -> None:
        from app.diag_context import filter_symptom_check_ids
        from app.diag_log import append_diag_event
        from app.diagnose import run_diagnosis

        try:
            sym = get_symptom(symptom_id)
            if not sym:
                self.finished.emit(None)
                return
            self.log.emit(f"{sym.title} 점검을 시작합니다…")
            append_diag_event(f"worker_start symptom={symptom_id}")

            def _log(msg: str) -> None:
                if not self._cancel:
                    self.log.emit(msg)

            def _progress(cur: int, total: int, cid: str) -> None:
                if not self._cancel:
                    self.progress.emit(cur, total, cid)

            source_ids = self.check_ids_override or sym.check_ids
            check_ids = filter_symptom_check_ids(sym.id, source_ids)
            report = run_diagnosis(
                sym.id,
                sym.title,
                check_ids,
                _log,
                cancel_check=lambda: self._cancel,
                progress_cb=_progress,
            )
            if self._cancel:
                self.log.emit("중지되었습니다.")
            append_diag_event(f"worker_finish symptom={symptom_id} cancelled={bool(report and report.cancelled)}")
            self.finished.emit(report)
        except Exception as exc:  # noqa: BLE001
            append_diag_event(f"worker_exception symptom={symptom_id} err={exc!r}")
            self.log.emit("점검 중 오류가 발생했습니다. 확인 불가 결과로 표시합니다.")
            from app.diagnose import CheckResult, DiagnosisReport

            fallback = DiagnosisReport(
                symptom_id=symptom_id,
                symptom_title=symptom_id,
                started_at="",
            )
            fallback.results.append(
                CheckResult(
                    "diagnosis_runtime",
                    "진단 실행",
                    "unknown",
                    "점검 중 오류가 발생해 결과를 확인하지 못했습니다. 프로그램을 종료하지 않았습니다.",
                    str(exc),
                )
            )
            self.finished.emit(fallback)


def support_pack_state(result: object) -> tuple[str, str]:
    """How the save ended and the path to show: done, partial, unconfirmed, failed or cancelled.

    The result decides, not the stop button: a stop request that arrives after the ZIP is
    complete changes nothing. The message is a path only when something was saved.
    """
    from pathlib import Path

    path = str(getattr(result, "message", "") or "")
    if getattr(result, "status_code", "") == "cancelled":
        return "cancelled", ""
    if path.lower().endswith(".zip"):
        return ("done" if getattr(result, "ok", False) else "partial"), path
    if path and Path(path).is_dir():
        return "unconfirmed", path
    return "failed", ""


class _SupportPackWorker(QObject):
    """Save diagnosis text + collect engineer materials, then open folder."""

    log = pyqtSignal(str)
    finished = pyqtSignal(str, str)  # state and path from support_pack_state

    def __init__(self) -> None:
        super().__init__()
        self._cancel = False
        self.include_event_logs = False
        self.include_f5_report = False

    def request_cancel(self) -> None:
        self._cancel = True

    def run(self, report: object) -> None:
        self.finished.emit(*self._collect(report))

    def _collect(self, report: object) -> tuple[str, str]:
        from app.actions import collect_support_pack
        from app.collect_session import (
            begin_collection_session,
            end_collection_session,
            record_artifact,
        )
        from app.diagnose import save_diagnosis_report

        def _log(msg: str) -> None:
            if not self._cancel:
                self.log.emit(msg)

        state, path = "failed", ""
        try:
            begin_collection_session()
            if report is not None:
                saved = save_diagnosis_report(report, _log)  # type: ignore[arg-type]
                record_artifact(
                    "save_diagnosis_report",
                    str(saved),
                    ok=True,
                    status_code="ok",
                )
                _log(f"점검 요약 저장: {saved.name}")
            if self._cancel:
                state = "cancelled"
            else:
                result = collect_support_pack(
                    _log,
                    include_f5_report=self.include_f5_report,
                    include_event_logs=self.include_event_logs,
                    cancel_check=lambda: self._cancel,
                )
                state, path = support_pack_state(result)
        except Exception as exc:  # noqa: BLE001
            self.log.emit(f"오류: {exc}")
            state, path = ("cancelled" if self._cancel else "failed"), ""
        finally:
            end_collection_session(was_cancelled=state == "cancelled")
        return state, path


class _AdminMixedWorker(QObject):
    log = pyqtSignal(str)
    finished = pyqtSignal(bool)

    def __init__(self) -> None:
        super().__init__()
        self._cancel = False
        # A stop request may arrive after the last result was committed.
        # Only a skipped item or an interrupted action makes the batch cancelled.
        self.was_cancelled = False

    def request_cancel(self) -> None:
        self._cancel = True

    def run(self, items: list) -> None:
        from app import actions
        from app.collect_session import (
            begin_collection_session,
            end_collection_session,
            job_needs_work_session,
            record_artifact,
        )
        from app.diagnose import CHECKS

        action_ids = [
            item.target
            for item in items
            if getattr(item, "kind", "") == "action" and getattr(item, "target", "")
        ]
        # Pack jobs need Work/; standalone admin tool runs go to 개별 도구 결과.
        if job_needs_work_session(action_ids):
            begin_collection_session()
        overall = True
        try:
            for item in items:
                if self._cancel:
                    self.was_cancelled = True
                    self.log.emit("중지되었습니다.")
                    overall = False
                    break
                assert isinstance(item, AdminItem)
                self.log.emit(f"—— {item.title} ——")
                try:
                    if item.kind == "diagnose":
                        fn = CHECKS.get(item.target)
                        if not fn:
                            self.log.emit("알 수 없는 점검입니다.")
                            overall = False
                            continue
                        result = fn(self.log.emit)
                        self.log.emit(f"[{result.status}] {result.user_label}: {result.user_detail}")
                        if result.tech_detail:
                            self.log.emit(f"  tech: {result.tech_detail}")
                        if result.status in ("pc_issue", "fail"):
                            overall = False
                    else:
                        fn = actions.ACTIONS.get(item.target)
                        if not fn:
                            self.log.emit("알 수 없는 작업입니다.")
                            overall = False
                            continue
                        # Avoid regenerating F5 report inside support pack when already collected
                        if item.target == "collect_support_pack":
                            r = actions.collect_support_pack(
                                self.log.emit,
                                include_f5_report=False,
                                include_event_logs=False,
                                cancel_check=lambda: self._cancel,
                            )
                        else:
                            import inspect

                            if "cancel_check" in inspect.signature(fn).parameters:
                                r = fn(self.log.emit, cancel_check=lambda: self._cancel)
                            else:
                                r = fn(self.log.emit)
                        status = getattr(r, "status_code", "") or ("ok" if r.ok else "failed")
                        if status == "cancelled":
                            self.was_cancelled = True
                            overall = False
                        record_artifact(
                            item.target,
                            r.message or "",
                            ok=r.ok,
                            status_code=status,
                        )
                        if not r.ok or status in ("failed", "partial", "recheck_failed"):
                            overall = False
                except Exception as exc:  # noqa: BLE001
                    self.log.emit(f"오류: {exc}")
                    overall = False
                if self.was_cancelled:
                    break
        finally:
            end_collection_session(was_cancelled=self.was_cancelled)
        self.finished.emit(overall)


class MainWindow(QMainWindow):
    background_log = pyqtSignal(str)
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.resize(1100, 760)
        icon = resource_path("branding", "app_icon.ico")
        if icon.exists():
            self.setWindowIcon(QIcon(str(icon)))

        self._thread: QThread | None = None
        self._worker: ActionWorker | None = None
        self._diag_thread: QThread | None = None
        self._diag_worker: _DiagnoseWorker | None = None
        self._pack_thread: QThread | None = None
        self._pack_worker: _SupportPackWorker | None = None
        self._admin_thread: QThread | None = None
        self._admin_worker: _AdminMixedWorker | None = None
        self._health_thread: QThread | None = None
        self._health_probe: _HealthProbe | None = None
        self._active_log_target = "issue"
        self._active_user_recovery = None
        self._active_action_category = "recovery"
        self._health_generation = 0
        self._health_probe_gen = 0
        self._pending_recheck_symptom = ""
        self._diag_preserve_console = False
        self._close_after_job = False
        self._last_report = None
        self._report_before_recovery = None
        from PyQt6.QtWidgets import QApplication

        from app.dialogs import install_korean_buttons

        app_instance = QApplication.instance()
        if app_instance is not None:
            install_korean_buttons(app_instance)

        self._exhausted_actions: set[str] = set()
        self._normalized_actions: set[str] = set()
        self._archived_recovery_history: list[str] = []
        self._completed_symptoms: list[str] = []
        self._recovery_history: list[str] = []
        self._recovery_mutated = False
        self._diagnosis_current = True
        self._post_check_completed = False
        self._last_symptom_id = ""
        self._home_findings_checks: tuple[str, ...] = ()
        self._pending_home_findings = False
        self._reboot_pending_action = ""
        self._reboot_pending_added: set[str] = set()
        self._deferred_reboot_risk: list[str] = []
        self.background_log.connect(self._append_log_ui)
        self._recovery_run_lock = None
        self._recovery_lock_owner = None
        self._recovery_lock_thread = None
        self._guard_messages: list[tuple[str, str, str]] = []
        self._recovery_preparing = False
        self._recovery_settling = False
        self._prepare_thread = None
        self._prepare_worker = None
        self._settle_thread = None
        self._settle_worker = None
        self._completion_settled = False
        self._startup_hold_pending = True
        self._startup_hold_thread = None
        self._startup_hold_worker = None
        self._reboot_hold: set[str] = set()
        self._reboot_storage_unverified = False
        self._reboot_hold_notice = ""
        self._recovery_phase = "idle"
        self._startup_hold_result: object = ...
        self._startup_hold_worker_thread = None
        self._startup_hold_timer = QTimer(self)
        self._startup_hold_timer.setInterval(50)
        self._startup_hold_timer.timeout.connect(self._poll_startup_hold)
        self._start_loaded_reboot_hold()

        central = QWidget()
        self.setCentralWidget(central)
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        layout.addWidget(self._build_nav())
        self.stack = QStackedWidget()
        self.stack.setObjectName("contentHost")
        layout.addWidget(self.stack, stretch=1)

        self.home = HomePage()
        self.wizard = VpnWizardPage()
        self.user_info = self.wizard.info_page
        self.issues = self.wizard.symptom_page
        self.user_progress = self.wizard.progress_page
        self.user_result = self.wizard.result_page
        self.issue_detail = IssueDetailPage()
        self.tools = ToolsPage()
        self.guide = GuidePage()

        # 0 home, 1 vpn wizard, 2 issue_detail, 3 tools, 4 guide
        for w in (
            self.home,
            self.wizard,
            self.issue_detail,
            self.tools,
            self.guide,
        ):
            self.stack.addWidget(w)

        self._pending_reboot_outcome = False
        self.home.open_issues.connect(self._enter_vpn_solve)
        self.home.open_tools.connect(lambda: self._goto("tools"))
        self.home.open_guide.connect(lambda: self._goto("guide"))
        self.home.start_troubleshoot.connect(self._enter_vpn_solve)
        self.home.continue_troubleshoot.connect(self._resume_vpn_solve)
        self.home.restart_troubleshoot.connect(self._confirm_restart_vpn_solve)
        self.home.solve_found_issues.connect(self._solve_found_home_issues)
        self.home.refresh_health.connect(self._start_health_check)
        self.issues.run_symptom.connect(self._start_user_diagnosis)
        self.issues.symptom_selected.connect(self._clear_previous_check_status)
        self.issues.goto_connect_check.connect(self._goto_connect_problem_check)
        self.issues.back_requested.connect(self._wizard_back_to_info)
        self.issue_detail.back.connect(self._back_to_issue_hub)
        self.issue_detail.run_steps.connect(self._run_from_issue)
        self.issue_detail.btn_stop.clicked.connect(self._cancel)
        self.tools.run_steps.connect(self._run_from_tools)
        self.tools.run_batch_checks.connect(self._run_admin_selected)
        self.tools.cancel_requested.connect(self._cancel_tools)
        self.user_info.saved.connect(self._on_user_info_saved)
        self.user_info.continue_flow.connect(self._on_user_info_continue)
        self.user_info.back_requested.connect(self._on_user_info_back)
        self.user_progress.cancel.connect(self._cancel_user_progress)
        self.user_result.back_home.connect(self._choose_other_symptom)
        self.user_result.choose_other.connect(self._choose_other_symptom)
        self.user_result.edit_inputs.connect(self._edit_diagnosis_inputs)
        self.user_result.recheck.connect(self._recheck_last)
        self.user_result.save_report.connect(self._save_last_report)
        self.user_result.apply_fix.connect(self._apply_user_fix)
        self.user_result.outcome_resolved.connect(self._on_outcome_resolved)
        self.user_result.outcome_unresolved.connect(self._on_outcome_unresolved)
        self.user_result.outcome_recheck.connect(self._recheck_last)
        self.user_result.request_monitor.connect(self._start_user_vpn_monitor)
        self.user_result.cancel_recovery.connect(self._cancel_user_recovery_progress)
        self.user_result.goto_connect_check.connect(self._goto_connect_problem_check)

        status = QStatusBar()
        status.setMinimumHeight(30)
        status.setStyleSheet("QStatusBar::item { border: none; }")
        # Keep the publisher visible while showMessage() reports job progress.
        publisher = QLabel(f"제작  (주)엔큐리티    |    v{__version__}", status)
        publisher.setObjectName("publisherVersion")
        publisher.setAccessibleName(f"제작사 (주)엔큐리티, 버전 {__version__}")
        publisher.setStyleSheet("color: #475569; font-size: 13px; padding: 3px 10px;")
        status.addPermanentWidget(publisher)
        status.showMessage(
            "관리자 권한으로 실행 중" if is_process_elevated() else "일반 사용자 권한으로 실행 중 (일부 복구 작업에는 관리자 권한이 필요해요)"
        )
        self.setStatusBar(status)

        self.nav_list.setCurrentRow(0)
        self._refresh_user_info_status()
        self._refresh_home_solve_cta()
        self.home.set_health_pending()
        QTimer.singleShot(200, self._start_health_check)

    def _build_nav(self) -> QWidget:
        frame = QFrame()
        frame.setObjectName("navFrame")
        frame.setFixedWidth(220)
        v = QVBoxLayout(frame)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        header = QFrame()
        header.setObjectName("navHeader")
        hl = QVBoxLayout(header)
        title = QLabel("F5 SSL VPN")
        title.setStyleSheet("font-size: 16px; font-weight: 700; color: #0260EA;")
        hl.addWidget(title)
        sub = QLabel("Troubleshoot Tool")
        sub.setObjectName("muted")
        hl.addWidget(sub)
        v.addWidget(header)

        self.nav_list = QListWidget()
        self.nav_list.setObjectName("navList")
        for label, _key in NAV_ITEMS:
            QListWidgetItem(label, self.nav_list)
        self.nav_list.currentRowChanged.connect(self._on_nav)
        v.addWidget(self.nav_list, stretch=1)
        return frame

    def _stack_index(self, key: str) -> int:
        return {
            "home": 0,
            "issues": 1,
            "user_info": 1,
            "symptom_progress": 1,
            "symptom_result": 1,
            "issue_detail": 2,
            "tools": 3,
            "guide": 4,
        }[key]

    def _on_nav(self, row: int) -> None:
        if row < 0 or row >= len(NAV_ITEMS):
            return
        key = NAV_ITEMS[row][1]
        if key == "issues":
            self._enter_vpn_solve(from_nav=True)
            return
        self.stack.setCurrentIndex(self._stack_index(key))
        if key == "home":
            self._refresh_home_solve_cta()
            self.statusBar().showMessage(f"설치 상태: {self.home.overall_status_text()}")

    def _goto(self, key: str) -> None:
        if key in ("issues", "user_info", "symptom_progress", "symptom_result"):
            nav_idx = next(i for i, (_label, k) in enumerate(NAV_ITEMS) if k == "issues")
            self.nav_list.blockSignals(True)
            self.nav_list.setCurrentRow(nav_idx)
            self.nav_list.blockSignals(False)
            self.stack.setCurrentIndex(self._stack_index("issues"))
            return
        nav_idx = next(i for i, (_label, k) in enumerate(NAV_ITEMS) if k == key)
        if self.nav_list.currentRow() == nav_idx:
            self._on_nav(nav_idx)
        else:
            self.nav_list.setCurrentRow(nav_idx)

    def _ensure_user_info(self) -> bool:
        if get_user_info().is_complete():
            return True
        QMessageBox.information(
            self,
            "기본 정보 필요",
            "계속하려면 VPN 문제 해결의 기본 정보 단계에서\n"
            "VPN 로그인 ID·문제 발생 일시·VPN 접속 주소를 입력해 주세요.",
        )
        self._enter_vpn_solve()
        return False

    def _show_vpn_wizard(self, status: str) -> None:
        self.nav_list.blockSignals(True)
        self.nav_list.setCurrentRow(
            next(i for i, (_, k) in enumerate(NAV_ITEMS) if k == "issues")
        )
        self.nav_list.blockSignals(False)
        self.stack.setCurrentIndex(self._stack_index("issues"))
        self.statusBar().showMessage(status)
        self._refresh_home_solve_cta()

    def _enter_vpn_solve(self, *, from_nav: bool = False, force_new: bool = False) -> None:
        """Enter VPN solve: resume in-progress session, or start blank only when needed."""
        if self._is_any_job_running():
            # Protect in-progress diagnosis/recovery/pack — do not reset wizard state
            self._show_vpn_wizard("작업이 진행 중입니다. 완료 또는 중지 후 새 진단을 시작할 수 있습니다.")
            return
        if force_new or not self.wizard.has_active_session():
            from app.edge_install import set_pending_installer

            self._pending_home_findings = False
            self.wizard.begin_new_session()
            set_pending_installer(None)
            self._last_report = None
            self._last_symptom_id = ""
            self._pending_recheck_symptom = ""
            self._exhausted_actions = set()
            self._normalized_actions = set()
            self._report_before_recovery = None
            self._recovery_history = []
            self._archived_recovery_history = []
            self._completed_symptoms = []
            self._recovery_phase = "reboot_pending" if self._reboot_limits_active() else "idle"
            self._diag_preserve_console = False
            status = "VPN 문제 해결 — 기본 정보"
        else:
            status = f"VPN 문제 해결 — {self.wizard.step_summary()}"
        self._show_vpn_wizard(status)

    def _resume_vpn_solve(self) -> None:
        """Home '이어서 진행하기' — restore current wizard step without clearing inputs."""
        if not self.wizard.has_active_session():
            self._enter_vpn_solve(force_new=True)
            return
        if self._is_any_job_running():
            self._show_vpn_wizard("작업이 진행 중입니다. 현재 단계로 이동합니다.")
            return
        self._show_vpn_wizard(f"VPN 문제 해결 — {self.wizard.step_summary()}")

    def _confirm_restart_vpn_solve(self) -> None:
        """Home '새로 시작' — explicit reset only after confirmation."""
        if self._is_any_job_running():
            self._notify_job_busy("user_result")
            return
        reply = QMessageBox.question(
            self,
            "새로 시작",
            "지금까지 입력한 정보, 선택한 증상, 점검 및 복구 결과가 모두 지워져요.\n"
            "처음부터 다시 시작할까요?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        self._enter_vpn_solve(force_new=True)

    def _home_finding_check_ids(self) -> tuple[str, ...]:
        """Map items that need attention on the home screen to diagnosis checks."""
        from app.user_symptoms import HOME_FINDING_CHECKS

        checks_by_item = {
            "Edge Client 설치": ("install_presence",),
            "F5 구성 요소 검사": ("component_files",),
            "필수 구성 요소": ("component_files",),
            "F5 서비스 동작": ("f5_services",),
            "OS VPN 서비스": ("os_vpn_services",),
            "VPN 어댑터": ("vpn_adapter",),
            "Windows VPN 연결 장치": ("wan_miniport_hint",),
        }
        findings = list(getattr(self.home, "attention_items", []) or [])
        selected: list[str] = []
        unmapped = False
        for label, _status, _detail in findings:
            mapped = checks_by_item.get(label)
            if not mapped:
                unmapped = True
                continue
            for check_id in mapped:
                if check_id not in selected:
                    selected.append(check_id)
        if unmapped or not selected:
            return HOME_FINDING_CHECKS
        return tuple(check_id for check_id in HOME_FINDING_CHECKS if check_id in selected)

    def _entered_user_info(self):
        from app.user_info import UserCaseInfo, validate_vpn_domain

        page = self.user_info
        unknown_time = page.unknown_time_chk.isChecked()
        entered = UserCaseInfo(
            user_id=page.user_id.text().strip(),
            issue_time=(
                "unknown"
                if unknown_time
                else page._sync_combined_datetime().toString("yyyy-MM-dd HH:mm")
            ),
            vpn_domain=page.vpn_domain.text().strip(),
            extra_note=page.extra_note.text().strip(),
            error_text=page.error_text.toPlainText().strip(),
            network_env=page._selected_network_env(),
            issue_time_unknown=unknown_time,
        )
        ready = (
            bool(entered.user_id)
            and validate_vpn_domain(entered.vpn_domain)[0]
            and entered.is_complete()
        )
        return entered, ready

    def _solve_found_home_issues(self) -> None:
        """Automatically check the items found on the home screen without choosing a symptom."""
        from app.user_symptoms import HOME_FINDINGS_ID

        findings = list(getattr(self.home, "attention_items", []) or [])
        if not findings:
            return

        self.issues.clear_home_findings()

        if self._is_any_job_running():
            self._show_vpn_wizard("작업이 진행 중입니다. 진행 중인 작업을 유지하고 현재 단계로 이동합니다.")
            return

        from app.user_info import mark_session_case_confirmed, save_user_info

        entered, form_ready = self._entered_user_info()
        check_ids = self._home_finding_check_ids()

        if self.wizard.has_active_session() and not self._pending_home_findings:
            self._show_vpn_wizard(
                f"VPN 문제 해결 — {self.wizard.step_summary()} · 진행 중인 문제 해결을 유지합니다."
            )
            return

        if (
            self.wizard.has_active_session()
            and self._pending_home_findings
            and self.wizard.current_step != self.wizard.STEP_INFO
        ):
            self._show_vpn_wizard(
                f"VPN 문제 해결 — {self.wizard.step_summary()} · 진행 중인 문제 해결을 유지합니다."
            )
            return

        self._home_findings_checks = check_ids
        self.wizard.mark_session_active()
        if form_ready:
            save_user_info(entered)
            mark_session_case_confirmed()
            self._pending_home_findings = False
            self._start_user_diagnosis(HOME_FINDINGS_ID)
            return

        self._pending_home_findings = True
        self.wizard.show_step(self.wizard.STEP_INFO)
        self._show_vpn_wizard(
            "VPN 문제 해결 — 기본 정보 · 입력한 뒤 홈 화면에서 발견된 항목을 자동으로 점검합니다."
        )

    def _start_pending_home_findings(self) -> bool:
        if not self._pending_home_findings:
            return False
        if not get_user_info().is_complete():
            return False
        if self._is_any_job_running():
            return True
        from app.user_symptoms import HOME_FINDINGS_ID

        self._pending_home_findings = False
        self._start_user_diagnosis(HOME_FINDINGS_ID)
        return True

    def _refresh_home_solve_cta(self) -> None:
        active = self.wizard.has_active_session()
        summary = self.wizard.step_summary() if active else ""
        self.home.set_solve_session_state(active, summary)

    def _wizard_back_to_info(self) -> None:
        if self._is_any_job_running():
            self._notify_job_busy("user_result")
            return
        self.wizard.show_step(self.wizard.STEP_INFO)

    def _wizard_back_to_symptoms(self) -> None:
        if self._is_any_job_running():
            self._notify_job_busy("user_result")
            return
        self.user_result.hide_post_recovery_outcome()
        self.wizard.go_symptoms()
        self.stack.setCurrentIndex(self._stack_index("issues"))

    def _choose_other_symptom(self) -> None:
        """Go to symptom list without wiping case info or last report."""
        if self._is_any_job_running():
            self._notify_job_busy("user_result")
            return
        self.user_result.hide_post_recovery_outcome()
        self.issues.show_symptom_list(keep_context=True)
        self.wizard.go_symptoms()
        self.stack.setCurrentIndex(self._stack_index("issues"))

    def _edit_diagnosis_inputs(self) -> None:
        """Open pre-check for the current symptom; keep answers; mark prior result stale."""
        if self._is_any_job_running():
            self._notify_job_busy("user_result")
            return
        sid = self._last_symptom_id or self.issues.selected_symptom_id()
        if not sid:
            self._choose_other_symptom()
            return
        opened = self.issues.open_precheck_for(sid, restore_answers=True)
        self.user_result.mark_inputs_dirty()
        self.wizard.go_symptoms()
        self.stack.setCurrentIndex(self._stack_index("issues"))
        if not opened:
            # No pre-check for this symptom — fall back to list with selection kept
            self.issues._on_select(sid)  # noqa: SLF001

    def _back_to_issue_hub(self) -> None:
        self._wizard_back_to_symptoms()

    def _on_user_info_saved(self) -> None:
        self._refresh_user_info_status()

    def _on_user_info_continue(self, _info: object) -> None:
        self._refresh_user_info_status()
        if get_user_info().is_complete():
            if self._start_pending_home_findings():
                return
            self.wizard.go_symptoms()

    def _on_user_info_back(self) -> None:
        if self._is_any_job_running():
            self._notify_job_busy("user_result")
            return
        self._goto("home")

    def _on_outcome_resolved(self) -> None:
        self._recovery_phase = "user_confirmed"
        self._recovery_history.append("사용자 증상 해결 확인")
        if self._last_symptom_id:
            self._completed_symptoms.append(self._last_symptom_id)
        # The completed symptom ends here. Keep the basic information, but send
        # the next visit to symptom selection so a new symptom starts fresh.
        self.issues.show_symptom_list(keep_context=False)
        self.wizard.go_symptoms()
        QMessageBox.information(
            self,
            "안내",
            "문제가 해결되어 다행이에요. 다른 문제가 있으면 ‘이어서 진행하기’에서 증상을 다시 선택할 수 있어요.",
        )
        self._goto("home")

    def _on_outcome_unresolved(self) -> None:
        QMessageBox.information(
            self,
            "기술지원 자료 저장",
            "아직 문제가 있다면 기술지원 자료를 ZIP 파일로 저장한 뒤\n"
            "담당자에게 전달해 주세요.\n\n"
            "파일에는 계정, IP 주소, 사내 주소 같은 정보가 포함될 수 있어요.",
        )
        self._save_last_report()

    def _refresh_user_info_status(self) -> None:
        # Do not keep user ID / VPN address permanently in the status bar.
        if is_process_elevated():
            self.statusBar().showMessage("관리자 권한으로 실행 중")
        else:
            self.statusBar().showMessage(
                "일반 사용자 권한으로 실행 중 (일부 복구 작업에는 관리자 권한이 필요해요)"
            )

    # ----- unified job lock helpers -----
    def _is_recovery_running(self) -> bool:
        return self._thread is not None

    def _is_health_running(self) -> bool:
        return self._health_thread is not None

    def _is_any_job_running(self) -> bool:
        # Include non-None thread references (until cleanup finishes) and pending auto-recheck
        if self._pending_recheck_symptom:
            return True
        if self._recovery_preparing or self._recovery_settling:
            return True
        for t in (self._thread, self._diag_thread, self._pack_thread, self._admin_thread):
            if t is not None:
                return True
        return False

    def _maybe_finish_deferred_close(self) -> None:
        if (
            self._close_after_job
            and not self._is_any_job_running()
            and not self._is_health_running()
            and not self._startup_hold_pending
        ):
            self._close_after_job = False
            QTimer.singleShot(0, self.close)

    def _notify_job_busy(self, caller_page: str) -> None:
        msg = "다른 작업이 진행 중이에요. 현재 작업이 끝난 뒤 다시 시도해 주세요."
        if caller_page == "user_result":
            self.user_result.append_log(f"[안내] {msg}")
        elif caller_page in ("tools", "admin"):
            self.tools.append_log(f"[안내] {msg}")
        elif caller_page == "issue":
            self.issue_detail.append_log(f"[안내] {msg}")
        self.statusBar().showMessage(msg)

    def _verify_high_risk_guard(
        self,
        action_ids: list[str],
        title: str,
        *,
        already_confirmed: bool = False,
    ) -> bool:
        """Unified admin-elevation + impact check applied across Tools, Issue recovery, and all paths."""
        risky = [aid for aid in action_ids if aid in HIGH_RISK_ACTIONS]
        if not risky:
            return True
        if not is_process_elevated():
            QMessageBox.warning(
                self,
                "관리자 권한 필요",
                f"‘{title}’ 작업을 진행하려면 Windows 관리자 권한이 필요해요.\n"
                "프로그램을 마우스 오른쪽 버튼으로 눌러 ‘관리자 권한으로 실행’을 선택한 뒤 다시 시도해 주세요.",
            )
            return False
        if not already_confirmed:
            notes = [IMPACT_NOTES[aid] for aid in risky if aid in IMPACT_NOTES]
            body = f"{title}\n\n" + (
                "작업 영향도\n" + "\n\n".join(notes) if notes else "시스템 설정에 영향을 줄 수 있는 작업입니다."
            ) + "\n\n계속할까요?"
            reply = QMessageBox.warning(
                self,
                "고위험 작업 확인",
                body,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return False
        return True

    def _clear_previous_check_status(self, _symptom_id: str = "") -> None:
        """A newly selected symptom must not keep the previous check result in the status bar."""
        self.statusBar().clearMessage()

    # ----- symptom diagnosis (이슈별 조치) -----
    def _start_user_diagnosis(
        self,
        symptom_id: str,
        *,
        preserve_console: bool = False,
        from_pending_recheck: bool = False,
    ) -> None:
        if not self._ensure_user_info():
            if from_pending_recheck:
                self._pending_recheck_symptom = ""
                self._set_busy(False)
                if self.user_result._progress_active:
                    self.user_result.set_recovery_progress("unknown", finished=True)
            return
        if from_pending_recheck:
            self._pending_recheck_symptom = ""
        if self._is_any_job_running():
            self._notify_job_busy("user_result")
            return
        from app.user_symptoms import HOME_FINDINGS_ID

        home_findings = symptom_id == HOME_FINDINGS_ID
        if not home_findings:
            self._pending_home_findings = False
            self._home_findings_checks = ()
        self._prepare_diagnosis_session(symptom_id, from_pending_recheck=from_pending_recheck)
        self._diag_preserve_console = preserve_console
        self._set_busy(True)
        sym = get_symptom(symptom_id)
        title = sym.title if sym else symptom_id
        try:
            set_selected_symptom_title(title)
        except Exception:  # noqa: BLE001
            pass
        if from_pending_recheck and self.user_result._progress_active:
            self.wizard.go_resolution()
            self.user_result.set_recovery_progress("recheck", step="복구 후 다시 점검", cancelable=True)
            self.statusBar().showMessage("복구 후 다시 점검 중")
        else:
            self.wizard.go_diagnosis()
            if not from_pending_recheck:
                self.user_result.clear_recovery_progress()
        self.stack.setCurrentIndex(self._stack_index("issues"))
        self.nav_list.blockSignals(True)
        self.nav_list.setCurrentRow(next(i for i, (_, k) in enumerate(NAV_ITEMS) if k == "issues"))
        self.nav_list.blockSignals(False)
        from app.diagnose import CHECK_PROGRESS_LABELS

        run_check_ids = tuple(sym.check_ids) if sym else ()
        if home_findings and self._home_findings_checks:
            run_check_ids = tuple(self._home_findings_checks)
        labels = [CHECK_PROGRESS_LABELS.get(cid, "점검 항목") for cid in run_check_ids]
        self.user_progress.reset_for_run(title, indeterminate=False, check_labels=labels)
        self.user_progress.set_status(
            "복구 작업 후 다시 점검하고 있어요…" if preserve_console else "점검을 준비하고 있어요…"
        )

        self._diag_thread = QThread(self)
        self._diag_worker = _DiagnoseWorker()
        if home_findings and self._home_findings_checks:
            self._diag_worker.check_ids_override = tuple(self._home_findings_checks)
        self._diag_worker.moveToThread(self._diag_thread)
        self._diag_thread.started.connect(partial(self._diag_worker.run, symptom_id))
        self._diag_worker.log.connect(self.user_progress.set_status)
        if from_pending_recheck:
            self._diag_worker.log.connect(self.user_result.append_progress_log)
        self._diag_worker.progress.connect(self.user_progress.set_progress)
        self._diag_worker.finished.connect(self._on_user_diagnosis_done)
        self._diag_worker.finished.connect(self._diag_thread.quit)
        self._diag_thread.finished.connect(self._cleanup_diag_thread)
        self._diag_thread.start()

    def _prepare_diagnosis_session(self, symptom_id: str, *, from_pending_recheck: bool) -> None:
        """Start a diagnosis without treating reboot wait as finished.

        Manual re-diagnosis and a different symptom do not clear reboot_hold.
        Only a later Windows boot time does that, and only through load_reboot_hold.
        """
        if symptom_id != self._last_symptom_id:
            from app.edge_install import set_pending_installer

            set_pending_installer(None)
        if symptom_id != self._last_symptom_id and not from_pending_recheck:
            if self._recovery_history:
                label = self._last_symptom_id or "이전 증상"
                self._archived_recovery_history.append(f"[이전 증상: {label}]")
                self._archived_recovery_history.extend(self._recovery_history)
            self._exhausted_actions = set()
            self._normalized_actions = set()
            self._report_before_recovery = None
            self._recovery_history = []
        self._post_check_completed = False
        self._last_symptom_id = symptom_id

    def _start_loaded_reboot_hold(self) -> None:
        """Read the saved reboot limit without blocking window startup."""
        import threading

        from app.ui_timing import timed

        from app.reboot_hold import hold_files

        try:
            startup_paths = hold_files()
        except Exception as exc:  # noqa: BLE001
            self._on_startup_hold_loaded(exc)
            return

        def load():
            from app.reboot_hold import load_reboot_hold

            try:
                with timed("_apply_loaded_reboot_hold"):
                    self._startup_hold_result = load_reboot_hold(paths=startup_paths)
            except Exception as exc:  # noqa: BLE001
                self._startup_hold_result = exc

        try:
            self._startup_hold_worker_thread = threading.Thread(
                target=load, name="startup-reboot-hold", daemon=True
            )
            self._startup_hold_worker_thread.start()
            self._startup_hold_timer.start()
        except Exception as exc:  # noqa: BLE001
            self._on_startup_hold_loaded(exc)

    def _poll_startup_hold(self) -> None:
        thread = self._startup_hold_worker_thread
        if thread is not None and thread.is_alive():
            return
        self._startup_hold_timer.stop()
        result = self._startup_hold_result
        if result is ...:
            result = RuntimeError("재부팅 제한 확인 결과가 없습니다.")
        self._startup_hold_worker_thread = None
        self._on_startup_hold_loaded(result)

    def _on_startup_hold_loaded(self, result: object) -> None:
        self._startup_hold_pending = False
        self._startup_hold_worker = None
        self._startup_hold_thread = None
        self._apply_loaded_reboot_hold(result)
        if self._close_after_job:
            self._maybe_finish_deferred_close()

    def _apply_loaded_reboot_hold(self, loaded: object = ...) -> None:
        from app.reboot_hold import load_reboot_hold

        try:
            state = load_reboot_hold() if loaded is ... else loaded
            if isinstance(state, Exception):
                raise state
        except Exception as exc:  # noqa: BLE001
            self._reboot_hold = set()
            self._reboot_storage_unverified = True
            self._reboot_hold_notice = (
                "재부팅 제한 저장소를 확인하지 못했습니다. "
                f"시스템 변경 복구는 실행하지 않습니다. ({exc})"
            )
            self._recovery_phase = "reboot_pending"
            return
        self._reboot_hold = set(state.actions)
        self._reboot_storage_unverified = not state.storage_ok
        self._reboot_hold_notice = state.notice
        self._recovery_phase = (
            "reboot_pending"
            if state.actions or not state.storage_ok or state.pending_action
            else "idle"
        )

    def _reboot_limits_active(self) -> bool:
        return (
            self._reboot_storage_unverified
            or self._recovery_phase == "reboot_pending"
            or bool(self._reboot_hold)
        )

    def _recovery_scope(self):
        if not self._reboot_limits_active():
            return None
        from app.reboot_hold import INDEPENDENT_RECOVERY_ACTIONS

        return INDEPENDENT_RECOVERY_ACTIONS

    def _record_hold_notice(self, text: str) -> None:
        text = " ".join((text or "").split())
        if not text:
            return
        if self._reboot_hold_notice:
            if text not in self._reboot_hold_notice:
                self._reboot_hold_notice = f"{self._reboot_hold_notice} {text}"
        else:
            self._reboot_hold_notice = text

    def _refresh_hold_from_disk(self) -> None:
        """Apply the shared file before a change so another process or account is included."""
        from app.reboot_hold import load_reboot_hold
        from app.ui_timing import timed

        with timed("_refresh_hold_from_disk"):
            self._refresh_hold_from_disk_impl(load_reboot_hold)

    def _refresh_hold_from_disk_impl(self, load_reboot_hold) -> None:
        try:
            state = load_reboot_hold()
        except Exception as exc:  # noqa: BLE001
            self._reboot_storage_unverified = True
            self._record_hold_notice(
                "재부팅 제한 저장소를 확인하지 못했습니다. "
                f"시스템 변경 복구는 실행하지 않습니다. ({exc})"
            )
            self._recovery_phase = "reboot_pending"
            return
        if not state.storage_ok:
            self._reboot_hold |= set(state.actions)
            self._reboot_storage_unverified = True
            self._record_hold_notice(state.notice)
            self._recovery_phase = "reboot_pending"
            return
        if state.cleared_by_boot:
            self._reboot_hold = set(state.actions)
            self._reboot_pending_action = ""
            self._reboot_pending_added = set()
            if self._recovery_phase == "reboot_pending":
                self._recovery_phase = "idle"
            return
        if state.actions or state.pending_action:
            self._reboot_hold |= set(state.actions)
            if state.notice:
                self._record_hold_notice(state.notice)
            if self._recovery_phase == "idle":
                self._recovery_phase = "reboot_pending"

    def _persist_reboot_hold(self, *, drop_ids: set[str] | None = None) -> bool:
        from app.reboot_hold import commit_reboot_hold, reuse_boot_time_query

        with reuse_boot_time_query():
            return self._persist_reboot_hold_impl(drop_ids, commit_reboot_hold)

    def _persist_reboot_hold_impl(self, drop_ids, commit_reboot_hold) -> bool:
        try:
            state, result = commit_reboot_hold(
                set(self._reboot_hold),
                drop_ids=set(drop_ids or ()),
                keep_local_on_clear=False,
            )
        except Exception as exc:  # noqa: BLE001
            self._record_hold_notice(f"재부팅 제한을 저장하지 못했습니다. 제한을 유지합니다. ({exc})")
            return False
        if not result.ok:
            self._reboot_hold |= set(state.actions)
            if not state.storage_ok:
                self._reboot_storage_unverified = True
                self._recovery_phase = "reboot_pending"
            self._record_hold_notice(result.error or "재부팅 제한을 저장하지 못했습니다. 제한을 유지합니다.")
            return False
        self._reboot_hold = set(state.actions)
        if state.cleared_by_boot and not state.actions and self._recovery_phase == "reboot_pending":
            self._recovery_phase = "idle"
        if result.warning:
            self._record_hold_notice(result.warning)
        return True

    def _arm_reboot_guard(self, spec_ids: list[str]) -> bool:
        """Persist the in-progress limit before a reboot-risk change starts."""
        from app.judgment import reboot_blocked_actions
        from app.reboot_hold import commit_reboot_hold, reuse_boot_time_query
        from app.ui_timing import timed

        with timed("_arm_reboot_guard"), reuse_boot_time_query():
            return self._arm_reboot_guard_impl(spec_ids, reboot_blocked_actions, commit_reboot_hold)

    def _arm_reboot_guard_impl(self, spec_ids, reboot_blocked_actions, commit_reboot_hold) -> bool:
        if not spec_ids:
            return True
        self._refresh_hold_from_disk()
        if self._reboot_storage_unverified:
            self._record_hold_notice("재부팅 제한 저장소를 확인하지 못해 시스템 변경을 시작하지 않습니다.")
            return False
        added: set[str] = set()
        for spec_id in spec_ids:
            added |= reboot_blocked_actions(spec_id)
        proposed = set(self._reboot_hold) | added
        new_items = proposed - set(self._reboot_hold)
        try:
            state, result = commit_reboot_hold(
                proposed,
                pending_action=spec_ids[0],
                pending_added=new_items,
                keep_local_on_clear=True,
            )
        except Exception as exc:  # noqa: BLE001
            self._record_hold_notice(f"재부팅 제한을 저장하지 못했습니다. 시스템 변경을 시작하지 않습니다. ({exc})")
            return False
        if not result.ok:
            self._reboot_hold |= set(state.actions)
            self._record_hold_notice(
                result.error or "재부팅 제한을 저장하지 못했습니다. 시스템 변경을 시작하지 않습니다."
            )
            return False
        if result.warning:
            self._record_hold_notice(result.warning)
        self._reboot_hold = set(state.actions) - set(new_items)
        self._reboot_pending_action = spec_ids[0]
        self._reboot_pending_added = set(new_items)
        return True

    def _settle_reboot_guard(self, outcome: str, spec: object) -> None:
        """Update the saved guard from a normal completion. A crash leaves it in place."""
        from app.judgment import reboot_blocked_actions
        from app.reboot_hold import reuse_boot_time_query
        from app.ui_timing import timed

        with timed("_settle_reboot_guard"), reuse_boot_time_query():
            self._settle_reboot_guard_impl(outcome, spec, reboot_blocked_actions)

    def _settle_reboot_guard_impl(self, outcome: str, spec: object, reboot_blocked_actions) -> None:
        pending_action = self._reboot_pending_action
        pending_added = set(self._reboot_pending_added)
        reboot = outcome in ("reboot_needed", "partial_reboot", "reboot_required")
        if reboot:
            if spec is not None:
                self._reboot_hold |= reboot_blocked_actions(getattr(spec, "id", "") or "")
            if pending_action:
                self._reboot_hold |= reboot_blocked_actions(pending_action)
            self._reboot_pending_action = ""
            self._reboot_pending_added = set()
            if self._reboot_hold:
                self._recovery_phase = "reboot_pending"
                self._diagnosis_current = False
                self._post_check_completed = False
            self._persist_reboot_hold()
            return
        if not pending_action and not pending_added:
            return
        self._reboot_pending_action = ""
        self._reboot_pending_added = set()
        if self._persist_reboot_hold(drop_ids=pending_added):
            return
        self._reboot_hold |= pending_added
        if pending_action:
            self._reboot_hold.add(pending_action)
        self._recovery_phase = "reboot_pending"
        self._diagnosis_current = False
        self._record_hold_notice(
            "복구 진행 상태를 갱신하지 못해 재부팅 전까지 해당 작업을 다시 실행하지 않습니다."
        )

    def _advice_enabled_now(self) -> bool:
        if self._diagnosis_current:
            return True
        return self._recovery_phase == "reboot_pending"

    def _reevaluate_recurring_faults(self, report: object) -> None:
        """Allow a recovery again only after its fault was seen normal and later returns.

        Selecting the same symptom, changing screens, rechecking, or confirming
        that the problem was solved does not clear the repeat limit by itself.
        Reboot restrictions are stored separately and are not changed here.
        """
        if getattr(report, "cancelled", False):
            return
        from app.judgment import _ACTION_CHECKS

        by_id = {item.id: item for item in getattr(report, "results", ()) or ()}
        for action_id in list(self._exhausted_actions):
            if action_id == "collect_logs":
                continue
            check_ids = _ACTION_CHECKS.get(action_id, ())
            related = [by_id[cid] for cid in check_ids if cid in by_id]
            if not related:
                continue
            abnormal = any(item.status in ("pc_issue", "suspect") for item in related)
            normal = all(item.status == "ok" for item in related)
            if action_id in self._normalized_actions and abnormal:
                self._exhausted_actions.discard(action_id)
                self._normalized_actions.discard(action_id)
                self._recovery_history.append(
                    f"정상화 후 다시 확인된 문제: {action_id} 복구 권고를 다시 판단합니다"
                )
            elif normal:
                self._normalized_actions.add(action_id)

    def _sync_report_advice(self) -> None:
        """Make the saved judgment match what execution will allow."""
        report = self._last_report
        if report is None:
            return
        from app.judgment import judge

        blocked = set(self._exhausted_actions) | set(self._reboot_hold)
        case = judge(report, blocked_actions=blocked)
        if not self._advice_enabled_now():
            case.advice = []
        else:
            scope = self._recovery_scope()
            if scope is not None:
                case.advice = [item for item in case.advice if item.action_id in scope]
        report.judgment = case

    def _cancel_diagnosis(self) -> None:
        if self._diag_worker:
            self._diag_worker.request_cancel()

    def _on_user_diagnosis_done(self, report: object) -> None:
        preserve = self._diag_preserve_console
        self._diag_preserve_console = False
        reboot = self._pending_reboot_outcome
        self._pending_reboot_outcome = False
        if report is None:
            self._back_to_issue_hub()
            return
        try:
            from app.diag_log import append_diag_event

            if getattr(report, "cancelled", False):
                self.user_progress.mark_remaining_cancelled()
            completed_post_check = preserve and not getattr(report, "cancelled", False)
            if completed_post_check:
                self._recovery_phase = "post_check_done"
                self._diagnosis_current = True
                self._post_check_completed = True
            elif preserve and getattr(report, "cancelled", False):
                self._recovery_phase = "post_check_cancelled"
                self._diagnosis_current = False
                self._post_check_completed = False
            elif getattr(report, "cancelled", False):
                self._diagnosis_current = False
                self._post_check_completed = False
            else:
                self._diagnosis_current = True
                self._post_check_completed = False
            self._last_report = report
            if completed_post_check and self.user_result._progress_active:
                recovery_outcome_now = self._latest_recovery_result()[1]
                final_state = {
                    "ok": "done",
                    "partial": "partial",
                    "failed": "failed",
                    "mandatory_failed": "failed",
                    "recheck_failed": "failed",
                    "cancelled": "cancelled",
                    "reboot_needed": "reboot",
                    "reboot_required": "reboot",
                    "partial_reboot": "reboot",
                }.get(recovery_outcome_now, "done")
                self.user_result.set_recovery_progress(final_state, finished=True)
            elif preserve and getattr(report, "cancelled", False) and self.user_result._progress_active:
                self.user_result.set_recovery_progress("cancelled", finished=True)
            self._reevaluate_recurring_faults(report)
            self._sync_report_advice()
            recovery_action, recovery_outcome = self._latest_recovery_result()
            self.user_result.show_report(  # type: ignore[arg-type]
                report,
                preserve_console=completed_post_check,
                show_outcome=completed_post_check,
                reboot_needed=reboot,
                before_report=self._report_before_recovery if completed_post_check else None,
                blocked_actions=set(self._exhausted_actions) | set(self._reboot_hold),
                post_check_completed=completed_post_check,
                advice_enabled=self._advice_enabled_now(),
                recovery_scope=self._recovery_scope(),
                recovery_action=recovery_action if completed_post_check else "",
                recovery_outcome=recovery_outcome if completed_post_check else "",
            )
            self.wizard.go_resolution()
            self.stack.setCurrentIndex(self._stack_index("issues"))
            self.statusBar().showMessage(report.headline())  # type: ignore[union-attr]
            append_diag_event(
                f"ui_show_report_ok symptom={getattr(report, 'symptom_id', '')} "
                f"preserve={completed_post_check}"
            )
        except Exception as exc:  # noqa: BLE001
            # Never leave the user stuck on the progress page after diagnosis finished.
            try:
                from app.diag_log import append_diag_event

                append_diag_event(f"ui_show_report_error err={exc!r}")
            except Exception:  # noqa: BLE001
                pass
            self._last_report = report
            try:
                self.user_result.show_report(  # type: ignore[arg-type]
                    report,
                    preserve_console=False,
                    show_outcome=False,
                    blocked_actions=set(self._exhausted_actions) | set(self._reboot_hold),
                    advice_enabled=False,
                )
            except Exception as exc2:  # noqa: BLE001
                try:
                    from app.diag_log import append_diag_event

                    append_diag_event(f"ui_show_report_fallback_failed err={exc2!r}")
                except Exception:  # noqa: BLE001
                    pass
                self.user_result.reset_for_new_session()
                self.user_result.append_log(
                    f"[오류] 결과 화면을 구성하지 못했습니다. ({exc})"
                )
            self.wizard.go_resolution()
            self.stack.setCurrentIndex(self._stack_index("issues"))
            self.statusBar().showMessage("점검은 끝났지만 결과 화면을 표시하지 못했어요. 위쪽의 다시 점검을 이용해 주세요.")

    def _cleanup_diag_thread(self) -> None:
        if self._diag_worker:
            self._diag_worker.deleteLater()
            self._diag_worker = None
        if self._diag_thread:
            self._diag_thread.deleteLater()
            self._diag_thread = None
        if not self._is_any_job_running():
            self._set_busy(False)
        self._maybe_finish_deferred_close()

    def _recheck_last(self) -> None:
        if self._last_symptom_id:
            self._start_user_diagnosis(self._last_symptom_id, preserve_console=False)

    def _goto_connect_problem_check(self) -> None:
        """Navigate to the VPN connection-failure symptom from a VPN-premised gate."""
        if self._is_any_job_running():
            self._notify_job_busy("user_result")
            return
        self.user_result.hide_post_recovery_outcome()
        opened = self.issues.open_precheck_for("browser_vpn", restore_answers=False)
        self.wizard.go_symptoms()
        self.stack.setCurrentIndex(self._stack_index("issues"))
        if not opened:
            self._start_user_diagnosis("browser_vpn", preserve_console=False)

    def _start_user_vpn_monitor(self) -> None:
        """Offer timed VPN connection monitoring as an extra check for intermittent drops."""
        if self._is_any_job_running():
            self._notify_job_busy("user_result")
            return
        from PyQt6.QtWidgets import QInputDialog

        minutes, ok = QInputDialog.getInt(
            self,
            "VPN 연결 상태 추가 점검",
            "점검할 시간(분)을 선택해 주세요. 점검하는 동안 VPN을 사용해 주세요.",
            3,
            1,
            30,
            1,
        )
        if not ok:
            return
        from app.vpn_monitor import set_monitor_options

        set_monitor_options(seconds=max(60, minutes * 60), interval=8)
        # Reuse tools worker path with a single monitor step
        from app.workflows import Step

        self._goto("tools")
        self._run_from_tools([Step("monitor_vpn_connection", "VPN 연결 모니터링", "연결 상태를 기록합니다")])

    def _recovery_note_lines(self) -> list[str]:
        from app.reboot_hold import PHASE_LABELS

        notes = list(self._archived_recovery_history) + list(self._recovery_history)
        if self._completed_symptoms:
            notes.append("사용자가 해결을 확인한 증상: " + ", ".join(self._completed_symptoms))
        notes.append(f"복구 상태: {PHASE_LABELS.get(self._recovery_phase, self._recovery_phase)}")
        if self._exhausted_actions:
            notes.append("실행한 복구: " + ", ".join(sorted(self._exhausted_actions)))
        if self._reboot_hold:
            notes.append("재부팅 전까지 제한된 후속 복구: " + ", ".join(sorted(self._reboot_hold)))
        if self._reboot_hold_notice and self._reboot_hold_notice not in notes:
            notes.append(self._reboot_hold_notice)
        if self._reboot_limits_active():
            limit_line = "재부팅 전에는 DNS 캐시 초기화와 자료 수집 외의 복구를 실행하지 않습니다."
            if limit_line not in notes:
                notes.append(limit_line)
        compared = (
            self._post_check_completed
            and self._report_before_recovery is not None
            and self._last_report is not None
            and self._last_report is not self._report_before_recovery
            and not getattr(self._last_report, "cancelled", False)
        )
        if compared:
            from app.judgment import compare_reports

            for row in compare_reports(self._report_before_recovery, self._last_report):
                notes.append(
                    f"비교 {row['label']}: {row['before']} -> {row['after']} ({row['change']})"
                )
        else:
            notes.append("사후 재진단을 완료하지 않아 복구 전후 비교를 만들지 않았습니다.")
        if not self._diagnosis_current:
            notes.append("이 검사 결과는 복구 전 또는 중지된 진단이며 현재 시스템 상태가 아닙니다.")
        return notes

    def _save_last_report(self) -> None:
        if not self._last_report:
            return
        self._sync_report_advice()
        self._last_report.recovery_notes = self._recovery_note_lines()
        if self._is_any_job_running():
            self._notify_job_busy("user_result")
            return
        from app.dialogs import BODY_STYLE, caution_panel, plain_label, popup_header

        dialog = QDialog(self)
        dialog.setWindowTitle("기술지원 자료 저장")
        dialog.setFixedWidth(520)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(12)
        layout.addLayout(
            popup_header(
                dialog,
                "기술지원 자료 저장",
                "점검 결과와 PC 환경 정보, 문제 발생 시각 전후의 관련 기록을 ZIP 파일로 저장해요. "
                "저장에는 몇 분이 걸릴 수 있어요.",
            )
        )
        layout.addWidget(
            caution_panel(
                "저장 전 확인",
                "기본 자료에도 로그인 ID, VPN 주소, Windows 사용자 이름, PC 이름, IP 주소와 네트워크 설정이 포함돼요.\n"
                "입력한 비밀번호와 인증번호는 가리지만 일부가 남을 수 있으니 기타 전달 사항과 오류 메시지에 적지 마세요.",
            )
        )
        layout.addWidget(
            plain_label("아래 원본 자료는 선택할 때만 추가해요. 사내 주소와 세션 정보가 더 포함될 수 있어요.", BODY_STYLE)
        )
        evtx_box = QCheckBox("원본 Windows 이벤트(EVTX) 포함")
        report_box = QCheckBox("제조사 원본 보고서 포함")
        evtx_box.setChecked(False)
        report_box.setChecked(False)
        layout.addWidget(evtx_box)
        layout.addWidget(report_box)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Yes | QDialogButtonBox.StandardButton.No
        )
        buttons.button(QDialogButtonBox.StandardButton.Yes).setText("저장")
        buttons.button(QDialogButtonBox.StandardButton.No).setText("취소")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        include_event_logs = evtx_box.isChecked()
        include_f5_report = report_box.isChecked()
        if self._is_any_job_running():
            self._notify_job_busy("user_result")
            return

        self._set_busy(True)
        self.wizard.go_resolution()
        self.stack.setCurrentIndex(self._stack_index("issues"))
        self.user_progress.reset_for_run("기술지원 자료 저장", indeterminate=True)
        self.user_progress.set_status("기술지원 자료를 모으고 있어요…")
        self.user_result.begin_recovery_progress(
            "support_pack",
            "기술지원 자료 저장",
            state="collecting",
            cancelable=True,
        )
        self._pack_thread = QThread(self)
        self._pack_worker = _SupportPackWorker()
        self._pack_worker.include_event_logs = include_event_logs
        self._pack_worker.include_f5_report = include_f5_report
        self._pack_worker.moveToThread(self._pack_thread)
        self._pack_thread.started.connect(partial(self._pack_worker.run, self._last_report))
        self._pack_worker.log.connect(self.user_progress.set_status)
        self._pack_worker.log.connect(self._on_support_progress_log)
        self._pack_worker.finished.connect(self._on_support_pack_done)
        self._pack_worker.finished.connect(self._pack_thread.quit)
        self._pack_thread.finished.connect(self._cleanup_pack_thread)
        self._pack_thread.start()

    def _cancel_user_recovery_progress(self) -> None:
        if self._pack_worker:
            self._cancel_user_progress()
            return
        if self._diag_worker and self.user_result._progress_state == "recheck":
            self._cancel_user_progress()
            return
        if self._worker and self._active_log_target == "user_result":
            self._cancel()

    def _on_support_progress_log(self, text: str) -> None:
        self.user_result.append_progress_log(text)
        if text:
            from app.user_info import redact_sensitive_text

            self.user_result.progress_step.setText(f"현재 단계: {redact_sensitive_text(text)[:120]}")

    def _cancel_user_progress(self) -> None:
        if self._pack_worker:
            self._pack_worker.request_cancel()
            self.user_progress.set_status("중지를 요청했어요. 진행 중인 수집 단계가 끝나면 작업을 멈춰요…")
        if self._diag_worker:
            self._diag_worker.request_cancel()
            self.user_progress.set_status("중지를 요청했어요. 진행 중인 점검이 끝나면 남은 점검을 멈춰요…")

    def _on_support_pack_done(self, state: str, path: str) -> None:
        from app.dialogs import wrap_path
        from app.pages.user_result import FOLDER_NOTICE, PARTIAL_PACK_NOTICE

        location = wrap_path(path)
        self.wizard.go_resolution()
        self.stack.setCurrentIndex(self._stack_index("issues"))
        self.user_result.show_saved_location(path)
        self.user_result.set_recovery_progress(state, finished=True)
        show = QMessageBox.information
        if state == "done":
            title = "기술지원 자료 저장 완료"
            msg = (
                "기술지원 자료를 ZIP 파일로 저장했어요.\n\n"
                f"저장 위치: {location}\n\n"
                "이 ZIP 파일을 담당자에게 전달해 주세요."
            )
        elif state == "partial":
            title = "기술지원 자료 일부 저장"
            msg = (
                "ZIP 파일은 저장했지만 일부 자료는 모으지 못했을 수 있어요.\n\n"
                f"저장 위치: {location}\n\n"
                f"{PARTIAL_PACK_NOTICE}"
            )
        elif state == "unconfirmed":
            title = "기술지원 자료 저장 확인 필요"
            msg = (
                "ZIP 파일을 완성하지 못했어요.\n"
                "모은 자료는 아래 위치에 남아 있어요.\n\n"
                f"저장 위치: {location}\n\n"
                f"{FOLDER_NOTICE}"
            )
        elif state == "cancelled":
            title = "기술지원 자료 수집 중지"
            msg = "기술지원 자료 수집이 중지되었어요."
        else:
            title = "저장 실패"
            msg = "기술지원 자료를 저장하지 못했어요. 잠시 후 다시 저장해 주세요. 계속 저장되지 않으면 담당자에게 알려 주세요."
            show = QMessageBox.warning
        show(self, title, msg)
        self.statusBar().showMessage(f"저장 위치: {path}" if path else title)
        self.user_result.append_log(f"[저장] {title}: {path}" if path else f"[저장] {title}")

    def _cleanup_pack_thread(self) -> None:
        if self._pack_worker:
            self._pack_worker.deleteLater()
            self._pack_worker = None
        if self._pack_thread:
            self._pack_thread.deleteLater()
            self._pack_thread = None
        if not self._is_any_job_running():
            self._set_busy(False)
        self._maybe_finish_deferred_close()

    def _apply_user_fix(self, action_id: str) -> None:
        if not self._ensure_user_info():
            return
        if self._is_any_job_running():
            self._notify_job_busy("user_result")
            return

        from app.user_symptoms import RECOVERY_ACTIONS

        spec = RECOVERY_ACTIONS.get(action_id)
        if spec is None:
            QMessageBox.information(
                self, "안내", "이 항목은 담당자 확인이 필요해요. 기술지원 자료를 저장해 담당자에게 전달해 주세요."
            )
            return
        if action_id in self._exhausted_actions:
            QMessageBox.information(
                self,
                spec.title,
                "이 작업은 이미 진행했지만 문제가 아직 남아 있어요.\n"
                "같은 작업을 다시 진행하지 않고, 기술지원 자료를 저장해 담당자에게 전달해 주세요.",
            )
            return
        from app.judgment import execution_allowed
        from app.reboot_hold import execution_block_reason

        blocked_reason = execution_block_reason(
            diagnosis_current=self._diagnosis_current,
            phase=self._recovery_phase,
            action_id=action_id,
            reboot_hold=self._reboot_hold,
            reboot_wait=self._reboot_limits_active(),
            storage_unverified=self._reboot_storage_unverified,
            storage_error=self._reboot_hold_notice,
        )
        if blocked_reason:
            QMessageBox.information(self, spec.title, blocked_reason)
            return
        allowed, why_not = execution_allowed(
            self._last_report,
            action_id,
            blocked=self._exhausted_actions,
            reboot_hold=self._reboot_hold,
            stale=self.user_result.result_stale,
        )
        if not allowed:
            QMessageBox.information(self, spec.title, why_not)
            return
        self._report_before_recovery = self._last_report

        # 0. Real OS administrator elevation check for high-risk actions (unified across all paths)
        if not self._verify_high_risk_guard(list(spec.steps), spec.title, already_confirmed=True):
            self.user_result.append_log(f"[차단] 관리자 권한 없음 — '{spec.title}' 실행 불가")
            return

        # 1. Installer file selection on GUI thread (no heavy work on GUI thread)
        if spec.needs_installer:
            from app.edge_install import set_pending_installer, verify_installer_file
            from app.pages.installer_dialog import prompt_select_installer
            from app.reinstall_debug import dbg

            dbg("issue_recovery_pick_installer", spec.id)
            path = prompt_select_installer(self)
            if path is None:
                dbg("issue_recovery_aborted", "select_cancel")
                return
            verified = verify_installer_file(path, include_signature_info=False)
            if not verified.ok:
                dbg("issue_recovery_aborted", verified.reason or "inaccessible")
                QMessageBox.warning(
                    self,
                    spec.title,
                    verified.reason or "선택한 설치 파일을 열 수 없어요. 다른 파일을 선택해 주세요.",
                )
                return
            set_pending_installer(path)

        # 2. User confirmation on GUI thread for impactful actions
        if spec.asks_before_run:
            from app.pages.recovery_dialog import confirm_recovery
            from app.user_symptoms import recovery_caution, vpn_connection_state

            caution = recovery_caution(spec, vpn_connection_state(self._last_report))
            if not confirm_recovery(self, spec, caution):
                if spec.needs_installer:
                    from app.edge_install import set_pending_installer

                    set_pending_installer(None)
                return

        # Re-check lock after modal dialogs before mutating active execution context
        if self._is_any_job_running():
            self._notify_job_busy("user_result")
            return
        blocked_reason = execution_block_reason(
            diagnosis_current=self._diagnosis_current,
            phase=self._recovery_phase,
            action_id=action_id,
            reboot_hold=self._reboot_hold,
            reboot_wait=self._reboot_limits_active(),
            storage_unverified=self._reboot_storage_unverified,
            storage_error=self._reboot_hold_notice,
        )
        if blocked_reason:
            QMessageBox.information(self, spec.title, blocked_reason)
            return
        allowed, why_not = execution_allowed(
            self._last_report,
            action_id,
            blocked=self._exhausted_actions,
            reboot_hold=self._reboot_hold,
            stale=self.user_result.result_stale,
        )
        if not allowed:
            QMessageBox.information(self, spec.title, why_not)
            return

        steps = [
            Step(
                action_id=aid,
                title=f"{spec.title}" if len(spec.steps) == 1 else f"{spec.title} ({aid})",
            )
            for aid in spec.steps
        ]
        self._active_log_target = "user_result"
        self._active_user_recovery = spec
        from app.actions import set_recovery_service_targets

        targets: dict[str, list[str]] = {}
        report = self._last_report
        if report is not None:
            for item in getattr(report, "results", []) or []:
                names = [part for part in str(item.facts.get("abnormal_services") or "").split(",") if part]
                if item.id == "f5_services":
                    targets["restart_f5_services"] = names
                elif item.id == "os_vpn_services":
                    targets["restart_vpn_services"] = names
        set_recovery_service_targets(targets)
        self._recovery_mutated = False
        self.user_result.append_log(f"===== [{spec.title}] 실행 시작 =====")
        from app.worker import NON_CANCELABLE_ACTIONS

        cancelable = not any(step in NON_CANCELABLE_ACTIONS for step in spec.steps)
        self.user_result.begin_recovery_progress(
            spec.id,
            spec.title,
            state="precheck",
            cancelable=True if spec.needs_installer else cancelable,
        )
        self._progress_action_id = spec.id
        self.statusBar().showMessage(f"{spec.title}: 사전 확인 중")
        if not self._start_worker(steps):
            self._active_user_recovery = None
            self.user_result.set_recovery_progress("not_started", finished=True)
            return

    # ----- health -----
    def _start_health_check(self) -> None:
        # Never probe system health while a recovery worker is mutating devices/services/files
        if self._is_recovery_running():
            return
        if self._health_thread and self._health_thread.isRunning():
            return
        self._health_probe_gen = self._health_generation
        self.home.set_health_pending()
        if not (self._is_any_job_running() or self.user_result._progress_active):
            self.statusBar().showMessage("설치 상태: 확인 중…")
        self._health_thread = QThread(self)
        self._health_probe = _HealthProbe()
        self._health_probe.moveToThread(self._health_thread)
        self._health_thread.started.connect(self._health_probe.run)
        self._health_probe.finished.connect(self._on_health_done)
        self._health_probe.finished.connect(self._health_thread.quit)
        self._health_thread.finished.connect(self._cleanup_health_thread)
        self._health_thread.start()

    def _on_health_done(self, status: str, summary: str, reasons: list, items: list) -> None:
        # Discard stale health probe results if recovery started while probe was running
        if self._is_recovery_running() or self._health_probe_gen != self._health_generation:
            return
        self.home.set_health(status, summary, reasons, items)
        if self._is_any_job_running() or self.user_result._progress_active:
            return
        message = f"설치 상태: {self.home.overall_status_text()}"
        if self._reboot_hold_notice:
            message = f"{message} | 재부팅이 필요한 작업이 있어요. PC를 다시 시작한 뒤 다시 확인해 주세요."
        self.statusBar().showMessage(message[:300])

    def _cleanup_health_thread(self) -> None:
        if self._health_probe:
            self._health_probe.deleteLater()
            self._health_probe = None
        if self._health_thread:
            self._health_thread.deleteLater()
            self._health_thread = None
        self._maybe_finish_deferred_close()

    # ----- workers -----
    def _run_admin_selected(self, items: list) -> None:
        if self._is_any_job_running():
            self._notify_job_busy("tools")
            return
        self._set_busy(True)
        self.tools.append_log(f"===== 선택 항목 일괄 검사 시작 ({len(items)}개 항목) =====")
        self._admin_thread = QThread(self)
        self._admin_worker = _AdminMixedWorker()
        self._admin_worker.moveToThread(self._admin_thread)
        self._admin_thread.started.connect(partial(self._admin_worker.run, items))
        self._admin_worker.log.connect(self.tools.append_log)
        self._admin_worker.finished.connect(self._on_admin_mixed_done)
        self._admin_worker.finished.connect(self._admin_thread.quit)
        self._admin_thread.finished.connect(self._cleanup_admin_thread)
        self._admin_thread.start()

    def _on_admin_mixed_done(self, overall: bool) -> None:
        if self._admin_worker and self._admin_worker.was_cancelled:
            self.tools.append_log("[진단 중지] 사용자 요청으로 선택 항목 일괄 검사가 중지되었습니다.")
        elif overall:
            self.tools.append_log("[진단 완료] 선택 항목 일괄 검사 및 수집이 완료되었습니다.")
        else:
            self.tools.append_log(
                "[진단 완료 · 부분 완료] 일부 점검 항목에서 이상·확인 불가 또는 수집 실패가 확인되었습니다. 로그를 확인해 주세요."
            )

    def _cleanup_admin_thread(self) -> None:
        if self._admin_worker:
            self._admin_worker.deleteLater()
            self._admin_worker = None
        if self._admin_thread:
            self._admin_thread.deleteLater()
            self._admin_thread = None
        if not self._is_any_job_running():
            self._set_busy(False)
            if self._close_after_job:
                self._maybe_finish_deferred_close()
                return
            self._start_health_check()

    def _run_from_issue(self, steps: list) -> None:
        if not self._ensure_user_info():
            return
        if self._is_any_job_running():
            self._notify_job_busy("issue")
            return
        action_ids = [
            getattr(s[1] if isinstance(s, tuple) else s, "action_id", "") for s in steps
        ]
        if not self._verify_high_risk_guard(action_ids, "이슈별 조치", already_confirmed=False):
            return
        self._active_log_target = "issue"
        self._active_user_recovery = None
        self._start_worker(steps)

    def _run_from_tools(self, steps: list) -> None:
        from app.pages.tools_page import COLLECT_ONLY

        action_ids = [getattr(s, "action_id", "") for s in steps]
        needs_case = any(aid not in COLLECT_ONLY for aid in action_ids)
        if needs_case and not self._ensure_user_info():
            return
        if not self._verify_high_risk_guard(
            action_ids,
            getattr(steps[0], "title", "개별 도구") if steps else "개별 도구",
            already_confirmed=True,
        ):
            return
        if self._is_any_job_running():
            self._notify_job_busy("tools")
            return
        self._active_log_target = "tools"
        self._active_user_recovery = None
        self._start_worker(steps)

    def _release_recovery_run_lock(self) -> None:
        owner = self._recovery_lock_owner
        if owner is not None:
            self._recovery_lock_owner = None
            self._recovery_run_lock = None
            owner.request_release()
            return
        lock = self._recovery_run_lock
        self._recovery_run_lock = None
        if lock is not None:
            from app.ui_timing import timed

            with timed("recovery_mutex_release"):
                lock.release()

    def _start_worker(self, steps: list[Step]) -> bool:
        if self._is_any_job_running():
            return False
        raw_ids = [
            getattr(s[1] if isinstance(s, tuple) else s, "action_id", "") for s in steps
        ]
        from app.recovery_threads import RecoveryLockOwner, start_background
        from app.reboot_hold import RECOVERY_BUSY_MESSAGE, step_changes_system
        from app.ui_timing import log_timing

        self._recovery_preparing = True
        self._guard_messages = []
        self._completion_settled = False
        self._set_busy(True)
        self._prepare_steps = steps
        self._prepare_ids = raw_ids
        needs_lock = any(step_changes_system(step_id) for step_id in raw_ids)
        owner = RecoveryLockOwner() if needs_lock else None
        self._recovery_lock_owner = owner
        if owner is not None:
            self._recovery_run_lock = owner.lock
            owner.start()
        log_timing("recovery_prepare", "scheduled")

        user_recovery = self._active_log_target == "user_result" and self._active_user_recovery is not None
        report = self._last_report if user_recovery else None
        recovery_id = getattr(self._active_user_recovery, "id", "") if user_recovery else ""
        self._post_disconnect_execution = bool(
            user_recovery and report is not None and getattr(report, "symptom_id", "") == "post_disconnect_net"
        )

        def prepare() -> bool:
            from app.ui_timing import timed

            with timed("recovery_prepare"):
                if owner is not None and not owner.wait_acquired():
                    self._guard_messages.append(("information", "복구 진행 중", RECOVERY_BUSY_MESSAGE))
                    return False
                if self._post_disconnect_execution:
                    from app.judgment import post_disconnect_live_state_allowed

                    allowed, reason = post_disconnect_live_state_allowed(report, recovery_id)
                    if not allowed:
                        self._guard_messages.append(("information", "VPN 연결 상태 확인", reason))
                        return False
                return self._guard_loaded_hold(raw_ids, notify=False)

        self._prepare_thread, self._prepare_worker = start_background(
            self, prepare, self._on_recovery_prepared
        )
        return True

    def _show_guard_messages(self) -> None:
        from PyQt6.QtWidgets import QMessageBox

        messages = list(self._guard_messages)
        self._guard_messages = []
        for kind, title, text in messages:
            if kind == "warning":
                QMessageBox.warning(self, title, text)
            else:
                QMessageBox.information(self, title, text)

    def _on_recovery_prepared(self, result: object) -> None:
        self._recovery_preparing = False
        steps = getattr(self, "_prepare_steps", [])
        raw_ids = getattr(self, "_prepare_ids", [])
        if result is True and self._close_after_job:
            # The user asked to close before anything changed. Undo the limit that was
            # saved for this recovery while the run lock is still held.
            self._deferred_reboot_risk = []
            self._settle_reboot_guard("cancelled", self._active_user_recovery)
            self._append_log("[안내] 창을 닫기로 해서 복구를 시작하지 않았어요. PC 설정은 바뀌지 않았어요.")
            result = False
        if isinstance(result, Exception) or result is not True:
            self._release_recovery_run_lock()
            self._set_busy(False)
            if self._active_log_target == "user_result":
                self._active_user_recovery = None
                self.user_result.set_recovery_progress(
                    "not_started" if not isinstance(result, Exception) else "failed",
                    finished=True,
                )
            if isinstance(result, Exception):
                self._append_log(f"[오류] 사전 확인 중 문제가 발생했어요. ({result})")
            self._show_guard_messages()
            self._cleanup_prepare_thread()
            if self._close_after_job:
                self._maybe_finish_deferred_close()
            return
        started = False
        try:
            started = self._start_worker_thread(steps, raw_ids)
        finally:
            if not started:
                self._release_recovery_run_lock()
                self._set_busy(False)
                if self._active_log_target == "user_result":
                    self._active_user_recovery = None
                    self.user_result.set_recovery_progress("not_started", finished=True)
        self._cleanup_prepare_thread()

    def _cleanup_prepare_thread(self) -> None:
        # The thread deletes itself after it has fully stopped.
        self._prepare_worker = None
        self._prepare_thread = None

    def _start_worker_thread(self, steps: list[Step], raw_ids: list[str]) -> bool:
        cats = [get_action_category(aid) for aid in raw_ids if aid]
        if len(set(cats)) == 1 and cats:
            self._active_action_category = cats[0]
        elif "recovery" in cats:
            self._active_action_category = "recovery"
        elif cats:
            self._active_action_category = cats[0]
        else:
            self._active_action_category = "recovery"

        try:
            from app.reinstall_debug import dbg

            dbg("worker_create", f"steps={raw_ids}")
        except Exception:  # noqa: BLE001
            pass
        # Invalidate any in-flight health check so mid-recovery state is never finalized
        self._health_generation += 1
        self._pending_recheck_symptom = ""
        self._set_busy(True)
        self._append_log("작업을 시작합니다.")

        self._thread = QThread(self)
        self._worker = ActionWorker()
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(partial(self._worker.run_steps, steps))
        self._worker.defer_reboot_arm = bool(self._deferred_reboot_risk)
        self._worker.arm_callback = self._arm_deferred_on_worker
        self._worker.finish_callback = self._settle_completion_on_worker
        self._worker.require_post_disconnect = bool(getattr(self, "_post_disconnect_execution", False))
        self._worker.post_disconnect_report = self._last_report if self._worker.require_post_disconnect else None
        self._worker.post_disconnect_action = (
            getattr(self._active_user_recovery, "id", "") if self._worker.require_post_disconnect else ""
        )
        self._worker.arm_requested.connect(self._on_installer_verified)
        self._worker.log.connect(self._append_log)
        self._worker.step_started.connect(self._on_step_started)
        self._worker.step_finished.connect(self._on_step_finished)
        self._worker.finished_detail.connect(self._on_finished_detail)
        self._worker.finished.connect(self._thread.quit)
        self._thread.finished.connect(self._cleanup_thread)
        self._thread.start()
        try:
            from app.reinstall_debug import dbg

            dbg("worker_thread_start")
        except Exception:  # noqa: BLE001
            pass
        return True

    def _guard_before_worker(self, raw_ids: list[str], *, notify: bool = True) -> bool:
        """Lock a system change, re-check the reboot limit, then arm it if needed."""
        from PyQt6.QtWidgets import QMessageBox

        from app.reboot_hold import RECOVERY_BUSY_MESSAGE, RecoveryRunLock, step_changes_system
        from app.ui_timing import timed

        with timed("_guard_before_worker"):
            needs_lock = any(step_changes_system(step_id) for step_id in raw_ids)
            if needs_lock:
                lock = RecoveryRunLock()
                with timed("recovery_mutex_acquire"):
                    acquired = lock.acquire()
                if not acquired:
                    self._queue_guard_message("information", "복구 진행 중", RECOVERY_BUSY_MESSAGE, notify)
                    self._append_log(f"[안내] {RECOVERY_BUSY_MESSAGE}")
                    return False
                self._recovery_run_lock = lock
                self._recovery_lock_thread = __import__("threading").get_ident()
            try:
                allowed = self._guard_loaded_hold(raw_ids, notify=notify)
            except Exception:
                self._release_recovery_run_lock()
                raise
            if not allowed:
                self._release_recovery_run_lock()
            return allowed

    def _queue_guard_message(self, kind: str, title: str, text: str, notify: bool) -> None:
        if notify:
            from PyQt6.QtWidgets import QMessageBox

            if kind == "warning":
                QMessageBox.warning(self, title, text)
            else:
                QMessageBox.information(self, title, text)
            return
        self._guard_messages.append((kind, title, text))

    def _guard_loaded_hold(self, raw_ids: list[str], *, notify: bool = True) -> bool:
        """Re-read the shared hold after the run lock is held, then arm if needed."""
        from app.ui_timing import timed

        from app.reboot_hold import reuse_boot_time_query

        with timed("_guard_loaded_hold"), reuse_boot_time_query():
            return self._guard_loaded_hold_impl(raw_ids, notify=notify)

    def _guard_loaded_hold_impl(self, raw_ids: list[str], *, notify: bool = True) -> bool:
        from app.install_diagnostics import installer_gate_applies
        from app.reboot_hold import (
            INDEPENDENT_RECOVERY_ACTIONS,
            execution_block_reason,
            recovery_id_for_step,
            step_arms_reboot_guard,
        )
        from app.user_symptoms import RECOVERY_ACTIONS

        self._deferred_reboot_risk = []
        if self._startup_hold_pending:
            thread = self._startup_hold_worker_thread
            if thread is None or not thread.is_alive():
                self._poll_startup_hold()
        if self._startup_hold_pending:
            from app.reboot_hold import step_changes_system

            if any(step_changes_system(step_id) for step_id in raw_ids):
                reason = (
                    "재부팅 제한을 확인하고 있어요. 확인이 끝난 뒤 시스템 변경 복구를 다시 진행해 주세요."
                )
                self._append_log(f"[안내] {reason}")
                self._queue_guard_message("information", "작업 진행 안내", reason, notify)
                return False
        self._refresh_hold_from_disk()
        blocked: list[str] = []
        risk: list[str] = []
        limits = self._reboot_limits_active()
        for step_id in raw_ids:
            if step_id == "reboot_now":
                continue
            recovery_id = recovery_id_for_step(step_id)
            if not recovery_id or recovery_id not in RECOVERY_ACTIONS:
                continue
            if (limits and recovery_id not in INDEPENDENT_RECOVERY_ACTIONS) or recovery_id in self._reboot_hold:
                if recovery_id not in blocked:
                    blocked.append(recovery_id)
                continue
            if step_arms_reboot_guard(step_id) and recovery_id not in risk:
                risk.append(recovery_id)
        if blocked:
            reason = execution_block_reason(
                diagnosis_current=self._diagnosis_current,
                phase=self._recovery_phase,
                action_id=blocked[0],
                reboot_hold=self._reboot_hold,
                reboot_wait=limits,
                storage_unverified=self._reboot_storage_unverified,
                storage_error=self._reboot_hold_notice,
            ) or "재부팅 전에는 이 복구를 실행하지 않습니다."
            self._append_log(f"[안내] {reason}")
            self._queue_guard_message("information", "작업 진행 안내", reason, notify)
            return False
        if risk and installer_gate_applies(raw_ids):
            self._deferred_reboot_risk = list(risk)
        elif risk and not self._arm_reboot_guard(risk):
            self._append_log(f"[안내] {self._reboot_hold_notice or '재부팅 제한을 저장하지 못해 시스템 변경을 시작하지 않습니다.'}")
            self._queue_guard_message(
                "warning",
                "작업 진행 안내",
                "재부팅이 필요한 상태를 저장하지 못해 이 작업은 시작하지 않았어요. "
                "PC 설정은 바뀌지 않았어요. 문제가 계속되면 기술지원 자료를 저장해 담당자에게 전달해 주세요.",
                notify,
            )
            return False
        return True

    def _complete_deferred_reboot_arm(self) -> bool:
        """Arm a reboot hold that waited until installer verification passed."""
        from PyQt6.QtWidgets import QMessageBox

        risk = list(self._deferred_reboot_risk)
        self._deferred_reboot_risk = []
        if not risk:
            return True
        if self._arm_reboot_guard(risk):
            return True
        self._append_log(f"[안내] {self._reboot_hold_notice or '재부팅 제한을 저장하지 못해 시스템 변경을 시작하지 않습니다.'}")
        QMessageBox.warning(
            self,
            "작업 진행 안내",
            "재부팅이 필요한 상태를 저장하지 못해 이 작업은 시작하지 않았어요. "
            "PC 설정은 바뀌지 않았어요. 문제가 계속되면 기술지원 자료를 저장해 담당자에게 전달해 주세요.",
        )
        return False

    def _arm_deferred_on_worker(self) -> bool:
        risk = list(self._deferred_reboot_risk)
        self._deferred_reboot_risk = []
        if not risk:
            return True
        ok = self._arm_reboot_guard(risk)
        if not ok:
            self._guard_messages.append((
                "warning",
                "작업 진행 안내",
                "재부팅이 필요한 상태를 저장하지 못해 이 작업은 시작하지 않았어요. "
                "PC 설정은 바뀌지 않았어요. 문제가 계속되면 기술지원 자료를 저장해 담당자에게 전달해 주세요.",
            ))
            self._append_log(f"[안내] {self._reboot_hold_notice or '재부팅 제한을 저장하지 못해 시스템 변경을 시작하지 않습니다.'}")
        return ok

    def _settle_completion_on_worker(self, outcome: str) -> None:
        spec = self._active_user_recovery
        if outcome == "ok" and spec is not None and spec.needs_reboot:
            outcome = "reboot_needed"
        self._settle_reboot_guard(outcome, spec)
        self._completion_settled = True

    def _on_installer_verified(self) -> None:
        ok = self._complete_deferred_reboot_arm()
        worker = self._worker
        if worker is not None:
            worker.note_arm_result(ok)

    def _cancel(self) -> None:
        if self._worker:
            if not self._worker.is_cancelable_now():
                self._append_log(
                    "진행 중인 단계는 PC를 보호하기 위해 바로 멈출 수 없어요. "
                    "현재 단계와 마무리 작업이 끝난 뒤 중지해요."
                )
            else:
                self._append_log("중지를 요청했습니다.")
            self._worker.request_cancel()

    def _cancel_tools(self) -> None:
        if self._worker:
            self._cancel()
        elif self._admin_worker:
            self.tools.append_log("중지를 요청했습니다. 현재 점검 항목 완료 후 중단합니다.")
            self._admin_worker.request_cancel()

    def _append_log(self, text: str) -> None:
        import threading

        if threading.current_thread() is not threading.main_thread():
            self.background_log.emit(text)
            return
        self._append_log_ui(text)

    def _append_log_ui(self, text: str) -> None:
        if self._active_log_target == "tools":
            self.tools.append_log(text)
        elif self._active_log_target == "user_result":
            self.user_result.append_log(text)
            self.user_result.append_progress_log(text)
            if "설치 파일 검증을 진행" in text:
                self.user_result.set_recovery_progress("precheck", step="설치 파일 확인", cancelable=True)
            elif "설치 파일 검증을 통과" in text:
                self.user_result.set_recovery_progress("running", step="설치 파일 확인 완료")
        else:
            self.issue_detail.append_log(text)
        self.statusBar().showMessage(text[:120])

    def _on_step_started(self, index: int, title: str) -> None:
        if self._active_log_target == "issue":
            self.issue_detail.mark_step(index, None)
        elif self._active_log_target == "user_result" and self._active_user_recovery is not None:
            self._recovery_mutated = True
            self._diagnosis_current = False
            self._post_check_completed = False
            self._append_log(f"[변경 시작] {title}")
            from app.worker import NON_CANCELABLE_ACTIONS

            worker = self._worker
            current = worker.current_action_id if worker is not None else ""
            self.user_result.set_recovery_progress(
                "running",
                step=title,
                cancelable=current not in NON_CANCELABLE_ACTIONS,
            )
            self.statusBar().showMessage(f"복구 진행 중: {title}"[:120])

    def _on_step_finished(self, index: int, ok: bool, msg: str) -> None:
        # Track result artifact path if returned in step message
        if msg:
            candidate = msg.split(" (", 1)[0].strip()
            self.tools.set_last_result_file(candidate)
        if self._active_log_target == "issue":
            self.issue_detail.mark_step(index, ok)
        elif self._active_log_target == "user_result" and not ok:
            if self._recovery_mutated:
                self.user_result.append_log(f"[실패] 단계 {index + 1}: {msg or '오류 발생'}")
            else:
                self.user_result.append_log(f"[안내] {msg or '설치 파일 검증에서 중단했습니다.'}")

    def _on_finished_detail(self, overall: bool, outcome: str) -> None:
        spec = self._active_user_recovery
        self._active_user_recovery = None

        # Normalize outcome against spec.needs_reboot (never mask failures)
        if outcome == "ok" and spec is not None and spec.needs_reboot:
            outcome = "reboot_needed"
        if not self._completion_settled:
            self._settle_reboot_guard(outcome, spec)
        self._completion_settled = False
        if self._guard_messages:
            QTimer.singleShot(0, self._show_guard_messages)

        if self._active_log_target == "user_result":
            mutated = self._recovery_mutated
            self._recovery_mutated = False
            if outcome == "not_started":
                from PyQt6.QtWidgets import QMessageBox

                self._deferred_reboot_risk = []
                self._release_recovery_run_lock()
                if self._recovery_phase != "reboot_pending":
                    self._diagnosis_current = True
                self.user_result.set_run_state("idle")
                self.user_result.set_recovery_progress("not_started", finished=True)
                blocked_by_vpn = str(getattr(self._worker, "post_disconnect_blocked", "") or "")
                if blocked_by_vpn:
                    self._append_log(f"[안내] {blocked_by_vpn} PC 설정은 바뀌지 않았어요.")
                    QMessageBox.information(
                        self,
                        "VPN 연결 상태 확인",
                        blocked_by_vpn + "\n\nPC 설정은 바뀌지 않았어요.",
                    )
                    return
                self._append_log(
                    "[안내] 설치 파일을 확인하는 과정에서 작업이 중단되어 설치와 삭제를 진행하지 않았어요. "
                    "PC 설정은 바뀌지 않았어요."
                )
                QMessageBox.information(
                    self,
                    "설치 파일 확인",
                    "설치 파일을 확인하는 과정에서 작업이 중단되어 PC 설정은 바뀌지 않았어요.\n\n"
                    "회사에서 받은 다른 설치 파일을 선택해 다시 진행할 수 있어요. "
                    "자세한 내용은 ‘상세 점검 결과 보기’의 실행 로그에서 확인할 수 있어요.",
                )
                return
            cancel_after_change = outcome == "cancelled" and mutated
            recheck_now = outcome in {
                "ok",
                "partial",
                "failed",
                "recheck_failed",
                "mandatory_failed",
            }
            if spec is not None and (outcome != "cancelled" or cancel_after_change):
                self._exhausted_actions.add(spec.id)
                self._normalized_actions.discard(spec.id)
                self._recovery_history.append(f"{outcome}: {spec.id}")
            if outcome == "ok":
                self.user_result.set_run_state("command_done")
                self._append_log(
                    "[작업 완료] 복구 작업이 끝났어요. 다시 점검한 뒤 문제가 해결되었는지 확인해 주세요."
                )
            elif outcome == "reboot_required":
                self.user_result.set_run_state("reboot_required")
                self._append_log(
                    "[설치 후 재부팅 필요] 설치 프로그램은 재부팅이 필요하다고 보고했습니다. "
                    "설치 완료와는 별개이며, PC를 다시 시작한 뒤 설치 상태를 확인해 주세요."
                )
                self.user_result.show_post_recovery_outcome(reboot_needed=True)
                recheck_now = False
                if spec is not None:
                    from app.judgment import reboot_blocked_actions

                    held = reboot_blocked_actions(spec.id)
                    self._reboot_hold.update(held)
                    self._recovery_phase = "reboot_pending"
                    self._diagnosis_current = False
                    self._post_check_completed = False
                    self._persist_reboot_hold()
                    self._refresh_result_after_recovery(reboot_needed=True)
            elif outcome == "reboot_needed":
                self.user_result.set_run_state("reboot_needed")
                self._append_log(
                    "[재부팅 필요] 작업이 끝났어요. PC를 다시 시작한 뒤 상태를 확인해 주세요. "
                    "PC를 다시 시작하기 전에는 같은 작업을 반복하지 않아요."
                )
                self.user_result.show_post_recovery_outcome(reboot_needed=True)
                recheck_now = False
                if spec is not None:
                    from app.judgment import reboot_blocked_actions

                    held = reboot_blocked_actions(spec.id)
                    self._reboot_hold.update(held)
                    self._recovery_phase = "reboot_pending"
                    self._diagnosis_current = False
                    self._post_check_completed = False
                    self._persist_reboot_hold()
                    if held:
                        self._recovery_history.append(
                            "재부팅 전까지 제한: " + ", ".join(sorted(held))
                        )
                    self._refresh_result_after_recovery(reboot_needed=True)
            elif outcome == "partial_reboot":
                self.user_result.set_run_state("partial_reboot")
                self._append_log(
                    "[일부 실패 · 재부팅 필요] 일부 작업이 완료되지 않았어요. 변경한 내용을 적용하려면 "
                    "PC를 다시 시작해 주세요."
                )
                recheck_now = False
                if spec is not None:
                    from app.judgment import reboot_blocked_actions

                    self._reboot_hold.update(reboot_blocked_actions(spec.id))
                    self._recovery_phase = "reboot_pending"
                    self._diagnosis_current = False
                    self._post_check_completed = False
                    self._persist_reboot_hold()
                    self._refresh_result_after_recovery(reboot_needed=True)
            elif outcome == "mandatory_failed":
                self.user_result.set_run_state("mandatory_failed")
                self._append_log(
                    "[마무리 작업 실패] 복구를 마무리하는 작업이 완료되지 않았어요. "
                    "현재 상태를 다시 확인해요."
                )
            elif outcome == "partial":
                self.user_result.set_run_state("partial")
                self._append_log("[일부만 완료] 일부 항목만 완료되었어요. 현재 상태를 다시 확인해요.")
            elif outcome == "cancelled":
                self.user_result.set_run_state("cancelled")
                if cancel_after_change:
                    self._append_log(
                        "[중지됨] 변경이 시작된 뒤 작업이 중지되었어요. "
                        "설정을 바꾸지 않고 현재 상태를 다시 확인해요."
                    )
                    recheck_now = bool(spec is not None and spec.recheck_symptom and self._last_symptom_id)
                else:
                    self._append_log("[중지됨] PC 설정을 바꾸기 전에 작업이 중지되었어요.")
                    self._recovery_history.append("변경 전 취소")
                    recheck_now = False
            elif outcome == "recheck_failed":
                self.user_result.set_run_state("recheck_failed")
                self._append_log("[추가 확인 필요] 복구 작업 후에도 일부 항목이 정상 상태로 확인되지 않았어요.")
            else:
                self.user_result.set_run_state("failed")
                self._append_log(
                    "[실패] 복구 작업 중 문제가 발생했어요. 현재 상태를 다시 확인하고, "
                    "문제가 계속되면 기술지원 자료를 저장해 주세요."
                )
            progress_state = {
                "ok": "done",
                "reboot_needed": "reboot",
                "reboot_required": "reboot",
                "partial_reboot": "reboot",
                "mandatory_failed": "failed",
                "failed": "failed",
                "partial": "partial",
                "recheck_failed": "failed",
                "cancelled": "cancelled",
                "unknown": "unknown",
            }.get(outcome, "unknown")
            if spec is not None and spec.id == "collect_logs":
                self.user_result._progress_action = "collect_logs"
            will_recheck_progress = (
                self._recovery_phase != "reboot_pending"
                and recheck_now
                and spec is not None
                and spec.recheck_symptom
                and bool(self._last_symptom_id)
            )
            if will_recheck_progress:
                self.user_result.set_recovery_progress("recheck", step="복구 후 다시 점검", cancelable=True)
            else:
                self.user_result.set_recovery_progress(progress_state, finished=True)
            if self._recovery_phase != "reboot_pending":
                will_recheck = (
                    recheck_now and spec is not None and spec.recheck_symptom and bool(self._last_symptom_id)
                )
                if will_recheck:
                    self._recovery_phase = "post_check_pending"
                    self._diagnosis_current = False
                    self._post_check_completed = False
                elif not self._diagnosis_current:
                    self._recovery_phase = "command_done"
                    self._refresh_result_after_recovery(reboot_needed=False)
            if recheck_now and spec is not None and spec.recheck_symptom and self._last_symptom_id:
                self._append_log("[다시 점검] 복구 작업 후 선택한 문제를 다시 점검해요…")
                self._pending_recheck_symptom = self._last_symptom_id
                self._pending_reboot_outcome = False
        else:
            self._append_log(format_action_completion_message(self._active_action_category, outcome))

    def _latest_recovery_result(self) -> tuple[str, str]:
        """Return the latest recovery action id and its outcome from history."""
        from app.user_symptoms import RECOVERY_ACTIONS

        for entry in reversed(self._recovery_history):
            if ": " not in entry:
                continue
            outcome, action_id = entry.split(": ", 1)
            if action_id in RECOVERY_ACTIONS:
                return action_id, outcome
        return "", ""

    def _refresh_result_after_recovery(self, *, reboot_needed: bool) -> None:
        """Show the pre-recovery report without treating it as the current system state."""
        if self._last_report is None:
            return
        self._sync_report_advice()
        recovery_action, recovery_outcome = self._latest_recovery_result()
        self.user_result.show_report(
            self._last_report,
            show_outcome=True,
            reboot_needed=reboot_needed,
            before_report=None,
            blocked_actions=set(self._exhausted_actions) | set(self._reboot_hold),
            post_check_completed=False,
            advice_enabled=self._advice_enabled_now(),
            recovery_scope=self._recovery_scope(),
            recovery_action=recovery_action,
            recovery_outcome=recovery_outcome,
        )

    def _set_busy(self, busy: bool) -> None:
        self.issue_detail.set_busy(busy)
        self.tools.set_busy(busy)
        self.user_result.set_busy(busy)

    def _cleanup_thread(self) -> None:
        self._release_recovery_run_lock()
        if self._worker:
            self._worker.deleteLater()
            self._worker = None
        if self._thread:
            self._thread.deleteLater()
            self._thread = None
        if self._close_after_job:
            self._pending_recheck_symptom = ""
            self._set_busy(False)
            self._maybe_finish_deferred_close()
            return
        # Always refresh read-only installation status safely even after partial/failed recovery
        self._start_health_check()
        if self._pending_recheck_symptom:
            # Keep busy lock engaged while auto-recheck is queued so no competing recovery can start
            sym_id = self._pending_recheck_symptom
            QTimer.singleShot(
                150,
                lambda s=sym_id: self._start_user_diagnosis(
                    s, preserve_console=True, from_pending_recheck=True
                ),
            )
            return
        self._set_busy(False)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._startup_hold_pending:
            thread = self._startup_hold_worker_thread
            if thread is None or not thread.is_alive():
                self._poll_startup_hold()
        if self._startup_hold_pending and self._startup_hold_worker_thread is not None:
            self._close_after_job = True
            self.statusBar().showMessage("재부팅 제한 확인이 끝난 뒤 창을 닫아요…")
            event.ignore()
            return
        if (self._recovery_preparing or self._recovery_settling) and not self._is_recovery_running():
            self._close_after_job = True
            self.statusBar().showMessage("사전 확인이 끝난 뒤 창을 닫아요…")
            event.ignore()
            return
        if self._is_recovery_running():
            if self._worker and not self._worker.is_cancelable_now():
                QMessageBox.warning(
                    self,
                    "복구 작업 진행 중",
                    "지금 진행 중인 복구 작업은 안전하게 멈출 수 없어요.\n"
                    "PC에 문제가 생기지 않도록 작업이 끝난 뒤 창을 닫아 주세요.",
                )
                event.ignore()
                return
            reply = QMessageBox.question(
                self,
                "작업 진행 중",
                "복구 작업이 진행 중이에요.\n"
                "작업을 중지하고 마무리 작업이 끝난 뒤 창을 닫을까요?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply == QMessageBox.StandardButton.Yes:
                self._close_after_job = True
                self._cancel()
            event.ignore()
            return

        if self._is_any_job_running():
            reply = QMessageBox.question(
                self,
                "작업 진행 중",
                "점검 또는 자료 수집이 진행 중이에요.\n"
                "작업을 중지하고, 진행 중인 단계가 끝난 뒤 창을 닫을까요?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply == QMessageBox.StandardButton.Yes:
                self._close_after_job = True
                self._pending_recheck_symptom = ""
                self._cancel_user_progress()
                if self._admin_worker:
                    self._admin_worker.request_cancel()
            event.ignore()
            return

        if self._is_health_running():
            # Protect active Home health-check QThread from being destroyed while running
            self._close_after_job = True
            self.statusBar().showMessage("홈 화면의 상태 확인이 끝나면 창을 닫아요…")
            event.ignore()
            return

        super().closeEvent(event)
