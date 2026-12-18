import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/'scripts'),str(ROOT/'测试/FOD一期')]
import fod_storage as st
from soundlog_memory import audio_archive
import restore as fixture


class RehearsalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root/'old'
        self.dest = self.root/'new'
        self.source.mkdir()
        self.db = self.source/'wal.db'
        self.output = self.root/'snapshot.db'

    def WAL(self):
        db = sqlite3.connect(self.db)
        self.addCleanup(db.close)
        db.execute('pragma journal_mode=wal')
        db.execute('create table t(x)')
        db.execute('insert into t values (92)')
        db.commit()
        return db

    def test_wal_active_and_closed(self):
        db = self.WAL()
        for active in [True, False]:
            if not active:
                db.close()
                for suffix in ('-wal','-shm'):
                    self.db.with_name('wal.db'+suffix).unlink(missing_ok=True)
            state = st.inventory(self.source)
            out = self.output.with_name(str(active)+'.db')
            st.snapshot(self.db, out)
            self.assertEqual(st.inventory(self.source), state)
            self.assertEqual(list(out.parent.glob(out.name+'-*')), [])
            check = sqlite3.connect(out)
            self.addCleanup(check.close)
            self.assertEqual(check.execute('select x from t').fetchall(), [(92,)])

    def test_change_during_snapshot_stops(self):
        db = self.WAL()
        copy = shutil.copyfile
        def concurrent(src,dst):
            copy(src,dst)
            if src == self.db:
                db.execute('insert into t values (93)')
                db.commit()
        with patch.object(shutil,'copyfile',side_effect=concurrent):
            with self.assertRaises(ValueError):
                st.snapshot(self.db,self.output)
        self.assertFalse(self.output.exists())

    def test_relative_root_maps_registered_paths_only(self):
        for folder in st.REQUIRED[st.SOUND]:
            (self.source/folder).mkdir()
        st.transfer(st.SOUND,self.source,self.root/'bk')
        st.transfer(st.SOUND,self.root/'bk',self.dest,restore=True)
        previous = Path.cwd()
        try:
            os.chdir(self.dest)
            ref = self.source/'录音/a.wav'
            self.assertEqual(st.relocate(st.SOUND,ref,Path('.')),self.dest/'录音/a.wav')
            outside = self.root/'other/a.wav'
            self.assertEqual(st.relocate(st.SOUND,outside,Path('.')),outside)
            (self.dest/'录音/link').symlink_to(self.source)
            for bad in (self.source/'录音/link/a.wav', self.source/'../other'):
                with self.assertRaises(ValueError):
                    st.relocate(st.SOUND,bad,Path('.'))
        finally:
            os.chdir(previous)

    def test_reuse_maps_acoustic_refs_but_rejects_tampering(self):
        for folder in st.REQUIRED[st.SOUND]:
            (self.dest/folder).mkdir(parents=True)
        st.write(self.dest/st.MARK,dict(module=st.SOUND, version=1, id='sample', origins=[str(self.source)]))
        day = '2026-11-27'
        out = self.dest/'产出/每日录音归档'
        path = out/day/'test.json'
        def payload(root):
            artifact = str(root/'产出/运行历史/sample/sound-events.json')
            return dict(date=day, sources={}, acoustics=[dict(reference=dict(artifact=artifact),category='speech')])
        st.write(path,payload(self.source))
        entry = dict(path=str(path.relative_to(out)),sha256=st.sha(path))
        expected = payload(self.dest)
        self.assertTrue(audio_archive.unchanged_after_move(out,entry,expected))
        expected['acoustics'][0]['category']='music'
        self.assertFalse(audio_archive.unchanged_after_move(out,entry,expected))
        st.write(path,expected)
        with self.assertRaisesRegex(ValueError,'归档校验失败'):
            audio_archive.unchanged_after_move(out,entry,expected)

    def test_moved_republish_only_changes_real_edits(self):
        temp = self.root/'seed'
        fixture.seed(temp)
        for folder in ('记忆库','录音','产出'):
            (self.source/folder).mkdir()
        (temp/'audio').rename(self.source/'录音/已归档')
        (temp/'runs').rename(self.source/'产出/运行历史')
        def publish(root):
            return audio_archive.publish(root/'产出/运行历史',root/'录音/已归档',root/'产出/每日录音归档')
        first = publish(self.source)
        backup = st.transfer(st.SOUND,self.source,self.root/'bk')
        st.transfer(st.SOUND,backup,self.dest,restore=True)
        previous = Path.cwd()
        try:
            os.chdir(self.dest)
            self.assertEqual(publish(Path('.')),dict(days=first['days'],updatedDates=[]))
        finally:
            os.chdir(previous)
        self.assertEqual(publish(self.dest),dict(days=first['days'],updatedDates=[]))
        for name in ('raw.json','speaker-aligned-transcript.json'):
            file = self.dest/'产出/运行历史/one'/name
            data = st.read(file)
            data['segments'][0]['text'] = 'changed'
            st.write(file,data)
        self.assertEqual(len(publish(self.dest)['updatedDates']),2)
        self.assertEqual(publish(self.dest)['updatedDates'],[])
        self.assertEqual(publish(self.source)['days'],first['days'])


if __name__ == '__main__':
    unittest.main()
