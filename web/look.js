/* Look & feel: theme (System / Light / Dark), accent colour, photo size in grids (⌘+ / ⌘− / pinch), map heat layer.
   Loaded before app.js so the theme is set before anything draws (no flash). */
'use strict';

// ------------------------------------------------------------ theme + accent
const LOOK = {
  theme: localStorage.getItem('fg.theme') || 'system',
  accent: localStorage.getItem('fg.accent') || 'blue',
  zoom: +(localStorage.getItem('fg.gridZoom') || 1),
};
const ACCENTS = [['blue', '#0b57d0'], ['green', '#146c2e'], ['purple', '#6750a4'], ['teal', '#006a6a'], ['orange', '#b3460c'], ['pink', '#b0255f']];
const ZOOMS = [0.45, 0.6, 0.75, 1, 1.3, 1.7, 2.2];
function applyLook() {
  const r = document.documentElement;
  if (LOOK.theme === 'system') r.removeAttribute('data-theme'); else r.dataset.theme = LOOK.theme;
  if (LOOK.accent === 'blue') r.removeAttribute('data-accent'); else r.dataset.accent = LOOK.accent;
}
applyLook();

// The browser engine keeps these per address (port), so they're also kept app-wide by the viewer (plugins/settings.py):
// a new port, library or install gets them back. This address's own values win.
function savePref(k, v) {
  if (v == null) localStorage.removeItem(k); else localStorage.setItem(k, v);
  fetch('/api/ui-prefs', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ [k]: v == null ? null : String(v) }) }).catch(() => {});
}
fetch('/api/ui-prefs').then(r => r.json()).then(p => {
  let changed = false;
  for (const [k, v] of Object.entries(p || {})) if (localStorage.getItem(k) == null) { localStorage.setItem(k, v); changed = true; }
  if (!changed) return;
  LOOK.theme = localStorage.getItem('fg.theme') || 'system'; LOOK.accent = localStorage.getItem('fg.accent') || 'blue';
  LOOK.zoom = +(localStorage.getItem('fg.gridZoom') || 1); applyLook();
}).catch(() => {});

// ------------------------------------------------------------ photo size in every grid
function gridZoomF() { return LOOK.zoom; }
function setGridZoom(z, hud = true) {
  LOOK.zoom = Math.max(ZOOMS[0], Math.min(ZOOMS[ZOOMS.length - 1], z));
  savePref('fg.gridZoom', LOOK.zoom);
  if (typeof S !== 'undefined') S.grids.forEach(g => { const mid = g.el.getBoundingClientRect(); g.layout(); void mid; });
  if (hud) zoomHud();
  const r = document.querySelector('#apZoom'); if (r) r.value = ZOOMS.indexOf(nearestZoom(LOOK.zoom));
}
function nearestZoom(z) { return ZOOMS.reduce((a, b) => Math.abs(b - z) < Math.abs(a - z) ? b : a); }
/** step through the sizes: +1 bigger photos, -1 smaller, 0 back to normal. Returns false when a photo is open (the caller zooms the page instead). */
function gridZoom(dir) {
  const viewer = document.querySelector('#viewer');
  if ((viewer && !viewer.hidden) || (typeof ED !== 'undefined' && ED.isOpen())) return false;
  if (!dir) { setGridZoom(1); return true; }
  const i = ZOOMS.indexOf(nearestZoom(LOOK.zoom));
  setGridZoom(ZOOMS[Math.max(0, Math.min(ZOOMS.length - 1, i + dir))]);
  return true;
}
let hudT;
function zoomHud() {
  let el = document.querySelector('.zoom-hud');
  if (!el) { el = document.createElement('div'); el.className = 'zoom-hud'; document.body.appendChild(el); }
  const i = ZOOMS.indexOf(nearestZoom(LOOK.zoom));
  el.textContent = ['Tiny', 'Smaller', 'Small', 'Normal', 'Large', 'Larger', 'Huge'][i] + ' photos';
  el.style.opacity = 1; clearTimeout(hudT); hudT = setTimeout(() => { el.style.opacity = 0; }, 900);
}
// keyboard (in a browser; the Mac app's View menu calls gridZoom directly)
addEventListener('keydown', e => {
  if (!(e.metaKey || e.ctrlKey) || e.altKey) return;
  const d = e.key === '=' || e.key === '+' ? 1 : e.key === '-' ? -1 : e.key === '0' ? 0 : null;
  if (d === null || !S.grids.length) return;   // elsewhere the browser's own zoom keeps working
  if (gridZoom(d)) e.preventDefault();
});
// pinch on the trackpad: Chrome sends ctrl+wheel, Safari/WebKit sends gesture events
let pinchAcc = 0, pinchT;
addEventListener('wheel', e => {
  if (!e.ctrlKey) return;
  const viewer = document.querySelector('#viewer'); if ((viewer && !viewer.hidden) || (typeof ED !== 'undefined' && ED.isOpen())) return;
  e.preventDefault();
  pinchAcc -= e.deltaY; clearTimeout(pinchT); pinchT = setTimeout(() => { pinchAcc = 0; }, 250);
  if (Math.abs(pinchAcc) > 40) { gridZoom(pinchAcc > 0 ? 1 : -1); pinchAcc = 0; }
}, { passive: false });
let gStart = 1, gDone = 0;
addEventListener('gesturestart', e => { gStart = e.scale; gDone = 0; e.preventDefault(); });
addEventListener('gesturechange', e => {
  const viewer = document.querySelector('#viewer'); if ((viewer && !viewer.hidden) || (typeof ED !== 'undefined' && ED.isOpen())) return;
  e.preventDefault();
  const steps = Math.round(Math.log(e.scale / gStart) / Math.log(1.35));
  if (steps !== gDone) { gridZoom(steps > gDone ? 1 : -1); gDone = steps; }
});

