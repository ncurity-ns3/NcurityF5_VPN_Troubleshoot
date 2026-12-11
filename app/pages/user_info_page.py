"""User information page — collected once, validated, and shared across diagnostics & reports."""

from __future__ import annotations

from PyQt6.QtCore import QDateTime, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.user_info import (
    ISSUE_TIME_UNKNOWN,
    UserCaseInfo,
    get_user_info,
    save_user_info,
)


class UserInfoPage(QWidget):
    saved = pyqtSignal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)

        body = QWidget()
        scroll.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(24, 20, 24, 24)
        layout.setSpacing(14)

        title = QLabel("사용자 정보 입력")
        title.setObjectName("PageTitle")
        layout.addWidget(title)

        sub = QLabel(
            "진단·이벤트 시간 필터·지원 요청 요약에 함께 기록됩니다. "
            "필수 항목은 형식 검증을 통과해야 완료로 인정됩니다."
        )
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        layout.addWidget(sub)

        card = QFrame()
        card.setObjectName("Card")
        form = QFormLayout(card)
        form.setSpacing(12)
        form.setContentsMargins(18, 18, 18, 18)

        self.user_id = QLineEdit()
        self.user_id.setPlaceholderText("예: hong.gildong 또는 2024001")
        form.addRow("사용자 ID / 사번 *", self.user_id)

        # Date/time picker + "발생 시각 모름" checkbox
        time_row = QWidget()
        time_lay = QHBoxLayout(time_row)
        time_lay.setContentsMargins(0, 0, 0, 0)
        time_lay.setSpacing(10)

        self.issue_time_edit = QDateTimeEdit()
        self.issue_time_edit.setCalendarPopup(True)
        self.issue_time_edit.setDisplayFormat("yyyy-MM-dd HH:mm")
        self.issue_time_edit.setDateTime(QDateTime.currentDateTime())
        time_lay.addWidget(self.issue_time_edit, 1)

        self.unknown_time_chk = QCheckBox(ISSUE_TIME_UNKNOWN)
        self.unknown_time_chk.toggled.connect(self._on_unknown_toggled)
        time_lay.addWidget(self.unknown_time_chk)
        form.addRow("이슈 발생 시각 *", time_row)

        self.vpn_domain = QLineEdit()
        self.vpn_domain.setPlaceholderText("예: vpn.company.co.kr 또는 203.0.113.10")
        form.addRow("VPN 접속 도메인/IP *", self.vpn_domain)

        self.network_env = QComboBox()
        self.network_env.addItems(["", "재택(가정용 인터넷)", "사내(Wi-Fi/유선)", "모바일 테더링", "외부 공용망", "기타"])
        form.addRow("네트워크 환경", self.network_env)

        self.symptom = QLineEdit()
        self.symptom.setPlaceholderText("예: VPN 로그인 후 사내 웹 접속 불가")
        form.addRow("발생 증상 (간단히)", self.symptom)

        self.error_text = QTextEdit()
        self.error_text.setPlaceholderText("화면에 표시된 오류 메시지나 코드를 붙여 넣어 주세요 (선택)")
        self.error_text.setFixedHeight(88)
        form.addRow("오류 메시지 (선택)", self.error_text)

        layout.addWidget(card)

        btn_row = QHBoxLayout()
        self.save_btn = QPushButton("저장")
        self.save_btn.setObjectName("PrimaryBtn")
        self.save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(self.save_btn)

        self.status_lbl = QLabel("")
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setStyleSheet("color: #6B7280;")
        btn_row.addWidget(self.status_lbl, 1)
        layout.addLayout(btn_row)
        layout.addStretch(1)

        self._load_existing()

    def _on_unknown_toggled(self, checked: bool) -> None:
        self.issue_time_edit.setEnabled(not checked)

    def _load_existing(self) -> None:
        info = get_user_info()
        self.user_id.setText(info.user_id)
        if info.is_issue_time_unknown():
            self.unknown_time_chk.setChecked(True)
            self.issue_time_edit.setEnabled(False)
        elif info.issue_time.strip():
            dt = QDateTime.fromString(info.issue_time.strip(), "yyyy-MM-dd HH:mm")
            if not dt.isValid():
                dt = QDateTime.fromString(info.issue_time.strip(), "yyyy-MM-dd HH:mm:ss")
            if dt.isValid():
                self.issue_time_edit.setDateTime(dt)
            self.unknown_time_chk.setChecked(False)
            self.issue_time_edit.setEnabled(True)
        else:
            self.issue_time_edit.setDateTime(QDateTime.currentDateTime())
            self.unknown_time_chk.setChecked(False)
            self.issue_time_edit.setEnabled(True)

        self.vpn_domain.setText(info.vpn_domain)
        idx = self.network_env.findText(info.network_env)
        if idx >= 0:
            self.network_env.setCurrentIndex(idx)
        self.symptom.setText(info.symptom)
        self.error_text.setPlainText(info.error_text)

    def _on_save(self) -> None:
        unknown_t = self.unknown_time_chk.isChecked()
        issue_time_str = (
            ISSUE_TIME_UNKNOWN
            if unknown_t
            else self.issue_time_edit.dateTime().toString("yyyy-MM-dd HH:mm")
        )
        info = UserCaseInfo(
            user_id=self.user_id.text().strip(),
            issue_time=issue_time_str,
            vpn_domain=self.vpn_domain.text().strip(),
            symptom=self.symptom.text().strip(),
            error_text=self.error_text.toPlainText().strip(),
            network_env=self.network_env.currentText().strip(),
            issue_time_unknown=unknown_t,
        )
        errs = info.validation_errors()
        _jp, tp = save_user_info(info)
        if errs:
            self.status_lbl.setStyleSheet("color: #DC2626;")
            self.status_lbl.setText("형식 확인 필요: " + " / ".join(errs))
        else:
            self.status_lbl.setStyleSheet("color: #059669;")
            self.status_lbl.setText(f"저장 및 검증 완료: {tp.name}")
        self.saved.emit(info)
