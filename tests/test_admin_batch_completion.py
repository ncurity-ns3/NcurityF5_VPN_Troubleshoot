"""Cancellation at the end of the selectable tools batch. All sources are synthetic."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app import actions, collect_session
from app.admin_checks import ADMIN_ITEMS
from app.main_window import MainWindow, _AdminMixedWorker


class TestAdminBatchCompletion(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.out = root / "out"
        self.out.mkdir()
        self._use(patch.dict(os.environ, {"LOCALAPPDATA": str(root / "local")}))
        self._use(patch("app.paths.diagnosis_results_dir", return_value=self.out))
        self._use(patch("app.user_info.is_session_case_confirmed", return_value=False))
        self._use(patch("app.actions.os.startfile", create=True))
        self._use(patch("app.f5_log_parse.can_skip_optional_analysis", return_value=True))
        self.sources = {}
        for name in (
            "collect_client_info", "collect_reliability", "collect_f5_components",
            "collect_endpoint_detail", "collect_browser_vpn_detail", "collect_security_status",
            "analyze_msi_failures", "collect_filtered_events", "collect_event_logs",
            "collect_f5_logs", "analyze_f5_logs",
        ):
            self.sources[name] = self._use(patch.object(actions, name, return_value=actions.ActionResult(True)))
        self.recheck = Mock(return_value=actions.ActionResult(True))
        self._use(patch.dict(actions.ACTIONS, {"check_client_health": self.recheck}))
        self.worker = _AdminMixedWorker()
        self.work = None
        self.done = []
        self.worker.finished.connect(self.done.append)
        self.by_id = {item.id: item for item in ADMIN_ITEMS}

    def _use(self, patcher):
        obj = patcher.start()
        self.addCleanup(patcher.stop)
        return obj

    def _stop_after_pack(self, extra=False):
        collect = actions.collect_support_pack

        def stop(*args, **kwargs):
            result = collect(*args, **kwargs)
            self.work = collect_session.session_work_dir()
            if extra:
                (self.work / "later.txt").write_text("test", encoding="utf-8")
            self.worker.request_cancel()
            return result

        self._use(patch.object(actions, "collect_support_pack", side_effect=stop))

    def _run_batch(self, *item_ids, late_click=False):
        self.worker.run([self.by_id[key] for key in item_ids])
        self.assertEqual(len(self.done), 1)
        if late_click:
            self.worker.request_cancel()
        log = []
        window = SimpleNamespace(_admin_worker=self.worker, tools=SimpleNamespace(append_log=log.append))
        MainWindow._on_admin_mixed_done(window, self.done[0])
        self.assertEqual(len(log), 1)
        return log[0]

    def _zip(self):
        archives = list(self.out.glob("*.zip"))
        self.assertEqual(len(archives), 1)
        with zipfile.ZipFile(archives[0]) as pack:
            self.assertIsNone(pack.testzip())
            info = json.loads(pack.read("00_Summary/diagnosis_result.json").decode("utf-8"))
        self.assertTrue(info["zip_saved_ok"])
        return info

    def test_stop_after_last_zip_cannot_undo_success(self):
        self._stop_after_pack()
        final = self._run_batch("a_pack")
        self.assertTrue(self._zip()["collection_ok"])
        self.assertTrue(self.done[0])
        self.assertFalse(self.work.exists())
        self.assertIn("[진단 완료]", final)

    def test_stop_after_partial_cannot_hide_missing_data(self):
        self.sources["collect_reliability"].return_value = actions.ActionResult(False, status_code="failed")
        self._stop_after_pack()
        final = self._run_batch("a_pack")
        self.assertFalse(self._zip()["collection_ok"])
        self.assertFalse(self.done[0])
        self.assertIn("부분 완료", final)

    def test_verification_failure_keeps_work_and_failure(self):
        self._use(patch("app.collect_session.verify_zip_contents", return_value=(False, ["test"])))
        self._stop_after_pack()
        final = self._run_batch("a_pack")
        self.assertTrue(self.work.exists())
        self.assertFalse(self.done[0])
        self.assertIn("부분 완료", final)

    def test_late_stop_still_protects_files_added_after_zip(self):
        self._stop_after_pack(extra=True)
        final = self._run_batch("a_pack")
        self._zip()
        self.assertTrue((self.work / "later.txt").is_file())
        self.assertIn("[진단 완료]", final)

    def test_stop_skips_remaining_health_check_and_keeps_zip(self):
        self._stop_after_pack()
        final = self._run_batch("a_pack", "a_recheck")
        self._zip()
        self.recheck.assert_not_called()
        self.assertTrue(self.work.exists())
        self.assertFalse(self.done[0])
        self.assertIn("진단 중지", final)

    def test_real_stop_during_pack_keeps_work(self):
        def cancel(log):
            self.work = collect_session.session_work_dir()
            (self.work / "sample.txt").write_text("test", encoding="utf-8")
            self.worker.request_cancel()
            return actions.ActionResult(True)

        self.sources["collect_client_info"].side_effect = cancel
        final = self._run_batch("a_pack")
        self.assertTrue((self.work / "sample.txt").exists())
        self.assertFalse(list(self.out.glob("*.zip")))
        self.assertFalse(self.done[0])
        self.assertIn("진단 중지", final)

    def test_click_between_finished_and_gui_delivery(self):
        final = self._run_batch("a_recheck", late_click=True)
        self.assertTrue(self.done[0])
        self.assertIn("[진단 완료]", final)

    def test_zip_then_completed_last_check_is_not_cancelled(self):
        def finish(log):
            self.work = collect_session.session_work_dir()
            self.worker.request_cancel()
            return actions.ActionResult(True)

        self.recheck.side_effect = finish
        final = self._run_batch("a_pack", "a_recheck")
        self._zip()
        self.assertFalse(self.work.exists())
        self.assertIn("[진단 완료]", final)

    def test_stop_before_first_item_skips_everything(self):
        self.worker.request_cancel()
        final = self._run_batch("a_recheck")
        self.recheck.assert_not_called()
        self.assertFalse(self.done[0])
        self.assertIn("진단 중지", final)

    def test_cancelled_result_alone_stops_following_items(self):
        self._use(patch.object(
            actions, "collect_support_pack",
            return_value=actions.ActionResult(False, "cancelled", status_code="cancelled"),
        ))
        final = self._run_batch("a_pack", "a_recheck")
        self.assertIn("진단 중지", final)
        self.assertFalse(self.done[0])
        self.recheck.assert_not_called()

    def test_late_stop_cannot_skip_final_zip_integrity_check(self):
        collect = actions.collect_support_pack

        def damaged(*args, **kwargs):
            result = collect(*args, **kwargs)
            self.work = collect_session.session_work_dir()
            for path in self.out.glob("*.zip"):
                path.write_bytes(b"invalid test archive")
            self.worker.request_cancel()
            return result

        self._use(patch.object(actions, "collect_support_pack", side_effect=damaged))
        self._run_batch("a_pack")
        self.assertTrue(self.work.exists())