// ------------------------------------------------------------ Appearance dialog (⚙ › Appearance…)
/** the Appearance controls, in a dialog (⚙ › Appearance…) or on the Settings tab */
function appearanceHTML() {
  const seg = (k, cur, opts) => `<div class="seg" data-k="${k}" style="margin:0">${opts.map(([v, l]) => `<button class="${v === cur ? 'on' : ''}" data-v="${v}">${l}</button>`).join('')}</div>`;
  return `<div class="ap-row"><b>Theme</b>${seg('theme', LOOK.theme, [['system', 'Match the system'], ['light', 'Light'], ['dark', 'Dark']])}</div>
    <div class="ap-row"><b>Accent colour</b><div class="ap-swatches">${ACCENTS.map(([k, c]) => `<span class="ap-sw${k === LOOK.accent ? ' on' : ''}" data-a="${k}" title="${k}" style="background:${c}"></span>`).join('')}</div></div>
    <div class="ap-row"><b>Photo size</b><input class="ap-range" id="apZoom" type="range" min="0" max="${ZOOMS.length - 1}" step="1" value="${ZOOMS.indexOf(nearestZoom(LOOK.zoom))}">
      <div class="ap-hint"><span>More photos</span><span>Tip: ⌘+ / ⌘− or pinch on the trackpad</span><span>Bigger photos</span></div></div>
    <div class="ap-row"><b>Bursts</b><label class="ap-chk"><input type="checkbox" id="apStack" ${localStorage.fgNoStack ? '' : 'checked'}> Stack similar shots taken within a few seconds (Photos shows the best one with a ❐ count)</label></div>`;
}
function bindAppearance(root) {
  $('#apStack', root).onchange = e => { savePref('fgNoStack', e.target.checked ? null : '1'); if (location.hash.startsWith('#/photos') || location.hash === '') route(); };
  $('.seg', root).onclick = e => {
    const b = e.target.closest('button'); if (!b) return;
    LOOK.theme = b.dataset.v; savePref('fg.theme', LOOK.theme); applyLook();
    $$('.seg[data-k="theme"] button', root).forEach(x => x.classList.toggle('on', x === b));
  };
  $('.ap-swatches', root).onclick = e => {
    const s = e.target.closest('.ap-sw'); if (!s) return;
    LOOK.accent = s.dataset.a; savePref('fg.accent', LOOK.accent); applyLook();
    $$('.ap-sw', root).forEach(x => x.classList.toggle('on', x === s));
  };
  $('#apZoom', root).oninput = e => setGridZoom(ZOOMS[+e.target.value], false);
}
function openAppearance() {
  modal(`<h3>Appearance</h3>${appearanceHTML()}<div class="actions"><button class="btn filled" data-x>Done</button></div>`, (card, close) => {
    $('[data-x]', card).onclick = close;
    bindAppearance(card);
  });
}

