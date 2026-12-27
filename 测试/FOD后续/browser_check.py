"""Exercise only synthetic sources, real CLI and loopback handler. No installations."""
from contextlib import redirect_stderr
from datetime import datetime
from http.server import ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch
from zoneinfo import ZoneInfo

from test_followup import seed, ROOT, WORD, PRIVATE, UNKNOWN, entry
import fod_overview
import fod_search
import soundlog_hub
from soundlog_memory.audio_archive import search_utterance_queries

JS = Path(__file__).with_suffix('.js')
REPORT = JS.with_name('浏览器断言.json')


def run(report):
    chromium = subprocess.check_output(['node','-p',"require('playwright').chromium.executablePath()"], text=True).strip()
    checks = report['assertions']

    def check(name, ok, observed=None):
        checks.append(dict(name=name, passed=bool(ok), observed=observed))
        if not ok:
            raise AssertionError(name)

    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            'HOME': str(Path(tmp).resolve()), 'SOUNDLOG_BASIC_MEMORY_NOTES': ''}):
        root = Path(tmp).resolve()
        pipeline, memory, farm, ledger, _, selections = seed(root)
        (pipeline.home/'workbuddy-app.json').write_text(json.dumps({
            'state':'failed', 'date':'2026-11-27', 'checkedAt':'2026-11-28T10:04:00+08:00'}))
        archive = pipeline.home/'workbuddy-runs'
        archive.mkdir()
        (archive/'2026-11-26.json').write_text(json.dumps({
            'state':'published','date':'2026-11-26','checkedAt':'2026-11-27T10:04:00+08:00',
            'startedAt':'2026-11-27T10:00:00+08:00','pid':17}))
        for label, token in [('私人',PRIVATE), ('未分类',UNKNOWN)]:
            result = search_utterance_queries(pipeline.audio_archive,[token])
            control = [result[0]['totalMatches'],ledger.read_text().count(token),
                       sum(p.read_text().count(token) for p in (memory/'笔记/个人').glob('*.md')),
                       sum(p.read_text().count(token) for p in (farm/'raw_text').rglob('*.txt'))]
            check(label+'对照可命中录音、混合日结、个人目录、资料', control==[1,1,1,3], control)

        cli = pipeline.code/'scripts/fod_search.py'
        cli.parent.mkdir()
        shutil.copyfile(ROOT/'scripts/fod_search.py',cli)
        config = root/'selection.json'

        def review(specs, answers='', apply=True):
            items = [{'module':m,'selection':s} for m,s in zip(fod_overview.MODULES,specs)]
            config.write_text(json.dumps(items))
            result = subprocess.run([sys.executable,'-B',str(cli),str(config)]+(['--replace'] if apply else []),
                                    env=dict(os.environ,PYTHONPATH=str(ROOT/'scripts')),
                                    capture_output=True,text=True,input=answers,timeout=10)
            return result.returncode, result.stdout

        def model_reply(model, question, sources, usage):
            assert model == 'test-local' and len(sources) == 3
            assert PRIVATE not in str(sources) and UNKNOWN not in str(sources)
            usage.update(modelCalls=1, inputTokens=81, outputTokens=22)
            return [{'kind':'difference','text':'样例原话和日结对制动的记载有分歧。','sourceIds':[1,2]}]

        def browser(mode):
            job = subprocess.CompletedProcess(['launchctl'],113,stdout='',stderr='Could not find service "local.soundlog.daily-delivery"')
            with patch('soundlog_daily_runner._job') as mock, patch('soundlog_daily_runner._agent_config',return_value=None), \
                 patch('fod_answer.installed_models',return_value=['test-local']), \
                 patch('fod_answer.generate',side_effect=model_reply):
                if mode=='broken':
                    mock.return_value.returncode = 1
                else:
                    mock.return_value = job
                log = io.StringIO()
                with redirect_stderr(log), ThreadingHTTPServer(('127.0.0.1',0),soundlog_hub.handler(pipeline.code,'test-fod')) as server:
                    thread = threading.Thread(target=server.serve_forever,daemon=True)
                    thread.start()
                    try:
                        proc = subprocess.run(['node',str(JS),str(server.server_port),chromium,mode],
                                              capture_output=True,text=True,timeout=60)
                    finally:
                        server.shutdown()
                        thread.join()
                outcomes = json.loads(proc.stdout)
                checks.extend(dict(item,scenario=mode) for item in outcomes)
                print(mode,len(outcomes),[item for item in outcomes if not item['passed']],flush=True)
                check(mode+' 浏览器收到全部断言且无失败', outcomes and all(r['passed'] for r in outcomes)
                      and proc.returncode==0 and (mode!='normal' or {r['width'] for r in outcomes}=={1280,390}))
                check(mode+' 服务端标准错误无样例词', all(token not in log.getvalue() for token in (WORD,PRIVATE,UNKNOWN)))

        browser('broken')
        browser('empty')
        code, preview = review(selections,apply=False)
        check('命令行仅预览不写入',code==0 and not fod_search.scope_file().exists()
              and preview.count(WORD)==3 and PRIVATE not in preview and UNKNOWN not in preview)
        code, _ = review(selections, 'yes\nno\n')
        check('第二项取消后没有部分授权',code!=0 and not fod_search.scope_file().exists())
        for source in ['S2','S3']:
            code, _ = review(selections[:2]+[dict(selections[2],source=source)], 'yes\nyes\nyes\nreplace\n')
            check('拒绝非工作来源 '+source,code!=0 and not fod_search.scope_file().exists())
        code, _ = review(selections, 'yes\nyes\nyes\nreplace\n')
        check('三项逐一确认后仅保存选择及指纹',code==0 and len(fod_search.scope())==3
              and all(token not in fod_search.scope_file().read_text() for token in (WORD,PRIVATE,UNKNOWN)))
        browser('normal')
        memory.rename(root/'disconnected')
        browser('offline')
        (root/'disconnected').rename(memory)
        old = ledger.read_bytes()
        ledger.write_text(entry('a', WORD+PRIVATE))
        registry = farm/'config/registry.json'
        saved = registry.read_bytes()
        data = json.loads(saved)
        data['sources'][0]['tag'] = ''
        registry.write_text(json.dumps(data))
        browser('changed')
        ledger.write_bytes(old)
        registry.write_bytes(saved)
        code, _ = review([], 'replace\n')
        check('确认撤回后清单为空',code==0 and fod_search.scope()==[])
        browser('revoked')
        runtime = list(pipeline.home.rglob('*'))
        check('运行目录不含检索词',not any(token.encode() in f.read_bytes() for f in runtime if f.is_file()
                                       for token in (WORD,PRIVATE,UNKNOWN)))


if __name__ == '__main__':
    result = {'assertions':[], 'complete':False, 'fixture':'synthetic'}
    try:
        run(result)
        result['complete'] = True
    finally:
        result['checkedAt'] = datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(timespec='seconds')
        result['passed'] = sum(r['passed'] for r in result['assertions'])
        result['failed'] = len(result['assertions'])-result['passed']
        if '--report' in sys.argv:
            REPORT.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        print('passed',result['passed'],'failed',result['failed'],'complete',result['complete'])
