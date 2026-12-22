'use strict';
history.scrollRestoration='manual';
const base=location.pathname.replace(/\/debug\/?$/,'').replace(/\/$/,''), main=document.querySelector('#main');
const labels={journal:'生活记录',minutes:'讨论纪要',actions:'历史事项',child_learning:'儿童学习',adult_learning:'成人学习'};
const stateLabels={request:'提出要求',commitment:'作出承诺',proposal:'建议或备选',reported_completed:'原话称已完成',reported_cancelled:'原话称取消',reported_rescheduled:'原话称改期',question:'疑问',unknown:'状态未明'};
const pages={'home': '调试概览', 'pipeline': '处理与连接', 'history': '文件处理历史', 'days': '原文时间线', 'tasks': '事项关联核查', 'personal': '本人事项依据', 'voice': '声音校准', 'me': '声音归属核查', 'knowledge': '知识来源', 'studio': '素材对照', 'reviews': '复盘覆盖范围'};
let data=null,route='home',revision=0,daySelected=new URLSearchParams(location.search).get('date')||'',dayCategory='all',dayQuery='',taskFilter='all',taskQuery='',taskLimit=40,knowledgeFilter='all',studioFilter='writingPlans';
const comparison=new Map();let playingAudio=null;
const H=(tag,text,cls)=>{const e=document.createElement(tag);if(text!==undefined&&text!==null)e.textContent=text;if(cls)e.className=cls;return e};
const add=(parent,...children)=>{for(const child of children.flat())if(child)parent.append(child);return parent};
const button=(text,fn,cls='text-button')=>{const b=H('button',text,cls);b.type='button';b.onclick=fn;return b};
const tag=(text,cls='')=>H('span',text,'tag '+cls);
const empty=(text='这里还没有已交付内容。新资料整理完成后会出现在这里。')=>H('div',text,'empty');
const title=(name,description,action)=>add(H('div',null,'intro'),add(H('div'),H('div','SOUNDLOG / '+pages[route],'eyebrow'),H('h1',name),H('p',description,'subtitle')),action);
const heading=(text,action)=>add(H('div',null,'section-heading'),H('h2',text),action);
const fileURL=path=>base+'/files/'+path.split('/').map(encodeURIComponent).join('/');
async function api(path,options){const response=await fetch(base+'/api/'+path,options);let result;try{result=await response.json()}catch{throw Error('服务返回了无法读取的结果，请重新打开工作台。')}if(!response.ok)throw Error(result.error||'读取失败');return result}
function toast(text){const t=document.querySelector('#toast');t.textContent=text;t.hidden=false;clearTimeout(toast.timer);toast.timer=setTimeout(()=>t.hidden=true,4500)}
function modal(name,body){if(playingAudio)playingAudio.pause();document.querySelector('#detail-title').textContent=name;document.querySelector('#detail-body').replaceChildren(body);const dialog=document.querySelector('#detail');if(!dialog.open)dialog.showModal()}
function doc(path,name){const body=H('div'),a=H('a','在独立页面打开 ↗','text-button');a.href=fileURL(path);a.target='_blank';a.rel='noopener';const frame=H('iframe',null,'doc-frame');frame.title=name;frame.setAttribute('sandbox','allow-same-origin');frame.src=fileURL(path);add(body,a,H('p'),frame);if(playingAudio)playingAudio.pause();modal(name,body)}
function audioControl(e){const panel=H('div',null,'audio-panel'),load=button('▷ 回听这一句',async()=>{load.disabled=true;try{const info=await api('audio?id='+encodeURIComponent(e.id));const audio=H('audio');audio.controls=true;audio.preload='metadata';audio.src=info.url+'#t='+info.start+','+info.end;audio.setAttribute('aria-label','原音频片段回放');const note=H('p','原文件内 '+info.start.toFixed(2)+'—'+info.end.toFixed(2)+' 秒；按原始偏移定位。','muted');audio.onloadedmetadata=()=>{audio.currentTime=info.start};audio.onplay=()=>{if(playingAudio&&playingAudio!==audio)playingAudio.pause();playingAudio=audio;if(audio.currentTime<info.start||audio.currentTime>=info.end)audio.currentTime=info.start};audio.ontimeupdate=()=>{if(audio.currentTime>=info.end&&!audio.paused){audio.pause();note.textContent='片段播放结束。再次播放将回到原始起点。'}};panel.replaceChildren(audio,note)}catch(error){panel.replaceChildren(H('p','暂时不能回听：'+error.message,'muted'),button('重试',()=>{panel.replaceChildren(load);load.disabled=false}))}finally{load.disabled=false}},'text-button');panel.append(load);return panel}
function addComparison(f){if(comparison.has(f.id)){comparison.delete(f.id);toast('已从临时对照中移除。')}else{if(comparison.size>=4){toast('一次最多对照4条内容，请先移除一条。');return}comparison.set(f.id,f);toast('已加入临时对照，可切换日期继续选择。')}document.querySelector('#comparison-count').textContent=comparison.size}
function compareView(){const body=H('div');add(body,H('div','临时并排阅读，不自动认定为同一事项、身份、变化或矛盾。刷新后清空选择。','notice'));if(!comparison.size)body.append(empty('在每日记录或检索结果中点击“加入对照”，也可以从知识主题打开相关表述。'));const grid=H('div',null,'comparison-grid');for(const f of [...comparison.values()].sort((a,b)=>a.recordedStart.localeCompare(b.recordedStart))){const card=H('section',null,'card');add(card,tag(f.date),H('h3',f.summary),H('p',f.recordedStart+' — '+f.recordedEnd,'muted'),button('移除此条',()=>{comparison.delete(f.id);document.querySelector('#comparison-count').textContent=comparison.size;compareView()}));for(const e of f.evidence)add(card,evidence(e));grid.append(card)}add(body,grid);modal('跨天表述对照',body)}
function evidence(e,bundle,date){const box=H('div',null,'evidence');add(box,H('small',(e.start||'')+' · '+(e.sourceFile||'')+' · '+(e.startOffsetSeconds??'')+' 秒'),H('p',e.quote||e.text||''),audioControl(e));return box}
// URL fragments belong after the encoded file path.
const plainFileURL=fileURL;
function sourceDoc(bundle,date,id){const path=bundle+'/'+date+'/sources.md';const body=H('div'),frame=H('iframe',null,'doc-frame');frame.title='原文回查';frame.setAttribute('sandbox','allow-same-origin');frame.src=plainFileURL(path)+'#'+encodeURIComponent(id);add(body,frame);modal('原文回查',body)}
function factDetail(f){const body=H('div');add(body,H('p',f.summary),H('p','录音时间：'+f.recordedStart+' — '+f.recordedEnd,'muted'),H('p','声音来源：'+(({unknown:'未确认',live:'现场对话',media:'媒体内容',mixed:'混合音源'})[f.sourceMedium]||f.sourceMedium||'未确认'),'muted'),H('div',f.reviewNotes||'来源与说话人归属按现有证据记录。','notice'));if(f.taskState)add(body,tag(stateLabels[f.taskState]||'历史表述'),H('p','期限原话：'+(f.dueText||'未提及')+'；当前执行情况未经核实。','muted'));for(const e of f.evidence){const box=evidence(e);add(box,button('定位完整原文 ↗',()=>sourceDoc(f.bundle,f.date,e.id)));add(body,box)}modal('内容与原文依据',body)}
function factCard(f){const box=H('article',null,'card content-card');const row=H('div',null,'meta');add(row,H('span',(f.recordedStart||'').slice(11,16)+' — '+(f.recordedEnd||'').slice(11,16)),...f.selectedCategories.map(x=>tag(labels[x]||x,x==='child_learning'?'amber':'')));add(box,row,H('h3',f.summary),add(H('div',null,'card-actions'),button('查看 '+f.evidence.length+' 处原文依据 ↗',()=>factDetail(f)),button('加入 / 移除对照',()=>addComparison(f))));return box}
function stageList(){const list=H('div',null,'stage-list');for(const s of data.pipeline.stages)add(list,add(H('div',null,'stage '+s.status),H('span',s.status==='available'?'✓':s.status==='active'?'◌':s.status==='failed'?'!':'·','stage-dot'),H('strong',s.title),H('small',({available:'已有产物',active:'处理中 / 待agent',empty:'暂无产物',failed:'需处理错误'})[s.status])));return list}
function home() {
 const body = H('div');
 add(body, title('调试概览', '查看录音处理进度，或回到原文核对整理结果。'),
     heading('处理阶段', button('查看处理与连接 →', () => location.hash = 'pipeline')), stageList());
 const grid = H('div', null, 'cards two');
 for (const [label, routes] of [
   ['文件与原文', ['history', 'days']],
   ['声音与事项归属', ['voice', 'me', 'personal', 'tasks']],
   ['成果依据', ['knowledge', 'studio', 'reviews']]
 ]) {
   const card = H('section', null, 'card');
   add(card, H('h2', label));
   for (const key of routes) card.append(add(H('p'), button(pages[key], () => location.hash = key)));
   grid.append(card);
 }
 return add(body, grid);
}

