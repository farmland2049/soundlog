"""Review memory items and append approved work to the monthly Nutstore journal."""
from collections import defaultdict
from contextlib import contextmanager
import fcntl
import json
from pathlib import Path
import re
import stat
from urllib.parse import urlencode

from .fod_calendar import day_range, fingerprint, normalized, plain, similar_title, soundlog_items
from .store import atomic
from .fod_evidence import WorkEvidence, covered_by_log, references, same_subject
from .work_log import default_folder, sections

KINDS = {'ledger': 'FarmersMemory 工作日结', 'soundlog': 'Soundlog 归档', 'worklog': '坚果云工作日志'}
DAY_SECTIONS = ('工作日结', '多端统一归档', '本次补记', '工作记录')
ENTRY = re.compile(r'<!-- entry:(.+?):start -->')
EXCLUDED = ('待跟进', '待办', '计划', '生活', '健康', '日常摘要', '综合记录')
MARKER = re.compile(r'<!-- fod-worklog:([a-f0-9]{24}) -->')


def read_markdown(path):
    if path.resolve() != path:
        raise ValueError('记录路径含有符号链接。')
    try:
        with path.open('rb') as file:
            raw = file.read(8 * 1024 * 1024 + 1)
    except FileNotFoundError:
        return None
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError('记录文件过大。')
    return raw.decode('utf-8')


def row(day, kind, title, summary, line, identity=None):
    title = plain(title).strip(' -')
    if not title or title.startswith(EXCLUDED):
        return None
    detail = ' '.join(plain(summary).split())
    text = title if not detail or normalized(detail) == normalized(title) else title + '：' + detail
    return {
        'id': fingerprint([day, kind, identity or normalized(title)])[:24],
        'day': day, 'title': title[:180], 'text': text[:900],
        'sources': [{'kind': kind, 'label': KINDS[kind], 'line': line,
                     'excerpt': (detail or title)[:900]}],
    }


def ledger_items(day, lines):
    section = ''
    marker = None
    for index, line in enumerate(lines):
        if line.startswith('## '):
            section = line[3:].strip()
            marker = None
        elif match := ENTRY.search(line):
            marker = match[1]
        elif line.startswith('### ') and not section.startswith(EXCLUDED):
            end = next((stop for stop in range(index + 1, len(lines))
                        if lines[stop].startswith(('#', '<!-- entry:'))), len(lines))
            details = [match[1] for item in lines[index + 1:end]
                       if (match := re.match(r'^\s*-\s*(?:做了什么|工作内容|成果|结果|关键决策)[：:]\s*(.*)', item))]
            if marker or section.startswith(DAY_SECTIONS) or details:
                item = row(day, 'ledger', line[4:], ' '.join(details), index + 1, marker)
                if item:
                    item['references'] = references(lines[index + 1:end])
                    yield item
            marker = None


def same_work(left, right):
    if similar_title(left, right):
        return True
    left = normalized(left)
    right = normalized(right)
    return min(len(left), len(right)) >= 8 and (left.startswith(right) or right.startswith(left))


def current_entries(text):
    titles = []
    for line in text.splitlines():
        line = re.sub(r'^\s*(?:[-*+]\s+|\d+[.)、]\s*|#{1,6}\s*)+', '', line)
        if line.strip() and not line.lstrip().startswith(('<!', '![', '```')):
            full = plain(line)
            titles.extend([full, re.split(r'[：:。；]', full, maxsplit=1)[0]])
    return titles


def day_sections(text, day):
    return [(label, start, end) for key, label, start, end in sections(text, day[:4]) if key == day]


def existing_text(text, day):
    return '\n\n'.join(text[start:end].strip() for _, start, end in day_sections(text, day))


