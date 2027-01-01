"""Execute exact uploaded updater's activation function against a fake Mac."""
import ast
import hashlib
import os
from pathlib import Path
import types
import unittest

UPDATER=Path(os.environ['BARKMONITOR_UPDATER_SOURCE'])
EXPECTED='b6a4887c8d7dc73c6213f1d6a227a0aec17818438bd2d06b8679fdbe3ab1979d'

class UpdaterActivationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source=UPDATER.read_bytes()
        if hashlib.sha256(source).hexdigest()!=EXPECTED:raise ValueError('installed updater source mismatch')
        tree=ast.parse(source)
        cls.node=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='activate')

    def setUp(self):
        self.log=[];self.selected='old';self.previous='old';self.target_failure=False;self.restore_failure=False
        self.old={'hash':'old','verified':True,'manifest':{'version':'2.2.0-rc72'}}
        self.target={'hash':'new','verified':True,'manifest':{'version':'2.2.0-rc73'}}
        self.release=types.SimpleNamespace(status=self.status,verify_backup=lambda p:self.log.append('backup'),
            propose=self.propose,decide=self.decide,m=types.SimpleNamespace(ROOT='/evidence',check_protection=lambda p:self.log.append('hold')))
        self.ns={'time':types.SimpleNamespace(time=lambda:100),'release':self.release,'PLIST':types.SimpleNamespace(is_file=lambda:True,is_symlink=lambda:False),
            'loaded':lambda:True,'healthy':self.healthy,'stop':lambda:self.log.append('stop'),'start':lambda:self.log.append('start'),'BACKUP':'/backup'}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[self.node],type_ignores=[])),'<actual-updater-activate>','exec'),self.ns)
        self.candidate={'expires':200,'before':'old','target':self.target}
    def status(self):return {'selected_for_next_start':self.selected,'previous':self.previous,'releases':[self.old,self.target]}
    def propose(self,action,*args):self.log.append('propose:'+action);return {'id':action,'digest':'d'}
    def decide(self,ident,digest,approved,*args):
        self.log.append('decide:'+ident)
        self.selected='new' if ident=='activate' else 'old'
    def healthy(self,version):
        self.log.append('healthy:'+version)
        if (version.endswith('rc73') and self.target_failure) or (version.endswith('rc72') and self.restore_failure and self.selected=='old' and 'decide:rollback' in self.log):
            raise RuntimeError('health failure')
    def test_success_selects_starts_and_checks_target(self):
        result=self.ns['activate'](self.candidate)
        self.assertIn('Installed and checked',result);self.assertEqual(self.selected,'new')
        self.assertEqual(self.log,['healthy:2.2.0-rc72','backup','hold','propose:activate','stop','decide:activate','start','healthy:2.2.0-rc73'])
    def test_target_failure_rolls_back_and_checks_previous(self):
        self.target_failure=True
        with self.assertRaisesRegex(RuntimeError,'previous dashboard restored'):self.ns['activate'](self.candidate)
        self.assertEqual(self.selected,'old')
        self.assertEqual(self.log[-5:],['stop','propose:rollback','decide:rollback','start','healthy:2.2.0-rc72'])
    def test_failed_recovery_reports_attention(self):
        self.target_failure=True;self.restore_failure=True
        with self.assertRaisesRegex(RuntimeError,'recovery needs attention'):self.ns['activate'](self.candidate)
    def test_changed_selected_version_stops_before_stop(self):
        self.selected='different'
        with self.assertRaisesRegex(ValueError,'changed'):self.ns['activate'](self.candidate)
        self.assertNotIn('stop',self.log)
    def test_expired_candidate_stops_before_stop(self):
        self.candidate['expires']=99
        with self.assertRaisesRegex(ValueError,'expired'):self.ns['activate'](self.candidate)
        self.assertNotIn('stop',self.log)

if __name__=='__main__':unittest.main()
