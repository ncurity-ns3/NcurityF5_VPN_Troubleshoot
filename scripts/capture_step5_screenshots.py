"""Capture STEP 5 UI screenshots (offscreen-friendly when a display is available)."""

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
from app.main_window import MainWindow
from app.user_info import UserCaseInfo, save_user_info


def main() -> int:
    out = ROOT / "docs" / "step5_screenshots"
    out.mkdir(parents=True, exist_ok=True)

    app = QApplication.instance() or QApplication(sys.argv)
    save_user_info(
        UserCaseInfo(
            user_id="demo.user",
            issue_time="발생 시각 모름",
            vpn_domain="vpn.example.com",
            issue_time_unknown=True,
        )
    )

    win = MainWindow()
    win.resize(1100, 760)
    win.show()

    shots: list[tuple[str, callable]] = []

    def grab(name: str) -> None:
        pix = win.grab()
        path = out / f"{name}.png"
        pix.save(str(path))
        print(f"saved {path}")

    def go_home() -> None:
        win._goto("home")
        grab("01_home")

    def go_user_info() -> None:
        win._open_user_info_edit()
        grab("02_user_info_edit")
        win.user_info.set_flow_mode("troubleshoot")
        grab("03_user_info_troubleshoot")

    def go_issues() -> None:
        win._goto("issues")
        grab("04_vpn_issues")

    def go_progress() -> None:
        win.stack.setCurrentIndex(win._stack_index("symptom_progress"))
        win.user_progress.reset_for_run("로그인이 되지 않아요", indeterminate=False)
        win.user_progress.set_progress(2, 6, "dns_vpn")
        grab("05_diagnosis_progress")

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
        win.user_result.show_report(report)
        win.stack.setCurrentIndex(win._stack_index("symptom_result"))
        grab("06_diagnosis_result")
        win.user_result.show_post_recovery_outcome(reboot_needed=False)
        grab("07_post_recovery_outcome")

    def go_tools() -> None:
        win._goto("tools")
        grab("08_tools")

    def go_guide() -> None:
        win._goto("guide")
        grab("09_guide")

    sequence = [go_home, go_user_info, go_issues, go_progress, go_result, go_tools, go_guide]

    def step(i: int = 0) -> None:
        if i >= len(sequence):
            win.close()
            app.quit()
            return
        sequence[i]()
        QTimer.singleShot(80, lambda: step(i + 1))

    QTimer.singleShot(120, step)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
