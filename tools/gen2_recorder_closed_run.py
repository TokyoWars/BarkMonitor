"""Source-bound historical *completed rollover* recorder observation, not a fence.

The only supported recorder recipe is exact standalone_live.py from the
canonical reconstruction fixture. No access path is added; read_named must be
the existing trusted local bounded no-follow reader on the specified run root.
This module does not execute the recorder, write any data, fetch remote files,
start another audit, certify inventory/clock/training, or choose a cutoff.
"""
from collections import Counter
from datetime import date, datetime
import hashlib
import io
import json
import math
import re
import wave

RECORDER_SHA = "5dfb84023caa67dc3aac25494607b26b93017debd07fefdcee6e240c2515e9f2"
HELPER_SHA = "fe4394fd4c499716e80ff07743a4cb96a088d22fe869fb4810dd9988e18dc988"
MODEL_SHA = "d90fb80faa02dd2321e9ca8d844de4d159679bcc23cda8094608b09abf4391b8"
MODE = "v05_independent_live"
RATE = 48000
BLOCK = 2 * RATE
RUN = re.compile(r"[0-9]{8}T[0-9]{6}Z-[a-f0-9]{8}\Z")
SHA = re.compile(r"[a-f0-9]{64}\Z")
META = {"report.json": 128 * 1024, "v05-shadow-status.json": 128 * 1024,
        "coverage.jsonl": 4 * 1024**2, "audits.jsonl": 4 * 1024**2,
        "v05-standalone-blocks.jsonl": 32 * 1024**2, "candidates.jsonl": 32 * 1024**2}


def _int(x):
    return type(x) is int and x >= 0


def _positive(x):
    return _int(x) and x > 0


def _num(x):
    return type(x) in (int, float) and math.isfinite(x)


def _unique_pairs(pairs):
    out = {}
    for k, value in pairs:
        if k in out:
            raise ValueError("duplicate JSON key")
        out[k] = value
    return out


def _bad_constant(_):
    raise ValueError("nonfinite JSON")


def _json(raw):
    obj = json.loads(raw, object_pairs_hook=_unique_pairs, parse_constant=_bad_constant)
    if not isinstance(obj, dict):
        raise ValueError("not an object")
    return obj


def _logs(raw):
    if raw and not raw.endswith(b"\n"):
        raise ValueError("incomplete JSONL record")
    return [_json(line) for line in raw.splitlines()]


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _utc(x):
    if not isinstance(x, str):
        raise ValueError("missing UTC")
    t = datetime.fromisoformat(x)
    if t.utcoffset() is None or t.utcoffset().total_seconds() != 0:
        raise ValueError("not UTC")
    return t.timestamp()


def _bounded(reader, name, limit):
    value = reader(name, limit)
    if type(value) is not bytes or len(value) > limit:
        raise ValueError("unbounded or unreadable")
    return value


def _link(path, kind, segment, end, frames):
    # Exact recorder produces these root-relative paths. Date is write-day,
    # never independent capture UTC. No caller-supplied file path is accepted.
    if not isinstance(path, str):
        raise ValueError("missing link")
    parts = path.split("/")
    if len(parts) != 3:
        raise ValueError("path scope")
    root, day, name = parts
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day):
        raise ValueError("write date")
    date.fromisoformat(day)
    if kind == "candidate":
        expected = ("shadow-audio", f"shadow-{segment}-{end}.wav")
    else:
        expected = ("audio", f"audit-{segment:05d}-{end - frames:016d}.wav")
    if (root, name) != expected:
        raise ValueError("link mismatch")
    return path


def _sequence(rows):
    prev = None
    for row in rows:
        segment, end = row.get("segment"), row.get("block_end_frame")
        if not _int(segment) or not _positive(end) or end % BLOCK:
            raise ValueError("invalid segment/frame")
        key = (segment, end)
        if prev is not None and key <= prev:
            raise ValueError("ambiguous stream order")
        prev = key
        yield row, segment, end


