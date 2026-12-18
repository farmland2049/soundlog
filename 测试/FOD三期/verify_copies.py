"""Read-only on formal sources. Only temporary copies are packed or relocated."""
import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts'))
from fod_storage import sha, sound_root
from soundlog_memory import windows, audio_archive
from soundlog_memory.store import write_json

DATA = sound_root(ROOT)
RUNS = DATA/'产出/运行历史'
DAY = '2026-12-17'


def run_day(date, sources, sample):
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp).resolve()
        audio, runs, archive = work/'audio', work/'runs', work/'daily'
        audio.mkdir()
        for i, src in enumerate(sources):
            folder = runs/str(i)/'record'
            folder.mkdir(parents=True)
            for name in (audio_archive.ARTIFACTS if sample else ('sound-events.json','run-manifest.json')):
                shutil.copyfile(src.with_name(name),folder/name)
            shutil.copyfile(src,folder/windows.NAME)
            if sample:
                info = json.loads((folder/'run-manifest.json').read_text())
                name = Path(info['inputPath']).name
                shutil.copyfile(DATA/'录音/已归档'/name,audio/name)
        if sample:
            baseline = audio_archive.publish(runs,audio,archive)
            assert date in baseline['days']
            rows = list(audio_archive.utterance_days(archive))
            utterances = [row for _,items in rows for row in items if row['text'].strip()]
            query = utterances[0]['text'].strip()[:6]
            results = audio_archive.search_utterance_queries(archive,[query])
            assert results[0]['totalMatches']
        stats = windows.batch(runs,date,True)
        assert stats['created'] == len(sources)
        if sample:
            for i,path in enumerate(runs.rglob(windows.NAME)):
                path.rename(work/f'held-{i}')
            assert audio_archive.publish(runs,audio,archive) == dict(days=baseline['days'],updatedDates=[])
            assert list(audio_archive.utterance_days(archive)) == rows
            assert audio_archive.search_utterance_queries(archive,[query]) == results
            for entry in baseline['days'].values():
                payload = json.loads((archive/entry['path']).read_text())
                assert payload['acoustics'] and payload['utterances']
            assert len({key for e in baseline['days'].values()
                        for key in json.loads((archive/e['path']).read_text())['sources']}) == len(sources)
            restored = windows.batch(runs, date, recover=True)
            assert restored['restored'] == len(sources)
            for i, src in enumerate(sources):
                raw = runs/str(i)/'record'/windows.NAME
                assert sha(raw) == sha(src)
            assert audio_archive.publish(runs,audio,archive) == dict(days=baseline['days'],updatedDates=[])
            stats['restored'] = restored['restored']
        return stats


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--sample-only', action='store_true', help='只验证一天的压缩和还原')
    args = parser.parse_args()
    groups = defaultdict(list)
    for src in sorted(RUNS.rglob(windows.NAME)):
        if src.is_symlink():
            raise ValueError('原文件含链接')
        date = json.loads(src.with_name('sound-events.json').read_text())['recordingStartLocal'][:10]
        groups[date].append(src)
    assert groups[DAY]
    ordered = [DAY] + sorted(set(groups)-{DAY})
    summary = dict(files=0,originalBytes=0,gzipBytes=0)
    for i, date in enumerate(ordered):
        stats = run_day(date, groups[date], i==0)
        if i == 0:
            write_json(Path(__file__).with_name('单日还原验证.json'),
                       dict(restoredFiles=stats['restored'], hashesMatched=True, archiveIdentical=True,
                            completedAt=datetime.now(timezone.utc).isoformat()))
            if args.sample_only:
                print(stats)
                return
        for key in summary:
            summary[key] += stats[key]
        print(i+1, len(groups), stats['created'], 'verified', flush=True)
    summary.update(recordingDays=len(groups), sampleFiles=len(groups[DAY]), sampleArchiveIdentical=True,
                   sampleSearchIdentical=True, byteComparison=True, originalHashesVerified=True,
                   releasedBytes=0, completedAt=datetime.now(timezone.utc).isoformat())
    write_json(Path(__file__).with_name('副本验证汇总.json'),summary)
    print(summary)


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Assertions required')
    main()
