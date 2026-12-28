"""Validate aggregate reconciliation without accessing protected audio or private labels."""
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parent.parent
def verify(d):
    inv=d["inventory"]
    assert inv["total"] == sum(inv["dispositions"].values())
    assert inv["total"] == sum(sum(v.values()) for v in inv["by_source"].values())
    for k,n in inv["dispositions"].items():
        assert n == sum(v.get(k,0) for v in inv["by_source"].values()), k
    assert inv["scored"] == inv["total"] and inv["failed"] == inv["warnings"] == 0
    assert inv["represented"] == inv["eligible"] == inv["dispositions"]["learned_unique_audio"]
    assert inv["production_ready"] is False
    labels=d["label_stores"]
    assert labels["whole_history"]-labels["whole_superseded"]==labels["whole_current"]==sum(d["whole_counts"].values())
    assert labels["short_known"]+labels["short_blind"]==labels["short_raw"]
    assert labels["short_known"]==sum(v[0] for v in d["short_counts"].values())
    assert labels["active"]==sum(v[0] for v in d["active_counts"].values())
    assert labels["legacy_effective"]==sum(v[0] for v in d["legacy_counts"].values())
    assert labels["legacy_raw"]-labels["legacy_effective"]==5
    assert labels["window"]==sum(v[0] for v in d["window_counts"].values())
    assert labels["marker_source59"]==sum(v[0] for v in d["marks_by_cohort"].values())
    assert labels["marks"]-labels["marker_source59"]==1, "historical snapshot must preserve unresolved discrepancy"
    fit=d["fit"]
    assert fit["total"]==sum(sum(v.values()) for v in fit["dispositions"].values())
    assert sum(v.get("used",0) for v in fit["dispositions"].values())==sum(fit["used_by_class"].values())
    assert fit["production_ready"] is False and fit["missing_batches"]==2
    assert d["phase"]=="aggregate-first; incomplete row-level reconciliation"
    print("Aggregate checks passed; open gates preserved: one marker discrepancy, two missing import batches, row-level reconciliation.")
if __name__=="__main__":
    verify(json.loads((ROOT/"history/dataset-reconciliation-2026-12-28.json").read_text(encoding="utf-8")))
