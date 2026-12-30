"""Unified Individual Tools page — 4 sections + integrated selectable batch diagnostics + fixed console toolbar."""

from __future__ import annotations

import os
import time
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.actions import HIGH_RISK_ACTIONS, IMPACT_NOTES, is_process_elevated
from app.admin_checks import ADMIN_GROUPS, ADMIN_ITEMS, AdminItem
from app.paths import troubleshoot_dir
from app.dialogs import popup_header
from app.widgets import (
    danger_button,
    info_row,
    make_card,
    page_header,
    primary_button,
    secondary_button,
)
from app.workflows import TOOL_SECTIONS, Step, ToolSection

# Read-only / collection tools — may run without complete user info
COLLECT_ONLY = {
    "analyze_environment",
    "snapshot_before_vpn",
    "snapshot_after_vpn",
    "compare_vpn_snapshots",
    "test_destination",
    "monitor_vpn_connection",
    "collect_f5_components",
    "collect_endpoint_detail",
    "collect_browser_vpn_detail",
    "collect_security_status",
    "analyze_msi_failures",
    "collect_filtered_events",
    "collect_f5_logs",
    "analyze_f5_logs",
    "collect_client_info",
    "collect_event_logs",
    "collect_reliability",
    "collect_support_pack",
    "check_client_health",
    "open_event_viewer",
    "open_reliability_monitor",
    "open_workdir",
    "ensure_work_folder",
    "open_f5wininfo",
    "open_guide_pdf",
    "list_miniports",
    "open_certmgr",
    "open_services",
    "open_internet_options",
}


class _DestDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("목적지 통신 테스트")
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(16)
        layout.addLayout(popup_header(self, "목적지 통신 테스트", "입력한 주소와 포트로 연결되는지 확인해요."))
        form = QFormLayout()
        self.host = QLineEdit()
        self.host.setPlaceholderText("예: intranet.company.com 또는 10.10.10.10")
        form.addRow("호스트 / IP", self.host)
        self.preset = QComboBox()
        self.preset.addItems(["HTTPS (443)", "HTTP (80)", "RDP (3389)", "SMB (445)", "직접 지정"])
        form.addRow("서비스", self.preset)
        self.port = QLineEdit("443")
        form.addRow("포트", self.port)
        self.proto = QComboBox()
        self.proto.addItems(["HTTPS (DNS·TCP·TLS·응답)", "HTTP (DNS·TCP·응답)", "TCP만 (DNS·TCP)"])
        self.proto.setCurrentIndex(0)
        form.addRow("검사 범위", self.proto)
        layout.addLayout(form)
        layout.addWidget(
            info_row(
                "IP 직접 입력 시 DNS는 해당 없음입니다. HTTP는 TLS를 강제하지 않으며, "
                "HTTPS·HTTP·TCP 결과를 구분합니다."
            )
        )
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.preset.currentIndexChanged.connect(self._on_preset)

    def _on_preset(self, idx: int) -> None:
        mapping = {0: "443", 1: "80", 2: "3389", 3: "445"}
        if idx in mapping:
            self.port.setText(mapping[idx])
        # Service preset drives protocol; explicit URL scheme still wins in diagnosis parse.
        if idx == 0:
            self.proto.setCurrentIndex(0)
        elif idx == 1:
            self.proto.setCurrentIndex(1)
        else:
            self.proto.setCurrentIndex(2)

    def values(self) -> tuple[str, int, str]:
        host = self.host.text().strip()
        try:
            port = int(self.port.text().strip() or "443")
        except ValueError:
            port = -1
        protocol = ("https", "http", "tcp")[max(0, min(2, self.proto.currentIndex()))]
        return host, port, protocol


class _MonitorDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("VPN 연결 모니터링")
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(16)
        layout.addLayout(popup_header(self, "VPN 연결 모니터링", "정해진 시간 동안 VPN 연결 상태를 반복해서 확인해요."))
        form = QFormLayout()
        self.duration = QComboBox()
        self.duration.addItems(
            ["1분 (빠른 확인)", "3분 (기본)", "5분", "10분", "직접 지정(초)"]
        )
        self.duration.setCurrentIndex(1)
        form.addRow("모니터링 시간", self.duration)
        self.seconds = QLineEdit("180")
        self.seconds.setEnabled(False)
        form.addRow("초", self.seconds)
        self.interval = QLineEdit("8")
        form.addRow("샘플 간격(초)", self.interval)
        self.internal_host = QLineEdit()
        self.internal_host.setPlaceholderText("(선택) 사내 목적지 호스트 또는 IP")
        form.addRow("내부 목적지", self.internal_host)
        self.internal_port = QLineEdit("443")
        form.addRow("내부 포트", self.internal_port)
        layout.addLayout(form)
        layout.addWidget(
            info_row(
                "F5 프로세스·어댑터 연결·할당 IP·VPN 서버 TCP·내부 목적지를 구분 기록합니다. 콘솔 상단 [중지]로 중단할 수 있습니다."
            )
        )
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.duration.currentIndexChanged.connect(self._on_duration)

    def _on_duration(self, idx: int) -> None:
        mapping = {0: "60", 1: "180", 2: "300", 3: "600"}
        if idx in mapping:
            self.seconds.setText(mapping[idx])
            self.seconds.setEnabled(False)
        else:
            self.seconds.setEnabled(True)

    def values(self) -> tuple[int, int, str, int]:
        try:
            seconds = int(self.seconds.text().strip() or "180")
        except ValueError:
            seconds = 180
        try:
            interval = int(self.interval.text().strip() or "8")
        except ValueError:
            interval = 8
        internal_host = self.internal_host.text().strip()
        try:
            internal_port = int(self.internal_port.text().strip() or "443")
        except ValueError:
            internal_port = 443
        return seconds, interval, internal_host, internal_port


