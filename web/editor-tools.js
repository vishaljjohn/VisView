/* Photo editor — tools that work on parts of the photo:
   Selective (adjust just the subject, the background, the sky, or where you paint / drag a gradient),
   Portrait (blur the background), Fix (erase objects, heal, clone, red-eye) and Markup (draw, arrows, text).
   Subject and person masks come from Apple Vision on this Mac; the sky is found from colour and smoothness.
   Healing borrows GIMP's idea (copy matching texture, then blend its colour in smoothly); erasing fills the gap
   from the rest of the photo (PatchMatch, the method behind "content-aware fill"). All of it runs on this Mac. */
'use strict';

(() => {
const E = ED.E, G = EGL, h2 = ED.h2;
const T = { brushPx: 40 };   // shared state for these tools
const MASK_LONG = 1024;

const SV = {
  select: '<circle cx="12" cy="12" r="8" fill="none" stroke="currentColor" stroke-width="2" stroke-dasharray="3 2.5"/><circle cx="12" cy="12" r="3"/>',
  portrait: '<circle cx="12" cy="9" r="4" fill="none" stroke="currentColor" stroke-width="2"/><path d="M4 21c1-5 4.5-7 8-7s7 2 8 7" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="4" cy="5" r="1.4" opacity=".6"/><circle cx="20" cy="6" r="1.8" opacity=".5"/>',
  fix: '<path d="M14.5 4.5l5 5-10 10H4.5v-5z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/><path d="M12 7l5 5" stroke="currentColor" stroke-width="2"/>',
  markup: '<path d="M3 21l3.5-1 11-11-2.5-2.5-11 11z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/><path d="M14 5l2.5-2.5 2.5 2.5L16.5 7.5" fill="none" stroke="currentColor" stroke-width="2"/>',
};
const ic = (n, s = 20) => `<svg viewBox="0 0 24 24" width="${s}" height="${s}" fill="currentColor" aria-hidden="true">${SV[n]}</svg>`;

// ------------------------------------------------------------ masks (subject, person: Apple Vision, or ISNet/U²-Net off the Mac) and the sky
function visionMasks() {
  if (T.vision && T.vision.id === E.srcId) return T.vision.ready;
  const v = { id: E.srcId, subject: null, person: null, loading: true };
  T.vision = v;
  v.ready = (async () => {
    try {
      const info = await api('/api/edit/masks/' + E.srcId);
      if (info.error && !v.told) { v.told = true; toast(info.error); }   // e.g. Windows/Linux before the cut-out models are installed
      const load = async kind => {
        if (!info[kind]) return null;
        const img = await new Promise((res, rej) => { const im = new Image(); im.onload = () => res(im); im.onerror = rej; im.src = `/editmask/${E.srcId}/${kind}.png`; });
        return toMaskArray(img);
      };
      v.subject = await load('subject'); v.person = await load('person');
    } catch (e) { console.warn('masks', e); v.failed = true; }
    v.loading = false;
    if (v.failed && T.vision === v) setTimeout(() => { if (T.vision === v) T.vision = null; }, 15000);   // allow a retry later, not a tight loop
    return v;
  })();
  return v.ready;
}
function maskSize() { const s = MASK_LONG / Math.max(E.W, E.H); return [Math.max(1, Math.round(E.W * s)), Math.max(1, Math.round(E.H * s))]; }
function toMaskArray(img) {
  const [w, h] = maskSize();
  const c = document.createElement('canvas'); c.width = w; c.height = h;
  const ctx = c.getContext('2d', { willReadFrequently: true }); ctx.drawImage(img, 0, 0, w, h);
  const d = ctx.getImageData(0, 0, w, h).data, out = new Uint8Array(w * h);
  for (let i = 0; i < w * h; i++) out[i] = d[i * 4];
  return out;
}
/** sky: bright, smooth, blue-or-grey areas connected to the top edge */
function skyMask() {
  if (T.sky && T.sky.base === E.base && T.sky.subj === !!(T.vision && T.vision.subject)) return T.sky.m;
  const s = 256 / Math.max(E.W, E.H), w = Math.max(3, Math.round(E.W * s)), h = Math.max(3, Math.round(E.H * s));
  const c = document.createElement('canvas'); c.width = w; c.height = h;
  const ctx = c.getContext('2d', { willReadFrequently: true }); ctx.drawImage(E.base, 0, 0, w, h);
  const d = ctx.getImageData(0, 0, w, h).data;
  const L = new Float32Array(w * h), ok = new Uint8Array(w * h);
  for (let i = 0; i < w * h; i++) L[i] = (d[i * 4] * 0.3 + d[i * 4 + 1] * 0.59 + d[i * 4 + 2] * 0.11) / 255;
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    const i = y * w + x, r = d[i * 4] / 255, g = d[i * 4 + 1] / 255, b = d[i * 4 + 2] / 255;
    const xl = Math.max(0, x - 1), xr = Math.min(w - 1, x + 1), yu = Math.max(0, y - 1), yd = Math.min(h - 1, y + 1);
    const grad = Math.hypot(L[y * w + xr] - L[y * w + xl], L[yd * w + x] - L[yu * w + x]);
    const mx = Math.max(r, g, b), mn = Math.min(r, g, b), sat = mx > 0 ? (mx - mn) / mx : 0;
    const blue = b > r + 0.02 && b >= g - 0.04 && mx > 0.25;
    const grey = sat < 0.18 && mx > 0.55;
    const sunset = r > 0.55 && sat < 0.6 && y < h * 0.5 && grad < 0.03;
    const night = mx < 0.32 && grad < 0.03 && y < h * 0.8;   // a dark, even night sky
    ok[i] = (blue || grey || sunset || night) && grad < 0.07 ? 1 : 0;
  }
  // grow from the top edge, stopping at strong colour changes
  const sky = new Uint8Array(w * h), q = [];
  for (let x = 0; x < w; x++) for (let y = 0; y < Math.min(3, h); y++) { const i = y * w + x; if (ok[i] && !sky[i]) { sky[i] = 1; q.push(i); } }
  while (q.length) {
    const i = q.pop(), x = i % w;
    for (const j of [x > 0 ? i - 1 : -1, x < w - 1 ? i + 1 : -1, i - w, i + w]) {
      if (j < 0 || j >= w * h || sky[j] || !ok[j]) continue;
      const dc = Math.abs(d[i * 4] - d[j * 4]) + Math.abs(d[i * 4 + 1] - d[j * 4 + 1]) + Math.abs(d[i * 4 + 2] - d[j * 4 + 2]);
      if (dc > 40 || (L[j] - L[i] > 0.12 && L[i] < 0.3)) continue;   // stop at lit buildings
      sky[j] = 1; q.push(j);
    }
  }
  // soften and scale to mask size
  const sc = document.createElement('canvas'); sc.width = w; sc.height = h;
  const sctx = sc.getContext('2d'), im = sctx.createImageData(w, h);
  for (let i = 0; i < w * h; i++) { const v = sky[i] * 255; im.data[i * 4] = im.data[i * 4 + 1] = im.data[i * 4 + 2] = v; im.data[i * 4 + 3] = 255; }
  sctx.putImageData(im, 0, 0);
  const [mw, mh] = maskSize();
  const out = document.createElement('canvas'); out.width = mw; out.height = mh;
  const octx = out.getContext('2d', { willReadFrequently: true });
  octx.filter = `blur(${Math.max(1, mw / 300)}px)`;
  octx.drawImage(sc, 0, 0, mw, mh);
  const od = octx.getImageData(0, 0, mw, mh).data, m = new Uint8Array(mw * mh);
  let n = 0;
  for (let i = 0; i < mw * mh; i++) { m[i] = od[i * 4]; if (m[i] > 128) n++; }
  // take people and objects out of the sky
  if (T.vision && T.vision.subject) for (let i = 0; i < m.length; i++) m[i] = Math.min(m[i], 255 - T.vision.subject[i]);
  T.sky = { base: E.base, subj: !!(T.vision && T.vision.subject), m, frac: n / (mw * mh) };
  return m;
}

// ------------------------------------------------------------ building a layer's mask
const KINDS = {
  subject: { name: 'Subject', desc: 'People, pets and objects that stand out' },
  person: { name: 'People', desc: 'Just the people' },
  background: { name: 'Background', desc: 'Everything except the subject' },
  sky: { name: 'Sky', desc: 'The sky, found automatically' },
  brush: { name: 'Brush', desc: 'Paint where to adjust' },
  linear: { name: 'Gradient', desc: 'A graduated filter: drag across the photo' },
  radial: { name: 'Radial', desc: 'An oval: inside (or outside) is adjusted' },
  all: { name: 'Whole photo', desc: 'Everywhere (use the brush to take parts out)' },
};
const LADJ = [['exposure', 'Exposure'], ['contrast', 'Contrast'], ['highlights', 'Highlights'], ['shadows', 'Shadows'], ['brightness', 'Brightness'],
  ['saturation', 'Saturation'], ['temp', 'Warmth'], ['tint', 'Tint'], ['clarity', 'Clarity'], ['dehaze', 'Dehaze'], ['sharpen', 'Sharpen']];
const LADJ0 = Object.fromEntries(LADJ.map(([k]) => [k, 0]));

function baseMask(l, w, h) {
  const n = w * h, v = T.vision || {};
  if (l.kind === 'subject') return v.subject ? v.subject.slice() : new Uint8Array(n);
  if (l.kind === 'person') return v.person ? v.person.slice() : (v.subject ? v.subject.slice() : new Uint8Array(n));
  if (l.kind === 'background') { const m = new Uint8Array(n), s = v.subject; for (let i = 0; i < n; i++) m[i] = s ? 255 - s[i] : 255; return m; }
  if (l.kind === 'sky') return skyMask().slice();
  if (l.kind === 'all') return new Uint8Array(n).fill(255);
  if (l.kind === 'linear' && l.g) {
    const m = new Uint8Array(n), { x1, y1, x2, y2 } = l.g;   // full effect at (x1,y1), none at (x2,y2); source-normalised
    const dx = (x2 - x1) * w, dy = (y2 - y1) * h, len2 = dx * dx + dy * dy || 1;
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
      const t = ((x - x1 * w) * dx + (y - y1 * h) * dy) / len2;
      const k = t <= 0 ? 1 : t >= 1 ? 0 : 1 - t * t * (3 - 2 * t);
      m[y * w + x] = Math.round(k * 255);
    }
    return m;
  }
  if (l.kind === 'radial' && l.g) {
    // rx is a fraction of the width, ry a fraction of the width too (so circles stay round)
    const m = new Uint8Array(n), { cx, cy, rx, ry } = l.g, f = Math.max(0.02, l.g.feather ?? 0.5), asp = E.W / E.H;
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
      const ux = (x / w - cx) / Math.max(rx, 1e-3), uy = (y / h - cy) / Math.max(ry * asp, 1e-3);
      const d = Math.hypot(ux, uy);
      const k = d <= 1 - f ? 1 : d >= 1 ? 0 : 1 - (d - (1 - f)) / f;
      m[y * w + x] = Math.round(k * k * (3 - 2 * k) * 255);
    }
    return m;
  }
  return new Uint8Array(n);
}
/** paint brush strokes onto a mask (source-normalised points, radius as a fraction of the long side) */
function paintStrokes(m, w, h, strokes) {
  if (!strokes || !strokes.length) return m;
  const c = document.createElement('canvas'); c.width = w; c.height = h;
  const ctx = c.getContext('2d', { willReadFrequently: true });
  const im = ctx.createImageData(w, h);
  for (let i = 0; i < w * h; i++) { im.data[i * 4] = im.data[i * 4 + 1] = im.data[i * 4 + 2] = m[i]; im.data[i * 4 + 3] = 255; }
  ctx.putImageData(im, 0, 0);
  for (const s of strokes) drawStroke(ctx, w, h, s);
  const d = ctx.getImageData(0, 0, w, h).data;
  for (let i = 0; i < w * h; i++) m[i] = d[i * 4];
  return m;
}
function drawStroke(ctx, w, h, s) {
  const r = Math.max(0.5, s.r * Math.max(w, h)), soft = s.soft ?? 0.5, col = s.add ? 255 : 0, a = s.flow ?? 1;
  const stamp = (x, y) => {
    const g = ctx.createRadialGradient(x, y, r * (1 - soft) * 0.98, x, y, r);
    g.addColorStop(0, `rgba(${col},${col},${col},${a})`); g.addColorStop(1, `rgba(${col},${col},${col},0)`);
    ctx.fillStyle = g; ctx.beginPath(); ctx.arc(x, y, r, 0, 7); ctx.fill();
  };
  let prev = null;
  for (const [u, v] of s.pts) {
    const p = [u * w, v * h];
    if (!prev) { stamp(p[0], p[1]); prev = p; continue; }
    const d = Math.hypot(p[0] - prev[0], p[1] - prev[1]), step = Math.max(1, r * 0.25);
    if (d < step) continue;
    for (let t = step; t <= d; t += step) stamp(prev[0] + (p[0] - prev[0]) * t / d, prev[1] + (p[1] - prev[1]) * t / d);
    prev = p;
  }
}
function layerMask(l, w, h) {
  let m = baseMask(l, w, h);
  m = paintStrokes(m, w, h, l.strokes);
  if (l.invert) for (let i = 0; i < m.length; i++) m[i] = 255 - m[i];
  return m;
}
function layerParamsOf(l) {
  const a = { ...LADJ0, ...(l.adj || {}) }, k = v => (v || 0) / 100;
  return { a: [k(a.exposure), k(a.contrast), k(a.saturation), k(a.temp)], b: [k(a.tint), k(a.clarity), k(a.shadows), k(a.highlights)], c: [k(a.brightness), k(a.dehaze), Math.max(0, k(a.sharpen)), 0] };
}
function quickParams() { E.layerParams = E.recipe.layers.slice(0, G.MASK_LAYERS).map(layerParamsOf); }   // slider moves: only numbers change
function needsVision(r) { return r.layers.some(l => /subject|person|background|sky/.test(l.kind)) || (r.portrait && r.portrait.blur > 0); }
/** rebuild every mask and send them to the renderer */
let rmGen = 0;
async function rebuildMasks() {
  const gen = ++rmGen;
  if (!E.open) return;
  if (needsVision(E.recipe)) await visionMasks();
  if (!E.open || !E.r || gen !== rmGen) return;   // a newer call (e.g. after a quick undo) owns the masks now
  const r = E.recipe;
  const [w, h] = maskSize();
  T.masks = r.layers.slice(0, G.MASK_LAYERS).map(l => layerMask(l, w, h));
  quickParams();
  E.r.setMasks(T.masks, w, h);
  const p = r.portrait || {};
  if (p.blur > 0) {
    const v = T.vision || {};
    let m = (p.mask === 'person' ? v.person : null) || v.subject || v.person;
    m = m ? groundFalloff(m.slice(), w, h) : new Uint8Array(w * h).fill(255);
    T.pmask = paintStrokes(m, w, h, p.strokes);
  } else T.pmask = null;
  E.r.setPortraitMask(T.pmask, w, h);
  T.maskSize = [w, h];
  ED.render();
}
/** like a real lens: the ground where the subject stands is nearly as sharp as they are, getting blurrier with distance */
function groundFalloff(m, w, h) {
  let feet = -1, top = -1;
  for (let y = h - 1; y >= 0 && feet < 0; y--) for (let x = 0; x < w; x += 2) if (m[y * w + x] > 128) { feet = y; break; }
  for (let y = 0; y < h && top < 0; y++) for (let x = 0; x < w; x += 2) if (m[y * w + x] > 128) { top = y; break; }
  if (feet < 0 || feet > h * 0.97) return m;   // subject cut off at the bottom: nothing to do
  const span = Math.max(4, (feet - top) * 0.45), from = feet - (feet - top) * 0.12;
  for (let y = Math.max(0, Math.floor(from)); y < h; y++) {
    const d = Math.abs(y - feet) / span, t = Math.min(1, d), k = Math.round(150 * (1 - t * t * (3 - 2 * t)));
    if (k <= 0) continue;
    for (let x = 0; x < w; x++) { const i = y * w + x; if (m[i] < k) m[i] = k; }
  }
  return m;
}
let rbT; function rebuildSoon() { clearTimeout(rbT); rbT = setTimeout(rebuildMasks, 40); }

