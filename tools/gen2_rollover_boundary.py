"""Source-only two-adjacent-rollover boundary observation; no certification.

Consume only *existing*, fixed, local, authorized readers for two selected
completed rollover run roots. No CLI, connector, writes, audit invocation,
installation, capture control, training or activation. The sample overlap
test is mechanically useful but cannot prove historical run adjacency,
actual pending-frame content, the full inventory fence or independent UTC.
"""
from collections import Counter
import io
import math
import wave

import gen2_recorder_closed_run as closed


def _meta(source_bytes, run_id, reader, guard):
    guard()
    if (type(source_bytes) is not bytes or closed._sha(source_bytes) != closed.RECORDER_SHA or
        not isinstance(run_id, str) or not closed.RUN.fullmatch(run_id)):
        raise ValueError("source or run")
    raw = {k: closed._bounded(reader, k, n) for k, n in closed.META.items()}
    if raw["candidates.jsonl"]:
        raise ValueError("unexpected legacy log")
    r, s = (closed._json(raw[k]) for k in ("report.json", "v05-shadow-status.json"))
    b, a, c = (closed._logs(raw[k]) for k in ("v05-standalone-blocks.jsonl", "audits.jsonl", "coverage.jsonl"))
    counts = closed._observe_metadata(r, s, c, b, a, run_id)
    links = list(closed._audio_rows(b, a, counts))
    if (counts["candidate_audio_links"] != r.get("candidate_audio_files") or
        counts["candidate_audio_links"] != s.get("shadow_audio_saved") or
        counts["candidate_windows"] != r.get("strong_windows") or
        counts["candidate_windows"] != s.get("v05_strong_windows") or
        len(links) != counts["candidate_audio_links"] + len(a)):
        raise ValueError("receipt mismatch")
    return raw, r, s, b, c


def _pcm(reader, row, guard):
    guard()
    a = row.get("audio")
    if not isinstance(a, dict):
        raise ValueError("boundary sample not saved")
    # Metadata links already validated by _audio_rows, but independently
    # enforce fixed candidate path and exact file hash again before decoding.
    frames = 2 * closed.BLOCK
    name = closed._link(a.get("path"), "candidate", row["segment"],
                        row["block_end_frame"], frames)
    raw = closed._bounded(reader, name, 20 * closed.RATE + 4096)
    if closed._sha(raw) != a.get("sha256") or len(raw) != a.get("bytes"):
        raise ValueError("boundary raw identity")
    with wave.open(io.BytesIO(raw), "rb") as w:
        if (w.getnchannels(), w.getsampwidth(), w.getframerate(),
            w.getnframes(), w.getcomptype()) != (1, 2, closed.RATE, frames, "NONE"):
            raise ValueError("boundary PCM format")
        pcm = w.readframes(frames)
        if len(pcm) != 2*frames or w.readframes(1):
            raise ValueError("boundary PCM coverage")
    return pcm


