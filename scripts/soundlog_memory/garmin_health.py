"""Read local Garmin summaries and compare them with the preceding week."""
from contextlib import closing
from datetime import date, timedelta
import math
import os
from pathlib import Path
import sqlite3
from statistics import median

DATABASE = Path('个人健康管理/佳明同步/data/garmin.db')
METRICS = {
    'sleep_s': ('睡眠', '分钟', 60), 'sleep_score': ('睡眠评分', '分', 1),
    'resting_hr': ('静息心率', '次/分', 1), 'hrv_last_night': ('夜间 HRV', '毫秒', 1),
    'steps': ('步数', '步', 1), 'stress_avg': ('平均压力', '分', 1),
    'readiness': ('训练准备度', '分', 1),
}


SLEEP_STAGES = {
    'deep_s': ('deep', '深睡'), 'light_s': ('light', '浅睡'),
    'rem_s': ('rem', 'REM（快速眼动）'), 'awake_s': ('awake', '清醒'),
}


def database(notes):
    configured = os.environ.get('SOUNDLOG_GARMIN_DB')
    return Path(configured).expanduser() if configured else notes.parent / DATABASE if notes else None


def _query(path, start, end, *, immutable=False):
    uri = path.resolve().as_uri() + ('?mode=ro&immutable=1' if immutable else '?mode=ro')
    with closing(sqlite3.connect(uri, uri=True, timeout=1)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN')
        columns = {row['name'] for row in conn.execute('PRAGMA table_info(daily)')}
        def stage_column(field, dto_key):
            column = field if field in columns else 'NULL'
            if 'raw' in columns:
                path = '$.sleep.dailySleepDTO.' + dto_key
                # Only extract the named scalar, never expose the full Garmin payload.
                raw = (f"CASE WHEN json_valid(raw) THEN CASE WHEN json_type(raw, '{path}') "
                       f"IN ('integer','real') THEN json_extract(raw, '{path}') END END")
                column = f'COALESCE({column}, {raw})'
            return f'{column} AS {field}'
        stages = [stage_column(field, dto_key) for field, dto_key in (
            ('deep_s', 'deepSleepSeconds'), ('light_s', 'lightSleepSeconds'),
            ('rem_s', 'remSleepSeconds'), ('awake_s', 'awakeSleepSeconds'),
            ('unmeasurable_s', 'unmeasurableSleepSeconds'))]
        daily = [dict(row) for row in conn.execute(
            f"SELECT date, {', '.join(METRICS)}, {', '.join(stages)} FROM daily WHERE date BETWEEN ? AND ? ORDER BY date",
            (start, end))]
        activities = {row['date']: dict(row) for row in conn.execute(
            """SELECT date, count(*) AS sessions, sum(duration_s) AS seconds
               FROM activities WHERE date BETWEEN ? AND ? GROUP BY date""", (start, end))}
    return daily, activities


def _signature(path):
    wal = path.with_name(path.name + '-wal')
    if wal.exists() and wal.stat().st_size:
        raise OSError('Garmin 正在更新数据库')
    info = path.stat()
    return info.st_ino, info.st_size, info.st_mtime_ns


def read(notes, day=None):
    path = database(notes)
    if path is None or not path.is_file():
        return {'state': 'missing', 'days': {}}
    start = (date.fromisoformat(day) - timedelta(days=7)).isoformat() if day else '0001-01-01'
    end = (date.fromisoformat(day) + timedelta(days=1)).isoformat() if day else '9999-12-31'
    try:
        try:
            daily, activities = _query(path, start, end)
        except sqlite3.OperationalError:
            # A read-only client may be unable to create WAL auxiliary files.
            signature = _signature(path)
            daily, activities = _query(path, start, end, immutable=True)
            if signature != _signature(path):
                raise OSError('Garmin 正在更新数据库')
    except (OSError, sqlite3.Error):
        return {'state': 'unreadable', 'days': {}}

    # Garmin indexes overnight sleep by wake date. FOD displays it on the
    # preceding evening while leaving the other daily metrics on their source date.
    sleep_fields = {'sleep_s', 'sleep_score', 'unmeasurable_s', *SLEEP_STAGES}
    by_date = {}
    for row in daily:
        key = row['date']
        by_date.setdefault(key, {}).update((field, row[field]) for field in METRICS if field not in sleep_fields)
        if key > '0001-01-01' and any(row[field] is not None for field in sleep_fields):
            evening = (date.fromisoformat(key) - timedelta(days=1)).isoformat()
            by_date.setdefault(evening, {}).update((field, row[field]) for field in sleep_fields)
    summaries = {}
    for key in sorted(by_date.keys() | activities.keys()):
        if day and key != day:
            continue
        current = date.fromisoformat(key)
        history = [by_date.get((current - timedelta(days=i)).isoformat(), {}) for i in range(1, 8)]
        metrics, comparisons = [], []
        for field, (label, unit, divisor) in METRICS.items():
            value = by_date.get(key, {}).get(field)
            if not _valid(value, field):
                continue
            value = round(value / divisor)
            metrics.append({'label': label, 'value': value, 'unit': unit})
            previous = [row[field] / divisor for row in history if _valid(row.get(field), field)]
            if len(previous) >= 3 and field in ('sleep_s', 'resting_hr', 'hrv_last_night'):
                baseline = round(median(previous))
                comparisons.append({'label': label, 'median': baseline, 'days': len(previous),
                                    'delta': value - baseline, 'unit': unit})
        activity = activities.get(key)
        stages = _sleep_stages(by_date.get(key, {}))
        if metrics or activity or stages:
            summaries[key] = {'metrics': metrics, 'comparisons': comparisons, 'sleepStages': stages,
                              'activityCount': activity['sessions'] if activity else None,
                              'activityMinutes': round(activity['seconds'] / 60) if activity and activity['seconds'] is not None else None}
    return {'state': 'available' if summaries else 'no_entries', 'days': summaries}


def _valid(value, field):
    return (isinstance(value, (int, float)) and math.isfinite(value)
            and (value >= 0 if field in ('steps', 'stress_avg') else value > 0))


def _sleep_stages(row):
    def seconds(field):
        value = row.get(field)
        return value if type(value) in (int, float) and math.isfinite(value) and value >= 0 else None

    stages = [{'id': kind, 'label': label, 'seconds': seconds(field)}
              for field, (kind, label) in SLEEP_STAGES.items()]
    values = [stage['seconds'] for stage in stages]
    if all(value is None for value in values):
        return None
    # The denominator is the sum of the four reported stages, including awake.
    # Garmin's aggregate sleep duration is a separate metric and may differ.
    total = sum(values) if all(value is not None for value in values) else None
    return {'stages': stages, 'totalSeconds': total if total and total > 0 else None,
            'unmeasurableSeconds': seconds('unmeasurable_s')}
