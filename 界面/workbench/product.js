'use strict';
const base=location.pathname.replace(/\/$/,'');
let out=document.querySelector('#content');
const names={quote:'念念不忘',choice:'抉择',wish:'愿望',all:'每日简报',timeline:'一日时间轴',health:'健康记录',meeting:'会议纪要',conversation:'交谈记录',event:'生活与事件',actions:'待办与跟进',knowledge:'学习与知识',writing:'创作素材',reviews:'跨天复盘',lookup:'成果搜索与问答'};
const descriptions={quote:'一段录音里，值得留下的一句话。',choice:'回看有哪些选项、在意什么，以及后来如何权衡。',wish:'回看愿望的来由、下一步和后续进展。',all:'当天的工作进展、生活重点与健康记录。',timeline:'按首次记录时间回看当天活动。',health:'按日期整理本人健康记录与当天谈及的健康话题。',meeting:'会上的重点、下一步要做的事，以及还没解决的问题。',conversation:'聊过什么，留下了什么。',event:'生活中值得记住的片刻。',actions:'按会议与交谈整理的行动安排和待解决问题。',knowledge:'把听到的内容，变成可以再用的知识。',writing:'已有材料整理成的写作提纲。',reviews:'回看这段时间的重要内容。',lookup:'从已发布的每日记录、纪要和活动中回查。'};
const flowOrder=[
 {id:'timeline',group:'日记',num:'03'},
 {id:'health',group:'日记',num:'04'},
 {id:'quote',group:'日记',num:'05'},
 {id:'meeting',group:'行动',num:'06'},
 {id:'conversation',group:'行动',num:'07'},
 {id:'event',group:'行动',num:'08'},
 {id:'actions',group:'行动',num:'09'},
 {id:'choice',group:'行动',num:'10'},
 {id:'wish',group:'行动',num:'11'},
 {id:'knowledge',group:'积累',num:'12'},
 {id:'writing',group:'积累',num:'13'},
 {id:'reviews',group:'积累',num:'14'},
 {id:'lookup',group:'积累',num:'15'},
];
let data,view='all',dataLoaded=false;
const sectionBodies=new Map([['all',document.querySelector('#content')]]);
const el=(tag,text,cls)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e};
const append=(p,...cs)=>{for(const c of cs)if(c)p.append(c);return p};
const section=(title,rows)=>{if(!rows?.length)return null;const s=el('section',undefined,'section'),ul=el('ul');s.append(el('h3',title));for(const row of rows){const item=el('li',typeof row==='string'?row:row.text);if(view==='actions' && title==='行动安排')item.append(reminderControl(row.text));if(row.owner||row.due)item.append(el('span',[row.owner,row.due].filter(Boolean).join(' · '),'owner'));ul.append(item)}return append(s,ul)};
function meetingTable(headers, rows) {
 const wrap = el('div',undefined,'mm-table-wrap');
 const table = el('table',undefined,'mm-table');
 const thead = el('thead'), tr = el('tr');
 for (const h of headers) tr.append(el('th',h));
 thead.append(tr);
 const tbody = el('tbody');
 for (const cells of rows) {
  const row = el('tr');
  for (const cell of cells) {
   const td = el('td');
   if (cell instanceof Node) td.append(cell);
   else td.textContent = cell ?? '—';
   row.append(td);
  }
  tbody.append(row);
 }
 append(table,thead,tbody);
 wrap.append(table);
 return wrap;
}
const meetingRefineTimers = new Map();

function triggerBrowserMdDownload(filename, content) {
 try {
  const blob = new Blob([content], { type: 'text/markdown;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.style.display = 'none';
  document.body.append(link);
  link.click();
  setTimeout(() => { link.remove(); URL.revokeObjectURL(url); }, 1000);
 } catch {}
}

function pollMeetingRefine(date, activityId, statusEl, btnEl, isRefined) {
 const key = date + '/' + activityId;
 clearTimeout(meetingRefineTimers.get(key));
 async function step() {
  try {
   const qs = new URLSearchParams({ date, activityId });
   const response = await fetch(base + '/api/meeting-minutes/status?' + qs, { cache: 'no-store' });
   const st = await response.json();
   if (!response.ok) throw Error(st.error || '无法读取梳理状态');
   if (st.running) {
    btnEl.disabled = true;
    btnEl.textContent = '梳理中…';
    const elapsed = Number.isFinite(st.elapsedSeconds) ? '（已用 ' + formatSeconds(st.elapsedSeconds) + '）' : '';
    statusEl.textContent = (st.currentAction || '正在按会议纪要技能分析逐字稿与同日资料…') + elapsed;
    statusEl.className = 'mm-refine-status running';
    meetingRefineTimers.set(key, setTimeout(step, 2000));
    return;
   }
   meetingRefineTimers.delete(key);
   btnEl.disabled = false;
   btnEl.textContent = (st.hasRefined || isRefined) ? '重新梳理纪要' : '梳理纪要';
   if (st.state === 'completed') {
    statusEl.textContent = '已完成深度纪要梳理，正在刷新页面…';
    statusEl.className = 'mm-refine-status';
    void load();
   } else if (st.state === 'cancelled') {
    statusEl.textContent = '已手动中止，可重新梳理';
    statusEl.className = 'mm-refine-status';
   } else if (st.state === 'failed' || st.state === 'interrupted') {
    statusEl.textContent = '梳理未完成：' + (st.error || '任务被中断，请重试');
    statusEl.className = 'mm-refine-status error';
   }
  } catch (error) {
   meetingRefineTimers.delete(key);
   btnEl.disabled = false;
   btnEl.textContent = isRefined ? '重新梳理纪要' : '梳理纪要';
   statusEl.textContent = '读取梳理状态失败：' + error.message;
   statusEl.className = 'mm-refine-status error';
  }
 }
 void step();
}

function meetingActionBar(a) {
 if (!a.id) return null;
 const wrap = el('div', undefined, 'mm-action-wrap');
 const bar = el('div', undefined, 'mm-action-bar');
 const statusEl = el('p', '', 'mm-refine-status');
 const isRefined = Boolean(a.structured);
 const refineBtn = el('button', isRefined ? '重新梳理纪要' : '梳理纪要', 'mm-btn' + (isRefined ? '' : ' primary'));
 refineBtn.type = 'button';
 refineBtn.onclick = async () => {
  refineBtn.disabled = true;
  refineBtn.textContent = '正在启动…';
  statusEl.textContent = '正在启动单场会议深度梳理…';
  statusEl.className = 'mm-refine-status running';
  try {
   const response = await fetch(base + '/api/meeting-minutes/refine', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ date: a.date, activityId: a.id }),
   });
   const result = await response.json();
   if (!response.ok) throw Error(result.error || '启动失败');
   pollMeetingRefine(a.date, a.id, statusEl, refineBtn, isRefined);
   openMonitor('meeting', { date: a.date, activityId: a.id });
  } catch (error) {
   refineBtn.disabled = false;
   refineBtn.textContent = isRefined ? '重新梳理纪要' : '梳理纪要';
   statusEl.textContent = '启动失败：' + error.message;
   statusEl.className = 'mm-refine-status error';
  }
 };
 const monitorBtn = el('button', '查看梳理监控', 'mm-btn');
 monitorBtn.type = 'button';
 monitorBtn.onclick = () => openMonitor('meeting', { date: a.date, activityId: a.id });
 bar.append(refineBtn, monitorBtn);

 if (isRefined) {
  const exportBtn = el('button', '导出 .md', 'mm-btn primary');
  exportBtn.type = 'button';
  exportBtn.title = '直接保存到「工作管理 / 会议纪要」文件夹';
  exportBtn.onclick = async () => {
   exportBtn.disabled = true;
   statusEl.textContent = '正在导出到「工作管理 / 会议纪要」…';
   statusEl.className = 'mm-refine-status';
   try {
    const response = await fetch(base + '/api/meeting-minutes/export', {
     method: 'POST',
     headers: { 'Content-Type': 'application/json' },
     body: JSON.stringify({ date: a.date, activityId: a.id, saveCopy: true }),
    });
    const result = await response.json();
    if (!response.ok) throw Error(result.error || '导出失败');
    if (result.savedPath) {
     statusEl.textContent = result.conflictPreserved
      ? '原文件含手动修改，已另存为 工作管理/会议纪要/' + result.filename
      : '已保存到 工作管理/会议纪要/' + result.filename;
     statusEl.title = result.savedPath;
    } else {
     triggerBrowserMdDownload(result.filename, result.markdown);
     statusEl.textContent = '已导出 ' + result.filename;
    }
    statusEl.className = 'mm-refine-status';
   } catch (error) {
    statusEl.textContent = '导出失败：' + error.message;
    statusEl.className = 'mm-refine-status error';
   } finally {
    exportBtn.disabled = false;
   }
  };

  const copyBtn = el('button', '复制 Markdown', 'mm-btn');
  copyBtn.type = 'button';
  copyBtn.onclick = async () => {
   copyBtn.disabled = true;
   try {
    const response = await fetch(base + '/api/meeting-minutes/export', {
     method: 'POST',
     headers: { 'Content-Type': 'application/json' },
     body: JSON.stringify({ date: a.date, activityId: a.id, saveCopy: false }),
    });
    const result = await response.json();
    if (!response.ok) throw Error(result.error || '读取 Markdown 失败');
    if (navigator.clipboard?.writeText) {
     await navigator.clipboard.writeText(result.markdown);
     statusEl.textContent = '已复制 Markdown 内容到剪贴板。';
    } else {
     triggerBrowserMdDownload(result.filename, result.markdown);
     statusEl.textContent = '当前环境不支持剪贴板，已转为下载 ' + result.filename;
    }
    statusEl.className = 'mm-refine-status';
   } catch (error) {
    statusEl.textContent = '复制失败：' + error.message;
    statusEl.className = 'mm-refine-status error';
   } finally {
    copyBtn.disabled = false;
   }
  };
  bar.append(exportBtn, copyBtn);
 }

 const st = a.refineStatus;
 if (st?.running) {
  refineBtn.disabled = true;
  refineBtn.textContent = '梳理中…';
  statusEl.textContent = st.currentAction || '正在按会议纪要技能分析…';
  statusEl.className = 'mm-refine-status running';
  pollMeetingRefine(a.date, a.id, statusEl, refineBtn, isRefined);
 } else if (st?.state === 'cancelled') {
  statusEl.textContent = '上次梳理已手动中止，可重新梳理';
  statusEl.className = 'mm-refine-status';
 } else if (st?.state === 'failed' || st?.state === 'interrupted') {
  statusEl.textContent = '上次梳理未完成：' + (st.error || '任务已中断，可点击重试');
  statusEl.className = 'mm-refine-status error';
 } else if (a.refinedAt) {
  statusEl.textContent = '已按会议纪要技能深度梳理 · ' + a.refinedAt.slice(0, 16).replace('T', ' ');
 }

 append(wrap, bar, statusEl);
 return wrap;
}

function structuredMeetingCard(a, taskOnly=false) {
 const card = el('article',undefined,'activity mm-card');
 const meta = a.meta || {};
 const status = meta.coverageStatus || '完整';
 const headMeta = append(el('div',undefined,'meta'),el('span','会议','badge meeting'),el('span',meta.meetingTime || a.time));
 if (meta.purpose) headMeta.append(el('span',meta.purpose,'mm-tag'));
 if (a.refined) headMeta.append(el('span','已深度梳理','mm-tag refined'));
 append(card,headMeta,el('h2',a.title));
 if (!taskOnly) card.append(meetingActionBar(a));
 if (!taskOnly && status !== '完整') {
  const missing = (meta.missingRanges || []).join('、');
  card.append(el('div','覆盖范围提示：当前状态为「'+status+'」，仅基于已获取部分'+(missing?'（缺失/存疑时段：'+missing+'）':'')+'。','mm-banner'));
 }
 if (!taskOnly) {
  card.append(el('p',a.summary,'summary'));
  const grid = el('dl',undefined,'mm-meta-grid');
  const pairs = [
   ['录音时段', meta.visibleRange || a.time],
   ['提及人员', (meta.participants || []).length ? meta.participants.join('、') : '未明确提及'],
   ['资料来源', meta.dataSource || '录音逐字稿'],
   ['覆盖状态', status],
  ];
  for (const [k,v] of pairs) append(grid,append(el('div'),el('dt',k),el('dd',v)));
  card.append(grid);
  if (a.topics?.length) {
   const sec = el('section',undefined,'section mm-section');
   sec.append(el('h3','议题与决议'));
   sec.append(meetingTable(['议题','结论 / 决议','分歧或未决','依据与来源'], a.topics.map(t=>[
    t.topic,
    t.decision,
    t.disagreement,
    [t.evidence, t.source && t.source!=='逐字稿' ? '来源：'+t.source : ''].filter(Boolean).join(' · ')
   ])));
   card.append(sec);
  }
 }
 if (a.actions?.length) {
  const sec = el('section',undefined,'section mm-section');
  sec.append(el('h3','待办安排'));
  sec.append(meetingTable(['事项','执行人','时限','依据 / 来源','状态'], a.actions.map(row=>{
   const taskCell = el('div',undefined,'mm-task-cell');
   taskCell.append(el('span',row.text));
   if (view==='actions') taskCell.append(reminderControl(row.text));
   const badge = el('span',row.status || '待确认','mm-status '+(row.status==='已明确'?'confirmed':'pending'));
   const basis = [row.evidence, row.source && row.source!=='逐字稿' ? '来源：'+row.source : ''].filter(Boolean).join(' · ') || '—';
   return [taskCell, row.owner || '未指定', row.due || '未明确', basis, badge];
  })));
  card.append(sec);
 } else if (!taskOnly) {
  card.append(append(el('section',undefined,'section mm-section'),el('h3','待办安排'),el('p','在当前录音范围内未识别到明确待办。','quiet')));
 }
 if (a.risks?.length) {
  const sec = el('section',undefined,'section mm-section');
  sec.append(el('h3','待确认与风险'));
  sec.append(meetingTable(['事项','原因','建议动作'], a.risks.map(r=>[r.item, r.reason, r.suggestion])));
  card.append(sec);
 } else if (taskOnly && a.openItems?.length) {
  card.append(section('尚未解决的问题',a.openItems));
 }
 if (!taskOnly && a.keyQuotes?.length) {
  const detail = el('details',undefined,'minutes-detail mm-detail');
  detail.open = view==='meeting' && format==='notes';
  detail.append(el('summary','关键原话（'+a.keyQuotes.length+' 条 · 仅逐字稿正文）'));
  const list = el('div',undefined,'mm-quotes');
  for (const q of a.keyQuotes) {
   const item = el('blockquote',undefined,'mm-quote');
   append(item,el('p',q.quote),el('footer','['+(q.time||'--:--')+'] '+(q.speaker||'未识别说话人')+(q.note?' · 注：'+q.note:'')));
   list.append(item);
  }
  detail.append(list);
  card.append(detail);
 }
 if (!taskOnly && a.sourceNotes?.length) {
  const detail = el('details',undefined,'minutes-detail mm-detail');
  detail.open = view==='meeting' && format==='notes';
  detail.append(el('summary','来源说明与覆盖边界'));
  detail.append(meetingTable(['来源','读取状态','覆盖范围','可信层级'], a.sourceNotes.map(s=>[s.source, s.status, s.coverage, s.trustLevel])));
  card.append(detail);
 }
 return card;
}
function activity(a, taskOnly=false) {
 if (a.kind==='meeting' && a.structured) return structuredMeetingCard(a, taskOnly);
 const card = el('article',undefined,'activity');
 const label = {meeting:'会议',conversation:'交谈',event:'事件'}[a.kind];
 append(card,append(el('div',undefined,'meta'),el('span',label,'badge '+a.kind),el('span',a.time)),el('h2',a.title));
 if (!taskOnly && a.kind==='meeting') card.append(meetingActionBar(a));
 if (!taskOnly) append(card,el('p',a.summary,'summary'),section('核心结论',a.decisions));
 const columns = el('div',undefined,'columns');
 append(columns,section('行动安排',a.actions),section('尚未解决的问题',a.openItems));
 if (columns.children.length) card.append(columns);
 if (!taskOnly && a.minutes?.length) {
  const detail = el('details',undefined,'minutes-detail');
  detail.open=view==='meeting' && format==='notes';
  append(detail,el('summary','讨论要点'),section('讨论要点',a.minutes));
  card.append(detail);
 }
 return card;
}
function matches(x,q){return !q||JSON.stringify(x).toLowerCase().includes(q.toLowerCase())}
function documentDetails(title,path){
 const details=append(el('details',undefined,'record-details'),el('summary',title));
 details.addEventListener('toggle',()=>{
  if(!details.open||details.querySelector('iframe'))return;
  const frame=el('iframe');
  frame.title=title;
  frame.src=base+'/files/'+path.split('/').map(encodeURIComponent).join('/');
  details.append(frame);
 });
 return details;
}
const reportLabels = {
 work:'工作进展', life:'生活与学习', personalHealth:'本人健康记录', healthDiscussion:'健康话题'
};

