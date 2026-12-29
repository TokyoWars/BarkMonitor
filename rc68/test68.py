import copy, hashlib, json, pathlib, unittest, time
from audit68 import audit68
from readback68 import m68_validate,m68_readback
from build68 import change_version,restore,START,END,RC67
class Inventory:
    def verified(self,r):
        if r.get('unavailable'):raise OSError('private location')
        return r['bytes']
def item(b,**kwargs):
    return dict(sha256=hashlib.sha256(b).hexdigest(),start=1,end=2,source='test',bytes=b,**kwargs)
def snapshot():
    return dict(catalog={'private-id':item(b'a'),'bad':dict(item(b'b'),sha256='0'*64),'missing':item(b'c',unavailable=True)},snapshot={'review':'private'},pool={},direct={},groups={'private-id':1,'bad':2,'missing':3},protected={1},inventory=Inventory())
class Adapter:
    def __init__(self,a,b):self.a=iter([a,b])
    def audit(self,*args):return {},next(self.a)
def run(a,b):return audit68(Adapter(a,b),None,None,None,lambda:None,100,lambda:{'clock_discontinuities':0})
class Tests(unittest.TestCase):
    def test_partition(self):
        a=snapshot();r=m68_validate(run(a,a))
        self.assertEqual((r['matched'],r['mismatch'],r['unavailable'],r['held_records']),(1,1,1,1))
        self.assertTrue(r['metadata_stable']);self.assertFalse(r['production_ready'])
        self.assertNotIn('private',json.dumps(r));self.assertNotIn('sha256',json.dumps(r))
    def test_changed(self):
        a=snapshot();b=copy.deepcopy(a);b['catalog']['private-id']['end']=3
        r=m68_validate(run(a,b));self.assertEqual(r['changed'],1);self.assertFalse(r['metadata_stable'])
    def test_label_change(self):
        a=snapshot();b=copy.deepcopy(a);b['snapshot']['review']='updated'
        self.assertFalse(run(a,b)['metadata_stable'])
    def test_unknown_clock(self):
        a=snapshot();r=run(a,a);self.assertEqual(r['current_clock_discontinuities'],0);self.assertFalse(r['clock_mapping_verified'])
    def test_fail_closed(self):
        a=snapshot();r=run(a,a)
        for field,value in [('production_ready',True),('matched',20),('private_id','private')]:
            with self.assertRaises(ValueError):m68_validate(dict(r,**{field:value}))
    def test_readback(self):
        a=snapshot();r=run(a,a)
        def reader(root,name,limit):
            if 'status' in name:return json.dumps({'schema':1,'state':'completed','updated_epoch':int(time.time())})
            return json.dumps(r)
        self.assertEqual(m68_readback(pathlib.Path('/unused'),reader)['latest_successful_report'],r)
        r['extra']='private'
        self.assertIsNone(m68_readback(pathlib.Path('/unused'),reader)['latest_successful_report'])
        self.assertEqual(m68_readback(pathlib.Path('/unused'),reader)['state'],'unavailable')
    def test_interrupted(self):
        a=snapshot();r=run(a,a)
        def reader(root,name,limit):
            if 'status' in name:return json.dumps({'schema':1,'state':'running','updated_epoch':int(time.time())-1900})
            return json.dumps(r)
        self.assertEqual(m68_readback(pathlib.Path('/unused'),reader)['state'],'interrupted')
    def test_version_restore(self):
        a=b"DASHBOARD_VERSION='2.2.0-rc67'\nint(version[1])>67"+RC67+b"old literal DASHBOARD_VERSION='2.2.0-rc67'\n"
        self.assertEqual(restore(change_version(a)+START+b'new code'+END),a)
if __name__=='__main__':unittest.main()
