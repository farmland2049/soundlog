"""Snapshot, incremental reuse, cold-audio coverage and restore using disposable disks."""
import os
from pathlib import Path
import sqlite3
from contextlib import closing
import unittest
from unittest.mock import patch

import fod_backup as backup
import fod_cold
import fod_storage as st
import test_cold
from soundlog_memory import cold_media


class BackupTests(unittest.TestCase):
    def setUp(self):
        test_cold.Sandbox.setUp(self)
        supplemental = self.base/'cloud.log'
        supplemental.write_text('synthetic work log')
        adapter = patch.object(backup, 'extra_sources', side_effect=lambda pipeline, category:
                               [(supplemental, 'cloud.log')] if category == 'cloudLog' else [])
        self.addCleanup(adapter.stop)
        adapter.start()

    def test_full_incremental_restore_and_corruption(self):
        cold = self.base/'cold'
        cold.mkdir()
        cold_info = {'mount': str(cold), 'uuid': 'COLD', 'requireEncrypted': False}
        destination = {'mount': str(self.volume), 'uuid': 'BACKUP'}
        resolve = lambda device: Path(device['mount'])
        with patch.object(cold_media,'device',side_effect=resolve), patch.object(
                cold_media,'inspect_external_device',return_value=cold_info), patch.object(
                backup,'physical_disks',side_effect=lambda mount:{'disk1' if mount == cold else 'disk2'}):
            fod_cold.offload(self.root, cold)
            db_path = self.root/'产出/backup-test.sqlite'
            with closing(sqlite3.connect(db_path)) as db:
                db.execute('create table smoke(value)')
                db.execute('insert into smoke values (1)')
                db.commit()
            full = backup.snapshot(self.p, destination, 'full')
            self.assertEqual(full['covered'], 1)
            self.assertTrue(full['separateDisk'])
            self.assertEqual(full['reused'], 0)
            self.assertEqual(full['extras']['cloudLog']['files'], 1)
            with closing(sqlite3.connect(db_path)) as db:
                db.execute('insert into smoke values (2)')
                db.commit()
            incremental = backup.snapshot(self.p, destination, 'incremental')
            self.assertGreater(incremental['reused'], 0)
            self.assertNotEqual(incremental['batch'], full['batch'])
            folder = self.volume/'AIdata/backups'
            first = folder/full['batch']/'soundlog/data/产出/backup-test.sqlite'
            second = folder/incremental['batch']/'soundlog/data/产出/backup-test.sqlite'
            for path, expected in [(first, 1), (second, 2)]:
                with closing(sqlite3.connect(path.as_uri()+'?immutable=1', uri=True)) as db:
                    self.assertEqual(db.execute('select count(*) from smoke').fetchone(), (expected,))
            self.assertFalse(os.path.samefile(first, second))
            result = backup.restore_check(destination, incremental['batch'])
            self.assertEqual(result['coldRestored'], 1)
            self.assertGreaterEqual(result['databases'], 1)
            second.write_bytes(b'corrupt')
            with self.assertRaises(ValueError):
                backup.restore_check(destination, incremental['batch'])
            self.assertTrue(self.original.is_file())

    def test_device_disappears_before_publish(self):
        descriptor = {'mount': str(self.volume), 'uuid': 'removed'}
        with patch.object(cold_media, 'device', side_effect=[self.volume, FileNotFoundError()]):
            with self.assertRaises(FileNotFoundError):
                backup.snapshot(self.p, descriptor, 'full')
        self.assertEqual(list((self.volume/'AIdata/backups').iterdir()), [])

    def test_missing_cold_files_are_explicit_and_queue_reports_failure(self):
        descriptor = {'mount': str(self.volume), 'uuid': 'cold'}
        with patch.object(cold_media,'inspect_external_device',return_value=descriptor), patch.object(
                cold_media,'device',return_value=self.volume):
            fod_cold.offload(self.root, self.volume)
        target = self.base/'backup'
        target.mkdir()
        device = {'mount':str(target), 'uuid':'backup'}
        start = lambda job: job()
        with patch.object(backup,'devices',return_value=[device]), patch.object(
                cold_media,'device',side_effect=lambda d: target if d == device else
                (_ for _ in ()).throw(FileNotFoundError())):
            row = backup.start(self.p,{'action':'full', **device}, start)
            self.assertEqual(row['state'], 'partial')
            self.assertEqual((row['result']['covered'], row['result']['missing']), (0, 1))
            row = backup.start(self.p,{'action':'sync'}, start)
            self.assertEqual(row['state'], 'failed')
            self.assertEqual(len(backup.view(self.p)['runs']), 2)
