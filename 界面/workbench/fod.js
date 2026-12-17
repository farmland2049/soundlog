'use strict';

window.fod = (() => {
  const byId = id => document.getElementById(id);
  const base = location.pathname.replace(/\/$/, '') + '/api/fod';
  const from = byId('fod-from');
  const to = byId('fod-to');
  const monthPicker = byId('fod-month-picker');
  const editor = byId('fod-month-editor');
  const save = byId('fod-month-save');
  const reload = byId('fod-month-reload');
  const monthStatus = byId('fod-month-status');
  const settingsDialog = byId('settings-dialog');
  let visible = '';
  let monthDocument;
  let loading = false;
  let monthNeedsRefresh = false;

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
    return monthDocument && editor.value !== monthDocument.text;
  }

  function updateEditor() {
    monthPicker.disabled = loading || !monthPicker.options.length;
    editor.disabled = loading || !monthDocument;
    reload.disabled = loading || !monthDocument;
    save.disabled = loading || !changed();
  }

  function showMonth(data) {
    monthDocument = data;
    monthPicker.value = data.month;
    editor.value = data.text;
    byId('fod-month-file').textContent = data.file;
    monthNeedsRefresh = false;
  }

  async function loadMonth(month, force=false) {
    if (loading || !month) return;
    if (!force && changed()) {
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

  function syncView(hash) {
    const view = hash==='worklog' ? hash : '';
    byId('fod-reading').hidden = Boolean(view);
    byId('fod-worklog').hidden = view!=='worklog';
    byId('refresh').hidden = Boolean(view);
    if (view) {
      document.querySelectorAll('[data-view]').forEach(element=>{
        const current = element.dataset.view === view;
        element.classList.toggle('active',current);
        element.setAttribute('aria-current',current?'page':'false');
      });
      if (view==='worklog' && (!from.value || !to.value)) {
        const anchor=byId('date').value || new URLSearchParams(location.search).get('date') || today();
        from.value=to.value=anchor;
      }
      if (visible!==view && (!monthDocument || monthNeedsRefresh) && !changed()) {
        void loadMonths();
      }
    }
    visible=view;
    return Boolean(view);
  }

  function settings(tab,focusTab=false) {
    for (const element of document.querySelectorAll('[data-setting]')) {
      const active=element.dataset.setting===tab;
      element.setAttribute('aria-selected',String(active));
      element.tabIndex=active?0:-1;
      byId('fod-setting-'+element.dataset.setting).hidden=!active;
    }
    if (!settingsDialog.open) settingsDialog.showModal();
    if (focusTab) byId('fod-tab-'+tab).focus();
    if (tab==='soundlog') window.dispatchEvent(new Event('fod:soundlog-settings'));
  }

  byId('fod-day-link').onclick=()=>{
    from.value=to.value=byId('date').value || today();
    location.hash='worklog';
  };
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
      if (visible==='worklog' && monthNeedsRefresh) {
        if (changed()) monthStatus.textContent='补写已完成，编辑区保留当前修改。保存前会核对日志版本。';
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
    updateEditor();
    monthStatus.textContent=changed()?'有未保存的修改。':'';
  };
  reload.onclick=()=>{
    if (changed() && !window.confirm('重新读取会舍弃编辑区里尚未保存的修改。确定继续？')) return;
    void loadMonth(monthPicker.value,true);
  };
  save.onclick=async ()=>{
    if (!changed()) return;
    loading=true;
    updateEditor();
    try {
      const updated=await api('/save-month',{month:monthDocument.month,version:monthDocument.version,text:editor.value});
      showMonth(updated);
      monthStatus.textContent='已保存到 '+updated.file+'。';
    } catch(error) {
      monthStatus.textContent=error.message;
    } finally {
      loading=false;
      updateEditor();
    }
  };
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
  return {settings,syncView};
})();
