"""Storage and task status with an explicit, guarded daily retry action."""
from datetime import date, datetime, timedelta
import fcntl
import json
import re
from pathlib import Path
import stat
from zoneinfo import ZoneInfo

import fod_storage as st

from soundlog_memory.cold_media import ERRORS, local

ZONE = ZoneInfo('Asia/Shanghai')
MODULES = (st.SOUND, st.MEMORY, st.FARM)


def location(pipeline, module):
    if module == st.SOUND:
        root = st.sound_root(pipeline.code)
        if root != pipeline.root:
            raise ValueError('请重启')
    elif module == st.MEMORY:
        if pipeline.explicit_notes:
            if pipeline.notes.name != '笔记':
                raise ValueError('自定义笔记目录无法推定完整项目')
            root = pipeline.notes.parent
        else:
            root = st.selected(module, pipeline.default_memory)
            if pipeline.notes and root/'笔记' != pipeline.notes:
                raise ValueError('请重启')
        local(root, '运行环境/配置/config.json')
    else:
        root = st.selected(module, pipeline.programs['farmland']/'knowledge')
        local(root, 'config/registry.json')
    return st.validate(module, root)


def storage(pipeline, scan=False):
    rows = []
    for module in MODULES:
        row = {'module': module, 'state': 'unavailable'}
        rows.append(row)
        try:
            root = location(pipeline, module)
            row.update(state='ready', path=str(root))
            if scan:
                count = size = 0
                for item, name in st.items(module, root):
                    for _, path in st.files(item, name, live=True):
                        info = path.lstat()
                        if stat.S_ISREG(info.st_mode):
                            count += 1
                            size += info.st_size
                        elif not stat.S_ISDIR(info.st_mode):
                            raise ValueError('文件类型改变')
                if location(pipeline, module) != root:
                    raise ValueError('位置改变')
                row.update(files=count, bytes=size)
        except ERRORS:
            if 'path' in row:
                row['state'] = 'incomplete'
    cold = {'state': 'unknown'}
    if rows[0]['state'] == 'ready':
        import fod_cold
        from soundlog_memory import cold_media
        import subprocess
        import plistlib
        try:
            catalog = cold_media.cold_catalog(pipeline.root)
            cold = {'state': 'unregistered'}
            if catalog:
                cold.update(state='invalid', registered=len(catalog['files']))
                try:
                    cold_media.device(catalog['device'])
                    cold['state'] = 'online'
                except FileNotFoundError:
                    cold['state'] = 'offline'
                if scan:
                    cold['audit'] = fod_cold.audit(pipeline.root)
        except ERRORS + (subprocess.SubprocessError, plistlib.InvalidFileException):
            cold['state'] = 'invalid'
    return {'cold': cold, 'modules': rows, 'checkedAt': datetime.now(ZONE).isoformat(timespec='seconds'),
            'backup': 'unverified', 'restore': 'unverified'}


def busy(path):
    # Do not create a lock for the sake of the status screen.
    try:
        with path.open('rb') as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
    except OSError:
        pass
    return False


def latest(folder, pattern):
    return max(folder.glob(pattern), key=lambda path: path.lstat().st_mtime_ns, default=None)


def receipt_path(root, kind):
    home = local(root, '记忆库/运行/自动管线') if kind in ('audio', 'daily') else None
    if kind == 'audio':
        return local(home, 'audio-state.json')
    if kind == 'daily':
        return latest(local(home, 'daily-runs'), '????-??-??.json')
    if kind == 'memory':
        return local(root, '运行环境/统一归档中心/last-run.json')
    desktop = root/'desktop' if (root/st.MARK).exists() or (root/'desktop').exists() else Path.home()/'.farmland'
    return latest(local(desktop, 'jobs'), '*.json')


