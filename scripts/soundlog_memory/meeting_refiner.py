"""On-demand Step-2 meeting-minutes refinement and Markdown export for a single meeting."""
from datetime import datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time
from zoneinfo import ZoneInfo

from . import agent_runner, meeting_minutes
from .evidence import day_bounds
from .library_tools import library
from .store import atomic, write_json
from .work_log import default_folder, default_meeting_minutes_folder

TIMEZONE = ZoneInfo('Asia/Shanghai')
ACTIVITY_ID_RE = re.compile(r'^[a-z][a-z0-9-]{0,63}$')


def _validate_target(date, activity_id):
    day_bounds(date)
    if not isinstance(activity_id, str) or not ACTIVITY_ID_RE.fullmatch(activity_id):
        raise ValueError('会议活动编号无效')


def job_dir(pipeline, date, activity_id):
    _validate_target(date, activity_id)
    folder = (pipeline.home / 'meeting-minutes' / date / activity_id).resolve()
    base = (pipeline.home / 'meeting-minutes').resolve()
    if not folder.is_relative_to(base):
        raise ValueError('会议纪要目录越界')
    return folder


def _pid_alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, PermissionError, OSError):
        return False


def load_refined(pipeline, date, activity_id):
    try:
        path = job_dir(pipeline, date, activity_id) / 'refined.json'
    except ValueError:
        return None
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def _parse_latest_action(log_path):
    if not log_path.is_file():
        return ''
    try:
        lines = log_path.read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return ''
    for line in reversed(lines[-80:]):
        s = line.strip()
        if not s.startswith('{'):
            continue
        try:
            ev = json.loads(s)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        ev_type = ev.get('type')
        if ev_type == 'tool_use':
            name = str(ev.get('name') or '工具')
            inp = ev.get('input') if isinstance(ev.get('input'), dict) else {}
            detail = inp.get('command') or inp.get('path') or inp.get('file_path') or ''
            detail = re.sub(r'\s+', ' ', str(detail)).strip()[:90]
            return f'执行 {name}：{detail}' if detail else f'调用 {name}'
        if ev_type == 'result':
            return '已完成分析，正在校验与写入纪要…'
    return '正在读取逐字稿与同日资料…'


