"""Structured meeting-minutes validation and 6-section Markdown renderer for Soundlog.

Adapted for Soundlog's local multi-source pipeline (recording transcript + work log +
work ledger/daily summary + long-term events + history checks), with backward
compatibility for legacy meeting activities.
"""
import re

COVERAGE_STATUSES = {'完整', '部分覆盖', '存在缺口', '待补录'}
ACTION_STATUSES = {'已明确', '待确认'}
PURPOSES = {'决策存档', '周报', '课堂笔记', '合规评审'}
STRUCTURED_KEYS = ('meta', 'topics', 'keyQuotes', 'risks', 'sourceNotes')
SECRET_PATTERN = re.compile(
    r'(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{20,}|'
    r'(?:api[_-]?key|access[_-]?token|secret[_-]?key|password)\s*[:=]\s*\S{6,})',
    re.I,
)


def is_structured(item):
    """Return True if a meeting activity uses the structured 6-section schema."""
    if any(item.get(key) for key in STRUCTURED_KEYS):
        return True
    return any(
        any(row.get(k) for k in ('status', 'evidence', 'source'))
        for row in item.get('actions', [])
    )


def _check_no_secrets(value):
    if isinstance(value, str):
        if SECRET_PATTERN.search(value):
            raise ValueError('会议纪要内容不得包含 token、密码或凭据')
    elif isinstance(value, list):
        for entry in value:
            _check_no_secrets(entry)
    elif isinstance(value, dict):
        for entry in value.values():
            _check_no_secrets(entry)


def _as_str_list(value, field_name):
    if value is None:
        return []
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, list) and all(isinstance(x, str) for x in value):
        return [x.strip() for x in value if x.strip()]
    raise ValueError(f'{field_name} 必须为字符串或字符串数组')


def _clean_text(value, default=''):
    return value.strip() if isinstance(value, str) and value.strip() else default


def _fact_quotes(fact):
    return [e.get('quote', '') for e in fact.get('evidence', []) if isinstance(e, dict) and e.get('quote')]


