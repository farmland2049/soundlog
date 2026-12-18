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
  }

  let activeView = 'all';
  let monthDocument;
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
    activeView = viewId || 'all';
    document.querySelectorAll('aside nav button[data-view]').forEach(element => {
      const current = element.dataset.view === activeView;
      element.classList.toggle('active', current);
      element.setAttribute('aria-current', current ? 'page' : 'false');
    });
  }

  function sectionElement(viewId) {
    return document.querySelector(`.fod-flow-section[data-section-view="${viewId}"]`);
  }

  function scrollToView(viewId, smooth = true) {
    const clean = (viewId || 'all').replace(/^#/, '');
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
    if (!initialHashApplied) {
      initialHashApplied = true;
      if (clean && clean !== 'all' && clean !== 'top' && sectionElement(clean)) {
        scrollToView(clean, false);
      } else {
        highlightNav('all');
        scheduleScrollSync();
      }
    } else {
      scheduleScrollSync();
    }
    return false;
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

  if (brandTop) {
    brandTop.addEventListener('click', event => {
      event.preventDefault();
      highlightNav('all');
      scrollSpyLockUntil = Date.now() + 750;
      window.scrollTo({ top: 0, behavior: 'smooth' });
      window.history.replaceState(null, '', '#all');
    });
  }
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

  highlightNav('all');
  scheduleScrollSync();

  return {settings,syncView,scrollToView,toggleSidebar,setSidebarCollapsed,refresh};
})();