def status_view(pipeline, date, activity_id):
    folder = job_dir(pipeline, date, activity_id)
    status_path = folder / 'status.json'
    refined = load_refined(pipeline, date, activity_id)
    now = datetime.now(TIMEZONE).timestamp()
    if not status_path.is_file():
        return {
            'date': date,
            'activityId': activity_id,
            'state': 'completed' if refined else 'idle',
            'running': False,
            'hasRefined': bool(refined),
            'refinedAt': (refined or {}).get('refinedAt'),
            'elapsedSeconds': None,
            'currentAction': '',
            'error': None,
        }
    try:
        raw = json.loads(status_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raw = {}
    state = raw.get('state') or 'idle'
    running = state == 'running' and _pid_alive(raw.get('pid'))
    if state == 'running' and not running:
        state = 'completed' if refined else 'interrupted'
    started_ts = raw.get('startedTs')
    elapsed = max(0, int(now - started_ts)) if (running and isinstance(started_ts, (int, float))) else raw.get('elapsedSeconds')
    current_action = _parse_latest_action(folder / 'run.log') if running else (raw.get('currentAction') or '')
    return {
        'date': date,
        'activityId': activity_id,
        'title': raw.get('title') or (refined or {}).get('title') or '',
        'engine': raw.get('engine'),
        'state': state,
        'running': running,
        'hasRefined': bool(refined),
        'refinedAt': (refined or {}).get('refinedAt'),
        'elapsedSeconds': elapsed,
        'currentAction': current_action,
        'error': raw.get('error') if state in ('failed', 'interrupted') else None,
    }


def all_statuses(pipeline):
    base = pipeline.home / 'meeting-minutes'
    if not base.is_dir():
        return {}
    result = {}
    for date_dir in sorted(base.iterdir()):
        if not date_dir.is_dir():
            continue
        for act_dir in sorted(date_dir.iterdir()):
            if not act_dir.is_dir():
                continue
            try:
                view = status_view(pipeline, date_dir.name, act_dir.name)
            except ValueError:
                continue
            result[f'{date_dir.name}/{act_dir.name}'] = view
    return result


def _find_meeting_spec(pipeline, date, activity_id):
    from . import product_view
    document = product_view._latest_view(pipeline)
    if document is None:
        raise ValueError('当前尚未发布成果页，请先完成第一步每日发布')
    for item in document.get('spec', {}).get('activities', []):
        if item.get('kind') == 'meeting' and item.get('date') == date and item.get('id') == activity_id:
            return item, document
    raise ValueError(f'未找到 {date} 的会议活动 {activity_id}')


def _parse_iso_local(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
        return dt.replace(tzinfo=None)
    except ValueError:
        return None


def _load_window_utterances(pipeline, date, start_iso, end_iso, *, buffer_minutes=3):
    """Load full raw verbatim utterances from soundlog/sources/YYYY-MM-DD.json within ±buffer_minutes."""
    if pipeline.notes is None or not pipeline.notes.is_dir():
        return {'status': 'unavailable', 'utterances': [], 'utteranceCount': 0}
    src_path = pipeline.notes / 'soundlog' / 'sources' / f'{date}.json'
    if not src_path.is_file():
        return {'status': 'missing', 'path': str(src_path), 'utterances': [], 'utteranceCount': 0}
    start_dt = _parse_iso_local(start_iso)
    end_dt = _parse_iso_local(end_iso)
    if start_dt is None or end_dt is None:
        return {'status': 'unavailable', 'utterances': [], 'utteranceCount': 0}
    win_start = start_dt - timedelta(minutes=buffer_minutes)
    win_end = end_dt + timedelta(minutes=buffer_minutes)
    try:
        raw = json.loads(src_path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        return {'status': 'unreadable', 'error': str(error), 'utterances': [], 'utteranceCount': 0}

    selected = []
    source_files = set()
    for utt in raw.get('utterances', []):
        if not isinstance(utt, dict):
            continue
        u_start = _parse_iso_local(utt.get('start'))
        u_end = _parse_iso_local(utt.get('end')) or u_start
        if u_start is None or u_end is None:
            continue
        if u_end < win_start or u_start > win_end:
            continue
        text = str(utt.get('text') or '').strip()
        if not text:
            continue
        if utt.get('sourceFile'):
            source_files.add(utt['sourceFile'])
        selected.append({
            'id': utt.get('id'),
            'start': utt.get('start'),
            'end': utt.get('end'),
            'sourceFile': utt.get('sourceFile'),
            'speakers': utt.get('speakers') or [],
            'text': text,
        })
    selected.sort(key=lambda x: (x.get('start') or '', x.get('id') or ''))
    return {
        'status': 'loaded',
        'windowStart': win_start.isoformat(timespec='seconds'),
        'windowEnd': win_end.isoformat(timespec='seconds'),
        'bufferMinutes': buffer_minutes,
        'sourceFiles': sorted(source_files),
        'utteranceCount': len(selected),
        'utterances': selected,
    }


def _extract_history_terms(title, summary=''):
    """Extract 2-4 concise topic keywords from a meeting title for cross-day history lookup."""
    stopwords = {'会议', '讨论', '沟通', '同步', '评审', '例会', '专题', '技术', '方案', '问题', '安排', '纪要', '工作', '推进', '研讨', '交流'}
    raw_tokens = re.split(r'[\s、，,。；;：:/\-—（）()《》与及和的]+', f'{title or ""} {summary or ""}')
    terms = []
    for tok in raw_tokens:
        t = tok.strip()
        if len(t) < 2 or t in stopwords:
            continue
        if t not in terms:
            terms.append(t)
        if len(terms) >= 4:
            break
    return terms


def _collect_historical_context(pipeline, date, title, summary='', *, work_log=None, limit=5):
    """Automatically search prior-day recordings, work logs, and notes for meeting continuity."""
    if pipeline.notes is None or not pipeline.notes.is_dir():
        return {'status': 'unavailable', 'terms': [], 'matches': []}
    terms = _extract_history_terms(title, summary)
    if not terms:
        return {'status': 'no_terms', 'terms': [], 'matches': []}
    try:
        from .historical_context import search as search_history
        wl = Path(work_log) if work_log is not None else default_folder()
        try:
            wl.is_dir()
        except OSError:
            wl = pipeline.notes / '_no_work_log'
        result = search_history(pipeline.notes, wl, date, terms, limit=limit)
        matches = []
        for row in (result.get('matches') or [])[:limit]:
            matches.append({
                'date': row.get('date'),
                'source': row.get('source') or row.get('kind'),
                'title': row.get('title') or row.get('file') or Path(row.get('path') or '').name,
                'excerpt': _clip(row.get('excerpt') or row.get('text') or '', 220),
            })
        return {
            'status': 'loaded',
            'terms': terms,
            'matchCount': len(matches),
            'matches': matches,
        }
    except (OSError, ValueError, KeyError, ImportError) as error:
        return {'status': 'partial', 'terms': terms, 'error': str(error), 'matches': []}


def _format_transcript_lines(utterances):
    lines = []
    for u in utterances:
        t = (u.get('start') or '')[11:19] or '--:--:--'
        spk = '、'.join(str(s) for s in (u.get('speakers') or []) if s) or '未识别说话人'
        uid = u.get('id') or ''
        lines.append(f'[{t}] ({uid}) {spk}：{u.get("text", "")}')
    return '\n'.join(lines) + ('\n' if lines else '')


def prepare_context(pipeline, date, activity_id, *, work_log=None):
    """Build a focused single-meeting context packet (full raw transcript window + Step-1 facts + same-day & historical sources)."""
    _validate_target(date, activity_id)
    item, _ = _find_meeting_spec(pipeline, date, activity_id)
    all_facts = {f['id']: f for f in library(pipeline.delivery)}
    meeting_facts = [all_facts[fid] for fid in item.get('factIds', []) if fid in all_facts]
    if not meeting_facts:
        raise ValueError('该会议缺少已交付的逐字稿依据')

    start_iso = min(f['recordedStart'] for f in meeting_facts)
    end_iso = max(f['recordedEnd'] for f in meeting_facts)
    start_time = start_iso[11:16]
    end_time = end_iso[11:16]

    raw_window = _load_window_utterances(pipeline, date, start_iso, end_iso, buffer_minutes=3)
    historical = _collect_historical_context(pipeline, date, item.get('title', ''), item.get('summary', ''), work_log=work_log, limit=5)

    same_day_sources = {'status': 'unavailable'}
    if pipeline.notes is not None and pipeline.notes.is_dir():
        try:
            from soundlog_daily_record import prepare as prepare_daily_sources
            wl = work_log or default_folder()
            raw_sources = prepare_daily_sources(pipeline.notes, wl, date)
            same_day_sources = {
                'status': 'loaded',
                'audio': raw_sources.get('audio'),
                'workLog': {k: v for k, v in (raw_sources.get('workLog') or {}).items() if k in ('state', 'path', 'content')},
                'workLedger': {k: v for k, v in (raw_sources.get('workLedger') or {}).items() if k in ('state', 'path', 'content')},
                'dailySummary': {k: v for k, v in (raw_sources.get('dailySummary') or {}).items() if k in ('state', 'path', 'content')},
                'events': [
                    {k: v for k, v in ev.items() if k in ('state', 'path', 'content')}
                    for ev in raw_sources.get('events', [])
                ],
            }
        except (OSError, ValueError, KeyError, ImportError) as error:
            same_day_sources = {'status': 'partial', 'error': str(error)}

    transcript_facts = []
    for f in sorted(meeting_facts, key=lambda x: (x['recordedStart'], x['id'])):
        transcript_facts.append({
            'id': f['id'],
            'recordedStart': f['recordedStart'],
            'recordedEnd': f['recordedEnd'],
            'summary': f['summary'],
            'selectedCategories': f.get('selectedCategories', []),
            'taskState': f.get('taskState'),
            'dueText': f.get('dueText'),
            'evidence': [
                {
                    'id': e.get('id'),
                    'start': e.get('start'),
                    'end': e.get('end'),
                    'sourceFile': e.get('sourceFile'),
                    'quote': e.get('quote'),
                }
                for e in f.get('evidence', [])
            ],
        })

    context = {
        'date': date,
        'activityId': activity_id,
        'meeting': {
            'id': item['id'],
            'kind': 'meeting',
            'date': date,
            'title': item['title'],
            'summary': item['summary'],
            'timeRange': f'{start_time}—{end_time}',
            'factIds': item['factIds'],
            'step1Minutes': item.get('minutes', []),
            'step1Decisions': item.get('decisions', []),
            'step1Actions': item.get('actions', []),
            'step1OpenItems': item.get('openItems', []),
        },
        'rawTranscriptWindow': raw_window,
        'transcriptFacts': transcript_facts,
        'sameDaySources': same_day_sources,
        'historicalContext': historical,
    }
    return context, all_facts, item


def _cli_command(pipeline, cli, folder):
    executable = agent_runner._executable(cli)
    if not executable:
        raise RuntimeError(f'本机找不到 {agent_runner.AGENTS[cli]} CLI')
    selected = agent_runner.settings(pipeline)
    model = selected['model'] if selected['agent'] == cli else ''
    if cli == 'hermes':
        args = ['chat', '--query-file', '-', '--oneshot', '--ignore-rules',
                '--toolsets', 'terminal,file', '--source', 'tool', '--format', 'stream-json']
    elif cli == 'codex':
        args = ['-a', 'never', 'exec', '--skip-git-repo-check', '--sandbox', 'workspace-write',
                '--add-dir', str(folder), '--json', '--ephemeral']
    else:
        args = ['--print', '--input-format', 'text', '--output-format', 'stream-json', '--verbose',
                '--permission-mode', 'acceptEdits', '--add-dir', str(folder), '--allowedTools',
                'Read', 'Write', 'Bash(python3 skills/meeting-minutes/scripts/meeting_minutes.py *)']
    if model:
        args.extend(['--model', model])
    if cli == 'codex':
        args.append('-')
    return [executable, *args]


def save_refined_output(pipeline, date, activity_id, raw_output, facts, step1_item, *, raw_utterances=None):
    """Validate, serialize, and persist a single refined meeting output and its Markdown."""
    if isinstance(raw_output, dict) and 'activities' in raw_output:
        matches = [a for a in raw_output['activities'] if a.get('kind') == 'meeting']
        if not matches:
            raise ValueError('输出 JSON 中未找到 meeting 活动')
        candidate = matches[0]
    elif isinstance(raw_output, dict):
        candidate = dict(raw_output)
    else:
        raise ValueError('会议纪要输出格式无效')

    candidate.setdefault('id', activity_id)
    candidate['kind'] = 'meeting'
    candidate['date'] = date
    candidate['factIds'] = step1_item['factIds']
    candidate['title'] = (candidate.get('title') or step1_item['title']).strip()
    candidate['summary'] = (candidate.get('summary') or step1_item['summary']).strip()
    if not candidate.get('minutes'):
        candidate['minutes'] = step1_item.get('minutes', [])

    # Enforce strict hard constraints against actual verbatim transcript facts and raw window utterances.
    meeting_minutes.validate_meeting(candidate, facts=facts, raw_utterances=raw_utterances)

    fs = [facts[fid] for fid in candidate['factIds'] if fid in facts]
    start = min(f['recordedStart'] for f in fs)[11:16] if fs else '00:00'
    end = max(f['recordedEnd'] for f in fs)[11:16] if fs else '00:00'
    base = {
        'id': activity_id,
        'kind': 'meeting',
        'title': candidate['title'],
        'summary': candidate['summary'],
        'date': date,
        'time': f'{start}—{end}',
    }
    serialized = meeting_minutes.serialize_meeting(candidate, facts, base)
    serialized['refinedAt'] = datetime.now(TIMEZONE).isoformat()
    serialized['refined'] = True

    folder = job_dir(pipeline, date, activity_id)
    folder.mkdir(parents=True, exist_ok=True)
    md_text = meeting_minutes.render_day_meetings_markdown(date, [serialized])
    write_json(folder / 'refined.json', serialized)
    atomic(folder / 'minutes.md', md_text)
    return serialized, md_text


class _CancelledError(RuntimeError):
    """Internal signal raised when a refinement job was manually cancelled."""


def _is_cancelled(status_path):
    if not status_path.is_file():
        return False
    try:
        raw = json.loads(status_path.read_text(encoding='utf-8'))
        return raw.get('state') == 'cancelled'
    except (OSError, ValueError):
        return False


def _append_log_event(log_path, payload):
    try:
        with os.fdopen(os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600),
                       'a', encoding='utf-8') as log:
            log.write(json.dumps(payload, ensure_ascii=False) + '\n')
    except OSError:
        pass


def _run_cli_attempt(command, cwd, prompt, log_path, status_path, status_base, *, append_log=False):
    flags = os.O_WRONLY | os.O_CREAT | (os.O_APPEND if append_log else os.O_TRUNC)
    with os.fdopen(os.open(log_path, flags, 0o600), 'a' if append_log else 'w', encoding='utf-8') as log:
        proc = subprocess.Popen(
            command, cwd=cwd, stdin=subprocess.PIPE,
            stdout=log, stderr=subprocess.STDOUT, text=True,
        )
        write_json(status_path, {
            **status_base,
            'state': 'running',
            'pid': proc.pid,
            'updatedAt': datetime.now(TIMEZONE).isoformat(),
        })
        try:
            proc.communicate(prompt, timeout=1800)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise RuntimeError('会议纪要梳理超时（超过 30 分钟）')
        return proc.returncode


def cancel_refine(pipeline, date, activity_id):
    """Gracefully terminate a running Step-2 meeting refinement job (SIGTERM -> SIGKILL)."""
    folder = job_dir(pipeline, date, activity_id)
    status_path = folder / 'status.json'
    log_path = folder / 'run.log'
    if not status_path.is_file():
        return {'ok': True, 'cancelled': False, 'message': '当前没有正在运行的梳理任务', 'status': status_view(pipeline, date, activity_id)}
    try:
        raw = json.loads(status_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        raw = {}
    pid = raw.get('pid')
    was_running = raw.get('state') == 'running' and _pid_alive(pid)
    if not was_running and raw.get('state') != 'running':
        return {'ok': True, 'cancelled': False, 'message': '当前没有正在运行的梳理任务', 'status': status_view(pipeline, date, activity_id)}

    now = datetime.now(TIMEZONE)
    started_ts = raw.get('startedTs')
    elapsed = max(0, int(now.timestamp() - started_ts)) if isinstance(started_ts, (int, float)) else raw.get('elapsedSeconds')
    write_json(status_path, {
        'state': 'cancelled',
        'date': date,
        'activityId': activity_id,
        'title': raw.get('title') or activity_id,
        'engine': raw.get('engine'),
        'elapsedSeconds': elapsed,
        'currentAction': '已手动中止本次会议纪要梳理',
        'updatedAt': now.isoformat(),
    })

    if was_running and isinstance(pid, int) and pid > 0:
        try:
            os.kill(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            pass
        for _ in range(20):
            if not _pid_alive(pid):
                break
            time.sleep(0.1)
        if _pid_alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass

    _append_log_event(log_path, {
        'type': 'result',
        'timestamp': now.isoformat(),
        'exit_code': 1,
        'text': '用户已手动中止本次会议纪要梳理',
    })
    return {'ok': True, 'cancelled': True, 'status': status_view(pipeline, date, activity_id)}


def refine_sync(pipeline, date, activity_id, *, cli=None, work_log=None):
    """Run Step-2 meeting-minutes skill refinement synchronously for one specific meeting."""
    folder = job_dir(pipeline, date, activity_id)
    folder.mkdir(parents=True, exist_ok=True)
    context, all_facts, step1_item = prepare_context(pipeline, date, activity_id, work_log=work_log)
    context_path = folder / 'context.json'
    transcript_path = folder / 'transcript.txt'
    output_path = folder / 'output.json'
    log_path = folder / 'run.log'
    status_path = folder / 'status.json'
    write_json(context_path, context)
    raw_utterances = (context.get('rawTranscriptWindow') or {}).get('utterances') or []
    if raw_utterances:
        atomic(transcript_path, _format_transcript_lines(raw_utterances))
    else:
        transcript_path.unlink(missing_ok=True)
    output_path.unlink(missing_ok=True)

    selected = agent_runner.settings(pipeline)
    engine = cli or selected.get('agent') or 'hermes'
    started_ts = datetime.now(TIMEZONE).timestamp()
    status_base = {
        'date': date,
        'activityId': activity_id,
        'title': step1_item['title'],
        'engine': engine,
        'startedTs': started_ts,
    }
    write_json(status_path, {
        **status_base,
        'state': 'running',
        'pid': os.getpid(),
        'updatedAt': datetime.now(TIMEZONE).isoformat(),
    })

    transcript_hint = f'\n完整时间窗原始逐字稿（前后各含 3 分钟缓冲）：{transcript_path}' if raw_utterances else ''
    prompt = f"""请按项目通用技能 skills/meeting-minutes/SKILL.md，为单场会议执行第二步深度纪要梳理。
工作目录：{pipeline.root}
输入上下文文件：{context_path}{transcript_hint}
输出 JSON 文件：{output_path}

要求：
1. 先完整阅读 skills/meeting-minutes/SKILL.md 与 {context_path}（包含本场会议的完整时间窗原始逐字稿 rawTranscriptWindow、第一步事实切片 transcriptFacts、同日资料 sameDaySources 及跨天历史线索 historicalContext）。若存在 {transcript_path}，可优先通读该纯文本逐字稿以把握完整上下文。
2. 严守技能中的 7 条硬约束：仅逐字稿正文算原话、不编造姓名/时限/数字、术语统一称「逐字稿」、来源单设列、无执行人写「未指定」、无时限写「未明确」、对外动作仅列建议、keyQuotes 最多 5 条且必须为 transcriptFacts[].evidence[].quote 或 rawTranscriptWindow.utterances[].text 中的逐字子串。
3. 将结果写成单个 JSON 对象保存到 {output_path}，字段包含：
   id ("{activity_id}"), kind ("meeting"), date ("{date}"), title, summary (≤100字单句), factIds (沿用输入),
   meta (topic, meetingTime, participants, dataSource, coverageStatus, visibleRange, missingRanges, purpose),
   topics ([{{topic, decision, disagreement, evidence, source, factIds}}]),
   actions ([{{text, owner, due, evidence, source, status, factIds}}]),
   keyQuotes ([{{time, speaker, quote, factId, note}}]),
   risks ([{{item, reason, suggestion, factIds}}]),
   sourceNotes ([{{source, status, coverage, trustLevel}}])。
4. 写完后运行校验命令确认通过：
   python3 skills/meeting-minutes/scripts/meeting_minutes.py validate --spec "{output_path}"
5. 禁止修改项目源码、禁止修改外部笔记、禁止对外发送任何消息。完成后简短回报即可。"""

    def _load_and_save():
        if not output_path.is_file():
            raise ValueError('分析引擎未生成 output.json')
        raw_output = json.loads(output_path.read_text(encoding='utf-8'))
        return save_refined_output(
            pipeline, date, activity_id, raw_output, all_facts, step1_item,
            raw_utterances=raw_utterances,
        )

    try:
        command = _cli_command(pipeline, engine, folder)
        rc = _run_cli_attempt(command, pipeline.root, prompt, log_path, status_path, status_base, append_log=False)
        if _is_cancelled(status_path):
            raise _CancelledError('已手动中止')
        if rc != 0:
            raise RuntimeError(f'{engine} 执行异常退出（exit {rc}）')

        try:
            serialized, _ = _load_and_save()
        except (ValueError, KeyError, TypeError) as first_err:
            if _is_cancelled(status_path):
                raise _CancelledError('已手动中止')
            _append_log_event(log_path, {
                'type': 'tool_result',
                'timestamp': datetime.now(TIMEZONE).isoformat(),
                'is_error': True,
                'output': f'首次输出校验未通过（{first_err}），自动启动第 2 次修正…',
            })
            repair_prompt = f"""你刚才生成的会议纪要输出文件 {output_path} 未通过严格校验，错误信息如下：
{first_err}

请立刻检查 {output_path} 与输入上下文 {context_path}，仅针对上述校验错误修复 {output_path}（确保 JSON 合法、严守 7 条硬约束、keyQuotes 为逐字稿原话逐字子串），然后运行：
python3 skills/meeting-minutes/scripts/meeting_minutes.py validate --spec "{output_path}"
确认校验通过后再结束。禁止修改项目源码或外部笔记。"""
            rc2 = _run_cli_attempt(command, pipeline.root, repair_prompt, log_path, status_path, status_base, append_log=True)
            if _is_cancelled(status_path):
                raise _CancelledError('已手动中止')
            if rc2 != 0:
                raise RuntimeError(f'自动修正失败（{engine} exit {rc2}；首次校验错误：{first_err}）')
            serialized, _ = _load_and_save()

        elapsed = max(0, int(datetime.now(TIMEZONE).timestamp() - started_ts))
        write_json(status_path, {
            'state': 'completed',
            'date': date,
            'activityId': activity_id,
            'title': serialized['title'],
            'engine': engine,
            'elapsedSeconds': elapsed,
            'updatedAt': datetime.now(TIMEZONE).isoformat(),
        })
        return serialized
    except _CancelledError:
        return None
    except Exception as error:
        if _is_cancelled(status_path):
            return None
        elapsed = max(0, int(datetime.now(TIMEZONE).timestamp() - started_ts))
        write_json(status_path, {
            'state': 'failed',
            'date': date,
            'activityId': activity_id,
            'title': step1_item['title'],
            'engine': engine,
            'elapsedSeconds': elapsed,
            'error': str(error),
            'updatedAt': datetime.now(TIMEZONE).isoformat(),
        })
        raise


def _safe_filename(date, title, activity_id):
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]+', '-', (title or '').strip())
    cleaned = re.sub(r'\s+', '_', cleaned).strip('-_.')[:48]
    stem = f'{date}-{cleaned}' if cleaned else f'{date}-{activity_id}'
    return stem + '.md'


def _conflict_filename(target_dir, base_filename):
    stem = Path(base_filename).stem
    stamp = datetime.now(TIMEZONE).strftime('%Y%m%d-%H%M')
    candidate = f'{stem}-v{stamp}.md'
    idx = 2
    while (target_dir / candidate).exists():
        candidate = f'{stem}-v{stamp}-{idx}.md'
        idx += 1
    return candidate


def export_markdown_result(pipeline, date, activity_id, *, save_copy=True, export_dir=None, force_overwrite=False):
    """Render Markdown (with frontmatter) and optionally save with manual-edit overwrite protection."""
    _validate_target(date, activity_id)
    folder = job_dir(pipeline, date, activity_id)
    refined = load_refined(pipeline, date, activity_id)
    if refined:
        md_text = meeting_minutes.render_day_meetings_markdown(date, [refined])
        title = refined.get('title') or activity_id
        folder.mkdir(parents=True, exist_ok=True)
        atomic(folder / 'minutes.md', md_text)
    else:
        from . import product_view
        data = product_view.results(pipeline)
        match = next(
            (a for a in data['activities'] if a.get('kind') == 'meeting' and a.get('date') == date and a.get('id') == activity_id),
            None,
        )
        if not match or not match.get('structured'):
            raise ValueError('该会议尚未执行第二步「梳理纪要」，请先梳理后再导出')
        md_text = meeting_minutes.render_day_meetings_markdown(date, [match])
        title = match.get('title') or activity_id

    filename = _safe_filename(date, title, activity_id)
    saved_path = None
    conflict_preserved = False
    if save_copy:
        target_dir = Path(export_dir).expanduser().resolve() if export_dir is not None else default_meeting_minutes_folder()
        target_dir.mkdir(parents=True, exist_ok=True)
        dest = target_dir / filename
        new_hash = hashlib.sha256(md_text.encode('utf-8')).hexdigest()
        meta_path = folder / 'export_meta.json'
        last_hash = None
        if meta_path.is_file():
            try:
                last_hash = json.loads(meta_path.read_text(encoding='utf-8')).get('lastExportHash')
            except (OSError, ValueError):
                last_hash = None
        if dest.is_file() and not force_overwrite:
            existing_hash = hashlib.sha256(dest.read_bytes()).hexdigest()
            if existing_hash != new_hash and existing_hash != last_hash:
                filename = _conflict_filename(target_dir, filename)
                dest = target_dir / filename
                conflict_preserved = True
        atomic(dest, md_text)
        saved_path = str(dest)
        folder.mkdir(parents=True, exist_ok=True)
        write_json(meta_path, {
            'lastExportHash': new_hash,
            'lastFilename': filename,
            'lastPath': saved_path,
            'conflictPreserved': conflict_preserved,
            'exportedAt': datetime.now(TIMEZONE).isoformat(),
        })
    return {
        'filename': filename,
        'markdown': md_text,
        'savedPath': saved_path,
        'conflictPreserved': conflict_preserved,
    }


def export_markdown(pipeline, date, activity_id, *, save_copy=True, export_dir=None, force_overwrite=False):
    """Return (filename, markdown_text, saved_path) for a refined or structured meeting."""
    res = export_markdown_result(
        pipeline, date, activity_id,
        save_copy=save_copy, export_dir=export_dir, force_overwrite=force_overwrite,
    )
    return res['filename'], res['markdown'], res['savedPath']


_MM_STAGE_ORDER = {'idle': 0, 'prepare': 1, 'analyze': 2, 'validate': 3, 'save': 4, 'done': 5}
_MM_STAGE_LABELS = {
    'idle': '等待开始',
    'prepare': '准备素材',
    'analyze': '研读分析',
    'validate': '生成校验',
    'save': '落盘完成',
    'done': '梳理完成',
}


def _clip(text, limit=150):
    text = re.sub(r'\s+', ' ', str(text or '')).strip()
    return text if len(text) <= limit else text[:limit - 1] + '…'


def _format_ts(ts_seconds):
    if not ts_seconds:
        return ''
    try:
        return datetime.fromtimestamp(ts_seconds, TIMEZONE).strftime('%H:%M:%S')
    except (OSError, ValueError, OverflowError):
        return ''


def _event_ts(event):
    raw = event.get('timestamp')
    if isinstance(raw, (int, float)):
        return raw / 1000.0 if raw > 1e12 else float(raw)
    if isinstance(raw, str):
        try:
            return datetime.fromisoformat(raw.replace('Z', '+00:00')).timestamp()
        except ValueError:
            return None
    return None


def _mm_summarize_tool(name, payload):
    payload = payload if isinstance(payload, dict) else {}
    lower = str(name or '').lower()
    if lower in ('terminal', 'bash', 'run_command', 'shell'):
        cmd = _clip(payload.get('command') or payload.get('cmd') or '', 150)
        stage = 'validate' if 'meeting_minutes.py' in cmd or 'validate' in cmd else None
        return 'cmd', '终端命令', cmd or lower, stage, True
    if lower in ('read_file', 'view_file', 'read'):
        path = _clip(payload.get('path') or payload.get('file_path') or '', 140)
        stage = 'analyze' if ('context.json' in path or 'SKILL.md' in path) else None
        return 'read', '读取文件', path or lower, stage, 'SKILL.md' in path or 'context.json' in path
    if lower in ('write_file', 'edit_file', 'replace_file_content', 'write', 'edit'):
        path = _clip(payload.get('path') or payload.get('file_path') or '', 140)
        stage = 'validate' if 'output.json' in path else 'analyze'
        return 'write', '写入文件', path or lower, stage, True
    if lower in ('search_files', 'grep', 'glob', 'find_files'):
        target = _clip(payload.get('pattern') or payload.get('query') or payload.get('path') or '', 120)
        return 'search', '检索资料', target or lower, None, False
    detail = _clip(next((v for v in payload.values() if isinstance(v, str) and v.strip()), name), 120)
    return 'tool', str(name or '工具'), detail, None, False


def _recent_jobs(pipeline, limit=8):
    base = pipeline.home / 'meeting-minutes'
    if not base.is_dir():
        return []
    candidates = []
    for date_dir in base.iterdir():
        if not date_dir.is_dir():
            continue
        for act_dir in date_dir.iterdir():
            if not act_dir.is_dir():
                continue
            status_path = act_dir / 'status.json'
            refined_path = act_dir / 'refined.json'
            if not status_path.is_file() and not refined_path.is_file():
                continue
            try:
                view = status_view(pipeline, date_dir.name, act_dir.name)
            except ValueError:
                continue
            mtime = max(
                status_path.stat().st_mtime if status_path.is_file() else 0,
                refined_path.stat().st_mtime if refined_path.is_file() else 0,
            )
            candidates.append((view.get('running', False), mtime, view))
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [
        {
            'date': v['date'],
            'activityId': v['activityId'],
            'title': v.get('title') or v['activityId'],
            'state': v['state'],
            'running': v['running'],
        }
        for _, _, v in candidates[:limit]
    ]


def live_progress(pipeline, date=None, activity_id=None, *, limit=60):
    """Return structured live progress & terminal log events for Step-2 meeting refinement."""
    now = datetime.now(TIMEZONE).timestamp()
    recent = _recent_jobs(pipeline)

    if not (date and activity_id):
        if recent:
            date = recent[0]['date']
            activity_id = recent[0]['activityId']
        else:
            return {
                'running': False,
                'date': None,
                'activityId': None,
                'title': '',
                'state': 'idle',
                'engine': None,
                'pid': None,
                'stage': 'idle',
                'stageIndex': 0,
                'stageLabel': '等待开始',
                'health': 'idle',
                'healthLabel': '空闲',
                'startedAt': '',
                'lastActivityAt': '',
                'elapsedSeconds': None,
                'idleSeconds': None,
                'logBytes': 0,
                'toolCalls': 0,
                'errorCount': 0,
                'currentAction': '尚未执行单场会议深度梳理，可在「会议纪要」页点击任一会议的「梳理纪要」。',
                'error': None,
                'updatedAt': None,
                'events': [],
                'recentJobs': [],
            }

    folder = job_dir(pipeline, date, activity_id)
    status_path = folder / 'status.json'
    log_path = folder / 'run.log'
    refined = load_refined(pipeline, date, activity_id)
    raw = {}
    if status_path.is_file():
        try:
            raw = json.loads(status_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            raw = {}

    state = raw.get('state') or ('completed' if refined else 'idle')
    pid = raw.get('pid')
    running = state == 'running' and _pid_alive(pid)
    if state == 'running' and not running:
        state = 'completed' if refined else 'interrupted'

    events = []
    pending_calls = {}
    stage = 'prepare' if running else ('done' if state == 'completed' else 'idle')
    tool_calls = 0
    error_count = 0
    first_ts = raw.get('startedTs') if isinstance(raw.get('startedTs'), (int, float)) else None
    last_ts = None
    log_bytes = 0
    summary_text = ''

    def advance(next_stage):
        nonlocal stage
        if next_stage and _MM_STAGE_ORDER.get(next_stage, 0) > _MM_STAGE_ORDER.get(stage, 0):
            stage = next_stage

    if (folder / 'context.json').is_file() and state != 'idle':
        advance('prepare')

    if log_path.is_file():
        try:
            stat = log_path.stat()
            log_bytes = stat.st_size
            last_ts = stat.st_mtime
            raw_lines = log_path.read_text(encoding='utf-8', errors='replace').splitlines()
        except OSError:
            raw_lines = []
        for idx, line in enumerate(raw_lines):
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith('{'):
                try:
                    ev = json.loads(stripped)
                except ValueError:
                    continue
                if not isinstance(ev, dict):
                    continue
                ts = _event_ts(ev)
                if ts:
                    first_ts = ts if first_ts is None else min(first_ts, ts)
                    last_ts = max(last_ts or 0, ts)
                ev_type = ev.get('type')
                if ev_type == 'system' and ev.get('subtype') == 'init':
                    events.append({'id': idx, 'time': _format_ts(ts), 'kind': 'system',
                                   'label': '启动梳理', 'detail': '单场会议深度梳理引擎已启动',
                                   'key': True, 'isError': False})
                    advance('prepare')
                elif ev_type == 'tool_use':
                    tool_calls += 1
                    kind, label, detail, next_stage, is_key = _mm_summarize_tool(ev.get('name'), ev.get('input'))
                    advance(next_stage or 'analyze')
                    call_id = ev.get('tool_call_id') or ev.get('id') or f'call-{idx}'
                    row = {'id': idx, 'time': _format_ts(ts), 'kind': kind, 'label': label,
                           'detail': detail, 'key': is_key, 'isError': False, 'pending': True}
                    pending_calls[call_id] = row
                    events.append(row)
                elif ev_type == 'tool_result':
                    call_id = ev.get('tool_call_id') or ev.get('id')
                    is_err = bool(ev.get('is_error'))
                    if is_err:
                        error_count += 1
                    dur = ev.get('duration_ms')
                    row = pending_calls.pop(call_id, None)
                    if row is not None:
                        row['pending'] = False
                        if isinstance(dur, (int, float)):
                            row['durationMs'] = int(dur)
                        if is_err:
                            row['isError'] = True
                            row['key'] = True
                    elif is_err:
                        events.append({'id': idx, 'time': _format_ts(ts), 'kind': 'error',
                                       'label': '执行报错', 'detail': _clip(ev.get('output'), 140),
                                       'key': True, 'isError': True})
                elif ev_type == 'item.completed':
                    item = ev.get('item', {})
                    if isinstance(item, dict) and item.get('type') == 'agent_message':
                        summary_text = _clip(item.get('text'), 180)
                        events.append({'id': idx, 'time': _format_ts(ts), 'kind': 'summary',
                                       'label': '梳理摘要', 'detail': summary_text, 'key': True, 'isError': False})
                elif ev_type == 'result':
                    summary_text = _clip(ev.get('text') or ev.get('result'), 180)
                    is_err = bool(ev.get('exit_code'))
                    if is_err:
                        error_count += 1
                    else:
                        advance('save')
                    events.append({'id': idx, 'time': _format_ts(ts), 'kind': 'error' if is_err else 'result',
                                   'label': '梳理异常' if is_err else '模型完成',
                                   'detail': summary_text or '分析进程已返回结果', 'key': True, 'isError': is_err})
            elif stripped.startswith(('Traceback', 'Error:', 'ValueError:', 'RuntimeError:')):
                error_count += 1
                events.append({'id': idx, 'time': '', 'kind': 'error', 'label': '错误日志',
                               'detail': _clip(stripped, 140), 'key': True, 'isError': True})

    if not running:
        for row in pending_calls.values():
            row['pending'] = False
    if state == 'completed':
        advance('done')

    if running:
        elapsed_seconds = max(0, int(now - first_ts)) if first_ts else 0
        idle_seconds = max(0, int(now - last_ts)) if last_ts else elapsed_seconds
        if idle_seconds >= 240:
            health = 'stalled'
            health_label = '疑似卡住'
        elif idle_seconds >= 90:
            health = 'thinking'
            health_label = '等待响应'
        else:
            health = 'active'
            health_label = '正常执行'
    else:
        elapsed_seconds = raw.get('elapsedSeconds')
        if elapsed_seconds is None and first_ts and last_ts and last_ts >= first_ts:
            elapsed_seconds = max(0, int(last_ts - first_ts))
        idle_seconds = max(0, int(now - last_ts)) if last_ts else None
        if state == 'completed':
            health = 'completed'
            health_label = '已完成'
        elif state == 'cancelled':
            health = 'idle'
            health_label = '已中止'
        elif state in ('failed', 'interrupted'):
            health = 'failed'
            health_label = '梳理异常' if state == 'failed' else '上次中断'
        else:
            health = 'idle'
            health_label = '空闲'

    current_action = ''
    if running:
        active_pending = list(pending_calls.values())
        if active_pending:
            cur = active_pending[-1]
            current_action = f"{cur['label']}：{cur['detail']}"
        elif events:
            cur = events[-1]
            current_action = f"最近完成 {cur['label']}：{cur['detail']}"
        else:
            current_action = '正在准备逐字稿上下文与同日资料…'
    elif state == 'cancelled':
        current_action = raw.get('currentAction') or '已手动中止本次会议纪要梳理，可随时重新梳理。'
    elif raw.get('error'):
        current_action = _clip(raw['error'], 160)
    elif summary_text:
        current_action = summary_text
    elif state == 'completed':
        current_action = '已完成六段式纪要校验与落盘，可直接展示或导出 .md。'

    return {
        'running': running,
        'date': date,
        'activityId': activity_id,
        'title': raw.get('title') or (refined or {}).get('title') or activity_id,
        'state': state,
        'engine': raw.get('engine'),
        'pid': pid if running else None,
        'stage': stage,
        'stageIndex': min(4, _MM_STAGE_ORDER.get(stage, 0)),
        'stageLabel': _MM_STAGE_LABELS.get(stage, '等待开始'),
        'health': health,
        'healthLabel': health_label,
        'startedAt': _format_ts(first_ts),
        'lastActivityAt': _format_ts(last_ts),
        'elapsedSeconds': elapsed_seconds,
        'idleSeconds': idle_seconds,
        'logBytes': log_bytes,
        'toolCalls': tool_calls,
        'errorCount': error_count,
        'currentAction': current_action,
        'error': raw.get('error') if state in ('failed', 'interrupted') else None,
        'updatedAt': raw.get('updatedAt') or (refined or {}).get('refinedAt'),
        'events': events[-limit:],
        'recentJobs': recent,
    }
