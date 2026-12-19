# BEGIN target-dog readback v2 (RC17 read-only)
# Fixed sources only. Never modify the review store or reveal reserved blind predictions.
V_READBACK_START = 1797439317.274628
V_READBACK_LABELS = ('T', 'O', 'N', 'U')
V_READBACK_KEYS = ('id', 'sha256', 'start', 'end', 'label', 'notes', 'origin', 'saved_utc', 'source', 'category', 'strong_windows', 'disjoint_windows', 'original_overlap', 'live_overlap')
V_READBACK_MODE = ('balanced','priority','disagreement','audit','independent','suggested','unspecified')
V_READBACK_SOURCES = {'original':('original',),'audit':('audit',),'live':('possible','single','repeated'),'shadow':('shadow',)}
V_READBACK_REASONS = ('','other_dog','aircraft','vehicles','wind','leaves','water','birds','rooster','machinery','other')
V_READBACK_MODEL_RE = re.compile(r'0\.5-dev1-\d{8}T\d{6}Z\Z')
V_READBACK_EVAL_RE = re.compile(r'evaluation-dev1-\d{8}T\d{6}Z\Z')


def v2_review_row(key, r):
    if not isinstance(r, dict) or not all(k in r for k in V_READBACK_KEYS):
        raise ValueError('Invalid row')
    cid, digest = r['id'], r['sha256']
    if not isinstance(cid, str) or len(cid)>250 or not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest) or key!=cid+'|'+digest:
        raise ValueError('Invalid recording identity')
    if r['label'] not in V_READBACK_LABELS or r['category'] not in V_READBACK_SOURCES.get(r['source'],()):
        raise ValueError('Invalid classification')
    orig = r['source']=='original'
    pattern = r'[0-9a-fA-F-]{36}/bark-[0-9a-fA-F-]{36}\.wav' if orig else r'\d{8}T\d{6}Z-[0-9a-f]{8}/shadow-audio/\d{4}-\d{2}-\d{2}/shadow-\d+-\d+\.wav' if r['source']=='shadow' else r'\d{8}T\d{6}Z-[0-9a-f]{8}/audio/\d{4}-\d{2}-\d{2}/(?:candidate|audit)-[0-9-]+\.wav'
    if not re.fullmatch(pattern,cid):raise ValueError('Invalid recording path')
    if not all(type(r[k]) in (int,float) and math.isfinite(r[k]) for k in ('start','end')) or not 0<r['end']-r['start']<=600:
        raise ValueError('Invalid recording times')
    if r['origin'] not in ('dashboard','BarkPrint-validation-results.json','BarkPrint-validation-batch2-results.json') or not isinstance(r['notes'],str) or len(r['notes'])>1000 or not isinstance(r['saved_utc'],str) or len(r['saved_utc'])>64:
        raise ValueError('Invalid review metadata')
    if not all(type(r[k]) is int and 0<=r[k]<=10000 for k in ('strong_windows','disjoint_windows')) or not all(type(r[k]) is bool for k in ('original_overlap','live_overlap')):
        raise ValueError('Invalid match metadata')
    p=r.get('provenance',{})
    if not isinstance(p,dict):raise ValueError('Invalid provenance')
    mode=p.get('queue_mode','unspecified')
    if mode not in V_READBACK_MODE:raise ValueError('Invalid queue mode')
    decision,reason=None,None
    if mode=='suggested':
        decision,reason=p.get('suggested_decision'),p.get('suggested_reason')
        if decision not in ('yes','no','unsure') or reason not in V_READBACK_REASONS or (decision!='no' and reason):raise ValueError('Invalid saved suggestion')
    row={k:r[k] for k in V_READBACK_KEYS}
    row.update(queue_mode=mode,suggested_decision=decision,suggested_reason=reason)
    return row


