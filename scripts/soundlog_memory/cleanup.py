"""Safe post-run cleanup for transient sound-event window logs and unreferenced v2 snapshots."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path

from .evidence import PRUNED_WINDOW_MARKER, read_json

SNAPSHOT_RE = re.compile(r"snapshot-[0-9a-f]+")
PRUNE_ENV = "SOUNDLOG_PRUNE_WINDOWS"


def windows_pruning_enabled(explicit: bool | None = None) -> bool:
    """原始窗口候选默认保留；仅在显式设置 SOUNDLOG_PRUNE_WINDOWS 时清理。"""
    if explicit is not None:
        return explicit
    return os.environ.get(PRUNE_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def write_marker(path: Path, payload: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _dir_size(path: Path) -> int:
    total = 0
    for f in path.rglob("*"):
        if f.is_file() and not f.is_symlink():
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return total


def prune_sound_event_windows(runs_dir: Path, *, enabled: bool | None = None) -> dict:
    """Remove sound-event-windows.ndjson sidecars, keeping a hash record first.

    默认不删除：原始分类窗口与合并后的事件需分别保存。确需回收空间时设置
    SOUNDLOG_PRUNE_WINDOWS=1；删除前写入 sound-event-windows.pruned.json，
    已发布归档据此仍可校验哈希，但逐窗口分数需重跑音频分析才能回查。
    """
    removed = 0
    freed = 0
    recorded = 0
    on = windows_pruning_enabled(enabled)
    if not runs_dir.is_dir() or not on:
        return {"removedCount": 0, "freedBytes": 0, "recordedCount": 0, "enabled": on}
    for ndjson in sorted(runs_dir.glob("*/*/sound-event-windows.ndjson")):
        if ndjson.with_suffix('.ndjson.gz').exists():
            continue  # Retention of verified pairs is managed separately.
        if ndjson.is_symlink() or not ndjson.is_file():
            continue
        if not (ndjson.parent / "sound-events.json").is_file():
            continue
        try:
            payload = ndjson.read_bytes()
            size = len(payload)
            write_marker(ndjson.parent / PRUNED_WINDOW_MARKER, {
                "file": ndjson.name,
                "sha256": hashlib.sha256(payload).hexdigest(),
                "bytes": size,
                "prunedAt": datetime.now().isoformat(timespec="seconds"),
                "note": "原始窗口候选已清理，仅保留内容哈希；合并事件见 sound-events.json。",
            })
            recorded += 1
            ndjson.unlink()
            removed += 1
            freed += size
        except OSError:
            continue
    return {"removedCount": removed, "freedBytes": freed, "recordedCount": recorded, "enabled": on}


def reconcile_pruned_window_records(archive_dir: Path) -> dict:
    """Backfill hash records for window sidecars already removed but still referenced.

    只从当前 latest.json 指向的按天归档取证，不臆造哈希；原文件仍在则跳过。
    """
    latest_path = archive_dir / "latest.json"
    if not latest_path.is_file():
        return {"recordedCount": 0}
    try:
        days = read_json(latest_path).get("days", {})
    except (OSError, ValueError, KeyError, TypeError):
        return {"recordedCount": 0}
    written = 0
    for day, entry in sorted(days.items()):
        try:
            document = read_json(archive_dir / entry["path"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        for source in (document.get("sources") or {}).values():
            item = (source.get("artifacts") or {}).get("sound-event-windows.ndjson")
            if not isinstance(item, dict):
                continue
            from fod_storage import SOUND, MARK, relocate
            root = archive_dir.parent.parent
            origin = relocate(SOUND, item.get("path", ""), root)
            if (root/MARK).exists() and not origin.is_relative_to(root/'产出/运行历史'):
                continue
            sha = item.get("sha256")
            if not origin.name or not isinstance(sha, str) or len(sha) != 64:
                continue
            if origin.is_file() or origin.with_name(origin.name + '.gz').exists() or not origin.parent.is_dir():
                continue
            marker = origin.parent / PRUNED_WINDOW_MARKER
            if marker.exists():
                continue
            record = {
                "file": origin.name,
                "sha256": sha,
                "bytes": None,
                "recordedFrom": f"{day}/{entry['path']}",
                "note": "原窗口文件已不在本机，哈希取自该日已发布的录音归档。",
            }
            try:
                write_marker(marker, record)
            except OSError:
                continue
            written += 1
    return {"recordedCount": written}


def prune_unreferenced_snapshots(scenes_dir: Path, reference_dirs: list[Path]) -> dict:
    """Remove snapshot-* dirs in 每日场景-v2 not referenced by latest.json or delivery/pipeline state."""
    latest_path = scenes_dir / "latest.json"
    if not scenes_dir.is_dir() or not latest_path.is_file():
        return {"keptCount": 0, "removedCount": 0, "removed": [], "freedBytes": 0}
    try:
        latest = json.loads(latest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"keptCount": 0, "removedCount": 0, "removed": [], "freedBytes": 0}

    latest_name = latest.get("snapshot")
    if not isinstance(latest_name, str) or not latest_name.startswith("snapshot-"):
        return {"keptCount": 0, "removedCount": 0, "removed": [], "freedBytes": 0}

    keep: set[str] = {latest_name}
    for ref_root in reference_dirs:
        if not ref_root.is_dir():
            continue
        for p in ref_root.rglob("*.json"):
            if p.is_symlink() or not p.is_file():
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for match in SNAPSHOT_RE.findall(text):
                keep.add(match)

    removed: list[str] = []
    freed = 0
    for entry in sorted(scenes_dir.iterdir()):
        if entry.is_symlink() or not entry.is_dir() or not entry.name.startswith("snapshot-"):
            continue
        if entry.name in keep:
            continue
        size = _dir_size(entry)
        try:
            shutil.rmtree(entry)
            removed.append(entry.name)
            freed += size
        except OSError:
            continue

    return {
        "keptCount": len(keep),
        "removedCount": len(removed),
        "removed": removed,
        "freedBytes": freed,
    }
