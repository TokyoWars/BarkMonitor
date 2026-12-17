import hashlib, io, json, os, tempfile, unittest
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode
import dashboard_lan as d
TOKEN='T'*43; UP='U'*43; REL='a'*64; COMMIT='b'*40; HOST='192.168.1.150:8765'
PAGE=f'<p>Ready &amp; safe</p><form method="post" action="/stage"><input type="hidden" name="token" value="{UP}"></form><h2>Verified candidate 2.2.0-rc11</h2><form method="post" action="/activate"><input type="hidden" name="token" value="{UP}"><input type="hidden" name="release" value="{REL}"><input type="hidden" name="commit" value="{COMMIT}"></form>'
class H:
 def __init__(self,root,peer='192.168.1.20',host=HOST,body=b'',headers=None):
  self.server=SimpleNamespace(lan_admin_enabled=True,server_address=('192.168.1.150',8765),management_local=False,management_host=HOST,management_token=TOKEN,management_back='http://'+HOST+'/',store=SimpleNamespace(root=root,ai_management=d.AIManagement(root.parent)))
  self.client_address=(peer,12345);self.headers=Message();self.headers['Host']=host
  for k,v in (headers or {}).items():self.headers[k]=v
  self.rfile=io.BytesIO(body);self.wfile=io.BytesIO();self.connection=SimpleNamespace(settimeout=lambda v:None);self.response=None;self.out={}
 def send_response(self,s):self.response=s
 def send_header(self,k,v):self.out[k]=v
 def end_headers(self):pass
class Tests(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)/'BarkMonitor';self.root.mkdir();(self.root/'retention-v05.json').write_text('{"hold":true,"enabled":false}')
 def tearDown(self):self.tmp.cleanup()
 def test_boundary(self):
  self.assertTrue(d.lan_admin(H(self.root)))
  for peer in ['192.168.40.20','10.0.0.1','127.0.0.1','8.8.8.8','::1','192.168.1.255']:
   self.assertFalse(d.lan_admin(H(self.root,peer=peer)))
  for hdr in d.LAN_FORWARD_HEADERS:self.assertFalse(d.lan_admin(H(self.root,headers={hdr:'192.168.1.20'})))
  h=H(self.root);h.headers['Host']=HOST;self.assertFalse(d.lan_admin(h));self.assertFalse(d.lan_admin(H(self.root,host='evil.example')))
  h=H(self.root);h.server.lan_admin_enabled=False;self.assertFalse(d.lan_admin(h))
 def test_updater_page(self):
  h=H(self.root)
  with patch.object(d,'updater_request',return_value=PAGE):self.assertTrue(d.lan_updates_get(h,'/software-updates'))
  s=h.wfile.getvalue().decode();self.assertEqual(h.response,200);self.assertIn('Approve &amp; Install',s);self.assertNotIn(UP,s);self.assertIn(TOKEN,s);self.assertIn('/software-updates/activate',s)
  h=H(self.root,peer='192.168.40.2');self.assertTrue(d.lan_updates_get(h,'/software-updates'));self.assertEqual(h.response,403)
 def test_stage_activate(self):
  for action,fields in [('stage',{}),('activate',{'release':REL,'commit':COMMIT})]:
   body=urlencode({'token':TOKEN,**fields}).encode();h=H(self.root,body=body,headers={'Origin':'http://'+HOST,'Content-Type':'application/x-www-form-urlencoded','Content-Length':str(len(body))})
   with patch.object(d,'updater_request',return_value=PAGE) as req:
    self.assertTrue(d.lan_updates_post(h,'/software-updates/'+action));self.assertEqual(h.response,303);req.assert_called_with('/'+action,{'token':UP,**fields})
 def test_bad_requests(self):
  for fields,origin,peer,extra in [({'token':TOKEN},'http://evil.example','192.168.1.20',{}),({'token':TOKEN},'http://'+HOST,'192.168.40.1',{}),({'token':'bad'},'http://'+HOST,'192.168.1.20',{}),({'token':TOKEN,'cmd':'arbitrary'},'http://'+HOST,'192.168.1.20',{}),({'token':TOKEN},'http://'+HOST,'192.168.1.20',{'X-Forwarded-For':'192.168.1.20'}),({'token':TOKEN},'http://'+HOST,'192.168.1.20',{'Sec-Fetch-Site':'cross-site'})]:
   body=urlencode(fields).encode();h=H(self.root,peer=peer,body=body,headers={'Origin':origin,'Content-Type':'application/x-www-form-urlencoded','Content-Length':str(len(body)),**extra})
   with patch.object(d,'updater_request') as req:d.lan_updates_post(h,'/software-updates/stage');self.assertIn(h.response,(403,409));req.assert_not_called()
 def test_stale_candidate(self):
  body=urlencode({'token':TOKEN,'release':'c'*64,'commit':COMMIT}).encode();h=H(self.root,body=body,headers={'Origin':'http://'+HOST,'Content-Type':'application/x-www-form-urlencoded','Content-Length':str(len(body))})
  with patch.object(d,'updater_request',return_value=PAGE) as req:d.lan_updates_post(h,'/software-updates/activate');self.assertEqual(h.response,409);req.assert_called_once_with()
 def test_ai_scope(self):
  for peer,expected in [('192.168.1.20',202),('192.168.40.20',403)]:
   h=H(self.root,peer=peer,body=b'{}',headers={'Origin':'http://'+HOST,'Content-Type':'application/json','Content-Length':'2','X-BarkMonitor-Management-Token':TOKEN})
   with patch.object(h.server.store.ai_management,'start_shadow') as start:
    d.ai_post(h,'/api/ai-management/shadow-enable');self.assertEqual(h.response,expected)
    if expected==202:start.assert_called_once_with(True)
    else:start.assert_not_called()
   self.assertFalse(d.management_web.local(h))
 def test_protection(self):
  (self.root/'retention-v05.json').write_text('{"hold":false,"enabled":false}');body=urlencode({'token':TOKEN}).encode();h=H(self.root,body=body,headers={'Origin':'http://'+HOST,'Content-Type':'application/x-www-form-urlencoded','Content-Length':str(len(body))})
  with patch.object(d,'updater_request') as req:d.lan_updates_post(h,'/software-updates/stage');self.assertEqual(h.response,409);req.assert_not_called()
if __name__=='__main__':unittest.main(verbosity=2)
