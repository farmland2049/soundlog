#!/usr/bin/env python3
"""CLI helper bundled with the meeting-minutes skill: validate specs and render 6-section Markdown."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'scripts'))

from soundlog_memory.meeting_minutes import (  # noqa: E402
    is_structured,
    render_day_meetings_markdown,
    serialize_meeting,
    validate_meeting,
)


def _extract_meetings(payload, date=None):
    if isinstance(payload, dict) and 'activities' in payload:
        rows = [a for a in payload['activities'] if a.get('kind') == 'meeting']
    elif isinstance(payload, dict) and payload.get('kind') == 'meeting':
        rows = [payload]
    elif isinstance(payload, list):
        rows = [a for a in payload if isinstance(a, dict) and a.get('kind') == 'meeting']
    else:
        raise ValueError('输入 JSON 须为 products 方案或 meeting 活动对象')
    if date:
        rows = [a for a in rows if a.get('date') == date]
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='cmd', required=True)

    p_val = sub.add_parser('validate', help='校验会议纪要是否满足硬约束')
    p_val.add_argument('--spec', type=Path, required=True, help='products 方案或单场会议 JSON 路径')
    p_val.add_argument('--date', help='仅校验指定日期 YYYY-MM-DD')

    p_ren = sub.add_parser('render', help='将会议活动渲染为六段式中文 Markdown')
    p_ren.add_argument('--spec', type=Path, required=True, help='products 方案或单场会议 JSON 路径')
    p_ren.add_argument('--date', help='指定日期 YYYY-MM-DD（未指定时默认取首场会议日期）')
    p_ren.add_argument('--out', type=Path, help='输出 Markdown 文件路径（省略则打印到标准输出）')

    args = parser.parse_args()
    try:
        payload = json.loads(args.spec.read_text(encoding='utf-8'))
        meetings = _extract_meetings(payload, args.date)
        if args.cmd == 'validate':
            structured_count = 0
            for item in meetings:
                validate_meeting(item, facts=None)
                if is_structured(item):
                    structured_count += 1
            print(json.dumps({
                'ok': True,
                'meetings': len(meetings),
                'structured': structured_count,
            }, ensure_ascii=False))
            return

        if not meetings:
            raise ValueError('未找到符合条件的会议活动')
        day = args.date or meetings[0].get('date') or '未指定日期'
        serialized = []
        for item in meetings:
            validate_meeting(item, facts=None)
            base = {
                'kind': 'meeting',
                'title': item.get('title', ''),
                'summary': item.get('summary', ''),
                'date': item.get('date', day),
                'time': (item.get('meta') or {}).get('visibleRange') or '—',
            }
            serialized.append(serialize_meeting(item, facts={}, clean=base))
        rendered = render_day_meetings_markdown(day, serialized)
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(rendered, encoding='utf-8')
        else:
            print(rendered, end='')
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(2, f'会议纪要校验/渲染失败：{error}\n')


if __name__ == '__main__':
    main()
