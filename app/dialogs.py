"""Korean button labels for confirmation popups, without changing popup design."""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QObject
from PyQt6.QtWidgets import (
    QApplication,
    QDialogButtonBox,
    QInputDialog,
    QMessageBox,
    QPushButton,
)


def _question_labels(box: QMessageBox) -> tuple[str, str]:
    title = box.windowTitle()
    text = box.text()
    if title == "새로 시작":
        return "새로 시작", "취소"
    if title == "기술지원 자료 저장":
        return "저장", "취소"
    if title == "작업 진행 중":
        return "중지하고 닫기", "계속 진행"
    if "설치" in title and ("설치 파일" in text or title in ("VPN 프로그램 설치", "VPN 프로그램 다시 설치")):
        return "설치 시작", "취소"
    if title in ("실행 확인", "고위험 작업 확인", "확인") or "작업을 진행할까요" in text:
        if "설치" in title:
            return "설치 시작", "취소"
        return "복구 시작", "취소"
    return "확인", "취소"


class KoreanButtonFilter(QObject):
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Show:
            if isinstance(watched, QMessageBox):
                self._label_message_box(watched)
            elif isinstance(watched, QInputDialog):
                watched.setOkButtonText("확인")
                watched.setCancelButtonText("취소")
            elif isinstance(watched, QDialogButtonBox):
                self._label_button_box(watched)
        return False

    def _label_message_box(self, box: QMessageBox) -> None:
        accept, reject = _question_labels(box)
        for button in box.buttons():
            standard = box.standardButton(button)
            if standard == QMessageBox.StandardButton.Yes:
                button.setText(accept)
            elif standard == QMessageBox.StandardButton.No:
                button.setText(reject)
            elif standard == QMessageBox.StandardButton.Ok:
                button.setText("확인")
            elif standard == QMessageBox.StandardButton.Cancel:
                button.setText("취소")

    def _label_button_box(self, buttons: QDialogButtonBox) -> None:
        for button in buttons.buttons():
            if not isinstance(button, QPushButton):
                continue
            standard = buttons.standardButton(button)
            if standard == QDialogButtonBox.StandardButton.Cancel:
                button.setText("취소")
            elif standard == QDialogButtonBox.StandardButton.Ok and button.text() in ("OK", "&OK"):
                button.setText("확인")


_FILTER: KoreanButtonFilter | None = None


def install_korean_buttons(app: QApplication) -> None:
    global _FILTER
    if _FILTER is None:
        _FILTER = KoreanButtonFilter(app)
        app.installEventFilter(_FILTER)


def show_info(parent, title: str, text: str) -> None:
    QMessageBox.information(parent, title, text)
