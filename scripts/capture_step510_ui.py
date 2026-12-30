"""Capture STEP 5-10 basic-info UI screenshots (offscreen-capable)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Prefer a real display when available; fall back to offscreen.
if "QT_QPA_PLATFORM" not in os.environ:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUT = ROOT / "docs" / "screenshots" / "step5-10"
OUT.mkdir(parents=True, exist_ok=True)


def main() -> None:
    from PyQt6.QtWidgets import QApplication, QVBoxLayout, QWidget

    from app.form_controls import StyledComboBox
    from app.pages.user_info_page import UserInfoPage, _NETWORK_ENV_OPTIONS, _NETWORK_ENV_PLACEHOLDER
    from app.theme import apply_theme

    app = QApplication.instance() or QApplication(sys.argv)
    apply_theme(app)

    page = UserInfoPage()
    page.setWindowTitle("STEP 5-10 UserInfo (legacy capture)")
    page.resize(820, 780)
    page.show()
    app.processEvents()
    page.grab().save(str(OUT / "01_user_info_page.png"))

    host3 = QWidget()
    lay3 = QVBoxLayout(host3)
    combo = StyledComboBox()
    for opt in _NETWORK_ENV_OPTIONS:
        combo.addItem(opt, opt)
    combo.set_placeholder(_NETWORK_ENV_PLACEHOLDER)
    combo.setCurrentIndex(-1)
    lay3.addWidget(combo)
    host3.resize(420, 80)
    host3.show()
    app.processEvents()
    combo._toggle_popup()
    app.processEvents()
    if combo._popup.isVisible():
        combo._popup.grab().save(str(OUT / "05_network_env_popup.png"))
        combo._popup.hide()

    print(f"Saved screenshots to {OUT}")
    for p in sorted(OUT.glob("*.png")):
        print(f"  {p.name} ({p.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
