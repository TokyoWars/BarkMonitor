"""Offline RC72 updater boundary and release-chain regression checks."""
import ast
import hashlib
import io
import os
from pathlib import Path
import re
import tempfile
import types
import unittest
from unittest.mock import Mock

import gen2_build_dashboard_preflight_draft as draft

BASE = Path(os.environ['GEN2_RC72_SOURCE'])
SOURCE = BASE.read_bytes()
TREE = ast.parse(SOURCE)

def last_function(name):
    return [x for x in TREE.body if isinstance(x, ast.FunctionDef) and x.name == name][-1]

def load_functions(names, namespace):
    nodes = [last_function(name) for name in names]
    exec(compile(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])), '<rc72>', 'exec'), namespace)
    return namespace

class SourceProofTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ns = {'Path': Path, 'hashlib': hashlib}
        for name in ('M68_BASE', 'M69_BASE', 'M70_BASE', 'M71_BASE', 'M72_BASE'):
            matches = [x for x in TREE.body if isinstance(x, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in x.targets)]
            cls.ns[name] = ast.literal_eval(matches[-1].value)
        load_functions(('m68_restore_rc67','m69_restore_rc68','m70_restore_rc69','m71_restore_rc70','m72_restore_rc71','m67_base_proof'), cls.ns)

    def test_exact_rc72_passes_but_draft_fails_closed(self):
        self.assertTrue(self.ns['m67_base_proof'](BASE))
        with tempfile.TemporaryDirectory() as folder:
            candidate = Path(folder)/'candidate.py'
            candidate.write_bytes(draft.build(SOURCE, Path(__file__).parent))
            with self.assertRaises(ValueError): self.ns['m67_base_proof'](candidate)

    def test_tampered_rc72_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            candidate = Path(folder)/'candidate.py'
            candidate.write_bytes(SOURCE.replace(b'BEGIN RC72 ROLLOVER ADMISSION ONLY', b'BEGIN RC72 ALTERED ADMISSION ONLY', 1))
            with self.assertRaises(ValueError): self.ns['m67_base_proof'](candidate)

class UpdaterTests(unittest.TestCase):
    def setUp(self):
        self.ns = load_functions(('updater_info',), {'re': re})
        self.token = 'A'*43
        self.release = 'a'*64
        self.commit = 'b'*40

    def page(self, release=None, commit=None, token=None):
        token = self.token if token is None else token
        html = f'<form action="/stage"><input type="hidden" name="token" value="{token}"></form>'
        if release is not None:
            html += f'<form action="/activate"><input type="hidden" name="token" value="{token}"><input type="hidden" name="release" value="{release}"><input type="hidden" name="commit" value="{commit}"></form>'
        return html

    def test_fixed_stage_and_activate_fields(self):
        token, action, _ = self.ns['updater_info'](self.page(self.release,self.commit))
        self.assertEqual(token,self.token)
        self.assertEqual(action,{'token':self.token,'release':self.release,'commit':self.commit})
        self.assertEqual(self.ns['updater_info'](self.page())[1],{})

    def test_rejects_bad_token_and_changed_field_format(self):
        for page in (self.page(token='bad'),self.page('z'*64,self.commit),self.page(self.release,'b'*39)):
            with self.subTest(page=page), self.assertRaises(ValueError): self.ns['updater_info'](page)

    def test_local_only_fixed_updater_actions(self):
        calls=[]
        class HTTP:
            def __init__(self, host, port, timeout): calls.append(('connect',host,port,timeout))
            def request(self,method,path,**kwargs): calls.append(('request',method,path,kwargs))
            def getresponse(self): return types.SimpleNamespace(status=200,read=lambda n:b'ok')
            def close(self): pass
        ns=load_functions(('updater_request',),{})
        from unittest.mock import patch
        with patch('http.client.HTTPConnection',HTTP):
            self.assertEqual(ns['updater_request']('/stage',{'token':self.token}),'ok')
            self.assertEqual(calls[0][:3],('connect','127.0.0.1',8767))
            self.assertEqual(calls[1][1:3],('POST','/stage'))
            self.assertEqual(calls[1][3]['headers']['Origin'],'http://127.0.0.1:8767')
            for args in (('/arbitrary',{}),('/stage',None),('/',{})):
                with self.assertRaises(ValueError): ns['updater_request'](*args)

    def test_activation_requires_token_origin_and_staged_candidate(self):
        from email.message import Message
        from urllib.parse import urlencode
        sent, upstream = [], []
        token, release, commit = self.token, self.release, self.commit
        class Handler:
            def __init__(self, origin='http://mac', supplied=token, chosen=release):
                self.headers = Message()
                self.headers['Origin'] = origin
                self.headers['Content-Type'] = 'application/x-www-form-urlencoded'
                body = urlencode({'token': supplied, 'release': chosen, 'commit': commit}).encode()
                self.headers['Content-Length'] = str(len(body))
                self.rfile = io.BytesIO(body)
                self.connection = types.SimpleNamespace(settimeout=lambda value: None)
                self.server = types.SimpleNamespace(management_token=token, store=types.SimpleNamespace(
                    root=Path('/unused'), ai_management=types.SimpleNamespace(lock=lambda: os.open(os.devnull, os.O_RDONLY))))
            def send_response(self, status): sent.append(('response',status))
            def send_header(self, name, value): pass
            def end_headers(self): pass
        def exact(h, name, value): return h.headers.get_all(name, []) == [value]
        web = types.SimpleNamespace(exact_header=exact, send=lambda h, body, status: sent.append(('error',status)),
                                    m=types.SimpleNamespace(check_protection=lambda root: None))
        def request(path='/',fields=None):
            upstream.append((path,fields))
            return 'page'
        ns = {'management_web':web,'ai_admin':lambda h:True,'admin_origin':lambda h:'http://mac',
              'updater_info':lambda page:(token,{'token':token,'release':release,'commit':commit},''),
              'updater_request':request, 'os':os, 're':re, 'secrets':__import__('secrets')}
        load_functions(('lan_updates_post',), ns)
        handler = ns['lan_updates_post']
        for kwargs, expected in (({'origin':'http://evil'},403),({'supplied':'B'*43},409),({'chosen':'c'*64},409)):
            sent.clear(); upstream.clear()
            self.assertTrue(handler(Handler(**kwargs),'/software-updates/activate'))
            self.assertIn(('error',expected),sent)
            self.assertFalse(any(path=='/activate' for path,_ in upstream))
        sent.clear(); upstream.clear()
        self.assertTrue(handler(Handler(),'/software-updates/activate'))
        self.assertIn(('response',303),sent)
        self.assertEqual(upstream[-1],('/activate',{'token':token,'release':release,'commit':commit}))

if __name__ == '__main__': unittest.main()
