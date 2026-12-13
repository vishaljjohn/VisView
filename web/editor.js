/* Photo editor — the interface. Opens over the viewer (Edit button or E). Never changes the original photo:
   "Save" writes the edited version into "Edited Photos from App" and shows it in place of the original (revert any time);
   "Save as copy" keeps both. The recipe (every slider, crop, retouch stroke…) is saved too, so edits stay editable. */
'use strict';

const ED = (() => {
const G = EGL;
const SVG = {
  suggest: '<path d="M12 2l1.8 4.7L18.5 8.5l-4.7 1.8L12 15l-1.8-4.7L5.5 8.5l4.7-1.8z"/><path d="M19 14l.9 2.1L22 17l-2.1.9L19 20l-.9-2.1L16 17l2.1-.9z"/>',
  crop: '<path d="M6 2v14a2 2 0 0 0 2 2h14" fill="none" stroke="currentColor" stroke-width="2"/><path d="M2 6h14a2 2 0 0 1 2 2v14" fill="none" stroke="currentColor" stroke-width="2"/>',
  adjust: '<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><circle cx="16" cy="6" r="2.2" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="10" cy="12" r="2.2" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="18" cy="18" r="2.2" fill="none" stroke="currentColor" stroke-width="2"/>',
  filters: '<circle cx="9" cy="9" r="6" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="15" cy="9" r="6" fill="none" stroke="currentColor" stroke-width="2" opacity=".75"/><circle cx="12" cy="15" r="6" fill="none" stroke="currentColor" stroke-width="2" opacity=".55"/>',
  undo: '<path d="M9 14L4 9l5-5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/><path d="M4 9h10a6 6 0 0 1 0 12h-3" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>',
  redo: '<path d="M15 14l5-5-5-5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/><path d="M20 9H10a6 6 0 0 0 0 12h3" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>',
  compare: '<rect x="3" y="4" width="18" height="16" rx="2" fill="none" stroke="currentColor" stroke-width="2"/><path d="M12 4v16" stroke="currentColor" stroke-width="2"/><path d="M12 4h7a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-7z"/>',
  more: '<circle cx="12" cy="5" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="12" cy="19" r="2"/>',
  rotate: '<path d="M4 12a8 8 0 1 0 2.3-5.7" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><path d="M3 3v5h5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>',
  flip: '<path d="M12 3v18" stroke="currentColor" stroke-width="2" stroke-dasharray="2 2"/><path d="M9 7L3 17h6zM15 7l6 10h-6z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/>',
  auto: '<path d="M5 19L12 4l7 15M8 13h8" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>',
};
const icon = (n, s = 20) => `<svg viewBox="0 0 24 24" width="${s}" height="${s}" fill="currentColor" aria-hidden="true">${SVG[n] || ''}</svg>`;

// ------------------------------------------------------------ the recipe (everything about an edit)
const ADJ0 = { exposure: 0, brightness: 0, contrast: 0, highlights: 0, shadows: 0, whites: 0, blacks: 0, drama: 0,
  temp: 0, tint: 0, saturation: 0, vibrance: 0, skin: 0, sky: 0, clarity: 0, sharpen: 0, noise: 0, dehaze: 0,
  vignette: 0, vigMid: 50, vigFeather: 50, vigRound: 0, grain: 0, grainSize: 30, glow: 0, fade: 0 };
const ID_CURVES = () => ({ rgb: [[0, 0], [1, 1]], r: [[0, 0], [1, 1]], g: [[0, 0], [1, 1]], b: [[0, 0], [1, 1]] });
function freshRecipe() {
  return { v: 1, crop: null, angle: 0, rot: 0, flipH: false, flipV: false, perspV: 0, perspH: 0, aspect: 'free',
    adj: { ...ADJ0 }, hsl: { h: Array(8).fill(0), s: Array(8).fill(0), l: Array(8).fill(0) },
    grade: { sh: { h: 230, a: 0, l: 0 }, mid: { h: 50, a: 0, l: 0 }, hi: { h: 60, a: 0, l: 0 }, balance: 0 },
    curves: ID_CURVES(), levels: { black: 0, white: 1, gamma: 1 }, filter: { name: null, strength: 100 },
    portrait: { blur: 0, mask: 'subject' }, layers: [], retouch: [], markup: [], ai: [], looks: [] };
}
function normalize(r) {   // fill in anything missing (recipes saved by older versions)
  const f = freshRecipe(); r = r || {};
  const out = { ...f, ...r };
  out.adj = { ...f.adj, ...(r.adj || {}) };
  out.hsl = { ...f.hsl, ...(r.hsl || {}) };
  out.grade = { ...f.grade, ...(r.grade || {}) };
  out.curves = { ...f.curves, ...(r.curves || {}) };
  out.levels = { ...f.levels, ...(r.levels || {}) };
  out.filter = { ...f.filter, ...(r.filter || {}) };
  out.portrait = { ...f.portrait, ...(r.portrait || {}) };
  for (const k of ['layers', 'retouch', 'markup', 'ai', 'looks']) out[k] = Array.isArray(r[k]) ? r[k] : [];
  return out;
}
const clone = o => JSON.parse(JSON.stringify(o));

// ------------------------------------------------------------ looks (filters). Values add to your own sliders, scaled by strength.
const FILTERS = [
  { name: 'Natural', adj: { vibrance: 18, contrast: 8, clarity: 8 } },
  { name: 'Vivid', adj: { saturation: 22, vibrance: 25, contrast: 18, clarity: 10 } },
  { name: 'Golden', adj: { temp: 30, vibrance: 15, highlights: -10, shadows: 10 }, grade: { hi: [70, 25] } },
  { name: 'Coastal', adj: { temp: -12, tint: -4, vibrance: 20, brightness: 6 }, hsl: { s: [0, 0, 0, 0, 25, 30, 0, 0] } },
  { name: 'Film 400', adj: { drama: 25, grain: 30, fade: 35, saturation: -8, contrast: -5 }, grade: { sh: [210, 20], hi: [55, 18] } },
  { name: 'Faded', adj: { fade: 70, contrast: -18, saturation: -20 } },
  { name: 'Matte', adj: { fade: 45, contrast: 10, saturation: -10, clarity: 6 }, curve: [[0, 0.08], [0.25, 0.25], [0.75, 0.78], [1, 0.95]] },
  { name: 'Teal & Orange', adj: { contrast: 12, vibrance: 15 }, grade: { sh: [215, 45], hi: [55, 40] } },
  { name: 'Moody', adj: { exposure: -8, contrast: 20, saturation: -18, highlights: -20, clarity: 15, vignette: -35 }, grade: { sh: [230, 20] } },
  { name: 'Cinematic', adj: { contrast: 15, drama: 20, saturation: -10, vignette: -25 }, grade: { sh: [200, 35], mid: [40, 10], hi: [50, 25] } },
  { name: 'Pastel', adj: { brightness: 15, contrast: -25, saturation: -15, fade: 30 }, grade: { hi: [330, 15] } },
  { name: 'Retro', adj: { temp: 22, fade: 40, saturation: -15, grain: 25, vignette: -20 }, grade: { sh: [280, 15], hi: [60, 30] } },
  { name: 'Crisp', adj: { clarity: 30, sharpen: 30, contrast: 12, dehaze: 10 } },
  { name: 'Soft glow', adj: { glow: 45, contrast: -8, highlights: 10, clarity: -15 } },
  { name: 'Dramatic', adj: { drama: 60, clarity: 25, contrast: 15, saturation: -10, vignette: -30 } },
  { name: 'Cool breeze', adj: { temp: -30, tint: 5, brightness: 6 } },
  { name: 'Noir', adj: { saturation: -100, contrast: 40, drama: 30, vignette: -40, grain: 15 } },
  { name: 'Silver', adj: { saturation: -100, contrast: 10, brightness: 6, clarity: 10 } },
  { name: 'Sepia', adj: { saturation: -100, fade: 25 }, grade: { sh: [55, 35], mid: [60, 40], hi: [70, 25] } },
  { name: 'Bleach', adj: { saturation: -45, contrast: 35, clarity: 15 } },
];
const FILTER_BY = Object.fromEntries(FILTERS.map(f => [f.name, f]));

// ------------------------------------------------------------ recipe → shader parameters
const BANDS = [['Red', '#e5484d'], ['Orange', '#f76b15'], ['Yellow', '#ffd60a'], ['Green', '#46a758'], ['Aqua', '#12a594'], ['Blue', '#3e63dd'], ['Purple', '#8e4ec6'], ['Magenta', '#d6409f']];
function effAdj(r) {
  const a = { ...r.adj };
  const f = r.filter && r.filter.name && FILTER_BY[r.filter.name];
  if (f) { const k = (r.filter.strength ?? 100) / 100; for (const [n, v] of Object.entries(f.adj || {})) a[n] = (a[n] || 0) + v * k; }
  return { a, f, k: f ? (r.filter.strength ?? 100) / 100 : 0 };
}
function params(r, W, H, crop, g) {
  const { a, f, k } = effAdj(r);
  const c = v => Math.max(-1.6, Math.min(1.6, (v || 0) / 100));
  const p = {
    uExposure: c(a.exposure), uBrightness: c(a.brightness), uContrast: c(a.contrast), uHighlights: c(a.highlights), uShadows: c(a.shadows),
    uWhites: c(a.whites), uBlacks: c(a.blacks), uDrama: c(a.drama), uTemp: c(a.temp), uTint: c(a.tint), uSat: Math.max(-1, c(a.saturation)),
    uVib: c(a.vibrance), uSkin: c(a.skin), uSky: c(a.sky), uClarity: c(a.clarity), uSharpen: Math.max(0, c(a.sharpen)), uNoise: Math.max(0, c(a.noise)),
    uDehaze: c(a.dehaze), uVignette: c(a.vignette), uVigMid: 0.15 + (a.vigMid ?? 50) / 100 * 0.75, uVigFeather: 0.05 + (a.vigFeather ?? 50) / 100 * 0.8,
    uVigRound: (a.vigRound ?? 0) / 100, uGrain: Math.max(0, c(a.grain)), uGrainSize: (a.grainSize ?? 30) / 100, uGlow: Math.max(0, c(a.glow)), uFade: Math.max(0, c(a.fade)),
    uGradeBal: (r.grade.balance || 0) / 100, uPortrait: (r.portrait && r.portrait.blur || 0) / 100 * 0.035,
  };
  const hh = r.hsl.h.slice(), hs = r.hsl.s.slice(), hl = r.hsl.l.slice();
  if (f && f.hsl) ['h', 's', 'l'].forEach(key => (f.hsl[key] || []).forEach((v, i) => { (key === 'h' ? hh : key === 's' ? hs : hl)[i] += v * k; }));
  p.hslH = new Float32Array(hh.map(v => v / 100)); p.hslS = new Float32Array(hs.map(v => v / 100)); p.hslL = new Float32Array(hl.map(v => v / 100));
  const grade = new Float32Array(9);
  ['sh', 'mid', 'hi'].forEach((z, i) => {
    let { h, a: amt, l } = r.grade[z];
    const fz = f && f.grade && f.grade[z];
    let ax = Math.cos(h * Math.PI / 180) * amt, ay = Math.sin(h * Math.PI / 180) * amt;
    if (fz) { ax += Math.cos(fz[0] * Math.PI / 180) * fz[1] * k; ay += Math.sin(fz[0] * Math.PI / 180) * fz[1] * k; }
    grade[i * 3] = ax / 100 * 0.06; grade[i * 3 + 1] = ay / 100 * 0.06; grade[i * 3 + 2] = (l || 0) / 100 * 0.08;
  });
  p.grade = grade;
  p.layers = (E.layerParams || []);
  p.cropW = crop.w; p.cropH = crop.h;
  p.M = G.cropToSrc(g, crop, W, H).colMajor;
  return p;
}
function lutFor(r) {
  const f = r.filter && r.filter.name && FILTER_BY[r.filter.name];
  return G.buildLUT(r.curves, r.levels, f && f.curve, f ? (r.filter.strength ?? 100) / 100 : 0);
}

// ------------------------------------------------------------ state
const E = {
  el: null, open: false, item: null, info: null, recipe: freshRecipe(), saved: null, past: [], future: [],
  tool: 'adjust', view: { zoom: 'fit', px: 0, py: 0 }, W: 1, H: 1, origW: 1, origH: 1, r: null, base: null, layerParams: [],
  compare: false, sections: { light: true }, band: 0, curveCh: 'rgb', hooks: {}, tools: {}, busy: 0,
};

function h2(tag, cls, html) { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; }

function build() {
  const el = h2('div', 'ed');
  el.id = 'editor';
  el.hidden = true;
  el.innerHTML = `
  <div class="ed-top">
    <button class="ed-btn ghost" data-a="cancel" title="Go back without saving (Esc)">← Back</button>
    <div class="ed-name"></div>
    <div class="grow"></div>
    <button class="ed-btn ghost" data-a="revert" title="Remove every edit and go back to the untouched original (you can undo this)">Revert to original</button>
    <button class="ed-ico" data-a="undo" title="Undo (⌘Z)">${icon('undo')}</button>
    <button class="ed-ico" data-a="redo" title="Redo (⇧⌘Z)">${icon('redo')}</button>
    <button class="ed-ico" data-a="compare" title="Hold to see the original (\\). Or click the photo to switch between original and edited.">${icon('compare')}</button>
    <button class="ed-ico" data-a="more" title="More">${icon('more')}</button>
    <button class="ed-btn" data-a="saveCopy" title="Keep the original and add this as a new photo">Save as copy</button>
    <button class="ed-btn primary" data-a="save" title="Show the edited version in place of the original. The original file is kept and you can go back to it any time.">Save</button>
  </div>
  <div class="ed-body">
    <div class="ed-stage">
      <canvas class="ed-canvas"></canvas>
      <div class="ed-overlay"></div>
      <div class="ed-hud"><span class="ed-zoomlbl">Fit</span></div>
      <div class="ed-origlbl" hidden>Original</div>
      <canvas class="ed-hist" width="256" height="80" title="Histogram"></canvas>
    </div>
    <aside class="ed-side">
      <nav class="ed-tabs"></nav>
      <div class="ed-panel"></div>
    </aside>
  </div>
  <div class="ed-busy" hidden><div class="ed-spin"></div><div class="ed-busytxt">Opening…</div></div>`;
  document.body.appendChild(el);
  E.el = el;
  E.canvas = $('.ed-canvas', el);
  E.overlay = $('.ed-overlay', el);
  el.addEventListener('click', ev => { const b = ev.target.closest('[data-a]'); if (b && el.contains(b)) act(b.dataset.a, b, ev); });
  const cmp = $('[data-a="compare"]', el);
  const on = () => setCompare(true);
  const off = () => setCompare(false);
  cmp.addEventListener('pointerdown', on); cmp.addEventListener('pointerup', off); cmp.addEventListener('pointerleave', off);
  addEventListener('resize', () => { if (E.open) { sizeCanvas(); render(); } });
  setupStage();
  document.addEventListener('keydown', onKey, true);
  document.addEventListener('keyup', ev => { if (E.open && ev.key === '\\') off(); }, true);
}

// ------------------------------------------------------------ tools (tabs)
const TABS = [];
function registerTool(t) { TABS.push(t); TABS.sort((a, b) => a.order - b.order); E.tools[t.id] = t; if (E.el) drawTabs(); }
function drawTabs() {
  const nav = $('.ed-tabs', E.el);
  nav.innerHTML = TABS.map(t => `<button class="ed-tab${t.id === E.tool ? ' on' : ''}" data-tool="${t.id}" title="${esc(t.title || t.label)}">${t.icon}<span>${esc(t.label)}</span></button>`).join('');
  $$('.ed-tab', nav).forEach(b => b.onclick = () => setTool(b.dataset.tool));
}
function setTool(id) {
  const prev = E.tools[E.tool];
  const same = E.tool === id;
  if (prev && prev.leave) prev.leave(id);
  E.tool = id;
  drawTabs();
  const panel = $('.ed-panel', E.el), keepScroll = same ? panel.scrollTop : 0;
  panel.innerHTML = '';
  E.overlay.innerHTML = ''; E.overlay.className = 'ed-overlay';
  const t = E.tools[id];
  if (t) t.panel(panel);
  panel.scrollTop = keepScroll;
  sizeCanvas(); render();
}

// ------------------------------------------------------------ history
/** the recipe as history sees it: a not-yet-kept AI preview is a temporary step and is never part of history or of a save */
function snapshot() {
  const r = E.recipe;
  if (!r.retouch.some(o => o.preview)) return JSON.stringify(r);
  return JSON.stringify({ ...r, retouch: r.retouch.filter(o => !o.preview) });
}
let lastSnap = null;
/** call when a change is finished (slider released, button pressed) */
function commit() {
  const s = snapshot();
  if (s === lastSnap) return;
  if (lastSnap) E.past.push(lastSnap);
  if (E.past.length > 200) E.past.shift();
  E.future = [];
  lastSnap = s;
  updateButtons();
}
function undo() { if (!E.past.length || E.busy || E.saving) return; E.future.push(lastSnap); lastSnap = E.past.pop(); E.recipe = JSON.parse(lastSnap); afterRecipeChange(true); }
function redo() { if (!E.future.length || E.busy || E.saving) return; E.past.push(lastSnap); lastSnap = E.future.pop(); E.recipe = JSON.parse(lastSnap); afterRecipeChange(true); }
function afterRecipeChange(full) {
  if (full && E.hooks.retouchChanged) E.hooks.retouchChanged();
  if (E.hooks.masksChanged) E.hooks.masksChanged();
  E.r && E.r.setLUT(lutFor(E.recipe));
  setTool(E.tool);   // redraw the panel with the restored values
  updateButtons();
}
function strip(r) { const x = clone(r); delete x._sug; delete x._before; x.retouch = x.retouch.filter(o => !o.preview); return x; }
function dirty() { return lastSnap !== E.saved; }
function updateButtons() {
  if (!E.el) return;
  $('[data-a="undo"]', E.el).disabled = !E.past.length;
  $('[data-a="redo"]', E.el).disabled = !E.future.length;
  const d = dirty() || (E.info && E.info.edit == null && false);
  $('[data-a="save"]', E.el).disabled = !d && !!(E.info && E.info.edit);
  $('[data-a="revert"]', E.el).disabled = JSON.stringify(strip(E.recipe)) === JSON.stringify(strip(freshRecipe()));
}

// ------------------------------------------------------------ the stage: size, zoom, pan, drawing
function sizeCanvas() {
  const st = $('.ed-stage', E.el), dpr = devicePixelRatio || 1;
  const w = Math.max(1, Math.round(st.clientWidth * dpr)), hh = Math.max(1, Math.round(st.clientHeight * dpr));
  if (E.canvas.width !== w || E.canvas.height !== hh) { E.canvas.width = w; E.canvas.height = hh; }
}
/** the region of straightened space being shown: the crop, or (while cropping) the whole straightened photo */
function shownRegion() {
  const g = G.geometry(E.recipe, E.W, E.H);
  const t = E.tools[E.tool];
  if (t && t.showsAll) { const b = g.bbox; return { g, cr: { cx: (b.x0 + b.x1) / 2, cy: (b.y0 + b.y1) / 2, w: b.x1 - b.x0, h: b.y1 - b.y0 }, all: true }; }
  return { g, cr: G.effectiveCrop(E.recipe, E.W, E.H, g) };
}
function viewRect(cr) {
  const cw = E.canvas.width, ch = E.canvas.height;
  const pad = E.tools[E.tool] && E.tools[E.tool].showsAll ? 0.84 : 0.94;
  const fit = Math.min(cw * pad / cr.w, ch * pad / cr.h);
  const s = E.view.zoom === 'fit' ? fit : E.view.zoom;
  E.fitScale = fit; E.scale = s;
  // keep the pan within the picture
  const maxX = Math.max(0, (cr.w * s - cw) / 2 / s), maxY = Math.max(0, (cr.h * s - ch) / 2 / s);
  E.view.px = Math.max(-maxX, Math.min(maxX, E.view.px)); E.view.py = Math.max(-maxY, Math.min(maxY, E.view.py));
  return { x: cw / 2 - (cr.w / 2 + E.view.px) * s, y: ch / 2 - (cr.h / 2 + E.view.py) * s, w: cr.w * s, h: cr.h * s };
}
let rq = 0;
function render() {
  if (rq) return;
  rq = requestAnimationFrame(() => { rq = 0; drawNow(); });
}
function drawNow() {
  if (!E.open || !E.r) return;
  const { g, cr } = shownRegion();
  const v = viewRect(cr);
  E.lastView = { v, cr, g };
  const p = params(E.recipe, E.W, E.H, cr, g);
  const bg = getComputedStyle(E.el).getPropertyValue('--ed-bg').trim() || '#121212';
  const rgb = hexRGB(bg);
  E.r.draw(p, v, { original: E.compare, bg: [rgb[0] / 255, rgb[1] / 255, rgb[2] / 255, 1], showMask: E.compare ? null : E.showMask });
  if (E.hooks.afterDraw) E.hooks.afterDraw(v);
  const zl = $('.ed-zoomlbl', E.el);
  zl.textContent = E.view.zoom === 'fit' ? 'Fit' : Math.round(E.scale / (devicePixelRatio || 1) * (E.W / E.origW) * 100) + '%';
  const t = E.tools[E.tool];
  if (t && t.overlay) t.overlay();
  histSoon();
}
function hexRGB(s) {
  const m = s.match(/^#([0-9a-f]{6})$/i);
  if (m) return [parseInt(m[1].slice(0, 2), 16), parseInt(m[1].slice(2, 4), 16), parseInt(m[1].slice(4, 6), 16)];
  const r = s.match(/\d+/g); return r ? r.slice(0, 3).map(Number) : [18, 18, 18];
}
/** canvas (css px) ⇄ straightened-space helpers for overlays */
function toScreen(x, y) {
  const { v, cr } = E.lastView, dpr = devicePixelRatio || 1;
  return [(v.x + (x - (cr.cx - cr.w / 2)) / cr.w * v.w) / dpr, (v.y + (y - (cr.cy - cr.h / 2)) / cr.h * v.h) / dpr];
}
function fromScreen(sx, sy) {
  const { v, cr } = E.lastView, dpr = devicePixelRatio || 1;
  return [cr.cx - cr.w / 2 + (sx * dpr - v.x) / v.w * cr.w, cr.cy - cr.h / 2 + (sy * dpr - v.y) / v.h * cr.h];
}
/** screen point → source-normalised point (0..1), for brushes and masks */
function screenToSrc(sx, sy) {
  const [x, y] = fromScreen(sx, sy);
  const [u, v] = G.M3.apply(E.lastView.g.inv, x, y);
  return [u / E.W + 0.5, v / E.H + 0.5];
}
function srcToScreen(u, v) {
  const [x, y] = G.M3.apply(E.lastView.g.fwd, (u - 0.5) * E.W, (v - 0.5) * E.H);
  return toScreen(x, y);
}

let histT;
function histSoon() { clearTimeout(histT); histT = setTimeout(drawHist, 120); }
function drawHist() {
  if (!E.open || !E.r || !E.lastView) return;
  const gl = E.r.gl, cv = E.canvas, { v } = E.lastView;
  // draw, then read a few rows of what's on screen (cheap)
  drawNowNoHist();
  const x0 = Math.max(0, Math.floor(v.x)), x1 = Math.min(cv.width, Math.ceil(v.x + v.w));
  const y0 = Math.max(0, Math.floor(v.y)), y1 = Math.min(cv.height, Math.ceil(v.y + v.h));
  const w = x1 - x0; if (w <= 2 || y1 - y0 <= 2) return;
  const rowsN = 48, buf = new Uint8Array(w * 4);
  const hr = new Uint32Array(256), hg = new Uint32Array(256), hb = new Uint32Array(256), hl = new Uint32Array(256);
  for (let i = 0; i < rowsN; i++) {
    const y = Math.floor(y0 + (y1 - y0) * (i + 0.5) / rowsN);
    gl.readPixels(x0, cv.height - 1 - y, w, 1, gl.RGBA, gl.UNSIGNED_BYTE, buf);
    for (let j = 0; j < w; j += 2) { const r = buf[j * 4], g = buf[j * 4 + 1], b = buf[j * 4 + 2]; hr[r]++; hg[g]++; hb[b]++; hl[(r * 54 + g * 183 + b * 19) >> 8]++; }
  }
  E.histData = { hr, hg, hb, hl };
  const hc = $('.ed-hist', E.el), ctx = hc.getContext('2d');
  ctx.clearRect(0, 0, 256, 80);
  let mx = 1; for (let i = 2; i < 254; i++) mx = Math.max(mx, hr[i], hg[i], hb[i]);
  ctx.globalCompositeOperation = 'lighter';
  [[hr, 'rgba(255,70,70,.7)'], [hg, 'rgba(70,220,90,.7)'], [hb, 'rgba(80,130,255,.75)']].forEach(([hh, col]) => {
    ctx.fillStyle = col; ctx.beginPath(); ctx.moveTo(0, 80);
    for (let i = 0; i < 256; i++) ctx.lineTo(i, 80 - Math.min(80, hh[i] / mx * 76));
    ctx.lineTo(255, 80); ctx.fill();
  });
  ctx.globalCompositeOperation = 'source-over';
  if (E.tools[E.tool] && E.tools[E.tool].histChanged) E.tools[E.tool].histChanged();
}
function drawNowNoHist() {
  const { g, cr } = shownRegion(); const v = viewRect(cr);
  const p = params(E.recipe, E.W, E.H, cr, g);
  const rgb = hexRGB(getComputedStyle(E.el).getPropertyValue('--ed-bg').trim() || '#121212');
  E.r.draw(p, v, { original: E.compare, bg: [rgb[0] / 255, rgb[1] / 255, rgb[2] / 255, 1], showMask: E.compare ? null : E.showMask });
}

function setupStage() {
  const st = $('.ed-stage', E.el);
  // zoom with the trackpad / wheel (pinch = ctrl+wheel), pan with two fingers when zoomed
  st.addEventListener('wheel', ev => {
    if (!E.open || !E.lastView) return;
    ev.preventDefault();
    if (ev.ctrlKey || ev.metaKey) {
      const f = Math.exp(-ev.deltaY * 0.01);
      zoomAt(ev, (E.view.zoom === 'fit' ? E.fitScale : E.view.zoom) * f);
    } else if (E.view.zoom !== 'fit') {
      E.view.px += ev.deltaX * (devicePixelRatio || 1) / E.scale; E.view.py += ev.deltaY * (devicePixelRatio || 1) / E.scale; render();
    }
  }, { passive: false });
  st.addEventListener('dblclick', ev => {
    if (!E.open || ev.target.closest('.ed-overlay *')) return;
    const t = E.tools[E.tool]; if (t && t.capturesStage) return;
    if (E.view.zoom === 'fit') zoomAt(ev, (devicePixelRatio || 1) * E.origW / E.W); else { E.view = { zoom: 'fit', px: 0, py: 0 }; render(); }
  });
  // drag to pan (when zoomed, and the tool isn't using the mouse); space + drag always pans
  let drag = null, space = false;
  addEventListener('keydown', e => { if (e.code === 'Space' && E.open && !/INPUT|TEXTAREA/.test(document.activeElement.tagName)) { space = true; st.classList.add('pan'); e.preventDefault(); } });
  addEventListener('keyup', e => { if (e.code === 'Space') { space = false; st.classList.remove('pan'); } });
  st.addEventListener('pointerdown', ev => {
    const t = E.tools[E.tool];
    if (ev.target.closest('.ed-overlay .h, .ed-overlay .cropbox, .ed-overlay [data-drag]')) return;
    if (!space && (E.view.zoom === 'fit' || (t && t.capturesStage))) return;
    drag = { x: ev.clientX, y: ev.clientY, px: E.view.px, py: E.view.py }; st.setPointerCapture(ev.pointerId);
  });
  st.addEventListener('pointermove', ev => {
    if (!drag) return;
    const d = (devicePixelRatio || 1) / E.scale;
    E.view.px = drag.px - (ev.clientX - drag.x) * d; E.view.py = drag.py - (ev.clientY - drag.y) * d; render();
  });
  st.addEventListener('pointerup', () => { drag = null; });
  // click the photo (where a click has no other meaning) to flip between the original and the edited version
  let down = null, cmpT = 0;
  st.addEventListener('pointerdown', ev => { down = { x: ev.clientX, y: ev.clientY, ok: ev.button === 0 && !space && !ev.target.closest('.ed-overlay *, .ed-hud, .ed-hist') }; });
  st.addEventListener('pointerup', ev => {
    const t = E.tools[E.tool];
    if (!down || !down.ok || !E.open || (t && t.capturesStage) || Math.hypot(ev.clientX - down.x, ev.clientY - down.y) > 4) { down = null; return; }
    down = null; clearTimeout(cmpT);
    cmpT = setTimeout(() => setCompare(!E.compare), 230);   // a double-click (zoom) cancels it
  });
  st.addEventListener('dblclick', () => clearTimeout(cmpT));
}
function setCompare(on) {
  if (!E.el || E.compare === on) return;
  E.compare = on; $('.ed-origlbl', E.el).hidden = !on; $('[data-a="compare"]', E.el).classList.toggle('on', on); render();
  // "Original" means the untouched photo: no crop, retouch, AI or markup either — shown as the source image itself
  const st = $('.ed-stage', E.el); let o = $('.ed-origimg', st);
  if (on && E.srcImg) {
    if (!o) { o = document.createElement('img'); o.className = 'ed-origimg'; o.alt = ''; st.appendChild(o); }
    if (o.src !== E.srcImg.src) o.src = E.srcImg.src;
    o.hidden = false;
  } else if (o) o.hidden = true;
}
function zoomAt(ev, s) {
  const st = $('.ed-stage', E.el), rc = st.getBoundingClientRect(), dpr = devicePixelRatio || 1;
  const cr = E.lastView.cr, oldS = E.scale;
  s = Math.max(E.fitScale, Math.min(s, 8 * dpr));
  if (Math.abs(s - E.fitScale) < 1e-6) { E.view = { zoom: 'fit', px: 0, py: 0 }; render(); return; }
  // keep the point under the mouse still
  const mx = (ev.clientX - rc.left) * dpr - E.canvas.width / 2, my = (ev.clientY - rc.top) * dpr - E.canvas.height / 2;
  const ox = mx / oldS + E.view.px, oy = my / oldS + E.view.py;
  E.view.zoom = s; E.view.px = ox - mx / s; E.view.py = oy - my / s;
  void cr;
  render();
}

// ------------------------------------------------------------ widgets
/** a slider row. opts: {min, max, step, def, fmt, center} — onInput(value), onDone() */
function slider(label, value, opts, onInput) {
  const o = { min: -100, max: 100, step: 1, def: 0, ...opts };
  const row = h2('div', 'ed-sl');
  row.innerHTML = `<div class="ed-sl-top"><label>${esc(label)}</label><output></output></div><input type="range" min="${o.min}" max="${o.max}" step="${o.step}">`;
  const inp = $('input', row), out = $('output', row);
  const paint = () => {
    const v = +inp.value, lo = o.min, hi = o.max, center = o.center ?? (lo < 0 ? 0 : lo);
    const a = (Math.min(v, center) - lo) / (hi - lo) * 100, b = (Math.max(v, center) - lo) / (hi - lo) * 100;
    inp.style.setProperty('--a', a + '%'); inp.style.setProperty('--b', b + '%');
    out.textContent = o.fmt ? o.fmt(v) : (v > 0 && lo < 0 ? '+' : '') + (Number.isInteger(o.step) ? Math.round(v) : v.toFixed(1));
    row.classList.toggle('changed', v !== o.def);
  };
  inp.value = value; paint();
  inp.addEventListener('input', () => { paint(); onInput(+inp.value); render(); });
  inp.addEventListener('change', commit);
  const reset = () => { inp.value = o.def; paint(); onInput(o.def); render(); commit(); };
  row.addEventListener('dblclick', reset);
  out.title = 'Double-click to reset';
  row.set = v => { inp.value = v; paint(); };
  return row;
}
function section(id, title, build, extra) {
  const s = h2('div', 'ed-sec' + (E.sections[id] ? ' open' : ''));
  s.innerHTML = `<button class="ed-sec-h"><span>${esc(title)}</span>${extra || ''}<i>▾</i></button><div class="ed-sec-b"></div>`;
  const body = $('.ed-sec-b', s);
  let built = false;
  const ensure = () => { if (!built) { build(body); built = true; } };
  if (E.sections[id]) ensure();
  $('.ed-sec-h', s).onclick = ev => { if (ev.target.closest('.ed-mini')) return; E.sections[id] = !E.sections[id]; s.classList.toggle('open', E.sections[id]); ensure(); };
  return s;
}
function adjSlider(key, label, opts) { return slider(label, E.recipe.adj[key], { def: ADJ0[key], ...(opts || {}) }, v => { E.recipe.adj[key] = v; }); }
function chip(label, on, fn, title) { const b = h2('button', 'ed-chip' + (on ? ' on' : ''), label); if (title) b.title = title; b.onclick = fn; return b; }

// ------------------------------------------------------------ Suggestions
const SUGGEST = [
  { id: 'enhance', name: 'Enhance', desc: 'Balanced light and colour', apply: r => Object.assign(r.adj, autoValues()) },
  { id: 'warm', name: 'Warm', apply: r => { r.adj.temp += 22; r.adj.vibrance += 8; } },
  { id: 'cool', name: 'Cool', apply: r => { r.adj.temp -= 22; r.adj.tint += 3; } },
  { id: 'vivid', name: 'Vivid', apply: r => { r.adj.vibrance += 30; r.adj.saturation += 10; r.adj.contrast += 12; r.adj.clarity += 8; } },
  { id: 'pop', name: 'Pop', apply: r => { r.adj.clarity += 25; r.adj.drama += 20; r.adj.vibrance += 10; } },
  { id: 'bw', name: 'B&W', apply: r => { r.adj.saturation = -100; r.adj.contrast += 15; r.adj.clarity += 8; } },
  { id: 'film', name: 'Film', desc: 'Film-like light, from Filmulator', apply: r => { r.adj.drama += 40; r.adj.fade += 20; r.adj.grain += 20; r.adj.saturation -= 6; } },
  { id: 'brighten', name: 'Brighten shadows', apply: r => { r.adj.shadows += 40; r.adj.blacks += 8; } },
];
function suggestPanel(panel) {
  panel.appendChild(h2('div', 'ed-help', 'One tap to improve the photo. Tap again to undo it. Fine-tune anything under <b>Adjust</b>.'));
  const grid = h2('div', 'ed-tiles');
  const list = SUGGEST.concat(E.hooks.extraSuggestions ? E.hooks.extraSuggestions() : []);
  list.forEach(s => {
    const on = E.recipe.looks.includes(s.id);
    const t = h2('button', 'ed-tile' + (on ? ' on' : ''), `<img alt=""><span>${esc(s.name)}</span>`);
    if (s.desc) t.title = s.desc;
    t.onclick = async ev => {
      if (s.run) { await s.run(); return; }
      const r = E.recipe;
      if (r.looks.includes(s.id)) removeSuggestion(r, s.id);
      else {
        // one suggestion at a time (⇧ or ⌘ click to stack several on purpose)
        if (!(ev.shiftKey || ev.metaKey || ev.ctrlKey)) for (const id of r.looks.slice()) removeSuggestion(r, id);
        const before = clone(r);
        s.apply(r);
        // remember only what this suggestion changed, so undoing it never throws away your other edits
        const d = { adj: {}, portrait: before.portrait, layers: [] };
        for (const k of Object.keys(r.adj)) { const dv = (r.adj[k] || 0) - (before.adj[k] || 0); if (dv) d.adj[k] = dv; }
        const ids = new Set(before.layers.map(l => l.id)); d.layers = r.layers.filter(l => !ids.has(l.id)).map(l => l.id);
        r._sug = r._sug || {}; r._sug[s.id] = d;
        r.looks.push(s.id);
      }
      clampAdj(E.recipe);
      commit(); setTool('suggest');
      if (E.hooks.masksChanged) E.hooks.masksChanged();
    };
    grid.appendChild(t);
    // each tile shows only its own effect on your photo, so picking B&W doesn't turn the Warm / Cool previews grey
    thumbFor(rr => { const x = plainRecipe(rr); if (s.apply) s.apply(x); return x; }).then(u => { if (u) $('img', t).src = u; });
  });
  panel.appendChild(grid);
}
/** your own edits without the one-tap choices (suggestions, filter): the base every preview tile starts from */
function plainRecipe(rr) {
  const x = clone(rr);
  for (const id of x.looks.slice()) removeSuggestion(x, id);
  x.filter = { name: null, strength: 100 };
  return x;
}
function removeSuggestion(r, id) {
  const d = r._sug && r._sug[id];
  if (d) {
    for (const [k, v] of Object.entries(d.adj)) r.adj[k] = (r.adj[k] || 0) - v;
    if (d.portrait) r.portrait = d.portrait;
    if (d.layers.length) r.layers = r.layers.filter(l => !d.layers.includes(l.id));
    delete r._sug[id];
  }
  r.looks = r.looks.filter(x => x !== id);
}
function clampAdj(r) { for (const k of Object.keys(r.adj)) r.adj[k] = Math.max(-100, Math.min(100, Math.round(r.adj[k]))); }

/** small preview of the photo with a recipe change applied (for suggestion/filter tiles) */
let thumbR = null, thumbQ = Promise.resolve();
function thumbFor(change) {
  thumbQ = thumbQ.then(() => new Promise(res => {
    try {
      if (!E.base) return res(null);
      if (!thumbR) {
        const cv = document.createElement('canvas');
        thumbR = { cv, r: new G.Renderer(cv, { preserve: true }), src: null };
      }
      if (thumbR.src !== E.base) {
        // tall screenshots need a bigger copy than 220px, and a big shrink must be smooth (low quality aliases text into noise)
        const s = Math.min(1, 1600 / Math.max(E.W, E.H), Math.max(220 / Math.max(E.W, E.H), 240 / Math.min(E.W, E.H))), c2 = document.createElement('canvas');
        c2.width = Math.max(1, Math.round(E.W * s)); c2.height = Math.max(1, Math.round(E.H * s));
        let cur = E.base;
        while (cur.width / 2 > c2.width) {   // halve repeatedly (box filter), then the last step
          const h2c = document.createElement('canvas'); h2c.width = Math.max(1, Math.ceil(cur.width / 2)); h2c.height = Math.max(1, Math.ceil(cur.height / 2));
          const hx = h2c.getContext('2d'); hx.imageSmoothingQuality = 'high'; hx.drawImage(cur, 0, 0, h2c.width, h2c.height); cur = h2c;
        }
        const cx2 = c2.getContext('2d'); cx2.imageSmoothingQuality = 'high'; cx2.drawImage(cur, 0, 0, c2.width, c2.height);
        thumbR.r.setSource(c2); thumbR.src = E.base; thumbR.w = c2.width; thumbR.h = c2.height;
      }
      const rr = change(clone(E.recipe));
      const tw = thumbR.w, th = thumbR.h, k = tw / E.W;
      if (rr.crop) rr.crop = { cx: rr.crop.cx * k, cy: rr.crop.cy * k, w: rr.crop.w * k, h: rr.crop.h * k };
      const g = G.geometry(rr, tw, th), cr = G.effectiveCrop(rr, tw, th, g);
      const side = 120, s = Math.max(side / cr.w, side / cr.h);
      thumbR.cv.width = side; thumbR.cv.height = side;
      thumbR.r.setLUT(lutFor(rr));
      const saveLP = E.layerParams; E.layerParams = [];
      thumbR.r.draw(params(rr, tw, th, cr, g), { x: side / 2 - cr.w * s / 2, y: side / 2 - cr.h * s / 2, w: cr.w * s, h: cr.h * s });
      E.layerParams = saveLP;
      res(thumbR.cv.toDataURL('image/jpeg', 0.8));
    } catch (e) { console.warn(e); res(null); }
  }));
  return thumbQ;
}

// automatic light and colour, from the photo's own brightness (and faces, when there are any)
function autoValues() {
  const s = 160 / Math.max(E.W, E.H), w = Math.max(1, Math.round(E.W * s)), hh = Math.max(1, Math.round(E.H * s));
  const c = document.createElement('canvas'); c.width = w; c.height = hh;
  const ctx = c.getContext('2d', { willReadFrequently: true }); ctx.drawImage(E.base, 0, 0, w, hh);
  const d = ctx.getImageData(0, 0, w, hh).data;
  const lin = v => { v /= 255; return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
  const L = new Float32Array(w * hh); let sr = 0, sg = 0, sb = 0, nm = 0;
  for (let i = 0; i < w * hh; i++) {
    const r = lin(d[i * 4]), g = lin(d[i * 4 + 1]), b = lin(d[i * 4 + 2]);
    const y = 0.2126 * r + 0.7152 * g + 0.0722 * b;
    L[i] = Math.pow(y, 1 / 2.2);
    if (L[i] > 0.25 && L[i] < 0.85) { sr += r; sg += g; sb += b; nm++; }
  }
  const sorted = Float32Array.from(L).sort();
  const pct = q => sorted[Math.min(sorted.length - 1, Math.floor(q * sorted.length))];
  const p1 = pct(0.01), p50 = pct(0.5), p99 = pct(0.995);
  let target = p50, want = 0.46;
  const faces = (E.item && E.item.faces || []).filter(f => f.w > 0.04);
  if (faces.length && !E.recipe.rot && !E.recipe.flipH) {   // meter on faces
    let fs = 0, fn = 0;
    for (const f of faces) for (let y = Math.floor(f.y * hh); y < Math.min(hh, (f.y + f.h) * hh); y++) for (let x = Math.floor(f.x * w); x < Math.min(w, (f.x + f.w) * w); x++) { fs += L[y * w + x]; fn++; }
    if (fn > 4) { target = fs / fn; want = 0.6; }
  }
  const out = { ...ADJ0 };
  const ev = Math.log2(Math.pow(want, 2.2) / Math.max(1e-4, Math.pow(target, 2.2)));
  // night and low-key photos are meant to be dark: lift the shadows a little instead of brightening everything
  const lowKey = p50 < 0.22;
  out.exposure = Math.round(Math.max(-40, Math.min(lowKey ? 12 : 35, ev / 2 * 100 * (lowKey ? 0.35 : 0.6))));
  const dark = sorted.findIndex(v => v > 0.2) / sorted.length, bright = 1 - sorted.findIndex(v => v > 0.95) / sorted.length;
  if (p1 > 0.06) out.blacks = Math.round(-Math.min(35, (p1 - 0.03) / 0.07 * 60));
  if (p99 < 0.93) out.whites = Math.round(Math.min(35, (0.97 - p99) / 0.16 * 70));
  if (dark > 0.3) out.shadows = Math.round(Math.min(35, dark * 60));
  if (sorted.findIndex(v => v > 0.95) >= 0 && bright > 0.04) out.highlights = -Math.round(Math.min(40, bright * 250));
  let mean = 0; for (const v of L) mean += v; mean /= L.length;
  let sd = 0; for (const v of L) sd += (v - mean) * (v - mean); sd = Math.sqrt(sd / L.length);
  out.contrast = sd < 0.17 ? 14 : sd < 0.22 ? 7 : 0;
  out.vibrance = 18; out.saturation = 3; out.clarity = 6;
  if (nm > 50) { const rb = (sb - sr) / (sr + sb + 1e-6); out.temp = Math.round(Math.max(-15, Math.min(15, rb * 60))); }
  for (const k of ['vigMid', 'vigFeather', 'vigRound', 'grainSize']) delete out[k];
  for (const k of Object.keys(out)) if (out[k] === 0) delete out[k];
  return out;
}

// ------------------------------------------------------------ Crop
const ASPECTS = [['free', 'Free'], ['orig', 'Original'], ['1:1', 'Square'], ['4:5', '4:5'], ['5:4', '5:4'], ['3:4', '3:4'], ['4:3', '4:3'],
  ['2:3', '2:3'], ['3:2', '3:2'], ['9:16', '9:16'], ['16:9', '16:9']];
function aspectValue(a) {
  if (a === 'free') return null;
  if (a === 'orig') { const [tw, th] = G.turnedSize(E.recipe, E.W, E.H); return tw / th; }
  const [x, y] = a.split(':').map(Number); return x / y;
}
function setAspect(a) {
  E.recipe.aspect = a;
  const ar = aspectValue(a);
  const g = G.geometry(E.recipe, E.W, E.H);
  const cur = G.effectiveCrop(E.recipe, E.W, E.H, g);
  if (ar) {
    // the biggest rectangle of that shape, around the current centre
    const [tw, th] = G.turnedSize(E.recipe, E.W, E.H);
    let w = tw, hh = tw / ar; if (hh > th) { hh = th; w = th * ar; }
    E.recipe.crop = G.fitCrop(g, E.W, E.H, { cx: cur.cx, cy: cur.cy, w, h: hh });
  }
  commit(); setTool('crop');
}
function cropPanel(panel) {
  const r = E.recipe;
  const top = h2('div', 'ed-row');
  top.append(
    chip(icon('rotate', 16) + ' Rotate', false, () => {
      const c = r.crop; r.rot = ((r.rot || 0) + 3) % 4;
      if (c) r.crop = { cx: c.cy, cy: -c.cx, w: c.h, h: c.w };
      commit(); setTool('crop');
    }, 'Rotate 90° to the left'),
    chip(icon('flip', 16) + ' Flip', false, () => { r.flipH = !r.flipH; if (r.crop) r.crop.cx = -r.crop.cx; commit(); setTool('crop'); }, 'Mirror left to right'),
    chip(icon('auto', 16) + ' Auto straighten', false, autoStraighten, 'Level the horizon automatically'),
  );
  panel.appendChild(top);
  panel.appendChild(h2('div', 'ed-label', 'Straighten'));
  const ang = slider('Angle', r.angle, { min: -45, max: 45, step: 0.1, fmt: v => (v > 0 ? '+' : '') + v.toFixed(1) + '°' }, v => {
    r.angle = v;
    if (r.crop) r.crop = G.fitCrop(G.geometry(r, E.W, E.H), E.W, E.H, r.crop);
    E.straightening = true; clearTimeout(E.stT); E.stT = setTimeout(() => { E.straightening = false; render(); }, 700);
  });
  panel.appendChild(ang);
  panel.appendChild(h2('div', 'ed-label', 'Aspect ratio'));
  const ar = h2('div', 'ed-chips');
  ASPECTS.forEach(([k, n]) => ar.appendChild(chip(n, (r.aspect || 'free') === k, () => setAspect(k))));
  panel.appendChild(ar);
  const persp = section('persp', 'Perspective', b => {
    b.appendChild(slider('Vertical', r.perspV || 0, {}, v => { r.perspV = v; if (r.crop) r.crop = G.fitCrop(G.geometry(r, E.W, E.H), E.W, E.H, r.crop); }));
    b.appendChild(slider('Horizontal', r.perspH || 0, {}, v => { r.perspH = v; if (r.crop) r.crop = G.fitCrop(G.geometry(r, E.W, E.H), E.W, E.H, r.crop); }));
    b.appendChild(h2('div', 'ed-help', 'Straightens buildings that lean in or out.'));
  });
  panel.appendChild(persp);
  const reset = h2('button', 'ed-btn ghost wide', 'Reset crop & rotation');
  reset.onclick = () => { Object.assign(r, { crop: null, angle: 0, rot: 0, flipH: false, flipV: false, perspV: 0, perspH: 0, aspect: 'free' }); commit(); setTool('crop'); };
  panel.appendChild(reset);
  panel.appendChild(h2('div', 'ed-help', 'Drag the corners or edges to crop, drag inside to move. Hold ⇧ to keep the shape.'));
}
async function autoStraighten() {
  try {
    busy(1, 'Finding the horizon…');
    const j = await api('/api/edit/horizon/' + E.srcId);
    const a = -(j.angle || 0);
    if (Math.abs(a) < 0.05) { toast('This photo already looks level'); return; }
    if (Math.abs(a) > 30) { toast('No clear horizon found'); return; }
    E.recipe.angle = Math.round(a * 10) / 10;
    if (E.recipe.crop) E.recipe.crop = G.fitCrop(G.geometry(E.recipe, E.W, E.H), E.W, E.H, E.recipe.crop);
    commit(); setTool('crop');
  } catch (e) { toast('Couldn\'t straighten: ' + e.message); } finally { busy(-1); }
}
function cropOverlay() {
  const ov = E.overlay, r = E.recipe;
  const { g } = E.lastView;
  const cr = G.effectiveCrop(r, E.W, E.H, g);
  const [x0, y0] = toScreen(cr.cx - cr.w / 2, cr.cy - cr.h / 2), [x1, y1] = toScreen(cr.cx + cr.w / 2, cr.cy + cr.h / 2);
  const W = ov.clientWidth, H = ov.clientHeight;
  const grid = E.cropDragging || E.straightening;
  const lines = [];
  const n = E.straightening ? 8 : 3;
  for (let i = 1; i < n; i++) { const x = x0 + (x1 - x0) * i / n, y = y0 + (y1 - y0) * i / n; lines.push(`M${x} ${y0}V${y1}M${x0} ${y}H${x1}`); }
  ov.className = 'ed-overlay crop';
  ov.innerHTML = `<svg width="${W}" height="${H}"><path class="dim" fill-rule="evenodd" d="M0 0H${W}V${H}H0Z M${x0} ${y0}H${x1}V${y1}H${x0}Z"/>
     ${grid ? `<path class="grid" d="${lines.join('')}"/>` : ''}<rect class="frame" x="${x0}" y="${y0}" width="${x1 - x0}" height="${y1 - y0}"/></svg>
     <div class="cropbox" style="left:${x0}px;top:${y0}px;width:${x1 - x0}px;height:${y1 - y0}px">
       ${['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w'].map(k => `<div class="h h-${k}" data-h="${k}"></div>`).join('')}</div>`;
  const box = $('.cropbox', ov);
  box.onpointerdown = ev => {
    ev.preventDefault(); ev.stopPropagation();
    const hd = ev.target.dataset.h || 'move';
    const start = { x: ev.clientX, y: ev.clientY, cr: { ...cr } };
    E.cropDragging = true;
    const ar = aspectValue(r.aspect || 'free');
    const move = e => {
      const rc = ov.getBoundingClientRect();
      const [ax, ay] = fromScreen(start.x - rc.left, start.y - rc.top), [bx, by] = fromScreen(e.clientX - rc.left, e.clientY - rc.top);
      const dx = bx - ax, dy = by - ay;
      let { cx, cy, w, h } = start.cr;
      let L = cx - w / 2, R = cx + w / 2, T = cy - h / 2, B = cy + h / 2;
      if (hd === 'move') { L += dx; R += dx; T += dy; B += dy; }
      else {
        if (hd.includes('w')) L += dx; if (hd.includes('e')) R += dx; if (hd.includes('n')) T += dy; if (hd.includes('s')) B += dy;
        const min = Math.max(E.W, E.H) * 0.03;
        if (R - L < min) { if (hd.includes('w')) L = R - min; else R = L + min; }
        if (B - T < min) { if (hd.includes('n')) T = B - min; else B = T + min; }
        const keep = ar || (e.shiftKey ? start.cr.w / start.cr.h : null);
        if (keep) {
          if (hd === 'n' || hd === 's') { const nw = (B - T) * keep, mx = (L + R) / 2; L = mx - nw / 2; R = mx + nw / 2; }
          else if (hd === 'e' || hd === 'w') { const nh = (R - L) / keep, my = (T + B) / 2; T = my - nh / 2; B = my + nh / 2; }
          else { const nh = (R - L) / keep; if (hd.includes('n')) T = B - nh; else B = T + nh; }
        }
      }
      let nc = { cx: (L + R) / 2, cy: (T + B) / 2, w: R - L, h: B - T };
      // stay inside the photo: step back towards the last good crop
      const okC = c => [[-1, -1], [1, -1], [1, 1], [-1, 1]].every(([sx, sy]) => G.inside(g, E.W, E.H, c.cx + sx * c.w / 2, c.cy + sy * c.h / 2));
      if (!okC(nc)) {
        const a = E.recipe.crop || start.cr; let lo = 0, hi = 1;
        const mix = t => ({ cx: a.cx + (nc.cx - a.cx) * t, cy: a.cy + (nc.cy - a.cy) * t, w: a.w + (nc.w - a.w) * t, h: a.h + (nc.h - a.h) * t });
        for (let i = 0; i < 20; i++) { const m = (lo + hi) / 2; if (okC(mix(m))) lo = m; else hi = m; }
        nc = mix(lo);
      }
      E.recipe.crop = nc; render();
    };
    const up = () => { removeEventListener('pointermove', move); removeEventListener('pointerup', up); E.cropDragging = false; commit(); render(); };
    addEventListener('pointermove', move); addEventListener('pointerup', up);
  };
}

// ------------------------------------------------------------ Adjust
function adjustPanel(panel) {
  const top = h2('div', 'ed-row');
  const auto = h2('button', 'ed-btn primary-soft', icon('suggest', 16) + ' Auto');
  auto.title = 'Set light and colour automatically';
  auto.onclick = () => { Object.assign(E.recipe.adj, ADJ0, autoValues()); commit(); setTool('adjust'); };
  const resetAll = h2('button', 'ed-btn ghost', 'Reset');
  resetAll.title = 'Put every slider in Adjust back to 0';
  resetAll.onclick = () => { const r = E.recipe; r.adj = { ...ADJ0 }; r.hsl = freshRecipe().hsl; r.grade = freshRecipe().grade; r.curves = ID_CURVES(); r.levels = { black: 0, white: 1, gamma: 1 }; E.r.setLUT(lutFor(r)); commit(); setTool('adjust'); };
  top.append(auto, resetAll);
  panel.appendChild(top);
  panel.appendChild(section('light', 'Light', b => {
    [['exposure', 'Exposure'], ['brightness', 'Brightness'], ['contrast', 'Contrast'], ['highlights', 'Highlights'], ['shadows', 'Shadows'],
     ['whites', 'Whites'], ['blacks', 'Blacks'], ['drama', 'Drama']].forEach(([k, n]) => b.appendChild(adjSlider(k, n)));
    $$('.ed-sl', b).pop().title = 'Film-like light: brings out detail in the sky and shadows (the idea behind Filmulator)';
  }));
  panel.appendChild(section('color', 'Colour', b => {
    [['temp', 'Warmth'], ['tint', 'Tint'], ['saturation', 'Saturation'], ['vibrance', 'Vibrance'], ['skin', 'Skin tone'], ['sky', 'Blue tone']]
      .forEach(([k, n]) => b.appendChild(adjSlider(k, n)));
  }));
  panel.appendChild(section('detail', 'Detail', b => {
    b.appendChild(adjSlider('clarity', 'Clarity'));
    b.appendChild(adjSlider('sharpen', 'Sharpen', { min: 0 }));
    b.appendChild(adjSlider('noise', 'Noise reduction', { min: 0 }));
    b.appendChild(adjSlider('dehaze', 'Dehaze'));
    b.appendChild(h2('div', 'ed-help', 'Zoom in (double-click the photo) to judge sharpening and noise.'));
  }));
  panel.appendChild(section('effects', 'Effects', b => {
    const vig = adjSlider('vignette', 'Vignette');
    b.appendChild(vig);
    const more = h2('div', 'ed-sub');
    more.append(adjSlider('vigMid', 'Size', { min: 0, max: 100, def: 50, center: 50 }), adjSlider('vigFeather', 'Softness', { min: 0, max: 100, def: 50, center: 50 }),
                adjSlider('vigRound', 'Roundness', { min: 0, max: 100 }));
    b.appendChild(more);
    b.appendChild(adjSlider('grain', 'Grain', { min: 0 }));
    b.appendChild(adjSlider('grainSize', 'Grain size', { min: 0, max: 100, def: 30, center: 30 }));
    b.appendChild(adjSlider('glow', 'Glow', { min: 0 }));
    b.appendChild(adjSlider('fade', 'Fade', { min: 0 }));
  }));
  panel.appendChild(section('mixer', 'Colour mixer', mixerUI));
  panel.appendChild(section('grade', 'Colour grading', gradeUI));
  panel.appendChild(section('curves', 'Curves & levels', curvesUI));
}
function mixerUI(b) {
  const dots = h2('div', 'ed-bands');
  const body = h2('div');
  const draw = () => {
    dots.innerHTML = BANDS.map(([n, c], i) => `<button class="ed-band${i === E.band ? ' on' : ''}" style="--c:${c}" title="${n}" data-i="${i}"></button>`).join('');
    $$('.ed-band', dots).forEach(d => d.onclick = () => { E.band = +d.dataset.i; draw(); });
    body.innerHTML = '';
    const i = E.band, hs = E.recipe.hsl;
    body.append(slider('Hue', hs.h[i], {}, v => { hs.h[i] = v; }), slider('Saturation', hs.s[i], {}, v => { hs.s[i] = v; }), slider('Luminance', hs.l[i], {}, v => { hs.l[i] = v; }));
    body.appendChild(h2('div', 'ed-help', `Changes only the <b style="color:${BANDS[i][1]}">${BANDS[i][0].toLowerCase()}</b> colours in the photo.`));
  };
  draw();
  b.append(dots, body);
}
function oklchCss(L, C, hdeg) {
  const a = C * Math.cos(hdeg * Math.PI / 180), bb = C * Math.sin(hdeg * Math.PI / 180);
  const l_ = L + 0.3963377774 * a + 0.2158037573 * bb, m_ = L - 0.1055613458 * a - 0.0638541728 * bb, s_ = L - 0.0894841775 * a - 1.2914855480 * bb;
  const l = l_ ** 3, m = m_ ** 3, s = s_ ** 3;
  const rgb = [4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s, -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s, -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s];
  const enc = v => { v = Math.max(0, Math.min(1, v)); return Math.round((v <= 0.0031308 ? 12.92 * v : 1.055 * Math.pow(v, 1 / 2.4) - 0.055) * 255); };
  return `rgb(${rgb.map(enc).join(',')})`;
}
function gradeUI(b) {
  const strip = Array.from({ length: 13 }, (_, i) => oklchCss(0.72, 0.13, i * 30)).join(',');
  [['sh', 'Shadows'], ['mid', 'Midtones'], ['hi', 'Highlights']].forEach(([z, n]) => {
    const g = E.recipe.grade[z];
    const box = h2('div', 'ed-grade');
    box.appendChild(h2('div', 'ed-label', `${n} <span class="sw" style="background:${oklchCss(0.72, 0.13, g.h)}"></span>`));
    const hue = slider('Colour', g.h, { min: 0, max: 360, def: g.h, fmt: v => Math.round(v) + '°' }, v => { g.h = v; $('.sw', box).style.background = oklchCss(0.72, 0.13, v); });
    $('input', hue).classList.add('hue'); $('input', hue).style.setProperty('--strip', `linear-gradient(90deg,${strip})`);
    box.append(hue, slider('Amount', g.a, { min: 0, max: 100 }, v => { g.a = v; }), slider('Brightness', g.l || 0, {}, v => { g.l = v; }));
    b.appendChild(box);
  });
  b.appendChild(slider('Balance', E.recipe.grade.balance || 0, {}, v => { E.recipe.grade.balance = v; }));
  b.appendChild(h2('div', 'ed-help', 'Tint the dark, middle and bright parts of the photo separately (like darktable\'s colour balance).'));
}
function curvesUI(b) {
  const chs = h2('div', 'ed-chips');
  const cv = h2('canvas', 'ed-curve'); cv.width = 512; cv.height = 512;
  const draw = () => {
    chs.innerHTML = '';
    [['rgb', 'RGB'], ['r', 'Red'], ['g', 'Green'], ['b', 'Blue']].forEach(([k, n]) => chs.appendChild(chip(n, E.curveCh === k, () => { E.curveCh = k; draw(); })));
    const ctx = cv.getContext('2d'), S = 512;
    ctx.clearRect(0, 0, S, S);
    const hd = E.histData;
    if (hd) {
      const hh = { rgb: hd.hl, r: hd.hr, g: hd.hg, b: hd.hb }[E.curveCh]; let mx = 1; for (let i = 2; i < 254; i++) mx = Math.max(mx, hh[i]);
      ctx.fillStyle = 'rgba(255,255,255,.08)'; ctx.beginPath(); ctx.moveTo(0, S);
      for (let i = 0; i < 256; i++) ctx.lineTo(i * 2, S - Math.min(S, hh[i] / mx * S * 0.9)); ctx.lineTo(S, S); ctx.fill();
    }
    ctx.strokeStyle = 'rgba(255,255,255,.12)'; ctx.lineWidth = 1;
    for (let i = 1; i < 4; i++) { ctx.beginPath(); ctx.moveTo(i * S / 4, 0); ctx.lineTo(i * S / 4, S); ctx.moveTo(0, i * S / 4); ctx.lineTo(S, i * S / 4); ctx.stroke(); }
    ctx.strokeStyle = 'rgba(255,255,255,.25)'; ctx.beginPath(); ctx.moveTo(0, S); ctx.lineTo(S, 0); ctx.stroke();
    const pts = E.recipe.curves[E.curveCh], f = G.monotone(pts);
    ctx.strokeStyle = { rgb: '#e8eaed', r: '#ff6b6b', g: '#5fd47a', b: '#6aa0ff' }[E.curveCh]; ctx.lineWidth = 3; ctx.beginPath();
    for (let x = 0; x <= S; x += 2) { const y = f(x / S); if (x === 0) ctx.moveTo(x, S - y * S); else ctx.lineTo(x, S - y * S); }
    ctx.stroke();
    ctx.fillStyle = '#fff';
    pts.forEach(([x, y]) => { ctx.beginPath(); ctx.arc(x * S, S - y * S, 9, 0, 7); ctx.fill(); });
  };
  let dragI = -1;
  const pos = ev => { const rc = cv.getBoundingClientRect(); return [Math.max(0, Math.min(1, (ev.clientX - rc.left) / rc.width)), Math.max(0, Math.min(1, 1 - (ev.clientY - rc.top) / rc.height))]; };
  cv.onpointerdown = ev => {
    const [x, y] = pos(ev), pts = E.recipe.curves[E.curveCh];
    dragI = pts.findIndex(p => Math.hypot(p[0] - x, p[1] - y) < 0.05);
    if (dragI < 0) { pts.push([x, y]); pts.sort((a, b) => a[0] - b[0]); dragI = pts.findIndex(p => p[0] === x); }
    cv.setPointerCapture(ev.pointerId); upd();
  };
  cv.onpointermove = ev => {
    if (dragI < 0) return;
    const pts = E.recipe.curves[E.curveCh]; let [x, y] = pos(ev);
    const lo = dragI > 0 ? pts[dragI - 1][0] + 0.01 : 0, hi = dragI < pts.length - 1 ? pts[dragI + 1][0] - 0.01 : 1;
    if (dragI === 0) x = Math.min(x, hi); else if (dragI === pts.length - 1) x = Math.max(x, lo); else x = Math.max(lo, Math.min(hi, x));
    pts[dragI] = [x, y]; upd();
  };
  cv.onpointerup = () => { if (dragI >= 0) { dragI = -1; commit(); } };
  cv.ondblclick = ev => {
    const [x, y] = pos(ev), pts = E.recipe.curves[E.curveCh];
    const i = pts.findIndex(p => Math.hypot(p[0] - x, p[1] - y) < 0.05);
    if (i > 0 && i < pts.length - 1) { pts.splice(i, 1); upd(); commit(); }
  };
  const upd = () => { E.r.setLUT(lutFor(E.recipe)); draw(); render(); };
  E.redrawCurve = draw;
  const reset = h2('button', 'ed-btn ghost', 'Reset curve'); reset.onclick = () => { E.recipe.curves[E.curveCh] = [[0, 0], [1, 1]]; upd(); commit(); };
  b.append(chs, cv, h2('div', 'ed-help', 'Click to add a point, drag to shape, double-click a point to remove it.'), reset);
  b.appendChild(h2('div', 'ed-label', 'Levels'));
  const lv = E.recipe.levels;
  const lvUpd = () => { E.r.setLUT(lutFor(E.recipe)); };
  b.append(slider('Black point', Math.round(lv.black * 100), { min: 0, max: 50, def: 0 }, v => { lv.black = v / 100; lvUpd(); }),
           slider('Midtones', Math.round(Math.log2(lv.gamma || 1) * 100), { def: 0, fmt: v => (Math.pow(2, v / 100)).toFixed(2) }, v => { lv.gamma = Math.pow(2, v / 100); lvUpd(); }),
           slider('White point', Math.round(lv.white * 100), { min: 50, max: 100, def: 100, center: 100 }, v => { lv.white = v / 100; lvUpd(); }));
  draw();
}

// ------------------------------------------------------------ Filters
function filtersPanel(panel) {
  const r = E.recipe;
  const grid = h2('div', 'ed-tiles filters');
  const list = [{ name: null }].concat(FILTERS);
  list.forEach(f => {
    const on = (r.filter.name || null) === f.name;
    const t = h2('button', 'ed-tile' + (on ? ' on' : ''), `<img alt=""><span>${esc(f.name || 'None')}</span>`);
    t.onclick = () => { r.filter = { name: f.name, strength: on ? r.filter.strength : 100 }; E.r.setLUT(lutFor(r)); commit(); setTool('filters'); };
    grid.appendChild(t);
    thumbFor(rr => { const x = plainRecipe(rr); x.filter = { name: f.name, strength: 100 }; return x; }).then(u => { if (u) $('img', t).src = u; });
  });
  if (r.filter.name) {
    panel.appendChild(slider('Strength', r.filter.strength ?? 100, { min: 0, max: 100, def: 100, center: 0 }, v => { r.filter.strength = v; E.r.setLUT(lutFor(r)); }));
  }
  panel.appendChild(grid);
  const own = h2('div', 'ed-presets');
  panel.appendChild(h2('div', 'ed-label', 'Your looks'));
  panel.appendChild(own);
  drawPresets(own);
}
async function drawPresets(box) {
  let list = [];
  try { list = (await api('/api/edit/presets')).presets || []; } catch (e) { }
  box.innerHTML = '';
  list.forEach(p => {
    const b = h2('div', 'ed-preset');
    b.innerHTML = `<button class="ed-chip">${esc(p.name)}</button><button class="ed-x" title="Delete this look">✕</button>`;
    $('.ed-chip', b).onclick = () => { applyLook(p.recipe); toast('Applied “' + p.name + '”'); };
    $('.ed-x', b).onclick = async () => { await post('/api/edit/presets', { delete: p.name }); drawPresets(box); };
    box.appendChild(b);
  });
  const add = h2('button', 'ed-chip add', '+ Save current look');
  add.title = 'Save the current Adjust settings and filter, to use on other photos';
  add.onclick = async () => {
    const name = await askText('Name this look', 'My look');
    if (!name) return;
    await post('/api/edit/presets', { name, recipe: lookOf(E.recipe) });
    drawPresets(box);
  };
  box.appendChild(add);
}
function lookOf(r) { return clone({ adj: r.adj, hsl: r.hsl, grade: r.grade, curves: r.curves, levels: r.levels, filter: r.filter }); }
function applyLook(l) {
  const r = E.recipe;
  for (const k of ['adj', 'hsl', 'grade', 'curves', 'levels', 'filter']) if (l[k]) r[k] = clone(l[k]);
  Object.assign(r, normalize(r));
  E.r.setLUT(lutFor(r)); commit(); setTool(E.tool);
}

// ------------------------------------------------------------ small dialogs (inside the editor)
function askText(title, def) {
  return new Promise(res => {
    const m = h2('div', 'ed-modal');
    m.innerHTML = `<div class="ed-card"><h3>${esc(title)}</h3><input type="text" value="${esc(def || '')}"><div class="ed-row end"><button class="ed-btn ghost" data-x>Cancel</button><button class="ed-btn primary" data-ok>OK</button></div></div>`;
    E.el.appendChild(m);
    const inp = $('input', m); inp.focus(); inp.select();
    const done = v => { m.remove(); res(v); };
    $('[data-x]', m).onclick = () => done(null);
    $('[data-ok]', m).onclick = () => done(inp.value.trim() || null);
    inp.onkeydown = e => { if (e.key === 'Enter') done(inp.value.trim() || null); if (e.key === 'Escape') { e.stopPropagation(); done(null); } };
  });
}
function confirmBox(title, text, okLabel, cancelLabel) {
  return new Promise(res => {
    const m = h2('div', 'ed-modal');
    m.innerHTML = `<div class="ed-card"><h3>${esc(title)}</h3><p>${text}</p><div class="ed-row end"><button class="ed-btn ghost" data-x>${esc(cancelLabel || 'Cancel')}</button><button class="ed-btn primary" data-ok>${esc(okLabel)}</button></div></div>`;
    E.el.appendChild(m);
    $('[data-ok]', m).focus();
    const done = v => { m.remove(); document.removeEventListener('keydown', k, true); res(v); };
    const k = e => { if (e.key === 'Escape') { e.stopPropagation(); e.preventDefault(); done(false); } if (e.key === 'Enter') { e.preventDefault(); e.stopPropagation(); done(true); } };
    document.addEventListener('keydown', k, true);
    $('[data-x]', m).onclick = () => done(false);
    $('[data-ok]', m).onclick = () => done(true);
  });
}
function menuAt(anchor, items) {
  const old = $('.ed-menu', E.el); if (old) { old.remove(); return; }
  const m = h2('div', 'ed-menu');
  items.forEach(it => {
    if (it === '-') { m.appendChild(h2('hr')); return; }
    const b = h2('button', '', esc(it.label)); if (it.disabled) b.disabled = true; if (it.title) b.title = it.title;
    b.onclick = () => { m.remove(); it.fn(); };
    m.appendChild(b);
  });
  E.el.appendChild(m);
  const rc = anchor.getBoundingClientRect();
  m.style.top = rc.bottom + 6 + 'px'; m.style.right = (innerWidth - rc.right) + 'px';
  setTimeout(() => document.addEventListener('pointerdown', function off(e) { if (!m.contains(e.target)) { m.remove(); document.removeEventListener('pointerdown', off, true); } }, true));
}

function busy(d, text) {
  E.busy = Math.max(0, E.busy + d);
  const b = $('.ed-busy', E.el);
  if (text) $('.ed-busytxt', E.el).textContent = text;
  b.hidden = !E.busy;
}

// ------------------------------------------------------------ actions
async function act(a, btn) {
  if (a === 'cancel') return close();
  if (a === 'revert') return revertAll();
  if (a === 'undo') return undo();
  if (a === 'redo') return redo();
  if (a === 'save') return save('replace');
  if (a === 'saveCopy') return save('copy');
  if (a === 'more') {
    const copied = localStorage.getItem('fg.copiedEdits');
    return menuAt(btn, [
      { label: 'Copy edits', title: 'Copy the Adjust settings and filter, to paste onto other photos', fn: () => { localStorage.setItem('fg.copiedEdits', JSON.stringify(lookOf(E.recipe))); toast('Edits copied. Paste them onto other photos from here or from a selection.'); } },
      { label: 'Paste edits', disabled: !copied, fn: () => applyLook(JSON.parse(copied)) },
      '-',
      { label: 'Revert to original', fn: revertAll },
      { label: 'Show histogram', fn: () => $('.ed-hist', E.el).classList.toggle('on') },
      { label: 'Keyboard shortcuts', fn: () => confirmBox('Keyboard shortcuts', `<table class="ed-keys"><tr><td>\\</td><td>Hold to see the original</td></tr><tr><td>⌘Z / ⇧⌘Z</td><td>Undo / redo</td></tr><tr><td>Double-click photo</td><td>Zoom to 100% / fit</td></tr><tr><td>Pinch, or ⌘ + scroll</td><td>Zoom</td></tr><tr><td>Space + drag</td><td>Move around when zoomed</td></tr><tr><td>[ and ]</td><td>Brush size</td></tr><tr><td>⌘S / ⇧⌘S</td><td>Save / save as copy</td></tr><tr><td>Esc</td><td>Close</td></tr></table>`, 'OK', 'Close') },
    ]);
  }
}
async function revertAll() {
  if (!E.open || E.busy) return;
  if (JSON.stringify(strip(E.recipe)) === JSON.stringify(strip(freshRecipe()))) { toast('There are no edits to remove'); return; }
  if (!await confirmBox('Revert to original?', 'Every change made in this editor is removed and the photo goes back to the untouched original. You can still undo this (⌘Z).', 'Revert')) return;
  E.recipe = freshRecipe();
  if (E.hooks.dropPreview) E.hooks.dropPreview();
  commit();
  afterRecipeChange(true);
}
function onKey(ev) {
  if (!E.open) return;
  const inField = /INPUT|TEXTAREA/.test((ev.target && ev.target.tagName) || '') && ev.target.type !== 'range';
  const k = ev.key.toLowerCase();
  if ((ev.metaKey || ev.ctrlKey) && k === 'z') { ev.preventDefault(); ev.stopPropagation(); if (inField) return; ev.shiftKey ? redo() : undo(); return; }
  if ((ev.metaKey || ev.ctrlKey) && k === 's') { ev.preventDefault(); ev.stopPropagation(); save(ev.shiftKey ? 'copy' : 'replace'); return; }
  if (ev.metaKey || ev.ctrlKey || ev.altKey) return;
  if (inField) return;
  ev.stopPropagation();
  if (ev.key === 'Escape') { if ($('.ed-modal', E.el) || $('.ed-menu', E.el)) return; ev.preventDefault(); const t = E.tools[E.tool]; if (t && t.escape && t.escape()) return; close(); return; }
  if (ev.key === '\\' && !E.compare) { setCompare(true); return; }
  const t = E.tools[E.tool];
  if (t && t.key && t.key(ev)) { ev.preventDefault(); return; }
  if (k === '0') { E.view = { zoom: 'fit', px: 0, py: 0 }; render(); }
  if (k === '=' || k === '+') zoomAt({ clientX: innerWidth / 2, clientY: innerHeight / 2 }, (E.view.zoom === 'fit' ? E.fitScale : E.view.zoom) * 1.4);
  if (k === '-') zoomAt({ clientX: innerWidth / 2, clientY: innerHeight / 2 }, (E.view.zoom === 'fit' ? E.fitScale : E.view.zoom) / 1.4);
}

// ------------------------------------------------------------ open / close
function loadImage(url) {
  return new Promise((res, rej) => { const im = new Image(); im.decoding = 'async'; im.onload = () => res(im); im.onerror = () => rej(new Error('The photo could not be loaded')); im.src = url; });
}
const WORK_MAX = 6000;
async function open(item, opts = {}) {
  if (!E.el) build();
  if (E.open) return;
  if (item.kind === 'video') { toast('Videos can\'t be edited yet'); return; }
  E.open = true; E.item = item; E.el.hidden = false; document.body.classList.add('editing');
  E.view = { zoom: 'fit', px: 0, py: 0 }; E.compare = false; $('.ed-origlbl', E.el).hidden = true; const oi = $('.ed-origimg', E.el); if (oi) oi.hidden = true;
  $('.ed-name', E.el).textContent = (item.path || '').split('/').pop();
  busy(1, 'Opening…');
  try {
    E.info = await api('/api/edit/' + item.id);
    if (!E.info.orig_id || !E.info.orig_exists) {
      if (E.info.edit) throw new Error('The original of this edited photo is missing, so it can\'t be edited again.');
    }
    E.srcId = E.info.orig_id || item.id;
    E.recipe = normalize(E.info.edit && !opts.fresh ? E.info.edit.recipe : null);
    if (opts.recipe) Object.assign(E.recipe, normalize(opts.recipe));
    E.recipe.looks = []; delete E.recipe._before; delete E.recipe._sug;   // no suggestion starts out selected, even on an already-edited photo
    const orig = E.info.orig_id ? await api('/api/file/' + E.info.orig_id).catch(() => item) : item;
    E.origW = orig.width || item.width || 1; E.origH = orig.height || item.height || 1;
    E.item = { ...item, faces: orig.faces || item.faces };
    // show something at once, then the full-quality photo
    const img = await loadImage('/editsource/' + E.srcId + '?max=' + WORK_MAX);
    if (!E.open) return;
    E.W = img.naturalWidth; E.H = img.naturalHeight;
    const base = document.createElement('canvas'); base.width = E.W; base.height = E.H;
    base.getContext('2d').drawImage(img, 0, 0);
    E.srcImg = img; E.base = base;
    if (!E.r) E.r = new G.Renderer(E.canvas, {});
    E.r.setSource(base);
    E.r.setLUT(lutFor(E.recipe));
    E.past = []; E.future = []; lastSnap = snapshot(); E.saved = lastSnap;
    if (E.hooks.opened) await E.hooks.opened();
    sizeCanvas();
    setTool(opts.tool || (E.info.edit ? 'adjust' : 'suggest'));
    updateButtons();
  } catch (e) {
    toast(e.message || 'The editor could not open');
    E.open = false; E.el.hidden = true; document.body.classList.remove('editing');
  } finally { busy(-1); }
}
async function close(force) {
  if (!E.open) return;
  if (!force && dirty()) {
    const ok = await confirmBox('Discard your edits?', 'Your changes to this photo haven\'t been saved.', 'Discard', 'Keep editing');
    if (!ok) return;
  }
  const t = E.tools[E.tool]; if (t && t.leave) t.leave();
  E.open = false; E.el.hidden = true; document.body.classList.remove('editing');
  E.base = null; E.srcImg = null;
  if (thumbR) thumbR.src = null;
  if (E.hooks.closed) E.hooks.closed();
}

// ------------------------------------------------------------ saving
/** render the full-size photo with the recipe → JPEG blob */
async function renderFull(onStep) {
  let src = E.base, W = E.W, H = E.H;
  // a photo bigger than the working copy: load the original size and redo the retouching on it
  const maxTex = E.r.maxTex || 8192;
  const big = Math.max(E.origW, E.origH);
  if (big > Math.max(W, H) + 2 && Math.max(W, H) < maxTex) {
    onStep && onStep('Loading the full-size photo…');
    const img = await loadImage('/editsource/' + E.srcId + '?max=' + Math.min(maxTex, big));
    W = img.naturalWidth; H = img.naturalHeight;
    const c = document.createElement('canvas'); c.width = W; c.height = H; c.getContext('2d').drawImage(img, 0, 0);
    if (E.hooks.applyRetouch) { onStep && onStep('Retouching at full size…'); await E.hooks.applyRetouch(c, W / E.W); }
    src = c;
  }
  onStep && onStep('Rendering…');
  const r = E.recipe;
  const k = W / E.W;   // the crop is stored in pixels of the working copy; this render may be bigger
  const rs = r.crop && Math.abs(k - 1) > 1e-6 ? { ...r, crop: { cx: r.crop.cx * k, cy: r.crop.cy * k, w: r.crop.w * k, h: r.crop.h * k } } : r;
  const g = G.geometry(rs, W, H), cr = G.effectiveCrop(rs, W, H, g);
  let ow = Math.round(cr.w), oh = Math.round(cr.h);
  const lim = Math.min(maxTex, 16384), sc = Math.min(1, lim / Math.max(ow, oh));
  ow = Math.max(1, Math.round(ow * sc)); oh = Math.max(1, Math.round(oh * sc));
  const cv = document.createElement('canvas'); cv.width = ow; cv.height = oh;
  const rr = new G.Renderer(cv, { preserve: true });
  try {
    rr.setSource(src);
    rr.setLUT(lutFor(r));
    if (E.hooks.exportMasks) await E.hooks.exportMasks(rr, W, H);
    rr.draw(params(rs, W, H, cr, g), { x: 0, y: 0, w: ow, h: oh });
    const out = document.createElement('canvas'); out.width = ow; out.height = oh;
    const ctx = out.getContext('2d');
    ctx.drawImage(cv, 0, 0);
    if (E.hooks.drawMarkup) E.hooks.drawMarkup(ctx, ow, oh);
    onStep && onStep('Saving…');
    return await new Promise((res, rej) => out.toBlob(b => b ? res(b) : rej(new Error('Could not make the JPEG')), 'image/jpeg', 0.95));
  } finally { rr.dispose(); }
}
async function save(mode) {
  if (!E.open || E.saving) return;
  E.saving = true;
  try {
    busy(1, 'Rendering…');
    if (E.recipe.retouch.some(o => o.preview)) {   // an AI result that was never kept is not part of the photo
      if (E.hooks.dropPreview) E.hooks.dropPreview();
      if (E.hooks.retouchChanged) await E.hooks.retouchChanged();
    }
    const blob = await renderFull(t => { $('.ed-busytxt', E.el).textContent = t; });
    const keep = clone(E.recipe); delete keep._before; delete keep._sug; keep.looks = [];
    keep.retouch = keep.retouch.filter(o => !o.preview);
    const head = { file_id: E.item.id, mode, recipe: keep, new: mode === 'copy' && !!(E.info.edit && E.info.edit.mode === 'replace') || (mode === 'copy' && !E.info.edit) };
    if (E.info.edit && !head.new) head.edit_id = E.info.edit.id;
    const body = new Blob([JSON.stringify(head) + '\n', blob]);
    const resp = await fetch('/api/edit/save', { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body });
    const j = await resp.json();
    if (!resp.ok || j.error) throw new Error(j.error || 'Saving failed');
    E.saved = lastSnap = snapshot();
    const url = URL.createObjectURL(blob);
    close(true);
    if (window.onEditSaved) window.onEditSaved(j, url, mode);
  } catch (e) {
    toast('Couldn\'t save: ' + (e.message || e));
  } finally { E.saving = false; busy(-1); }
}

// ------------------------------------------------------------ built-in tools
registerTool({ id: 'suggest', order: 10, label: 'Suggestions', icon: icon('suggest'), panel: suggestPanel });
registerTool({ id: 'crop', order: 20, label: 'Crop', icon: icon('crop'), panel: cropPanel, overlay: cropOverlay, showsAll: true, capturesStage: true,
  key: ev => { if (ev.key === 'r') { $('.ed-panel .ed-chip', E.el).click(); return true; } return false; } });
registerTool({ id: 'adjust', order: 30, label: 'Adjust', icon: icon('adjust'), panel: adjustPanel, histChanged: () => { if (E.redrawCurve && E.sections.curves) E.redrawCurve(); } });
registerTool({ id: 'filters', order: 40, label: 'Filters', icon: icon('filters'), panel: filtersPanel });

return { open, close, E, registerTool, render, commit, slider, section, chip, icon, h2, busy, setTool, toScreen, fromScreen, screenToSrc, srcToScreen,
         askText, confirmBox, menuAt, clone, normalize, lutFor, params, freshRecipe, applyLook, lookOf, ADJ0, oklchCss, isOpen: () => E.open };
})();
