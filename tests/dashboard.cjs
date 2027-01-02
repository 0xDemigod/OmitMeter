const assert=require('assert'), fs=require('fs');
const raw=fs.readFileSync(process.argv[2],'utf8');
const data=raw.match(/id="report">([\s\S]*?)<\/script>/)[1], report=JSON.parse(data);
const script=[...raw.matchAll(/<script>([\s\S]*?)<\/script>/g)].at(-1)[1];
function el(){return {
 style:{},dataset:{},children:[],textContent:'',hidden:false,
 setAttribute(k,v){this[k]=v},replaceChildren(...c){this.children=c;this.textContent=''},append(...c){this.children.push(...c)},
 scrollIntoView(){}
}}
function render(payload){
 const fields=Object.fromEntries([...raw.matchAll(/ id="([\w-]+)"/g)].map(m=>[m[1],el()]));
 fields.report.textContent=JSON.stringify(payload);
 fields.filter.value='all';fields.search.value='';
 const doc={getElementById(id){assert(fields[id],'Missing '+id);return fields[id]},createElement(){return el()},createElementNS(){return el()}};
 // The mock DOM has no HTML parser; initialize the actual hidden markup state.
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
assert(fields['engine-label'].textContent.includes(report.engine==='ranked'?'Ranked':'Classic'));
assert(fields['simulation-note'].textContent.includes('Does not select a different engine'));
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
 const summary=fields['alarm-summary'].textContent;
 fields.filter.value='alarm';fields.filter.onchange();
 fields.search.value='not-match-any-file-231';fields.search.oninput();
 assert.equal(body.children[0].children[0].textContent,'No replay events match the current filters.');
 fields['clear-filters'].onclick();
 assert.equal(fields.search.value,'');
 assert.equal(fields.filter.value,'all');
 assert.equal(body.children.length,Math.min(trials.length,15));
 assert.equal(body.children[0].children[0].textContent,t.id);
 assert.equal(fields['alarm-summary'].textContent,summary);
 if(!fields.next.disabled)fields.next.onclick();
 body.children[0].children.at(-1).children[0].onclick();
 assert(!fields.detail.hidden);
 fields['clear-filters'].onclick();
 assert(fields.detail.hidden);
 assert(fields.prev.disabled);
 assert.equal(body.children[0].children[0].textContent,t.id);
}
if(report.demo){
 const edge=Math.ceil(m.alarms*100/m.controls);
 for(const [v,expected] of [[0,'fail'],[edge-1,'fail'],[edge,'pass'],[100,'pass']]){
  fields['budget-slider'].value=v;fields['budget-slider'].oninput();
  assert.equal(fields['budget-result'].dataset.status,expected,fields['budget-result'].textContent);
  assert(fields['budget-count'].textContent.includes(m.alarms+' alerts in '+m.controls+' intact controls'));
  assert.equal(fields.review.dataset.verdict,report.verdict);
 }
}
// Warnings of the commit check in this report must be on the page, and nothing else.
const broken=report.missing?.warnings||[];
assert.equal(fields['missing-panel'].hidden,!broken.length);
assert.deepStrictEqual(fields['missing-paths'].children.map(row=>row.children[0].textContent),broken.map(w=>w.path));
// A manual list must survive abstention without changing the saved verdict.
const legacy={...report,verdict:'abstain',candidate:null,staged:['src/a.py']};
delete legacy.review_list;
delete legacy.worktree;
delete legacy.local_matches;
delete legacy.missing; // Older reports have no commit check.
assert(render(legacy)['review-list'].hidden);
assert(render(legacy)['local-panel'].hidden);
assert(render(legacy)['missing-panel'].hidden);
const gap={path:'src/new.py',state:'untracked',importer:'src/a.py',line:3,detail:"imports '.new'"};
const gaps=render({...legacy,missing:{warnings:[gap],notes:[]}});
assert(!gaps['missing-panel'].hidden && gaps['local-panel'].hidden);
assert.equal(gaps.verdict.textContent,'No historical warning issued');
assert.equal(gaps['missing-paths'].children[0].children[0].textContent,gap.path);
assert.equal(gaps['missing-paths'].children[0].children[2].children[1].textContent,'src/a.py:3');
const empty=render({...legacy,review_list:[]});
assert.equal(empty['review-paths'].children.length,0);
assert.equal(empty['review-list-note'].textContent,'No related paths to check.');
const entries=['<img src=x>', 'docs/b.md', 'tests/a.py'].map((path,i)=>({
 path,source:'src/a.py',detail:'<strong>test</strong>',score:0.9-i/10,unstaged:i===0
}));
const manual=render({...legacy,review_list:entries,worktree:true,partial:legacy.staged});
assert(!manual['review-list'].hidden && manual.candidate.hidden);
assert.equal(manual.staged.children[0].children[0].children[1].textContent,'Partially staged');
assert.equal(manual.review.dataset.verdict,'abstain');
assert.equal(manual.verdict.textContent,'No historical warning issued');
assert.equal(manual['hits-count'].textContent,fields['hits-count'].textContent);
const rows=manual['review-paths'].children;
assert.deepStrictEqual(rows.map(row=>row.children[0].textContent),entries.slice(1).map(e=>e.path));
const oldLocal=manual['local-paths'].children;
assert(!manual['local-panel'].hidden);
assert.equal(oldLocal[0].children[0].textContent,legacy.staged[0]);
assert.equal(oldLocal[0].children[1].textContent,'Partially staged');
assert.equal(oldLocal[1].children[0].textContent,entries[0].path);
assert.equal(oldLocal[1].children[1].textContent,'Unstaged edits');
assert.equal(oldLocal[1].children.at(-1).children[1].textContent,entries[0].source);
assert(oldLocal[1].children.at(-1).children[2].includes(entries[0].detail));
// Local evidence is not capped, even when review_list was truncated to three.
const additional=['docs/a.md','tests/other.py','newdir/a.py','newdir/b.py'].map(path=>({
 ...entries[0],path,unstaged:true,untracked:path.startsWith('newdir/')
}));
const localMatches=[entries[0],...additional,entries[0],{...entries[0],path:legacy.staged[0]}];
const current=render({...legacy,review_list:entries,worktree:true,partial:legacy.staged,local_matches:localMatches});
assert(raw.indexOf('id="local-panel"')<raw.indexOf('id="review-header"'));
assert.equal(current['local-count'].textContent,'6 paths');
assert.deepStrictEqual(current['local-paths'].children.map(row=>row.children[0].textContent),
 [legacy.staged[0],entries[0].path,...additional.map(e=>e.path)]);
