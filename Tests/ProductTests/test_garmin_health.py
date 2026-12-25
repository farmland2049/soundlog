import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from soundlog_memory import garmin_health


class GarminHealthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.notes = Path(self.temp.name) / 'notes'
        self.path = garmin_health.database(self.notes)
        self.path.parent.mkdir(parents=True)
        with sqlite3.connect(self.path) as conn:
            conn.execute('CREATE TABLE daily(date TEXT, ' + ', '.join(garmin_health.METRICS) + ')')
            conn.execute('CREATE TABLE activities(date TEXT, duration_s INTEGER)')
            conn.executemany('INSERT INTO daily(date,sleep_s,resting_hr,hrv_last_night,steps) VALUES(?,?,?,?,?)', [
                ('2026-12-01', 36000, 80, 80, 1),
                ('2026-12-07', 21600, 60, 30, 1000),
                ('2026-12-09', 25200, 62, 40, 2000),
                ('2026-12-12', 28800, 64, 50, 3000),
                ('2026-12-14', 18000, 66, 0, 0),
                ('2026-12-15', 36000, 80, 80, 1),
            ])
            conn.executemany('INSERT INTO activities VALUES(?,?)', [('2026-12-14', 600), ('2026-12-14', 900)])

    def test_date_alignment_and_baselines(self):
        data = garmin_health.read(self.notes, '2026-12-14')
        self.assertEqual(data['state'], 'available')
        self.assertEqual(list(data['days']), ['2026-12-14'])
        day = data['days']['2026-12-14']
        self.assertEqual({r['label']: r['delta'] for r in day['comparisons']}, {'睡眠': 180, '静息心率': 4})
        self.assertIn({'label': '步数', 'value': 0, 'unit': '步'}, day['metrics'])
        self.assertEqual((day['activityCount'], day['activityMinutes']), (2, 25))
        self.assertIn({'label': '睡眠', 'value': 600, 'unit': '分钟'}, day['metrics'])
        previous = garmin_health.read(self.notes, '2026-12-13')['days']['2026-12-13']
        self.assertEqual(previous['metrics'], [{'label': '睡眠', 'value': 300, 'unit': '分钟'}])
        latest = garmin_health.read(self.notes, '2026-12-15')['days']['2026-12-15']
        self.assertNotIn('睡眠', [metric['label'] for metric in latest['metrics']])

    def test_missing_and_unreadable(self):
        with patch.dict('os.environ', {'SOUNDLOG_GARMIN_DB': str(self.path.with_name('absent.db'))}):
            self.assertEqual(garmin_health.read(self.notes)['state'], 'missing')
        with patch.object(garmin_health, '_query', side_effect=sqlite3.OperationalError):
            self.assertEqual(garmin_health.read(self.notes)['state'], 'unreadable')

    def test_no_baseline_with_insufficient_history(self):
        day = garmin_health.read(self.notes, '2026-12-09')['days']['2026-12-09']
        self.assertEqual(day['comparisons'], [])

    def test_sleep_stage_durations_use_reported_light_and_awake(self):
        with sqlite3.connect(self.path) as conn:
            for col in ('deep_s', 'rem_s', 'awake_s', 'raw'):
                conn.execute(f'ALTER TABLE daily ADD COLUMN {col}')
            payload = {'sleep': {'dailySleepDTO': {'lightSleepSeconds': 10000,
                       'unmeasurableSleepSeconds': 30}}, 'private': 'not exported'}
            conn.execute('UPDATE daily SET deep_s=?,rem_s=?,awake_s=?,raw=? WHERE date=?',
                         (3600, 4400, 600, json.dumps(payload), '2026-12-15'))
        result = garmin_health.read(self.notes, '2026-12-14')
        stages = result['days']['2026-12-14']['sleepStages']
        self.assertEqual({s['id']: s['seconds'] for s in stages['stages']},
                         {'deep': 3600, 'light': 10000, 'rem': 4400, 'awake': 600})
        self.assertEqual(stages['totalSeconds'], 18600)
        self.assertEqual(stages['unmeasurableSeconds'], 30)
        self.assertNotIn('not exported', json.dumps(result))

    def test_stage_missing_is_not_zero_and_malformed_raw_is_harmless(self):
        with sqlite3.connect(self.path) as conn:
            for col in ('deep_s', 'rem_s', 'awake_s', 'raw'):
                conn.execute(f'ALTER TABLE daily ADD COLUMN {col}')
            conn.execute('UPDATE daily SET deep_s=0, rem_s=360, awake_s=0,raw=? WHERE date=?',
                         ('invalid json', '2026-12-15'))
        result = garmin_health.read(self.notes, '2026-12-14')
        stages = result['days']['2026-12-14']['sleepStages']
        self.assertEqual([s['seconds'] for s in stages['stages']], [0, None, 360, 0])
        self.assertIsNone(stages['totalSeconds'])
        self.assertEqual(result['state'], 'available')

    def test_legacy_schema_without_stages_keeps_metrics(self):
        day = garmin_health.read(self.notes, '2026-12-14')['days']['2026-12-14']
        self.assertIsNone(day['sleepStages'])
        self.assertTrue(day['metrics'])
