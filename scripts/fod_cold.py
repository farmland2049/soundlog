"""Soundlog-only preview. No production copy, offload or delete command."""
import argparse
import hashlib
from datetime import date, datetime
import json
from pathlib import Path
import re

import fod_storage as st
from fod_overview import ERRORS, ZONE, busy, local
from soundlog_memory import audio_archive, windows
from soundlog_memory.pipeline import AUDIO


def require(ok):
    if not ok:
        raise ValueError('归档记录或任务状态未通过核对')


def cutoff(today):
    year, month = divmod(12*today.year + today.month - 1 - 3, 12)
    return date(year, month+1, 1)


def record(path, kind):
    require(path.is_file() and path.resolve() == path)
    before = path.stat()
    sha = st.sha(path)
    after = path.stat()
    require((before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns) ==
            (after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns))
    return dict(kind=kind, path=path, bytes=before.st_size, sha256=sha)


def verified_group(root, source, sha, start, boundary):
    require(source['sourceSHA256']==sha and datetime.fromisoformat(source['start'])==start)
    end = datetime.fromisoformat(source['end'])
    require(start < end and end.date() < boundary and start.date()==end.date())
    original = st.relocate(st.SOUND,source['audio'],root)
    require(original.parent==root/'录音/已归档' and original.stem==start.strftime('%Y%m%d%H%M%S')
            and original.suffix.lower() in AUDIO)
    artifacts = source['artifacts']
    manifest = artifacts['run-manifest.json']
    path = st.relocate(st.SOUND,manifest['path'],root)
    require(path.is_relative_to(root/'产出/运行历史') and path.name=='run-manifest.json')
    require(record(path,'manifest')['sha256']==manifest['sha256'])
    data = st.read(path)
    require(data['sourceSHA256']==sha and Path(data['inputPath']).name==original.name)
    require(all(data['modules'][m]['state']=='completed' for m in audio_archive.MODULES))
    require(abs(data['audioDurationSeconds']-(end-start).total_seconds())<0.001)
    audio = record(original, 'audio')
    require(audio['sha256']==sha)
    group = [audio]
    if windows.NAME in artifacts:
        sidecar = artifacts[windows.NAME]
        raw = local(path.parent, windows.NAME)
        require(st.relocate(st.SOUND,sidecar['path'],root)==raw)
        local(path.parent,'sound-events.json')
        packed = local(path.parent,windows.NAME+'.gz')
        if packed.exists() or raw.exists():
            outcome = windows.verify(raw, raw_only=not packed.exists(),compare=packed.exists() and raw.exists())
            require(outcome['sha256']==sidecar['sha256'])
            group.append(record(packed if packed.exists() else raw,'windows'))
    return group


def idle(root):
    home = local(root, '记忆库/运行/自动管线')
    for lock in ('pipeline.lock','daily-delivery.lock'):
        require(not busy(local(home,lock)))
    for file in ('state.json','audio-state.json'):
        path = local(home,file)
        require(path.is_file())
        task = st.read(path)
        require(task['state']=='idle')
        if file=='audio-state.json':
            require(task.get('complete') is True)
    require(not local(home,'active-daily-analysis.json').exists())


def candidates(root, today, holds=()):
    boundary = cutoff(today)
    idle(root)
    archive = local(root,'产出/每日录音归档')
    index = local(archive,'latest.json')
    index_hash = st.sha(index)
    docs = st.read(index)['days']
    groups, skipped = [], 0
    for day, ref in sorted(docs.items()):
        if date.fromisoformat(day)>=boundary:
            continue
        require(re.fullmatch(day+r'/[0-9a-f]{64}.json',ref['path']))
        path = local(archive,ref['path'])
        require(path.is_file())
        payload = path.read_bytes()
        require(hashlib.sha256(payload).hexdigest()==ref['sha256'])
        doc = json.loads(payload)
        require(doc['date']==day)
        for sha, source in doc['sources'].items():
            try:
                start = datetime.fromisoformat(source['start'])
                if start.date().isoformat()!=day:
                    continue
                require(day not in holds and sha not in holds)
                groups.append((day,verified_group(root,source,sha,start,boundary)))
            except ERRORS:
                skipped += 1
    idle(root)
    require(st.sha(index)==index_hash)
    return groups, skipped


def preview(root, today, holds=()):
    groups, skipped = candidates(root, today, holds)
    rows = [{'date':day,'kind':item['kind'],'bytes':item['bytes'],'sha256':item['sha256']}
            for day, group in groups for item in group]
    return {'mode':'preview','retainFrom':cutoff(today).isoformat(),'items':rows,
            'skippedGroups':skipped,'candidateBytes':sum(row['bytes'] for row in rows),
            'releasedBytes':0,'requiresReview':True}


def main():
    parser = argparse.ArgumentParser(description='只读预览已核实的旧录音和环境声明细，不执行转存。')
    parser.add_argument('--as-of',type=date.fromisoformat,default=datetime.now(ZONE).date())
    parser.add_argument('--hold',action='append',default=[],help='保留日期或录音的完整 SHA-256，可重复')
    args = parser.parse_args()
    try:
        for item in args.hold:
            if not re.fullmatch('[0-9a-f]{64}',item):
                require(date.fromisoformat(item).isoformat()==item)
        root = st.sound_root(Path(__file__).resolve().parents[1])
        print(json.dumps(preview(root,args.as_of,args.hold),ensure_ascii=False,indent=2))
    except ERRORS:
        parser.error('任务未结束、记录不全、日期格式错误或归档校验异常，已停止预览。')


if __name__=='__main__':
    main()