// ------------------------------------------------------------ Places map: Dots / Heat
function onPlacesMap(map, L, points) {
  if (!points.length) return;
  const dots = []; map.eachLayer(l => { if (l instanceof L.CircleMarker) dots.push(l); });
  const Heat = L.Layer.extend({
    onAdd(m) {
      this.c = L.DomUtil.create('canvas', 'leaflet-zoom-hide'); this.c.style.pointerEvents = 'none';
      m.getPanes().overlayPane.appendChild(this.c);
      m.on('moveend zoomend resize', this.draw, this); this.draw();
    },
    onRemove(m) { this.c.remove(); m.off('moveend zoomend resize', this.draw, this); },
    draw() {
      const m = this._map, sz = m.getSize(), c = this.c, dpr = devicePixelRatio || 1;
      L.DomUtil.setPosition(c, m.containerPointToLayerPoint([0, 0]));
      c.width = sz.x * dpr; c.height = sz.y * dpr; c.style.width = sz.x + 'px'; c.style.height = sz.y + 'px';
      // 1) density in alpha  2) colour it through a blue→yellow→red ramp
      const g = c.getContext('2d', { willReadFrequently: true }); g.scale(dpr, dpr);
      const r = Math.max(14, Math.min(46, 10 + m.getZoom() * 3)), max = Math.max(...points.map(p => p.n));
      points.forEach(p => {
        const pt = m.latLngToContainerPoint([p.lat, p.lon]);
        if (pt.x < -r || pt.y < -r || pt.x > sz.x + r || pt.y > sz.y + r) return;
        const a = Math.min(1, 0.18 + 0.82 * Math.sqrt(p.n / max));
        const gr = g.createRadialGradient(pt.x, pt.y, 0, pt.x, pt.y, r);
        gr.addColorStop(0, `rgba(0,0,0,${a})`); gr.addColorStop(1, 'rgba(0,0,0,0)');
        g.fillStyle = gr; g.fillRect(pt.x - r, pt.y - r, r * 2, r * 2);
      });
      const img = g.getImageData(0, 0, c.width, c.height), d = img.data;
      for (let i = 3; i < d.length; i += 4) {
        const v = d[i] / 255; if (!v) continue;
        const [R, G, B] = v < 0.35 ? [40, 110 + v * 300, 255] : v < 0.7 ? [255 * (v - 0.35) / 0.35, 230, 120 * (0.7 - v) / 0.35] : [255, 230 * (1 - v) / 0.3, 0];
        d[i - 3] = R; d[i - 2] = G; d[i - 1] = B; d[i] = Math.min(230, 70 + v * 200);
      }
      g.putImageData(img, 0, 0);
    },
  });
  const heat = new Heat();
  const box = document.createElement('div'); box.className = 'map-mode';
  box.innerHTML = '<button data-m="dots" class="on">Dots</button><button data-m="heat">Heat</button>';
  map.getContainer().appendChild(box);
  L.DomEvent.disableClickPropagation(box);
  const set = mode => {
    localStorage.setItem('fg.mapMode', mode);
    $$('button', box).forEach(b => b.classList.toggle('on', b.dataset.m === mode));
    const pe = v => dots.forEach(l => { const el = l.getElement && l.getElement(); if (el) el.style.pointerEvents = v; });   // hidden dots must not catch clicks or tooltips
    if (mode === 'heat') { dots.forEach(l => l.setStyle({ opacity: 0, fillOpacity: 0 })); pe('none'); heat.addTo(map); }
    else { map.removeLayer(heat); dots.forEach(l => l.setStyle({ opacity: 1, fillOpacity: .45 })); pe(''); }
  };
  box.onclick = e => { const b = e.target.closest('button'); if (b) set(b.dataset.m); };
  if (localStorage.getItem('fg.mapMode') === 'heat') set('heat');
}
