#!/usr/bin/env python3
"""Development-only fault simulation entry point (STEP 6-1).

Not included in customer deployments. Runs the real diagnosis / recovery
engines against mocked OS-query layers.

Usage:
  python scripts/run_fault_sim.py --list
  python scripts/run_fault_sim.py --all
  python scripts/run_fault_sim.py --scenario healthy_pc
  python scripts/run_fault_sim.py --ui
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _cmd_list() -> int:
    from app.fault_sim.harness import scenario_catalog

    for row in scenario_catalog():
        print(f"{row['id']:32}  [{row['symptom']}]  {row['title']}")
        print(f"  {row['description']}")
    return 0


def _cmd_run(scenario_id: str | None, run_all: bool) -> int:
    from app.fault_sim.harness import run_all_scenarios, run_scenario, summarize_results

    if run_all:
        results = run_all_scenarios(include_recovery=True)
    else:
        assert scenario_id
        results = [run_scenario(scenario_id, include_recovery=True)]

    summary = summarize_results(results)
    for r in results:
        mark = "PASS" if r.ok else "FAIL"
        print(f"[{mark}] {r.scenario_id} — {r.title}")
        print(f"       checks={r.check_status}")
        print(f"       recommend={r.recommended}")
        if r.recovery_status:
            print(f"       recovery={r.recovery_status} post={r.post_check_status}")
        if r.errors:
            for e in r.errors:
                print(f"       ! {e}")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["failed"] == 0 else 1


def _cmd_ui() -> int:
    """Minimal Qt picker that launches the main window under a chosen scenario."""
    os.environ.pop("QT_QPA_PLATFORM", None)
    from PyQt6.QtWidgets import (
        QApplication,
        QComboBox,
        QHBoxLayout,
        QLabel,
        QMainWindow,
        QMessageBox,
        QPushButton,
        QVBoxLayout,
        QWidget,
    )

    from app.fault_sim.harness import scenario_catalog
    from app.fault_sim.runtime import activate, deactivate, is_active
    from app.main_window import MainWindow

    app = QApplication(sys.argv)
    catalog = scenario_catalog()

    class SimLauncher(QMainWindow):
        def __init__(self) -> None:
            super().__init__()
            self.setWindowTitle("F5 VPN Fault Sim (개발 전용)")
            self._main: MainWindow | None = None
            root = QWidget()
            self.setCentralWidget(root)
            lay = QVBoxLayout(root)
            lay.addWidget(QLabel("장애 모의 시나리오를 선택한 뒤 문제 해결 화면을 엽니다."))
            lay.addWidget(
                QLabel("실제 시스템 변경은 차단됩니다. 결과는 FaultSim 저장 경로에만 기록됩니다.")
            )
            self.combo = QComboBox()
            for row in catalog:
                self.combo.addItem(f"{row['title']} ({row['id']})", row["id"])
            lay.addWidget(self.combo)
            row = QHBoxLayout()
            start = QPushButton("시나리오 활성화 + 앱 열기")
            start.clicked.connect(self._open)
            stop = QPushButton("모의 종료")
            stop.clicked.connect(self._stop)
            row.addWidget(start)
            row.addWidget(stop)
            lay.addLayout(row)
            self.resize(640, 200)

        def _open(self) -> None:
            sid = self.combo.currentData()
            try:
                activate(str(sid))
            except Exception as exc:  # noqa: BLE001
                QMessageBox.warning(self, "활성화 실패", str(exc))
                return
            if self._main is None:
                self._main = MainWindow()
            self._main.show()
            self._main.raise_()

        def _stop(self) -> None:
            deactivate()
            QMessageBox.information(self, "모의 종료", "fault_sim 비활성화됨.")

        def closeEvent(self, event) -> None:  # noqa: N802
            if is_active():
                deactivate()
            super().closeEvent(event)

    win = SimLauncher()
    win.show()
    return app.exec()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="F5 VPN fault simulation (dev only)")
    parser.add_argument("--list", action="store_true", help="List scenarios")
    parser.add_argument("--all", action="store_true", help="Run all scenarios")
    parser.add_argument("--scenario", type=str, default="", help="Run one scenario id")
    parser.add_argument("--ui", action="store_true", help="Open dev UI launcher")
    args = parser.parse_args(argv)

    if args.list:
        return _cmd_list()
    if args.ui:
        return _cmd_ui()
    if args.all or args.scenario:
        return _cmd_run(args.scenario or None, run_all=bool(args.all))
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
