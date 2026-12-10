"""Printable local evidence-review summary, not a legal finding or complete evidence inventory."""
import datetime as dt, html, json, hashlib, re
from collections import Counter
from pathlib import Path
from zoneinfo import ZoneInfo
from yamnet_common import home, hash_file
from context_experiment import reviews, SESSION, CLIP
from episode_review import merge_intervals
from timeline_candidates import candidates
TZ=ZoneInfo('America/Chicago')
def e(v):return html.escape(str(v),quote=True)
def day_bounds(day):
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',day):raise ValueError('Choose a date (YYYY-MM-DD)')
    d=dt.date.fromisoformat(day)
    return tuple(dt.datetime.combine(x,dt.time.min,tzinfo=TZ).timestamp() for x in (d,d+dt.timedelta(days=1)))
def fmt(t):return dt.datetime.fromtimestamp(t,TZ).isoformat(timespec='seconds')
def duration(s):return f'{s:.1f} s'
def summary(index,root,day):
    a,b=day_bounds(day);rev=reviews(root) if (root/'reviews-v02.jsonl').is_file() and not (root/'reviews-v02.jsonl').is_symlink() else {}
    rows=[];wins=[];counts=Counter();integrity=Counter();timeline=[]
    for c in index['clips']:
        status=rev.get((c['session'],c['name']),{}).get('status','unreviewed')
        timeline.append(dict(c,status=status))
    for c in index['clips']:
        if c['end']<=a or c['start']>=b:continue
        sid,n=c['session'],c['name'];status=rev.get((sid,n),{}).get('status','unreviewed')
        if status not in ('confirmed','false_positive','unreviewed'):status='other'
        counts[status]+=1
        if status!='false_positive':wins.extend((max(a,x),min(b,y)) for x,y,*_ in c['windows'] if y>a and x<b)
        if status!='confirmed':continue
        outcome='not verified';p=root/sid/n
        if SESSION.fullmatch(sid) and CLIP.fullmatch(n) and not root.is_symlink() and not p.parent.is_symlink() and not p.is_symlink() and p.is_file() and re.fullmatch('[0-9a-f]{64}',c['sha256']):
            try:
                s=p.stat();digest=hash_file(p);t=p.stat()
                if (s.st_ino,s.st_size,s.st_mtime_ns)==(t.st_ino,t.st_size,t.st_mtime_ns):outcome='match' if digest==c['sha256'] else 'MISMATCH'
            except OSError:pass
        integrity[outcome]+=1
        rows.append(dict(start=fmt(c['start']),end=fmt(c['end']),file=n,session=sid,sha256=c['sha256'],integrity=outcome))
    return {'date':day,'timezone':str(TZ),'generated':fmt(dt.datetime.now().timestamp()),'index_generated':fmt(index['generated']),'counts':dict(counts),'candidate_window_union_seconds':sum(y-x for x,y in merge_intervals(wins)),'confirmed_integrity':dict(integrity),'rows':sorted(rows,key=lambda r:r['start']),'index_exclusions':index['excluded'],'timeline':candidates(timeline,a,b)}
def page(day=None):
    day=day or dt.datetime.now(TZ).date().isoformat();day_bounds(day)
    p=home()/'episode-review-v01/latest.json'
    b=['<!doctype html><html><meta charset="utf-8"><title>BarkMonitor evidence review summary</title><style>body{font:15px system-ui;max-width:1050px;margin:24px auto;padding:12px}table{border-collapse:collapse;width:100%;font-size:12px}td,th{border:1px solid #aaa;padding:7px;overflow-wrap:anywhere}section{margin:20px 0}@media print{form,nav{display:none}tr{break-inside:avoid}}</style><nav><a href="/">Control Center</a> · <a href="/episode-review">Review queue</a></nav><h1>Daily evidence review summary</h1><form method="get" action="/evidence-report"><input name="day" type="date" value="'+e(day)+'" required><button>Generate</button></form><p>Print or Save as PDF from your browser. This is an indexed review summary, not a statement of an ordinance violation.</p>']
    if p.parent.is_symlink() or p.is_symlink() or not p.is_file() or p.stat().st_size>16*1024*1024:return (''.join(b)+'<p>No usable review index available.</p></html>').encode()
    d=summary(json.loads(p.read_text()),Path.home()/'BarkMonitor',day)
    b.append('<section><h2>'+e(day)+' — America/Chicago</h2><p>Report generated '+e(d['generated'])+'; index generated '+e(d['index_generated'])+'</p><p>Indexed recordings overlapping this date: '+e(d['counts'])+'</p><p>Union of logged candidate windows: '+e(duration(d['candidate_window_union_seconds']))+' (not verified barking duration).</p><p>Confirmed recording hash checks: '+e(d['confirmed_integrity'])+'</p><p>Index exclusions (all dates): '+e(d['index_exclusions'])+'</p><p>Human confirmation is clip-level only. The index omits reserved validation, active, deferred and unsupported recordings. No actual continuous or intermittent barking duration or legal conclusion is established.</p></section><h2>Human-confirmed recordings</h2><table><tr><th>Start / end (local)</th><th>Recording and session</th><th>Recorded SHA256 / current check</th></tr>')
    for x in d['rows']:b.append('<tr><td>'+e(x['start'])+'<br>'+e(x['end'])+'</td><td>'+e(x['file'])+'<br>'+e(x['session'])+'</td><td>'+e(x['sha256'])+'<br>'+e(x['integrity'])+'</td></tr>')
    b.append('</table><h2>Potential incidents requiring verification</h2><p>'+e(d['timeline']['warning'])+'</p>')
    for key,title in [('sustained_review_leads','30-minute sustained activity candidates'),('intermittent_review_leads','Rolling one-hour intermittent activity candidates')]:
        leads=d['timeline'][key]
        b.append('<h3>'+e(title)+' ('+str(len(leads))+')</h3><table><tr><th>Start</th><th>End</th><th>Candidate detector coverage</th><th>Longest internal gap</th></tr>')
        for lead in leads:
            b.append('<tr><td>'+e(fmt(lead['start']))+'</td><td>'+e(fmt(lead['end']))+'</td><td>'+e(duration(lead['candidate_seconds']))+'</td><td>'+e(duration(lead['longest_internal_gap']))+'</td></tr>')
        b.append('</table>')
    return (''.join(b)+'<p>Hash match verifies current recording bytes against the recorded hash; it does not independently authenticate the original capture.</p></html>').encode()
