'use strict';
// Generations · Hill climb. Every climb starts from a foundation (no code, or a saved version) and
// can be continued, so its loops form one line. A climb started from a loop of another climb is a
// branch of that line. "at" is a loop counted from the foundation, so every view lines up.
let climbData={runs:[],active:null},climbSelected=null,climbDetail=null,climbLoopOpen=null,climbLine='auto',climbTimer=null,climbWasActive=null;
// Validated against this page's dark surface. A climb keeps its colour: it comes from its position among all climbs.
const CLIMB_COLORS=['#3987e5','#d95926','#199e70','#c98500','#d55181','#008300','#9085e9','#e66767'];
const OUTCOMES={first:['First valid','tag ok','accepted'],improved:['Improved','tag ok','accepted'],tied:['Tied','tag blue','tied'],worse:['Worse','tag','worse'],
  no_code:['No code','tag warn','nocode'],invalid_code:['Invalid code','tag warn','nocode'],duplicate:['Duplicate','tag warn','nocode'],crashed:['Crashed','tag warn','nocode'],
  trial_improved:['Trial improved','tag blue','tied'],trial_tied:['Trial tied','tag','worse'],trial_worse:['Trial worse','tag','worse']};
const OUTCOME_KEY=[['accepted','Accepted · new best'],['tied','Tied the best'],['worse','Scored worse'],['nocode','No usable code or crashed'],['pending','Still to run']];
const STATUS={running:'tag blue',completed:'tag ok',paused:'tag warn',interrupted:'tag warn',stopped:'tag'};
const PHASES={starting:'Starting',prompt:'Building the prompt',model:'Waiting for the model',benchmark:'Running the benchmark'};
const NS='http://www.w3.org/2000/svg';
const svgEl=(tag,attrs={},text)=>{const n=document.createElementNS(NS,tag);for(const [k,v] of Object.entries(attrs))if(v!=null)n.setAttribute(k,v);if(text!=null)n.textContent=text;return n;};
// Each climb is a line E7.2 of an experiment; its loops are E7.2.1, E7.2.2…
const lineName=r=>r.line_label||`Climb ${r.id.slice(-6)}`;
const runName=r=>r.label?`${lineName(r)} · ${r.label}`:lineName(r);
const loopName=(r,loop)=>`${lineName(r)}.${loop}`;
const versionText=(id,number)=>{const v=versionById(id);return v?vShort(v):number?`v${number}`:'—';};
const runById=id=>climbData.runs.find(r=>r.id===id)||null;
// Archived climbs are hidden unless asked for; a running climb is always shown.
// Several climbs can run side by side; their benchmarks take turns on this machine.
const runningIds=()=>climbData.running||(climbData.active?[climbData.active]:[]);
const isRunning=id=>runningIds().includes(id);
const visibleRuns=()=>$('climb-show-archived').checked?climbData.runs:climbData.runs.filter(r=>!r.archived_at||isRunning(r.id));
const climbScore=s=>s&&s.solved!=null?`${s.solved}/${s.cases??10} · ${fmt(s.total_moves)}`:'—';
const atRange=r=>r.loops_requested?`${loopName(r,1)}–${loopName(r,r.loops_requested)}`:'—';
function climbColor(run){const order=[...climbData.runs].sort((a,b)=>a.created_at.localeCompare(b.created_at));return CLIMB_COLORS[Math.max(0,order.findIndex(r=>r.id===run.id))%CLIMB_COLORS.length];}
function modelText(m){return [m.model,m.thinking==='off'?'thinking off':m.thinking==='on'?'thinking on':null,m.max_tokens?`max ${fmt(m.max_tokens)} tokens`:null,m.thinking_budget?`think ${fmt(m.thinking_budget)}`:null].filter(Boolean).join(' · ');}
function foundationText(start){
  if(!start||start.kind!=='version')return 'No code';
  const v=versionById(start.version_id);return v?vShort(v):start.version_number?`v${start.version_number}`:'a saved version';
}
function startText(run){
  if(run.origin_text)return run.origin_text.replace(/^from /,'');
  if(run.parent){const p=runById(run.parent.run_id);return p?loopName(p,run.parent.loop):foundationText(run.start);}
  return run.start.kind==='version'?`${foundationText(run.start)} (saved version)`:'No code';
}
// How each loop runs. The same controls appear in the new-climb and continue forms.
const PROCESS_OFF={repair:false,edit_mode:false,compact_history:false,confirm_margin_seconds:0,samples:1,escalation:false,escalate_temperature:false,trial_loops:0,exploration_map:false,brief_tie:false,sample_temperatures:[],tie_diff_lines:80};
const processBox=name=>document.querySelector(`[data-process="${name}"]`);
function readProcess(box){
  const q=n=>box.querySelector(`[data-p="${n}"]`),margin=Number(q('margin').value);
  if(q('confirm').checked&&!(margin>0&&margin<=60))throw new Error('Seconds from the time limit must be more than 0 and at most 60.');
  const samples=q('multi').checked?Number(q('samples').value):1,trial=q('trial').checked?Number(q('trial_loops').value):0;
  if(!(Number.isInteger(samples)&&samples>=1&&samples<=8))throw new Error('Samples per loop must be a whole number from 1 to 8.');
  if(!(Number.isInteger(trial)&&trial>=0&&trial<=20))throw new Error('Trial loops must be a whole number from 1 to 20.');
  const tieLines=Number(q('tie_diff_lines').value);
  if(!(Number.isInteger(tieLines)&&tieLines>=0&&tieLines<=400))throw new Error('Tie difference lines must be a whole number from 0 to 400; 0 never shows it.');
  const spread=q('spread').checked?q('temperatures').value.split(',').map(t=>t.trim()).filter(Boolean).map(Number):[];
  if(q('spread').checked&&(spread.length!==samples||spread.some(t=>!(t>=0&&t<=1.5))))throw new Error(`Give one temperature from 0 to 1.5 per sample (${samples}), separated by commas.`);
  return {repair:q('repair').checked,edit_mode:q('edit_mode').checked,compact_history:q('compact_history').checked,confirm_margin_seconds:q('confirm').checked?margin:0,
    samples,escalation:q('escalation').checked,escalate_temperature:q('escalation').checked&&q('escalate_temperature').checked,trial_loops:trial,
    exploration_map:q('exploration_map').checked,brief_tie:q('brief_tie').checked,sample_temperatures:spread,tie_diff_lines:tieLines};
}
function fillProcess(box,p){
  p={...PROCESS_OFF,...(p||{})};const q=n=>box.querySelector(`[data-p="${n}"]`);
  q('repair').checked=p.repair;q('edit_mode').checked=p.edit_mode;q('compact_history').checked=p.compact_history;
  q('confirm').checked=p.confirm_margin_seconds>0;if(p.confirm_margin_seconds>0)q('margin').value=p.confirm_margin_seconds;
  q('multi').checked=p.samples>1;if(p.samples>1)q('samples').value=p.samples;
  q('escalation').checked=p.escalation;q('escalate_temperature').checked=p.escalate_temperature;
  q('trial').checked=p.trial_loops>0;if(p.trial_loops>0)q('trial_loops').value=p.trial_loops;
  q('exploration_map').checked=p.exploration_map;q('brief_tie').checked=p.brief_tie;q('tie_diff_lines').value=p.tie_diff_lines;
  q('spread').checked=p.sample_temperatures.length>0;if(p.sample_temperatures.length)q('temperatures').value=p.sample_temperatures.join(', ');
}
function processText(p){
  p={...PROCESS_OFF,...(p||{})};
  return [p.repair&&'quick check and repair',p.confirm_margin_seconds>0&&`close calls re-checked (${p.confirm_margin_seconds} s)`,p.edit_mode&&'edits to the best',p.compact_history&&'compact history',
    p.samples>1&&`best of ${p.samples} samples`,p.sample_temperatures.length>0&&`sample temperatures ${p.sample_temperatures.join(', ')}`,p.escalation&&(p.escalate_temperature?'escalating invitations and temperature':'escalating invitations'),p.trial_loops>0&&`${p.trial_loops}-loop trials`,p.exploration_map&&'exploration map',p.brief_tie&&(p.tie_diff_lines===0?'brief ties without their difference':p.tie_diff_lines!==80?`brief ties (difference up to ${p.tie_diff_lines} lines)`:'brief ties')].filter(Boolean).join(', ')||'no quick check, re-check or edits';
}
const sameProcess=(a,b)=>Object.keys(PROCESS_OFF).every(k=>JSON.stringify(({...PROCESS_OFF,...a})[k])===JSON.stringify(({...PROCESS_OFF,...b})[k]));
function loopNotes(r){ // What happened to a loop's code beyond the plain prompt -> reply -> benchmark.
  const rep=r.repair||{},c=r.confirmation,ch=r.change||{};
  return [ch.kind==='edit'&&(ch.lines_changed!=null?`edited the best (${ch.lines_changed} line${ch.lines_changed===1?'':'s'})`:'edits could not be applied'),ch.kind==='rewrite'&&r.process?.edit_mode&&'whole module',
    rep.used==='repaired'&&'repaired after the quick check',rep.triggered&&rep.used!=='repaired'&&'repair not used',
    c&&(c.passed?'close call, confirmed by a re-check':'close call, not confirmed by a re-check'),
    r.escalation_level>1&&`invitation level ${r.escalation_level}`,r.temperature!=null&&r.escalation_level>0&&r.process?.escalate_temperature&&`temperature ${r.temperature}`,
    r.samples&&`best of ${r.samples.length} samples (sample ${r.sample}: ${r.samples.map(x=>(x.score?`${x.score.solved}/${x.score.cases}`:(OUTCOMES[x.outcome]?.[0]||x.outcome).toLowerCase())+(r.process?.sample_temperatures?.length&&x.temperature!=null?` at ${x.temperature}`:'')).join(', ')})`,
    r.trial&&`trial ${r.trial.attempt} of ${r.trial.of}, from ${r.trial.from_loop}`,r.trial_started&&`started a ${r.trial_started.loops}-loop trial (similarity ${r.trial_started.similarity})`].filter(Boolean);
}
let processFilledFor=null;
const climbPicked=new Set(); // Climbs ticked in the table, for archiving or deleting several at once.
function climbNote(id,text,error=false){const n=$(id);n.textContent=text;n.className=error?'error-text':'note';}