const resultsURL = new URL('../', location.href);
const isEmbedded = new URLSearchParams(location.search).get('embed') === '1' && window.parent !== window;
if (isEmbedded) document.body.classList.add('embedded');
if (new URLSearchParams(location.search).get('desktop') === '1') resultsURL.searchParams.set('desktop', '1');
function pointToResults(link, url = resultsURL) {
 link.href = url.href;
 if (isEmbedded) {
  link.removeAttribute('target');
  link.onclick = event => {
   event.preventDefault();
   const date = url.searchParams.get('date');
   const view = url.hash ? url.hash.slice(1) : '';
   window.parent.postMessage(
    date ? { type: 'fod:open-date', date } : { type: 'fod:open-view', view: view || 'all' },
    location.origin,
   );
  };
 } else {
  link.target = '_blank';
  link.rel = 'noopener';
 }
 return link;
}
pointToResults(document.querySelector('.fod-results-link'));
if (isEmbedded) {
 window.addEventListener('message', event => {
  if (event.origin !== location.origin || event.source !== window.parent) return;
  const msg = event.data;
  if (!msg || typeof msg !== 'object') return;
  if (msg.type === 'fod:pause-audio') {
   if (playingAudio) playingAudio.pause();
   return;
  }
  if (msg.type === 'fod:inspect-nav') {
   if (typeof msg.date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(msg.date)) daySelected = msg.date;
   const nextRoute = typeof msg.route === 'string' && Object.hasOwn(pages, msg.route) ? msg.route : 'home';
   if (location.hash === '#' + nextRoute) {
    void render();
    window.scrollTo(0, 0);
   } else {
    location.hash = nextRoute;
   }
  }
 });
}

