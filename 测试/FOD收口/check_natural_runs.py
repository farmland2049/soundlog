"""Inspect official WorkBuddy schedule, FOD coordination and delivered output."""
import argparse
from contextlib import closing
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sqlite3
import sys
import time
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'scripts'))

from fod_app_publish import verified
from fod_overview import workbuddy_task
from soundlog_memory.pipeline import Pipeline

ZONE = ZoneInfo('Asia/Shanghai')


def records(path):
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=3)) as db:
        rows = db.execute("""
            SELECT created_at, updated_at, result_success, status, metadata_json
              FROM automation_runs
             WHERE automation_id IN (
                 SELECT id FROM automations WHERE name LIKE '%FOD%' AND deleted_at IS NULL
             )
             ORDER BY created_at DESC LIMIT 40
        """).fetchall()
    return [row for row in rows if json.loads(row[4] or '{}').get('runKind') == 'scheduled']


def audit(pipeline, database, first):
    result = []
    days = set()
    for start_ms, end_ms, success, state, _ in records(database):
        origin = datetime.fromtimestamp(start_ms / 1000, ZONE)
        if origin.date() < first or origin.date() in days:
            continue
        days.add(origin.date())
        target = (origin.date() - timedelta(days=1)).isoformat()
        outcome = {'runDate': origin.date().isoformat(), 'startedAt': origin.isoformat(timespec='seconds'),
                   'targetDate': target, 'state': 'unverified'}
        if success != 1:
            outcome['state'] = 'failed' if state == 'ACCEPTED' else 'running'
        else:
            app = workbuddy_task(pipeline, target)
            if app and app.get('state') == 'success' and app.get('startedAt') and app.get('time'):
                opened = datetime.fromisoformat(app['startedAt'])
                closed = datetime.fromisoformat(app['time'])
                end = datetime.fromtimestamp(end_ms / 1000, ZONE)
                if (opened.tzinfo and closed.tzinfo
                        and origin.replace(microsecond=0) <= opened <= closed <= end):
                    try:
                        if verified(pipeline, target):
                            outcome.update(state='verified', receiptStartedAt=app['startedAt'], receiptEndedAt=app['time'])
                    except (OSError, ValueError, KeyError, TypeError):
                        pass
        result.append(outcome)
    return list(reversed(result))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--from-date', type=date.fromisoformat, required=True)
    parser.add_argument('--through', type=date.fromisoformat)
    args = parser.parse_args()
    pipeline = Pipeline(ROOT, read_only=True)
    database = Path.home()/'.workbuddy/workbuddy.db'
    deadline = datetime.combine(args.through + timedelta(days=1), datetime.min.time(), ZONE) if args.through else None
    print(json.dumps({'watchingFrom': str(args.from_date), 'watchingThrough': str(args.through) if deadline else None}), flush=True)
    seen = None
    while True:
        try:
            evidence = audit(pipeline, database, args.from_date)
        except (OSError, ValueError, TypeError, sqlite3.Error) as exc:
            evidence = {'observationError': type(exc).__name__}
        if evidence != seen:
            print(json.dumps(evidence, ensure_ascii=False), flush=True)
            seen = evidence
        if deadline is None:
            return
        valid_days = {date.fromisoformat(row['runDate']) for row in evidence
                      if row['state'] == 'verified'} if isinstance(evidence, list) else set()
        if (any(day + timedelta(days=1) in valid_days for day in valid_days)
                or datetime.now(ZONE) >= deadline):
            return
        time.sleep(60)


if __name__ == '__main__':
    main()
