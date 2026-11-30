import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from soundlog_memory.cleanup import prune_sound_event_windows, prune_unreferenced_snapshots


class CleanupTests(unittest.TestCase):
    def test_prune_sound_event_windows_only_removes_when_summary_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp) / '运行历史'
            done_dir = runs / '20261110' / 'abc-rec'
            done_dir.mkdir(parents=True)
            (done_dir / 'sound-events.json').write_text('{}', encoding='utf-8')
            (done_dir / 'sound-event-windows.ndjson').write_text('{"w":1}\n', encoding='utf-8')

            incomplete_dir = runs / '20261111' / 'def-rec'
            incomplete_dir.mkdir(parents=True)
            (incomplete_dir / 'sound-event-windows.ndjson').write_text('{"w":2}\n', encoding='utf-8')

            res = prune_sound_event_windows(runs)
            self.assertEqual(res['removedCount'], 1)
            self.assertFalse((done_dir / 'sound-event-windows.ndjson').exists())
            self.assertTrue((done_dir / 'sound-events.json').exists())
            self.assertTrue((incomplete_dir / 'sound-event-windows.ndjson').exists())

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
