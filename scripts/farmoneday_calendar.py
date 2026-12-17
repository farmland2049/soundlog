#!/usr/bin/env python3
"""Use Farm One Day's calendar workflow without a desktop or chat client."""
import argparse
import json
from pathlib import Path
import sys

from soundlog_memory.fod_calendar import CalendarWorkbench
from soundlog_memory.pipeline import Pipeline


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument('--work-log', type=Path, help='覆盖坚果云工作日志目录')
    commands = parser.add_subparsers(dest='command', required=True)
    preview = commands.add_parser('preview')
    preview.add_argument('start')
    preview.add_argument('end')
    preview.add_argument('--compare', action='store_true')
    commands.add_parser('calendars')
    target = commands.add_parser('target')
    target.add_argument('id')
    edit = commands.add_parser('edit')
    edit.add_argument('request', type=Path)
    commit = commands.add_parser('commit')
    commit.add_argument('request', type=Path)
    commit.add_argument('--confirm-write', action='store_true', required=True)
    args = parser.parse_args()
    pipeline = Pipeline(args.root)
    workbench = CalendarWorkbench(pipeline.notes, pipeline.home, work_log=args.work_log)
    try:
        if args.command == 'preview':
            result = workbench.preview(args.start, args.end, args.compare)
        elif args.command == 'calendars':
            result = workbench.calendars()
        elif args.command == 'target':
            result = workbench.target(args.id)
        elif args.command == 'edit':
            workbench.edit(**json.loads(args.request.read_text(encoding='utf-8')))
            result = {'saved': True}
        else:
            result = workbench.commit(**json.loads(args.request.read_text(encoding='utf-8')))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(any(row['status'] == 'failed' for row in result.get('results', []))) if isinstance(result, dict) else 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
