/* HieroLens front end - talks to the Flask backend (/api/...). No build step needed. */
const $ = id => document.getElementById(id);
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

/* ===================== language ===================== */
let lang = 'en';
try { const saved = localStorage.getItem('hl-lang'); if (saved) lang = saved; else if ((navigator.language || '').startsWith('ar')) lang = 'ar'; } catch (e) {}
function t(key, vars) {
  let s = (I18N[lang] && I18N[lang][key]) || I18N.en[key] || key;
  if (vars) for (const k in vars) s = s.replaceAll('{' + k + '}', vars[k]);
  return s;
}
function applyLang() {
  document.documentElement.lang = lang;
  document.documentElement.dir = lang === 'ar' ? 'rtl' : 'ltr';
  $('langBtn').textContent = lang === 'ar' ? 'English' : 'العربية';
  document.querySelectorAll('[data-i18n]').forEach(el => { el.textContent = t(el.dataset.i18n); });
  document.querySelectorAll('[data-i18n-html]').forEach(el => { el.innerHTML = t(el.dataset.i18nHtml); });
  buildSelects();
  setReadyText();
  updatePlayButtons();
  if (last) {
    renderAll(last);
    if (activeRTab === 'sum') mountViewer('mini');
  }
  if (srcLabel && !last) say(t('sampleLoaded', {l: srcLabel}));
}
$('langBtn').onclick = () => {
  lang = lang === 'ar' ? 'en' : 'ar';
  try { localStorage.setItem('hl-lang', lang); } catch (e) {}
  applyLang();
};

function buildSelects() {
  const m = $('method'), r = $('relief');
  const mv = m.value || 'template', rv = r.value || 'blend';
  m.innerHTML = METHODS.map(x => `<option value="${x}">${esc(t('m_' + x))}</option>`).join('');
  m.value = METHODS.includes(mv) ? mv : 'template';
  r.innerHTML = ['blend', 'sfs', 'tophat'].map(x => `<option value="${x}">${esc(t('r_' + x))}</option>`).join('');
  r.value = rv;
}

/* ===================== server status ===================== */
let libReady = false;
function setReadyText() {
  const el = $('ready');
  el.classList.toggle('ok', libReady);
  $('readyTxt').textContent = libReady ? t('libReady') : t('loadingLib');
}
async function pollStatus() {
  try {
    const j = await (await fetch('/api/status')).json();
    libReady = !!j.library_ready;
  } catch (e) { libReady = false; }
  setReadyText();
  if (!libReady) setTimeout(pollStatus, 1500); else loadSamples();
}

/* ===================== helpers ===================== */
function say(msg, kind) { const s = $('status'); s.textContent = msg || ''; s.className = 'status' + (kind ? ' ' + kind : ''); }
async function post(url, fd, method) {
  let r;
  try { r = await fetch(url, {method: method || 'POST', body: fd}); }
  catch (e) { throw new Error(t('noServer')); }
  let j; try { j = await r.json(); } catch { throw new Error(t('serverErr') + ' (' + r.status + ')'); }
  if (!r.ok || j.ok === false) { const e = new Error(j.error || (t('serverErr') + ' (' + r.status + ')')); e.data = j; throw e; }
  return j;
}
function busy(btn, on, label) {
  btn.disabled = on;
  btn.innerHTML = on ? '<span class="spin"></span><span>' + esc(label) + '</span>' : '<span>' + esc(label) + '</span>';
}
function fig(src, cap, cls) { return `<figure class="${cls || ''}"><img src="${src}" alt="${esc(cap)}"><figcaption>${esc(cap)}</figcaption></figure>`; }

function toast(msg, kind) {
  const box = $('toastBox');
  if (!box || !msg) return;
  const el = document.createElement('div');
  el.className = 'toast' + (kind ? ' ' + kind : '');
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .25s'; setTimeout(() => el.remove(), 260); }, 2800);
}

