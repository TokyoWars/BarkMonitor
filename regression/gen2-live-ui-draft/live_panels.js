/* Source-only presentation boundary. No fetch, new endpoint, audio or recorder integration. */
(function(root){'use strict';
 const RATE=48000, DAY=86400*RATE, MAX_AGE=10000;
 const labels=new Map([['target_dog','Target dog'],['other_dog','Other dog'],['aircraft','Aircraft'],['rooster','Rooster'],['machinery','Machinery'],['vehicles','Vehicles'],['wind','Wind'],['leaves','Leaves'],['birds','Birds'],['water','Water'],['other_environment','Other environmental sound'],['unsure','Unsure'],['quiet','Quiet']]);
 const finite=x=>Number.isFinite(x), integer=x=>Number.isSafeInteger(x), nonneg=x=>integer(x)&&x>=0;
 function age(now,t){return integer(t)&&t<=now&&t>0?now-t:null;}
 function time(ms){return new Date(ms).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit'});}
 function duration(frames){const s=Math.floor(frames/RATE);return [Math.floor(s/3600),Math.floor(s/60)%60,s%60].map(x=>String(x).padStart(2,'0')).join(':');}
 const frameMs=f=>integer(f)?Math.floor(f/48):null;
 const latency=n=>finite(n)&&n>=0?Math.round(n)+' ms':'Unavailable';
 // snapshot envelope must be supplied only by the trusted local composition,
 // NOT by a web request or untrusted downloaded release. No authorization here.
 function view(envelope,now){
  const d={mic:'Unavailable',micLevel:null,classification:'Validated live classifier unavailable',confidence:'—',observed:'No recent live result',captureLatency:'Unavailable',displayLatency:'Unavailable',activity:'Unavailable',continuous:'—',intermittent:'—',watermark:'—',clockUncertainty:'Unavailable',lowerBound:'Unavailable',status:'Live screening unavailable',audioAvailable:false,active:false};
  if(!envelope||envelope.schema!==1||!integer(now)||envelope.origin!=='local_live_capture')return d;
  const mic=envelope.mic||{}, ma=age(now,mic.observed_ms);
  if(ma!==null&&ma<=MAX_AGE&&finite(mic.rms_dbfs)&&mic.rms_dbfs<=0&&mic.rms_dbfs>=-160){d.mic=mic.rms_dbfs.toFixed(1)+' dBFS';d.micLevel=Math.max(0,Math.min(100,((mic.rms_dbfs+80)/80)*100));d.audioAvailable=envelope.listening_authorized===true;}
  else if(ma!==null&&ma>MAX_AGE)d.mic='Stale microphone reading';
  const e=envelope.screen||{}, t=frameMs(e.last_processed_watermark_frame), wa=age(now,t);
  if(wa!==null)d.watermark=time(t)+(e.timestamp_basis==='receipt_derived_approximate'?' (approximate)':'')+' · '+Math.floor(wa/1000)+' s old';
  const current=e.status==='current'&&wa!==null&&wa<=MAX_AGE;
  if(!current){if(wa!==null){d.classification='Stale or unverified live classification';d.status='Live screening stale or unverified — no current conclusion';}return d;}
  if(nonneg(e.clock_uncertainty_frames))d.clockUncertainty=(e.clock_uncertainty_frames/48).toFixed(2)+' ms bound';
  const identity=e.target_class_available===true&&envelope.target_model_verified===true&&e.timestamp_basis==='independently_mapped_with_uncertainty'&&nonneg(e.clock_uncertainty_frames);
  if(!identity){
   d.classification='Identity unavailable · live any-bark screening only';
   d.observed='Last processed block: '+d.watermark;
   d.status='Validated target-dog live screening unavailable';
   return d;
  }
  const ct=frameMs(e.latest_class_end_frame),ca=age(now,ct);
  if(labels.has(e.latest_class)&&ca!==null&&ca<=MAX_AGE&&ct<=t){
   d.classification=labels.get(e.latest_class);d.observed=time(ct)+' · '+Math.floor(ca/1000)+' s old';
   if(envelope.confidence_calibrated===true&&finite(e.confidence)&&e.confidence>=0&&e.confidence<=1)d.confidence=Math.round(e.confidence*100)+'%';
   d.captureLatency=latency(e.capture_to_classification_ms);
   // The server's monotonic classification→observation and observation→snapshot are measured.
   // Browser transport/display timing is separate and cannot be inferred from the wall clock.
   if(finite(e.classification_to_observation_ms)&&finite(e.observation_to_snapshot_ms)&&e.classification_to_observation_ms>=0&&e.observation_to_snapshot_ms>=0)d.displayLatency=latency(e.classification_to_observation_ms+e.observation_to_snapshot_ms)+' to snapshot; display latency not measured';
  }
  const sum=e.target_positive_frames,span=e.target_longest_candidate_span_frames,bins=e.target_hourly_positive_frames;
  const arithmetic=nonneg(sum)&&nonneg(span)&&sum<=DAY&&span<=DAY&&Array.isArray(bins)&&bins.length===24&&bins.every(x=>nonneg(x)&&x<=3600*RATE)&&bins.reduce((x,y)=>x+y,0)===sum&&e.target_30min_candidate===(span>=1800*RATE)&&e.target_60min_candidate===(sum>=3600*RATE);
  if(!arithmetic||envelope.protection_verified!==true){d.status='Live screening provenance or interval totals unavailable — no current conclusion';return d;}
  d.active=e.target_30min_candidate||e.target_60min_candidate;
  d.continuous=duration(span);d.intermittent=duration(sum);
  if(nonneg(e.target_positive_lower_bound_frames)&&e.target_positive_lower_bound_frames<=sum)d.lowerBound=duration(e.target_positive_lower_bound_frames);
  const covered=e.full_24h_coverage_verified===true&&envelope.coverage_verified===true;
  d.activity=covered?'Live rolling 24 hours':'Screened subset · incomplete coverage';
  d.status=d.active?'Provisional screening candidate — original evidence and human review required':covered?'No screening threshold reached in covered window':'Incomplete coverage — no current absence conclusion';
  return d;
 }
 function bind(doc,readSnapshot,clock,listen){
  let stopped=false,active=null,seq=0,listening=false,pending=false,latest=null;const get=id=>doc.getElementById(id),set=(id,s)=>get(id).textContent=s;
  const button=get('listen');function stop(){seq++;listening=false;if(active){try{active.stop();}catch{}finally{active=null;}}button.textContent='Listen live';}
  function paint(){const v=view(latest,clock());for(const id of ['mic','classification','confidence','observed','captureLatency','displayLatency','activity','continuous','intermittent','watermark','clockUncertainty','lowerBound','status'])set(id,v[id]);get('level').value=v.micLevel??0;get('level').hidden=v.micLevel===null;get('candidate').hidden=!v.active;if(!v.audioAvailable&&listening)stop();button.disabled=!v.audioAvailable||typeof listen!=='function';}
  async function render(){if(stopped)return;paint();if(pending)return;pending=true;let x;try{x=await readSnapshot();}catch{x=null;}finally{pending=false;}if(stopped)return;latest=x;paint();}
  button.addEventListener('click',async()=>{if(button.disabled)return;if(listening){stop();return;}let n=++seq;listening=true;button.textContent='Stop listening';try{const handle=await listen();if(n!==seq||stopped){handle?.stop();return;}if(!handle||typeof handle.stop!=='function')throw Error();active=handle;}catch{if(n===seq)stop();}});
  const win=doc.defaultView;function hide(){if(doc.hidden)stop();}doc.addEventListener('visibilitychange',hide);win.addEventListener('pagehide',stop);win.addEventListener('hashchange',stop);
  const timer=win.setInterval(render,1000);render();
  return {render,stop(){stopped=true;win.clearInterval(timer);stop();doc.removeEventListener('visibilitychange',hide);win.removeEventListener('pagehide',stop);win.removeEventListener('hashchange',stop);}};
 }
 const api={view,bind,duration};if(typeof module!=='undefined')module.exports=api;else root.LivePanels=api;
})(typeof globalThis!=='undefined'?globalThis:this);