// Lines: climbs grouped by the foundation they descend from, in tree order.
function lines(){
  const groups=new Map();
  for(const run of [...visibleRuns()].sort((a,b)=>a.created_at.localeCompare(b.created_at))){if(!groups.has(run.root_id))groups.set(run.root_id,[]);groups.get(run.root_id).push(run);}
  return [...groups.entries()].map(([root,runs])=>({root:runById(root)||runs[0],runs:treeOrder(runs),latest:runs.reduce((a,r)=>r.created_at>a?r.created_at:a,'')})).sort((a,b)=>b.latest.localeCompare(a.latest));
}
function treeOrder(runs){
  const out=[],visit=(run,depth)=>{out.push({run,depth});runs.filter(r=>r.parent?.run_id===run.id).sort((a,b)=>a.offset-b.offset||a.created_at.localeCompare(b.created_at)).forEach(r=>visit(r,depth+1));};
  runs.filter(r=>!r.parent||!runs.some(o=>o.id===r.parent.run_id)).forEach(r=>visit(r,0));
  return out;
}
function shownLine(){
  const all=lines();if(!all.length)return null;
  if(climbLine==='all')return {all:true,runs:all.flatMap(l=>l.runs)};
  const want=climbLine!=='auto'?climbLine:runById(climbData.active||climbSelected)?.root_id;
  return all.find(l=>l.root.id===want)||all[0];
}

// Data
async function climbRefresh(){
  climbData=await getJSON('/api/climbs');
  if(!visibleRuns().some(r=>r.id===climbSelected))climbSelected=climbData.active||visibleRuns()[0]?.id||null;
  if(climbSelected)climbDetail=await getJSON('/api/climb/'+climbSelected).catch(()=>null);
  renderClimbStatus();renderLines();renderClimbDetail();
  $('climb-dir').textContent=climbData.directory?`Records: ${climbData.directory}`:'';
  if(!climbData.runs.length&&$('climb-new').hidden)openNewClimb(null,false);
  const nowRunning=runningIds().join();
  if(climbWasActive&&climbWasActive!==nowRunning)loadLab().catch(()=>{}); // New versions belong on the other screens.
  climbWasActive=nowRunning;
  clearTimeout(climbTimer);climbTimer=nowRunning?setTimeout(()=>climbRefresh().catch(()=>{}),2500):null;
}
async function climbAction(path,payload,statusId='continue-status'){
  try{await api(path,payload);await climbRefresh();return true;}catch(error){climbNote(statusId,error.message,true);return false;}
}
function selectClimb(id,scroll=true){
  climbSelected=id;climbLoopOpen=null;$('climb-loop-view').replaceChildren();
  if(climbLine!=='all')climbLine='auto';
  climbRefresh().then(()=>{if(scroll)$('climb-detail').scrollIntoView({behavior:'smooth',block:'start'});}).catch(()=>{});
}

