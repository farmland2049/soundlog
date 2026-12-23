"""Thin Hermes adapter. The query code lives in the independent FOD CLI."""
import json
from pathlib import Path
import subprocess
import sys


CLI = Path(__file__).resolve().parents[2] / 'fod_local_lookup.py'
LOCAL_SURFACES = ('cli', 'tui', 'desktop', 'local')
DATE = {'type': 'string', 'description': '完整日期 YYYY-MM-DD，追问时沿用上一结果的范围。'}
SCHEMA = {
    'name': 'fod_local_lookup',
    'description': (
        '用户明确要查自己的佳明记录、头痛日期、同期指标规律，或搜索 FarmersMemory/Basic Memory 笔记时，'
        '优先只调用本工具一次。它直接读取本机资料，输出日期、覆盖、对照统计或带出处的短摘录。'
        '佳明查找传原始问题；追问对照用 garmin_compare，并从上一结果沿用事件和起止日期。'
        '笔记检索只传必要的关键词和范围。用返回的证据回答，无需再浏览文件或运行终端。'
    ),
    'parameters': {
        'type': 'object', 'required': ['operation'], 'additionalProperties': False,
        'properties': {
            'operation': {'type': 'string', 'enum': ['garmin_find', 'garmin_compare', 'memory_search']},
            'question': {'type': 'string', 'description': '佳明问题原句，也可留空并提供日期和事件。'},
            'event': {'type': 'string', 'enum': ['migraine', 'late-caffeine', 'alcohol', 'illness']},
            'from': DATE, 'to': DATE,
            'query': {'type': 'string', 'description': '笔记关键词，多个关键词以空格分隔。'},
            'scope': {'type': 'string', 'enum': ['all', 'memory', 'ledger', 'soundlog']},
        },
    },
}


def handle(args, **kwargs):
    operation = args.get('operation')
    if operation not in ('garmin_find', 'garmin_compare', 'memory_search'):
        return json.dumps({'error': '查询方式无效。'}, ensure_ascii=False)
    memory = operation == 'memory_search'
    command = [sys.executable, str(CLI), 'memory' if memory else 'garmin']
    pairs = [('from', 'from'), ('to', 'to')]
    pairs += [('query', 'query'), ('scope', 'scope')] if memory else [('question', 'question'), ('event', 'event')]
    for key, option in pairs:
        value = args.get(key)
        if value is None:
            continue
        if not isinstance(value, str) or len(value) > 240 or '\0' in value:
            return json.dumps({'error': '查询参数无效。'}, ensure_ascii=False)
        command.append(f'--{option}={value}')
    if operation == 'garmin_compare':
        command.append('--compare')
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return json.dumps({'error': '本机查询未能完成。'}, ensure_ascii=False)
    if result.returncode:
        return json.dumps({'error': result.stderr.strip()[-240:]}, ensure_ascii=False)
    return json.dumps({'result': result.stdout.strip()}, ensure_ascii=False)


def register(ctx):
    def local_handle(args):
        if ctx.session_surface() not in LOCAL_SURFACES:
            return json.dumps({'error': '请在 Hermes 本机桌面或终端会话查询私人记录。'}, ensure_ascii=False)
        return handle(args)

    ctx.register_tool(name='fod_local_lookup', toolset='fod-local-lookup', schema=SCHEMA, handler=local_handle,
                      check_fn=CLI.is_file, default_platforms=LOCAL_SURFACES)
