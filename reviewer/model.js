'use strict';
// Generations step 2: send the prompt to an OpenAI v1 chat endpoint and stream the reply.
const MODEL_PREFS='algorithm54.model';
// The earlier default, still saved in browsers; it left no room for the approach description.
const OLD_SYSTEM='Reply with the complete Python module in a single ```python code block. Do not include any other code blocks.';
let llmProviders=[], llmPolling=false, llmApplied=new Set(), llmWatched=new Set();
function modelPrefs(){try{return JSON.parse(localStorage.getItem(MODEL_PREFS))||{};}catch{return {};}}
function saveModelPrefs(){
  const prefs=modelPrefs(),provider=$('llm-provider').value,info=llmInfo();
  prefs.provider=provider;prefs.models={...prefs.models,[provider]:$('llm-model').value.trim()};
  if(info?.base_url_editable)prefs.base={...prefs.base,[provider]:$('llm-base-url').value.trim()};
  Object.assign(prefs,{thinking:$('llm-thinking').value,temperature:$('llm-temperature').value,maxTokens:$('llm-max-tokens').value,thinkingBudget:$('llm-thinking-budget').value,
    timeout:$('llm-timeout').value,system:$('llm-system').value,extra:$('llm-extra').value});
  try{localStorage.setItem(MODEL_PREFS,JSON.stringify(prefs));}catch{}
}
function llmInfo(){return llmProviders.find(p=>p.id===$('llm-provider').value);}
function llmStatus(text,error=false){$('llm-status').textContent=text;$('llm-status').className=error?'error-text':'note';}
function renderProvider(){
  const info=llmInfo(),prefs=modelPrefs();if(!info)return;
  $('llm-base-url').value=(info.base_url_editable&&prefs.base?.[info.id])||info.base_url;
  $('llm-base-url').readOnly=!info.base_url_editable;
  $('llm-base-url').title=info.base_url_editable?'':'Set in .env so the key is only sent to this endpoint';
  $('llm-model').value=prefs.models?.[info.id]||info.default_model;$('llm-pick-box').hidden=true;$('llm-pick').replaceChildren();
  const key=$('llm-key');key.className='note';
  if(!info.key_env)key.textContent='No API key needed.';
  else if(info.key_set)key.textContent=`Key ${info.key_env} found in .env; endpoint fixed by .env.`;
  else if(!info.key_required)key.textContent=`No ${info.key_env} in .env, so requests go without a key.`;
  else{key.textContent=`Add ${info.key_env} to .env to use ${info.label}. No restart needed.`;key.className='note warn';}
  if(!info.base_url)key.textContent+=info.base_url_editable?' Enter the endpoint.':' Set the endpoint in .env.';
}
async function loadProviders(){
  const data=await getJSON('/api/llm-providers'),prefs=modelPrefs();llmProviders=data.providers;
  $('llm-provider').replaceChildren(...llmProviders.map(p=>new Option(p.label,p.id)));
  $('llm-provider').value=llmProviders.some(p=>p.id===prefs.provider)?prefs.provider:llmProviders[0].id;
  $('llm-thinking').value=prefs.thinking||(prefs.thinkingOff?'off':'default');$('llm-temperature').value=prefs.temperature??'';
  $('llm-max-tokens').value=prefs.maxTokens??'';$('llm-thinking-budget').value=prefs.thinkingBudget??'';$('llm-timeout').value=prefs.timeout||600;
  $('llm-system').value=(prefs.system===OLD_SYSTEM?null:prefs.system)??data.default_system;$('llm-extra').value=prefs.extra||'{}';
  $('llm-log-dir').textContent=data.log_dir;renderProvider();
}
function optionalNumber(id){const value=$(id).value.trim();return value===''?null:Number(value);}
function requestPayload(){
  const prompt=$('generation-prompt').value;
  if(!prompt.trim())throw Error('Create the prompt in step 1 first.');
  return {...modelSettings(),prompt};
}
function modelSettings(){
  let extra;try{extra=JSON.parse($('llm-extra').value||'{}');}catch{throw Error('Extra request fields must be valid JSON.');}
  if(!extra||typeof extra!=='object'||Array.isArray(extra))throw Error('Extra request fields must be a JSON object.');
  return {provider:$('llm-provider').value,base_url:$('llm-base-url').value.trim(),model:$('llm-model').value.trim(),
    system:$('llm-system').value,extra,thinking:$('llm-thinking').value,
    temperature:optionalNumber('llm-temperature'),max_tokens:optionalNumber('llm-max-tokens'),thinking_budget:optionalNumber('llm-thinking-budget'),timeout_seconds:optionalNumber('llm-timeout')};
}
function showRun(run){
  const running=run?.status==='running';
  $('llm-send').disabled=running;$('llm-stop').hidden=!running;
  if(!run)return;
  $('llm-live').hidden=false;
  const out=$('llm-output'),follow=out.scrollTop+out.clientHeight>=out.scrollHeight-24;
  out.textContent=run.content||(running?'':'(empty reply)');if(follow)out.scrollTop=out.scrollHeight;
  $('llm-reasoning-box').hidden=!run.reasoning;$('llm-reasoning').textContent=run.reasoning||'';
  $('llm-reasoning-size').textContent=run.reasoning?`${run.reasoning.length.toLocaleString()} chars`:'';
  const tokens=run.usage?.completion_tokens,who=`${run.provider_label} · ${run.model}`;
  if(running)llmStatus(run.content||run.reasoning?`${who} · receiving ${(run.content.length+run.reasoning.length).toLocaleString()} chars · ${run.elapsed_seconds} s`:`${who} · waiting for the first token · ${run.elapsed_seconds} s`);
  else if(run.status==='done'){
    let text=`${who} · done in ${run.elapsed_seconds} s${tokens!=null?` · ${tokens.toLocaleString()} tokens`:''}.`;
    if(run.finish_reason==='length')text+=' The reply hit the token limit, so the code may be cut off.';
    if(!run.code)text+=' No Python code block found in the reply.';
    else if(!run.approach)text+=' No approach description found in the reply, so add one in step 4.';
    if(run.settings?.thinking==='off'&&run.reasoning)text+=' This server sent thinking anyway, so it may ignore the setting for this model.';
    if(run.settings?.thinking==='on'&&!run.reasoning)text+=' Thinking was asked for but none came back, so this model or server may not support it.';
    llmStatus(text,run.finish_reason==='length'||!run.code);
  }else llmStatus(`${who} · ${run.error||run.status}`,true);
  // Only replies started or watched from this page fill the draft automatically.
  if(run.status==='done'&&llmWatched.has(run.id)&&!llmApplied.has(run.id))applyRun(run);
}
function applyRun(run){
  llmApplied.add(run.id);
  if(run.code){$('new-candidate-code').value=run.code;$('save-version-status').textContent=`Code from ${run.model} placed in step 3. Review it, then save.`;}
  if(run.approach){
    $('version-changes').value=run.approach;
    if(!$('version-title').value.trim()||$('version-title').value.startsWith('Improved '))$('version-title').value=run.approach.split(/[.;:]\s/)[0].slice(0,120);
  }
  $('generation-provider').value=run.provider_label;$('generation-model').value=run.model;
  $('generation-settings').value=JSON.stringify({provider:run.provider,...run.settings,finish_reason:run.finish_reason,usage:run.usage,elapsed_seconds:run.elapsed_seconds},null,2);
  updateSteps();loadLogs().catch(()=>{});
}
async function pollRun(){
  if(llmPolling)return;llmPolling=true;
  try{for(;;){const {run}=await getJSON('/api/generation');if(run?.origin==='climb')break;if(run?.status==='running')llmWatched.add(run.id);showRun(run);if(run?.status!=='running')break;await new Promise(r=>setTimeout(r,1000));}}
  catch(error){llmStatus(error.message,true);}finally{llmPolling=false;}
}
async function loadLogs(){
  const {logs}=await getJSON('/api/llm-logs');
  $('llm-logs').replaceChildren(...(logs.length?logs.map(log=>el('tr',{},
    el('td',{class:'mono',text:new Date(log.started_at).toLocaleString()}),el('td',{text:`${log.provider} · ${log.model}`}),
    el('td',{class:log.outcome==='done'?'good':log.outcome==='running'?'':'warn',text:log.outcome+(log.error?` · ${log.error}`:''),title:log.file}),
    el('td',{class:'mono',text:log.elapsed_seconds!=null?`${log.elapsed_seconds} s`:''}),el('td',{class:'mono',text:log.completion_tokens??''}),
    el('td',{},el('button',{type:'button',text:'View',onclick:()=>viewLog(log.id).catch(error=>llmStatus(error.message,true))})))):[el('tr',{},el('td',{colspan:6,class:'note',text:'No model calls yet.'}))]));
}
async function viewLog(id){
  const log=await getJSON('/api/llm-log/'+id),response=log.response||{},box=$('llm-log-view');
  box.replaceChildren(el('h4',{text:`Sent · ${log.request.method} ${log.request.url}`}),el('pre',{class:'llm-out',text:JSON.stringify({headers:log.request.headers,body:log.request.body},null,2)}),
    el('h4',{text:`Received · ${response.status?`HTTP ${response.status}`:'no response'}${log.error?` · ${log.error}`:''}`}),
    response.extracted_code&&log.request.body?.messages?el('p',{},el('button',{type:'button',class:'primary',text:'Use in draft',title:'Put this call’s prompt, code and approach into the Manual draft, ready to save as a version',onclick:()=>useLogInDraft(log)}),' ',el('span',{class:'note',text:'Loads the prompt, code and approach into the Manual draft so it can be saved as a version.'})):null,
    el('pre',{class:'llm-out',text:response.content||'(no content)'}),
    response.reasoning?el('details',{},el('summary',{text:'Thinking'}),el('pre',{class:'llm-out',text:response.reasoning})):null,
    el('details',{},el('summary',{text:'Raw response as received'}),el('pre',{class:'llm-out',text:response.raw||''})),
    el('details',{},el('summary',{text:'Response headers and usage'}),el('pre',{class:'llm-out',text:JSON.stringify({headers:response.headers,usage:response.usage,finish_reason:response.finish_reason},null,2)})));
  box.scrollIntoView({behavior:'smooth',block:'nearest'});
}
// Bring a logged reply back into the Manual draft, for replies whose draft was closed before saving.
function useLogInDraft(log){
  const response=log.response||{},body=log.request.body,info=llmProviders.find(p=>p.id===log.provider);
  const user=[...body.messages].reverse().find(m=>m.role==='user');
  if(typeof prepareDraft==='function')prepareDraft(null);
  if(user)$('generation-prompt').value=user.content;
  applyRun({id:log.id,code:response.extracted_code,approach:response.extracted_approach,model:log.model,provider:log.provider,
    provider_label:info?.label||log.provider,settings:{base_url:log.request.url.replace(/\/chat\/completions$/,''),
    thinking:body.chat_template_kwargs?.enable_thinking===true?'on':body.reasoning_effort==='none'?'off':'default',
    ...(response.budget?{thinking_budget:response.budget.thinking_budget}:body.max_tokens?{max_tokens:body.max_tokens}:{}),...(body.temperature!=null?{temperature:body.temperature}:{}),log_id:log.id},
    finish_reason:response.finish_reason,usage:response.usage,elapsed_seconds:log.elapsed_seconds});
  $('save-version-status').textContent=`Loaded the reply from ${new Date(log.started_at).toLocaleString()} (${log.model}). Check the parent and title, then save it in step 4.`;
  $('version-form').scrollIntoView({behavior:'smooth',block:'start'});
}
$('llm-provider').onchange=()=>{renderProvider();saveModelPrefs();};
for(const id of ['llm-model','llm-base-url','llm-thinking','llm-temperature','llm-max-tokens','llm-thinking-budget','llm-timeout','llm-system','llm-extra'])$(id).addEventListener('change',saveModelPrefs);
$('llm-list-models').onclick=async()=>{
  const button=$('llm-list-models');button.disabled=true;llmStatus('Listing models…');
  try{const {models}=await api('/api/llm-models',{provider:$('llm-provider').value,base_url:$('llm-base-url').value.trim()});
    $('llm-pick').replaceChildren(...models.map(id=>new Option(id,id)));$('llm-pick').value=$('llm-model').value.trim();
    $('llm-pick-box').hidden=!models.length;
    llmStatus(models.length?`${models.length.toLocaleString()} models available. Select one from the list.`:'This endpoint lists no models. Type a model ID instead.');
  }catch(error){llmStatus(error.message,true);}finally{button.disabled=false;}
};
$('llm-pick').onchange=()=>{$('llm-model').value=$('llm-pick').value;saveModelPrefs();};
$('llm-send').onclick=async()=>{
  try{saveModelPrefs();const {run}=await api('/api/generation-start',requestPayload());llmWatched.add(run.id);showRun(run);pollRun();}
  catch(error){llmStatus(error.message,true);}
};
$('llm-stop').onclick=async()=>{try{showRun((await api('/api/generation-stop',{})).run);}catch(error){llmStatus(error.message,true);}};
$('llm-log-box').addEventListener('toggle',()=>{if($('llm-log-box').open)loadLogs().catch(error=>llmStatus(error.message,true));});
loadProviders().catch(error=>llmStatus(error.message,true));
pollRun();