def _audio_rows(blocks, audits, totals):
    seen = set()
    for row, seg, end in _sequence(blocks):
        if end < 2*BLOCK or row.get("schema") != 1 or row.get("mode") != "v05_independent_unverified" or row.get("v04_evaluated") is not False:
            raise ValueError("wrong candidate recipe")
        windows = row.get("windows")
        if not isinstance(windows, list) or len(windows) > 8 or row.get("v05_strong_windows") != len(windows):
            raise ValueError("invalid candidate windows")
        totals["candidate_windows"] += len(windows)
        row_end = _utc(row.get("block_end_utc"))
        if not windows:
            if "audio" in row:
                raise ValueError("unexpected no-window audio")
            totals["no_candidate_audio_rows"] += 1
            continue
        link = row.get("audio")
        if not isinstance(link, dict) or set(link) != {"path", "sha256", "start", "end", "bytes", "frames"}:
            raise ValueError("missing candidate audio")
        frames = 2*BLOCK
        if link["frames"] != frames or not _positive(link["bytes"]) or not _num(link["start"]) or not _num(link["end"]):
            raise ValueError("candidate frame metadata")
        if abs(link["end"]-row_end) > 2e-6 or abs(link["end"]-link["start"]-frames/RATE) > 2e-6:
            raise ValueError("inconsistent derived candidate time")
        key = _link(link["path"], "candidate", seg, end, frames)
        if key in seen:
            raise ValueError("duplicate link")
        seen.add(key)
        totals["candidate_audio_links"] += 1
        yield key, link["sha256"], frames, link["bytes"]
    for row, seg, end in _sequence(audits):
        if end < 300*RATE or end % (300*RATE) or row.get("audio_error") is not None:
            raise ValueError("invalid or missing periodic audit")
        if row.get("note") != "Periodic independent audit; not selected by recognition.":
            raise ValueError("wrong audit recipe")
        if row.get("duration_seconds") != 10:
            raise ValueError("audit frame metadata")
        _utc(row.get("utc_start_approx"))
        frames = 10*RATE
        key = _link(row.get("audio"), "audit", seg, end, frames)
        if key in seen:
            raise ValueError("duplicate link")
        seen.add(key)
        totals["audit_audio_links"] += 1
        yield key, row.get("sha256"), frames, None


def _verified_wav(reader, link):
    name, expected, frames, recorded_bytes = link
    if not isinstance(expected, str) or not SHA.fullmatch(expected):
        raise ValueError("missing raw hash")
    raw = _bounded(reader, name, 20*RATE + 4096)
    if _sha(raw) != expected or (recorded_bytes is not None and len(raw) != recorded_bytes):
        raise ValueError("raw hash/length mismatch")
    with wave.open(io.BytesIO(raw), "rb") as w:
        if (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes(), w.getcomptype()) != (1, 2, RATE, frames, "NONE"):
            raise ValueError("WAV format mismatch")
        if len(w.readframes(frames)) != frames*2 or w.readframes(1):
            raise ValueError("PCM coverage mismatch")


def _observe_metadata(report, shadow, coverage, blocks, audits, run_id):
    if (report.get("run_id") != run_id or shadow.get("run_id") != run_id or
        report.get("script_sha256") != RECORDER_SHA or report.get("capture_sha256") != HELPER_SHA or
        report.get("model_sha256") != MODEL_SHA or shadow.get("model_sha256") != MODEL_SHA or
        report.get("mode") != MODE or shadow.get("mode") != MODE):
        raise ValueError("unverified source/run")
    if report.get("status") != "completed" or shadow.get("state") != "completed":
        raise ValueError("not a completed rollover")
    if (report.get("suppression") is not False or shadow.get("suppression") is not False or
        report.get("v04_evaluated") is not False or shadow.get("v04_evaluated") is not False):
        raise ValueError("unexpected capture behavior")
    for k in ("dropped_blocks", "errors", "pending_blocks", "audit_pending", "audit_errors",
              "audit_audio_missing", "shadow_audio_missing", "v05_candidate_audio_missing_windows"):
        if type(shadow.get(k)) is not int or shadow[k] != 0:
            raise ValueError("incomplete writer or health")
    for k in ("audit_audio_missing", "audit_pending", "audit_errors", "candidate_audio_missing_windows"):
        if type(report.get(k)) is not int or report[k] != 0:
            raise ValueError("incomplete capture report")
    for k in ("scored_blocks", "audit_files"):
        if not _int(report.get(k)) or report[k] != shadow.get(k):
            raise ValueError("receipt counter mismatch")
    if (len(blocks) != report["scored_blocks"] or len(audits) != report["audit_files"] or
        shadow.get("submitted_blocks") != len(blocks) or shadow.get("audit_submitted") != len(audits)):
        raise ValueError("log row coverage mismatch")
    if len(coverage) < 3:
        raise ValueError("incomplete coverage log")
    old = (-1, -1)
    rollovers = []
    for row in coverage:
        seg, frames = row.get("segment"), row.get("capture_frames")
        if not _int(seg) or not _int(frames) or seg < old[0] or frames < old[1]:
            raise ValueError("ambiguous coverage order")
        old = (seg, frames)
        if row.get("type") not in ("heartbeat", "continuity_break", "rollover"):
            raise ValueError("unknown coverage event")
        if row["type"] == "rollover":
            rollovers.append(row)
    final = coverage[-1]
    if (len(rollovers) != 1 or final.get("type") != "heartbeat" or final.get("status") != "completed" or
        final.get("segment") != report.get("segment") or final.get("capture_frames") != report.get("capture_frames") or
        final.get("scored_blocks") != len(blocks) or final.get("audit_files") != len(audits) or
        type(final.get("dropped_blocks")) is not int or final["dropped_blocks"] != 0):
        raise ValueError("incomplete terminal coverage")
    rollover = rollovers[0]
    if (rollover.get("context_preserved") is not True or
        rollover.get("segment") != final["segment"] or rollover.get("capture_frames") != final["capture_frames"] or
        not _int(rollover.get("carried_pending_frames")) or rollover["carried_pending_frames"] >= BLOCK or
        rollover["carried_pending_frames"] != report.get("pending_unscored_frames")):
        raise ValueError("unknown cross-run open span")
    event_counts = final.get("counts")
    if not isinstance(event_counts, dict):
        raise ValueError("missing terminal counters")
    for k in ("clock_discontinuities", "sample_discontinuities", "invalid_sample_timestamps", "discarded_frames"):
        if not _int(report.get(k)) or event_counts.get(k, 0) != report[k]:
            raise ValueError("continuity receipt mismatch")
    # Counters do not establish UTC bounds. Rollover keeps the old Stream
    # segment, frame coordinate and pending/history into the next run.
    return Counter(block_rows=len(blocks), audit_rows=len(audits),
                   coverage_rows=len(coverage), rollover_context_observed=1,
                   carried_pending_frames=rollover["carried_pending_frames"],
                   clock_discontinuities=report["clock_discontinuities"],
                   sample_discontinuities=report["sample_discontinuities"],
                   invalid_sample_timestamps=report["invalid_sample_timestamps"])


