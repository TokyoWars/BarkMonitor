import hashlib,io,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
import dashboard as d

class FrozenCandidateTests(unittest.TestCase):
    def test_pinned_candidate_survives_new_grouped_training_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp); root=home/'BarkPrint-Development';root.mkdir(mode=0o700)
            c=d.rc24_module();ident=c.CANDIDATE_ID
            folder=root/ident;folder.mkdir(mode=0o700)
            buf=io.BytesIO()
            np.savez_compressed(buf,mu=np.zeros(64),sd=np.ones(64),**{f'{k}_{i}':np.full((2,64),i) for k in ('T','N') for i in range(3)})
            raw=buf.getvalue();sha=hashlib.sha256(raw).hexdigest()
            report={'state':'completed','algorithm':'v05-rc23-groupcv-v1','baseline_sha256':d.SR_MODEL,'candidate_id':ident,'candidate_sha256':sha,'prospective_validation_required':True,'production_ready':False,'official_statistics_changed':False,'identity_validated':False}
            d.atomic_json(folder/'report.json',report)
            (folder/'prototype.npz').write_bytes(raw);(folder/'prototype.npz').chmod(0o600)
            prior=(folder/'report.json').read_bytes()
            latest=root/'rc23-cross-validation-report.json'
            with patch.object(c,'CANDIDATE_SHA',sha):
                for state in ('running','completed','failed'):
                    d.atomic_json(latest,dict(report,state=state,candidate_id='new-candidate',candidate_sha256='f'*64))
                    before=latest.read_bytes()
                    mu,sd,banks=c.load_candidate(d,home)
                    self.assertEqual(mu.shape,(64,));self.assertEqual(len(banks['T']),3)
                    self.assertEqual(latest.read_bytes(),before)
                    self.assertEqual((folder/'report.json').read_bytes(),prior)
                d.atomic_json(folder/'report.json',dict(report,production_ready=True))
                with self.assertRaisesRegex(ValueError,'Exact RC23 candidate'):c.load_candidate(d,home)
                d.atomic_json(folder/'report.json',report)
                (folder/'prototype.npz').write_bytes(raw+b'x')
                with self.assertRaisesRegex(ValueError,'checksum'):c.load_candidate(d,home)

    def test_embedded_comparison_worker_matches_source(self):
        self.assertEqual(d.RC24_WORKER_CODE,(Path(__file__).parent/'compare_worker.py').read_text())
        self.assertEqual(hashlib.sha256(d.RC24_WORKER_CODE.encode()).hexdigest(),d.RC24_WORKER_SHA)

if __name__=='__main__':unittest.main()
