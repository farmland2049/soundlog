"""Publish date-indexed local audio evidence from completed runs."""
import math
from datetime import timedelta
from pathlib import Path

from .evidence import (build_evidence, day_bounds, digest, overlaps, pruned_window_record,
                       read_json, scan_artifacts)
from .scenes import digest_bytes
from .store import normalize, write_json

ARTIFACTS = ('raw.json', 'sound-events.json', 'speaker-timeline.json',
             'speaker-aligned-transcript.json', 'run-manifest.json')
MODULES = ('transcription', 'soundEvents', 'speakerDiarization', 'speakerAlignment')


def utterance_days(output, day=None):
    if day is not None:
        day_bounds(day)
    output = Path(output).resolve()
    days = read_json(output/'latest.json')['days']
    for current, entry in sorted(days.items()):
        if day is not None and current != day:
            continue
        day_bounds(current)
        path = (output/entry['path']).resolve()
        if path.parent != output/current or digest_bytes(path) != entry['sha256']:
            raise ValueError(f'{current} 录音归档校验失败')
        package = read_json(path)
        if package['date'] != current:
            raise ValueError('录音归档日期不符')
        yield current, package['utterances']


def search_utterance_queries(output, queries, *, day=None, limit=100):
    terms = [normalize(query).split() for query in queries]
    if not all(terms) or not 1 <= limit <= 1000:
        raise ValueError('录音关键词或检索限额无效')
    matches = [{} for _ in terms]
    for current, utterances in utterance_days(output, day):
        for row in utterances:
            content = normalize(row['text'])
            for words, results in zip(terms, matches):
                if all(term in content for term in words):
                    match = results.setdefault(row['id'], {**row, 'dates': [],
                                                          'sourceMedium': 'unknown', 'subject': None})
                    match['dates'].append(current)
    output_rows = []
    for query, results in zip(queries, matches):
        items = sorted(results.values(), key=lambda row: (row['start'], row['id']))
        output_rows.append({
            'snapshot': str(Path(output)/'latest.json'), 'snapshotState': 'completed', 'warnings': [],
            'query': query, 'totalMatches': len(items), 'offset': 0, 'limit': limit,
            'matches': items[:limit], 'boundary': '按日期归档的机器转写及匿名候选。',
        })
    return output_rows


def artifact_digest(directory, name):
    """Hash an artifact, or reuse the hash recorded before a window sidecar was pruned."""
    path = directory / name
    if path.is_symlink():
        raise ValueError('归档工件不能是链接')
    if path.is_file():
        return digest_bytes(path)
    from . import windows
    if name == windows.NAME and windows.packed(path).exists():
        return windows.verify(path)['sha256']
    record = pruned_window_record(directory)
    if record and record['file'] == name:
        return record['sha256']
    raise FileNotFoundError('归档工件缺失：' + name)


def unchanged_after_move(output, entry, payload):
    """Only a registered change of root may reuse the old immutable snapshot."""
    from fod_storage import MARK, SOUND, relocate
    root = output.absolute().parent.parent
    if not entry or not (root/MARK).is_file():
        return False
    path = output/entry['path']
    if (path.resolve().parent != output.resolve()/payload['date'] or path.is_symlink()
            or digest_bytes(path) != entry['sha256']):
        raise ValueError('迁移前每日归档校验失败')
    old = read_json(path)
    moved = {}

    def mapped(name):
        if name not in moved:
            moved[name] = str(relocate(SOUND, name, root))
        return moved[name]

    for source in old['sources'].values():
        source['audio'] = mapped(source['audio'])
        for artifact in source['artifacts'].values():
            artifact['path'] = mapped(artifact['path'])
    for event in old['acoustics']:
        reference = event.get('reference')
        if reference and 'artifact' in reference:
            reference['artifact'] = mapped(reference['artifact'])
    return old == payload


def offline_days(output, previous, by_day):
    """Carry forward only hash-checked evidence for explicitly offloaded audio."""
    from .cold_media import cold_catalog, local
    if output.parent.name != '产出' or output.name != '每日录音归档':
        return {}
    registered = cold_catalog(output.parent.parent).get('files', {})
    if not registered:
        return {}
    retained = {}
    for day, entry in previous.items():
        day_bounds(day)
        path = local(output,entry['path'])
        if path.parent!=output/day or digest_bytes(path)!=entry['sha256']:
            raise ValueError('离线归档索引校验失败')
        old = read_json(path)
        if old['date']!=day:
            raise ValueError('离线归档日期不符')
        missing = old['sources'].keys()-by_day.get(day,{}).keys()
        if not missing:
            continue
        if not missing <= registered.keys() or any(old['sources'][sha]['sourceSHA256']!=sha for sha in missing):
            raise ValueError('历史来源缺失且未登记转存，保留原索引')
        if day not in by_day:
            retained[day] = None
        else:
            retained[day] = {'sources':{sha:old['sources'][sha] for sha in missing}}
            for kind in ('utterances','acoustics'):
                retained[day][kind] = [row for row in old[kind] if row['sourceSHA256'] in missing]
    return retained


