"""Source-only candidate observation helper, not an audit retry or execution path.
Read only the existing fixed recorder health snapshot names supplied by the trusted
local caller; never accept remote input, widen health limits or reuse stale bytes.
The existing caller must validate exact provenance, fresh health and protection.
"""
import os, stat, re
from pathlib import Path

ALLOWED = re.compile(r'(?:status\.json|runs/\d{8}T\d{6}Z-[0-9a-f]{8}/v05-shadow-status\.json)\Z')
MAX_STATUS_BYTES = 256*1024
ATTEMPTS = 3

class ReplacedSnapshot(Exception):
    """An open inode was atomically unlinked. Discard all bytes and reacquire."""

def signature(s):
    return (s.st_dev,s.st_ino,s.st_mode,s.st_nlink,s.st_size,s.st_mtime_ns,s.st_ctime_ns)

def _once(root, relative):
    path=Path(root).absolute()/relative
    flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK
    parent=os.open(path.anchor,flags|os.O_DIRECTORY)
    try:
        for part in path.parts[1:-1]:
            child=os.open(part,flags|os.O_DIRECTORY,dir_fd=parent)
            os.close(parent);parent=child
        fd=os.open(path.name,flags,dir_fd=parent)
        try:
            before=os.fstat(fd)
            if not stat.S_ISREG(before.st_mode):raise ValueError('invalid health snapshot')
            if before.st_nlink==0:raise ReplacedSnapshot()
            if before.st_nlink!=1 or not 0<before.st_size<=MAX_STATUS_BYTES:raise ValueError('invalid health snapshot')
            with os.fdopen(os.dup(fd),'rb') as f:
                data=f.read(MAX_STATUS_BYTES+1)
            after=os.fstat(fd)
            if after.st_nlink==0:raise ReplacedSnapshot()
            if signature(before)!=signature(after) or len(data)!=before.st_size:raise ValueError('health snapshot changed in place')
            current=os.stat(path.name,dir_fd=parent,follow_symlinks=False)
            if (current.st_dev,current.st_ino)!=(after.st_dev,after.st_ino):
                if os.fstat(fd).st_nlink==0:raise ReplacedSnapshot()
                raise ValueError('health snapshot path changed')
            if signature(current)!=signature(after):raise ValueError('health snapshot changed')
            return data
        finally:os.close(fd)
    finally:os.close(parent)

def read_health(root, relative, limit):
    if not isinstance(relative,str) or not ALLOWED.fullmatch(relative) or type(limit) is not int or not 0<limit<=MAX_STATUS_BYTES:
        raise ValueError('not a fixed bounded health snapshot')
    for _ in range(ATTEMPTS):
        try:
            raw=_once(root,relative)
            if len(raw)>limit:raise ValueError('health snapshot exceeds caller bound')
            return raw
        except ReplacedSnapshot:
            # Only a proven unlinked generation is reacquired, never an actual
            # invalid, stale, unhealthy, protection-disabled or malformed result.
            continue
    raise ValueError('health snapshot changed repeatedly')
