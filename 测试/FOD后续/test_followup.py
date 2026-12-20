import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'scripts'))
import fod_overview as overview
import fod_search as search
import fod_storage as st
import soundlog_daily_runner as runner
from soundlog_daily_record import prepare, source
from soundlog_memory.basic_memory_daily import sync_sources
from soundlog_memory.evidence import digest
from soundlog_memory.pipeline import Pipeline
from soundlog_memory.store import write_json

DAY = '2026-11-27'
WORD = '模拟制动'
PRIVATE = 'private924'
UNKNOWN = 'unclassified731'


def entry(key, text):
    return f'<!-- entry:demo:{key}:start -->\n- 做了什么：{text}\n<!-- entry:demo:{key}:end -->\n'


def seed(base):
    sound = base/'06-开发项目/soundlog'
    memory = base/'05-日常工具/farmersmemory'
    farm = sound.parent/'farmland/knowledge'
    for module, root in zip(overview.MODULES, (sound, memory, farm)):
        for folder in st.REQUIRED[module]:
            (root/folder).mkdir(parents=True)
    write_json(memory/'运行环境/配置/config.json', {'projects': {'farmers-memory': {'path': str(memory/'笔记')}}})
    write_json(farm/'config/registry.json', {'sources': [
        {'id': 'S1', 'tag': '工作', 'enabled': True, 'raw_text_subfolder': 'S1'},
        {'id': 'S3', 'tag': '', 'enabled': True, 'raw_text_subfolder': 'S3'},
        {'id': 'S2', 'tag': '个人', 'enabled': True, 'raw_text_subfolder': 'S2'}]})
    for folder in ('S1', 'S2', 'S3'):
        file = farm/'raw_text'/folder/'manual.extracted.txt'
        file.parent.mkdir()
        file.write_text('[page 7]\n'+WORD+' 资料\n'+WORD+PRIVATE+'\n'+WORD+UNKNOWN)
    ledger = memory/'笔记/工作日结'/(DAY+'.md')
    ledger.parent.mkdir()
    ledger.write_text(entry('a', WORD+' 讨论')+entry('b', WORD+PRIVATE)+entry('c0', WORD+UNKNOWN))
    (memory/'笔记/个人').mkdir()
    (memory/'笔记/个人/note.md').write_text(WORD+PRIVATE+'\n'+WORD+UNKNOWN)
    log = base/'Library/CloudStorage/坚果云-demo/工作管理/工作日志/202611.md'
    log.parent.mkdir(parents=True)
    log.write_text('## '+DAY+'\n'+WORD)
    p = Pipeline(sound)
    raw = sound/'录音/已归档/20261127120000.wav'
    raw.parent.mkdir()
    raw.write_bytes(b'synthetic')
    audio = hashlib.sha256(raw.read_bytes()).hexdigest()
    rows = []
    for i, text in enumerate((WORD+' 原话', WORD+PRIVATE, WORD+UNKNOWN)):
        row = dict(sourceSHA256=audio, sourceFile=raw.name, startOffsetSeconds=i, endOffsetSeconds=i+1,
                   start=DAY+f'T12:00:0{i}', end=DAY+f'T12:00:0{i+1}', text=text)
        row['id'] = 'ev-'+digest(row)[:24]
        rows.append(row)
    package = dict(schemaVersion=1, date=DAY, utterances=rows, acoustics=[], sources={
        audio: dict(sourceSHA256=audio, audio=str(raw), start=rows[0]['start'], end=rows[-1]['end'])})
    doc = p.audio_archive/DAY/(digest(package)+'.json')
    write_json(doc, package)
    days = {DAY: {'path': str(doc.relative_to(p.audio_archive)), 'sha256': hashlib.sha256(doc.read_bytes()).hexdigest()}}
    write_json(p.audio_archive/'latest.json', {'days': days})
    selections = [dict(day=DAY, evidence=rows[0]['id']), dict(day=DAY, entry='demo:a', line=2),
                  dict(source='S1', file='manual.extracted.txt', line=2)]
    return p, memory, farm, ledger, log, selections


def approve(p, selections):
    rows = []
    for module, spec in zip(overview.MODULES, selections):
        key, _, _ = search.Reader(overview.location(p, module)).resolve(module, spec)
        rows.append({'module': module, 'selection': spec, 'fingerprint': key})
    st.write(search.scope_file(), {'version': 1, 'approved': rows+[rows[0]]})


