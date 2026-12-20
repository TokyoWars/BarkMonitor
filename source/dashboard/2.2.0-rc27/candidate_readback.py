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

_rc21_previous_training=TOOLS['get_training_progress'][2]
def _rc21_training():
    result=_rc21_previous_training()
    result['barkprint_development']['rc21_candidate']=rc21_candidate(Path.home())
    return result
TOOLS['get_training_progress']=(TOOLS['get_training_progress'][0],EMPTY,_rc21_training)
