"""Installer file picker for remove/reinstall and launch actions.

Must stay GUI-thread safe: no PowerShell / long subprocess calls.
Listing uses Path.stat (+ optional Win32 FileVersion). Authenticode is not queried here.
"""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from app.dialogs import popup_header
from app.edge_install import (
    InstallerCandidate,
    _candidate_from_path,
    installer_search_dir,
    list_installer_candidates,
    verify_installer_file,
)
from app.reinstall_debug import dbg
from app.widgets import secondary_button


def _candidate_label(c: InstallerCandidate) -> str:
    lines = [
        c.path.name,
        f"경로: {c.path}",
        f"크기: {c.display_size}  ·  수정: {c.display_mtime}",
    ]
    if c.version:
        lines.append(f"버전: {c.version}")
    return "\n".join(lines)


class InstallerSelectDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        candidates: list[InstallerCandidate] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("VPN 프로그램 설치 파일 선택")
        self.setMinimumWidth(560)
        self.setMinimumHeight(360)
        self._selected: Path | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(12)
        layout.addLayout(
            popup_header(
                self,
                "VPN 프로그램 설치 파일 선택",
                "회사에서 받은 VPN 설치 파일인지 확인해 주세요. "
                "서명이 없는 파일은 미리 승인된 파일만 사용할 수 있어요.",
            )
        )
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)

        self.list = QListWidget()
        self.list.setSpacing(4)
        self.list.itemDoubleClicked.connect(self._accept_current)
        layout.addWidget(self.list, stretch=1)

        row = QHBoxLayout()
        self.browse_btn = secondary_button("찾아보기…")
        self.browse_btn.clicked.connect(self._browse)
        row.addWidget(self.browse_btn)
        row.addStretch(1)
        layout.addLayout(row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._accept_current)
        buttons.rejected.connect(self.reject)
        self._ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if self._ok_btn:
            self._ok_btn.setText("이 파일 사용")
        layout.addWidget(buttons)

        if candidates is None:
            # Fast list: size/mtime via stat; Win32 version only (no PowerShell).
            candidates = list_installer_candidates(with_version=True)
        self.set_candidates(candidates)

    def set_candidates(self, candidates: list[InstallerCandidate]) -> None:
        self.list.clear()
        folder = installer_search_dir()
        if not candidates:
            self.hint.setText(
                f"프로그램 폴더({folder})에서 설치 파일을 찾지 못했어요.\n"
                "「찾아보기」를 눌러 회사에서 받은 VPN 설치 파일을 선택해 주세요."
            )
        elif len(candidates) == 1:
            self.hint.setText(
                "설치 파일이 1개 있어요. 회사에서 받은 파일인지 확인한 뒤 「이 파일 사용」을 눌러 주세요. 다른 파일을 쓰려면 「찾아보기」를 눌러 주세요."
            )
        else:
            self.hint.setText(
                f"설치 파일이 {len(candidates)}개 있어요. 사용할 파일을 선택한 뒤 「이 파일 사용」을 눌러 주세요.\n"
                "회사에서 안내한 파일을 선택해 주세요."
            )
        for c in candidates:
            item = QListWidgetItem(_candidate_label(c))
            item.setData(Qt.ItemDataRole.UserRole, str(c.path))
            self.list.addItem(item)
        if self.list.count() > 0:
            self.list.setCurrentRow(0)

    def _browse(self) -> None:
        start = str(installer_search_dir())
        dbg("file_dialog_open", f"browse start={start}")
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            "VPN 프로그램 설치 파일 선택",
            start,
            "Installer (*.exe *.msi);;Executable (*.exe);;Windows Installer (*.msi);;All (*.*)",
        )
        dbg("file_dialog_close", f"browse selected={path_str or '(cancel)'}")
        if not path_str:
            return
        path = Path(path_str)
        verified = verify_installer_file(path, include_signature_info=False)
        if not verified.ok:
            QMessageBox.warning(
                self,
                "설치 파일",
                verified.reason or "선택한 파일을 열 수 없어요. 다른 파일을 선택해 주세요.",
            )
            return
        cand = _candidate_from_path(path, with_version=True)
        if cand is None:
            QMessageBox.warning(self, "설치 파일", "선택한 파일은 설치 파일로 사용할 수 없어요. 다른 파일을 선택해 주세요.")
            return
        self.set_candidates([cand])
        self.hint.setText("찾아보기로 선택한 파일이에요. 계속하려면 「이 파일 사용」을 눌러 주세요.")

    def _accept_current(self) -> None:
        item = self.list.currentItem()
        if item is None:
            if self.list.count() == 0:
                QMessageBox.information(
                    self,
                    "설치 파일",
                    "설치 파일을 선택해 주세요. 「찾아보기」에서 파일을 찾을 수 있어요.",
                )
            return
        raw = item.data(Qt.ItemDataRole.UserRole)
        if not raw:
            return
        path = Path(str(raw))
        verified = verify_installer_file(path, include_signature_info=False)
        if not verified.ok:
            QMessageBox.warning(
                self,
                "설치 파일",
                verified.reason or "선택한 파일을 열 수 없어요. 다른 파일을 선택해 주세요.",
            )
            return
        self._selected = path
        self.accept()

    def selected_path(self) -> Path | None:
        return self._selected


