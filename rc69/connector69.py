"""Source-only composition of fixed readback into existing tool.
No filesystem writes, execution of live connector, tunnel reload or installation.
Only an existing trusted updater/authorization path may deploy the candidate.
"""
import hashlib

START='\n# BEGIN RC69 STATUS-FIRST READBACK\n'
END='\n# END RC69 STATUS-FIRST READBACK\n'
WRAPPER="""
_m69_prior_training=TOOLS['get_training_progress'][2]
def _m69_training():
    x=_m69_prior_training()
    if not isinstance(x,dict): raise ValueError('invalid prior training result')
    result=dict(x)
    result['gen2_preflight']=_m69_status.readback(Path.home(),sr_read)
    return result
TOOLS['get_training_progress']=(TOOLS['get_training_progress'][0],TOOLS['get_training_progress'][1],_m69_training)
"""
def compose(old, *, expected_base_sha256, status_source):
    """Trusted installer supplies independently pinned old connector fingerprint.
    A fingerprint computed from arbitrary incoming bytes is not verification.
    The exact source module must be pinned in the candidate manifest/CI.
    """
    if not isinstance(old,bytes) or len(old)>1024*1024: raise ValueError('connector input')
    if hashlib.sha256(old).hexdigest()!=expected_base_sha256: raise ValueError('connector base fingerprint mismatch')
    text=old.decode('utf8')
    if START in text or END in text: raise ValueError('already has status-first extension')
    if text.count('# END RC67 fixed reconciliation readback')!=1: raise ValueError('missing exact predecessor anchor')
    if text.count('# BEGIN RC68 fixed Gen2 readback')!=text.count('# END RC68 fixed Gen2 readback') or text.count('# BEGIN RC68 fixed Gen2 readback')>1: raise ValueError('unexpected RC68 predecessor')
    compile(status_source,'status69.py','exec')
    isolated='import types as _m69_types\n_m69_status=_m69_types.ModuleType(\"status69_fixed\")\nexec(compile('+repr(status_source)+',\"status69.py\",\"exec\"),_m69_status.__dict__)\n'
    candidate=text+START+isolated+WRAPPER+END
    compile(candidate,'server.py','exec')
    assert candidate[:len(text)]==text
    return candidate.encode('utf8')
