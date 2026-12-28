#!/usr/bin/env python3
"""Loopback-only workbench with persistent agent-question queue."""
import argparse
from collections import deque
import json
import mimetypes
import re
import secrets
import subprocess
import threading
import time
import soundlog_daily_runner as daily_runner
import fod_overview
import fod_devices
import fod_backup
import fod_search
import fod_answer
import fod_scope
import fod_memory_settings
import fod_daily_queue
from launch_soundlog import WORKBENCH_VERSION
from soundlog_memory import agent_runner, cli_diagnostics, delivery_lookup, garmin_events, meeting_refiner, memory_lookup, mount_trigger, product_view, question_runner, workbench_view
from soundlog_memory.fod_worklog import WorkLogWorkbench
from soundlog_memory.store import write_json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, unquote
from soundlog_memory.pipeline import Pipeline
from soundlog_memory.library_tools import library, ask
from soundlog_memory.scenes import digest_bytes

UI_ROOT = Path(__file__).resolve().parent.parent/'界面/workbench'



def markdown_html(text):
 import html
 def inline(line):
  escaped=html.escape(line)
  escaped=re.sub(r'`([^`]+)`',r'<code>\1</code>',escaped)
  escaped=re.sub(r'\*\*([^*]+)\*\*',r'<strong>\1</strong>',escaped)
  def link(m):
   target=html.unescape(m.group(2))
   if target.startswith('/') or ':' in target or target.startswith('\\'):return m.group(0)
   return '<a href="'+html.escape(target,quote=True)+'">'+m.group(1)+'</a>'
  return re.sub(r'\[([^\]]+)\]\(([^)]+)\)',link,escaped)
 def is_table_sep(line):
  cells=[c.strip() for c in line.strip().strip('|').split('|')]
  return bool(cells) and all(re.fullmatch(r':?-{3,}:?',c) for c in cells)
 lines=[];raw_lines=text.splitlines();code=False;i=0
 while i<len(raw_lines):
  line=raw_lines[i]
  if line.startswith('```'):
   lines.append('</pre>' if code else '<pre>');code=not code;i+=1;continue
  if code:lines.append(html.escape(line));i+=1;continue
  anchor=re.fullmatch(r'<a id="([a-zA-Z0-9_-]+)"></a>',line)
  if anchor:lines.append('<a id="'+anchor[1]+'"></a>');i+=1;continue
  heading=re.match(r'^(#{1,6}) (.*)',line)
  if heading:lines.append('<h'+str(len(heading[1]))+'>'+inline(heading[2])+'</h'+str(len(heading[1]))+'>');i+=1;continue
  if line.strip().startswith('|') and i+1<len(raw_lines) and is_table_sep(raw_lines[i+1]):
   headers=[inline(c.strip()) for c in line.strip().strip('|').split('|')]
   table=['<table><thead><tr>'+''.join(f'<th>{h}</th>' for h in headers)+'</tr></thead><tbody>']
   i+=2
   while i<len(raw_lines) and raw_lines[i].strip().startswith('|'):
    cells=[inline(c.strip()) for c in raw_lines[i].strip().strip('|').split('|')]
    table.append('<tr>'+''.join(f'<td>{c}</td>' for c in cells)+'</tr>')
    i+=1
   table.append('</tbody></table>')
   lines.append(''.join(table));continue
  if line.startswith('> '):
   lines.append('<blockquote>'+inline(line[2:])+'</blockquote>');i+=1;continue
  if line.startswith('- '):
   items=[]
   while i<len(raw_lines) and raw_lines[i].startswith('- '):
    items.append('<li>'+inline(raw_lines[i][2:])+'</li>');i+=1
   lines.append('<ul>'+''.join(items)+'</ul>');continue
  if line.strip():lines.append('<p>'+inline(line)+'</p>')
  i+=1
 if code:lines.append('</pre>')
 style='body{font:16px/1.65 system-ui;max-width:1000px;margin:28px auto;padding:18px;color:#242836;background:#fffdf8}pre{white-space:pre-wrap}a{color:#285d48}table{width:100%;border-collapse:collapse;margin:14px 0;font-size:14px}th,td{border:1px solid #e2d9ca;padding:8px 10px;text-align:left;vertical-align:top}th{background:#f3ede2;color:#171f35}blockquote{margin:10px 0;padding:8px 14px;border-left:3px solid #b46245;background:#faf5eb;color:#3a3d49}code{background:#f1ece2;padding:1px 5px;border-radius:4px;font-size:13px}'
 return '<!doctype html><meta charset="utf-8"><style>'+style+'</style>'+''.join(lines)



