'use strict';
/* Speed cube training: a separate section for solving a real cube by hand.
   Nothing here talks to the Proving Ground move service or the hill-climbing workflow. */
(function () {
  const $ = id => document.getElementById(id);
  const geometry = window.CubeGeometry, Moves = window.SpeedcubeMoves, Scan = window.SpeedcubeScan;
  const FACES = 'URFDLB';
  const CENTERS = 'WRGYOB';  // white top, red right, green front, yellow bottom, orange left, blue back
  const NAMES = {W:'White', Y:'Yellow', R:'Red', O:'Orange', G:'Green', B:'Blue'};
  const SOLVED = [...CENTERS].map(c => c.repeat(9)).join('');
  const SCAN_ORDER = [
    ['F', 'Green centre facing the camera, white on top.'],
    ['R', 'Turn the cube to the left: red centre facing the camera, white still on top.'],
    ['B', 'Turn left again: blue centre facing the camera, white on top.'],
    ['L', 'Turn left again: orange centre facing the camera, white on top.'],
    ['U', 'Tip the cube towards you: white centre facing the camera, blue on top.'],
    ['D', 'Now the bottom: yellow centre facing the camera, green on top.'],
  ];
  const stageNames = {hold:'Setup', cross:'Cross', f2l:'F2L', oll:'OLL', pll:'PLL', short:'Short'};

  let colors = [...SOLVED], paint = 'W', manual = new Set();
  let validation = null, validateTimer = null, validateVersion = 0;
  let solution = null, mode = 'cfop', timeline = [], startState = SOLVED, pos = 0;
  let playing = false, animating = false, playToken = 0, currentAnimation = null, moveQueue = Promise.resolve(), jumps = 0;
  let stream = null, liveTimer = null, scanFace = 0, samples = Array(54).fill(null), scanned = new Set();

  async function post(path, body) {
    const response = await fetch(path, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
    return data;
  }
  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
      if (key === 'text') node.textContent = value;
      else if (key === 'class') node.className = value;
      else if (key.startsWith('on')) node[key] = value;
      else if (value !== false && value != null) node.setAttribute(key, value === true ? '' : value);
    }
    node.append(...children.filter(c => c != null));
    return node;
  }

  // ---- net editor --------------------------------------------------------------------
  function renderPalette() {
    const box = $('sc-palette'); box.replaceChildren();
    for (const c of 'WYROGB') {
      box.append(el('button', {type:'button', class:'sc-swatch', role:'radio', 'aria-checked':String(c === paint),
        'data-c':c, title:NAMES[c], 'aria-label':NAMES[c], onclick:() => { paint = c; renderPalette(); }},
        el('span', {text:NAMES[c]})));
    }
  }
  function renderNet() {
    const net = $('sc-net'), bad = new Set((validation?.errors || []).flatMap(e => e.facelets));
    net.replaceChildren();
    FACES.split('').forEach((face, f) => {
      const grid = el('div', {class:`sc-net-face ${face}`, 'data-face':face});
      for (let k = 0; k < 9; k++) {
        const index = 9 * f + k, center = k === 4;
        grid.append(el('button', {type:'button', class:'sc-st' + (bad.has(index) ? ' bad' : '') + (center ? ' center' : ''),
          'data-c':colors[index], disabled:center, 'aria-label':`${face} face sticker ${k + 1}: ${NAMES[colors[index]] || 'not set'}`,
          onclick:() => setSticker(index)}));
      }
      net.append(grid);
    });
  }
  function setSticker(index) {
    if (index % 9 === 4) return;
    colors[index] = colors[index] === paint ? '?' : paint;
    manual.add(index);
    changed();
  }
  function setColors(list) {
    colors = [...list];
    for (let f = 0; f < 6; f++) colors[9 * f + 4] = CENTERS[f];
    changed();
  }
  function changed() {
    renderNet();
    $('sc-text').value = colors.join('');
    clearSolution();
    clearTimeout(validateTimer);
    validateTimer = setTimeout(runValidation, 120);
  }
  async function runValidation() {
    const version = ++validateVersion;
    try {
      const result = await post('/api/speedcube/validate', {colors:colors.join('')});
      if (version !== validateVersion) return;
      validation = result;
    } catch (error) {
      validation = {valid:false, errors:[{message:error.message, facelets:[]}]};
    }
    renderValidation(); renderNet();
  }
  function renderValidation() {
    const box = $('sc-validation'); box.replaceChildren();
    const counts = Object.fromEntries([...'WYROGB'].map(c => [c, 0]));
    colors.forEach(c => { if (c in counts) counts[c]++; });
    const tally = el('div', {class:'sc-tally'});
    for (const c of 'WYROGB') tally.append(el('span', {class:'sc-count' + (counts[c] === 9 ? '' : ' off'), 'data-c':c,
      title:`${NAMES[c]}: ${counts[c]} of 9`}, el('i'), document.createTextNode(`${counts[c]}`)));
    box.append(tally);
    if (validation?.valid) box.append(el('p', {class:'sc-ok', text:'✓ Valid cube: every piece exists once, and its twists, flips and swaps are reachable by turning.'}));
    else if (validation) box.append(el('ul', {class:'sc-errors'}, ...validation.errors.map(e => el('li', {text:e.message}))));
    $('sc-solve').disabled = !validation?.valid;
  }

  // ---- 3D cube --------------------------------------------------------------------------
  function buildCube(state) {
    const cube = $('sc-cube'), cubies = new Map();
    cube.replaceChildren();
    for (let x = -1; x <= 1; x++) for (let y = -1; y <= 1; y++) for (let z = -1; z <= 1; z++) {
      if (!x && !y && !z) continue;
      const cubie = el('div', {class:'cubie', 'data-position':[x, y, z].join(',')});
      cubie.style.transform = `translate3d(${x * 58}px,${y * 58}px,${z * 58}px)`;
      for (const face of FACES) cubie.append(el('div', {class:'cubie-face ' + face}));
      cubies.set([x, y, z].join(','), cubie); cube.append(cubie);
    }
    for (let index = 0; index < 54; index++) {
      const pose = geometry.pose(index);
      cubies.get(pose.position.join(',')).querySelector('.cubie-face.' + pose.face)
        .append(el('div', {class:'sticker sc-sticker', 'data-c':state[index]}));
    }
  }
  const reduceMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  async function animate(token, reverse) {
    const spec = Moves.spec(token, reverse), cube = $('sc-cube');
    if (reduceMotion() || $('speedcube').hidden) return;
    const layer = el('div', {class:'turning-layer'});
    cube.append(layer);
    for (const cubie of [...cube.querySelectorAll(':scope > .cubie')]) {
      if (spec.layers.includes(Number(cubie.dataset.position.split(',')[spec.axisIndex]))) layer.append(cubie);
    }
    const axis = spec.axis.toUpperCase(), speed = Number($('sc-speed').value) || 1;
    const animation = layer.animate([{transform:`rotate${axis}(0deg)`}, {transform:`rotate${axis}(${spec.angle}deg)`}],
      {duration:(Math.abs(spec.angle) === 180 ? 700 : 480) / speed, easing:'cubic-bezier(.35,0,.2,1)', fill:'forwards'});
    currentAnimation = animation;
    // If the page stops painting (hidden tab), finish on a timer so playback never stalls.
    const timer = setTimeout(() => animation.finish(), animation.effect.getTiming().duration + 400);
    try { await animation.finished; } catch {} finally { clearTimeout(timer); currentAnimation = null; }
  }

  // ---- playback -----------------------------------------------------------------------
  function buildTimeline() {
    timeline = [];
    if (!solution) { startState = colors.join(''); return; }
    startState = solution.start;
    const steps = mode === 'cfop' ? solution.cfop.steps : [{...solution.short, stage:'short', title:'Short solution'}];
    steps.forEach((step, s) => step.moves.forEach((token, k) => timeline.push({token, step:s, k, after:step.states[k]})));
  }
  const stateAt = p => p === 0 ? startState : timeline[p - 1].after;
  function currentSteps() { return !solution ? [] : mode === 'cfop' ? solution.cfop.steps : [{...solution.short, stage:'short', title:'Short solution'}]; }
  function describe(token) {
    const spec = Moves.spec(token);
    const turn = token.endsWith('2') ? 'half turn' : token.endsWith("'") ? 'anticlockwise' : 'clockwise';
    return `${spec.name} · ${turn}${spec.rotation ? ' (rotate the whole cube, not counted)' : ''}`;
  }
  function stepIndexAt(p) {
    if (!timeline.length) return -1;
    return p < timeline.length ? timeline[p].step : timeline[timeline.length - 1].step;
  }
  function renderPlayback() {
    const total = timeline.length, steps = currentSteps();
    $('sc-position').max = total; $('sc-position').value = pos; $('sc-position').disabled = !total;
    const turns = timeline.slice(0, pos).filter(m => !Moves.spec(m.token).rotation).length;
    const allTurns = timeline.filter(m => !Moves.spec(m.token).rotation).length;
    $('sc-count').textContent = `${turns} / ${allTurns} moves`;
    const next = timeline[pos];
    const stepIndex = stepIndexAt(pos);
    if (!solution) {
      $('sc-step-name').textContent = 'Solve the cube to play it back'; $('sc-move-now').textContent = '—'; $('sc-move-desc').textContent = '';
    } else if (!next) {
      $('sc-step-name').textContent = 'Solved'; $('sc-move-now').textContent = '✓'; $('sc-move-desc').textContent = 'Every face is one colour. Press ⏮ to try again.';
    } else {
      const step = steps[stepIndex];
      $('sc-step-name').textContent = `${step.title} · move ${next.k + 1} of ${step.moves.length}`;
      $('sc-move-now').textContent = next.token;
      $('sc-move-desc').textContent = 'Next: ' + describe(next.token);
    }
    for (const button of ['sc-start', 'sc-prev', 'sc-prev-step']) $(button).disabled = !total || pos === 0;
    for (const button of ['sc-next', 'sc-next-step', 'sc-play']) $(button).disabled = !total || (pos === total && !playing);
    $('sc-play').textContent = playing ? 'Pause' : 'Play';
    document.querySelectorAll('.sc-move').forEach(chip => {
      const p = Number(chip.dataset.pos), active = chip.dataset.mode === mode;
      chip.classList.toggle('done', active && p < pos);
      chip.classList.toggle('next', active && p === pos);
    });
    document.querySelectorAll('.sc-step').forEach(card => card.classList.toggle('current', mode === 'cfop' && Number(card.dataset.step) === stepIndex && !!next));
    $('sc-short').classList.toggle('current', mode === 'short' && !!next);
  }
  function jump(p) {
    playing = false; playToken++; jumps++; currentAnimation?.finish();
    pos = Math.max(0, Math.min(timeline.length, p));
    buildCube(stateAt(pos)); renderPlayback();
  }
  // Button presses queue up; a press during a turn finishes that turn at once.
  function queueMove(direction) {
    if (animating) currentAnimation?.finish();
    moveQueue = moveQueue.then(() => stepMove(direction)).catch(() => false);
    return moveQueue;
  }
  async function stepMove(direction) {
    if (animating) return false;
    const p = direction > 0 ? pos : pos - 1;
    if (p < 0 || p >= timeline.length) return false;
    animating = true; const version = jumps;
    try {
      await animate(timeline[p].token, direction < 0);
      if (version !== jumps) return false;  // the learner jumped elsewhere mid-turn
      pos += direction;
      buildCube(stateAt(pos));
    } finally { animating = false; }
    renderPlayback();
    return true;
  }
  async function play() {
    if (playing) { playing = false; playToken++; renderPlayback(); return; }
    if (pos >= timeline.length) jump(0);
    playing = true; const token = ++playToken; renderPlayback();
    while (playing && token === playToken && pos < timeline.length) {
      const before = timeline[pos].step;
      if (!await stepMove(1)) break;
      if ($('sc-pause-steps').checked && pos < timeline.length && timeline[pos].step !== before) break;
      await new Promise(r => setTimeout(r, 120 / (Number($('sc-speed').value) || 1)));
    }
    if (token === playToken) playing = false;
    renderPlayback();
  }
  function stepBoundary(direction) {
    if (!timeline.length) return;
    const here = stepIndexAt(pos);
    let target;
    if (direction > 0) {
      target = timeline.findIndex(m => m.step > here);
      if (target < 0) target = timeline.length;
    } else {
      const startOfHere = timeline.findIndex(m => m.step === here);
      const previous = pos > startOfHere ? here : here - 1;
      target = Math.max(0, timeline.findIndex(m => m.step === previous));
      if (pos >= timeline.length) target = timeline.findIndex(m => m.step === timeline[timeline.length - 1].step);
    }
    jump(target);
  }
  function setMode(next) {
    mode = next;
    $('sc-play-cfop').setAttribute('aria-selected', String(mode === 'cfop'));
    $('sc-play-short').setAttribute('aria-selected', String(mode === 'short'));
    buildTimeline(); jump(0);
  }

  // ---- solution -----------------------------------------------------------------------
  function clearSolution() {
    if (!solution && !$('sc-steps').dataset.filled) { buildTimeline(); jump(0); return; }
    solution = null; delete $('sc-steps').dataset.filled;
    $('sc-summary').replaceChildren();
    $('sc-steps').replaceChildren(el('p', {class:'sc-muted', text:'Enter a valid cube and press Solve.'}));
    $('sc-short').hidden = true;
    buildTimeline(); jump(0);
  }
  function moveChips(moves, offset, chipMode) {
    return el('div', {class:'sc-moves'}, ...moves.map((token, k) => el('button', {type:'button',
      class:'sc-move' + (Moves.spec(token).rotation ? ' rotation' : ''), 'data-pos':offset + k, 'data-mode':chipMode,
      title:describe(token), text:token, onclick:() => { if (mode !== chipMode) setMode(chipMode); jump(offset + k); }})));
  }
  async function solve() {
    const button = $('sc-solve');
    button.disabled = true; button.textContent = 'Solving…';
    try {
      const result = await post('/api/speedcube/solve', {colors:colors.join(''), cross_color:$('sc-cross').value, last_layer:$('sc-last-layer').value});
      if (!result.valid) { validation = result; renderValidation(); renderNet(); return; }
      solution = result; renderSolution(); setMode('cfop');
      $('speedcube').querySelector('.sc-trainer').scrollIntoView({behavior:reduceMotion() ? 'auto' : 'smooth', block:'nearest'});
    } catch (error) {
      $('sc-steps').replaceChildren(el('p', {class:'sc-error', text:error.message}));
    } finally { button.textContent = 'Solve'; button.disabled = !validation?.valid; }
  }
  function renderSolution() {
    const {cfop, short} = solution;
    $('sc-steps').dataset.filled = '1';
    const stepCount = cfop.steps.filter(s => s.stage !== 'hold' && (s.moves.length || !cfop.last_layer_only)).length;
    const method = cfop.last_layer === '2look' ? 'beginner 2-look last layer (10 algorithms)' : 'full OLL + PLL (1-look)';
    $('sc-summary').replaceChildren(
      el('div', {}, el('small', {text:'CFOP (human method)'}), el('strong', {text:`${cfop.turns} moves`}), el('span', {text:`${stepCount} steps you can learn and recognise · ${method}`})),
      el('div', {}, el('small', {text:'Short computer solution'}), el('strong', {text:`${short.turns} moves`}), el('span', {text:'Kociemba two-phase search'})),
      ...(cfop.last_layer_only ? [el('p', {class:'sc-ll-note', text:'Only the last layer is left: the white cross, the four F2L pairs and the middle layer are already solved, so this is pure last-layer practice. Switch "Last layer" between full and 2-look to compare.'})] : []),
      el('p', {class:'sc-muted', text:'A computer search finds far shorter solutions, but nobody can plan one in 15 seconds of inspection. CFOP uses more moves in short, recognisable chunks that fingers learn to run fast: top speedcubers average about 50–60 CFOP moves.'}));
    const list = el('ol', {class:'sc-step-list'});
    let offset = 0;
    cfop.steps.forEach((step, s) => {
      if (cfop.last_layer_only && ['cross', 'f2l'].includes(step.stage)) return;  // nothing to do there
      const caseBadge = step.case ? el('span', {class:'sc-badge', text:step.case.name}) : null;
      const count = !step.moves.length ? 'nothing to do' : step.turns ? `${step.turns} move${step.turns === 1 ? '' : 's'}` : 'rotation only';
      list.append(el('li', {class:`sc-step ${step.stage}`, 'data-step':s},
        el('div', {class:'sc-step-head'}, el('span', {class:'sc-tag', text:stageNames[step.stage]}), el('h3', {text:step.title}), caseBadge, el('span', {class:'sc-muted', text:count}),
          el('button', {type:'button', class:'sc-link', text:'Practise this step', onclick:() => { if (mode !== 'cfop') setMode('cfop'); jump(timeline.findIndex(m => m.step === s) >= 0 ? timeline.findIndex(m => m.step === s) : pos); }})),
        step.moves.length ? moveChips(step.moves, offset, 'cfop') : null,
        el('p', {text:step.explanation})));
      offset += step.moves.length;
    });
    $('sc-steps').replaceChildren(list);
    $('sc-short').hidden = false;
    $('sc-short').replaceChildren(el('div', {class:'sc-step-head'}, el('span', {class:'sc-tag', text:'Short'}), el('h3', {text:'Near-optimal solution'}), el('span', {class:'sc-muted', text:`${short.turns} moves`}),
      el('button', {type:'button', class:'sc-link', text:'Play this instead', onclick:() => setMode('short')})),
      short.moves.length ? moveChips(short.moves, 0, 'short') : el('p', {class:'sc-muted', text:'Already solved.'}),
      el('p', {text:'Found by Kociemba’s two-phase algorithm, which first reaches a position that can be finished with only U, D and half turns of the sides, then finishes it. Useful to see how far from solved your cube really is, not as a method to learn.'}));
  }

  // ---- camera scanning --------------------------------------------------------------
  function setInputMode(next) {
    const scan = next === 'scan';
    $('sc-scan').hidden = !scan; $('sc-edit').hidden = scan;
    $('sc-mode-scan').setAttribute('aria-selected', String(scan));
    $('sc-mode-edit').setAttribute('aria-selected', String(!scan));
    if (!scan) stopCamera();
    renderScanFaces();
  }
  function renderScanFaces() {
    const box = $('sc-face-chips'); box.replaceChildren();
    SCAN_ORDER.forEach(([face], k) => {
      const f = FACES.indexOf(face);
      box.append(el('button', {type:'button', class:'sc-face-chip' + (k === scanFace ? ' active' : '') + (scanned.has(face) ? ' done' : ''),
        'data-c':CENTERS[f], 'aria-pressed':String(k === scanFace), onclick:() => { scanFace = k; renderScanFaces(); }},
        el('i'), document.createTextNode(`${NAMES[CENTERS[f]]}${scanned.has(face) ? ' ✓' : ''}`)));
    });
    const [face, text] = SCAN_ORDER[scanFace];
    $('sc-face-instruction').textContent = `Face ${scanFace + 1} of 6 · ${text} Fill the grid with the face.`;
  }
  async function startCamera() {
    if (!navigator.mediaDevices?.getUserMedia) { $('sc-scan-status').textContent = 'This browser has no camera access here. Use a photo or enter the colours.'; return; }
    try {
      stream = await navigator.mediaDevices.getUserMedia({video:{facingMode:{ideal:'environment'}, width:{ideal:1280}, height:{ideal:720}}, audio:false});
    } catch (error) {
      $('sc-scan-status').textContent = `Camera unavailable (${error.name || error.message}). Use a photo or enter the colours.`;
      return;
    }
    const video = $('sc-video');
    video.srcObject = stream; await video.play().catch(() => {});
    $('sc-camera-off').hidden = true; $('sc-capture').disabled = false; $('sc-camera-stop').hidden = false;
    $('sc-video').parentElement.classList.add('live'); $('sc-video').parentElement.classList.remove('has-photo');
    beginScanSession();
    liveTimer = setInterval(drawLive, 150);
  }
  function stopCamera() {
    clearInterval(liveTimer); liveTimer = null;
    if (stream) stream.getTracks().forEach(track => track.stop());
    stream = null;
    if ($('sc-video')) $('sc-video').srcObject = null;
    $('sc-camera-off').hidden = false; $('sc-capture').disabled = true; $('sc-camera-stop').hidden = true;
    $('sc-video').parentElement.classList.remove('live');
  }
  function resetScan() { manual.clear(); scanned.clear(); samples = Array(54).fill(null); scanFace = 0; }
  function beginScanSession() {
    if (scanned.size) return;
    // Start from blank stickers so leftovers from the editor are not mistaken for scans.
    manual.clear(); samples = Array(54).fill(null); $('sc-scramble-note').hidden = true;
    setColors(colors.map((c, i) => i % 9 === 4 ? c : '?'));
  }
  const frameCanvas = document.createElement('canvas');
  function grabFrame(source, width, height) {
    frameCanvas.width = width; frameCanvas.height = height;
    const ctx = frameCanvas.getContext('2d', {willReadFrequently:true});
    ctx.drawImage(source, 0, 0, width, height);
    return ctx;
  }
  function drawOverlay(width, height, readings, image) {
    const canvas = $('sc-overlay'); canvas.width = width; canvas.height = height;
    const ctx = canvas.getContext('2d'), box = Scan.centerBox(width, height), cell = box.size / 3;
    if (image) ctx.drawImage(image, 0, 0, width, height);
    ctx.lineWidth = Math.max(2, width / 320); ctx.strokeStyle = 'rgba(255,255,255,.9)';
    for (let k = 0; k <= 3; k++) {
      ctx.beginPath(); ctx.moveTo(box.x + k * cell, box.y); ctx.lineTo(box.x + k * cell, box.y + box.size); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(box.x, box.y + k * cell); ctx.lineTo(box.x + box.size, box.y + k * cell); ctx.stroke();
    }
    readings.forEach((rgb, k) => {
      const color = Scan.nearest(rgb, references());
      const cx = box.x + (k % 3 + 0.5) * cell, cy = box.y + (Math.floor(k / 3) + 0.5) * cell;
      ctx.beginPath(); ctx.arc(cx, cy, cell * 0.16, 0, Math.PI * 2);
      ctx.fillStyle = getComputedStyle(document.documentElement).getPropertyValue('--sc-' + color) || '#888';
      ctx.fill(); ctx.strokeStyle = '#000'; ctx.lineWidth = 2; ctx.stroke();
    });
  }
  function drawLive() {
    const video = $('sc-video');
    if (!video.videoWidth) return;
    const ctx = grabFrame(video, video.videoWidth, video.videoHeight);
    drawOverlay(video.videoWidth, video.videoHeight, Scan.sampleGrid(ctx, Scan.centerBox(video.videoWidth, video.videoHeight)));
  }
  function references() {
    const refs = {...Scan.DEFAULTS};
    FACES.split('').forEach((face, f) => { if (samples[9 * f + 4]) refs[CENTERS[f]] = samples[9 * f + 4]; });
    return refs;
  }
  function capture(readings) {
    const [face] = SCAN_ORDER[scanFace], f = FACES.indexOf(face);
    readings.forEach((rgb, k) => { samples[9 * f + k] = rgb; manual.delete(9 * f + k); });
    scanned.add(face);
    const fixed = {};
    colors.forEach((c, i) => { if (i % 9 === 4 || (manual.has(i) && c !== '?')) fixed[i] = i % 9 === 4 ? CENTERS[Math.floor(i / 9)] : c; });
    const assigned = Scan.assignBalanced(samples, fixed, references());
    setColors(colors.map((c, i) => samples[i] && !(i in fixed) ? assigned[i] : c));
    $('sc-scan-status').textContent = `${NAMES[CENTERS[f]]} face captured.` + (scanned.size === 6 ? ' All six faces done: check the net, tap any sticker to fix it, then Solve.' : '');
    const next = SCAN_ORDER.findIndex(([name]) => !scanned.has(name));
    if (next >= 0) scanFace = next;
    renderScanFaces();
  }
  function captureVideo() {
    const video = $('sc-video');
    if (!video.videoWidth) return;
    const ctx = grabFrame(video, video.videoWidth, video.videoHeight);
    capture(Scan.sampleGrid(ctx, Scan.centerBox(video.videoWidth, video.videoHeight)));
  }
  function capturePhoto(file) {
    if (!file) return;
    const image = new Image(), url = URL.createObjectURL(file);
    image.onload = () => {
      const scale = Math.min(1, 1280 / Math.max(image.width, image.height));
      const width = Math.round(image.width * scale), height = Math.round(image.height * scale);
      const ctx = grabFrame(image, width, height), readings = Scan.sampleGrid(ctx, Scan.centerBox(width, height));
      beginScanSession();
      drawOverlay(width, height, readings, image);
      $('sc-video').parentElement.classList.add('has-photo');
      capture(readings);
      URL.revokeObjectURL(url);
      $('sc-photo').value = '';
    };
    image.onerror = () => { $('sc-scan-status').textContent = 'Could not read that image.'; URL.revokeObjectURL(url); };
    image.src = url;
  }

  // ---- wiring -------------------------------------------------------------------------
  $('sc-mode-scan').onclick = () => setInputMode('scan');
  $('sc-mode-edit').onclick = () => setInputMode('edit');
  $('sc-camera-start').onclick = startCamera;
  $('sc-camera-stop').onclick = stopCamera;
  $('sc-capture').onclick = captureVideo;
  $('sc-photo').onchange = event => capturePhoto(event.target.files[0]);
  $('sc-solved').onclick = () => { resetScan(); $('sc-scramble-note').hidden = true; setColors(SOLVED); renderScanFaces(); };
  $('sc-clear').onclick = () => { resetScan(); $('sc-scramble-note').hidden = true; setColors(colors.map((c, i) => i % 9 === 4 ? c : '?')); renderScanFaces(); };
  async function loadScramble(kind) {
    try {
      const result = await post('/api/speedcube/scramble', {kind});
      resetScan();
      setColors([...result.colors]);
      const note = $('sc-scramble-note'); note.hidden = false;
      const intro = kind === 'last_layer'
        ? 'Last-layer practice: everything but the top layer is solved. To set it up on a real cube, start solved, hold it with yellow on top and blue in front (white on the bottom), then do: '
        : 'To copy it onto a real cube, start solved with white on top and green in front, then do: ';
      note.replaceChildren(document.createTextNode(intro), el('code', {text:result.scramble}));
      renderScanFaces();
      if (kind === 'last_layer') { await runValidation(); if (validation?.valid) solve(); }
    } catch (error) { $('sc-validation').textContent = error.message; }
  }
  $('sc-scramble').onclick = () => loadScramble('full');
  $('sc-ll-scramble').onclick = () => loadScramble('last_layer');
  $('sc-last-layer').onchange = () => { if (solution) solve(); };
  $('sc-text-load').onclick = () => {
    const text = $('sc-text').value.replace(/\s+/g, '').toUpperCase();
    if (!/^[WYROGB?]{54}$/.test(text)) { $('sc-validation').replaceChildren(el('p', {class:'sc-error', text:'Enter exactly 54 letters, each one of W Y R O G B.'})); return; }
    manual.clear(); setColors([...text]);
  };
  $('sc-solve').onclick = solve;
  $('sc-play-cfop').onclick = () => setMode('cfop');
  $('sc-play-short').onclick = () => { if (solution) setMode('short'); };
  $('sc-start').onclick = () => jump(0);
  $('sc-prev').onclick = () => { playing = false; playToken++; queueMove(-1); };
  $('sc-next').onclick = () => { playing = false; playToken++; queueMove(1); };
  $('sc-prev-step').onclick = () => stepBoundary(-1);
  $('sc-next-step').onclick = () => stepBoundary(1);
  $('sc-play').onclick = play;
  $('sc-position').oninput = () => jump(Number($('sc-position').value));
  $('sc-view').oninput = () => { $('sc-cube').style.transform = `rotateX(-24deg) rotateY(${$('sc-view').value}deg)`; };
  document.addEventListener('keydown', event => {
    if ($('speedcube').hidden || event.target.closest('input,textarea,select') || event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.key === 'ArrowRight') { event.preventDefault(); $('sc-next').click(); }
    else if (event.key === 'ArrowLeft') { event.preventDefault(); $('sc-prev').click(); }
    else if (event.key === ' ' && !event.target.closest('button')) { event.preventDefault(); play(); }
  });
  document.addEventListener('panelchange', event => {
    document.body.dataset.panel = event.detail;
    if (event.detail !== 'speedcube') { stopCamera(); playing = false; playToken++; }
  });

  renderPalette(); renderScanFaces(); setInputMode('edit'); setColors(SOLVED);
})();
