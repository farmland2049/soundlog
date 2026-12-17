"""Regression coverage for explicit time, confirmation, and recoverable writes."""
import sys
from datetime import date
from pathlib import Path
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from soundlog_memory.fod_calendar import CalendarWorkbench, source_candidates


DAY = '2026-11-26'
CALENDAR = {'id': 'test-calendar-id', 'title': '测试日历'}
WORK_LOG = """1125
- 其他日期的工作不能进来。

1126
- 09:00–10:00 制动专项评审会议
  - 做了什么：评审完毕。
- 整理验证台账
  - 做了什么：归档了台账，聊天记录时间为 10:27。
- 10:30–11:00 校核工作清单

## 待跟进事项
- 15:00–16:00 计划中的活动

1127
- 工作日志的后一日也不能进来。
"""
SOUNDLOG = """## 每日复盘
工作｜09:00–10:00 制动专项评审会议。会议后整理验证记录。
生活｜12:00–13:00 午餐。
## 经历时间线
- 18:40 · 晚上有录音。
"""


class FakeCalendar:
    def __init__(self):
        self.events = []
        self.writes = []
        self.fail = set()
        self.fail_after = set()

    def __call__(self, request):
        if request['op'] == 'calendars':
            return [CALENDAR]
        if request['op'] == 'events':
            return self.events.copy()
        if request['title'] in self.fail:
            raise RuntimeError('模拟不可写')
        for event in self.events:
            if event['marker'] == request['id']:
                return event
        self.writes.append(request['title'])
        event = {key: request[key] for key in ('title', 'start', 'end')}
        event.update(id='saved-' + request['id'], marker=request['id'], allDay=False)
        self.events.append(event)
        if request['title'] in self.fail_after:
            raise RuntimeError('模拟写入成功后读回超时')
        return event


class CalendarTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.notes = root / 'notes'
        self.work_log = root / '坚果云' / '工作管理' / '工作日志'
        self.month = self.work_log / '202611.md'
        self.soundlog = self.notes / 'soundlog' / 'daily' / (DAY + '.md')
        ledger = self.notes / '工作日结' / (DAY + '.md')
        for path, content in ((self.month, WORK_LOG), (self.soundlog, SOUNDLOG),
                              (ledger, '### FarmersMemory 工作日结不应参与生成')):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding='utf-8')
        self.fake = FakeCalendar()
        self.workbench = CalendarWorkbench(self.notes, root / 'state', self.fake, work_log=self.work_log)

    def rows(self):
        return self.workbench.preview(DAY, DAY, compare=True)['days'][0]['items']

    def commit(self, rows):
        selection = {row['id']: row['version'] for row in rows}
        return self.workbench.commit(DAY, DAY, CALENDAR['id'], selection)['results']

    def test_merge_keeps_both_sources_without_invented_or_future_times(self):
        rows = self.rows()
        self.assertEqual(len(rows), 4)
        self.assertEqual([source['kind'] for source in rows[0]['sources']], ['worklog', 'soundlog'])
        self.assertEqual(rows[0]['status'], 'unchecked')
        self.assertEqual(rows[1]['status'], 'draft')
        self.assertEqual(rows[1]['start'], '')
        self.assertFalse(self.workbench.state.exists())
        original = self.workbench.source(DAY, 'worklog')
        self.assertIn('制动专项评审会议', original)
        self.assertNotIn('其他日期', original)
        self.assertNotIn('后一日', original)
        self.assertFalse(any('FarmersMemory' in row['title'] for row in rows))
        with self.assertRaises(ValueError):
            source_candidates(self.notes, '2026-01-01', DAY)
        with self.assertRaises(ValueError):
            self.workbench.source('2026-11-26/../private', 'worklog')
        with self.assertRaises(ValueError):
            self.workbench.source(DAY, '../personal')

    def test_conflicting_times_become_a_draft(self):
        self.soundlog.write_text(SOUNDLOG.replace('09:00–10:00', '09:05–10:00'))
        row = self.rows()[0]
        self.assertTrue(row['timeConflict'])
        self.assertEqual(row['status'], 'draft')

    def test_changed_source_invalidates_approved_version(self):
        self.workbench.target(CALENDAR['id'])
        rows = self.rows()
        self.month.write_text(WORK_LOG.replace('评审完毕。', '评审补充了证据。'))
        with self.assertRaisesRegex(ValueError, '草稿已发生变化'):
            self.commit([rows[0]])
        self.assertEqual(self.fake.writes, [])

    def test_existing_event_and_partial_failure_are_safe_to_retry(self):
        self.workbench.target(CALENDAR['id'])
        rows = self.rows()
        ready = [row for row in rows if row['status'] == 'ready']
        self.fake.fail.add(ready[1]['title'])
        self.assertEqual([row['status'] for row in self.commit(ready)], ['created', 'failed'])
        self.fake.fail.clear()
        self.fake.fail_after.add(ready[1]['title'])
        self.assertEqual([row['status'] for row in self.commit(ready)], ['written', 'failed'])
        self.assertEqual([row['status'] for row in self.commit(ready)], ['written', 'written'])
        self.assertEqual(self.fake.writes, [row['title'] for row in ready])

    def test_manual_time_and_existing_event_block_duplication(self):
        self.workbench.target(CALENDAR['id'])
        draft = next(row for row in self.rows() if row['title'] == '整理验证台账')
        self.workbench.edit(DAY, draft['id'], draft['version'], {
            'title': draft['title'], 'start': '13:00', 'end': '13:30', 'description': '核对台账',
        })
        edited = next(row for row in self.rows() if row['id'] == draft['id'])
        self.assertEqual(edited['status'], 'ready')
        self.fake.events.append({**{key: edited[key] for key in ('title', 'start', 'end')},
                                 'id': 'existing', 'marker': '', 'allDay': False})
        self.assertEqual(self.commit([edited])[0]['status'], 'existing')
        self.assertEqual(self.fake.writes, [])


if __name__ == '__main__':
    unittest.main()
