import gzip
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'scripts'))
from soundlog_memory import audio_archive, cleanup, windows
from soundlog_memory.store import write_json


class WindowStorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.runs = self.root/'runs'
        self.out = self.root/'days'
        self.audio = self.root/'audio'
        self.audio.mkdir()
        original = self.audio/'20261201235950.wav'
        original.touch()
        folder = self.runs/'one'/'sample'
        folder.mkdir(parents=True)
        self.raw = folder/windows.NAME
        self.gz = windows.packed(self.raw)
        self.data = b'{"score":0.8123}\n'*70000
        self.raw.write_bytes(self.data)
        self.sha = hashlib.sha256(self.data).hexdigest()
        src = dict(sourcePath=str(original),sourceSHA256='a'*64,recordingStartLocal='2026-12-01T23:59:50')
        row = dict(startOffsetSeconds=8,endOffsetSeconds=12,text='模拟讨论')
        write_json(folder/'raw.json',dict(src,status='completed_with_text',segments=[row]))
        write_json(folder/'speaker-aligned-transcript.json',dict(src,segments=[dict(row,speakerCandidates=[])]))
        write_json(folder/'speaker-timeline.json',dict(src,segments=[]))
        write_json(folder/'sound-events.json',dict(src,events=[],windowCount=70000,windowCandidatesFile=windows.NAME))
        write_json(folder/'run-manifest.json',dict(inputPath=str(original),sourceSHA256='a'*64,
            audioDurationSeconds=20,modules={name:{'state':'completed'} for name in audio_archive.MODULES},
            artifacts={'sound-event-windows':{'path':windows.NAME,'sha256':self.sha}}))

    def publish(self):
        return audio_archive.publish(self.runs,self.audio,self.out)

    def test_compact_completed_then_restore(self):
        self.assertEqual(windows.compact_completed(self.raw.parent)['state'], 'compacted')
        self.assertFalse(self.raw.exists())
        self.assertEqual(windows.compact_completed(self.raw.parent)['state'], 'unchanged')
        windows.restore(self.raw)
        self.assertEqual(self.raw.read_bytes(), self.data)

    def test_compact_refuses_bad_copy_and_incomplete_run(self):
        self.gz.write_bytes(b'broken')
        with self.assertRaises(ValueError):
            windows.compact_completed(self.raw.parent)
        self.gz.unlink()
        manifest = self.raw.parent/'run-manifest.json'
        doc = json.loads(manifest.read_bytes())
        doc['modules']['soundEvents']['state'] = 'running'
        write_json(manifest, doc)
        with self.assertRaises(ValueError):
            windows.compact_completed(self.raw.parent)
        self.assertEqual(self.raw.read_bytes(), self.data)

    def test_cross_day(self):
        baseline = self.publish()
        self.assertEqual(len(baseline['days']),2)
        self.assertEqual(windows.batch(self.runs,'2026-12-02',True)['created'],0)
        self.assertEqual(windows.batch(self.runs,'2026-12-01',True)['created'],1)
        self.assertEqual(windows.compress(self.raw)['state'],'verified')
        self.assertEqual(cleanup.prune_sound_event_windows(self.runs,enabled=True)['removedCount'],0)
        self.assertEqual(self.raw.read_bytes(),self.data)
        self.raw.rename(self.root/'offline')
        self.assertEqual(cleanup.reconcile_pruned_window_records(self.out)['recordedCount'],0)
        self.assertEqual(self.publish(),dict(days=baseline['days'],updatedDates=[]))
        result = audio_archive.search_utterance_queries(self.out,['模拟讨论'])[0]
        self.assertEqual(len(result['matches'][0]['dates']),2)
        self.assertEqual(audio_archive.artifact_digest(self.raw.parent,windows.NAME),self.sha)

    def test_corrupt_and_mismatched(self):
        self.publish()
        index = (self.out/'latest.json').read_bytes()
        windows.compress(self.raw)
        good = self.gz.read_bytes()
        self.raw.rename(self.root/'offline')
        for bad in [good[:-5],gzip.compress(self.data.replace(b'123',b'124')),b'not gzip']:
            self.gz.write_bytes(bad)
            with self.assertRaises(ValueError):
                self.publish()
            self.assertEqual((self.out/'latest.json').read_bytes(),index)
        (self.root/'offline').rename(self.raw)
        self.assertEqual(self.publish()['updatedDates'],[])
        with self.assertRaises(ValueError):
            windows.compress(self.raw)

    def test_interrupt_and_space(self):
        with patch('soundlog_memory.windows.os.link',side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                windows.compress(self.raw)
        with patch('soundlog_memory.windows.check_space',side_effect=ValueError('空间不足')):
            with self.assertRaisesRegex(ValueError,'空间不足'):
                windows.compress(self.raw)
        self.assertFalse(self.gz.exists())
        self.assertFalse(list(self.raw.parent.glob('.window-*')))
        self.assertEqual(self.raw.read_bytes(),self.data)

    def test_lossless_restore_and_no_overwrite(self):
        windows.compress(self.raw)
        self.raw.rename(self.root/'held')
        original_gz = self.gz.read_bytes()
        self.assertEqual(windows.batch(self.runs,'2026-12-01',recover=True)['restored'],1)
        self.assertEqual(self.raw.read_bytes(),self.data)
        self.assertEqual(windows.restore(self.raw)['state'],'verified')
        self.raw.write_bytes(b'new data')
        with self.assertRaises(ValueError):
            windows.restore(self.raw)
        self.assertEqual(self.raw.read_bytes(),b'new data')
        self.assertEqual(self.gz.read_bytes(),original_gz)

    def test_failed_restore_does_not_publish(self):
        windows.compress(self.raw)
        self.raw.rename(self.root/'held')
        with patch('shutil.disk_usage') as usage:
            usage.return_value.free = 0
            with self.assertRaisesRegex(ValueError,'空间不足'):
                windows.restore(self.raw)
        with patch('soundlog_memory.windows.os.link',side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                windows.restore(self.raw)
        self.gz.write_bytes(self.gz.read_bytes()[:-8])
        with self.assertRaises(ValueError):
            windows.restore(self.raw)
        self.assertFalse(self.raw.exists())
        self.assertFalse(list(self.raw.parent.glob('.window-*')))

    def test_missing_and_historical_marker(self):
        self.raw.rename(self.root/'held')
        with self.assertRaisesRegex(ValueError,'缺失'):
            windows.batch(self.runs)
        write_json(self.raw.with_name('sound-event-windows.pruned.json'),
                   {'file':windows.NAME,'sha256':self.sha})
        stats = windows.batch(self.runs)
        self.assertEqual((stats['files'],stats['previouslyPruned']),(0,1))

    def test_summary_skips_decompression_and_full_check_detects_corruption(self):
        windows.compress(self.raw)
        with patch('gzip.open', side_effect=AssertionError('unexpected decompression')):
            pair = windows.batch(self.runs)
            self.assertEqual(pair['rawBytes'],len(self.data))
            self.assertEqual(pair['gzipBytes'],self.gz.stat().st_size)
            self.assertEqual(pair['verified'],0)
            self.raw.rename(self.root/'held')
            quick = windows.batch(self.runs)
            self.assertEqual(quick['gzipOnlyFiles'],1)
            self.assertEqual(quick['rawBytes'],0)
            self.assertIsNone(quick['originalBytes'])
        full = windows.batch(self.runs,verify_all=True)
        self.assertEqual((full['verified'],full['originalBytes']),(1,len(self.data)))
        self.gz.write_bytes(self.gz.read_bytes()[:-5])
        with self.assertRaises(ValueError):
            windows.batch(self.runs,verify_all=True)

    def test_verify_raw_and_pair(self):
        self.assertEqual(windows.batch(self.runs,verify_all=True)['verified'],1)
        windows.compress(self.raw)
        self.assertEqual(windows.batch(self.runs,verify_all=True)['verified'],1)
        self.raw.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            windows.batch(self.runs,verify_all=True)
        self.gz.rename(self.root/'held')
        with self.assertRaises(ValueError):
            windows.batch(self.runs,verify_all=True)
        with self.assertRaises(ValueError):
            windows.batch(self.runs,'2026-12-01',write=True,verify_all=True)

    def test_links_stop_archive_and_inspection(self):
        windows.compress(self.raw)
        for item in (self.raw,self.gz):
            held = self.root/'held'
            item.rename(held)
            item.symlink_to(held)
            with self.assertRaises(ValueError):
                windows.batch(self.runs)
            with self.assertRaises(ValueError):
                self.publish()
            item.unlink()
            held.rename(item)

    def test_changed_source_never_published(self):
        self.raw.write_bytes(self.data+b'{}\n')
        with self.assertRaises(ValueError):
            windows.compress(self.raw)
        self.assertFalse(self.gz.exists())
        with self.assertRaises(ValueError):
            windows.batch(self.runs,write=True)
