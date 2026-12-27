import ast
import hashlib
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASE = ROOT / "rc59-inspection/dashboard-rc60.py"
OUT = ROOT / "work/dashboard-rc61-draft.py"
EXPECTED = "75d7aa9c4993eeca0702f1a0ce0021f652b9c1368d17358ed9f497534798c13d"
raw = BASE.read_bytes()
assert hashlib.sha256(raw).hexdigest() == EXPECTED
s = raw.decode("utf-8")

def replace(old, new):
    global s
    n = s.count(old)
    assert n == 1, (n, old[:100])
    s = s.replace(old, new)

assert s.count("2.2.0-rc60") == 3
s = s.replace("2.2.0-rc60", "2.2.0-rc61")
replace("int(version[1])>60", "int(version[1])>61")

# Aggregate playback probes only. A last-checked count is not a prediction,
# an exact count for an arbitrary date range, or a new queue/ticket request.
replace("def status53(home):\n    out=rc20_aggregate(home)\n    try:out['saved53']=progress53(quick_store(home))\n    except (OSError,ValueError,TypeError,KeyError,AttributeError):out['saved53']=None\n    return out",
'''def playback_counts61(archive,job,reviews_digest,dashboard_digest,groups):
    unavailable={'state':'unavailable'}
    try:
        if not archive.get('current') or job.get('operation')!='rc36_archive' or job.get('state')!='completed' or not job.get('finished') or job['finished']!=archive['report'].get('finished') or not job.get('message','').startswith('RC37 '):
            return unavailable
        stats=json.loads(job['message'][5:])
        if stats['screen41']['reviews']!=reviews_digest:return unavailable
        p=stats['other49']
        if p.get('dashboard')!=dashboard_digest or p.get('reviews_changed') or groups is None:return unavailable
        for key in ('weak51','other49'):
            if stats['review51'][key]!=groups[key]:return unavailable
        def count(q,limit):
            if not isinstance(q,dict) or q.get('error') or type(q.get('playable')) is not int or not 0<=q['playable']<=limit or q.get('limit')!=limit:return None
            checked=dt.datetime.fromisoformat(q['checked'])
            if checked.tzinfo is None:return None
            return {'playable':q['playable'],'limit':limit,'checked':checked.isoformat()}
        result={'state':'last_checked'}
        for key,q,limit in (('focus37',p.get('focus51'),40),('other49',p,12)):
            value=count(q,limit)
            if value is not None:result[key]=value
        return result if len(result)>1 else unavailable
    except (ValueError,KeyError,TypeError,AttributeError,OverflowError):return unavailable

def status53(home):
    out=rc20_aggregate(home)
    try:out['saved53']=progress53(quick_store(home))
    except (OSError,ValueError,TypeError,KeyError,AttributeError):out['saved53']=None
    try:
        archive=archive_status(home)
        job=json.loads(sr_read(Path(home)/'BarkPrint-Development','browser-training.json',128*1024))
        digest=reviews41(v_labels(Path(home)/'BarkMonitor')['reviews'])
        out['review_availability61']=playback_counts61(archive,job,digest,hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),out['saved53'])
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError):out['review_availability61']={'state':'unavailable'}
    return out''')

# Keep the existing exact backend mode identifiers. Advanced modes are only
# inserted into the select at the user's request, not silently activated.
match = re.search(r'<select id="dvMode">.*?</select></label>', s)
assert match
old_options = re.findall(r'<option value="([^"]+)"(?: selected)?>(.*?)</option>', match.group())
assert len(old_options) == 14 and len(dict(old_options)) == 14
primary = [
    ("blind41", "Validate AI accuracy"),
    ("focus37", "Improve AI"),
    ("other49", "Identify other dogs"),
]
primary_modes = {k for k, _ in primary}
advanced = [(k, v) for k, v in old_options if k not in primary_modes]
replace(match.group(),
        '<select id="dvMode">' +
        ''.join('<option value="' + k + '"' + (' selected' if k == 'blind41' else '') + '>' + v + '</option>' for k, v in primary) +
        '</select></label><button type="button" id="dvAdvanced61" aria-expanded="false" aria-controls="dvMode">Advanced review</button>')

old_help = re.search(r'<p class="tiny">Quick review uses selected historical sounds\..*?Times use this browser.s timezone\.</p>', s)
assert old_help
replace(old_help.group(), '<p id="dvPurpose61" class="small">Independent blind validation. Your answers remain separate from training.</p><p class="tiny" id="dvAvailability61" aria-live="polite">Checking development-review availability.</p><p id="dvBatch61" class="tiny" hidden></p>')

