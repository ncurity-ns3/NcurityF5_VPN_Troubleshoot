"""In-job collection session: reuse artifacts already gathered in the same diagnosis/pack job."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

_lock = threading.Lock()


@dataclass
class SessionArtifact:
    action_id: str
    path: str
    ok: bool
    status_code: str
    recorded_at: float


@dataclass
class CollectionSession:
    job_id: str = ""
    work_dir: Path | None = None
    started_at: float = field(default_factory=time.time)
    artifacts: dict[str, SessionArtifact] = field(default_factory=dict)
    files: set[str] = field(default_factory=set)
    active: bool = False


_session = CollectionSession()


def _norm(path: str | Path) -> str:
    try:
        return str(Path(path).resolve())
    except OSError:
        return str(path)


def begin_collection_session(*, work_dir: Path | None = None, job_id: str | None = None) -> str:
    """Start (or reset) a collection session for the current worker job.

    Independent jobs must call this so past session artifacts are never reused.
    """
    from app.paths import new_job_id, work_root

    with _lock:
        jid = job_id or new_job_id()
        if work_dir is None:
            work_dir = work_root() / jid
        work_dir.mkdir(parents=True, exist_ok=True)
        _session.job_id = jid
        _session.work_dir = work_dir
        _session.started_at = time.time()
        _session.artifacts.clear()
        _session.files.clear()
        _session.active = True
        return jid


def end_collection_session(*, prune_empty: bool = True) -> None:
    """End the active session. Optionally remove empty Work/<job_id> folders."""
    with _lock:
        wd = _session.work_dir
        _session.active = False
    if prune_empty:
        try:
            if wd is not None and _is_under_work_root(wd) and is_effectively_empty(wd):
                cleanup_work_job(wd)
            prune_empty_work_jobs()
        except Exception:  # noqa: BLE001
            pass


def is_session_active() -> bool:
    with _lock:
        return _session.active


def session_job_id() -> str:
    with _lock:
        return _session.job_id


def session_work_dir() -> Path | None:
    with _lock:
        return _session.work_dir


def session_started_at() -> float:
    with _lock:
        return _session.started_at


def register_session_file(path: str | Path) -> None:
    """Mark a file as belonging to the current job (existence checked at reuse time)."""
    if not path:
        return
    with _lock:
        if not _session.active:
            return
        _session.files.add(_norm(path))


def is_session_file(path: str | Path) -> bool:
    """True only when path is registered to the active session and still exists."""
    if not path:
        return False
    p = Path(path)
    if not p.is_file():
        return False
    key = _norm(p)
    with _lock:
        if not _session.active:
            return False
        if key in _session.files:
            return True
        for art in _session.artifacts.values():
            if art.path and _norm(art.path) == key:
                return True
            # Allow directory artifacts: file under registered dir belonging to session work
            if art.path:
                try:
                    art_p = Path(art.path)
                    if art_p.is_dir() and p.resolve().is_relative_to(art_p.resolve()):
                        if _session.work_dir and p.resolve().is_relative_to(_session.work_dir.resolve()):
                            return True
                except (OSError, ValueError, AttributeError):
                    pass
        # Files created under the session work tree are always current-job materials
        if _session.work_dir is not None:
            try:
                if p.resolve().is_relative_to(_session.work_dir.resolve()):
                    return True
            except (OSError, ValueError, AttributeError):
                pass
    return False


def record_artifact(
    action_id: str,
    path: str = "",
    *,
    ok: bool = True,
    status_code: str = "ok",
) -> None:
    with _lock:
        if not _session.active:
            # Do NOT lazily open a session — that would let independent tools
            # accidentally chain into a later pack. Callers must begin explicitly.
            return
        _session.artifacts[action_id] = SessionArtifact(
            action_id=action_id,
            path=path or "",
            ok=ok,
            status_code=status_code or ("ok" if ok else "failed"),
            recorded_at=time.time(),
        )
        if path:
            try:
                p = Path(path)
                if p.exists():
                    _session.files.add(_norm(p))
            except OSError:
                _session.files.add(str(path))


def get_artifact(action_id: str) -> SessionArtifact | None:
    with _lock:
        return _session.artifacts.get(action_id)


def has_artifact(action_id: str) -> bool:
    with _lock:
        return action_id in _session.artifacts


def list_artifacts() -> dict[str, SessionArtifact]:
    with _lock:
        return dict(_session.artifacts)


def reusable_artifact(action_id: str) -> SessionArtifact | None:
    """Return artifact only when reusable: registered, and file still exists when a path was given."""
    with _lock:
        art = _session.artifacts.get(action_id)
        if art is None or not _session.active:
            return None
    if not art.path:
        return art
    p = Path(art.path)
    # Directory or file path must still exist to count as reusable material
    if not p.exists():
        return None
    if p.is_file() and not is_session_file(p):
        return None
    return art


def job_needs_work_session(action_ids: list[str] | tuple[str, ...] | set[str]) -> bool:
    """True when the job builds a support pack and must use LOCALAPPDATA Work/<job_id>."""
    return "collect_support_pack" in set(action_ids or ())


def _is_under_work_root(path: Path) -> bool:
    from app.paths import work_root

    try:
        job = path.resolve()
        root = work_root().resolve()
        if job == root:
            return False
        return job.is_relative_to(root)
    except (OSError, ValueError, AttributeError):
        return False


def _rmtree_no_follow(path: Path) -> None:
    """Remove a directory tree without following symlinks/junctions."""
    from app.collect_fs import is_link_or_junction

    try:
        if is_link_or_junction(path):
            path.unlink(missing_ok=True)
            return
    except OSError:
        return
    if path.is_file():
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        return
    if not path.is_dir():
        return
    try:
        children = list(path.iterdir())
    except OSError:
        return
    for child in children:
        try:
            if is_link_or_junction(child):
                child.unlink(missing_ok=True)
            elif child.is_dir():
                _rmtree_no_follow(child)
            else:
                child.unlink(missing_ok=True)
        except OSError:
            continue
    try:
        path.rmdir()
    except OSError:
        pass


def is_effectively_empty(path: Path) -> bool:
    """True when path is a real directory with no files (empty dirs only). No link follow."""
    from app.collect_fs import is_link_or_junction

    try:
        if not path.exists() or not path.is_dir():
            return False
        if is_link_or_junction(path):
            return False
    except OSError:
        return False
    try:
        for dirpath, dirnames, filenames in __import__("os").walk(
            str(path), topdown=True, followlinks=False
        ):
            # Do not descend into junctions/symlinks
            keep: list[str] = []
            for name in list(dirnames):
                child = Path(dirpath) / name
                try:
                    if is_link_or_junction(child):
                        continue
                except OSError:
                    continue
                keep.append(name)
            dirnames[:] = keep
            if filenames:
                return False
    except OSError:
        return False
    return True


def prune_empty_work_jobs(*, keep: Path | None = None, log=None) -> int:
    """Remove empty Work/<job_id> folders only. Never deletes non-empty jobs or Backups/Tools/Logs."""
    from app.paths import work_root

    removed = 0
    try:
        root = work_root()
    except Exception:  # noqa: BLE001
        return 0
    keep_res: Path | None = None
    if keep is not None:
        try:
            keep_res = keep.resolve()
        except OSError:
            keep_res = keep
    with _lock:
        active_wd = _session.work_dir if _session.active else None
    active_res: Path | None = None
    if active_wd is not None:
        try:
            active_res = active_wd.resolve()
        except OSError:
            active_res = active_wd
    try:
        children = list(root.iterdir())
    except OSError:
        return 0
    for child in children:
        try:
            if not child.is_dir():
                continue
            from app.collect_fs import is_link_or_junction

            if is_link_or_junction(child):
                continue
            cres = child.resolve()
            if keep_res is not None and cres == keep_res:
                continue
            if active_res is not None and cres == active_res:
                continue
            if not _is_under_work_root(child):
                continue
            if is_effectively_empty(child) and cleanup_work_job(child, log=log):
                removed += 1
        except OSError:
            continue
    return removed


def cleanup_work_job(
    job_dir: Path | None,
    log=None,
    *,
    allow_active: bool = False,
) -> bool:
    """Delete one Work/<job_id> folder after successful packaging.

    Refuses anything outside Work/, the Work root itself, Backups/Tools/Logs,
    and user Desktop result folders. Does not follow links/junctions.
    Set allow_active=True only when the caller has finished using this job
    (e.g. support-pack ZIP verified) but has not yet ended the session flag.
    """
    if job_dir is None:
        return False
    try:
        target = Path(job_dir)
    except TypeError:
        return False
    if not _is_under_work_root(target):
        if log:
            log(f"작업 공간 정리 건너뜀(범위 밖): {target}")
        return False
    if not allow_active:
        with _lock:
            if _session.active and _session.work_dir is not None:
                try:
                    if target.resolve() == _session.work_dir.resolve():
                        if log:
                            log("작업 공간 정리 건너뜀(활성 작업): " + target.name)
                        return False
                except OSError:
                    pass
    if not target.exists():
        return True
    try:
        _rmtree_no_follow(target.resolve())
        if log:
            log(f"임시 작업 공간 정리 완료: {target.name}")
        return not target.exists()
    except OSError as exc:
        if log:
            log(f"임시 작업 공간 정리 실패(자료 보존): {exc}")
        return False


def cleanup_current_work_job(log=None, *, allow_active: bool = False) -> bool:
    """Clean the session work dir (default: only when session already ended)."""
    with _lock:
        wd = _session.work_dir
        active = _session.active
    if active and not allow_active:
        if log:
            log("작업 공간 정리 건너뜀(활성 세션)")
        return False
    return cleanup_work_job(wd, log=log, allow_active=allow_active)


def zip_contains_pack_summaries(zip_path: Path) -> bool:
    """True when ZIP passes integrity and includes diagnosis summary + result JSON."""
    import zipfile

    try:
        if not zip_path.is_file() or zip_path.stat().st_size <= 0:
            return False
        with zipfile.ZipFile(zip_path, "r") as zf:
            bad = zf.testzip()
            if bad is not None:
                return False
            names = [n.replace("\\", "/") for n in zf.namelist()]
            if not names:
                return False
            has_json = any(n.endswith("diagnosis_result.json") for n in names)
            has_html = any(n.endswith("diagnosis_summary.html") for n in names)
            return has_json and has_html
    except (OSError, zipfile.BadZipFile):
        return False


def should_cleanup_work_after_pack(
    *,
    zip_path: Path | None,
    zip_saved_ok: bool,
    cancelled: bool = False,
) -> bool:
    """Cleanup when ZIP is saved, intact, and includes secured materials + failure notes.

    Partial collection failures still allow cleanup if the ZIP documents them.
    """
    if cancelled or not zip_saved_ok or zip_path is None:
        return False
    return zip_contains_pack_summaries(zip_path)
