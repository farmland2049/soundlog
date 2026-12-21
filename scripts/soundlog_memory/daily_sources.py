"""Compare source evidence without publishing or exposing note contents."""
from datetime import datetime
import hashlib
import json
import re

from soundlog_daily_record import audio_source, source, strip_generated, work_section
from .basic_memory_daily import source_payload
from .evidence import digest

KINDS = ('audio', 'workLedger', 'workLog')
ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError)


def snapshot(pipeline, day, hashes=None):
    if hashes is None:
        hashes = pipeline.state().get('basicMemoryDayHashes', {})
    key = hashes.get(day)
    if key is None:
        return {}
    if not isinstance(key, str) or not re.fullmatch('[a-f0-9]{64}', key):
        raise ValueError('取材标识无效')
    path = pipeline.home/'same-day-sources'/(key+'.json')
    if path.resolve() != path:
        raise ValueError('快照路径异常')
    old = json.loads(path.read_text(encoding='utf-8'))
    if old['date'] != day or digest(old) != key:
        raise ValueError('来源快照校验失败')
    return old


def archive_status(pipeline, day, audio):
    root = pipeline.audio_archive
    index = root/'latest.json'
    if index.resolve() != index:
        return 'invalid'
    try:
        days = json.loads(index.read_text())['days']
    except FileNotFoundError:
        return 'unknown'
    if day not in days:
        return 'absent' if audio['state'] == 'no_entries' else 'unlisted'
    item = days[day]
    path = root/item['path']
    if path.parent != root/day or path.resolve() != path:
        return 'invalid'
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != item['sha256']:
        return 'invalid'
    package = json.loads(data)
    if package['date'] != day:
        return 'invalid'
    if audio['state'] == 'no_entries':
        return 'unsynced'
    if audio['state'] != 'available':
        return 'local_only'
    return 'synced' if digest(source_payload(package, day)) == audio['fingerprint'] else 'different'


def ledger_diff(old, new):
    def entries(body):
        return dict(re.findall(r'^<!-- entry:(.+?):start -->\r?\n(.*?)^<!-- entry:\1:end -->', body, re.M | re.S))
    before, now = entries(old), entries(new)
    return {'added': len(now.keys() - before.keys()), 'removed': len(before.keys() - now.keys()),
            'edited': sum(before[key] != now[key] for key in before.keys() & now.keys())}


def safe_state(row):
    value = row.get('state') if isinstance(row, dict) else None
    return value if value in ('available', 'no_entries', 'missing', 'unreadable', 'offline', 'invalid') else 'unknown'


def precheck(pipeline, day):
    try:
        receipt = json.loads((pipeline.home/'daily-runs'/(day+'.json')).read_text())
        if receipt['date'] != day:
            return {}, None, {}
        start = receipt.get('precheck', {'workLog': {'state': receipt.get('workLogState')}})
        stamp = receipt.get('precheckedAt')
        return start if isinstance(start, dict) else {}, datetime.fromisoformat(stamp).isoformat() if stamp else None, receipt
    except ERRORS:
        return {}, None, {}


def diagnostics(row):
    if not isinstance(row, dict) or row.get('reason') not in ('permission', 'missing', 'encoding', 'io', 'empty_section', 'no_heading'):
        return {}
    result = {'reason': row['reason']}
    if isinstance(row.get('errno'), int):
        result['errno'] = row['errno']
    return result


def compare(pipeline, day, month):
    start, stamp, receipt = precheck(pipeline, day)
    mode = 'latest'
    try:
        old = snapshot(pipeline, day)
        if old and receipt.get('analysisKey') == digest(old) and receipt.get('state') in (
                'published','repaired','reused','reused_source_unreadable'):
            if receipt.get('analysisMode') in ('published','reused'):
                mode = receipt['analysisMode']
    except ERRORS:
        old = {kind: {'state': 'invalid'} for kind in KINDS}
    log_error, ledger_error = {}, {}
    current = {'workLog': source(month, lambda text: work_section(text, day, log_error), log_error)
               if month else {'state': 'unreadable'}}
    if month is None:
        log_error['reason'] = 'folder'
    try:
        pipeline.check_location()
        if not pipeline.notes or not pipeline.notes.is_dir():
            raise ValueError('记忆位置不可用')
        ledger = pipeline.notes/'工作日结'/(day+'.md')
        current['workLedger'] = (source(ledger, strip_generated, ledger_error)
                                 if ledger.resolve() == ledger else {'state': 'invalid'})
        try:
            current['audio'] = audio_source(pipeline.notes, day)
        except ERRORS:
            current['audio'] = {'state': 'invalid'}
    except ERRORS:
        current.update(audio={'state': 'offline'}, workLedger={'state': 'offline'})
    try:
        archive = archive_status(pipeline, day, current['audio'])
    except ERRORS:
        archive = 'invalid'
    rows = {}
    for kind in KINDS:
        first = start.get(kind, {})
        prior = old.get(kind, {})
        now = current[kind]
        row = rows[kind] = {'precheck': safe_state(first), 'analysis': safe_state(prior),
                            'now': safe_state(now), 'precheckError': diagnostics(first)}
        if kind != 'audio':
            row['error'] = log_error if kind == 'workLog' else ledger_error
        if {row['analysis'], row['now']} <= {'available', 'missing', 'no_entries'}:
            field = 'fingerprint' if kind == 'audio' else 'content'
            row['changed'] = prior['state'] != now['state'] or prior.get(field) != now.get(field)
            if kind == 'workLedger':
                row.update(ledger_diff(prior.get(field, ''), now.get(field, '')))
    trigger = receipt.get('trigger')
    result = {'precheckedAt': stamp, 'sources': rows, 'archive': archive, 'analysisMode': mode,
              'trigger': trigger if trigger in ('manual','scheduled') else None}
    if month and isinstance(old.get('workLog'),dict) and old['workLog'].get('path'):
        result['sameAnalysisFile'] = old['workLog']['path'] == str(month)
    if month and 'logLocation' in receipt:
        result['sameLog'] = (receipt['logLocation'] == digest(str(month.parent.resolve()))
                             and receipt.get('logMonth') == day[:7] and receipt.get('parser') == 'sections-v1')
    return result
