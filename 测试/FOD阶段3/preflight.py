"""Read-only estimates and optional disposable recovery checks. No registration or migration."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
from contextlib import closing
from datetime import datetime

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'scripts'))
import fod_devices
import fod_overview
import fod_storage as st
from soundlog_memory.pipeline import Pipeline
from soundlog_memory.work_log import default_folder

DB = {'.sqlite', '.sqlite3', '.db'}
AUDIO = {'.wav', '.m4a', '.mp3', '.flac', '.aac'}
MODELS = ('Library/Application Support/FluidAudio/Models', '.cache/huggingface/hub',
          'Library/Caches/SoundlogCLI')
JOBS = ('local.soundlog.daily-delivery', 'local.soundlog.mount-monitor',
        'com.qqiang.basicmemory.daily-archive')


def sources(p, key):
    if key in fod_overview.MODULES:
        yield from st.items(key, fod_overview.location(p, key))
    elif key == 'originals':
        root = fod_overview.location(p, st.FARM)
        data = st.read(root/'config/registry.json')
        for index, entry in enumerate(data['sources']):
            path = Path(entry['root']).expanduser()
            if not path.is_absolute() or len(path.parts) < 4:
                raise ValueError('资料源位置需核对')
            yield path, str(index)
    elif key == 'cloudLog':
        yield default_folder(), '工作日志'
    elif key == 'archiveCode':
        runtime = p.programs['farmersmemory']/'运行环境'
        for base in (runtime/'统一归档中心', runtime/'统一归档中心/app',
                     runtime/'统一归档中心/ui', runtime, p.programs['farmersmemory']/'个人健康管理/佳明同步'):
            for path in base.iterdir():
                if path.suffix in {'.py', '.swift', '.html', '.js', '.css', '.sh', '.command'}:
                    yield path, path.name
    elif key == 'models':
        for name in MODELS:
            path = Path.home()/name
            if path.exists() or path.is_symlink():
                yield path, name
    elif key == 'settings':
        for path in (st.settings(st.SOUND).parent.parent, p.code.parent/'FOD/projects.json',
                     fod_overview.location(p, st.MEMORY)/'运行环境/配置',
                     fod_overview.location(p, st.FARM)/'config'):
            yield path, path.name
    elif key == 'launchAgents':
        for label in JOBS:
            path = Path.home()/'Library/LaunchAgents'/(label+'.plist')
            if path.exists() or path.is_symlink():
                yield path, label


def scan(entries, module=False, allowed=()):
    row = dict(roots=0, files=0, bytes=0, allocation=0, databases=0, links=0,
               unavailable=0, cloudOnly=0, brokenLinks=0, resolvedFiles=0, linkedBytes=0, brokenByRoot={})
    samples = dict(db=[], audio=[], note=[], pdf=[])
    def walk(path, name):
        try:
            info = path.lstat()
            if module and name in {'记忆库/运行/产品功能/real-e2e/.build','个人健康管理/佳明同步/.venv'}:
                return
            if stat.S_ISLNK(info.st_mode):
                if (module and name == '个人健康管理/记录/2026-10-12-Garmin导入'
                        and os.readlink(path) == '../佳明同步/2026-10-12-Garmin导入' and path.is_dir()):
                    return
                row['links'] += 1
                try:
                    target = path.resolve(strict=True)
                except (FileNotFoundError, RuntimeError):
                    row['brokenLinks'] += 1
                    group = str(row['roots'])
                    row['brokenByRoot'][group] = row['brokenByRoot'].get(group, 0) + 1
                    return
                if any(target.is_relative_to(root) for root in allowed) and target.is_file():
                    row['resolvedFiles'] += 1
                    row['linkedBytes'] += target.stat().st_size
                return
            if stat.S_ISDIR(info.st_mode):
                row['allocation'] += 4096
                for child in path.iterdir():
                    walk(child, name+'/'+child.name)
                return
            if not stat.S_ISREG(info.st_mode):
                row['unavailable'] += 1
                return
            size = info.st_size
            row['files'] += 1
            row['bytes'] += size
            row['allocation'] += max(1,(size+4095)//4096)*4096
            suffix = path.suffix.lower()
            if suffix in DB and path.name.lower() == 'thumbs.db' and not module:
                # Windows thumbnail files may use a .db suffix but contain OLE data.
                if not getattr(info,'st_flags',0) & getattr(stat,'SF_DATALESS',0x40000000):
                    with path.open('rb') as f:
                        if f.read(8) == bytes.fromhex('d0cf11e0a1b11ae1'):
                            return
            if suffix in DB:
                row['databases'] += 1
            if getattr(info,'st_flags',0) & getattr(stat,'SF_DATALESS',0x40000000):
                row['cloudOnly'] += 1
                return
            if suffix in DB:
                samples['db'].append(path)
            elif 0 < size <= 256*1024**2:
                if suffix in AUDIO and name.startswith('录音/已归档/'):
                    samples['audio'].append(path)
                if suffix == '.md' and name.startswith('笔记/工作日结/') and path.stem[:4].isdigit():
                    samples['note'].append(path)
                if suffix == '.pdf':
                    samples['pdf'].append(path)
        except OSError:
            row['unavailable'] += 1
    try:
        for path, name in entries:
            row['roots'] += 1
            if path.parent.resolve() != path.parent:
                row['unavailable'] += 1
            else:
                walk(path, name)
    except fod_overview.ERRORS:
        row['unavailable'] += 1
    row['needsReview'] = bool(not row['files'] or row['unavailable'] or row['links'] or row['cloudOnly'])
    return row, samples


def restore_one(source, kind, folder):
    source = source.absolute()
    if source.resolve() != source or not source.is_file():
        raise ValueError('样例位置异常')
    backup = folder/('backup'+source.suffix)
    target = folder/'restore'
    target.mkdir()
    dest = target/backup.name
    if kind == 'db':
        st.snapshot(source, backup)
    else:
        digest = st.sha(source)
        shutil.copyfile(source, backup)
        if digest != st.sha(backup) or digest != st.sha(source):
            raise ValueError('复制期间文件有变化')
    shutil.copyfile(backup, dest)
    if st.sha(dest) != st.sha(backup):
        raise ValueError('恢复校验失败')
    if kind == 'db':
        with closing(sqlite3.connect(dest.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            if db.execute('pragma integrity_check').fetchall() != [('ok',)]:
                raise ValueError('数据库不完整')
    if kind == 'audio':
        subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-i',dest,'-map','0:a:0',
                        '-t','3','-f','null','-'],capture_output=True,check=True,timeout=30)
    if kind == 'note' and not dest.read_text(encoding='utf-8').strip():
        raise ValueError('空日结')
    if kind == 'pdf':
        code = """import sys,hashlib,json