// ------------------------------------------------------------ brush (shared by Selective, Portrait, Fix)
function brushCursor(on) {
  const st = $('.ed-stage', E.el);
  let c = $('.ed-brush', st);
  if (!on) { if (c) c.remove(); st.classList.remove('brushing'); return null; }
  if (!c) { c = h2('div', 'ed-brush'); st.appendChild(c); }
  st.classList.add('brushing');
  return c;
}
const brushNorm = () => (T.brushPx * (devicePixelRatio || 1) / E.scale) / Math.max(E.W, E.H);
/** let the user paint on the photo. opts: {click(ev) → true if handled, onMove(points, radius), onStroke(points, radius)} */
function startBrush(opts) {
  stopBrush();
  const st = $('.ed-stage', E.el), cur = brushCursor(true);
  const local = ev => { const rc = st.getBoundingClientRect(); return [ev.clientX - rc.left, ev.clientY - rc.top]; };
  const place = ev => { const [x, y] = local(ev); cur.style.left = x + 'px'; cur.style.top = y + 'px'; cur.style.width = cur.style.height = T.brushPx * 2 + 'px'; };
  let pts = null;
  const down = ev => {
    if (ev.button !== 0 || ev.target.closest('[data-drag]') || T.spaceDown) return;
    if (opts.click && opts.click(ev)) return;
    pts = [ED.screenToSrc(...local(ev))];
    st.setPointerCapture(ev.pointerId);
    opts.onMove && opts.onMove(pts, brushNorm());
  };
  const move = ev => {
    place(ev);
    if (!pts) return;
    pts.push(ED.screenToSrc(...local(ev)));
    opts.onMove && opts.onMove(pts, brushNorm());
  };
  const up = () => { if (!pts) return; const p = pts; pts = null; opts.onStroke(p, brushNorm()); };
  const leave = () => { cur.style.width = cur.style.height = '0px'; };
  st.addEventListener('pointerdown', down); st.addEventListener('pointermove', move); st.addEventListener('pointerup', up); st.addEventListener('pointerleave', leave);
  T.brushOff = () => { st.removeEventListener('pointerdown', down); st.removeEventListener('pointermove', move); st.removeEventListener('pointerup', up); st.removeEventListener('pointerleave', leave); brushCursor(false); };
}
function stopBrush() { if (T.brushOff) { T.brushOff(); T.brushOff = null; } }
function brushSizeSlider() {
  const s = ED.slider('Brush size', T.brushPx, { min: 4, max: 300, def: 40, center: 4, fmt: v => v + ' px' }, v => { T.brushPx = v; });
  s.title = 'Shortcut: [ and ]';
  T.sizeSlider = s;
  return s;
}
function brushKeys(ev) {
  if (ev.key === '[' || ev.key === ']') {
    T.brushPx = Math.max(4, Math.min(300, Math.round(T.brushPx * (ev.key === ']' ? 1.2 : 1 / 1.2))));
    if (T.sizeSlider) T.sizeSlider.set(T.brushPx);
    const c = $('.ed-brush', E.el); if (c) c.style.width = c.style.height = T.brushPx * 2 + 'px';
    return true;
  }
  return false;
}
/** live preview of a stroke being painted onto a mask */
function previewStroke(layerIdx, base, stroke, isPortrait) {
  const [w, h] = T.maskSize || maskSize();
  const m = paintStrokes(base.slice(), w, h, [stroke]);
  if (isPortrait) E.r.setPortraitMask(m, w, h);
  else { const list = T.masks.slice(); list[layerIdx] = m; E.r.setMasks(list, w, h); }
  ED.render();
}
function thin(pts) {   // fewer points for long strokes (they are saved in the recipe)
  const r5 = p => [+p[0].toFixed(5), +p[1].toFixed(5)];
  if (pts.length < 3) return pts.map(r5);
  const out = [pts[0]];
  for (const p of pts) { const q = out[out.length - 1]; if (Math.hypot(p[0] - q[0], p[1] - q[1]) > 0.002) out.push(p); }
  if (out[out.length - 1] !== pts[pts.length - 1]) out.push(pts[pts.length - 1]);
  return out.map(r5);
}

