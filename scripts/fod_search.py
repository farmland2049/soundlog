"""Local, opt-in work excerpts. Only the separate review flow can grant access."""
from datetime import date
import hashlib
import json
import math
import re
import secrets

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


BLOCKED = re.compile(r"""
    私人|私密|未分类|非工作|混合内容|个人生活
    |(?<!数据)(?<!本地)隐私(?!安全|保护|合规|计算|设计|策略|架构|模式|边界|门禁|隔离|机制)
    |(?<![A-Za-z])unclassified\d*(?![A-Za-z])
    |(?<![A-Za-z])mixed(?:[\s_-]*(?:content|scope|note|notes|entry|entries|record|records|topic|topics)|\d+)(?![A-Za-z])
    |(?:scope|visibility|classification|tag)\s*[:=]\s*mixed(?![A-Za-z])
    |(?<![A-Za-z])personal(?:[\s_-]*(?:life|diary|journal|matter|matters|note|notes|privacy|health|family|finance|chat|record|records)|\d+)(?![A-Za-z])
    |(?:scope|visibility|classification|tag)\s*[:=]\s*personal(?![A-Za-z])
    |(?<![A-Za-z])private\d*(?![A-Za-z])(?!
        \s*(?:func|var|let|class|struct|enum|protocol|extension|init|set|method|methods|property|properties|field|fields|member|members|api|apis|key|keys|cloud|network|subnet|ip|vlan|endpoint|endpoints|repo|repository|branch|build|copy|copies|cache|model|models|runtime|server|service|channel|directory|folder)(?![A-Za-z])
        |\s*(?:方法|变量|属性|字段|接口|成员|函数|类型|修饰|密钥|网络|部署|分支|仓库|副本|目录|模型|服务)
    )
    |[\x00-\x1f\u202a-\u202e\u2066-\u2069]
""", re.I | re.X)


def stamp(path):
    require(path.resolve()==path)
    s = path.stat()
    return (s.st_dev,s.st_ino,s.st_mtime_ns,s.st_ctime_ns,s.st_size)


class Reader:
    """One budget per source per request. Cache only during that request."""
    def __init__(self, root, watch=None):
        self.watch = watch
        self.root = root
        self.remaining = LIMIT
        self.cache = {}
        self.by_id = {}

    def read(self, relative, *, lines=False):
        path = local(self.root, relative)
        if path not in self.cache:
            require(path.is_file() and path.stat().st_size <= self.remaining)
            before = stamp(path)
            with path.open('rb') as stream:
                data = stream.read(self.remaining + 1)
            require(before==stamp(path))
            if self.watch is not None:
                self.watch[path]=before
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
        if sha not in self.by_id:
            index = {item['id']: item for item in package['utterances']}
            require(len(index)==len(package['utterances']))
            self.by_id[sha] = index
        row = self.by_id[sha][evidence]
        for flag in ('scope','visibility','classification'):
            require(flag not in row or row[flag] in ('work','工作'))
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
        blocked = set()
        for line in lines[:20]:
            if re.match(r'^(?:scope|visibility|classification|分类|范围)\s*[:：]',line,re.I):
                require(re.split(r'[:：]',line,1)[1].strip() in ('work','工作'))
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
            elif active:
                if BLOCKED.search(line):
                    blocked.add(active)
                if i == number:
                    owner = active
        require(active is None and owner and owner == spec['entry'] and owner not in blocked and not BLOCKED.search(owner))
        text = lines[number-1]
        require(text.startswith(('- 做了什么：', '- 关键决策：')))
        ref = {'day':day,'entry':owner,'line':number}
        relation = re.search(r' \[来源录音 (ev-[a-f0-9]{24})\]$', text)
        if relation:
            ref['derivedFrom'] = relation.group(1)
        return text, sha, ref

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
        # Explicit exclusions take precedence even in an otherwise eligible file.
        require(not BLOCKED.search(text))
        ref['version'] = sha
        # Bind to this location as well as the document, source and exact segment.
        key = digest([str(self.root), module, spec, ref, text])
        return key, text, ref


def search(pipeline, request, watch=None):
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
            reader = Reader(location(pipeline, module),watch)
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
            group['hits'].append({'text': text, 'ref': ref, 'key': key})
    originals = {hit['ref']['evidence']:hit for group in groups for hit in group['hits']
                 if 'evidence' in hit['ref']}
    for group in groups:
        for hit in group['hits'][:]:
            original = originals.get(hit['ref'].get('derivedFrom'))
            if original:
                original.setdefault('related', []).append(hit)
                group['hits'].remove(hit)
                group['merged'] = group.get('merged',0) + 1
    return {'groups': groups, 'revision': digest(rows)}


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
            approved.append({'module':module, 'selection':spec, 'fingerprint':key, 'grantId':secrets.token_hex(16)})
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
