"""Soundlog cold-audio preview and verified external-drive offload."""
import argparse
import fcntl
import hashlib
from datetime import date, datetime
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

import fod_storage as st
from soundlog_memory.cold_media import ERRORS, busy, local
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Asia/Shanghai")
from soundlog_memory import audio_archive, cold_media, windows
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


def verified_group(root, source, sha, start, boundary, *, all_processed=False):
    require(source['sourceSHA256']==sha and datetime.fromisoformat(source['start'])==start)
    end = datetime.fromisoformat(source['end'])
    if all_processed:
        require(start < end)
    else:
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


def candidates(root, today, holds=(), *, all_processed=False):
    boundary = cutoff(today)
    idle(root)
    archive = local(root,'产出/每日录音归档')
    index = local(archive,'latest.json')
    index_hash = st.sha(index)
    docs = st.read(index)['days']
    groups, skipped, seen = [], 0, set()
    for day, ref in sorted(docs.items()):
        if not all_processed and date.fromisoformat(day)>=boundary:
            continue
        require(re.fullmatch(day+r'/[0-9a-f]{64}.json',ref['path']))
        path = local(archive,ref['path'])
        require(path.is_file())
        payload = path.read_bytes()
        require(hashlib.sha256(payload).hexdigest()==ref['sha256'])
        doc = json.loads(payload)
        require(doc['date']==day)
        for sha, source in doc['sources'].items():
            if sha in seen:
                continue
            try:
                start = datetime.fromisoformat(source['start'])
                if start.date().isoformat()!=day:
                    continue
                require(day not in holds and sha not in holds)
                original = st.relocate(st.SOUND, source['audio'], root)
                if not original.exists():
                    continue
                groups.append((day,verified_group(root,source,sha,start,boundary,all_processed=all_processed)))
                seen.add(sha)
            except ERRORS:
                skipped += 1
    idle(root)
    require(st.sha(index)==index_hash)
    return groups, skipped


def preview(root, today, holds=(), *, all_processed=False):
    groups, skipped = candidates(root, today, holds, all_processed=all_processed)
    rows = [{'date':day,'kind':item['kind'],'bytes':item['bytes'],'sha256':item['sha256']}
            for day, group in groups for item in group]
    return {'mode':'preview','retainFrom':None if all_processed else cutoff(today).isoformat(),
            'allProcessed':all_processed,'items':rows,
            'skippedGroups':skipped,'candidateBytes':sum(row['bytes'] for row in rows),
            'releasedBytes':0,'requiresReview':True}


def audit(root):
    """Compare local originals to the registered list. No drive or backup is assumed."""
    root = Path(root).resolve()
    catalog = cold_media.cold_catalog(root)
    registered = catalog.get('files', {})
    archive = local(root, '录音/已归档')
    hashes = set()
    for folder in (archive, local(root, '录音/待处理')):
        if not folder.exists():
            continue
        for path in folder.iterdir():
            if path.suffix.lower() in AUDIO:
                hashes.add(record(path, 'audio')['sha256'])
    missing = registered.keys() - hashes
    return dict(registered=len(registered), alsoLocal=len(registered.keys() & hashes),
                noLocalMatch=len(missing), noLocalBytes=sum(registered[h] for h in missing),
                localUnregistered=len(hashes - registered.keys()),
                deviceVerified=False, independentBackupVerified=False)


def offload(root, mount, **options):
    # The workbench and mount watcher may notice the same volume simultaneously.
    root = Path(root).resolve()
    lock = local(root, '记忆库/运行/自动管线/cold-sync.lock')
    with lock.open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return _offload(root, mount, **options)


