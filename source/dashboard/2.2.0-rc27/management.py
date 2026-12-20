#!/usr/bin/env python3
"""Private local approval queue. MCP may propose, never execute. Python 3.9+."""
import hashlib, json, os, secrets, sqlite3, stat, time, math, socket
from pathlib import Path
from contextlib import contextmanager

STATE=Path.home()/'.barkmonitor-management-v02'
ROOT=Path.home()/'BarkMonitor'
FILES={'settings':['settings-v02.json','retention-v05.json'], 'forest':['adaptive-forest-v05.json','forest-report-v05.json','sample-labels-v082.json','reviews-v02.jsonl','adaptive-control-v04.json','retention-v05.json','upgrade-v082.json'], 'backup':[]}
TTL=1800

def canonical(v): return json.dumps(v,sort_keys=True,separators=(',',':'),allow_nan=False)
def digest(v): return hashlib.sha256(canonical(v).encode()).hexdigest()
def filebytes(p):
    if p.is_symlink() or not p.is_file(): raise ValueError('Expected regular file: '+p.name)
    if p.stat().st_size>64*1024*1024: raise ValueError('File exceeds checkpoint limit: '+p.name)
    return p.read_bytes()
def fingerprint(root,op):
    if root.is_symlink() or not root.is_dir(): raise ValueError('Invalid data root')
    return {n:hashlib.sha256(filebytes(root/n)).hexdigest() if (root/n).exists() or (root/n).is_symlink() else None for n in FILES[op]}
def check_protection(root):
    r=json.loads(filebytes(root/'retention-v05.json'))
    if r.get('hold') is not True or r.get('enabled') is not False: raise ValueError('Evidence Hold must be enabled and automatic cleanup disabled')
def validate(op,args):
    if op not in FILES or type(args) is not dict: raise ValueError('Unsupported operation')
    if op!='settings':
        if args: raise ValueError('Operation accepts no parameters')
        return {}
    if len(args)!=1: raise ValueError('Specify exactly one setting')
    k,v=next(iter(args.items()))
    if k=='debug' and type(v) is bool: return args
    if k in ('threshold','gap') and type(v) in (int,float) and math.isfinite(v) and ((.05<=v<=.95) if k=='threshold' else (1<=v<=120)): return {k:float(v)}
    raise ValueError('Only threshold (0.05–0.95), gap (1–120 seconds), debug (boolean) allowed')
def private_dir(p):
    p.mkdir(mode=0o700,parents=False,exist_ok=True)
    s=p.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid!=os.getuid() or s.st_mode&0o077: raise ValueError('Unsafe management directory permissions')
    return p
@contextmanager
def db():
    private_dir(STATE)
    p=STATE/'requests.sqlite3'
    if p.exists() or p.is_symlink():
        s=p.lstat()
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or s.st_mode&0o077: raise ValueError('Unsafe request database')
    else:
        try: os.close(os.open(str(p),os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600))
        except FileExistsError: pass
    c=sqlite3.connect(str(p),timeout=10); c.row_factory=sqlite3.Row
    try:
        c.execute('CREATE TABLE IF NOT EXISTS requests (id TEXT PRIMARY KEY, body TEXT NOT NULL, digest TEXT NOT NULL, state TEXT NOT NULL, result TEXT)')
        c.execute('CREATE TABLE IF NOT EXISTS audit (seq INTEGER PRIMARY KEY, id TEXT, utc REAL, event TEXT, detail TEXT)')
        c.commit(); yield c; c.commit()
    except BaseException: c.rollback(); raise
    finally: c.close()
def audit(c,rid,event,detail=None): c.execute('INSERT INTO audit(id,utc,event,detail) VALUES(?,?,?,?)',(rid,time.time(),event,canonical(detail)))
def unpack(r):
    b=json.loads(r['body']); return dict(b,id=r['id'],digest=r['digest'],state='expired' if r['state']=='pending' and time.time()>b['expires'] else r['state'],result=json.loads(r['result']) if r['result'] else None)