assert.equal(current['local-paths'].children.at(-1).children[1].textContent,'New · untracked');
assert.deepStrictEqual(current['review-paths'].children.map(row=>row.children[0].textContent),
 entries.slice(1).map(e=>e.path));
const unchecked=render({...legacy,review_list:entries,worktree:false,partial:legacy.staged});
assert(unchecked['worktree-status'].textContent.includes('not checked'));
assert(unchecked['local-panel'].hidden);
assert(render({...legacy,worktree:false,local_matches:localMatches})['local-panel'].hidden);
assert.equal(unchecked.staged.children[0].children[0].children.length,1);
assert.equal(unchecked['review-paths'].children[0].children.length,2);
if(c){
 const candidate={...c,detail:'<b>ranking</b>'};
 const ranked=render({...report,engine:'ranked',candidate});
 assert(!ranked['candidate-detail'].hidden);
 assert.equal(ranked['candidate-detail'].textContent,candidate.detail);
 assert(ranked['candidate-rule'].textContent.includes('0.50'));
 const classic=render({...report,engine:'classic',candidate});
 assert(classic['candidate-detail'].hidden);
 assert(!classic['candidate-rule'].textContent.includes('0.50'));
 const fallback=render({...report,engine:'classic',selection:'auto',ranked_failures:['alert rate above budget'],candidate});
 assert.equal(fallback['engine-label'].textContent,'Classic · auto selection');
 assert.equal(fallback['gate-title'].textContent,'Classic warning policy');
 assert(fallback['selection-note'].textContent.includes('Ranked did not qualify: alert rate above budget.'));
 assert(fallback['simulation-note'].textContent.includes('saved Classic'));
 fallback['budget-slider'].value=100;
 fallback['budget-slider'].oninput();
 assert.equal(fallback['engine-label'].textContent,'Classic · auto selection');
 const duplicate={...report,candidate,verdict:'review',worktree:true,local_matches:undefined,partial:[]};
 const row={...entries[0],path:c.path};
 assert(render({...duplicate,review_list:[{...row,unstaged:false}]})['review-list'].hidden);
 const overlapping=render({...duplicate,review_list:[row]});
 assert(overlapping['review-list'].hidden);
 assert(!overlapping['local-panel'].hidden);
 assert(!render({...duplicate,verdict:'abstain',review_list:[{...row,unstaged:false}]})['review-list'].hidden);
}
// Synthetic replay-only fixtures: ties are resolved by path, and nulls are
// excluded. The winning path is deliberately placed beyond the first page.
const hostile='<img src=x onerror=alert(1)>.py';
function synthetic(alarms){
 // Independent of the input report: even an empty repo has a valid fixture.
 const rows=alarms.map((alarm,i)=>({id:'fixture-'+i,files:[],hidden:null,guess:null,baseline:null,alarm}));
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
console.log('PASS',report.verdict,trials.length,'replay events; metrics, receipts, evidence, pagination, filters, search, manual review');
