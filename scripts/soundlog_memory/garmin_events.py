"""Read dated lifestyle markers and compare local Garmin records."""
from contextlib import closing
from datetime import date, datetime, timedelta
import re
import sqlite3
from statistics import median
from zoneinfo import ZoneInfo

from .garmin_health import _signature, _valid, database


EVENTS = {
    'migraine': (38, '偏头痛', 'Migraines', r'头[痛疼]|migraines?'),
    'late-caffeine': (42, '较晚摄入咖啡因', 'Late Caffeine', r'较晚摄入咖啡因|晚间咖啡|晚喝咖啡|late caffeine'),
    'alcohol': (1, '饮酒', 'Alcohol', r'饮酒|喝酒|alcohol'),
    'illness': (35, '生病', 'Illness', r'生病|illness'),
}
COLUMNS = {
    'sleep_s': ('前一晚睡眠', '分钟', 60),
    'sleep_score': ('睡眠评分', '分', 1),
    'stress_avg': ('当天平均压力', '分', 1),
    'resting_hr': ('静息心率', '次/分', 1),
    'hrv_last_night': ('夜间心率变异性', '毫秒', 1),
}
STATES = {'YES': 'marked', 'NO': 'declined'}
TITLES = {'marked': '已标记', 'declined': '明确选否', 'unmarked': '该项未标记', 'unsynced': '日期未同步'}
DATE = r'\d{4}-\d{2}-\d{2}'


def options():
    return [{'id': key, 'label': value[1]} for key, value in EVENTS.items()]


def _day(value):
    if not isinstance(value, str) or not re.fullmatch(DATE, value):
        raise ValueError('日期请使用 YYYY-MM-DD 格式。')
    return date.fromisoformat(value)


def request_options(payload, today=None):
    if not isinstance(payload, dict) or set(payload) - {'event', 'mode', 'from', 'to', 'question'}:
        raise ValueError('佳明查询参数无效。')
    question = payload.get('question', '')
    if not isinstance(question, str) or len(question) > 240:
        raise ValueError('请输入 240 字以内的佳明问题。')
    question = question.casefold().strip()
    matched = [key for key, item in EVENTS.items() if re.search(item[3], question)]
    compare = bool(re.search(r'对照|规律|关联|分析|比较|模式', question))
    if len(matched) > 1:
        raise ValueError('一次请选择一个要对照的生活方式项目。')
    if question and not matched and not compare:
        raise ValueError('请在问题中写出要找的项目，例如“最近半个月哪天记了头痛”。也可直接选择项目。')
    event = matched[0] if matched else payload.get('event', 'migraine')
    mode = 'compare' if compare else payload.get('mode', 'find')
    if not isinstance(event, str) or event not in EVENTS or mode not in ('find', 'compare'):
        raise ValueError('请选择可查询的佳明项目和方式。')
    today = today or datetime.now(ZoneInfo('Asia/Shanghai')).date()
    explicit = re.findall(DATE, question)
    recent = re.findall(r'(?:最近|近)\s*(半个?月|一周|两周|\d{1,3}\s*天)', question)
    if len(explicit) > 2 or len(recent) > 1 or explicit and recent:
        raise ValueError('问题中只保留一个日期范围。')
    start, end = payload.get('from'), payload.get('to')
    if explicit:
        start, end = explicit[0], explicit[-1]
    elif recent:
        end = today.isoformat()
        length = {'半个月': 15, '半月': 15, '一周': 7, '两周': 14}.get(recent[0])
        if length is None:
            length = int(recent[0][:-1].strip())
        if not 1 <= length <= 366:
            raise ValueError('查询范围须为 1 至 366 天。')
        start = (today - timedelta(days=length - 1)).isoformat()
    elif re.search(r'\d{1,2}\s*月|上周|昨天|上月|今年|近\s*\d', question):
        raise ValueError('请用日期控件指定范围，或输入“最近 15 天”或完整日期。')
    end = _day(end) if end else today
    start = _day(start) if start else end - timedelta(days=min(14, end.toordinal() - 1))
    if not 0 <= (end - start).days < 366:
        raise ValueError('开始日期须早于或等于结束日期，范围最多 366 天。')
    return event, mode, start, end