def append_day(text, day, items):
    additions = '\n'.join(f"- {item['text']}\n  <!-- fod-worklog:{item['id']} -->" for item in items)
    found = day_sections(text, day)
    if len(found) > 1:
        raise ValueError('月度工作日志中同一天有多个日期段，请先核对原文。')
    if found:
        # Insert before the whitespace separating this date from the next heading.
        _, start, end = found[0]
        position = max(start, len(text[:end].rstrip()))
        return text[:position] + '\n\n' + additions + (text[position:] or '\n')
    headings = list(sections(text, day[:4]))
    heading = day[5:].replace('-', '')
    if headings:
        _, label, start, _ = headings[0]
        original = text[text.rfind('\n', 0, start) + 1:start]
        if len(label) == 8:
            heading = day.replace('-', '')
        elif len(label) == 10:
            heading = day
        heading = original.replace(label, heading, 1)
    insert_before = next((text.rfind('\n', 0, start) + 1 for key, _, start, _ in headings if key > day), len(text))
    before, after = text[:insert_before], text[insert_before:]
    separator = '' if not before or before.endswith('\n\n') else ('\n' if before.endswith('\n') else '\n\n')
    return before + separator + heading + '\n\n' + additions + ('\n\n' if after else '\n') + after


class WorkLogWorkbench:
    def __init__(self, notes, home, folder=None, workspace=None):
        self.notes = notes
        self.home = home / 'farmoneday'
        self.folder = folder
        self.workspace = workspace

    def destination(self):
        folder = (self.folder or default_folder()).resolve()
        if not folder.is_dir():
            raise ValueError('坚果云「工作管理 / 工作日志」目录不可用。')
        return folder

    @staticmethod
    def journal_path(folder, day):
        return folder / (day[:7].replace('-', '') + '.md')

    def memory_source(self, day, kind):
        if self.notes is None:
            raise ValueError('FarmersMemory 记忆库目录不可用。')
        roots = {'ledger': ('工作日结',), 'soundlog': ('soundlog', 'daily')}
        if kind not in roots:
            raise ValueError('来源类型无效。')
        return read_markdown(self.notes.resolve().joinpath(*roots[kind], day + '.md'))

    def source(self, day, kind):
        day_range(day, day)
        if kind == 'worklog':
            raw = read_markdown(self.journal_path(self.destination(), day))
            return existing_text((raw or '').removeprefix('\ufeff').replace('\r\n', '\n'), day)
        return self.memory_source(day, kind) or ''

    @contextmanager
    def lock(self):
        self.home.mkdir(parents=True, exist_ok=True)
        with (self.home / 'work-log.lock').open('a') as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            yield

    def collect(self, start, end):
        dates = day_range(start, end)
        months = {}
        month_versions = {}
        folder = None
        destination_error = ''
        try:
            folder = self.destination()
        except (OSError, ValueError) as error:
            destination_error = str(error)
        days = []
        for value in dates:
            day = value.isoformat()
            month_file = day[:7].replace('-', '') + '.md'
            journal_error = destination_error
            raw = None
            if folder:
                path = folder / month_file
                try:
                    if path not in months:
                        months[path] = read_markdown(path)
                        month_versions[path] = fingerprint(months[path])
                    raw = months[path]
                except (OSError, ValueError):
                    journal_error = '月度工作日志暂时无法读取。'
            text = (raw or '').removeprefix('\ufeff').replace('\r\n', '\n')
            existing = existing_text(text, day)
            if len(day_sections(text, day)) > 1:
                journal_error = '同一天有多个日志段，请先核对原文。'
            markers = set(MARKER.findall(existing))
            existing_titles = current_entries(existing)
            candidates = []
            source_errors = {}
            for kind in ('ledger', 'soundlog'):
                try:
                    body = self.memory_source(day, kind)
                except (OSError, ValueError):
                    source_errors[kind] = KINDS[kind] + '暂时无法读取。'
                    continue
                if not body:
                    continue
                lines = body.splitlines()
                if kind == 'ledger':
                    items = ledger_items(day, lines)
                else:
                    items = (row(day, kind, source['title'], source['sources'][0]['excerpt'],
                                 source['sources'][0]['line']) for source in soundlog_items(value, lines))
                for item in filter(None, items):
                    match = next((prior for prior in candidates if same_work(prior['title'], item['title'])), None)
                    if match:
                        for source in item['sources']:
                            if source not in match['sources']:
                                match['sources'].append(source)
                        match['relatedIds'].append(item['id'])
                        match.setdefault('references', []).extend(item.get('references', []))
                    else:
                        item['relatedIds'] = [item['id']]
                        candidates.append(item)
            for item in candidates:
                identical = any(same_work(item['title'], title) for title in existing_titles)
                item['status'] = (
                    'written' if markers.intersection(item['relatedIds']) else
                    'existing' if identical else 'blocked' if journal_error else 'ready'
                )
                item['version'] = fingerprint([item, month_versions.get(folder / month_file) if folder else None])
            days.append({'day': day, 'monthFile': month_file, 'existing': existing,
                         'journalError': journal_error, 'sourceErrors': source_errors, 'items': candidates})
        return {'days': days}, folder, months

    def preview(self, start, end):
        return self.collect(start, end)[0]

    def commit(self, start, end, selection):
        if (not isinstance(selection, dict) or not 1 <= len(selection) <= 100
                or not all(re.fullmatch(r'[a-f0-9]{24}', key)
                           and isinstance(value, dict) and set(value) == {'version', 'text'}
                           and all(isinstance(x, str) for x in value.values())
                           for key, value in selection.items())):
            raise ValueError('请选择要补记的工作，单次最多 100 条。')
        with self.lock():
            preview, folder, originals = self.collect(start, end)
            picked = {item['id']: item for day in preview['days'] for item in day['items']
                      if item['id'] in selection}
            if folder is None or set(picked) != set(selection):
                raise ValueError('日志或记忆来源发生变化，请重新生成预览。')
            additions = defaultdict(lambda: defaultdict(list))
            results = []
            for identifier, item in picked.items():
                chosen = selection[identifier]
                if item['status'] in ('written', 'existing'):
                    results.append({'id': identifier, 'status': 'skipped'})
                    continue
                if item['status'] != 'ready' or item['version'] != chosen['version']:
                    raise ValueError('月度日志或记忆来源发生变化，请重新生成预览。')
                text = ' '.join(chosen['text'].split())
                if not text or len(text) > 900 or '<!--' in text or '-->' in text:
                    raise ValueError('补记内容为空、超过 900 字或包含注释标记。')
                path = self.journal_path(folder, item['day'])
                same_day = additions[path][item['day']]
                existing = existing_text((originals[path] or '').removeprefix('\ufeff').replace('\r\n', '\n'), item['day'])
                if any(same_work(text, prior) for prior in current_entries(existing)) or any(
                    same_work(text, prior['text']) for prior in same_day
                ):
                    results.append({'id': identifier, 'status': 'skipped'})
                else:
                    same_day.append({'id': identifier, 'text': text})
            for path, dates in additions.items():
                original = originals[path]
                entries = [item for items in dates.values() for item in items]
                if not entries:
                    continue
                try:
                    if read_markdown(path) != original:
                        raise ValueError('月度日志已被改动，请刷新预览后重试。')
                    new = (original or '').removeprefix('\ufeff').replace('\r\n', '\n')
                    for day, items in sorted(dates.items()):
                        if items:
                            new = append_day(new, day, items)
                    if original and original.startswith('\ufeff'):
                        new = '\ufeff' + new
                    if original and '\r\n' in original and '\n' not in original.replace('\r\n', ''):
                        new = new.replace('\n', '\r\n')
                    mode = stat.S_IMODE(path.stat().st_mode) if original is not None else None
                    atomic(path, new, mode=mode)
                    if read_markdown(path) != new:
                        raise RuntimeError('写入后未读回相同内容，请刷新核对。')
                    results.extend({'id': item['id'], 'status': 'written', 'file': path.name} for item in entries)
                except (OSError, ValueError, RuntimeError) as error:
                    results.extend({'id': item['id'], 'status': 'failed', 'file': path.name, 'error': str(error)}
                                   for item in entries)
            return {'results': results}

    def execute(self, start, end):
        preview, folder, _ = self.collect(start, end)
        if folder is None:
            raise ValueError('坚果云工作日志目录不可用。')
        evidence = WorkEvidence(self.workspace, folder.parent, self.notes)
        selection = {}
        considered = weak = 0
        issues = {}
        for day in preview['days']:
            if day['journalError']:
                issues[day['day']] = day['journalError']
                continue
            try:
                daily = self.memory_source(day['day'], 'soundlog')
            except (OSError, ValueError):
                daily = None
            ranked = []
            already_logged = current_entries(day['existing'])
            for item in day['items']:
                if item['status'] != 'ready':
                    continue
                considered += 1
                choice = evidence.choose(item, daily)
                if choice:
                    rank, text = choice
                    if not covered_by_log(item['title'], text, already_logged):
                        ranked.append((rank, item['id'], item['version'], item['title'], text))
                else:
                    weak += 1
            distinct = []
            for _, identifier, version, title, text in sorted(ranked, reverse=True):
                if any(same_subject(title, other) for other in distinct):
                    continue
                selection[identifier] = {'version': version, 'text': text}
                distinct.append(title)
                if len(distinct) == 3:
                    break
        report = self.commit(start, end, selection) if selection else {'results': []}
        return {**report, 'considered': considered, 'weak': weak, 'issues': issues}

    def months(self):
        return sorted((path.stem for path in self.destination().glob('*.md')
                       if re.fullmatch(r'\d{4}(?:0[1-9]|1[0-2])', path.stem)
                       and path.is_file() and path.resolve() == path), reverse=True)

    def monthly(self, month):
        if not isinstance(month, str) or not re.fullmatch(r'\d{4}(?:0[1-9]|1[0-2])', month):
            raise ValueError('月份格式无效。')
        path = self.destination() / (month + '.md')
        raw = read_markdown(path)
        if raw is None:
            raise ValueError('该月工作日志不存在。')
        return path, raw

    def read_month(self, month):
        path, raw = self.monthly(month)
        return {'month': month, 'text': raw.removeprefix('\ufeff').replace('\r\n', '\n'),
                'file': path.name, 'version': fingerprint(raw)}

    def save_month(self, month, version, text):
        if not isinstance(text, str) or len(text.encode('utf-8')) > 8 * 1024 * 1024:
            raise ValueError('日志内容过大或格式无效。')
        with self.lock():
            path, original = self.monthly(month)
            if fingerprint(original) != version:
                raise ValueError('文件已在 Obsidian 或坚果云中被修改。当前编辑仍在页面，请先核对外部变更。')
            updated = text.replace('\r\n', '\n')
            if '\r\n' in original and '\n' not in original.replace('\r\n', ''):
                updated = updated.replace('\n', '\r\n')
            if original.startswith('\ufeff'):
                updated = '\ufeff' + updated
            if updated != original:
                atomic(path, updated, mode=stat.S_IMODE(path.stat().st_mode))
                if read_markdown(path) != updated:
                    raise ValueError('写入后未读回相同内容，请核对。')
            return self.read_month(month)

    def obsidian_uri(self):
        vault = self.destination().parent
        if not (vault / '.obsidian').is_dir():
            raise ValueError('坚果云「工作管理」尚不是可用的 Obsidian 库。')
        config = Path.home() / 'Library/Application Support/obsidian/obsidian.json'
        vault_id = vault.name
        if config.is_file():
            entries = json.loads(config.read_text(encoding='utf-8')).get('vaults', {})
            for identifier, entry in entries.items():
                if entry.get('path') and Path(entry['path']).resolve() == vault:
                    vault_id = identifier
                    break
        return 'obsidian://open?' + urlencode({'vault': vault_id})
