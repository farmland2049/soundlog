import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts'))
import test_pipeline
import test_hub
from soundlog_memory import workbench_view as view
from soundlog_memory.pipeline import Pipeline
from soundlog_memory.period_review import publish_period_review
from launch_soundlog import healthy,root_key

class WorkbenchViewTests(unittest.TestCase):
 def setUp(self):
  self.f=test_pipeline.PipelineTests();self.f.setUp();self.p=self.f.pipeline
  self.p.tick();r=self.p.ingest(self.f.envelope());self.p.publish(r['resultId'],self.f.screening(r['resultId']))
 def tearDown(self):self.f.tearDown()
 def test_day_and_overview_use_real_selected_content(self):
  result=view.overview(self.p);self.assertEqual(result['totals']['days'],2);self.assertEqual(result['totals']['facts'],2)
  self.assertEqual(result['pipeline']['state'],'idle')
  day=view.day_view(self.p,'2026-11-07');self.assertEqual(len(day['facts']),1)
  self.assertEqual(day['facts'][0]['summary'],self.f.fact()['summary'])
  with self.assertRaises(ValueError):view.day_view(self.p,'../../state')
 def test_late_audio_is_visible_even_without_semantic_delivery(self):
  from soundlog_memory.store import write_json
  from soundlog_memory.scenes import digest_bytes
  archive=self.p.audio_archive
  entries={}
  for day in ['2026-11-07','2026-11-09']:
   path=archive/day/'test.json'
   row={'id':'late-evidence','text':'补录原文','start':day+'T12:00:00','end':day+'T12:00:01',
        'sourceFile':'late.mp3','startOffsetSeconds':1,'endOffsetSeconds':2}
   write_json(path,{'date':day,'utterances':[row]})
   entries[day]={'path':str(path.relative_to(archive)),'sha256':digest_bytes(path)}
  write_json(archive/'latest.json',{'days':entries})
  listing=view.overview(self.p)['days']
  self.assertEqual([d['date'] for d in listing],['2026-11-09','2026-11-08','2026-11-07'])
  self.assertTrue(listing[0]['hasAudioArchive'])
  self.assertIsNone(listing[0]['bundle'])
  for day in ['2026-11-07','2026-11-09']:
   result=view.day_view(self.p,day)
   self.assertEqual(result['transcript'][0]['text'],'补录原文')
  self.assertIsNone(view.day_view(self.p,'2026-11-09')['bundle'])
  self.assertTrue(view.day_view(self.p,'2026-11-07')['bundle'])
  (archive/'2026-11-09/test.json').write_text('{}')
  with self.assertRaises(ValueError):view.day_view(self.p,'2026-11-09')
 def test_changed_artifact_never_renders_as_trusted_content(self):
  day=view.day_view(self.p,'2026-11-07');path=self.p.delivery/day['bundle']/'2026-11-07/daily-review.json'
  path.write_text('{}')
  with self.assertRaises(ValueError):view.overview(self.p)
 def test_review_update_badge_detects_source_coverage_change(self):
  publish_period_review(self.p.delivery,'2026-11-07','2026-11-09')
  self.assertFalse(view.reviews(self.p.delivery)[0]['needsRefresh'])
  path=self.p.delivery/'catalog.json';data=json.loads(path.read_text());data['days'].pop('2026-11-08');path.write_text(json.dumps(data))
  self.assertTrue(view.reviews(self.p.delivery)[0]['needsRefresh'])
 def test_empty_installation_is_a_real_empty_view(self):
  with tempfile.TemporaryDirectory() as temp:
   result=view.overview(Pipeline(temp));self.assertEqual(result['totals']['facts'],0);self.assertEqual(result['days'],[])
 def test_launcher_rejects_unknown_destination_and_wrong_workspace(self):
  self.assertFalse(healthy({'url':'https://example.com/'},self.f.root))
  workspace=self.f.root
  class Response:
   def __enter__(self):return self
   def __exit__(self,*args):pass
   def read(self):return json.dumps({'application':'soundlog-workbench','rootKey':root_key(workspace)}).encode()
  with patch('launch_soundlog.local_urlopen',return_value=Response()):
   self.assertTrue(healthy({'url':'http://127.0.0.1:1234/'+'a'*24+'/'},self.f.root))
   self.assertFalse(healthy({'url':'http://127.0.0.1:1234/'+'a'*24+'/'},Path('/different-root')))

