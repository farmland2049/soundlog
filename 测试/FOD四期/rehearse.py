"""macOS local rehearsal only. Never select, modify or publish into a live library."""
import ctypes
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FARM = ROOT.parent/'farmland'
MEMORY = ROOT.parents[1]/'05-日常工具/farmersmemory'
FM = MEMORY/'运行环境/统一归档中心'
sys.path.insert(0, str(ROOT/'scripts'))
import fod_storage as st
from soundlog_memory import audio_archive, audio_access, basic_memory_daily
from soundlog_memory.store import write_json

TOOLS = {st.SOUND: ROOT/'scripts/fod_storage.py', st.FARM: FARM/'program/fod_storage.py',
         st.MEMORY: FM/'fod_storage.py'}
LIVE = {st.SOUND: ROOT, st.FARM: FARM/'knowledge', st.MEMORY: MEMORY}
PY = MEMORY/'运行环境/venv/bin/python'


def isolated(home, *args, cwd=None):
    assert home.is_dir() and home.resolve() != Path.home().resolve()
    env = dict(HOME=str(home), PATH='/usr/bin:/bin:/usr/sbin:/sbin', LANG='en_US.UTF-8',
               HF_HUB_OFFLINE='1', DO_NOT_TRACK='1', PYTHONDONTWRITEBYTECODE='1')
    result = subprocess.run(args, env=env, cwd=cwd or home, capture_output=True, text=True, timeout=150)
    if result.returncode:
        raise RuntimeError(f'隔离进程失败 {Path(args[0]).name} ({result.returncode})')
    return result.stdout.strip()


