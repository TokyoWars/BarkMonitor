"""Actual pinned writer source against disposable generated PCM, no microphone."""
import ast
import datetime as dt
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import time
import unittest
import wave
import numpy as np

import gen2_live_checkpoint as cp
import gen2_recorder_prefix_catalog as catalog

def writer():
    raw=Path(os.environ["GEN2_RECORDER_SOURCE"]).read_bytes()
    assert hashlib.sha256(raw).hexdigest()==catalog.EXPECTED["script_sha256"]
    names={"digest","utc","sa_dir","sa_usage","storage_serialized","ShadowAudio","audit_save","candidate_result"}
    tree=ast.parse(raw)
    nodes=[n for n in tree.body if isinstance(n,(ast.FunctionDef,ast.ClassDef)) and n.name in names]
    assert len(nodes)==len(names)
    env=dict(Path=Path,dt=dt,hashlib=hashlib,io=io,math=math,os=os,re=re,stat=stat,time=time,wave=wave,np=np,
        SR=48000,SA_RATE=48000,SA_FRAMES=192000,SA_BUDGET=None,SA_RESERVE=20*1024**3,
        SA_RUN=re.compile(r"\d{8}T\d{6}Z-[0-9a-f]{8}\Z"),_STORAGE_LOCK=threading.Lock(),
        WINDOW=24000,MARGIN=.5,predict=lambda *args:[],extract=None)
    exec(compile(ast.Module(body=nodes,type_ignores=[]),"<exact writer>", "exec"),env)
    return env

