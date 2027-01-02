/* OmitMeter — render the inert audit data, never inject repository strings as HTML. */
'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const put = (id, value) => { $(id).textContent = String(value); };
  const report = JSON.parse($('report').textContent);
  if (!report) {
    put('verdict','No audit loaded.');
    put('reason','Generate an offline HTML report with the OmitMeter CLI.');
    $('summary').hidden = $('replay').hidden = true;
    return;
  }
  const {metrics:m, trials, candidate:c} = report;
  const ranked=report.engine==='ranked';
  const engine=ranked?'Ranked':'Classic';
  const automatic=report.selection==='auto';
  const panes = {review:'review', replay:'replay', policy:'summary'};
  function openTab(name) {
    for(const [tab,id] of Object.entries(panes)) {
      $(id).hidden=tab!==name;
      $('tab-'+tab).setAttribute('aria-selected',String(tab===name));
      $('tab-'+tab).tabIndex=tab===name?0:-1;
    }
  }
  for(const name of Object.keys(panes)) {
    const button=$('tab-'+name);
    button.onclick=()=>openTab(name);
    button.onkeydown=e=>{
      if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;
      const names=Object.keys(panes), i=names.indexOf(name);
      const next=e.key==='Home'?0:e.key==='End'?2:(i+3+(e.key==='ArrowRight'?1:-1))%3;
      e.preventDefault();
      openTab(names[next]);
      $('tab-'+names[next]).focus();
    };
  }
  openTab('review');
  const rate = (n,d) => d ? n/d : null;
  const pc = x => x==null?'—':(100*x).toFixed(1)+'%';
  const pct = (n,d) => pc(rate(n,d));
  const pair = (n,d) => n+' / '+d;
  const label = val => val ?? '—';
  const verdictLabels = {
    review:['Review','Review'],
    abstain:['No warning issued','Abstain'],
    empty:['No staged files to review','Not staged']
  };
  put('mode',report.demo?'Demo repository':'Private repository');
  put('footer-history',report.history+' commits inspected · No telemetry');
  $('review').dataset.verdict = report.verdict;
  const verdict = verdictLabels[report.verdict] || verdictLabels.abstain;
  put('verdict',verdict[0]);
  put('verdict-badge',verdict[1]);
  put('reason',report.reason);
  put('engine-label',engine+(automatic?' · auto selection':''));
  const candidateVisible = c!=null;
  $('candidate').hidden = !candidateVisible;
  $('review-header').hidden = candidateVisible && report.verdict==='review';
  $('candidate-item').hidden=!candidateVisible;
  $('no-candidate').hidden=candidateVisible;
  $('back-candidate').hidden=!candidateVisible;
  $('verdict-badge').dataset.status=report.verdict;
  $('candidate-detail').hidden=!ranked||!c?.detail;
  if(!$('candidate-detail').hidden) put('candidate-detail',c.detail);
  if (candidateVisible) {
    put('candidate-label',report.verdict==='review'?'Automatic warning':'Suppressed warning candidate');
    put('candidate-item-path',c.path);
    put('candidate-item-status',report.verdict==='review'?'Review':'Suppressed');
    $('candidate-item').title=c.path;
    put('candidate-path',c.path);
    put('source',c.source);
    put('support',pair(c.support,c.seen));
    put('confidence',pc(c.confidence));
    put('lift',c.lift.toFixed(2)+'×');
    put('candidate-note','Changed together '+c.support+' of '+c.seen+' times.');
    for(const [id,commits] of [['evidence',c.evidence],['counterexamples',c.counterexamples||[]]]) {
      if(!commits.length) put(id,'None in report');
      for(const commit of commits) {
        const badge=document.createElement('code');
        badge.textContent=commit;
        $(id).append(badge);
      }
    }
  }
  function list(id,strings,empty='No files') {
    const target=$(id);
    target.replaceChildren();
    for(const name of strings.length?strings:[empty]) {
      const li=document.createElement('li');
      li.textContent=name;
      target.append(li);
    }
  }
  put('staged-label','Staged files · '+report.staged.length);
  const stagedButtons=[];
  function selectCandidate() {
    $('selected-file').hidden=true;
    $('candidate').hidden=!candidateVisible;
    $('review-header').hidden=candidateVisible&&report.verdict==='review';
    $('candidate-item').setAttribute('aria-pressed',String(candidateVisible));
    stagedButtons.forEach(b=>b.setAttribute('aria-pressed','false'));
  }
  $('candidate-item').onclick=selectCandidate;
  $('back-candidate').onclick=selectCandidate;
  const partial=new Set(report.worktree?report.partial:[]);
  for(const path of report.staged) {
    const li=document.createElement('li'), button=document.createElement('button');
    button.type='button';
    button.className='file-row';
    const name=document.createElement('code');
    name.textContent=path;
    button.append(name);
    if(partial.has(path)) {
      const state=document.createElement('small');
      state.textContent='Partially staged';
      button.append(state);
    }
    button.title=path;
    button.setAttribute('aria-pressed','false');
    button.onclick=()=>{
      if(c&&path===c.source) {
        selectCandidate();
        $('candidate-item').setAttribute('aria-pressed','false');
      }else {
        $('candidate').hidden=true;
        $('review-header').hidden=false;
        $('candidate-item').setAttribute('aria-pressed','false');
        $('selected-file').hidden=false;
        put('selected-path',path);
      }
      stagedButtons.forEach(b=>b.setAttribute('aria-pressed',String(b===button)));
    };
    stagedButtons.push(button);
    li.append(button);
    $('staged').append(li);
  }
  if(!report.staged.length) list('staged',[],'No staged changes.');
  selectCandidate();

  const broken=report.missing?.warnings||[];
  $('missing-panel').hidden=!broken.length;
  for(const entry of broken) {
    const row=document.createElement('li'), path=document.createElement('code');
    path.textContent=entry.path;
    const state=document.createElement('small');
    state.textContent=entry.state;
    const why=document.createElement('p'), importer=document.createElement('code');
    importer.textContent=entry.importer+':'+entry.line;
    why.append('Needed by ',importer,' · '+entry.detail);
    row.append(path,state,why);
    $('missing-paths').append(row);
  }

  // The working tree is direct evidence of changes outside the index, not
  // evidence that those changes belong in this commit. Present it first.
  const local=new Map();
  for(const path of partial) {
    local.set(path,{path,partial:true});
  }
  if(report.worktree) {
    const matches=report.local_matches??(report.review_list||[]);
    for(const entry of matches) {
      if(entry.unstaged&&!local.has(entry.path)) local.set(entry.path,entry);
    }
  }
  $('local-panel').hidden=!local.size;
  if(local.size) {
    put('local-count',local.size+' '+(local.size===1?'path':'paths'));
    for(const entry of local.values()) {
      const row=document.createElement('li'), path=document.createElement('code');
      path.textContent=entry.path;
      const state=document.createElement('small');
      state.textContent=entry.partial?'Partially staged':entry.untracked?'New · untracked':'Unstaged edits';
      row.append(path,state);
      const why=document.createElement('p');
      if(entry.partial) why.textContent='Additional edits to this staged path are not included.';
      else {
        const source=document.createElement('code');
        source.textContent=entry.source;
        why.append('From ',source,' · '+entry.detail);
      }
      row.append(why);
      $('local-paths').append(row);
    }
  }
  if((local.size||broken.length)&&report.verdict==='abstain') {
    put('verdict','No historical warning issued');
  }

  // Keep the manual ranking separate from the single-candidate warning policy.
  // Position conveys rank without presenting a score as a probability.
  const manual=(report.review_list||[]).filter(entry=>
    !local.has(entry.path)&&(report.verdict!=='review' || entry.path!==c?.path || entry.unstaged)
  );
  $('review-list').hidden=!Array.isArray(report.review_list)||!report.staged.length||
    (!manual.length&&(report.verdict==='review'||local.size>0));
  if(!$('review-list').hidden) {
    put('worktree-status',report.worktree?'Unstaged changes checked':'Unstaged changes not checked');
    put('review-list-note',manual.length?
      'Ranked for manual review. These are not warnings or proof of a missing file.':
      'No related paths to check.');
    for(const entry of manual) {
      const row=document.createElement('li');
      const path=document.createElement('code');
      path.textContent=entry.path;
      row.append(path);
      if(report.worktree && entry.unstaged) {
        const status=document.createElement('small');
        status.textContent=entry.untracked?'New file':'Unstaged edits';
        row.append(status);
      }
      const why=document.createElement('p'), source=document.createElement('code');
      source.textContent=entry.source;
      why.append('From ',source,' · '+entry.detail);
      row.append(why);
      $('review-paths').append(row);
    }
  }

  // Every column represents one of the source file's observed commits.
  // The target marker appears only if that candidate changed in the same commit.
  const graph=$('timeline'), nodes=[];
  const timeline=(c?.timeline||[]).slice(-15);
  function svgEl(tag,attrs) {
    const e=document.createElementNS('http://www.w3.org/2000/svg',tag);
    for(const [k,v] of Object.entries(attrs))e.setAttribute(k,String(v));
    return e;
  }
  function selectCommit(entry,button) {
    nodes.forEach(b=>b.setAttribute('aria-pressed',String(b===button)));
    put('commit-heading','Commit '+entry.id);
    put('commit-note',entry.together?'Both paths changed.':'Source changed; candidate did not.');
    const trial=trials.find(t=>t.id===entry.id);
    const files=trial?.files || (entry.together?[c.source,c.path]:[c.source]);
    list('commit-files',files);
    if(!trial) {
      const note=document.createElement('li');
      note.className='empty-note';
      note.textContent='Other changed paths not recorded in this snapshot.';
      $('commit-files').append(note);
    }
    $('commit-open').hidden=!trial;
    $('commit-open').onclick=()=>{
      if(!trial)return;
      openTab('replay');
      $('filter').value='all';
      $('search').value=entry.id;
      filterTable();
      inspect(trial);
    };
  }
  put('timeline-count',timeline.length+' commits');
  if(c && !timeline.length) {
    put('timeline','No timeline in this snapshot.');
    put('commit-note','No selected commit. See commit references below.');
  }
  for(const entry of timeline) {
    const button=document.createElement('button');
    button.type='button';
    button.className='timeline-node';
    button.dataset.together=String(entry.together);
    button.setAttribute('aria-pressed','false');
    button.setAttribute('aria-label',entry.id+(entry.together?': shared change':': source-only change'));
    button.title=entry.id+(entry.together?' · shared change':' · source only');
    const svg=svgEl('svg',{viewBox:'0 0 48 68','aria-hidden':'true'});
    const line=(cls,y,stroke)=>svgEl('path',{class:cls,d:'M0 '+y+' H48',stroke,'stroke-width':1.5,fill:'none'});
    svg.append(line('track source',18,'#788fa6'),line('track candidate',50,'#65323b'));
    if(entry.together)svg.append(svgEl('path',{class:'connection',d:'M24 18 V50',stroke:'#ff4356','stroke-width':2,fill:'none'}));
    svg.append(svgEl('circle',{class:'node source',cx:24,cy:18,r:4.5,fill:'#bcc1ce',stroke:'#181b21','stroke-width':1.5}));
    svg.append(svgEl('circle',{class:entry.together?'node candidate':'node candidate absent',cx:24,cy:50,r:entry.together?4.5:2.5,fill:entry.together?'#ff4356':'#242831',stroke:entry.together?'#181b21':'#65323b','stroke-width':1.5}));
    const hash=document.createElement('span');
    hash.className='commit-short';
    hash.textContent=entry.id.slice(0,5);
    button.append(svg,hash);
    button.onclick=()=>selectCommit(entry,button);
    button.onkeydown=e=>{
      if(!['ArrowLeft','ArrowRight'].includes(e.key))return;
      const i=nodes.indexOf(button)+(e.key==='ArrowLeft'?-1:1);
      if(nodes[i]){e.preventDefault();nodes[i].focus();nodes[i].onclick()}
    };
    graph.append(button);
    nodes.push(button);
  }
  if(nodes.length) nodes.at(-1).onclick();
  put('qualification',report.qualified?'History qualified':'History did not qualify');
  put('gate-title',engine+' warning policy');
  put('selection-note',report.ranked_failures?.length
    ? 'Auto selected Classic because Ranked did not qualify: '+report.ranked_failures.join('; ')+'. Classic passed all historical checks.'
    : automatic ? 'Auto selected '+engine+'.'+(report.qualified?' The historical checks passed.':' The historical checks did not pass.')
    : engine+' warning engine.');
  if(ranked) {
    put('candidate-rule','Automatic candidates need at least one prior co-edit and a combined rank of 0.50 or higher. A single co-edit also needs a name match.');
  }
  $('qualification').dataset.status=report.qualified?'pass':'fail';
  put('coverage','These metrics exclude the manual review list. '+report.eligible+' of '+report.history+' commits were eligible. '+m.controls+
    ' intact controls after warm-up; '+m.trials+' hidden-file trials.');
  const hiddenRate=rate(m.hits,m.trials), precision=rate(m.hits,m.attempts);
  const alarmRate=rate(m.alarms,m.controls), baselineRate=rate(m.baseline_hits,m.trials);
  put('hits',pc(hiddenRate));
  put('hits-count',m.hits+' correct of '+m.trials+' hidden trials');
  put('precision',pc(precision));
  put('precision-count',m.hits+' correct of '+m.attempts+' suggestions');
  put('alarm-rate',pc(alarmRate));
  put('alarm-count',m.alarms+' alerts in '+m.controls+' controls');
  put('baseline',pc(baselineRate));
  put('baseline-count',m.baseline_hits+' correct of '+m.trials+' hidden trials');
  put('model-bar-value',pc(hiddenRate));
  put('baseline-bar-value',pc(baselineRate));
  $('model-bar').style.width=(hiddenRate??0)*100+'%';
  $('baseline-bar').style.width=(baselineRate??0)*100+'%';
  const diff=m.hits-m.baseline_hits;
  put('comparison-note',m.trials===0?'No hidden-file trials available.' :
    diff===0?'The model and baseline recovered the same number of files.' :
    'The model recorded '+Math.abs(diff)+' '+(diff<0?'fewer':'more')+
    (Math.abs(diff)===1?' recovery':' recoveries')+' than the baseline.');
  put('gate',report.qualified?'All historical warning checks passed.':'One or more historical warning checks did not pass. OmitMeter abstains.');
  const checks=[
    ['At least 20 hidden-file trials',m.trials>=20,m.trials],
    ['At least 10 model suggestions',m.attempts>=10,m.attempts],
    ['More recoveries than the baseline',m.hits>m.baseline_hits,m.hits+' vs '+m.baseline_hits],
    ['Precision ≥ 60%',precision===null?null:precision>=.6,pc(precision)],
    ['Intact alert rate ≤ '+pc(report.budget),alarmRate===null?null:alarmRate<=report.budget,pc(alarmRate)]
  ];
  for (const [description,pass,observed] of checks) {
    const item=document.createElement('li');
    item.dataset.status=pass===null?'na':pass?'pass':'fail';
    item.textContent=(pass===null?'— ':pass?'✓ ':'× ')+description+' · '+observed;
    $('gate-tests').append(item);
  }

  const savedBudget=pc(report.budget);
  put('simulation-note','Simulates the saved '+engine+' engine only. Does not select a different engine or change the saved verdict.');
  const slider=$('budget-slider');
  slider.value=Math.round(report.budget*100);
  function simulate() {
    const budget=Number(slider.value)/100;
    put('budget-value',pc(budget));
    put('budget-count',m.alarms+' alerts in '+m.controls+' intact controls ('+pc(alarmRate)+
      '). Saved budget: '+savedBudget+' · Saved verdict: '+report.verdict.toUpperCase()+'.');
    const fail=[];
    if(m.trials<20)fail.push('only '+m.trials+' hidden trials (20 required)');
    if(m.attempts<10)fail.push('only '+m.attempts+' suggestions (10 required)');
    if(m.hits<=m.baseline_hits)fail.push('did not outperform the baseline ('+m.hits+' vs '+m.baseline_hits+')');
    if(precision!==null&&precision<.6)fail.push('hidden precision '+pc(precision)+' is below 60%');
    if(alarmRate!==null&&alarmRate>budget)fail.push('intact alert rate '+pc(alarmRate)+' exceeds '+pc(budget));
    if(!report.staged.length){
      $('budget-result').dataset.status='na';
      put('budget-result','Simulated result: no staged files.');
    }else if(report.staged.length>12){
      $('budget-result').dataset.status='fail';
      put('budget-result','Simulated abstain: staged change exceeds 12 paths.');
    }else if(fail.length){
      $('budget-result').dataset.status='fail';
      put('budget-result','Simulated abstain: '+fail.join('; ')+'.');
    }else if(!c){
      $('budget-result').dataset.status='fail';
      put('budget-result','Simulated abstain: no candidate meets the warning thresholds.');
    }else{
      $('budget-result').dataset.status='pass';
      put('budget-result','Simulated review: all warning checks pass at this budget.');
    }
  }
  slider.oninput=simulate;
  simulate();

  const hiddenStatus=t=>t.hidden==null?'control':t.guess==null?'abstain':t.guess===t.hidden?'hit':'miss';
  const outcomes={control:'Control only',abstain:'Abstained',hit:'Recovered',miss:'Wrong guess'};
  put('trial-count',trials.length+' replay events');
  // Count the full replay, not the filtered page. These are suggestions,
  // not confirmed false positives.
  const alarmCounts=new Map();
  let totalAlarms=0, topPath=null, topCount=0;
  for(const {alarm} of trials) {
    if(alarm==null)continue;
    ++totalAlarms;
    const count=(alarmCounts.get(alarm)??0)+1;
    alarmCounts.set(alarm,count);
    if(count>topCount||(count===topCount&&alarm<topPath)){
      topPath=alarm;
      topCount=count;
    }
  }
  if(totalAlarms){
    put('alarm-summary',topPath+' · '+topCount+' of '+totalAlarms+' extra suggestions');
    $('alarm-summary').hidden=false;
  }
  let page=0, filtered=[];
  const perPage=15;
  function td(row,value,cls='') {
    const cell=document.createElement('td');
    cell.textContent=label(value);
    if(cls)cell.className=cls;
    row.append(cell);
    return cell;
  }
  function hideDetail(){
    $('detail').hidden=true;
  }
  function inspect(t) {
    $('detail').hidden=false;
    put('detail-title','Commit '+t.id);
    const isHidden=t.hidden!=null;
    const result=hiddenStatus(t);
    put('detail-note',outcomes[result]+'. '+(t.alarm==null ?
      'Intact replay issued no suggestion.' :
      'Intact replay issued an extra suggestion, counted as an intact alert.'));
    list('actual-files',t.files);
    list('visible-files',isHidden?t.files.filter(f=>f!==t.hidden):[],
      'No hidden-file trial: a single-file commit.');
    put('detail-hidden',label(t.hidden));
    put('detail-guess',label(t.guess));
    put('detail-baseline',label(t.baseline));
    put('detail-alarm',label(t.alarm));
    $('detail').scrollIntoView?.({block:'nearest'});
  }
  function renderTable() {
    const body=$('events-body');
    body.replaceChildren();
    const start=page*perPage;
    const slice=filtered.slice(start,start+perPage);
    for(const t of slice) {
      const tr=document.createElement('tr');
      td(tr,t.id,'commit');
      td(tr,t.hidden,'path');
      td(tr,t.guess,'path');
      const status=hiddenStatus(t);
      const hidden=td(tr,outcomes[status],'outcome');
      hidden.dataset.status=status;
      const alarm=td(tr,t.alarm==null?'Quiet':'Alert','outcome');
      alarm.dataset.status=t.alarm==null?'quiet':'alarm';
      const cell=td(tr,'');
      const button=document.createElement('button');
      button.type='button';
      button.className='inspect';
      button.textContent='Inspect →';
      button.setAttribute('aria-label','Inspect replay '+t.id);
      button.onclick=()=>inspect(t);
      cell.append(button);
      body.append(tr);
    }
    if(!slice.length) {
      const tr=document.createElement('tr'), cell=td(tr,'No replay events match the current filters.','no-matches');
      cell.colSpan=6;
      body.append(tr);
    }
    put('range',slice.length?(start+1)+'–'+(start+slice.length)+' of '+filtered.length:'0 events');
    $('prev').disabled=page===0;
    $('next').disabled=start+slice.length>=filtered.length;
  }
  function filterTable() {
    const choice=$('filter').value, q=$('search').value.toLowerCase().trim();
    filtered=trials.filter(t=>{
      if(choice==='alarm' && t.alarm==null) return false;
      if(choice==='quiet' && t.alarm!=null) return false;
      if(!['all','alarm','quiet'].includes(choice) && hiddenStatus(t)!==choice) return false;
      return !q||[t.id,t.hidden,t.guess,t.baseline,t.alarm,...t.files].some(s=>s!=null&&s.toLowerCase().includes(q));
    });
    page=0;
    hideDetail();
    renderTable();
  }
  $('filter').onchange=filterTable;
  $('search').oninput=filterTable;
  $('clear-filters').onclick=()=>{
    $('search').value='';
    $('filter').value='all';
    filterTable();
  };
  $('prev').onclick=()=>{if(page>0){--page;hideDetail();renderTable()}};
  $('next').onclick=()=>{if((page+1)*perPage<filtered.length){++page;hideDetail();renderTable()}};
  $('close').onclick=hideDetail;
  filterTable();
})();