// Live status
function renderClimbStatus(){
  const box=$('climb-status'),runs=runningIds().map(runById).filter(Boolean);box.hidden=!runs.length;box.replaceChildren();
  for(const run of runs)box.append(statusRow(run));
}
function statusRow(run){
  const p=run.progress||{},phase=PHASES[p.phase]||'Working',loop=p.loop||run.loops_done+1;
  const detail=p.phase==='benchmark'&&p.done!=null?` · ${p.done} of ${lab.bench.cases.length||'?'} problems`:'';
  const row=el('div',{class:'climb-status-row'});
  row.append(...[el('span',{class:'climb-status-text'},el('i',{class:'swatch',style:`background:${climbColor(run)}`}),el('b',{text:`${runName(run)} · loop ${loopName(run,loop)} (${loop} of ${run.loops_requested})`}),
      el('span',{class:'muted',text:` · ${p.note||phase+detail}`})),
    el('span',{class:'track wide'},el('span',{class:'fill',style:`width:${Math.round(run.loops_done/run.loops_requested*100)}%`})),
    run.id!==climbSelected&&el('button',{type:'button',text:'Open',onclick:()=>selectClimb(run.id)}),
    el('button',{type:'button',text:'End at loop…',title:'Finish sooner: the loop in progress always finishes',onclick:()=>finishAt(run)}),
    el('button',{type:'button',text:'Stop',onclick:()=>climbAction('/api/climb-stop',{run_id:run.id})})].filter(Boolean));
  return row;
}
// Ending sooner only lowers the loop count; the loop in progress finishes and is kept.
function finishAt(run){
  const first=run.loops_done+1,last=run.loops_requested-1;
  if(first>last){alert('This climb is already on its last loop.');return;}
  const answer=prompt(`End ${runName(run)} after which loop? (${first} to ${last}; now ${run.loops_requested})`,String(first));
  if(answer===null)return;
  const n=Number(answer.trim());
  if(!Number.isInteger(n)||n<first||n>last){alert(`Enter a whole number from ${first} to ${last}.`);return;}
  climbAction('/api/climb-finish-at',{run_id:run.id,last_loop:n});
}

// The line card: picker, timeline, charts and table
function renderLines(){
  const all=lines(),pick=$('lineage-pick'),line=shownLine(),archived=climbData.runs.filter(r=>r.archived_at).length;
  $('climb-archived-count').textContent=archived;$('climb-archived-row').hidden=!archived;
  pick.replaceChildren(...all.map(l=>new Option(`From ${foundationText(l.root.start)} · ${new Date(l.root.created_at).toLocaleDateString(undefined,{month:'short',day:'numeric'})} · ${l.runs.length} climb${l.runs.length>1?'s':''}`,l.root.id)),
    ...(all.length>1?[new Option('All lines','all')]:[]));
  pick.closest('label').hidden=all.length<2;
  if(line)pick.value=line.all?'all':line.root.id;
  const runs=line?line.runs:[];
  $('lineage-title').textContent=!line?'Climbs':line.all?'All climbs':`Line from ${foundationText(line.root.start)}`;
  const longest=runs.reduce((m,{run})=>Math.max(m,run.offset+run.loops_done),0);
  $('lineage-sub').textContent=!line?'No climbs yet. Start one from no code, or from any saved version.':
    line.all?'Each climb is placed at the loop where it starts.':`${runs.length} climb${runs.length>1?'s':''} · ${longest} loop${longest===1?'':'s'} from the starting point so far. A climb that starts from another climb’s loop continues its line from there.`;
  renderTimeline(runs);renderClimbCharts(runs.map(r=>r.run));renderClimbTable(runs);
}
function renderClimbTable(rows){
  const body=$('climb-runs');body.replaceChildren();
  for(const {run,depth} of rows){
    const best=run.best?.score;
    const running=isRunning(run.id);
    body.append(el('tr',{class:'clickable'+(run.id===climbSelected?' selected':''),tabindex:0,onclick:()=>selectClimb(run.id),onkeydown:e=>{if(e.key==='Enter')selectClimb(run.id);}},
      el('td',{class:'sel',onclick:e=>e.stopPropagation()},el('input',{type:'checkbox',checked:climbPicked.has(run.id),disabled:running,'aria-label':`Select ${runName(run)}`,
        title:running?'Stop this climb before archiving or deleting it':null,onchange:e=>{e.target.checked?climbPicked.add(run.id):climbPicked.delete(run.id);renderBulk(rows);}})),
      el('td',{},el('span',{class:'run-name',style:`padding-left:${depth*16}px`},depth?el('span',{class:'muted',text:'↳ '}):null,el('i',{class:'swatch',style:`background:${climbColor(run)}`}),el('b',{text:runName(run)})),
        el('small',{class:'muted block',style:`padding-left:${depth*16+16}px`,text:new Date(run.created_at).toLocaleString()})),
      el('td',{class:'muted',text:startText(run)}),
      el('td',{class:'num mono',text:atRange(run)},el('small',{class:'muted block',text:`${run.loops_done} of ${run.loops_requested} done · ${limitOf(run)} s limit`})),
      el('td',{class:'muted',text:modelText(run)}),
      el('td',{title:run.pause_reason||''},el('span',{class:STATUS[run.status]||'tag',text:run.status}),run.archived_at&&el('span',{class:'tag',text:'archived'})),
      el('td',{class:'num mono',text:best?climbScore(best):'—'}),el('td',{class:'num mono',text:run.domain_term_loops})));
  }
  if(!rows.length)body.append(el('tr',{},el('td',{colspan:8,class:'muted',text:'No climbs yet.'})));
  renderBulk(rows);
}
function renderBulk(rows){
  for(const id of [...climbPicked])if(!runById(id)||isRunning(id))climbPicked.delete(id);
  const picked=[...climbPicked].map(runById),shown=rows.map(r=>r.run).filter(r=>!isRunning(r.id)),all=$('climb-select-all');
  all.checked=shown.length>0&&shown.every(r=>climbPicked.has(r.id));all.indeterminate=!all.checked&&shown.some(r=>climbPicked.has(r.id));
  $('climb-bulk').hidden=!picked.length;
  $('climb-bulk-count').textContent=`${picked.length} climb${picked.length===1?'':'s'} selected`;
  $('climb-bulk-archive').hidden=!picked.some(r=>!r.archived_at);$('climb-bulk-unarchive').hidden=!picked.some(r=>r.archived_at);
}
// Move: bundle climbs and everything about them into a zip outside the app, then remove them here.
const MOVE_DIR='algorithm54.moveDir';
async function moveClimbs(runs){
  const loops=runs.reduce((n,r)=>n+r.loops_done,0),names=runs.map(r=>`• ${runName(r)} (${r.loops_done} loop${r.loops_done===1?'':'s'})`).join('\n');
  let last;try{last=localStorage.getItem(MOVE_DIR);}catch{}
  const destination=prompt(`Move ${runs.length===1?'this climb':`these ${runs.length} climbs`} out of the app?\n\n${names}\n\nOne zip file gets ${loops} loop folder${loops===1?'':'s'}, their model call logs, the versions they saved with their code, benchmark reports and head-to-head results, and a manifest. After the zip is checked, all of it is removed from the app.\n\nFolder for the zip file:`,last||climbData?.export_directory||'');
  if(destination===null)return;
  climbNote('climb-dir-status','Bundling and moving…');
  try{const r=await api('/api/climb-move',{run_ids:runs.map(x=>x.id),destination:destination.trim()||null});
    try{if(destination.trim())localStorage.setItem(MOVE_DIR,destination.trim());}catch{}
    for(const id of r.deleted)climbPicked.delete(id);if(r.deleted.includes(climbSelected)){climbSelected=null;climbDetail=null;}await climbRefresh();await Promise.all([loadLab(),refresh()]);
    const n=(x,w)=>`${x} ${w}${x===1?'':'s'}`;
    climbNote('climb-dir-status',`Moved ${n(r.deleted.length,'climb')} (${n(r.loops,'loop')}, ${n(r.versions,'version')}) to ${r.moved_to} (${(r.bytes/1048576).toFixed(1)} MB). They are no longer in the app.`);}
  catch(error){climbNote('climb-dir-status',error.message,true);}
}
async function deleteClimbs(runs){
  const loops=runs.reduce((n,r)=>n+r.loops_done,0),names=runs.map(r=>`• ${runName(r)} (${r.loops_done} loop${r.loops_done===1?'':'s'})`).join('\n');
  const ok=confirm(`Delete ${runs.length===1?'this climb':`these ${runs.length} climbs`} for good?\n\n${names}\n\nThis removes ${loops} loop folder${loops===1?'':'s'} (prompts, replies, thinking, code and benchmark copies) and their model call logs, plus every version they saved with its benchmark and head-to-head results.\n\nThis cannot be undone.`);
  if(!ok)return;
  try{const r=await api('/api/climb-delete',{run_ids:runs.map(x=>x.id)});
    for(const id of r.deleted)climbPicked.delete(id);if(r.deleted.includes(climbSelected)){climbSelected=null;climbDetail=null;}await climbRefresh();await Promise.all([loadLab(),refresh()]);
    const n=(x,w)=>`${x} ${w}${x===1?'':'s'}`;
    climbNote('climb-dir-status',`Deleted ${n(r.deleted.length,'climb')}: ${n(r.loops,'loop')}, ${n(r.model_logs,'model log')}, ${n(r.versions,'version')}, ${n(r.benchmark_reports,'benchmark report')} and ${n(r.head_to_head_runs,'head-to-head result')}.`);}
  catch(error){climbNote('climb-dir-status',error.message,true);}
}
async function archiveClimbs(runs,archived){
  try{await api('/api/climb-archive',{run_ids:runs.map(r=>r.id),archived});climbPicked.clear();await climbRefresh();
    climbNote('climb-dir-status',`${archived?'Archived':'Unarchived'} ${runs.length} climb${runs.length===1?'':'s'}.${archived&&!$('climb-show-archived').checked?' Tick “Show archived” to see them.':''}`);}
  catch(error){climbNote('climb-dir-status',error.message,true);}
}
$('climb-select-all').onchange=()=>{const line=shownLine(),runs=(line?line.runs:[]).map(r=>r.run).filter(r=>!isRunning(r.id));
  for(const r of runs)$('climb-select-all').checked?climbPicked.add(r.id):climbPicked.delete(r.id);renderLines();};
