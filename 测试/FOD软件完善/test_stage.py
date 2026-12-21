"""Synthetic workbench and offline-library integration tests."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import plistlib
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import wave

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/'scripts'),str(ROOT/'测试/FOD后续'),str(ROOT/'Tests/ProductTests')]
from test_followup import seed, entry, approve, DAY, WORD, PRIVATE, UNKNOWN
import test_pipeline
import fod_storage as st
import fod_search as fs
import fod_overview as overview
import fod_scope
import fod_devices as devices
from soundlog_memory import cold_media
import soundlog_daily_runner as daily
from soundlog_memory import audio_access, audio_archive, daily_sources, product_view
from soundlog_daily_record import prepare
from soundlog_memory.evidence import digest
from soundlog_memory.products import load_request
from soundlog_memory.store import write_json


def audio_fixture(p, selection):
    path = p.root/'录音/已归档/20261127120000.wav'
    with wave.open(str(path),'wb') as output:
        output.setparams((1,2,8000,0,'NONE','NONE'))
        output.writeframes(b''.join(struct.pack('<h',i)*8000 for i in [111,222,333]))
    sha = st.sha(path)
    idx = p.audio_archive/'latest.json'
    doc = st.read(p.audio_archive/st.read(idx)['days'][DAY]['path'])
    doc['sources'] = {sha:dict(sourceSHA256=sha,audio=str(path),start=DAY+'T12:00:00',end=DAY+'T12:00:03')}
    for i,row in enumerate(doc['utterances']):
        row.pop('id')
        row.update(sourceSHA256=sha,text=[PRIVATE, WORD+' 工作',UNKNOWN][i])
        row['id']='ev-'+digest(row)[:24]
    selection[0]['evidence']=doc['utterances'][1]['id']
    path = p.audio_archive/DAY/(digest(doc)+'.json')
    write_json(path,doc)
    write_json(idx,dict(days={DAY:dict(path=DAY+'/'+path.name,sha256=st.sha(path))}))


class Stage(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name).resolve()
        env=patch.dict(os.environ,{'HOME':str(self.base),'SOUNDLOG_BASIC_MEMORY_NOTES':'','SOUNDLOG_PRUNE_WINDOWS':'0'})
        env.start()
        self.addCleanup(env.stop)
        self.p,self.memory,self.farm,self.ledger,self.log,self.selection=seed(self.base)
        self.editor=fod_scope.Editor(self.p)

    def test_reminders(self):
        for before,delta in [(1,6),(0,3)]:
            if before:
                self.ledger.write_text(entry('old','before'))
            else:
                self.ledger.unlink()
            old=prepare(self.p.notes,self.log.parent,DAY)
            key=digest(old)
            write_json(self.p.home/'same-day-sources'/(key+'.json'),old)
            self.p.save({'state':'idle','basicMemoryDayHashes':{DAY:key}})
            self.ledger.write_text((entry('old','after') if before else '')+
                ''.join(entry(str(i),'late') for i in range(delta))+
                '## 综合记录\n<!-- soundlog:combined:start -->\n'+entry('ignored','auto')+'<!-- soundlog:combined:end -->')
            original=self.ledger.read_bytes()
            for _ in range(2):
                self.assertEqual(daily.reminders(self.p)['changes'][DAY],{'added':delta})
            for mode in ('published','reused'):
                write_json(self.p.home/'daily-runs'/(DAY+'.json'),dict(date=DAY,state=mode,
                    trigger='scheduled',analysisMode=mode,analysisKey=key,logMonth=DAY[:7],
                    parser='sections-v1',logLocation=digest(str(self.log.parent))))
                result=daily_sources.compare(self.p,DAY,self.log)
                self.assertTrue(result['sameLog'])
                self.assertEqual(result['analysisMode'],mode)
                self.assertEqual(result['sources']['workLedger']['edited'],before)
            self.assertEqual(self.ledger.read_bytes(),original)
            self.assertFalse(daily_sources.compare(self.p,DAY,self.base/'other/month.md')['sameLog'])
            write_json(self.p.home/'same-day-sources'/(key+'.json'),{})
            self.assertTrue(daily.reminders(self.p)['changes'][DAY]['unavailable'])
        self.memory.rename(self.base/'down')
        self.assertEqual(daily.reminders(self.p)['changes'][DAY]['reason'],'memory_unavailable')

    def test_heading_and_reuse(self):
        self.log.write_text('## 2026-11-24\nno match')
        self.assertEqual(daily_sources.compare(self.p,DAY,self.log)['sources']['workLog']['error']['reason'],'no_heading')
        self.log.write_text('## '+DAY+'\n')
        self.assertEqual(daily_sources.compare(self.p,DAY,self.log)['sources']['workLog']['error']['reason'],'empty_section')
        material=prepare(self.p.notes,self.log.parent,DAY)
        key=digest(material)
        write_json(self.p.home/'same-day-sources'/(key+'.json'),material)
        self.p.save(dict(state='idle',basicMemoryDayHashes={DAY:key}))
        with patch.object(product_view,'delivery_days',return_value={DAY:'sample'}), \
             patch.object(daily,'verify',return_value={'analysisKey':key}):
            record=daily.deliver(self.p,DAY,self.log.parent,trigger='scheduled')
        self.assertEqual(record['analysisMode'],'reused')
        self.assertEqual(record['precheck']['workLog']['reason'],'empty_section')
        self.assertNotIn(str(self.log),json.dumps(record))
        check=daily_sources.compare(self.p,DAY,self.log)
        self.assertTrue(check['sameAnalysisFile'] and check['sameLog'])
        self.assertEqual(check['analysisMode'],'reused')

    def test_mixed_and_changed(self):
        query=dict(day=DAY,module=st.MEMORY,offset=0,document='')
        self.ledger.write_text(entry('a',WORD)+entry('b',WORD+' 私人部分')+entry('c',WORD+' 未分类'))
        candidate=self.editor.candidates(query)
        self.assertEqual(len(candidate['items']),1)
        self.assertEqual(candidate['skipped'],2)
        encoded=json.dumps(candidate,ensure_ascii=False)
        self.assertNotIn('私人部分',encoded)
        self.assertNotIn('未分类',encoded)
        self.ledger.write_text(entry('a','replaced'))
        body=dict(action='approve',id=candidate['items'][0]['id'],revision=candidate['revision'],pureWork=True)
        with self.assertRaises(ValueError):
            self.editor.update(body)
        for key in ['file','text','path']:
            with self.assertRaises(ValueError):
                self.editor.update({**body,key:'anything'})
        self.assertEqual(fs.scope(),[])

    def test_blocked_precision(self):
        allowed=[
            '本地离线与隐私安全架构',
            '数据隐私保护与隐私边界',
            '将 fileprivate 改为 private func 与 private 变量',
            'mixed mode 混合制动与 remixed 信号',
            'interpersonal 协作与 personalize 设置',
        ]
        blocked=[
            '模拟制动private924',
            '模拟制动unclassified731',
            '个人隐私记录',
            '涉及家庭隐私',
            '[private]',
            'scope: private',
            'personal life note',
            'mixed content entry',
            '私人部分',
            '未分类',
        ]
        parts=[entry(f'ok{i}',text) for i,text in enumerate(allowed)]
        parts+=[entry(f'no{i}',text) for i,text in enumerate(blocked)]
        self.ledger.write_text(''.join(parts))
        query=dict(day=DAY,module=st.MEMORY,offset=0,document='')
        candidate=self.editor.candidates(query)
        self.assertEqual(len(candidate['items']),len(allowed))
        self.assertEqual(candidate['skipped'],len(blocked))
        reader=fs.Reader(self.memory)
        line_no=2
        for i,text in enumerate(allowed):
            _,resolved_text,_=reader.resolve(st.MEMORY,dict(day=DAY,entry=f'demo:ok{i}',line=line_no))
            self.assertEqual(resolved_text,'- 做了什么：'+text)
            line_no+=3
        for i in range(len(blocked)):
            with self.assertRaises(ValueError):
                reader.resolve(st.MEMORY,dict(day=DAY,entry=f'demo:no{i}',line=line_no))
            line_no+=3

    def test_related(self):
        self.ledger.write_text(entry('a',WORD+' [来源录音 '+self.selection[0]['evidence']+']'))
        approve(self.p,self.selection)
        hits=fs.search(self.p,{'query':WORD})['groups']
        self.assertEqual([len(g['hits']) for g in hits],[1,0,1])
        self.assertEqual(hits[0]['hits'][0]['related'][0]['ref']['entry'],'demo:a')
        self.assertEqual(len(fs.search(self.p,{'query':WORD,'modules':[st.MEMORY]})['groups'][0]['hits']),1)

    def test_clip(self):
        audio_fixture(self.p,self.selection)
        approve(self.p,self.selection)
        row=fs.scope()[0]
        args={'revision':fod_scope.revision(),'key':row['fingerprint']}
        clip=self.editor.dispatch('clip',args)
        with wave.open(io.BytesIO(clip)) as handle:
            self.assertEqual(handle.getnframes(),8000)
            self.assertEqual(handle.readframes(8001),struct.pack('<h',222)*8000)
        with self.assertRaises(ValueError):
            self.editor.dispatch('clip',{**args,'start':0})
        src=self.p.root/'录音/已归档/20261127120000.wav'
        sha=st.sha(src)
        disk=self.base/'external'
        folder=disk/'FOD-Cold/audio'
        folder.mkdir(parents=True)
        write_json(self.p.home/'cold-audio.json',dict(sourceId=devices.identity(st.SOUND,self.p.root),
                   version=1,verified=True,device={'uuid':'A'},files={sha:src.stat().st_size}))
        src.rename(folder/sha)
        with patch.object(cold_media,'device',side_effect=FileNotFoundError):
            with self.assertRaises(ValueError):
                self.editor.dispatch('clip',args)
        with patch.object(cold_media,'device',return_value=disk):
            self.assertEqual(self.editor.dispatch('clip',args),clip)
            self.assertFalse(src.exists())
        self.editor.update(dict(action='clear',revision=args['revision']))
        with self.assertRaises(ValueError):
            self.editor.dispatch('clip',args)

    @unittest.skipUnless(shutil.which('ffmpeg'),'需要本机已有 ffmpeg')
    def test_compressed_playback(self):
        audio_fixture(self.p,self.selection)
        approve(self.p,self.selection)
        key=fs.scope()[0]['fingerprint']
        version=fod_scope.revision()
        ref=fod_scope.authorized(self.p,key,version)['ref']
        path=self.p.root/'录音/已归档/20261127120000.wav'
        for ext in ('m4a','mp3','flac'):
            target=path.with_suffix('.'+ext)
            subprocess.run([shutil.which('ffmpeg'),'-loglevel','error','-i',str(path),str(target)],check=True)
            for start,end in ((1,2),(0.13,1.47)):
                with self.subTest(format=ext,start=start,end=end):
                    row=dict(sourceSHA256=ref['audio'],sourceFile=target.name,
                             startOffsetSeconds=start,endOffsetSeconds=end,text=WORD+' 工作')
                    authorized_ref=dict(ref,start=start,end=end)
                    with patch.object(fod_scope,'authorized',return_value=dict(module=st.SOUND,key=key,text=row['text'],ref=authorized_ref)), \
                         patch.object(fod_scope,'open_verified',return_value=(target.open('rb'),row,target.stat().st_size)):
                        data=fod_scope.clip(self.p,key,version)
                    with wave.open(io.BytesIO(data)) as stream:
                        self.assertEqual(stream.getnframes(),round((end-start)*16000))

    def test_compressed_playback_tolerance(self):
        audio_fixture(self.p,self.selection)
        approve(self.p,self.selection)
        key=fs.scope()[0]['fingerprint']
        version=fod_scope.revision()
        ref=fod_scope.authorized(self.p,key,version)['ref']
        path=self.p.root/'录音/已归档/20261127120000.wav'
        row=dict(sourceSHA256=ref['audio'],sourceFile='sample.m4a',
                 startOffsetSeconds=1,endOffsetSeconds=2,text=WORD+' 工作')
        max_bytes=2*16000
        with patch.object(fod_scope,'open_verified',side_effect=lambda *_: (path.open('rb'),row,path.stat().st_size)), \
             patch.object(fod_scope.subprocess,'run') as run:
            run.return_value=subprocess.CompletedProcess(['ffmpeg'],0,stdout=b'\x00'*(max_bytes+4))
            data=fod_scope.clip(self.p,key,version)
            with wave.open(io.BytesIO(data)) as stream:
                self.assertEqual(stream.getnframes(),max_bytes//2)
            for bad_len in (max_bytes+34,max_bytes+1,0):
                run.return_value=subprocess.CompletedProcess(['ffmpeg'],0,stdout=b'\x00'*bad_len)
                with self.assertRaises(ValueError):
                    fod_scope.clip(self.p,key,version)

    def test_device_id(self):
        info=dict(mount='/Volumes/FOD-Test',uuid='A')
        response=dict(VolumeUUID='A',MountPoint=info['mount'],Internal=False,VirtualOrPhysical='Physical',Encrypted=True)
        with patch.object(Path,'is_mount',return_value=True),patch.object(cold_media.subprocess,'run') as run:
            run.return_value.stdout=plistlib.dumps(response)
            self.assertEqual(cold_media.device(info),Path(info['mount']))
            for diff in (dict(VolumeUUID='B'),dict(Internal=True),dict(Encrypted=False),dict(MountPoint='/')):
                run.return_value.stdout=plistlib.dumps({**response,**diff})
                with self.assertRaises(ValueError):
                    cold_media.device(info)

        apfs_vol=dict(VolumeUUID='A',MountPoint=info['mount'],Internal=False,VirtualOrPhysical='Virtual',
                      FileVault=False,Encryption=True,APFSPhysicalStores=[{'APFSPhysicalStore':'disk4s2'}])
        store=dict(DeviceIdentifier='disk4s2',Internal=False,BusProtocol='USB',ParentWholeDisk='disk4')
        whole=dict(DeviceIdentifier='disk4',Internal=False,BusProtocol='USB',VirtualOrPhysical='Unknown')
        def make_diskutil(mapping):
            def fake_run(cmd,**kwargs):
                return subprocess.CompletedProcess(cmd,0,stdout=plistlib.dumps(mapping[cmd[-1]]))
            return fake_run
        with patch.object(Path,'is_mount',return_value=True):
            with patch.object(cold_media.subprocess,'run',side_effect=make_diskutil({
                info['mount']:apfs_vol,'disk4s2':store,'disk4':whole})):
                self.assertEqual(cold_media.device(info),Path(info['mount']))
            vol_no_vop={k:v for k,v in apfs_vol.items() if k!='VirtualOrPhysical'}
            with patch.object(cold_media.subprocess,'run',side_effect=make_diskutil({
                info['mount']:vol_no_vop,'disk4s2':store,'disk4':whole})):
                self.assertEqual(cold_media.device(info),Path(info['mount']))
            bad_cases=[
                {info['mount']:{**apfs_vol,'BusProtocol':'Disk Image'},'disk4s2':store,'disk4':whole},
                {info['mount']:apfs_vol,'disk4s2':store,'disk4':{**whole,'BusProtocol':'Disk Image'}},
                {info['mount']:apfs_vol,'disk4s2':store,'disk4':{**whole,'VirtualOrPhysical':'Virtual'}},
                {info['mount']:apfs_vol,'disk4s2':{**store,'Internal':True},'disk4':whole},
                {info['mount']:{**apfs_vol,'Encryption':False},'disk4s2':store,'disk4':whole},
            ]
            for mapping in bad_cases:
                with patch.object(cold_media.subprocess,'run',side_effect=make_diskutil(mapping)):
                    with self.assertRaises(ValueError):
                        cold_media.device(info)

    def test_receipts(self):
        home=st.settings(st.SOUND).parent.parent
        proof=home/'backup-proof.json'
        volume=self.base/'external'
        now=datetime.now(timezone.utc)
        when=now.isoformat()
        def view():
            return devices.coverage(self.p,now)
        self.assertEqual(view()['device'],'unregistered')
        src=devices.identity(st.SOUND,self.p.root)
        path=volume/'FOD-Backups/trial/soundlog/manifest.json'
        write_json(path,dict(module=st.SOUND,version=1,origins=[str(self.p.root)],files={'recording.wav':'a'*64,'db.sqlite':'b'*64}))
        common=dict(verified=True,sourceId=src,batch='trial',uuid='A',completedAt=when,manifestSHA256=st.sha(path))
        data=dict(kind='independent',version=1,checkedAt=when,batch='trial',device={'uuid':'A'},
                  coverage={st.SOUND:{**common,'restore':{**common,'samples':st.read(path)['files'],
                            'integrity':{'db.sqlite':'ok'},'emptyTarget':True}}})
        write_json(proof,data)
        with patch.object(devices,'device',return_value=volume):
            self.assertEqual([r['backup'] for r in view()['rows']],['matched']+['missing']*8)
            self.assertEqual(view()['rows'][0]['restore'],'matched')
            self.assertFalse(view()['release'])
            self.assertEqual(devices.coverage(self.p,now+timedelta(days=8))['device'],'stale')
            data['coverage'][st.SOUND]['restore']['integrity']={}
            write_json(proof,data)
            self.assertEqual(view()['rows'][0]['restore'],'invalid')
            path.write_text('{}')
            self.assertEqual(view()['rows'][0]['backup'],'invalid')
        for error,state in [(FileNotFoundError(),'offline'),(ValueError(),'invalid')]:
            with patch.object(devices,'device',side_effect=error):
                self.assertEqual(view()['device'],state)
                self.assertTrue(view()['lastCheck'])
        data['kind']='rehearsal'
        write_json(proof,data)
        self.assertEqual(view()['device'],'invalid')

    def test_retry_and_import(self):
        write_json(self.p.home/'audio-import-receipt.json',dict(date=DAY,waiting=[PRIVATE],copied=1,skipped=2,duplicates=0))
        write_json(self.p.home/'daily-runs'/(DAY+'.json'),dict(date=DAY,state='failed'))
        info=overview.tasks(self.p)
        self.assertNotIn(PRIVATE,json.dumps(info))
        self.assertEqual(info['imports']['state'],'pending')
        key=info['tasks'][1]['retry']
        calls=[]
        def start(p,day):
            calls.append(day)
            time.sleep(0.05)
            return True
        def attempt():
            try:
                return overview.retry_daily(self.p,key,start)[0]
            except (OSError,ValueError):
                return False
        with self.p.lock():
            self.assertFalse(attempt())
        with ThreadPoolExecutor(max_workers=3) as pool:
            self.assertEqual(sum(pool.map(lambda i:attempt(),range(3))),1)
        self.assertFalse(attempt())
        self.assertEqual(calls,[DAY])

    @unittest.skipUnless((ROOT/'.build/release/SoundlogCLI').is_file(),'需要现有 Swift 可执行文件的临时副本')
    def test_offline_inbox(self):
        p=self.p
        first=p.root/'录音/已归档/20261127120000.wav'
        sha=st.sha(first)
        write_json(p.home/'cold-audio.json',dict(sourceId=devices.identity(st.SOUND,p.root),
            version=1,verified=True,device={'uuid':'A'},files={sha:first.stat().st_size}))
        first.rename(self.base/'external-original')
        scripts=p.root/'scripts'
        scripts.mkdir()
        for filename in ('process-inbox.sh','fod_storage.py','soundlog_pipeline.py','soundlog_daily_record.py'):
            shutil.copy2(ROOT/'scripts'/filename,scripts/filename)
        shutil.copytree(ROOT/'scripts/soundlog_memory',scripts/'soundlog_memory',ignore=shutil.ignore_patterns('__pycache__'))
        binary=p.root/'.build/release/SoundlogCLI'
        binary.parent.mkdir(parents=True)
        shutil.copy2(ROOT/'.build/release/SoundlogCLI',binary)
        new=p.root/'录音/待处理/20261128235950.wav'
        new.parent.mkdir()
        with wave.open(str(new),'wb') as stream:
            stream.setparams((1,2,16000,0,'NONE','NONE'))
            stream.writeframes(bytes(2*16000*20))
        original=st.sha(new)
        env=dict(HOME=str(self.base),PATH='/usr/bin:/bin',PYTHONDONTWRITEBYTECODE='1',
                 SOUNDLOG_BASIC_MEMORY_NOTES=str(p.notes))
        result=subprocess.run(['/bin/bash','scripts/process-inbox.sh','--mock'],cwd=p.root,
                              env=env,capture_output=True,text=True,timeout=90)
        self.assertEqual(result.returncode,0,result.stdout[-800:]+result.stderr[-800:])
        self.assertFalse(new.exists())
        self.assertEqual(st.sha(first.parent/new.name),original)
        self.assertEqual(sorted(st.read(p.audio_archive/'latest.json')['days']),[DAY,'2026-11-28','2026-11-29'])
        self.assertFalse(first.exists())
        self.assertEqual(audio_archive.search_utterance_queries(p.audio_archive,[WORD],day=DAY)[0]['totalMatches'],3)

    def test_offline_daily(self):
        fixture=test_pipeline.PipelineTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        p=fixture.pipeline
        p.notes=self.p.notes
        originals=p.root/'录音/已归档'
        originals.mkdir(parents=True)
        def add(stem):
            run=p.root/'产出/运行历史'/stem
            raw=originals/(stem+'.wav')
            raw.write_bytes(stem.encode())
            day=datetime.strptime(stem,'%Y%m%d%H%M%S')
            doc=dict(sourcePath=str(raw),sourceSHA256=st.sha(raw),recordingStartLocal=day.isoformat(),
                     status='completed_with_text',segments=[dict(startOffsetSeconds=0,endOffsetSeconds=2,text='我明天拿回来充电，你要用就留家里')])
            for name in ('raw','speaker-aligned-transcript','speaker-timeline','sound-events'):
                write_json(run/(name+'.json'),{**doc,'events':[]})
            write_json(run/'run-manifest.json',dict(inputPath=str(raw),sourceSHA256=st.sha(raw),
                audioDurationSeconds=4,modules={m:{'state':'completed'} for m in audio_archive.MODULES}))
            return raw,run
        first,run=add('20261107100000')
        day='2026-11-07'
        p.archive_audio()
        old=next(audio_archive.utterance_days(p.audio_archive,day))[1][0]
        sha=st.sha(first)
        disk=self.base/'media'
        container=disk/'FOD-Cold/audio'
        container.mkdir(parents=True)
        write_json(p.home/'cold-audio.json',dict(sourceId=devices.identity(st.SOUND,p.root),
            version=1,verified=True,device={'uuid':'A'},files={sha:first.stat().st_size}))
        first.rename(container/sha)
        run.rename(disk/'hidden')
        with patch.object(cold_media,'device',side_effect=FileNotFoundError):
            with self.assertRaises(ValueError):
                audio_access.open_verified(p.root,old['id'])
            self.assertFalse(p.archive_audio()['updatedDates'])
            add('20261108100000')
            self.assertEqual(p.archive_audio()['updatedDates'],['2026-11-08'])
            self.assertIn(day,st.read(p.audio_archive/'latest.json')['days'])
            state=p.prepare_analysis(day,prepare(p.notes,self.log.parent,day))
            fixture.request=load_request(p.products,state['requestId'])
            rid=p.ingest(fixture.envelope())['resultId']
            screening=fixture.screening(rid)
            screening['dailyReviews']={day:{'overview':'离线测试简报','highlights':[]}}
            p.publish(rid,screening)
            self.assertEqual(next(r for r in product_view.results(p)['days'] if r['date']==day)['summary'],'离线测试简报')
            add('20261107150000')
            self.assertEqual(p.archive_audio()['updatedDates'],[day])
            self.assertEqual(len(next(audio_archive.utterance_days(p.audio_archive,day))[1]),2)
            self.assertFalse(p.archive_audio()['updatedDates'])
        with patch.object(cold_media,'device',side_effect=ValueError):
            with self.assertRaises(ValueError):
                audio_access.open_verified(p.root,old['id'])
        with patch.object(cold_media,'device',return_value=disk):
            stream,row,_=audio_access.open_verified(p.root,old['id'])
            with stream:
                self.assertEqual(stream.read(),b'20261107100000')
            self.assertEqual(row['id'],old['id'])
            self.assertFalse(first.exists())
            (container/sha).write_bytes(b'changed')
            with self.assertRaises(ValueError):
                audio_access.open_verified(p.root,old['id'])


if __name__=='__main__':
    unittest.main()