function animateMeter(root) {
  const bar = root.querySelector('.verdict .meter i');
  const num = root.querySelector('.verdict .pct-num');
  if (!bar) return;
  const target = parseInt(bar.dataset.pct || '0', 10);
  bar.style.width = '0%';
  requestAnimationFrame(() => { bar.style.width = target + '%'; });
  if (num) {
    const t0 = performance.now();
    const step = now => {
      const p = Math.min(1, (now - t0) / 520);
      num.textContent = Math.round(target * (1 - Math.pow(1 - p, 3))) + '%';
      if (p < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }
}

/* ===================== samples + hero ===================== */
let samples = [], srcLabel = null;
async function loadSamples() {
  try {
    samples = (await (await fetch('/api/samples')).json()).samples || [];
  } catch (e) { samples = []; }
  const box = $('samples');
  box.innerHTML = '';
  samples.forEach((s, i) => {
    const b = document.createElement('button');
    b.type = 'button'; b.title = s.label; b.setAttribute('aria-pressed', 'false'); b.dataset.i = i;
    b.innerHTML = `<img src="/samples/${encodeURIComponent(s.file)}" alt="${esc(s.label)}">`;
    b.onclick = () => pickSample(i);
    box.appendChild(b);
  });
  heroTiles();
}
function heroTiles() {
  const pick = [], seen = new Set();
  for (let i = 0; i < samples.length && pick.length < 4; i++) {
    const s = samples[i];
    if (!seen.has(s.label)) { seen.add(s.label); pick.push({s, i}); }
  }
  const tiles = $('tiles');
  tiles.innerHTML = pick.map(({s, i}) =>
    `<button type="button" class="tile" data-idx="${i}" title="${esc(s.label)}"><img src="/samples/${encodeURIComponent(s.file)}" alt="${esc(s.label)}"><b>${esc(s.label)}</b></button>`
  ).join('');
  tiles.querySelectorAll('.tile').forEach(btn => {
    btn.onclick = async () => {
      $('bench').scrollIntoView({behavior: 'smooth', block: 'start'});
      await pickSample(Number(btn.dataset.idx));
      analyze();
    };
  });
  const slab = $('slab');
  slab.style.setProperty('--sw', slab.clientWidth + 'px');
  slab.classList.remove('go'); void slab.offsetWidth; slab.classList.add('go');
  [...tiles.children].forEach((el, i) => setTimeout(() => el.classList.add('read'), 700 + i * 380));
}
async function pickSample(i) {
  const s = samples[i];
  const blob = await (await fetch('/samples/' + encodeURIComponent(s.file))).blob();
  setFile(new File([blob], s.file, {type: blob.type || 'image/png'}), s.label, i);
}

/* ===================== file chooser (inscription) ===================== */
let file = null, last = null;
function setInputType(v) {
  inputType = v;
  document.querySelectorAll('#inputType button').forEach(x => x.setAttribute('aria-pressed', String(x.dataset.v === v)));
}
function setFile(f, sample, sampleIndex) {
  if (!f || !f.type.startsWith('image/')) { say(t('badFile'), 'err'); return; }
  file = f; srcLabel = sample || null;
  $('dropImg').src = URL.createObjectURL(f);
  $('dropName').textContent = f.name;
  $('dropEmpty').hidden = true; $('dropFull').hidden = false;
  $('go').disabled = false;
  document.querySelectorAll('#samples button').forEach(b => b.setAttribute('aria-pressed', String(sampleIndex !== undefined && +b.dataset.i === sampleIndex)));
  say(sample ? t('sampleLoaded', {l: sample}) : f.name);
  busy($('go'), false, t('analyze'));
}
$('file').onchange = e => setFile(e.target.files[0]);
function dropZone(zone, onFile) {
  ['dragover', 'dragenter'].forEach(ev => zone.addEventListener(ev, e => { e.preventDefault(); zone.classList.add('over'); }));
  ['dragleave', 'drop'].forEach(ev => zone.addEventListener(ev, e => { e.preventDefault(); zone.classList.remove('over'); }));
  zone.addEventListener('drop', e => onFile(e.dataTransfer.files[0]));
}
dropZone($('drop'), f => setFile(f));

let inputType = 'auto';
document.querySelectorAll('#inputType button').forEach(b => b.onclick = () => setInputType(b.dataset.v));

/* ===================== result tabs ===================== */
let activeRTab = 'sum';

function showR(tab) {
  activeRTab = tab;
  document.querySelectorAll('#rtabs button').forEach(b => b.setAttribute('aria-selected', String(b.dataset.r === tab)));
  ['sum', 'sym', 'edg', 'rel'].forEach(k => { const p = $('r-' + k); p.hidden = k !== tab; p.classList.toggle('on', k === tab); });
  if (tab === 'sum') mountViewer('mini');
  else if (tab === 'rel') mountViewer('full');
  else stopAnim();
}
document.querySelectorAll('#rtabs button').forEach(b => b.onclick = () => showR(b.dataset.r));
['sym', 'edg', 'rel'].forEach(k => $('r-' + k).hidden = true);

/* ===================== analyze ===================== */
async function analyze() {
  if (!file) { say(t('choosePhotoFirst'), 'err'); return; }
  busy($('go'), true, t('analyzing'));
  say(libReady ? t('analyzing') : t('firstRun'));
  const fd = new FormData();
  fd.append('image', file);
  fd.append('method', $('method').value);
  fd.append('relief', $('relief').value);
  fd.append('input_type', inputType);
  fd.append('azimuth', $('azimuth').value);
  fd.append('elevation', $('elevation').value);
  try {
    const j = await post('/api/analyze', fd);
    j.sample = srcLabel;
    last = j; edge = 'canny'; invertEdges = false; compareLayer = 'enhanced'; comparePos = 55;
    selectedSym = 0; selectedCand = 0; meshData = null;
    $('empty').hidden = true; $('rtabs').hidden = false;
    renderAll(j);
    showR('sum');
    loadMesh(j.job);
    say(t('done') + ' ' + t('foundN', {n: j.symbol_count}), 'ok');
    toast(t('done') + ' ' + t('foundN', {n: j.symbol_count}), 'ok');
    libReady = true; setReadyText();
  } catch (e) { say(e.message, 'err'); }
  busy($('go'), false, t('analyze'));
}
$('go').onclick = analyze;
$('tryDemo').onclick = async () => {
  if (!samples.length) { await loadSamples(); }
  if (!samples.length) { say(t('noSamples'), 'err'); return; }
  await pickSample(0); analyze();
};

/* ===================== render results ===================== */
let edge = 'canny', invertEdges = false, compareLayer = 'enhanced', comparePos = 55;
let selectedSym = 0, selectedCand = 0;

function renderAll(j) { renderSummary(j); renderSymbols(j); renderEdges(j); }

const ALGO_REC = {
  template: ['Normalized Cross-Correlation (TM_CCOEFF_NORMED)'],
  contour:  ['Contour Matching (cv2.matchShapes)'],
  hu:       ['Log Hu Moments (L1)'],
  fourier:  ['Fourier Descriptors (FFT, L2)'],
  signature:['Centroid Signature (FFT Circular Dist)'],
  chain:    ['Freeman 8-Dir Chain Code (L1)'],
  hough:    ['Hough LinesP & HoughCircles'],
  fused:    ['Min-Max Weighted Fusion (NCC + Contour + Hu + Fourier + Signature + Chain + Hough)']
};
const ALGO_3D = {
  blend:  ['Top/Bottom-Hat Height', 'Shape from Shading (Pentland FFT)', 'Distance Transform Extrusion'],
  sfs:    ['Shape from Shading (Pentland FFT)', 'Distance Transform Extrusion'],
  tophat: ['Top/Bottom-Hat Height', 'Distance Transform Extrusion']
};

function renderAlgosHtml(j) {
  const rel = j.relief || $('relief').value || 'blend';
  const seg = j.mode === 'single'
    ? ['Otsu Thresholding', 'Connected Components', '64×64 Normalization']
    : ['Otsu / Local Adaptive Threshold', 'Morphological Open & Dilate', '8-Connected Components'];
  const rows = [
    [t('algoPrep'),  ['Gaussian Illumination Norm', 'Median + Bilateral Filter', 'CLAHE', 'Top-Hat & Black-Hat']],
    [t('algoSeg'),   seg],
    [t('algoEdges'), ['Canny', 'Sobel', 'Laplacian']],
    [t('algoRec'),   ALGO_REC[j.method] || [j.method]],
    [t('algo3d'),    ALGO_3D[rel] || ALGO_3D.blend]
  ];
  return `<div class="algo-panel">
    <h4>${esc(t('algoTitle'))}</h4>
    <div class="algo-list">${rows.map(([st, list]) =>
      `<div class="algo-row"><span class="algo-stage">${esc(st)}</span>${list.map(n => `<span class="algo-pill">${esc(n)}</span>`).join('')}</div>`
    ).join('')}</div>
  </div>`;
}

function renderSummary(j) {
  const el = $('r-sum');
  // Detach shared viewer host before replacing innerHTML so the WebGL canvas is preserved
  const host = $('viewerHost');
  if (el.contains(host)) { host.hidden = true; document.body.appendChild(host); }

  let leftHtml = '';
  if (j.mode === 'single' && j.symbols.length) {
    const s = j.symbols[0];
    const cands = s.candidates || [];
    const activeCand = cands[selectedCand] || {label: s.label, similarity: s.similarity};
    const pct = Math.round((activeCand.similarity || 0) * 100);
    let chip = '';
    if (j.sample) {
      const ok = j.sample === s.label;
      chip = `<span class="chip ${ok ? 'good' : 'bad'}">${esc(t('expected'))}: <b>${esc(j.sample)}</b> · ${esc(ok ? t('correct') : t('differs'))}</span>`;
    }
    const others = cands.map((c, idx) =>
      `<button type="button" class="chip${idx === selectedCand ? ' active' : ''}" data-cand="${idx}"><b>${esc(c.label)}</b> ${Math.round(c.similarity * 100)}%</button>`).join('');
    leftHtml += `<div class="verdict-card"><div class="verdict">
      ${fig(j.images.original, t('yourSymbol'))}
      <div class="arrow" aria-hidden="true">→</div>
      ${activeCand.label ? `<figure><img src="/ref/${encodeURIComponent(activeCand.label)}.png" alt=""><figcaption>${esc(t('bestMatch'))}</figcaption></figure>` : '<div></div>'}
      <div class="txt">
        <div class="name">${esc(activeCand.label || '?')}</div>
        <div class="sub">${esc(t('confidence'))}: <span class="pct-num">${pct}%</span> · ${esc(t('methodUsed'))}: ${esc(t('m_' + j.method))}</div>
        <div class="meter" role="img" aria-label="${pct}%"><i data-pct="${pct}" style="width:${pct}%"></i></div>
      </div></div>
      <div class="chips">${chip}${others ? `<span class="hint">${esc(t('alsoLike'))}:</span>` + others : ''}</div>
      ${j.fallback ? `<p class="chip note">${esc(t('fallbackNote'))}</p>` : ''}</div>`;
  } else {
    const note = j.symbol_count > j.symbols.length ? ' (' + t('showingFirst', {n: j.symbols.length}) + ')' : '';
    leftHtml += `<div class="verdict-card">
      ${fig(j.images.annotated, t('foundN', {n: j.symbol_count}) + note)}
      <div class="chips">${j.symbols.slice(0, 24).map((s, idx) =>
        `<button type="button" class="chip" data-jump-sym="${idx}"><b>#${s.index}</b> ${esc(s.label || '?')} · ${Math.round(s.similarity * 100)}%</button>`).join('')}</div>
    </div>`;
  }

  // Side-by-side showcase: Recognition Verdict + Always-Live Rotating 3D Vitrine
  let html = `<div class="sum-showcase">
    ${leftHtml}
    <div class="live3d">
      <div class="live3d-head">
        <div><h3>${esc(t('live3dTitle'))}</h3><small>${esc(t('live3dHint'))}</small></div>
        <div class="live3d-actions">
          <button type="button" class="btn ghost small${autoRotate ? ' active' : ''}" id="miniPlay">${esc(autoRotate ? t('pause3d') : t('play3d'))}</button>
          <button type="button" class="btn small" id="openStudio">${esc(t('openStudio3d'))}</button>
        </div>
      </div>
      <div id="viewerMiniSlot"></div>
    </div>
  </div>`;

  // Bottom row: Interactive before/after comparison slider + Explanation
  const afterSrc = compareLayer === 'cleaned' ? j.images.preprocessed : j.images.enhanced;
  const afterLbl = compareLayer === 'cleaned' ? t('compareCleaned') : t('compareEnhanced');
  html += `<div class="sum-bottom">
    <div class="compare-box">
      <div class="compare-head">
        <h4>${esc(t('compareTitle'))}</h4>
        <div class="seg2 compact" role="group">
          <button type="button" data-cl="enhanced" aria-pressed="${compareLayer === 'enhanced'}">${esc(t('compareEnhanced'))}</button>
          <button type="button" data-cl="cleaned" aria-pressed="${compareLayer === 'cleaned'}">${esc(t('compareCleaned'))}</button>
        </div>
      </div>
      <div class="compare-stage${j.mode === 'single' ? ' small' : ''}" id="compareStage">
        <img src="${j.images.original}" alt="${esc(t('original'))}">
        <div class="compare-after" id="compareAfter"><img src="${afterSrc}" alt="${esc(afterLbl)}"></div>
        <div class="compare-line" id="compareLine"></div>
        <div class="compare-knob" id="compareKnob">⇆</div>
        <span class="compare-tag left">${esc(t('original'))}</span>
        <span class="compare-tag right">${esc(afterLbl)}</span>
      </div>
    </div>
    <div class="sum-side">
      ${renderAlgosHtml(j)}
      <div class="explain">${j.mode === 'single' && j.symbols.length ? t('explainSingle') : t('explainMany', {n: j.symbol_count})}</div>
    </div>
  </div>`;

  el.innerHTML = html;

  // Bind candidate chips
  el.querySelectorAll('[data-cand]').forEach(b => b.onclick = () => {
    selectedCand = Number(b.dataset.cand);
    renderSummary(j);
    if (activeRTab === 'sum') mountViewer('mini');
  });
  // Bind symbol jump chips
  el.querySelectorAll('[data-jump-sym]').forEach(b => b.onclick = () => {
    selectedSym = Number(b.dataset.jumpSym);
    renderSymbols(j);
    showR('sym');
  });
  // Bind live 3D controls
  $('miniPlay').onclick = togglePlayState;
  $('openStudio').onclick = () => showR('rel');
  // Bind comparison layer toggle + drag slider
  el.querySelectorAll('[data-cl]').forEach(b => b.onclick = () => {
    compareLayer = b.dataset.cl;
    renderSummary(j);
    if (activeRTab === 'sum') mountViewer('mini');
  });
  initCompareSlider();
  animateMeter(el);
}

function initCompareSlider() {
  const stage = $('compareStage'), after = $('compareAfter'), line = $('compareLine'), knob = $('compareKnob');
  if (!stage) return;
  const setPos = pct => {
    comparePos = Math.max(2, Math.min(98, pct));
    after.style.clipPath = `inset(0 0 0 ${comparePos}%)`;
    line.style.left = comparePos + '%';
    knob.style.left = comparePos + '%';
  };
  setPos(comparePos);
  let dragging = false;
  const update = e => {
    const r = stage.getBoundingClientRect();
    setPos(((e.clientX - r.left) / Math.max(r.width, 1)) * 100);
  };
  stage.addEventListener('pointerdown', e => { dragging = true; stage.setPointerCapture(e.pointerId); update(e); });
  stage.addEventListener('pointerup', () => dragging = false);
  stage.addEventListener('pointermove', e => { if (dragging) update(e); });
}

function renderSymbols(j) {
  const el = $('r-sym');
  if (!j.symbols.length) { el.innerHTML = `<p class="hint" style="color:var(--sand-mute)">${esc(t('foundN', {n: 0}))}</p>`; return; }
  if (selectedSym >= j.symbols.length) selectedSym = 0;
  const cur = j.symbols[selectedSym];
  const candChips = (cur.candidates || []).map(c =>
    `<span class="chip"><b>${esc(c.label)}</b> ${Math.round(c.similarity * 100)}%</span>`).join('');

  el.innerHTML = `<div class="chips" style="margin-bottom:6px"><span class="chip note">${esc(t('foundN', {n: j.symbol_count}))}</span></div>
    <p class="hint" style="color:var(--sand-mute)">${esc(t('symInspectorHint'))}</p>
    <div class="sym-inspector">
      ${fig(cur.mask, `#${cur.index} · ${t('symMaskLabel')}`)}
      ${fig(cur.view, t('symShapeLabel'))}
      <div>
        <div style="font:700 28px/1.1 var(--display);margin-bottom:6px">${esc(cur.label || '?')}</div>
        <div class="hint" style="color:var(--sand-mute);margin-bottom:10px">${esc(t('shapeViews'))}</div>
        <div class="chips">${candChips}</div>
      </div>
    </div>
    <div class="sgrid">` + j.symbols.map((s, idx) => {
      const pct = Math.round(s.similarity * 100);
      const alt = s.candidates.slice(1).map(c => esc(c.label) + ' ' + Math.round(c.similarity * 100) + '%').join(' · ');
      return `<div class="sym${idx === selectedSym ? ' active' : ''}" data-sidx="${idx}"><div class="two"><img src="${s.mask}" alt="#${s.index}">
        ${s.label ? `<img src="/ref/${encodeURIComponent(s.label)}.png" alt="${esc(s.label)}">` : '<span></span>'}</div>
        <div class="lab">${esc(s.label || '?')}</div>
        <div class="meter"><i style="width:${pct}%"></i></div>
        <small>#${s.index} · ${pct}%</small><small>${alt}</small></div>`;
    }).join('') + '</div>';

  el.querySelectorAll('[data-sidx]').forEach(card => card.onclick = () => {
    selectedSym = Number(card.dataset.sidx);
    renderSymbols(j);
  });
}

function renderEdges(j) {
  const el = $('r-edg');
  const modes = ['canny', 'sobel', 'laplacian', 'all'];
  let viewHtml = '';
  if (edge === 'all') {
    viewHtml = `<div class="edges3${invertEdges ? ' inv-edges' : ''}">
      ${fig(j.images.edges.canny, t('c_canny'))}
      ${fig(j.images.edges.sobel, t('c_sobel'))}
      ${fig(j.images.edges.laplacian, t('c_laplacian'))}
    </div>`;
  } else {
    viewHtml = `<div class="pair${j.mode === 'single' ? ' small' : ''}${invertEdges ? ' inv-edges' : ''}">
      ${fig(j.images.preprocessed, t('preprocessed'))}
      ${fig(j.images.edges[edge], t('outlineOf') + ': ' + t('c_' + edge))}
    </div>`;
  }
  el.innerHTML = `<div style="display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:14px">
    <div class="seg2" style="margin-bottom:0" role="group">${modes.map(k =>
      `<button type="button" data-e="${k}" aria-pressed="${k === edge}">${esc(t('c_' + k))}</button>`).join('')}</div>
    <button type="button" class="btn ghost small${invertEdges ? ' active' : ''}" id="invEdgesBtn">${esc(t('invertEdges'))}</button>
  </div>${viewHtml}`;
  el.querySelectorAll('[data-e]').forEach(b => b.onclick = () => { edge = b.dataset.e; renderEdges(j); });
  $('invEdgesBtn').onclick = () => { invertEdges = !invertEdges; renderEdges(j); };
}

/* ===================== 3D viewer (Three.js r128, live auto-rotating solid relief) ===================== */
let renderer, scene, camera, pivot, mesh, light, fillLight;
let baseScale = 1, dist = 2.8, meshData = null;
let autoRotate = true, motionMode = 'orbit', matPreset = 'sand', isWireframe = false;
let animId = null, lastFrame = 0, animClock = 0, userDragging = false;

const MATS = {
  sand:   {color: 0xd9c9a0, roughness: 0.88, metalness: 0.04},
  gold:   {color: 0xe6be5a, roughness: 0.34, metalness: 0.68},
  lapis:  {color: 0x2a4da8, roughness: 0.52, metalness: 0.18},
  basalt: {color: 0x454a54, roughness: 0.78, metalness: 0.12}
};

function updatePlayButtons() {
  const lbl = autoRotate ? t('pause3d') : t('play3d');
  if ($('togglePlay')) { $('togglePlay').textContent = lbl; $('togglePlay').classList.toggle('active', autoRotate); }
  if ($('miniPlay')) { $('miniPlay').textContent = lbl; $('miniPlay').classList.toggle('active', autoRotate); }
}
function togglePlayState() {
  autoRotate = !autoRotate;
  updatePlayButtons();
  if (autoRotate && (activeRTab === 'sum' || activeRTab === 'rel')) startAnim();
}

function mountViewer(where) {
  const slot = where === 'mini' ? $('viewerMiniSlot') : $('viewerFullSlot');
  const host = $('viewerHost');
  if (!slot || !host) return;
  if (host.parentElement !== slot) slot.appendChild(host);
  host.hidden = false;
  ensureViewer();
  startAnim();
}

function initViewer() {
  const el = $('viewerHost');
  if (typeof THREE === 'undefined') { el.innerHTML = '<p style="color:#fff;padding:20px">three.min.js is missing (frontend/static/vendor).</p>'; return false; }
  try { renderer = new THREE.WebGLRenderer({antialias: true}); }
  catch (e) { el.innerHTML = '<p style="color:#fff;padding:20px">WebGL is not available in this browser.</p>'; return false; }
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  el.appendChild(renderer.domElement);
  scene = new THREE.Scene(); scene.background = new THREE.Color(0x070c1c);
  camera = new THREE.PerspectiveCamera(40, 1, 0.1, 50);
  scene.add(new THREE.AmbientLight(0xf6ecd2, 0.34));
  light = new THREE.DirectionalLight(0xffdf8e, 1.18); scene.add(light);
  fillLight = new THREE.DirectionalLight(0x26e6d0, 0.48); fillLight.position.set(-4, -3, -3); scene.add(fillLight);
  const rim = new THREE.DirectionalLight(0x8b6cff, 0.28); rim.position.set(3, -4, -4); scene.add(rim);
  pivot = new THREE.Group(); scene.add(pivot);

  let drag = null;
  el.addEventListener('pointerdown', e => { drag = {x: e.clientX, y: e.clientY}; userDragging = true; el.setPointerCapture(e.pointerId); });
  el.addEventListener('pointerup', () => { drag = null; userDragging = false; });
  el.addEventListener('pointercancel', () => { drag = null; userDragging = false; });
  el.addEventListener('pointermove', e => {
    if (!drag) return;
    pivot.rotation.z += (e.clientX - drag.x) * 0.009;
    pivot.rotation.x = Math.max(-1.65, Math.min(0.45, pivot.rotation.x + (e.clientY - drag.y) * 0.009));
    drag = {x: e.clientX, y: e.clientY}; draw();
  });
  el.addEventListener('dblclick', resetView);
  el.addEventListener('wheel', e => { e.preventDefault(); dist = Math.max(1.2, Math.min(8, dist * (1 + Math.sign(e.deltaY) * 0.08))); placeCamera(); draw(); }, {passive: false});
  new ResizeObserver(resizeViewer).observe(el);
  resetView(); setLight(); updatePlayButtons();
  return true;
}

function ensureViewer() {
  if (!renderer && !initViewer()) return;
  resizeViewer();
  if (meshData) buildMesh();
}
function placeCamera() { if (camera) { camera.position.set(0, 0, dist); camera.lookAt(0, 0, 0); } }
function resetView() { if (!pivot) return; animClock = 0; pivot.rotation.set(-0.72, 0, 0.2); dist = 2.8; placeCamera(); draw(); }
function setLight() {
  if (!light) return;
  const a = $('lightAz').value * Math.PI / 180, e = $('lightEl').value * Math.PI / 180;
  light.position.set(Math.cos(a) * Math.cos(e), Math.sin(a) * Math.cos(e), Math.sin(e)).multiplyScalar(6); draw();
}
function resizeViewer() {
  if (!renderer) return; const el = $('viewerHost'); const w = el.clientWidth, h = el.clientHeight; if (!w || !h) return;
  renderer.setSize(w, h, false); camera.aspect = w / h; camera.updateProjectionMatrix(); draw();
}
function draw() { if (renderer) renderer.render(scene, camera); }

function startAnim() {
  if (animId !== null) return;
  lastFrame = performance.now();
  const tick = now => {
    animId = requestAnimationFrame(tick);
    const dt = Math.min((now - lastFrame) / 1000, 0.05);
    lastFrame = now;
    if (!renderer || !pivot || $('viewerHost').hidden) return;
    if (autoRotate && !userDragging && mesh) {
      const spd = parseFloat($('rotSpeed').value || '0.9');
      animClock += dt * spd;
      if (motionMode === 'orbit') {
        pivot.rotation.z += dt * spd * 0.65;
        pivot.rotation.x = -0.68 + Math.sin(animClock * 1.15) * 0.24;
      } else if (motionMode === 'spin') {
        pivot.rotation.z += dt * spd * 0.85;
      } else {
        pivot.rotation.z = Math.sin(animClock * 1.2) * 0.62;
        pivot.rotation.x = -0.72 + Math.cos(animClock * 0.9) * 0.16;
      }
      draw();
    }
  };
  animId = requestAnimationFrame(tick);
}
function stopAnim() {
  if (animId !== null) { cancelAnimationFrame(animId); animId = null; }
}

async function loadMesh(id) {
  try {
    meshData = await (await fetch('/api/mesh/' + id)).json();
    $('dlObj').href = '/download/' + id + '/obj'; $('dlStl').href = '/download/' + id + '/stl';
    if (activeRTab === 'sum' || activeRTab === 'rel') ensureViewer();
  } catch (e) { /* viewer remains empty */ }
}
function buildMesh() {
  if (!meshData || !renderer) return;
  const m = meshData; meshData = null;
  if (mesh) { pivot.remove(mesh); mesh.geometry.dispose(); }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.BufferAttribute(new Float32Array(m.vertices), 3));
  g.setIndex(m.faces); g.computeVertexNormals(); g.center(); g.computeBoundingBox();
  const s = g.boundingBox.getSize(new THREE.Vector3()); baseScale = 2.05 / Math.max(s.x, s.y);
  const p = MATS[matPreset] || MATS.sand;
  mesh = new THREE.Mesh(g, new THREE.MeshStandardMaterial({
    color: p.color, roughness: p.roughness, metalness: p.metalness,
    wireframe: isWireframe, side: THREE.DoubleSide
  }));
  pivot.add(mesh); applyZ(); resetView(); startAnim();
}
function applyMaterial() {
  if (!mesh) return;
  const p = MATS[matPreset] || MATS.sand;
  mesh.material.color.setHex(p.color);
  mesh.material.roughness = p.roughness;
  mesh.material.metalness = p.metalness;
  mesh.material.wireframe = isWireframe;
  mesh.material.needsUpdate = true;
  draw();
}
function applyZ() { if (mesh) { mesh.scale.set(baseScale, baseScale, baseScale * $('zs').value); draw(); } }

