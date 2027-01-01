"""Fail-closed Gen2 collector entry points; development only.

Independent verification of the real Mac inventory, clock anchors, protection
and durable ledger anchor has not been implemented. Caller-provided booleans
or fixture outcomes do not constitute verification. No real collection may be
run through these entry points until that verifier exists and is integrated.
"""


def collect_batch(**kwargs):
    raise RuntimeError("collector disabled: trusted input verification unavailable")


def collect_anchored_batch(**kwargs):
    raise RuntimeError("collector disabled: trusted input verification unavailable")


def observe_inputs(home, *, max_header_files=1000):
    """Collect aggregate input observations; never enable collection or fit."""
    from gen2_collector_input_preview import preview
    return preview(home, max_header_files=max_header_files)
