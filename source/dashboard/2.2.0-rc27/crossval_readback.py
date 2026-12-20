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

_rc23_previous_training=TOOLS['get_training_progress'][2]
def _rc23_training():
    result=_rc23_previous_training()
    result['barkprint_development']['rc23_crossval']=rc23_crossval(Path.home())
    return result
TOOLS['get_training_progress']=(TOOLS['get_training_progress'][0],EMPTY,_rc23_training)