async function fileHistory() {
 const result = await api('history');
 const body = add(H('div'), title('文件处理历史', '按录音文件查看处理状态和异常说明。'));
 const states = {completed:'已处理', archived:'已归档', failed:'处理失败', processing:'处理中', waiting:'未处理'};
 for (const file of result.files) {
   const card = add(H('article', null, 'card'), H('p', file.recordedTime, 'muted'),
       H('h2', file.name), tag(states[file.audioState] || '状态未知'));
   if (file.note) card.append(H('p', file.note));
   if (['completed', 'archived'].includes(file.audioState)) {
     const link = H('a', '查看当日成果');
     const url = new URL(resultsURL);
     url.searchParams.set('date', file.date);
     pointToResults(link, url);
     card.append(add(H('p'), link));
   }
   body.append(card);
 }
 if (!result.files.length) body.append(empty('还没有录音文件记录。'));
 return body;
}
function dayTranscript(day){
 const body=H('div'),rows=day.transcript;
 add(body,H('p','本机归档机器转写 · '+rows.length+' 条 · 未人工校订，保留原始时间与文件偏移。','notice'));
 const input=H('input');input.type='search';input.placeholder='筛选录音原文';input.setAttribute('aria-label','筛选录音原文');
 const counter=H('p',null,'muted'),list=H('div'),more=button('继续显示原文',()=>{limit+=100;paint()},'secondary');let limit=100;
 function paint(){const q=input.value.trim(),matches=rows.filter(r=>r.text.includes(q));list.replaceChildren();counter.textContent='显示 '+Math.min(limit,matches.length)+' / '+matches.length+' 条';for(const r of matches.slice(0,limit))list.append(evidence(r));if(!matches.length)list.append(empty('没有符合条件的机器转写。'));more.hidden=matches.length<=limit}
 input.oninput=()=>{limit=100;paint()};add(body,input,counter,list,more);paint();modal(day.date+' 当日录音原文',body);
}
async function days(){if(!data.days.length)return add(H('div'),title(pages.days,'按录音时间回看，保留场景与来源。'),empty());if(!daySelected||!data.days.some(d=>d.date===daySelected))daySelected=data.days[0].date;const day=await api('day?date='+daySelected),body=H('div');add(body,title(pages.days,'时间、主题与原文放在一起，儿童与成人学习分开阅读。'));const toolbar=H('div',null,'toolbar'),select=H('select');select.setAttribute('aria-label','选择记录日期');for(const d of data.days){const o=H('option',d.date+' · '+d.count+' 条成果'+(!d.bundle?'（待整理）':''));o.value=d.date;o.selected=d.date===daySelected;select.append(o)}select.onchange=()=>{daySelected=select.value;render()};add(toolbar,select);if(day.bundle){add(toolbar,button('每日复盘 ↗',()=>doc(day.bundle+'/'+day.date+'/daily-review.md',day.date+' 每日复盘'),'secondary'),button('成果引用原文 ↗',()=>doc(day.bundle+'/'+day.date+'/sources.md',day.date+' 成果引用索引'),'secondary'))}if(day.transcript!==null&&day.transcript!==undefined)add(toolbar,button('当日原文 · '+day.transcript.length+' 条',()=>dayTranscript(day),'secondary'));body.append(toolbar);if(day.transcript!==null&&day.transcript!==undefined)body.append(H('p','当日原文直接读取最新录音归档；下方分类内容为已发布成果，可能尚未包含补录录音。','notice'));add(body,H('section',day.review.overview||(day.bundle?'当天已交付分类记录，尚无单独复盘概括。':'录音已归档，尚未发布每日成果。'),'card'));if(day.scenes.length){const group=H('div',null,'toolbar');for(const scene of day.scenes)add(group,button('▤ '+scene.title,()=>doc(day.bundle+'/'+day.date+'/scenes/'+scene.id+'.md',scene.title),'secondary'));body.append(group)}const filters=H('div',null,'toolbar');for(const [key,label]of [['all','全部内容'],...Object.entries(labels)])add(filters,button(label,()=>{dayCategory=key;render()},'chip '+(dayCategory===key?'active':'')));const search=H('input');search.type='search';search.placeholder='筛选当天内容';search.value=dayQuery;search.setAttribute('aria-label','筛选当天内容');filters.append(search);body.append(filters);const list=H('div',null,'content-list timeline');const paint=()=>{list.replaceChildren();const fs=day.facts.filter(f=>(dayCategory==='all'||f.selectedCategories.includes(dayCategory))&&f.summary.includes(dayQuery));for(const f of fs)list.append(factCard(f));if(!fs.length)list.append(empty('该日期和筛选条件下没有保留内容。'))};search.oninput=()=>{dayQuery=search.value;paint()};paint();body.append(list);return body}
function taskDetail(t){const body=H('div');add(body,H('div','以下为各次录音当时的表述。当前是否完成未经核实，缺少后续录音不代表仍未完成。','notice'));for(const event of t.timeline){add(body,H('h3',event.recordedStart+' · '+(stateLabels[event.state]||'历史表述')),H('p',event.summary),H('p','期限原话：'+(event.dueText||'未提及'),'muted'));for(const e of event.evidence){const box=evidence(e);add(box,button('定位完整原文 ↗',()=>sourceDoc(event.bundle,event.date,e.id)));body.append(box)}}for(const link of t.links)add(body,H('p','关联依据：'+link.reason,'muted'));modal('事项的证据时间线',body)}
async function tasks(){const graph=await api('tasks'),body=H('div');add(body,title(pages.tasks,'保留当时的请求、承诺与变化。把可能关联与确定关联分别记录。'),H('div','这里是历史事项，不是自动生成的今日待办清单。','notice'));const toolbar=H('div',null,'toolbar'),search=H('input');search.type='search';search.placeholder='搜索事项内容';search.value=taskQuery;search.setAttribute('aria-label','搜索事项');add(toolbar,search);for(const [key,label]of [['all','全部'],['linked','有关联'],['conflict','存在冲突'],['commitment','当时承诺'],['reported_completed','原话称完成']])add(toolbar,button(label,()=>{taskFilter=key;taskLimit=40;render()},'chip '+(taskFilter===key?'active':'')));body.append(toolbar);const list=H('div',null,'cards two'),counter=H('p',null,'muted'),more=button('继续显示事项',()=>{taskLimit+=40;paint()},'secondary');function paint(){list.replaceChildren();const rows=graph.tasks.filter(t=>t.timeline.some(x=>x.summary.includes(taskQuery))&&(taskFilter==='all'||(taskFilter==='linked'?t.links.length>0:taskFilter==='conflict'?t.conflicts.length>0:t.recordedLatestState===taskFilter)));counter.textContent=rows.length+' 项符合条件 · 每项均可展开时间线';for(const t of rows.slice(0,taskLimit)){const latest=t.timeline[t.timeline.length-1],card=H('article',null,'card content-card');add(card,add(H('div',null,'tag-row'),tag(t.stateLabel,t.conflicts.length?'red':''),tag('现时未知','gray'),t.links.length?tag('有关联','amber'):null),H('h3',latest.summary),H('p',t.timeline[0].date+(t.timeline.length>1?' → '+latest.date:'')+' · '+t.timeline.length+' 次提及','muted'),button('展开事项时间线 →',()=>taskDetail(t)));list.append(card)}if(!rows.length)list.append(empty('没有符合条件的历史事项。'));more.hidden=rows.length<=taskLimit}search.oninput=()=>{taskQuery=search.value;taskLimit=40;paint()};paint();add(body,counter,list,H('p'),more);return body}
function topicDetail(topic,derived){const body=H('div');add(body,tag(topic.audience==='child'?'儿童学习':'成人学习',topic.audience==='child'?'amber':''));for(const [key,label]of [['concepts','概念与观点'],['methods','方法'],['examples','例子'],['questions','录音中的疑问']])if(topic[key]?.length){add(body,H('h3',label));for(const part of topic[key])add(body,H('p',part.text))}const related=(derived.referencedFacts||[]).filter(f=>topic.factIds.includes(f.id));if(related.length>1)add(body,button('对照相关表述（'+related.length+'条）',()=>{comparison.clear();for(const f of related.slice(0,4))comparison.set(f.id,f);document.querySelector('#comparison-count').textContent=comparison.size;compareView()},'secondary'));if(topic.sprouts?.length)add(body,H('h3','Agent 新增联想'),H('p',topic.sprouts.join('\n'),'notice'));add(body,button('打开完整知识卡与原文 ↗',()=>doc(derived.base+'/knowledge/'+topic.id+'.md',topic.title),'secondary'));modal(topic.title,body)}
function topicGraph(d){const svg=document.createElementNS('http://www.w3.org/2000/svg','svg'),topics=d.topics,counts={adult:0,child:0},pos={};for(const t of topics){const a=t.audience;pos[t.id]=[a==='child'?390:20,65+counts[a]++*95]}const height=90+95*Math.max(1,...Object.values(counts));svg.setAttribute('viewBox','0 0 760 '+height);svg.classList.add('topic-graph');svg.setAttribute('role','img');svg.setAttribute('aria-label','可点击的成人与儿童知识主题图');const S=(name,attrs,text)=>{const n=document.createElementNS(svg.namespaceURI,name);for(const[k,v]of Object.entries(attrs))n.setAttribute(k,v);if(text)n.textContent=text;return n};for(const[a,title,x]of [['adult','成人学习',20],['child','儿童学习',390]])svg.append(S('text',{x,y:32,fill:'#7a896d','font-size':12},title));for(const r of d.topicRelations||[]){if(!pos[r.from]||!pos[r.to])continue;const[x1,y1]=pos[r.from],[x2,y2]=pos[r.to];const line=S('path',{d:`M ${x1+325} ${y1+28} C ${x1+355} ${y1+28}, ${x2+355} ${y2+28}, ${x2+325} ${y2+28}`,fill:'none',stroke:'#acbda3','stroke-width':1.5});line.append(S('title',{},r.reason));svg.append(line)}for(const t of topics){const[x,y]=pos[t.id],g=S('g',{tabindex:0,role:'button','aria-label':'查看主题：'+t.title,style:'cursor:pointer'});g.append(S('rect',{x,y,width:325,height:56,rx:10,fill:t.audience==='child'?'#f7efdf':'#edf2e7',stroke:t.audience==='child'?'#e2d4b6':'#d2dfc7'}),S('text',{x:x+15,y:y+33,fill:'#43573a','font-size':13},t.title.length>21?t.title.slice(0,21)+'…':t.title));g.onclick=()=>topicDetail(t,d);g.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();topicDetail(t,d)}};svg.append(g)}return svg}
async function knowledge(){const d=await api('knowledge'),body=H('div');add(body,title(pages.knowledge,'让录到的方法、观点和问题继续生长。新的联想与录音原话分开保存。'));if(!d.topics.length)return add(body,empty());add(body,topicGraph(d));const filters=H('div',null,'toolbar');for(const[k,label]of [['all','全部主题'],['adult','成人学习'],['child','儿童学习']])add(filters,button(label,()=>{knowledgeFilter=k;render()},'chip '+(knowledgeFilter===k?'active':'')));body.append(filters);const list=H('div',null,'cards');for(const t of d.topics.filter(x=>knowledgeFilter==='all'||x.audience===knowledgeFilter)){const text=[...(t.concepts||[]),...(t.methods||[]),...(t.examples||[])].map(p=>p.text).join(' ');add(list,add(H('article',null,'card knowledge-card '+t.audience),add(H('div',null,'tag-row'),tag(t.audience==='child'?'儿童学习':'成人学习',t.audience==='child'?'amber':'')),H('h3',t.title),H('p',text.slice(0,130)+(text.length>130?'…':''),'muted'),button('阅读卡片与依据 →',()=>topicDetail(t,d))))}add(body,list,H('p'),H('p','连线表示经审阅的主题关系，不代表因果或同一事件。','muted'));return body}
async function studio(){const d=await api('knowledge'),body=H('div');add(body,title(pages.studio,'从已有内容出发，整理成可继续使用的稿件。发送和外部执行另需具体授权。'));const names={writingPlans:'写作提纲',cleanDocuments:'规整对照',marks:'重点标记',intents:'请求草稿'},filters=H('div',null,'toolbar');for(const[k,label]of Object.entries(names))add(filters,button(label+' · '+(d[k]?.length||0),()=>{studioFilter=k;render()},'chip '+(studioFilter===k?'active':'')));body.append(filters);const list=H('div',null,'cards two');for(const item of d[studioFilter]||[]){const card=H('article',null,'card');if(studioFilter==='writingPlans')add(card,tag(({report:'报告提纲',article:'文章素材',speech:'发言提纲'})[item.format]),H('h3',item.title),H('p',item.sections.map(s=>s.title).join(' / '),'muted'),button('阅读带来源提纲 →',()=>doc(d.base+'/writing/'+item.id+'.md',item.title)));else if(studioFilter==='cleanDocuments')add(card,tag('原文保持不变','gray'),H('h3',item.title||'规整对照'),H('p',(item.paragraphs[0]?.cleanText||'').slice(0,100),'muted'),button('查看原文与规整稿 →',()=>doc(d.base+'/clean/'+item.id+'.md',item.title||'规整对照')));else if(studioFilter==='marks')add(card,tag(({mark:'重点表达',quoted:'引用口令',unknown:'性质未明',not_instruction:'不是指令'})[item.classification]||item.classification,'amber'),H('h3',item.reason),button('查看重点与原文 →',()=>doc(d.base+'/highlights.md','重点标记')));else add(card,tag('草稿 · 未执行','amber'),H('h3',item.request),H('p','历史语音请求不构成当前对外执行授权。','muted'),button('查看请求依据 →',()=>{const body=H('div');for(const f of d.referencedFacts||[])if(item.factIds.includes(f.id))body.append(factCard(f));modal('请求草稿与依据',body)}));list.append(card)}if(!list.children.length)list.append(empty('这个栏目还没有已整理的素材。'));body.append(list);return body}
async function reviews(){const rows=await api('reviews'),body=H('div');add(body,title(pages.reviews,'回看一段时间里的重点，也看见资料没有覆盖的日子。'));const cards=H('div',null,'cards two');for(const r of rows){const card=H('article',null,'card');add(card,add(H('div',null,'tag-row'),tag(r.mode==='agent_review'?'精选复盘':'证据索引'),r.needsRefresh?tag('有新资料 · 待更新','amber'):null),H('h3',r.start+' — '+r.end),H('p',r.days.length+' 天有交付 · '+r.factCount+' 条范围素材','muted'));for(const s of r.sections.slice(0,3))add(card,H('p','· '+s.title));if(r.missingDays.length)add(card,H('p','缺少资料：'+r.missingDays.join('、'),'muted'));add(card,button('阅读完整复盘与原文 →',()=>doc(r.path,r.start+' — '+r.end+' 复盘')));cards.append(card)}if(!rows.length)cards.append(empty('还没有跨天复盘。新交付整理后，agent会按最近七天材料生成精选复盘。'));body.append(cards);return body}
async function pipeline(){const connections=await api('connections'),body=H('div');const imports=await api('audio-imports');if(imports.date){const panel=H('section',null,'card');add(panel,H('h2','最近录音导入'),H('p','导入 '+imports.copied+' 份 · 重复 '+imports.duplicates+' 份 · 跳过 '+imports.skipped+' 份'));for(const row of imports.notes||[])add(panel,H('p',row.source+'：'+row.reason,'muted'));body.append(panel)}add(body,title('处理与连接','看见每个阶段的实际状态，以及它产生的内容。',H('p','点击「开始处理录音」，完成本机分析与按天归档。','notice')),stageList());const phaseNames={idle:'当前没有待续做的管线任务',processing_audio:'正在本机处理音频',audio_failed:'音频处理或归档遇到错误',archiving_audio:'正在校验每日录音归档'};add(body,H('div',phaseNames[data.pipeline.state]||data.pipeline.state,'notice'));const grid=H('div',null,'grid-two'),input=H('section',null,'card');add(input,H('h2','待处理录音'),H('p','文件稳定至少60秒后开始处理；保留原始时间轴。','muted'));for(const file of data.pipeline.inbox)add(input,add(H('div',null,'info-row'),H('span',file.name),H('span',(file.bytes/1024/1024).toFixed(1)+' MB','muted')));if(!data.pipeline.inbox.length)add(input,empty('待处理文件夹里还没有新录音。'));if(data.pipeline.manual?.state==='failed')add(input,H('p','最近检查失败：'+data.pipeline.manual.error,'notice'));const connect=H('section',null,'card');add(connect,H('h2','连接能力'),H('p','已提供接口与受控操作流程；启用新连接需要相应配置和授权。','muted'));for(const[a,b]of [['跨助手查询','只读 MCP 接口'],['Basic Memory','具体范围授权后同步'],['日历联动','具体事件授权后执行'],['说话人归属','按片段确认，不扩散身份']])add(connect,add(H('div',null,'info-row'),H('span',a),tag(b,'gray')));add(connect,H('p','内容归属确认：'+connections.identityScopes+' 条；声音校准：'+(connections.voiceCalibration?.self||0)+' 段本人。','muted'));for(const action of connections.actions){const card=add(H('div',null,'info-row'),H('span',action.title),tag(({draft:'草稿',completed:'已执行',revoked:'已撤销',failed:'执行失败',needs_readback:'待读回'})[action.state]||action.state,action.state==='failed'?'red':'gray'));connect.append(card)}add(grid,input,connect);add(body,H('p'),grid,heading('各阶段的内容入口'));const map=H('div',null,'cards');for(const[p,title,desc]of [['days','每日阅读','日期首页、场景纪要和原文'],['tasks','事项线索','当时性质、前后表述和证据'],['knowledge','知识与可视化','儿童、成人知识卡及主题图'],['studio','内容复用','规整对照、重点、请求和写作'],['reviews','跨天复盘','精选回顾和资料缺口']])add(map,add(H('article',null,'card'),H('h3',title),H('p',desc,'muted'),button('打开 →',()=>location.hash=p)));body.append(map);return body}
async function render(){
 if (location.hash === '#ask') {
  const lookupURL = new URL(resultsURL);
  lookupURL.hash = 'lookup';
  const link = pointToResults(H('a', '在 Farm One Day 打开搜索与问答 ↗', 'text-button'), lookupURL);
  main.replaceChildren(add(H('div', null, 'card'), H('h1', '搜索与问答'), link));
  return;
 }
 const ticket=++revision;route=Object.hasOwn(pages,location.hash.slice(1))?location.hash.slice(1):'home';document.querySelector('#breadcrumb').textContent='调试后台 / '+pages[route];for(const n of document.querySelectorAll('[data-page]')){const active=n.dataset.page===route;n.classList.toggle('active',active);n.setAttribute('aria-current',active?'page':'false')}document.querySelector('.sidebar').classList.remove('open');main.setAttribute('aria-busy','true');try{if(!data && route!=='history')data=await api('workbench');const views={history:fileHistory,personal,me,voice,home,days,tasks,knowledge,studio,reviews,pipeline};const view=await views[route]();if(ticket===revision)main.replaceChildren(view)}catch(error){if(ticket===revision)main.replaceChildren(add(H('div',null,'card'),H('h2','暂时无法读取资料'),H('p',error.message),button('重新读取',refresh,'secondary')))}finally{if(ticket===revision)main.setAttribute('aria-busy','false')}}
