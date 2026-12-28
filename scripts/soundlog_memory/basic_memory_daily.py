"""Daily recording evidence and optional synchronization to FarmersMemory."""
import hashlib
import os
import re
from pathlib import Path

from .evidence import day_bounds, digest, read_json
from .scenes import digest_bytes
from .store import atomic, write_json

NOTES_PATH = Path('05-日常工具/farmersmemory/笔记')


def memory_root(root):
    # Recording capture still works if the optional host isn't installed.
    from importlib.util import find_spec
    if find_spec('soundlog_memory.fod_projects') is None:
        return Path(root).resolve().parent.parent / NOTES_PATH.parent
    from .fod_projects import programs
    try:
        return programs(root)['farmersmemory']
    except (OSError, ValueError, KeyError, TypeError):
        # Never guess a different write destination after a configuration error.
        return None


def notes_root(root, configured=None):
    configured = configured or os.environ.get('SOUNDLOG_BASIC_MEMORY_NOTES')
    if configured:
        notes = Path(configured).expanduser().resolve()
        if not notes.is_dir():
            raise ValueError('Basic Memory 笔记目录不存在')
        return notes
    from fod_storage import selected, MEMORY, settings
    if Path(root).resolve() == Path(__file__).resolve().parents[2] and settings(MEMORY).exists():
        try:
            return selected(MEMORY, Path(root))/'笔记'
        except (ValueError, OSError, KeyError):
            return None
    memory = memory_root(root)
    if memory is None:
        return None
    notes = memory / '笔记'
    if notes.is_dir():
        return notes
    if memory != Path(root).resolve().parent.parent / NOTES_PATH.parent:
        return None
    return next((parent / NOTES_PATH for parent in Path(root).parents
                 if (parent / NOTES_PATH).is_dir()), None)


def note_path(notes, section, day, suffix):
    day_bounds(day)
    path = notes.resolve() / 'soundlog' / section / (day + suffix)
    if path.resolve() != path:
        raise ValueError('Basic Memory 日归档路径包含符号链接')
    return path


def source_payload(package, day):
    targets = {sha: {k: source[k] for k in ('sourceSHA256', 'audio', 'start', 'end')}
               for sha, source in package['sources'].items()}
    return {'schemaVersion': 1, 'date': day, 'sources': targets,
            'utterances': package['utterances'], 'acoustics': package['acoustics']}


def sync_sources(notes, local, days):
    updated = []
    local = Path(local).resolve()
    for day, row in days.items():
        candidate = local / row['path']
        path = candidate.resolve()
        if candidate.is_symlink() or path.parent != local / day or digest_bytes(path) != row['sha256']:
            raise ValueError(f'{day} 本机录音归档校验失败')
        package = read_json(path)
        if package['date'] != day:
            raise ValueError('录音归档日期不符')
        payload = source_payload(package, day)
        fingerprint = digest(payload)
        dest = note_path(notes, 'sources', day, '.json')
        record = {'fingerprint': fingerprint, **payload}
        needs_write = not dest.exists()
        if not needs_write:
            try:
                needs_write = read_sources(notes, day)[1] != record
            except (OSError, ValueError, KeyError, TypeError):
                needs_write = True
        if needs_write:
            write_json(dest, record)
            if read_sources(notes, day)[1] != record:
                raise ValueError(f'{day} Basic Memory 录音素材读回失败')
            updated.append(day)
        index = note_path(notes, 'sources', day, '.md')
        if not index.exists():
            with index.open('x', encoding='utf-8') as handle:
                handle.write(f'# {day} Soundlog 录音素材\n\n'
                             f'[逐句转写与声音证据]({day}.json)\n')
    return updated


def read_sources(notes, day):
    """Return the hash-checked snapshot unchanged. Resolve stored audio/artifact paths with
    fod_storage.relocate(SOUND, path, current_root) before opening, or use open_verified.
    """
    path = note_path(notes, 'sources', day, '.json')
    record = read_json(path)
    payload = {k: v for k, v in record.items() if k != 'fingerprint'}
    if record['date'] != day or record['schemaVersion'] != 1 or digest(payload) != record['fingerprint']:
        raise ValueError(f'{day} Basic Memory 录音素材哈希或日期不符')
    return path, record
