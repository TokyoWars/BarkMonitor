import ast, base64, hashlib, unittest, zlib
from pathlib import Path
P=Path(__file__).resolve().parent
class PackageTest(unittest.TestCase):
    def test_embedded_payload(self):
        tree=ast.parse((P/'install_signed_updater.py').read_text())
        values={n.targets[0].id:ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and len(n.targets)==1 and isinstance(n.targets[0],ast.Name) and n.targets[0].id in ('PAYLOAD','NEW_SHA')}
        raw=zlib.decompress(base64.b64decode(values['PAYLOAD'],validate=True))
        self.assertEqual(raw,(P/'dashboard_updater.py').read_bytes())
        self.assertEqual(hashlib.sha256(raw).hexdigest(),values['NEW_SHA'])
        compile(raw,'dashboard_updater.py','exec')
if __name__=='__main__':unittest.main()
