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

_rc25_previous_training=TOOLS['get_training_progress'][2]
def _rc25_training():
    result=_rc25_previous_training()
    result['barkprint_development']['rc25_paired']=rc25_paired(Path.home())
    return result
TOOLS['get_training_progress']=(TOOLS['get_training_progress'][0],EMPTY,_rc25_training)
