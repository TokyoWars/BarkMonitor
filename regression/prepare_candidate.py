import ast, hashlib, json, pathlib, shutil
p=pathlib.Path('.')
h=lambda f:hashlib.sha256(f.read_bytes()).hexdigest()
assert h(p/'dashboard.py')=='baef09ad126c2e4d8f250abcd1e1b3ec3a007c07b5446856aa5ceddf32fbf2d7'
assert h(p/'rc62/dashboard-rc62-draft.py')=='48dcbd2f9a29bfbce74e5e89c77b9ec6c3d8ce68d905f7bdc1a63a9ed553d291'
shutil.copyfile('dashboard.py','rc61.py')
shutil.copyfile('rc62/dashboard-rc62-draft.py','dashboard.py')
shutil.copyfile('rc62/release.json','release.json')
tree=ast.parse((p/'dashboard.py').read_text())
worker=next(n.value.value for n in tree.body if isinstance(n,ast.Assign) and isinstance(n.targets[0],ast.Name) and n.targets[0].id=='RC33_CODE')
(p/'temporal.py').write_text(worker)
(p/'rc59-inspection').mkdir()
shutil.copyfile('rc61.py','rc59-inspection/dashboard-rc61-current.py')
shutil.copyfile('rc60.py','rc59-inspection/dashboard-rc60.py')
# Only the historical RC61 release-specific assertion is advanced to the RC62 successor.
# Original test ran against exact RC61 first. All other historic behavioral tests remain unchanged.
f=p/'test_rc61.py'; s=f.read_text()
s=s.replace('import dashboard as d,rc60','import dashboard as d,rc61 as rc60').replace("(P/'rc60.py')","(P/'rc61.py')")
s=s.replace("self.assertEqual(p['manifest']['version'],'2.2.0-rc61')","self.assertEqual(p['manifest']['version'],'2.2.0-rc62')")
s=s.replace('self.assertEqual(d.archive_fingerprint(),rc60.archive_fingerprint())','self.assertNotEqual(d.archive_fingerprint(),rc60.archive_fingerprint())')
s=s.replace('self.assertEqual(d.RC33_CODE,rc60.RC33_CODE)','self.assertNotEqual(d.RC33_CODE,rc60.RC33_CODE); self.assertEqual(d.STANDALONE_V05_CODE,rc60.STANDALONE_V05_CODE); self.assertEqual(d.RC23_WORKER_CODE,rc60.RC23_WORKER_CODE)')
s=s.replace("self.assertIn('2.2.0-rc61',page)","self.assertIn('2.2.0-rc62',page)").replace("self.assertNotIn('2.2.0-rc60',page)","self.assertNotIn('2.2.0-rc61',page)")
f.write_text(s)
# Independently reconstruct exact delta.
import base64,zlib,struct
r=json.loads((p/'release.json').read_text()); assert r['base_sha256']==h(p/'rc61.py')
data=zlib.decompress(base64.b64decode(r['delta'])); old=(p/'rc61.py').read_bytes(); out=bytearray(); i=0
while i<len(data):
    op=data[i:i+1]; i+=1
    if op==b'C':
        off,n=struct.unpack_from('>II',data,i);i+=8;out+=old[off:off+n]
    elif op==b'L':
        n,=struct.unpack_from('>I',data,i);i+=4;out+=data[i:i+n];i+=n
    else: raise ValueError(op)
assert bytes(out)==(p/'dashboard.py').read_bytes()
assert r['manifest']['sha256']==h(p/'dashboard.py')
print('Exact successor reconstructed:',h(p/'dashboard.py'))
