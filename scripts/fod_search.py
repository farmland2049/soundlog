"""Local, opt-in work excerpts. HTTP clients can search but cannot change scope."""
from datetime import date
import hashlib
import json
import math
import re

from fod_overview import ERRORS, MODULES, local, location
import fod_storage as st
from soundlog_memory.evidence import digest

MAX_SELECTIONS = 150
MAX_HITS = 12
LIMIT = 128 * 1024 * 1024


def scope_file():
    return st.settings(st.SOUND).parent.parent/'work-scope.json'


def require(condition):
    if not condition:
        raise ValueError('工作范围或出处无效')


def scope():
    path = scope_file()
    if not path.exists() and not path.is_symlink():
        return []
    require(path.resolve() == path and path.is_file() and path.stat().st_size <= 256*1024)
    data = json.loads(path.read_bytes())
    rows = data['approved']
    require(data['version'] == 1 and isinstance(rows, list) and len(rows) <= MAX_SELECTIONS)
    require(all(row['module'] in MODULES for row in rows))
    return rows


class Reader:
    """One budget per source per request. Cache only during that request."""
    def __init__(self, root):
        self.root = root
        self.remaining = LIMIT
        self.cache = {}

    def read(self, relative, *, lines=False):
        path = local(self.root, relative)
        if path not in self.cache:
            require(path.is_file() and path.stat().st_size <= self.remaining)
            with path.open('rb') as stream:
                data = stream.read(self.remaining + 1)
            self.remaining -= len(data)
            require(self.remaining >= 0)
            content = data.decode('utf-8').splitlines() if lines else json.loads(data)
            self.cache[path] = (content, hashlib.sha256(data).hexdigest())
        return self.cache[path]

    def audio(self, spec):
        require(set(spec) == {'day', 'evidence'})
        day = date.fromisoformat(spec['day']).isoformat()
        evidence = spec['evidence']
        require(re.fullmatch(r'ev-[a-f0-9]{24}', evidence))
        folder = '产出/每日录音归档/'
        index, _ = self.read(folder+'latest.json')
        entry = index['days'][day]
        require(re.fullmatch(day+r'/[a-f0-9]{64}\.json', entry['path']))
        package, sha = self.read(folder+entry['path'])
        require(sha == entry['sha256'] and package['date'] == day)
        row, = [item for item in package['utterances'] if item['id'] == evidence]
        fields = ('sourceSHA256', 'sourceFile', 'startOffsetSeconds', 'endOffsetSeconds', 'start', 'end', 'text')
        require('ev-'+digest({key: row[key] for key in fields})[:24] == evidence)
        audio = row['sourceSHA256']
        require(re.fullmatch('[0-9a-f]{64}', audio) and package['sources'][audio]['sourceSHA256'] == audio)
        start, end = row['startOffsetSeconds'], row['endOffsetSeconds']
        require(0 <= start < end and math.isfinite(end))
        return row['text'], sha, {'day': day, 'evidence': evidence, 'audio': audio, 'start': start, 'end': end}

    def ledger(self, spec):
        require(set(spec) == {'day', 'entry', 'line'})
        day = date.fromisoformat(spec['day']).isoformat()
        lines, sha = self.read('笔记/工作日结/'+day+'.md', lines=True)
        number = spec['line']
        require(type(number) is int and 0 < number <= len(lines))
        active = owner = None
        seen = set()
        for i, line in enumerate(lines, 1):
            if '<!-- entry:' in line:
                marker = re.fullmatch(r'<!-- entry:([a-zA-Z0-9._:-]{1,160}):(start|end) -->', line)
                require(marker)
                key, flag = marker.groups()
                if flag == 'start':
                    require(active is None and key not in seen)
                    active = key
                    seen.add(key)
                else:
                    require(active == key)
                    active = None
            elif i == number:
                owner = active
        require(active is None and owner and owner == spec['entry'])
        text = lines[number-1]
        require(text.startswith(('- 做了什么：', '- 关键决策：')))
        return text, sha, {'day': day, 'entry': owner, 'line': number}

    def paper(self, spec):
        require(set(spec) == {'source', 'file', 'line'})
        registry, _ = self.read('config/registry.json')
        sources = registry['sources']
        src, = [row for row in sources if row['id'] == spec['source']]
        require(src['enabled'] is True and src['tag'] == '工作')
        folder = src['raw_text_subfolder']
        require(re.fullmatch(r'[\w-]+', folder) and re.fullmatch(r'[\w-]+', src['id']))
        require(sum(row['raw_text_subfolder'] == folder for row in sources) == 1)
        filename = spec['file']
        require(filename.endswith('.extracted.txt') and all(part not in ('', '.', '..') for part in filename.split('/')))
        lines, sha = self.read('raw_text/'+folder+'/'+filename, lines=True)
        number = spec['line']
        require(type(number) is int and 0 < number <= len(lines))
        page = None
        for line in reversed(lines[:number]):
            if line.strip().startswith('['):
                anchor = re.match(r'^\[page ([1-9]\d{0,5})\]', line.strip(), re.I)
                require(anchor)
                page = int(anchor.group(1))
                break
        require(page)
        return lines[number-1], sha, {'source': src['id'], 'page': page, 'line': number}

    def resolve(self, module, spec):
        method = {st.SOUND: self.audio, st.MEMORY: self.ledger, st.FARM: self.paper}[module]
        text, sha, ref = method(spec)
        require(isinstance(text, str) and text.strip() and len(text) <= 800)
        require(not any(tag in text for tag in ('<!--', '[[', '](', '://', '/Users/', '/Volumes/')))
        ref['version'] = sha
        # Bind to this location as well as the document, source and exact segment.
        key = digest([str(self.root), module, spec, ref, text])
        return key, text, ref


