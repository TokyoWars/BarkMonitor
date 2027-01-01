"""Exact installed release manager and updater in an isolated fake Mac.

Real SQLite, ZIP, manifest, file I/O and release selection; mocked health,
protection and service control. Does not exercise macOS or production files.
"""
import ast
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch
import zipfile
import gen2_build_rc73_candidate as builder

MANAGER=Path(os.environ['BARKMONITOR_RELEASE_SOURCE'])
UPDATER=Path(os.environ['BARKMONITOR_UPDATER_SOURCE'])
BASE=Path(os.environ['GEN2_RC72_SOURCE'])
def digest(b):return hashlib.sha256(b).hexdigest()

class IsolatedRealManagerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        manager=MANAGER.read_bytes();updater=UPDATER.read_bytes()
        assert digest(manager)=='4ddc52f958a96d20e1c70013f8efecff2bf157e928ba719678ec21e6348381bf'
        assert digest(updater)=='b6a4887c8d7dc73c6213f1d6a227a0aec17818438bd2d06b8679fdbe3ab1979d'
        cls.base=BASE.read_bytes();cls.candidate=builder.build(cls.base,Path(__file__).parent)
        cls.activate=next(n for n in ast.parse(updater).body if isinstance(n,ast.FunctionDef) and n.name=='activate')
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        def private_dir(p):p.mkdir(mode=0o700,exist_ok=True);return p
        def canonical(x):return json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=True)
        management=types.ModuleType('management');management.ROOT=self.root/'evidence';management.private_dir=private_dir
        management.canonical=canonical;management.digest=lambda x:digest(canonical(x).encode());management.check_protection=lambda root:None
        backup=types.ModuleType('backup')
        with patch.dict(sys.modules,{'management':management,'backup':backup}):
            spec=importlib.util.spec_from_file_location('isolated_release_manager',MANAGER)
            self.release=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.release)
        self.release.APP=self.root
        for name in self.release.DEPS:(self.root/name).write_bytes(('fixed '+name).encode())
        deps=self.release.deps()
        self.old={'format':1,'component':'dashboard','version':'2.2.0-rc72','sha256':digest(self.base),'dependencies':deps}
        self.new={'format':1,'component':'dashboard','version':'2.2.0-rc73','sha256':digest(self.candidate),'dependencies':deps}
        with self.release.db() as c:
            oldid=self.release.add(c,self.old,self.base)
            c.execute('INSERT INTO active VALUES(1,?,NULL)',(oldid,))
        self.oldid=oldid
        archive=io.BytesIO()
        with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
            z.writestr('manifest.json',json.dumps(self.new));z.writestr('dashboard.py',self.candidate)
        archive_path=self.root/'candidate.zip';archive_path.write_bytes(archive.getvalue())
        self.target=self.release.stage(archive_path,digest(archive.getvalue()))
        # Isolate host-dependent concerns. Real decide/staging/database remain.
        self.release.ensure_offline=lambda:None
        self.release.verify_backup=lambda path:{'name':'isolated backup'}
        self.events=[];self.fail_target=False
        def healthy(version):
            self.events.append('healthy:'+version)
            if self.fail_target and version=='2.2.0-rc73':raise RuntimeError('simulated target failure')
        ns={'time':time,'release':self.release,'PLIST':types.SimpleNamespace(is_file=lambda:True,is_symlink=lambda:False),
            'loaded':lambda:True,'healthy':healthy,'stop':lambda:self.events.append('stop'),
            'start':lambda:self.events.append('start'),'BACKUP':'/fake'}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[self.activate],type_ignores=[])),'<installed-updater>','exec'),ns)
        self.activate_fn=ns['activate'];self.candidate_record={'expires':time.time()+100,'before':oldid,'target':self.target}
    def test_stage_select_and_verify_exact_database_payload(self):
        result=self.activate_fn(self.candidate_record)
        self.assertIn('Installed and checked',result)
        st=self.release.status();self.assertEqual(st['selected_for_next_start'],self.target['hash']);self.assertEqual(st['previous'],self.oldid)
        self.assertEqual(self.release.regular(self.release.payload_path(self.target['hash'])),self.candidate)
    def test_real_manager_rolls_back_to_exact_prior_after_health_failure(self):
        self.fail_target=True
        with self.assertRaisesRegex(RuntimeError,'previous dashboard restored'):self.activate_fn(self.candidate_record)
        st=self.release.status();self.assertEqual(st['selected_for_next_start'],self.oldid)
        self.assertEqual(self.release.regular(self.release.payload_path(self.oldid)),self.base)
        self.assertEqual(self.events[-1],'healthy:2.2.0-rc72')
    def test_reject_bad_manifest_hash_before_any_selection(self):
        bad=dict(self.new,sha256='a'*64)
        with self.assertRaises(ValueError):self.release.manifest_check(bad,self.candidate)
        self.assertEqual(self.release.status()['selected_for_next_start'],self.oldid)

if __name__=='__main__':unittest.main()
