"""Inspect sound detail storage, or write verified gzip copies for one recording date."""
import argparse
from datetime import date
import json
from pathlib import Path

from fod_storage import sound_root
from soundlog_memory.windows import batch


def main():
    parser = argparse.ArgumentParser(description='默认只统计文件大小，不校验内容。写入或恢复均须指定日期，不覆盖或删除文件。')
    parser.add_argument('--runs', type=Path)
    parser.add_argument('--date', type=date.fromisoformat, help='录音开始日期 YYYY-MM-DD')
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument('--verify', action='store_true', help='只读检查原件和压缩件的完整内容，耗时较长')
    actions.add_argument('--write', action='store_true', help='生成并验证 gzip 副本')
    actions.add_argument('--restore', action='store_true', help='从 gzip 恢复缺失的原格式，保留压缩副本')
    args = parser.parse_args()
    try:
        runs = args.runs or sound_root(Path(__file__).resolve().parents[1])/'产出/运行历史'
        if runs.is_symlink():
            raise ValueError('运行历史不得是符号链接')
        stats = batch(runs.resolve(), str(args.date) if args.date else None,
                      args.write, recover=args.restore, verify_all=args.verify)
        print(json.dumps(stats, indent=2))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f'停止处理，保留原始文件。{error}\n')


if __name__ == '__main__':
    main()
