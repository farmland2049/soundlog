#!/usr/bin/env python3
"""Mode A unified daily flow: ledger archive -> audio extraction -> FOD daily publish."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from zoneinfo import ZoneInfo

import fod_overview
import fod_storage as st
from soundlog_memory import agent_runner, basic_memory_daily, product_view
from soundlog_memory.evidence import day_bounds, digest as ev_digest
from soundlog_memory.pipeline import Pipeline
from soundlog_memory.products import load_request
from soundlog_memory.scenes import digest_bytes
from soundlog_memory.store import write_json
from soundlog_pipeline import resolve_work_log

QUIET_PREFIX = 'fod-daily:quiet-'
LEGACY_LABEL = 'com.qqiang.basicmemory.daily-archive'
TIMEZONE = ZoneInfo('Asia/Shanghai')
ROOT = Path(__file__).resolve().parents[1]
ENTRY_START = re.compile(r'^<!-- entry:(.+):start -->$', re.M)
QUIET_BLOCK = re.compile(
    r'<!-- entry:fod-daily:quiet-[^:]+:start -->.*?<!-- entry:fod-daily:quiet-[^:]+:end -->',
    re.S,
)
FRONTMATTER = re.compile(r'^---\r?\n.*?\r?\n---\r?\n?', re.S)
_SECRET_PATTERNS = (
    re.compile(r'-----BEGIN [A-Z0-9 ]+PRIVATE KEY-----.*?-----END [A-Z0-9 ]+PRIVATE KEY-----', re.S),
    re.compile(r'(?i)(bearer\s+)[A-Za-z0-9._\-+/=]{12,}'),
    re.compile(r'\b(?:sk|pk|rk)-[A-Za-z0-9_\-]{16,}\b'),
    re.compile(r'\bgh[pousr]_[A-Za-z0-9]{20,}\b'),
    re.compile(r'\bAIza[0-9A-Za-z_\-]{20,}\b'),
    re.compile(r'(?i)((?:api[_-]?key|access[_-]?token|token|secret|password)\s*[=:]\s*)["\']?[^\s"\',;}]{8,}'),
)


def redact_text(text: str, limit: int = 240) -> str:
    """Strip secrets, collapse home/user directory prefixes, and clip length."""
    cleaned = str(text or '')
    for idx, pattern in enumerate(_SECRET_PATTERNS):
        if idx in (1, 5):
            cleaned = pattern.sub(r'\1[REDACTED]', cleaned)
        else:
            cleaned = pattern.sub('[REDACTED]', cleaned)
    try:
        home = str(Path.home())
        if home and home != '/':
            cleaned = cleaned.replace(home, '~')
    except OSError:
        pass
    cleaned = re.sub(r'/Users/[^/\s"\']+/', '~/', cleaned)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    return cleaned if len(cleaned) <= limit else cleaned[:limit - 1] + '…'


@contextmanager
def _writer_lock(notes: Path):
    lock_candidates = [
        notes.parent / '运行环境/.memory-writer.lock',
        notes.parent / '.memory-writer.lock',
    ]
    lock_path = lock_candidates[0] if lock_candidates[0].parent.is_dir() else lock_candidates[1]
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def ensure_quiet_ledger(notes: Path, day: str) -> bool:
    """Create a factual idle-day ledger marker exclusively without overwriting existing files."""
    day_bounds(day)
    if notes is None or not notes.is_dir():
        return False
    notes = Path(notes).resolve()
    ledger_dir = notes / '工作日结'
    if ledger_dir.is_symlink() or (ledger_dir.exists() and ledger_dir.resolve() != ledger_dir):
        raise ValueError('工作日结目录包含符号链接')
    target = ledger_dir / f'{day}.md'
    if target.is_symlink() or (target.exists() and target.resolve() != target):
        raise ValueError('目标日结路径包含符号链接')
    if target.exists():
        return False
    ledger_dir.mkdir(parents=True, exist_ok=True)
    today_label = datetime.now(TIMEZONE).strftime('%Y-%m-%d')
    entry_id = f'quiet-{day}'
    content = (
        f"---\ntitle: '{day}'\ntype: work_ledger\nscope: work-history\n"
        f"event_date: {day}\ntags:\n- work-ledger\n- daily-summary\n---\n\n"
        f"# {day} agent 工作日结\n\n"
        f"- 结账日期：{today_label}（北京时间）。\n\n"
        f"## 日常归档留痕\n\n"
        f"<!-- entry:fod-daily:{entry_id}:start -->\n"
        f"### 当日自动归档巡检\n"
        f"- 来源：`fod-daily` / `{entry_id}`\n"
        f"- 做了什么：已完成当日多端会话自动巡检，无新增实质会话事项。\n"
        f"- 证据边界：系统自动巡检留痕，不虚构未发生的活动。\n"
        f"<!-- entry:fod-daily:{entry_id}:end -->\n"
    )
    with _writer_lock(notes):
        if target.is_symlink():
            raise ValueError('目标日结路径包含符号链接')
        try:
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            return False
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(content)
    return True


def _is_quiet_content(raw: str, day: str | None = None) -> bool:
    keys = ENTRY_START.findall(raw)
    if not keys or any(not key.startswith(QUIET_PREFIX) for key in keys):
        return False
    body = FRONTMATTER.sub('', raw, count=1)
    body = QUIET_BLOCK.sub('', body)
    allowed_h1 = f'# {day} agent 工作日结' if day else None
    residual = []
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped == '## 日常归档留痕':
            continue
        if allowed_h1 and stripped == allowed_h1:
            continue
        if not allowed_h1 and re.fullmatch(r'# \d{4}-\d{2}-\d{2} agent 工作日结', stripped):
            continue
        if stripped.startswith('- 结账日期：'):
            continue
        residual.append(stripped)
    return not residual


def is_quiet_only(sources: dict, *, ledger_step: dict | None = None) -> bool:
    """True only when no source is unreadable, ledger had no failures, and no real content exists."""
    if isinstance(ledger_step, dict):
        if ledger_step.get('state') in ('failed', 'partial'):
            return False
        if ledger_step.get('failedSources'):
            return False
    day = sources.get('date')
    if sources.get('audio', {}).get('state') in ('available', 'unreadable'):
        return False
    if sources.get('workLog', {}).get('state') in ('available', 'unreadable'):
        return False
    if any(event.get('state') in ('available', 'unreadable') for event in sources.get('events', [])):
        return False
    ledger = sources.get('workLedger', {})
    summary = sources.get('dailySummary', {})
    if ledger.get('state') == 'unreadable' or summary.get('state') == 'unreadable':
        return False
    if ledger.get('state') == 'available' and not _is_quiet_content(ledger.get('content', ''), day):
        return False
    if summary.get('state') == 'available':
        if summary.get('path') != ledger.get('path') or ledger.get('state') != 'available':
            if not _is_quiet_content(summary.get('content', ''), day):
                return False
    return True


def _precheck_quiet_inputs(pipeline: Pipeline) -> tuple[dict | None, dict | list, dict | None]:
    features_home = pipeline.root / '记忆库/运行/产品功能'
    derived_path = features_home / 'derived-spec.json'
    links_path = features_home / 'task-links.json'
    existing_derived = None
    if derived_path.is_file():
        existing_derived = json.loads(derived_path.read_text(encoding='utf-8'))
        if not isinstance(existing_derived, dict):
            raise ValueError('现有派生方案格式无效')
    task_links: dict | list = []
    if links_path.is_file():
        task_links = json.loads(links_path.read_text(encoding='utf-8'))
        if not isinstance(task_links, (dict, list)):
            raise ValueError('现有事项关联格式无效')
    previous_view = product_view._latest_view(pipeline)
    return existing_derived, task_links, previous_view


def publish_quiet_day(pipeline: Pipeline, day: str, sources: dict, *, unreadable=()) -> dict:
    """Publish a verified zero-fact delivery, FOD brief, and daily note without invoking an LLM."""
    import soundlog_daily_runner as daily_runner

    with pipeline.lock():
        if pipeline.state()['state'] != 'idle':
            raise ValueError('当前管线有未完成任务，无法发布空日巡检简报')
    existing_derived, task_links, previous = _precheck_quiet_inputs(pipeline)

    overview = f'{day} 已完成每日自动归档巡检，当日无新增录音、客户端会话事项或工作日志记录。'
    if unreadable:
        overview += '（注：部分同日文字来源后台暂不可读，可在工作台设置中核对后按需补发。）'

    req_state = pipeline.prepare_analysis(day, sources, refresh=True, allow_empty=True)
    request = load_request(pipeline.products, req_state['requestId'])
    envelope = {
        'schemaVersion': 1,
        'requestId': request['requestId'],
        'processor': 'fod-daily-flow',
        'results': [
            {
                'key': item['key'],
                'facts': [],
                'coverage': [
                    {
                        'id': ev['id'],
                        'disposition': 'no_function_content',
                        'reason': '无新增录音内容',
                    }
                    for ev in item['material']['utterances']
                ],
            }
            for item in request['items']
        ],
    }
    rid = pipeline.ingest(envelope)['resultId']
    screening = {
        'resultId': rid,
        'reviewer': 'fod-daily-flow',
        'rows': [],
        'dailyReviews': {day: {'overview': overview, 'highlights': []}},
    }
    bundle_res = pipeline.publish(rid, screening)

    if existing_derived is not None:
        pipeline.finish_products(existing_derived, task_links, preserve_existing=True)
    else:
        empty_derived = {
            'schemaVersion': 1,
            'reviewer': 'fod-daily-flow',
            'sourceResultId': rid,
            'topics': [],
            'topicRelations': [],
            'cleanDocuments': [],
            'marks': [],
            'intents': [],
            'writingPlans': [],
        }
        pipeline.finish_products(empty_derived, task_links, preserve_existing=True)

    spec = dict(previous['spec']) if previous else {'schemaVersion': 1, 'reviewer': 'fod-daily-flow'}
    spec['activities'] = [item for item in spec.get('activities', []) if item.get('date') != day]
    spec['dayBriefs'] = {day: {'bundle': bundle_res['bundle'], 'sections': {'life': overview}}}
    product_view.publish(pipeline.root, spec)

    verified = daily_runner.verify(pipeline, day)
    return {**verified, 'quietDay': True}


def _find_memory_runner(pipeline: Pipeline) -> Path | None:
    memory_root = None
    try:
        memory_root = fod_overview.location(pipeline, st.MEMORY)
    except fod_overview.ERRORS:
        memory_root = None
    if memory_root is None:
        return None
    program = memory_root if pipeline.explicit_notes else pipeline.default_memory
    candidate = program / '运行环境/统一归档中心/daily_runner.py'
    if candidate.is_file() and candidate.resolve() == candidate:
        return candidate
    return None


def run_ledger_step(
    pipeline: Pipeline,
    day: str,
    *,
    trigger: str = 'manual',
    cli: str = 'hermes',
    ensure_daily: bool = True,
) -> dict:
    """Run FarmersMemory daily ledger archive step, or create a quiet marker in isolated fixtures."""
    runner_script = _find_memory_runner(pipeline)
    if runner_script is None:
        if pipeline.code == ROOT and not pipeline.explicit_notes:
            raise ValueError('归档中心程序或数据目录不可用，请检查程序和储存位置')
        created = False
        if ensure_daily and pipeline.notes and pipeline.notes.is_dir():
            created = ensure_quiet_ledger(pipeline.notes, day)
        return {
            'state': 'local_only',
            'addedCount': int(created),
            'placeholderWritten': bool(created),
            'failedSources': [],
            'cli': cli,
        }

    venv_py = runner_script.parents[1] / 'venv/bin/python'
    py = str(venv_py) if venv_py.is_file() and os.access(venv_py, os.X_OK) else sys.executable
    cmd = [py, '-B', str(runner_script), '--date', day, '--trigger', trigger, '--cli', cli]
    if ensure_daily:
        cmd.append('--ensure-ledger')
    env = dict(os.environ)
    env['PATH'] = agent_runner.background_path() + (':' + env['PATH'] if env.get('PATH') else '')
    env['TZ'] = 'Asia/Shanghai'
    env['PYTHONIOENCODING'] = 'utf-8'
    proc = subprocess.run(
        cmd,
        cwd=str(runner_script.parent),
        env=env,
        capture_output=True,
        text=True,
        timeout=660,
    )
    res = None
    if proc.stdout.strip():
        try:
            res = json.loads(proc.stdout)
        except ValueError:
            res = None
    if not isinstance(res, dict):
        detail = redact_text(proc.stderr or proc.stdout or f'退出码 {proc.returncode}', 200)
        raise RuntimeError(f'工作日结归档失败：{detail}')
    if res.get('status') == 'failed':
        raise RuntimeError('工作日结归档失败：' + redact_text(res.get('error') or '未知错误', 200))
    return {
        'state': res.get('status'),
        'addedCount': res.get('added_count'),
        'placeholderWritten': bool(res.get('placeholder_written')),
        'failedSources': res.get('failed_sources', []),
        'cli': res.get('selected_cli') or cli,
    }


def sync_legacy_memory_schedule(pipeline: Pipeline, *, disable_standalone: bool = True, cli: str = 'hermes') -> None:
    """Keep FarmersMemory CLI aligned and disable its standalone LaunchAgent in the live workspace."""
    if getattr(pipeline, 'code', pipeline.root) != ROOT or getattr(pipeline, 'explicit_notes', None):
        return
    runner_script = _find_memory_runner(pipeline)
    if runner_script is None:
        return
    hub_dir = fod_overview.location(pipeline, st.MEMORY) / '运行环境/统一归档中心'
    cfg_path = hub_dir / 'config.json'
    if cfg_path.is_file() and not cfg_path.is_symlink():
        lock_path = hub_dir / '.daily-run.lock'
        with lock_path.open('a') as lock_handle:
            fcntl.flock(lock_handle, fcntl.LOCK_EX)
            try:
                cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
                changed = False
                if any(c.get('id') == cli and c.get('available') and c.get('path') for c in cfg.get('clis', [])):
                    if cfg.get('selected_cli') != cli:
                        cfg['selected_cli'] = cli
                        changed = True
                if disable_standalone:
                    schedule = dict(cfg.get('schedule') or {})
                    if schedule.get('enabled') is not False:
                        schedule['enabled'] = False
                        cfg['schedule'] = schedule
                        changed = True
                if changed:
                    write_json(cfg_path, cfg)
            finally:
                fcntl.flock(lock_handle, fcntl.LOCK_UN)

    if disable_standalone:
        plist = Path.home() / 'Library/LaunchAgents' / f'{LEGACY_LABEL}.plist'
        backup = hub_dir / 'logs' / f'{LEGACY_LABEL}.plist.bak-pre-fod-unified'
        domain = f'gui/{os.getuid()}'
        target = f'{domain}/{LEGACY_LABEL}'
        status_proc = subprocess.run(['/bin/launchctl', 'print', target],
                                     capture_output=True, text=True, timeout=10)
        loaded = status_proc.returncode == 0
        if plist.is_file() or loaded:
            if plist.is_symlink() or backup.is_symlink():
                raise RuntimeError('旧独立定时器配置或备份路径包含符号链接')
            if plist.is_file():
                backup.parent.mkdir(parents=True, exist_ok=True)
                if not backup.exists():
                    shutil.copy2(plist, backup)
            disable_proc = subprocess.run(['/bin/launchctl', 'disable', target],
                                          capture_output=True, text=True, timeout=10)
            if disable_proc.returncode != 0 and 'Could not find service' not in (disable_proc.stderr or ''):
                raise RuntimeError('旧独立定时器禁用失败，已保留其配置以便重试')
            if loaded:
                bootout = subprocess.run(['/bin/launchctl', 'bootout', target],
                                         capture_output=True, text=True, timeout=10)
                if bootout.returncode != 0 and 'Could not find service' not in (bootout.stderr or ''):
                    raise RuntimeError('旧独立定时器停用失败，已保留其配置以便重试')
            if plist.is_file():
                plist.unlink()


def _append_flow_event(log_path: Path, stage: str, label: str, detail: str, *, is_error: bool = False, truncate: bool = False) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    event = {
        'type': 'flow_step',
        'timestamp': datetime.now(TIMEZONE).isoformat(),
        'stage': stage,
        'label': redact_text(label, 40),
        'detail': redact_text(detail, 200),
        'is_error': bool(is_error),
    }
    flags = os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if truncate else os.O_APPEND)
    with os.fdopen(os.open(log_path, flags, 0o600), 'w', encoding='utf-8') as stream:
        stream.write(json.dumps(event, ensure_ascii=False) + '\n')


def sync_archived_audio(pipeline: Pipeline, day: str) -> bool:
    """Sync verified local audio archive for `day` into Basic Memory sources if missing or stale."""
    if pipeline.notes is None or not pipeline.notes.is_dir():
        return False
    index_path = pipeline.audio_archive / 'latest.json'
    if not index_path.is_file() or index_path.is_symlink():
        return False
    try:
        days = json.loads(index_path.read_text(encoding='utf-8')).get('days', {})
    except (OSError, ValueError, TypeError, AttributeError):
        return False
    entry = days.get(day)
    if not isinstance(entry, dict) or not isinstance(entry.get('path'), str) or not isinstance(entry.get('sha256'), str):
        return False
    archive_root = pipeline.audio_archive.resolve()
    candidate = archive_root / entry['path']
    if candidate.is_symlink():
        return False
    try:
        archive_path = candidate.resolve()
        if archive_path.parent != archive_root / day or not archive_path.is_file():
            return False
        if digest_bytes(archive_path) != entry['sha256']:
            return False
        package = json.loads(archive_path.read_text(encoding='utf-8'))
    except (OSError, ValueError, KeyError, TypeError):
        return False
    target = pipeline.notes / 'soundlog/sources' / f'{day}.json'
    need_sync = not target.is_file()
    if not need_sync:
        try:
            _, current = basic_memory_daily.read_sources(pipeline.notes, day)
            targets = {sha: {k: src[k] for k in ('sourceSHA256', 'audio', 'start', 'end')}
                       for sha, src in package['sources'].items()}
            payload = {'schemaVersion': 1, 'date': day, 'sources': targets,
                       'utterances': package['utterances'], 'acoustics': package['acoustics']}
            need_sync = current.get('fingerprint') != ev_digest(payload)
        except (OSError, ValueError, KeyError, TypeError):
            need_sync = True
    if not need_sync:
        return False
    updated = basic_memory_daily.sync_sources(pipeline.notes, archive_root, {day: entry})
    return bool(updated)


def run_flow(
    pipeline: Pipeline,
    day: str,
    work_log: Path,
    *,
    trigger: str = 'manual',
    cli: str = 'hermes',
    step: str = 'all',
    ensure_daily: bool = True,
    _from_worker: bool = False,
) -> dict:
    import fod_daily_queue
    from contextlib import nullcontext

    pipeline.check_location()
    if step in ('all', 'publish') and pipeline.notes is None:
        raise ValueError('未找到正式 FarmersMemory 笔记目录')
    pipeline.home.mkdir(parents=True, exist_ok=True)
    # The worker already owns a persistent running item for this day and step.
    reservation = nullcontext(True) if _from_worker else fod_daily_queue.reserve_request(pipeline, day, step)
    with reservation as accepted:
        if not accepted:
            return {'state': 'duplicate', 'date': day, 'step': step, 'trigger': trigger}
        with (pipeline.home / 'daily-delivery.lock').open('a') as lock_handle:
            try:
                flags = fcntl.LOCK_EX if _from_worker else fcntl.LOCK_EX | fcntl.LOCK_NB
                fcntl.flock(lock_handle, flags)
            except BlockingIOError:
                if trigger != 'scheduled' or _from_worker:
                    raise ValueError('每日发布已在运行')
                result = None
            else:
                result = _run_locked(pipeline, day, work_log, trigger, cli, step, ensure_daily)

    if result is None:
        queued = fod_daily_queue.enqueue(pipeline, [day], trigger='scheduled', step=step, start_worker=True)
        return {'state': 'queued', 'date': day, 'trigger': trigger,
                'checkedAt': datetime.now(TIMEZONE).isoformat(), 'engine': cli,
                'step': step, 'pendingCount': queued['queue']['pendingCount']}
    if not _from_worker:
        try:
            qv = fod_daily_queue.queue_view(pipeline)
            if not qv['paused'] and qv['pendingCount'] > 0:
                fod_daily_queue.spawn_worker(pipeline)
        except (OSError, ValueError, RuntimeError):
            pass
    return result


def _run_locked(pipeline, day, work_log, trigger, cli, step, ensure_daily):
    import soundlog_daily_runner as daily_runner

    marker = pipeline.home / 'active-daily-analysis.json'
    receipt = pipeline.home / 'daily-runs' / f'{day}.json'
    log_path = pipeline.home / 'daily-runs' / f'{day}.log'
    ledger_summary = None
    completed = False
    try:
        write_json(marker, {
            'pid': os.getpid(), 'date': day, 'snapshot': False,
            'phase': 'ledger' if step in ('all', 'ledger') else 'publish',
        })
        has_snapshot = daily_runner._prepare_reading_snapshot(pipeline) if step in ('all', 'publish') else False
        write_json(marker, {
            'pid': os.getpid(), 'date': day, 'snapshot': has_snapshot,
            'phase': 'ledger' if step in ('all', 'ledger') else 'publish',
        })
        if step in ('all', 'ledger'):
            write_json(receipt, {
                'state': 'running', 'date': day, 'trigger': trigger,
                'checkedAt': datetime.now(TIMEZONE).isoformat(),
                'engine': cli, 'stage': 'ledger', 'unreadableSources': [],
            })
            _append_flow_event(log_path, 'prepare', '日结归档', '开始执行 FarmersMemory 多端会话日结归档', truncate=True)
            try:
                ledger_summary = run_ledger_step(pipeline, day, trigger=trigger, cli=cli, ensure_daily=ensure_daily)
            except Exception as error:
                clipped = redact_text(error, 240)
                if step == 'ledger':
                    _append_flow_event(log_path, 'prepare', '日结归档失败', clipped, is_error=True)
                    write_json(receipt, {
                        'state': 'failed', 'date': day, 'trigger': trigger,
                        'checkedAt': datetime.now(TIMEZONE).isoformat(),
                        'engine': cli, 'failedStep': 'ledger', 'unreadableSources': [],
                        'error': clipped,
                    })
                    raise
                _append_flow_event(log_path, 'prepare', '日结归档失败（已跳过）', clipped, is_error=True)
                ledger_summary = {
                    'state': 'failed',
                    'addedCount': 0,
                    'placeholderWritten': False,
                    'failedSources': [],
                    'cli': cli,
                    'error': clipped,
                }
            except BaseException:
                _append_flow_event(log_path, 'prepare', '日结归档中断', '流程被中断', is_error=True)
                write_json(receipt, {
                    'state': 'failed', 'date': day, 'trigger': trigger,
                    'checkedAt': datetime.now(TIMEZONE).isoformat(),
                    'engine': cli, 'failedStep': 'ledger', 'unreadableSources': [],
                    'error': '流程被中断',
                })
                raise
            if ledger_summary.get('state') != 'failed':
                added = ledger_summary.get('addedCount')
                detail = (
                    '已写入空日巡检留痕' if ledger_summary.get('placeholderWritten')
                    else (f'新增 {added} 条日结' if added else '无新增实质会话')
                )
                failed_count = len(ledger_summary.get('failedSources') or ())
                if failed_count:
                    detail += f'（{failed_count} 个来源采集未完成）'
                _append_flow_event(log_path, 'prepare', '日结归档完成', detail, is_error=bool(failed_count))
            if step == 'ledger':
                result = {
                    'state': ledger_summary['state'],
                    'date': day,
                    'step': 'ledger',
                    'trigger': trigger,
                    'checkedAt': datetime.now(TIMEZONE).isoformat(),
                    'engine': cli,
                    'unreadableSources': [],
                    'ledgerStep': ledger_summary,
                }
                write_json(receipt, result)
                completed = True
            else:
                write_json(marker, {'pid': os.getpid(), 'date': day, 'snapshot': has_snapshot, 'phase': 'publish'})
        if not completed:
            result = daily_runner.deliver(
                pipeline,
                day,
                work_log,
                trigger=trigger,
                cli=cli,
                ensure_daily=ensure_daily,
                ledger_step=ledger_summary,
                _lock_held=True,
                _append_log=(step == 'all'),
                _sync_audio=True,
            )
            completed = True
    except BaseException:
        if marker.exists():
            write_json(marker, {'interrupted': True})
        raise
    finally:
        if completed:
            marker.unlink(missing_ok=True)
    return result


def main():
    import soundlog_daily_runner as daily_runner

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--work-log', type=Path)
    parser.add_argument('--date')
    parser.add_argument('--trigger', choices=('scheduled', 'manual'), default='manual')
    parser.add_argument('--cli', choices=agent_runner.PUBLISH_AGENTS, default=daily_runner.DEFAULT_CLI)
    parser.add_argument('--step', choices=('all', 'ledger', 'publish'), default='all')
    parser.add_argument('--no-empty-day', action='store_true')
    args = parser.parse_args()
    if args.date:
        day_bounds(args.date)
    day = args.date or (datetime.now(TIMEZONE).date() - timedelta(days=1)).isoformat()
    pipeline = Pipeline(args.root)
    work_log = resolve_work_log(args.work_log, parser)
    try:
        result = run_flow(
            pipeline,
            day,
            work_log,
            trigger=args.trigger,
            cli=args.cli,
            step=args.step,
            ensure_daily=not args.no_empty_day,
        )
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        parser.exit(1, f'统一每日流水线失败：{redact_text(error, 200)}\n')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
