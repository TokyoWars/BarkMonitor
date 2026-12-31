"""Pinned recorder decoder/Stream integration on generated PCM, no microphone."""
import ast
import collections
import hashlib
import math
import os
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from unittest.mock import patch
import wave
import numpy as np

import gen2_pcm_archive as a

SOURCE_SHA="5dfb84023caa67dc3aac25494607b26b93017debd07fefdcee6e240c2515e9f2"
SID="1"*32

def exact():
    raw=Path(os.environ["GEN2_RECORDER_SOURCE"]).read_bytes()
    assert hashlib.sha256(raw).hexdigest()==SOURCE_SHA
    tree=ast.parse(raw)
    nodes=[n for n in tree.body if isinstance(n,ast.ClassDef) and n.name in ("PacketDecoder","Stream")]
    env=dict(np=np,math=math,collections=collections,struct=struct,SR=48000,BLOCK=96000)
    exec(compile(ast.Module(body=nodes,type_ignores=[]),"<exact recorder>", "exec"),env)
    return env["PacketDecoder"](),env["Stream"](lambda *args:True,lambda *args:True)

class Archive(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.home=Path(self.tmp.name)
        self.p=self.home/"BarkMonitor-Gen2-PCM-Shadow"/SID
        self.free=lambda:100*1024**3

    def open(self,**kwargs):
        return a.PacketArchive(self.home,SID,free=kwargs.get("free",self.free))

    def test_exact_decoder_before_scoring_all_pcm_preserved(self):
        decoder,stream=exact()
        class Live:
            def accept(self,*p):stream.accept(*p)
        arc=self.open()
        expected=[]
        for i in range(44):
            pcm=(np.arange(12000,dtype=np.int16)+i).astype("<i2")
            expected.append(pcm.tobytes())
            packet=struct.pack("<Idd",pcm.nbytes,i*12000,1800000000.+(i+1)/4)+pcm.tobytes()
            for part in (packet[:19],packet[19:]):
                for item in decoder.feed(part):a.archive_then_accept(arc,Live(),*item)
        decoder.finish()
        anchor=arc.close();result=a.verify_archive(self.home,SID,anchor)
        raw=[]
        for path in sorted(self.p.glob("*.wav")):
            with wave.open(str(path),"rb") as w:raw.append(w.readframes(w.getnframes()))
        self.assertEqual(b"".join(raw),b"".join(expected))
        self.assertEqual(result["frames"],44*12000)
        self.assertEqual(result["packets"],44)
        self.assertEqual(result["chunks"],2)
        self.assertEqual(stream.count["capture_frames"],44*12000)
        self.assertFalse(result["continuous_microphone_capture_verified"])

    def test_invalid_and_gap_remain_raw_not_silence(self):
        arc=self.open()
        for pos in (0,12001,float("nan"),36000):
            arc.submit(np.zeros(12000,dtype="<i2"),pos,1800000000.)
        result=a.verify_archive(self.home,SID,arc.close())
        self.assertEqual(result["frames"],48000)
        self.assertEqual(result["reported_sample_coordinate_breaks"],1)
        self.assertEqual(result["invalid_header_count"],1)
        self.assertFalse(result["clock_mapping_verified"])

    def test_disk_low_no_closed(self):
        arc=self.open(free=lambda:a.RESERVE)
        arc.submit(np.zeros(100,dtype="<i2"),0,1.)
        with self.assertRaises(RuntimeError):arc.close()
        self.assertFalse((self.p/"closed.json").exists())

    def test_queue_full_no_seal(self):
        original=a.PacketArchive._write
        gate=threading.Event()
        def blocked(self,packets):
            gate.wait(5);original(self,packets)
        with patch.object(a,"CHUNK_FRAMES",1),patch.object(a,"QUEUE_PACKETS",1),patch.object(a.PacketArchive,"_write",blocked):
            arc=self.open();p=np.zeros(1,dtype="<i2")
            try:
                with self.assertRaises(RuntimeError):
                    for i in range(10):arc.submit(p,i,1.)
            finally:gate.set()
            with self.assertRaises(RuntimeError):arc.close()
            self.assertFalse((self.p/"closed.json").exists())

    def test_partial_create_is_not_verified(self):
        original=a.create_file
        def fail_index(fd,name,data):
            if name.endswith(".json"):raise OSError("fixture failure")
            original(fd,name,data)
        with patch.object(a,"create_file",fail_index):
            arc=self.open();arc.submit(np.zeros(100,dtype="<i2"),0,1.)
            with self.assertRaises(RuntimeError):arc.close()
        self.assertTrue((self.p/"000000.wav").exists())
        self.assertFalse((self.p/"closed.json").exists())
        with self.assertRaises(FileNotFoundError):a.verify_archive(self.home,SID,"f"*64)

    def test_tampered_wav_and_unknown_file_rejected(self):
        arc=self.open();arc.submit(np.zeros(100,dtype="<i2"),0,1.);anchor=arc.close()
        p=self.p/"000000.wav";raw=p.read_bytes();p.write_bytes(raw[:-1]+b"\x01")
        with self.assertRaises(ValueError):a.verify_archive(self.home,SID,anchor)
        p.write_bytes(raw);(self.p/"unknown").write_bytes(b"x")
        with self.assertRaises(ValueError):a.verify_archive(self.home,SID,anchor)

    def test_create_only_and_anchor(self):
        arc=self.open();arc.submit(np.zeros(10,dtype="<i2"),0,1.);anchor=arc.close()
        with self.assertRaises(FileExistsError):self.open()
        with self.assertRaises(ValueError):a.verify_archive(self.home,SID,"f"*64)
        self.assertEqual(a.verify_archive(self.home,SID,anchor)["packets"],1)

    def test_wrong_pcm_dtype_fails_closed(self):
        arc=self.open()
        with self.assertRaises(ValueError):arc.submit(np.zeros(10,dtype=">i2"),0,1.)
        with self.assertRaises(RuntimeError):arc.close()
        self.assertFalse((self.p/"closed.json").exists())

    def test_empty_session_never_complete(self):
        arc=self.open()
        with self.assertRaises(RuntimeError):arc.close()

    def test_symlink_root_refused(self):
        (self.home/"BarkMonitor-Gen2-PCM-Shadow").symlink_to(self.home)
        with self.assertRaises(OSError):self.open()

    def test_archive_failure_not_forwarded_to_candidate(self):
        class Failed:
            def submit(self,*args):raise RuntimeError("test")
        class Live:
            def accept(self,*args):raise AssertionError("must not score unarchived packet")
        with self.assertRaises(RuntimeError):a.archive_then_accept(Failed(),Live(),None,0.,1.)

    def test_processing_or_partial_decoder_failure_no_seal(self):
        arc=self.open()
        class Live:
            def accept(self,*args):raise RuntimeError("fixture scoring failure")
        with self.assertRaises(RuntimeError):a.archive_then_accept(arc,Live(),np.zeros(5,dtype="<i2"),0.,1.)
        with self.assertRaises(RuntimeError):arc.close()
        self.assertTrue((self.p/"000000.wav").exists())
        self.assertFalse((self.p/"closed.json").exists())
