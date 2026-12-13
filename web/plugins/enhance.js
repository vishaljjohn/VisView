/* Enhance (editor tool + viewer menu): Unblur faces (GFPGAN) and Save an enlarged copy (Real-ESRGAN), open-source
   Core ML models on this Mac, downloaded only when the user installs them. Unblur becomes an editor layer like an AI
   result, so it has a strength slider, undo and save. Server: plugins/enhance.py. */
'use strict';
// plugins load before the editor's scripts: start once the page has loaded
window.addEventListener('DOMContentLoaded', () => {
if (typeof ED === 'undefined') return;
const E = ED.E, h2 = ED.h2;
const X = { st: null, busy: false, res: null, kind: null, amount: 100, err: null, t: null };
const NAMES = { unblur: 'Unblur faces', colorize: 'Add colour' };
const has = f => !!(X.st && X.st.have && X.st.have[f]);
const ICON = '<svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor" aria-hidden="true"><circle cx="12" cy="10" r="4.2" fill="none" stroke="currentColor" stroke-width="2"/><path d="M5 20c1.2-3.6 3.8-5.2 7-5.2s5.8 1.6 7 5.2" fill="none" stroke="currentColor" stroke-width="2"/><path d="M19 2.5l.8 1.9 1.9.8-1.9.8-.8 1.9-.8-1.9-1.9-.8 1.9-.8z"/></svg>';

async function status() { X.st = await api('/api/enhance/status').catch(() => null); return X.st; }
const redraw = () => { if (E.open && E.tool === 'enhance') ED.setTool('enhance'); };

function dropPreview() {
  const n = E.recipe.retouch.length;
  E.recipe.retouch = E.recipe.retouch.filter(o => !(o.preview && NAMES[o.op]));
  if (n !== E.recipe.retouch.length) E.hooks.retouchChanged();
}
async function showPreview() {
  E.recipe.retouch = E.recipe.retouch.filter(o => !(o.preview && NAMES[o.op]));
  if (X.res) E.recipe.retouch.push({ type: 'ai', id: X.kind + '-' + Date.now(), url: X.res.url, mask_url: X.res.mask_url, amount: X.amount, op: X.kind, prompt: NAMES[X.kind], preview: true });
  await E.hooks.retouchChanged();
}
let pvT;
const previewSoon = () => { clearTimeout(pvT); pvT = setTimeout(showPreview, 120); };

async function run(kind) {
  if (X.busy) return;
  X.busy = kind; X.err = null; X.res = null; X.kind = kind; dropPreview(); redraw();
  try {
    const r = await post(kind === 'unblur' ? '/api/enhance/faces' : '/api/enhance/colorize', { file_id: E.srcId });
    if (r.error) X.err = r.error;
    else if (kind === 'unblur' && !r.faces) X.err = 'No faces were found in this photo.';
    else { X.res = r; X.amount = 100; await showPreview(); }
  } catch (e) { X.err = e.message || 'Something went wrong'; }
  X.busy = false; redraw();
}
function keep() {
  const op = E.recipe.retouch.find(o => o.preview && NAMES[o.op]);
  if (!op) return;
  delete op.preview; X.res = null; ED.commit(); redraw();
  toast('Kept. Save when you are done.');
}

async function enlarge(fileId, scale) {
  toast(`Making a ${scale}× bigger copy… this can take a minute.`);
  const r = await post('/api/enhance/upscale', { file_id: fileId, scale }).catch(e => ({ error: e.message }));
  if (r.error) { toast(r.error); return; }
  toast(`Saved a ${scale}× copy (${r.w}×${r.h}) in Edited Photos from App.`);
}

function installPanel(panel) {
  const st = X.st || {}, dl = st.download;
  panel.appendChild(h2('div', 'ed-help', '<b>Unblur faces</b>, <b>add colour</b> to black-and-white photos, <b>erase</b> things cleanly and save <b>bigger copies</b>. Open-source models (GFPGAN, DDColor, LaMa, Real-ESRGAN) that run on this Mac, nothing is uploaded.'));
  if (dl && dl.running) {
    panel.appendChild(h2('div', 'ed-progress', `<div class="ed-pbar"><i style="width:${Math.max(3, dl.pct || 0)}%"></i></div><div class="ed-help">Downloading… ${dl.pct || 0}%</div>`));
    clearTimeout(X.t); X.t = setTimeout(() => status().then(redraw), 1500);
    return;
  }
  if (dl && dl.error) panel.appendChild(h2('div', 'ed-help err', esc(dl.error)));
  const b = h2('button', 'ed-btn primary wide', `${st.installed === false && Object.values(st.have || {}).some(Boolean) ? 'Add the new Enhance tools' : 'Install Enhance'} (${st.size_mb || 820} MB)`);
  b.onclick = async () => {
    if (!await ED.confirmBox('Install Enhance?', `Downloads about ${st.size_mb || 820} MB once. It can be removed again from this panel.`, 'Install')) return;
    await post('/api/enhance/install', {}); await status(); redraw();
  };
  panel.appendChild(b);
}

function panel(p) {
  if (!X.st) { p.appendChild(h2('div', 'ed-help', 'Checking…')); status().then(redraw); return; }
  if (!X.st.installed) { installPanel(p); if (!has('faces')) return; }
  const section = (kind, label, help, done) => {
    p.appendChild(h2('div', 'ed-label', label));
    p.appendChild(h2('div', 'ed-help', help));
    const go = h2('button', 'ed-btn primary wide', X.busy === kind ? 'Working…' : X.res && X.kind === kind ? 'Try again' : label);
    go.disabled = !!X.busy; go.onclick = () => run(kind); p.appendChild(go);
    if (X.err && X.kind === kind) p.appendChild(h2('div', 'ed-help err', esc(X.err)));
    if (X.res && X.kind === kind) {
      p.appendChild(h2('div', 'ed-help', done + ' Hold <b>Compare</b> (or \\) to see before.'));
      p.appendChild(ED.slider('Strength', X.amount, { min: 0, max: 100, def: 100, center: 0 }, v => { X.amount = v; previewSoon(); }));
      const k = h2('button', 'ed-btn primary wide', 'Keep this'); k.onclick = keep; p.appendChild(k);
    }
  };
  section('unblur', 'Unblur faces', 'Sharpens and cleans up blurry faces (old, small or shaky photos). Only the faces change.',
    X.res && X.res.faces ? `${X.res.faces} face${X.res.faces > 1 ? 's' : ''} unblurred.` : '');
  if (has('colorize')) section('colorize', 'Add colour', 'Colours a black-and-white or faded photo. The detail stays exactly as it was; only colour is added.', 'Colour added.');
  if (has('erase')) p.appendChild(h2('div', 'ed-help', '<b>Erase</b> (in Fix) now uses LaMa on this Mac, so bigger things disappear cleanly.'));
  p.appendChild(h2('div', 'ed-label', 'Bigger copy'));
  const W = E.W || 0, H = E.H || 0, long = Math.max(W, H);
  p.appendChild(h2('div', 'ed-help', 'Saves an enlarged copy of the original photo (adds real detail, not just bigger pixels) in <i>Edited Photos from App</i>. Best for small or old photos.'));
  const row = h2('div', 'ed-row');
  [2, 4].forEach(s => {
    const b = h2('button', 'ed-btn', `${s}× bigger`);
    b.disabled = !long || long * s > 8192; b.title = b.disabled ? 'This photo is already big enough' : '';
    b.onclick = () => enlarge(E.srcId, s);
    row.appendChild(b);
  });
  p.appendChild(row);
  const rm = h2('button', 'ed-btn ghost', `Remove Enhance (frees ${(X.st.total_mb || 820) - (X.st.size_mb || 0)} MB)`);
  rm.onclick = async () => { if (!await ED.confirmBox('Remove Enhance?', 'Deletes the downloaded models. Photos and edits are kept.', 'Remove')) return; await post('/api/enhance/remove', {}); await status(); redraw(); };
  p.appendChild(rm);
}

// Fix › Erase asks this first: LaMa fill of the hole (white in mask) for a crop canvas; null = use the built-in fill
ED.smartFill = async (canvas, mask, w, h) => {
  if (!has('erase')) return null;
  const m = document.createElement('canvas'); m.width = w; m.height = h;
  const mx = m.getContext('2d'), md = mx.createImageData(w, h);
  for (let i = 0; i < w * h; i++) { const v = mask[i] ? 255 : 0; md.data[i * 4] = md.data[i * 4 + 1] = md.data[i * 4 + 2] = v; md.data[i * 4 + 3] = 255; }
  mx.putImageData(md, 0, 0);
  const r = await post('/api/enhance/erase', { image: canvas.toDataURL('image/png'), mask: m.toDataURL('image/png') });
  if (!r || !r.image) return null;
  const img = new Image(); img.src = r.image; await img.decode();
  return img;
};

ED.registerTool({ id: 'enhance', order: 75, label: 'Enhance', title: 'Unblur faces, add colour, make a bigger copy', icon: ICON, panel,
  leave(next) { if (next !== 'enhance') { dropPreview(); X.res = null; } } });

const prevOpened = E.hooks.opened;
E.hooks.opened = async function () {
  X.res = null; X.err = null; X.busy = false;
  status().then(st => { if (st && has('erase')) post('/api/enhance/warm', {}).catch(() => {}); });   // LaMa ready before the first Erase stroke
  if (prevOpened) return prevOpened.apply(this, arguments);
};

if (typeof VIEWER_MENU !== 'undefined') {
  VIEWER_MENU.push(file => {
    if (!file || file.kind !== 'photo' || !has('upscale')) return [];
    const long = Math.max(file.width || 0, file.height || 0);
    if (!long || long * 2 > 8192) return [];
    return [['Save a bigger copy (2×)', () => enlarge(file.id, 2)]].concat(long * 4 <= 8192 ? [['Save a bigger copy (4×)', () => enlarge(file.id, 4)]] : []);
  });
  status();
}
});