def target_validation(offset=0, limit=25):
    if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=50:
        raise ValueError('Invalid pagination')
    try:
        root=Path.home()/'BarkMonitor'
        raw=sr_read(root,'target-dog-validation-v1.json',32*1024**2)
        d=json.loads(raw)
        if not isinstance(d,dict) or d.get('schema')!=1 or not isinstance(d.get('reviews'),dict) or not isinstance(d.get('history'),list):raise ValueError('Invalid store')
        counts=dict.fromkeys(V_READBACK_LABELS,0);groups={};cohorts={'development':{},'dashboard':{},'independent':{}}
        decisions=dict.fromkeys(('yes','no','unsure'),0);reasons={};modes={};rows=[];invalid=0
        for key,r in d['reviews'].items():
            try:row=v2_review_row(key,r)
            except (ValueError,TypeError,KeyError,OverflowError):invalid+=1;continue
            label,category,mode=row['label'],row['category'],row['queue_mode']
            cohort='independent' if mode=='independent' else 'dashboard' if row['origin']=='dashboard' and row['start']>=V_READBACK_START and mode not in ('priority','disagreement','suggested') else 'development'
            counts[label]+=1
            groups.setdefault(category,dict.fromkeys(V_READBACK_LABELS,0))[label]+=1
            cohorts[cohort].setdefault(category,dict.fromkeys(V_READBACK_LABELS,0))[label]+=1
            modes.setdefault(mode,dict.fromkeys(V_READBACK_LABELS,0))[label]+=1
            if mode=='suggested':
                decisions[row['suggested_decision']]+=1
                if row['suggested_decision']=='no':
                    reason=row['suggested_reason'] or 'unspecified';reasons[reason]=reasons.get(reason,0)+1
            rows.append(row)
        rows.sort(key=lambda r:(r['saved_utc'],r['id'],r['sha256']),reverse=True)
        return {'status':'partial' if invalid else 'available','adapter':'rc17-v2','complete':not invalid,'snapshot_sha256':hashlib.sha256(raw).hexdigest(),'total':len(rows),'stored_total':len(d['reviews']),'invalid_rows':invalid,'history_count':len(d['history']),'counts':counts,'groups':groups,'cohorts':cohorts,'queue_modes':modes,'suggested_decisions':decisions,'suggested_rejection_reasons':reasons,'fresh_start_epoch':V_READBACK_START,'offset':offset,'next_offset':offset+limit if offset+limit<len(rows) else None,'reviews':rows[offset:offset+limit],'note':'Human-reviewed labels only. Model-selected development answers are not independent accuracy. No unreviewed blind predictions; no writes.'}
    except FileNotFoundError:
        return {'status':'not_initialized','adapter':'rc17-v2','complete':False,'reviews':[]}
    except (OSError,ValueError,TypeError,KeyError,OverflowError) as e:
        return {'status':'unavailable','adapter':'rc17-v2','complete':False,'error_type':type(e).__name__,'reviews':[],'note':'Fixed validation snapshot could not be read; no data changed.'}


def v2_report_fields(row, keys):
    return {k:row[k] for k in keys if k in row}


def v2_run_inventory(offset=0, limit=20):
    if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=50:raise ValueError('Invalid run pagination')
    root=Path.home()/'BarkPrint-Live';runs=root/'runs'
    try:
        if root.is_symlink() or runs.is_symlink() or not runs.is_dir():raise ValueError('Unsafe run inventory')
        ids=sorted((d.name for d in runs.iterdir() if SR_RUN.fullmatch(d.name) and d.is_dir() and not d.is_symlink()),reverse=True)
        keys=('run_id','version','mode','status','started_utc','updated_utc','last_packet_utc','reference_sha256','capture_sha256','script_sha256','capture_seconds','elapsed_seconds','scored_blocks','strong_windows','possible_windows','candidate_audio_files','candidate_audio_missing_windows','audit_files','audit_audio_missing','sample_discontinuities','invalid_sample_timestamps','clock_discontinuities','max_callback_clock_delta_seconds','max_processing_seconds','disk_free_bytes','utc_day_audio_bytes','audio_budget_bytes','minimum_free_bytes')
        worker_keys=('run_id','model_sha256','mode','state','scored_blocks','submitted_blocks','dropped_blocks','errors','v05_strong_windows','v04_evaluated','v05_candidate_audio_missing_windows','audit_submitted','audit_files','audit_audio_missing','audit_pending','audit_errors','v05_only_strong_windows','v04_only_strong_windows','both_strong_windows','shadow_audio_saved','shadow_audio_missing','shadow_audio_bytes','last_scored_utc','max_processing_seconds','suppression','identity_validated')
        rows=[];errors=[]
        for run in ids[offset:offset+limit]:
            try:
                r=sr_json(runs,run+'/report.json')
                if r.get('run_id')!=run:raise ValueError('Run mismatch')
                row=v2_report_fields(r,keys)
                try:
                    w=sr_json(runs,run+'/v05-shadow-status.json');sr_pair(r,w,run);row['v05_shadow']=v2_report_fields(w,worker_keys)
                except FileNotFoundError:pass
                except (OSError,ValueError,KeyError,TypeError) as e:row['shadow_error']=type(e).__name__
                rows.append(row)
            except (OSError,ValueError,KeyError,TypeError) as e:errors.append({'run_id':run,'error':type(e).__name__})
        return {'state':'available' if not errors else 'partial','total':len(ids),'offset':offset,'next_offset':offset+limit if offset+limit<len(ids) else None,'runs':rows,'errors':errors,'note':'Historical self-reported capture counters; no individual blind predictions.'}
    except (OSError,ValueError,KeyError,TypeError) as e:return {'state':'unavailable','error_type':type(e).__name__,'runs':[]}