class Cases(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        env = patch.dict(os.environ, {'HOME': str(self.base), 'SOUNDLOG_BASIC_MEMORY_NOTES': ''})
        env.start()
        self.addCleanup(env.stop)
        self.p, self.memory, self.farm, self.ledger, self.log, self.selection = seed(self.base)

    def compare(self):
        with patch.object(runner, '_agent_config', return_value=None):
            return runner.check_work_log(self.p, DAY)

    def test_daily(self):
        p = self.p
        snapshot = prepare(p.notes, self.log.parent, DAY)
        key = digest(snapshot)
        write_json(p.home/'same-day-sources'/(key+'.json'), snapshot)
        p.save({'basicMemoryDayHashes': {DAY: key}})
        receipt = p.home/'daily-runs'/(DAY+'.json')
        write_json(receipt, {'date': DAY, 'workLogState': 'unreadable', 'state': 'reused'})
        self.ledger.write_text(self.ledger.read_text().replace('讨论', '修改')+entry('c', '新条目'))
        self.log.write_text('## '+DAY+'\n更新')
        view = self.compare()
        self.assertNotIn(PRIVATE, json.dumps(view))
        self.assertEqual(view['archive'], 'unsynced')
        log = view['sources']['workLog']
        self.assertEqual((log['precheck'], log['analysis'], log['now'], log['changed']),
                         ('unreadable','available','available',True))
        ledger = view['sources']['workLedger']
        self.assertEqual((ledger['added'],ledger['edited']), (1,1))
        sync_sources(p.notes, p.audio_archive, st.read(p.audio_archive/'latest.json')['days'])
        self.assertEqual(self.compare()['archive'], 'synced')
        self.assertTrue(self.compare()['sources']['audio']['changed'])
        self.log.write_bytes(b'\xff')
        self.assertEqual(self.compare()['sources']['workLog']['error']['reason'], 'encoding')
        self.log.write_text('## 2026-11-26\n')
        self.assertEqual(self.compare()['state'], 'no_entries')
        self.log.unlink()
        self.assertEqual(self.compare()['state'], 'missing')
        write_json(p.home/'same-day-sources'/(key+'.json'), {})
        self.assertEqual(self.compare()['sources']['audio']['analysis'], 'invalid')
        self.assertEqual(st.read(receipt)['state'], 'reused')

    def test_new_receipt_and_errors(self):
        self.ledger.unlink()
        self.log.write_bytes(b'\xff')
        result = runner.deliver(self.p,DAY,self.log.parent,trigger='scheduled')
        self.assertEqual(result['state'], 'no_sources')
        self.assertEqual(result['precheck']['workLog']['reason'], 'encoding')
        self.assertEqual(result['workLogState'], 'unreadable')
        self.assertTrue(self.compare()['precheckedAt'])
        info = {}
        with patch.object(Path, 'read_text', side_effect=PermissionError(13, 'denied')):
            self.assertEqual(source(self.log, diagnostic=info)['state'], 'unreadable')
        self.assertEqual(info, {'reason':'permission','errno':13})

    def test_storage(self):
        view = overview.storage(self.p, True)
        self.assertTrue(all(r['files'] for r in view['modules']))
        self.assertEqual(view['backup'], 'unverified')
        (self.farm/'raw_text/link').symlink_to(self.log)
        self.assertEqual(overview.storage(self.p, True)['modules'][2]['state'], 'incomplete')
        st.write(st.settings(st.FARM),dict(version=1,path=str(self.base/'missing'),id='wrong'))
        self.assertEqual(overview.storage(self.p)['modules'][2]['state'], 'unavailable')
        self.assertFalse((self.base/'missing').exists())
        st.write(st.settings(st.FARM),dict(version=1,path=str(self.farm),id='wrong'))
        st.write(self.farm/st.MARK,dict(version=1,module=st.FARM,id='else'))
        self.assertEqual(overview.storage(self.p)['modules'][2]['state'], 'unavailable')

    def test_tasks(self):
        def states():
            result = overview.tasks(self.p)
            self.assertNotIn(PRIVATE, json.dumps(result))
            return [row['state'] for row in result['tasks']]
        self.assertEqual(states(), ['none']*4)
        write_json(self.p.home/'audio-state.json', dict(state='processing_audio', error=PRIVATE))
        write_json(self.p.home/'daily-runs'/(DAY+'.json'), dict(date=DAY, state='reused'))
        last = self.memory/'运行环境/统一归档中心/last-run.json'
        write_json(last, dict(target_date=DAY,status='ok',cli_output=PRIVATE))
        write_json(self.base/'.farmland/jobs/job.json', dict(state='处理中', message=PRIVATE))
        self.assertEqual(states(), ['interrupted','reused','unverified','unconfirmed'])
        write_json(last, dict(target_date=DAY,status='ok',failed_sources=[PRIVATE]))
        self.assertEqual(states()[2], 'partial')
        last.write_text('{')
        self.assertEqual(states()[2], 'invalid')

    def matches(self, query=WORD):
        groups = search.search(self.p, {'query': query})['groups']
        self.assertNotIn(PRIVATE, json.dumps(groups))
        return groups

    def test_work_filter(self):
        self.assertGreaterEqual(sum(WORD+PRIVATE in f.read_text() for f in self.base.rglob('*.md')), 2)
        self.assertEqual([r['state'] for r in self.matches()], ['unapproved']*3)
        approve(self.p, self.selection)
        groups = self.matches()
        self.assertEqual([len(x['hits']) for x in groups], [1,1,1])
        self.assertEqual(groups[2]['hits'][0]['ref']['page'], 7)
        self.assertEqual([r['hits'] for r in self.matches(PRIVATE)], [[],[],[]])
        self.ledger.write_text(entry('a', WORD+PRIVATE))
        self.assertEqual(self.matches()[1]['state'], 'partial')
        self.memory.rename(self.base/'disconnected')
        self.assertEqual([r['state'] for r in self.matches()], ['ready','offline','ready'])
        with self.assertRaises(ValueError):
            search.search(self.p, {'query':WORD,'path':'../'})

    def test_scope_rejected(self):
        spec = self.selection[-1]
        reader = search.Reader(self.farm)
        (self.farm/'raw_text/S1/link.extracted.txt').symlink_to(self.log)
        for changes in (dict(source='S3'),dict(source='S2'),dict(file='../S2/manual.extracted.txt'),dict(file='link.extracted.txt')):
            with self.assertRaises(ValueError):
                reader.paper({**spec, **changes})
        approve(self.p, self.selection)
        registry = self.farm/'config/registry.json'
        data = st.read(registry)
        data['sources'][0]['enabled'] = False
        write_json(registry,data)
        self.assertEqual(self.matches()[2]['state'], 'partial')
        self.ledger.write_text(self.ledger.read_text().replace('demo:a:end','demo:b:end'))
        with self.assertRaises(ValueError):
            search.Reader(self.memory).ledger(self.selection[1])


if __name__ == '__main__':
    unittest.main()