let garminHealth;
let garminRequest;

function refreshGarmin() {
 if (garminRequest) return;
 garminRequest = fetch(base+'/api/garmin-health',{cache:'no-store'})
  .then(response=>{
   if (!response.ok) throw Error('无法读取佳明数据');
   return response.json();
  })
  .then(result=>{garminHealth=result})
  .catch(()=>{garminHealth ??= {state:'unreadable',days:{}}})
  .finally(()=>{
   garminRequest=null;
   if (data) render();
  });
}

const healthMetricStyle={
 '睡眠':{tone:'sleep',primary:true}, '静息心率':{tone:'heart',primary:true},
 '夜间 HRV':{tone:'recovery',primary:true}, '睡眠评分':{tone:'sleep'},
 '训练准备度':{tone:'recovery'}, '步数':{tone:'activity'}, '平均压力':{tone:'stress'}
};

function healthValue(value, metric, short=false) {
 if (metric==='睡眠') {
  const hours=Math.floor(value/60),minutes=value%60;
  return short?hours+':'+String(minutes).padStart(2,'0'):hours+' 小时 '+minutes+' 分';
 }
 return value.toLocaleString('zh-CN');
}

function healthSeries(day,label) {
 const end=new Date(day+'T00:00:00Z');
 return Array.from({length:8},(_,i)=>{
  const date=new Date(end);date.setUTCDate(date.getUTCDate()+i-7);
  const key=date.toISOString().slice(0,10);
  const value=garminHealth?.days?.[key]?.metrics.find(m=>m.label===label)?.value;
  return {date:key,value:Number.isFinite(value)?value:null};
 });
}

function healthTrend(day,metric,comparison,compact=false) {
 const points=healthSeries(day,metric.label);
 const available=points.filter(p=>p.value!==null);
 const max=Math.max(1,...available.map(p=>p.value),comparison?.median??0)*1.12;
 const chart=el('div',undefined,'health-trend'+(compact?' compact':''));
 chart.setAttribute('role','img');
 chart.setAttribute('aria-label',metric.label+'，最近八天（含当天）：'+points.map(p=>
  p.date+' '+(p.value===null?'无记录':p.value+' '+metric.unit)).join('；')+
  (comparison?'；前七天中位数 '+comparison.median+' '+metric.unit:''));
 const bars=el('div',undefined,'health-bars');
 if(comparison){
  const baseline=el('div',undefined,'health-baseline');
  baseline.style.bottom=(comparison.median/max*100)+'%';
  baseline.title='前 7 天中位数 '+comparison.median+' '+metric.unit;
  bars.append(baseline);
 }
 const dates=el('div',undefined,'health-dates');
 for(const p of points){
  const current=p.date===day;
  const slot=el('div',undefined,'health-bar-slot'+(current?' current':''));
  if(p.value===null){
   slot.append(el('span','—','health-missing'));
   slot.title=p.date+'：无记录';
  } else {
   const bar=el('span',undefined,'health-bar'+(p.value===0?' zero':''));
   bar.style.height=(p.value/max*100)+'%';
   slot.title=p.date+'：'+p.value+' '+metric.unit;
   if(!compact){
    const label=el('span',healthValue(p.value,metric.label,true),'health-bar-value');
    label.style.bottom=(p.value/max*100)+'%';
    slot.append(label);
   }
   slot.append(bar);
  }
  bars.append(slot);
  const label=el('span',p.date.slice(5).replace('-','/'),current?'current':'');
  dates.append(label);
 }
 append(chart,bars,dates);
 return chart;
}

function healthTile(day,metric,comparison) {
 const info=healthMetricStyle[metric.label]||{tone:'activity'};
 const tile=el('article',undefined,'health-tile '+info.tone+(info.primary?' primary':''));
 append(tile,el('h4',metric.label,'health-label'));
 const number=el('div',undefined,'health-number');
 if(metric.label==='睡眠'){
  append(number,el('strong',String(Math.floor(metric.value/60))),el('span','小时','health-unit'),
   el('strong',String(metric.value%60)),el('span','分','health-unit'));
 } else append(number,el('strong',healthValue(metric.value,metric.label)),el('span',metric.unit,'health-unit'));
 tile.append(number);
 if(info.primary){
  const contrast=el('div',undefined,'health-comparison');
  if(comparison){
   const delta=comparison.delta;
   const direction=delta===0?'持平':(delta>0?'↑ 高 ':'↓ 低 ')+Math.abs(delta)+' '+comparison.unit;
   append(contrast,el('span',direction,'health-change'),el('span','中位数 '+healthValue(comparison.median,metric.label)+(metric.label==='睡眠'?'':' '+metric.unit)+' · '+comparison.days+' 天','health-reference'));
  } else contrast.append(el('span','历史有效记录不足 3 天','health-reference'));
  tile.append(contrast);
 }
 tile.append(healthTrend(day,metric,comparison,!info.primary));
 return tile;
}

const sleepStageColors={deep:'#354b90',light:'#7fb5d6',rem:'#a47acc',awake:'#dc9a50'};

function stageDuration(seconds) {
 if(!Number.isFinite(seconds))return '无记录';
 if(seconds>0 && seconds<60)return Math.round(seconds)+' 秒';
 const minutes=Math.round(seconds/60),hours=Math.floor(minutes/60);
 return (hours?hours+' 小时 ':'')+minutes%60+' 分钟';
}

function sleepStageCard(summary) {
 const breakdown=summary.sleepStages;
 if(!breakdown && !summary.metrics.some(m=>m.label==='睡眠'))return null;
 const card=el('article',undefined,'sleep-stage-card');
 card.append(el('h4','睡眠四阶段','sleep-stage-heading'));
 if(!breakdown){
  card.append(el('p','当天未同步睡眠阶段明细。','sleep-stage-note'));
  return card;
 }
 const total=breakdown.totalSeconds;
 const complete=Number.isFinite(total)&&total>0;
 const allReported=breakdown.stages.every(s=>Number.isFinite(s.seconds));
 const emptyLabel=allReported?'无可绘制时长':'阶段明细不全';
 const layout=el('div',undefined,'sleep-stage-layout');
 const ring=el('div',undefined,'sleep-stage-ring'+(complete?'':' incomplete'));
 ring.setAttribute('role','img');
 ring.setAttribute('aria-label',complete?'四阶段合计 '+stageDuration(total):emptyLabel);
 if(complete){
  let start=0;
  const segments=breakdown.stages.filter(s=>s.seconds>0).map(s=>{
   const end=start+s.seconds/total*360;
   const segment=sleepStageColors[s.id]+' '+start+'deg '+Math.min(360,end)+'deg';
   start=end;
   return segment;
  });
  ring.style.background='conic-gradient('+segments.join(',')+')';
 }
 const center=el('div',undefined,'sleep-stage-center');
 append(center,el('span',complete?'四阶段合计':emptyLabel),el('strong',complete?stageDuration(total).replace('分钟','分'):'—'));
 ring.append(center);
 const legend=el('ul',undefined,'sleep-stage-list');
 for(const stage of breakdown.stages){
  const item=el('li',undefined,'sleep-stage-row');
  const dot=el('span',undefined,'sleep-stage-dot');dot.style.backgroundColor=sleepStageColors[stage.id];dot.setAttribute('aria-hidden','true');
  const duration=el('strong',stageDuration(stage.seconds),'sleep-stage-duration');
  if(Number.isFinite(stage.seconds))duration.title=stage.seconds+' 秒';
  const fraction=complete?(stage.seconds/total*100).toFixed(1)+'%':'—';
  append(item,append(el('span',undefined,'sleep-stage-name'),dot,el('span',stage.label)),duration,el('span',fraction,'sleep-stage-fraction'));
  legend.append(item);
 }
 append(layout,ring,legend);card.append(layout);
 const note=complete?'占比按四阶段合计（含清醒）计算，保留一位小数。':allReported?'四阶段合计为零，不计算占比。':'阶段记录不完整，不计算占比。';
 const unmeasured=breakdown.unmeasurableSeconds;
 card.append(el('p',note+(unmeasured>0?' 未测量 '+stageDuration(unmeasured)+'，不计入四阶段。':''),'sleep-stage-note'));
 return card;
}

function garminCard(day, query) {
 const summary=garminHealth?.days?.[day];
 if (!summary || !matches(['佳明','睡眠四阶段',summary],query)) return null;
 const card=el('section',undefined,'report-block personalHealth garmin-dashboard');
 const heading=append(el('div',undefined,'health-heading'),el('h3','佳明健康数据'),el('span','最近 8 天 · 含当天','health-period'));
 card.append(heading);
 card.append(el('p',summary.metrics.some(metric=>metric.label==='睡眠')
  ? '睡眠按入夜日期显示，通常在次日上午同步。'
  : '当晚睡眠暂无同步记录。','quiet'));
 append(card,sleepStageCard(summary));
 const primary=el('div',undefined,'health-primary-grid');
 const secondary=el('div',undefined,'health-secondary-grid');
 for(const label of Object.keys(healthMetricStyle)){
  const metric=summary.metrics.find(m=>m.label===label);
  if(!metric)continue;
  const parent=healthMetricStyle[label].primary?primary:secondary;
  parent.append(healthTile(day,metric,summary.comparisons.find(c=>c.label===label)));
 }
 if(primary.children.length)card.append(primary);
 if(secondary.children.length)card.append(secondary);
 if(summary.activityCount!==null){
  const activity=append(el('div',undefined,'health-activity'),el('span','已记录运动','health-label'),
   append(el('div',undefined,'health-activity-values'),el('strong',String(summary.activityCount)),el('span','次','health-unit'),
    summary.activityMinutes===null?null:el('strong',String(summary.activityMinutes)),
    summary.activityMinutes===null?null:el('span','分钟','health-unit')));
  card.append(activity);
 }
 if(primary.children.length||secondary.children.length){
  const legend=el('div',undefined,'health-legend');
  append(legend,append(el('span',undefined,'health-key'),el('i',undefined,'key-current'),el('span','当天')),
   summary.comparisons.length?append(el('span',undefined,'health-key'),el('i',undefined,'key-baseline'),el('span','前 7 天中位数')):null,
   append(el('span',undefined,'health-key'),el('span','—'),el('span','无记录')));
  card.append(legend);
 }
 return card;
}

async function localLookup(action, payload) {
 const response = await fetch(base + '/api/' + action, {
  method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)
 });
 const result = await response.json();
 if (!response.ok) throw Error(result.error || '读取失败');
 return result;
}

const markerLabels = {marked:'已标记', declined:'明确选否', unmarked:'该项未标记', unsynced:'日期未同步'};

function lookupTable(title, headings, rows) {
 const table = el('table', undefined, 'local-lookup-table');
 table.append(el('caption', title));
 const header = el('tr');
 for (const label of headings) {
  const cell = el('th', label);
  cell.scope = 'col';
  header.append(cell);
 }
 const body = el('tbody');
 for (const row of rows) {
  const tr = el('tr');
  for (const [index, value] of row.entries()) {
   const cell = el(index ? 'td' : 'th', String(value));
   if (!index) cell.scope = 'row';
   tr.append(cell);
  }
  body.append(tr);
 }
 append(table, append(el('thead'), header), body);
 const wrapper = append(el('div', undefined, 'local-lookup-scroll'), table);
 wrapper.tabIndex = 0;
 wrapper.setAttribute('role', 'region');
 wrapper.setAttribute('aria-label', title);
 return wrapper;
}

