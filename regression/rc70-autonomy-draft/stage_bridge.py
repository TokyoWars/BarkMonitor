"""Exact staging bridge to dashboard_release; no fetch, activate, restart,
approval or scheduler. This adapter needs the real shared update/audit lock.
The caller must hold and revalidate the owner grant in the full transaction.
"""
import io,json,tempfile,zipfile
from pathlib import Path
from pinned_package import bind,sha,canonical
def stage_pinned(release,receipt,commit,raw,*,expected_active,reconstruct,lock):
    lock.assert_held()
    status=release.status()
    if status['selected_for_next_start']!=expected_active:
        raise ValueError('selected baseline changed')
    with release.db() as c:current=release.verified(c,expected_active)
    base=release.regular(release.payload_path(expected_active))
    pinned=bind(receipt,commit,raw,base,current['manifest'],reconstruct=reconstruct)
    m=json.loads(pinned.manifest_bytes)
    release.manifest_check(m,pinned.dashboard_bytes)
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('manifest.json',pinned.manifest_bytes)
        z.writestr('dashboard.py',pinned.dashboard_bytes)
    data=buf.getvalue()
    lock.assert_held()
    if release.status()['selected_for_next_start']!=expected_active:
        raise ValueError('baseline changed before stage')
    with tempfile.TemporaryDirectory(dir=release.root()) as d:
        p=Path(d)/'dashboard.zip';p.write_bytes(data)
        target=release.stage(p,sha(data))
    if not isinstance(target,dict) or not isinstance(target.get('hash'),str) or target['hash']==expected_active or target.get('manifest')!=m:
        raise ValueError('staged release identity mismatch')
    lock.assert_held()
    if release.status()['selected_for_next_start']!=expected_active:
        raise ValueError('staging unexpectedly selected a release')
    with release.db() as c:readback=release.verified(c,target['hash'])
    if canonical(readback['manifest'])!=pinned.manifest_bytes or sha(release.regular(release.payload_path(target['hash'])))!=pinned.source_sha:
        raise ValueError('staged payload differs from verified package')
    return {'commit':commit,'before':expected_active,'target':target}