def validate_meeting(item, facts=None, raw_utterances=None):
    """Validate structured meeting fields against Soundlog hard constraints.

    When `facts` or `raw_utterances` is provided, verifies `factIds` scope
    and verbatim transcript substring integrity for `keyQuotes`.
    """
    if item.get('kind') != 'meeting' or not is_structured(item):
        return
    _check_no_secrets(item)
    allowed_ids = set(item.get('factIds', []))
    raw_texts = [
        u.get('text', '') for u in (raw_utterances or [])
        if isinstance(u, dict) and isinstance(u.get('text'), str) and u.get('text')
    ]
    raw_by_id = {
        u['id']: u.get('text', '') for u in (raw_utterances or [])
        if isinstance(u, dict) and u.get('id') and isinstance(u.get('text'), str)
    }

    meta = item.get('meta') or {}
    if not isinstance(meta, dict):
        raise ValueError('会议 meta 必须为对象')
    coverage = meta.get('coverageStatus')
    if coverage is not None and coverage not in COVERAGE_STATUSES:
        raise ValueError('会议覆盖状态须为：完整、部分覆盖、存在缺口或待补录')
    purpose = meta.get('purpose')
    if purpose is not None and purpose not in PURPOSES:
        raise ValueError('会议输出用途无效')
    _as_str_list(meta.get('participants'), 'participants')
    _as_str_list(meta.get('missingRanges'), 'missingRanges')

    topics = item.get('topics', [])
    if not isinstance(topics, list):
        raise ValueError('会议 topics 必须为数组')
    for row in topics:
        if not isinstance(row, dict) or not _clean_text(row.get('topic')):
            raise ValueError('议题条目缺少议题名称')
        if not _clean_text(row.get('decision')) and not _clean_text(row.get('disagreement')):
            raise ValueError('议题条目须至少包含结论/决议或分歧/未决')
        fids = row.get('factIds') or []
        if not isinstance(fids, list):
            raise ValueError('议题 factIds 必须为数组')
        if fids and allowed_ids and not set(fids) <= allowed_ids:
            raise ValueError('议题依据超出活动范围')
        if not fids and not _clean_text(row.get('source')) and not _clean_text(row.get('evidence')):
            raise ValueError('议题条目必须提供逐字稿依据或注明辅助文字来源')

    for row in item.get('actions', []):
        status = row.get('status')
        if status is not None and status not in ACTION_STATUSES:
            raise ValueError('待办状态仅允许「已明确」或「待确认」')

    quotes = item.get('keyQuotes', [])
    if not isinstance(quotes, list):
        raise ValueError('关键原话 keyQuotes 必须为数组')
    if len(quotes) > 5:
        raise ValueError('关键原话最多保留 5 条')
    for row in quotes:
        if not isinstance(row, dict) or not _clean_text(row.get('quote')):
            raise ValueError('关键原话条目缺少原话正文')
        fid = row.get('factId')
        uid = row.get('utteranceId')
        if facts is not None or raw_utterances is not None:
            quote_text = row['quote'].strip()
            matched_fact = bool(
                facts is not None and fid and fid in allowed_ids and fid in facts
                and any(quote_text in raw for raw in _fact_quotes(facts[fid]))
            )
            matched_raw = False
            if raw_utterances:
                if uid and uid in raw_by_id:
                    matched_raw = quote_text in raw_by_id[uid]
                elif fid and fid in raw_by_id:
                    matched_raw = quote_text in raw_by_id[fid]
                else:
                    matched_raw = any(quote_text in raw for raw in raw_texts)
            if not matched_fact and not matched_raw:
                if facts is not None and (not fid or fid not in allowed_ids or fid not in facts) and not raw_utterances:
                    raise ValueError('关键原话必须绑定活动范围内的逐字稿条目')
                raise ValueError('关键原话必须为逐字稿原话的逐字子串，禁止用加工文本冒充')

    risks = item.get('risks', [])
    if not isinstance(risks, list):
        raise ValueError('待确认与风险 risks 必须为数组')
    for row in risks:
        if not isinstance(row, dict) or not _clean_text(row.get('item')) or not _clean_text(row.get('reason')):
            raise ValueError('待确认与风险条目须包含事项与原因')
        fids = row.get('factIds') or []
        if fids and allowed_ids and not set(fids) <= allowed_ids:
            raise ValueError('风险条目依据超出活动范围')

    source_notes = item.get('sourceNotes', [])
    if not isinstance(source_notes, list):
        raise ValueError('来源说明 sourceNotes 必须为数组')
    for row in source_notes:
        if not isinstance(row, dict) or not _clean_text(row.get('source')):
            raise ValueError('来源说明条目缺少来源名称')