old_init = re.search(r"by\('dvFrom'\)\.value=localInput\(new Date\(2026,11,1\)\);by\('dvMode'\)\.addEventListener\('change',\(\)=>\{.*?by\('dvTo'\)\.value=localInput\(new Date\(\)\);",s,re.S)
assert old_init
# Every mode maps to the same server queue as in RC60.
names = dict(primary + advanced)
desc = {
    "blind41": "Independent blind validation. Classify the whole recording; labels stay out of training. Up to 12 per batch.",
    "focus37": "Development only. Review difficult five-second sounds and detector disagreements. Labels may train the candidate; independent reviews remain protected.",
    "other49": "Development only. Review four-second excerpts to help distinguish the target dog from other dogs.",
    "quick": "Development only. The answer applies to the selected historical excerpt, not the full recording.",
    "recheck37": "Blind second opinion of previously reviewed excerpts. Original classifications remain unchanged.",
    "suggested": "Development only. A No rejects the suggested bark excerpt, not the whole recording.",
    "active_historical": "Development only. Review up to 20 short historical excerpts.",
    "historical": "Development only. Review original historical recordings.",
    "disagreement": "Development only. Review whole recordings where detectors disagree.",
    "priority": "Development only. Review likely bark recordings.",
    "balanced": "Development only. Review a balanced mix of available recording categories.",
    "audit": "Development only. Review random non-reserved audit recordings.",
    "independent": "Independent audit-only validation. Labels stay out of training.",
    "candidate_validation": "Older frozen candidate 0.10. Independent whole-recording evaluation; do not use its results to tune the candidate.",
}
assert set(desc) == set(names)
js = '''
const primary61=__PRIMARY__,advanced61=__ADVANCED__,names61=__NAMES__,descriptions61=__DESC__;
const historical61=['quick','recheck37','focus37','other49','historical','active_historical'];
const mode61=by('dvMode'),toggle61=by('dvAdvanced61');
let selected61='blind41',lastPrimary61='blind41',advancedGroup61=null;
function firstDate61(mode,now=new Date()){
 if(mode==='blind41')return new Date(now.getFullYear(),now.getMonth(),now.getDate());
 return historical61.includes(mode)?new Date(2026,11,1):new Date(1797439317.274628*1000);
}
function choose61(mode,initial=false){
 if(!Object.hasOwn(names61,mode))return false;
 if(!initial&&(busy||undoBusy||dirty.size)){mode61.value=selected61;msg('Finish loading or saving the current batch before changing review purpose.');return false;}
 selected61=mode;mode61.value=mode;
 if(primary61.includes(mode))lastPrimary61=mode;
 by('dvPurpose61').textContent=descriptions61[mode]+' Times use this browser's timezone.';
 by('dvExcerpt53').hidden=true;
 by('dvFrom').value=localInput(firstDate61(mode));
 try{sessionStorage.setItem('review61',mode)}catch{}
 if(!initial){if(items.length)msg('Existing batch retains its original purpose. Load a new batch to use the selected purpose.');refresh();refreshHistory();}
 return true;
}
function advancedReview61(open){
 if(busy||undoBusy||dirty.size){msg('Finish loading or saving the current batch before changing review purpose.');return;}
 if(open&&!advancedGroup61){
  advancedGroup61=node('optgroup');advancedGroup61.label='Advanced review purposes';
  for(const [value,label] of advanced61){const o=node('option',label);o.value=value;advancedGroup61.append(o);}
  mode61.append(advancedGroup61);
 }else if(!open&&advancedGroup61){
  if(!primary61.includes(selected61)&&!choose61(lastPrimary61))return;
  advancedGroup61.remove();advancedGroup61=null;
 }
 toggle61.setAttribute('aria-expanded',String(Boolean(advancedGroup61)));
 toggle61.textContent=advancedGroup61?'Hide advanced review':'Advanced review';
}
function renderAvailability61(data){
 const valid=(x,limit)=>x&&Number.isSafeInteger(x.playable)&&x.playable>=0&&x.playable<=limit&&x.limit===limit&&typeof x.checked==='string'&&Number.isFinite(Date.parse(x.checked));
 const details=[];
 for(const [key,limit] of [['focus37',40],['other49',12]]){
  const x=data?.state==='last_checked'?data[key]:null,option=Array.from(mode61.options).find(o=>o.value===key);
  if(valid(x,limit)){
   if(option)option.textContent=names61[key]+' ('+x.playable+(x.playable===limit?' in batch':' available at last check')+')';
   details.push(names61[key]+': '+x.playable+(x.playable===limit?' verified in batch':' verified available')+' at '+new Date(x.checked).toLocaleString());
  }else if(option)option.textContent=names61[key];
 }
 by('dvAvailability61').textContent=details.length?details.join(' | ')+'. All-date development probes; your selected dates may return fewer. Blind batch availability is checked on load.':'Development availability awaits a verified replay. Blind batch availability is checked on load.';
}
mode61.addEventListener('change',()=>choose61(mode61.value));
toggle61.onclick=()=>advancedReview61(!advancedGroup61);
let initial61='blind41';
try{const last=sessionStorage.getItem('review61');if(primary61.includes(last))initial61=last;}catch{}
choose61(initial61,true);
by('dvTo').value=localInput(new Date());'''
# Use ASCII JS source where practical, preserving exact UTF-8 Python text.
js=js.replace('__PRIMARY__',json.dumps([k for k,_ in primary],ensure_ascii=False)).replace('__ADVANCED__',json.dumps(advanced,ensure_ascii=False)).replace('__NAMES__',json.dumps(names,ensure_ascii=False)).replace('__DESC__',json.dumps(desc,ensure_ascii=False))
replace(old_init.group(),js)
replace("try{const last=sessionStorage.getItem('review53');if(['focus37','other49','quick','active_historical'].includes(last))by('dvMode').value=last;}catch{}\n","")
replace("renderHistory(h,by('dvHistoryBar'),by('dvHistoryText'),by('dvHistoryLabels'));purpose53(h.saved53);",
        "renderHistory(h,by('dvHistoryBar'),by('dvHistoryText'),by('dvHistoryLabels'));purpose53(h.saved53);renderAvailability61(h.review_availability61);")