let garminLookupPanel;
function garminLookup() {
 if (garminLookupPanel) return garminLookupPanel;
 const form = el('form', undefined, 'lookup-form');
 const question = el('input'), marker = el('select'), start = el('input'), end = el('input');
 question.placeholder = '例如：最近半个月哪天记了头痛？';
 question.maxLength = 240;
 start.type = end.type = 'date';
 marker.append(new Option('偏头痛', 'migraine'));
 const find = el('button', '查记录', 'history-open');
 const compare = el('button', '看同期对照', 'history-open');
 find.type = 'submit';
 compare.type = 'button';
 const results = el('div', undefined, 'local-lookup-results');
 results.setAttribute('aria-live','polite');
 garminLookupPanel = append(el('section', undefined, 'activity local-lookup-panel'),
  el('h2', '佳明记录查询'), form, results);
 append(form, append(el('label', '问题（可选）'), question),
  append(el('div', undefined, 'lookup-dates'), append(el('label', '佳明项目'), marker),
   append(el('label', '开始日期'), start), append(el('label', '结束日期'), end)),
  append(el('div', undefined, 'local-lookup-actions'), find, compare));
 fetch(base + '/api/garmin-events/options').then(response => {
  if (!response.ok) throw Error();
  return response.json();
 }).then(result => {
  const choice = marker.value;
  marker.replaceChildren(...result.options.map(item => new Option(item.label, item.id)));
  marker.value = choice;
 }).catch(() => {});

 function show(result) {
  const counts = result.counts;
  const days = result.rows.length;
  results.replaceChildren(
   el('p', result.from + ' 至 ' + result.to + '（含） · 佳明生活方式日志覆盖 ' + (days-counts.unsynced) + '/' + days + ' 天', 'quiet'),
   el('h3', result.label + (result.dates.length ? '有 ' + result.dates.length + ' 天标记' : '在已同步日期里没有标记')),
   el('p', result.dates.join('、') || '可展开核对逐日同步状态。'));
  const source = append(el('details'), el('summary','逐日状态与来源'),
   el('p','佳明生活方式日志 · ' + result.sourceItem + '。明确选否 ' + counts.declined +
    ' 天，该项未标记 ' + counts.unmarked + ' 天，日期未同步 ' + counts.unsynced + ' 天。','quiet'),
   lookupTable('生活方式日志', ['日期', '状态'], result.rows.map(row => [row.date, markerLabels[row.state]])));
  if (result.mode === 'compare') {
   const cell = (value, unit) => value == null ? '缺数据' : value + ' ' + unit;
   const columnNames = result.columns.map(column => column.label);
   const groups = result.groups.filter(group => group.days).map(group => [
    markerLabels[group.state] + '（' + group.days + ' 天）',
    group.weekendDays + '/' + group.days,
    ...result.columns.map(column => {
     const metric = group.metrics[column.id];
     return cell(metric.median, column.unit) + '（' + metric.days + '/' + group.days + ' 天）';
    }),
    group.activityDays + '/' + group.days
   ]);
   results.append(el('p','佳明每日指标覆盖 ' + result.dailyCoverage + '/' + days +
    ' 天。睡眠按佳明归属日显示前一晚记录，压力是全天平均。','quiet'));
   if (groups.length) results.append(lookupTable('各组中位数（括号内是有数据的天数）',
    ['日志状态','周末天数',...columnNames,'有运动记录'], groups));
   const rows = result.rows.map(row => [
    row.date, markerLabels[row.state], ...result.columns.map(col => cell(row.metrics[col.id], col.unit)),
    row.activities.length ? row.activities.map(item => item.sport +
     (item.minutes == null ? '' : ' ' + item.minutes + ' 分钟')).join('、') : '无活动记录'
   ]);
   results.append(lookupTable('同期逐日对照', ['日期','日志状态',...columnNames,'运动'], rows),
    el('p','对照按日志标记状态分组。相邻日期的标记可能来自同一次事件。','quiet'));
  }
  results.append(source);
 }

 async function run(mode) {
  const text = question.value.trim();
  find.disabled = compare.disabled = true;
  results.replaceChildren(el('p','正在读取本机记录…','quiet'));
  try {
   const result = await localLookup('garmin-events', {
    question:text, event:marker.value, mode, from:start.value, to:end.value
   });
   marker.value = result.event;
   start.value = result.from;
   end.value = result.to;
   if (question.value.trim() === text) question.value = '';
   show(result);
  } catch (error) {
   results.replaceChildren(el('p',error.message,'empty'));
  } finally {
   find.disabled = compare.disabled = false;
  }
 }
 form.onsubmit = event => { event.preventDefault(); void run('find'); };
 compare.onclick = () => void run('compare');
 return garminLookupPanel;
}

function syncDateOptions() {
 const select=document.querySelector('#date');
 const dates=new Set([...data.days.map(day=>day.date),...(data.pendingAudioDates||[])]);
 for (const day of Object.keys(garminHealth?.days||{})) dates.add(day);
 const previous=select.value;
 if (previous) dates.add(previous);
 const ordered=[...dates].sort().reverse();
 if (ordered.join()===Array.from(select.options).slice(1).map(option=>option.value).join()) return;
 select.replaceChildren(new Option('全部日期',''),...ordered.map(day=>new Option(day,day)));
 select.value=previous;
}

function reportDay(day, query) {
 const cards = el('div', undefined, 'report-grid');
 if (view==='health') append(cards,garminCard(day.date,query));
 for (const [key, label] of Object.entries(reportLabels)) {
  const text = day.sections?.[key];
  if (!text || (view === 'health' && !['personalHealth','healthDiscussion'].includes(key))) continue;
  if (matches([label,text], query)) cards.append(append(el('section', undefined, 'report-block '+key),
   el('h3', label), el('p', text)));
 }
 if (!Object.keys(day.sections || {}).length && view === 'all' && day.summary && matches(day.summary,query)) {
  cards.append(append(el('section',undefined,'report-block'),el('h3','当日概况'),el('p',day.summary)));
 }
 if (view==='all') append(cards,garminCard(day.date,query));
 if (cards.children.length) {
  out.append(el('h2',day.date,'day-heading'), cards);
  if (view==='all') {
   const links=el('div',undefined,'related-reading');
   for (const kind of ['quote','choice','wish']) {
    if(!(data.readingCards||[]).some(card=>card.kind===kind && card.history.some(h=>h.date===day.date))) continue;
    const link=el('button',names[kind],'history-open');
    link.onclick=()=>{document.querySelector('#date').value=day.date;render();window.fod.scrollToView(kind,true)};
    links.append(link);
   }
   if (links.children.length) out.append(links);
  }
  if (view === 'all' && day.reviewDocument) out.append(documentDetails('完整日结与来源',day.reviewDocument));
 }
 return cards.children.length > 0;
}

function dayTimeline(day, query, compact, showDate) {
 const activities = data.activities.filter(item => item.date === day.date);
 const rows = (activities.length ? activities : day.timeline || [])
  .filter(item => matches(item, query)).sort((a,b) => a.time.localeCompare(b.time));
 if (!rows.length) return;
 if (showDate) out.append(el('h2',day.date,'day-heading'));
 const panel = el('section',undefined,'timeline-panel');
 panel.append(el('h3','一日时间轴'));
 const list = el('ol',undefined,'day-timeline');
 function addRow(item) {
  const row = el('li'), body = el('div');
  row.append(el('time',item.time.slice(0,5)));
  if (item.summary) {
   const details = append(el('details'),el('summary',item.title),el('p',item.summary));
   body.append(details);
  } else body.append(el('span',item.title));
  list.append(append(row,body));
 }
 const limit = compact ? Math.min(4, rows.length) : rows.length;
 const preview = rows.length > limit ? Array.from({length:limit}, (_,i)=>rows[Math.round(i*(rows.length-1)/(limit-1))]) : rows;
 preview.forEach(addRow);
 panel.append(list);
 if (limit < rows.length) {
  const more = el('button','展开其余 '+(rows.length-limit)+' 项','history-open');
  more.onclick = () => {list.replaceChildren();rows.forEach(addRow);more.remove()};
  panel.append(more);
 }
 out.append(panel);
}

function pendingAudioNotice(day) {
 const box=el('article',undefined,'activity'), running=data.analysisDate===day;
 append(box,el('h3',running?'正在补充整理 '+day:'录音已归档，成果待更新'),el('p','已补录的原文尚未纳入 '+day+' 的会议纪要等成果。','quiet'));
 const raw=el('button','查看录音原文','history-open');
 raw.type='button';raw.onclick=()=>window.fod.openInspect({route:'days',date:day});box.append(raw);
 const all=el('button','查看全部日期','history-open');all.onclick=()=>{document.querySelector('#date').value='';render()};box.append(all);
 if(!running){const button=el('button','补发该日成果','history-open');button.onclick=()=>{requestedDailyDate=day;window.fod.settings('daily')};box.append(button)}
 return box;
}
function appendDay(date,q){
 const rows=data.activities.filter(item=>item.date===date.date&&matches(item,q)&&
  (view==='actions'?(item.actions.length||item.openItems.length):item.kind===view));
 const personal=(data.personal||[]).filter(item=>item.date===date.date&&matches(item,q)&&
  (view==='conversation'?item.kind==='expression':view==='actions'&&item.kind!=='expression'));
 const showStructured=view==='meeting'&&date.structuredMinutes&&(!q||rows.length);
 const showMinutes=view==='meeting'&&date.minutes&&(!q||rows.length);
 if(!rows.length&&!personal.length&&!showMinutes&&!showStructured)return;
 out.append(el('h2',date.date.replaceAll('-',' / '),'day-heading'));
 if(showStructured)out.append(documentDetails('查看正式六段式会议纪要',date.structuredMinutes));
 if(showMinutes)out.append(documentDetails(showStructured?'查看底层讨论切片原文':'查看当天完整纪要及依据',date.minutes));
 for(const item of personal){
  const label={expression:'本人表达',commitment:'本人当时的承诺',request_to_me:'当时交给我的请求'}[item.kind];
  const card=append(el('article',undefined,'activity'),el('span',label,'badge'),el('p',item.summary,'summary'));

  if(view==='actions')card.append(reminderControl(item.summary));
  out.append(card);
 }
 if(view==='meeting' && format==='time') {
  const list=el('ol',undefined,'day-timeline');
  const points=rows.flatMap(item=>(item.agenda?.length?item.agenda:[{time:item.time.slice(0,5),text:item.summary}])
   .map(point=>({...point,title:item.title})));
  for(const point of points.sort((a,b)=>a.time.localeCompare(b.time))) list.append(append(el('li'),
   el('time',point.time),append(el('div'),el('strong',point.title),el('p',point.text))));
  if(rows.length)out.append(list);
 } else for(const item of rows)out.append(activity(item,view==='actions'));
}

function renderFollowups(date,q){
 const items=(data.followups||[]).filter(item=>item.label==='审阅为同一事项'&&(!date||item.timeline.some(row=>row.date===date))&&matches(item,q));
 if(!items.length)return;
 const details=append(el('details',undefined,'activity'),el('summary','跨天事项进展（'+items.length+'）'));
 for(const item of items){
  append(details,el('h3',item.label),el('p',item.reason,'quiet'),section('录音时间线',
   item.timeline.map(row=>row.date+' · '+row.summary)));
 }

 out.append(details);
}
function showLegacyHistoryLink() {
 if (location.hash !== '#history') return;
 window.fod.openInspect({route:'history'});
}

let format='report';
const formatPicker=document.querySelector('#reading-format');
let initialDate = new URLSearchParams(location.search).get('date');

function ensureFlowSections() {
 const host=document.querySelector('#fod-flow-sections');
 if (!host || host.dataset.ready==='1') return;
 host.dataset.ready='1';
 for (const item of flowOrder) {
  const sec=el('section',undefined,'fod-flow-section');
  sec.id='section-'+item.id;
  sec.dataset.sectionView=item.id;
  const intro=el('div',undefined,'intro');
  append(
   intro,
   el('p',item.group+' · '+item.num,'fod-chapter-kicker'),
   el('h1',names[item.id]),
   el('p',descriptions[item.id],'fod-section-desc'),
  );
  sec.append(intro);
  if (item.id==='meeting' && formatPicker) {
   formatPicker.hidden=false;
   sec.append(formatPicker);
  }
  const body=el('div',undefined,'fod-section-body');
  body.setAttribute('aria-live','polite');
  sec.append(body);
  host.append(sec);
  sectionBodies.set(item.id,body);
 }
}

function renderSingleView(targetView, date, q) {
 const container=sectionBodies.get(targetView);
 if (!container || !data) return;
 view=targetView;
 out=container;
 if (targetView==='lookup') {
  if (container.dataset.mounted==='1') return;
  container.dataset.mounted='1';
  container.replaceChildren();
  showLookup();
  return;
 }
 container.replaceChildren();
 if(['quote','choice','wish'].includes(view)){readingShelf(view,date,q);return}
 if (['all','health','timeline'].includes(view)) {
  if(view==='all' && date && data.pendingAudioDates?.includes(date))out.append(pendingAudioNotice(date));
  const days=new Map(data.days.map(day=>[day.date,day]));
  if (view==='health') {
   for (const day of Object.keys(garminHealth?.days||{})) if (!days.has(day)) days.set(day,{date:day});
  }
  for (const key of [...days.keys()].sort().reverse()) {
   if (date && date!==key) continue;
   const day=days.get(key);
   const hasBrief = view !== 'timeline' && reportDay(day,q);
   if (view !== 'health') dayTimeline(day,q,view==='all',!hasBrief);
  }
  if (!out.children.length) out.append(el('p',q?'未找到匹配内容。':view==='health'?(garminRequest?'正在读取佳明数据…':garminHealth?.state==='unreadable'?'暂时无法读取佳明数据，可点击刷新。':'所选日期没有已整理的健康记录。'):'所选日期没有带时间的活动记录。','empty'));
  if (view==='health') out.prepend(garminLookup());
  return;
 }
 if(['meeting','conversation','event','actions'].includes(view)){
  if(view==='actions')renderFollowups(date,q);
  if(date && data.pendingAudioDates?.includes(date))out.append(pendingAudioNotice(date));
  for(const day of data.days)if(!date||day.date===date)appendDay(day,q);
 }
 else if(view==='knowledge'){const grid=el('div',undefined,'knowledge-grid');for(const k of data.knowledge){const c=append(el('article',undefined,'activity'),el('span',k.audience==='child'?'儿童学习':'成人学习与讨论','badge'),el('h2',k.title));for(const[key,label]of [['concepts','重点'],['methods','方法'],['examples','例子'],['questions','思考问题']])append(c,section(label,k[key]));if(k.sprouts?.length){const d=append(el('details'),el('summary','延伸思考'));append(d,section('可以继续想想',k.sprouts));c.append(d)}grid.append(c)}out.append(grid)}
 else if(view==='writing'){for(const w of data.writing){const c=append(el('article',undefined,'activity'),el('span','写作提纲','badge'),el('h2',w.title));for(const s of w.sections)append(c,section(s.title,s.texts));out.append(c)}}
 else if(view==='reviews'){for(const r of data.reviews.filter(x=>x.updated)){const c=append(el('article',undefined,'activity'),el('h2',r.start+' — '+r.end));for(const s of r.sections)append(c,section(s.title,[s.text]));if(r.missingDays.length)c.append(el('p','缺少记录的日期：'+r.missingDays.join('、'),'quiet'));out.append(c)}}
 if(!out.children.length||out.children.length===1&&!out.firstChild.children.length)out.replaceChildren(el('div','这组筛选下还没有记录。','empty'));
}

formatPicker.onchange=event=>{
 format=event.target.value;
 if (data) renderSingleView('meeting',document.querySelector('#date').value,document.querySelector('#search').value.trim());
};

