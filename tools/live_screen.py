"""Off-production Gen2 live interval screen, deliberately no audio, HTTP, I/O or
production integration. The only current source adapter is the exact v0.5
positive-window log, whose rows do NOT establish identity, confidence, silence,
or precise UTC. A separately validated target model + clock bridge is required
for the future typed block path. Caller must be a trusted local observer; never
accept model/clock identity/validation flags from browser or remote inputs.
"""
from dataclasses import dataclass
from collections import deque
import datetime as dt
import hashlib
import json
import math
import re

RATE = 48000
BLOCK = 2*RATE
WINDOW = RATE//2
HOP = RATE//4
DAY = 86400*RATE
GAP = 30*RATE
STALE_FRAME = 10*RATE
MAX_LOG = 32*1024**2
MAX_LINE = 16384
MAX_BLOCKS = 86400//2+64
MAX_WINDOWS = 8
RECORDER_SHA = "5dfb84023caa67dc3aac25494607b26b93017debd07fefdcee6e240c2515e9f2"
MODEL_SHA = "d90fb80faa02dd2321e9ca8d844de4d159679bcc23cda8094608b09abf4391b8"
HELPER_SHA = "fe4394fd4c499716e80ff07743a4cb96a088d22fe869fb4810dd9988e18dc988"
REF_SHA = "a5e4c29be35beee08247ec051439f18cb03f9c0330a5f9a0d1fa893cd4c1dfdc"
HASH = re.compile("[a-f0-9]{64}\\Z")
RUN = re.compile(r"\d{8}T\d{6}Z-[0-9a-f]{8}\Z")
LABELS = frozenset(("target_dog", "other_dog", "aircraft", "rooster", "machinery",
                    "vehicles", "wind", "leaves", "birds", "water", "other_environment",
                    "unsure", "quiet"))

def frame_time(value):
    """UTC report timestamp to integer nominal frames, not proven UTC precision."""
    if not isinstance(value, str) or len(value)>40:
        raise ValueError("UTC timestamp")
    t = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.utcoffset() != dt.timedelta(0):
        raise ValueError("UTC required")
    delta=t-dt.datetime(1970,1,1,tzinfo=dt.timezone.utc)
    return (delta.days*86400 + delta.seconds)*RATE + round(delta.microseconds*RATE/1_000_000)

def integer(v):
    return type(v) is int

def number(v):
    return type(v) in (int,float) and math.isfinite(v)

def union(intervals, lo, hi):
    pieces=[]
    for a,b in sorted((max(a,lo),min(b,hi)) for a,b in intervals if a<hi and b>lo):
        if a>=b: continue
        if pieces and a<=pieces[-1][1]:
            pieces[-1]=(pieces[-1][0],max(pieces[-1][1],b))
        else: pieces.append((a,b))
    return pieces

def duration(pieces):
    return sum(b-a for a,b in pieces)

def longest_screen(pieces, coverage):
    """Only bridge <=30 seconds when the entire gap has observed score support.

    This is a candidate span, not observed continuous barking or a legal finding.
    Never bridge missing coverage, even if a gap is shorter than 30 seconds.
    """
    longest=0
    start=end=None
    j=0
    for a,b in pieces:
        if end is not None and a-end<=GAP:
            while j<len(coverage) and coverage[j][1]<end:
                j+=1
            supported=(a==end or (j<len(coverage) and coverage[j][0]<=end and coverage[j][1]>=a))
        else: supported=False
        if start is None or not supported: start=a
        end=b
        longest=max(longest,end-start)
    return longest

def buckets(pieces, end):
    """24 consecutive exact one-hour buckets ending at as-of, additive."""
    lo=end-DAY; hour=3600*RATE
    out=[]; j=0
    for i in range(24):
        a,b=lo+i*hour,lo+(i+1)*hour
        while j<len(pieces) and pieces[j][1]<=a: j+=1
        k=j; total=0
        while k<len(pieces) and pieces[k][0]<b:
            p,q=pieces[k]; total+=max(0,min(q,b)-max(p,a));k+=1
        out.append(total)
    if sum(out)!=duration(pieces):raise ValueError("bucket conservation")
    return out

@dataclass(frozen=True)
class Window:
    start: int
    end: int
    label: str
    confidence: float|None = None

