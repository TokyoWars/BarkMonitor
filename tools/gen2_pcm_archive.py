"""Off-production continuous original-PCM spool. No recorder installation/CLI.

A future separately authorized local shadow capture may submit packets from the
pinned decoder before classification. Bounded queue, immutable WAVs and indexed
raw packet headers; fail closed on loss, storage pressure or writer failure.
Complete means only every accepted packet is durably represented, never that
the microphone, clock, capture coverage or evidence is independently certified.
"""
import hashlib
import io
import json
import math
import os
from pathlib import Path
import queue
import re
import stat
import struct
import sys
import threading
import wave

RATE=48000
MAX_PACKET=12000
CHUNK_FRAMES=10*RATE
MAX_CHUNKS=9000  # one bounded archive session; no automatic rollover/deletion
QUEUE_PACKETS=128
MAX_PACKET_ROWS=4096
RESERVE=20*1024**3
RUN=re.compile(r"[0-9a-f]{32}\Z")
ZERO="0"*64


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def private_dir(parent,name,create=False):
    if create:
        os.mkdir(name,0o700,dir_fd=parent)
        os.fsync(parent)
    fd=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)
    s=os.fstat(fd)
    if s.st_uid!=os.getuid() or stat.S_IMODE(s.st_mode)!=0o700:
        os.close(fd);raise ValueError("private spool directory required")
    return fd


def create_file(fd,name,data):
    f=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
    with os.fdopen(f,"wb") as out:
        out.write(data);out.flush();os.fsync(out.fileno())
    os.fsync(fd)


def read_file(fd,name,limit):
    f=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
    try:
        s=os.fstat(f)
        if (not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or
            stat.S_IMODE(s.st_mode)!=0o600 or s.st_nlink!=1 or not 0<s.st_size<=limit):
            raise ValueError("unsafe archive file")
        with os.fdopen(os.dup(f),"rb") as stream:
            raw=stream.read(limit+1)
        end=os.fstat(f);current=os.stat(name,dir_fd=fd,follow_symlinks=False)
        key=lambda x:(x.st_dev,x.st_ino,x.st_size,x.st_mtime_ns,x.st_ctime_ns)
        if len(raw)!=s.st_size or key(s)!=key(end) or key(s)!=key(current):
            raise ValueError("archive file changed")
        return raw
    finally:
        os.close(f)


