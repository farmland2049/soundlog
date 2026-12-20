"""Synthetic recovery tests. All settings and sample data live under TemporaryDirectory."""
import json
import os
import plistlib
from types import SimpleNamespace
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[2]
FM = BASE.parents[1]/'05-日常工具/farmersmemory/运行环境/统一归档中心'
FK = BASE.parent/'farmland/program'
sys.path[:0] = [str(BASE/'scripts'), str(BASE/'测试/FOD一期')]
import fod_storage as st
import soundlog_daily_runner as runner
from soundlog_memory.audio_access import open_verified
from soundlog_memory.basic_memory_daily import sync_sources
from soundlog_memory.pipeline import Pipeline
from soundlog_daily_runner import source_changes, check_work_log, digest
import restore as fixture


class StorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        home = patch.dict(os.environ, HOME=str(self.tmp), PYTHONDONTWRITEBYTECODE='1')
        home.start()
        self.addCleanup(home.stop)
        self.sound = self.tmp/'code/soundlog'
        self.memory = self.tmp/'code/farmersmemory'
        self.knowledge = self.tmp/'code/farmland/knowledge'
        self.tools = {}
        for src, target, key in [(BASE/'scripts',self.sound/'scripts',st.SOUND),
                                 (FM,self.memory/'运行环境/统一归档中心',st.MEMORY),
                                 (FK,self.knowledge.parent/'program',st.FARM)]:
            target.mkdir(parents=True)
            tool = target/'fod_storage.py'
            shutil.copyfile(src/tool.name, tool)
            self.assertEqual(tool.read_bytes(), Path(st.__file__).read_bytes())
            self.tools[key] = tool
        for folder in (self.sound/'录音',self.sound/'产出',self.sound/'记忆库',
                       self.memory/'笔记',self.knowledge/'wiki',self.knowledge/'raw_text'):
            folder.mkdir(parents=True)
        st.write(self.knowledge/'config/registry.json', {'sources': []})
        st.write(self.memory/'运行环境/配置/config.json',
                 {'projects': {'farmers-memory': {'path': str(self.memory/'笔记')}}})

    def cli(self, module, *args, fail=False):
        result = subprocess.run([sys.executable,'-B',self.tools[module],*args],
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode != 0,fail,result.stderr)
        return result.stdout.strip()

    def switch(self, key):
        backup = self.tmp/(key+' backup')
        dest = self.tmp/(key+' 数据')
        self.cli(key,'backup',backup)
        self.cli(key,'restore',backup,dest)
        self.cli(key,'check',dest)
        self.cli(key,'select',dest)
        self.assertEqual(self.cli(key,'show'), str(dest))
        return dest

    def test_offline_and_identity(self):
        chosen = self.switch(st.FARM)
        old = chosen.rename(self.tmp/'moved')
        self.cli(st.FARM,'show',fail=True)
        self.assertFalse(chosen.exists())
        self.cli(st.MEMORY,'select',old,fail=True)
        self.cli(st.FARM,'select',old)
        self.assertEqual(self.cli(st.SOUND,'show'),str(self.sound))
        self.cli(st.FARM,'default')
        self.assertEqual(self.cli(st.FARM,'show'),str(self.knowledge))
        self.assertTrue(old.is_dir())

    def test_backup_failure(self):
        bk = self.tmp/'backup'
        dest = self.tmp/'restore'
        self.cli(st.SOUND,'backup',self.sound/'产出/test',fail=True)
        self.cli(st.SOUND,'backup',bk)
        self.cli(st.SOUND,'restore',bk,self.memory,fail=True)
        (bk/'data/录音/tamper').write_text('oops')
        self.cli(st.SOUND,'restore',bk,dest,fail=True)
        self.assertFalse(dest.exists())
        (self.sound/'录音/link').symlink_to(self.memory)
        self.cli(st.SOUND,'backup',dest,fail=True)
        self.assertFalse(dest.exists())

    def test_sqlite_and_independent_modules(self):
        db = self.memory/'运行环境/配置/memory.db'
        conn = sqlite3.connect(db)
        self.addCleanup(conn.close)
        conn.execute('pragma journal_mode=wal')
        conn.execute('create table sample(v)')
        conn.execute('create table project(name,path)')
        conn.execute("insert into project values ('farmers-memory','old')")
        conn.execute("insert into sample values ('restored')")
        conn.commit()
        dest = self.switch(st.MEMORY)
        copy = sqlite3.connect(dest/db.relative_to(self.memory))
        self.addCleanup(copy.close)
        self.assertEqual(copy.execute('select v from sample').fetchone(), ('restored',))
        self.assertEqual(copy.execute('select path from project').fetchone()[0], str(dest/'笔记'))
        self.assertEqual(conn.execute('select path from project').fetchone()[0], 'old')
        config = st.read(dest/'运行环境/配置/config.json')
        self.assertEqual(config['projects']['farmers-memory']['path'],str(dest/'笔记'))
        out = subprocess.check_output([sys.executable,'-B','-c',
              "import config_store,memory_writer; print(config_store.BASIC_MEMORY_ROOT,memory_writer.NOTES_DIR)"],
              cwd=FM,text=True)
        self.assertEqual(out.strip(), f"{dest} {dest}/笔记")
        (self.knowledge/'wiki/item.md').write_text('newlocation')
        target = self.switch(st.FARM)
        (target/'wiki/item.md').write_text('relocatedtoken')
        result = subprocess.check_output([sys.executable,'-B',FK/'kwsearch.py','relocatedtoken','--wiki'],text=True)
        self.assertIn('item.md',result)
        self.assertEqual(st.selected(st.MEMORY,None),dest)

    def test_cross_day_rename_and_collision(self):
        seed = self.tmp/'seed'
        fixture.seed(seed)
        audio = self.sound/'录音/已归档'
        runs = self.sound/'产出/运行历史'
        (seed/'audio').rename(audio)
        (seed/'runs').rename(runs)
        output = self.sound/'产出/每日录音归档'
        idx = fixture.publish(runs,audio,output)
        sync_sources(self.memory/'笔记',output,idx['days'])
        package = st.read(output/idx['days'][fixture.DAY]['path'])
        ident = package['utterances'][0]['id']
        dest = self.switch(st.SOUND)
        memory = self.switch(st.MEMORY)
        renamed = dest.rename(self.tmp/'again')
        self.cli(st.SOUND,'select',renamed)
        pipeline = Pipeline(BASE)
        self.assertEqual((pipeline.root,pipeline.notes),(renamed,memory/'笔记'))
        self.assertEqual(pipeline.code,BASE)
        old = next(audio.glob('*wav'))
        new = st.relocate(st.SOUND,old,renamed)
        old.write_bytes(b'wrong')
        for day in idx['days']:
            result = subprocess.check_output([sys.executable,'-B',BASE/'scripts/soundlog_daily_record.py',
                      '--date',day,'--evidence',ident],text=True)
            self.assertEqual(json.loads(result)['audio'],str(new))
        stream,row,_ = open_verified(renamed,ident)
        stream.close()
        self.assertEqual((row['startOffsetSeconds'],row['endOffsetSeconds']),(8,12))
        new.write_bytes(b'wrong')
        with self.assertRaises(ValueError):
            open_verified(renamed,ident)
        renamed.rename(self.tmp/'offline')
        with self.assertRaises(ValueError):
            Pipeline(BASE)
        self.assertFalse(renamed.exists())

    def test_space_before_backup_restore_and_switch(self):
        backup = self.tmp/'backup'
        dest = self.tmp/'restore'
        low = SimpleNamespace(free=st.RESERVE-1)
        with patch.object(shutil,'disk_usage', return_value=low):
            with self.assertRaisesRegex(ValueError,'空间不足'):
                st.transfer(st.SOUND,self.sound,backup)
        self.assertFalse(backup.exists())
        st.transfer(st.SOUND,self.sound,backup)
        with patch.object(shutil,'disk_usage', return_value=low):
            with self.assertRaisesRegex(ValueError,'空间不足'):
                st.transfer(st.SOUND,backup,dest,restore=True)
        self.assertFalse(dest.exists())
        st.transfer(st.SOUND,backup,dest,restore=True)
        with patch.object(shutil,'disk_usage', return_value=low), patch.object(sys,'argv',['tool','select',str(dest)]):
            with self.assertRaisesRegex(ValueError,'空间不足'):
                st.main()
        self.assertFalse(st.settings(st.SOUND).exists())

    def test_memory_unavailable(self):
        dest = self.switch(st.MEMORY)
        self.switch(st.SOUND)
        p = Pipeline(BASE)
        dest.rename(self.tmp/'unmounted')
        for candidate in (p, Pipeline(BASE)):
            self.assertEqual(source_changes(candidate,[fixture.DAY])[fixture.DAY]['reason'],
                             'memory_unavailable')
        self.assertFalse(dest.exists())

    def test_log_paths_update_without_schedule_change(self):
        p = Pipeline(self.sound,self.memory/'笔记')
        path = runner._agent_file()
        path.parent.mkdir(parents=True,exist_ok=True)
        with patch.object(runner,'_job',return_value=SimpleNamespace(
                returncode=113, stdout='', stderr=f'Could not find service "{runner.LABEL}"')), \
             patch.object(runner,'_launchctl') as launch, patch.object(runner,'is_running',return_value=False), \
             patch.object(runner,'schedule_view',return_value={}):
            runner.save_schedule(p,enabled=False,time='04:00',cli='hermes',work_log=self.tmp)
            old = plistlib.loads(path.read_bytes())
            old['StandardErrorPath'] = '/obsolete'
            path.write_bytes(plistlib.dumps(old))
            self.assertIn('daily-delivery',self.cli(st.SOUND,'inspect'))
            launch.reset_mock()
            runner.save_schedule(p,enabled=False,time='04:00',cli='hermes')
            self.assertTrue(launch.called)
            updated = plistlib.loads(path.read_bytes())
            self.assertEqual(updated['StandardErrorPath'],str(p.home/'daily-runs/launchd.log'))
            self.assertEqual(updated['StartCalendarInterval'],old['StartCalendarInterval'])
            self.assertNotIn('daily-delivery',self.cli(st.SOUND,'inspect'))

    def test_late_entries(self):
        p = Pipeline(self.sound,self.memory/'笔记')
        day = fixture.DAY
        old = {'date':day,'workLedger':{'content':'','state':'missing'}}
        key = digest(old)
        st.write(p.home/'same-day-sources'/f'{key}.json',old)
        p.save({'basicMemoryDayHashes':{day:key}})
        folder = p.notes/'工作日结'
        folder.mkdir()
        (folder/(day+'.md')).write_text('<!-- entry:demo:1:start -->\nprivate\n')
        self.assertEqual(source_changes(p,[day]),{day:{'added':1}})
        with patch('soundlog_daily_runner._agent_config',return_value=None), patch('soundlog_daily_runner.default_folder',return_value=self.tmp):
            (self.tmp/'202611.md').write_text('## 2026-11-27\nnew')
            self.assertEqual(check_work_log(p,day)['state'],'available')
            with self.assertRaises(ValueError):
                check_work_log(p,'../broken')
        self.assertFalse((p.home/'daily-runs').exists())


if __name__ == '__main__':
    unittest.main()
