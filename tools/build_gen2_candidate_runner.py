"""Build a reproducible owner-local Gen2 research runner, never deploys."""
import base64
import hashlib
import io
from pathlib import Path
import zipfile

PINS={
 'existing_features_and_forest.py':'df62fd1baedef00604ce0eef4a6a31dc260c8b38ec4afdf6a4f4336fd46b9b13',
 'fresh_experiment.py':'970746422a2d977ce99488b58f3633585f74280df1c358f61a17664f21b7e1a9',
 'gen2_development_cv.py':'d40654673d322db5fb8ad9e0e4a38898c108fd35710e63f8b15972b10ca86b91',
 'fresh_candidate_v2.py':'dec222fa9327d590ff9d6c0b46988433282c034671902ca6de5ab7fec0e05aa4',
 'test_gen2_development_cv.py':'77c811960d1bd2ef7a8f6f472a510d5682b0e01c25ee14f6c3a18d49b2f4046f',
 'test_fresh_candidate_v2.py':'c1d18ba6c898611d02d6e120c53f4b7998908362c7778bb95cc329f04e78cc2f',
 'test_fresh_experiment.py':'31007ef98277af4ec5169075529bf1d7ca1789df918702a678292cf8135a0eb1',
}
MAIN=b'''import sys, unittest
import fresh_candidate_v2
suite=unittest.defaultTestLoader.loadTestsFromNames([
    'test_gen2_development_cv','test_fresh_candidate_v2','test_fresh_experiment'])
if not unittest.TextTestRunner(stream=sys.stdout,verbosity=1).run(suite).wasSuccessful():
    raise SystemExit(1)
fresh_candidate_v2.main()
'''

def build(source):
    files={}
    for name,pin in PINS.items():
        raw=(Path(source)/name).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=pin:raise ValueError('source mismatch: '+name)
        files[name]=raw
    result=io.BytesIO()
    with zipfile.ZipFile(result,'w',compression=zipfile.ZIP_STORED) as z:
        for name,raw in sorted({'__main__.py':MAIN,**files}.items()):
            info=zipfile.ZipInfo(name,date_time=(1980,1,1,0,0,0))
            info.create_system=3;info.external_attr=0o100644<<16
            z.writestr(info,raw)
    return result.getvalue()

if __name__=='__main__':
    import sys
    if len(sys.argv)!=2:raise SystemExit('usage: build_gen2_candidate_runner.py OUTPUT.b64')
    raw=build(Path(__file__).parent)
    Path(sys.argv[1]).write_bytes(base64.b64encode(raw)+b'\n')
    print('zipapp sha256:',hashlib.sha256(raw).hexdigest())
