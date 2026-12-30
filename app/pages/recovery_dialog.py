"""Show the selected operation and its current VPN-specific cautions before recovery."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QDialog, QFrame, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from app.dialogs import caution_panel, popup_header
from app.user_symptoms import RecoveryActionSpec
from app.widgets import primary_button, secondary_button


class RecoveryDialog(QDialog):
    def __init__(self, parent: QWidget | None, spec: RecoveryActionSpec, caution: str) -> None:
        super().__init__(parent)
        installing = spec.needs_installer or spec.id == "install_root_certs"
        self.setWindowTitle("설치 확인" if installing else "복구 확인")
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setAccessibleName(spec.title)
        self.setAccessibleDescription("\n".join((spec.description, caution)))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(18)
        body = QWidget()
        content = QVBoxLayout(body)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(18)
        layout.addWidget(body)
        content.addLayout(popup_header(self, spec.title, spec.description))
        if caution:
            content.addWidget(caution_panel("진행 전 확인", caution.replace(". ", ".\n")))

        actions = QHBoxLayout()
        actions.setSpacing(10)
        actions.addStretch()
        self.cancel_button = secondary_button("취소")
        self.start_button = primary_button("설치 시작" if installing else "복구 시작")
        self.cancel_button.setMinimumWidth(84)
        self.start_button.setMinimumWidth(104)
        self.cancel_button.setStyleSheet("QPushButton:focus { border-color: #94A3B8; }")
        self.start_button.setStyleSheet("QPushButton:focus { border-color: #0032A0; }")
        self.cancel_button.clicked.connect(self.reject)
        self.start_button.clicked.connect(self.accept)
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.start_button)
        layout.addLayout(actions)

        # Cancel has the focus when the popup opens, so Enter cancels. After the user
        # moves to the start button with Tab, Enter starts, as in every other popup.
        self.cancel_button.setDefault(True)
        self.cancel_button.setFocus()
        screen = self.screen()
        width = min(480, screen.availableGeometry().width() - 40) if screen else 480
        self.setFixedWidth(max(300, width))
        self.ensurePolished()
        height = layout.totalHeightForWidth(self.width())
        if screen and height > screen.availableGeometry().height() - 56:
            # Leave room for native window borders, even with a large display scale.
            layout.removeWidget(body)
            layout.setContentsMargins(16, 14, 16, 14)
            layout.setSpacing(12)
            content.setSpacing(12)
            scroll = QScrollArea(self)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setWidget(body)
            body.setAutoFillBackground(False)
            scroll.viewport().setAutoFillBackground(False)
            layout.insertWidget(0, scroll, 1)
            height = screen.availableGeometry().height() - 56
        self.setFixedHeight(max(layout.minimumSize().height(), height))


def confirm_recovery(parent: QWidget, spec: RecoveryActionSpec, caution: str) -> bool:
    dialog = RecoveryDialog(parent, spec, caution)
    try:
        return dialog.exec() == QDialog.DialogCode.Accepted
    finally:
        dialog.deleteLater()
