"""Local standing authorization for fixed, review-only batches; never exposed as MCP action."""
import hashlib, secrets, time
import research as r
INTERVAL=900
KIND='episode-review'

def fingerprint():
    return hashlib.sha256((r.job_hash(KIND)+r.sha(r.HERE/'continuous.py')).encode()).hexdigest()

def table(c):
    c.execute('CREATE TABLE IF NOT EXISTS continuous_review (id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL, fingerprint TEXT NOT NULL, authorized REAL NOT NULL, last_job TEXT, last_started REAL)')

def status():
    with r.db() as c:
        table(c);v=c.execute('SELECT * FROM continuous_review WHERE id=1').fetchone()
        if v is None:return {'enabled':False,'state':'Off — local approval required'}
        d=dict(v);d['enabled']=bool(d['enabled']);d['state']='Enabled' if d['enabled'] else 'Off'
        if d['enabled']:
            try:
                if d['fingerprint']!=fingerprint():d['state']='Paused — software or model changed'
            except Exception:d['state']='Paused — integrity check failed'
            if d['last_job']:
                j=c.execute('SELECT state FROM jobs WHERE id=?',(d['last_job'],)).fetchone()
                if j and j[0] in ('failed','interrupted'):d['state']='Paused — last automatic job failed'
        return d

def authorize_local(enable):
    """Only invoked by the authenticated loopback form, never by MCP."""
    with r.db() as c:
        c.execute('BEGIN IMMEDIATE');table(c)
        if enable:
            h=fingerprint();now=time.time()
            c.execute('INSERT OR REPLACE INTO continuous_review VALUES (1,1,?,?,NULL,NULL)',(h,now))
        else:c.execute('UPDATE continuous_review SET enabled=0 WHERE id=1')

def claim_if_due():
    # Called only from the single local worker while idle. No arbitrary job kind.
    with r.db() as c:
        c.execute('BEGIN IMMEDIATE');table(c);r.expire(c)
        v=c.execute('SELECT * FROM continuous_review WHERE id=1').fetchone();now=time.time()
        if not v or not v['enabled']:return None
        if v['last_started'] is not None and now-v['last_started']<INTERVAL:return None
        if c.execute("SELECT 1 FROM jobs WHERE state IN ('queued','running') OR (kind=? AND state='pending')",(KIND,)).fetchone():return None
        if v['last_job']:
            j=c.execute('SELECT state FROM jobs WHERE id=?',(v['last_job'],)).fetchone()
            if not j or j[0]!='completed':return None
        try:
            if v['fingerprint']!=fingerprint():return None
            h=r.job_hash(KIND)
        except Exception:return None
        jid=secrets.token_hex(16)
        c.execute('INSERT INTO jobs(id,kind,created,expires,hash,state,approved,started) VALUES(?,?,?,?,?,?,?,?)',(jid,KIND,now,now+r.TTL,h,'running',v['authorized'],now))
        c.execute('UPDATE continuous_review SET last_job=?,last_started=? WHERE id=1',(jid,now))
        return r.public(r.lookup(c,jid))
