"""One popup design for the whole app, with Korean button labels.

Callers keep using QMessageBox, so the answer, the default button and the Esc key
work as before. Only the look of the box changes when it opens.
"""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QObject, QSize, Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

ICON_SIZE = 40
TITLE_STYLE = "font-size: 18px; font-weight: bold;"
BODY_STYLE = "font-size: 13px; color: #475569;"
PANEL_STYLE = "background: #FFFAEE; border: 1px solid #F6E4B6; border-radius: 10px;"
PANEL_TEXT = "font-size: 13px; color: #51422B;"


def plain_label(text: str, style: str) -> QLabel:
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(text)
    label.setWordWrap(True)
    label.setStyleSheet(style)
    return label


def wrap_path(path: str) -> str:
    """Let a long path continue on the next line after each folder. For display only."""
    return path.replace("\\", "\\\u200b")


def _copied_here() -> bool:
    return QApplication.clipboard().ownsClipboard()


def _clean_copied_path() -> None:
    """A path copied from a popup must open in Explorer, so drop the invisible break marks."""
    clipboard = QApplication.clipboard()
    if _copied_here() and "\u200b" in clipboard.text():
        clipboard.setText(clipboard.text().replace("\u200b", ""))


def app_mark(widget: QWidget) -> QPixmap:
    """The app icon, drawn for the screen where the popup opens."""
    icon = widget.windowIcon()
    if icon.isNull():
        icon = QApplication.windowIcon()
    return icon.pixmap(QSize(ICON_SIZE, ICON_SIZE), _scale(widget)) if not icon.isNull() else QPixmap()


def _scale(widget: QWidget) -> float:
    screen = widget.screen()
    return screen.devicePixelRatio() if screen else 1.0


def popup_header(dialog: QWidget, title: str, description: str) -> QHBoxLayout:
    header = QHBoxLayout()
    header.setSpacing(14)
    mark = app_mark(dialog)
    if not mark.isNull():
        picture = QLabel()
        picture.setPixmap(mark)
        header.addWidget(picture, 0, Qt.AlignmentFlag.AlignTop)
    details = QVBoxLayout()
    details.setSpacing(5)
    details.addWidget(plain_label(title, TITLE_STYLE))
    details.addWidget(plain_label(description, BODY_STYLE))
    header.addLayout(details, 1)
    return header


def caution_panel(title: str, text: str) -> QFrame:
    from app.line_icons import LineIcon
    from app.theme import WARN

    panel = QFrame()
    panel.setObjectName("cautionPanel")
    panel.setStyleSheet(f"QFrame#cautionPanel {{ {PANEL_STYLE} }}")
    row = QHBoxLayout(panel)
    row.setContentsMargins(14, 12, 14, 13)
    row.setSpacing(9)
    row.addWidget(LineIcon("warning", 20, WARN), 0, Qt.AlignmentFlag.AlignTop)
    note = QVBoxLayout()
    note.setSpacing(4)
    note.addWidget(plain_label(title, "font-size: 13px; font-weight: bold; color: #92400E;"))
    note.addWidget(plain_label(text, PANEL_TEXT))
    row.addLayout(note, 1)
    return panel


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


def _heading_and_body(box: QMessageBox, asks: bool) -> tuple[str, str]:
    """Use the window title as the heading. A risk question names its task in the first line."""
    title, text = box.windowTitle(), box.text()
    first, gap, rest = text.partition("\n\n")
    if asks and gap and title in ("실행 확인", "고위험 작업 확인", "확인"):
        return first, rest
    return title, text