function render(){
 showLegacyHistoryLink();
 if(['#calendar','#worklog-month'].includes(location.hash))window.history.replaceState(null,'','#worklog');
 ensureFlowSections();
 if(!data)return;
 syncDateOptions();
 const date=document.querySelector('#date').value,q=document.querySelector('#search').value.trim();
 renderSingleView('all',date,q);
 for (const item of flowOrder) renderSingleView(item.id,date,q);
 window.fod.syncView(location.hash.slice(1));
}
let loadTicket = 0;
let readingPending = false;
async function load() {
 const ticket = ++loadTicket;
 readingPending = true;
 try {
  const response = await fetch(base+'/api/products',{cache:'no-store'});
  const next = await response.json();
  if (!response.ok) throw Error(next.error || '读取失败');
  if (ticket !== loadTicket) return;
  const select = document.querySelector('#date');
  const date = initialDate ?? (dataLoaded ? select.value : next.days[0]?.date || '');
  select.replaceChildren(new Option('全部日期',''));
  for (const day of next.days) select.append(new Option(day.date,day.date));
  if (date && !next.days.some(day=>day.date===date)) select.append(new Option(date,date));
  select.value=date;
  data=next;
  dataLoaded=true;
  initialDate=null;
  render();
  return true;
 } catch(error) {
  if (ticket===loadTicket && !dataLoaded)
   sectionBodies.get('all').replaceChildren(el('p','暂时无法打开记录：'+error.message,'empty'));
  return false;
 } finally {
  if (ticket===loadTicket) readingPending=false;
 }
}
for(const b of document.querySelectorAll('[data-view]'))b.onclick=()=>window.fod.scrollToView(b.dataset.view,true);
window.addEventListener('hashchange',()=>{
 const target=location.hash.slice(1);
 if (target==='top') { window.scrollTo({top:0,behavior:'smooth'}); return; }
 window.fod.scrollToView(target || 'all', true);
});
document.querySelector('#date').onchange=render;document.querySelector('#search').oninput=render;

const startRun=document.querySelector('#start-run'),runStatus=document.querySelector('#run-status');
const pipelineProgress=document.querySelector('#pipeline-progress');
const pipelineStage=document.querySelector('#pipeline-stage');
const pipelineStageCount=document.querySelector('#pipeline-stage-count');
const pipelineTrack=document.querySelector('#pipeline-progress-track');
const pipelineFill=document.querySelector('#pipeline-progress-fill');
let runTimer=null;
let lastStatus;
let statusTicket=0;
let reloadPublished=false;
const desktopWindow=new URLSearchParams(location.search).get('desktop')==='1';
let startingRun=false;

function updateProgress(progress){
 if(!progress)return;
 const total=progress.total||3,step=progress.step||0,percent=Math.max(0,Math.min(100,progress.percent||0));
 pipelineStage.textContent=progress.label||'等待开始';
 pipelineStageCount.textContent=step+'/'+total;
 pipelineFill.style.width=percent+'%';
 pipelineProgress.dataset.state=progress.state||'idle';
 pipelineTrack.setAttribute('aria-valuenow',String(percent));
 pipelineTrack.setAttribute('aria-valuetext',`${progress.label||'等待开始'}，第${step}阶段，共${total}阶段，约${percent}%`);
}
function progressFor(status, pipeline){
 const phase=pipeline?.state,total=3;
 const make=(step,percent,label,state)=>({step,total,percent,label,state});
 if(status.state==='completed')return make(3,100,'本机处理与按天归档完成','completed');
 if(status.state==='failed')return make(phase==='audio_failed'?2:1,25,'处理或归档未完成','failed');
 if(status.state==='running'){
  if(status.resultState==='importing_audio')return make(1,15,'校验并导入录音','running');
  if(phase==='archiving_audio')return make(3,80,'按天归档','running');
  if(phase==='processing_audio')return make(2,35,'转写、声音分析与原文对齐','running');
  if(status.resultState==='waiting_for_mounted_audio')return make(1,8,'等待外部录音写入完成','waiting');
  if(status.resultState==='waiting_for_stable_files')return make(1,8,'等待录音文件稳定','waiting');
  return make(1,8,'检查录音来源','running');
 }
 if(status.state==='waiting')return make(1,8,'仍有待处理录音','waiting');
 return make(0,0,'等待开始','idle');
}

async function checkRun(){
 const ticket=++statusTicket;
 clearTimeout(runTimer);
 try{
  const r=await fetch(base+'/api/run-status',{cache:'no-store'});if(!r.ok)throw Error('读取失败');const s=await r.json();
  if(ticket!==statusTicket)return;
  if(desktopWindow&&s.mountWake&&!startingRun){
   await startProcessing('mount');
   return;
  }
  const wasPublishing = Boolean(lastStatus?.publishMonitor?.running || lastStatus?.analysisDate);
  const isPublishing = Boolean(s.publishMonitor?.running || s.analysisDate);
  const wasRefining = Boolean(lastStatus?.meetingMonitor?.running);
  const isRefining = Boolean(s.meetingMonitor?.running);
  if (lastStatus && (lastStatus.productsRevision!==s.productsRevision ||
      (wasPublishing && !isPublishing) || (wasRefining && !isRefining))) reloadPublished=true;
  lastStatus=s;
  if (s.publishMonitor) updatePublishPill(s.publishMonitor);
  if (s.meetingMonitor) updateMeetingPill(s.meetingMonitor);
  if (!publishMonitorPanel?.hidden && !monitorPollTimer && ((monitorMode==='publish' && isPublishing) || (monitorMode==='meeting' && isRefining))) scheduleMonitorPoll(200);
  const progress=progressFor(s,{state:s.phase});
  updateProgress(progress);
  runStatus.textContent=[s.state==='running'?progress.label:s.message,s.analysisDate && ('正在分析 '+s.analysisDate+' 的成果…')].filter(Boolean).join(' · ');
  startRun.disabled=s.state==='running';
  startRun.textContent=startRun.disabled?'正在处理…':'开始处理录音';
  if (!readingPending && (!dataLoaded || (reloadPublished && !isPublishing))) {
   reloadPublished=false;
   void load().then(ok=>{if(ok===false)reloadPublished=true});
  }
 }catch{if(ticket===statusTicket)runStatus.textContent='暂时无法读取处理状态';}
 finally{if(ticket===statusTicket)runTimer=setTimeout(checkRun,3000)}
}
async function startProcessing(trigger='manual'){
 if(startingRun)return;
 startingRun=true;
 startRun.disabled=true;runStatus.textContent='正在检查录音…';
 updateProgress({step:1,total:3,percent:5,label:'检查录音来源',state:'running'});
 try{
  const path=trigger==='mount'?'/api/run?trigger=mount':'/api/run';
  const r=await fetch(base+path,{method:'POST'});
  if(!r.ok)throw Error('启动失败');
  await checkRun();
 }
 catch{runStatus.textContent='暂时无法启动，请重试。';startRun.disabled=false}
 finally{startingRun=false}
}
startRun.onclick=()=>startProcessing();
document.querySelector('#refresh').onclick=()=>{void load();void checkRun();refreshGarmin()};
ensureFlowSections();
void load();
void checkRun();
refreshGarmin();

const settingsDialog=document.querySelector('#settings-dialog'),settingsStatus=document.querySelector('#settings-status');
document.querySelector('#open-settings').addEventListener('click',()=>window.fod.settings('daily'));
document.querySelector('#fod-sidebar-settings')?.addEventListener('click',()=>window.fod.settings('daily'));
let openingDaily;
async function loadSoundlogSettings(){
 settingsStatus.textContent='';
 dailyFeedback.hidden=true;
 dailyLogResult.hidden=true;
 cliScanResults.hidden=true;
 cliScanStatus.hidden=true;
 if(!dailyUpdating)openingDaily=awaitDailyStatus();
 try{const r=await fetch(base+'/api/audio-sources');if(!r.ok)throw Error('读取失败');const s=await r.json();document.querySelector('#sources-form button[type="submit"]').disabled=false;document.querySelector('#source-memos').checked=s.voiceMemos;document.querySelector('#source-auto-mount').checked=Boolean(s.autoProcessOnMount);document.querySelector('#source-directories').value=s.directories.join('\n');const history=await fetch(base+'/api/audio-imports');if(history.ok){const last=await history.json();if(last.date)settingsStatus.textContent='最近检查：导入 '+last.copied+' 份，重复 '+last.duplicates+' 份，跳过 '+last.skipped+' 份。'}}
 catch{settingsStatus.textContent='读取设置失败，请关闭后重试。';document.querySelector('#sources-form button[type="submit"]').disabled=true}
}
window.addEventListener('fod:soundlog-settings',()=>void loadSoundlogSettings());
document.querySelector('#close-settings').onclick=()=>settingsDialog.close();
document.querySelector('#sources-form').onsubmit=async event=>{
 event.preventDefault();const b=event.submitter;b.disabled=true;
 try{const r=await fetch(base+'/api/audio-sources',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({voiceMemos:document.querySelector('#source-memos').checked,autoProcessOnMount:document.querySelector('#source-auto-mount').checked,directories:document.querySelector('#source-directories').value.split('\n').map(x=>x.trim()).filter(Boolean)})});const s=await r.json();if(!r.ok)throw Error(s.error||'保存失败');settingsStatus.textContent=s.autoProcessOnMount?'已保存，匹配的外部存储接入后将自动处理。':'已保存。点击“开始处理录音”可手动导入。'}catch(e){settingsStatus.textContent=e.message}finally{b.disabled=false}
};

const dailyForm=document.querySelector('#daily-publishing-form');
const dailyEnabled=document.querySelector('#daily-enabled');
const dailyTime=document.querySelector('#daily-time');
const dailyCLI=document.querySelector('#daily-cli');
const scanDailyCLIs=document.querySelector('#scan-daily-clis');
const cliScanStatus=document.querySelector('#daily-cli-scan-status');
const cliScanResults=document.querySelector('#daily-cli-scan-results');
const dailySave=dailyForm.querySelector('button[type="submit"]');
const dailyRun=document.querySelector('#run-daily');
const dailyDate=document.querySelector('#daily-target-date');
let requestedDailyDate=null;
const dailyStatus=document.querySelector('#daily-run-status');
const dailyDetails=document.querySelector('#daily-run-details');
const dailyFeedback=document.querySelector('#daily-settings-status');
const deliveryStates={
 unknown:'运行状态未核实',
 published:'已发布', reused:'已核对现有成果', repaired:'已补齐发布',
 reused_source_unreadable:'已保留现有成果', no_sources:'当天没有可用资料',
 no_substantive_input:'当天没有需要整理的内容', failed:'发布失败', interrupted:'上次发布中断', cancelled:'已手动停止',
 ok:'已完成', partial:'部分来源未完成', skipped_no_items:'无候选事项', skipped_no_changes:'无新增变更',
 local_only:'仅本地巡检',
};
const dailySchedule=document.querySelector('#daily-schedule');
const dailyChanges=document.querySelector('#daily-changes');
const dailyRetry=document.querySelector('#daily-retry');
const dailyCheckLog=document.querySelector('#daily-check-log');
const dailyLogResult=document.querySelector('#daily-log-result');
const logStates={available:'有当天记录',no_entries:'可读取，当天无条目',missing:'文件不存在',unreadable:'文件不可读'};
let schedulerIssue=null, dailyLogMismatch=false, savedDailyTime, savedDailyEnabled, dailyReadId=0;
let dailyPoll, dailyReady=false, dailyUpdating=false, dailyRunning=false, dailyScanning=false, savedDailyCLI;

async function publishingRequest(body) {
 const options=body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{cache:'no-store'};
 const response=await fetch(base+'/api/daily-publishing', options);
 const result=await response.json();
 if(!response.ok)throw Error(result.error||'无法读取每日发布');
 return result;
}

function dailyControls() {
 const locked=!dailyReady||dailyUpdating||dailyRunning||dailyScanning||Boolean(schedulerIssue);
 const changed=dailyLogMismatch||dailyCLI.value!==savedDailyCLI||dailyTime.value!==savedDailyTime||dailyEnabled.checked!==savedDailyEnabled;
 const unavailable=!dailyCLI.value||dailyCLI.selectedOptions[0]?.disabled;
 for(const item of [dailyEnabled,dailyTime,dailyCLI])item.disabled=locked;
 dailySave.disabled=locked||!changed||(dailyEnabled.checked&&unavailable);
 dailyDate.disabled=dailyRunning||dailyUpdating;
 dailyRun.disabled=locked||changed||unavailable||!dailyDate.value;
 if(!dailyRunning)dailyRun.textContent=dailyDate.value?'发布 '+dailyDate.value+' 成果':'请选择发布日期';
 dailyChanges.hidden=!dailyReady||Boolean(schedulerIssue)||!changed;
 scanDailyCLIs.disabled=locked;
}

function setPublishingCLIOptions(agents, selected) {
 dailyCLI.replaceChildren(...agents.filter(agent=>agent.publishSupported).map(agent=>{
  const blocked=agent.checks?.some(check=>check.state==='blocked');
  const suffix=!agent.available?'（本机未找到）':blocked?'（诊断有阻塞）':'';
  const option=new Option(agent.label+suffix,agent.id);
  option.disabled=!agent.available;
  return option;
 }));
 dailyCLI.value=selected;
}