class ToolsPage(QWidget):
    run_steps = pyqtSignal(list)
    run_batch_checks = pyqtSignal(list)  # list[AdminItem]
    cancel_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._busy = False
        self._batch_boxes: dict[str, QCheckBox] = {}
        self._last_result_file: Path | None = None
        self._run_buttons: list[QPushButton] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(12)
        root.addWidget(
            page_header(
                "기술지원 도구",
                "필요한 진단, 자료 수집 및 복구 기능을 선택하세요.",
            )
        )

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setChildrenCollapsible(False)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("toolsTabs")
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setObjectName("toolsTabBar")
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().setDrawBase(False)
        self._tab_scrolls: dict[str, QScrollArea] = {}
        for section in TOOL_SECTIONS:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QScrollArea.Shape.NoFrame)
            host = QWidget()
            layout = QVBoxLayout(host)
            layout.setSpacing(10)
            layout.setContentsMargins(4, 8, 8, 8)
            layout.addWidget(self._make_tab_body(section))
            layout.addStretch(1)
            scroll.setWidget(host)
            self.tabs.addTab(scroll, section.title)
            self._tab_scrolls[section.section_id] = scroll
        splitter.addWidget(self.tabs)

        console_wrap = QWidget()
        console_l = QVBoxLayout(console_wrap)
        console_l.setContentsMargins(0, 0, 0, 0)
        console_l.setSpacing(8)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(QLabel("실행 로그"))
        bar.addStretch(1)

        self.btn_open_folder = secondary_button("결과 폴더")
        self.btn_open_folder.clicked.connect(self._open_result_folder)
        bar.addWidget(self.btn_open_folder)

        self.btn_open_latest = secondary_button("최근 결과")
        self.btn_open_latest.clicked.connect(self._open_latest_result_file)
        bar.addWidget(self.btn_open_latest)

        self.btn_save_console = secondary_button("로그 저장")
        self.btn_save_console.clicked.connect(self._save_console_log)
        bar.addWidget(self.btn_save_console)

        self.btn_stop = danger_button("중지")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.cancel_requested.emit)
        bar.addWidget(self.btn_stop)
        console_l.addLayout(bar)

        self.log = QPlainTextEdit()
        self.log.setObjectName("logView")
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(140)
        self._log_follow = True
        self.log.verticalScrollBar().valueChanged.connect(self._on_log_scroll)
        console_l.addWidget(self.log, stretch=1)
        splitter.addWidget(console_wrap)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        root.addWidget(splitter, stretch=1)

    def _on_log_scroll(self, value: int) -> None:
        bar = self.log.verticalScrollBar()
        self._log_follow = value >= bar.maximum() - 4

    def append_log(self, text: str) -> None:
        from app.user_info import redact_sensitive_text

        bar = self.log.verticalScrollBar()
        follow = self._log_follow
        self.log.appendPlainText(redact_sensitive_text(text))
        if follow:
            bar.setValue(bar.maximum())
            self._log_follow = True

    def set_last_result_file(self, path: Path | str | None) -> None:
        if not path:
            return
        try:
            p = Path(path)
            if p.exists() and p.is_file():
                self._last_result_file = p
        except OSError:
            pass

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        for btn in self._run_buttons:
            btn.setEnabled(not busy)
        self.btn_stop.setEnabled(busy)

    def _make_tab_body(self, section: ToolSection) -> QWidget:
        wrap = QWidget()
        vl = QVBoxLayout(wrap)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(8)

        if section.section_id == "advanced_recovery":
            warn = QLabel(
                "주의: 이 탭의 작업은 시스템 설정을 변경할 수 있으며 관리자 권한이 필요할 수 있습니다. "
                "영향도를 확인한 뒤에만 실행하세요."
            )
            warn.setStyleSheet("color: #B45309; font-weight: 600;")
            warn.setWordWrap(True)
            vl.addWidget(warn)

        if section.summary:
            vl.addWidget(info_row(section.summary))

        if section.section_id == "diag_analyze":
            vl.addWidget(self._make_batch_diagnostics_card())

        for step in section.steps:
            vl.addWidget(self._make_row(step))
        return wrap

    def _make_batch_diagnostics_card(self) -> QWidget:
        card = make_card()
        vl = QVBoxLayout(card)
        vl.setContentsMargins(14, 12, 14, 12)
        vl.setSpacing(8)

        hdr = QHBoxLayout()
        title = QLabel(f"선택 항목 일괄 검사 ({len(ADMIN_ITEMS)}개 점검·수집 항목)")
        title.setObjectName("cardTitle")
        hdr.addWidget(title, stretch=1)

        toggle = secondary_button("항목 펼치기")
        toggle.setCheckable(True)
        toggle.setChecked(False)
        hdr.addWidget(toggle)

        run_batch_btn = primary_button("선택 항목 실행")
        run_batch_btn.clicked.connect(self._run_selected_batch)
        self._run_buttons.append(run_batch_btn)
        hdr.addWidget(run_batch_btn)
        vl.addLayout(hdr)

        vl.addWidget(
            info_row("원하는 항목만 선택해 한 번에 진단·수집할 수 있습니다. (읽기 전용)")
        )

        checklist_wrap = QWidget()
        checklist_wrap.setVisible(False)
        cl = QVBoxLayout(checklist_wrap)
        cl.setContentsMargins(4, 4, 4, 4)
        cl.setSpacing(6)

        sel_bar = QHBoxLayout()
        all_btn = secondary_button("전체 선택")
        all_btn.clicked.connect(self._select_all_batch)
        none_btn = secondary_button("선택 해제")
        none_btn.clicked.connect(self._clear_all_batch)
        sel_bar.addWidget(all_btn)
        sel_bar.addWidget(none_btn)
        sel_bar.addStretch(1)
        cl.addLayout(sel_bar)

        for group in ADMIN_GROUPS:
            gtitle = QLabel(group)
            gtitle.setObjectName("cardTitle")
            cl.addWidget(gtitle)
            for item in ADMIN_ITEMS:
                if item.group != group:
                    continue
                cb = QCheckBox(item.title)
                cb.setChecked(True)
                self._batch_boxes[item.id] = cb
                cl.addWidget(cb)
        vl.addWidget(checklist_wrap)

        def _toggle_list(checked: bool) -> None:
            checklist_wrap.setVisible(checked)
            toggle.setText("항목 접기" if checked else "항목 펼치기")

        toggle.toggled.connect(_toggle_list)
        return card

    def _select_all_batch(self) -> None:
        for cb in self._batch_boxes.values():
            cb.setChecked(True)

    def _clear_all_batch(self) -> None:
        for cb in self._batch_boxes.values():
            cb.setChecked(False)

    def _run_selected_batch(self) -> None:
        if self._busy:
            return
        selected: list[AdminItem] = [
            item
            for item in ADMIN_ITEMS
            if (cb := self._batch_boxes.get(item.id)) is not None and cb.isChecked()
        ]
        if not selected:
            self.append_log("선택된 일괄 검사 항목이 없습니다.")
            return
        self.run_batch_checks.emit(selected)

    def _make_row(self, step: Step) -> QWidget:
        card = make_card()
        row = QHBoxLayout(card)
        row.setContentsMargins(14, 10, 14, 10)
        left = QVBoxLayout()
        title = QLabel(step.title)
        title.setObjectName("cardTitle")
        left.addWidget(title)
        if step.description:
            left.addWidget(info_row(step.description))
        row.addLayout(left, stretch=1)
        btn = danger_button("실행") if step.destructive else primary_button("실행")
        btn.clicked.connect(lambda _=False, s=step: self._run(s))
        self._run_buttons.append(btn)
        row.addWidget(btn)
        return card

    def _open_result_folder(self) -> None:
        from app.paths import tool_results_dir, user_results_root

        # Prefer 개별 도구 결과; fall back to the user results root.
        path = tool_results_dir()
        if not path.exists():
            path = user_results_root()
        self.append_log(f"결과 폴더를 엽니다: {path}")
        try:
            os.startfile(path)  # noqa: S606
        except OSError as exc:
            self.append_log(f"결과 폴더 열기 실패: {exc}")

    def _find_latest_result_file(self) -> Path | None:
        if self._last_result_file and self._last_result_file.exists():
            return self._last_result_file
        from app.paths import diagnosis_results_dir, tool_results_dir, user_results_root

        roots = [diagnosis_results_dir(), tool_results_dir(), user_results_root()]
        candidates: list[Path] = []
        for root in roots:
            if not root.exists():
                continue
            for p in root.rglob("*"):
                if p.is_file() and p.suffix.lower() in (
                    ".txt",
                    ".html",
                    ".htm",
                    ".zip",
                    ".log",
                    ".json",
                    ".evtx",
                ):
                    candidates.append(p)
        if not candidates:
            return None
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return candidates[0]

    def _open_latest_result_file(self) -> None:
        target = self._find_latest_result_file()
        if target is None:
            self.append_log("열 수 있는 최근 결과 파일이 아직 없습니다.")
            QMessageBox.information(self, "최근 결과 파일", "저장된 결과 파일이 아직 없습니다.")
            return
        try:
            self.append_log(f"최근 결과 파일을 엽니다: {target}")
            os.startfile(target)  # noqa: S606
        except OSError as exc:
            self.append_log(f"결과 파일 열기 실패: {exc}")

    def _save_console_log(self) -> None:
        text = self.log.toPlainText().strip()
        if not text:
            self.append_log("저장할 콘솔 로그 내용이 없습니다.")
            return
        from app.paths import tool_results_dir

        out_dir = tool_results_dir() / "00_Summary"
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"console_log_{time.strftime('%Y%m%d_%H%M%S')}.txt"
        try:
            path.write_text(text + "\n", encoding="utf-8-sig")
            self._last_result_file = path
            self.append_log(f"콘솔 로그 저장 완료: {path}")
        except OSError as exc:
            self.append_log(f"콘솔 로그 저장 실패: {exc}")

    def _run(self, step: Step) -> None:
        if self._busy:
            return

        # Real admin elevation check for high-risk actions (UI collapse/warning is NOT access control)
        if step.action_id in HIGH_RISK_ACTIONS and not is_process_elevated():
            QMessageBox.warning(
                self,
                "관리자 권한 필요",
                f"'{step.title}' 작업은 실제 Windows 관리자 권한(UAC 상승)이 필요합니다.\n"
                "프로그램을 '관리자 권한으로 실행'한 뒤 다시 시도해 주세요.",
            )
            self.append_log(f"[차단] 관리자 권한 없음 — '{step.title}' 실행 불가")
            return

        if step.action_id == "test_destination":
            dlg = _DestDialog(self)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return
            host, port, protocol = dlg.values()
            from app.dest_test import set_pending_destination, validate_destination_input

            ok_in, err_in = validate_destination_input(host, port)
            if not ok_in:
                QMessageBox.warning(self, "입력 확인", err_in)
                return
            set_pending_destination(host, port, protocol=protocol)

        if step.action_id == "monitor_vpn_connection":
            dlg = _MonitorDialog(self)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return
            seconds, interval, internal_host, internal_port = dlg.values()
            from app.vpn_monitor import set_monitor_options

            set_monitor_options(seconds, interval, internal_host, internal_port)

        if step.action_id == "reinstall_edge_client":
            from app.edge_install import set_pending_installer, verify_installer_file
            from app.pages.installer_dialog import prompt_select_installer
            from app.reinstall_debug import dbg

            dbg("reinstall_button_click")
            self.append_log("설치 파일 검색·선택을 시작합니다…")
            path = prompt_select_installer(self)
            if path is None:
                dbg("reinstall_aborted", "installer_select_cancel")
                self.append_log("설치 파일 선택이 취소되어 재설치를 중단합니다.")
                return
            verified = verify_installer_file(path, include_signature_info=False)
            if not verified.ok:
                dbg("reinstall_aborted", verified.reason or "inaccessible")
                QMessageBox.warning(
                    self,
                    "설치 파일",
                    verified.reason or "선택한 설치 파일에 접근할 수 없습니다.",
                )
                return
            set_pending_installer(path)
            dbg("reinstall_installer_pending", f"path={path}")
            self.append_log(f"설치 파일 선택됨: {path.name}")

        impact = IMPACT_NOTES.get(step.action_id)
        if impact or step.requires_confirm or step.action_id in HIGH_RISK_ACTIONS:
            body = impact or f"실행할까요?\n\n{step.title}"
            if impact:
                body = f"{step.title}\n\n작업 영향도\n{impact}\n\n계속할까요?"
            reply = QMessageBox.warning(
                self,
                "실행 확인",
                body,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                if step.action_id == "reinstall_edge_client":
                    from app.edge_install import set_pending_installer
                    from app.reinstall_debug import dbg

                    set_pending_installer(None)
                    dbg("reinstall_aborted", "user_confirm_no")
                return
            if step.action_id == "reinstall_edge_client":
                from app.reinstall_debug import dbg

                dbg("user_confirm_yes")
        self.run_steps.emit([step])
        if step.action_id == "reinstall_edge_client":
            from app.reinstall_debug import dbg

            dbg("worker_emit", "run_steps")