def _fit_body(box: QMessageBox, body: QLabel, extra: int) -> None:
    """Give the text enough width. QMessageBox would otherwise follow the short heading."""
    metrics = body.fontMetrics()
    text = body.text()
    natural = max((metrics.horizontalAdvance(line) for line in text.split("\n")), default=0) + 4
    parts = text.replace("\u200b", " ").split()
    word = max((metrics.horizontalAdvance(part) for part in parts), default=0) + 4
    screen = box.screen()
    room = screen.availableGeometry().size() if screen else None
    limit = min(640, room.width() - 160) if room else 640
    width = max(min(natural, 440), min(word, limit), 260)
    while room and width < limit:
        lines = metrics.boundingRect(0, 0, width, 100000, Qt.TextFlag.TextWordWrap, text).height()
        if lines < room.height() - 260:
            break
        width = min(limit, width + 60)
    body.setMinimumWidth(width + extra)


def _make_primary(button: QWidget) -> None:
    button.setProperty("role", "primary")
    style = button.style()
    if style is not None:  # the button may already have its look
        style.unpolish(button)
        style.polish(button)


def restyle_message_box(box: QMessageBox) -> None:
    from app.line_icons import status_pixmap

    kind = box.icon()
    if box.property("popupStyled") or kind == QMessageBox.Icon.NoIcon:
        return
    warning = kind in (QMessageBox.Icon.Warning, QMessageBox.Icon.Critical)
    asks = bool(box.standardButtons() & QMessageBox.StandardButton.Yes)
    accept, reject = _question_labels(box)
    box.setProperty("acceptText", accept)
    box.setProperty("rejectText", reject)
    box.setProperty("popupStyled", True)

    heading, text = _heading_and_body(box, asks)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(heading)
    box.setInformativeText(text)
    mark = app_mark(box) if asks else QPixmap()
    if mark.isNull():
        mark = status_pixmap("warning" if warning else "info", ICON_SIZE, _scale(box))
    box.setIconPixmap(mark)

    title = box.findChild(QLabel, "qt_msgbox_label")
    body = box.findChild(QLabel, "qt_msgbox_informativelabel")
    if title is not None:
        title.setStyleSheet(TITLE_STYLE)
    if body is not None:
        body.setTextFormat(Qt.TextFormat.PlainText)
        warns = asks and warning
        body.setStyleSheet(f"QLabel {{ {PANEL_STYLE} {PANEL_TEXT} }}" if warns else BODY_STYLE)
        body.setMargin(12 if warns else 0)
        body.ensurePolished()
        _fit_body(box, body, 28 if warns else 0)
    layout = box.layout()
    if layout is not None:
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setHorizontalSpacing(4)
        layout.setVerticalSpacing(10)
    for button in box.buttons():
        if box.buttonRole(button) in (QMessageBox.ButtonRole.YesRole, QMessageBox.ButtonRole.AcceptRole):
            _make_primary(button)


class KoreanButtonFilter(QObject):
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Polish:
            # Polish comes before the size is calculated, so the new text is measured.
            if isinstance(watched, QMessageBox):
                restyle_message_box(watched)
            elif isinstance(watched, QDialogButtonBox):
                self._mark_main_button(watched)
        elif event.type() == QEvent.Type.Show:
            if isinstance(watched, QMessageBox):
                self._label_message_box(watched)
            elif isinstance(watched, QInputDialog):
                watched.setOkButtonText("확인")
                watched.setCancelButtonText("취소")
            elif isinstance(watched, QDialogButtonBox):
                self._label_button_box(watched)
        return False

    def _mark_main_button(self, buttons: QDialogButtonBox) -> None:
        for button in buttons.buttons():
            if buttons.buttonRole(button) in (
                QDialogButtonBox.ButtonRole.YesRole,
                QDialogButtonBox.ButtonRole.AcceptRole,
            ):
                _make_primary(button)

    def _label_message_box(self, box: QMessageBox) -> None:
        accept, reject = box.property("acceptText"), box.property("rejectText")
        if not accept or not reject:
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
        app.clipboard().dataChanged.connect(_clean_copied_path)


def show_info(parent, title: str, text: str) -> None:
    QMessageBox.information(parent, title, text)
