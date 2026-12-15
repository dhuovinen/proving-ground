'use strict';
// Overview, Benchmark and Head-to-head screens. Scores: solved first, then total moves
// (an unsolved problem costs the judge's 10,000-move limit, so totals always compare).
let lab={versions:[],active_id:null,journal:[],runs:[],max_time_seconds:30,bench:{reports:{},cases:[],unsolved_moves:10000}};
let labLoad=null, jobTimer=null, jobTracked=null, jobHideTimer=null, raceState=null, raceSelected=null, raceBusy=false;
let benchPicks=[];try{benchPicks=JSON.parse(localStorage.getItem('algorithm54.benchPicks')||'[]');}catch{}
// Per-problem time limit for benchmarks, head-to-head runs and prompts: 5 s unless unchecked (30 s).
try{if(localStorage.getItem('algorithm54.limit30')==='1')$('limit-5').checked=false;}catch{}
const solveSeconds=()=>$('limit-5').checked?5:30;
$('limit-5').onchange=()=>{try{localStorage.setItem('algorithm54.limit30',$('limit-5').checked?'0':'1');}catch{}loadLab().catch(error=>showJob(null,error.message));};
const fmt=n=>Number(n).toLocaleString('en-US');
function el(tag,props={},...children){
  const node=document.createElement(tag);
  for(const [key,value] of Object.entries(props)){
    if(value==null||value===false)continue;
    if(key==='class')node.className=value;else if(key==='style')node.style.cssText=value;else if(key==='text')node.textContent=value;
    else if(key.startsWith('on'))node[key]=value;else node.setAttribute(key,value===true?'':value);
  }
  for(const child of children.flat())if(child!=null&&child!==false)node.append(child);
  return node;
}
// E7.2.4 for a climb loop's code, M3 for a manual version; old v-numbers only as a fallback.
const vShort=v=>v.label||`v${v.number}`;
// Titles from before labels end in "run 1c3a26 · loop 48" (an older loop count); the label replaces that.
const vLabel=v=>{let title=(v.title||'').replace(/ · run [0-9a-f]{6} · loop \d+$/,'');if(title.startsWith(vShort(v)+' · '))title=title.slice(vShort(v).length+3);return `${vShort(v)} · ${title}`;};
const madeBy=v=>[v.provider,v.model].filter(Boolean).join(' · ')||'Manual';
const versionById=id=>lab.versions.find(v=>v.id===id)||null;
const reportOf=v=>v&&lab.bench.reports[v.sha256]||null;
const currentReport=v=>{const report=reportOf(v);return report&&report.current?report:null;};
const sameCodeAs=v=>lab.versions.find(o=>o.number<v.number&&o.sha256===v.sha256)||null;
const scoreText=r=>`${r.solved}/${r.cases} · ${fmt(r.total_moves)}`;
const practiceText=r=>r?.practice?.cases?`${r.practice.solved}/${r.practice.cases} · ${fmt(r.practice.total_moves)}`:'—';
const jobRunning=()=>lab.bench.job?.status==='running';
const latestVersion=()=>lab.versions.at(-1)||null;
function ranked(){return lab.versions.filter(v=>currentReport(v)&&!sameCodeAs(v)).sort((a,b)=>{const x=currentReport(a),y=currentReport(b);return y.solved-x.solved||x.total_moves-y.total_moves||a.number-b.number;});}
function versionOfRecord(record){return record.candidate_version_id?versionById(record.candidate_version_id):lab.versions.find(v=>v.sha256===record.candidate_sha256)||null;}
function benchStatus(v){
  const report=reportOf(v),same=sameCodeAs(v);
  if(!report)return {text:'Not benchmarked',cls:'tag warn',run:true};
  if(!report.current)return {text:'Outdated · rerun',cls:'tag warn',run:true};
  if(same)return {text:`Same code as ${vShort(same)}`,cls:'tag',run:false};
  return {text:new Date(report.created_at).toLocaleDateString(undefined,{month:'short',day:'numeric'}),cls:'tag ok',run:false};
}
function runButton(v,label='Run benchmark',cls='small'){return el('button',{type:'button',class:cls,disabled:jobRunning(),text:label,onclick:()=>startBenchmark(v.id)});}