class WorkbenchHTTPTests(unittest.TestCase):
 setUp=test_hub.HubTests.setUp
 tearDown=test_hub.HubTests.tearDown
 req=test_hub.HubTests.req
 def test_new_api_and_assets_cover_empty_derivatives_and_scoped_day(self):
  code,body=self.req('/token/api/health');self.assertEqual(code,200);self.assertEqual(json.loads(body)['application'],'soundlog-workbench')
  for endpoint in ['workbench','day?date=2026-11-07','knowledge','tasks','reviews','connections']:
   self.assertEqual(self.req('/token/api/'+endpoint)[0],200,endpoint)
  self.assertEqual(self.req('/token/assets/app.js')[0],200)
  import http.client
  client=http.client.HTTPConnection('127.0.0.1',self.server.server_port)
  client.request('GET','/token/assets/app.css');response=client.getresponse()
  self.assertEqual(response.status,200);self.assertIn("style-src 'self'",response.getheader('Content-Security-Policy'))
  self.assertIn('text/css',response.getheader('Content-Type'));response.read();client.close()
  self.assertEqual(self.req('/token/assets/../../README.md')[0],400)
  self.assertEqual(self.req('/token/api/day?date=2026-12-01')[0],400)
  self.assertEqual(self.req('/token/api/run','POST',{},'https://evil.example')[0],404)

 def test_product_root_and_debug_are_separate_and_products_are_available(self):
  code,body=self.req('/token/');self.assertEqual(code,200);self.assertIn('assets/product.js',body.decode())
  self.assertNotIn('open-comparison',body.decode())
  code,body=self.req('/token/debug/');self.assertEqual(code,200);self.assertIn('../assets/app.js',body.decode())
  self.assertIn('调试后台',body.decode())
  code,body=self.req('/token/api/products');self.assertEqual(code,200);self.assertIn('activities',json.loads(body))
  for asset in ['product.css','product.js']:
   self.assertEqual(self.req('/token/assets/'+asset)[0],200)
 def test_run_status_leaves_legacy_semantic_job_separate(self):
  code,body=self.req('/token/api/run-status');self.assertEqual(code,200)
  self.assertEqual(json.loads(body)['state'],'idle')
  self.assertNotIn('requestDirectory',body.decode())
 def test_run_status_shows_failure_without_exposing_logs(self):
  from soundlog_memory.store import write_json
  write_json(self.p.home/'manual-run.json',{'state':'failed','error':'private/path/audio.log'})
  code,body=self.req('/token/api/run-status');self.assertEqual(code,200)
  self.assertEqual(json.loads(body)['state'],'failed');self.assertNotIn('private/path',body.decode())
 def test_audio_source_settings_round_trip_and_origin_guard(self):
  setting={'voiceMemos':False,'directories':['/Volumes/Disconnected/RECORD']}
  self.assertEqual(self.req('/token/api/audio-sources','POST',setting)[0],200)
  self.assertEqual(json.loads(self.req('/token/api/audio-sources')[1]),setting)
  self.assertEqual(self.req('/token/api/audio-sources','POST',setting,'https://evil.example')[0],404)
  self.assertEqual(self.req('/token/api/audio-imports')[0],200)
 def test_collectors_finish_before_pipeline_starts(self):
  import time
  from unittest.mock import patch
  from soundlog_memory.pipeline import Pipeline
  calls=[]
  def collect(root, *, on_copy_start):calls.append('collect');return {'copied':0}
  def start(pipeline):calls.append('pipeline');return {'complete':True,'state':'idle','pendingQuestions':[]}
  with patch('soundlog_memory.audio_sources.collect',collect),patch.object(Pipeline,'start',start):
   self.assertEqual(self.req('/token/api/run','POST')[0],202)
   for _ in range(100):
    status=json.loads(self.req('/token/api/run-status')[1])
    if status['state']!='running':break
    time.sleep(.01)
  self.assertEqual(calls,['collect','pipeline'])

 def test_mount_status_recovers_from_waiting_then_reports_copy_and_transcription(self):
  import threading
  import time
  from soundlog_memory.store import write_json

  mounted={'/Volumes/TestRecorder/RECORDER':(1,2)}
  write_json(self.p.home/'mount-wakes'/('a'*32+'.json'),{'sources':mounted})
  resume_copy=threading.Event()
  resume_pipeline=threading.Event()
  attempts=[]

  def collect(root, *, mounted_directories, on_copy_start):
   attempts.append(mounted_directories)
   if len(attempts)==1:
    return {'waiting':['test recording']}
   on_copy_start()
   resume_copy.wait(15)
   return {'copied':1}

  def start(pipeline):
   write_json(pipeline.home/'audio-state.json',{'state':'processing_audio'})
   resume_pipeline.wait(10)
   write_json(pipeline.home/'audio-state.json',{'state':'idle'})
   return {'state':'idle','complete':True}

  def wait_for(predicate, timeout=3):
   deadline=time.monotonic()+timeout
   while True:
    status=json.loads(self.req('/token/api/run-status')[1])
    if predicate(status):
     return status
    if time.monotonic()>=deadline:
     self.fail(f'未读取到预期的导入状态：{status}')
    time.sleep(.05)

  with patch('soundlog_hub.mount_trigger.mounted_sources',return_value=mounted), \
       patch('soundlog_memory.audio_sources.collect',collect), patch.object(Pipeline,'start',start):
   try:
    self.assertEqual(self.req('/token/api/run?trigger=mount','POST')[0],202)
    wait_for(lambda s:s['resultState']=='waiting_for_mounted_audio')
    copying=wait_for(lambda s:s['resultState']=='importing_audio',timeout=12)
    self.assertIn('校验并导入',copying['message'])
    resume_copy.set()
    processing=wait_for(lambda s:s['phase']=='processing_audio')
    self.assertIsNone(processing['resultState'])
    self.assertIn('转写',processing['message'])
   finally:
    resume_copy.set()
    resume_pipeline.set()
   wait_for(lambda s:s['state']=='completed')

 def test_button_completes_archive_without_running_agent(self):
  import time
  from soundlog_memory import agent_runner
  from soundlog_memory.pipeline import Pipeline

  previous=self.p.state()
  archive={'state':'idle','complete':True,'updatedDates':['2026-11-07']}
  with patch('soundlog_memory.audio_sources.collect'), patch.object(Pipeline,'start',return_value=archive), patch.object(agent_runner,'run_agent') as agent:
   self.assertEqual(self.req('/token/api/run','POST')[0],202)
   for _ in range(100):
    status=json.loads(self.req('/token/api/run-status')[1])
    if status['state']=='completed':break
    time.sleep(.01)
   self.assertEqual(status['state'],'completed')
   self.assertEqual(status['updatedDates'],['2026-11-07'])
   self.assertIsNone(status['agentPrompt'])
   agent.assert_not_called()
  self.assertEqual(self.p.state(),previous)