def clone_inputs(module, source, stage):
    # APFS copy-on-write. Open SQLite only in the isolated tree, never on live WAL files.
    clone = ctypes.CDLL(None, use_errno=True).clonefile
    clone.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
    def scan():
        state = {}
        for base, key in st.items(module, source):
            for rel, path in st.files(base, key, live=True):
                s = path.lstat()
                state[rel] = (path, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
        return state
    before = scan()
    stage.mkdir()
    for rel, (path, *_) in before.items():
        target = stage/rel
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            if clone(os.fsencode(path), os.fsencode(target), 1) != 0:
                raise OSError(ctypes.get_errno(), '本机临时克隆失败')
    if before != scan():
        raise ValueError('读取期间源库发生变化，请在写入结束后重试')
    if module == st.MEMORY:
        alias = Path('个人健康管理/记录/2026-10-12-Garmin导入')
        if (source/alias).is_symlink():
            (stage/alias).symlink_to(os.readlink(source/alias))
    st.write(stage/st.MARK, dict(module=module, version=1, id='isolated', origins=[str(source)]))
    return sum(p.is_file() for p, *_ in before.values())


def sqlite_checks(folder, files):
    count = 0
    for rel, digest in files.items():
        path = folder/rel
        if digest and path.suffix in ('.db', '.sqlite', '.sqlite3'):
            with closing(sqlite3.connect(path)) as db:
                assert db.execute('pragma integrity_check').fetchall() == [('ok',)]
            count += 1
    return count


def single_day(work):
    sys.path.insert(0, str(ROOT/'测试/FOD三期'))
    import verify_copies as v
    groups = {}
    for path in v.RUNS.rglob(v.windows.NAME):
        if path.is_symlink():
            raise ValueError('拒绝链接')
        day = st.read(path.with_name('sound-events.json'))['recordingStartLocal'][:10]
        groups.setdefault(day, []).append(path)
    day = max(groups)
    return v.run_day(day, groups[day], True)['restored']


def rehearse(module, work):
    source = LIVE[module]
    assert not st.settings(module).exists() and not (source/st.MARK).exists()
    assert TOOLS[module].read_bytes() == TOOLS[st.SOUND].read_bytes()
    home, stage, backup, dest = [work/k for k in ('home','source','backup','restored')]
    home.mkdir()
    st.validate(module, source)
    inputs = list(st.items(module, source))
    st.check_space(work, inputs*2, live=True)
    count = clone_inputs(module, source, stage)
    print(module, 'isolated', count, flush=True)
    st.transfer(module, stage, backup)
    files = st.read(backup/'manifest.json')['files']
    assert not any(name.endswith(('-sqlite-shm','-sqlite-wal','.sqlite-shm','.sqlite-wal','.db-shm','.db-wal')) for name in files)
    print(module, 'backup verified', flush=True)
    st.transfer(module, backup, dest, restore=True)
    report = dict(candidateFiles=count, restoredFiles=sum(v is not None for v in files.values()),
                  sqliteDatabases=sqlite_checks(dest, files))
    def cli(*args):
        return isolated(home, sys.executable, '-B', TOOLS[module], *args)
    cli('select', dest)
    assert cli('show') == str(dest)
    print(module, 'restored and selected in temporary HOME', flush=True)
    report.update(probes(module, home, dest))
    offline = dest.rename(work/'offline')
    try:
        cli('show')
    except RuntimeError:
        assert not dest.exists()
    else:
        raise AssertionError('失联后错误回退到默认库')
    offline.rename(dest)
    assert cli('show') == str(dest)
    cli('default')
    assert cli('show') == str(source)
    return dict(report, offlineStopped=True, temporarySelectionReset=True)


def probes(module, home, dest):
    if module == st.SOUND:
        return sound(home, dest)
    if module == st.FARM:
        return farm(home, dest)
    return memory(home, dest)


def sound(home, dest):
    archive = dest/'产出/每日录音归档'
    audio = dest/'录音/已归档'
    runs = dest/'产出/运行历史'
    days = st.read(archive/'latest.json')['days']
    original = st.sha(archive/'latest.json')
    clips = {}
    for path in runs.rglob('run-manifest.json'):
        info = st.read(path)
        track = audio/Path(info['inputPath']).name
        assert st.sha(track) == info['sourceSHA256']
        clips[track.name] = info['sourceSHA256']
    assert len(clips) == sum(p.is_file() for p in audio.iterdir())
    rows = {}
    for day, items in audio_archive.utterance_days(archive):
        row = next((r for r in items if r['text'].strip()), None)
        if row:
            rows[day] = row
    assert rows and clips
    hits = audio_archive.search_utterance_queries(archive, [r['text'].strip()[:10] for r in rows.values()])
    assert all(h['totalMatches'] for h in hits)
    notes = home/'notes'
    assert len(basic_memory_daily.sync_sources(notes, archive, days)) == len(days)
    for day in (min(rows), max(rows)):
        row = rows[day]
        stream, actual, size = audio_access.open_verified(dest, row['id'])
        with stream:
            assert stream.read(32) and size and actual == row
        found = json.loads(isolated(home, sys.executable, '-B', ROOT/'scripts/soundlog_daily_record.py',
                                    '--notes', notes, '--date', day, '--evidence', row['id']))
        assert Path(found.pop('audio')) == audio/row['sourceFile'] and found == row
    result = audio_archive.publish(runs, audio, archive)
    assert not result['updatedDates'], len(result['updatedDates'])
    assert original == st.sha(archive/'latest.json')
    assert not basic_memory_daily.sync_sources(notes, archive, result['days'])
    return dict(verifiedAudio=len(clips), days=len(days), searchQueries=len(hits),
                historicalReadbacks=2, republishedChangedDays=0, changedMemoryDates=0)


def farm(home, dest):
    import base64
    # Use the existing relocatable runtime with this revision of the native app's action handler.
    resources = home/'Farmland.app/Contents/Resources'
    runtime = resources/'runtime'
    shutil.copytree(FARM/'releases/Farmland.app/Contents/Resources/runtime', runtime, symlinks=True)
    site, = (runtime/'lib').glob('python*/site-packages')
    for name in ('fod_storage.py','registry.py','journal.py','wiki_lint.py'):
        shutil.copyfile(FARM/'program'/name, site/name)
    shutil.copytree(FARM/'program/farmland_app', site/'farmland_app', dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns('__pycache__'))
    action = resources/'action.py'
    shutil.copyfile(FARM/'program/packaging/macos/action.py', action)
    python = runtime/'bin/python3'
    def dispatch(name, *args):
        data = base64.b64encode(json.dumps(dict(action=name,args=args)).encode()).decode()
        result = json.loads(isolated(home, python, '-I','-B',action,data,cwd=resources))
        assert 'value' in result
        return result['value']
    def refresh():
        return isolated(home, python, '-I','-B','-m','farmland_app.cli','refresh','fodprobe',cwd=resources)
    assert str(dest/'desktop') in isolated(home, python, '-I','-B','-m','farmland_app.cli','doctor',cwd=resources)
    # Only scan the generated document, never the registered external directories.
    source = home/'sample'
    source.mkdir()
    isolated(home,python,'-I','-B','-c',"""import pymupdf
doc = pymupdf.open()
for i in range(1,8):
    doc.new_page().insert_text((72,72), 'isolated sample page number ' + str(i) + (' probe8246xyz' if i==7 else ''))
doc.save('test.pdf')""",cwd=source)
    before = st.sha(source/'test.pdf')
    dispatch('source-add','fodprobe',str(source))
    assert refresh().endswith(' 1') and refresh().endswith(' 0')
    result = dispatch('search','probe8246xyz')
    assert 'test.pdf' in result and '7' in result
    with closing(sqlite3.connect(dest/'desktop/catalog.sqlite')) as db:
        hit, = db.execute("select p.id,p.anchor from passages p join files f on p.file=f.id where f.source='fodprobe' and p.body like '%probe8246xyz%'").fetchall()
    assert '7' in hit[1] and 'probe8246xyz' in dispatch('show',str(hit[0]))
    assert before == st.sha(source/'test.pdf')
    wiki = list((dest/'wiki').rglob('*.md'))
    matches = isolated(home,sys.executable,'-B',FARM/'program/kwsearch.py','磁浮','--wiki')
    assert wiki and '磁浮' in matches and 'wiki 编译层 0 处' not in matches
    return dict(wikiFiles=len(wiki), nativeActionReadback=True, samplePage=7, repeatedRefreshChanges=0)


def memory(home, dest):
    cfg = dest/'运行环境/配置'
    assert st.read(cfg/'config.json')['projects']['farmers-memory']['path'] == str(dest/'笔记')
    with closing(sqlite3.connect(cfg/'memory.db')) as db:
        assert db.execute("select path from project where name='farmers-memory'").fetchone() == (str(dest/'笔记'),)
    script = """from pathlib import Path
import config_store as c, memory_writer as w, daily_runner as d, memory_mcp as m, server, sys
root=Path(sys.argv[1])
assert c.BASIC_MEMORY_ROOT==root and w.NOTES_DIR==root/'笔记'
assert d.LAST_RUN_PATH.is_relative_to(root) and m.CONFIG_DIR==root/'运行环境/配置'
assert server.HubRuntime(apply_launchd=False).config_path.is_relative_to(root)
p=w.NOTES_DIR/'工作日结/2099-11-29.md'
if sys.argv[2]=='write':
    w.append_worklog(w.NOTES_DIR,'2099-11-29','sample','test837','demo','probe837',lock_path=root/'sample.lock')
assert p.read_text().count('probe837')==1"""
    ledger = dest/'笔记/工作日结'
    existing = list(ledger.glob('????-??-??.md'))
    assert existing and not (ledger/'2099-11-29.md').exists()
    for action in ('write','check','write','check'):
        isolated(home,PY,'-B','-c',script,dest,action,cwd=FM)
    return dict(ledgerDays=len(existing), configurationAligned=True, repeatedWriteCopies=1)


def main():
    report = dict(independentBackup=False, liveSelectionChanged=False)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        report['singleDayFiles'] = single_day(root)
        for module in TOOLS:
            with tempfile.TemporaryDirectory(dir=root) as folder:
                report[module] = rehearse(module, Path(folder))
    report['completedAt'] = datetime.now(timezone.utc).isoformat()
    write_json(HERE/'本机恢复演练.json', report)
    print(report)


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Assertions required')
    main()
