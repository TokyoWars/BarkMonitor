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

_rc22_previous_training=TOOLS['get_training_progress'][2]
def _rc22_training():
    result=_rc22_previous_training()
    result['barkprint_development']['rc22_sensitivity']=rc22_sensitivity(Path.home())
    return result
TOOLS['get_training_progress']=(TOOLS['get_training_progress'][0],EMPTY,_rc22_training)