function showDailyStatus(result, loadSettings) {
 dailyLogMismatch=Boolean(result.logPathMismatch);
 const previousIssue=schedulerIssue;
 schedulerIssue=result.schedulerIssue||null;
 dailyEnabled.indeterminate=Boolean(schedulerIssue);
 if(loadSettings||previousIssue!==schedulerIssue){
  dailyEnabled.checked=Boolean(result.enabled);
  dailyTime.value=result.time;
  savedDailyCLI=result.cli;
  savedDailyTime=result.time;
  savedDailyEnabled=Boolean(result.enabled);
  const engine=result.cliOptions.find(agent=>agent.id===result.cli)?.label||result.cli;
  const cause={empty:'调度服务返回空内容',invalid:'调度响应无法识别',timeout:'调度服务超时',unavailable:'调度服务无法访问',failed:'调度查询失败',config:'任务与设置不一致'};
  dailySchedule.textContent=schedulerIssue?'未能确认定时状态，'+(cause[schedulerIssue]||'未知原因')+'。仍可选择日期核对资料。保存和发布已暂停，请重新读取设置。':result.enabled?'已启用 · 每天 '+result.time+' · '+engine:'定时已关闭 · 手动发布使用 '+engine;
  setPublishingCLIOptions(result.cliOptions,savedDailyCLI);
 }
 if(loadSettings || !dailyDate.value || requestedDailyDate){
  const previous=requestedDailyDate||dailyDate.value||document.querySelector('#date').value||result.targetDate;
  const dates=new Set([result.targetDate,...(result.availableDates||[]),...(data?.days||[]).map(d=>d.date),...(data?.pendingAudioDates||[])]);
  if(previous && previous<=result.targetDate)dates.add(previous);
  const available=[...dates].filter(d=>d && d<=result.targetDate).sort().reverse();
  dailyDate.replaceChildren(...available.map(d=>{
   const added=result.sourceChanges?.[d]?.added;
   const label=added?'（日结新增 '+added+' 条）':data?.pendingAudioDates?.includes(d)?'（待更新）':'';
   return new Option(d+label,d);
  }));
  dailyDate.value=available.includes(previous)?previous:result.targetDate;
  dailyLogResult.hidden=true;
  requestedDailyDate=null;
 }
 dailyReady=true;
 dailyRunning=result.running;
 dailyControls();
 const last=result.lastRun;
 const details=[];
 if(result.running){
  dailyStatus.textContent='正在发布 '+(result.runningDate||result.targetDate)+' 的成果…';
 }else if(last){
  dailyStatus.textContent=last.date+' · '+(deliveryStates[last.state]||'已检查');
  if(last.checkedAt)details.push(last.checkedAt.slice(0,16).replace('T',' '));
  details.push(last.trigger==='scheduled'?'定时触发':'手动触发');
 }else dailyStatus.textContent='暂无发布回执';
 if(!result.running && last?.unreadableCount){
  details.push('启动预检未能读取 '+(last.unreadableFiles?.join('、')||last.unreadableCount+' 项来源'));
 }
 if(!result.running && last?.workLogState && last.workLogState!=='unreadable'){
  details.push('预检工作日志'+(logStates[last.workLogState]||'未知'));
 }
 if(!result.running && last?.quietDay){
  details.push('空日自动巡检留痕');
 }
 if(!result.running && last?.ledgerStep){
  const ls=last.ledgerStep;
  if(ls.state==='failed')details.push(ls.error?'日结归档失败（已跳过：'+ls.error+'）':'日结归档失败（已跳过）');
  else if(ls.state==='partial')details.push('日结部分来源未读');
  else if(ls.state==='local_only')details.push(last.quietDay?'仅本地核对':'仅本地核对日结');
  else if(ls.placeholderWritten){
   if(!last.quietDay)details.push('空日自动巡检留痕');
  }else if(ls.addedCount>0)details.push('日结新增 '+ls.addedCount+' 条');
  else if(ls.state==='skipped_no_items'||ls.state==='skipped_no_changes'||ls.addedCount===0)details.push('日结无新增会话');
  if(ls.failedSourcesCount)details.push('日结有 '+ls.failedSourcesCount+' 个来源未读');
 }
 if(!result.running && last?.failedStep==='ledger')details.push('卡在日结归档步骤');
 if(!result.running && last?.engine){
  if(last.engine==='fod-daily-flow')details.push('统一流水线巡检');
  else{
   const engine=result.cliOptions.find(agent=>agent.id===last.engine);
   if(engine)details.push(engine.label);
  }
 }
 if(!result.running && last?.error)details.push(last.error);
 const late=Object.entries(result.sourceChanges||{}).filter(([,row])=>row.added);
 if(late.length)details.push('上次取材后日结有新增，可选择日期核对并补发。'+late.map(([day,row])=>day+' 新增 '+row.added+' 条').join('，'));
 if(dailyLogMismatch&&!schedulerIssue)details.push('后台日志仍指向其他目录，请保存发布设置以更新位置。');
 if(Object.values(result.sourceChanges||{}).some(row=>row.reason==='memory_unavailable'))details.push('记忆目录不可用，未核对日结。请检查数据位置后重启工作台。');
 else if(Object.values(result.sourceChanges||{}).some(row=>row.unavailable))details.push('部分日期无法核对日结');
 dailyDetails.textContent=details.join(' · ');
 dailyDetails.hidden=!details.length;
 if(result.running)dailyRun.textContent='发布中…';
 dailyRetry.hidden=!schedulerIssue;
 renderDailyQueue(result);
 clearTimeout(dailyPoll);
 if((result.running||(result.queue&&result.queue.pendingCount>0&&!result.queue.paused))&&settingsDialog.open)dailyPoll=setTimeout(()=>awaitDailyStatus(false),2500);
}

const dailyStopBtn=document.querySelector('#daily-stop-btn');
const dailyStuckBanner=document.querySelector('#daily-stuck-banner');
const dailyStuckText=document.querySelector('#daily-stuck-text');
const dailyResetPipelineBtn=document.querySelector('#daily-reset-pipeline');
const dailyQueueSummary=document.querySelector('#daily-queue-summary');
const dailyPauseBtn=document.querySelector('#daily-pause-btn');
const dailyClearQueueBtn=document.querySelector('#daily-clear-queue-btn');
const dailyQueuePending=document.querySelector('#daily-queue-pending');
const dailyQueueHistoryWrap=document.querySelector('#daily-queue-history-wrap');
const dailyQueueHistory=document.querySelector('#daily-queue-history');
const dailyMultiDates=document.querySelector('#daily-multi-dates');
const dailyEnqueueBtn=document.querySelector('#daily-enqueue-btn');
let lastDailyResult=null;

async function queueRequest(body){
 const response=await fetch(base+'/api/daily-publishing/queue',{
  method:'POST',
  headers:{'Content-Type':'application/json'},
  body:JSON.stringify(body),
 });
 const payload=await response.json();
 if(!response.ok)throw Error(payload.error||'队列操作失败');
 if(payload.daily)showDailyStatus(payload.daily,false);
 return payload;
}

function updateEnqueueButton(){
 if(!dailyEnqueueBtn||!dailyMultiDates)return;
 const picked=[...dailyMultiDates.querySelectorAll('input[type="checkbox"]:checked')].map(el=>el.value);
 dailyEnqueueBtn.disabled=!picked.length||Boolean(schedulerIssue);
 dailyEnqueueBtn.textContent=picked.length?`加入发布队列（已选 ${picked.length} 天）`:'加入发布队列';
}

function renderDailyQueue(result){
 lastDailyResult=result;
 const q=result.queue||{paused:false,running:false,activeItem:null,pending:[],pendingCount:0,history:[],pipelineStuck:null};
 if(dailyStopBtn){
  dailyStopBtn.hidden=!result.running;
  dailyStopBtn.disabled=false;
 }
 if(dailyStuckBanner&&dailyStuckText){
  const stuck=q.pipelineStuck;
  dailyStuckBanner.hidden=!stuck||Boolean(result.running);
  if(stuck){
   const stuckDays=(stuck.days&&stuck.days.length)?stuck.days.join('、'):'未知日期';
   dailyStuckText.textContent=`检测到残留未完成分析（${stuckDays}，状态 ${stuck.state}），可能阻塞后续发布。`;
  }
 }
 if(dailyQueueSummary){
  const bits=[];
  if(result.running)bits.push('运行中：'+(result.runningDate||q.activeItem?.date||result.targetDate));
  if(q.paused)bits.push('队列已暂停');
  if(q.pendingCount)bits.push(`待执行 ${q.pendingCount} 项`);
  dailyQueueSummary.textContent=bits.length?bits.join(' · '):'队列空闲';
 }
 if(dailyPauseBtn){
  dailyPauseBtn.textContent=q.paused?'继续队列':'暂停队列';
  dailyPauseBtn.disabled=false;
 }
 if(dailyClearQueueBtn){
  dailyClearQueueBtn.hidden=!q.pendingCount;
  dailyClearQueueBtn.disabled=false;
 }
 if(dailyQueuePending){
  dailyQueuePending.replaceChildren();
  const trigMap={manual:'手动',scheduled:'定时',retry:'重试'};
  const stepMap={all:'全流程',ledger:'仅日结',publish:'仅简报'};
  for(const item of (q.pending||[])){
   const row=document.createElement('div');
   row.className='fod-queue-item';
   const left=document.createElement('span');
   left.textContent=`${item.date} · ${trigMap[item.trigger]||item.trigger} · ${stepMap[item.step]||item.step}`;
   const rm=document.createElement('button');
   rm.type='button';
   rm.className='history-open';
   rm.textContent='移出';
   rm.onclick=async()=>{
    rm.disabled=true;
    try{await queueRequest({action:'remove',id:item.id});}
    catch(err){dailyFeedback.textContent=err.message;dailyFeedback.hidden=false;rm.disabled=false;}
   };
   row.append(left,rm);
   dailyQueuePending.append(row);
  }
 }
 if(dailyQueueHistoryWrap&&dailyQueueHistory){
  const hist=(q.history||[]).slice(0,5);
  dailyQueueHistoryWrap.hidden=!hist.length;
  dailyQueueHistory.replaceChildren();
  const stMap={completed:'已完成',failed:'失败',cancelled:'已停止',interrupted:'已中断'};
  for(const item of hist){
   const row=document.createElement('div');
   row.className='fod-queue-item';
   const text=`${item.date} · ${stMap[item.status]||item.status}`+(item.error?`（${item.error}）`:'');
   row.append(document.createTextNode(text));
   dailyQueueHistory.append(row);
  }
 }
 if(dailyMultiDates){
  const checked=new Set([...dailyMultiDates.querySelectorAll('input[type="checkbox"]:checked')].map(el=>el.value));
  const dates=[...new Set([result.targetDate,...(result.availableDates||[])])].filter(d=>d&&d<=result.targetDate).sort().reverse().slice(0,21);
  dailyMultiDates.replaceChildren();
  for(const d of dates){
   const lbl=document.createElement('label');
   const box=document.createElement('input');
   box.type='checkbox';
   box.value=d;
   box.checked=checked.has(d);
   box.onchange=updateEnqueueButton;
   const added=result.sourceChanges?.[d]?.added;
   const tag=d===result.targetDate?' 昨':(added?` +${added}`:'');
   lbl.append(box,document.createTextNode(d+tag));
   dailyMultiDates.append(lbl);
  }
  updateEnqueueButton();
 }
}

dailyStopBtn?.addEventListener('click',async()=>{
 if(!window.confirm('确定停止当前正在运行的每日发布？停止后将暂停队列并清理未完成状态。'))return;
 dailyStopBtn.disabled=true;
 dailyFeedback.hidden=true;
 try{
  const res=await queueRequest({action:'stop',pauseQueue:true});
  dailyFeedback.textContent=res.stopped?'已停止当前发布并暂停队列。':'当前没有运行中的发布任务，已刷新状态。';
  dailyFeedback.hidden=false;
  void pollActiveMonitor();
 }catch(err){
  dailyFeedback.textContent=err.message;
  dailyFeedback.hidden=false;
  dailyStopBtn.disabled=false;
 }
});
dailyResetPipelineBtn?.addEventListener('click',async()=>{
 dailyResetPipelineBtn.disabled=true;
 try{
  const res=await queueRequest({action:'reset-pipeline'});
  dailyFeedback.textContent=res.reset?'已复位残留管线状态，可以继续发布。':'当前管线已处于空闲状态。';
  dailyFeedback.hidden=false;
 }catch(err){
  dailyFeedback.textContent=err.message;
  dailyFeedback.hidden=false;
 }finally{dailyResetPipelineBtn.disabled=false;}
});
dailyPauseBtn?.addEventListener('click',async()=>{
 const paused=Boolean(lastDailyResult?.queue?.paused);
 dailyPauseBtn.disabled=true;
 try{
  await queueRequest({action:paused?'resume':'pause'});
  dailyFeedback.textContent=paused?'已继续队列执行。':'已暂停队列，当前运行完成后不再拉起下一项。';
  dailyFeedback.hidden=false;
 }catch(err){
  dailyFeedback.textContent=err.message;
  dailyFeedback.hidden=false;
 }finally{dailyPauseBtn.disabled=false;}
});
dailyClearQueueBtn?.addEventListener('click',async()=>{
 if(!window.confirm('确定清空所有待执行的排队日期？'))return;
 dailyClearQueueBtn.disabled=true;
 try{
  await queueRequest({action:'clear'});
  dailyFeedback.textContent='已清空待执行队列。';
  dailyFeedback.hidden=false;
 }catch(err){
  dailyFeedback.textContent=err.message;
  dailyFeedback.hidden=false;
 }finally{dailyClearQueueBtn.disabled=false;}
});
document.querySelector('#daily-pick-yesterday')?.addEventListener('click',()=>{
 if(!dailyMultiDates||!lastDailyResult)return;
 for(const box of dailyMultiDates.querySelectorAll('input[type="checkbox"]'))box.checked=(box.value===lastDailyResult.targetDate);
 updateEnqueueButton();
});
document.querySelector('#daily-pick-recent3')?.addEventListener('click',()=>{
 if(!dailyMultiDates)return;
 const boxes=[...dailyMultiDates.querySelectorAll('input[type="checkbox"]')];
 boxes.forEach((box,idx)=>{box.checked=idx<3;});
 updateEnqueueButton();
});
document.querySelector('#daily-pick-late')?.addEventListener('click',()=>{
 if(!dailyMultiDates||!lastDailyResult)return;
 for(const box of dailyMultiDates.querySelectorAll('input[type="checkbox"]'))box.checked=Boolean(lastDailyResult.sourceChanges?.[box.value]?.added);
 updateEnqueueButton();
});
document.querySelector('#daily-pick-none')?.addEventListener('click',()=>{
 if(!dailyMultiDates)return;
 for(const box of dailyMultiDates.querySelectorAll('input[type="checkbox"]'))box.checked=false;
 updateEnqueueButton();
});
dailyEnqueueBtn?.addEventListener('click',async()=>{
 if(!dailyMultiDates)return;
 const dates=[...dailyMultiDates.querySelectorAll('input[type="checkbox"]:checked')].map(el=>el.value).reverse();
 if(!dates.length)return;
 dailyEnqueueBtn.disabled=true;
 dailyFeedback.hidden=true;
 try{
  const res=await queueRequest({action:'enqueue',dates,step:'all'});
  for(const box of dailyMultiDates.querySelectorAll('input[type="checkbox"]'))box.checked=false;
  updateEnqueueButton();
  const addedN=(res.added||[]).length;
  const skippedN=(res.skipped||[]).length;
  dailyFeedback.textContent=`已加入队列 ${addedN} 天`+(skippedN?`（跳过已在队列中的 ${skippedN} 天）`:'')+'。';
  dailyFeedback.hidden=false;
  void pollActiveMonitor();
 }catch(err){
  dailyFeedback.textContent=err.message;
  dailyFeedback.hidden=false;
  updateEnqueueButton();
 }
});

