const {chromium}=require('playwright');
const url='http://127.0.0.1:'+process.argv[2]+'/test-fod/', target='2026-11-27';
const rows=[];
async function probe(browser,mode){
 const row={case:mode,passed:[],failed:[]};
 rows.push(row);
 const check=(label,ok)=>row[ok?'passed':'failed'].push(label);
 const page=await browser.newPage();
 page.setDefaultTimeout(4000);
 try{
  const errors=[];
  page.on('pageerror',e=>errors.push(e.name));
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
  await page.waitForFunction(()=>document.querySelector('#daily-target-date').options.length>1||!document.querySelector('#daily-retry').hidden);
  row.notice=await page.innerText('#daily-schedule');
  row.options=await page.locator('#daily-target-date option').evaluateAll(os=>os.map(o=>o.value));
  check('接口返回 200 且包含样例日期',row.http===200&&data.availableDates.includes(target));
  check('日期选项存在',row.options.includes(target));
  const blocked=['empty','error','timeout','exception','invalid'].includes(mode);
  if(blocked){
    check('未知状态单独提示且不报已关闭或已启用',row.enabled===null&&row.notice.includes('未能确认')&&
      !/已关闭|已启用/.test(row.notice)&&Boolean(row.reason));
    check('重新读取入口可见',await page.isVisible('#daily-retry'));
    check('保存和运行按钮禁用',await page.isDisabled('#daily-enabled')&&await page.isDisabled('#run-daily')
       &&await page.isDisabled('#daily-publishing-form button[type=submit]'));
    check('隐藏模拟错误细节',!JSON.stringify(data).includes('private924')&&!row.notice.includes('private924'));
  }else{
    check('正常启停及运行状态正确',row.enabled===(mode!=='unloaded')&&data.running===(mode==='active')
       &&row.notice.includes(mode==='unloaded'?'已关闭':'已启用'));
  }
  if(mode==='active'){
    check('运行中保护',await page.isDisabled('#daily-target-date')&&await page.isDisabled('#daily-enabled'));
  }else{
    const select=page.locator('#daily-target-date');
    if(row.options.includes(target)&&await select.isEnabled()){
      await select.selectOption(target);
      row.selected=await select.inputValue();
      await page.click('#daily-check-log');
      await page.waitForFunction(()=>document.querySelector('#daily-log-result').innerText.includes('有本机归档'));
    }
    check('实际选日并读回资料',row.selected===target&&(await page.innerText('#daily-log-result')).includes(target));
  }
  if(blocked&&row.enabled===null){
    for(const request of [{action:'run',date:target},{enabled:false,time:'04:00'}]){
      const res=await page.request.post(url+'api/daily-publishing',{data:request});
      check('服务端拒绝'+(request.action?'发布':'改设置'),res.status()===409);
    }
    await page.request.get(url+'fixture/idle');
    await page.click('#daily-retry');
    await page.waitForFunction(()=>document.querySelector('#daily-schedule').innerText.includes('已启用'));
    check('重试恢复，保留原选择',await page.isEnabled('#daily-enabled')&&await page.isHidden('#daily-retry')
       &&await page.inputValue('#daily-target-date')===target);
  }
  check('无页面异常',errors.length===0);
 }catch(error){row.failed.push('浏览器操作 '+error.name)}
 finally{await page.close()}
}
(async()=>{
 const browser=await chromium.launch({executablePath:process.argv[3],headless:true});
 try{for(const mode of process.argv.slice(4))await probe(browser,mode)}
 finally{await browser.close()}
 console.log(JSON.stringify(rows));
})().catch(()=>{process.exitCode=1});