async function loadLab(){
  if(labLoad)return labLoad;
  labLoad=(async()=>{const [admin,bench]=await Promise.all([getJSON('/api/admin'),getJSON('/api/benchmarks?max_time_seconds='+solveSeconds())]);lab={...admin,bench};renderDashboard();document.dispatchEvent(new CustomEvent('labdata'));if(bench.job?.status==='running')trackJob(bench.job);})();
  try{return await labLoad;}finally{labLoad=null;}
}
function renderDashboard(){renderOverview();renderBenchmark();renderRace();}

// Background jobs: one benchmark or head-to-head at a time, shown in a banner.
function trackJob(job){lab.bench.job=job;jobTracked=job.id;showJob(job);renderDashboard();if(!jobTimer)jobTimer=setInterval(pollJob,1000);}
async function pollJob(){
  try{const {job}=await getJSON('/api/job');if(!job)return;lab.bench.job=job;showJob(job);
    if(job.status!=='running'){clearInterval(jobTimer);jobTimer=null;await Promise.all([loadLab(),refresh()]);document.dispatchEvent(new CustomEvent('jobdone',{detail:job}));}
  }catch{}
}
function showJob(job,error){
  const banner=$('job-banner');clearTimeout(jobHideTimer);
  if(error){banner.hidden=false;banner.className='job-banner failed';$('job-text').textContent=error;$('job-bar').style.width='0';jobHideTimer=setTimeout(()=>banner.hidden=true,8000);return;}
  if(!job||job.id!==jobTracked){banner.hidden=true;return;}
  banner.hidden=false;banner.className='job-banner '+job.status;
  $('job-bar').style.width=`${job.total?Math.round(job.done/job.total*100):0}%`;
  const unit=job.kind==='benchmark'?'problems':'solvers';
  $('job-text').textContent=job.status==='running'?`${job.label} · ${job.done} / ${job.total} ${unit}`:
    job.status==='failed'?`${job.label} failed: ${job.error}`:
    job.kind==='benchmark'?`${job.label} finished · hidden ${job.result.solved}/${job.result.cases} solved · ${fmt(job.result.total_moves)} moves · practice ${practiceText(job.result)}`:`${job.label} finished`;
  if(job.status!=='running')jobHideTimer=setTimeout(()=>banner.hidden=true,8000);
}
async function startBenchmark(versionId){try{trackJob(await api('/api/benchmark-start',{version_id:versionId,max_time_seconds:solveSeconds()}));}catch(error){showJob(null,error.message);}}