def serialize_meeting(item, facts, clean):
    """Attach allowlisted structured meeting fields to the public API activity dict."""
    if item.get('kind') != 'meeting' or not is_structured(item):
        return clean

    meta = item.get('meta') or {}
    participants = _as_str_list(meta.get('participants'), 'participants')
    missing_ranges = _as_str_list(meta.get('missingRanges'), 'missingRanges')
    clean['structured'] = True
    clean['meta'] = {
        'topic': _clean_text(meta.get('topic'), item['title']),
        'meetingTime': _clean_text(meta.get('meetingTime'), f"{item['date']} {clean['time']}"),
        'participants': participants,
        'dataSource': _clean_text(meta.get('dataSource'), '录音逐字稿'),
        'coverageStatus': _clean_text(meta.get('coverageStatus'), '完整'),
        'visibleRange': _clean_text(meta.get('visibleRange'), clean['time']),
        'missingRanges': missing_ranges,
        'purpose': _clean_text(meta.get('purpose'), '决策存档'),
    }

    topics_out = []
    for row in item.get('topics', []):
        ev = _clean_text(row.get('evidence'))
        if not ev and row.get('factIds') and facts:
            times = sorted({facts[fid]['recordedStart'][11:16] for fid in row['factIds'] if fid in facts})
            ev = '、'.join(times)
        entry = {
            'topic': _clean_text(row.get('topic')),
            'decision': _clean_text(row.get('decision'), '未形成明确决议'),
            'disagreement': _clean_text(row.get('disagreement'), '无'),
            'evidence': ev or '未注明',
        }
        if _clean_text(row.get('source')):
            entry['source'] = _clean_text(row.get('source'))
        topics_out.append(entry)
    clean['topics'] = topics_out

    actions_out = []
    for row in item.get('actions', []):
        ev = _clean_text(row.get('evidence'))
        if not ev and row.get('factIds') and facts:
            times = sorted({facts[fid]['recordedStart'][11:16] for fid in row['factIds'] if fid in facts})
            ev = '、'.join(times)
        entry = {
            'text': _clean_text(row.get('text')),
            'owner': _clean_text(row.get('owner'), '未指定'),
            'due': _clean_text(row.get('due'), '未明确'),
            'evidence': ev or '未注明',
            'status': _clean_text(row.get('status'), '待确认'),
        }
        if _clean_text(row.get('source')):
            entry['source'] = _clean_text(row.get('source'))
        actions_out.append(entry)
    clean['actions'] = actions_out

    quotes_out = []
    for row in item.get('keyQuotes', [])[:5]:
        t = _clean_text(row.get('time'))
        fid = row.get('factId')
        if not t and fid and facts and fid in facts:
            t = facts[fid]['recordedStart'][11:16]
        entry = {
            'time': t or clean['time'][:5],
            'speaker': _clean_text(row.get('speaker'), '未识别说话人'),
            'quote': _clean_text(row.get('quote')),
        }
        if _clean_text(row.get('note')):
            entry['note'] = _clean_text(row.get('note'))
        quotes_out.append(entry)
    clean['keyQuotes'] = quotes_out

    clean['risks'] = [
        {
            'item': _clean_text(row.get('item')),
            'reason': _clean_text(row.get('reason')),
            'suggestion': _clean_text(row.get('suggestion'), '待相关人员核实确认'),
        }
        for row in item.get('risks', [])
    ]

    clean['sourceNotes'] = [
        {
            'source': _clean_text(row.get('source')),
            'status': _clean_text(row.get('status'), '已使用'),
            'coverage': _clean_text(row.get('coverage'), '—'),
            'trustLevel': _clean_text(row.get('trustLevel'), '—'),
        }
        for row in item.get('sourceNotes', [])
    ]
    return clean


def _md_cell(text):
    return str(text or '—').replace('|', '｜').replace('\n', ' ').strip() or '—'


