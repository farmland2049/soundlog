"""A rollback drill for synthetic files only. Never merge live data or databases."""
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sqlite3
from contextlib import closing
import sys
import tempfile

from rehearse import HERE, ROOT, isolated, st, write_json
from soundlog_memory.fod_projects import programs

PROJECTS = programs(ROOT)
TOOLS = {st.SOUND: ROOT / 'scripts/fod_storage.py',
         st.FARM: PROJECTS['farmland'] / 'program/fod_storage.py',
         st.MEMORY: PROJECTS['farmersmemory'] / '运行环境/统一归档中心/fod_storage.py'}


def database_file(name):
    base = name.rsplit('-', 1)[0] if name.endswith(('-wal', '-shm', '-journal')) else name
    return Path(base).suffix.lower() in ('.db', '.sqlite', '.sqlite3')


def database_drill(work):
    # A database may hold manual edits with no equivalent in the source files.
    # Preserve both sides separately. This exercise never merges or selects either one.
    for filename in ('memory.db', 'catalog.sqlite'):
        root = work/filename
        for side in ('old', 'new'):
            folder = root/side
            folder.mkdir(parents=True)
            source = folder/filename
            saved = root/(side+'-snapshot.db')
            with closing(sqlite3.connect(source)) as db:
                db.execute('pragma journal_mode=wal')
                db.execute('create table manual(note text)')
                db.execute('insert into manual values (?)', (side,))
                db.commit()
                st.snapshot(source,saved)
            with closing(sqlite3.connect(saved)) as check:
                assert check.execute('select note from manual').fetchall() == [(side,)]
        assert replay(root/'old',root/'new',{},root/'ordinary') == ([],[],[])
        assert not (root/'ordinary').exists()
    return dict(databases=2, separateSnapshotsVerified=4, automaticMerge=False)


def replay(original, restored, baseline, archive):
    # Save differences first. The caller only supplies isolated fixture directories.
    pending, conflicts, missing = [], [], []
    current = st.inventory(restored)
    for name, value in baseline.items():
        if not database_file(name) and value is not None and name not in current:
            missing.append(name)
    for name, value in current.items():
        if database_file(name) or name == st.MARK or value is None or value == baseline.get(name):
            continue
        copy = archive/'new'/name
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(restored/name,copy)
        assert st.sha(copy) == value
        old = original/name
        if old.is_file():
            if st.sha(old) != value:
                conflicts.append(name)
                keep = archive/'old'/name
                keep.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(old,keep)
                assert st.sha(keep) == st.sha(old)
        elif name not in baseline:
            pending.append(name)
        else:
            conflicts.append(name)
    for name in pending:
        target = original/name
        target.parent.mkdir(parents=True,exist_ok=True)
        with target.open('xb') as out, (archive/'new'/name).open('rb') as src:
            shutil.copyfileobj(src,out)
        assert st.sha(target) == current[name]
    return pending, conflicts, missing


def check(module, work):
    home = work/'home'
    home.mkdir()
    old = work/'programs'/module
    locations = {st.SOUND:'scripts', st.FARM:'program', st.MEMORY:'运行环境/统一归档中心'}
    tool = old/locations[module]/'fod_storage.py'
    tool.parent.mkdir(parents=True)
    shutil.copyfile(TOOLS[module],tool)
    if module == st.FARM:
        old = old/'knowledge'
    for folder in st.REQUIRED[module]:
        (old/folder).mkdir(parents=True)
    if module == st.FARM:
        st.write(old/'config/registry.json',dict(sources=[]))
    if module == st.MEMORY:
        st.write(old/'运行环境/配置/config.json',dict(projects={'farmers-memory':dict(path=str(old/'笔记'))}))
    def cli(*args):
        return isolated(home,sys.executable,'-B',tool,*args)
    scope = {st.SOUND:'产出/自动交付',st.FARM:'wiki',st.MEMORY:'笔记/工作日结'}[module]
    (old/scope).mkdir(parents=True,exist_ok=True)
    for name in ('same.md','missing.md','edits.md'):
        (old/scope/name).write_text('baseline')
    backup, restored = work/'backup',work/'restored'
    cli('backup',backup)
    cli('restore',backup,restored)
    cli('select',restored)
    assert cli('show') == str(restored)
    baseline = st.inventory(restored)
    (restored/scope/'new.md').write_text('added')
    (restored/scope/'edits.md').write_text('new edit')
    (old/scope/'edits.md').write_text('old edit')
    (restored/scope/'missing.md').unlink()
    archive = work/'changes'
    added, conflicts, absent = replay(old,restored,baseline,archive)
    assert added == [scope+'/new.md'] and conflicts == [scope+'/edits.md'] and absent == [scope+'/missing.md']
    assert not replay(old,restored,baseline,work/'retry')[0]
    assert (archive/'old'/scope/'edits.md').read_text() == 'old edit'
    assert (archive/'new'/scope/'edits.md').read_text() == 'new edit'
    cli('default')
    current = Path(cli('show'))
    assert current == old
    for name, expected in [('same','baseline'),('missing','baseline'),('edits','old edit'),('new','added')]:
        assert (current/scope/(name+'.md')).read_text() == expected
    return dict(newRecovered=1, bothVersionsKept=1, deletedFilesNotPropagated=1, duplicateCopies=0)


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Assertions required')
    report = dict(syntheticOnly=True)
    for key in TOOLS:
        with tempfile.TemporaryDirectory() as tmp:
            report[key] = check(key,Path(tmp).resolve())
    with tempfile.TemporaryDirectory() as tmp:
        report['sqlite'] = database_drill(Path(tmp).resolve())
    report['completedAt'] = datetime.now(timezone.utc).isoformat()
    write_json(HERE/'回退演练.json',report)
    print(report)