// ------------------------------------------------------------ Selective adjustments
function selectivePanel(panel) {
  const r = E.recipe;
  if (T.selLayer == null || T.selLayer >= r.layers.length) T.selLayer = r.layers.length - 1;
  panel.appendChild(h2('div', 'ed-help', 'Adjust just part of the photo. Pick what to change, then move the sliders.'));
  const add = h2('div', 'ed-chips');
  Object.entries(KINDS).forEach(([k, d]) => add.appendChild(ED.chip('+ ' + d.name, false, () => addLayer(k), d.desc)));
  panel.appendChild(add);
  if (r.layers.length >= G.MASK_LAYERS) $$('button', add).forEach(b => { b.disabled = true; b.title = 'Up to ' + G.MASK_LAYERS + ' areas'; });
  if (!r.layers.length) { stopBrush(); E.showMask = null; return; }
  panel.appendChild(h2('div', 'ed-label', 'Areas'));
  const list = h2('div', 'ed-list');
  r.layers.forEach((l, i) => {
    const it = h2('div', 'ed-item' + (i === T.selLayer ? ' on' : ''), `<span class="nm">${esc(l.name || KINDS[l.kind].name)}</span><span class="sub">${l.invert ? 'inverted' : ''}</span><button class="ed-x" title="Delete this area">✕</button>`);
    it.onclick = ev => {
      if (ev.target.closest('.ed-x')) { r.layers.splice(i, 1); T.selLayer = Math.min(T.selLayer, r.layers.length - 1); rebuildMasks(); ED.commit(); ED.setTool('select'); return; }
      T.selLayer = i; ED.setTool('select');
    };
    list.appendChild(it);
  });
  panel.appendChild(list);
  const l = r.layers[T.selLayer];
  if (!l) return;
  E.showMask = T.showOverlay ? T.selLayer : null;
  const tools = h2('div', 'ed-row');
  tools.append(ED.chip('Show area', !!T.showOverlay, () => { T.showOverlay = !T.showOverlay; ED.setTool('select'); }, 'Tint the area red'),
               ED.chip('Invert', !!l.invert, () => { l.invert = !l.invert; rebuildMasks(); ED.commit(); ED.setTool('select'); }, 'Swap inside and outside'));
  panel.appendChild(tools);
  T.paintMode = T.paintMode || 'add';
  const paint = h2('div', 'ed-row');
  paint.append(ED.chip('Paint to add', T.paintMode === 'add', () => { T.paintMode = 'add'; ED.setTool('select'); }),
               ED.chip('Paint to remove', T.paintMode === 'sub', () => { T.paintMode = 'sub'; ED.setTool('select'); }),
               ED.chip('Off', T.paintMode === 'off', () => { T.paintMode = 'off'; ED.setTool('select'); }, 'Stop painting'));
  panel.appendChild(h2('div', 'ed-label', 'Refine with the brush'));
  panel.appendChild(paint);
  if (T.paintMode !== 'off') panel.appendChild(brushSizeSlider());
  const v = T.vision;
  if (/subject|person|background/.test(l.kind) && (!v || v.loading)) panel.appendChild(h2('div', 'ed-help', 'Finding the subject…'));
  if (/subject|person|background/.test(l.kind) && v && !v.loading && !v.subject) panel.appendChild(h2('div', 'ed-help', 'No clear subject was found in this photo. Paint the area instead.'));
  if (l.kind === 'sky' && T.sky && T.sky.frac < 0.02) panel.appendChild(h2('div', 'ed-help', 'Not much sky was found. Paint it in with the brush.'));
  if (l.kind === 'linear') panel.appendChild(h2('div', 'ed-help', 'Drag the handles: the effect is full at the solid one and fades out by the hollow one.'));
  if (l.kind === 'radial') panel.appendChild(h2('div', 'ed-help', 'Drag the centre to move it, the edge handles to resize.'));
  panel.appendChild(h2('div', 'ed-label', 'Adjust this area'));
  l.adj = { ...LADJ0, ...(l.adj || {}) };
  LADJ.forEach(([k, n]) => panel.appendChild(ED.slider(n, l.adj[k], {}, val => { l.adj[k] = val; quickParams(); })));
  if (l.kind === 'radial') panel.appendChild(ED.slider('Softness', Math.round((l.g.feather ?? 0.5) * 100), { min: 2, max: 100, def: 50, center: 2 }, val => { l.g.feather = val / 100; rebuildSoon(); }));
  if (T.paintMode !== 'off') {
    startBrush({
      onMove: (pts, rn) => previewStroke(T.selLayer, T.masks[T.selLayer] || layerMask(l, ...maskSize()), { pts, r: rn, add: T.paintMode === 'add', soft: 0.6 }),
      onStroke: (pts, rn) => {
        const add = T.paintMode === 'add';
        // strokes are stored before inversion, so flip them when the area is inverted
        (l.strokes = l.strokes || []).push({ pts: thin(pts), r: rn, add: l.invert ? !add : add, soft: 0.6 });
        rebuildMasks(); ED.commit();
      },
    });
  } else stopBrush();
}
async function addLayer(kind) {
  const r = E.recipe;
  const l = { id: Date.now(), kind, name: KINDS[kind].name, invert: false, strokes: [], adj: { ...LADJ0 } };
  if (kind === 'linear') l.g = { x1: 0.5, y1: 0.05, x2: 0.5, y2: 0.55 };
  if (kind === 'radial') l.g = { cx: 0.5, cy: 0.5, rx: 0.3, ry: 0.3, feather: 0.5 };
  if (kind === 'sky') { l.adj.dehaze = 15; l.adj.saturation = 10; l.adj.highlights = -15; }
  if (kind === 'subject' || kind === 'person') { l.adj.exposure = 8; l.adj.clarity = 8; }
  if (kind === 'background') { l.adj.exposure = -8; l.adj.saturation = -10; }
  if (kind === 'linear') l.adj.exposure = -15;
  if (kind === 'radial') l.adj.exposure = 12;
  T.paintMode = kind === 'linear' || kind === 'radial' ? 'off' : 'add';
  r.layers.push(l);
  T.selLayer = r.layers.length - 1;
  T.showOverlay = kind !== 'linear' && kind !== 'radial';
  ED.setTool('select');
  await rebuildMasks();
  ED.commit();
  if (E.tool === 'select') ED.setTool('select');
  if (T.showOverlay) {   // flash the area so it's clear what was picked
    const id = l.id;
    setTimeout(() => { const cur = E.recipe.layers[T.selLayer]; if (E.tool === 'select' && cur && cur.id === id && T.showOverlay) { T.showOverlay = false; ED.setTool('select'); } }, 1400);
  }
}
function selectOverlay() {
  const ov = E.overlay, l = E.recipe.layers[T.selLayer];
  if (!l || !l.g || !E.lastView) { ov.innerHTML = ''; return; }
  if (T.dragging) return;   // keep the handle under the pointer alive
  if (l.kind === 'linear') {
    const [ax, ay] = ED.srcToScreen(l.g.x1, l.g.y1), [bx, by] = ED.srcToScreen(l.g.x2, l.g.y2);
    const nx = -(by - ay), ny = bx - ax, nl = Math.hypot(nx, ny) || 1, L = 4000;
    const ln = (x, y) => `M${x - nx / nl * L} ${y - ny / nl * L}L${x + nx / nl * L} ${y + ny / nl * L}`;
    ov.innerHTML = `<svg class="ed-ovsvg"><path d="${ln(ax, ay)}" stroke="#fff" stroke-width="1.5" fill="none" stroke-dasharray="6 4"/>
      <path d="${ln(bx, by)}" stroke="#fff" stroke-width="1.5" fill="none" stroke-dasharray="2 4"/><path d="M${ax} ${ay}L${bx} ${by}" stroke="#fff" stroke-width="1" fill="none"/></svg>
      <div class="ed-hdl solid" data-drag="1" style="left:${ax}px;top:${ay}px"></div><div class="ed-hdl" data-drag="2" style="left:${bx}px;top:${by}px"></div>`;
  } else {
    const [cx, cy] = ED.srcToScreen(l.g.cx, l.g.cy), [ex, ey0] = ED.srcToScreen(l.g.cx + l.g.rx, l.g.cy), [ex1, ey] = ED.srcToScreen(l.g.cx, l.g.cy + l.g.ry * E.W / E.H);
    const rx = Math.hypot(ex - cx, ey0 - cy), ry = Math.hypot(ex1 - cx, ey - cy), f = 1 - (l.g.feather ?? 0.5);
    ov.innerHTML = `<svg class="ed-ovsvg"><ellipse cx="${cx}" cy="${cy}" rx="${rx}" ry="${ry}" stroke="#fff" stroke-width="1.5" fill="none"/>
      <ellipse cx="${cx}" cy="${cy}" rx="${rx * f}" ry="${ry * f}" stroke="#fff" stroke-width="1" fill="none" stroke-dasharray="3 4"/></svg>
      <div class="ed-hdl solid" data-drag="c" style="left:${cx}px;top:${cy}px"></div><div class="ed-hdl" data-drag="x" style="left:${ex}px;top:${ey0}px"></div><div class="ed-hdl" data-drag="y" style="left:${ex1}px;top:${ey}px"></div>`;
  }
  $$('[data-drag]', ov).forEach(hd => hd.onpointerdown = ev => {
    ev.preventDefault(); ev.stopPropagation();
    const which = hd.dataset.drag, rc = ov.getBoundingClientRect();
    const start = ED.screenToSrc(ev.clientX - rc.left, ev.clientY - rc.top), g0 = { ...l.g };
    const mv = e => {
      const [u, v] = ED.screenToSrc(e.clientX - rc.left, e.clientY - rc.top);
      if (which === '1') { l.g.x1 = u; l.g.y1 = v; } else if (which === '2') { l.g.x2 = u; l.g.y2 = v; }
      else if (which === 'c') { l.g.cx = g0.cx + u - start[0]; l.g.cy = g0.cy + v - start[1]; }
      else if (which === 'x') l.g.rx = Math.max(0.02, Math.hypot(u - l.g.cx, (v - l.g.cy) * E.H / E.W));
      else if (which === 'y') l.g.ry = Math.max(0.02, Math.hypot((u - l.g.cx) * E.W / E.H, v - l.g.cy) * E.H / E.W);
      rebuildSoon();
    };
    const up = () => { removeEventListener('pointermove', mv); removeEventListener('pointerup', up); ED.commit(); };
    addEventListener('pointermove', mv); addEventListener('pointerup', up);
  });
}

