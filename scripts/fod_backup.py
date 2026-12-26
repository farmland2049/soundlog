"""Local FOD snapshots and recovery drills on explicitly selected physical volumes."""
from contextlib import closing
from datetime import datetime, timezone
import fcntl
import os
from pathlib import Path
import plistlib
import re
import shutil
import sqlite3
import subprocess
import tempfile
import uuid

import fod_cold
import fod_overview as overview
import fod_storage as st
from soundlog_memory import cold_media as media

ACTIONS = {'preview', 'sync', 'full', 'incremental', 'verify'}
ERRORS = media.ERRORS + (subprocess.SubprocessError, plistlib.InvalidFileException, sqlite3.Error)
BATCH = re.compile(r'\d{8}T\d{6}Z-[a-f0-9]{12}')
EXTRAS = ('originals', 'cloudLog', 'archiveCode', 'models', 'settings', 'launchAgents')
DB_SUFFIXES = {'.db', '.sqlite', '.sqlite3'}


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def devices():
    rows = []
    for mount in sorted(Path('/Volumes').iterdir()):
        try:
            descriptor = media.inspect_external_device(mount, require_encrypted=False)
            info = media._disk_info(mount)
            rows.append({**descriptor, 'name': mount.name,
                         'encrypted': any(info.get(k) is True for k in ('Encryption', 'FileVault', 'Encrypted'))})
        except ERRORS:
            continue
    return rows


def physical_disks(mount):
    info = media._disk_info(mount)
    stores = info.get('APFSPhysicalStores')
    if not stores:
        values = [info.get('ParentWholeDisk') or info.get('DeviceIdentifier')]
    else:
        values = [media._disk_info(store['APFSPhysicalStore']).get('ParentWholeDisk') for store in stores]
    if not values or not all(isinstance(p, str) and re.fullmatch(r'disk\d+', p) for p in values):
        return set()
    return set(values)


def batch_folder(mount, create=False):
    folder = media.local(mount, 'AIdata/backups')
    if create:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.exists():
        media.check(folder.is_dir() and folder.stat().st_dev == mount.stat().st_dev)
    return folder


def batches(folder, uid):
    if not folder.is_dir():
        return
    for path in sorted(folder.iterdir(), reverse=True):
        if not BATCH.fullmatch(path.name) or path.is_symlink() or not path.is_dir():
            continue
        try:
            report = media.checked_json(path/'snapshot.json', 32*1024*1024)
            if report['version'] == 1 and report['uuid'] == uid and report['batch'] == path.name:
                yield path, report
        except ERRORS:
            continue


def reusable(previous, manifest, stats):
    def link(source, target, relative):
        digest = manifest.get(relative)
        if digest:
            old = media.local(previous, relative)
            if old.is_file() and st.sha(source) == digest and st.sha(old) == digest:
                if source.stat().st_mtime_ns == old.stat().st_mtime_ns and source.stat().st_mode == old.stat().st_mode:
                    try:
                        os.link(old, target, follow_symlinks=False)
                    except OSError:
                        return False
                    stats['reused'] += 1
                    return True
        return False
    return link