@dataclass(frozen=True)
class Block:
    """Trusted local classified output or exact v0.5 adaptation, never remote JSON.

    source_epoch changes on process restart/unverified rollover; segment changes on
    sample/clock reset. block_end is source frame coordinate, epoch_end is UTC
    nominal frames. capture_envelope is nullable verified timing from same local
    clock domain (receipt, classify_done, observation in monotonic nanoseconds).
    """
    source_epoch: str
    segment: int
    block_end: int
    epoch_end: int
    windows: tuple
    identity_available: bool
    clock_verified: bool
    clock_uncertainty_frames: int|None = None
    capture_envelope: tuple|None = None

def validate_block(b):
    if (type(b) is not Block or not isinstance(b.source_epoch,str) or not RUN.fullmatch(b.source_epoch)
        or not integer(b.segment) or b.segment<0 or not integer(b.block_end)
        or b.block_end<2*BLOCK or b.block_end%BLOCK or not integer(b.epoch_end)
        or type(b.identity_available) is not bool or type(b.clock_verified) is not bool
        or type(b.windows) is not tuple or len(b.windows)>MAX_WINDOWS):
        raise ValueError("block contract")
    if b.clock_verified:
        if not integer(b.clock_uncertainty_frames) or not 0<=b.clock_uncertainty_frames<=RATE:
            raise ValueError("clock uncertainty")
    elif b.clock_uncertainty_frames is not None:
        raise ValueError("unverified UTC uncertainty")
    seen=set()
    for w in b.windows:
        if (type(w) is not Window or not integer(w.start) or not integer(w.end)
            or w.end-w.start!=WINDOW or w.start%HOP or
            not b.block_end-BLOCK-HOP<=w.start<=b.block_end-WINDOW or w.start in seen):
            raise ValueError("window frame")
        seen.add(w.start)
        if b.identity_available:
            if w.label not in LABELS or w.confidence is not None and (not number(w.confidence) or not 0<=w.confidence<=1):
                raise ValueError("class confidence")
        elif w.label!="any_bark_candidate" or w.confidence is not None:
            raise ValueError("current source has no class/confidence")
    if b.capture_envelope is not None:
        e=b.capture_envelope
        if type(e) is not tuple or len(e)!=3 or any(not integer(t) or t<0 for t in e) or not e[0]<=e[1]<=e[2]:
            raise ValueError("measured monotonic timing")
    return b

