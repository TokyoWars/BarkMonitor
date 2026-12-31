"""Private RC72 recorder-source sample-coordinate catalog, not an eligibility fence.

Only fixed live log prefixes and checkpoint bytes are read. Never opens WAVs,
returns predictions, modifies stores, or invokes the completed audit. The
local caller must independently anchor the checkpoint and establish complete
inventory, hold/proximity/exposure membership, process and clock evidence.
Rollover may carry PCM from a preceding run; no claimed run-exclusive coverage.
"""
import hashlib
import json
import os
import re
import stat
from datetime import date
from pathlib import Path

from gen2_live_checkpoint import _checkpoint_dir, _same_directory
from gen2_live_log_observer import _directory, IDENTITY_FIELDS
from gen2_mac_recorder_witness import EXPECTED, read_fixed
from gen2_private_checkpoint import LOGS, SHA, read_checkpoint

RATE = 48000
BLOCK = 96000
MAX_PREFIX = 32 * 1024**2
MAX_AUDIT_PREFIX = 4 * 1024**2
MAX_LINE = 65536
READ_CHUNK = 256 * 1024
MAX_RECORDS = 50000
AUDIT = re.compile(r"audio/(\d{4}-\d{2}-\d{2})/audit-(\d{5,})-(\d{16,})\.wav\Z")
SHADOW = re.compile(r"shadow-audio/(\d{4}-\d{2}-\d{2})/shadow-(\d+)-(\d+)\.wav\Z")


