"""Source-only adapter for an existing locally authorized dashboard action.

No HTTP route, connector update, scheduler or authorization issuance. The
dashboard must validate origin/token and supply its own private sentinel,
existing exclusive job lock, health guard, atomic writer and fixed worker.
Nothing here makes an arbitrary command or path remotely executable.
"""
import os
import json
from pathlib import Path
import threading
import time

STATUS_NAME = "gen2-shadow-preflight-status.json"
EXPECTED = frozenset(("state", "logs_observed", "logs_matched", "logs_grew",
    "private_metadata_links", "local_process_and_disk_observed", "reported_identity_linked",
    "loaded_source_verified", "externally_anchored", "clock_mapping_verified",
    "inventory_fence_verified", "training_membership_verified", "production_ready"))


def aggregate(report):
    """Strictly filter the single fixed worker result before status storage."""
    if not isinstance(report, dict) or set(report) != EXPECTED:
        raise ValueError("unexpected worker report")
    if (report["state"] != "observed_not_certified" or
            type(report["logs_observed"]) is not int or report["logs_observed"] != 4 or
            type(report["logs_matched"]) is not int or report["logs_matched"] != 4 or
            type(report["logs_grew"]) is not int or
            not 0 <= report["logs_grew"] <= 4 or
            type(report["private_metadata_links"]) is not int or
            not 0 <= report["private_metadata_links"] <= 50000 or
            report["local_process_and_disk_observed"] is not True or
            report["reported_identity_linked"] is not True):
        raise ValueError("invalid aggregate report")
    for key in ("loaded_source_verified", "externally_anchored", "clock_mapping_verified",
                "inventory_fence_verified", "training_membership_verified", "production_ready"):
        if report[key] is not False:
            raise ValueError("unexpected certification")
    return dict(report)


def start(manager, authorization, *, expected_authorization, guard, atomic_write, fixed_worker,
          fixed_reader,
          thread_factory=threading.Thread, now=time.time):
    """Launch one fixed worker while holding the existing shared lock.

    The host must never expose expected_authorization, guard, writer or worker
    as caller-controlled input. Local approval is enforced by the host route,
    not by this prototype alone. No automatic retry or reset is performed.
    """
    if expected_authorization is None or authorization is not expected_authorization:
        raise PermissionError("local authorization required")
    if Path(manager.root) != Path(manager.home) / "BarkPrint-Development":
        raise ValueError("unexpected fixed status root")
    if read_status(manager.home, fixed_reader)["state"] != "not_started":
        raise ValueError("prior status requires inspection")
    guard()
    fd = manager.lock()
    def write(state, report=None):
        payload = dict(schema=1, state=state, updated_epoch=int(now()), production_ready=False)
        if report is not None:
            payload["report"] = report
        atomic_write(manager.root / STATUS_NAME, payload)
    def run():
        try:
            guard()
            report = aggregate(fixed_worker())
            guard()
            write("completed", report)
        except Exception:
            try:
                write("failed")
            except Exception:
                pass
        finally:
            os.close(fd)
    try:
        if read_status(manager.home, fixed_reader)["state"] != "not_started":
            raise ValueError("prior status requires inspection")
        write("running")
        thread_factory(target=run, daemon=True).start()
    except BaseException:
        os.close(fd)
        raise
    return dict(state="accepted", production_ready=False)


def read_status(home, fixed_reader):
    """Return only the fixed aggregate status; never expose raw error details.

    The connector must supply its existing bounded safe reader. This function
    adds no connector tool and does not provision or reload anything.
    """
    try:
        raw = fixed_reader(Path(home) / "BarkPrint-Development", STATUS_NAME, 8192)
        doc = json.loads(raw)
        if not isinstance(doc, dict) or doc.get("state") not in ("running", "completed", "failed"):
            raise ValueError("invalid status")
        keys = {"schema", "state", "updated_epoch", "production_ready"}
        if doc["state"] == "completed": keys.add("report")
        if (set(doc) != keys or type(doc["schema"]) is not int or doc["schema"] != 1 or
                type(doc["updated_epoch"]) is not int or doc["updated_epoch"] < 0 or
                doc["production_ready"] is not False):
            raise ValueError("invalid status schema")
        if doc["state"] == "completed":
            doc["report"] = aggregate(doc["report"])
        return doc
    except FileNotFoundError:
        return dict(schema=1, state="not_started", production_ready=False)
    except (OSError, ValueError, TypeError, KeyError):
        return dict(schema=1, state="unavailable", production_ready=False)