class V05Adapter:
    """Exact current recorder schema. Does not attest actual process by itself.

    Report/worker consistency checked before reading current run log; the trusted
    local read path must attest the actual process, current run and fixed paths.
    Ignore audio links and never surface rows/identifiers or private recordings.
    """
    def __init__(self, source, base, worker):
        if type(source) is not bytes or hashlib.sha256(source).hexdigest()!=RECORDER_SHA:
            raise ValueError("exact recorder source required")
        if not isinstance(base,dict) or not isinstance(worker,dict):
            raise ValueError("status objects")
        run=base.get("run_id")
        if (not isinstance(run,str) or not RUN.fullmatch(run) or worker.get("run_id")!=run or
            not integer(base.get("pid")) or base["pid"]<=0 or worker.get("pid")!=base["pid"] or
            base.get("script_sha256")!=RECORDER_SHA or base.get("capture_sha256")!=HELPER_SHA or
            base.get("version")!="0.5-dev1-independent" or
            any(x.get("mode")!="v05_independent_live" or x.get("model_sha256")!=MODEL_SHA or
                x.get("reference_sha256")!=REF_SHA or x.get("v04_evaluated") is not False or
                x.get("suppression") is not False or x.get("identity_validated") is not False
                for x in (base,worker))):
            raise ValueError("source/status provenance")
        if base.get("status")!="running" or worker.get("state")!="running" or any(
            worker.get(k)!=0 or not integer(worker.get(k)) for k in ("errors","dropped_blocks")):
            raise ValueError("current scoring unhealthy")
        self.run=run
        self.base,self.worker=base.copy(),worker.copy()
    def source_fresh(self, now_frame):
        """Existing 5-second status publication; independent actual process
        and file provenance are separate trusted-local requirements."""
        try:
            if not integer(now_frame):return False
            times=(self.base["updated_utc"],self.base["last_packet_utc"],
                   self.worker["updated_utc"],self.worker["last_scored_utc"])
            return all(0<=now_frame-frame_time(t)<=STALE_FRAME for t in times)
        except (KeyError,ValueError,TypeError,OverflowError):
            return False
    def mic_level_snapshot(self, now_frame, *, actual_local_attested=False):
        """Level only from existing actual packet RMS status, no invented waveform
        or listening path. Trusted local adapter must attest process/source."""
        x=self.base.get("mic_rms_dbfs")
        try:when=frame_time(self.base["last_packet_utc"])
        except (KeyError,ValueError,TypeError,OverflowError):when=None
        fresh=actual_local_attested is True and self.source_fresh(now_frame) and number(x) and -180<=x<=0
        return dict(mic_status="current" if fresh else "stale_or_unverified",rms_dbfs=x if fresh else None,
                    packet_timestamp_frame=when if fresh else None, timestamp_basis="receipt_derived_approximate",
                    waveform=None,live_listening_available=False)
    def decode(self, line):
        if type(line) is not bytes or not 0<len(line)<=MAX_LINE:
            raise ValueError("line length")
        def obj(pairs):
            d={}
            for k,v in pairs:
                if k in d:raise ValueError("duplicate JSON key")
                d[k]=v
            return d
        x=json.loads(line,object_pairs_hook=obj,parse_constant=lambda _: (_ for _ in ()).throw(ValueError("non-finite JSON")))
        if (not isinstance(x,dict) or set(x)-{"schema","mode","segment","block_end_frame",
            "block_end_utc","v05_strong_windows","v04_evaluated","windows","audio"} or
            x.get("schema")!=1 or type(x.get("schema")) is not int or
            x.get("mode")!="v05_independent_unverified" or x.get("v04_evaluated") is not False or
            not isinstance(x.get("windows"),list) or x.get("v05_strong_windows")!=len(x["windows"]) or
            not integer(x.get("v05_strong_windows")) or len(x["windows"])>MAX_WINDOWS):
            raise ValueError("score row")
        f=x["block_end_frame"]; end=frame_time(x["block_end_utc"]); wins=[]
        for q in x["windows"]:
            if (not isinstance(q,dict) or set(q)!={"frame","epoch_approx","duration_seconds","v05_margin"}
                or not integer(q["frame"]) or q["duration_seconds"]!=.5 or not number(q["v05_margin"])
                or not .15<=q["v05_margin"]<=1 or not number(q["epoch_approx"])
                or abs(q["epoch_approx"]*RATE-(end+q["frame"]-f))>.01*RATE):
                raise ValueError("score window")
            wins.append(Window(q["frame"],q["frame"]+WINDOW,"any_bark_candidate"))
        return validate_block(Block(self.run,x["segment"],f,end,tuple(wins),False,False))

class AppendCursor:
    """Pure incremental byte cursor for a *single* already authorized log fd.

    Caller supplies verified file identity and exact read offset. Only complete
    newline-terminated rows are emitted. No arbitrary read or path operation.
    Cursor cannot certify unchanged prior bytes; an immutable prefix/fence is a
    separate requirement. Inode replace, truncation, gap or malformed bytes
    invalidate cursor; require a new explicit observation rather than silently
    combining history.
    """
    def __init__(self, identity):
        self.identity=identity;self.offset=0;self.pending=b"";self.failed=False
    def feed(self, identity, offset, size, chunk):
        if self.failed:raise ValueError("invalidated cursor")
        try:
            if (identity!=self.identity or offset!=self.offset or not integer(size) or
                not 0<=offset<=size<=MAX_LOG or type(chunk) is not bytes or
                len(chunk)>256*1024 or offset+len(chunk)>size):
                raise ValueError("append source changed")
            rows=(self.pending+chunk).split(b"\n")
            self.pending=rows.pop()
            if len(self.pending)>MAX_LINE or any(not 0<len(row)<=MAX_LINE for row in rows):
                raise ValueError("invalid append record")
            self.offset+=len(chunk)
            return rows
        except ValueError:
            self.failed=True
            raise