async function awaitDailyStatus(loadSettings=true) {
 clearTimeout(dailyPoll);
 const id=++dailyReadId;
 dailyRetry.hidden=true;
 if(loadSettings){
  dailyReady=false;
  dailySchedule.textContent='';
  dailyStatus.textContent='正在读取发布设置…';
  dailyDetails.hidden=true;
  dailyControls();
 }
 try{
  const result=await publishingRequest();
  if(id!==dailyReadId)return;
  const finished=dailyRunning&&!result.running;
  showDailyStatus(result,loadSettings);
  if(finished)void checkRun();
 }catch(error){
  if(id!==dailyReadId)return;
  dailyReady=false;
  dailyControls();
  dailyRetry.hidden=false;
  dailyStatus.textContent='读取发布状态失败。';
  dailyDetails.textContent=error.message;
  dailyDetails.hidden=false;
 }
}

async function updateDaily(body, feedback) {
 if(!dailyReady||dailyUpdating||dailyRunning||schedulerIssue)return false;
 dailyUpdating=true;
 dailyControls();
 dailyFeedback.hidden=true;
 try{
  const result=await publishingRequest(body);
  showDailyStatus(result,body.action!=='run');
  dailyFeedback.textContent=result.schedulerIssue?'操作后的定时状态尚未核实，请重新读取。':feedback(result);
  dailyFeedback.hidden=false;
  return true;
 }catch(error){
  dailyFeedback.textContent=error.message;
  dailyFeedback.hidden=false;
  return false;
 }finally{dailyUpdating=false;dailyControls()}
}

dailyForm.onsubmit=event=>{
 event.preventDefault();
 updateDaily({enabled:dailyEnabled.checked,time:dailyTime.value,cli:dailyCLI.value},result=>{
  const label=result.cliOptions.find(agent=>agent.id===result.cli)?.label||result.cli;
  return result.enabled?'已保存。每天 '+result.time+' 使用 '+label+' 发布。':'已关闭定时发布。手动发布使用 '+label+'。';
 });
};
dailyForm.oninput=()=>{dailyFeedback.hidden=true;dailyControls()};
dailyForm.onchange=dailyControls;
dailyRetry.onclick=()=>awaitDailyStatus();
let reminderSeq=0, compareSeq=0, lastReminderChanges={};
async function refreshReminders(){
 const id=++reminderSeq;
 const bar=document.querySelector('#fod-late-bar');
 const box=document.querySelector('#fod-late');
 const dismissBtn=document.querySelector('#fod-late-dismiss');
 try{
  const response=await fetch(base+'/api/fod/reminders',{cache:'no-store'});
  const result=await response.json();
  if(id!==reminderSeq)return;
  if(!response.ok||result.unavailable)throw Error();
  lastReminderChanges=result.changes||{};
  box.replaceChildren();
  const entries=Object.entries(lastReminderChanges).reverse();
  let hasAdded=false;
  for(const [day,row] of entries){
   if(row&&row.added)hasAdded=true;
   const button=el('button',day+(row.added?' · 取材后日结新增 '+row.added+' 条，查看差异':' · 日结未核对，检查来源'),'history-open');
   button.type='button';
   button.onclick=async()=>{
    requestedDailyDate=day;
    window.fod.settings('daily');
    if(openingDaily)await openingDaily;
    if(settingsDialog.open&&dailyReady){
     if(dailyDate.value!==day&&[...dailyDate.options].some(opt=>opt.value===day))dailyDate.value=day;
     if(dailyDate.value===day){
      await dailyCheckLog.onclick();
      if(settingsDialog.open)dailyLogResult.scrollIntoView({block:'nearest'});
     }else{
      dailyLogResult.hidden=false;
      dailyLogResult.textContent='当前列表中暂未找到 '+day+'，请刷新设置后再核对。';
     }
    }
   };
   box.append(button);
  }
  const empty=!box.childElementCount;
  box.hidden=empty;
  if(dismissBtn)dismissBtn.hidden=empty||!hasAdded;
  if(bar)bar.hidden=empty;
 }catch{if(id===reminderSeq){if(bar)bar.hidden=false;box.hidden=false;if(dismissBtn)dismissBtn.hidden=true;box.textContent='暂未核对日结，请稍后刷新。'}}
}
document.querySelector('#fod-late-dismiss')?.addEventListener('click',async event=>{
 const btn=event.currentTarget;
 btn.disabled=true;
 try{
  const response=await fetch(base+'/api/fod/reminders/dismiss',{
   method:'POST',
   headers:{'Content-Type':'application/json'},
   body:JSON.stringify({changes:lastReminderChanges}),
  });
  if(response.ok)await refreshReminders();
 }finally{btn.disabled=false;}
});
document.querySelector('#refresh')?.addEventListener('click',refreshReminders);
window.addEventListener('pageshow',refreshReminders);
window.addEventListener('focus',refreshReminders);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refreshReminders()});
dailyCheckLog.onclick=async()=>{
 const day=dailyDate.value,id=++compareSeq;
 dailyCheckLog.disabled=true;
 dailyLogResult.hidden=false;
 dailyLogResult.textContent='正在核对当天资料…';
 try{
  const response=await fetch(base+'/api/daily-publishing/work-log?date='+encodeURIComponent(day),{cache:'no-store'});
  if(!response.ok)throw new Error();
  const result=await response.json();
  if(id!==compareSeq||dailyDate.value!==day||result.date!==day)return;
  const states={...logStates,unknown:'无记录',offline:'记忆库不可用',invalid:'校验失败'};
  const errors={no_heading:'未匹配当天日期标题',empty_section:'当天标题下没有正文',folder:'未能定位日志目录',permission:'权限不足',encoding:'编码错误',io:'读取错误'};
  const label=(state,info)=>errors[info?.reason] ? errors[info.reason]+(info.errno?' ('+info.errno+')':'') : states[state];
  const archive={unknown:'没有本机索引',absent:'索引中无当天录音',unlisted:'有记忆来源，本机索引无此日',unsynced:'有本机归档，未同步',synced:'与记忆库一致',different:'与记忆库内容或路径不同',local_only:'有归档，记忆来源无法核对',invalid:'无法校验本机归档'};
  const lines=[day+' · 预检 → 最近完成的取材 → 现在'];
  lines.push(({published:'已关联本轮发布快照',reused:'本轮沿用旧取材',latest:'仅显示最近快照，未关联到本轮'})[result.analysisMode]);
  if(result.sameLog!==undefined)lines.push(result.sameLog?'预检和当前日志位置、月份、解析规则相同':'日志位置、月份或解析规则不同');
  if(result.sameAnalysisFile!==undefined)lines.push(result.sameAnalysisFile?'取材和当前日志文件路径相同':'取材和当前日志文件路径不同');
  if(result.trigger)lines.push(result.trigger==='scheduled'?'定时运行':'手动运行');
  if(result.precheckedAt)lines.push('预检时间 '+result.precheckedAt.slice(0,16).replace('T',' '));
  for(const [key,title] of [['audio','录音素材'],['workLedger','工作日结'],['workLog','工作日志']]){
   const row=result.sources[key];
   const changes=[];
   for(const [field,verb] of [['added','新增'],['edited','修改'],['removed','减少']]){
    if(row[field])changes.push(verb+' '+row[field]+' 条');
   }
   lines.push(title+'　'+label(row.precheck,row.precheckError)+' → '+states[row.analysis]+' → '+label(row.now,row.error)
    +(row.changed?'。'+(changes.join('、')||'与取材时不同'):''));
  }
  lines.push('本机录音归档 · '+archive[result.archive]);
  lines.push('取材快照不代表正文已采用。核对不会重新发布。');
  dailyLogResult.textContent=lines.join('\n');
 }catch{if(id===compareSeq&&day===dailyDate.value)dailyLogResult.textContent='核对失败，请检查资料位置。'}
 finally{if(id===compareSeq)dailyCheckLog.disabled=false}
};
async function scanPublishingCLIs(verify='') {
 dailyScanning=true;
 dailyControls();
 cliScanStatus.textContent=verify?'正在用合成资料验证后台命令…':'正在检查本机 CLI 的启动和登录状态…';
 cliScanStatus.hidden=false;
 cliScanResults.hidden=true;
 try{
  if(verify){
   const probe=await fetch(base+'/api/daily-publishing/clis/verify-'+verify,{method:'POST'});
   const check=await probe.json();
   if(!probe.ok)throw Error(check.error||'后台验证失败');
  }
  const response=await fetch(base+'/api/daily-publishing/clis',{cache:'no-store'});
  const result=await response.json();
  if(!response.ok)throw Error(result.error||'扫描失败');
  if(dailyReady)setPublishingCLIOptions(result.clis,dailyCLI.value||savedDailyCLI);
  const found=result.clis.filter(agent=>agent.available);
  const blocked=found.filter(agent=>agent.checks.some(check=>check.state==='blocked')).length;
  cliScanStatus.textContent=found.length
   ?'找到 '+found.length+' 个本机入口，'+(blocked?'其中 '+blocked+' 个有阻塞。':'当前自检未发现阻塞。')
   :'当前搜索路径下未找到受识别的 Agent CLI。';
  const list=cliScanResults.querySelector('ul');
  list.replaceChildren(...result.clis.map(agent=>{
   const state=agent.available
    ? (agent.publishSupported?'已接入每日发布':'未接入每日发布') : '本机未找到';
   const item=append(el('li'),el('strong',agent.label),
    el('span',agent.bundled?'App 内置入口 · '+state:state),
    agent.path?el('code',agent.path):null);
   if(agent.backgroundPath&&agent.backgroundPath!==agent.path){
    item.append(el('code','定时任务入口 '+agent.backgroundPath));
   }
   for(const check of agent.checks){
    const time=check.checkedAt?' · '+new Date(check.checkedAt).toLocaleString():'';
    item.append(el('p',check.text+time,'cli-check '+check.state));
   }
   if(['agy','workbuddy'].includes(agent.id)&&agent.checks[0]?.state==='passed'){
    const button=el('button','验证后台命令','history-open');
    button.type='button';
    button.title='仅使用合成任务测试，可能调用模型';
    button.onclick=()=>scanPublishingCLIs(agent.id);
    item.append(button);
   }
   return item;
  }));
  cliScanResults.hidden=false;
  cliScanResults.open=true;
 }catch(error){
  cliScanStatus.textContent='无法扫描本机 CLI。'+error.message;
 }finally{dailyScanning=false;dailyControls()}
}
scanDailyCLIs.onclick=()=>scanPublishingCLIs();
dailyDate.onchange=()=>{dailyLogResult.hidden=true;dailyControls()};
dailyRun.onclick=async ()=>{
 const ok=await updateDaily({action:'run',date:dailyDate.value},()=> '已提交发布。关闭窗口后任务继续运行，可点击「查看实时终端监控」跟踪进展。');
 if(ok){void checkRun();if(!publishMonitorPanel?.hidden)void pollPublishLive();}
};
settingsDialog.addEventListener('close',()=>{dailyReadId++;clearTimeout(dailyPoll)});

/* ── Soundlog Publishing & Meeting-Minutes Live Monitor ───────────────── */
const publishPill = document.querySelector('#fod-publish-pill');
const publishPillText = document.querySelector('#fod-publish-pill-text');
const publishMonitorPanel = document.querySelector('#fod-publish-monitor');
const pmHeading = document.querySelector('#fod-pm-heading');
const pmBadge = document.querySelector('#fod-pm-badge');
const pmTabs = Array.from(document.querySelectorAll('[data-pm-mode]'));
const pmJobPicker = document.querySelector('#fod-pm-job-picker');
const pmTarget = document.querySelector('#fod-pm-target');
const pmElapsed = document.querySelector('#fod-pm-elapsed');
const pmHeartbeat = document.querySelector('#fod-pm-heartbeat');
const pmStats = document.querySelector('#fod-pm-stats');
const pmSteps = document.querySelector('#fod-pm-steps');
const pmCurrent = document.querySelector('#fod-pm-current');
const pmLog = document.querySelector('#fod-pm-log');
const pmCancel = document.querySelector('#fod-pm-cancel');
const pmKeyOnly = document.querySelector('#fod-pm-key-only');
const pmRefresh = document.querySelector('#fod-pm-refresh');
const pmClose = document.querySelector('#fod-pm-close');
const dailyOpenMonitor = document.querySelector('#daily-open-monitor');

const MONITOR_STEPS = {
 publish: ['日结与取材', '研读提炼', '生成成果', '归档核验'],
 meeting: ['准备素材', '研读分析', '生成校验', '落盘完成'],
};

let monitorMode = 'publish';
let meetingMonitorTarget = null;
let publishLiveData = null;
let publishLiveFetchedAt = 0;
let meetingLiveData = null;
let meetingLiveFetchedAt = 0;
let monitorPollTimer = null;
let monitorTickTimer = null;
let monitorPollRequest = 0;

function formatSeconds(sec) {
 if (sec === null || sec === undefined || !Number.isFinite(sec)) return '—';
 const s = Math.max(0, Math.floor(sec));
 if (s < 60) return s + ' 秒';
 const m = Math.floor(s / 60), r = s % 60;
 if (m < 60) return m + ' 分 ' + String(r).padStart(2, '0') + ' 秒';
 const h = Math.floor(m / 60);
 return h + ' 小时 ' + String(m % 60).padStart(2, '0') + ' 分';
}

function computeHealth(info, extraSec = 0) {
 if (!info) return { health: 'idle', label: '空闲', elapsed: null, idle: null };
 const elapsed = Number.isFinite(info.elapsedSeconds) ? info.elapsedSeconds + (info.running ? extraSec : 0) : null;
 const idle = Number.isFinite(info.idleSeconds) ? info.idleSeconds + (info.running ? extraSec : 0) : null;
 if (!info.running) return { health: info.health || 'idle', label: info.healthLabel || '空闲', elapsed, idle };
 if (idle !== null && idle >= 240) return { health: 'stalled', label: '疑似卡住', elapsed, idle };
 if (idle !== null && idle >= 90) return { health: 'thinking', label: '等待响应', elapsed, idle };
 return { health: 'active', label: '正常执行', elapsed, idle };
}

function describePublishPill(info, extraSec = 0) {
 if (!info) return null;
 const { health, label, idle } = computeHealth(info, extraSec);
 const shortDate = info.date ? info.date.slice(5) : '';
 let text = '任务监控';
 if (info.running) {
  const stepTag = info.stageIndex ? ' · ' + info.stageIndex + '/4 ' + (info.stageLabel || '') : '';
  const tail = health === 'stalled' ? ' · ' + formatSeconds(idle) + '无输出'
   : health === 'thinking' ? ' · 等待响应 ' + formatSeconds(idle)
   : (idle !== null ? ' · ' + formatSeconds(idle) + '前活跃' : '');
  text = (health === 'stalled' ? '疑似卡住 ' : '发布中 ') + (shortDate || '') + stepTag + tail;
 } else if (health === 'failed') {
  text = (shortDate ? shortDate + ' ' : '') + label;
 } else if (health === 'completed' && shortDate) {
  text = shortDate + ' ' + (label === '已完成' ? '已发布' : label);
 }
 const tip = '发布：' + (info.date ? info.date + ' · ' : '') + label + (info.currentAction ? ' — ' + info.currentAction : '');
 return { mode: 'publish', running: Boolean(info.running), health, label, text, tip };
}

