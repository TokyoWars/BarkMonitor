import copy,hashlib,unittest
from gen2_signer_policy import check
class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.c='a'*40;self.workflow=b'trusted workflow';self.sha=hashlib.sha256(self.workflow).hexdigest()
        run={'id':111,'workflow_id':222,'run_attempt':1,'head_sha':self.c,'head_branch':'dashboard-releases','event':'push','status':'completed','conclusion':'success','repository':{'full_name':'TokyoWars/BarkMonitor'}}
        jobs=[{'name':'release-tests','run_id':111,'run_attempt':1,'head_sha':self.c,'status':'completed','conclusion':'success'}]
        self.args=dict(run=run,jobs=jobs,workflow_bytes=self.workflow,commit=self.c,workflow_id=222,workflow_sha256=self.sha,required_jobs=('release-tests',))
    def test_exact_trusted_policy(self):self.assertTrue(check(**self.args)['policy_verified'])
    def test_changed_workflow_and_missing_jobs_rejected(self):
        for field,value in (('workflow_bytes',b'other'),('jobs',[]),('required_jobs',()),('workflow_sha256','bad')):
            a=dict(self.args,**{field:value})
            with self.subTest(field=field),self.assertRaises(ValueError):check(**a)
    def test_bad_or_ambiguous_job_rejected(self):
        for key,val in (('run_id',112),('run_attempt',2),('head_sha','b'*40),('status','in_progress'),('conclusion','failure')):
            a=copy.deepcopy(self.args);a['jobs'][0][key]=val
            with self.subTest(key=key),self.assertRaises(ValueError):check(**a)
        a=copy.deepcopy(self.args);a['jobs'].append(dict(a['jobs'][0]))
        with self.assertRaises(ValueError):check(**a)
if __name__=='__main__':unittest.main()
