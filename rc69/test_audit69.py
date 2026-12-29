import hashlib, json, unittest
from audit69 import audit69
from worker69 import observe
class Inventory:
    def verified(self,r):
        if r.get('unavailable'):raise OSError('private location')
        return r['bytes']
def row(b,**kwargs):return dict(sha256=hashlib.sha256(b).hexdigest(),start=1,end=2,source='fixture',bytes=b,**kwargs)
def snap():return dict(catalog={'private-id':row(b'a'),'bad':dict(row(b'b'),sha256='0'*64),'missing':row(b'c',unavailable=True)},snapshot={'review':'private'},pool={},direct={},groups={'private-id':1,'bad':2,'missing':3},protected={1},inventory=Inventory())
class Adapter:
    def __init__(self,a,b):self.rows=iter([a,b])
    def audit(self,*args):return {},next(self.rows)
class Tests(unittest.TestCase):
    def test_actual_instrumented_algorithm_through_worker(self):
        a=snap();b=snap();status=[];reports=[]
        def run(progress,guard):return audit69(Adapter(a,b),None,None,None,guard,100,lambda:{'clock_discontinuities':0},progress)
        self.assertTrue(observe(authorized=lambda:True,guard=lambda:None,audit=run,write_status=status.append,write_report=reports.append,now=lambda:100))
        r=reports[0];self.assertEqual((r['matched'],r['mismatch'],r['unavailable'],r['held_records']),(1,1,1,1));self.assertEqual(status[-1]['state'],'completed');self.assertNotIn('private',json.dumps(reports));self.assertFalse(r['inventory_fence_verified'])
    def test_catalog_second_failure_classified(self):
        a=snap();status=[];reports=[]
        def run(progress,guard):return audit69(Adapter(a,None),None,None,None,guard,100,lambda:{},progress)
        self.assertFalse(observe(authorized=lambda:True,guard=lambda:None,audit=run,write_status=status.append,write_report=reports.append,now=lambda:100));self.assertEqual(status[-1]['stage'],'catalog_second');self.assertEqual(status[-1]['failure_code'],'inventory_or_source');self.assertEqual(reports,[])
if __name__=='__main__':unittest.main()
