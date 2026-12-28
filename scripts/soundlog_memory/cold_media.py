"""Read-only identity checks and verified playback for registered offline recordings."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess

import fod_storage as st
from .evidence import digest

ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, OverflowError)


def local(root, relative):
    path = root/relative
    if not path.is_relative_to(root) or path.resolve() != path:
        raise ValueError('路径超出范围或含链接')
    return path


def check(ok):
    if not ok:
        raise ValueError('设备或清单未核实')


def checked_json(path, limit=1024*1024):
    check(path.resolve()==path and path.is_file() and path.stat().st_size<=limit)
    return json.loads(path.read_bytes())


def _disk_info(target):
    result = subprocess.run(['/usr/sbin/diskutil','info','-plist',str(target)],
                            capture_output=True,timeout=4,check=True)
    data = plistlib.loads(result.stdout)
    check(isinstance(data,dict))
    return data


def _physical_external(data):
    check(data.get('Internal') is False and data.get('BusProtocol')!='Disk Image'
          and data.get('SystemImage') is not True)
    stores = data.get('APFSPhysicalStores')
    if isinstance(stores,list) and stores:
        for item in stores:
            check(isinstance(item,dict))
            store_id = item.get('APFSPhysicalStore')
            check(isinstance(store_id,str) and re.fullmatch(r'disk\d+(?:s\d+)?',store_id))
            store = _disk_info(store_id)
            check(store.get('Internal') is False and store.get('BusProtocol')!='Disk Image'
                  and store.get('SystemImage') is not True and store.get('VirtualOrPhysical')!='Virtual')
            whole_id = store.get('ParentWholeDisk')
            if whole_id and whole_id!=store_id:
                check(isinstance(whole_id,str) and re.fullmatch(r'disk\d+',whole_id))
                whole = _disk_info(whole_id)
                check(whole.get('Internal') is False and whole.get('BusProtocol')!='Disk Image'
                      and whole.get('SystemImage') is not True and whole.get('VirtualOrPhysical')!='Virtual')
        return
    check(data.get('VirtualOrPhysical')=='Physical')


def _clean_subdir(value):
    check(isinstance(value,str) and value and not value.startswith('/') and '\\' not in value)
    parts = Path(value).parts
    check(bool(parts) and all(p not in ('','.','..') for p in parts))
    return '/'.join(parts)


def inspect_external_device(mount, *, require_encrypted=True):
    """Validate a mounted physical external volume and return its pinned descriptor."""
    path = Path(mount).expanduser()
    check(path.parent==Path('/Volumes') and path.resolve()==path and path.is_mount())
    data = _disk_info(path)
    uuid = data.get('VolumeUUID')
    check(isinstance(uuid,str) and bool(uuid) and data.get('MountPoint')==str(path))
    if require_encrypted:
        encrypted = any(data.get(k) is True for k in ('Encryption','FileVault','Encrypted'))
        check(encrypted)
    _physical_external(data)
    info = {'mount':str(path),'uuid':uuid}
    if not require_encrypted:
        info['requireEncrypted'] = False
    return info


def device(info):
    """Registration pins a mount point and UUID. Never follow a reused volume name."""
    path = Path(info['mount'])
    check(path.parent==Path('/Volumes') and path.resolve()==path and bool(info['uuid']))
    if not path.is_mount():
        raise FileNotFoundError()
    data = _disk_info(path)
    require_encrypted = info.get('requireEncrypted', True)
    check(isinstance(require_encrypted, bool))
    encrypted = any(data.get(k) is True for k in ('Encryption','FileVault','Encrypted'))
    check(data.get('VolumeUUID')==info['uuid'] and data.get('MountPoint')==str(path)
          and (not require_encrypted or encrypted))
    _physical_external(data)
    return path


def identity(module, root):
    marker = root/st.MARK
    return digest([module,checked_json(marker)['id'] if marker.exists() else str(root)])


def cold_catalog(root):
    path = root/'记忆库/运行/自动管线/cold-audio.json'
    if not path.exists() and not path.is_symlink():
        return {}
    info = checked_json(path,16*1024*1024)
    if 'subdir' in info:
        _clean_subdir(info['subdir'])
    if 'autoOffload' in info:
        check(isinstance(info['autoOffload'], bool))
    check(info['version']==1 and info['sourceId']==identity(st.SOUND,root)
          and info['verified'] is True and isinstance(info['files'],dict)
          and info['device']['uuid'] and all(re.fullmatch('[0-9a-f]{64}',k) and
              isinstance(v,int) and v>0 for k,v in info['files'].items()))
    if 'paths' in info:
        check(isinstance(info['paths'], dict) and all(
            k in info['files'] and _clean_subdir(v) for k, v in info['paths'].items()))
    return info


def open_cold(root,row):
    catalog = cold_catalog(root)
    sha = row['sourceSHA256']
    if sha not in catalog.get('files',{}):
        raise ValueError('原录音不在已归档目录，或文件与原文来源哈希不符')
    subdir = _clean_subdir(catalog.get('subdir', 'FOD-Cold/audio'))
    rel = _clean_subdir(catalog.get('paths', {}).get(sha, sha))
    try:
        mount = device(catalog['device'])
        path = local(mount,f'{subdir}/{rel}')
        check(path.is_file() and path.stat().st_dev==mount.stat().st_dev)
        with_handle = os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW),'rb')
        try:
            initial = os.fstat(with_handle.fileno())
            check(initial.st_size==catalog['files'][sha])
            h = hashlib.sha256()
            for part in iter(lambda:with_handle.read(1024*1024),b''):
                h.update(part)
            check(h.hexdigest()==sha and os.fstat(with_handle.fileno()).st_mtime_ns==initial.st_mtime_ns)
            with_handle.seek(0)
            return with_handle,row,initial.st_size
        except BaseException:
            with_handle.close()
            raise
    except ERRORS+(subprocess.SubprocessError,plistlib.InvalidFileException):
        raise ValueError('请接入已登记的原音盘并核对文件') from None


def busy(path):
    # Do not create a lock for the sake of the status screen.
    try:
        with path.open('rb') as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
    except OSError:
        pass
    return False
