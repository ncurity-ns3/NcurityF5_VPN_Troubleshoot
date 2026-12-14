"""In-job collection session: reuse artifacts already gathered in the same diagnosis/pack job."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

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
    started_at: float = field(default_factory=time.time)
    artifacts: dict[str, SessionArtifact] = field(default_factory=dict)
    active: bool = False


_session = CollectionSession()


def begin_collection_session() -> None:
    """Start (or reset) a collection session for the current worker job."""
    with _lock:
        _session.started_at = time.time()
        _session.artifacts.clear()
        _session.active = True


def end_collection_session() -> None:
    with _lock:
        _session.active = False


def is_session_active() -> bool:
    with _lock:
        return _session.active


def session_started_at() -> float:
    with _lock:
        return _session.started_at


def record_artifact(
    action_id: str,
    path: str = "",
    *,
    ok: bool = True,
    status_code: str = "ok",
) -> None:
    with _lock:
        if not _session.active:
            # Lazily open a session so single-tool runs still track artifacts for packaging.
            _session.started_at = time.time()
            _session.active = True
        _session.artifacts[action_id] = SessionArtifact(
            action_id=action_id,
            path=path or "",
            ok=ok,
            status_code=status_code or ("ok" if ok else "failed"),
            recorded_at=time.time(),
        )


def get_artifact(action_id: str) -> SessionArtifact | None:
    with _lock:
        return _session.artifacts.get(action_id)


def has_artifact(action_id: str) -> bool:
    with _lock:
        return action_id in _session.artifacts


def list_artifacts() -> dict[str, SessionArtifact]:
    with _lock:
        return dict(_session.artifacts)
