"""Fault injection inside one temporary directory only. No real device adapter."""
from datetime import date
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from test_followup import seed, approve, DAY, WORD
import fod_cold as cold
import fod_search
import fod_storage as st
from soundlog_memory import audio_access, audio_archive, windows
from soundlog_memory.store import write_json

TODAY = date(2027,3,1)


class Sandbox(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        env = patch.dict(os.environ, {'HOME':str(self.base),'SOUNDLOG_BASIC_MEMORY_NOTES':''})
        env.start()
        self.addCleanup(env.stop)
        self.p, _, _, _, _, self.selections = seed(self.base)
        self.root = self.p.root
        self.original = self.root/'录音/已归档/20261127120000.wav'
        self.sha = st.sha(self.original)
        self.run = self.root/'产出/运行历史/sample'
        self.run.mkdir(parents=True)
        self.raw = self.run/windows.NAME
        self.raw.write_bytes(b'{}\n')
        self.manifest = self.run/'run-manifest.json'
        meta = dict(inputPath=str(self.original), sourceSHA256=self.sha, audioDurationSeconds=3,
                    artifacts={'sound-event-windows':{'path':windows.NAME,'sha256':st.sha(self.raw)}},
                    modules={name:{'state':'completed'} for name in audio_archive.MODULES})
        write_json(self.manifest,meta)
        write_json(self.run/'sound-events.json',dict(windowCandidatesFile=windows.NAME,windowCount=1))
        index = self.p.audio_archive/'latest.json'
        days = st.read(index)['days']
        doc = self.p.audio_archive/days[DAY]['path']
        package = st.read(doc)
        package['sources'][self.sha]['artifacts'] = {
            f.name:{'path':str(f),'sha256':st.sha(f)} for f in [self.manifest,self.raw]}
        write_json(doc,package)
        days[DAY]['sha256'] = st.sha(doc)
        write_json(index,{'days':days})
        write_json(self.p.home/'state.json',{'state':'idle'})
        write_json(self.p.home/'audio-state.json',{'state':'idle','complete':True})
        self.volume = self.base/'disk'
        self.volume.mkdir()
        self.marker = self.volume/'test-id'
        self.marker.write_text('device-A')
        self.receipt = self.base/'copy.json'

    def stage(self, interrupt=None):
        # Restricted to a generated fixture. There is no user-supplied target.
        def verify_mount():
            if self.volume.resolve()!=self.volume or self.marker.is_symlink() or self.marker.read_text()!='device-A':
                raise ValueError('错盘')

        verify_mount()
        groups, _ = cold.candidates(self.root,TODAY)
        if not groups:
            raise ValueError('没有已核实的候选')
        expected = [item for _, group in groups for item in group]
        st.check_space(self.volume,[(item['path'],item['kind']) for item in expected])
        for item in expected:
            source = item['path']
            dst = self.volume/item['sha256']
            if dst.is_symlink():
                raise ValueError('拒绝链接')
            if not dst.exists():
                with tempfile.NamedTemporaryFile(dir=self.volume,delete=False) as temp:
                    with source.open('rb') as stream:
                        shutil.copyfileobj(stream,temp)
                    temp.flush()
                    os.fsync(temp.fileno())
                if interrupt:
                    interrupt()
                verify_mount()
                if st.sha(Path(temp.name))!=item['sha256'] or st.sha(source)!=item['sha256']:
                    raise ValueError('复制期间内容变化')
                os.link(temp.name,dst)
                Path(temp.name).unlink()
        verify_mount()
        for item in expected:
            if st.sha(self.volume/item['sha256'])!=item['sha256'] or st.sha(item['path'])!=item['sha256']:
                raise ValueError('副本或原件变化')
        st.write(self.receipt,{'id':'device-A','verified':[item['sha256'] for item in expected]})

    def test_cutoff_holds_and_incomplete(self):
        self.assertEqual(cold.cutoff(TODAY),date(2026,12,1))
        plan = cold.preview(self.root,TODAY)
        self.assertEqual([r['kind'] for r in plan['items']],['audio','windows'])
        self.assertNotIn(str(self.root),json.dumps(plan))
        self.assertEqual(plan['releasedBytes'],0)
        self.assertFalse(cold.preview(self.root,date(2027,2,1))['items'])
        for hold in [DAY,self.sha]:
            self.assertFalse(cold.preview(self.root,TODAY,[hold])['items'])
        write_json(self.p.home/'state.json',{'state':'awaiting_agent'})
        with self.assertRaises(ValueError):
            cold.preview(self.root,TODAY)

    def test_cross_month_and_links(self):
        index = self.p.audio_archive/'latest.json'
        days = st.read(index)['days']
        file = self.p.audio_archive/days[DAY]['path']
        package = st.read(file)
        source = package['sources'][self.sha]
        from datetime import datetime
        with self.assertRaises(ValueError):
            cold.verified_group(self.root, {**source,'end':'2026-12-01T00:00:02'},
                                self.sha,datetime.fromisoformat(source['start']),TODAY)
        moved = self.original.rename(self.base/'original')
        self.original.symlink_to(moved)
        self.assertFalse(cold.preview(self.root,TODAY)['items'])

    def test_wrong_device_and_low_space(self):
        self.marker.write_text('device-B')
        with self.assertRaisesRegex(ValueError,'错盘'):
            self.stage()
        self.marker.write_text('device-A')
        with patch('fod_storage.shutil.disk_usage',return_value=SimpleNamespace(free=1)):
            with self.assertRaisesRegex(ValueError,'空间不足'):
                self.stage()
        self.assertFalse(self.receipt.exists())
        self.assertEqual(st.sha(self.original),self.sha)

    def test_disconnect_and_restart(self):
        with self.assertRaises(OSError):
            self.stage(lambda:self.volume.rename(self.base/'detached'))
        self.assertFalse(self.receipt.exists())
        self.assertFalse(self.volume.exists())
        (self.base/'detached').rename(self.volume)
        self.stage()
        before = set(self.volume.iterdir())
        self.stage()
        self.assertEqual(before,set(self.volume.iterdir()))
        self.assertEqual(len(st.read(self.receipt)['verified']),2)
        self.assertEqual(st.sha(self.original),self.sha)

    def test_partial_and_corruption(self):
        def stop():
            raise InterruptedError()
        with self.assertRaises(InterruptedError):
            self.stage(stop)
        self.assertFalse(self.receipt.exists())
        (self.volume/self.sha).write_bytes(b'bad')
        with self.assertRaises(ValueError):
            self.stage()
        self.assertFalse(self.receipt.exists())
        self.assertEqual(st.sha(self.original),self.sha)

    def test_changed_source(self):
        with self.assertRaisesRegex(ValueError,'内容变化'):
            self.stage(lambda:self.original.write_bytes(b'changed'))
        self.assertFalse(self.receipt.exists())

    def test_offline_search_and_verified_reconnect(self):
        approve(self.p,self.selections)
        self.stage()
        self.original.rename(self.base/'kept')
        self.volume.rename(self.base/'offline')
        result = fod_search.search(self.p,{'query':WORD})
        self.assertEqual([len(g['hits']) for g in result['groups']],[1,1,1])
        evidence = self.selections[0]['evidence']
        with self.assertRaises(ValueError):
            audio_access.open_verified(self.root,evidence)
        (self.base/'offline').rename(self.volume)
        shutil.copyfile(self.volume/self.sha,self.original)
        stream, row, _ = audio_access.open_verified(self.root,evidence)
        with stream:
            self.assertEqual(stream.read(),b'synthetic')
            self.assertEqual(row['id'],evidence)

    def test_auto_sync_keeps_local_and_audit_counts(self):
        dev = {'mount': str(self.volume), 'uuid': 'mock'}
        with patch.object(cold.cold_media, 'inspect_external_device', return_value=dev), patch.object(
                cold.cold_media, 'device', return_value=self.volume):
            cold.offload(self.root, self.volume, holds=[self.sha])
            self.assertEqual(cold.audit(self.root)['localUnregistered'], 1)
            self.assertEqual(cold.auto_sync(self.root)['pruned'], 0)
            self.assertTrue(self.original.is_file())
            self.assertEqual(cold.audit(self.root)['alsoLocal'], 1)
            self.assertEqual(cold.auto_sync(self.root)['status'], 'current')
            self.original.unlink()
            self.assertEqual(cold.audit(self.root)['noLocalMatch'], 1)

    def test_yesterday_reminder(self):
        from datetime import datetime
        import fod_overview
        at = datetime.fromisoformat('2026-11-28T10:01:00+08:00')
        status = lambda: fod_overview.yesterday_status(self.p, at)
        with patch('fod_app_publish.verified', return_value=False):
            self.assertEqual(fod_overview.yesterday_status(self.p, at.replace(hour=9))['state'], 'waiting')
            self.assertTrue(status()['canRetry'])
            write_json(self.p.home/'daily-runs/2026-11-26.json', {'date':'2026-11-26','state':'published'})
            self.assertEqual(status()['state'], 'missing')
            write_json(self.p.home/'daily-queue.json', {'items':[{'date':DAY,'status':'queued'}]})
            self.assertFalse(status()['canRetry'])
            write_json(self.p.home/'daily-queue.json', {'items':[]})
            write_json(self.p.home/'daily-runs'/f'{DAY}.json', {'date':DAY,'state':'published','trigger':'manual'})
            self.assertEqual(status()['state'], 'unverified')
        with patch('fod_app_publish.verified', return_value=True):
            self.assertEqual(status()['trigger'], 'manual')
            self.assertFalse(status()['canRetry'])

    def test_offload_unencrypted_custom_subdir_and_auto_sync(self):
        from soundlog_memory import cold_media
        approve(self.p, self.selections)
        dev_info = {'mount': str(self.volume), 'uuid': 'UUID-UNENC', 'requireEncrypted': False}
        with patch.object(cold_media, 'inspect_external_device', return_value=dev_info), \
             patch.object(cold_media, 'device', return_value=self.volume):
            res = cold.offload(
                self.root, self.volume,
                subdir='AIdata/cold/audio',
                allow_unencrypted=True,
                all_processed=True,
                prune_local=True,
                auto_offload=True,
            )
            self.assertEqual(res['copied'], 1)
            self.assertEqual(res['pruned'], 1)
            self.assertFalse(self.original.exists())
            self.assertTrue((self.volume / 'AIdata/cold/audio/2026-11/20261127120000.wav').is_file())
            evidence = self.selections[0]['evidence']
            stream, row, _ = audio_access.open_verified(self.root, evidence)
            with stream:
                self.assertEqual(stream.read(), b'synthetic')
                self.assertEqual(row['id'], evidence)
        # Offline playback fails cleanly, search still works
        with patch.object(cold_media, 'device', side_effect=FileNotFoundError):
            with self.assertRaises(ValueError):
                audio_access.open_verified(self.root, self.selections[0]['evidence'])
            self.assertEqual(cold.auto_sync(self.root)['status'], 'offline')
            result = fod_search.search(self.p, {'query': WORD})
            self.assertEqual([len(g['hits']) for g in result['groups']], [1, 1, 1])


if __name__=='__main__':
    unittest.main()