replace("purpose53(null);historyReady=false;by('dvHistoryText')","purpose53(null);renderAvailability61(null);historyReady=false;by('dvHistoryText')")
replace("if(out.saved53){historySeq++;purpose53(out.saved53);}","if(out.saved53){historySeq++;purpose53(out.saved53);renderAvailability61(null);}")
# Capture the requested purpose at issuance, never re-interpret ticket provenance.
replace("busy=true;for(const id of ['dvLoad','dvReviewedLoad','dvReviewedNext'])by(id).disabled=true;",
        "busy=true;const requestedMode61=selected61;for(const id of ['dvLoad','dvReviewedLoad','dvReviewedNext','dvMode','dvAdvanced61'])by(id).disabled=true;")
replace("mode=${encodeURIComponent(by('dvMode').value)}", "mode=${encodeURIComponent(requestedMode61)}")
replace("reviewOffset=reviewed?out.next_offset:null;draw();", "reviewOffset=reviewed?out.next_offset:null;by('dvBatch61').hidden=!items.length;by('dvBatch61').textContent=reviewed?'Editing saved classifications':'Loaded batch: '+names61[requestedMode61];draw();")
replace("busy=false;by('dvLoad').disabled=['quick','recheck37','focus37','other49','historical','active_historical'].includes(by('dvMode').value)&&!historyReady;",
        "busy=false;by('dvMode').disabled=false;by('dvAdvanced61').disabled=false;by('dvLoad').disabled=historical61.includes(by('dvMode').value)&&!historyReady;")

# Show accurate system names and preserve the separate counts in AI Management.
replace("<h2>Other Dog Review</h2><p style=\"white-space:pre-line\" id=\"dogs42\">", "<h2>Dog identity review</h2><p style=\"white-space:pre-line\" id=\"dogs42\">")

# Syntax check before saving; verify that this release does not modify the
# actual model, calibration, queue selection, training, save, undo or evidence.
base_ast=ast.parse(raw.decode("utf-8"))
result_ast=ast.parse(s)
def named(tree):
    return {n.name:ast.dump(n,include_attributes=False) for n in tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef))}
b,n=named(base_ast),named(result_ast)
assert set(n)-set(b)=={"playback_counts61"}
assert not(set(b)-set(n))
changed={k for k in b if b[k]!=n[k]}
print("Top-level function/class code changes:",sorted(changed))
assert changed=={"status53","release41"},changed
for obj in ast.walk(result_ast):
    if isinstance(obj,ast.Assign) and len(obj.targets)==1 and isinstance(obj.targets[0],ast.Name) and obj.targets[0].id.endswith("_CODE") and isinstance(obj.value,ast.Constant) and isinstance(obj.value.value,str):
        # Some fragments are appended to other modules, so do not execute.
        pass
OUT.write_bytes(s.encode("utf-8"))
print("DRAFT",OUT.name,len(s.encode("utf-8")),hashlib.sha256(s.encode("utf-8")).hexdigest())