function renderOverview(){
  const cases=bootstrap?.cases||[],shown=cases.filter(c=>bootstrap.practice_cases?.includes(c.name)),example=shown.at(-1)||cases.at(-1);
  const exampleState=example&&JSON.parse(example.input).start_state;
  if(example){$('ov-start').textContent=exampleState;buildCube($('ov-cube-start'),exampleState);}
  if(bootstrap?.target_state)buildCube($('ov-cube-target'),bootstrap.target_state);
  $('ov-target').textContent=bootstrap?.target_state||'';$('ov-limit').textContent=$('help-limit').textContent=lab.bench.time_limit_seconds??solveSeconds();
  const best=ranked()[0]||null,latest=latestVersion(),tiles=$('ov-tiles');tiles.replaceChildren();
  const tile=(label,title,big,note,extra,cls='')=>el('div',{class:'card tile '+cls},el('small',{class:'muted',text:label}),title&&el('strong',{text:title}),big&&el('span',{class:'big mono',text:big}),note&&el('small',{class:'muted',text:note}),extra);
  tiles.append(best?tile('Best benchmarked solver',vLabel(best),scoreText(currentReport(best)),`hidden solved · total moves · practice ${practiceText(currentReport(best))}`,null,'good'):tile('Best benchmarked solver','None yet',null,'Benchmark a version to rank it.'));
  if(latest){
    const status=benchStatus(latest),report=currentReport(latest);
    tiles.append(tile('Latest generation',vLabel(latest),report?scoreText(report):null,report?`hidden · practice ${practiceText(report)}`:null,
      el('span',{class:'tile-tags'},el('span',{class:'tag blue',text:madeBy(latest)}),el('span',{class:status.cls,text:report?'Benchmarked':status.text}),status.run&&runButton(latest,'Run benchmark','primary')),report?'':'pending'));
    const runs=lab.runs.filter(r=>versionOfRecord(r)?.id===latest.id&&r.verified);
    if(!report&&runs.length)tiles.append(tile(`Early signal for ${vShort(latest)}`,null,runs.slice(-3).map(r=>fmt(r.solution_length)).join(' · '),`moves on ${runs.length} head-to-head scramble${runs.length===1?'':'s'}. Not comparable until benchmarked.`));
  }
  const dupes=lab.versions.filter(sameCodeAs);
  tiles.append(tile('Generations',null,String(lab.versions.length),dupes.length?dupes.map(v=>`${vShort(v)} is identical code to ${vShort(sameCodeAs(v))}.`).join(' '):'Saved solver versions.'));
  renderChart();renderLoop(best,latest);renderLeaderboard();
}
function niceCeiling(value){const magnitude=10**Math.floor(Math.log10(Math.max(value,1)));return [1,1.5,2,2.5,3,4,5,6,8,10].map(m=>m*magnitude).find(m=>m>=value);}
function renderChart(){
  const chart=$('ov-chart'),versions=lab.versions.slice(-12);chart.replaceChildren();
  if(!versions.length){chart.append(el('p',{class:'note',text:'No versions saved yet.'}));return;}
  const totals=versions.map(v=>currentReport(v)?.total_moves).filter(Number.isFinite),top=niceCeiling(Math.max(1,...totals));
  const axis=el('div',{class:'chart-axis'},...[4,3,2,1,0].map(i=>el('span',{text:fmt(top*i/4)})));
  const plot=el('div',{class:'chart-plot'});
  for(const v of versions){
    const report=currentReport(v);
    const bar=report?el('div',{class:'bar',style:`height:${Math.max(1,report.total_moves/top*100)}%`}):el('div',{class:'bar pending',style:'height:55%'});
    plot.append(el('div',{class:'chart-col',title:`${vLabel(v)} · ${report?scoreText(report)+' moves':'not benchmarked'}`},el('span',{class:'chart-top mono',text:report?`${report.solved}/${report.cases}`:'not run'}),bar,el('span',{class:'chart-label mono',text:vShort(v)})));
  }
  chart.append(axis,plot);
}
function renderLoop(best,latest){
  const list=$('ov-steps'),button=$('ov-next');list.replaceChildren();
  if(!latest){button.textContent='Start a hill climbing run';button.onclick=openClimb;return;}
  const report=currentReport(latest),parent=versionById(latest.parent_id);
  const next=!report?4:7;
  const steps=[['Build prompt',parent?`From ${vShort(parent)}`:'From scratch'],['Invoke model',madeBy(latest)],[`Save code as ${vShort(latest)}`,'Syntax and solve() checked'],
    [`Benchmark ${vShort(latest)}`,report?`hidden ${scoreText(report)} moves`:`${lab.bench.cases.length} problems`],['Compare automatically','Replaced only by a strictly better score']];
  steps.forEach(([name,note],i)=>{const n=i+1,state=next===7||n<next?'done':n===next?'now':'todo';
    list.append(el('li',{class:'loop-step '+(n===next?'now':'')},el('span',{class:'dot '+state,text:state==='done'?'✓':String(n)}),el('span',{},el('b',{text:name}),el('small',{class:'muted',text:note}))));});
  if(next===4){button.textContent=`Benchmark ${vShort(latest)}`;button.disabled=jobRunning();button.onclick=()=>startBenchmark(latest.id);}
  else{button.textContent='Start a hill climbing run';button.disabled=false;button.onclick=openClimb;}
}
function renderLeaderboard(){
  const body=$('ov-leaderboard');body.replaceChildren();
  const order=ranked(),rows=[];
  order.forEach((v,i)=>{rows.push([v,String(i+1)]);lab.versions.filter(o=>sameCodeAs(o)?.id===v.id).forEach(o=>rows.push([o,`${i+1}=`]));});
  lab.versions.filter(v=>!rows.some(([o])=>o.id===v.id)).reverse().forEach(v=>rows.push([v,'—']));
  for(const [v,rank] of rows){
    const report=currentReport(v),status=benchStatus(v),parent=versionById(v.parent_id);
    body.append(el('tr',{},el('td',{class:'mono',text:rank}),el('td',{},el('b',{text:vShort(v)}),el('span',{class:'muted',text:' · '+v.title})),el('td',{class:'muted',text:madeBy(v)}),
      el('td',{class:'num',text:report?`${report.solved}/${report.cases}`:'—'}),el('td',{class:'num',text:report?fmt(report.total_moves):'—'}),el('td',{class:'num',text:report?fmt(Math.round(report.total_moves/report.cases)):'—'}),el('td',{class:'num muted',text:practiceText(report)}),
      el('td',{},el('span',{class:status.cls,text:status.text}),status.run&&' ',status.run&&runButton(v,'Run')),el('td',{class:'muted',text:parent?vShort(parent):'—'})));
  }
  if(!rows.length)body.append(el('tr',{},el('td',{colspan:9,class:'muted',text:'No solver versions saved yet.'})));
}

