"""Measure summary and verification on isolated gzip-only copies. Retain counts only."""
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from fod_storage import check_space, sound_root
from soundlog_memory import windows
from soundlog_memory.store import write_json


def inspect(runs, *options):
    start = perf_counter()
    result = subprocess.check_output([sys.executable, '-B', ROOT/'scripts/soundlog_windows.py',
                                      '--runs', runs, *options])
    return json.loads(result), round(perf_counter() - start, 3)


def check(work):
    source = sound_root(ROOT)/'产出/运行历史'
    paths = sorted(source.rglob(windows.NAME))
    assert paths
    # Budget for the retained raw copies and for compression even on incompressible input.
    inputs = [(p, windows.NAME) for p in paths]
    check_space(work, inputs + inputs + [(p.with_name(name), name) for p in paths
                                        for name in ('run-manifest.json', 'sound-events.json')])
    total = 0
    for i, path in enumerate(paths):
        folder = work/str(i)
        folder.mkdir()
        for name in (windows.NAME, 'run-manifest.json', 'sound-events.json'):
            src = path.with_name(name)
            if src.is_symlink() or not src.is_file():
                raise ValueError('只接受普通文件')
            shutil.copyfile(src, folder/name)
        raw = folder/windows.NAME
        total += windows.compress(raw)['originalBytes']
        raw.rename(work/f'held-{i}')
    quick, quick_time = inspect(work)
    full, full_time = inspect(work, '--verify')
    assert quick['gzipOnlyFiles'] == full['verified'] == len(paths)
    assert quick['verified'] == 0 and quick['originalBytes'] is None
    assert quick['gzipBytes'] == full['gzipBytes'] and full['originalBytes'] == total
    return dict(completedAt=datetime.now(timezone.utc).isoformat(), gzipOnlyFiles=len(paths),
                gzipBytes=quick['gzipBytes'], originalBytes=total, verified=full['verified'],
                summarySeconds=quick_time, verifySeconds=full_time, runsPerMode=1)


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Assertions required')
    with tempfile.TemporaryDirectory() as tmp:
        report = check(Path(tmp).resolve())
    write_json(Path(__file__).with_name('统计耗时验证.json'), report)
    print(report)