def _object(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("duplicate JSON field")
        out[k] = v
    return out


def _bad_constant(_):
    raise ValueError("nonfinite log value")


def _prefix(fd, name, prior, *, rows=False):
    """Stream exact prefix; never retain its entire bytes in memory.

    The recorder writer limits scoring/legacy logs to 32 MiB and
    audit/coverage to 4 MiB. Verify the committed digest and file identity
    after full consumption, before any private catalog result is returned.
    """
    n = prior["observed_bytes"]
    limit = MAX_AUDIT_PREFIX if name in ("audits.jsonl", "coverage.jsonl") else MAX_PREFIX
    if type(n) is not int or not 0 <= n <= limit:
        raise ValueError("prefix read bound")
    f = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    try:
        s = os.fstat(f)
        if not stat.S_ISREG(s.st_mode) or (s.st_dev,s.st_ino) != tuple(prior["private_file_identity"]) or s.st_size < n:
            raise ValueError("prefix identity")
        offset = count = 0
        pending = b""
        digest = hashlib.sha256()
        while offset < n:
            chunk = os.pread(f, min(READ_CHUNK, n-offset), offset)
            if not chunk:
                raise ValueError("prefix shortened")
            digest.update(chunk)
            offset += len(chunk)
            if rows:
                lines = (pending + chunk).split(b"\n")
                pending = lines.pop()
                if len(pending) > MAX_LINE:
                    raise ValueError("oversized log row")
                for line in lines:
                    count += 1
                    if count > MAX_RECORDS or not line or len(line) > MAX_LINE:
                        raise ValueError("invalid log row")
                    row = json.loads(line, object_pairs_hook=_object, parse_constant=_bad_constant)
                    if not isinstance(row, dict):
                        raise ValueError("invalid log object")
                    yield row, hashlib.sha256(line).hexdigest()
        if rows and pending:
            raise ValueError("partial prefix")
        after=os.fstat(f)
        current=os.stat(name,dir_fd=fd,follow_symlinks=False)
        if (after.st_size<n or not stat.S_ISREG(current.st_mode) or
                (current.st_dev,current.st_ino)!=(s.st_dev,s.st_ino)):
            raise ValueError("prefix file changed")
        if digest.hexdigest() != prior["prefix_sha256"]:
            raise ValueError("prefix commitment mismatch")
    finally:
        os.close(f)


def _coord(row):
    seg,end = row.get("segment"),row.get("block_end_frame")
    if type(seg) is not int or seg < 0 or type(end) is not int or not 0 < end < 2**53 or end % BLOCK:
        raise ValueError("invalid recorder coordinates")
    return seg,end


def _link(run, row, line_sha, log):
    seg,end = _coord(row)
    if log == "audits.jsonl":
        path,h = row.get("audio"),row.get("sha256")
        if path is None:
            raise ValueError("missing audit audio")
        # The exact standalone live loop emits the last 10 seconds every 300
        # seconds (not a complete continuous audio archive).
        if row.get("audio_error") is not None or row.get("duration_seconds") != 10 or end < 300*RATE or end % (300*RATE):
            raise ValueError("audit writer contract")
        start = end - 10*RATE
        match = AUDIT.fullmatch(path) if isinstance(path,str) else None
        expected = f"audit-{seg:05d}-{start:016d}.wav"
        source,frames = "audit",10*RATE
    else:
        if row.get("schema") != 1 or row.get("mode") != "v05_independent_unverified" or row.get("v04_evaluated") is not False or end < 2*BLOCK:
            raise ValueError("scoring writer contract")
        audio = row.get("audio")
        # Quiet/nonlinked blocks provide no audio evidence. A strong block
        # without a link is an explicit failure, not silence.
        strong = row.get("v05_strong_windows")
        if type(strong) is not int or not 0 <= strong <= 8:
            raise ValueError("invalid strong count")
        if not strong and "audio" not in row:
            return None
        if not strong or not isinstance(audio,dict) or audio.get("frames") != 2*BLOCK or audio.get("bytes") != 44+4*BLOCK:
            raise ValueError("missing or invalid scored audio link")
        path,h = audio.get("path"),audio.get("sha256")
        start = end-2*BLOCK
        match = SHADOW.fullmatch(path) if isinstance(path,str) else None
        expected = f"shadow-{seg}-{end}.wav"
        source,frames = "shadow",2*BLOCK
    if not match or path.rsplit("/",1)[-1] != expected or not isinstance(h,str) or not SHA.fullmatch(h):
        raise ValueError("path/hash/coordinate mismatch")
    date.fromisoformat(match.group(1))
    # The persisted day is storage date, not a verified capture UTC mapping.
    return dict(id=run+"/"+path,sha=h,source=source,run_id=run,segment=seg,
                start_frame=start,end_frame=end,frames=frames,log=log,
                row_sha256=line_sha,source_verified=False,identity_verified=False)


def private_catalog(home, checkpoint_sha):
    doc = read_checkpoint(_checkpoint_dir(home),checkpoint_sha)
    reported = doc["source"]
    if any(reported.get(k)!=v for k,v in EXPECTED.items()):
        raise ValueError("recorder source pin")
    root = os.open(Path(home),os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    fds=[root]
    try:
        base=_directory(root,"BarkPrint-Live");fds.append(base)
        runs=_directory(base,"runs");fds.append(runs)
        run=_directory(runs,reported["run_id"]);fds.append(run)
        def status():
            s=json.loads(read_fixed(base,"status.json",256*1024))
            if s.get("status")!="running" or any(s.get(k)!=reported[k] for k in IDENTITY_FIELDS):
                raise ValueError("reported recorder changed")
        def recheck():
            for name in LOGS:
                for _ in _prefix(run,name,doc["logs"][name]):
                    pass
            _same_directory(runs,run,reported["run_id"])
            status()
        status()
        recheck()
        if doc["logs"]["candidates.jsonl"]["observed_bytes"]:
            raise ValueError("unexpected legacy writer stream")
        result={}
        for name in ("audits.jsonl","v05-standalone-blocks.jsonl"):
            previous=None
            for row,line in _prefix(run,name,doc["logs"][name],rows=True):
                order=_coord(row)
                if previous is not None and order<=previous:
                    raise ValueError("duplicate or unordered source coordinates")
                previous=order
                candidate=_link(reported["run_id"],row,line,name)
                if candidate is not None:
                    key=candidate["id"]
                    if key in result or len(result)>=MAX_RECORDS:
                        raise ValueError("duplicate or excess catalog link")
                    result[key]=candidate
        recheck()
        # These are private, unverified source metadata claims, NOT proof of
        # actual PCM, complete inventory, eligibility or duration evidence.
        return result
    finally:
        for fd in reversed(fds):
            os.close(fd)


def join_catalog_claims(claims, rc72_catalog):
    """Bind source links to the reconciled private RC72 closed-record catalog.

    This is deliberately a strict inner-input contract, not an eligibility
    decision. Missing/stale/mismatched link stops the batch. Other historical
    catalog entries are not inferred available or mapped to the current run.
    """
    out = {}
    for key, c in claims.items():
        r = rc72_catalog.get(key)
        if (not isinstance(r,dict) or r.get("id")!=key or c["id"]!=key
                or r.get("sha256")!=c["sha"] or r.get("source")!=c["source"]):
            raise ValueError("RC72 catalog link mismatch")
        a,b=r.get("start"),r.get("end")
        if (type(a) not in (int,float) or type(b) not in (int,float)
                or not 0 < b-a or abs(b-a-c["frames"]/RATE) > .01):
            raise ValueError("RC72 catalog duration mismatch")
        # Do not copy approximate wall-clock bounds or set verified flags.
        out[key]=dict(c)
    return out
