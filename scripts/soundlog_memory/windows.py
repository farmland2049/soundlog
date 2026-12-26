"""Lossless companion files. Only compact_completed may remove a verified raw sidecar."""
import gzip
import hashlib
import json
import os
import shutil
from pathlib import Path
import tempfile
import zlib
from contextlib import nullcontext

from fod_storage import check_space, sha, RESERVE

NAME = 'sound-event-windows.ndjson'
BLOCK = 1024 * 1024


def packed(path):
    return path.with_name(path.name + '.gz')


def expected(path):
    info = json.loads(path.with_name('run-manifest.json').read_text())
    record = info['artifacts']['sound-event-windows']
    if record['path'] != NAME or path.name != NAME:
        raise ValueError('声学明细与运行记录不符')
    return record['sha256']


def verify(path, compressed=None, *, compare=False, raw_only=False):
    """Validate decompressed bytes against the original run, not the gzip container."""
    target = path if raw_only else compressed or packed(path)
    if path.is_symlink() or target.is_symlink() or not target.is_file():
        raise ValueError('声学明细不存在或为链接')
    wanted = expected(path)
    h = hashlib.sha256()
    size = lines = 0
    last = b''
    try:
        reader = target.open('rb') if raw_only else gzip.open(target, 'rb')
        with reader as stream, (path.open('rb') if compare else nullcontext()) as raw:
            while True:
                chunk = stream.read(BLOCK)
                if raw is not None and raw.read(BLOCK) != chunk:
                    raise ValueError('解压结果与原文件不一致')
                if not chunk:
                    break
                h.update(chunk)
                size += len(chunk)
                lines += chunk.count(b'\n')
                last = chunk[-1:]
    except (EOFError, gzip.BadGzipFile, zlib.error) as error:
        raise ValueError('声学压缩文件损坏或未写完') from error
    if h.hexdigest() != wanted:
        raise ValueError('声学明细原始内容 SHA-256 不符')
    summary = json.loads(path.with_name('sound-events.json').read_text())
    if last != b'\n' or lines != summary['windowCount'] or summary['windowCandidatesFile'] != NAME:
        raise ValueError('声学明细行数、末行或文件名不符')
    return dict(sha256=wanted, originalBytes=size, gzipBytes=0 if raw_only else target.stat().st_size, windows=lines)


def compress(path):
    if path.name != NAME or path.is_symlink() or not path.is_file():
        raise ValueError('只接受普通声学明细文件')
    dest = packed(path)
    if dest.exists() or dest.is_symlink():
        return dict(verify(path, compare=True), state='verified')
    expected(path)
    check_space(path.parent, [(path, NAME)])
    temp = tempfile.NamedTemporaryFile(dir=path.parent, prefix='.window-', delete=False)
    stage = Path(temp.name)
    try:
        with temp, path.open('rb') as src:
            with gzip.GzipFile(filename='', mode='wb', fileobj=temp, mtime=0, compresslevel=1) as out:
                for block in iter(lambda: src.read(BLOCK), b''):
                    out.write(block)
            temp.flush()
            os.fsync(temp.fileno())
        result = verify(path, stage, compare=True)
        os.link(stage, dest)
        return dict(result, state='created')
    finally:
        stage.unlink(missing_ok=True)


def compact_completed(folder):
    """Compact one completed run. Leave existing gzip-only runs alone."""
    from .audio_archive import MODULES
    folder = Path(folder).absolute()
    if folder.resolve() != folder:
        raise ValueError('运行目录包含链接')
    path = folder / NAME
    if not path.exists() and not path.is_symlink():
        return {'state': 'unchanged'}
    manifest = folder / 'run-manifest.json'
    if manifest.is_symlink() or (folder / 'sound-events.json').is_symlink():
        raise ValueError('声学记录不可为链接')
    modules = json.loads(manifest.read_bytes())['modules']
    if not all(modules[key]['state'] == 'completed' for key in MODULES):
        raise ValueError('分析尚未全部完成')
    before = path.lstat()
    compress(path)
    target = packed(path)
    saved = target.lstat()
    result = verify(path, compare=True)
    for file, old in ((path, before), (target, saved)):
        now = file.lstat()
        if not os.path.samestat(old, now) or (old.st_size, old.st_mtime_ns) != (now.st_size, now.st_mtime_ns):
            raise ValueError('校验期间明细发生变化')
    if result['gzipBytes'] >= result['originalBytes']:
        return dict(result, state='retained')
    path.unlink()
    return dict(result, state='compacted')


