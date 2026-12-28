"""Use an isolated HOME, localhost and a temporary Chromium profile."""
from test_stage import seed, audio_fixture, prepare, write_json, entry, digest, DAY, fs
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch
import soundlog_hub


def run():
    chromium=subprocess.check_output(['node','-p',"require('playwright').chromium.executablePath()"],text=True).strip()
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'HOME':str(Path(tmp).resolve()),'SOUNDLOG_BASIC_MEMORY_NOTES':''}):
        p,memory,farm,ledger,log,selection=seed(Path(tmp).resolve())
        audio_fixture(p,selection)
        old=prepare(p.notes,log.parent,DAY)
        key=digest(old)
        write_json(p.home/'same-day-sources'/(key+'.json'),old)
        p.save({'state':'idle','basicMemoryDayHashes':{DAY:key}})
        ledger.write_text(ledger.read_text()+''.join(entry(str(i),'未分类 样例') for i in range(3)))
        write_json(p.home/'daily-runs'/(DAY+'.json'),dict(date=DAY,state='failed',trigger='scheduled',workLogState='unreadable'))
        write_json(p.home/'audio-import-receipt.json',dict(date=DAY,copied=1,duplicates=2,skipped=0))
        job=subprocess.CompletedProcess(['launchctl'],113,stdout='',stderr='Could not find service "local.soundlog.daily-delivery"')
        with patch('soundlog_daily_runner._job',return_value=job),patch('soundlog_daily_runner._agent_config',return_value=None), \
             patch('soundlog_daily_runner.agent_runner._executable',return_value=None) as engine,patch('soundlog_daily_runner.start_manual') as manual:
            manual.return_value.poll.return_value=None
            from fod_overview import yesterday_status, ZONE
            fixed = datetime.now(ZONE).replace(hour=11)
            with patch('soundlog_hub.fod_overview.yesterday_status', side_effect=lambda pipeline: yesterday_status(pipeline, fixed)), \
                 patch('soundlog_hub.fod_daily_queue.spawn_worker'):
                return exercise(p, engine, ledger, log, manual, chromium)


def exercise(p, engine, ledger, log, manual, chromium):

    volume=p.root.parent/'browser-backup'
    volume.mkdir()
    target={'mount':str(volume),'uuid':'fake-browser-drive','name':'验收盘','encrypted':True}
    base=soundlog_hub.handler(p.code,'test-fod')
    class Handler(base):
        def do_POST(self):
            if self.path=='/test-fod/fixture-worklog-edit':
                log.write_text(log.read_text()+'\n外部同步样例\n')
                self.reply(200,{'changed':True})
                return
            if self.path=='/test-fod/fixture-wake':
                engine.return_value='/synthetic'
                write_json(p.home/'audio-import-receipt.json',dict(date=DAY,copied=4,duplicates=0,skipped=0))
                self.reply(200,{'changed':True})
                return
            if self.path=='/test-fod/fixture-edit':
                ledger.write_text(entry('a','私人 改写后的内容'))
                self.reply(200,{'changed':True})
                return
            super().do_POST()
    with patch('fod_backup.devices',return_value=[target]), \
         patch('fod_backup.media.device',return_value=volume), \
         patch('fod_backup.extra_sources',return_value=[]), \
         ThreadingHTTPServer(('127.0.0.1',0),Handler) as server:
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            result=subprocess.run(['node',str(Path(__file__).with_suffix('.js')),str(server.server_port),chromium],timeout=60,text=True,capture_output=True)
        finally:
            server.shutdown()
            thread.join()
    print(result.stderr[-1300:])
    checks=json.loads(result.stdout)
    checks.append(dict(name='双窗口只调用一次模拟发布且日期正确',passed=manual.call_count==1 and manual.call_args.args[1]==DAY))
    checks.append(dict(name='授权清单已撤回',passed=not fs.scope()))
    passed=sum(bool(r['passed']) for r in checks)
    complete=result.returncode==0 and passed==len(checks)
    report={'fixture':'synthetic','time':datetime.now().astimezone().isoformat(),'complete':complete,
            'passed':passed,'failed':len(checks)-passed,'assertions':checks}
    print(passed,'passed',len(checks)-passed,'failed',complete)
    if '--report' in sys.argv:
        Path(__file__).with_name('界面专项.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    if not complete:
        raise AssertionError([c for c in checks if not c['passed']])

if __name__=='__main__':
    run()