def _offload(root, mount, *, subdir='AIdata/cold/audio', allow_unencrypted=False,
            all_processed=True, prune_local=False, holds=(), auto_offload=True):
    """Copy verified processed recordings to an external drive and register cold-audio.json."""
    root = Path(root).resolve()
    idle(root)
    clean_subdir = cold_media._clean_subdir(subdir)
    dev_info = cold_media.inspect_external_device(mount, require_encrypted=not allow_unencrypted)
    mount_path = cold_media.device(dev_info)
    existing = cold_media.cold_catalog(root)
    if existing:
        require(existing['device']['uuid'] == dev_info['uuid'])
        require(existing.get('subdir', 'FOD-Cold/audio') == clean_subdir)
    target_dir = mount_path / clean_subdir
    target_dir.mkdir(parents=True, exist_ok=True)
    require(target_dir.resolve() == target_dir and not target_dir.is_symlink()
            and target_dir.stat().st_dev == mount_path.stat().st_dev)

    groups, skipped = candidates(root, datetime.now(ZONE).date(), holds=holds, all_processed=all_processed)
    audio_items = [(day, item) for day, group in groups for item in group if item['kind'] == 'audio']
    rel_map = {item['sha256']: f"{day[:7]}/{item['path'].name}" for day, item in audio_items}
    need_copy = [item for _, item in audio_items if not (target_dir / rel_map[item['sha256']]).exists()]
    if need_copy:
        st.check_space(target_dir, [(item['path'], item['sha256']) for item in need_copy])

    copied = reused = 0
    for day, item in audio_items:
        src, sha, size = item['path'], item['sha256'], item['bytes']
        rel_path = rel_map[sha]
        dst = target_dir / rel_path
        dst.parent.mkdir(parents=True, exist_ok=True)
        require(dst.parent.resolve() == dst.parent and not dst.parent.is_symlink()
                and dst.parent.stat().st_dev == mount_path.stat().st_dev)
        if dst.is_symlink():
            raise ValueError('冷存目标不可为符号链接')
        if dst.exists():
            require(dst.is_file() and dst.stat().st_size == size and st.sha(dst) == sha)
            reused += 1
        else:
            temp = tempfile.NamedTemporaryFile(dir=dst.parent, prefix='.cold-', delete=False)
            stage = Path(temp.name)
            try:
                with temp, src.open('rb') as stream:
                    shutil.copyfileobj(stream, temp, length=1024*1024)
                    temp.flush()
                    os.fsync(temp.fileno())
                require(stage.stat().st_size == size and st.sha(stage) == sha and st.sha(src) == sha)
                os.replace(stage, dst)
                copied += 1
            finally:
                stage.unlink(missing_ok=True)

    # Re-verify device mount and every target file before updating cold-audio.json.
    cold_media.device(dev_info)
    files = dict(existing.get('files', {}))
    paths = dict(existing.get('paths', {}))
    for _, item in audio_items:
        sha = item['sha256']
        rel_path = rel_map[sha]
        dst = target_dir / rel_path
        require(dst.is_file() and not dst.is_symlink()
                and dst.stat().st_size == item['bytes'] and st.sha(dst) == sha)
        files[sha] = item['bytes']
        paths[sha] = rel_path

    catalog = {
        'version': 1,
        'sourceId': cold_media.identity(st.SOUND, root),
        'verified': True,
        'subdir': clean_subdir,
        'autoOffload': bool(auto_offload),
        'device': dev_info,
        'files': files,
        'paths': paths,
    }
    catalog_path = local(root, '记忆库/运行/自动管线/cold-audio.json')
    st.write(catalog_path, catalog)
    # Verify persisted catalog parses cleanly.
    cold_media.cold_catalog(root)

    pruned = released = 0
    if prune_local:
        idle(root)
        for _, item in audio_items:
            src = item['path']
            if src.is_file() and not src.is_symlink() and st.sha(src) == item['sha256']:
                src.unlink()
                pruned += 1
                released += item['bytes']

    return {
        'mode': 'offload',
        'mount': str(mount_path),
        'subdir': clean_subdir,
        'totalAudio': len(audio_items),
        'copied': copied,
        'reused': reused,
        'pruned': pruned,
        'releasedBytes': released,
        'skippedGroups': skipped,
        'registeredTotal': len(files),
    }


def pending(root):
    root = Path(root).resolve()
    registered = cold_media.cold_catalog(root).get('files', {})
    groups, skipped = candidates(root, datetime.now(ZONE).date(), all_processed=True)
    items = [item for _, group in groups for item in group
             if item['kind'] == 'audio' and item['sha256'] not in registered]
    return dict(pending=len(items), candidateBytes=sum(i['bytes'] for i in items), skippedGroups=skipped)


