"""Version-bound editorial cards drawn from reviewed Soundlog facts."""
import re


def edit_cards(previous, edits, facts, catalog):
    cards = {key: card for key, card in previous.items()
             if all(catalog.get(day) == bundle for day, bundle in card['bundles'].items())}
    for key, item in edits.items():
        if not re.fullmatch(r'[a-z][a-z0-9-]{0,63}', key):
            raise ValueError('阅读卡编号无效')
        if item is None:
            cards.pop(key, None)
            continue
        kind = item.get('kind')
        fields = {'quote': ('quote', 'context', 'reading'), 'choice': ('options', 'focus'),
                  'wish': ('reason', 'nextStep')}
        if kind not in fields:
            raise ValueError('阅读卡类型无效')
        content = {}
        for name in ('title', *fields[kind]):
            value = item.get(name)
            if name == 'options':
                if not isinstance(value, list) or len(value) < 2 or not all(isinstance(x,str) and x.strip() for x in value):
                    raise ValueError('抉择卡至少需要两个有依据的方案')
            elif not isinstance(value, str) or not value.strip():
                raise ValueError('阅读卡正文缺失')
            content[name] = value
        entries = []
        bundles = {}
        for step in item.get('history', []):
            ids = step['factIds']
            if not ids or any(i not in facts for i in ids) or not step.get('text'):
                raise ValueError('每次进展必须引用已交付记录')
            dates = {facts[i]['date'] for i in ids}
            if len(dates) != 1:
                raise ValueError('每次进展只能对应一个日期')
            day = dates.pop()
            bundles[day] = catalog[day]
            entries.append({'date':day, 'text':step['text'], 'factIds':ids})
        if not entries:
            raise ValueError('阅读卡缺少来源')
        if kind == 'quote' and not any(content['quote'] in e['quote'] for step in entries
                for fid in step['factIds'] for e in facts[fid]['evidence']):
            raise ValueError('摘句须逐字来自引用的机器稿')
        cards[key] = {**content, 'kind':kind, 'history':sorted(entries,key=lambda row:row['date']), 'bundles':bundles}
    return cards


def for_reader(cards, catalog):
    result = []
    for card in cards.values():
        if any(catalog.get(day) != bundle for day, bundle in card['bundles'].items()):
            continue
        result.append({**{k:v for k,v in card.items() if k not in ('bundles','history')},
                       'history':[{'date':r['date'],'text':r['text']} for r in card['history']]})
    return sorted(result, key=lambda row: row['history'][-1]['date'], reverse=True)
