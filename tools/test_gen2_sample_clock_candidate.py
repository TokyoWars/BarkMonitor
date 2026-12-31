"""Exercise exact recorder classes, no device, private recording or service."""
import ast
import collections
import hashlib
import math
import os
from pathlib import Path
import struct
import unittest
import numpy as np
from build_gen2_sample_clock_candidate import build, BASE_SHA, REPLACEMENTS

RATE=48000
BLOCK=96000
PACKET=12000
T0=1800000000.0
SRC=Path(os.environ["GEN2_RECORDER_SOURCE"]).read_bytes()

def core(raw):
    tree=ast.parse(raw)
    nodes=[n for n in tree.body if isinstance(n,ast.ClassDef) and n.name in {"Stream","PacketDecoder"}]
    assert len(nodes)==2
    env=dict(np=np,math=math,collections=collections,struct=struct,SR=RATE,BLOCK=BLOCK)
    exec(compile(ast.Module(body=nodes,type_ignores=[]),"<exact pinned recorder classes>","exec"),env)
    return env["Stream"],env["PacketDecoder"]

class Harness:
    def __init__(self,source,audit_every=4*RATE):
        stream,decoder=core(source)
        self.scored=[];self.audit=[]
        self.s=stream(self.score,self.save,audit_every=audit_every)
        self.d=decoder()
        self.pos=0;self.receipt=T0;self.sample=0
    def score(self,pcm,seg,end,anchor):
        self.scored.append((pcm,seg,end,anchor));return True
    def save(self,pcm,seg,end,anchor):
        self.audit.append((pcm,seg,end,anchor));return True
    def push(self,frames=PACKET,gap=0,wall_jump=0,override=None,value=None):
        self.pos+=gap;self.receipt+=wall_jump+frames/RATE
        raw=(np.arange(self.sample,self.sample+frames,dtype=np.int64)%30001).astype("<i2")
        if value is not None:raw.fill(value)
        packet=struct.pack("<Idd",raw.nbytes,self.pos if override is None else override,self.receipt)+raw.tobytes()
        for end in (packet[:9],packet[9:]):
            for pcm,pos,receipt in self.d.feed(end):self.s.accept(pcm,pos,receipt)
        self.pos+=frames;self.sample+=frames
        return raw
    def seconds(self,n,**kwargs):
        return np.concatenate([self.push(**kwargs) for _ in range(4*n)])

