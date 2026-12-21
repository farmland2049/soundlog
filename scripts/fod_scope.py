"""Local scope editor. Only short-lived server-issued handles cross the UI."""
from collections import OrderedDict
from datetime import date
import fcntl
import io
import json
import math
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import threading
import time
import wave

import fod_storage as st
from fod_overview import ERRORS, MODULES, local, location
from fod_search import stamp, Reader, MAX_SELECTIONS, require, scope, scope_file
from soundlog_memory.audio_access import open_verified
from soundlog_memory.evidence import digest

PAGE = 20


def revision():
    return digest(scope())


def selections(reader, module, day):
    if module == st.SOUND:
        base = '产出/每日录音归档/'
        index, _ = reader.read(base+'latest.json')
        entry = index['days'].get(day)
        if entry:
            require(re.fullmatch(day+r'/[a-f0-9]{64}\.json',entry['path']))
            data, sha = reader.read(base+entry['path'])
            require(data['date']==day and sha==entry['sha256'])
            for row in data['utterances']:
                yield dict(day=day,evidence=row['id'])
    elif module == st.MEMORY:
        lines, _ = reader.read('笔记/工作日结/'+day+'.md',lines=True)
        entry = None
        for number,line in enumerate(lines,1):
            if '<!-- entry:' in line:
                start = re.fullmatch(r'<!-- entry:(.+):start -->',line)
                entry = start.group(1) if start else None
            elif entry and line.startswith(('- 做了什么：','- 关键决策：')):
                yield dict(day=day,entry=entry,line=number)
    else:
        registry, _ = reader.read('config/registry.json')
        for src in registry['sources']:
            if src.get('tag')!='工作' or src.get('enabled') is not True:
                continue
            folder = src['raw_text_subfolder']
            require(re.fullmatch(r'[\w-]+',folder))
            root = local(reader.root,'raw_text/'+folder)
            for path in sorted(root.rglob('*.extracted.txt')):
                if path.resolve()==path and path.is_file():
                    yield dict(source=src['id'],file=str(path.relative_to(root)))


def resolve(pipeline, row, watch=None):
    module = row['module']
    key, text, ref = Reader(location(pipeline,module),watch).resolve(module,row['selection'])
    require(key==row['fingerprint'])
    return {'module':module, 'key':key, 'text':text, 'ref':ref}


def authorized(pipeline, key, version, watch=None):
    rows = scope()
    require(digest(rows)==version)
    row = next((r for r in rows if r['fingerprint']==key),None)
    require(row)
    hit = resolve(pipeline,row,watch)
    require(version==revision())
    return hit


def clip(pipeline, key, version):
    """Return a new bounded WAV, never an archive path or full file stream."""
    hit = authorized(pipeline,key,version)
    require(hit['module']==st.SOUND)
    ref = hit['ref']
    start,end = ref['start'],ref['end']
    require(end-start<=180)
    stream,row,_ = open_verified(pipeline.root,ref['evidence'])
    with stream:
        require(row['sourceSHA256']==ref['audio'] and row['startOffsetSeconds']==start
                and row['endOffsetSeconds']==end and row['text']==hit['text'])
        if row['sourceFile'].lower().endswith('.wav'):
            with wave.open(stream,'rb') as src:
                rate,channels,width = src.getframerate(),src.getnchannels(),src.getsampwidth()
                lo,hi = math.ceil(rate*start),math.floor(rate*end)
                require(lo<hi<=src.getnframes() and (hi-lo)*channels*width<=32*1024*1024)
                src.setpos(lo)
                pcm = src.readframes(hi-lo)
                require(len(pcm)==(hi-lo)*channels*width)
        else:
            binary = shutil.which('ffmpeg') or '/opt/homebrew/bin/ffmpeg'
            rate,channels,width = 16000,1,2
            # Trim in the decoder before resampling. No URL, codec metadata or
            # user-supplied seek parameters are accepted from the browser.
            fd = stream.fileno()
            args = [binary,'-nostdin','-v','error','-protocol_whitelist','file',
                    '-format_whitelist','mov,mp3,aac,flac','-i','/dev/fd/'+str(fd),
                    '-vn','-af',f'atrim=start={start}:end={end},asetpts=PTS-STARTPTS',
                    '-t',str(end-start),'-ac','1','-ar',str(rate),'-f','s16le','pipe:1']
            pcm = subprocess.run(args,check=True,capture_output=True,timeout=30,pass_fds=(fd,)).stdout
            frame_bytes = channels*width
            max_bytes = frame_bytes*math.ceil((end-start)*rate)
            tolerance = frame_bytes*16
            require(max_bytes<=32*1024*1024 and len(pcm)%frame_bytes==0
                    and 0<len(pcm)<=min(32*1024*1024,max_bytes+tolerance))
            pcm = pcm[:max_bytes]
    out = io.BytesIO()
    with wave.open(out,'wb') as dest:
        dest.setparams((channels,width,rate,0,'NONE','NONE'))
        dest.writeframes(pcm)
    authorized(pipeline,key,version)
    return out.getvalue()


