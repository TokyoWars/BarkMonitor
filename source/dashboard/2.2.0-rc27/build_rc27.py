import pathlib,hashlib,ast,json,base64,difflib,struct,zlib
P=pathlib.Path(__file__).parent;base=(P/'rc26.py').read_bytes()
assert hashlib.sha256(base).hexdigest()=='ae7055201e2449807cab89498fade2870b5b616ef0c3076590dbdad03fb82204'
s=base.decode()
def rep(a,b):
 global s
 assert s.count(a)==1,(s.count(a),a[:160])
 s=s.replace(a,b)
rep("def ai_get(h,path):\n    if path not in ('/ai-management','/api/ai-management/status'):return False",
    "AI_CURRENT_MARKUP="+repr((P/'ai_current.html').read_text())+"\nAI_CURRENT_JS="+repr((P/'ai_current.js').read_text())+"\n\ndef ai_get(h,path):\n    if path not in ('/ai-management','/ai-management/archive','/api/ai-management/status'):return False")
old="        b=('<!doctype html><html lang=\"en\"><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>AI Management</title><style>'+management_web.LOCAL_STYLE+'pre{white-space:pre-wrap;overflow-wrap:anywhere}</style><main><a href=\"'+back+'#management-page\">Back to Management</a><h1>AI Management · RC26</h1>"
rep(old,"        if path=='/ai-management':\n            script=AI_CURRENT_JS\n            b=('<!doctype html><html lang=\"en\"><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>AI Management</title><style>'+management_web.LOCAL_STYLE+'pre{white-space:pre-wrap;overflow-wrap:anywhere}progress{width:100%;height:14px}#trainingStatus{margin-top:18px}#actionError{color:#9f2828}</style><main><a href=\"'+back+'#management-page\">Back to Management</a>'+AI_CURRENT_MARKUP+'</main><script>'+script+'</script></html>').encode()\n        else:\n            script=AI_JS\n"+old.replace('        b=', '            b=').replace('Back to Management</a><h1>AI Management · RC26','Back to Management</a> · <a href=\"/ai-management\">Current AI Management</a><h1>Advanced &amp; historical reports'))
rep("digest=base64.b64encode(hashlib.sha256(AI_JS.encode()).digest()).decode()","digest=base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()")
s=s.replace('2.2.0-rc26','2.2.0-rc27')
out=s.encode();compile(s,'dashboard.py','exec');ast.parse(s,feature_version=(3,9));(P/'dashboard.py').write_bytes(out)
bl=base.splitlines(keepends=True);nl=out.splitlines(keepends=True);offsets=[0]
for l in bl:offsets.append(offsets[-1]+len(l))
ops=bytearray()
for tag,a,b,c,d in difflib.SequenceMatcher(None,bl,nl,autojunk=False).get_opcodes():
 if tag=='equal' and b>a:ops.extend(b'C'+struct.pack('>II',offsets[a],offsets[b]-offsets[a]))
 elif tag in ('replace','insert'):
  data=b''.join(nl[c:d]);ops.extend(b'L'+struct.pack('>I',len(data))+data)
pkg=json.loads((P/'rc26-release.json').read_text());pkg['base_sha256']=hashlib.sha256(base).hexdigest();pkg['manifest']['version']='2.2.0-rc27';pkg['manifest']['sha256']=hashlib.sha256(out).hexdigest();pkg['delta']=base64.b64encode(zlib.compress(ops,9)).decode()
(P/'release.json').write_text(json.dumps(pkg,separators=(',',':'))+'\n')
print(pkg['manifest']['sha256'],len(out))