def get(rid):
    if type(rid) is not str or len(rid)!=32 or any(ch not in '0123456789abcdef' for ch in rid): raise ValueError('Invalid request ID')
    with db() as c:
        r=c.execute('SELECT * FROM requests WHERE id=?',(rid,)).fetchone()
        if r is None: raise ValueError('Unknown request')
        return unpack(r)
def list_requests():
    with db() as c: return [unpack(r) for r in c.execute('SELECT * FROM requests ORDER BY rowid DESC LIMIT 20')]
def propose(op,args):
    args=validate(op,args); check_protection(ROOT)
    now=time.time(); fp=fingerprint(ROOT,op); rid=secrets.token_hex(16)
    before=json.loads(filebytes(ROOT/'settings-v02.json')) if op=='settings' else None
    body={'operation':op,'arguments':args,'created':now,'expires':now+TTL,'expected':fp,'before':before}
    h=digest(body)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        rows=[unpack(r) for r in c.execute('SELECT * FROM requests ORDER BY rowid DESC LIMIT 100')]
        if sum(r['state']=='pending' for r in rows)>=10 or sum(r['created']>now-3600 for r in rows)>=20: raise ValueError('Request limit reached; review existing requests')
        c.execute('INSERT INTO requests VALUES(?,?,?,?,NULL)',(rid,canonical(body),h,'pending')); audit(c,rid,'proposed',{'digest':h,'operation':op})
    return get(rid)
def claim(rid,h,allowed):
    with db() as c:
        c.execute('BEGIN IMMEDIATE'); r=c.execute('SELECT * FROM requests WHERE id=?',(rid,)).fetchone()
        if r is None: raise ValueError('Unknown request')
        b=unpack(r); raw=json.loads(r['body'])
        if b['state']!='pending' or not secrets.compare_digest(h,r['digest']) or digest(raw)!=h: raise ValueError('Expired, already used or altered request')
        if b['operation'] not in allowed: raise ValueError('Wrong execution channel')
        validate(b['operation'],b['arguments']); c.execute('UPDATE requests SET state=? WHERE id=?',('executing',rid)); audit(c,rid,'locally_approved',{'digest':h}); return b
def finish(rid,state,result):
    with db() as c:
        c.execute('BEGIN IMMEDIATE'); n=c.execute('UPDATE requests SET state=?,result=? WHERE id=? AND state=?',(state,canonical(result),rid,'executing')).rowcount
        if n!=1: raise ValueError('Request not executing')
        audit(c,rid,state,result)
def reject(rid,h):
    with db() as c:
        c.execute('BEGIN IMMEDIATE'); r=c.execute('SELECT * FROM requests WHERE id=?',(rid,)).fetchone()
        if not r or unpack(r)['state']!='pending' or not secrets.compare_digest(r['digest'],h): raise ValueError('Not a pending matching request')
        c.execute('UPDATE requests SET state=? WHERE id=?',('rejected',rid)); audit(c,rid,'locally_rejected')
def preflight(root,r):
    check_protection(root)
    if fingerprint(root,r['operation'])!=r['expected']: raise ValueError('Settings/model/labels changed since request; propose again')
def checkpoint(root,r):
    base=private_dir(STATE/'checkpoints'); dest=base/r['id']; dest.mkdir(mode=0o700)
    manifest={}
    for n,h in r['expected'].items():
        if h is None: manifest[n]=None; continue
        data=filebytes(root/n)
        if hashlib.sha256(data).hexdigest()!=h: raise ValueError('Source changed during checkpoint')
        with (dest/n).open('xb') as f: f.write(data); f.flush(); os.fsync(f.fileno())
        if hashlib.sha256(filebytes(dest/n)).hexdigest()!=h: raise ValueError('Checkpoint mismatch')
        manifest[n]=h
    with (dest/'manifest.json').open('x') as f: json.dump(manifest,f,sort_keys=True); f.flush(); os.fsync(f.fileno())
    preflight(root,r); return str(dest)
def socket_path(): return str(private_dir(STATE)/'approve.sock')