// ------------------------------------------------------------ Portrait
function portraitPanel(panel) {
  const p = E.recipe.portrait = E.recipe.portrait || { blur: 0 };
  panel.appendChild(h2('div', 'ed-help', 'Blur the background so the subject stands out, like a big-aperture lens. The subject is found automatically; paint to fix the edges.'));
  const v = T.vision;
  if (!v || v.id !== E.srcId || v.loading) {
    panel.appendChild(h2('div', 'ed-help', '<span class="ed-spin sm"></span> Finding the subject…'));
    visionMasks().then(() => { if (E.open && E.tool === 'portrait') ED.setTool('portrait'); });
    return;
  }
  if (!v.subject && !v.person) panel.appendChild(h2('div', 'ed-help', 'No clear subject found. Paint over what should stay sharp.'));
  panel.appendChild(ED.slider('Blur', p.blur || 0, { min: 0, max: 100, def: 0 }, val => {
    const was = p.blur > 0; p.blur = val;
    if (!was && val > 0) rebuildMasks();
  }));
  if (v.person && v.subject) {
    const ch = h2('div', 'ed-chips');
    ch.append(ED.chip('Keep everything in front sharp', p.mask !== 'person', () => { p.mask = 'subject'; rebuildMasks(); ED.commit(); ED.setTool('portrait'); }),
              ED.chip('Keep only people sharp', p.mask === 'person', () => { p.mask = 'person'; rebuildMasks(); ED.commit(); ED.setTool('portrait'); }));
    panel.appendChild(ch);
  }
  panel.appendChild(h2('div', 'ed-label', 'Fix the edges'));
  T.pMode = T.pMode || 'sharp';
  const row = h2('div', 'ed-row');
  row.append(ED.chip('Paint sharp', T.pMode === 'sharp', () => { T.pMode = 'sharp'; ED.setTool('portrait'); }, 'Paint over parts that should stay sharp'),
             ED.chip('Paint blurred', T.pMode === 'blur', () => { T.pMode = 'blur'; ED.setTool('portrait'); }, 'Paint over parts that should be blurred'),
             ED.chip('Show area', !!T.pShow, () => { T.pShow = !T.pShow; ED.setTool('portrait'); }, 'Tint what stays sharp'));
  panel.appendChild(row);
  panel.appendChild(brushSizeSlider());
  E.showMask = T.pShow ? 99 : null;
  if (p.blur > 0 && !T.pmask) rebuildMasks();
  startBrush({
    onMove: (pts, rn) => { if (T.pmask) previewStroke(0, T.pmask, { pts, r: rn, add: T.pMode === 'sharp', soft: 0.5 }, true); },
    onStroke: (pts, rn) => {
      (p.strokes = p.strokes || []).push({ pts: thin(pts), r: rn, add: T.pMode === 'sharp', soft: 0.5 });
      if (!p.blur) p.blur = 40;
      rebuildMasks(); ED.commit(); ED.setTool('portrait');
    },
  });
}

// ------------------------------------------------------------ Fix: erase, heal, clone, red-eye (changes pixels of the working copy)
/** soft mask (Float32, 0..1) of a stroke inside a box */
function strokeMask(op, W, H, bx, by, bw, bh) {
  const m = new Float32Array(bw * bh), r = Math.max(1, op.r * Math.max(W, H)), soft = op.soft ?? 0.35, r0 = r * (1 - soft);
  const pts = []; let prev = null;
  for (const [u, v] of op.pts) {
    const p = [u * W, v * H];
    if (prev) { const d = Math.hypot(p[0] - prev[0], p[1] - prev[1]), st = Math.max(1, r * 0.2); for (let t = st; t < d; t += st) pts.push([prev[0] + (p[0] - prev[0]) * t / d, prev[1] + (p[1] - prev[1]) * t / d]); }
    pts.push(p); prev = p;
  }
  for (const [px, py] of pts) {
    const x0 = Math.max(0, Math.floor(px - r - bx)), x1 = Math.min(bw - 1, Math.ceil(px + r - bx)), y0 = Math.max(0, Math.floor(py - r - by)), y1 = Math.min(bh - 1, Math.ceil(py + r - by));
    for (let y = y0; y <= y1; y++) for (let x = x0; x <= x1; x++) {
      const d = Math.hypot(x + bx - px, y + by - py);
      const k = d <= r0 ? 1 : d >= r ? 0 : 1 - (d - r0) / (r - r0 || 1);
      const i = y * bw + x; if (k > m[i]) m[i] = k;
    }
  }
  return m;
}
function opBox(op, W, H, pad) {
  const r = op.r * Math.max(W, H);
  let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
  for (const [u, v] of op.pts) { x0 = Math.min(x0, u * W); y0 = Math.min(y0, v * H); x1 = Math.max(x1, u * W); y1 = Math.max(y1, v * H); }
  const p = r + (pad || 0);
  x0 = Math.max(0, Math.floor(x0 - p)); y0 = Math.max(0, Math.floor(y0 - p)); x1 = Math.min(W, Math.ceil(x1 + p)); y1 = Math.min(H, Math.ceil(y1 + p));
  return { x: x0, y: y0, w: Math.max(1, x1 - x0), h: Math.max(1, y1 - y0) };
}
/** healing brush: find a nearby patch whose surroundings match, copy it, then blend its colour into the surroundings */
function heal(ctx, W, H, op) {
  const r = Math.max(1, op.r * Math.max(W, H));
  const box = opBox(op, W, H, r * 4.5);
  const img = ctx.getImageData(box.x, box.y, box.w, box.h), d = img.data, bw = box.w, bh = box.h;
  const inner = opBox(op, W, H, 0), ix = inner.x - box.x, iy = inner.y - box.y;
  const M = strokeMask(op, W, H, inner.x, inner.y, inner.w, inner.h);
  // ring = pixels just outside the stroke, used to judge each candidate source
  const ring = [], grow = Math.max(2, Math.round(r * 0.35));
  for (let y = -grow; y < inner.h + grow; y++) for (let x = -grow; x < inner.w + grow; x++) {
    const inside = x >= 0 && y >= 0 && x < inner.w && y < inner.h && M[y * inner.w + x] > 0.02;
    if (inside) continue;
    let near = false;
    for (let k = -grow; k <= grow && !near; k += grow) for (let l = -grow; l <= grow && !near; l += grow) {
      const xx = x + k, yy = y + l; if (xx >= 0 && yy >= 0 && xx < inner.w && yy < inner.h && M[yy * inner.w + xx] > 0.5) near = true;
    }
    if (near) ring.push([x + ix, y + iy]);
  }
  const px = (x, y, c) => d[(y * bw + x) * 4 + c];
  let best = null, bestCost = Infinity;
  const cand = [];
  if (op.off) cand.push([Math.round(op.off[0] * W), Math.round(op.off[1] * H)]);
  else for (let k = 0; k < 48; k++) { const a = k * 2.399963, rr = r * (1.8 + (k % 6) * 0.55); cand.push([Math.round(Math.cos(a) * rr), Math.round(Math.sin(a) * rr)]); }
  const step = Math.max(1, Math.floor(ring.length / 700));
  for (const [ox, oy] of cand) {
    if (ix + ox < 0 || iy + oy < 0 || ix + inner.w + ox > bw || iy + inner.h + oy > bh) continue;
    if (!op.off && Math.abs(ox) < inner.w * 0.6 && Math.abs(oy) < inner.h * 0.6) continue;   // the source must not overlap the stroke
    let cost = 0;
    for (let i = 0; i < ring.length; i += step) {
      const [x, y] = ring[i], sx = x + ox, sy = y + oy;
      if (x < 0 || y < 0 || x >= bw || y >= bh || sx < 0 || sy < 0 || sx >= bw || sy >= bh) { cost += 3 * 65025; continue; }
      for (let c = 0; c < 3; c++) { const e = px(x, y, c) - px(sx, sy, c); cost += e * e; }
    }
    if (cost < bestCost) { bestCost = cost; best = [ox, oy]; }
  }
  if (!best) return;
  const [ox, oy] = best;
  // colour difference along the edge, spread smoothly inside (a small membrane solve on a coarse grid)
  const gs = Math.max(1, Math.ceil(Math.max(inner.w, inner.h) / 48)), gw = Math.ceil(inner.w / gs) + 2, gh = Math.ceil(inner.h / gs) + 2;
  const D = [new Float32Array(gw * gh), new Float32Array(gw * gh), new Float32Array(gw * gh)], fixed = new Uint8Array(gw * gh);
  for (let gy = 0; gy < gh; gy++) for (let gx = 0; gx < gw; gx++) {
    const x = Math.min(inner.w - 1, Math.max(0, (gx - 1) * gs)), y = Math.min(inner.h - 1, Math.max(0, (gy - 1) * gs));
    if (M[y * inner.w + x] < 0.05 || gx === 0 || gy === 0 || gx === gw - 1 || gy === gh - 1) {
      fixed[gy * gw + gx] = 1;
      const X = x + ix, Y = y + iy, SX = X + ox, SY = Y + oy;
      if (SX >= 0 && SY >= 0 && SX < bw && SY < bh) for (let c = 0; c < 3; c++) D[c][gy * gw + gx] = px(X, Y, c) - px(SX, SY, c);
    }
  }
  for (let it = 0; it < 300; it++) for (let c = 0; c < 3; c++) {
    const A = D[c];
    for (let gy = 1; gy < gh - 1; gy++) for (let gx = 1; gx < gw - 1; gx++) { const i = gy * gw + gx; if (!fixed[i]) A[i] = (A[i - 1] + A[i + 1] + A[i - gw] + A[i + gw]) * 0.25; }
  }
  const src = new Uint8ClampedArray(d);
  for (let y = 0; y < inner.h; y++) for (let x = 0; x < inner.w; x++) {
    const m = M[y * inner.w + x]; if (m <= 0) continue;
    const X = x + ix, Y = y + iy, SX = X + ox, SY = Y + oy;
    if (SX < 0 || SY < 0 || SX >= bw || SY >= bh) continue;
    const fx = x / gs + 1, fy = y / gs + 1, x0 = Math.floor(fx), y0 = Math.floor(fy), tx = fx - x0, ty = fy - y0;
    const i0 = y0 * gw + x0, x1i = Math.min(gw - 1, x0 + 1) - x0, y1i = (Math.min(gh - 1, y0 + 1) - y0) * gw;
    for (let c = 0; c < 3; c++) {
      const A = D[c], dd = (A[i0] * (1 - tx) + A[i0 + x1i] * tx) * (1 - ty) + (A[i0 + y1i] * (1 - tx) + A[i0 + y1i + x1i] * tx) * ty;
      const k = (Y * bw + X) * 4 + c;
      d[k] = src[k] * (1 - m) + (src[(SY * bw + SX) * 4 + c] + dd) * m;
    }
  }
  ctx.putImageData(img, box.x, box.y);
  op.off = [ox / W, oy / H];   // remember where it came from, so the result is the same every time (and at full size)
}
function cloneOp(ctx, W, H, op) {
  const box = opBox(op, W, H, 0), ox = Math.round(op.off[0] * W), oy = Math.round(op.off[1] * H);
  const img = ctx.getImageData(box.x, box.y, box.w, box.h), s = ctx.getImageData(box.x + ox, box.y + oy, box.w, box.h);
  const M = strokeMask(op, W, H, box.x, box.y, box.w, box.h), d = img.data, sd = s.data;
  for (let i = 0; i < box.w * box.h; i++) { const m = M[i]; if (m <= 0 || sd[i * 4 + 3] === 0) continue; for (let c = 0; c < 3; c++) d[i * 4 + c] = d[i * 4 + c] * (1 - m) + sd[i * 4 + c] * m; }
  ctx.putImageData(img, box.x, box.y);
}
function redEye(ctx, W, H, op) {
  const box = opBox(op, W, H, 0), img = ctx.getImageData(box.x, box.y, box.w, box.h), d = img.data;
  const M = strokeMask(op, W, H, box.x, box.y, box.w, box.h);
  for (let i = 0; i < box.w * box.h; i++) {
    const m = M[i]; if (m <= 0) continue;
    const r = d[i * 4], g = d[i * 4 + 1], b = d[i * 4 + 2];
    if (r > 60 && r > (g + b) * 0.75) { const n = (g + b) / 2 * 0.8; d[i * 4] = r * (1 - m) + n * m; d[i * 4 + 1] = g * (1 - m * 0.2); d[i * 4 + 2] = b * (1 - m * 0.2); }
  }
  ctx.putImageData(img, box.x, box.y);
}

