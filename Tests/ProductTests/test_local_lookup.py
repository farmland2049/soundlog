import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from soundlog_memory import garmin_events, garmin_health, memory_lookup


class LocalLookupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.notes = Path(self.temp.name) / '笔记'
        self.ledger = self.notes / '工作日结'
        self.ledger.mkdir(parents=True)
        self.db = garmin_health.database(self.notes)
        self.db.parent.mkdir(parents=True)
        with sqlite3.connect(self.db) as connection:
            connection.executescript("""
                CREATE TABLE lifestyle_days(date TEXT PRIMARY KEY);
                CREATE TABLE lifestyle_logs(date TEXT, behaviour_id INTEGER, log_status TEXT, name TEXT);
                CREATE TABLE daily(date TEXT PRIMARY KEY, sleep_s REAL, stress_avg REAL);
                CREATE TABLE activities(activity_id INTEGER PRIMARY KEY,date TEXT, sport TEXT,duration_s REAL);
                INSERT INTO lifestyle_days VALUES ('2026-12-12'),('2026-12-13'),('2026-12-14');
                INSERT INTO lifestyle_logs VALUES ('2026-12-12',38,'YES','Migraines'),
                  ('2026-12-13',38,'NO','Migraines'),('2026-12-15',38,'YES','Migraines');
                INSERT INTO daily VALUES ('2026-12-12',18000,0),('2026-12-14',NULL,50);
                INSERT INTO activities VALUES (1,'2026-12-12','walking',660);
            """)

    def test_compare_keeps_four_log_states_and_sparse_metrics(self):
        with patch.dict('os.environ', {'SOUNDLOG_GARMIN_DB': str(self.db)}):
            result = garmin_events.query(self.notes, {'question': '偏头痛和其他记录的规律',
                                          'from': '2026-12-12', 'to': '2026-12-15'})
        self.assertEqual(result['dates'], ['2026-12-12'])
        self.assertEqual(list(result['counts'].values()), [1, 1, 1, 1])
        self.assertEqual(result['groups'][0]['metrics']['stress_avg'], {'median': 0, 'days': 1})
        self.assertIsNone(result['rows'][2]['metrics']['sleep_s'])
        self.assertEqual(result['rows'][0]['activities'], [{'sport': '步行', 'minutes': 11}])
        self.assertEqual(result['dailyCoverage'], 2)

    def test_question_dates_and_bad_ranges(self):
        today = date(2026, 12, 22)
        self.assertEqual(garmin_events.request_options(
            {'question': '调一下最近半个月的佳明数据，找找哪天记录了头痛'}, today),
            ('migraine', 'find', date(2026, 12, 8), today))
        for question in ('最近0天的头痛', '昨天头痛', '最近半个月 2026-12-12 的头痛'):
            with self.assertRaises(ValueError):
                garmin_events.request_options({'question': question}, today)

    def test_search_returns_bounded_anchors_and_rejects_changed_notes(self):
        word = '模拟归档'
        note = self.ledger / '2026-12-12.md'
        note.write_text(f'---\npermalink: farmers-memory/ledger/day\n---\n# 日结\n{word}验收通过\n')
        (self.ledger / '2026-12-11.md').write_text(word)
        outside = self.notes.parent / '外部.md'
        outside.write_text(word)
        (self.ledger / '2026-12-13.md').symlink_to(outside)
        result = memory_lookup.search(self.notes, {'query': word, 'scope': 'ledger', 'from': '2026-12-12'})
        self.assertEqual(result['total'], 1)
        row = result['matches'][0]
        self.assertEqual(row['locator']['line'], 5)
        self.assertEqual(row['permalink'], 'memory://farmers-memory/ledger/day')
        self.assertIn(word, memory_lookup.open_excerpt(self.notes, row['locator'])['content'])
        for tampered in ({**row['locator'], 'path': '工作日结/../../外部.md'},
                         {**row['locator'], 'path': '工作日结/2026-12-13.md'}):
            with self.assertRaises(ValueError):
                memory_lookup.open_excerpt(self.notes, tampered)
        note.write_text(word + '改动后')
        with self.assertRaises(ValueError):
            memory_lookup.open_excerpt(self.notes, row['locator'])

    def test_model_packet_is_small_and_output_must_cite_a_source(self):
        for day in range(1, 10):
            (self.ledger / f'2026-12-{day:02d}.md').write_text('# 归档\n模拟归档' + '甲' * 2000)
        pipeline = SimpleNamespace(notes=self.notes)
        def generate(_, prompt):
            records = json.loads(prompt.split('\n', 1)[1])['records']
            self.assertEqual(len(records), 6)
            self.assertTrue(all(len(record['excerpt']) <= 150 for record in records))
            return {'sections': [{'text': '归档记录', 'sourceIds': [1]}]}
        result = memory_lookup.explain(pipeline, {'query': '模拟归档'}, generate=generate)
        self.assertEqual(result['sources'][0]['id'], 1)
        with self.assertRaises(RuntimeError):
            memory_lookup.explain(pipeline, {'query': '模拟归档'}, generate=lambda *_:
                                  {'sections': [{'text': '引用不存在', 'sourceIds': [7]}]})
