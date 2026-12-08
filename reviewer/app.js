'use strict';
const $ = id => document.getElementById(id);
const faceNames = ['U','R','F','D','L','B'];
const symbols = 'ABCDEF';
const panels = ['overview','design','benchmark','race','generations','lab','speedcube'];
let bootstrap, current, target, initial, history=[], moves=[], step=0, busy=false, playing=false, playbackVersion=0;
let replaySpeed=1, activeTurnAnimation=null, renderedMoves=null, highlightedMove=null, renderedNotation=null;
let scrambling=false, scrambleCancelRequested=false, labRecord=null;
let refreshPromise=null, notation='cube';
const geometry=window.CubeGeometry;
const maxReplayMoves=10000;
try{if(localStorage.getItem('algorithm54.notation')==='ai')notation='ai';}catch{}

// Cube notation is reviewer-only; solvers only ever see F0–F26.
const cubeName=id=>geometry.turn(id).notation;
const moveLabel=id=>notation==='ai'?`F${id}`:cubeName(id);
const otherLabel=id=>notation==='ai'?cubeName(id):`F${id}`;

function renderCube(){buildCube($('cube'),current);}
function buildCube(cube,state){
  const cubies=new Map();cube.replaceChildren();
  for(let x=-1;x<=1;x++)for(let y=-1;y<=1;y++)for(let z=-1;z<=1;z++){
    if(x===0&&y===0&&z===0)continue;
    const cubie=document.createElement('div');cubie.className='cubie';
    cubie.dataset.position=[x,y,z].join(',');
    cubie.style.transform=`translate3d(${x*58}px,${y*58}px,${z*58}px)`;
    faceNames.forEach(face=>{const side=document.createElement('div');side.className='cubie-face '+face;cubie.append(side);});
    cubies.set([x,y,z].join(','),cubie);cube.append(cubie);
  }
  for(let index=0;index<54;index++){
    const pose=geometry.pose(index),cubie=cubies.get(pose.position.join(','));
    cubie.querySelector('.cubie-face.'+pose.face).append(sticker(state[index],index,pose.face));
  }
}

function cubeVisible(){return $('cube-panel').open&&!$('lab').hidden;}
async function animateTurn(id,reverse=false,speed=1){
  const spec=geometry.turn(id,reverse),cube=$('cube');
  const direction=spec.angle*spec.sign>0?'clockwise':'counterclockwise';
  $('twist-label').textContent=`${spec.plane} layer · ${spec.notation} · F${id} · ${Math.abs(spec.angle)}° ${direction}${reverse?' (undo)':''}`;
  document.querySelectorAll('#moves button').forEach(button=>button.classList.toggle('active-turn',button.dataset.move===String(id)));
  if(cubeVisible()&&!window.matchMedia('(prefers-reduced-motion: reduce)').matches){
    const layer=document.createElement('div');layer.className='turning-layer';
    layer.dataset.face=spec.face;layer.dataset.angle=spec.angle;cube.append(layer);
    for(const cubie of [...cube.querySelectorAll(':scope > .cubie')]){
      if(Number(cubie.dataset.position.split(',')[spec.axisIndex])===spec.layer)layer.append(cubie);
    }
    cube.dataset.turning=spec.face;
    const animation=layer.animate([
      {transform:`rotate${spec.axis.toUpperCase()}(0deg)`},
      {transform:`rotate${spec.axis.toUpperCase()}(${spec.angle}deg)`}
    ],{duration:Math.abs(spec.angle)===180?1150:850,easing:'cubic-bezier(.35,0,.2,1)',fill:'forwards'});
    activeTurnAnimation=animation;animation.updatePlaybackRate(speed);
    try{await animation.finished;}catch{}finally{activeTurnAnimation=null;}
    delete cube.dataset.turning;
  }else{
    // Without the 3D view, keep a short beat so playback stays followable.
    await new Promise(resolve=>setTimeout(resolve,(Math.abs(spec.angle)===180?260:200)/speed));
  }
  document.querySelectorAll('#moves button').forEach(button=>button.classList.remove('active-turn'));
}