def render_meeting_markdown(activity):
    """Render one serialized structured meeting dict into the canonical 6-section Markdown."""
    meta = activity.get('meta') or {}
    lines = [f"## {activity['title']}", '']
    coverage_status = meta.get('coverageStatus') or '完整'
    if coverage_status != '完整':
        missing = '、'.join(meta.get('missingRanges') or [])
        suffix = f"（缺失/存疑时段：{missing}）" if missing else ''
        lines += [f"> **覆盖范围提示**：本场纪要状态为「{coverage_status}」，以下内容仅基于已获取部分{suffix}。", '']

    lines += ['### 一、概览', '', activity.get('summary', '').strip(), '']
    participants = '、'.join(meta.get('participants') or []) or '未明确提及'
    lines += [
        '| 主题 | 录音时段 | 提及人员 | 资料来源 | 录音覆盖范围 |',
        '| :--- | :--- | :--- | :--- | :--- |',
        f"| {_md_cell(meta.get('topic') or activity['title'])} "
        f"| {_md_cell(meta.get('meetingTime') or activity.get('time'))} "
        f"| {_md_cell(participants)} "
        f"| {_md_cell(meta.get('dataSource') or '录音逐字稿')} "
        f"| {_md_cell(meta.get('visibleRange') or activity.get('time'))}（{coverage_status}） |",
        '',
    ]

    lines += ['### 二、议题与决议', '']
    topics = activity.get('topics') or []
    if topics:
        lines += [
            '| 议题 | 结论/决议 | 分歧或未决 | 依据（时间·说话人） | 来源 |',
            '| :--- | :--- | :--- | :--- | :--- |',
        ]
        for row in topics:
            lines.append(
                f"| {_md_cell(row.get('topic'))} "
                f"| {_md_cell(row.get('decision'))} "
                f"| {_md_cell(row.get('disagreement'))} "
                f"| {_md_cell(row.get('evidence'))} "
                f"| {_md_cell(row.get('source') or '逐字稿')} |"
            )
    else:
        lines.append('在当前录音范围内未形成结构化议题决议。')
    lines.append('')

    lines += ['### 三、待办', '']
    actions = activity.get('actions') or []
    if actions:
        lines += [
            '| 事项 | 执行人 | 时限 | 依据 | 来源 | 状态 |',
            '| :--- | :--- | :--- | :--- | :--- | :--- |',
        ]
        for row in actions:
            lines.append(
                f"| {_md_cell(row.get('text'))} "
                f"| {_md_cell(row.get('owner') or '未指定')} "
                f"| {_md_cell(row.get('due') or '未明确')} "
                f"| {_md_cell(row.get('evidence'))} "
                f"| {_md_cell(row.get('source') or '逐字稿')} "
                f"| {_md_cell(row.get('status') or '待确认')} |"
            )
    else:
        lines.append('在当前录音范围内未识别到明确待办。')
    lines.append('')

    quotes = activity.get('keyQuotes') or []
    if quotes:
        lines += ['### 四、关键原话', '']
        for row in quotes[:5]:
            note = f"（注：{row['note']}）" if row.get('note') else ''
            lines.append(f"- `[{row.get('time') or '--:--'}]` {row.get('speaker') or '未识别说话人'}：{row.get('quote')}{note}")
        lines.append('')

    lines += ['### 五、待确认与风险', '']
    risks = activity.get('risks') or []
    if risks:
        lines += [
            '| 事项 | 原因 | 建议动作 |',
            '| :--- | :--- | :--- |',
        ]
        for row in risks:
            lines.append(
                f"| {_md_cell(row.get('item'))} "
                f"| {_md_cell(row.get('reason'))} "
                f"| {_md_cell(row.get('suggestion'))} |"
            )
    else:
        lines.append('当前无额外待确认风险项。')
    lines.append('')

    lines += ['### 六、来源说明', '']
    source_notes = activity.get('sourceNotes') or []
    if source_notes:
        lines += [
            '| 来源 | 读取状态 | 覆盖范围 | 可信层级 |',
            '| :--- | :--- | :--- | :--- |',
        ]
        for row in source_notes:
            lines.append(
                f"| {_md_cell(row.get('source'))} "
                f"| {_md_cell(row.get('status'))} "
                f"| {_md_cell(row.get('coverage'))} "
                f"| {_md_cell(row.get('trustLevel'))} |"
            )
    else:
        lines.append('- 录音逐字稿：原始转写文本（一等原话，可引用，未人工校订）。')
    lines.append('')
    return '\n'.join(lines)


def _yaml_quote(text):
    cleaned = str(text or '').replace('\\', '\\\\').replace('"', '\\"').replace('\n', ' ').strip()
    return f'"{cleaned}"'


def render_day_meetings_markdown(day, meetings, *, frontmatter=True):
    """Render all structured meetings for a given date into one standalone Markdown document."""
    lines = []
    if frontmatter:
        single = meetings[0] if len(meetings) == 1 else None
        meta = (single or {}).get('meta') or {}
        doc_title = (single or {}).get('title') or f'{day} 会议纪要'
        coverage = meta.get('coverageStatus') or '完整'
        source = meta.get('dataSource') or '录音逐字稿'
        lines += [
            '---',
            f'title: {_yaml_quote(doc_title)}',
            f'date: {day}',
            'type: meeting-minutes',
            f'coverage: {_yaml_quote(coverage)}',
            f'source: {_yaml_quote(source)}',
        ]
        if single and single.get('refinedAt'):
            lines.append(f'refined_at: {_yaml_quote(single["refinedAt"])}')
        lines += [
            'tags:',
            '  - 会议纪要',
            '---',
            '',
        ]
    lines += [
        f'# {day} 会议纪要',
        '',
        '本纪要依据当日录音逐字稿及同日核对资料整理，仅逐字稿正文视为原话，对外动作仅列建议。',
        '',
    ]
    body = [render_meeting_markdown(m) for m in meetings]
    return '\n'.join(lines + body).rstrip() + '\n'
