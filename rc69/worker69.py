"""Source-only status-first worker integration contract.
Not an entry point or scheduler. It may be invoked only by an already authorized
fixed local maintenance caller holding the existing exclusive job lock. All I/O
callbacks must be the trusted application implementations, never remote input.
The separately provisioned read-only connector never starts or retries a job.
"""
from status69 import failure_code, report_digest, status_record, valid_report

AUDIT_STAGES = ('catalog_first','integrity','catalog_second')

class GuardFailure(Exception):
    pass

def observe(*, authorized, guard, audit, write_status, write_report, now):
    # No status or report mutation until local authorization is verified.
    if authorized() is not True: raise PermissionError('local authorization required')
    stage='precheck'
    seen=[]
    def guarded():
        try: guard()
        except TimeoutError: raise
        except Exception: raise GuardFailure() from None
    def publish(state, failure=None, digest=None):
        write_status(status_record(state,stage,now(),failure,digest))
    def progress(next_stage):
        nonlocal stage
        if len(seen)>=len(AUDIT_STAGES) or next_stage!=AUDIT_STAGES[len(seen)]: raise ValueError('invalid audit stage order')
        seen.append(next_stage)
        stage=next_stage
        guarded()
        publish('running')
    try:
        guarded();publish('running')
        progress('catalog_first')
        report=audit(progress,guarded)
        stage='validate_report';guarded();publish('running');valid_report(report)
        if tuple(seen)!=AUDIT_STAGES: raise ValueError('incomplete audit stages')
        digest=report_digest(report)
        stage='persist_report';guarded();publish('running');write_report(report)
        # No connector install/reload after audit; readback must be independent.
        publish('completed',digest=digest)
    except Exception as exc:
        # Do not store exception strings, or claim a newer report is current.
        publish('failed',failure='protection_or_health' if isinstance(exc,GuardFailure) else failure_code(stage,exc))
        return False
    return True
