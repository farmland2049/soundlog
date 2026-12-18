import json
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'scripts'))
import test_pipeline
from soundlog_memory.product_view import publish,results

class ProductViewTests(unittest.TestCase):
 def setUp(self):
  self.fixture=test_pipeline.PipelineTests();self.fixture.setUp();self.p=self.fixture.pipeline
  self.p.tick();r=self.p.ingest(self.fixture.envelope());self.p.publish(r['resultId'],self.fixture.screening(r['resultId']))
  from soundlog_memory.library_tools import library
  self.f=library(self.p.delivery)[0]
 def tearDown(self):self.fixture.tearDown()
 def spec(self):
  f=self.f
  return {'schemaVersion':1,'reviewer':'test reviewer','activities':[{'id':'meeting-a','kind':'meeting','date':f['date'],'title':'讨论会','summary':'会议内容','factIds':[f['id']],'minutes':[{'text':'讨论重点','factIds':[f['id']]}],'actions':[],'decisions':[],'openItems':[]}]}
 def test_result_api_keeps_evidence_and_runtime_out(self):
  publish(self.p.root,self.spec());d=results(self.p);a=next(x for x in d['activities'] if x['kind']=='meeting')
  self.assertEqual(a['minutes'],[{'text':'讨论重点'}]);self.assertEqual(a['title'],'讨论会')
  wire=json.dumps(d)
  for secret in ['sourceSHA256','evidence','startOffsetSeconds','sourceFile','factIds','pipeline','bindings']:
   self.assertNotIn(secret,wire)
 def test_out_of_scope_day_and_unrelated_paragraph_refs_rejected(self):
  s=self.spec();s['activities'][0]['date']='2026-12-31'
  with self.assertRaises(ValueError):publish(self.p.root,s)
  s=self.spec();s['activities'][0]['minutes'][0]['factIds']=['missing-fact']
  with self.assertRaises(ValueError):publish(self.p.root,s)
 def test_changed_product_artifact_is_rejected(self):
  r=publish(self.p.root,self.spec());p=self.p.delivery/'product-views'/r['id']/'view.json';p.write_text('{}')
  with self.assertRaises(ValueError):results(self.p)
 def test_updated_source_cannot_leave_old_meeting_visible(self):
  publish(self.p.root,self.spec());p=self.p.delivery/'catalog.json';c=json.loads(p.read_text());c['days'].pop(self.f['date']);p.write_text(json.dumps(c))
  with self.assertRaises(ValueError):results(self.p)

 def test_brief_keeps_health_context_and_survives_unrelated_republication(self):
  spec=self.spec()
  day=self.f['date']
  bundle=json.loads((self.p.delivery/'catalog.json').read_text())['days'][day]
  spec['dayBriefs']={day:{'bundle':bundle,'sections':{'healthDiscussion':'讨论健康宣教。'}}}
  publish(self.p.root,spec)
  publish(self.p.root,self.spec())
  self.assertEqual(next(d for d in results(self.p)['days'] if d['date']==day)['sections'],{'healthDiscussion':'讨论健康宣教。'})
  spec['dayBriefs'][day]['bundle']='old'
  with self.assertRaises(ValueError):publish(self.p.root,spec)

 def test_reader_keeps_previous_delivery_while_analysis_is_running(self):
  import os
  from unittest.mock import patch
  from soundlog_daily_runner import reading_results
  from soundlog_memory.store import write_json
  publish(self.p.root,self.spec())
  previous=results(self.p)
  write_json(self.p.home/'daily-reading-snapshot.json',previous)
  marker=self.p.home/'active-daily-analysis.json'
  write_json(marker,{'pid':os.getpid(),'date':self.f['date'],'snapshot':True})
  with patch('soundlog_daily_runner.product_view.results',side_effect=ValueError('incomplete')):
   self.assertEqual(reading_results(self.p),previous)
   write_json(marker,{'interrupted':True})
   self.assertEqual(reading_results(self.p),previous)
   marker.unlink()
   with self.assertRaises(ValueError):reading_results(self.p)

 def test_pending_audio_is_not_mistaken_for_empty_meetings(self):
  from soundlog_daily_runner import reading_results
  from soundlog_memory.store import write_json
  day=self.f['date']
  late='2026-11-10'
  state=self.p.state()
  state['basicMemoryDayHashes']={day:'old-input'}
  self.p.save(state)
  write_json(self.p.home/'same-day-sources/old-input.json',{'audio':{'state':'no_entries'}})
  write_json(self.p.audio_archive/'latest.json',{'days':{day:{'path':day+'/test.json'},late:{'path':late+'/test.json'}}})
  result=reading_results(self.p)
  self.assertEqual(result['pendingAudioDates'],[late,day])
  # A new input receipt includes audio, so old warning disappears.
  write_json(self.p.home/'same-day-sources/old-input.json',{'audio':{'state':'available','fingerprint':'new'}})
  self.assertEqual(reading_results(self.p)['pendingAudioDates'],[late])

 def test_quote_card_requires_exact_excerpt_and_current_delivery(self):
  from soundlog_memory import reading_cards
  day=self.f['date']
  catalog={day:'first'}
  quote=self.f['evidence'][0]['quote']
  item={'kind':'quote','title':'摘句','context':'谈话','reading':'解读','quote':quote,
        'history':[{'text':'记录','factIds':[self.f['id']]}]}
  cards=reading_cards.edit_cards({}, {'excerpt':item}, {self.f['id']:self.f}, catalog)
  self.assertEqual(reading_cards.for_reader(cards,catalog)[0]['quote'],quote)
  self.assertEqual(reading_cards.for_reader(cards,{day:'updated'}),[])
  item['quote']='没有出现在来源中的原话'
  with self.assertRaises(ValueError):
   reading_cards.edit_cards({}, {'excerpt':item}, {self.f['id']:self.f}, catalog)
