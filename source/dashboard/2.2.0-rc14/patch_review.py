from pathlib import Path
import json
P=Path(__file__).parent
patch=[
('class ShadowIndex:\n', (P/'audio_link.py').read_text()+'\n\nclass ShadowIndex:\n'),
('self.blocks={};self.ends={};self.windows={};self.errors=[];self.bytes=0','self.blocks={};self.ends={};self.windows={};self.errors=[];self.bytes=0;self.audio_rows={}'),
('blocks=[];windows=[];seen=set();prev=-math.inf','blocks=[];windows=[];seen=set();prev=-math.inf;audio_rows={}'),
('                    blocks.append((end,segment,frame,ws));windows.extend(ws)', '''                    if 'shadow_audio' in x:
                        try:
                            if w.get('mode')!='audio_linked_live_shadow':raise ValueError('Unexpected audio link in metadata-only run')
                            ar=sr_audio_link(run,x,end,ws)
                            if ar is not None:
                                if ar['id'] in audio_rows:raise ValueError('Duplicate audio reference')
                                audio_rows[ar['id']]=ar
                        except (ValueError,TypeError,KeyError,AttributeError) as e:
                            if len(self.errors)<100:self.errors.append(run+': invalid shadow audio link')
                    blocks.append((end,segment,frame,ws));windows.extend(ws)'''),
('self.windows[run]=sorted(windows)','self.windows[run]=sorted(windows);self.audio_rows.update(audio_rows)'),
('            # Overlap is inventory evidence only, not a matched bark or a detector miss.','''            # Shadow-only clips remain separate, indexed from validated block metadata.
            # Hash and PCM are verified again at issuance and playback.
            si=self.shadow_index()
            errors.extend(si.errors[:20])
            for cid,r in si.audio_rows.items():
                try:
                    if cid in rows or v_safe(self.live,'runs/'+cid).stat().st_size!=SR_AUDIO_BYTES:raise ValueError('Invalid shadow WAV size')
                    rows[cid]=dict(r)
                except (OSError,ValueError):
                    if len(errors)<100:errors.append('Missing or invalid shadow WAV: '+cid)
            # Overlap is inventory evidence only, not a matched bark or a detector miss.'''),
("        cid=r['id'];root,rel=(self.root,cid) if V_ORIG.fullmatch(cid) else (self.live,'runs/'+cid) if V_LIVE.fullmatch(cid) else (None,None)\n        if root is None:raise ValueError('Invalid recording identifier')\n        raw=v_read(root,rel,V_MAX_WAV)",'''        cid=r['id'];shadow=bool(SR_AUDIO_ID.fullmatch(cid));root,rel=(self.root,cid) if V_ORIG.fullmatch(cid) else (self.live,'runs/'+cid) if V_LIVE.fullmatch(cid) or shadow else (None,None)
        if root is None:raise ValueError('Invalid recording identifier')
        raw=sr_read(root,rel,SR_AUDIO_BYTES) if shadow else v_read(root,rel,V_MAX_WAV)
        if shadow and (len(raw)!=SR_AUDIO_BYTES or r['source']!='shadow'):raise ValueError('Invalid shadow WAV')'''),
("            n=w.getnframes()\n            if not n or len(w.readframes(n))!=2*n or abs(n/48000-(r['end']-r['start']))>2:raise ValueError('Invalid audio length')", "            n=w.getnframes()\n            if shadow and (n!=192000 or abs(n/48000-(r['end']-r['start']))>.01):raise ValueError('Invalid shadow PCM duration')\n            if not n or len(w.readframes(n))!=2*n or abs(n/48000-(r['end']-r['start']))>2:raise ValueError('Invalid audio length')"),
("                else:pools[r['category']].append(r)","                elif r['category'] in pools:pools[r['category']].append(r)"),
]
if __name__=='__main__':
    s=(P/'dashboard_fixture_rc13.py').read_text()
    for a,b in patch:
        if s.count(a)!=1:raise ValueError('anchor '+a[:120])
        s=s.replace(a,b,1)
    (P/'dashboard_review_fixture.py').write_text(s)
    (P/'rc14_review_patch.json').write_text(json.dumps(patch,ensure_ascii=False))