$('climb-bulk-archive').onclick=()=>archiveClimbs([...climbPicked].map(runById).filter(r=>!r.archived_at),true);
$('climb-bulk-unarchive').onclick=()=>archiveClimbs([...climbPicked].map(runById).filter(r=>r.archived_at),false);
$('climb-bulk-delete').onclick=()=>deleteClimbs([...climbPicked].map(runById));
$('climb-bulk-move').onclick=()=>moveClimbs([...climbPicked].map(runById));
$('climb-bulk-clear').onclick=()=>{climbPicked.clear();renderLines();};

// Timeline: one row per climb, one cell per loop, placed by loop from the starting point.
function renderTimeline(rows){
  const box=$('climb-timeline');box.replaceChildren();if(!rows.length)return;
  const maxAt=Math.max(4,...rows.map(({run})=>run.offset+run.loops_requested));
  const RH=26,T=22,B=22,L=8,R=12,W=1000,H=T+rows.length*RH+B,G=200;
  // Column 0 is the starting point; loop n sits in column n.
  const x=at=>G+(at+0.5)/(maxAt+1)*(W-G-R),cw=Math.max(2,(W-G-R)/(maxAt+1)-2);
  const svg=svgEl('svg',{viewBox:`0 0 ${W} ${H}`,class:'timeline',role:'img','aria-label':'Each climb’s loops, placed by loop from the starting point'});
  const rowY=new Map(rows.map(({run},i)=>[run.id,T+i*RH+RH/2]));
  for(const at of axisTicks(maxAt))svg.append(svgEl('line',{x1:x(at),x2:x(at),y1:T-4,y2:H-B,class:'grid'}),svgEl('text',{x:x(at),y:H-6,'text-anchor':'middle',class:'tick'},String(at)));
  svg.append(svgEl('text',{x:W-R,y:12,'text-anchor':'end',class:'tick'},'Loop from the starting point'));
  rows.forEach(({run,depth})=>{
    const y=rowY.get(run.id),color=climbColor(run);
    svg.append(svgEl('circle',{cx:L+5+depth*10,cy:y,r:4,fill:color}),svgEl('text',{x:L+14+depth*10,y:y+4,class:'row-label'},clip(runName(run),16-depth)));
    if(run.parent&&rowY.has(run.parent.run_id)){ // The branch leaves its parent's row at the loop it started from.
      const px=x(run.offset)+cw/2,py=rowY.get(run.parent.run_id);
      svg.append(svgEl('path',{d:`M${px} ${py+6}V${y}H${x(run.offset+1)-cw/2-1}`,class:'branch',stroke:color}));
    }else svg.append(svgEl('path',{d:`M${x(run.offset)} ${y-6}l6 6l-6 6l-6-6z`,class:'start-mark'}),svgEl('text',{x:x(run.offset)-10,y:y+4,'text-anchor':'end',class:'foundation'},foundationText(run.start)));
    const done=new Map(run.points.map(p=>[p.loop,p]));
    for(let loop=1;loop<=run.loops_requested;loop++){
      const p=done.get(loop),kind=p?OUTCOMES[p.outcome]?.[2]||'worse':'pending',current=!p&&isRunning(run.id)&&loop===run.loops_done+1;
      const cell=svgEl('rect',{x:x(run.offset+loop)-cw/2,y:y-8,width:cw,height:16,rx:Math.min(3,cw/3),class:`cell ${kind}${current?' current':''}${climbSelected===run.id&&climbLoopOpen===loop?' open':''}`});
      cell.dataset.run=run.id;cell.dataset.loop=loop;svg.append(cell);
      if(p?.repaired||p?.confirmed!=null)svg.append(svgEl('circle',{cx:x(run.offset+loop)+cw/2-1,cy:y-8,r:2.6,class:p.repaired?'repair-dot':p.confirmed?'confirm-dot':'unconfirmed-dot'}));
    }
    for(const s of run.segments.slice(1)){ // A continuation: a marker where the new stretch of loops begins.
      const sx=x(run.offset+s.first_loop)-cw/2-1.5;svg.append(svgEl('line',{x1:sx,x2:sx,y1:y-12,y2:y+12,class:'segment-mark'}));
    }
  });
  const tip=el('div',{class:'climb-tip',hidden:true});
  svg.onmousemove=event=>{
    const cell=event.target.closest?.('rect.cell');if(!cell){tip.hidden=true;return;}
    const run=runById(cell.dataset.run),loop=Number(cell.dataset.loop),p=run.points.find(q=>q.loop===loop);
    tip.replaceChildren(el('b',{text:`${loopName(run,loop)}${run.label?` · ${run.label}`:''}`}),el('span',{text:p?`${OUTCOMES[p.outcome]?.[0]||p.outcome}${p.solved!=null?` · ${p.solved}/10 · ${fmt(p.total_moves)} moves`:''}${p.version_number?` · v${p.version_number}`:''}${p.change==='edit'?' · edited the best':''}${p.repaired?' · repaired':p.repair_tried?' · repair not used':''}${p.confirmed!=null?(p.confirmed?' · close call confirmed':' · close call not confirmed'):''}`:isRunning(run.id)&&loop===run.loops_done+1?'Running now':'Still to run'}));
    placeTip(tip,box,event);
  };
  svg.onmouseleave=()=>{tip.hidden=true;};
  svg.onclick=event=>{const cell=event.target.closest?.('rect.cell');if(!cell)return;const run=runById(cell.dataset.run),loop=Number(cell.dataset.loop);
    if(climbSelected!==run.id){climbSelected=run.id;climbRefresh().then(()=>{if(run.points.some(p=>p.loop===loop))showClimbLoop(run.id,loop);}).catch(()=>{});}
    else if(run.points.some(p=>p.loop===loop))showClimbLoop(run.id,loop);};
  box.append(svg,tip,el('div',{class:'climb-legend'},...OUTCOME_KEY.map(([k,t])=>el('span',{},el('i',{class:'cell-key '+k}),t)),el('span',{},el('i',{class:'start-key'}),'Starting point'),el('span',{},el('i',{class:'mark-key'}),'Continued here'),el('span',{},el('i',{class:'dot-key',style:'background:#f2c76b'}),'Repaired'),el('span',{},el('i',{class:'dot-key',style:'background:#bef0ce'}),'Close call confirmed'),el('span',{},el('i',{class:'dot-key',style:'background:#e07a6f'}),'Close call not confirmed')));
}
function axisTicks(max){const step=[1,2,5,10,20,25,50,100,200,250,500].find(s=>max/s<=10)||Math.ceil(max/10);const out=[];for(let v=step;v<=max;v+=step)out.push(v);if(step>1)out.unshift(1);return out;}
function clip(text,n){return text.length>n?text.slice(0,n-1)+'…':text;}
function placeTip(tip,box,event){
  tip.hidden=false;const r=box.getBoundingClientRect(),left=event.clientX-r.left,top=event.clientY-r.top;
  tip.style.left=`${left>r.width/2?left-tip.offsetWidth-12:left+12}px`;tip.style.top=`${Math.max(0,top-tip.offsetHeight-8)}px`;
}

