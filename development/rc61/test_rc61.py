import ast
import copy
import datetime as dt
import hashlib
import json
import pathlib
import re
import subprocess
import unittest
from html.parser import HTMLParser

HERE=pathlib.Path(__file__).resolve().parent
SOURCE=HERE/"dashboard-rc61-draft.py"
BASE=HERE.parent/"rc59-inspection/dashboard-rc60.py"
tree=ast.parse(SOURCE.read_text(encoding="utf-8"))
base_tree=ast.parse(BASE.read_text(encoding="utf-8"))
fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="playback_counts61")
ns={"json":json,"dt":dt}
exec(compile(ast.Module(body=[fn],type_ignores=[]),"<availability61>","exec"),ns)
counts=ns["playback_counts61"]

class Options(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active=False
        self.options=[]
    def handle_starttag(self,tag,attrs):
        p=dict(attrs)
        if tag=="select" and p.get("id")=="dvMode":self.active=True
        if self.active and tag=="option":self.options.append(p)
    def handle_endtag(self,tag):
        if self.active and tag=="select":self.active=False

class Availability(unittest.TestCase):
    def setUp(self):
        self.groups={k:dict.fromkeys("TONU",0) for k in ("weak51","other49")}
        self.job={"operation":"rc36_archive","state":"completed","finished":"2026-12-27T08:43:09+00:00"}
        self.archive={"current":True,"report":{"finished":self.job["finished"]}}
        self.stats={"screen41":{"reviews":"reviews-digest"},"review51":copy.deepcopy(self.groups),"other49":{
            "dashboard":"dashboard-digest","playable":0,"limit":12,"checked":"2026-12-27T08:43:34+00:00",
            "focus51":{"playable":9,"limit":40,"checked":"2026-12-27T08:43:34+00:00"},
            "private": ["do not expose"]
        }}
    def run_counts(self):
        self.job["message"]="RC37 "+json.dumps(self.stats)
        return counts(self.archive,self.job,"reviews-digest","dashboard-digest",self.groups)
    def test_counts(self):
        x=self.run_counts()
        self.assertEqual(x["state"],"last_checked")
        self.assertEqual(x["focus37"]["playable"],9)
        self.assertEqual(x["other49"]["playable"],0)
        self.assertNotIn("private",str(x))
        self.assertEqual(set(x),{"state","focus37","other49"})
    def test_reviews_changed(self):
        self.stats["other49"]["reviews_changed"]=True
        self.assertEqual(self.run_counts(),{"state":"unavailable"})
    def test_whole_review_change(self):
        self.stats["screen41"]["reviews"]="old"
        self.assertEqual(self.run_counts(),{"state":"unavailable"})
    def test_excerpt_review_change(self):
        self.groups["weak51"]["N"]=9
        self.assertEqual(self.run_counts(),{"state":"unavailable"})
    def test_dashboard_mismatch(self):
        self.stats["other49"]["dashboard"]="old"
        self.assertEqual(self.run_counts(),{"state":"unavailable"})
    def test_archive_mismatch(self):
        self.archive["current"]=False
        self.assertEqual(self.run_counts(),{"state":"unavailable"})
    def test_job_failed(self):
        self.job["state"]="failed"
        self.assertEqual(self.run_counts(),{"state":"unavailable"})
    def test_job_replay_mismatch(self):
        self.job["finished"]="different"
        self.assertEqual(self.run_counts(),{"state":"unavailable"})
    def test_unavailable_probe_preserves_valid_other(self):
        self.stats["other49"]["focus51"]={"error":"Unavailable"}
        x=self.run_counts()
        self.assertNotIn("focus37",x);self.assertEqual(x["other49"]["playable"],0)
    def test_reject_invalid_count(self):
        self.stats["other49"]["playable"]=True
        x=self.run_counts()
        self.assertNotIn("other49",x);self.assertIn("focus37",x)
    def test_reject_over_limit(self):
        self.stats["other49"]["focus51"]["playable"]=41
        self.assertNotIn("focus37",self.run_counts())
    def test_reject_time_without_timezone(self):
        self.stats["other49"]["checked"]="2026-12-27T08:43:34"
        self.assertNotIn("other49",self.run_counts())

class Source(unittest.TestCase):
    def test_menu(self):
        txt=SOURCE.read_text(encoding="utf-8")
        p=Options()
        s=re.search(r'<select id="dvMode">.*?</select>',txt).group()
        p.feed(s)
        self.assertEqual([a["value"] for a in p.options],["blind41","focus37","other49"])
        self.assertEqual([a["value"] for a in p.options if "selected" in a],["blind41"])
        self.assertIn('id="dvAdvanced61" aria-expanded="false"',txt)
        self.assertIn('mode=$'+'{encodeURIComponent(requestedMode61)}',txt)
    def test_all_legacy_routes(self):
        txt=SOURCE.read_text(encoding="utf-8")
        old=BASE.read_text(encoding="utf-8")
        expected=set(re.findall(r'<option value="([^"]+)"',re.search(r'<select id="dvMode">.*?</select>',old).group()))
        opts=json.loads(re.search(r'const primary61=(\[.*?\]),advanced61=',txt).group(1))
        advanced=json.loads(re.search(r',advanced61=(\[.*?\]),names61=',txt).group(1))
        actual=set(opts)|{k for k,_ in advanced}
        self.assertEqual(actual,expected)
        self.assertEqual(len(actual),14)
    def test_critical_functions_and_classes(self):
        def f(t):
            return {n.name:ast.dump(n,include_attributes=False) for n in t.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef))}
        b,n=f(base_tree),f(tree)
        self.assertEqual(set(n)-set(b),{"playback_counts61"})
        self.assertEqual({k for k in b if b[k]!=n[k]},{"status53","release41"})
    def test_model_code_blobs_unchanged(self):
        def c(t):
            return {n.targets[0].id:ast.dump(n.value,include_attributes=False)
                    for n in ast.walk(t) if isinstance(n,ast.Assign) and len(n.targets)==1 and isinstance(n.targets[0],ast.Name) and n.targets[0].id.endswith(("_CODE","_APPEND"))}
        self.assertEqual(c(base_tree),c(tree))
    def test_python_compile(self):
        compile(SOURCE.read_bytes(),str(SOURCE),"exec")
    def test_js_syntax(self):
        strings=[n.value for n in ast.walk(tree) if isinstance(n,ast.Constant) and isinstance(n.value,str) and 'const primary61=' in n.value]
        self.assertEqual(len(strings),1)
        scripts=re.findall(r'<script[^>]*>(.*?)</script>',strings[0],re.S)
        self.assertTrue(scripts)
        for i,script in enumerate(scripts):
            p=HERE/f"rc61-script-{i}.js"
            p.write_text(script,encoding="utf-8")
            r=subprocess.run(["node","--check",str(p)],capture_output=True,text=True)
            self.assertEqual(r.returncode,0,r.stderr)

if __name__=="__main__":
    unittest.main(verbosity=2)