// erase: fill from the rest of the photo (PatchMatch, in a background worker so nothing freezes)
const WORKER = `
self.onmessage = e => { const { id, w, h, rgba, mask, seed } = e.data; self.postMessage({ id, rgba: inpaint(rgba, mask, w, h, seed) }); };
function rng(s) { return () => { s = (s * 1664525 + 1013904223) >>> 0; return s / 4294967296; }; }
function down(img, mask, w, h) {
  const W = Math.max(1, w >> 1), H = Math.max(1, h >> 1), o = new Float32Array(W * H * 3), m = new Uint8Array(W * H);
  for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
    let r = 0, g = 0, b = 0, n = 0, hole = 0;
    for (let dy = 0; dy < 2; dy++) for (let dx = 0; dx < 2; dx++) { const X = Math.min(w - 1, x * 2 + dx), Y = Math.min(h - 1, y * 2 + dy), i = Y * w + X;
      if (mask[i]) { hole++; continue; } r += img[i * 3]; g += img[i * 3 + 1]; b += img[i * 3 + 2]; n++; }
    const j = y * W + x; m[j] = hole >= 2 || n === 0 ? 1 : 0;
    if (n) { o[j * 3] = r / n; o[j * 3 + 1] = g / n; o[j * 3 + 2] = b / n; }
  }
  return { img: o, mask: m, w: W, h: H };
}
function inpaint(rgba, mask0, w0, h0, seed) {
  const R = rng(seed || 1), P = 3;   // 7x7 patches
  const img0 = new Float32Array(w0 * h0 * 3);
  for (let i = 0; i < w0 * h0; i++) { img0[i * 3] = rgba[i * 4]; img0[i * 3 + 1] = rgba[i * 4 + 1]; img0[i * 3 + 2] = rgba[i * 4 + 2]; }
  const pyr = [{ img: img0, mask: mask0, w: w0, h: h0 }];
  while (true) {
    const t = pyr[pyr.length - 1];
    let holeMax = 0;
    for (let y = 0; y < t.h; y++) { let run = 0; for (let x = 0; x < t.w; x++) { if (t.mask[y * t.w + x]) { run++; if (run > holeMax) holeMax = run; } else run = 0; } }
    if (holeMax <= 10 || Math.min(t.w, t.h) < 40) break;
    pyr.push(down(t.img, t.mask, t.w, t.h));
  }
  // coarsest level: let colour flow in from the edges
  { const { img, mask, w, h } = pyr[pyr.length - 1];
    for (let i = 0; i < w * h; i++) if (mask[i]) img[i * 3] = img[i * 3 + 1] = img[i * 3 + 2] = -1;
    for (let it = 0; it < 600; it++) { let changed = 0;
      for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) { const i = y * w + x; if (!mask[i]) continue; let r = 0, g = 0, b = 0, n = 0;
        const nb = []; if (x > 0) nb.push(i - 1); if (x < w - 1) nb.push(i + 1); if (y > 0) nb.push(i - w); if (y < h - 1) nb.push(i + w);
        for (const j of nb) { if (img[j * 3] < 0) continue; r += img[j * 3]; g += img[j * 3 + 1]; b += img[j * 3 + 2]; n++; }
        if (n) { const was = img[i * 3]; img[i * 3] = r / n; img[i * 3 + 1] = g / n; img[i * 3 + 2] = b / n; if (Math.abs(was - img[i * 3]) > 0.5) changed++; } }
      if (!changed) break; }
    for (let i = 0; i < w * h; i++) if (img[i * 3] < 0) img[i * 3] = img[i * 3 + 1] = img[i * 3 + 2] = 128; }
  let nnf = null, prevW = 0, prevH = 0;
  for (let L = pyr.length - 1; L >= 0; L--) {
    const lv = pyr[L], { w, h, mask } = lv, img = lv.img;
    if (L < pyr.length - 1) {   // bring the coarser fill up
      const c = pyr[L + 1];
      for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) { const i = y * w + x; if (!mask[i]) continue;
        const fx = Math.min(c.w - 1, x / 2), fy = Math.min(c.h - 1, y / 2), X0 = Math.floor(fx), Y0 = Math.floor(fy), X1 = Math.min(c.w - 1, X0 + 1), Y1 = Math.min(c.h - 1, Y0 + 1), tx = fx - X0, ty = fy - Y0;
        for (let k = 0; k < 3; k++) img[i * 3 + k] = (c.img[(Y0 * c.w + X0) * 3 + k] * (1 - tx) + c.img[(Y0 * c.w + X1) * 3 + k] * tx) * (1 - ty) + (c.img[(Y1 * c.w + X0) * 3 + k] * (1 - tx) + c.img[(Y1 * c.w + X1) * 3 + k] * tx) * ty; }
    }
    // where patches may come from: fully outside the hole
    const valid = new Uint8Array(w * h), vlist = [];
    for (let y = P; y < h - P; y++) for (let x = P; x < w - P; x++) { let ok = true;
      for (let dy = -P; dy <= P && ok; dy++) for (let dx = -P; dx <= P; dx++) if (mask[(y + dy) * w + x + dx]) { ok = false; break; }
      if (ok) { valid[y * w + x] = 1; vlist.push(y * w + x); } }
    if (!vlist.length) continue;
    // patches that need a match: those touching the hole
    const tgt = [];
    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) { let t = false;
      for (let dy = -P; dy <= P && !t; dy++) for (let dx = -P; dx <= P; dx++) { const X = x + dx, Y = y + dy; if (X >= 0 && Y >= 0 && X < w && Y < h && mask[Y * w + X]) { t = true; break; } }
      if (t) tgt.push(y * w + x); }
    const nn = new Int32Array(w * h).fill(-1), nd = new Float32Array(w * h).fill(1e30);
    const dist = (t, s, cut) => { const tx = t % w, ty = (t / w) | 0, sx = s % w, sy = (s / w) | 0; let d = 0, n = 0;
      for (let dy = -P; dy <= P; dy++) { const TY = ty + dy; if (TY < 0 || TY >= h) continue;
        for (let dx = -P; dx <= P; dx++) { const TX = tx + dx; if (TX < 0 || TX >= w) continue; const a = (TY * w + TX) * 3, b = ((sy + dy) * w + sx + dx) * 3;
          const e0 = img[a] - img[b], e1 = img[a + 1] - img[b + 1], e2 = img[a + 2] - img[b + 2]; d += e0 * e0 + e1 * e1 + e2 * e2; n++; }
        if (n && d > cut * 49) return 1e30; }
      return n ? d / n : 1e30; };
    for (const t of tgt) {
      let s = -1;
      if (nnf && prevW) { const x = t % w, y = (t / w) | 0, px = Math.min(prevW - 1, x >> 1), py = Math.min(prevH - 1, y >> 1), p = nnf[py * prevW + px];
        if (p >= 0) { const c = Math.min(w - 1, (p % prevW) * 2 + (x & 1)), r = Math.min(h - 1, ((p / prevW) | 0) * 2 + (y & 1)); if (valid[r * w + c]) s = r * w + c; } }
      if (s < 0) s = vlist[(R() * vlist.length) | 0];
      nn[t] = s; nd[t] = dist(t, s, 1e30);
    }
    const iters = L === 0 ? 3 : 5;
    for (let em = 0; em < iters; em++) {
      for (let pm = 0; pm < 4; pm++) {
        const fwd = pm % 2 === 0, dd = fwd ? 1 : -1;
        for (let k = 0; k < tgt.length; k++) {
          const t = tgt[fwd ? k : tgt.length - 1 - k], x = t % w, y = (t / w) | 0;
          // propagation: try the neighbour's match, shifted
          const nbx = x - dd, nby = y - dd;
          if (nbx >= 0 && nbx < w) { const q = nn[y * w + nbx]; if (q >= 0) { const c = q % w + dd, r = (q / w) | 0; if (c >= 0 && c < w && valid[r * w + c]) { const dv = dist(t, r * w + c, nd[t]); if (dv < nd[t]) { nd[t] = dv; nn[t] = r * w + c; } } } }
          if (nby >= 0 && nby < h) { const q = nn[nby * w + x]; if (q >= 0) { const c = q % w, r = ((q / w) | 0) + dd; if (r >= 0 && r < h && valid[r * w + c]) { const dv = dist(t, r * w + c, nd[t]); if (dv < nd[t]) { nd[t] = dv; nn[t] = r * w + c; } } } }
          // random search around the current match, shrinking
          let rad = Math.max(w, h);
          while (rad >= 1) { const c = (nn[t] % w) + Math.round((R() * 2 - 1) * rad), r = ((nn[t] / w) | 0) + Math.round((R() * 2 - 1) * rad);
            if (c >= 0 && r >= 0 && c < w && r < h && valid[r * w + c]) { const s = r * w + c, dv = dist(t, s, nd[t]); if (dv < nd[t]) { nd[t] = dv; nn[t] = s; } }
            rad >>= 1; }
        }
      }
      // vote: each hole pixel = weighted average of the patches covering it
      const ds = tgt.map(t => nd[t]).filter(v => v < 1e29).sort((a, b) => a - b), sig = Math.max(1, ds[Math.floor(ds.length * 0.75)] || 1);
      const acc = new Float32Array(w * h * 3), wt = new Float32Array(w * h);
      for (const t of tgt) { const s = nn[t]; if (s < 0) continue; const tx = t % w, ty = (t / w) | 0, sx = s % w, sy = (s / w) | 0, k = Math.exp(-nd[t] / (2 * sig));
        for (let dy = -P; dy <= P; dy++) for (let dx = -P; dx <= P; dx++) { const X = tx + dx, Y = ty + dy; if (X < 0 || Y < 0 || X >= w || Y >= h) continue; const i = Y * w + X; if (!mask[i]) continue;
          const j = ((sy + dy) * w + sx + dx) * 3; acc[i * 3] += img[j] * k; acc[i * 3 + 1] += img[j + 1] * k; acc[i * 3 + 2] += img[j + 2] * k; wt[i] += k; } }
      for (let i = 0; i < w * h; i++) if (mask[i] && wt[i] > 0) { img[i * 3] = acc[i * 3] / wt[i]; img[i * 3 + 1] = acc[i * 3 + 1] / wt[i]; img[i * 3 + 2] = acc[i * 3 + 2] / wt[i]; }
    }
    nnf = nn; prevW = w; prevH = h;
  }
  const out = new Uint8ClampedArray(rgba);
  for (let i = 0; i < w0 * h0; i++) if (mask0[i]) { out[i * 4] = img0[i * 3]; out[i * 4 + 1] = img0[i * 3 + 1]; out[i * 4 + 2] = img0[i * 3 + 2]; }
  return out;
}`;
let worker = null, wid = 0;
const pending = new Map();
function getWorker() {
  if (worker) return worker;
  worker = new Worker(URL.createObjectURL(new Blob([WORKER], { type: 'text/javascript' })));
  worker.onmessage = e => { const p = pending.get(e.data.id); if (p) { pending.delete(e.data.id); p(e.data.rgba); } };
  worker.onerror = e => { console.warn('erase worker', e); for (const [, p] of pending) p(null); pending.clear(); worker = null; };
  return worker;
}
const ERASE_MAX = 720;
/** erase one stroke at this canvas's resolution; returns the fill (to reuse when saving at full size) */
async function eraseOp(ctx, W, H, op) {
  const r = op.r * Math.max(W, H), inner = opBox(op, W, H, 0);
  const box = opBox(op, W, H, Math.max(48, Math.max(inner.w, inner.h) * 0.9 + r));
  const s = Math.min(1, ERASE_MAX / Math.max(box.w, box.h));
  const w = Math.max(8, Math.round(box.w * s)), h = Math.max(8, Math.round(box.h * s));
  const c = document.createElement('canvas'); c.width = w; c.height = h;
  const cx = c.getContext('2d', { willReadFrequently: true });
  cx.drawImage(ctx.canvas, box.x, box.y, box.w, box.h, 0, 0, w, h);
  const rgba = cx.getImageData(0, 0, w, h);
  // hole = the stroke, grown a little so no edge of the object is left behind
  const Mfull = strokeMask({ ...op, r: op.r * 1.12, soft: 0 }, W, H, box.x, box.y, box.w, box.h);
  const mask = new Uint8Array(w * h);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) mask[y * w + x] = Mfull[Math.min(box.h - 1, Math.floor(y / s)) * box.w + Math.min(box.w - 1, Math.floor(x / s))] > 0.3 ? 1 : 0;
  // Enhance installed: LaMa on this Mac fills big holes far better than PatchMatch (falls back on any error)
  const smart = ED.smartFill ? await ED.smartFill(c, mask, w, h).catch(() => null) : null;
  if (smart) {
    const k = rgba.data; cx.drawImage(smart, 0, 0, w, h);
    const sd = cx.getImageData(0, 0, w, h);
    for (let i = 0; i < w * h; i++) if (!mask[i]) { sd.data[i * 4] = k[i * 4]; sd.data[i * 4 + 1] = k[i * 4 + 1]; sd.data[i * 4 + 2] = k[i * 4 + 2]; }
    cx.putImageData(sd, 0, 0);
    const res = { x: box.x / W, y: box.y / H, w: box.w / W, h: box.h / H, canvas: c };
    pasteFill(ctx, W, H, op, res);
    return res;
  }
  const id = ++wid;
  const filled = await new Promise(res => { pending.set(id, res); getWorker().postMessage({ id, w, h, rgba: rgba.data, mask, seed: op.seed || 7 }); });
  if (!filled) return null;
  rgba.data.set(filled);
  cx.putImageData(rgba, 0, 0);
  const res = { x: box.x / W, y: box.y / H, w: box.w / W, h: box.h / H, canvas: c };
  pasteFill(ctx, W, H, op, res);
  return res;
}
/** put a fill back, scaled to this canvas, only inside the (softened) hole */
function pasteFill(ctx, W, H, op, f) {
  const bx = Math.round(f.x * W), by = Math.round(f.y * H), bw = Math.max(1, Math.min(W - bx, Math.round(f.w * W))), bh = Math.max(1, Math.min(H - by, Math.round(f.h * H)));
  const up = document.createElement('canvas'); up.width = bw; up.height = bh;
  const ux = up.getContext('2d', { willReadFrequently: true }); ux.imageSmoothingQuality = 'high'; ux.drawImage(f.canvas, 0, 0, bw, bh);
  const ud = ux.getImageData(0, 0, bw, bh).data, big = ctx.getImageData(bx, by, bw, bh), bd = big.data;
  const M = strokeMask({ ...op, r: op.r * 1.18, soft: 0.25 }, W, H, bx, by, bw, bh);
  for (let k = 0; k < bw * bh; k++) { const m = M[k]; if (m <= 0) continue; for (let c = 0; c < 3; c++) bd[k * 4 + c] = bd[k * 4 + c] * (1 - m) + ud[k * 4 + c] * m; }
  ctx.putImageData(big, bx, by);
}
/** apply retouch operations to a canvas (the working copy, or the full-size photo when saving) */
async function applyRetouch(canvas, scale, from, stop) {
  const ctx = canvas.getContext('2d', { willReadFrequently: true }), W = canvas.width, H = canvas.height;
  const ops = E.recipe.retouch;
  T.eraseCache = T.eraseCache || new Map();
  let skipped = 0;
  for (let i = from || 0; i < ops.length; i++) {
    if (stop && stop()) return false;   // a newer rebuild replaced this one
    const op = ops[i];
    try {
      if (op.type === 'heal') heal(ctx, W, H, op);
      else if (op.type === 'clone') cloneOp(ctx, W, H, op);
      else if (op.type === 'redeye') redEye(ctx, W, H, op);
      else if (op.type === 'erase') {
        const cached = T.eraseCache.get(op.id);
        if (cached) pasteFill(ctx, W, H, op, cached);   // reuse the fill (also when saving at full size)
        else { const res = await eraseOp(ctx, W, H, op); if (res && scale === 1) T.eraseCache.set(op.id, res); }
      } else if (op.type === 'ai' && ED.aiApply) await ED.aiApply(ctx, W, H, op, scale);
    } catch (e) {   // one broken step (e.g. an AI result file that no longer exists) must not stop the edit from opening or saving
      console.warn('retouch step skipped', op.type, e);
      skipped++;
    }
  }
  if (skipped && typeof toast === 'function') toast(skipped === 1 ? 'One retouching step could not be applied (its result file is missing) and was skipped.' : skipped + ' retouching steps could not be applied and were skipped.');
  return true;
}
/** rebuild the working copy from the photo + all retouching (after undo, or when reopening an edit).
    Calls are serialised; a rebuild that is overtaken by a newer one stops early (the newer one redoes everything). */
