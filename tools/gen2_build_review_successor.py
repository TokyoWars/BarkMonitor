"""Build a review-menu successor from exact RC72 and pinned RC73 components."""
import hashlib
import gen2_build_rc73_candidate as previous
import gen2_flagged_review_draft as menu
from gen2_live_review_changes import CHANGES as live_changes

CHANGES = menu.CHANGES + live_changes


def build(base, source_dir):
    candidate = previous.build(base, source_dir)
    for old, new in CHANGES:
        if candidate.count(old) != 1:
            raise ValueError('unexpected review anchor')
        candidate = candidate.replace(old, new, 1)
    # Restore the menu before the existing proof reconstructs the exact RC72.
    needle = b'def m73_restore_rc72(raw):\n'
    reverse = ('    for old,new in ' + repr(tuple(reversed(CHANGES))) + ':\n'
               '        if raw.count(new)!=1: raise ValueError("review anchor mismatch")\n'
               '        raw=raw.replace(new,old,1)\n').encode()
    block_start = candidate.index(previous.prior.BEGIN) + len(previous.prior.BEGIN)
    block_end = candidate.index(previous.prior.END, block_start)
    block = candidate[block_start:block_end]
    # The review update must not introduce another preflight or audit control.
    boundary = b'\n_gx_adapter = '
    if block.count(boundary) != 1:
        raise ValueError('unexpected preflight boundary')
    block = block.split(boundary, 1)[0] + b'\n'
    if block.count(needle) != 1:
        raise ValueError('unexpected proof anchor')
    wrapper = ('def m73_restore_rc72(raw):\n'
               '    raw=m73_restore_menu_base(raw)\n').encode() + reverse + b'    return raw\n'
    block = block.replace(needle, b'def m73_restore_menu_base(raw):\n', 1)
    anchor = b'def m67_base_proof(path):\n'
    if block.count(anchor) != 1:
        raise ValueError('unexpected proof entry')
    block = block.replace(anchor, wrapper + anchor, 1)
    assignment = b"M73_BLOCK_SHA='" 
    start = block.index(assignment) + len(assignment)
    digest = block[start:start+64]
    old = assignment + digest + b"'"
    normalized = assignment + b'0'*64 + b"'"
    if block.count(old) != 1:
        raise ValueError('unexpected proof digest')
    block = block.replace(old, normalized, 1)
    updated = hashlib.sha256(block).hexdigest().encode()
    candidate = candidate[:block_start] + block.replace(normalized, assignment + updated + b"'", 1) + candidate[block_end:]
    compile(candidate, '<review-successor>', 'exec')
    return candidate