// Benchmark: two or three chosen solvers side by side; the first is the baseline.
function setPicks(ids){benchPicks=ids.slice(0,3);try{localStorage.setItem('algorithm54.benchPicks',JSON.stringify(benchPicks));}catch{}renderBenchmark();}
function defaultPicks(){
  const best=ranked()[0],latest=latestVersion();if(!latest)return [];
  if(best&&best.id!==latest.id)return [best.id,latest.id];
  // Latest is best (or unranked): compare with the strongest other code, else its parent.
  const other=ranked().find(v=>v.sha256!==latest.sha256)||versionById(latest.parent_id)||lab.versions.at(-2);
  return other?[other.id,latest.id]:[latest.id];
}
function validPicks(){
  let picks=benchPicks.filter(versionById);
  if(picks.length<2){const defaults=defaultPicks();picks=[...new Set([...picks,...defaults])].slice(0,Math.max(2,picks.length));}
  return picks.slice(0,3);
}
function caseMeta(name){const depth=/depth_(\d+)/.exec(name);return {group:name.split('_')[0],depth:depth?Number(depth[1]):'—',short:name.replace(/_depth_\d+$/,'')};}
async function replayBenchmark(v,name){try{const record=await api('/api/benchmark-result',{sha256:v.sha256,name,max_time_seconds:lab.bench.time_limit_seconds??solveSeconds()});await showReplay(record,`${vShort(v)} · ${caseMeta(name).short}`);}catch(error){showJob(null,error.message);}}
function renderBenchmark(){
  const picks=validPicks(),grid=$('bench-grid'),cards=$('bench-cards');grid.replaceChildren();cards.replaceChildren();
  $('bench-add').hidden=picks.length>=3||lab.versions.length<3;
  if(lab.versions.length<2){grid.append(el('p',{class:'note',text:'Save at least two solver versions to compare them here.'}));$('bench-context').textContent='';return;}
  const slots=picks.map((id,i)=>{const v=versionById(id),report=currentReport(v);return {v,report,role:i?'Compare':'Baseline',results:new Map((reportOf(v)?.results||[]).map(r=>[r.name,r]))};});
  const scored=slots.filter(s=>s.report).sort((a,b)=>b.report.solved-a.report.solved||a.report.total_moves-b.report.total_moves);
  const best=scored.length>1?scored[0]:null;
  const rankNote=s=>!s.report?'No current results':s===best?'Best of shown':best&&s.report.solved<best.report.solved?'Ranks lower: fewer solved':best&&s.report.total_moves>best.report.total_moves?'Ranks lower: more moves':best?'Ties best of shown':'';
  for(const s of slots){
    const status=benchStatus(s.v),stored=reportOf(s.v);
    cards.append(el('div',{class:'card tile'+(s===best?' good':'')+(s.report?'':' pending')},el('span',{class:'tile-row'},el('small',{class:'muted',text:s.role}),el('span',{class:status.cls,text:s.report&&!sameCodeAs(s.v)?'Benchmarked':status.text})),
      el('strong',{text:vLabel(s.v)}),el('span',{class:'big mono',text:s.report?scoreText(s.report):'Not run'}),
      el('small',{class:'muted',text:`${madeBy(s.v)}${stored?` · run ${new Date(stored.created_at).toLocaleString()} · ${stored.total_elapsed_seconds?.toFixed(1)} s`:''}`}),status.run&&runButton(s.v,stored?'Rerun benchmark':'Run benchmark','primary')));
  }
  const cols=`minmax(130px,1.1fr) 92px 112px repeat(${slots.length},minmax(200px,1.4fr))`;
  grid.style.minWidth=`${360+slots.length*216}px`;
  const row=(cls,...cells)=>el('div',{class:'bench-row '+cls,style:`grid-template-columns:${cols}`},...cells);
  grid.append(row('head',el('span',{class:'muted',text:'Problem'}),el('span',{class:'muted',text:'Group'}),el('span',{class:'muted num',text:'Scramble length'}),
    ...slots.map((s,i)=>el('div',{class:'slot-head'},el('small',{class:'muted',text:s.role}),el('div',{class:'slot-pick'},
      el('select',{'aria-label':`${s.role} solver`,onchange:event=>{const next=picks.slice();next[i]=event.target.value;setPicks(next);}},...lab.versions.map(v=>{const option=el('option',{value:v.id,text:vLabel(v)});option.selected=v.id===s.v.id;return option;})),
      slots.length>2&&i>0&&el('button',{type:'button',class:'icon',text:'×','aria-label':`Remove ${vShort(s.v)} from the comparison`,onclick:()=>setPicks(picks.filter((_,j)=>j!==i))}))))));
  let longest=1;slots.forEach(s=>s.results.forEach(r=>{if(r.verified&&r.solution_length>longest)longest=r.solution_length;}));
  const base=slots[0];
  const groups=[['Hidden problems · decide the score',lab.bench.hidden_cases||lab.bench.cases,'score'],['Example problems · shown to the AI with the current best’s results, never scored',lab.bench.practice_cases||[],'practice']];
  for(const [title,names,key] of groups){
    if(!names.length)continue;
    grid.append(el('div',{class:'bench-section'},el('b',{text:title})));
    for(const name of names)grid.append(caseRow(name));
    if(key==='score')grid.append(row('foot',el('b',{text:'Score · hidden'}),el('span'),el('small',{class:'muted num',text:'solved · total'}),
    ...slots.map(s=>el('div',{class:'slot-foot'},el('span',{class:'mono'+(s===best?' good':''),text:s.report?scoreText(s.report):'Not run'}),el('small',{class:'muted',text:rankNote(s)}),benchStatus(s.v).run&&runButton(s.v)))));
    if(key==='practice')grid.append(row('subtotal',el('b',{text:'Practice total'}),el('span'),el('small',{class:'muted num',text:'solved · total'}),
      ...slots.map(s=>el('div',{class:'slot-foot'},el('span',{class:'mono muted',text:s.report?practiceText(s.report):'Not run'})))));
  }
  function caseRow(name){
    const meta=caseMeta(name);
    return row('',el('span',{class:'mono',text:meta.short}),el('span',{},el('span',{class:'tag',text:meta.group})),el('span',{class:'mono muted num',text:String(meta.depth)}),
      ...slots.map((s,i)=>{
        const r=s.results.get(name);
        if(!r)return el('span',{class:'cell muted'},el('span',{class:'cell-main mono',text:'—'}),el('small',{text:'not run'}));
        let main,sub='',subCls='muted',fill;
        if(!r.verified){main='✕';sub=r.reason.replaceAll('_',' ');subCls='warn';fill=el('span',{class:'fill fail'});}
        else{main=fmt(r.solution_length);fill=el('span',{class:'fill',style:`width:${Math.max(2,Math.round(r.solution_length/longest*100))}%`});
          const b=i?base.results.get(name):null;
          if(b&&!b.verified){sub='baseline unsolved';subCls='good';}
          else if(b){const d=r.solution_length-b.solution_length;sub=d===0?'same':`${d<0?'−':'+'}${fmt(Math.abs(d))} vs baseline`;subCls=d<0?'good':d>0?'warn':'muted';}}
        return el('button',{type:'button',class:'cell','aria-label':`Replay ${vShort(s.v)} on ${meta.short}`,onclick:()=>replayBenchmark(s.v,name)},
          el('span',{class:'cell-line'},el('span',{class:'track'},fill),el('span',{class:'cell-main mono'+(r.verified?'':' warn'),text:main})),el('small',{class:subCls,text:sub}));
      }));
  }
  const hashes=lab.bench.cases_sha256?`case set ${lab.bench.cases_sha256.slice(0,8)}`:'no case set found';
  $('bench-context').textContent=`${hashes} · engine ${(lab.bench.engine_sha256||'unknown').slice(0,8)} · timing includes process start, import, solve and HTTP calls. Results from an older case set or engine are marked outdated and are not ranked.`;
}
$('bench-preset').onclick=()=>setPicks(defaultPicks());
$('bench-add').onclick=()=>{const picks=validPicks(),next=[...lab.versions].reverse().find(v=>!picks.includes(v.id));if(next)setPicks([...picks,next.id]);};

