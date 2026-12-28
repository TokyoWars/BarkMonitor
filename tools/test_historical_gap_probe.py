"""Synthetic tests; no actual Mac archive, individual recording or audio."""
import errno, hashlib, json, unittest
from pathlib import Path
from unittest.mock import patch
import historical_gap_probe as p

class HistoricalGapTests(unittest.TestCase):
    def test_precise_errors_and_fixed_inputs(self):
        for error,status in [(FileNotFoundError(),'missing_at_expected_path'),(PermissionError(),'access_denied'),(ValueError(),'unsafe_or_oversized'),(OSError(errno.ELOOP,'private path'),'unsafe_path'),(OSError(errno.EIO,'private path'),'io_error')]:
            seen=[]
            def reader(root,name,limit):
                seen.append((root,name,limit));raise error
            r=p.probe_imports(reader,Path('archive'),{},{});self.assertEqual([v['status'] for v in r.values()],[status,status]);self.assertEqual(seen,[(Path('archive'),n,p.MAX_IMPORT) for _,n,_ in p.IMPORTS]);self.assertNotIn('private path',str(r))
    def test_verified_pinned_batch_and_comparison(self):
        row={'id':'fixture','sha256':'a'*64,'label':'T'};raw=json.dumps({'schema':'barkprint-listening-validation-v1','reviews':[row]}).encode()
        entries=tuple((k,n,hashlib.sha256(raw).hexdigest()) for k,n,_ in p.IMPORTS)
        with patch.object(p,'IMPORTS',entries):
            r=p.probe_imports(lambda *_:raw,Path('archive'),{'fixture|'+'a'*64:{'label':'N'}},{'fixture|'+'a'*64:[{'label':'T'}]})
        self.assertEqual(r['batch_1'],{'status':'verified','counts':{'rows':1,'changed_current':1,'historical_match':1}});self.assertNotIn('fixture',str(r))
        self.assertEqual(p.probe_imports(lambda *_:raw,Path('archive'),{}, {})['batch_1']['status'],'hash_mismatch')
    def test_invalid_pinned_schema(self):
        raw=b'{}';entries=tuple((k,n,hashlib.sha256(raw).hexdigest()) for k,n,_ in p.IMPORTS)
        with patch.object(p,'IMPORTS',entries):self.assertEqual(p.probe_imports(lambda *_:raw,Path('archive'),{}, {})['batch_1']['status'],'invalid_schema')
    def test_whole_only_long_and_window_scope(self):
        session='00000000-0000-0000-0000-000000000001';names=[f'bark-00000000-0000-0000-0000-00000000000{i}.wav' for i in range(1,5)]
        legacy=[{'session':session,'name':n,'status':'confirmed'} for n in names];windows={str(i):{'session':session,'name':n} for i,n in enumerate(names[:3])}
        closed={session+'/'+n:{'id':session+'/'+n,'closed_verified':True,'start':0,'end':601,'sha256':'a'*64} for n in names}
        r=p.unmatched_legacy(legacy,windows,{},closed);self.assertEqual(r,{'unmatched':4,'long_with_sample_windows':3,'long_confirmed_without_sample_windows':1})
        cat={session+'/'+n:{} for n in names[:3]};self.assertEqual(p.unmatched_legacy(legacy,windows,cat,closed),{'unmatched':1,'long_confirmed_without_sample_windows':1})
        self.assertEqual(p.unmatched_legacy(legacy,windows,cat,{}),{'unmatched':1,'closed_metadata_unverified':1})
        self.assertNotIn(session,str(r))

if __name__=='__main__':unittest.main()
