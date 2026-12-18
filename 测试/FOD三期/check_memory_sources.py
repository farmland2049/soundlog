"""Compare generated source notes in a temporary directory. Never sync into live notes."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'scripts'))
from fod_storage import selected, sound_root, MEMORY, sha
from soundlog_memory.basic_memory_daily import sync_sources, read_sources
from soundlog_memory.store import write_json


def main():
    notes = selected(MEMORY, ROOT.parents[1]/'05-日常工具/farmersmemory')/'笔记'
    local = sound_root(ROOT)/'产出/每日录音归档'
    actual = notes/'soundlog/sources'
    days = json.loads((local/'latest.json').read_text())['days']
    totals = {key:dict(count=0,bytes=0) for key in
              ('exactJSON','equivalentJSON','indexMarkdown','metadataOnly','differentBody','differentJSON','other')}
    def add(key, path):
        totals[key]['count'] += 1
        totals[key]['bytes'] += path.stat().st_size
    with tempfile.TemporaryDirectory() as work:
        staged = Path(work).resolve()
        sync_sources(staged,local,days)
        for path in sorted(actual.iterdir()):
            if not path.is_file() or path.is_symlink():
                raise ValueError('来源目录存在未支持的条目')
            rebuilt = staged/'soundlog/sources'/path.name
            if not rebuilt.is_file():
                add('other',path)
            elif path.suffix == '.md':
                original = path.read_text()
                plain = rebuilt.read_text()
                body = original.split('---',2)[-1] if original.startswith('---') else original
                category = 'metadataOnly' if body.strip()==plain.strip() else 'differentBody'
                add('indexMarkdown' if original==plain else category,path)
            elif sha(path)==sha(rebuilt):
                add('exactJSON',path)
            else:
                same = read_sources(notes,path.stem)[1] == read_sources(staged,path.stem)[1]
                add('equivalentJSON' if same else 'differentJSON',path)
        missing = sum(not (actual/path.name).is_file() for path in (staged/'soundlog/sources').iterdir())
    report = dict(completedAt=datetime.now(timezone.utc).isoformat(),categories=totals,
                  days=len(days),missing=missing,removedBytes=0)
    write_json(Path(__file__).with_name('记忆来源比对.json'),report)
    print(report)


if __name__ == '__main__':
    main()