class Editor:
    def __init__(self,pipeline):
        self.pipeline = pipeline
        self.handles = OrderedDict()
        self.lock = threading.Lock()

    def issue(self,kind,value):
        with self.lock:
            token = secrets.token_hex(18)
            self.handles[token] = (kind,time.monotonic()+600,value)
            while len(self.handles)>500:
                self.handles.popitem(last=False)
            return token

    def take(self,kind,token,consume=False):
        with self.lock:
            actual,expires,value = self.handles.pop(token) if consume else self.handles[token]
            require(actual==kind and time.monotonic()<expires)
            return value

    def candidates(self,body):
        require(set(body)=={'module','day','offset','document'})
        module,day,offset,document = (body[k] for k in ('module','day','offset','document'))
        require(module in MODULES and type(offset) is int and 0<=offset<=100000)
        files = {}
        reader = Reader(location(self.pipeline,module),files)
        if module!=st.FARM:
            require(date.fromisoformat(day).isoformat()==day and not document)
        items = []
        if document:
            require(module==st.FARM)
            spec = self.take('document',document)
            reg,_ = reader.read('config/registry.json')
            src, = [s for s in reg['sources'] if s['id']==spec['source']]
            require(src['tag']=='工作' and src['enabled'] is True and re.fullmatch(r'[\w-]+',src['raw_text_subfolder']))
            lines,_ = reader.read('raw_text/'+src['raw_text_subfolder']+'/'+spec['file'],lines=True)
            iterator = ({**spec,'line':n} for n,line in enumerate(lines,1) if line.strip() and not line.startswith('['))
        else:
            iterator = selections(reader,module,day)
        more = False
        skipped = 0
        for i,spec in enumerate(iterator):
            if i<offset:
                continue
            if i>=offset+PAGE:
                more = True
                break
            if module==st.FARM and not document:
                items.append({'document':self.issue('document',spec),'label':spec['source']+' · '+Path(spec['file']).name})
                continue
            try:
                key,text,ref = reader.resolve(module,spec)
            except ERRORS:
                skipped += 1
                continue
            row = dict(module=module,selection=spec,fingerprint=key)
            items.append({'id':self.issue('candidate',row),'ref':ref,'text':text})
        return {'items':items,'more':more,'skipped':skipped,'revision':revision(),'watch':self.issue('watch',files)}

    def update(self,body):
        action = body['action']
        fields = {'approve':{'id','pureWork'},'revoke':{'key'},'clear':set()}
        require(set(body)==fields[action]|{'action','revision'})
        path = scope_file()
        require(path.resolve()==path)
        path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        with local(path.parent,'scope.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            rows = scope()
            require(digest(rows)==body['revision'])
            if action=='approve':
                require(body['pureWork'] is True)
                row = self.take('candidate',body['id'],True)
                resolve(self.pipeline,row)
                require(len(rows)<MAX_SELECTIONS and all(r['fingerprint']!=row['fingerprint'] for r in rows))
                rows.append({**row,'grantId':secrets.token_hex(16)})
            elif action=='clear':
                rows = []
            else:
                before = len(rows)
                rows = [r for r in rows if r['fingerprint']!=body['key']]
                require(len(rows)<before)
            data = {'version':1,'approved':rows}
            require(len(json.dumps(data,indent=2).encode())<=256*1024)
            st.write(path,data)
        return {'revision':digest(rows)}

    def listing(self):
        rows = scope()
        return {'revision':digest(rows),'items':[{'key':r['fingerprint'],'module':r['module'],
                'day':r['selection'].get('day')} for r in rows]}

    def dispatch(self,action,body):
        require(isinstance(body,dict))
        if action=='list' and not body:
            return self.listing()
        if action=='candidates':
            return self.candidates(body)
        if action=='update':
            if body.get('action')=='approve':
                self.pipeline.check_location()
            return self.update(body)
        if action=='check' and set(body)=={'revision','watch'}:
            valid = revision()==body['revision']
            if valid and body['watch']:
                files = self.take('watch',body['watch'])
                valid = all(stamp(path)==original for path,original in files.items())
            return {'valid':valid}
        require(set(body)=={'key','revision'})
        if action=='clip':
            return clip(self.pipeline,body['key'],body['revision'])
        require(action=='open')
        files = {}
        hit = authorized(self.pipeline,body['key'],body['revision'],files)
        return {**hit,'watch':self.issue('watch',files)}
