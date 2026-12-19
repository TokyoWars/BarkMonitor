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
