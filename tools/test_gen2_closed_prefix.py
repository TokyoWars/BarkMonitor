import copy,unittest
from gen2_closed_prefix import *
def row(i,ident=None,verified=True):
    return dict(sequence=i,record_id=ident or f'rec-{i}',raw_sha256='a'*64,metadata_sha256='b'*64,closed=True,raw_sha_verified=verified)
class Tests(unittest.TestCase):
    def setUp(self):
        self.keys=frozenset({'original','live'});self.stores=frozenset({'whole','holdouts'})
        a=[row(1,'orig-1'),row(2,'orig-2')];b=[row(1,'live-1')]
        self.f={k:dict(highwater=len(rows),stream_identity_sha256=ident,prefix_sha256=digest(rows),fence_verified=True) for k,rows,ident in [('original',a,'c'*64),('live',b,'d'*64)]}
        self.a=dict(streams={k:dict(stream_identity_sha256=self.f[k]['stream_identity_sha256'],prefix_complete=True,ordered_append_only_verified=True,source_verified=True,rows=rows) for k,rows in [('original',a),('live',b)]},stores={'whole':'e'*64,'holdouts':'f'*64},open_spans_complete=True,open_spans_sha256='1'*64)
        self.b=copy.deepcopy(self.a);self.b['streams']['live']['rows']+=[row(2,'live-2',False),row(3,'live-3',False)]
    def observe(self):return observe(self.f,self.a,self.b,self.keys,self.stores)
    def test_two_post_fence_additions_do_not_certify_unchanged_prefix_without_real_collector(self):
        x=self.observe();self.assertTrue(x['prefix_checks_pass']);self.assertEqual(x['prefix_records'],3);self.assertEqual(x['post_fence_added'],2);self.assertFalse(x['inventory_fence_verified']);self.assertFalse(x['cutover_authorized'])
    def test_actual_fence_not_verified(self):
        self.f['live']['fence_verified']=False;self.assertFalse(self.observe()['prefix_checks_pass'])
    def test_late_change_to_first_prefix(self):
        self.b['streams']['live']['rows'][0]['raw_sha256']='9'*64;self.assertFalse(self.observe()['prefix_checks_pass'])
    def test_deleted_prefix_row(self):
        self.b['streams']['original']['rows'].pop();self.assertFalse(self.observe()['prefix_checks_pass'])
    def test_prefix_hash_not_verified(self):
        self.b['streams']['live']['rows'][0]['raw_sha_verified']=False;self.assertFalse(self.observe()['prefix_checks_pass'])
    def test_live_dir_sort_without_order_attestation_rejects(self):
        self.b['streams']['live']['ordered_append_only_verified']=False;self.assertFalse(self.observe()['prefix_checks_pass'])
    def test_missing_stream_rejects(self):
        del self.b['streams']['live'];self.assertFalse(self.observe()['prefix_checks_pass'])
    def test_store_revision_change_rejects(self):
        self.b['stores']['whole']='9'*64;self.assertFalse(self.observe()['prefix_checks_pass'])
    def test_open_span_change_rejects(self):
        self.b['open_spans_sha256']='9'*64;self.assertFalse(self.observe()['prefix_checks_pass'])
    def test_duplicate_identity_across_streams_rejects(self):
        self.b['streams']['live']['rows'][1]['record_id']='orig-1';self.assertFalse(self.observe()['prefix_checks_pass'])
    def test_sequence_gap_rejects(self):
        self.b['streams']['live']['rows'][2]['sequence']=4;self.assertFalse(self.observe()['prefix_checks_pass'])
    def test_post_fence_tail_rewrite_rejects(self):
        self.a['streams']['live']['rows'].append(row(2,'live-2',False));self.b['streams']['live']['rows'][1]['metadata_sha256']='9'*64
        self.assertFalse(self.observe()['prefix_checks_pass'])
if __name__=='__main__':unittest.main()