def open_archive(home,session,create=False):
    if not isinstance(session,str) or not RUN.fullmatch(session):
        raise ValueError("session identity")
    root=os.open(Path(home),os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        if os.fstat(root).st_uid!=os.getuid():
            raise ValueError("home owner mismatch")
        if create:
            try:os.mkdir("BarkMonitor-Gen2-PCM-Shadow",0o700,dir_fd=root)
            except FileExistsError:pass
            os.fsync(root)
        private=private_dir(root,"BarkMonitor-Gen2-PCM-Shadow")
        try:return private_dir(private,session,create)
        finally:os.close(private)
    finally:os.close(root)


class PacketArchive:
    """Single producer, one writer; local owner-provisioned shadow path only."""
    def __init__(self,home,session,*,free=None):
        self.fd=open_archive(home,session,True)
        self.free=free or (lambda:os.fstatvfs(self.fd).f_bavail*os.fstatvfs(self.fd).f_frsize)
        self.q=queue.Queue(QUEUE_PACKETS)
        self.lock=threading.Lock()
        self.stop=threading.Event()
        self.failure=None
        self.accepted=0;self.accepted_frames=0
        self.written=0;self.written_frames=0;self.chunks=0;self.head=ZERO
        self.thread=threading.Thread(target=self._work,daemon=True)
        self.thread.start()

    def submit(self,pcm,pos,receipt):
        # Record raw decoded header bits, including invalid timestamp values.
        # Do not silently discard raw samples on a clock anomaly.
        view=memoryview(pcm)
        if (view.ndim!=1 or view.itemsize!=2 or not view.c_contiguous or not 0<len(view)<=MAX_PACKET
                or view.format not in (("h","<h") if sys.byteorder=="little" else ("<h",))):
            with self.lock:self.failure=self.failure or "invalid_packet";self.stop.set()
            raise ValueError("invalid decoded packet")
        raw=view.cast("B").tobytes()
        header=struct.pack("<Idd",len(raw),pos,receipt).hex()
        with self.lock:
            if self.stop.is_set() or self.failure is not None:
                raise RuntimeError("archive unavailable")
            try:self.q.put_nowait((self.accepted,header,raw))
            except queue.Full:
                self.failure="queue_full";self.stop.set()
                raise RuntimeError("archive queue full") from None
            self.accepted+=1;self.accepted_frames+=len(raw)//2

    def _write(self,packets):
        if self.chunks>=MAX_CHUNKS:raise ValueError("archive session bound")
        pcm=b"".join(p[2] for p in packets)
        if len(pcm)>2*(CHUNK_FRAMES+MAX_PACKET):raise ValueError("chunk bound")
        buf=io.BytesIO()
        with wave.open(buf,"wb") as w:
            w.setnchannels(1);w.setsampwidth(2);w.setframerate(RATE);w.writeframes(pcm)
        raw=buf.getvalue()
        rows=[];offset=0
        for seq,header,data in packets:
            if seq!=self.written+len(rows):raise ValueError("packet order")
            rows.append([seq,offset,header]);offset+=len(data)//2
        index=canonical(dict(schema=1,chunk=self.chunks,previous=self.head,
            wav_sha256=digest(raw),frames=offset,packets=rows))
        if self.free()-len(raw)-len(index)<RESERVE:
            raise OSError("shadow disk reserve")
        name=f"{self.chunks:06d}"
        create_file(self.fd,name+".wav",raw)
        create_file(self.fd,name+".json",index)
        self.head=digest(index);self.chunks+=1
        self.written+=len(rows);self.written_frames+=offset

    def _work(self):
        packets=[];frames=0
        try:
            while True:
                try:p=self.q.get(timeout=.1)
                except queue.Empty:
                    if self.stop.is_set():
                        if packets:self._write(packets)
                        return
                    continue
                packets.append(p);frames+=len(p[2])//2
                if frames>=CHUNK_FRAMES or len(packets)>=MAX_PACKET_ROWS:
                    self._write(packets);packets=[];frames=0
        except Exception:
            with self.lock:
                self.failure=self.failure or "writer_failed";self.stop.set()

    def invalidate(self):
        """Caller must invalidate on decoder, capture, rollover or scoring failure."""
        with self.lock:
            self.failure=self.failure or "candidate_failed";self.stop.set()

    def close(self,timeout=15):
        with self.lock:
            if self.fd is None:raise RuntimeError("archive already closed")
            self.stop.set()
        self.thread.join(timeout)
        if self.thread.is_alive():
            # Do not close a descriptor owned by a live writer, and do not seal.
            with self.lock:self.failure=self.failure or "writer_timeout"
            raise RuntimeError("archive drain timed out")
        try:
            if self.failure or not self.accepted or (self.accepted,self.accepted_frames)!=(self.written,self.written_frames):
                raise RuntimeError("archive incomplete")
            terminal=canonical(dict(schema=1,chunks=self.chunks,packets=self.written,
                frames=self.written_frames,head=self.head))
            if self.free()-len(terminal)<RESERVE:raise OSError("shadow disk reserve")
            create_file(self.fd,"closed.json",terminal)
            return digest(terminal)
        finally:
            os.close(self.fd);self.fd=None


def archive_then_accept(archive,live,pcm,pos,receipt):
    """Exact decoder packet boundary before existing live.accept; no new mic."""
    # Call only in an isolated, separately approved candidate. On failure stop
    # that candidate; the existing original recorder must remain untouched.
    archive.submit(pcm,pos,receipt)
    try:live.accept(pcm,pos,receipt)
    except BaseException:
        archive.invalidate()
        raise


def verify_archive(home,session,expected_terminal):
    """Independently re-read a closed bounded session, never output audio/rows."""
    fd=open_archive(home,session)
    try:
        terminal_raw=read_file(fd,"closed.json",4096)
        if digest(terminal_raw)!=expected_terminal:raise ValueError("terminal anchor mismatch")
        terminal=json.loads(terminal_raw)
        if set(terminal)!={"schema","chunks","packets","frames","head"} or terminal["schema"]!=1:
            raise ValueError("terminal schema")
        count=terminal["chunks"]
        if type(count) is not int or not 1<=count<=MAX_CHUNKS:raise ValueError("chunk count")
        names={"closed.json"}|{f"{n:06d}.{ext}" for n in range(count) for ext in ("wav","json")}
        if set(os.listdir(fd))!=names:raise ValueError("unindexed or missing file")
        total=seq=0;head=ZERO;expected=None;discontinuities=invalid=0
        for i in range(count):
            prefix=f"{i:06d}"
            raw=read_file(fd,prefix+".wav",44+2*(CHUNK_FRAMES+MAX_PACKET))
            idx=read_file(fd,prefix+".json",4*1024**2);doc=json.loads(idx)
            if set(doc)!={"schema","chunk","previous","wav_sha256","frames","packets"} or doc["schema"]!=1 or doc["chunk"]!=i or doc["previous"]!=head or doc["wav_sha256"]!=digest(raw):
                raise ValueError("chunk commitment")
            with wave.open(io.BytesIO(raw),"rb") as w:
                n=w.getnframes()
                if w.getparams()[:3]!=(1,2,RATE) or w.getcomptype()!="NONE" or n!=doc["frames"] or len(w.readframes(n))!=2*n:raise ValueError("PCM mismatch")
            offset=0
            if not isinstance(doc["packets"],list) or not 0<len(doc["packets"])<=MAX_PACKET_ROWS:
                raise ValueError("packet row bound")
            for packet in doc["packets"]:
                number,off,header=packet
                if type(number) is not int or type(off) is not int or number!=seq or off!=offset or not isinstance(header,str) or len(header)!=40:
                    raise ValueError("packet index")
                size,pos,receipt=struct.unpack("<Idd",bytes.fromhex(header))
                if size%2 or not 0<size<=2*MAX_PACKET:raise ValueError("packet length")
                frames=size//2
                if not (math.isfinite(pos) and pos.is_integer() and 0<=pos<=2**53-frames and math.isfinite(receipt)):
                    invalid+=1;expected=None
                else:
                    if expected is not None and pos!=expected:discontinuities+=1
                    expected=pos+frames
                offset+=frames;seq+=1
            if offset!=n or not n:raise ValueError("PCM/packet total mismatch")
            total+=n;head=digest(idx)
        if (total,seq,head)!=(terminal["frames"],terminal["packets"],terminal["head"]):
            raise ValueError("terminal totals")
        if set(os.listdir(fd))!=names:raise ValueError("archive changed")
        return dict(chunks=count,packets=seq,frames=total,reported_sample_coordinate_breaks=discontinuities,
                    invalid_header_count=invalid,accepted_packet_archive_verified=True,
                    continuous_microphone_capture_verified=False,clock_mapping_verified=False,
                    production_ready=False)
    finally:os.close(fd)
