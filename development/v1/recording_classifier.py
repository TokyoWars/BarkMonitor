"""Experimental recording-level selective classification; no audio or evidence writes.

Input is one row per recording with independently assigned clip label and
full-recording frame scores from a frozen detector. Scores are not probabilities.
Group by capture episode/day upstream to avoid correlated train/test leakage.
"""
import math
from collections import Counter

def features(scores):
    s=sorted(float(x) for x in scores)
    if not s or any(not math.isfinite(x) or not 0<=x<=1 for x in s):
        return None
    # Keep sensitivity to isolated barking; avoid averaging away short events.
    return (s[-1], s[int(.9*(len(s)-1))], sum(x>=.5 for x in s)/len(s))

def classify(scores, low, high):
    if not 0<=low<high<=1:
        raise ValueError("invalid thresholds")
    f=features(scores)
    if f is None:
        return "uncertain"
    peak,p90,fraction=f
    if peak<=low:
        return "likely_noise"
    if peak>=high and (p90>=low or fraction>=.1):
        return "likely_bark"
    return "uncertain"

def evaluate(rows, low, high):
    counts=Counter()
    seen=set()
    for row in rows:
        key=row["recording"]
        if key in seen:
            raise ValueError("duplicate recording")
        seen.add(key)
        label=row["label"]
        if label not in ("bark","other"):
            continue
        counts[label,classify(row["scores"],low,high)]+=1
    b=sum(v for (label,_),v in counts.items() if label=="bark")
    n=sum(v for (label,_),v in counts.items() if label=="other")
    def rate(x,y):return x/y if y else None
    return {"bark_recordings":b,"other_recordings":n,
            "bark_sent_to_noise":counts["bark","likely_noise"],
            "bark_retained":rate(b-counts["bark","likely_noise"],b),
            "noise_routed_to_noise":rate(counts["other","likely_noise"],n),
            "likely_bark_precision":rate(counts["bark","likely_bark"],counts["bark","likely_bark"]+counts["other","likely_bark"]),
            "uncertain_fraction":rate(counts["bark","uncertain"]+counts["other","uncertain"],b+n),
            "counts":{label:{k:counts[label,k] for k in ("likely_bark","uncertain","likely_noise")} for label in ("bark","other")}}

def experiment(development, independent):
    """Threshold selection on development only; independent scores stay untouched until selection."""
    if {r["group"] for r in development}&{r["group"] for r in independent}:
        raise ValueError("capture group leakage")
    if {r["recording"] for r in development}&{r["recording"] for r in independent}:
        raise ValueError("recording leakage")
    options=[]
    for low in (.01,.025,.05,.1,.15,.2,.3):
        for high in (.6,.7,.8,.9,.95):
            m=evaluate(development,low,high)
            if m["bark_recordings"] and m["other_recordings"] and m["bark_sent_to_noise"]==0:
                options.append((m["noise_routed_to_noise"],m["likely_bark_precision"] or 0,-m["uncertain_fraction"],low,high,m))
    if not options:
        return {"status":"no_safe_development_policy"}
    _,_,_,low,high,dev=max(options,key=lambda x:x[:5])
    return {"status":"experimental_only","low":low,"high":high,"development":dev,
            "independent":evaluate(independent,low,high),
            "warning":"No production activation. Clip labels do not establish bark duration or source. Retain every original recording."}
