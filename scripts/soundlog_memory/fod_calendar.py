"""Historical calendar reconciliation for Farm One Day."""
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
import fcntl
import hashlib
import json
import re
import subprocess

from .store import write_json
from .work_log import default_folder, sections

SHANGHAI = timezone(timedelta(hours=8))
SOURCES = {'worklog': '坚果云工作日志', 'soundlog': 'Soundlog 归档'}
RANGE = r'([01]\d|2[0-3]):([0-5]\d)\s*(?:[-–—~～至到])\s*([01]\d|2[0-3]):([0-5]\d)'
EXPLICIT = re.compile(r'^\s*(?:[（(\[])?' + RANGE + r'(?:[）)\]])?\s*[·：:、｜|]?\s*')
END_EXPLICIT = re.compile(r'\s*[（(\[]' + RANGE + r'[）)\]]\s*$')
DAY = re.compile(r'\d{4}-\d{2}-\d{2}')
KEY = re.compile(r'[a-f0-9]{24}')
NON_WORK_TITLE = re.compile(r'^(?:待跟进|待办|计划|拟|提醒|生活|家庭|健康|日常摘要|综合记录|待确认|后续计划|次日安排|明日安排)')
FIELDS = ('title', 'start', 'end', 'description')


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def day_range(start, end):
    if not all(isinstance(value, str) and DAY.fullmatch(value) for value in (start, end)):
        raise ValueError('请选择有效的起止日期。')
    first, last = map(date.fromisoformat, (start, end))
    size = (last - first).days + 1
    if not 1 <= size <= 31 or last > datetime.now(SHANGHAI).date():
        raise ValueError('请选择最近或历史日期，单次最多 31 天。')
    return [first + timedelta(days=index) for index in range(size)]


def clock(day, value):
    if not isinstance(value, str):
        raise ValueError('时间格式无效。')
    if value == '':
        return ''
    if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', value):
        raise ValueError('请输入 HH:MM 格式的时间。')
    return datetime.fromisoformat(f'{day}T{value}:00+08:00').isoformat()


def local_time(value):
    if not value:
        return ''
    return datetime.fromisoformat(value.replace('Z', '+00:00')).astimezone(SHANGHAI).strftime('%H:%M')


def plain(value):
    value = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', value)
    return value.replace('**', '').replace('`', '').strip()


def normalized(text):
    return ''.join(char for char in text.casefold() if char.isalnum())


def similar_title(left, right):
    left, right = normalized(left), normalized(right)
    if not left or not right:
        return False
    return left == right or (
        min(len(left), len(right)) >= 7 and SequenceMatcher(None, left, right).ratio() >= .90
    )


def markdown(path):
    if path.resolve() != path:
        raise ValueError('记录路径含有符号链接。')
    if not path.is_file():
        return None
    if path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError('记录过大，无法读取。')
    return path.read_text(encoding='utf-8')


def read_source(notes, work_log, day, kind, cache=None):
    if kind == 'worklog':
        folder = work_log or default_folder()
        path = folder.resolve() / (day.strftime('%Y%m') + '.md')
        cache = {} if cache is None else cache
        if path not in cache:
            text = markdown(path)
            cache[path] = {}
            if text:
                for key, _, start, end in sections(text, str(day.year)):
                    cache[path].setdefault(key, []).append(text[start:end].strip().splitlines())
        matches = cache[path].get(str(day))
        return [line for section in matches for line in section] if matches else None
    if kind != 'soundlog' or notes is None:
        raise ValueError('Soundlog 归档目录或来源不可用。')
    text = markdown(notes.resolve() / 'soundlog' / 'daily' / (day.isoformat() + '.md'))
    return text.splitlines() if text is not None else None


def make_candidate(day, kind, index, title, body):
    title = plain(title)
    leading = EXPLICIT.match(title)
    trailing = END_EXPLICIT.search(title) if not leading else None
    match = leading or trailing
    times = ('', '')
    if match:
        times = (':'.join(match.groups()[:2]), ':'.join(match.groups()[2:]))
        title = (title[match.end():] if leading else title[:match.start()]).strip()
    title = re.sub(r'^(?:工作|会议)[｜|]\s*', '', title)
    if not title or NON_WORK_TITLE.match(title):
        return None
    if not match and kind == 'worklog':
        for line in body.splitlines():
            field = re.match(r'^\s*-?\s*(?:实际工作时段|实际起止时间|实际时段|工作时段|会议时段)[：:]\s*', plain(line))
            if field and (interval := EXPLICIT.match(plain(line)[field.end():])):
                times = (':'.join(interval.groups()[:2]), ':'.join(interval.groups()[2:]))
                break
    start, end = (clock(day, value) for value in times)
    if end <= start:
        start = end = ''
    return {
        'id': fingerprint([str(day), kind, normalized(title)])[:24],
        'day': str(day), 'title': title[:160], 'start': start, 'end': end, 'description': '',
        'sources': [{'kind': kind, 'label': SOURCES[kind], 'line': index + 1,
                     'excerpt': plain(body)[:900] or title}],
    }