def v2_reviewed_audio(id, sha256, offset=0, size=24576):
    import base64,io,wave
    if not isinstance(id,str) or not isinstance(sha256,str) or not re.fullmatch('[0-9a-f]{64}',sha256) or type(offset) is not int or offset<0 or type(size) is not int or not 1<=size<=24576:raise ValueError('Invalid reviewed audio request')
    d=json.loads(sr_read(Path.home()/'BarkMonitor','target-dog-validation-v1.json',32*1024**2))
    if d.get('schema')!=1 or not isinstance(d.get('reviews'),dict):raise ValueError('Invalid review store')
    key=id+'|'+sha256
    r=v2_review_row(key,d['reviews'].get(key))
    if r['source']=='original':raise ValueError('Use existing original recording audio tool')
    # Only existing human-reviewed, hash-identified BarkPrint recordings. No
    # arbitrary pathname, unreviewed audit, or detector-prediction readout.
    raw=sr_read(Path.home()/'BarkPrint-Live'/'runs',id,64*1024**2)
    if hashlib.sha256(raw).hexdigest()!=sha256:raise ValueError('Original audio SHA256 mismatch')
    with wave.open(io.BytesIO(raw),'rb') as w:
        if (w.getnchannels(),w.getsampwidth(),w.getframerate(),w.getcomptype())!=(1,2,48000,'NONE') or abs(w.getnframes()/48000-(r['end']-r['start']))>.02:raise ValueError('Invalid PCM coverage')
    if offset>len(raw):raise ValueError('Offset beyond audio')
    chunk=raw[offset:offset+size]
    return {'id':id,'sha256':sha256,'total_bytes':len(raw),'offset':offset,'next_offset':offset+len(chunk) if offset+len(chunk)<len(raw) else None,'chunk_sha256':hashlib.sha256(chunk).hexdigest(),'encoding':'base64','data':base64.b64encode(chunk).decode('ascii'),'audio_unchanged':True}