def handler(root,token):
 pipeline=Pipeline(root);root=pipeline.root;prefix='/'+token
 fod_worklog=WorkLogWorkbench(pipeline.notes,pipeline.home,workspace=pipeline.code.parents[1])
 scope_editor=fod_scope.Editor(pipeline)
 scan_lock=threading.Lock()
 run_lock=threading.Lock()
 answer_lock=threading.Lock()
 memory_answer_lock=threading.Lock()
 question_lock=threading.Lock()
 question_queue=deque()
 question_jobs={}
 question_worker=False
 daily_control_lock=threading.Lock()
 cli_probe_lock=threading.Lock()
 meeting_refine_lock=threading.Lock()
 meeting_refine_active=set()
 manual_daily=None
 manual_daily_date=None
 stop=threading.Event()
 last_access=time.monotonic()

 def start_question(identifier):
  nonlocal question_worker
  if not isinstance(identifier,str) or not re.fullmatch(r'question-[a-f0-9]{24}',identifier):
   raise ValueError('问题编号无效')
  folder=pipeline.home/'questions'/identifier
  if not (folder/'request.json').is_file():raise ValueError('问题不存在')
  if (folder/'answer.json').is_file():return 'answered'
  with question_lock:
   if identifier in question_jobs:return question_jobs[identifier]
   question_queue.append(identifier)
   question_jobs[identifier]='queued'
   if not question_worker:
    question_worker=True
    try:threading.Thread(target=answer_questions,daemon=True).start()
    except RuntimeError:
     question_worker=False
     question_queue.pop()
     question_jobs.pop(identifier)
     raise
  return 'queued'

 def answer_questions():
  nonlocal question_worker
  while True:
   with question_lock:
    if not question_queue:
     question_worker=False
     return
    identifier=question_queue.popleft()
    question_jobs[identifier]='processing'
   try:
    question_runner.solve(pipeline,identifier)
   except (OSError,ValueError,KeyError,TypeError,RuntimeError):
    pass  # The runner persists the failure on the request.
   finally:
    with question_lock:question_jobs.pop(identifier,None)

 def daily_status():
  result=daily_runner.schedule_view(pipeline)
  if manual_daily is not None and manual_daily.poll() is None:
   result['running']=True
   result['runningDate']=manual_daily_date or result.get('targetDate')
  return result

 def start_meeting_refine(date, activity_id):
  meeting_refiner._validate_target(date, activity_id)
  meeting_refiner._find_meeting_spec(pipeline, date, activity_id)
  key=(date, activity_id)
  with meeting_refine_lock:
   current=meeting_refiner.status_view(pipeline, date, activity_id)
   if key in meeting_refine_active or current.get('running'):
    return {**current, 'running':True, 'alreadyRunning':True}
   meeting_refine_active.add(key)
  def run_refine():
   try:
    meeting_refiner.refine_sync(pipeline, date, activity_id)
   except Exception:
    pass
   finally:
    with meeting_refine_lock:
     meeting_refine_active.discard(key)
  try:
   threading.Thread(target=run_refine, daemon=True).start()
  except RuntimeError:
   with meeting_refine_lock:
    meeting_refine_active.discard(key)
   raise
  return {**current, 'state':'running', 'running':True, 'error':None, 'currentAction':'正在启动会议纪要深度梳理…'}

 def pending_wakes():
  folder=pipeline.home/'mount-wakes'
  active=None
  mounted={}
  requests=[]
  for path in folder.glob('*.json'):
   if not re.fullmatch(r'[a-f0-9]{32}\.json',path.name) or path.is_symlink():
    continue
   requests.append(path)
   try:
    sources=json.loads(path.read_text())['sources']
    if active is None:
     active=mount_trigger.mounted_sources(root)
    for name,identity in sources.items():
     if active.get(name) is not None and active[name]==tuple(identity):
      mounted[name]=active[name]
   except (OSError, ValueError, KeyError, TypeError, AttributeError):
    continue
  return mounted,requests

 def start_run(*, wake=False):
  if not run_lock.acquire(blocking=False):
   return 'already_running'
  mounted=None
  requests=[]
  if wake:
   try:
    mounted,requests=pending_wakes()
    if not mounted:
     for path in requests:path.unlink(missing_ok=True)
     run_lock.release()
     return 'no_pending_wake'
   except BaseException:
    run_lock.release()
    raise
  receipt=pipeline.home/'manual-run.json'
  trigger='external_storage' if mounted is not None else 'manual'
  run_id=secrets.token_hex(8)

  def record(**status):
   write_json(receipt,{'trigger':trigger,'runId':run_id,**status})

  def importing():
   record(state='running',resultState='importing_audio')

  def run():
   try:
    record(state='running')
    for path in requests:
     path.unlink(missing_ok=True)
    from soundlog_memory.audio_sources import collect
    if mounted is None:
     with pipeline.lock():
      collect(root,on_copy_start=importing)
    else:
     while True:
      with pipeline.lock():
       active=mount_trigger.mounted_sources(root)
       directories=[path for path,identity in mounted.items() if active.get(path)==identity]
       imports=collect(root,mounted_directories=directories,on_copy_start=importing) if directories else {}
      if not imports.get('waiting'):
       break
      record(state='running',resultState='waiting_for_mounted_audio')
      if stop.wait(10):
       return
    while True:
     record(state='running')
     result=pipeline.start()
     if result['state']!='waiting_for_stable_files':
      break
     record(state='running',resultState=result['state'])
     if stop.wait(10):
      return
    record(state='completed' if result['complete'] else 'waiting',resultState=result['state'],
           updatedDates=result.get('updatedDates',[]),archiveIndex=result.get('archiveIndex'))
   except Exception as error:
    record(state='failed',error=str(error))
   finally:
    run_lock.release()

  try:
   threading.Thread(target=run,daemon=True).start()
  except RuntimeError:
   run_lock.release()
   raise
  return 'started'

 class Handler(BaseHTTPRequestHandler):
  def log_message(self,*args):pass
  def allowed(self):
   host=self.headers.get('Host','');port=self.server.server_port
   expected={f'127.0.0.1:{port}',f'localhost:{port}'}
   if host not in expected:return False
   origin=self.headers.get('Origin')
   if origin and origin not in {'http://'+x for x in expected}:return False
   path=urlsplit(self.path).path
   if path==prefix or path.startswith(prefix+'/'):
    nonlocal last_access
    last_access=time.monotonic()
   return True
  def reply(self,code,data,kind='application/json; charset=utf-8',extra_headers=None):
   body=data if isinstance(data,bytes) else json.dumps(data,ensure_ascii=False).encode()
   self.send_response(code);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(body)))
   self.send_header('Cache-Control','no-store');self.send_header('Referrer-Policy','no-referrer');self.send_header('X-Content-Type-Options','nosniff')
   self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; media-src 'self' blob:; frame-src 'self'; base-uri 'none'; frame-ancestors 'self'")
   for hk,hv in (extra_headers or {}).items():
    self.send_header(hk,hv)
   self.end_headers();self.wfile.write(body)
  def do_GET(self):
   if not self.allowed():self.send_error(404);return
   url=urlsplit(self.path);path=url.path
   try:
    if path==prefix:
     self.send_response(302);self.send_header('Location',prefix+'/');self.end_headers();return
    if path==prefix+'/':self.reply(200,(UI_ROOT/'product.html').read_bytes(),'text/html; charset=utf-8');return
    if path==prefix+'/debug':
     self.send_response(302);self.send_header('Location',prefix+'/debug/');self.end_headers();return
    if path==prefix+'/debug/':self.reply(200,(UI_ROOT/'index.html').read_bytes(),'text/html; charset=utf-8');return
    if path.startswith(prefix+'/api/fod/'):
     params=parse_qs(url.query)
     param=lambda key:params.get(key,[''])[0]
     if path==prefix+'/api/fod/reminders':
      self.reply(200,daily_runner.reminders(pipeline));return
     if path==prefix+'/api/fod/memory':
      self.reply(200,fod_memory_settings.state_view(pipeline));return
     if path==prefix+'/api/fod/storage-actions':
      self.reply(200,fod_backup.view(pipeline,include_devices=param('devices')=='1'));return
     if path==prefix+'/api/fod/coverage':
      self.reply(200,fod_devices.coverage(pipeline));return
     if path==prefix+'/api/fod/storage':
      scan=param('scan')=='1'
      if scan and not scan_lock.acquire(blocking=False):
       self.reply(409,{'error':'正在统计，请稍后再试。'});return
      try:self.reply(200,fod_overview.storage(pipeline,scan))
      finally:
       if scan:scan_lock.release()
      return
     if path==prefix+'/api/fod/work-models':
      self.reply(200,{'models':fod_answer.installed_models()});return
     if path==prefix+'/api/fod/tasks':
      data=fod_overview.tasks(pipeline)
      data["yesterday"]=fod_overview.yesterday_status(pipeline)
      data["history"]=fod_overview.delivery_history(pipeline)
      try:
       daily_task=next((row for row in data['tasks'] if row['kind']=='daily'),{})
       engine=daily_runner._configured_cli(daily_runner._agent_config(pipeline))
       available=bool(agent_runner._executable(engine))
       if daily_task.get('failedStep')=='ledger':
        import fod_daily_flow
        available=available and bool(fod_daily_flow._find_memory_runner(pipeline))
       data['engineAvailable']=available
      except fod_overview.ERRORS+(IndexError,):
       data['engineAvailable']=None
      self.reply(200,data);return
     if path==prefix+'/api/fod/months':
      self.reply(200,{'months':fod_worklog.months()});return
     if path==prefix+'/api/fod/month':
      self.reply(200,fod_worklog.read_month(param('month')));return
    if path==prefix+'/api/garmin-health':
     from soundlog_memory.garmin_health import read
     self.reply(200,read(pipeline.notes));return
    if path==prefix+'/api/garmin-events/options':
     self.reply(200,{'options':garmin_events.options()});return
    if path==prefix+'/api/products':
     self.reply(200,daily_runner.reading_results(pipeline));return
    if path==prefix+'/api/delivery-search':
     params=parse_qs(url.query)
     query=lambda name, default=None:params.get(name,[default])[0]
     result=delivery_lookup.search(pipeline,query('q'),query('from'),query('to'),int(query('offset','0')))
     self.reply(200,result);return
    if path.startswith(prefix+'/assets/'):
     name=path[len(prefix+'/assets/'):]
     if name not in {'app.css','app.js','personal.js','product.css','product.js','fod.css','fod.js'}:raise ValueError('界面资源不存在')
     self.reply(200,(UI_ROOT/name).read_bytes(),'text/css; charset=utf-8' if name.endswith('.css') else 'text/javascript; charset=utf-8');return
    if path.startswith(prefix+'/audio/'):
     self.send_audio(path[len(prefix+'/audio/'):]);return
    if path==prefix+'/api/audio':
     from soundlog_memory.audio_access import open_verified,interval
     identifier=parse_qs(url.query).get('id',[''])[0]
     handle,row,size=open_verified(root,identifier)
     handle.close();self.reply(200,{**interval(row),'id':identifier,'bytes':size,'url':prefix+'/audio/'+identifier});return
    if path==prefix+'/api/voice':
     from soundlog_memory.voice_calibration import state
     self.reply(200,state(root));return
    if path==prefix+'/api/me':
     from soundlog_memory.voice_calibration import my_view
     self.reply(200,my_view(root));return
    if path==prefix+'/api/personal':
     from soundlog_memory.personal_items import view
     self.reply(200,view(root));return
    if path==prefix+'/api/health':
     import hashlib
     self.reply(200,{'application':'soundlog-workbench','version':WORKBENCH_VERSION,'rootKey':hashlib.sha256(str(root).encode()).hexdigest()[:24]});return
    if path==prefix+'/api/history':
     from soundlog_memory.processing_history import history
     self.reply(200,history(pipeline));return
    if path==prefix+'/api/audio-sources':
     from soundlog_memory.audio_sources import settings
     self.reply(200,settings(root));return
    if path==prefix+'/api/agent-settings':
     self.reply(200,agent_runner.settings_view(pipeline));return
    if path==prefix+'/api/daily-publishing/work-log':
     self.reply(200,daily_runner.check_work_log(pipeline,parse_qs(url.query).get('date',[None])[0]));return
    if path==prefix+'/api/daily-publishing/clis':
     self.reply(200,{'clis':cli_diagnostics.scan(pipeline)});return
    if path==prefix+'/api/daily-publishing/live':
     with daily_control_lock:
      manual_alive=manual_daily is not None and manual_daily.poll() is None
      manual_day=manual_daily_date if manual_alive else None
     self.reply(200,daily_runner.live_progress(pipeline,running_override=manual_alive,running_date=manual_day));return
    if path==prefix+'/api/meeting-minutes/status':
     params=parse_qs(url.query)
     day=params.get('date',[''])[0]
     aid=params.get('activityId',[''])[0]
     if day and aid:
      self.reply(200,meeting_refiner.status_view(pipeline,day,aid));return
     self.reply(200,{'items':meeting_refiner.all_statuses(pipeline)});return
    if path==prefix+'/api/meeting-minutes/live':
     params=parse_qs(url.query)
     day=params.get('date',[''])[0] or None
     aid=params.get('activityId',[''])[0] or None
     self.reply(200,meeting_refiner.live_progress(pipeline,date=day,activity_id=aid));return
    if path==prefix+'/api/meeting-minutes/export':
     from urllib.parse import quote
     params=parse_qs(url.query)
     day=params.get('date',[''])[0]
     aid=params.get('activityId',[''])[0]
     filename,md_text,saved_rel=meeting_refiner.export_markdown(pipeline,day,aid,save_copy=True)
     headers={'Content-Disposition':f'attachment; filename="minutes.md"; filename*=UTF-8\'\'{quote(filename)}'}
     if saved_rel:headers['X-Saved-Path']=quote(saved_rel)
     self.reply(200,md_text.encode('utf-8'),'text/markdown; charset=utf-8',extra_headers=headers);return
    if path==prefix+'/api/daily-publishing':
     with daily_control_lock:
      self.reply(200,daily_status())
     return
    if path==prefix+'/api/audio-imports':
     p=pipeline.home/'audio-import-receipt.json'
     self.reply(200,json.loads(p.read_text()) if p.exists() else {'copied':0,'duplicates':0,'skipped':0,'notes':[]});return
    if path==prefix+'/api/run-status':
     manual=pipeline.home/'manual-run.json'
     status=json.loads(manual.read_text()) if manual.exists() else {}
     phase=pipeline.audio_state()['state']
     running=run_lock.locked()
     result_state=status.get('resultState')
     if running:
      state='running'
      if result_state=='importing_audio':
       message='正在校验并导入录音…'
      elif phase=='archiving_audio':
       message='正在校验按天归档…'
      elif phase=='processing_audio':
       message='正在转写、分析声音并对齐原文…'
      elif result_state=='waiting_for_mounted_audio':
       message='正在等待外部录音写入完成…'
      elif result_state=='waiting_for_stable_files':
       message='正在等待录音文件稳定…'
      else:
       message='正在检查录音来源…'
     elif status.get('state')=='failed':
      state='failed';message='录音处理或归档未完成，可重试。'
     elif status.get('state')=='completed' and phase=='idle' and not pipeline.inventory():
      state='completed';message='本机录音处理与按天归档已完成。'
     elif status.get('state')=='waiting':
      state='waiting';message='仍有待处理录音，可再次启动处理。'
     else:
      state='idle';message=''
     analysis=daily_runner.active_analysis(pipeline)
     with daily_control_lock:
      manual_alive=manual_daily is not None and manual_daily.poll() is None
      manual_day=manual_daily_date if manual_alive else None
     live=daily_runner.live_progress(pipeline,running_override=manual_alive,running_date=manual_day,limit=1)
     monitor_summary={k:live[k] for k in ('running','date','state','stage','stageIndex','stageLabel',
                                          'health','healthLabel','elapsedSeconds','idleSeconds',
                                          'toolCalls','errorCount','currentAction','engine')}
     mm_live=meeting_refiner.live_progress(pipeline,limit=1)
     mm_summary={k:mm_live[k] for k in ('running','date','activityId','title','state','stage','stageIndex','stageLabel',
                                        'health','healthLabel','elapsedSeconds','idleSeconds',
                                        'toolCalls','errorCount','currentAction','engine')}
     pointer=pipeline.delivery/'product-views/latest.json'
     revision=json.loads(pointer.read_text())['id'] if pointer.exists() else None
     self.reply(200,{'state':state,'phase':phase,'analysisDate':analysis['date'] if analysis else None,
                     'publishMonitor':monitor_summary,
                     'meetingMonitor':mm_summary,
                     'productsRevision':revision,'message':message,'agentPrompt':None,
                     'updatedDates':status.get('updatedDates',[]),
                     'trigger':status.get('trigger'),'resultState':status.get('resultState'),
                     'runId':status.get('runId'),
                     'mountWake':not running and bool(pending_wakes()[0])});return
    if path==prefix+'/api/workbench':self.reply(200,workbench_view.overview(pipeline));return
    if path==prefix+'/api/day':self.reply(200,workbench_view.day_view(pipeline,parse_qs(url.query).get('date',[''])[0]));return
    if path==prefix+'/api/tasks':
     p=pipeline.delivery/'task-graph.json';self.reply(200,json.loads(p.read_text()) if p.exists() else {'tasks':[],'links':[]});return
    if path==prefix+'/api/knowledge':
     result=workbench_view.derived(pipeline.delivery)
     ids={fid for item in result.get('intents',[])+result.get('topics',[]) for fid in item.get('factIds',[])}
     result['referencedFacts']=[f for f in library(pipeline.delivery) if f['id'] in ids] if ids else []
     self.reply(200,result);return
    if path==prefix+'/api/connections':self.reply(200,workbench_view.connections(pipeline));return
    if path==prefix+'/api/reviews':self.reply(200,workbench_view.reviews(pipeline.delivery));return
    if path==prefix+'/api/search':
     query=parse_qs(url.query).get('q',[''])[0].strip()
     if not query or len(query)>200:raise ValueError('请输入1至200字的检索词')
     from soundlog_mcp import call
     self.reply(200,call(root,'soundlog_search',{'query':query}));return
    if path==prefix+'/api/questions':
     rows=[]
     for folder in sorted((pipeline.home/'questions').glob('question-*')):
      request=json.loads((folder/'request.json').read_text());answer_path=folder/'answer.json';status_path=folder/'status.json'
      status=json.loads(status_path.read_text()) if status_path.exists() else {'state':'awaiting_agent'}
      answer=json.loads(answer_path.read_text()) if answer_path.exists() else None
      retrieval=folder/'retrieval.json'
      if retrieval.exists():
       extra=json.loads(retrieval.read_text());request={**request,'facts':request['facts']+extra['facts'],'rawEvidence':request.get('rawEvidence',[])+extra['rawEvidence']}
      sources={e['id']:e for f in request['facts'] for e in f['evidence']}
      for part in request.get('rawEvidence',[]):sources.update({e['id']:e for e in part['matches']})
      with question_lock:active=question_jobs.get(folder.name)
      if answer:state='answered'
      elif active:state=active
      elif status['state']=='processing' and not question_runner.is_solving(folder):state='interrupted'
      else:state=status['state']
      rows.append({'createdAt':(folder/'request.json').stat().st_mtime,'sources':sources,'id':folder.name,'question':request['question'],'state':state,'error':status.get('error') if state=='failed' else None,'answer':answer})
     self.reply(200,sorted(rows,key=lambda r:r['createdAt'],reverse=True));return
    if path==prefix+'/api/overview':
     catalog=json.loads((pipeline.delivery/'catalog.json').read_text());links=[{'title':'全部日期检索','path':'index.html'},{'title':'事项跟踪','path':'task-tracking.md'}]
     for day,bundle in sorted(catalog['days'].items()):links.append({'title':day+' 每日首页','path':bundle+'/'+day+'/README.md'})
     p=pipeline.delivery/'derived/latest.json'
     if p.exists():links.append({'title':'知识、脑图、规整与写作','path':'derived/'+json.loads(p.read_text())['id']+'/README.md'})
     if (pipeline.delivery/'reviews/README.md').exists():links.append({'title':'跨天与每周复盘','path':'reviews/README.md'})
     graph=pipeline.delivery/'task-graph.json';tasks=json.loads(graph.read_text())['tasks'] if graph.exists() else []
     self.reply(200,{'links':links,'tasks':[t for t in tasks if t['links']]});return
    if path.startswith(prefix+'/files/'):
     rel=unquote(path[len(prefix+'/files/'):]);file=(pipeline.delivery/rel).resolve()
     if not file.is_relative_to(pipeline.delivery.resolve()) or not file.is_file():raise ValueError('文件不存在或越界')
     # Verify bundles against their declared immutable checksum before serving.
     parent=file.parent
     while parent!=pipeline.delivery:
      receipt=parent/'receipt.json'
      if receipt.exists():
       metadata=json.loads(receipt.read_text());name=str(file.relative_to(parent))
       if name!='receipt.json' and metadata.get('artifacts',{}).get(name)!=digest_bytes(file):raise ValueError('交付工件校验失败')
       break
      parent=parent.parent
     kind=mimetypes.guess_type(file.name)[0] or 'text/plain'
     if file.suffix=='.md':
      text=file.read_text();self.reply(200,markdown_html(text).encode(),'text/html; charset=utf-8')
     else:self.reply(200,file.read_bytes(),kind+'; charset=utf-8')
     return
    self.send_error(404)
   except (OSError,ValueError,KeyError,TypeError,RuntimeError) as e:self.reply(400,{'error':str(e)})
  def do_HEAD(self):
   if not self.allowed():self.send_error(404);return
   path=urlsplit(self.path).path
   if not path.startswith(prefix+'/audio/'):self.send_error(404);return
   try:self.send_audio(path[len(prefix+'/audio/'):],head=True)
   except (OSError,ValueError,KeyError) as error:self.reply(400,{'error':str(error)})
  def send_audio(self,identifier,head=False):
   from soundlog_memory.audio_access import open_verified,byte_range
   handle,row,size=open_verified(root,identifier)
   with handle:
    try:start,end,status=byte_range(self.headers.get('Range'),size)
    except ValueError:
     self.send_response(416);self.send_header('Content-Range','bytes */'+str(size));self.send_header('Content-Length','0');self.end_headers();return
    self.send_response(status);self.send_header('Content-Type',mimetypes.guess_type(row['sourceFile'])[0] or 'application/octet-stream')
    self.send_header('Accept-Ranges','bytes');self.send_header('Content-Length',str(end-start+1))
    self.send_header('Cache-Control','no-store');self.send_header('Referrer-Policy','no-referrer');self.send_header('X-Content-Type-Options','nosniff')
    if status==206:self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
    self.end_headers()
    if head:return
    handle.seek(start);remaining=end-start+1
    try:
     while remaining:
      chunk=handle.read(min(65536,remaining))
      if not chunk:break
      self.wfile.write(chunk);remaining-=len(chunk)
    except (BrokenPipeError,ConnectionResetError):pass
  def do_POST(self):
   if not self.allowed():self.send_error(404);return
   path=urlsplit(self.path).path
   if path==prefix+'/api/fod/storage-actions':
    try:
     length=int(self.headers.get('Content-Length','0'))
     if self.headers.get_content_type()!='application/json' or not 0<length<=4096:
      raise ValueError('只接受本机页面的 JSON 请求。')
     request=json.loads(self.rfile.read(length))
     result=fod_backup.start(pipeline,request,lambda work:threading.Thread(target=work,daemon=True).start())
     self.reply(202,result)
    except BlockingIOError:
     self.reply(409,{'error':'已有储存任务正在运行。'})
    except fod_backup.ERRORS as error:
     self.reply(400,{'error':str(error)})
    return
   if path in {prefix+'/api/'+name for name in ('garmin-events','memory-search','memory-excerpt','memory-explain')}:
    action=path.rsplit('/',1)[-1]
    model_lock=False
    try:
     length=int(self.headers.get('Content-Length','0'))
     if self.headers.get_content_type()!='application/json' or not 0<length<=4096:
      raise ValueError('只接受本机页面的 JSON 请求。')
     body=json.loads(self.rfile.read(length))
     if action=='garmin-events':result=garmin_events.query(pipeline.notes,body)
     elif action=='memory-search':result=memory_lookup.search(pipeline.notes,body)
     elif action=='memory-excerpt':result=memory_lookup.open_excerpt(pipeline.notes,body)
     else:
      if not isinstance(body,dict) or body.pop('allowModel',None) is not True:
       raise ValueError('请先确认将匹配片段交给已配置的模型整理。')
      model_lock=memory_answer_lock.acquire(blocking=False)
      if not model_lock:
       self.reply(409,{'error':'已有一项记忆整理正在运行。'});return
      result=memory_lookup.explain(pipeline,body)
     self.reply(200,result)
    except (ValueError,TypeError) as error:self.reply(400,{'error':str(error)})
    except OSError:self.reply(409,{'error':'本机来源暂不可读，请重试。'})
    except RuntimeError as error:self.reply(502,{'error':str(error)})
    finally:
     if model_lock:memory_answer_lock.release()
    return
   scope_prefix=prefix+'/api/fod/scope/'
   if urlsplit(self.path).path.startswith(scope_prefix):
    try:
     action=urlsplit(self.path).path[len(scope_prefix):]
     length=int(self.headers.get('Content-Length','0'))
     if self.headers.get_content_type()!='application/json' or not 0<length<=1536 or self.headers.get('Range'):
      raise ValueError()
     result=scope_editor.dispatch(action,json.loads(self.rfile.read(length)))
    except fod_overview.ERRORS+(IndexError,subprocess.SubprocessError,fod_scope.wave.Error,EOFError):
     self.reply(409,{'error':'来源不可用、范围已变化或片段无法核实，请重新选择。'});return
    if action=='clip':self.reply(200,result,'audio/wav')
    else:self.reply(200,result)
    return
   # This read-only POST keeps queries out of URLs. Each source checks
   # its own location. All writing endpoints still require check_location.
   if path==prefix+'/api/fod/work-answer':
    acquired=False
    try:
     length=int(self.headers.get('Content-Length','0'))
     if self.headers.get_content_type()!='application/json' or not 0<length<=4096:
      raise ValueError()
     payload=json.loads(self.rfile.read(length))
     if isinstance(payload,dict) and payload.get('model'):
      acquired=memory_answer_lock.acquire(blocking=False)
      if not acquired:
       self.reply(409,{'error':'本机模型正在整理，请稍后重试。'});return
     result,files=fod_answer.answer(pipeline,payload)
     if files:result['watch']=scope_editor.issue('watch',files)
     self.reply(200,result)
    except fod_overview.ERRORS:
     self.reply(400,{'error':'问题无效或工作范围已变化，请重新核对。'})
    finally:
     if acquired:memory_answer_lock.release()
    return
   if urlsplit(self.path).path==prefix+'/api/fod/work-search':
    try:
     length=int(self.headers.get('Content-Length','0'))
     if self.headers.get_content_type()!='application/json' or not 0<length<=1024:
      raise ValueError()
     files={}
     result=fod_search.search(pipeline,json.loads(self.rfile.read(length)),files)
     if files:result['watch']=scope_editor.issue('watch',files)
    except fod_overview.ERRORS:
     self.reply(400,{'error':'请仅输入工作关键词。'});return
    self.reply(200,result);return
   path=urlsplit(self.path).path
   try:pipeline.check_location(require_memory=path not in (prefix+'/api/run',prefix+'/api/audio-sources'))
   except (OSError,ValueError,KeyError):
    self.reply(409,{'error':'数据目录失联或已切换，请检查位置并重启工作台。'});return
   nonlocal manual_daily, manual_daily_date
   if path.startswith(prefix+'/api/fod/'):
    try:
     length=int(self.headers.get('Content-Length','0'))
     maximum=16*1024*1024 if path==prefix+'/api/fod/save-month' else 16384
     if self.headers.get_content_type()!='application/json' or not 0<length<=maximum:
      raise ValueError('工作日志请求格式无效。')
     body=json.loads(self.rfile.read(length))
     if not isinstance(body,dict):raise ValueError('工作日志请求格式无效。')
     if path==prefix+'/api/fod/execute':
      result=fod_worklog.execute(**body)
     elif path==prefix+'/api/fod/reminders/dismiss':
      result=daily_runner.dismiss_reminders(pipeline,body.get('changes'))
     elif path==prefix+'/api/fod/save-month':
      result=fod_worklog.save_month(**body)
     elif path==prefix+'/api/fod/open' and body.get('app')=='obsidian':
      subprocess.run(['/usr/bin/open',fod_worklog.obsidian_uri()],check=True,timeout=12,capture_output=True)
      result={'opened':True}
     elif path==prefix+'/api/fod/memory/sources/scan':
      result=fod_memory_settings.scan_sources(pipeline)
     elif path==prefix+'/api/fod/memory/sources/toggle':
      result=fod_memory_settings.toggle_source(pipeline,body.get('id'),body.get('enabled'))
     elif path==prefix+'/api/fod/memory/sources/add':
      result=fod_memory_settings.add_source(
       pipeline,
       name=body.get('name',''),
       path=body.get('path',''),
       kind=body.get('kind','generic-dir'),
       description=body.get('description',''),
      )
     elif path==prefix+'/api/fod/memory/sources/delete':
      result=fod_memory_settings.delete_source(pipeline,body.get('id'))
     elif path==prefix+'/api/fod/memory/run-ledger':
      with daily_control_lock:
       status=daily_status()
       if status.get('schedulerIssue'):
        self.reply(409,{'error':'未能确认定时状态，请重新读取后再试。'});return
       if pipeline.notes is None:raise ValueError('未找到正式 FarmersMemory 笔记目录')
       day=body.get('date') or status.get('targetDate')
       if not isinstance(day,str):raise ValueError('日期无效')
       queued=fod_daily_queue.enqueue(pipeline,[day],trigger='manual',step='ledger',start_worker=True)
       self.reply(202,{'accepted':True,'step':'ledger','date':day,'added':queued['added'],'skipped':queued['skipped'],'daily':daily_status()});return
     elif path==prefix+'/api/fod/open':
      apps={
       'farmland':pipeline.programs['farmland']/'releases/Farmland.app',
      }
      app=apps.get(body['app'])
      if app is None or not app.is_dir():raise ValueError('未找到已安装的管理应用。')
      subprocess.run(['/usr/bin/open','-a',str(app)],check=True,timeout=12,capture_output=True)
      result={'opened':True}
     else:
      self.send_error(404);return
     self.reply(200,result)
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,subprocess.SubprocessError) as error:
     self.reply(400,{'error':str(error)})
    return
   if urlsplit(self.path).path==prefix+'/api/reading-reminder':
    from soundlog_memory.reading_reminder import create
    try:
     length=int(self.headers.get('Content-Length','0'))
     if not 0<length<=4096:raise ValueError('提醒请求长度无效')
     payload=json.loads(self.rfile.read(length))
     self.reply(200,create(payload['title'],payload['when']))
    except (KeyError,TypeError,ValueError) as error:self.reply(400,{'error':str(error)})
    return
   if urlsplit(self.path).path==prefix+'/api/meeting-minutes/refine':
    try:
     length=int(self.headers.get('Content-Length','0'))
     if not 0<length<=2048:raise ValueError('会议纪要请求长度无效')
     body=json.loads(self.rfile.read(length))
     if not isinstance(body,dict):raise ValueError('会议纪要请求格式无效')
     self.reply(202,start_meeting_refine(body.get('date',''),body.get('activityId','')))
    except (OSError,ValueError,KeyError,TypeError,RuntimeError) as error:
     self.reply(400,{'error':str(error)})
    return
   if urlsplit(self.path).path==prefix+'/api/meeting-minutes/cancel':
    try:
     length=int(self.headers.get('Content-Length','0'))
     if not 0<length<=2048:raise ValueError('中止请求长度无效')
     body=json.loads(self.rfile.read(length))
     if not isinstance(body,dict):raise ValueError('中止请求格式无效')
     self.reply(200,meeting_refiner.cancel_refine(pipeline,body.get('date',''),body.get('activityId','')))
    except (OSError,ValueError,KeyError,TypeError,RuntimeError) as error:
     self.reply(400,{'error':str(error)})
    return
   if urlsplit(self.path).path==prefix+'/api/meeting-minutes/export':
    try:
     length=int(self.headers.get('Content-Length','0'))
     if not 0<length<=2048:raise ValueError('导出请求长度无效')
     body=json.loads(self.rfile.read(length))
     if not isinstance(body,dict):raise ValueError('导出请求格式无效')
     save_copy=bool(body.get('saveCopy',True))
     res=meeting_refiner.export_markdown_result(pipeline,body.get('date',''),body.get('activityId',''),save_copy=save_copy)
     self.reply(200,{'filename':res['filename'],'savedPath':res['savedPath'],'markdown':res['markdown'],'conflictPreserved':res['conflictPreserved']})
    except (OSError,ValueError,KeyError,TypeError,RuntimeError) as error:
     self.reply(400,{'error':str(error)})
    return
   if path in (prefix+'/api/daily-publishing/clis/verify-agy', prefix+'/api/daily-publishing/clis/verify-workbuddy'):
    probe=cli_diagnostics.verify_workbuddy_command if path.endswith('verify-workbuddy') else cli_diagnostics.verify_agy_command
    if not cli_probe_lock.acquire(blocking=False):
     self.reply(409,{'error':'正在验证后台命令'});return
    try:
     self.reply(200,probe(pipeline))
    except (OSError,ValueError) as error:
     self.reply(400,{'error':str(error)})
    finally:cli_probe_lock.release()
    return
   if urlsplit(self.path).path==prefix+'/api/daily-publishing/queue':
    try:
     length=int(self.headers.get('Content-Length','0'))
     if not 0<length<=8192:raise ValueError('队列请求长度无效')
     req=json.loads(self.rfile.read(length))
     if not isinstance(req,dict):raise ValueError('队列请求格式无效')
     action=req.get('action')
     with daily_control_lock:
      if action in ('enqueue','catchup'):
       if action=='catchup':
        status=fod_overview.yesterday_status(pipeline)
        if not status['canRetry'] or req.get('dates')!=[status['date']] or req.get('step','all')!='all':
         raise ValueError('昨日状态已变化，请刷新后核对。')
       if pipeline.notes is None:raise ValueError('未找到正式 FarmersMemory 笔记目录')
       dates=req.get('dates')
       step=req.get('step','all')
       cli=daily_runner._configured_cli(daily_runner._agent_config(pipeline))
       if not agent_runner._executable(cli,search_path=agent_runner.background_path()):
        raise ValueError(f'本机找不到 {agent_runner.PUBLISH_AGENTS[cli]} CLI，请检查发布设置。')
       res=fod_daily_queue.enqueue(pipeline,dates,trigger='manual',step=step,start_worker=True)
       self.reply(202,res);return
      if action=='stop':
       pause_q=bool(req.get('pauseQueue',True))
       if manual_daily is not None and manual_daily.poll() is None:
        try:manual_daily.terminate()
        except OSError:pass
       res=fod_daily_queue.stop_current(pipeline,pause_queue=pause_q)
       manual_daily=None;manual_daily_date=None
       self.reply(200,{**res,'daily':daily_status()});return
      if action in ('pause','resume'):
       qv=fod_daily_queue.set_paused(pipeline,paused=(action=='pause'),resume_worker=True)
       self.reply(200,{'queue':qv,'daily':daily_status()});return
      if action=='remove':
       qv=fod_daily_queue.remove_item(pipeline,req.get('id',''))
       self.reply(200,{'queue':qv,'daily':daily_status()});return
      if action=='clear':
       qv=fod_daily_queue.clear_pending(pipeline)
       self.reply(200,{'queue':qv,'daily':daily_status()});return
      if action=='reset-pipeline':
       res=fod_daily_queue.reset_stale_pipeline(pipeline)
       self.reply(200,{**res,'daily':daily_status()});return
      raise ValueError('不支持的队列操作')
    except (OSError,ValueError,KeyError,TypeError,RuntimeError) as error:
     self.reply(400,{'error':str(error)})
    return
   if urlsplit(self.path).path==prefix+'/api/daily-publishing':
    try:
     length=int(self.headers.get('Content-Length','0'))
     if not 0<length<=2048:raise ValueError('每日发布设置长度无效')
     request=json.loads(self.rfile.read(length))
     if not isinstance(request,dict):raise ValueError('每日发布请求无效')
     with daily_control_lock:
      status=daily_status()
      if status.get('schedulerIssue'):
       self.reply(409,{'error':'未能确认定时状态，请重新读取后再试。'});return
      if status['running']:
       self.reply(409,{'error':'已有每日发布正在运行'});return
      if request.get('action')=='retry' and set(request)=={'action','retry'}:
       try:
        manual_daily,manual_daily_date=fod_overview.retry_daily(pipeline,request['retry'],daily_runner.start_manual)
       except fod_overview.ERRORS+(subprocess.SubprocessError,StopIteration):
        self.reply(409,{'error':'任务已变化、正在处理或发布入口不可用，请刷新状态。'});return
       self.reply(202,{'accepted':True});return
      if request.get('action')=='run' and set(request) in ({'action'},{'action','date'}):
       if pipeline.notes is None:raise ValueError('未找到正式 FarmersMemory 笔记目录')
       day=request.get('date')
       if 'date' in request and not isinstance(day,str):raise ValueError('日期无效')
       manual_daily=daily_runner.start_manual(pipeline,day)
       manual_daily_date=day
       self.reply(202,daily_status());return
      if set(request) not in ({'enabled','time'},{'enabled','time','cli'}):
       raise ValueError('每日发布设置无效')
      self.reply(200,daily_runner.save_schedule(pipeline,**request))
    except (OSError,ValueError,KeyError,TypeError,RuntimeError) as error:
     self.reply(400,{'error':str(error)})
    return
   if urlsplit(self.path).path==prefix+'/api/delivery-answer':
    if not answer_lock.acquire(blocking=False):
     self.reply(409,{'error':'已有一个问题正在回答'});return
    try:
     length=int(self.headers.get('Content-Length','0'))
     if not 0<length<=16384:raise ValueError('请求长度无效')
     body=json.loads(self.rfile.read(length))
     if not isinstance(body,dict):raise ValueError('问答请求无效')
     self.reply(200,delivery_lookup.answer(pipeline,body.get('question'),body.get('from'),body.get('to')))
    except (ValueError,TypeError) as error:self.reply(400,{'error':str(error)})
    except RuntimeError as error:self.reply(502,{'error':str(error)})
    except (OSError,KeyError):self.reply(500,{'error':'读取已发布成果失败'})
    finally:answer_lock.release()
    return
   if urlsplit(self.path).path==prefix+'/api/agent-settings':
    try:
     length=int(self.headers.get('Content-Length','0'))
     if not 0<length<=2048:raise ValueError('设置长度无效')
     self.reply(200,agent_runner.save_settings(pipeline,json.loads(self.rfile.read(length))))
    except (OSError,ValueError,KeyError,TypeError) as error:self.reply(400,{'error':str(error)})
    return
   if urlsplit(self.path).path==prefix+'/api/audio-sources':
    try:
     length=int(self.headers.get('Content-Length','0'))
     if not 0<length<=65536:raise ValueError('设置长度无效')
     from soundlog_memory.audio_sources import save_settings
     with pipeline.lock():result=save_settings(root,json.loads(self.rfile.read(length)))
     self.reply(200,result)
    except (OSError,ValueError,KeyError,TypeError) as error:self.reply(400,{'error':str(error)})
    return
   if urlsplit(self.path).path==prefix+'/api/voice/label':
    try:
     length=int(self.headers.get('Content-Length','0'))
     if not 0<length<=2048:raise ValueError('请求长度无效')
     from soundlog_memory.voice_calibration import label
     request=json.loads(self.rfile.read(length))
     with pipeline.lock():result=label(root,request)
     self.reply(200,result)
    except (OSError,ValueError,KeyError,TypeError) as error:self.reply(400,{'error':str(error)})
    return
   if urlsplit(self.path).path==prefix+'/api/run':
    wake=parse_qs(urlsplit(self.path).query).get('trigger')==['mount']
    self.reply(202,{'state':start_run(wake=wake)});return
   if urlsplit(self.path).path==prefix+'/api/questions/retry':
    try:
     length=int(self.headers.get('Content-Length','0'))
     if not 0<length<=2048:raise ValueError('请求长度无效')
     body=json.loads(self.rfile.read(length))
     self.reply(202,{'state':start_question(body['id'])})
    except (OSError,ValueError,KeyError,TypeError,RuntimeError) as error:self.reply(400,{'error':str(error)})
    return
   if urlsplit(self.path).path!=prefix+'/api/questions':self.send_error(404);return
   try:
    length=int(self.headers.get('Content-Length','0'))
    if not 0<length<=16384:raise ValueError('请求长度无效')
    body=json.loads(self.rfile.read(length))
    if not isinstance(body,dict) or type(body.get('autoAnswer',False)) is not bool:raise ValueError('问答请求无效')
    question=body.get('question','');queries=body.get('queries',[])
    if not isinstance(question,str) or not question.strip() or len(question)>2000 or not isinstance(queries,list) or len(queries)>12 or any(not isinstance(q,str) or len(q)>100 for q in queries):raise ValueError('问题或检索词无效')
    # Agent expands these terms before answering; the phrase alone is not treated as exhaustive retrieval.
    if not queries:queries=question_runner.suggested_terms(question.strip()) if body.get('autoAnswer') else [question.strip()[:100]]
    snapshot=pipeline.scenes if (pipeline.scenes/'latest.json').exists() else None
    with pipeline.lock():result=ask(pipeline.delivery,pipeline.home,question,queries,snapshot,project_root=root)
    if body.get('autoAnswer'):result['state']=start_question(result['id'])
    self.reply(201,result)
   except (OSError,ValueError,KeyError,TypeError,RuntimeError) as e:self.reply(400,{'error':str(e)})
 def stop_after_idle(server):
  while not stop.wait(5):
   if time.monotonic()-last_access<90 or not run_lock.acquire(blocking=False):
    continue
   try:
    with question_lock:pending=bool(question_jobs)
    with meeting_refine_lock:refining=bool(meeting_refine_active)
    if (time.monotonic()-last_access>=90 and not answer_lock.locked()
        and not memory_answer_lock.locked() and not pending and not refining
        and not fod_overview.busy(pipeline.home/'storage-actions.lock')):
     server.shutdown()
     return
   finally:
    run_lock.release()
 Handler.stop_after_idle=staticmethod(stop_after_idle)
 Handler.stop=staticmethod(stop.set)
 Handler._stop=stop
 Handler._run_lock=run_lock
 return Handler