def observe_adjacent_boundary(source_bytes, previous_run, following_run, previous_read,
                              following_read, guard):
    """Return aggregate-only result for a *proposed* adjacent run pair.

    The caller's order is not accepted as proof. Even matching PID, frames,
    receipts and PCM do not establish immutable process-origin sequencing
    or confirm the unsaved pending samples. No individual output leaves this
    function. Only two linked boundary WAVs are read twice; this does not
    launch or repeat an archive integrity audit.
    """
    counts = Counter()
    reasons = Counter()
    phase = "source_or_pair_unverified"
    try:
        if previous_run == following_run:
            raise ValueError("same run")
        guard()
        phase = "closed_pair_metadata_unverified"
        oa, o, os, ob, oc = _meta(source_bytes, previous_run, previous_read, guard)
        na, n, ns, nb, nc = _meta(source_bytes, following_run, following_read, guard)
        counts["completed_run_receipts"] = 2
        phase = "rollover_receipt_inconsistent"
        # One Python service retains the Stream and PID through normal rollover.
        # PID equality is only a consistency check: PID reuse is possible.
        pid = o.get("pid")
        if not closed._positive(pid) or any(x.get("pid") != pid or type(x.get("pid")) is not int
                                            for x in (os, n, ns)):
            raise ValueError("process identity inconsistent")
        if not ob or not nb:
            raise ValueError("boundary rows unavailable")
        seg = o.get("segment")
        initial = nc[0]
        initial_counts = initial.get("counts")
        if (not closed._int(seg) or initial.get("type") != "heartbeat" or
            initial.get("status") != "running" or initial.get("capture_frames") != 0 or
            initial.get("segment") != seg or initial.get("scored_blocks") != 0 or
            initial.get("audit_files") != 0 or initial.get("dropped_blocks") != 0 or
            not isinstance(initial_counts, dict) or any(type(v) is not int or v != 0 for v in initial_counts.values())):
            raise ValueError("not the exact preserved-stream initial receipt")
        pending = o.get("pending_unscored_frames")
        if not closed._int(pending) or pending >= closed.BLOCK:
            raise ValueError("pending-frame receipt")
        counts["previous_pending_frames_reported"] = pending
        # Stream resets its segment and end coordinate on continuity breaks.
        # No carry claim when a reset precedes the first following scored row.
        phase = "boundary_segment_or_frame_gap"
        left, right = ob[-1], nb[0]
        if left["segment"] != seg or right["segment"] != seg:
            raise ValueError("segment reset or missing terminal score")
        if right["block_end_frame"] - left["block_end_frame"] != closed.BLOCK:
            raise ValueError("non-adjacent score frames")
        if any(x.get("type") == "continuity_break" and x.get("segment", -1) <= seg for x in nc):
            raise ValueError("unexpected continuity reset")
        counts["adjacent_boundary_block_pairs"] = 1
        # Within one preserved segment the old and new approximate timestamps
        # should differ by two seconds. This is not an independently anchored UTC.
        phase = "derived_clock_receipt_inconsistent"
        delta = closed._utc(right["block_end_utc"]) - closed._utc(left["block_end_utc"])
        if not math.isfinite(delta) or abs(delta - closed.BLOCK/closed.RATE) > 2e-6:
            raise ValueError("derived time inconsistent")
        counts["derived_clock_delta_consistent"] = 1
        phase = "boundary_raw_link_missing"
        if "audio" not in left or "audio" not in right:
            raise ValueError("unsaved boundary PCM")
        phase = "boundary_raw_unverified"
        before = _pcm(previous_read, left, guard)
        after = _pcm(following_read, right, guard)
        counts["boundary_wavs_first_verified"] = 2
        phase = "shared_pcm_mismatch"
        # Candidate each contains 4 seconds, consecutive windows shift 2.
        # Only the 2-second interval already processed in the previous run
        # is shared; the next 2-second interval contains its reported pending
        # PCM but those pending bytes were not separately durably recorded.
        common_bytes = 2 * closed.BLOCK
        if before[-common_bytes:] != after[:common_bytes]:
            raise ValueError("shared PCM differs")
        counts["shared_pcm_frames_matched"] = closed.BLOCK
        phase = "boundary_raw_changed_or_unverified"
        if before != _pcm(previous_read, left, guard) or after != _pcm(following_read, right, guard):
            raise ValueError("boundary PCM changed")
        counts["boundary_wavs_second_verified"] = 2
        phase = "pair_metadata_changed_or_unreadable"
        for first, reader in ((oa, previous_read), (na, following_read)):
            guard()
            if first != {k: closed._bounded(reader, k, v) for k, v in closed.META.items()}:
                raise ValueError("metadata changed")
        phase = "guard_failed"
        guard()
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError,
            EOFError, wave.Error, RuntimeError):
        reasons[phase] += 1
    return dict(counts=dict(sorted(counts.items())), blockers=dict(reasons),
                boundary_observation_pass=not reasons,
                independently_verified_run_adjacency=False,
                pending_pcm_content_verified=False, cross_run_open_span_verified=False,
                inventory_fence_verified=False, clock_mapping_verified=False,
                exposure_inventory_verified=False, training_membership_verified=False,
                cutover_authorized=False, production_ready=False)
