"""Resolve program directories separately from registered data locations."""
import json
import os
from pathlib import Path


def programs(code):
    code = Path(code).resolve()
    defaults = {
        'soundlog': code,
        'farmersmemory': code.parent.parent / '05-日常工具/farmersmemory',
        'farmland': code.parent / 'farmland',
    }
    override = os.environ.get('FOD_PROJECTS')
    config = Path(override).expanduser() if override else code.parent / 'FOD/projects.json'
    if not override and not config.exists():
        return defaults
    paths = json.loads(config.read_text(encoding='utf-8'))
    if not isinstance(paths, dict) or any(
        not isinstance(paths.get(key), str) or not paths[key].strip() for key in defaults
    ):
        raise ValueError('FOD 程序目录配置不完整')
    roots = {key: (config.parent / paths[key]).resolve() for key in defaults}
    if roots['soundlog'] != code:
        # Alternate sample roots must never inherit the main installation.
        return defaults
    if len(set(roots.values())) != len(roots):
        raise ValueError('FOD 模块程序目录重复')
    return roots