def auto_cold_sync_loop(root, stop_event, run_lock):
 import fod_cold
 from soundlog_memory.pipeline import AUDIO
 last_attempt = 0.0
 while not stop_event.wait(20):
  archive = root / '录音/已归档'
  try:
   if not archive.is_dir() or not any(p.is_file() and p.suffix.lower() in AUDIO for p in archive.iterdir()):
    continue
   if time.monotonic() - last_attempt < 60:
    continue
   if not run_lock.acquire(blocking=False):
    continue
   try:
    last_attempt = time.monotonic()
    result = fod_cold.auto_sync(root)
    if result.get('status') == 'synced' and (result.get('copied') or result.get('pruned')):
     print(f"冷存自动迁移完成：复制 {result['copied']}，清理本机 {result['pruned']}，释放 {result['releasedBytes']} 字节", flush=True)
   finally:
    run_lock.release()
  except Exception:
   pass


def main():
 p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=Path(__file__).resolve().parent.parent);p.add_argument('--port',type=int,default=0);p.add_argument('--reuse-session',action='store_true');a=p.parse_args()
 token=secrets.token_urlsafe(24)
 from fod_storage import sound_root
 previous=sound_root(a.root)/'记忆库/运行/自动管线/hub.json'
 if a.reuse_session and previous.exists():
  parsed=urlsplit(json.loads(previous.read_text())['url']);candidate=parsed.path.strip('/')
  if parsed.hostname!='127.0.0.1' or not re.fullmatch(r'[A-Za-z0-9_-]{24,}',candidate):raise ValueError('旧会话地址无效')
  token=candidate;a.port=a.port or parsed.port
 request_handler=handler(a.root,token)
 server=ThreadingHTTPServer(('127.0.0.1',a.port),request_handler)
 runtime=sound_root(a.root)/'记忆库/运行/自动管线';runtime.mkdir(parents=True,exist_ok=True)
 url=f'http://127.0.0.1:{server.server_port}/{token}/'
 (runtime/'hub.json').write_text(json.dumps({'url':url,'pid':__import__('os').getpid()}));print(url,flush=True)
 threading.Thread(target=request_handler.stop_after_idle,args=(server,),daemon=True).start()
 threading.Thread(target=auto_cold_sync_loop,args=(sound_root(a.root),request_handler._stop,request_handler._run_lock),daemon=True).start()
 try:server.serve_forever()
 except KeyboardInterrupt:pass
 finally:
  request_handler.stop()
  server.server_close()
if __name__=='__main__':main()
