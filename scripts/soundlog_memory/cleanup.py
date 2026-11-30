"""Safe post-run cleanup for transient sound-event window logs and unreferenced v2 snapshots."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

SNAPSHOT_RE = re.compile(r"snapshot-[0-9a-f]+")


def _dir_size(path: Path) -> int:
    total = 0
    for f in path.rglob("*"):
        if f.is_file() and not f.is_symlink():
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return total


def prune_sound_event_windows(runs_dir: Path) -> dict:
    """Remove sound-event-windows.ndjson sidecars once sound-events.json exists."""
    removed = 0
    freed = 0
    if not runs_dir.is_dir():
        return {"removedCount": 0, "freedBytes": 0}
    for ndjson in sorted(runs_dir.glob("*/*/sound-event-windows.ndjson")):
        if ndjson.is_symlink() or not ndjson.is_file():
            continue
        if not (ndjson.parent / "sound-events.json").is_file():
            continue
        try:
            size = ndjson.stat().st_size
            ndjson.unlink()
            removed += 1
            freed += size
        except OSError:
            continue
    return {"removedCount": removed, "freedBytes": freed}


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
