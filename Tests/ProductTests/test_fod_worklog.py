"""Regressions for the reviewed import to monthly Markdown work logs."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'scripts'))
from soundlog_memory.fod_worklog import WorkLogWorkbench
from soundlog_memory.evidence import digest
import json


class WorkLogTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.notes = root/'notes'
        self.folder = root/'工作日志'
        self.folder.mkdir()
        self.dest = self.folder/'202611.md'
        self.original = '1125\n\n- 留着前一天的笔记。\n\n1127\n\n- 留着后一日的笔记。\n'
        self.dest.write_text(self.original)
        ledger = self.notes/'工作日结'/'2026-11-26.md'
        ledger.parent.mkdir(parents=True)
        ledger.write_text('''## 多端统一归档

<!-- entry:Codex:sample:start -->
### 整理试验数据清单
- 做了什么：完成三组试验的归档。
<!-- entry:Codex:sample:end -->

## 待跟进事项
### 下周再检查的内容
''')
        soundlog = self.notes/'soundlog'/'daily'/'2026-11-26.md'
        soundlog.parent.mkdir(parents=True)
        soundlog.write_text('工作｜整理试验数据清单。\n生活｜散步。')
        self.wb = WorkLogWorkbench(self.notes,root,self.folder)

    def preview(self):
        return self.wb.preview('2026-11-26','2026-11-26')['days'][0]

    def selection(self):
        return {item['id']:{'version':item['version'], 'text':item['text']}
                for item in self.preview()['items'] if item['status']=='ready'}

    def commit(self, selection):
        return self.wb.commit('2026-11-26','2026-11-26',selection)['results']

    def test_preview_and_untimed_write_are_idempotent(self):
        day = self.preview()
        self.assertEqual(len(day['items']),1)
        self.assertEqual([s['kind'] for s in day['items'][0]['sources']],['ledger','soundlog'])
        self.assertEqual(self.dest.read_text(),self.original)
        selection=self.selection()
        self.assertEqual(self.commit(selection)[0]['status'],'written')
        actual=self.dest.read_text()
        self.assertLess(actual.index('1125'),actual.index('1126'))
        self.assertLess(actual.index('1126'),actual.index('1127'))
        self.assertIn('完成三组试验的归档',actual)
        self.assertIn('留着后一日的笔记',actual)
        self.assertEqual(self.commit(selection)[0]['status'],'skipped')
        self.assertEqual(self.dest.read_text(),actual)

    def test_refuses_to_overwrite_external_edit(self):
        selection=self.selection()
        self.dest.write_text(self.original+'- 外部新增。\n')
        with self.assertRaisesRegex(ValueError,'发生变化'):
            self.commit(selection)
        self.assertTrue(self.dest.read_text().endswith('- 外部新增。\n'))

    def test_detects_existing_manual_entry(self):
        self.dest.write_text('1126\n\n- 整理试验数据清单：原来已记。\n')
        self.assertEqual(self.preview()['items'][0]['status'],'existing')

    def test_writes_to_existing_day_and_keeps_crlf(self):
        original='# 2026-11-26\r\n\r\n- 已有事项\r\n\r\n# 2026-11-27\r\n\r\n- 明日条目\r\n'
        self.dest.write_bytes(original.encode())
        selection=self.selection()
        self.assertEqual(self.commit(selection)[0]['status'],'written')
        actual=self.dest.read_bytes().decode()
        self.assertNotIn('\n',actual.replace('\r\n',''))
        self.assertLess(actual.index('已有事项'),actual.index('整理试验数据清单'))
        self.assertLess(actual.index('整理试验数据清单'),actual.index('# 2026-11-27'))

    def test_automatic_backfill_requires_a_matching_original(self):
        self.assertEqual(self.wb.execute('2026-11-26','2026-11-26')['results'],[])
        self.assertEqual(self.dest.read_text(),self.original)
        vault=self.folder.parent
        evidence=vault/'试验归档.md'
        evidence.write_text('''# 原始归档

整理试验数据清单，完成三组不同气隙工况的测量归档，并核对高温样本仅缺一条记录。
''')
        ledger=self.notes/'工作日结'/'2026-11-26.md'
        old=ledger.read_text()
        ledger.write_text(old.replace('- 做了什么：完成三组试验的归档。',
                                      '- 做了什么：完成三组试验的归档。\n- 原件：`试验归档.md`'))
        self.assertEqual(self.wb.execute('2026-11-26','2026-11-26')['results'][0]['status'],'written')
        self.assertIn('测量归档，并核对高温样本仅缺一条记录',self.dest.read_text())
        self.assertEqual(self.wb.execute('2026-11-26','2026-11-26')['results'],[])

    def test_monthly_editor_rejects_an_outdated_save(self):
        self.assertEqual(self.wb.months(),['202611'])
        opened=self.wb.read_month('202611')
        self.assertEqual(opened['text'],self.original)
        updated=self.wb.save_month('202611',opened['version'],opened['text']+'- 手工编辑。\n')
        self.assertIn('手工编辑',updated['text'])
        with self.assertRaisesRegex(ValueError,'外部变更'):
            self.wb.save_month('202611',opened['version'],'过期文本')
        self.assertIn('手工编辑',self.dest.read_text())
        with self.assertRaises(ValueError):
            self.wb.read_month('../202611')

    def test_soundlog_requires_a_locatable_transcript_excerpt(self):
        day='2026-11-26'
        identifier='ev-'+'a'*24
        note=self.notes/'soundlog'/'daily'/(day+'.md')
        note.write_text('工作｜校核制动卡钳安装孔的装配尺寸。\n\n## 经历时间线\n- 校核安装孔（`'+identifier+'`）')
        archive=self.notes/'soundlog'/'sources'/(day+'.json')
        archive.parent.mkdir()
        payload={'schemaVersion':1,'date':day,'utterances':[{'id':identifier,'text':
                 '我们校核了制动卡钳安装孔的装配尺寸，发现两处边距需要继续检查才能确认。'}]}
        archive.write_text(json.dumps({**payload,'fingerprint':'invalid'}))
        self.assertEqual(self.wb.execute(day,day)['results'],[])
        archive.write_text(json.dumps({**payload,'fingerprint':digest(payload)}))
        self.assertEqual(self.wb.execute(day,day)['results'][0]['status'],'written')
        self.assertIn('录音讨论原话',self.dest.read_text())
        self.assertIn('需要继续检查才能确认',self.dest.read_text())
