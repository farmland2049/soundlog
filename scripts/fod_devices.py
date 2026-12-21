"""Read-only verification of independent backup and restore evidence."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import plistlib
import re
import subprocess

import fod_storage as st
from fod_overview import local, location, ERRORS, MODULES
from soundlog_memory.cold_media import device, identity, check, checked_json

CATEGORIES = MODULES + ('originals','cloudLog','archiveCode','models','settings','launchAgents')


def stamp(raw):
    dt = datetime.fromisoformat(raw)
    check(dt.tzinfo is not None)
    return dt.astimezone(timezone.utc)


def coverage(pipeline, now=None):
    """Verify pinned evidence. Never infer deployment permission from receipts."""
    now = now or datetime.now(timezone.utc)
    rows = {k:{'category':k,'backup':'missing','restore':'missing'} for k in CATEGORIES}
    result = {'rows':list(rows.values()),'device':'unregistered','release':False}
    home = st.settings(st.SOUND).parent.parent
    path = home/'backup-proof.json'
    if not path.exists() and not path.is_symlink():
        return result
    try:
        proof = checked_json(path)
        check(proof['version']==1 and proof['kind']=='independent' and
              re.fullmatch('[A-Za-z0-9_-]{1,80}',proof['batch']))
        checked = stamp(proof['checkedAt'])
        check(checked<=now)
        result['lastCheck'] = checked.astimezone().isoformat(timespec='seconds')
        if now-checked>timedelta(days=7):
            result['device']='stale'
            return result
        try:
            mount = device(proof['device'])
        except FileNotFoundError:
            result['device']='offline'
            return result
        result['device']='matched'
        folder = local(mount,'FOD-Backups/'+proof['batch'])
        for key,row in rows.items():
            entry = proof['coverage'].get(key)
            if entry is None:
                continue
            try:
                manifest = local(folder,key+'/manifest.json')
                check(manifest.is_file() and manifest.stat().st_size<=64*1024*1024)
                raw = manifest.read_bytes()
                sha = hashlib.sha256(raw).hexdigest()
                check(sha==entry['manifestSHA256'])
                meta = json.loads(raw)
                expected = identity(key,location(pipeline,key)) if key in MODULES else proof['sourceIds'][key]
                check(meta['module']==key and meta['version']==1 and entry['sourceId']==expected
                      and entry['batch']==proof['batch'] and entry['uuid']==proof['device']['uuid']
                      and entry['verified'] is True and re.fullmatch('[a-f0-9]{64}',expected))
                if key in MODULES:
                    check(str(location(pipeline,key)) in meta['origins'])
                else:
                    check(meta['sourceId']==expected)
                when = stamp(entry['completedAt'])
                check(when<=checked and now-when<=timedelta(days=7))
                files = meta['files']
                check(isinstance(files,dict) and any(files.values()) and all(
                    name and not Path(name).is_absolute() and '..' not in Path(name).parts
                    and (value is None or re.fullmatch('[0-9a-f]{64}',value))
                    for name,value in files.items()))
                row.update(backup='matched',time=when.astimezone().isoformat(timespec='seconds'))
                restore = entry.get('restore')
                if restore is None:
                    continue
                check(restore['emptyTarget'] is True and when<=stamp(restore['completedAt'])<=checked
                      and restore['batch']==proof['batch'] and restore['manifestSHA256']==sha
                      and restore['uuid']==proof['device']['uuid'] and restore['sourceId']==expected
                      and restore['verified'] is True)
                samples = restore['samples']
                check(isinstance(samples,dict) and samples and all(
                    value and files.get(name)==value for name,value in samples.items()))
                databases = {n for n,h in files.items() if h and n.endswith(('.sqlite','.sqlite3','.db'))}
                check(databases<=samples.keys() and all(restore['integrity'][n]=='ok' for n in databases))
                row['restore']='matched'
            except ERRORS:
                row['restore' if row['backup']=='matched' else 'backup']='invalid'
    except ERRORS+(subprocess.SubprocessError,plistlib.InvalidFileException):
        result['device']='invalid'
    return result