def classify(kind, data, path):
    state = data.get('state')
    if kind == 'audio':
        if state in ('processing_audio', 'archiving_audio'):
            return 'running' if busy(local(path.parent, 'pipeline.lock')) else 'interrupted'
        if state == 'idle':
            return {True: 'success', False: 'pending'}.get(data.get('complete'), 'unknown')
        return {'audio_failed': 'failed', 'waiting_for_stable_files': 'pending'}.get(state, 'unknown')
    if kind == 'daily':
        if state == 'running':
            return 'running' if busy(local(path.parent.parent, 'daily-delivery.lock')) else 'interrupted'
        return {'published': 'success', 'repaired': 'success', 'reused': 'reused',
                'reused_source_unreadable': 'reused_partial', 'no_sources': 'empty',
                'no_substantive_input': 'empty', 'failed': 'failed',
                'ok': 'success', 'partial': 'partial',
                'skipped_no_items': 'empty', 'skipped_no_changes': 'reused',
                'local_only': 'reused'}.get(state, 'unknown')
    if kind == 'memory':
        status = data.get('status')
        if data.get('dry_run'):
            return 'preview'
        if status == 'failed':
            return 'failed'
        if data.get('failed_sources') or status == 'partial':
            return 'partial'
        if status == 'ok':
            verified = data.get('verification', {}).get('status')
            return {'verified_written': 'success', 'verified_unchanged': 'reused'}.get(verified, 'unverified')
        return {'skipped_no_items': 'empty', 'skipped_no_changes': 'reused'}.get(status, 'unknown')
    return {'处理中': 'unconfirmed', '已完成': 'success', '失败': 'failed'}.get(state, 'unknown')


def garmin_task(pipeline):
    row = {'kind': 'garmin', 'state': 'offline', 'trigger': 'scheduled'}
    try:
        root = location(pipeline, st.MEMORY)
        directory = local(root, '个人健康管理/佳明同步/data')
        path = local(directory, 'schedule.log')
        if busy(local(directory, 'schedule.lock')):
            return dict(row, state='running')
        if not path.is_file():
            return dict(row, state='none')
        with path.open('rb') as handle:
            handle.seek(max(0, path.stat().st_size - 8192))
            lines = handle.read(8192).decode('utf-8', errors='replace').splitlines()
        row['state'] = 'invalid'
        if not lines:
            return row
        stamp = datetime.strptime(lines[-1][:23], '%Y-%m-%d %H:%M:%S,%f')
        row['time'] = stamp.isoformat(timespec='seconds')
        message = lines[-1][24:]
        if message.startswith('任务未完成'):
            return dict(row, state='failed', reason='同步脚本异常')
        if not re.match(r'^\d{4}-\d{2}-\d{2} ', message):
            return row
        row['date'] = date.fromisoformat(message[:10]).isoformat()
        records = [message]
        if len(lines) > 1 and lines[-2][24:].startswith(row['date'] + ' 当晚睡眠同步'):
            records.append(lines[-2][24:])
        if any('缺少本机登录凭证' in item for item in records):
            return dict(row, state='failed', reason='佳明登录凭证缺失')
        if any('请求超时' in item for item in records):
            return dict(row, state='failed', reason='佳明请求超时')
        if any('部分成功' in item for item in records):
            return dict(row, state='partial', reason='部分数据尚未就绪')
        if any('失败' in item or '异常退出' in item for item in records):
            return dict(row, state='failed', reason='佳明同步失败')
        if '当晚睡眠同步' in message or '已有定时同步进程' in message:
            return dict(row, state='unconfirmed')
        if '已同步成功，跳过' in message or '同步成功，退出码 0' in message:
            row['state'] = 'success'
        return row
    except ERRORS:
        return row


def task_details(row, data):
    trigger = data.get('trigger')
    if trigger in ('manual', 'scheduled', 'retry'):
        row['trigger'] = trigger
    if row['kind'] == 'audio' and data.get('memoryUnavailable'):
        row.update(state='partial', reason='录音已归档，记忆库离线，待同步')
    if row['kind'] == 'audio' and row['state'] == 'running':
        row['stage'] = '按日归档' if data.get('state') == 'archiving_audio' else '音频处理'
    if row['kind'] == 'daily':
        if data.get('stage') == 'ledger':
            row['stage'] = '日结归档'
        elif row['state'] == 'running':
            row['stage'] = '简报生成'
    if 'reason' in row or row['state'] not in ('failed', 'partial', 'interrupted'):
        return
    if row['state'] == 'interrupted':
        row['reason'] = '运行记录仍在，处理进程已结束'
    elif data.get('failedStep') == 'ledger':
        row['reason'] = '日结归档失败'
    elif data.get('failed_sources'):
        row['reason'] = '部分来源采集失败'
    else:
        error = str(data.get('error', '')).lower()
        for words, reason in [(('authentication required', '登录'), '需要重新登录'),
                              (('timeout', '超时'), '执行超时'),
                              (('permission', '权限'), '读取或写入权限不足')]:
            if any(word in error for word in words):
                row['reason'] = reason
                break


