"""Shared date sections for the monthly work log."""
from pathlib import Path
import re


WORK_DAY = re.compile(r'^[ \t]*(?:#{1,6}[ \t]+)?(\d{4}-\d{2}-\d{2}|\d{8}|\d{4})[ \t]*$', re.M)


def default_work_root():
    matches = sorted(Path.home().glob('Library/CloudStorage/坚果云-*/工作管理'))
    if len(matches) != 1:
        raise ValueError('无法唯一定位坚果云「工作管理」目录。')
    return matches[0].resolve()


def default_folder():
    matches = sorted(Path.home().glob('Library/CloudStorage/坚果云-*/工作管理/工作日志'))
    if len(matches) != 1:
        raise ValueError('无法唯一定位坚果云「工作管理 / 工作日志」。')
    return matches[0].resolve()


def default_meeting_minutes_folder():
    return default_work_root() / '会议纪要'


def sections(text, year):
    headings = list(WORK_DAY.finditer(text))
    for index, heading in enumerate(headings):
        label = heading[1]
        if len(label) == 4:
            day = f'{year}-{label[:2]}-{label[2:]}'
        elif len(label) == 8:
            day = f'{label[:4]}-{label[4:6]}-{label[6:]}'
        else:
            day = label
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        yield day, label, heading.end(), end
