const {chromium}=require('playwright');
const url='http://127.0.0.1:'+process.argv[2]+'/test-fod/';
const results=[], errors=[], day='2026-11-27';
let step='启动';
function check(name,ok,observed){
 results.push({name,passed:Boolean(ok),observed});
 if(!ok)throw Error(name);
}
async function visit(context){
 const page=await context.newPage();
 page.setDefaultTimeout(5500);
 page.on('pageerror',e=>errors.push(e.name));
 await page.route('**/*',r=>r.request().url().startsWith(url)?r.continue():r.abort());
 await page.goto(url);
 return page;
}
async function search(page,query='模拟制动'){
 await page.click('#fod-tab-search');
 await page.fill('#fod-query',query);
 const pending=page.waitForResponse(url+'api/fod/work-search');
 await page.click('#fod-search button[type=submit]');
 const data=await (await pending).json();
 await page.waitForFunction(()=>document.querySelectorAll('#fod-matches .fod-info-row').length===3);
 return data;
}
async function checkMonthlyLog(page){
 const editor=page.locator('#fod-month-editor');
 const save=page.locator('#fod-month-save');
 const refresh=async()=>{
  const pending=page.waitForResponse(r=>r.url().includes('/api/fod/month?'));
  await page.evaluate(()=>window.dispatchEvent(new Event('focus')));
  await (await pending).finished();
 };
 await page.evaluate(()=>window.fod.scrollToView('worklog',false));
 await page.waitForFunction(()=>!document.querySelector('#fod-month-editor').disabled);
 check('月度日志只有日常保存入口',!(await page.locator('#fod-month-reload, #fod-month-discard').count()));
 await page.request.post(url+'fixture-worklog-edit');
 await refresh();
 await page.waitForFunction(()=>document.querySelector('#fod-month-editor').value.includes('外部同步样例'));
 const clean=await editor.inputValue();
 await editor.fill(clean+'\n本地草稿样例\n');
 await refresh();
 check('磁盘版本未变时保留草稿',await editor.inputValue()===clean+'\n本地草稿样例\n'&&await save.isEnabled());
 await page.request.post(url+'fixture-worklog-edit');
 await refresh();
 await page.waitForFunction(()=>document.querySelector('#fod-month-status').textContent.includes('未保存的修改已被替换'));
 const latest=await editor.inputValue();
 check('外部更新自动替换未保存的编辑',latest.split('外部同步样例').length===3&&!latest.includes('本地草稿样例')&&await save.isDisabled());
 await editor.fill(latest+'\n已确认的本地修改\n');
 const saved=page.waitForResponse(url+'api/fod/save-month');
 await save.click();
 const receipt=await (await saved).json();
 check('自动同步后仍可正常保存',receipt.text?.includes('已确认的本地修改'));
 await editor.fill(receipt.text+'\n即将过期的本地修改\n');
 await page.request.post(url+'fixture-worklog-edit');
 const staleSave=page.waitForResponse(url+'api/fod/save-month');
 await save.click();
 const rejected=await staleSave;
 await page.waitForFunction(()=>document.querySelector('#fod-month-status').textContent.includes('未保存的修改已被替换'));
 const finalText=await editor.inputValue();
 check('保存遇到外部更新时拒绝旧版本并自动同步',!rejected.ok()&&finalText.split('外部同步样例').length===4&&!finalText.includes('即将过期的本地修改'));
 await page.evaluate(()=>window.fod.scrollToView('all',false));
}
async function test(browser){
 const context=await browser.newContext({viewport:{width:1280,height:850}});
 await context.addInitScript(()=>{
  const original=URL.createObjectURL.bind(URL);
  URL.createObjectURL=blob=>{
   if(blob.type==='audio/wav')window.fixtureSamples=blob.arrayBuffer().then(buf=>{
    const view=new DataView(buf);
    return buf.byteLength===16044&&Array.from({length:8000},(_,i)=>view.getInt16(44+i*2,true)).every(v=>v===222);
   });
   return original(blob);
  };
 });
 const a=await visit(context);
 step='月度日志自动读取和草稿保护';
 await checkMonthlyLog(a);
 step='首页迟到提醒';
 const reminder=a.locator('#fod-late button');
 await reminder.waitFor();
 check(step,(await reminder.textContent()).includes('新增 3 条'));
 await a.reload();
 await reminder.waitFor();
 check('重复打开仅有一条提醒',await reminder.count()===1);
 await reminder.click();
 await a.waitForFunction(()=>document.querySelector('#daily-log-result').innerText.includes('日结'));
 check('点击后核对同一天',await a.inputValue('#daily-target-date')===day&&(await a.innerText('#daily-log-result')).includes('新增 3 条'));
 await a.click('#fod-pm-close');
 await a.evaluate(()=>window.fod.settings('overview'));
 await a.click('#fod-tab-overview');
 await a.waitForFunction(()=>document.querySelector('#fod-imports').innerText.includes('新增 1'));
 check('模型程序失联时不开放重试',!await a.locator('#fod-tasks button').count()&&(await a.innerText('#fod-engine')).includes('不可用'));
 check('近期简报记录保留日期与触发方式',
   (await a.locator('#fod-publish-history').textContent()).includes(day+' · 失败')
   &&(await a.locator('#fod-publish-history').textContent()).includes('定时'));
 await a.click('#backup-details summary');
 await a.waitForFunction(()=>document.querySelectorAll('#backup-status .fod-info-row').length===9);
 check('未登记设备时九类均不放行',(await a.innerText('#backup-status')).split('均未核实').length===10);
 await a.click('#fod-tab-scope');
 await a.fill('#scope-date',day);
 let count=0;
 for(const module of ['soundlog','farmersmemory','farmland']){
  step='确认 '+module;
  await a.selectOption('#scope-module',module);
  await a.click('#scope-load');
  if(module==='farmland')await a.locator('#scope-preview button').first().click();
  const row=a.locator('#scope-preview .fod-info-row');
  await row.first().waitFor();
  check(module+' 仅出现可确认的片段',await row.count()===1&&!/private924|unclassified731|未分类/.test(await row.textContent()));
  check(module+' 无默认授权',!await row.locator('input').isChecked()&&await row.locator('button').isDisabled());
  await row.locator('input').check();
  await row.locator('button').click();
  await a.waitForFunction(n=>document.querySelectorAll('#scope-list .fod-info-row').length===n,++count);
  check(step,await a.locator('#scope-list .fod-info-row').count()===count);
 }
 step='确认后检索';
 for(const [label,query] of [['私人','private924'],['未分类','unclassified731']]){
  const reply=await search(a,query);
  const hits=reply.groups.map(g=>g.hits.length);
  check('图形授权后排除'+label+'词',hits.join(',')==='0,0,0'&&!await a.locator('#fod-matches details').count()
    &&!JSON.stringify(reply).includes(query)&&!(await a.innerText('#fod-matches')).includes(query),hits);
 }
 const data=await search(a);
 const counts=data.groups.map(g=>g.hits.length);
 check('三路结果与页面一致',counts.join(',')==='1,1,1'&&await a.locator('#fod-matches details').count()===3,counts);
 const first=a.locator('#fod-matches details').first();
 await first.locator('summary').click();
 const clip=await Promise.all([a.waitForResponse(url+'api/fod/scope/clip'),first.locator('button').click()]);
 await a.locator('#fod-matches audio').waitFor();
 const token={key:data.groups[0].hits[0].key,revision:data.revision};
 const observed={http:clip[0].status(),header:clip[0].headers()['content-length'],browserBody:(await clip[0].body()).length};
 await a.waitForFunction(()=>document.querySelector('#fod-matches audio')?.readyState>=1);
 observed.duration=await a.locator('#fod-matches audio').evaluate(el=>el.duration);
 const bytes=await (await a.request.post(url+'api/fod/scope/clip',{data:token})).body();
 observed.apiLength=bytes.length;
 check('实际播放器接收的音频逐采样核对',await a.evaluate(()=>window.fixtureSamples));
 check('实际播放器仅有一秒',observed.http===200&&observed.header==='16044'&&observed.duration===1,observed);
 check('同一片段接口逐采样核对',bytes.length===16044&&Array.from({length:8000},(_,i)=>bytes.readInt16LE(44+2*i)).every(v=>v===222));
 const altered=await a.request.post(url+'api/fod/scope/clip',{data:{...token,end:3}});
 check('篡改片段范围被拒绝',altered.status()===409);
 const range=await a.request.post(url+'api/fod/scope/clip',{data:token,headers:{Range:'bytes=0-'}});
 check('拒绝自选字节范围',range.status()===409);
 const bounds=await a.locator('#fod-matches audio').evaluate(el=>{
  el.pause();el.currentTime=-1;
  const left=el.currentTime;el.currentTime=5;
  return [left,el.currentTime];
 });
 check('向片段两端外拖动仍限于片内',bounds[0]===0&&bounds[1]===1,bounds);
 step='第二窗口撤回';
 const b=await visit(context);
 await b.click('#open-settings');
 await b.click('#fod-tab-scope');
 await b.locator('#scope-list .fod-info-row').first().getByText('撤回',{exact:true}).click();
 await a.waitForFunction(()=>!document.querySelector('#fod-matches details'));
 check('另一窗口展开结果及播放器已清除',!await a.locator('#fod-matches audio').count()&&!await a.inputValue('#fod-query'));
 check('旧播放请求失效',(await a.request.post(url+'api/fod/scope/clip',{data:token})).status()===409);
 step='来源改写';
 await search(a);
 await a.request.post(url+'fixture-edit');
 await a.waitForFunction(()=>!document.querySelector('#fod-matches details'));
 const after=await search(a);
 check('改写的日结未被重新授权',after.groups[1].state==='partial'&&!after.groups[1].hits.length);
 step='撤回进行中的搜索';
 let allow,received;
 const pending=new Promise(resolve=>received=resolve);
 const gate=new Promise(resolve=>allow=resolve);
 await a.route('**/api/fod/work-search',async route=>{
  const response=await route.fetch();received();await gate;await route.fulfill({response});
 });
 await a.fill('#fod-query','模拟制动');
 await a.click('#fod-search button[type=submit]');
 await pending;
 b.once('dialog',d=>d.accept());
 await b.click('#scope-clear');
 await b.waitForFunction(()=>document.querySelector('#scope-list').innerText.includes('尚未确认'));
 await a.waitForFunction(()=>!document.querySelector('#fod-query').value);
 const arrival=a.waitForResponse(url+'api/fod/work-search');
 allow();await arrival;await a.waitForTimeout(160);
 check('旧请求不回填撤回的内容',!await a.locator('#fod-matches details').count());
 await a.unroute('**/api/fod/work-search');
 check('撤回后重新检索为空',(await search(a)).groups.every(g=>!g.hits.length));
 step='模拟唤醒与两窗口竞争重试';
 await a.click('#fod-tab-overview');
 await a.waitForFunction(()=>document.querySelector('#fod-imports').innerText.includes('新增 1'));
 await a.request.post(url+'fixture-wake');
 await a.evaluate(()=>window.dispatchEvent(new Event('pageshow')));
 await a.waitForFunction(()=>document.querySelector('#fod-imports').innerText.includes('新增 4'));
 check('模拟唤醒后刷新导入回执',await a.locator('#fod-tasks button:has-text("重试失败的简报发布")').count()===1);
 await b.click('#fod-tab-overview');
 await b.locator('#fod-tasks button:has-text("重试失败的简报发布")').waitFor();
 const retry=async page=>{
  page.once('dialog',dialog=>dialog.accept());
  const response=page.waitForResponse(r=>r.url()===url+'api/daily-publishing'&&r.request().method()==='POST');
  await page.click('#fod-tasks button:has-text("重试失败的简报发布")');
  return (await response).status();
 };
 const codes=(await Promise.all([retry(a),retry(b)])).sort();
 check('双窗口只接受一次重试',codes.join(',')==='202,409',codes);
 step='昨日漏跑补发';
 const catchup=a.getByRole('button',{name:'补发昨日简报'});
 await catchup.waitFor();
 a.once('dialog',dialog=>dialog.accept());
 const catchupResponse=a.waitForResponse(url+'api/daily-publishing/queue');
 await catchup.click();
 const response=await catchupResponse;
 const result=await response.json();
 check('昨日漏跑可以单独补发',response.status()===202&&result.added.length===1&&result.added[0].trigger==='manual');
 const stale=await b.request.post(url+'api/daily-publishing/queue',{data:{action:'catchup',dates:[result.added[0].date]}});
 check('第二窗口重复补发被拦截',stale.status()===400);
 step='储存任务和恢复验证';
 await a.click('#fod-storage-tools summary');
 await a.locator('#fod-backup-device option').filter({hasText:'验收盘'}).waitFor({state:'attached'});
 await a.selectOption('#fod-backup-device','0');
 for(const [action,label] of [['full','全量备份'],['incremental','增量备份'],['verify','恢复验证']]){
  if(action!=='verify')a.once('dialog',dialog=>dialog.accept());
  await a.locator('[data-storage-action="'+action+'"]').click();
  await a.getByText(label+' · 完成',{exact:true}).waitFor();
  check(label+'通过正式页面入口并生成回执',true);
 }
 check('恢复后可查看 SQLite 和原音回执',(await a.innerText('#fod-backup-history')).includes('个数据库'));
 await a.click('#close-settings');
 step='改写后没有新增条目';
 const reminders=a.waitForResponse(url+'api/fod/reminders');
 await a.reload();
 const current=await (await reminders).json();
 check('已删除的迟到条目不再提示',!current.changes[day]?.added&&await a.locator('#fod-late button').count()===0);
 check('页面脚本无异常',errors.length===0,errors);
}
(async()=>{
 const browser=await chromium.launch({executablePath:process.argv[3],headless:true});
 try{await test(browser)}finally{await browser.close()}
})().catch(e=>{console.error(e);results.push({name:step,passed:false});process.exitCode=1})
 .finally(()=>console.log(JSON.stringify(results)));