def workbuddy_receipt(pipeline, path, *, archived=False):
    row = {'kind': 'workbuddy', 'state': 'invalid'}
    try:
        if path.resolve() != path or not path.is_file() or path.stat().st_size > 16*1024:
            return row
        data = st.read(path)
        day = date.fromisoformat(data['date']).isoformat()
        if archived and (path.stem != day or data['state'] == 'running'):
            return row
        row['date'] = day
        row['time'] = datetime.fromisoformat(data['checkedAt']).isoformat(timespec='seconds')
        if data.get('startedAt'):
            row['startedAt'] = datetime.fromisoformat(data['startedAt']).isoformat(timespec='seconds')
        row['state'] = {'published': 'success', 'failed': 'failed', 'interrupted': 'interrupted',
                        'empty': 'empty', 'running': 'interrupted'}.get(data['state'], 'unknown')
        if data['state'] == 'running' and busy(local(pipeline.home, 'daily-delivery.lock')):
            marker = st.read(local(pipeline.home, 'active-daily-analysis.json'))
            if marker.get('phase') == 'app' and marker.get('date') == day and marker['pid'] == data['pid']:
                row['state'] = 'running'
                row['stage'] = '应用内处理'
        if row['state'] == 'failed':
            row['reason'] = '请查看 WorkBuddy 任务记录'
    except ERRORS:
        pass
    return row


def workbuddy_task(pipeline, day=None):
    path = pipeline.home/'workbuddy-app.json'
    latest = workbuddy_receipt(pipeline, path) if path.exists() or path.is_symlink() else None
    if day is None or (latest and latest.get('date') == day):
        return latest
    path = pipeline.home/'workbuddy-runs'/(day+'.json')
    if path.exists() or path.is_symlink():
        return workbuddy_receipt(pipeline, path, archived=True)
    return None


def yesterday_status(pipeline, now=None):
    """WorkBuddy is external. Only claim what the target day's local evidence proves."""
    from fod_app_publish import verified
    now = now or datetime.now(ZONE)
    day = (now.date() - timedelta(days=1)).isoformat()
    result = dict(date=day, state='unknown', canRetry=False)
    try:
        path = local(pipeline.home, f'daily-runs/{day}.json')
        record = st.read(path) if path.exists() else {}
        if record and record.get('date') != day:
            return result
        app = workbuddy_task(pipeline, day)
        if app and app.get('date') == day:
            result['workbuddy'] = app['state']
        if record.get('trigger') in ('scheduled','manual','retry'):
            result['trigger'] = record['trigger']
        if busy(local(pipeline.home,'daily-delivery.lock')):
            return dict(result, state='busy')
        queue = local(pipeline.home, 'daily-queue.json')
        data = st.read(queue) if queue.exists() else {}
        if any(item.get('date') == day and item.get('status') in ('queued','running')
               for item in data.get('items', [])):
            return dict(result, state='paused' if data.get('paused') else 'queued')
        if pipeline.notes is None or pipeline.state()['state'] != 'idle':
            return result
        if verified(pipeline, day):
            return dict(result, state='verified')
        if record.get('state') in ('no_sources','no_substantive_input') or result.get('workbuddy') == 'empty':
            return dict(result, state='empty')
        if now.hour < 10:
            return dict(result, state='waiting')
        if data.get('paused'):
            return dict(result, state='paused')
        if record.get('state') == 'failed' or result.get('workbuddy') == 'failed':
            return dict(result, state='failed', canRetry=True)
        return dict(result, state='unverified' if record or result.get('workbuddy') else 'missing',
                    canRetry=True)
    except ERRORS:
        return result


