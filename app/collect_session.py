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


def end_collection_session() -> None:
    with _lock:
        _session.active = False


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