async function refresh(){try{data=await api('workbench');await render()}catch(error){toast(error.message)}}
for(const n of document.querySelectorAll('[data-page]'))n.onclick=()=>{location.hash=n.dataset.page};window.addEventListener('hashchange',()=>{render();window.scrollTo(0,0)});
document.querySelector('#refresh').onclick=refresh;document.querySelector('#menu').onclick=()=>document.querySelector('.sidebar').classList.toggle('open');document.querySelector('#close-detail').onclick=()=>document.querySelector('#detail').close();document.querySelector('#detail').addEventListener('close',()=>{if(playingAudio)playingAudio.pause()});document.querySelector('#open-comparison').onclick=compareView;document.querySelector('#close-search').onclick=()=>document.querySelector('#search-dialog').close();document.querySelector('#open-search').onclick=()=>{document.querySelector('#search-dialog').showModal();document.querySelector('#search-input').focus()};document.addEventListener('keydown',e=>{if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'){e.preventDefault();document.querySelector('#open-search').click()}});
document.querySelector('#search-form').onsubmit=async e=>{e.preventDefault();const q=document.querySelector('#search-input').value.trim(),out=document.querySelector('#search-results');if(!q)return;out.replaceChildren(empty('正在检索原文…'));try{const result=await api('search?q='+encodeURIComponent(q));out.replaceChildren(H('p',result.totalFacts+' 条整理内容 · '+result.raw.totalMatches+' 处原文匹配','muted'));for(const f of result.facts.slice(0,15))out.append(factCard(f));if(result.raw.matches.length){out.append(H('h3','原文匹配'));for(const x of result.raw.matches.slice(0,20))out.append(evidence(x))}if(!result.totalFacts&&!result.raw.totalMatches)out.append(empty('本次关键词未找到匹配内容，可以换词再试。'))}catch(error){out.replaceChildren(empty(error.message))}};
setInterval(() => {
 if (data && (data.pipeline.manual?.state === 'running' || data.pipeline.state === 'processing_audio')) {
  void refresh();
 }
}, 10000);
async function voice(){const d=await api('voice'),body=H('div');add(body,title(pages.voice,'集中回听少量片段，确认哪些是你的声音。只确认这一段，不绑定其他人的姓名。'),H('div','请先回听。选择“是我”确认片段归属；多人重叠、外放或听不清时选“不确定”。当前尚未完成跨录音身份识别，确认不会扩散到其他声音。','notice'));const stats=H('div',null,'stats');for(const[k,label]of [['self','是我'],['other','不是我'],['unclear','不确定']])add(stats,add(H('div',null,'stat'),H('div',label,'stat-label'),H('strong',d.counts[k]||0)));body.append(stats);const cards=H('div',null,'cards two');for(const sample of d.samples){const current=d.labels[sample.id]?.decision,card=H('article',null,'card');add(card,add(H('div',null,'tag-row'),tag(sample.recordedStart.slice(0,10)),current?tag(({self:'已确认本人',other:'不是本人',unclear:'不确定'})[current],current==='self'?'':'gray'):sample.priorUserConfirmed?tag('相关内容曾确认','amber'):tag('待回听','gray')),H('h3',sample.text),H('p',sample.recordedStart+' · '+(sample.end-sample.start).toFixed(1)+' 秒','muted'),audioControl({id:sample.evidenceId}));const actions=H('div',null,'toolbar');for(const[k,label]of [['self','是我'],['other','不是我'],['unclear','不确定'],...(current?[['revoke','撤销校准']]:[])])add(actions,button((current===k?'✓ ':'')+label,async()=>{try{await api('voice/label',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({batchSHA256:d.sha256,sampleId:sample.id,decision:k})});toast('已保存此片段的确认，不扩散到其他声音。');await render()}catch(error){toast(error.message)}},'chip '+(current===k?'active':'')));add(card,actions);cards.append(card)}if(!d.samples.length)cards.append(empty('尚未准备校准片段，请先从已有资料生成带来源的样本。'));body.append(cards);return body}
async function me(){const d=await api('me'),body=H('div');add(body,title(pages.me,'你确认的本人声音，与模型找到的疑似片段分别呈现。声纹归属不替代内容真实性判断。'));const stats=H('div',null,'stats');for(const[label,count]of [['已确认本人',d.confirmedClips],['疑似本人 · 未确认',d.candidates.length],['已排除本人',d.otherClips]])add(stats,add(H('div',null,'stat'),H('div',label,'stat-label'),H('strong',count)));body.append(stats);if(d.matchingNeedsRefresh)add(body,H('div','声音确认或模型已变化，旧匹配结果已隐藏，需重新计算。','notice'));add(body,heading('我说过的 · 已确认片段',button('继续声音校准 →',()=>location.hash='voice')));const list=H('div',null,'cards two');for(const r of d.records)add(list,add(H('article',null,'card'),tag('本人 · 用户确认'),H('h3',r.text),H('p',r.start+' · '+r.sourceFile,'muted'),audioControl(r)));if(!d.records.length)list.append(empty('先在“我的声音”确认少量片段，避免把他人的话写成你的经历。'));body.append(list);if(d.calibration){const c=d.calibration;add(body,H('p','开发校准：按录音文件留出 '+c.evaluated+' 段，本人检出 '+c.selfRecovered+'/'+c.selfEvaluated+'，误归本人 '+c.falsePositiveSelf+'。这是小样本校准，不是全库或独立准确率。','notice'))}if(d.candidates.length){add(body,heading('疑似我的声音 · 试点匹配'));const grid=H('div',null,'cards two');for(const r of d.candidates)add(grid,add(H('article',null,'card'),tag('模型候选 · 未确认','amber'),H('h3',r.text),H('p',r.recordedStart+' · 相似度 '+r.score.toFixed(3)+'（非概率）','muted'),audioControl({id:r.evidenceId})));body.append(grid)}return body}
render().then(()=>window.scrollTo(0,0));
setInterval(()=>{api('health').catch(()=>{});},30000);
