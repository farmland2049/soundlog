import hashlib,http.client,json,subprocess,sys,threading,time,unittest
from pathlib import Path
from urllib.parse import urlencode
from http.server import ThreadingHTTPServer
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts'))
import soundlog_hub
import test_pipeline

class HubTests(unittest.TestCase):
 def setUp(self):
  self.f=test_pipeline.PipelineTests();self.f.setUp();self.p=self.f.pipeline
  self.p.tick();r=self.p.ingest(self.f.envelope());self.p.publish(r['resultId'],self.f.screening(r['resultId']))
  self.server=ThreadingHTTPServer(('127.0.0.1',0),soundlog_hub.handler(self.f.root,'token'))
  self.t=threading.Thread(target=self.server.serve_forever,daemon=True);self.t.start()
 def tearDown(self):self.server.shutdown();self.server.server_close();self.t.join();self.f.tearDown()
 def req(self,path,method='GET',data=None,origin=None):
  c=http.client.HTTPConnection('127.0.0.1',self.server.server_port);headers={}
  if origin:headers['Origin']=origin
  body=json.dumps(data).encode() if data is not None else None
  if body:headers['Content-Type']='application/json'
  c.request(method,path,body=body,headers=headers);r=c.getresponse();d=r.read();status=r.status;c.close();return status,d
 def test_question_queue_and_origin_scope(self):
  status,body=self.req('/token/api/questions','POST',{'question':'充电约定？','queries':['充电']});self.assertEqual(status,201)
  status,body=self.req('/token/api/questions');self.assertEqual(json.loads(body)[0]['state'],'awaiting_agent')
  self.assertEqual(self.req('/token/api/questions','POST',{'question':'x','queries':['x']},'https://evil.example')[0],404)
  self.assertEqual(self.req('/wrong/')[0],404)
 def test_app_answers_from_current_audio_archive_without_external_handoff(self):
  date='2026-11-07'
  identifier='ev-'+'7'*24
  audio=self.f.root/'录音/已归档/20261107100000.wav'
  audio.parent.mkdir(parents=True,exist_ok=True)
  audio.write_bytes(b'synthetic audio bytes')
  archived=self.p.audio_archive/date/'sample.json'
  archived.parent.mkdir(parents=True)
  row={'id':identifier,'text':'蓝色样件完成底座校验','sourceFile':audio.name,
       'sourceSHA256':hashlib.sha256(audio.read_bytes()).hexdigest(),
       'start':date+'T10:00:00','end':date+'T10:00:01',
       'startOffsetSeconds':0,'endOffsetSeconds':1}
  archived.write_text(json.dumps({'date':date,'utterances':[row]}))
  (self.p.audio_archive/'latest.json').write_text(json.dumps({'days':{date:{
   'path':str(archived.relative_to(self.p.audio_archive)),
   'sha256':hashlib.sha256(archived.read_bytes()).hexdigest(),
  }}}))
  answer={'claims':[{'text':'蓝色样件已完成底座校验。','sourceIds':[1]}],'unknown':''}
  with patch('soundlog_hub.question_runner.agent_runner.hermes_json',return_value=answer) as generate:
   status,raw=self.req('/token/api/questions','POST',{
    'question':'蓝色样件的进展？','queries':['蓝色样件'],'autoAnswer':True,
   })
   self.assertEqual(status,201)
   qid=json.loads(raw)['id']
   for _ in range(40):
    questions=json.loads(self.req('/token/api/questions')[1])
    question=next(item for item in questions if item['id']==qid)
    if question['state'] in ('answered','failed'):break
    time.sleep(.025)
   self.assertEqual(question['state'],'answered')
   self.assertEqual(question['answer']['claims'][0]['evidence'][0]['id'],identifier)
   generate.assert_called_once()
  results=json.loads(self.req('/token/api/search?'+urlencode({'q':'蓝色样件'}))[1])
  self.assertEqual(results['raw']['matches'][0]['id'],identifier)
  self.assertEqual(self.req('/token/api/audio?id='+identifier)[0],200)
 def test_browse_and_readable_markdown_links(self):
  self.assertEqual(self.req('/token/api/overview')[0],200)
  from soundlog_memory.period_review import publish_period_review
  review=publish_period_review(self.p.delivery,'2026-11-07','2026-11-09')
  overview=json.loads(self.req('/token/api/overview')[1])
  self.assertIn('reviews/README.md',[r['path'] for r in overview['links']])
  self.assertEqual(self.req('/token/files/reviews/'+review['id']+'/README.md')[0],200)
  status,body=self.req('/token/files/README.md');self.assertEqual(status,200);self.assertIn(b'<a href=',body)
  self.assertNotEqual(self.req('/token/files/%2e%2e/%2e%2e/README.md')[0],200)
 def test_renderer_escapes_untrusted_html(self):
  s=soundlog_hub.markdown_html('<script>evil</script>\n[x](javascript:bad)\n[ok](sources.md#ev-a)')
  self.assertNotIn('<script>',s);self.assertNotIn('href="javascript:',s);self.assertIn('href="sources.md#ev-a"',s)
 def test_delivery_lookup_respects_dates_and_rejects_out_of_range_citations(self):
  published = {
   'days': [
    {'date':'2026-11-07','summary':'蓝色样件通过底座校验','reviewDocument':'today/daily-review.md'},
    {'date':'2026-11-06','summary':'红色样件等待图纸','reviewDocument':'earlier/daily-review.md'},
   ],
   'activities':[], 'personal':[],
  }
  with patch('soundlog_hub.delivery_lookup.product_view.results', return_value=published):
   query = urlencode({'q':'样件 校验','from':'2026-11-07','to':'2026-11-07'})
   status, body = self.req('/token/api/delivery-search?' + query)
   self.assertEqual(status, 200)
   hits = json.loads(body)
   self.assertEqual(hits['total'], 1)
   self.assertEqual(hits['matches'][0]['date'], '2026-11-07')
   question = {'question':'样件什么进展？','from':'2026-11-07','to':'2026-11-07'}
   from soundlog_memory import delivery_lookup
   real_answer = delivery_lookup.answer
   for identifier, expected in ((1, 200), (2, 502)):
    response = {'sections':[{'text':'完成底座校验','sourceIds':[identifier]}]}
    with patch.object(delivery_lookup, 'answer', side_effect=lambda *args:
                      real_answer(*args, generate=lambda *_:response)):
     status, body = self.req('/token/api/delivery-answer', 'POST', question)
    self.assertEqual(status, expected)
    if status == 200:
     self.assertEqual(json.loads(body)['sources'][0]['path'], 'today/daily-review.md')
   self.assertEqual(self.req('/token/api/delivery-answer','POST',question,'https://evil.example')[0],404)
 def test_daily_publishing_controls_are_scoped_and_busy_safe(self):
  path = '/token/api/daily-publishing'
  current = {'enabled':True, 'time':'10:00', 'cli':'hermes', 'running':False}
  with patch('soundlog_hub.daily_runner.schedule_view', return_value=current), \
       patch('soundlog_hub.daily_runner.save_schedule', return_value={**current, 'time':'10:30', 'cli':'codex'}) as save:
   self.assertEqual(json.loads(self.req(path)[1]), current)
   self.assertEqual(self.req(path,'POST',{'enabled':True,'time':'10:30'},'https://evil.example')[0],404)
   self.assertEqual(self.req(path,'POST',{'enabled':True,'time':'10:30','action':'run'})[0],400)
   code, body = self.req(path,'POST',{'enabled':True,'time':'10:30','cli':'codex'})
   self.assertEqual(code, 200)
   self.assertEqual(json.loads(body)['time'], '10:30')
   self.assertEqual(json.loads(body)['cli'], 'codex')
   self.assertEqual(save.call_args.kwargs['cli'], 'codex')
   current['running'] = True
   self.assertEqual(self.req(path,'POST',{'action':'run'})[0],409)
 def test_manual_delivery_accepts_a_specific_date(self):
  from unittest.mock import Mock
  process=Mock();process.poll.return_value=None
  from soundlog_daily_runner import start_manual
  from soundlog_memory import agent_runner
  with patch('soundlog_daily_runner._agent_config',return_value=None), \
       patch.object(agent_runner,'_executable',return_value='/fake/hermes'), \
       patch('soundlog_daily_runner.subprocess.Popen',return_value=process) as spawn:
   self.assertIs(start_manual(self.p,'2026-11-07'),process)
   self.assertEqual(spawn.call_args.args[0][-2:],['--date','2026-11-07'])
   with self.assertRaises(ValueError):start_manual(self.p,'2099-01-01')

 def test_daily_cli_scan_updates_installation_status_without_writing_settings(self):
  path = '/token/api/daily-publishing/clis'
  home = self.f.root/'local-cli-test'
  codex = home/'.npm-global/bin/codex'
  gemini = home/'.local/bin/gemini'
  dsh = home/'.local/bin/dsh'
  workbuddy = home/'Applications/WorkBuddy.app/Contents/Resources/app.asar.unpacked/cli/bin/codebuddy'
  agy = home/'.local/bin/agy'
  for command in (codex, gemini, dsh, workbuddy, agy):
   command.parent.mkdir(parents=True,exist_ok=True)
   command.write_text('#!/bin/sh\nexit 0\n')
   command.chmod(0o700)
  workbuddy.write_text('#!/bin/sh\n[ "$CODEBUDDY_FORCE_LITE_WB_BUNDLE" = 1 ] && '
                      '[ "$CODEBUDDY_FORCE_HEADLESS_BUNDLE" = 1 ]\n')
  with patch('soundlog_hub.agent_runner.Path.home', return_value=home), \
       patch.dict('os.environ', {'PATH':str(home/'.local/bin')}):
   status, body = self.req(path)
   self.assertEqual(status, 200)
   found = {row['id']:row for row in json.loads(body)['clis']}
   self.assertEqual(found['codex']['path'], str(codex))
   self.assertTrue(found['codex']['publishSupported'])
   self.assertEqual(found['gemini']['path'], str(gemini))
   self.assertFalse(found['gemini']['publishSupported'])
   self.assertEqual(found['dsh']['path'], str(dsh))
   self.assertEqual(found['workbuddy']['path'], str(workbuddy))
   self.assertTrue(found['workbuddy']['publishSupported'])
   self.assertTrue(found['workbuddy']['bundled'])
   self.assertEqual(found['workbuddy']['checks'][0]['state'], 'passed')
   self.assertFalse(found['agy']['publishSupported'])
   self.assertEqual(found['agy']['checks'][-1]['state'], 'unverified')
   gemini.chmod(0o600)
   found = {row['id'] for row in json.loads(self.req(path)[1])['clis']}
   self.assertNotIn('gemini', found)
   self.assertEqual(self.req(path,origin='https://evil.example')[0],404)
   self.assertFalse((self.p.home/'daily-schedule.lock').exists())
 def test_headless_cli_diagnostic_records_denial_even_with_zero_exit(self):
  executable = self.f.root/'agy'
  executable.write_text('#!/bin/sh\nexit 0\n')
  response = json.dumps({'event':'result','result':{
      'status':'SUCCESS','denied_actions':[{'action':'command'}],
  }})
  with patch('soundlog_hub.cli_diagnostics._executable', return_value=str(executable)), \
       patch('soundlog_hub.cli_diagnostics._run',
             return_value=subprocess.CompletedProcess([],0,stdout=response,stderr='')):
   path = '/token/api/daily-publishing/clis/verify-agy'
   self.assertEqual(self.req(path,'POST',origin='https://evil.example')[0],404)
   status, body = self.req(path,'POST')
   self.assertEqual(status,200)
   self.assertEqual(json.loads(body)['state'],'blocked')
   from soundlog_memory import cli_diagnostics
   prior = cli_diagnostics._last_command_check(self.p, str(executable), cli_diagnostics.AGY_RECEIPT)
   self.assertEqual(prior['state'],'blocked')
   executable.write_text('#!/bin/sh\nexit 1\n# updated\n')
   self.assertEqual(cli_diagnostics._last_command_check(self.p,str(executable),cli_diagnostics.AGY_RECEIPT)['state'],'unverified')

 def test_workbuddy_scan_and_runner_report_auth_error_despite_zero_exit(self):
  from soundlog_daily_runner import _run_cli_process
  executable = self.f.root/'codebuddy'
  event = json.dumps({'type':'result','is_error':True,'errors':['Authentication required. Please use /login']})
  executable.write_text('#!/bin/sh\ncat >/dev/null\nprintf "%s\\n" \''+event+'\'\n')
  executable.chmod(0o700)
  with patch('soundlog_hub.cli_diagnostics._executable', return_value=str(executable)):
   path = '/token/api/daily-publishing/clis/verify-workbuddy'
   self.assertEqual(self.req(path,'POST',origin='https://evil.example')[0],404)
   status, body = self.req(path,'POST')
   self.assertEqual(status,200)
   self.assertEqual(json.loads(body)['state'],'blocked')
   self.assertIn('尚未登录',json.loads(body)['text'])
  output = self.f.root/'workbuddy.log'
  with self.assertRaisesRegex(RuntimeError, '尚未登录'):
   _run_cli_process([str(executable)], self.f.root, 'synthetic prompt', output, cli='workbuddy')
