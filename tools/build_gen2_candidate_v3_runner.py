"""Reproducible owner-local extended-feature Gen2 research runner."""
import base64
import hashlib
import io
from pathlib import Path
import zipfile

PINS={
 'existing_features_and_forest.py':'df62fd1baedef00604ce0eef4a6a31dc260c8b38ec4afdf6a4f4336fd46b9b13',
 'fresh_experiment_v3.py':'353b52818e76e21c9e04750e14a0853c0e879c3b23a33fa2df7928ff7c36b4ac',
 'gen2_development_cv_v3.py':'86a3c5e1e99e34a86c8434f7049bbda546b688e3e418cf1174ea33d73e1886a9',
 'gen2_extended_features.py':'2904f17ac7f2a1c9a6020d1624559557cb86297e3e19ae1290c962da953fd4aa',
 'fresh_candidate_v3.py':'1cb3819196ca6bbf041adc76441250664b9916b3802b3015a48874dfe89fd71a',
 'test_gen2_extended_features.py':'280740f87d197c7ea78336c264e9c6641805d2cb40d9e818a3c8ea388fdbe9f5',
 'test_gen2_development_cv_v3.py':'8d943985649b13f47afb05394625c60d9d2877cb782c6b9e4c3f025e53f69b4c',
 'test_fresh_experiment_v3.py':'881b22f1b2e91e12af75f7102e5f5244be9dc64da68b9c2a0c924c3ce936a86a',
 'test_fresh_candidate_v3.py':'5578b67e3d8445fbb0b9ffa565726c7bc42baeccd999e30c9b4346b06a24535f',
}
MAIN=b'''import sys, unittest
import fresh_candidate_v3
suite=unittest.defaultTestLoader.loadTestsFromNames([
    'test_gen2_extended_features','test_gen2_development_cv_v3',
    'test_fresh_experiment_v3','test_fresh_candidate_v3'])
if not unittest.TextTestRunner(stream=sys.stdout,verbosity=1).run(suite).wasSuccessful():
    raise SystemExit(1)
fresh_candidate_v3.main()
'''

def build(source):
    files={}
    for name,pin in PINS.items():
        raw=(Path(source)/name).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=pin:raise ValueError('source mismatch: '+name)
        files[name]=raw
    out=io.BytesIO()
    with zipfile.ZipFile(out,'w',compression=zipfile.ZIP_STORED) as z:
        for name,raw in sorted({'__main__.py':MAIN,**files}.items()):
            info=zipfile.ZipInfo(name,date_time=(1980,1,1,0,0,0));info.create_system=3;info.external_attr=0o100644<<16
            z.writestr(info,raw)
    return out.getvalue()

if __name__=='__main__':
    import sys
    if len(sys.argv)!=2:raise SystemExit('usage: build_gen2_candidate_v3_runner.py OUTPUT.b64')
    raw=build(Path(__file__).parent)
    Path(sys.argv[1]).write_bytes(base64.b64encode(raw)+b'\n')
    print('zipapp sha256:',hashlib.sha256(raw).hexdigest())
