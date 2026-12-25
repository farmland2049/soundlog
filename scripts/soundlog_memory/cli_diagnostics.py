"""Inspect local agent entry points and verify Antigravity's headless command access."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .agent_runner import (_executable, background_path, cli_options, workbuddy_command,
                           workbuddy_env, workbuddy_error, workbuddy_result)
from .store import write_json


HELP_ARGS = {'codex': ['exec', '--help'], 'hermes': ['chat', '--help']}
AGY_RECEIPT = 'agy-command-check.json'
WORKBUDDY_RECEIPT = 'workbuddy-command-check.json'
AGY_MARKER = 'soundlog-synthetic-command-ok'


def _run(path, args, directory, timeout=5, *, agent=None, prompt=None):
    env = workbuddy_env() if agent == 'workbuddy' else {
        **os.environ, 'PATH': background_path(), 'TZ': 'Asia/Shanghai',
    }
    return subprocess.run([path, *args], cwd=directory,
                          env=env, input=prompt, stdin=subprocess.DEVNULL if prompt is None else None,
                          capture_output=True,
                          encoding='utf-8', errors='replace', timeout=timeout)


def _check(state, text):
    return {'state': state, 'text': text}


def _startup(agent, path, directory):
    try:
        result = _run(path, HELP_ARGS.get(agent, ['--help']), directory, agent=agent)
    except subprocess.TimeoutExpired:
        return _check('blocked', '后台环境启动自检超时')
    except OSError as error:
        return _check('blocked', f'后台环境无法启动入口（系统错误 {error.errno}）')
    if result.returncode == 0:
        return _check('passed', '使用定时任务的 PATH 可启动')
    output = (result.stderr + result.stdout).lower()
    if '../dist/codebuddy' in output:
        return _check('blocked', '启动失败：WorkBuddy 内置脚本缺少 ../dist/codebuddy 模块')
    if 'cannot find module' in output or 'module_not_found' in output:
        return _check('blocked', '启动失败：缺少模块或打包运行环境')
    if 'no such file or directory' in output or 'command not found' in output:
        return _check('blocked', '启动失败：后台环境缺少解释器或依赖')
    if 'permission denied' in output or 'operation not permitted' in output:
        return _check('blocked', '启动失败：系统权限拒绝')
    return _check('blocked', f'启动自检退出码 {result.returncode}，请检查本机 CLI')


def _login(agent, path, directory):
    args = {'claude': ['auth', 'status', '--json'], 'codex': ['login', 'status']}.get(agent)
    if args is None:
        return _check('unverified', '登录状态未核实')
    try:
        result = _run(path, args, directory)
        if agent == 'claude':
            logged_in = json.loads(result.stdout)['loggedIn']
        else:
            output = (result.stdout + result.stderr).lower()
            logged_in = False if 'not logged in' in output else (
                True if result.returncode == 0 and 'logged in' in output else None)
        if logged_in is False:
            return _check('blocked', 'CLI 尚未登录，登录后可重新扫描')
        if logged_in is True:
            return _check('passed', 'CLI 已登录')
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        pass
    return _check('unverified', 'CLI 未返回可核实的登录状态')


def _signature(path):
    executable = Path(path).resolve()
    stat = executable.stat()
    return [str(executable), stat.st_size, stat.st_mtime_ns]


def _last_command_check(pipeline, path, name):
    receipt = pipeline.home/name
    try:
        result = json.loads(receipt.read_text())
        if path and result['signature'] == _signature(path):
            return result['check']
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return _check('unverified', '后台命令权限待验证')


def scan(pipeline):
    def inspect(row):
        if not row['available']:
            return {**row, 'checks': [_check('blocked', '未找到可执行入口')]}
        agent = row['id']
        path = _executable(agent, search_path=background_path())
        if not path:
            return {**row, 'checks': [_check('blocked', '定时任务的 PATH 中找不到此入口')]}
        with TemporaryDirectory(prefix='soundlog-cli-scan-') as directory:
            startup = _startup(agent, path, directory)
            checks = [startup]
            if startup['state'] == 'passed':
                if agent == 'agy':
                    checks.append(_last_command_check(pipeline, path, AGY_RECEIPT))
                elif agent == 'workbuddy':
                    checks.append(_last_command_check(pipeline, path, WORKBUDDY_RECEIPT))
                elif row['publishSupported']:
                    checks.append(_login(agent, path, directory))
                else:
                    checks.append(_check('unverified', '尚未接入 Soundlog 每日发布'))
        if row['publishSupported']:
            checks.append(_check('unverified', '本次未执行完整发布'))
        return {**row, 'backgroundPath': path, 'checks': checks}

    with ThreadPoolExecutor(max_workers=6) as executor:
        return list(executor.map(inspect, cli_options(include_discovered=True)))


def verify_workbuddy_command(pipeline):
    path = _executable('workbuddy', search_path=background_path())
    if not path:
        raise ValueError('后台环境未找到 WorkBuddy CLI')
    signature = _signature(path)
    marker_text = 'fod-workbuddy-command-ok'
    with TemporaryDirectory(prefix='soundlog-workbuddy-verification-') as temporary:
        directory = Path(temporary)
        marker = directory/'result.txt'
        script = directory/'scripts/soundlog_probe.py'
        script.parent.mkdir()
        script.write_text(f'from pathlib import Path\nPath("result.txt").write_text({marker_text!r})\n')
        command = workbuddy_command(path, tools='Bash',
                                    allowed=('Bash(python3 scripts/soundlog_probe.py *)',), max_turns=5)
        prompt = ('这是合成验证，不含真实资料。请用 Bash 执行 '
                  'python3 scripts/soundlog_probe.py status，然后只回答完成。')
        try:
            result = _run(path, command[1:], directory, timeout=50, agent='workbuddy', prompt=prompt)
            event = workbuddy_result(result.stdout.splitlines())
            if error := workbuddy_error(event):
                check = _check('blocked', error)
            elif result.returncode == 0 and marker.is_file() and marker.read_text() == marker_text:
                check = _check('passed', 'WorkBuddy 已登录，后台命令已用合成资料验证')
            else:
                check = _check('blocked', 'WorkBuddy 未成功执行合成命令，请检查 CLI 登录或命令权限')
        except subprocess.TimeoutExpired:
            check = _check('unverified', 'WorkBuddy 后台命令验证超时')
        except OSError:
            check = _check('blocked', '无法启动 WorkBuddy CLI')
    check['checkedAt'] = datetime.now(timezone.utc).isoformat()
    write_json(pipeline.home/WORKBUDDY_RECEIPT, {'signature': signature, 'check': check})
    return check


def verify_agy_command(pipeline):
    path = _executable('agy', search_path=background_path())
    if not path:
        raise ValueError('后台环境未找到 Antigravity CLI')
    signature = _signature(path)
    with TemporaryDirectory(prefix='soundlog-cli-verification-') as temporary:
        directory = Path(temporary)
        marker = directory/'probe-result.txt'
        script = directory/'scripts/soundlog_probe.py'
        script.parent.mkdir()
        script.write_text(f'from pathlib import Path\nPath({str(marker)!r}).write_text({AGY_MARKER!r})\n')
        prompt = ('这是合成的后台命令权限测试。只用 shell 工具执行命令 '
                  'python3 scripts/soundlog_probe.py status，然后结束。')
        args = ['--mode', 'accept-edits', '--sandbox', '--disable-slash-commands',
                '--output-format', 'stream-json', '--print-timeout', '35s', '--print', prompt]
        check = _verify_command(path, args, directory, marker)
    check['checkedAt'] = datetime.now(timezone.utc).isoformat()
    write_json(pipeline.home/AGY_RECEIPT, {'signature': signature, 'check': check})
    return check


def _verify_command(path, args, directory, marker):
    try:
        result = _run(path, args, directory, timeout=45)
    except subprocess.TimeoutExpired:
        return _check('unverified', '后台命令验证超时')
    except OSError:
        return _check('blocked', '无法启动 Antigravity CLI')
    for line in result.stdout.splitlines():
        try:
            event = json.loads(line)
            if event.get('event') == 'result' and any(
                    item.get('action') == 'command' for item in event['result'].get('denied_actions', [])):
                return _check('blocked', '无界面模式拒绝执行 shell 命令，需要为项目管线配置授权')
        except (ValueError, AttributeError, KeyError, TypeError):
            continue
    if result.returncode == 0 and marker.is_file() and marker.read_text() == AGY_MARKER:
        return _check('passed', '已执行合成 shell 命令，完整发布仍待验证')
    return _check('unverified', '本次未取得合成命令的执行证明')