function describeMeetingPill(info, extraSec = 0) {
 if (!info) return null;
 const { health, label, idle } = computeHealth(info, extraSec);
 const shortTitle = info.title ? (info.title.length > 8 ? info.title.slice(0, 8) + '…' : info.title) : '';
 const shortDate = info.date ? info.date.slice(5) : '';
 let text = '任务监控';
 if (info.running) {
  const stepTag = info.stageIndex ? ' · ' + info.stageIndex + '/4 ' + (info.stageLabel || '') : '';
  const tail = health === 'stalled' ? ' · ' + formatSeconds(idle) + '无输出'
   : health === 'thinking' ? ' · 等待响应 ' + formatSeconds(idle)
   : (idle !== null ? ' · ' + formatSeconds(idle) + '前活跃' : '');
  text = (health === 'stalled' ? '纪要卡住 ' : '梳理中 ') + (shortTitle || shortDate) + stepTag + tail;
 } else if (health === 'failed') {
  text = (shortTitle ? shortTitle + ' ' : '') + label;
 } else if (health === 'completed' && (shortTitle || shortDate)) {
  text = (shortTitle || shortDate) + ' 已梳理';
 }
 const tip = '纪要：' + ([info.date, info.title, label].filter(Boolean).join(' · ') || '空闲') + (info.currentAction ? ' — ' + info.currentAction : '');
 return { mode: 'meeting', running: Boolean(info.running), health, label, text, tip };
}

function updateCombinedPill(extraPub = 0, extraMm = 0) {
 if (!publishPill || !publishPillText) return;
 const pub = describePublishPill(publishLiveData, extraPub);
 const mm = describeMeetingPill(meetingLiveData, extraMm);
 const items = [pub, mm].filter(Boolean);
 if (!items.length) {
  publishPill.dataset.health = 'idle';
  publishPillText.textContent = '任务监控';
  publishPill.title = '查看每日发布与会议纪要实时监控';
  return;
 }
 const severity = { stalled: 5, failed: 4, thinking: 3, active: 2, completed: 1, idle: 0 };
 const runningItems = items.filter(item => item.running);
 const chosen = runningItems.length
  ? runningItems.sort((a, b) => (severity[b.health] || 0) - (severity[a.health] || 0))[0]
  : items.slice().sort((a, b) => {
     const diff = (severity[b.health] || 0) - (severity[a.health] || 0);
     if (diff !== 0) return diff;
     if (a.mode === 'publish') return -1;
     return 1;
    })[0];
 publishPill.dataset.health = chosen.health;
 publishPillText.textContent = chosen.text + (runningItems.length > 1 ? ' · +1' : '');
 publishPill.title = items.map(item => item.tip).join('\n');
}

function updatePublishPill(info, extraSec = 0) {
 if (info) publishLiveData = info;
 updateCombinedPill(extraSec, 0);
}

function updateMeetingPill(info, extraSec = 0) {
 if (info) meetingLiveData = info;
 updateCombinedPill(0, extraSec);
}

function syncMonitorChrome() {
 if (!publishMonitorPanel) return;
 publishMonitorPanel.dataset.mode = monitorMode;
 if (pmHeading) pmHeading.textContent = monitorMode === 'meeting' ? '会议纪要梳理监控' : 'Soundlog 发布监控';
 for (const tab of pmTabs) {
  const active = tab.dataset.pmMode === monitorMode;
  tab.classList.toggle('active', active);
  tab.setAttribute('aria-selected', String(active));
 }
 const labels = MONITOR_STEPS[monitorMode] || MONITOR_STEPS.publish;
 if (pmSteps) {
  for (const li of pmSteps.querySelectorAll('li')) {
   const idx = Number(li.dataset.step) - 1;
   const em = li.querySelector('em');
   if (em && labels[idx]) em.textContent = labels[idx];
  }
 }
 if (pmJobPicker) pmJobPicker.hidden = monitorMode !== 'meeting' || pmJobPicker.options.length === 0;
 const runningNow = monitorMode === 'meeting' ? meetingLiveData?.running : publishLiveData?.running;
 if (pmCancel) pmCancel.hidden = !runningNow;
 const open = !publishMonitorPanel.hidden;
 publishPill?.setAttribute('aria-expanded', String(open));
}

function syncMeetingJobPicker(live) {
 if (!pmJobPicker) return;
 const jobs = live?.recentJobs || [];
 if (!jobs.length) {
  pmJobPicker.replaceChildren();
  pmJobPicker.hidden = true;
  return;
 }
 const currentKey = (live.date && live.activityId) ? live.date + '|' + live.activityId : '';
 const frag = document.createDocumentFragment();
 for (const job of jobs) {
  const key = job.date + '|' + job.activityId;
  const statusTag = job.running ? '（梳理中）'
   : job.state === 'cancelled' ? '（已中止）'
   : job.state === 'failed' || job.state === 'interrupted' ? '（异常）'
   : job.state === 'completed' ? '（已完成）' : '';
  const label = (job.date ? job.date.slice(5) + ' · ' : '') + (job.title || job.activityId) + statusTag;
  frag.append(new Option(label, key));
 }
 pmJobPicker.replaceChildren(frag);
 if (currentKey && Array.from(pmJobPicker.options).some(opt => opt.value === currentKey)) {
  pmJobPicker.value = currentKey;
 }
 pmJobPicker.hidden = monitorMode !== 'meeting';
}

function renderMonitorEvents(events, mode) {
 if (!pmLog) return;
 const keyOnly = Boolean(pmKeyOnly?.checked);
 const rows = (events || []).filter(item => !keyOnly || item.key || item.isError || item.pending);
 const nearBottom = pmLog.scrollHeight - pmLog.scrollTop - pmLog.clientHeight < 36;
 if (!rows.length) {
  const emptyText = keyOnly
   ? '暂无关键步骤日志，可取消勾选查看全部终端事件。'
   : (mode === 'meeting' ? '暂无会议纪要梳理终端日志。' : '暂无发布终端日志。');
  pmLog.replaceChildren(el('div', emptyText, 'fod-pm-empty'));
  return;
 }
 const frag = document.createDocumentFragment();
 for (const item of rows) {
  const cls = 'fod-pm-row' + (item.isError ? ' error' : item.pending ? ' pending' : item.kind === 'result' ? ' result' : '');
  const row = el('div', undefined, cls);
  const durText = item.pending ? '执行中…' : (Number.isFinite(item.durationMs) ? (item.durationMs >= 1000 ? (item.durationMs / 1000).toFixed(1) + 's' : item.durationMs + 'ms') : '');
  append(
   row,
   el('span', item.time || '--:--:--', 'fod-pm-time'),
   el('span', item.label || item.kind || '', 'fod-pm-kind'),
   el('span', item.detail || '', 'fod-pm-detail'),
   el('span', durText, 'fod-pm-dur'),
  );
  frag.append(row);
 }
 pmLog.replaceChildren(frag);
 if (nearBottom) pmLog.scrollTop = pmLog.scrollHeight;
}

function renderMonitorPanel(mode, live, extraSec = 0) {
 if (!publishMonitorPanel || !live || mode !== monitorMode) return;
 const { health, label, elapsed, idle } = computeHealth(live, extraSec);
 publishMonitorPanel.dataset.health = health;
 pmBadge.textContent = label;
 if (pmCancel) {
  pmCancel.hidden = !((mode === 'meeting' || mode === 'publish') && live.running);
  if (mode === 'publish') {
   pmCancel.title = '停止当前每日发布';
   if (!pmCancel.disabled) pmCancel.textContent = '停止发布';
  } else {
   pmCancel.title = '中止当前会议纪要梳理';
   if (!pmCancel.disabled) pmCancel.textContent = '中止梳理';
  }
  if (!live.running) { pmCancel.disabled = false; pmCancel.textContent = mode === 'publish' ? '停止发布' : '中止梳理'; }
 }
 const engineTag = live.engine ? ' · ' + live.engine : '';
 const pidTag = live.running && live.pid ? ' · PID ' + live.pid : '';
 if (mode === 'meeting') {
  const meetingName = live.title || live.activityId || '暂无任务';
  const datePart = live.date ? '（' + live.date + '）' : '';
  pmTarget.textContent = '会议：' + meetingName + datePart + engineTag + pidTag;
 } else {
  pmTarget.textContent = '日期：' + (live.date || '—') + engineTag + pidTag;
 }
 pmElapsed.textContent = '已耗时：' + formatSeconds(elapsed);
 pmHeartbeat.textContent = live.running
  ? '最近输出：' + (idle === 0 ? '刚刚' : formatSeconds(idle) + '前')
  : '最后更新：' + (live.lastActivityAt || (live.checkedAt ? live.checkedAt.slice(11, 16) : '—'));
 pmStats.textContent = '调用：' + (live.toolCalls || 0) + (live.errorCount ? ' · 报错 ' + live.errorCount : '');
 const stepIndex = live.stage === 'done' ? 5 : (live.stageIndex || 0);
 const errorStep = stepIndex || 1;
 for (const li of pmSteps.querySelectorAll('li')) {
  const n = Number(li.dataset.step);
  li.classList.toggle('done', n < stepIndex || (!live.running && health === 'completed'));
  li.classList.toggle('active', live.running && n === stepIndex);
  li.classList.toggle('error', !live.running && health === 'failed' && n === errorStep);
 }
 if (health === 'stalled') {
  pmCurrent.textContent = '⚠ 已超过 ' + formatSeconds(idle) + ' 无新终端输出，可能卡在模型响应或外部命令。当前步骤：' + (live.currentAction || live.stageLabel);
 } else if (live.currentAction) {
  pmCurrent.textContent = live.currentAction;
 } else if (mode === 'meeting') {
  pmCurrent.textContent = live.running ? '正在执行 ' + (live.stageLabel || '纪要梳理') + '…' : '暂无进行中的会议纪要梳理任务。';
 } else {
  pmCurrent.textContent = live.running ? '正在执行 ' + (live.stageLabel || '发布任务') + '…' : '最近一次发布已结束，暂无进行中的任务。';
 }
 if (mode === 'meeting' && extraSec === 0) syncMeetingJobPicker(live);
 if (extraSec === 0) renderMonitorEvents(live.events, mode);
}

function scheduleMonitorPoll(delay) {
 clearTimeout(monitorPollTimer);
 monitorPollTimer = setTimeout(() => void pollActiveMonitor(), delay);
}

function ensureMonitorTicker() {
 if (monitorTickTimer) return;
 monitorTickTimer = setInterval(() => {
  const pubRunning = Boolean(publishLiveData?.running);
  const mmRunning = Boolean(meetingLiveData?.running);
  if (!pubRunning && !mmRunning) {
   clearInterval(monitorTickTimer);
   monitorTickTimer = null;
   return;
  }
  const extraPub = pubRunning ? Math.floor((Date.now() - publishLiveFetchedAt) / 1000) : 0;
  const extraMm = mmRunning ? Math.floor((Date.now() - meetingLiveFetchedAt) / 1000) : 0;
  updateCombinedPill(extraPub, extraMm);
  if (pubRunning && !publishMonitorPanel.hidden && monitorMode === 'publish') renderMonitorPanel('publish', publishLiveData, extraPub);
  if (mmRunning && !publishMonitorPanel.hidden && monitorMode === 'meeting') renderMonitorPanel('meeting', meetingLiveData, extraMm);
 }, 1000);
}

async function pollActiveMonitor() {
 const reqId = ++monitorPollRequest;
 const mode = monitorMode;
 clearTimeout(monitorPollTimer);
 monitorPollTimer = null;
 try {
  let url = base + '/api/daily-publishing/live';
  if (mode === 'meeting') {
   const qs = new URLSearchParams();
   if (meetingMonitorTarget?.date) qs.set('date', meetingMonitorTarget.date);
   if (meetingMonitorTarget?.activityId) qs.set('activityId', meetingMonitorTarget.activityId);
   url = base + '/api/meeting-minutes/live' + (qs.toString() ? '?' + qs.toString() : '');
  }
  const response = await fetch(url, { cache: 'no-store' });
  if (!response.ok) throw Error('无法读取实时监控');
  const live = await response.json();
  if (reqId !== monitorPollRequest || mode !== monitorMode) return;
  if (mode === 'meeting') {
   const finished = Boolean(meetingLiveData?.running && !live.running);
   meetingLiveData = live;
   meetingLiveFetchedAt = Date.now();
   if (live.date && live.activityId) meetingMonitorTarget = { date: live.date, activityId: live.activityId };
   updateMeetingPill(live, 0);
   renderMonitorPanel('meeting', live, 0);
   if (live.running) ensureMonitorTicker();
   if (finished) {
    void checkRun();
    void load();
    void refreshReminders();
   }
   if (!publishMonitorPanel.hidden || live.running) {
    scheduleMonitorPoll(live.running ? 2000 : 6000);
   }
  } else {
   const finished = Boolean(publishLiveData?.running && !live.running);
   publishLiveData = live;
   publishLiveFetchedAt = Date.now();
   updatePublishPill(live, 0);
   renderMonitorPanel('publish', live, 0);
   if (live.running) ensureMonitorTicker();
   if (finished) {
    void checkRun();
    void load();
    void refreshReminders();
   }
   if (!publishMonitorPanel.hidden || live.running) {
    scheduleMonitorPoll(live.running ? 2000 : 6000);
   }
  }
 } catch {
  if (reqId === monitorPollRequest && !publishMonitorPanel.hidden) {
   pmCurrent.textContent = mode === 'meeting' ? '暂时无法读取会议纪要梳理监控，稍后自动重试…' : '暂时无法读取发布监控，稍后自动重试…';
   scheduleMonitorPoll(4000);
  }
 }
}

function pollPublishLive() {
 if (monitorMode === 'publish') return pollActiveMonitor();
}

function openMonitor(mode, target = null) {
 if (!publishMonitorPanel) return;
 monitorMode = mode;
 if (mode === 'meeting' && target) meetingMonitorTarget = target;
 publishMonitorPanel.hidden = false;
 syncMonitorChrome();
 const cached = mode === 'meeting' ? meetingLiveData : publishLiveData;
 if (cached && (mode !== 'meeting' || !target || (cached.date === target.date && cached.activityId === target.activityId))) {
  renderMonitorPanel(mode, cached, 0);
 }
 void pollActiveMonitor();
}