$('zs').oninput = applyZ;
$('lightAz').oninput = $('lightEl').oninput = setLight;
$('resetView').onclick = resetView;
$('snap3d').onclick = () => {
  if (!renderer) return;
  draw();
  const a = document.createElement('a');
  a.href = renderer.domElement.toDataURL('image/png');
  a.download = 'hierolens_3d_relief.png';
  a.click();
  toast(t('snapSaved'), 'ok');
};
$('togglePlay').onclick = togglePlayState;
$('toggleWire').onclick = () => {
  isWireframe = !isWireframe;
  $('toggleWire').setAttribute('aria-pressed', String(isWireframe));
  $('toggleWire').classList.toggle('active', isWireframe);
  applyMaterial();
};
document.querySelectorAll('#motionMode button').forEach(b => b.onclick = () => {
  motionMode = b.dataset.m;
  document.querySelectorAll('#motionMode button').forEach(x => x.setAttribute('aria-pressed', String(x === b)));
});
document.querySelectorAll('#matPicker button').forEach(b => b.onclick = () => {
  matPreset = b.dataset.mat;
  document.querySelectorAll('#matPicker button').forEach(x => x.setAttribute('aria-pressed', String(x === b)));
  applyMaterial();
});

/* ===================== interactive ambient effects + lightbox ===================== */
function initDust() {
  const c = $('dustCanvas');
  if (!c || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const ctx = c.getContext('2d');
  let w = 0, h = 0, mx = -999, my = -999, tick = 0;
  const resize = () => { w = c.width = window.innerWidth; h = c.height = window.innerHeight; };
  resize();
  window.addEventListener('resize', resize);
  window.addEventListener('pointermove', e => { mx = e.clientX; my = e.clientY; }, {passive: true});
  const stars = Array.from({length: 48}, () => ({
    x: Math.random() * w, y: Math.random() * h,
    r: 0.6 + Math.random() * 1.1,
    phase: Math.random() * Math.PI * 2,
    spd: 0.015 + Math.random() * 0.025
  }));
  const pts = Array.from({length: 46}, () => ({
    x: Math.random() * w, y: Math.random() * h,
    r: 1.0 + Math.random() * 2.2,
    vx: (Math.random() - 0.5) * 0.25, vy: -0.14 - Math.random() * 0.34,
    a: 0.22 + Math.random() * 0.5,
    kind: Math.random() < 0.26 ? 'cyan' : (Math.random() < 0.15 ? 'amethyst' : 'gold')
  }));
  const step = () => {
    tick += 1;
    ctx.clearRect(0, 0, w, h);
    if (mx > 0 && my > 0) {
      const aura = ctx.createRadialGradient(mx, my, 0, mx, my, 210);
      aura.addColorStop(0, 'rgba(38,230,208,0.08)');
      aura.addColorStop(0.45, 'rgba(245,197,86,0.04)');
      aura.addColorStop(1, 'transparent');
      ctx.fillStyle = aura;
      ctx.fillRect(mx - 210, my - 210, 420, 420);
    }
    for (const s of stars) {
      const tw = 0.2 + 0.55 * (0.5 + 0.5 * Math.sin(s.phase + tick * s.spd));
      ctx.beginPath();
      ctx.arc(s.x % Math.max(w, 1), s.y % Math.max(h, 1), s.r, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(255,244,214,${tw.toFixed(2)})`;
      ctx.fill();
    }
    for (const p of pts) {
      const dx = p.x - mx, dy = p.y - my, d2 = dx * dx + dy * dy;
      if (d2 < 16000 && d2 > 1) { p.x += dx / Math.sqrt(d2) * 0.7; p.y += dy / Math.sqrt(d2) * 0.7; }
      p.x += p.vx; p.y += p.vy;
      if (p.y < -8) { p.y = h + 8; p.x = Math.random() * w; }
      if (p.x < -8) p.x = w + 8; else if (p.x > w + 8) p.x = -8;
      ctx.beginPath();
      ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
      ctx.fillStyle = p.kind === 'cyan'
        ? `rgba(38,230,208,${p.a})`
        : p.kind === 'amethyst'
          ? `rgba(139,108,255,${p.a})`
          : `rgba(245,197,86,${p.a})`;
      ctx.fill();
    }
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

function initDecorEffects() {
  document.querySelectorAll('.kind').forEach(el => {
    el.addEventListener('pointermove', e => {
      const r = el.getBoundingClientRect();
      el.style.setProperty('--mx', (e.clientX - r.left) + 'px');
      el.style.setProperty('--my', (e.clientY - r.top) + 'px');
    });
  });
  const slab = $('slab');
  if (slab && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    slab.addEventListener('pointermove', e => {
      const r = slab.getBoundingClientRect();
      const rx = ((e.clientY - r.top) / r.height - 0.5) * -4;
      const ry = ((e.clientX - r.left) / r.width - 0.5) * 4;
      slab.style.transform = `perspective(900px) rotateX(${rx.toFixed(2)}deg) rotateY(${ry.toFixed(2)}deg)`;
    });
    slab.addEventListener('pointerleave', () => { slab.style.transform = ''; });
  }
}

function openLightbox(src, cap) {
  const lb = $('lightbox');
  if (!lb) return;
  $('lbImg').src = src;
  $('lbCap').textContent = cap || '';
  lb.hidden = false;
}
function closeLightbox() { if ($('lightbox')) $('lightbox').hidden = true; }
$('lbClose').onclick = closeLightbox;
$('lightbox').onclick = e => { if (e.target === $('lightbox') || e.target === $('lbImg')) closeLightbox(); };
document.addEventListener('click', e => {
  const img = e.target.closest('.out figure img');
  if (!img) return;
  const figEl = img.closest('figure');
  const cap = figEl && figEl.querySelector('figcaption') ? figEl.querySelector('figcaption').textContent : '';
  openLightbox(img.src, cap);
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') closeLightbox();
  if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && !$('go').disabled) analyze();
});

/* ===================== start ===================== */
applyLang();
pollStatus();
initDust();
initDecorEffects();
