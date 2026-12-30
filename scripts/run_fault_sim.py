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
    from app.fault_sim.harness import (
        run_all_scenarios,
        run_healthy_all_symptoms,
        run_scenario,
        summarize_results,
    )

    if run_all:
        results = run_all_scenarios(include_recovery=True)
        results.extend(run_healthy_all_symptoms())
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
    """Launch themed MainWindow under fault-sim with safe scenario lifecycle."""
    os.environ.pop("QT_QPA_PLATFORM", None)

    from PyQt6.QtGui import QIcon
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

    from app import APP_NAME
    from app.fault_sim.harness import scenario_catalog, _seed_user_info
    from app.fault_sim.runtime import (
        activate,
        clear_ui_guards,
        enable_process_guard,
        get_runtime,
        is_active,
        register_ui_guards,
        request_soft_deactivate,
        switch_scenario,
        window_title_for_scenario,
    )
    from app.fault_sim.scenarios import get_scenario
    from app.main_window import MainWindow
    from app.paths import resource_path
    from app.theme import apply_theme

    # Process-lifetime mutation guard (no admin elevation — unlike main.py)
    enable_process_guard()

    app = QApplication(sys.argv)
    app.setApplicationName(f"{APP_NAME} (모의 테스트)")
    apply_theme(app)

    icon_path = resource_path("branding", "app_icon.ico")
    if not icon_path.exists():
        icon_path = resource_path("branding", "app_icon.png")
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    catalog = scenario_catalog()

    class SimLauncher(QMainWindow):
        def __init__(self) -> None:
            super().__init__()
            self.setWindowTitle(window_title_for_scenario())
            self._main: MainWindow | None = None
            root = QWidget()
            self.setCentralWidget(root)
            lay = QVBoxLayout(root)
            lay.addWidget(QLabel("개발 전용 장애 모의 실행기 — 실제 시스템 변경은 차단됩니다."))
            lay.addWidget(
                QLabel("결과는 FaultSim 저장 경로에만 기록되며, 배포본 main.py와 별도 프로세스입니다.")
            )
            self.status_lbl = QLabel("시나리오: (없음)")
            self.status_lbl.setObjectName("muted")
            lay.addWidget(self.status_lbl)
            self.combo = QComboBox()
            for row in catalog:
                self.combo.addItem(f"{row['title']} ({row['id']})", row["id"])
            lay.addWidget(self.combo)
            row = QHBoxLayout()
            self.btn_open = QPushButton("시나리오 적용 + 앱 열기")
            self.btn_open.clicked.connect(self._open_or_switch)
            self.btn_stop = QPushButton("모의 종료")
            self.btn_stop.clicked.connect(self._stop)
            row.addWidget(self.btn_open)
            row.addWidget(self.btn_stop)
            lay.addLayout(row)
            self.resize(720, 220)
            register_ui_guards(
                busy_check=self._is_busy,
                main_open_check=self._is_main_open,
            )
            self._refresh_chrome()

        def _is_busy(self) -> bool:
            if self._main is None:
                return False
            try:
                return bool(self._main._is_any_job_running() or self._main._is_health_running())  # noqa: SLF001
            except Exception:  # noqa: BLE001
                return True

        def _is_main_open(self) -> bool:
            return self._main is not None and self._main.isVisible()

        def _refresh_chrome(self) -> None:
            rt = get_runtime()
            sc = get_scenario(rt.scenario_id) if rt.scenario_id else None
            title = window_title_for_scenario(sc.title if sc else "")
            self.setWindowTitle(title)
            if self._main is not None:
                self._main.setWindowTitle(title)
            if sc:
                self.status_lbl.setText(f"시나리오: {sc.title} ({sc.id}) · 후킹={'OK' if rt.hooks_ok else 'FAIL'}")
            else:
                guard = "프로세스 가드 유지 중" if rt.process_guard else "비활성"
                self.status_lbl.setText(f"시나리오: (없음) — {guard}")

        def _close_main_safe(self) -> bool:
            if self._main is None:
                return True
            if self._is_busy():
                QMessageBox.warning(
                    self,
                    "작업 진행 중",
                    "진단·복구·재점검 Worker가 진행 중입니다.\n"
                    "완료된 뒤에 시나리오 변경 또는 모의 종료를 해 주세요.",
                )
                return False
            win = self._main
            self._main = None
            win.close()
            win.deleteLater()
            return True

        def _open_or_switch(self) -> None:
            sid = str(self.combo.currentData())
            sc_meta = get_scenario(sid)
            if sc_meta is None:
                QMessageBox.warning(self, "오류", f"알 수 없는 시나리오: {sid}")
                return

            if self._is_busy():
                QMessageBox.warning(
                    self,
                    "작업 진행 중",
                    "작업이 진행 중이라 시나리오를 변경할 수 없습니다.",
                )
                return

            rt = get_runtime()
            changing = bool(rt.scenario_id and rt.scenario_id != sid)

            try:
                if changing or self._main is not None:
                    # New scenario → close previous MainWindow to avoid state bleed
                    if not self._close_main_safe():
                        return
                    switch_scenario(sid)
                else:
                    activate(sid, reset_state=True)
                _seed_user_info(sc_meta.vpn_domain)
            except Exception as exc:  # noqa: BLE001
                QMessageBox.warning(self, "활성화 실패", str(exc))
                return

            self._main = MainWindow()
            self._main.setWindowTitle(window_title_for_scenario(sc_meta.title))
            self._main.statusBar().showMessage(
                f"모의 테스트 모드 · {sc_meta.title} — 실제 시스템 변경 차단"
            )
            self._main.show()
            self._main.raise_()
            self._refresh_chrome()

        def _stop(self) -> None:
            if self._is_busy():
                QMessageBox.warning(
                    self,
                    "작업 진행 중",
                    "Worker가 진행 중이라 모의 종료를 할 수 없습니다.",
                )
                return
            if not self._close_main_safe():
                return
            ok, reason = request_soft_deactivate()
            if not ok:
                QMessageBox.warning(self, "모의 종료 불가", reason)
                return
            self._refresh_chrome()
            QMessageBox.information(
                self,
                "모의 종료",
                "시나리오 상태를 해제했습니다.\n"
                "이 프로세스가 살아있는 동안 실제 시스템 변경은 계속 차단됩니다.",
            )

        def closeEvent(self, event) -> None:  # noqa: N802
            if self._is_busy():
                QMessageBox.warning(
                    self,
                    "작업 진행 중",
                    "Worker가 끝날 때까지 종료할 수 없습니다.",
                )
                event.ignore()
                return
            if not self._close_main_safe():
                event.ignore()
                return
            request_soft_deactivate()
            clear_ui_guards()
            super().closeEvent(event)

    win = SimLauncher()
    win.show()
    code = app.exec()
    clear_ui_guards()
    return code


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
