"""Extract only pinned source dependencies from the canonical source fixture."""
import hashlib,json,pathlib,sys
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent.parent/'tools'))
from reconstruct_dashboard import load_fixture
repo=pathlib.Path(__file__).resolve().parent.parent
manifest=json.loads(pathlib.Path(sys.argv[1]).read_text())['manifest']
out=pathlib.Path(sys.argv[2]);out.mkdir(exist_ok=True,parents=True)
with load_fixture(repo) as t:
    for name,sha in manifest['dependencies'].items():
        if pathlib.Path(name).name!=name:raise ValueError('invalid dependency name')
        matches=[]
        for m in t.getmembers():
            if m.isfile() and pathlib.PurePosixPath(m.name).name==name:
                data=t.extractfile(m).read()
                if hashlib.sha256(data).hexdigest()==sha:matches.append(data)
        if not matches:raise ValueError('Missing exact dependency: '+name)
        (out/name).write_bytes(matches[0]);print('Verified dependency',name)
