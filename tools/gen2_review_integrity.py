"""Offline exact review successor verification; owner trust must be verified by caller."""
import hashlib
import hmac
import re
import gen2_build_review_successor as builder

def verify_candidate(candidate, *, authenticated_source_sha256, rc72_source, source_dir):
    if not isinstance(candidate, bytes) or not 0 < len(candidate) <= 2 * 1024 * 1024:
        raise ValueError('invalid candidate')
    if not isinstance(authenticated_source_sha256,str) or not re.fullmatch(r'[0-9a-f]{64}',authenticated_source_sha256):
        raise ValueError('missing authenticated release fingerprint')
    digest=hashlib.sha256(candidate).hexdigest()
    if not hmac.compare_digest(digest,authenticated_source_sha256): raise ValueError('release fingerprint mismatch')
    if not hmac.compare_digest(candidate,builder.build(rc72_source,source_dir)):
        raise ValueError('candidate reconstruction mismatch')
    return {'source_sha256':digest,'source_reproduced':True,'publisher_authenticated_by_this_function':False,'production_ready':False}