class PrefixCatalog(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.home=Path(self.tmp.name)
        self.base=self.home/"BarkPrint-Live"
        self.run_id="20261231T010203Z-12345678";self.run=self.base/"runs"/self.run_id
        self.run.mkdir(parents=True)
        (self.home/"BarkMonitor-Gen2-Checkpoints").mkdir(mode=0o700)
        self.status=dict(run_id=self.run_id,status="running",pid=42,**catalog.EXPECTED)
        (self.base/"status.json").write_text(json.dumps(self.status))
        for name in cp.LOGS:(self.run/name).write_bytes(b"")
        e=writer();clock=lambda:dt.datetime(2026,12,31,tzinfo=dt.timezone.utc)
        free=lambda:100*1024**3;anchor=1800000000.;end=300*48000
        self.audit=e["audit_save"](self.base,self.run,np.zeros(480000,dtype="<i2"),2,end,anchor,free=free,clock=clock)
        self.audit.update(segment=2,block_end_frame=end,note="Periodic independent audit; not selected by recognition.")
        sh=e["ShadowAudio"](self.run,free=free,clock=clock)
        self.block=e["candidate_result"](np.ones(192000,dtype="<i2"),2,end,anchor,None,sh,scorer=lambda *args:[(0,.6)])
        self.quiet=e["candidate_result"](np.ones(192000,dtype="<i2"),2,end+96000,anchor,None,sh,scorer=lambda *args:[])
        self.write()
    def write(self):
        (self.run/"audits.jsonl").write_text(json.dumps(self.audit)+"\n")
        (self.run/"v05-standalone-blocks.jsonl").write_text(json.dumps(self.block)+"\n"+json.dumps(self.quiet)+"\n")
    def anchor(self):
        return cp.capture(self.home)["checkpoint_sha256"]
    def test_actual_writer_exact_private_sample_spans(self):
        self.anchor_saved=self.anchor();records=catalog.private_catalog(self.home,self.anchor_saved)
        self.assertEqual(len(records),2)
        by={r["source"]:r for r in records.values()}
        self.assertEqual(by["audit"]["start_frame"],300*48000-480000)
        self.assertEqual(by["shadow"]["start_frame"],300*48000-192000)
        self.assertEqual(by["audit"]["sha"],self.audit["sha256"])
        for r in records.values():
            self.assertFalse(r["identity_verified"])
            self.assertFalse(r["source_verified"])
            self.assertNotIn("windows",r)
            self.assertNotIn("epoch_approx",r)
        # Metadata-only, even when a linked audio file cannot be opened.
        for r in records.values():(self.base/"runs"/r["id"]).unlink()
        self.assertEqual(records,catalog.private_catalog(self.home,self.anchor_saved))
    def test_full_day_writer_prefix_over_old_limit(self):
        import time
        e=writer()
        pcm=np.zeros(192000,dtype="<i2")
        path=self.run/"v05-standalone-blocks.jsonl"
        count=43200
        start=time.monotonic()
        # Mock shadow persistence only; actual writer produces the metadata.
        # A modest number of positive windows pushes a full day beyond 8 MiB.
        class MetadataOnly:
            def save(self, raw, segment, end, anchor):
                return dict(path=f"shadow-audio/2026-12-31/shadow-{segment}-{end}.wav",
                            sha256="a"*64, frames=192000, bytes=44+384000)
        archive=MetadataOnly()
        with path.open("wb") as out:
            for i in range(count):
                score=(lambda *args:[(0,.6)]) if i < 600 else (lambda *args:[])
                row=e["candidate_result"](pcm,0,192000+i*96000,1800000000.,None,archive,scorer=score)
                out.write((json.dumps(row,separators=(",",":"),allow_nan=False)+"\n").encode())
        self.assertGreater(path.stat().st_size,8*1024**2)
        self.assertLess(path.stat().st_size,32*1024**2)
        (self.run/"audits.jsonl").write_bytes(b"")
        from unittest.mock import patch
        import gen2_prefix_observer
        with patch.object(gen2_prefix_observer,"MAX_BYTES",32*1024**2):
            digest=self.anchor()
            self.assertEqual(len(catalog.private_catalog(self.home,digest)),600)
        print("Full-day source-writer metadata trial:", count, path.stat().st_size,
              "bytes;", round(time.monotonic()-start,3), "seconds")
        
    def test_stream_rejects_oversized_row(self):
        p=self.run/"v05-standalone-blocks.jsonl"
        p.write_bytes(b'{"x":"' + b'a'*65536 + b'"}\n')
        with self.assertRaises(ValueError):
            catalog.private_catalog(self.home,self.anchor())
    def test_stream_rejects_oversized_audit_prefix(self):
        (self.run/"audits.jsonl").write_bytes(b"a"*(4*1024**2)+b"\n")
        with self.assertRaises(ValueError):
            catalog.private_catalog(self.home,self.anchor())

    def test_appended_tail_excluded(self):
        a=self.anchor()
        with (self.run/"audits.jsonl").open("ab") as f:f.write(b'{"uncommitted": true}\n')
        self.assertEqual(len(catalog.private_catalog(self.home,a)),2)
    def test_mutated_prefix(self):
        a=self.anchor();self.audit["duration_seconds"]=9;self.write()
        with self.assertRaises(ValueError):catalog.private_catalog(self.home,a)
    def test_wrong_coordinates(self):
        self.audit["block_end_frame"]+=300*48000;self.write()
        with self.assertRaises(ValueError):catalog.private_catalog(self.home,self.anchor())
    def test_missing_audit_link(self):
        self.audit["audio"]=None;self.write()
        with self.assertRaises(ValueError):catalog.private_catalog(self.home,self.anchor())
    def test_missing_shadow_link(self):
        self.block.pop("audio");self.write()
        with self.assertRaises(ValueError):catalog.private_catalog(self.home,self.anchor())
    def test_duplicate_coordinates(self):
        self.quiet["block_end_frame"]=self.block["block_end_frame"];self.write()
        with self.assertRaises(ValueError):catalog.private_catalog(self.home,self.anchor())
    def test_legacy_stream_rejected(self):
        (self.run/"candidates.jsonl").write_bytes(b'{}\n')
        with self.assertRaises(ValueError):catalog.private_catalog(self.home,self.anchor())
    def test_status_source_drift(self):
        a=self.anchor();self.status["pid"]+=1;(self.base/"status.json").write_text(json.dumps(self.status))
        with self.assertRaises(ValueError):catalog.private_catalog(self.home,a)

    def test_rc72_catalog_join_full_link_and_hash(self):
        claims=catalog.private_catalog(self.home,self.anchor())
        actual={k:dict(id=k,sha256=c["sha"],source=c["source"],start=1800000000.,
                       end=1800000000.+c["frames"]/48000) for k,c in claims.items()}
        self.assertEqual(catalog.join_catalog_claims(claims,actual),claims)
        key=next(iter(claims))
        actual[key]["sha256"]="f"*64
        with self.assertRaises(ValueError):catalog.join_catalog_claims(claims,actual)
        actual[key]["sha256"]=claims[key]["sha"]
        actual[key]["end"]+=.1
        with self.assertRaises(ValueError):catalog.join_catalog_claims(claims,actual)
        actual.pop(key)
        with self.assertRaises(ValueError):catalog.join_catalog_claims(claims,actual)
