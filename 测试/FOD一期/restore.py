"""Offline rehearsal using generated data only. Run with python3, without -O."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import wave

ROOT = Path(__file__).resolve().parents[2]
FM = ROOT.parents[1] / '05-日常工具/farmersmemory/运行环境'
PYTHON = FM/'venv/bin/python'
if __name__ == '__main__' and Path(sys.prefix).resolve() != PYTHON.parents[1].resolve():
    os.execv(str(PYTHON), [str(PYTHON), '-B', str(Path(__file__).resolve())])
KW = ROOT.parent / 'farmland/program/kwsearch.py'
sys.path[:0] = [str(ROOT/'scripts'), str(FM/'统一归档中心')]
from soundlog_memory.audio_archive import MODULES, publish
from soundlog_memory.store import write_json
from memory_writer import append_worklog

TOKEN = 'fodprobe8246'
DAY = '2026-11-27'


def checksum(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def manifest(root):
    return {str(p.relative_to(root)): checksum(p) for p in root.rglob('*') if p.is_file()}


def note(root, key):
    append_worklog(root/'notes', DAY, 'demo', key, key, key+' 试验记录',
                   lock_path=root/'sample.lock')


def seed(root):
    audio = root/'audio/20261127235950.wav'
    audio.parent.mkdir(parents=True)
    with wave.open(str(audio), 'wb') as wav:
        wav.setparams((1, 2, 8000, 0, 'NONE', 'NONE'))
        wav.writeframes(bytes(320000))
    info = dict(sourcePath=str(audio), sourceSHA256=checksum(audio),
                recordingStartLocal=DAY+'T23:59:50')
    segment = dict(startOffsetSeconds=8, endOffsetSeconds=12, text=TOKEN)
    run = root/'runs/one'
    write_json(run/'raw.json', dict(info, status='completed_with_text', segments=[segment]))
    write_json(run/'speaker-aligned-transcript.json',
               dict(info, segments=[dict(segment, speakerCandidates=['speaker-1'])]))
    write_json(run/'speaker-timeline.json', dict(info, segments=[]))
    write_json(run/'sound-events.json', dict(info, events=[]))
    write_json(run/'run-manifest.json', dict(inputPath=str(audio), sourceSHA256=checksum(audio),
               audioDurationSeconds=20, modules={m: {'state': 'completed'} for m in MODULES}))
    note(root, TOKEN)
    (root/'private').mkdir()
    (root/'private/personal.md').write_text(TOKEN+' private924')
    for folder, name, body in [('wiki', 'topic.md', '# '+TOKEN+' 参见样本第7页'),
                               ('raw_text', 'demo.extracted.txt', '[page 7]\n'+TOKEN)]:
        target = root/'knowledge'/folder/name
        target.parent.mkdir(parents=True)
        target.write_text(body)


def audio_check(root):
    def index():
        return publish(root/'runs', root/'audio', root/'days')
    rows = []
    result = index()
    assert list(result['days']) == [DAY, '2026-11-28']
    assert not index()['updatedDates']
    for date, day in result['days'].items():
        data = json.loads((root/'days'/day['path']).read_text())
        row, = data['utterances']
        assert (row['startOffsetSeconds'], row['endOffsetSeconds']) == (8, 12)
        sha, = data['sources']
        path = Path(data['sources'][sha]['audio'])
        assert path.parent == root/'audio' and checksum(path) == sha
        assert row['text'] == TOKEN
        rows.append(dict(date=date, text=row['text'], start=row['start'], end=row['end'],
                         offsets=[8,12], source=path.name, sha256=sha, evidence=row['id']))
    assert rows[0]['evidence'] == rows[1]['evidence']
    return rows


def check(root, home):
    home.mkdir()
    env = dict(PATH='/usr/bin:/bin:/usr/sbin:/sbin', HOME=str(home), LANG='en_US.UTF-8',
               BASIC_MEMORY_CONFIG_DIR=str(home/'config'), BASIC_MEMORY_NO_PROMOS='1',
               HF_HUB_OFFLINE='1', PYTHONDONTWRITEBYTECODE='1', DO_NOT_TRACK='1')
    def cli(*args):
        proc = subprocess.run(args, cwd=root, env=env, text=True, timeout=90, stdout=subprocess.PIPE)
        if proc.returncode:
            raise RuntimeError(proc.stdout[-800:])
        return proc.stdout
    rows = audio_check(root)
    program = root/'program/kwsearch.py'
    program.parent.mkdir(exist_ok=True)
    shutil.copyfile(KW, program)
    shutil.copyfile(KW.with_name('fod_storage.py'), program.with_name('fod_storage.py'))
    for scope, name in [('--wiki', 'topic'), ('--raw', 'demo')]:
        result = cli(sys.executable, program, TOKEN, scope)
        assert name in result and 'private924' not in result, result
        if scope == '--raw':
            assert 'page 7' in result, result
    extra = root/'knowledge/wiki'/(home.name+'.md')
    extra.write_text('# '+home.name+'xyz')
    assert extra.stem in cli(sys.executable, program, home.name+'xyz', '--wiki')
    # A positive control inside the same index prevents a vacuous negative test.
    private = root/'notes/私人/private924.md'
    private.parent.mkdir(exist_ok=True)
    private.write_text('# private924\n\n'+TOKEN+' private924')
    bm = FM/'venv/bin/bm'
    (home/'config').mkdir()
    config = home/'config/config.json'
    settings = {}
    settings.update(semantic_embedding_model='BAAI/bge-small-zh-v1.5',
                    semantic_embedding_dimensions=512,
                    semantic_embedding_cache_dir=str(home.parent/'models'))
    config.write_text(json.dumps(settings))
    cli(bm, 'project', 'add', 'probe', root/'notes', '--local')
    query_args = (bm, 'tool', 'search', TOKEN, '--mode', 'text', '--project', 'probe', '--json')
    all_hits = cli(*query_args)
    assert DAY in all_hits and 'private924' in all_hits, all_hits
    scoped = cli(*query_args, '--path', '工作日结')
    assert DAY in scoped and 'private924' not in scoped, scoped
    db = home/'config/memory.db'
    assert db.is_file()
    with sqlite3.connect(db.as_uri()+'?mode=ro', uri=True) as src, sqlite3.connect(home/'snapshot.db') as dst:
        src.backup(dst)
    src.close()
    dst.close()
    restored = sqlite3.connect((home/'snapshot.db').as_uri()+'?mode=ro', uri=True)
    assert restored.execute('pragma integrity_check').fetchone() == ('ok',)
    restored.close()
    # Replace only the temporary project's database, with all clients stopped.
    for item in db.parent.glob('memory.db*'):
        item.rename(home/item.name)
    shutil.copyfile(home/'snapshot.db', db)
    for mode in ('text', 'semantic'):
        query = TOKEN if mode == 'text' else (root/'notes/工作日结'/f'{DAY}.md').read_text().split('---', 2)[-1].strip()
        hit = cli(bm, 'tool', 'search', query, '--mode', mode, '--project', 'probe', '--path', '工作日结', '--json')
        assert DAY in hit and 'private924' not in hit, (mode, hit)
    if home.name == 'rollback':
        assert DAY in cli(bm, 'tool', 'search', 'delta736', '--mode', 'text', '--project', 'probe')
    print(home.name, 'audio x2, page 7, SQLite restore + scoped searches OK', flush=True)
    return dict(audio=rows, wiki='topic.md', raw='demo.extracted.txt#page 7',
                newWikiPage=extra.name, ledger=DAY+'.md', sqliteIntegrity='ok',
                sameIndex={'unfilteredPrivateHit': True, 'scopedPrivateHit': False,
                           'scopedWorkHit': True, 'restoredModes':['text','semantic']})


def new_recording(moved, tmp):
    """Test the actual inbox and archive commands with a local mock engine only."""
    from soundlog_memory.audio_sources import copy_recording
    from soundlog_memory.audio_access import open_verified
    from soundlog_memory.basic_memory_daily import read_sources
    project = tmp/'standalone'
    scripts = project/'scripts'
    scripts.mkdir(parents=True)
    for name in ('process-inbox.sh', 'fod_storage.py', 'soundlog_pipeline.py', 'soundlog_daily_record.py'):
        shutil.copy2(ROOT/'scripts'/name, scripts/name)
    shutil.copytree(ROOT/'scripts/soundlog_memory', scripts/'soundlog_memory',
                    ignore=shutil.ignore_patterns('__pycache__'))
    binary = Path('.build/release/SoundlogCLI')
    (project/binary.parent).mkdir(parents=True)
    shutil.copy2(ROOT/binary, project/binary)
    for src, target in [('audio','录音/已归档'), ('runs','产出/运行历史'), ('days','产出/每日录音归档')]:
        shutil.copytree(moved/src, project/target)
    (project/'记忆库').mkdir()
    notes = tmp/'cli-notes'
    notes.mkdir()
    env = dict(PATH=str(PYTHON.parent)+':/usr/bin:/bin', HOME=str(tmp/'cli-home'),
               SOUNDLOG_BASIC_MEMORY_NOTES=str(notes), PYTHONDONTWRITEBYTECODE='1',
               LANG='en_US.UTF-8', HF_HUB_OFFLINE='1')
    def run(*args):
        return subprocess.check_output(args, cwd=project, env=env, text=True,
                                       timeout=60, stderr=subprocess.STDOUT)
    storage = (sys.executable, 'scripts/fod_storage.py')
    new = tmp/'data'
    run(*storage, 'backup', tmp/'batch')
    run(*storage, 'restore', tmp/'batch', new)
    run(*storage, 'select', new)
    before = manifest(project/'录音')
    stamp = '20261129103000'
    src = tmp/(stamp+'.wav')
    with wave.open(str(src),'wb') as out:
        out.setparams((1, 2, 16000, 0, 'NONE', 'NONE'))
        out.writeframes(bytes(16000*2*12))
    os.utime(src, (1000000000,1000000000))
    seen = {}
    item = dict(source=str(src), stamp=stamp)
    assert copy_recording(new,item,seen)['decision']=='copied'
    run('/bin/bash','scripts/process-inbox.sh','--mock')
    assert manifest(project/'录音') == before
    assert copy_recording(new,item,seen)['decision']=='duplicate'
    assert not (new/'录音/待处理'/src.name).exists()
    assert checksum(new/'录音/已归档'/src.name) == checksum(src)
    _, package = read_sources(notes,'2026-11-29')
    row = package['utterances'][0]
    result = json.loads(run(sys.executable,'scripts/soundlog_daily_record.py',
                            '--date','2026-11-29','--evidence',row['id']))
    assert Path(result['audio']) == new/'录音/已归档'/src.name
    assert 'Mock' in result['text'] and result['sourceSHA256'] == checksum(src)
    stream, _, _ = open_verified(new,row['id'])
    with stream:
        assert stream.read() == src.read_bytes()
    for day in (DAY,'2026-11-28'):
        old = read_sources(notes,day)[1]['utterances'][0]
        assert old['text'] == TOKEN and (old['startOffsetSeconds'],old['endOffsetSeconds']) == (8,12)
    return dict(file=src.name, sha256=checksum(src), text=result['text'], evidence=row['id'],
                date='2026-11-29', oldDaysRetained=True, duplicateRejected=True,
                verifiedReadback=True, originalArchiveUnchanged=True)


def main(tmp):
    root, backup, moved = [tmp/x for x in ('original', 'backup', 'restored')]
    model = Path.home()/'.cache/huggingface/hub/models--Qdrant--bge-small-zh-v1.5'
    shutil.copytree(model, tmp/'models'/model.name)
    seed(root)
    before = check(root, tmp/'before')
    expected = manifest(root)
    shutil.copytree(root, backup)
    root.rename(tmp/'offline')
    shutil.copytree(backup, moved)
    assert expected == manifest(backup) == manifest(moved)
    latest = json.loads((moved/'days/latest.json').read_text())
    old = json.loads((moved/'days'/latest['days'][DAY]['path']).read_text())
    assert not Path(next(iter(old['sources'].values()))['audio']).exists()
    print(len(expected), 'files verified; old audio path unavailable until index rebuilt')
    after = check(moved, tmp/'after')
    added = new_recording(moved, tmp)
    write_json(moved/'change.json', {'key': 'delta736'})
    note(moved, 'delta736')
    shutil.copytree(backup, root)
    assert manifest(root) == expected
    # Replay a single journaled operation after the switch.
    op = json.loads((moved/'change.json').read_text())
    note(root, op['key'])
    assert (root/'notes/工作日结'/f'{DAY}.md').read_bytes() == (moved/'notes/工作日结'/f'{DAY}.md').read_bytes()
    rollback = check(root, tmp/'rollback')
    assert before['audio'] == after['audio'] == rollback['audio']
    print('rollback with replayed entry OK')
    return dict(syntheticOnly=True, checkedFiles=len(expected), before=before, after=after,
                rollback=rollback, replayedEntry='delta736', newRecording=added,
                notTested=['GUI', 'real transcription', 'mixed-note permissions'])


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Assertions required')
    with tempfile.TemporaryDirectory() as folder:
        receipt = main(Path(folder).resolve())
    receipt['completedAt'] = datetime.now(timezone.utc).isoformat()
    receipt['scriptSHA256'] = checksum(Path(__file__))
    write_json(Path(__file__).with_name('最近成功演练.json'), receipt)
