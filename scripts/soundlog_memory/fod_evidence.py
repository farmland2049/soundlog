"""Select conservative, verifiable work facts from local artifacts and audio transcripts."""
from collections import Counter
from difflib import SequenceMatcher
from html.parser import HTMLParser
from pathlib import Path
import re
from xml.etree import ElementTree
from zipfile import ZipFile, BadZipFile

from .basic_memory_daily import read_sources
from .fod_calendar import normalized, plain

WORD = re.compile(r'[a-z][a-z0-9_-]{2,}|[\u3400-\u9fff]{2,}')
DATE_TITLE = re.compile(r'^#{1,6}\s+(\d{4}-\d{2}-\d{2})\b', re.M)
EVIDENCE_ID = re.compile(r'ev-[a-f0-9]{12,40}')
REF = re.compile(r'`([^`\n]+)`|\[[^\]\n]+\]\(([^)\n]+)\)')
ACTION = re.compile(r'完成|形成|交付|验证|校核|确定|决定|核对|整理|评审|研讨|讨论|分析|发现|定位|修复|发布|范围|结论|指标|需求|验收|边界')
FACT_DETAIL = re.compile(r'完成|形成|交付|验证|校核|确定|决定|核对|整理|评审|对照|覆盖|提出|纳入|修改|接入|替换|通过|建议|发现|定位|修复|发布|采用|保留|同步|[≥≤%]|\d+\s*(?:项|份|组|处|条|个|版|页|套)')
ROUTINE = re.compile(r'^(?:定时归档|日结归档|已安装.*巡检|[^：。]{0,15}只读巡检|启动检查|检查更新|测试消息)')
CATALOG = re.compile(r'^(?:最后更新|更新日期|记录位置|文件路径|状态：|版本记录|版权|来源链接|目录)$')
ALLOWED = {'.md', '.txt', '.docx', '.html', '.htm'}
SKIP = {'venv', 'node_modules', '.git', '录音', '个人健康管理', '微信聊天归档', '心迹'}
MAX_ARTIFACT = 3 * 1024 * 1024


def same_subject(left, right):
    left, right = normalized(left), normalized(right)
    if not left or not right:
        return False
    match = SequenceMatcher(None, left, right).find_longest_match(0, len(left), 0, len(right))
    return match.size >= 10 and match.size >= .55 * min(len(left), len(right))


def covered_by_log(title, text, existing):
    detail = text.partition('。')[2].split('。（核对：', 1)[0]
    title_words, detail_words = set(terms(title)), set(terms(detail))
    numbers = set(re.findall(r'(?<![a-zA-Z])\d+(?:\.\d+)?', detail))
    for line in existing:
        prior = set(terms(line))
        title_share = len(title_words & prior) / max(1, len(title_words))
        detail_share = len(detail_words & prior) / max(1, len(detail_words))
        shared_numbers = numbers.intersection(re.findall(r'(?<![a-zA-Z])\d+(?:\.\d+)?', line))
        if len(title_words & prior) >= 7 and (
            (title_share >= .50 and detail_share >= .25)
            or (title_share >= .33 and detail_share >= .46)
            or (title_share >= .30 and detail_share >= .26 and len(shared_numbers) >= 2)
        ):
            return True
    return False


def references(lines):
    result = []
    for line in lines:
        if not re.match(r'^\s*-\s*(?:文件/提交路径|文件路径|成果路径|原始资料|原件|证据文件)[：:]', line):
            continue
        for match in REF.finditer(line):
            value = match[1] or match[2]
            if Path(value).suffix.casefold() in ALLOWED:
                result.append(value)
    return list(dict.fromkeys(result))


def terms(value):
    counts = Counter()
    for word in WORD.findall(value.casefold()):
        if word.isascii():
            counts[word] += 1
        else:
            counts.update(word[index:index+2] for index in range(len(word)-1))
            counts.update(word[index:index+3] for index in range(len(word)-2))
    return counts


class TextHTML(HTMLParser):
    blocks = {'p', 'li', 'h1', 'h2', 'h3', 'h4', 'td'}
    hidden = {'script', 'style', 'svg', 'template'}
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.suppressed = 0
        self.fragments = []

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden:
            self.suppressed += 1
        elif tag in self.blocks and not self.suppressed:
            self.fragments.append('\n')

    def handle_endtag(self, tag):
        if tag in self.hidden and self.suppressed:
            self.suppressed -= 1
        elif tag in self.blocks and not self.suppressed:
            self.fragments.append('\n')

    def handle_data(self, text):
        if not self.suppressed:
            self.fragments.append(text)


def resolve_artifact(value, roots):
    requested = Path(value)
    for candidate in ([requested] if requested.is_absolute() else [root / requested for root in roots]):
        path = candidate.resolve()
        if path.suffix.casefold() not in ALLOWED or not path.is_file():
            continue
        if not any(path.is_relative_to(root) for root in roots):
            continue
        if any(part.startswith('.') or part.casefold() in SKIP for part in path.relative_to(next(
            root for root in roots if path.is_relative_to(root)
        )).parts):
            continue
        return path
    return None


