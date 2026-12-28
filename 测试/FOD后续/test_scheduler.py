"""Simulated launchctl only. Record actual API responses and rendered controls."""
from datetime import datetime
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch, MagicMock
from zoneinfo import ZoneInfo
from test_followup import DAY, seed
import soundlog_daily_runner as runner
import soundlog_hub

CASES = ['empty','error','timeout','exception','invalid','unloaded','active','idle']
JS = Path(__file__).with_suffix('.js')


def job(case):
    if case == 'timeout':
        raise OSError('macOS 调度服务响应超时') from subprocess.TimeoutExpired('launchctl',10)
    if case == 'exception':
        raise PermissionError('private924')
    out, err, code = {
        'empty': ('', '', 0), 'error': ('','permission denied private924',1),
        'invalid': (MagicMock(),'',1),
        'unloaded': ('',f'Could not find service "{runner.LABEL}" in domain for user gui:501',113),
        'active': (runner.LABEL+' = {\n pid = 999\n}', '', 0),
        'idle': (runner.LABEL+' = {\n state = not running\n}', '', 0)}[case]
    return subprocess.CompletedProcess(['launchctl','print'],code,out,err)


class Scheduler(unittest.TestCase):
    def test_launchctl_boundary(self):
        # Exercise real argument handling and exception translation without
        # allowing a subprocess to reach the system scheduler.
        with patch.object(runner.subprocess, 'run') as run:
            run.side_effect = subprocess.TimeoutExpired('launchctl',2)
            self.assertEqual(runner._probe_job(), (None, 'timeout'))
            self.assertEqual(run.call_args.args[0][1], 'print')
            self.assertTrue(run.call_args.kwargs['text'])
            run.side_effect = PermissionError(13, 'private924')
            self.assertEqual(runner._probe_job(), (None, 'unavailable'))
            run.side_effect = None
            run.return_value = job('empty')
            self.assertEqual(runner._probe_job(), (None, 'empty'))

    def test_browser(self):
        chromium = subprocess.check_output(['node','-p',"require('playwright').chromium.executablePath()"],text=True).strip()
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
                'HOME':str(Path(tmp).resolve()),'SOUNDLOG_BASIC_MEMORY_NOTES':''}):
            pipeline,*_,log,_ = seed(Path(tmp).resolve())
            config = {'StartCalendarInterval':{'Hour':4,'Minute':0},'ProgramArguments':['app','--work-log',str(log.parent)],
                      'StandardOutPath':str(pipeline.home/'daily-runs/launchd.log'),
                      'StandardErrorPath':str(pipeline.home/'daily-runs/launchd.log')}
            case = 'idle'

            def simulate(*args, **kwargs):
                self.assertEqual(args[0], 'print')
                return job(case)

            def select_case(name):
                nonlocal case
                case = name

            with patch.object(runner,'_agent_config',return_value=config), patch.object(runner,'_launchctl',side_effect=simulate), \
                 patch.object(runner,'save_schedule') as save, patch.object(runner,'start_manual') as start, \
                 patch.object(runner.agent_runner,'_executable',return_value='/synthetic'), \
                 patch('fod_daily_queue.spawn_worker',return_value=1) as worker:
                base = soundlog_hub.handler(pipeline.code,'test-fod')
                class Handler(base):
                    def do_GET(self):
                        if self.path.startswith('/test-fod/fixture/'):
                            select_case(self.path.split('/')[-1])
                            self.reply(200,{'ready':True})
                            return
                        super().do_GET()
                with ThreadingHTTPServer(('127.0.0.1',0),Handler) as server:
                    thread = threading.Thread(target=server.serve_forever,daemon=True)
                    thread.start()
                    try:
                        proc = subprocess.run(['node',str(JS),str(server.server_port),chromium,*CASES],
                                              capture_output=True,text=True,timeout=75)
                    finally:
                        server.shutdown()
                        thread.join()
            self.assertFalse(save.called or start.called)
            rows = json.loads(proc.stdout)
            print([(r['case'],r.get('http'),r.get('selected'),r['failed']) for r in rows])
            if REPORT:
                Path(__file__).with_name(REPORT).write_text(json.dumps({
                    'checkedAt':datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds'),
                    'fixture':'synthetic','saved':save.called,'started':start.called,'results':rows
                },ensure_ascii=False,indent=2)+'\n')
            self.assertEqual(proc.returncode,0)
            self.assertEqual([r['case'] for r in rows],CASES)
            self.assertFalse([r['case'] for r in rows if r['failed'] or not r['passed']])
            self.assertEqual(worker.call_count, 2)


REPORT = None
if __name__=='__main__':
    if '--report' in sys.argv:
        REPORT = '调度降级验证.json'
        sys.argv.remove('--report')
    unittest.main()