// Charts: best so far (step line) and every scored attempt (dots), two measures in two charts.
function renderClimbCharts(runs){
  const box=$('climb-charts');box.replaceChildren();
  const shown=runs.filter(r=>r.curve.some(c=>c.solved!=null)||r.points.some(p=>p.solved!=null));
  if(!shown.length){box.append(el('p',{class:'note',text:'Score charts appear once a climb has a valid solver.'}));return;}
  const maxAt=Math.max(4,...runs.map(r=>r.offset+r.loops_requested));
  box.append(climbChart(shown,maxAt,'Hidden problems solved · higher is better','solved'),climbChart(shown,maxAt,'Total moves · lower is better','total_moves'));
  box.append(el('div',{class:'climb-legend'},...shown.map(r=>el('span',{},el('i',{style:`background:${climbColor(r)}`}),runName(r))),
    el('span',{},el('i',{class:'dot-key'}),'Attempt that was not kept'),el('span',{},el('i',{class:'dot-key filled'}),'Attempt that became the best')));
}
function climbChart(runs,maxAt,title,key){
  const W=520,H=190,L=56,R=12,T=12,B=26;
  const values=runs.flatMap(r=>[...r.curve,...r.points].map(c=>c[key]).filter(v=>v!=null));
  let lo=0,hi,step;
  if(key==='solved'){hi=Math.max(1,...runs.flatMap(r=>r.curve.map(c=>c.cases||10)));step=hi%5===0?hi/5:Math.ceil(hi/4);}
  else{ // Zoom to the values (a line chart need not start at zero), on round steps.
    const min=Math.min(...values),max=Math.max(1,...values),span=Math.max(max-(min>max*0.4?min:0),1);
    step=[1,2,2.5,5,10].map(m=>m*10**Math.floor(Math.log10(span/4))).find(s=>span/s<=5);
    lo=min>max*0.4?Math.floor(min/step)*step:0;hi=Math.max(lo+step,Math.ceil(max/step)*step);
  }
  const x=at=>L+at/maxAt*(W-L-R),y=v=>T+(1-(v-lo)/(hi-lo))*(H-T-B);
  const svg=svgEl('svg',{viewBox:`0 0 ${W} ${H}`,class:'climb-chart',role:'img','aria-label':title});
  for(let v=lo;v<=hi+1e-9;v+=step)svg.append(svgEl('line',{x1:L,x2:W-R,y1:y(v),y2:y(v),class:v===lo?'axis':'grid'}),svgEl('text',{x:L-8,y:y(v)+4,'text-anchor':'end',class:'tick'},fmt(Math.round(v))));
  for(const at of axisTicks(maxAt))svg.append(svgEl('text',{x:x(at),y:H-8,'text-anchor':'middle',class:'tick'},String(at)));
  for(const run of runs){
    const color=climbColor(run),curve=run.curve.filter(c=>c[key]!=null);
    if(run.parent){ // Join the branch to its parent's best at the loop it started from.
      const parent=runById(run.parent.run_id),from=parent?.curve.filter(c=>c.at<=run.offset&&c[key]!=null).at(-1);
      if(from&&curve[0])svg.append(svgEl('path',{d:`M${x(from.at)} ${y(from[key])}V${y(curve[0][key])}`,stroke:color,class:'join'}));
    }
    if(curve.length){
      let d=`M${x(curve[0].at)} ${y(curve[0][key])}`;for(const c of curve.slice(1))d+=`H${x(c.at)}V${y(c[key])}`;
      if(run.status==='running')d+=`H${x(run.offset+run.loops_done+0.5)}`;
      svg.append(svgEl('path',{d,fill:'none',stroke:color,'stroke-width':2,'stroke-linejoin':'round'}));
    }
    for(const p of run.points.filter(p=>p[key]!=null)){
      const kept=OUTCOMES[p.outcome]?.[2]==='accepted';
      svg.append(svgEl('circle',{cx:x(p.at),cy:y(p[key]),r:kept?4.5:3.5,fill:kept?color:'var(--panel)',stroke:kept?'var(--panel)':color,'stroke-width':kept?2:1.5}));
    }
  }
  const guide=svgEl('line',{y1:T,y2:H-B,class:'guide',visibility:'hidden'});svg.append(guide);
  const tip=el('div',{class:'climb-tip',hidden:true}),wrap=el('figure',{class:'climb-figure'},el('figcaption',{text:title}),svg,tip);
  svg.onmousemove=event=>{
    const r=svg.getBoundingClientRect(),at=Math.max(0,Math.min(maxAt,Math.round(((event.clientX-r.left)/r.width*W-L)/(W-L-R)*maxAt)));
    guide.setAttribute('x1',x(at));guide.setAttribute('x2',x(at));guide.setAttribute('visibility','visible');
    const lines=runs.map(run=>{
      if(at<run.offset||at>run.offset+run.loops_done)return null;
      const best=run.curve.filter(c=>c.at<=at&&c[key]!=null).at(-1),p=run.points.find(q=>q.at===at);
      const attempt=p?(p[key]!=null?` · this loop ${fmt(p[key])} (${OUTCOMES[p.outcome][0].toLowerCase()})`:` · this loop: ${OUTCOMES[p.outcome][0].toLowerCase()}`):'';
      return el('span',{},el('i',{style:`background:${climbColor(run)}`}),`${runName(run)}: best ${best?fmt(best[key]):'none yet'}${attempt}`);
    }).filter(Boolean);
    if(!lines.length){tip.hidden=true;return;}
    tip.replaceChildren(el('b',{text:at?`Loop ${at}`:'Starting point'}),...lines);placeTip(tip,wrap,event);
  };
  svg.onmouseleave=()=>{guide.setAttribute('visibility','hidden');tip.hidden=true;};
  return wrap;
}