class LiveAccumulator:
    """Bounded, incremental source-order observation. One model/source contract.

    A future verified classifier/wall-clock mapping must be bound by the local
    trusted caller independently; constructor flags are NOT evidence of that.
    No completed archive replay can be supplied to this interface in production.
    Late/conflicting records fail closed instead of making missing data quiet.
    No cross-epoch continuity assumed; UTC overlaps across segments fail closed.
    """
    def __init__(self, *, target_mode=False):
        self.target_mode=target_mode;self.last=None;self.bad=False
        self.epochs=set();self.missing_events=0
        self.streams=deque();self.started_epoch=None;self.last_now=None
    @staticmethod
    def _add(pieces,a,b):
        # Current windows are ordered by start, supporting bounded overlapping
        # adjacent windows in this same frame-contiguous segment.
        if not pieces: pieces.append((a,b));return
        p,q=pieces[-1]
        if a<p:raise ValueError("nonmonotonic score support")
        if a<=q:pieces[-1]=(p,max(q,b))
        else:pieces.append((a,b))
    def _prune(self,lo):
        for stream in self.streams:
            for key in ("targets","any_bark","coverage"):
                q=stream[key]
                while q and q[0][1]<=lo:q.popleft()
        while len(self.streams)>1 and self.streams[0]["end"]<=lo:
            self.streams.popleft()
    def ingest(self,b):
        if self.bad:raise ValueError("stream failed closed")
        try:
            validate_block(b)
            if self.target_mode!=b.identity_available:
                raise ValueError("model scope changed")
            if self.target_mode and not b.clock_verified:
                raise ValueError("verified clock required for target screen")
            same=False
            if self.last is not None:
                p=self.last
                if (p.source_epoch,p.segment,p.block_end)==(b.source_epoch,b.segment,b.block_end):
                    if p==b:return False
                    raise ValueError("conflicting duplicate")
                same=(p.source_epoch,p.segment)==(b.source_epoch,b.segment)
                if same:
                    frame_delta=b.block_end-p.block_end
                    if frame_delta<=0 or abs((b.epoch_end-p.epoch_end)-frame_delta)>1:
                        raise ValueError("late row or clock mapping changed")
                    if abs(b.epoch_end-b.block_end-self.streams[-1]["anchor"])>1:raise ValueError("anchor drift")
                    if b.clock_uncertainty_frames!=p.clock_uncertainty_frames:raise ValueError("clock uncertainty changed")
                    if frame_delta!=BLOCK:self.missing_events+=1
                else:
                    if b.source_epoch==p.source_epoch and b.segment<=p.segment:
                        raise ValueError("late segment")
                    if b.source_epoch!=p.source_epoch and b.source_epoch in self.epochs:
                        raise ValueError("late run")
                    if b.epoch_end-BLOCK-HOP-(b.clock_uncertainty_frames or 0) < p.epoch_end+(p.clock_uncertainty_frames or 0):
                        raise ValueError("cross-segment potential UTC overlap")
                    self.missing_events+=1
                if b.epoch_end<=p.epoch_end:
                    raise ValueError("late UTC")
            self.epochs.add(b.source_epoch)
            if len(self.epochs)>1024:raise ValueError("epoch bound")
            if self.started_epoch is None:self.started_epoch=b.epoch_end-BLOCK-HOP
            if not same:
                self.streams.append(dict(targets=deque(),any_bark=deque(),coverage=deque(),
                                         end=b.epoch_end, anchor=b.epoch_end-b.block_end, uncertainty=b.clock_uncertainty_frames or 0))
            stream=self.streams[-1]
            for w in sorted(b.windows,key=lambda w:w.start):
                a,c=b.epoch_end+w.start-b.block_end,b.epoch_end+w.end-b.block_end
                if w.label=="target_dog":self._add(stream["targets"],a,c)
                if w.label=="any_bark_candidate":self._add(stream["any_bark"],a,c)
                self._add(stream["coverage"],a,c)
            stream["end"]=b.epoch_end
            self.last=b
            self._prune(b.epoch_end-DAY)
            if sum(len(x[k]) for x in self.streams for k in ("targets","any_bark","coverage"))>3*MAX_BLOCKS*MAX_WINDOWS:
                raise ValueError("live interval buffer bound")
            return True
        except (ValueError,TypeError,OverflowError):
            self.bad=True
            raise
    def snapshot(self, now_frame, *, now_monotonic_ns=None, source_fresh=False):
        """Only aggregate display fields. Caller verifies heartbeat/local path.

        now_frame is current display UTC nominal frames, not last score. UI must
        poll at <=1s, show age and watermark; no fake wall-clock precision.
        """
        if not integer(now_frame) or type(source_fresh) is not bool:raise ValueError("now")
        if self.last_now is not None and now_frame<self.last_now:self.bad=True
        self.last_now=now_frame
        last=self.last
        age=None if last is None else now_frame-last.epoch_end
        available=not self.bad and source_fresh and age is not None and 0<=age<=STALE_FRAME
        status="current" if available else "unavailable" if self.bad or last is None else "stale_or_unverified"
        result=dict(status=status,display_as_of_frame=now_frame,
                    last_processed_watermark_frame=None if last is None else last.epoch_end,
                    measured_timestamp_age_frames=age,timestamp_basis=("independently_mapped_with_uncertainty" if self.target_mode else "receipt_derived_approximate"),
                    clock_uncertainty_frames=None if last is None else last.clock_uncertainty_frames,
                    target_class_available=self.target_mode and available,latest_class=None,latest_class_end_frame=None,confidence=None,
                    capture_to_classification_ms=None,classification_to_observation_ms=None,
                    observation_to_snapshot_ms=None,missing_events=self.missing_events,
                    full_24h_coverage_verified=False,legal_or_evidence_certified=False,
                    target_positive_frames=None,target_positive_lower_bound_frames=None,target_longest_candidate_span_frames=None,
                    target_30min_candidate=None,target_60min_candidate=None,
                    target_hourly_positive_frames=None,observed_any_bark_candidate_frames=None,
                    score_support_frames=None,unobserved_or_unverified_frames=None)
        if not available:return result
        lo=now_frame-DAY
        self._prune(lo)
        targets=[];any_bark=[];coverage=[];longest=0;lower_bound=0
        for stream in self.streams:
            # Each discontinuity starts its own candidate-span group, EVEN if
            # nominal UTC endpoints meet. No unsupported continuity bridge.
            t=union(stream["targets"],lo,now_frame)
            c=union(stream["coverage"],lo,now_frame)
            longest=max(longest,longest_screen(t,c))
            targets.extend(t);coverage.extend(c)
            any_bark.extend(union(stream["any_bark"],lo,now_frame))
            u=stream["uncertainty"]
            lower_bound+=duration(union(stream["targets"],lo+u,now_frame-u))
        c=union(coverage,lo,now_frame)
        result["score_support_frames"]=duration(c)
        result["unobserved_or_unverified_frames"]=DAY-duration(c)
        if last.capture_envelope is not None:
            receipt,done,seen=last.capture_envelope
            result["capture_to_classification_ms"]=(done-receipt)/1e6
            result["classification_to_observation_ms"]=(seen-done)/1e6
            if integer(now_monotonic_ns) and now_monotonic_ns>=seen:
                result["observation_to_snapshot_ms"]=(now_monotonic_ns-seen)/1e6
        if not self.target_mode:
            result["observed_any_bark_candidate_frames"]=duration(union(any_bark,lo,now_frame))
            result["latest_class"]="unsure" # no target, other, environment or quiet inference
            result["latest_class_end_frame"]=last.epoch_end # approximate last scored block timestamp only
            return result
        p=union(targets,lo,now_frame)
        result["target_positive_frames"]=duration(p)
        result["target_positive_lower_bound_frames"]=lower_bound
        result["target_hourly_positive_frames"]=buckets(p,now_frame)
        result["target_longest_candidate_span_frames"]=longest
        result["target_30min_candidate"]=result["target_longest_candidate_span_frames"]>=1800*RATE
        result["target_60min_candidate"]=result["target_positive_frames"]>=3600*RATE
        # Newest actually classified window(s); a disagreement at same end is
        # impossible (unique windows); conflicting overlapping labels => unsure.
        if last.windows:
            recent=max(last.windows,key=lambda w:w.end)
            result["latest_class_end_frame"]=last.epoch_end+recent.end-last.block_end
            overlapping=[w for w in last.windows if w.start<recent.end and w.end>recent.start]
            if any(w.label!=recent.label for w in overlapping):result["latest_class"]="unsure"
            else:result["latest_class"]=recent.label;result["confidence"]=recent.confidence
        else:result["latest_class"]="unsure"
        return result