import pymupdf as fitz
def page(path):
    with fitz.open(path) as doc:
        if doc.page_count < 7: raise ValueError()
        pix = doc[6].get_pixmap(matrix=fitz.Matrix(.5,.5))
        if not pix.samples: raise ValueError()
        return doc.page_count, hashlib.sha256(pix.samples).digest()
a,b = map(page,sys.argv[1:])
if a != b: raise ValueError()
print(json.dumps({'pages':a[0],'page':7}))"""
        proc = subprocess.run([Path.home()/'.local/venvs/docs/bin/python','-I','-B','-c',code,source,dest],
                              capture_output=True,check=True,timeout=30)
        return json.loads(proc.stdout.splitlines()[-1])
    return True


def drill(candidates):
    report = {}
    for kind, paths in candidates.items():
        row = report[kind] = dict(candidates=len(paths), checked=0, rejected=0)
        for path in sorted(paths):
            try:
                with tempfile.TemporaryDirectory(prefix='fod-sample-') as tmp:
                    result = restore_one(path,kind,Path(tmp).resolve())
                row['checked'] += 1
                if kind == 'pdf':
                    row.update(result)
                if kind != 'db':
                    break
            except fod_overview.ERRORS+(sqlite3.Error,subprocess.SubprocessError):
                row['rejected'] += 1
                if kind != 'db' and row['rejected'] >= 30:
                    break
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--drill',action='store_true',help='在临时目录验证样例及模块数据库')
    args = parser.parse_args()
    p = Pipeline(ROOT,read_only=True)
    rows, candidates = {}, dict(db=[],audio=[],note=[],pdf=[])
    for key in fod_devices.CATEGORIES:
        module = key in fod_overview.MODULES
        allowed = {'models': (Path.home()/'.cache/huggingface/hub',),
                   'originals': (Path.home()/'zotero lab/storage',)}.get(key, ())
        row, sample = scan(sources(p,key),module,allowed)
        rows[key] = row
        candidates['db'].extend(sample['db'])
        for kind, category in [('audio',st.SOUND),('note',st.MEMORY),('pdf','originals')]:
            if category == key:
                candidates[kind] = sample[kind]
    candidates['db'] = list(dict.fromkeys(candidates['db']))
    total = sum(row['allocation'] + row['linkedBytes'] + row['resolvedFiles']*4096 for row in rows.values())
    cli = ROOT/'.build/release/SoundlogCLI'
    proof = fod_devices.coverage(p)
    tasks = fod_overview.tasks(p)
    report = dict(categories=rows, estimateWithReserve=total+max(st.RESERVE,total//20),
                  freeLocal=shutil.disk_usage(ROOT).free, coverage=proof,
                  tasks=[{k:v for k,v in task.items() if k in ('kind','state','date','time')}
                         for task in tasks['tasks']+[tasks['garmin']]],
                  productionCLI=st.sha(cli) if cli.is_file() else None,
                  localOnly=True, release=False)
    report['externalPhysicalDisks'] = None
    try:
        import plistlib
        raw = subprocess.run(['/usr/sbin/diskutil','list','-plist','external','physical'],
                             capture_output=True,check=True,timeout=10)
        report['externalPhysicalDisks'] = len(plistlib.loads(raw.stdout)['WholeDisks'])
    except (OSError,KeyError,ValueError,subprocess.SubprocessError,plistlib.InvalidFileException):
        pass
    if args.drill:
        report['localDrill'] = drill(candidates)
        if report['productionCLI']:
            test = subprocess.run([sys.executable,'-B',ROOT/'测试/FOD三期/verify_cli.py',cli],
                                  capture_output=True,timeout=300)
            report['cliProbe'] = dict(productionPath=True, engines='mock', passed=test.returncode == 0,
                                      unchanged=st.sha(cli)==report['productionCLI'],
                                      gzipRecreated=b'assert not raw.exists()' in test.stderr)
    report['checkedAt'] = datetime.now(fod_overview.ZONE).isoformat(timespec='seconds')
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
