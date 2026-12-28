const {chromium}=require('playwright');
const url='http://127.0.0.1:'+process.argv[2]+'/test-fod/', target='2026-11-27';
const rows=[];
async function probe(browser,mode){
 const row={case:mode,passed:[],failed:[]};
 rows.push(row);
 const check=(label,ok)=>row[ok?'passed':'failed'].push(label);
 const page=await browser.newPage();
 page.setDefaultTimeout(4000);
 const errors=[];
 try{
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',route=>route.request().url().startsWith(url)?route.continue():route.abort());
  await page.request.get(url+'fixture/'+mode);
  await page.goto(url);
  const wait=page.waitForResponse(url+'api/daily-publishing');
  await page.click('#open-settings');
  const response=await wait;
  const data=await response.json();
  row.http=response.status();
  row.enabled=data.enabled;
  row.reason=data.schedulerIssue||null;
  await page.waitForFunction(()=>document.querySelector('#daily-schedule').innerText.length>0);
  row.notice=await page.innerText('#daily-schedule');
  check('接口返回 200 且包含样例日期',row.http===200&&data.availableDates.includes(target));
  check('设置仅保留调度和 CLI',await page.locator('#daily-publishing-form #daily-target-date').count()===0);
  const blocked=['empty','error','timeout','exception','invalid'].includes(mode);
  if(blocked){
    check('未知状态诚实显示且自动恢复',row.enabled===null&&row.notice.includes('未能确认')
      &&!(/已关闭|已启用/.test(row.notice))&&Boolean(row.reason));
    check('调度设置不能误保存',await page.isDisabled('#daily-enabled')
       &&await page.isDisabled('#daily-publishing-form button[type=submit]'));
    check('隐藏模拟错误细节',!JSON.stringify(data).includes('private924')&&!row.notice.includes('private924'));
    const response=await page.request.post(url+'api/daily-publishing',{data:{enabled:false,time:'04:00'}});
    check('服务端拒绝保存未知调度',response.status()===409);
  }else{
    check('正常启停及运行状态正确',row.enabled===(mode!=='unloaded')&&data.running===(mode==='active'));
  }
  if(mode==='active')check('运行中保护调度设置',await page.isDisabled('#daily-enabled'));
  await page.click('#close-settings');
  await page.click('#fod-publish-pill');
  const select=page.locator('#daily-target-date');
  await select.selectOption(target);
  row.selected=await select.inputValue();
  row.options=await page.locator('#daily-target-date option').evaluateAll(os=>os.map(o=>o.value));
  await page.waitForFunction(d=>document.querySelector('#daily-log-result').innerText.includes(d),target);
  check('监控内能选日，资料自动核对',row.selected===target&&row.options.includes(target));
  check('调度状态和队列运行都不阻止提交日期',await page.isEnabled('#run-daily'));
  if(mode==='empty'){
    const response=page.waitForResponse(url+'api/daily-publishing/queue');
    await page.click('#run-daily');
    const one=await (await response).json();
    await page.waitForFunction(()=>document.querySelector('#daily-publish-feedback').innerText.includes('已加入 1 天'));
    check('调度信号缺失时，通过真实接口单日入队',one.added.length===1&&one.added[0].date===target);
    await page.click('#daily-batch-details summary');
    await page.click('#daily-pick-recent3');
    const batchResponse=page.waitForResponse(url+'api/daily-publishing/queue');
    await page.click('#daily-enqueue-btn');
    const batch=await (await batchResponse).json();
    check('批量入队反馈明确且已有日期被跳过',batch.added.length>=1&&batch.skipped.includes(target));
    await page.waitForFunction(()=>document.querySelector('#daily-publish-feedback').innerText.includes('已在处理'));
    check('入队后无需切换窗口',await page.isVisible('#fod-publish-monitor')&&!(await page.isVisible('#settings-dialog')));
  }
  check('无页面异常',errors.length===0);
 }catch(error){row.failed.push(...errors,error.message.split('\n').slice(0,5).join(' '))}
 finally{await page.close()}
}
(async()=>{
 const browser=await chromium.launch({executablePath:process.argv[3],headless:true});
 try{for(const mode of process.argv.slice(4))await probe(browser,mode)}
 finally{await browser.close()}
 console.log(JSON.stringify(rows));
})().catch(()=>{process.exitCode=1});
