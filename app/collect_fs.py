"""Safe filesystem helpers for support-pack collection and log discovery.

Prevents re-copying nested Backups/pre_remove_logs trees, following
symlinks/junctions, descending into past diagnosis folders, and unbounded depth.
"""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

# Timestamped support-pack case folders: 20260410_143015
_STAMP_DIR_RE = re.compile(r"^\d{8}_\d{6}$")
_MAX_WALK_DEPTH = 8

SKIP_DIR_NAMES_LOWER = frozenset(
    {
        "backups",
    }
)

SKIP_DIR_PREFIXES_LOWER = (
    "pre_remove_logs_",
)


@dataclass
class CopyReport:
    copied: int = 0
    skipped: int = 0
    failed: list[str] = field(default_factory=list)
    skipped_reasons: list[str] = field(default_factory=list)

    def note_skip(self, reason: str, *, limit: int = 40) -> None:
        self.skipped += 1
        if len(self.skipped_reasons) < limit:
            self.skipped_reasons.append(reason)


def is_link_or_junction(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        if callable(is_junction) and is_junction():
            return True
    except OSError:
        return True
    return False


def is_skip_dir_name(name: str) -> bool:
    low = (name or "").lower()
    if low in SKIP_DIR_NAMES_LOWER:
        return True
    if low.startswith(SKIP_DIR_PREFIXES_LOWER):
        return True
    # Past diagnosis case folders created by collect_support_pack
    if _STAMP_DIR_RE.match(name or ""):
        return True
    return False


def is_past_support_pack_zip(path: Path) -> bool:
    name = path.name.lower()
    return name.startswith("f5_vpn_supportpack_") and name.endswith(".zip")


def should_skip_source_path(path: Path, *, root: Path | None = None) -> tuple[bool, str]:
    """Return (skip, reason) before descending into / copying a path."""
    try:
        if is_link_or_junction(path):
            return True, f"링크/정션 제외: {path.name}"
    except OSError as exc:
        return True, f"경로 확인 실패: {path.name} ({exc})"

    parts = path.parts
    for part in parts:
        low = part.lower()
        if low == "backups" or low.startswith("pre_remove_logs_"):
            return True, f"백업 폴더 제외: {part}"
        if _STAMP_DIR_RE.match(part):
            # Allow the *destination* case folder itself when root is that folder;
            # for *source* scans under troubleshoot_dir, skip past stamp folders.
            if root is None or path != root:
                # If this stamp folder is an ancestor of the path (or the path itself)
                # under the troubleshoot root, exclude it as past diagnosis material.
                return True, f"과거 진단 폴더 제외: {part}"

    if path.is_file() and is_past_support_pack_zip(path):
        return True, f"과거 ZIP 제외: {path.name}"

    if root is not None:
        try:
            rel = path.relative_to(root)
            if len(rel.parts) > _MAX_WALK_DEPTH:
                return True, f"깊이 초과 제외(>{_MAX_WALK_DEPTH}): {path.name}"
        except ValueError:
            pass
    return False, ""


def iter_files_safe(
    src: Path,
    *,
    max_depth: int = _MAX_WALK_DEPTH,
    file_predicate: Callable[[Path], bool] | None = None,
) -> tuple[list[Path], list[str]]:
    """Walk src without following links/junctions; skip Backups/pre_remove/stamp folders early."""
    files: list[Path] = []
    skipped: list[str] = []
    if not src.exists():
        return files, skipped
    if is_link_or_junction(src):
        skipped.append(f"링크/정션 루트 제외: {src}")
        return files, skipped

    # Manual BFS/DFS so we can prune directories BEFORE descending (unlike Path.rglob).
    stack: list[tuple[Path, int]] = [(src, 0)]
    while stack:
        current, depth = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError as exc:
            skipped.append(f"탐색 실패: {current} ({exc})")
            continue
        for entry in entries:
            try:
                child = Path(entry.path)
                name = entry.name
                if entry.is_symlink() or is_link_or_junction(child):
                    skipped.append(f"링크/정션 제외: {name}")
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if is_skip_dir_name(name):
                        skipped.append(f"폴더 제외: {name}")
                        continue
                    if depth + 1 > max_depth:
                        skipped.append(f"깊이 초과 제외: {child.relative_to(src) if src in child.parents or child == src else name}")
                        continue
                    # Nested pre_remove under 03_F5 (legacy) — catch by prefix too
                    if name.lower().startswith("pre_remove_logs_"):
                        skipped.append(f"백업 폴더 제외: {name}")
                        continue
                    stack.append((child, depth + 1))
                    continue
                if entry.is_file(follow_symlinks=False):
                    if is_past_support_pack_zip(child):
                        skipped.append(f"과거 ZIP 제외: {name}")
                        continue
                    if file_predicate is not None and not file_predicate(child):
                        skipped.append(f"파일 유형 제외: {name}")
                        continue
                    files.append(child)
            except OSError as exc:
                skipped.append(f"항목 확인 실패: {entry.name} ({exc})")
    return files, skipped


def copy_tree_filtered(
    src: Path,
    dest_root: Path,
    *,
    max_depth: int = _MAX_WALK_DEPTH,
    file_predicate: Callable[[Path], bool] | None = None,
) -> CopyReport:
    """Copy files from src into dest_root preserving relative paths, with safety filters."""
    report = CopyReport()
    if not src.exists():
        return report
    files, skipped = iter_files_safe(src, max_depth=max_depth, file_predicate=file_predicate)
    for reason in skipped:
        report.note_skip(reason)
    for src_file in files:
        try:
            rel = src_file.relative_to(src)
            target = dest_root / rel
            # Extra depth guard on relative path
            if len(rel.parts) > max_depth:
                report.note_skip(f"깊이 초과 제외: {rel}")
                continue
            # Never recreate nested backup trees under destination
            if any(is_skip_dir_name(p) for p in rel.parts[:-1]):
                report.note_skip(f"백업/과거 폴더 경로 제외: {rel}")
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, target)
            report.copied += 1
        except OSError as exc:
            report.failed.append(f"{src_file.name}: {exc}")
    return report


def list_exclusion_summary(reasons: Iterable[str], *, limit: int = 15) -> str:
    items = list(reasons)
    if not items:
        return "(없음)"
    head = items[:limit]
    more = len(items) - len(head)
    text = "; ".join(head)
    if more > 0:
        text += f" … 외 {more}건"
    return text