function closeMonitor() {
 if (!publishMonitorPanel) return;
 publishMonitorPanel.hidden = true;
 syncMonitorChrome();
 const activeData = monitorMode === 'meeting' ? meetingLiveData : publishLiveData;
 if (!activeData?.running) {
  clearTimeout(monitorPollTimer);
  monitorPollTimer = null;
 }
}

publishPill?.addEventListener('click', () => {
 if (!publishMonitorPanel.hidden) {
  closeMonitor();
  return;
 }
 const mmUrgent = Boolean(meetingLiveData?.running || (meetingLiveData?.health === 'failed' && !publishLiveData?.running));
 const pubUrgent = Boolean(publishLiveData?.running || publishLiveData?.health === 'failed');
 const nextMode = mmUrgent && !pubUrgent ? 'meeting' : (pubUrgent ? 'publish' : monitorMode);
 openMonitor(nextMode || 'publish');
});
for (const tab of pmTabs) {
 tab.addEventListener('click', () => {
  const nextMode = tab.dataset.pmMode;
  if (nextMode && nextMode !== monitorMode) openMonitor(nextMode);
 });
}
pmJobPicker?.addEventListener('change', () => {
 const [date, activityId] = (pmJobPicker.value || '').split('|');
 if (date && activityId) {
  meetingMonitorTarget = { date, activityId };
  void pollActiveMonitor();
 }
});
pmCancel?.addEventListener('click', async () => {
 if (monitorMode === 'publish') {
  if (!window.confirm('确定停止当前每日发布？停止后将暂停队列并清理未完成状态。')) return;
  pmCancel.disabled = true;
  pmCancel.textContent = '停止中…';
  try {
   await queueRequest({ action: 'stop', pauseQueue: true });
   await pollActiveMonitor();
   void checkRun();
  } catch (error) {
   pmCurrent.textContent = '停止失败：' + error.message;
   pmCancel.disabled = false;
   pmCancel.textContent = '停止发布';
  }
  return;
 }
 const target = meetingMonitorTarget || (meetingLiveData?.date && meetingLiveData?.activityId ? { date: meetingLiveData.date, activityId: meetingLiveData.activityId } : null);
 if (!target) return;
 pmCancel.disabled = true;
 pmCancel.textContent = '中止中…';
 try {
  const response = await fetch(base + '/api/meeting-minutes/cancel', {
   method: 'POST',
   headers: { 'Content-Type': 'application/json' },
   body: JSON.stringify(target),
  });
  const result = await response.json();
  if (!response.ok) throw Error(result.error || '中止失败');
  await pollActiveMonitor();
  void checkRun();
 } catch (error) {
  pmCurrent.textContent = '中止失败：' + error.message;
  pmCancel.disabled = false;
  pmCancel.textContent = '中止梳理';
 }
});
pmClose?.addEventListener('click', () => closeMonitor());
pmRefresh?.addEventListener('click', () => void pollActiveMonitor());
pmKeyOnly?.addEventListener('change', () => {
 const activeData = monitorMode === 'meeting' ? meetingLiveData : publishLiveData;
 if (activeData) renderMonitorEvents(activeData.events, monitorMode);
});
dailyOpenMonitor?.addEventListener('click', () => {
 if (settingsDialog.open) settingsDialog.close();
 openMonitor('publish');
});

function showMemoryLookup() {
 const panel = el('section');
 const form = el('form', undefined, 'activity lookup-form');
 const scope = el('select'), words = el('input'), start = el('input'), end = el('input');
 for (const [label,value] of [['全部记忆笔记','all'],['长期记忆','memory'],['工作日结','ledger'],['Soundlog 笔记','soundlog']])
  scope.append(new Option(label,value));
 words.maxLength = 160;
 words.placeholder = '例如：统一归档';
 start.type = end.type = 'date';
 const search = el('button','搜索记忆库','history-open');
 search.type = 'submit';
 const results = el('section');
 results.setAttribute('aria-live','polite');
 append(form, append(el('label','记忆范围'),scope), append(el('label','关键词'),words),
  append(el('div',undefined,'lookup-dates'), append(el('label','开始日期'),start),
   append(el('label','结束日期'),end)), search);
 append(panel, form, results);

 function sourceCard(row) {
  const card = append(el('article',undefined,'activity lookup-result'),
   el('p',[row.source,row.date].filter(Boolean).join(' · '),'quiet'),
   el('h3',row.title), el('p',row.excerpt,'lookup-text'));
  const source = append(el('details'),el('summary','查看笔记原文片段'));
  const original = el('p',undefined,'lookup-text');
  append(source, original, el('p',row.permalink || row.locator.path,'quiet'));
  source.ontoggle = async () => {
   if (!source.open || source.dataset.loaded) return;
   source.dataset.loaded = '1';
   original.textContent = '正在读取…';
   try {
    const excerpt = await localLookup('memory-excerpt',row.locator);
    original.textContent = '从第 ' + excerpt.fromLine + ' 行开始\n' + excerpt.content;
   } catch (error) {
    original.textContent = error.message;
    delete source.dataset.loaded;
   }
  };
  card.append(source);
  return card;
 }

 let revision = 0;
 form.onsubmit = async event => {
  event.preventDefault();
  const ticket = ++revision;
  const request = {query:words.value.trim(),scope:scope.value,from:start.value,to:end.value};
  search.disabled = true;
  results.replaceChildren(el('p','正在查找本机笔记…','quiet'));
  try {
   const result = await localLookup('memory-search',request);
   if (ticket !== revision) return;
   const sources = Object.entries(result.sources).filter(([,count])=>count).map(([name,count])=>name+' '+count+' 篇');
   const status = '命中 ' + result.total + ' 篇，显示 ' + result.matches.length + ' 篇' +
    (sources.length ? ' · ' + sources.join('、') : '') +
    (result.limited || result.skipped ? ' · 有部分笔记未能扫描' : '');
   results.replaceChildren(el('p',status,'quiet'));
   if (!result.matches.length) return;
   const explain = el('button','用模型整理说明','history-open');
   explain.type = 'button';
   const answer = el('div');
   results.append(append(el('div',undefined,'activity local-lookup-panel'),
    el('p','此操作会把搜索词和最多六条摘录发给 Hermes 配置的模型。','quiet'),explain,answer),
    ...result.matches.map(sourceCard));
   explain.onclick = async () => {
    explain.disabled = true;
    answer.replaceChildren(el('p','正在整理…','quiet'));
    try {
     const data = await localLookup('memory-explain',{...request,allowModel:true});
     if (ticket !== revision) return;
     answer.replaceChildren();
     if (!data.sections.length) answer.append(el('p',data.message,'quiet'));
     for (const part of data.sections)
      answer.append(el('p',part.text+' '+part.sourceIds.map(id=>'['+id+']').join(' '),'lookup-text'));
     for (const source of data.sources)
      answer.append(el('p','['+source.id+'] '+source.title,'quiet'), sourceCard(source));
    } catch (error) {
     answer.replaceChildren(el('p',error.message,'empty'));
    } finally { explain.disabled = false; }
   };
  } catch (error) {
   results.replaceChildren(el('p',error.message,'empty'));
  } finally { search.disabled = false; }
 };
 return panel;
}

function showLookup() {
 const source = el('select');
 source.append(new Option('记忆库','memory'),new Option('已发布成果','delivery'));
 const memoryPanel = showMemoryLookup(), deliveryPanel = el('section');
 function changeSource() {
  memoryPanel.hidden = source.value !== 'memory';
  deliveryPanel.hidden = source.value !== 'delivery';
 }
 source.onchange = changeSource;
 append(out,append(el('div',undefined,'activity lookup-form'),append(el('label','搜索来源'),source)),
  memoryPanel,deliveryPanel);
 changeSource();
 const form = el('form', undefined, 'activity lookup-form');
 const dates = el('div', undefined, 'lookup-dates');
 const start = el('input'), end = el('input');
 start.type = end.type = 'date';
 append(dates, append(el('label', '开始日期'), start), append(el('label', '结束日期'), end));
 const mode = el('select');
 mode.setAttribute('aria-label', '方式');
 mode.append(new Option('关键词搜索', 'search'), new Option('自然语言问答', 'answer'));
 const input = el('textarea');
 input.rows = 3;
 input.required = true;
 const submit = el('button', '搜索', 'history-open');
 submit.type = 'submit';
 const hint = el('p', '', 'quiet');
 const results = el('section');
 let revision = 0;
 results.setAttribute('aria-live', 'polite');

 function updateMode() {
  const asking = mode.value === 'answer';
  input.placeholder = asking ? '例如：这段时间哪些会议留下了待办？按日期列出。' : '例如：压力传感器';
  input.maxLength = asking ? 2000 : 200;
  submit.textContent = asking ? '用 Hermes 回答' : '搜索';
  hint.textContent = asking ? '留空默认查最近 7 天。问答使用 Hermes 配置的模型和范围内的已发布成果。'
   : '留空搜索全部已发布日期。多个关键词可用空格分隔。';
 }
 updateMode();
 mode.onchange = updateMode;
 append(form, append(el('label', '方式'), mode), dates,
  append(el('label', '搜索内容'), input), hint, submit);
 append(deliveryPanel, form, results);

 function excerpt(row) {
  const card = el('article', undefined, 'activity lookup-result');
  append(card, el('p', row.date + ' · ' + row.kind, 'quiet'), el('h2', row.title),
   el('p', row.text, 'lookup-text'), documentDetails('打开该日完整复盘', row.path));
  card.id = 'lookup-source-' + row.id;
  return card;
 }

 function coverage(result) {
  if (!result.calendarDays) return '当前没有发布日期。';
  return result.from + ' 至 ' + result.to + ' · ' + result.publishedDays + '/' +
   result.calendarDays + ' 天有成果';
 }

 async function searchPage(query, range, ticket, offset = 0) {
  const params = new URLSearchParams({q: query, offset: String(offset), ...range});
  const response = await fetch(base + '/api/delivery-search?' + params);
  const result = await response.json();
  if (!response.ok) throw Error(result.error || '读取搜索结果失败');
  if (ticket !== revision) return;
  if (!offset) results.replaceChildren(el('p', coverage(result) + ' · ' + result.total + ' 条匹配', 'quiet'));
  for (const row of result.matches) results.append(excerpt(row));
  const next = offset + result.matches.length;
  if (result.matches.length && next < result.total) {
   const more = el('button', '加载更多', 'history-open');
   more.onclick = async () => {
    more.disabled = true;
    try { await searchPage(query, range, ticket, next); more.remove(); }
    catch (error) {
     more.disabled = false;
     if (ticket === revision) results.append(el('p', error.message, 'quiet'));
    }
   };
   results.append(more);
  }
 }

 form.onsubmit = async event => {
  event.preventDefault();
  const query = input.value.trim();
  if (!query) return;
  const range = {};
  if (start.value) range.from = start.value;
  if (end.value) range.to = end.value;
  const asking = mode.value === 'answer';
  const ticket = ++revision;
  submit.disabled = true;
  results.replaceChildren(el('p', asking ? '正在根据成果整理回答…' : '正在搜索…', 'quiet'));
  try {
   if (!asking) {
    await searchPage(query, range, ticket);
    return;
   }
   const response = await fetch(base + '/api/delivery-answer', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({question: query, ...range}),
   });
   const result = await response.json();
   if (!response.ok) throw Error(result.error || '生成回答失败');
   const scope = coverage(result) + ' · 使用 ' + result.used + '/' + result.available + ' 条成果';
   results.replaceChildren(el('p', scope, 'quiet'));
   if (!result.sections.length) {
    results.append(el('p', result.message, 'empty'));
    return;
   }
   const answer = el('article', undefined, 'activity');
   answer.append(el('h2', '回答'));
   for (const part of result.sections) {
    const paragraph = el('p', part.text, 'lookup-text');
    for (const id of part.sourceIds) {
     const link = el('a', '[' + id + ']', 'lookup-citation');
     link.href = '#lookup-source-' + id;
     link.onclick = event => {
      event.preventDefault();
      document.getElementById('lookup-source-' + id)?.scrollIntoView();
     };
     paragraph.append(link);
    }
    answer.append(paragraph);
   }
   results.append(answer, el('h2', '引用成果', 'day-heading'));
   for (const source of result.sources) {
    const card = excerpt(source);
    card.querySelector('h2').prepend('[' + source.id + '] ');
    results.append(card);
   }
  } catch (error) {
   results.replaceChildren(el('p', error.message, 'empty'));
  } finally {
   submit.disabled = false;
  }
 };
}


function readingShelf(kind, date, query) {
 const rows = (data.readingCards || []).filter(card=>card.kind===kind && matches(card,query)
  && (!date || card.history.some(step=>step.date===date)));
 for (const item of rows) {
  const card = el('article',undefined,'editorial '+kind);
  card.append(el('p',item.history.map(step=>step.date).filter((v,i,a)=>!i||v!==a[i-1]).join(' · '),'meta'));
  card.append(el('h2',item.title));
  if (kind==='quote') {
   card.append(el('blockquote',item.quote),el('p',item.context));
   const back=append(el('details'),el('summary','翻看解读'),el('p',item.reading));
   card.append(back,el('small','摘自录音机器稿'));
  } else {
   if (kind==='choice') {
    card.append(section('可选方案',item.options),el('h3','取舍依据'),el('p',item.focus));
   } else {
    card.append(el('h3','愿望的由来'),el('p',item.reason),el('h3','下一步'),el('p',item.nextStep));
   }
   card.append(section('记录中的进展',item.history.map(step=>step.date+' · '+step.text)));
  }
  out.append(card);
 }
 if (!rows.length) {
  out.append(el('p',query?'未找到匹配的记录。':'所选日期暂无此类记录。','empty'));
  if (date && (data.readingCards||[]).some(card=>card.kind===kind)) {
   const all=el('button','查看全部日期','history-open');
   all.onclick=()=>{document.querySelector('#date').value='';render()};
   out.append(all);
  }
 }
}

function reminderControl(title) {
 const box=el('details',undefined,'reminder-control');
 const form=el('form'), time=el('input'), submit=el('button','创建提醒'), receipt=el('span');
 time.type='datetime-local';time.required=true;time.setAttribute('aria-label','提醒日期与本机时间');
 receipt.setAttribute('role','status');
 form.onsubmit=async event=>{
  event.preventDefault();
  submit.disabled=true;
  try {
   const response=await fetch(base+'/api/reading-reminder',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({title,when:time.value})});
   const result=await response.json();
   if (!response.ok || !result.created) throw Error(result.error||'创建失败');
   receipt.textContent='已加入系统提醒事项';
  } catch(error){receipt.textContent=error.message}
  finally{submit.disabled=false}
 };
 form.append(time,submit,receipt);box.append(el('summary','设为我的提醒'),form);
 return box;
}