def tasks(pipeline):
    result = []
    for module, kind in ((st.SOUND, 'audio'), (st.SOUND, 'daily'), (st.MEMORY, 'memory'), (st.FARM, 'farm')):
        row = {'kind': kind, 'state': 'offline'}
        result.append(row)
        try:
            root = location(pipeline, module)
            row['state'] = 'invalid'
            path = receipt_path(root, kind)
            if path is None or not path.exists():
                row['state'] = 'none'
                continue
            if path.resolve() != path or not path.is_file() or path.stat().st_size > 8*1024*1024:
                continue
            data = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(data, dict):
                continue
            if kind in ('daily', 'memory'):
                day = date.fromisoformat(data['date' if kind == 'daily' else 'target_date']).isoformat()
                if kind == 'daily' and day != path.stem:
                    continue
                row['date'] = day
                stamp = data.get('checkedAt' if kind == 'daily' else 'ran_at')
                if stamp:
                    row['time'] = datetime.fromisoformat(stamp).isoformat(timespec='seconds')
            if 'time' not in row:
                row['modified'] = datetime.fromtimestamp(path.stat().st_mtime, ZONE).isoformat(timespec='seconds')
            row['state'] = classify(kind, data, path)
            task_details(row, data)
            if kind == 'daily' and data.get('failedStep') in ('ledger', 'publish'):
                row['failedStep'] = data['failedStep']
            if kind=='daily' and row['state']=='failed' and row['date']<datetime.now(ZONE).date().isoformat():
                key = retry_key(path)
                if not local(pipeline.home,'retry-'+key+'.json').exists():
                    row['retry'] = key
        except ERRORS:
            continue
    app = workbuddy_task(pipeline)
    if app:
        result.append(app)
    return {'tasks': result, 'garmin': garmin_task(pipeline), 'imports': import_status(pipeline)}


def delivery_history(pipeline):
    """Recent dated receipts, without returning source paths or log content."""
    folder = local(pipeline.home, 'daily-runs')
    seen = []
    for path in sorted(folder.glob('????-??-??.json'), reverse=True)[:14]:
        try:
            if path.resolve() != path or not path.is_file() or path.stat().st_size > 1024*1024:
                continue
            record = st.read(path)
            day = date.fromisoformat(record['date']).isoformat()
            if day != path.stem:
                continue
            row = {'date': day, 'kind': 'daily', 'state': classify('daily', record, path)}
            task_details(row, record)
            if record.get('checkedAt'):
                row['time'] = datetime.fromisoformat(record['checkedAt']).isoformat(timespec='seconds')
            seen.append(row)
        except ERRORS:
            continue
    workbuddy = pipeline.home/'workbuddy-runs'
    if workbuddy.resolve() == workbuddy:
        for path in sorted(workbuddy.glob('????-??-??.json'), reverse=True)[:14]:
            row = workbuddy_receipt(pipeline, path, archived=True)
            if row.get('date') and row['state'] != 'invalid':
                seen.append(row)
    return sorted(seen, key=lambda row: (row['date'], row.get('time', '')), reverse=True)


def import_status(pipeline):
    try:
        root = location(pipeline,st.SOUND)
        path = local(root,'记忆库/运行/自动管线/audio-import-receipt.json')
        if not path.exists():
            return {'state':'none'}
        data = st.read(path)
        counters = {k:data[k] for k in ('copied','duplicates','skipped')}
        if any(type(n) is not int or n<0 for n in counters.values()):
            raise ValueError()
        return {'state':'pending' if data.get('waiting') else 'partial' if counters['skipped'] else 'success',
                'date':date.fromisoformat(data['date']).isoformat(),**counters}
    except ERRORS:
        return {'state':'invalid'}


def retry_key(path):
    from soundlog_memory.evidence import digest
    return digest([path.name,path.stat().st_mtime_ns,st.sha(path)])


def retry_daily(pipeline,token,start):
    """Only retry a still-current failed daily receipt, once across hub processes."""
    import subprocess
    pipeline.check_location()
    if not pipeline.notes or not pipeline.notes.is_dir():
        raise ValueError('日结目录不可用')
    with local(pipeline.home,'retry.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        daily = next(item for item in tasks(pipeline)['tasks'] if item['kind']=='daily')
        if (not isinstance(token,str) or token!=daily.get('retry') or
                busy(local(pipeline.home,'daily-delivery.lock')) or busy(local(pipeline.home,'pipeline.lock'))):
            raise ValueError('任务已变化或已有任务运行')
        if pipeline.state().get('state')!='idle':
            raise ValueError('请先处理未完成的任务')
        marker = local(pipeline.home,'retry-'+token+'.json')
        with marker.open('x') as stream:
            json.dump({'date':daily['date']},stream)
        try:
            return start(pipeline,daily['date']),daily['date']
        except ERRORS+(subprocess.SubprocessError,):
            marker.unlink(missing_ok=True)
            raise
