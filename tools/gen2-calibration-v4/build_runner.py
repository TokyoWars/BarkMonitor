"""Build a deterministic source-only research zipapp. No production changes."""
import base64
import hashlib
import io
from pathlib import Path
import sys
import zipfile

FILES=('existing_features_and_forest.py','gen2_extended_features.py','gen2_calibrated_cv.py',
       'fresh_experiment_v4.py','fresh_candidate_v4.py','test_gen2_extended_features.py',
       'test_gen2_calibrated_cv.py','test_fresh_experiment_v4.py','test_fresh_candidate_v4.py')
MAIN=b"""import unittest,sys
suite=unittest.defaultTestLoader.loadTestsFromNames([
 'test_gen2_extended_features','test_gen2_calibrated_cv',
 'test_fresh_experiment_v4','test_fresh_candidate_v4'])
if not unittest.TextTestRunner(stream=sys.stdout,verbosity=1).run(suite).wasSuccessful():
    raise SystemExit(1)
import fresh_candidate_v4
fresh_candidate_v4.main()
"""

def build(root):
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w',compression=zipfile.ZIP_STORED) as z:
        for name,raw in sorted({'__main__.py':MAIN,**{n:(Path(root)/n).read_bytes() for n in FILES}}.items()):
            info=zipfile.ZipInfo(name,date_time=(1980,1,1,0,0,0))
            info.create_system=3;info.external_attr=0o100644<<16
            z.writestr(info,raw)
    return out.getvalue()

if __name__=='__main__':
    raw=build(Path(__file__).parent)
    if len(sys.argv)!=2:raise SystemExit('usage: build_runner.py OUTPUT.b64')
    Path(sys.argv[1]).write_bytes(base64.b64encode(raw)+b'\n')
    print('sha256:',hashlib.sha256(raw).hexdigest())