def search(pipeline, request):
    require(isinstance(request, dict) and set(request) in ({'query'}, {'query', 'modules'}))
    modules = request.get('modules', list(MODULES))
    require(isinstance(modules, list) and 1 <= len(modules) <= len(MODULES))
    require(all(m in MODULES for m in modules) and len(set(modules)) == len(modules))
    query = request['query']
    require(isinstance(query, str) and 0 < len(query) <= 80 and query.strip())
    words = query.casefold().split()
    try:
        rows = scope()
    except ERRORS:
        return {'groups': [{'module': m, 'state': 'invalid', 'hits': []} for m in modules]}
    groups = []
    for module in modules:
        group = {'module': module, 'state': 'offline', 'hits': []}
        groups.append(group)
        try:
            reader = Reader(location(pipeline, module))
        except ERRORS:
            continue
        group['state'] = 'unapproved'
        seen = set()
        for row in rows:
            if row['module'] != module:
                continue
            try:
                key, text, ref = reader.resolve(module, row['selection'])
                require(key == row['fingerprint'])
            except ERRORS + (IndexError,):
                group['state'] = 'partial'
                continue
            if group['state'] == 'unapproved':
                group['state'] = 'ready'
            identity = ref.get('evidence', key)
            if identity in seen or not all(word in text.casefold() for word in words):
                continue
            seen.add(identity)
            if len(group['hits']) >= MAX_HITS:
                group['truncated'] = True
                break
            group['hits'].append({'text': text, 'ref': ref})
    return {'groups': groups}


def main():
    import argparse
    import fcntl
    from pathlib import Path
    from soundlog_memory.pipeline import Pipeline

    parser = argparse.ArgumentParser(description='逐项预览工作片段。默认只预览，工作范围保存在本机用户设置。')
    parser.add_argument('selections', type=Path, help='仅含 module 和 selection 的 JSON 数组')
    parser.add_argument('--replace', action='store_true', help='交互确认后整体替换本机工作范围，空数组可撤回')
    args = parser.parse_args()
    try:
        path = scope_file()
        before = scope()
        items = json.loads(args.selections.read_bytes())
        require(isinstance(items, list) and len(items) <= MAX_SELECTIONS)
        pipeline = Pipeline(Path(__file__).resolve().parents[1], read_only=True)
        approved = []
        for i, row in enumerate(items, 1):
            require(set(row) == {'module','selection'} and row['module'] in MODULES)
            module, spec = row['module'], row['selection']
            key, text, ref = Reader(location(pipeline,module)).resolve(module,spec)
            print(i, module, json.dumps(ref, ensure_ascii=False), json.dumps(text, ensure_ascii=False))
            if args.replace:
                require(input('此片段完整属于工作范围？输入 yes 继续，其他输入取消整批操作。') == 'yes')
            approved.append({'module':module, 'selection':spec, 'fingerprint':key})
        data = {'version':1, 'approved':approved}
        require(len(json.dumps(data, indent=2).encode()) <= 256*1024)
        print(f'现有 {len(before)} 项，拟保留 {len(approved)} 项。')
        if not args.replace:
            return
        require(input('输入 replace 替换整个范围，其他输入取消。') == 'replace')
        require(path.resolve() == path)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with local(path.parent, 'scope.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            require(before == scope())
            st.write(path, data)
        print('本机工作范围已更新。')
    except ERRORS + (EOFError,):
        parser.error('未完成。请检查片段位置、来源、格式、权限或确认输入。')


if __name__ == '__main__':
    main()
