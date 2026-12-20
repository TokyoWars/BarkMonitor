(()=>{'use strict';
const by=id=>document.getElementById(id),set=(id,value)=>{by(id).textContent=value;};
let token=null,busy=false,loading=false;
const op='rc23_crossval', fmt=n=>Number.isSafeInteger(n)?n.toLocaleString():'—';
const percent=(a,b)=>b>0?' ('+(100*a/b).toFixed(1)+'%)':'';
const fraction=(a,b)=>fmt(a)+' / '+fmt(b)+percent(a,b);
function progress(value,text){const p=by('trainProgress');p.hidden=false;if(value===null)p.removeAttribute('value');else p.value=Math.min(100,Math.max(0,value));set('progressText',text);}
function result(c){
 const rows=c.curves?.combined||[],base=rows.find(x=>x.model==='baseline'&&x.threshold===.15),s=c.selection,chosen=s&&rows.find(x=>x.model===s.model&&x.threshold===s.threshold);
 by('latestResult').hidden=true;
 if(c.state!=='completed'||!base||!chosen||!c.candidate_id||c.prospective_validation_required!==true)return;
 set('resultSummary',s.model==='candidate'?'New candidate selected for further validation, threshold '+s.threshold+'. Not activated.':'Baseline retained by development validation; new candidate remains experimental.');
 const p=s.model==='candidate'?chosen:rows.find(x=>x.model==='candidate'&&x.threshold===.15);
 set('candidateHeading',p?'New candidate ('+p.threshold+')':'New candidate');
 set('baselineTarget',fraction(base.detected,base.targets));set('baselineNoise',fraction(base.false_positives,base.noise));
 set('candidateTarget',p?fraction(p.detected,p.targets):'—');set('candidateNoise',p?fraction(p.false_positives,p.noise):'—');
 const b=c.recheck_baseline,r=c.recheck_selected;
 set('recheck',b&&r?'Retrospective recheck (baseline vs selected): target '+fmt(b.detected)+' / '+fmt(b.targets)+' vs '+fmt(r.detected)+' / '+fmt(r.targets)+'; false positives '+fmt(b.false_positives)+' / '+fmt(b.noise)+' vs '+fmt(r.false_positives)+' / '+fmt(r.noise)+'.':'Retrospective recheck unavailable.');
 set('resultDetails',JSON.stringify(c,null,2));by('latestResult').hidden=false;
}
function render(d){
 const j=d.job||{},c=d.rc23_crossval||{},s=d.shadow||{},w=s.worker||{},t=d.transition||{};
 const healthy=t.state==='complete'&&t.active_path==='standalone'&&s.independent===true&&w.fresh_running_report===true&&w.errors===0&&w.dropped_blocks===0&&w.audit_errors===0;
 set('liveState',healthy?'Healthy · standalone v0.5':'Check live capture');
 set('liveInfo','Scored blocks '+fmt(w.scored_blocks)+' · dropped '+fmt(w.dropped_blocks)+' · errors '+fmt(w.errors)+' · missing audits '+fmt(w.audit_audio_missing));
 by('crossvalStart').disabled=busy||!token||!healthy||j.state==='running';
 const own=j.operation===op, running=own&&j.state==='running';
 by('trainProgress').hidden=true;set('progressText','');set('snapshot','');
 if(running){
  set('jobTitle','Training in progress');set('jobDetail',j.message||'Preparing training…');
  // The shared job may have started before the worker overwrote the previous report.
  if(c.state==='running'){
   if(Number.isSafeInteger(c.review_total)&&Number.isSafeInteger(c.active_total))set('snapshot',fmt(c.review_total)+' whole-recording labels · '+fmt(c.active_total)+' excerpts');
   if(!Number.isSafeInteger(c.eligible))progress(null,'Preparing review snapshot…');
   else if(c.eligible>0&&c.completed<c.eligible)progress(100*c.completed/c.eligible,fmt(c.completed)+' / '+fmt(c.eligible)+' entries prepared');
   else if(c.folds_completed<5&&c.eligible>0)progress(100*(c.folds_completed||0)/5,fmt(c.folds_completed||0)+' / 5 validation folds completed');
   else progress(null,'Final model fitting and recheck');
  }else progress(null,'Waiting for new training report…');
  by('latestResult').hidden=true;return;
 }
 if(own&&['failed','interrupted'].includes(j.state)){set('jobTitle',j.state==='failed'?'Training failed':'Training interrupted');set('jobDetail',j.message||'Check the training job.');by('latestResult').hidden=true;return;}
 if(j.state==='running'){set('jobTitle','Another AI operation is running');set('jobDetail',j.message||'Check advanced tools.');}
 else if(c.state==='completed'){set('jobTitle','Training complete');set('jobDetail','All five validation folds and the retrospective recheck finished.');progress(100,fmt(c.completed)+' / '+fmt(c.eligible)+' entries processed · '+fmt(c.folds_completed)+' / 5 folds');}
 else if(c.state==='running'){set('jobTitle','Training status uncertain');set('jobDetail','Report says running but no active job was found. Refresh or inspect advanced tools.');}
 else if(c.state==='failed'||c.state==='unavailable'){set('jobTitle','Training report '+c.state);set('jobDetail','Inspect advanced tools before retrying.');}
 else {set('jobTitle','Ready to train');set('jobDetail','No grouped candidate training report yet.');}
 if(Number.isSafeInteger(c.review_total)&&Number.isSafeInteger(c.active_total))set('snapshot','Training snapshot: '+fmt(c.review_total)+' whole-recording labels · '+fmt(c.active_total)+' excerpts');
 if(c.state==='completed')result(c);else by('latestResult').hidden=true;
}
async function refresh(){
 if(loading||busy)return;loading=true;
 try{const r=await fetch('/api/ai-management/status',{cache:'no-store'}),d=await r.json();if(!r.ok)throw Error(d.error||'Status unavailable');token=d.token;render(d);set('statusTime','Status updated '+new Date().toLocaleTimeString());}
 catch(e){token=null;by('crossvalStart').disabled=true;set('statusTime','Unable to refresh: '+String(e));set('liveState','Status unavailable');}
 finally{loading=false;}
}
by('refresh').onclick=refresh;
by('crossvalStart').onclick=async()=>{
 if(busy||loading||!token||!confirm('Train a new offline development candidate using current saved labels? Existing models and recordings stay unchanged.'))return;
 busy=true;by('crossvalStart').disabled=true;by('actionError').hidden=true;by('latestResult').hidden=true;
 set('jobTitle','Starting training…');set('jobDetail','Waiting for local worker.');progress(null,'');
 try{const r=await fetch('/api/ai-management/rc23-crossval',{method:'POST',headers:{'Content-Type':'application/json','X-BarkMonitor-Management-Token':token},body:'{}'});const d=await r.json();if(!r.ok)throw Error(d.error||'Training could not start');}
 catch(e){set('actionError',String(e));by('actionError').hidden=false;}
 finally{busy=false;await refresh();}
};
refresh();setInterval(refresh,3000);
})();
