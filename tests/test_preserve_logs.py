"""Real-filesystem tests for preserve_logs_before_remove (no mock-only pass)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.edge_install import (
    _is_same_or_nested,
    preserve_logs_before_remove,
)


class PathNestingTests(unittest.TestCase):
    def test_nested_detection_with_resolve(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            parent = root / "a"
            child = parent / "b"
            child.mkdir(parents=True)
            self.assertTrue(_is_same_or_nested(child, parent))
            self.assertTrue(_is_same_or_nested(parent, child))
            self.assertTrue(_is_same_or_nested(parent, parent))
            other = root / "c"
            other.mkdir()
            self.assertFalse(_is_same_or_nested(parent, other))


class PreserveLogsRealCopyTests(unittest.TestCase):
    def _setup_tree(self, root: Path) -> tuple[Path, Path, Path]:
        work = root / "work"
        work.mkdir()
        f5_logs = work / "03_F5"
        f5_logs.mkdir()
        (f5_logs / "session.log").write_text("session", encoding="utf-8")

        # Legacy nested backup location (old bug) must not be re-copied.
        legacy_backup = f5_logs / "pre_remove_logs_legacy"
        legacy_backup.mkdir()
        (legacy_backup / "old.txt").write_text("old", encoding="utf-8")

        local = root / "LocalAppData" / "F5 Networks"
        local.mkdir(parents=True)
        (local / "local.log").write_text("local", encoding="utf-8")

        prog = root / "ProgramData" / "F5 Networks"
        prog.mkdir(parents=True)
        (prog / "prog.log").write_text("prog", encoding="utf-8")
        return work, local, prog

    def test_copies_to_backups_outside_03_f5_without_recursion(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            work, local, prog = self._setup_tree(root)
            env = {
                "LOCALAPPDATA": str(root / "LocalAppData"),
                "PROGRAMDATA": str(root / "ProgramData"),
            }
            logs: list[str] = []
            with patch.dict(os.environ, env, clear=False):
                with patch("app.edge_install.troubleshoot_dir", return_value=work):
                    dest = preserve_logs_before_remove(logs.append)

            self.assertIsNotNone(dest)
            assert dest is not None
            self.assertEqual(dest.parent.name, "Backups")
            self.assertTrue(dest.name.startswith("pre_remove_logs_"))
            self.assertTrue((dest / "LocalAppData_F5_Networks" / "local.log").is_file())
            self.assertTrue((dest / "ProgramData_F5_Networks" / "prog.log").is_file())
            self.assertTrue((dest / "Troubleshoot_03_F5" / "session.log").is_file())
            # Previous/legacy backups must not be pulled into the new tree.
            self.assertFalse((dest / "Troubleshoot_03_F5" / "pre_remove_logs_legacy").exists())
            # Destination must not sit under 03_F5 (the recursive-copy bug).
            self.assertFalse(str(dest.resolve()).startswith(str((work / "03_F5").resolve())))

    def test_repeat_run_does_not_duplicate_prior_backups(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            work, _local, _prog = self._setup_tree(root)
            env = {
                "LOCALAPPDATA": str(root / "LocalAppData"),
                "PROGRAMDATA": str(root / "ProgramData"),
            }
            with patch.dict(os.environ, env, clear=False):
                with patch("app.edge_install.troubleshoot_dir", return_value=work):
                    dest1 = preserve_logs_before_remove(lambda _m: None)
                    # Create another file after first backup.
                    (work / "03_F5" / "later.log").write_text("later", encoding="utf-8")
                    dest2 = preserve_logs_before_remove(lambda _m: None)

            self.assertIsNotNone(dest1)
            self.assertIsNotNone(dest2)
            assert dest1 is not None and dest2 is not None
            self.assertNotEqual(dest1, dest2)
            self.assertTrue((dest2 / "Troubleshoot_03_F5" / "later.log").is_file())
            # Second backup must not nest the first backup directory.
            nested = list(dest2.rglob("pre_remove_logs_*"))
            self.assertEqual(nested, [], msg=f"unexpected nested backups: {nested}")
            # Backups folder itself must not be copied under Troubleshoot_03_F5.
            self.assertFalse((dest2 / "Troubleshoot_03_F5" / "Backups").exists())

    def test_backup_failure_is_best_effort(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            work = root / "work"
            work.mkdir()
            (work / "03_F5").mkdir()
            logs: list[str] = []
            with patch("app.edge_install.troubleshoot_dir", return_value=work):
                with patch(
                    "app.edge_install.shutil.copytree",
                    side_effect=OSError("forced copy failure"),
                ):
                    with patch.dict(
                        os.environ,
                        {
                            "LOCALAPPDATA": str(root / "missing_local"),
                            "PROGRAMDATA": str(root / "missing_prog"),
                        },
                        clear=False,
                    ):
                        # 03_F5 exists → copytree fails → function still returns dest.
                        dest = preserve_logs_before_remove(logs.append)
            self.assertIsNotNone(dest)
            self.assertTrue(any("보존 실패" in m for m in logs))

    def test_skips_symlink_or_junction_children(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            work = root / "work"
            f5 = work / "03_F5"
            f5.mkdir(parents=True)
            (f5 / "real.log").write_text("ok", encoding="utf-8")
            link = f5 / "loop_link"
            try:
                link.symlink_to(f5, target_is_directory=True)
            except OSError:
                self.skipTest("symlink creation requires privileges on this host")

            with patch("app.edge_install.troubleshoot_dir", return_value=work):
                with patch.dict(
                    os.environ,
                    {
                        "LOCALAPPDATA": str(root / "nolocal"),
                        "PROGRAMDATA": str(root / "noprog"),
                    },
                    clear=False,
                ):
                    dest = preserve_logs_before_remove(lambda _m: None)

            self.assertIsNotNone(dest)
            assert dest is not None
            self.assertTrue((dest / "Troubleshoot_03_F5" / "real.log").is_file())
            self.assertFalse((dest / "Troubleshoot_03_F5" / "loop_link").exists())


class RemoveContinuesAfterPreserveTests(unittest.TestCase):
    def test_remove_reaches_f5wininfo_after_preserve(self) -> None:
        from app import actions
        from app.edge_install import PresenceInfo, end_job

        logs: list[str] = []
        proc = MagicMock()
        proc.pid = 4242
        end_job("remove_edge_client")
        end_job("reinstall_edge_client")

        with tempfile.TemporaryDirectory() as td:
            work = Path(td) / "work"
            work.mkdir()
            (work / "03_F5").mkdir()
            (work / "03_F5" / "a.log").write_text("x", encoding="utf-8")
            fake_exe = work / "f5wininfo.exe"
            fake_exe.write_bytes(b"mz")
            local = Path(td) / "LocalAppData"
            local.mkdir()

            with patch.dict(os.environ, {"LOCALAPPDATA": str(local)}, clear=False):
                with patch.object(actions, "_prepare_f5wininfo", return_value=fake_exe):
                    with patch(
                        "app.edge_install.probe_edge_presence",
                        return_value=PresenceInfo(
                            modern_client=True,
                            component_installer="RUNNING",
                        ),
                    ):
                        with patch(
                            "app.edge_install.troubleshoot_dir",
                            return_value=work,
                        ):
                            with patch(
                                "app.actions.subprocess.Popen",
                                return_value=proc,
                            ) as popen:
                                with patch(
                                    "app.edge_install.wait_process_exit",
                                    return_value=(True, 0),
                                ):
                                    with patch(
                                        "app.edge_install.wait_windows_installer_idle",
                                        return_value=(True, "idle"),
                                    ):
                                        with patch(
                                            "app.edge_install.wait_until_removed",
                                            return_value=(True, "클린 삭제"),
                                        ):
                                            with patch(
                                                "app.edge_install.assess_reinstall_reboot",
                                                return_value=(False, ""),
                                            ):
                                                result = actions.remove_edge_client(
                                                    logs.append
                                                )
                            from app.paths import backups_dir

                            backups = list(backups_dir().glob("pre_remove_logs_*"))
                            self.assertEqual(len(backups), 1)
                            self.assertTrue(
                                (backups[0] / "Troubleshoot_03_F5" / "a.log").is_file()
                            )

        self.assertTrue(result.ok, msg="\n".join(logs))
        popen.assert_called_once()
        args = popen.call_args[0][0]
        self.assertEqual(args, [str(fake_exe), "/r"])
        self.assertTrue(any("삭제 전 로그 보존" in m for m in logs))
        self.assertTrue(any("Edge Client 삭제 시작" in m for m in logs))

    def test_remove_continues_when_preserve_raises(self) -> None:
        from app import actions
        from app.edge_install import PresenceInfo, end_job

        proc = MagicMock()
        proc.pid = 7
        logs: list[str] = []
        end_job("remove_edge_client")
        end_job("reinstall_edge_client")

        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            fake_exe = work / "f5wininfo.exe"
            fake_exe.write_bytes(b"mz")

            with patch.object(actions, "_prepare_f5wininfo", return_value=fake_exe):
                with patch(
                    "app.edge_install.probe_edge_presence",
                    return_value=PresenceInfo(
                        modern_client=True,
                        component_installer="RUNNING",
                    ),
                ):
                    with patch(
                        "app.edge_install.preserve_logs_before_remove",
                        side_effect=RuntimeError("boom"),
                    ):
                        with patch(
                            "app.actions.subprocess.Popen",
                            return_value=proc,
                        ) as popen:
                            with patch(
                                "app.edge_install.wait_process_exit",
                                return_value=(True, 0),
                            ):
                                with patch(
                                    "app.edge_install.wait_windows_installer_idle",
                                    return_value=(True, "idle"),
                                ):
                                    with patch(
                                        "app.edge_install.wait_until_removed",
                                        return_value=(True, "클린 삭제"),
                                    ):
                                        with patch(
                                            "app.edge_install.assess_reinstall_reboot",
                                            return_value=(False, ""),
                                        ):
                                            result = actions.remove_edge_client(
                                                logs.append
                                            )

        self.assertTrue(result.ok, msg="\n".join(logs))
        popen.assert_called_once()
        self.assertTrue(any("삭제는 계속" in m for m in logs))


if __name__ == "__main__":
    unittest.main()