def artifact_text(path):
    if path.stat().st_size > MAX_ARTIFACT:
        return ''
    ext = path.suffix.casefold()
    if ext == '.docx':
        with ZipFile(path) as archive:
            member = archive.getinfo('word/document.xml')
            if member.file_size > MAX_ARTIFACT:
                return ''
            document = ElementTree.fromstring(archive.read(member))
        namespace = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
        return '\n'.join(''.join(node.text or '' for node in paragraph.iter(namespace+'t'))
                         for paragraph in document.iter(namespace+'p'))
    text = path.read_text(encoding='utf-8-sig')
    if ext in ('.html', '.htm'):
        parser = TextHTML()
        parser.feed(text)
        return ''.join(parser.fragments)
    return text


def excerpts(text, day):
    headings = list(DATE_TITLE.finditer(text))
    if headings:
        regions = [(match.end(), headings[index+1].start() if index+1 < len(headings) else len(text))
                   for index, match in enumerate(headings) if match[1] == day]
        if regions:
            text = '\n'.join(text[start:end] for start,end in regions)
        elif len(headings) >= 2:
            return []
    lines = []
    fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith(('```', '~~~')):
            fenced = not fenced
            continue
        if fenced or line.lstrip().startswith(('#', '<!', '![', '|')):
            continue
        line = re.sub(r'^\s*[-*+]\s+', '', plain(line)).strip()
        if CATALOG.fullmatch(line) or line.startswith(('http://', 'https://', '[[', '来源 ', '来源：', '参考资料', '原件路径')):
            continue
        for phrase in re.split(r'(?<=[。！？])\s*', line):
            phrase = phrase.strip()
            if 24 <= len(phrase) <= 300:
                lines.append(phrase)
    return lines


def best_excerpt(candidates, anchor, context, *, recording=False):
    target = terms(anchor + ' ' + context)
    title = terms(anchor)
    best = None
    for phrase in candidates:
        words = set(terms(phrase))
        title_overlap = words.intersection(title)
        overlap = words.intersection(target)
        long = sum(len(word) >= 3 for word in overlap)
        if len(overlap) < (7 if recording else 5) or long < 1:
            continue
        if len(title_overlap) < 2 and len(overlap) < 11:
            continue
        detail = words.difference(title)
        if len(detail) < 7 or recording and not ACTION.search(phrase):
            continue
        action = bool(ACTION.search(phrase))
        score = min(len(overlap), 27) + min(len(title_overlap), 10) * 1.5 + 4 * action + min(len(detail), 20) * .25
        if best is None or score > best[0]:
            best = score, phrase
    return best


class WorkEvidence:
    def __init__(self, workspace, vault, notes):
        self.roots = tuple({path.resolve() for path in (workspace, vault) if path is not None})
        self.notes = notes
        self.documents = {}
        self.recordings = {}

    def document(self, value, day):
        path = resolve_artifact(value, self.roots)
        if path is None:
            return None
        try:
            if path not in self.documents:
                self.documents[path] = artifact_text(path)
            return path, excerpts(self.documents[path], day)
        except (OSError, ValueError, KeyError, BadZipFile, ElementTree.ParseError):
            return None

    def recording(self, day, daily):
        if self.notes is None:
            return []
        if day not in self.recordings:
            try:
                _, archive = read_sources(self.notes, day)
                ids = set(EVIDENCE_ID.findall(daily or ''))
                self.recordings[day] = [
                    row['text'].strip() for row in archive['utterances']
                    if row.get('id') in ids and isinstance(row.get('text'), str)
                    and 24 <= len(row['text'].strip()) <= 220
                ]
            except (OSError, ValueError, KeyError, TypeError):
                self.recordings[day] = []
        return self.recordings[day]

    def choose(self, item, daily):
        title, text, day = item['title'], item['text'], item['day']
        if ROUTINE.search(title) or not ACTION.search(title + text):
            return None
        hits = []
        for reference in item.get('references', []):
            document = self.document(reference, day)
            if document is None:
                continue
            path, phrases = document
            if path.name.casefold() in {'index.md', '_index.md'}:
                continue
            match = best_excerpt((phrase for phrase in phrases if FACT_DETAIL.search(phrase)), title, text)
            if match:
                score, phrase = match
                kind = '页面说明' if path.suffix.casefold() in ('.html', '.htm') else '原件'
                hits.append((score + 10, phrase, kind + ' ' + path.name))
        if any(source['kind'] == 'soundlog' for source in item['sources']):
            match = best_excerpt(self.recording(day, daily), title, text, recording=True)
            if match:
                score, phrase = match
                hits.append((score, phrase, '录音转写'))
        if not hits:
            return None
        score, phrase, source = max(hits)
        label = re.split(r'[。！？\n]', title, maxsplit=1)[0][:90].strip(' ：:，；')
        if source == '录音转写':
            summary = f'{label}。录音讨论原话：“{phrase}”'
        else:
            prefix = '页面说明：' if source.startswith('页面说明 ') else ''
            summary = f'{label}。{prefix}{phrase.rstrip("。")}。（核对：{source}）'
        return score, summary
