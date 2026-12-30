"""Capture STEP 5-11 basic-info + datetime wheel screenshots."""

from __future__ import annotations

import os
import sys
from pathlib import Path

if "QT_QPA_PLATFORM" not in os.environ:
    os.environ.setdefault("QT_QPA_PLATFORM", "windows")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUT = ROOT / "docs" / "screenshots" / "step5-11"
OUT.mkdir(parents=True, exist_ok=True)


def main() -> None:
    from PyQt6.QtCore import QDate, QDateTime, QTime
    from PyQt6.QtWidgets import QApplication

    from app.pages.user_info_page import UserInfoPage
    from app.theme import apply_theme

    app = QApplication.instance() or QApplication(sys.argv)
    apply_theme(app)

    page = UserInfoPage()
    page.setWindowTitle("STEP 5-11 UserInfo")
    page.resize(820, 780)
    page.issue_datetime.setDateTime(QDateTime(QDate(2026, 12, 15), QTime(13, 25)))
    page.show()
    app.processEvents()
    page.grab().save(str(OUT / "01_user_info_page.png"))

    page.issue_datetime._toggle_popup()
    app.processEvents()
    pop = page.issue_datetime._popup
    if pop.isVisible():
        pop.grab().save(str(OUT / "02_datetime_wheel_popup.png"))
        pop.cancel()

    print(f"Saved screenshots to {OUT}")
    for p in sorted(OUT.glob("*.png")):
        print(f"  {p.name} ({p.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