def restore(path):
    """Recover a missing raw sidecar without overwriting any file or consuming the gzip."""
    if path.name != NAME or path.is_symlink():
        raise ValueError('原文件位置无效')
    if path.exists():
        if not path.is_file():
            raise ValueError('原件路径不是普通文件')
        return dict(verify(path, compare=True), state='verified')
    result = verify(path)
    size = result['originalBytes']
    if shutil.disk_usage(path.parent).free < size + max(RESERVE, size // 20):
        raise ValueError('空间不足，未恢复声学明细')
    temp = tempfile.NamedTemporaryFile(dir=path.parent, prefix='.window-', delete=False)
    stage = Path(temp.name)
    try:
        with temp, gzip.open(packed(path), 'rb') as stream:
            left = size
            while left:
                block = stream.read(min(BLOCK, left))
                if not block:
                    raise ValueError('恢复期间压缩文件被截断')
                temp.write(block)
                left -= len(block)
            if stream.read(1):
                raise ValueError('恢复期间压缩文件大小发生变化')
            temp.flush()
            os.fsync(temp.fileno())
        if sha(stage) != result['sha256'] or expected(path) != result['sha256']:
            raise ValueError('恢复的声学明细校验失败')
        os.link(stage, path)
        return dict(result, state='restored')
    except (EOFError, gzip.BadGzipFile, zlib.error) as error:
        raise ValueError('恢复期间压缩文件损坏') from error
    finally:
        stage.unlink(missing_ok=True)


def batch(runs, date=None, write=False, *, recover=False, verify_all=False):
    if not runs.is_dir() or runs.is_symlink():
        raise ValueError('运行历史目录不可用')
    if sum((write, recover, verify_all)) > 1:
        raise ValueError('压缩、恢复和完整校验只能选一项')
    if write or recover:
        from .evidence import day_bounds
        if not date:
            raise ValueError('写入或恢复必须指定录音开始日期')
        day_bounds(date)
    mode = 'write' if write else 'restore' if recover else 'verify' if verify_all else 'summary'
    totals = dict(mode=mode, files=0, originalBytes=0, rawBytes=0, gzipBytes=0, gzipOnlyFiles=0,
                  created=0, restored=0, verified=0, previouslyPruned=0, releasedBytes=0)
    for summary in sorted(runs.rglob('sound-events.json')):
        if summary.is_symlink() or summary.resolve() != summary.absolute():
            raise ValueError('不处理含链接的运行目录')
        path = summary.with_name(NAME)
        info = json.loads(summary.read_text())
        if info.get('windowCandidatesFile') != NAME:
            continue
        if date and info['recordingStartLocal'][:10] != date:
            continue
        if path.is_symlink() or packed(path).is_symlink():
            raise ValueError('声学明细不可为链接')
        gz = packed(path)
        if (path.exists() and not path.is_file()) or (gz.exists() and not gz.is_file()):
            raise ValueError('明细不是普通文件')
        if not path.exists() and not gz.exists():
            from .evidence import pruned_window_record
            record = pruned_window_record(path.parent)
            if not record or record['file'] != NAME:
                raise ValueError('声学明细缺失且没有历史清理记录')
            totals['previouslyPruned'] += 1
            continue
        if recover and gz.exists():
            result = restore(path)
        elif write and path.exists():
            result = compress(path)
        elif mode != 'summary' and gz.exists():
            result = dict(verify(path, compare=path.exists()), state='verified')
        elif verify_all:
            result = dict(verify(path, raw_only=True), state='verified')
        else:
            result = {}
        totals['files'] += 1
        raw_size = path.stat().st_size if path.exists() else None
        if raw_size is None:
            totals['gzipOnlyFiles'] += 1
        totals['rawBytes'] += raw_size or 0
        totals['gzipBytes'] += gz.stat().st_size if gz.exists() else 0
        # A gzip footer stores length modulo 2**32. Never infer the full size from it.
        size = result.get('originalBytes', raw_size)
        if size is None:
            totals['originalBytes'] = None
        elif totals['originalBytes'] is not None:
            totals['originalBytes'] += size
        if 'state' in result:
            totals[result['state']] += 1
    return totals
