"""Stop requests after the individual ZIP tool has completed.

Only temporary files and synthetic collectors are used. No live PC data is read.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from app import actions, collect_session
from app.worker import ActionWorker
from app.workflows import Step


class TestSupportPackLateCancel(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.out = root / "results"
        self.out.mkdir()
        self._patch(patch.dict(os.environ, {"LOCALAPPDATA": str(root / "local")}))
        self._patch(patch("app.paths.diagnosis_results_dir", return_value=self.out))
        self._patch(patch("app.user_info.is_session_case_confirmed", return_value=False))
        self._patch(patch("app.actions.os.startfile", create=True))
        self._patch(patch("app.vpn_monitor.request_monitor_cancel"))
        self._patch(patch("app.f5_log_parse.can_skip_optional_analysis", return_value=True))
        self.collectors = {}
        for name in (
            "collect_client_info", "collect_reliability", "collect_f5_components",
            "collect_endpoint_detail", "collect_browser_vpn_detail", "collect_security_status",
            "analyze_msi_failures", "collect_filtered_events", "collect_event_logs",
            "collect_f5_logs", "analyze_f5_logs",
        ):
            self.collectors[name] = self._patch(
                patch.object(actions, name, return_value=actions.ActionResult(True))
            )
        self.worker = ActionWorker()
        self.outcomes = []
        self.worker.finished_detail.connect(lambda ok, code: self.outcomes.append((ok, code)))
        self.job = Step("collect_support_pack", "진단 결과 ZIP 저장")
        self.work = None

    def _patch(self, patcher):
        item = patcher.start()
        self.addCleanup(patcher.stop)
        return item

    def _stop_on_return(self, _idx, _ok, _message):
        self.work = collect_session.session_work_dir()
        self.worker.request_cancel()

    def _run_with_late_stop(self, jobs=None):
        self.worker.step_finished.connect(self._stop_on_return)
        self.worker.run_steps(jobs or [self.job])
        self.assertIsNotNone(self.work)

    def _check_zip(self):
        packs = list(self.out.glob("*.zip"))
        self.assertEqual(len(packs), 1)
        with zipfile.ZipFile(packs[0]) as pack:
            self.assertIsNone(pack.testzip())
            data = json.loads(pack.read("00_Summary/diagnosis_result.json").decode("utf-8"))
        self.assertTrue(data["zip_saved_ok"])
        return data

    def test_verified_zip_keeps_success_and_normal_cleanup(self):
        self._run_with_late_stop()
        self.assertTrue(self._check_zip()["collection_ok"])
        self.assertEqual(self.outcomes, [(True, "ok")])
        self.assertFalse(self.work.exists())

    def test_partial_zip_is_not_reported_as_cancelled_or_complete(self):
        self.collectors["collect_reliability"].return_value = actions.ActionResult(False, status_code="failed")
        self._run_with_late_stop()
        self.assertFalse(self._check_zip()["collection_ok"])
        self.assertEqual(self.outcomes, [(False, "partial")])

    def test_failed_zip_keeps_source_material(self):
        self._patch(patch("app.collect_session.verify_zip_contents", return_value=(False, ["test"])))
        self._run_with_late_stop()
        self.assertEqual(self.outcomes, [(False, "failed")])
        self.assertTrue(self.work.exists())

    def test_real_cancellation_retains_materials(self):
        def stop_early(log):
            self.work = collect_session.session_work_dir()
            (self.work / "sample.txt").write_text("dummy", encoding="utf-8")
            self.worker.request_cancel()
            return actions.ActionResult(True)

        self.collectors["collect_client_info"].side_effect = stop_early
        self.worker.run_steps([self.job])
        self.assertEqual(self.outcomes, [(False, "cancelled")])
        self.assertTrue((self.work / "sample.txt").exists())
        self.assertFalse(list(self.out.glob("*.zip")))

    def test_late_stop_does_not_bypass_zip_revalidation(self):
        def damage_zip(_index, _ok, _message):
            for path in self.out.glob("*.zip"):
                path.write_bytes(b"test: invalid archive")

        self.worker.step_finished.connect(damage_zip)
        self._run_with_late_stop()
        self.assertTrue(self.work.exists())

    def test_remaining_batch_work_can_still_be_cancelled(self):
        with patch.dict(actions.ACTIONS, {"test_next": self.collectors["collect_f5_logs"]}):
            self._run_with_late_stop([self.job, Step("test_next", "test")])
        self.collectors["collect_f5_logs"].assert_not_called()
        self.assertEqual(self.outcomes, [(False, "cancelled")])
