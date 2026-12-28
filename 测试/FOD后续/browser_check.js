// Only runs against browser_check.py's loopback server and generated sources.
const {chromium}=require('playwright');
const mode=process.argv[4], url='http://127.0.0.1:'+process.argv[2]+'/test-fod/';
const day='2026-11-27', word='模拟制动', excluded=['private924','unclassified731'];
const all=['soundlog','farmersmemory','farmland'];
const checks=[];
const clean=text=>excluded.every(token=>!text.includes(token));
let width=1280, step='启动浏览器';
function check(name, ok, observed){
  checks.push({width,name,passed:Boolean(ok),observed});
  if(!ok)throw new Error(name);
}
async function checkMonitorScrolling(page){
  const actions=page.locator('#daily-publish-actions');
  const dates=page.locator('#daily-multi-dates');
  const log=page.locator('#fod-pm-log');
  await page.locator('#daily-batch-details summary').click();
  await dates.evaluate(node=>{
    for(let i=0;i<24;i++)node.append(Object.assign(document.createElement('span'),{textContent:'模拟批量日期 '+i}));
  });
  await log.evaluate(node=>{
    for(let i=0;i<24;i++)node.append(Object.assign(document.createElement('div'),{textContent:'模拟发布日志 '+i}));
    node.scrollTop=0;
  });
  const mainTop=()=>page.evaluate(()=>window.scrollY);
  const top=target=>target.evaluate(node=>node.scrollTop);
  const settle=()=>page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  const wheel=async(target,delta)=>{
    await target.hover();
    await page.mouse.wheel(0,delta);
    await settle();
  };
  const initialMain=await mainTop();
  await wheel(page.locator('.fod-pm-title'),180);
  check('悬浮监控标题处滚动不传给主页面',await mainTop()===initialMain);
  await wheel(log,140);
  check('滚轮在日志内只移动日志',await top(log)>0&&await mainTop()===initialMain);
  await log.evaluate(node=>node.scrollTop=node.scrollHeight);
  await wheel(log,250);
  check('日志滚到底后主页面保持原位置',await mainTop()===initialMain);
  await dates.scrollIntoViewIfNeeded();
  const initialActions=await top(actions);
  const initialDates=await top(dates);
  await wheel(dates,100);
  check('批量日期滚动独立于操作区和主页面',await top(dates)>initialDates&&await top(actions)===initialActions&&await mainTop()===initialMain);
  await dates.evaluate(node=>node.scrollTop=node.scrollHeight);
  await wheel(dates,250);
  check('批量日期滑到底也不带动外层',await top(actions)===initialActions&&await mainTop()===initialMain);
  const endOfDates=await top(dates);
  await dates.press('PageDown');
  await settle();
  check('键盘在批量日期底部翻页也不会带动外层',await top(dates)===endOfDates&&await top(actions)===initialActions&&await mainTop()===initialMain);
  await dates.press('PageUp');
  await settle();
  check('键盘在有焦点的批量日期内正常翻页',await top(dates)<endOfDates&&await top(actions)===initialActions&&await mainTop()===initialMain);
  await page.mouse.move(450,310);
  await page.mouse.wheel(0,180);
  await settle();
  check('鼠标移回主页面可继续滚动',await mainTop()>initialMain);
  await page.locator('#daily-batch-details').evaluate(node=>node.open=false);
}
async function test(browser){
  const page=await browser.newPage({viewport:{width,height:800}});
  page.setDefaultTimeout(6000);
  const errors=[], logs=[], requests=[];
  page.on('pageerror',err=>errors.push(err.message));
  page.on('console',msg=>logs.push(msg.text()));
  page.on('request',req=>requests.push(req.url()));
  await page.route('**/*',route=>route.request().url().startsWith(url)?route.continue():route.abort());
  await page.goto(url);
  step='打开设置并等待发布接口';
  const daily=page.waitForResponse(url+'api/daily-publishing');
  if(width>500)await page.click('#open-settings');
  else await page.evaluate(()=>window.fod.settings('daily'));
  const status=await daily, payload=await status.json();
  await page.click('#close-settings');
  await page.click('#fod-publish-pill');
  const select=page.locator('#daily-target-date');
  if(mode==='broken'){
    check('无效模拟输出已降级',status.status()===200&&payload.schedulerIssue==='invalid'&&payload.enabled===null);
    await select.selectOption(day);
    check('原错误情形现在可选日',await select.inputValue()===day,await select.inputValue());
    await page.close();
    return;
  }
  check('发布状态返回样例日期',status.status()===200&&payload.availableDates.includes(day),{http:status.status()});
  step='选择日期';
  await select.selectOption(day);
  check('选中正确日期',await select.inputValue()===day,await select.inputValue());
  const search=page.locator('#fod-matches');
  const options=all.map(id=>page.locator('#fod-search input[value="'+id+'"]'));
  const submit=async(q,selected,counts,label,states)=>{
    step=label;
    await page.fill('#fod-query',q);
    const pending=page.waitForResponse(url+'api/fod/work-search');
    await page.click('#fod-search button[type=submit]');
    const response=await pending;
    const req=response.request();
    const data=await response.json();
    await page.waitForFunction(n=>document.querySelectorAll('#fod-matches .fod-info-row').length===n,selected.length);
    const actual=data.groups.map(g=>g.hits.length);
    const rendered=await search.locator('.fod-info-row').evaluateAll(rows=>rows.map(row=>row.querySelectorAll('details').length));
    const present=data.groups.map(g=>g.module);
    const equal=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
    check(label+' · 仅选定来源和预期数量',response.status()===200&&req.method()==='POST'&&req.postDataJSON().query===q
      &&equal(req.postDataJSON().modules,selected)&&equal(present,selected)&&equal(actual,counts)&&equal(rendered,counts)
      &&(!states||equal(states,data.groups.map(g=>g.state))),{modules:present,api:actual,dom:rendered});
    check(label+' · 返回值和展开前后全部文字无排除标记',clean(JSON.stringify(data))&&clean(await search.textContent()));
    return data;
  };
  if(mode==='normal'){
    step='检查按日核对';
    await page.waitForFunction(d=>{
      const text=document.querySelector('#daily-log-result').innerText;
      return text.includes(d)&&text.includes('发布时会自动取材');
    },day);
    const text=await page.innerText('#daily-log-result');
    check('按日核对显示三个时点及当天资料',[day,'发布时会自动取材','录音'].every(x=>text.includes(x)));
    if(width===1280){
      step='核对监控、嵌入列表和主页面的滚动边界';
      await checkMonitorScrolling(page);
    }
    await page.click('#fod-pm-close');
    await page.evaluate(()=>window.fod.settings('overview'));
    step='检查储存和任务';
    await page.click('#fod-tab-overview');
    await page.click('#fod-scan');
    await page.waitForFunction(()=>document.querySelector('#fod-storage').innerText.includes('MiB'));
    check('三个模块均完成容量统计',(await page.innerText('#fod-storage')).split('MiB').length===4);
    await page.waitForFunction(()=>document.querySelector('#fod-tasks').innerText.includes('WorkBuddy App'));
    await page.locator('#fod-publish-history').locator('..').locator('summary').click();
    const oldReceipt=await page.innerText('#fod-publish-history');
    check('旧 WorkBuddy 日期回执与开始时间可回查',
      oldReceipt.includes('2026-11-26 · 成功')&&oldReceipt.includes('WorkBuddy App')
      &&oldReceipt.includes('开始 2026-11-27 10:00:00'));
    const taskText=await page.innerText('#fod-tasks');
    check('昨日状态及六类任务含佳明和桌面发布回执',await page.locator('#fod-tasks .fod-info-row').count()===7 && taskText.includes('昨日简报') &&
      ['佳明 · 每日同步','WorkBuddy App · 简报发布','请查看 WorkBuddy 任务记录','定时触发'].every(x=>taskText.includes(x)));
  }
  if(mode!=='normal'){await page.click('#fod-pm-close');await page.evaluate(()=>window.fod.settings('search'));}
  await page.click('#fod-tab-search');
  if(mode==='normal'){
    const data=await submit(word,all,[1,1,1],'共同词',['ready','ready','ready']);
    step='三模块带出处的综合回答';
    await page.click('#fod-answer-tools summary');
    await page.fill('#fod-question','模拟制动有哪些记录？');
    const answerEvent=page.waitForResponse(url+'api/fod/work-answer');
    await page.click('#fod-answer-run');
    const answerResponse=await answerEvent;
    const answer=await answerResponse.json();
    check('综合回答接口返回三类证据',answerResponse.ok()&&answer.sources.length===3,{http:answerResponse.status(),error:answer.error});
    await page.waitForFunction(()=>document.querySelector('#fod-answer-result').innerText.includes('模型调用 0 次'));
    check(step,answerResponse.ok()&&answer.sources.length===3&&answer.sources.find(source=>source.module==='farmland').ref.page===7
      &&clean(JSON.stringify(answer))&&(await page.innerText('#fod-answer-result')).includes('第 7 页'));
    await page.selectOption('#fod-answer-model','test-local');
    const modelEvent=page.waitForResponse(url+'api/fod/work-answer');
    await page.click('#fod-answer-run');
    const modelAnswer=await (await modelEvent).json();
    await page.waitForFunction(()=>document.querySelector('#fod-answer-result').innerText.includes('输出 22 Token'));
    check('分歧保留双方出处与模型用量',modelAnswer.mode==='model'
      &&modelAnswer.sections[0].sourceIds.length===2&&modelAnswer.metrics.inputTokens===81
      &&(await page.innerText('#fod-answer-result')).includes('分歧'));
    await page.click('#fod-matches + details summary');
    await submit(word,all,[1,1,1],'返回联合检索',['ready','ready','ready']);
    const hits=data.groups.map(g=>g.hits[0]);
    check('三处命中内容和出处准确',hits[0].text===word+' 原话'&&hits[0].ref.start===0&&hits[0].ref.end===1
      &&hits[1].text==='- 做了什么：'+word+' 讨论'&&hits[1].ref.entry==='demo:a'&&hits[2].text===word+' 资料'
      &&hits[2].ref.page===7&&hits[2].ref.source==='S1');
    for(const item of await search.locator('details').all())await item.locator('summary').click();
    const contents=await search.innerText();
    check('展开三个出处无额外私人或未分类上下文',clean(contents)&&contents.includes('第 7 页')
      &&hits.every(h=>contents.includes(h.text)&&contents.includes(h.ref.version)));
    check('窄屏长标识无水平溢出',await page.locator('#fod-setting-search').evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await submit(excluded[0],all,[0,0,0],'私人专用词');
    await submit(excluded[1],all,[0,0,0],'未分类专用词');
    for(let i=0;i<3;i++){
      for(let j=0;j<3;j++)await options[j].setChecked(i===j);
      check('换范围清空旧结果 '+all[i],(await search.textContent())==='');
      await submit(word,[all[i]],[1],'单选 '+all[i]);
    }
    await options[2].uncheck();
    const count=requests.length;
    await page.click('#fod-search button[type=submit]');
    check('空范围不会退回全库',(await search.innerText()).includes('至少一种')
      &&!requests.slice(count).some(s=>s.endsWith('/work-search')));
    const rejected=await page.evaluate(async()=>{
      const r=await fetch('api/fod/work-search',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({query:'private924',modules:['all'],path:'../private924'})});
      return [r.status,await r.text()];
    });
    check('越权请求拒绝且错误不回显',rejected[0]===400&&clean(rejected[1]));
  }else if(mode==='offline'){
    await submit(word,all,[1,0,1],'日结离线',['ready','offline','ready']);
  }else if(mode==='changed'){
    await submit(word,all,[1,0,0],'内容被替换和标签撤销',['ready','partial','partial']);
  }else{
    await submit(word,all,[0,0,0],'未授权或已撤回',['unapproved','unapproved','unapproved']);
  }
  await page.click('#close-settings');
  await page.waitForFunction(()=>!document.querySelector('#fod-query').value);
  check('关闭后清空输入和结果',(await search.textContent())==='');
  check('请求网址和控制台无测试词',clean(JSON.stringify([logs,requests]))&&!decodeURIComponent(requests.join(' ')).includes(word));
  check('无页面脚本异常',!errors.length,errors.length);
  await page.close();
}
(async()=>{
  const browser=await chromium.launch({executablePath:process.argv[3],headless:true});
  try{
    for(width of mode==='normal'?[1280,390]:[1280])await test(browser);
  }finally{await browser.close()}
})().catch(error=>{
  checks.push({width,name:step,passed:false,observed:error.message.split("\n").slice(0,8).join(" ")});
  process.exitCode=1;
}).finally(()=>console.log(JSON.stringify(checks)));
