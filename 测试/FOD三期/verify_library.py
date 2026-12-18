"""End-to-end storage benchmark using private, throwaway local copies only."""
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import sys
import tempfile
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'scripts'))
from fod_storage import check_space, sha, sound_root
from soundlog_memory import audio_archive, windows, basic_memory_daily
from soundlog_memory.store import write_json


def read(path):
    return json.loads(path.read_text())


def publish(runs, audio, daily):
    start = perf_counter()
    result = audio_archive.publish(runs, audio, daily)
    return result, round(perf_counter()-start, 2)


def search(daily):
    # Pick a local query from each day. Never persist queries or excerpts.
    queries = []
    for _, rows in audio_archive.utterance_days(daily):
        term = next((r['text'].strip()[:10] for r in rows if r['text'].strip()), None)
        if term:
            queries.append(term)
    results = audio_archive.search_utterance_queries(daily, queries)
    assert results and all(row['totalMatches'] for row in results)
    return results


def verify(work):
    source = sound_root(ROOT)
    runs, audio, daily, notes = [work/k for k in ('runs','audio','daily','notes')]
    live_runs, live_audio = source/'产出/运行历史', source/'录音/已归档'
    check_space(work, [(live_runs,'runs'),(live_audio,'audio'),(live_runs,'reserve')])
    live_days = read(source/'产出/每日录音归档/latest.json')['days']
    shutil.copytree(live_runs,runs,symlinks=True)
    shutil.copytree(live_audio,audio,symlinks=True)
    assert not any(path.is_symlink() for path in work.rglob('*'))
    print('Isolated copies ready.',flush=True)
    manifest_paths = list(runs.rglob('run-manifest.json'))
    for path in manifest_paths:
        info = read(path)
        assert sha(audio/Path(info['inputPath']).name) == info['sourceSHA256']
    result, initial = publish(runs,audio,daily)
    days = result['days']
    assert days.keys() == live_days.keys()
    assert len(days) and len(manifest_paths)
    print('Baseline',len(days),'days',initial,'s',flush=True)
    expected = {p.relative_to(daily):sha(p) for p in daily.rglob('*.json')}
    assert len(basic_memory_daily.sync_sources(notes,daily,days)) == len(days)
    hits = search(daily)
    before, raw_time = publish(runs,audio,daily)
    assert before == dict(days=days,updatedDates=[])
    print('Repeat raw',raw_time,'s',flush=True)
    raw_paths = list(runs.rglob(windows.NAME))
    grouped = {}
    for path in raw_paths:
        day = read(path.with_name('sound-events.json'))['recordingStartLocal'][:10]
        grouped.setdefault(day,[]).append(path)
    assert grouped
    start = perf_counter()
    for i, (day, paths) in enumerate(sorted(grouped.items())):
        stats = windows.batch(runs, day, True)
        assert stats['created'] == len(paths)
        for path in paths:
            target = work/'held'/path.relative_to(runs)
            target.parent.mkdir(parents=True,exist_ok=True)
            path.rename(target)
        print('Validated',i+1,'/',len(grouped),flush=True)
    packing = round(perf_counter()-start, 2)
    after, gzip_time = publish(runs,audio,daily)
    assert before == after
    assert {p.relative_to(daily):sha(p) for p in daily.rglob('*.json')} == expected
    assert basic_memory_daily.sync_sources(notes,daily,after['days']) == []
    assert search(daily) == hits
    return dict(completedAt=datetime.now(timezone.utc).isoformat(), audioFiles=len(manifest_paths),
                originalHashesMatched=True, days=len(days), compressedFiles=len(raw_paths),
                searchQueries=len(hits), resultsIdentical=True, dailyFilesIdentical=True,
                changedNoteDates=0, firstPublishSeconds=initial, repeatRawSeconds=raw_time,
                repeatGzipSeconds=gzip_time, compressionWithVerificationSeconds=packing,
                benchmark='single run per format, same temporary tree, local disk')


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Assertions required')
    with tempfile.TemporaryDirectory() as tmp:
        report = verify(Path(tmp).resolve())
    print(report)
    write_json(Path(__file__).with_name('整库副本验证.json'),report)
