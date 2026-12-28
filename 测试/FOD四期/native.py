"""Run nonpersistent, hidden test builds of the three macOS entry points with synthetic data."""
import json
import os
from pathlib import Path
import plistlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone

from rehearse import st, isolated, ROOT, HERE, write_json
from soundlog_memory.fod_projects import programs

PROJECTS = programs(ROOT)
FARM = PROJECTS['farmland']
FM = PROJECTS['farmersmemory'] / '运行环境/统一归档中心'

# Test-only instrumentation checks the rendered document and exits without UI automation.
POLL = """
        var ticks = 0
        Timer.scheduledTimer(withTimeInterval: 0.4, repeats: true) { _ in
            ticks += 1
            if ticks > 45 { exit(71) }
            if ticks < 5 { return }
            let code = #"document.readyState === 'complete' && (CHECK)"#.replacingOccurrences(of: "EXPECTED", with: ProcessInfo.processInfo.environment["PROBE_EXPECT"]!)
            self.VIEW.evaluateJavaScript(code) { value, _ in
                if value as? Bool == true { exit(0) }
            }
        }
"""


def build(home, app, source, view, check, port):
    app = app/'Contents'
    mac = app/'MacOS'
    mac.mkdir(parents=True)
    props = dict(CFBundleName='FODProbe',CFBundleExecutable='Probe',CFBundlePackageType='APPL',
                 CFBundleIdentifier='local.fod.probe.'+home.name, SoundlogWorkspaceRole='front' if home.name == 'fod' else 'debug',
                 CFBundleDisplayName='Farm One Day' if home.name == 'fod' else 'Soundlog 调试后台',
                 NSAppTransportSecurity={'NSAllowsLocalNetworking':True})
    (app/'Info.plist').write_bytes(plistlib.dumps(props))
    text = source.read_text()
    marker = 'func applicationDidFinishLaunching(_ notification: Notification) {'
    assert text.count(marker) == 1
    text = text.replace(marker, marker+POLL.replace('VIEW',view).replace('CHECK',check))
    text = text.replace('let primaryPort = 18765',f'let primaryPort = {port}')
    text = text.replace('let fallbackPort = 18766',f'let fallbackPort = {port}')
    text = text.replace('NSApp.activate(ignoringOtherApps: true)', 'window.alphaValue = 0')
    text = text.replace('window.makeKeyAndOrderFront(nil)', 'window.alphaValue = 0; window.orderBack(nil)')
    text = text.replace('app.setActivationPolicy(.regular)','app.setActivationPolicy(.accessory)')
    code = home/'Entry.swift'
    code.write_text(text)
    binary = mac/'Probe'
    subprocess.run(['xcrun','swiftc',code,'-o',binary], check=True,timeout=90)
    subprocess.run(['codesign','--force','--sign','-',app.parent],check=True,timeout=60)
    return binary


def instrument_service(script):
    # In temporary copies only. Leave startup to the native app, instrument shutdown
    # so even detached services exit without looking up or killing system processes.
    code = script.read_text()
    marker, = [line for line in code.splitlines() if '=ThreadingHTTPServer(' in line.replace(' ', '')]
    indent = marker[:len(marker)-len(marker.lstrip())]
    guard = """from pathlib import Path as ProbePath
import threading as probe_threads
def probe_watch():
    import os, time
    gate = ProbePath(os.environ['PROBE_GATE'])
    ready = gate.with_suffix('.ready')
    ready.write_text(str(server.server_port))
    try:
        for tick in range(500):
            if not gate.exists():
                break
            time.sleep(.1)
        server.shutdown()
    finally:
        ready.unlink(missing_ok=True)
probe_threads.Thread(target=probe_watch, daemon=False).start()"""
    script.write_text(code.replace(marker, marker+'\n'+'\n'.join(indent+line for line in guard.splitlines())))


@contextmanager
def launched(env, binary, home, backend):
    gate = home/'service.gate'
    ready = gate.with_suffix('.ready')
    assert not ready.exists()
    env['PROBE_GATE'] = str(gate)
    gate.touch(exist_ok=False)
    try:
        subprocess.run([binary],cwd=home,env=env,check=True,timeout=32)
        yield int(ready.read_text()) if backend else None
    finally:
        gate.unlink(missing_ok=True)
        for _ in range(80):
            if not ready.exists():
                break
            time.sleep(.1)
        assert not ready.exists(), '隔离服务未正常停止'