let rbChain = Promise.resolve(), rbGen = 0, rbRunning = 0;
function rebuildBase() {
  const gen = ++rbGen;
  rbRunning++;
  const job = rbChain.catch(() => {}).then(() => rebuildBaseNow(gen)).finally(() => { rbRunning--; });
  rbChain = job;
  return job;
}
async function rebuildBaseNow(gen) {
  if (gen !== rbGen || !E.srcImg || !E.base) return;
  const ctx = E.base.getContext('2d');
  ctx.drawImage(E.srcImg, 0, 0, E.W, E.H);
  if (E.recipe.retouch.length) {
    ED.busy(1, 'Re-applying retouching…');
    try { if (!(await applyRetouch(E.base, 1, 0, () => gen !== rbGen))) return; } finally { ED.busy(-1); }
  }
  if (gen !== rbGen || !E.base) return;
  T.appliedOps = JSON.stringify(E.recipe.retouch.map(o => o.id));
  E.r.setSource(E.base);
  T.sky = null;
  ED.render();
}
async function addRetouch(op) {
  op.id = op.id || Date.now() + '-' + Math.round(Math.random() * 1e6);
  E.recipe.retouch.push(op);
  if (rbRunning) await rebuildBase();   // a rebuild is replaying the list: redo it all, including this step
  else {
    const msg = op.type === 'erase' ? 'Erasing…' : op.type === 'heal' ? 'Healing…' : null;
    if (msg) ED.busy(1, msg);
    rbRunning++;
    const job = rbChain.catch(() => {}).then(() => applyRetouch(E.base, 1, E.recipe.retouch.length - 1));
    rbChain = job;
    try { await job; } finally { rbRunning--; if (msg) ED.busy(-1); }
    T.appliedOps = JSON.stringify(E.recipe.retouch.map(o => o.id));
    E.r.setSource(E.base);
  }
  ED.commit(); ED.render();
  if (E.tool === 'fix') ED.setTool('fix');
}