def v2_development():
    # No arbitrary file paths, no manifest row-level training examples or blind scores.
    root=Path.home()/'BarkPrint-Development'
    out={'adapter':'rc17-v2','models':[],'evaluation':None,'job':None,'standalone_preflight':None,'standalone_transition':None,'errors':[]}
    try:
        if root.is_symlink() or not root.is_dir():return dict(out,state='not_initialized')
        names=sorted((p.name for p in root.iterdir() if V_READBACK_MODEL_RE.fullmatch(p.name) or V_READBACK_EVAL_RE.fullmatch(p.name)),reverse=True)
        for name in names:
            if V_READBACK_MODEL_RE.fullmatch(name) and len(out['models'])<30:
                try:
                    r=json.loads(sr_read(root,name+'/report.json',2*1024**2))
                    if not isinstance(r,dict) or r.get('version')!='0.5-dev1' or r.get('mode')!='offline_development_only':raise ValueError('Unexpected model report')
                    m=v2_report_fields(r,('review_total','verified_clips','marked_target_events','selected_windows','training_groups','other_dog_discrimination_available','exploratory_day_holdout','model_created','model_sha256','review_snapshot_sha256'))
                    m.update(id=name,verified=False,production_ready=False)
                    if m.get('model_created') is True:
                        m['verified']=hashlib.sha256(sr_read(root,name+'/prototype.npz',32*1024**2)).hexdigest()==m.get('model_sha256')
                    out['models'].append(m)
                except (OSError,ValueError,KeyError,TypeError) as e:out['errors'].append({'component':'model','id':name,'error':type(e).__name__})
            elif V_READBACK_EVAL_RE.fullmatch(name) and out['evaluation'] is None:
                try:
                    r=sr_json(root,name+'/report.json')
                    if r.get('mode')!='frozen_post_training_replay':raise ValueError('Unexpected evaluation report')
                    out['evaluation']=v2_report_fields(r,('mode','candidate','model_sha256','reference_sha256','training_manifest_sha256','review_snapshot_sha256','cutoff_utc','counts','reviewed_snapshot_total','selected_clips','evaluated_clips','complete_for_selection','selection_policy','excluded','failed_clips','inventory_errors','production_ready','limitations'))
                    out['evaluation']['report_id']=name
                except (OSError,ValueError,KeyError,TypeError) as e:out['errors'].append({'component':'evaluation','id':name,'error':type(e).__name__})
        try:
            out['job']=v2_report_fields(sr_json(root,'browser-training.json'),('state','operation','started','finished','message','sha256'))
        except FileNotFoundError:pass
        except (OSError,ValueError,KeyError,TypeError) as e:out['errors'].append({'component':'job','error':type(e).__name__})
        try:
            out['standalone_preflight']=v2_report_fields(sr_json(root,'standalone-v05-preflight.json'),('state','source_sha256','model_sha256','tests','checks','started','finished','note'))
        except FileNotFoundError:pass
        except (OSError,ValueError,KeyError,TypeError) as e:out['errors'].append({'component':'standalone_preflight','error':type(e).__name__})
        try:
            out['standalone_transition']=v2_report_fields(sr_json(root,'standalone-v05-transition.json'),('state','previous_run','live_sha256','started','finished','result','error','rollback_error'))
        except FileNotFoundError:pass
        except (OSError,ValueError,KeyError,TypeError) as e:out['errors'].append({'component':'standalone_transition','error':type(e).__name__})
    except (OSError,ValueError,TypeError) as e:out['errors'].append({'component':'inventory','error':type(e).__name__})
    out['errors']=out['errors'][:25];out['state']='available' if not out['errors'] else 'partial'
    return out


_previous_training = TOOLS['get_training_progress'][2]
def _training_with_target_validation():
    r = _previous_training()
    r['target_dog_validation'] = target_validation()
    r['barkprint_development'] = v2_development()
    r['barkprint_capture_history'] = v2_run_inventory(limit=10)
    return r
TOOLS['get_training_progress'] = (TOOLS['get_training_progress'][0], EMPTY, _training_with_target_validation)
TOOLS['list_target_dog_reviews'] = ('Read saved human target-dog classifications; no audio or writes.', {'type':'object','properties':{'offset':{'type':'integer','minimum':0},'limit':{'type':'integer','minimum':1,'maximum':50}},'additionalProperties':False}, target_validation)
TOOLS['list_barkprint_runs'] = ('Read paginated BarkPrint capture-run aggregate reports, without blind predictions.', {'type':'object','properties':{'offset':{'type':'integer','minimum':0},'limit':{'type':'integer','minimum':1,'maximum':50}},'additionalProperties':False}, v2_run_inventory)
TOOLS['get_barkprint_reviewed_audio'] = ('Read a bounded checksummed original WAV byte range for an already human-reviewed BarkPrint recording, no writes.', {'type':'object','properties':{'id':{'type':'string'},'sha256':{'type':'string'},'offset':{'type':'integer','minimum':0},'size':{'type':'integer','minimum':1,'maximum':24576}},'required':['id','sha256'],'additionalProperties':False}, v2_reviewed_audio)
# END target-dog readback v2