def exercise(root, module, binary_source, front=False):
    home = root/('fod' if front else module)
    home.mkdir()
    env = dict(HOME=str(home), CFFIXED_USER_HOME=str(home),TMPDIR=str(home)+'/',
               PATH='/usr/bin:/bin:/usr/sbin:/sbin',LANG='en_US.UTF-8',PYTHONDONTWRITEBYTECODE='1',
               HF_HUB_OFFLINE='1')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port = sock.getsockname()[1]
    old = home/'initial'
    for folder in st.REQUIRED[module]:
        (old/folder).mkdir(parents=True)
    app = home/'Probe.app'
    view = 'web'
    script = None
    if module == st.SOUND:
        host = home / 'FOD'
        sys.path.insert(0, str(ROOT.parent/'FOD'))
        from stage import stage_pair
        stage_pair(ROOT, home, host)
        source = ROOT.parent/'FOD/界面/应用/FarmOneDay.swift'
        app = host/'界面/应用/Probe.app'
        script = host/'scripts/fod_hub.py'
        if front:
            check = ("window.fod && document.body.classList.contains('fod-desktop') && dataLoaded && "
                     "document.querySelector('#fod-cards') && document.querySelector('#fod-tab-scope') && document.querySelector('#backup-details') && "
                     "('EXPECTED' === '' || ['2026-12-01','2026-12-02'].every(d=>data.pendingAudioDates?.includes(d)))")
        else:
            check = ("location.pathname.endsWith('/debug/') && document.querySelector('#main h1') && "
                     "('EXPECTED' === '' || (location.hash === '#history' ? "
                     "[...document.querySelectorAll('#main h2')].some(h=>h.textContent === 'EXPECTED') : "
                     "(location.hash='history',false)))")
    elif module == st.MEMORY:
        source = FM/'app/ArchiveHubApp.swift'
        folder = home/'运行环境/统一归档中心'
        shutil.copytree(FM/'ui',folder/'ui')
        for p in FM.glob('*.py'):
            shutil.copyfile(p,folder/p.name)
        st.write(old/'运行环境/配置/config.json',dict(projects={'farmers-memory':dict(path=str(old/'笔记'))}))
        script = folder/'server.py'
        view = 'webView'
        check = "location.port === '"+str(port)+"' && document.querySelector('#schedTime')?.value === 'EXPECTED'"
    else:
        source = FARM/'program/packaging/macos/Farmland.swift'
        resources = app/'Contents/Resources'
        runtime = resources/'runtime'
        shutil.copytree(FARM/'releases/Farmland.app/Contents/Resources/runtime',runtime,symlinks=True)
        site, = (runtime/'lib').glob('python*/site-packages')
        for name in ('fod_storage.py','registry.py','journal.py','wiki_lint.py'):
            shutil.copyfile(FARM/'program'/name,site/name)
        shutil.copytree(FARM/'program/farmland_app',site/'farmland_app',dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copyfile(source.with_name('action.py'),resources/'action.py')
        shutil.copyfile(site/'farmland_app/desktop.html',resources/'desktop.html')
        st.write(old/'config/registry.json',dict(sources=[]))
        (old/'desktop').mkdir()
        check = "location.protocol === 'file:' && document.querySelector('#sourceSelect')?.value === 'EXPECTED'"
    # All selections live below this synthetic HOME. Do not read the user's default desktop.
    from unittest.mock import patch
    with patch.dict(os.environ,HOME=str(home)):
        backup = st.transfer(module,old,home/'bk')
        dest = st.transfer(module,backup,home/'data',restore=True)
        st.write(st.settings(module),dict(version=1,path=str(dest),id=st.read(dest/st.MARK)['id']))
    if script:
        instrument_service(script)
    binary = build(home,app,source,view,check,port)
    for attempt in range(2):
        env['PROBE_EXPECT'] = ''
        if module == st.MEMORY:
            env['PROBE_EXPECT'] = ('11:27','12:28')[attempt]
            st.write(dest/'运行环境/统一归档中心/config.json', dict(clis=[],sources=[],
                     schedule=dict(enabled=False,hour=11+attempt,minute=27+attempt)))
        if module == st.FARM and attempt:
            sample = home/'sample'
            sample.mkdir()
            isolated(home,runtime/'bin/python3','-I','-B','-m','farmland_app.cli',
                     'source-add','probeFOD',sample,cwd=resources)
            env['PROBE_EXPECT'] = 'probeFOD'
        if module == st.SOUND and attempt:
            import wave
            from soundlog_memory.audio_sources import copy_recording
            from soundlog_memory.basic_memory_daily import read_sources
            track = home/'20261201235950.wav'
            with wave.open(str(track),'wb') as out:
                out.setparams((1,2,16000,0,'NONE','NONE'))
                out.writeframes(bytes(2*16000*20))
            os.utime(track,(1000000000,1000000000))
            item, seen = dict(source=str(track),stamp=track.stem), {}
            assert copy_recording(dest,item,seen)['decision'] == 'copied'
            cli = home/'.build/release/SoundlogCLI'
            cli.parent.mkdir(parents=True)
            shutil.copyfile(binary_source,cli)
            cli.chmod(0o700)
            notes = home/'notes'
            notes.mkdir()
            env['SOUNDLOG_BASIC_MEMORY_NOTES']=str(notes)
            subprocess.run(['/bin/bash','scripts/process-inbox.sh','--mock'],cwd=home,env=env,
                           check=True,capture_output=True,timeout=60)
            assert copy_recording(dest,item,seen)['decision'] == 'duplicate'
            env['PROBE_EXPECT'] = track.name
            segments = []
            for day in ('2026-12-01','2026-12-02'):
                rows = read_sources(notes,day)[1]['utterances']
                assert rows and all(r['sourceFile']==track.name and r['start'].startswith(day) for r in rows)
                segments.extend(rows)
            assert [(r['startOffsetSeconds'],r['endOffsetSeconds']) for r in segments] == [(0,5),(5,10),(10,15),(15,20)]
            row = segments[-1]
        with launched(env,binary,home,script) as active_port:
            if module == st.SOUND and attempt:
                url = st.read(dest/'记忆库/运行/自动管线/hub.json')['url']
                assert url.startswith(f'http://127.0.0.1:{active_port}/')
                fetch = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
                with fetch(url+'api/audio?id='+row['id'],timeout=5) as response:
                    data = json.load(response)
                assert data['sourceFile']==track.name and (data['start'], data['end']) == (15,20)
                request = urllib.request.Request(url+'audio/'+row['id'],headers={'Range':'bytes=0-63'})
                with fetch(request,timeout=5) as response:
                    assert response.status == 206 and response.read()==track.read_bytes()[:64]
            time.sleep(0.5)
        if module == st.SOUND:
            assert (dest/'记忆库/运行/自动管线/hub.json').is_file()
        elif module == st.FARM:
            assert (dest/'desktop/catalog.sqlite').is_file()
        assert not (home/'.farmland').exists()
        print(home.name, attempt+1, 'page loaded',flush=True)


def run(binary):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        exercise(root,st.SOUND,binary,front=True)
        for module in (st.SOUND,st.FARM,st.MEMORY):
            exercise(root,module,binary)
    return dict(launchesEach=2, secondLaunchReadback=True, appStartedServices=True,
                crossMidnightDates=2, historyFileRendered=True, duplicateSkipped=True,
                audioRangeVerified=True, workScopeAndBackupControlsRendered=True,
                rendered=['fod','soundlog-debug','farmland','farmersmemory'])


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Assertions required')
    if len(sys.argv) != 2:
        raise SystemExit('请提供已编译的 SoundlogCLI 路径')
    result = run(Path(sys.argv[1]).resolve())
    write_json(HERE/'应用冷启动.json',dict(completedAt=datetime.now(timezone.utc).isoformat(),
        syntheticOnly=True, temporaryBuilds=True, **result))
