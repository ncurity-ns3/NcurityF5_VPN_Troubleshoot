"""Capture STEP 6-1 fault-sim launcher + MainWindow chrome screenshots."""

from __future__ import annotations

import os
import sys
from pathlib import Path

if "QT_QPA_PLATFORM" not in os.environ:
    os.environ.setdefault("QT_QPA_PLATFORM", "windows")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUT = ROOT / "docs" / "screenshots" / "step6-1"
OUT.mkdir(parents=True, exist_ok=True)


def main() -> int:
    from PyQt6.QtGui import QIcon
    from PyQt6.QtWidgets import (
        QApplication,
        QComboBox,
        QHBoxLayout,
        QLabel,
        QMainWindow,
        QPushButton,
        QVBoxLayout,
        QWidget,
    )

    from app import APP_NAME
    from app.fault_sim.harness import _seed_user_info, scenario_catalog
    from app.fault_sim.runtime import (
        activate,
        deactivate,
        enable_process_guard,
        window_title_for_scenario,
    )
    from app.main_window import MainWindow
    from app.paths import resource_path
    from app.theme import apply_theme

    enable_process_guard()
    app = QApplication(sys.argv)
    app.setApplicationName(f"{APP_NAME} (모의 테스트)")
    apply_theme(app)
    icon_path = resource_path("branding", "app_icon.ico")
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    catalog = scenario_catalog()
    launcher = QMainWindow()
    launcher.setWindowTitle(window_title_for_scenario())
    root = QWidget()
    launcher.setCentralWidget(root)
    lay = QVBoxLayout(root)
    lay.addWidget(QLabel("개발 전용 장애 모의 실행기 — 실제 시스템 변경은 차단됩니다."))
    status = QLabel("시나리오: (없음)")
    lay.addWidget(status)
    combo = QComboBox()
    for row in catalog:
        combo.addItem(f"{row['title']} ({row['id']})", row["id"])
    # Select a representative fault scenario for the screenshot
    idx = next((i for i, r in enumerate(catalog) if r["id"] == "f5_service_stopped"), 0)
    combo.setCurrentIndex(idx)
    lay.addWidget(combo)
    row = QHBoxLayout()
    row.addWidget(QPushButton("시나리오 적용 + 앱 열기"))
    row.addWidget(QPushButton("모의 종료"))
    lay.addLayout(row)
    launcher.resize(720, 220)
    launcher.show()
    app.processEvents()
    launcher.grab().save(str(OUT / "01_fault_sim_launcher.png"))

    sid = str(combo.currentData())
    sc = activate(sid)
    _seed_user_info(sc.vpn_domain)
    title = window_title_for_scenario(sc.title)
    launcher.setWindowTitle(title)
    status.setText(f"시나리오: {sc.title} ({sc.id}) · 후킹=OK")
    app.processEvents()
    launcher.grab().save(str(OUT / "02_launcher_scenario_active.png"))

    main = MainWindow()
    main.setWindowTitle(title)
    main.statusBar().showMessage(f"모의 테스트 모드 · {sc.title} — 실제 시스템 변경 차단")
    main.resize(1100, 720)
    main.show()
    app.processEvents()
    main.grab().save(str(OUT / "03_mainwindow_mock_chrome.png"))

    main.close()
    launcher.close()
    deactivate(force=True)

    print(f"Saved screenshots to {OUT}")
    for p in sorted(OUT.glob("*.png")):
        print(f"  {p.name} ({p.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
