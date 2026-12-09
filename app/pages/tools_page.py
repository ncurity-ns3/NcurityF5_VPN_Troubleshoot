"""Individual tools page — sectioned (환경 분석 / 임시 조치 / 삭제·재설치)."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.actions import IMPACT_NOTES
from app.widgets import (
    danger_button,
    info_row,
    make_card,
    page_header,
    primary_button,
)
from app.workflows import TOOL_SECTIONS, Step

# Collect-only tools — may run without complete user info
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
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.host = QLineEdit()
        self.host.setPlaceholderText("예: intranet.company.com 또는 10.10.10.10")
        form.addRow("호스트 / IP", self.host)
        self.preset = QComboBox()
        self.preset.addItems(["HTTPS (443)", "HTTP (80)", "RDP (3389)", "SMB (445)", "직접 지정"])
        form.addRow("서비스", self.preset)
        self.port = QLineEdit("443")
        form.addRow("포트", self.port)
        layout.addLayout(form)
        layout.addWidget(
            info_row("DNS → TCP 연결을 확인합니다. Ping 실패만으로 장애를 확정하지 않습니다.")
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

    def values(self) -> tuple[str, int, bool]:
        host = self.host.text().strip()
        try:
            port = int(self.port.text().strip() or "443")
        except ValueError:
            port = 443
        do_https = port in (443, 8443)
        return host, port, do_https


class _MonitorDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("VPN 연결 모니터링")
        layout = QVBoxLayout(self)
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
        layout.addLayout(form)
        layout.addWidget(
            info_row("어댑터·F5 프로세스·VPN 서버 TCP를 주기적으로 기록합니다. 중지로 중단할 수 있습니다.")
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

    def values(self) -> tuple[int, int]:
        try:
            seconds = int(self.seconds.text().strip() or "180")
        except ValueError:
            seconds = 180
        try:
            interval = int(self.interval.text().strip() or "8")
        except ValueError:
            interval = 8
        return seconds, interval


class ToolsPage(QWidget):
    run_steps = pyqtSignal(list)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._busy = False
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(12)
        root.addWidget(
            page_header(
                "개별 도구",
                "환경 분석 · 임시 조치 · 삭제/재설치를 섹션별로 실행할 수 있습니다.",
            )
        )

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        host = QWidget()
        layout = QVBoxLayout(host)
        layout.setSpacing(14)
        layout.setContentsMargins(0, 0, 8, 0)

        for section in TOOL_SECTIONS:
            layout.addWidget(self._make_section(section.title, section.summary, section.steps))
        layout.addStretch(1)
        scroll.setWidget(host)
        root.addWidget(scroll, stretch=2)

        self.log = QPlainTextEdit()
        self.log.setObjectName("logView")
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(160)
        root.addWidget(self.log, stretch=1)

    def append_log(self, text: str) -> None:
        self.log.appendPlainText(text)

    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        from PyQt6.QtWidgets import QPushButton

        for btn in self.findChildren(QPushButton):
            if btn.text() == "실행":
                btn.setEnabled(not busy)

    def _make_section(self, title: str, summary: str, steps: list[Step]) -> QWidget:
        wrap = QWidget()
        vl = QVBoxLayout(wrap)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(6)

        head = QLabel(title)
        head.setObjectName("cardTitle")
        vl.addWidget(head)
        if summary:
            vl.addWidget(info_row(summary))

        for step in steps:
            vl.addWidget(self._make_row(step))
        return wrap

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
        row.addWidget(btn)
        return card

    def _run(self, step: Step) -> None:
        if self._busy:
            return
        if step.action_id == "test_destination":
            dlg = _DestDialog(self)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return
            host, port, do_https = dlg.values()
            if not host:
                QMessageBox.warning(self, "입력 필요", "호스트 또는 IP를 입력해 주세요.")
                return
            from app.dest_test import set_pending_destination

            set_pending_destination(host, port, do_https)

        if step.action_id == "monitor_vpn_connection":
            dlg = _MonitorDialog(self)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return
            seconds, interval = dlg.values()
            from app.vpn_monitor import set_monitor_options

            set_monitor_options(seconds, interval)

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
            # GUI-safe accessibility only (no PowerShell Authenticode).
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
        if impact or step.requires_confirm:
            body = impact or f"실행할까요?\n\n{step.title}"
            if impact:
                body = f"{step.title}\n\n작업 영향도\n{impact}\n\n계속할까요?"
            reply = QMessageBox.warning(
                self,
                "확인",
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