class SampleClock(unittest.TestCase):
    def setUp(self):self.candidate=build(SRC)
    def test_exact_source_two_replacements(self):
        self.assertEqual(hashlib.sha256(SRC).hexdigest(),BASE_SHA)
        old=self.candidate
        for a,b in reversed(REPLACEMENTS):old=old.replace(b,a,1)
        self.assertEqual(old,SRC)
        compile(self.candidate,"<source-only candidate>","exec")
        with self.assertRaises(ValueError):build(SRC+b"\n")
    def test_production_silently_stitches_one_frame_gap(self):
        h=Harness(SRC);h.seconds(6,value=10)
        h.push(gap=1,value=20);h.seconds(2,value=20)
        self.assertEqual(h.s.count["sample_discontinuities"],0)
        self.assertEqual(h.s.segment,0)
        self.assertEqual(h.scored[-1][1:3],(0,8*RATE))
        self.assertTrue(np.any(h.scored[-1][0]==10))
        self.assertTrue(np.any(h.scored[-1][0]==20))
    def test_production_silently_stitches_one_frame_overlap(self):
        h=Harness(SRC);h.seconds(6);h.push(gap=-1);h.seconds(2)
        self.assertEqual(h.s.count["sample_discontinuities"],0)
        self.assertEqual(h.s.segment,0)
    def test_production_accepts_fractional_sample_positions(self):
        h=Harness(SRC);h.push(gap=.5);h.seconds(4)
        self.assertEqual(h.s.count["invalid_sample_timestamps"],0)
        self.assertEqual(h.s.count["sample_discontinuities"],0)
        self.assertEqual(h.s.segment,0)
        self.assertGreater(len(h.scored),0)
    def test_normal_path_identical(self):
        a,b=Harness(SRC),Harness(self.candidate)
        pcm=a.seconds(10);b.seconds(10)
        self.assertEqual(a.s.count,b.s.count)
        self.assertEqual(len(a.scored),len(b.scored));self.assertEqual(len(a.audit),len(b.audit))
        for x,y in zip(a.scored+a.audit,b.scored+b.audit):
            np.testing.assert_array_equal(x[0],y[0]);self.assertEqual(x[1:],y[1:])
        np.testing.assert_array_equal(b.scored[-1][0],pcm[-4*RATE:])
    def test_one_frame_gap_resets_and_recovers(self):
        h=Harness(self.candidate);h.seconds(8,value=111)
        h.push(gap=1,value=222);h.seconds(4,value=222)
        self.assertEqual(h.s.count["sample_discontinuities"],1)
        self.assertEqual(h.s.count["clock_discontinuities"],0)
        self.assertEqual(h.scored[-1][1:3],(1,4*RATE))
        self.assertTrue(np.all(h.scored[-1][0]==222));self.assertTrue(np.all(h.audit[-1][0]==222))
    def test_one_frame_overlap_resets_and_recovers(self):
        h=Harness(self.candidate);h.seconds(8)
        h.push(gap=-1);h.seconds(4)
        self.assertEqual(h.s.count["sample_discontinuities"],1)
        self.assertEqual(h.scored[-1][1:3],(1,4*RATE))
    def test_fractional_packet_refused_no_audio_from_it(self):
        h=Harness(self.candidate);h.seconds(8);h.push()
        h.push(override=h.pos+.5,value=1234)
        self.assertEqual(h.s.count["invalid_sample_timestamps"],1)
        self.assertEqual(h.s.count["discarded_frames"],2*PACKET)
        h.seconds(4,value=222)
        self.assertEqual(h.s.count["clock_discontinuities"],0)
        self.assertEqual(h.scored[-1][1:3],(1,4*RATE))
        self.assertTrue(np.all(h.scored[-1][0]==222))
    def test_exceeds_exact_double_range_refused(self):
        h=Harness(self.candidate);h.push(override=float(2**53))
        self.assertEqual(h.s.count["invalid_sample_timestamps"],1)
        self.assertEqual(h.s.count["capture_frames"],0)
    def test_float_rounding_cannot_hide_one_frame_past_range(self):
        h=Harness(self.candidate);h.push(frames=2,override=float(2**53-1))
        self.assertEqual(h.s.count["invalid_sample_timestamps"],1)
        self.assertEqual(h.s.count["capture_frames"],0)
    def test_accepted_end_exact_double_range(self):
        h=Harness(self.candidate);h.push(override=float(2**53-PACKET))
        self.assertEqual(h.s.count["invalid_sample_timestamps"],0)
        self.assertEqual(h.s.expected,2**53)
    def test_existing_wall_jump_behavior_unchanged(self):
        for jump in (-3,3):
            a,b=Harness(SRC),Harness(self.candidate)
            for h in (a,b):h.seconds(8);h.push(wall_jump=jump);h.seconds(4)
            self.assertEqual(a.s.count,b.s.count)
            self.assertEqual(b.s.count["clock_discontinuities"],1)
            self.assertEqual(b.scored[-1][1:3],(1,4*RATE))
    def test_partial_gap_accounting(self):
        h=Harness(self.candidate);h.seconds(8);h.push()
        h.push(gap=1);h.seconds(4)
        self.assertEqual(h.s.count["discarded_frames"],PACKET)
        self.assertEqual(h.s.count["warmup_frames"],2*BLOCK)
        self.assertEqual(h.s.count["capture_frames"],12*RATE+2*PACKET)
        self.assertEqual(len(h.s.pending),PACKET)
        self.assertEqual(h.s.count["capture_frames"],h.s.count["discarded_frames"]+
                         8*RATE+h.s.end+len(h.s.pending))
    def test_audit_schedule_restarts_in_segment(self):
        h=Harness(self.candidate);h.seconds(8)
        h.push(gap=1);h.seconds(8)
        self.assertEqual([(a[1],a[2]) for a in h.audit],
                         [(0,4*RATE),(0,8*RATE),(1,4*RATE),(1,8*RATE)])
    def test_rollover_callback_switch_does_not_reset(self):
        h=Harness(self.candidate);h.seconds(6);h.push()
        before=h.s.end,h.s.segment,h.s.anchor,len(h.s.pending)
        next_scores=[];next_audits=[]
        h.s.submit=lambda *args:next_scores.append(args) or True
        h.s.audit=lambda *args:next_audits.append(args) or True
        self.assertEqual(before,(h.s.end,h.s.segment,h.s.anchor,len(h.s.pending)))
        h.seconds(2)
        self.assertEqual(next_scores[0][1:3],(0,8*RATE))
        np.testing.assert_array_equal(next_scores[0][0][:2*RATE],h.scored[-1][0][-2*RATE:])
        self.assertEqual(h.s.count["clock_discontinuities"],0)
    def test_every_other_ast_node_unchanged(self):
        def parts(raw):
            tree=ast.parse(raw)
            st=next(x for x in tree.body if isinstance(x,ast.ClassDef) and x.name=="Stream")
            st.body=[x for x in st.body if not isinstance(x,ast.FunctionDef) or x.name!="accept"]
            return ast.dump(tree,include_attributes=False)
        self.assertEqual(parts(SRC),parts(self.candidate))

if __name__=="__main__":unittest.main()