def auto_sync(root):
    return sync_registered(root)


def sync_registered(root, *, manual=False):
    """If cold-audio.json opts into autoOffload and the registered drive is mounted, offload new audio."""
    root = Path(root).resolve()
    catalog = cold_media.cold_catalog(root)
    if not catalog or (not manual and not catalog.get('autoOffload')):
        return {'mode': 'auto_sync', 'status': 'disabled'}
    dev = catalog['device']
    try:
        mount = cold_media.device(dev)
    except FileNotFoundError:
        return {'mode': 'auto_sync', 'status': 'offline'}
    try:
        idle(root)
    except ValueError:
        return {'mode': 'auto_sync', 'status': 'busy'}
    # A retained local original must not trigger a full rehash every 30 seconds.
    names = {Path(rel).name for rel in catalog.get('paths', {}).values()}
    archive = local(root, '录音/已归档')
    if not manual and (not archive.exists() or not any(
            p.suffix.lower() in AUDIO and p.name not in names for p in archive.iterdir())):
        return {'mode': 'auto_sync', 'status': 'current'}
    result = offload(
        root,
        mount,
        subdir=catalog.get('subdir', 'FOD-Cold/audio'),
        allow_unencrypted=not dev.get('requireEncrypted', True),
        all_processed=True,
        prune_local=False,
        auto_offload=catalog.get('autoOffload', False),
    )
    result['status'] = 'synced'
    return result


def main():
    parser = argparse.ArgumentParser(description='预览或执行已核实录音的外置盘冷存转存。')
    parser.add_argument('--as-of',type=date.fromisoformat,default=datetime.now(ZONE).date())
    parser.add_argument('--hold',action='append',default=[],help='保留日期或录音的完整 SHA-256，可重复')
    parser.add_argument('--all-processed',action='store_true',help='包含全部已完成处理的录音，不限三个月')
    parser.add_argument('--offload',type=Path,help='将已核实录音转存到指定外置卷根目录，例如 /Volumes/QQ移动硬盘')
    parser.add_argument('--subdir',default='AIdata/cold/audio',help='外置卷内相对子目录')
    parser.add_argument('--allow-unencrypted',action='store_true',help='允许未加密的物理外置盘（仍校验 UUID 与 SHA-256）')
    parser.add_argument('--prune-local',action='store_true',help='在冷存校验并登记完成后删除本机已归档原音')
    parser.add_argument('--no-auto-offload',action='store_true',help='登记时不启用连盘自动迁移')
    parser.add_argument('--audit', action='store_true', help='只读比对本机原音和冷存清单，未连接设备时不能证明盘上副本可用')
    parser.add_argument('--auto-sync',action='store_true',help='若已登记冷存盘在线且管线空闲，自动迁移新完成的录音')
    args = parser.parse_args()
    try:
        for item in args.hold:
            if not re.fullmatch('[0-9a-f]{64}',item):
                require(date.fromisoformat(item).isoformat()==item)
        root = st.sound_root(Path(__file__).resolve().parents[1])
        if args.audit:
            print(json.dumps(audit(root), ensure_ascii=False, indent=2))
        elif args.auto_sync:
            print(json.dumps(auto_sync(root),ensure_ascii=False,indent=2))
        elif args.offload:
            print(json.dumps(offload(
                root, args.offload, subdir=args.subdir,
                allow_unencrypted=args.allow_unencrypted,
                all_processed=True,
                prune_local=args.prune_local,
                holds=args.hold,
                auto_offload=not args.no_auto_offload,
            ),ensure_ascii=False,indent=2))
        else:
            print(json.dumps(preview(root,args.as_of,args.hold,all_processed=args.all_processed),ensure_ascii=False,indent=2))
    except ERRORS as error:
        parser.error(f'任务未结束、记录不全、日期格式错误或归档校验异常，已停止操作：{error}')


if __name__=='__main__':
    main()
