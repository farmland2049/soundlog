"""Tests for structured 6-section meeting minutes validation, rendering, and skill CLI."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'Tests/ProductTests'))

import test_pipeline  # noqa: E402
from soundlog_memory.library_tools import library  # noqa: E402
from soundlog_memory.meeting_minutes import render_day_meetings_markdown, validate_meeting  # noqa: E402
from soundlog_memory.product_view import publish, results  # noqa: E402

SKILL_CLI = ROOT / 'skills/meeting-minutes/scripts/meeting_minutes.py'


class MeetingMinutesTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_pipeline.PipelineTests()
        self.fixture.setUp()
        self.p = self.fixture.pipeline
        self.p.tick()
        r = self.p.ingest(self.fixture.envelope())
        self.p.publish(r['resultId'], self.fixture.screening(r['resultId']))
        self.facts = library(self.p.delivery)
        self.f = self.facts[0]
        self.action_fact = next(
            (x for x in self.facts if 'actions' in x.get('selectedCategories', [])),
            None,
        )

    def tearDown(self):
        self.fixture.tearDown()

    def structured_spec(self):
        f = self.f
        quote = f['evidence'][0]['quote']
        fact_ids = [f['id']]
        actions = []
        if self.action_fact:
            if self.action_fact['id'] not in fact_ids:
                fact_ids.append(self.action_fact['id'])
            actions.append({
                'text': '整理接口清单并核对边界',
                'owner': '未指定',
                'due': '未明确',
                'evidence': '10:00 · 未识别说话人',
                'source': '逐字稿',
                'status': '待确认',
                'factIds': [self.action_fact['id']],
            })
        return {
            'schemaVersion': 1,
            'reviewer': 'test reviewer',
            'activities': [{
                'id': 'meeting-structured',
                'kind': 'meeting',
                'date': f['date'],
                'title': '磁浮制动技术讨论',
                'summary': '讨论制动方案与接口边界，待补齐试验大纲与接口清单。',
                'factIds': fact_ids,
                'meta': {
                    'topic': '磁浮制动技术讨论',
                    'meetingTime': f"{f['date']} 10:00—11:00",
                    'participants': ['老牛'],
                    'dataSource': '录音逐字稿 + 工作日志',
                    'coverageStatus': '部分覆盖',
                    'visibleRange': '10:00—11:00',
                    'missingRanges': ['10:30—10:40 音频噪杂'],
                    'purpose': '决策存档',
                },
                'topics': [{
                    'topic': '制动方案取舍',
                    'decision': '先保留电制动为主、机械制动补充的评估方向',
                    'disagreement': '是否纳入高速风洞试验尚未一致',
                    'evidence': '10:05 · 未识别说话人',
                    'source': '逐字稿',
                    'factIds': [f['id']],
                }],
                'actions': actions,
                'keyQuotes': [{
                    'time': '10:05',
                    'speaker': '未识别说话人',
                    'quote': quote,
                    'factId': f['id'],
                }],
                'risks': [{
                    'item': '10:30—10:40 音频噪杂导致局部听不清',
                    'reason': '转写不清',
                    'suggestion': '建议会后与相关专业口头复核该段结论',
                    'factIds': [f['id']],
                }],
                'sourceNotes': [
                    {
                        'source': '录音逐字稿',
                        'status': 'available',
                        'coverage': '10:00—11:00',
                        'trustLevel': '一等原话（机器转写）',
                    },
                    {
                        'source': '工作日志',
                        'status': 'no_entries',
                        'coverage': '当日无条目',
                        'trustLevel': '二等辅助线索',
                    },
                ],
                'minutes': [{'text': '讨论制动方案取舍', 'factIds': [f['id']]}],
                'decisions': [{'text': '保留电制动为主的评估方向', 'factIds': [f['id']]}],
                'openItems': [{'text': '高速风洞试验是否纳入大纲', 'factIds': [f['id']]}],
            }],
        }

    def test_structured_meeting_publishes_md_and_hides_internal_fields(self):
        res = publish(self.p.root, self.structured_spec())
        view_dir = self.p.delivery / 'product-views' / res['id']
        md_path = view_dir / f"meetings-{self.f['date']}.md"
        self.assertTrue(md_path.is_file())
        receipt = json.loads((view_dir / 'receipt.json').read_text())
        self.assertIn(f"meetings-{self.f['date']}.md", receipt['artifacts'])

        md_text = md_path.read_text(encoding='utf-8')
        for heading in ('### 一、概览', '### 二、议题与决议', '### 三、待办',
                        '### 四、关键原话', '### 五、待确认与风险', '### 六、来源说明'):
            self.assertIn(heading, md_text)
        self.assertIn('部分覆盖', md_text)

        data = results(self.p)
        day_row = next(d for d in data['days'] if d['date'] == self.f['date'])
        self.assertEqual(day_row['structuredMinutes'], f"product-views/{res['id']}/meetings-{self.f['date']}.md")

        meeting = next(a for a in data['activities'] if a['kind'] == 'meeting')
        self.assertTrue(meeting['structured'])
        self.assertEqual(meeting['meta']['coverageStatus'], '部分覆盖')
        self.assertEqual(len(meeting['keyQuotes']), 1)

        wire = json.dumps(data, ensure_ascii=False)
        for secret in ('sourceSHA256', 'startOffsetSeconds', 'sourceFile', 'factIds', 'factId', 'bindings'):
            self.assertNotIn(secret, wire)

    def test_rejects_fabricated_quote_and_more_than_five_quotes(self):
        spec = self.structured_spec()
        spec['activities'][0]['keyQuotes'][0]['quote'] = '这是逐字稿中根本不存在的脑补原话'
        with self.assertRaises(ValueError):
            publish(self.p.root, spec)

        spec = self.structured_spec()
        q = self.f['evidence'][0]['quote']
        spec['activities'][0]['keyQuotes'] = [
            {'time': '10:00', 'speaker': '未识别说话人', 'quote': q, 'factId': self.f['id']}
            for _ in range(6)
        ]
        with self.assertRaises(ValueError):
            publish(self.p.root, spec)

    def test_rejects_invalid_action_status_coverage_and_secrets(self):
        spec = self.structured_spec()
        spec['activities'][0]['meta']['coverageStatus'] = '胡乱状态'
        with self.assertRaises(ValueError):
            publish(self.p.root, spec)

        spec = self.structured_spec()
        if spec['activities'][0]['actions']:
            spec['activities'][0]['actions'][0]['status'] = '已完成'
            with self.assertRaises(ValueError):
                publish(self.p.root, spec)

        spec = self.structured_spec()
        spec['activities'][0]['risks'][0]['suggestion'] = '使用 sk-1234567890abcdef123456 凭证'
        with self.assertRaises(ValueError):
            publish(self.p.root, spec)

    def test_skill_cli_validate_and_render(self):
        spec = self.structured_spec()
        with tempfile.TemporaryDirectory() as tmp:
            spec_path = Path(tmp) / 'spec.json'
            out_md = Path(tmp) / 'out.md'
            spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding='utf-8')

            r1 = subprocess.run(
                [sys.executable, str(SKILL_CLI), 'validate', '--spec', str(spec_path)],
                capture_output=True, text=True,
            )
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertTrue(json.loads(r1.stdout)['ok'])

            r2 = subprocess.run(
                [sys.executable, str(SKILL_CLI), 'render', '--spec', str(spec_path), '--out', str(out_md)],
                capture_output=True, text=True,
            )
            self.assertEqual(r2.returncode, 0, r2.stderr)
            content = out_md.read_text(encoding='utf-8')
            self.assertIn('### 一、概览', content)
            self.assertIn('磁浮制动技术讨论', content)

    def test_step2_refine_merges_onto_step1_and_exports_markdown(self):
        from soundlog_memory import meeting_refiner

        f = self.f
        step1_spec = {
            'schemaVersion': 1,
            'reviewer': 'test reviewer',
            'activities': [{
                'id': 'meeting-daily-1',
                'kind': 'meeting',
                'date': f['date'],
                'title': '制动专题例会',
                'summary': '当天例会概览。',
                'factIds': [f['id']],
                'minutes': [{'text': '讨论制动参数', 'factIds': [f['id']]}],
                'decisions': [{'text': '暂定方案 A', 'factIds': [f['id']]}],
            }],
        }
        publish(self.p.root, step1_spec)

        before = results(self.p)
        m_before = next(a for a in before['activities'] if a['kind'] == 'meeting')
        self.assertEqual(m_before['id'], 'meeting-daily-1')
        self.assertFalse(m_before.get('structured'))
        with self.assertRaises(ValueError):
            meeting_refiner.export_markdown(self.p, f['date'], 'meeting-daily-1')

        context, all_facts, step1_item = meeting_refiner.prepare_context(self.p, f['date'], 'meeting-daily-1')
        self.assertEqual(context['activityId'], 'meeting-daily-1')
        self.assertEqual(len(context['transcriptFacts']), 1)

        refined_input = self.structured_spec()['activities'][0]
        refined_input['id'] = 'meeting-daily-1'
        refined_input['factIds'] = [f['id']]
        refined_input['actions'] = []
        serialized, md_text = meeting_refiner.save_refined_output(
            self.p, f['date'], 'meeting-daily-1', refined_input, all_facts, step1_item,
        )
        self.assertTrue(serialized['refined'])
        self.assertIn('### 一、概览', md_text)

        after = results(self.p)
        m_after = next(a for a in after['activities'] if a['kind'] == 'meeting')
        self.assertTrue(m_after['structured'])
        self.assertTrue(m_after['refined'])
        self.assertEqual(m_after['refineStatus']['state'], 'completed')
        self.assertEqual(len(m_after['topics']), 1)
        wire = json.dumps(after, ensure_ascii=False)
        for secret in ('sourceSHA256', 'startOffsetSeconds', 'sourceFile', 'factIds', 'factId', 'bindings'):
            self.assertNotIn(secret, wire)

        work_minutes_dir = self.p.root / '工作管理' / '会议纪要'
        filename, exported_md, saved_path = meeting_refiner.export_markdown(
            self.p, f['date'], 'meeting-daily-1', export_dir=work_minutes_dir,
        )
        self.assertTrue(filename.endswith('.md'))
        self.assertIn('### 六、来源说明', exported_md)
        self.assertIsNotNone(saved_path)
        self.assertEqual(Path(saved_path).parent, work_minutes_dir.resolve())
        self.assertTrue(Path(saved_path).is_file())

    def test_meeting_refiner_live_progress_parses_stream_json_and_stages(self):
        from soundlog_memory import meeting_refiner

        idle = meeting_refiner.live_progress(self.p)
        self.assertEqual(idle['state'], 'idle')
        self.assertEqual(idle['health'], 'idle')

        date = self.f['date']
        aid = 'meeting-monitor-1'
        folder = meeting_refiner.job_dir(self.p, date, aid)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'context.json').write_text('{}', encoding='utf-8')
        (folder / 'status.json').write_text(json.dumps({
            'state': 'completed',
            'date': date,
            'activityId': aid,
            'title': '磁浮例会',
            'engine': 'hermes',
            'elapsedSeconds': 42,
        }, ensure_ascii=False), encoding='utf-8')
        log_lines = [
            json.dumps({'type': 'system', 'subtype': 'init', 'timestamp': 1700000000}),
            json.dumps({'type': 'tool_use', 'id': 'c1', 'name': 'read_file',
                        'input': {'path': 'skills/meeting-minutes/SKILL.md'}, 'timestamp': 1700000005}),
            json.dumps({'type': 'tool_result', 'id': 'c1', 'duration_ms': 120, 'is_error': False, 'timestamp': 1700000006}),
            json.dumps({'type': 'tool_use', 'id': 'c2', 'name': 'bash',
                        'input': {'command': 'python3 skills/meeting-minutes/scripts/meeting_minutes.py validate --spec output.json'},
                        'timestamp': 1700000020}),
            json.dumps({'type': 'tool_result', 'id': 'c2', 'duration_ms': 350, 'is_error': False, 'timestamp': 1700000021}),
            json.dumps({'type': 'result', 'text': '已完成单场会议六段式梳理并校验通过', 'exit_code': 0, 'timestamp': 1700000042}),
        ]
        (folder / 'run.log').write_text('\n'.join(log_lines) + '\n', encoding='utf-8')

        live = meeting_refiner.live_progress(self.p, date=date, activity_id=aid)
        self.assertEqual(live['state'], 'completed')
        self.assertEqual(live['health'], 'completed')
        self.assertEqual(live['stage'], 'done')
        self.assertEqual(live['toolCalls'], 2)
        self.assertEqual(live['errorCount'], 0)
        self.assertEqual(live['title'], '磁浮例会')
        self.assertEqual(len(live['events']), 4)
        self.assertEqual(len(live['recentJobs']), 1)

    def test_raw_transcript_window_historical_context_and_quote_validation(self):
        from soundlog_memory import meeting_refiner

        f = self.f
        date = f['date']
        step1_spec = {
            'schemaVersion': 1,
            'reviewer': 'test reviewer',
            'activities': [{
                'id': 'meeting-window-1',
                'kind': 'meeting',
                'date': date,
                'title': '磁浮制动专题讨论',
                'summary': '讨论制动方案与悬浮架边界。',
                'factIds': [f['id']],
                'minutes': [{'text': '讨论制动方案', 'factIds': [f['id']]}],
            }],
        }
        publish(self.p.root, step1_spec)

        with tempfile.TemporaryDirectory() as tmp:
            notes_dir = Path(tmp) / '笔记'
            sources_dir = notes_dir / 'soundlog' / 'sources'
            sources_dir.mkdir(parents=True, exist_ok=True)
            # Build raw source file with 3 utterances: 1 inside window, 1 within +2min buffer, 1 far outside (+30min)
            start_iso = f['recordedStart']
            end_iso = f['recordedEnd']
            from datetime import datetime, timedelta
            s_dt = datetime.fromisoformat(start_iso)
            e_dt = datetime.fromisoformat(end_iso)
            raw_source = {
                'date': date,
                'utterances': [
                    {
                        'id': 'utt-in-1',
                        'start': start_iso,
                        'end': end_iso,
                        'sourceFile': 'rec.m4a',
                        'speakers': ['老牛'],
                        'text': '这是第一步切片里没选中的完整原话片段。',
                    },
                    {
                        'id': 'utt-buf-2',
                        'start': (e_dt + timedelta(minutes=2)).isoformat(timespec='seconds'),
                        'end': (e_dt + timedelta(minutes=2, seconds=10)).isoformat(timespec='seconds'),
                        'sourceFile': 'rec.m4a',
                        'speakers': ['秦强'],
                        'text': '散会前两分钟补充的缓冲原话。',
                    },
                    {
                        'id': 'utt-out-3',
                        'start': (e_dt + timedelta(minutes=30)).isoformat(timespec='seconds'),
                        'end': (e_dt + timedelta(minutes=30, seconds=10)).isoformat(timespec='seconds'),
                        'sourceFile': 'rec.m4a',
                        'speakers': ['秦强'],
                        'text': '半小时后的无关闲聊。',
                    },
                ],
            }
            (sources_dir / f'{date}.json').write_text(json.dumps(raw_source, ensure_ascii=False), encoding='utf-8')
            # Add an earlier-day event note for cross-day historicalContext
            prev_day = (s_dt - timedelta(days=1)).strftime('%Y-%m-%d')
            events_dir = notes_dir / '长期记忆' / '事件'
            events_dir.mkdir(parents=True, exist_ok=True)
            (events_dir / f'{prev_day}-磁浮制动讨论.md').write_text(
                '# 磁浮制动讨论\n昨天已经初步确认磁浮制动专题讨论需要补充试验数据。\n',
                encoding='utf-8',
            )

            old_notes = self.p.notes
            self.p.notes = notes_dir
            try:
                context, all_facts, step1_item = meeting_refiner.prepare_context(
                    self.p, date, 'meeting-window-1', work_log=notes_dir,
                )
            finally:
                self.p.notes = old_notes

        win = context['rawTranscriptWindow']
        self.assertEqual(win['status'], 'loaded')
        self.assertEqual(win['utteranceCount'], 2)
        ids = [u['id'] for u in win['utterances']]
        self.assertEqual(ids, ['utt-in-1', 'utt-buf-2'])
        self.assertEqual(context['historicalContext']['status'], 'loaded')
        self.assertGreaterEqual(context['historicalContext']['matchCount'], 1)

        # Quote from raw_utterances (not in Step-1 facts) should pass validation when raw_utterances is provided
        cand = self.structured_spec()['activities'][0]
        cand['id'] = 'meeting-window-1'
        cand['factIds'] = [f['id']]
        cand['actions'] = []
        cand['keyQuotes'] = [{
            'time': start_iso[11:16],
            'speaker': '老牛',
            'quote': '第一步切片里没选中的完整原话片段',
            'factId': 'utt-in-1',
        }]
        with self.assertRaises(ValueError):
            validate_meeting(cand, facts=all_facts)
        validate_meeting(cand, facts=all_facts, raw_utterances=win['utterances'])

    def test_frontmatter_and_export_overwrite_protection(self):
        from soundlog_memory import meeting_refiner

        f = self.f
        date = f['date']
        step1_spec = {
            'schemaVersion': 1,
            'reviewer': 'test reviewer',
            'activities': [{
                'id': 'meeting-export-1',
                'kind': 'meeting',
                'date': date,
                'title': '防覆盖测试会议',
                'summary': '测试导出与防覆盖。',
                'factIds': [f['id']],
                'minutes': [{'text': '测试要点', 'factIds': [f['id']]}],
            }],
        }
        publish(self.p.root, step1_spec)
        _, all_facts, step1_item = meeting_refiner.prepare_context(self.p, date, 'meeting-export-1')
        refined_input = self.structured_spec()['activities'][0]
        refined_input['id'] = 'meeting-export-1'
        refined_input['title'] = '防覆盖测试会议'
        refined_input['factIds'] = [f['id']]
        refined_input['actions'] = []
        meeting_refiner.save_refined_output(self.p, date, 'meeting-export-1', refined_input, all_facts, step1_item)

        out_dir = self.p.root / '工作管理' / '会议纪要'
        r1 = meeting_refiner.export_markdown_result(self.p, date, 'meeting-export-1', export_dir=out_dir)
        self.assertFalse(r1['conflictPreserved'])
        self.assertTrue(r1['markdown'].startswith('---\n'))
        self.assertIn('type: meeting-minutes', r1['markdown'])
        self.assertIn('tags:\n  - 会议纪要', r1['markdown'])
        dest = Path(r1['savedPath'])
        self.assertTrue(dest.is_file())

        # Re-exporting when file was NOT manually edited updates in place without conflict
        r2 = meeting_refiner.export_markdown_result(self.p, date, 'meeting-export-1', export_dir=out_dir)
        self.assertFalse(r2['conflictPreserved'])
        self.assertEqual(r2['savedPath'], r1['savedPath'])

        # Manually edit the exported file -> next export preserves manual edit and writes versioned copy
        dest.write_text(dest.read_text(encoding='utf-8') + '\n\n## 我的手工批注\n保留此段。\n', encoding='utf-8')
        r3 = meeting_refiner.export_markdown_result(self.p, date, 'meeting-export-1', export_dir=out_dir)
        self.assertTrue(r3['conflictPreserved'])
        self.assertNotEqual(r3['savedPath'], r1['savedPath'])
        self.assertIn('-v', r3['filename'])
        self.assertIn('我的手工批注', dest.read_text(encoding='utf-8'))
        self.assertTrue(Path(r3['savedPath']).is_file())

    def test_cancel_refine_and_auto_repair_attempt(self):
        from unittest import mock
        from soundlog_memory import meeting_refiner

        f = self.f
        date = f['date']
        aid = 'meeting-repair-1'
        step1_spec = {
            'schemaVersion': 1,
            'reviewer': 'test reviewer',
            'activities': [{
                'id': aid,
                'kind': 'meeting',
                'date': date,
                'title': '自动修正与中止测试',
                'summary': '测试自动修正与手动中止。',
                'factIds': [f['id']],
                'minutes': [{'text': '测试要点', 'factIds': [f['id']]}],
            }],
        }
        publish(self.p.root, step1_spec)

        # 1) Test cancel_refine on a running status record
        folder = meeting_refiner.job_dir(self.p, date, aid)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'status.json').write_text(json.dumps({
            'state': 'running',
            'date': date,
            'activityId': aid,
            'title': '自动修正与中止测试',
            'engine': 'hermes',
            'pid': 99999999,
        }, ensure_ascii=False), encoding='utf-8')
        res = meeting_refiner.cancel_refine(self.p, date, aid)
        self.assertTrue(res['cancelled'])
        self.assertEqual(res['status']['state'], 'cancelled')
        live = meeting_refiner.live_progress(self.p, date=date, activity_id=aid)
        self.assertEqual(live['state'], 'cancelled')
        self.assertEqual(live['healthLabel'], '已中止')

        # 2) Test refine_sync auto-repair: attempt 1 writes invalid quote, attempt 2 fixes it
        valid_out = self.structured_spec()['activities'][0]
        valid_out['id'] = aid
        valid_out['factIds'] = [f['id']]
        valid_out['actions'] = []
        invalid_out = json.loads(json.dumps(valid_out, ensure_ascii=False))
        invalid_out['keyQuotes'][0]['quote'] = '这是捏造的不存在原话'

        attempts = []

        def fake_run(command, cwd, prompt, log_path, status_path, status_base, *, append_log=False):
            attempts.append({'append_log': append_log, 'prompt': prompt})
            out_file = folder / 'output.json'
            payload = invalid_out if len(attempts) == 1 else valid_out
            out_file.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
            return 0

        with mock.patch.object(meeting_refiner, '_cli_command', return_value=['echo']), \
             mock.patch.object(meeting_refiner, '_run_cli_attempt', side_effect=fake_run):
            serialized = meeting_refiner.refine_sync(self.p, date, aid, cli='hermes')

        self.assertEqual(len(attempts), 2)
        self.assertFalse(attempts[0]['append_log'])
        self.assertTrue(attempts[1]['append_log'])
        self.assertIn('未通过严格校验', attempts[1]['prompt'])
        self.assertTrue(serialized['refined'])
        self.assertEqual(meeting_refiner.status_view(self.p, date, aid)['state'], 'completed')


if __name__ == '__main__':
    unittest.main()
