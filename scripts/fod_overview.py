"""Storage and task status with an explicit, guarded daily retry action."""
from datetime import date, datetime
import fcntl
import json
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
        root = st.selected(module, pipeline.code.parent/'farmland/knowledge')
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
    return {'modules': rows, 'checkedAt': datetime.now(ZONE).isoformat(timespec='seconds'),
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
            if kind == 'daily' and data.get('failedStep'):
                row['failedStep'] = data['failedStep']
            if kind=='daily' and row['state']=='failed' and row['date']<datetime.now(ZONE).date().isoformat():
                key = retry_key(path)
                if not local(pipeline.home,'retry-'+key+'.json').exists():
                    row['retry'] = key
        except ERRORS:
            continue
    return {'tasks': result,'imports':import_status(pipeline)}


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
