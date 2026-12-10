"""Main window — sidebar + stacked pages (original UI + symptom diagnosis)."""

from __future__ import annotations

from functools import partial

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QCloseEvent, QIcon
from PyQt6.QtWidgets import (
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
from app.admin_checks import AdminItem
from app.paths import resource_path
from app.pages import (
    AdminDiagnosePage,
    GuidePage,
    HomePage,
    IssueDetailPage,
    IssueHubPage,
    ToolsPage,
    UserInfoPage,
    UserProgressPage,
    UserResultPage,
)
from app.user_info import get_user_info
from app.user_symptoms import get_symptom
from app.worker import ActionWorker
from app.workflows import Step


NAV_ITEMS = [
    ("홈", "home"),
    ("사용자 정보", "user_info"),
    ("이슈별 조치", "issues"),
    ("개별 도구", "tools"),
    ("관리자 진단", "admin_diag"),
    ("이용 가이드", "guide"),
]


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
    finished = pyqtSignal(object)

    def __init__(self) -> None:
        super().__init__()
        self._cancel = False

    def request_cancel(self) -> None:
        self._cancel = True

    def run(self, symptom_id: str) -> None:
        from app.diagnose import run_diagnosis

        sym = get_symptom(symptom_id)
        if not sym:
            self.finished.emit(None)
            return
        self.log.emit(f"{sym.title} 점검을 시작합니다…")

        def _log(msg: str) -> None:
            if not self._cancel:
                self.log.emit(msg)

        report = run_diagnosis(
            sym.id,
            sym.title,
            sym.check_ids,
            _log,
            cancel_check=lambda: self._cancel,
        )
        if self._cancel:
            self.log.emit("중지되었습니다.")
        self.finished.emit(report)


class _SupportPackWorker(QObject):
    """Save diagnosis text + collect engineer materials, then open folder."""

    log = pyqtSignal(str)
    finished = pyqtSignal(bool, str)

    def __init__(self) -> None:
        super().__init__()
        self._cancel = False

    def request_cancel(self) -> None:
        self._cancel = True

    def run(self, report: object) -> None:
        from app.actions import collect_support_pack
        from app.diagnose import save_diagnosis_report
        from app.paths import troubleshoot_dir

        def _log(msg: str) -> None:
            if not self._cancel:
                self.log.emit(msg)

        try:
            if report is not None:
                path = save_diagnosis_report(report, _log)  # type: ignore[arg-type]
                _log(f"점검 요약 저장: {path.name}")
            if self._cancel:
                self.finished.emit(False, "")
                return
            result = collect_support_pack(_log, include_f5_report=True)
            self.finished.emit(result.ok, str(troubleshoot_dir()))
        except Exception as exc:  # noqa: BLE001
            _log(f"오류: {exc}")
            self.finished.emit(False, "")


class _AdminMixedWorker(QObject):
    log = pyqtSignal(str)
    finished = pyqtSignal(bool)

    def __init__(self) -> None:
        super().__init__()
        self._cancel = False

    def request_cancel(self) -> None:
        self._cancel = True

    def run(self, items: list) -> None:
        from app import actions
        from app.diagnose import CHECKS

        overall = True
        for item in items:
            if self._cancel:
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
                    r = fn(self.log.emit)
                    if not r.ok or getattr(r, "status_code", "") in (
                        "failed",
                        "partial",
                        "recheck_failed",
                        "cancelled",
                    ):
                        overall = False
            except Exception as exc:  # noqa: BLE001
                self.log.emit(f"오류: {exc}")
                overall = False
        self.finished.emit(overall)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} v{__version__}")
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
        self._health_generation = 0
        self._health_probe_gen = 0
        self._pending_recheck_symptom = ""
        self._diag_preserve_console = False
        self._close_after_job = False
        self._last_report = None
        self._last_symptom_id = ""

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
        self.user_info = UserInfoPage()
        self.issues = IssueHubPage()
        self.issue_detail = IssueDetailPage()
        self.tools = ToolsPage()
        self.admin_diag = AdminDiagnosePage()
        self.guide = GuidePage()
        self.user_progress = UserProgressPage()
        self.user_result = UserResultPage()

        # 0 home, 1 user_info, 2 issues, 3 issue_detail, 4 tools, 5 admin_diag, 6 guide,
        # 7 symptom progress, 8 symptom result
        for w in (
            self.home,
            self.user_info,
            self.issues,
            self.issue_detail,
            self.tools,
            self.admin_diag,
            self.guide,
            self.user_progress,
            self.user_result,
        ):
            self.stack.addWidget(w)

        self.home.open_user_info.connect(lambda: self._goto("user_info"))
        self.home.open_issues.connect(self._goto_issues_gated)
        self.home.open_tools.connect(lambda: self._goto("tools"))
        self.home.open_guide.connect(lambda: self._goto("guide"))
        self.home.refresh_health.connect(self._start_health_check)
        self.issues.run_symptom.connect(self._start_user_diagnosis)
        self.issues.save_blank_hint.connect(self._open_workdir_from_issues)
        self.issue_detail.back.connect(self._back_to_issue_hub)
        self.issue_detail.run_steps.connect(self._run_from_issue)
        self.issue_detail.btn_stop.clicked.connect(self._cancel)
        self.tools.run_steps.connect(self._run_from_tools)
        self.admin_diag.run_selected.connect(self._run_admin_selected)
        self.user_info.saved.connect(self._on_user_info_saved)
        self.user_progress.cancel.connect(self._cancel_user_progress)
        self.user_result.back_home.connect(self._back_to_issue_hub)
        self.user_result.recheck.connect(self._recheck_last)
        self.user_result.save_report.connect(self._save_last_report)
        self.user_result.apply_fix.connect(self._apply_user_fix)

        status = QStatusBar()
        status.showMessage("관리자 권한으로 실행 중")
        self.setStatusBar(status)

        self.nav_list.setCurrentRow(0)
        self._refresh_user_info_status()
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
            "user_info": 1,
            "issues": 2,
            "issue_detail": 3,
            "tools": 4,
            "admin_diag": 5,
            "guide": 6,
            "symptom_progress": 7,
            "symptom_result": 8,
        }[key]

    def _on_nav(self, row: int) -> None:
        if row < 0 or row >= len(NAV_ITEMS):
            return
        key = NAV_ITEMS[row][1]
        # Gate only 이슈별 조치 — 개별 도구의 수집 기능은 사용자 정보 없이 가능
        if key == "issues" and not self._ensure_user_info():
            self.nav_list.blockSignals(True)
            self.nav_list.setCurrentRow(next(i for i, (_, k) in enumerate(NAV_ITEMS) if k == "user_info"))
            self.nav_list.blockSignals(False)
            self.stack.setCurrentIndex(self._stack_index("user_info"))
            return
        self.stack.setCurrentIndex(self._stack_index(key))
        if key == "home":
            self.statusBar().showMessage(f"설치 상태: {self.home.overall_status_text()}")

    def _goto(self, key: str) -> None:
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
            "사용자 정보 필요",
            "조치를 진행하려면 먼저 [사용자 정보]에서\n"
            "계정·이슈 발생 시간·VPN 접속 도메인을 입력해 주세요.",
        )
        self._goto("user_info")
        return False

    def _goto_issues_gated(self) -> None:
        if self._ensure_user_info():
            self._goto("issues")

    def _back_to_issue_hub(self) -> None:
        if not self._ensure_user_info():
            return
        self.stack.setCurrentIndex(self._stack_index("issues"))
        self.nav_list.blockSignals(True)
        self.nav_list.setCurrentRow(next(i for i, (_, k) in enumerate(NAV_ITEMS) if k == "issues"))
        self.nav_list.blockSignals(False)

    def _open_workdir_from_issues(self) -> None:
        from app import actions

        actions.open_workdir(lambda m: self.statusBar().showMessage(m[:120]))

    def _on_user_info_saved(self) -> None:
        self._refresh_user_info_status()

    def _refresh_user_info_status(self) -> None:
        info = get_user_info()
        if info.is_complete():
            self.statusBar().showMessage(
                f"{info.user_id} · {info.issue_time} · {info.vpn_domain}"
            )
        else:
            self.statusBar().showMessage("사용자 정보를 입력해 주세요")

    # ----- unified job lock helpers -----
    def _is_recovery_running(self) -> bool:
        return self._thread is not None

    def _is_health_running(self) -> bool:
        return self._health_thread is not None

    def _is_any_job_running(self) -> bool:
        # Include non-None thread references (until cleanup finishes) and pending auto-recheck
        if self._pending_recheck_symptom:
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
        ):
            self._close_after_job = False
            QTimer.singleShot(0, self.close)

    def _notify_job_busy(self, caller_page: str) -> None:
        msg = "다른 작업이 실행 중입니다. 현재 작업이 완료된 후 다시 시도해 주세요."
        if caller_page == "user_result":
            self.user_result.append_log(f"[안내] {msg}")
        elif caller_page == "tools":
            self.tools.append_log(f"[안내] {msg}")
        elif caller_page == "admin":
            self.admin_diag.append_log(f"[안내] {msg}")
        elif caller_page == "issue":
            self.issue_detail.append_log(f"[안내] {msg}")
        self.statusBar().showMessage(msg)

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
            return
        if from_pending_recheck:
            self._pending_recheck_symptom = ""
        if self._is_any_job_running():
            self._notify_job_busy("user_result")
            return
        self._last_symptom_id = symptom_id
        self._diag_preserve_console = preserve_console
        self._set_busy(True)
        self.stack.setCurrentIndex(self._stack_index("symptom_progress"))
        self.nav_list.blockSignals(True)
        self.nav_list.setCurrentRow(next(i for i, (_, k) in enumerate(NAV_ITEMS) if k == "issues"))
        self.nav_list.blockSignals(False)
        self.user_progress.set_status(
            "복구 후 자동 재진단을 진행하고 있습니다…" if preserve_console else "점검을 준비하고 있습니다…"
        )

        self._diag_thread = QThread(self)
        self._diag_worker = _DiagnoseWorker()
        self._diag_worker.moveToThread(self._diag_thread)
        self._diag_thread.started.connect(partial(self._diag_worker.run, symptom_id))
        self._diag_worker.log.connect(self.user_progress.set_status)
        self._diag_worker.finished.connect(self._on_user_diagnosis_done)
        self._diag_worker.finished.connect(self._diag_thread.quit)
        self._diag_thread.finished.connect(self._cleanup_diag_thread)
        self._diag_thread.start()

    def _cancel_diagnosis(self) -> None:
        if self._diag_worker:
            self._diag_worker.request_cancel()

    def _on_user_diagnosis_done(self, report: object) -> None:
        preserve = self._diag_preserve_console
        self._diag_preserve_console = False
        if report is None:
            self._back_to_issue_hub()
            return
        self._last_report = report
        self.user_result.show_report(report, preserve_console=preserve)  # type: ignore[arg-type]
        self.stack.setCurrentIndex(self._stack_index("symptom_result"))
        self.statusBar().showMessage(report.headline())  # type: ignore[union-attr]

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

    def _save_last_report(self) -> None:
        if not self._last_report:
            return
        if self._is_any_job_running():
            self._notify_job_busy("user_result")
            return
        reply = QMessageBox.question(
            self,
            "결과 저장",
            "점검 요약·환경 정보·이벤트·F5 리포트를 모아 ZIP으로 저장합니다.\n"
            "F5 리포트는 몇 분 걸릴 수 있습니다.\n\n"
            "※ 계정·IP·내부 도메인 등 민감정보가 포함될 수 있습니다.\n"
            "계속할까요?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        if self._is_any_job_running():
            self._notify_job_busy("user_result")
            return

        self._set_busy(True)
        self.stack.setCurrentIndex(self._stack_index("symptom_progress"))
        self.user_progress.set_status("지원 자료를 수집하고 있습니다…")
        self._pack_thread = QThread(self)
        self._pack_worker = _SupportPackWorker()
        self._pack_worker.moveToThread(self._pack_thread)
        self._pack_thread.started.connect(partial(self._pack_worker.run, self._last_report))
        self._pack_worker.log.connect(self.user_progress.set_status)
        self._pack_worker.finished.connect(self._on_support_pack_done)
        self._pack_worker.finished.connect(self._pack_thread.quit)
        self._pack_thread.finished.connect(self._cleanup_pack_thread)
        self._pack_thread.start()

    def _cancel_user_progress(self) -> None:
        if self._pack_worker:
            self._pack_worker.request_cancel()
            self.user_progress.set_status("중지 요청됨 — 현재 수집 단계 완료 후 작업을 중단합니다…")
        if self._diag_worker:
            self._diag_worker.request_cancel()
            self.user_progress.set_status("중지 요청됨 — 현재 실행 중인 점검 완료 후 남은 점검을 중단합니다…")

    def _on_support_pack_done(self, ok: bool, folder: str) -> None:
        self.stack.setCurrentIndex(self._stack_index("symptom_result"))
        if folder:
            QMessageBox.information(
                self,
                "저장 완료",
                "자료를 저장했습니다. 작업 폴더를 열었습니다.\n\n"
                f"{folder}\n\n"
                "이 폴더를 담당자에게 전달해 주세요."
                + ("" if ok else "\n\n일부 항목 수집에 실패했을 수 있습니다."),
            )
            self.statusBar().showMessage(f"저장 폴더: {folder}")
        else:
            QMessageBox.warning(self, "저장", "자료 수집이 완료되지 않았습니다.")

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
                self, "안내", "이 항목은 관리자 확인이 필요합니다. 결과 및 로그를 저장해 주세요."
            )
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
                    verified.reason or "선택한 설치 파일에 접근할 수 없습니다.",
                )
                return
            set_pending_installer(path)

        # 2. User confirmation on GUI thread for impactful actions
        if spec.requires_confirm:
            confirm_text = (
                f"{spec.title} 작업을 실행할까요?\n\n"
                f"· 작업 내용: {spec.description}\n"
                f"· 주의사항: {spec.caution}"
            )
            reply = QMessageBox.question(
                self,
                spec.title,
                confirm_text,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                if spec.needs_installer:
                    from app.edge_install import set_pending_installer

                    set_pending_installer(None)
                return

        # Re-check lock after modal dialogs before mutating active execution context
        if self._is_any_job_running():
            self._notify_job_busy("user_result")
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
        self.user_result.append_log(f"===== [{spec.title}] 실행 시작 =====")
        self._start_worker(steps)

    # ----- health -----
    def _start_health_check(self) -> None:
        # Never probe system health while a recovery worker is mutating devices/services/files
        if self._is_recovery_running():
            return
        if self._health_thread and self._health_thread.isRunning():
            return
        self._health_probe_gen = self._health_generation
        self.home.set_health_pending()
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
        self.statusBar().showMessage(f"설치 상태: {self.home.overall_status_text()}")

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
            self._notify_job_busy("admin")
            return
        self._set_busy(True)
        self.admin_diag.append_log("선택 항목 점검을 시작합니다.")
        self._admin_thread = QThread(self)
        self._admin_worker = _AdminMixedWorker()
        self._admin_worker.moveToThread(self._admin_thread)
        self._admin_thread.started.connect(partial(self._admin_worker.run, items))
        self._admin_worker.log.connect(self.admin_diag.append_log)
        self._admin_worker.finished.connect(self._on_admin_mixed_done)
        self._admin_worker.finished.connect(self._admin_thread.quit)
        self._admin_thread.finished.connect(self._cleanup_admin_thread)
        self._admin_thread.start()

    def _on_admin_mixed_done(self, overall: bool) -> None:
        self.admin_diag.append_log(
            "완료되었습니다." if overall else "완료되었습니다. 일부 항목을 확인해 주세요."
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
        self._active_log_target = "issue"
        self._active_user_recovery = None
        self._start_worker(steps)

    def _run_from_tools(self, steps: list) -> None:
        from app.pages.tools_page import COLLECT_ONLY

        needs_case = any(
            getattr(s, "action_id", "") not in COLLECT_ONLY for s in steps
        )
        if needs_case and not self._ensure_user_info():
            return
        if self._is_any_job_running():
            self._notify_job_busy("tools")
            return
        self._active_log_target = "tools"
        self._active_user_recovery = None
        self._start_worker(steps)

    def _start_worker(self, steps: list[Step]) -> None:
        if self._is_any_job_running():
            return
        try:
            from app.reinstall_debug import dbg

            ids = [getattr(s, "action_id", "") for s in steps]
            dbg("worker_create", f"steps={ids}")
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

    def _cancel(self) -> None:
        if self._worker:
            if not self._worker.is_cancelable_now():
                self._append_log(
                    "현재 실행 중인 단계는 안전을 위해 즉시 강제 중단할 수 없습니다. "
                    "현재 단계 및 필수 마무리 완료 후 중지합니다."
                )
            else:
                self._append_log("중지를 요청했습니다.")
            self._worker.request_cancel()

    def _append_log(self, text: str) -> None:
        if self._active_log_target == "tools":
            self.tools.append_log(text)
        elif self._active_log_target == "user_result":
            self.user_result.append_log(text)
        else:
            self.issue_detail.append_log(text)
        self.statusBar().showMessage(text[:120])

    def _on_step_started(self, index: int, title: str) -> None:
        if self._active_log_target == "issue":
            self.issue_detail.mark_step(index, None)

    def _on_step_finished(self, index: int, ok: bool, msg: str) -> None:
        if self._active_log_target == "issue":
            self.issue_detail.mark_step(index, ok)
        elif self._active_log_target == "user_result" and not ok:
            self.user_result.append_log(f"[실패] 단계 {index + 1}: {msg or '오류 발생'}")

    def _on_finished_detail(self, overall: bool, outcome: str) -> None:
        spec = self._active_user_recovery
        self._active_user_recovery = None

        # Normalize outcome against spec.needs_reboot (never mask failures)
        if outcome == "ok" and spec is not None and spec.needs_reboot:
            outcome = "reboot_needed"

        if self._active_log_target == "user_result":
            if outcome == "ok":
                self.user_result.set_run_state("command_done")
                self._append_log(
                    "[명령 완료] 복구 명령 실행이 완료되었습니다. "
                    "(실제 장애 해결 여부는 재진단 및 VPN 연결 테스트로 확인해야 합니다.)"
                )
                if spec is not None and spec.recheck_symptom and self._last_symptom_id:
                    self._append_log("[재진단] 조치 후 관련 증상을 자동으로 다시 점검합니다…")
                    self._pending_recheck_symptom = self._last_symptom_id
            elif outcome == "reboot_needed":
                self.user_result.set_run_state("reboot_needed")
                self._append_log(
                    "[재부팅 필요] 작업이 완료되었습니다. 재부팅 후 상태를 다시 확인해 주세요."
                )
            elif outcome == "partial_reboot":
                self.user_result.set_run_state("partial_reboot")
                self._append_log(
                    "[부분 실패 · 재부팅 필요] 일부 항목이 실패했고 이미 변경된 설정 적용을 위해 "
                    "재부팅 및 실패 항목 수동 확인이 필요합니다."
                )
            elif outcome == "mandatory_failed":
                self.user_result.set_run_state("mandatory_failed")
                self._append_log(
                    "[마무리 복구 실패] 필수 마무리 작업(장치 재검색 등)이 실패했습니다. "
                    "로그를 확인하고 장치/네트워크 상태를 점검해 주세요."
                )
            elif outcome == "partial":
                self.user_result.set_run_state("partial")
                self._append_log("[부분 완료] 일부 항목만 복구되었습니다. 상세 로그를 확인해 주세요.")
            elif outcome == "cancelled":
                self.user_result.set_run_state("cancelled")
                self._append_log("[중지됨] 작업이 중지되었습니다. 필수 마무리 실행 여부를 로그에서 확인해 주세요.")
            elif outcome == "recheck_failed":
                self.user_result.set_run_state("recheck_failed")
                self._append_log("[재검사 실패] 복구 명령은 실행되었으나 사후 재검증을 통과하지 못했습니다.")
            else:
                self.user_result.set_run_state("failed")
                self._append_log("[실패] 복구 작업 중 오류가 발생했습니다. 로그를 확인하거나 결과·로그를 저장해 주세요.")
        else:
            label_map = {
                "ok": "복구 명령 실행이 완료되었습니다.",
                "reboot_needed": "작업이 완료되었습니다. 재부팅 후 상태를 다시 확인해 주세요.",
                "partial_reboot": "작업이 부분 실패했으며 재부팅 및 수동 확인이 필요합니다.",
                "mandatory_failed": "필수 마무리 작업이 실패했습니다. 로그를 확인해 주세요.",
                "partial": "작업이 부분 완료되었습니다. 일부 실패 항목을 확인해 주세요.",
                "cancelled": "작업이 중지되었습니다.",
                "recheck_failed": "복구 후 재검사에 실패했습니다. 로그를 확인해 주세요.",
                "failed": "작업이 실패했습니다. 로그를 확인해 주세요.",
            }
            self._append_log(label_map.get(outcome, "작업이 끝났습니다."))

    def _set_busy(self, busy: bool) -> None:
        self.issue_detail.set_busy(busy)
        self.tools.set_busy(busy)
        self.admin_diag.set_busy(busy)
        self.user_result.set_busy(busy)

    def _cleanup_thread(self) -> None:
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
        if self._is_recovery_running():
            if self._worker and not self._worker.is_cancelable_now():
                QMessageBox.warning(
                    self,
                    "복구 작업 진행 중",
                    "현재 안전하게 중단할 수 없는 복구 작업이 진행 중입니다.\n"
                    "장치·네트워크·설치 손상을 방지하기 위해 작업이 끝난 뒤 창을 닫아 주세요.",
                )
                event.ignore()
                return
            reply = QMessageBox.question(
                self,
                "작업 진행 중",
                "복구 작업이 진행 중입니다.\n"
                "작업을 중지하고 필수 마무리 단계가 완료된 뒤 창을 닫을까요?",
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
                "진단 또는 로그 수집 작업이 진행 중입니다.\n"
                "작업을 중지하고 완료를 기다린 뒤 창을 닫을까요?",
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
            self.statusBar().showMessage("홈 상태 검사 완료 후 창을 안전하게 닫습니다…")
            event.ignore()
            return

        super().closeEvent(event)
