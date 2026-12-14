"""VPN troubleshooting wizard — info → symptom → diagnosis → resolution."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.pages.issue_hub import IssueHubPage
from app.pages.user_info_page import UserInfoPage
from app.pages.user_result import UserProgressPage, UserResultPage


class WizardStepBar(QWidget):
    STEPS = ("정보 입력", "증상 선택", "자동 진단", "문제 해결")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 8)
        lay.setSpacing(6)
        self._labels: list[QLabel] = []
        for i, name in enumerate(self.STEPS):
            if i:
                sep = QLabel("›")
                sep.setObjectName("muted")
                lay.addWidget(sep)
            lbl = QLabel(f"{i + 1}. {name}")
            lbl.setStyleSheet("font-size: 12px; font-weight: 600; color: #64748B;")
            self._labels.append(lbl)
            lay.addWidget(lbl)
        lay.addStretch(1)
        self.set_step(0)

    def set_step(self, index: int) -> None:
        for i, lbl in enumerate(self._labels):
            if i == index:
                lbl.setStyleSheet("font-size: 12px; font-weight: 700; color: #0260EA;")
            elif i < index:
                lbl.setStyleSheet("font-size: 12px; font-weight: 600; color: #1A7F37;")
            else:
                lbl.setStyleSheet("font-size: 12px; font-weight: 600; color: #64748B;")


class VpnWizardPage(QWidget):
    """Hosts the 4-step VPN problem-solving flow."""

    STEP_INFO = 0
    STEP_SYMPTOM = 1
    STEP_DIAG = 2
    STEP_FIX = 3

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 12)
        root.setSpacing(8)

        title = QLabel("VPN 문제 해결")
        title.setObjectName("PageTitle")
        root.addWidget(title)
        self.step_bar = WizardStepBar()
        root.addWidget(self.step_bar)

        self.stack = QStackedWidget()
        self.info_page = UserInfoPage()
        self.symptom_page = IssueHubPage()
        self.progress_page = UserProgressPage()
        self.result_page = UserResultPage()
        for w in (
            self.info_page,
            self.symptom_page,
            self.progress_page,
            self.result_page,
        ):
            self.stack.addWidget(w)
        root.addWidget(self.stack, stretch=1)

        self._step = self.STEP_INFO
        self.show_step(self.STEP_INFO)

    @property
    def current_step(self) -> int:
        return self._step

    def show_step(self, step: int) -> None:
        self._step = max(0, min(step, self.STEP_FIX))
        self.stack.setCurrentIndex(self._step)
        self.step_bar.set_step(self._step)

    def begin_new_session(self) -> None:
        """Always start at info confirmation; clear per-incident fields."""
        self.info_page.prepare_for_new_case()
        self.symptom_page.clear_selection()
        self.result_page.hide_post_recovery_outcome()
        self.show_step(self.STEP_INFO)

    def go_symptoms(self) -> None:
        self.show_step(self.STEP_SYMPTOM)

    def go_diagnosis(self) -> None:
        self.show_step(self.STEP_DIAG)

    def go_resolution(self) -> None:
        self.show_step(self.STEP_FIX)
