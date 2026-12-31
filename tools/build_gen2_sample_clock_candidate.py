"""Source-only prospective sample-position integrity candidate, no activation.

Exact canonical fixture source, only the Stream position admission changes.
It cannot establish independent UTC, prove capture helper timing, or repair old data.
"""
import argparse
import hashlib
from pathlib import Path

BASE_SHA = "5dfb84023caa67dc3aac25494607b26b93017debd07fefdcee6e240c2515e9f2"
REPLACEMENTS = (
    (b"if not math.isfinite(pos) or pos<0 or not math.isfinite(receipt):",
     b"if not math.isfinite(pos) or pos<0 or pos!=int(pos) or int(pos)+len(raw)>2**53 or not math.isfinite(receipt):"),
    (b"if self.expected is not None and abs(pos-self.expected)>1:",
     b"if self.expected is not None and pos!=self.expected:"),
)

def build(raw):
    if type(raw) is not bytes or hashlib.sha256(raw).hexdigest() != BASE_SHA:
        raise ValueError("exact recorder source pin")
    for old,new in REPLACEMENTS:
        if raw.count(old)!=1:
            raise ValueError("unique sample clock replacement")
        raw=raw.replace(old,new,1)
    return raw

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("source",type=Path)
    p.add_argument("output",type=Path)
    a=p.parse_args()
    raw=build(a.source.read_bytes())
    with a.output.open("xb") as f:f.write(raw)
    print(hashlib.sha256(raw).hexdigest())
if __name__=="__main__":main()
