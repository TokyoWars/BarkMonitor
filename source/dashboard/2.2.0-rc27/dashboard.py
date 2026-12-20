#!/usr/bin/env python3
"""BarkMonitor dashboard v2.2.0-rc27. Local or trusted-LAN web dashboard with glanceable overview and period statistics explorer."""
import ipaddress, shutil
import argparse, calendar, csv, datetime as dt, io, json, math, os, re, secrets, tempfile, threading, time
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, unquote, quote, parse_qs
import management_web

UTC = dt.timezone.utc
SESSION = re.compile(r'^[0-9a-fA-F-]{36}$')
CLIP = re.compile(r'^(?:bark|calibration)-[0-9a-fA-F-]{36}\.wav$')
DEFAULTS = {'threshold': 0.15, 'debug': False, 'gap': 20.0, 'calibrationUntil': 0.0}


def read_json(path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix='.barkmonitor-')
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(data, f, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def config(root):
    raw = read_json(root / 'settings-v02.json', DEFAULTS)
    if not isinstance(raw, dict):
        return DEFAULTS.copy()
    try:
        x = {**DEFAULTS, **raw}
        t = float(x['threshold'])
        g = float(x['gap'])
        until = float(x['calibrationUntil'])
        if not 0.05 <= t <= 0.95 or not 1 <= g <= 120 or not math.isfinite(until) or type(x['debug']) is not bool:
            raise ValueError
        return {'threshold': t, 'debug': x['debug'], 'gap': g, 'calibrationUntil': until}
    except (TypeError, ValueError):
        return DEFAULTS.copy()


def reviews(root):
    out = {}
    try:
        with (root / 'reviews-v02.jsonl').open() as f:
            for line in f:
                try:
                    r = json.loads(line)
                    out[(r['session'], r['name'])] = r
                except (ValueError, KeyError, TypeError):
                    continue
    except FileNotFoundError:
        pass
    return out


def ts(s):
    try:
        v=s.strip(); v=v[:-1]+'+00:00' if v.endswith(('Z','z')) else v
        v=re.sub(r'(\.)(\d+)(?=[+-]|$)',lambda m:m.group(1)+(m.group(2)+'000000')[:6],v)
        return dt.datetime.fromisoformat(v).timestamp()
    except (ValueError, AttributeError, OverflowError, TypeError):
        return None


def iso(t):
    return dt.datetime.fromtimestamp(t, UTC).isoformat() if t is not None else None


def merge(intervals, gap=0):
    out = []
    for a, b in sorted(intervals):
        if b <= a:
            continue
        if out and a <= out[-1][1] + gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def duration(intervals, a, b):
    return sum(max(0, min(y, b) - max(x, a)) for x, y in intervals if x < b and y > a)


def rolling_peak(intervals,a,b):
    import bisect
    xs=[(max(x,a),min(y,b)) for x,y in intervals if y>a and x<b]
    if not xs: return 0
    starts=[x for x,y in xs]; ends=[y for x,y in xs]; prefix=[0.0]
    for x,y in xs: prefix.append(prefix[-1]+y-x)
    def cumulative(t):
        i=bisect.bisect_right(ends,t)
        return prefix[i]+(max(0,t-starts[i]) if i<len(xs) else 0)
    return max(cumulative(t)-cumulative(t-86400) for t in set(ends+[min(b,x+86400) for x in starts]))

def overlap_len(a1, b1, a2, b2):
    return max(0, min(b1, b2) - max(a1, a2))


def fields(detail):
    parts = detail.split('; ')
    return parts[0], dict(p.split('=', 1) for p in parts[1:] if '=' in p)


def local_dt(t):
    return dt.datetime.fromtimestamp(t).astimezone()


def local_zone():
    for candidate in (os.environ.get('TZ',''), str(Path('/etc/localtime').resolve()).partition('/zoneinfo/')[2]):
        if candidate:
            try:
                from zoneinfo import ZoneInfo
                ZoneInfo(candidate)
                return candidate
            except Exception: pass
    return None


def day_start(d):
    return time.mktime((d.year, d.month, d.day, 0, 0, 0, 0, 0, -1))


def next_day(d):
    return d + dt.timedelta(days=1)


def month_range(year, month):
    start = dt.date(year, month, 1)
    _, days = calendar.monthrange(year, month)
    end = dt.date(year, month, days) + dt.timedelta(days=1)
    return start, end, days


def iso_week_range(year, week):
    start = dt.date.fromisocalendar(year, week, 1)
    end = start + dt.timedelta(days=7)
    return start, end


# v0.4 forgot seekToEnd() on these two logs. Infer their known schema only
# from a structurally valid first data row. Never modify the original CSV.
LEGACY_HEADERS = {
    'raw-candidates.csv': ['window_start_utc_estimate','window_end_utc_estimate','bark_score','matched_label','top_label','top_score','triggered'],
    'adaptive.csv': ['window_start_utc_estimate','window_end_utc_estimate','model','mode','decision','negative_distance','positive_distance'],
}

def legacy_row_valid(filename, row):
    if filename not in LEGACY_HEADERS or len(row)!=7: return False
    a,b=ts(row[0]),ts(row[1])
    if a is None or b is None or b<=a: return False
    try:
        if filename=='adaptive.csv':
            return (row[3].strip().lower() in ('off','shadow','active') and row[4].strip().lower() in ('pass','would_reject','suppressed','audit_keep','high_score_bypass') and all(math.isfinite(float(row[i])) for i in (5,6)))
        return (row[6].strip().lower()=='true' and all(0<=float(row[i])<=1 for i in (2,5)))
    except (ValueError,TypeError): return False

class Tail:
    def __init__(self):
        self.offset = 0
        self.header = None
        self.inode = None
        self.bad_rows = 0
        self.recovered_header = False

    def read(self, path):
        st = path.stat()
        ident = (st.st_dev, st.st_ino)
        reset = self.inode != ident or st.st_size < self.offset
        if reset:
            self.offset = 0
            self.header = None
            self.inode = ident
            self.bad_rows = 0
            self.recovered_header = False
        with path.open('rb') as f:
            f.seek(self.offset)
            data = f.read()
        end = data.rfind(b'\n') + 1
        if not end:
            return reset, []
        self.offset += end
        rows = csv.reader(io.StringIO(data[:end].decode('utf-8', errors='replace')))
        out=[]
        if self.header is None:
            first = next(rows, None) or []
            if first: first[0]=first[0].lstrip("\ufeff")
            if legacy_row_valid(path.name,first):
                self.header=LEGACY_HEADERS[path.name][:]
                self.recovered_header=True
                out.append(dict(zip(self.header,first)))
            else:
                self.header=[v.strip().lower() for v in first]
        for r in rows:
            if self.header and len(r)==len(self.header):
                if self.recovered_header and not legacy_row_valid(path.name,r):
                    self.bad_rows+=1
                else: out.append(dict(zip(self.header,r)))
            elif r: self.bad_rows+=1
        return reset,out


class Session:
    def __init__(self, p):
        self.p = p
        self.det = Tail()
        self.ev = Tail()
        self.hits = []
        self.hit_windows = []
        self.raw_windows = []
        self.raw = Tail()
        self.adaptive_tail=Tail(); self.adaptive_days={}; self.adaptive_invalid=0; self.adaptive_header=[]; self.adaptive_error=None; self.adaptive_present=False; self.raw_days={}
        self.latest = None
        self.first = None
        self.count = 0
        self.events = []

    def refresh(self):
        p = self.p / 'detections.csv'
        if p.is_file():
            reset, rows = self.det.read(p)
            if reset:
                self.hits = []
                self.hit_windows = []
                self.latest = None
                self.first = None
                self.count = 0
            for r in rows:
                a = ts(r.get('window_start_utc_estimate'))
                b = ts(r.get('window_end_utc_estimate'))
                try:
                    score = float(r.get('bark_score', 'nan'))
                except ValueError:
                    continue
                if a is None or b is None or b <= a or not math.isfinite(score):
                    continue
                hit = r.get('triggered', '').lower() == 'true'
                self.count += 1
                if self.first is None:
                    self.first = a
                self.latest = {
                    'start': iso(a), 'end': iso(b), 'score': score,
                    'top': r.get('top_label', ''), 'label': r.get('matched_label', ''),
                    'triggered': hit
                }
                if hit:
                    self.hit_windows.append((a,b))
                    if self.hits and a >= self.hits[-1][0] and a <= self.hits[-1][1]:
                        self.hits[-1][1] = max(b, self.hits[-1][1])
                    else:
                        self.hits.append([a, b])
        p = self.p / 'raw-candidates.csv'
        if p.is_file():
            reset, rows = self.raw.read(p)
            if reset: self.raw_windows=[]; self.raw_days={}
            for r in rows:
                a,b=ts(r.get('window_start_utc_estimate')),ts(r.get('window_end_utc_estimate'))
                if a is not None and b is not None and b>a and r.get('triggered','').lower()=='true':
                    self.raw_windows.append((a,b)); day=local_dt(a).date().isoformat(); self.raw_days[day]=self.raw_days.get(day,0)+1
        p=self.p/'adaptive.csv'
        self.adaptive_present=p.is_file(); self.adaptive_error=None
        if self.adaptive_present:
            try:
                reset,rows=self.adaptive_tail.read(p)
                if reset: self.adaptive_days={}; self.adaptive_invalid=0
                self.adaptive_header=self.adaptive_tail.header or []
                if self.adaptive_header and not {'window_start_utc_estimate','decision'}.issubset(self.adaptive_header):
                    self.adaptive_error='Unexpected CSV header: '+', '.join(self.adaptive_header)
                for r in rows:
                    a=ts(r.get('window_start_utc_estimate')); decision=r.get('decision','').strip().lower()
                    if a is None or decision not in ('pass','would_reject','suppressed','audit_keep','high_score_bypass'):
                        self.adaptive_invalid+=1; continue
                    day=local_dt(a).date().isoformat(); c=self.adaptive_days.setdefault(day,[0,0,0]); c[2]+=1
                    if decision in ('would_reject','suppressed','audit_keep'): c[0]+=1
                    if decision=='suppressed': c[1]+=1
            except OSError as e: self.adaptive_error=str(e)
        else:
            self.adaptive_days={}; self.adaptive_header=[]; self.adaptive_invalid=0; self.adaptive_tail=Tail()
        p = self.p / 'events.csv' 
        if p.is_file():
            reset, rows = self.ev.read(p)
            if reset:
                self.events = []
            self.events.extend(rows)
        live = read_json(self.p / 'live.json', None)
        if isinstance(live, dict) and ts(live.get('end')) is not None:
            self.latest = live

    def clips(self):
        starts = {}
        closed = []
        active = []
        for e in self.events:
            name, f = fields(e.get('detail', ''))
            if not CLIP.fullmatch(name):
                continue
            if e.get('event') == 'clip_start':
                starts[name] = f.get('start_utc_estimate')
            if e.get('event') == 'clip_closed':
                start = starts.pop(name, None)
                try:
                    seconds = float(f.get('seconds', '0'))
                except ValueError:
                    seconds = 0
                closed.append({
                    'session': self.p.name,
                    'name': name,
                    'kind': 'calibration' if name.startswith('calibration-') else 'candidate',
                    'start': start,
                    'end': f.get('end_utc_estimate'),
                    'seconds': seconds,
                    'sha256': f.get('sha256', ''),
                    'reason': f.get('reason', ''),
                    'available': (self.p / name).is_file(),
                    'url': '/audio/' + quote(self.p.name) + '/' + quote(name)
                })
        for name, start in starts.items():
            active.append({'name': name, 'start': start})
        return closed, active


# Local acoustic-feature learning. No network or external packages.
import array, hashlib, wave, sys

MODEL_FILE = 'adaptive-model-v04.json'
CONTROL_FILE = 'adaptive-control-v04.json'
REPORT_FILE = 'adaptive-report-v04.json'

def audio_features(samples):
    if len(samples)<24000: return None
    x=[sum(samples[i:i+6])/6 for i in range(0,len(samples)-5,6)]
    mean=sum(x)/len(x); x=[v-mean for v in x]; energy=sum(v*v for v in x)
    if energy<=1e-12: return None
    f=[sum(x[i]*x[i-l] for i in range(l,len(x)))/energy for l in (1,2,3,4,6,8,12,16,24,32,48,64)]
    rms=[math.sqrt(sum(v*v for v in x[i:i+320])/320) for i in range(0,len(x)-319,320)]
    peak=max(rms,default=0)
    if not peak: return None
    normalized=sorted(v/peak for v in rms)
    f.extend(normalized[int((len(normalized)-1)*q)] for q in (.1,.25,.5,.75,.9))
    f.append(sum(v>.25 for v in normalized)/len(normalized))
    return f

def distance(a,b): return math.sqrt(sum((x-y)**2 for x,y in zip(a,b))/len(a))

def would_reject(f,p,n):
    nd=min((distance(f,v) for v in n),default=999); pd=min((distance(f,v) for v in p),default=999)
    return nd<=.12 and nd*1.5<pd and pd-nd>=.04

FEATURE_SCHEMA = 'acoustic18-v1'
TRAINING_POLICY = 'v083-window-labels'
TRAINING_LIMIT = 500
SAMPLE_LABEL_FILE = 'sample-labels-v082.json'
SAMPLE_MIGRATION = 'upgrade-v082.json'

def sample_labels(root):
    p=root/SAMPLE_LABEL_FILE
    if not p.exists(): return {}
    d=json.loads(p.read_text())
    if not isinstance(d,dict): raise ValueError('Invalid sample labels file')
    return d

def training_signature(root,r):
    return hashlib.sha256(json.dumps([sorted((sid,name,v.get('status'),v.get('utc')) for (sid,name),v in r.items()),sample_labels(root)],sort_keys=True).encode()).hexdigest()

def sample_key(sid,name,offset):
    return sid+'/'+name+'/'+str(round(offset[0]*48000))+'-'+str(round(offset[1]*48000))

def holdout_clip(root,cid):
    # Freeze prior displayed error clips in the training partition; never use them for blind validation.
    exposed=read_json(root/SAMPLE_MIGRATION,{}).get('exposed',[])
    return cid not in exposed and int(hashlib.sha256(('v082-blind:'+cid).encode()).hexdigest(),16)%5==0

def expanded_offsets(session,c):
    a,b=ts(c['start']),ts(c['end'])
    if a is None or b is None: return []
    windows=sorted(set((round(max(0,x-a),6),round(min(b,y)-a,6)) for x,y in session.hit_windows if x>=a-.002 and y<=b+.002 and .5<=y-x<=3.01))
    cap=min(24,max(8,math.ceil((b-a)/20)))
    if len(windows)>cap: windows=[windows[round(i*(len(windows)-1)/(cap-1))] for i in range(cap)]
    return windows

def exact_features(root,c,offset):
    p=root/c['session']/c['name']; a,b=ts(c['start']),ts(c['end'])
    x,y=offset
    if p.is_symlink() or p.parent.is_symlink() or not c.get('sha256') or file_digest(p)!=c['sha256'].lower(): raise ValueError('Original audio checksum mismatch')
    if not 0<=x<y<=b-a+.003 or not .49<=y-x<=3.02: raise ValueError('Invalid sample range')
    with wave.open(str(p),'rb') as w:
        if (w.getnchannels(),w.getsampwidth(),w.getframerate())!=(1,2,48000): raise ValueError('Unsupported WAV format')
        lo=round(x*48000); hi=min(w.getnframes(),round(y*48000)); w.setpos(lo)
        v=array.array('h',w.readframes(hi-lo))
        if sys.byteorder!='little': v.byteswap()
        f=audio_features(v)
    if f is None: raise ValueError('No usable acoustic features')
    return f

def save_sample_label(store,data):
    sid,name,offset,label=data['session'],data['name'],data['offset'],data['label']
    if not SESSION.fullmatch(sid) or not CLIP.fullmatch(name) or not name.startswith('bark-') or label not in ('bark','other','unsure','clear') or not isinstance(offset,list) or len(offset)!=2 or not all(isinstance(x,(int,float)) and math.isfinite(x) for x in offset): raise ValueError('Invalid sample label')
    review=reviews(store.root).get((sid,name),{}).get('status')
    if review not in ('confirmed','false_positive'): raise ValueError('Review the whole recording first')
    sess=Session(store.root/sid); sess.refresh(); c=next((c for c in sess.clips()[0] if c['name']==name and c['available']),None)
    if c is None: raise ValueError('Original unavailable')
    a,b=ts(c['start']),ts(c['end']); key=sample_key(sid,name,offset)
    # Match an actual logged candidate window, not an arbitrary user-supplied audio range.
    if not any(sample_key(sid,name,[max(0,x-a),min(b,y)-a])==key for x,y in sess.hit_windows if a-.002<=x<y<=b+.002 and .5<=y-x<=3.01): raise ValueError('Sample not in candidate log')
    labels=sample_labels(store.root)
    store.learner.invalidate()
    if label=='clear': labels.pop(key,None)
    else:
        f=exact_features(store.root,c,offset) if label!='unsure' else None
        labels[key]={'session':sid,'name':name,'offset':offset,'label':label,'features':f,'sha256':c['sha256'],'utc':iso(time.time())}
    atomic_json(store.root/SAMPLE_LABEL_FILE,labels)
    store.learner.invalidate()


def sample_windows(s,c):
    a,b=ts(c['start']),ts(c['end'])
    if a is None or b is None: raise ValueError('missing times')
    windows=[(x,y) for x,y in s.hit_windows if x>=a-.002 and y<=b+.002 and .5<=y-x<=3.01]
    if len(windows)>8: windows=[windows[round(i*(len(windows)-1)/7)] for i in range(8)]
    return windows

def feature_windows(root,c,features):
    # Older caches may have skipped silent windows; do not guess the mapping.
    d=read_json(root/'training-features-v05'/c['session']/(c['name']+'.json'),{})
    w=d.get('windows',[])
    if len(w)!=len(features): return [None]*len(features)
    a,b=ts(c['start']),ts(c['end'])
    if a is None or b is None: return [None]*len(features)
    return [[round(max(0,x-a),6),round(min(b,y)-a,6)] if a-.002<=x<y<=b+.002 else None for x,y in w]


def file_digest(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''): h.update(block)
    return h.hexdigest()

def cached_features(root, c):
    sid,name=c['session'],c['name']
    if not SESSION.fullmatch(sid) or not CLIP.fullmatch(name): return None
    cache=root/'training-features-v05'/sid/(name+'.json')
    d=read_json(cache,{})
    f=d.get('features',[]) if isinstance(d,dict) else []
    if (isinstance(d,dict) and d.get('schema')==FEATURE_SCHEMA and d.get('sha256')==c.get('sha256','').lower()
        and re.fullmatch(r'[a-f0-9]{64}',d.get('sha256','')) and d.get('session')==sid and d.get('name')==name
        and isinstance(f,list) and 0<len(f)<=8 and all(isinstance(v,list) and len(v)==18 and all(isinstance(x,(int,float)) and math.isfinite(x) for x in v) for v in f)):
        return f
    return None

def preserve_features(root,s,c):
    f=cached_features(root,c)
    if f is not None: return f
    sid,name=c['session'],c['name']; p=root/sid/name
    if p.parent.is_symlink() or p.is_symlink(): raise ValueError('symlink')
    a,b=ts(c['start']),ts(c['end'])
    if a is None or b is None: raise ValueError('missing times')
    windows=sample_windows(s,c)
    if not windows: raise ValueError('no matching detections')
    digest=file_digest(p)
    if not c['sha256'] or digest!=c['sha256'].lower(): raise ValueError('checksum mismatch')
    features=[]; used_windows=[]
    with wave.open(str(p),'rb') as w:
        if (w.getnchannels(),w.getsampwidth(),w.getframerate())!=(1,2,48000): raise ValueError('unsupported WAV format')
        for x,y in windows:
            i=max(0,round((x-a)*48000)); end=min(w.getnframes(),round((y-a)*48000))
            if i>=end: continue
            w.setpos(i); samples=array.array('h',w.readframes(end-i))
            if sys.byteorder!='little': samples.byteswap()
            f=audio_features(samples)
            if f is not None: features.append(f); used_windows.append((x,y))
    if not features: raise ValueError('no features')
    cache=root/'training-features-v05'/sid/(name+'.json')
    atomic_json(cache,{'schema':FEATURE_SCHEMA,'session':sid,'name':name,'sha256':digest,'windows':used_windows,'features':features,'created':iso(time.time())})
    if cached_features(root,c) is None: raise ValueError('feature cache verification failed')
    return features

def training_examples(root, review_map):
    groups={'confirmed':[], 'false_positive':[]}; verified={'confirmed':[], 'false_positive':[]}; skipped=0; sessions={}; queue=[]
    labels=sample_labels(root); byclip={}
    for key,v in labels.items(): byclip.setdefault(v['session']+'/'+v['name'],[]).append((key,v))
    entries=sorted(review_map.items(),key=lambda kv:kv[1].get('utc',''),reverse=True)
    totals={'confirmed':0,'false_positive':0}; known=read_json(root/SAMPLE_MIGRATION,{}).get('priority',[])
    priority={sample_key(x['session'],x['name'],x['offset']) for x in known if x.get('offset')}
    for (sid,name),r in entries:
        label=r.get('status'); cid=sid+'/'+name
        if label not in totals or not SESSION.fullmatch(sid) or not CLIP.fullmatch(name) or not name.startswith('bark-'): continue
        try:
            if sid not in sessions:
                ss=Session(root/sid); ss.refresh(); sessions[sid]=(ss,{c['name']:c for c in ss.clips()[0]})
            ss,cs=sessions[sid]; c=cs[name]; f=preserve_features(root,ss,c); offsets=feature_windows(root,c,f)
            totals[label]+=1; held=holdout_clip(root,cid)
            base={'id':cid,'available':c['available'],'start':c['start']}
            # Retain weak legacy examples for training only. Explicit labels override matched windows.
            buckets={'confirmed':[], 'false_positive':[]}; exact={'confirmed':[], 'false_positive':[]}
            for i,v in enumerate(f):
                off=offsets[i]
                if off is None: continue # never assign unverifiable offsets
                key=sample_key(sid,name,off)
                if key not in labels and not held and not any(overlap_len(*off,*lv['offset'])>.002 for _,lv in byclip.get(cid,[]) if lv.get('sha256')==c.get('sha256') and lv.get('label') in ('bark','other','unsure')): buckets[label].append((v,off))
            for key,v in byclip.get(cid,[]):
                if v.get('sha256')!=c.get('sha256') or v['label'] not in ('bark','other'): continue
                vec=v.get('features'); off=v.get('offset')
                if not isinstance(vec,list) or len(vec)!=18 or not all(isinstance(x,(int,float)) and math.isfinite(x) for x in vec): continue
                target='confirmed' if v['label']=='bark' else 'false_positive'
                (exact if held else buckets)[target].append((vec,off))
            for dest,source in ((groups,buckets),(verified,exact)):
                for target,vals in source.items():
                    if vals: dest[target].append(dict(base,features=[x[0] for x in vals],windows=[x[1] for x in vals]))
            if c['available']:
                alloff={sample_key(sid,name,o):o for o in expanded_offsets(ss,c)}
                for o in offsets:
                    if o is not None: alloff[sample_key(sid,name,o)]=o
                for v in known:
                    if v['session']==sid and v['name']==name and v.get('offset'): alloff[sample_key(sid,name,v['offset'])]=v['offset']
                pending=[(k,o) for k,o in alloff.items() if k not in labels]
                # Prefer one sample per clip before showing additional samples. Keep held-out reviews blind.
                pending.sort(key=lambda ko:(ko[0] not in priority,hashlib.sha256(ko[0].encode()).hexdigest()))
                for i,(k,o) in enumerate(pending):
                    queue.append({'session':sid,'name':name,'offset':o,'key':k,'start':c['start'],'held':held,'priority':k in priority,'rank':i,'clip_label':label})
        except (OSError,ValueError,KeyError,AssertionError,StopIteration,wave.Error,EOFError,OverflowError): skipped+=1
    for target,g in groups.items():
        if len(g)>TRAINING_LIMIT:
            recent=TRAINING_LIMIT//2; old=g[recent:]; n=TRAINING_LIMIT-recent
            groups[target]=g[:recent]+[old[round(i*(len(old)-1)/(n-1))] for i in range(n)]
    # Prefer underrepresented validation categories using only whole-clip labels as a proxy, never predictions.
    queue.sort(key=lambda x:(not x['priority'],x['rank'],hashlib.sha256(x['key'].encode()).hexdigest()))
    counts={k:sum(len(c['features']) for c in v) for k,v in verified.items()}
    ids={k:{c['id'] for c in v} for k,v in verified.items()}
    deficit={k:max(0,30-counts[k])+3*max(0,10-len(ids[k])) for k in counts}
    def valrank(x):
        k=x['clip_label']; cid=x['session']+'/'+x['name']
        return (-deficit[k],cid in ids[k],x['rank'],hashlib.sha256(x['key'].encode()).hexdigest())
    reserved=sorted((x for x in queue if x['held']),key=valrank); train=[x for x in queue if not x['held']]
    # While a validation class is short, make three quarters of the queue validation.
    limit=24 if any(deficit.values()) else 16
    selected=[]
    for i in range(32):
        prefer_validation= i%4!=0 if limit==24 else i%2==1
        pool=reserved if prefer_validation else train
        if not pool: pool=train if prefer_validation else reserved
        if pool: selected.append(pool.pop(0))
    for x in selected:
        if x['held']: x['clip_label']=None
    return groups,skipped,totals,verified,selected,len(queue)


def validation_details(pv,nv,pf,nf):
    missed=removed=positives=negatives=0; issues=[]
    for label,clips in [('confirmed',pv),('false_positive',nv)]:
        for c in clips:
            for i,f in enumerate(c['features']):
                reject=bool(pf and nf and would_reject(f,pf,nf))
                if label=='confirmed': positives+=1; missed+=int(reject)
                else: negatives+=1; removed+=int(reject)
                if (label=='confirmed' and reject) or (label=='false_positive' and not reject):
                    if len(issues)<250:
                        sid,name=c['id'].split('/')
                        issues.append({'session':sid,'name':name,'label':label,'index':i,'offset':c['windows'][i],'available':c['available'],'start':c['start']})
    return missed,removed,positives,negatives,issues


def single_window_audio(store,sid,name,offset,context=False):
    if not SESSION.fullmatch(sid) or not CLIP.fullmatch(name) or not name.startswith('bark-'): raise ValueError('Invalid recording')
    sess=Session(store.root/sid); sess.refresh(); c=next((v for v in sess.clips()[0] if v['name']==name and v['available']),None)
    if c is None: raise ValueError('Original unavailable')
    a,b=ts(c['start']),ts(c['end']); x,y=offset
    if not 0<=x<y<=b-a+.003 or not .49<=y-x<=3.02: raise ValueError('Invalid sample')
    if not any(sample_key(sid,name,[max(0,u-a),min(b,v)-a])==sample_key(sid,name,offset) for u,v in sess.hit_windows if a-.002<=u<v<=b+.002 and .5<=v-u<=3.01): raise ValueError('Not a logged candidate')
    p=store.root/sid/name
    if p.is_symlink() or p.parent.is_symlink() or file_digest(p)!=c['sha256'].lower(): raise ValueError('Original checksum mismatch')
    out=io.BytesIO()
    with wave.open(str(p),'rb') as src, wave.open(out,'wb') as dst:
        if (src.getnchannels(),src.getsampwidth(),src.getframerate())!=(1,2,48000): raise ValueError('Unsupported WAV')
        dst.setparams(src.getparams()); lo=round(max(0,x-(2 if context else 0))*48000); hi=min(src.getnframes(),round((y+(2 if context else 0))*48000)); src.setpos(lo); dst.writeframes(src.readframes(hi-lo))
    return out.getvalue()

def training_preview(store,sid,name,index=None):
    if not SESSION.fullmatch(sid) or not CLIP.fullmatch(name) or not name.startswith('bark-'): raise ValueError('Invalid recording')
    with store.lock:
        session=Session(store.root/sid); session.refresh()
        c=next((v for v in session.clips()[0] if v['name']==name),None)
        if not c or not c['available']: raise ValueError('Original audio unavailable')
        p=store.root/sid/name
        if p.is_symlink() or p.parent.is_symlink(): raise ValueError('Invalid audio path')
        a=ts(c['start']); b=ts(c['end'])
        if a is None or b is None: raise ValueError('Missing recording times')
        if index is None:
            cached=cached_features(store.root,c)
            offsets=feature_windows(store.root,c,cached) if cached else []
            if not offsets or any(v is None for v in offsets): offsets=[(max(0,x-a),min(b,y)-a) for x,y in sample_windows(session,c)]
        else:
            # Only play the specific indexed validation sample from the current report.
            report=read_json(store.root/REPORT_FILE,{})
            issue=next((v for v in report.get('issues',[]) if v['session']==sid and v['name']==name and v['index']==index),None)
            if not issue or issue['offset'] is None: raise ValueError('Exact sample unavailable; play original clip')
            offsets=[issue['offset']]
        if not offsets: raise ValueError('No matching detected windows')
        if not c.get('sha256') or file_digest(p)!=c['sha256'].lower(): raise ValueError('Original checksum mismatch')
        out=io.BytesIO()
        with wave.open(str(p),'rb') as src, wave.open(out,'wb') as dst:
            if (src.getnchannels(),src.getsampwidth(),src.getframerate())!=(1,2,48000): raise ValueError('Unsupported audio format')
            dst.setparams(src.getparams())
            for j,(x,y) in enumerate(offsets):
                if not 0<=x<y<=b-a+.003 or y-x>3.02: raise ValueError('Invalid sample time')
                lo=min(src.getnframes(),round(x*48000)); hi=min(src.getnframes(),round(y*48000))
                if hi<=lo: continue
                if j: dst.writeframesraw(b'\0'*(48000//4*2))
                src.setpos(lo);dst.writeframesraw(src.readframes(hi-lo))
        return out.getvalue()

# Offline development-only experiments. Never reads held-out labels for fitting or scoring.
EXPERIMENT_FILE='algorithm-comparison-v083.json'

def extra_acoustic_features(samples):
    # Downsample by averaging to 8 kHz, as for the existing fingerprint.
    x=[sum(samples[i:i+6])/6 for i in range(0,len(samples)-5,6)]
    if len(x)<4000: raise ValueError('Short audio')
    mean=sum(x)/len(x); x=[v-mean for v in x]; energy=sum(v*v for v in x)
    if energy<=1e-12: raise ValueError('Silent sample')
    rms=math.sqrt(energy/len(x)); crest=max(abs(v) for v in x)/rms
    zcr=sum((a<0)!=(b<0) for a,b in zip(x,x[1:]))/(len(x)-1)
    bands=[]; envelopes=[]; spectra=[]
    freqs=(125,250,500,750,1000,1500,2000,2750,3500)
    coeffs=[2*math.cos(2*math.pi*f/8000) for f in freqs]
    window=[.5-.5*math.cos(2*math.pi*i/319) for i in range(320)]
    for i in range(0,len(x)-319,320):
        frame=x[i:i+320]; envelopes.append(math.sqrt(sum(v*v for v in frame)/320))
        frame=[v*w for v,w in zip(frame,window)]; powers=[]
        for c in coeffs:
            a=b=0.0
            for v in frame: a,b=v+c*a-b,a
            powers.append(max(0,a*a+b*b-c*a*b))
        total=sum(powers)
        if total>1e-12: spectra.append([v/total for v in powers])
    if not spectra: raise ValueError('No spectral data')
    bands=[sum(v[j] for v in spectra)/len(spectra) for j in range(len(freqs))]
    changes=[sum(abs(a-b) for a,b in zip(u,v))/2 for u,v in zip(spectra,spectra[1:])]
    envmax=max(envelopes); env=[v/envmax for v in envelopes]
    return bands+[zcr,min(crest/15,1),sum(changes)/max(1,len(changes)),sum(abs(a-b) for a,b in zip(env,env[1:]))/max(1,len(env)-1),sum(v>.5 for v in env)/len(env)]

def experiment_examples(root, held=False, extended=True):
    labels=sample_labels(root); review=reviews(root); sessions={}; digests={}; rows=[]; skipped=0
    # Snapshot labels at start; only explicitly labelled non-reserved production clips.
    for key,v in sorted(labels.items()):
        sid,name=v.get('session',''),v.get('name',''); cid=sid+'/'+name
        if v.get('label') not in ('bark','other') or holdout_clip(root,cid)!=held or review.get((sid,name),{}).get('status') not in ('confirmed','false_positive'): continue
        try:
            if not SESSION.fullmatch(sid) or not CLIP.fullmatch(name) or not name.startswith('bark-'): raise ValueError('Invalid clip')
            f=v['features']; off=v['offset']
            if len(f)!=18 or not all(math.isfinite(n) for n in f): raise ValueError('Invalid feature')
            if sid not in sessions:
                s=Session(root/sid); s.refresh(); sessions[sid]={c['name']:c for c in s.clips()[0]}
            c=sessions[sid][name]; p=root/sid/name
            if not c['available'] or p.is_symlink() or p.parent.is_symlink() or v['sha256']!=c['sha256']: raise ValueError('Original missing or changed')
            if cid not in digests: digests[cid]=file_digest(p)
            if digests[cid]!=c['sha256'].lower(): raise ValueError('Checksum mismatch')
            with wave.open(str(p),'rb') as w:
                if (w.getnchannels(),w.getsampwidth(),w.getframerate())!=(1,2,48000): raise ValueError('Unsupported WAV')
                lo,hi=(round(float(o)*48000) for o in off)
                if not 0<=lo<hi<=w.getnframes() or not 23520<=hi-lo<=144960: raise ValueError('Invalid sample')
                w.setpos(lo); samples=array.array('h',w.readframes(hi-lo))
                if sys.byteorder!='little': samples.byteswap()
            rows.append((cid,1 if v['label']=='other' else 0,f,f+extra_acoustic_features(samples) if extended else f))
        except (OSError,ValueError,TypeError,KeyError,OverflowError,wave.Error,EOFError): skipped+=1
    return rows,skipped

def svm_fit(xs,ys):
    import random
    d=len(xs[0]); means=[sum(x[j] for x in xs)/len(xs) for j in range(d)]
    scales=[max(.01,math.sqrt(sum((x[j]-means[j])**2 for x in xs)/len(xs))) for j in range(d)]
    def norm(x): return [max(-8,min(8,(v-m)/s)) for v,m,s in zip(x,means,scales)]
    zs=[norm(x) for x in xs]; w=[0.0]*d; b=0.0; rng=random.Random(183); idx=list(range(len(xs)))
    # Linear SVM, hinge loss with L2 regularization; class-balanced sample weighting.
    weights={y:len(ys)/(2*ys.count(y)) for y in (0,1)}
    for epoch in range(70):
        rng.shuffle(idx); eta=.025/(1+epoch*.05)
        for i in idx:
            z=zs[i]; y=1 if ys[i] else -1; score=sum(a*v for a,v in zip(w,z))+b
            w=[a*(1-eta*.02) for a in w]
            if y*score<1:
                delta=eta*y*weights[ys[i]]; w=[a+delta*v for a,v in zip(w,z)]; b+=delta
    return lambda x:sum(a*v for a,v in zip(w,norm(x)))+b>=1.0

def forest_fit(xs,ys,return_trees=False):
    import random
    rng=random.Random(183); d=len(xs[0]); classes=[[i for i,y in enumerate(ys) if y==c] for c in (0,1)]
    def impurity(n,k): return 2*k*(n-k)/n if n else 0
    def tree(idx,depth):
        n=len(idx); k=sum(ys[i] for i in idx); prob=k/n
        if depth>=5 or n<8 or k in (0,n): return prob
        best=None; score=impurity(n,k)
        for j in rng.sample(range(d),max(1,int(math.sqrt(d)))):
            values=sorted(set(xs[i][j] for i in idx))
            for q in (.2,.4,.6,.8):
                if len(values)<2: continue
                pos=min(len(values)-2,int(q*(len(values)-1))); t=(values[pos]+values[pos+1])/2
                left=[i for i in idx if xs[i][j]<=t]; right=[i for i in idx if xs[i][j]>t]
                if min(len(left),len(right))<3: continue
                s=impurity(len(left),sum(ys[i] for i in left))+impurity(len(right),sum(ys[i] for i in right))
                if s<score-1e-9: score=s; best=(j,t,left,right)
        if best is None:return prob
        j,t,left,right=best;return (j,t,tree(left,depth+1),tree(right,depth+1))
    trees=[tree([rng.choice(c) for c in classes for _ in range(min(500,max(map(len,classes))))],0) for _ in range(24)]
    if return_trees: return trees
    return lambda x:forest_probability(trees,x)>=.9


RF_FILE='adaptive-forest-v05.json'
RF_REPORT='forest-report-v05.json'

def forest_probability(trees,x):
    def predict(t):
        while isinstance(t,(tuple,list)):
            j,v,l,r=t; t=l if x[j]<=v else r
        return t
    return sum(predict(t) for t in trees)/len(trees)

def build_shadow_forest(root):
    sig=training_signature(root,reviews(root))
    rows,skipped=experiment_examples(root,held=False,extended=False)
    held,skipped_held=experiment_examples(root,held=True,extended=False)
    counts=[sum(r[1]==y for r in rows) for y in (0,1)]
    clips=[len({r[0] for r in rows if r[1]==y}) for y in (0,1)]
    if min(counts)<30 or min(clips)<10: raise ValueError('Need 30 explicitly labeled development windows across 10 clips per class.')
    if {r[0] for r in rows}&{r[0] for r in held}: raise ValueError('Training/validation overlap')
    trees=forest_fit([r[2] for r in rows],[r[1] for r in rows],return_trees=True)
    pos,neg=[sum(r[1]==y for r in held) for y in (0,1)]
    pc,nc=[len({r[0] for r in held if r[1]==y}) for y in (0,1)]
    missed=sum(r[1]==0 and forest_probability(trees,r[2])>=.9 for r in held)
    rejected=sum(r[1]==1 and forest_probability(trees,r[2])>=.9 for r in held)
    if sig!=training_signature(root,reviews(root)): raise ValueError('Labels changed during fit; run again.')
    version='rf18-'+dt.datetime.now(UTC).strftime('%Y%m%dT%H%M%S')+'-'+secrets.token_hex(3)
    model=dict(schema=1,version=version,algorithm='rf18-shadow',feature_schema=FEATURE_SCHEMA,threshold=.9,trees=trees,signature=sig)
    prior=read_json(root/RF_FILE,{})
    if re.fullmatch(r'rf18-[A-Za-z0-9_-]+',str(prior.get('version',''))):
        hist=root/'adaptive-forest-history';hist.mkdir(exist_ok=True);atomic_json(hist/(prior['version']+'.json'),prior)
    # Report the numerical gate, never authorize suppression. Do not expose held-out predictions.
    report=dict(version=version,signature=sig,train_positive=counts[0],train_negative=counts[1],train_positive_clips=clips[0],train_negative_clips=clips[1],validation_positive=pos,validation_negative=neg,verified_positive_clips=pc,verified_negative_clips=nc,validation_missed=missed,validation_rejected=rejected,skipped=skipped+skipped_held,gate_met=pos>=30 and neg>=30 and pc>=10 and nc>=10 and missed==0 and rejected/neg>=.2,message='RF18 built for shadow only. Held-out aggregate scores; no live suppression. High Apple scores bypass the live model.')
    atomic_json(root/RF_FILE,model);atomic_json(root/RF_REPORT,report)
    return report

class ShadowForest:
    def __init__(self,root): self.root=root;self.lock=threading.Lock();self.busy=False;self.error=None
    def state(self):
        r=read_json(self.root/RF_REPORT,{})
        try: stale=bool(r and r.get('signature')!=training_signature(self.root,reviews(self.root)))
        except (ValueError,OSError): stale=True
        return dict(r,busy=self.busy,error=self.error,stale=stale,installed=(self.root/RF_FILE).is_file())
    def start(self):
        with self.lock:
            if self.busy: raise ValueError('RF18 fit already running')
            self.busy=True;self.error=None;threading.Thread(target=self.run,daemon=True).start()
    def run(self):
        try: build_shadow_forest(self.root)
        except Exception as e: self.error=str(e)
        finally:
            with self.lock:self.busy=False

def compare_models(rows):
    from collections import defaultdict
    import random
    byclip=defaultdict(list)
    for r in rows: byclip[r[0]].append(r)
    if min(sum(any(r[1]==y for r in g) for g in byclip.values()) for y in (0,1))<6: raise ValueError('Need at least six explicitly labeled training clips per class (not blind validation).')
    # Deterministic group-stratified allocation; no windows of a clip in different folds.
    folds=[[] for _ in range(3)]; counts=[[0,0] for _ in folds]
    order=sorted(byclip,key=lambda k:(-len(byclip[k]),hashlib.sha256(k.encode()).hexdigest()))
    totals=[sum(r[1]==y for r in rows) for y in (0,1)]
    for cid in order:
        g=byclip[cid]; c=[sum(r[1]==y for r in g) for y in (0,1)]
        i=min(range(3),key=lambda j:sum((counts[j][y]+c[y])**2/max(1,totals[y])**2 for y in (0,1))-sum(counts[j][y]**2/max(1,totals[y])**2 for y in (0,1)))
        folds[i].extend(g);counts[i]=[a+b for a,b in zip(counts[i],c)]
    specs=[('Current nearest-neighbor · 18 features',2,'nn'),('Linear SVM · 18 features',2,'svm'),('Random forest · 18 features',2,'rf'),('Linear SVM · 32 features',3,'svm'),('Random forest · 32 features',3,'rf')]
    results=[]
    for name,col,kind in specs:
        miss=removed=pos=neg=0
        for i,test in enumerate(folds):
            train=[r for j,g in enumerate(folds) if j!=i for r in g]; xs=[r[col] for r in train]; ys=[r[1] for r in train]
            if set(ys)!={0,1} or set(r[1] for r in test)!={0,1}: raise ValueError('Not enough class diversity for three grouped folds.')
            if kind=='nn':
                p=[x for x,y in zip(xs,ys) if not y]; n=[x for x,y in zip(xs,ys) if y]; fn=lambda x:would_reject(x,p,n)
            else: fn=(svm_fit if kind=='svm' else forest_fit)(xs,ys)
            for r in test:
                pred=fn(r[col]); pos+=int(r[1]==0); neg+=int(r[1]==1); miss+=int(r[1]==0 and pred); removed+=int(r[1]==1 and pred)
        results.append(dict(name=name,positive=pos,negative=neg,missed=miss,rejected=removed))
    return results

class Experiment:
    def __init__(self,root): self.root=root;self.lock=threading.Lock();self.busy=False
    def state(self):
        return dict(read_json(self.root/EXPERIMENT_FILE,{}),busy=self.busy)
    def start(self):
        with self.lock:
            if self.busy: raise ValueError('Comparison already running')
            self.busy=True
            threading.Thread(target=self.run,daemon=True).start()
    def run(self):
        try:
            sig=training_signature(self.root,reviews(self.root)); rows,skipped=experiment_examples(self.root)
            results=compare_models(rows)
            if sig!=training_signature(self.root,reviews(self.root)): raise ValueError('Labels changed during experiment; run again for a consistent snapshot.')
            atomic_json(self.root/EXPERIMENT_FILE,dict(utc=iso(time.time()),signature=sig,results=results,clips=len(set(r[0] for r in rows)),samples=len(rows),skipped=skipped,message='Development-only three-fold clip-separated comparison; reserved blind clips excluded. Fixed conservative thresholds, no production model change.'))
        except Exception as e: atomic_json(self.root/EXPERIMENT_FILE,dict(message='Comparison could not complete: '+str(e),results=[]))
        finally:
            with self.lock:self.busy=False


class Learner:
    def __init__(self,root):
        self.root=root; self.wake=threading.Event(); self.lock=threading.Lock(); self.busy=False
        self.last_signature=None; self.paused=bool(read_json(root/REPORT_FILE,{}).get("paused"))
    def state(self):
        report=read_json(self.root/REPORT_FILE,{})
        ctl=read_json(self.root/CONTROL_FILE,{})
        return {**report,'mode':ctl.get('mode','shadow'),'busy':self.busy,'paused':self.paused}
    def control(self,mode):
        with self.lock:
            report=read_json(self.root/REPORT_FILE,{})
            model=read_json(self.root/MODEL_FILE,{})
            if mode=='active' and (self.busy or self.paused or report.get('signature')!=training_signature(self.root,reviews(self.root)) or report.get('policy')!=TRAINING_POLICY or not report.get('ready') or report.get('version')!=model.get('version') or not model.get('ready')): raise ValueError('Filtering not validated or training in progress')
            atomic_json(self.root/CONTROL_FILE,{'mode':mode,'version':model.get('version','none')})
    def invalidate(self):
        with self.lock:
            ctl=read_json(self.root/CONTROL_FILE,{})
            atomic_json(self.root/CONTROL_FILE,{'mode':'off' if ctl.get('mode')=='off' else 'shadow','version':'none'})
            self.paused=False
            self.last_signature=None
            report=read_json(self.root/REPORT_FILE,{})
            if report.get('paused'):
                report['paused']=False; atomic_json(self.root/REPORT_FILE,report)
            self.wake.set()
    def reset(self):
        with self.lock:
            backup_model(self.root)
            atomic_json(self.root/CONTROL_FILE,{'mode':'off','version':'none'})
            atomic_json(self.root/MODEL_FILE,{'schema':1,'version':'none','ready':False,'positive':[],'negative':[]})
            atomic_json(self.root/REPORT_FILE,{'ready':False,'paused':True,'message':'Model reset; reviews retained. Click Train now to rebuild.'})
            self.paused=True
    def rollback(self):
        with self.lock:
            if self.busy: raise ValueError('Training in progress')
            hist=self.root/'adaptive-model-history'; current=read_json(self.root/MODEL_FILE,{}).get('version')
            choices=sorted(hist.glob('*.json'),key=lambda p:p.stat().st_mtime,reverse=True) if hist.is_dir() else []
            old=next((read_json(p,{}) for p in choices if p.stem!=current),None)
            if not old: raise ValueError('No prior model')
            backup_model(self.root)
            old['ready']=False  # stale labels must never silently become active
            atomic_json(self.root/CONTROL_FILE,{'mode':'shadow','version':'none'})
            atomic_json(self.root/MODEL_FILE,old)
            atomic_json(self.root/REPORT_FILE,{'version':old['version'],'ready':False,'paused':True,'message':'Prior model restored in shadow mode only. Train again for current reviews.'})
            self.paused=True
    def run(self):
        while True:
            self.wake.wait(5); self.wake.clear()
            try:
                r=reviews(self.root)
                signature=training_signature(self.root,r)
                with self.lock:
                    if self.paused or signature==self.last_signature: continue
                    self.busy=True
                    ctl=read_json(self.root/CONTROL_FILE,{})
                    old=read_json(self.root/REPORT_FILE,{})
                    # Preserve explicitly enabled model on restart if review set unchanged.
                    if old.get('policy')==TRAINING_POLICY and old.get('signature')==signature and read_json(self.root/MODEL_FILE,{}).get('version')==old.get('version'):
                        self.last_signature=signature; self.busy=False; continue
                    atomic_json(self.root/CONTROL_FILE,{'mode':'off' if ctl.get('mode')=='off' else 'shadow','version':'none'})
                groups,skipped,totals,verified,queue,remaining=training_examples(self.root,r)
                p,n=groups['confirmed'],groups['false_positive']; pv,nv=verified['confirmed'],verified['false_positive']
                version=dt.datetime.now(UTC).strftime('%Y%m%dT%H%M%S')+'-'+secrets.token_hex(3)
                flat=lambda g:[v for c in g for v in c['features']]
                # Bound nearest-neighbor runtime on the existing Intel recorder.
                def bounded(v):
                    return v if len(v)<=2000 else [v[round(i*(len(v)-1)/1999)] for i in range(2000)]
                pf,nf=bounded(flat(p)),bounded(flat(n)); pvf,nvf=flat(pv),flat(nv)
                missed,removed,_,_,issues=validation_details(pv,nv,pf,nf)
                enough=len(p)>=30 and len(n)>=30 and len(pv)>=10 and len(nv)>=10 and len(pvf)>=30 and len(nvf)>=30 and bool(pf and nf)
                ready=enough and missed==0 and removed/len(nvf)>=.2
                model={'schema':1,'version':version,'ready':ready,'positive':pf,'negative':nf}
                # Do not display predictions on blind validation clips; only aggregate results.
                report={'version':version,'signature':signature,'policy':TRAINING_POLICY,'ready':ready,'issues':[],'issue_count':missed+len(nvf)-removed,'usable_positive':totals['confirmed'],'usable_negative':totals['false_positive'],'positive_clips':len(p),'negative_clips':len(n),'skipped':skipped,'validation_positive':len(pvf),'validation_negative':len(nvf),'validation_missed':missed,'validation_rejected':removed,'verified_positive_clips':len(pv),'verified_negative_clips':len(nv),'sample_queue':queue,'sample_remaining':remaining,'sample_label_count':len(sample_labels(self.root)),'experimental_99':bool(enough and (len(pvf)-missed)/len(pvf)>=.99 and removed/len(nvf)>=.2),'message':'Nearest-neighbor fallback training report. Weak labels are training-only; validation uses explicitly labeled, clip-separated samples. Experimental comparisons do not change it.'}
                with self.lock:
                    if not self.paused and signature==training_signature(self.root,reviews(self.root)):
                        hist=self.root/'adaptive-model-history'; hist.mkdir(parents=True,exist_ok=True)
                        prior=read_json(self.root/MODEL_FILE,{})
                        pv=prior.get('version','')
                        if isinstance(pv,str) and re.fullmatch(r'[A-Za-z0-9_-]+',pv) and pv!='none' and not (hist/(pv+'.json')).exists():
                            atomic_json(hist/(pv+'.json'),prior)
                        atomic_json(hist/(version+'.json'),model); atomic_json(self.root/MODEL_FILE,model); atomic_json(self.root/REPORT_FILE,report)
                        self.last_signature=signature
                    self.busy=False
            except Exception as e:
                with self.lock:
                    self.busy=False
                    atomic_json(self.root/CONTROL_FILE,{'mode':'shadow','version':'none'})
                    atomic_json(self.root/REPORT_FILE,{'ready':False,'message':'Training error: '+str(e)})


RET_FILE='retention-v05.json'
PROTECT_FILE='protected-v05.json'
AUDIT_FILE='retention-audit-v05.jsonl'
RET_DEFAULT={'enabled':False,'hold':False,'days':{'confirmed':365,'false_positive':30,'unreviewed':90,'test':7},'categories':['false_positive'],'keep_examples':30}

def retention_config(root):
    p=root/RET_FILE
    if not p.exists(): return json.loads(json.dumps(RET_DEFAULT))
    d=json.loads(p.read_text()) # Fail closed if config is unreadable.
    if type(d.get('enabled')) is not bool or type(d.get('hold')) is not bool or type(d.get('keep_examples')) is not int or not 30<=d['keep_examples']<=1000: raise ValueError('Invalid retention settings')
    if set(d['days'])!=set(RET_DEFAULT['days']) or any(type(v) is not int or not 1<=v<=36500 for v in d['days'].values()): raise ValueError('Invalid retention days')
    if not isinstance(d['categories'],list) or any(v not in RET_DEFAULT['days'] for v in d['categories']): raise ValueError('Invalid retention categories')
    return d

def protected(root):
    p=root/PROTECT_FILE
    if not p.exists(): return set()
    v=json.loads(p.read_text())
    if not isinstance(v,list) or any(not isinstance(x,str) for x in v): raise ValueError('Invalid evidence protection file')
    return set(v)

def backup_model(root):
    stamp=dt.datetime.now(UTC).strftime('%Y%m%dT%H%M%S')+'-'+secrets.token_hex(3)
    dest=root/'upgrade-backups'/stamp
    dest.mkdir(parents=True,exist_ok=False)
    for name in (MODEL_FILE,CONTROL_FILE,REPORT_FILE,'reviews-v02.jsonl','settings-v02.json',RET_FILE,PROTECT_FILE,SAMPLE_LABEL_FILE,RF_FILE,RF_REPORT):
        p=root/name
        if p.is_file(): shutil.copy2(p,dest/name)
    return dest

def audit(root, record):
    with (root/AUDIT_FILE).open('a') as f:
        f.write(json.dumps(dict(record,utc=iso(time.time())),allow_nan=False)+'\n'); f.flush(); os.fsync(f.fileno())

def audit_tail(root):
    from collections import deque
    p=root/AUDIT_FILE
    if not p.exists(): return []
    with p.open() as f: return [json.loads(line) for line in deque(f,maxlen=30)]

def purged_ids(root):
    p=root/AUDIT_FILE
    if not p.exists(): return set()
    with p.open() as f:
        return {r['id'] for line in f for r in [json.loads(line)] if r.get('action') in ('delete_intent','deleted')}

class Retention:
    def __init__(self,store):
        self.store=store; self.root=store.root; self.last_run=None; self.message='No cleanup run yet'; self.last_cache=None
    def plan(self,d,now=None):
        now=time.time() if now is None else now; cfg=retention_config(self.root); pins=protected(self.root); clips=d['clips']; reps=set(); saved=[]; blocked=[]; eligible=[]; count={k:0 for k in cfg['days']}; total=0; cache_count=0
        # Retain at least 30 original recordings per class (oldest originals; not a diversity guarantee).
        for label in ('confirmed','false_positive'):
            candidates=sorted((c for c in clips if c['available'] and c['review']==label and c['kind']=='candidate'),key=lambda c:c['end'] or '')
            reps.update(c['session']+'/'+c['name'] for c in candidates[:cfg['keep_examples']])
        for c in clips:
            key=c['session']+'/'+c['name']; cat='test' if c['kind']=='calibration' else c['review']; p=self.root/c['session']/c['name']
            cache=cached_features(self.root,c) is not None
            if cache: cache_count+=1
            if not c['available']: continue
            if p.is_symlink() or p.parent.is_symlink(): continue
            try: size=p.stat().st_size
            except OSError: continue
            total+=size; count[cat]=count.get(cat,0)+1
            end=ts(c['end']); a=ts(c['start']); rev=ts(c.get('reviewed_at'))
            if end is None or a is None or end<=a or cat not in cfg['days']: continue
            # Give a freshly reviewed clip its full retention period too.
            age=(now-max(end,rev or end))/86400
            if age<cfg['days'][cat]: continue
            reason=None
            if cfg['hold']: reason='Global evidence hold'
            elif key in pins: reason='Protected evidence'
            elif key in reps: reason='Representative original training audio'
            elif cat not in cfg['categories']: reason='Category cleanup disabled'
            elif d.get('errors'): reason='Incomplete session history'
            elif cat in ('confirmed','false_positive') and not cache: reason='Training features not verified/cached'
            elif cat in ('confirmed','unreviewed'):
                # Conservative protection: any threshold-length episode or >=60 min grouped activity within +/-24h.
                # Includes neighboring dates and intentionally overprotects.
                if any(y-x>=1800 and overlap_len(x,y,a-86400,end+86400)>0 for x,y,_ in d['episodes']) or duration(d['ep_merged'],a-86400,end+86400)>=3600:
                    reason='Near potential ordinance incident'
            if not reason and not re.fullmatch(r'[a-fA-F0-9]{64}',c.get('sha256','')): reason='No original checksum'
            item={'session':c['session'],'name':c['name'],'id':key,'category':cat,'bytes':size,'end':c['end'],'age_days':round(age,1),'sha256':c['sha256']}
            if reason: blocked.append(dict(item,reason=reason))
            else: eligible.append(item)
        disk=shutil.disk_usage(self.root if self.root.exists() else self.root.parent)
        # Report the managed audio separately from all other disk use.
        return {'config':cfg,'eligible':eligible,'blocked':blocked,'audio_bytes':total,'disk_free':disk.free,'disk_total':disk.total,'counts':count,'cache_count':cache_count,'protected_count':len(pins),'representative_count':len(reps),'last_run':self.last_run,'message':self.message,'last_cache':self.last_cache,'audit':audit_tail(self.root)}
    def cache_reviews(self,d):
        failures=0
        for c in d['clips']:
            if c['kind']!='candidate' or c['review'] not in ('confirmed','false_positive') or not c['available'] or cached_features(self.root,c) is not None: continue
            try: preserve_features(self.root,self.store.sessions[c['session']],c)
            except (OSError,ValueError,KeyError,wave.Error,EOFError,OverflowError): failures+=1
        self.last_cache=f'{iso(time.time())}: {failures} unavailable/invalid feature sets'
    def cleanup(self,d,expected=None,automatic=False):
        cfg=retention_config(self.root)
        if cfg['hold']: raise ValueError('Evidence hold is enabled')
        if automatic and not cfg['enabled']: return
        plan=self.plan(d); eligible=plan['eligible']; keys={x['id'] for x in eligible}
        if expected is not None and keys!=set(expected): raise ValueError('Preview changed; refresh and confirm again')
        deleted=0; freed=0; errors=[]
        for x in eligible:
            p=self.root/x['session']/x['name']
            try:
                if p.is_symlink() or p.parent.is_symlink() or not p.is_file() or file_digest(p)!=x['sha256'].lower(): raise ValueError('Original checksum mismatch or file unavailable')
                audit(self.root,dict(x,action='delete_intent',automatic=automatic))
                p.unlink()
                deleted+=1; freed+=x['bytes']
                audit(self.root,dict(x,action='deleted',automatic=automatic))
            except (OSError,ValueError) as e: errors.append(x['id']+': '+str(e))
        self.last_run=iso(time.time()); self.message=f'Deleted {deleted} recordings; freed {freed:,} bytes; {len(errors)} errors.'+(' '+ '; '.join(errors[:3]) if errors else '')
        atomic_json(self.root/'retention-last-run-v05.json',{'utc':self.last_run,'message':self.message})
        return self.message
    def run(self):
        # Daily automatic cleanup, with independent hourly cache migration. Never act on an incomplete scan.
        last_migration=0
        while True:
            try:
                with self.store.lock:
                    with self.store.learner.lock:
                        if not self.store.learner.busy:
                            cfg=retention_config(self.root); last=read_json(self.root/'retention-last-run-v05.json',{})
                            self.last_run=last.get('utc'); self.message=last.get('message',self.message)
                            migrate=time.time()-last_migration>=3600
                            due=cfg['enabled'] and not cfg['hold'] and time.time()-(ts(self.last_run) or 0)>=86400
                            if migrate or due:
                                d=self.store._collect()
                                if migrate: self.cache_reviews(d); last_migration=time.time()
                                if due: self.cleanup(d,automatic=True)
            except Exception as e: self.message='Retention paused for this pass: '+str(e)
            time.sleep(60)

def unified_intervals(rows, gap, view):
    """Closed audio only; union positive intervals and bridge within recorded coverage."""
    def union(xs):
        out=[]
        for a,b in sorted(xs):
            if not math.isfinite(a+b) or b<=a: continue
            if out and a<=out[-1][1]: out[-1][1]=max(out[-1][1],b)
            else: out.append([a,b])
        return out
    allowed={'confirmed'} if view=='confirmed' else {'confirmed','unreviewed'}
    selected=[c for c in rows if c['status'] in allowed]
    coverage=union((c['start'],c['end']) for c in selected)
    hits=union((max(c['start'],a),min(c['end'],b)) for c in selected for a,b in c['combined'])
    episodes=[]; i=0
    for a,b in hits:
        while i<len(coverage) and coverage[i][1]<a: i+=1
        if i==len(coverage) or not coverage[i][0]<=a<=b<=coverage[i][1]: raise ValueError('Positive interval outside coverage')
        if episodes and a-episodes[-1][1]<=gap and coverage[i][0]<=episodes[-1][1]: episodes[-1][1]=b
        else: episodes.append([a,b])
    return hits,episodes

def read_unified_snapshot():
    path=Path.home()/'BarkMonitor-Evidence-Monitor/unified-episodes.json'
    if path.is_symlink() or not path.is_file(): raise ValueError('Unified episode snapshot not available')
    return json.loads(path.read_text())

def unified_for_dashboard(root, clips, gap, view, snapshot=None):
    path=Path.home()/'BarkMonitor-Evidence-Monitor/unified-episodes.json'
    if root.resolve()!=(Path.home()/'BarkMonitor').resolve(): raise ValueError('Unified monitor requires standard evidence root')
    s=read_unified_snapshot() if snapshot is None else snapshot; generated=ts(s['generated'])
    if s['schema']!=1 or generated is None: raise ValueError('Invalid unified episode snapshot')
    cached={(c['session'],c['name']):c for c in s['rows']}
    allowed={'confirmed'} if view=='confirmed' else {'confirmed','unreviewed'}
    rows=[]; pending=0; pending_rows=[]
    for c in clips:
        if c['kind']!='candidate' or c['review'] not in allowed: continue
        r=cached.get((c['session'],c['name'])); a,b=ts(c['start']),ts(c['end'])
        if not c['available'] or not r or r['sha256']!=c['sha256'] or a is None or b is None or abs(r['start']-a)>.002 or r['end']>b+.002 or b-r['end']>2.01:
            pending+=1;pending_rows.append({'start':c['start'],'name':c['name'],'session':c['session'],'reason':'Awaiting matching analysis' if c['available'] else 'Audio unavailable'});continue
        rows.append(dict(r,status=c['review']))
    h,ep=unified_intervals(rows,gap,view)
    episodes=[]
    for a,b in ep:
        sid=next(c['session'] for c in rows if c['start']<b and c['end']>a)
        episodes.append((a,b,sid))
    age=max(0,time.time()-generated)
    meta=dict(scope=view,generated=s['generated'],age_seconds=round(age),pending=pending,scan_errors=len(s['scan_errors']),apple_errors=len(s['apple_errors']),gap=gap)
    meta['historical_peak_seconds']=round(rolling_peak(ep, min((a for a,b in ep),default=0),max((b for a,b in ep),default=0)),2)
    meta['complete']=not(pending or meta['scan_errors'] or meta['apple_errors'] or age>2100)
    meta['pending_rows']=pending_rows[:100]
    meta['severity']='error' if meta['scan_errors'] or meta['apple_errors'] or any(r['reason']=='Audio unavailable' for r in pending_rows) else 'overdue' if age>2100 else 'pending' if pending else 'ok'
    meta['message']=f"Combined Apple + YAMNet · {pending} clips awaiting analysis · {round(age/60)} min old · "+{'error':'Analysis errors / unavailable audio','overdue':'Analysis overdue','pending':'Scheduled analysis pending — no action required','ok':'Up to date'}[meta['severity']]
    return h,episodes,meta

# BEGIN v2.2 target-dog validation (independent of legacy labels/model training)
VALIDATION_FILE = 'target-dog-validation-v1.json'
V_LABELS = {'T':'Target dog','O':'Other dogs','N':'False positive (no barking)','U':'Unsure'}
V_SHA = re.compile(r'[0-9a-f]{64}\Z')
V_ORIG = re.compile(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}/bark-[0-9a-fA-F-]{36}\.wav\Z')
V_LIVE = re.compile(r'\d{8}T\d{6}Z-[0-9a-f]{8}/audio/\d{4}-\d{2}-\d{2}/(?:candidate|audit)-[0-9-]+\.wav\Z')
V_MAX_LOG = 64*1024**2
V_MAX_WAV = 64*1024**2
V_IMPORTS = {'BarkPrint-validation-results.json':'3f478a058b677010114ca09566798da8e155c3d9f781a97b5118ae22ddfe1c14','BarkPrint-validation-batch2-results.json':'1c32967df11c41a61fff930e400bf29f3e7f8adef56157119662cc09c5d877d4'}

def v_safe(root, rel):
    p = root
    if p.is_symlink(): raise ValueError('Unsafe root')
    for part in rel.split('/'):
        if not part or part in ('.','..') or '\\' in part: raise ValueError('Unsafe path')
        p = p / part
        if p.is_symlink(): raise ValueError('Unsafe path')
    if not p.is_file(): raise ValueError('File missing')
    return p

def v_read(root, rel, limit):
    p = v_safe(root,rel)
    with p.open('rb') as f:
        data = f.read(limit+1)
    if len(data)>limit: raise ValueError('File exceeds size limit')
    return data

def v_lines(root,rel):
    data=v_read(root,rel,V_MAX_LOG)
    for line in data[:data.rfind(b'\n')+1].splitlines():
        if line.strip(): yield json.loads(line)

def v_epoch(x):
    t=dt.datetime.fromisoformat(x.replace('Z','+00:00'))
    if t.tzinfo is None: raise ValueError('Missing timestamp timezone')
    return t.timestamp()

def v_number(x):
    if type(x) not in (float,int) or not math.isfinite(x): raise ValueError('Invalid number')
    return float(x)

def v_category(matches):
    # Merge overlapping windows into intervals; adjacent windows that merely touch
    # are disjoint mathematically, but are not proof of separate audible barks.
    offsets=sorted({v_number(m['offset']) for m in matches if m['margin']>=.15})
    independent=0; end=-1
    for x in offsets:
        if x>=end-1e-8: independent+=1;end=x+.5
    return ('repeated' if len(offsets)>=2 else 'single' if offsets else 'possible',len(offsets),independent)

V_SOUND_TAGS = ('target','other_dog','unsure_dog','wind','leaves','water','birds','rooster','aircraft','vehicles','machinery','other')
V_SOUND_PREFIX = '[Sound events v1 (0.1s): '

def v_check_sound_events(notes,seconds):
    if not isinstance(notes,str) or not notes.startswith(V_SOUND_PREFIX):return
    head,sep,_=notes.partition('\n')
    if not sep or not head.endswith(']'):raise ValueError('Invalid sound annotation header')
    events=head[len(V_SOUND_PREFIX):-1].split(';')
    if not 1<=len(events)<=50:raise ValueError('Invalid sound annotation count')
    last=-1
    for event in events:
        m=re.fullmatch(r'(0|[1-9][0-9]{0,3})=([a-z_]+)',event)
        if not m:raise ValueError('Invalid sound annotation')
        t=int(m[1])
        if not last<=t<=math.floor(seconds*10+1e-7) or m[2] not in V_SOUND_TAGS:raise ValueError('Sound annotation outside recording or unknown tag')
        last=t

def v_key(r): return r['id']+'|'+r['sha256']

def v_labels(root):
    p=root/VALIDATION_FILE
    if not p.exists() and not p.is_symlink(): return {'schema':1,'reviews':{},'history':[]}
    d=json.loads(v_read(root,VALIDATION_FILE,32*1024**2))
    if not isinstance(d,dict) or d.get('schema')!=1 or not isinstance(d.get('reviews'),dict) or not isinstance(d.get('history'),list): raise ValueError('Invalid validation store; not overwritten')
    return d

def v_write(root,d):
    if len(json.dumps(d,allow_nan=False).encode())>32*1024**2:raise ValueError('Validation store limit reached; preserve and migrate before further reviews')
    atomic_json(root/VALIDATION_FILE,d)

V_FRESH_START = 1797439317.274628 # Dec 16 2026 16:41:57 UTC: storage fix run start

def v_summary(d):
    counts={k:0 for k in V_LABELS}; groups={}; cohorts={'development':{},'dashboard':{},'independent':{}}
    for r in d['reviews'].values():
        counts[r['label']]+=1
        g=groups.setdefault(r['category'],{k:0 for k in V_LABELS});g[r['label']]+=1
        mode=r.get('provenance',{}).get('queue_mode');cohort='independent' if mode=='independent' else 'dashboard' if r['origin']=='dashboard' and r['start']>=V_FRESH_START and mode not in ('priority','disagreement','suggested') else 'development'
        c=cohorts[cohort].setdefault(r['category'],{k:0 for k in V_LABELS});c[r['label']]+=1
    tags={};marked=0
    for r in d['reviews'].values():
        notes=r.get('notes','')
        if not notes.startswith(V_SOUND_PREFIX):continue
        try:v_check_sound_events(notes,r['end']-r['start'])
        except (TypeError,ValueError,KeyError):continue
        marked+=1
        for event in notes.split('\n',1)[0][len(V_SOUND_PREFIX):-1].split(';'):
            tag=event.split('=',1)[1];tags[tag]=tags.get(tag,0)+1
    decisions=collections.Counter(r.get('provenance',{}).get('suggested_decision') for r in d['reviews'].values() if r.get('provenance',{}).get('queue_mode')=='suggested')
    return {'counts':counts,'groups':groups,'cohorts':cohorts,'total':sum(counts.values()),'history_count':len(d['history']),'annotations':tags,'annotated_clips':marked,'suggested_decisions':{k:decisions[k] for k in ('yes','no','unsure')}}

# RC13 read-only observations; never change capture, retention or evidence.
import bisect
import collections
import datetime as dt
import hashlib
import json
import math
import os
import re
import stat
import time
import wave
from pathlib import Path

SR_RUN = re.compile(r'\d{8}T\d{6}Z-[0-9a-f]{8}\Z')
SR_MODEL = 'd90fb80faa02dd2321e9ca8d844de4d159679bcc23cda8094608b09abf4391b8'
SR_REF = 'a5e4c29be35beee08247ec051439f18cb03f9c0330a5f9a0d1fa893cd4c1dfdc'
SR_BASE = '610ee37caf53e665f7b2b10300b3fbc24a712c65535e40badc8eb8c38c4fc0bb'
SR_CUTOFF = 1797483391.114272 # First verified live v0.5 run (2026-12-17 04:56:31 UTC).
SR_LIMIT = 64*1024**2


def sr_read(root, relative, limit):
    """Read fixed relative regular file, no symlink path components or hardlinks."""
    p = Path(root).absolute() / relative
    if any(x in ('.', '..') for x in Path(relative).parts) or Path(relative).is_absolute():
        raise ValueError('Unsafe observation path')
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(p.anchor, flags | os.O_DIRECTORY)
    try:
        for part in p.parts[1:-1]:
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd); fd = child
        leaf = os.open(p.name, flags, dir_fd=fd)
    finally:
        os.close(fd)
    with os.fdopen(leaf,'rb') as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > limit:
            raise ValueError('Invalid/oversized observation file')
        raw = f.read(limit+1)
    if len(raw)>limit: raise ValueError('Oversized observation file')
    return raw


def sr_json(root, relative):
    d = json.loads(sr_read(root,relative,256*1024))
    if not isinstance(d,dict): raise ValueError('Expected observation object')
    return d


def sr_epoch(s):
    d=dt.datetime.fromisoformat(s.replace('Z','+00:00'))
    if d.tzinfo is None: raise ValueError('Unzoned observation timestamp')
    return d.timestamp()


def sr_num(x):
    if type(x) not in (int,float) or not math.isfinite(x): raise ValueError('Invalid observation number')
    return float(x)


def sr_pair(base, worker, run):
    if not SR_RUN.fullmatch(run) or base.get('run_id')!=run or worker.get('run_id')!=run or type(base.get('pid')) is not int or worker.get('pid')!=base['pid'] or base.get('script_sha256')!=SR_BASE or base.get('reference_sha256')!=SR_REF or worker.get('model_sha256')!=SR_MODEL or worker.get('reference_sha256')!=SR_REF or worker.get('mode') not in ('metadata_only_live_shadow','audio_linked_live_shadow') or worker.get('suppression') is not False:
        raise ValueError('Shadow provenance mismatch')


def sr_health(live, now=None):
    """Same bounded aggregate contract for dashboard and remote read-only diagnostics."""
    now=time.time() if now is None else now
    try:
        b=sr_json(live,'status.json');run=b['run_id']
        if not SR_RUN.fullmatch(run):raise ValueError('Invalid run ID')
        w=sr_json(live,'runs/'+run+'/v05-shadow-status.json');sr_pair(b,w,run)
        age=now-sr_epoch(w['updated_utc']);last=now-sr_epoch(w['last_scored_utc']) if w.get('last_scored_utc') else None
        base_age=now-sr_epoch(b['updated_utc']);packet=now-sr_epoch(b['last_packet_utc'])
        out={k:w.get(k) for k in ('run_id','pid','model_sha256','mode','state','scored_blocks','submitted_blocks','dropped_blocks','pending_blocks','errors','v05_only_strong_windows','v04_only_strong_windows','both_strong_windows','max_processing_seconds','shadow_audio_saved','shadow_audio_missing','shadow_audio_bytes','shadow_audio_budget_bytes','last_scored_utc')}
        out.update(heartbeat_age_seconds=round(age,2),last_scored_age_seconds=round(last,2) if last is not None else None,fresh_running_report=(w['state']=='running' and b['status']=='running' and all(-2<=v<=30 for v in (age,base_age,packet)) and last is not None and -2<=last<=30),suppression=False,identity_validated=False)
        return out
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError) as e:
        return {'state':'unavailable','fresh_running_report':False,'error':type(e).__name__}



# RC18: independent live provenance, no false comparison with retired v0.4.
SR_STANDALONE_SHA = '1d0467512102be789d171e04fb034e2694eb396836e10fba9bdc68c0c50bff0c'
SR_STANDALONE_MODE = 'v05_independent_live'
SR_STANDALONE_VERSION = '0.5-dev1-independent'
SR_CAPTURE = 'fe4394fd4c499716e80ff07743a4cb96a088d22fe869fb4810dd9988e18dc988'
_sr_pair_legacy = sr_pair
_sr_health_legacy = sr_health

def sr_pair(base,worker,run):
    if worker.get('mode')!=SR_STANDALONE_MODE:
        return _sr_pair_legacy(base,worker,run)
    if not SR_RUN.fullmatch(run) or base.get('run_id')!=run or worker.get('run_id')!=run or type(base.get('pid')) is not int or worker.get('pid')!=base['pid'] or base.get('version')!=SR_STANDALONE_VERSION or base.get('mode')!=SR_STANDALONE_MODE or base.get('script_sha256')!=SR_STANDALONE_SHA or base.get('capture_sha256')!=SR_CAPTURE or base.get('model_sha256')!=SR_MODEL or worker.get('model_sha256')!=SR_MODEL or base.get('reference_sha256')!=SR_REF or worker.get('reference_sha256')!=SR_REF or base.get('v04_evaluated') is not False or worker.get('v04_evaluated') is not False or worker.get('suppression') is not False or base.get('suppression') is not False:
        raise ValueError('Standalone provenance mismatch')

def sr_health(live,now=None):
    now=time.time() if now is None else now
    try:
        b=sr_json(live,'status.json')
        if b.get('mode')!=SR_STANDALONE_MODE:return dict(_sr_health_legacy(live,now),diagnostics_adapter='rc18')
        run=b['run_id']
        if not SR_RUN.fullmatch(run):raise ValueError('Invalid run')
        w=sr_json(live,'runs/'+run+'/v05-shadow-status.json');sr_pair(b,w,run)
        age=now-sr_epoch(w['updated_utc']);base_age=now-sr_epoch(b['updated_utc'])
        last=now-sr_epoch(w['last_scored_utc']) if w.get('last_scored_utc') else None
        packet=now-sr_epoch(b['last_packet_utc']) if b.get('last_packet_utc') else None
        keys=('run_id','pid','model_sha256','mode','state','v04_evaluated','scored_blocks','submitted_blocks','dropped_blocks','pending_blocks','errors','v05_strong_windows','v05_candidate_audio_missing_windows','max_processing_seconds','shadow_audio_saved','shadow_audio_missing','shadow_audio_bytes','shadow_audio_budget_bytes','audit_submitted','audit_files','audit_audio_missing','audit_pending','audit_errors','last_scored_utc')
        r={k:w.get(k) for k in keys};r.update(diagnostics_adapter='rc18',heartbeat_age_seconds=round(age,2),last_scored_age_seconds=round(last,2) if last is not None else None,fresh_running_report=w['state']=='running' and b['status']=='running' and last is not None and packet is not None and all(-2<=x<=30 for x in (age,base_age,last,packet)),suppression=False,identity_validated=False)
        return r
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError) as e:return {'diagnostics_adapter':'rc18','state':'unavailable','fresh_running_report':False,'error':type(e).__name__}

def sr18_base(live,now=None):
    """Return verified standalone summary; None means legacy mode, not standalone."""
    now=time.time() if now is None else now
    try:
        r=sr_json(live,'status.json')
        if r.get('mode')!=SR_STANDALONE_MODE:return None
        w=sr_health(live,now)
        if w.get('mode')!=SR_STANDALONE_MODE:return {'version':SR_STANDALONE_VERSION,'mode':SR_STANDALONE_MODE,'status':'unavailable','fresh_running_report':False,'v05_shadow':w}
        keys=('version','mode','run_id','pid','status','started_utc','updated_utc','last_packet_utc','requested_uid','model_sha256','reference_sha256','reference_role','capture_sha256','script_sha256','capture_seconds','elapsed_seconds','scored_blocks','strong_windows','possible_windows','candidate_audio_files','candidate_audio_missing_windows','audit_files','audit_audio_missing','audit_pending','audit_errors','sample_discontinuities','clock_discontinuities','invalid_sample_timestamps','discarded_frames','pending_unscored_frames','max_processing_seconds','disk_free_bytes','utc_day_audio_bytes','audio_budget_bytes','minimum_free_bytes','mic_rms_dbfs','v04_evaluated')
        return {**{k:r.get(k) for k in keys},'heartbeat_age_seconds':round(now-sr_epoch(r['updated_utc']),2),'packet_age_seconds':round(now-sr_epoch(r['last_packet_utc']),2) if r.get('last_packet_utc') else None,'fresh_running_report':w['fresh_running_report'],'v05_shadow':w,'note':'Standalone v0.5 screening, no v0.4 predictions; original Apple recorder independent.'}
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError):return None


def sr_reserved(row):
    """Pre-score deterministic partition of prospective periodic audits (25%)."""
    return row.get('source')=='audit' and row['start']>=SR_CUTOFF and int(hashlib.sha256(('v05-independent-audit-v1:'+row['id']).encode()).hexdigest(),16)%4==0


# RC14: link only complete, same-run, original-PCM shadow-only recordings.
import re
import math

SR_AUDIO_ID = re.compile(r'\d{8}T\d{6}Z-[0-9a-f]{8}/shadow-audio/\d{4}-\d{2}-\d{2}/shadow-\d+-\d+\.wav\Z')
SR_AUDIO_BYTES = 384044


def sr_audio_link(run, block, end, windows):
    a=block.get('shadow_audio')
    if a is None:return None
    if not isinstance(a,dict):raise ValueError('Invalid shadow audio metadata')
    if 'error' in a:
        if set(a)!= {'error'} or not isinstance(a['error'],str):raise ValueError('Invalid shadow audio failure')
        return None
    if set(a)!= {'path','sha256','start','end','bytes','frames'}:raise ValueError('Invalid shadow audio fields')
    frame,segment=block['block_end_frame'],block['segment']
    cid=run+'/'+a['path']
    if not SR_AUDIO_ID.fullmatch(cid) or not a['path'].endswith(f'/shadow-{segment}-{frame}.wav') or not re.fullmatch(r'[0-9a-f]{64}',a['sha256']):raise ValueError('Invalid shadow audio path or hash')
    start,stop=a['start'],a['end']
    if any(type(v) not in (int,float) or not math.isfinite(v) for v in (start,stop,end)) or abs(stop-end)>.01 or abs(stop-start-4)>.01 or type(a['bytes']) is not int or a['bytes']!=SR_AUDIO_BYTES or type(a['frames']) is not int or a['frames']!=192000:raise ValueError('Invalid shadow audio coverage')
    only=[t for t,old,new,g in windows if new and not old]
    if not only or any(t<start-.01 or t+.5>stop+.01 for t in only):raise ValueError('No contained v0.5-only strong window')
    return {'id':cid,'sha256':a['sha256'],'start':start,'end':stop,'source':'shadow','category':'shadow','matches':[],'strong_windows':0,'disjoint_windows':0}


# RC18: read independent v0.5 data without fabricating v0.4 absence.
def standalone_index(live,run,b,w,limit):
    sr_pair(b,w,run)
    raw=sr_read(live,'runs/'+run+'/v05-standalone-blocks.jsonl',limit)
    blocks=[];windows=[];audio_rows={};suggestions=[];seen=set();previous={}
    for line in raw[:raw.rfind(b'\n')+1].splitlines():
        x=json.loads(line);end=sr_epoch(x['block_end_utc']);frame=x['block_end_frame'];segment=x['segment']
        if x.get('mode')!='v05_independent_unverified' or x.get('v04_evaluated') is not False or type(frame) is not int or frame<192000 or frame%96000 or type(segment) is not int or segment<0 or (segment,frame) in seen or not isinstance(x['windows'],list) or len(x['windows'])>8 or x.get('v05_strong_windows')!=len(x['windows']) or frame<=previous.get(segment,0):raise ValueError('Invalid standalone scored block')
        previous[segment]=frame;seen.add((segment,frame));ws=[];frames=set()
        for q in x['windows']:
            f=q['frame'];t=sr_num(q['epoch_approx']);m=sr_num(q['v05_margin'])
            if type(f) is not int or f in frames or not frame-108000<=f<=frame-24000 or abs(t-(end+(f-frame)/48000))>.01 or q['duration_seconds']!=.5 or not .15<=m<=1:raise ValueError('Invalid standalone window')
            frames.add(f);ws.append((t,None,True,segment));suggestions.append((t,m,False,segment))
        if 'audio' in x:
            # Same verified original four-second PCM archive format, distinct
            # source semantics. No synthetic v0.4 prediction is persisted.
            ar=sr_audio_link(run,{'shadow_audio':x['audio'],'block_end_frame':frame,'segment':segment},end,ws)
            if ar is not None:
                if ar['id'] in audio_rows:raise ValueError('Duplicate standalone audio')
                audio_rows[ar['id']]=ar
        blocks.append((end,segment,frame,ws));windows.extend(ws)
    blocks.sort(key=lambda x:(x[0],x[1],x[2]))
    return len(raw),blocks,windows,audio_rows,suggestions


class ShadowIndex:
    def __init__(self, live, historical=False):
        self.blocks={};self.ends={};self.windows={};self.errors=[];self.bytes=0;self.audio_rows={};self.suggested_windows={};self.suggested_times={};self.standalone_runs=set()
        try:
            runs=Path(live)/'runs'
            if runs.is_symlink():raise ValueError('Unsafe run directory')
            ids=sorted((p.name for p in runs.iterdir() if SR_RUN.fullmatch(p.name) and not p.is_symlink() and p.is_dir()),reverse=True)
        except (OSError,ValueError) as e:
            self.errors.append('Run inventory: '+type(e).__name__);return
        if len(ids)>32 and not historical:self.errors.append('Older runs omitted by 32-run observation bound')
        for run in (ids if historical else ids[:32]):
            prefix='runs/'+run+'/'
            try:w=sr_json(live,prefix+'v05-shadow-status.json')
            except FileNotFoundError:continue # pre-v0.5 sessions
            except (OSError,ValueError,TypeError) as e:self.errors.append(run+': '+type(e).__name__);continue
            try:
                b=sr_json(live,prefix+'report.json');sr_pair(b,w,run)
                if w.get('mode')==SR_STANDALONE_MODE:
                    n,blocks,windows,audio_rows,suggestions=standalone_index(live,run,b,w,(V_MAX_LOG if historical else min(32*1024**2,SR_LIMIT-self.bytes)))
                    self.bytes+=n;self.standalone_runs.add(run)
                    self.blocks[run]=blocks;self.ends[run]=[x[0] for x in blocks];self.windows[run]=sorted(windows);self.audio_rows.update(audio_rows);self.suggested_windows[run]=sorted(suggestions);self.suggested_times[run]=[v[0] for v in self.suggested_windows[run]]
                    if historical:self.blocks.clear();self.ends.clear();self.windows.clear();self.suggested_windows.clear();self.suggested_times.clear()
                    continue
                raw=sr_read(live,prefix+'v05-shadow-blocks.jsonl',(V_MAX_LOG if historical else min(32*1024**2,SR_LIMIT-self.bytes)));self.bytes+=len(raw)
                blocks=[];windows=[];seen=set();prev=-math.inf;audio_rows={};suggestions=[]
                for line in raw[:raw.rfind(b'\n')+1].splitlines():
                    x=json.loads(line);end=sr_epoch(x['block_end_utc']);frame=x['block_end_frame'];segment=x['segment']
                    if type(frame) is not int or frame<192000 or frame%96000 or type(segment) is not int or segment<0 or end<prev or (segment,frame) in seen or not isinstance(x['windows'],list) or len(x['windows'])>16:raise ValueError('Invalid scored block')
                    seen.add((segment,frame));prev=end;ws=[];frames=set()
                    for q in x['windows']:
                        f=q['frame'];t=sr_num(q['epoch_approx']);a=q['v04_strong'];z=q['v05_strong']
                        if type(f) is not int or f in frames or not frame-108000<=f<=frame-24000 or abs(t-(end+(f-frame)/48000))>.01 or q['duration_seconds']!=.5 or type(a) is not bool or type(z) is not bool or not(a or z):raise ValueError('Invalid scored window')
                        frames.add(f);ws.append((t,a,z,segment))
                        # Scores are only available for strong v0.5 windows. A missing
                        # or malformed margin must not become a ranked suggestion or
                        # invalidate the existing disagreement/independent queues.
                        m=q.get('v05_margin')
                        if z and type(m) in (int,float) and math.isfinite(m) and .15<=m<=1:
                            suggestions.append((t,float(m),a,segment))
                    if (sum(z and not a for t,a,z,g in ws),sum(a and not z for t,a,z,g in ws),sum(a and z for t,a,z,g in ws))!=(x['v05_only'],x['v04_only'],x['both']):raise ValueError('Invalid disagreement counts')
                    if 'shadow_audio' in x:
                        try:
                            if w.get('mode')!='audio_linked_live_shadow':raise ValueError('Unexpected audio link in metadata-only run')
                            ar=sr_audio_link(run,x,end,ws)
                            if ar is not None:
                                if ar['id'] in audio_rows:raise ValueError('Duplicate audio reference')
                                audio_rows[ar['id']]=ar
                        except (ValueError,TypeError,KeyError,AttributeError) as e:
                            if len(self.errors)<100:self.errors.append(run+': invalid shadow audio link')
                    blocks.append((end,segment,frame,ws));windows.extend(ws)
                self.blocks[run]=blocks;self.ends[run]=[b[0] for b in blocks];self.windows[run]=sorted(windows);self.audio_rows.update(audio_rows);self.suggested_windows[run]=sorted(suggestions);self.suggested_times[run]=[v[0] for v in self.suggested_windows[run]]
                if historical:self.blocks.clear();self.ends.clear();self.windows.clear();self.suggested_windows.clear();self.suggested_times.clear()
            except (OSError,ValueError,TypeError,KeyError,OverflowError,AttributeError) as e:self.errors.append(run+': '+type(e).__name__)

    def clip_windows(self,row):
        run=row['id'].split('/')[0]
        if run not in self.blocks or row['source'] not in ('live','audit','shadow'):return []
        a,b=row['start'],row['end'];es=self.ends[run];out=[]
        for end,seg,frame,ws in self.blocks[run][bisect.bisect_left(es,a-.01):bisect.bisect_right(es,b+2.3)]:
            out.extend(w for w in ws if a-.01<=w[0] and w[0]+.5<=b+.01)
        return out

    def suggestion(self,row):
        # Exact same-run links only; never lend a score to an unrelated recording.
        run=row['id'].split('/')[0]
        if row.get('source') not in ('live','audit','shadow') or run not in self.suggested_windows:return None
        a,b=row['start'],row['end'];length=b-a
        if length<.5:return None
        times=self.suggested_times[run]
        choices=[w for w in self.suggested_windows[run][bisect.bisect_left(times,a-.01):bisect.bisect_right(times,b-.5+.01)] if a-.01<=w[0] and w[0]+.5<=b+.01]
        if not choices:return None
        t,margin,both,segment=max(choices,key=lambda w:(w[1],w[2],-w[0]))
        offset=max(0.,min(length-.5,t-a))
        excerpt_start=max(0.,min(offset-1.75,length-4.))
        return {'model_sha256':SR_MODEL,'run_id':run,'segment':segment,'offset_seconds':offset,'duration_seconds':.5,'excerpt_start_seconds':excerpt_start,'excerpt_end_seconds':min(length,excerpt_start+4.),'margin':margin,'both_strong':both,'v04_evaluated':run not in self.standalone_runs}

    def disagreement(self,row):
        if row['id'].split('/')[0] in self.standalone_runs:return 0,0
        ws=self.clip_windows(row)
        return sum(z and not a for t,a,z,g in ws),sum(a and not z for t,a,z,g in ws)

    def audit_flags(self,row):
        # Existing scheduled audit WAV is exactly ten seconds ending at a block boundary.
        # No negative inference unless all five two-second blocks are present in one segment.
        if row['source']!='audit' or abs(row['end']-row['start']-10)>.01:return None
        run=row['id'].split('/')[0];es=self.ends.get(run,[]);bs=self.blocks.get(run,[]);selected=[]
        for i in range(1,6):
            want=row['start']+i*2;j=bisect.bisect_left(es,want-.01)
            if j==len(es) or abs(es[j]-want)>.01:return None
            selected.append(bs[j])
        if len({x[1] for x in selected})!=1 or any(b[2]-a[2]!=96000 for a,b in zip(selected,selected[1:])):return None
        ws=[w for block in selected for w in block[3] if row['start']-.01<=w[0] and w[0]+.5<=row['end']+.01]
        return (None if run in self.standalone_runs else any(w[1] for w in ws)),any(w[2] for w in ws)

    def audit_summary(self, rows, reviews, verify, start, end):
        counts={k:{'clips':0,'v04_evaluated':0,'v04_strong':0,'v05_strong':0,'standalone_clips':0,'standalone_v05_strong':0} for k in ('T','O','N')};excluded=collections.Counter();n=0;seen=set();spans=[]
        for old in sorted(reviews.values(),key=lambda r:r['start']):
            if old.get('provenance',{}).get('queue_mode')!='independent' or not start<=old['start']<old['end']<=end:continue
            if n>=100:excluded['report_limit']+=1;continue
            n+=1;r=rows.get(old['id']);lab=old['label']
            if lab not in counts:excluded['unsure']+=1;continue
            if not r or r['sha256']!=old['sha256'] or abs(r['start']-old['start'])>.01 or abs(r['end']-old['end'])>.01 or not sr_reserved(r):excluded['provenance']+=1;continue
            if r['sha256'] in seen or any(a<r['end']+120 and b>r['start']-120 for a,b in spans):excluded['related_or_duplicate']+=1;continue
            flags=self.audit_flags(r)
            if flags is None:excluded['incomplete_scored_coverage']+=1;continue
            try:verify(r)
            except (OSError,ValueError,KeyError,EOFError,wave.Error):excluded['audio_verification']+=1;continue
            seen.add(r['sha256']);spans.append((r['start'],r['end']));c=counts[lab];c['clips']+=1;c['v05_strong']+=int(flags[1])
            if flags[0] is None:c['standalone_clips']+=1;c['standalone_v05_strong']+=int(flags[1])
            else:c['v04_evaluated']+=1;c['v04_strong']+=int(flags[0])
        return {'counts':counts,'excluded':dict(excluded),'model_sha256':SR_MODEL,'production_ready':False,'note':'Frozen-model clip-level results on reserved periodic audits. Not population recall or source identity validation. Future training must exclude these audits.'}

    def timeline(self, rows, start, end):
        # The same-run recording index is not a hash check. Never report lead span as barking duration.
        intervals=collections.defaultdict(list)
        for r in rows.values():
            if r['source'] in ('live','audit','shadow') and r['start']<end and r['end']>start:intervals[r['id'].split('/')[0]].append((r['start'],r['end']))
        for v in intervals.values():v.sort()
        leads=[];total=collections.Counter()
        for run,ws in self.windows.items():
            coverage=intervals[run];starts=[x[0] for x in coverage];maxends=[]
            for a,b in coverage:maxends.append(max(b,maxends[-1] if maxends else b))
            lead=None
            for t,a,z,g in ws:
                if t<start or t+.5>end:continue
                k=bisect.bisect_right(starts,t+.01)-1;linked=k>=0 and maxends[k]>=t+.5-.01
                kind='v05_standalone' if a is None else 'both' if a and z else 'v04_only' if a else 'v05_only';total[kind]+=1
                if not linked:total['unlinked']+=1
                if kind in ('v05_only','v05_standalone') and not linked:total[kind+'_unlinked']+=1
                if lead is None or g!=lead['segment'] or t-lead['end']>60:
                    lead={'run_id':run,'segment':g,'start':t,'end':t+.5,'window_union_seconds':.5,'windows':1,'unlinked_windows':int(not linked),'v05_only_windows':int(kind=='v05_only')};leads.append(lead)
                else:
                    lead['window_union_seconds']+=max(0,t+.5-max(t,lead['end']));lead['end']=max(lead['end'],t+.5);lead['windows']+=1;lead['unlinked_windows']+=int(not linked);lead['v05_only_windows']+=int(kind=='v05_only')
        leads.sort(key=lambda x:x['start'],reverse=True)
        return {'leads':leads[:50],'total_leads':len(leads),'counts':dict(total),'errors':self.errors[:20],'note':'Unverified strong windows, grouped within 60s and one run/segment. Gaps are unknown. Window union is detector-positive time, not verified barking duration. Linked means indexed same-run WAV coverage, not hash verification or proof of identity.'}


RC19_WORKER_CODE = '"""RC19: independent read-only historical replay, resumable per original SHA256.\nNever modifies WAVs, production model, recorder, reviews, or official statistics.\n"""\nimport collections, datetime as dt, hashlib, importlib.util, json, math, os, shutil, sqlite3, sys, time, wave, io\nfrom pathlib import Path\n\nALGORITHM=\'v05-historical-v1\'\nMODEL_ID=\'0.5-dev1-20261216T222710Z\'\nMODEL_SHA=\'d90fb80faa02dd2321e9ca8d844de4d159679bcc23cda8094608b09abf4391b8\'\nDB_NAME=\'historical-v1-\'+MODEL_SHA[:16]+\'.sqlite3\'\nREPORT_NAME=\'historical-v1-report.json\'\nRATE=48000\nHOP=12000\nWINDOW=24000\nBLOCK=192000\n# A score is a relative distance margin, NOT a probability or source identity.\nMARGIN=.15\n\ndef safe_private(root):\n    root=Path(root)\n    if root.is_symlink() or not root.is_dir() or root.stat().st_uid!=os.getuid(): raise ValueError(\'Unsafe development root\')\n    for name in (DB_NAME,DB_NAME+\'-journal\',DB_NAME+\'-wal\',DB_NAME+\'-shm\',REPORT_NAME):\n        p=root/name\n        if p.is_symlink() or (p.exists() and (not p.is_file() or p.stat().st_uid!=os.getuid() or p.stat().st_mode&0o077)):\n            raise ValueError(\'Unsafe history output: \'+name)\n    return root\n\ndef connect(root, readonly=False):\n    p=safe_private(root)/DB_NAME\n    if readonly:\n        return sqlite3.connect(p.as_uri()+\'?mode=ro\',uri=True,timeout=2)\n    if not p.exists():\n        fd=os.open(p,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600);os.close(fd)\n    db=sqlite3.connect(p,timeout=10)\n    db.execute(\'PRAGMA journal_mode=DELETE\')\n    db.execute(\'PRAGMA synchronous=FULL\')\n    db.execute(\'CREATE TABLE IF NOT EXISTS scores (sha TEXT PRIMARY KEY, algorithm TEXT NOT NULL, model TEXT NOT NULL, result TEXT NOT NULL)\')\n    db.execute(\'CREATE TABLE IF NOT EXISTS recordings (id TEXT PRIMARY KEY, sha TEXT NOT NULL, meta TEXT NOT NULL, result TEXT NOT NULL)\')\n    db.commit()\n    return db\n\ndef classify_pcm(pcm, model, extract, np, signal, cdist):\n    # Same frozen features, 4s causal view, 0.5s window and 0.25s hop.\n    # Do not invent context at the beginning or pad the tail.\n    # Final aligned 4s block recovers complete tail windows where possible.\n    n=len(pcm)\n    starts=list(range(0,max(0,n-BLOCK+1),2*RATE))\n    tail=((n-BLOCK)//HOP)*HOP\n    if tail>=0 and (not starts or tail>starts[-1]): starts.append(tail)\n    mu,sd,banks=model\n    windows={}\n    for base in starts:\n        raw=pcm[base:base+BLOCK]\n        f,_,t=extract(signal.resample_poly(raw.astype(np.float32)/32768,1,3))\n        take=(t+.5>2+1e-7)&(t+.5<=4+1e-7)\n        f,t=f[take],t[take]\n        if not len(f):continue\n        x=np.clip((f-mu)/sd,-8,8)\n        distances={}\n        for k,groups in banks.items():\n            v=np.stack([cdist(x,a).min(axis=1) for a in groups],axis=1)\n            distances[k]=np.partition(v,2,axis=1)[:,:3].mean(axis=1)\n        dn=distances[\'N\'];dt=distances[\'T\'];do=distances.get(\'O\')\n        bark=np.minimum(dt,do) if do is not None else dt\n        bm=(dn-bark)/(dn+bark+1e-9)\n        ident=(do-dt)/(do+dt+1e-9) if do is not None else None\n        for i,a in enumerate(t):\n            pos=base+int(round(float(a)*RATE))\n            if pos in windows or not 0<=pos<=n-WINDOW:continue\n            b=float(bm[i]);d=float(ident[i]) if ident is not None else None\n            if not math.isfinite(b) or (d is not None and not math.isfinite(d)):raise ValueError(\'Nonfinite score\')\n            if b>=MARGIN:\n                category=\'target_like\' if d is not None and d>=MARGIN else \'other_like\' if d is not None and d<=-MARGIN else \'bark_identity_uncertain\'\n            elif b<=-MARGIN:category=\'noise_like\'\n            else:category=\'uncertain\'\n            windows[pos]=[pos,round(b,5),round(d,5) if d is not None else None,category]\n    return {\'frames\':n,\'windows\':list(windows.values()),\'other_reference_available\':\'O\' in banks}\n\ndef unions(xs):\n    out=[]\n    for a,b in sorted(xs):\n        if b<=a:continue\n        if out and a<=out[-1][1]:out[-1][1]=max(out[-1][1],b)\n        else:out.append([a,b])\n    return out\n\ndef secs(xs):return round(sum(b-a for a,b in unions(xs)),3)\n\ndef summarize(rows):\n    counts=collections.Counter(); classes=collections.Counter(); source=collections.Counter(); labels=collections.Counter(); scanned=[];bark=[];available=[];indexed=[];daily=collections.defaultdict(lambda:collections.defaultdict(list))\n    def split_day(kind,a,b):\n        while b>a:\n            day=math.floor(a/86400)*86400;stop=min(b,day+86400)\n            daily[dt.datetime.fromtimestamp(day,dt.timezone.utc).date().isoformat()][kind].append((a,stop));a=stop\n    for meta,result in rows:\n        counts[\'recordings\']+=1;source[meta[\'source\']]+=1\n        indexed.append((meta[\'start\'],meta[\'end\']))\n        if meta.get(\'human_label\'):labels[meta[\'human_label\']]+=1\n        if result.get(\'error\'):\n            counts[\'errors\']+=1;continue\n        counts[\'processed\']+=1\n        available.append((meta[\'start\'],meta[\'end\']));split_day(\'verified_audio_seconds\',meta[\'start\'],meta[\'end\'])\n        if result.get(\'other_reference_available\'):counts[\'other_reference_available\']+=1\n        if not result[\'windows\']:counts[\'unscorable\']+=1\n        for pos,b,d,c in result[\'windows\']:\n            a=meta[\'start\']+pos/RATE;end=min(meta[\'end\'],a+WINDOW/RATE)\n            if end<=a:continue\n            scanned.append((a,end));split_day(\'scored_audio_seconds\',a,end);classes[c]+=1\n            split_day(c+\'_seconds\',a,end)\n            if c in (\'target_like\',\'other_like\',\'bark_identity_uncertain\'):\n                bark.append((a,end));split_day(\'bark_like_seconds\',a,end)\n    day_rows=[dict(date_utc=day,**{k:secs(v) for k,v in groups.items()}) for day,groups in sorted(daily.items())][-366:]\n    return {\'counts\':dict(counts),\'sources\':dict(source),\'window_categories\':dict(classes),\n            \'human_review_counts\':dict(labels),\'indexed_audio_union_seconds\':secs(indexed),\n            \'available_audio_union_seconds\':secs(available),\'scored_audio_union_seconds\':secs(scanned),\n            \'bark_like_union_seconds\':secs(bark),\'unscored_verified_seconds\':round(max(0,secs(available)-secs(scanned)),3),\n            \'daily_utc\':day_rows,\'daily_dates_omitted\':max(0,len(daily)-len(day_rows)),\'identity_validated\':False,\'official_statistics_changed\':False,\n            \'notes\':[\'Audio coverage only, not continuous time coverage. First causal context and incomplete tails can be unscored.\',\'Each duration is a union, not a sum of overlapping clips; different categories can overlap. UTC assignment uses original approximate timestamps.\',\'Target/other margins are provisional. Human clip labels are presence labels, not measured durations.\']}\n\ndef run(dash,core,home,check_live=True):\n    import numpy as np\n    from scipy import signal\n    from scipy.spatial.distance import cdist\n    home=Path(home);root=safe_private(home/\'BarkPrint-Development\')\n    jobpath=root/\'browser-training.json\';reportpath=root/REPORT_NAME\n    job={\'state\':\'running\',\'operation\':\'historical_replay\',\'started\':dash.iso(time.time()),\'message\':\'Building authenticated recording inventory (no evidence writes)\'}\n    def publish(report):\n        dash.atomic_json(reportpath,report)\n        dash.atomic_json(jobpath,job)\n    report={\'state\':\'running\',\'algorithm\':ALGORITHM,\'model_sha256\':MODEL_SHA,\'started\':job[\'started\'],\'identity_validated\':False,\'official_statistics_changed\':False}\n    db=None\n    def guard():\n        if shutil.disk_usage(root).free<20*1024**3:raise ValueError(\'Free disk reserve reached; replay stopped safely\')\n        if check_live:\n            dash.management_web.m.check_protection(home/\'BarkMonitor\')\n            w=dash.sr_health(home/\'BarkPrint-Live\')\n            if not w.get(\'fresh_running_report\') or w.get(\'mode\')!=dash.SR_STANDALONE_MODE or w.get(\'errors\') or w.get(\'dropped_blocks\') or w.get(\'audit_errors\'):\n                raise ValueError(\'Live capture unhealthy; replay stopped safely, cached results retained\')\n    try:\n        guard()\n        publish(report)\n        inv=dash.DogValidation(home/\'BarkMonitor\',live=home/\'BarkPrint-Live\')\n        rows=inv.inventory(force=True,historical=True)\n        if any(e.startswith((\'Original session \',\'Original inventory:\')) for e in inv.errors):raise ValueError(\'Original inventory incomplete; blind partition cannot be verified. No scores exposed.\')\n        reviews=dash.v_labels(inv.root)[\'reviews\']\n        reserved=dash.merge(inv.historical_withheld+[(r[\'start\']-120,r[\'end\']+120) for r in rows.values() if dash.sr_reserved(r)]+[(r[\'start\']-120,r[\'end\']+120) for r in reviews.values() if r.get(\'provenance\',{}).get(\'queue_mode\')==\'independent\'])\n        import bisect\n        ends=[b for a,b in reserved]\n        def held(r):\n            j=bisect.bisect_right(ends,r[\'start\']);return j<len(reserved) and reserved[j][0]<r[\'end\']\n        held_count=sum(held(r) for r in rows.values())\n        eligible=sorted((r for r in rows.values() if not held(r)),key=lambda r:(r[\'start\'],r[\'id\']))\n        report.update(inventory_count=len(rows),reserved_overlap_excluded=held_count,withheld_originals=inv.historical_withheld_count,inventory_warnings=inv.errors[:100],eligible=len(eligible),completed=0)\n        model=core.load_model(home,MODEL_SHA);db=connect(root)\n        # Rebuild the ID mapping for this scan; content-addressed scores survive interruptions.\n        with db:db.execute(\'DELETE FROM recordings\')\n        seen=set();reused=0;failed=0\n        for i,r in enumerate(eligible):\n            if i%10==0:guard()\n            meta={k:r[k] for k in (\'id\',\'sha256\',\'start\',\'end\',\'source\',\'category\',\'strong_windows\',\'disjoint_windows\',\'original_overlap\',\'live_overlap\')}\n            old=reviews.get(dash.v_key(r))\n            if old:meta[\'human_label\']=old[\'label\']\n            try:\n                raw=inv.verified(r) # verify EVERY source; no hash reuse for changed/missing files\n                prior=db.execute(\'SELECT result FROM scores WHERE sha=? AND algorithm=? AND model=?\',(r[\'sha256\'],ALGORITHM,MODEL_SHA)).fetchone()\n                if prior:\n                    result=json.loads(prior[0]);reused+=1\n                else:\n                    with wave.open(io.BytesIO(raw),\'rb\') as w:pcm=np.frombuffer(w.readframes(w.getnframes()),dtype=\'<i2\')\n                    result=classify_pcm(pcm,model,core.extract,np,signal,cdist)\n                    db.execute(\'INSERT OR REPLACE INTO scores VALUES (?,?,?,?)\',(r[\'sha256\'],ALGORITHM,MODEL_SHA,json.dumps(result,separators=(\',\',\':\'),allow_nan=False)))\n            except (OSError,ValueError,TypeError,KeyError,EOFError,wave.Error) as e:\n                failed+=1;result={\'error\':str(e)[:180]}\n            db.execute(\'INSERT OR REPLACE INTO recordings VALUES (?,?,?,?)\',(r[\'id\'],r[\'sha256\'],json.dumps(meta,separators=(\',\',\':\')),json.dumps(result,separators=(\',\',\':\'),allow_nan=False)))\n            db.commit()\n            seen.add(r[\'sha256\'])\n            if (i+1)%10==0 or i+1==len(eligible):\n                report.update(completed=i+1,reused_scores=reused,distinct_hashes=len(seen),failed=failed)\n                job[\'message\']=\'Historical replay: \'+str(i+1)+\' / \'+str(len(eligible))+\' clips; \'+str(reused)+\' reused; \'+str(failed)+\' failed\'\n                publish(report)\n            # Lower process priority is also set by parent; yield between recordings.\n            time.sleep(.02)\n        guard()\n        result=summarize((json.loads(a),json.loads(b)) for a,b in db.execute(\'SELECT meta,result FROM recordings\'))\n        report.update(result,state=\'completed\',finished=dash.iso(time.time()),reused_scores=reused,distinct_hashes=len(seen),failed=failed)\n        job.update(state=\'completed\',message=\'Historical screening completed. Identity and official statistics remain unchanged.\')\n    except Exception as e:\n        report.update(state=\'failed\',error=str(e)[:500]);job.update(state=\'failed\',message=str(e)[:500])\n    finally:\n        if db is not None:db.close()\n        job[\'finished\']=dash.iso(time.time());publish(report)\n'
RC19_WORKER_SHA = 'a8abe86c90ef2ab394f33c9809edfd2b0a7338391a0b16fac602ca3e63c24f99'

def historical_module():
    import types
    if hashlib.sha256(RC19_WORKER_CODE.encode()).hexdigest()!=RC19_WORKER_SHA:raise ValueError('Historical worker fingerprint mismatch')
    module=types.ModuleType('rc19_historical')
    exec(compile(RC19_WORKER_CODE,'rc19_historical.py','exec'),module.__dict__)
    return module

def historical_report(home):
    try:
        root=home/'BarkPrint-Development';m=historical_module()
        m.safe_private(root)
        r=json.loads(v_read(root,m.REPORT_NAME,256*1024))
        if r.get('model_sha256')!=m.MODEL_SHA or r.get('algorithm')!=m.ALGORITHM:raise ValueError('Invalid historical report provenance')
        return r
    except (OSError,ValueError,KeyError,TypeError):return {'state':'not_started'}

def historical_queue(self,start,end,limit):
    import collections,sqlite3
    home=self.root.parent
    report=historical_report(home)
    job=read_json(home/'BarkPrint-Development'/'browser-training.json',{})
    if job.get('operation')=='historical_replay' and job.get('state')=='running':raise ValueError('Historical replay is running; wait for completion')
    if report.get('state')!='completed':raise ValueError('Complete historical replay before loading its review queue')
    m=historical_module();db=m.connect(home/'BarkPrint-Development',readonly=True)
    try:
        d=v_labels(self.root);done=d['reviews'];seen_hash={r['sha256'] for r in done.values()};seen_times=merge([(r['start'],r['end']) for r in done.values()])
        pools=collections.defaultdict(list)
        for raw,result in db.execute('SELECT meta,result FROM recordings'):
            r=json.loads(raw);q=json.loads(result)
            if not (start<=r['start']<r['end']<=end) or v_key(r) in done or r['sha256'] in seen_hash or sr_reserved(r) or q.get('error'):continue
            if any(a<r['end'] and b>r['start'] for a,b in seen_times):continue
            windows=q.get('windows',[])
            if not windows:continue
            # Prioritize possible other dogs, then uncertain bark and target leads;
            # sample noise-like examples too, rather than silently rejecting them.
            c=collections.Counter(x[3] for x in windows)
            bucket=next((k for k in ('other_like','bark_identity_uncertain','target_like','uncertain','noise_like') if c[k]),None)
            if bucket:pools[bucket].append((c[bucket],r['start'],r))
        for pool in pools.values():pool.sort(key=lambda x:(x[0],x[1]),reverse=True)
        picked=[];hashes=set()
        while len(picked)<limit and any(pools.values()):
            for k in ('other_like','bark_identity_uncertain','target_like','uncertain','noise_like'):
                if len(picked)>=limit:break
                pool=pools[k]
                while pool:
                    _,_,r=pool.pop(0)
                    if r['sha256'] in hashes or any(x['start']<r['end']+30 and x['end']>r['start']-30 for x in picked):continue
                    try:self.verified(r)
                    except (OSError,ValueError,wave.Error,EOFError):continue
                    hashes.add(r['sha256']);picked.append(r);break
        now=time.monotonic()
        self.issued={k:v for k,v in self.issued.items() if v[0]>now-86400}
        if len(self.issued)>2000:self.issued.clear()
        items=[]
        for r in picked:
            ticket=secrets.token_urlsafe(24)
            self.issued[ticket]=(now,dict(r,queue_mode='priority',historical_model=m.MODEL_SHA))
            # Deliberately don't expose AI's prediction to the reviewer; listen and label.
            items.append({'ticket':ticket,'start':r['start'],'seconds':round(r['end']-r['start'],2),'audio':'/validation-audio/'+ticket})
        return {'items':items,'errors':report.get('inventory_warnings',[])[:20],'summary':v_summary(d),'health':self.health()}
    except sqlite3.Error as e:raise ValueError('Historical index unavailable') from e
    finally:db.close()


# RC20 fixed aggregate historical and excerpt-review readback.
# No per-record predictions, raw audio, arbitrary path or blind outcomes.
RC20_HISTORY_FILE='historical-v1-report.json'
RC20_ACTIVE_FILE='historical-active-labels-v1.json'
RC20_ALGORITHM='v05-historical-v1'
RC20_COUNTS=('T','O','N','U')

def rc20_fields(d,keys):
    return {k:d[k] for k in keys if k in d}

def rc20_aggregate(home):
    root=Path(home)/'BarkPrint-Development'
    out={'adapter':'rc20','historical':{'state':'not_started'},'active_learning':{'counts':dict.fromkeys(RC20_COUNTS,0),'total':0},'errors':[]}
    try:
        raw=sr_read(root,RC20_HISTORY_FILE,256*1024);d=json.loads(raw)
        if d.get('model_sha256')!=SR_MODEL or d.get('algorithm')!=RC20_ALGORITHM or d.get('state') not in ('running','completed','failed') or d.get('identity_validated') is not False or d.get('official_statistics_changed') is not False:raise ValueError('Unexpected historical provenance')
        h=rc20_fields(d,('state','algorithm','model_sha256','started','finished','inventory_count','eligible','completed','reserved_overlap_excluded','withheld_originals','reused_scores','distinct_hashes','failed','counts','sources','window_categories','human_review_counts','indexed_audio_union_seconds','available_audio_union_seconds','scored_audio_union_seconds','bark_like_union_seconds','unscored_verified_seconds','daily_utc','daily_dates_omitted','identity_validated','official_statistics_changed'))
        # Validate fixed scalar/map types before exposing aggregate only.
        for k in ('inventory_count','eligible','completed','reserved_overlap_excluded','withheld_originals','reused_scores','distinct_hashes','failed','daily_dates_omitted'):
            if k in h and (type(h[k]) is not int or h[k]<0):raise ValueError('Invalid historical count')
        if h.get('completed',0)>h.get('eligible',0):raise ValueError('Invalid completed count')
        allowed={'counts':('recordings','errors','processed','other_reference_available','unscorable'),'sources':('original','live','audit','shadow'),'window_categories':('target_like','other_like','bark_identity_uncertain','uncertain','noise_like'),'human_review_counts':RC20_COUNTS}
        for k,keys in allowed.items():
            if k in h:
                v=h[k]
                if not isinstance(v,dict) or any(a not in keys or type(b) is not int or b<0 for a,b in v.items()):raise ValueError('Invalid aggregate map')
        for k in ('indexed_audio_union_seconds','available_audio_union_seconds','scored_audio_union_seconds','bark_like_union_seconds','unscored_verified_seconds'):
            if k in h and (type(h[k]) not in (int,float) or not math.isfinite(h[k]) or h[k]<0):raise ValueError('Invalid duration')
        if 'daily_utc' in h:
            days=h['daily_utc']
            keys={'date_utc','verified_audio_seconds','scored_audio_seconds','target_like_seconds','other_like_seconds','bark_identity_uncertain_seconds','noise_like_seconds','uncertain_seconds','bark_like_seconds'}
            if not isinstance(days,list) or len(days)>366:raise ValueError('Invalid daily aggregates')
            for day in days:
                if not isinstance(day,dict) or set(day)-keys or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',day.get('date_utc','')) or any(type(v) not in (int,float) or not math.isfinite(v) or v<0 for k,v in day.items() if k!='date_utc'):raise ValueError('Invalid daily duration')
        h['inventory_warning_count']=len(d.get('inventory_warnings',[]));h['snapshot_sha256']=hashlib.sha256(raw).hexdigest()
        out['historical']=h
    except FileNotFoundError:pass
    except (OSError,ValueError,KeyError,TypeError,OverflowError) as e:out['errors'].append({'component':'historical','error':type(e).__name__});out['historical']={'state':'unavailable'}
    try:
        raw=sr_read(root,RC20_ACTIVE_FILE,16*1024**2);d=json.loads(raw)
        if d.get('schema')!=1 or not isinstance(d.get('labels'),dict):raise ValueError('Invalid active labels')
        counts=dict.fromkeys(RC20_COUNTS,0)
        for r in d['labels'].values():
            if r.get('label') not in counts or r.get('model_sha256')!=SR_MODEL:raise ValueError('Invalid active label')
            counts[r['label']]+=1
        out['active_learning']={'counts':counts,'total':sum(counts.values()),'snapshot_sha256':hashlib.sha256(raw).hexdigest(),'scope':'excerpt_only_development'}
    except FileNotFoundError:pass
    except (OSError,ValueError,KeyError,TypeError) as e:out['errors'].append({'component':'active_learning','error':type(e).__name__})
    return out


# RC20 historical active learning: separate, explicit excerpt-only human labels.
RC20_ACTIVE_FILE='historical-active-labels-v1.json'
RC20_REVIEW_LIMIT=20

def active_store(home):
    root=Path(home)/'BarkPrint-Development';p=root/RC20_ACTIVE_FILE
    if not p.exists() and not p.is_symlink():return {'schema':1,'labels':{}}
    raw=sr_read(root,RC20_ACTIVE_FILE,16*1024**2);d=json.loads(raw)
    if d.get('schema')!=1 or not isinstance(d.get('labels'),dict):raise ValueError('Invalid active label store')
    for k,r in d['labels'].items():
        if r.get('label') not in V_LABELS or r.get('model_sha256')!=SR_MODEL or k!=r.get('sha256'):raise ValueError('Invalid active label')
    return d

def active_counts(home):
    d=active_store(home);counts=dict.fromkeys(V_LABELS,0)
    for r in d['labels'].values():counts[r['label']]+=1
    return {'counts':counts,'total':sum(counts.values()),'scope':'excerpt_only_development'}

def active_window(windows,frames):
    # Select a useful 0.5s nomination, not a label. Round-robin across uncertain,
    # strong barking and noise pools; category is hidden from the listener.
    if type(frames) is not int or frames<24000:return None
    pools={'other_like':[],'bark_identity_uncertain':[],'target_like':[],'uncertain':[],'noise_like':[]}
    for w in windows:
        if not isinstance(w,list) or len(w)!=4:continue
        pos,b,identity,c=w
        if type(pos) is not int or pos<0 or pos+24000>frames or type(b) not in (int,float) or not math.isfinite(b) or c not in pools:continue
        pools[c].append((pos,float(b),identity))
    # Prefer uncertain identity when a bark is detected. Keep noise samples and
    # near-decision-boundary candidates in their own pools.
    for k in ('other_like','bark_identity_uncertain','target_like','uncertain','noise_like'):
        if not pools[k]:continue
        pos,b,_=max(pools[k],key=lambda w:(w[1] if k in ('other_like','bark_identity_uncertain','target_like') else -abs(w[1]),-w[0]))
        a=max(0,min(pos+12000-72000,frames-144000));z=min(frames,a+144000)
        # Score margin is used for ranking only; not returned to reviewer.
        return k,abs(b) if k=='uncertain' else -b,{'offset_frames':pos,'excerpt_start_frame':a,'excerpt_end_frame':z}
    return None

def active_queue(self,start,end,limit=20):
    import collections,sqlite3
    home=self.root.parent;report=historical_report(home)
    if report.get('state')!='completed':raise ValueError('Historical replay is not complete. Please wait before reviewing excerpts.')
    job=read_json(home/'BarkPrint-Development'/'browser-training.json',{})
    if job.get('operation')=='historical_replay' and job.get('state')=='running':raise ValueError('Historical replay is running. Please wait before reviewing excerpts.')
    d=v_labels(self.root);labels=active_store(home)['labels'];done=d['reviews'];seen_hash={r['sha256'] for r in done.values()}|set(labels)
    seen_times=merge([(r['start']-120,r['end']+120) if r.get('provenance',{}).get('queue_mode')=='independent' else (r['start'],r['end']) for r in done.values()]+[(r['start'],r['end']) for r in labels.values()])
    import bisect
    ends=[b for a,b in seen_times]
    def overlap(r):
        i=bisect.bisect_right(ends,r['start'])
        return i<len(seen_times) and seen_times[i][0]<r['end']
    m=historical_module();pools=collections.defaultdict(list)
    paired=rc25_module();current=self.inventory(force=True,historical=True)
    if any(e.startswith(('Original session ','Original inventory:')) for e in self.errors):raise ValueError('Original inventory incomplete')
    reserved=paired.reserved_intervals(sys.modules[__name__],self,current)
    cc=rc24_module();cp=home/'BarkPrint-Development'/('rc24-candidate-'+cc.CANDIDATE_SHA[:16]+'.sqlite3')
    def allowed(r):
        x=current.get(r['id'])
        return bool(x and x['sha256']==r['sha256'] and x['start']==r['start'] and x['end']==r['end'] and start<=r['start']<r['end']<=min(end,time.time()-120) and r['sha256'] not in seen_hash and not sr_reserved(r) and not overlap(r) and not paired.overlapping(reserved,r))
    def add_pair(r,pos,b,c,frames):
        pick=disagreement_window(pos,b,c,frames)
        if pick:
            k,rank,w=pick;pools[k].append((rank,r['start'],r['id'],r,w))
    cdb=None
    if rc24_compare(home).get('state')=='completed' and cp.is_file() and not cp.is_symlink() and cp.stat().st_uid==os.getuid() and not cp.stat().st_mode&0o077 and cp.stat().st_nlink==1:
        cdb=sqlite3.connect(cp.as_uri()+'?mode=ro',uri=True,timeout=5)
    
    try:
        db=m.connect(home/'BarkPrint-Development',readonly=True)
        try:
            for raw,result in db.execute('SELECT meta,result FROM recordings'):
                r=json.loads(raw);q=json.loads(result)
                if not allowed(r) or q.get('error'):continue
                if cdb:
                    cached=cdb.execute('SELECT frames,positions_hash,positives FROM candidate WHERE sha=? AND model=? AND algorithm=?',(r['sha256'],cc.CANDIDATE_SHA,cc.ALGORITHM)).fetchone()
                    if cached:
                        pos,b=cc.baseline_windows(q)
                        if cached[0]!=q['frames'] or cached[1]!=cc.positions_hash(pos):raise ValueError('Invalid archival candidate provenance')
                        add_pair(r,pos,b,json.loads(cached[2]),q['frames'])
                pick=active_window(q.get('windows',[]),q.get('frames'))
                if pick:
                    k,rank,w=pick;pools[k].append((rank,r['start'],r['id'],r,w))
        finally:db.close()
    except sqlite3.Error as e:raise ValueError('Historical index unavailable') from e
    finally:
        if cdb:cdb.close()
    if rc25_paired(home).get('state')=='completed':
        db=paired.connect(home/'BarkPrint-Development',readonly=True)
        try:
            for sha,raw,frames,p,b,c in db.execute('SELECT sha,meta,frames,pos,baseline,candidate FROM paired'):
                r=json.loads(raw)
                if sha!=r['sha256'] or not allowed(r):continue
                add_pair(current[r['id']],json.loads(p),json.loads(b),json.loads(c),frames)
        finally:db.close()
    # Deterministic round-robin across acoustic categories and days. At most
    # one item per nearby episode; do not repeatedly review identical SHA.
    daypools={}
    for k,p in pools.items():
        groups=collections.defaultdict(list)
        for row in p:groups[int(row[1]//86400)].append(row)
        for g in groups.values():g.sort(key=lambda x:(x[0],x[1],x[2]),reverse=True)
        daypools[k]=collections.deque(sorted(groups.items()))
    chosen=[];hashes=set()
    order=('candidate_only','baseline_only') if pools['candidate_only'] or pools['baseline_only'] else ('other_like','bark_identity_uncertain','uncertain','target_like','noise_like')
    while len(chosen)<min(limit,RC20_REVIEW_LIMIT) and any(daypools.get(k) for k in order):
        for k in order:
            q=daypools.get(k)
            if not q or len(chosen)>=min(limit,RC20_REVIEW_LIMIT):continue
            day,rows=q.popleft()
            while rows:
                _,_,_,r,w=rows.pop()
                if r['sha256'] in hashes or any(x['start']<r['end']+30 and x['end']>r['start']-30 for x,_ in chosen):continue
                try:self.verified(r)
                except (OSError,ValueError,wave.Error,EOFError):continue
                hashes.add(r['sha256']);chosen.append((r,w));break
            if rows:q.append((day,rows))
    now=time.monotonic();self.issued={k:v for k,v in self.issued.items() if v[0]>now-86400}
    if len(self.issued)>1900:raise ValueError('Playback ticket limit reached; retry later')
    items=[]
    for r,w in chosen:
        ticket=secrets.token_urlsafe(24)
        self.issued[ticket]=(now,dict(r,queue_mode='active_historical',active_window=w,historical_model=m.MODEL_SHA))
        items.append({'ticket':ticket,'start':r['start'],'seconds':round(r['end']-r['start'],2),'audio':'/validation-audio/'+ticket,'excerpt':'/validation-excerpt/'+ticket,'active':True})
    return {'items':items,'errors':[],'summary':v_summary(d),'health':self.health(),'active_learning':active_counts(home)}

def save_active(self,data,r):
    if set(data)!={'ticket','active_label'} or data['active_label'] not in V_LABELS:raise ValueError('Invalid excerpt classification')
    if r.get('queue_mode')!='active_historical' or r.get('historical_model')!=SR_MODEL or sr_reserved(r):raise ValueError('Invalid active review ticket')
    home=self.root.parent;root=home/'BarkPrint-Development';m=historical_module();m.safe_private(root)
    self.verified(r);w=r['active_window'];a=w['excerpt_start_frame'];b=w['excerpt_end_frame'];pos=w['offset_frames']
    if any(type(x) is not int for x in (a,b,pos)) or not 0<=a<=pos<pos+24000<=b or b-a>144000:raise ValueError('Invalid excerpt provenance')
    doc=active_store(home);old=doc['labels'].get(r['sha256']);digest=hashlib.sha256(data['ticket'].encode()).hexdigest()
    if old:
        if old.get('ticket_sha256')!=digest or old['label']!=data['active_label']:raise ValueError('Excerpt already reviewed; reload the batch')
    else:
        if any(r['sha256']==x['sha256'] or (r['start']<x['end']+(120 if x.get('provenance',{}).get('queue_mode')=='independent' else 0) and r['end']>x['start']-(120 if x.get('provenance',{}).get('queue_mode')=='independent' else 0)) for x in list(doc['labels'].values())+list(v_labels(self.root)['reviews'].values())):raise ValueError('Overlapping excerpt already reviewed; reload batch')
        # Never promote an excerpt decision to a full original recording label.
        row={k:r[k] for k in ('id','sha256','start','end','source','category')}
        row.update(label=data['active_label'],excerpt_start_frame=a,excerpt_end_frame=b,nomination_frame=pos,model_sha256=SR_MODEL,ticket_sha256=digest,utc=iso(time.time()),scope='excerpt_only_development')
        doc['labels'][r['sha256']]=row
        if len(json.dumps(doc,allow_nan=False).encode())>16*1024**2:raise ValueError('Active label store limit reached')
        atomic_json(root/RC20_ACTIVE_FILE,doc)
    return {'ok':True,'summary':v_summary(v_labels(self.root)),'active_learning':active_counts(home)}


class DogValidation:
    def __init__(self, root, live=None, archive=None):
        self.root=root;self.live=live or Path.home()/'BarkPrint-Live';self.archive=archive or Path.home()/'Documents/BarkMonitor-Archive'
        self.lock=threading.RLock();self.cached_at=0;self.rows={};self.errors=[];self.issued={};self._shadow_index=None;self._shadow_at=0
    def shadow_index(self):
        with self.lock:
            if self._shadow_index is None or time.monotonic()-self._shadow_at>=60:
                self._shadow_index=ShadowIndex(self.live);self._shadow_at=time.monotonic()
            return self._shadow_index
    def inventory(self, force=False, historical=False):
        with self.lock:
            if historical:self.historical_withheld=[];self.historical_withheld_count=0
            if not historical and not force and time.monotonic()-self.cached_at<30 and self.cached_at:return self.rows
            rows={};errors=[]
            # Original closed candidates only; preserve existing reserved partition.
            try:
                mig=json.loads(v_read(self.root,SAMPLE_MIGRATION,8*1024**2))
                asserted=mig['exposed']
                if not isinstance(asserted,list) or not all(isinstance(x,str) for x in asserted):raise ValueError('Invalid partition manifest')
                exposed=set(asserted);rv=reviews(self.root)
                for p in sorted(self.root.iterdir()):
                    if p.is_symlink() or not p.is_dir() or not SESSION.fullmatch(p.name):continue
                    try:
                        log=v_safe(self.root,p.name+'/events.csv')
                        if log.stat().st_size>V_MAX_LOG:raise ValueError('Oversized event log')
                        s=Session(p);_,s.events=s.ev.read(log)
                        if s.ev.bad_rows or not {'utc','event','detail'}.issubset(s.ev.header or []):raise ValueError('Invalid event log')
                        closed,active=s.clips();counts=__import__('collections').Counter(c['name'] for c in closed);open_names={c['name'] for c in active}
                        starts=__import__('collections').Counter(fields(e['detail'])[0] for e in s.events if e['event']=='clip_start')
                        for c in closed:
                            cid=p.name+'/'+c['name'];h=c['sha256'].lower();a,b=ts(c['start']),ts(c['end'])
                            if not V_ORIG.fullmatch(cid) or c['kind']!='candidate' or counts[c['name']]!=1 or starts[c['name']]!=1 or c['name'] in open_names or not V_SHA.fullmatch(h) or a is None or b is None or not 0<b-a<=600:continue
                            if cid not in exposed and int(hashlib.sha256(('v082-blind:'+cid).encode()).hexdigest(),16)%5==0:
                                if historical:self.historical_withheld.append((a-120,b+120));self.historical_withheld_count+=1
                                continue
                            if rv.get((p.name,c['name']),{}).get('status')=='test':
                                if historical:self.historical_withheld.append((a,b));self.historical_withheld_count+=1
                                continue
                            try:v_safe(self.root,cid)
                            except ValueError:continue
                            rows[cid]={'id':cid,'sha256':h,'start':a,'end':b,'source':'original','category':'original','matches':[],'strong_windows':0,'disjoint_windows':0}
                    except (OSError,ValueError,KeyError,TypeError) as e:errors.append('Original session '+p.name+': '+type(e).__name__)
            except (OSError,ValueError,KeyError,TypeError) as e:errors.append('Original inventory: '+type(e).__name__)
            # Candidate logs are append-only. Ignore partial final line; group by exact saved file.
            try:
                runs=self.live/'runs'
                if self.live.is_symlink() or runs.is_symlink():raise ValueError('Unsafe live root')
                for run in sorted(runs.iterdir()):
                    if run.is_symlink() or not run.is_dir() or not re.fullmatch(r'\d{8}T\d{6}Z-[0-9a-f]{8}',run.name):continue
                    local={};invalid=set()
                    for log,source in [('candidates.jsonl','live'),('audits.jsonl','audit')]:
                        try:
                            for e in v_lines(run,log):
                                rel=e.get('audio');h=e.get('sha256')
                                if not rel:continue
                                cid=run.name+'/'+rel
                                if not V_LIVE.fullmatch(cid) or not isinstance(h,str) or not V_SHA.fullmatch(h):continue
                                try:
                                    if source=='live':
                                        if e['run_id']!=run.name or not rel.split('/')[-1].startswith('candidate-'):raise ValueError('Invalid run')
                                        off=v_number(e['audio_offset_seconds']);margin=v_number(e['margin']);a=v_number(e['epoch_approx'])-off
                                        if not 0<=off<=120 or not .075<=margin<=1:raise ValueError('Invalid match')
                                        r=local.setdefault(cid,{'id':cid,'sha256':h,'start':a,'end':None,'source':source,'matches':[]})
                                        if r['sha256']!=h or abs(r['start']-a)>.01 or r['source']!=source:raise ValueError('Conflicting candidate metadata')
                                        r['matches'].append({'offset':off,'margin':margin})
                                    else:
                                        if not rel.split('/')[-1].startswith('audit-') or cid in local:raise ValueError('Conflicting audit metadata')
                                        a=v_epoch(e['utc_start_approx']);length=v_number(e['duration_seconds'])
                                        if not 0<length<=120:raise ValueError('Invalid audit length')
                                        local[cid]={'id':cid,'sha256':h,'start':a,'end':a+length,'source':source,'matches':[]}
                                except (ValueError,KeyError,TypeError,OverflowError):invalid.add(cid)
                        except (OSError,ValueError,KeyError,TypeError) as e:
                            errors.append(run.name+'/'+log+': '+type(e).__name__)
                            # Do not use partially parsed log as complete evidence.
                            invalid.update(k for k,v in local.items() if v['source']==source)
                    for cid,r in local.items():
                        if cid in invalid:continue
                        try:
                            p=v_safe(self.live,'runs/'+cid)
                            if not 44<=p.stat().st_size<=V_MAX_WAV:continue
                            with wave.open(str(p),'rb') as w:
                                if (w.getnchannels(),w.getsampwidth(),w.getframerate(),w.getcomptype())!=(1,2,48000,'NONE'):continue
                                length=w.getnframes()/48000
                            if not 0<length<=120 or (r['end'] is not None and abs(r['end']-r['start']-length)>.01) or any(m['offset']+.5>length+1e-6 for m in r['matches']):continue
                            r['end']=r['start']+length
                            r['category'],r['strong_windows'],r['disjoint_windows']=v_category(r['matches']) if r['source']=='live' else ('audit',0,0)
                            rows[cid]=r
                        except (ValueError,OSError,wave.Error,EOFError):continue
                    if invalid:errors.append(run.name+': '+str(len(invalid))+' invalid/conflicting audio references')
            except (OSError,ValueError,TypeError) as e:errors.append('BarkPrint inventory: '+type(e).__name__)
            # Shadow-only clips remain separate, indexed from validated block metadata.
            # Hash and PCM are verified again at issuance and playback.
            si=ShadowIndex(self.live,historical=True) if historical else self.shadow_index()
            errors.extend(si.errors if historical else si.errors[:20])
            for cid,r in si.audio_rows.items():
                try:
                    if cid in rows or v_safe(self.live,'runs/'+cid).stat().st_size!=SR_AUDIO_BYTES:raise ValueError('Invalid shadow WAV size')
                    rows[cid]=dict(r)
                except (OSError,ValueError):
                    if len(errors)<100:errors.append('Missing or invalid shadow WAV: '+cid)
            # Overlap is inventory evidence only, not a matched bark or a detector miss.
            original=merge([(r['start'],r['end']) for r in rows.values() if r['source']=='original'])
            live=merge([(r['start'],r['end']) for r in rows.values() if r['source']=='live'])
            import bisect
            oe=[b for a,b in original];le=[b for a,b in live]
            for r in rows.values():
                oi=bisect.bisect_right(oe,r['start']);li=bisect.bisect_right(le,r['start'])
                r['original_overlap']=oi<len(original) and original[oi][0]<r['end']
                r['live_overlap']=li<len(live) and live[li][0]<r['end']
            self.rows=rows;self.errors=errors;self.cached_at=time.monotonic();return rows
    def verified(self,r):
        cid=r['id'];shadow=bool(SR_AUDIO_ID.fullmatch(cid));root,rel=(self.root,cid) if V_ORIG.fullmatch(cid) else (self.live,'runs/'+cid) if V_LIVE.fullmatch(cid) or shadow else (None,None)
        if root is None:raise ValueError('Invalid recording identifier')
        raw=sr_read(root,rel,SR_AUDIO_BYTES) if shadow else v_read(root,rel,V_MAX_WAV)
        if shadow and (len(raw)!=SR_AUDIO_BYTES or r['source']!='shadow'):raise ValueError('Invalid shadow WAV')
        if hashlib.sha256(raw).hexdigest()!=r['sha256']:raise ValueError('Original checksum mismatch')
        with wave.open(io.BytesIO(raw),'rb') as w:
            if (w.getnchannels(),w.getsampwidth(),w.getframerate(),w.getcomptype())!=(1,2,48000,'NONE'):raise ValueError('Unsupported WAV')
            n=w.getnframes()
            if shadow and (n!=192000 or abs(n/48000-(r['end']-r['start']))>.01):raise ValueError('Invalid shadow PCM duration')
            if not n or len(w.readframes(n))!=2*n or abs(n/48000-(r['end']-r['start']))>2:raise ValueError('Invalid audio length')
        return raw
    def health(self):
        try:
            s=json.loads(v_read(self.live,'status.json',256*1024));age=round(time.time()-v_epoch(s['updated_utc']),1)
            keys=('run_id','status','capture_seconds','strong_windows','possible_windows','candidate_audio_files','candidate_audio_missing_windows','audit_files','audit_audio_missing','audio_budget_bytes','utc_day_audio_bytes','disk_free_bytes','sample_discontinuities','clock_discontinuities','mic_rms_dbfs')
            comparison={'state':'unavailable'}
            try:
                run=s['run_id']
                if not re.fullmatch(r'\d{8}T\d{6}Z-[0-9a-f]{8}',run):raise ValueError('Invalid run')
                elapsed=v_number(s.get('capture_seconds',0))
                try:
                    cp=self.live/'runs'/run/'comparison.json'
                    if not cp.exists() and not cp.is_symlink():raise FileNotFoundError()
                    c=json.loads(v_read(self.live,'runs/'+run+'/comparison.json',256*1024))
                    ca=max(0,time.time()-v_epoch(c['end_utc'])) if c.get('status')=='ok' else None
                    comparison={'state':('ok' if ca<=1200 else 'overdue') if ca is not None else 'error','age_seconds':round(ca) if ca is not None else None}
                except FileNotFoundError:comparison={'state':'scheduled' if elapsed<1200 else 'overdue'}
            except (OSError,ValueError,TypeError,KeyError):pass
            if s.get('mode')==SR_STANDALONE_MODE:comparison={'state':'not_applicable (v0.4 retired)'}
            return {**{k:s.get(k) for k in keys},'age_seconds':age,'fresh':0<=age<=30 and s['status']=='running','comparison':comparison,'v05_shadow':sr_health(self.live)}
        except (OSError,ValueError,TypeError,KeyError):return {'fresh':False,'status':'unavailable'}
    def range_activity(self,start,end):
        start=v_number(start);end=v_number(end)
        if not 0<end-start<=366*86400:raise ValueError('Invalid date range')
        with self.lock:
            rows=self.inventory();d=v_labels(self.root);done=d['reviews']
            seen_hash={r['sha256'] for r in done.values()};seen_times=merge([(r['start'],r['end']) for r in done.values()])
            import bisect
            ends=[b for a,b in seen_times];counts=dict.fromkeys(V_LABELS,0);total=eligible=excluded=0
            for r in rows.values():
                if not (r['start']>=start and r['end']<=end):continue
                total+=1;old=done.get(v_key(r));i=bisect.bisect_right(ends,r['start'])
                if old:counts[old['label']]+=1
                elif r['start']<V_FRESH_START or r['sha256'] in seen_hash or (i<len(seen_times) and seen_times[i][0]<r['end']):excluded+=1
                else:eligible+=1
            reviewed=sum(counts.values())
            return {'total':total,'reviewed':reviewed,'eligible':eligible,'excluded':excluded,'counts':counts,'errors':self.errors[:20]}
    def status(self):
        with self.lock:
            d=v_labels(self.root);return {'summary':v_summary(d),'health':self.health(),'alignment':self.annotation_alignment(d),'import_files':{n:(self.archive/n).is_file() for n in V_IMPORTS}}
    def annotation_alignment(self,d):
        rows=self.inventory();counts={};unmatched=0
        for r in d['reviews'].values():
            notes=r.get('notes','');source=rows.get(r['id'])
            if not notes.startswith(V_SOUND_PREFIX):continue
            if not source or source['sha256']!=r['sha256'] or source['source']!='live':continue
            try:v_check_sound_events(notes,source['end']-source['start'])
            except (ValueError,TypeError,KeyError):continue
            for event in notes.split('\n',1)[0][len(V_SOUND_PREFIX):-1].split(';'):
                n,tag=event.split('=',1);t=int(n)/10;v=counts.setdefault(tag,{'markers':0,'near_candidate':0,'near_strong':0});v['markers']+=1
                near=[m for m in source['matches'] if m['offset']<=t+.5 and m['offset']+.5>=t-1.5]
                v['near_candidate']+=bool(near);v['near_strong']+=any(m['margin']>=.15 for m in near)
        return counts
    def queue(self, start, end, limit=12, mode="balanced"):
        import random
        start=v_number(start);end=v_number(end)
        if not 0<end-start<=366*86400 or not 1<=limit<=20:raise ValueError('Invalid date range or queue size')
        if mode not in ('balanced','priority','audit','disagreement','independent','suggested','historical','active_historical'):raise ValueError('Invalid queue mode')
        if mode=='active_historical':
            with self.lock:return active_queue(self,start,end,RC20_REVIEW_LIMIT)
        if mode=='historical':
            with self.lock:return historical_queue(self,start,end,limit)
        start=max(start,V_FRESH_START)
        with self.lock:
            rows=self.inventory();d=v_labels(self.root);done=d['reviews'];seen_hash={v['sha256'] for v in done.values()};seen_times=[(v['start'],v['end']) for v in done.values()];pools={k:[] for k in ('repeated','single','possible','audit','original')}
            # Reserve audit groups before inspecting any scores; no overlapping development samples.
            reserved=merge([(r['start']-120,r['end']+120) for r in rows.values() if sr_reserved(r)])
            shadow=self.shadow_index() if mode in ('disagreement','suggested') else None
            warnings=shadow.errors[:20] if shadow is not None else []
            if mode=='disagreement':pools={'v05_only':[],'v04_only':[]}
            elif mode=='independent':pools={'audit':[]}
            elif mode=='suggested':pools={'suggested':[]}
            for r in rows.values():
                if not (r['start']>=start and r['end']<=end and v_key(r) not in done and r['sha256'] not in seen_hash):continue
                pad=120 if mode=='independent' else 0
                if any(a<r['end']+pad and b>r['start']-pad for a,b in seen_times):continue
                if mode=='independent':
                    if sr_reserved(r):pools['audit'].append(r)
                    continue
                if any(a<r['end'] and b>r['start'] for a,b in reserved):continue
                if mode=='suggested':
                    # One review per nearby episode across batches when possible.
                    if any(a<r['end']+30 and b>r['start']-30 for a,b in seen_times):continue
                    suggestion=shadow.suggestion(r)
                    if suggestion:pools['suggested'].append(dict(r,suggestion=suggestion))
                elif mode=='disagreement':
                    x,y=shadow.disagreement(r)
                    if x or y:pools['v05_only' if x>=y else 'v04_only'].append(r)
                elif r['category'] in pools:pools[r['category']].append(r)
            rng=random.SystemRandom()
            for p in pools.values():rng.shuffle(p)
            if mode=='priority':
                pools={k:pools[k] for k in ('repeated','single','original')}
                pools['repeated'].sort(key=lambda r:(r['disjoint_windows'],max((m['margin'] for m in r['matches']),default=0)))
                pools['single'].sort(key=lambda r:max((m['margin'] for m in r['matches']),default=0))
                pools['original'].sort(key=lambda r:not r['live_overlap'])
            elif mode=='audit':pools={'audit':pools['audit']}
            elif mode=='disagreement':
                for p in pools.values():p.sort(key=lambda r:sum(shadow.disagreement(r)))
            elif mode=='suggested':
                pools['suggested'].sort(key=lambda r:(r['suggestion']['margin'],r['suggestion']['both_strong'],-(r['end']-r['start']),r['start']))
            picked=[];hashes=set()
            while len(picked)<limit and any(pools.values()):
                for p in pools.values():
                    while p:
                        r=p.pop()
                        spacing=120 if mode=='independent' else 30
                        if r['sha256'] in hashes or any(x['start']<r['end']+spacing and x['end']>r['start']-spacing for x in picked):continue
                        try:self.verified(r)
                        except (OSError,ValueError,wave.Error,EOFError):continue
                        picked.append(r);hashes.add(r['sha256']);break
                    if len(picked)>=limit:break
            if mode!='suggested':rng.shuffle(picked)
            now=time.monotonic();self.issued={k:v for k,v in self.issued.items() if v[0]>now-86400}
            if len(self.issued)>2000: self.issued.clear()
            out=[]
            for r in picked:
                ticket=secrets.token_urlsafe(24);self.issued[ticket]=(now,dict(r,queue_mode=mode));item={'ticket':ticket,'start':r['start'],'seconds':round(r['end']-r['start'],2),'audio':'/validation-audio/'+ticket}
                if mode=='suggested':item.update(suggestion=r['suggestion'],excerpt='/validation-excerpt/'+ticket)
                out.append(item)
            return {'items':out,'errors':(self.errors+warnings)[:20],'summary':v_summary(d),'health':self.health()}
    def reviewed(self,start,end,offset=0):
        start=v_number(start);end=v_number(end)
        if not 0<end-start<=366*86400 or type(offset) is not int or not 0<=offset<=100000:raise ValueError('Invalid review range or offset')
        with self.lock:
            rows=self.inventory();d=v_labels(self.root)
            selected=sorted((r for r in d['reviews'].values() if r['start']>=start and r['end']<=end),key=lambda r:(r['start'],r['id']),reverse=True)
            now=time.monotonic();self.issued={k:v for k,v in self.issued.items() if v[0]>now-86400}
            if len(self.issued)>1900:raise ValueError('Review ticket limit reached')
            out=[];bad=[]
            for old in selected[offset:offset+12]:
                try:
                    r=rows[old['id']]
                    if r['sha256']!=old['sha256'] or abs(r['start']-old['start'])>.02 or abs(r['end']-old['end'])>.02:raise ValueError('Metadata mismatch')
                    self.verified(r);ticket=secrets.token_urlsafe(24)
                    self.issued[ticket]=(now,dict(r,review_revision=self.revision(old)))
                    out.append({'ticket':ticket,'start':old['start'],'seconds':round(old['end']-old['start'],2),'audio':'/validation-audio/'+ticket,'label':old['label'],'notes':old['notes']})
                except (OSError,ValueError,KeyError,TypeError,wave.Error,EOFError):bad.append(old['id'])
            return {'items':out,'errors':self.errors[:20]+[str(len(bad))+' unavailable reviewed clips'] if bad else self.errors[:20],'summary':v_summary(d),'health':self.health(),'next_offset':offset+12 if offset+12<len(selected) else None}
    @staticmethod
    def revision(row):
        return hashlib.sha256(json.dumps(row,sort_keys=True,allow_nan=False).encode()).hexdigest()
    def evidence(self,start,end,offset=0):
        start=v_number(start);end=v_number(end)
        if not 0<end-start<=366*86400 or type(offset) is not int or not 0<=offset<=100000:raise ValueError('Invalid evidence range or offset')
        with self.lock:
            rows=self.inventory();d=v_labels(self.root)
            selected=sorted((r for r in d['reviews'].values() if r['label']=='T' and r['start']>=start and r['end']<=end),key=lambda r:(r['start'],r['id']))
            now=time.monotonic();self.issued={k:v for k,v in self.issued.items() if v[0]>now-86400}
            if len(self.issued)>1900:raise ValueError('Playback ticket limit reached; restart dashboard or allow tickets to expire')
            out=[];bad=[]
            for r in selected[offset:offset+50]:
                try:
                    live=rows[r['id']]
                    if live['sha256']!=r['sha256'] or abs(live['start']-r['start'])>.02 or abs(live['end']-r['end'])>.02:raise ValueError('Metadata mismatch')
                    self.verified(live)
                    ticket=secrets.token_urlsafe(24);self.issued[ticket]=(now,dict(live,evidence_only=True))
                    out.append({k:r[k] for k in ('id','start','end','sha256','notes','origin')}|{'audio':'/validation-audio/'+ticket})
                except (OSError,ValueError,KeyError,TypeError,wave.Error,EOFError):bad.append(r['id'])
            spans=merge([(r['start'],r['end']) for r in out]);coverage=sum(b-a for a,b in spans)
            return {'items':out,'total_labeled':len(selected),'offset':offset,'next_offset':offset+50 if offset+50<len(selected) else None,'unavailable':bad,'coverage_seconds':coverage,'spans':spans,'errors':self.errors[:20],'shadow_timeline':self.shadow_index().timeline(rows,start,end),'independent_audit':self.shadow_index().audit_summary(rows,d['reviews'],self.verified,start,end)}
    def ticket(self,ticket):
        v=self.issued.get(ticket)
        if not v or time.monotonic()-v[0]>86400:raise ValueError('Review queue expired; load a fresh queue')
        return v[1]
    def audio(self,ticket):
        with self.lock:r=self.ticket(ticket)
        return self.verified(r)
    def excerpt(self,ticket):
        # Derived playback in memory only. The original WAV remains unchanged.
        with self.lock:
            r=self.ticket(ticket)
            if r.get('queue_mode')=='active_historical':
                k=r['active_window'];q={'excerpt_start_seconds':k['excerpt_start_frame']/48000,'excerpt_end_seconds':k['excerpt_end_frame']/48000}
            elif r.get('queue_mode')=='suggested' and r.get('suggestion'):q=r['suggestion']
            else:raise ValueError('No excerpt for ticket')
            raw=self.verified(r)
            with wave.open(io.BytesIO(raw),'rb') as w:
                rate=w.getframerate();n=w.getnframes()
                a=max(0,round(q['excerpt_start_seconds']*rate));b=min(n,round(q['excerpt_end_seconds']*rate))
                if not 0<=a<b<=n or b-a>4*rate:raise ValueError('Invalid excerpt coverage')
                w.setpos(a);pcm=w.readframes(b-a)
                if len(pcm)!=2*(b-a):raise ValueError('Incomplete excerpt')
            out=io.BytesIO()
            with wave.open(out,'wb') as w:
                w.setnchannels(1);w.setsampwidth(2);w.setframerate(rate);w.writeframes(pcm)
            return out.getvalue()
    def save_suggestion(self,data,r):
        if set(data)!={'ticket','decision','reason'} or data['decision'] not in ('yes','no','unsure'):raise ValueError('Invalid suggested review')
        decision,reason=data['decision'],data['reason']
        if not isinstance(reason,str) or reason not in ('','other_dog','aircraft','vehicles','wind','leaves','water','birds','rooster','machinery','other') or (decision!='no' and reason):raise ValueError('Invalid suggested review reason')
        if r.get('queue_mode')!='suggested' or not r.get('suggestion'):raise ValueError('Missing suggestion provenance')
        self.verified(r);d=v_labels(self.root);digest=hashlib.sha256(data['ticket'].encode()).hexdigest();old=d['reviews'].get(v_key(r))
        if old:
            p=old.get('provenance',{})
            if old.get('review_ticket_sha256')!=digest or p.get('suggested_decision')!=decision or p.get('suggested_reason')!=reason:raise ValueError('Review changed elsewhere; reload reviewed recordings')
            return {'ok':True,'summary':v_summary(d)}
        # Yes confirms target presence, not exact boundaries or independent identity.
        # No rejects only this excerpt, never asserts no barking in the whole clip.
        label='T' if decision=='yes' else 'U'
        note={'yes':'AI-assisted: human confirmed suggested sound. AI timestamp is approximate, not a manual marker.',
              'no':'AI-assisted: suggested sound rejected'+(' ('+reason+')' if reason else '')+'; full recording not classified.',
              'unsure':'AI-assisted: unsure about suggested sound; full recording not classified.'}[decision]
        provenance={'queue_ticket_sha256':digest,'queue_mode':'suggested','suggested_decision':decision,'suggested_reason':reason,'suggested_window':dict(r['suggestion'])}
        if self.save_row(d,r,label,note,'dashboard',provenance):
            d['reviews'][v_key(r)]['review_ticket_sha256']=digest;v_write(self.root,d)
        return {'ok':True,'summary':v_summary(d)}
    def save_row(self,d,r,label,notes,origin,provenance=None):
        if label not in V_LABELS or not isinstance(notes,str) or len(notes)>1000:raise ValueError('Invalid classification or note')
        key=v_key(r)
        old=d['reviews'].get(key)
        if old and old['label']==label and old['notes']==notes:return False
        if old and origin!='dashboard':return False
        item={k:r[k] for k in ('id','sha256','start','end','source','category','strong_windows','disjoint_windows','original_overlap','live_overlap')}
        item.update(label=label,notes=notes,origin=old['origin'] if old and origin=='dashboard' else origin,saved_utc=iso(time.time()))
        if old and old.get('provenance'):item['provenance']=old['provenance']
        elif provenance:item['provenance']=provenance
        d['reviews'][key]=item;d['history'].append(item)
        return True
    def save(self,data):
        with self.lock:
            r=self.ticket(data['ticket']);
            if r.get('evidence_only'):raise ValueError('Evidence playback is read-only')
            if r.get('queue_mode')=='active_historical':return save_active(self,data,r)
            if r.get('queue_mode')=='suggested':return self.save_suggestion(data,r)
            raw=self.verified(r)
            with wave.open(io.BytesIO(raw),'rb') as w:v_check_sound_events(data.get('notes',''),w.getnframes()/w.getframerate())
            d=v_labels(self.root)
            old=d['reviews'].get(v_key(r))
            if 'review_revision' in r:
                if not old or self.revision(old)!=r['review_revision']:raise ValueError('Review changed elsewhere; reload reviewed recordings')
            elif old and old.get('review_ticket_sha256')!=hashlib.sha256(data['ticket'].encode()).hexdigest():raise ValueError('Already reviewed by another queue; refresh')
            if self.save_row(d,r,data['label'],data.get('notes',''),'dashboard',{'queue_ticket_sha256':hashlib.sha256(data['ticket'].encode()).hexdigest(),'queue_mode':r.get('queue_mode','unspecified'),**({'historical_model':r['historical_model']} if r.get('historical_model') else {})}):
                # Persist a digest only; no live playback capability in review records.
                d['reviews'][v_key(r)]['review_ticket_sha256']=hashlib.sha256(data['ticket'].encode()).hexdigest()
                v_write(self.root,d)
            if 'review_revision' in r:r['review_revision']=self.revision(d['reviews'][v_key(r)])
            return {'ok':True,'summary':v_summary(d)}
    def import_prior(self):
        with self.lock:
            rows=self.inventory(force=True);d=v_labels(self.root);count=0;skips=[];duplicates=0
            for name in V_IMPORTS:
                try:
                    raw=v_read(self.archive,name,1024*1024)
                    if hashlib.sha256(raw).hexdigest()!=V_IMPORTS[name]:raise ValueError('Historical batch fingerprint mismatch')
                    batch=json.loads(raw)
                    if batch.get('schema')!='barkprint-listening-validation-v1' or not isinstance(batch.get('reviews'),list) or len(batch['reviews'])>100:raise ValueError('Invalid batch')
                    for x in batch['reviews']:
                        if not isinstance(x,dict):skips.append(name+': malformed review');continue
                        try:
                            r=rows[x['id']]
                            if r['sha256']!=x['sha256'] or abs(r['start']-v_number(x['start']))>.02 or abs(r['end']-v_number(x['end']))>.02:raise ValueError('Manifest mismatch')
                            self.verified(r)
                            if self.save_row(d,r,x['label'],x.get('notes',''),name,{'batch':batch['batch'],'exported_utc':batch['exported_utc'],'file_sha256':V_IMPORTS[name]}):count+=1
                            else:duplicates+=1
                        except (KeyError,ValueError,TypeError,OSError,wave.Error,EOFError) as e:skips.append(str(x.get('id','unknown'))+': '+type(e).__name__)
                except (OSError,ValueError,TypeError,KeyError) as e:skips.append(name+': '+type(e).__name__)
            if count:v_write(self.root,d)
            return {'ok':True,'imported':count,'already_present':duplicates,'skipped':skips,'summary':v_summary(d)}
# END v2.2 target-dog validation

# RC8: fixed, locally approved offline training. No live model or recorder changes.
AI_TRAIN_COMMIT = '4dd500c496d1dda8ceac2c466eebf91dec17b98f'
AI_TRAIN_SHA = '21e437958f352bb1a485a85160a7a3252f8b7415d3b9ba1965f0974baad4020f'
AI_TRAIN_PATH = 'development/barkprint-v05/train-dev1.json'
AI_RUN = re.compile(r'0\.5-dev1-\d{8}T\d{6}Z\Z')

AI_EVAL_CODE = "# Appended to the hash-verified dev1 trainer, running in the existing science venv.\nEVAL_ID='0.5-dev1-20261216T222710Z'\nEVAL_MODEL='d90fb80faa02dd2321e9ca8d844de4d159679bcc23cda8094608b09abf4391b8'\nEVAL_REF='a5e4c29be35beee08247ec051439f18cb03f9c0330a5f9a0d1fa893cd4c1dfdc'\nEVAL_CUTOFF=dt.datetime.fromisoformat('2026-12-16T22:29:10+00:00').timestamp()\n\ndef eval_bank(raw):\n    with np.load(io.BytesIO(raw),allow_pickle=False) as z:\n        mu=z['mu'];sd=z['sd'];banks={k:{} for k in ('T','N','O')}\n        for key in z.files:\n            if key in ('mu','sd'):continue\n            k,g=key.split('_');a=z[key]\n            if k not in banks or not g.isdigit() or not 1<=len(a)<=96 or a.ndim!=2 or a.shape[1]!=64 or not np.isfinite(a).all():raise ValueError('Invalid candidate bank')\n            banks[k][int(g)]=a\n        if mu.shape!=(64,) or sd.shape!=(64,) or not np.isfinite(mu).all() or not np.isfinite(sd).all() or np.any(sd<=0):raise ValueError('Invalid candidate normalization')\n        if min(len(banks[k]) for k in ('T','N'))<3:raise ValueError('Insufficient candidate banks')\n        return mu,sd,{k:v for k,v in banks.items() if len(v)>=3}\n\ndef eval_select(doc,manifest):\n    seen={r['sha256'] for r in manifest};end=max([EVAL_CUTOFF]+[r['end']+120 for r in manifest]);selected=[];excluded=collections.Counter()\n    for key,r in sorted(doc['reviews'].items(),key=lambda kv:(kv[1]['start'],kv[0])):\n        if r.get('provenance',{}).get('queue_mode')=='suggested':excluded['ai_suggested_development']+=1;continue\n        if r['label'] not in ('T','N','O'):excluded['unsure']+=1;continue\n        if r['start']<=end or r['sha256'] in seen:excluded['pre_freeze_or_training']+=1;continue\n        # v0.5-only audio is selected by the candidate itself, not a fair primary replay cohort.\n        # Keep those reviewed clips for the separate disagreement review, not as failed RC7 inventory reads.\n        if r['category']=='shadow' or '/shadow-audio/' in r['id']:excluded['shadow_selected_by_candidate']+=1;continue\n        if any(r['start']<q['end'] and r['end']>q['start'] for q in selected):excluded['overlap']+=1;continue\n        selected.append(r);seen.add(r['sha256'])\n    return selected,dict(excluded)\n\ndef eval_v04(x,base,ref):\n    found=[];fs=48000\n    for b in range(0,len(x),2*fs):\n        e=min(b+2*fs,len(x));a=max(0,e-30*fs)\n        found.extend(m for _,m in base.classify_block(x[a:e],ref,new_seconds=(e-b)/fs))\n    return max(found,default=-1.)\n\ndef eval_compare(x,base,ref,model):\n    f,_,_=features(x,base)\n    if not len(f):raise ValueError('No complete feature windows')\n    a=scores(f,model)['bark_like_margin'];b=eval_v04(x,base,ref)\n    return {'v05_strong':bool(np.any(a>=MARGIN)),'v04_strong':bool(b>=.15),'v04_possible_or_strong':bool(b>=.075)}\n\ndef evaluate_frozen():\n    for n,h in DEPS.items():checked(APP/n,h)\n    sys.path.insert(0,str(APP));base=load(LIVE/'barkprint-v04.py','bp04',BASE_HASH);dash=load(APP/'.dashboard-releases-v03'/(DASH_RELEASE+'.py'),'dash07',DASH_HASH)\n    root=H/'BarkPrint-Development';p=root/EVAL_ID\n    raw=dash.v_read(root,EVAL_ID+'/prototype.npz',32*1024**2)\n    if digest(raw)!=EVAL_MODEL:raise ValueError('Frozen model mismatch')\n    report=json.loads(dash.v_read(root,EVAL_ID+'/report.json',2*1024**2));manifest_raw=dash.v_read(root,EVAL_ID+'/dataset-manifest.json',16*1024**2);manifest=json.loads(manifest_raw)\n    if report['model_sha256']!=EVAL_MODEL or report['review_total']!=84 or not isinstance(manifest,list) or len(manifest)!=84:raise ValueError('Frozen training provenance mismatch')\n    checked(LIVE/'reference.npz',EVAL_REF);ref=base.load_reference(LIVE/'reference.npz');checked(LIVE/'reference.npz',EVAL_REF)\n    model=eval_bank(raw);data=dash.v_read(ROOT,dash.VALIDATION_FILE,32*1024**2);doc=json.loads(data);selected,excluded=eval_select(doc,manifest)\n    inv=dash.DogValidation(ROOT,LIVE);rows=inv.inventory(force=True);results=[];errors=[]\n    for r in selected:\n        try:\n            q=rows[r['id']]\n            if q['sha256']!=r['sha256'] or abs(q['start']-r['start'])>.02 or abs(q['end']-r['end'])>.02:raise ValueError('Inventory mismatch')\n            with wave.open(io.BytesIO(inv.verified(q)),'rb') as w:x=np.frombuffer(w.readframes(w.getnframes()),dtype='<i2')\n            result=eval_compare(x,base,ref,model)\n            results.append({**{k:r[k] for k in ('id','sha256','label','start','end','category')},**result})\n        except (OSError,ValueError,KeyError,TypeError,wave.Error,EOFError) as e:errors.append({'id':r['id'],'reason':str(e)[:160]})\n    group(results);counts={}\n    for k in ('T','N','O'):\n        rs=[r for r in results if r['label']==k];counts[k]={'clips':len(rs),'groups':len({r['group'] for r in rs}),**{a:sum(r[a] for r in rs) for a in ('v05_strong','v04_strong','v04_possible_or_strong')}}\n    result={'mode':'frozen_post_training_replay','candidate':EVAL_ID,'model_sha256':EVAL_MODEL,'reference_sha256':EVAL_REF,'training_manifest_sha256':digest(manifest_raw),'review_snapshot_sha256':digest(data),'cutoff_utc':dt.datetime.fromtimestamp(EVAL_CUTOFF,dt.timezone.utc).isoformat(),'counts':counts,'reviewed_snapshot_total':len(doc['reviews']),'selected_clips':len(selected),'evaluated_clips':len(results),'complete_for_selection':not errors and not inv.errors,'selection_policy':'all_eligible_nonoverlapping_nonshadow_non_assisted_clips','excluded':excluded,'failed_clips':len(errors),'inventory_errors':len(inv.errors),'production_ready':False,'limitations':['Clip replay with truncated prehistory is not continuous live recall. Selected reviews are not a representative sample.','No other-dog identity validation without independent other-dog examples.','Grouped clips may be correlated; fixed thresholds, no retraining or tuning.','Candidate-triggered shadow-only audio and AI-suggested development reviews are excluded from primary replay and remain available for separate development analysis. No clip-count cap; a 20-minute worker timeout remains.']}\n    os.umask(0o077);out=root/('evaluation-dev1-'+dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ'));out.mkdir(mode=0o700)\n    (out/'details.json').write_text(json.dumps({'results':results,'errors':errors},allow_nan=False));(out/'report.json').write_text(json.dumps(result,indent=2,allow_nan=False));print(json.dumps(result,allow_nan=False))\n"

SHADOW_WRAPPER_CODE = "#!/usr/bin/env python3\n\"\"\"BarkPrint v0.5 live shadow wrapper. Same v0.4 stream, bounded v0.5-only audio candidate.\nNot an additional microphone client; unverified clips are separate from baseline evidence. No live activation\nwithout a separately approved, verified local LaunchAgent transaction.\n\"\"\"\nimport argparse, datetime as dt, hashlib, importlib.util, io, json, math, os\nfrom pathlib import Path\nimport queue, re, shutil, sys, tempfile, threading, time, zipfile\n\nBASE_SHA = '610ee37caf53e665f7b2b10300b3fbc24a712c65535e40badc8eb8c38c4fc0bb'\nMODEL_ID = '0.5-dev1-20261216T222710Z'\nMODEL_SHA = 'd90fb80faa02dd2321e9ca8d844de4d159679bcc23cda8094608b09abf4391b8'\nREF_SHA = 'a5e4c29be35beee08247ec051439f18cb03f9c0330a5f9a0d1fa893cd4c1dfdc'\nSR = 48000\nBLOCK = 2 * SR\nWINDOW = SR // 2\nHOP = SR // 4\nMARGIN = .15\nMAX_LOG = 32 * 1024**2\nMIN_FREE = 20 * 1024**3\nRUN_RE = re.compile(r'\\d{8}T\\d{6}Z-[0-9a-f]{8}\\Z')\n\ndef digest(b): return hashlib.sha256(b).hexdigest()\ndef utc(t=None): return dt.datetime.fromtimestamp(time.time() if t is None else t, dt.timezone.utc).isoformat()\n\ndef read_safe(path, limit):\n    path = Path(path)\n    if any(p.is_symlink() for p in (path, path.parent)) or not path.is_file():\n        raise ValueError('Missing or unsafe file: ' + path.name)\n    with path.open('rb') as f: data = f.read(limit+1)\n    if len(data)>limit: raise ValueError('File exceeds size limit')\n    return data\n\ndef atomic(path, data):\n    fd, tmp = tempfile.mkstemp(prefix='.shadow-', dir=path.parent)\n    try:\n        with os.fdopen(fd, 'w') as f:\n            json.dump(data, f, allow_nan=False); f.flush(); os.fsync(f.fileno())\n        os.replace(tmp, path)\n    finally:\n        if os.path.exists(tmp): os.unlink(tmp)\n\ndef load_model(home, expected=MODEL_SHA):\n    import numpy as np\n    p = home/'BarkPrint-Development'/MODEL_ID\n    raw = read_safe(p/'prototype.npz', 32*1024**2)\n    if digest(raw)!=expected: raise ValueError('Frozen model checksum mismatch')\n    # Limit expanded arrays before NumPy reads them. Do not allow pickle.\n    with zipfile.ZipFile(io.BytesIO(raw)) as z:\n        if len(z.infolist())>1000 or sum(i.file_size for i in z.infolist())>64*1024**2:\n            raise ValueError('Model archive exceeds bounds')\n    with np.load(io.BytesIO(raw), allow_pickle=False) as z:\n        mu, sd = z['mu'], z['sd']\n        if mu.shape!=(64,) or sd.shape!=(64,) or not np.isfinite(mu).all() or not np.isfinite(sd).all() or np.any(sd<=0):\n            raise ValueError('Invalid normalization')\n        banks={k:[] for k in ('T','N','O')}\n        for k in z.files:\n            if k in ('mu','sd'): continue\n            if not re.fullmatch(r'[TNO]_\\d+', k): raise ValueError('Unknown model member')\n            a=z[k]\n            if a.ndim!=2 or a.shape[1]!=64 or not 1<=len(a)<=96 or not np.isfinite(a).all(): raise ValueError('Invalid reference group')\n            banks[k[0]].append(a)\n        if min(len(banks['T']),len(banks['N']))<3 or 0<len(banks['O'])<3: raise ValueError('Insufficient reference groups')\n        return mu,sd,{k:v for k,v in banks.items() if v}\n\ndef predict(raw, extract, model):\n    \"\"\"Same <=2s preceding context, 0.5s window and 0.25s hop as frozen trainer.\"\"\"\n    import numpy as np\n    from scipy import signal\n    from scipy.spatial.distance import cdist\n    if len(raw)!=2*BLOCK: raise ValueError('Expected four seconds of continuous PCM')\n    f, _, t = extract(signal.resample_poly(raw.astype(np.float32)/32768,1,3))\n    take=(t+.5>2+1e-7)&(t+.5<=4+1e-7)\n    f,t=f[take],t[take]\n    if not len(f): return []\n    mu,sd,banks=model; x=np.clip((f-mu)/sd,-8,8); distances={}\n    for k, groups in banks.items():\n        v=np.stack([cdist(x,a).min(axis=1) for a in groups],axis=1)\n        distances[k]=np.partition(v,2,axis=1)[:,:3].mean(axis=1)\n    n=distances['N']; bark=np.minimum(distances['T'],distances['O']) if 'O' in distances else distances['T']\n    margin=(n-bark)/(n+bark+1e-9)\n    return [(int(round(float(a)*SR)),float(v)) for a,v in zip(t,margin)]\n\n\"\"\"Stage 2: exclusive, bounded, original-PCM clips for v0.5-only strong windows.\"\"\"\nimport datetime as dt\nimport hashlib\nimport io\nimport math\nimport os\nfrom pathlib import Path\nimport re\nimport shutil\nimport stat\nimport tempfile\nimport wave\n\nSA_RATE = 48000\nSA_FRAMES = 4*SA_RATE\nSA_BUDGET = 1024**3\nSA_RESERVE = 20*1024**3\nSA_RUN = re.compile(r'\\d{8}T\\d{6}Z-[0-9a-f]{8}\\Z')\nSA_NAME = re.compile(r'shadow-\\d+-\\d+\\.wav\\Z')\n\n\ndef sa_dir(parent, name):\n    try:os.mkdir(name,mode=0o700,dir_fd=parent)\n    except FileExistsError:pass\n    return os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)\n\n\ndef sa_usage(runs,day):\n    # Use current UTC write day, not potentially discontinuous sample clock.\n    used=0\n    for r in runs.iterdir():\n        if not SA_RUN.fullmatch(r.name):continue\n        if r.is_symlink():raise ValueError('Symlink run')\n        d=r/'shadow-audio'/day\n        if (r/'shadow-audio').is_symlink() or d.is_symlink():raise ValueError('Symlink shadow audio directory')\n        if not d.exists():continue\n        for p in d.iterdir():\n            # Interrupted temporary writes count toward the budget too.\n            s=p.lstat()\n            if not stat.S_ISREG(s.st_mode):raise ValueError('Unsafe shadow audio entry')\n            used+=s.st_size\n    return used\n\n\nclass ShadowAudio:\n    def __init__(self,run,budget=SA_BUDGET,reserve=SA_RESERVE,free=None,clock=None):\n        self.run=Path(run);self.budget=budget;self.reserve=reserve;self.free=free or (lambda:shutil.disk_usage(self.run).free);self.clock=clock or (lambda:dt.datetime.now(dt.timezone.utc));self.day=None;self.used=0\n        self.saved=0;self.missing=0;self.bytes=0\n    def save(self,pcm,segment,end,anchor):\n        \"\"\"Called only on the existing bounded shadow worker, never on capture thread.\"\"\"\n        try:\n            if not SA_RUN.fullmatch(self.run.name) or self.run.parent.name!='runs' or self.run.is_symlink() or self.run.parent.is_symlink():raise ValueError('Unsafe run path')\n            if type(segment) is not int or segment<0 or type(end) is not int or end<SA_FRAMES or end%96000 or not math.isfinite(anchor) or len(pcm)!=2*SA_FRAMES:raise ValueError('Invalid PCM coverage')\n            t=self.clock()\n            if t.tzinfo is None:raise ValueError('UTC clock required')\n            day=t.astimezone(dt.timezone.utc).date().isoformat()\n            if day!=self.day:\n                self.used=sa_usage(self.run.parent,day);self.day=day\n            buf=io.BytesIO()\n            with wave.open(buf,'wb') as w:\n                w.setnchannels(1);w.setsampwidth(2);w.setframerate(SA_RATE);w.writeframes(pcm)\n            data=buf.getvalue()\n            if self.used+len(data)>self.budget:raise ValueError('shadow_audio_daily_budget')\n            if self.free()-len(data)<self.reserve:raise ValueError('shadow_audio_free_space_reserve')\n            filename=f'shadow-{segment}-{end}.wav'\n            root=os.open(self.run,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)\n            try:\n                ad=sa_dir(root,'shadow-audio')\n                try:\n                    dd=sa_dir(ad,day)\n                    try:\n                        # Exclusive create: no existing evidence can be overwritten.\n                        fd=os.open(filename,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=dd)\n                        self.used+=len(data) # conservative reservation even on partial write\n                        with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())\n                        # A link is emitted only after the complete file is durable.\n                        os.fsync(dd)\n                    finally:os.close(dd)\n                finally:os.close(ad)\n            finally:os.close(root)\n            self.saved+=1;self.bytes+=len(data)\n            return {'path':f'shadow-audio/{day}/{filename}','sha256':hashlib.sha256(data).hexdigest(),'start':anchor+(end-SA_FRAMES)/SA_RATE,'end':anchor+end/SA_RATE,'bytes':len(data),'frames':SA_FRAMES}\n        except (OSError,ValueError,TypeError,OverflowError) as exc:\n            self.missing+=1\n            return {'error':str(exc)[:200]}\n\n\nclass Shadow:\n    def __init__(self, run, model, extract, scorer=predict, disk_check=None):\n        self.run=Path(run); self.model=model; self.extract=extract; self.scorer=scorer\n        self.disk_check=disk_check or (lambda: shutil.disk_usage(self.run).free>=MIN_FREE)\n        self.q=queue.Queue(maxsize=2); self.stop=threading.Event(); self.disabled=threading.Event()\n        self.submitted=0;self.dropped=0;self.scored=0;self.errors=0;self.error=None\n        self.v05_only=0;self.v04_only=0;self.both=0;self.recent=[];self.last=None;self.max_seconds=0.\n        self.audio=ShadowAudio(self.run)\n        self.thread=threading.Thread(target=self.work,daemon=True,name='BarkPrint-v05-shadow')\n        self.thread.start()\n    def submit(self, raw, found, segment, end, anchor, history_len):\n        # Never do filesystem I/O, model fitting or waiting on capture thread.\n        if self.disabled.is_set() or self.stop.is_set():return\n        self.submitted+=1\n        if self.q.full():self.dropped+=1;return\n        try:self.q.put_nowait((raw[-2*BLOCK:].copy(),tuple(found),segment,end,anchor,history_len))\n        except queue.Full:self.dropped+=1\n        except Exception:self.dropped+=1\n    def status(self, state):\n        atomic(self.run/'v05-shadow-status.json',dict(schema=1,state=state,mode='audio_linked_live_shadow',run_id=self.run.name,pid=os.getpid(),model_id=MODEL_ID,model_sha256=MODEL_SHA,reference_sha256=REF_SHA,updated_utc=utc(),last_scored_utc=self.last,submitted_blocks=self.submitted,scored_blocks=self.scored,dropped_blocks=self.dropped,pending_blocks=self.q.qsize(),errors=self.errors,error=self.error,v05_only_strong_windows=self.v05_only,v04_only_strong_windows=self.v04_only,both_strong_windows=self.both,max_processing_seconds=round(self.max_seconds,3),recent_windows=self.recent[-100:],suppression=False,identity_validated=False,additional_audio_saved=self.audio.saved>0,shadow_audio_saved=self.audio.saved,shadow_audio_missing=self.audio.missing,shadow_audio_bytes=self.audio.bytes,shadow_audio_budget_bytes=self.audio.budget))\n    def process(self, item):\n        raw,found,segment,end,anchor,history_len=item\n        t0=time.monotonic(); new=self.scorer(raw,self.extract,self.model)\n        old={end-history_len+round(a*SR):v for a,v in found if v>=.15}\n        new={end-2*BLOCK+a:v for a,v in new if v>=MARGIN}\n        both=set(old)&set(new); aonly=set(new)-set(old); bonly=set(old)-set(new)\n        windows=[dict(frame=int(k),epoch_approx=anchor+k/SR,duration_seconds=.5,v04_strong=k in old,v05_strong=k in new,v04_margin=old.get(k),v05_margin=new.get(k)) for k in sorted(set(old)|set(new))]\n        row=dict(segment=segment,block_end_frame=end,block_end_utc=utc(anchor+end/SR),v05_only=len(aonly),v04_only=len(bonly),both=len(both),windows=windows)\n        if aonly:\n            row['shadow_audio']=self.audio.save(raw.astype('<i2',copy=False).tobytes(),segment,end,anchor)\n        data=(json.dumps(row,allow_nan=False,separators=(',',':'))+'\\n').encode()\n        log=self.run/'v05-shadow-blocks.jsonl'\n        if not self.disk_check() or (log.exists() and log.stat().st_size+len(data)>MAX_LOG):raise RuntimeError('Shadow metadata storage limit reached; original capture unaffected')\n        fd=os.open(log,os.O_WRONLY|os.O_CREAT|os.O_APPEND|os.O_NOFOLLOW,0o600)\n        with os.fdopen(fd,'ab') as f:f.write(data);f.flush()\n        self.scored+=1;self.v05_only+=len(aonly);self.v04_only+=len(bonly);self.both+=len(both)\n        self.recent=(self.recent+windows)[-100:];self.last=utc();self.max_seconds=max(self.max_seconds,time.monotonic()-t0)\n    def work(self):\n        try:\n            self.status('starting');last=0\n            while not self.stop.is_set():\n                try:item=self.q.get(timeout=.5)\n                except queue.Empty:item=None\n                if item is not None:self.process(item)\n                now=time.monotonic()\n                if now-last>=5:self.status('running' if self.scored else 'waiting_for_audio');last=now\n            self.status('stopped')\n        except Exception as e:\n            self.errors+=1;self.error=str(e)[:200];self.disabled.set()\n            try:self.status('failed')\n            except Exception:pass\n    def close(self):\n        self.stop.set();self.thread.join(timeout=1)\n\ndef attach(base, model):\n    \"\"\"Wrap exact v0.4 classifier. All v0.4 return values and evidence paths unchanged.\"\"\"\n    original_class=base.Pipeline;original_score=base.classify_block\n    class ParallelPipeline(original_class):\n        def __init__(self,*args,**kwargs):\n            super().__init__(*args,**kwargs)\n            try:self.parallel=Shadow(self.run,model,base.extract)\n            except Exception:self.parallel=None\n            def score(history, m, new_seconds=2):\n                found=original_score(history,m,new_seconds)\n                try:\n                    if self.parallel is not None and len(history)>=2*BLOCK and new_seconds==2:\n                        self.parallel.submit(history,found,self.segment,self.end,self.anchor,len(history))\n                except Exception:pass\n                return found\n            base.classify_block=score\n    base.Pipeline=ParallelPipeline\n    return original_class,original_score\n\ndef main():\n    p=argparse.ArgumentParser();p.add_argument('--run',action='store_true');a=p.parse_args()\n    if not a.run or sys.platform!='darwin' or os.getuid()==0:raise SystemExit('Requires logged-in macOS recording user and --run')\n    home=Path.home();live=home/'BarkPrint-Live';path=live/'barkprint-v04.py'\n    raw=read_safe(path,1024*1024)\n    if digest(raw)!=BASE_SHA:raise SystemExit('v0.4 baseline mismatch')\n    spec=importlib.util.spec_from_file_location('barkprint_baseline',path);base=importlib.util.module_from_spec(spec);spec.loader.exec_module(base)\n    try:\n        ref=read_safe(live/'reference.npz',32*1024**2)\n        if digest(ref)!=REF_SHA:raise ValueError('v0.4 reference mismatch')\n        model=load_model(home);attach(base,model)\n    except Exception as e:print('v0.5 disabled; continuing original v0.4: '+str(e),file=sys.stderr,flush=True)\n    # service keeps v0.4 report/version/hash and exact original capture behavior.\n    raise SystemExit(base.service(argparse.Namespace(minutes=None)))\nif __name__=='__main__':main()\n"
SHADOW_CONTROL_CODE = "\"\"\"RC12: bounded, locally approved BarkPrint transition including stopped-service recovery.\"\"\"\nimport datetime as dt, hashlib, json, os, plistlib, re, shutil, subprocess, sys, tempfile, time\nfrom pathlib import Path\n\nLABEL='local.barkprint.live.v04'\nBASE_SHA='610ee37caf53e665f7b2b10300b3fbc24a712c65535e40badc8eb8c38c4fc0bb'\nMODEL_ID='0.5-dev1-20261216T222710Z'\nMODEL_SHA='d90fb80faa02dd2321e9ca8d844de4d159679bcc23cda8094608b09abf4391b8'\nREF_SHA='a5e4c29be35beee08247ec051439f18cb03f9c0330a5f9a0d1fa893cd4c1dfdc'\nCAPTURE_SHA='fe4394fd4c499716e80ff07743a4cb96a088d22fe869fb4810dd9988e18dc988'\nRUN_RE=re.compile(r'\\d{8}T\\d{6}Z-[0-9a-f]{8}\\Z')\nTERMINAL=('stopped_by_user','completed','failed')\n\n\ndef sha(b):return hashlib.sha256(b).hexdigest()\ndef read(path,limit=1024*1024):\n    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():raise ValueError('Unsafe/missing '+path.name)\n    with path.open('rb') as f:data=f.read(limit+1)\n    if len(data)>limit:raise ValueError('Oversized '+path.name)\n    return data\n\ndef recent(s,limit=30):\n    try:return -2<=time.time()-dt.datetime.fromisoformat(s['updated_utc']).timestamp()<=limit\n    except (ValueError,KeyError,TypeError):return False\n\ndef replace(path,data,mode=0o600):\n    if path.is_symlink() or path.parent.is_symlink():raise ValueError('Unsafe destination')\n    fd,name=tempfile.mkstemp(prefix='.shadow-control-',dir=path.parent)\n    try:\n        with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())\n        os.chmod(name,mode);os.replace(name,path)\n    finally:\n        if os.path.exists(name):os.unlink(name)\n\nclass ShadowControl:\n    def __init__(self,home,wrapper_code,wrapper_sha):\n        self.home=Path(home);self.live=self.home/'BarkPrint-Live';self.base=self.live/'barkprint-v04.py';self.wrapper=self.live/'barkprint-v05-shadow.py'\n        self.plist=self.home/'Library'/'LaunchAgents'/(LABEL+'.plist');self.domain=f'gui/{os.getuid()}';self.target=self.domain+'/'+LABEL\n        self.code=wrapper_code;self.wrapper_sha=wrapper_sha;self.actions=[]\n    def status(self):\n        try:\n            s=json.loads(read(self.live/'status.json'));run=s['run_id']\n            if not RUN_RE.fullmatch(run):raise ValueError('Unexpected run')\n            p=plistlib.loads(read(self.plist));a=p.get('ProgramArguments',[])\n            if p.get('Label')!=LABEL or len(a)!=3 or a[1] not in (str(self.base),str(self.wrapper)) or a[2]!='--run':raise ValueError('Unexpected LaunchAgent configuration')\n            enabled=a[1]==str(self.wrapper);fresh=recent(s) and s.get('status')=='running';recoverable=s.get('status') in TERMINAL\n            info={'enabled':enabled,'original_barkprint_fresh':fresh,'recovery_eligible':recoverable,'barkprint_status':s.get('status'),'state':('stopped' if recoverable else 'stale') if not fresh else ('off' if not enabled else 'waiting_or_unavailable'),'model_sha256':MODEL_SHA,'run_id':run}\n            r=self.live/'runs'/run/'v05-shadow-status.json'\n            if fresh and enabled and r.exists():\n                w=json.loads(read(r,256*1024))\n                if w.get('run_id')==run and w.get('pid')==s.get('pid') and w.get('model_sha256')==MODEL_SHA and w.get('mode')=='metadata_only_live_shadow':\n                    info.update(worker=w,state=w['state'] if recent(w) else 'stale')\n            return info\n        except (ValueError,OSError,KeyError,TypeError,IndexError,plistlib.InvalidFileException) as e:return {'state':'unavailable','error':str(e)[:200]}\n    def command(self,*args):return subprocess.run(['/bin/launchctl',*args],capture_output=True,text=True,timeout=30)\n    def action(self,*args):\n        try:\n            r=self.command(*args);self.actions.append({'action':args[0],'target':args[-1],'exit':r.returncode,'detail':(r.stderr or r.stdout or '').strip()[:500]});return r\n        except (OSError,subprocess.TimeoutExpired) as e:\n            self.actions.append({'action':args[0],'target':args[-1],'detail':str(e)[:500]});raise\n    def registered(self):\n        r=self.command('print',self.target)\n        if r.returncode==0:return True\n        # Do not mistake failure to access the GUI domain for an unloaded job.\n        d=self.command('print',self.domain)\n        if d.returncode!=0:raise RuntimeError('Cannot inspect BarkPrint GUI domain: '+(d.stderr or '')[:300])\n        msg=(r.stderr+' '+r.stdout).lower()\n        if not any(x in msg for x in ('could not find service','service not found','no such process','could not find specified service')):raise RuntimeError('Cannot determine LaunchAgent registration: '+msg[:300])\n        return False\n    def pid(self):\n        r=self.command('print',self.target);m=re.search(r'(?m)^\\s*pid = (\\d+)\\s*$',r.stdout)\n        return int(m[1]) if r.returncode==0 and m else None\n    def wait_unloaded(self,seconds):\n        deadline=time.monotonic()+seconds\n        while True:\n            if not self.registered():return True\n            if time.monotonic()>=deadline:return False\n            time.sleep(.5)\n    def unload(self):\n        if not self.registered():return\n        # macOS may acknowledge bootout before the recorder exits and flushes its files.\n        for args in [('bootout',self.target),('bootout',self.domain,str(self.plist))]:\n            try:self.action(*args)\n            except (OSError,subprocess.TimeoutExpired):pass\n            if self.wait_unloaded(30):return\n        raise RuntimeError('BarkPrint LaunchAgent still registered after both bounded unload attempts: '+json.dumps(self.actions[-2:])[:1200])\n    def idle_lock(self):\n        import fcntl\n        path=self.live/'service.lock';deadline=time.monotonic()+30\n        while time.monotonic()<deadline:\n            fd=os.open(path,os.O_RDWR|os.O_NOFOLLOW)\n            try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB);return os.fdopen(fd,'r+')\n            except BlockingIOError:os.close(fd);time.sleep(.5)\n        raise RuntimeError('BarkPrint service lock remains busy; no duplicate recorder started')\n    def start(self):\n        if not self.registered():\n            r=self.action('bootstrap',self.domain,str(self.plist))\n            if r.returncode!=0 and not self.registered():raise RuntimeError('BarkPrint bootstrap failed: '+r.stderr[:500])\n        if self.pid() is None:\n            # Never use kickstart -k; do not kill an already running recorder.\n            r=self.action('kickstart',self.target)\n            if r.returncode!=0 and self.pid() is None:raise RuntimeError('BarkPrint kickstart failed: '+r.stderr[:500])\n    def check(self,enable):\n        if sys.platform!='darwin' or os.getuid()==0:raise ValueError('Local logged-in Mac required')\n        hold=json.loads(read(self.home/'BarkMonitor'/'retention-v05.json'))\n        if hold.get('hold') is not True or hold.get('enabled') is not False:raise ValueError('Evidence hold / disabled cleanup required')\n        if sha(read(self.base))!=BASE_SHA:raise ValueError('v0.4 source mismatch')\n        old=read(self.plist);p=plistlib.loads(old);a=p.get('ProgramArguments')\n        if p.get('Label')!=LABEL or p.get('Program') is not None or not isinstance(a,list) or len(a)!=3 or a[1] not in (str(self.base),str(self.wrapper)) or a[2]!='--run' or not Path(a[0]).is_file():raise ValueError('Unexpected LaunchAgent arguments')\n        s=json.loads(read(self.live/'status.json'));cfg=json.loads(read(self.live/'config.json'))\n        if not RUN_RE.fullmatch(s.get('run_id','')):raise ValueError('Unexpected BarkPrint run')\n        pid=self.pid();fresh=recent(s) and s.get('status')=='running' and pid==s.get('pid') and pid is not None\n        stopped=s.get('status') in TERMINAL and (pid is None or pid==s.get('pid'))\n        if not (fresh or stopped):raise ValueError('Unknown BarkPrint process state; no transition attempted')\n        if s.get('script_sha256')!=BASE_SHA or s.get('reference_sha256')!=REF_SHA or s.get('capture_sha256')!=CAPTURE_SHA or cfg.get('reference_sha256')!=REF_SHA or cfg.get('capture_sha256')!=CAPTURE_SHA or sha(read(self.live/'reference.npz',32*1024**2))!=REF_SHA or sha(read(self.live/'capture',32*1024**2))!=CAPTURE_SHA:raise ValueError('Capture provenance mismatch')\n        if s.get('audio_budget_bytes')!=10*1024**3 or s.get('minimum_free_bytes')!=10*1024**3:raise ValueError('Unexpected capture storage limits')\n        if enable:\n            if shutil.disk_usage(self.live).free<20*1024**3:raise ValueError('Insufficient disk reserve')\n            if sha(self.code)!=self.wrapper_sha:raise ValueError('Wrapper checksum mismatch')\n            compile(self.code,'barkprint-v05-shadow.py','exec')\n            if sha(read(self.home/'BarkPrint-Development'/MODEL_ID/'prototype.npz',32*1024**2))!=MODEL_SHA:raise ValueError('Frozen model mismatch')\n        return old,p,s\n    def verify(self,oldrun,enable):\n        deadline=time.monotonic()+90\n        while time.monotonic()<deadline:\n            try:\n                s=json.loads(read(self.live/'status.json'));info=self.status();pid=self.pid()\n                if s['run_id']!=oldrun and s.get('status')=='running' and recent(s) and s.get('capture_seconds',0)>=4 and s.get('script_sha256')==BASE_SHA and s.get('reference_sha256')==REF_SHA and s.get('capture_sha256')==CAPTURE_SHA and pid is not None and pid==s.get('pid') and info.get('enabled') is enable:\n                    if not enable or (info.get('state')=='running' and info.get('worker',{}).get('scored_blocks',0)>0):return info\n            except (ValueError,OSError,KeyError,TypeError):pass\n            time.sleep(1)\n        raise RuntimeError('New capture / shadow heartbeat did not verify')\n    def change(self,enable):\n        old,p,s=self.check(enable);was_enabled=p['ProgramArguments'][1]==str(self.wrapper);info=self.status()\n        if was_enabled==enable and info.get('original_barkprint_fresh') and (not enable or info.get('state')=='running'):\n            return {'state':'unchanged','status':info}\n        if enable:\n            if self.wrapper.exists() or self.wrapper.is_symlink():\n                if sha(read(self.wrapper))!=self.wrapper_sha:raise ValueError('Unexpected existing wrapper')\n            else:replace(self.wrapper,self.code)\n        # Always preserve the exact pre-transition plist; fallback is explicitly v0.4 only.\n        p['ProgramArguments'][1]=str(self.base);baseline=old if not was_enabled else plistlib.dumps(p)\n        p['ProgramArguments'][1]=str(self.wrapper if enable else self.base);new=plistlib.dumps(p)\n        backup=self.plist.with_name(self.plist.name+'.before-shadow-'+dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))\n        with backup.open('xb') as f:f.write(old);f.flush();os.fsync(f.fileno())\n        os.chmod(backup,0o600);mode=self.plist.stat().st_mode&0o777\n        try:\n            self.unload()\n            with self.idle_lock():replace(self.plist,new,mode)\n            self.start();info=self.verify(s['run_id'],enable)\n            return {'state':'complete','backup':backup.name,'status':info,'actions':self.actions}\n        except Exception as error:\n            try:\n                # If the known baseline plist was never changed, try starting that exact\n                # registered job directly instead of repeating the failed unload.\n                if read(self.plist)!=baseline:\n                    self.unload()\n                    with self.idle_lock():replace(self.plist,baseline,mode)\n                if not self.registered():\n                    with self.idle_lock():pass\n                self.start();info=self.verify('',False)\n            except Exception as rollback:raise RuntimeError('Change failed; baseline recovery unverified: '+str(error)[:500]+'; '+str(rollback)[:500]+'; commands '+json.dumps(self.actions[-4:])[:1200]) from rollback\n            return {'state':'rolled_back','error':str(error)[:500],'status':info,'backup':backup.name,'actions':self.actions}\n\nLEGACY_WRAPPER_SHA = \"9c9bd922278755632c7201fa6654c4eb2f874529438472a830afdb635165d64c\"\n\"\"\"RC14 extension for the exact RC12 controller; local browser approval only.\nUse a new wrapper path and preserve the running metadata-only wrapper as fallback.\n\"\"\"\nLegacyShadowControl = ShadowControl\n\nclass ShadowControl(LegacyShadowControl):\n    def __init__(self,home,wrapper_code,wrapper_sha):\n        super().__init__(home,wrapper_code,wrapper_sha)\n        self.legacy=self.wrapper;self.wrapper=self.live/'barkprint-v05-audio.py'\n\n    def mode_for(self,path):\n        return 'audio_linked_live_shadow' if path==str(self.wrapper) else 'metadata_only_live_shadow' if path==str(self.legacy) else None\n\n    def status(self):\n        try:\n            s=json.loads(read(self.live/'status.json'));run=s['run_id']\n            if not RUN_RE.fullmatch(run):raise ValueError('Unexpected run')\n            p=plistlib.loads(read(self.plist));a=p.get('ProgramArguments',[])\n            if p.get('Label')!=LABEL or len(a)!=3 or a[1] not in (str(self.base),str(self.legacy),str(self.wrapper)) or a[2]!='--run':raise ValueError('Unexpected LaunchAgent configuration')\n            expected=self.mode_for(a[1]);enabled=expected is not None;fresh=recent(s) and s.get('status')=='running';recoverable=s.get('status') in TERMINAL\n            info={'enabled':enabled,'audio_enabled':a[1]==str(self.wrapper),'original_barkprint_fresh':fresh,'recovery_eligible':recoverable,'barkprint_status':s.get('status'),'state':('stopped' if recoverable else 'stale') if not fresh else ('off' if not enabled else 'waiting_or_unavailable'),'model_sha256':MODEL_SHA,'run_id':run}\n            if fresh and enabled:\n                w=json.loads(read(self.live/'runs'/run/'v05-shadow-status.json',256*1024))\n                if w.get('run_id')==run and w.get('pid')==s.get('pid') and w.get('model_sha256')==MODEL_SHA and w.get('reference_sha256')==REF_SHA and w.get('mode')==expected and w.get('suppression') is False:\n                    info.update(worker=w,state=w['state'] if recent(w) else 'stale')\n            return info\n        except (ValueError,OSError,KeyError,TypeError,IndexError,plistlib.InvalidFileException) as e:return {'state':'unavailable','error':str(e)[:200]}\n\n    def check(self,enable):\n        # Reuse the complete RC12 preflight unchanged, including hold, disk,\n        # capture and model fingerprints; accept only the known existing paths.\n        old=read(self.plist);p=plistlib.loads(old);a=p.get('ProgramArguments',[])\n        if len(a)!=3:raise ValueError('Unexpected LaunchAgent arguments')\n        path=a[1]\n        if path==str(self.legacy):\n            if sha(read(self.legacy))!=LEGACY_WRAPPER_SHA:raise ValueError('Legacy wrapper checksum mismatch')\n            self.wrapper=self.legacy\n            try:result=super().check(enable)\n            finally:self.wrapper=self.live/'barkprint-v05-audio.py'\n        else:\n            if path==str(self.wrapper) and sha(read(self.wrapper))!=self.wrapper_sha:raise ValueError('Audio wrapper checksum mismatch')\n            result=super().check(enable)\n        if result[0]!=old:raise ValueError('LaunchAgent changed during preflight')\n        return result\n\n    def verify_path(self,oldrun,path):\n        expected=self.mode_for(path);deadline=time.monotonic()+90\n        while time.monotonic()<deadline:\n            try:\n                s=json.loads(read(self.live/'status.json'));info=self.status();pid=self.pid();p=plistlib.loads(read(self.plist))\n                if p['ProgramArguments'][1]==path and s['run_id']!=oldrun and s.get('status')=='running' and recent(s) and s.get('capture_seconds',0)>=4 and s.get('script_sha256')==BASE_SHA and s.get('reference_sha256')==REF_SHA and s.get('capture_sha256')==CAPTURE_SHA and pid is not None and pid==s.get('pid'):\n                    w=info.get('worker',{})\n                    if expected is None or (info.get('state')=='running' and w.get('mode')==expected and w.get('scored_blocks',0)>0 and w.get('errors')==0 and w.get('dropped_blocks')==0):return info\n            except (ValueError,OSError,KeyError,TypeError):pass\n            time.sleep(1)\n        raise RuntimeError('New capture / expected shadow mode did not verify')\n\n    def change(self,enable):\n        if type(enable) is not bool:raise ValueError('Fixed local action required')\n        old,p,s=self.check(enable);previous=p['ProgramArguments'][1];info=self.status()\n        desired=str(self.wrapper if enable else self.base)\n        if previous==desired and info.get('original_barkprint_fresh') and (not enable or info.get('state')=='running'):\n            return {'state':'unchanged','status':info}\n        if enable:\n            if self.wrapper.exists() or self.wrapper.is_symlink():\n                if sha(read(self.wrapper))!=self.wrapper_sha:raise ValueError('Unexpected existing audio wrapper')\n            else:replace(self.wrapper,self.code)\n        # Always prefer restoring the previously verified working mode on failure.\n        p['ProgramArguments'][1]=str(self.base);baseline=plistlib.dumps(p)\n        p['ProgramArguments'][1]=desired;new=plistlib.dumps(p)\n        fallback=[(old,previous)] if info.get('original_barkprint_fresh') and (previous==str(self.base) or info.get('state')=='running') else []\n        if not fallback or fallback[0][1]!=str(self.base):fallback.append((baseline,str(self.base)))\n        backup=self.plist.with_name(self.plist.name+'.before-audio-'+dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))\n        with backup.open('xb') as f:f.write(old);f.flush();os.fsync(f.fileno())\n        os.chmod(backup,0o600);mode=self.plist.stat().st_mode&0o777\n        if read(self.plist)!=old:raise ValueError('LaunchAgent changed before transition')\n        try:\n            self.unload()\n            with self.idle_lock():replace(self.plist,new,mode)\n            self.start();verified=self.verify_path(s['run_id'],desired)\n            return {'state':'complete','backup':backup.name,'status':verified,'actions':self.actions}\n        except Exception as error:\n            failures=[]\n            for restore,path in fallback:\n                try:\n                    if read(self.plist)!=restore:\n                        self.unload()\n                        with self.idle_lock():replace(self.plist,restore,mode)\n                    if not self.registered():\n                        with self.idle_lock():pass\n                    self.start();verified=self.verify_path('',path)\n                    return {'state':'rolled_back','error':str(error)[:500],'status':verified,'backup':backup.name,'actions':self.actions}\n                except Exception as rollback:failures.append(str(rollback)[:500])\n            raise RuntimeError('Audio transition failed; fallback unverified: '+str(error)[:500]+'; '+'; '.join(failures)+'; commands '+json.dumps(self.actions[-4:])[:1200]) from error\n"
SHADOW_WRAPPER_SHA = 'e87b806fe057f72a109cbdde178c4adf11147347ffb2ba10bc1485b95213ccee'
SHADOW_CONTROL_SHA = '487a0f4278b59f18648c85796374f30dcb05236c4d3aa0d42b9af571788fa92b'
SHADOW_CHILD_CODE = "\nhome=Path(sys.argv[1])\nenable=sys.argv[2]=='enable'\njobpath=home/'BarkPrint-Development'/'browser-training.json'\njob={'state':'running','operation':'shadow_enable' if enable else 'shadow_disable'}\ntry:\n    result=ShadowControl(home,WRAPPER_CODE,WRAPPER_SHA).change(enable)\n    job.update(result,message='BarkPrint transition: '+result['state']+(' — '+result['error'] if result.get('error') else ''))\nexcept Exception as e:\n    job.update(state='failed',message=str(e)[:2500])\njob['finished']=dt.datetime.now(dt.timezone.utc).isoformat()\nreplace(jobpath,json.dumps(job,allow_nan=False).encode())\n"

def shadow_controller(home):
    raw=SHADOW_CONTROL_CODE.encode()
    if hashlib.sha256(raw).hexdigest()!=SHADOW_CONTROL_SHA:raise ValueError('Shadow controller fingerprint mismatch')
    ns={'__name__':'shadow_control_bundle'}
    exec(compile(raw,'shadow_control.py','exec'),ns)
    return ns['ShadowControl'](home,SHADOW_WRAPPER_CODE.encode(),SHADOW_WRAPPER_SHA)

# Fixed browser-approved diagnostic adapter. No service control or arbitrary inputs.
import ast
import json
import hashlib
import os
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CONNECTOR_ANCHOR = "def _combined_health():\n    result = health()\n    result['barkprint'] = _bp_health()\n    return result\n"
CONNECTOR_NEW = "def _combined_health():\n    result = health()\n    result['barkprint'] = _bp_health()\n    result['barkprint']['v05_shadow'] = sr_health(Path.home() / 'BarkPrint-Live')\n    return result\n"
CONNECTOR_BIND = "TOOLS['get_system_health'] = (TOOLS['get_system_health'][0] + ' Includes BarkPrint shadow heartbeat when installed.', EMPTY, _combined_health)"
CONNECTOR_MARKER = '# BEGIN v0.5 aggregate diagnostic adapter (RC13)\n'


RC17_READBACK_OLD = "# BEGIN target-dog readback v1 (read-only)\nV_READBACK_START = 1797439317.274628\nV_READBACK_LABELS = ('T', 'O', 'N', 'U')\nV_READBACK_KEYS = ('id', 'sha256', 'start', 'end', 'label', 'notes', 'origin', 'saved_utc', 'source', 'category', 'strong_windows', 'disjoint_windows', 'original_overlap', 'live_overlap')\n\ndef target_validation(offset=0, limit=25):\n    import math\n    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 50:\n        raise ValueError('Invalid pagination')\n    try:\n        raw = json_file('target-dog-validation-v1.json')\n        status = 'not_initialized' if raw is None else 'available'\n        d = {'schema': 1, 'reviews': {}, 'history': []} if raw is None else raw\n        if not isinstance(d, dict) or d.get('schema') != 1 or not isinstance(d.get('reviews'), dict) or not isinstance(d.get('history'), list):\n            raise ValueError('Invalid store')\n        counts = dict.fromkeys(V_READBACK_LABELS, 0)\n        groups = {}\n        cohorts = {'development': {}, 'dashboard': {}}\n        rows = []\n        for key, r in d['reviews'].items():\n            if not isinstance(r, dict) or not all(k in r for k in V_READBACK_KEYS):\n                raise ValueError('Invalid row')\n            cid, digest = r['id'], r['sha256']\n            if not isinstance(cid, str) or len(cid) > 250 or not isinstance(digest, str) or not re.fullmatch('[0-9a-f]{64}', digest) or key != cid+'|'+digest:\n                raise ValueError('Invalid recording identity')\n            if r['label'] not in V_READBACK_LABELS or r['category'] not in ('original', 'audit', 'possible', 'single', 'repeated') or r['source'] not in ('original', 'audit', 'live'):\n                raise ValueError('Invalid classification')\n            if not all(type(r[k]) in (int, float) and math.isfinite(r[k]) for k in ('start', 'end')) or not 0 < r['end']-r['start'] <= 600:\n                raise ValueError('Invalid recording times')\n            if r['origin'] not in ('dashboard', 'BarkPrint-validation-results.json', 'BarkPrint-validation-batch2-results.json') or not isinstance(r['notes'], str) or len(r['notes']) > 1000 or not isinstance(r['saved_utc'], str) or len(r['saved_utc']) > 64:\n                raise ValueError('Invalid review metadata')\n            if not all(type(r[k]) is int and 0 <= r[k] <= 10000 for k in ('strong_windows', 'disjoint_windows')) or not all(type(r[k]) is bool for k in ('original_overlap', 'live_overlap')):\n                raise ValueError('Invalid match metadata')\n            label, category = r['label'], r['category']\n            cohort = 'dashboard' if r['origin'] == 'dashboard' and r['start'] >= V_READBACK_START else 'development'\n            counts[label] += 1\n            groups.setdefault(category, dict.fromkeys(V_READBACK_LABELS, 0))[label] += 1\n            cohorts[cohort].setdefault(category, dict.fromkeys(V_READBACK_LABELS, 0))[label] += 1\n            rows.append(pick(r, V_READBACK_KEYS))\n        rows.sort(key=lambda x: (x['saved_utc'], x['id'], x['sha256']), reverse=True)\n        return {'status': status, 'total': len(rows), 'history_count': len(d['history']), 'counts': counts, 'groups': groups, 'cohorts': cohorts, 'fresh_start_epoch': V_READBACK_START, 'offset': offset, 'next_offset': offset+limit if offset+limit < len(rows) else None, 'reviews': rows[offset:offset+limit], 'note': 'Saved human clip labels only; targeted samples, not population accuracy or proof of source. Audio integrity is not rechecked by this readback. No writes.'}\n    except (OSError, ValueError, TypeError, KeyError, OverflowError):\n        return {'status': 'unavailable', 'reviews': [], 'note': 'Store missing access or invalid; no data changed.'}\n\n_previous_training = TOOLS['get_training_progress'][2]\ndef _training_with_target_validation():\n    r = _previous_training()\n    r['target_dog_validation'] = target_validation()\n    return r\nTOOLS['get_training_progress'] = (TOOLS['get_training_progress'][0], EMPTY, _training_with_target_validation)\nTOOLS['list_target_dog_reviews'] = ('Read saved human target-dog classifications; no audio or writes.', {'type':'object','properties':{'offset':{'type':'integer','minimum':0},'limit':{'type':'integer','minimum':1,'maximum':50}},'additionalProperties':False}, target_validation)\n# END target-dog readback v1"
RC17_READBACK_NEW = "# BEGIN target-dog readback v2 (RC17 read-only)\n# Fixed sources only. Never modify the review store or reveal reserved blind predictions.\nV_READBACK_START = 1797439317.274628\nV_READBACK_LABELS = ('T', 'O', 'N', 'U')\nV_READBACK_KEYS = ('id', 'sha256', 'start', 'end', 'label', 'notes', 'origin', 'saved_utc', 'source', 'category', 'strong_windows', 'disjoint_windows', 'original_overlap', 'live_overlap')\nV_READBACK_MODE = ('balanced','priority','disagreement','audit','independent','suggested','unspecified')\nV_READBACK_SOURCES = {'original':('original',),'audit':('audit',),'live':('possible','single','repeated'),'shadow':('shadow',)}\nV_READBACK_REASONS = ('','other_dog','aircraft','vehicles','wind','leaves','water','birds','rooster','machinery','other')\nV_READBACK_MODEL_RE = re.compile(r'0\\.5-dev1-\\d{8}T\\d{6}Z\\Z')\nV_READBACK_EVAL_RE = re.compile(r'evaluation-dev1-\\d{8}T\\d{6}Z\\Z')\n\n\ndef v2_review_row(key, r):\n    if not isinstance(r, dict) or not all(k in r for k in V_READBACK_KEYS):\n        raise ValueError('Invalid row')\n    cid, digest = r['id'], r['sha256']\n    if not isinstance(cid, str) or len(cid)>250 or not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest) or key!=cid+'|'+digest:\n        raise ValueError('Invalid recording identity')\n    if r['label'] not in V_READBACK_LABELS or r['category'] not in V_READBACK_SOURCES.get(r['source'],()):\n        raise ValueError('Invalid classification')\n    orig = r['source']=='original'\n    pattern = r'[0-9a-fA-F-]{36}/bark-[0-9a-fA-F-]{36}\\.wav' if orig else r'\\d{8}T\\d{6}Z-[0-9a-f]{8}/shadow-audio/\\d{4}-\\d{2}-\\d{2}/shadow-\\d+-\\d+\\.wav' if r['source']=='shadow' else r'\\d{8}T\\d{6}Z-[0-9a-f]{8}/audio/\\d{4}-\\d{2}-\\d{2}/(?:candidate|audit)-[0-9-]+\\.wav'\n    if not re.fullmatch(pattern,cid):raise ValueError('Invalid recording path')\n    if not all(type(r[k]) in (int,float) and math.isfinite(r[k]) for k in ('start','end')) or not 0<r['end']-r['start']<=600:\n        raise ValueError('Invalid recording times')\n    if r['origin'] not in ('dashboard','BarkPrint-validation-results.json','BarkPrint-validation-batch2-results.json') or not isinstance(r['notes'],str) or len(r['notes'])>1000 or not isinstance(r['saved_utc'],str) or len(r['saved_utc'])>64:\n        raise ValueError('Invalid review metadata')\n    if not all(type(r[k]) is int and 0<=r[k]<=10000 for k in ('strong_windows','disjoint_windows')) or not all(type(r[k]) is bool for k in ('original_overlap','live_overlap')):\n        raise ValueError('Invalid match metadata')\n    p=r.get('provenance',{})\n    if not isinstance(p,dict):raise ValueError('Invalid provenance')\n    mode=p.get('queue_mode','unspecified')\n    if mode not in V_READBACK_MODE:raise ValueError('Invalid queue mode')\n    decision,reason=None,None\n    if mode=='suggested':\n        decision,reason=p.get('suggested_decision'),p.get('suggested_reason')\n        if decision not in ('yes','no','unsure') or reason not in V_READBACK_REASONS or (decision!='no' and reason):raise ValueError('Invalid saved suggestion')\n    row={k:r[k] for k in V_READBACK_KEYS}\n    row.update(queue_mode=mode,suggested_decision=decision,suggested_reason=reason)\n    return row\n\n\ndef target_validation(offset=0, limit=25):\n    if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=50:\n        raise ValueError('Invalid pagination')\n    try:\n        root=Path.home()/'BarkMonitor'\n        raw=sr_read(root,'target-dog-validation-v1.json',32*1024**2)\n        d=json.loads(raw)\n        if not isinstance(d,dict) or d.get('schema')!=1 or not isinstance(d.get('reviews'),dict) or not isinstance(d.get('history'),list):raise ValueError('Invalid store')\n        counts=dict.fromkeys(V_READBACK_LABELS,0);groups={};cohorts={'development':{},'dashboard':{},'independent':{}}\n        decisions=dict.fromkeys(('yes','no','unsure'),0);reasons={};modes={};rows=[];invalid=0\n        for key,r in d['reviews'].items():\n            try:row=v2_review_row(key,r)\n            except (ValueError,TypeError,KeyError,OverflowError):invalid+=1;continue\n            label,category,mode=row['label'],row['category'],row['queue_mode']\n            cohort='independent' if mode=='independent' else 'dashboard' if row['origin']=='dashboard' and row['start']>=V_READBACK_START and mode not in ('priority','disagreement','suggested') else 'development'\n            counts[label]+=1\n            groups.setdefault(category,dict.fromkeys(V_READBACK_LABELS,0))[label]+=1\n            cohorts[cohort].setdefault(category,dict.fromkeys(V_READBACK_LABELS,0))[label]+=1\n            modes.setdefault(mode,dict.fromkeys(V_READBACK_LABELS,0))[label]+=1\n            if mode=='suggested':\n                decisions[row['suggested_decision']]+=1\n                if row['suggested_decision']=='no':\n                    reason=row['suggested_reason'] or 'unspecified';reasons[reason]=reasons.get(reason,0)+1\n            rows.append(row)\n        rows.sort(key=lambda r:(r['saved_utc'],r['id'],r['sha256']),reverse=True)\n        return {'status':'partial' if invalid else 'available','adapter':'rc17-v2','complete':not invalid,'snapshot_sha256':hashlib.sha256(raw).hexdigest(),'total':len(rows),'stored_total':len(d['reviews']),'invalid_rows':invalid,'history_count':len(d['history']),'counts':counts,'groups':groups,'cohorts':cohorts,'queue_modes':modes,'suggested_decisions':decisions,'suggested_rejection_reasons':reasons,'fresh_start_epoch':V_READBACK_START,'offset':offset,'next_offset':offset+limit if offset+limit<len(rows) else None,'reviews':rows[offset:offset+limit],'note':'Human-reviewed labels only. Model-selected development answers are not independent accuracy. No unreviewed blind predictions; no writes.'}\n    except FileNotFoundError:\n        return {'status':'not_initialized','adapter':'rc17-v2','complete':False,'reviews':[]}\n    except (OSError,ValueError,TypeError,KeyError,OverflowError) as e:\n        return {'status':'unavailable','adapter':'rc17-v2','complete':False,'error_type':type(e).__name__,'reviews':[],'note':'Fixed validation snapshot could not be read; no data changed.'}\n\n\ndef v2_report_fields(row, keys):\n    return {k:row[k] for k in keys if k in row}\n\n\ndef v2_run_inventory(offset=0, limit=20):\n    if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=50:raise ValueError('Invalid run pagination')\n    root=Path.home()/'BarkPrint-Live';runs=root/'runs'\n    try:\n        if root.is_symlink() or runs.is_symlink() or not runs.is_dir():raise ValueError('Unsafe run inventory')\n        ids=sorted((d.name for d in runs.iterdir() if SR_RUN.fullmatch(d.name) and d.is_dir() and not d.is_symlink()),reverse=True)\n        keys=('run_id','version','mode','status','started_utc','updated_utc','last_packet_utc','reference_sha256','capture_sha256','script_sha256','capture_seconds','elapsed_seconds','scored_blocks','strong_windows','possible_windows','candidate_audio_files','candidate_audio_missing_windows','audit_files','audit_audio_missing','sample_discontinuities','invalid_sample_timestamps','clock_discontinuities','max_callback_clock_delta_seconds','max_processing_seconds','disk_free_bytes','utc_day_audio_bytes','audio_budget_bytes','minimum_free_bytes')\n        worker_keys=('run_id','model_sha256','mode','state','scored_blocks','submitted_blocks','dropped_blocks','errors','v05_only_strong_windows','v04_only_strong_windows','both_strong_windows','shadow_audio_saved','shadow_audio_missing','shadow_audio_bytes','last_scored_utc','max_processing_seconds','suppression','identity_validated')\n        rows=[];errors=[]\n        for run in ids[offset:offset+limit]:\n            try:\n                r=sr_json(runs,run+'/report.json')\n                if r.get('run_id')!=run:raise ValueError('Run mismatch')\n                row=v2_report_fields(r,keys)\n                try:\n                    w=sr_json(runs,run+'/v05-shadow-status.json');sr_pair(r,w,run);row['v05_shadow']=v2_report_fields(w,worker_keys)\n                except FileNotFoundError:pass\n                except (OSError,ValueError,KeyError,TypeError) as e:row['shadow_error']=type(e).__name__\n                rows.append(row)\n            except (OSError,ValueError,KeyError,TypeError) as e:errors.append({'run_id':run,'error':type(e).__name__})\n        return {'state':'available' if not errors else 'partial','total':len(ids),'offset':offset,'next_offset':offset+limit if offset+limit<len(ids) else None,'runs':rows,'errors':errors,'note':'Historical self-reported capture counters; no individual blind predictions.'}\n    except (OSError,ValueError,KeyError,TypeError) as e:return {'state':'unavailable','error_type':type(e).__name__,'runs':[]}\n\ndef v2_reviewed_audio(id, sha256, offset=0, size=24576):\n    import base64,io,wave\n    if not isinstance(id,str) or not isinstance(sha256,str) or not re.fullmatch('[0-9a-f]{64}',sha256) or type(offset) is not int or offset<0 or type(size) is not int or not 1<=size<=24576:raise ValueError('Invalid reviewed audio request')\n    d=json.loads(sr_read(Path.home()/'BarkMonitor','target-dog-validation-v1.json',32*1024**2))\n    if d.get('schema')!=1 or not isinstance(d.get('reviews'),dict):raise ValueError('Invalid review store')\n    key=id+'|'+sha256\n    r=v2_review_row(key,d['reviews'].get(key))\n    if r['source']=='original':raise ValueError('Use existing original recording audio tool')\n    # Only existing human-reviewed, hash-identified BarkPrint recordings. No\n    # arbitrary pathname, unreviewed audit, or detector-prediction readout.\n    raw=sr_read(Path.home()/'BarkPrint-Live'/'runs',id,64*1024**2)\n    if hashlib.sha256(raw).hexdigest()!=sha256:raise ValueError('Original audio SHA256 mismatch')\n    with wave.open(io.BytesIO(raw),'rb') as w:\n        if (w.getnchannels(),w.getsampwidth(),w.getframerate(),w.getcomptype())!=(1,2,48000,'NONE') or abs(w.getnframes()/48000-(r['end']-r['start']))>.02:raise ValueError('Invalid PCM coverage')\n    if offset>len(raw):raise ValueError('Offset beyond audio')\n    chunk=raw[offset:offset+size]\n    return {'id':id,'sha256':sha256,'total_bytes':len(raw),'offset':offset,'next_offset':offset+len(chunk) if offset+len(chunk)<len(raw) else None,'chunk_sha256':hashlib.sha256(chunk).hexdigest(),'encoding':'base64','data':base64.b64encode(chunk).decode('ascii'),'audio_unchanged':True}\n\ndef v2_development():\n    # No arbitrary file paths, no manifest row-level training examples or blind scores.\n    root=Path.home()/'BarkPrint-Development'\n    out={'adapter':'rc17-v2','models':[],'evaluation':None,'job':None,'standalone_preflight':None,'errors':[]}\n    try:\n        if root.is_symlink() or not root.is_dir():return dict(out,state='not_initialized')\n        names=sorted((p.name for p in root.iterdir() if V_READBACK_MODEL_RE.fullmatch(p.name) or V_READBACK_EVAL_RE.fullmatch(p.name)),reverse=True)\n        for name in names:\n            if V_READBACK_MODEL_RE.fullmatch(name) and len(out['models'])<30:\n                try:\n                    r=json.loads(sr_read(root,name+'/report.json',2*1024**2))\n                    if not isinstance(r,dict) or r.get('version')!='0.5-dev1' or r.get('mode')!='offline_development_only':raise ValueError('Unexpected model report')\n                    m=v2_report_fields(r,('review_total','verified_clips','marked_target_events','selected_windows','training_groups','other_dog_discrimination_available','exploratory_day_holdout','model_created','model_sha256','review_snapshot_sha256'))\n                    m.update(id=name,verified=False,production_ready=False)\n                    if m.get('model_created') is True:\n                        m['verified']=hashlib.sha256(sr_read(root,name+'/prototype.npz',32*1024**2)).hexdigest()==m.get('model_sha256')\n                    out['models'].append(m)\n                except (OSError,ValueError,KeyError,TypeError) as e:out['errors'].append({'component':'model','id':name,'error':type(e).__name__})\n            elif V_READBACK_EVAL_RE.fullmatch(name) and out['evaluation'] is None:\n                try:\n                    r=sr_json(root,name+'/report.json')\n                    if r.get('mode')!='frozen_post_training_replay':raise ValueError('Unexpected evaluation report')\n                    out['evaluation']=v2_report_fields(r,('mode','candidate','model_sha256','reference_sha256','training_manifest_sha256','review_snapshot_sha256','cutoff_utc','counts','reviewed_snapshot_total','selected_clips','evaluated_clips','complete_for_selection','selection_policy','excluded','failed_clips','inventory_errors','production_ready','limitations'))\n                    out['evaluation']['report_id']=name\n                except (OSError,ValueError,KeyError,TypeError) as e:out['errors'].append({'component':'evaluation','id':name,'error':type(e).__name__})\n        try:\n            out['job']=v2_report_fields(sr_json(root,'browser-training.json'),('state','operation','started','finished','message','sha256'))\n        except FileNotFoundError:pass\n        except (OSError,ValueError,KeyError,TypeError) as e:out['errors'].append({'component':'job','error':type(e).__name__})\n        try:\n            out['standalone_preflight']=v2_report_fields(sr_json(root,'standalone-v05-preflight.json'),('state','source_sha256','model_sha256','tests','checks','started','finished','note'))\n        except FileNotFoundError:pass\n        except (OSError,ValueError,KeyError,TypeError) as e:out['errors'].append({'component':'standalone_preflight','error':type(e).__name__})\n    except (OSError,ValueError,TypeError) as e:out['errors'].append({'component':'inventory','error':type(e).__name__})\n    out['errors']=out['errors'][:25];out['state']='available' if not out['errors'] else 'partial'\n    return out\n\n\n_previous_training = TOOLS['get_training_progress'][2]\ndef _training_with_target_validation():\n    r = _previous_training()\n    r['target_dog_validation'] = target_validation()\n    r['barkprint_development'] = v2_development()\n    r['barkprint_capture_history'] = v2_run_inventory(limit=10)\n    return r\nTOOLS['get_training_progress'] = (TOOLS['get_training_progress'][0], EMPTY, _training_with_target_validation)\nTOOLS['list_target_dog_reviews'] = ('Read saved human target-dog classifications; no audio or writes.', {'type':'object','properties':{'offset':{'type':'integer','minimum':0},'limit':{'type':'integer','minimum':1,'maximum':50}},'additionalProperties':False}, target_validation)\nTOOLS['list_barkprint_runs'] = ('Read paginated BarkPrint capture-run aggregate reports, without blind predictions.', {'type':'object','properties':{'offset':{'type':'integer','minimum':0},'limit':{'type':'integer','minimum':1,'maximum':50}},'additionalProperties':False}, v2_run_inventory)\nTOOLS['get_barkprint_reviewed_audio'] = ('Read a bounded checksummed original WAV byte range for an already human-reviewed BarkPrint recording, no writes.', {'type':'object','properties':{'id':{'type':'string'},'sha256':{'type':'string'},'offset':{'type':'integer','minimum':0},'size':{'type':'integer','minimum':1,'maximum':24576}},'required':['id','sha256'],'additionalProperties':False}, v2_reviewed_audio)\n# END target-dog readback v2"
STANDALONE_V05_CODE = '#!/usr/bin/env python3\n"""BarkPrint v0.5 offline standalone preparation. No device opening or service activation.\nOffline engine only; unverified clips are separate from baseline evidence. No live activation\nwithout a separately approved, verified local LaunchAgent transaction.\n"""\nimport argparse, datetime as dt, hashlib, importlib.util, io, json, math, os\nfrom pathlib import Path\nimport queue, re, shutil, sys, tempfile, threading, time, zipfile\n\nBASE_SHA = \'610ee37caf53e665f7b2b10300b3fbc24a712c65535e40badc8eb8c38c4fc0bb\'\nMODEL_ID = \'0.5-dev1-20261216T222710Z\'\nMODEL_SHA = \'d90fb80faa02dd2321e9ca8d844de4d159679bcc23cda8094608b09abf4391b8\'\nREF_SHA = \'a5e4c29be35beee08247ec051439f18cb03f9c0330a5f9a0d1fa893cd4c1dfdc\'\nSR = 48000\nBLOCK = 2 * SR\nWINDOW = SR // 2\nHOP = SR // 4\nMARGIN = .15\nMAX_LOG = 32 * 1024**2\nMIN_FREE = 20 * 1024**3\nRUN_RE = re.compile(r\'\\d{8}T\\d{6}Z-[0-9a-f]{8}\\Z\')\n\ndef digest(b): return hashlib.sha256(b).hexdigest()\ndef utc(t=None): return dt.datetime.fromtimestamp(time.time() if t is None else t, dt.timezone.utc).isoformat()\n\ndef read_safe(path, limit):\n    path = Path(path)\n    if any(p.is_symlink() for p in (path, path.parent)) or not path.is_file():\n        raise ValueError(\'Missing or unsafe file: \' + path.name)\n    with path.open(\'rb\') as f: data = f.read(limit+1)\n    if len(data)>limit: raise ValueError(\'File exceeds size limit\')\n    return data\n\ndef atomic(path, data):\n    fd, tmp = tempfile.mkstemp(prefix=\'.shadow-\', dir=path.parent)\n    try:\n        with os.fdopen(fd, \'w\') as f:\n            json.dump(data, f, allow_nan=False); f.flush(); os.fsync(f.fileno())\n        os.replace(tmp, path)\n    finally:\n        if os.path.exists(tmp): os.unlink(tmp)\n\ndef load_model(home, expected=MODEL_SHA):\n    import numpy as np\n    p = home/\'BarkPrint-Development\'/MODEL_ID\n    raw = read_safe(p/\'prototype.npz\', 32*1024**2)\n    if digest(raw)!=expected: raise ValueError(\'Frozen model checksum mismatch\')\n    # Limit expanded arrays before NumPy reads them. Do not allow pickle.\n    with zipfile.ZipFile(io.BytesIO(raw)) as z:\n        if len(z.infolist())>1000 or sum(i.file_size for i in z.infolist())>64*1024**2:\n            raise ValueError(\'Model archive exceeds bounds\')\n    with np.load(io.BytesIO(raw), allow_pickle=False) as z:\n        mu, sd = z[\'mu\'], z[\'sd\']\n        if mu.shape!=(64,) or sd.shape!=(64,) or not np.isfinite(mu).all() or not np.isfinite(sd).all() or np.any(sd<=0):\n            raise ValueError(\'Invalid normalization\')\n        banks={k:[] for k in (\'T\',\'N\',\'O\')}\n        for k in z.files:\n            if k in (\'mu\',\'sd\'): continue\n            if not re.fullmatch(r\'[TNO]_\\d+\', k): raise ValueError(\'Unknown model member\')\n            a=z[k]\n            if a.ndim!=2 or a.shape[1]!=64 or not 1<=len(a)<=96 or not np.isfinite(a).all(): raise ValueError(\'Invalid reference group\')\n            banks[k[0]].append(a)\n        if min(len(banks[\'T\']),len(banks[\'N\']))<3 or 0<len(banks[\'O\'])<3: raise ValueError(\'Insufficient reference groups\')\n        return mu,sd,{k:v for k,v in banks.items() if v}\n\ndef predict(raw, extract, model):\n    """Same <=2s preceding context, 0.5s window and 0.25s hop as frozen trainer."""\n    import numpy as np\n    from scipy import signal\n    from scipy.spatial.distance import cdist\n    if len(raw)!=2*BLOCK: raise ValueError(\'Expected four seconds of continuous PCM\')\n    f, _, t = extract(signal.resample_poly(raw.astype(np.float32)/32768,1,3))\n    take=(t+.5>2+1e-7)&(t+.5<=4+1e-7)\n    f,t=f[take],t[take]\n    if not len(f): return []\n    mu,sd,banks=model; x=np.clip((f-mu)/sd,-8,8); distances={}\n    for k, groups in banks.items():\n        v=np.stack([cdist(x,a).min(axis=1) for a in groups],axis=1)\n        distances[k]=np.partition(v,2,axis=1)[:,:3].mean(axis=1)\n    n=distances[\'N\']; bark=np.minimum(distances[\'T\'],distances[\'O\']) if \'O\' in distances else distances[\'T\']\n    margin=(n-bark)/(n+bark+1e-9)\n    return [(int(round(float(a)*SR)),float(v)) for a,v in zip(t,margin)]\n\n"""Stage 2: exclusive, bounded, original-PCM clips for v0.5-only strong windows."""\nimport datetime as dt\nimport hashlib\nimport io\nimport math\nimport os\nfrom pathlib import Path\nimport re\nimport shutil\nimport stat\nimport tempfile\nimport wave\n\nSA_RATE = 48000\nSA_FRAMES = 4*SA_RATE\nSA_BUDGET = 1024**3\nSA_RESERVE = 20*1024**3\nSA_RUN = re.compile(r\'\\d{8}T\\d{6}Z-[0-9a-f]{8}\\Z\')\nSA_NAME = re.compile(r\'shadow-\\d+-\\d+\\.wav\\Z\')\n\n\ndef sa_dir(parent, name):\n    try:os.mkdir(name,mode=0o700,dir_fd=parent)\n    except FileExistsError:pass\n    return os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)\n\n\ndef sa_usage(runs,day):\n    # Use current UTC write day, not potentially discontinuous sample clock.\n    used=0\n    for r in runs.iterdir():\n        if not SA_RUN.fullmatch(r.name):continue\n        if r.is_symlink():raise ValueError(\'Symlink run\')\n        d=r/\'shadow-audio\'/day\n        if (r/\'shadow-audio\').is_symlink() or d.is_symlink():raise ValueError(\'Symlink shadow audio directory\')\n        if not d.exists():continue\n        for p in d.iterdir():\n            # Interrupted temporary writes count toward the budget too.\n            s=p.lstat()\n            if not stat.S_ISREG(s.st_mode):raise ValueError(\'Unsafe shadow audio entry\')\n            used+=s.st_size\n    return used\n\n\nclass ShadowAudio:\n    def __init__(self,run,budget=SA_BUDGET,reserve=SA_RESERVE,free=None,clock=None):\n        self.run=Path(run);self.budget=budget;self.reserve=reserve;self.free=free or (lambda:shutil.disk_usage(self.run).free);self.clock=clock or (lambda:dt.datetime.now(dt.timezone.utc));self.day=None;self.used=0\n        self.saved=0;self.missing=0;self.bytes=0\n    def save(self,pcm,segment,end,anchor):\n        """Called only on the existing bounded shadow worker, never on capture thread."""\n        try:\n            if not SA_RUN.fullmatch(self.run.name) or self.run.parent.name!=\'runs\' or self.run.is_symlink() or self.run.parent.is_symlink():raise ValueError(\'Unsafe run path\')\n            if type(segment) is not int or segment<0 or type(end) is not int or end<SA_FRAMES or end%96000 or not math.isfinite(anchor) or len(pcm)!=2*SA_FRAMES:raise ValueError(\'Invalid PCM coverage\')\n            t=self.clock()\n            if t.tzinfo is None:raise ValueError(\'UTC clock required\')\n            day=t.astimezone(dt.timezone.utc).date().isoformat()\n            if day!=self.day:\n                self.used=sa_usage(self.run.parent,day);self.day=day\n            buf=io.BytesIO()\n            with wave.open(buf,\'wb\') as w:\n                w.setnchannels(1);w.setsampwidth(2);w.setframerate(SA_RATE);w.writeframes(pcm)\n            data=buf.getvalue()\n            if self.used+len(data)>self.budget:raise ValueError(\'shadow_audio_daily_budget\')\n            if self.free()-len(data)<self.reserve:raise ValueError(\'shadow_audio_free_space_reserve\')\n            filename=f\'shadow-{segment}-{end}.wav\'\n            root=os.open(self.run,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)\n            try:\n                ad=sa_dir(root,\'shadow-audio\')\n                try:\n                    dd=sa_dir(ad,day)\n                    try:\n                        # Exclusive create: no existing evidence can be overwritten.\n                        fd=os.open(filename,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=dd)\n                        self.used+=len(data) # conservative reservation even on partial write\n                        with os.fdopen(fd,\'wb\') as f:f.write(data);f.flush();os.fsync(f.fileno())\n                        # A link is emitted only after the complete file is durable.\n                        os.fsync(dd)\n                    finally:os.close(dd)\n                finally:os.close(ad)\n            finally:os.close(root)\n            self.saved+=1;self.bytes+=len(data)\n            return {\'path\':f\'shadow-audio/{day}/{filename}\',\'sha256\':hashlib.sha256(data).hexdigest(),\'start\':anchor+(end-SA_FRAMES)/SA_RATE,\'end\':anchor+end/SA_RATE,\'bytes\':len(data),\'frames\':SA_FRAMES}\n        except (OSError,ValueError,TypeError,OverflowError) as exc:\n            self.missing+=1\n            return {\'error\':str(exc)[:200]}\n\n\n\nimport numpy as np\nfrom scipy import signal\nRATE=16000\nFEATURE_WINDOW=.5\nFEATURE_HOP=.25\nDIM=64\ndef extract(x, min_start=0):\n    # Preserve original spectral features; append noise-relative and harmonic features.\n    if len(x)<RATE*FEATURE_WINDOW: return np.empty((0,DIM)),np.empty(0),np.empty(0)\n    sos=signal.butter(4,[180,5000],btype=\'bandpass\',fs=RATE,output=\'sos\')\n    y=signal.sosfilt(sos,x).astype(np.float32)\n    f,t,z=signal.stft(y,fs=RATE,nperseg=512,noverlap=384,boundary=None,padded=False)\n    p=np.abs(z)**2\n    edges=np.geomspace(180,5100,13)\n    bands=np.stack([p[(f>=a)&(f<b)].sum(axis=0) for a,b in zip(edges[:-1],edges[1:])],axis=1)\n    energy=bands.sum(axis=1)\n    shape=np.maximum(10*np.log10(np.maximum(bands,1e-16)/np.maximum(energy[:,None],1e-16)),-65)\n    # Per-clip noise estimate; not suitable as-is for live streaming.\n    noise=np.quantile(p,.2,axis=1)[:,None]\n    clean=np.maximum(p-noise,0)\n    cb=np.stack([clean[(f>=a)&(f<b)].sum(axis=0) for a,b in zip(edges[:-1],edges[1:])],axis=1)\n    rel=np.maximum(10*np.log10(np.maximum(cb,1e-16)/np.maximum(cb.sum(axis=1,keepdims=True),1e-16)),-65)\n    # Autocorrelation peak in a plausible vocal periodicity range, not a dog identity test.\n    ac=np.fft.irfft(clean,n=512,axis=0)\n    ac=ac/np.maximum(ac[0:1],1e-16)\n    lo,hi=18,107\n    peak=np.argmax(ac[lo:hi],axis=0)+lo\n    strength=np.clip(ac[peak,np.arange(len(t))],0,1)\n    pitch=RATE/peak\n    features=[];levels=[];starts=[]\n    for k in range(int(round(min_start*RATE)),len(y)-int(RATE*FEATURE_WINDOW)+1,int(RATE*FEATURE_HOP)):\n        a=k/RATE;b=a+FEATURE_WINDOW\n        i=np.searchsorted(t,a);j=np.searchsorted(t,b)\n        if j-i<10:continue\n        ss=shape[i:j];e=10*np.log10(np.maximum(energy[i:j],1e-16))\n        env=np.array([v.mean() for v in np.array_split(e,4)]);env-=env.mean()\n        h=strength[i:j]; pp=pitch[i:j]; voiced=pp[h>.25]\n        pv=np.log2(voiced) if len(voiced) else np.array([0.])\n        r=rel[i:j]; loud=e>=np.quantile(e,.6)\n        extra=np.r_[r[loud].mean(0), h.mean(),h.std(),np.quantile(h,.8),np.mean(h>.25),pv.mean(),pv.std(),np.ptp(e),np.mean(np.maximum(np.diff(e),0)),np.mean(np.maximum(-np.diff(e),0)),np.mean(e>np.max(e)-6),np.argmax(e)/len(e),np.mean(np.abs(np.diff(e)))]\n        v=np.r_[ss.mean(0),ss.std(0),np.mean(np.abs(np.diff(ss,axis=0)),axis=0),env,extra]\n        features.append(v);levels.append(float(np.quantile(e,.8)));starts.append(a)\n    return np.asarray(features,dtype=np.float32).reshape(-1,DIM),np.asarray(levels),np.asarray(starts)\n\n\n# RC17. Independent v0.5 PCM ingest and scoring core; offline only in this release.\n# No microphone or LaunchAgent operation is implemented in this entry point.\nimport struct\nimport collections\n\nclass PacketDecoder:\n    def __init__(self):self.buf=bytearray()\n    def feed(self,data):\n        if not isinstance(data,(bytes,bytearray)) or len(data)>65536:raise ValueError(\'Invalid packet read\')\n        self.buf.extend(data)\n        out=[]\n        while len(self.buf)>=20:\n            n,pos,receipt=struct.unpack_from(\'<Idd\',self.buf)\n            if not 0<n<=24000 or n%2:raise ValueError(\'Invalid capture packet\')\n            if len(self.buf)<20+n:break\n            packet=np.frombuffer(bytes(self.buf[20:20+n]),dtype=\'<i2\')\n            del self.buf[:20+n];out.append((packet,pos,receipt))\n        if len(self.buf)>24020:raise ValueError(\'Unbounded capture decoder\')\n        return out\n    def finish(self):\n        if self.buf:raise ValueError(\'Incomplete capture packet\')\n\nclass Stream:\n    """Pure single-stream PCM accounting; no v0.4 inference or import."""\n    def __init__(self,submit,audit,audit_every=300*SR):\n        self.submit=submit;self.audit=audit;self.audit_every=audit_every;self.segment=0\n        self.count=collections.Counter();self.count.update(dict(capture_frames=0,discarded_frames=0,warmup_frames=0,sample_discontinuities=0,invalid_sample_timestamps=0,clock_discontinuities=0,scoring_submissions=0,scoring_dropped=0,scoring_errors=0,audit_attempts=0,audit_missing=0,audit_errors=0))\n        self.pending=np.empty(0,dtype=np.int16);self.history=np.empty(0,dtype=np.int16)\n        self.anchor=None;self.expected=None;self.end=0;self.next_audit=audit_every\n    def reset(self):\n        self.count[\'discarded_frames\']+=len(self.pending)\n        self.pending=np.empty(0,dtype=np.int16);self.history=np.empty(0,dtype=np.int16)\n        self.anchor=None;self.expected=None;self.end=0;self.segment+=1;self.next_audit=self.audit_every\n    def accept(self,raw,pos,receipt):\n        if raw.dtype!=np.dtype(\'<i2\') or raw.ndim!=1 or not 0<len(raw)<=12000:raise ValueError(\'Invalid PCM\')\n        if not math.isfinite(pos) or pos<0 or not math.isfinite(receipt):\n            self.count[\'invalid_sample_timestamps\']+=1;self.count[\'discarded_frames\']+=len(raw);self.reset();return\n        if self.expected is not None and abs(pos-self.expected)>1:\n            self.count[\'sample_discontinuities\']+=1;self.reset()\n        if self.anchor is not None and abs(receipt-(self.anchor+(self.end+len(self.pending)+len(raw))/SR))>2:\n            self.count[\'clock_discontinuities\']+=1;self.reset()\n        if self.anchor is None:self.anchor=receipt-len(raw)/SR\n        self.expected=pos+len(raw);self.count[\'capture_frames\']+=len(raw)\n        self.pending=np.concatenate((self.pending,raw))\n        while len(self.pending)>=BLOCK:\n            block=self.pending[:BLOCK];self.pending=self.pending[BLOCK:];self.end+=BLOCK\n            self.history=np.concatenate((self.history,block))[-10*SR:]\n            if self.end<2*BLOCK:self.count[\'warmup_frames\']+=BLOCK\n            else:\n                self.count[\'scoring_submissions\']+=1\n                try:accepted=self.submit(self.history[-2*BLOCK:].copy(),self.segment,self.end,self.anchor)\n                except Exception:self.count[\'scoring_errors\']+=1;accepted=False\n                if not accepted:self.count[\'scoring_dropped\']+=1\n            # Not detector-triggered and never skipped on a dropped scoring queue.\n            if self.end>=self.next_audit:\n                self.count[\'audit_attempts\']+=1\n                try:saved=self.audit(self.history.copy(),self.segment,self.end,self.anchor)\n                except Exception:self.count[\'audit_errors\']+=1;saved=False\n                if not saved:self.count[\'audit_missing\']+=1\n                self.next_audit+=self.audit_every\n\ndef audit_save(base,run,pcm,segment,end,anchor,free=None,budget=10*1024**3,clock=None):\n    """Exclusive original-PCM audit; reserve 20 GiB, shared historical daily audit/candidate budget."""\n    try:\n        if not SA_RUN.fullmatch(run.name) or run.parent!=base/\'runs\' or run.is_symlink() or run.parent.is_symlink():raise ValueError(\'Unsafe audit path\')\n        day=(clock or (lambda:dt.datetime.now(dt.timezone.utc)))().astimezone(dt.timezone.utc).date().isoformat()\n        used=0\n        for r in run.parent.iterdir():\n            if not SA_RUN.fullmatch(r.name):continue\n            if r.is_symlink() or (r/\'audio\').is_symlink() or (r/\'audio\'/day).is_symlink():raise ValueError(\'Unsafe historical audit path\')\n            folder=r/\'audio\'/day\n            if not folder.exists():continue\n            for p in folder.iterdir():\n                st=p.lstat()\n                if not stat.S_ISREG(st.st_mode):raise ValueError(\'Unsafe historical audio\')\n                used+=st.st_size\n        if len(pcm)>10*SR or not len(pcm) or not math.isfinite(anchor):raise ValueError(\'Invalid audit coverage\')\n        data=io.BytesIO()\n        with wave.open(data,\'wb\') as w:\n            w.setnchannels(1);w.setsampwidth(2);w.setframerate(SR);w.writeframes(pcm.astype(\'<i2\',copy=False).tobytes())\n        b=data.getvalue()\n        if used+len(b)>budget:raise ValueError(\'audit_daily_budget\')\n        if (free or (lambda:shutil.disk_usage(base).free))()-len(b)<SA_RESERVE:raise ValueError(\'audit_free_space_reserve\')\n        name=f\'audit-{segment:05d}-{end-len(pcm):016d}.wav\'\n        root=os.open(run,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)\n        try:\n            ad=sa_dir(root,\'audio\')\n            try:\n                dd=sa_dir(ad,day)\n                try:\n                    fd=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=dd)\n                    with os.fdopen(fd,\'wb\') as f:f.write(b);f.flush();os.fsync(f.fileno())\n                    os.fsync(dd)\n                finally:os.close(dd)\n            finally:os.close(ad)\n        finally:os.close(root)\n        return {\'audio\':f\'audio/{day}/{name}\',\'sha256\':digest(b),\'utc_start_approx\':utc(anchor+(end-len(pcm))/SR),\'duration_seconds\':len(pcm)/SR,\'audio_error\':None}\n    except (OSError,ValueError,TypeError,OverflowError) as e:\n        return {\'audio\':None,\'sha256\':None,\'audio_error\':str(e)[:150]}\n\ndef candidate_result(pcm,segment,end,anchor,model,archive,scorer=predict):\n    # Do not label all v0.5 matches as v0.4 disagreements when v0.4 was not run.\n    found=scorer(pcm,extract,model)\n    if len(found)>8 or any(type(i) is not int or not 0<=i<=len(pcm)-WINDOW or not math.isfinite(v) or not -1<=v<=1 for i,v in found) or len({i for i,v in found})!=len(found):raise ValueError(\'Invalid score output\')\n    starts=[(i,v) for i,v in found if v>=MARGIN]\n    row={\'schema\':1,\'mode\':\'v05_independent_unverified\',\'segment\':segment,\'block_end_frame\':end,\'block_end_utc\':utc(anchor+end/SR),\'v05_strong_windows\':len(starts),\'v04_evaluated\':False,\'windows\':[{\'frame\':end-len(pcm)+i,\'epoch_approx\':anchor+(end-len(pcm)+i)/SR,\'duration_seconds\':.5,\'v05_margin\':v} for i,v in starts]}\n    if starts:row[\'audio\']=archive.save(pcm.astype(\'<i2\',copy=False).tobytes(),segment,end,anchor)\n    return row\n\ndef preflight(home):\n    """Hash real approved model / helper; offline simulation, no production writes."""\n    model=load_model(home)\n    helper=home/\'BarkPrint-Live\'/\'capture\'\n    if digest(read_safe(helper,32*1024**2))!=\'fe4394fd4c499716e80ff07743a4cb96a088d22fe869fb4810dd9988e18dc988\':raise ValueError(\'Capture helper fingerprint mismatch\')\n    pcm=np.zeros(4*SR,dtype=np.int16)\n    scores=predict(pcm,extract,model)\n    if not scores or not all(type(a) is int and math.isfinite(v) for a,v in scores):raise ValueError(\'Frozen-model scoring preflight failed\')\n    # Exercise packet framing and independent audit/candidate PCM writers on\n    # disposable synthetic data only. Never write files under a live run.\n    frame=np.arange(12000,dtype=\'<i2\')\n    packet=struct.pack(\'<Idd\',len(frame)*2,0.,1000.25)+frame.tobytes()\n    d=PacketDecoder()\n    if d.feed(packet[:19]) or len(d.feed(packet[19:]))!=1:raise ValueError(\'Packet framing check failed\')\n    d.finish()\n    submits=[];audits=[];stream=Stream(lambda *x:submits.append(x) or False,lambda *x:audits.append(x) or True,audit_every=2*SR)\n    for i in range(16):stream.accept(frame,i*len(frame),1000+(i+1)*.25)\n    if len(submits)!=1 or len(audits)!=2 or stream.count[\'scoring_dropped\']!=1:raise ValueError(\'Independent capture/audit check failed\')\n    with tempfile.TemporaryDirectory(prefix=\'barkprint-rc17-synthetic-\') as tmp:\n        base=Path(tmp);run=base/\'runs\'/\'20261219T120000Z-12345678\';run.mkdir(parents=True)\n        free=lambda: 40*1024**3\n        original=np.tile(frame,16);arc=ShadowAudio(run,free=free)\n        row=candidate_result(original,0,4*SR,1000.,model,arc,scorer=lambda *a:[(3*SR,.5)])\n        audit=audit_save(base,run,original,0,4*SR,1000.,free=free)\n        for rel,h in ((row[\'audio\'][\'path\'],row[\'audio\'][\'sha256\']),(audit[\'audio\'],audit[\'sha256\'])):\n            raw=(run/rel).read_bytes()\n            if digest(raw)!=h:raise ValueError(\'Synthetic audio fingerprint failed\')\n            with wave.open(io.BytesIO(raw),\'rb\') as f:\n                if f.readframes(f.getnframes())!=original.tobytes():raise ValueError(\'Synthetic original PCM changed\')\n        if \'error\' not in ShadowAudio(run,budget=1,free=free).save(original.tobytes(),1,4*SR,1000.):raise ValueError(\'Storage budget check failed\')\n    return {\'state\':\'passed\',\'model_sha256\':MODEL_SHA,\'checks\':{\'capture_helper_sha256_verified\':True,\'model_sha256_verified\':True,\'synthetic_scoring_windows\':len(scores),\'packet_framing\':True,\'audit_independent_of_scoring\':True,\'original_pcm_sha256_verified\':True,\'storage_budget_guard\':True,\'no_v04_inference\':True,\'no_live_capture\':True},\'note\':\'Offline only. Actual microphone/LaunchAgent transition and continuity tests remain pending.\'}\n\nif __name__==\'__main__\':\n    p=argparse.ArgumentParser();p.add_argument(\'--preflight\',action=\'store_true\');args=p.parse_args()\n    if not args.preflight:raise SystemExit(\'Offline preflight only; no live activation in RC17\')\n    print(json.dumps(preflight(Path.home()),allow_nan=False))\n'
STANDALONE_V05_SHA = '345ad23ce55618b8f049e3a03f07463eab3789efae05c697a177817b3d565d56'

RC18_LIVE_CODE = '#!/usr/bin/env python3\n"""BarkPrint v0.5 offline standalone preparation. No device opening or service activation.\nOffline engine only; unverified clips are separate from baseline evidence. No live activation\nwithout a separately approved, verified local LaunchAgent transaction.\n"""\nimport argparse, datetime as dt, hashlib, importlib.util, io, json, math, os\nfrom pathlib import Path\nimport queue, re, shutil, sys, tempfile, threading, time, zipfile\n\nBASE_SHA = \'610ee37caf53e665f7b2b10300b3fbc24a712c65535e40badc8eb8c38c4fc0bb\'\nMODEL_ID = \'0.5-dev1-20261216T222710Z\'\nMODEL_SHA = \'d90fb80faa02dd2321e9ca8d844de4d159679bcc23cda8094608b09abf4391b8\'\nREF_SHA = \'a5e4c29be35beee08247ec051439f18cb03f9c0330a5f9a0d1fa893cd4c1dfdc\'\nSR = 48000\nBLOCK = 2 * SR\nWINDOW = SR // 2\nHOP = SR // 4\nMARGIN = .15\nMAX_LOG = 32 * 1024**2\nMIN_FREE = 20 * 1024**3\nRUN_RE = re.compile(r\'\\d{8}T\\d{6}Z-[0-9a-f]{8}\\Z\')\n\ndef digest(b): return hashlib.sha256(b).hexdigest()\ndef utc(t=None): return dt.datetime.fromtimestamp(time.time() if t is None else t, dt.timezone.utc).isoformat()\n\ndef read_safe(path, limit):\n    path = Path(path)\n    if any(p.is_symlink() for p in (path, path.parent)) or not path.is_file():\n        raise ValueError(\'Missing or unsafe file: \' + path.name)\n    with path.open(\'rb\') as f: data = f.read(limit+1)\n    if len(data)>limit: raise ValueError(\'File exceeds size limit\')\n    return data\n\ndef atomic(path, data):\n    fd, tmp = tempfile.mkstemp(prefix=\'.shadow-\', dir=path.parent)\n    try:\n        with os.fdopen(fd, \'w\') as f:\n            json.dump(data, f, allow_nan=False); f.flush(); os.fsync(f.fileno())\n        os.replace(tmp, path)\n    finally:\n        if os.path.exists(tmp): os.unlink(tmp)\n\ndef load_model(home, expected=MODEL_SHA):\n    import numpy as np\n    p = home/\'BarkPrint-Development\'/MODEL_ID\n    raw = read_safe(p/\'prototype.npz\', 32*1024**2)\n    if digest(raw)!=expected: raise ValueError(\'Frozen model checksum mismatch\')\n    # Limit expanded arrays before NumPy reads them. Do not allow pickle.\n    with zipfile.ZipFile(io.BytesIO(raw)) as z:\n        if len(z.infolist())>1000 or sum(i.file_size for i in z.infolist())>64*1024**2:\n            raise ValueError(\'Model archive exceeds bounds\')\n    with np.load(io.BytesIO(raw), allow_pickle=False) as z:\n        mu, sd = z[\'mu\'], z[\'sd\']\n        if mu.shape!=(64,) or sd.shape!=(64,) or not np.isfinite(mu).all() or not np.isfinite(sd).all() or np.any(sd<=0):\n            raise ValueError(\'Invalid normalization\')\n        banks={k:[] for k in (\'T\',\'N\',\'O\')}\n        for k in z.files:\n            if k in (\'mu\',\'sd\'): continue\n            if not re.fullmatch(r\'[TNO]_\\d+\', k): raise ValueError(\'Unknown model member\')\n            a=z[k]\n            if a.ndim!=2 or a.shape[1]!=64 or not 1<=len(a)<=96 or not np.isfinite(a).all(): raise ValueError(\'Invalid reference group\')\n            banks[k[0]].append(a)\n        if min(len(banks[\'T\']),len(banks[\'N\']))<3 or 0<len(banks[\'O\'])<3: raise ValueError(\'Insufficient reference groups\')\n        return mu,sd,{k:v for k,v in banks.items() if v}\n\ndef predict(raw, extract, model):\n    """Same <=2s preceding context, 0.5s window and 0.25s hop as frozen trainer."""\n    import numpy as np\n    from scipy import signal\n    from scipy.spatial.distance import cdist\n    if len(raw)!=2*BLOCK: raise ValueError(\'Expected four seconds of continuous PCM\')\n    f, _, t = extract(signal.resample_poly(raw.astype(np.float32)/32768,1,3))\n    take=(t+.5>2+1e-7)&(t+.5<=4+1e-7)\n    f,t=f[take],t[take]\n    if not len(f): return []\n    mu,sd,banks=model; x=np.clip((f-mu)/sd,-8,8); distances={}\n    for k, groups in banks.items():\n        v=np.stack([cdist(x,a).min(axis=1) for a in groups],axis=1)\n        distances[k]=np.partition(v,2,axis=1)[:,:3].mean(axis=1)\n    n=distances[\'N\']; bark=np.minimum(distances[\'T\'],distances[\'O\']) if \'O\' in distances else distances[\'T\']\n    margin=(n-bark)/(n+bark+1e-9)\n    return [(int(round(float(a)*SR)),float(v)) for a,v in zip(t,margin)]\n\n"""Stage 2: exclusive, bounded, original-PCM clips for v0.5-only strong windows."""\nimport datetime as dt\nimport hashlib\nimport io\nimport math\nimport os\nfrom pathlib import Path\nimport re\nimport shutil\nimport stat\nimport tempfile\nimport wave\n\nSA_RATE = 48000\nSA_FRAMES = 4*SA_RATE\nSA_BUDGET = 1024**3\nSA_RESERVE = 20*1024**3\nSA_RUN = re.compile(r\'\\d{8}T\\d{6}Z-[0-9a-f]{8}\\Z\')\nSA_NAME = re.compile(r\'shadow-\\d+-\\d+\\.wav\\Z\')\n\n\ndef sa_dir(parent, name):\n    try:os.mkdir(name,mode=0o700,dir_fd=parent)\n    except FileExistsError:pass\n    return os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)\n\n\ndef sa_usage(runs,day):\n    # Use current UTC write day, not potentially discontinuous sample clock.\n    used=0\n    for r in runs.iterdir():\n        if not SA_RUN.fullmatch(r.name):continue\n        if r.is_symlink():raise ValueError(\'Symlink run\')\n        d=r/\'shadow-audio\'/day\n        if (r/\'shadow-audio\').is_symlink() or d.is_symlink():raise ValueError(\'Symlink shadow audio directory\')\n        if not d.exists():continue\n        for p in d.iterdir():\n            # Interrupted temporary writes count toward the budget too.\n            s=p.lstat()\n            if not stat.S_ISREG(s.st_mode):raise ValueError(\'Unsafe shadow audio entry\')\n            used+=s.st_size\n    return used\n\n\nclass ShadowAudio:\n    def __init__(self,run,budget=SA_BUDGET,reserve=SA_RESERVE,free=None,clock=None):\n        self.run=Path(run);self.budget=budget;self.reserve=reserve;self.free=free or (lambda:shutil.disk_usage(self.run).free);self.clock=clock or (lambda:dt.datetime.now(dt.timezone.utc));self.day=None;self.used=0\n        self.saved=0;self.missing=0;self.bytes=0\n    def save(self,pcm,segment,end,anchor):\n        """Called only on the existing bounded shadow worker, never on capture thread."""\n        try:\n            if not SA_RUN.fullmatch(self.run.name) or self.run.parent.name!=\'runs\' or self.run.is_symlink() or self.run.parent.is_symlink():raise ValueError(\'Unsafe run path\')\n            if type(segment) is not int or segment<0 or type(end) is not int or end<SA_FRAMES or end%96000 or not math.isfinite(anchor) or len(pcm)!=2*SA_FRAMES:raise ValueError(\'Invalid PCM coverage\')\n            t=self.clock()\n            if t.tzinfo is None:raise ValueError(\'UTC clock required\')\n            day=t.astimezone(dt.timezone.utc).date().isoformat()\n            if day!=self.day:\n                self.used=sa_usage(self.run.parent,day);self.day=day\n            buf=io.BytesIO()\n            with wave.open(buf,\'wb\') as w:\n                w.setnchannels(1);w.setsampwidth(2);w.setframerate(SA_RATE);w.writeframes(pcm)\n            data=buf.getvalue()\n            if self.used+len(data)>self.budget:raise ValueError(\'shadow_audio_daily_budget\')\n            if self.free()-len(data)<self.reserve:raise ValueError(\'shadow_audio_free_space_reserve\')\n            filename=f\'shadow-{segment}-{end}.wav\'\n            root=os.open(self.run,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)\n            try:\n                ad=sa_dir(root,\'shadow-audio\')\n                try:\n                    dd=sa_dir(ad,day)\n                    try:\n                        # Exclusive create: no existing evidence can be overwritten.\n                        fd=os.open(filename,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=dd)\n                        self.used+=len(data) # conservative reservation even on partial write\n                        with os.fdopen(fd,\'wb\') as f:f.write(data);f.flush();os.fsync(f.fileno())\n                        # A link is emitted only after the complete file is durable.\n                        os.fsync(dd)\n                    finally:os.close(dd)\n                finally:os.close(ad)\n            finally:os.close(root)\n            self.saved+=1;self.bytes+=len(data)\n            return {\'path\':f\'shadow-audio/{day}/{filename}\',\'sha256\':hashlib.sha256(data).hexdigest(),\'start\':anchor+(end-SA_FRAMES)/SA_RATE,\'end\':anchor+end/SA_RATE,\'bytes\':len(data),\'frames\':SA_FRAMES}\n        except (OSError,ValueError,TypeError,OverflowError) as exc:\n            self.missing+=1\n            return {\'error\':str(exc)[:200]}\n\n\n\nimport numpy as np\nfrom scipy import signal\nRATE=16000\nFEATURE_WINDOW=.5\nFEATURE_HOP=.25\nDIM=64\ndef extract(x, min_start=0):\n    # Preserve original spectral features; append noise-relative and harmonic features.\n    if len(x)<RATE*FEATURE_WINDOW: return np.empty((0,DIM)),np.empty(0),np.empty(0)\n    sos=signal.butter(4,[180,5000],btype=\'bandpass\',fs=RATE,output=\'sos\')\n    y=signal.sosfilt(sos,x).astype(np.float32)\n    f,t,z=signal.stft(y,fs=RATE,nperseg=512,noverlap=384,boundary=None,padded=False)\n    p=np.abs(z)**2\n    edges=np.geomspace(180,5100,13)\n    bands=np.stack([p[(f>=a)&(f<b)].sum(axis=0) for a,b in zip(edges[:-1],edges[1:])],axis=1)\n    energy=bands.sum(axis=1)\n    shape=np.maximum(10*np.log10(np.maximum(bands,1e-16)/np.maximum(energy[:,None],1e-16)),-65)\n    # Per-clip noise estimate; not suitable as-is for live streaming.\n    noise=np.quantile(p,.2,axis=1)[:,None]\n    clean=np.maximum(p-noise,0)\n    cb=np.stack([clean[(f>=a)&(f<b)].sum(axis=0) for a,b in zip(edges[:-1],edges[1:])],axis=1)\n    rel=np.maximum(10*np.log10(np.maximum(cb,1e-16)/np.maximum(cb.sum(axis=1,keepdims=True),1e-16)),-65)\n    # Autocorrelation peak in a plausible vocal periodicity range, not a dog identity test.\n    ac=np.fft.irfft(clean,n=512,axis=0)\n    ac=ac/np.maximum(ac[0:1],1e-16)\n    lo,hi=18,107\n    peak=np.argmax(ac[lo:hi],axis=0)+lo\n    strength=np.clip(ac[peak,np.arange(len(t))],0,1)\n    pitch=RATE/peak\n    features=[];levels=[];starts=[]\n    for k in range(int(round(min_start*RATE)),len(y)-int(RATE*FEATURE_WINDOW)+1,int(RATE*FEATURE_HOP)):\n        a=k/RATE;b=a+FEATURE_WINDOW\n        i=np.searchsorted(t,a);j=np.searchsorted(t,b)\n        if j-i<10:continue\n        ss=shape[i:j];e=10*np.log10(np.maximum(energy[i:j],1e-16))\n        env=np.array([v.mean() for v in np.array_split(e,4)]);env-=env.mean()\n        h=strength[i:j]; pp=pitch[i:j]; voiced=pp[h>.25]\n        pv=np.log2(voiced) if len(voiced) else np.array([0.])\n        r=rel[i:j]; loud=e>=np.quantile(e,.6)\n        extra=np.r_[r[loud].mean(0), h.mean(),h.std(),np.quantile(h,.8),np.mean(h>.25),pv.mean(),pv.std(),np.ptp(e),np.mean(np.maximum(np.diff(e),0)),np.mean(np.maximum(-np.diff(e),0)),np.mean(e>np.max(e)-6),np.argmax(e)/len(e),np.mean(np.abs(np.diff(e)))]\n        v=np.r_[ss.mean(0),ss.std(0),np.mean(np.abs(np.diff(ss,axis=0)),axis=0),env,extra]\n        features.append(v);levels.append(float(np.quantile(e,.8)));starts.append(a)\n    return np.asarray(features,dtype=np.float32).reshape(-1,DIM),np.asarray(levels),np.asarray(starts)\n\n\n# RC17. Independent v0.5 PCM ingest and scoring core; offline only in this release.\n# No microphone or LaunchAgent operation is implemented in this entry point.\nimport struct\nimport collections\n\nclass PacketDecoder:\n    def __init__(self):self.buf=bytearray()\n    def feed(self,data):\n        if not isinstance(data,(bytes,bytearray)) or len(data)>65536:raise ValueError(\'Invalid packet read\')\n        self.buf.extend(data)\n        out=[]\n        while len(self.buf)>=20:\n            n,pos,receipt=struct.unpack_from(\'<Idd\',self.buf)\n            if not 0<n<=24000 or n%2:raise ValueError(\'Invalid capture packet\')\n            if len(self.buf)<20+n:break\n            packet=np.frombuffer(bytes(self.buf[20:20+n]),dtype=\'<i2\')\n            del self.buf[:20+n];out.append((packet,pos,receipt))\n        if len(self.buf)>24020:raise ValueError(\'Unbounded capture decoder\')\n        return out\n    def finish(self):\n        if self.buf:raise ValueError(\'Incomplete capture packet\')\n\nclass Stream:\n    """Pure single-stream PCM accounting; no v0.4 inference or import."""\n    def __init__(self,submit,audit,audit_every=300*SR):\n        self.submit=submit;self.audit=audit;self.audit_every=audit_every;self.segment=0\n        self.count=collections.Counter();self.count.update(dict(capture_frames=0,discarded_frames=0,warmup_frames=0,sample_discontinuities=0,invalid_sample_timestamps=0,clock_discontinuities=0,scoring_submissions=0,scoring_dropped=0,scoring_errors=0,audit_attempts=0,audit_missing=0,audit_errors=0))\n        self.pending=np.empty(0,dtype=np.int16);self.history=np.empty(0,dtype=np.int16)\n        self.anchor=None;self.expected=None;self.end=0;self.next_audit=audit_every\n    def reset(self):\n        self.count[\'discarded_frames\']+=len(self.pending)\n        self.pending=np.empty(0,dtype=np.int16);self.history=np.empty(0,dtype=np.int16)\n        self.anchor=None;self.expected=None;self.end=0;self.segment+=1;self.next_audit=self.audit_every\n    def accept(self,raw,pos,receipt):\n        if raw.dtype!=np.dtype(\'<i2\') or raw.ndim!=1 or not 0<len(raw)<=12000:raise ValueError(\'Invalid PCM\')\n        if not math.isfinite(pos) or pos<0 or not math.isfinite(receipt):\n            self.count[\'invalid_sample_timestamps\']+=1;self.count[\'discarded_frames\']+=len(raw);self.reset();return\n        if self.expected is not None and abs(pos-self.expected)>1:\n            self.count[\'sample_discontinuities\']+=1;self.reset()\n        if self.anchor is not None and abs(receipt-(self.anchor+(self.end+len(self.pending)+len(raw))/SR))>2:\n            self.count[\'clock_discontinuities\']+=1;self.reset()\n        if self.anchor is None:self.anchor=receipt-len(raw)/SR\n        self.expected=pos+len(raw);self.count[\'capture_frames\']+=len(raw)\n        self.pending=np.concatenate((self.pending,raw))\n        while len(self.pending)>=BLOCK:\n            block=self.pending[:BLOCK];self.pending=self.pending[BLOCK:];self.end+=BLOCK\n            self.history=np.concatenate((self.history,block))[-10*SR:]\n            if self.end<2*BLOCK:self.count[\'warmup_frames\']+=BLOCK\n            else:\n                self.count[\'scoring_submissions\']+=1\n                try:accepted=self.submit(self.history[-2*BLOCK:].copy(),self.segment,self.end,self.anchor)\n                except Exception:self.count[\'scoring_errors\']+=1;accepted=False\n                if not accepted:self.count[\'scoring_dropped\']+=1\n            # Not detector-triggered and never skipped on a dropped scoring queue.\n            if self.end>=self.next_audit:\n                self.count[\'audit_attempts\']+=1\n                try:saved=self.audit(self.history.copy(),self.segment,self.end,self.anchor)\n                except Exception:self.count[\'audit_errors\']+=1;saved=False\n                if not saved:self.count[\'audit_missing\']+=1\n                self.next_audit+=self.audit_every\n\ndef audit_save(base,run,pcm,segment,end,anchor,free=None,budget=10*1024**3,clock=None):\n    """Exclusive original-PCM audit; reserve 20 GiB, shared historical daily audit/candidate budget."""\n    try:\n        if not SA_RUN.fullmatch(run.name) or run.parent!=base/\'runs\' or run.is_symlink() or run.parent.is_symlink():raise ValueError(\'Unsafe audit path\')\n        day=(clock or (lambda:dt.datetime.now(dt.timezone.utc)))().astimezone(dt.timezone.utc).date().isoformat()\n        used=0\n        for r in run.parent.iterdir():\n            if not SA_RUN.fullmatch(r.name):continue\n            if r.is_symlink() or (r/\'audio\').is_symlink() or (r/\'audio\'/day).is_symlink():raise ValueError(\'Unsafe historical audit path\')\n            folder=r/\'audio\'/day\n            if not folder.exists():continue\n            for p in folder.iterdir():\n                st=p.lstat()\n                if not stat.S_ISREG(st.st_mode):raise ValueError(\'Unsafe historical audio\')\n                used+=st.st_size\n        if len(pcm)>10*SR or not len(pcm) or not math.isfinite(anchor):raise ValueError(\'Invalid audit coverage\')\n        data=io.BytesIO()\n        with wave.open(data,\'wb\') as w:\n            w.setnchannels(1);w.setsampwidth(2);w.setframerate(SR);w.writeframes(pcm.astype(\'<i2\',copy=False).tobytes())\n        b=data.getvalue()\n        if used+len(b)>budget:raise ValueError(\'audit_daily_budget\')\n        if (free or (lambda:shutil.disk_usage(base).free))()-len(b)<SA_RESERVE:raise ValueError(\'audit_free_space_reserve\')\n        name=f\'audit-{segment:05d}-{end-len(pcm):016d}.wav\'\n        root=os.open(run,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)\n        try:\n            ad=sa_dir(root,\'audio\')\n            try:\n                dd=sa_dir(ad,day)\n                try:\n                    fd=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=dd)\n                    with os.fdopen(fd,\'wb\') as f:f.write(b);f.flush();os.fsync(f.fileno())\n                    os.fsync(dd)\n                finally:os.close(dd)\n            finally:os.close(ad)\n        finally:os.close(root)\n        return {\'audio\':f\'audio/{day}/{name}\',\'sha256\':digest(b),\'utc_start_approx\':utc(anchor+(end-len(pcm))/SR),\'duration_seconds\':len(pcm)/SR,\'audio_error\':None}\n    except (OSError,ValueError,TypeError,OverflowError) as e:\n        return {\'audio\':None,\'sha256\':None,\'audio_error\':str(e)[:150]}\n\ndef candidate_result(pcm,segment,end,anchor,model,archive,scorer=predict):\n    # Do not label all v0.5 matches as v0.4 disagreements when v0.4 was not run.\n    found=scorer(pcm,extract,model)\n    if len(found)>8 or any(type(i) is not int or not 0<=i<=len(pcm)-WINDOW or not math.isfinite(v) or not -1<=v<=1 for i,v in found) or len({i for i,v in found})!=len(found):raise ValueError(\'Invalid score output\')\n    starts=[(i,v) for i,v in found if v>=MARGIN]\n    row={\'schema\':1,\'mode\':\'v05_independent_unverified\',\'segment\':segment,\'block_end_frame\':end,\'block_end_utc\':utc(anchor+end/SR),\'v05_strong_windows\':len(starts),\'v04_evaluated\':False,\'windows\':[{\'frame\':end-len(pcm)+i,\'epoch_approx\':anchor+(end-len(pcm)+i)/SR,\'duration_seconds\':.5,\'v05_margin\':v} for i,v in starts]}\n    if starts:row[\'audio\']=archive.save(pcm.astype(\'<i2\',copy=False).tobytes(),segment,end,anchor)\n    return row\n\ndef preflight(home):\n    """Hash real approved model / helper; offline simulation, no production writes."""\n    model=load_model(home)\n    helper=home/\'BarkPrint-Live\'/\'capture\'\n    if digest(read_safe(helper,32*1024**2))!=\'fe4394fd4c499716e80ff07743a4cb96a088d22fe869fb4810dd9988e18dc988\':raise ValueError(\'Capture helper fingerprint mismatch\')\n    pcm=np.zeros(4*SR,dtype=np.int16)\n    scores=predict(pcm,extract,model)\n    if not scores or not all(type(a) is int and math.isfinite(v) for a,v in scores):raise ValueError(\'Frozen-model scoring preflight failed\')\n    # Exercise packet framing and independent audit/candidate PCM writers on\n    # disposable synthetic data only. Never write files under a live run.\n    frame=np.arange(12000,dtype=\'<i2\')\n    packet=struct.pack(\'<Idd\',len(frame)*2,0.,1000.25)+frame.tobytes()\n    d=PacketDecoder()\n    if d.feed(packet[:19]) or len(d.feed(packet[19:]))!=1:raise ValueError(\'Packet framing check failed\')\n    d.finish()\n    submits=[];audits=[];stream=Stream(lambda *x:submits.append(x) or False,lambda *x:audits.append(x) or True,audit_every=2*SR)\n    for i in range(16):stream.accept(frame,i*len(frame),1000+(i+1)*.25)\n    if len(submits)!=1 or len(audits)!=2 or stream.count[\'scoring_dropped\']!=1:raise ValueError(\'Independent capture/audit check failed\')\n    with tempfile.TemporaryDirectory(prefix=\'barkprint-rc17-synthetic-\') as tmp:\n        base=Path(tmp);run=base/\'runs\'/\'20261219T120000Z-12345678\';run.mkdir(parents=True)\n        free=lambda: 40*1024**3\n        original=np.tile(frame,16);arc=ShadowAudio(run,free=free)\n        row=candidate_result(original,0,4*SR,1000.,model,arc,scorer=lambda *a:[(3*SR,.5)])\n        audit=audit_save(base,run,original,0,4*SR,1000.,free=free)\n        for rel,h in ((row[\'audio\'][\'path\'],row[\'audio\'][\'sha256\']),(audit[\'audio\'],audit[\'sha256\'])):\n            raw=(run/rel).read_bytes()\n            if digest(raw)!=h:raise ValueError(\'Synthetic audio fingerprint failed\')\n            with wave.open(io.BytesIO(raw),\'rb\') as f:\n                if f.readframes(f.getnframes())!=original.tobytes():raise ValueError(\'Synthetic original PCM changed\')\n        if \'error\' not in ShadowAudio(run,budget=1,free=free).save(original.tobytes(),1,4*SR,1000.):raise ValueError(\'Storage budget check failed\')\n    return {\'state\':\'passed\',\'model_sha256\':MODEL_SHA,\'checks\':{\'capture_helper_sha256_verified\':True,\'model_sha256_verified\':True,\'synthetic_scoring_windows\':len(scores),\'packet_framing\':True,\'audit_independent_of_scoring\':True,\'original_pcm_sha256_verified\':True,\'storage_budget_guard\':True,\'no_v04_inference\':True,\'no_live_capture\':True},\'note\':\'Offline only. Actual microphone/LaunchAgent transition and continuity tests remain pending.\'}\n\n# RC18 live runtime. Same verified core and capture helper; no v0.4 inference.\nimport fcntl\nimport select\nimport signal as os_signal\nimport subprocess\nimport uuid\n\nLIVE_MODE=\'v05_independent_live\'\nLIVE_VERSION=\'0.5-dev1-independent\'\nCAPTURE_SHA=\'fe4394fd4c499716e80ff07743a4cb96a088d22fe869fb4810dd9988e18dc988\'\nRUN_SECONDS=24*3600\nAUDIT_LOG_MAX=4*1024**2\n\ndef live_append(run,name,row,limit=MAX_LOG):\n    raw=(json.dumps(row,allow_nan=False,separators=(\',\',\':\'))+\'\\n\').encode()\n    p=run/name\n    fd=os.open(p,os.O_WRONLY|os.O_APPEND|os.O_CREAT|os.O_NOFOLLOW,0o600)\n    with os.fdopen(fd,\'ab\') as f:\n        st=os.fstat(f.fileno())\n        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_size+len(raw)>limit:raise ValueError(\'Metadata limit or unsafe file\')\n        f.write(raw);f.flush()\n\nclass LiveOutput:\n    def __init__(self,base,run,model,scorer=predict,free=None):\n        self.base=base;self.run=run;self.model=model;self.scorer=scorer;self.free=free or (lambda:shutil.disk_usage(base).free)\n        self.archive=ShadowAudio(run,free=self.free)\n        self.q=queue.Queue(maxsize=4);self.aq=queue.Queue(maxsize=2)\n        self.stop=threading.Event();self.mutex=threading.Lock()\n        self.n=collections.Counter();self.n.update(dict(submitted=0,dropped=0,scored=0,errors=0,strong=0,missing_windows=0,saved=0,missing=0,bytes=0,audit_submitted=0,audit_dropped=0,audit_saved=0,audit_missing=0,audit_errors=0))\n        self.last=None;self.max_seconds=0.;self.recent=[];self.error=None;self.processing=0;self.audit_processing=0\n        self.threads=[threading.Thread(target=self.work,args=(False,),daemon=True,name=\'v05-score\'),threading.Thread(target=self.work,args=(True,),daemon=True,name=\'v05-audit\')]\n        for t in self.threads:t.start()\n    def submit(self,pcm,segment,end,anchor):\n        with self.mutex:\n            self.n[\'submitted\']+=1\n            if self.stop.is_set() or self.n[\'errors\']:\n                self.n[\'dropped\']+=1;return False\n            try:self.q.put_nowait((pcm,segment,end,anchor));return True\n            except queue.Full:self.n[\'dropped\']+=1;return False\n    def audit(self,pcm,segment,end,anchor):\n        with self.mutex:\n            self.n[\'audit_submitted\']+=1\n            if self.stop.is_set() or self.n[\'audit_errors\']:\n                self.n[\'audit_dropped\']+=1;return False\n            try:self.aq.put_nowait((pcm,segment,end,anchor));return True\n            except queue.Full:self.n[\'audit_dropped\']+=1;return False\n    def work(self,audit):\n        q=self.aq if audit else self.q\n        while not self.stop.is_set() or not q.empty():\n            try:item=q.get(timeout=.2)\n            except queue.Empty:continue\n            with self.mutex:\n                if audit:self.audit_processing=1\n                else:self.processing=1\n            try:\n                pcm,segment,end,anchor=item\n                if audit:\n                    r=audit_save(self.base,self.run,pcm,segment,end,anchor,free=self.free)\n                    r.update(segment=segment,block_end_frame=end,note=\'Periodic independent audit; not selected by recognition.\')\n                    live_append(self.run,\'audits.jsonl\',r,AUDIT_LOG_MAX)\n                    with self.mutex:self.n[\'audit_saved\' if r.get(\'audio\') else \'audit_missing\']+=1\n                else:\n                    t=time.monotonic()\n                    r=candidate_result(pcm,segment,end,anchor,self.model,self.archive,scorer=self.scorer)\n                    live_append(self.run,\'v05-standalone-blocks.jsonl\',r)\n                    linked=bool(r.get(\'audio\',{}).get(\'path\'))\n                    with self.mutex:\n                        self.n[\'scored\']+=1;self.n[\'strong\']+=len(r[\'windows\'])\n                        if r[\'windows\'] and not linked:self.n[\'missing_windows\']+=len(r[\'windows\'])\n                        if linked:self.n[\'saved\']+=1;self.n[\'bytes\']+=r[\'audio\'][\'bytes\']\n                        elif r[\'windows\']:self.n[\'missing\']+=1\n                        self.last=utc();self.max_seconds=max(self.max_seconds,time.monotonic()-t)\n                        self.recent=(self.recent+r[\'windows\'])[-100:]\n            except Exception as e:\n                with self.mutex:self.n[\'audit_errors\' if audit else \'errors\']+=1;self.error=str(e)[:200]\n            finally:\n                q.task_done()\n                with self.mutex:\n                    if audit:self.audit_processing=0\n                    else:self.processing=0\n    def snapshot(self,state):\n        with self.mutex:\n            n=self.n.copy();last=self.last;maximum=self.max_seconds;recent=list(self.recent);error=self.error\n            pending=n[\'submitted\']-n[\'scored\']-n[\'dropped\']-n[\'errors\']\n            apending=n[\'audit_submitted\']-n[\'audit_saved\']-n[\'audit_missing\']-n[\'audit_dropped\']-n[\'audit_errors\']\n        return dict(schema=1,state=state,mode=LIVE_MODE,run_id=self.run.name,pid=os.getpid(),model_id=MODEL_ID,model_sha256=MODEL_SHA,reference_sha256=REF_SHA,v04_evaluated=False,updated_utc=utc(),last_scored_utc=last,submitted_blocks=n[\'submitted\'],scored_blocks=n[\'scored\'],dropped_blocks=n[\'dropped\'],pending_blocks=pending,errors=n[\'errors\'],error=error,v05_strong_windows=n[\'strong\'],v05_candidate_audio_missing_windows=n[\'missing_windows\'],max_processing_seconds=round(maximum,3),recent_windows=recent,suppression=False,identity_validated=False,shadow_audio_saved=n[\'saved\'],shadow_audio_missing=n[\'missing\'],shadow_audio_bytes=n[\'bytes\'],shadow_audio_budget_bytes=SA_BUDGET,audit_submitted=n[\'audit_submitted\'],audit_files=n[\'audit_saved\'],audit_audio_missing=n[\'audit_missing\']+n[\'audit_dropped\'],audit_pending=apending,audit_errors=n[\'audit_errors\'])\n    def close(self,timeout=10):\n        self.stop.set();deadline=time.monotonic()+timeout\n        for t in self.threads:t.join(max(0,deadline-time.monotonic()))\n        return not any(t.is_alive() for t in self.threads)\n\nclass LiveRun:\n    def __init__(self,base,model,cfg,script_sha,stream=None):\n        self.started=time.monotonic();self.utc_started=utc();self.base=base;self.cfg=cfg;self.script_sha=script_sha\n        self.run=base/\'runs\'/(dt.datetime.now(dt.timezone.utc).strftime(\'%Y%m%dT%H%M%SZ\')+\'-\'+uuid.uuid4().hex[:8]);self.run.mkdir(parents=True,mode=0o700)\n        for name in (\'candidates.jsonl\',\'audits.jsonl\',\'coverage.jsonl\',\'v05-standalone-blocks.jsonl\',\'capture.log\'):\n            with (self.run/name).open(\'xb\'):pass\n        self.out=LiveOutput(base,self.run,model)\n        self.stream=stream or Stream(self.out.submit,self.out.audit)\n        self.stream.submit=self.out.submit;self.stream.audit=self.out.audit\n        self.baseline=self.stream.count.copy();self.packet=None;self.mic=None;self.last_report=0;self.last_coverage=0;self.last_capture_frames=0\n    def coverage(self,kind,extra=None):\n        x={\'utc\':utc(),\'type\':kind,\'segment\':self.stream.segment,\'capture_frames\':self.stream.count[\'capture_frames\']-self.baseline[\'capture_frames\']}\n        if extra:x.update(extra)\n        live_append(self.run,\'coverage.jsonl\',x,AUDIT_LOG_MAX)\n    def accept(self,pcm,pos,receipt):\n        before=self.stream.segment;self.stream.accept(pcm,pos,receipt)\n        self.packet=utc(receipt) if math.isfinite(receipt) else self.packet\n        self.mic=float(20*np.log10(max(np.sqrt(np.mean((pcm.astype(np.float64)/32768)**2)),1e-9)))\n        if self.stream.segment!=before:self.coverage(\'continuity_break\',{\'counts\':dict(self.stream.count-self.baseline)})\n    def publish(self,state=\'running\',force=False,error=None):\n        now=time.monotonic()\n        if not force and now-self.last_report<5:return\n        w=self.out.snapshot(\'running\' if state==\'running\' and self.out.last else \'waiting_for_audio\' if state==\'running\' else state)\n        # Use explicit independent semantics: legacy counters are not inferred.\n        count=self.stream.count-self.baseline\n        r={\'version\':LIVE_VERSION,\'mode\':LIVE_MODE,\'v04_evaluated\':False,\'run_id\':self.run.name,\'pid\':os.getpid(),\'status\':state,\'started_utc\':self.utc_started,\'updated_utc\':utc(),\'last_packet_utc\':self.packet,\'requested_uid\':self.cfg[\'uid\'],\'reference_sha256\':REF_SHA,\'reference_role\':\'historical comparison fingerprint only; not loaded by standalone\',\'capture_sha256\':CAPTURE_SHA,\'script_sha256\':self.script_sha,\'model_sha256\':MODEL_SHA,\'capture_frames\':count[\'capture_frames\'],\'capture_seconds\':count[\'capture_frames\']/SR,\'elapsed_seconds\':now-self.started,\'segment\':self.stream.segment,\'warmup_frames\':count[\'warmup_frames\'],\'discarded_frames\':count[\'discarded_frames\'],\'pending_unscored_frames\':len(self.stream.pending),\'sample_discontinuities\':count[\'sample_discontinuities\'],\'clock_discontinuities\':count[\'clock_discontinuities\'],\'invalid_sample_timestamps\':count[\'invalid_sample_timestamps\'],\'scored_blocks\':w[\'scored_blocks\'],\'strong_windows\':w[\'v05_strong_windows\'],\'possible_windows\':None,\'candidate_audio_files\':w[\'shadow_audio_saved\'],\'candidate_audio_missing_windows\':w[\'v05_candidate_audio_missing_windows\'],\'audit_files\':w[\'audit_files\'],\'audit_audio_missing\':w[\'audit_audio_missing\'],\'audit_pending\':w[\'audit_pending\'],\'audit_errors\':w[\'audit_errors\'],\'disk_free_bytes\':self.out.free(),\'utc_day_audio_bytes\':self.out.archive.used,\'audio_budget_bytes\':SA_BUDGET,\'minimum_free_bytes\':SA_RESERVE,\'max_processing_seconds\':w[\'max_processing_seconds\'],\'mic_rms_dbfs\':self.mic,\'suppression\':False,\'identity_validated\':False,\'note\':\'Unverified screening; original Apple recorder independent. Audit sampling remains independent. No v0.4 comparisons.\'}\n        if error:r[\'error\']=str(error)[:250]\n        atomic(self.run/\'v05-shadow-status.json\',w);atomic(self.run/\'report.json\',r);atomic(self.base/\'status.json\',r);self.last_report=now\n        if force or now-self.last_coverage>=60:\n            self.coverage(\'heartbeat\',{\'status\':state,\'scored_blocks\':w[\'scored_blocks\'],\'dropped_blocks\':w[\'dropped_blocks\'],\'audit_files\':w[\'audit_files\'],\'counts\':dict(count)});self.last_coverage=now\n        return r,w\n    def close(self,state,error=None):\n        drained=self.out.close()\n        if not drained:state=\'failed\';error=\'Worker drain timeout; pending work explicitly reported\'\n        self.publish(state,True,error)\n        return drained\n\ndef live_service(home):\n    if sys.platform!=\'darwin\' or os.getuid()==0:raise ValueError(\'Requires logged-in macOS account\')\n    os.umask(0o077);base=home/\'BarkPrint-Live\';exe=base/\'capture\'\n    if base.is_symlink() or (base/\'runs\').is_symlink():raise ValueError(\'Unsafe live root\')\n    lockfd=os.open(base/\'service.lock\',os.O_RDWR|os.O_NOFOLLOW)\n    lock=os.fdopen(lockfd,\'r+\')\n    try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)\n    except BlockingIOError:lock.close();raise ValueError(\'Existing BarkPrint capture holds lock\')\n    proc=None;live=None;err=None;stopping=False;failure=None;decoder=PacketDecoder()\n    def stop(sig,frame):\n        nonlocal stopping;stopping=True\n    os_signal.signal(os_signal.SIGTERM,stop);os_signal.signal(os_signal.SIGINT,stop)\n    try:\n        cfg=json.loads(read_safe(base/\'config.json\',128*1024))\n        if cfg.get(\'audit\') is not True or cfg.get(\'capture_sha256\')!=CAPTURE_SHA or cfg.get(\'reference_sha256\')!=REF_SHA or not isinstance(cfg.get(\'uid\'),str) or not cfg[\'uid\'] or digest(read_safe(exe,32*1024**2))!=CAPTURE_SHA:raise ValueError(\'Capture configuration mismatch\')\n        hold=json.loads(read_safe(home/\'BarkMonitor\'/\'retention-v05.json\',128*1024))\n        if hold.get(\'hold\') is not True or hold.get(\'enabled\') is not False:raise ValueError(\'Evidence hold required\')\n        if shutil.disk_usage(base).free<SA_RESERVE:raise ValueError(\'Insufficient free space\')\n        model=load_model(home);source_sha=digest(read_safe(Path(__file__),1024*1024));live=LiveRun(base,model,cfg,source_sha);live.publish(\'starting\',True)\n        err=(live.run/\'capture.log\').open(\'ab\');proc=subprocess.Popen([str(exe),cfg[\'uid\']],stdout=subprocess.PIPE,stderr=err,bufsize=0)\n        last_packet=time.monotonic()\n        while not stopping:\n            if proc.poll() is not None:raise RuntimeError(\'Capture helper exited \'+str(proc.returncode))\n            ready,_,_=select.select([proc.stdout],[],[],.5)\n            if ready:\n                data=os.read(proc.stdout.fileno(),65536)\n                if not data:raise RuntimeError(\'Capture pipe closed\')\n                for pcm,pos,receipt in decoder.feed(data):\n                    live.accept(pcm,pos,receipt);last_packet=time.monotonic()\n            if time.monotonic()-last_packet>10:raise RuntimeError(\'No USB audio packets for ten seconds\')\n            if live.out.free()<SA_RESERVE:raise RuntimeError(\'Low disk space; Apple recorder remains untouched\')\n            report=live.publish()\n            if report:\n                _,w=report\n                if w[\'errors\'] or w[\'audit_errors\'] or w[\'dropped_blocks\'] or w[\'audit_audio_missing\']:raise RuntimeError(\'Scoring or independent audit recording failed; inspect counters\')\n            # Use the same helper and PCM history throughout a bounded daily run rollover.\n            # Drain before switching outputs; no helper restart, no historical rewrites.\n            if time.monotonic()-live.started>=RUN_SECONDS and live.stream.end>=4*SR:\n                old=live;old.coverage(\'rollover\',{\'carried_pending_frames\':len(old.stream.pending),\'context_preserved\':True})\n                if not old.close(\'completed\'):raise RuntimeError(\'Rollover writer drain failed\')\n                live=LiveRun(base,model,cfg,source_sha,old.stream);live.packet=old.packet;live.mic=old.mic;live.publish(\'running\',True)\n        return 0\n    except Exception as e:\n        failure=str(e);print(\'Standalone v0.5:\',failure,flush=True,file=sys.stderr);return 1\n    finally:\n        if proc is not None:\n            proc.terminate()\n            try:proc.wait(timeout=3)\n            except subprocess.TimeoutExpired:proc.kill();proc.wait()\n        if err is not None:err.close()\n        if live is not None:\n            try:\n                if decoder.buf:live.coverage(\'partial_packet_on_shutdown\',{\'bytes\':len(decoder.buf)})\n                live.close(\'failed\' if failure else \'stopped_by_user\',failure)\n            except Exception as e:print(\'Standalone final report failed:\',e,flush=True,file=sys.stderr)\n        lock.close()\n\nif __name__==\'__main__\':\n    p=argparse.ArgumentParser();p.add_argument(\'--run\',action=\'store_true\');p.add_argument(\'--preflight\',action=\'store_true\');a=p.parse_args()\n    if a.run==a.preflight:raise SystemExit(\'Choose exactly one fixed action\')\n    if a.preflight:print(json.dumps(preflight(Path.home()),allow_nan=False))\n    else:raise SystemExit(live_service(Path.home()))\n'
RC18_LIVE_SHA = '1d0467512102be789d171e04fb034e2694eb396836e10fba9bdc68c0c50bff0c'
RC18_TRANSITION_CODE = '"""RC12: bounded, locally approved BarkPrint transition including stopped-service recovery."""\nimport datetime as dt, hashlib, json, os, plistlib, re, shutil, subprocess, sys, tempfile, time\nfrom pathlib import Path\n\nLABEL=\'local.barkprint.live.v04\'\nBASE_SHA=\'610ee37caf53e665f7b2b10300b3fbc24a712c65535e40badc8eb8c38c4fc0bb\'\nMODEL_ID=\'0.5-dev1-20261216T222710Z\'\nMODEL_SHA=\'d90fb80faa02dd2321e9ca8d844de4d159679bcc23cda8094608b09abf4391b8\'\nREF_SHA=\'a5e4c29be35beee08247ec051439f18cb03f9c0330a5f9a0d1fa893cd4c1dfdc\'\nCAPTURE_SHA=\'fe4394fd4c499716e80ff07743a4cb96a088d22fe869fb4810dd9988e18dc988\'\nRUN_RE=re.compile(r\'\\d{8}T\\d{6}Z-[0-9a-f]{8}\\Z\')\nTERMINAL=(\'stopped_by_user\',\'completed\',\'failed\')\n\n\ndef sha(b):return hashlib.sha256(b).hexdigest()\ndef read(path,limit=1024*1024):\n    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():raise ValueError(\'Unsafe/missing \'+path.name)\n    with path.open(\'rb\') as f:data=f.read(limit+1)\n    if len(data)>limit:raise ValueError(\'Oversized \'+path.name)\n    return data\n\ndef recent(s,limit=30):\n    try:return -2<=time.time()-dt.datetime.fromisoformat(s[\'updated_utc\']).timestamp()<=limit\n    except (ValueError,KeyError,TypeError):return False\n\ndef replace(path,data,mode=0o600):\n    if path.is_symlink() or path.parent.is_symlink():raise ValueError(\'Unsafe destination\')\n    fd,name=tempfile.mkstemp(prefix=\'.shadow-control-\',dir=path.parent)\n    try:\n        with os.fdopen(fd,\'wb\') as f:f.write(data);f.flush();os.fsync(f.fileno())\n        os.chmod(name,mode);os.replace(name,path)\n    finally:\n        if os.path.exists(name):os.unlink(name)\n\nclass ShadowControl:\n    def __init__(self,home,wrapper_code,wrapper_sha):\n        self.home=Path(home);self.live=self.home/\'BarkPrint-Live\';self.base=self.live/\'barkprint-v04.py\';self.wrapper=self.live/\'barkprint-v05-shadow.py\'\n        self.plist=self.home/\'Library\'/\'LaunchAgents\'/(LABEL+\'.plist\');self.domain=f\'gui/{os.getuid()}\';self.target=self.domain+\'/\'+LABEL\n        self.code=wrapper_code;self.wrapper_sha=wrapper_sha;self.actions=[]\n    def status(self):\n        try:\n            s=json.loads(read(self.live/\'status.json\'));run=s[\'run_id\']\n            if not RUN_RE.fullmatch(run):raise ValueError(\'Unexpected run\')\n            p=plistlib.loads(read(self.plist));a=p.get(\'ProgramArguments\',[])\n            if p.get(\'Label\')!=LABEL or len(a)!=3 or a[1] not in (str(self.base),str(self.wrapper)) or a[2]!=\'--run\':raise ValueError(\'Unexpected LaunchAgent configuration\')\n            enabled=a[1]==str(self.wrapper);fresh=recent(s) and s.get(\'status\')==\'running\';recoverable=s.get(\'status\') in TERMINAL\n            info={\'enabled\':enabled,\'original_barkprint_fresh\':fresh,\'recovery_eligible\':recoverable,\'barkprint_status\':s.get(\'status\'),\'state\':(\'stopped\' if recoverable else \'stale\') if not fresh else (\'off\' if not enabled else \'waiting_or_unavailable\'),\'model_sha256\':MODEL_SHA,\'run_id\':run}\n            r=self.live/\'runs\'/run/\'v05-shadow-status.json\'\n            if fresh and enabled and r.exists():\n                w=json.loads(read(r,256*1024))\n                if w.get(\'run_id\')==run and w.get(\'pid\')==s.get(\'pid\') and w.get(\'model_sha256\')==MODEL_SHA and w.get(\'mode\')==\'metadata_only_live_shadow\':\n                    info.update(worker=w,state=w[\'state\'] if recent(w) else \'stale\')\n            return info\n        except (ValueError,OSError,KeyError,TypeError,IndexError,plistlib.InvalidFileException) as e:return {\'state\':\'unavailable\',\'error\':str(e)[:200]}\n    def command(self,*args):return subprocess.run([\'/bin/launchctl\',*args],capture_output=True,text=True,timeout=30)\n    def action(self,*args):\n        try:\n            r=self.command(*args);self.actions.append({\'action\':args[0],\'target\':args[-1],\'exit\':r.returncode,\'detail\':(r.stderr or r.stdout or \'\').strip()[:500]});return r\n        except (OSError,subprocess.TimeoutExpired) as e:\n            self.actions.append({\'action\':args[0],\'target\':args[-1],\'detail\':str(e)[:500]});raise\n    def registered(self):\n        r=self.command(\'print\',self.target)\n        if r.returncode==0:return True\n        # Do not mistake failure to access the GUI domain for an unloaded job.\n        d=self.command(\'print\',self.domain)\n        if d.returncode!=0:raise RuntimeError(\'Cannot inspect BarkPrint GUI domain: \'+(d.stderr or \'\')[:300])\n        msg=(r.stderr+\' \'+r.stdout).lower()\n        if not any(x in msg for x in (\'could not find service\',\'service not found\',\'no such process\',\'could not find specified service\')):raise RuntimeError(\'Cannot determine LaunchAgent registration: \'+msg[:300])\n        return False\n    def pid(self):\n        r=self.command(\'print\',self.target);m=re.search(r\'(?m)^\\s*pid = (\\d+)\\s*$\',r.stdout)\n        return int(m[1]) if r.returncode==0 and m else None\n    def wait_unloaded(self,seconds):\n        deadline=time.monotonic()+seconds\n        while True:\n            if not self.registered():return True\n            if time.monotonic()>=deadline:return False\n            time.sleep(.5)\n    def unload(self):\n        if not self.registered():return\n        # macOS may acknowledge bootout before the recorder exits and flushes its files.\n        for args in [(\'bootout\',self.target),(\'bootout\',self.domain,str(self.plist))]:\n            try:self.action(*args)\n            except (OSError,subprocess.TimeoutExpired):pass\n            if self.wait_unloaded(30):return\n        raise RuntimeError(\'BarkPrint LaunchAgent still registered after both bounded unload attempts: \'+json.dumps(self.actions[-2:])[:1200])\n    def idle_lock(self):\n        import fcntl\n        path=self.live/\'service.lock\';deadline=time.monotonic()+30\n        while time.monotonic()<deadline:\n            fd=os.open(path,os.O_RDWR|os.O_NOFOLLOW)\n            try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB);return os.fdopen(fd,\'r+\')\n            except BlockingIOError:os.close(fd);time.sleep(.5)\n        raise RuntimeError(\'BarkPrint service lock remains busy; no duplicate recorder started\')\n    def start(self):\n        if not self.registered():\n            r=self.action(\'bootstrap\',self.domain,str(self.plist))\n            if r.returncode!=0 and not self.registered():raise RuntimeError(\'BarkPrint bootstrap failed: \'+r.stderr[:500])\n        if self.pid() is None:\n            # Never use kickstart -k; do not kill an already running recorder.\n            r=self.action(\'kickstart\',self.target)\n            if r.returncode!=0 and self.pid() is None:raise RuntimeError(\'BarkPrint kickstart failed: \'+r.stderr[:500])\n    def check(self,enable):\n        if sys.platform!=\'darwin\' or os.getuid()==0:raise ValueError(\'Local logged-in Mac required\')\n        hold=json.loads(read(self.home/\'BarkMonitor\'/\'retention-v05.json\'))\n        if hold.get(\'hold\') is not True or hold.get(\'enabled\') is not False:raise ValueError(\'Evidence hold / disabled cleanup required\')\n        if sha(read(self.base))!=BASE_SHA:raise ValueError(\'v0.4 source mismatch\')\n        old=read(self.plist);p=plistlib.loads(old);a=p.get(\'ProgramArguments\')\n        if p.get(\'Label\')!=LABEL or p.get(\'Program\') is not None or not isinstance(a,list) or len(a)!=3 or a[1] not in (str(self.base),str(self.wrapper)) or a[2]!=\'--run\' or not Path(a[0]).is_file():raise ValueError(\'Unexpected LaunchAgent arguments\')\n        s=json.loads(read(self.live/\'status.json\'));cfg=json.loads(read(self.live/\'config.json\'))\n        if not RUN_RE.fullmatch(s.get(\'run_id\',\'\')):raise ValueError(\'Unexpected BarkPrint run\')\n        pid=self.pid();fresh=recent(s) and s.get(\'status\')==\'running\' and pid==s.get(\'pid\') and pid is not None\n        stopped=s.get(\'status\') in TERMINAL and (pid is None or pid==s.get(\'pid\'))\n        if not (fresh or stopped):raise ValueError(\'Unknown BarkPrint process state; no transition attempted\')\n        if s.get(\'script_sha256\')!=BASE_SHA or s.get(\'reference_sha256\')!=REF_SHA or s.get(\'capture_sha256\')!=CAPTURE_SHA or cfg.get(\'reference_sha256\')!=REF_SHA or cfg.get(\'capture_sha256\')!=CAPTURE_SHA or sha(read(self.live/\'reference.npz\',32*1024**2))!=REF_SHA or sha(read(self.live/\'capture\',32*1024**2))!=CAPTURE_SHA:raise ValueError(\'Capture provenance mismatch\')\n        if s.get(\'audio_budget_bytes\')!=10*1024**3 or s.get(\'minimum_free_bytes\')!=10*1024**3:raise ValueError(\'Unexpected capture storage limits\')\n        if enable:\n            if shutil.disk_usage(self.live).free<20*1024**3:raise ValueError(\'Insufficient disk reserve\')\n            if sha(self.code)!=self.wrapper_sha:raise ValueError(\'Wrapper checksum mismatch\')\n            compile(self.code,\'barkprint-v05-shadow.py\',\'exec\')\n            if sha(read(self.home/\'BarkPrint-Development\'/MODEL_ID/\'prototype.npz\',32*1024**2))!=MODEL_SHA:raise ValueError(\'Frozen model mismatch\')\n        return old,p,s\n    def verify(self,oldrun,enable):\n        deadline=time.monotonic()+90\n        while time.monotonic()<deadline:\n            try:\n                s=json.loads(read(self.live/\'status.json\'));info=self.status();pid=self.pid()\n                if s[\'run_id\']!=oldrun and s.get(\'status\')==\'running\' and recent(s) and s.get(\'capture_seconds\',0)>=4 and s.get(\'script_sha256\')==BASE_SHA and s.get(\'reference_sha256\')==REF_SHA and s.get(\'capture_sha256\')==CAPTURE_SHA and pid is not None and pid==s.get(\'pid\') and info.get(\'enabled\') is enable:\n                    if not enable or (info.get(\'state\')==\'running\' and info.get(\'worker\',{}).get(\'scored_blocks\',0)>0):return info\n            except (ValueError,OSError,KeyError,TypeError):pass\n            time.sleep(1)\n        raise RuntimeError(\'New capture / shadow heartbeat did not verify\')\n    def change(self,enable):\n        old,p,s=self.check(enable);was_enabled=p[\'ProgramArguments\'][1]==str(self.wrapper);info=self.status()\n        if was_enabled==enable and info.get(\'original_barkprint_fresh\') and (not enable or info.get(\'state\')==\'running\'):\n            return {\'state\':\'unchanged\',\'status\':info}\n        if enable:\n            if self.wrapper.exists() or self.wrapper.is_symlink():\n                if sha(read(self.wrapper))!=self.wrapper_sha:raise ValueError(\'Unexpected existing wrapper\')\n            else:replace(self.wrapper,self.code)\n        # Always preserve the exact pre-transition plist; fallback is explicitly v0.4 only.\n        p[\'ProgramArguments\'][1]=str(self.base);baseline=old if not was_enabled else plistlib.dumps(p)\n        p[\'ProgramArguments\'][1]=str(self.wrapper if enable else self.base);new=plistlib.dumps(p)\n        backup=self.plist.with_name(self.plist.name+\'.before-shadow-\'+dt.datetime.now(dt.timezone.utc).strftime(\'%Y%m%dT%H%M%S%fZ\'))\n        with backup.open(\'xb\') as f:f.write(old);f.flush();os.fsync(f.fileno())\n        os.chmod(backup,0o600);mode=self.plist.stat().st_mode&0o777\n        try:\n            self.unload()\n            with self.idle_lock():replace(self.plist,new,mode)\n            self.start();info=self.verify(s[\'run_id\'],enable)\n            return {\'state\':\'complete\',\'backup\':backup.name,\'status\':info,\'actions\':self.actions}\n        except Exception as error:\n            try:\n                # If the known baseline plist was never changed, try starting that exact\n                # registered job directly instead of repeating the failed unload.\n                if read(self.plist)!=baseline:\n                    self.unload()\n                    with self.idle_lock():replace(self.plist,baseline,mode)\n                if not self.registered():\n                    with self.idle_lock():pass\n                self.start();info=self.verify(\'\',False)\n            except Exception as rollback:raise RuntimeError(\'Change failed; baseline recovery unverified: \'+str(error)[:500]+\'; \'+str(rollback)[:500]+\'; commands \'+json.dumps(self.actions[-4:])[:1200]) from rollback\n            return {\'state\':\'rolled_back\',\'error\':str(error)[:500],\'status\':info,\'backup\':backup.name,\'actions\':self.actions}\n\nLEGACY_WRAPPER_SHA = "9c9bd922278755632c7201fa6654c4eb2f874529438472a830afdb635165d64c"\n"""RC14 extension for the exact RC12 controller; local browser approval only.\nUse a new wrapper path and preserve the running metadata-only wrapper as fallback.\n"""\nLegacyShadowControl = ShadowControl\n\nclass ShadowControl(LegacyShadowControl):\n    def __init__(self,home,wrapper_code,wrapper_sha):\n        super().__init__(home,wrapper_code,wrapper_sha)\n        self.legacy=self.wrapper;self.wrapper=self.live/\'barkprint-v05-audio.py\'\n\n    def mode_for(self,path):\n        return \'audio_linked_live_shadow\' if path==str(self.wrapper) else \'metadata_only_live_shadow\' if path==str(self.legacy) else None\n\n    def status(self):\n        try:\n            s=json.loads(read(self.live/\'status.json\'));run=s[\'run_id\']\n            if not RUN_RE.fullmatch(run):raise ValueError(\'Unexpected run\')\n            p=plistlib.loads(read(self.plist));a=p.get(\'ProgramArguments\',[])\n            if p.get(\'Label\')!=LABEL or len(a)!=3 or a[1] not in (str(self.base),str(self.legacy),str(self.wrapper)) or a[2]!=\'--run\':raise ValueError(\'Unexpected LaunchAgent configuration\')\n            expected=self.mode_for(a[1]);enabled=expected is not None;fresh=recent(s) and s.get(\'status\')==\'running\';recoverable=s.get(\'status\') in TERMINAL\n            info={\'enabled\':enabled,\'audio_enabled\':a[1]==str(self.wrapper),\'original_barkprint_fresh\':fresh,\'recovery_eligible\':recoverable,\'barkprint_status\':s.get(\'status\'),\'state\':(\'stopped\' if recoverable else \'stale\') if not fresh else (\'off\' if not enabled else \'waiting_or_unavailable\'),\'model_sha256\':MODEL_SHA,\'run_id\':run}\n            if fresh and enabled:\n                w=json.loads(read(self.live/\'runs\'/run/\'v05-shadow-status.json\',256*1024))\n                if w.get(\'run_id\')==run and w.get(\'pid\')==s.get(\'pid\') and w.get(\'model_sha256\')==MODEL_SHA and w.get(\'reference_sha256\')==REF_SHA and w.get(\'mode\')==expected and w.get(\'suppression\') is False:\n                    info.update(worker=w,state=w[\'state\'] if recent(w) else \'stale\')\n            return info\n        except (ValueError,OSError,KeyError,TypeError,IndexError,plistlib.InvalidFileException) as e:return {\'state\':\'unavailable\',\'error\':str(e)[:200]}\n\n    def check(self,enable):\n        # Reuse the complete RC12 preflight unchanged, including hold, disk,\n        # capture and model fingerprints; accept only the known existing paths.\n        old=read(self.plist);p=plistlib.loads(old);a=p.get(\'ProgramArguments\',[])\n        if len(a)!=3:raise ValueError(\'Unexpected LaunchAgent arguments\')\n        path=a[1]\n        if path==str(self.legacy):\n            if sha(read(self.legacy))!=LEGACY_WRAPPER_SHA:raise ValueError(\'Legacy wrapper checksum mismatch\')\n            self.wrapper=self.legacy\n            try:result=super().check(enable)\n            finally:self.wrapper=self.live/\'barkprint-v05-audio.py\'\n        else:\n            if path==str(self.wrapper) and sha(read(self.wrapper))!=self.wrapper_sha:raise ValueError(\'Audio wrapper checksum mismatch\')\n            result=super().check(enable)\n        if result[0]!=old:raise ValueError(\'LaunchAgent changed during preflight\')\n        return result\n\n    def verify_path(self,oldrun,path):\n        expected=self.mode_for(path);deadline=time.monotonic()+90\n        while time.monotonic()<deadline:\n            try:\n                s=json.loads(read(self.live/\'status.json\'));info=self.status();pid=self.pid();p=plistlib.loads(read(self.plist))\n                if p[\'ProgramArguments\'][1]==path and s[\'run_id\']!=oldrun and s.get(\'status\')==\'running\' and recent(s) and s.get(\'capture_seconds\',0)>=4 and s.get(\'script_sha256\')==BASE_SHA and s.get(\'reference_sha256\')==REF_SHA and s.get(\'capture_sha256\')==CAPTURE_SHA and pid is not None and pid==s.get(\'pid\'):\n                    w=info.get(\'worker\',{})\n                    if expected is None or (info.get(\'state\')==\'running\' and w.get(\'mode\')==expected and w.get(\'scored_blocks\',0)>0 and w.get(\'errors\')==0 and w.get(\'dropped_blocks\')==0):return info\n            except (ValueError,OSError,KeyError,TypeError):pass\n            time.sleep(1)\n        raise RuntimeError(\'New capture / expected shadow mode did not verify\')\n\n    def change(self,enable):\n        if type(enable) is not bool:raise ValueError(\'Fixed local action required\')\n        old,p,s=self.check(enable);previous=p[\'ProgramArguments\'][1];info=self.status()\n        desired=str(self.wrapper if enable else self.base)\n        if previous==desired and info.get(\'original_barkprint_fresh\') and (not enable or info.get(\'state\')==\'running\'):\n            return {\'state\':\'unchanged\',\'status\':info}\n        if enable:\n            if self.wrapper.exists() or self.wrapper.is_symlink():\n                if sha(read(self.wrapper))!=self.wrapper_sha:raise ValueError(\'Unexpected existing audio wrapper\')\n            else:replace(self.wrapper,self.code)\n        # Always prefer restoring the previously verified working mode on failure.\n        p[\'ProgramArguments\'][1]=str(self.base);baseline=plistlib.dumps(p)\n        p[\'ProgramArguments\'][1]=desired;new=plistlib.dumps(p)\n        fallback=[(old,previous)] if info.get(\'original_barkprint_fresh\') and (previous==str(self.base) or info.get(\'state\')==\'running\') else []\n        if not fallback or fallback[0][1]!=str(self.base):fallback.append((baseline,str(self.base)))\n        backup=self.plist.with_name(self.plist.name+\'.before-audio-\'+dt.datetime.now(dt.timezone.utc).strftime(\'%Y%m%dT%H%M%S%fZ\'))\n        with backup.open(\'xb\') as f:f.write(old);f.flush();os.fsync(f.fileno())\n        os.chmod(backup,0o600);mode=self.plist.stat().st_mode&0o777\n        if read(self.plist)!=old:raise ValueError(\'LaunchAgent changed before transition\')\n        try:\n            self.unload()\n            with self.idle_lock():replace(self.plist,new,mode)\n            self.start();verified=self.verify_path(s[\'run_id\'],desired)\n            return {\'state\':\'complete\',\'backup\':backup.name,\'status\':verified,\'actions\':self.actions}\n        except Exception as error:\n            failures=[]\n            for restore,path in fallback:\n                try:\n                    if read(self.plist)!=restore:\n                        self.unload()\n                        with self.idle_lock():replace(self.plist,restore,mode)\n                    if not self.registered():\n                        with self.idle_lock():pass\n                    self.start();verified=self.verify_path(\'\',path)\n                    return {\'state\':\'rolled_back\',\'error\':str(error)[:500],\'status\':verified,\'backup\':backup.name,\'actions\':self.actions}\n                except Exception as rollback:failures.append(str(rollback)[:500])\n            raise RuntimeError(\'Audio transition failed; fallback unverified: \'+str(error)[:500]+\'; \'+\'; \'.join(failures)+\'; commands \'+json.dumps(self.actions[-4:])[:1200]) from error\n# RC18: fixed locally approved BarkPrint-only standalone transition.\nRC17_CORE_SHA=\'345ad23ce55618b8f049e3a03f07463eab3789efae05c697a177817b3d565d56\'\nRC18_MODE=\'v05_independent_live\'\nRC18_VERSION=\'0.5-dev1-independent\'\nRC18_BACKUP_RE=re.compile(r\'local\\.barkprint\\.live\\.v04\\.plist\\.before-standalone-\\d{8}T\\d{12}Z\\Z\')\nclass StandaloneTransition(ShadowControl):\n    def __init__(self,home,wrapper_code,wrapper_sha,live_code,live_sha):\n        super().__init__(home,wrapper_code,wrapper_sha)\n        self.live_code=live_code;self.live_sha=live_sha;self.independent=self.live/\'barkprint-v05-standalone.py\'\n        self.dev=self.home/\'BarkPrint-Development\';self.journal=self.dev/\'standalone-v05-transition.json\';self.jobpath=self.dev/\'browser-training.json\'\n    def record(self,d):\n        replace(self.journal,json.dumps(d,allow_nan=False).encode())\n    def progress(self,message):\n        replace(self.jobpath,json.dumps({\'state\':\'running\',\'operation\':\'standalone_cutover\',\'message\':message,\'updated\':dt.datetime.now(dt.timezone.utc).isoformat()},allow_nan=False).encode())\n    def local_health(self):\n        # Read-only fixed diagnostic subprocess. Never call any control tools.\n        server=self.home/\'BarkMonitor-App\'/\'barkmonitor-plugin\'/\'server.py\'\n        read(server)\n        msg={\'jsonrpc\':\'2.0\',\'id\':1,\'method\':\'tools/call\',\'params\':{\'name\':\'get_system_health\',\'arguments\':{}}}\n        p=subprocess.run([sys.executable,\'-B\',str(server)],input=(json.dumps(msg)+\'\\n\').encode(),capture_output=True,timeout=30)\n        if p.returncode or len(p.stdout)>1024*1024:raise ValueError(\'Local diagnostic health probe failed\')\n        response=json.loads(p.stdout);r=response[\'result\']\n        if r.get(\'isError\'):raise ValueError(\'Local diagnostic health probe returned error\')\n        return json.loads(r[\'content\'][0][\'text\'])\n    def apple(self,h=None):\n        h=h or self.local_health();l=h.get(\'live\',{});c=h.get(\'settings\',{});r=h.get(\'retention\',{})\n        if h.get(\'recent_status\') is not True or not h.get(\'latest_session\') or l.get(\'micState\')!=\'signal_present\' or l.get(\'suppressed\')!=0 or r.get(\'hold\') is not True or r.get(\'enabled\') is not False:raise ValueError(\'Apple recorder or evidence protection not healthy\')\n        return {\'session\':h[\'latest_session\'],\'version\':l.get(\'recorderVersion\'),\'threshold\':c.get(\'threshold\'),\'gap\':c.get(\'gap\'),\'debug\':c.get(\'debug\')}\n    def preflight(self):\n        old,p,s=self.check(True)\n        if p[\'ProgramArguments\'][1]!=str(self.wrapper) or self.status().get(\'state\')!=\'running\':raise ValueError(\'Verified audio-linked v0.4/v0.5 baseline required\')\n        if p.get(\'KeepAlive\') is not True or p.get(\'RunAtLoad\') is not True:raise ValueError(\'Unexpected LaunchAgent supervision\')\n        if not json.loads(read(self.live/\'config.json\')).get(\'audit\') is True:raise ValueError(\'Independent periodic audits must be enabled\')\n        pre=json.loads(read(self.dev/\'standalone-v05-preflight.json\',128*1024))\n        if pre.get(\'state\')!=\'passed\' or pre.get(\'source_sha256\')!=RC17_CORE_SHA or pre.get(\'model_sha256\')!=MODEL_SHA or sha(read(self.dev/(\'standalone-v05-\'+RC17_CORE_SHA[:16]+\'.py\')))!=RC17_CORE_SHA:raise ValueError(\'RC17 standalone preflight or staged core not verified\')\n        if sha(self.live_code)!=self.live_sha:raise ValueError(\'Standalone live source fingerprint mismatch\')\n        compile(self.live_code,\'standalone_live.py\',\'exec\')\n        # Run the same approved model and capture-helper checks in the exact science interpreter.\n        pcheck=subprocess.run([\'/usr/bin/nice\',\'-n\',\'10\',p[\'ProgramArguments\'][0],\'-B\',\'-\',\'--preflight\'],input=self.live_code,capture_output=True,timeout=180)\n        if pcheck.returncode or len(pcheck.stdout)>128*1024:raise ValueError(\'Live-source offline preflight failed: \'+pcheck.stderr.decode(errors=\'replace\')[-200:])\n        r=json.loads(pcheck.stdout)\n        if r.get(\'state\')!=\'passed\' or r.get(\'model_sha256\')!=MODEL_SHA or r.get(\'checks\',{}).get(\'no_live_capture\') is not True:raise ValueError(\'Live-source offline preflight not verified\')\n        h=self.local_health();a=self.apple(h);w=h.get(\'barkprint\',{}).get(\'v05_shadow\',{})\n        if w.get(\'diagnostics_adapter\')!=\'rc18\' or not w.get(\'fresh_running_report\'):raise ValueError(\'Install RC18 read-only diagnostics before cutover\')\n        if read(self.plist)!=old:raise ValueError(\'LaunchAgent changed during preflight\')\n        return old,p,s,a,r\n    def confirm_audit(self,run):\n        import io,wave\n        root=self.live/\'runs\'/run\n        raw=read(root/\'audits.jsonl\',4*1024**2)\n        rows=[json.loads(x) for x in raw.splitlines() if x.strip()]\n        if not rows:raise ValueError(\'Audit not saved yet\')\n        r=rows[-1];rel=r.get(\'audio\')\n        if not isinstance(rel,str) or not re.fullmatch(r\'audio/\\d{4}-\\d{2}-\\d{2}/audit-\\d+-\\d+\\.wav\',rel):raise ValueError(\'Independent audit unavailable\')\n        path=root/rel\n        if any(x.is_symlink() for x in (root,root/\'audio\',path.parent,path)):raise ValueError(\'Unsafe audit path\')\n        b=read(path,2*1024**2)\n        if sha(b)!=r[\'sha256\']:raise ValueError(\'Audit original PCM hash mismatch\')\n        with wave.open(io.BytesIO(b),\'rb\') as w:\n            if (w.getnchannels(),w.getsampwidth(),w.getframerate(),w.getnframes(),w.getcomptype())!=(1,2,48000,480000,\'NONE\') or len(w.readframes(480000))!=960000:raise ValueError(\'Audit PCM format/duration mismatch\')\n        return {\'sha256\':r[\'sha256\'],\'frames\':480000,\'verified\':True}\n    def verify_independent(self,oldrun,apple,timeout=390):\n        deadline=time.monotonic()+timeout;start=time.monotonic();run=None;last_capture=-1;last_scored=-1;last_progress=start;last_apple=0\n        while time.monotonic()<deadline:\n            now=time.monotonic()\n            try:s=json.loads(read(self.live/\'status.json\'))\n            except (OSError,ValueError):time.sleep(1);continue\n            if s.get(\'run_id\')==oldrun or s.get(\'mode\')!=RC18_MODE:\n                if now-start>50:raise ValueError(\'Standalone did not start\')\n                time.sleep(1);continue\n            if not RUN_RE.fullmatch(s.get(\'run_id\',\'\')):raise ValueError(\'Unexpected new run id\')\n            if run is None:run=s[\'run_id\']\n            if s[\'run_id\']!=run:raise ValueError(\'Standalone restarted during pilot\')\n            if s.get(\'status\')==\'failed\':raise ValueError(\'Standalone reported failed: \'+str(s.get(\'error\',\'\')))\n            if s.get(\'status\')==\'starting\':time.sleep(1);continue\n            if s.get(\'script_sha256\')!=self.live_sha or s.get(\'capture_sha256\')!=CAPTURE_SHA or s.get(\'model_sha256\')!=MODEL_SHA or s.get(\'v04_evaluated\') is not False or s.get(\'suppression\') is not False:raise ValueError(\'Standalone provenance mismatch\')\n            w=json.loads(read(self.live/\'runs\'/run/\'v05-shadow-status.json\'))\n            if s.get(\'pid\')!=self.pid() or w.get(\'pid\')!=s.get(\'pid\') or w.get(\'run_id\')!=run or w.get(\'model_sha256\')!=MODEL_SHA or w.get(\'mode\')!=RC18_MODE or w.get(\'v04_evaluated\') is not False:raise ValueError(\'Standalone process provenance mismatch\')\n            if any(s.get(k,0) for k in (\'sample_discontinuities\',\'invalid_sample_timestamps\',\'clock_discontinuities\',\'audit_audio_missing\',\'audit_errors\',\'candidate_audio_missing_windows\')) or any(w.get(k,0) for k in (\'dropped_blocks\',\'errors\',\'audit_errors\',\'audit_audio_missing\',\'shadow_audio_missing\')):raise ValueError(\'Standalone pilot reported capture, scoring or audio loss\')\n            if not recent(s) or not recent(w):raise ValueError(\'Standalone heartbeat stale\')\n            c=s.get(\'capture_seconds\',0);scored=w.get(\'scored_blocks\',0)\n            if c>last_capture and scored>last_scored:last_capture=c;last_scored=scored;last_progress=now\n            if now-last_progress>25:raise ValueError(\'Standalone capture/scoring stopped advancing\')\n            if now-last_apple>=15:\n                if self.apple()!=apple:raise ValueError(\'Apple session or settings changed during pilot\')\n                last_apple=now\n                self.progress(\'Standalone capture verified for \'+str(round(c))+\' seconds; waiting for complete independent 5-minute audit before committing.\')\n            if c>=300 and s.get(\'audit_files\',0)>0 and w.get(\'state\')==\'running\' and scored>=149 and w.get(\'pending_blocks\',999)<=4:\n                a=self.confirm_audit(run)\n                h=self.local_health()\n                if self.apple(h)!=apple or not h.get(\'barkprint\',{}).get(\'v05_shadow\',{}).get(\'fresh_running_report\'):raise ValueError(\'Final Apple or standalone remote health preflight failed\')\n                return {\'run_id\':run,\'capture_seconds\':c,\'scored_blocks\':scored,\'audit\':a,\'apple\':apple,\'mode\':RC18_MODE,\'v04_evaluated\':False}\n            time.sleep(1)\n        raise ValueError(\'Five-minute independent-audit pilot timed out\')\n    def restore(self,old,backup_sha,oldrun=\'\'):\n        if sha(old)!=backup_sha:raise ValueError(\'Rollback plist hash mismatch\')\n        p=plistlib.loads(old)\n        if p.get(\'Label\')!=LABEL or p.get(\'ProgramArguments\',[None,None])[1]!=str(self.wrapper) or sha(read(self.wrapper))!=self.wrapper_sha:raise ValueError(\'Rollback target mismatch\')\n        actual=read(self.plist)\n        journal=json.loads(read(self.journal,256*1024))\n        if sha(actual) not in (backup_sha,journal.get(\'new_plist_sha256\')):raise ValueError(\'Unexpected LaunchAgent modification; no overwrite attempted\')\n        if actual!=old:\n            self.unload()\n            with self.idle_lock():replace(self.plist,old,self.plist.stat().st_mode&0o777)\n        if not self.registered():\n            with self.idle_lock():pass\n        self.start();return self.verify_path(oldrun,str(self.wrapper))\n    def cutover(self):\n        old,p,s,apple,pre=self.preflight()\n        if self.independent.exists() or self.independent.is_symlink():\n            if sha(read(self.independent))!=self.live_sha:raise ValueError(\'Unknown existing standalone runtime\')\n        else:replace(self.independent,self.live_code)\n        if sha(read(self.independent))!=self.live_sha:raise ValueError(\'Standalone runtime readback failed\')\n        p[\'ProgramArguments\'][1]=str(self.independent);new=plistlib.dumps(p)\n        stamp=dt.datetime.now(dt.timezone.utc).strftime(\'%Y%m%dT%H%M%S%fZ\');backup=self.plist.with_name(self.plist.name+\'.before-standalone-\'+stamp)\n        with backup.open(\'xb\') as f:f.write(old);f.flush();os.fsync(f.fileno())\n        mode=self.plist.stat().st_mode&0o777\n        journal={\'state\':\'prepared\',\'backup\':backup.name,\'backup_sha256\':sha(old),\'new_plist_sha256\':sha(new),\'previous_run\':s[\'run_id\'],\'live_sha256\':self.live_sha,\'apple_before\':apple,\'started\':dt.datetime.now(dt.timezone.utc).isoformat()}\n        self.record(journal)\n        if read(self.plist)!=old:raise ValueError(\'LaunchAgent changed before cutover\')\n        try:\n            self.unload()\n            with self.idle_lock():replace(self.plist,new,mode)\n            journal[\'state\']=\'pilot\';self.record(journal)\n            self.start();result=self.verify_independent(s[\'run_id\'],apple)\n            if read(self.plist)!=new:raise ValueError(\'LaunchAgent changed during pilot\')\n            journal.update(state=\'complete\',result=result,finished=dt.datetime.now(dt.timezone.utc).isoformat());self.record(journal)\n            return journal\n        except Exception as e:\n            journal.update(state=\'rolling_back\',error=str(e)[:500])\n            # Do not let a failed progress journal write prevent recovery.\n            try:self.record(journal)\n            except OSError:pass\n            try:info=self.restore(old,sha(old))\n            except Exception as r:\n                journal.update(state=\'rollback_unverified\',rollback_error=str(r)[:500])\n                try:self.record(journal)\n                except OSError:pass\n                raise RuntimeError(\'Cutover failed; rollback not verified: \'+str(r)[:500]) from e\n            journal.update(state=\'rolled_back\',rollback=info,finished=dt.datetime.now(dt.timezone.utc).isoformat())\n            try:self.record(journal)\n            except OSError:journal[\'journal_write_failed\']=True\n            return journal\n    def rollback(self):\n        journal=json.loads(read(self.journal,256*1024));name=journal.get(\'backup\',\'\')\n        if not RC18_BACKUP_RE.fullmatch(name):raise ValueError(\'Invalid rollback backup identity\')\n        old=read(self.plist.with_name(name));actual=read(self.plist)\n        if sha(old)!=journal.get(\'backup_sha256\') or sha(actual) not in (journal.get(\'new_plist_sha256\'),journal.get(\'backup_sha256\')):raise ValueError(\'Unexpected rollback configuration\')\n        info=self.restore(old,journal[\'backup_sha256\'])\n        journal.update(state=\'rolled_back\',rollback=info,finished=dt.datetime.now(dt.timezone.utc).isoformat());self.record(journal);return journal\n'
RC18_TRANSITION_SHA = '42bc1c0a2428c1a5fc31b2042fb44771698c77acc8520897b86729da0414b457'
RC18_HELPER_OLD = '# RC13 read-only observations; never change capture, retention or evidence.\nimport bisect\nimport collections\nimport datetime as dt\nimport hashlib\nimport json\nimport math\nimport os\nimport re\nimport stat\nimport time\nimport wave\nfrom pathlib import Path\n\nSR_RUN = re.compile(r\'\\d{8}T\\d{6}Z-[0-9a-f]{8}\\Z\')\nSR_MODEL = \'d90fb80faa02dd2321e9ca8d844de4d159679bcc23cda8094608b09abf4391b8\'\nSR_REF = \'a5e4c29be35beee08247ec051439f18cb03f9c0330a5f9a0d1fa893cd4c1dfdc\'\nSR_BASE = \'610ee37caf53e665f7b2b10300b3fbc24a712c65535e40badc8eb8c38c4fc0bb\'\nSR_CUTOFF = 1797483391.114272 # First verified live v0.5 run (2026-12-17 04:56:31 UTC).\nSR_LIMIT = 64*1024**2\n\n\ndef sr_read(root, relative, limit):\n    """Read fixed relative regular file, no symlink path components or hardlinks."""\n    p = Path(root).absolute() / relative\n    if any(x in (\'.\', \'..\') for x in Path(relative).parts) or Path(relative).is_absolute():\n        raise ValueError(\'Unsafe observation path\')\n    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK\n    fd = os.open(p.anchor, flags | os.O_DIRECTORY)\n    try:\n        for part in p.parts[1:-1]:\n            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=fd)\n            os.close(fd); fd = child\n        leaf = os.open(p.name, flags, dir_fd=fd)\n    finally:\n        os.close(fd)\n    with os.fdopen(leaf,\'rb\') as f:\n        st = os.fstat(f.fileno())\n        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > limit:\n            raise ValueError(\'Invalid/oversized observation file\')\n        raw = f.read(limit+1)\n    if len(raw)>limit: raise ValueError(\'Oversized observation file\')\n    return raw\n\n\ndef sr_json(root, relative):\n    d = json.loads(sr_read(root,relative,256*1024))\n    if not isinstance(d,dict): raise ValueError(\'Expected observation object\')\n    return d\n\n\ndef sr_epoch(s):\n    d=dt.datetime.fromisoformat(s.replace(\'Z\',\'+00:00\'))\n    if d.tzinfo is None: raise ValueError(\'Unzoned observation timestamp\')\n    return d.timestamp()\n\n\ndef sr_num(x):\n    if type(x) not in (int,float) or not math.isfinite(x): raise ValueError(\'Invalid observation number\')\n    return float(x)\n\n\ndef sr_pair(base, worker, run):\n    if not SR_RUN.fullmatch(run) or base.get(\'run_id\')!=run or worker.get(\'run_id\')!=run or type(base.get(\'pid\')) is not int or worker.get(\'pid\')!=base[\'pid\'] or base.get(\'script_sha256\')!=SR_BASE or base.get(\'reference_sha256\')!=SR_REF or worker.get(\'model_sha256\')!=SR_MODEL or worker.get(\'reference_sha256\')!=SR_REF or worker.get(\'mode\') not in (\'metadata_only_live_shadow\',\'audio_linked_live_shadow\') or worker.get(\'suppression\') is not False:\n        raise ValueError(\'Shadow provenance mismatch\')\n\n\ndef sr_health(live, now=None):\n    """Same bounded aggregate contract for dashboard and remote read-only diagnostics."""\n    now=time.time() if now is None else now\n    try:\n        b=sr_json(live,\'status.json\');run=b[\'run_id\']\n        if not SR_RUN.fullmatch(run):raise ValueError(\'Invalid run ID\')\n        w=sr_json(live,\'runs/\'+run+\'/v05-shadow-status.json\');sr_pair(b,w,run)\n        age=now-sr_epoch(w[\'updated_utc\']);last=now-sr_epoch(w[\'last_scored_utc\']) if w.get(\'last_scored_utc\') else None\n        base_age=now-sr_epoch(b[\'updated_utc\']);packet=now-sr_epoch(b[\'last_packet_utc\'])\n        out={k:w.get(k) for k in (\'run_id\',\'pid\',\'model_sha256\',\'mode\',\'state\',\'scored_blocks\',\'submitted_blocks\',\'dropped_blocks\',\'pending_blocks\',\'errors\',\'v05_only_strong_windows\',\'v04_only_strong_windows\',\'both_strong_windows\',\'max_processing_seconds\',\'shadow_audio_saved\',\'shadow_audio_missing\',\'shadow_audio_bytes\',\'shadow_audio_budget_bytes\',\'last_scored_utc\')}\n        out.update(heartbeat_age_seconds=round(age,2),last_scored_age_seconds=round(last,2) if last is not None else None,fresh_running_report=(w[\'state\']==\'running\' and b[\'status\']==\'running\' and all(-2<=v<=30 for v in (age,base_age,packet)) and last is not None and -2<=last<=30),suppression=False,identity_validated=False)\n        return out\n    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError) as e:\n        return {\'state\':\'unavailable\',\'fresh_running_report\':False,\'error\':type(e).__name__}\n\n'
RC18_COMBINED = "def _combined_health():\n    result = health()\n    standalone = sr18_base(Path.home() / 'BarkPrint-Live')\n    result['barkprint'] = standalone if standalone is not None else _bp_health()\n    result['barkprint']['v05_shadow'] = sr_health(Path.home() / 'BarkPrint-Live')\n    return result\n"
RC18_READBACK = "# BEGIN target-dog readback v2 (RC17 read-only)\n# Fixed sources only. Never modify the review store or reveal reserved blind predictions.\nV_READBACK_START = 1797439317.274628\nV_READBACK_LABELS = ('T', 'O', 'N', 'U')\nV_READBACK_KEYS = ('id', 'sha256', 'start', 'end', 'label', 'notes', 'origin', 'saved_utc', 'source', 'category', 'strong_windows', 'disjoint_windows', 'original_overlap', 'live_overlap')\nV_READBACK_MODE = ('balanced','priority','disagreement','audit','independent','suggested','unspecified')\nV_READBACK_SOURCES = {'original':('original',),'audit':('audit',),'live':('possible','single','repeated'),'shadow':('shadow',)}\nV_READBACK_REASONS = ('','other_dog','aircraft','vehicles','wind','leaves','water','birds','rooster','machinery','other')\nV_READBACK_MODEL_RE = re.compile(r'0\\.5-dev1-\\d{8}T\\d{6}Z\\Z')\nV_READBACK_EVAL_RE = re.compile(r'evaluation-dev1-\\d{8}T\\d{6}Z\\Z')\n\n\ndef v2_review_row(key, r):\n    if not isinstance(r, dict) or not all(k in r for k in V_READBACK_KEYS):\n        raise ValueError('Invalid row')\n    cid, digest = r['id'], r['sha256']\n    if not isinstance(cid, str) or len(cid)>250 or not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest) or key!=cid+'|'+digest:\n        raise ValueError('Invalid recording identity')\n    if r['label'] not in V_READBACK_LABELS or r['category'] not in V_READBACK_SOURCES.get(r['source'],()):\n        raise ValueError('Invalid classification')\n    orig = r['source']=='original'\n    pattern = r'[0-9a-fA-F-]{36}/bark-[0-9a-fA-F-]{36}\\.wav' if orig else r'\\d{8}T\\d{6}Z-[0-9a-f]{8}/shadow-audio/\\d{4}-\\d{2}-\\d{2}/shadow-\\d+-\\d+\\.wav' if r['source']=='shadow' else r'\\d{8}T\\d{6}Z-[0-9a-f]{8}/audio/\\d{4}-\\d{2}-\\d{2}/(?:candidate|audit)-[0-9-]+\\.wav'\n    if not re.fullmatch(pattern,cid):raise ValueError('Invalid recording path')\n    if not all(type(r[k]) in (int,float) and math.isfinite(r[k]) for k in ('start','end')) or not 0<r['end']-r['start']<=600:\n        raise ValueError('Invalid recording times')\n    if r['origin'] not in ('dashboard','BarkPrint-validation-results.json','BarkPrint-validation-batch2-results.json') or not isinstance(r['notes'],str) or len(r['notes'])>1000 or not isinstance(r['saved_utc'],str) or len(r['saved_utc'])>64:\n        raise ValueError('Invalid review metadata')\n    if not all(type(r[k]) is int and 0<=r[k]<=10000 for k in ('strong_windows','disjoint_windows')) or not all(type(r[k]) is bool for k in ('original_overlap','live_overlap')):\n        raise ValueError('Invalid match metadata')\n    p=r.get('provenance',{})\n    if not isinstance(p,dict):raise ValueError('Invalid provenance')\n    mode=p.get('queue_mode','unspecified')\n    if mode not in V_READBACK_MODE:raise ValueError('Invalid queue mode')\n    decision,reason=None,None\n    if mode=='suggested':\n        decision,reason=p.get('suggested_decision'),p.get('suggested_reason')\n        if decision not in ('yes','no','unsure') or reason not in V_READBACK_REASONS or (decision!='no' and reason):raise ValueError('Invalid saved suggestion')\n    row={k:r[k] for k in V_READBACK_KEYS}\n    row.update(queue_mode=mode,suggested_decision=decision,suggested_reason=reason)\n    return row\n\n\ndef target_validation(offset=0, limit=25):\n    if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=50:\n        raise ValueError('Invalid pagination')\n    try:\n        root=Path.home()/'BarkMonitor'\n        raw=sr_read(root,'target-dog-validation-v1.json',32*1024**2)\n        d=json.loads(raw)\n        if not isinstance(d,dict) or d.get('schema')!=1 or not isinstance(d.get('reviews'),dict) or not isinstance(d.get('history'),list):raise ValueError('Invalid store')\n        counts=dict.fromkeys(V_READBACK_LABELS,0);groups={};cohorts={'development':{},'dashboard':{},'independent':{}}\n        decisions=dict.fromkeys(('yes','no','unsure'),0);reasons={};modes={};rows=[];invalid=0\n        for key,r in d['reviews'].items():\n            try:row=v2_review_row(key,r)\n            except (ValueError,TypeError,KeyError,OverflowError):invalid+=1;continue\n            label,category,mode=row['label'],row['category'],row['queue_mode']\n            cohort='independent' if mode=='independent' else 'dashboard' if row['origin']=='dashboard' and row['start']>=V_READBACK_START and mode not in ('priority','disagreement','suggested') else 'development'\n            counts[label]+=1\n            groups.setdefault(category,dict.fromkeys(V_READBACK_LABELS,0))[label]+=1\n            cohorts[cohort].setdefault(category,dict.fromkeys(V_READBACK_LABELS,0))[label]+=1\n            modes.setdefault(mode,dict.fromkeys(V_READBACK_LABELS,0))[label]+=1\n            if mode=='suggested':\n                decisions[row['suggested_decision']]+=1\n                if row['suggested_decision']=='no':\n                    reason=row['suggested_reason'] or 'unspecified';reasons[reason]=reasons.get(reason,0)+1\n            rows.append(row)\n        rows.sort(key=lambda r:(r['saved_utc'],r['id'],r['sha256']),reverse=True)\n        return {'status':'partial' if invalid else 'available','adapter':'rc17-v2','complete':not invalid,'snapshot_sha256':hashlib.sha256(raw).hexdigest(),'total':len(rows),'stored_total':len(d['reviews']),'invalid_rows':invalid,'history_count':len(d['history']),'counts':counts,'groups':groups,'cohorts':cohorts,'queue_modes':modes,'suggested_decisions':decisions,'suggested_rejection_reasons':reasons,'fresh_start_epoch':V_READBACK_START,'offset':offset,'next_offset':offset+limit if offset+limit<len(rows) else None,'reviews':rows[offset:offset+limit],'note':'Human-reviewed labels only. Model-selected development answers are not independent accuracy. No unreviewed blind predictions; no writes.'}\n    except FileNotFoundError:\n        return {'status':'not_initialized','adapter':'rc17-v2','complete':False,'reviews':[]}\n    except (OSError,ValueError,TypeError,KeyError,OverflowError) as e:\n        return {'status':'unavailable','adapter':'rc17-v2','complete':False,'error_type':type(e).__name__,'reviews':[],'note':'Fixed validation snapshot could not be read; no data changed.'}\n\n\ndef v2_report_fields(row, keys):\n    return {k:row[k] for k in keys if k in row}\n\n\ndef v2_run_inventory(offset=0, limit=20):\n    if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=50:raise ValueError('Invalid run pagination')\n    root=Path.home()/'BarkPrint-Live';runs=root/'runs'\n    try:\n        if root.is_symlink() or runs.is_symlink() or not runs.is_dir():raise ValueError('Unsafe run inventory')\n        ids=sorted((d.name for d in runs.iterdir() if SR_RUN.fullmatch(d.name) and d.is_dir() and not d.is_symlink()),reverse=True)\n        keys=('run_id','version','mode','status','started_utc','updated_utc','last_packet_utc','reference_sha256','capture_sha256','script_sha256','capture_seconds','elapsed_seconds','scored_blocks','strong_windows','possible_windows','candidate_audio_files','candidate_audio_missing_windows','audit_files','audit_audio_missing','sample_discontinuities','invalid_sample_timestamps','clock_discontinuities','max_callback_clock_delta_seconds','max_processing_seconds','disk_free_bytes','utc_day_audio_bytes','audio_budget_bytes','minimum_free_bytes')\n        worker_keys=('run_id','model_sha256','mode','state','scored_blocks','submitted_blocks','dropped_blocks','errors','v05_strong_windows','v04_evaluated','v05_candidate_audio_missing_windows','audit_submitted','audit_files','audit_audio_missing','audit_pending','audit_errors','v05_only_strong_windows','v04_only_strong_windows','both_strong_windows','shadow_audio_saved','shadow_audio_missing','shadow_audio_bytes','last_scored_utc','max_processing_seconds','suppression','identity_validated')\n        rows=[];errors=[]\n        for run in ids[offset:offset+limit]:\n            try:\n                r=sr_json(runs,run+'/report.json')\n                if r.get('run_id')!=run:raise ValueError('Run mismatch')\n                row=v2_report_fields(r,keys)\n                try:\n                    w=sr_json(runs,run+'/v05-shadow-status.json');sr_pair(r,w,run);row['v05_shadow']=v2_report_fields(w,worker_keys)\n                except FileNotFoundError:pass\n                except (OSError,ValueError,KeyError,TypeError) as e:row['shadow_error']=type(e).__name__\n                rows.append(row)\n            except (OSError,ValueError,KeyError,TypeError) as e:errors.append({'run_id':run,'error':type(e).__name__})\n        return {'state':'available' if not errors else 'partial','total':len(ids),'offset':offset,'next_offset':offset+limit if offset+limit<len(ids) else None,'runs':rows,'errors':errors,'note':'Historical self-reported capture counters; no individual blind predictions.'}\n    except (OSError,ValueError,KeyError,TypeError) as e:return {'state':'unavailable','error_type':type(e).__name__,'runs':[]}\n\ndef v2_reviewed_audio(id, sha256, offset=0, size=24576):\n    import base64,io,wave\n    if not isinstance(id,str) or not isinstance(sha256,str) or not re.fullmatch('[0-9a-f]{64}',sha256) or type(offset) is not int or offset<0 or type(size) is not int or not 1<=size<=24576:raise ValueError('Invalid reviewed audio request')\n    d=json.loads(sr_read(Path.home()/'BarkMonitor','target-dog-validation-v1.json',32*1024**2))\n    if d.get('schema')!=1 or not isinstance(d.get('reviews'),dict):raise ValueError('Invalid review store')\n    key=id+'|'+sha256\n    r=v2_review_row(key,d['reviews'].get(key))\n    if r['source']=='original':raise ValueError('Use existing original recording audio tool')\n    # Only existing human-reviewed, hash-identified BarkPrint recordings. No\n    # arbitrary pathname, unreviewed audit, or detector-prediction readout.\n    raw=sr_read(Path.home()/'BarkPrint-Live'/'runs',id,64*1024**2)\n    if hashlib.sha256(raw).hexdigest()!=sha256:raise ValueError('Original audio SHA256 mismatch')\n    with wave.open(io.BytesIO(raw),'rb') as w:\n        if (w.getnchannels(),w.getsampwidth(),w.getframerate(),w.getcomptype())!=(1,2,48000,'NONE') or abs(w.getnframes()/48000-(r['end']-r['start']))>.02:raise ValueError('Invalid PCM coverage')\n    if offset>len(raw):raise ValueError('Offset beyond audio')\n    chunk=raw[offset:offset+size]\n    return {'id':id,'sha256':sha256,'total_bytes':len(raw),'offset':offset,'next_offset':offset+len(chunk) if offset+len(chunk)<len(raw) else None,'chunk_sha256':hashlib.sha256(chunk).hexdigest(),'encoding':'base64','data':base64.b64encode(chunk).decode('ascii'),'audio_unchanged':True}\n\ndef v2_development():\n    # No arbitrary file paths, no manifest row-level training examples or blind scores.\n    root=Path.home()/'BarkPrint-Development'\n    out={'adapter':'rc17-v2','models':[],'evaluation':None,'job':None,'standalone_preflight':None,'standalone_transition':None,'errors':[]}\n    try:\n        if root.is_symlink() or not root.is_dir():return dict(out,state='not_initialized')\n        names=sorted((p.name for p in root.iterdir() if V_READBACK_MODEL_RE.fullmatch(p.name) or V_READBACK_EVAL_RE.fullmatch(p.name)),reverse=True)\n        for name in names:\n            if V_READBACK_MODEL_RE.fullmatch(name) and len(out['models'])<30:\n                try:\n                    r=json.loads(sr_read(root,name+'/report.json',2*1024**2))\n                    if not isinstance(r,dict) or r.get('version')!='0.5-dev1' or r.get('mode')!='offline_development_only':raise ValueError('Unexpected model report')\n                    m=v2_report_fields(r,('review_total','verified_clips','marked_target_events','selected_windows','training_groups','other_dog_discrimination_available','exploratory_day_holdout','model_created','model_sha256','review_snapshot_sha256'))\n                    m.update(id=name,verified=False,production_ready=False)\n                    if m.get('model_created') is True:\n                        m['verified']=hashlib.sha256(sr_read(root,name+'/prototype.npz',32*1024**2)).hexdigest()==m.get('model_sha256')\n                    out['models'].append(m)\n                except (OSError,ValueError,KeyError,TypeError) as e:out['errors'].append({'component':'model','id':name,'error':type(e).__name__})\n            elif V_READBACK_EVAL_RE.fullmatch(name) and out['evaluation'] is None:\n                try:\n                    r=sr_json(root,name+'/report.json')\n                    if r.get('mode')!='frozen_post_training_replay':raise ValueError('Unexpected evaluation report')\n                    out['evaluation']=v2_report_fields(r,('mode','candidate','model_sha256','reference_sha256','training_manifest_sha256','review_snapshot_sha256','cutoff_utc','counts','reviewed_snapshot_total','selected_clips','evaluated_clips','complete_for_selection','selection_policy','excluded','failed_clips','inventory_errors','production_ready','limitations'))\n                    out['evaluation']['report_id']=name\n                except (OSError,ValueError,KeyError,TypeError) as e:out['errors'].append({'component':'evaluation','id':name,'error':type(e).__name__})\n        try:\n            out['job']=v2_report_fields(sr_json(root,'browser-training.json'),('state','operation','started','finished','message','sha256'))\n        except FileNotFoundError:pass\n        except (OSError,ValueError,KeyError,TypeError) as e:out['errors'].append({'component':'job','error':type(e).__name__})\n        try:\n            out['standalone_preflight']=v2_report_fields(sr_json(root,'standalone-v05-preflight.json'),('state','source_sha256','model_sha256','tests','checks','started','finished','note'))\n        except FileNotFoundError:pass\n        except (OSError,ValueError,KeyError,TypeError) as e:out['errors'].append({'component':'standalone_preflight','error':type(e).__name__})\n        try:\n            out['standalone_transition']=v2_report_fields(sr_json(root,'standalone-v05-transition.json'),('state','previous_run','live_sha256','started','finished','result','error','rollback_error'))\n        except FileNotFoundError:pass\n        except (OSError,ValueError,KeyError,TypeError) as e:out['errors'].append({'component':'standalone_transition','error':type(e).__name__})\n    except (OSError,ValueError,TypeError) as e:out['errors'].append({'component':'inventory','error':type(e).__name__})\n    out['errors']=out['errors'][:25];out['state']='available' if not out['errors'] else 'partial'\n    return out\n\n\n_previous_training = TOOLS['get_training_progress'][2]\ndef _training_with_target_validation():\n    r = _previous_training()\n    r['target_dog_validation'] = target_validation()\n    r['barkprint_development'] = v2_development()\n    r['barkprint_capture_history'] = v2_run_inventory(limit=10)\n    return r\nTOOLS['get_training_progress'] = (TOOLS['get_training_progress'][0], EMPTY, _training_with_target_validation)\nTOOLS['list_target_dog_reviews'] = ('Read saved human target-dog classifications; no audio or writes.', {'type':'object','properties':{'offset':{'type':'integer','minimum':0},'limit':{'type':'integer','minimum':1,'maximum':50}},'additionalProperties':False}, target_validation)\nTOOLS['list_barkprint_runs'] = ('Read paginated BarkPrint capture-run aggregate reports, without blind predictions.', {'type':'object','properties':{'offset':{'type':'integer','minimum':0},'limit':{'type':'integer','minimum':1,'maximum':50}},'additionalProperties':False}, v2_run_inventory)\nTOOLS['get_barkprint_reviewed_audio'] = ('Read a bounded checksummed original WAV byte range for an already human-reviewed BarkPrint recording, no writes.', {'type':'object','properties':{'id':{'type':'string'},'sha256':{'type':'string'},'offset':{'type':'integer','minimum':0},'size':{'type':'integer','minimum':1,'maximum':24576}},'required':['id','sha256'],'additionalProperties':False}, v2_reviewed_audio)\n# END target-dog readback v2"

RC20_READBACK_APPEND = "\n# RC20 fixed aggregate historical and excerpt-review readback.\n# No per-record predictions, raw audio, arbitrary path or blind outcomes.\nRC20_HISTORY_FILE='historical-v1-report.json'\nRC20_ACTIVE_FILE='historical-active-labels-v1.json'\nRC20_ALGORITHM='v05-historical-v1'\nRC20_COUNTS=('T','O','N','U')\n\ndef rc20_fields(d,keys):\n    return {k:d[k] for k in keys if k in d}\n\ndef rc20_aggregate(home):\n    root=Path(home)/'BarkPrint-Development'\n    out={'adapter':'rc20','historical':{'state':'not_started'},'active_learning':{'counts':dict.fromkeys(RC20_COUNTS,0),'total':0},'errors':[]}\n    try:\n        raw=sr_read(root,RC20_HISTORY_FILE,256*1024);d=json.loads(raw)\n        if d.get('model_sha256')!=SR_MODEL or d.get('algorithm')!=RC20_ALGORITHM or d.get('state') not in ('running','completed','failed') or d.get('identity_validated') is not False or d.get('official_statistics_changed') is not False:raise ValueError('Unexpected historical provenance')\n        h=rc20_fields(d,('state','algorithm','model_sha256','started','finished','inventory_count','eligible','completed','reserved_overlap_excluded','withheld_originals','reused_scores','distinct_hashes','failed','counts','sources','window_categories','human_review_counts','indexed_audio_union_seconds','available_audio_union_seconds','scored_audio_union_seconds','bark_like_union_seconds','unscored_verified_seconds','daily_utc','daily_dates_omitted','identity_validated','official_statistics_changed'))\n        # Validate fixed scalar/map types before exposing aggregate only.\n        for k in ('inventory_count','eligible','completed','reserved_overlap_excluded','withheld_originals','reused_scores','distinct_hashes','failed','daily_dates_omitted'):\n            if k in h and (type(h[k]) is not int or h[k]<0):raise ValueError('Invalid historical count')\n        if h.get('completed',0)>h.get('eligible',0):raise ValueError('Invalid completed count')\n        allowed={'counts':('recordings','errors','processed','other_reference_available','unscorable'),'sources':('original','live','audit','shadow'),'window_categories':('target_like','other_like','bark_identity_uncertain','uncertain','noise_like'),'human_review_counts':RC20_COUNTS}\n        for k,keys in allowed.items():\n            if k in h:\n                v=h[k]\n                if not isinstance(v,dict) or any(a not in keys or type(b) is not int or b<0 for a,b in v.items()):raise ValueError('Invalid aggregate map')\n        for k in ('indexed_audio_union_seconds','available_audio_union_seconds','scored_audio_union_seconds','bark_like_union_seconds','unscored_verified_seconds'):\n            if k in h and (type(h[k]) not in (int,float) or not math.isfinite(h[k]) or h[k]<0):raise ValueError('Invalid duration')\n        if 'daily_utc' in h:\n            days=h['daily_utc']\n            keys={'date_utc','verified_audio_seconds','scored_audio_seconds','target_like_seconds','other_like_seconds','bark_identity_uncertain_seconds','noise_like_seconds','uncertain_seconds','bark_like_seconds'}\n            if not isinstance(days,list) or len(days)>366:raise ValueError('Invalid daily aggregates')\n            for day in days:\n                if not isinstance(day,dict) or set(day)-keys or not re.fullmatch(r'\\d{4}-\\d{2}-\\d{2}',day.get('date_utc','')) or any(type(v) not in (int,float) or not math.isfinite(v) or v<0 for k,v in day.items() if k!='date_utc'):raise ValueError('Invalid daily duration')\n        h['inventory_warning_count']=len(d.get('inventory_warnings',[]));h['snapshot_sha256']=hashlib.sha256(raw).hexdigest()\n        out['historical']=h\n    except FileNotFoundError:pass\n    except (OSError,ValueError,KeyError,TypeError,OverflowError) as e:out['errors'].append({'component':'historical','error':type(e).__name__});out['historical']={'state':'unavailable'}\n    try:\n        raw=sr_read(root,RC20_ACTIVE_FILE,16*1024**2);d=json.loads(raw)\n        if d.get('schema')!=1 or not isinstance(d.get('labels'),dict):raise ValueError('Invalid active labels')\n        counts=dict.fromkeys(RC20_COUNTS,0)\n        for r in d['labels'].values():\n            if r.get('label') not in counts or r.get('model_sha256')!=SR_MODEL:raise ValueError('Invalid active label')\n            counts[r['label']]+=1\n        out['active_learning']={'counts':counts,'total':sum(counts.values()),'snapshot_sha256':hashlib.sha256(raw).hexdigest(),'scope':'excerpt_only_development'}\n    except FileNotFoundError:pass\n    except (OSError,ValueError,KeyError,TypeError) as e:out['errors'].append({'component':'active_learning','error':type(e).__name__})\n    return out\n\n_rc20_previous_training = TOOLS['get_training_progress'][2]\ndef _rc20_training():\n    r=_rc20_previous_training()\n    r['barkprint_development']['historical_replay']=rc20_aggregate(Path.home())\n    return r\nTOOLS['get_training_progress']=(TOOLS['get_training_progress'][0],EMPTY,_rc20_training)\n"

RC21_READBACK_APPEND="\n# RC21 candidate aggregate readback; only bounded aggregate fields.\ndef rc21_candidate(home):\n    try:\n        raw=sr_read(Path(home)/'BarkPrint-Development','rc21-candidate-report.json',256*1024)\n        d=json.loads(raw)\n        if d.get('algorithm')!='v05-rc21-sensitivity-v1' or d.get('baseline_sha256')!=SR_MODEL or d.get('state') not in ('running','completed','failed') or any(d.get(k) is not False for k in ('production_ready','official_statistics_changed','identity_validated')):raise ValueError('Invalid candidate provenance')\n        out={k:d[k] for k in ('algorithm','state','baseline_sha256','production_ready','official_statistics_changed','identity_validated')}\n        for k in ('review_total','active_total','eligible','completed','holdout_selected'):\n            if k in d:\n                if type(d[k]) is not int or d[k]<0:raise ValueError('Invalid count')\n                out[k]=d[k]\n        for k in ('candidate_sha256','review_snapshot_sha256','active_snapshot_sha256'):\n            if k in d:\n                if not re.fullmatch(r'[a-f0-9]{64}',d[k]):raise ValueError('Invalid fingerprint')\n                out[k]=d[k]\n        for k in ('training_groups','training_clips','skipped','baseline_missed_targets'):\n            if k in d:\n                if not isinstance(d[k],dict) or len(d[k])>20 or any(not re.fullmatch(r'[a-zA-Z_]{1,50}',x) or type(y) is not int or y<0 for x,y in d[k].items()):raise ValueError('Invalid counts')\n                out[k]=d[k]\n        def metrics(g,comparison=True):\n            if not isinstance(g,dict) or set(g)-{'T','N','O'}:raise ValueError('Invalid metric labels')\n            for v in g.values():\n                if set(v)!=({'clips','baseline_strong','candidate_strong'} if comparison else {'clips','baseline_strong'}) or any(type(n) is not int or n<0 for n in v.values()) or max(v['baseline_strong'],v.get('candidate_strong',0))>v['clips']:raise ValueError('Invalid metrics')\n            return g\n        if 'holdout' in d:out['holdout']=metrics(d['holdout'])\n        if 'baseline_review_agreement' in d:\n            g=d['baseline_review_agreement']\n            if set(g)-{'whole_clip','excerpt'}:raise ValueError('Invalid scope')\n            out['baseline_review_agreement']={k:metrics(v,False) for k,v in g.items()}\n        if d.get('state')=='completed':\n            ident=d['candidate_id']\n            if not re.fullmatch(r'rc21-candidate-\\d{8}T\\d{6}Z-[a-f0-9]{8}',ident):raise ValueError('Invalid candidate ID')\n            try:model=sr_read(Path(home)/'BarkPrint-Development',ident+'/prototype.npz',32*1024**2)\n            except FileNotFoundError:raise ValueError('Missing candidate')\n            if hashlib.sha256(model).hexdigest()!=d['candidate_sha256']:raise ValueError('Invalid candidate hash')\n            out['candidate_id']=ident;out['threshold']=.15\n        return out\n    except FileNotFoundError:return {'state':'not_started'}\n    except (OSError,ValueError,TypeError,KeyError,AttributeError):return {'state':'unavailable'}\n\n_rc21_previous_training=TOOLS['get_training_progress'][2]\ndef _rc21_training():\n    result=_rc21_previous_training()\n    result['barkprint_development']['rc21_candidate']=rc21_candidate(Path.home())\n    return result\nTOOLS['get_training_progress']=(TOOLS['get_training_progress'][0],EMPTY,_rc21_training)\n"

RC22_READBACK_APPEND="\n# RC22 sensitivity aggregate readback; only bounded aggregate fields.\ndef rc22_sensitivity(home):\n    try:\n        raw=sr_read(Path(home)/'BarkPrint-Development','rc22-sensitivity-report.json',256*1024)\n        d=json.loads(raw)\n        if d.get('algorithm')!='v05-rc22-threshold-v1' or d.get('baseline_sha256')!=SR_MODEL or d.get('state') not in ('running','completed','failed') or any(d.get(k) is not False for k in ('production_ready','official_statistics_changed','identity_validated')):raise ValueError('Invalid candidate provenance')\n        out={k:d[k] for k in ('algorithm','state','baseline_sha256','production_ready','official_statistics_changed','identity_validated')}\n        for k in ('review_total','active_total','eligible','completed','holdout_selected','calibration_selected'):\n            if k in d:\n                if type(d[k]) is not int or d[k]<0:raise ValueError('Invalid count')\n                out[k]=d[k]\n        for k in ('candidate_sha256','review_snapshot_sha256','active_snapshot_sha256'):\n            if k in d:\n                if not re.fullmatch(r'[a-f0-9]{64}',d[k]):raise ValueError('Invalid fingerprint')\n                out[k]=d[k]\n        for k in ('training_groups','training_clips','skipped','baseline_missed_targets','calibration_groups','recheck_groups'):\n            if k in d:\n                if not isinstance(d[k],dict) or len(d[k])>20 or any(not re.fullmatch(r'[a-zA-Z_]{1,50}',x) or type(y) is not int or y<0 for x,y in d[k].items()):raise ValueError('Invalid counts')\n                out[k]=d[k]\n        def metrics(g,comparison=True):\n            if not isinstance(g,dict) or set(g)-{'T','N','O'}:raise ValueError('Invalid metric labels')\n            for v in g.values():\n                if set(v)!=({'clips','baseline_strong','candidate_strong'} if comparison else {'clips','baseline_strong'}) or any(type(n) is not int or n<0 for n in v.values()) or max(v['baseline_strong'],v.get('candidate_strong',0))>v['clips']:raise ValueError('Invalid metrics')\n            return g\n        if 'holdout' in d:out['holdout']=metrics(d['holdout'])\n        if 'baseline_review_agreement' in d:\n            g=d['baseline_review_agreement']\n            if set(g)-{'whole_clip','excerpt'}:raise ValueError('Invalid scope')\n            out['baseline_review_agreement']={k:metrics(v,False) for k,v in g.items()}\n        def point(v,selection=False):\n            expected={'model','threshold','targets','detected','noise','false_positives'}|({'reason'} if selection else set())\n            if not isinstance(v,dict) or set(v)!=expected or v['model'] not in ('baseline','candidate') or type(v['threshold']) not in (int,float) or v['threshold'] not in (0,.025,.05,.075,.1,.12,.15,.18,.2):raise ValueError('Invalid threshold point')\n            if any(type(v[k]) is not int or v[k]<0 for k in ('targets','detected','noise','false_positives')) or v['detected']>v['targets'] or v['false_positives']>v['noise']:raise ValueError('Invalid threshold counts')\n            if selection and v['reason'] not in ('insufficient_calibration_support','calibration_only_no_added_false_positives'):raise ValueError('Invalid selection rule')\n            return v\n        if 'calibration_curve' in d:\n            if not isinstance(d['calibration_curve'],list) or len(d['calibration_curve'])!=18:raise ValueError('Invalid calibration curve')\n            points=[point(v) for v in d['calibration_curve']]\n            if len({(v['model'],v['threshold']) for v in points})!=18 or len({(v['targets'],v['noise']) for v in points})!=1:raise ValueError('Inconsistent curve')\n            out['calibration_curve']=points\n        for k in ('selection','recheck_baseline','recheck_selected'):\n            if k in d:out[k]=point(d[k],k=='selection')\n        if d.get('state')=='completed':\n            if d.get('prospective_validation_required') is not True:raise ValueError('Missing prospective validation requirement')\n            out['prospective_validation_required']=True\n            ident=d['candidate_id']\n            if not re.fullmatch(r'rc22-candidate-\\d{8}T\\d{6}Z-[a-f0-9]{8}',ident):raise ValueError('Invalid candidate ID')\n            try:model=sr_read(Path(home)/'BarkPrint-Development',ident+'/prototype.npz',32*1024**2)\n            except FileNotFoundError:raise ValueError('Missing candidate')\n            if hashlib.sha256(model).hexdigest()!=d['candidate_sha256']:raise ValueError('Invalid candidate hash')\n            out['candidate_id']=ident;out['reference_threshold']=.15\n        return out\n    except FileNotFoundError:return {'state':'not_started'}\n    except (OSError,ValueError,TypeError,KeyError,AttributeError):return {'state':'unavailable'}\n\n_rc22_previous_training=TOOLS['get_training_progress'][2]\ndef _rc22_training():\n    result=_rc22_previous_training()\n    result['barkprint_development']['rc22_sensitivity']=rc22_sensitivity(Path.home())\n    return result\nTOOLS['get_training_progress']=(TOOLS['get_training_progress'][0],EMPTY,_rc22_training)\n"

RC23_READBACK_APPEND="\n# RC23 cross-validation bounded aggregate readback.\ndef rc23_crossval(home):\n    try:\n        raw=sr_read(Path(home)/'BarkPrint-Development','rc23-cross-validation-report.json',256*1024)\n        d=json.loads(raw)\n        if d.get('algorithm')!='v05-rc23-groupcv-v1' or d.get('baseline_sha256')!=SR_MODEL or d.get('state') not in ('running','completed','failed') or any(d.get(k) is not False for k in ('production_ready','official_statistics_changed','identity_validated')):raise ValueError('Invalid CV provenance')\n        out={k:d[k] for k in ('algorithm','state','baseline_sha256','production_ready','official_statistics_changed','identity_validated')}\n        for k in ('review_total','active_total','eligible','completed','holdout_selected','development_entries','recheck_entries','development_groups','pre_freeze_development_eval','folds_completed'):\n            if k in d:\n                if type(d[k]) is not int or d[k]<0:raise ValueError('Invalid count')\n                out[k]=d[k]\n        for k in ('candidate_sha256','review_snapshot_sha256','active_snapshot_sha256'):\n            if k in d:\n                if not re.fullmatch(r'[a-f0-9]{64}',d[k]):raise ValueError('Invalid fingerprint')\n                out[k]=d[k]\n        for k in ('training_groups','skipped','cv_groups'):\n            if k in d:\n                if not isinstance(d[k],dict) or len(d[k])>20 or any(not re.fullmatch(r'[a-zA-Z_]{1,50}',x) or type(y) is not int or y<0 for x,y in d[k].items()):raise ValueError('Invalid counts')\n                out[k]=d[k]\n        def point(v,selection=False):\n            expected={'model','threshold','targets','detected','noise','false_positives'}|({'reason'} if selection else set())\n            if not isinstance(v,dict) or set(v)!=expected or v['model'] not in ('baseline','candidate') or type(v['threshold']) not in (int,float) or v['threshold'] not in (0,.025,.05,.075,.1,.12,.15,.18,.2):raise ValueError('Invalid CV point')\n            if any(type(v[k]) is not int or v[k]<0 for k in ('targets','detected','noise','false_positives')) or v['detected']>v['targets'] or v['false_positives']>v['noise']:raise ValueError('Invalid CV counts')\n            if selection and v['reason'] not in ('insufficient_crossval_support','crossval_no_scope_regression'):raise ValueError('Invalid selection rule')\n            return v\n        if 'curves' in d:\n            if set(d['curves'])!={'combined','whole_clip','excerpt'}:raise ValueError('Invalid CV scope')\n            out['curves']={}\n            for k,rows in d['curves'].items():\n                if not isinstance(rows,list) or len(rows)!=18:raise ValueError('Invalid CV curve')\n                p=[point(v) for v in rows]\n                if len({(v['model'],v['threshold']) for v in p})!=18 or len({(v['targets'],v['noise']) for v in p})!=1:raise ValueError('Inconsistent curve')\n                out['curves'][k]=p\n        if 'fold_summary' in d:\n            fs=d['fold_summary']\n            if not isinstance(fs,list) or len(fs)!=5 or any(set(x)!={'fold','train_groups','test_groups','targets','noise'} or any(type(v) is not int or v<0 for v in x.values()) for x in fs) or {x['fold'] for x in fs}!=set(range(1,6)):raise ValueError('Invalid fold summary')\n            out['fold_summary']=fs\n        for k in ('selection','recheck_baseline','recheck_selected'):\n            if k in d:out[k]=point(d[k],k=='selection')\n        if d.get('state')=='completed':\n            if d.get('prospective_validation_required') is not True:raise ValueError('Missing prospective requirement')\n            out['prospective_validation_required']=True\n            ident=d['candidate_id']\n            if not re.fullmatch(r'rc23-candidate-\\d{8}T\\d{6}Z-[a-f0-9]{8}',ident):raise ValueError('Invalid candidate ID')\n            try:model=sr_read(Path(home)/'BarkPrint-Development',ident+'/prototype.npz',32*1024**2)\n            except FileNotFoundError:raise ValueError('Missing candidate')\n            if hashlib.sha256(model).hexdigest()!=d['candidate_sha256']:raise ValueError('Invalid candidate hash')\n            out['candidate_id']=ident\n        return out\n    except FileNotFoundError:return {'state':'not_started'}\n    except (OSError,ValueError,TypeError,KeyError,AttributeError):return {'state':'unavailable'}\n\n_rc23_previous_training=TOOLS['get_training_progress'][2]\ndef _rc23_training():\n    result=_rc23_previous_training()\n    result['barkprint_development']['rc23_crossval']=rc23_crossval(Path.home())\n    return result\nTOOLS['get_training_progress']=(TOOLS['get_training_progress'][0],EMPTY,_rc23_training)\n"

RC24_READBACK_APPEND="\n# RC24 comparative replay aggregate readback.\ndef rc24_compare(home):\n    try:\n        raw=sr_read(Path(home)/'BarkPrint-Development','rc24-comparative-report.json',256*1024)\n        d=json.loads(raw)\n        if d.get('algorithm')!='v05-rc24-historical-compare-v1' or d.get('baseline_sha256')!=SR_MODEL or d.get('state') not in ('running','completed','failed') or any(d.get(k) is not False for k in ('production_ready','official_statistics_changed','identity_validated')):raise ValueError('Invalid comparison provenance')\n        if d.get('baseline_report_sha256')!='d3c56e6d0da339fd50cda32163c3c0707edc4b7ec043e84bf11cbd4ec7091630' or d.get('candidate_sha256')!='af721917387c18a1888e461d923a0c2073241b00f3dd2b44a0e79cef5a5f3586' or d.get('candidate_id')!='rc23-candidate-20261220T031657Z-0cc0b2a9' or d.get('baseline_threshold')!=.15 or d.get('candidate_threshold')!=.12:raise ValueError('Unrecognized comparison fingerprints')\n        out={k:d[k] for k in ('algorithm','state','baseline_sha256','baseline_report_sha256','candidate_sha256','candidate_id','baseline_threshold','candidate_threshold','production_ready','official_statistics_changed','identity_validated')}\n        for k in ('started','finished'):\n            if k in d:\n                if not isinstance(d[k],str) or not re.fullmatch(r'\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}:\\d{2}(?:\\.\\d{1,6})?(?:\\+00:00|Z)',d[k]):raise ValueError('Invalid timestamp')\n                out[k]=d[k]\n        for k in ('eligible','completed','paired','failed','excluded_reserved','cache_reused','missing','daily_dates_omitted'):\n            if k in d:\n                if type(d[k]) is not int or d[k]<0:raise ValueError('Invalid count')\n                out[k]=d[k]\n        if 'completed' in d and (d['completed']>d['eligible'] or sum(d.get(k,0) for k in ('paired','failed','excluded_reserved','missing'))!=d['completed']):raise ValueError('Inconsistent progress')\n        for k in ('counts','sources'):\n            if k in d:\n                if not isinstance(d[k],dict) or len(d[k])>20 or any(not re.fullmatch(r'[a-z_]{1,50}',x) or type(y) is not int or y<0 for x,y in d[k].items()):raise ValueError('Invalid counts')\n                out[k]=d[k]\n        def duration(x):\n            if type(x) not in (int,float) or not math.isfinite(x) or x<0:raise ValueError('Invalid duration')\n            return x\n        for k in ('verified_audio_seconds','scored_audio_seconds'):\n            if k in d:out[k]=duration(d[k])\n        keys={'baseline_seconds','candidate_seconds','common_seconds','added_seconds','removed_seconds'}\n        def compare(v):\n            if not isinstance(v,dict) or set(v)!=keys:raise ValueError('Invalid comparison')\n            for x in v.values():duration(x)\n            if abs(v['baseline_seconds']-v['common_seconds']-v['removed_seconds'])>.002 or abs(v['candidate_seconds']-v['common_seconds']-v['added_seconds'])>.002:raise ValueError('Inconsistent comparison')\n            return v\n        if 'comparison' in d:out['comparison']=compare(d['comparison'])\n        if 'daily_utc' in d:\n            rows=d['daily_utc']\n            if not isinstance(rows,list) or len(rows)>366:raise ValueError('Invalid daily comparison')\n            for day in rows:\n                if set(day)!=keys|{'date_utc','scored_seconds'} or not re.fullmatch(r'\\d{4}-\\d{2}-\\d{2}',day['date_utc']):raise ValueError('Invalid date')\n                duration(day['scored_seconds']);compare({k:day[k] for k in keys})\n            out['daily_utc']=rows\n        if d.get('state')=='completed':\n            if d.get('prospective_validation_required') is not True:raise ValueError('Missing prospective requirement')\n            out['prospective_validation_required']=True\n        return out\n    except FileNotFoundError:return {'state':'not_started'}\n    except (OSError,ValueError,TypeError,KeyError,AttributeError):return {'state':'unavailable'}\n\n_rc24_previous_training=TOOLS['get_training_progress'][2]\ndef _rc24_training():\n    result=_rc24_previous_training()\n    result['barkprint_development']['rc24_compare']=rc24_compare(Path.home())\n    return result\nTOOLS['get_training_progress']=(TOOLS['get_training_progress'][0],EMPTY,_rc24_training)\n"

RC25_READBACK_APPEND="\n# RC25 bounded paired closed-recording aggregate; no individual scores or blind results.\ndef rc25_paired(home):\n    try:\n        raw=sr_read(Path(home)/'BarkPrint-Development','rc25-paired-report.json',256*1024)\n        d=json.loads(raw)\n        if d.get('algorithm')!='v05-rc25-closed-paired-v1' or d.get('baseline_sha256')!=SR_MODEL or d.get('candidate_sha256')!='af721917387c18a1888e461d923a0c2073241b00f3dd2b44a0e79cef5a5f3586' or d.get('state') not in ('running','completed','failed') or any(d.get(k) is not False for k in ('production_ready','identity_validated','official_statistics_changed')):raise ValueError('Invalid paired provenance')\n        out={k:d[k] for k in ('algorithm','state','baseline_sha256','candidate_sha256','production_ready','identity_validated','official_statistics_changed')}\n        for k in ('eligible','completed','paired','cache_reused','newly_scored','failed','excluded_reserved','remaining_new'):\n            if type(d.get(k)) is not int or d[k]<0:raise ValueError('Invalid count')\n            out[k]=d[k]\n        if out['paired']>out['completed'] or out['completed']>out['eligible'] or out['cache_reused']+out['newly_scored']!=out['paired']:raise ValueError('Invalid paired count consistency')\n        for k in ('started','finished'):\n            if k in d:sr_epoch(d[k]);out[k]=d[k]\n        if d['state']=='completed':\n            import math\n            for k in ('counts','comparison'):\n                v=d[k];allowed={'counts':('paired_recordings','windows','baseline_windows','candidate_windows','common_windows','baseline_positive_recordings','candidate_positive_recordings','candidate_only_recordings','baseline_only_recordings','unscorable_recordings'),'comparison':('baseline_seconds','candidate_seconds','common_seconds','added_seconds','removed_seconds')}[k]\n                if set(v)!=set(allowed) or any(type(n) not in (int,float) or not math.isfinite(n) or n<0 for n in v.values()):raise ValueError('Invalid aggregate')\n                out[k]=v\n            for k in ('verified_audio_seconds','scored_audio_seconds'):\n                if type(d[k]) not in (int,float) or not math.isfinite(d[k]) or d[k]<0:raise ValueError('Invalid duration')\n                out[k]=d[k]\n        if 'peak_rolling_24h' in d and d['state']=='completed':\n            import math\n            v=d['peak_rolling_24h']\n            if set(v)!={'seconds','start','end'} or type(v['seconds']) not in (int,float) or not math.isfinite(v['seconds']) or not 0<=v['seconds']<=86400:raise ValueError('Invalid screening duration')\n            if v['start'] is None or v['end'] is None:\n                if v['seconds']!=0 or v['start'] is not None or v['end'] is not None:raise ValueError('Invalid empty lead')\n            elif abs(sr_epoch(v['end'])-sr_epoch(v['start'])-86400)>0.01:raise ValueError('Invalid rolling duration')\n            out['peak_rolling_24h']=v\n        return out\n    except FileNotFoundError:return {'state':'not_started'}\n    except (OSError,ValueError,KeyError,TypeError,OverflowError):return {'state':'unavailable'}\n\n_rc25_previous_training=TOOLS['get_training_progress'][2]\ndef _rc25_training():\n    result=_rc25_previous_training()\n    result['barkprint_development']['rc25_paired']=rc25_paired(Path.home())\n    return result\nTOOLS['get_training_progress']=(TOOLS['get_training_progress'][0],EMPTY,_rc25_training)\n"

def connector_code(old, helper):
    s=old.decode('utf-8');compile(s,'server.py','exec')
    if s.count(CONNECTOR_BIND)!=1:raise ValueError('Unknown health binding')
    prior=CONNECTOR_MARKER+RC18_HELPER_OLD+'\n# END v0.5 aggregate diagnostic adapter (RC13)\n'+CONNECTOR_NEW
    updated=CONNECTOR_MARKER+helper+'\n# END v0.5 aggregate diagnostic adapter (RC13)\n'+RC18_COMBINED
    old20=RC18_READBACK+RC20_READBACK_APPEND
    old21=old20+RC21_READBACK_APPEND
    old22=old21+RC22_READBACK_APPEND
    old23=old22+RC23_READBACK_APPEND
    old24=old23+RC24_READBACK_APPEND
    candidate=old24+RC25_READBACK_APPEND
    if s.count(updated)==1 and s.count(candidate)==1:return old
    if s.count(updated)==1 and s.count(old24)==1 and 'RC25 bounded paired closed-recording aggregate' not in s:
        s=s.replace(old24,candidate,1)
    elif s.count(updated)==1 and s.count(old23)==1 and 'RC24 comparative replay aggregate readback' not in s:
        s=s.replace(old23,candidate,1)
    elif s.count(updated)==1 and s.count(old22)==1 and 'RC23 cross-validation bounded aggregate readback' not in s:
        s=s.replace(old22,candidate,1)
    elif s.count(updated)==1 and s.count(old21)==1 and 'RC22 sensitivity aggregate readback' not in s:
        s=s.replace(old21,candidate,1)
    elif s.count(updated)==1 and s.count(old20)==1 and 'RC21 candidate aggregate readback' not in s:
        s=s.replace(old20,candidate,1)
    elif s.count(updated)==1 and s.count(RC18_READBACK)==1 and 'RC20 fixed aggregate historical' not in s:
        s=s.replace(RC18_READBACK,candidate,1)
    elif s.count(prior)==1 and s.count(RC17_READBACK_NEW)==1 and 'RC20 fixed aggregate historical' not in s:
        s=s.replace(prior,updated,1).replace(RC17_READBACK_NEW,candidate,1)
    else:raise ValueError('Verified RC18 connector required; unknown connector retained')
    data=s.encode('utf-8');compile(data,'server.py','exec');return data

def connector_probe(path,python=sys.executable):
    messages=[{'jsonrpc':'2.0','id':1,'method':'tools/list'},{'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'get_system_health','arguments':{}}},{'jsonrpc':'2.0','id':3,'method':'tools/call','params':{'name':'get_training_progress','arguments':{}}}]
    p=subprocess.run([python,'-B',str(path)],input=''.join(json.dumps(x)+'\n' for x in messages).encode(),capture_output=True,timeout=40)
    if p.returncode or len(p.stdout)>4*1024**2:raise RuntimeError('Read-only connector subprocess probe failed (exit '+str(p.returncode)+')')
    vals={x['id']:x['result'] for x in map(json.loads,p.stdout.splitlines())}
    h=json.loads(vals[2]['content'][0]['text'])
    if vals[2].get('isError') or not isinstance(h.get('barkprint'),dict):raise ValueError('Connector health probe failed')
    q=vals[3]
    if q.get('isError'):h['rc17_readback_probe']={'status':'unavailable'}
    else:
        t=json.loads(q['content'][0]['text']);v=t.get('target_dog_validation',{});d=t.get('barkprint_development',{})
        h['rc17_readback_probe']={k:v.get(k) for k in ('adapter','status','complete','snapshot_sha256','total','stored_total','invalid_rows','counts','suggested_decisions')}
        h['rc17_readback_probe']['development_adapter']=d.get('adapter')
        h['rc17_readback_probe']['development_state']=d.get('state')
        h['rc20_historical_probe']=d.get('historical_replay')
        h['rc21_candidate_probe']=d.get('rc21_candidate')
        h['rc22_sensitivity_probe']=d.get('rc22_sensitivity')
        h['rc23_crossval_probe']=d.get('rc23_crossval')
        h['rc24_compare_probe']=d.get('rc24_compare')
        h['rc25_paired_probe']=d.get('rc25_paired')
    return vals[1]['tools'],h

def connector_verify_readback(home,h):
    p=h.get('rc17_readback_probe',{})
    if p.get('adapter')!='rc17-v2' or p.get('development_adapter')!='rc17-v2' or p.get('status')!='available' or p.get('complete') is not True or p.get('invalid_rows')!=0:
        raise ValueError('New diagnostic review schema did not fully verify; connector retained')
    raw=sr_read(Path(home)/'BarkMonitor','target-dog-validation-v1.json',32*1024**2)
    if hashlib.sha256(raw).hexdigest()!=p.get('snapshot_sha256'):raise ValueError('Review snapshot changed during probe; retry when review is idle')
    d=json.loads(raw)
    summary=v_summary(d)
    if p.get('stored_total')!=len(d['reviews']) or p.get('total')!=summary['total'] or p.get('counts')!=summary['counts'] or p.get('suggested_decisions')!=summary['suggested_decisions']:
        raise ValueError('Remote aggregate does not match local review store')
    q=h.get('rc20_historical_probe')
    if not isinstance(q,dict) or q.get('adapter')!='rc20' or q.get('errors'):raise ValueError('Historical readback probe failed')
    local=rc20_aggregate(Path(home))
    if q!=local:raise ValueError('Historical or excerpt review snapshot changed during probe; retry when idle')
    if h.get('rc21_candidate_probe')!=rc21_candidate(Path(home)):raise ValueError('Candidate readback mismatch')
    if h.get('rc22_sensitivity_probe')!=rc22_sensitivity(Path(home)):raise ValueError('Sensitivity readback mismatch')
    if h.get('rc23_crossval_probe')!=rc23_crossval(Path(home)):raise ValueError('Cross-validation readback mismatch')
    if h.get('rc24_compare_probe')!=rc24_compare(Path(home)):raise ValueError('Comparison readback mismatch')
    if h.get('rc25_paired_probe')!=rc25_paired(Path(home)):raise ValueError('Paired screening readback mismatch')


def connector_catalog_verified(old,new):
    return old==new

def connector_install(home,helper,probe=connector_probe):
    home=Path(home);root=home/'BarkMonitor-App'/'barkmonitor-plugin';path=root/'server.py'
    old=sr_read(root,'server.py',1024*1024);new=connector_code(old,helper)
    if old==new:return {'state':'unchanged','sha256':hashlib.sha256(old).hexdigest()}
    mode=stat.S_IMODE(path.stat().st_mode)
    fd,name=tempfile.mkstemp(prefix='.shadow-diagnostics-',suffix='.py',dir=root);stage=Path(name)
    try:
        with os.fdopen(fd,'wb') as f:f.write(new);f.flush();os.fsync(f.fileno())
        os.chmod(stage,mode)
        old_tools,old_health=probe(path);new_tools,new_health=probe(stage)
        if not connector_catalog_verified(old_tools,new_tools):raise ValueError('Existing connector catalog changed')
        connector_verify_readback(home,new_health)
        w=new_health['barkprint'].get('v05_shadow',{})
        if w.get('diagnostics_adapter')!='rc18' or w.get('model_sha256')!=SR_MODEL or w.get('run_id')!=new_health['barkprint'].get('run_id') or w.get('pid')!=new_health['barkprint'].get('pid') or not w.get('fresh_running_report'):raise ValueError('Live v0.5 diagnostics did not verify; connector untouched')
        if sr_read(root,'server.py',1024*1024)!=old:raise ValueError('Connector changed during probe')
        backup=root/('server.py.pre-shadow-diagnostics-'+str(time.time_ns()))
        with backup.open('xb') as f:f.write(old);f.flush();os.fsync(f.fileno())
        os.chmod(backup,mode)
        os.replace(stage,path)
        try:
            if sr_read(root,'server.py',1024*1024)!=new:raise RuntimeError('Connector readback mismatch')
            t,h=probe(path)
            if t!=new_tools or h.get('barkprint',{}).get('v05_shadow',{}).get('model_sha256')!=SR_MODEL or h.get('barkprint',{}).get('v05_shadow',{}).get('diagnostics_adapter')!='rc18':raise RuntimeError('Post-install connector probe failed')
            connector_verify_readback(home,h)
        except Exception:
            fd,tmp=tempfile.mkstemp(prefix='.shadow-diagnostics-rollback-',suffix='.py',dir=root)
            with os.fdopen(fd,'wb') as f:f.write(old);f.flush();os.fsync(f.fileno())
            os.chmod(tmp,mode);os.replace(tmp,path)
            if sr_read(root,'server.py',1024*1024)!=old:raise RuntimeError('Connector rollback readback failed')
            raise
        return {'state':'complete','sha256':hashlib.sha256(new).hexdigest(),'previous_sha256':hashlib.sha256(old).hexdigest(),'backup':backup.name,'note':'Local subprocess verified. Existing tunnel not restarted; remote connector visibility must be checked separately.'}
    finally:
        if stage.exists():stage.unlink()


def connector_status(home,helper):
    try:
        raw=sr_read(Path(home)/'BarkMonitor-App'/'barkmonitor-plugin','server.py',1024*1024)
        return {'state':'installed_on_disk' if connector_code(raw,helper)==raw else 'eligible','source_sha256':hashlib.sha256(raw).hexdigest()}
    except (OSError,ValueError,SyntaxError,TypeError) as e:return {'state':'unavailable','error':str(e)[:200]}

SR_CONNECTOR_HELPER = '# RC13 read-only observations; never change capture, retention or evidence.\nimport bisect\nimport collections\nimport datetime as dt\nimport hashlib\nimport json\nimport math\nimport os\nimport re\nimport stat\nimport time\nimport wave\nfrom pathlib import Path\n\nSR_RUN = re.compile(r\'\\d{8}T\\d{6}Z-[0-9a-f]{8}\\Z\')\nSR_MODEL = \'d90fb80faa02dd2321e9ca8d844de4d159679bcc23cda8094608b09abf4391b8\'\nSR_REF = \'a5e4c29be35beee08247ec051439f18cb03f9c0330a5f9a0d1fa893cd4c1dfdc\'\nSR_BASE = \'610ee37caf53e665f7b2b10300b3fbc24a712c65535e40badc8eb8c38c4fc0bb\'\nSR_CUTOFF = 1797483391.114272 # First verified live v0.5 run (2026-12-17 04:56:31 UTC).\nSR_LIMIT = 64*1024**2\n\n\ndef sr_read(root, relative, limit):\n    """Read fixed relative regular file, no symlink path components or hardlinks."""\n    p = Path(root).absolute() / relative\n    if any(x in (\'.\', \'..\') for x in Path(relative).parts) or Path(relative).is_absolute():\n        raise ValueError(\'Unsafe observation path\')\n    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK\n    fd = os.open(p.anchor, flags | os.O_DIRECTORY)\n    try:\n        for part in p.parts[1:-1]:\n            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=fd)\n            os.close(fd); fd = child\n        leaf = os.open(p.name, flags, dir_fd=fd)\n    finally:\n        os.close(fd)\n    with os.fdopen(leaf,\'rb\') as f:\n        st = os.fstat(f.fileno())\n        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > limit:\n            raise ValueError(\'Invalid/oversized observation file\')\n        raw = f.read(limit+1)\n    if len(raw)>limit: raise ValueError(\'Oversized observation file\')\n    return raw\n\n\ndef sr_json(root, relative):\n    d = json.loads(sr_read(root,relative,256*1024))\n    if not isinstance(d,dict): raise ValueError(\'Expected observation object\')\n    return d\n\n\ndef sr_epoch(s):\n    d=dt.datetime.fromisoformat(s.replace(\'Z\',\'+00:00\'))\n    if d.tzinfo is None: raise ValueError(\'Unzoned observation timestamp\')\n    return d.timestamp()\n\n\ndef sr_num(x):\n    if type(x) not in (int,float) or not math.isfinite(x): raise ValueError(\'Invalid observation number\')\n    return float(x)\n\n\ndef sr_pair(base, worker, run):\n    if not SR_RUN.fullmatch(run) or base.get(\'run_id\')!=run or worker.get(\'run_id\')!=run or type(base.get(\'pid\')) is not int or worker.get(\'pid\')!=base[\'pid\'] or base.get(\'script_sha256\')!=SR_BASE or base.get(\'reference_sha256\')!=SR_REF or worker.get(\'model_sha256\')!=SR_MODEL or worker.get(\'reference_sha256\')!=SR_REF or worker.get(\'mode\') not in (\'metadata_only_live_shadow\',\'audio_linked_live_shadow\') or worker.get(\'suppression\') is not False:\n        raise ValueError(\'Shadow provenance mismatch\')\n\n\ndef sr_health(live, now=None):\n    """Same bounded aggregate contract for dashboard and remote read-only diagnostics."""\n    now=time.time() if now is None else now\n    try:\n        b=sr_json(live,\'status.json\');run=b[\'run_id\']\n        if not SR_RUN.fullmatch(run):raise ValueError(\'Invalid run ID\')\n        w=sr_json(live,\'runs/\'+run+\'/v05-shadow-status.json\');sr_pair(b,w,run)\n        age=now-sr_epoch(w[\'updated_utc\']);last=now-sr_epoch(w[\'last_scored_utc\']) if w.get(\'last_scored_utc\') else None\n        base_age=now-sr_epoch(b[\'updated_utc\']);packet=now-sr_epoch(b[\'last_packet_utc\'])\n        out={k:w.get(k) for k in (\'run_id\',\'pid\',\'model_sha256\',\'mode\',\'state\',\'scored_blocks\',\'submitted_blocks\',\'dropped_blocks\',\'pending_blocks\',\'errors\',\'v05_only_strong_windows\',\'v04_only_strong_windows\',\'both_strong_windows\',\'max_processing_seconds\',\'shadow_audio_saved\',\'shadow_audio_missing\',\'shadow_audio_bytes\',\'shadow_audio_budget_bytes\',\'last_scored_utc\')}\n        out.update(heartbeat_age_seconds=round(age,2),last_scored_age_seconds=round(last,2) if last is not None else None,fresh_running_report=(w[\'state\']==\'running\' and b[\'status\']==\'running\' and all(-2<=v<=30 for v in (age,base_age,packet)) and last is not None and -2<=last<=30),suppression=False,identity_validated=False)\n        return out\n    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError) as e:\n        return {\'state\':\'unavailable\',\'fresh_running_report\':False,\'error\':type(e).__name__}\n\n\n# RC18: independent live provenance, no false comparison with retired v0.4.\nSR_STANDALONE_SHA = \'1d0467512102be789d171e04fb034e2694eb396836e10fba9bdc68c0c50bff0c\'\nSR_STANDALONE_MODE = \'v05_independent_live\'\nSR_STANDALONE_VERSION = \'0.5-dev1-independent\'\nSR_CAPTURE = \'fe4394fd4c499716e80ff07743a4cb96a088d22fe869fb4810dd9988e18dc988\'\n_sr_pair_legacy = sr_pair\n_sr_health_legacy = sr_health\n\ndef sr_pair(base,worker,run):\n    if worker.get(\'mode\')!=SR_STANDALONE_MODE:\n        return _sr_pair_legacy(base,worker,run)\n    if not SR_RUN.fullmatch(run) or base.get(\'run_id\')!=run or worker.get(\'run_id\')!=run or type(base.get(\'pid\')) is not int or worker.get(\'pid\')!=base[\'pid\'] or base.get(\'version\')!=SR_STANDALONE_VERSION or base.get(\'mode\')!=SR_STANDALONE_MODE or base.get(\'script_sha256\')!=SR_STANDALONE_SHA or base.get(\'capture_sha256\')!=SR_CAPTURE or base.get(\'model_sha256\')!=SR_MODEL or worker.get(\'model_sha256\')!=SR_MODEL or base.get(\'reference_sha256\')!=SR_REF or worker.get(\'reference_sha256\')!=SR_REF or base.get(\'v04_evaluated\') is not False or worker.get(\'v04_evaluated\') is not False or worker.get(\'suppression\') is not False or base.get(\'suppression\') is not False:\n        raise ValueError(\'Standalone provenance mismatch\')\n\ndef sr_health(live,now=None):\n    now=time.time() if now is None else now\n    try:\n        b=sr_json(live,\'status.json\')\n        if b.get(\'mode\')!=SR_STANDALONE_MODE:return dict(_sr_health_legacy(live,now),diagnostics_adapter=\'rc18\')\n        run=b[\'run_id\']\n        if not SR_RUN.fullmatch(run):raise ValueError(\'Invalid run\')\n        w=sr_json(live,\'runs/\'+run+\'/v05-shadow-status.json\');sr_pair(b,w,run)\n        age=now-sr_epoch(w[\'updated_utc\']);base_age=now-sr_epoch(b[\'updated_utc\'])\n        last=now-sr_epoch(w[\'last_scored_utc\']) if w.get(\'last_scored_utc\') else None\n        packet=now-sr_epoch(b[\'last_packet_utc\']) if b.get(\'last_packet_utc\') else None\n        keys=(\'run_id\',\'pid\',\'model_sha256\',\'mode\',\'state\',\'v04_evaluated\',\'scored_blocks\',\'submitted_blocks\',\'dropped_blocks\',\'pending_blocks\',\'errors\',\'v05_strong_windows\',\'v05_candidate_audio_missing_windows\',\'max_processing_seconds\',\'shadow_audio_saved\',\'shadow_audio_missing\',\'shadow_audio_bytes\',\'shadow_audio_budget_bytes\',\'audit_submitted\',\'audit_files\',\'audit_audio_missing\',\'audit_pending\',\'audit_errors\',\'last_scored_utc\')\n        r={k:w.get(k) for k in keys};r.update(diagnostics_adapter=\'rc18\',heartbeat_age_seconds=round(age,2),last_scored_age_seconds=round(last,2) if last is not None else None,fresh_running_report=w[\'state\']==\'running\' and b[\'status\']==\'running\' and last is not None and packet is not None and all(-2<=x<=30 for x in (age,base_age,last,packet)),suppression=False,identity_validated=False)\n        return r\n    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError) as e:return {\'diagnostics_adapter\':\'rc18\',\'state\':\'unavailable\',\'fresh_running_report\':False,\'error\':type(e).__name__}\n\ndef sr18_base(live,now=None):\n    """Return verified standalone summary; None means legacy mode, not standalone."""\n    now=time.time() if now is None else now\n    try:\n        r=sr_json(live,\'status.json\')\n        if r.get(\'mode\')!=SR_STANDALONE_MODE:return None\n        w=sr_health(live,now)\n        if w.get(\'mode\')!=SR_STANDALONE_MODE:return {\'version\':SR_STANDALONE_VERSION,\'mode\':SR_STANDALONE_MODE,\'status\':\'unavailable\',\'fresh_running_report\':False,\'v05_shadow\':w}\n        keys=(\'version\',\'mode\',\'run_id\',\'pid\',\'status\',\'started_utc\',\'updated_utc\',\'last_packet_utc\',\'requested_uid\',\'model_sha256\',\'reference_sha256\',\'reference_role\',\'capture_sha256\',\'script_sha256\',\'capture_seconds\',\'elapsed_seconds\',\'scored_blocks\',\'strong_windows\',\'possible_windows\',\'candidate_audio_files\',\'candidate_audio_missing_windows\',\'audit_files\',\'audit_audio_missing\',\'audit_pending\',\'audit_errors\',\'sample_discontinuities\',\'clock_discontinuities\',\'invalid_sample_timestamps\',\'discarded_frames\',\'pending_unscored_frames\',\'max_processing_seconds\',\'disk_free_bytes\',\'utc_day_audio_bytes\',\'audio_budget_bytes\',\'minimum_free_bytes\',\'mic_rms_dbfs\',\'v04_evaluated\')\n        return {**{k:r.get(k) for k in keys},\'heartbeat_age_seconds\':round(now-sr_epoch(r[\'updated_utc\']),2),\'packet_age_seconds\':round(now-sr_epoch(r[\'last_packet_utc\']),2) if r.get(\'last_packet_utc\') else None,\'fresh_running_report\':w[\'fresh_running_report\'],\'v05_shadow\':w,\'note\':\'Standalone v0.5 screening, no v0.4 predictions; original Apple recorder independent.\'}\n    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError):return None\n'

# RC14: locally approved reload of the existing dedicated diagnostics tunnel only.
import os, plistlib, re, subprocess, sys, time
from pathlib import Path

TUNNEL_LABEL='local.barkmonitor.tunnel.permanent'


def tunnel_reload(home,helper,command=None,probe=connector_probe):
    if sys.platform!='darwin' or os.getuid()==0:raise ValueError('Logged-in Mac required')
    home=Path(home);app=home/'BarkMonitor-App';root=app/'barkmonitor-plugin';path=root/'server.py'
    if connector_status(home,helper).get('state')!='installed_on_disk':raise ValueError('Verified diagnostics adapter not installed')
    _,health=probe(path)
    connector_verify_readback(home,health)
    if not health.get('barkprint',{}).get('v05_shadow',{}).get('fresh_running_report'):raise ValueError('Local shadow diagnostics not verified')
    p=plistlib.loads(sr_read(home/'Library'/'LaunchAgents',TUNNEL_LABEL+'.plist',128*1024));key=app/'tunnel-service'/'keychain-tunnel';exe=app/'tunnel-client-source'/'bin'/'tunnel-client'
    if p.get('Label')!=TUNNEL_LABEL or p.get('Program') is not None or p.get('ProgramArguments')!=[str(key),'run',str(exe)] or p.get('KeepAlive') is not True:raise ValueError('Unexpected tunnel LaunchAgent; no reload attempted')
    if any(x.is_symlink() or not x.is_file() or not os.access(x,os.X_OK) for x in (key,exe)):raise ValueError('Unexpected tunnel executable')
    run=command or (lambda *a:subprocess.run(list(a),capture_output=True,text=True,timeout=25))
    # Check Keychain access without reading or printing the credential.
    if run(str(key),'check').returncode:raise ValueError('Keychain access not verified; no reload attempted')
    target=f'gui/{os.getuid()}/{TUNNEL_LABEL}'
    def pid():
        r=run('/bin/launchctl','print',target);m=re.search(r'(?m)^\s*pid = (\d+)\s*$',r.stdout)
        return int(m[1]) if r.returncode==0 and m else None
    old=pid()
    if old is None:raise ValueError('Dedicated tunnel not verified running; no reload attempted')
    result=run('/bin/launchctl','kickstart','-k',target)
    deadline=time.monotonic()+40
    while time.monotonic()<deadline:
        new=pid()
        if new is not None and new!=old:return {'state':'complete','note':'Dedicated diagnostic tunnel process reloaded; remote connection must be verified separately. Recorders unchanged.'}
        time.sleep(1)
    # No repeated kills or configuration changes. KeepAlive may recover the service.
    if pid() is None:run('/bin/launchctl','kickstart',target)
    raise RuntimeError('Tunnel reload not verified (exit '+str(result.returncode)+'); recording engines untouched')


# RC21 candidate aggregate readback; only bounded aggregate fields.
def rc21_candidate(home):
    try:
        raw=sr_read(Path(home)/'BarkPrint-Development','rc21-candidate-report.json',256*1024)
        d=json.loads(raw)
        if d.get('algorithm')!='v05-rc21-sensitivity-v1' or d.get('baseline_sha256')!=SR_MODEL or d.get('state') not in ('running','completed','failed') or any(d.get(k) is not False for k in ('production_ready','official_statistics_changed','identity_validated')):raise ValueError('Invalid candidate provenance')
        out={k:d[k] for k in ('algorithm','state','baseline_sha256','production_ready','official_statistics_changed','identity_validated')}
        for k in ('review_total','active_total','eligible','completed','holdout_selected'):
            if k in d:
                if type(d[k]) is not int or d[k]<0:raise ValueError('Invalid count')
                out[k]=d[k]
        for k in ('candidate_sha256','review_snapshot_sha256','active_snapshot_sha256'):
            if k in d:
                if not re.fullmatch(r'[a-f0-9]{64}',d[k]):raise ValueError('Invalid fingerprint')
                out[k]=d[k]
        for k in ('training_groups','training_clips','skipped','baseline_missed_targets'):
            if k in d:
                if not isinstance(d[k],dict) or len(d[k])>20 or any(not re.fullmatch(r'[a-zA-Z_]{1,50}',x) or type(y) is not int or y<0 for x,y in d[k].items()):raise ValueError('Invalid counts')
                out[k]=d[k]
        def metrics(g,comparison=True):
            if not isinstance(g,dict) or set(g)-{'T','N','O'}:raise ValueError('Invalid metric labels')
            for v in g.values():
                if set(v)!=({'clips','baseline_strong','candidate_strong'} if comparison else {'clips','baseline_strong'}) or any(type(n) is not int or n<0 for n in v.values()) or max(v['baseline_strong'],v.get('candidate_strong',0))>v['clips']:raise ValueError('Invalid metrics')
            return g
        if 'holdout' in d:out['holdout']=metrics(d['holdout'])
        if 'baseline_review_agreement' in d:
            g=d['baseline_review_agreement']
            if set(g)-{'whole_clip','excerpt'}:raise ValueError('Invalid scope')
            out['baseline_review_agreement']={k:metrics(v,False) for k,v in g.items()}
        if d.get('state')=='completed':
            ident=d['candidate_id']
            if not re.fullmatch(r'rc21-candidate-\d{8}T\d{6}Z-[a-f0-9]{8}',ident):raise ValueError('Invalid candidate ID')
            try:model=sr_read(Path(home)/'BarkPrint-Development',ident+'/prototype.npz',32*1024**2)
            except FileNotFoundError:raise ValueError('Missing candidate')
            if hashlib.sha256(model).hexdigest()!=d['candidate_sha256']:raise ValueError('Invalid candidate hash')
            out['candidate_id']=ident;out['threshold']=.15
        return out
    except FileNotFoundError:return {'state':'not_started'}
    except (OSError,ValueError,TypeError,KeyError,AttributeError):return {'state':'unavailable'}


RC21_WORKER_CODE='"""RC21: offline comparative experiment. No production or evidence writes."""\nimport collections, hashlib, io, json, math, os, shutil, time, wave\nfrom pathlib import Path\nALGORITHM=\'v05-rc21-sensitivity-v1\'\nREPORT=\'rc21-candidate-report.json\'\nRATE=48000\nCUTOFF=1797460150 # post frozen baseline, 2026-12-16 22:29:10 UTC\nTHRESHOLD=.15\n\ndef held_group(start):\n    return int(hashlib.sha256((\'rc21-holdout-halfhour-v1:\'+str(int(start//1800))).encode()).hexdigest(),16)%3==0\n\ndef extract_windows(pcm,extract):\n    import numpy as np\n    from scipy import signal\n    n=len(pcm); block=4*RATE;hop=RATE//4\n    starts=list(range(0,max(0,n-block+1),2*RATE));tail=((n-block)//hop)*hop\n    if tail>=0 and (not starts or tail>starts[-1]):starts.append(tail)\n    rows={}\n    for base in starts:\n        f,levels,t=extract(signal.resample_poly(pcm[base:base+block].astype(np.float32)/32768,1,3))\n        for i,a in enumerate(t):\n            pos=base+round(float(a)*RATE)\n            if 2<a+.5<=4+1e-7 and pos+RATE//2<=n:rows.setdefault(pos,(f[i],levels[i]))\n    pos=np.array(sorted(rows),dtype=np.int64)\n    return pos,np.array([rows[x][0] for x in pos],dtype=np.float32).reshape(-1,64),np.array([rows[x][1] for x in pos])\n\ndef margins(f,model):\n    import numpy as np\n    from scipy.spatial.distance import cdist\n    mu,sd,banks=model;x=np.clip((f-mu)/sd,-8,8)\n    def dist(k):\n        v=np.stack([cdist(x,a).min(axis=1) for a in banks[k]],axis=1)\n        return np.partition(v,2,axis=1)[:,:3].mean(axis=1)\n    n=dist(\'N\');t=dist(\'T\')\n    if \'O\' in banks:t=np.minimum(t,dist(\'O\'))\n    return (n-t)/(n+t+1e-9)\n\ndef select_train(d,r,label,pos,features,levels,old,active=False):\n    import numpy as np\n    marks=[]\n    if not active:\n        notes=r.get(\'notes\',\'\')\n        if notes.startswith(d.V_SOUND_PREFIX):\n            d.v_check_sound_events(notes,r[\'end\']-r[\'start\'])\n            marks=[(int(x.split(\'=\')[0])*RATE//10,x.split(\'=\')[1]) for x in notes.split(\'\\n\',1)[0][len(d.V_SOUND_PREFIX):-1].split(\';\')]\n    if active:\n        a,b=r[\'excerpt_start_frame\'],r[\'excerpt_end_frame\']\n        if not all(type(x) is int for x in (a,b)) or not 0<=a<b or b-a>3*RATE:raise ValueError(\'Invalid excerpt bounds\')\n        ix=np.flatnonzero((pos>=a)&(pos+RATE//2<=b))\n    else:ix=np.arange(len(pos))\n    result={}\n    # Explicit target markers anchor event windows. Never infer negatives from\n    # background of a target recording or treat other dogs as environmental noise.\n    target=[p for p,k in marks if k==\'target\']\n    ambiguous=any(k in (\'target\',\'other_dog\',\'unsure_dog\') for p,k in marks)\n    if target:\n        chosen=sorted({i for p in target for i in ix if pos[i]<=p+RATE//4 and pos[i]+RATE//2>=p})\n        if chosen:result[\'T\']=features[chosen][:96]\n    elif label==\'T\' and not ambiguous and len(ix) and (active or r.get(\'provenance\',{}).get(\'suggested_decision\')!=\'no\'):\n        # Weak positive bag: keep only strongest few nominated windows; do not\n        # label the whole clip or excerpt as barking. Include one loud window\n        # to avoid copying the frozen detector\'s mistakes exclusively.\n        rank=ix[np.argsort(old[ix])[-min(4,len(ix)):]]\n        loud=ix[np.argmax(levels[ix])]\n        result[\'T\']=features[np.unique(np.r_[rank,loud])]\n    if label==\'N\' and not ambiguous and len(ix):\n        # Hard negatives plus temporal coverage, bounded per clip.\n        hard=ix[np.argsort(old[ix])[-min(16,len(ix)):]]\n        spread=ix[np.linspace(0,len(ix)-1,min(16,len(ix)),dtype=int)]\n        result[\'N\']=features[np.unique(np.r_[hard,spread])]\n    return result\n\ndef train(groups):\n    import numpy as np\n    if any(len(groups[k])<3 for k in (\'T\',\'N\')):raise ValueError(\'Insufficient distinct episode groups\')\n    arrays={k:[np.concatenate(v)[:96] for _,v in sorted(groups[k].items())] for k in (\'T\',\'N\')}\n    joined=np.concatenate([a for k in arrays for a in arrays[k]])\n    mu=joined.mean(0);sd=np.maximum(joined.std(0),1e-4)\n    banks={k:[np.clip((a-mu)/sd,-8,8) for a in arrays[k]] for k in arrays}\n    return mu,sd,banks\n\ndef count_scores(buckets,label,old,new=None):\n    if label not in (\'T\',\'N\',\'O\'):return\n    v=buckets.setdefault(label,{\'clips\':0,\'baseline_strong\':0})\n    v[\'clips\']+=1;v[\'baseline_strong\']+=int(old>=THRESHOLD)\n    if new is not None:v[\'candidate_strong\']=v.get(\'candidate_strong\',0)+int(new>=THRESHOLD)\n\ndef run(d,core,home,check_live=True):\n    import numpy as np\n    root=home/\'BarkPrint-Development\';m=d.historical_module();m.safe_private(root)\n    job={\'state\':\'running\',\'operation\':\'rc21_candidate\',\'started\':d.iso(time.time()),\'message\':\'Preparing review snapshot\'}\n    r={\'state\':\'running\',\'algorithm\':ALGORITHM,\'baseline_sha256\':d.SR_MODEL,\'production_ready\':False,\'official_statistics_changed\':False,\'identity_validated\':False,\'started\':job[\'started\']}\n    def publish():\n        d.atomic_json(root/REPORT,r);d.atomic_json(root/\'browser-training.json\',job)\n    def guard():\n        if shutil.disk_usage(root).free<20*1024**3:raise ValueError(\'Disk reserve reached\')\n        if check_live:\n            d.management_web.m.check_protection(home/\'BarkMonitor\')\n            w=d.sr_health(home/\'BarkPrint-Live\')\n            if not w or not w.get(\'fresh_running_report\') or w.get(\'errors\') or w.get(\'dropped_blocks\') or w.get(\'audit_errors\'):raise ValueError(\'Live capture unhealthy\')\n    try:\n        guard();publish()\n        dv=d.DogValidation(home/\'BarkMonitor\',home/\'BarkPrint-Live\')\n        inv=dv.inventory(force=True,historical=True)\n        if any(e.startswith((\'Original session \',\'Original inventory:\')) for e in dv.errors):raise ValueError(\'Original inventory incomplete\')\n        reviews=d.v_labels(dv.root)[\'reviews\'];active=d.active_store(home)[\'labels\']\n        r.update(review_total=len(reviews),active_total=len(active),review_snapshot_sha256=hashlib.sha256(json.dumps(reviews,sort_keys=True).encode()).hexdigest(),active_snapshot_sha256=hashlib.sha256(json.dumps(active,sort_keys=True).encode()).hexdigest())\n        reserved=d.merge(dv.historical_withheld+[(x[\'start\']-120,x[\'end\']+120) for x in inv.values() if d.sr_reserved(x)]+[(x[\'start\']-120,x[\'end\']+120) for x in reviews.values() if x.get(\'provenance\',{}).get(\'queue_mode\')==\'independent\'])\n        def intersects(x,intervals):return any(a<x[\'end\'] and b>x[\'start\'] for a,b in intervals)\n        entries=[];skip=collections.Counter()\n        for is_active,rows in ((False,reviews.values()),(True,active.values())):\n            for v in rows:\n                x=inv.get(v[\'id\'])\n                if not x or x[\'sha256\']!=v[\'sha256\']:skip[\'unavailable_or_withheld\']+=1;continue\n                if intersects(x,reserved):skip[\'reserved\']+=1;continue\n                if v[\'label\']==\'U\':skip[\'unsure\']+=1;continue\n                entries.append((dict(v,start=x[\'start\'],end=x[\'end\'],source=x[\'source\']),is_active,x))\n        # Fixed UTC half-hour partition, selected without label or score; quarantine\n        # 120 s around every holdout clip and remove matching hashes.\n        def is_hold(v,active,x):\n            return not active and x[\'start\']>=CUTOFF and held_group(x[\'start\']) and x[\'source\']!=\'shadow\' and v.get(\'provenance\',{}).get(\'queue_mode\') not in (\'suggested\',\'independent\')\n        holds=[x for v,a,x in entries if is_hold(v,a,x)]\n        protected=d.merge([(x[\'start\']-120,x[\'end\']+120) for x in holds])\n        held_hashes={x[\'sha256\'] for x in holds}\n        groups={k:collections.defaultdict(list) for k in (\'T\',\'N\')}; baseline=core.load_model(home,d.SR_MODEL)\n        test=[];seen_train=set();seen_test=set();baseline_all={};used=collections.Counter();missed=collections.Counter()\n        r.update(eligible=len(entries),completed=0,holdout_selected=len(holds))\n        for i,(v,a,x) in enumerate(entries):\n            if i%5==0:guard()\n            hold=is_hold(v,a,x)\n            try:\n                raw=dv.verified(x)\n                with wave.open(io.BytesIO(raw),\'rb\') as w:pcm=np.frombuffer(w.readframes(w.getnframes()),dtype=\'<i2\')\n            except (OSError,ValueError,EOFError,wave.Error):\n                skip[\'verification_failed\']+=1;continue\n            pos,f,levels=extract_windows(pcm,core.extract)\n            if not len(pos):skip[\'unscorable\']+=1;r[\'completed\']=i+1;continue\n            old=margins(f,baseline)\n            if a:\n                ix=(pos>=v[\'excerpt_start_frame\'])&(pos+RATE//2<=v[\'excerpt_end_frame\'])\n                if not ix.any():skip[\'unscorable_excerpt\']+=1;continue\n                score=float(old[ix].max())\n            else:score=float(old.max())\n            count_scores(baseline_all.setdefault(\'excerpt\' if a else \'whole_clip\',{}),v[\'label\'],score)\n            if v[\'label\']==\'T\' and score<THRESHOLD:missed[\'excerpt\' if a else \'whole_clip\']+=1; missed[\'near_threshold\' if score>=.05 else \'low_positive\' if score>=0 else \'negative_margin\']+=1\n            if hold:\n                if x[\'sha256\'] not in seen_test:\n                    test.append((v[\'label\'],f,score));seen_test.add(x[\'sha256\'])\n            elif not (x[\'start\']>=CUTOFF and held_group(x[\'start\'])) and x[\'sha256\'] not in held_hashes and not intersects(x,protected) and x[\'sha256\'] not in seen_train:\n                selected=select_train(d,v,v[\'label\'],pos,f,levels,old,a)\n                for k,vals in selected.items():groups[k][int(x[\'start\']//300)].append(vals);used[k]+=1\n                if selected:seen_train.add(x[\'sha256\'])\n            else:skip[\'duplicate_or_holdout_overlap\']+=1\n            r[\'completed\']=i+1\n            if (i+1)%5==0:\n                job[\'message\']=f\'Analyzing reviewed clips {i+1}/{len(entries)}\';publish()\n        r.update(completed=len(entries),training_groups={k:len(groups[k]) for k in groups},training_clips=dict(used),skipped=dict(skip),baseline_review_agreement=baseline_all,baseline_missed_targets=dict(missed));publish()\n        model=train(groups)\n        holdout={}\n        for label,f,score in test:count_scores(holdout,label,score,float(margins(f,model).max()))\n        # Separate immutable candidate; never overwrite the frozen model or\n        # expose blind sample scores.\n        stamp=time.strftime(\'%Y%m%dT%H%M%SZ\',time.gmtime())+\'-\'+os.urandom(4).hex()\n        p=root/(\'rc21-candidate-\'+stamp);p.mkdir(mode=0o700)\n        mu,sd,banks=model;buf=io.BytesIO();np.savez_compressed(buf,mu=mu,sd=sd,**{f\'{k}_{i}\':a for k in banks for i,a in enumerate(banks[k])});raw=buf.getvalue()\n        with (p/\'prototype.npz\').open(\'xb\') as f:f.write(raw)\n        r.update(state=\'completed\',finished=d.iso(time.time()),completed=len(entries),candidate_id=p.name,candidate_sha256=hashlib.sha256(raw).hexdigest(),training_groups={k:len(groups[k]) for k in groups},training_clips=dict(used),skipped=dict(skip),baseline_review_agreement=baseline_all,baseline_missed_targets=dict(missed),holdout=holdout,threshold=THRESHOLD,holdout_policy=\'fixed_postfreeze_utc_halfhour_excluding_shadow_and_reserved\',other_dog_discrimination_available=False)\n        d.atomic_json(p/\'report.json\',r);job.update(state=\'completed\',message=\'Offline candidate and comparative review report ready; live model unchanged\')\n    except Exception as e:\n        r.update(state=\'failed\',finished=d.iso(time.time()));job.update(state=\'failed\',message=str(e)[:300])\n    finally:\n        job[\'finished\']=d.iso(time.time());publish()\n    return r\n'
RC21_WORKER_SHA='23cd3a2bd4ac3485102df81722ed04ef600e34bf78355dfe17b4ef7e96317ceb'

def rc21_module():
    import types
    if hashlib.sha256(RC21_WORKER_CODE.encode()).hexdigest()!=RC21_WORKER_SHA:raise ValueError("Candidate code checksum mismatch")
    m=types.ModuleType("rc21_worker");exec(compile(RC21_WORKER_CODE,"rc21_worker.py","exec"),m.__dict__);return m

# RC22 sensitivity aggregate readback; only bounded aggregate fields.
def rc22_sensitivity(home):
    try:
        raw=sr_read(Path(home)/'BarkPrint-Development','rc22-sensitivity-report.json',256*1024)
        d=json.loads(raw)
        if d.get('algorithm')!='v05-rc22-threshold-v1' or d.get('baseline_sha256')!=SR_MODEL or d.get('state') not in ('running','completed','failed') or any(d.get(k) is not False for k in ('production_ready','official_statistics_changed','identity_validated')):raise ValueError('Invalid candidate provenance')
        out={k:d[k] for k in ('algorithm','state','baseline_sha256','production_ready','official_statistics_changed','identity_validated')}
        for k in ('review_total','active_total','eligible','completed','holdout_selected','calibration_selected'):
            if k in d:
                if type(d[k]) is not int or d[k]<0:raise ValueError('Invalid count')
                out[k]=d[k]
        for k in ('candidate_sha256','review_snapshot_sha256','active_snapshot_sha256'):
            if k in d:
                if not re.fullmatch(r'[a-f0-9]{64}',d[k]):raise ValueError('Invalid fingerprint')
                out[k]=d[k]
        for k in ('training_groups','training_clips','skipped','baseline_missed_targets','calibration_groups','recheck_groups'):
            if k in d:
                if not isinstance(d[k],dict) or len(d[k])>20 or any(not re.fullmatch(r'[a-zA-Z_]{1,50}',x) or type(y) is not int or y<0 for x,y in d[k].items()):raise ValueError('Invalid counts')
                out[k]=d[k]
        def metrics(g,comparison=True):
            if not isinstance(g,dict) or set(g)-{'T','N','O'}:raise ValueError('Invalid metric labels')
            for v in g.values():
                if set(v)!=({'clips','baseline_strong','candidate_strong'} if comparison else {'clips','baseline_strong'}) or any(type(n) is not int or n<0 for n in v.values()) or max(v['baseline_strong'],v.get('candidate_strong',0))>v['clips']:raise ValueError('Invalid metrics')
            return g
        if 'holdout' in d:out['holdout']=metrics(d['holdout'])
        if 'baseline_review_agreement' in d:
            g=d['baseline_review_agreement']
            if set(g)-{'whole_clip','excerpt'}:raise ValueError('Invalid scope')
            out['baseline_review_agreement']={k:metrics(v,False) for k,v in g.items()}
        def point(v,selection=False):
            expected={'model','threshold','targets','detected','noise','false_positives'}|({'reason'} if selection else set())
            if not isinstance(v,dict) or set(v)!=expected or v['model'] not in ('baseline','candidate') or type(v['threshold']) not in (int,float) or v['threshold'] not in (0,.025,.05,.075,.1,.12,.15,.18,.2):raise ValueError('Invalid threshold point')
            if any(type(v[k]) is not int or v[k]<0 for k in ('targets','detected','noise','false_positives')) or v['detected']>v['targets'] or v['false_positives']>v['noise']:raise ValueError('Invalid threshold counts')
            if selection and v['reason'] not in ('insufficient_calibration_support','calibration_only_no_added_false_positives'):raise ValueError('Invalid selection rule')
            return v
        if 'calibration_curve' in d:
            if not isinstance(d['calibration_curve'],list) or len(d['calibration_curve'])!=18:raise ValueError('Invalid calibration curve')
            points=[point(v) for v in d['calibration_curve']]
            if len({(v['model'],v['threshold']) for v in points})!=18 or len({(v['targets'],v['noise']) for v in points})!=1:raise ValueError('Inconsistent curve')
            out['calibration_curve']=points
        for k in ('selection','recheck_baseline','recheck_selected'):
            if k in d:out[k]=point(d[k],k=='selection')
        if d.get('state')=='completed':
            if d.get('prospective_validation_required') is not True:raise ValueError('Missing prospective validation requirement')
            out['prospective_validation_required']=True
            ident=d['candidate_id']
            if not re.fullmatch(r'rc22-candidate-\d{8}T\d{6}Z-[a-f0-9]{8}',ident):raise ValueError('Invalid candidate ID')
            try:model=sr_read(Path(home)/'BarkPrint-Development',ident+'/prototype.npz',32*1024**2)
            except FileNotFoundError:raise ValueError('Missing candidate')
            if hashlib.sha256(model).hexdigest()!=d['candidate_sha256']:raise ValueError('Invalid candidate hash')
            out['candidate_id']=ident;out['reference_threshold']=.15
        return out
    except FileNotFoundError:return {'state':'not_started'}
    except (OSError,ValueError,TypeError,KeyError,AttributeError):return {'state':'unavailable'}


RC22_WORKER_CODE='"""RC22: offline sensitivity optimization. No production or evidence writes."""\nimport collections, hashlib, io, json, math, os, shutil, time, wave\nfrom pathlib import Path\nALGORITHM=\'v05-rc22-threshold-v1\'\nREPORT=\'rc22-sensitivity-report.json\'\nRATE=48000\nCUTOFF=1797460150 # post frozen baseline, 2026-12-16 22:29:10 UTC\nTHRESHOLD=.15\nTHRESHOLDS=(0.,.025,.05,.075,.1,.12,.15,.18,.2)\n\ndef held_group(start):\n    return int(hashlib.sha256((\'rc21-holdout-halfhour-v1:\'+str(int(start//1800))).encode()).hexdigest(),16)%3==0\n\ndef calibration_group(start):\n    # RC21\'s previously disclosed holdout remains a retrospective recheck,\n    # never used for calibration or training. A separate hash assigns calibration.\n    return not held_group(start) and int(hashlib.sha256((\'rc22-calibration-halfhour-v1:\'+str(int(start//1800))).encode()).hexdigest(),16)%3==0\n\ndef curve(rows):\n    out=[]\n    for name,j in ((\'baseline\',1),(\'candidate\',2)):\n        for threshold in THRESHOLDS:\n            t=[x for x in rows if x[0]==\'T\'];n=[x for x in rows if x[0]==\'N\']\n            out.append({\'model\':name,\'threshold\':threshold,\'targets\':len(t),\'detected\':sum(x[j]>=threshold for x in t),\'noise\':len(n),\'false_positives\':sum(x[j]>=threshold for x in n)})\n    return out\n\ndef choose(rows):\n    # Select using calibration only, require sampling from >=3 independent time\n    # groups per class, never increase false positives over baseline .15.\n    points=curve(rows)\n    current=next(x for x in points if x[\'model\']==\'baseline\' and x[\'threshold\']==THRESHOLD)\n    if current[\'targets\']<8 or current[\'noise\']<20 or any(len({x[3] for x in rows if x[0]==k})<3 for k in (\'T\',\'N\')):\n        return dict(current,reason=\'insufficient_calibration_support\')\n    feasible=[p for p in points if p[\'false_positives\']<=current[\'false_positives\']]\n    best=max(feasible,key=lambda p:(p[\'detected\'],-p[\'false_positives\'],p[\'model\']==\'baseline\',-abs(p[\'threshold\']-THRESHOLD)))\n    return dict(best,reason=\'calibration_only_no_added_false_positives\')\n\ndef extract_windows(pcm,extract,region=None):\n    import numpy as np\n    from scipy import signal\n    n=len(pcm); block=4*RATE;hop=RATE//4\n    starts=list(range(0,max(0,n-block+1),2*RATE));tail=((n-block)//hop)*hop\n    if tail>=0 and (not starts or tail>starts[-1]):starts.append(tail)\n    rows={}\n    for base in starts:\n        if region is not None and (base+4*RATE<=region[0] or base+RATE+RATE//2>=region[1]):continue\n        f,levels,t=extract(signal.resample_poly(pcm[base:base+block].astype(np.float32)/32768,1,3))\n        for i,a in enumerate(t):\n            pos=base+round(float(a)*RATE)\n            if 2<a+.5<=4+1e-7 and pos+RATE//2<=n and (region is None or region[0]<=pos and pos+RATE//2<=region[1]):rows.setdefault(pos,(f[i],levels[i]))\n    pos=np.array(sorted(rows),dtype=np.int64)\n    return pos,np.array([rows[x][0] for x in pos],dtype=np.float32).reshape(-1,64),np.array([rows[x][1] for x in pos])\n\ndef margins(f,model):\n    import numpy as np\n    from scipy.spatial.distance import cdist\n    mu,sd,banks=model;x=np.clip((f-mu)/sd,-8,8)\n    def dist(k):\n        v=np.stack([cdist(x,a).min(axis=1) for a in banks[k]],axis=1)\n        return np.partition(v,2,axis=1)[:,:3].mean(axis=1)\n    n=dist(\'N\');t=dist(\'T\')\n    if \'O\' in banks:t=np.minimum(t,dist(\'O\'))\n    return (n-t)/(n+t+1e-9)\n\ndef select_train(d,r,label,pos,features,levels,old,active=False):\n    import numpy as np\n    marks=[]\n    if not active:\n        notes=r.get(\'notes\',\'\')\n        if notes.startswith(d.V_SOUND_PREFIX):\n            d.v_check_sound_events(notes,r[\'end\']-r[\'start\'])\n            marks=[(int(x.split(\'=\')[0])*RATE//10,x.split(\'=\')[1]) for x in notes.split(\'\\n\',1)[0][len(d.V_SOUND_PREFIX):-1].split(\';\')]\n    if active:\n        a,b=r[\'excerpt_start_frame\'],r[\'excerpt_end_frame\']\n        if not all(type(x) is int for x in (a,b)) or not 0<=a<b or b-a>3*RATE:raise ValueError(\'Invalid excerpt bounds\')\n        ix=np.flatnonzero((pos>=a)&(pos+RATE//2<=b))\n    else:ix=np.arange(len(pos))\n    result={}\n    # Explicit target markers anchor event windows. Never infer negatives from\n    # background of a target recording or treat other dogs as environmental noise.\n    target=[p for p,k in marks if k==\'target\']\n    ambiguous=any(k in (\'target\',\'other_dog\',\'unsure_dog\') for p,k in marks)\n    if target:\n        chosen=sorted({i for p in target for i in ix if pos[i]<=p+RATE//4 and pos[i]+RATE//2>=p})\n        if chosen:result[\'T\']=features[chosen][:96]\n    elif label==\'T\' and not ambiguous and len(ix) and (active or r.get(\'provenance\',{}).get(\'suggested_decision\')!=\'no\'):\n        # Weak positive bag: keep only strongest few nominated windows; do not\n        # label the whole clip or excerpt as barking. Include one loud window\n        # to avoid copying the frozen detector\'s mistakes exclusively.\n        rank=ix[np.argsort(old[ix])[-min(4,len(ix)):]]\n        loud=ix[np.argmax(levels[ix])]\n        result[\'T\']=features[np.unique(np.r_[rank,loud])]\n    if label==\'N\' and not ambiguous and len(ix):\n        # Hard negatives plus temporal coverage, bounded per clip.\n        hard=ix[np.argsort(old[ix])[-min(16,len(ix)):]]\n        spread=ix[np.linspace(0,len(ix)-1,min(16,len(ix)),dtype=int)]\n        result[\'N\']=features[np.unique(np.r_[hard,spread])]\n    return result\n\ndef train(groups):\n    import numpy as np\n    if any(len(groups[k])<3 for k in (\'T\',\'N\')):raise ValueError(\'Insufficient distinct episode groups\')\n    arrays={k:[np.concatenate(v)[:96] for _,v in sorted(groups[k].items())] for k in (\'T\',\'N\')}\n    joined=np.concatenate([a for k in arrays for a in arrays[k]])\n    mu=joined.mean(0);sd=np.maximum(joined.std(0),1e-4)\n    banks={k:[np.clip((a-mu)/sd,-8,8) for a in arrays[k]] for k in arrays}\n    return mu,sd,banks\n\ndef count_scores(buckets,label,old,new=None):\n    if label not in (\'T\',\'N\',\'O\'):return\n    v=buckets.setdefault(label,{\'clips\':0,\'baseline_strong\':0})\n    v[\'clips\']+=1;v[\'baseline_strong\']+=int(old>=THRESHOLD)\n    if new is not None:v[\'candidate_strong\']=v.get(\'candidate_strong\',0)+int(new>=THRESHOLD)\n\ndef run(d,core,home,check_live=True):\n    import numpy as np\n    root=home/\'BarkPrint-Development\';m=d.historical_module();m.safe_private(root)\n    job={\'state\':\'running\',\'operation\':\'rc22_sensitivity\',\'started\':d.iso(time.time()),\'message\':\'Preparing review snapshot\'}\n    r={\'state\':\'running\',\'algorithm\':ALGORITHM,\'baseline_sha256\':d.SR_MODEL,\'production_ready\':False,\'official_statistics_changed\':False,\'identity_validated\':False,\'started\':job[\'started\']}\n    def publish():\n        d.atomic_json(root/REPORT,r);d.atomic_json(root/\'browser-training.json\',job)\n    def guard():\n        if shutil.disk_usage(root).free<20*1024**3:raise ValueError(\'Disk reserve reached\')\n        if check_live:\n            d.management_web.m.check_protection(home/\'BarkMonitor\')\n            w=d.sr_health(home/\'BarkPrint-Live\')\n            if not w or not w.get(\'fresh_running_report\') or w.get(\'errors\') or w.get(\'dropped_blocks\') or w.get(\'audit_errors\'):raise ValueError(\'Live capture unhealthy\')\n    try:\n        guard();publish()\n        dv=d.DogValidation(home/\'BarkMonitor\',home/\'BarkPrint-Live\')\n        inv=dv.inventory(force=True,historical=True)\n        if any(e.startswith((\'Original session \',\'Original inventory:\')) for e in dv.errors):raise ValueError(\'Original inventory incomplete\')\n        reviews=d.v_labels(dv.root)[\'reviews\'];active=d.active_store(home)[\'labels\']\n        r.update(review_total=len(reviews),active_total=len(active),review_snapshot_sha256=hashlib.sha256(json.dumps(reviews,sort_keys=True).encode()).hexdigest(),active_snapshot_sha256=hashlib.sha256(json.dumps(active,sort_keys=True).encode()).hexdigest())\n        reserved=d.merge(dv.historical_withheld+[(x[\'start\']-120,x[\'end\']+120) for x in inv.values() if d.sr_reserved(x)]+[(x[\'start\']-120,x[\'end\']+120) for x in reviews.values() if x.get(\'provenance\',{}).get(\'queue_mode\')==\'independent\'])\n        def intersects(x,intervals):return any(a<x[\'end\'] and b>x[\'start\'] for a,b in intervals)\n        entries=[];skip=collections.Counter()\n        for is_active,rows in ((False,reviews.values()),(True,active.values())):\n            for v in rows:\n                x=inv.get(v[\'id\'])\n                if not x or x[\'sha256\']!=v[\'sha256\']:skip[\'unavailable_or_withheld\']+=1;continue\n                if intersects(x,reserved):skip[\'reserved\']+=1;continue\n                if v[\'label\']==\'U\':skip[\'unsure\']+=1;continue\n                entries.append((dict(v,start=x[\'start\'],end=x[\'end\'],source=x[\'source\']),is_active,x))\n        # Fixed UTC half-hour partition, selected without label or score; quarantine\n        # 120 s around every holdout clip and remove matching hashes.\n        def partition(v,active,x):\n            if x[\'start\']<CUTOFF:return \'train\'\n            if held_group(x[\'start\']):role=\'recheck\'\n            elif calibration_group(x[\'start\']):role=\'calibration\'\n            else:return \'train\'\n            # Model-selected excerpts and shadow suggestions are never used to\n            # optimize threshold or as independent test data.\n            if active or x[\'source\']==\'shadow\' or v.get(\'provenance\',{}).get(\'queue_mode\') in (\'suggested\',\'independent\') or v[\'label\'] not in (\'T\',\'N\'):return \'excluded\'\n            return role\n        holds=[x for v,a,x in entries if partition(v,a,x)==\'recheck\']\n        calibrations=[x for v,a,x in entries if partition(v,a,x)==\'calibration\']\n        # Embargo entire time group, overlap and hashes across all three partitions.\n        recheck_guard=d.merge([(x[\'start\']-120,x[\'end\']+120) for x in holds])\n        recheck_hashes={x[\'sha256\'] for x in holds}\n        protected=d.merge([(x[\'start\']-120,x[\'end\']+120) for x in holds+calibrations])\n        held_hashes={x[\'sha256\'] for x in holds+calibrations}\n        groups={k:collections.defaultdict(list) for k in (\'T\',\'N\')}; baseline=core.load_model(home,d.SR_MODEL)\n        test=[];cal=[];seen_train=set();seen_test=set();seen_cal=set();baseline_all={};used=collections.Counter();missed=collections.Counter()\n        r.update(eligible=len(entries),completed=0,holdout_selected=len(holds),calibration_selected=len(calibrations))\n        for i,(v,a,x) in enumerate(entries):\n            if i%5==0:guard()\n            role=partition(v,a,x)\n            try:\n                raw=dv.verified(x)\n                with wave.open(io.BytesIO(raw),\'rb\') as w:pcm=np.frombuffer(w.readframes(w.getnframes()),dtype=\'<i2\')\n            except (OSError,ValueError,EOFError,wave.Error):\n                skip[\'verification_failed\']+=1;continue\n            region=(v["excerpt_start_frame"],v["excerpt_end_frame"]) if a else None\n            pos,f,levels=extract_windows(pcm,core.extract,region)\n            if not len(pos):skip[\'unscorable\']+=1;r[\'completed\']=i+1;continue\n            old=margins(f,baseline)\n            if a:\n                ix=(pos>=v[\'excerpt_start_frame\'])&(pos+RATE//2<=v[\'excerpt_end_frame\'])\n                if not ix.any():skip[\'unscorable_excerpt\']+=1;continue\n                score=float(old[ix].max())\n            else:score=float(old.max())\n            count_scores(baseline_all.setdefault(\'excerpt\' if a else \'whole_clip\',{}),v[\'label\'],score)\n            if v[\'label\']==\'T\' and score<THRESHOLD:missed[\'excerpt\' if a else \'whole_clip\']+=1; missed[\'near_threshold\' if score>=.05 else \'low_positive\' if score>=0 else \'negative_margin\']+=1\n            if role==\'recheck\':\n                if x[\'sha256\'] not in seen_test:\n                    test.append((v[\'label\'],f,score,int(x[\'start\']//1800)));seen_test.add(x[\'sha256\'])\n            elif role==\'calibration\':\n                if x[\'sha256\'] not in seen_cal and x[\'sha256\'] not in recheck_hashes and not intersects(x,recheck_guard):\n                    cal.append((v[\'label\'],f,score,int(x[\'start\']//1800)));seen_cal.add(x[\'sha256\'])\n                else:skip[\'calibration_recheck_overlap\']+=1\n            elif role==\'train\' and x[\'sha256\'] not in held_hashes and not intersects(x,protected) and x[\'sha256\'] not in seen_train:\n                selected=select_train(d,v,v[\'label\'],pos,f,levels,old,a)\n                for k,vals in selected.items():groups[k][int(x[\'start\']//300)].append(vals);used[k]+=1\n                if selected:seen_train.add(x[\'sha256\'])\n            else:skip[\'duplicate_or_holdout_overlap\']+=1\n            r[\'completed\']=i+1\n            if (i+1)%5==0:\n                job[\'message\']=f\'Analyzing reviewed clips {i+1}/{len(entries)}\';publish()\n        r.update(completed=len(entries),training_groups={k:len(groups[k]) for k in groups},training_clips=dict(used),skipped=dict(skip),baseline_review_agreement=baseline_all,baseline_missed_targets=dict(missed));publish()\n        guard();job[\'message\']=\'Training expanded candidate and comparing thresholds on calibration data\';publish()\n        model=train(groups)\n        def scored(samples):\n            out=[]\n            for i,(label,f,score,group) in enumerate(samples):\n                if i%10==0:guard()\n                out.append((label,score,float(margins(f,model).max()),group))\n            return out\n        cal_scores=scored(cal);selection=choose(cal_scores)\n        r.update(calibration_curve=curve(cal_scores),selection=selection,calibration_groups={k:len({x[3] for x in cal_scores if x[0]==k}) for k in (\'T\',\'N\')})\n        job[\'message\']=\'Checking selected configuration against retrospective holdout\';publish()\n        test_scores=scored(test);holdout={}\n        for label,old,new,g in test_scores:count_scores(holdout,label,old,new)\n        current=next(x for x in curve(test_scores) if x[\'model\']==\'baseline\' and x[\'threshold\']==THRESHOLD)\n        selected=next(x for x in curve(test_scores) if x[\'model\']==selection[\'model\'] and x[\'threshold\']==selection[\'threshold\'])\n        # The recheck is not prospective, and the selected point is not approved\n        # for production even if it appears better on these reviewed clips.\n        r.update(recheck_baseline=current,recheck_selected=selected,recheck_groups={k:len({x[3] for x in test_scores if x[0]==k}) for k in (\'T\',\'N\')},prospective_validation_required=True)\n        # Separate immutable candidate; never overwrite the frozen model or\n        # expose blind sample scores.\n        stamp=time.strftime(\'%Y%m%dT%H%M%SZ\',time.gmtime())+\'-\'+os.urandom(4).hex()\n        p=root/(\'rc22-candidate-\'+stamp);p.mkdir(mode=0o700)\n        mu,sd,banks=model;buf=io.BytesIO();np.savez_compressed(buf,mu=mu,sd=sd,**{f\'{k}_{i}\':a for k in banks for i,a in enumerate(banks[k])});raw=buf.getvalue()\n        with (p/\'prototype.npz\').open(\'xb\') as f:f.write(raw)\n        r.update(state=\'completed\',finished=d.iso(time.time()),completed=len(entries),candidate_id=p.name,candidate_sha256=hashlib.sha256(raw).hexdigest(),training_groups={k:len(groups[k]) for k in groups},training_clips=dict(used),skipped=dict(skip),baseline_review_agreement=baseline_all,baseline_missed_targets=dict(missed),holdout=holdout,threshold=THRESHOLD,holdout_policy=\'rc21_retrospective_recheck_separate_rc22_calibration\',other_dog_discrimination_available=False)\n        d.atomic_json(p/\'report.json\',r);job.update(state=\'completed\',message=\'Offline candidate and threshold comparison ready; live model unchanged\')\n    except Exception as e:\n        r.update(state=\'failed\',finished=d.iso(time.time()));job.update(state=\'failed\',message=str(e)[:300])\n    finally:\n        job[\'finished\']=d.iso(time.time());publish()\n    return r\n'
RC22_WORKER_SHA='f2eb5ccd2422dca2662620c93a8959ecccb0e8a80e3447ea309bfaf4961a3ec5'

def rc22_module():
    import types
    if hashlib.sha256(RC22_WORKER_CODE.encode()).hexdigest()!=RC22_WORKER_SHA:raise ValueError("Sensitivity code checksum mismatch")
    m=types.ModuleType("rc22_worker");exec(compile(RC22_WORKER_CODE,"rc22_worker.py","exec"),m.__dict__);return m

# RC23 cross-validation bounded aggregate readback.
def rc23_crossval(home):
    try:
        raw=sr_read(Path(home)/'BarkPrint-Development','rc23-cross-validation-report.json',256*1024)
        d=json.loads(raw)
        if d.get('algorithm')!='v05-rc23-groupcv-v1' or d.get('baseline_sha256')!=SR_MODEL or d.get('state') not in ('running','completed','failed') or any(d.get(k) is not False for k in ('production_ready','official_statistics_changed','identity_validated')):raise ValueError('Invalid CV provenance')
        out={k:d[k] for k in ('algorithm','state','baseline_sha256','production_ready','official_statistics_changed','identity_validated')}
        for k in ('review_total','active_total','eligible','completed','holdout_selected','development_entries','recheck_entries','development_groups','pre_freeze_development_eval','folds_completed'):
            if k in d:
                if type(d[k]) is not int or d[k]<0:raise ValueError('Invalid count')
                out[k]=d[k]
        for k in ('candidate_sha256','review_snapshot_sha256','active_snapshot_sha256'):
            if k in d:
                if not re.fullmatch(r'[a-f0-9]{64}',d[k]):raise ValueError('Invalid fingerprint')
                out[k]=d[k]
        for k in ('training_groups','skipped','cv_groups'):
            if k in d:
                if not isinstance(d[k],dict) or len(d[k])>20 or any(not re.fullmatch(r'[a-zA-Z_]{1,50}',x) or type(y) is not int or y<0 for x,y in d[k].items()):raise ValueError('Invalid counts')
                out[k]=d[k]
        def point(v,selection=False):
            expected={'model','threshold','targets','detected','noise','false_positives'}|({'reason'} if selection else set())
            if not isinstance(v,dict) or set(v)!=expected or v['model'] not in ('baseline','candidate') or type(v['threshold']) not in (int,float) or v['threshold'] not in (0,.025,.05,.075,.1,.12,.15,.18,.2):raise ValueError('Invalid CV point')
            if any(type(v[k]) is not int or v[k]<0 for k in ('targets','detected','noise','false_positives')) or v['detected']>v['targets'] or v['false_positives']>v['noise']:raise ValueError('Invalid CV counts')
            if selection and v['reason'] not in ('insufficient_crossval_support','crossval_no_scope_regression'):raise ValueError('Invalid selection rule')
            return v
        if 'curves' in d:
            if set(d['curves'])!={'combined','whole_clip','excerpt'}:raise ValueError('Invalid CV scope')
            out['curves']={}
            for k,rows in d['curves'].items():
                if not isinstance(rows,list) or len(rows)!=18:raise ValueError('Invalid CV curve')
                p=[point(v) for v in rows]
                if len({(v['model'],v['threshold']) for v in p})!=18 or len({(v['targets'],v['noise']) for v in p})!=1:raise ValueError('Inconsistent curve')
                out['curves'][k]=p
        if 'fold_summary' in d:
            fs=d['fold_summary']
            if not isinstance(fs,list) or len(fs)!=5 or any(set(x)!={'fold','train_groups','test_groups','targets','noise'} or any(type(v) is not int or v<0 for v in x.values()) for x in fs) or {x['fold'] for x in fs}!=set(range(1,6)):raise ValueError('Invalid fold summary')
            out['fold_summary']=fs
        for k in ('selection','recheck_baseline','recheck_selected'):
            if k in d:out[k]=point(d[k],k=='selection')
        if d.get('state')=='completed':
            if d.get('prospective_validation_required') is not True:raise ValueError('Missing prospective requirement')
            out['prospective_validation_required']=True
            ident=d['candidate_id']
            if not re.fullmatch(r'rc23-candidate-\d{8}T\d{6}Z-[a-f0-9]{8}',ident):raise ValueError('Invalid candidate ID')
            try:model=sr_read(Path(home)/'BarkPrint-Development',ident+'/prototype.npz',32*1024**2)
            except FileNotFoundError:raise ValueError('Missing candidate')
            if hashlib.sha256(model).hexdigest()!=d['candidate_sha256']:raise ValueError('Invalid candidate hash')
            out['candidate_id']=ident
        return out
    except FileNotFoundError:return {'state':'not_started'}
    except (OSError,ValueError,TypeError,KeyError,AttributeError):return {'state':'unavailable'}


RC23_WORKER_CODE='"""RC23: grouped cross-validation. No production or evidence writes."""\nimport collections, hashlib, io, json, math, os, shutil, time, wave\nfrom pathlib import Path\nALGORITHM=\'v05-rc23-groupcv-v1\'\nREPORT=\'rc23-cross-validation-report.json\'\nRATE=48000\nCUTOFF=1797460150 # post frozen baseline, 2026-12-16 22:29:10 UTC\nTHRESHOLD=.15\nTHRESHOLDS=(0.,.025,.05,.075,.1,.12,.15,.18,.2)\n\ndef held_group(start):\n    return int(hashlib.sha256((\'rc21-holdout-halfhour-v1:\'+str(int(start//1800))).encode()).hexdigest(),16)%3==0\n\ndef calibration_group(start):\n    # RC21\'s previously disclosed holdout remains a retrospective recheck,\n    # never used for calibration or training. A separate hash assigns calibration.\n    return not held_group(start) and int(hashlib.sha256((\'rc22-calibration-halfhour-v1:\'+str(int(start//1800))).encode()).hexdigest(),16)%3==0\n\ndef curve(rows):\n    out=[]\n    for name,j in ((\'baseline\',1),(\'candidate\',2)):\n        for threshold in THRESHOLDS:\n            t=[x for x in rows if x[0]==\'T\'];n=[x for x in rows if x[0]==\'N\']\n            out.append({\'model\':name,\'threshold\':threshold,\'targets\':len(t),\'detected\':sum(x[j]>=threshold for x in t),\'noise\':len(n),\'false_positives\':sum(x[j]>=threshold for x in n)})\n    return out\n\ndef choose(rows):\n    # Select using calibration only, require sampling from >=3 independent time\n    # groups per class, never increase false positives over baseline .15.\n    points=curve(rows)\n    current=next(x for x in points if x[\'model\']==\'baseline\' and x[\'threshold\']==THRESHOLD)\n    if current[\'targets\']<8 or current[\'noise\']<20 or any(len({x[3] for x in rows if x[0]==k})<3 for k in (\'T\',\'N\')):\n        return dict(current,reason=\'insufficient_calibration_support\')\n    feasible=[p for p in points if p[\'false_positives\']<=current[\'false_positives\']]\n    best=max(feasible,key=lambda p:(p[\'detected\'],-p[\'false_positives\'],p[\'model\']==\'baseline\',-abs(p[\'threshold\']-THRESHOLD)))\n    return dict(best,reason=\'calibration_only_no_added_false_positives\')\n\ndef extract_windows(pcm,extract,region=None):\n    import numpy as np\n    from scipy import signal\n    n=len(pcm); block=4*RATE;hop=RATE//4\n    starts=list(range(0,max(0,n-block+1),2*RATE));tail=((n-block)//hop)*hop\n    if tail>=0 and (not starts or tail>starts[-1]):starts.append(tail)\n    rows={}\n    for base in starts:\n        if region is not None and (base+4*RATE<=region[0] or base+RATE+RATE//2>=region[1]):continue\n        f,levels,t=extract(signal.resample_poly(pcm[base:base+block].astype(np.float32)/32768,1,3))\n        for i,a in enumerate(t):\n            pos=base+round(float(a)*RATE)\n            if 2<a+.5<=4+1e-7 and pos+RATE//2<=n and (region is None or region[0]<=pos and pos+RATE//2<=region[1]):rows.setdefault(pos,(f[i],levels[i]))\n    pos=np.array(sorted(rows),dtype=np.int64)\n    return pos,np.array([rows[x][0] for x in pos],dtype=np.float32).reshape(-1,64),np.array([rows[x][1] for x in pos])\n\ndef margins(f,model):\n    import numpy as np\n    from scipy.spatial.distance import cdist\n    mu,sd,banks=model;x=np.clip((f-mu)/sd,-8,8)\n    def dist(k):\n        v=np.stack([cdist(x,a).min(axis=1) for a in banks[k]],axis=1)\n        return np.partition(v,2,axis=1)[:,:3].mean(axis=1)\n    n=dist(\'N\');t=dist(\'T\')\n    if \'O\' in banks:t=np.minimum(t,dist(\'O\'))\n    return (n-t)/(n+t+1e-9)\n\ndef select_train(d,r,label,pos,features,levels,old,active=False):\n    import numpy as np\n    marks=[]\n    if not active:\n        notes=r.get(\'notes\',\'\')\n        if notes.startswith(d.V_SOUND_PREFIX):\n            d.v_check_sound_events(notes,r[\'end\']-r[\'start\'])\n            marks=[(int(x.split(\'=\')[0])*RATE//10,x.split(\'=\')[1]) for x in notes.split(\'\\n\',1)[0][len(d.V_SOUND_PREFIX):-1].split(\';\')]\n    if active:\n        a,b=r[\'excerpt_start_frame\'],r[\'excerpt_end_frame\']\n        if not all(type(x) is int for x in (a,b)) or not 0<=a<b or b-a>3*RATE:raise ValueError(\'Invalid excerpt bounds\')\n        ix=np.flatnonzero((pos>=a)&(pos+RATE//2<=b))\n    else:ix=np.arange(len(pos))\n    result={}\n    # Explicit target markers anchor event windows. Never infer negatives from\n    # background of a target recording or treat other dogs as environmental noise.\n    target=[p for p,k in marks if k==\'target\']\n    ambiguous=any(k in (\'target\',\'other_dog\',\'unsure_dog\') for p,k in marks)\n    if target:\n        chosen=sorted({i for p in target for i in ix if pos[i]<=p+RATE//4 and pos[i]+RATE//2>=p})\n        if chosen:result[\'T\']=features[chosen][:96]\n    elif label==\'T\' and not ambiguous and len(ix) and (active or r.get(\'provenance\',{}).get(\'suggested_decision\')!=\'no\'):\n        # Weak positive bag: keep only strongest few nominated windows; do not\n        # label the whole clip or excerpt as barking. Include one loud window\n        # to avoid copying the frozen detector\'s mistakes exclusively.\n        rank=ix[np.argsort(old[ix])[-min(4,len(ix)):]]\n        loud=ix[np.argmax(levels[ix])]\n        result[\'T\']=features[np.unique(np.r_[rank,loud])]\n    if label==\'N\' and not ambiguous and len(ix):\n        # Hard negatives plus temporal coverage, bounded per clip.\n        hard=ix[np.argsort(old[ix])[-min(16,len(ix)):]]\n        spread=ix[np.linspace(0,len(ix)-1,min(16,len(ix)),dtype=int)]\n        result[\'N\']=features[np.unique(np.r_[hard,spread])]\n    return result\n\ndef train(groups):\n    import numpy as np\n    if any(len(groups[k])<3 for k in (\'T\',\'N\')):raise ValueError(\'Insufficient distinct episode groups\')\n    arrays={k:[np.concatenate(v)[:96] for _,v in sorted(groups[k].items())] for k in (\'T\',\'N\')}\n    joined=np.concatenate([a for k in arrays for a in arrays[k]])\n    mu=joined.mean(0);sd=np.maximum(joined.std(0),1e-4)\n    banks={k:[np.clip((a-mu)/sd,-8,8) for a in arrays[k]] for k in arrays}\n    return mu,sd,banks\n\ndef count_scores(buckets,label,old,new=None):\n    if label not in (\'T\',\'N\',\'O\'):return\n    v=buckets.setdefault(label,{\'clips\':0,\'baseline_strong\':0})\n    v[\'clips\']+=1;v[\'baseline_strong\']+=int(old>=THRESHOLD)\n    if new is not None:v[\'candidate_strong\']=v.get(\'candidate_strong\',0)+int(new>=THRESHOLD)\n\nFOLDS=5\n\ndef components(rows):\n    # Connected components: identical content, same half-hour bin, or close\n    # recording intervals. No duplicate or correlated interval can span folds.\n    parents=list(range(len(rows)))\n    def root(i):\n        while parents[i]!=i:parents[i]=parents[parents[i]];i=parents[i]\n        return i\n    def join(i,j):\n        a,b=root(i),root(j)\n        if a!=b:parents[max(a,b)]=min(a,b)\n    hashes={};bins={}\n    for i,x in enumerate(rows):\n        for key,table in ((x[\'sha256\'],hashes),(int(x[\'start\']//1800),bins)):\n            if key in table:join(i,table[key])\n            else:table[key]=i\n    ordered=sorted(range(len(rows)),key=lambda i:rows[i][\'start\'])\n    anchor=None;end=-float(\'inf\')\n    for i in ordered:\n        x=rows[i]\n        if anchor is not None and x[\'start\']<=end+120:join(i,anchor)\n        else:anchor=i\n        end=max(end,x[\'end\'])\n    groups=collections.defaultdict(list)\n    for i in range(len(rows)):groups[root(i)].append(i)\n    return list(groups.values())\n\ndef assign_folds(rows,groups):\n    # Label-stratified group allocation, deterministic, independent of scores.\n    # Fold quality reported by label and group; weak folds are not silently used.\n    totals={k:sum(x[\'eval\'] and x[\'label\']==k for x in rows) for k in (\'T\',\'N\')}\n    counts=[dict(T=0,N=0,n=0) for _ in range(FOLDS)]\n    out={}\n    def group_counts(g):\n        return {k:sum(rows[i][\'eval\'] and rows[i][\'label\']==k for i in g) for k in (\'T\',\'N\')}\n    def weight(g):\n        q=group_counts(g);return max(q[k]/max(1,totals[k]) for k in q)\n    for g in sorted(groups,key=lambda v:(-weight(v),-len(v),min(rows[i][\'start\'] for i in v))):\n        q=group_counts(g)\n        # Minimize squared normalized count increase across each class and size.\n        def cost(j):\n            return sum(((counts[j][k]+q[k])**2-counts[j][k]**2)/max(1,totals[k])**2 for k in q)+.15*((counts[j][\'n\']+len(g))**2-counts[j][\'n\']**2)/max(1,len(rows))**2\n        j=min(range(FOLDS),key=lambda x:(cost(x),counts[x][\'n\'],x))\n        for i in g:out[i]=j\n        for k in q:counts[j][k]+=q[k]\n        counts[j][\'n\']+=len(g)\n    return out\n\ndef build_groups(rows,indices):\n    groups={k:collections.defaultdict(list) for k in (\'T\',\'N\')};seen=set()\n    for i in indices:\n        x=rows[i]\n        if x[\'sha256\'] in seen:continue\n        for k,vals in x[\'train\'].items():groups[k][int(x[\'start\']//300)].append(vals)\n        if x[\'train\']:seen.add(x[\'sha256\'])\n    return groups\n\ndef scope_curves(rows):\n    return {k:curve([x for x in rows if x[4]==k]) for k in (\'whole_clip\',\'excerpt\')}|{\'combined\':curve(rows)}\n\ndef select_cv(scopes,rows):\n    baseline=next(v for v in scopes[\'combined\'] if v[\'model\']==\'baseline\' and v[\'threshold\']==THRESHOLD)\n    groups={k:len({x[3] for x in rows if x[0]==k}) for k in (\'T\',\'N\')}\n    if baseline[\'targets\']<12 or baseline[\'noise\']<30 or min(groups.values())<4:\n        return dict(baseline,reason=\'insufficient_crossval_support\')\n    # Development scope gates prevent aggregate gains from hiding degradation\n    # in whole clips or excerpts. Never add false positives in either scope.\n    def feasible(p):\n        for scope in (\'whole_clip\',\'excerpt\'):\n            v=next(x for x in scopes[scope] if x[\'model\']==p[\'model\'] and x[\'threshold\']==p[\'threshold\'])\n            b=next(x for x in scopes[scope] if x[\'model\']==\'baseline\' and x[\'threshold\']==THRESHOLD)\n            if v[\'false_positives\']>b[\'false_positives\'] or v[\'detected\']<b[\'detected\']:return False\n        return True\n    best=max((p for p in scopes[\'combined\'] if feasible(p)),key=lambda p:(p[\'detected\'],-p[\'false_positives\'],p[\'model\']==\'baseline\',-abs(p[\'threshold\']-THRESHOLD)))\n    return dict(best,reason=\'crossval_no_scope_regression\')\n\ndef run(d,core,home,check_live=True):\n    import numpy as np\n    root=home/\'BarkPrint-Development\';m=d.historical_module();m.safe_private(root)\n    job={\'state\':\'running\',\'operation\':\'rc23_crossval\',\'started\':d.iso(time.time()),\'message\':\'Preparing grouped review snapshot\'}\n    r={\'state\':\'running\',\'algorithm\':ALGORITHM,\'baseline_sha256\':d.SR_MODEL,\'production_ready\':False,\'official_statistics_changed\':False,\'identity_validated\':False,\'started\':job[\'started\']}\n    def publish():\n        d.atomic_json(root/REPORT,r);d.atomic_json(root/\'browser-training.json\',job)\n    def guard():\n        if shutil.disk_usage(root).free<20*1024**3:raise ValueError(\'Disk reserve reached\')\n        if check_live:\n            d.management_web.m.check_protection(home/\'BarkMonitor\')\n            w=d.sr_health(home/\'BarkPrint-Live\')\n            if not w or not w.get(\'fresh_running_report\') or w.get(\'errors\') or w.get(\'dropped_blocks\') or w.get(\'audit_errors\'):raise ValueError(\'Live capture unhealthy\')\n    try:\n        guard();publish()\n        dv=d.DogValidation(home/\'BarkMonitor\',home/\'BarkPrint-Live\')\n        inv=dv.inventory(force=True,historical=True)\n        if any(e.startswith((\'Original session \',\'Original inventory:\')) for e in dv.errors):raise ValueError(\'Original inventory incomplete\')\n        reviews=d.v_labels(dv.root)[\'reviews\'];active=d.active_store(home)[\'labels\']\n        r.update(review_total=len(reviews),active_total=len(active),review_snapshot_sha256=hashlib.sha256(json.dumps(reviews,sort_keys=True).encode()).hexdigest(),active_snapshot_sha256=hashlib.sha256(json.dumps(active,sort_keys=True).encode()).hexdigest())\n        reserved=d.merge(dv.historical_withheld+[(x[\'start\']-120,x[\'end\']+120) for x in inv.values() if d.sr_reserved(x)]+[(x[\'start\']-120,x[\'end\']+120) for x in reviews.values() if x.get(\'provenance\',{}).get(\'queue_mode\')==\'independent\'])\n        def intersects(x,intervals):return any(a<x[\'end\'] and b>x[\'start\'] for a,b in intervals)\n        entries=[];skip=collections.Counter()\n        for a,records in ((False,reviews.values()),(True,active.values())):\n            for v in records:\n                x=inv.get(v[\'id\'])\n                if not x or x[\'sha256\']!=v[\'sha256\']:skip[\'unavailable_or_withheld\']+=1;continue\n                if intersects(x,reserved):skip[\'reserved\']+=1;continue\n                if v[\'label\'] not in (\'T\',\'N\'):skip[\'other_or_unsure\']+=1;continue\n                entries.append((dict(v,start=x[\'start\'],end=x[\'end\'],source=x[\'source\']),a,x))\n        def is_recheck(v,a,x):\n            return not a and x[\'start\']>=CUTOFF and held_group(x[\'start\']) and x[\'source\']!=\'shadow\' and v.get(\'provenance\',{}).get(\'queue_mode\') not in (\'suggested\',\'independent\')\n        hold=[x for v,a,x in entries if is_recheck(v,a,x)]\n        hold_guard=d.merge([(x[\'start\']-120,x[\'end\']+120) for x in hold])\n        hold_hash={x[\'sha256\'] for x in hold}\n        baseline=core.load_model(home,d.SR_MODEL);dev=[];test=[];seen=set();seen_test=set();memory=0\n        r.update(eligible=len(entries),completed=0,holdout_selected=len(hold),folds_completed=0)\n        for i,(v,a,x) in enumerate(entries):\n            if i%5==0:guard()\n            is_test=is_recheck(v,a,x)\n            if not is_test and (x[\'sha256\'] in hold_hash or intersects(x,hold_guard) or (x[\'start\']>=CUTOFF and held_group(x[\'start\']))):skip[\'recheck_embargo\']+=1;continue\n            if x[\'sha256\'] in (seen_test if is_test else seen):skip[\'duplicate_hash\']+=1;continue\n            try:\n                raw=dv.verified(x)\n                with wave.open(io.BytesIO(raw),\'rb\') as w:pcm=np.frombuffer(w.readframes(w.getnframes()),dtype=\'<i2\')\n            except (OSError,ValueError,EOFError,wave.Error):skip[\'verification_failed\']+=1;continue\n            region=(v[\'excerpt_start_frame\'],v[\'excerpt_end_frame\']) if a else None\n            pos,f,levels=extract_windows(pcm,core.extract,region)\n            if not len(pos):skip[\'unscorable\']+=1;continue\n            old=margins(f,baseline);score=float(old.max())\n            # Development cross-validation uses all eligible time periods. The\n            # frozen baseline may have seen pre-freeze examples; this is a\n            # descriptive comparison, not independent baseline validation.\n            # Model-selected whole suggestions are training-only; active\n            # excerpts remain separately reported development comparisons.\n            e={\'sha256\':x[\'sha256\'],\'start\':x[\'start\'],\'end\':x[\'end\'],\'label\':v[\'label\'],\'f\':f,\'score\':score,\'scope\':\'excerpt\' if a else \'whole_clip\',\'eval\':a or (x[\'source\']!=\'shadow\' and v.get(\'provenance\',{}).get(\'queue_mode\')!=\'suggested\'),\'train\':{}}\n            if is_test:test.append(e);seen_test.add(x[\'sha256\'])\n            else:\n                e[\'train\']=select_train(d,v,v[\'label\'],pos,f,levels,old,a);dev.append(e);seen.add(x[\'sha256\'])\n            memory+=f.nbytes+sum(v.nbytes for v in e[\'train\'].values())\n            if memory>384*1024**2:raise ValueError(\'Offline feature memory limit reached\')\n            r[\'completed\']=i+1\n            if (i+1)%5==0:job[\'message\']=f\'Preparing grouped features {i+1}/{len(entries)}\';publish()\n        r.update(completed=len(entries),skipped=dict(skip),development_entries=len(dev),recheck_entries=len(test))\n        groups=components(dev);folds=assign_folds(dev,groups);group_ids={i:j for j,g in enumerate(groups) for i in g}\n        r[\'development_groups\']=len(groups);r[\'pre_freeze_development_eval\']=sum(x[\'eval\'] and x[\'start\']<CUTOFF for x in dev);oof=[];fold_summary=[]\n        for fold in range(FOLDS):\n            guard();job[\'message\']=f\'Training and testing group fold {fold+1}/{FOLDS}\';publish()\n            train_indices=[i for i in range(len(dev)) if folds[i]!=fold]\n            ev=[i for i in range(len(dev)) if folds[i]==fold and dev[i][\'eval\']]\n            bank=build_groups(dev,train_indices)\n            model=train(bank)\n            per={\'fold\':fold+1,\'train_groups\':len({group_ids[i] for i in train_indices}),\'test_groups\':len({group_ids[i] for i in ev}),\'targets\':0,\'noise\':0}\n            for j,i in enumerate(ev):\n                if j%10==0:guard()\n                x=dev[i];oof.append((x[\'label\'],x[\'score\'],float(margins(x[\'f\'],model).max()),group_ids[i],x[\'scope\']));per[\'targets\' if x[\'label\']==\'T\' else \'noise\']+=1\n            fold_summary.append(per);r[\'folds_completed\']=fold+1\n        scopes=scope_curves(oof);selection=select_cv(scopes,oof)\n        r.update(curves=scopes,selection=selection,fold_summary=fold_summary,cv_groups={k:len({x[3] for x in oof if x[0]==k}) for k in (\'T\',\'N\')},prospective_validation_required=True)\n        job[\'message\']=\'Fitting final development candidate and rechecking prior held-out recordings\';publish();guard()\n        all_groups=build_groups(dev,range(len(dev)));model=train(all_groups)\n        scores=[]\n        for i,x in enumerate(test):\n            if i%10==0:guard()\n            scores.append((x[\'label\'],x[\'score\'],float(margins(x[\'f\'],model).max()),int(x[\'start\']//1800)))\n        pts=curve(scores)\n        r.update(recheck_baseline=next(x for x in pts if x[\'model\']==\'baseline\' and x[\'threshold\']==THRESHOLD),recheck_selected=next(x for x in pts if x[\'model\']==selection[\'model\'] and x[\'threshold\']==selection[\'threshold\']),training_groups={k:len(v) for k,v in all_groups.items()})\n        stamp=time.strftime(\'%Y%m%dT%H%M%SZ\',time.gmtime())+\'-\'+os.urandom(4).hex()\n        p=root/(\'rc23-candidate-\'+stamp);p.mkdir(mode=0o700)\n        mu,sd,banks=model;buf=io.BytesIO();np.savez_compressed(buf,mu=mu,sd=sd,**{f\'{k}_{i}\':a for k in banks for i,a in enumerate(banks[k])});raw=buf.getvalue()\n        with (p/\'prototype.npz\').open(\'xb\') as f:f.write(raw)\n        r.update(state=\'completed\',finished=d.iso(time.time()),candidate_id=p.name,candidate_sha256=hashlib.sha256(raw).hexdigest())\n        d.atomic_json(p/\'report.json\',r);job.update(state=\'completed\',message=\'Grouped cross-validation ready; prospective validation required before live changes\')\n    except Exception as e:\n        r.update(state=\'failed\',finished=d.iso(time.time()));job.update(state=\'failed\',message=str(e)[:300])\n    finally:\n        job[\'finished\']=d.iso(time.time());publish()\n    return r\n'
RC23_WORKER_SHA='32417efe974156d18ddfa312dad61bd6849fc1d5fd80ef95be8f050909ced9b9'

def rc23_module():
    import types
    if hashlib.sha256(RC23_WORKER_CODE.encode()).hexdigest()!=RC23_WORKER_SHA:raise ValueError("CV code checksum mismatch")
    m=types.ModuleType("rc23_worker");exec(compile(RC23_WORKER_CODE,"rc23_worker.py","exec"),m.__dict__);return m

# RC24 comparative replay aggregate readback.
def rc24_compare(home):
    try:
        raw=sr_read(Path(home)/'BarkPrint-Development','rc24-comparative-report.json',256*1024)
        d=json.loads(raw)
        if d.get('algorithm')!='v05-rc24-historical-compare-v1' or d.get('baseline_sha256')!=SR_MODEL or d.get('state') not in ('running','completed','failed') or any(d.get(k) is not False for k in ('production_ready','official_statistics_changed','identity_validated')):raise ValueError('Invalid comparison provenance')
        if d.get('baseline_report_sha256')!='d3c56e6d0da339fd50cda32163c3c0707edc4b7ec043e84bf11cbd4ec7091630' or d.get('candidate_sha256')!='af721917387c18a1888e461d923a0c2073241b00f3dd2b44a0e79cef5a5f3586' or d.get('candidate_id')!='rc23-candidate-20261220T031657Z-0cc0b2a9' or d.get('baseline_threshold')!=.15 or d.get('candidate_threshold')!=.12:raise ValueError('Unrecognized comparison fingerprints')
        out={k:d[k] for k in ('algorithm','state','baseline_sha256','baseline_report_sha256','candidate_sha256','candidate_id','baseline_threshold','candidate_threshold','production_ready','official_statistics_changed','identity_validated')}
        for k in ('started','finished'):
            if k in d:
                if not isinstance(d[k],str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:\+00:00|Z)',d[k]):raise ValueError('Invalid timestamp')
                out[k]=d[k]
        for k in ('eligible','completed','paired','failed','excluded_reserved','cache_reused','missing','daily_dates_omitted'):
            if k in d:
                if type(d[k]) is not int or d[k]<0:raise ValueError('Invalid count')
                out[k]=d[k]
        if 'completed' in d and (d['completed']>d['eligible'] or sum(d.get(k,0) for k in ('paired','failed','excluded_reserved','missing'))!=d['completed']):raise ValueError('Inconsistent progress')
        for k in ('counts','sources'):
            if k in d:
                if not isinstance(d[k],dict) or len(d[k])>20 or any(not re.fullmatch(r'[a-z_]{1,50}',x) or type(y) is not int or y<0 for x,y in d[k].items()):raise ValueError('Invalid counts')
                out[k]=d[k]
        def duration(x):
            if type(x) not in (int,float) or not math.isfinite(x) or x<0:raise ValueError('Invalid duration')
            return x
        for k in ('verified_audio_seconds','scored_audio_seconds'):
            if k in d:out[k]=duration(d[k])
        keys={'baseline_seconds','candidate_seconds','common_seconds','added_seconds','removed_seconds'}
        def compare(v):
            if not isinstance(v,dict) or set(v)!=keys:raise ValueError('Invalid comparison')
            for x in v.values():duration(x)
            if abs(v['baseline_seconds']-v['common_seconds']-v['removed_seconds'])>.002 or abs(v['candidate_seconds']-v['common_seconds']-v['added_seconds'])>.002:raise ValueError('Inconsistent comparison')
            return v
        if 'comparison' in d:out['comparison']=compare(d['comparison'])
        if 'daily_utc' in d:
            rows=d['daily_utc']
            if not isinstance(rows,list) or len(rows)>366:raise ValueError('Invalid daily comparison')
            for day in rows:
                if set(day)!=keys|{'date_utc','scored_seconds'} or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',day['date_utc']):raise ValueError('Invalid date')
                duration(day['scored_seconds']);compare({k:day[k] for k in keys})
            out['daily_utc']=rows
        if d.get('state')=='completed':
            if d.get('prospective_validation_required') is not True:raise ValueError('Missing prospective requirement')
            out['prospective_validation_required']=True
        return out
    except FileNotFoundError:return {'state':'not_started'}
    except (OSError,ValueError,TypeError,KeyError,AttributeError):return {'state':'unavailable'}


RC24_WORKER_CODE='"""RC24 comparative archival screening. Frozen scores, no evidence writes."""\nimport collections, datetime as dt, hashlib, io, json, math, os, shutil, sqlite3, time, wave, zipfile\nfrom pathlib import Path\nALGORITHM=\'v05-rc24-historical-compare-v1\'\nREPORT=\'rc24-comparative-report.json\'\nBASE_REPORT_SHA=\'d3c56e6d0da339fd50cda32163c3c0707edc4b7ec043e84bf11cbd4ec7091630\'\nCANDIDATE_ID=\'rc23-candidate-20261220T031657Z-0cc0b2a9\'\nCANDIDATE_SHA=\'af721917387c18a1888e461d923a0c2073241b00f3dd2b44a0e79cef5a5f3586\'\nBASE_THRESHOLD=.15\nCANDIDATE_THRESHOLD=.12\nRATE=48000\nWINDOW=24000\n\ndef load_candidate(d,home):\n    import numpy as np,re\n    root=home/\'BarkPrint-Development\'\n    r=json.loads(d.sr_read(root,CANDIDATE_ID+\'/report.json\',256*1024))\n    if r.get(\'algorithm\')!=\'v05-rc23-groupcv-v1\' or r.get(\'baseline_sha256\')!=d.SR_MODEL or r.get(\'prospective_validation_required\') is not True or any(r.get(k) is not False for k in (\'production_ready\',\'official_statistics_changed\',\'identity_validated\')) or r.get(\'state\')!=\'completed\' or r.get(\'candidate_id\')!=CANDIDATE_ID or r.get(\'candidate_sha256\')!=CANDIDATE_SHA:raise ValueError(\'Exact RC23 candidate required\')\n    raw=d.sr_read(root,CANDIDATE_ID+\'/prototype.npz\',32*1024**2)\n    if hashlib.sha256(raw).hexdigest()!=CANDIDATE_SHA:raise ValueError(\'Candidate model checksum mismatch\')\n    with zipfile.ZipFile(io.BytesIO(raw)) as z:\n        if len(z.infolist())>1000 or sum(i.file_size for i in z.infolist())>64*1024**2:raise ValueError(\'Candidate model archive too large\')\n    with np.load(io.BytesIO(raw),allow_pickle=False) as z:\n        mu,sd=z[\'mu\'],z[\'sd\']\n        if mu.shape!=(64,) or sd.shape!=(64,) or not np.isfinite(mu).all() or not np.isfinite(sd).all() or np.any(sd<=0):raise ValueError(\'Invalid normalization\')\n        banks={\'T\':[],\'N\':[]}\n        for k in z.files:\n            if k in (\'mu\',\'sd\'):continue\n            if not re.fullmatch(r\'[TN]_\\d+\',k):raise ValueError(\'Unexpected model bank\')\n            a=z[k]\n            if a.ndim!=2 or a.shape[1]!=64 or not 1<=len(a)<=96 or not np.isfinite(a).all():raise ValueError(\'Invalid candidate bank\')\n            banks[k[0]].append(a)\n        if min(map(len,banks.values()))<3:raise ValueError(\'Insufficient candidate reference groups\')\n        return mu,sd,banks\n\ndef cache(root):\n    p=root/(\'rc24-candidate-\'+CANDIDATE_SHA[:16]+\'.sqlite3\')\n    for x in (p,Path(str(p)+\'-journal\'),Path(str(p)+\'-wal\'),Path(str(p)+\'-shm\')):\n        if x.is_symlink() or (x.exists() and (not x.is_file() or x.stat().st_uid!=os.getuid() or x.stat().st_mode&0o077 or x.stat().st_nlink!=1)):raise ValueError(\'Unsafe comparison cache\')\n    if not p.exists():\n        fd=os.open(p,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600);os.close(fd)\n    db=sqlite3.connect(p,timeout=10)\n    db.execute(\'PRAGMA journal_mode=DELETE\');db.execute(\'PRAGMA synchronous=FULL\')\n    db.execute(\'CREATE TABLE IF NOT EXISTS candidate (sha TEXT, model TEXT, algorithm TEXT, frames INTEGER, positions_hash TEXT, positives TEXT, PRIMARY KEY(sha,model,algorithm))\')\n    db.commit();return db\n\ndef baseline_windows(result):\n    if result.get(\'error\') or type(result.get(\'frames\')) is not int or result[\'frames\']<=0:raise ValueError(\'Invalid frozen baseline result\')\n    pos=[];positive=[]\n    for w in result[\'windows\']:\n        if not isinstance(w,list) or len(w)!=4 or type(w[0]) is not int or not 0<=w[0]<=result[\'frames\']-WINDOW or type(w[1]) not in (int,float) or not math.isfinite(w[1]):raise ValueError(\'Invalid baseline window\')\n        if w[3] not in (\'noise_like\',\'uncertain\',\'target_like\',\'other_like\',\'bark_identity_uncertain\'):raise ValueError(\'Invalid baseline classification\')\n        pos.append(w[0])\n        # Preserve the original unrounded threshold decision rather than\n        # applying .15 again to scores that were rounded for storage.\n        if w[3] in (\'target_like\',\'other_like\',\'bark_identity_uncertain\'):positive.append(w[0])\n    if len(set(pos))!=len(pos):raise ValueError(\'Duplicate baseline window\')\n    return sorted(pos),sorted(positive)\n\ndef positions_hash(pos):\n    return hashlib.sha256(json.dumps(pos,separators=(\',\',\':\')).encode()).hexdigest()\n\ndef intersection(a,b):\n    i=j=0;out=[]\n    while i<len(a) and j<len(b):\n        x=max(a[i][0],b[j][0]);y=min(a[i][1],b[j][1])\n        if x<y:out.append((x,y))\n        if a[i][1]<=b[j][1]:i+=1\n        else:j+=1\n    return out\n\ndef compare_intervals(m,base,cand):\n    a=m.unions(base);b=m.unions(cand);common=intersection(a,b)\n    # Use unrounded lengths until final output.\n    seconds=lambda x:sum(y-z for z,y in x)\n    aa,bb,cc=seconds(a),seconds(b),seconds(common)\n    return {\'baseline_seconds\':round(aa,3),\'candidate_seconds\':round(bb,3),\'common_seconds\':round(cc,3),\'added_seconds\':round(max(0,bb-cc),3),\'removed_seconds\':round(max(0,aa-cc),3)}\n\ndef aggregate(m,records):\n    totals=collections.Counter();base=[];cand=[];coverage=[];verified=[];days=collections.defaultdict(lambda:collections.defaultdict(list));sources=collections.Counter()\n    def add(kind,seq,meta,positions):\n        for p in positions:\n            a=meta[\'start\']+p/RATE;b=min(meta[\'end\'],a+WINDOW/RATE)\n            if b<=a:continue\n            seq.append((a,b))\n            while b>a:\n                stop=min(b,(math.floor(a/86400)+1)*86400);day=dt.datetime.fromtimestamp(a,dt.timezone.utc).date().isoformat()\n                days[day][kind].append((a,stop));a=stop\n    for meta,pos,b,c in records:\n        totals[\'paired_recordings\']+=1;sources[meta[\'source\']]+=1\n        totals[\'windows\']+=len(pos);totals[\'baseline_windows\']+=len(b);totals[\'candidate_windows\']+=len(c)\n        totals[\'common_windows\']+=len(set(b)&set(c))\n        totals[\'baseline_positive_recordings\']+=bool(b);totals[\'candidate_positive_recordings\']+=bool(c)\n        totals[\'candidate_only_recordings\']+=bool(c) and not b;totals[\'baseline_only_recordings\']+=bool(b) and not c\n        totals[\'unscorable_recordings\']+=not pos\n        verified.append((meta[\'start\'],meta[\'end\']))\n        add(\'baseline\',base,meta,b);add(\'candidate\',cand,meta,c);add(\'coverage\',coverage,meta,pos)\n    rows=[dict(date_utc=k,scored_seconds=m.secs(v[\'coverage\']),**compare_intervals(m,v[\'baseline\'],v[\'candidate\'])) for k,v in sorted(days.items())]\n    return {\'counts\':dict(totals),\'sources\':dict(sources),\'verified_audio_seconds\':m.secs(verified),\'scored_audio_seconds\':m.secs(coverage),\'comparison\':compare_intervals(m,base,cand),\'daily_utc\':rows[-366:],\'daily_dates_omitted\':max(0,len(rows)-366)}\n\ndef run(d,core,home,check_live=True):\n    import numpy as np,bisect\n    home=Path(home);m=d.historical_module();root=m.safe_private(home/\'BarkPrint-Development\')\n    cv=d.rc23_module()\n    job={\'state\':\'running\',\'operation\':\'rc24_compare\',\'started\':d.iso(time.time()),\'message\':\'Verifying frozen archival baseline and candidate\'}\n    r={\'state\':\'running\',\'algorithm\':ALGORITHM,\'baseline_sha256\':d.SR_MODEL,\'baseline_report_sha256\':BASE_REPORT_SHA,\'candidate_sha256\':CANDIDATE_SHA,\'candidate_id\':CANDIDATE_ID,\'baseline_threshold\':BASE_THRESHOLD,\'candidate_threshold\':CANDIDATE_THRESHOLD,\'official_statistics_changed\':False,\'identity_validated\':False,\'production_ready\':False,\'started\':job[\'started\']}\n    olddb=newdb=None\n    def publish():\n        d.atomic_json(root/REPORT,r);d.atomic_json(root/\'browser-training.json\',job)\n    def guard():\n        if shutil.disk_usage(root).free<20*1024**3:raise ValueError(\'Disk reserve reached; cache preserved\')\n        if check_live:\n            d.management_web.m.check_protection(home/\'BarkMonitor\')\n            w=d.sr_health(home/\'BarkPrint-Live\')\n            if not w or not w.get(\'fresh_running_report\') or w.get(\'mode\')!=d.SR_STANDALONE_MODE or w.get(\'errors\') or w.get(\'dropped_blocks\') or w.get(\'audit_errors\'):\n                d.rc25_module().guard(d,home,root,True,lambda msg:(job.update(message=msg),publish()))\n    try:\n        guard();publish()\n        raw=d.sr_read(root,m.REPORT_NAME,256*1024)\n        if hashlib.sha256(raw).hexdigest()!=BASE_REPORT_SHA:raise ValueError(\'Exact RC19 replay snapshot required\')\n        prior=json.loads(raw)\n        if prior.get(\'state\')!=\'completed\' or prior.get(\'model_sha256\')!=d.SR_MODEL or prior.get(\'algorithm\')!=m.ALGORITHM:raise ValueError(\'Invalid baseline provenance\')\n        model=load_candidate(d,home)\n        inv=d.DogValidation(home/\'BarkMonitor\',home/\'BarkPrint-Live\');rows=inv.inventory(force=True,historical=True)\n        if any(e.startswith((\'Original session \',\'Original inventory:\')) for e in inv.errors):raise ValueError(\'Original inventory incomplete\')\n        reviews=d.v_labels(inv.root)[\'reviews\']\n        reserved=d.merge(inv.historical_withheld+[(x[\'start\']-120,x[\'end\']+120) for x in rows.values() if d.sr_reserved(x)]+[(x[\'start\']-120,x[\'end\']+120) for x in reviews.values() if x.get(\'provenance\',{}).get(\'queue_mode\')==\'independent\'])\n        ends=[b for a,b in reserved]\n        def held(x):\n            j=bisect.bisect_right(ends,x[\'start\']);return j<len(reserved) and reserved[j][0]<x[\'end\']\n        olddb=m.connect(root,readonly=True);newdb=cache(root)\n        total=olddb.execute(\'SELECT count(*) FROM recordings\').fetchone()[0]\n        if total!=prior[\'completed\'] or total!=prior[\'eligible\']:raise ValueError(\'Baseline inventory count mismatch\')\n        r.update(eligible=total,completed=0,paired=0,failed=0,excluded_reserved=0,cache_reused=0,missing=0)\n        all_rows=[]\n        sql=\'SELECT r.id,r.sha,r.meta,r.result,s.result FROM recordings r LEFT JOIN scores s ON r.sha=s.sha AND s.algorithm=? AND s.model=? ORDER BY r.id\'\n        for i,(cid,digest,meta_json,result_json,cached_baseline) in enumerate(olddb.execute(sql,(m.ALGORITHM,d.SR_MODEL))):\n            if i%5==0:guard()\n            meta=json.loads(meta_json);x=rows.get(cid)\n            if not x or x[\'sha256\']!=digest or digest!=meta[\'sha256\'] or x[\'start\']!=meta[\'start\'] or x[\'end\']!=meta[\'end\'] or x[\'source\']!=meta[\'source\']:\n                r[\'missing\']+=1\n            elif held(x):r[\'excluded_reserved\']+=1\n            else:\n                try:\n                    if result_json!=cached_baseline:raise ValueError(\'Baseline cached score mismatch\')\n                    result=json.loads(result_json);pos,b=baseline_windows(result);ph=positions_hash(pos)\n                    wav=inv.verified(x)\n                    with wave.open(io.BytesIO(wav),\'rb\') as w:\n                        if w.getnframes()!=result[\'frames\']:raise ValueError(\'Baseline frame count mismatch\')\n                        pcm=np.frombuffer(w.readframes(w.getnframes()),dtype=\'<i2\')\n                    hit=newdb.execute(\'SELECT frames,positions_hash,positives FROM candidate WHERE sha=? AND model=? AND algorithm=?\',(digest,CANDIDATE_SHA,ALGORITHM)).fetchone()\n                    if hit:\n                        if hit[0]!=len(pcm) or hit[1]!=ph:raise ValueError(\'Invalid candidate cache provenance\')\n                        c=json.loads(hit[2])\n                        if not isinstance(c,list) or any(type(v) is not int for v in c) or c!=sorted(set(c)) or not set(c)<=set(pos):raise ValueError(\'Invalid candidate cache offsets\')\n                        r[\'cache_reused\']+=1\n                    else:\n                        q,f,_=cv.extract_windows(pcm,core.extract)\n                        if q.tolist()!=pos:raise ValueError(\'Candidate and baseline window mismatch\')\n                        c=[]\n                        # Exact same scoring as cross-validation, batched to\n                        # protect memory and periodically yield/check capture.\n                        for k in range(0,len(q),256):\n                            if k and k%2048==0:guard()\n                            margins=cv.margins(f[k:k+256],model)\n                            if not np.isfinite(margins).all():raise ValueError(\'Nonfinite candidate score\')\n                            c.extend(q[k:k+256][margins>=CANDIDATE_THRESHOLD].tolist())\n                        newdb.execute(\'INSERT INTO candidate VALUES (?,?,?,?,?,?)\',(digest,CANDIDATE_SHA,ALGORITHM,len(pcm),ph,json.dumps(c,separators=(\',\',\':\'))));newdb.commit()\n                    all_rows.append((meta,pos,b,c));r[\'paired\']+=1\n                except (OSError,ValueError,KeyError,TypeError,EOFError,wave.Error) as e:\n                    r[\'failed\']+=1\n            r[\'completed\']=i+1\n            if (i+1)%10==0 or i+1==total:\n                job[\'message\']=f\'Comparative replay {i+1}/{total}; {r["paired"]} paired, {r["failed"]} failed, {r["cache_reused"]} reused\';publish()\n            time.sleep(.05)\n        guard();job[\'message\']=\'Aggregating overlapping audio intervals\';publish()\n        r.update(aggregate(m,all_rows),state=\'completed\',finished=d.iso(time.time()),prospective_validation_required=True)\n        job.update(state=\'completed\',message=\'Comparative screening complete; original evidence and live model unchanged\')\n    except Exception as e:\n        r.update(state=\'failed\',finished=d.iso(time.time()));job.update(state=\'failed\',message=str(e)[:300])\n    finally:\n        if olddb is not None:olddb.close()\n        if newdb is not None:newdb.close()\n        job[\'finished\']=d.iso(time.time());publish()\n    return r\n'
RC24_WORKER_SHA='93f6d88b3d5cb1768470358787f9742d358f2dd72e07a35d9ae28e0bfa7522ca'

def rc24_module():
    import types
    if hashlib.sha256(RC24_WORKER_CODE.encode()).hexdigest()!=RC24_WORKER_SHA:raise ValueError("Comparison code checksum mismatch")
    m=types.ModuleType("rc24_worker");exec(compile(RC24_WORKER_CODE,"rc24_worker.py","exec"),m.__dict__);return m

# RC25 bounded paired closed-recording aggregate; no individual scores or blind results.
def rc25_paired(home):
    try:
        raw=sr_read(Path(home)/'BarkPrint-Development','rc25-paired-report.json',256*1024)
        d=json.loads(raw)
        if d.get('algorithm')!='v05-rc25-closed-paired-v1' or d.get('baseline_sha256')!=SR_MODEL or d.get('candidate_sha256')!='af721917387c18a1888e461d923a0c2073241b00f3dd2b44a0e79cef5a5f3586' or d.get('state') not in ('running','completed','failed') or any(d.get(k) is not False for k in ('production_ready','identity_validated','official_statistics_changed')):raise ValueError('Invalid paired provenance')
        out={k:d[k] for k in ('algorithm','state','baseline_sha256','candidate_sha256','production_ready','identity_validated','official_statistics_changed')}
        for k in ('eligible','completed','paired','cache_reused','newly_scored','failed','excluded_reserved','remaining_new'):
            if type(d.get(k)) is not int or d[k]<0:raise ValueError('Invalid count')
            out[k]=d[k]
        if out['paired']>out['completed'] or out['completed']>out['eligible'] or out['cache_reused']+out['newly_scored']!=out['paired']:raise ValueError('Invalid paired count consistency')
        for k in ('started','finished'):
            if k in d:sr_epoch(d[k]);out[k]=d[k]
        if d['state']=='completed':
            import math
            for k in ('counts','comparison'):
                v=d[k];allowed={'counts':('paired_recordings','windows','baseline_windows','candidate_windows','common_windows','baseline_positive_recordings','candidate_positive_recordings','candidate_only_recordings','baseline_only_recordings','unscorable_recordings'),'comparison':('baseline_seconds','candidate_seconds','common_seconds','added_seconds','removed_seconds')}[k]
                if set(v)!=set(allowed) or any(type(n) not in (int,float) or not math.isfinite(n) or n<0 for n in v.values()):raise ValueError('Invalid aggregate')
                out[k]=v
            for k in ('verified_audio_seconds','scored_audio_seconds'):
                if type(d[k]) not in (int,float) or not math.isfinite(d[k]) or d[k]<0:raise ValueError('Invalid duration')
                out[k]=d[k]
        if 'peak_rolling_24h' in d and d['state']=='completed':
            import math
            v=d['peak_rolling_24h']
            if set(v)!={'seconds','start','end'} or type(v['seconds']) not in (int,float) or not math.isfinite(v['seconds']) or not 0<=v['seconds']<=86400:raise ValueError('Invalid screening duration')
            if v['start'] is None or v['end'] is None:
                if v['seconds']!=0 or v['start'] is not None or v['end'] is not None:raise ValueError('Invalid empty lead')
            elif abs(sr_epoch(v['end'])-sr_epoch(v['start'])-86400)>0.01:raise ValueError('Invalid rolling duration')
            out['peak_rolling_24h']=v
        return out
    except FileNotFoundError:return {'state':'not_started'}
    except (OSError,ValueError,KeyError,TypeError,OverflowError):return {'state':'unavailable'}


RC25_WORKER_CODE='"""RC25 paired screening of closed, newly recorded audio. No live capture changes."""\nimport bisect,hashlib,io,json,os,shutil,sqlite3,time,wave\nfrom pathlib import Path\nALGORITHM=\'v05-rc25-closed-paired-v1\'\nREPORT=\'rc25-paired-report.json\'\nDB=\'rc25-paired.sqlite3\'\ndef cutoff(c):\n    import datetime as dt\n    return dt.datetime.strptime(c.CANDIDATE_ID.split(\'-\')[2],\'%Y%m%dT%H%M%SZ\').replace(tzinfo=dt.timezone.utc).timestamp()\ndef healthy(d,home):\n    w=d.sr_health(home/\'BarkPrint-Live\')\n    return bool(w and w.get(\'fresh_running_report\') and w.get(\'mode\')==d.SR_STANDALONE_MODE and not any(w.get(k) for k in (\'errors\',\'dropped_blocks\',\'audit_errors\')))\ndef guard(d,home,root,check_live=True,publish=None):\n    if shutil.disk_usage(root).free<20*1024**3:raise ValueError(\'Disk reserve reached; cache preserved\')\n    if not check_live:return\n    d.management_web.m.check_protection(home/\'BarkMonitor\')\n    if healthy(d,home):return\n    # Stop scoring immediately. Require two successive healthy observations.\n    if publish:publish(\'Paused for live capture health; no scoring during recovery\')\n    good=0\n    for _ in range(30):\n        time.sleep(2)\n        d.management_web.m.check_protection(home/\'BarkMonitor\')\n        if shutil.disk_usage(root).free<20*1024**3:raise ValueError(\'Disk reserve reached; cache preserved\')\n        good=good+1 if healthy(d,home) else 0\n        if good>=2:return\n    raise ValueError(\'Live capture did not recover within 60 seconds; cache preserved\')\ndef connect(root,readonly=False):\n    p=root/DB\n    for x in (p,Path(str(p)+\'-journal\'),Path(str(p)+\'-wal\'),Path(str(p)+\'-shm\')):\n        if x.is_symlink() or (x.exists() and (not x.is_file() or x.stat().st_uid!=os.getuid() or x.stat().st_mode&0o077 or x.stat().st_nlink!=1)):raise ValueError(\'Unsafe paired cache\')\n    if readonly:return sqlite3.connect(p.as_uri()+\'?mode=ro\',uri=True,timeout=5)\n    if not p.exists():os.close(os.open(p,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600))\n    db=sqlite3.connect(p,timeout=10)\n    db.execute(\'PRAGMA synchronous=FULL\')\n    db.execute(\'CREATE TABLE IF NOT EXISTS paired (id TEXT PRIMARY KEY, sha TEXT NOT NULL, meta TEXT NOT NULL, frames INTEGER NOT NULL, pos TEXT NOT NULL, baseline TEXT NOT NULL, candidate TEXT NOT NULL)\')\n    db.commit()\n    return db\ndef reserved_intervals(d,inv,rows):\n    reviews=d.v_labels(inv.root)[\'reviews\']\n    return d.merge(inv.historical_withheld+[(r[\'start\']-120,r[\'end\']+120) for r in rows.values() if d.sr_reserved(r)]+[(r[\'start\']-120,r[\'end\']+120) for r in reviews.values() if r.get(\'provenance\',{}).get(\'queue_mode\')==\'independent\'])\ndef overlapping(intervals,r):\n    j=bisect.bisect_right([b for a,b in intervals],r[\'start\'])\n    return j<len(intervals) and intervals[j][0]<r[\'end\']\ndef valid_offsets(pos,b,c,frames):\n    if type(frames) is not int or frames<=0:raise ValueError(\'Invalid frames\')\n    for seq in (pos,b,c):\n        if not isinstance(seq,list) or any(type(x) is not int or not 0<=x<=frames-24000 for x in seq) or seq!=sorted(set(seq)):raise ValueError(\'Invalid paired offsets\')\n    if not set(b)<=set(pos) or not set(c)<=set(pos):raise ValueError(\'Inconsistent paired windows\')\ndef score(d,core,c,pcm,base,cand):\n    import numpy as np\n    cv=d.rc23_module()\n    p,f,_=cv.extract_windows(pcm,core.extract)\n    bs=[];cs=[]\n    for k in range(0,len(p),256):\n        a=cv.margins(f[k:k+256],base);b=cv.margins(f[k:k+256],cand)\n        if not np.isfinite(a).all() or not np.isfinite(b).all():raise ValueError(\'Nonfinite score\')\n        bs.extend(p[k:k+256][a>=c.BASE_THRESHOLD].tolist());cs.extend(p[k:k+256][b>=c.CANDIDATE_THRESHOLD].tolist())\n    out=(p.tolist(),bs,cs);valid_offsets(*out,len(pcm));return out\ndef evidence_leads(d,home,root,inv,allrows,held,results):\n    m=d.historical_module();c=d.rc24_module();intervals=[]\n    def collect(meta,positions):\n        intervals.extend((meta[\'start\']+p/48000,min(meta[\'end\'],meta[\'start\']+(p+24000)/48000)) for p in positions)\n    for meta,pos,b,cc in results:collect(meta,cc)\n    # Read historical cache only when the completed RC24 snapshot is verified. Recheck current metadata/reservation.\n    if d.rc24_compare(home).get(\'state\')==\'completed\':\n        p=root/(\'rc24-candidate-\'+c.CANDIDATE_SHA[:16]+\'.sqlite3\')\n        if p.is_symlink() or not p.is_file() or p.stat().st_uid!=os.getuid() or p.stat().st_mode&0o077 or p.stat().st_nlink!=1:raise ValueError(\'Unsafe archive cache\')\n        a=m.connect(root,readonly=True);b=sqlite3.connect(p.as_uri()+\'?mode=ro\',uri=True,timeout=5)\n        try:\n            for raw,result in a.execute(\'SELECT meta,result FROM recordings\'):\n                meta=json.loads(raw);x=allrows.get(meta[\'id\'])\n                if not x or any(x[k]!=meta[k] for k in (\'sha256\',\'start\',\'end\',\'source\')) or overlapping(held,x):continue\n                q=json.loads(result);hit=b.execute(\'SELECT frames,positions_hash,positives FROM candidate WHERE sha=? AND model=? AND algorithm=?\',(meta[\'sha256\'],c.CANDIDATE_SHA,c.ALGORITHM)).fetchone()\n                if not hit:continue\n                pos,bb=c.baseline_windows(q);cc=json.loads(hit[2])\n                if hit[0]!=q[\'frames\'] or hit[1]!=c.positions_hash(pos):raise ValueError(\'Archive cache mismatch\')\n                valid_offsets(pos,bb,cc,q[\'frames\']);collect(meta,cc)\n        finally:a.close();b.close()\n    xs=m.unions(intervals);clusters=[]\n    for a,b in xs:\n        if clusters and a-clusters[-1][\'end\']<=120:\n            clusters[-1][\'end\']=b;clusters[-1][\'seconds\']+=b-a\n        else:clusters.append({\'start\':a,\'end\':b,\'seconds\':b-a})\n    top=[{\'start\':d.iso(x[\'start\']),\'end\':d.iso(x[\'end\']),\'barking_like_seconds\':round(x[\'seconds\'],3),\'elapsed_seconds\':round(x[\'end\']-x[\'start\'],3)} for x in sorted(clusters,key=lambda x:x[\'seconds\'],reverse=True)[:10]]\n    return {\'algorithm\':\'rc25-screening-leads-v1\',\'verified_violation\':False,\'note\':\'AI screening only; gaps up to 120 seconds group nearby detections, not proof of continuous barking. Confirm source, disturbance and audio before export. Archived hashes verified at RC24 replay; reverify originals at export. Reserved audio excluded.\',\'peak_rolling_24h\':d.peak_rolling_coverage(xs),\'episode_leads\':top,\'generated\':d.iso(time.time())}\ndef run(d,core,home,check_live=True,limit=500):\n    import numpy as np\n    home=Path(home);m=d.historical_module();c=d.rc24_module();root=m.safe_private(home/\'BarkPrint-Development\')\n    t=d.iso(time.time());r={\'algorithm\':ALGORITHM,\'state\':\'running\',\'started\':t,\'baseline_sha256\':d.SR_MODEL,\'candidate_sha256\':c.CANDIDATE_SHA,\'production_ready\':False,\'official_statistics_changed\':False,\'identity_validated\':False,\'eligible\':0,\'completed\':0,\'paired\':0,\'cache_reused\':0,\'newly_scored\':0,\'failed\':0,\'excluded_reserved\':0,\'remaining_new\':0}\n    job={\'state\':\'running\',\'operation\':\'rc25_paired\',\'started\':t,\'message\':\'Preparing verified post-freeze recordings\'}\n    def pub(msg=None):\n        if msg:job[\'message\']=msg\n        d.atomic_json(root/REPORT,r);d.atomic_json(root/\'browser-training.json\',job)\n    db=None\n    try:\n        guard(d,home,root,check_live,pub);pub()\n        base=core.load_model(home,d.SR_MODEL);cand=c.load_candidate(d,home)\n        inv=d.DogValidation(home/\'BarkMonitor\',home/\'BarkPrint-Live\');allrows=inv.inventory(force=True,historical=True)\n        if any(e.startswith((\'Original session \',\'Original inventory:\')) for e in inv.errors):raise ValueError(\'Original inventory incomplete\')\n        held=reserved_intervals(d,inv,allrows)\n        after=[x for x in allrows.values() if x[\'start\']>=cutoff(c)]\n        rows=sorted((x for x in after if not overlapping(held,x)),key=lambda x:(x[\'start\'],x[\'id\']))\n        r.update(eligible=len(rows),excluded_reserved=len(after)-len(rows));db=connect(root);results=[]\n        for x in rows:\n            if r[\'completed\']%5==0:guard(d,home,root,check_live,pub)\n            try:\n                h=db.execute(\'SELECT sha,meta,frames,pos,baseline,candidate FROM paired WHERE id=?\',(x[\'id\'],)).fetchone()\n                if h is None and r[\'newly_scored\']>=limit:r[\'remaining_new\']+=1;continue\n                raw=inv.verified(x)\n                with wave.open(io.BytesIO(raw),\'rb\') as w:pcm=np.frombuffer(w.readframes(w.getnframes()),dtype=\'<i2\')\n                meta={k:x[k] for k in (\'id\',\'sha256\',\'start\',\'end\',\'source\',\'category\')}\n                if h is not None:\n                    if h[0]!=x[\'sha256\'] or json.loads(h[1])!=meta or h[2]!=len(pcm):raise ValueError(\'Paired cache provenance changed\')\n                    pos,b,cc=map(json.loads,h[3:]);valid_offsets(pos,b,cc,len(pcm));r[\'cache_reused\']+=1\n                else:\n                    pos,b,cc=score(d,core,c,pcm,base,cand)\n                    with db:db.execute(\'INSERT INTO paired VALUES (?,?,?,?,?,?,?)\',(x[\'id\'],x[\'sha256\'],json.dumps(meta),len(pcm),json.dumps(pos),json.dumps(b),json.dumps(cc)))\n                    r[\'newly_scored\']+=1\n                    time.sleep(.08)\n                results.append((meta,pos,b,cc));r[\'paired\']+=1\n            except (OSError,ValueError,TypeError,KeyError,EOFError,wave.Error):r[\'failed\']+=1\n            r[\'completed\']+=1\n            if r[\'completed\']%10==0:pub(f"Paired {r[\'paired\']}/{r[\'eligible\']}; reused {r[\'cache_reused\']}; newly scored {r[\'newly_scored\']}")\n        guard(d,home,root,check_live,pub)\n        a=c.aggregate(m,results)\n        try:\n            leads=evidence_leads(d,home,root,inv,allrows,held,results)\n            d.atomic_json(root/\'rc25-evidence-leads.json\',leads);r[\'peak_rolling_24h\']=leads[\'peak_rolling_24h\']\n        except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):d.atomic_json(root/\'rc25-evidence-leads.json\',{\'algorithm\':\'rc25-screening-leads-v1\',\'verified_violation\':False,\'state\':\'unavailable\'})\n        for key in (\'paired_recordings\',\'windows\',\'baseline_windows\',\'candidate_windows\',\'common_windows\',\'baseline_positive_recordings\',\'candidate_positive_recordings\',\'candidate_only_recordings\',\'baseline_only_recordings\',\'unscorable_recordings\'):a[\'counts\'].setdefault(key,0)\n        r.update(counts=a[\'counts\'],comparison=a[\'comparison\'],verified_audio_seconds=a[\'verified_audio_seconds\'],scored_audio_seconds=a[\'scored_audio_seconds\'],state=\'completed\')\n        job.update(state=\'completed\',message=\'Paired closed-audio screening complete; no live model or evidence changes\')\n    except Exception as e:r[\'state\']=\'failed\';job.update(state=\'failed\',message=str(e)[:300])\n    finally:\n        if db:db.close()\n        r[\'finished\']=d.iso(time.time());job[\'finished\']=r[\'finished\'];pub()\n    return r\n'
RC25_WORKER_SHA='962df4a504998e3698cdc5061c6bcf944c5a6a3cf1afdbad8ec02c40b63cc671'
def rc25_module():
    import types
    if hashlib.sha256(RC25_WORKER_CODE.encode()).hexdigest()!=RC25_WORKER_SHA:raise ValueError('Paired worker checksum mismatch')
    m=types.ModuleType('rc25_worker');exec(compile(RC25_WORKER_CODE,'rc25_worker.py','exec'),m.__dict__);return m

# RC25 local review nominations. Never reveal blind/prediction data remotely.
def disagreement_window(pos,b,c,frames):
    # Return one deterministic short excerpt, balanced by direction in queue.
    d=rc25_module();d.valid_offsets(pos,b,c,frames)
    a=sorted(set(c)-set(b));z=sorted(set(b)-set(c))
    if not a and not z:return None
    k,p=('candidate_only',a[len(a)//2]) if len(a)>=len(z) else ('baseline_only',z[len(z)//2])
    start=max(0,min(p+12000-72000,frames-144000));end=min(frames,start+144000)
    return k,-len(a if k=='candidate_only' else z),{'offset_frames':p,'excerpt_start_frame':start,'excerpt_end_frame':end}

def peak_rolling_coverage(intervals):
    # Exact union duration in any rolling 24h. Screening only, not legal episode duration.
    m=historical_module();xs=m.unions(intervals)
    if not xs:return {'seconds':0,'start':None,'end':None}
    import bisect
    starts=[a for a,b in xs];ends=[b for a,b in xs];prefix=[0.]
    for a,b in xs:prefix.append(prefix[-1]+b-a)
    def integral(t):
        i=bisect.bisect_right(ends,t)
        return prefix[i]+(max(0,t-starts[i]) if i<len(xs) else 0)
    choices=sorted({x for a,b in xs for x in (a,b,a-86400,b-86400)})
    t=max(choices,key=lambda a:integral(a+86400)-integral(a))
    return {'seconds':round(integral(t+86400)-integral(t),3),'start':iso(t),'end':iso(t+86400)}

def rc25_evidence(home):
    # Local dashboard only. Aggregate candidate leads, no assertion of identity/violation.
    p=Path(home)/'BarkPrint-Development'
    try:
        r=json.loads(sr_read(p,'rc25-evidence-leads.json',128*1024))
        if r.get('algorithm')!='rc25-screening-leads-v1' or r.get('verified_violation') is not False:return {'state':'unavailable'}
        return r
    except (OSError,ValueError,TypeError):return {'state':'not_started'}

class AIManagement:
    def __init__(self, home=None):
        self.home = home or Path.home()
        self.root = self.home / 'BarkPrint-Development'
    def safe_root(self, create=False):
        if create: self.root.mkdir(mode=0o700, exist_ok=True)
        if self.root.is_symlink() or (self.root.exists() and not self.root.is_dir()):
            raise ValueError('Unsafe development directory')
        return self.root
    def model_list(self):
        root=self.safe_root(); out=[]
        if not root.exists(): return out
        for p in sorted(root.iterdir(),reverse=True):
            if not AI_RUN.fullmatch(p.name) or p.is_symlink() or not p.is_dir(): continue
            if len(out)>=30: break
            row={'id':p.name,'verified':False,'production_ready':False}
            try:
                r=json.loads(v_read(root,p.name+'/report.json',2*1024**2))
                if r.get('version')!='0.5-dev1' or r.get('mode')!='offline_development_only' or r.get('production_ready') is not False: raise ValueError('Unexpected report type')
                row.update({k:r.get(k) for k in ('review_total','verified_clips','marked_target_events','selected_windows','training_groups','other_dog_discrimination_available','exploratory_day_holdout','model_created','model_sha256','review_snapshot_sha256')})
                if r.get('model_created') is True:
                    raw=v_read(root,p.name+'/prototype.npz',32*1024**2)
                    if hashlib.sha256(raw).hexdigest()!=r.get('model_sha256'): raise ValueError('Model fingerprint mismatch')
                    for n in ('dataset-manifest.json','holdout-results.json'):
                        if not isinstance(json.loads(v_read(root,p.name+'/'+n,16*1024**2)),list): raise ValueError('Invalid supporting report')
                    row['verified']=True
                else: row['error']='No candidate model created'
            except (OSError,ValueError,TypeError,KeyError) as e: row['error']=str(e)[:200]
            out.append(row)
        return out
    def lock(self):
        import fcntl, stat
        self.safe_root(True)
        fd=os.open(str(self.root/'.browser-training.lock'),os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
        try:
            s=os.fstat(fd)
            if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or s.st_mode&0o077: raise ValueError('Unsafe training lock')
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            return fd
        except BaseException: os.close(fd); raise
    def status(self):
        root=self.safe_root(); job={}
        if root.exists():
            p=root/'browser-training.json'
            if p.exists() or p.is_symlink(): job=json.loads(v_read(root,p.name,128*1024))
        # A prior dashboard interruption must not be shown as a live job indefinitely.
        if job.get('state')=='running':
            try: fd=self.lock()
            except BlockingIOError: pass
            else: os.close(fd);job=dict(job,state='interrupted',message='Training worker not running; inspect candidate list before retrying.')
        return {'models':self.model_list(),'job':job,'training_version':'0.5-dev1','commit':AI_TRAIN_COMMIT,'software_sha256':AI_TRAIN_SHA,'production_ready':False,'evaluation':self.evaluation_report(),'shadow':self.shadow_status(),'diagnostics':connector_status(self.home,SR_CONNECTOR_HELPER),'standalone':self.standalone_status(),'transition':self.transition_status(),'historical':historical_report(self.home),'historical_aggregate':rc20_aggregate(self.home),'rc21_candidate':rc21_candidate(self.home),'rc22_sensitivity':rc22_sensitivity(self.home),'rc23_crossval':rc23_crossval(self.home),'rc24_compare':rc24_compare(self.home),'rc25_paired':rc25_paired(self.home),'rc25_evidence':rc25_evidence(self.home)}
    def standalone_status(self):
        try:
            r=json.loads(v_read(self.safe_root(),'standalone-v05-preflight.json',128*1024))
            if r.get('source_sha256')!=STANDALONE_V05_SHA:return {'state':'stale'}
            if r.get('state')=='passed':
                raw=v_read(self.root,'standalone-v05-'+STANDALONE_V05_SHA[:16]+'.py',1024*1024)
                if hashlib.sha256(raw).hexdigest()!=STANDALONE_V05_SHA:raise ValueError('Staged source fingerprint mismatch')
            return r
        except FileNotFoundError:return {'state':'not_prepared'}
        except (OSError,ValueError,KeyError,TypeError):return {'state':'not_prepared'}
    def start_standalone(self):
        management_web.m.check_protection(self.home/'BarkMonitor')
        fd=self.lock();job={'state':'running','operation':'standalone_preflight','started':iso(time.time()),'message':'Preparing v0.5 independently; offline only'}
        def run():
            report={'state':'failed','source_sha256':STANDALONE_V05_SHA,'started':job['started']}
            try:
                raw=STANDALONE_V05_CODE.encode()
                if hashlib.sha256(raw).hexdigest()!=STANDALONE_V05_SHA:raise ValueError('Standalone source fingerprint mismatch')
                compile(raw,'standalone_v05.py','exec')
                py=self.home/'.barkmonitor-control-v04/yamnet-v041/f2aac8e291fe01ce5e917f2aab53cb7c/venv/bin/python3'
                p=subprocess.run(['/usr/bin/nice','-n','10',str(py),'-B','-','--preflight'],input=raw,capture_output=True,timeout=180,pass_fds=(fd,))
                if p.returncode or len(p.stdout)>128*1024:raise ValueError('Standalone preflight failed; exit '+str(p.returncode)+' '+p.stderr.decode(errors='replace')[-300:])
                r=json.loads(p.stdout)
                if r.get('state')!='passed' or r.get('model_sha256')!=SR_MODEL or r.get('checks',{}).get('no_live_capture') is not True:raise ValueError('Standalone preflight output not verified')
                dst=self.root/('standalone-v05-'+STANDALONE_V05_SHA[:16]+'.py')
                if dst.exists() or dst.is_symlink():
                    if v_read(self.root,dst.name,1024*1024)!=raw:raise ValueError('Unknown existing staged source')
                else:
                    stage=os.open(dst,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
                    with os.fdopen(stage,'wb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
                if v_read(self.root,dst.name,1024*1024)!=raw:raise ValueError('Source readback mismatch')
                report.update(r);job.update(state='completed',message='Standalone v0.5 offline core preflight passed; no recorder changed.')
            except Exception as e:
                report['note']=str(e)[:500];job.update(state='failed',message=report['note'])
            finally:
                try:
                    atomic_json(self.root/'standalone-v05-preflight.json',dict(report,finished=iso(time.time())))
                    atomic_json(self.root/'browser-training.json',dict(job,finished=iso(time.time())))
                finally:os.close(fd)
        try:atomic_json(self.root/'browser-training.json',job);threading.Thread(target=run,daemon=True).start()
        except BaseException:os.close(fd);raise
    def transition_status(self):
        # Inspect plist only for presentation; the detached transaction verifies
        # exact hashes, process and prior health before altering anything.
        r={}
        try:r=json.loads(v_read(self.safe_root(),'standalone-v05-transition.json',256*1024))
        except (OSError,ValueError,TypeError):pass
        try:
            p=plistlib.loads(v_read(self.home/'Library'/'LaunchAgents','local.barkprint.live.v04.plist',128*1024))
            path=p['ProgramArguments'][1]
            r=dict(r,active_path='standalone' if path==str(self.home/'BarkPrint-Live'/'barkprint-v05-standalone.py') else 'parallel' if path==str(self.home/'BarkPrint-Live'/'barkprint-v05-audio.py') else 'other')
        except (OSError,ValueError,TypeError,KeyError,IndexError):r=dict(r,active_path='unknown')
        return r
    def start_cutover(self,rollback=False):
        management_web.m.check_protection(self.home/'BarkMonitor')
        if not rollback and connector_status(self.home,SR_CONNECTOR_HELPER).get('state')!='installed_on_disk':raise ValueError('Approve RC18 diagnostics update first')
        fd=self.lock()
        try:
            if hashlib.sha256(RC18_TRANSITION_CODE.encode()).hexdigest()!=RC18_TRANSITION_SHA or hashlib.sha256(RC18_LIVE_CODE.encode()).hexdigest()!=RC18_LIVE_SHA or hashlib.sha256(SHADOW_WRAPPER_CODE.encode()).hexdigest()!=SHADOW_WRAPPER_SHA:raise ValueError('Transition bundle fingerprint mismatch')
            child=RC18_TRANSITION_CODE+'\nWRAPPER_CODE='+repr(SHADOW_WRAPPER_CODE.encode())+'\nWRAPPER_SHA='+repr(SHADOW_WRAPPER_SHA)+'\nLIVE_CODE='+repr(RC18_LIVE_CODE.encode())+'\nLIVE_SHA='+repr(RC18_LIVE_SHA)+"""
home=Path(sys.argv[1]);rollback=sys.argv[2]=='rollback';jobpath=home/'BarkPrint-Development'/'browser-training.json'
job={'state':'running','operation':'standalone_rollback' if rollback else 'standalone_cutover'}
try:
    t=StandaloneTransition(home,WRAPPER_CODE,WRAPPER_SHA,LIVE_CODE,LIVE_SHA)
    r=t.rollback() if rollback else t.cutover()
    job.update(r,message='Standalone transition: '+r['state']+(' — '+r['error'] if r.get('error') else ''))
except Exception as e:job.update(state='failed',message=str(e)[:800])
job['finished']=dt.datetime.now(dt.timezone.utc).isoformat()
replace(jobpath,json.dumps(job,allow_nan=False).encode())
"""
            compile(child,'standalone_transition.py','exec')
            job={'state':'running','operation':'standalone_rollback' if rollback else 'standalone_cutover','started':iso(time.time()),'message':'Locally approved BarkPrint-only '+('rollback' if rollback else '5-minute standalone pilot')+'; Apple unchanged'}
            atomic_json(self.root/'browser-training.json',job)
            try:
                proc=subprocess.Popen([sys.executable,'-B','-c',child,str(self.home),'rollback' if rollback else 'cutover'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,pass_fds=(fd,),start_new_session=True)
            except Exception as e:
                atomic_json(self.root/'browser-training.json',dict(job,state='failed',message=str(e)[:200]));raise
            threading.Thread(target=proc.wait,daemon=True).start()
        finally:os.close(fd)
    def shadow_status(self):
        try:
            t=self.transition_status()
            if t.get('active_path')=='standalone':
                w=sr_health(self.home/'BarkPrint-Live')
                try:raw=sr_json(self.home/'BarkPrint-Live','runs/'+w['run_id']+'/v05-shadow-status.json');w.update(recent_windows=raw.get('recent_windows',[])[-20:])
                except (OSError,ValueError,TypeError,KeyError):pass
                return {'state':w.get('state','unavailable'),'independent':True,'enabled':False,'audio_enabled':False,'worker':w,'original_barkprint_fresh':w.get('fresh_running_report',False),'run_id':w.get('run_id')}
            return shadow_controller(self.home).status()
        except (OSError,ValueError,TypeError) as e:return {'state':'unavailable','error':str(e)[:200]}
    def start_diagnostics(self):
        management_web.m.check_protection(self.home/'BarkMonitor')
        fd=self.lock();job={'state':'running','operation':'diagnostics_install','started':iso(time.time()),'message':'Verifying fixed read-only connector update'}
        def run():
            try:
                result=connector_install(self.home,SR_CONNECTOR_HELPER);job.update(result,message=result.get('note','Diagnostic adapter already installed on disk'))
            except Exception as e:job.update(state='failed',message=str(e)[:500])
            finally:
                try:atomic_json(self.root/'browser-training.json',dict(job,finished=iso(time.time())))
                finally:os.close(fd)
        try:atomic_json(self.root/'browser-training.json',job);threading.Thread(target=run,daemon=True).start()
        except BaseException:os.close(fd);raise
    def start_diagnostics_reload(self):
        management_web.m.check_protection(self.home/'BarkMonitor')
        fd=self.lock();job={'state':'running','operation':'diagnostics_reload','started':iso(time.time()),'message':'Checking dedicated tunnel before local reload'}
        def run():
            try:
                result=tunnel_reload(self.home,SR_CONNECTOR_HELPER);job.update(result,message=result.get('note','Diagnostic tunnel reload finished'))
            except Exception as e:job.update(state='failed',message=str(e)[:500])
            finally:
                try:atomic_json(self.root/'browser-training.json',dict(job,finished=iso(time.time())))
                finally:os.close(fd)
        try:atomic_json(self.root/'browser-training.json',job);threading.Thread(target=run,daemon=True).start()
        except BaseException:os.close(fd);raise
    def start_shadow(self,enable):
        import subprocess
        if type(enable) is not bool:raise ValueError('Fixed local action required')
        if self.transition_status().get('active_path')=='standalone':raise ValueError('Standalone is active; use approved standalone rollback')
        management_web.m.check_protection(self.home/'BarkMonitor')
        fd=self.lock()
        try:
            if hashlib.sha256(SHADOW_WRAPPER_CODE.encode()).hexdigest()!=SHADOW_WRAPPER_SHA or hashlib.sha256(SHADOW_CONTROL_CODE.encode()).hexdigest()!=SHADOW_CONTROL_SHA:raise ValueError('Shadow software fingerprint mismatch')
            code=SHADOW_CONTROL_CODE+'\nWRAPPER_CODE='+repr(SHADOW_WRAPPER_CODE.encode())+'\nWRAPPER_SHA='+repr(SHADOW_WRAPPER_SHA)+'\n'+SHADOW_CHILD_CODE
            compile(code,'shadow_transaction.py','exec')
            job={'state':'running','started':iso(time.time()),'operation':'shadow_enable' if enable else 'shadow_disable','message':'Locally approved BarkPrint-only transition; original recorder remains independent'}
            atomic_json(self.root/'browser-training.json',job)
            try:
                proc=subprocess.Popen([sys.executable,'-B','-c',code,str(self.home),'enable' if enable else 'disable'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,pass_fds=(fd,),start_new_session=True)
            except Exception as e:
                atomic_json(self.root/'browser-training.json',dict(job,state='failed',message=str(e)[:200]));raise
            threading.Thread(target=proc.wait,daemon=True).start()
        finally:os.close(fd)
    def start_historical(self):
        import subprocess,sys
        management_web.m.check_protection(self.home/'BarkMonitor')
        t=self.transition_status()
        if t.get('state')!='complete' or t.get('active_path')!='standalone':raise ValueError('Complete the standalone pilot first')
        live=sr_health(self.home/'BarkPrint-Live')
        if not live.get('fresh_running_report') or live.get('mode')!=SR_STANDALONE_MODE or live.get('errors') or live.get('dropped_blocks'):raise ValueError('Healthy standalone capture required')
        fd=self.lock()
        try:
            m=historical_module();m.safe_private(self.root)
            source=Path(__file__).resolve()
            dependency=Path(management_web.__file__).resolve().parent
            job={'state':'running','operation':'historical_replay','started':iso(time.time()),'message':'Starting low-priority historical replay; no recording changes'}
            # The child imports only the already selected dashboard, whose exact bytes
            # are pinned for this invocation. It never receives a path from HTTP.
            code="""import hashlib,importlib.util,sys,types,os
from pathlib import Path
os.umask(0o077)
source=Path(sys.argv[1])
if hashlib.sha256(source.read_bytes()).hexdigest()!=sys.argv[2]:raise ValueError('Dashboard fingerprint changed')
sys.path.insert(0,sys.argv[3])
spec=importlib.util.spec_from_file_location('barkmonitor_rc19',source)
d=importlib.util.module_from_spec(spec);sys.modules[spec.name]=d;spec.loader.exec_module(d)
m=d.historical_module()
if hashlib.sha256(d.STANDALONE_V05_CODE.encode()).hexdigest()!=d.STANDALONE_V05_SHA:raise ValueError('Core fingerprint mismatch')
core=types.ModuleType('frozen_v05_core');exec(compile(d.STANDALONE_V05_CODE,'frozen_v05_core.py','exec'),core.__dict__)
m.run(d,core,Path(sys.argv[4]))
"""
            py=self.home/'.barkmonitor-control-v04/yamnet-v041/f2aac8e291fe01ce5e917f2aab53cb7c/venv/bin/python3'
            env=dict(os.environ,OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',VECLIB_MAXIMUM_THREADS='1',NUMEXPR_NUM_THREADS='1')
            atomic_json(self.root/'browser-training.json',job)
            try:
                proc=subprocess.Popen(['/usr/bin/nice','-n','15',str(py),'-B','-c',code,str(source),hashlib.sha256(source.read_bytes()).hexdigest(),str(dependency),str(self.home)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,pass_fds=(fd,),start_new_session=True,env=env)
            except BaseException:
                atomic_json(self.root/'browser-training.json',dict(job,state='failed',message='Unable to start historical replay'));raise
            threading.Thread(target=proc.wait,daemon=True).start()
        finally:os.close(fd)

    def start_candidate(self):
        import subprocess,sys
        management_web.m.check_protection(self.home/'BarkMonitor')
        t=self.transition_status()
        if t.get('state')!='complete' or t.get('active_path')!='standalone':raise ValueError('Complete the standalone pilot first')
        live=sr_health(self.home/'BarkPrint-Live')
        if not live.get('fresh_running_report') or live.get('mode')!=SR_STANDALONE_MODE or live.get('errors') or live.get('dropped_blocks'):raise ValueError('Healthy standalone capture required')
        fd=self.lock()
        try:
            m=historical_module();m.safe_private(self.root)
            source=Path(__file__).resolve()
            dependency=Path(management_web.__file__).resolve().parent
            job={'state':'running','operation':'rc21_candidate','started':iso(time.time()),'message':'Starting low-priority candidate training; no recording changes'}
            # The child imports only the already selected dashboard, whose exact bytes
            # are pinned for this invocation. It never receives a path from HTTP.
            code="""import hashlib,importlib.util,sys,types,os
from pathlib import Path
os.umask(0o077)
source=Path(sys.argv[1])
if hashlib.sha256(source.read_bytes()).hexdigest()!=sys.argv[2]:raise ValueError('Dashboard fingerprint changed')
sys.path.insert(0,sys.argv[3])
spec=importlib.util.spec_from_file_location('barkmonitor_rc19',source)
d=importlib.util.module_from_spec(spec);sys.modules[spec.name]=d;spec.loader.exec_module(d)
m=d.rc21_module()
if hashlib.sha256(d.STANDALONE_V05_CODE.encode()).hexdigest()!=d.STANDALONE_V05_SHA:raise ValueError('Core fingerprint mismatch')
core=types.ModuleType('frozen_v05_core');exec(compile(d.STANDALONE_V05_CODE,'frozen_v05_core.py','exec'),core.__dict__)
m.run(d,core,Path(sys.argv[4]))
"""
            py=self.home/'.barkmonitor-control-v04/yamnet-v041/f2aac8e291fe01ce5e917f2aab53cb7c/venv/bin/python3'
            env=dict(os.environ,OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',VECLIB_MAXIMUM_THREADS='1',NUMEXPR_NUM_THREADS='1')
            atomic_json(self.root/'browser-training.json',job)
            try:
                proc=subprocess.Popen(['/usr/bin/nice','-n','15',str(py),'-B','-c',code,str(source),hashlib.sha256(source.read_bytes()).hexdigest(),str(dependency),str(self.home)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,pass_fds=(fd,),start_new_session=True,env=env)
            except BaseException:
                atomic_json(self.root/'browser-training.json',dict(job,state='failed',message='Unable to start candidate training'));raise
            threading.Thread(target=proc.wait,daemon=True).start()
        finally:os.close(fd)

    def start_sensitivity(self):
        import subprocess,sys
        management_web.m.check_protection(self.home/'BarkMonitor')
        t=self.transition_status()
        if t.get('state')!='complete' or t.get('active_path')!='standalone':raise ValueError('Complete the standalone pilot first')
        live=sr_health(self.home/'BarkPrint-Live')
        if not live.get('fresh_running_report') or live.get('mode')!=SR_STANDALONE_MODE or live.get('errors') or live.get('dropped_blocks'):raise ValueError('Healthy standalone capture required')
        fd=self.lock()
        try:
            m=historical_module();m.safe_private(self.root)
            source=Path(__file__).resolve()
            dependency=Path(management_web.__file__).resolve().parent
            job={'state':'running','operation':'rc22_sensitivity','started':iso(time.time()),'message':'Starting low-priority sensitivity calibration; no recording changes'}
            # The child imports only the already selected dashboard, whose exact bytes
            # are pinned for this invocation. It never receives a path from HTTP.
            code="""import hashlib,importlib.util,sys,types,os
from pathlib import Path
os.umask(0o077)
source=Path(sys.argv[1])
if hashlib.sha256(source.read_bytes()).hexdigest()!=sys.argv[2]:raise ValueError('Dashboard fingerprint changed')
sys.path.insert(0,sys.argv[3])
spec=importlib.util.spec_from_file_location('barkmonitor_rc19',source)
d=importlib.util.module_from_spec(spec);sys.modules[spec.name]=d;spec.loader.exec_module(d)
m=d.rc22_module()
if hashlib.sha256(d.STANDALONE_V05_CODE.encode()).hexdigest()!=d.STANDALONE_V05_SHA:raise ValueError('Core fingerprint mismatch')
core=types.ModuleType('frozen_v05_core');exec(compile(d.STANDALONE_V05_CODE,'frozen_v05_core.py','exec'),core.__dict__)
m.run(d,core,Path(sys.argv[4]))
"""
            py=self.home/'.barkmonitor-control-v04/yamnet-v041/f2aac8e291fe01ce5e917f2aab53cb7c/venv/bin/python3'
            env=dict(os.environ,OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',VECLIB_MAXIMUM_THREADS='1',NUMEXPR_NUM_THREADS='1')
            atomic_json(self.root/'browser-training.json',job)
            try:
                proc=subprocess.Popen(['/usr/bin/nice','-n','15',str(py),'-B','-c',code,str(source),hashlib.sha256(source.read_bytes()).hexdigest(),str(dependency),str(self.home)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,pass_fds=(fd,),start_new_session=True,env=env)
            except BaseException:
                atomic_json(self.root/'browser-training.json',dict(job,state='failed',message='Unable to start sensitivity calibration'));raise
            threading.Thread(target=proc.wait,daemon=True).start()
        finally:os.close(fd)

    def start_crossval(self):
        import subprocess,sys
        management_web.m.check_protection(self.home/'BarkMonitor')
        t=self.transition_status()
        if t.get('state')!='complete' or t.get('active_path')!='standalone':raise ValueError('Complete the standalone pilot first')
        live=sr_health(self.home/'BarkPrint-Live')
        if not live.get('fresh_running_report') or live.get('mode')!=SR_STANDALONE_MODE or live.get('errors') or live.get('dropped_blocks'):raise ValueError('Healthy standalone capture required')
        fd=self.lock()
        try:
            m=historical_module();m.safe_private(self.root)
            source=Path(__file__).resolve()
            dependency=Path(management_web.__file__).resolve().parent
            job={'state':'running','operation':'rc23_crossval','started':iso(time.time()),'message':'Starting low-priority grouped cross-validation; no recording changes'}
            # The child imports only the already selected dashboard, whose exact bytes
            # are pinned for this invocation. It never receives a path from HTTP.
            code="""import hashlib,importlib.util,sys,types,os
from pathlib import Path
os.umask(0o077)
source=Path(sys.argv[1])
if hashlib.sha256(source.read_bytes()).hexdigest()!=sys.argv[2]:raise ValueError('Dashboard fingerprint changed')
sys.path.insert(0,sys.argv[3])
spec=importlib.util.spec_from_file_location('barkmonitor_rc19',source)
d=importlib.util.module_from_spec(spec);sys.modules[spec.name]=d;spec.loader.exec_module(d)
m=d.rc23_module()
if hashlib.sha256(d.STANDALONE_V05_CODE.encode()).hexdigest()!=d.STANDALONE_V05_SHA:raise ValueError('Core fingerprint mismatch')
core=types.ModuleType('frozen_v05_core');exec(compile(d.STANDALONE_V05_CODE,'frozen_v05_core.py','exec'),core.__dict__)
m.run(d,core,Path(sys.argv[4]))
"""
            py=self.home/'.barkmonitor-control-v04/yamnet-v041/f2aac8e291fe01ce5e917f2aab53cb7c/venv/bin/python3'
            env=dict(os.environ,OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',VECLIB_MAXIMUM_THREADS='1',NUMEXPR_NUM_THREADS='1')
            atomic_json(self.root/'browser-training.json',job)
            try:
                proc=subprocess.Popen(['/usr/bin/nice','-n','15',str(py),'-B','-c',code,str(source),hashlib.sha256(source.read_bytes()).hexdigest(),str(dependency),str(self.home)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,pass_fds=(fd,),start_new_session=True,env=env)
            except BaseException:
                atomic_json(self.root/'browser-training.json',dict(job,state='failed',message='Unable to start cross-validation'));raise
            threading.Thread(target=proc.wait,daemon=True).start()
        finally:os.close(fd)

    def start_compare(self):
        import subprocess,sys
        management_web.m.check_protection(self.home/'BarkMonitor')
        t=self.transition_status()
        if t.get('state')!='complete' or t.get('active_path')!='standalone':raise ValueError('Complete the standalone pilot first')
        live=sr_health(self.home/'BarkPrint-Live')
        if not live.get('fresh_running_report') or live.get('mode')!=SR_STANDALONE_MODE or live.get('errors') or live.get('dropped_blocks'):raise ValueError('Healthy standalone capture required')
        fd=self.lock()
        try:
            m=historical_module();m.safe_private(self.root)
            source=Path(__file__).resolve()
            dependency=Path(management_web.__file__).resolve().parent
            job={'state':'running','operation':'rc24_compare','started':iso(time.time()),'message':'Starting low-priority comparative historical replay; no recording changes'}
            # The child imports only the already selected dashboard, whose exact bytes
            # are pinned for this invocation. It never receives a path from HTTP.
            code="""import hashlib,importlib.util,sys,types,os
from pathlib import Path
os.umask(0o077)
source=Path(sys.argv[1])
if hashlib.sha256(source.read_bytes()).hexdigest()!=sys.argv[2]:raise ValueError('Dashboard fingerprint changed')
sys.path.insert(0,sys.argv[3])
spec=importlib.util.spec_from_file_location('barkmonitor_rc19',source)
d=importlib.util.module_from_spec(spec);sys.modules[spec.name]=d;spec.loader.exec_module(d)
m=d.rc24_module()
if hashlib.sha256(d.STANDALONE_V05_CODE.encode()).hexdigest()!=d.STANDALONE_V05_SHA:raise ValueError('Core fingerprint mismatch')
core=types.ModuleType('frozen_v05_core');exec(compile(d.STANDALONE_V05_CODE,'frozen_v05_core.py','exec'),core.__dict__)
m.run(d,core,Path(sys.argv[4]))
"""
            py=self.home/'.barkmonitor-control-v04/yamnet-v041/f2aac8e291fe01ce5e917f2aab53cb7c/venv/bin/python3'
            env=dict(os.environ,OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',VECLIB_MAXIMUM_THREADS='1',NUMEXPR_NUM_THREADS='1')
            atomic_json(self.root/'browser-training.json',job)
            try:
                proc=subprocess.Popen(['/usr/bin/nice','-n','15',str(py),'-B','-c',code,str(source),hashlib.sha256(source.read_bytes()).hexdigest(),str(dependency),str(self.home)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,pass_fds=(fd,),start_new_session=True,env=env)
            except BaseException:
                atomic_json(self.root/'browser-training.json',dict(job,state='failed',message='Unable to start comparative replay'));raise
            threading.Thread(target=proc.wait,daemon=True).start()
        finally:os.close(fd)

    def start_paired(self):
        import subprocess,sys
        management_web.m.check_protection(self.home/'BarkMonitor')
        t=self.transition_status()
        if t.get('state')!='complete' or t.get('active_path')!='standalone':raise ValueError('Complete the standalone pilot first')
        live=sr_health(self.home/'BarkPrint-Live')
        if not live.get('fresh_running_report') or live.get('mode')!=SR_STANDALONE_MODE or live.get('errors') or live.get('dropped_blocks'):raise ValueError('Healthy standalone capture required')
        fd=self.lock()
        try:
            m=historical_module();m.safe_private(self.root)
            source=Path(__file__).resolve()
            dependency=Path(management_web.__file__).resolve().parent
            job={'state':'running','operation':'rc25_paired','started':iso(time.time()),'message':'Preparing RC25 diagnostics and paired closed-audio screening'}
            # The child imports only the already selected dashboard, whose exact bytes
            # are pinned for this invocation. It never receives a path from HTTP.
            code="""import hashlib,importlib.util,sys,types,os
from pathlib import Path
os.umask(0o077)
source=Path(sys.argv[1])
if hashlib.sha256(source.read_bytes()).hexdigest()!=sys.argv[2]:raise ValueError('Dashboard fingerprint changed')
sys.path.insert(0,sys.argv[3])
spec=importlib.util.spec_from_file_location('barkmonitor_rc19',source)
d=importlib.util.module_from_spec(spec);sys.modules[spec.name]=d;spec.loader.exec_module(d)
m=d.rc25_module()
if hashlib.sha256(d.STANDALONE_V05_CODE.encode()).hexdigest()!=d.STANDALONE_V05_SHA:raise ValueError('Core fingerprint mismatch')
core=types.ModuleType('frozen_v05_core');exec(compile(d.STANDALONE_V05_CODE,'frozen_v05_core.py','exec'),core.__dict__)
m.run(d,core,Path(sys.argv[4]))
"""
            py=self.home/'.barkmonitor-control-v04/yamnet-v041/f2aac8e291fe01ce5e917f2aab53cb7c/venv/bin/python3'
            env=dict(os.environ,OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',VECLIB_MAXIMUM_THREADS='1',NUMEXPR_NUM_THREADS='1')
            atomic_json(self.root/'browser-training.json',job)
            def run():
                jobpath=self.root/'browser-training.json'
                try:
                    marker=self.root/'rc25-diagnostics-ready.json'
                    status=connector_status(self.home,SR_CONNECTOR_HELPER)
                    prior={}
                    if marker.exists():prior=json.loads(v_read(self.root,marker.name,128*1024))
                    if status.get('state')!='installed_on_disk' or prior.get('sha256')!=status.get('source_sha256'):
                        job['message']='Updating and verifying the read-only diagnostics connector';atomic_json(jobpath,job)
                        connector_install(self.home,SR_CONNECTOR_HELPER)
                        job['message']='Reloading the dedicated diagnostics tunnel; recorders untouched';atomic_json(jobpath,job)
                        result=tunnel_reload(self.home,SR_CONNECTOR_HELPER)
                        if result.get('state')!='complete':raise ValueError('Diagnostics reload not verified')
                        status=connector_status(self.home,SR_CONNECTOR_HELPER)
                        atomic_json(marker,{'sha256':status['source_sha256'],'utc':iso(time.time())})
                    job['message']='Starting paired closed-audio screening';atomic_json(jobpath,job)
                    proc=subprocess.Popen(['/usr/bin/nice','-n','15',str(py),'-B','-c',code,str(source),hashlib.sha256(source.read_bytes()).hexdigest(),str(dependency),str(self.home)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,pass_fds=(fd,),start_new_session=True,env=env)
                    proc.wait()
                    if proc.returncode:raise ValueError('Paired worker exited '+str(proc.returncode))
                except Exception as e:atomic_json(jobpath,dict(job,state='failed',message=str(e)[:300],finished=iso(time.time())))
                finally:os.close(fd)
            threading.Thread(target=run,daemon=True).start()
        except BaseException:os.close(fd);raise

    def evaluation_report(self):
        root=self.safe_root()
        if not root.exists():return None
        for p in sorted(root.glob('evaluation-dev1-*'),reverse=True):
            if not re.fullmatch(r'evaluation-dev1-\d{8}T\d{6}Z',p.name):continue
            try:
                r=json.loads(v_read(root,p.name+'/report.json',256*1024))
                if r.get('mode')=='frozen_post_training_replay':return r
            except (OSError,ValueError,TypeError):continue
        return None
    def start(self, evaluation=False):
        management_web.m.check_protection(self.home/'BarkMonitor')
        if not evaluation and any(r.get('provenance',{}).get('queue_mode')=='independent' for r in v_labels(self.home/'BarkMonitor')['reviews'].values()):raise ValueError('Independent holdout exists; training is blocked until an exclusion-aware trainer is released')
        fd=self.lock()
        job={'state':'running','started':iso(time.time()),'message':'Retrieving and verifying pinned software','operation':'evaluation' if evaluation else 'training'}
        try:
            atomic_json(self.root/'browser-training.json',job)
            threading.Thread(target=self.run,args=(fd,job),daemon=True).start()
        except BaseException: os.close(fd);raise
    def run(self,fd,job):
        import subprocess,base64,zlib
        try:
            git=['/usr/bin/git','-C',str(self.home/'BarkMonitor-Source')]
            env=dict(os.environ,GIT_TERMINAL_PROMPT='0')
            subprocess.run(git+['-c','core.hooksPath=/dev/null','fetch','--no-tags','--no-recurse-submodules','https://github.com/TokyoWars/BarkMonitor.git','refs/heads/dashboard-releases'],env=env,check=True,timeout=90,capture_output=True,pass_fds=(fd,))
            raw=subprocess.check_output(git+['show',AI_TRAIN_COMMIT+':'+AI_TRAIN_PATH],timeout=15,pass_fds=(fd,))
            if len(raw)>256*1024:raise ValueError('Oversized training package')
            pkg=json.loads(raw)
            if pkg.get('version')!='0.5-dev1' or pkg.get('sha256')!=AI_TRAIN_SHA:raise ValueError('Unexpected training package')
            dec=zlib.decompressobj();code=dec.decompress(base64.b64decode(pkg['source'],validate=True),256*1024)
            if not dec.eof or dec.unused_data or dec.unconsumed_tail or hashlib.sha256(code).hexdigest()!=AI_TRAIN_SHA:raise ValueError('Training fingerprint mismatch')
            compile(code,'train-dev1.py','exec')
            py=self.home/'.barkmonitor-control-v04/yamnet-v041/f2aac8e291fe01ce5e917f2aab53cb7c/venv/bin/python3'
            job['message']='Offline training on verified recordings; live recorders unchanged';atomic_json(self.root/'browser-training.json',job)
            if job.get('operation')=='evaluation':
                marker=b"if __name__=='__main__':main()"
                if code.count(marker)!=1:raise ValueError('Unexpected trainer entrypoint')
                code=code.replace(marker,b'')+b'\n'+AI_EVAL_CODE.encode()+b'\nevaluate_frozen()\n'
                compile(code,'evaluate-dev1.py','exec')
                job['message']='Replaying all eligible post-training clips; no clip-count cap (20-minute safety timeout)';atomic_json(self.root/'browser-training.json',job)
            result=subprocess.run(['/usr/bin/nice','-n','10',str(py),'-B','-','--train-offline'],input=code,capture_output=True,timeout=1200,pass_fds=(fd,))
            if result.returncode:raise ValueError('Training returned exit '+str(result.returncode)+'; '+result.stderr.decode(errors='replace')[-600:])
            job.update(state='completed',message='Evaluation finished; see replay results below.' if job.get('operation')=='evaluation' else 'Training finished; see verified candidates below. No production activation.')
        except Exception as e:job.update(state='failed',message=str(e)[:800])
        finally:
            try:atomic_json(self.root/'browser-training.json',dict(job,finished=iso(time.time())))
            finally:os.close(fd)

AI_JS = r'''(()=>{const by=id=>document.getElementById(id);let token=null,busy=false;
function renderHistory(data,bar,label,details){
 const h=data.historical||{},a=data.active_learning||{},n=h.eligible||0,c=h.completed||0,done=h.state==='completed',pct=n?Math.min(100,100*c/n):done?100:0;
 bar.max=100;bar.value=pct;
 const start=Date.parse(h.started||''),end=Date.parse(h.finished||'')||Date.now(),elapsed=(end-start)/1000,rate=elapsed>0?c/elapsed:0;
 const eta=rate>0&&n>c&&h.state==='running'?Math.ceil((n-c)/rate/60):null;
 label.textContent=(h.state||'not started')+' · '+c.toLocaleString()+' / '+n.toLocaleString()+' recordings · '+pct.toFixed(1)+'%'+(rate>0?' · '+(rate*60).toFixed(1)+' clips/min':'')+(eta===null?'':' · estimated '+eta+' min remaining')+' · '+(h.failed||0)+' failed';
 const cts=a.counts||{},secs=h.bark_like_union_seconds;
 details.textContent='Human excerpt labels: '+(a.total||0)+' · target '+(cts.T||0)+' · other dog '+(cts.O||0)+' · noise '+(cts.N||0)+' · unsure '+(cts.U||0)+(typeof secs==='number'?' | AI-screened barking-like coverage '+(secs/60).toFixed(1)+' min (not verified target-dog time)':'');
}

function renderShadow(d){const s=d.shadow||{},w=s.worker||{},locked=d.job.state==='running'||!token;const recovery=s.recovery_eligible===true;const t=d.transition||{};if(s.independent){by('shadowEnable').disabled=true;by('shadowDisable').disabled=true;by('shadowStatus').textContent=(s.state||'unavailable')+' · standalone v0.5; v0.4 inference retired';const counts=['Scored blocks: '+(w.scored_blocks??'—'),'Dropped blocks: '+(w.dropped_blocks??'—'),'Errors: '+(w.errors??'—'),'Standalone v0.5 strong windows: '+(w.v05_strong_windows??'—'),'Candidate audio saved: '+(w.shadow_audio_saved??'—'),'Candidate audio missing: '+(w.shadow_audio_missing??'—'),'Independent audits saved: '+(w.audit_files??'—'),'Independent audits missing: '+(w.audit_audio_missing??'—'),'Last scored: '+(w.last_scored_utc||'—')];for(const v of (w.recent_windows||[]).slice(-20).reverse())counts.push(new Date(v.epoch_approx*1000).toLocaleString()+' · v0.5 standalone strong');by('shadowTimeline').textContent=counts.join('\n');return;}by('shadowEnable').disabled=locked||(!recovery&&(s.audio_enabled!==false||!s.original_barkprint_fresh))||!d.models.some(v=>v.id==='0.5-dev1-20261216T222710Z'&&v.verified);by('shadowDisable').disabled=locked||(!recovery&&(s.enabled!==true||!s.original_barkprint_fresh));by('shadowEnable').textContent=recovery?'Approve & fix / enable audio shadow':s.enabled?'Approve & upgrade live shadow audio':'Approve & enable audio shadow';by('shadowDisable').textContent=recovery?'Approve & recover v0.4 only':'Approve & disable live shadow';by('shadowStatus').textContent=(s.state||'unavailable')+(s.audio_enabled?' · audio-linked':s.enabled?' · metadata-only':'')+(s.error?' — '+s.error:'')+(w.error?' — '+w.error:'');const counts=['Scored blocks: '+(w.scored_blocks??0),'Dropped blocks: '+(w.dropped_blocks??0),'Errors: '+(w.errors??0),'v0.5-only strong windows: '+(w.v05_only_strong_windows??0),'v0.4-only strong windows: '+(w.v04_only_strong_windows??0),'Both strong: '+(w.both_strong_windows??0),'Maximum shadow processing seconds: '+(w.max_processing_seconds??0),'Shadow-only audio saved: '+(w.shadow_audio_saved??0),'Shadow-only audio missing: '+(w.shadow_audio_missing??0),'Shadow audio bytes: '+(w.shadow_audio_bytes??0),'Last scored: '+(w.last_scored_utc||'Not yet scored'),'Recent unverified windows (audio availability not established):'];for(const v of (w.recent_windows||[]).slice(-20).reverse()){counts.push(new Date(v.epoch_approx*1000).toLocaleString()+' · '+(v.v05_strong&&v.v04_strong?'both strong':v.v05_strong?'v0.5 strong only':'v0.4 strong only'))}by('shadowTimeline').textContent=counts.join('\n')}
async function changeShadow(enable){if(busy||!token||!confirm((enable?'Enable or upgrade audio-linked shadow? If unsuccessful, restore the previously working mode where possible.':'Disable live shadow or recover v0.4 only?')+' Only BarkPrint may restart; the original recorder is not restarted.'))return;busy=true;for(const id of ['train','evaluate','shadowEnable','shadowDisable'])by(id).disabled=true;try{const r=await fetch('/api/ai-management/shadow-'+(enable?'enable':'disable'),{method:'POST',headers:{'Content-Type':'application/json','X-BarkMonitor-Management-Token':token},body:'{}'});const d=await r.json();if(!r.ok)throw Error(d.error);by('job').textContent='Local transition started'}catch(e){by('job').textContent=String(e)}finally{busy=false;await refresh()}}
by('shadowEnable').onclick=()=>changeShadow(true);by('shadowDisable').onclick=()=>changeShadow(false);
async function transition(rollback){const btn=by(rollback?'standaloneRollback':'standaloneCutover');if(busy||!token||!confirm(rollback?'Restore the exact prior BarkPrint parallel configuration? Apple stays running.':'Start standalone v0.5 pilot? Only BarkPrint briefly restarts. First independent 5-minute audit must verify or prior configuration is restored. Apple remains unchanged.'))return;busy=true;btn.disabled=true;try{const r=await fetch('/api/ai-management/standalone-'+(rollback?'rollback':'cutover'),{method:'POST',headers:{'Content-Type':'application/json','X-BarkMonitor-Management-Token':token},body:'{}'});const d=await r.json();if(!r.ok)throw Error(d.error);by('job').textContent='BarkPrint transition is running.'}catch(e){by('job').textContent=String(e)}finally{busy=false;refresh()}};
by('standaloneCutover').onclick=()=>transition(false);by('standaloneRollback').onclick=()=>transition(true);
by('standalonePreflight').onclick=async()=>{if(busy||!token||!confirm('Prepare and test the standalone v0.5 core offline? Neither recorder is restarted.'))return;busy=true;by('standalonePreflight').disabled=true;try{const r=await fetch('/api/ai-management/standalone-preflight',{method:'POST',headers:{'Content-Type':'application/json','X-BarkMonitor-Management-Token':token},body:'{}'});const d=await r.json();if(!r.ok)throw Error(d.error);by('job').textContent='Standalone preflight is running.'}catch(e){by('job').textContent=String(e)}finally{busy=false;refresh()}};
by('diagInstall').onclick=async()=>{if(busy||!token||!confirm('Install the fixed read-only diagnostic adapter? Neither recording engine or tunnel will restart.'))return;busy=true;by('diagInstall').disabled=true;try{const r=await fetch('/api/ai-management/diagnostics-install',{method:'POST',headers:{'Content-Type':'application/json','X-BarkMonitor-Management-Token':token},body:'{}'});const d=await r.json();if(!r.ok)throw Error(d.error);by('job').textContent='Diagnostics update started'}catch(e){by('job').textContent=String(e)}finally{busy=false;await refresh()}};
by('diagReload').onclick=async()=>{if(busy||!token||!confirm('Reload only the dedicated diagnostics tunnel? Remote access may briefly disconnect. Neither recorder restarts.'))return;busy=true;by('diagReload').disabled=true;try{const r=await fetch('/api/ai-management/diagnostics-reload',{method:'POST',headers:{'Content-Type':'application/json','X-BarkMonitor-Management-Token':token},body:'{}'});const d=await r.json();if(!r.ok)throw Error(d.error);by('job').textContent='Diagnostics reload started'}catch(e){by('job').textContent=String(e)}finally{busy=false;await refresh()}};
by('pairedStart').onclick=async()=>{if(busy||!token)return;busy=true;by('pairedStart').disabled=true;try{const r=await fetch('/api/ai-management/rc25-paired',{method:'POST',headers:{'Content-Type':'application/json','X-BarkMonitor-Management-Token':token},body:'{}'});const d=await r.json();if(!r.ok)throw Error(d.error);by('pairedStatus').textContent='Starting combined upgrade and paired screening…'}catch(e){by('pairedStatus').textContent=String(e)}finally{busy=false;refresh()}};
by('compareStart').onclick=async()=>{if(busy||!token||!confirm('Compare the exact RC19 archive with frozen RC23 at 0.12? No recording, live model or official statistics changes.'))return;busy=true;by('compareStart').disabled=true;try{const r=await fetch('/api/ai-management/rc24-compare',{method:'POST',headers:{'Content-Type':'application/json','X-BarkMonitor-Management-Token':token},body:'{}'});const d=await r.json();if(!r.ok)throw Error(d.error);by('compareReport').textContent='Starting comparative replay…';}catch(e){by('compareReport').textContent=String(e)}finally{busy=false;refresh()}};
by('crossvalStart').onclick=async()=>{if(busy||!token||!confirm('Train a new candidate using current saved labels, five grouped folds and retrospective recheck? Existing frozen models, live capture and official evidence remain unchanged.'))return;busy=true;by('crossvalStart').disabled=true;try{const r=await fetch('/api/ai-management/rc23-crossval',{method:'POST',headers:{'Content-Type':'application/json','X-BarkMonitor-Management-Token':token},body:'{}'});const d=await r.json();if(!r.ok)throw Error(d.error);by('crossvalReport').textContent='Starting grouped cross-validation…';}catch(e){by('crossvalReport').textContent=String(e)}finally{busy=false;refresh()}};
by('sensitivityStart').onclick=async()=>{if(busy||!token||!confirm('Retrain and compare thresholds offline? Live capture and official evidence remain unchanged.'))return;busy=true;by('sensitivityStart').disabled=true;try{const r=await fetch('/api/ai-management/rc22-sensitivity',{method:'POST',headers:{'Content-Type':'application/json','X-BarkMonitor-Management-Token':token},body:'{}'});const d=await r.json();if(!r.ok)throw Error(d.error);by('sensitivityReport').textContent='Starting sensitivity calibration…';}catch(e){by('sensitivityReport').textContent=String(e)}finally{busy=false;refresh()}};
by('candidateStart').onclick=async()=>{if(busy||!token||!confirm('Train and compare an offline RC21 candidate? Live capture and official evidence remain unchanged.'))return;busy=true;by('candidateStart').disabled=true;try{const r=await fetch('/api/ai-management/rc21-candidate',{method:'POST',headers:{'Content-Type':'application/json','X-BarkMonitor-Management-Token':token},body:'{}'});const d=await r.json();if(!r.ok)throw Error(d.error);by('candidateReport').textContent='Starting candidate…';}catch(e){by('candidateReport').textContent=String(e)}finally{busy=false;refresh()}};
by('historicalStart').onclick=async()=>{if(busy||!token||!confirm('Replay historical verified audio at low priority? No deletion, no evidence or recording changes.'))return;busy=true;by('historicalStart').disabled=true;try{const r=await fetch('/api/ai-management/historical-replay',{method:'POST',headers:{'Content-Type':'application/json','X-BarkMonitor-Management-Token':token},body:'{}'});const d=await r.json();if(!r.ok)throw Error(d.error);by('historicalReport').textContent='Starting historical replay…';}catch(e){by('historicalReport').textContent=String(e)}finally{busy=false;refresh()}};
async function refresh(){if(busy)return;try{const r=await fetch('/api/ai-management/status',{cache:'no-store'});const d=await r.json();if(!r.ok)throw Error(d.error);token=d.token;renderShadow(d);const p=d.rc25_paired||{};by('pairedStart').disabled=!token||d.job.state==='running'||d.transition?.state!=='complete'||d.transition?.active_path!=='standalone';by('pairedStatus').textContent=(d.job.operation==='rc25_paired'?d.job.message:p.state||'not started')+' · '+(p.completed||0)+' / '+(p.eligible||0)+' checked · '+(p.cache_reused||0)+' reused · '+(p.newly_scored||0)+' newly scored · '+(p.remaining_new||0)+' remaining for next batch';by('pairedBar').value=p.eligible?100*(p.completed||0)/p.eligible:0;by('pairedReport').textContent=JSON.stringify(p,null,2);by('evidenceLeads').textContent=JSON.stringify(d.rc25_evidence||{},null,2);by('compareStart').disabled=!token||d.job.state==='running'||d.transition?.state!=='complete'||d.transition?.active_path!=='standalone';const cmp=d.rc24_compare||{},n=cmp.eligible||0,c=cmp.completed||0;by('compareBar').value=n?100*c/n:0;const elapsed=(Date.now()-Date.parse(cmp.started||''))/1000,rate=elapsed>0?c/elapsed:0,eta=cmp.state==='running'&&rate>0&&n>c?' · estimated '+Math.ceil((n-c)/rate/60)+' min remaining':'';by('compareStatus').textContent=(cmp.state||'not started')+' · '+c+' / '+n+' · '+(n?(100*c/n).toFixed(1):'0')+'% · '+(cmp.paired||0)+' paired · '+(cmp.cache_reused||0)+' cached results reused · '+Math.max(0,(cmp.paired||0)-(cmp.cache_reused||0))+' newly scored · '+(cmp.failed||0)+' failed'+eta;by('compareReport').textContent=JSON.stringify(cmp,null,2);by('crossvalStart').disabled=!token||d.job.state==='running'||d.transition?.state!=='complete'||d.transition?.active_path!=='standalone';by('crossvalReport').textContent=JSON.stringify(d.rc23_crossval||{},null,2);by('sensitivityStart').disabled=!token||d.job.state==='running'||d.transition?.state!=='complete'||d.transition?.active_path!=='standalone';by('sensitivityReport').textContent=JSON.stringify(d.rc22_sensitivity||{},null,2);by('candidateStart').disabled=!token||d.job.state==='running'||d.transition?.state!=='complete'||d.transition?.active_path!=='standalone';by('candidateReport').textContent=JSON.stringify(d.rc21_candidate||{},null,2);by('historicalStart').disabled=!token||d.job.state==='running'||d.transition?.state!=='complete'||d.transition?.active_path!=='standalone';const h=d.historical||{};renderHistory(d.historical_aggregate||{},by('historyBar'),by('historyText'),by('historyLabels'));by('historicalReport').textContent=JSON.stringify(h,null,2);by('standalonePreflight').disabled=!token||d.job.state==='running'||!d.models.some(v=>v.id==='0.5-dev1-20261216T222710Z'&&v.verified);by('standaloneReport').textContent=JSON.stringify(d.standalone||{},null,2);const diag=d.diagnostics||{};const t=d.transition||{};const lock=!token||d.job.state==='running';by('standaloneCutover').disabled=lock||t.active_path!=='parallel'||diag.state!=='installed_on_disk'||d.standalone?.state!=='passed';by('standaloneRollback').disabled=lock||!t.backup||!['standalone','parallel'].includes(t.active_path)||t.state==='rolled_back';by('transitionReport').textContent=JSON.stringify(t,null,2);by('diagState').textContent=(diag.state||'unavailable')+(diag.error?' · '+diag.error:'');by('diagInstall').disabled=!token||d.job.state==='running'||diag.state!=='eligible';by('diagReload').disabled=!token||d.job.state==='running'||diag.state!=='installed_on_disk';by('job').textContent=d.job.state?d.job.state+': '+d.job.message:'No browser training job yet';by('train').disabled=d.job.state==='running'||!token;by('evaluate').disabled=by('train').disabled||!d.models.some(v=>v.id==='0.5-dev1-20261216T222710Z'&&v.verified);by('evaluation').textContent=d.evaluation?JSON.stringify(d.evaluation,null,2):'No frozen-model replay yet.';by('pin').textContent=d.training_version+' · '+d.commit+' · '+d.software_sha256;const m=by('models');m.replaceChildren();for(const v of d.models){const a=document.createElement('section');a.className='panel';const h=document.createElement('h3');h.textContent=v.id+' — '+(v.verified?'Model checksum verified':'Not verified');a.append(h);const p=document.createElement('pre');p.textContent=JSON.stringify(v,null,2);a.append(p);m.append(a)}if(!d.models.length)m.textContent='No candidate reports found.'}catch(e){by('job').textContent=String(e);for(const id of ['train','evaluate','shadowEnable','shadowDisable','diagInstall','diagReload','standalonePreflight','standaloneCutover','standaloneRollback'])by(id).disabled=true}}
by('evaluate').onclick=async()=>{if(busy||!token||!confirm('Evaluate the frozen first candidate on new reviewed audio? No retraining or production changes.'))return;busy=true;by('evaluate').disabled=true;by('train').disabled=true;try{const r=await fetch('/api/ai-management/evaluate',{method:'POST',headers:{'Content-Type':'application/json','X-BarkMonitor-Management-Token':token},body:'{}'});const d=await r.json();if(!r.ok)throw Error(d.error);by('job').textContent='Replay started'}catch(e){by('job').textContent=String(e)}finally{busy=false;await refresh()}};by('refresh').onclick=refresh;by('train').onclick=async()=>{if(busy||!token||!confirm('Approve offline training with the pinned GitHub software? Existing candidate models and original audio remain unchanged.'))return;busy=true;by('train').disabled=true;try{const r=await fetch('/api/ai-management/train',{method:'POST',headers:{'Content-Type':'application/json','X-BarkMonitor-Management-Token':token},body:'{}'});const d=await r.json();if(!r.ok)throw Error(d.error);by('job').textContent='Training started'}catch(e){by('job').textContent=String(e)}finally{busy=false;await refresh()}};refresh();setInterval(refresh,5000)})();'''

# Password-free trusted LAN access for fixed update and AI actions only.
LAN_ADMIN_NET = ipaddress.IPv4Network('192.168.1.0/24')
LAN_ADMIN_HOST = '192.168.1.150'
LAN_FORWARD_HEADERS = ('Forwarded','X-Forwarded-For','X-Forwarded-Host','X-Forwarded-Proto','X-Real-IP','Via','CF-Connecting-IP','True-Client-IP')


def lan_admin(h):
    if getattr(h.server,'lan_admin_enabled',False) is not True:return False
    try:
        bind,port=h.server.server_address[:2];peer=ipaddress.IPv4Address(h.client_address[0])
        return (bind==LAN_ADMIN_HOST and peer in LAN_ADMIN_NET and peer not in (LAN_ADMIN_NET.network_address,LAN_ADMIN_NET.broadcast_address) and management_web.exact_header(h,'Host',f'{bind}:{port}') and not any(h.headers.get_all(k,[]) for k in LAN_FORWARD_HEADERS))
    except (ValueError,TypeError,AttributeError):return False


_RC16_LOOPBACK_MANAGEMENT = management_web.local
def trusted_management(h):
    return _RC16_LOOPBACK_MANAGEMENT(h) or lan_admin(h)

# Reuse the exact hash-pinned fixed request and checkpoint implementation.
management_web.local = trusted_management
management_web.SCRIPT = management_web.SCRIPT.replace(
    'Local management access. Review each request before approving. This trusts users and programs on this Mac.',
    'Trusted management access. Review each exact request before approving. This trusts devices on your home LAN and the recording Mac.')
management_web.SCRIPT = management_web.SCRIPT.replace(
    'LAN review only. Approve or reject on the BarkMonitor MacBook. ',
    'Review-only access. Open BarkMonitor from the trusted home LAN for approval. ')
management_web.SCRIPT = management_web.SCRIPT.replace(
    "if(!d.local){const a=node('a','Open local approval on this Mac');a.href=d.local_url;a.rel='noopener';mode.append(a)}",
    '')
management_web.MARKUP = management_web.MARKUP.replace(
    'Backup approval requires the offline Terminal utility with recorder and dashboard stopped.',
    'Full offline backup is separate and requires both recorder and dashboard stopped; no browser approval for destructive or offline operations.')

def ai_admin(h):
    return trusted_management(h)


def admin_origin(h):
    return 'http://'+h.server.management_host


def updater_request(path='/',fields=None):
    # Fixed local destination, no user-supplied host/path, redirects or generic proxy.
    import http.client
    from urllib.parse import urlencode
    if path not in ('/','/stage','/activate'):raise ValueError('Unknown updater action')
    if (fields is None)!=(path=='/'):raise ValueError('Invalid updater method')
    conn=http.client.HTTPConnection('127.0.0.1',8767,timeout=180)
    try:
        if fields is None:conn.request('GET','/')
        else:conn.request('POST',path,body=urlencode(fields).encode(),headers={'Origin':'http://127.0.0.1:8767','Content-Type':'application/x-www-form-urlencoded'})
        r=conn.getresponse();raw=r.read(65537)
        if r.status!=200 or len(raw)>65536:raise ValueError('Local updater unavailable')
        return raw.decode('utf-8')
    finally:conn.close()


def updater_info(page):
    # Parse only the known local updater's fixed fields; never relay its HTML/token.
    from html.parser import HTMLParser
    class Parser(HTMLParser):
        def __init__(self):super().__init__();self.forms={};self.form=None;self.parts=[];self.tag=None
        def handle_starttag(self,tag,attrs):
            a=dict(attrs)
            if tag=='form':self.form=a.get('action');self.forms[self.form]={}
            if tag=='input' and self.form in ('/stage','/activate') and a.get('type')=='hidden':self.forms[self.form][a.get('name')]=a.get('value','')
            if tag in ('p','h2','pre'):self.tag=tag
        def handle_endtag(self,tag):
            if tag=='form':self.form=None
            if tag==self.tag:self.parts.append('\n');self.tag=None
        def handle_data(self,data):
            if self.tag:self.parts.append(data)
    p=Parser();p.feed(page);stage=p.forms.get('/stage',{});act=p.forms.get('/activate',{})
    token=stage.get('token','')
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}',token):raise ValueError('Unexpected updater form')
    if act and (set(act)!={'token','release','commit'} or act['token']!=token or not re.fullmatch(r'[0-9a-f]{64}',act['release']) or not re.fullmatch(r'[0-9a-f]{40}',act['commit'])):raise ValueError('Unexpected staged candidate')
    return token,act,''.join(p.parts)[:16000]


def lan_updates_get(h,path):
    if path!='/software-updates':return False
    if not ai_admin(h) or h.headers.get('Sec-Fetch-Site') in ('cross-site','same-site'):
        management_web.send(h,{'error':'Trusted LAN or local access required'},403);return True
    try:
        _,act,info=updater_info(updater_request())
        token=html.escape(h.server.management_token,quote=True)
        body='<h1>Software updates</h1><p>Password-free trusted LAN management. Dashboard only; recording engines are not restarted by a dashboard update.</p><pre>'+html.escape(info)+'</pre>'
        def form(action,fields,label):
            return '<form method="post" action="/software-updates/'+action+'"><input type="hidden" name="token" value="'+token+'">'+''.join('<input type="hidden" name="'+k+'" value="'+html.escape(v,quote=True)+'">' for k,v in fields.items())+'<button>'+label+'</button></form>'
        body+=form('stage',{},'Check GitHub &amp; Stage')
        if act:body+=form('activate',{k:act[k] for k in ('release','commit')},'Approve &amp; Install')+'<p>Installation restarts the dashboard. If the connection closes, reopen this page to see the updater result. Do not click again until the status is known.</p>'
        body+='<p><a href="/software-updates">Refresh status</a> · <a href="/#management-page">Back to Management</a></p>'
        b=('<!doctype html><html lang="en"><meta charset="utf-8"><title>Software updates</title><style>'+management_web.LOCAL_STYLE+'pre{white-space:pre-wrap;overflow-wrap:anywhere}</style><main>'+body+'</main></html>').encode()
        h.send_response(200);h.send_header('Content-Type','text/html; charset=utf-8');h.send_header('Content-Length',str(len(b)));h.send_header('Cache-Control','no-store');h.send_header('X-Frame-Options','DENY');h.send_header('X-Content-Type-Options','nosniff');h.send_header('Referrer-Policy','same-origin');h.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'");h.end_headers();h.wfile.write(b)
    except (OSError,ValueError) as e:management_web.send(h,{'error':str(e)[:250]},503)
    return True


def lan_updates_post(h,path):
    if path not in ('/software-updates/stage','/software-updates/activate'):return False
    exact=management_web.exact_header
    if not ai_admin(h) or not exact(h,'Origin',admin_origin(h)) or h.headers.get('Sec-Fetch-Site') not in (None,'same-origin'):
        management_web.send(h,{'error':'Same-origin LAN approval required'},403);return True
    fd=None
    try:
        from urllib.parse import parse_qs
        if not exact(h,'Content-Type','application/x-www-form-urlencoded') or h.headers.get_all('Transfer-Encoding',[]) or len(h.headers.get_all('Content-Length',[]))!=1:raise ValueError('Invalid form')
        n=int(h.headers['Content-Length']);h.connection.settimeout(10)
        if not 0<n<=1024:raise ValueError('Invalid length')
        q=parse_qs(h.rfile.read(n).decode(),strict_parsing=True,max_num_fields=3)
        token=q.get('token',[])
        if len(token)!=1 or not re.fullmatch(r'[A-Za-z0-9_-]{43}',token[0]) or not secrets.compare_digest(token[0],h.server.management_token):raise ValueError('Invalid approval token')
        activate=path.endswith('/activate');expected={'token','release','commit'} if activate else {'token'}
        if set(q)!=expected or any(len(v)!=1 for v in q.values()):raise ValueError('Invalid fixed action')
        management_web.m.check_protection(h.server.store.root)
        fd=h.server.store.ai_management.lock()
        upstream,act,_=updater_info(updater_request());fields={'token':upstream}
        if activate:
            if not act or any(q[k]!=[act[k]] for k in ('release','commit')):raise ValueError('Candidate changed; stage again')
            fields.update({k:act[k] for k in ('release','commit')})
        updater_request('/activate' if activate else '/stage',fields)
        h.send_response(303);h.send_header('Location','/software-updates');h.send_header('Content-Length','0');h.end_headers()
    except (OSError,ValueError) as e:
        try:management_web.send(h,{'error':str(e)[:250]},409)
        except OSError:pass
    finally:
        if fd is not None:os.close(fd)
    return True


AI_CURRENT_MARKUP='<header><div class="row"><h1>AI Management</h1><span class="spacer"></span><a href="/ai-management/archive">Advanced &amp; historical reports</a></div><p class="tiny">BarkMonitor 2.2.0-rc27</p></header>\n<section class="panel" aria-labelledby="healthTitle"><div class="row"><h2 id="healthTitle">Live BarkPrint</h2><span class="spacer"></span><span class="pill" id="liveState">Checking…</span></div><p id="liveInfo">Checking recording health…</p><p class="tiny">Training is offline. Original recordings and official statistics are not changed.</p></section>\n<section class="panel" aria-labelledby="trainTitle"><h2 id="trainTitle">Train a new model</h2><p>Use the latest saved human labels, with five grouped validation folds and a separate retrospective recheck.</p><div class="row"><button class="primary" id="crossvalStart" disabled>Approve &amp; train new development candidate</button><button id="refresh">Refresh</button></div>\n<p id="actionError" role="alert" hidden></p><div id="trainingStatus" role="status" aria-live="polite"><h3 id="jobTitle">Checking training status…</h3><p id="jobDetail"></p><progress id="trainProgress" max="100" aria-label="Training stage progress" hidden></progress><p id="progressText" class="tiny"></p><p id="snapshot" class="tiny"></p></div></section>\n<section class="panel" id="latestResult" hidden aria-labelledby="resultTitle"><h2 id="resultTitle">Latest training result</h2><p id="resultSummary" class="note"></p><div class="scroll"><table><thead><tr><th>Development validation</th><th>Live baseline (0.15)</th><th id="candidateHeading">New candidate</th></tr></thead><tbody><tr><th>Target examples detected</th><td id="baselineTarget"></td><td id="candidateTarget"></td></tr><tr><th>False positives</th><td id="baselineNoise"></td><td id="candidateNoise"></td></tr></tbody></table></div><p id="recheck"></p><p><strong>Next step:</strong> Independent validation on fresh labeled audio; no production activation here.</p><p class="tiny">Grouped development estimates are not independent accuracy, target identity is unverified, and other-dog discrimination is not established.</p><details><summary>Model fingerprint and validation details</summary><pre id="resultDetails"></pre></details></section>\n<p class="tiny" id="statusTime" role="status"></p>\n'
AI_CURRENT_JS="(()=>{'use strict';\nconst by=id=>document.getElementById(id),set=(id,value)=>{by(id).textContent=value;};\nlet token=null,busy=false,loading=false;\nconst op='rc23_crossval', fmt=n=>Number.isSafeInteger(n)?n.toLocaleString():'—';\nconst percent=(a,b)=>b>0?' ('+(100*a/b).toFixed(1)+'%)':'';\nconst fraction=(a,b)=>fmt(a)+' / '+fmt(b)+percent(a,b);\nfunction progress(value,text){const p=by('trainProgress');p.hidden=false;if(value===null)p.removeAttribute('value');else p.value=Math.min(100,Math.max(0,value));set('progressText',text);}\nfunction result(c){\n const rows=c.curves?.combined||[],base=rows.find(x=>x.model==='baseline'&&x.threshold===.15),s=c.selection,chosen=s&&rows.find(x=>x.model===s.model&&x.threshold===s.threshold);\n by('latestResult').hidden=true;\n if(c.state!=='completed'||!base||!chosen||!c.candidate_id||c.prospective_validation_required!==true)return;\n set('resultSummary',s.model==='candidate'?'New candidate selected for further validation, threshold '+s.threshold+'. Not activated.':'Baseline retained by development validation; new candidate remains experimental.');\n const p=s.model==='candidate'?chosen:rows.find(x=>x.model==='candidate'&&x.threshold===.15);\n set('candidateHeading',p?'New candidate ('+p.threshold+')':'New candidate');\n set('baselineTarget',fraction(base.detected,base.targets));set('baselineNoise',fraction(base.false_positives,base.noise));\n set('candidateTarget',p?fraction(p.detected,p.targets):'—');set('candidateNoise',p?fraction(p.false_positives,p.noise):'—');\n const b=c.recheck_baseline,r=c.recheck_selected;\n set('recheck',b&&r?'Retrospective recheck (baseline vs selected): target '+fmt(b.detected)+' / '+fmt(b.targets)+' vs '+fmt(r.detected)+' / '+fmt(r.targets)+'; false positives '+fmt(b.false_positives)+' / '+fmt(b.noise)+' vs '+fmt(r.false_positives)+' / '+fmt(r.noise)+'.':'Retrospective recheck unavailable.');\n set('resultDetails',JSON.stringify(c,null,2));by('latestResult').hidden=false;\n}\nfunction render(d){\n const j=d.job||{},c=d.rc23_crossval||{},s=d.shadow||{},w=s.worker||{},t=d.transition||{};\n const healthy=t.state==='complete'&&t.active_path==='standalone'&&s.independent===true&&w.fresh_running_report===true&&w.errors===0&&w.dropped_blocks===0&&w.audit_errors===0;\n set('liveState',healthy?'Healthy · standalone v0.5':'Check live capture');\n set('liveInfo','Scored blocks '+fmt(w.scored_blocks)+' · dropped '+fmt(w.dropped_blocks)+' · errors '+fmt(w.errors)+' · missing audits '+fmt(w.audit_audio_missing));\n by('crossvalStart').disabled=busy||!token||!healthy||j.state==='running';\n const own=j.operation===op, running=own&&j.state==='running';\n by('trainProgress').hidden=true;set('progressText','');set('snapshot','');\n if(running){\n  set('jobTitle','Training in progress');set('jobDetail',j.message||'Preparing training…');\n  // The shared job may have started before the worker overwrote the previous report.\n  if(c.state==='running'){\n   if(Number.isSafeInteger(c.review_total)&&Number.isSafeInteger(c.active_total))set('snapshot',fmt(c.review_total)+' whole-recording labels · '+fmt(c.active_total)+' excerpts');\n   if(!Number.isSafeInteger(c.eligible))progress(null,'Preparing review snapshot…');\n   else if(c.eligible>0&&c.completed<c.eligible)progress(100*c.completed/c.eligible,fmt(c.completed)+' / '+fmt(c.eligible)+' entries prepared');\n   else if(c.folds_completed<5&&c.eligible>0)progress(100*(c.folds_completed||0)/5,fmt(c.folds_completed||0)+' / 5 validation folds completed');\n   else progress(null,'Final model fitting and recheck');\n  }else progress(null,'Waiting for new training report…');\n  by('latestResult').hidden=true;return;\n }\n if(own&&['failed','interrupted'].includes(j.state)){set('jobTitle',j.state==='failed'?'Training failed':'Training interrupted');set('jobDetail',j.message||'Check the training job.');by('latestResult').hidden=true;return;}\n if(j.state==='running'){set('jobTitle','Another AI operation is running');set('jobDetail',j.message||'Check advanced tools.');}\n else if(c.state==='completed'){set('jobTitle','Training complete');set('jobDetail','All five validation folds and the retrospective recheck finished.');progress(100,fmt(c.completed)+' / '+fmt(c.eligible)+' entries processed · '+fmt(c.folds_completed)+' / 5 folds');}\n else if(c.state==='running'){set('jobTitle','Training status uncertain');set('jobDetail','Report says running but no active job was found. Refresh or inspect advanced tools.');}\n else if(c.state==='failed'||c.state==='unavailable'){set('jobTitle','Training report '+c.state);set('jobDetail','Inspect advanced tools before retrying.');}\n else {set('jobTitle','Ready to train');set('jobDetail','No grouped candidate training report yet.');}\n if(Number.isSafeInteger(c.review_total)&&Number.isSafeInteger(c.active_total))set('snapshot','Training snapshot: '+fmt(c.review_total)+' whole-recording labels · '+fmt(c.active_total)+' excerpts');\n if(c.state==='completed')result(c);else by('latestResult').hidden=true;\n}\nasync function refresh(){\n if(loading||busy)return;loading=true;\n try{const r=await fetch('/api/ai-management/status',{cache:'no-store'}),d=await r.json();if(!r.ok)throw Error(d.error||'Status unavailable');token=d.token;render(d);set('statusTime','Status updated '+new Date().toLocaleTimeString());}\n catch(e){token=null;by('crossvalStart').disabled=true;set('statusTime','Unable to refresh: '+String(e));set('liveState','Status unavailable');}\n finally{loading=false;}\n}\nby('refresh').onclick=refresh;\nby('crossvalStart').onclick=async()=>{\n if(busy||loading||!token||!confirm('Train a new offline development candidate using current saved labels? Existing models and recordings stay unchanged.'))return;\n busy=true;by('crossvalStart').disabled=true;by('actionError').hidden=true;by('latestResult').hidden=true;\n set('jobTitle','Starting training…');set('jobDetail','Waiting for local worker.');progress(null,'');\n try{const r=await fetch('/api/ai-management/rc23-crossval',{method:'POST',headers:{'Content-Type':'application/json','X-BarkMonitor-Management-Token':token},body:'{}'});const d=await r.json();if(!r.ok)throw Error(d.error||'Training could not start');}\n catch(e){set('actionError',String(e));by('actionError').hidden=false;}\n finally{busy=false;await refresh();}\n};\nrefresh();setInterval(refresh,3000);\n})();\n"

def ai_get(h,path):
    if path not in ('/ai-management','/ai-management/archive','/api/ai-management/status'):return False
    if not ai_admin(h) or (path.endswith('/status') and h.headers.get('Sec-Fetch-Site') in ('cross-site','same-site')):
        management_web.send(h,{'error':'Open AI Management on the trusted LAN or recording MacBook.'},403);return True
    if path.endswith('/status'):
        try:management_web.send(h,dict(h.server.store.ai_management.status(),token=h.server.management_token))
        except (OSError,ValueError,TypeError,KeyError) as e:management_web.send(h,{'error':str(e)[:300]},503)
    else:
        import base64
        back=html.escape(h.server.management_back,quote=True)
        if path=='/ai-management':
            script=AI_CURRENT_JS
            b=('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>AI Management</title><style>'+management_web.LOCAL_STYLE+'pre{white-space:pre-wrap;overflow-wrap:anywhere}progress{width:100%;height:14px}#trainingStatus{margin-top:18px}#actionError{color:#9f2828}</style><main><a href="'+back+'#management-page">Back to Management</a>'+AI_CURRENT_MARKUP+'</main><script>'+script+'</script></html>').encode()
        else:
            script=AI_JS
            b=('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>AI Management</title><style>'+management_web.LOCAL_STYLE+'pre{white-space:pre-wrap;overflow-wrap:anywhere}</style><main><a href="'+back+'#management-page">Back to Management</a> · <a href="/ai-management">Current AI Management</a><h1>Advanced &amp; historical reports</h1><section class="panel"><h2>Historical audio replay</h2><p class="note">Scan verified original WAVs from all available sessions and runs. Results are screening leads, not verified dog identity. Protected blind/audit intervals and test recordings are excluded; original audio and official statistics are unchanged. Repeat to resume or process new audio with the same model.</p><button id="historicalStart" disabled>Approve &amp; reprocess historical audio</button><section class="panel"><h2>RC25 paired screening and setup</h2><p>One approval updates read-only diagnostics, reloads only the diagnostics tunnel if required, and compares both frozen models on verified closed recordings collected after the candidate freeze. Up to 500 new recordings per batch. Neither recorder is restarted. No production filtering.</p><button id="pairedStart" disabled>Approve &amp; run RC25 setup and paired screening</button><progress id="pairedBar" max="100" value="0" style="width:100%"></progress><p id="pairedStatus" role="status">Not started</p><details><summary>Paired results</summary><pre id="pairedReport">Not started</pre></details><details><summary>County evidence screening leads (not verified violations)</summary><pre id="evidenceLeads">Not started</pre></details></section><section class="panel"><h2>RC24 comparative historical replay</h2><p>Frozen RC19 v0.5 at 0.15 versus frozen RC23 candidate at 0.12 on the same verified historical audio. Results are barking-like coverage, not verified target identity.</p><button id="compareStart" disabled>Approve &amp; run RC24 comparative replay</button><progress id="compareBar" max="100" value="0" style="width:100%"></progress><p id="compareStatus" role="status">Not started</p><details><summary>Comparison details</summary><pre id="compareReport">Not started</pre></details></section><section class="panel"><h2>New development candidate · grouped cross-validation</h2><p>Five development folds, separate whole-clip and excerpt comparisons, and a retrospective recheck. No production or evidence changes.</p><button id="crossvalStart" disabled>Approve &amp; train new development candidate</button><pre id="crossvalReport" role="status">Not started</pre></section><section class="panel"><h2>RC22 sensitivity optimization</h2><p>Retrain on the latest eligible reviews and compare nine thresholds per model. Calibration is separate from the retrospective recheck. No live or official statistics changes.</p><button id="sensitivityStart" disabled>Approve &amp; run RC22 sensitivity optimization</button><pre id="sensitivityReport" role="status">Not started</pre></section><section class="panel"><h2>RC21 offline candidate</h2><p>Compare the frozen baseline with a new candidate trained on confirmed events and development excerpts. No official statistics or live model changes.</p><button id="candidateStart" disabled>Approve &amp; train RC21 candidate</button><pre id="candidateReport" role="status">Not started</pre></section><progress id="historyBar" max="100" value="0" style="width:100%"></progress><p id="historyText" role="status">Not started</p><p id="historyLabels"></p><details><summary>Detailed historical analysis</summary><pre id="historicalReport">Not started</pre></details><p>After completion, select AI Active Learning — 20 short excerpts on the Recordings page. Only selective excerpt labels are requested; no need to listen to every recording.</p></section><section class="panel"><h2>Offline candidate training</h2><p class="note">Existing models are discovered automatically; no retraining required. Model checksum verification is not independent evaluation. Production activation and suppression are disabled. Live shadow is observational only.</p><p id="pin" class="tiny"></p><button id="refresh">Refresh</button> <button id="train" class="primary" disabled>Approve &amp; train candidate</button><p id="job" role="status">Loading...</p></section><section class="panel"><h2>Frozen candidate evaluation</h2><p>Compares v0.5-dev1 and v0.4 on all eligible reviewed recordings captured after training, without changing either recorder. Overlapping, training, uncertain, AI-suggested development and candidate-triggered shadow-only clips are excluded and counted. Not a live recall or identity validation. The replay has a 20-minute safety timeout.</p><button id="evaluate" disabled>Approve &amp; evaluate existing candidate</button><pre id="evaluation">Loading...</pre></section><section class="panel"><h2>Live BarkPrint recognition</h2><p class="note">Parallel mode compares v0.4 and v0.5; standalone mode uses only v0.5. One BarkPrint microphone stream, Apple remains independent. Strong windows may save four seconds of original PCM within a 1 GiB/day budget and 20 GiB reserve. No suppression or identity validation. Old comparison history remains available.</p><button id="shadowEnable" disabled>Approve &amp; enable live shadow</button> <button id="shadowDisable" disabled>Approve &amp; disable live shadow</button><p id="shadowStatus" role="status">Loading...</p><pre id="shadowTimeline"></pre></section><section class="panel"><h2>Remote read-only diagnostics</h2><p>RC18 read-only diagnostics support both historical parallel runs and independent v0.5 capture, plus saved reviews and evaluation reports. Tests exact counts against the saved review data before installing. Preserves every existing tool, including read-only history and reviewed BarkPrint WAV access; no blind prediction access. Original recordings remain intact. No recorder or tunnel restart during installation. If necessary, approve reloading only the dedicated diagnostics connection.</p><p id="diagState" role="status"></p><button id="diagInstall" disabled>Approve &amp; update read-only diagnostics</button> <button id="diagReload" disabled>Approve &amp; reload diagnostics connection</button></section><section class="panel"><h2>Standalone v0.5 cutover</h2><p>Offline preflight is retained. The approved live pilot briefly restarts only BarkPrint using standalone v0.5, checks capture/scoring and the first independent five-minute audit, and restores the exact previous parallel configuration if verification fails. Apple is not restarted. AI remains unverified and suppression disabled.</p><button id="standaloneCutover" disabled>Approve &amp; start standalone v0.5 pilot</button> <button id="standaloneRollback" disabled>Approve &amp; restore prior parallel BarkPrint</button><pre id="transitionReport"></pre><button id="standalonePreflight" disabled>Approve &amp; prepare standalone v0.5</button><pre id="standaloneReport"></pre></section><h2>Candidate models</h2><div id="models"></div></main><script>'+AI_JS+'</script></html>').encode()
        digest=base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
        h.send_response(200);h.send_header('Content-Type','text/html; charset=utf-8');h.send_header('Content-Length',str(len(b)));h.send_header('Cache-Control','no-store');h.send_header('X-Frame-Options','DENY');h.send_header('X-Content-Type-Options','nosniff');h.send_header('Referrer-Policy','same-origin');h.send_header('Content-Security-Policy',"default-src 'none'; script-src 'sha256-"+digest+"'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'");h.end_headers();h.wfile.write(b)
    return True

def ai_post(h,path):
    if path not in ('/api/ai-management/train','/api/ai-management/evaluate','/api/ai-management/shadow-enable','/api/ai-management/shadow-disable','/api/ai-management/diagnostics-install','/api/ai-management/diagnostics-reload','/api/ai-management/standalone-preflight','/api/ai-management/standalone-cutover','/api/ai-management/standalone-rollback','/api/ai-management/historical-replay','/api/ai-management/rc21-candidate','/api/ai-management/rc22-sensitivity','/api/ai-management/rc23-crossval','/api/ai-management/rc24-compare','/api/ai-management/rc25-paired'):return False
    exact=management_web.exact_header
    if not ai_admin(h) or not exact(h,'Origin',admin_origin(h)) or h.headers.get('Sec-Fetch-Site') not in (None,'same-origin') or not exact(h,'X-BarkMonitor-Management-Token',h.server.management_token):
        management_web.send(h,{'error':'Trusted LAN or local same-origin approval required'},403);return True
    try:
        if not exact(h,'Content-Type','application/json') or not exact(h,'Content-Length','2') or h.headers.get_all('Transfer-Encoding',[]):raise ValueError('Invalid fixed training request')
        h.connection.settimeout(10)
        if h.rfile.read(2)!=b'{}':raise ValueError('Invalid fixed training request')
        if path.endswith('/rc25-paired'):h.server.store.ai_management.start_paired()
        elif path.endswith('/rc24-compare'):h.server.store.ai_management.start_compare()
        elif path.endswith('/rc23-crossval'):h.server.store.ai_management.start_crossval()
        elif path.endswith('/rc22-sensitivity'):h.server.store.ai_management.start_sensitivity()
        elif path.endswith('/rc21-candidate'):h.server.store.ai_management.start_candidate()
        elif path.endswith('/historical-replay'):h.server.store.ai_management.start_historical()
        elif path.endswith('/standalone-cutover'):h.server.store.ai_management.start_cutover()
        elif path.endswith('/standalone-rollback'):h.server.store.ai_management.start_cutover(rollback=True)
        elif path.endswith('/standalone-preflight'):h.server.store.ai_management.start_standalone()
        elif path.endswith('/diagnostics-reload'):h.server.store.ai_management.start_diagnostics_reload()
        elif path.endswith('/diagnostics-install'):h.server.store.ai_management.start_diagnostics()
        elif path.endswith('/shadow-enable'):h.server.store.ai_management.start_shadow(True)
        elif path.endswith('/shadow-disable'):h.server.store.ai_management.start_shadow(False)
        elif path.endswith('/evaluate'):h.server.store.ai_management.start(evaluation=True)
        else:h.server.store.ai_management.start()
        management_web.send(h,{'ok':True},202)
    except (OSError,ValueError) as e:management_web.send(h,{'error':('Training already running' if isinstance(e,BlockingIOError) else str(e)[:300])},409)
    return True

class AIManagementHandler(management_web.LocalHandler):
    def do_GET(self):
        path=urlsplit(self.path).path
        if not lan_updates_get(self,path) and not ai_get(self,path):super().do_GET()
    def do_POST(self):
        if not lan_updates_post(self,self.path) and not ai_post(self,self.path):super().do_POST()


class Store:
    def __init__(self, root):
        self.root = root
        self.sessions = {}
        self.lock = threading.Lock()
        self.learner = Learner(root)
        self.experiment = Experiment(root)
        self.forest = ShadowForest(root)
        self.retention = Retention(self)
        self.dog_validation = DogValidation(root)
        self.ai_management = AIManagement()

    def _collect(self, view="screened", unified_snapshot=None):
        now = time.time()
        errors = []
        cfg = config(self.root)
        gap = cfg['gap']
        review_map = reviews(self.root)
        paths = {p.name: p for p in self.root.iterdir() if p.is_dir() and SESSION.fullmatch(p.name)} if self.root.is_dir() else {}
        for k in list(self.sessions):
            if k not in paths:
                del self.sessions[k]
        for k, p in paths.items():
            s = self.sessions.setdefault(k, Session(p))
            try:
                s.refresh()
            except OSError as e:
                errors.append(k + ': ' + str(e))

        hits = []
        episodes = []
        clips = []
        recent = []
        current = None
        total = 0
        for s in self.sessions.values():
            c, active = s.clips()
            for clip in c:
                r=review_map.get((clip['session'],clip['name']),{})
                clip['review']=r.get('status','unreviewed'); clip['reviewed_at']=r.get('utc')
            excluded=[]; verified=[]
            for clip in c:
                a,b=ts(clip['start']),ts(clip['end'])
                if a is None or b is None or b<=a: continue
                if clip['kind']=='calibration' or clip['review'] in ('false_positive','test'): excluded.append((a,b))
                elif clip['review']=='confirmed': verified.append((a,b))
            windows=s.raw_windows if view=='raw' and (s.p/'raw-candidates.csv').is_file() else s.hit_windows
            if view!='raw':
                import bisect
                ex=merge(excluded); ve=merge(verified)
                ex_end=[y for x,y in ex]; ve_start=[x for x,y in ve]
                def keep(a,b):
                    i=bisect.bisect_right(ex_end,a+.002)
                    if i<len(ex) and overlap_len(a,b,*ex[i])>.002: return False
                    if view!='confirmed': return True
                    j=bisect.bisect_right(ve_start,a+.002)-1
                    return j>=0 and b<=ve[j][1]+.002
                windows=[(a,b) for a,b in windows if keep(a,b)]
            hs = merge(windows)
            hits.extend(hs)
            boundaries = [ts(e.get('utc')) for e in s.events if e.get('event') in ('calibration_start', 'calibration_end')]
            if view!="raw": boundaries.extend(t for ab in excluded for t in ab)
            if view=="confirmed": boundaries.extend(t for ab in verified for t in ab)
            boundaries = sorted(t for t in boundaries if t is not None)
            eps = []
            group = []
            j = 0
            for a, b in hs:
                while j < len(boundaries) and boundaries[j] <= a:
                    eps.extend(merge(group, gap))
                    group = []
                    j += 1
                group.append((a, b))
            eps.extend(merge(group, gap))
            episodes.extend((a, b, s.p.name) for a, b in eps)
            clips.extend(c)
            total += s.count
            for e in s.events:
                if e.get('event') in ('session_start', 'session_stop', 'monitoring_interrupted', 'hash_error', 'pre_roll_short', 'settings_changed', 'adaptive_changed', 'microphone_level', 'extended_capture', 'adaptive_model_invalid', 'calibration_start', 'calibration_end', 'heartbeat'):
                    recent.append(dict(e, session=s.p.name))
            start = next((e for e in reversed(s.events) if e.get('event') == 'session_start'), None)
            if start and (current is None or (ts(start.get('utc')) or 0) > current[0]):
                current = (ts(start.get('utc')) or 0, s, start, active, eps)

        h = merge(hits)
        meta={'scope':'raw','message':'Raw Apple diagnostic view — not combined evidence','complete':False}
        if view!='raw':
            h,episodes,meta=unified_for_dashboard(self.root,clips,gap,view,unified_snapshot)
            if meta['severity']=='error': errors.append(meta['message'])
        ep = merge([(a, b) for a, b, _ in episodes])
        local_now = dt.datetime.now().astimezone()
        midnight = day_start(local_now.date())
        last24 = now - 86400
        last60 = now - 3600
        status = 'No sessions'
        latest = None
        active = []
        device = '—'
        last_age = None
        current_ep = 0
        session_id = None
        if current:
            _, s, start, active, eps = current
            session_id = s.p.name
            latest = s.latest
            stopped = next((e for e in reversed(s.events) if e.get('event') in ('session_stop', 'monitoring_interrupted')), None)
            last_age = max(0, now - (ts(latest['end']) or now)) if latest else None
            device = start.get('detail', '').split(';')[0].replace('device=', '', 1)
            if stopped:
                status = 'Interrupted' if stopped['event'] == 'monitoring_interrupted' else 'Stopped'
            elif latest and last_age <= 15:
                status = 'Monitoring (calibration)' if latest.get('calibration') else 'Monitoring (recent data)'
            elif not latest and now - current[0] <= 20:
                status = 'Starting'
            else:
                status = 'Stale / no recent data'
            if status.startswith('Monitoring') and eps and now - eps[-1][1] <= gap and not latest.get('calibration', False):
                current_ep = eps[-1][1] - eps[-1][0]

        for c in clips:
            r = review_map.get((c['session'], c['name']), {})
            c['review'] = r.get('status', 'unreviewed')
            c['reviewed_at'] = r.get('utc')
        confirmed = sum(c['review'] == 'confirmed' and c['kind'] == 'candidate' for c in clips)
        rejected = sum(c['review'] == 'false_positive' and c['kind'] == 'candidate' for c in clips)
        clips.sort(key=lambda x: x['start'] or x['end'] or '', reverse=True)
        recent.sort(key=lambda x: x.get('utc', ''), reverse=True)

        hourly = []
        end = now
        for i in range(24, 0, -1):
            a = end - i * 3600
            b = min(now, a + 3600)
            hourly.append({'label': iso(a), 'bark': duration(h, a, b), 'episode': duration(ep, a, b)})

        daily = []
        for i in range(13, -1, -1):
            day = local_now.date() - dt.timedelta(days=i)
            a = day_start(day)
            b = min(now, day_start(next_day(day)))
            daily.append({'label': day.isoformat(), 'bark': duration(h, a, b), 'episode': duration(ep, a, b)})

        candidates = [{'start': iso(a), 'end': iso(b), 'seconds': b - a, 'session': sid} for a, b, sid in episodes if b - a >= 1800 and b >= last24]
        candidates.sort(key=lambda x: x['start'], reverse=True)
        last24eps = [(max(a, last24), min(b, now)) for a, b, _ in episodes if b > last24 and a < now]
        last60eps = [(max(a, last60), min(b, now)) for a, b, _ in episodes if b > last60 and a < now]

        return {
            'now': now,
            'episode_analysis':meta,
            'now_iso': iso(now),
            'errors': errors,
            'config': cfg,
            'gap': gap,
            'hits': h,
            'episodes': episodes,
            'ep_merged': ep,
            'clips': clips,
            'recent': recent,
            'status': status,
            'latest': latest,
            'last_age': last_age,
            'active': active,
            'device': device,
            'session': session_id,
            'current_episode': current_ep,
            'today_bark': duration(h, midnight, now),
            'today_episode': duration(ep, midnight, now),
            'bark24': duration(h, last24, now),
            'episode24': duration(ep, last24, now),
            'bark60': duration(h, last60, now),
            'episode60': duration(ep, last60, now),
            'episodes60': len(last60eps),
            'longest24': max((b - a for a, b in last24eps), default=0),
            'today_count': sum(1 for a, b, _ in episodes if b > midnight and a < now),
            'candidates': candidates[:100],
            'hourly': hourly,
            'daily': daily,
            'clip_count': len(clips),
            'events': recent[:50],
            'sessions': len(self.sessions),
            'windows': total,
            'confirmed_count': confirmed,
            'rejected_count': rejected,
            'version': latest.get('recorderVersion','0.2') if latest and 'updated' in latest else '0.1',
            'positive_count': total,
            'local_date': local_now.date().isoformat(),
            'local_year': local_now.year,
            'local_month': local_now.month,
            'local_day': local_now.day,
            'local_week': local_now.isocalendar().week,
            'iso_year': local_now.isocalendar().year,
            'years': sorted({local_now.year,local_now.isocalendar().year} | {local_dt(t).year for s in self.sessions.values() for t in ([s.first] if s.first is not None else [])} | {local_dt(t).year for c in clips for t in [ts(c['start'])] if t is not None}),
        }

    def snapshot(self):
        with self.lock:
            unified_snapshot=read_unified_snapshot()
            d = self._collect(unified_snapshot=unified_snapshot)
            raw = self._collect("raw")
            verified = self._collect("confirmed",unified_snapshot)
            learning_daily=[{'label':x['label'],'episode':sum(s.adaptive_days.get(x['label'],[0,0,0])[0] for s in self.sessions.values()),'bark':sum(s.adaptive_days.get(x['label'],[0,0,0])[1] for s in self.sessions.values()),'decisions':sum(s.adaptive_days.get(x['label'],[0,0,0])[2] for s in self.sessions.values()),'raw':sum(s.raw_days.get(x['label'],0) for s in self.sessions.values())} for x in d['daily']]
            adaptive_health=[{'session':sid,'present':s.adaptive_present,'header':s.adaptive_header,'recovered_header':s.adaptive_tail.recovered_header,'raw_recovered_header':s.raw.recovered_header,'invalid':s.adaptive_invalid+s.adaptive_tail.bad_rows,'error':s.adaptive_error,'rows':sum(v[2] for v in s.adaptive_days.values()),'raw':sum(s.raw_days.values()),'bytes':s.adaptive_tail.offset} for sid,s in self.sessions.items()]
            pins=protected(self.root); purged=purged_ids(self.root)
            for c in d['clips']:
                key=c['session']+'/'+c['name']; c['protected']=key in pins; c['purged']=key in purged and not c['available']
        return {
            'episode_analysis':d['episode_analysis'], 'confirmed_analysis':verified['episode_analysis'], 'now': d['now_iso'], 'status': d['status'], 'session': d['session'], 'device': d['device'], 'latest': d['latest'],
            'last_age': d['last_age'], 'active': d['active'], 'current_episode': d['current_episode'], 'today_bark': d['today_bark'],
            'today_episode': d['today_episode'], 'bark24': d['bark24'], 'episode24': d['episode24'], 'bark60': d['bark60'],
            'episode60': d['episode60'], 'episodes60': d['episodes60'], 'longest24': d['longest24'], 'today_count': d['today_count'],
            'candidates': d['candidates'], 'hourly': d['hourly'], 'daily': [dict(x,confirmed=verified['daily'][i]['bark']) for i,x in enumerate(d['daily'])], 'clips': d['clips'][:200], 'clip_count': d['clip_count'],
            'events': d['events'], 'sessions': d['sessions'], 'windows': d['windows'], 'errors': d['errors'], 'gap': d['gap'],
            'config': d['config'], 'confirmed_count': d['confirmed_count'], 'rejected_count': d['rejected_count'], 'version': d['version'],
            'positive_count': d['positive_count'], 'local_year': d['local_year'], 'local_month': d['local_month'], 'local_day': d['local_day'],
            'local_week': d['local_week'], 'iso_year':d['iso_year'], 'years':d['years'], 'learning': self.learner.state(), 'learning_daily':learning_daily,'adaptive_health':adaptive_health,'experiment':self.experiment.state(),'forest':self.forest.state(), 'timeline': {'start':iso(d['now']-86400),'end':d['now_iso'],'episodes':[[max(a,d['now']-86400),min(b,d['now'])] for a,b in d['ep_merged'] if b>d['now']-86400 and a<d['now']], 'hits':[[max(a,d['now']-86400),min(b,d['now'])] for a,b in d['hits'] if b>d['now']-86400 and a<d['now']], 'clips':[{'time':t,'review':c['review']} for c in d['clips'] if c['kind']=='candidate' for t in [ts(c['start']) or ts(c['end'])] if t is not None and d['now']-86400<=t<=d['now']]}, 'timezone':local_zone(), 'raw24':raw['bark24'], 'verified24':verified['bark24'], 'rawEpisode24':raw['episode24'], 'verifiedEpisode24':verified['episode24']
        }

    def stats(self, period, value, year=None, month=None, view="screened"):
        if view not in ("raw","screened","confirmed"): raise ValueError("Invalid statistics view")
        with self.lock: d = self._collect(view)
        hits = d['hits']
        episodes = d['episodes']
        ep_merged = d['ep_merged']
        clips = d['clips']
        now_local = dt.datetime.now().astimezone()
        year = int(year or now_local.year)
        if not 1970<=year<=2100: raise ValueError("Invalid year")

        if period == 'day':
            month = int(month or now_local.month)
            if not 1<=month<=12: raise ValueError("Invalid month")
            _, max_day = calendar.monthrange(year, month)
            value = max(1, min(max_day, int(value)))
            start_date = dt.date(year, month, value)
            end_date = start_date + dt.timedelta(days=1)
            label = start_date.strftime('%b %d, %Y')
            chart = []
            for a in range(int(day_start(start_date)),int(day_start(end_date)),3600):
                b = min(a + 3600,day_start(end_date))
                chart.append({'label': local_dt(a).strftime("%H:%M %Z"), 'bark': duration(hits, a, b), 'episode': duration(ep_merged, a, b)})
            chart_mode = 'day-hour'
        elif period == 'week':
            max_week = dt.date(year, 12, 28).isocalendar().week
            value = max(1, min(max_week, int(value)))
            start_date, end_date = iso_week_range(year, value)
            label = f'Week {value}, {year}'
            chart = []
            for i in range(7):
                day = start_date + dt.timedelta(days=i)
                a = day_start(day)
                b = day_start(day + dt.timedelta(days=1))
                chart.append({'label': day.strftime('%a %d'), 'bark': duration(hits, a, b), 'episode': duration(ep_merged, a, b)})
            chart_mode = 'day'
        elif period == 'month':
            value = max(1, min(12, int(value)))
            start_date, end_date, days = month_range(year, value)
            label = start_date.strftime('%B %Y')
            chart = []
            for day_num in range(1, days + 1):
                day = dt.date(year, value, day_num)
                a = day_start(day)
                b = day_start(day + dt.timedelta(days=1))
                chart.append({'label': str(day_num), 'bark': duration(hits, a, b), 'episode': duration(ep_merged, a, b)})
            chart_mode = 'day'
        else:
            raise ValueError('Invalid period')

        start_ts = day_start(start_date)
        end_ts = day_start(end_date)
        bark_seconds = duration(hits, start_ts, end_ts)
        episode_seconds = duration(ep_merged, start_ts, end_ts)
        longest = max((overlap_len(a, b, start_ts, end_ts) for a, b, _ in episodes), default=0)
        episode_count = sum(1 for a, b, _ in episodes if b > start_ts and a < end_ts)
        candidate_count = sum(1 for a, b, _ in episodes if overlap_len(a, b, start_ts, end_ts) >= 1800)
        positive_windows = sum(1 for a, b in hits if b > start_ts and a < end_ts)
        period_clips = [c for c in clips if c['kind'] == 'candidate' and ((ts(c['start']) or ts(c['end']) or -1) >= start_ts) and ((ts(c['start']) or ts(c['end']) or -1) < end_ts)]
        if view=="screened": period_clips=[c for c in period_clips if c["review"] not in ("test","false_positive")]
        if view=="confirmed": period_clips=[c for c in period_clips if c["review"]=="confirmed"]
        period_clip_count=len(period_clips)
        period_clips = period_clips[:50]
        incidents = []
        for a, b, sid in episodes:
            ov = overlap_len(a, b, start_ts, end_ts)
            if ov > 0:
                incidents.append({'start': iso(max(a, start_ts)), 'end': iso(min(b, end_ts)), 'seconds': ov, 'session': sid})
        incidents.sort(key=lambda x: x['start'], reverse=True)

        # Status against ordinance-style thresholds. These are software summaries, not legal conclusions.
        flags = {
            'thirty_min_episode': longest >= 1800,
            'sixty_min_episode_sum': rolling_peak(ep_merged,start_ts,end_ts) >= 3600,
            'sixty_min_positive_windows': rolling_peak(hits,start_ts,end_ts) >= 3600,
        }
        return {
            'episode_analysis':d['episode_analysis'],
            'period': period,
            'value': value,
            'label': label,
            'year': year,
            'bark_seconds': bark_seconds,
            'episode_seconds': episode_seconds,
            'episode_count': episode_count,
            'candidate_count': candidate_count,
            'positive_windows': positive_windows,
            'longest_episode': longest,
            'clip_count': period_clip_count,
            'flags': flags,
            'chart': chart,
            'chart_mode': chart_mode,
            'clips': period_clips,
            'incidents': incidents[:50],
            'range_start': iso(start_ts),
            'range_end': iso(end_ts),
            'current_month': now_local.month,
            'current_day': now_local.day,
            'current_week': now_local.isocalendar().week,
        }


# Evidence reports are read-only snapshots. Original audio is never edited.
import html, zipfile
EVIDENCE_NOTES = 'disturbance-v08.jsonl'
EXPORT_LOCK = threading.BoundedSemaphore(1)
REPORT_LIMITATIONS = [
    'Software screening only; not a finding of a legal violation or proof of the sound source.',
    'Combined Apple + YAMNet episodes include pauses up to the current shared gap only within closed recorded coverage. Screened scope includes unreviewed clips; raw view is diagnostic. Snapshot can be incomplete or stale.',
    'Positive-window time is the union of AI-positive time windows, not measured continuous barking. A confirmed clip does not verify every window.',
    'Audio is event-triggered. Silence between separate recordings is not preserved. Missing recordings, tests, monitoring gaps and missed detections can affect results.',
    'The 30-minute episode and 60-minute rolling 24-hour sums are screening thresholds only. The rolling sums are clipped to the selected dates; activity outside the range is not counted.',
    'Zero detected activity does not establish silence or continuous monitoring. Review the heartbeat and interruption logs.',
    'SHA-256 checks verify file consistency, not authenticity, attribution or legal admissibility.'
]

def evidence_range(start,end):
    a,b=dt.date.fromisoformat(start),dt.date.fromisoformat(end)
    if a>b or (b-a).days>365 or a.year<1970 or b.year>2100:
        raise ValueError('Select a valid date range of up to 366 days')
    return a,b,day_start(a),day_start(next_day(b))

def evidence_notes(root):
    p=root/EVIDENCE_NOTES
    if not p.exists(): return []
    with p.open(encoding='utf-8') as f:
        return [json.loads(line) for line in f if line.strip()]

def add_evidence_note(root,data):
    day=dt.date.fromisoformat(data['date']); clock=data.get('time','')
    if not 1970<=day.year<=2100 or not isinstance(clock,str) or (clock and not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',clock)): raise ValueError('Invalid observation date/time')
    note=data['note']; mins=data.get('minutes')
    if not isinstance(note,str) or not note.strip() or len(note)>2000: raise ValueError('Enter an observation of 1–2000 characters')
    if mins is not None and (type(mins) is not int or not 0<=mins<=1440): raise ValueError('Duration must be 0–1440 minutes or left blank')
    r={'id':secrets.token_hex(8),'date':day.isoformat(),'time':clock,'minutes':mins,'note':note.strip(),'entered_utc':iso(time.time()),'timezone':local_zone() or 'Recorder local time'}
    with (root/EVIDENCE_NOTES).open('a',encoding='utf-8') as f:
        f.write(json.dumps(r,ensure_ascii=False)+'\n');f.flush();os.fsync(f.fileno())
    return r

def evidence_snapshot(store,start,end):
    a,b,lo,hi=evidence_range(start,end)
    with store.lock:
        unified_snapshot=read_unified_snapshot()
        screened=store._collect('screened',unified_snapshot); confirmed=store._collect('confirmed',unified_snapshot); raw=store._collect('raw')
        pins=protected(store.root); purged=purged_ids(store.root)
        clips=[];unknown=0
        for c in screened['clips']:
            x,y=ts(c['start']),ts(c['end'])
            if x is None and y is None: unknown+=1;continue
            if not ((x is not None and lo<=x<hi) or (y is not None and lo<y<=hi) or (x is not None and y is not None and x<hi and y>lo)):continue
            c=dict(c);key=c['session']+'/'+c['name'];c['protected']=key in pins;c['purged']=key in purged and not c['available'];c['integrity']='not checked' if c['available'] else ('removed by retention' if c['purged'] else 'missing');clips.append(c)
        relevant=set(c['session'] for c in clips)
        eps=[]
        for x,y,sid in screened['episodes']:
            if x<hi and y>lo:
                relevant.add(sid);secs=overlap_len(x,y,lo,hi);eps.append({'session':sid,'start_utc':iso(max(x,lo)),'end_utc':iso(min(y,hi)),'seconds':round(secs,3),'candidate_30min':secs>=1800,'actual_start_utc':iso(x),'actual_end_utc':iso(y)})
        events=[]; sessions=[]
        for sid,s in store.sessions.items():
            rows=[dict(e,session=sid) for e in s.events if (t:=ts(e.get('utc'))) is not None and lo<=t<hi]
            if rows or sid in relevant:
                relevant.add(sid); events.extend(rows)
                starts=[dict(e,session=sid) for e in s.events if e.get('event')=='session_start']
                sessions.extend(starts)
        notes=[r for r in evidence_notes(store.root) if start<=r['date']<=end]
        daily=[]
        for i in range((b-a).days+1):
            day=a+dt.timedelta(days=i);x,y=day_start(day),day_start(next_day(day));daily.append({'date':day.isoformat(),'grouped_seconds':round(duration(screened['ep_merged'],x,y),3),'positive_seconds':round(duration(screened['hits'],x,y),3),'confirmed_seconds':round(duration(confirmed['hits'],x,y),3)})
        flags={'longest_episode_seconds':max((e['seconds'] for e in eps),default=0),'episode_30min_count':sum(e['candidate_30min'] for e in eps),'rolling_grouped_peak_seconds':round(rolling_peak(screened['ep_merged'],lo,hi),3),'rolling_positive_peak_seconds':round(rolling_peak(screened['hits'],lo,hi),3)}
        summary={'grouped_seconds':round(duration(screened['ep_merged'],lo,hi),3),'positive_seconds':round(duration(screened['hits'],lo,hi),3),'confirmed_seconds':round(duration(confirmed['hits'],lo,hi),3),'raw_positive_seconds':round(duration(raw['hits'],lo,hi),3),'episodes':len(eps),'clips':len(clips),'available':sum(c['available'] for c in clips),'missing':sum(not c['available'] for c in clips),'confirmed_clips':sum(c['kind']=='candidate' and c['review']=='confirmed' for c in clips),'unreviewed_clips':sum(c['kind']=='candidate' and c['review']=='unreviewed' for c in clips),'test_or_rejected_clips':sum(c['kind']=='calibration' or c['review'] in ('false_positive','test') for c in clips),'notes':len(notes),'heartbeat_count':sum(e['event']=='heartbeat' for e in events),'undated_clips_all_history':unknown}
        return {'schema':1,'version':'2.2.0-rc27','episode_analysis':screened['episode_analysis'],'generated_utc':iso(time.time()),'start':start,'end':end,'timezone':local_zone() or 'Recorder local time (zone ID unavailable)','range_start_utc':iso(lo),'range_end_exclusive_utc':iso(hi),'summary':summary,'screening':flags,'confirmed_screening':{'rolling_grouped_peak_seconds':round(rolling_peak(confirmed['ep_merged'],lo,hi),3),'longest_episode_seconds':max((overlap_len(x,y,lo,hi) for x,y,_ in confirmed['episodes']),default=0)},'daily':daily,'episodes':sorted(eps,key=lambda e:e['start_utc']),'clips':clips,'notes':notes,'events':events,'session_starts':sessions,'session_ids':sorted(relevant),'settings_at_export':screened['config'],'evidence_hold':retention_config(store.root)['hold'],'collection_errors':screened['errors']+[screened['episode_analysis']['message']],'limitations':REPORT_LIMITATIONS}

def csv_bytes(rows,columns):
    out=io.StringIO(newline=''); w=csv.DictWriter(out,fieldnames=columns,extrasaction='ignore');w.writeheader()
    # Prevent spreadsheet formulas in untrusted text fields. JSON keeps exact values.
    for r in rows:
        w.writerow({k: "'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v for k,v in r.items()})
    return out.getvalue().encode('utf-8')

def report_html(d):
    esc=lambda v:html.escape(str(v if v is not None else ''),quote=True)
    fmt=lambda v: str(dt.timedelta(seconds=round(v)))
    s=d['summary'];f=d['screening']
    def table(headers,rows):
        return '<table><thead><tr>'+''.join('<th>'+esc(x)+'</th>' for x in headers)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+esc(v)+'</td>' for v in row)+'</tr>' for row in rows)+'</tbody></table>'
    def local(v):
        t=ts(v);return local_dt(t).strftime('%Y-%m-%d %H:%M:%S %Z') if t is not None else 'Unknown'
    daily=d['daily'];mx=max([1]+[r['grouped_seconds'] for r in daily]+[r['positive_seconds'] for r in daily]);
    bars=''.join('<tr><td>'+esc(r['date'])+'</td><td><div class="bar blue" style="width:'+str(round(100*r['grouped_seconds']/mx,2))+'%"></div>'+fmt(r['grouped_seconds'])+'</td><td><div class="bar teal" style="width:'+str(round(100*r['positive_seconds']/mx,2))+'%"></div>'+fmt(r['positive_seconds'])+'</td><td><div class="bar gold" style="width:'+str(round(100*r['confirmed_seconds']/mx,2))+'%"></div>'+fmt(r['confirmed_seconds'])+'</td></tr>' for r in daily)
    return '''<!doctype html><html lang="en"><meta charset="utf-8"><title>BarkMonitor evidence report</title><style>body{font:14px/1.5 -apple-system,BlinkMacSystemFont,Arial,sans-serif;color:#172c3b;max-width:1000px;margin:36px auto;padding:0 20px}h1{font-size:30px;margin-bottom:4px}h2{font-size:18px;border-bottom:1px solid #ccd7df;padding-bottom:6px;margin-top:28px}table{width:100%;border-collapse:collapse;font-size:12px;table-layout:fixed}th,td{padding:7px;border-bottom:1px solid #dce4eb;text-align:left;vertical-align:top;overflow-wrap:anywhere}th{background:#eef3f7}tr{break-inside:avoid}thead{display:table-header-group}.bar{height:5px;min-height:5px;margin:2px 0}.blue{background:#2864b4}.teal{background:#07877f}.gold{background:#b77917}.warn{border-left:4px solid #b77917;padding:10px;background:#fff8e8}small{color:#506477}button{padding:10px;cursor:pointer}@media print{button{display:none}body{margin:0;padding:0}*{print-color-adjust:exact;-webkit-print-color-adjust:exact}h2{break-after:avoid}}</style><body><button onclick="window.print()">Print / Save as PDF</button><h1>BarkMonitor evidence report</h1><p>Selected local dates: '''+esc(d['start'])+' to '+esc(d['end'])+' (inclusive) · '+esc(d['timezone'])+'<br>Generated: '+esc(d['generated_utc'])+' · Dashboard v2.1.0</p><p class="warn">AI screening and human observations; not a legal finding. Audio integrity is '+esc(d.get('export_integrity','not yet verified — verification occurs during ZIP export'))+'.</p><h2>Summary</h2>'+table(['Measure','Result'],[['Grouped episode time',fmt(s['grouped_seconds'])],['AI-positive window time',fmt(s['positive_seconds'])],['Positive windows in confirmed clips',fmt(s['confirmed_seconds'])],['Episodes',s['episodes']],['Recording records / available at snapshot / missing',f"{s['clips']} / {s['available']} / {s['missing']}"],['Confirmed / unreviewed / test or rejected clips',f"{s['confirmed_clips']} / {s['unreviewed_clips']} / {s['test_or_rejected_clips']}"],['Logged heartbeats',s['heartbeat_count']],['Undated clips in all history',s['undated_clips_all_history']],['Evidence hold at snapshot',d['evidence_hold']]])+'<h2>Screening thresholds</h2>'+table(['Measure','Result'],[['Longest grouped episode (30 min screen)',fmt(f['longest_episode_seconds'])],['Grouped episodes at least 30 min',f['episode_30min_count']],['Peak rolling 24h grouped sum (60 min screen)',fmt(f['rolling_grouped_peak_seconds'])],['Confirmed-only rolling grouped peak',fmt(d['confirmed_screening']['rolling_grouped_peak_seconds'])],['Peak rolling 24h positive-window sum (60 min screen)',fmt(f['rolling_positive_peak_seconds'])]])+'<h2>Daily activity</h2><table><thead><tr><th>Date</th><th>Blue · grouped</th><th>Teal · AI-positive</th><th>Gold · confirmed clips</th></tr></thead><tbody>'+bars+'</tbody></table><h2>Grouped episodes meeting 30-minute screen</h2>'+table(['Start (local)','End (local)','Grouped span'],[[local(e['start_utc']),local(e['end_utc']),fmt(e['seconds'])] for e in d['episodes'] if e['candidate_30min']] or [['None logged','','']])+'<h2>Personal disturbance observations (self-reported)</h2>'+table(['Date / local time','Estimated minutes','Observation'],[[r['date']+' '+r['time'],r['minutes'],r['note']] for r in d['notes']] or [['None entered','','']])+'<h2>Recording inventory</h2>'+table(['Start (local)','Recording','Review / protection','Integrity'],[[local(c['start']),c['name'],c['review']+(' / protected' if c['protected'] else ''),c['integrity']] for c in d['clips']] or [['No records','','','']])+'<h2>Method and limitations</h2><p>Current episode gap: '+esc(d['settings_at_export']['gap'])+' seconds; sensitivity: '+esc(round(d['settings_at_export']['threshold']*100))+'%. Historical settings changes are recorded in monitoring logs.</p><ul>'+''.join('<li>'+esc(x)+'</li>' for x in d['limitations'])+'</ul><p>Collection errors: '+esc('; '.join(d['collection_errors']) or 'None reported at snapshot')+'</p><p>See JSON, CSV, monitoring logs and original WAV files in the evidence ZIP for detailed data.</p></body></html>'

def evidence_zip(store,d,out):
    manifest=[]
    with zipfile.ZipFile(out,'w',compression=zipfile.ZIP_DEFLATED,allowZip64=True) as z:
        def put(name,data):
            z.writestr(name,data);manifest.append((hashlib.sha256(data).hexdigest(),name))
        for c in d['clips']:
            p=store.root/c['session']/c['name'];name='original-audio/'+c['session']+'/'+c['name']
            if p.is_symlink() or p.parent.is_symlink():c['integrity']='unsafe path — not included';continue
            try:f=p.open('rb')
            except FileNotFoundError:c['integrity']='removed by retention' if c['purged'] else 'missing at export';continue
            with f:
                h=hashlib.sha256();info=zipfile.ZipInfo(name);info.compress_type=zipfile.ZIP_STORED
                with z.open(info,'w',force_zip64=True) as dest:
                    for block in iter(lambda:f.read(1024*1024),b''):h.update(block);dest.write(block)
                digest=h.hexdigest();manifest.append((digest,name));c['exported_sha256']=digest;c['archive_path']=name
                c['integrity']='matches recorder SHA-256' if digest==c['sha256'].lower() else ('MISMATCH — investigate' if c['sha256'] else 'no recorder checksum — unverified')
        d['export_integrity']='; '.join(f'{n} {label}' for label,n in sorted(__import__('collections').Counter(c['integrity'] for c in d['clips']).items())) or 'no audio records'
        put('report.html',report_html(d).encode('utf-8'))
        put('data/report.json',json.dumps(d,ensure_ascii=False,allow_nan=False,indent=2).encode('utf-8'))
        for name,rows,columns in [('daily',d['daily'],['date','grouped_seconds','positive_seconds','confirmed_seconds']),('episodes',d['episodes'],['session','start_utc','end_utc','seconds','candidate_30min','actual_start_utc','actual_end_utc']),('recordings',d['clips'],['session','name','kind','start','end','seconds','review','reviewed_at','protected','available','purged','sha256','exported_sha256','integrity','archive_path','reason']),('disturbance',d['notes'],['id','date','time','minutes','note','entered_utc','timezone']),('monitoring-events',d['events'],['session','utc','event','detail']),('session-start-context',d['session_starts'],['session','utc','event','detail'])]:
            put('data/'+name+'.csv',csv_bytes(rows,columns))
        # Include date-filtered raw log rows; read only complete CSV records as captured from disk.
        lo,hi=ts(d['range_start_utc']),min(ts(d['range_end_exclusive_utc']),ts(d['generated_utc']))
        log_status=[]
        for sid in d['session_ids']:
            for filename in ('detections.csv','raw-candidates.csv','adaptive.csv'):
                p=store.root/sid/filename
                if not p.is_file() or p.is_symlink() or p.parent.is_symlink():continue
                tail=Tail(); _,all_rows=tail.read(p); columns=tail.header or []; rows=[]
                for row in all_rows:
                    t=ts(row.get('window_start_utc_estimate'))
                    if t is not None and lo<=t<hi: rows.append(row)
                put('logs/'+sid+'/'+filename,csv_bytes(rows,columns));log_status.append({'session':sid,'file':filename,'rows':len(rows),'header_reconstructed':tail.recovered_header,'unparsed_rows':tail.bad_rows,'columns':columns,'recognized_timestamp_column':'window_start_utc_estimate' in columns})
        put('data/log-inventory.json',json.dumps(log_status,indent=2).encode())
        # Full history of review decisions for selected clips, not other personal data.
        selected={(c['session'],c['name']) for c in d['clips']};p=store.root/'reviews-v02.jsonl';review_rows=[]
        if p.is_file():
            with p.open(encoding='utf-8') as f:
                for line in f:
                    try:r=json.loads(line)
                    except ValueError:continue
                    if (r.get('session'),r.get('name')) in selected and (ts(r.get('utc')) or 0)<=ts(d['generated_utc']):review_rows.append(r)
        put('data/review-history.jsonl',''.join(json.dumps(r)+'\n' for r in review_rows).encode())
        put('README.txt',('BarkMonitor evidence export v2.2.0-rc27\nOpen report.html in a browser. Print / Save as PDF if needed.\nOriginal WAVs are unchanged; inspect data/recordings.csv for checksum mismatches or missing files.\nSHA256SUMS.txt covers each included file except itself; verify from extracted folder with shasum -a 256 -c SHA256SUMS.txt.\nCSV log fields that could be spreadsheet formulas are prefixed with an apostrophe; report.json retains exact snapshot values.\nSnapshot metadata and date-filtered log copies are not an atomic filesystem image. Some v0.4 logs lack column headers; when a valid first data row matches a known schema, the header is reconstructed in the exported copy only. See data/log-inventory.json. Preserve the original data folder separately.\n'+ '\n'.join(REPORT_LIMITATIONS)+'\n').encode())
        z.writestr('SHA256SUMS.txt',''.join(f'{h}  {n}\n' for h,n in manifest))


HTML = r'''<!DOCTYPE html>

<html lang="en"><head><meta charset="utf-8"/><meta content="width=device-width,initial-scale=1" name="viewport"/><title>BarkMonitor v2.2.0-rc27</title><style>
:root{color-scheme:light;--bg:#edf1f5;--panel:#fff;--ink:#162b3a;--muted:#506477;--line:#dce4eb;--blue:#2864b4;--teal:#07877f;--green:#16724d;--yellow:#a36a0a;--red:#b83b37;--shadow:0 2px 8px #132b4010}*{box-sizing:border-box}html{scroll-padding-top:18px}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}main{max-width:1500px;margin:auto;padding:24px clamp(14px,3vw,44px)}header{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:14px}h1{font-size:30px;letter-spacing:-1px;margin:0}h2{font-size:19px;margin:0 0 14px;letter-spacing:-.25px}h3{font-size:14px;margin:0 0 8px;font-weight:650;color:var(--muted);display:flex;align-items:center;justify-content:space-between;gap:6px}.sub,p{margin:5px 0 10px}.muted,.tiny,.mini,.sub{color:var(--muted)}.tiny,.mini{font-size:12px;line-height:1.45}.small{font-size:13px}.topline,.row,.controlRow{display:flex;align-items:center;gap:10px;flex-wrap:wrap}.spacer{flex:1}nav{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:16px}nav a{color:#29445c;background:#fff;border:1px solid var(--line);border-radius:7px;text-decoration:none;padding:8px 12px;font-size:13px;font-weight:650}nav a:hover{background:#e1edfc}.panel{border:1px solid var(--line);background:var(--panel);padding:16px;border-radius:12px;box-shadow:var(--shadow);min-width:0}.section{margin-top:12px}.cards,.cards3,.statsCards,.flagsGrid,.activityGrid,.grid2,.evidenceGrid{display:grid;gap:12px;align-items:stretch}.cards{grid-template-columns:repeat(4,minmax(0,1fr))}.cards3,.flagsGrid{grid-template-columns:repeat(3,minmax(0,1fr))}.statsCards{grid-template-columns:repeat(5,minmax(0,1fr))}.activityGrid,.grid2{grid-template-columns:repeat(2,minmax(0,1fr))}.evidenceGrid{grid-template-columns:1fr}.card{display:flex;flex-direction:column;border:1px solid var(--line);border-top:3px solid #acbecd;background:#f9fbfd;border-radius:9px;padding:12px;min-width:0}.card h3{min-height:23px}.card .value{font-size:clamp(22px,2.2vw,32px);font-weight:750;letter-spacing:-.8px;line-height:1.15;font-variant-numeric:tabular-nums;overflow-wrap:anywhere;margin:3px 0 7px}.card .barWrap{margin-top:auto}.card.blue{border-top-color:var(--blue)}.card.green{border-top-color:var(--teal)}.card.yellow,.card.red{border-top-color:#acbecd}.card[data-state=alert]{background:#fff4ee;border-top-color:var(--red)}.card[data-state=quiet]{background:#f2faf6;border-top-color:var(--green)}.barWrap{height:8px;border-radius:9px;background:#dfe7ef;overflow:hidden;margin:10px 0 5px}.bar{height:100%;width:0;background:var(--blue);border-radius:9px}.bar.green{background:var(--teal)}.bar.yellow{background:var(--blue)}.pill{display:inline-flex;font-size:12px;font-weight:700;padding:6px 10px;border-radius:6px;background:#e9eef3}.good{background:#eef7f2;color:#225f46}.warn{background:#fff6e2;color:#80580e}.bad{background:#fff0ed;color:#9e302a}.callout{border:1px solid var(--line);border-radius:9px;padding:13px;display:flex;flex-direction:column;gap:9px;justify-content:space-between;min-width:0}.callout strong{display:block;line-height:1.4}.callout .small{overflow-wrap:anywhere}.callout.good{border-left:4px solid #43886c}.callout.bad{border-left:4px solid #c4483c}.callout.warn{border-left:4px solid #c49337}.stack{display:flex;flex-direction:column;gap:12px}.controlRow{align-items:flex-end}.controlRow label{display:flex;flex-direction:column;gap:5px;font-size:13px;font-weight:650;color:var(--muted)}.fieldHelp{display:flex;align-items:flex-start;gap:5px;min-width:0}.fieldHelp>.help{margin-top:1px}button,input,select{font:inherit}button,a.btn{background:#fff;border:1px solid #c9d5e1;color:#233d55;border-radius:6px;padding:8px 11px;cursor:pointer;text-decoration:none;font-size:13px;font-weight:600}button:hover,a.btn:hover{background:#edf4fc}button:disabled{opacity:.5;cursor:not-allowed}.primary{background:#245b9b;color:#fff;border-color:#245b9b}.primary:hover{background:#194a86}.help{display:inline-flex;align-items:center;justify-content:center;width:20px;height:20px;min-width:20px;padding:0;border-radius:50%;border:1px solid #a9bdd0;color:#285c90;background:#f3f8ff;font-weight:750;font-size:12px;vertical-align:middle;margin-left:3px}.help:hover,.help:focus-visible{background:#dbeaff}button:focus-visible,a:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid var(--blue);outline-offset:2px}input:not([type=checkbox]),select{padding:8px;border:1px solid #cbd7e3;border-radius:6px;background:#fff;max-width:100%;color:var(--ink);min-width:95px}input[type=number]{width:112px}input[type=checkbox]{width:17px;height:17px;accent-color:var(--blue)}.settingExplain,.learningNext{padding:11px 14px;border-radius:8px;background:#edf5ff;color:#294d73;font-size:13px}.settingExplain span{display:block;margin-top:4px}.note{border-left:3px solid #9aaec1;padding:9px 12px;color:var(--muted);background:#f5f8fb;font-size:13px}.legend{display:flex;gap:16px;flex-wrap:wrap;font-size:12px;color:var(--muted);margin:10px 0}.sw{display:inline-block;width:11px;height:11px;border-radius:2px;margin-right:5px}.sw.g{background:var(--blue)}.sw.b{background:var(--teal)}.chartPanel{min-width:0;border:1px solid var(--line);border-radius:8px;padding:14px}.chartBox{width:100%;height:auto!important;min-height:160px;display:block;position:relative;overflow:visible}.chartBox svg,#timeline svg{display:block;width:100%;height:auto;overflow:visible}.axis{display:none}.chartBox svg text,#timeline svg text{font-family:inherit;font-size:11px;fill:var(--muted)}.timelineWrap{margin-bottom:14px;padding:12px;border:1px solid var(--line);border-radius:8px}#timeline{min-height:90px}#timeline svg{max-height:135px}.scroll{overflow:auto;max-height:480px}table{border-collapse:collapse;width:100%;text-align:left;font-size:13px}th,td{padding:10px;border-bottom:1px solid var(--line);vertical-align:middle}th{font-size:12px;color:var(--muted);background:#f5f8fb;position:sticky;top:0;z-index:1}td{overflow-wrap:anywhere}#recordings td:first-child{min-width:150px}#recordings td:nth-child(4){min-width:240px}#recordings td:nth-child(5){min-width:175px}#events td:last-child{max-width:650px}audio{width:100%;max-width:650px}details{margin-top:12px}summary{cursor:pointer;font-weight:650}#error{color:var(--red);white-space:pre-wrap}#helpDialog{border:1px solid var(--line);border-radius:12px;max-width:480px;width:calc(100% - 30px);padding:22px;color:var(--ink);box-shadow:0 10px 60px #10253d44}#helpDialog::backdrop{background:#10253d66}.helpHead{display:flex;justify-content:space-between;align-items:center;gap:12px}.helpHead h2{margin:0}#helpBody{margin-top:15px}#retClean{color:#a82e2a}#reviewMessage{color:#245b9b} @media(max-width:1050px){.statsCards{grid-template-columns:repeat(3,minmax(0,1fr))}.cards{grid-template-columns:repeat(2,minmax(0,1fr))}.activityGrid,.grid2{grid-template-columns:1fr}}@media(max-width:650px){main{padding:12px}.panel{padding:13px}.cards3,.flagsGrid,.statsCards{grid-template-columns:repeat(2,minmax(0,1fr))}.flagsGrid{grid-template-columns:1fr}.card{padding:10px}.card .value{font-size:23px}.card h3{font-size:12px}.topline{gap:6px}h1{font-size:25px}nav a{font-size:12px;padding:6px 8px}.controlRow{gap:8px}.chartPanel{padding:8px}}@media(max-width:370px){.cards,.cards3,.statsCards{grid-template-columns:1fr}}

#statsChart.day-hour-chart{overflow-x:auto}#statsChart.day-hour-chart svg{min-width:520px}
.obsLabel{display:flex;flex-direction:column;gap:6px;margin:14px 0;font-size:13px;font-weight:650}.obsLabel textarea{font:inherit;padding:10px;resize:vertical;border:1px solid var(--line);border-radius:6px;width:100%}#evDownloadForm[hidden],#evResults[hidden]{display:none!important}#evChart{overflow-x:auto}#evChart svg{min-width:420px}

[hidden]{display:none!important}.pageNav{position:relative;display:flex;align-items:center;justify-content:space-between;gap:12px;border-bottom:1px solid var(--line);padding:0 0 12px}.pageTitle{font-weight:700;font-size:17px}.pageMenu{position:absolute;right:0;top:42px;z-index:20;display:flex;flex-direction:column;min-width:230px;padding:6px;background:#fff;border:1px solid var(--line);border-radius:9px;box-shadow:0 6px 24px #132b4028}.pageMenu a{border:0}.pageMenu a[aria-current=page]{background:#e3eefb}.appPage>.panel:first-child{margin-top:0}.screenMetric .value{font-size:26px;font-weight:750;letter-spacing:-.6px;font-variant-numeric:tabular-nums}.screenMetric .barWrap{margin:8px 0}.screenMetric .tiny{font-size:12px}.evidenceSummary{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin-bottom:14px}.chartToolbar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:12px 0}.chartToolbar label{font-weight:650;font-size:13px}.calendarView{padding:10px 0}.calendarCharts{display:grid;grid-template-columns:minmax(0,1fr);gap:12px}.historyViews .chartPanel{max-width:100%}.historyViews .chartBox svg{max-height:350px}.calendarView .chartBox svg{max-height:360px}.calendarView .day-hour-chart svg{max-height:none}.legend{gap:10px 18px}.timelineWrap .legend{margin-bottom:0}.appPage .help{flex:none}.screenMetric .tiny:empty{display:none}.appPage h2 .help{margin-left:8px}.evidenceSummary #reviewCounts{font-size:18px;font-weight:650}.pageMenu a:focus-visible{outline-offset:-2px}@media(max-width:650px){.evidenceSummary{grid-template-columns:1fr}.screenMetric .value{font-size:23px}.chartToolbar select{max-width:100%}}
</style></head><body><main>
<header><div><div class="topline"><h1>BarkMonitor</h1><span class="pill" id="statusPill">Connecting…</span></div><p class="sub">BarkMonitor v2.2.0-rc27 · Local sound monitoring &amp; evidence review</p></div><div class="right"><div class="tiny" id="updated">Waiting for data</div><div class="tiny" id="deviceLine"></div></div></header><nav aria-label="Main menu" class="pageNav"><span class="pageTitle" id="pageTitle">Dashboard &amp; Graphs</span><button aria-controls="pageMenu" aria-expanded="false" id="menuToggle" type="button">☰ Menu</button><div class="pageMenu" hidden="" id="pageMenu"><a data-page="dashboard" href="#dashboard">Dashboard &amp; Graphs</a><a data-page="recordings-page" href="#recordings-page">Recordings</a><a data-page="settings-page" href="#settings-page">Settings</a><a data-page="management-page" href="#management-page">Management<span id="mgMenuCount"></span></a></div></nav>
<div id="error"></div><details id="analysisNotice" class="panel" hidden><summary id="analysisNoticeText">Analysis status</summary><p class="tiny">Automatic analysis queue, not manual listening tasks. Listed clips may still be awaiting matching metadata. No recording is removed.</p><div id="analysisPending"></div></details><div class="appPage" id="dashboard"><section class="panel" id="overview"><p class="note">Legacy detector activity is a screening signal, not confirmed target-dog activity.</p><p id="rcDashboardStorage" class="small">Checking storage and evidence protection…</p><p id="rcDashboardHealth" class="small">Checking BarkPrint…</p>
<h2>Live overview</h2><p id="unifiedStatus" class="muted">Waiting for combined episode analysis</p><p class="tiny">Historical statistics use closed recordings from the 30-minute analysis cycle. Current episode is provisional Apple live detection, not verified evidence.</p><p><a href="/production">Production readiness &amp; microphone history</a> · <a href="/ai-review">AI recording review &amp; prioritization</a> · Ensemble 1.3 shadow-only · Recorder version shown in live status</p><div class="card"><h3>Microphone signal quality</h3><div id="bmMicQuality">Waiting for live signal</div><small>Peak at full scale is a clipping warning, not proof of persistent clipping. Readings are current snapshots, not a continuous SNR measurement.</small></div>
<div class="cards">
<div class="card green"><h3>Latest sound check<button aria-label="Explain Latest sound check" class="help" data-help="The latest Apple sound-analysis window. No candidate means its score did not trigger recording; it does not prove silence." type="button">?</button></h3><div class="value" id="liveStatus">—</div><div class="tiny" id="liveTop">Waiting for classifier</div><div class="barWrap"><div class="bar green" id="confidenceBar"></div></div><div class="tiny"><span id="scoreText">—</span> latest AI score</div></div>
<div class="card blue"><h3>Current episode (live Apple)<button aria-label="Explain Current episode" class="help" data-help="Time between the first and last positive windows of the ongoing screened episode. Brief pauses are included. The bar compares this with 30 minutes." type="button">?</button></h3><div class="value" id="currentEpisode">00:00:00</div><div class="barWrap"><div class="bar blue" id="bar30"></div></div><div class="tiny" id="thirtyLabel">0% of threshold</div></div>


<div class="card"><h3>Detected sound today<button aria-label="Explain Detected sound today" class="help" data-help="Total non-overlapping AI-positive time windows since local midnight, excluding rejected and test clips. Not exact barking duration." type="button">?</button></h3><div class="value" id="todayDetected">—</div></div><div class="card"><h3>Episodes today<button aria-label="Explain Episodes today" class="help" data-help="Number of screened grouped episodes intersecting today, using the recorder calendar." type="button">?</button></h3><div class="value" id="episodesToday">0</div><div class="tiny" id="todayEpisodeDetail">—</div></div></div>

</section><section class="panel section" id="thresholds">
<h2>Incident screening · last 24 hours<button aria-label="Explain this section" class="help" data-help="These indicators evaluate the current rolling 24-hour window, not every historical rolling window. Review original audio and personal observations before claiming a violation." type="button">?</button></h2><p class="muted">Review candidates, not legal findings. Grouped time includes short pauses.</p>
<div class="flagsGrid"><div class="callout" id="flag30"><div><strong>30-minute episode threshold<button aria-label="Explain 30-minute episode threshold" class="help" data-help="Flags a grouped episode of at least 30 minutes. The recording must be reviewed to establish whether barking was incessant." type="button">?</button></strong></div><div class="screenMetric"><div class="value" id="longest24">00:00:00</div></div><div class="small" id="flag30Text">Checking…</div></div><div class="callout" id="flag60"><div><strong>60-minute grouped episode threshold<button aria-label="Explain 60-minute grouped episode threshold" class="help" data-help="Compares total grouped episode time in the rolling last 24 hours with 60 minutes. Pauses may count; this is a candidate for review." type="button">?</button></strong></div><div class="screenMetric"><div class="value" id="episode24">00:00:00</div><div class="barWrap"><div class="bar yellow" id="bar60"></div></div><div class="tiny" id="sixtyLabel">0% of 60-minute threshold</div></div><div class="small" id="flag60Text">Checking…</div></div><div class="callout" id="flag60b"><div><strong>60-minute positive-window threshold<button aria-label="Explain 60-minute positive-window threshold" class="help" data-help="Compares the union of positive AI windows in the rolling last 24 hours with 60 minutes. A window may contain other sounds or silence." type="button">?</button></strong></div><div class="screenMetric"><div class="value" id="bark24">00:00:00</div><div class="tiny" id="parallelStats"></div></div><div class="small" id="flag60bText">Checking…</div></div></div></section><section class="panel section" id="activity">
<div class="row"><h2>Barking activity</h2></div><div class="timelineWrap"><h3>24-hour event timeline <button class="help" data-help="Each lane is plotted at the actual time of the stored event. Very short detections use a minimum-width marker so they remain visible; this does not increase their measured duration. Empty space means no stored screened detections, not proof of continuous monitoring." type="button">?</button></h3><div id="timeline"></div><div class="legend"><span><span class="sw" style="background:#2864b4"></span>Grouped episodes · shared pause setting</span><span><span class="sw" style="background:#07877f"></span>AI-positive windows · overlapping windows merged</span><span><span class="sw" style="background:#b77917"></span>Confirmed recording</span><span><span class="sw" style="background:#7765a7"></span>Unreviewed recording</span><span><span class="sw" style="background:#a6aeb6"></span>Rejected / test recording</span></div></div>
<div class="chartToolbar"><label for="graphPeriod">Graph period</label><select id="graphPeriod"><option value="rolling">Rolling 24 hours</option><option value="recent">Last 14 days</option><option value="calendar">Calendar day / week / month</option></select><button aria-label="Explain this section" class="help" data-help="Choose one historical graph. The event timeline always shows the last rolling 24 hours. Calendar mode offers day, ISO week and month filters, including raw and human-confirmed views." type="button">?</button></div><div class="historyViews"><div class="chartPanel" id="viewRolling"><h3>Rolling 24 hours · hourly screened totals</h3><div class="chartBox" id="hourlyChart"></div><div class="axis" id="hourlyAxis"></div><div class="legend"><span><span class="sw" style="background:#2864b4"></span>Grouped episodes · shared pause setting</span><span><span class="sw" style="background:#07877f"></span>AI-positive windows · overlapping windows merged</span></div></div><div class="chartPanel" hidden="" id="viewRecent"><h3>Last 14 days · daily screened totals</h3><div class="chartBox section" id="dailyChart"></div><div class="axis" id="dailyAxis"></div><div class="legend"><span><span class="sw" style="background:#2864b4"></span>Grouped episodes · shared pause setting</span><span><span class="sw" style="background:#07877f"></span>AI-positive windows · overlapping windows merged</span><span><span class="sw" style="background:#b77917"></span>Positive windows associated with confirmed clips</span></div></div><section class="calendarView" hidden="" id="statistics">
<div class="controlRow"><div><h2>Calendar statistics</h2></div><div class="spacer"></div><div class="fieldHelp"><label>Period<select id="statsKind"><option value="day">Day</option><option value="week">Week</option><option value="month">Month</option></select></label><button aria-label="Explain Period Day Week Month" class="help" data-help="Select calendar day, ISO week (Monday–Sunday), or month." type="button">?</button></div><div class="fieldHelp"><label>Year<select id="statsYear"></select></label><button aria-label="Explain Year" class="help" data-help="Choose the year of the selected period." type="button">?</button></div><div class="fieldHelp"><label id="monthLabel">Month<select id="statsMonth"></select></label><button aria-label="Explain Month" class="help" data-help="Choose the month when viewing a day." type="button">?</button></div><div class="fieldHelp"><label>Data source<select id="statsView"><option value="screened">Combined · includes unreviewed</option><option value="raw">Raw Apple diagnostic</option><option value="confirmed">Combined · confirmed clips only</option></select></label><button aria-label="Explain Data source Combined · includes unreviewed All AI candidates Hum" class="help" data-help="Screened excludes rejected and test recordings. Raw includes AI candidates, including adaptive rejects. Human-confirmed includes only windows associated with confirmed clips." type="button">?</button></div><div class="fieldHelp"><label>Period number<select id="statsNumber"></select></label><button aria-label="Explain Period number" class="help" data-help="Day of month, ISO week number (up to 53), or month number." type="button">?</button></div><button class="primary" id="refreshStats">Refresh statistics</button></div>
<div class="section"><div class="pill good" id="statsLabel">Loading…</div></div>
<div class="statsCards section">
<div class="card blue"><h3>Grouped episode time<button aria-label="Explain Grouped episode time" class="help" data-help="Total grouped episode span within the selected dates. Short pauses may count." type="button">?</button></h3><div class="value" id="stEpisode">00:00:00</div></div>
<div class="card green"><h3>Detected sound time<button aria-label="Explain Detected sound time" class="help" data-help="Merged AI-positive windows within the selected dates; overlapping windows are counted once." type="button">?</button></h3><div class="value" id="stBark">00:00:00</div></div>
<div class="card yellow"><h3>Episodes<button aria-label="Explain Episodes" class="help" data-help="Number of grouped episodes intersecting the chosen dates." type="button">?</button></h3><div class="value" id="stEpisodes">0</div></div>
<div class="card red"><h3>Longest episode<button aria-label="Explain Longest episode" class="help" data-help="Longest grouped episode portion in the chosen dates." type="button">?</button></h3><div class="value" id="stLongest">00:00:00</div></div>
<div class="card"><h3>Recording history<button aria-label="Explain Recording history" class="help" data-help="Finalized production clip records in the selected data view, including retained metadata for deleted audio." type="button">?</button></h3><div class="value" id="stClips">0</div><div class="tiny" id="stClipsLabel">Production clip records in this period</div></div>
</div>
<div class="calendarCharts section">
<div class="panel" style="padding:14px"><h2 id="statsGraphTitle">Selected-period graph</h2><div class="legend"><span><span class="sw" style="background:#2864b4"></span>Grouped episodes · shared pause setting</span><span><span class="sw" style="background:#07877f"></span>AI-positive windows · overlapping windows merged</span></div><div class="chartBox" id="statsChart"></div><div class="axis" id="statsAxis"></div></div>
<div class="panel" style="padding:14px"><h2>Selected-period screening (within selected dates)</h2><div class="stack"><div class="callout" id="stFlag30"><div><strong>30-minute episode candidate<button aria-label="Explain 30-minute episode candidate" class="help" data-help="Looks for a grouped episode of at least 30 minutes inside the selected dates." type="button">?</button></strong></div><div class="small" id="stFlag30Text">—</div></div><div class="callout" id="stFlag60"><div><strong>60-minute grouped sum · rolling 24h<button aria-label="Explain 60-minute grouped sum · rolling 24h" class="help" data-help="Checks the largest grouped total within any rolling 24-hour window restricted to the selected dates, not the whole week or month." type="button">?</button></strong></div><div class="small" id="stFlag60Text">—</div></div><div class="callout" id="stFlag60b"><div><strong>60-minute positive-window sum · rolling 24h<button aria-label="Explain 60-minute positive-window sum · rolling 24h" class="help" data-help="Checks the largest union of positive windows within any rolling 24-hour window restricted to the selected dates." type="button">?</button></strong></div><div class="small" id="stFlag60bText">—</div></div><div class="note">These are software summaries built around the county thresholds. They are not by themselves a legal conclusion.</div></div></div>
</div>
</section></div></section></div><div class="appPage" hidden="" id="settings-page"><section class="panel section stack" id="controls">
<div>
<h2>Recorder controls<button aria-label="Explain this section" class="help" data-help="Calibration keeps test audio out of incident statistics. Production recordings remain read-only." type="button">?</button></h2>
<form id="settings"><div class="controlRow"><div class="fieldHelp"><label>Bark sensitivity threshold (%)<input id="threshold" max="95" min="5" required="" step="1" type="number" value="15"/></label><button aria-label="Explain Bark sensitivity threshold (%)" class="help" data-help="Minimum Apple dog-sound score to become a recording candidate. 15% is a permissive threshold: lower values catch more possible barking but more unwanted sounds; higher values can miss distant barking. This is a model score, not a calibrated probability." type="button">?</button></div><div class="fieldHelp"><label>Episode gap (seconds)<input id="gap" max="120" min="1" required="" step="1" type="number" value="15"/></label><button aria-label="Explain Episode gap (seconds)" class="help" data-help="Maximum pause in seconds between positive windows that are combined into one episode. Changing it also recalculates historical grouped statistics. It does not change recording pre/post buffers or define the legal meaning of continuous barking." type="button">?</button></div><div class="fieldHelp"><label><span>Debug logging</span><input id="debug" type="checkbox"/></label><button aria-label="Explain Debug logging" class="help" data-help="Save detailed classification windows for troubleshooting. Uses more disk space and is not needed for normal monitoring." type="button">?</button></div><button class="primary" type="submit">Save settings</button></div></form><div class="settingExplain"><strong id="sensitivityLabel">15% · permissive threshold</strong><button aria-label="Explain this section" class="help" data-help="Lower score = more sensitive. Higher score = fewer candidates, but greater risk of missing distant barking." type="button">?</button></div>
<p class="tiny" id="effective">Waiting for recorder</p>
</div>
<div class="callout warn"><div><strong>Calibration mode</strong><div class="small muted" id="calState">Production mode</div></div><div><button id="calStart">Start 2-minute calibration</button><button aria-label="Explain Start 2-minute calibration" class="help" data-help="Records a controlled two-minute audio test. It is excluded from evidence statistics and adaptive training." type="button">?</button> <button id="calStop">Stop</button><button aria-label="Explain Stop" class="help" data-help="Ends the active calibration request." type="button">?</button></div></div>

<div class="tiny" id="settingsMessage"></div>
</section><section class="panel section" id="history" hidden><details><summary>Monitoring history &amp; diagnostic logs</summary><div class="scroll"><table><thead><tr><th>Time (local)</th><th>Event</th><th>Detail</th></tr></thead><tbody id="events"></tbody></table></div></details></section></div><section class="appPage" id="recordings-page" hidden>
<section class="panel"><h2>Recordings</h2><div class="controlRow" role="group" aria-label="Recording views"><button type="button" id="rcValidationTab" aria-pressed="true">Validation</button><button type="button" id="rcEvidenceTab" aria-pressed="false">Evidence</button></div></section>
<div id="validation-page"><section class="panel">
<div class="row"><h2>Validation · identify the target dog</h2><span class="spacer"></span><button type="button" id="dvHealthRefresh">Refresh status</button></div>
<p class="muted">Listen to recordings and identify the target dog. Scores and detector origin are hidden during individual reviews. Labels are saved separately from legacy reviews and never change detection settings or delete audio.</p>
<h3>Recording activity · selected date range</h3><div class="cards"><div class="card"><h3>Available recordings</h3><div class="value" id="dvTotal">—</div></div><div class="card"><h3>Eligible for review</h3><div class="value" id="dvEligible">—</div></div><div class="card"><h3>Reviewed</h3><div class="value" id="dvReviewed">—</div></div><div class="card"><h3>Review progress</h3><div class="value" id="dvPercent">—</div></div></div><p class="tiny" id="dvActivityNote"></p><h3>Whole-recording human classifications · selected date range</h3><div class="cards"><div class="card"><h3>Target dog</h3><div class="value" id="dvT">—</div></div><div class="card"><h3>Other dogs</h3><div class="value" id="dvO">—</div></div><div class="card"><h3>False positive</h3><div class="value" id="dvN">—</div></div><div class="card"><h3>Unsure</h3><div class="value" id="dvU">—</div></div></div>
<h3>AI Active Learning · all-time excerpt classifications</h3><p class="tiny">Separate development-only dataset; these labels do not change whole-recording counts.</p><div class="cards"><div class="card"><h3>Target dog</h3><div class="value" id="dvActiveT">—</div></div><div class="card"><h3>Other dogs</h3><div class="value" id="dvActiveO">—</div></div><div class="card"><h3>Not barking</h3><div class="value" id="dvActiveN">—</div></div><div class="card"><h3>Unsure / mixed</h3><div class="value" id="dvActiveU">—</div></div></div><p id="dvActiveTotal" role="status" class="small">Loading excerpt totals…</p><p class="small" id="dvHealth">Checking acoustic engine…</p><p class="small" id="dvShadowHealth">Checking v0.5 worker…</p><p class="tiny" id="dvStats"></p><p class="small" id="dvReadiness"></p><p class="tiny" id="dvTags"></p><p class="tiny" id="dvAlignment"></p>
<div class="card"><h3>Historical reprocessing</h3><progress id="dvHistoryBar" max="100" value="0" style="width:100%"></progress><p id="dvHistoryText" role="status">Checking…</p><p id="dvHistoryLabels"></p></div><div class="controlRow"><label>Recordings from <input id="dvFrom" type="datetime-local"></label><label>Through <input id="dvTo" type="datetime-local"></label><button type="button" id="dvNow">Through now</button><label>Review purpose<select id="dvMode"><option value="suggested" selected>AI Suggested Target Dog — Yes / No</option><option value="active_historical">AI Active Learning · 20 short excerpts</option><option value="historical">Historical replay · review original clips</option><option value="disagreement">AI development · detector disagreements</option><option value="priority">AI development · likely bark</option><option value="balanced">Balanced validation</option><option value="audit">Random development audits</option><option value="independent">Independent frozen-model audits</option></select></label><button type="button" id="dvLoad">Load 12 unreviewed</button><button type="button" id="dvNext">Next unreviewed</button><button type="button" id="dvReviewedLoad">Edit reviewed recordings</button><button type="button" id="dvReviewedNext" disabled>Next 12 reviewed</button><button type="button" id="dvImport">Import previous two listening batches</button></div>
<p class="tiny">Fresh validation uses recordings collected after December 16, 2026, 10:41:57 AM Central. Earlier imported labels remain development history. AI development prioritizes strong matches and original detector clips, returns fewer if exhausted, and keeps labels separate as development data. Disagreements use same-run audio coverage; unavailable audio is never presented as a review. Reserved periodic audits and nearby clips are excluded from development queues. Independent audits are selected without detector scores. AI Suggested Target Dog presents a short excerpt selected by v0.5; a No rejects the suggestion, not the whole recording. These answers are development data only. Times use this browser’s timezone.</p>
<p id="dvMessage" role="status" class="small"></p><p id="dvProgress" aria-live="polite"></p><div id="dvQueue" class="stack"></div>
</section></div><div id="evidence-page" hidden><section class="panel section"><h2>Evidence · human-labeled target dog</h2><p class="note">Only clips you classified as Target dog are listed. Every displayed original is hash-verified. A clip label does not establish that barking filled the entire clip or prove source identity independently. Gaps are unknown, not silence. No ordinance determination is made.</p><div class="controlRow"><label>From<input type="datetime-local" id="rcEvFrom"></label><label>Through<input type="datetime-local" id="rcEvTo"></label><button id="rcEvLoad" type="button">Show reviewed recordings</button><button id="rcEvNext" type="button" disabled>Next 50</button></div><p id="rcEvStatus" role="status"></p><div id="rcEvRows" class="stack"></div><details open><summary>AI screening timeline — NOT confirmed evidence</summary><p>Strong-window group spans are unverified leads. Gaps are unknown, not silence. Linked audio is indexed, not hash-verified here.</p><p id="rcShadowSummary" class="small"></p><div id="rcShadowRows" class="stack"></div><h3>Independent frozen-model audit comparison</h3><pre id="rcAuditResults" style="white-space:pre-wrap;overflow-wrap:anywhere"></pre></details><details><summary>Personal observations and legacy detector reports</summary><p class="note">Legacy reports use the original detector and binary labels, not target-dog validation. Do not treat these as target-dog incident reports.</p><div id="rcLegacyEvidence"><section class="section evidenceGrid" id="evidence"><section class="panel" id="evidenceExport"><h2>Legacy detector export (not target-dog evidence) <button class="help" type="button" aria-label="Explain evidence package" data-help="Select an inclusive range in recorder local time. Preview uses saved detections and review labels. ZIP includes every finalized recording in the range, including rejected/test clips clearly labeled, unchanged WAVs when available, date-filtered logs, CSV/JSON, printable report and SHA-256 manifest. No data is changed. Active clips are not included until finalized. The report is not a legal finding.">?</button></h2>
<div class="controlRow"><label>From<input type="date" id="evFrom" required></label><label>Through<input type="date" id="evThrough" required></label><button class="primary" id="evPreview" type="button">Preview evidence</button><button id="evReport" type="button">Print / Save as PDF</button><button id="evZip" type="button">Download evidence ZIP</button></div>
<p id="evUnifiedStatus" class="tiny"></p><p id="evStatus" role="status" class="tiny">Select dates to preview.</p><div id="evResults" hidden><div class="cards3"><div class="card blue"><h3>Grouped episode time</h3><div class="value" id="evGrouped">—</div></div><div class="card green"><h3>AI-positive time</h3><div class="value" id="evPositive">—</div></div><div class="card"><h3>Confirmed-clip positive time</h3><div class="value" id="evConfirmed">—</div></div><div class="card"><h3>Available / total audio records</h3><div class="value" id="evAudio">—</div><div id="evMissing" class="tiny"></div></div><div class="card"><h3>30-minute grouped candidates</h3><div class="value" id="evCandidates">—</div></div><div class="card"><h3>Peak rolling 24h positive time</h3><div class="value" id="evPeak">—</div><div id="evPeakGrouped" class="tiny"></div></div></div><div class="chartPanel section"><h3>Daily activity <button class="help" type="button" data-help="Dates are inclusive in recorder local time. Blue includes short gaps; teal is AI-positive time; gold is positive time in confirmed clips. Missing data cannot establish silence.">?</button></h3><div class="legend"><span><span class="sw" style="background:#2864b4"></span>Grouped episode duration</span><span><span class="sw" style="background:#07877f"></span>AI-positive windows</span><span><span class="sw" style="background:#b77917"></span>Positive windows in confirmed clips</span></div><div id="evChart" class="chartBox"></div><div id="evAxis" class="axis"></div></div><details><summary>Selected-range 30-minute screening candidates</summary><div class="scroll"><table><thead><tr><th>Start (local)</th><th>End (local)</th><th>Grouped span</th></tr></thead><tbody id="evIncidentRows"></tbody></table></div><p class="tiny" id="evIncidentCount"></p></details><details><summary>Selected-range recording inventory</summary><div class="scroll"><table><thead><tr><th>Start</th><th>Review</th><th>Audio status</th><th>Recording</th></tr></thead><tbody id="evInventory"></tbody></table></div><p class="tiny" id="evInventoryCount"></p></details></div>
<p class="note">Reports show screening candidates, not legal findings. Event-triggered audio may omit silence or missed barking. Check evidence protection under Management; export does not enable it automatically.</p>
<form id="evDownloadForm" action="/api/evidence/export" method="post" target="_blank" hidden><input name="start" id="evDownloadStart"><input name="end" id="evDownloadEnd"><input name="token" id="evDownloadToken"></form></section>
<section class="panel" id="disturbancePanel"><h2>Personal disturbance log <button class="help" type="button" data-help="Record your own observations and actual effects, not guesses. Time and duration can be left blank if unknown. Entries are append-only; add a follow-up correction if needed. The selected date range controls the list and export.">?</button></h2><form id="disturbanceForm"><div class="controlRow"><label>Observation date<input type="date" id="obsDate" required></label><label>Local time (optional)<input type="time" id="obsTime"></label><label>Estimated minutes (optional)<input type="number" id="obsMinutes" min="0" max="1440" step="1"></label></div><label class="obsLabel">What happened and how did it affect you?<textarea id="obsText" maxlength="2000" rows="3" required placeholder="Describe what you personally observed."></textarea></label><button class="primary" type="submit">Save observation</button></form><p id="obsStatus" role="status" class="tiny"></p><div class="scroll"><table><thead><tr><th>Date / local time</th><th>Minutes</th><th>Observation</th></tr></thead><tbody id="obsRows"></tbody></table></div></section>

<section class="panel" hidden><h2>Review recordings<button aria-label="Explain this section" class="help" data-help="Review labels affect statistics and training; use Test recording for deliberate tests. Protect keeps the original audio out of cleanup. Checksum is the original audio integrity fingerprint." type="button">?</button></h2><div class="evidenceSummary"><div class="card"><h3>Recording history<button aria-label="Explain Recording history" class="help" data-help="Total finalized recording records, including audio removed by retention. Logged classification rows are not a count of individual barks." type="button">?</button></h3><div class="value" id="savedClips">0</div><div class="tiny" id="sessionStats">—</div></div><div class="card"><h3>Review totals</h3><div class="tiny" id="reviewCounts">0 confirmed · 0 rejected</div></div></div><div class="controlRow"><div class="fieldHelp"><label>Review filter<select id="reviewFilter"><option value="all">All</option><option value="unreviewed">Unreviewed</option><option value="confirmed">Contains barking</option><option value="false_positive">False positive</option><option value="test">Test recording</option><option value="calibration">Calibration</option></select></label><button aria-label="Explain Review filter All Unreviewed Contains barking False positive Test reco" class="help" data-help="Filter the most recent 200 clip records by your review label. Confirm real barking; reject clips with no barking; label controlled tests Test recording." type="button">?</button></div><div class="fieldHelp"><label>Recording date<input id="reviewDate" type="date"/></label><button aria-label="Explain Recording date" class="help" data-help="Filter the recent recording list by its start date in recorder local time." type="button">?</button></div></div><p class="muted" id="playing">Select a recording to listen.</p><p class="tiny" id="reviewMessage" role="status"></p><audio controls="" id="player" preload="none"></audio><div class="scroll"><table><thead><tr><th>Start (local)</th><th>Duration</th><th>Type / reason</th><th>Audio</th><th>Review</th><th>Checksum</th></tr></thead><tbody id="recordings"></tbody></table></div></section>
<section class="panel" hidden><h2>Potential incidents · last 24 hours</h2><div class="scroll"><table><thead><tr><th>Start (local)</th><th>End (local)</th><th>Duration</th></tr></thead><tbody id="candidates"></tbody></table></div></section>
</section><p class="muted section">Detection logs and checksums remain read-only. WAV audio is removed only under the enabled retention policy or confirmed manual cleanup. The dashboard refreshes every 2 seconds. Day/week/month statistics use the recorder Mac’s local calendar. Main overview uses combined analysis of closed screened recordings; raw Apple diagnostic and confirmed-only combined views are available in Statistics Explorer. Zero detections does not establish uninterrupted monitoring.</p></div>






</details></section></div></section>
<div hidden id="rcManagementSource"><section class="panel section" id="retentionPanel"><h2>Storage &amp; Retention<button aria-label="Explain this section" class="help" data-help="Age is measured from the later of recording end or last review. Confirmed/unreviewed recordings near threshold incidents are additionally protected. At least 30 oldest available originals per training class are retained. Calibration is treated as test audio." type="button">?</button></h2><p class="note">Evidence protection status is read-only in this interface. Existing retention policy is unchanged.</p><p id="rcProtection" role="status">Checking protection…</p>
<div class="cards3"><div class="card"><h3>Managed audio<button aria-label="Explain Managed audio" class="help" data-help="Disk space occupied by managed audio recordings." type="button">?</button></h3><div class="value" id="retAudio">—</div><div class="tiny" id="retCounts"></div></div><div class="card"><h3>Free disk space<button aria-label="Explain Free disk space" class="help" data-help="Available space on the disk containing the data folder." type="button">?</button></h3><div class="value" id="retFree">—</div><div class="barWrap"><div class="bar blue" id="retDiskBar"></div></div></div><div class="card" hidden><h3>Eligible for cleanup<button aria-label="Explain Eligible for cleanup" class="help" data-help="Audio currently eligible for permanent deletion under the saved rules. Protected files, evidence hold and training safeguards can block cleanup." type="button">?</button></h3><div class="value" id="retEligible">—</div><div class="tiny" id="retCached"></div></div></div>
<form id="retForm" hidden><div class="controlRow section"><div class="fieldHelp"><label><span>Automatic daily cleanup</span><input id="retEnabled" type="checkbox"/></label><button aria-label="Explain Automatic daily cleanup" class="help" data-help="Allow the dashboard process to run daily cleanup. Only enabled categories are eligible." type="button">?</button></div><div class="fieldHelp"><label><span>Evidence hold (blocks all deletion)</span><input id="retHold" type="checkbox"/></label><button aria-label="Explain Evidence hold (blocks all deletion)" class="help" data-help="Block both automatic and manual audio deletion. Use during an open complaint or evidence preservation." type="button">?</button></div><div class="fieldHelp"><label>Keep original samples per class<input id="retKeep" max="1000" min="30" required="" type="number" value="30"/></label><button aria-label="Explain Keep original samples per class" class="help" data-help="Minimum available original clips retained for each learning class (confirmed and rejected). Cached features alone cannot support every future model." type="button">?</button></div></div>
<div class="scroll"><table><thead><tr><th>Category</th><th>Retention days</th><th>Allow deletion</th></tr></thead><tbody id="retRules"></tbody></table></div><button class="primary" type="submit">Save retention settings</button></form>

<div class="controlRow" hidden><button id="retRefresh">Refresh preview</button><button aria-label="Explain Refresh preview" class="help" data-help="Recalculate eligible and blocked audio using saved retention rules." type="button">?</button><button disabled="" id="retClean">Delete eligible audio now</button><button aria-label="Explain Delete eligible audio now" class="help" data-help="Permanently delete eligible WAV files after confirmation; logs and verified features remain. Cannot undo without backup." type="button">?</button><span class="small muted" id="retMessage"></span></div>
<details hidden><summary>Scheduled deletion preview (first 100)</summary><div class="scroll"><table><thead><tr><th>Recording end</th><th>Category</th><th>Age (days)</th><th>Size</th><th>Protect</th></tr></thead><tbody id="retPreview"></tbody></table></div></details>
<details hidden><summary>Blocked / protected expired recordings (first 100)</summary><div class="scroll"><table><thead><tr><th>Recording end</th><th>Category</th><th>Reason</th></tr></thead><tbody id="retBlocked"></tbody></table></div></details>
<details><summary>Cleanup audit (last 30 actions)</summary><div class="scroll"><table><thead><tr><th>Time</th><th>Action</th><th>Recording</th></tr></thead><tbody id="retAudit"></tbody></table></div></details></section><section class="panel section" id="learning" hidden><h2>Adaptive AI · local learning<button aria-label="Explain this section" class="help" data-help="Reviews automatically retrain a local acoustic-feature classifier. Shadow mode never suppresses recordings. Active mode requires held-out validation and explicit approval; high Apple scores bypass filtering and periodic audit audio is retained. New reviews return active filtering to shadow mode. A confirmed clip is a weak label, not proof of each bark window." type="button">?</button></h2>
<div class="cards3"><div class="card"><h3>Clips contributing barking training<button aria-label="Explain Clips contributing barking training" class="help" data-help="Clips contributing barking examples, excluding reserved validation clips. Explicit sample labels override overlapping weak examples." type="button">?</button></h3><div class="value" id="learnPos">0</div><div class="tiny">Target: at least 30</div></div><div class="card"><h3>Clips contributing other-sound training<button aria-label="Explain Clips contributing other-sound training" class="help" data-help="Clips contributing other-sound examples, excluding reserved validation clips. Mixed clips may contribute to both classes." type="button">?</button></h3><div class="value" id="learnNeg">0</div><div class="tiny">Target: at least 30</div></div><div class="card"><h3>Learning mode<button aria-label="Explain Learning mode" class="help" data-help="Shadow predicts rejects but retains audio; active can suppress candidates; off disables filtering. Learning is local." type="button">?</button></h3><div class="value" id="learnMode" style="font-size:23px">—</div><div class="tiny" id="learnVersion"></div></div></div><p class="learningNext" id="learningNext">Checking training progress…</p>
<div class="cards3 section"><div class="card"><h3>Would filter · session<button aria-label="Explain Would filter · session" class="help" data-help="Number of candidate windows the adaptive classifier would reject in the current recorder session." type="button">?</button></h3><div class="value" id="wouldReject">0</div></div><div class="card"><h3>Actually filtered · session<button aria-label="Explain Actually filtered · session" class="help" data-help="Number of candidate windows actually suppressed in the current session. Not a count of saved WAV files." type="button">?</button></h3><div class="value" id="suppressed">0</div></div><div class="card"><h3>Nearest-neighbor fallback check<button aria-label="Explain Model quality check" class="help" data-help="Tests on windows from held-out clips. Requires at least 30 usable clips per class, zero missed positive validation windows and at least 20% rejected negative validation windows. This does not guarantee outdoor accuracy." type="button">?</button></h3><div class="tiny" id="validation">Collecting examples</div></div></div>
<div class="chartPanel section"><h3>Recorder v0.5 / v0.5.1 · Random Forest shadow pilot</h3><p id="rfLive" class="tiny">Waiting for recorder status…</p><p id="micHealth" class="tiny">Microphone levels require recorder v0.5.</p><button id="rfFit" class="primary">Build Random Forest shadow model</button><button id="rfFallback">Use nearest-neighbor fallback</button><button type="button" class="help" aria-label="Explain RF18" data-help="Fits 24 trees only from explicitly labeled development clips. Reserved validation is aggregate only. Recorder v0.5 never suppresses audio. The previous nearest-neighbor model remains available. Rebuild after label changes.">?</button><p id="rfStatus" class="tiny">Not built yet.</p><p class="note">Shadow-only pilot: Active filtering is disabled. The microphone levels are relative to digital full scale, not calibrated sound pressure. Quiet surroundings can also produce low levels.</p></div><h3 class="section">Adaptive filter activity · last 14 days</h3><div class="legend"><span><span class="sw" style="background:#7765a7"></span>Would reject · predicted windows</span><span><span class="sw" style="background:#b83b37"></span>Actually suppressed · windows</span></div><div class="chartBox" id="learningChart" style="height:110px"></div><div class="axis" id="learningAxis"></div><p class="tiny" id="decisionCount"></p><details><summary>Adaptive log diagnostics</summary><div class="scroll"><table><thead><tr><th>Session</th><th>Log</th><th>Parsed rows</th><th>Raw candidates</th><th>Unparsed rows / error</th></tr></thead><tbody id="adaptiveHealth"></tbody></table></div></details><div class="controlRow section"><button id="learnTrain">Train now</button><button aria-label="Explain Train now" class="help" data-help="Rebuild the acoustic model from saved review decisions and compatible cached features." type="button">?</button><button id="learnShadow">Shadow mode</button><button aria-label="Explain Shadow mode" class="help" data-help="Evaluate predictions without suppressing recordings. Recommended during training." type="button">?</button><button disabled="" id="learnActive">Enable active filtering</button><button aria-label="Explain Enable active filtering" class="help" data-help="Enable suppression only after validation and explicit confirmation. May miss real barking." type="button">?</button><button id="learnOff">Disable filtering</button><button aria-label="Explain Disable filtering" class="help" data-help="Turn off adaptive filtering; Apple detection remains running." type="button">?</button><button id="learnRollback">Restore nearest-neighbor model</button><button aria-label="Explain Restore previous model (shadow)" class="help" data-help="Restore an earlier model in shadow mode. Train again before enabling active filtering." type="button">?</button><button id="learnReset">Reset nearest-neighbor model</button><button aria-label="Explain Reset model" class="help" data-help="Reset the current model while retaining reviews and audio; training can rebuild it." type="button">?</button></div><p class="tiny" id="learnMessage"></p><details class="section" open><summary>Training sample review <span id="sampleCount"></span></summary><p class="tiny" id="sampleProgress"></p><div id="labelProgress" class="cards3"></div><p class="note">Listen to the short sound and label that sound only. Whole-clip evidence reviews are unchanged. Unsure excludes that exact sample. Validation samples are blind and never used for training.</p><div class="tiny" id="samplePlaying"></div><audio id="samplePlayer" controls preload="none"></audio><div class="scroll"><table><thead><tr><th id="sampleSortHeader" aria-sort="ascending"><button type="button" id="sampleSort" title="Reverse recording date/time and offset order">Recording / Offset ↑</button></th><th>Purpose</th><th>Listen</th><th>Sample label</th></tr></thead><tbody id="sampleRows"></tbody></table></div></details><details class="section"><summary>Validation diagnostics <span id="issueCount"></span></summary><p id="gateDetail" class="tiny"></p><p class="note">Only human-labeled windows from reserved clips count for validation. Whole-clip reviews remain independent. Do not tune solely to pass the validation set.</p><div class="tiny" id="diagPlaying"></div><audio id="diagPlayer" controls preload="none"></audio><div class="scroll"><table><thead><tr><th>Recording / offset</th><th>Validation issue</th><th>Listen</th><th>Whole-clip review</th></tr></thead><tbody id="diagRows"></tbody></table></div></details><details class="section" open><summary>Experimental classifier comparison</summary><p class="note">Development only: compares three algorithms with existing and richer features on explicitly labeled training clips. Blind validation excluded. Nothing changes the live recorder.</p><button id="experimentRun">Run model comparison</button><p class="tiny" id="experimentStatus">Not run yet.</p><div class="scroll"><table><thead><tr><th>Algorithm</th><th>Barking retained</th><th>Other sounds rejected</th></tr></thead><tbody id="experimentRows"></tbody></table></div></details></section></div><dialog id="helpDialog"><div class="helpHead"><h2 id="helpTitle">What does this mean?</h2><button aria-label="Close explanation" id="helpClose" type="button">Close</button></div><p id="helpBody"></p></dialog>''' + management_web.MARKUP + r'''</main><script>
const $=id=>document.getElementById(id), set=(id,v)=>$(id).textContent=v;
const dur=s=>{s=Math.max(0,Math.round(s||0));return [Math.floor(s/3600),Math.floor(s/60)%60,s%60].map(x=>String(x).padStart(2,'0')).join(':')};
const validDate=s=>{if(typeof s!=='string'||!s.trim())return null;let d=new Date(s);return Number.isFinite(d.getTime())?d:null};
const date=s=>{let d=validDate(s);return d?d.toLocaleString('en-US',{timeZone:summaryData?.timezone||undefined}):'—'};
const localDate=s=>{let d=validDate(s);if(!d)return '';let parts=new Intl.DateTimeFormat('en-CA',{timeZone:summaryData?.timezone||undefined,year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(d);return ['year','month','day'].map(k=>parts.find(p=>p.type===k)?.value).join('-')};
let token='', previous='', lastEvents='', lastCandidates='', settingsDirty=false, summaryData=null, statsState={kind:'day',value:1};
async function getJSON(url){let r=await fetch(url,{cache:'no-store'});if(!r.ok){let message='Request failed (HTTP '+r.status+')';try{const j=await r.json();if(typeof j.error==='string')message=j.error}catch(e){}throw Error(message)}return r.json()}
async function post(path,data){let r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-BarkMonitor-Token':token},body:JSON.stringify(data)});if(!r.ok)throw Error(await r.text());return r.json()}
function message(t){set('settingsMessage',t);set('reviewMessage',t)}
function setPill(text,mode){const el=$('statusPill');el.textContent=text;el.className='pill '+mode}
function setCallout(id, ok, yesText, noText){const box=$(id);box.className='callout '+(ok?'bad':'good');box.querySelector('.small:last-child')}
function applyFlag(boxId,textId,flag,goodText,badText){const b=$(boxId);b.className='callout '+(flag?'bad':'good');set(textId,flag?badText:goodText)}
function progress(id,val,max){$(id).style.width=Math.max(0,Math.min(100,max&&Number.isFinite(val)?100*val/max:0))+'%'}
function fillSelect(reset=false){const kind=$('statsKind').value; const sel=$('statsNumber'); const year=Number($('statsYear').value),month=Number($('statsMonth').value); $('monthLabel').hidden=kind!=='day'; $('monthLabel').style.display=kind==='day'?'flex':'none'; let end=12; if(kind==='day')end=new Date(year,month,0).getDate(); if(kind==='week'){const dec28=new Date(Date.UTC(year,11,28)); const first=new Date(Date.UTC(year,0,1)); end=Math.ceil(((dec28-first)/86400000+1+(first.getUTCDay()+6)%7)/7); if(end>53)end=53; const jan1=first.getUTCDay(); end=(jan1===4||(jan1===3&&new Date(Date.UTC(year,1,29)).getUTCDate()===29))?53:52;} const chosen=reset?(kind==='day'?summaryData.local_day:kind==='week'?summaryData.local_week:summaryData.local_month):Number(sel.value)||1; sel.replaceChildren();for(let i=1;i<=end;i++){let o=document.createElement('option');o.value=i;o.textContent=i;o.selected=i===Math.min(chosen,end);sel.append(o)} }
const NS='http://www.w3.org/2000/svg';
function svgEl(tag,attrs={},text){let e=document.createElementNS(NS,tag);for(let [k,v] of Object.entries(attrs))e.setAttribute(k,v);if(text!==undefined)e.textContent=text;return e}
const niceMax=n=>{if(n<=0)return 1;let p=10**Math.floor(Math.log10(n));return [1,2,2.5,5,10].map(x=>x*p).find(x=>x>=n)||10*p};
function chartLabel(s,mode){s=String(s??'').trim();if(mode==='day-hour'){return s||'—'}if(mode==='hour'&&/^\d{4}-\d{2}-\d{2}T/.test(s)){let d=validDate(s);return d?d.toLocaleTimeString('en-US',{timeZone:summaryData?.timezone||undefined,hour:'numeric',minute:'2-digit'}):'—'}if(/^\d{4}-\d{2}-\d{2}$/.test(s))return s.slice(5).replace('-','/');return s.replace(/ (CST|CDT|UTC|GMT)$/,'')||'—'}
function chart(id,axisId,data,mode){const box=$(id);data=Array.isArray(data)?data:[];const sig=JSON.stringify([data,mode]);if(box.dataset.signature===sig)return;box.dataset.signature=sig;box.replaceChildren();box.classList.toggle('day-hour-chart',mode==='day-hour');$(axisId).replaceChildren();let W=id==="evChart"?Math.max(620,76+data.length*18):620,H=220,L=62,R=14,T=18,B=42,inner=W-L-R,height=H-T-B, count=mode==='counts', peak=Math.max(0,...data.flatMap(x=>[Number(x.episode)||0,Number(x.bark)||0,Number(x.confirmed)||0]));let unit=count?1:peak>=120?60:1;let max=niceMax(peak/unit);if(count)max=Math.max(4,Math.ceil(max/4)*4);else max=Math.max(1,max);let svg=svgEl('svg',{viewBox:`0 0 ${W} ${H}`,role:'img','aria-label':count?'Adaptive filter activity':'Barking duration by time interval'});let y=v=>T+height*(1-v/max);for(let i=0;i<=4;i++){let v=max*i/4,yy=y(v);svg.append(svgEl('line',{x1:L,x2:W-R,y1:yy,y2:yy,stroke:'#dce5ee','stroke-width':1}));svg.append(svgEl('text',{x:L-8,y:yy+4,'text-anchor':'end'},Number(v.toFixed(2))+ (count?'':unit===60?'m':'s')))}let step=inner/Math.max(1,data.length);let dayHours=mode==='day-hour',stride=dayHours?1:Math.max(1,Math.ceil(data.length/7));data.forEach((x,i)=>{let center=L+(i+.5)*step;let bw=Math.max(2,Math.min(15,step*(mode==='compare'?.23:.32)));let a=Math.max(0,Number(x.episode)||0)/unit,b=Math.max(0,Number(x.bark)||0)/unit;let g=svgEl('g');g.append(svgEl('title',{},`${chartLabel(x.label,mode)} · ${count?'would reject '+x.episode+' / suppressed '+x.bark:'grouped '+dur(x.episode)+' / detected '+dur(x.bark)+(mode==='compare'?' / confirmed clips '+dur(x.confirmed):'')}`));for(let [value,offset,color] of (mode==='compare'?[[a,-1.5*bw-1,'#2864b4'],[b,-.5*bw,'#07877f'],[(Number(x.confirmed)||0)/unit,.5*bw+1,'#b77917']]:[[a,-bw-1,count?'#7765a7':'#2864b4'],[b,1,count?'#b83b37':'#07877f']]))if(value>0)g.append(svgEl('rect',{x:center+offset,y:y(value),width:bw,height:Math.max(0.5,height*value/max),rx:2,fill:color}));let hit=svgEl('rect',{x:center-step/2,y:T,width:step,height:height,fill:'transparent'});g.append(hit);svg.append(g);if(i%stride===0||i===data.length-1){if(i===data.length-1&&i%stride!==0&&i%stride<stride/2)return;let label=chartLabel(x.label,mode);if(dayHours){let m=label.match(/^(\d{2}):\d{2}/);if(m){let hour=m[1],matches=data.filter(z=>String(z.label).startsWith(hour+':'));label=hour+(matches.length>1?(matches[0]===x?'a':'b'):'')}}svg.append(svgEl('text',{x:center,y:H-B+19,'text-anchor':'middle',...(dayHours?{'font-size':10}: {})},label))}});if(dayHours)svg.append(svgEl('text',{x:L+inner/2,y:H-3,'text-anchor':'middle','font-size':10},'Hour of day · 24-hour clock · recorder local time'));if(!peak)svg.append(svgEl('text',{x:L+inner/2,y:T+height/2,'text-anchor':'middle'},count?(data.some(x=>x.decisions>0)?'Decisions logged; none rejected':'No adaptive log rows available'):'No detected activity logged'));if(id==='evChart'&&data.length>30){svg.style.minWidth=W+'px';svg.style.maxHeight='360px'}box.append(svg)}
function timeline(d){let box=$('timeline'),t=d.timeline;if(!t)return;let sig=JSON.stringify(t);if(box.dataset.signature===sig)return;box.dataset.signature=sig;box.replaceChildren();let W=920,H=126,L=112,R=18,span=W-L-R;let a=validDate(t.start)?.getTime(),b=validDate(t.end)?.getTime();if(!Number.isFinite(a)||!Number.isFinite(b)||b<=a)return;let x=v=>L+(Math.max(a,Math.min(b,v))-a)/(b-a)*span;let svg=svgEl('svg',{viewBox:`0 0 ${W} ${H}`,role:'img','aria-label':'Actual stored episode and recording timeline'});for(let [label,y] of [['Episodes',27],['AI windows',53],['Recordings',79]]){svg.append(svgEl('text',{x:4,y:y+4},label));svg.append(svgEl('line',{x1:L,x2:W-R,y1:y,y2:y,stroke:'#dce5ee','stroke-width':8,'stroke-linecap':'round'}))}for(let [rows,y,c] of [[t.episodes,27,'#2864b4'],[t.hits,53,'#07877f']])for(let [start,end] of rows){let x1=x(start*1000),x2=x(end*1000);let r=svgEl('rect',{x:Math.min(x1,W-R-2),y:y-5,width:Math.max(2,x2-x1),height:10,rx:2,fill:c});r.append(svgEl('title',{},date(new Date(start*1000).toISOString())+' – '+date(new Date(end*1000).toISOString())));svg.append(r)}for(let clip of t.clips){let r=svgEl('circle',{cx:x(clip.time*1000),cy:79,r:3.5,fill:clip.review==='false_positive'||clip.review==='test'?'#a6aeb6':clip.review==='confirmed'?'#b77917':'#7765a7'});r.append(svgEl('title',{},date(new Date(clip.time*1000).toISOString())+' · '+clip.review));svg.append(r)}for(let i=0;i<=6;i++){let at=a+(b-a)*i/6;svg.append(svgEl('text',{x:x(at),y:110,'text-anchor':i===0?'start':i===6?'end':'middle'},chartLabel(new Date(at).toISOString(),'hour')))}box.append(svg)}

$('settings').addEventListener('input',()=>settingsDirty=true);
$('settings').onsubmit=async e=>{e.preventDefault(); try{await post('/api/settings',{threshold:Number($('threshold').value)/100,gap:Number($('gap').value),debug:$('debug').checked}); settingsDirty=false; message('Saved; recorder applies settings shortly.')}catch(e){message(String(e))}};
$('calStart').onclick=async()=>{if(!confirm('Record two minutes of controlled test audio? It will be excluded from incident statistics.'))return; try{await post('/api/calibration',{start:true}); message('Calibration requested. Wait for recorder confirmation before playing test sounds.')}catch(e){message(String(e))}};
$('calStop').onclick=async()=>{try{await post('/api/calibration',{start:false}); message('Calibration stop requested.')}catch(e){message(String(e))}};
$('statsKind').onchange=()=>{if($('statsKind').value==='week')$('statsYear').value=summaryData.iso_year;fillSelect(true);loadStats()}; $('statsYear').onchange=()=>{fillSelect();loadStats()}; $('statsMonth').onchange=()=>{fillSelect();loadStats()}; $('statsView').onchange=()=>loadStats(); $('reviewFilter').onchange=$('reviewDate').onchange=()=>{previous='';if(summaryData)renderSummary(summaryData)}; $('statsNumber').onchange=()=>{statsState.value=Number($('statsNumber').value); loadStats()}; $('refreshStats').onclick=e=>{e.preventDefault(); loadStats()};
function playSample(playerId,labelId,x,index){const p=$(playerId);const url='/training-audio/'+encodeURIComponent(x.session)+'/'+encodeURIComponent(x.name)+(index===undefined?'':'?index='+index);p.src=url;set(labelId,(index===undefined?'Detected samples (up to 8; edited preview)':'Validation sample (edited preview)')+' · '+x.name);p.play().catch(()=>{set(labelId,'Sample playback unavailable. Try the full recording. '+x.name)});}
let lastDiagnostics='';
let sampleSortDirection=1;
try{if(localStorage.getItem('barkmonitor.sampleSort')==='desc')sampleSortDirection=-1;}catch(e){}
function compareSample(a,b){return ((Date.parse(a.start)||0)-(Date.parse(b.start)||0))||a.session.localeCompare(b.session)||a.name.localeCompare(b.name)||a.offset[0]-b.offset[0]||a.offset[1]-b.offset[1];}
function updateSampleSort(){const asc=sampleSortDirection===1;$('sampleSortHeader').setAttribute('aria-sort',asc?'ascending':'descending');$('sampleSort').textContent='Recording / Offset '+(asc?'↑':'↓');$('sampleSort').title=asc?'Oldest first; click for newest first':'Newest first; click for oldest first';const body=$('sampleRows');const rows=Array.from(body.children).filter(r=>r.sampleSortKey);rows.sort((a,b)=>sampleSortDirection*compareSample(a.sampleSortKey,b.sampleSortKey));for(const r of rows)body.append(r);const progress=$('sampleProgress');if(progress.dataset.remaining!==undefined)progress.textContent=progress.dataset.remaining+' candidate samples waiting · showing up to 32, selected by validation priority · '+(asc?'Oldest first':'Newest first')+' (click Recording / Offset to reverse).';}
$('sampleSort').onclick=()=>{sampleSortDirection*=-1;try{localStorage.setItem('barkmonitor.sampleSort',sampleSortDirection===1?'asc':'desc');}catch(e){}updateSampleSort();};
updateSampleSort();
function renderDiagnostics(lm){const key=JSON.stringify([lm.version,lm.busy,lm.ready,lm.policy,lm.sample_queue,lm.sample_label_count]);if(key===lastDiagnostics)return;lastDiagnostics=key;const pos=lm.validation_positive||0,neg=lm.validation_negative||0,miss=lm.validation_missed||0,reject=lm.validation_rejected||0;const pct=(a,b)=>b?(100*a/b).toFixed(2)+'%':'awaiting labels';set('gateDetail',`Usable whole clips: ${lm.usable_positive??'—'} confirmed, ${lm.usable_negative??'—'} rejected. Verified held-out barking: ${pos}/30 windows across ${lm.verified_positive_clips||0}/10 clips; other sounds: ${neg}/30 windows across ${lm.verified_negative_clips||0}/10 clips. Retention: ${pct(pos-miss,pos)} (required 100%); rejection: ${pct(reject,neg)} (required ≥20%). Experimental 99%: ${lm.experimental_99?'would pass':'not met'}.`);set('issueCount',lm.issue_count===undefined?'':`(${lm.issue_count} aggregate errors)`);const body=$('diagRows');body.replaceChildren();empty(body,4,'Individual blind validation outcomes are withheld to prevent tuning to the test set. Use the sample review queue above.');set('sampleCount',`(${lm.sample_label_count||0} labeled)`);$('sampleProgress').dataset.remaining=lm.sample_remaining??'—';const rows=$('sampleRows');rows.replaceChildren();for(const x of (lm.policy==='v083-window-labels'?lm.sample_queue:[])||[]){let play=document.createElement('button');play.textContent='Play sample';play.onclick=()=>{const p=$('samplePlayer');p.src='/window-audio/'+encodeURIComponent(x.session)+'/'+encodeURIComponent(x.name)+'?start='+x.offset[0]+'&end='+x.offset[1];set('samplePlaying',date(x.start)+' · '+x.offset[0].toFixed(2)+' s');p.play().catch(()=>set('samplePlaying','Playback unavailable; leave unreviewed.'));};let actions=document.createElement('div');for(const [v,t] of [['bark','Barking'],['other','Other sound'],['unsure','Unsure']]){let b=document.createElement('button');b.textContent=t;b.onclick=async()=>{for(const el of actions.children)el.disabled=true;try{await post('/api/sample-label',{session:x.session,name:x.name,offset:x.offset,label:v});actions.replaceChildren(document.createTextNode('Saved: '+t+' '));let undo=document.createElement('button');undo.textContent='Undo';undo.onclick=async()=>{try{await post('/api/sample-label',{session:x.session,name:x.name,offset:x.offset,label:'clear'});set('samplePlaying','Label cleared; queue refreshes after training.');}catch(e){set('samplePlaying',String(e))}};actions.append(undo);set('samplePlaying','Sample label saved; evidence review unchanged.');}catch(e){for(const el of actions.children)el.disabled=false;set('samplePlaying',String(e));}};actions.append(b);}let listen=document.createElement('div');listen.append(play);let context=document.createElement('button');context.textContent='Context ±2s';context.onclick=()=>{const p=$('samplePlayer');p.src='/window-audio/'+encodeURIComponent(x.session)+'/'+encodeURIComponent(x.name)+'?start='+x.offset[0]+'&end='+x.offset[1]+'&context=1';set('samplePlaying','Context only · target begins at '+Math.min(2,x.offset[0]).toFixed(2)+' s, lasts '+(x.offset[1]-x.offset[0]).toFixed(2)+' s. Label the target only.');p.play().catch(()=>set('samplePlaying','Playback unavailable'));};listen.append(' ',context);row(rows,[date(x.start)+' · '+x.offset[0].toFixed(2)+' s'+(x.priority?' · priority':''),x.held?'Blind validation':'Training',listen,actions]).sampleSortKey=x;}if(!rows.children.length)empty(rows,4,lm.busy?'Preparing samples…':'No reviewable samples in queue.');updateSampleSort();}
function row(body,vals){let tr=document.createElement('tr'); vals.forEach(v=>{let td=document.createElement('td'); if(v instanceof Node) td.append(v); else td.textContent=v; tr.append(td)}); body.append(tr); return tr}
function empty(body,n,msg){let tr=document.createElement('tr'),td=document.createElement('td'); td.colSpan=n; td.textContent=msg; tr.append(td); body.append(tr)}
let lastHealth='',lastExperiment='';
function renderExtras(d,lm){
 const values=[['Verified barking windows',lm.validation_positive||0,30],['Barking clips',lm.verified_positive_clips||0,10],['Verified other-sound windows',lm.validation_negative||0,30],['Other-sound clips',lm.verified_negative_clips||0,10]];
 const p=$('labelProgress');const sig=JSON.stringify(values);if(p.dataset.sig!==sig){p.dataset.sig=sig;p.replaceChildren();for(const [label,n,target] of values){let c=document.createElement('div');c.className='card';let h=document.createElement('h3');h.textContent=label;let v=document.createElement('div');v.className='value';v.textContent=n+' / '+target;let t=document.createElement('div');t.className='tiny';t.textContent=n>=target?'Target met':(target-n)+' more needed';let wrap=document.createElement('div');wrap.className='barWrap';let bar=document.createElement('div');bar.className='bar';bar.style.width=Math.min(100,n/target*100)+'%';wrap.append(bar);c.append(h,v,t,wrap);p.append(c);}}
 const h=d.adaptive_health||[];let hs=JSON.stringify(h);if(hs!==lastHealth){lastHealth=hs;let body=$('adaptiveHealth');body.replaceChildren();for(const x of h)row(body,[x.session,x.present?(x.recovered_header?'Recovered headerless log':(x.header.length?'Present':'Empty / no header')):'Missing',x.rows,x.raw,`${x.invalid}${x.error?' · '+x.error:''}`]);if(!h.length)empty(body,5,'No sessions found');}
 const e=d.experiment||{};let es=JSON.stringify(e);$('experimentRun').disabled=!!e.busy;if(es!==lastExperiment){lastExperiment=es;set('experimentStatus',e.busy?'Running local comparison… keep monitoring; no model is changed.':(e.message||'Not run yet.')+(e.samples?` · ${e.samples} windows across ${e.clips} clips; ${e.skipped} skipped.`:''));let body=$('experimentRows');body.replaceChildren();for(const x of e.results||[])row(body,[x.name,`${x.positive-x.missed}/${x.positive} (${(100*(x.positive-x.missed)/x.positive).toFixed(1)}%)`,`${x.rejected}/${x.negative} (${(100*x.rejected/x.negative).toFixed(1)}%)`]);if(!body.children.length)empty(body,3,'No comparison results yet');}
}
$('rfFit').onclick=async()=>{try{$('rfFit').disabled=true;await post('/api/forest-fit',{});set('rfStatus','RF18 fit requested.')}catch(e){$('rfFit').disabled=false;set('rfStatus',String(e));}};
$('rfFallback').onclick=async()=>{try{await post('/api/forest-fallback',{});set('rfStatus','Nearest-neighbor fallback requested; RF model archived.')}catch(e){set('rfStatus',String(e));}};
function renderForest(d){const r=d.forest||{},l=d.latest||{}; $('rfFit').disabled=!!r.busy;$('rfFallback').disabled=!!r.busy||!r.installed;set('rfLive',`Recorder ${d.version||'—'} · algorithm ${l.adaptiveAlgorithm||'nn18 / unavailable'} · model ${l.adaptiveVersion||'—'} · suppression disabled. ${l.inputBinding==='explicit_usb'?'Pinned input: '+(l.inputDeviceName||'USB')+'. ':''}${l.extendedCapture?'Extended capture active.':''}`);set('micHealth',!['0.5','0.5.1'].includes(d.version)?'Microphone levels require recorder v0.5.':l.micState==='collecting'?'Microphone: collecting first 60 seconds.':`Microphone: ${l.micState||'unavailable'} · RMS ${Number.isFinite(l.micRMSDBFS)?l.micRMSDBFS.toFixed(1):'—'} dBFS · peak ${Number.isFinite(l.micPeakDBFS)?l.micPeakDBFS.toFixed(1):'—'} dBFS (last completed 60s)`);const pv=r.validation_positive||0,nv=r.validation_negative||0;set('rfStatus',r.busy?'Fitting RF18 locally…':(r.error?'Fit error: '+r.error:r.version?`${r.installed?'Installed':'Archived'} · ${r.version} · development ${r.train_positive} barking / ${r.train_negative} other · blind barking retained ${pv-r.validation_missed}/${pv} (${r.verified_positive_clips} clips); other rejected ${r.validation_rejected}/${nv} (${r.verified_negative_clips} clips) · numerical gate ${r.gate_met?'met':'not met'} · SHADOW ONLY${r.stale?' · labels changed; rebuild recommended':''}`:'No RF18 model built. Click Build Random Forest shadow model.'));}
$('experimentRun').onclick=async()=>{try{$('experimentRun').disabled=true;await post('/api/experiment',{});set('experimentStatus','Comparison requested.')}catch(e){$('experimentRun').disabled=false;set('experimentStatus',String(e));}};
function renderSummary(d){summaryData=d; token=d.token; evInit(); if(!settingsDirty){ $('threshold').value=Math.round(d.config.threshold*100); $('gap').value=d.config.gap; $('debug').checked=d.config.debug; }
 const am=d.episode_analysis, notice=$('analysisNotice');notice.hidden=am.severity==='ok'||!am.severity;$('analysisNoticeText').style.color=({pending:'#245c99',overdue:'#98650a',error:'#b42318'})[am.severity]||'';set('analysisNoticeText',am.message);const pending=am.pending_rows||[], sig=JSON.stringify(pending);if($('analysisPending').dataset.signature!==sig){$('analysisPending').dataset.signature=sig;$('analysisPending').replaceChildren();for(const r of pending){const p=document.createElement('p');p.textContent=date(r.start)+' · '+r.reason+' · '+r.name;$('analysisPending').append(p);}} 
 set('unifiedStatus',d.episode_analysis.message+' · Historical confirmed peak: '+dur(d.confirmed_analysis.historical_peak_seconds)); set('updated','Updated '+date(d.now)); set('deviceLine',`${d.device} · ${d.sessions} session(s)`); set('error',d.errors.join('\n'));
 if(d.status.startsWith('Monitoring')) setPill(d.status,'good'); else if(d.status.includes('Stale')||d.status.includes('Interrupted')) setPill(d.status,'warn'); else setPill(d.status,'bad');
 const live = d.status.startsWith('Monitoring'); const l=d.latest||{}; const lm=d.learning||{}; set('learnPos',lm.positive_clips||0);set('learnNeg',lm.negative_clips||0);set('learnMode',l.adaptiveMode||'Recorder status unavailable');set('learnVersion',modelVersion(l.adaptiveVersion||lm.version));set('wouldReject',l.wouldReject||0);set('suppressed',l.suppressed||0);set('validation',lm.busy?'Training…':!(lm.validation_positive&&lm.validation_negative)?'Awaiting verified validation samples':`${lm.validation_missed||0} of ${lm.validation_positive||0} positive windows would be rejected; ${lm.validation_rejected||0} of ${lm.validation_negative||0} negative windows filtered. ${lm.ready?'Numerical gate met; suppression disabled.':'Numerical gate not met.'}`);set('learnMessage',lm.message||'Awaiting reviews');$('learnActive').disabled=true;renderDiagnostics(lm);renderForest(d);renderExtras(d,lm);set('parallelStats',`Raw ${dur(d.raw24)} · confirmed clips ${dur(d.verified24)}`);chart('learningChart','learningAxis',d.learning_daily,'counts');const ad=d.learning_daily||[], nr=ad.reduce((a,x)=>a+(x.decisions||0),0), raw=ad.reduce((a,x)=>a+(x.raw||0),0);set('decisionCount',`${nr} adaptive log rows · ${raw} raw candidates in last 14 days. ${nr===0?(raw?'Adaptive logs missing or unreadable; expand diagnostics.':'No adaptive decisions recorded in this period; expand diagnostics.'):'Graph shows logged rejection decisions only, not all candidates.'}`); set('liveStatus',!live?'No recent data':l.adaptiveDecision==='suppressed'?'Filtered candidate':l.triggered?(l.score>=0.6?'High AI score':'Suspected barking'):'No candidate'); set('liveTop',d.latest?`Latest classifier: ${l.top||'—'} · ${date(l.end)}`:'Waiting for classifier'); set('scoreText',Number.isFinite(l.score)?(l.score*100).toFixed(1)+'%':'—'); progress('confidenceBar',Number.isFinite(l.score)?l.score:0,1);$('liveStatus').closest('.card').dataset.state=!live?'unknown':l.triggered?'alert':'quiet';timeline(d);updateSensitivity();set('learningNext',lm.busy?'Training the expanded model…':lm.policy!=='v083-window-labels'?'Awaiting expanded model training. If paused, select Train now.':lm.ready?'Model meets strict validation gate. Review shadow results before enabling active filtering.':`Training needs ${Math.max(0,30-(lm.positive_clips||0))} more confirmed and ${Math.max(0,30-(lm.negative_clips||0))} more rejected usable clips. Validation requires at least 30 verified windows across 10 reserved clips per class, zero rejected positive windows and at least 20% negative rejection. Review individual samples below.`);
 set('currentEpisode',dur(d.current_episode)); progress('bar30',d.current_episode,1800); set('thirtyLabel',`${dur(Math.max(0,1800-d.current_episode))} remaining to 30 min`);
 set('episode24',dur(d.episode24)); progress('bar60',d.episode24,3600); set('sixtyLabel',`${dur(Math.max(0,3600-d.episode24))} remaining to 60 min`);
 set('bark24',dur(d.bark24)); set('reviewCounts',`${d.confirmed_count} confirmed · ${d.rejected_count} rejected`);
 set('todayDetected',dur(d.today_bark));set('episodesToday',d.today_count); set('todayEpisodeDetail',`${dur(d.today_episode)} grouped barking time today`); set('longest24',dur(d.longest24)); set('savedClips',d.clip_count); set('sessionStats',`${d.windows.toLocaleString()} logged classification rows`);
 set('effective',['0.2','0.4','0.5','0.5.1'].includes(d.version)?`Recorder reports: threshold ${Math.round((l.threshold||d.config.threshold)*100)}% · ${(l.window||'—')}s window · debug ${(l.debug??d.config.debug)?'on':'off'}`:'Live status file not detected yet; settings still saved for the recorder.');
 set('calState',l.calibration?'Calibration active / test recording':d.config.calibrationUntil>Date.now()/1000?'Calibration requested / waiting for recorder':'Production mode / no active test');
 $('calStart').disabled=!['0.2','0.4','0.5','0.5.1'].includes(d.version)||!live||!!l.calibration||d.config.calibrationUntil>Date.now()/1000; chart('hourlyChart','hourlyAxis',d.hourly,'hour'); chart('dailyChart','dailyAxis',d.daily,'compare');
 applyFlag('flag30','flag30Text',d.longest24>=1800,'No 30-minute candidate in last 24h','30-minute candidate in last 24h');
 applyFlag('flag60','flag60Text',d.episode24>=3600,'Current rolling 24h grouped sum below 60 minutes','Current rolling 24h grouped sum at least 60 minutes');
 applyFlag('flag60b','flag60bText',d.bark24>=3600,'Current rolling 24h positive-window sum below 60 minutes','Current rolling 24h positive-window sum at least 60 minutes'); if(!d.episode_analysis.complete){for(const id of ['flag30Text','flag60Text','flag60bText'])set(id,'Incomplete analysis — not a negative finding');}
 let c=JSON.stringify(d.candidates); if(c!==lastCandidates){ lastCandidates=c; let b=$('candidates'); b.replaceChildren(); d.candidates.forEach(x=>row(b,[date(x.start), date(x.end), dur(x.seconds)])); if(!d.candidates.length) empty(b,3,'No 30-minute candidates in the last 24 hours'); }
 const rf=$('reviewFilter').value,rd=$('reviewDate').value;const shown=d.clips.filter(x=>(rf==='all'||(rf==='calibration'?x.kind==='calibration':x.kind!=='calibration'&&x.review===rf))&&(!rd||(x.start&&localDate(x.start)===rd))); let k=JSON.stringify(shown); if(k!==previous){ previous=k; let b=$('recordings'); b.replaceChildren(); for(let x of shown){ let tr=row(b,[date(x.start), dur(x.seconds), (x.kind==='calibration'?'CALIBRATION · ':'AI candidate · ')+x.reason]); let td=document.createElement('td'); if(x.available){ let bt=document.createElement('button'); bt.textContent='Play'; bt.onclick=()=>{ $('player').src=x.url; $('player').play().catch(()=>{}); set('playing',date(x.start)+' · '+x.name)}; td.append(bt); if(x.kind!=='calibration'){let sample=document.createElement('button');sample.textContent='Detected samples';sample.title='Preview up to eight selected AI-positive windows, not the whole recording';sample.onclick=()=>playSample('player','playing',x);td.append(' ',sample);} let a=document.createElement('a'); a.href=x.url; a.download=x.name; a.className='btn'; a.textContent=' Download'; td.append(a);} else td.textContent=x.purged?'Removed by retention':'Missing file'; if(x.available){let pin=document.createElement('button');pin.textContent=x.protected?'Unprotect':'Protect';pin.onclick=async()=>{if(x.protected&&!confirm('Remove protection from this recording?'))return;try{await post('/api/protect',{session:x.session,name:x.name,protected:!x.protected});previous='';loadRetention();}catch(e){message(String(e))}};td.append(' ',pin);} tr.append(td); let rev=document.createElement('td'); if(x.kind==='calibration'){ rev.textContent='Test only'; } else { let sel=document.createElement('select'); for(let [v,label] of [['unreviewed','Unreviewed'],['confirmed','Contains barking'],['false_positive','False positive'],['test','Test recording']]){ let o=document.createElement('option'); o.value=v; o.textContent=label; sel.append(o);} sel.value=x.review; sel.disabled=!x.available; sel.onchange=async()=>{ try{ await post('/api/review',{session:x.session,name:x.name,status:sel.value}); previous=''; message('Review saved; local model will retrain.');loadStats(); } catch(e){ sel.value=x.review; message(String(e)); } }; rev.append(sel);} tr.append(rev); let hash=document.createElement('td'); hash.textContent=x.sha256?x.sha256.slice(0,12)+'…':'Not recorded'; hash.title=x.sha256; tr.append(hash);} if(!shown.length) empty(b,6,'No matching clips in recent 200'); }
 let e=JSON.stringify(d.events); if(e!==lastEvents){ lastEvents=e; let b=$('events'); b.replaceChildren(); d.events.forEach(x=>row(b,[date(x.utc), x.event, x.detail])); if(!d.events.length) empty(b,3,'No events yet'); }
 if(!$('statsNumber').options.length){ $('statsKind').value='day'; for(const y of d.years){$('statsYear').add(new Option(y,y))};$('statsYear').value=d.local_year;for(let m=1;m<=12;m++)$('statsMonth').add(new Option(m,m));$('statsMonth').value=d.local_month;fillSelect(true);loadStats(); }
}
function renderStats(d){ set('statsGraphTitle',d.period==='day'?'Hourly barking activity':d.period==='week'?'Daily barking activity · selected week':'Daily barking activity · selected month');set('statsLabel',`${d.label} · ${d.period.toUpperCase()} ${d.value} · ${d.episode_analysis.message}`); set('stEpisode',dur(d.episode_seconds)); set('stBark',dur(d.bark_seconds)); set('stEpisodes',d.episode_count); set('stLongest',dur(d.longest_episode)); set('stClips',d.clip_count); set('stClipsLabel',`${d.positive_windows} merged positive intervals`); chart('statsChart','statsAxis',d.chart,d.chart_mode);
 applyFlag('stFlag30','stFlag30Text',d.flags.thirty_min_episode,'No 30-minute episode found in this period','A 30-minute episode candidate exists in this period');
 applyFlag('stFlag60','stFlag60Text',d.flags.sixty_min_episode_sum,'No rolling 24h grouped sum reached 60 minutes','Rolling 24h grouped sum reached 60 minutes');
 applyFlag('stFlag60b','stFlag60bText',d.flags.sixty_min_positive_windows,'No rolling 24h positive-window sum reached 60 minutes','Rolling 24h positive-window sum reached 60 minutes');
}
let statsRequest=0;
async function loadStats(){ const seq=++statsRequest;try{ statsState.kind=$('statsKind').value; statsState.value=Number($('statsNumber').value); const d=await getJSON(`/api/stats?period=${encodeURIComponent(statsState.kind)}&value=${encodeURIComponent(statsState.value)}&year=${$('statsYear').value}&month=${$('statsMonth').value}&view=${$('statsView').value}`); if(seq===statsRequest)renderStats(d);} catch(e){ if(seq!==statsRequest)return;set('statsLabel','Unable to load statistics'); set('error',String(e)); } }
for(const [id,action] of [['learnTrain','train'],['learnShadow','shadow'],['learnActive','active'],['learnOff','off'],['learnRollback','rollback'],['learnReset','reset']]) $(id).onclick=async()=>{if(action==='active'&&!confirm('Active filtering can miss genuine barking. Enable only after reviewing shadow results. Continue?'))return;if(action==='reset'&&!confirm('Reset model? Original audio and reviews are retained.'))return;try{await post('/api/learning',{action});message('Learning control updated.')}catch(e){message(String(e))}};
const retLabels={confirmed:'Contains barking',false_positive:'False positive',unreviewed:'Unreviewed',test:'Test / calibration'};
let retData=null,retDirty=false,retSeq=0;
const bytes=n=>n>=1e9?(n/1e9).toFixed(2)+' GB':n>=1e6?(n/1e6).toFixed(1)+' MB':(n/1000).toFixed(1)+' KB';
for(const [k,label] of Object.entries(retLabels)){let tr=row($('retRules'),[label]);let td=document.createElement('td');let days=document.createElement('input');days.type='number';days.min=1;days.max=36500;days.required=true;days.id='retDays_'+k;td.append(days);tr.append(td);td=document.createElement('td');let chk=document.createElement('input');chk.type='checkbox';chk.id='retCat_'+k;td.append(chk);tr.append(td)}
$('retForm').addEventListener('input',()=>{retDirty=true;$('retClean').disabled=true;});
async function loadRetention(){let seq=++retSeq;try{const d=await getJSON('/api/retention');if(seq!==retSeq)return;retData=d;set('rcProtection',`Evidence hold: ${d.config.hold?'ON':'OFF — evidence at risk'} · Automatic cleanup: ${d.config.enabled?'ON — evidence at risk':'OFF'}`);set('rcDashboardStorage',`Disk free: ${bytes(d.disk_free)} · Evidence hold: ${d.config.hold?'ON':'OFF'} · Cleanup: ${d.config.enabled?'ON':'OFF'}`);set('retAudio',bytes(d.audio_bytes));set('retFree',bytes(d.disk_free));progress('retDiskBar',d.disk_total-d.disk_free,d.disk_total);set('retCounts',Object.entries(d.counts).map(([k,v])=>retLabels[k]+': '+v).join(' · '));set('retEligible',d.eligible_count+' · '+bytes(d.eligible_bytes));set('retCached',`${d.cache_count} cached training clips · ${d.representative_count} retained originals · ${d.protected_count} manually protected`);set('retMessage',d.message+' · '+(d.last_run?date(d.last_run):'No completed cleanup')+' · '+(d.last_cache||'Cache scan pending'));if(!retDirty){$('retEnabled').checked=d.config.enabled;$('retHold').checked=d.config.hold;$('retKeep').value=d.config.keep_examples;for(const k of Object.keys(retLabels)){$('retDays_'+k).value=d.config.days[k];$('retCat_'+k).checked=d.config.categories.includes(k)}}$('retClean').disabled=retDirty||d.config.hold||!d.eligible_count;let b=$('retPreview');b.replaceChildren();for(const x of d.eligible){let bt=document.createElement('button');bt.textContent='Protect';bt.onclick=async()=>{try{await post('/api/protect',{session:x.session,name:x.name,protected:true});loadRetention()}catch(e){set('retMessage',String(e))}};row(b,[date(x.end),retLabels[x.category],x.age_days,bytes(x.bytes),bt])}if(!d.eligible.length)empty(b,5,'No eligible audio');b=$('retBlocked');b.replaceChildren();for(const x of d.blocked)row(b,[date(x.end),retLabels[x.category],x.reason]);if(!d.blocked.length)empty(b,3,'No expired blocked recordings');b=$('retAudit');b.replaceChildren();for(const x of d.audit.slice().reverse())row(b,[date(x.utc),x.action,x.id||'Settings']);if(!d.audit.length)empty(b,3,'No cleanup actions');}catch(e){if(seq===retSeq){set('retMessage',String(e));$('retClean').disabled=true}}}
$('retRefresh').onclick=loadRetention;
$('retForm').onsubmit=async e=>{e.preventDefault();let c={enabled:$('retEnabled').checked,hold:$('retHold').checked,keep_examples:Number($('retKeep').value),days:{},categories:[]};for(const k of Object.keys(retLabels)){c.days[k]=Number($('retDays_'+k).value);if($('retCat_'+k).checked)c.categories.push(k)}if(!confirm('Save retention settings? Enabled categories may permanently lose old WAV audio when cleanup runs. Preserve important evidence first.'))return;try{await post('/api/retention/settings',{config:c,confirm:'SAVE RETENTION'});retDirty=false;loadRetention()}catch(e){set('retMessage',String(e))}};
$('retClean').onclick=async()=>{if(!retData||retDirty||!confirm(`Permanently delete ${retData.eligible_count} audio recordings (${bytes(retData.eligible_bytes)})? This cannot be undone without an external backup.`))return;try{const r=await post('/api/retention/cleanup',{confirm:'DELETE AUDIO',preview_token:retData.preview_token});set('retMessage',r.message);previous='';loadRetention()}catch(e){set('retMessage',String(e))}};

let statsTicks=0;
async function tick(){ try{ let d=await getJSON('/api/status'); renderSummary(d);const l=d.latest||{},r=l.micRMSDBFS,p=l.micPeakDBFS;set('bmMicQuality',Number.isFinite(r)&&Number.isFinite(p)?`RMS ${r.toFixed(1)} dBFS · Peak ${p.toFixed(1)} dBFS${p>=-0.1?' · Full-scale peak warning':''}${d.last_age>15?' · Stale reading':''}`:'No microphone level data');if(++statsTicks%5===0)loadStats();if(statsTicks===1||statsTicks%30===0)loadRetention();} catch(e){ setPill('Dashboard disconnected','bad'); set('error',String(e)); } finally { setTimeout(tick,2000); } }
function modelVersion(v){if(!v||v==='none')return 'No model loaded';let m=String(v).match(/^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})-/);return m?'Model built '+date(`${m[1]}-${m[2]}-${m[3]}T${m[4]}:${m[5]}:${m[6]}Z`):String(v)}
function updateSensitivity(){let v=Number($('threshold').value);set('sensitivityLabel',`${v}% · ${v<=20?'permissive threshold':v<=50?'intermediate threshold':'strict threshold'}`)}
$('threshold').addEventListener('input',updateSensitivity);
document.addEventListener('click',e=>{let b=e.target.closest('.help');if(b){e.preventDefault();set('helpBody',b.dataset.help);$('helpDialog').showModal()}});$('helpClose').onclick=()=>$('helpDialog').close();$('helpDialog').addEventListener('click',e=>{if(e.target===$('helpDialog'))$('helpDialog').close()});

const pageNames={dashboard:'Dashboard & Graphs','recordings-page':'Recordings','settings-page':'Settings','management-page':'Management'};
$('management-page').append($('retentionPanel'),$('learning'),$('history'));const updateLink=document.createElement('a');updateLink.href='/software-updates';updateLink.textContent='Software updates';const updatePanel=document.createElement('p');updatePanel.append(updateLink);$('management-page').prepend(updatePanel);const aiLink=document.createElement('a');aiLink.href='/ai-management';aiLink.textContent='AI Management';const aiPanel=document.createElement('p');aiPanel.append(aiLink);$('management-page').prepend(aiPanel);$('history').hidden=false;
function closeMenu(){ $('pageMenu').hidden=true; $('menuToggle').setAttribute('aria-expanded','false'); }
function showPage(){const key=location.hash.slice(1);const p=['validation-page','evidence-page','recordings-evidence'].includes(key)?'recordings-page':Object.prototype.hasOwnProperty.call(pageNames,key)?key:'dashboard';for(const id of Object.keys(pageNames))$(id).hidden=id!==p;set('pageTitle',pageNames[p]);for(const link of $('pageMenu').querySelectorAll('a')){if(link.dataset.page===p)link.setAttribute('aria-current','page');else link.removeAttribute('aria-current')}if(p==='recordings-page'){const e=['evidence-page','recordings-evidence'].includes(key);$('validation-page').hidden=e;$('evidence-page').hidden=!e;$('rcValidationTab').setAttribute('aria-pressed',String(!e));$('rcEvidenceTab').setAttribute('aria-pressed',String(e));}closeMenu();window.scrollTo(0,0);}
$('menuToggle').onclick=()=>{const open=$('pageMenu').hidden;$('pageMenu').hidden=!open;$('menuToggle').setAttribute('aria-expanded',String(open));if(open)$('pageMenu').querySelector('a').focus()};
$('pageMenu').addEventListener('click',e=>{if(e.target.closest('a')){closeMenu();if(location.hash===e.target.closest('a').hash)showPage()}});
document.addEventListener('click',e=>{if(!e.target.closest('.pageNav'))closeMenu()});document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!$('pageMenu').hidden){closeMenu();$('menuToggle').focus()}});window.addEventListener('hashchange',showPage);$('rcValidationTab').onclick=()=>{location.hash='recordings-page'};$('rcEvidenceTab').onclick=()=>{location.hash='recordings-evidence'};showPage();
function showGraph(){const p=$('graphPeriod').value;$('viewRolling').hidden=p!=='rolling';$('viewRecent').hidden=p!=='recent';$('statistics').hidden=p!=='calendar';if(p==='calendar'&&summaryData)loadStats()}
$('graphPeriod').onchange=showGraph;showGraph();

let evSeq=0,evReady=false;
function evInit(){if(evReady||!summaryData)return;let today=localDate(summaryData.now);if(!today)return;let d=new Date(today+'T12:00:00Z');d.setUTCDate(d.getUTCDate()-6);$('evFrom').value=d.toISOString().slice(0,10);$('evThrough').value=today;$('obsDate').value=today;evReady=true;}
function evQuery(){evInit();let a=$('evFrom').value,b=$('evThrough').value;if(!a||!b||a>b)throw Error('Choose a valid date range');return new URLSearchParams({start:a,end:b}).toString()}
async function evPreview(){let seq=++evSeq;try{let q=evQuery();set('evStatus','Loading selected dates…');let d=await getJSON('/api/evidence?'+q);if(seq!==evSeq)return;set('evUnifiedStatus',d.episode_analysis.message+' · Confirmed-only grouped peak: '+dur(d.confirmed_screening.rolling_grouped_peak_seconds));let s=d.summary,f=d.screening;$('evResults').hidden=false;set('evGrouped',dur(s.grouped_seconds));set('evPositive',dur(s.positive_seconds));set('evConfirmed',dur(s.confirmed_seconds));set('evAudio',`${s.available} / ${s.clips}`);set('evMissing',`${s.missing} missing · ${s.unreviewed_clips} awaiting review`);set('evCandidates',f.episode_30min_count);set('evPeak',dur(f.rolling_positive_peak_seconds));set('evPeakGrouped','Grouped peak: '+dur(f.rolling_grouped_peak_seconds));chart('evChart','evAxis',d.daily.map(x=>({label:x.date,episode:x.grouped_seconds,bark:x.positive_seconds,confirmed:x.confirmed_seconds})),'compare');let ib=$('evIncidentRows');ib.replaceChildren();let candidates=d.episodes.filter(e=>e.candidate_30min);for(let e of candidates.slice(0,200))row(ib,[date(e.start_utc),date(e.end_utc),dur(e.seconds)]);if(!candidates.length)empty(ib,3,'No 30-minute grouped candidates in this range');set('evIncidentCount',`${Math.min(200,candidates.length)} of ${candidates.length} candidates shown; export contains all.`);let tb=$('evInventory');tb.replaceChildren();for(let c of d.clips.slice(0,200)){let link=document.createElement('a');link.textContent=c.name;if(c.available){link.href=c.url;link.download=c.name}else link.removeAttribute('href');row(tb,[date(c.start),c.review,c.integrity,link])}if(!d.clips.length)empty(tb,4,'No recording records in this range');set('evInventoryCount',`${Math.min(200,d.clips.length)} of ${d.clips.length} records shown; export contains all.`);let nb=$('obsRows');nb.replaceChildren();for(let r of d.notes)row(nb,[r.date+' '+r.time,r.minutes??'—',r.note]);if(!d.notes.length)empty(nb,3,'No observations in this range');set('evStatus',`${d.start} through ${d.end} · ${d.timezone} · Evidence hold ${d.evidence_hold?'ON':'OFF'}${d.collection_errors.length?' · Collection errors reported':''} · Preview does not verify checksums.`)}catch(e){if(seq===evSeq){$('evResults').hidden=true;set('evStatus',String(e))}}}
$('evPreview').onclick=evPreview;
for(let id of ['evFrom','evThrough'])$(id).onchange=()=>{evSeq++;$('evResults').hidden=true;$('obsRows').replaceChildren();set('evStatus','Dates changed — preview again.')};
$('evReport').onclick=()=>{try{window.open('/api/evidence/report?'+evQuery(),'_blank','noopener')}catch(e){set('evStatus',String(e))}};
$('evZip').onclick=()=>{try{evQuery();if(!token)throw Error('Dashboard not connected');if(!confirm('Export all finalized recordings and observations in this date range, including rejected/test recordings clearly labeled? The ZIP may be large. No files are changed.'))return;$('evDownloadStart').value=$('evFrom').value;$('evDownloadEnd').value=$('evThrough').value;$('evDownloadToken').value=token;$('evDownloadForm').submit();set('evStatus','Export requested. Check your browser downloads or the new tab for errors.')}catch(e){set('evStatus',String(e))}};
$('disturbanceForm').onsubmit=async e=>{e.preventDefault();try{let m=$('obsMinutes').value;await post('/api/evidence/note',{date:$('obsDate').value,time:$('obsTime').value,minutes:m===''?null:Number(m),note:$('obsText').value});$('obsText').value='';$('obsMinutes').value='';set('obsStatus','Observation saved.');evPreview()}catch(e){set('obsStatus',String(e))}};

tick();
// Integrated target dog validation; no downloadable files or legacy label writes.
(()=>{
const by=id=>document.getElementById(id), node=(tag,text)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;return e};
const labels={T:'Target dog',O:'Other dogs',N:'False positive',U:'Unsure'};
let items=[],saved=new Set(),busy=false,reviewOffset=null;const dirty=new Set();
window.addEventListener('beforeunload',e=>{if(dirty.size){e.preventDefault();e.returnValue='';}});
const localInput=d=>new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16);
by('dvFrom').value=localInput(new Date(1797439317.274628*1000));by('dvMode').addEventListener('change',()=>{if(['historical','active_historical'].includes(by('dvMode').value)){by('dvFrom').value=localInput(new Date(2026,11,1));refresh();}refreshHistory();});by('dvTo').value=localInput(new Date());by('rcEvFrom').value=localInput(new Date(Date.now()-7*86400000));by('rcEvTo').value=localInput(new Date());
function msg(s){by('dvMessage').textContent=s}
function summary(s){by('dvReadiness').textContent=`AI training inventory: ${s.counts.T||0} target · ${s.counts.O||0} other dog · ${s.counts.N||0} no bark · ${s.counts.U||0} unsure / unclassified. AI suggested answers: ${s.suggested_decisions?.yes||0} Yes · ${s.suggested_decisions?.no||0} No · ${s.suggested_decisions?.unsure||0} Unsure. Live shadow is observational only; no suppression or production filtering.`;by('dvTags').textContent=`${s.annotated_clips||0} timestamped clips · `+Object.entries(s.annotations||{}).map(([k,v])=>k+' '+v).join(' · ');const groups={repeated:'Repeated strong',single:'Single strong',possible:'Possible only',audit:'Audit',original:'Original detector'};by('dvStats').textContent=Object.entries(s.cohorts).map(([cohort,counts])=>`${cohort==='development'?'Development (historical + priority + disagreement + AI suggested)':cohort==='independent'?'Independent frozen-model audits':'Fresh validation batches'}: `+(Object.entries(counts).map(([k,v])=>`${groups[k]||k} ${v.T||0} target / ${(v.T||0)+(v.O||0)+(v.N||0)} determinate (${v.U||0} unsure)`).join(' · ')||'none')).join(' | ');}
function health(h){const w=h.v05_shadow||{};by('dvShadowHealth').textContent=`${w.mode==='v05_independent_live'?'v0.5 standalone':'v0.5 live shadow'}: ${w.fresh_running_report?'running / fresh':w.state||'not verified'} · scored ${w.scored_blocks??'—'} · dropped ${w.dropped_blocks??'—'} · errors ${w.errors??'—'} · last scored age ${w.last_scored_age_seconds??'—'} s`;by('rcDashboardHealth').textContent=`Comparison: ${h.comparison?.state||'unavailable'} · BarkPrint: ${h.fresh?'fresh':'not verified fresh'} · ${h.candidate_audio_missing_windows??'—'} missing candidate windows · ${h.audit_audio_missing??'—'} missing audits · daily cap ${h.audio_budget_bytes?h.audio_budget_bytes/1073741824+' GiB':'—'}`;by('dvHealth').textContent=`Acoustic engine: ${h.fresh?'Running · fresh status':h.status+' · not verified fresh'} · ${h.candidate_audio_files??'—'} candidate files · ${h.candidate_audio_missing_windows??'—'} missing windows · ${h.audit_audio_missing??'—'} missing audits · daily limit ${h.audio_budget_bytes?(h.audio_budget_bytes/1073741824).toFixed(0)+' GiB':'—'}`;}
function progress(){by('dvProgress').textContent=`${saved.size} / ${items.length} reviewed in this batch`;}
let refreshSeq=0;
function activity(a){for(const [id,k] of [['dvTotal','total'],['dvEligible','eligible'],['dvReviewed','reviewed']])by(id).textContent=a?.[k]??'—';by('dvPercent').textContent=a?.total?Math.round(100*a.reviewed/a.total)+'%':a?'0%':'—';for(const k in labels)by('dv'+k).textContent=a?.counts?.[k]??'—';by('dvActivityNote').textContent=a?`${a.excluded} not eligible (historical, duplicate or overlaps a prior review). Inventory counts describe fully contained available clips, not distinct barks. Audio hashes are verified when reviewed; queue selection avoids overlap.`+(a.errors.length?' Inventory warnings: '+a.errors.join('; '):''):'Inventory unavailable for this range.';}
async function refresh(force=false){const seq=++refreshSeq;try{const a=new Date(by('dvFrom').value).getTime()/1000,b=new Date(by('dvTo').value).getTime()/1000;if(!Number.isFinite(a)||!Number.isFinite(b)||b<=a)throw Error('Choose a valid date range');const r=await getJSON(`/api/validation/status?start=${a}&end=${b}`);if(seq!==refreshSeq)return;token=r.token;summary(r.summary);health(r.health);activity(r.activity);by('dvAlignment').textContent='Logged BarkPrint candidate windows near markers (1.5s before to 0.5s after): '+(Object.entries(r.alignment||{}).map(([k,v])=>k+' '+v.near_candidate+'/'+v.markers+' ('+v.near_strong+' strong)').join(' · ')||'none')+'. Candidate clips only; proximity is not causation or accuracy.';}catch(e){if(seq===refreshSeq){activity(null);msg('Unable to read validation status: '+String(e))}}}
for(const id of ['dvFrom','dvTo'])by(id).addEventListener('change',()=>{activity(null);refresh()});
by('dvNow').onclick=()=>{by('dvTo').value=localInput(new Date());activity(null);refresh()};
function audioPlayer(r){const a=node('audio');a.controls=true;a.preload='none';a.src=r.audio;a.style.width='100%';a.addEventListener('play',()=>document.querySelectorAll('#recordings-page audio').forEach(x=>{if(x!==a)x.pause()}));return a;}
const soundTags={target:'Target dog sound',other_dog:'Other dog sound',unsure_dog:'Unsure dog sound',wind:'Wind',leaves:'Leaves',water:'Water / Melting snow',birds:'Birds',rooster:'Rooster',aircraft:'Aircraft',vehicles:'Vehicles',machinery:'Machinery',other:'Other sound'};
const eventPrefix='[Sound events v1 (0.1s): ';
function splitNote(raw){raw=raw||'';if(!raw.startsWith(eventPrefix))return {events:[],comment:raw};const end=raw.indexOf('\n');if(end<0||raw[end-1]!==']')return {events:[],comment:raw};const events=raw.slice(eventPrefix.length,end-1).split(';').map(x=>{const m=/^(0|[1-9][0-9]{0,3})=([a-z_]+)$/.exec(x);return m&&Object.hasOwn(soundTags,m[2])?{t:Number(m[1]),tag:m[2]}:null;});if(!events.length||events.length>50||events.some((x,i)=>!x||(i&&x.t<events[i-1].t)))return {events:[],comment:raw};return {events,comment:raw.slice(end+1)};}
function renderHistory(data,bar,label,details){
 const h=data.historical||{},a=data.active_learning||{},n=h.eligible||0,c=h.completed||0,done=h.state==='completed',pct=n?Math.min(100,100*c/n):done?100:0;
 bar.max=100;bar.value=pct;
 const start=Date.parse(h.started||''),end=Date.parse(h.finished||'')||Date.now(),elapsed=(end-start)/1000,rate=elapsed>0?c/elapsed:0;
 const eta=rate>0&&n>c&&h.state==='running'?Math.ceil((n-c)/rate/60):null;
 label.textContent=(h.state||'not started')+' · '+c.toLocaleString()+' / '+n.toLocaleString()+' recordings · '+pct.toFixed(1)+'%'+(rate>0?' · '+(rate*60).toFixed(1)+' clips/min':'')+(eta===null?'':' · estimated '+eta+' min remaining')+' · '+(h.failed||0)+' failed';
 const cts=a.counts||{},secs=h.bark_like_union_seconds;
 details.textContent='Human excerpt labels: '+(a.total||0)+' · target '+(cts.T||0)+' · other dog '+(cts.O||0)+' · noise '+(cts.N||0)+' · unsure '+(cts.U||0)+(typeof secs==='number'?' | AI-screened barking-like coverage '+(secs/60).toFixed(1)+' min (not verified target-dog time)':'');
}

let historyReady=false,activeTotalLast=-1;
function showActiveCounts(a){
 if(!a||!a.counts||a.scope!=='excerpt_only_development')return;
 const vals=['T','O','N','U'].map(k=>a.counts[k]);
 if(vals.some(v=>!Number.isSafeInteger(v)||v<0)||vals.reduce((x,y)=>x+y,0)!==a.total||a.total<activeTotalLast)return;
 activeTotalLast=a.total;
 for(const k of ['T','O','N','U'])by('dvActive'+k).textContent=a.counts[k].toLocaleString();
 by('dvActiveTotal').textContent=a.total.toLocaleString()+' excerpts saved (all dates)';
}

async function refreshHistory(){try{const h=await getJSON('/api/validation/historical-status');renderHistory(h,by('dvHistoryBar'),by('dvHistoryText'),by('dvHistoryLabels'));if(!(h.errors||[]).some(e=>e.component==='active_learning'))showActiveCounts(h.active_learning);historyReady=h.historical?.state==='completed';}catch(e){historyReady=false;by('dvHistoryText').textContent='Historical status unavailable (trusted LAN required).'}finally{const historical=['historical','active_historical'].includes(by('dvMode').value);if(!busy){by('dvLoad').disabled=historical&&!historyReady;by('dvLoad').textContent=by('dvMode').value==='active_historical'?'Load 20 excerpts':'Load 12 unreviewed';}}}
setInterval(refreshHistory,10000);refreshHistory();
function drawActive(){
 const root=by('dvQueue');root.replaceChildren();const i=items.findIndex(r=>!saved.has(r.ticket));
 if(i<0){root.append(node('p','Batch complete. All your answers are saved. Load another batch only when you are ready.'));progress();return;}
 const r=items[i],card=node('div');card.className='card';card.dataset.ticket=r.ticket;
 card.append(node('h3',`${i+1} of ${items.length} · ${new Date(r.start*1000).toLocaleString()}`),node('p','Listen to this short excerpt. Classify the sound you hear, not the entire original recording. Choose Unsure if there are mixed sounds or you cannot identify the dog.'));
 const preview=audioPlayer({...r,audio:r.excerpt});preview.setAttribute('aria-label','Selected historical excerpt');card.append(preview);
 const full=node('details'),head=node('summary','Play full original recording'),audio=audioPlayer(r);full.append(head,audio);card.append(full);
 const box=node('div');box.className='controlRow';const state=node('p','Your answers train a future candidate; they do not change evidence or official statistics.');state.setAttribute('role','status');let saving=false,pending=null;
 const controls=[];const retry=node('button','Retry save');retry.disabled=true;retry.type='button';
 async function submit(label){if(saving||!label||pending&&pending.active_label!==label)return;pending=pending||{ticket:r.ticket,active_label:label};saving=true;dirty.add(r.ticket);preview.pause();audio.pause();for(const b of controls)b.disabled=true;retry.disabled=true;state.textContent='Saving…';
 try{const out=await post('/api/validation/save',pending);saved.add(r.ticket);dirty.delete(r.ticket);summary(out.summary);showActiveCounts(out.active_learning);progress();refreshHistory();drawActive();}
 catch(e){state.textContent='Not saved — '+String(e)+' · Retry save';retry.disabled=false;}finally{saving=false;}}
 for(const [k,v] of [['T','Target dog'],['O','Another dog'],['N','Not barking'],['U','Unsure / mixed']]){const b=node('button',v);b.type='button';b.style.minHeight='48px';b.style.flex='1 1 130px';b.onclick=()=>submit(k);controls.push(b);box.append(b);}
 retry.onclick=()=>{if(pending)submit(pending.active_label)};card.append(box,retry,state);root.append(card);progress();
}

function drawSuggested(){const root=by('dvQueue');root.replaceChildren();const i=items.findIndex(r=>!saved.has(r.ticket));if(i<0){root.append(node('p','Batch complete. Load another batch when ready.'));progress();return;}
const r=items[i],q=r.suggestion,card=node('div');card.className='card';card.dataset.ticket=r.ticket;
card.append(node('h3',`${i+1} of ${items.length} · ${new Date(r.start*1000).toLocaleString()}`));
card.append(node('p','AI suggests a target-like sound. Listen to the excerpt and confirm whether it is the target dog. The model has not been validated against other dogs.'));
const preview=audioPlayer({...r,audio:r.excerpt});preview.setAttribute('aria-label','Suggested sound excerpt');card.append(preview,node('p',`Suggested sound at ${q.offset_seconds.toFixed(1)}s of original; excerpt ${q.excerpt_start_seconds.toFixed(1)}–${q.excerpt_end_seconds.toFixed(1)}s. AI location is approximate.`));
const full=node('details'),head=node('summary','Play full original recording'),audio=audioPlayer(r);audio.setAttribute('aria-label','Full original recording');full.append(head,audio);card.append(full);
const label=node('label','Optional reason if No: '),reason=node('select');reason.setAttribute('aria-label','Optional reason for rejection');for(const [k,v] of [['','Not specified'],['other_dog','Other dog'],['aircraft','Aircraft'],['vehicles','Vehicle'],['wind','Wind'],['leaves','Leaves'],['water','Water'],['birds','Birds'],['rooster','Rooster'],['machinery','Machinery'],['other','Other sound']]){const o=node('option',v);o.value=k;reason.append(o);}label.append(reason);card.append(label);
const box=node('div');box.className='controlRow';const state=node('p','Yes confirms target presence; No rejects this excerpt only (full clip remains unclassified).');state.setAttribute('role','status');let saving=false,pending=null;
const controls=[];async function submit(decision){if(saving||!decision)return;
if(pending&&pending.decision!==decision)return;pending=pending||{ticket:r.ticket,decision,reason:decision==='no'?reason.value:''};
saving=true;dirty.add(r.ticket);preview.pause();audio.pause();reason.disabled=true;for(const b of controls)b.disabled=true;retry.disabled=true;state.textContent='Saving…';
try{const out=await post('/api/validation/save',pending);saved.add(r.ticket);dirty.delete(r.ticket);summary(out.summary);progress();refresh();drawSuggested();}catch(e){state.textContent='Not saved — '+String(e)+' · Retry save (answer retained).';retry.disabled=false;}finally{saving=false;}}
for(const [k,v] of [['yes','Yes — target dog'],['no','No — not target'],['unsure','Unsure']]){const b=node('button',v);b.type='button';b.style.minHeight='48px';b.style.flex='1 1 130px';b.onclick=()=>submit(k);controls.push(b);box.append(b);}
const retry=node('button','Retry save');retry.type='button';retry.disabled=true;retry.onclick=()=>{if(pending)submit(pending.decision)};card.append(box,retry,state);root.append(card);progress();}
function draw(){if(items.length&&items[0].active){drawActive();return;}if(items.length&&items[0].suggestion){drawSuggested();return;}const root=by('dvQueue');root.replaceChildren();for(const [i,r] of items.entries()){
const card=node('div');card.className='card';card.dataset.ticket=r.ticket;card.append(node('h3',`${i+1}. ${new Date(r.start*1000).toLocaleString()} · ${r.seconds} seconds`));const audio=audioPlayer(r);card.append(audio);
const note=node('input');note.type='text';note.maxLength=1000;note.placeholder='Optional notes';note.setAttribute('aria-label','Notes for recording '+(i+1));note.style.margin='8px 0';const parsed=splitNote(r.notes);note.value=parsed.comment;card.append(note);
let events=parsed.events,paintingEvents=false;
const tagBox=node('div'),eventList=node('div'),eventStatus=node('p');tagBox.className='controlRow';tagBox.setAttribute('role','group');tagBox.setAttribute('aria-label','Timestamp sound events');eventStatus.className='tiny';eventStatus.setAttribute('role','status');card.append(node('p','Click a sound when you hear it. Markers use playback time (approximate, not sound duration).'),tagBox,eventStatus,eventList);
function eventHeader(es=events){return es.length?eventPrefix+[...es].sort((a,b)=>a.t-b.t).map(x=>x.t+'='+x.tag).join(';')+']\n':'';}
function payloadNote(){return eventHeader()+note.value;}
function maxTime(){return Number.isFinite(audio.duration)?Math.floor(audio.duration*10+1e-7):null;}
function eventEdit(next){if(next.length>50||eventHeader(next).length+note.value.length>1000){eventStatus.textContent='Marker not changed: limit 50 markers or 1000 combined characters. Shorten notes or remove an earlier marker.';return false;}events=next.sort((a,b)=>a.t-b.t);paintEvents();scheduleEdit();return true;}
function paintEvents(){paintingEvents=true;eventList.replaceChildren();note.maxLength=Math.max(0,1000-eventHeader().length);eventStatus.textContent=events.length+' timestamped markers · '+payloadNote().length+'/1000 characters';for(const x of events){const row=node('div');row.className='controlRow';const t=node('input');t.type='number';t.min='0';t.step='0.1';t.max=String((maxTime()??Math.floor(r.seconds*10))/10);t.value=(x.t/10).toFixed(1);t.style.width='7em';t.setAttribute('aria-label','Adjust '+soundTags[x.tag]+' timestamp in seconds');t.onchange=()=>{if(paintingEvents)return;const n=t.valueAsNumber,m=maxTime();if(!Number.isFinite(n)||n<0||n*10>(m??Math.floor(r.seconds*10))+1e-7){t.value=(x.t/10).toFixed(1);eventStatus.textContent='Enter a position within the recording.';return;}const next=events.map(y=>y===x?{...y,t:Math.round(n*10)}:y);if(!eventEdit(next))t.value=(x.t/10).toFixed(1);};const jump=node('button','Replay');jump.type='button';jump.onclick=()=>{if(audio.readyState<1){eventStatus.textContent='Start playback once to load audio.';return;}audio.currentTime=Math.max(0,x.t/10-1);audio.play().catch(()=>{eventStatus.textContent='Positioned; press Play.';});};const del=node('button','Remove');del.type='button';del.setAttribute('aria-label','Remove '+soundTags[x.tag]+' at '+(x.t/10).toFixed(1)+' seconds');del.onclick=()=>eventEdit(events.filter(y=>y!==x));row.append(node('span',soundTags[x.tag]+' · seconds'),t,jump,del);eventList.append(row);}paintingEvents=false;}
for(const [tag,label] of Object.entries(soundTags)){const b=node('button',label);b.type='button';b.onclick=()=>{const m=maxTime();if(m===null||audio.readyState<1||!Number.isFinite(audio.currentTime)){eventStatus.textContent='Start playback first, then mark the sound.';return;}const t=Math.max(0,Math.min(m,Math.round(audio.currentTime*10)));eventEdit([...events,{t,tag}]);};tagBox.append(b);}paintEvents();
const buttons=node('div');buttons.className='controlRow';const state=node('p',r.label?'Saved: '+labels[r.label]:'Not reviewed');state.className='tiny';state.setAttribute('role','status');let saving=false,chosen=r.label||null,committedLabel=chosen,committedNote=r.notes||'',timer=null;
if(chosen)saved.add(r.ticket);
function paint(){for(const btn of buttons.children){const on=btn.dataset.label===chosen;btn.setAttribute('aria-pressed',String(on));btn.style.background=on?'#dcefe7':'';btn.style.color=on?'#14543a':'';}}
function mark(){if(saving||chosen!==committedLabel||payloadNote()!==committedNote)dirty.add(r.ticket);else dirty.delete(r.ticket);}
async function persist(){clearTimeout(timer);timer=null;if(saving)return;if(!chosen){mark();state.textContent='Unsaved markers or note — choose a classification';return;}if(chosen===committedLabel&&payloadNote()===committedNote){mark();state.textContent='Saved: '+labels[chosen];return;}
const k=chosen,n=payloadNote();if(n.length>1000){mark();state.textContent='Not saved — combined markers and note exceed 1000 characters.';return;}saving=true;mark();state.textContent='Saving…';let ok=false;
try{const out=await post('/api/validation/save',{ticket:r.ticket,label:k,notes:n});committedLabel=k;committedNote=n;saved.add(r.ticket);progress();summary(out.summary);refresh();ok=true;}
catch(e){state.textContent='Not saved — '+String(e)+' · click Retry save';}
finally{saving=false;mark();if(ok){if(dirty.has(r.ticket)){state.textContent='Unsaved changes — saving…';timer=setTimeout(persist,150);}else state.textContent='Saved: '+labels[chosen];}}}
for(const [k,v] of Object.entries(labels)){const b=node('button',v);b.type='button';b.dataset.label=k;b.onclick=()=>{chosen=k;paint();mark();audio.pause();persist();};buttons.append(b)}paint();
function scheduleEdit(){mark();clearTimeout(timer);if(chosen){state.textContent='Unsaved changes — saving…';timer=setTimeout(persist,450);}else state.textContent='Unsaved markers or note — choose a classification';}
note.addEventListener('input',scheduleEdit);
note.addEventListener('blur',()=>{if(chosen&&dirty.has(r.ticket))persist();});
const retry=node('button','Retry save');retry.type='button';retry.onclick=persist;card.append(buttons,retry,state);root.append(card)}progress();}
async function loadQueue(reviewed=false,offset=0){if(busy)return;if(dirty.size){msg('Unsaved edits remain. Finish saving or choose a classification before loading another batch.');return;}if(items.length>saved.size&&!confirm('Replace the current queue? Saved reviews are retained.'))return;busy=true;for(const id of ['dvLoad','dvReviewedLoad','dvReviewedNext'])by(id).disabled=true;msg('Selecting and verifying recordings…');try{const start=new Date(by('dvFrom').value).getTime()/1000,end=new Date(by('dvTo').value).getTime()/1000;if(!Number.isFinite(start)||!Number.isFinite(end)||end<=start)throw Error('Choose a valid date range');const out=await getJSON(`/api/validation/${reviewed?'reviewed':'queue'}?start=${start}&end=${end}&offset=${offset}&mode=${encodeURIComponent(by('dvMode').value)}`);if(dirty.size){msg('New edits appeared; finish saving before replacing this queue.');return;}token=out.token;items=out.items;saved=new Set();reviewOffset=reviewed?out.next_offset:null;draw();summary(out.summary);health(out.health);refresh();msg((items.length?(reviewed?'Edit saved notes and classifications.':items[0]?.active?'AI-selected short excerpts. Classify the sound you hear.':items[0]?.suggestion?'AI-selected development batch. Listen to the highlighted excerpt and answer Yes / No / Unsure.':'Listen and classify each recording.'):'No eligible recordings in this range.')+(out.errors.length?' Inventory warnings: '+out.errors.join('; '):''))}catch(e){msg(String(e))}finally{busy=false;by('dvLoad').disabled=['historical','active_historical'].includes(by('dvMode').value)&&!historyReady;by('dvReviewedLoad').disabled=false;by('dvReviewedNext').disabled=reviewOffset===null}}
by('dvLoad').onclick=()=>loadQueue();by('dvReviewedLoad').onclick=()=>loadQueue(true);by('dvReviewedNext').onclick=()=>{if(reviewOffset!==null)loadQueue(true,reviewOffset)};
by('dvImport').onclick=async()=>{if(busy||dirty.size){msg('Finish saving current edits first.');return;}busy=true;by('dvImport').disabled=true;msg('Verifying historical labels against original files…');try{const r=await post('/api/validation/import',{});summary(r.summary);refresh();msg(`Imported ${r.imported}; already present ${r.already_present}; skipped ${r.skipped.length}. ${r.skipped.join('; ')}`)}catch(e){msg(String(e))}finally{busy=false;by('dvImport').disabled=false}};
by('dvNext').onclick=()=>{const next=Array.from(by('dvQueue').children).find(c=>!saved.has(c.dataset.ticket));if(next){next.scrollIntoView({behavior:'smooth',block:'center'});next.querySelector('audio').focus()}else msg('All recordings in this batch reviewed. Load another batch if needed.');};
let evOffset=null,evBusy=false;
function shadowEvidence(r){const s=r.shadow_timeline||{},a=r.independent_audit||{},c=s.counts||{};by('rcShadowSummary').textContent=`${s.total_leads??0} provisional leads · v0.5-only ${c.v05_only||0} · v0.4-only ${c.v04_only||0} · both ${c.both||0} · standalone v0.5 ${c.v05_standalone||0} · v0.5-only without indexed audio ${c.v05_only_unlinked||0}. `+(s.errors||[]).join('; ');by('rcShadowRows').replaceChildren();for(const x of s.leads||[]){by('rcShadowRows').append(node('p',`${new Date(x.start*1000).toLocaleString()} – ${new Date(x.end*1000).toLocaleTimeString()} · ${x.windows} strong windows · ${x.window_union_seconds.toFixed(2)} s detector-positive union (not barking duration) · ${x.unlinked_windows} unlinked`))}by('rcAuditResults').textContent=Object.entries(a.counts||{}).map(([k,v])=>`${k}: ${v.clips} verified clips · v0.4 strong ${v.v04_strong} / ${v.v04_evaluated??v.clips} comparison clips · v0.5 strong ${v.v05_strong} (standalone ${v.standalone_v05_strong??0}/${v.standalone_clips??0})`).join('\n')+'\nExcluded: '+JSON.stringify(a.excluded||{})+'\n'+(a.note||'Not evaluated');}
async function evidence(offset=0){if(evBusy)return;evBusy=true;by('rcEvNext').disabled=true;by('rcEvLoad').disabled=true;by('rcEvRows').replaceChildren();by('rcEvStatus').textContent='Verifying originals…';try{const a=new Date(by('rcEvFrom').value).getTime()/1000,b=new Date(by('rcEvTo').value).getTime()/1000;if(!Number.isFinite(a)||!Number.isFinite(b)||b<=a)throw Error('Choose a valid date range');const r=await getJSON(`/api/validation/evidence?start=${a}&end=${b}&offset=${offset}`);shadowEvidence(r);evOffset=r.next_offset;by('rcEvNext').disabled=evOffset===null;by('rcEvStatus').textContent=`${r.total_labeled} target-labeled clips in range · ${r.items.length} verified on this page · ${r.unavailable.length} unavailable or mismatched on this page · ${Math.round(r.coverage_seconds)} seconds of recording coverage on this page (NOT barking duration).`+(r.errors.length?' Inventory warnings: '+r.errors.join('; '):'');let last=null;for(const x of r.items){if(last!==null&&x.start>last)by('rcEvRows').append(node('p',`Unknown coverage gap: ${Math.round(x.start-last)} seconds`));last=Math.max(last??x.end,x.end);const c=node('div');c.className='card';c.append(node('h3',`${new Date(x.start*1000).toLocaleString()} – ${new Date(x.end*1000).toLocaleTimeString()}`),node('p',`${x.origin==='dashboard'?'Dashboard review':'Historical development review'} · SHA-256 verified`),audioPlayer(x),node('p',x.notes||'No review notes'));by('rcEvRows').append(c)}}catch(e){by('rcEvStatus').textContent=String(e)}finally{evBusy=false;by('rcEvLoad').disabled=false}}
by('rcEvLoad').onclick=()=>evidence();by('rcEvNext').onclick=()=>{if(evOffset!==null)evidence(evOffset)};for(const id of ['rcEvFrom','rcEvTo'])by(id).onchange=()=>{evOffset=null;by('rcEvNext').disabled=true;by('rcEvRows').replaceChildren();by('rcEvStatus').textContent='Date range changed; load again.'};
by('dvHealthRefresh').onclick=refresh;window.addEventListener('hashchange',()=>{document.querySelectorAll('#recordings-page audio').forEach(a=>a.pause());if(['#validation-page','#recordings-page','#recordings-evidence','#evidence-page'].includes(location.hash))refresh()});refresh();setInterval(()=>{if(!by('recordings-page').hidden&&!by('validation-page').hidden)refresh();else getJSON('/api/validation/status').then(r=>health(r.health)).catch(()=>{});},60000);
})();

</script><script>''' + management_web.SCRIPT + r'''</script></body></html>'''


def record(history, live, now=None):
    now=time.time() if now is None else now
    kept=[r for r in history if now-30*86400<=r['time']<=now][-43199:]
    r,p=live.get('micRMSDBFS'),live.get('micPeakDBFS')
    if live.get('micState')!='signal_present' or not all(type(v) in (int,float) and math.isfinite(v) and -200<=v<=0 for v in (r,p)) or r>p:return kept
    if kept and now-kept[-1]['time']<60:return kept
    return kept+[dict(time=now,rms=r,peak=p)]

def mic_summary(history,now=None):
    now=time.time() if now is None else now
    recent=[r for r in history if now-86400<=r['time']<=now]
    n=len(recent)
    return dict(samples=n,full_scale_windows=sum(r['peak']>=-.1 for r in recent),median_rms=sorted(r['rms'] for r in recent)[n//2] if n else None,latest_age=round(now-recent[-1]['time'],1) if n else None,note='Snapshots of recorder-reported levels, not continuous coverage, clipping fraction or SNR.')


# v2.0 candidate: bounded, private telemetry and read-only production status.
PRODUCTION_MODEL='f6c4e63b3852739da14083731ae8e46629546dfd51ebcf7a946e583c321a009b'

def production_private():
    import stat
    p=Path.home()/'.barkmonitor-production-v20'
    p.mkdir(mode=0o700,exist_ok=True)
    st=p.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode&0o077:raise ValueError('Unsafe telemetry directory')
    return p

def production_read(p,default):
    if p.is_symlink() or not p.is_file() or p.stat().st_size>16*1024*1024:return default
    try:return json.loads(p.read_text())
    except (OSError,ValueError):return default

def microphone_history_loop(store):
    while True:
        try:
            data=store.snapshot();live=data.get('latest') or {};now=time.time();updated=ts(live.get('updated'))
            if updated is not None and 0<=now-updated<=15:
                p=production_private()/'mic-history.json'
                history=production_read(p,[])
                if not isinstance(history,list):raise ValueError('Invalid history')
                if p.is_symlink():raise ValueError('Unsafe telemetry file')
                next_history=record(history,live,now)
                if next_history!=history:atomic_json(p,next_history)
        except Exception as e:print('Microphone telemetry:',str(e)[:150],flush=True)
        time.sleep(60)

def verified_prediction(root,c,pred):
    if not isinstance(pred,dict) or not pred:return {}
    s=pred.get('score')
    if type(s) not in (float,int) or not math.isfinite(s) or not 0<=s<=1:return {}
    category='Likely noise' if s<=.05 else 'Likely bark' if s>=.95 else 'Uncertain'
    if pred.get('category')!=category or pred.get('sha256')!=c.get('sha256') or pred.get('apple_peak')!=c.get('apple_peak'):return {}
    sid,n=c.get('session',''),c.get('name','')
    if not SESSION.fullmatch(sid) or not CLIP.fullmatch(n):return {}
    f=root/sid/n
    try:
        if any(x.is_symlink() for x in (root,f.parent,f)) or not f.is_file():return {}
        st=f.stat()
        if pred.get('stat')!=[st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns]:return {}
    except OSError:return {}
    return pred

def production_page(store):
    import html
    from collections import Counter
    esc=lambda x:html.escape(str(x),quote=True)
    try:history=mic_summary(production_read(production_private()/'mic-history.json',[]))
    except Exception:history={'status':'Unavailable'}
    base=Path.home()/'.barkmonitor-control-v04'/'yamnet-v041'/'episode-review-v01'
    ep,ens={},{}
    if not any(p.is_symlink() for p in (base,base.parent,base.parent.parent)):
        ep=production_read(base/'latest.json',{});ens=production_read(base/'ensemble-latest.json',{})
    counts=Counter();errors=Counter();labels=reviews(store.root)
    valid=ens.get('model')==PRODUCTION_MODEL and ens.get('shadow_only') is True and isinstance(ens.get('clips'),dict)
    for c in ep.get('clips',[]):
        counts['Indexed']+=1;sid,n=c.get('session',''),c.get('name','')
        pred=verified_prediction(store.root,c,ens['clips'].get(sid+'/'+n)) if valid else {}
        if not pred:counts['Unscored or stale']+=1;continue
        cat=pred['category'];counts[cat]+=1
        status=labels.get((sid,n),{}).get('status','unreviewed')
        if status=='confirmed' and cat=='Likely noise':errors['Confirmed bark routed to noise']+=1
        if status=='false_positive' and cat=='Likely bark':errors['Confirmed noise routed to bark']+=1
    def table(d):return '<table>'+''.join('<tr><th>'+esc(k)+'</th><td>'+esc(v)+'</td></tr>' for k,v in d.items())+'</table>'
    return ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>BarkMonitor production status</title><style>body{font:16px system-ui;max-width:900px;margin:24px auto;padding:12px;background:#edf1f5;color:#162b3a}section{background:white;padding:18px;border-radius:10px;margin:12px 0}table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:8px;border-bottom:1px solid #ddd}</style><a href="/">Dashboard</a> · <a href="/ai-review">AI review</a> · <a href="/#evidence-page">Evidence</a><h1>Production readiness</h1><section><h2>AI coverage</h2><p>Frozen model identity and shadow policy: '+esc('Verified' if valid else 'Unavailable or invalid')+'</p>'+table(dict(counts))+'<p>Stat and index checksum agreement does not re-hash the original WAV. These are review classifications, not independent accuracy.</p></section><section><h2>Human and AI disagreements</h2>'+table(dict(errors) or {'Status':'No disagreements reported among matched scores; coverage may be incomplete'})+'</section><section><h2>Microphone — last 24 hours</h2>'+table(history)+'<p>Sampling begins after this dashboard starts; no historical values are reconstructed.</p></section></html>').encode()

def operational_review():
    """Read-only local AI index. No access to model weights or administrative actions."""
    import html
    from collections import Counter
    esc=lambda x:html.escape(str(x),quote=True)
    base=Path.home()/'.barkmonitor-control-v04'/'yamnet-v041'/'episode-review-v01'
    def load(name):
        p=base/name
        if any(x.is_symlink() for x in (base,base.parent,base.parent.parent,p)) or not p.is_file() or p.stat().st_size>16*1024*1024:return {}
        try:return json.loads(p.read_text())
        except (OSError,ValueError):return {}
    idx=load('latest.json');shadow=load('ensemble-latest.json')
    items=shadow.get('clips',{}) if isinstance(shadow,dict) and shadow.get('model')==PRODUCTION_MODEL and shadow.get('shadow_only') is True else {}
    if not isinstance(items,dict):items={}
    counts=Counter(); rows=[]
    root=Path.home()/'BarkMonitor'; rev=reviews(root)
    for c in idx.get('clips',[]):
        sid,n=c.get('session',''),c.get('name','')
        if not SESSION.fullmatch(sid) or not CLIP.fullmatch(n):continue
        pred=items.get(sid+'/'+n,{})
        pred=verified_prediction(root,c,pred)
        category=pred.get('category','Not analyzed');score=pred.get('score');status=rev.get((sid,n),{}).get('status','unreviewed')
        counts[category]+=1
        rows.append((score if isinstance(score,(float,int)) and math.isfinite(score) else -1,c,sid,n,status,category,pred))
    rows.sort(key=lambda x:(x[4]=='unreviewed',x[0],x[1].get('start',0)),reverse=True)
    b=['<!doctype html><html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>AI review — BarkMonitor 2.0 RC1</title><style>body{font:15px system-ui;background:#edf1f5;color:#162b3a;max-width:1200px;margin:24px auto;padding:12px}section{background:white;padding:16px;border-radius:10px;margin:12px 0}table{border-collapse:collapse;width:100%}td,th{padding:8px;border-bottom:1px solid #ddd;text-align:left}small{color:#506477}</style><a href="/">Dashboard</a><h1>AI recording review</h1><section><b>Shadow mode only</b> · No recording suppression or evidence deletion. Low-ranked and unscored clips remain available in the original dashboard. Human labels take precedence. AI scores are not calibrated probabilities.</section>']
    b.append('<section><h2>Coverage</h2><p>'+esc(dict(counts))+'</p><p>Model: '+esc(shadow.get('model','Not available'))+' · Last index update: '+esc(iso(shadow.get('generated')) if isinstance(shadow.get('generated'),(int,float)) else 'Not available')+'</p><p>Reserved, active and deferred clips are excluded from this AI queue; use the original recording history for those clips.</p></section><section><h2>Prioritized review (up to 500 recordings)</h2><table><tr><th>Time</th><th>Human review</th><th>AI category</th><th>Apple peak</th><th>Ensemble score</th><th>Audio</th></tr>')
    for score,c,sid,n,status,category,pred in rows[:500]:
        a=c.get('apple_peak'); b.append('<tr><td>'+esc(iso(c['start']))+'</td><td>'+esc(status)+'</td><td>'+esc(category)+'</td><td>'+esc(f'{a:.3f}' if isinstance(a,(int,float)) else '—')+'</td><td>'+esc(f'{score:.3f}' if score>=0 else '—')+'</td><td><a href="/audio/'+quote(sid)+'/'+quote(n)+'">Listen</a></td></tr>')
    return (''.join(b)+'</table></section><p>For evidence export, use the existing Evidence page in the main dashboard. This ranking is not a legal determination.</p></html>').encode()

class Handler(BaseHTTPRequestHandler):
    def valid_host(self):
        host = self.headers.get('Host', '')
        if host not in self.server.allowed_hosts:
            self.send_error(403)
            return False
        return True

    def do_GET(self):
        if not self.valid_host():
            return
        parsed = urlsplit(self.path)
        path = parsed.path
        if lan_updates_get(self,path): return
        if ai_get(self,path): return
        if management_web.get(self,path,parsed.query): return
        if path == '/management': return management_web.page(self)
        if path == '/production':
            try:return self.send_bytes(production_page(self.server.store),'text/html; charset=utf-8')
            except Exception:return self.send_error(503,'Production status unavailable')
        if path == '/ai-review':
            try: return self.send_bytes(operational_review(), 'text/html; charset=utf-8')
            except Exception: return self.send_error(503, 'AI review index unavailable')
        if path == '/':
            return self.send_bytes(HTML.encode(), 'text/html; charset=utf-8')
        if path in ('/api/evidence','/api/evidence/report'):
            try:
                q=parse_qs(parsed.query);d=evidence_snapshot(self.server.store,q['start'][0],q['end'][0])
                if path.endswith('/report'):
                    return self.send_bytes(report_html(d).encode('utf-8'),'text/html; charset=utf-8')
                return self.send_bytes(json.dumps(d,ensure_ascii=False,allow_nan=False).encode('utf-8'),'application/json')
            except (ValueError,KeyError,TypeError,OverflowError) as e: self.send_error(400,str(e));return
            except OSError as e: self.send_error(500,str(e));return
        if path=='/api/validation/historical-status':
            if not ai_admin(self) or self.headers.get('Sec-Fetch-Site') in ('cross-site','same-site'):return self.send_error(403)
            return self.send_bytes(json.dumps(rc20_aggregate(Path.home()),allow_nan=False).encode(),'application/json')
        if path in ('/api/validation/status','/api/validation/queue','/api/validation/evidence','/api/validation/reviewed') or path.startswith(('/validation-audio/','/validation-excerpt/')):
            try:
                dv=self.server.store.dog_validation
                if path.startswith(('/validation-audio/','/validation-excerpt/')):
                    ticket=path.rsplit('/',1)[-1]
                    if not re.fullmatch(r'[A-Za-z0-9_-]{32}',ticket):raise ValueError('Invalid audio ticket')
                    if path.startswith('/validation-excerpt/') and (not ai_admin(self) or self.headers.get('Sec-Fetch-Site') in ('cross-site','same-site')):return self.send_error(403)
                    if dv.ticket(ticket).get('queue_mode')=='active_historical' and (not ai_admin(self) or self.headers.get('Sec-Fetch-Site') in ('cross-site','same-site')):return self.send_error(403)
                    raw=(dv.excerpt(ticket) if path.startswith('/validation-excerpt/') else dv.audio(ticket));size=len(raw);a=0;b=size-1;code=200
                    r=self.headers.get('Range')
                    if r:
                        m=re.fullmatch(r'bytes=(\d*)-(\d*)',r)
                        if not m or not any(m.groups()):return self.send_error(416)
                        if m[1]:a=int(m[1]);b=min(b,int(m[2])) if m[2] else b
                        else:a=max(0,size-int(m[2]))
                        if a>b:return self.send_error(416)
                        code=206
                    self.send_response(code);self.send_header('Content-Type','audio/wav');self.send_header('Content-Length',str(b-a+1));self.send_header('Accept-Ranges','bytes');self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff')
                    if code==206:self.send_header('Content-Range',f'bytes {a}-{b}/{size}')
                    self.end_headers();self.wfile.write(raw[a:b+1]);return
                q=parse_qs(parsed.query)
                if path.endswith('/queue') and q.get('mode',['balanced'])[0] in ('suggested','historical','active_historical') and (not ai_admin(self) or self.headers.get('Sec-Fetch-Site') in ('cross-site','same-site')):return self.send_error(403)
                result=dv.status() if path.endswith('/status') else dv.evidence(float(q['start'][0]),float(q['end'][0]),int(q.get('offset',['0'])[0])) if path.endswith('/evidence') else {} if path.endswith('/reviewed') else dv.queue(float(q['start'][0]),float(q['end'][0]),mode=q.get('mode',['balanced'])[0])
                if path.endswith('/reviewed'):
                    result=dv.reviewed(float(q['start'][0]),float(q['end'][0]),int(q.get('offset',['0'])[0]))
                if path.endswith('/status') and ('start' in q or 'end' in q):
                    result['activity']=dv.range_activity(float(q['start'][0]),float(q['end'][0]))
                return self.send_bytes(json.dumps(dict(result,token=self.server.token),allow_nan=False).encode(),'application/json')
            except (ValueError,KeyError,TypeError,OSError,wave.Error,EOFError,OverflowError) as e:
                if path.endswith('/queue'):return management_web.send(self,{'error':str(e)[:300]},409)
                return self.send_error(400,str(e))
        if path == '/api/status':
            try:
                return self.send_bytes(json.dumps(dict(self.server.store.snapshot(), token=self.server.token), allow_nan=False).encode(), 'application/json')
            except Exception as e:
                self.send_error(500, str(e))
                return
        if path == '/api/retention':
            try:
                with self.server.store.lock:
                    r=self.server.store.retention.plan(self.server.store._collect())
                # Send a digest of all eligible IDs, rather than requiring a huge POST.
                r['preview_token']=hashlib.sha256(json.dumps(sorted(x['id'] for x in r['eligible'])).encode()).hexdigest()
                r['eligible_count']=len(r['eligible']); r['eligible_bytes']=sum(x['bytes'] for x in r['eligible']); r['blocked_count']=len(r['blocked'])
                r['eligible']=r['eligible'][:100]; r['blocked']=r['blocked'][:100]
                return self.send_bytes(json.dumps(r,allow_nan=False).encode(),'application/json')
            except Exception as e: self.send_error(500,str(e)); return
        if path == '/api/stats':
            try:
                q = parse_qs(parsed.query)
                period = q.get('period', ['day'])[0]
                value = int(q.get('value', ['1'])[0])
                data = self.server.store.stats(period, value,q.get('year',[None])[0],q.get('month',[None])[0],q.get('view',['screened'])[0])
                return self.send_bytes(json.dumps(data, allow_nan=False).encode(), 'application/json')
            except Exception as e:
                self.send_error(400, str(e))
                return
        if path.startswith('/window-audio/'):
            parts=unquote(path).split('/')
            try:
                q=parse_qs(parsed.query)
                if len(parts)!=4: raise ValueError('Invalid path')
                return self.send_bytes(single_window_audio(self.server.store,parts[2],parts[3],[float(q['start'][0]),float(q['end'][0])],context=q.get('context',['0'])[0]=='1'),'audio/wav')
            except (ValueError,KeyError,TypeError,OSError,wave.Error,OverflowError) as e: self.send_error(400,str(e));return
        if path.startswith('/training-audio/'):
            parts=unquote(path).split('/')
            try:
                if len(parts)!=4: raise ValueError('Invalid recording')
                q=parse_qs(parsed.query); idx=int(q['index'][0]) if 'index' in q else None
                return self.send_bytes(training_preview(self.server.store,parts[2],parts[3],idx),'audio/wav')
            except (ValueError,KeyError,TypeError,OSError,wave.Error,OverflowError) as e:
                self.send_error(400,str(e));return
        if path.startswith('/audio/'):
            parts = unquote(path).split('/')
            if len(parts) != 4 or not SESSION.fullmatch(parts[2]) or not CLIP.fullmatch(parts[3]):
                self.send_error(404)
                return
            with self.server.store.lock:
                s = self.server.store.sessions.get(parts[2])
                closed = s.clips()[0] if s else []
                if not any(c['name'] == parts[3] for c in closed):
                    self.send_error(404)
                    return
            p = self.server.store.root / parts[2] / parts[3]
            if not p.is_file() or p.is_symlink() or p.parent.is_symlink():
                self.send_error(404)
                return
            try:
                with p.open('rb') as f:
                    size = os.fstat(f.fileno()).st_size
                    start = 0
                    end = size - 1
                    code = 200
                    r = self.headers.get('Range')
                    if r:
                        m = re.fullmatch(r'bytes=(\d*)-(\d*)', r)
                        if not m or not any(m.groups()):
                            self.send_error(416)
                            return
                        if m[1]:
                            start = int(m[1])
                            end = min(end, int(m[2])) if m[2] else end
                        else:
                            start = max(0, size - int(m[2]))
                        if start > end:
                            self.send_response(416)
                            self.send_header('Content-Range', f'bytes */{size}')
                            self.end_headers()
                            return
                        code = 206
                    self.send_response(code)
                    self.send_header('Content-Type', 'audio/wav')
                    self.send_header('Accept-Ranges', 'bytes')
                    self.send_header('Content-Length', str(end - start + 1))
                    self.send_header('Cache-Control', 'no-store')
                    if code == 206:
                        self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
                    self.end_headers()
                    f.seek(start)
                    left = end - start + 1
                    while left > 0:
                        b = f.read(min(left, 65536))
                        if not b:
                            break
                        self.wfile.write(b)
                        left -= len(b)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except OSError:
                pass
            return
        self.send_error(404)

    def do_POST(self):
        if not self.valid_host():
            return
        if lan_updates_post(self,self.path): return
        if ai_post(self,self.path): return
        if management_web.post(self,self.path): return
        if self.path == '/api/evidence/export':
            return self.export_evidence()
        host = self.headers.get('Host', '')
        if self.headers.get('Origin') != 'http://' + host or not secrets.compare_digest(self.headers.get('X-BarkMonitor-Token', '').encode('utf-8'), self.server.token.encode('ascii')):
            self.send_error(403)
            return
        if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
            self.send_error(415)
            return
        try:
            if self.path in ('/api/validation/save','/api/validation/import'):
                if self.headers.get('Sec-Fetch-Site') not in (None,'same-origin') or self.headers.get_all('Transfer-Encoding',[]) or len(self.headers.get_all('Content-Length',[]))!=1:
                    return self.send_error(403)
            n = int(self.headers.get('Content-Length', '0'))
            if not 0 < n <= 8192:
                raise ValueError('Invalid request length')
            data = json.loads(self.rfile.read(n))
            root = self.server.store.root
            if not isinstance(data, dict):
                raise ValueError('Expected object')
            if self.path in ('/api/validation/save','/api/validation/import'):
                dv=self.server.store.dog_validation
                if self.path.endswith('/save') and ('decision' in data or 'reason' in data or 'active_label' in data) and not ai_admin(self):return self.send_error(403)
                result=dv.save(data) if self.path.endswith('/save') else dv.import_prior()
                return self.send_bytes(json.dumps(result,allow_nan=False).encode(),'application/json')
            with self.server.store.lock:
                cfg = config(root)
                if self.path == '/api/experiment':
                    self.server.store.experiment.start()
                elif self.path == '/api/forest-fit':
                    self.server.store.forest.start()
                elif self.path == '/api/forest-fallback':
                    with self.server.store.forest.lock:
                        if self.server.store.forest.busy: raise ValueError('RF18 fit is running')
                        src=root/RF_FILE
                        if src.is_file():
                            hist=root/'adaptive-forest-history'; hist.mkdir(exist_ok=True)
                            src.replace(hist/('disabled-'+secrets.token_hex(8)+'.json'))
                elif self.path == '/api/sample-label':
                    save_sample_label(self.server.store,data)
                elif self.path == '/api/evidence/note':
                    add_evidence_note(root,data)
                elif self.path == '/api/settings':
                    t = float(data['threshold'])
                    gap = float(data['gap'])
                    debug = data['debug']
                    if not 0.05 <= t <= 0.95 or not 1 <= gap <= 120 or type(debug) is not bool:
                        raise ValueError('Invalid settings')
                    cfg.update(threshold=t, gap=gap, debug=debug)
                    atomic_json(root / 'settings-v02.json', cfg)
                elif self.path == '/api/calibration':
                    if type(data['start']) is not bool:
                        raise ValueError('Invalid calibration request')
                    if data['start'] and cfg['calibrationUntil'] > time.time():
                        raise ValueError('Calibration already requested')
                    cfg['calibrationUntil'] = time.time() + 120 if data['start'] else 0
                    atomic_json(root / 'settings-v02.json', cfg)
                elif self.path == '/api/review':
                    sid, name, status = data['session'], data['name'], data['status']
                    if not SESSION.fullmatch(sid) or not CLIP.fullmatch(name) or not name.startswith('bark-') or status not in ('confirmed', 'false_positive', 'unreviewed', 'test'):
                        raise ValueError('Invalid review')
                    session = self.server.store.sessions.get(sid)
                    if not session or not any(c['name'] == name and c['available'] for c in session.clips()[0]):
                        raise ValueError('Recording not finalized or missing')
                    self.server.store.learner.invalidate()
                    with (root / 'reviews-v02.jsonl').open('a') as f:
                        f.write(json.dumps({'utc': iso(time.time()), 'session': sid, 'name': name, 'status': status}) + '\n')
                        f.flush()
                        os.fsync(f.fileno())
                    self.server.store.learner.invalidate()
                elif self.path == '/api/protect':
                    sid,name=data['session'],data['name']; flag=data['protected']
                    if type(flag) is not bool or not SESSION.fullmatch(sid) or not CLIP.fullmatch(name): raise ValueError('Invalid protection request')
                    self.server.store._collect(); session=self.server.store.sessions.get(sid)
                    if not session or not any(c['name']==name and c['available'] for c in session.clips()[0]): raise ValueError('Recording unavailable')
                    pins=protected(root); key=sid+'/'+name
                    if flag: pins.add(key)
                    else: pins.discard(key)
                    atomic_json(root/PROTECT_FILE,sorted(pins)); audit(root,{'id':key,'action':'protected' if flag else 'unprotected'})
                elif self.path == '/api/retention/settings':
                    old=retention_config(root); new=data['config']
                    if type(new.get('enabled')) is not bool or type(new.get('hold')) is not bool or type(new.get('keep_examples')) is not int or not 30<=new['keep_examples']<=1000: raise ValueError('Invalid retention settings')
                    if set(new['days'])!=set(RET_DEFAULT['days']) or any(type(v) is not int or not 1<=v<=36500 for v in new['days'].values()): raise ValueError('Invalid retention days')
                    if not isinstance(new['categories'],list) or any(v not in RET_DEFAULT['days'] for v in new['categories']): raise ValueError('Invalid categories')
                    if data.get('confirm')!='SAVE RETENTION': raise ValueError('Confirmation required')
                    atomic_json(root/RET_FILE,new); audit(root,{'action':'settings','before':old,'after':new})
                elif self.path == '/api/retention/cleanup':
                    if data.get('confirm')!='DELETE AUDIO': raise ValueError('Confirmation required')
                    with self.server.store.learner.lock:
                        if self.server.store.learner.busy: raise ValueError('Training in progress; try again later')
                        d=self.server.store._collect(); r=self.server.store.retention.plan(d); ids=sorted(x['id'] for x in r['eligible'])
                        if hashlib.sha256(json.dumps(ids).encode()).hexdigest()!=data.get('preview_token'): raise ValueError('Preview changed; refresh and confirm again')
                        msg=self.server.store.retention.cleanup(d,expected=ids)
                    return self.send_bytes(json.dumps({'ok':True,'message':msg}).encode(),'application/json')
                elif self.path == '/api/learning':
                    action=data.get('action')
                    learner=self.server.store.learner
                    if action=='active': raise ValueError('Active suppression is disabled in this shadow-only release')
                    if action in ('shadow','off'): learner.control(action)
                    elif action=='reset': learner.reset()
                    elif action=='rollback': learner.rollback()
                    elif action=='train':
                        with learner.lock:
                            learner.last_signature=None
                            report=read_json(root/REPORT_FILE,{}); report.pop('signature',None); atomic_json(root/REPORT_FILE,report)
                        learner.invalidate()
                    else: raise ValueError('Invalid learning action')
                else:
                    self.send_error(404)
                    return
            return self.send_bytes(b'{"ok":true}', 'application/json')
        except (ValueError, KeyError, TypeError, OverflowError) as e:
            self.send_error(400, str(e))
        except OSError as e:
            self.send_error(500, str(e))

    def export_evidence(self):
        if self.headers.get('Origin') != 'http://' + self.headers.get('Host','') or self.headers.get('Content-Type','').split(';')[0]!='application/x-www-form-urlencoded':
            self.send_error(403);return
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=8192:raise ValueError('Invalid request length')
            q=parse_qs(self.rfile.read(n).decode('utf-8'))
            if not secrets.compare_digest(q.get('token',[''])[0].encode(),self.server.token.encode()):self.send_error(403);return
            start,end=q['start'][0],q['end'][0];evidence_range(start,end)
        except (ValueError,KeyError,TypeError,OverflowError) as e:self.send_error(400,str(e));return
        if not EXPORT_LOCK.acquire(blocking=False):self.send_error(409,'An export is already running');return
        try:
            d=evidence_snapshot(self.server.store,start,end)
            # Temporary archive is removed on completion, cancellation or error.
            with tempfile.TemporaryFile() as f:
                evidence_zip(self.server.store,d,f);size=f.tell();f.seek(0)
                self.send_response(200);self.send_header('Content-Type','application/zip');self.send_header('Content-Disposition',f'attachment; filename="BarkMonitor-Evidence-{start}-to-{end}.zip"');self.send_header('Content-Length',str(size));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.end_headers()
                shutil.copyfileobj(f,self.wfile,1024*1024)
        except (BrokenPipeError,ConnectionResetError):pass
        except (OSError,ValueError,KeyError,TypeError,RuntimeError) as e:
            self.send_error(500,str(e))
        finally:EXPORT_LOCK.release()

    def send_bytes(self, b, content_type):
        self.send_response(200)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(b)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(b)

    def log_message(self, *args):
        pass


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, default=Path.home() / 'BarkMonitor')
    p.add_argument('--port', type=int, default=8765)
    p.add_argument('--lan-ip', default='192.168.1.150', help='Opt in to unauthenticated HTTP on a specific private IPv4 address assigned to this Mac')
    p.add_argument('--local-only', action='store_true', help='Bind only to localhost instead of the default LAN address')
    args = p.parse_args()
    if args.local_only: args.lan_ip = None
    if not 1 <= args.port <= 65535:
        p.error('Port must be 1–65535')
    bind = '127.0.0.1'
    if args.lan_ip:
        try:
            addr = ipaddress.IPv4Address(args.lan_ip)
            if not any(addr in ipaddress.IPv4Network(net) for net in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')):
                raise ValueError()
        except ValueError:
            p.error('--lan-ip must be an RFC1918 private IPv4 address assigned to this Mac')
        bind = str(addr)
        print('LAN access is unauthenticated and uses HTTP. Anyone who can reach this port has full access. Use only a trusted network; never forward this port to the Internet.', flush=True)
    server = ThreadingHTTPServer((bind, args.port), Handler)
    hosts = [bind] if args.lan_ip else ['127.0.0.1', 'localhost']
    server.allowed_hosts = {f'{h}:{args.port}' for h in hosts}
    if args.port == 80:
        server.allowed_hosts.update(hosts)
    root=args.root.expanduser(); root.mkdir(parents=True,exist_ok=True)
    marker=root/'upgrade-v05.json'
    if not marker.exists():
        dest=backup_model(root); atomic_json(marker,{'backup':str(dest),'utc':iso(time.time())})
    upgrade=root/'upgrade-v081.json'
    if not upgrade.exists():
        dest=backup_model(root)
        ctl=read_json(root/CONTROL_FILE,{})
        atomic_json(root/CONTROL_FILE,{'mode':'off' if ctl.get('mode')=='off' else 'shadow','version':'none'})
        atomic_json(upgrade,{'backup':str(dest),'utc':iso(time.time())})
    migration=root/SAMPLE_MIGRATION
    if not migration.exists():
        dest=backup_model(root); old=read_json(root/REPORT_FILE,{})
        issues=old.get('issues',[])
        priority=[x for x in issues if x.get('label')=='confirmed' and x.get('offset')]
        atomic_json(migration,{'backup':str(dest),'utc':iso(time.time()),'exposed':sorted({x['session']+'/'+x['name'] for x in issues}),'priority':priority})
        ctl=read_json(root/CONTROL_FILE,{})
        atomic_json(root/CONTROL_FILE,{'mode':'off' if ctl.get('mode')=='off' else 'shadow','version':'none'})
    upgrade83=root/'upgrade-v083.json'
    if not upgrade83.exists():
        dest=backup_model(root); ctl=read_json(root/CONTROL_FILE,{})
        atomic_json(root/CONTROL_FILE,{'mode':'off' if ctl.get('mode')=='off' else 'shadow','version':'none'})
        atomic_json(upgrade83,{'backup':str(dest),'utc':iso(time.time())})
    upgrade85=root/'upgrade-v085.json'
    if not upgrade85.exists():
        dest=backup_model(root); ctl=read_json(root/CONTROL_FILE,{})
        atomic_json(root/CONTROL_FILE,{'mode':'off' if ctl.get('mode')=='off' else 'shadow','version':'none'})
        atomic_json(upgrade85,{'backup':str(dest),'utc':iso(time.time())})
    server.store = Store(root)
    threading.Thread(target=microphone_history_loop,args=(server.store,),daemon=True).start()
    server.token = secrets.token_urlsafe(32)
    import sys
    management_web.configure(server,server.store,sys.modules[__name__],f'http://{bind}:{args.port}/',not args.lan_ip)
    server.lan_admin_enabled=(bind==LAN_ADMIN_HOST)
    if server.lan_admin_enabled:
        server.management_host=f'{bind}:{args.port}'
        server.management_token=secrets.token_urlsafe(32)
    threading.Thread(target=server.store.learner.run,daemon=True).start()
    server.store.learner.wake.set()
    threading.Thread(target=server.store.retention.run,daemon=True).start()
    print(f'BarkMonitor dashboard: http://{bind}:{args.port}\nReading {args.root}\nPress Control+C to stop the dashboard only.', flush=True)
    bridge=None
    local_management=None
    try:
        import approval_bridge
        import sys
        bridge=approval_bridge.start(server.store,sys.modules[__name__])
        print("Local management approval bridge ready",flush=True)
        if args.lan_ip:
            management_web.LocalHandler=AIManagementHandler
            local_management=management_web.start_local(args.port,server.store,sys.modules[__name__],f"http://{bind}:{args.port}/")
        print(f"Management approval: http://{bind}:{args.port}/#management-page (trusted access only)",flush=True)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if local_management is not None: local_management.shutdown(); local_management.server_close()
        if bridge is not None: approval_bridge.stop(bridge)
        server.server_close()


if __name__ == '__main__':
    main()
