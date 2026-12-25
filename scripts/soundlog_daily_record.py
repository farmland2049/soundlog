#!/usr/bin/env python3
"""Prepare the sources for a date and locate evidence without changing notes."""
import argparse
import json
import re
from pathlib import Path

from soundlog_memory.basic_memory_daily import read_sources, notes_root
from soundlog_memory.evidence import day_bounds
from soundlog_memory.work_log import sections

BEGIN = '<!-- soundlog:combined:start -->'
END = '<!-- soundlog:combined:end -->'


def work_section(text, day, diagnostic=None):
    entries = [text[start:end].strip() for date, _, start, end in sections(text, day[:4]) if date == day]
    if diagnostic is not None and not any(entries):
        diagnostic['reason'] = 'empty_section' if entries else 'no_heading'
    return '\n\n'.join(entries)


def source(path, transform=None, diagnostic=None):
    try:
        content = path.read_text(encoding='utf-8')
    except (OSError, UnicodeError) as exc:
        missing = isinstance(exc, FileNotFoundError)
        if diagnostic is not None:
            diagnostic['reason'] = ('missing' if missing else 'permission' if isinstance(exc, PermissionError)
                                    else 'encoding' if isinstance(exc, UnicodeError) else 'io')
            if isinstance(exc, OSError):
                diagnostic['errno'] = exc.errno
        return {'path': str(path), 'state': 'missing' if missing else 'unreadable'}
    if transform:
        content = transform(content)
    return {'path': str(path), 'state': 'available' if content.strip() else 'no_entries',
            'content': content}


def audio_source(notes, day):
    try:
        path, archive = read_sources(notes, day)
        audio = {'state': 'available', 'path': str(path), 'fingerprint': archive['fingerprint'],
                 'utterances': len(archive['utterances']), 'acoustics': len(archive['acoustics'])}
    except FileNotFoundError:
        audio = {'state': 'no_entries'}
    except (OSError, ValueError, KeyError, TypeError):
        audio = {'state': 'unreadable', 'path': str(notes / 'soundlog/sources' / f'{day}.json')}

    return audio


def strip_generated(body):
    pattern = r'^## 综合记录[ \t]*\r?\n(?:[ \t]*\r?\n)*' + re.escape(BEGIN)
    return re.sub(pattern + '.*?' + re.escape(END), '', body, flags=re.M | re.S).rstrip() + '\n'


def prepare(notes, work_log, day, diagnostics=None):
    audio = audio_source(notes, day)
    diagnostics = {} if diagnostics is None else diagnostics
    log_error = diagnostics.setdefault('workLog', {})
    month = work_log / (day[:7].replace('-', '') + '.md')
    events = notes / '长期记忆/事件'
    ledger_path = notes / '工作日结' / (day + '.md')
    daily_path = notes / '日常摘要' / (day + '.md')
    summary_path = ledger_path if ledger_path.exists() or not daily_path.exists() else daily_path
    return {'date': day, 'audio': audio,
            'dailySummary': source(summary_path, strip_generated),
            'workLedger': source(ledger_path, strip_generated, diagnostics.setdefault('workLedger', {})),
            'events': [source(event) for event in sorted(events.glob(f'{day}*.md'))],
            'workLog': source(month, lambda body: work_section(body, day, log_error), log_error)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--date', required=True)
    parser.add_argument('--notes', type=Path)
    parser.add_argument('--work-log', type=Path)
    parser.add_argument('--evidence', help='定位逐句证据 ID、原音与偏移')
    args = parser.parse_args()
    try:
        day_bounds(args.date)
        notes = notes_root(args.root.resolve(), args.notes)
        if notes is None:
            parser.error('请指定 Basic Memory 笔记目录')
        if args.evidence:
            _, archive = read_sources(notes, args.date)
            if not archive:
                raise ValueError('日期没有录音归档')
            row = next((item for item in archive['utterances'] if item['id'] == args.evidence), None)
            if row is None:
                raise ValueError('该日期没有此逐句证据')
            from fod_storage import sound_root, relocate, SOUND, sha
            root = sound_root(args.root)
            original = relocate(SOUND, archive['sources'][row['sourceSHA256']]['audio'], root)
            if not original.is_file() or sha(original) != row['sourceSHA256']:
                raise ValueError('归档音频无法读取')
            result = {**row, 'audio': str(original)}
        else:
            if args.work_log is None:
                parser.error('准备材料需要 --work-log')
            result = prepare(notes, args.work_log, args.date)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(2, f'取证失败：{error}\n')


if __name__ == '__main__':
    main()
