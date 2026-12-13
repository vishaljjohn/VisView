/* Photo editor — AI tab: describe a change, remove something, or restore an old photo.
   FLUX.2 Klein 4B runs on this Mac (ai/worker.py). Its result is lined up with the photo, only the parts that
   really changed are kept (everything else stays pixel-identical), and colours are matched to the original.
   A kept result becomes a retouch step {type:'ai'}: it can be undone, and re-applies when the edit is reopened. */
'use strict';

(() => {
const E = ED.E, h2 = ED.h2, BK = () => ED.brushKit;
const A = { op: 'edit', prompt: '', strokes: [], job: null, results: [], pick: -1, status: null, imgs: new Map() };
const IDEAS = {
  edit: ['Golden hour sunset light', 'Clear blue sky with soft clouds', 'Make it a snowy winter day', 'Soft studio portrait lighting',
         'Colourise this black and white photo', 'Remove the people in the background', 'Make the water crystal clear', 'Add autumn colours to the trees'],
  remove: ['the person in the background', 'the power lines', 'the trash can', 'the car', 'text and logos', 'the photobomber'],
};
const OPS = [['edit', 'Describe a change', 'Say what to change; the rest of the photo is kept'],
             ['remove', 'Remove', 'Paint over what to remove (and say what it is, if you like)'],
             ['restore', 'Restore old photo', 'Fix scratches, dust, fading and noise in old or scanned photos']];

ED.aiAvailable = () => !!(A.status && A.status.ready);

// ------------------------------------------------------------ applying a kept result (also used when saving at full size)
function loadImg(url) {   // a failed load is never cached (A.imgs entry is removed in onerror)
  if (A.imgs.has(url)) return A.imgs.get(url);
  const p = new Promise((res, rej) => { const im = new Image(); im.onload = () => res(im); im.onerror = () => { A.imgs.delete(url); rej(new Error('AI result missing: ' + url)); }; im.src = url; });
  A.imgs.set(url, p);
  return p;
}
ED.aiApply = async (ctx, W, H, op) => {
  const [res, mask] = await Promise.all([loadImg(op.url), op.mask_url ? loadImg(op.mask_url) : null]);
  const k = (op.amount ?? 100) / 100;
  const draw = im => { const c = document.createElement('canvas'); c.width = W; c.height = H; const x = c.getContext('2d', { willReadFrequently: true }); x.imageSmoothingQuality = 'high'; x.drawImage(im, 0, 0, W, H); return x.getImageData(0, 0, W, H).data; };
  const rd = draw(res), md = mask ? draw(mask) : null, base = ctx.getImageData(0, 0, W, H), bd = base.data;
  for (let i = 0; i < W * H; i++) {
    const m = (md ? md[i * 4] / 255 : 1) * k; if (m <= 0) continue;
    const j = i * 4; bd[j] += (rd[j] - bd[j]) * m; bd[j + 1] += (rd[j + 1] - bd[j + 1]) * m; bd[j + 2] += (rd[j + 2] - bd[j + 2]) * m;
  }
  ctx.putImageData(base, 0, 0);
};

// ------------------------------------------------------------ the panel
async function refreshStatus() { A.status = (await api('/api/smart/status').catch(() => null) || {}).edit || null; return A.status; }

function aiPanel(panel) {
  const st = A.status;
  if (!st) { panel.appendChild(h2('div', 'ed-help', 'Checking AI editing…')); refreshStatus().then(() => { if (E.tool === 'ai') ED.setTool('ai'); }); return; }
  if (!st.ready) return installPanel(panel, st);
  const row = h2('div', 'ed-chips');
  OPS.forEach(([k, n, d]) => row.appendChild(ED.chip(n, A.op === k, () => { A.op = k; A.results = []; A.pick = -1; previewOff(); ED.setTool('ai'); }, d)));
  panel.appendChild(row);
  panel.appendChild(h2('div', 'ed-help', OPS.find(o => o[0] === A.op)[2] + '.'));
  if (A.op !== 'restore') {
    const ta = h2('textarea', 'ed-prompt');
    ta.rows = 3; ta.placeholder = A.op === 'remove' ? 'What to remove (optional if you paint over it)' : 'e.g. “make it sunset”, “add a rainbow”, “remove the sunglasses”';
    ta.value = A.prompt;
    ta.oninput = () => { A.prompt = ta.value; if (panel._go) panel._go.disabled = goOff(); };
    ta.onkeydown = ev => { ev.stopPropagation(); if (ev.key === 'Enter' && (ev.metaKey || !ev.shiftKey)) { ev.preventDefault(); generate(); } };
    panel.appendChild(ta);
    const ideas = h2('div', 'ed-chips small');
    (IDEAS[A.op] || []).forEach(t => ideas.appendChild(ED.chip(t, false, () => { A.prompt = t; ED.setTool('ai'); })));
    panel.appendChild(ideas);
    if (A.op === 'edit') panel.appendChild(h2('div', 'ed-help', 'Tip: name someone (“make Sam smile”) or paint an area below to change only them. Small painted areas are edited close up, so details like faces and signs come out sharper.'));
  }
  // optional area
  panel.appendChild(h2('div', 'ed-label', A.op === 'remove' ? 'Paint over it' : 'Only change this area (optional)'));
  const r2 = h2('div', 'ed-row');
  r2.append(ED.chip(A.strokes.length ? 'Painted ✓' : 'Paint', !!A.paint, () => { A.paint = !A.paint; ED.setTool('ai'); }, 'Paint on the photo'));
  if (A.strokes.length) { const c = h2('button', 'ed-btn ghost', 'Clear'); c.onclick = () => { A.strokes = []; ED.setTool('ai'); }; r2.appendChild(c); }
  panel.appendChild(r2);
  if (A.paint) panel.appendChild(BK().brushSizeSlider());
  const go = h2('button', 'ed-btn primary wide', A.job ? 'Working…' : A.results.length ? 'Try again' : 'Generate');
  const goOff = () => !!A.job || (A.op === 'edit' && !A.prompt.trim()) || (A.op === 'remove' && !A.prompt.trim() && !A.strokes.length);
  go.disabled = goOff(); panel._go = go;
  go.onclick = generate;
  panel.appendChild(go);
  if (A.job) {
    const j = A.job;
    panel.appendChild(h2('div', 'ed-progress', `<div class="ed-pbar"><i style="width:${Math.max(3, j.pct || 0)}%"></i></div><div class="ed-help">${esc(j.phase || 'Working…')}</div>`));
    const cancel = h2('button', 'ed-btn ghost', 'Cancel'); cancel.onclick = () => { post('/api/ai/cancel', { id: j.id }).catch(() => {}); A.job = null; ED.setTool('ai'); };
    panel.appendChild(cancel);
  }
  if (A.error) panel.appendChild(h2('div', 'ed-help err', esc(A.error)));
  if (A.results.length) {
    panel.appendChild(h2('div', 'ed-label', 'Results — pick one'));
    const grid = h2('div', 'ed-results');
    A.results.forEach((r, i) => {
      const b = h2('button', 'ed-result' + (A.pick === i ? ' on' : ''), `<img src="${r.url}" alt=""><span>${Math.round((r.changed || 0) * 100)}% changed</span>`);
      b.onclick = () => { A.pick = A.pick === i ? -1 : i; preview(); ED.setTool('ai'); };
      grid.appendChild(b);
    });
    panel.appendChild(grid);
    if (A.pick >= 0) {
      panel.appendChild(ED.slider('Strength', A.amount ?? 100, { min: 0, max: 100, def: 100, center: 0 }, v => { A.amount = v; previewSoon(); }));
      const keep = h2('button', 'ed-btn primary wide', 'Keep this'); keep.onclick = keepResult;
      panel.appendChild(keep);
      panel.appendChild(h2('div', 'ed-help', 'Hold <b>Compare</b> (or \\) to see the photo before. Only the parts that changed are used; the rest of the photo stays exactly as it was.'));
    }
  }
  const kept = E.recipe.retouch.filter(o => o.type === 'ai').length;
  if (kept) panel.appendChild(h2('div', 'ed-help', `${kept} AI change${kept > 1 ? 's' : ''} kept. Undo (⌘Z) removes the last one.`));
  if (A.paint) {
    BK().startBrush({
      onMove: (pts, rn) => drawPaint(pts, rn),
      onStroke: (pts, rn) => { A.strokes.push({ pts: BK().thin(pts), r: rn, soft: 0.2 }); drawPaint(); ED.setTool('ai'); },
    });
  } else BK().stopBrush();
  drawPaint();
}
function installPanel(panel, st) {
  const inst = st.install || {};
  panel.appendChild(h2('div', 'ed-help', '<b>Edit by describing it</b> — “make it golden hour”, “remove the people in the back”, “restore this old photo”. It runs entirely on this Mac with FLUX.2 Klein (open source), and only the parts that change are touched.'));
  if (st.installing) {
    panel.appendChild(h2('div', 'ed-progress', `<div class="ed-pbar"><i style="width:${Math.max(3, inst.pct || 0)}%"></i></div><div class="ed-help">${esc(inst.phase || 'Installing…')}</div>`));
    clearTimeout(A.instT);
    A.instT = setTimeout(() => refreshStatus().then(() => { if (E.open && E.tool === 'ai') ED.setTool('ai'); }), 2000);
    return;
  }
  if (inst.error) panel.appendChild(h2('div', 'ed-help err', esc(inst.error)));
  const lowDisk = st.free_gb != null && st.free_gb < 25;
  if (lowDisk) panel.appendChild(h2('div', 'ed-help err', `AI editing needs about 25 GB free while installing, and this Mac has ${st.free_gb} GB free. Free some space first.`));
  const b = h2('button', 'ed-btn primary wide', 'Install AI editing');
  b.disabled = lowDisk;
  b.onclick = async () => {
    const ok = await ED.confirmBox('Install AI editing?', 'Needs about 25 GB free while installing: downloads about 16 GB once (keeps about 10 GB) and takes 20+ minutes. You can keep editing meanwhile. It can be removed later in Settings › Smart features.', 'Install');
    if (!ok) return;
    await post('/api/ai/install', {}); await refreshStatus(); ED.setTool('ai');
  };
  panel.appendChild(b);
  if (st.free_gb != null) panel.appendChild(h2('div', 'ed-help', `${st.free_gb} GB free on this Mac.`));
}

// ------------------------------------------------------------ painting the area
function drawPaint(cur, rn) {
  const ov = E.overlay; if (!ov || !E.lastView) return;
  let cv = $('canvas.ed-aipaint', ov);
  if (!A.strokes.length && !cur) { if (cv) cv.remove(); return; }
  if (!cv) { cv = h2('canvas', 'ed-aipaint ed-paint'); ov.appendChild(cv); }
  const dpr = devicePixelRatio || 1;
  cv.width = ov.clientWidth * dpr; cv.height = ov.clientHeight * dpr; cv.style.width = ov.clientWidth + 'px'; cv.style.height = ov.clientHeight + 'px';
  const ctx = cv.getContext('2d'); ctx.scale(dpr, dpr);
  ctx.strokeStyle = 'rgba(255,70,110,.5)'; ctx.lineCap = ctx.lineJoin = 'round';
  const all = cur ? A.strokes.concat([{ pts: cur, r: rn }]) : A.strokes;
  for (const s of all) {
    ctx.lineWidth = s.r * Math.max(E.W, E.H) * E.scale / dpr * 2;
    ctx.beginPath();
    s.pts.forEach(([u, v], i) => { const [x, y] = ED.srcToScreen(u, v); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
    if (s.pts.length === 1) { const [x, y] = ED.srcToScreen(...s.pts[0]); ctx.lineTo(x + 0.1, y); }
    ctx.stroke();
  }
}
function maskPNG() {
  if (!A.strokes.length) return null;
  const s = Math.min(1, 2048 / Math.max(E.W, E.H)), w = Math.round(E.W * s), h = Math.round(E.H * s);
  const c = document.createElement('canvas'); c.width = w; c.height = h;
  const ctx = c.getContext('2d'); ctx.fillStyle = '#000'; ctx.fillRect(0, 0, w, h);
  ctx.strokeStyle = '#fff'; ctx.lineCap = ctx.lineJoin = 'round';
  for (const st of A.strokes) {
    ctx.lineWidth = st.r * Math.max(w, h) * 2; ctx.beginPath();
    st.pts.forEach(([u, v], i) => i ? ctx.lineTo(u * w, v * h) : ctx.moveTo(u * w, v * h));
    if (st.pts.length === 1) ctx.lineTo(st.pts[0][0] * w + 0.1, st.pts[0][1] * h);
    ctx.stroke();
  }
  return c.toDataURL('image/png');
}

// ------------------------------------------------------------ running a job
async function generate() {
  if (A.job) return;
  A.error = null; A.results = []; A.pick = -1; previewOff();
  let r;
  try { r = await post('/api/ai/edit', { file_id: E.srcId, op: A.op, prompt: A.prompt.trim(), mask: maskPNG(), count: 2, max: 6000 }); }
  catch (e) { A.error = e.message || 'Could not start'; ED.setTool('ai'); return; }
  if (r.error || !r.id) { A.error = r.error || 'Could not start'; ED.setTool('ai'); return; }
  A.job = { id: r.id, pct: 2, phase: 'Starting the AI (the first run loads the model, about 30 s)…' };
  ED.setTool('ai');
  let fails = 0; const t0 = Date.now();
  const poll = async () => {
    if (!A.job || A.job.id !== r.id) return;
    let j;
    try { j = await api('/api/ai/job/' + r.id); }
    catch (e) {   // api() throws when the job failed ({error}) or the server forgot it: show it instead of polling forever
      if (!A.job || A.job.id !== r.id) return;
      if (e instanceof TypeError && ++fails < 5) return setTimeout(poll, 1500);   // a network blip: retry a few times
      A.job = null; A.error = (e && e.message) || 'The AI job failed';
      if (E.open && E.tool === 'ai') ED.setTool('ai');
      return;
    }
    fails = 0;
    if (Date.now() - t0 > 50 * 60 * 1000) { post('/api/ai/cancel', { id: r.id }).catch(() => {}); A.job = null; A.error = 'The AI took too long. Please try again.'; if (E.open && E.tool === 'ai') ED.setTool('ai'); return; }
    if (j.done) {
      A.job = null;
      if (j.error) A.error = j.error; else {
        // a version where the AI changed nothing visible is not a real choice: drop it (and say so when none changed)
        const all = j.results || [];
        A.results = all.filter(r => r.changed == null || r.changed > 0.00005);
        if (all.length && !A.results.length) A.error = 'The AI didn’t change anything this time. Try describing it differently, or paint over the area to change.';
        A.pick = A.results.length ? 0 : -1; if (A.pick >= 0) preview();
      }
      if (E.open && E.tool === 'ai') ED.setTool('ai');
      return;
    }
    A.job = { ...A.job, ...j };
    const bar = $('.ed-pbar i', E.el), ph = $('.ed-progress .ed-help', E.el);
    if (bar) bar.style.width = Math.max(3, j.pct || 0) + '%';
    if (ph && j.phase) ph.textContent = j.phase;
    setTimeout(poll, 1000);
  };
  setTimeout(poll, 800);
}
// preview = a temporary AI step at the end of the retouch list, applied to the working copy
function previewOp() {
  const r = A.results[A.pick]; if (!r) return null;
  return { type: 'ai', id: 'ai-' + Date.now(), url: r.url, mask_url: r.mask_url, amount: A.amount ?? 100, op: A.op, prompt: A.prompt, seed: r.seed };
}
let pvT;
function previewSoon() { clearTimeout(pvT); pvT = setTimeout(preview, 120); }
async function preview() {
  previewOff(true);
  const op = previewOp(); if (!op) { await ED.E.hooks.retouchChanged(); return; }
  op.preview = true;
  E.recipe.retouch.push(op);
  await ED.E.hooks.retouchChanged();
}
function previewOff(keepBase) {
  const n = E.recipe.retouch.length;
  E.recipe.retouch = E.recipe.retouch.filter(o => !o.preview);
  if (!keepBase && n !== E.recipe.retouch.length) ED.E.hooks.retouchChanged();
}
async function keepResult() {
  let op = E.recipe.retouch.find(o => o.preview);
  if (!op) {   // the preview was dropped (undo, revert…): bring it back so it can still be kept
    op = previewOp(); if (!op) return;
    E.recipe.retouch.push(op); await ED.E.hooks.retouchChanged();
  }
  delete op.preview;
  A.results = []; A.pick = -1; A.strokes = []; A.paint = false; A.amount = 100;
  ED.commit(); ED.setTool('ai');
  toast('Kept. Save when you are done.');
}

ED.registerTool({ id: 'ai', order: 80, label: 'AI', title: 'Describe a change, remove things, restore old photos',
  icon: '<svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor" aria-hidden="true"><path d="M10 3l1.6 4.4L16 9l-4.4 1.6L10 15l-1.6-4.4L4 9l4.4-1.6zM18 13l.9 2.1L21 16l-2.1.9L18 19l-.9-2.1L15 16l2.1-.9z"/></svg>',
  panel: aiPanel, capturesStage: true, key: ev => BK().brushKeys(ev),
  leave(next) { BK().stopBrush(); const c = E.overlay && $('canvas.ed-aipaint', E.overlay); if (c) c.remove(); if (next === 'ai') return; if (E.recipe.retouch.some(o => o.preview)) previewOff(); A.paint = false; },
  overlay() { if (A.strokes.length) drawPaint(); } });

E.hooks.dropPreview = () => { if (E.recipe.retouch.some(o => o.preview)) { E.recipe.retouch = E.recipe.retouch.filter(o => !o.preview); A.pick = -1; } };
const prevClosed = E.hooks.closed;
E.hooks.closed = function () {   // closing mid-job: tell the server so the model stops and does not block the next job
  if (A.job) { post('/api/ai/cancel', { id: A.job.id }).catch(() => {}); A.job = null; }
  clearTimeout(A.instT);
  if (prevClosed) return prevClosed.apply(this, arguments);
};
const prevOpened = E.hooks.opened;
E.hooks.opened = async function () {
  A.op = 'edit'; A.prompt = ''; A.strokes = []; A.job = null; A.results = []; A.pick = -1; A.error = null; A.paint = false;
  refreshStatus();
  if (prevOpened) await prevOpened.apply(this, arguments);
};
})();