def prompt_select_installer(parent: QWidget | None = None) -> Path | None:
    """
    Selection rules (GUI thread only — no long waits):
    - 0 candidates → file dialog then confirm
    - 1 candidate → confirm default selection
    - 2+ → choose from list
    Cancel returns None (caller must abort work).
    """
    dbg("prompt_select_start")
    # Stat + optional Win32 version only — never PowerShell Authenticode here.
    candidates = list_installer_candidates(with_version=True)
    if not candidates:
        start = str(installer_search_dir())
        dbg("file_dialog_open", f"zero_candidates start={start}")
        path_str, _ = QFileDialog.getOpenFileName(
            parent,
            "VPN 프로그램 설치 파일 선택",
            start,
            "Installer (*.exe *.msi);;Executable (*.exe);;Windows Installer (*.msi);;All (*.*)",
        )
        dbg("file_dialog_close", f"zero_candidates selected={path_str or '(cancel)'}")
        if not path_str:
            dbg("prompt_select_cancel", "zero_candidates_browse")
            return None
        path = Path(path_str)
        verified = verify_installer_file(path, include_signature_info=False)
        if not verified.ok:
            QMessageBox.warning(
                parent,
                "설치 파일",
                verified.reason or "선택한 파일을 열 수 없어요. 다른 파일을 선택해 주세요.",
            )
            dbg("prompt_select_fail", verified.reason or "inaccessible")
            return None
        dlg = InstallerSelectDialog(parent, candidates=[])
        cand = _candidate_from_path(path, with_version=True)
        if cand is None:
            dbg("prompt_select_fail", "candidate_build_failed")
            return None
        dlg.set_candidates([cand])
        dlg.hint.setText(
            "회사에서 받은 VPN 설치 파일인지 확인한 뒤 「이 파일 사용」을 눌러 주세요."
        )
        dbg("select_dialog_open", "confirm_browsed")
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        dbg("select_dialog_close", f"accepted={accepted}")
        if not accepted:
            dbg("prompt_select_cancel", "confirm_browsed")
            return None
        selected = dlg.selected_path()
        dbg("prompt_select_done", f"path={selected}")
        return selected

    dbg("select_dialog_open", f"candidates={len(candidates)}")
    dlg = InstallerSelectDialog(parent, candidates=candidates)
    accepted = dlg.exec() == QDialog.DialogCode.Accepted
    dbg("select_dialog_close", f"accepted={accepted}")
    if not accepted:
        dbg("prompt_select_cancel", "list_dialog")
        return None
    selected = dlg.selected_path()
    dbg("prompt_select_done", f"path={selected}")
    return selected
