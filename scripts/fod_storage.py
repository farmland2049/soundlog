"""Local storage contract v1. Vendored unchanged in each standalone module."""
import argparse
import hashlib
import json
import os
import plistlib
from pathlib import Path
import shutil
import sqlite3
import tempfile
import uuid

SOUND, MEMORY, FARM = 'soundlog', 'farmersmemory', 'farmland'
REQUIRED = {SOUND: ('录音', '产出', '记忆库'), MEMORY: ('笔记', '运行环境/配置'),
            FARM: ('wiki', 'config', 'raw_text')}
OPTIONAL = {MEMORY: ('个人健康管理', '微信聊天归档', '心迹', '运行环境/客户端归档',
                     '运行环境/统一归档中心/runs', '运行环境/统一归档中心/config.json',
                     '运行环境/统一归档中心/last-run.json', '运行环境/统一归档中心/logs'),
            SOUND: ('资料',)}
MARK = '.fod-data.json'


def settings(module):
    return Path.home()/'Library/Application Support/Farm One Day/locations'/(module+'.json')


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', delete=False) as out:
        json.dump(value, out, ensure_ascii=False, indent=2)
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, path)


def validate(module, root, identity=None):
    root = Path(root).expanduser().absolute()
    if not os.access(root, os.R_OK | os.W_OK | os.X_OK) or not root.is_dir() or root.resolve() != root:
        raise ValueError(f'{module} 数据位置不可用，请重新定位 {root}')
    for name in REQUIRED[module]:
        item = root/name
        if not item.is_dir() or item.resolve() != item or not os.access(item, os.R_OK | os.W_OK | os.X_OK):
            raise ValueError(f'{module} 缺少可读写的 {name} 或路径含链接')
    if module == FARM and not isinstance(read(root/'config/registry.json')['sources'], list):
        raise ValueError('来源登记表无效')
    if module == MEMORY:
        project = read(root/'运行环境/配置/config.json')['projects']['farmers-memory']
        if not isinstance(project.get('path'), str):
            raise ValueError('缺少记忆项目配置')
    if identity is not None:
        if (root/MARK).is_symlink():
            raise ValueError('目录标记不可为链接')
        if module == MEMORY:
            for name in ('运行环境/配置/config.json', '运行环境/配置/memory.db'):
                if (root/name).is_symlink():
                    raise ValueError('记忆配置不可为链接')
        marker = read(root/MARK)
        if (marker['module'], marker['version'], marker['id']) != (module, 1, identity):
            raise ValueError('数据目录身份或版本不匹配，已停止写入')
    return root


def selected(module, default):
    path = settings(module)
    try:
        pointer = read(path)
    except FileNotFoundError:
        if path.is_symlink():
            raise ValueError('数据位置设置损坏')
        return Path(default)
    if not isinstance(pointer, dict) or pointer.get('version') != 1 or not pointer.get('id'):
        raise ValueError('数据位置设置损坏')
    return validate(module, Path(pointer['path']), pointer['id'])


def sound_root(root):
    root = Path(root).resolve()
    # Explicit alternate roots (e.g. test fixtures) stay isolated.
    if root == Path(__file__).resolve().parents[1]:
        return selected(SOUND, root)
    return root


def relocate(module, path, root):
    """Resolve only registered old prefixes, never search unrelated directories."""
    path, root = Path(path), Path(root)
    if not (root/MARK).is_file():
        return path
    meta = read(root/MARK)
    root = validate(module, root, meta['id'])
    for prefix in sorted(meta['origins'], key=len, reverse=True):
        if path.is_relative_to(prefix):
            mapped = root/path.relative_to(prefix)
            if mapped.resolve() != mapped:
                raise ValueError('旧引用越过数据目录或包含链接')
            return mapped
    return path


def sha(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024*1024), b''):
            digest.update(block)
    return digest.hexdigest()


def items(module, root):
    if module == FARM:
        yield from ((p, p.name) for p in root.iterdir() if p.name != MARK)
        desktop = Path.home()/'.farmland'
        if not (root/MARK).exists() and desktop.exists() and not (root/'desktop').exists():
            yield desktop, 'desktop'
    else:
        for name in REQUIRED[module] + OPTIONAL[module]:
            path = root/name
            if path.exists() or path.is_symlink():
                yield path, name


def files(p, name, *, live=False):
    # Only exclude Finder metadata and known build/runtime artifacts while collecting input.
    if p.name == '.DS_Store':
        return
    if live and name in {'记忆库/运行/产品功能/real-e2e/.build', '个人健康管理/佳明同步/.venv'}:
        return
    if live and p.is_symlink() and name == '个人健康管理/记录/2026-10-12-Garmin导入':
        if os.readlink(p) == '../佳明同步/2026-10-12-Garmin导入' and p.is_dir():
            return
    if p.is_symlink():
        raise ValueError('不自动跟随链接 '+name)
    if p.is_dir():
        yield name, p
        for child in p.iterdir():
            yield from files(child, str(Path(name)/child.name), live=live)
    elif p.is_file():
        yield name, p
    else:
        raise ValueError('无法备份 '+name)


