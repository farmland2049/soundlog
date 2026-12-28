#!/usr/bin/env python3
"""Process local audio or manage an existing semantic job."""
import argparse
import json
from pathlib import Path
import sys
from soundlog_memory.pipeline import AudioPipeline


def main():
    p = argparse.ArgumentParser(description='本地音频全流程管线')
    p.add_argument('--root', type=Path, default=Path(__file__).resolve().parent.parent)
    p.add_argument('--notes', type=Path, help='Basic Memory 正式笔记目录')
    sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('start', help='执行本机音频处理并按天归档')
    sub.add_parser('tick', help='与 start 相同')
    sub.add_parser('status', help='查看音频归档状态和旧语义任务状态')
    sub.add_parser('archive', help='从现有运行产物重建每日录音归档')
    a = p.parse_args()
    try:
        pipeline = AudioPipeline(a.root, notes=a.notes)
        if a.command in ('start', 'tick'): result = pipeline.start()
        elif a.command == 'status': result = {'audio': pipeline.audio_state(), 'legacySemantic': pipeline.state()}
        elif a.command == 'archive':
            with pipeline.lock(require_memory=False):
                result = pipeline.archive_audio()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print('录音处理失败', exc)
        return 2


if __name__ == '__main__':
    # Preserve the CLI used by existing WorkBuddy instructions and older clients.
    from importlib.util import find_spec
    if any(arg in {'prepare-analysis', 'history-search', 'archive-delivery',
                   'ingest', 'publish', 'finish'} for arg in sys.argv[1:]):
        if find_spec('fod_pipeline') is None:
            raise SystemExit('综合分析和发布已迁至 FOD，请检查 FOD 项目位置。')
        from fod_pipeline import main
    raise SystemExit(main())
