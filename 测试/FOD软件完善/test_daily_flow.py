"""Isolated end-to-end tests for Mode A unified daily flow."""
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'scripts'), str(ROOT / '测试/FOD后续')]
from test_followup import seed, entry, DAY
import fod_daily_flow as flow
import fod_overview as overview
import soundlog_daily_runner as daily
from soundlog_memory import basic_memory_daily, product_view
from soundlog_memory.store import write_json


class DailyFlowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        env = patch.dict(os.environ, {'HOME': str(self.base), 'SOUNDLOG_BASIC_MEMORY_NOTES': ''})
        env.start()
        self.addCleanup(env.stop)
        self.p, self.memory, self.farm, self.ledger, self.log, _ = seed(self.base)
        self.empty_day = '2026-11-28'
        self.empty_ledger = self.p.notes / '工作日结' / f'{self.empty_day}.md'

    def test_scenario_a_quiet_day_full_flow_and_reuse(self):
        features_home = self.p.root / '记忆库/运行/产品功能'
        existing_derived = {
            'schemaVersion': 1,
            'reviewer': 'prior-agent',
            'sourceResultId': 'product-old',
            'topics': [],
            'topicRelations': [],
            'cleanDocuments': [],
            'marks': [],
            'intents': [],
            'writingPlans': [],
        }
        write_json(features_home / 'derived-spec.json', existing_derived)
        write_json(features_home / 'task-links.json', {'links': [], 'timeAnchors': {}})
        self.p.save({'schemaVersion': 1, 'state': 'idle', 'dayHashes': {}, 'lastProducts': 'derived-keep', 'lastTaskVersion': 'tv-keep'})

        with patch('soundlog_daily_runner.subprocess.Popen') as cli_run:
            result = flow.run_flow(self.p, self.empty_day, self.log.parent, trigger='scheduled', cli='hermes')
            cli_run.assert_not_called()

        self.assertEqual(result['state'], 'published')
        self.assertTrue(result['quietDay'])
        self.assertEqual(result['engine'], 'fod-daily-flow')
        self.assertFalse((self.p.home / 'active-daily-analysis.json').exists())
        self.assertTrue(self.empty_ledger.is_file())
        ledger_text = self.empty_ledger.read_text(encoding='utf-8')
        self.assertIn(f'<!-- entry:fod-daily:quiet-{self.empty_day}:start -->', ledger_text)
        self.assertTrue(flow.is_quiet_only({
            'date': self.empty_day,
            'audio': {'state': 'no_entries'},
            'workLog': {'state': 'no_entries'},
            'dailySummary': {'state': 'missing'},
            'events': [],
            'workLedger': {'state': 'available', 'content': ledger_text},
        }))
        # Existing derived-spec.json must NOT have its sourceResultId rewritten by a quiet day.
        saved_derived = json.loads((features_home / 'derived-spec.json').read_text(encoding='utf-8'))
        self.assertEqual(saved_derived['sourceResultId'], 'product-old')
        self.assertEqual(saved_derived['reviewer'], 'prior-agent')
        self.assertEqual(self.p.state()['lastProducts'], 'derived-keep')

        daily_note = self.p.notes / 'soundlog/daily' / f'{self.empty_day}.md'
        self.assertTrue(daily_note.is_file())
        days = {row['date']: row for row in product_view.results(self.p)['days']}
        self.assertIn(self.empty_day, days)
        self.assertIn('当日无新增录音', days[self.empty_day]['sections']['life'])
        self.assertEqual(daily.source_changes(self.p, [self.empty_day]), {})

        # Verify live_progress reflects quiet-day completion cleanly.
        live = daily.live_progress(self.p)
        self.assertEqual(live['health'], 'completed')
        self.assertEqual(live['healthLabel'], '巡检留痕完成')
        self.assertIn('已完成空日自动巡检留痕', live['currentAction'])
        self.assertTrue(any(ev['label'] == '日结归档完成' for ev in live['events']))

        # Re-running the same quiet day must reuse cleanly.
        with patch('soundlog_daily_runner.subprocess.Popen') as cli_run:
            second = flow.run_flow(self.p, self.empty_day, self.log.parent, trigger='scheduled', cli='hermes')
            cli_run.assert_not_called()
        self.assertEqual(second['state'], 'reused')

        # Appending a real work entry triggers reminder and exits quiet mode.
        self.empty_ledger.write_text(ledger_text + '\n' + entry('late-1', '补录工作进展'), encoding='utf-8')
        self.assertEqual(daily.source_changes(self.p, [self.empty_day]), {self.empty_day: {'added': 1}})
        updated_text = self.empty_ledger.read_text(encoding='utf-8')
        self.assertFalse(flow.is_quiet_only({
            'date': self.empty_day,
            'audio': {'state': 'no_entries'},
            'workLog': {'state': 'no_entries'},
            'dailySummary': {'state': 'missing'},
            'events': [],
            'workLedger': {'state': 'available', 'content': updated_text},
        }))

    def test_is_quiet_only_blocks_unreadable_custom_h1_and_failed_ledger(self):
        quiet_base = {
            'date': self.empty_day,
            'audio': {'state': 'no_entries'},
            'workLog': {'state': 'no_entries'},
            'dailySummary': {'state': 'missing'},
            'events': [],
            'workLedger': {'state': 'missing'},
        }
        for key in ('audio', 'workLog', 'workLedger', 'dailySummary'):
            bad = {**quiet_base, key: {'state': 'unreadable'}}
            self.assertFalse(flow.is_quiet_only(bad), key)
        self.assertFalse(flow.is_quiet_only({**quiet_base, 'events': [{'state': 'unreadable'}]}))
        self.assertFalse(flow.is_quiet_only(quiet_base, ledger_step={'state': 'failed'}))
        self.assertFalse(flow.is_quiet_only(quiet_base, ledger_step={'state': 'partial', 'failedSources': []}))
        self.assertFalse(flow.is_quiet_only(quiet_base, ledger_step={'state': 'ok', 'failedSources': ['codex']}))

        custom_h1 = (
            f"# 自定义标题\n\n"
            f"<!-- entry:fod-daily:quiet-{self.empty_day}:start -->\n巡检\n"
            f"<!-- entry:fod-daily:quiet-{self.empty_day}:end -->\n"
        )
        self.assertFalse(flow.is_quiet_only({**quiet_base, 'workLedger': {'state': 'available', 'content': custom_h1}}))

    def test_scenario_b_text_only_day_invokes_hermes(self):
        self.empty_ledger.write_text(entry('chat-1', '完成了方案讨论'), encoding='utf-8')
        calls = []

        def fake_ledger(pipeline, day, **kwargs):
            calls.append(('ledger', day, kwargs['cli']))
            return {'state': 'ok', 'addedCount': 1, 'placeholderWritten': False, 'failedSources': [], 'cli': kwargs['cli']}

        def fake_cli_cmd(pipeline, cli, work_log):
            calls.append(('cli', cli))
            return ['/fake/hermes']

        def fake_run(command, cwd, prompt, log_path, **kwargs):
            calls.append(('run', command, 'SOUNDLOG_NO_SUBSTANTIVE_INPUT' in prompt, kwargs.get('append')))

        with patch.object(flow, 'run_ledger_step', side_effect=fake_ledger), \
             patch.object(daily, '_cli_command', side_effect=fake_cli_cmd), \
             patch.object(daily, '_run_cli_process', side_effect=fake_run):
            with self.assertRaises(ValueError):
                flow.run_flow(self.p, self.empty_day, self.log.parent, trigger='scheduled', cli='hermes')
        self.assertEqual(calls[0], ('ledger', self.empty_day, 'hermes'))
        self.assertEqual(calls[1], ('cli', 'hermes'))
        self.assertEqual(calls[2][0], 'run')
        self.assertTrue(calls[2][3])
        receipt = json.loads((self.p.home / 'daily-runs' / f'{self.empty_day}.json').read_text(encoding='utf-8'))
        self.assertEqual(receipt['precheck']['workLedger']['state'], 'available')
        self.assertEqual(receipt['ledgerStep']['state'], 'ok')

    def test_ledger_failures_do_not_block_full_flow_and_still_fail_ledger_step(self):
        runner_script = self.memory / '运行环境/统一归档中心/daily_runner.py'
        runner_script.parent.mkdir(parents=True, exist_ok=True)
        runner_script.write_text('# stub\n', encoding='utf-8')
        # status=failed with verification.status=not_checked:
        # 1) In step='all', ledger failure must NOT abort daily publish; deliver receives ledger_step={'state': 'failed', ...}.
        payload = json.dumps({
            'status': 'failed',
            'added_count': 0,
            'failed_sources': [],
            'selected_cli': 'hermes',
            'verification': {'status': 'not_checked'},
            'error': 'CLI 退出码 1 token=sk-1234567890abcdefghijklmnop ' + str(self.base),
        })
        proc = type('Proc', (), {'returncode': 1, 'stdout': payload, 'stderr': ''})()
        with patch.object(flow.subprocess, 'run', return_value=proc), \
             patch.object(daily, 'deliver', return_value={'state': 'published', 'date': DAY}) as mock_deliver:
            res = flow.run_flow(self.p, DAY, self.log.parent, trigger='scheduled', cli='hermes', step='all')
            self.assertEqual(res['state'], 'published')
            mock_deliver.assert_called_once()
            ls = mock_deliver.call_args.kwargs['ledger_step']
            self.assertEqual(ls['state'], 'failed')
            self.assertNotIn('sk-1234567890abcdefghijklmnop', ls['error'])
            self.assertNotIn(str(self.base), ls['error'])
        self.assertIsNone(daily.active_analysis(self.p))

        # 2) In step='ledger' (explicit single-step run), failure MUST still raise & persist failedStep='ledger'.
        with patch.object(flow.subprocess, 'run', return_value=proc), \
             patch.object(daily, 'deliver') as mock_deliver:
            with self.assertRaisesRegex(RuntimeError, '工作日结归档失败'):
                flow.run_flow(self.p, DAY, self.log.parent, trigger='scheduled', cli='hermes', step='ledger')
            mock_deliver.assert_not_called()

        receipt = json.loads((self.p.home / 'daily-runs' / f'{DAY}.json').read_text(encoding='utf-8'))
        self.assertEqual(receipt['state'], 'failed')
        self.assertEqual(receipt['failedStep'], 'ledger')
        self.assertNotIn('sk-1234567890abcdefghijklmnop', receipt['error'])
        self.assertNotIn(str(self.base), receipt['error'])
        # Marker must be marked interrupted so active_analysis() does not report running.
        self.assertIsNone(daily.active_analysis(self.p))

        # fod_overview.tasks surfaces retry token and failedStep.
        task = next(row for row in overview.tasks(self.p)['tasks'] if row['kind'] == 'daily')
        self.assertEqual(task['state'], 'failed')
        self.assertEqual(task['failedStep'], 'ledger')
        self.assertIn('retry', task)

        # Redaction check on live_progress too (including bare token= in legacy receipts).
        write_json(self.p.home / 'daily-runs' / f'{DAY}.json', {
            **receipt, 'error': 'failed token=abcdef1234567890 ' + str(self.base),
        })
        live = daily.live_progress(self.p)
        self.assertNotIn('abcdef1234567890', json.dumps(live, ensure_ascii=False))
        self.assertNotIn(str(self.base), json.dumps(live, ensure_ascii=False))

    def test_corrupt_audio_source_is_marked_unreadable_without_crashing_prepare(self):
        from soundlog_daily_record import prepare
        dest = self.p.notes / 'soundlog/sources' / f'{self.empty_day}.json'
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text('{corrupt', encoding='utf-8')
        self.empty_ledger.write_text(entry('chat-2', '正常文字记录'), encoding='utf-8')
        sources = prepare(self.p.notes, self.log.parent, self.empty_day)
        self.assertEqual(sources['audio']['state'], 'unreadable')
        self.assertEqual(sources['workLedger']['state'], 'available')

    def test_unreadable_only_is_never_recorded_as_empty(self):
        path = self.p.notes/'soundlog/sources'/f'{self.empty_day}.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{corrupt', encoding='utf-8')
        check = daily.deliver(self.p, self.empty_day, self.log.parent, trigger='manual', check=True)
        self.assertEqual(check['state'], 'sources_unreadable')
        with self.assertRaisesRegex(ValueError, '不能判定为空日'):
            daily.deliver(self.p, self.empty_day, self.log.parent, trigger='manual', ensure_daily=True)
        receipt = json.loads((self.p.home/'daily-runs'/f'{self.empty_day}.json').read_text())
        self.assertEqual(receipt['state'], 'failed')
        self.assertEqual(receipt['unreadableSources'], [str(path)])

    def test_quiet_day_preserves_orphaned_stale_task_links(self):
        features_home = self.p.root / '记忆库/运行/产品功能'
        stale_links = [{'id': 'lnk-1', 'relation': 'same_task', 'from': 'fact-missing-1', 'to': 'fact-missing-2',
                        'reviewer': 'old', 'reason': 'stale'}]
        write_json(features_home / 'task-links.json', stale_links)
        res = flow.run_flow(self.p, self.empty_day, self.log.parent, trigger='scheduled', cli='hermes')
        self.assertEqual(res['state'], 'published')
        self.assertEqual(self.p.state()['state'], 'idle')
        self.assertEqual(json.loads((features_home / 'task-links.json').read_text(encoding='utf-8')), stale_links)

    def test_sync_archived_audio_self_heals_corrupt_and_rejects_symlink(self):
        # Corrupt existing source JSON should be repaired cleanly.
        dest = self.p.notes / 'soundlog/sources' / f'{DAY}.json'
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text('{corrupt', encoding='utf-8')
        self.assertTrue(flow.sync_archived_audio(self.p, DAY))
        _, loaded = basic_memory_daily.read_sources(self.p.notes, DAY)
        self.assertEqual(loaded['date'], DAY)
        # Already synced -> no-op.
        self.assertFalse(flow.sync_archived_audio(self.p, DAY))

        # Symlink in archive must be rejected safely without throwing.
        idx = json.loads((self.p.audio_archive / 'latest.json').read_text(encoding='utf-8'))
        real_path = self.p.audio_archive / idx['days'][DAY]['path']
        real_copy = self.base / 'outside.json'
        real_copy.write_bytes(real_path.read_bytes())
        real_path.unlink()
        real_path.symlink_to(real_copy)
        dest.unlink()
        self.assertFalse(flow.sync_archived_audio(self.p, DAY))
        self.assertFalse(dest.exists())

    def test_lock_contention_and_stale_pid_protection(self):
        lock_file = self.p.home / 'daily-delivery.lock'
        with lock_file.open('a') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(ValueError, '已在运行'):
                flow.run_flow(self.p, self.empty_day, self.log.parent, cli='hermes')
        # Stale marker with current live PID but unlocked file must NOT look running.
        write_json(self.p.home / 'active-daily-analysis.json', {'pid': os.getpid(), 'date': DAY, 'snapshot': False})
        self.assertIsNone(daily.active_analysis(self.p))

    def test_cli_step_ledger_subprocess(self):
        cmd = [
            sys.executable, '-B', str(ROOT / 'scripts/fod_daily_flow.py'),
            '--root', str(self.p.root),
            '--work-log', str(self.log.parent),
            '--date', self.empty_day,
            '--step', 'ledger',
            '--cli', 'hermes',
        ]
        env = {**os.environ, 'HOME': str(self.base), 'SOUNDLOG_BASIC_MEMORY_NOTES': str(self.p.notes)}
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        out = json.loads(proc.stdout)
        self.assertEqual(out['step'], 'ledger')
        self.assertEqual(out['state'], 'local_only')
        self.assertTrue(self.empty_ledger.is_file())

    def test_sync_legacy_memory_schedule_checks_available_and_backs_up(self):
        hub = self.memory / '运行环境/统一归档中心'
        hub.mkdir(parents=True, exist_ok=True)
        (hub / 'daily_runner.py').write_text('# stub\n', encoding='utf-8')
        cfg_path = hub / 'config.json'
        write_json(cfg_path, {
            'selected_cli': 'codex',
            'clis': [
                {'id': 'codex', 'available': True, 'path': '/bin/codex'},
                {'id': 'hermes', 'available': False, 'path': ''},
            ],
            'schedule': {'enabled': True, 'hour': 10, 'minute': 10},
        })
        plist_dir = self.base / 'Library/LaunchAgents'
        plist_dir.mkdir(parents=True, exist_ok=True)
        legacy_plist = plist_dir / f'{flow.LEGACY_LABEL}.plist'
        legacy_plist.write_text('<plist/>', encoding='utf-8')
        fake_print = type('Proc', (), {'returncode': 0, 'stdout': 'state = not running', 'stderr': ''})()
        fake_ok = type('Proc', (), {'returncode': 0, 'stdout': '', 'stderr': ''})()
        with patch.object(flow, 'ROOT', self.p.code), \
             patch.object(flow.subprocess, 'run', side_effect=[fake_print, fake_ok, fake_ok]):
            flow.sync_legacy_memory_schedule(self.p, disable_standalone=True, cli='hermes')
        saved = json.loads(cfg_path.read_text(encoding='utf-8'))
        # Unavailable hermes must NOT overwrite selected_cli.
        self.assertEqual(saved['selected_cli'], 'codex')
        self.assertFalse(saved['schedule']['enabled'])
        self.assertFalse(legacy_plist.exists())
        self.assertTrue((hub / 'logs' / f'{flow.LEGACY_LABEL}.plist.bak-pre-fod-unified').is_file())

    def test_embedded_memory_settings_crud_and_hub_routes(self):
        import sqlite3
        import threading
        import urllib.error
        import urllib.request
        from http.server import ThreadingHTTPServer
        import fod_memory_settings as ms
        import soundlog_hub

        hub = self.memory / '运行环境/统一归档中心'
        hub.mkdir(parents=True, exist_ok=True)
        day = '2026-11-27'
        write_json(hub / 'config.json', {
            'version': 1,
            'selected_cli': 'hermes',
            'schedule': {'enabled': False, 'hour': 10, 'minute': 0},
            'sources': [
                {'id': 'codex', 'name': 'Codex 会话', 'kind': 'codex', 'path': str(self.base / 'codex_dir'),
                 'description': 'codex', 'enabled': True, 'custom': False},
            ],
        })
        (self.base / 'codex_dir').mkdir(exist_ok=True)
        write_json(hub / 'last-run.json', {
            'target_date': day,
            'trigger': 'scheduled',
            'status': 'ok',
            'selected_cli': 'hermes',
            'added_count': 2,
            'failed_sources': [],
            'error': 'token=ghp_supersecret12345678901234',
            'sources': {'codex': {'status': 'ok', 'count': 2, 'files_scanned': 5}},
        })
        db_path = self.memory / '运行环境/配置/memory.db'
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db_path)
        conn.execute('CREATE TABLE entity (id INTEGER PRIMARY KEY)')
        conn.execute('INSERT INTO entity VALUES (1), (2), (3)')
        conn.commit()
        conn.close()

        # 1. State view & redaction
        view = ms.state_view(self.p)
        self.assertTrue(view['available'])
        self.assertEqual(view['memoryStatus']['entityCount'], 3)
        self.assertTrue(view['memoryStatus']['indexReady'])
        self.assertEqual(view['lastRun']['addedCount'], 2)
        self.assertNotIn('ghp_supersecret', view['lastRun']['error'])

        # 2. Toggle, add, reject duplicate/built-in delete, delete custom
        toggled = ms.toggle_source(self.p, 'codex', False)
        codex_row = next(s for s in toggled['sources'] if s['id'] == 'codex')
        self.assertFalse(codex_row['enabled'])

        custom_dir = self.base / 'my_notes'
        custom_dir.mkdir(exist_ok=True)
        added = ms.add_source(self.p, name='My Notes', path=str(custom_dir), kind='generic-dir', description='test')
        custom_row = next(s for s in added['sources'] if s['custom'])
        self.assertTrue(custom_row['detected'])
        with self.assertRaises(ValueError):
            ms.delete_source(self.p, 'codex')
        deleted = ms.delete_source(self.p, custom_row['id'])
        self.assertFalse(any(s['id'] == custom_row['id'] for s in deleted['sources']))

        # 3. HTTP routes on soundlog_hub (GET /api/fod/memory, POST toggle, POST open rejects memory, POST run-ledger)
        with patch.object(soundlog_hub, 'Pipeline', return_value=self.p):
            Handler = soundlog_hub.handler(self.p.code, 'test-mem')
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as srv:
            port = srv.server_port
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base_url = f'http://127.0.0.1:{port}/test-mem/api/fod'
                with opener.open(base_url + '/memory', timeout=3) as resp:
                    payload = json.loads(resp.read())
                self.assertTrue(payload['available'])
                self.assertEqual(payload['memoryStatus']['entityCount'], 3)

                # /api/fod/open with app='memory' must now fail with 400
                req = urllib.request.Request(
                    base_url + '/open',
                    data=json.dumps({'app': 'memory'}).encode(),
                    headers={'Content-Type': 'application/json'},
                    method='POST',
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    opener.open(req, timeout=3)
                self.assertEqual(ctx.exception.code, 400)

                # /api/fod/memory/run-ledger enqueues a ledger-only item via fod_daily_queue
                with patch.object(soundlog_hub.daily_runner, '_probe_job', return_value=(type('J', (), {'returncode': 1, 'stdout': '', 'stderr': ''})(), None)), \
                     patch.object(soundlog_hub.fod_daily_queue, 'spawn_worker', return_value=None) as spawn_mock:
                    req2 = urllib.request.Request(
                        base_url + '/memory/run-ledger',
                        data=json.dumps({'date': day}).encode(),
                        headers={'Content-Type': 'application/json'},
                        method='POST',
                    )
                    with opener.open(req2, timeout=3) as resp2:
                        self.assertEqual(resp2.status, 202)
                        body2 = json.loads(resp2.read())
                    self.assertTrue(body2['accepted'])
                    self.assertEqual(body2['step'], 'ledger')
                    self.assertEqual(body2['added'][0]['date'], day)
                    spawn_mock.assert_called_once()

                # /api/fod/reminders/dismiss persists dismissed added counts
                with patch.object(soundlog_hub.daily_runner, 'available_days', return_value=(day, [day])), \
                     patch.object(soundlog_hub.daily_runner, 'source_changes', return_value={day: {'added': 3}}):
                    req3 = urllib.request.Request(
                        base_url + '/reminders/dismiss',
                        data=json.dumps({'changes': {day: {'added': 3}}}).encode(),
                        headers={'Content-Type': 'application/json'},
                        method='POST',
                    )
                    with opener.open(req3, timeout=3) as resp3:
                        body3 = json.loads(resp3.read())
                    self.assertEqual(body3['changes'], {})
                with patch.object(soundlog_hub.daily_runner, 'available_days', return_value=(day, [day])), \
                     patch.object(soundlog_hub.daily_runner, 'source_changes', return_value={day: {'added': 4}}):
                    # New entry arriving later resurfaces the reminder
                    self.assertEqual(soundlog_hub.daily_runner.reminders(self.p)['changes'], {day: {'added': 4}})
            finally:
                srv.shutdown()

    def test_daily_queue_multi_date_worker_stop_reset_and_scheduled_enqueue(self):
        import fcntl
        import fod_daily_queue as dq

        # 1. Enqueue multiple dates with dedup (worker not spawned in unit test)
        res = dq.enqueue(self.p, ['2026-11-26', '2026-11-27', '2026-11-26'], trigger='manual', step='all', start_worker=False)
        self.assertEqual(len(res['added']), 2)
        self.assertEqual(res['skipped'], ['2026-11-27'][:0])  # only duplicate 2026-11-26 collapsed inside request
        res2 = dq.enqueue(self.p, ['2026-11-27', '2026-11-28'], trigger='scheduled', step='all', start_worker=False)
        self.assertEqual(len(res2['added']), 1)
        self.assertEqual(res2['skipped'], ['2026-11-27'])
        self.assertEqual(res2['queue']['pendingCount'], 3)

        # 2. Remove one item, pause/resume
        first_id = res['added'][0]['id']
        qv = dq.remove_item(self.p, first_id)
        self.assertEqual(qv['pendingCount'], 2)
        qv = dq.set_paused(self.p, True, resume_worker=False)
        self.assertTrue(qv['paused'])
        qv = dq.set_paused(self.p, False, resume_worker=False)
        self.assertFalse(qv['paused'])

        # 3. Worker drains FIFO; first day fails and resets stuck state so second day still runs!
        called = []
        def fake_run_flow(pipeline, day, work_log, **kwargs):
            called.append(day)
            if day == '2026-11-27':
                # Simulate mid-run failure leaving state.json in awaiting_agent
                st = pipeline.state()
                st.update(state='awaiting_agent', days=[day])
                write_json(pipeline.home / 'state.json', st)
                raise RuntimeError('simulated failure')
            return {'state': 'published', 'date': day}

        work_log = self.base / 'worklog'
        work_log.mkdir(exist_ok=True)
        with patch.object(flow, 'run_flow', side_effect=fake_run_flow):
            dq.run_worker(self.p, work_log=work_log, cli='hermes')
        self.assertEqual(called, ['2026-11-27', '2026-11-28'])
        self.assertEqual(self.p.state()['state'], 'idle')
        after = dq.queue_view(self.p)
        self.assertEqual(after['pendingCount'], 0)
        self.assertEqual([h['status'] for h in after['history'][:2]], ['completed', 'failed'])

        # 4. Scheduled trigger when daily-delivery.lock is busy auto-enqueues instead of raising
        lock_file = self.p.home / 'daily-delivery.lock'
        with lock_file.open('a') as h:
            fcntl.flock(h.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                with patch.object(dq, 'spawn_worker', return_value=None):
                    queued_res = flow.run_flow(self.p, '2026-11-29', work_log, trigger='scheduled', cli='hermes')
                self.assertEqual(queued_res['state'], 'queued')
                self.assertEqual(queued_res['pendingCount'], 1)
            finally:
                fcntl.flock(h.fileno(), fcntl.LOCK_UN)

        # 5. Stale pipeline reset preserves basicMemoryDayHashes while restoring state='idle'
        st = self.p.state()
        st['basicMemoryDayHashes'] = {'2026-11-20': 'abc123'}
        st['state'] = 'awaiting_agent'
        st['days'] = ['2026-12-20']
        write_json(self.p.home / 'state.json', st)
        self.assertIsNotNone(dq.queue_view(self.p)['pipelineStuck'])
        reset_res = dq.reset_stale_pipeline(self.p)
        self.assertTrue(reset_res['reset'])
        self.assertEqual(self.p.state()['state'], 'idle')
        self.assertEqual(self.p.state()['basicMemoryDayHashes'], {'2026-11-20': 'abc123'})

        # 6. Clear pending & stop_current
        dq.clear_pending(self.p)
        self.assertEqual(dq.queue_view(self.p)['pendingCount'], 0)
        stop_res = dq.stop_current(self.p, pause_queue=True)
        self.assertTrue(stop_res['queue']['paused'])


if __name__ == '__main__':
    unittest.main()