function fixPanel(panel) {
  T.fix = T.fix || 'erase';
  const modes = [['erase', 'Erase', 'Paint over something to remove it; the gap is filled from the rest of the photo'],
                 ['heal', 'Heal', 'Paint over spots, blemishes and small marks'],
                 ['clone', 'Clone', 'Copy one area over another'],
                 ['redeye', 'Red eye', 'Click on each red eye']];
  const row = h2('div', 'ed-chips');
  modes.forEach(([k, n, d]) => row.appendChild(ED.chip(n, T.fix === k, () => { T.fix = k; T.cloneSrc = null; ED.setTool('fix'); }, d)));
  panel.appendChild(row);
  panel.appendChild(h2('div', 'ed-help', modes.find(m => m[0] === T.fix)[2] + '.'));
  panel.appendChild(brushSizeSlider());
  if (T.fix === 'clone') panel.appendChild(h2('div', 'ed-help', T.cloneSrc ? 'Source set (white ring). Paint where it should go. ⌥-click to pick a new source.' : '<b>Click the area to copy from</b> first.'));
  const n = E.recipe.retouch.length;
  if (n) {
    const r2 = h2('div', 'ed-row');
    const last = h2('button', 'ed-btn ghost', 'Undo last fix'); last.onclick = async () => { E.recipe.retouch.pop(); await rebuildBase(); ED.commit(); ED.setTool('fix'); };
    const all = h2('button', 'ed-btn ghost', `Remove all (${n})`); all.onclick = async () => { E.recipe.retouch = []; await rebuildBase(); ED.commit(); ED.setTool('fix'); };
    r2.append(last, all); panel.appendChild(r2);
  }
  if (ED.aiAvailable && ED.aiAvailable()) panel.appendChild(h2('div', 'ed-help', 'For bigger objects, <b>AI › Remove</b> gives a more natural fill.'));
  const st = $('.ed-stage', E.el);
  const at = ev => { const rc = st.getBoundingClientRect(); return ED.screenToSrc(ev.clientX - rc.left, ev.clientY - rc.top); };
  startBrush({
    click: ev => {
      if (T.fix === 'clone' && (ev.altKey || !T.cloneSrc)) { T.cloneSrc = at(ev); ED.setTool('fix'); return true; }
      if (T.fix === 'redeye') { addRetouch({ type: 'redeye', pts: [at(ev)], r: brushNorm(), soft: 0.3 }); return true; }
      return false;
    },
    onMove: (pts, rn) => drawStrokePreview(pts, rn),
    onStroke: (pts, rn) => {
      clearStrokePreview();
      const op = { type: T.fix, pts: thin(pts), r: rn, soft: T.fix === 'erase' ? 0 : 0.35, seed: (Math.random() * 1e9) | 0 };
      if (T.fix === 'clone') op.off = [T.cloneSrc[0] - pts[0][0], T.cloneSrc[1] - pts[0][1]];
      addRetouch(op);
    },
  });
}
function drawStrokePreview(pts, rn) {
  const ov = E.overlay;
  let cv = $('canvas.ed-paint', ov);
  if (!cv) { cv = h2('canvas', 'ed-paint'); ov.appendChild(cv); }
  const dpr = devicePixelRatio || 1;
  cv.width = ov.clientWidth * dpr; cv.height = ov.clientHeight * dpr; cv.style.width = ov.clientWidth + 'px'; cv.style.height = ov.clientHeight + 'px';
  const ctx = cv.getContext('2d'); ctx.scale(dpr, dpr);
  const rpx = rn * Math.max(E.W, E.H) * E.scale / dpr;
  ctx.strokeStyle = T.fix === 'erase' ? 'rgba(255,60,90,.55)' : 'rgba(255,255,255,.45)'; ctx.lineWidth = rpx * 2; ctx.lineCap = ctx.lineJoin = 'round';
  ctx.beginPath();
  pts.forEach(([u, v], i) => { const [x, y] = ED.srcToScreen(u, v); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
  if (pts.length === 1) { const [x, y] = ED.srcToScreen(...pts[0]); ctx.lineTo(x + 0.1, y); }
  ctx.stroke();
  if (T.fix === 'clone' && T.cloneSrc) {
    const last = pts[pts.length - 1], [x, y] = ED.srcToScreen(T.cloneSrc[0] + last[0] - pts[0][0], T.cloneSrc[1] + last[1] - pts[0][1]);
    ctx.strokeStyle = '#fff'; ctx.lineWidth = 1.5; ctx.beginPath(); ctx.arc(x, y, rpx, 0, 7); ctx.stroke();
  }
}
function clearStrokePreview() { const c = E.overlay && $('canvas.ed-paint', E.overlay); if (c) c.remove(); }
function fixOverlay() {
  let m = $('.ed-clonesrc', E.overlay);
  if (T.fix === 'clone' && T.cloneSrc && E.lastView && !$('canvas.ed-paint', E.overlay)) {
    const [x, y] = ED.srcToScreen(T.cloneSrc[0], T.cloneSrc[1]);
    if (!m) { m = h2('div', 'ed-clonesrc'); E.overlay.appendChild(m); }
    m.style.left = x + 'px'; m.style.top = y + 'px';
  } else if (m) m.remove();
}

// ------------------------------------------------------------ Markup (drawn on top, in the cropped frame)
const COLORS = ['#ffffff', '#111111', '#ff3b30', '#ff9500', '#ffcc00', '#34c759', '#0a84ff', '#bf5af2'];
function markupLayer() {
  const st = $('.ed-stage', E.el);
  let cv = $('canvas.ed-markup', st);
  if (!cv) { cv = h2('canvas', 'ed-markup'); st.insertBefore(cv, E.overlay); }
  return cv;
}
function drawMarkupItems(ctx, w, h, items) {
  const L = Math.max(w, h);
  for (const m of items) {
    ctx.save();
    ctx.strokeStyle = ctx.fillStyle = m.color; ctx.lineWidth = Math.max(1, m.width * L); ctx.lineCap = ctx.lineJoin = 'round';
    if (m.tool === 'highlight') { ctx.globalAlpha = 0.38; ctx.lineCap = 'butt'; ctx.lineWidth *= 2.5; }
    const P = m.pts.map(([x, y]) => [x * w, y * h]);
    if (m.tool === 'pen' || m.tool === 'highlight') {
      ctx.beginPath();
      if (P.length < 3) { P.forEach(([x, y], i) => i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)); if (P.length === 1) ctx.lineTo(P[0][0] + 0.1, P[0][1]); }
      else {   // smooth the line through the midpoints
        ctx.moveTo(P[0][0], P[0][1]);
        for (let i = 1; i < P.length - 1; i++) ctx.quadraticCurveTo(P[i][0], P[i][1], (P[i][0] + P[i + 1][0]) / 2, (P[i][1] + P[i + 1][1]) / 2);
        ctx.lineTo(P[P.length - 1][0], P[P.length - 1][1]);
      }
      ctx.stroke();
    } else if (m.tool === 'arrow' && P.length > 1) {
      const a = P[0], b = P[P.length - 1], ang = Math.atan2(b[1] - a[1], b[0] - a[0]), hl = Math.max(m.width * L * 4, 12);
      ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0] - Math.cos(ang) * hl * 0.6, b[1] - Math.sin(ang) * hl * 0.6); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(b[0], b[1]); ctx.lineTo(b[0] - Math.cos(ang - 0.45) * hl, b[1] - Math.sin(ang - 0.45) * hl); ctx.lineTo(b[0] - Math.cos(ang + 0.45) * hl, b[1] - Math.sin(ang + 0.45) * hl); ctx.closePath(); ctx.fill();
    } else if ((m.tool === 'rect' || m.tool === 'oval') && P.length > 1) {
      const a = P[0], b = P[P.length - 1];
      ctx.beginPath();
      if (m.tool === 'rect') ctx.rect(Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.abs(b[0] - a[0]), Math.abs(b[1] - a[1]));
      else ctx.ellipse((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, Math.abs(b[0] - a[0]) / 2, Math.abs(b[1] - a[1]) / 2, 0, 0, 7);
      ctx.stroke();
    } else if (m.tool === 'text' && m.text) {
      const fs = m.size * L;
      ctx.font = `600 ${fs}px -apple-system, "SF Pro Display", "Helvetica Neue", sans-serif`; ctx.textBaseline = 'top';
      ctx.lineWidth = fs * 0.12; ctx.strokeStyle = m.color === '#111111' ? 'rgba(255,255,255,.8)' : 'rgba(0,0,0,.55)';
      m.text.split('\n').forEach((ln, i) => { ctx.strokeText(ln, P[0][0], P[0][1] + i * fs * 1.2); ctx.fillText(ln, P[0][0], P[0][1] + i * fs * 1.2); });
    }
    ctx.restore();
  }
}
function afterDraw(v) {
  const items = E.recipe.markup, cv = markupLayer();
  const showsAll = E.tools[E.tool] && E.tools[E.tool].showsAll;
  if ((!items.length && !T.mDraft) || showsAll || E.compare) { cv.style.display = 'none'; return; }
  const dpr = devicePixelRatio || 1;
  cv.style.display = '';
  cv.style.left = v.x / dpr + 'px'; cv.style.top = v.y / dpr + 'px'; cv.style.width = v.w / dpr + 'px'; cv.style.height = v.h / dpr + 'px';
  const w = Math.max(1, Math.round(v.w)), h = Math.max(1, Math.round(v.h));
  if (cv.width !== w || cv.height !== h) { cv.width = w; cv.height = h; }
  const ctx = cv.getContext('2d'); ctx.clearRect(0, 0, w, h);
  drawMarkupItems(ctx, w, h, T.mDraft ? items.concat([T.mDraft]) : items);
}
function markupPanel(panel) {
  T.mTool = T.mTool || 'pen'; T.mColor = T.mColor || '#ff3b30'; T.mWidth = T.mWidth || 6;
  const tools = [['pen', 'Pen'], ['highlight', 'Highlighter'], ['arrow', 'Arrow'], ['rect', 'Box'], ['oval', 'Circle'], ['text', 'Text']];
  const row = h2('div', 'ed-chips');
  tools.forEach(([k, n]) => row.appendChild(ED.chip(n, T.mTool === k, () => { T.mTool = k; ED.setTool('markup'); })));
  panel.appendChild(row);
  panel.appendChild(h2('div', 'ed-label', 'Colour'));
  const sw = h2('div', 'ed-swatches');
  COLORS.forEach(c => { const b = h2('button', 'ed-swatch' + (T.mColor === c ? ' on' : '')); b.style.background = c; b.title = c; b.onclick = () => { T.mColor = c; ED.setTool('markup'); }; sw.appendChild(b); });
  panel.appendChild(sw);
  panel.appendChild(ED.slider(T.mTool === 'text' ? 'Text size' : 'Thickness', T.mWidth, { min: 1, max: 30, def: 6, center: 1 }, v => { T.mWidth = v; }));
  if (E.recipe.markup.length) {
    const r2 = h2('div', 'ed-row');
    const u = h2('button', 'ed-btn ghost', 'Remove last'); u.onclick = () => { E.recipe.markup.pop(); ED.commit(); ED.render(); ED.setTool('markup'); };
    const c = h2('button', 'ed-btn ghost', 'Clear all'); c.onclick = () => { E.recipe.markup = []; ED.commit(); ED.render(); ED.setTool('markup'); };
    r2.append(u, c); panel.appendChild(r2);
  }
  panel.appendChild(h2('div', 'ed-help', T.mTool === 'text' ? 'Click on the photo where the text should go.' : 'Draw on the photo. Markup is part of the saved photo; the original stays clean.'));
  stopBrush();
  const st = $('.ed-stage', E.el);
  const toCrop = ev => { const { v } = E.lastView, dpr = devicePixelRatio || 1, rc = st.getBoundingClientRect(); return [((ev.clientX - rc.left) * dpr - v.x) / v.w, ((ev.clientY - rc.top) * dpr - v.y) / v.h]; };
  const widthN = () => T.mWidth / 1000 * 1.6;
  let drawing = false;
  const down = async ev => {
    if (ev.button !== 0 || T.spaceDown) return;
    const p = toCrop(ev);
    if (p[0] < 0 || p[1] < 0 || p[0] > 1 || p[1] > 1) return;
    if (T.mTool === 'text') {
      const text = await ED.askText('Text', '');
      if (text) { E.recipe.markup.push({ tool: 'text', color: T.mColor, pts: [p.map(x => +x.toFixed(4))], text, size: T.mWidth / 1000 * 6 + 0.01, width: 0 }); ED.commit(); ED.render(); ED.setTool('markup'); }
      return;
    }
    drawing = true; st.setPointerCapture(ev.pointerId);
    T.mDraft = { tool: T.mTool, color: T.mColor, width: widthN(), pts: [p] }; ED.render();
  };
  const move = ev => {
    if (!drawing) return;
    const p = toCrop(ev);
    if (/pen|highlight/.test(T.mTool)) T.mDraft.pts.push(p); else T.mDraft.pts[1] = p;
    if (ev.shiftKey && T.mTool === 'highlight' && T.mDraft.pts.length > 1) T.mDraft.pts = [T.mDraft.pts[0], p];   // ⇧: straight line
    ED.render();
  };
  const up = () => {
    if (!drawing) return;
    drawing = false; const d = T.mDraft; T.mDraft = null;
    if (d.pts.length > 1 || /pen|highlight/.test(d.tool)) { d.pts = d.pts.map(([x, y]) => [+x.toFixed(4), +y.toFixed(4)]); E.recipe.markup.push(d); ED.commit(); ED.setTool('markup'); }
    ED.render();
  };
  st.addEventListener('pointerdown', down); st.addEventListener('pointermove', move); st.addEventListener('pointerup', up);
  st.classList.add('marking');
  T.markOff = () => { st.removeEventListener('pointerdown', down); st.removeEventListener('pointermove', move); st.removeEventListener('pointerup', up); st.classList.remove('marking'); };
}