// The selected climb
function renderClimbDetail(){
  const d=climbDetail,box=$('climb-detail');box.hidden=!d;if(!d)return;
  const running=isRunning(d.id),o=d.options;
  $('climb-detail-title').replaceChildren(el('i',{class:'swatch',style:`background:${climbColor(d)}`}),`${runName(d)} `,el('span',{class:STATUS[d.status]||'tag',text:d.status}),
    d.archived_at?' ':null,d.archived_at?el('span',{class:'tag',text:'archived'}):null);
  $('climb-detail-note').textContent=[`${limitOf(d)} s per problem`,`starts from ${startText(d)}`,`loops ${atRange(d)}`,o.include_attempts?'attempt summaries on':'attempt summaries off',
    o.include_examples?'examples on':'examples off',o.inherit_history?'carries its line’s history':null,o.stagnation_after?`creativity invited after ${o.stagnation_after} without improvement`:'creativity invitation off',
    processText(d.process),d.pause_reason].filter(Boolean).join(' · ');
  if(processFilledFor!==d.id){fillProcess(processBox('continue'),d.process);processFilledFor=d.id;}
  $('continue-process').disabled=running;
  const left=d.loops_requested-d.loops_done,canResume=!running&&!d.archived_at&&left>0&&['paused','interrupted','stopped'].includes(d.status);
  $('climb-detail-actions').replaceChildren(...[
    running&&el('button',{type:'button',text:'End at loop…',onclick:()=>finishAt(runById(d.id)||d)}),
    running&&el('button',{type:'button',text:'Stop',onclick:()=>climbAction('/api/climb-stop',{run_id:d.id})}),
    canResume&&el('button',{type:'button',text:`Resume (${left} loop${left>1?'s':''} left)`,onclick:()=>climbAction('/api/climb-resume',{run_id:d.id})}),
    d.best?.version_id&&el('button',{type:'button',text:`New climb from its best (${versionText(d.best.version_id,d.best.version_number)})`,onclick:()=>openNewClimb(d.best.version_id)}),
    !running&&'archived_at' in d&&el('button',{type:'button',text:d.archived_at?'Unarchive':'Archive',title:d.archived_at?'Show this climb again':'Hide this climb from the lists. Nothing is removed; you can unarchive it.',
      onclick:()=>climbAction('/api/climb-archive',{run_id:d.id,archived:!d.archived_at})}),
    !running&&'archived_at' in d&&el('button',{type:'button',text:'Move…',title:'Bundle into a zip file outside the app, then remove from the app',onclick:()=>moveClimbs([runById(d.id)||d])}),
    !running&&'archived_at' in d&&el('button',{type:'button',class:'danger',text:'Delete…',onclick:()=>deleteClimbs([runById(d.id)||d])})].filter(Boolean));
  $('climb-segments').replaceChildren(...d.segments.map((s,i)=>el('span',{class:'segment'},el('b',{text:`Loops ${loopName(d,s.first_loop)}–${loopName(d,s.last_loop)}`}),
    ` ${i?'continued':'started'} ${new Date(s.added_at).toLocaleString(undefined,{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'})} · ${modelText(s)}`,
    el('small',{class:'muted block',text:processText(s.process)}))));
  // Continue: numbering carries on from the last finished loop.
  $('continue-run').textContent=running?'Add loops':'Continue';$('continue-run').disabled=false;
  $('continue-change-row').hidden=running;if(running&&$('continue-change').checked){$('continue-change').checked=false;continueModel(false);}
  updateContinueNote();
  const body=$('climb-loops-table');body.replaceChildren();
  for(const r of [...d.loops].reverse()){
    const [text,cls]=OUTCOMES[r.outcome]||[r.outcome,'tag'],approach=r.approach||'No description';
    body.append(el('tr',{class:r.loop===climbLoopOpen?'selected':''},el('td',{class:'mono',text:loopName(d,r.loop)},r.loop===1&&d.origin_text?el('small',{class:'muted block',text:d.origin_text}):null),
      el('td',{},el('span',{class:cls,text}),r.creativity_invited&&el('small',{class:'muted block',text:'creativity invited'}),r.tie_supplied&&el('small',{class:'muted block',text:'tied code supplied'}),
        ...loopNotes(r).map(t=>el('small',{class:'muted block',text:t}))),
      el('td',{class:'num mono',text:climbScore(r.score)}),el('td',{class:'num mono muted',text:climbScore(r.best_score_after)}),
      el('td',{class:'climb-approach',title:approach,text:approach.length>140?approach.slice(0,139)+'…':approach}),
      el('td',{class:'num mono muted',text:r.model_seconds!=null?`${Math.round(r.model_seconds)} s`:'—'}),
      sizeCell(r.metrics?.call),
      el('td',{class:'mono',text:r.version_id?versionText(r.version_id,r.version_number):'—'}),
      el('td',{class:'row-actions'},el('button',{type:'button',class:'small',text:'View',onclick:()=>showClimbLoop(d.id,r.loop)}),
        r.version_id&&el('button',{type:'button',class:'small',title:'Start a new climb from this loop’s code; it continues this line from here',text:'Branch',onclick:()=>openNewClimb(r.version_id)}))));
  }
  if(!d.loops.length)body.append(el('tr',{},el('td',{colspan:9,class:'muted',text:'No loop has finished yet.'})));
  $('climb-sizes').textContent=sizeSummary(d.loops.map(r=>r.metrics?.call).filter(Boolean));
}
// Sizes from the shared metrics store: tokens counted with the model's tokenizer, code without comments.
const kTok=n=>n==null?'—':n>=10000?`${(n/1000).toFixed(1)}k`:n.toLocaleString();
function sizeCell(m){
  if(!m)return el('td',{class:'num muted',text:'—'});
  const line=(label,value)=>el('small',{class:'block'},el('span',{class:'muted',text:label+' '}),value);
  return el('td',{class:'num mono'},line('prompt',kTok(m.prompt_tokens)),line('thinking',kTok(m.thinking_tokens)),
    line('code',m.final_code_lines?`${m.final_code_lines} lines`:'—'));
}
function sizeSummary(calls){
  if(!calls.length)return'';
  const mean=key=>{const v=calls.map(m=>m[key]).filter(x=>x!=null);return v.length?Math.round(v.reduce((a,b)=>a+b,0)/v.length):null;};
  const total=key=>calls.reduce((a,m)=>a+(m[key]||0),0);
  return `Average per loop: prompt ${kTok(mean('prompt_tokens'))} tokens · thinking ${kTok(mean('thinking_tokens'))} tokens · answer ${kTok(mean('answer_tokens'))} tokens · final code ${mean('final_code_lines')??'—'} lines, ${kTok(mean('final_code_tokens'))} tokens (comments, docstrings and blank lines left out). `+
    `Total: ${total('prompt_tokens').toLocaleString()} prompt and ${total('thinking_tokens').toLocaleString()} thinking tokens over ${calls.length} loop${calls.length===1?'':'s'}.`;
}
function sizeFacts(m,label){
  if(!m)return null;
  const exact=m.tokenizer_exact===false?` (approximate: counted with ${m.tokenizer}'s tokenizer)`:'';
  const code=m.final_code_lines!=null?`final code ${m.final_code_lines} lines, ${m.final_code_chars.toLocaleString()} chars, ${kTok(m.final_code_tokens)} tokens (${m.final_code_all_lines} lines with comments and blank lines; from the ${m.final_code_from||'reply'})`
    :m.reply_code_lines?`code in reply ${m.reply_code_lines} lines, ${kTok(m.reply_code_tokens)} tokens`:null;
  return `${label}: prompt ${kTok(m.prompt_tokens)} tokens${m.prompt_tokens_source==='counted'?' (counted)':''} · thinking ${kTok(m.thinking_tokens)} tokens · answer ${kTok(m.answer_tokens)} tokens`+
    (m.completion_tokens!=null?` (server reported ${m.completion_tokens.toLocaleString()} for thinking and answer together)`:'')+(code?` · ${code}`:'')+exact;
}
function updateContinueNote(){
  const d=climbDetail;if(!d)return;const n=Number($('continue-loops').value)||0,running=isRunning(d.id);
  const from=running?d.loops_requested:d.loops_done;
  $('continue-note').textContent=n>0?`Loops ${loopName(d,from+1)}–${loopName(d,from+n)}${running?', after the ones already planned':''}.`:'';
  let process=null;try{process=readProcess(processBox('continue'));}catch{}
  const processChange=process&&!sameProcess(process,d.process)?` Loops run with: ${processText(process)}.`:'';
  climbNote('continue-status',running?'Settings are fixed while a climb runs: extra loops use its current settings. To change settings, stop it, then continue as a new stretch.':
    `Keeps this climb’s best, tie, attempt history and loops-without-improvement count${$('continue-change').checked?', with the model settings below.':`. Model: ${modelText(d.model_settings)}.`}${processChange}`);
}
function continueModel(on){
  $('continue-model').hidden=!on;
  if(on){$('climb-new').hidden=true;placeModel($('continue-model'));}else placeModel($('climb-new-model'));
  updateContinueNote();
}
$('continue-loops').addEventListener('input',updateContinueNote);
processBox('continue').addEventListener('input',updateContinueNote);
$('continue-change').onchange=()=>continueModel($('continue-change').checked);
$('climb-continue').onsubmit=async event=>{
  event.preventDefault();const d=climbDetail;if(!d)return;
  const payload={run_id:d.id,loops:Number($('continue-loops').value)};
  try{
    if($('continue-change').checked){saveModelPrefs();payload.model_settings=modelSettings();}
    if(!isRunning(d.id))payload.process=readProcess(processBox('continue'));
  }catch(error){climbNote('continue-status',error.message,true);return;}
  $('continue-run').disabled=true;climbNote('continue-status','Continuing…');
  if(await climbAction('/api/climb-continue',payload)){$('continue-change').checked=false;continueModel(false);$('climb-status').scrollIntoView({behavior:'smooth',block:'nearest'});}
  else $('continue-run').disabled=false;
};
async function showClimbLoop(id,number){
  try{
    const data=await getJSON(`/api/climb/${id}/loop/${number}`),r=data.record,view=$('climb-loop-view'),offset=climbDetail?.offset||0;climbLoopOpen=number;
    const facts=[r.reason,r.model&&`model ${r.model}${r.thinking==='off'?' (thinking off)':r.thinking==='on'?' (thinking on)':''}`,r.model&&(data.reasoning?`thinking returned: ${data.reasoning.length.toLocaleString()} chars`:'no thinking returned'),`${r.prompt_chars.toLocaleString()} prompt characters`,r.model_seconds!=null&&`model ${r.model_seconds} s`,
      r.usage?.completion_tokens!=null&&`${fmt(r.usage.completion_tokens)} tokens out`,r.benchmark_seconds!=null&&`benchmark ${r.benchmark_seconds} s`,r.finish_reason&&`finish reason ${r.finish_reason}`,r.domain_terms?.length&&`domain words: ${r.domain_terms.join(', ')}`,
      ...loopNotes(r)].filter(Boolean);
    const section=(title,text)=>text?el('details',{},el('summary',{text:title}),el('pre',{class:'llm-out',text})):null;
    const rep=r.repair,c=r.confirmation,checks=list=>(list||[]).map(x=>`${x.problem} ${x.verified?`solved in ${x.moves} move${x.moves===1?'':'s'}`:x.reason.replaceAll('_',' ')} (${x.seconds} s)`).join(', ');
    const repairText=rep&&[rep.checked?.length&&`Quick check: ${checks(rep.checked)}.`,rep.note,rep.triggered&&`Repair call: ${rep.model_seconds} s${rep.approach?`, “${rep.approach}”`:''}.`,
      rep.checked_after&&`After repair: ${checks(rep.checked_after)}.`,rep.rejected&&`Repair not used: ${rep.rejected}`,rep.triggered&&`Scored: the ${rep.used} code.`].filter(Boolean).join(' ');
    const confirmText=c&&`Close call: ${c.near_limit.length} hidden problem(s) solved within ${c.margin_seconds} s of the limit. First benchmark ${climbScore(c.first_score)}, re-check ${climbScore(c.second_score)}; ${c.passed?'the improvement held.':'the lower score counts.'}`;
    const sizes=[sizeFacts(data.metrics?.call,'Sizes'),sizeFacts(data.metrics?.repair,'Repair call')].filter(Boolean);
    view.replaceChildren(...[el('h3',{text:`Loop ${climbDetail?loopName(climbDetail,number):number}`}),number===1&&climbDetail?.origin_text&&el('p',{class:'note',text:`First loop of ${lineName(climbDetail)}, ${climbDetail.origin_text}.`}),el('p',{class:'note',text:facts.join(' · ')}),
      ...sizes.map(text=>el('p',{class:'note',text})),el('p',{class:'note mono',text:data.folder}),
      r.approach&&el('p',{},el('b',{text:'Approach: '}),r.approach),r.considered&&el('p',{},el('b',{text:'Considered but not built: '}),r.considered),repairText&&el('p',{},el('b',{text:'Quick check and repair: '}),repairText),confirmText&&el('p',{},el('b',{text:'Re-check: '}),confirmText),
      section('Prompt sent',data.prompt),section('Model reply',data.reply),section('Thinking',data.reasoning),
      section('Crash on the quick check',r.crash),section('Code before repair',data.original_code),section('Repair prompt',data.repair_prompt),section('Repair reply',data.repair_reply),section('Repair thinking',data.repair_reasoning),section(data.original_code?'Solver code (as scored)':'Solver code',data.code),
      r.version_id&&el('div',{class:'button-row'},el('button',{type:'button',class:'small',text:`Compare ${versionText(r.version_id,r.version_number)} in Benchmark`,onclick:()=>{const parent=r.parent_version_id;showLimit(limitOf(climbDetail));setPicks(parent?[parent,r.version_id]:[r.version_id]);selectPanel('benchmark');}}),
        el('button',{type:'button',class:'small',text:'Branch a new climb from here',onclick:()=>openNewClimb(r.version_id)}))].filter(Boolean));
    renderClimbDetail();renderLines();view.scrollIntoView({behavior:'smooth',block:'nearest'});
  }catch(error){climbNote('continue-status',error.message,true);}
}

