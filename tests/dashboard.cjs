const assert=require('assert'), fs=require('fs');
const raw=fs.readFileSync(process.argv[2],'utf8');
const data=raw.match(/id="report">([\s\S]*?)<\/script>/)[1], report=JSON.parse(data);
const script=[...raw.matchAll(/<script>([\s\S]*?)<\/script>/g)].at(-1)[1];
function el(){return {
 style:{},dataset:{},children:[],textContent:'',hidden:false,
 setAttribute(k,v){this[k]=v},replaceChildren(...c){this.children=c;this.textContent=''},append(...c){this.children.push(...c)},
 scrollIntoView(){}
}}
function render(reportData){
 const fields=Object.fromEntries([...raw.matchAll(/ id="([\w-]+)"/g)].map(m=>[m[1],el()]));
 fields.report.textContent=JSON.stringify(reportData);
 fields.filter.value='all';fields.search.value='';
 const doc={getElementById(id){assert(fields[id],'Missing '+id);return fields[id]},createElement(){return el()},createElementNS(){return el()}};
 // Real markup starts hidden; the mock DOM has no HTML parser.
 assert(raw.includes('id="alarm-summary" hidden'));
 fields['alarm-summary'].hidden=true;
 Function('document',script)(doc);
 return fields;
}
const fields=render(report);
const {metrics:m,trials,candidate:c}=report;
assert(!fields.review.hidden&&fields.replay.hidden&&fields.summary.hidden);
fields['tab-policy'].onclick();assert(fields.review.hidden&&fields.replay.hidden&&!fields.summary.hidden);
fields['tab-replay'].onclick();assert(fields.review.hidden&&!fields.replay.hidden&&fields.summary.hidden);
fields['tab-review'].onclick();assert(!fields.review.hidden&&fields.replay.hidden&&fields.summary.hidden);
if(c&&c.timeline?.length){
 const t=c.timeline.slice(-15), nodes=fields.timeline.children;
 assert.equal(nodes.length,t.length);
 assert.equal(fields['commit-heading'].textContent,'Commit '+t.at(-1).id);
 nodes[0].onclick();
 assert.equal(nodes[0]['aria-pressed'],'true');
 assert.equal(fields['commit-heading'].textContent,'Commit '+t[0].id);
 assert(fields['commit-note'].textContent.includes(t[0].together?'Both paths':'candidate did not'));
 const missing=t.findIndex(entry=>!entry.together);
 if(missing>=0){
   nodes[missing].onclick();
   assert(fields['commit-note'].textContent.includes('candidate did not'));
 }
 const available=t.findIndex(entry=>trials.some(row=>row.id===entry.id));
 if(available>=0){
   nodes[available].onclick();assert(!fields['commit-open'].hidden);
   fields['commit-open'].onclick();assert(!fields.replay.hidden&&!fields.detail.hidden);
   assert.equal(fields['detail-title'].textContent,'Commit '+t[available].id);
   fields.close.onclick();fields.search.value='';fields.search.oninput();
   fields['tab-review'].onclick();
 }
 if(report.staged.length){
   const b=fields.staged.children[0].children[0];
   b.onclick();
   if(report.staged[0]===c.source)assert(!fields.candidate.hidden);
   else assert(!fields['selected-file'].hidden);
   fields['candidate-item'].onclick();assert(!fields.candidate.hidden);
 }
}
assert.equal(fields.review.dataset.verdict,report.verdict);
assert.equal(fields['candidate'].hidden,c==null);
if(c){assert.equal(fields['candidate-path'].textContent,c.path);assert.equal(fields['source'].textContent,c.source);assert.equal(fields.evidence.children.length,c.evidence.length);assert.equal(fields.counterexamples.children.length,c.counterexamples.length)}
assert.equal(fields['hits-count'].textContent,m.hits+' correct of '+m.trials+' hidden trials');
assert.equal(fields['alarm-count'].textContent,m.alarms+' alerts in '+m.controls+' controls');
assert.equal(fields['gate-tests'].children.length,5);
const body=fields['events-body'];
if(trials.length){
 assert.equal(body.children.length,Math.min(trials.length,15));
 const t=trials[0], row=body.children[0];
 assert.equal(row.children[0].textContent,t.id);
 assert.equal(row.children[1].textContent,t.hidden??'—');
 assert.equal(row.children[2].textContent,t.guess??'—');
 row.children.at(-1).children[0].onclick();
 assert(!fields.detail.hidden);
 assert.equal(fields['detail-title'].textContent,'Commit '+t.id);
 assert.equal(fields['detail-alarm'].textContent,t.alarm??'—');
 assert.deepEqual(fields['actual-files'].children.map(x=>x.textContent),t.files);
 if(t.hidden!=null)assert.deepEqual(fields['visible-files'].children.map(x=>x.textContent),t.files.filter(x=>x!==t.hidden));
 fields.close.onclick();assert(fields.detail.hidden);
 if(trials.length>15){fields.next.onclick();assert.equal(body.children[0].children[0].textContent,trials[15].id);fields.prev.onclick();assert.equal(body.children[0].children[0].textContent,t.id)}
 for(const filter of ['alarm','hit','miss','abstain','control','quiet']){
  fields.filter.value=filter;fields.filter.onchange();
  let selected=trials.filter(t=>filter==='alarm'?t.alarm!=null:filter==='quiet'?t.alarm==null:filter==='control'?t.hidden==null:filter==='hit'?t.hidden!=null&&t.guess===t.hidden:filter==='abstain'?t.hidden!=null&&t.guess==null:t.hidden!=null&&t.guess!=null&&t.guess!==t.hidden);
  assert.equal(body.children.length,Math.min(selected.length,15)||1);
  if(selected.length)assert.equal(body.children[0].children[0].textContent,selected[0].id);
 }
 fields.filter.value='all';fields.search.value=t.id;fields.search.oninput();
 assert.equal(body.children[0].children[0].textContent,t.id);
 fields.search.value='not-match-any-file-231';fields.search.oninput();
 assert.equal(body.children[0].children[0].textContent,'No replay events match the current filters.');
}
if(report.demo){
 for(const [v,expected] of [[0,'fail'],[5,'fail'],[6,'pass'],[100,'pass']]){
  fields['budget-slider'].value=v;fields['budget-slider'].oninput();
  assert.equal(fields['budget-result'].dataset.status,expected,fields['budget-result'].textContent);
  assert(fields['budget-count'].textContent.includes(m.alarms+' alerts in '+m.controls+' intact controls'));
  assert.equal(fields.review.dataset.verdict,report.verdict);
 }
}
// Synthetic replay-only fixtures: ties are resolved by path, and nulls are
// excluded. The winning path is deliberately placed beyond the first page.
const hostile='<img src=x onerror=alert(1)>.py';
function synthetic(alarms){
 const sample=trials[0];
 const rows=alarms.map((alarm,i)=>({...sample,id:'fixture-'+i,alarm}));
 return render({...report,candidate:null,trials:rows,metrics:{...m,alarms:alarms.filter(a=>a!=null).length,controls:rows.length}});
}
const noAlarms=synthetic([null,null]);
assert(noAlarms['alarm-summary'].hidden);
assert.equal(noAlarms['alarm-summary'].textContent,'');
const emptyReplay=synthetic([]);
assert(emptyReplay['alarm-summary'].hidden);
for(const alarms of [[...Array(16).fill(null),'z.py',hostile,'z.py',hostile,'other.py'],['other.py',hostile,'z.py',hostile,'z.py',...Array(16).fill(null)]]){
 const view=synthetic(alarms), summary=view['alarm-summary'];
 assert(!summary.hidden);
 assert.equal(summary.textContent,hostile+' · 2 of 5 extra suggestions');
 assert.equal(summary.children.length,0);
 view.next.onclick();
 assert.equal(summary.textContent,hostile+' · 2 of 5 extra suggestions');
 view.filter.value='quiet';view.filter.onchange();
 assert(!summary.hidden);
 assert.equal(summary.textContent,hostile+' · 2 of 5 extra suggestions');
 view.search.value='no-match';view.search.oninput();
 assert.equal(summary.textContent,hostile+' · 2 of 5 extra suggestions');
}
const winner=synthetic(['z.py','a.py','z.py',null]);
assert.equal(winner['alarm-summary'].textContent,'z.py · 2 of 3 extra suggestions');
console.log('PASS extra-suggestion summary: full replay, tie ordering, text paths, empty and no-alert cases');
console.log('PASS',report.verdict,trials.length,'replay events; metrics, receipts, evidence, pagination, filters, search');