def observe_closed_run(source_bytes, run_id, read_named, guard):
    """Return only route-safe aggregate observations, not private rows.

    Source bytes are canonical software, not historical audio. The local guard
    must validate actual provenance/liveness and existing authorization outside
    this draft. Callback reads one named member of one already selected run
    using safe bounded read-only access; *not* a remote or arbitrary read API.
    """
    counts = Counter()
    reasons = Counter()
    phase = "source_or_scope_unverified"
    try:
        if type(source_bytes) is not bytes or _sha(source_bytes) != RECORDER_SHA or not isinstance(run_id, str) or not RUN.fullmatch(run_id):
            raise ValueError("source pin or run")
        guard()
        phase = "metadata_unverified"
        first = {k: _bounded(read_named, k, limit) for k, limit in META.items()}
        if first["candidates.jsonl"]:
            raise ValueError("unexpected legacy candidate source")
        report, shadow = _json(first["report.json"]), _json(first["v05-shadow-status.json"])
        blocks, audits, coverage = (_logs(first[k]) for k in ("v05-standalone-blocks.jsonl", "audits.jsonl", "coverage.jsonl"))
        counts.update(_observe_metadata(report, shadow, coverage, blocks, audits, run_id))
        phase = "record_links_unverified"
        links = list(_audio_rows(blocks, audits, counts))
        if (counts["candidate_audio_links"] != report.get("candidate_audio_files") or
            counts["candidate_audio_links"] != shadow.get("shadow_audio_saved") or
            counts["candidate_windows"] != report.get("strong_windows") or
            counts["candidate_windows"] != shadow.get("v05_strong_windows") or
            len(links) != counts["candidate_audio_links"]+counts["audit_rows"]):
            raise ValueError("audio receipt coverage mismatch")
        for link in links:
            phase = "raw_audio_unverified"
            guard()
            _verified_wav(read_named, link)
            counts["first_hash_pcm_matches"] += 1
        guard()
        phase = "metadata_changed_or_unreadable"
        second = {k: _bounded(read_named, k, limit) for k, limit in META.items()}
        if first != second:
            raise ValueError("changed metadata")
        # A second exact full raw read distinguishes same metadata from stable
        # content during this bounded observation. Still not an immutable fence.
        for link in links:
            phase = "second_raw_audio_unverified"
            guard()
            _verified_wav(read_named, link)
            counts["second_hash_pcm_matches"] += 1
        phase = "guard_failed"
        guard()
        # Final metadata re-read binds both sweeps to the same receipts.
        phase = "metadata_changed_or_unreadable"
        if second != {k: _bounded(read_named, k, limit) for k, limit in META.items()}:
            raise ValueError("changed metadata")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError,
            EOFError, wave.Error, RuntimeError):
        reasons[phase] += 1
    return {"counts": dict(sorted(counts.items())), "blockers": dict(reasons),
            "closed_rollover_observation_pass": not reasons,
            "inventory_fence_verified": False, "cross_run_open_span_verified": False,
            "clock_mapping_verified": False, "exposure_inventory_verified": False,
            "training_membership_verified": False, "cutover_authorized": False,
            "production_ready": False}