// New climb
function renderStartChoices(chosen){
  const select=$('climb-start');select.replaceChildren(new Option('No code · a new experiment',''));
  for(const v of [...lab.versions].reverse()){
    const run=runById(v.settings?.run_id),report=currentReport(v);
    const from=run?(run.label?` · ${run.label}`:''):` · ${madeBy(v)}`;
    select.append(new Option(`${vShort(v)}${from}${report?` · ${scoreText(report)}`:''}`,v.id));
  }
  select.value=lab.versions.some(v=>v.id===chosen)?chosen:'';updateStartNote();
}
function updateStartNote(){
  const v=versionById($('climb-start').value),run=v&&runById(v.settings?.run_id);
  $('climb-inherit-row').hidden=!run;
  const n=climbData.numbering||{last_experiment:0,last_branch:{}},nextE=`E${(n.last_experiment||0)+1}.1`;
  const e=run?.line_label?.split('.')[0],nextB=e?`${e}.${(n.last_branch?.[e.slice(1)]||1)+1}`:null;
  $('climb-start-note').textContent=!v?`Starts a new experiment, ${nextE.split('.')[0]} (first line ${nextE}), with no code; its loops are ${nextE}.1, ${nextE}.2… The first valid solver becomes the best.`:
    run?`Starts branch ${nextB||'(next branch)'} of ${e||'that experiment'}, from ${vShort(v)}; its loops are ${nextB}.1, ${nextB}.2… The starting code is benchmarked first and is the best to beat.`:
    `Starts a new experiment, ${nextE.split('.')[0]} (first line ${nextE}), from ${vShort(v)} (manual code always starts a new experiment); its loops are ${nextE}.1, ${nextE}.2… ${vShort(v)} is benchmarked first and is the best to beat.`;
}
// A climb's time limit is fixed when it starts. Runs from before the option existed used 30 s.
const limitOf=run=>run?.time_limit_seconds??30;
function showLimit(seconds){ // Point the Benchmark screen at a climb's time limit.
  const box=$('limit-5');if(box.checked===(seconds===5))return;box.checked=seconds===5;box.onchange();
}
// The close-call margin follows the limit (1 s at 5 s, 3 s at 30 s) until someone types their own.
let marginEdited=false;
$('climb-limit-5').onchange=()=>{if(!marginEdited)processBox('new').querySelector('[data-p=margin]').value=$('climb-limit-5').checked?1:3;};
processBox('new').querySelector('[data-p=margin]').addEventListener('input',()=>{marginEdited=true;});
$('climb-limit-5').onchange();
function openNewClimb(versionId,scroll=true){
  if(scroll&&$('generations').hidden)selectPanel('generations');
  genView('climb');$('continue-change').checked=false;continueModel(false);
  renderStartChoices(versionId);$('climb-new').hidden=false;climbNote('climb-form-status','');$('climb-start-run').disabled=false;
  const n=runningIds().length;
  if(n)climbNote('climb-form-status',`${n} climb${n>1?'s are':' is'} running. This one runs alongside: benchmarks take turns, and a benchmark never runs while a local model is generating, so each climb goes slower. Climbs on a cloud model slow each other least.`);
  if(scroll)$('climb-new').scrollIntoView({behavior:'smooth',block:'start'});
}
function openClimb(){selectPanel('generations');genView('climb');if(!climbData.runs.length)openNewClimb(null);}
$('climb-start').onchange=updateStartNote;
$('climb-new-open').onclick=()=>openNewClimb(null);
$('climb-show-archived').onchange=()=>climbRefresh().catch(()=>{});
$('climb-new-close').onclick=()=>{$('climb-new').hidden=true;};
$('lineage-pick').onchange=()=>{climbLine=$('lineage-pick').value;const line=shownLine();if(line&&!line.all){climbSelected=[...line.runs].reverse().reduce((a,{run})=>a||(isRunning(run.id)?run.id:null),null)||line.runs.at(-1).run.id;}climbRefresh().catch(()=>{});};
$('climb-new').onsubmit=async event=>{
  event.preventDefault();$('climb-start-run').disabled=true;climbNote('climb-form-status','Starting…');
  try{
    saveModelPrefs();
    const run=await api('/api/climb-start',{...modelSettings(),...readProcess(processBox('new')),loops:Number($('climb-loops').value),label:$('climb-label').value,start_version_id:$('climb-start').value||null,
      stagnation_after:Number($('climb-stagnation').value),include_attempts:$('climb-attempts').checked,include_examples:$('climb-examples').checked,inherit_history:$('climb-inherit').checked,max_time_seconds:$('climb-limit-5').checked?5:30});
    climbNote('climb-form-status','');$('climb-new').hidden=true;climbSelected=run.id;climbLine='auto';await climbRefresh();
    $('climb-lineage').scrollIntoView({behavior:'smooth',block:'start'});
  }catch(error){climbNote('climb-form-status',error.message,true);$('climb-start-run').disabled=false;}
};
document.addEventListener('genview',event=>{if(event.detail==='climb'){placeModel($('continue-change').checked?$('continue-model'):$('climb-new-model'));climbRefresh().catch(()=>{});}});
document.addEventListener('panelchange',event=>{if(event.detail==='generations'&&!$('gen-climb').hidden)climbRefresh().catch(error=>climbNote('continue-status',error.message,true));});
document.addEventListener('labdata',()=>{if(!$('climb-new').hidden)renderStartChoices($('climb-start').value);if(climbData.runs.length)renderLines();});
if(!$('gen-climb').hidden)placeModel($('climb-new-model'));
climbRefresh().catch(()=>{});
