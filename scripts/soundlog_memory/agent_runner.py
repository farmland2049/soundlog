"""Run the configured local agent CLI for one Soundlog button action."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from . import product_view
from .store import write_json


AGENTS = {'codex': 'Codex', 'claude': 'Claude Code', 'hermes': 'Hermes'}
PUBLISH_AGENTS = {**AGENTS, 'workbuddy': 'WorkBuddy'}
OTHER_CLIS = {'agentapi': 'Antigravity AgentAPI', 'agy': 'Antigravity CLI',
              'dsh': 'DeepSeek Harness',
              'codebuddy': 'CodeBuddy CLI', 'cursor-agent': 'Cursor CLI',
              'gemini': 'Gemini CLI', 'opencode': 'OpenCode', 'aider': 'Aider'}
WORKBUDDY_CLI = Path('WorkBuddy.app/Contents/Resources/app.asar.unpacked/cli/bin/codebuddy')
DEFAULT_SETTINGS = {'agent': 'hermes', 'model': ''}


def background_path():
    return ':'.join([str(Path.home()/'.local/bin'), '/opt/homebrew/bin',
                     '/usr/local/bin', '/usr/bin', '/bin', '/usr/sbin', '/sbin'])


def _executable(agent, *, search_path=None):
    home = Path.home()
    directories = (home/'.local/bin', home/'.gemini/antigravity/bin',
                   Path('/opt/homebrew/bin'), Path('/usr/local/bin'),
                   home/'.cargo/bin', home/'.npm-global/bin')
    executable = shutil.which(agent, path=search_path)
    if executable is None:
        executable = next((found for folder in directories
                           if (found := shutil.which(str(folder/agent))) is not None), None)
    if executable is None and agent == 'workbuddy':
        executable = next((found for folder in (home/'Applications', Path('/Applications'))
                           if (found := shutil.which(str(folder/WORKBUDDY_CLI))) is not None), None)
    return str(Path(executable).absolute()) if executable else None


def cli_options(*, include_discovered=False, publishing=True):
    supported = PUBLISH_AGENTS if publishing else AGENTS
    candidates = {**supported, **OTHER_CLIS} if include_discovered else supported
    rows = []
    for agent, label in candidates.items():
        path = _executable(agent)
        if path or agent in supported:
            bundled = bool(path and agent == 'workbuddy'
                           and Path(path).parts[-len(WORKBUDDY_CLI.parts):] == WORKBUDDY_CLI.parts)
            rows.append({'id': agent, 'label': label, 'available': bool(path),
                         'path': path, 'publishSupported': agent in PUBLISH_AGENTS, 'bundled': bundled})
    return rows


def workbuddy_env():
    """Start the App's bundled runner without inheriting an active WorkBuddy session."""
    inherited_auth = {
        'CODEBUDDY_AUTH_TOKEN', 'CODEBUDDY_API_KEY', 'CODEBUDDY_AUTH_SNAPSHOT_PATH',
        'CODEBUDDY_AUTH_SESSION_FILE_DESCRIPTOR', 'CODEBUDDY_API_KEY_FILE_DESCRIPTOR',
        'CODEBUDDY_AUTH_TOKEN_FILE_DESCRIPTOR', 'CODEBUDDY_SERVICE_PROXY_URL', 'CODEBUDDY_BASE_URL',
    }
    env = {key: value for key, value in os.environ.items() if key != 'NODE_OPTIONS'
           and (not key.startswith(('CODEBUDDY_', 'WORKBUDDY_', 'ACC_PRODUCT_', 'SANDBOX_'))
                or key in inherited_auth)}
    env.update(PATH=background_path(), TZ='Asia/Shanghai',
               CODEBUDDY_CONFIG_DIR=str(Path.home()/'.codebuddy'),
               CODEBUDDY_FORCE_LITE_WB_BUNDLE='1', CODEBUDDY_FORCE_HEADLESS_BUNDLE='1')
    return env


def workbuddy_command(executable, *, tools, allowed=(), directories=(), max_turns=40):
    args = [executable, '-p', '--input-format', 'text', '--output-format', 'stream-json',
            '--verbose', '--no-session-persistence', '--max-turns', str(max_turns),
            '--strict-mcp-config', '--mcp-config', '{"mcpServers":{}}',
            '--tools', tools, '--permission-mode', 'dontAsk']
    if directories:
        args.extend(['--add-dir', *(str(path) for path in directories)])
    if allowed:
        args.extend(['--allowedTools', *allowed])
    return args


def workbuddy_error(event):
    if not event or not event.get('is_error'):
        return None
    errors = json.dumps(event.get('errors') or event.get('result') or '', ensure_ascii=False).casefold()
    if any(message in errors for message in ('authentication required', 'please use /login',
                                              'not logged in', '请先登录')):
        return 'WorkBuddy CLI 尚未登录，请在本机终端运行 /login 后重试。'
    return 'WorkBuddy 报告执行失败，请查看每日发布监控。'


def workbuddy_result(lines):
    result = None
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get('type') == 'result':
            result = event
    return result


def _validate_settings(data):
    if not isinstance(data, dict) or set(data) != {'agent', 'model'}:
        raise ValueError('Agent 设置格式无效')
    agent, model = data['agent'], data['model']
    if not isinstance(agent, str) or agent not in AGENTS:
        raise ValueError('请选择支持的 Agent')
    if not isinstance(model, str) or (model and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/@+\[\]-]{0,127}', model)):
        raise ValueError('请输入有效的模型 ID 或别名，留空则使用 Agent 默认模型')
    return {'agent': agent, 'model': model}