def worklog_items(day, lines):
    block = None
    section = ''
    in_comment = False
    in_code = False

    def emit(entry):
        if entry:
            index, title, body = entry
            return make_candidate(day, 'worklog', index, title, '\n'.join(body) or title)

    for index, line in enumerate(lines):
        text = line.strip()
        if in_comment or text.startswith('<!--'):
            in_comment = '-->' not in text
            continue
        if text.startswith(('```', '~~~')):
            in_code = not in_code
            continue
        if in_code or not text or text.startswith(('![', '![[', '---')):
            continue
        if heading := re.match(r'^#{1,6}\s+(.+)', text):
            yield emit(block)
            section = plain(heading[1])
            block = None if NON_WORK_TITLE.match(section) else (index, section, [])
            continue
        if NON_WORK_TITLE.match(section) or re.match(r'^[-*+]\s+\[ \]', text):
            continue
        is_field = bool(re.match(r'^(?:[-*+]\s+)?(?:实际工作时段|实际起止时间|实际时段|工作时段|会议时段)[：:]', plain(text)))
        if block and (line.startswith(('  ', '\t')) or is_field or not re.match(r'^(?:[-*+]\s+|\d+[.)、]\s*)', text)):
            block[2].append(text)
            continue
        yield emit(block)
        title = re.sub(r'^(?:[-*+]\s+|\d+[.)、]\s*|\[[xX]\]\s*)+', '', text)
        block = (index, title, [])
    yield emit(block)


def soundlog_items(day, lines):
    for index, line in enumerate(lines):
        match = re.match(r'^\s*(?:[-*]\s*)?(?:工作|工作记录)[｜|]\s*(.+)', line)
        if not match:
            continue
        for text in re.split(r'(?<=[。！？])\s*', match[1].strip()):
            text = text.strip('。！？，； ')
            if text and not text.startswith(('Basic Memory', '来源', '已核对', '未检得', '钟表时间')):
                title = re.split(r'[；。]', text, maxsplit=1)[0]
                yield make_candidate(day, 'soundlog', index, title, text)


def source_candidates(notes, start, end, work_log=None):
    days = []
    cache = {}
    for day in day_range(start, end):
        candidates = []
        available = []
        errors = {}
        for kind, extract in (('worklog', worklog_items), ('soundlog', soundlog_items)):
            try:
                lines = read_source(notes, work_log, day, kind, cache)
            except OSError:
                errors[kind] = '文件暂时无法读取。'
                continue
            except ValueError as error:
                errors[kind] = str(error)
                continue
            if lines is None:
                continue
            available.append(kind)
            for item in filter(None, extract(day, lines)):
                match = next((row for row in candidates if similar_title(row['title'], item['title'])), None)
                if match is None:
                    candidates.append(item)
                    continue
                match['sources'].extend(item['sources'])
                if match.get('timeConflict'):
                    continue
                if not match['start']:
                    match['start'], match['end'] = item['start'], item['end']
                elif item['start'] and (match['start'], match['end']) != (item['start'], item['end']):
                    match.update(start='', end='', timeConflict=True)
        days.append({'day': str(day), 'sources': available, 'sourceErrors': errors, 'items': candidates})
    return days


CALENDAR_SCRIPT = r"""
function run(argv) {
    const request = JSON.parse(argv[0]);
    const app = Application('Calendar');
    const id = calendar => calendar.calendarIdentifier();
    if (request.op === 'calendars') {
        return JSON.stringify(app.calendars().filter(cal => cal.writable()).map(cal => ({
            id: id(cal), title: cal.name(), description: cal.description() || ''
        })));
    }
    const calendar = app.calendars().find(cal => id(cal) === request.calendar);
    if (!calendar || !calendar.writable()) throw Error('目标日历已移除或不可写。');
    const read = event => ({
        id: event.uid(), title: event.summary(), start: event.startDate().toISOString(),
        end: event.endDate().toISOString(), allDay: event.alldayEvent(),
        marker: ((event.description() || '').match(/\[farmoneday:([a-f0-9]{24})\]/) || [])[1] || ''
    });
    if (request.op === 'events') {
        const events = calendar.events.whose({
            _and: [{startDate: {_lessThan: new Date(request.before)}},
                   {endDate: {_greaterThan: new Date(request.after)}}]
        })();
        return JSON.stringify(events.map(read));
    }
    const marker = '[farmoneday:' + request.id + ']';
    const find = () => calendar.events.whose({description: {_contains: marker}})();
    let events = find();
    if (!events.length) {
        calendar.events.push(app.Event({
            summary: request.title, startDate: new Date(request.start), endDate: new Date(request.end),
            description: [request.description, marker].filter(Boolean).join('\n')
        }));
        events = find();
    }
    if (events.length !== 1) throw Error('无法唯一核对写入的日历事件。');
    return JSON.stringify(read(events[0]));
}
"""


