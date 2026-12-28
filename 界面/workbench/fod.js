'use strict';

window.fod = (() => {
  const byId = id => document.getElementById(id);
  const base = location.pathname.replace(/\/$/, '') + '/api/fod';
  const from = byId('fod-from');
  const to = byId('fod-to');
  const monthPicker = byId('fod-month-picker');
  const editor = byId('fod-month-editor');
  const save = byId('fod-month-save');
  const monthStatus = byId('fod-month-status');
  const settingsDialog = byId('settings-dialog');

  const dateSelect = byId('date');
  const hero = byId('fod-hero');
  const heroDate = byId('fod-hero-date');
  const worklogSection = byId('fod-worklog');
  const brandTop = byId('fod-brand-top');
  const sidebarToggle = byId('fod-sidebar-toggle');
  const isDesktop = new URLSearchParams(location.search).get('desktop') === '1';
  if (isDesktop) document.body.classList.add('fod-desktop');

  function setSidebarCollapsed(collapsed, persist = true) {
    const next = Boolean(collapsed);
    document.body.classList.toggle('fod-sidebar-collapsed', next);
    if (sidebarToggle) {
      const label = next ? '显示左侧导航栏' : '隐藏左侧导航栏';
      sidebarToggle.setAttribute('aria-label', label);
      sidebarToggle.setAttribute('aria-expanded', String(!next));
      sidebarToggle.title = label + ' (⌘\\)';
    }
    if (persist) {
      try { localStorage.setItem('fod.sidebarCollapsed', next ? '1' : '0'); } catch {}
    }
  }

  function toggleSidebar() {
    setSidebarCollapsed(!document.body.classList.contains('fod-sidebar-collapsed'));
  }

  try {
    if (localStorage.getItem('fod.sidebarCollapsed') === '1') setSidebarCollapsed(true, false);
  } catch {}
  if (sidebarToggle) sidebarToggle.addEventListener('click', toggleSidebar);
  window.addEventListener('keydown', event => {
    if ((event.metaKey || event.ctrlKey) && !event.shiftKey && !event.altKey && event.key === '\\') {
      event.preventDefault();
      toggleSidebar();
    }
  });

  function refresh() {
    byId('refresh')?.click();
    checkVisibleMonth();
  }

  let activeView = 'all';
  let monthDocument;
  let checkingMonth = false;
  let loading = false;
  let monthNeedsRefresh = false;
  let monthsRequested = false;
  let scrollSpyLockUntil = 0;
  let scrollRaf = 0;
  let initialHashApplied = false;

  function today() {
    return new Intl.DateTimeFormat('sv-SE', {timeZone:'Asia/Shanghai'}).format(new Date());
  }

  async function api(path, payload) {
    const options = payload === undefined ? {} : {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)
    };
    const response = await fetch(base+path, options);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || '请求未完成，请重试。');
    return data;
  }

  function changed() {
    return Boolean(monthDocument && editor.value !== monthDocument.text);
  }

  function updateEditor() {
    monthPicker.disabled = loading || !monthPicker.options.length;
    editor.disabled = loading || !monthDocument;
    save.disabled = loading || !changed();
  }

  function showMonth(data) {
    monthDocument = data;
    monthPicker.value = data.month;
    editor.value = data.text;
    byId('fod-month-file').textContent = data.file;
    monthNeedsRefresh = false;
  }

  function updateFromDisk(data) {
    const hadUnsavedChanges = changed();
    const {scrollTop, scrollLeft, selectionStart, selectionEnd, selectionDirection} = editor;
    showMonth(data);
    editor.setSelectionRange(selectionStart, selectionEnd, selectionDirection);
    editor.scrollTop = scrollTop;
    editor.scrollLeft = scrollLeft;
    monthStatus.textContent = hadUnsavedChanges
      ? '已同步外部更新，未保存的修改已被替换。'
      : '已同步外部更新。';
  }

  async function refreshMonth() {
    const current = monthDocument;
    if (loading || checkingMonth || !current) return;
    checkingMonth = true;
    try {
      const data = await api('/month?'+new URLSearchParams({month:current.month}));
      if (loading || monthDocument !== current || data.version === current.version) return;
      updateFromDisk(data);
      updateEditor();
    } catch {
      // Background checks leave the editor usable and retry on the next visit.
    } finally {
      checkingMonth = false;
    }
  }

  async function loadMonth(month) {
    if (loading || !month) return;
    if (changed()) {
      monthPicker.value = monthDocument.month;
      monthStatus.textContent = '本月有未保存的编辑，请保存后再切换月份。';
      return;
    }
    loading = true;
    updateEditor();
    monthStatus.textContent = '正在读取日志…';
    try {
      showMonth(await api('/month?'+new URLSearchParams({month})));
      monthStatus.textContent = '';
    } catch (error) {
      if (monthDocument) monthPicker.value = monthDocument.month;
      monthStatus.textContent = error.message;
    } finally {
      loading = false;
      updateEditor();
    }
  }

  async function loadMonths() {
    if (loading) return;
    monthsRequested = true;
    loading = true;
    updateEditor();
    monthStatus.textContent = '正在读取可用月份…';
    let initial;
    try {
      const {months} = await api('/months');
      const current = today().slice(0,7).replace('-','');
      initial = monthDocument?.month || (months.includes(current) ? current : months[0]);
      monthPicker.replaceChildren(...months.map(month=>new Option(month.slice(0,4)+' 年 '+Number(month.slice(4))+' 月',month)));
      if (initial) monthPicker.value = initial;
      else monthStatus.textContent = '工作日志目录中还没有月度文件。';
    } catch (error) {
      monthStatus.textContent = error.message;
    } finally {
      loading = false;
      updateEditor();
    }
    if (initial && !changed()) await loadMonth(initial);
  }

  function ensureWorklogLoaded() {
    if (!from.value || !to.value) {
      const anchor = dateSelect?.value || new URLSearchParams(location.search).get('date') || today();
      from.value = to.value = anchor;
    }
    if ((!monthsRequested || monthNeedsRefresh) && !changed()) {
      void loadMonths();
    }
  }

  function syncHeroDate() {
    if (!heroDate) return;
    const selected = dateSelect?.selectedOptions?.[0];
    const label = selected && selected.value ? selected.textContent.trim() : '';
    heroDate.textContent = label ? '每日简报 · ' + label : '每日简报 · 全部日期';
  }

  function highlightNav(viewId) {
    const previous = activeView;
    activeView = viewId || 'all';
    if (activeView === 'worklog' && previous !== activeView) void refreshMonth();
    document.querySelectorAll('aside nav button[data-view]').forEach(element => {
      const current = element.dataset.view === activeView;
      element.classList.toggle('active', current);
      element.setAttribute('aria-current', current ? 'page' : 'false');
    });
  }

  function sectionElement(viewId) {
    return document.querySelector(`.fod-flow-section[data-section-view="${viewId}"]`);
  }

  const inspectSection = byId('fod-inspect');
  const inspectFrame = byId('fod-inspect-frame');
  let inspectLoaded = false;

  function setInspectMode(active) {
    const on = Boolean(active);
    document.body.classList.toggle('fod-on-inspect', on);
    if (inspectSection) inspectSection.hidden = !on;
    if (on) {
      document.body.classList.remove('fod-hero-visible');
      highlightNav('inspect');
      window.scrollTo({ top: 0, behavior: 'instant' });
      if (location.hash !== '#inspect') window.history.replaceState(null, '', '#inspect');
    } else if (inspectLoaded && inspectFrame?.contentWindow) {
      inspectFrame.contentWindow.postMessage({ type: 'fod:pause-audio' }, location.origin);
    }
  }

  function openInspect(opts = {}) {
    const route = typeof opts.route === 'string' && opts.route ? opts.route : 'home';
    const date = typeof opts.date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(opts.date) ? opts.date : '';
    if (settingsDialog?.open) settingsDialog.close();
    setInspectMode(true);
    if (!inspectFrame) return;
    if (!inspectLoaded) {
      const rootPrefix = location.pathname.replace(/\/$/, '');
      const params = new URLSearchParams({ embed: '1' });
      if (isDesktop) params.set('desktop', '1');
      if (date) params.set('date', date);
      inspectFrame.src = `${rootPrefix}/debug/?${params.toString()}#${encodeURIComponent(route)}`;
      inspectLoaded = true;
    } else if (inspectFrame.contentWindow) {
      inspectFrame.contentWindow.postMessage({ type: 'fod:inspect-nav', route, date }, location.origin);
    }
  }

  function scrollToView(viewId, smooth = true) {
    const clean = (viewId || 'all').replace(/^#/, '');
    if (clean === 'inspect') {
      openInspect({ route: 'home' });
      return;
    }
    if (activeView === 'inspect' || document.body.classList.contains('fod-on-inspect')) {
      setInspectMode(false);
    }
    const target = sectionElement(clean);
    if (!target) return;
    highlightNav(clean);
    if (clean === 'worklog') ensureWorklogLoaded();
    scrollSpyLockUntil = Date.now() + (smooth ? 750 : 120);
    const headerHeight = document.querySelector('.fod-header')?.offsetHeight || 62;
    const top = Math.max(0, window.scrollY + target.getBoundingClientRect().top - headerHeight - 14);
    window.scrollTo({ top, behavior: smooth ? 'smooth' : 'instant' });
    if (location.hash !== '#' + clean) {
      window.history.replaceState(null, '', '#' + clean);
    }
  }

  function updateHeroAndScrollSpy() {
    scrollRaf = 0;
    if (activeView === 'inspect' || document.body.classList.contains('fod-on-inspect')) return;
    if (hero) {
      const rect = hero.getBoundingClientRect();
      const height = Math.max(rect.height, 1);
      const progress = Math.max(0, Math.min(1, -rect.top / (height * 0.82)));
      hero.style.setProperty('--hero-progress', progress.toFixed(3));
      document.body.classList.toggle('fod-hero-visible', rect.bottom > 110);
    }

    if (worklogSection) {
      const wlRect = worklogSection.getBoundingClientRect();
      if (wlRect.top < window.innerHeight * 1.4) ensureWorklogLoaded();
    }

    if (Date.now() < scrollSpyLockUntil) return;

    const sections = [...document.querySelectorAll('.fod-flow-section[data-section-view]')];
    if (!sections.length) return;
    const focusLine = Math.max(120, window.innerHeight * 0.3);
    let current = sections[0].dataset.sectionView;
    for (const sec of sections) {
      if (sec.getBoundingClientRect().top <= focusLine) {
        current = sec.dataset.sectionView;
      } else {
        break;
      }
    }
    if (current !== activeView) {
      highlightNav(current);
      if (location.hash !== '#' + current) {
        window.history.replaceState(null, '', '#' + current);
      }
    }
  }

  function scheduleScrollSync() {
    if (!scrollRaf) scrollRaf = window.requestAnimationFrame(updateHeroAndScrollSpy);
  }

  function syncView(hash) {
    syncHeroDate();
    const clean = (hash || '').replace(/^#/, '');
    if (clean === 'inspect') {
      initialHashApplied = true;
      openInspect({ route: 'home' });
      return false;
    }
    if (!initialHashApplied) {
      initialHashApplied = true;
      if (clean && clean !== 'all' && clean !== 'top' && sectionElement(clean)) {
        scrollToView(clean, false);
      } else {
        highlightNav('all');
        scheduleScrollSync();
      }
    } else if (activeView !== 'inspect') {
      scheduleScrollSync();
    }
    return false;
  }

  const moduleNames={soundlog:'Soundlog',farmersmemory:'FarmersMemory',farmland:'Farmland'};
  const taskNames={workbuddy:'WorkBuddy App · 简报发布',garmin:'佳明 · 每日同步',audio:'Soundlog · 录音归档',daily:'Soundlog · 简报发布',memory:'FarmersMemory · 日结归档',farm:'Farmland · 资料处理'};
  const taskStates={offline:'模块不可用',none:'暂无回执',invalid:'回执异常',unknown:'未知状态',running:'运行中',
    interrupted:'可能已中断',success:'成功',pending:'尚有待处理文件',failed:'失败',reused:'沿用已有结果',
    reused_partial:'来源不可读，沿用已有结果',empty:'无可处理资料',partial:'部分失败',unverified:'未核实写入',
    preview:'仅预演',unconfirmed:'标记处理中，尚未核实'};
  function line(parent,tag,text) {
    const el=document.createElement(tag);
    el.textContent=text;
    parent.append(el);
    return el;
  }
  function statusCard(parent,title,detail) {
    const box=line(parent,'div','');
    box.className='fod-info-row';
    line(box,'strong',title);
    if(detail)line(box,'small',detail);
    return box;
  }
  const shortTime=value=>value.slice(0,19).replace('T',' ');
  const backupNames={...moduleNames,originals:'外部专业原件',cloudLog:'云端工作日志',archiveCode:'归档中心源码',
    models:'模型实体',settings:'必要配置',launchAgents:'系统启动项'};
  const backupStates={missing:'无回执',matched:'回执吻合',invalid:'核验失败'};
  const driveStates={unregistered:'未登记独立备份',matched:'已匹配设备',invalid:'设备或回执异常',
    stale:'记录超过七天，需重新核实',offline:'设备离线，当前未核实'};
  let backupSeq=0;
  async function loadBackup(){
    const id=++backupSeq;
    const panel=byId('backup-status');
    panel.textContent='正在核对设备与回执…';
    try{
      const data=await api('/coverage');
      if(id!==backupSeq)return;
      panel.replaceChildren();
      line(panel,'strong',driveStates[data.device]+(data.lastCheck?' · 上次记录 '+shortTime(data.lastCheck):''));
      for(const row of data.rows){
        const info=data.device==='matched'?'备份 '+backupStates[row.backup]+' · 抽验 '+backupStates[row.restore]:'备份和抽验均未核实';
        statusCard(panel,backupNames[row.category],info+(row.time?' · '+shortTime(row.time):''));
      }
    }catch{if(id===backupSeq)panel.textContent='暂时无法读取备份回执。'}
  }
  byId('backup-details').ontoggle=()=>{if(byId('backup-details').open)void loadBackup()};
  const storageTools=byId('fod-storage-tools');
  const targetSelect=byId('fod-backup-device');
  const batchSelect=byId('fod-backup-batch');
  const storageMessage=byId('fod-backup-message');
  const storageLabels={preview:'待同步预览',sync:'冷存同步',full:'全量备份',incremental:'增量备份',verify:'恢复验证'};
  let storageTargets=[], storageActive=false, storagePoll=0, storageRequest=0;
  const storageActions=Array.from(storageTools.querySelectorAll('[data-storage-action]'));
  function refreshBatches(){
    const previous=batchSelect.value;
    const target=storageTargets[Number(targetSelect.value)];
    const batches=target?.batches||[];
    batchSelect.replaceChildren(new Option('选择备份批次',''));
    for(const batch of batches)batchSelect.add(new Option(shortTime(batch.completedAt)+' · '+storageLabels[batch.mode]+(batch.restoredAt?' · 恢复已验证':''),batch.batch));
    batchSelect.value=batches.some(batch=>batch.batch===previous)?previous:(batches[0]?.batch||'');
    refreshStorageButtons();
  }
  function refreshStorageButtons(){
    const target=targetSelect.value!=='' && storageTargets[Number(targetSelect.value)];
    for(const button of storageActions){
      const action=button.dataset.storageAction;
      button.disabled=storageActive || (['full','incremental','verify'].includes(action) && !target)
        || (action==='verify' && !batchSelect.value);
    }
  }
  function storageDetails(row){
    const result=row.result||{};
    if(row.error)return row.error;
    if(row.action==='preview' && result.pending!==undefined)
      return '待同步 '+result.pending+' 个 · '+(result.candidateBytes/1048576).toFixed(1)+' MiB · 未通过检查 '+result.skippedGroups+' 组';
    if(row.action==='sync' && result.copied!==undefined)return '新增 '+result.copied+' 个 · 已登记 '+result.registeredTotal+' 个 · 本机原音保留';
    if(row.action==='verify' && result.databases!==undefined)
      return '恢复 '+result.databases+' 个数据库、'+result.coldRestored+' 个冷存原音 · '+result.batch;
    if(result.batch){
      const names={originals:'专业原件',cloudLog:'云日志',archiveCode:'归档程序',models:'模型',settings:'设置',launchAgents:'启动项'};
      const extras=Object.entries(result.extras||{}).map(([key,info])=>names[key]+' '+info.files+' 个'
        +(info.skipped?'，跳过 '+info.skipped+' 个':info.files?'':'，无可备份文件'));
      return '复用 '+result.reused+' 个文件 · 冷存覆盖 '+result.covered+' 个，未覆盖 '+result.missing+' 个'
        +(result.covered?(result.separateDisk?' · 跨物理盘，待核对恢复回执':' · 同盘或未核实物理隔离'):'')+' · '+result.batch+(extras.length?' · '+extras.join(' · '):'');
    }
    return '';
  }
  async function loadStorageActions(withDevices=false){
    clearTimeout(storagePoll);
    if(!storageTools.open)return;
    const request=++storageRequest;
    try{
      const data=await api('/storage-actions'+(withDevices?'?devices=1':''));
      if(request!==storageRequest)return;
      const wasActive=storageActive;
      storageActive=data.active;
      if(data.devices){
        const selected=targetSelect.value===''?null:storageTargets[Number(targetSelect.value)];
        storageTargets=data.devices.filter(target=>!target.unavailable);
        targetSelect.replaceChildren(new Option(storageTargets.length?'选择外置盘':'暂无可用外置盘',''));
        for(const [i,target] of storageTargets.entries())
          targetSelect.add(new Option(target.name+(target.encrypted?' · 已加密':' · 未加密'),String(i)));
        const index=selected?storageTargets.findIndex(d=>d.uuid===selected.uuid && d.mount===selected.mount):-1;
        if(index>=0)targetSelect.value=String(index);
        refreshBatches();
      }
      const history=byId('fod-backup-history');
      history.replaceChildren();
      const states={running:'进行中',success:'完成',partial:'部分覆盖',failed:'失败',interrupted:'已中断'};
      for(const row of data.runs.slice(0,12))
        statusCard(history,storageLabels[row.action]+' · '+states[row.state],
          [shortTime(row.completedAt||row.startedAt),storageDetails(row)].filter(Boolean).join(' · '));
      refreshStorageButtons();
      if(storageActive)storagePoll=setTimeout(()=>loadStorageActions(false),1200);
      else if(wasActive && !withDevices)void loadStorageActions(true);
    }catch{
      if(request===storageRequest)storageMessage.textContent='暂时无法读取储存任务。';
    }
  }
  storageTools.ontoggle=()=>loadStorageActions(true);
  targetSelect.onchange=refreshBatches;
  batchSelect.onchange=refreshStorageButtons;
  byId('fod-backup-devices-refresh').onclick=()=>loadStorageActions(true);
  for(const button of storageActions)button.onclick=async()=>{
    const action=button.dataset.storageAction;
    const target=targetSelect.value===''?null:storageTargets[Number(targetSelect.value)];
    if(['full','incremental'].includes(action)
      && !window.confirm('将三个模块资料写入 '+target.name+' 的 AIdata/backups？'
        +(target.encrypted?'':' 此设备未加密。')))return;
    storageActive=true;
    refreshStorageButtons();
    storageMessage.textContent='';
    try{
      const response=await fetch(base+'/storage-actions',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action,uuid:target?.uuid,mount:target?.mount,batch:batchSelect.value})});
      if(!response.ok)storageMessage.textContent=(await response.json()).error;
    }catch{storageMessage.textContent='未能确认提交，请核对下方任务记录。';}
    await loadStorageActions(false);
  };
  let overviewRequest=0;
  async function refreshOverview(scan){
    const id=++overviewRequest;
    if(byId('backup-details').open)void loadBackup();
    if(storageTools.open)void loadStorageActions(true);
    const storage=byId('fod-storage'), tasks=byId('fod-tasks');
    const scanButton=byId('fod-scan');
    byId('fod-engine').textContent='';
    byId('fod-imports').textContent='';
    tasks.textContent='正在读取回执…';
    storage.textContent=scan?'正在统计容量…':'正在检查位置…';
    scanButton.disabled=scan;
    api('/tasks').then(data=>{
      if(id!==overviewRequest)return;
      tasks.replaceChildren();
      const publicationHistory=byId('fod-publish-history');
      publicationHistory.replaceChildren();
      for(const row of data.history||[]){
        const trigger={manual:'手动',scheduled:'定时',retry:'重试'}[row.trigger];
        statusCard(publicationHistory,row.date+' · '+taskStates[row.state],
          [row.kind==='workbuddy'?'WorkBuddy App':'FOD',trigger,
           row.startedAt?'开始 '+shortTime(row.startedAt):'',
           row.time?'回执 '+shortTime(row.time):'',row.reason].filter(Boolean).join(' · '));
      }
      const yesterday=data.yesterday;
      if(yesterday){
        const labels={verified:'简报和归档已核实',empty:'无可发布资料',waiting:'等待 10:00 发布',
          busy:'发布任务占用中，稍后刷新',queued:'已在发布队列',paused:'队列已暂停，请在每日发布中检查',
          failed:'发布失败',missing:'已过 10:00，未见发布回执',unverified:'成果或归档尚未核实',unknown:'暂时无法核实，请检查记忆库和任务状态'};
        const parts=[labels[yesterday.state]];
        const trigger={manual:'手动',scheduled:'定时',retry:'重试'}[yesterday.trigger];
        if(trigger)parts.push('最近回执为'+trigger+'触发');
        parts.push(yesterday.workbuddy?'WorkBuddy 回执'+taskStates[yesterday.workbuddy]:'未见当日 WorkBuddy 回执');
        const card=statusCard(tasks,'昨日简报 · '+yesterday.date,parts.join(' · '));
        if(yesterday.canRetry && data.engineAvailable)action(card,'补发昨日简报',async button=>{
          if(!window.confirm('使用当前发布设置补发 '+yesterday.date+' 的日结和简报？'))return;
          try{
            const response=await fetch(base.replace(/fod$/,'daily-publishing/queue'),{
              method:'POST',headers:{'Content-Type':'application/json'},
              body:JSON.stringify({action:'catchup',dates:[yesterday.date],step:'all'})});
            const result=await response.json();
            if(!response.ok)throw Error();
            button.remove();
            line(card,'small',result.added?.length?'已加入发布队列，请稍后刷新核实成果。':'未重复提交，请刷新核对队列。');
          }catch{line(card,'small','未确认补发，请刷新检查任务状态。')}
        });
      }
      const imported=data.imports;
      byId('fod-imports').textContent='录音导入 · '+taskStates[imported.state]+(imported.date?
        ' · '+imported.date+'　新增 '+imported.copied+'，重复 '+imported.duplicates+'，跳过 '+imported.skipped:'');
      byId('fod-engine').textContent=(data.engineAvailable===false?'发布程序不可用':data.engineAvailable?
        '发布程序存在，模型连接未核实':'发布程序状态未知')+'。本地检索无需模型。';
      const rows=data.garmin ? [...data.tasks,data.garmin] : data.tasks;
      for(const row of rows){
        const details=[];
        const trigger={manual:'手动',scheduled:'定时',retry:'重试'}[row.trigger];
        if(trigger)details.push(trigger+'触发');
        if(row.stage)details.push(row.stage);
        if(row.reason)details.push(row.reason);
        if(row.date)details.push('资料日期 '+row.date);
        if(row.time)details.push('任务时间 '+shortTime(row.time));
        if(row.modified)details.push('回执修改 '+shortTime(row.modified));
        const card=statusCard(tasks,taskNames[row.kind]+'　'+taskStates[row.state],details.join(' · '));
        if(row.retry&&data.engineAvailable)action(card,'重试失败的简报发布',async button=>{
          const prompt=row.failedStep==='ledger'
            ?'日结归档步骤失败，将从日结归档重新执行 '+row.date+' 的统一流水线？'
            :'按已有设置重新发布 '+row.date+' 的简报？';
          if(!window.confirm(prompt))return;
          try{
            const response=await fetch(base.replace(/fod$/,'daily-publishing'),{
              method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'retry',retry:row.retry})});
            if(!response.ok){
              let msg='未能确认提交。请先刷新并检查任务和调度状态。';
              try{const body=await response.json();if(body.error)msg=body.error;}catch{}
              line(card,'small',msg);
              return;
            }
            button.remove();
            line(card,'small','已提交一次，请稍后刷新确认发布结果。');
            refresh();
          }catch{line(card,'small','未能确认提交。请先刷新并检查任务和调度状态。')}
        });
      }
    }).catch(()=>{if(id===overviewRequest)tasks.textContent='无法读取任务回执。'});
    try{
      const data=await api('/storage'+(scan?'?scan=1':''));
      if(id!==overviewRequest)return;
      storage.replaceChildren();
      for(const row of data.modules){
        let detail={unavailable:'位置不可用，请在原应用检查目录、权限和身份',incomplete:'统计中断，请检查链接或权限',ready:'可用'}[row.state];
        if(row.files!==undefined)detail+=' · '+row.files.toLocaleString()+' 个文件 · '+(row.bytes/1048576).toLocaleString(undefined,{maximumFractionDigits:2})+' MiB';
        statusCard(storage,moduleNames[row.module]+'　'+detail,row.path);
      }
      if(data.cold){
        const cold=data.cold;
        const states={online:'已连接登记设备',offline:'设备离线',invalid:'设备或清单异常',unknown:'未核实',unregistered:'未登记'};
        const parts=[];
        if(cold.registered!==undefined)parts.push('登记 '+cold.registered+' 条');
        if(cold.audit){
          parts.push('本机另有 '+cold.audit.alsoLocal+' 条相同录音','原音副本待核实 '+cold.audit.noLocalMatch+' 条','本机未登记 '+cold.audit.localUnregistered+' 条');
        }
        parts.push('本机无匹配的录音可能只剩冷存原音');
        statusCard(storage,'原音冷存 · '+states[cold.state],parts.join(' · '));
      }
      line(storage,'small','检查时间 '+shortTime(data.checkedAt));
    }catch{if(id===overviewRequest)storage.textContent='暂时无法统计，请稍后刷新。'}
    finally{if(id===overviewRequest)scanButton.disabled=false;}
  }
  byId('fod-scan').onclick=()=>refreshOverview(true);
  byId('fod-refresh').onclick=()=>refreshOverview(false);
  function resumePanels(){
    if(document.hidden||!settingsDialog.open)return;
    if(!byId('fod-setting-overview').hidden)void refreshOverview(false);
    if(!byId('fod-setting-scope').hidden)void loadGrants().catch(()=>invalidate('请重新打开工作范围。'));
  }
  window.addEventListener('focus',resumePanels);
  window.addEventListener('pageshow',resumePanels);

  function action(parent,label,fn) {
    const button=line(parent,'button',label);
    button.className='history-open';
    button.type='button';
    button.onclick=async()=>{
      button.disabled=true;
      try{await fn(button)}
      catch{invalidate('来源或授权已变化，请检查原文件和设备后重试。')}
      finally{button.disabled=false}
    };
    return button;
  }
  function citation(ref) {
    if(ref.audio)return ref.day+' · 机器转写 '+ref.start+'–'+ref.end+' 秒 · '+ref.evidence;
    if(ref.entry)return ref.day+' · 日结 '+ref.entry+' · 第 '+ref.line+' 行';
    return '资料 '+ref.source+' · 第 '+ref.page+' 页，第 '+ref.line+' 行';
  }
  const preview=byId('scope-preview'), grants=byId('scope-list'), notice=byId('scope-notice');
  const source=byId('scope-module'), scopeDate=byId('scope-date');
  const channel=window.BroadcastChannel?new BroadcastChannel('fod-local-scope'):null;
  let scopeSerial=0, scopeVersion='', activeRevision='', playingURL='', watch='';
  const scopeApi=(method,data={})=>api('/scope/'+method,data);
  function stopClips(){
    for(const audio of matches.querySelectorAll('audio')){
      audio.pause();audio.removeAttribute('src');audio.remove();
    }
    if(playingURL)URL.revokeObjectURL(playingURL);
    playingURL='';
  }
  const openedWatches=new Set();
  function clearPreview(){
    scopeSerial++;
    preview.replaceChildren();
    notice.textContent='';
  }
  function invalidate(message=''){
    clearPreview();
    openedWatches.clear();
    grants.replaceChildren();
    scopeVersion='';
    resetSearch();
    if(settingsDialog.open){
      if(!byId('fod-setting-search').hidden)matches.textContent=message;
      if(!byId('fod-setting-scope').hidden)notice.textContent=message;
    }
  }
  async function loadGrants(){
    const seq=scopeSerial;
    const result=await scopeApi('list');
    if(seq!==scopeSerial)return;
    grants.replaceChildren();
    scopeVersion=result.revision;
    byId('scope-clear').disabled=!result.items.length;
    if(!result.items.length)line(grants,'small','尚未确认片段');
    for(const item of result.items){
      const box=statusCard(grants,moduleNames[item.module]+' · '+(item.day||'专业资料'),item.key.slice(0,12));
      const controls=line(box,'div','');
      action(controls,'查看片段',async button=>{
        const current=scopeSerial;
        try{
          const hit=await scopeApi('open',{key:item.key,revision:result.revision});
          if(current!==scopeSerial)return;
          openedWatches.add(hit.watch);
          line(box,'small',citation(hit.ref));line(box,'p',hit.text);
        }catch{line(box,'p','无法核实此片段，仍可撤回。')}
        button.remove();
      });
      action(controls,'撤回',()=>mutateScope({action:'revoke',key:item.key},result.revision));
    }
  }
  async function mutateScope(change,revision){
    await scopeApi('update',{...change,revision});
    channel?.postMessage('changed');
    invalidate(change.action==='approve'?'已确认，可以在工作检索中查看。':'已撤回，旧结果已清空。');
    if(settingsDialog.open&&!byId('fod-setting-scope').hidden)await loadGrants();
  }
  byId('scope-clear').onclick=async()=>{
    if(!window.confirm('撤回全部已确认片段？原始文件会保留。'))return;
    try{await mutateScope({action:'clear'},scopeVersion)}catch{invalidate('未能撤回，请重新打开范围管理。')}
  };
  async function showCandidates(offset=0,documentId=''){
    clearPreview();
    const seq=scopeSerial;
    notice.textContent='正在读取所选来源…';
    try{
      const result=await scopeApi('candidates',{module:source.value,day:scopeDate.value,offset,document:documentId});
      if(seq!==scopeSerial)return;
      openedWatches.add(result.watch);
      scopeVersion=result.revision;
      const skippedNote=result.skipped?'（本页已自动跳过 '+result.skipped+' 条受限、混合或格式不符的片段）':'';
      notice.textContent=(result.items.length?'逐条检查下列片段。原文变动后需要重新确认。':'本页没有可确认的片段。')+skippedNote;
      for(const item of result.items){
        if(item.document){action(preview,item.label,()=>showCandidates(0,item.document));continue}
        const box=statusCard(preview,citation(item.ref),'版本 '+item.ref.version.slice(0,12));
        line(box,'p',item.text);
        const check=line(box,'label','');
        const mark=line(check,'input','');
        mark.type='checkbox';
        check.append(' 我已核实整段只含工作内容');
        const save=action(box,'确认这一条',()=>mutateScope({action:'approve',id:item.id,pureWork:mark.checked},result.revision));
        save.disabled=true;
        mark.onchange=()=>{save.disabled=!mark.checked};
      }
      if(offset)action(preview,'上一页',()=>showCandidates(offset-20,documentId));
      if(result.more)action(preview,'下一页',()=>showCandidates(offset+20,documentId));
      if(documentId)action(preview,'返回资料列表',()=>showCandidates());
    }catch{if(seq===scopeSerial)notice.textContent='来源不可读或没有当天文件，请核对日期和位置。'}
  }
  byId('scope-load').onclick=()=>showCandidates();
  byId('scope-cancel').onclick=clearPreview;
  source.onchange=()=>{clearPreview();scopeDate.hidden=source.value==='farmland'};
  scopeDate.onchange=clearPreview;
  async function confirmVersion(version,token=''){
    return (await scopeApi('check',{revision:version,watch:token})).valid;
  }
  async function verifyVisible(){
    const version=activeRevision||scopeVersion;
    if(!version)return;
    let valid=false;
    try{
      valid=await confirmVersion(version,watch);
      if(valid&&openedWatches.size){
        for(const token of openedWatches)if(!await confirmVersion(version,token)){valid=false;break;}
      }
    }catch{}
    if(!valid&&(activeRevision||scopeVersion)===version)invalidate('工作范围或原文件已变化，请重新打开。');
  }
  if(channel)channel.onmessage=()=>invalidate('另一窗口更新了工作范围，旧结果已清空。');
  setInterval(()=>{if(!document.hidden&&settingsDialog.open)void verifyVisible()},2000);
  document.addEventListener('visibilitychange',()=>{invalidate();resumePanels()});
  window.addEventListener('pagehide',()=>invalidate());
  async function playHit(detail,key,revision,id){
    stopClips();
    const response=await fetch(base+'/scope/clip',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({key,revision})});
    if(!response.ok)throw Error();
    const blob=await response.blob();
    if(id!==queryNumber||!detail.open||!await confirmVersion(revision,watch)||id!==queryNumber)return;
    stopClips();
    playingURL=URL.createObjectURL(blob);
    const audio=line(detail,'audio','');
    audio.controls=true;
    audio.src=playingURL;
    await audio.play().catch(()=>{});
  }

  const queryInput=byId('fod-query'), matches=byId('fod-matches');
  const answerResult=byId('fod-answer-result'), question=byId('fod-question'), modelSelect=byId('fod-answer-model');
  const answerButton=byId('fod-answer-run');
  byId('fod-answer-tools').ontoggle=async event=>{
    if(!event.target.open)return;
    const previous=modelSelect.value;
    try{
      const result=await api('/work-models');
      modelSelect.replaceChildren(new Option('资料对照',''));
      for(const model of result.models)modelSelect.add(new Option(model,model));
      if(result.models.includes(previous))modelSelect.value=previous;
    }catch{modelSelect.replaceChildren(new Option('资料对照',''));}
  };
  const moduleChoices=[...document.querySelectorAll('#fod-search input[name=module]')];
  let queryNumber=0;
  for(const choice of moduleChoices){
    choice.onchange=clearHits;
  }
  const searchStates={ready:'已查授权范围',unapproved:'尚未确认工作片段',offline:'未查，位置不可用',
    partial:'部分片段失效或超出读取上限，未查全',invalid:'工作范围设置损坏，已停查'};
  function clearHits(){
    queryNumber++;stopClips();activeRevision='';watch='';matches.replaceChildren();answerResult.replaceChildren();
  }
  function resetSearch() {
    clearHits();
    queryInput.value='';
    question.value='';
    modelSelect.value='';
  }
  settingsDialog.addEventListener('close',()=>invalidate());
  queryInput.oninput=clearHits;
  question.oninput=clearHits;
  modelSelect.onchange=clearHits;
  answerButton.onclick=async()=>{
    const query=queryInput.value.trim();
    const modules=moduleChoices.filter(choice=>choice.checked).map(choice=>choice.value);
    if(!query||!modules.length){
      answerResult.textContent='请填写检索关键词并选择来源。';
      return;
    }
    clearHits();
    const id=queryNumber;
    answerButton.disabled=true;
    answerResult.textContent='正在核对工作证据…';
    try{
      const result=await api('/work-answer',{query,modules,question:question.value.trim(),model:modelSelect.value});
      if(id!==queryNumber)return;
      if(result.revision&&!await confirmVersion(result.revision,result.watch))throw Error();
      if(id!==queryNumber)return;
      activeRevision=result.revision;watch=result.watch||'';
      answerResult.replaceChildren();
      const mode=result.mode==='model'?'本机模型整理':result.modelState==='unavailable'?'本机模型不可用，已显示资料对照':
        result.modelState==='insufficient'?'模型未形成有据结论，已显示资料对照':'资料对照';
      const metrics=result.metrics;
      const tokens=metrics.inputTokens===null||metrics.outputTokens===null?'': ' · 输入 '+metrics.inputTokens+' Token · 输出 '+metrics.outputTokens+' Token';
      line(answerResult,'small',mode+' · '+(metrics.elapsedMs/1000).toFixed(2)+' 秒 · 模型调用 '+metrics.modelCalls+' 次'+tokens);
      const coverage=result.coverage.map(row=>moduleNames[row.module]+' '+searchStates[row.state]+'，'+row.matched+' 条'
        +(row.merged?'，'+row.merged+' 条附在录音证据下':'')+(row.limited?'，只取部分':''));
      line(answerResult,'p',coverage.join(' · '));
      if(!result.sources.length)line(answerResult,'p','当前没有符合条件的工作证据。可缩短关键词或检查工作范围。');
      const byIdNumber=new Map(result.sources.map(source=>[source.id,source]));
      for(const section of result.sections){
        const label={difference:'分歧',unknown:'待核实'}[section.kind];
        const node=line(answerResult,'section','');
        line(node,'p',(label?label+' · ':'')+section.text);
        for(const number of section.sourceIds){
          const item=byIdNumber.get(number);
          const detail=line(node,'details','');
          line(detail,'summary','['+number+'] '+citation(item.ref));
          line(detail,'p',item.text);
          for(const related of item.related||[])line(detail,'p',citation(related.ref)+' · '+related.text);
          detail.ontoggle=async()=>{
            if(!detail.open){stopClips();return;}
            try{
              const current=await scopeApi('open',{key:item.key,revision:result.revision});
              if(current.text!==item.text||!await confirmVersion(result.revision,result.watch))throw Error();
            }catch{if(id===queryNumber)invalidate('片段已失效，请重新检索。');}
          };
          if(item.ref.audio)action(detail,'回听这一段',()=>playHit(detail,item.key,result.revision,id));
        }
      }
    }catch{
      if(id===queryNumber)answerResult.textContent='无法生成回答，请重新核对工作范围和关键词。';
    }finally{
      answerButton.disabled=false;
    }
  };
  byId('fod-search').onsubmit=async event=>{
    event.preventDefault();
    const query=queryInput.value.trim();
    if(!query)return;
    const modules=moduleChoices.filter(choice=>choice.checked).map(choice=>choice.value);
    if(!modules.length){matches.textContent='请选择至少一种工作来源。';return;}
    clearHits();
    const id=queryNumber;
    matches.textContent='正在核对工作范围和出处…';
    try{
      const result=await api('/work-search',{query,modules});
      if(id!==queryNumber)return;
      if(result.revision&&!await confirmVersion(result.revision,result.watch))throw Error();
      if(id!==queryNumber)return;
      activeRevision=result.revision;watch=result.watch||'';
      matches.replaceChildren();
      for(const group of result.groups){
        const count=group.truncated?'仅显示前 '+group.hits.length+' 条':group.hits.length+' 条';
        const box=statusCard(matches,moduleNames[group.module]+' · '+count,searchStates[group.state]);
        if(group.merged)line(box,'small',group.merged+' 条已合入录音出处');
        for(const {text,ref,key,related} of group.hits){
          const detail=line(box,'details','');
          const label=ref.audio?ref.day+' · 机器转写 '+ref.start+'–'+ref.end+' 秒':
            ref.entry?ref.day+' · 工作日结 第 '+ref.line+' 行':
            '资料 '+ref.source+' · 第 '+ref.page+' 页，第 '+ref.line+' 行';
          line(detail,'summary',label+'　'+text.slice(0,68)+(text.length>68?'…':''));
          line(detail,'p',text);
          if(related)for(const item of related)line(detail,'p',citation(item.ref)+' · '+item.text);
          detail.ontoggle=async()=>{
            if(!detail.open){stopClips();return;}
            try{
              const current=await scopeApi('open',{key,revision:result.revision});
              if(current.text!==text||!await confirmVersion(result.revision,result.watch))throw Error();
            }catch{if(id===queryNumber)invalidate('片段已失效，请重新检索。')}
          };
          if(ref.audio)action(detail,'回听这一段',()=>playHit(detail,key,result.revision,id));
          line(detail,'small',(ref.audio?'证据 '+ref.evidence+' · 录音 '+ref.audio+' · ':
            ref.entry?'条目 '+ref.entry+' · ':'')+'版本 '+ref.version);
        }
      }
    }catch{if(id===queryNumber)matches.textContent='无法完成检索，请检查工作范围。'}
  };

  function settings(tab,focusTab=false) {
    if(tab!=='search')resetSearch();
    clearPreview();openedWatches.clear();grants.replaceChildren();scopeVersion='';
    if(tab==='scope'){
      scopeDate.value=scopeDate.value||dateSelect.value||today();
      void loadGrants().catch(()=>{notice.textContent='无法读取本机工作范围。'});
    }
    for (const element of document.querySelectorAll('[data-setting]')) {
      const active=element.dataset.setting===tab;
      element.setAttribute('aria-selected',String(active));
      element.tabIndex=active?0:-1;
      byId('fod-setting-'+element.dataset.setting).hidden=!active;
    }
    if (!settingsDialog.open) settingsDialog.showModal();
    if (focusTab) byId('fod-tab-'+tab).focus();
    if (tab==='overview') refreshOverview(false);
    if (tab==='daily' || tab==='soundlog') window.dispatchEvent(new Event('fod:soundlog-settings'));
    if (tab==='memory') void loadMemorySettings();
  }

  if (brandTop) {
    brandTop.addEventListener('click', event => {
      event.preventDefault();
      if (activeView === 'inspect' || document.body.classList.contains('fod-on-inspect')) setInspectMode(false);
      highlightNav('all');
      scrollSpyLockUntil = Date.now() + 750;
      window.scrollTo({ top: 0, behavior: 'smooth' });
      window.history.replaceState(null, '', '#all');
    });
  }
  byId('open-inspect-page')?.addEventListener('click', () => openInspect({ route: 'home' }));
  byId('open-legacy-history')?.addEventListener('click', () => openInspect({ route: 'history' }));
  window.addEventListener('message', event => {
    if (event.origin !== location.origin || !inspectFrame || event.source !== inspectFrame.contentWindow) return;
    const msg = event.data;
    if (!msg || typeof msg !== 'object') return;
    if (msg.type === 'fod:open-date' && typeof msg.date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(msg.date)) {
      scrollToView('all', false);
      if (dateSelect && [...dateSelect.options].some(opt => opt.value === msg.date)) {
        dateSelect.value = msg.date;
        dateSelect.dispatchEvent(new Event('change'));
      }
    } else if (msg.type === 'fod:open-view' && typeof msg.view === 'string') {
      scrollToView(msg.view, false);
    }
  });
  const heroEnter = byId('fod-hero-enter');
  if (heroEnter) {
    heroEnter.addEventListener('click', () => scrollToView('all', true));
  }
  if (dateSelect) {
    dateSelect.addEventListener('change', syncHeroDate);
  }

  window.addEventListener('scroll', scheduleScrollSync, { passive: true });
  window.addEventListener('resize', scheduleScrollSync, { passive: true });

  from.max=to.max=today();
  byId('fod-range').onsubmit=async event=>{
    event.preventDefault();
    const status=byId('fod-status');
    if (from.value>to.value) {
      status.textContent='开始日期必须早于或等于结束日期。';
      return;
    }
    const submit=event.submitter;
    submit.disabled=true;
    status.textContent='正在回查原件和录音依据，筛选后写入…';
    try {
      const result=await api('/execute',{start:from.value,end:to.value});
      const written=result.results.filter(row=>row.status==='written');
      const failed=result.results.filter(row=>row.status==='failed');
      const files=[...new Set(written.map(row=>row.file))];
      monthNeedsRefresh ||= Boolean(files.length);
      if (monthNeedsRefresh) {
        if (changed()) void refreshMonth();
        else void loadMonths();
      }
      const receipt = written.length
        ? '已补写 '+written.length+' 条 · '+files.join('、')
        : '没有找到需要新增且有足够依据的工作事项。';
      const failures=[...failed.map(row=>row.error),...Object.values(result.issues)];
      status.textContent=receipt+(failures.length?'　'+failures[0]:'');
    } catch(error) {
      status.textContent=error.message;
    } finally {
      submit.disabled=false;
    }
  };

  monthPicker.onchange=()=>void loadMonth(monthPicker.value);
  editor.oninput=()=>{
    monthStatus.textContent=changed()?'有未保存的修改。':'';
    updateEditor();
  };
  save.onclick=async ()=>{
    if (!changed()) return;
    loading=true;
    updateEditor();
    try {
      const updated=await api('/save-month',{month:monthDocument.month,version:monthDocument.version,text:editor.value});
      showMonth(updated);
      monthStatus.textContent='已保存到 '+updated.file+'。';
      return;
    } catch(error) {
      monthStatus.textContent=error.message;
    } finally {
      loading=false;
      updateEditor();
    }
    void refreshMonth();
  };
  const checkVisibleMonth = ()=>{
    if (activeView === 'worklog' && !document.hidden) void refreshMonth();
  };
  window.addEventListener('focus',checkVisibleMonth);
  document.addEventListener('visibilitychange',checkVisibleMonth);
  window.setInterval(checkVisibleMonth,30000);
  window.addEventListener('beforeunload',event=>{
    if (changed()) event.preventDefault();
  });

  const tabs=[...document.querySelectorAll('[data-setting]')];
  tabs.forEach((tab,index)=>{
    tab.onclick=()=>settings(tab.dataset.setting,true);
    tab.onkeydown=event=>{
      const direction={ArrowLeft:-1,ArrowRight:1}[event.key];
      if (direction) {
        event.preventDefault();
        settings(tabs[(index+direction+tabs.length)%tabs.length].dataset.setting,true);
      }
    };
  });
  const memScanBtn = byId('fod-memory-scan');
  const memGotoDaily = byId('fod-memory-goto-daily');
  const memSourcesStatus = byId('fod-memory-sources-status');
  const memSourcesList = byId('fod-memory-sources-list');
  const memAddWrap = byId('fod-memory-add-wrap');
  const memAddForm = byId('fod-memory-add-form');
  const memAddName = byId('fod-memory-add-name');
  const memAddPath = byId('fod-memory-add-path');
  const memAddKind = byId('fod-memory-add-kind');
  const memAddDesc = byId('fod-memory-add-desc');
  const memLastRun = byId('fod-memory-last-run');
  const memLastSources = byId('fod-memory-last-sources');
  const memLedgerDate = byId('fod-memory-ledger-date');
  const memRunLedgerBtn = byId('fod-memory-run-ledger');
  const memLedgerStatus = byId('fod-memory-ledger-status');
  const memHealth = byId('fod-memory-health');

  function renderMemorySettings(data) {
    if (!memSourcesList || !memLastRun || !memHealth) return;
    if (!data || !data.available) {
      const msg = (data && data.error) || '未找到正式 FarmersMemory 归档中心目录。';
      memSourcesStatus.textContent = msg;
      memSourcesList.replaceChildren();
      memLastRun.textContent = msg;
      memLastSources.replaceChildren();
      memHealth.replaceChildren(line(document.createElement('div'), 'p', msg));
      if (memScanBtn) memScanBtn.disabled = true;
      if (memRunLedgerBtn) memRunLedgerBtn.disabled = true;
      return;
    }
    if (memScanBtn) memScanBtn.disabled = false;
    if (memRunLedgerBtn) memRunLedgerBtn.disabled = false;

    const sources = Array.isArray(data.sources) ? data.sources : [];
    const enabledCount = sources.filter(s => s.enabled).length;
    memSourcesStatus.textContent = `共 ${sources.length} 个来源，已启用 ${enabledCount} 个。`;
    memSourcesList.replaceChildren();
    for (const src of sources) {
      const card = document.createElement('div');
      card.className = 'fod-memory-source';
      const head = document.createElement('div');
      head.className = 'fod-memory-source-head';
      const label = document.createElement('label');
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.checked = Boolean(src.enabled);
      box.onchange = async () => {
        box.disabled = true;
        try {
          const updated = await api('/memory/sources/toggle', { id: src.id, enabled: box.checked });
          renderMemorySettings(updated);
        } catch (err) {
          box.checked = !box.checked;
          memSourcesStatus.textContent = err.message || '切换来源开关失败。';
        } finally {
          box.disabled = false;
        }
      };
      label.append(box, document.createTextNode(src.name || src.id));
      const meta = document.createElement('div');
      meta.className = 'fod-memory-source-meta';
      const badge = document.createElement('span');
      badge.className = 'fod-memory-badge ' + (src.detected ? 'ok' : '');
      badge.textContent = src.detected ? '已检测到' : '未检测到';
      meta.append(badge);
      if (src.custom) {
        const del = document.createElement('button');
        del.type = 'button';
        del.className = 'history-open';
        del.textContent = '删除';
        del.onclick = async () => {
          if (!window.confirm(`确定删除自定义来源「${src.name || src.id}」？`)) return;
          del.disabled = true;
          try {
            const updated = await api('/memory/sources/delete', { id: src.id });
            renderMemorySettings(updated);
          } catch (err) {
            memSourcesStatus.textContent = err.message || '删除来源失败。';
            del.disabled = false;
          }
        };
        meta.append(del);
      }
      head.append(label, meta);
      card.append(head);
      if (src.path) line(card, 'small', '路径：' + src.path);
      if (src.description) line(card, 'small', src.description);
      memSourcesList.append(card);
    }

    const lr = data.lastRun;
    const statusLabels = {
      ok: '已完成',
      partial: '部分完成',
      skipped_no_items: '无新增会话',
      skipped_no_changes: '无内容变化',
      failed: '失败',
      running: '运行中',
    };
    memLastSources.replaceChildren();
    if (!lr) {
      memLastRun.textContent = '尚无日结归档记录。';
    } else {
      const bits = [
        lr.targetDate ? `目标日期 ${lr.targetDate}` : '',
        statusLabels[lr.status] || lr.status || '未知状态',
        lr.selectedCli ? `CLI：${lr.selectedCli}` : '',
        Number.isFinite(lr.addedCount) ? `新增 ${lr.addedCount} 条` : '',
        lr.failedSources && lr.failedSources.length ? `失败来源：${lr.failedSources.join('、')}` : '',
        lr.error ? `错误：${lr.error}` : '',
      ].filter(Boolean);
      memLastRun.textContent = bits.join(' · ');
      for (const [sid, info] of Object.entries(lr.sources || {})) {
        const chip = document.createElement('span');
        const st = info && info.status;
        chip.className = 'fod-memory-badge ' + (st === 'ok' ? 'ok' : st === 'failed' || st === 'error' ? 'warn' : '');
        const cnt = info && Number.isFinite(info.count) ? info.count : 0;
        chip.textContent = `${sid}: ${st || 'unknown'}` + (cnt ? ` (${cnt})` : '');
        memLastSources.append(chip);
      }
    }

    if (memLedgerDate) {
      const dates = Array.isArray(data.availableDates) ? data.availableDates : [];
      const currentVal = memLedgerDate.value;
      memLedgerDate.replaceChildren();
      const target = data.targetDate || '';
      const opts = dates.length ? dates : (target ? [target] : []);
      for (const d of opts) {
        const opt = document.createElement('option');
        opt.value = d;
        opt.textContent = d === target ? `${d}（昨天）` : d;
        memLedgerDate.append(opt);
      }
      if (currentVal && opts.includes(currentVal)) memLedgerDate.value = currentVal;
      else if (target && opts.includes(target)) memLedgerDate.value = target;
    }

    memHealth.replaceChildren();
    const st = data.memoryStatus;
    if (st) {
      const row = document.createElement('div');
      row.className = 'fod-info-row';
      line(row, 'strong', st.notesExists ? '正式笔记目录可用' : '正式笔记目录不可访问');
      line(row, 'small', `路径：${st.notesPath || '未配置'}`);
      line(row, 'small', `工作日结 ${st.ledgerCount} 份 · 每日简报 ${st.dailyCount} 份`);
      const dbText = st.dbExists
        ? (st.indexReady ? `索引正常（${st.entityCount} 个实体，${st.dbSizeMB} MB）` : `数据库存在（${st.dbSizeMB} MB，索引未就绪）`)
        : '未检测到本地索引数据库';
      line(row, 'small', `SQLite 索引：${dbText}`);
      memHealth.append(row);
    }
  }

  async function loadMemorySettings() {
    if (!memSourcesStatus) return;
    memSourcesStatus.textContent = '正在读取来源与归档状态…';
    try {
      const response = await fetch(base + '/memory', { cache: 'no-store' });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || '读取记忆与归档设置失败。');
      renderMemorySettings(data);
    } catch (err) {
      memSourcesStatus.textContent = err.message || '读取记忆与归档设置失败。';
    }
  }

  if (memScanBtn) {
    memScanBtn.onclick = async () => {
      memScanBtn.disabled = true;
      memSourcesStatus.textContent = '正在重新扫描本机客户端目录…';
      try {
        const updated = await api('/memory/sources/scan', {});
        renderMemorySettings(updated);
      } catch (err) {
        memSourcesStatus.textContent = err.message || '扫描来源失败。';
      } finally {
        memScanBtn.disabled = false;
      }
    };
  }
  if (memGotoDaily) {
    memGotoDaily.onclick = () => settings('daily', true);
  }
  if (memAddForm) {
    memAddForm.onsubmit = async event => {
      event.preventDefault();
      const submit = event.submitter;
      if (submit) submit.disabled = true;
      memSourcesStatus.textContent = '正在添加自定义来源…';
      try {
        const updated = await api('/memory/sources/add', {
          name: memAddName.value,
          path: memAddPath.value,
          kind: memAddKind.value,
          description: memAddDesc.value,
        });
        renderMemorySettings(updated);
        memAddForm.reset();
        if (memAddWrap) memAddWrap.open = false;
      } catch (err) {
        memSourcesStatus.textContent = err.message || '添加来源失败。';
      } finally {
        if (submit) submit.disabled = false;
      }
    };
  }
  if (memRunLedgerBtn) {
    memRunLedgerBtn.onclick = async () => {
      const day = memLedgerDate ? memLedgerDate.value : '';
      memRunLedgerBtn.disabled = true;
      memLedgerStatus.textContent = day ? `正在启动 ${day} 的单步日结归档…` : '正在启动昨日单步日结归档…';
      try {
        await api('/memory/run-ledger', day ? { date: day } : {});
        memLedgerStatus.textContent = '已启动后台单步日结归档，可在实时监控查看进度，完成后刷新本页查看新回执。';
        window.dispatchEvent(new Event('fod:soundlog-settings'));
      } catch (err) {
        memLedgerStatus.textContent = err.message || '启动日结归档失败。';
      } finally {
        memRunLedgerBtn.disabled = false;
      }
    };
  }

  document.querySelectorAll('[data-open-app],#fod-obsidian').forEach(launch=>{
    launch.onclick=async ()=>{
      const feedback=launch.parentElement.querySelector('[role="status"]');
      launch.disabled=true;
      try {
        await api('/open',{app:launch.dataset.openApp || 'obsidian'});
        if (feedback && launch.dataset.openApp) feedback.textContent='已打开管理应用。';
      } catch(error) {
        if (feedback && launch.dataset.openApp) feedback.textContent=error.message;
        else window.alert(error.message);
      } finally {
        launch.disabled=false;
      }
    };
  });

  highlightNav('all');
  scheduleScrollSync();

  return {settings,syncView,scrollToView,toggleSidebar,setSidebarCollapsed,refresh,openInspect};
})();
