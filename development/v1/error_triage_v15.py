#!/usr/bin/env python3
"""v1.5 read-only error triage. Aggregate only; no training or suppression."""
import json,math,sys
from collections import Counter,defaultdict
from pathlib import Path
MODEL='f6c4e63b3852739da14083731ae8e46629546dfd51ebcf7a946e583c321a009b'
def score(v):
    return isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and 0<=v<=1
def analyze(episode,ensemble):
    if ensemble.get('model')!=MODEL or ensemble.get('shadow_only') is not True:
        raise ValueError('Unexpected ensemble identity or policy')
    counts=Counter(); matrix=defaultdict(Counter);groups=defaultdict(Counter); disagreement=Counter()
    seen=set()
    for c in episode['clips']:
        cid=c['cid']
        if cid in seen:raise ValueError('Duplicate clip ID')
        seen.add(cid)
        v=ensemble['clips'].get(cid)
        if not v or v.get('sha256')!=c['sha256'] or v.get('apple_peak')!=c.get('apple_peak') or not score(v.get('score')):
            counts['missing_or_stale']+=1;continue
        s=v['score'];cat='likely_noise' if s<=.05 else 'likely_bark' if s>=.95 else 'uncertain'
        label={'confirmed':'bark','false_positive':'other'}.get(c.get('review'),'unreviewed')
        counts['matched']+=1;matrix[label][cat]+=1
        a=c.get('apple_peak');d=(c.get('ai') or {}).get('dog_peak')
        apple='missing' if not score(a) else 'high' if a>=.6 else 'low' if a<.4 else 'mid'
        yam='missing' if not score(d) else 'high' if d>=.1 else 'low'
        n=len(c.get('windows',[]))
        rf='unavailable'
        if n and c.get('raw_complete') and c.get('adaptive_complete') and c.get('rf_matches')==n:
            k=c.get('rf_reject')
            if isinstance(k,int) and 0<=k<=n:rf='all_reject' if k==n else 'none_reject' if k==0 else 'mixed'
        groups['apple='+apple+';yamnet='+yam+';rf18='+rf][label]+=1
        if cat=='likely_noise' and label=='bark':disagreement['confirmed_bark_routed_noise']+=1
        if cat=='likely_bark' and label=='other':disagreement['confirmed_noise_routed_bark']+=1
        if cat=='likely_noise' and apple=='high':disagreement['apple_high_ensemble_noise']+=1
        if cat=='likely_bark' and yam=='low':disagreement['yamnet_low_ensemble_bark']+=1
        if label=='bark' and apple=='low' and yam=='low':disagreement['weak_score_confirmed_bark']+=1
        if label=='unreviewed' and (cat=='uncertain' or (cat=='likely_noise' and apple=='high')):disagreement['priority_human_review']+=1
    return dict(experiment='v1.5-error-triage',review_only=True,counts=dict(counts),classification_by_human_label={k:dict(v) for k,v in matrix.items()},disagreements=dict(disagreement),score_pattern_groups={k:dict(v) for k,v in groups.items()},notes=['Descriptive overlap with existing training data; not independent validation.','Low model scores do not establish acoustic signal strength. Groups are score patterns, not acoustic embedding clusters.','Unreviewed labels are excluded from accuracy claims. No evidence or model changes.'])
def read(p):
    if p.is_symlink() or not p.is_file() or p.stat().st_size>16*1024*1024:raise ValueError('Invalid index')
    return json.loads(p.read_text())
def main():
    folder=Path.home()/'.barkmonitor-control-v04/yamnet-v041/episode-review-v01'
    print(json.dumps(analyze(read(folder/'latest.json'),read(folder/'ensemble-latest.json')),indent=2,sort_keys=True))
if __name__=='__main__':main()