def inventory(root):
    return {name: None if p.is_dir() else sha(p)
            for item in root.iterdir() for name, p in files(item, item.name)}


def snapshot(source, dest):
    from contextlib import closing
    # SQLite may need to create shared memory even for a read-only WAL connection.
    # Copy a stable DB + journal set first. Only SQLite's private copy may recover or write.
    def members():
        state = {}
        for suffix in ('', '-wal', '-journal'):
            path = source.with_name(source.name + suffix)
            if path.is_symlink():
                raise ValueError('数据库或日志不能为链接')
            if suffix and not path.exists():
                continue
            if not path.is_file():
                raise ValueError('数据库或日志不是普通文件')
            info = path.stat()
            state[path] = (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        return state

    before = members()
    check_space(dest.parent, [(p, p.name) for p in before] * 2)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        for path in before:
            target = Path(tmp)/path.name
            shutil.copyfile(path, target)
            if sha(target) != sha(path):
                raise ValueError('数据库复制校验失败，请暂停写入后重试')
        if before != members():
            raise ValueError('数据库复制期间有写入，请暂停写入后重试')
        output = Path(tmp)/'snapshot'/source.name
        output.parent.mkdir()
        with closing(sqlite3.connect(Path(tmp)/source.name)) as src, closing(sqlite3.connect(output)) as dst:
            src.backup(dst)
            if dst.execute('pragma integrity_check').fetchall() != [('ok',)]:
                raise ValueError('数据库快照检查失败')
        # Some SQLite builds retain empty WAL and SHM files even after close.
        # Publish only the self-contained database, preserving its original journal mode.
        wal = output.with_name(output.name + '-wal')
        if wal.exists() and wal.stat().st_size:
            raise ValueError('数据库快照仍有未合并日志')
        output.rename(dest)


# Estimate target allocation including small files, directories and working space.
RESERVE = 256 * 1024**2


def check_space(target, inputs=(), *, live=False):
    block = max(4096, os.statvfs(target).f_frsize)
    size = 0
    for base, name in inputs:
        for _, item in files(base, name, live=live):
            n = item.stat().st_size if item.is_file() else 0
            size += max(1, (n + block - 1) // block) * block
    needed = size + max(RESERVE, size // 20)
    free = shutil.disk_usage(target).free
    if free < needed:
        raise ValueError(f'目标盘空间不足，预计需要 {needed/2**30:.2f} GiB（含余量），'
                         f'可用 {free/2**30:.2f} GiB。请更换位置或释放空间。')
    return needed, free


def log_mismatches(config, stdout, stderr=None):
    return bool(config) and (config.get('StandardOutPath') != str(stdout)
                             or config.get('StandardErrorPath') != str(stderr or stdout))


def check_jobs(module, root):
    jobs = {}
    if module == SOUND:
        runtime = root/'记忆库/运行/自动管线'
        jobs['local.soundlog.daily-delivery'] = (runtime/'daily-runs/launchd.log',)
        jobs['local.soundlog.mount-monitor'] = (runtime/'mount-monitor.log',)
    if module == MEMORY:
        logs = root/'运行环境/统一归档中心/logs'
        jobs['com.qqiang.basicmemory.daily-archive'] = (logs/'launchd-stdout.log', logs/'launchd-stderr.log')
    for label, paths in jobs.items():
        plist = Path.home()/'Library/LaunchAgents'/(label+'.plist')
        if plist.is_file():
            try:
                config = plistlib.loads(plist.read_bytes())
                if log_mismatches(config, *paths):
                    print(f'提示：{label} 日志仍指向其他位置，请重新保存相应调度或重装该启动项。')
            except (OSError, ValueError, plistlib.InvalidFileException):
                print(f'无法检查启动项 {label}，请核对配置。')


def transfer(module, src, dest, restore=False, *, reuse=None):
    src, dest = Path(src).resolve(), Path(dest).expanduser().resolve()
    if dest.exists() or dest.is_relative_to(src) or not dest.parent.is_dir():
        raise ValueError('请选择已有父目录下全新的目标路径，不能位于源目录内')
    if restore:
        meta = read(src/'manifest.json')
        if (meta['version'], meta['module']) != (1, module):
            raise ValueError('备份版本或模块不符')
        if (src/'data').is_symlink() or not (src/'data').is_dir():
            raise ValueError('备份校验失败')
        inputs = [(src/'data', '')]
    else:
        validate(module, src)
        inputs = list(items(module, src))
        origins = read(src/MARK)['origins'] if (src/MARK).exists() else []
        meta = dict(module=module, version=1, origins=list(dict.fromkeys(origins+[str(src)])))
        if module == MEMORY:
            meta['garminAlias'] = (src/'个人健康管理/记录/2026-10-12-Garmin导入').is_symlink()
    if any(dest.is_relative_to(p.resolve()) for p, _ in inputs):
        raise ValueError('目标与源位置重叠')
    if reuse is None:
        check_space(dest.parent, inputs, live=not restore)
    else:
        check_space(dest.parent)
    expected_files = ({k: v for k, v in meta['files'].items() if Path(k).name != '.DS_Store'}
                      if restore else None)
    if restore and inventory(src/'data') != expected_files:
        raise ValueError('备份校验失败')
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp)/'stage'
        out = stage if restore else stage/'data'
        out.mkdir(parents=True, mode=0o700)
        for base, name in inputs:
            for rel, p in files(base, name, live=not restore):
                target = out/rel
                if not target.is_relative_to(out) or target.resolve() != target:
                    raise ValueError('目标路径越界')
                if p.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                if not restore and p.name.endswith(('-wal', '-shm', '-journal')):
                    db = p.with_name(p.name.rsplit('-', 1)[0])
                    if db.suffix in ('.db', '.sqlite', '.sqlite3') and db.is_file():
                        continue
                if not restore and p.suffix in ('.db', '.sqlite', '.sqlite3'):
                    snapshot(p, target)
                else:
                    if reuse is None or not reuse(p, target, rel):
                        if reuse is not None:
                            check_space(target.parent, [(p, p.name)])
                        shutil.copy2(p, target)
                    if sha(target) != sha(p):
                        raise ValueError('复制校验失败 '+rel)
        actual = inventory(out)
        if restore:
            if actual != expected_files:
                raise ValueError('恢复校验失败')
            validate(module, out)
            write(out/MARK, dict(module=module, version=1, id=uuid.uuid4().hex, origins=meta['origins']+[str(dest)]))
            if module == MEMORY:
                bind_notes(out, dest)
                alias = out/'个人健康管理/记录/2026-10-12-Garmin导入'
                target = Path('../佳明同步/2026-10-12-Garmin导入')
                if meta.get('garminAlias') and (alias.parent/target).is_dir():
                    alias.symlink_to(target)
        else:
            write(stage/'manifest.json', dict(meta, files=actual))
        if dest.exists():
            raise ValueError('目标已存在')
        stage.rename(dest)
    return dest


def bind_notes(root, target):
    config = root/'运行环境/配置/config.json'
    doc = read(config)
    notes = str(target/'笔记')
    doc['projects']['farmers-memory']['path'] = notes
    # Only run on a staged restore or on a verified, user-selected copy.
    db = config.with_name('memory.db')
    if db.is_file():
        from contextlib import closing
        with closing(sqlite3.connect(db)) as connection, connection:
            columns = {c[1] for c in connection.execute('pragma table_info(project)')}
            if {'name', 'path'} <= columns:
                connection.execute('UPDATE project SET path=? WHERE name=? AND path<>?',
                                   (notes, 'farmers-memory', notes))
    write(config, doc)


def local_module():
    folder = Path(__file__).resolve().parent
    if folder.name == 'program':
        return FARM, folder.parent/'knowledge'
    if folder.name == '统一归档中心':
        return MEMORY, folder.parents[1]
    return SOUND, folder.parent


def main():
    parser = argparse.ArgumentParser(description='查看、检查、备份和恢复本模块数据。切换前请关闭程序和后台任务。')
    parser.add_argument('action', choices=['show','inspect','check','backup','restore','select','default'])
    parser.add_argument('paths', nargs='*', type=Path)
    args = parser.parse_args()
    module, default = local_module()
    action = args.action
    count = {'show':0, 'inspect':0, 'default':0, 'restore':2}.get(action, 1)
    if len(args.paths) != count:
        parser.error(f'{action} 需要 {count} 个路径')
    if action == 'inspect':
        root = selected(module, default)
        validate(module, root)
        check_jobs(module, root)
        count = total = 0
        for base, name in items(module, root):
            for _, p in files(base, name, live=True):
                if p.is_file():
                    count += 1
                    total += p.stat().st_size
        print(f'{module}  {root}\n备份候选 {count} 个文件，约 {total / 2**30:.2f} GiB')
    elif action == 'restore':
        print(transfer(module, *args.paths, restore=True))
    elif action == 'backup':
        print(transfer(module, selected(module, default), args.paths[0]))
    elif action in ('select', 'check'):
        root = args.paths[0].expanduser().resolve()
        check_space(root)
        if action == 'check' and root == default:
            print(validate(module, root))
            return
        meta = read(root/MARK)
        if not meta.get('id'):
            raise ValueError('缺少数据标记')
        validate(module, root, meta['id'])
        if module == SOUND:
            state = root/'记忆库/运行/自动管线/state.json'
            if state.is_file() and read(state).get('state') != 'idle':
                raise ValueError('存在未完成的分析任务，暂不能切换')
        if action == 'select':
            if module == MEMORY:
                bind_notes(root, root)
            if str(root) not in meta['origins']:
                meta['origins'].append(str(root))
                write(root/MARK, meta)
            write(settings(module), dict(version=1, id=meta['id'], path=str(root)))
        print(root)
        check_jobs(module, root)
    elif action == 'default':
        validate(module, default)
        check_space(default)
        settings(module).unlink(missing_ok=True)
        print(default)
        check_jobs(module, default)
    else:
        print(selected(module, default))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, sqlite3.Error) as error:
        raise SystemExit('操作已停止，'+str(error))
