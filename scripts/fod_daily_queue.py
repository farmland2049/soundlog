#!/usr/bin/env python3
"""Persistent FIFO queue, multi-date batch worker, stop control, and stale-state recovery for daily publishing."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import time
from typing import Any
from zoneinfo import ZoneInfo

import fod_overview
from soundlog_memory import agent_runner
from soundlog_memory.evidence import day_bounds
from soundlog_memory.pipeline import Pipeline
from soundlog_memory.store import write_json

TIMEZONE = ZoneInfo('Asia/Shanghai')
ROOT = Path(__file__).resolve().parents[1]
VALID_STEPS = ('all', 'ledger', 'publish')
VALID_TRIGGERS = ('manual', 'scheduled', 'retry')
MAX_HISTORY = 25


def _now_iso() -> str:
    return datetime.now(TIMEZONE).isoformat()


def _queue_path(pipeline: Pipeline) -> Path:
    return pipeline.home / 'daily-queue.json'


def _queue_lock_path(pipeline: Pipeline) -> Path:
    return pipeline.home / 'daily-queue.lock'


def _worker_lock_path(pipeline: Pipeline) -> Path:
    return pipeline.home / 'daily-queue-worker.lock'


def _delivery_lock_path(pipeline: Pipeline) -> Path:
    return fod_overview.local(pipeline.home, 'daily-delivery.lock')


@contextmanager
def _queue_lock(pipeline: Pipeline):
    lock_path = _queue_lock_path(pipeline)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_WRONLY | os.O_CREAT, 0o600)
    with os.fdopen(fd, 'a', encoding='utf-8') as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _save_queue_atomic(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.fod-q-')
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


def _load_queue_unlocked(pipeline: Pipeline) -> dict[str, Any]:
    path = _queue_path(pipeline)
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(raw, dict):
                raw.setdefault('paused', False)
                raw.setdefault('workerPid', None)
                raw.setdefault('items', [])
                raw.setdefault('history', [])
                return raw
        except (OSError, ValueError):
            pass
    return {'paused': False, 'workerPid': None, 'items': [], 'history': []}


def _heal_stale_running(pipeline: Pipeline, data: dict[str, Any]) -> bool:
    """Move orphaned 'running' queue items to history if no worker or delivery lock is held."""
    worker_alive = fod_overview.busy(_worker_lock_path(pipeline))
    delivery_alive = fod_overview.busy(_delivery_lock_path(pipeline))
    if worker_alive or delivery_alive:
        return False
    changed = False
    remaining = []
    history = list(data.get('history') or [])
    for item in data.get('items') or []:
        if isinstance(item, dict) and item.get('status') == 'running':
            done = dict(item)
            done['status'] = 'interrupted'
            done['finishedAt'] = done.get('finishedAt') or _now_iso()
            done['error'] = done.get('error') or '后台任务意外中断'
            history.insert(0, done)
            changed = True
        else:
            remaining.append(item)
    if data.get('workerPid') is not None:
        data['workerPid'] = None
        changed = True
    if changed:
        data['items'] = remaining
        data['history'] = history[:MAX_HISTORY]
    return changed


def _pipeline_stuck_info(pipeline: Pipeline) -> dict[str, Any] | None:
    try:
        st = pipeline.state()
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(st, dict):
        return None
    state = st.get('state')
    if state and state != 'idle':
        return {'state': str(state), 'days': list(st.get('days') or [])}
    return None


def queue_view(pipeline: Pipeline) -> dict[str, Any]:
    with _queue_lock(pipeline):
        data = _load_queue_unlocked(pipeline)
        if _heal_stale_running(pipeline, data):
            _save_queue_atomic(_queue_path(pipeline), data)
        items = [dict(x) for x in (data.get('items') or []) if isinstance(x, dict)]
        history = [dict(x) for x in (data.get('history') or []) if isinstance(x, dict)]
        paused = bool(data.get('paused'))
    active = next((x for x in items if x.get('status') == 'running'), None)
    pending = [x for x in items if x.get('status') == 'queued']
    delivery_busy = fod_overview.busy(_delivery_lock_path(pipeline))
    worker_busy = fod_overview.busy(_worker_lock_path(pipeline))
    running = bool(active is not None or delivery_busy or worker_busy)
    stuck = None if running else _pipeline_stuck_info(pipeline)
    return {
        'paused': paused,
        'running': running,
        'activeItem': active,
        'pending': pending,
        'pendingCount': len(pending),
        'history': history[:10],
        'pipelineStuck': stuck,
    }


def _validate_date(day: str) -> str:
    if not isinstance(day, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day):
        raise ValueError(f'日期格式无效：{day}')
    day_bounds(day)
    today = datetime.now(TIMEZONE).date().isoformat()
    if day >= today:
        raise ValueError(f'请选择昨天或更早的日期（{day}）')
    return day


def spawn_worker(pipeline: Pipeline) -> int | None:
    """Launch detached queue worker if not already running."""
    if fod_overview.busy(_worker_lock_path(pipeline)):
        return None
    runtime = pipeline.home / 'daily-runs'
    runtime.mkdir(parents=True, exist_ok=True)
    log_path = runtime / 'queue-worker.log'
    cmd = [
        '/usr/bin/python3',
        str(Path(__file__).resolve()),
        'worker',
        '--root',
        str(getattr(pipeline, 'code', pipeline.root)),
    ]
    env = dict(os.environ)
    env['PATH'] = agent_runner.background_path()
    env['TZ'] = 'Asia/Shanghai'
    with os.fdopen(os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), 'ab') as log:
        proc = subprocess.Popen(
            cmd,
            cwd=getattr(pipeline, 'code', pipeline.root),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    return proc.pid


def _request_lock(pipeline, day, step):
    day_bounds(day)
    if step not in VALID_STEPS:
        raise ValueError('不支持的执行步骤')
    return fod_overview.local(pipeline.home, f'daily-request-{day}-{step}.lock')


@contextmanager
def reserve_request(pipeline, day, step):
    """Serialize direct requests with queue admission, including the preflight window."""
    with _request_lock(pipeline, day, step).open('a') as handle:
        with _queue_lock(pipeline):
            data = _load_queue_unlocked(pipeline)
            if _heal_stale_running(pipeline, data):
                _save_queue_atomic(_queue_path(pipeline), data)
            reserved = not any(
                item.get('date') == day and item.get('step', 'all') == step
                and item.get('status') in ('queued', 'running')
                for item in data['items'] if isinstance(item, dict)
            )
            if reserved:
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    reserved = False
        yield reserved


def enqueue(
    pipeline: Pipeline,
    dates: list[str],
    *,
    trigger: str = 'manual',
    step: str = 'all',
    start_worker: bool = True,
) -> dict[str, Any]:
    if trigger not in VALID_TRIGGERS:
        raise ValueError('无效的触发类型')
    if step not in VALID_STEPS:
        raise ValueError('不支持的执行步骤')
    if not isinstance(dates, list) or not dates:
        raise ValueError('请至少选择一个日期')
    if len(dates) > 31:
        raise ValueError('单次最多选择 31 个日期入队')
    clean_dates: list[str] = []
    seen: set[str] = set()
    for raw in dates:
        d = _validate_date(raw)
        if d not in seen:
            seen.add(d)
            clean_dates.append(d)

    added: list[dict[str, Any]] = []
    skipped: list[str] = []
    should_spawn = False
    with _queue_lock(pipeline):
        data = _load_queue_unlocked(pipeline)
        _heal_stale_running(pipeline, data)
        existing_keys = {
            (str(x.get('date')), str(x.get('step', 'all')))
            for x in (data.get('items') or [])
            if isinstance(x, dict) and x.get('status') in ('queued', 'running')
        }
        now = _now_iso()
        for d in clean_dates:
            if (d, step) in existing_keys or fod_overview.busy(_request_lock(pipeline, d, step)):
                skipped.append(d)
                continue
            item = {
                'id': f"q-{datetime.now(TIMEZONE).strftime('%Y%m%d%H%M%S')}-{secrets.token_hex(3)}",
                'date': d,
                'trigger': trigger,
                'step': step,
                'status': 'queued',
                'enqueuedAt': now,
            }
            data['items'].append(item)
            existing_keys.add((d, step))
            added.append(item)
        _save_queue_atomic(_queue_path(pipeline), data)
        should_spawn = start_worker and not data.get('paused') and any(
            x.get('status') == 'queued' for x in data['items']
        )

    if should_spawn:
        spawn_worker(pipeline)
    return {'added': added, 'skipped': skipped, 'queue': queue_view(pipeline)}


def remove_item(pipeline: Pipeline, item_id: str) -> dict[str, Any]:
    if not isinstance(item_id, str) or not item_id.strip():
        raise ValueError('任务标识无效')
    with _queue_lock(pipeline):
        data = _load_queue_unlocked(pipeline)
        _heal_stale_running(pipeline, data)
        found = next((x for x in data['items'] if x.get('id') == item_id), None)
        if found is None:
            raise ValueError('未找到该排队任务')
        if found.get('status') == 'running':
            raise ValueError('任务正在运行，请使用「停止当前发布」')
        data['items'] = [x for x in data['items'] if x.get('id') != item_id]
        _save_queue_atomic(_queue_path(pipeline), data)
    return queue_view(pipeline)


def clear_pending(pipeline: Pipeline) -> dict[str, Any]:
    with _queue_lock(pipeline):
        data = _load_queue_unlocked(pipeline)
        _heal_stale_running(pipeline, data)
        data['items'] = [x for x in data['items'] if x.get('status') == 'running']
        _save_queue_atomic(_queue_path(pipeline), data)
    return queue_view(pipeline)


def set_paused(pipeline: Pipeline, paused: bool, *, resume_worker: bool = True) -> dict[str, Any]:
    if type(paused) is not bool:
        raise ValueError('暂停状态无效')
    should_spawn = False
    with _queue_lock(pipeline):
        data = _load_queue_unlocked(pipeline)
        _heal_stale_running(pipeline, data)
        data['paused'] = paused
        _save_queue_atomic(_queue_path(pipeline), data)
        should_spawn = (not paused) and resume_worker and any(
            x.get('status') == 'queued' for x in data['items']
        )
    if should_spawn:
        spawn_worker(pipeline)
    return queue_view(pipeline)


def _reset_pipeline_state_unlocked(pipeline: Pipeline, only_days: list[str] | None = None) -> dict[str, Any]:
    with pipeline.lock():
        st = pipeline.state()
        if not isinstance(st, dict) or st.get('state') == 'idle':
            return {'reset': False, 'previousState': st.get('state') if isinstance(st, dict) else None, 'previousDays': []}
        prev_state = st.get('state')
        prev_days = list(st.get('days') or [])
        if only_days is not None and prev_days and set(prev_days) != set(only_days):
            return {'reset': False, 'previousState': prev_state, 'previousDays': prev_days}
        preserved = {
            k: v for k, v in st.items()
            if k in (
                'basicMemoryDayHashes',
                'dayHashes',
                'basicMemorySnapshots',
                'analysisSnapshot',
                'lastProducts',
                'lastTaskVersion',
                'resultId',
            )
        }
        preserved['state'] = 'idle'
        write_json(pipeline.home / 'state.json', preserved)
    return {'reset': True, 'previousState': prev_state, 'previousDays': prev_days}


def reset_stale_pipeline(pipeline: Pipeline) -> dict[str, Any]:
    if fod_overview.busy(_delivery_lock_path(pipeline)):
        raise ValueError('当前有发布任务正在运行，请先停止后再复位')
    res = _reset_pipeline_state_unlocked(pipeline)
    marker = pipeline.home / 'active-daily-analysis.json'
    if marker.is_file():
        try:
            m = json.loads(marker.read_text(encoding='utf-8'))
            if m.get('interrupted') or m.get('cancelled'):
                marker.unlink(missing_ok=True)
        except (OSError, ValueError):
            marker.unlink(missing_ok=True)
    return {**res, 'queue': queue_view(pipeline)}


def _is_our_daily_process(pid: int) -> bool:
    if not isinstance(pid, int) or pid <= 1 or pid == os.getpid():
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        out = subprocess.check_output(['/bin/ps', '-o', 'command=', '-p', str(pid)], text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return False
    return any(tok in out for tok in ('soundlog_daily_runner.py', 'fod_daily_queue.py', 'fod_daily_flow.py'))


def _terminate_pid(pid: int) -> bool:
    if not _is_our_daily_process(pid):
        return False
    try:
        pgid = os.getpgid(pid)
    except OSError:
        pgid = None
    try:
        if pgid and pgid != os.getpgid(os.getpid()):
            os.killpg(pgid, signal.SIGTERM)
        else:
            os.kill(pid, signal.SIGTERM)
    except OSError:
        return False
    deadline = time.monotonic() + 2.5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        time.sleep(0.1)
    try:
        if pgid and pgid != os.getpgid(os.getpid()):
            os.killpg(pgid, signal.SIGKILL)
        else:
            os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
    return True


def stop_current(pipeline: Pipeline, *, pause_queue: bool = True) -> dict[str, Any]:
    import fod_daily_flow

    pids: list[int] = []
    active_day: str | None = None
    marker = pipeline.home / 'active-daily-analysis.json'
    if marker.is_file():
        try:
            m = json.loads(marker.read_text(encoding='utf-8'))
            if m.get('phase') == 'app' and fod_overview.busy(_delivery_lock_path(pipeline)):
                raise RuntimeError('请在 WorkBuddy App 内停止该任务，随后结束本次发布协调。')
            if isinstance(m.get('pid'), int):
                pids.append(m['pid'])
            if isinstance(m.get('date'), str):
                active_day = m['date']
        except (OSError, ValueError):
            pass

    with _queue_lock(pipeline):
        data = _load_queue_unlocked(pipeline)
        if pause_queue:
            data['paused'] = True
        if isinstance(data.get('workerPid'), int) and data['workerPid'] not in pids:
            pids.append(data['workerPid'])
        for item in data.get('items') or []:
            if isinstance(item, dict) and item.get('status') == 'running' and not active_day:
                active_day = item.get('date')
        _save_queue_atomic(_queue_path(pipeline), data)

    stopped_pids: list[int] = []
    for pid in pids:
        if _terminate_pid(pid):
            stopped_pids.append(pid)

    # Give lock holders a brief moment to release after SIGTERM/SIGKILL
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline and fod_overview.busy(_delivery_lock_path(pipeline)):
        time.sleep(0.1)

    if marker.exists():
        write_json(marker, {'interrupted': True, 'cancelled': True})

    with _queue_lock(pipeline):
        data = _load_queue_unlocked(pipeline)
        remaining = []
        history = list(data.get('history') or [])
        for item in data.get('items') or []:
            if isinstance(item, dict) and item.get('status') == 'running':
                done = dict(item)
                done['status'] = 'cancelled'
                done['finishedAt'] = _now_iso()
                done['error'] = '已手动停止'
                history.insert(0, done)
                active_day = active_day or done.get('date')
            else:
                remaining.append(item)
        data['items'] = remaining
        data['history'] = history[:MAX_HISTORY]
        data['workerPid'] = None
        _save_queue_atomic(_queue_path(pipeline), data)

    if active_day and re.fullmatch(r'\d{4}-\d{2}-\d{2}', active_day):
        log_path = pipeline.home / 'daily-runs' / f'{active_day}.log'
        try:
            fod_daily_flow._append_flow_event(log_path, 'done', '已手动停止', '用户已手动停止当前发布任务', is_error=True)
        except OSError:
            pass
        receipt = pipeline.home / 'daily-runs' / f'{active_day}.json'
        if receipt.is_file():
            try:
                rec = json.loads(receipt.read_text(encoding='utf-8'))
                if isinstance(rec, dict) and rec.get('state') == 'running':
                    rec['state'] = 'cancelled'
                    rec['error'] = '已手动停止'
                    rec['checkedAt'] = _now_iso()
                    write_json(receipt, rec)
            except (OSError, ValueError):
                pass

    reset_info = {'reset': False}
    if not fod_overview.busy(_delivery_lock_path(pipeline)):
        reset_info = _reset_pipeline_state_unlocked(pipeline)

    return {
        'stopped': bool(stopped_pids or active_day),
        'stoppedPids': stopped_pids,
        'activeDay': active_day,
        'resetPipeline': bool(reset_info.get('reset')),
        'queue': queue_view(pipeline),
    }


def _pop_next_item(pipeline: Pipeline, on_empty=None) -> dict[str, Any] | None:
    with _queue_lock(pipeline):
        data = _load_queue_unlocked(pipeline)
        if data.get('paused'):
            data['workerPid'] = None
            _save_queue_atomic(_queue_path(pipeline), data)
            if on_empty:
                on_empty()
            return None
        data['workerPid'] = os.getpid()
        for item in data.get('items') or []:
            if isinstance(item, dict) and item.get('status') == 'queued':
                item['status'] = 'running'
                item['startedAt'] = _now_iso()
                _save_queue_atomic(_queue_path(pipeline), data)
                return dict(item)
        data['workerPid'] = None
        _save_queue_atomic(_queue_path(pipeline), data)
        if on_empty:
            on_empty()
        return None


def _finish_item(pipeline: Pipeline, item_id: str, *, status: str, result_state: str = '', error: str = '') -> None:
    with _queue_lock(pipeline):
        data = _load_queue_unlocked(pipeline)
        remaining = []
        history = list(data.get('history') or [])
        for item in data.get('items') or []:
            if isinstance(item, dict) and item.get('id') == item_id:
                done = dict(item)
                done['status'] = status
                done['finishedAt'] = _now_iso()
                if result_state:
                    done['resultState'] = result_state
                if error:
                    done['error'] = error
                history.insert(0, done)
            else:
                remaining.append(item)
        data['items'] = remaining
        data['history'] = history[:MAX_HISTORY]
        _save_queue_atomic(_queue_path(pipeline), data)


def run_worker(pipeline: Pipeline, *, work_log: Path | None = None, cli: str | None = None) -> int:
    import fod_daily_flow
    import soundlog_daily_runner as daily_runner

    lock_path = _worker_lock_path(pipeline)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open('a', encoding='utf-8') as lock_handle:
        try:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        try:
            while True:
                # Wait briefly if an external runner currently holds daily-delivery.lock
                while fod_overview.busy(_delivery_lock_path(pipeline)):
                    with _queue_lock(pipeline):
                        if _load_queue_unlocked(pipeline).get('paused'):
                            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)
                            return 0
                    time.sleep(0.5)
                # Release before allowing a new enqueue to observe the empty queue.
                item = _pop_next_item(pipeline, lambda: fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN))
                if item is None:
                    return 0
                try:
                    cfg = daily_runner._agent_config(pipeline)
                    resolved_log = work_log or daily_runner._work_log(cfg)
                    resolved_cli = cli or (
                        daily_runner._configured_cli(cfg)
                        if getattr(pipeline, 'code', pipeline.root) == ROOT
                        else daily_runner.DEFAULT_CLI
                    )
                    res = fod_daily_flow.run_flow(
                        pipeline,
                        item['date'],
                        resolved_log,
                        trigger=item.get('trigger', 'manual'),
                        cli=resolved_cli,
                        step=item.get('step', 'all'),
                        ensure_daily=True,
                        _from_worker=True,
                    )
                    _finish_item(
                        pipeline,
                        item['id'],
                        status='completed',
                        result_state=str(res.get('state') or 'published'),
                    )
                except Exception as exc:
                    _finish_item(
                        pipeline,
                        item['id'],
                        status='failed',
                        error=fod_daily_flow.redact_text(str(exc), 200),
                    )
                    # Prevent a single failed day from blocking subsequent queued days
                    if not fod_overview.busy(_delivery_lock_path(pipeline)):
                        _reset_pipeline_state_unlocked(pipeline, only_days=[item['date']])
        finally:
            with _queue_lock(pipeline):
                data = _load_queue_unlocked(pipeline)
                if data.get('workerPid') == os.getpid():
                    data['workerPid'] = None
                    _save_queue_atomic(_queue_path(pipeline), data)
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='cmd', required=True)
    w = sub.add_parser('worker')
    w.add_argument('--root', type=Path, default=ROOT)
    w.add_argument('--work-log', type=Path)
    w.add_argument('--cli', choices=agent_runner.PUBLISH_AGENTS)
    args = parser.parse_args()
    pipeline = Pipeline(args.root)
    if args.cmd == 'worker':
        return run_worker(pipeline, work_log=args.work_log, cli=args.cli)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
