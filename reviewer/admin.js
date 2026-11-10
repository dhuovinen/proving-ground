'use strict';
// Generations: lineage, version details and journal, and the six-step draft of the next version.
let selectedVersionId=null, adminWorking=false, draftSavedId=null, promptDownloadUrl=null, draftParentChosen=false;
function adminStatus(text,error=false){$('admin-status').textContent=text;$('admin-status').className=error?'error-text':'';}
function adminError(error){adminStatus(error.message,true);$('save-version-status').textContent=error.message;}
function adminControls(){
  for(const id of ['activate-version','edit-version','save-review','climb-from-version'])$(id).disabled=adminWorking||!selectedVersionId;
  $('benchmark-version').disabled=adminWorking||!selectedVersionId||jobRunning();
  for(const id of ['save-version','blank-version','admin-refresh','admin-generate-prompt'])$(id).disabled=adminWorking;
  $('version-form').setAttribute('aria-busy',String(adminWorking));
}
async function adminAction(message,task){
  if(adminWorking)return;adminWorking=true;adminControls();adminStatus(message);$('admin-status').classList.add('is-loading');
  try{await task();}catch(error){adminError(error);}
  finally{adminWorking=false;$('admin-status').classList.remove('is-loading');adminControls();}
}
function renderGenerations(){
  if(!lab.versions.some(v=>v.id===selectedVersionId))selectedVersionId=lab.versions.at(-1)?.id||null;
  const parent=$('version-parent').value;$('version-parent').replaceChildren(new Option('None · start from scratch',''));
  for(const v of [...lab.versions].reverse())$('version-parent').append(new Option(vLabel(v),v.id));
  if(lab.versions.some(v=>v.id===parent))$('version-parent').value=parent;
  // A new draft improves the best solver unless the reviewer picks another parent.
  if(!draftParentChosen&&lab.versions.length){$('version-parent').value=(ranked()[0]||lab.versions.at(-1)).id;$('version-title').value||=`Improved ${(ranked()[0]||lab.versions.at(-1)).title}`;draftParentChosen=true;}
  renderVersionList();renderJournal();adminControls();updateSteps();
  if(selectedVersionId)showVersion(selectedVersionId).catch(adminError);
}
function renderVersionList(){
  const best=ranked()[0];$('version-list').replaceChildren();
  for(const v of [...lab.versions].reverse()){
    const report=currentReport(v),same=sameCodeAs(v);
    const tag=v.id===best?.id?['Best','tag ok']:same?[`Same as ${vShort(same)}`,'tag']:v.id===lab.active_id?['Active','tag blue']:null;
    const button=el('button',{type:'button',class:'version-choice'+(v.id===selectedVersionId?' selected':''),'aria-pressed':String(v.id===selectedVersionId),onclick:()=>{showVersion(v.id).catch(adminError);}},
      el('span',{class:'tile-row'},el('strong',{text:vLabel(v)}),tag&&el('span',{class:tag[1],text:tag[0]})),
      el('small',{text:`${madeBy(v)} · ${new Date(v.created_at).toLocaleDateString(undefined,{month:'short',day:'numeric'})}${v.parent_id?` · parent ${vShort(versionById(v.parent_id))}`:''}`}),
      el('span',{class:'mono score'+(report?'':' warn'),text:report?scoreText(report):reportOf(v)?'Outdated benchmark':'Not benchmarked'}));
    $('version-list').append(button);
  }
}
async function showVersion(id){
  selectedVersionId=id;renderVersionList();renderJournal();adminControls();
  $('selected-version-title').textContent='Loading version…';$('version-source').value='';
  const version=await getJSON('/api/candidate-version/'+encodeURIComponent(id));if(selectedVersionId!==id)return;
  const report=currentReport(version);
  $('selected-version-title').textContent=vLabel(version);
  $('selected-version-score').textContent=report?scoreText(report)+' moves':'Not benchmarked';
  $('selected-version-meta').textContent=`${version.sha256.slice(0,16)} · saved ${new Date(version.created_at).toLocaleString()}${version.id===lab.active_id?' · active solver for prompts':''}`;
  $('version-source').value=version.code;$('download-version').href='/api/candidate-download/'+version.id;$('download-version').hidden=false;
  const parent=versionById(version.parent_id);
  $('version-description').replaceChildren();
  for(const [label,text] of [['Parent',parent?vLabel(parent):'None · initial algorithm'],['Made by',madeBy(version)],['Approach',version.changes||'No description recorded'],['Hypothesis',version.hypothesis||'Not recorded'],['Settings',JSON.stringify(version.settings)],['Runtime notes',version.settings_notes||'Not recorded']]){
    $('version-description').append(el('p',{},el('b',{text:label+': '}),text));
  }
  if(version.prompt)$('version-description').append(el('details',{},el('summary',{text:'Recorded generation prompt'}),el('pre',{text:version.prompt})));
}
function renderJournal(){
  $('research-journal').replaceChildren();
  for(const entry of lab.journal.filter(e=>e.version_id===selectedVersionId).reverse()){
    const article=el('article',{},el('h3',{text:`${entry.kind} · ${new Date(entry.created_at).toLocaleString()}`}));
    for(const field of ['text','observations','decision','next_steps'])if(entry[field])article.append(el('p',{text:(field==='decision'?'Decision: ':field==='next_steps'?'Next: ':'')+entry[field]}));
    $('research-journal').append(article);
  }
}
function updateSteps(){
  const saved=versionById(draftSavedId),savedReport=saved&&reportOf(saved);
  const done={prompt:!!$('generation-prompt').value.trim(),model:!!($('generation-provider').value.trim()||$('generation-model').value.trim()),
    code:!!saved||!!$('new-candidate-code').value.trim(),save:!!saved,bench:!!savedReport,compare:!!savedReport};
  const order=['prompt','model','code','save','bench','compare'];let nowSet=false;
  order.forEach((key,i)=>{const item=$('step-'+key),dot=item.querySelector('.dot'),isNow=!done[key]&&!nowSet;if(isNow)nowSet=true;
    item.classList.toggle('now',isNow);dot.className='dot '+(done[key]?'done':isNow?'now':'todo');dot.textContent=done[key]?'✓':String(i+1);});
  const running=lab.bench.job?.status==='running'&&lab.bench.job.kind==='benchmark';
  const bench=$('draft-bench-status');bench.replaceChildren();
  if(!saved)bench.textContent=`Runs the 10 hidden and 10 practice problems once the version is saved.`;
  else if(savedReport)bench.textContent=`${vShort(saved)}: ${scoreText(savedReport)} moves.`;
  else if(running)bench.textContent=`${lab.bench.job.label} is running…`;
  else bench.append(`${vShort(saved)} has not been benchmarked. `,runButton(saved));
  const parent=saved&&versionById(saved.parent_id);
  const parentReport=parent&&currentReport(parent);
  $('draft-verdict').textContent=!savedReport?'':!parent?`${vShort(saved)} has no parent, so there is nothing to compare it with.`:!parentReport?`${vShort(parent)} has no current benchmark to compare with.`:
    savedReport.solved>parentReport.solved||(savedReport.solved===parentReport.solved&&savedReport.total_moves<parentReport.total_moves)?`Verdict: ${vShort(saved)} scores better than ${vShort(parent)}, so it replaces it.`:
    savedReport.solved===parentReport.solved&&savedReport.total_moves===parentReport.total_moves?`Verdict: ${vShort(saved)} ties ${vShort(parent)}. A tie does not replace it.`:`Verdict: ${vShort(saved)} scores worse than ${vShort(parent)}, so it does not replace it.`;
  $('draft-compare').disabled=!saved||!parent;$('draft-compare').textContent=parent?`Compare ${vShort(saved)} with ${vShort(parent)}`:'Compare with parent';
  const parentChoice=versionById($('version-parent').value);
  $('draft-title').textContent=saved?`Generation ${vShort(saved)} · ${saved.title}`:`Next manual version · M${nextNumber()}`;
  $('draft-parent-label').textContent=parentChoice?`Improving ${vLabel(parentChoice)}`:'Starting from scratch';
}
// Numbers continue from the highest ever used, so deleted versions' numbers are not reused.
// Manual versions are M1, M2…; numbers are never reused after a deletion.
const nextNumber=()=>Math.max(lab.last_manual_number||0,...lab.versions.map(v=>v.manual_number||0),0)+1;
function prepareDraft(parentId){
  draftSavedId=null;draftParentChosen=true;promptDownloadUrl=null;
  const parent=versionById(parentId);$('version-parent').value=parent?.id||'';
  $('version-title').value=parent?'Improved '+parent.title:'';
  for(const id of ['new-candidate-code','generation-prompt','generation-provider','generation-model','version-changes','version-hypothesis','version-dependencies'])$(id).value='';
  $('generation-settings').value='{}';$('candidate-upload').value='';$('copy-prompt').disabled=$('download-prompt').disabled=true;
  $('save-version-status').textContent=parent?`Draft started from ${vLabel(parent)}.`:'Blank draft. Saved versions are preserved.';
  updateSteps();genView('manual');$('version-form').scrollIntoView({behavior:'smooth',block:'start'});
}
// Generations has three separate views, so settings for one use never show up preselected in another.
const GEN_VIEW='algorithm54.genview';
function genView(name){
  if(!['climb','manual','versions'].includes(name))name='climb';
  document.querySelectorAll('.gen-views [data-gen]').forEach(b=>b.setAttribute('aria-selected',String(b.dataset.gen===name)));
  for(const id of ['climb','manual','versions'])$('gen-'+id).hidden=id!==name;
  try{localStorage.setItem(GEN_VIEW,name);}catch{}
  document.dispatchEvent(new CustomEvent('genview',{detail:name}));
}
function placeModel(host){if(host&&$('model-settings').parentElement!==host)host.append($('model-settings'));}
document.querySelectorAll('.gen-views [data-gen]').forEach(b=>b.onclick=()=>genView(b.dataset.gen));
document.addEventListener('genview',event=>{if(event.detail==='manual')placeModel($('manual-model'));});
$('admin-refresh').onclick=()=>adminAction('Refreshing versions and benchmarks…',async()=>{await loadLab();adminStatus('Versions, benchmarks and journal refreshed.');});
$('activate-version').onclick=()=>adminAction('Activating selected version…',async()=>{await api('/api/candidate-activate',{version_id:selectedVersionId});await loadLab();adminStatus('Version is now the default parent for prompts.');});
$('benchmark-version').onclick=()=>startBenchmark(selectedVersionId);
$('edit-version').onclick=()=>prepareDraft(selectedVersionId);
$('blank-version').onclick=()=>prepareDraft(null);
$('climb-from-version').onclick=()=>openNewClimb(selectedVersionId);
$('draft-compare').onclick=()=>{const saved=versionById(draftSavedId);if(saved?.parent_id){setPicks([saved.parent_id,saved.id]);selectPanel('benchmark');}};
$('version-parent').onchange=()=>{draftParentChosen=true;updateSteps();};
$('version-form').addEventListener('input',updateSteps);
$('candidate-upload').onchange=async()=>{const file=$('candidate-upload').files[0];if(!file)return;if(file.size>180000){$('save-version-status').textContent='Python source must be at most 180 KB.';return;}try{$('new-candidate-code').value=await file.text();$('save-version-status').textContent='Loaded '+file.name+'. Save to create a version.';updateSteps();}catch(error){$('save-version-status').textContent=error.message;}};
$('version-form').onsubmit=event=>{event.preventDefault();adminAction('Checking Python and saving a new version…',async()=>{
  let settings;try{settings=JSON.parse($('generation-settings').value||'{}');}catch{throw Error('Generation settings must be a valid JSON object.');}
  const payload={title:$('version-title').value,parent_id:$('version-parent').value||null,code:$('new-candidate-code').value,provider:$('generation-provider').value,model:$('generation-model').value,settings,settings_notes:$('version-dependencies').value,changes:$('version-changes').value,hypothesis:$('version-hypothesis').value,prompt:$('generation-prompt').value};
  const saved=await api('/api/candidate-save',payload);draftSavedId=selectedVersionId=saved.id;await loadLab();
  $('save-version-status').textContent=`Saved ${vLabel(saved)}.`;
  if($('auto-benchmark').checked){await startBenchmark(saved.id);adminStatus(`Saved ${vShort(saved)}. Benchmark started; progress shows at the top of the page.`);}
  else adminStatus(`Saved ${vShort(saved)}. Run its benchmark when ready.`);
  updateSteps();
});};
$('review-form').onsubmit=event=>{event.preventDefault();adminAction('Saving journal entry…',async()=>{await api('/api/candidate-review',{version_id:selectedVersionId,observations:$('review-observations').value,next_steps:$('review-next').value});for(const id of ['review-observations','review-next'])$(id).value='';await loadLab();adminStatus('Added to this version’s journal.');});};
$('admin-generate-prompt').onclick=()=>adminAction('Preparing the prompt…',async()=>{
  const parent=$('version-parent').value;const data=await api('/api/improvement-prompt',{from_scratch:!parent,version_id:parent||null,include_attempts:$('prompt-attempts').checked,include_examples:$('prompt-examples').checked,max_time_seconds:solveSeconds()});
  $('generation-prompt').value=data.prompt;promptDownloadUrl=data.download_url;$('copy-prompt').disabled=$('download-prompt').disabled=false;updateSteps();
  adminStatus('Prompt ready. Send it to a model in step 2, or copy it into a model yourself and paste the returned Python in step 3.');
});
$('copy-prompt').onclick=async()=>{try{await navigator.clipboard.writeText($('generation-prompt').value);adminStatus('Prompt copied.');}catch{adminStatus('Select the prompt text and copy it with your keyboard.');}};
$('download-prompt').onclick=()=>{if(!promptDownloadUrl)return;const link=el('a',{href:promptDownloadUrl,download:'algorithm54-improvement-prompt.txt'});document.body.append(link);link.click();link.remove();};
document.addEventListener('labdata',renderGenerations);
document.addEventListener('newgeneration',event=>prepareDraft(event.detail));
document.addEventListener('panelchange',event=>{if(event.detail==='generations')updateSteps();});
(()=>{let saved;try{saved=localStorage.getItem(GEN_VIEW);}catch{}genView(saved||'climb');})();