// space held = pan, even while a brush is active
addEventListener('keydown', ev => { if (ev.code === 'Space' && E.open && !/INPUT|TEXTAREA/.test(document.activeElement.tagName)) T.spaceDown = true; }, true);
addEventListener('keyup', ev => { if (ev.code === 'Space') T.spaceDown = false; }, true);

// ------------------------------------------------------------ register
const leaveAll = () => { stopBrush(); clearStrokePreview(); if (T.markOff) { T.markOff(); T.markOff = null; } E.showMask = null; };
ED.registerTool({ id: 'select', order: 50, label: 'Selective', icon: ic('select'), title: 'Adjust just the subject, background, sky or a painted area',
  panel: selectivePanel, overlay: selectOverlay, leave: leaveAll, capturesStage: true, key: brushKeys });
ED.registerTool({ id: 'portrait', order: 60, label: 'Portrait', icon: ic('portrait'), title: 'Blur the background', panel: portraitPanel, leave: leaveAll, capturesStage: true, key: brushKeys });
ED.registerTool({ id: 'fix', order: 70, label: 'Fix', icon: ic('fix'), title: 'Erase objects, heal spots, clone, red eye', panel: fixPanel, overlay: fixOverlay, leave: leaveAll, capturesStage: true, key: brushKeys });
ED.registerTool({ id: 'markup', order: 90, label: 'Markup', icon: ic('markup'), title: 'Draw, add arrows and text', panel: markupPanel, leave: leaveAll, capturesStage: true });

Object.assign(E.hooks, {
  async opened() {
    T.vision = null; T.sky = null; T.masks = []; T.pmask = null; T.eraseCache = new Map(); T.selLayer = null; T.cloneSrc = null; T.mDraft = null; T.maskSize = null;
    E.layerParams = []; E.showMask = null;
    E.r.setMasks([], 4, 4); E.r.setPortraitMask(null);
    T.appliedOps = '[]';
    if (E.recipe.retouch.length) await rebuildBase();
    if (E.recipe.layers.length || (E.recipe.portrait && E.recipe.portrait.blur > 0)) await rebuildMasks();
    // find the subject in the background, so Selective, Portrait and the suggestions are instant
    setTimeout(() => { if (E.open) visionMasks().then(() => { if (E.open && E.tool === 'suggest') ED.setTool('suggest'); }); }, 400);
  },
  async retouchChanged() {
    const ids = JSON.stringify(E.recipe.retouch.map(o => o.id));
    if (ids !== T.appliedOps) await rebuildBase();
  },
  masksChanged() { rebuildMasks(); },
  applyRetouch: (canvas, scale) => applyRetouch(canvas, scale),
  exportMasks(rr) {
    const [w, h] = T.maskSize || maskSize();
    if (T.masks && T.masks.length) rr.setMasks(T.masks, w, h);
    if (T.pmask) rr.setPortraitMask(T.pmask, w, h);
  },
  drawMarkup: (ctx, w, h) => drawMarkupItems(ctx, w, h, E.recipe.markup),
  afterDraw,
  closed() { leaveAll(); const c = E.el && $('canvas.ed-markup', E.el); if (c) c.style.display = 'none'; },
  extraSuggestions() {
    const out = [], v = T.vision;
    if (v && !v.loading && (v.subject || v.person)) {
      out.push({ id: 'portrait', name: 'Portrait', desc: 'Blur the background', apply: r => { r.portrait = { ...(r.portrait || {}), blur: 45, mask: v.person ? 'person' : 'subject' }; } });
      out.push({ id: 'spotlight', name: 'Spotlight', desc: 'Brighten the subject, darken the rest', apply: r => {
        r.layers.push({ id: Date.now(), kind: 'subject', name: 'Subject', strokes: [], adj: { ...LADJ0, exposure: 10, clarity: 10 } });
        r.layers.push({ id: Date.now() + 1, kind: 'background', name: 'Background', strokes: [], adj: { ...LADJ0, exposure: -12, saturation: -10 } }); } });
    }
    try { skyMask(); } catch (e) { /* no sky */ }
    if (T.sky && T.sky.frac > 0.06) out.push({ id: 'sky', name: 'Sky', desc: 'Bluer, clearer sky', apply: r => {
      r.layers.push({ id: Date.now() + 2, kind: 'sky', name: 'Sky', strokes: [], adj: { ...LADJ0, dehaze: 25, saturation: 18, highlights: -25, temp: -8 } }); } });
    return out;
  },
});
ED.toolsState = T;
ED.brushKit = { startBrush, stopBrush, brushSizeSlider, brushKeys, thin, brushNorm, strokeMask };
})();
