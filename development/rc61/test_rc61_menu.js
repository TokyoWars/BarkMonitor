const assert=require("node:assert/strict");
const test=require("node:test");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const source=fs.readFileSync(path.join(__dirname,"dashboard-rc61-draft.py"),"utf8");
const fragment=source.slice(source.indexOf("const primary61="),source.indexOf("by('rcEvFrom').value=localInput",source.indexOf("const primary61=")));
assert(fragment.startsWith("const primary61="));
class Element {
 constructor(tag="",text=""){this.tagName=tag;this.textContent=text;this.value="";this.children=[];this.events={};this.attrs={};this.hidden=false;this.parent=null;this.disabled=false;}
 append(el){el.parent=this;this.children.push(el);}
 remove(){if(this.parent){this.parent.children=this.parent.children.filter(x=>x!==this);this.parent=null;}}
 setAttribute(k,v){this.attrs[k]=v;}
 addEventListener(k,f){this.events[k]=f;}
 get options(){return this.children.flatMap(e=>e.tagName==="optgroup"?e.children:[e]);}
}
function setup(previous){
 const ids=["dvMode","dvAdvanced61","dvFrom","dvTo","dvPurpose61","dvExcerpt53","dvAvailability61"];
 const elements=Object.fromEntries(ids.map(k=>[k,new Element(k)]));
 const mode=elements.dvMode;
 for(const [value,label] of [["blind41","Validate AI accuracy"],["focus37","Improve AI"],["other49","Identify other dogs"]]){
  const e=new Element("option",label);e.value=value;mode.append(e);
 }
 let last=previous;const messages=[],refreshCalls=[];
 const ctx=vm.createContext({Date,Boolean,Number,Object,Array,String,
  by:k=>elements[k],node:(t,v)=>new Element(t,v),localInput:d=>d.toISOString().slice(0,16),
  sessionStorage:{getItem:k=>last,setItem:(k,v)=>{last=v}},
  items:[],dirty:new Set(),busy:false,undoBusy:false,
  refresh:()=>refreshCalls.push("status"),refreshHistory:()=>refreshCalls.push("history"),msg:s=>messages.push(s),
 });
 vm.runInContext(fragment,ctx);
 return {ctx,mode,elements,messages,refreshCalls,run:code=>vm.runInContext(code,ctx),setMode:v=>{mode.value=v;mode.events.change();},toggle:()=>elements.dvAdvanced61.onclick()};
}
test("default blind and exactly three visible choices",()=>{
 const x=setup();
 assert.equal(x.mode.value,"blind41");
 assert.deepEqual(x.mode.options.map(o=>o.value),["blind41","focus37","other49"]);
 assert.match(x.elements.dvPurpose61.textContent,/out of training/);
});
test("ignore previously saved advanced mode",()=>{
 assert.equal(setup("quick").mode.value,"blind41");
});
test("restore primary mode and historical date",()=>{
 const x=setup("focus37");assert.equal(x.mode.value,"focus37");
 assert.match(x.elements.dvFrom.value,/2026-12-01/);
 assert.match(x.elements.dvPurpose61.textContent,/Development only/);
});
test("advanced optgroup can open and close",()=>{
 const x=setup();x.toggle();assert.equal(x.mode.options.length,14);
 assert.equal(x.elements.dvAdvanced61.attrs["aria-expanded"],"true");
 x.toggle();assert.equal(x.mode.options.length,3);assert.equal(x.elements.dvAdvanced61.attrs["aria-expanded"],"false");
});
test("closing an advanced selection returns to prior primary",()=>{
 const x=setup("other49");x.toggle();x.setMode("candidate_validation");
 assert.equal(x.mode.value,"candidate_validation");
 x.toggle();assert.equal(x.mode.value,"other49");assert.equal(x.mode.options.length,3);
});
test("dirty batch prevents method switching",()=>{
 const x=setup();x.run("dirty.add('ticket')");x.setMode("focus37");assert.equal(x.mode.value,"blind41");assert.match(x.messages.at(-1),/Finish/);
});
test("in-flight loading prevents advanced toggle",()=>{
 const x=setup();x.run("busy=true");x.toggle();assert.equal(x.mode.options.length,3);
});
test("unsaved edits prevent collapsing advanced selection",()=>{
 const x=setup();x.toggle();x.setMode("quick");x.run("dirty.add('ticket')");x.toggle();assert.equal(x.mode.value,"quick");assert.equal(x.mode.options.length,14);
});
test("loaded batch not silently relabelled",()=>{
 const x=setup();x.run("items.push({ticket:'old'})");x.setMode("focus37");
 assert.match(x.messages.at(-1),/retains its original purpose/);
 assert.equal(x.run("items.length"),1);
});
test("last checked availability labelled, including zero",()=>{
 const x=setup();x.run("renderAvailability61({state:'last_checked',focus37:{playable:9,limit:40,checked:'2026-12-27T08:43:34Z'},other49:{playable:0,limit:12,checked:'2026-12-27T08:43:34Z'}})");
 assert.match(x.mode.options[1].textContent,/9 available at last check/);
 assert.match(x.mode.options[2].textContent,/0 available at last check/);
 assert.match(x.elements.dvAvailability61.textContent,/selected dates may return fewer/);
 assert.match(x.elements.dvAvailability61.textContent,/Blind batch availability is checked on load/);
});
test("stale probe removes previous counts",()=>{
 const x=setup();x.run("renderAvailability61({state:'last_checked',focus37:{playable:9,limit:40,checked:'2026-12-27T08:43:34Z'}});renderAvailability61({state:'unavailable'})");
 assert.equal(x.mode.options[1].textContent,"Improve AI");
 assert.match(x.elements.dvAvailability61.textContent,/awaits a verified replay/);
});
test("malformed count excluded",()=>{
 const x=setup();x.run("renderAvailability61({state:'last_checked',focus37:{playable:41,limit:40,checked:'bad'}})");
 assert.equal(x.mode.options[1].textContent,"Improve AI");
});