def settings(pipeline):
    path = pipeline.home/'agent-settings.json'
    return _validate_settings(json.loads(path.read_text())) if path.exists() else DEFAULT_SETTINGS.copy()


def settings_view(pipeline):
    return {**settings(pipeline), 'agents': cli_options(publishing=False)}


def save_settings(pipeline, data):
    selected = _validate_settings(data)
    if not _executable(selected['agent']):
        raise ValueError(f'本机找不到 {AGENTS[selected["agent"]]} 命令')
    write_json(pipeline.home/'agent-settings.json', selected)
    return selected


def hermes_json(pipeline, prompt):
    executable = _executable('hermes')
    if not executable:
        raise RuntimeError('本机找不到 Hermes CLI')
    command = [executable, 'chat', '--query-file', '-', '--oneshot', '--ignore-rules',
               '--toolsets', 'bot_room', '--max-turns', '1', '--format', 'stream-json', '--reasoning', 'minimal', '--source', 'tool']
    selected = settings(pipeline)
    if selected['agent'] == 'hermes' and selected['model']:
        command.extend(['--model', selected['model']])
    try:
        with TemporaryDirectory(prefix='soundlog-answer-') as directory:
            result = subprocess.run(command, input=prompt, cwd=directory, text=True,
                                    capture_output=True, timeout=85)
    except subprocess.TimeoutExpired as error:
        raise RuntimeError('Hermes 回答超时，可缩小取材范围后重试') from error
    if result.returncode:
        raise RuntimeError(f'Hermes 生成失败（退出码 {result.returncode}）')
    for line in reversed(result.stdout.splitlines()):
        try:
            event = json.loads(line)
            if event.get('type') != 'result' or event.get('exit_code') != 0:
                continue
            match = re.fullmatch(r'(?s)\s*<soundlog-answer>\s*(.*?)\s*</soundlog-answer>\s*',
                                 event['text'])
            return json.loads(match[1]) if match else None
        except (ValueError, AttributeError, KeyError, TypeError):
            continue
    return None



def pending_questions(pipeline):
    return sum(
        not (request.parent / 'answer.json').exists()
        for request in (pipeline.home / 'questions').glob('question-*/request.json')
    )


def _run_cli(pipeline, agent, args, prompt):
    executable = _executable(agent)
    label = AGENTS[agent]
    if executable is None:
        raise RuntimeError(f'找不到本机 {label} 命令')

    with (pipeline.home / 'agent-cli.log').open('ab') as log:
        result = subprocess.run(
            [executable, *args], cwd=getattr(pipeline, "code", pipeline.root), input=prompt,
            text=True, stdout=log, stderr=subprocess.STDOUT,
        )
    if result.returncode:
        raise RuntimeError(f'{label} 退出码 {result.returncode}。详见 agent-cli.log')


def run_codex(pipeline, prompt, model=''):
    args = ['-a', 'never', 'exec', '--sandbox', 'workspace-write', '--json']
    if model:
        args.extend(['--model', model])
    _run_cli(pipeline, 'codex', [*args, '-'], prompt)


def run_agent(pipeline, prompt, selected):
    agent, model = selected['agent'], selected['model']
    if agent == 'codex':
        return run_codex(pipeline, prompt, model) if model else run_codex(pipeline, prompt)
    if agent == 'claude':
        args = ['--print', '--input-format', 'text', '--permission-mode', 'acceptEdits',
                '--allowedTools', ','.join(
                    f'Bash(python3 scripts/{script}.py *)'
                    for script in ('soundlog_pipeline', 'soundlog_features', 'soundlog_library')
                )]
    elif agent == 'hermes':
        args = ['chat', '--query-file', '-', '--oneshot', '--format', 'stream-json',
                '--toolsets', 'terminal,file']
    else:
        raise ValueError('请选择支持的 Agent')
    if model:
        args.extend(['--model', model])
    _run_cli(pipeline, agent, args, prompt)


def verify_completion(pipeline, prior_state):
    with pipeline.lock():
        current = pipeline.state()
        if current['state'] != 'idle' or pipeline.inventory() or pending_questions(pipeline):
            raise RuntimeError('Agent 已退出，管线仍有待处理工作')
        published = current.get('lastBundle')
        if not published:
            return current
        catalog = product_view.delivery_days(pipeline.delivery)
        previous_days = prior_state.get('deliveryDays')
        expected = {date: bundle for date, bundle in catalog.items()
                    if previous_days is not None and previous_days.get(date) != bundle}
        previous_bundle = prior_state.get('lastBundle')
        if published != previous_bundle or prior_state['state'] == 'awaiting_enrichment':
            receipt = json.loads((pipeline.delivery/published/'receipt.json').read_text())
            if receipt['state'] != 'completed' or receipt['bundle'] != published or not receipt['days']:
                raise ValueError('本批日交付回执无效')
            for date in receipt['days']:
                if catalog.get(date) != published:
                    raise ValueError(f'{date} 的目录未指向本批交付包')
                expected[date] = published
        if prior_state['state'] == 'awaiting_enrichment':
            for date, bundle in (previous_days or {}).items():
                if bundle == previous_bundle:
                    if date not in catalog:
                        raise ValueError(f'{date} 的交付已从目录缺失')
                    expected[date] = catalog[date]
        # Verify existing bindings before carrying old activities forward.
        product_view.results(pipeline)
        missing = product_view.missing_delivery_days(pipeline, expected)
        if missing:
            product_view.publish_reviewed_scenes(pipeline, missing)
            product_view.results(pipeline)
            missing = product_view.missing_delivery_days(pipeline, expected)
            if missing:
                raise RuntimeError('成果页未覆盖本批日期：' + '、'.join(sorted(missing)))
        return current