def _read(path, dates, item, compare, *, immutable=False):
    uri = path.resolve().as_uri() + ('?mode=ro&immutable=1' if immutable else '?mode=ro')
    with closing(sqlite3.connect(uri, uri=True, timeout=1)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA query_only=ON')
        conn.execute('BEGIN')
        tables = {r['name'] for r in conn.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        if not {'lifestyle_days', 'lifestyle_logs'} <= tables:
            raise ValueError('这个佳明库还没有生活方式日志。')
        log = {r['date']: r for r in conn.execute(
            """SELECT d.date, l.log_status, l.name FROM lifestyle_days d
               LEFT JOIN lifestyle_logs l ON l.date=d.date AND l.behaviour_id=?
               WHERE d.date BETWEEN ? AND ?""", (item, *dates))}
        daily, activities = {}, {}
        if compare and 'daily' in tables:
            fields = {r['name'] for r in conn.execute('PRAGMA table_info(daily)')}
            columns = ', '.join(field if field in fields else f'NULL AS {field}' for field in COLUMNS)
            daily = {r['date']: r for r in conn.execute(
                f'SELECT date, {columns} FROM daily WHERE date BETWEEN ? AND ?', dates)}
        if compare and 'activities' in tables:
            for r in conn.execute(
                'SELECT date, sport, duration_s FROM activities WHERE date BETWEEN ? AND ? ORDER BY date, activity_id', dates
            ):
                sport = {'walking': '步行', 'running': '跑步', 'cycling': '骑行'}.get(r['sport'], r['sport'] or '运动')
                seconds = r['duration_s']
                activities.setdefault(r['date'], []).append({
                    'sport': sport, 'minutes': round(seconds / 60) if _valid(seconds, 'duration_s') else None,
                })
    return log, daily, activities


def query(notes, payload, *, today=None):
    event, mode, start, end = request_options(payload, today)
    path = database(notes)
    if path is None or not path.is_file():
        raise ValueError('未找到本机佳明数据库。')
    item, label, source_name, _ = EVENTS[event]
    dates = start.isoformat(), end.isoformat()
    compare = mode == 'compare'
    try:
        try:
            log, daily, activities = _read(path, dates, item, compare)
        except sqlite3.OperationalError:
            signature = _signature(path)
            log, daily, activities = _read(path, dates, item, compare, immutable=True)
            if signature != _signature(path):
                raise OSError('数据库正在更新')
    except (sqlite3.Error, OSError) as exc:
        raise RuntimeError('暂时无法读取佳明数据库，请稍后重试。') from exc
    rows = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        key = day.isoformat()
        entry = log.get(key)
        state = STATES.get(entry['log_status'], 'unmarked') if entry else 'unsynced'
        row = {'date': key, 'state': state, 'weekend': day.weekday() >= 5}
        if compare:
            metrics = daily.get(key)
            row['metrics'] = {field: round(metrics[field] / divisor, 1)
                              if metrics is not None and _valid(metrics[field], field) else None
                              for field, (_, _, divisor) in COLUMNS.items()}
            row['activities'] = activities.get(key, [])
        rows.append(row)
    result = {
        'event': event, 'label': label, 'sourceItem': source_name,
        'mode': mode, 'from': dates[0], 'to': dates[1], 'rows': rows,
        'dates': [row['date'] for row in rows if row['state'] == 'marked'],
        'counts': {state: sum(row['state'] == state for row in rows) for state in TITLES},
        'options': options(),
    }
    if compare:
        result.update(columns=[{'id': field, 'label': label, 'unit': unit}
                               for field, (label, unit, _) in COLUMNS.items()],
                      groups=[_group(rows, state) for state in ('marked', 'declined', 'unmarked')],
                      dailyCoverage=len(daily))
    return result


def _group(rows, state):
    days = [row for row in rows if row['state'] == state]
    metrics = {}
    for field in COLUMNS:
        values = [row['metrics'][field] for row in days if row['metrics'][field] is not None]
        metrics[field] = {'median': round(median(values), 1) if values else None, 'days': len(values)}
    return {'state': state, 'days': len(days), 'weekendDays': sum(row['weekend'] for row in days),
            'activityDays': sum(bool(row['activities']) for row in days), 'metrics': metrics}


def compact(result):
    """Plain text suitable for a chat adapter, with bounded comparison detail."""
    counts = result['counts']
    coverage = len(result['rows']) - counts['unsynced']
    lines = [f"{result['from']} 至 {result['to']}（含），佳明生活方式日志：{result['sourceItem']}。",
             '已标记：' + ('、'.join(result['dates']) or '无') + '。',
             f"覆盖 {coverage}/{len(result['rows'])} 天。明确选否 {counts['declined']} 天，"
             f"该项未标记 {counts['unmarked']} 天，日期未同步 {counts['unsynced']} 天。"]
    if result['mode'] == 'compare':
        lines.append(f"每日指标覆盖 {result['dailyCoverage']}/{len(result['rows'])} 天。")
        for day in [row for row in result['rows'] if row['state'] == 'marked'][:12]:
            observed = [f"{col['label']} {day['metrics'][col['id']]:g} {col['unit']}"
                        for col in result['columns'] if day['metrics'][col['id']] is not None]
            activities = [item['sport'] + (f" {item['minutes']} 分钟" if item['minutes'] is not None else '')
                          for item in day['activities']]
            lines.append(f"{day['date']}：" + '，'.join([*observed, *activities] or ['缺少同期指标和运动记录']) + '。')
        if counts['marked'] > 12:
            lines.append('逐日指标仅显示前 12 个标记日。')
        for group in result['groups']:
            if not group['days']:
                continue
            text = [f"{TITLES[group['state']]} {group['days']} 天（周末 {group['weekendDays']} 天，"
                    f"有运动记录 {group['activityDays']} 天）"]
            for col in result['columns']:
                item = group['metrics'][col['id']]
                if item['days']:
                    text.append(f"{col['label']}中位数 {item['median']:g} {col['unit']}"
                                f"（有效 {item['days']}/{group['days']} 天）")
            lines.append('；'.join(text) + '。')
        lines.append('各组按日志标记状态划分。仅凭日期无法分辨相邻记录是否为同一次事件。')
    return '\n'.join(lines)
