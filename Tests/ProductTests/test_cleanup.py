import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from soundlog_memory.cleanup import (prune_sound_event_windows, prune_unreferenced_snapshots,
                                     reconcile_pruned_window_records)
from soundlog_memory.evidence import PRUNED_WINDOW_MARKER, read_json, scan_artifacts


class CleanupTests(unittest.TestCase):
    def test_prune_sound_event_windows_keeps_raw_windows_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp) / '运行历史'
            done_dir = runs / '20261110' / 'abc-rec'
            done_dir.mkdir(parents=True)
            (done_dir / 'sound-events.json').write_text('{}', encoding='utf-8')
            (done_dir / 'sound-event-windows.ndjson').write_text('{"w":1}\n', encoding='utf-8')

            res = prune_sound_event_windows(runs)
            self.assertEqual(res['removedCount'], 0)
            self.assertFalse(res['enabled'])
            self.assertTrue((done_dir / 'sound-event-windows.ndjson').exists())

    def test_prune_sound_event_windows_records_hash_before_removal(self):
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp) / '运行历史'
            done_dir = runs / '20261110' / 'abc-rec'
            done_dir.mkdir(parents=True)
            (done_dir / 'sound-events.json').write_text('{}', encoding='utf-8')
            payload = b'{"w":1}\n'
            (done_dir / 'sound-event-windows.ndjson').write_bytes(payload)

            incomplete_dir = runs / '20261111' / 'def-rec'
            incomplete_dir.mkdir(parents=True)
            (incomplete_dir / 'sound-event-windows.ndjson').write_text('{"w":2}\n', encoding='utf-8')

            res = prune_sound_event_windows(runs, enabled=True)
            self.assertEqual(res['removedCount'], 1)
            self.assertEqual(res['recordedCount'], 1)
            self.assertFalse((done_dir / 'sound-event-windows.ndjson').exists())
            self.assertTrue((done_dir / 'sound-events.json').exists())
            self.assertTrue((incomplete_dir / 'sound-event-windows.ndjson').exists())
            record = read_json(done_dir / PRUNED_WINDOW_MARKER)
            self.assertEqual(record['file'], 'sound-event-windows.ndjson')
            self.assertEqual(record['bytes'], len(payload))
            self.assertEqual(len(record['sha256']), 64)

    def test_recorded_hash_keeps_acoustic_snapshot_eligible(self):
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp) / '运行历史'
            run_dir = runs / '20261110' / 'abc-rec'
            run_dir.mkdir(parents=True)
            doc = {'sourceSHA256': 'a' * 64, 'sourcePath': '/audio/20261110080000.mp3',
                   'recordingStartLocal': '2026-11-10T08:00:00', 'events': [],
                   'windowCandidatesFile': 'sound-event-windows.ndjson', 'windowCount': 0}
            (run_dir / 'sound-events.json').write_text(json.dumps(doc), encoding='utf-8')

            _, _, warnings = scan_artifacts(runs)
            self.assertEqual([w['error'] for w in warnings], ['原始声学窗口文件缺失'])

            (run_dir / PRUNED_WINDOW_MARKER).write_text(json.dumps({
                'file': 'sound-event-windows.ndjson', 'sha256': 'b' * 64, 'bytes': 8}), encoding='utf-8')
            _, _, warnings = scan_artifacts(runs)
            self.assertEqual(warnings, [])

    def test_reconcile_records_hash_from_published_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / '每日录音归档'
            runs = root / '运行历史'
            run_dir = runs / '20261110' / 'abc-rec'
            run_dir.mkdir(parents=True)
            day_dir = archive / '2026-11-10'
            day_dir.mkdir(parents=True)
            source = {'artifacts': {'sound-event-windows.ndjson': {
                'path': str(run_dir / 'sound-event-windows.ndjson'), 'sha256': 'c' * 64}}}
            (day_dir / 'x.json').write_text(json.dumps({'sources': {'k': source}}), encoding='utf-8')
            (archive / 'latest.json').write_text(json.dumps(
                {'days': {'2026-11-10': {'path': '2026-11-10/x.json', 'sha256': 'd' * 64}}}), encoding='utf-8')

            self.assertEqual(reconcile_pruned_window_records(archive)['recordedCount'], 1)
            record = read_json(run_dir / PRUNED_WINDOW_MARKER)
            self.assertEqual(record['sha256'], 'c' * 64)
            self.assertEqual(reconcile_pruned_window_records(archive)['recordedCount'], 0)

    def test_prune_unreferenced_snapshots_keeps_latest_and_referenced(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scenes = root / '每日场景-v2'
            delivery = root / '自动交付'
            pipeline_home = root / '自动管线'
            for snap in ('snapshot-aaaa1111', 'snapshot-bbbb2222', 'snapshot-cccc3333', 'snapshot-dddd4444'):
                d = scenes / snap
                d.mkdir(parents=True)
                (d / 'receipt.json').write_text('{"ok":true}', encoding='utf-8')
            (scenes / 'latest.json').write_text(json.dumps({'snapshot': 'snapshot-aaaa1111'}), encoding='utf-8')
            delivery.mkdir(parents=True)
            (delivery / 'catalog.json').write_text(json.dumps({'ref': 'snapshot-bbbb2222'}), encoding='utf-8')
            pipeline_home.mkdir(parents=True)
            (pipeline_home / 'state.json').write_text(json.dumps({'ref': 'snapshot-cccc3333'}), encoding='utf-8')

            res = prune_unreferenced_snapshots(scenes, [delivery, pipeline_home])
            self.assertEqual(res['removed'], ['snapshot-dddd4444'])
            self.assertEqual(res['removedCount'], 1)
            self.assertTrue((scenes / 'snapshot-aaaa1111').exists())
            self.assertTrue((scenes / 'snapshot-bbbb2222').exists())
            self.assertTrue((scenes / 'snapshot-cccc3333').exists())
            self.assertFalse((scenes / 'snapshot-dddd4444').exists())


if __name__ == '__main__':
    unittest.main()
