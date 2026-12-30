"""Capture STEP 5-2 UI screenshots without touching real user data."""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

from app.diagnose import CheckResult, DiagnosisReport
from tests.support_paths import isolated_f5_paths


def main() -> int:
    out = ROOT / "docs" / "step5_screenshots"
    out.mkdir(parents=True, exist_ok=True)

    app = QApplication.instance() or QApplication(sys.argv)

    with isolated_f5_paths() as iso:
        from app.user_info import UserCaseInfo, clear_user_info_cache, save_user_info
        from app.main_window import MainWindow

        clear_user_info_cache()
        # Leave blank for first-run home/info shots; set later for symptom flow
        save_user_info(UserCaseInfo())
        clear_user_info_cache()

        win = MainWindow()
        win.resize(1100, 760)
        win.show()

        def grab(name: str) -> None:
            pix = win.grab()
            path = out / f"{name}.png"
            pix.save(str(path))
            print(f"saved {path}")

        def go_home() -> None:
            win._goto("home")
            grab("01_home")

        def go_info() -> None:
            win._enter_vpn_solve()
            grab("02_wizard_info")

        def go_symptoms() -> None:
            save_user_info(
                UserCaseInfo(
                    user_id="shot.user",
                    vpn_domain="vpn.example.local",
                    issue_time="발생 시각 모름",
                    issue_time_unknown=True,
                )
            )
            clear_user_info_cache()
            win.wizard.go_symptoms()
            grab("03_wizard_symptoms")

        def go_progress() -> None:
            win.wizard.go_diagnosis()
            win.user_progress.reset_for_run("로그인이 되지 않아요", indeterminate=False)
            win.user_progress.set_progress(2, 6, "dns_vpn")
            grab("04_wizard_progress")

        def go_result() -> None:
            report = DiagnosisReport(
                symptom_id="auth_fail",
                symptom_title="로그인이 되지 않아요",
                started_at="2026-01-01 10:00:00",
                finished_at="2026-01-01 10:01:00",
                results=[
                    CheckResult("dns_vpn", "VPN DNS", "ok", "정상", ""),
                    CheckResult("https_vpn", "VPN HTTPS", "suspect", "응답 지연", "timeout"),
                    CheckResult("auth_failure_hint", "인증 안내", "info", "계정·OTP를 확인해 주세요.", ""),
                ],
            )
            win.user_result.show_report(report, show_outcome=True)
            win.wizard.go_resolution()
            grab("05_wizard_result")

        def go_tools() -> None:
            win._goto("tools")
            grab("06_tools_tabs")

        def go_guide() -> None:
            win._goto("guide")
            grab("07_guide")

        sequence = [go_home, go_info, go_symptoms, go_progress, go_result, go_tools, go_guide]

        def step(i: int = 0) -> None:
            if i >= len(sequence):
                win.close()
                app.quit()
                return
            sequence[i]()
            QTimer.singleShot(80, lambda: step(i + 1))

        QTimer.singleShot(120, step)
        code = app.exec()
        # Ensure isolation temp cleaned after Qt loop
        _ = iso
        return code


if __name__ == "__main__":
    raise SystemExit(main())
