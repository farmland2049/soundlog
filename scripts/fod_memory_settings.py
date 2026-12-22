#!/usr/bin/env python3
"""Embedded FarmersMemory settings backend for Farm One Day."""
from __future__ import annotations

import fcntl
import json
import os
import re
import sqlite3
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import soundlog_daily_runner as daily_runner

LEGACY_NAME = 'BasicMemory试用'
ALLOWED_KINDS = ('generic-dir', 'chatgpt-export', 'nutstore-worklog')


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _known_sources(runtime_dir: Path) -> list[dict[str, Any]]:
    home = Path.home()
    return [
        {
            'id': 'antigravity',
            'name': 'Antigravity 会话',
            'kind': 'antigravity',
            'path': str(home / '.gemini' / 'antigravity' / 'brain'),
            'description': '本机顶层会话按消息时间筛选；每会话最多 20 条文本，单条会截短',
        },
        {
            'id': 'hermes',
            'name': 'Hermes 会话与日结取证',
            'kind': 'hermes',
            'path': str(home / '.hermes'),
            'description': '读取 Hermes 本机日结取证摘要；取证脚本缺失时使用会话目录的文件预览',
        },
        {
            'id': 'codex',
            'name': 'Codex 会话',
            'kind': 'codex',
            'path': str(home / '.codex' / 'sessions'),
            'description': '本机活跃及已归档会话，按消息时间取用户文本和最终回复',
        },
        {
            'id': 'claude-code',
            'name': 'Claude Code 会话',
            'kind': 'claude-code',
            'path': str(home / '.claude' / 'projects'),
            'description': '本机项目主会话，按消息时间取用户及助手文本',
        },
        {
            'id': 'workbuddy',
            'name': 'WorkBuddy 会话',
            'kind': 'workbuddy',
            'path': str(home / '.workbuddy' / 'projects'),
            'description': '本机项目会话，按消息时间取用户文本和完成的回复',
        },
        {
            'id': 'chatgpt',
            'name': 'ChatGPT 本地导出',
            'kind': 'chatgpt-export',
            'path': str(runtime_dir / 'ChatGPT导出'),
            'description': '解压后的 conversations JSON，按消息时间读取当前分支可见文本；需手动更新导出',
            'default_enabled': False,
        },
        {
            'id': 'nutstore-worklog',
            'name': '坚果云工作日志',
            'kind': 'nutstore-worklog',
            'path': str(home / 'Library' / 'CloudStorage' / '坚果云-981921361@qq.com' / '工作管理' / '工作日志'),
            'description': '坚果云 工作管理/工作日志/YYYYMM.md 按日段落',
        },
    ]


def _extra_probes() -> list[tuple[str, str, str, Path]]:
    home = Path.home()
    return [
        ('cursor', 'Cursor 会话', 'generic-dir', home / '.cursor'),
        ('windsurf', 'Windsurf 会话', 'generic-dir', home / '.codeium' / 'windsurf'),
        ('opencode', 'OpenCode 会话', 'generic-dir', home / '.local' / 'share' / 'opencode'),
        ('gemini-cli', 'Gemini CLI 会话', 'generic-dir', home / '.gemini' / 'tmp'),
    ]


def _has_chatgpt_export(path: Path) -> bool:
    try:
        if path.is_file():
            return path.suffix.lower() == '.json'
        if not path.is_dir():
            return False
        for child in path.iterdir():
            if child.is_file() and child.suffix.lower() == '.json':
                return True
            if child.is_dir():
                for nested in child.iterdir():
                    if nested.is_file() and nested.name.startswith('conversations') and nested.suffix.lower() == '.json':
                        return True
    except OSError:
        return False
    return False


def _detect_source(item: dict[str, Any]) -> bool:
    raw = str(item.get('path') or '').strip()
    if not raw:
        return False
    path = Path(raw).expanduser()
    try:
        if item.get('kind') == 'chatgpt-export':
            return _has_chatgpt_export(path)
        return path.is_dir()
    except OSError:
        return False


