"""Hold the same FOD locks across a desktop agent's separate shell calls."""
import argparse
from datetime import datetime, timedelta
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import selectors
import subprocess
import sys
import time

import fod_daily_queue as queue
from fod_overview import busy, local
from soundlog_memory import daily_archive, product_view
from soundlog_memory.pipeline import Pipeline
from soundlog_memory.store import write_json


def verified(pipeline, day):
    with pipeline.lock():
        bundle = product_view.delivery_days(pipeline.delivery).get(day)
        if not bundle or pipeline.state()['state'] != 'idle':
            return False
        if product_view.missing_delivery_days(pipeline, {day: bundle}):
            return False
        return daily_archive.statuses(pipeline, {day: bundle})[day]['state'] == 'archived'


def preflight(pipeline, day, *, check_sources=None):
    """Decide whether a workbench-managed desktop run should reuse or recheck."""
    if check_sources is None:
        from soundlog_daily_runner import check_work_log
        check_sources = check_work_log
    if busy(local(pipeline.home, 'daily-delivery.lock')) or busy(local(pipeline.home, 'pipeline.lock')):
        return {'date': day, 'state': 'busy'}
    summary = check_sources(pipeline, day)
    sources = summary['sources']
    comparable = summary['analysisMode'] in ('published', 'reused')
    unchanged = comparable and all(sources.get(kind, {}).get('changed') is False
                                   for kind in ('audio', 'workLedger', 'workLog'))
    if not verified(pipeline, day):
        state = 'pending'
    elif unchanged:
        state = 'reusable'
    else:
        state = 'recheck'
    return {'date': day, 'state': state, 'sources': sources,
            'archive': summary['archive'], 'analysisMode': summary['analysisMode']}


def write_receipt(home, base, state):
    receipt = {**base, 'state': state, 'checkedAt': queue._now_iso()}
    if state != 'running':
        history = local(home, 'workbuddy-runs')
        history.mkdir(exist_ok=True, mode=0o700)
        write_json(local(history, base['date'] + '.json'), receipt)
    write_json(local(home, 'workbuddy-app.json'), receipt)


def hold(pipeline, day):
    pipeline.check_location()
    if pipeline.notes is None:
        raise ValueError('记忆库不可用')
    with queue.reserve_request(pipeline, day, 'all') as accepted:
        if not accepted:
            raise ValueError('同日任务已排队或正在发布')
        with local(pipeline.home, 'daily-delivery.lock').open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('另一个发布任务正在执行') from None
            ticket = secrets.token_hex(16)
            marker = local(pipeline.home, 'active-daily-analysis.json')
            signal = local(pipeline.home, 'app-finish-' + ticket + '.json')
            deadline = datetime.now(queue.TIMEZONE) + timedelta(seconds=6900)
            info = dict(date=day, ticket=ticket, pid=os.getpid(), phase='app',
                        expires=deadline.isoformat(), startedAt=queue._now_iso(), snapshot=False)
            base = dict(date=day, engine='workbuddy-app', pid=os.getpid(),
                        startedAt=info['startedAt'])
            write_json(marker, info)
            try:
                write_receipt(pipeline.home, base, 'running')
                print(json.dumps(info), flush=True)
                sys.stdout.close()
                while datetime.now(queue.TIMEZONE) < deadline:
                    if signal.is_file():
                        outcome = json.loads(signal.read_text())['outcome']
                        write_receipt(pipeline.home, base, outcome)
                        return
                    time.sleep(0.5)
                write_receipt(pipeline.home, base, 'interrupted')
            finally:
                if marker.is_file() and json.loads(marker.read_text()).get('ticket') == ticket:
                    marker.unlink()
                signal.unlink(missing_ok=True)


def begin(pipeline, day):
    command = [sys.executable, '-B', str(Path(__file__).resolve()), 'hold',
               '--root', str(pipeline.code), '--date', day]
    if pipeline.explicit_notes:
        command.extend(['--notes', str(pipeline.notes)])
    child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, start_new_session=True, text=True)
    try:
        with selectors.DefaultSelector() as events, child.stdout:
            events.register(child.stdout, selectors.EVENT_READ)
            if not events.select(12):
                raise ValueError('等待发布锁超时')
            line = child.stdout.readline()
            if not line.startswith('{'):
                raise ValueError(line.strip() or '未能取得发布锁')
            return json.loads(line)
    except BaseException:
        if child.poll() is None:
            child.terminate()
        child.wait(timeout=5)
        raise


def finish(pipeline, day, ticket, outcome):
    if not ticket or not re.fullmatch('[0-9a-f]{32}', ticket):
        raise ValueError('请提供本次发布编号')
    marker = local(pipeline.home, 'active-daily-analysis.json')
    info = json.loads(marker.read_text())
    if (info.get('ticket') != ticket or info.get('date') != day or
            not busy(local(pipeline.home, 'daily-delivery.lock'))):
        raise ValueError('发布编号或日期不匹配，或任务已结束')
    if outcome == 'published' and not verified(pipeline, day):
        raise ValueError('简报或归档尚未通过核验，请补齐或以 failed 结束')
    signal = local(pipeline.home, 'app-finish-' + ticket + '.json')
    write_json(signal, {'outcome': outcome})
    for _ in range(60):
        if not signal.exists():
            receipt = json.loads(local(pipeline.home, 'workbuddy-app.json').read_text())
            if receipt.get('pid') != info['pid'] or receipt.get('state') != outcome:
                raise ValueError('发布回执与请求不一致')
            return {'date': day, 'state': outcome}
        time.sleep(0.1)
    raise ValueError('未能确认发布锁已释放')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['preflight', 'begin', 'finish', 'hold'])
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--notes', type=Path)
    parser.add_argument('--date', required=True)
    parser.add_argument('--ticket')
    parser.add_argument('--outcome', choices=['published', 'empty', 'failed'])
    args = parser.parse_args()
    try:
        day = queue._validate_date(args.date)
        pipeline = Pipeline(args.root, args.notes, read_only=args.action == 'preflight')
        if args.action == 'hold':
            hold(pipeline, day)
            return
        if args.action == 'preflight':
            result = preflight(pipeline, day)
        elif args.action == 'begin':
            result = begin(pipeline, day)
        elif args.outcome:
            result = finish(pipeline, day, args.ticket, args.outcome)
        else:
            parser.error('finish 需要 --outcome')
        print(json.dumps(result, ensure_ascii=False))
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        parser.exit(1, f'发布协调失败：{exc}\n')


if __name__ == '__main__':
    main()