def apple_calendar(request):
    try:
        result = subprocess.run(
            ['/usr/bin/osascript', '-l', 'JavaScript', '-', json.dumps(request, ensure_ascii=False)],
            input=CALENDAR_SCRIPT, text=True, capture_output=True, timeout=24, check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError('日历没有及时响应，请检查 macOS 日历是否正在等待授权。') from error
    if result.returncode:
        detail = (result.stderr or '').strip()
        if '-1743' in detail:
            raise RuntimeError('请在 macOS「隐私与安全性 → 自动化」允许访问日历后重试。')
        raise RuntimeError('日历访问失败。' + detail[-240:])
    return json.loads(result.stdout)


def compare_item(item, events):
    for event in events:
        if event['marker'] == item['id']:
            return 'written', event
    if item['start'] and item['end'] and datetime.fromisoformat(item['end']) <= datetime.now(SHANGHAI):
        for event in events:
            if (not event['allDay'] and similar_title(item['title'], event['title'])
                    and local_time(item['start']) == local_time(event['start'])
                    and local_time(item['end']) == local_time(event['end'])
                    and datetime.fromisoformat(event['start'].replace('Z', '+00:00')).astimezone(SHANGHAI).date().isoformat() == item['day']):
                return 'existing', event
        for event in events:
            if (not event['allDay'] and similar_title(item['title'], event['title'])
                    and datetime.fromisoformat(event['start'].replace('Z', '+00:00')).astimezone(SHANGHAI).date().isoformat() == item['day']):
                return 'possible', event
        return 'ready', None
    return 'draft', None


class CalendarWorkbench:
    def __init__(self, notes, home, adapter=apple_calendar, work_log=None):
        self.notes = notes
        self.work_log = work_log
        self.home = home / 'farmoneday'
        self.state = self.home / 'calendar.json'
        self.adapter = adapter

    def read_state(self):
        if not self.state.exists():
            return {'calendar': None, 'edits': {}, 'receipts': {}}
        return json.loads(self.state.read_text(encoding='utf-8'))

    @contextmanager
    def lock(self):
        self.home.mkdir(parents=True, exist_ok=True)
        with (self.home / 'calendar.lock').open('a') as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            yield self.read_state()

    def source(self, day, kind):
        day = day_range(day, day)[0]
        lines = read_source(self.notes, self.work_log, day, kind)
        if lines is None:
            raise ValueError('该日来源文件不存在。')
        return '\n'.join(lines)

    def calendars(self):
        return self.adapter({'op': 'calendars'})

    def target(self, identifier):
        chosen = next((row for row in self.calendars() if row['id'] == identifier), None)
        if chosen is None:
            raise ValueError('请选择一个可写日历。')
        with self.lock() as state:
            state['calendar'] = chosen
            write_json(self.state, state)
        return chosen

    def events(self, state, first, last):
        calendar = state['calendar']
        if calendar is None:
            return []
        after = datetime.combine(date.fromisoformat(first), datetime.min.time(), SHANGHAI)
        before = datetime.combine(date.fromisoformat(last) + timedelta(days=1), datetime.min.time(), SHANGHAI)
        return self.adapter({'op': 'events', 'calendar': calendar['id'],
                             'after': after.isoformat(), 'before': before.isoformat()})

    def snapshot(self, first, last, state, events=None):
        days = source_candidates(self.notes, first, last, self.work_log)
        events_by_day = {}
        for event in events or []:
            starts = datetime.fromisoformat(event['start'].replace('Z', '+00:00')).astimezone(SHANGHAI)
            ends = datetime.fromisoformat(event['end'].replace('Z', '+00:00')).astimezone(SHANGHAI)
            for day in days:
                boundary = datetime.fromisoformat(day['day'] + 'T00:00:00+08:00')
                if starts < boundary + timedelta(days=1) and ends > boundary:
                    events_by_day.setdefault(day['day'], []).append(event)
        for day in days:
            day['events'] = events_by_day.get(day['day'], [])
            for item in day['items']:
                source_version = fingerprint({
                    **item, 'sources': [
                        {key: value for key, value in source.items() if key != 'line'}
                        for source in item['sources']
                    ],
                })
                edit = state['edits'].get(item['id'])
                if edit and edit['sourceVersion'] == source_version:
                    item.update(edit['fields'])
                status, event = compare_item(item, day['events'])
                if events is None and status == 'ready':
                    status = 'unchecked'
                item.update(status=status, match=event, sourceVersion=source_version)
                item['version'] = fingerprint([state['calendar'], source_version, [item[key] for key in FIELDS]])
                if state['calendar']:
                    item['receipt'] = state['receipts'].get(state['calendar']['id'], {}).get(item['id'])
        return {'calendar': state['calendar'], 'days': days, 'compared': events is not None}

    def preview(self, first, last, compare=False):
        day_range(first, last)
        state = self.read_state()
        try:
            events = self.events(state, first, last) if compare and state['calendar'] else None
        except (OSError, RuntimeError, ValueError) as error:
            return {**self.snapshot(first, last, state), 'calendarError': str(error)}
        return self.snapshot(first, last, state, events)

    def edit(self, day, identifier, version, fields):
        if not isinstance(fields, dict) or set(fields) != set(FIELDS):
            raise ValueError('草稿字段不完整。')
        if not all(isinstance(value, str) for value in fields.values()):
            raise ValueError('草稿包含无效字段。')
        title, description = fields['title'].strip(), fields['description'].strip()
        if not title or len(title) > 160 or len(description) > 800 or re.search(r'\[farmoneday:', title + description):
            raise ValueError('请输入有效标题和简短说明。')
        with self.lock() as state:
            snapshot = self.snapshot(day, day, state)
            item = next((row for row in snapshot['days'][0]['items'] if row['id'] == identifier), None)
            if not item or item['version'] != version:
                raise ValueError('草稿已变化，请重新读取后编辑。')
            start, end = (clock(day, fields[key]) for key in ('start', 'end'))
            if start and end and end <= start:
                raise ValueError('结束时间必须晚于开始时间。')
            state['edits'][identifier] = {
                'sourceVersion': item['sourceVersion'],
                'fields': dict(title=title, description=description, start=start, end=end),
            }
            write_json(self.state, state)

    def commit(self, start, end, target, selection):
        day_range(start, end)
        if (not isinstance(selection, dict) or not 1 <= len(selection) <= 100
                or not all(KEY.fullmatch(key) and isinstance(value, str) for key, value in selection.items())):
            raise ValueError('请选择有效的草稿，单次最多 100 条。')
        with self.lock() as state:
            calendar = state['calendar']
            if not calendar or calendar['id'] != target:
                raise ValueError('目标日历已变化，请重新预览。')
            events = self.events(state, start, end)
            snapshot = self.snapshot(start, end, state, events)
            selected = {item['id']: item for day in snapshot['days'] for item in day['items'] if item['id'] in selection}
            if set(selected) != set(selection) or any(row['version'] != selection[key] for key, row in selected.items()):
                raise ValueError('来源或草稿已发生变化，请重新预览。')
            results = []
            receipts = state['receipts'].setdefault(target, {})
            for key, row in selected.items():
                status, event = compare_item(row, events)
                result = {'id': key, 'title': row['title'], 'status': status}
                if status == 'ready' and row['end'] and row['end'] > row['start']:
                    try:
                        event = self.adapter({'op': 'write', 'id': key, 'calendar': target,
                                              **{field: row[field] for field in FIELDS}})
                        if (not event.get('id') or event['marker'] != key or event['title'] != row['title']
                                or event['allDay'] or any(
                                    datetime.fromisoformat(event[field].replace('Z', '+00:00'))
                                    != datetime.fromisoformat(row[field]) for field in ('start', 'end')
                                )):
                            raise RuntimeError('写入后未读回与草稿相同的事件。')
                        events.append(event)
                        result.update(status='created', event=event)
                    except (OSError, RuntimeError, ValueError, KeyError) as error:
                        result.update(status='failed', error=str(error))
                elif status == 'ready':
                    result['status'] = 'draft'
                elif event is not None:
                    result['event'] = event
                receipts[key] = {**result, 'at': datetime.now(SHANGHAI).isoformat()}
                write_json(self.state, state)
                results.append(result)
            return {'calendar': calendar, 'results': results}
