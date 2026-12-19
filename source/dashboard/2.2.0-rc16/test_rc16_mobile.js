// Synthetic DOM test of the new queue card, actual source function, no real audio or network.
const fs=require('fs'),path=require('path'),assert=require('assert');
const src=fs.readFileSync(path.join(__dirname,'dashboard.py'),'utf8');
const a=src.indexOf('function drawSuggested(){'),b=src.indexOf('function draw(){',a);
assert(a>=0&&b>a);
class E{
  constructor(tag,t){this.tagName=tag;this.textContent=t||'';this.children=[];this.dataset={};this.style={};this.value='';this.disabled=false;}
  append(...x){this.children.push(...x);}
  replaceChildren(){this.children=[];}
  setAttribute(k,v){this[k]=v;}
  pause(){this.paused=true;}
}
const root=new E('div'),saved=new Set(),dirty=new Set(),calls=[];
let fail=false;
const node=(tag,t)=>new E(tag,t),by=id=>root;
const audioPlayer=r=>Object.assign(new E('audio'),{src:r.audio});
const items=[1,2,3].map(i=>({ticket:'q'+i,start:1700000000+i,seconds:7,audio:'/validation-audio/q'+i,excerpt:'/validation-excerpt/q'+i,suggestion:{offset_seconds:3,excerpt_start_seconds:1,excerpt_end_seconds:5}}));
const post=async (url,data)=>{calls.push({url,data});if(fail)throw Error('temporary');return {summary:{}};};
const summary=()=>{},progress=()=>{},refresh=()=>{};
const drawSuggested=eval('('+src.slice(a,b).trim()+')');
const walk=(e)=>[e,...e.children.flatMap(walk)];
const button=name=>walk(root).find(e=>e.tagName==='button'&&e.textContent===name);
const select=()=>walk(root).find(e=>e.tagName==='select');
(async()=>{
  drawSuggested();assert.equal(calls.length,0);assert.equal(root.children[0].dataset.ticket,'q1');
  assert.deepEqual(walk(root).filter(e=>e.tagName==='audio').map(e=>e.src),['/validation-excerpt/q1','/validation-audio/q1']);
  select().value='aircraft';
  await button('No — not target').onclick();
  assert.deepEqual(calls[0].data,{ticket:'q1',decision:'no',reason:'aircraft'});
  assert.equal(root.children[0].dataset.ticket,'q2');
  fail=true;
  await button('Yes — target dog').onclick();
  assert.equal(saved.size,1);assert(dirty.has('q2'));assert.equal(root.children[0].dataset.ticket,'q2');
  assert.equal(button('Retry save').disabled,false);
  fail=false;await button('Retry save').onclick();
  assert.deepEqual(calls[1].data,calls[2].data);assert.equal(saved.size,2);
  assert(!dirty.has('q2'));assert.equal(root.children[0].dataset.ticket,'q3');
  await button('Unsure').onclick();assert.equal(saved.size,3);assert.equal(root.children[0].textContent,'Batch complete. Load another batch when ready.');
  console.log('Mobile card: verified preview and full sources, yes/no/unsure, retry, safe advance, batch completion.');
})().catch(e=>{console.error(e);process.exitCode=1});
