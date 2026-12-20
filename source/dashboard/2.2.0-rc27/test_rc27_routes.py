import base64,hashlib,io,re,types,unittest
from pathlib import Path
from unittest.mock import patch
import dashboard as d
from test_rc16_lan import Handler
class TestRoutes(unittest.TestCase):
    def handler(self,peer='192.168.1.44'):
        h=Handler(peer=peer);h.server.management_back='/';h.wfile=io.BytesIO();h.outheaders={}
        h.send_response=lambda code:setattr(h,'code',code)
        h.send_header=lambda k,v:h.outheaders.update({k:v})
        h.end_headers=lambda:None
        return h
    def test_separate_pages_and_csp(self):
        for path in ('/ai-management','/ai-management/archive'):
            h=self.handler();self.assertTrue(d.ai_get(h,path));self.assertEqual(h.code,200)
            body=h.wfile.getvalue().decode();script=re.search(r'<script>(.*)</script>',body,re.S).group(1)
            digest=base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
            self.assertIn("sha256-"+digest,h.outheaders['Content-Security-Policy'])
            self.assertEqual(script,d.AI_CURRENT_JS if path=='/ai-management' else d.AI_JS)
            self.assertEqual('RC24 comparative historical replay' in body,path.endswith('/archive'))
            self.assertIn('/ai-management/archive' if path=='/ai-management' else 'Current AI Management',body)
    def test_archive_rejects_untrusted_peer(self):
        for path in ('/ai-management','/ai-management/archive'):
            h=self.handler('192.168.40.22')
            with patch.object(d.management_web,'send') as send:
                self.assertTrue(d.ai_get(h,path));self.assertEqual(send.call_args.args[-1],403)
    def test_current_script_and_markup_exact(self):
        root=Path(__file__).parent
        self.assertEqual(d.AI_CURRENT_JS,(root/'ai_current.js').read_text())
        self.assertEqual(d.AI_CURRENT_MARKUP,(root/'ai_current.html').read_text())
if __name__=='__main__':unittest.main()
