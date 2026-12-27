"""Exercise the production path selectors with synthetic libraries and a temporary HOME."""
import json
import os
from pathlib import Path
import runpy
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT / '测试/FOD后续')]
from test_followup import seed, approve, WORD, DAY
import fod_daily_flow as flow
import fod_daily_queue as queue
import fod_overview as overview
from soundlog_memory.store import write_json
import fod_search
import fod_storage as st
from soundlog_memory import audio_access, garmin_health
from soundlog_memory.pipeline import Pipeline
from soundlog_memory.fod_projects import programs

# Resolve the real source before setUp isolates the sample data paths.
GARMIN_SOURCE = programs(ROOT)['farmersmemory'] / '个人健康管理/佳明同步/store.py'


class UnifiedTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        env = patch.dict(os.environ, HOME=str(self.base), SOUNDLOG_BASIC_MEMORY_NOTES='',
                         SOUNDLOG_GARMIN_DB='', FOD_PROJECTS='', HF_HUB_OFFLINE='1')
        env.start()
        self.addCleanup(env.stop)
        self.p, self.memory, self.farm, _, self.log, self.spec = seed(self.base)

    def test_relocated_programs(self):
        library = self.memory.rename(self.base / '归档工具')
        farm = self.farm.parent.rename(self.base / '资料工具')
        config = self.base / 'projects.json'
        st.write(config, dict(soundlog=str(self.p.code), farmersmemory=library.name, farmland=farm.name))
        with patch.dict(os.environ, FOD_PROJECTS=str(config)):
            moved = Pipeline(self.p.code)
            self.assertEqual(moved.notes, library / '笔记')
            self.assertEqual(overview.location(moved, st.FARM), farm / 'knowledge')
            library.rename(self.base / '失联')
            self.memory.mkdir()
            (self.memory / '笔记').mkdir()
            self.assertIsNone(Pipeline(self.p.code).notes)

    def test_move_reopen_query_and_disconnect(self):
        db = garmin_health.database(self.p.notes)
        db.parent.mkdir(parents=True)
        with sqlite3.connect(db) as conn:
            conn.execute('CREATE TABLE daily(date TEXT, ' + ','.join(garmin_health.METRICS) + ')')
            conn.execute('CREATE TABLE activities(date TEXT,duration_s INTEGER)')
            conn.execute("INSERT INTO daily(date,sleep_s) VALUES('2026-11-28', 27000)")
        conn.close()
        roots = {}
        for module, source in zip(overview.MODULES, (self.p.root, self.memory, self.farm)):
            backup = st.transfer(module, source, self.base / (module + '-backup'))
            root = st.transfer(module, backup, self.base / (module + '-new'), restore=True)
            st.write(st.settings(module), dict(version=1, path=str(root), id=st.read(root / st.MARK)['id']))
            roots[module] = root
        approve(Pipeline(ROOT), self.spec)
        p = Pipeline(ROOT)
        groups = fod_search.search(p, {'query': WORD})['groups']
        self.assertEqual([len(group['hits']) for group in groups], [1, 1, 1])
        self.assertEqual(groups[2]['hits'][0]['ref']['page'], 7)
        stream, _, _ = audio_access.open_verified(p.root, self.spec[0]['evidence'])
        with stream:
            self.assertEqual(stream.read(), b'synthetic')
        metrics = garmin_health.read(p.notes, DAY)['days'][DAY]['metrics']
        self.assertEqual(metrics[0]['value'], 450)
        adapter = runpy.run_path(str(ROOT / 'scripts/hermes/fod-local-lookup/__init__.py'))
        result = json.loads(adapter['handle']({'operation': 'memory_search', 'query': WORD, 'scope': 'ledger'}))
        self.assertIn(WORD, result['result'])
        script = ROOT / 'scripts/fod_local_lookup.py'
        output = subprocess.check_output([sys.executable, '-B', script, 'memory', '--query', WORD,
                                          '--scope', 'ledger'], text=True)
        self.assertEqual(output.strip(), result['result'])
        for module, root in roots.items():
            offline = root.rename(root.with_name(module + '-offline'))
            with self.assertRaises((OSError, ValueError)):
                st.selected(module, root)
            groups = fod_search.search(p, {'query': WORD})['groups']
            for group in groups:
                if group['module'] == module:
                    self.assertEqual(group['state'], 'offline')
                else:
                    self.assertEqual(len(group['hits']), 1)
            if module == st.MEMORY:
                with self.assertRaises((OSError, ValueError)):
                    p.check_location()
                with p.lock(require_memory=False):
                    p.save({'state': 'idle'})
                self.assertTrue((p.home / 'state.json').exists())
            self.assertFalse(root.exists())
            offline.rename(root)
        self.assertEqual(Pipeline(ROOT).notes, p.notes)

    def test_garmin_writer_follows_registered_memory(self):
        script = GARMIN_SOURCE
        database = garmin_health.database(self.p.notes)
        database.parent.mkdir(parents=True)
        (database.parent / 'sample.txt').write_text('fixture')
        backup = st.transfer(st.MEMORY, self.memory, self.base / 'backup')
        moved = st.transfer(st.MEMORY, backup, self.base / 'new', restore=True)
        pointer = st.settings(st.MEMORY)
        st.write(pointer, dict(version=1, path=str(moved), id=st.read(moved / st.MARK)['id']))
        target = garmin_health.database(moved / '笔记')
        code = """import store, sys
from pathlib import Path
if store.DB_PATH != Path(sys.argv[1]):
    raise RuntimeError('Unexpected database location')
with store.connect() as conn:
    conn.execute("INSERT INTO daily(date, sleep_s) VALUES('2026-11-28', 27000)")
"""
        command = [sys.executable, '-B', '-c', code, target]
        subprocess.run(command, check=True, cwd=script.parent, timeout=10)
        self.assertFalse(database.exists())
        self.assertEqual(garmin_health.read(moved / '笔记', DAY)['days'][DAY]['metrics'][0]['value'], 450)
        moved.rename(self.base / 'offline')
        result = subprocess.run(command, cwd=script.parent, timeout=10, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(moved.exists())

    def test_audio_when_memory_disconnects(self):
        fixture = runpy.run_path(str(ROOT / '测试/FOD一期/restore.py'))
        sample = self.base / 'sample'
        fixture['seed'](sample)
        pipeline = Pipeline(self.base / 'audio-worker', self.p.notes)
        pipeline.products.parent.mkdir(parents=True)
        (sample / 'runs').rename(pipeline.root / '产出/运行历史')
        (pipeline.root / '录音').mkdir()
        (sample / 'audio').rename(pipeline.root / '录音/已归档')
        self.memory.rename(self.base / 'offline')
        result = pipeline.start()
        self.assertEqual(len(result['updatedDates']), 2)
        self.assertTrue(result['memoryUnavailable'])
        self.assertEqual(overview.tasks(pipeline)['tasks'][0]['state'], 'partial')
        self.assertFalse(self.memory.exists())

    def test_concurrent_publication(self):
        for first, second in [('manual', 'scheduled'), ('scheduled', 'manual')]:
            started, release = threading.Event(), threading.Event()
            def execute(*args, **kwargs):
                started.set()
                self.assertTrue(release.wait(8))
                return {'state': 'published'}
            with patch.object(flow, '_run_locked', side_effect=execute) as run, ThreadPoolExecutor(1) as pool:
                pending = pool.submit(flow.run_flow, self.p, DAY, self.log.parent, trigger=first)
                try:
                    self.assertTrue(started.wait(5))
                    self.assertEqual(flow.run_flow(self.p, DAY, self.log.parent, trigger=second)['state'], 'duplicate')
                    self.assertEqual(queue.enqueue(self.p, [DAY], start_worker=False)['skipped'], [DAY])
                finally:
                    release.set()
                self.assertEqual(pending.result()['state'], 'published')
                self.assertEqual(run.call_count, 1)
        queue.enqueue(self.p, [DAY], start_worker=False)
        self.assertEqual(flow.run_flow(self.p, DAY, self.log.parent, trigger='scheduled')['state'], 'duplicate')
        with patch.object(flow, '_run_locked', return_value={'state':'published'}) as run:
            queue.run_worker(self.p, work_log=self.log.parent)
            self.assertEqual(run.call_count, 1)

    def test_desktop_agent_and_manual_publish(self):
        day = '2026-11-28'
        def call(action, *args):
            return subprocess.run([sys.executable, '-B', ROOT / 'scripts/fod_app_publish.py',
                                   action, '--root', self.p.code, '--notes', self.p.notes,
                                   '--date', day, *args], text=True, capture_output=True, timeout=18)

        def manual_first(*args, **kwargs):
            other = call('begin')
            self.assertNotEqual(other.returncode, 0)
            self.assertIn('同日任务', other.stderr)
            return {'state': 'published'}

        with patch.object(flow, '_run_locked', side_effect=manual_first):
            flow.run_flow(self.p, day, self.log.parent, trigger='manual')
        begun = call('begin')
        self.assertEqual(begun.returncode, 0, begun.stderr)
        ticket = json.loads(begun.stdout)['ticket']
        try:
            self.assertEqual(overview.workbuddy_task(self.p)['state'], 'running')
            import soundlog_daily_runner
            progress = soundlog_daily_runner.live_progress(self.p)
            self.assertEqual(progress['engine'], 'WorkBuddy App')
            self.assertIsNone(progress['trigger'])
            self.assertNotIn(ticket, json.dumps(progress))
            with self.assertRaises(RuntimeError):
                queue.stop_current(self.p)
            self.assertEqual(flow.run_flow(self.p, day, self.log.parent)['state'], 'duplicate')
            self.assertEqual(queue.enqueue(self.p, [day], start_worker=False)['skipped'], [day])
            self.assertNotEqual(call('finish', '--ticket', '0'*32, '--outcome', 'empty').returncode, 0)
            self.assertNotEqual(call('finish', '--ticket', ticket, '--outcome', 'published').returncode, 0)
            self.assertTrue(overview.busy(self.p.home / 'daily-delivery.lock'))
            from soundlog_daily_record import prepare
            sources = prepare(self.p.notes, self.log.parent, day)
            flow.publish_quiet_day(self.p, day, sources)
            done = call('finish', '--ticket', ticket, '--outcome', 'published')
            self.assertEqual(done.returncode, 0, done.stderr)
        finally:
            if overview.busy(self.p.home / 'daily-delivery.lock'):
                call('finish', '--ticket', ticket, '--outcome', 'failed')
        self.assertEqual(overview.workbuddy_task(self.p)['state'], 'success')
        per_day = json.loads((self.p.home/'workbuddy-runs'/f'{day}.json').read_text())
        self.assertEqual((per_day['date'], per_day['state']), (day, 'published'))
        self.assertIn('startedAt', per_day)
        self.assertNotIn('trigger', per_day)
        self.assertNotIn(ticket, json.dumps(per_day))
        self.assertFalse(overview.busy(self.p.home / 'daily-delivery.lock'))

    def test_daily_workbuddy_history_survives_newer_receipt(self):
        import fod_app_publish
        home = self.p.home
        base = dict(date=DAY, pid=999, trigger='scheduled', engine='workbuddy-app',
                    startedAt='2026-11-28T10:00:00+08:00')
        fod_app_publish.write_receipt(home,base,'published')
        fod_app_publish.write_receipt(home,dict(base,date='2026-11-28'),'failed')
        write_json(home/'daily-runs'/f'{DAY}.json',dict(date=DAY,state='published',trigger='manual'))
        self.assertEqual(overview.workbuddy_task(self.p)['state'],'failed')
        self.assertEqual(overview.workbuddy_task(self.p,DAY)['state'],'success')
        rows = [row for row in overview.delivery_history(self.p) if row['date']==DAY]
        self.assertEqual({row['kind'] for row in rows},{'workbuddy','daily'})
        work = next(row for row in rows if row['kind']=='workbuddy')
        self.assertNotIn('pid',work)
        self.assertNotIn('trigger',work)
        self.assertEqual(work['startedAt'],base['startedAt'])
        write_json(home/'workbuddy-runs'/f'{DAY}.json',dict(base,date='2026-11-25',state='published'))
        self.assertEqual(overview.workbuddy_task(self.p,DAY)['state'],'invalid')
        self.assertEqual([row['kind'] for row in overview.delivery_history(self.p) if row['date']==DAY],['daily'])

    def test_workbuddy_preflight_requires_same_sources_for_reuse(self):
        import fod_app_publish
        changes = {key:{'now':'available','changed':False} for key in ('audio','workLedger','workLog')}
        check = lambda pipeline, day: {'sources':changes,'archive':'synced','analysisMode':'published'}
        with patch.object(fod_app_publish, 'verified', return_value=True):
            self.assertEqual(fod_app_publish.preflight(self.p, DAY, check_sources=check)['state'], 'reusable')
            changes['workLog'] = {'now':'unreadable','error':{'reason':'permission','errno':1}}
            result = fod_app_publish.preflight(self.p, DAY, check_sources=check)
            self.assertEqual(result['state'], 'recheck')
            self.assertEqual(result['sources']['workLog']['error']['errno'], 1)
        with patch.object(fod_app_publish, 'verified', return_value=False):
            self.assertEqual(fod_app_publish.preflight(self.p, DAY, check_sources=check)['state'], 'pending')
        with patch.object(fod_app_publish, 'busy', return_value=True):
            self.assertEqual(fod_app_publish.preflight(self.p, DAY, check_sources=check)['state'], 'busy')

    def test_garmin_task(self):
        path = garmin_health.database(self.p.notes).with_name('schedule.log')
        path.parent.mkdir(parents=True)
        path.write_text('2026-12-25 08:45:02,000 2026-12-24 当晚睡眠同步部分成功或数据未就绪，退出码 2\n'
                        '2026-12-25 08:45:40,000 2026-12-24 日数据同步成功，退出码 0\n')
        self.assertEqual(overview.tasks(self.p)['garmin']['state'], 'partial')
        path.write_text('2026-12-25 08:45:40,000 2026-12-24 日数据同步成功，退出码 0\n')
        self.assertEqual(overview.tasks(self.p)['garmin']['state'], 'success')


if __name__ == '__main__':
    unittest.main()