def publish(runs, originals, output):
    # Match absolute source references even for callers running inside a restored library.
    # Keep symlinks visible to the storage checks.
    runs, originals, output = (Path(p).absolute() for p in (runs, originals, output))
    directories, by_day = [], {}
    for path in sorted(runs.rglob('run-manifest.json')):
        manifest = read_json(path)
        original = originals / Path(manifest['inputPath']).name
        if not original.is_file() or original.is_symlink():
            continue
        if any(manifest['modules'].get(name, {}).get('state') != 'completed' for name in MODULES):
            continue
        directories.append(path.parent)

    window_hashes = {}
    catalog = scan_artifacts(runs, directories=directories, window_hashes=window_hashes)
    transcripts, _, warnings = catalog
    if warnings or len(transcripts) != len(directories):
        raise ValueError('录音归档源有损坏、缺失或重复的转写，无法更新每日索引')

    for sha, (_, path, document, start) in transcripts.items():
        manifest = read_json(path.parent / 'run-manifest.json')
        if manifest['sourceSHA256'] != sha:
            raise ValueError('运行清单与转写来源不一致')
        duration = manifest['audioDurationSeconds']
        if not isinstance(duration, (int, float)) or not math.isfinite(duration) or duration <= 0:
            raise ValueError('录音时长无效')
        end = start + timedelta(seconds=duration)
        files = list(ARTIFACTS)
        window_file = read_json(path.parent / 'sound-events.json').get('windowCandidatesFile')
        if window_file:
            files.append(window_file)
        origin = originals / Path(document['sourcePath']).name
        if origin.name != Path(manifest['inputPath']).name:
            raise ValueError('转写和运行清单的音频文件名不一致')
        source = {
            'sourceSHA256': sha, 'audio': str(origin), 'start': start.isoformat(), 'end': end.isoformat(),
            'artifacts': {name: {'path': str(path.parent / name), 'sha256': window_hashes.get(path.parent / name) or artifact_digest(path.parent, name)}
                          for name in files},
        }
        day = start.replace(hour=0, minute=0, second=0, microsecond=0)
        while day < end:
            next_day = day + timedelta(days=1)
            if overlaps(start, end, day, next_day):
                by_day.setdefault(day.date().isoformat(), {})[sha] = source
            day = next_day

    latest = output / 'latest.json'
    previous = read_json(latest)['days'] if latest.exists() else {}
    offline = offline_days(output,previous,by_day)
    if not by_day and not offline:
        if previous:
            raise ValueError('找不到既有每日归档的运行产物')
        return {'days': {}, 'updatedDates': []}
    current = {day:previous[day] for day,value in offline.items() if value is None}
    for day, sources in sorted(by_day.items()):
        package, manifest = build_evidence(runs, day, catalog=catalog, include_references=True)
        if manifest['warnings']:
            raise ValueError('每日录音对齐证据不完整')
        for key in ('utterances', 'acoustics'):
            package[key] = [row for row in package[key] if row['sourceSHA256'] in sources]
        if offline.get(day):
            sources.update(offline[day]['sources'])
            for kind in ('utterances','acoustics'):
                package[kind].extend(offline[day][kind])
                package[kind].sort(key=lambda row:(row['start'],row['id']))
        package.pop('fingerprint')
        payload = {'schemaVersion': 1, 'date': day, 'sources': sources, **package}
        fingerprint = digest(payload)
        path = output / day / (fingerprint + '.json')
        if path.exists():
            if read_json(path) != payload:
                raise ValueError('已有按天归档内容改变，拒绝覆盖')
        elif unchanged_after_move(output, previous.get(day), payload):
            current[day] = previous[day]
            continue
        else:
            write_json(path, payload)
        current[day] = {'path': str(path.relative_to(output)), 'sha256': digest_bytes(path)}

    if not previous.keys() <= current.keys():
        raise ValueError('部分已归档日期的运行产物缺失，保留现有索引')
    if current != previous:
        write_json(latest, {'schemaVersion': 1, 'days': current})
    return {'days': current, 'updatedDates': [day for day in current if current[day] != previous.get(day)]}