def backup_cold(stage, catalog, destination, previous, stats):
    files = catalog.get('files', {})
    if not files:
        return {'covered': 0, 'missing': 0, 'separateDisk': False}
    info = catalog['device']
    try:
        source = media.device(info)
    except ERRORS:
        return {'covered': 0, 'missing': len(files), 'separateDisk': False}
    source_disks, dest_disks = physical_disks(source), physical_disks(destination)
    separate = bool(source_disks and dest_disks and source_disks.isdisjoint(dest_disks))
    out = stage/'cold-audio'
    out.mkdir(mode=0o700)
    old_path, old_report = previous or (None, {})
    old_manifest = old_report.get('coldFiles', {})
    reuse = reusable(old_path/'cold-audio', old_manifest, stats) if old_path else None
    copied = {}
    for digest, size in files.items():
        rel = catalog.get('paths', {}).get(digest, digest)
        try:
            file = media.local(source, catalog.get('subdir', 'FOD-Cold/audio')+'/'+rel)
            if not file.is_file() or file.stat().st_dev != source.stat().st_dev or file.stat().st_size != size:
                continue
            if st.sha(file) != digest:
                continue
        except ERRORS:
            continue
        target = media.local(out, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        if reuse is None or not reuse(file, target, rel):
            st.check_space(target.parent, [(file, file.name)])
            shutil.copy2(file, target)
        if st.sha(target) != digest:
            raise ValueError('冷存原音复制校验失败')
        copied[rel] = digest
    media.device(info)
    return {'covered': len(copied), 'missing': len(files)-len(copied),
            'separateDisk': separate, 'coldFiles': copied}


def extra_sources(pipeline, category):
    home = Path.home()
    if category == 'originals':
        farm = overview.location(pipeline, st.FARM)
        for number, entry in enumerate(st.read(farm/'config/registry.json')['sources']):
            source = Path(entry['root']).expanduser()
            if not source.is_absolute() or len(source.parts) < 4:
                raise ValueError('登记的专业资料路径无效')
            yield source, str(number)
    elif category == 'cloudLog':
        from soundlog_memory.work_log import default_folder
        yield default_folder(), '工作日志'
    elif category == 'archiveCode':
        center = pipeline.programs['farmersmemory']/'运行环境/统一归档中心'
        farm_memory = pipeline.programs['farmersmemory']
        for folder in (center, center/'ui', center/'app', center.parent, farm_memory/'个人健康管理/佳明同步'):
            if folder.is_dir() and folder.resolve() == folder:
                for file in sorted(folder.iterdir()):
                    if file.suffix in {'.py', '.swift', '.html', '.js', '.css', '.sh', '.command'}:
                        yield file, str(file.relative_to(farm_memory))
    elif category == 'models':
        for name in ('Library/Application Support/FluidAudio/Models', '.cache/huggingface/hub',
                     'Library/Caches/SoundlogCLI'):
            source = home/name
            if source.exists() or source.is_symlink():
                yield source, name
    elif category == 'settings':
        for path, name in ((st.settings(st.SOUND).parent, 'locations'),
                           (pipeline.code.parent/'FOD/projects.json', 'projects.json')):
            if path.exists() or path.is_symlink():
                yield path, name
    else:
        for label in ('local.soundlog.daily-delivery', 'local.soundlog.mount-monitor',
                      'com.qqiang.basicmemory.daily-archive'):
            path = home/'Library/LaunchAgents'/(label+'.plist')
            if path.exists() or path.is_symlink():
                yield path, path.name


def extra_entries(source, relative, counts, allow_links):
    if source.is_symlink():
        try:
            resolved = source.resolve(strict=True)
            if not allow_links or not resolved.is_relative_to(allow_links) or not resolved.is_file():
                counts['skipped'] += 1
                return
            source = resolved
        except (OSError, RuntimeError):
            counts['skipped'] += 1
            return
    if source.name == '.DS_Store':
        return
    if source.is_file() and source.resolve() == source:
        yield source, relative
    elif source.is_dir() and source.resolve() == source:
        for child in sorted(source.iterdir()):
            yield from extra_entries(child, relative+'/'+child.name, counts, allow_links)
    else:
        counts['skipped'] += 1


def backup_extras(pipeline, stage, previous, stats):
    result = {}
    for category in EXTRAS:
        counts = {'files': 0, 'skipped': 0}
        out = stage/'extras'/category
        (out/'data').mkdir(parents=True)
        previous_path, previous_report = previous or (None, {})
        prior = None
        if previous_path:
            candidate = previous_path/'extras'/category
            manifest = candidate/'manifest.json'
            old_digest = previous_report.get('extraManifests', {}).get(category)
            if old_digest and st.sha(media.local(candidate, 'manifest.json')) == old_digest:
                prior = reusable(candidate/'data', st.read(manifest), stats)
        files = {}
        roots = list(extra_sources(pipeline, category))
        for source, name in roots:
            # Reuse the reviewed source boundaries from the migration preflight.
            allowed = None
            if category == 'models' and source.resolve() == source:
                allowed = source
            elif category == 'originals':
                zotero = Path.home()/'zotero lab/storage'
                if zotero.is_dir() and zotero.resolve() == zotero:
                    allowed = zotero
            for file, relative in extra_entries(source, name, counts, allowed):
                target = media.local(out, 'data/'+relative)
                if file.name.endswith(('-wal', '-journal', '-shm')) and file.with_name(file.name.rsplit('-', 1)[0]).suffix in DB_SUFFIXES:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                sqlite = False
                if file.suffix.lower() in DB_SUFFIXES:
                    with file.open('rb') as stream:
                        sqlite = stream.read(16) == b'SQLite format 3\x00'
                if sqlite:
                    st.snapshot(file, target)
                else:
                    if prior is None or not prior(file, target, relative):
                        st.check_space(target.parent, [(file, file.name)])
                        shutil.copy2(file, target)
                    if st.sha(target) != st.sha(file):
                        raise ValueError('补充资料复制校验失败')
                files[relative] = st.sha(target)
        counts['files'] = len(files)
        counts['state'] = 'partial' if counts['skipped'] else ('covered' if files else 'empty')
        result[category] = counts, files
    return result


def snapshot(pipeline, selected, mode):
    uid = selected['uuid']
    mount = media.device(selected)
    folder = batch_folder(mount, create=True)
    previous = next(batches(folder, uid), None) if mode == 'incremental' else None
    stats = {'reused': 0}
    marks = {}
    source_ids = {}
    batch = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ-') + uuid.uuid4().hex[:12]
    with tempfile.TemporaryDirectory(prefix='.fod-stage-', dir=folder) as scratch:
        stage = Path(scratch)/'snapshot'
        stage.mkdir(mode=0o700)
        for key in overview.MODULES:
            root = overview.location(pipeline, key)
            source_ids[key] = media.identity(key, root)
            reuse = None
            if previous:
                old, report = previous
                if report.get('sourceIds', {}).get(key) == source_ids[key]:
                    manifest = media.local(old, key+'/manifest.json')
                    if st.sha(manifest) == report['manifests'][key]:
                        reuse = reusable(old/key/'data', st.read(manifest)['files'], stats)
            st.transfer(key, root, stage/key, reuse=reuse)
            marks[key] = st.sha(stage/key/'manifest.json')
        extras = backup_extras(pipeline, stage, previous, stats)
        catalog = media.cold_catalog(pipeline.root)
        cold = backup_cold(stage, catalog, mount, previous, stats)
        if any(media.identity(key, overview.location(pipeline, key)) != source_ids[key] for key in source_ids):
            raise ValueError('备份期间数据位置发生变化，请重新执行')
        report = dict(version=1, uuid=uid, batch=batch, mode=mode, completedAt=timestamp(),
                      manifests=marks, sourceIds=source_ids,
                      extras={k: pair[0] for k, pair in extras.items()},
                      **stats, **cold)
        if extras:
            # Keep potentially large file tables in their own verified manifests.
            for key, (_, files) in extras.items():
                st.write(stage/'extras'/key/'manifest.json', files)
            report['extraManifests'] = {key: st.sha(stage/'extras'/key/'manifest.json') for key in extras}
        st.write(stage/'snapshot.json', report)
        media.device(selected)
        stage.rename(folder/batch)
    return report


def integrity(folder, *, sqlite_only=False):
    count = 0
    for path in folder.rglob('*'):
        if path.suffix.lower() not in DB_SUFFIXES or not path.is_file():
            continue
        if sqlite_only:
            with path.open('rb') as stream:
                if stream.read(16) != b'SQLite format 3\x00':
                    continue
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1', uri=True)) as db:
            if db.execute('pragma integrity_check').fetchall() != [('ok',)]:
                raise ValueError('恢复数据库检查失败')
        count += 1
    return count


def restore_check(selected, batch):
    uid = selected['uuid']
    mount = media.device(selected)
    folder = batch_folder(mount)
    found = next(((path, report) for path, report in batches(folder, uid) if path.name == batch), None)
    if found is None:
        raise ValueError('备份批次不可用，请刷新后选择')
    source, report = found
    manifest_sha = st.sha(source/'snapshot.json')
    count = 0
    with tempfile.TemporaryDirectory(prefix='fod-restore-') as scratch:
        target = Path(scratch).resolve()
        for module in overview.MODULES:
            manifest = media.local(source, module+'/manifest.json')
            if st.sha(manifest) != report['manifests'][module]:
                raise ValueError('备份清单已变化')
            restored = st.transfer(module, source/module, target/module, restore=True)
            count += integrity(restored)
        for category, digest in report.get('extraManifests', {}).items():
            if category not in EXTRAS:
                raise ValueError('备份范围无效')
            base = media.local(source, 'extras/'+category)
            manifest = media.local(base, 'manifest.json')
            origin = media.local(base, 'data')
            files = st.read(manifest)
            if st.sha(manifest) != digest or {k:v for k,v in st.inventory(origin).items() if v} != files:
                raise ValueError('补充资料清单不符')
            st.check_space(target, [(origin, category)])
            recovered = target/category
            shutil.copytree(origin, recovered)
            if {k:v for k,v in st.inventory(recovered).items() if v} != files:
                raise ValueError('补充资料恢复校验失败')
            count += integrity(recovered, sqlite_only=True)
        cold_files = report.get('coldFiles', {})
        if cold_files:
            cold = media.local(source, 'cold-audio')
            copied = target/'cold-audio'
            if {k: v for k, v in st.inventory(cold).items() if v} != cold_files:
                raise ValueError('冷存备份文件与清单不符')
            st.check_space(target, [(cold, 'cold-audio')])
            shutil.copytree(cold, copied)
            if {k: v for k, v in st.inventory(copied).items() if v} != cold_files:
                raise ValueError('恢复原音哈希不符')
        media.device(selected)
        if st.sha(source/'snapshot.json') != manifest_sha:
            raise ValueError('恢复期间备份批次清单已变化')
    return {'batch': batch, 'uuid': uid, 'databases': count, 'coldRestored': len(cold_files),
            'completedAt': timestamp(), 'manifestSHA256': manifest_sha}


def runtime(pipeline, name):
    return media.local(pipeline.home, name)


def view(pipeline, include_devices=False):
    history = runtime(pipeline, 'storage-history.json')
    rows = media.checked_json(history).get('runs', []) if history.exists() else []
    active = overview.busy(runtime(pipeline, 'storage-actions.lock'))
    if rows and rows[0]['state'] == 'running' and not active:
        rows[0]['state'] = 'interrupted'
    result = {'runs': rows, 'active': active}
    if include_devices:
        targets = devices()
        for target in targets:
            target['batches'] = []
            try:
                mount = media.device(target)
                for path, report in list(batches(batch_folder(mount), target['uuid']))[:20]:
                    item = {k: report.get(k) for k in ('batch', 'mode', 'completedAt', 'covered', 'missing', 'separateDisk')}
                    item['restoredAt'] = next((row['completedAt'] for row in rows if
                        row['action'] == 'verify' and row['state'] == 'success'
                        and row['result']['uuid'] == target['uuid'] and row['result']['batch'] == path.name
                        and row['result']['manifestSHA256'] == st.sha(path/'snapshot.json')), None)
                    target['batches'].append(item)
            except ERRORS:
                target['unavailable'] = True
        result['devices'] = targets
    return result


def start(pipeline, request, dispatch):
    if not isinstance(request, dict) or request.get('action') not in ACTIONS:
        raise ValueError('储存操作无效')
    action = request['action']
    selected = None
    batch = request.get('batch')
    if action in {'full', 'incremental', 'verify'}:
        selected = next((d for d in devices() if d['uuid'] == request.get('uuid')
                         and d['mount'] == request.get('mount')), None)
        if selected is None:
            raise ValueError('目标设备已离线或发生变化')
        if action == 'verify' and (not isinstance(batch, str) or not BATCH.fullmatch(batch)):
            raise ValueError('请选择备份批次')
    lock = runtime(pipeline, 'storage-actions.lock').open('a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = runtime(pipeline, 'storage-history.json')
        existing = media.checked_json(path).get('runs', []) if path.exists() else []
        for row in existing:
            if row['state'] == 'running':
                row['state'] = 'interrupted'
        row = {'action': action, 'state': 'running', 'startedAt': timestamp()}
        rows = [row] + existing[:29]
        st.write(path, {'runs': rows})

        def work():
            try:
                if action == 'preview':
                    data = fod_cold.pending(pipeline.root)
                elif action == 'sync':
                    data = fod_cold.sync_registered(pipeline.root, manual=True)
                    if data['status'] not in {'synced', 'current'}:
                        raise ValueError('冷存盘离线、尚未登记或有任务正在运行')
                elif action == 'verify':
                    data = restore_check(selected, batch)
                else:
                    data = snapshot(pipeline, selected, action)
                # Keep path maps and individual recording hashes out of the workbench receipt.
                keys = {'batch', 'reused', 'covered', 'missing', 'separateDisk', 'databases',
                        'coldRestored', 'copied', 'pending', 'candidateBytes', 'skippedGroups', 'uuid',
                        'manifestSHA256', 'extras', 'status', 'registeredTotal'}
                partial = action in {'full', 'incremental'} and (
                    data['missing'] or any(info['skipped'] for info in data['extras'].values()))
                row.update(state='partial' if partial else 'success', result={k: v for k, v in data.items() if k in keys})
            except ERRORS as error:
                row.update(state='failed', error=str(error)[:250] or type(error).__name__)
            finally:
                try:
                    row['completedAt'] = timestamp()
                    st.write(path, {'runs': rows})
                finally:
                    lock.close()
        dispatch(work)
    except BaseException:
        lock.close()
        raise
    return row
