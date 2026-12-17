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
