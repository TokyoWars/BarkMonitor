import copy,unittest
from gen2_ci_run_identity import check_run

class CIIdentityTests(unittest.TestCase):
    def setUp(self):
        self.commit='a'*40
        self.run={'id':123,'workflow_id':456,'head_sha':self.commit,'head_branch':'dashboard-releases',
                  'event':'push','status':'completed','conclusion':'success','repository':{'full_name':'TokyoWars/BarkMonitor'}}
        self.params={'expected_commit':self.commit,'expected_workflow_id':456,'expected_repository':'TokyoWars/BarkMonitor','expected_branch':'dashboard-releases'}
    def test_exact_run(self):self.assertEqual(check_run(self.run,**self.params)['run_id'],123)
    def test_mismatched_fields(self):
        for key,value in (('id',True),('workflow_id',457),('head_sha','b'*40),('head_branch','feature'),
                          ('event','pull_request'),('status','in_progress'),('conclusion','failure'),
                          ('repository',{'full_name':'other/repo'})):
            run=copy.deepcopy(self.run);run[key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):check_run(run,**self.params)
    def test_bad_expected_commit(self):
        self.params['expected_commit']='branch'
        with self.assertRaises(ValueError):check_run(self.run,**self.params)
if __name__=='__main__':unittest.main()
