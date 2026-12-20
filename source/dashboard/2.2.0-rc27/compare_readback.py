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

_rc24_previous_training=TOOLS['get_training_progress'][2]
def _rc24_training():
    result=_rc24_previous_training()
    result['barkprint_development']['rc24_compare']=rc24_compare(Path.home())
    return result
TOOLS['get_training_progress']=(TOOLS['get_training_progress'][0],EMPTY,_rc24_training)
