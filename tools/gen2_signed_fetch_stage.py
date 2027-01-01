"""Fixed receipt delivery into authenticated stage; no activation or install.

The installed updater must be explicitly integrated and use a real shared lock.
This module is not a remotely callable entry point.
"""
from gen2_receipt_transport import fetch
from gen2_authenticated_stage import authenticated_stage

def fetch_and_stage(*,home,release,lock,grant_root,now,commit,package_raw,
                    expected_active,reconstruct,rc72_source,source_dir):
    lock.assert_held()
    receipt_raw,signature=fetch(home)
    lock.assert_held()
    return authenticated_stage(release=release,lock=lock,grant_root=grant_root,
        receipt_raw=receipt_raw,signature=signature,now=now,commit=commit,
        package_raw=package_raw,expected_active=expected_active,reconstruct=reconstruct,
        rc72_source=rc72_source,source_dir=source_dir)