function sticker(symbol,index,face){
  const tile=document.createElement('div');
  tile.className='sticker '+symbol; tile.dataset.symbol=symbol; tile.dataset.index=index;
  tile.textContent=symbol;tile.setAttribute('aria-label',`${face} facelet ${index%9+1}: ${symbol}`);
  return tile;
}
function renderNet(container,state){
  container.replaceChildren();
  faceNames.forEach((name,face)=>{
    const netFace=document.createElement('div');netFace.className='net-face '+name;netFace.dataset.face=name;
    for(let i=0;i<9;i++){let index=face*9+i;netFace.append(sticker(state[index],index,name));}
    container.append(netFace);
  });
}
function render(){
  renderCube();renderNet($('net'),current);
  $('state-input').value=current;
  $('initial-state').textContent=history[0]||initial;$('goal-state').textContent=target;
  const matches=[...current].filter((c,i)=>c===target[i]).length;
  $('matches').textContent=`${matches} / 54 match target`;
  $('state-status').textContent=current===target?'At target':'Target not reached';
  $('step-count').textContent=`${step} / ${moves.length}`;
  renderSequence();
  $('replay-position').max=moves.length;$('replay-position').value=step;
  $('replay-position').disabled=busy||!moves.length;
  $('replay-position').setAttribute('aria-valuetext',`Move ${step} of ${moves.length}`);
  $('previous').disabled=busy||step===0;$('next').disabled=busy||step>=moves.length;
  if($('explore-trace').open)renderTrace($('explore-trace-body'),{moves:moves.slice(0,step),states:history.slice(0,step+1)});
}
function renderSequence(){
  const sequence=$('sequence');
  if(renderedMoves!==moves||renderedNotation!==notation){
    const fragment=document.createDocumentFragment();
    moves.forEach((move,index)=>{
      if(index)fragment.append(document.createTextNode(' · '));
      const label=document.createElement('span');label.className='sequence-move';
      label.textContent=moveLabel(move);label.title=`Move ${index+1} · ${otherLabel(move)}`;fragment.append(label);
    });
    sequence.replaceChildren(moves.length?fragment:document.createTextNode('No moves applied.'));
    renderedMoves=moves;renderedNotation=notation;highlightedMove=null;
  }
  if(highlightedMove)highlightedMove.removeAttribute('aria-current');
  highlightedMove=step?sequence.children[step-1]:null;
  if(highlightedMove)highlightedMove.setAttribute('aria-current','step');
}
function renderMoveButtons(){
  $('moves').replaceChildren();
  geometry.moveFamilies.forEach((face,group)=>{const wrap=document.createElement('div');wrap.className='move-group';['','2','′'].forEach((suffix,power)=>{const id=group*3+power,button=document.createElement('button');button.dataset.move=id;button.textContent=moveLabel(id);const label=document.createElement('span');label.textContent=otherLabel(id);button.append(label);button.setAttribute('aria-label',`${face}${suffix}, function F${id}`);button.disabled=busy;button.onclick=()=>move(id);wrap.append(button);});$('moves').append(wrap);});
}
function setNotation(value){
  notation=value;try{localStorage.setItem('algorithm54.notation',value);}catch{}
  document.querySelectorAll('[data-notation]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.notation===value)));
  renderMoveButtons();if(current)render();
  document.dispatchEvent(new CustomEvent('notationchange'));
}
function message(text,error=false){$('message').textContent=text;$('message').className=error?'error':'';}
function setBusy(value){busy=value;document.querySelectorAll('#moves button,#case-select,#reset,#show-target,#load-state,#scramble,#scramble-count,#race-this').forEach(control=>control.disabled=value);$('previous').disabled=value||step===0;$('next').disabled=value||step>=moves.length;$('replay-position').disabled=value||!moves.length;$('play').disabled=scrambling;}
function stop(){playing=false;playbackVersion++;$('play').textContent='Play';}
function reset(state){stop();current=initial=state;history=[state];moves=[];step=0;setLabRecord(null);render();message('');$('twist-label').textContent='Select a move to see its layer turn.';$('scramble-progress').textContent='Random turns from the current state';$('scramble-progress').className='';}
async function api(path,payload){
  const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
  const data=await response.json();if(!response.ok)throw Error(data.error||'Request failed');return data;
}
async function getJSON(path){const response=await fetch(path,{cache:'no-store'});const data=await response.json();if(!response.ok)throw Error(data.error||'Request failed');return data;}
function serviceOk(ok){$('service-status').textContent=ok?'● Engine connected':'Engine offline';$('service-status').className=ok?'status ok':'status';}
async function move(id){
  if(busy||scrambling)return; stop();setBusy(true);
  try{await appendMove(id);message(`${cubeName(id)} · F${id} applied by the private service.`);
  }catch(error){message(error.message,true);}finally{setBusy(false);render();}
}
async function appendMove(id,speed=1){
  const data=await api('/api/transform',{state:current,function_id:id});
  await animateTurn(id,false,speed);
  moves=moves.slice(0,step);history=history.slice(0,step+1);moves.push(id);current=data.state;history.push(current);step++;
  if(labRecord)setLabRecord(null);
  serviceOk(true);
}
async function scramble(){
  if(busy||scrambling)return;
  const count=Number($('scramble-count').value),progress=$('scramble-progress');
  if(!Number.isInteger(count)||count<1||count>maxReplayMoves){
    progress.textContent='Enter a whole number from 1 to 10,000.';progress.className='error';$('scramble-count').focus();return;
  }
  stop();scrambling=true;scrambleCancelRequested=false;setBusy(true);message('');
  $('stop-scramble').hidden=false;$('stop-scramble').disabled=false;$('stop-scramble').textContent='Stop scramble';
  let completed=0;progress.className='';progress.textContent=`Scrambling: 0 / ${count} moves`;
  try{
    while(completed<count&&!scrambleCancelRequested){
      // Sample all 27 operations independently; repeated/inverse turns are allowed.
      await appendMove(Math.floor(Math.random()*27),replaySpeed);completed++;render();
      progress.textContent=`Scrambling: ${completed} / ${count} moves`;
      if(completed<count&&!scrambleCancelRequested)await new Promise(resolve=>setTimeout(resolve,180/replaySpeed));
    }
    progress.textContent=completed===count?`Scramble complete: ${completed} ${completed===1?'move':'moves'} applied.`:`Scramble stopped: ${completed} / ${count} moves applied.`;
    message(progress.textContent);
  }catch(error){
    progress.textContent=`Scramble stopped after ${completed} / ${count} moves: ${error.message}`;progress.className='error';message(progress.textContent,true);
  }finally{scrambling=false;$('stop-scramble').hidden=true;setBusy(false);render();}
}
function selectPanel(name){
  if(!panels.includes(name))return;
  document.querySelectorAll('nav button').forEach(button=>{const active=button.dataset.panel===name;button.classList.toggle('active',active);button.setAttribute('aria-selected',String(active));});
  panels.forEach(id=>$(id).hidden=id!==name);window.scrollTo(0,0);
  try{window.history.replaceState(null,'','#'+name);}catch{}
  if(name==='lab'&&current)render();
  document.dispatchEvent(new CustomEvent('panelchange',{detail:name}));
}
function loadCase(){const selected=$('case-select').value;const record=selected.startsWith('interactive:')?(bootstrap.interactive_runs||[]).find(r=>r.id===selected.slice(12)):null;const data=selected==='target'?{start_state:bootstrap.target_state,target_state:bootstrap.target_state}:JSON.parse(record?record.input:bootstrap.cases[Number(selected)].input);target=data.target_state;reset(data.start_state);if(selected!=='target')setLabRecord(record||{name:bootstrap.cases[Number(selected)].name});}
function setLabRecord(record){
  labRecord=record;const details=$('scramble-history');
  details.hidden=!record||(record.id&&!record.has_history);details.open=false;delete details.dataset.loaded;$('scramble-history-body').replaceChildren();
}
// Replays a judged solution: record carries input, result and either id (interactive) or name (benchmark).
async function showReplay(record,title){
  if(busy)return;selectPanel('lab');setBusy(true);stop();message('Replaying the submitted solution through the private service…');
  try{const data=JSON.parse(record.input);let output;try{output=JSON.parse(record.result);}catch{}
    const solution=output&&Array.isArray(output.solution)&&output.solution.length<=maxReplayMoves&&output.solution.every(id=>Number.isInteger(id)&&id>=0&&id<27)?output.solution:[];
    const replay=await api('/api/replay',{start_state:data.start_state,solution});
    target=data.target_state;moves=solution;history=replay.states;initial=current=history[0];step=0;
    const caseIndex=bootstrap.cases.findIndex(c=>c.name===record.name);if(record.id)$('case-select').value='interactive:'+record.id;else if(caseIndex>=0)$('case-select').value=String(caseIndex);
    setLabRecord(record);
    const name=title||record.name;$('sequence-title').textContent=`Solution · ${name}`;
    $('twist-label').textContent=`Reviewing ${name}.`;
    message(moves.length?`Loaded ${moves.length} moves from ${name}. Use Next, Play, or Jump to move to inspect.`:record.verified?`${name} has a verified empty solution.`:`Loaded ${name} at its starting state. No replayable moves were recorded (${record.reason||'no solution'}).`);
  }catch(error){message(error.message,true);}finally{setBusy(false);render();}
}
function textCell(row,text,className=''){const cell=document.createElement('td');cell.textContent=text;cell.className=className;row.append(cell);return cell;}
function renderTrace(container,trace){
  container.replaceChildren();const table=document.createElement('table');table.className='trace-table';
  const head=document.createElement('tr'),thead=document.createElement('thead');['Step','Move','State after this step'].forEach(text=>{const th=document.createElement('th');th.textContent=text;head.append(th);});thead.append(head);table.append(thead);
  const body=document.createElement('tbody');trace.states.forEach((state,index)=>{const row=document.createElement('tr');textCell(row,index);textCell(row,index===0?'Initial':moveLabel(trace.moves[index-1]));const cell=textCell(row,'');const code=document.createElement('code');code.textContent=state;cell.append(code);body.append(row);});table.append(body);container.append(table);
}
async function problemHistory(container,record){
  container.textContent='Loading construction steps and states…';container.classList.add('is-loading');
  try{const data=await api(record.id?'/api/interactive-history':'/api/case-history',record.id?{record_id:record.id}:{name:record.name});container.replaceChildren();renderTrace(container,data);}
  catch(error){container.textContent='Construction history unavailable: '+error.message;}
  finally{container.classList.remove('is-loading');}
}
function syncCaseOptions(){const selected=$('case-select').value;const seen=new Set();const scrambles=(bootstrap.interactive_runs||[]).filter(r=>!seen.has(r.scramble_id)&&seen.add(r.scramble_id));const options=[['target','Solved target'],...bootstrap.cases.map((c,i)=>[String(i),(bootstrap.practice_cases?.includes(c.name)?'Practice · ':'Hidden · ')+c.name.replaceAll('_',' ')]),...scrambles.map(r=>['interactive:'+r.id,'Scramble · '+r.scramble_id])];$('case-select').replaceChildren();for(const [value,text] of options){const option=document.createElement('option');option.value=value;option.textContent=text;$('case-select').append(option);}if(options.some(([value])=>value===selected))$('case-select').value=selected;}
async function refresh(){
  if(refreshPromise)return refreshPromise;
  refreshPromise=(async()=>{const response=await fetch('/api/bootstrap',{cache:'no-store'});if(!response.ok)throw Error('Could not load reviewer data');bootstrap=await response.json();syncCaseOptions();document.dispatchEvent(new CustomEvent('bootstrap'));return bootstrap;})();
  try{return await refreshPromise;}finally{refreshPromise=null;}
}
document.querySelectorAll('nav button').forEach(button=>button.onclick=()=>selectPanel(button.dataset.panel));
document.addEventListener('click',event=>{const go=event.target.closest('[data-goto]');if(go){event.preventDefault();selectPanel(go.dataset.goto);}});
document.querySelectorAll('[data-notation]').forEach(button=>button.onclick=()=>setNotation(button.dataset.notation));
$('case-select').onchange=loadCase;$('reset').onclick=()=>reset(initial);$('show-target').onclick=()=>{const starting=initial;reset(target);initial=starting;};
$('load-state').onclick=()=>{const value=$('state-input').value.trim();if(value.length!==54||[...symbols].some(s=>[...value].filter(c=>c===s).length!==9)){message('Enter exactly 54 symbols, with nine copies of each of A–F.',true);return;}reset(value);message('State loaded. Symbol counts are valid; this does not certify reachability.');};
$('view-angle').oninput=()=>{$('cube').style.transform=`rotateX(-24deg) rotateY(${$('view-angle').value}deg)`;};
$('front-view').onclick=()=>{$('view-angle').value=-32;$('view-angle').oninput();};$('back-view').onclick=()=>{$('view-angle').value=148;$('view-angle').oninput();};
async function replayStep(direction){
  if(busy||step+direction<0||step+direction>moves.length)return;
  setBusy(true);
  try{await animateTurn(moves[direction>0?step:step-1],direction<0,playing?replaySpeed:1);step+=direction;current=history[step];}
  finally{setBusy(false);render();}
}
$('previous').onclick=()=>{stop();return replayStep(-1);};
$('next').onclick=()=>{stop();return replayStep(1);};
$('replay-position').oninput=()=>{if(busy)return;stop();step=Number($('replay-position').value);current=history[step];render();$('twist-label').textContent=step?`After move ${step} · ${moveLabel(moves[step-1])}`:'At the starting state.';};
$('playback-speed').onchange=()=>{replaySpeed=Number($('playback-speed').value);if((playing||scrambling)&&activeTurnAnimation)activeTurnAnimation.updatePlaybackRate(replaySpeed);};
$('scramble').onclick=scramble;
$('stop-scramble').onclick=()=>{scrambleCancelRequested=true;$('stop-scramble').disabled=true;$('stop-scramble').textContent='Stopping…';};
$('play').onclick=async()=>{
  if(playing){stop();return;}if(busy||scrambling||!moves.length)return;
  if(step===moves.length){step=0;current=history[0];render();}
  playing=true;const version=++playbackVersion;$('play').textContent='Pause';
  while(playing&&version===playbackVersion&&step<moves.length){
    await replayStep(1);
    if(playing&&version===playbackVersion&&step<moves.length)await new Promise(resolve=>setTimeout(resolve,180/replaySpeed));
  }
  if(version===playbackVersion)stop();
};
$('race-this').onclick=()=>{document.dispatchEvent(new CustomEvent('racestate',{detail:{start_state:history[0],current_state:current,moves:moves.slice(0,step)}}));selectPanel('race');};
$('explore-trace').ontoggle=()=>{if($('explore-trace').open)renderTrace($('explore-trace-body'),{moves:moves.slice(0,step),states:history.slice(0,step+1)});};
$('scramble-history').ontoggle=()=>{const details=$('scramble-history');if(!details.open||!labRecord||details.dataset.loaded)return;details.dataset.loaded='true';problemHistory($('scramble-history-body'),labRecord);};
try{const saved=localStorage.getItem('algorithm54.movesOpen');if(saved!==null)$('moves-panel').open=saved==='true';}catch{}
$('moves-panel').addEventListener('toggle',()=>{try{localStorage.setItem('algorithm54.movesOpen',String($('moves-panel').open));}catch{}});
try{$('cube-panel').open=localStorage.getItem('algorithm54.cubeOpen')==='true';}catch{}
$('cube-panel').addEventListener('toggle',()=>{try{localStorage.setItem('algorithm54.cubeOpen',String($('cube-panel').open));}catch{}});
[...symbols].forEach((symbol,i)=>{const label=document.createElement('span'),swatch=document.createElement('i');swatch.style.background=`var(--${symbol})`;label.append(swatch,document.createTextNode(`${symbol} · ${faceNames[i]}`));$('legend').append(label);});
setNotation(notation);
setBusy(true);
refresh().then(()=>{target=bootstrap.target_state;reset(target);const hash=location.hash.slice(1);if(panels.includes(hash)&&hash!=='overview')selectPanel(hash);return api('/api/transform',{state:target,function_id:0});}).then(()=>serviceOk(true)).catch(error=>{serviceOk(false);message(error.message,true);}).finally(()=>setBusy(false));