// Head-to-head: one scramble, several solvers. Never part of the benchmark score.
function setRaceState(state){raceState=state;renderRace();}
// Results at different time limits never mix: only runs at the limit chosen in the header count.
const atRaceLimit=r=>JSON.parse(r.input).max_time_seconds===solveSeconds();
function raceRecords(){if(!raceState)return [];return (bootstrap?.interactive_runs||[]).filter(r=>atRaceLimit(r)&&JSON.parse(r.input).start_state===raceState.current_state);}
function latestByVersion(records){const map=new Map();for(const r of records){const v=versionOfRecord(r);if(v)map.set(v.id,r);}return map;}
let raceFilter='';
const RACE_MAX=12;  // The server runs at most 12 solvers per head-to-head.
const raceEligible=()=>lab.versions;
// The typed text is matched as one phrase, so "loop 5" finds loops 5 and 50–59 but not every label with a 5.
function raceMatches(v){const phrase=raceFilter.trim().toLowerCase().replace(/\s+/g,' ');return !phrase||`${vLabel(v)} ${v.id}`.toLowerCase().includes(phrase);}
const raceShown=()=>raceEligible().filter(raceMatches);
const raceChosen=()=>raceEligible().filter(v=>raceSelected?.has(v.id));
function renderRaceList(){
  if(!raceSelected&&lab.versions.length)raceSelected=new Set([lab.versions.at(-1).id]);  // The newest; pick others with the filter.
  const shown=raceShown(),list=$('race-solvers');list.replaceChildren();
  for(const v of [...shown].reverse()){const box=el('input',{type:'checkbox',onchange:event=>{event.target.checked?raceSelected.add(v.id):raceSelected.delete(v.id);renderRaceButton();}});box.checked=!!raceSelected?.has(v.id);
    list.append(el('label',{class:'check'},box,` ${vLabel(v)}`,v.climb_archived&&el('span',{class:'muted',text:' · archived climb'})));}
  if(!shown.length)list.append(el('p',{class:'note',text:raceFilter.trim()?'No solver matches the filter.':'No saved solvers yet.'}));
  renderRaceButton();
}
function pickShown(mode){const shown=raceShown();if(mode==='only')raceSelected=new Set();for(const v of shown)mode==='off'?raceSelected.delete(v.id):raceSelected.add(v.id);renderRaceList();}
function renderRace(){
  if(!bootstrap)return;
  renderRaceList();
  if(raceState){renderNet($('race-net'),raceState.current_state);$('race-state').textContent=raceState.current_state;
    $('race-label').textContent=raceState.moves.length?`Solver input · ${raceState.moves.length} recorded scramble moves are kept from the solvers`:'Solver input';}
  else{$('race-net').replaceChildren();$('race-state').textContent='Make a new scramble, use the Cube lab state, or open a saved scramble below.';$('race-label').textContent='Solver input';}
  renderRaceButton();renderRaceResults();renderSavedScrambles();
}
function renderRaceButton(){const n=raceChosen().length,shown=raceShown(),hidden=raceChosen().filter(v=>!raceMatches(v)).length;$('race-filter-note').textContent=`${shown.length} of ${raceEligible().length} shown · ${n} selected`+(hidden?` (${hidden} not shown by the filter, and they still run)`:'');const reason=!raceState?'Make or open a scramble first (step 1)':!n?'Select at least one solver':n>RACE_MAX?`Select at most ${RACE_MAX} solvers (${n} selected)`:jobRunning()?'Wait for the running job to finish':raceBusy?'Scrambling…':'';$('race-run').textContent=reason||`Run ${n} solver${n===1?'':'s'}`;$('race-run').disabled=!!reason;$('race-new').disabled=$('race-from-lab').disabled=raceBusy;}
// Why a run failed, in one line: the error a crash ended with, or what the solver said when it gave up.
function failDetail(r){
  const lines=String(r.stderr||'').trim().split('\n').filter(Boolean),last=lines.at(-1)||'';
  let said='';try{said=JSON.parse(r.result)?.statistics?.diagnostics||'';}catch{}
  const text=r.reason==='execution_error'?(last?`Code error: ${last}`:'The solver exited with an error.')
    :r.reason==='time_limit_exceeded'?`Stopped at the ${r.execution_budget_seconds} s limit without answering.`
    :r.reason==='no_solution'?`Gave up without a solution${said?`: “${String(said).slice(0,160)}”`:'.'}`
    :last?`Error: ${last}`:'';
  return text?el('div',{class:'fail-detail',text,title:lines.slice(-12).join('\n')||text}):null;
}
function renderRaceResults(){
  const body=$('race-results');body.replaceChildren();
  const byVersion=latestByVersion(raceRecords());
  const rows=[...byVersion.entries()].map(([id,r])=>({v:versionById(id),r})).sort((a,b)=>Number(b.r.verified)-Number(a.r.verified)||(a.r.solution_length??Infinity)-(b.r.solution_length??Infinity));
  const longest=Math.max(1,...rows.filter(x=>x.r.verified).map(x=>x.r.solution_length||0));
  for(const {v,r} of rows){
    body.append(el('tr',{},el('td',{},el('b',{text:vShort(v)}),el('span',{class:'muted',text:' · '+v.title})),el('td',{},el('span',{class:r.verified?'tag ok':'tag warn',text:r.verified?'Solved':r.reason.replaceAll('_',' ')}),!r.verified&&failDetail(r)),
      el('td',{class:'num',text:r.verified?fmt(r.solution_length):'—'}),el('td',{},el('span',{class:'track wide'},r.verified&&el('span',{class:'fill',style:`width:${Math.max(2,Math.round(r.solution_length/longest*100))}%`}))),
      el('td',{class:'num muted',text:`${r.elapsed_seconds.toFixed(2)} s`}),el('td',{},el('button',{type:'button',class:'small',text:'Replay',onclick:()=>showReplay(r,`${vShort(v)} · scramble ${r.scramble_id}`)}))));
  }
  if(!rows.length)body.append(el('tr',{},el('td',{colspan:6,class:'muted',text:raceState?`No solver has run this scramble at the ${solveSeconds()} s limit yet.`:'No scramble selected.'})));
  const missing=raceEligible().filter(v=>!byVersion.has(v.id));
  $('race-results-note').textContent=raceState&&rows.length&&missing.length?`Not yet run on this scramble: ${missing.map(vShort).join(', ')}.`:'';
}
function renderSavedScrambles(){
  const groups=new Map();
  for(const r of bootstrap?.interactive_runs||[]){if(!groups.has(r.scramble_id))groups.set(r.scramble_id,{id:r.scramble_id,state:JSON.parse(r.input).start_state,created:r.created_at,records:[]});groups.get(r.scramble_id).records.push(r);}
  const versions=raceEligible();
  $('race-saved-head').replaceChildren(el('tr',{},el('th',{text:'Scramble'}),el('th',{text:'Created'}),...versions.map(v=>el('th',{class:'num',text:vShort(v)})),el('th')));
  const body=$('race-saved');body.replaceChildren();
  for(const g of [...groups.values()].reverse()){
    const byVersion=latestByVersion(g.records.filter(atRaceLimit)),missing=versions.filter(v=>!byVersion.has(v.id));
    const open=()=>{setRaceState({start_state:g.state,current_state:g.state,moves:[]});window.scrollTo({top:0,behavior:'smooth'});};
    body.append(el('tr',{class:raceState?.current_state===g.state?'selected':''},el('td',{class:'mono',text:g.id}),el('td',{class:'muted',text:new Date(g.created).toLocaleString()}),
      ...versions.map(v=>{const r=byVersion.get(v.id);return el('td',{class:'num'+(r&&!r.verified?' warn':r?'':' muted'),text:r?(r.verified?fmt(r.solution_length):'✕'):'not run'});}),
      el('td',{class:'row-actions'},el('button',{type:'button',class:'small',text:'Open',onclick:open}),missing.length>0&&el('button',{type:'button',class:'small',disabled:jobRunning(),text:'Run missing',onclick:()=>{open();raceSelected=new Set(missing.map(v=>v.id));renderRace();runRace();}}))));
  }
  if(!groups.size)body.append(el('tr',{},el('td',{colspan:versions.length+3,class:'muted',text:'No head-to-head runs saved yet.'})));
}
async function newScramble(){
  const count=Number($('race-count').value);
  if(!Number.isInteger(count)||count<1||count>10000){$('race-status').textContent='Enter a whole number from 1 to 10,000.';return;}
  raceBusy=true;renderRaceButton();let state=bootstrap.target_state;const sequence=[];
  try{for(let i=0;i<count;i++){const id=Math.floor(Math.random()*27);state=(await api('/api/transform',{state,function_id:id})).state;sequence.push(id);if(i%10===9)$('race-status').textContent=`Scrambling: ${i+1} / ${count}`;}
    $('race-status').textContent=`New scramble from ${count} random functions.`;setRaceState({start_state:bootstrap.target_state,current_state:state,moves:sequence});}
  catch(error){$('race-status').textContent=error.message;}finally{raceBusy=false;renderRaceButton();}
}
async function runRace(){
  if(!raceState)return;const ids=raceChosen().map(v=>v.id);if(!ids.length)return;
  const history=raceState.moves.length?{start_state:raceState.start_state,moves:raceState.moves}:null;
  $('race-status').textContent='Running in the background. Each solver gets only the current state.';
  try{trackJob(await api('/api/headtohead-start',{state:raceState.current_state,version_ids:ids,history,max_time_seconds:solveSeconds()}));}catch(error){$('race-status').textContent=error.message;}
}
$('help-open').onclick=()=>{$('help').showModal();$('help-body').scrollTop=0;};
$('help-close').onclick=()=>$('help').close();
$('help').addEventListener('click',event=>{
  if(event.target===$('help')||event.target.closest('[data-goto]'))$('help').close();
  const topic=event.target.closest('[data-help]');if(topic)$(topic.dataset.help).scrollIntoView({behavior:'smooth',block:'start'});
});
$('race-new').onclick=newScramble;
$('race-run').onclick=runRace;
$('race-filter').oninput=event=>{raceFilter=event.target.value;renderRaceList();};
$('race-select-shown').onclick=()=>pickShown('on');$('race-unselect-shown').onclick=()=>pickShown('off');$('race-only-shown').onclick=()=>pickShown('only');
$('race-from-lab').onclick=()=>{setRaceState({start_state:history[0],current_state:current,moves:moves.slice(0,step)});$('race-status').textContent='Loaded the Cube lab state.';};
document.addEventListener('racestate',event=>setRaceState(event.detail));
document.addEventListener('jobdone',event=>{if(event.detail.kind==='head_to_head')$('race-status').textContent=event.detail.status==='done'?'Head-to-head finished.':'Head-to-head failed: '+event.detail.error;});
document.addEventListener('bootstrap',()=>{renderOverview();renderRace();});
document.addEventListener('panelchange',event=>{if(['overview','benchmark','race','generations'].includes(event.detail))loadLab().catch(error=>showJob(null,error.message));});
loadLab().catch(error=>showJob(null,error.message));
