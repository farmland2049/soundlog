#!/usr/bin/env python3
"""One read-only command for Garmin records and FarmersMemory notes."""
import argparse
import json
from pathlib import Path
import sys

from soundlog_memory import basic_memory_daily, garmin_events, memory_lookup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--notes', help='显式指定 FarmersMemory 笔记目录')
    commands = parser.add_subparsers(dest='command', required=True)
    garmin = commands.add_parser('garmin', help='查佳明事件或同期指标')
    garmin.add_argument('--question', default='')
    garmin.add_argument('--event', choices=[item['id'] for item in garmin_events.options()], default='migraine')
    garmin.add_argument('--compare', action='store_true')
    memory = commands.add_parser('memory', help='按日期和关键词找记忆笔记')
    memory.add_argument('--query', default='')
    memory.add_argument('--scope', choices=memory_lookup.SCOPES, default='all')
    for command in (garmin, memory):
        command.add_argument('--from', dest='start')
        command.add_argument('--to', dest='end')
        command.add_argument('--json', action='store_true')
    args = parser.parse_args()
    try:
        notes = basic_memory_daily.notes_root(Path(__file__).resolve().parents[1], args.notes)
        scope = {'from': args.start, 'to': args.end}
        if args.command == 'garmin':
            result = garmin_events.query(notes, {**scope, 'question': args.question, 'event': args.event,
                                                 'mode': 'compare' if args.compare else 'find'})
            output = garmin_events.compact(result)
        else:
            result = memory_lookup.search(notes, {**scope, 'query': args.query, 'scope': args.scope})
            shown = result['matches'][:6]
            output = f"匹配 {result['total']} 篇笔记，显示 {len(shown)} 篇。"
            if result['limited'] or result['skipped']:
                output += ' 有部分笔记未能扫描。'
            for row in shown:
                reference = row['permalink'] or row['locator']['path']
                output += f"\n- {row['title']}（{row['source']}，{reference} 第 {row['locator']['line']} 行）"
                if row['excerpt']:
                    output += f"\n  {row['excerpt']}"
        print(json.dumps(result, ensure_ascii=False) if args.json else output)
    except (ValueError, OSError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