def _memory_base(pipeline) -> Path | None:
    notes = getattr(pipeline, 'notes', None)
    if notes is None:
        return None
    base = Path(notes).parent
    if LEGACY_NAME in str(base):
        return None
    return base


def _hub_dir(pipeline) -> Path | None:
    base = _memory_base(pipeline)
    if base is None:
        return None
    hub = base / '运行环境/统一归档中心'
    return hub if hub.is_dir() else None


@contextmanager
def _config_lock(hub: Path):
    lock_path = hub / '.memory-config.lock'
    fd = os.open(lock_path, os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        with os.fdopen(fd, 'a', encoding='utf-8') as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except BaseException:
        raise


def _save_json_atomic(path: Path, data: Any) -> None:
    if LEGACY_NAME in str(path):
        raise ValueError('拒绝写入历史试用目录')
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.fod-mem-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write('\n')
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _merge_sources(existing: list[dict[str, Any]] | None, runtime_dir: Path, *, discover: bool) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    for item in existing or []:
        if isinstance(item, dict) and item.get('id'):
            by_id[str(item['id'])] = dict(item)

    for spec in _known_sources(runtime_dir):
        sid = spec['id']
        if not discover and sid not in by_id and sid != 'chatgpt':
            continue
        prev = by_id.get(sid, {})
        if prev.get('custom'):
            continue
        entry: dict[str, Any] = {
            'id': sid,
            'name': spec['name'],
            'kind': spec['kind'],
            'path': prev.get('path') or spec['path'],
            'description': spec['description'],
            'custom': False,
        }
        if 'enabled' in prev:
            entry['enabled'] = bool(prev['enabled'])
        elif 'default_enabled' in spec:
            entry['enabled'] = bool(spec['default_enabled'])
        by_id[sid] = entry

    if discover:
        for sid, name, kind, probe_path in _extra_probes():
            if probe_path.exists() and sid not in by_id:
                by_id[sid] = {
                    'id': sid,
                    'name': name,
                    'kind': kind,
                    'path': str(probe_path),
                    'description': '按文件修改时间采集预览，每来源最多 25 个文件',
                    'detected': True,
                    'enabled': False,
                    'custom': False,
                }

    for item in by_id.values():
        item['detected'] = _detect_source(item)
        item.setdefault('enabled', bool(item['detected']))
        item['enabled'] = bool(item['enabled'])
        item['custom'] = bool(item.get('custom', False))

    return sorted(by_id.values(), key=lambda x: (not x.get('detected', False), x.get('custom', False), str(x['id'])))


def _load_config(hub: Path) -> dict[str, Any]:
    cfg_path = hub / 'config.json'
    if cfg_path.exists():
        cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
        if not isinstance(cfg, dict):
            cfg = {}
    else:
        cfg = {'version': 1, 'schedule': {'enabled': False, 'hour': 10, 'minute': 0, 'timezone': 'Asia/Shanghai'}, 'selected_cli': 'hermes', 'clis': [], 'sources': []}
    cfg.setdefault('version', 1)
    cfg.setdefault('sources', [])
    return cfg


def _public_source(item: dict[str, Any]) -> dict[str, Any]:
    return {
        'id': str(item.get('id', '')),
        'name': str(item.get('name', '')),
        'kind': str(item.get('kind', 'generic-dir')),
        'path': daily_runner._redact(str(item.get('path', ''))),
        'description': str(item.get('description', '')),
        'detected': bool(item.get('detected', False)),
        'enabled': bool(item.get('enabled', False)),
        'custom': bool(item.get('custom', False)),
    }


def _read_last_run(hub: Path) -> dict[str, Any] | None:
    path = hub / 'last-run.json'
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    sources_summary: dict[str, dict[str, Any]] = {}
    raw_sources = raw.get('sources')
    if isinstance(raw_sources, dict):
        for sid, info in raw_sources.items():
            if not isinstance(info, dict):
                continue
            sources_summary[str(sid)] = {
                'status': str(info.get('status') or 'unknown'),
                'count': int(info.get('count') or 0),
                'filesScanned': int(info.get('files_scanned') or 0),
            }
    failed = raw.get('failed_sources')
    failed_list = [str(x) for x in failed] if isinstance(failed, list) else []
    error = daily_runner._clip(raw.get('error', ''), 200) if raw.get('error') else ''
    return {
        'targetDate': str(raw.get('target_date') or ''),
        'trigger': str(raw.get('trigger') or ''),
        'status': str(raw.get('status') or 'unknown'),
        'startedAt': str(raw.get('started_at') or ''),
        'finishedAt': str(raw.get('finished_at') or ''),
        'selectedCli': str(raw.get('selected_cli') or ''),
        'addedCount': int(raw.get('added_count') or 0),
        'skipReason': str(raw.get('skip_reason') or ''),
        'failedSources': failed_list,
        'error': error,
        'sources': sources_summary,
    }


def _memory_status(pipeline, base: Path) -> dict[str, Any]:
    notes = Path(pipeline.notes)
    notes_exists = notes.is_dir()
    ledger_dir = notes / '工作日结'
    daily_dir = notes / 'soundlog/daily'
    ledger_count = sum(1 for p in ledger_dir.glob('????-??-??.md') if p.is_file()) if ledger_dir.is_dir() else 0
    daily_count = sum(1 for p in daily_dir.glob('????-??-??.md') if p.is_file()) if daily_dir.is_dir() else 0
    db_path = base / '运行环境/配置/memory.db'
    db_exists = db_path.is_file()
    db_size_mb = round(db_path.stat().st_size / (1024 * 1024), 2) if db_exists else None
    entity_count = None
    index_ready = False
    if db_exists:
        conn = None
        try:
            uri = f'file:{quote(str(db_path.resolve()))}?mode=ro'
            conn = sqlite3.connect(uri, uri=True, timeout=1.0)
            row = conn.execute('SELECT COUNT(*) FROM entity').fetchone()
            if row is not None:
                entity_count = int(row[0])
                index_ready = True
        except (sqlite3.Error, OSError, ValueError):
            index_ready = False
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
    return {
        'notesExists': notes_exists,
        'notesPath': daily_runner._redact(str(notes)),
        'ledgerCount': ledger_count,
        'dailyCount': daily_count,
        'dbExists': db_exists,
        'dbSizeMB': db_size_mb,
        'indexReady': index_ready,
        'entityCount': entity_count,
    }


def state_view(pipeline) -> dict[str, Any]:
    base = _memory_base(pipeline)
    hub = _hub_dir(pipeline)
    target, dates = daily_runner.available_days(pipeline)
    if base is None or hub is None:
        return {
            'available': False,
            'error': '未找到正式 FarmersMemory 归档中心目录，请检查储存位置。',
            'sources': [],
            'lastRun': None,
            'memoryStatus': None,
            'targetDate': target,
            'availableDates': dates[::-1],
        }
    cfg = _load_config(hub)
    sources = _merge_sources(cfg.get('sources', []), base / '运行环境', discover=False)
    return {
        'available': True,
        'sources': [_public_source(item) for item in sources],
        'lastRun': _read_last_run(hub),
        'memoryStatus': _memory_status(pipeline, base),
        'targetDate': target,
        'availableDates': dates[::-1],
    }


def scan_sources(pipeline) -> dict[str, Any]:
    base = _memory_base(pipeline)
    hub = _hub_dir(pipeline)
    if base is None or hub is None:
        raise ValueError('未找到正式 FarmersMemory 归档中心目录')
    with _config_lock(hub):
        cfg = _load_config(hub)
        cfg['sources'] = _merge_sources(cfg.get('sources', []), base / '运行环境', discover=True)
        cfg['updated_at'] = _now_iso()
        _save_json_atomic(hub / 'config.json', cfg)
    return state_view(pipeline)


def toggle_source(pipeline, source_id: str, enabled: bool) -> dict[str, Any]:
    if not isinstance(source_id, str) or not source_id.strip():
        raise ValueError('来源标识无效')
    if type(enabled) is not bool:
        raise ValueError('开关状态无效')
    base = _memory_base(pipeline)
    hub = _hub_dir(pipeline)
    if base is None or hub is None:
        raise ValueError('未找到正式 FarmersMemory 归档中心目录')
    with _config_lock(hub):
        cfg = _load_config(hub)
        sources = _merge_sources(cfg.get('sources', []), base / '运行环境', discover=False)
        target = next((item for item in sources if item.get('id') == source_id), None)
        if target is None:
            raise ValueError('未找到指定的会话来源')
        target['enabled'] = enabled
        cfg['sources'] = sources
        cfg['updated_at'] = _now_iso()
        _save_json_atomic(hub / 'config.json', cfg)
    return state_view(pipeline)


def add_source(pipeline, *, name: str, path: str, kind: str = 'generic-dir', description: str = '') -> dict[str, Any]:
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
        raise ValueError('请输入 1 至 80 字的来源名称')
    if not isinstance(path, str) or not path.strip() or '\x00' in path:
        raise ValueError('请输入有效的目录路径')
    if kind not in ALLOWED_KINDS:
        raise ValueError('不支持的来源类型')
    if not isinstance(description, str):
        description = ''
    expanded = Path(path.strip()).expanduser()
    if not expanded.is_absolute():
        raise ValueError('来源路径须为绝对路径（可用 ~ 开头）')
    if LEGACY_NAME in str(expanded):
        raise ValueError('不能添加历史试用目录作为正式来源')
    base = _memory_base(pipeline)
    hub = _hub_dir(pipeline)
    if base is None or hub is None:
        raise ValueError('未找到正式 FarmersMemory 归档中心目录')
    clean_name = name.strip()
    clean_path = str(expanded)
    slug = re.sub(r'[^a-z0-9]+', '-', clean_name.lower()).strip('-') or 'source'
    with _config_lock(hub):
        cfg = _load_config(hub)
        sources = _merge_sources(cfg.get('sources', []), base / '运行环境', discover=False)
        existing_ids = {str(item.get('id')) for item in sources}
        existing_paths = {str(Path(str(item.get('path') or '')).expanduser()) for item in sources}
        if clean_path in existing_paths:
            raise ValueError('该目录已在来源列表中')
        sid = f'custom-{slug}'
        suffix = 2
        while sid in existing_ids:
            sid = f'custom-{slug}-{suffix}'
            suffix += 1
        new_item = {
            'id': sid,
            'name': clean_name,
            'kind': kind,
            'path': clean_path,
            'description': description.strip()[:160] or '自定义本机来源目录',
            'custom': True,
            'enabled': True,
        }
        new_item['detected'] = _detect_source(new_item)
        sources.append(new_item)
        cfg['sources'] = _merge_sources(sources, base / '运行环境', discover=False)
        cfg['updated_at'] = _now_iso()
        _save_json_atomic(hub / 'config.json', cfg)
    return state_view(pipeline)


def delete_source(pipeline, source_id: str) -> dict[str, Any]:
    if not isinstance(source_id, str) or not source_id.strip():
        raise ValueError('来源标识无效')
    base = _memory_base(pipeline)
    hub = _hub_dir(pipeline)
    if base is None or hub is None:
        raise ValueError('未找到正式 FarmersMemory 归档中心目录')
    with _config_lock(hub):
        cfg = _load_config(hub)
        sources = _merge_sources(cfg.get('sources', []), base / '运行环境', discover=False)
        target = next((item for item in sources if item.get('id') == source_id), None)
        if target is None:
            raise ValueError('未找到指定的会话来源')
        if not target.get('custom'):
            raise ValueError('内置来源不可删除，可关闭开关停用')
        cfg['sources'] = [item for item in sources if item.get('id') != source_id]
        cfg['updated_at'] = _now_iso()
        _save_json_atomic(hub / 'config.json', cfg)
    return state_view(pipeline)
