"""User-reported case information form + auto-collected environment."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.user_info import UserCaseInfo, detect_auto_fields, get_user_info, set_user_info
from app.widgets import info_row, make_card, page_header, primary_button, secondary_button


class UserInfoPage(QWidget):
    saved = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(12)

        root.addWidget(
            page_header(
                "사용자 정보",
                "이슈별 조치·복구에 필요합니다. OS 등 확인 가능한 값은 자동으로 채웁니다.",
            )
        )
        root.addWidget(
            info_row(
                "VPN 접속 도메인은 DNS/HTTPS 점검에 사용됩니다. "
                "환경 분석·스냅샷·목적지 테스트 등 수집 도구는 미입력 상태에서도 실행할 수 있습니다."
            )
        )

        card = make_card()
        form_wrap = QVBoxLayout(card)
        form_wrap.setContentsMargins(16, 16, 16, 16)
        form = QFormLayout()
        form.setSpacing(10)

        self.edit_id = QLineEdit()
        self.edit_id.setPlaceholderText("예: hong.gildong")
        form.addRow("사용자 계정 (ID) *", self.edit_id)

        self.edit_time = QLineEdit()
        self.edit_time.setPlaceholderText("예: 2026-07-31 14:30")
        form.addRow("이슈 발생 시간 *", self.edit_time)

        self.edit_domain = QLineEdit()
        self.edit_domain.setPlaceholderText("예: vpn.company.com")
        form.addRow("VPN 접속 도메인 *", self.edit_domain)

        self.combo_mode = QComboBox()
        self.combo_mode.addItems(["", "Edge Client", "브라우저", "기타/모름"])
        form.addRow("VPN 접속 방식", self.combo_mode)

        self.edit_os = QLineEdit()
        self.edit_os.setReadOnly(True)
        form.addRow("OS 버전 (자동)", self.edit_os)

        self.combo_freq = QComboBox()
        self.combo_freq.addItems(["", "항상", "간헐적", "최초 발생"])
        form.addRow("문제 발생 빈도", self.combo_freq)

        self.combo_env = QComboBox()
        self.combo_env.addItems(["", "사내망", "자택", "외부망", "기타"])
        form.addRow("접속 환경", self.combo_env)

        self.edit_symptom = QPlainTextEdit()
        self.edit_symptom.setPlaceholderText("화면에 표시된 오류 문구, 재현 방법 등")
        self.edit_symptom.setFixedHeight(80)
        form.addRow("증상 / 오류 메시지", self.edit_symptom)

        self.edit_note = QPlainTextEdit()
        self.edit_note.setPlaceholderText("연락처 또는 기타 메모")
        self.edit_note.setFixedHeight(60)
        form.addRow("비고", self.edit_note)

        form_wrap.addLayout(form)
        root.addWidget(card)

        auto_card = make_card()
        al = QVBoxLayout(auto_card)
        al.setContentsMargins(16, 16, 16, 16)
        at = QLabel("자동 수집 정보")
        at.setObjectName("cardTitle")
        al.addWidget(at)
        self.auto_label = QLabel("")
        self.auto_label.setObjectName("muted")
        self.auto_label.setWordWrap(True)
        al.addWidget(self.auto_label)
        root.addWidget(auto_card)

        self.status = QLabel("")
        self.status.setObjectName("muted")
        root.addWidget(self.status)

        btn_save = primary_button("저장")
        btn_save.clicked.connect(self._save)
        btn_open = secondary_button("작업 폴더 열기")
        from app import actions

        btn_open.clicked.connect(lambda: actions.open_workdir(lambda _m: None))
        root.addWidget(btn_save)
        root.addWidget(btn_open)
        root.addStretch(1)

        self._refresh_auto()
        self._load_existing()

    def _refresh_auto(self) -> None:
        auto = detect_auto_fields()
        if not self.edit_os.text().strip():
            self.edit_os.setText(auto["os_note"])
        self.auto_label.setText(
            f"호스트: {auto['auto_hostname']}  ·  Windows 계정: {auto['auto_windows_user']}\n"
            f"관리자 실행: {auto['auto_elevated']}  ·  아키텍처: {auto['auto_arch']}"
        )

    def _load_existing(self) -> None:
        info = get_user_info()
        if not info.user_id and not info.issue_time:
            return
        self.edit_id.setText(info.user_id)
        self.edit_time.setText(info.issue_time)
        self.edit_domain.setText(info.vpn_domain)
        if info.os_note:
            self.edit_os.setText(info.os_note)
        if info.access_mode:
            idx = self.combo_mode.findText(info.access_mode)
            if idx >= 0:
                self.combo_mode.setCurrentIndex(idx)
        if info.frequency:
            idx = self.combo_freq.findText(info.frequency)
            if idx >= 0:
                self.combo_freq.setCurrentIndex(idx)
        if info.network_env:
            idx = self.combo_env.findText(info.network_env)
            if idx >= 0:
                self.combo_env.setCurrentIndex(idx)
        self.edit_symptom.setPlainText(info.symptom)
        self.edit_note.setPlainText(info.note)
        if info.saved_at:
            self.status.setText(f"마지막 저장: {info.saved_at}")

    def _save(self) -> None:
        info = UserCaseInfo(
            user_id=self.edit_id.text().strip(),
            issue_time=self.edit_time.text().strip(),
            vpn_domain=self.edit_domain.text().strip(),
            os_note=self.edit_os.text().strip(),
            symptom=self.edit_symptom.toPlainText().strip(),
            note=self.edit_note.toPlainText().strip(),
            access_mode=self.combo_mode.currentText().strip(),
            frequency=self.combo_freq.currentText().strip(),
            network_env=self.combo_env.currentText().strip(),
        )
        if not info.user_id:
            QMessageBox.warning(self, "입력 필요", "사용자 계정(ID)을 입력해 주세요.")
            self.edit_id.setFocus()
            return
        if not info.issue_time:
            QMessageBox.warning(
                self,
                "입력 필요",
                "이슈 발생 시간을 입력해 주세요.\n예: 2026-07-31 14:30",
            )
            self.edit_time.setFocus()
            return
        if not info.vpn_domain:
            QMessageBox.warning(self, "입력 필요", "VPN 접속 도메인을 입력해 주세요.")
            self.edit_domain.setFocus()
            return

        path = set_user_info(info)
        self.status.setText(f"저장 완료: {path}")
        self._refresh_auto()
        QMessageBox.information(self, "저장 완료", "사용자 정보를 저장했습니다.")
        self.saved.emit()
