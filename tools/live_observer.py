"""Source-only orchestration of the fixed read-only recorder log and v0.5
aggregate screen. This is NOT a local attestation provider, endpoint, model,
real microphone listener, capture process, or deployment.

The existing v0.5 source provides ANY-bark candidate windows only. It cannot
establish target/other dog, noise classes, quiet, or calibrated confidence.
The observation provider and clock must be trusted local implementations;
the fixture provider is not authorization or provenance proof.
"""
from fixed_live_reader import FixedReader, ReaderUnavailable
from live_screen import LiveAccumulator, V05Adapter, integer


class LiveObserver:
    def __init__(self, directory_fd, observation_provider, clock):
        self.provider = observation_provider
        self.clock = clock
        self.accumulator = LiveAccumulator(target_mode=False)
        self.bad = False
        self.reader = None
        self.adapter = None
        try:
            self.reader = FixedReader(directory_fd, self._guard)
        except ReaderUnavailable:
            self.bad = True

    def _guard(self):
        """A future trusted local provider must return source bytes and fresh
        process-bound statuses through an independently authorized fixed path.
        Does not interpret a caller's boolean as attestation.
        """
        try:
            source, base, worker = self.provider()
            a = V05Adapter(source, base, worker)
            now = self.clock()
            if not integer(now) or not a.source_fresh(now):
                return None
            self.adapter = a
            return (a.run, base["pid"], base["script_sha256"],
                    base["capture_sha256"], base["model_sha256"],
                    base["reference_sha256"])
        except Exception:
            return None

    def _time(self):
        try:
            now = self.clock()
            return now if integer(now) and now >= 0 else None
        except Exception:
            return None

    def _unavailable(self, now, reason):
        self.bad = True
        # Return a clean empty aggregate rather than leaking window/time
        # details from a partially accepted or invalidated source batch.
        out = LiveAccumulator(target_mode=False).snapshot(now if now is not None else 0, source_fresh=False)
        out["display_as_of_frame"] = now
        out["observation_reason"] = reason
        out["backlog_bytes"] = None
        return out

    def poll(self):
        now = self._time()
        if now is None:
            return self._unavailable(None, "clock_unavailable")
        if self.bad or self.reader is None:
            return self._unavailable(now, "source_unavailable")
        try:
            rows, backlog = self.reader.poll()
            # Decode every row first; never publish a partial failing batch.
            blocks = [self.adapter.decode(row) for row in rows]
            for block in blocks:
                self.accumulator.ingest(block)
            now = self._time()
            if now is None:
                return self._unavailable(None, "clock_unavailable")
            if self._guard() != self.reader.binding:
                return self._unavailable(now, "source_unavailable")
            out = self.accumulator.snapshot(now, source_fresh=backlog == 0)
            # Full backlog catch-up is required before "current"; the screen
            # cannot mistake an old prefix for recent activity. A trailing
            # incomplete row is retained by AppendCursor for the next poll.
            if backlog:
                out["status"] = "catching_up"
                out["observation_reason"] = "backlog"
            else:
                out["observation_reason"] = (
                    "current_candidate_only" if out["status"] == "current"
                    else "stale_or_no_complete_block")
            out["backlog_bytes"] = backlog
            return out
        except (ReaderUnavailable, ValueError, TypeError, OverflowError):
            return self._unavailable(now, "invalidated")

    def close(self):
        self.bad = True
        if self.reader is not None:
            self.reader.close()
