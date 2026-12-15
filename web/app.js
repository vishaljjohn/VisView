/* VisView — Google Photos–style browser for a folder of photos on this computer. No build step, no dependencies. */
'use strict';

// ------------------------------------------------------------------ helpers
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmtN = n => (n || 0).toLocaleString();
const qs = o => Object.entries(o).filter(([, v]) => v !== undefined && v !== null && v !== '').map(([k, v]) => encodeURIComponent(k) + '=' + encodeURIComponent(v)).join('&');
// MP4 / MOV play directly; other video formats play the app's copy (/playable/<id>.mp4, 404 until it exists)
const nativeVideo = it => /\.(mp4|m4v|mov)$/i.test(it.path || '');
const videoSrc = it => nativeVideo(it) ? '/original/' + it.id : `/playable/${it.id}.mp4`;
const nItems = (n, w = 'item') => fmtN(n) + ' ' + w + (n === 1 ? '' : 's');
const thingName = l => l === 'documents' ? 'Documents' : l.replace(/_/g, ' ').replace(/^./, c => c.toUpperCase());
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
const thumbURL = it => `/thumb/${it.id}?v=${it.v || 0}`;
const faceURL = id => `/facethumb/${id}?v=2`;   // bump v when stored face thumbnails are remade (they are cached for good)
const view = () => $('#view');
const AVATAR = 'data:image/svg+xml;utf8,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect width="100" height="100" fill="#c4c7c5"/><circle cx="50" cy="40" r="18" fill="#fff"/><path d="M18 92c4-20 18-30 32-30s28 10 32 30z" fill="#fff"/></svg>');
const avatar = p => p && p.cover_face ? faceURL(p.cover_face) : AVATAR;

function h(tag, cls, html) { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; }

let loading = 0, loadT;
function busy(d) {
  loading = Math.max(0, loading + d);
  const b = $('#loadbar'); clearTimeout(loadT);
  if (loading) loadT = setTimeout(() => { b.className = 'on'; }, 250);
  else if (b.className === 'on') { b.className = 'done'; loadT = setTimeout(() => b.className = '', 800); }
}
async function api(url) {
  busy(1);
  let r;
  try { r = await fetch(url); } finally { busy(-1); }
  const j = await r.json().catch(() => ({ error: 'Bad response' }));
  if (!r.ok || (j && j.error)) throw new Error(j.error || r.statusText);
  return j;
}
async function post(url, body) {
  const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
  const j = await r.json().catch(() => ({ error: 'Bad response' }));
  if (!r.ok || j.error) { toast(j.error || 'Something went wrong'); throw new Error(j.error); }
  return j;
}

let toastT;
function toast(msg, action, fn) {
  const t = $('#toast');
  t.innerHTML = `<span>${esc(msg)}</span>` + (action ? `<button>${esc(action)}</button>` : '');
  t.hidden = false;
  if (action) $('button', t).onclick = () => { t.hidden = true; fn(); };
  clearTimeout(toastT); toastT = setTimeout(() => t.hidden = true, action ? 8000 : 3500);
}

function dateOf(ts) { return ts ? new Date(ts * 1000) : null; }
const thisYear = new Date().getFullYear();
function fmtDay(ts) {
  const d = dateOf(ts); if (!d) return 'No date';
  return d.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric', year: d.getFullYear() === thisYear ? undefined : 'numeric' });
}
function fmtMonth(ts) { const d = dateOf(ts); return d ? d.toLocaleDateString(undefined, { month: 'long', year: 'numeric' }) : 'No date'; }
function fmtFull(ts) { const d = dateOf(ts); return d ? d.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' }) : 'Unknown date'; }
function fmtTime(ts) { const d = dateOf(ts); return d ? d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' }) : ''; }
function fmtDur(s) { s = Math.round(s || 0); const m = Math.floor(s / 60); return m >= 60 ? `${Math.floor(m / 60)}:${String(m % 60).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}` : `${m}:${String(s % 60).padStart(2, '0')}`; }
function fmtBytes(b) { if (!b) return ''; const u = ['B', 'KB', 'MB', 'GB']; let i = 0; while (b >= 1024 && i < 3) { b /= 1024; i++; } return b.toFixed(i > 1 ? 1 : 0) + ' ' + u[i]; }
function dayKey(it) { const d = dateOf(it.taken); return d ? `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}` : 'nodate'; }
function monthKey(it) { const d = dateOf(it.taken); return d ? `${d.getFullYear()}-${d.getMonth()}` : 'nodate'; }

// ------------------------------------------------------------------ shared state
/** extension points for feature files: PAGES['name'] = async (q, seg) => {} for #/name; VIEWER_MENU / SEL_ACTIONS: functions returning menu items */
const PAGES = {}, VIEWER_MENU = [], SEL_ACTIONS = [], INFO_ROWS = [], ALBUM_MENU = [];   // ALBUM_MENU: fn(album) -> [[label, fn]]   // INFO_ROWS: plugins add to the viewer's Info panel: fn(file, box)
const S = { people: null, grids: [], stats: null, route: '', restoreScroll: null, selection: null };

async function getPeople(force) {
  if (!S.people || force) S.people = (await api('/api/people?all=1')).people;
  return S.people;
}
function peopleChanged() { S.people = null; refreshStats(); }

// ------------------------------------------------------------------ modal / menu
function modal(html, onMount) {
  const m = $('#modal'), card = $('.modal-card', m);
  card.innerHTML = html; m.hidden = false;
  const close = () => { m.hidden = true; card.innerHTML = ''; m.onclick = null; };
  m.onclick = e => { if (e.target === m) close(); };
  m._close = close;
  if (onMount) onMount(card, close);
  const inp = $('input', card); if (inp) setTimeout(() => inp.focus(), 30);
  return close;
}
function confirmDialog(title, text, ok = 'OK', danger) {
  return new Promise(res => {
    modal(`<h3>${esc(title)}</h3><div class="muted">${text}</div><div class="actions"><button class="btn" data-a="0">Cancel</button><button class="btn ${danger ? 'danger' : 'filled'}" data-a="1">${esc(ok)}</button></div>`,
      (card, close) => $$('[data-a]', card).forEach(b => b.onclick = () => { close(); res(b.dataset.a === '1'); }));
  });
}
function promptDialog(title, value = '', placeholder = '', ok = 'Done') {
  return new Promise(res => {
    modal(`<h3>${esc(title)}</h3><input type="text" value="${esc(value)}" placeholder="${esc(placeholder)}"><div class="actions"><button class="btn" data-a="0">Cancel</button><button class="btn filled" data-a="1">${esc(ok)}</button></div>`,
      (card, close) => {
        const inp = $('input', card);
        const done = v => { close(); res(v); };
        $$('[data-a]', card).forEach(b => b.onclick = () => done(b.dataset.a === '1' ? inp.value.trim() : null));
        inp.onkeydown = e => { if (e.key === 'Enter') done(inp.value.trim()); };
      });
  });
}
/** Choose a person (or type a new name). Resolves {id, label} | {name} | null. */
function pickPerson(title, exclude) {
  return new Promise(async res => {
    const ps = (await getPeople()).filter(p => !p.hidden && p.id !== exclude);
    modal(`<h3>${esc(title)}</h3><input type="search" placeholder="Search or type a new name"><div class="pgrid small" id="pp"></div>
           <div class="actions"><button class="btn" data-a="0">Cancel</button></div>`, (card, close) => {
      const inp = $('input', card), grid = $('#pp', card);
      const done = v => { close(); res(v); };
      $('[data-a]', card).onclick = () => done(null);
      const draw = () => {
        const t = inp.value.trim().toLowerCase();
        const list = ps.filter(p => !t || p.label.toLowerCase().includes(t)).slice(0, 120);
        grid.innerHTML = (t && !ps.some(p => p.name && p.name.toLowerCase() === t) ? `<div class="ptile" data-new="1" style="display:flex;align-items:center;justify-content:center;font-size:36px;background:var(--chip)">+<div class="nm">New: ${esc(inp.value.trim())}</div></div>` : '') +
          list.map(p => `<div class="ptile" data-id="${p.id}"><img loading="lazy" src="${avatar(p)}"><div class="nm ${p.name ? '' : 'sugg'}">${esc(p.name || p.label)}</div></div>`).join('');
      };
      grid.onclick = e => {
        const t = e.target.closest('.ptile'); if (!t) return;
        if (t.dataset.new) return done({ name: inp.value.trim() });
        const p = ps.find(x => x.id === +t.dataset.id); done({ id: p.id, label: p.label });
      };
      inp.oninput = draw;
      inp.onkeydown = e => {
        if (e.key !== 'Enter') return;
        const t = inp.value.trim().toLowerCase();   // exact name, else the first real person, else a new name
        const f = (t && $$('.ptile[data-id]', grid).find(x => { const p = ps.find(y => y.id === +x.dataset.id); return p && (p.name || '').toLowerCase() === t; })) || $('.ptile[data-id]', grid) || $('.ptile', grid);
        if (f) f.click();
      };
      draw();
    });
  });
}

function showMenu(anchor, items) {
  const m = $('#menu');
  m.innerHTML = items.map((it, i) => it === '-' ? '<hr>' : `<div data-i="${i}">${esc(it[0])}</div>`).join('');
  m.hidden = false;
  const r = anchor.getBoundingClientRect();
  m.style.top = Math.min(r.bottom + 4, innerHeight - m.offsetHeight - 8) + 'px';
  m.style.left = Math.max(8, Math.min(r.right - m.offsetWidth, innerWidth - m.offsetWidth - 8)) + 'px';
  const off = e => { if (!m.contains(e.target)) { m.hidden = true; document.removeEventListener('click', off, true); } };
  m.onclick = e => { const d = e.target.closest('[data-i]'); if (!d) return; m.hidden = true; document.removeEventListener('click', off, true); items[+d.dataset.i][1](); };
  setTimeout(() => document.addEventListener('click', off, true), 0);
}

/** the same menu at the mouse pointer (right-click) */
function showMenuAt(x, y, items) {
  showMenu({ getBoundingClientRect: () => ({ bottom: y - 4, right: x + (innerWidth - x > 260 ? 240 : 0), top: y, left: x }) }, items);
}

// ------------------------------------------------------------------ selection bar
function setSelection(count, actions, onClear) {
  const bar = $('#selbar');
  if (!count) { bar.hidden = true; S.selection = null; return; }
  S.selection = { onClear };
  bar.hidden = false;
  $('#selCount').textContent = `${count} selected`;
  const box = $('#selActions'); box.innerHTML = '';
  actions.forEach(a => { const b = h('button', 'btn' + (a.primary ? ' filled' : ''), esc(a.label)); b.onclick = a.fn; box.appendChild(b); });
}
$('#selClose').onclick = () => { if (S.selection) S.selection.onClear(); };

// ------------------------------------------------------------------ justified, virtualized photo grid
class Grid {
  /** query: params for /api/photos.  opts: {empty, selActions(ids)->[{label,fn}], noMonths, onLoad} */
  constructor(host, query, opts = {}) {
    if (!host.isConnected) { this.dead = true; this.items = []; this.sel = new Set(); this.nodes = new Map(); this.el = h('div'); return; }   // its page was already replaced
    this.q = query; this.opts = opts; this.items = []; this.total = null; this.loading = false;
    this.sel = new Set(); this.last = null; this.nodes = new Map(); this.E = []; this.dayRange = {};
    this.el = h('div', 'jgrid'); host.appendChild(this.el);
    this.onScroll = () => { if (!this.raf) this.raf = requestAnimationFrame(() => { this.raf = 0; this.render(); this.maybeMore(); }); };
    this.playSoon = debounce(() => this.playVisible(), 150);
    this.onResize = debounce(() => this.layout(), 120);
    this.relayout = debounce(() => this.layout(), 250);
    addEventListener('scroll', this.onScroll, { passive: true });
    addEventListener('resize', this.onResize);
    this.el.addEventListener('click', e => this.click(e));
    this.el.addEventListener('contextmenu', e => this.context(e));
    this.el.addEventListener('mouseover', e => {
      const t = e.target.closest('.t'); clearTimeout(this.hoverT);
      if (!t) return;
      this.hoverT = setTimeout(() => { const it = this.items[+t.dataset.i]; if (it && it.kind === 'photo') prefetchPreview(it); }, 180);
    });
    S.grids.push(this);
    this.load();
  }
  destroy() { this.dead = true; this.stopPreviews(); removeEventListener('scroll', this.onScroll); removeEventListener('resize', this.onResize); }
  /** Videos on screen play silently in their tiles, like Google Photos: the few nearest the middle of the screen. */
  playVisible() {
    if (this.dead) return;
    const on = autoplayOn() && $('#viewer').hidden && !document.hidden;
    const mid = innerHeight / 2, pick = [];
    if (on) for (const el of this.nodes.values()) {
      if (el.dataset.i == null) continue;
      const it = this.items[+el.dataset.i];
      if (!it || it.kind !== 'video' || it.noplay) continue;
      const r = el.getBoundingClientRect();
      const vis = Math.min(r.bottom, innerHeight) - Math.max(r.top, 0);
      if (vis < r.height * 0.6) continue;
      pick.push([Math.abs((r.top + r.bottom) / 2 - mid), el, it]);
    }
    pick.sort((a, b) => a[0] - b[0]);
    const keep = new Set(pick.slice(0, 4).map(p => p[1]));
    for (const el of this.el.querySelectorAll('.t video.tv')) if (!keep.has(el.parentNode)) { el.pause(); el.removeAttribute('src'); el.load(); el.remove(); }
    for (const [, el, it] of pick.slice(0, 4)) {
      if ($('video.tv', el)) continue;
      const v = document.createElement('video');
      Object.assign(v, { muted: true, loop: true, playsInline: true, preload: 'auto', className: 'tv', src: videoSrc(it) });
      v.defaultMuted = true; v.setAttribute('muted', '');
      v.onplaying = () => v.classList.add('on');
      v.onerror = () => { it.noplay = true; v.remove(); };   // formats the browser cannot play keep their still picture
      el.insertBefore(v, el.querySelector('.ck'));
      v.play().catch(() => { });
    }
  }
  stopPreviews() { for (const v of this.el.querySelectorAll('video.tv')) { v.pause(); v.removeAttribute('src'); v.load(); v.remove(); } }
  get hasMore() { return this.total === null || this.items.length < this.total; }
  load() {
    if (this.loading) return this._loadP;   // callers that need the next page can await the one in flight
    if (!this.hasMore || this.dead) return Promise.resolve();
    return (this._loadP = this._load());
  }
  async _load() {
    this.loading = true;
    try {
      const r = await api('/api/photos?' + qs({ ...this.q, offset: this.items.length, limit: this.items.length ? 1000 : 300 }));
      if (this.dead) return;
      this.items.push(...r.items); this.total = r.total;
    } catch (e) { toast(e.message); this.total = this.items.length; }
    this.loading = false;
    this.layout();
    if (this.opts.onLoad) this.opts.onLoad(this);
    if (S.restoreScroll != null) { scrollTo(0, S.restoreScroll); S.restoreScroll = null; }
    this.maybeMore();
  }
  maybeMore() { if (this.hasMore && !this.loading && this.el.getBoundingClientRect().bottom - innerHeight < 3000) this.load(); }
  aspect(it) {
    if (it.ar) return it.ar;
    const a = it.width && it.height ? it.width / it.height : (it.kind === 'video' ? 16 / 9 : 4 / 3);
    return Math.max(0.45, Math.min(2.8, a));
  }
  layout() {
    if (this.dead) return;
    const W = this.el.clientWidth; if (!W) return;
    const target = (W < 600 ? 110 : W < 1000 ? 170 : W < 1600 ? 220 : 260) * (window.gridZoomF ? gridZoomF() : 1), gap = 4;
    const it = this.items, E = [];
    this.dayRange = {};
    it.forEach((x, i) => { const k = dayKey(x); const r = this.dayRange[k] || (this.dayRange[k] = { a: i, b: i, place: null }); r.b = i; if (!r.place && x.place) r.place = x.place; });
    let y = 0, i = 0;
    while (i < it.length) {
      const mk = monthKey(it[i]); let j = i; while (j < it.length && (this.opts.flat || monthKey(it[j]) === mk)) j++;   // flat: one block, rows never break by month
      if (!this.opts.noMonths && !this.opts.flat) { if (y > 0) y += 20; E.push({ k: 'm', y, h: 50, text: fmtMonth(it[i].taken) }); y += 50; }
      let row = [], ar = 0, prevDay = null;
      const flush = last => {
        if (!row.length) return;
        let rh = (W - gap * (row.length - 1)) / ar;
        if (last && rh > target * 1.3) rh = target;
        rh = Math.min(rh, target * 2);
        if (row.some(r => r.ds)) {
          let x = 0; const xs = row.map(r => { const v = x; x += r.ar * rh + gap; return v; });
          row.forEach((r, n) => {
            if (!r.ds) return;
            let end = W; for (let m = n + 1; m < row.length; m++) if (row[m].ds) { end = xs[m]; break; }
            const dk = dayKey(it[r.i]);
            E.push({ k: 'd', y, x: xs[n], w: end - xs[n] - gap, h: 32, dk, text: fmtDay(it[r.i].taken), place: this.dayRange[dk].place });
          });
          y += 34;
        }
        let x = 0;
        row.forEach(r => { const w = r.ar * rh; E.push({ k: 't', i: r.i, x, y, w, h: rh }); x += w + gap; });
        y += rh + gap; row = []; ar = 0;
      };
      for (let k = i; k < j; k++) {
        const d = dayKey(it[k]), a = this.aspect(it[k]);
        row.push({ i: k, ar: a, ds: !this.opts.flat && d !== prevDay }); prevDay = d; ar += a;
        if (ar * target + gap * (row.length - 1) >= W) flush(false);
      }
      flush(true);
      i = j;
    }
    const seen = new Set();
    E.forEach((e, n) => {
      let k = e.k === 't' ? 't' + it[e.i].id : e.k === 'm' ? 'm' + e.text : 'd' + e.dk;
      if (seen.has(k)) k += '#' + n;
      seen.add(k); e.key = k;
    });
    this.E = E;
    this.el.style.height = (y + (this.hasMore ? 400 : 0)) + 'px';
    // move tiles that are still wanted instead of rebuilding them; the rest are dropped by render()
    const byKey = new Map(E.map(e => [e.key, e]));
    for (const [k, el] of this.nodes) {
      const e = byKey.get(k);
      if (!e) { el.remove(); this.nodes.delete(k); continue; }
      if (e.k === 'd') { el.remove(); this.nodes.delete(k); continue; }   // header width/place may change: cheap to rebuild
      el.style.top = e.y + 'px';
      if (e.k === 't') { el.style.left = e.x + 'px'; el.style.width = e.w + 'px'; el.style.height = e.h + 'px'; el.dataset.i = e.i; }
    }
    if (!it.length && this.total === 0) this.el.innerHTML = `<div class="empty">${this.opts.empty || 'Nothing here yet'}</div>`, this.el.style.height = 'auto';
    else if ($('.empty', this.el)) $('.empty', this.el).remove();
    this.render();
  }
  render() {
    if (this.dead || !this.E.length) return;
    const top = this.el.getBoundingClientRect().top;
    const vt = -top - 1500, vb = -top + innerHeight + 1500;
    const want = new Set();
    const st = -top, sb = -top + innerHeight;
    // E is sorted by y: binary-search the first entry in range
    let lo = 0, hi = this.E.length;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (this.E[mid].y + (this.E[mid].h || 0) < vt) lo = mid + 1; else hi = mid; }
    const frag = document.createDocumentFragment();
    for (let n = Math.max(0, lo - 30); n < this.E.length; n++) {
      const e = this.E[n];
      if (e.y > vb) break;
      if (e.y + e.h < vt) continue;
      want.add(e.key);
      if (!this.nodes.has(e.key)) {
        // on-screen thumbnails are fetched first; the ones just outside the screen wait their turn
        const el = this.node(e, e.y + e.h >= st && e.y <= sb);
        frag.appendChild(el); this.nodes.set(e.key, el);
      }
    }
    if (frag.childNodes.length) this.el.appendChild(frag);
    for (const [k, el] of this.nodes) if (!want.has(k)) { const v = $('video.tv', el); if (v) { v.pause(); v.removeAttribute('src'); v.load(); } el.remove(); this.nodes.delete(k); }
    this.playSoon();
  }
  node(e, onScreen) {
    if (e.k === 'm') { const d = h('div', 'month-h', esc(e.text)); d.style.top = e.y + 'px'; return d; }
    if (e.k === 'd') {
      const room = e.w - e.text.length * 7.6 - 12;   // a place name only when a few letters of it fit (else "Ow" on a narrow day)
      const d = h('div', 'day-h', `<span class="dcheck" title="Select this day"></span><span class="dt">${esc(e.text)}</span>${e.place && room > 48 ? `<span class="pl">${esc(e.place)}</span>` : ''}`);
      if (e.place) d.title = e.text + ' · ' + e.place;
      Object.assign(d.style, { top: e.y + 'px', left: e.x + 'px', width: Math.max(60, e.w) + 'px' }); d.dataset.dk = e.dk; return d;
    }
    const it = this.items[e.i];
    const d = h('div', 't' + (this.sel.has(it.id) ? ' sel' : ''));
    Object.assign(d.style, { left: e.x + 'px', top: e.y + 'px', width: e.w + 'px', height: e.h + 'px' });
    d.dataset.i = e.i;
    const img = new Image(); img.decoding = 'async'; img.alt = '';
    if (!onScreen) { img.fetchPriority = 'low'; img.loading = 'lazy'; } else img.fetchPriority = 'high';
    img.src = thumbURL(it);
    if (!it.ar) img.onload = () => {
      // fix the layout if the stored size disagrees with the real (orientation-corrected) picture
      const a = img.naturalWidth / img.naturalHeight;
      if (Math.abs(a - this.aspect(it)) / a > 0.12) { it.ar = Math.max(0.45, Math.min(2.8, a)); this.relayout(); }
      else it.ar = this.aspect(it);
    };
    d.appendChild(img);
    d.appendChild(h('div', 'ck'));
    if (it.kind === 'video') d.appendChild(h('div', 'vb', `${it.duration ? fmtDur(it.duration) : ''} ▶`));
    else if (it.live) d.appendChild(h('div', 'lv', '◎'));
    if (it.edit_id) d.appendChild(h('div', 'edb', '✎'));
    if (it.stack > 1) {   // a burst: the best shot stands for the others; the badge shows them all
      const sb = h('a', 'stk', '❐ ' + it.stack); sb.title = `Best of ${it.stack} similar shots — click to see them all`;
      sb.href = '#/photos-of?' + qs({ after: Math.floor(it.stack_from), before: Math.ceil(it.stack_to) + 1, asc: 1, title: `${it.stack} similar shots` });
      sb.onclick = e => e.stopPropagation();
      d.appendChild(sb);
    }
    d.title = fmtFull(it.taken) + (it.place ? ' · ' + it.place : '');
    return d;
  }
  click(e) {
    const dc = e.target.closest('.dcheck');
    if (dc) { const r = this.dayRange[dc.parentNode.dataset.dk]; const ids = this.items.slice(r.a, r.b + 1).map(x => x.id); const all = ids.every(x => this.sel.has(x)); ids.forEach(x => all ? this.sel.delete(x) : this.sel.add(x)); return this.selChanged(); }
    const t = e.target.closest('.t'); if (!t) return;
    const i = +t.dataset.i;
    if (e.target.classList.contains('ck') || this.sel.size || e.shiftKey || e.metaKey) {
      const id = this.items[i].id;
      if (e.shiftKey && this.last != null) { const [a, b] = [Math.min(this.last, i), Math.max(this.last, i)]; for (let k = a; k <= b; k++) this.sel.add(this.items[k].id); }
      else if (this.sel.has(id)) this.sel.delete(id); else this.sel.add(id);
      this.last = i; return this.selChanged();
    }
    openViewer(this, i);
  }
  clearSel() { this.sel.clear(); this.selChanged(); }
  selChanged() {
    for (const el of this.nodes.values()) if (el.dataset.i != null && this.items[+el.dataset.i]) el.classList.toggle('sel', this.sel.has(this.items[+el.dataset.i].id));
    this.el.classList.toggle('selecting', this.sel.size > 0);
    const ids = [...this.sel];
    setSelection(ids.length, this.actions(ids), () => this.clearSel());
  }
  /** what can be done to these photos: the selection bar's buttons, and the right-click menu */
  actions(ids) {
    return [
      ...(this.opts.selActions ? this.opts.selActions(ids, this) : []),
      ...(typeof hideAction === 'function' ? hideAction(ids, this) : []),
      { label: '+ Add to album', fn: () => addToAlbum(ids, () => this.clearSel()) },
      { label: '☆ Favorite', fn: async () => { await post('/api/favorite', { files: ids, on: true }); toast(`Added ${ids.length} to Favorites`); this.clearSel(); } },
      { label: 'Show in Finder', fn: () => { if (ids.length > 10) toast('Showing the first 10 in Finder'); post('/api/reveal', { ids: ids.slice(0, 10) }); } },
      { label: 'Export / Share…', fn: () => exportPhotos({ ids, paths: this.items.filter(x => this.sel.has(x.id)).map(x => x.path), title: 'Photos' }) },
      ...(typeof fileSelActions === 'function' ? fileSelActions(ids, this) : []),
      ...SEL_ACTIONS.flatMap(f => f(ids, this) || []),
    ];
  }
  /** right-click a photo: menu for it, or for the whole selection when it is part of it */
  context(e) {
    const t = e.target.closest('.t'); if (!t || !this.items[+t.dataset.i]) return;
    e.preventDefault();
    const i = +t.dataset.i, id = this.items[i].id;
    if (!this.sel.has(id)) { this.sel.clear(); this.sel.add(id); this.last = i; this.selChanged(); }
    const ids = [...this.sel];
    showMenuAt(e.clientX, e.clientY, [
      ...(ids.length === 1 ? [['Open', () => { this.clearSel(); openViewer(this, i); }], '-'] : []),
      ...this.actions(ids).map(a => [a.label.replace(/^[^\w(]+\s*/u, '') + (ids.length > 1 && /^(🔒 )?Hide$|Delete|Favorite/.test(a.label) ? ` (${ids.length})` : ''), a.fn]),
    ]);
  }
  removeIds(ids) {
    const s = new Set(ids);
    this.items = this.items.filter(x => !s.has(x.id)); this.total -= ids.length; this.sel.clear(); this.selChanged(); this.layout();
  }
}

const prefetched = new Set();
function previewURL(it) { return '/preview/' + it.id + '?v=' + (it.v || 0); }
function prefetchPreview(it) {
  const u = previewURL(it);
  if (prefetched.has(u)) return;
  prefetched.add(u); if (prefetched.size > 400) prefetched.delete(prefetched.values().next().value);
  const im = new Image(); im.fetchPriority = 'low'; im.src = u;
}

function destroyGrids() { S.grids.forEach(g => g.destroy()); S.grids = []; setSelection(0); }

// ------------------------------------------------------------------ viewer
function autoplayOn() { return localStorage.autoplay ? localStorage.autoplay === '1' : !matchMedia('(prefers-reduced-motion: reduce)').matches; }
document.addEventListener('visibilitychange', () => S.grids.forEach(g => document.hidden ? g.stopPreviews() : g.playVisible()));
const V = { grid: null, idx: 0, file: null, panel: null, pick: null, drawing: false, dirty: false, token: 0 };

function openViewer(grid, idx) {
  V.grid = grid; V.idx = idx; V.pick = null; V.drawing = false;
  $('#viewer').hidden = false; document.body.style.overflow = 'hidden';
  S.grids.forEach(g => g.stopPreviews());
  if (inApp()) window.webkit.messageHandlers.app.postMessage('viewer:1');   // the app's Back button then closes the photo
  showItem();
}
async function openFile(fid) {
  let f = await api('/api/file/' + fid);
  if (f.live_photo) f = await api('/api/file/' + f.live_photo);
  openViewer({ items: [f], load() {} }, 0);
}
function closeViewer() {
  if (slideT) slideshow(false);
  $('#viewer').hidden = true; document.body.style.overflow = '';
  const vid = $('.v-media video'); if (vid) vid.pause();
  $('.v-media').innerHTML = ''; V.token++; V.liveOn = false;
  if (inApp()) window.webkit.messageHandlers.app.postMessage('viewer:0');
  setTimeout(() => S.grids.forEach(g => g.playVisible()), 300);
  if (V.dirty) { V.dirty = false; S.restoreScroll = scrollY; route(); }   // anything changed in the viewer: refresh the page behind it
}
async function step(d) {
  const n = V.idx + d;
  if (n < 0) return;
  if (n >= V.grid.items.length) {
    if (!V.grid.hasMore || V.stepping) return;
    V.stepping = true;
    try { await V.grid.load(); } finally { V.stepping = false; }
    if (n >= V.grid.items.length || $('#viewer').hidden) return;
  }
  V.idx = n; V.pick = null; V.drawing = false; showItem();
}
function sizeMain() {
  const el = $('.v-media .main'), it = V.grid && V.grid.items[V.idx]; if (!el || !it) return;
  const stage = $('.v-stage');
  const W = stage.clientWidth - 40, H = stage.clientHeight;
  let w = it.width, hh = it.height;
  if (it.ar) { hh = hh || 1000; w = hh * it.ar; }
  if (!w || !hh) { if (el.naturalWidth) { w = el.naturalWidth; hh = el.naturalHeight; } else return; }
  const s = Math.min(W / w, H / hh, Math.max(1, 1200 / Math.max(w, hh)));
  el.style.width = Math.round(w * s) + 'px'; el.style.height = Math.round(hh * s) + 'px';
}
addEventListener('resize', debounce(sizeMain, 60));

async function showItem() {
  const it = V.grid.items[V.idx]; if (!it) return;
  const token = ++V.token;
  V.file = null; $('#vFav').textContent = '☆'; $('#vFav').classList.remove('on'); renderPanel();   // never act on the previous photo while this one loads
  const media = $('.v-media'); media.innerHTML = ''; zoomBar(1, false);
  $$('.livebtn').forEach(b => b.remove()); V.playLive = null;
  const frame = h('div', 'frame'); media.appendChild(frame);
  $('.v-prev').style.visibility = V.idx > 0 ? '' : 'hidden';
  $('.v-next').style.visibility = V.idx < V.grid.items.length - 1 || V.grid.hasMore ? '' : 'hidden';
  if (it.kind === 'video') {
    const v = document.createElement('video');
    Object.assign(v, { controls: true, autoplay: true, playsInline: true, poster: thumbURL(it), className: 'main' });
    v.onloadedmetadata = () => { if (!it.width) { it.width = v.videoWidth; it.height = v.videoHeight; sizeMain(); } };
    // AVI, WMV, 3GP, VOB, WebM …: play a copy made by the app (plugins/videoprev.py); the original is never changed.
    // An MP4/MOV the browser can't decode gets the same treatment after its first error.
    let note = null, tried = false;
    const say = html => { note?.remove(); note = html ? h('div', 'vnote', `<span>${html}</span>`) : null; if (note) frame.appendChild(note); };
    const still = msg => {
      const img = new Image(); img.className = 'main'; img.src = '/preview/' + it.id + '?v=' + (it.v || 0);
      v.remove(); frame.prepend(img); img.onload = sizeMain; say(msg);
    };
    const playable = force => fetch(`/api/playable/${it.id}${force ? '?force=1' : ''}`).then(r => r.json()).then(d => {
      if (token !== V.token) return;
      if (d.state === 'ready' || d.state === 'native') { say(''); v.src = d.url; v.play().catch(() => { }); }
      else if (d.state === 'converting') { say('Making a playable copy of this video… (the original isn\'t changed)'); setTimeout(() => playable(force), 1500); }
      else if (d.state === 'need_addon') still(`This video format needs the free video add-on (ffmpeg). <a href="#/settings?s=health" style="color:#a8c7fa">Install it in Settings › Health</a> · <a href="/original/${it.id}" target="_blank" style="color:#a8c7fa">Open original</a>`);
      else still(`This video couldn't be converted. <a href="/original/${it.id}" target="_blank" style="color:#a8c7fa">Open original</a>`);
    }).catch(() => { });
    v.onerror = () => {
      if (token !== V.token) return;
      if (!tried) { tried = true; v.removeAttribute('src'); playable(true); return; }
      still(`This video can't play here. <a href="/original/${it.id}" target="_blank" style="color:#a8c7fa">Open original</a>`);
    };
    frame.appendChild(v);
    if (nativeVideo(it)) v.src = '/original/' + it.id; else { tried = true; playable(false); }
  } else {
    const img = new Image(); img.className = 'main'; img.draggable = false; img.src = thumbURL(it);
    frame.appendChild(img);
    const full = new Image();
    full.fetchPriority = 'high';
    full.src = previewURL(it);
    prefetched.add(previewURL(it));
    (full.decode ? full.decode() : new Promise(r => full.onload = r)).then(() => { if (token === V.token) img.src = full.src; }).catch(() => { });
    img.onload = () => { if (!it.width) sizeMain(); };
  }
  sizeMain();
  // preload neighbours
  setTimeout(() => { if (token === V.token) [1, -1, 2].forEach(d => { const n = V.grid.items[V.idx + d]; if (n && n.kind !== 'video') prefetchPreview(n); }); }, 150);
  $('#vOrig').href = '/original/' + it.id;
  if (V.idx >= V.grid.items.length - 6 && V.grid.hasMore) V.grid.load();
  let file;
  try { file = await api('/api/file/' + it.id); } catch (e) { if (token === V.token) toast("Couldn't load this photo's details"); return; }
  if (token !== V.token) return;
  V.file = file;
  if (V.file.live && it.kind === 'photo') setupLive(frame, V.file.live);
  drawBoxes(); renderPanel(); $('#vFav').textContent = V.file.fav ? '★' : '☆'; $('#vFav').classList.toggle('on', V.file.fav);
  $('#vEditPhoto').hidden = V.file.kind !== 'photo';
  $('#vEdited').hidden = !V.file.edit;
}
function setupLive(frame, vid) {
  const mv = document.createElement('video');
  Object.assign(mv, { muted: true, loop: true, playsInline: true, preload: 'auto', src: '/original/' + vid, className: 'motion' });
  frame.appendChild(mv);
  const btn = h('button', 'livebtn', '◎ LIVE'); btn.title = 'Live playback on/off (L): hover to preview';
  $('.v-stage').appendChild(btn);
  const play = () => { mv.currentTime = 0; mv.classList.add('on'); btn.classList.add('on'); mv.play().catch(() => stop()); };
  const stop = () => { mv.classList.remove('on'); btn.classList.remove('on'); mv.pause(); };
  btn.onmouseenter = play; btn.onmouseleave = () => { if (!V.liveOn) stop(); };
  const toggle = () => { V.liveOn = !V.liveOn; V.liveOn ? play() : stop(); };   // stays on across Live Photos until the viewer closes
  btn.onclick = toggle;
  V.playLive = toggle;
  if (V.liveOn) play();
}
async function reloadFile() {
  if (!V.file) return;
  const id = V.file.id, f = await api('/api/file/' + id);
  if (!V.file || V.file.id !== id) return;
  V.file = f; drawBoxes(); renderPanel();
}

function photoFaces() { return V.file && V.file.kind === 'photo' ? V.file.faces : []; }
function drawBoxes() {
  const frame = $('.v-media .frame'); if (!frame) return;
  $$('.fbox', frame).forEach(b => b.remove());
  const cur = V.pick && V.pick.face;
  photoFaces().forEach(f => {
    const b = h('div', 'fbox' + (f.person_id ? '' : ' unknown') + (cur && cur.id === f.id ? ' cur hl' : ''), `<span>${esc(f.label || 'Add name')}</span>`);
    Object.assign(b.style, { left: f.x * 100 + '%', top: f.y * 100 + '%', width: f.w * 100 + '%', height: f.h * 100 + '%' });
    b.dataset.face = f.id;
    b.onclick = e => { e.stopPropagation(); V.panel = V.panel || 'edit'; V.pick = { face: f }; drawBoxes(); renderPanel(); };
    frame.appendChild(b);
  });
}
function highlight(fid, on) { const b = $(`.fbox[data-face="${fid}"]`); if (b) b.classList.toggle('hl', on); }

function renderPanel() {
  const p = $('.v-panel');
  p.hidden = !V.panel;
  $('#viewer').style.setProperty('--panelw', V.panel ? 'var(--vpw-push)' : '0px');   // panel width: app.css (narrower in small windows)
  $('.v-media').classList.toggle('editing', V.panel === 'edit' || !!V.pick);
  $('#vInfo').classList.toggle('on', V.panel === 'info'); $('#vEdit').classList.toggle('on', V.panel === 'edit');
  sizeMain();
  p.onclick = null;
  if (!V.panel) return;
  if (!V.file) { p.innerHTML = ''; return; }
  if (V.pick) return renderPick(p);
  if (V.panel === 'edit') return renderEdit(p);
  renderInfo(p);
}

function peopleTiles(f, editing) {
  const seen = new Set(), out = [];
  f.faces.forEach(x => {
    if (!editing && x.person_id && seen.has(x.person_id)) return;
    if (x.person_id) seen.add(x.person_id);
    out.push(x);
  });
  return out;
}

/** ✕ and ✎ on each face in Info / Edit faces: remove ("not this person", or "not a face" when unnamed) and
    rename / pick the right person */
function faceTools(x) {
  return `<button class="ft ft-rm" title="${x.person_id ? 'Not ' + esc(x.label) : 'Not a face'}">✕</button><button class="ft ft-ed" title="${x.person_id ? 'Rename, or pick the right person' : 'Name this face'}">✎</button>`;
}
async function faceToolClick(e, face) {
  const b = e.target.closest('.ft'); if (!b) return false;
  e.stopPropagation();
  if (b.classList.contains('ft-ed')) { V.pick = { face }; drawBoxes(); renderPanel(); return true; }
  if (face.person_id) {
    await post('/api/faces/remove', { faces: [face.id] });
    toast(`Not ${face.label}`, 'Undo', async () => { await post('/api/faces/move', { faces: [face.id], person: face.person_id }); peopleChanged(); reloadFile(); });
  } else {
    await post('/api/faces/ignore', { faces: [face.id] });
    toast('Face removed', 'Undo', async () => { await post('/api/faces/unignore', { faces: [face.id] }); reloadFile(); });
  }
  V.dirty = true; peopleChanged(); reloadFile();
  return true;
}

function renderInfo(p) {
  const f = V.file;
  const faces = peopleTiles(f, false);
  const dir = f.path.includes('/') ? f.path.slice(0, f.path.lastIndexOf('/')) : '';
  const name = f.path.split('/').pop();
  const mp = f.width && f.height ? (f.width * f.height / 1e6).toFixed(1) + 'MP' : '';
  const place = [f.place_name, f.locality !== f.place_name ? f.locality : null, f.region, f.country].filter(Boolean);
  p.innerHTML = `<div class="vp-head"><button class="icon-btn" data-close>✕</button><span>Info</span></div>
  <div class="vp-body">
    ${f.gp_desc ? `<div style="margin:4px 0 6px;font-size:15px">${esc(f.gp_desc)}</div>` : ''}
    <div data-inforows></div>
    <div class="vp-k">People<button class="icon-btn" data-edit title="Edit faces">✎</button></div>
    ${faces.length ? `<div class="vp-faces">${faces.map(x => `<div class="vp-face" data-face="${x.id}" data-p="${x.person_id || ''}">${faceTools(x)}<img src="${faceURL(x.id)}"><div>${esc(x.label || 'Add name')}</div></div>`).join('')}</div>`
      : `<div class="vp-det" style="margin:0"><span class="s">No faces found. <a href="#" data-add>Add a face</a></span></div>`}
    <div class="vp-k">Details</div>
    <div class="vp-det"><span class="ic">📅</span><div>${f.taken ? esc(fmtFull(f.taken)) : 'No date'}<button class="icon-btn vp-fix" data-fix="date" title="Edit date &amp; time">✎</button><div class="s">${f.taken ? esc(fmtTime(f.taken)) : ''}${f.taken_src === 'set' ? ' · Set by you · <a href="#" data-fix="undo-date">Undo</a>' : f.taken_src ? ' · from ' + esc(f.taken_src) : ''}</div></div></div>
    ${f.camera ? `<div class="vp-det"><span class="ic">📷</span><div>${esc(f.camera)}</div></div>` : ''}
    ${f.live_info ? `<div class="vp-det"><span class="ic">◎</span><div>Live Photo<div class="s">Motion: ${esc(f.live_info.name)} · ${fmtDur(f.live_info.duration)} · ${fmtBytes(f.live_info.size)} · <a href="#" data-live>Play</a></div></div></div>` : ''}
    <div class="vp-det"><span class="ic">${f.kind === 'video' ? '🎬' : '🖼'}</span><div style="word-break:break-all">${esc(name)}<div class="s">${[mp, f.width && f.height ? f.width + ' × ' + f.height : '', fmtBytes(f.size), f.duration ? fmtDur(f.duration) : ''].filter(Boolean).join('  ·  ')}</div></div></div>
    ${f.lat != null ? `<div class="vp-det"><span class="ic">⌖</span><div>${esc(place.join(', ') || 'Location')}<button class="icon-btn vp-fix" data-fix="loc" title="Edit location">✎</button><div class="s">${f.geo_src === 'set' ? 'Set by you · <a href="#" data-fix="undo-loc">Undo</a> · ' : ''}${f.geo_src === 'estimated' ? '<span title="This photo has no location of its own. It is borrowed from your photos taken around the same time. The file is not changed.">Estimated from photos taken nearby in time</span>' : `${f.lat.toFixed(4)}, ${f.lon.toFixed(4)}`} · <a href="https://maps.apple.com/?ll=${f.lat},${f.lon}&q=Photo" target="_blank">Map</a>${f.place_id ? ` · <a href="#/place?${qs({ place: f.place_id, title: place[0] || 'Place' })}" data-go>More from here</a>` : ''}</div></div></div>` : `<div class="vp-det"><span class="ic">⌖</span><div><a href="#" data-fix="loc">Add a location</a></div></div>`}
    <div class="vp-det"><span class="ic">📁</span><div style="word-break:break-all"><a href="#/folders?${qs({ path: dir })}" data-go>${esc(dir || 'Photos')}</a><div class="s"><a href="#" data-finder>Show in Finder</a></div></div></div>
    ${f.gp_people && f.gp_people.length ? `<div class="vp-det"><span class="ic">🏷</span><div>${f.gp_people.map(esc).join(', ')}<div class="s">Tagged in Google Photos</div></div></div>` : ''}
    ${f.labels && f.labels.length ? `<div class="vp-det"><span class="ic">◎</span><div><div class="chips">${f.labels.slice(0, 12).map(l => `<a class="chip" href="#/thing?${qs({ label: l })}" data-go>${esc(thingName(l))}</a>`).join('')}</div><div class="s">Things in this photo</div></div></div>` : ''}
    ${f.text ? `<div class="vp-det"><span class="ic">¶</span><div style="min-width:0"><div class="ocr">${esc(f.text)}</div><div class="s">Text in this photo · <a href="#" data-copytext>Copy</a></div></div></div>` : ''}
  </div>`;
  $('[data-close]', p).onclick = () => { V.panel = null; renderPanel(); };
  const rowsBox = $('[data-inforows]', p);
  INFO_ROWS.forEach(fn => { try { fn(f, rowsBox); } catch (e) { console.error(e); } });
  $('[data-edit]', p).onclick = () => { V.panel = 'edit'; renderPanel(); };
  const add = $('[data-add]', p); if (add) add.onclick = e => { e.preventDefault(); startDraw(); };
  $('[data-finder]', p).onclick = e => { e.preventDefault(); post('/api/reveal', { id: f.id }); };
  const lv = $('[data-live]', p); if (lv) lv.onclick = e => { e.preventDefault(); if (V.playLive) V.playLive(); };
  $$('[data-go]', p).forEach(a => a.addEventListener('click', () => closeViewer()));
  const ct = $('[data-copytext]', p); if (ct) ct.onclick = e => { e.preventDefault(); navigator.clipboard.writeText(f.text).then(() => toast('Text copied')); };
  $$('.vp-face', p).forEach(t => {
    t.onmouseenter = () => highlight(t.dataset.face, true); t.onmouseleave = () => highlight(t.dataset.face, false);
    t.onclick = async e => {
      if (await faceToolClick(e, f.faces.find(x => x.id === +t.dataset.face))) return;
      if (t.dataset.p) { closeViewer(); location.hash = '#/person/' + t.dataset.p; }
      else { V.panel = 'info'; V.pick = { face: f.faces.find(x => x.id === +t.dataset.face) }; drawBoxes(); renderPanel(); }
    };
  });
}

function renderEdit(p) {
  const f = V.file;
  // named people first, then "Person N" groups, then unassigned faces; time order inside each
  const rank = x => !x.person_id ? 2 : x.name ? 0 : 1;
  const faces = f.faces.slice().sort((a, b) => rank(a) - rank(b) || (rank(a) < 2 ? String(a.label).localeCompare(String(b.label), undefined, { numeric: true }) : 0) || (a.t || 0) - (b.t || 0) || a.x - b.x);
  p.innerHTML = `<div class="vp-head"><button class="icon-btn" data-back>←</button><span>Edit faces</span><div class="grow"></div><button class="btn" data-done>Done</button></div>
  <div class="vp-body">
    <div class="vp-sub">Click a face (or ✎) to rename it or pick the right person. ✕ removes it (“not this person”).</div>
    <div class="vp-faces">${faces.map(x => `<div class="vp-face" data-face="${x.id}">${faceTools(x)}<img src="${faceURL(x.id)}"><div>${esc(x.label || 'Add name')}${x.t > 0 ? `<br><span class="s">${fmtDur(x.t)}</span>` : ''}</div></div>`).join('')}
      ${f.kind === 'photo' ? `<div class="vp-face addf" data-add title="Draw a box around a face that was missed"><div class="plus">+</div><div>Add face</div></div>` : ''}
    </div>
  </div>`;
  $('[data-back]', p).onclick = () => { V.panel = 'info'; renderPanel(); };
  $('[data-done]', p).onclick = () => { V.panel = 'info'; renderPanel(); };
  const add = $('[data-add]', p); if (add) add.onclick = startDraw;
  $$('.vp-face[data-face]', p).forEach(t => {
    const face = f.faces.find(x => x.id === +t.dataset.face);
    t.onmouseenter = () => highlight(face.id, true); t.onmouseleave = () => highlight(face.id, false);
    t.onclick = async e => {
      if (await faceToolClick(e, face)) return;
      V.pick = { face }; drawBoxes(); renderPanel();
    };
  });
}

async function renderPick(p) {
  const pk = V.pick, face = pk.face;
  p.innerHTML = `<div class="vp-head"><button class="icon-btn" data-back>←</button><span>${face ? 'Who is this?' : 'Name this face'}</span></div>
  <div class="vp-body">
    <div style="display:flex;gap:14px;align-items:center;margin:2px 0 14px">${face ? `<img src="${faceURL(face.id)}" style="width:64px;height:64px;border-radius:12px;object-fit:cover">` : '<div style="width:64px;height:64px;border-radius:12px;border:2px dashed #a8c7fa"></div>'}
      <div>${face && face.label ? `Now: <b>${esc(face.label)}</b>` : '<span class="s">Not named yet</span>'}</div></div>
    <input class="vp-search" placeholder="Search or type a new name" autocomplete="off">
    <div id="pkLikely"></div>
    <div class="vp-sub">All people</div><div class="pick3" id="pkAll"></div>
    ${face ? `<div style="margin-top:20px;display:flex;gap:8px;flex-wrap:wrap">${face.person_id ? `<button class="btn" data-ren style="background:none;color:#a8c7fa;border-color:#444">Rename ${esc(face.label)}…</button>` : ''}${face.person_id ? `<button class="btn" data-cover style="background:none;color:#a8c7fa;border-color:#444">Use as ${esc(face.label)}'s cover</button>` : ''}${face.person_id ? `<button class="btn" data-rm style="background:none;color:#a8c7fa;border-color:#444">Not ${esc(face.label)}</button>` : ''}<button class="btn" data-ign style="background:none;color:#f2b8b5;border-color:#444">Not a face / ignore</button></div>` : ''}
  </div>`;
  const back = () => { V.pick = null; drawBoxes(); renderPanel(); };
  $('[data-back]', p).onclick = back;
  const inp = $('.vp-search', p); setTimeout(() => inp.focus(), 20);
  const assign = async person => {
    try {
      let label = person.label || person.name;
      if (face) {
        if (person.id) await post('/api/faces/move', { faces: [face.id], person: person.id });
        else await post('/api/person/new', { name: person.name, faces: [face.id] });
      } else {
        toast('Adding face…');
        await post('/api/face/add', { file: V.file.id, ...pk.box, ...(person.id ? { person: person.id } : { name: person.name }) });
      }
      toast(`Labeled as ${label}`);
      V.pick = null; V.dirty = true; peopleChanged(); reloadFile();
    } catch (e) { /* toast shown */ }
  };
  if (face) {
    const rn = $('[data-ren]', p); if (rn) rn.onclick = async () => {
      const name = await promptDialog(`Rename ${face.label}`, face.name || '', 'Name (used on every photo of this person)', 'Rename');
      if (name == null || !name.trim()) return;
      const r = await post('/api/person/rename', { id: face.person_id, name: name.trim() });
      toast(r.merged_into ? `Merged with the existing ${name.trim()}` : `Renamed to ${name.trim()}`);
      V.pick = null; V.dirty = true; peopleChanged(); reloadFile();
    };
    const cv = $('[data-cover]', p); if (cv) cv.onclick = async () => { await post('/api/person/cover', { id: face.person_id, face: face.id }); peopleChanged(); toast(`Cover photo of ${face.label} changed`); };
    const rm = $('[data-rm]', p); if (rm) rm.onclick = async () => { await post('/api/faces/remove', { faces: [face.id] }); V.pick = null; V.dirty = true; peopleChanged(); reloadFile(); };
    $('[data-ign]', p).onclick = async () => { await post('/api/faces/ignore', { faces: [face.id] }); toast('Face ignored'); V.pick = null; V.dirty = true; peopleChanged(); reloadFile(); };
  }
  const tile = (x, extra = '') => `<div class="pp ${face && x.id === face.person_id ? 'cur' : ''}" data-id="${x.id}"><img loading="lazy" src="${avatar(x)}">${extra}<div>${esc(x.name || x.label)}</div></div>`;
  const people = (await getPeople()).filter(x => !x.hidden);
  if (V.pick !== pk) return;
  let likely = [];
  if (face) { try { likely = (await api(`/api/face/${face.id}/suggest`)).items; } catch (e) { } }
  if (V.pick !== pk) return;
  const draw = () => {
    const t = inp.value.trim().toLowerCase();
    const L = $('#pkLikely', p);
    L.innerHTML = !t && likely.length ? `<div class="vp-sub">Most likely</div><div class="pick3">${likely.slice(0, 6).map(x => tile(x, `<span class="pct">${Math.round(Math.max(0, x.sim) * 100)}%</span>`)).join('')}</div>` : '';
    const list = people.filter(x => !t || x.label.toLowerCase().includes(t));
    const exact = t && people.some(x => x.name && x.name.toLowerCase() === t);
    $('#pkAll', p).innerHTML = `<div class="pp newp" data-new><div class="plus">+</div><div>${t && !exact ? 'New: ' + esc(inp.value.trim()) : 'New person'}</div></div>` + list.slice(0, 150).map(x => tile(x)).join('');
  };
  draw();
  inp.oninput = draw;
  inp.onkeydown = e => {
    if (e.key !== 'Enter') return;
    const t = inp.value.trim(), tl = t.toLowerCase();
    const exact = t && people.find(x => (x.name || '').toLowerCase() === tl || x.label.toLowerCase() === tl);
    if (exact) return assign(exact);
    const first = $('#pkAll .pp:not(.newp)', p);
    if (t && !people.some(x => x.label.toLowerCase().includes(tl))) assign({ name: t }); else if (first) first.click();
  };
  p.onclick = async e => {
    const t = e.target.closest('.pp'); if (!t || !p.contains(t)) return;
    if (t.hasAttribute('data-new')) {
      const name = inp.value.trim() || await promptDialog('New person', '', 'Name');
      if (name) assign({ name });
      return;
    }
    const x = people.find(y => y.id === +t.dataset.id) || likely.find(y => y.id === +t.dataset.id);
    if (x) assign(x);
  };
}

function startDraw() {
  if (!V.file || V.file.kind !== 'photo') return;
  V.drawing = true; V.panel = V.panel || 'edit';
  const frame = $('.v-media .frame'), img = $('.v-media .main');
  frame.classList.add('drawing');
  toast('Drag a box around the face');
  let start = null, box = null;
  const rel = e => { const r = img.getBoundingClientRect(); return { x: Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)), y: Math.max(0, Math.min(1, (e.clientY - r.top) / r.height)) }; };
  frame.onmousedown = e => { if (!V.drawing) return; e.preventDefault(); start = rel(e); box = h('div', 'drawbox'); frame.appendChild(box); };
  frame.onmousemove = null;
  addEventListener('mousemove', function mv(e) {
    if (!V.drawing && !start) { removeEventListener('mousemove', mv); return; }
    if (!start) return;
    const c = rel(e);
    Object.assign(box.style, { left: Math.min(start.x, c.x) * 100 + '%', top: Math.min(start.y, c.y) * 100 + '%', width: Math.abs(c.x - start.x) * 100 + '%', height: Math.abs(c.y - start.y) * 100 + '%' });
  });
  const up = e => {
    if (!start) { if (!V.drawing) removeEventListener('mouseup', up); return; }
    removeEventListener('mouseup', up);
    const c = rel(e), b = { x: Math.min(start.x, c.x), y: Math.min(start.y, c.y), w: Math.abs(c.x - start.x), h: Math.abs(c.y - start.y) };
    start = null; V.drawing = false; frame.classList.remove('drawing'); frame.onmousedown = null;
    if (b.w < 0.01 || b.h < 0.01) { box.remove(); return; }
    V.pick = { box: b }; renderPanel();
  };
  addEventListener('mouseup', up);
}

$('.v-media').addEventListener('dblclick', e => {
  const fr = e.target.closest('.frame'); if (!fr || V.drawing || !$('img.main', fr)) return;
  setZoom(fr.classList.contains('zoomed') ? 1 : 2.5, e);
});
$('.v-media').addEventListener('mousemove', e => { const fr = $('.v-media .frame.zoomed'); if (fr) zoomTo(fr, e); });
// Scrolling (or pinching) on a photo or video zooms toward the pointer and shows the zoom bar.
const zMedia = fr => fr && ($('img.main', fr) || $('video:not(.motion)', fr));
const zNow = () => { const fr = $('.v-media .frame.zoomed'); return fr ? parseFloat(fr.style.getPropertyValue('--z')) || 2.5 : 1; };
let zHideT = null;
function setZoom(z, e) {
  const fr = $('.v-media .frame'); if (!zMedia(fr)) return;
  z = Math.max(1, Math.min(8, z)); if (z < 1.03) z = 1;
  fr.style.setProperty('--z', z); fr.classList.toggle('zoomed', z > 1);
  if (e && e.clientX !== undefined && z > 1) zoomTo(fr, e);
  zoomBar(z, true);
}
function zoomBar(z, show) {
  const b = $('#vZoom'); $('#vZr').value = Math.round(z * 100); $('#vZpct').textContent = Math.round(z * 100) + '%';
  clearTimeout(zHideT);
  if (show) b.hidden = false;
  if (!show || z <= 1) zHideT = setTimeout(() => { if (!b.matches(':hover') && zNow() <= 1) b.hidden = true; }, show ? 2500 : 0);
}
$('.v-media').addEventListener('wheel', e => {
  if (V.drawing || !zMedia($('.v-media .frame')) || e.target.closest('.vnote')) return;
  e.preventDefault();
  const dy = e.deltaY * (e.deltaMode === 1 ? 16 : 1);
  setZoom(zNow() * Math.exp(-dy * (e.ctrlKey ? 0.01 : 0.002)), e);
}, { passive: false });
$('#vZr').oninput = e => setZoom(e.target.value / 100);
$('#vZin').onclick = () => setZoom(zNow() * 1.25);
$('#vZout').onclick = () => setZoom(zNow() / 1.25);
$('#vZfit').onclick = () => setZoom(1);
$('#vZoom').onmouseleave = () => zoomBar(zNow(), true);
function zoomTo(fr, e) {
  const r = zMedia(fr).getBoundingClientRect();
  // origin follows the pointer, so moving the mouse pans around the zoomed photo
  const x = (e.clientX - r.left) / r.width, y = (e.clientY - r.top) / r.height;
  fr.style.transformOrigin = `${Math.max(0, Math.min(1, x)) * 100}% ${Math.max(0, Math.min(1, y)) * 100}%`;
}
let slideT = null;
function slideshow(on) {
  clearInterval(slideT); slideT = null;
  $('#viewer').classList.toggle('slideshow', on);
  if (!on) return;
  V.panel = null; V.pick = null; renderPanel();
  toast('Slideshow: Esc to stop');
  slideT = setInterval(() => {
    if ($('#viewer').hidden) return slideshow(false);
    let n = V.idx + 1;
    while (n < V.grid.items.length && V.grid.items[n].kind === 'video') n++;
    if (n >= V.grid.items.length) { if (V.grid.hasMore) V.grid.load(); else return slideshow(false); }
    else { V.idx = n; showItem(); }
  }, 5000);
}
$('#vMore').onclick = e => { if (V.file) showMenu(e.currentTarget, viewerMenu()); };
$('#viewer').addEventListener('contextmenu', e => {
  if (!V.file || !e.target.closest('.v-media') || e.target.closest('.v-faces, .facebox, button, input')) return;
  e.preventDefault(); showMenuAt(e.clientX, e.clientY, viewerMenu());
});
function viewerMenu() {
  return [
    ['Slideshow', () => slideshow(true)],
    ['Zoom in / out (double-click or scroll)', () => setZoom(zNow() > 1 ? 1 : 2.5)],
    '-',
    ['Open original file', () => open('/original/' + V.file.id, '_blank')],
    ['Show in Finder', () => post('/api/reveal', { id: V.file.id })],
    ['Copy file path', () => { navigator.clipboard.writeText(V.file.path).then(() => toast('Path copied'), () => toast(V.file.path)); }],
    '-',
    ['Add to album…', () => addToAlbum([V.file.id])],
    ...(typeof viewerHideItem === 'function' ? viewerHideItem(V.file) : []),
    ...(V.file.kind === 'photo' ? [['Edit photo', () => $('#vEditPhoto').click()]] : []),
    ...editMenuItems(),
    ['Name faces', () => $('#vEdit').click()],
    ['Add a missed face', () => startDraw()],
    ...(typeof fileMenuItems === 'function' ? fileMenuItems() : []),
    ...(typeof macMenuItems === 'function' ? macMenuItems() : []),
    ...VIEWER_MENU.flatMap(f => f(V.file, V.grid.items[V.idx]) || []),
    ...(V.file.kind === 'photo' || V.file.kind === 'video' ? [['More like this', () => { const id = V.file.id; closeViewer(); location.hash = '#/like?' + qs({ id }); }]] : []),
    ...(V.file.place_id ? [['More from this place', () => { closeViewer(); location.hash = '#/place?' + qs({ place: V.file.place_id, title: V.file.locality || V.file.place_name || 'Place' }); }]] : []),
    ...(V.file.taken ? [['More from this day', () => { const d = dateOf(V.file.taken); closeViewer(); location.hash = '#/photos-of?' + qs({ year: d.getFullYear(), month: d.getMonth() + 1, day: d.getDate(), title: fmtFull(V.file.taken) }); }]] : []),
  ];
}
// ------------------------------------------------------------------ photo editing (web/editor.js)
$('#vEditPhoto').onclick = () => {
  if (!V.file || V.file.kind !== 'photo' || typeof ED === 'undefined') return;
  const vid = $('.v-media video'); if (vid) vid.pause();
  ED.open({ ...V.grid.items[V.idx], ...V.file });
};
function editMenuItems() {
  const e = V.file && V.file.edit, list = (V.file && V.file.edits) || [];
  const out = [];
  if (e) {
    out.push([e.mode === 'replace' ? 'Revert to original' : 'Remove this edited copy', () => revertEdit(e)]);
    if (e.mode === 'replace') out.push(['Show the original as well', async () => { await post('/api/edit/mode', { edit_id: e.id, mode: 'copy' }); toast('The original and this edited copy are both shown now'); editsChanged(true); }]);
    else out.push(['Use this instead of the original', async () => { await post('/api/edit/mode', { edit_id: e.id, mode: 'replace' }); toast('This edited version now stands in for the original'); editsChanged(true); }]);
    if (e.orig_id) out.push(['Go to the original photo', () => openFile(e.orig_id)]);
  } else if (list.length) {
    out.push(['Go to the edited version' + (list.length > 1 ? 's' : ''), () => { const f = list.find(x => x.file_id); if (f) openFile(f.file_id); else toast('The edited version is still being added'); }]);
  }
  return out;
}
async function revertEdit(e) {
  const rep = e.mode === 'replace';
  const ok = await confirmDialog(rep ? 'Revert to original?' : 'Remove this edited copy?', rep
    ? 'The original photo will be shown again. The edited file goes to Recently deleted (you can put it back from there).'
    : 'This edited copy goes to Recently deleted (you can put it back from there). The original isn\'t affected.', rep ? 'Revert' : 'Remove', true);
  if (!ok) return;
  const j = await post('/api/edit/revert', { edit_id: e.id });
  if (j.error) return toast(j.error);
  const undo = j.groups && j.groups.length ? async () => { await post('/api/deleted/restore', { groups: j.groups }); editsChanged(true); } : null;
  toast(rep ? 'Back to the original' : 'Edited copy moved to Recently deleted', undo ? 'Undo' : undefined, undo || undefined);
  closeViewer(); editsChanged(true);
  if (j.orig_id) setTimeout(() => openFile(j.orig_id), 200);
}
/** after saving or reverting: refresh what's on screen once the edited file is in the library */
async function editsChanged(now) {
  if (!now) {
    for (let i = 0; i < 90; i++) {   // wait for the quick scan of the edits folder (a few seconds)
      await new Promise(r => setTimeout(r, 1000));
      try { const st = await api('/api/status'); if (!st.running) break; } catch (e) { break; }
    }
  }
  if (!$('#viewer').hidden) { V.dirty = true; try { await reloadFile(); $('#vEdited').hidden = !V.file.edit; } catch (e) { } return; }
  S.restoreScroll = scrollY; route();
}
window.onEditSaved = async (j, url, mode) => {
  const viewing = !$('#viewer').hidden;
  const reveal = () => post('/api/reveal_path', { path: j.path });
  if (mode === 'copy') toast('Saved as a copy in “Edited Photos from App”. The original is unchanged.', 'Show in Finder', reveal);
  else {
    toast('Saved. The original file is kept: ⋮ › Revert to original brings it back.', 'Show in Finder', reveal);
    if (viewing) { const img = $('.v-media img.main'); if (img) img.src = url; $('#vEdited').hidden = false; }   // the result straight away
  }
  await editsChanged();
  // after "Save", the viewer moves to the edited version (it now stands in for the original)
  if (mode !== 'copy' && !$('#viewer').hidden && V.file && !V.file.edit) {
    try { const info = await api('/api/edit/' + V.file.id); const e = info.edits.find(x => x.id === j.edit_id); if (e && e.file_id) openFile(e.file_id); } catch (er) { }
  }
};

$('#vBack').onclick = closeViewer;
$('.v-prev').onclick = () => step(-1);
$('.v-next').onclick = () => step(1);
$('#vInfo').onclick = () => { V.pick = null; V.panel = V.panel === 'info' ? null : 'info'; drawBoxes(); renderPanel(); };
$('#vEdit').onclick = () => { V.pick = null; V.panel = V.panel === 'edit' ? 'info' : 'edit'; drawBoxes(); renderPanel(); };
$('#vFinder').onclick = () => V.file && post('/api/reveal', { id: V.file.id });
$('#vFav').onclick = async () => {
  if (!V.file) return;
  const on = !V.file.fav; await post('/api/favorite', { files: [V.file.id], on });
  V.file.fav = on; $('#vFav').textContent = on ? '★' : '☆'; $('#vFav').classList.toggle('on', on);
  toast(on ? 'Added to Favorites' : 'Removed from Favorites');
  if (S.route.startsWith('favorites')) V.dirty = true;
};

// ------------------------------------------------------------------ albums
async function addToAlbum(ids, after) {
  const { albums } = await api('/api/albums');
  modal(`<h3>Add to album</h3><div class="cards" style="grid-template-columns:repeat(auto-fill,minmax(120px,1fr))">
      <div class="card" data-new><div class="cv" style="display:flex;align-items:center;justify-content:center;font-size:44px">+</div><div class="t1">New album</div></div>
      ${albums.map(a => `<div class="card" data-a="${a.id}"><div class="cv">${a.cover ? `<img loading="lazy" src="/thumb/${a.cover}">` : ''}</div><div class="t1">${esc(a.name)}</div><div class="t2">${nItems(a.n)}</div></div>`).join('')}
    </div><div class="actions"><button class="btn" data-x>Cancel</button></div>`, (card, close) => {
    $('[data-x]', card).onclick = close;
    $('.cards', card).onclick = async e => {
      const c = e.target.closest('.card'); if (!c) return;
      if (c.hasAttribute('data-new')) {
        close();
        const name = await promptDialog('New album', '', 'Album name', 'Create');
        if (name == null) return;
        const r = await post('/api/album/new', { name, files: ids });
        toast(`Created “${name || 'Untitled album'}”`, 'Open', () => location.hash = '#/album/' + r.id);
      } else {
        close();
        const r = await post('/api/album/add', { id: +c.dataset.a, files: ids });
        toast(`Added ${r.added} to album`, 'Open', () => location.hash = '#/album/' + c.dataset.a);
      }
      if (after) after();
    };
  });
}

async function pageAlbums() {
  const v = view();
  v.innerHTML = title('Albums', '<button class="btn filled" id="newAlb">+ New album</button>') + '<div class="cards" id="ac"></div>';
  $('#newAlb', v).onclick = async () => {
    const name = await promptDialog('New album', '', 'Album name', 'Create'); if (name == null) return;
    const r = await post('/api/album/new', { name }); location.hash = '#/album/' + r.id;
  };
  const { albums } = await api('/api/albums');
  if (!v.isConnected) return;   // navigated away while loading
  $('#ac', v).innerHTML = albums.length ? albums.map(a => `<a class="card" style="color:inherit" href="#/album/${a.id}"><div class="cv">${a.cover ? `<img loading="lazy" src="/thumb/${a.cover}">` : '<div style="height:100%;display:flex;align-items:center;justify-content:center;font-size:48px;color:var(--muted)">▣</div>'}</div><div class="t1">${esc(a.name)}</div><div class="t2">${nItems(a.n)}${a.first ? ' · ' + esc(fmtMonth(a.first)) : ''}</div></a>`).join('')
    : '<div class="empty" style="grid-column:1/-1">No albums yet. Select photos anywhere (hover › tick) and choose “Add to album”.<br>Albums are kept in the app only; your files are not moved or copied.</div>';
}

async function pageAlbum(id) {
  const v = view();
  let a; try { a = await api('/api/album/' + id); } catch (e) { if (v.isConnected) v.innerHTML = '<div class="empty">This album no longer exists.<br><br><a class="btn" href="#/albums">Albums</a></div>'; return; }
  if (!v.isConnected) return;   // navigated away while loading
  v.innerHTML = `<div class="phead"><button class="icon-btn" onclick="location.hash='#/albums'" title="Back">←</button><span class="pname" id="aName" title="Rename">${esc(a.name)}</span><div class="grow"></div><button class="icon-btn" id="aMenu" title="More options">⋮</button></div>`;
  const rename = async () => { const n = await promptDialog('Rename album', a.name, 'Album name'); if (n == null) return; await post('/api/album/rename', { id: a.id, name: n }); route(); };
  $('#aName').onclick = rename;
  $('#aMenu').onclick = e => showMenu(e.currentTarget, [
    ['Rename album', rename],
    ['Export / Share album…', () => exportPhotos({ album: a.id, title: a.name })],
    ...ALBUM_MENU.flatMap(f => f(a) || []),
    ['Delete album', async () => {
      if (!await confirmDialog('Delete album?', `“${esc(a.name)}” will be removed. The photos themselves stay where they are.`, 'Delete', true)) return;
      await post('/api/album/delete', { id: a.id }); toast('Album deleted'); location.hash = '#/albums';
    }],
  ]);
  setupScrubber(new Grid(v, { album: a.id }, {
    empty: 'This album is empty. Select photos anywhere and choose “Add to album”.',
    selActions: (ids, g) => [
      { label: 'Remove from album', primary: true, fn: async () => { await post('/api/album/remove', { id: a.id, files: ids }); g.removeIds(ids); toast(`Removed ${ids.length} from album`); } },
      ...(ids.length === 1 ? [{ label: 'Set as album cover', fn: async () => { await post('/api/album/cover', { id: a.id, file: ids[0] }); g.clearSel(); toast('Album cover changed'); } }] : []),
    ],
  }), { album: a.id });
}

// ------------------------------------------------------------------ pages
const cnt = p => p.nphotos == null && p.nvideos == null ? nItems(p.nfiles, 'item') : [p.nphotos ? nItems(p.nphotos, 'photo') : '', p.nvideos ? nItems(p.nvideos, 'video') : ''].filter(Boolean).join(' · ') || nItems(p.nfiles, 'item');   // server counts when present
const ct = p => `<span class="ct">${cnt(p)}</span>`;
function title(t, right = '') { return `<div class="ptitle"><h1>${t}</h1><div class="grow"></div>${right}</div>`; }

async function pagePhotos() {
  const v = view();
  v.innerHTML = '<div class="memories" id="mem"></div>';
  const g = new Grid(v, localStorage.fgNoStack ? { noarchive: 1 } : { stack: 1, noarchive: 1 }, { empty: '<div id="welcome"><div class="wl-logo logo"></div><h2>Welcome to VisView</h2><p>Everything in this folder — photos and videos — will show up here, searchable by people, places, things and the text in them. It all runs on this Mac; your files are only read, never changed.</p><div class="wl-st muted">Checking the library…</div></div>' });
  welcomeStatus();
  setupScrubber(g, { noarchive: 1 });
  if (window.renderMemories) { renderMemories($('#mem')); return; }   // plugins/memories.js draws a richer row
  api('/api/memories').then(ms => {
    const box = $('#mem'); if (!box) return;
    if (!ms.length) { box.remove(); return; }
    box.innerHTML = ms.map(m => `<div class="memory" data-a="${m.t0}" data-b="${m.t1}" data-ago="${m.ago}"><img loading="lazy" src="/thumb/${m.cover}"><span>${m.ago} year${m.ago > 1 ? 's' : ''} ago<small>${nItems(m.n)}</small></span></div>`).join('');
    box.onclick = e => { const m = e.target.closest('.memory'); if (m) location.hash = '#/photos-of?' + qs({ after: Math.floor(m.dataset.a), before: Math.ceil(m.dataset.b) + 1, asc: 1, title: `${m.dataset.ago} year${m.dataset.ago > 1 ? 's' : ''} ago` }); };
  }).catch(() => {});
}

async function welcomeStatus(tries = 0) {
  const box = $('#welcome .wl-st');
  if (!box) { if (tries < 20 && location.hash.replace(/^#\/?/, '').split('?')[0] in { '': 1, photos: 1 }) setTimeout(() => welcomeStatus(tries + 1), 300); return; }
  let st; try { st = await api('/api/status'); } catch (e) { return; }
  if (!$('#welcome')) return;
  // (the photo count straight from the index: the stats are cached for a minute)
  const have = async () => { try { const r = await api('/api/photos?limit=1'); return r.total > 0; } catch (e) { return false; } };
  if (await have()) return route();
  if (st.running) {
    const pct = st.total ? Math.round(100 * st.done / st.total) : 0;
    box.innerHTML = `<b>${esc(st.phase || 'Scanning')}</b>${st.total ? ` · ${fmtN(st.done)} of ${fmtN(st.total)}` : ''}<div class="wl-bar"><i style="width:${pct}%"></i></div>Photos appear here as soon as they are analysed.`;
  } else if (!$('#wlScan')) {
    const info = await getInfo();
    box.innerHTML = `No photos found yet in <code>${esc(info.library || 'this folder')}</code>. <button class="btn filled" id="wlScan">Scan this folder</button><div class="small" style="margin-top:8px">${inApp() ? 'Not the right folder? <a href="#" id="wlChange">Choose another folder…</a>' : "Put this app's folder inside the folder that holds your photos; everything next to it (and below) is included."}</div>`;
    $('#wlScan').onclick = async () => { await startScan('all'); box.textContent = 'Starting…'; };
    if ($('#wlChange')) $('#wlChange').onclick = e => { e.preventDefault(); chooseFolder(); };
  }
  setTimeout(welcomeStatus, 3000);   // keep watching: a scan may start (or photos appear) at any moment
}

// Timeline scrubber (like Google Photos): years down the right edge, spaced by how many photos each has; a marker
// follows the scroll position; hovering shows the date and a small preview of that month's photos; dragging scrolls
// the photos along (month by month) and a click jumps there. The list is paged, so a jump reloads the grid from the end of that month.
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
async function setupScrubber(grid, base) {
  const sc = $('#scrubber');
  let months;
  try { months = (await api('/api/scrub?' + qs({ kind: base.kind, noarchive: base.noarchive, collection: base.collection, person: base.person, fav: base.fav, album: base.album, rating: base.rating }))).months.filter(m => m.y); } catch (e) { return; }
  if (grid.dead || months.length < 2) return;
  if (!document.body.classList.contains('has-scrubber')) { document.body.classList.add('has-scrubber'); grid.layout(); }   // re-lay out inside the narrower page
  sc.hidden = false;
  sc.innerHTML = '<div class="sc-track"></div><div class="sc-mark" hidden></div><div class="sc-hover"><span></span></div><div class="sc-pop"></div>';
  const track = $('.sc-track', sc), mark = $('.sc-mark', sc), hov = $('.sc-hover', sc), pop = $('.sc-pop', sc);
  // each month gets space by its count (square root plus a floor: busy months are bigger, quiet years stay easy to hit); positions 0..1 from the top
  const w = months.map(m => Math.sqrt(m.n) + 2), tot = w.reduce((a, b) => a + b, 0);
  let acc = 0;
  months.forEach((m, i) => { m.top = acc / tot; acc += w[i]; m.bot = acc / tot; });
  const H = () => track.clientHeight;
  const mid = m => (m.top + (m.bot - m.top) / 2) * H() + 'px';
  const drawYears = () => {
    for (const old of $$('.sc-y', track)) old.remove();
    let last = -99;
    months.forEach((m, i) => {
      if (i && m.y === months[i - 1].y) return;   // only the newest month of each year gets a label
      const y = m.top * H();
      if (y - last < 16) return;   // would overlap the label above
      track.appendChild(h('div', 'sc-y', String(m.y))).style.top = y + 'px'; last = y;
    });
  };
  drawYears();
  const monthAt = f => months.find(m => f < m.bot) || months[months.length - 1];
  const fracOf = e => Math.max(0, Math.min(0.9999, (e.clientY - track.getBoundingClientRect().top) / H()));
  const endOf = m => new Date(m.y, m.m, 1).getTime() / 1000;   // start of the next month = end of this one
  // where the list is now: the date of the top visible tile
  const follow = () => {
    if (!grid.el.isConnected) return;
    const r = grid.el.getBoundingClientRect(), x = r.left + Math.min(40, r.width / 2);
    const el = document.elementFromPoint(x, Math.max(r.top, $('header') ? $('header').getBoundingClientRect().bottom : 64) + 30);
    const t = el && el.closest('.t'), it = t && t.dataset.i != null ? grid.items[+t.dataset.i] : null;
    if (!it || !it.taken) return;
    const d = new Date(it.taken * 1000), m = months.find(x => x.y === d.getFullYear() && x.m === d.getMonth() + 1);
    if (m) { mark.style.top = mid(m); mark.hidden = false; }
  };
  let fT; const onScroll = () => { clearTimeout(fT); fT = setTimeout(follow, 60); };
  addEventListener('scroll', onScroll, { passive: true });
  addEventListener('resize', drawYears);
  setTimeout(follow, 400);
  // preview: the first photos of that month, fetched once and kept
  const cache = new Map();
  let shown = null, pT;
  const head = m => `<div class="sc-pt">${MONTHS[m.m - 1]} ${m.y} · ${nItems(m.n)}</div>`;
  const preview = m => {
    const key = m.y * 100 + m.m;
    if (shown === key) return;
    shown = key;
    const draw = items => {
      if (shown !== key) return;
      pop.innerHTML = head(m) + '<div class="sc-pg">' + items.map(it => {
        const a = it.width && it.height ? Math.max(0.5, Math.min(2.2, it.width / it.height)) : 1;
        return `<img src="${thumbURL(it)}" style="flex-grow:${a};width:${Math.round(40 * a)}px" alt="">`;
      }).join('') + '</div>';
    };
    if (cache.has(key)) return draw(cache.get(key));
    pop.innerHTML = head(m) + '<div class="sc-pg sc-wait"></div>';
    clearTimeout(pT);
    pT = setTimeout(() => {
      fetch('/api/photos?' + qs({ ...base, before: endOf(m), limit: 15 })).then(r => r.json())
        .then(d => { const from = new Date(m.y, m.m - 1, 1).getTime() / 1000, its = (d.items || []).filter(it => it.taken >= from); cache.set(key, its); draw(its); }).catch(() => { });
    }, 90);
  };
  const showAt = e => {
    const f = fracOf(e), m = monthAt(f), y = f * H();
    hov.style.top = y + 'px'; $('span', hov).textContent = `${MONTHS[m.m - 1]} ${m.y}`;
    pop.style.top = Math.max(-14, Math.min(H() - 220, y - 100)) + 'px';
    sc.classList.add('hovering'); preview(m);
    return m;
  };
  const jump = m => {
    const host = grid.el.parentNode; grid.destroy(); grid.el.remove();
    const g2 = new Grid(host, { ...base, before: endOf(m) }, grid.opts);
    for (const b of $$('.backnew', host)) b.remove();
    if (m !== months[0]) {
      const back = h('div', 'row backnew', `<button class="btn tonal">↑ Back to newest</button>`); back.style.margin = '6px 0 10px';
      $('button', back).onclick = () => route();
      host.insertBefore(back, g2.el);
    }
    scrollTo(0, 0); grid = g2;
    mark.style.top = mid(m); mark.hidden = false;
  };
  // dragging scrolls the photos along with the pointer: each new month under it reloads the grid there (at most every
  // 150 ms, the last one always lands); letting go stays where it is
  let drag = false, at = null, want = null, lastJ = 0, jT;
  const quiet = () => { sc.classList.remove('dragging', 'hovering'); shown = null; };
  const follow2 = m => {
    want = m;
    if (m === at) return;
    clearTimeout(jT);
    const go = () => { if (want && want !== at) { at = want; lastJ = Date.now(); jump(want); } };
    const wait = 150 - (Date.now() - lastJ);
    if (wait <= 0) go(); else jT = setTimeout(go, wait);
  };
  sc.onpointermove = e => { const m = showAt(e); if (drag) follow2(m); };
  sc.onpointerleave = () => { if (!drag) quiet(); };
  sc.onpointerdown = e => { drag = true; at = null; sc.setPointerCapture(e.pointerId); sc.classList.add('dragging'); follow2(showAt(e)); e.preventDefault(); };
  sc.onpointerup = e => { if (!drag) return; drag = false; clearTimeout(jT); const m = showAt(e); quiet(); if (m !== at) { at = m; jump(m); } };
  sc.onpointercancel = () => { drag = false; clearTimeout(jT); quiet(); };
  // leaving the page hides the scrubber: stop listening then
  const stop = new MutationObserver(() => {
    if (sc.hidden) { removeEventListener('scroll', onScroll); removeEventListener('resize', drawYears); stop.disconnect(); }
  });
  stop.observe(sc, { attributes: true, attributeFilter: ['hidden'] });
}

async function pageGridPage(t, query, opts = {}) {
  const v = view();
  v.innerHTML = title(esc(t), opts.right || '');
  if (opts.head) v.insertAdjacentHTML('beforeend', opts.head);
  const g = new Grid(v, query, opts);
  if (opts.scrubber) setupScrubber(g, query);
  return g;
}

async function pagePeople(q) {
  const v = view();
  const hideMode = q.get('edit') === '1';
  v.innerHTML = title('People', hideMode ? `<button class="btn filled" onclick="location.hash='#/people'">Done</button>` :
    `<input class="pfilter" id="pFilter" type="search" placeholder="Filter people"><div class="seg" id="pSort" title="Named people always come first"><button data-s="photos">Most photos</button><button data-s="recent">Recently added</button></div><a class="btn" href="#/wall">▦ Face wall</a><a class="btn" href="#/constellation">✺ Who's with whom</a><a class="btn" href="#/review">☺ Is this them?</a><a class="btn" href="#/unassigned">Unnamed faces</a><button class="btn" id="hideBtn">Show &amp; hide people</button>`) +
    (hideMode ? '<div class="muted" style="margin-bottom:14px">Click people to hide or show them. Hidden people, and every photo they’re in (group photos too), disappear from your timeline, People, search, memories and sharing. Nothing is deleted; show them again any time.</div>' : '') +
    '<div class="pgrid" id="pg"></div>';
  if (!hideMode) $('#hideBtn', v).onclick = () => location.hash = '#/people?edit=1';
  const all0 = await getPeople(true);
  if (!v.isConnected) return;   // navigated away while loading
  const all = all0.filter(p => hideMode || !p.hidden);
  const showAll = hideMode || q.get('all') === '1';
  const minor = p => !p.name && !p.suggested && p.nfiles < 4;
  // Named people first, then guesses ("Name?"), then unnamed; within each, most photos or newest added first.
  const sortBy = localStorage.peopleSort === 'recent' ? 'recent' : 'photos';
  const tier = p => p.name ? 0 : p.suggested ? 1 : 2;
  const key = sortBy === 'recent' ? p => p.last_added || 0 : p => p.nfiles || 0;
  const ps = (showAll ? all : all.filter(p => !minor(p))).sort((a, b) => tier(a) - tier(b) || key(b) - key(a) || (b.nfiles || 0) - (a.nfiles || 0) || a.id - b.id);
  const sg = $('#pSort', v);
  if (sg) { $$('button', sg).forEach(b => { b.classList.toggle('on', b.dataset.s === sortBy); b.onclick = () => { localStorage.peopleSort = b.dataset.s; pagePeople(q); }; }); }
  const nMinor = all.length - ps.length;
  const pg = $('#pg', v);
  if (!ps.length) { pg.outerHTML = '<div class="empty">No people yet — faces are grouped after the scan finishes.</div>'; return; }
  if (nMinor) pg.insertAdjacentHTML('afterend', `<div class="more"><a class="btn" href="#/people?all=1">Show ${fmtN(nMinor)} more people (seen in fewer than 4 photos)</a></div>`);
  pg.innerHTML = ps.map(p => `<div class="ptile ${p.hidden ? 'hiddenp' : ''}" data-id="${p.id}" title="${cnt(p)}">
      <img loading="lazy" decoding="async" src="${avatar(p)}">
      ${p.name ? `<div class="nm">${esc(p.name)}${ct(p)}</div>` : p.suggested ? `<div class="nm sugg">${esc(p.suggested)}?${ct(p)}</div>${hideMode ? '' : `<button class="acc" title="Yes, this is ${esc(p.suggested)}">✓</button>`}` : `<div class="nm add">Add a name${ct(p)}</div>`}
    </div>`).join('');
  const pf = $('#pFilter', v);
  if (pf) pf.oninput = () => {
    const t = pf.value.trim().toLowerCase();
    $$('.ptile', pg).forEach(el => { const p = ps.find(x => x.id === +el.dataset.id); el.hidden = !!t && !(p.name || p.suggested || '').toLowerCase().includes(t); });
  };
  pg.oncontextmenu = e => {
    const t = e.target.closest('.ptile'); if (!t || hideMode) return;
    e.preventDefault(); const p = ps.find(x => x.id === +t.dataset.id);
    showMenu(t, [['Open', () => location.hash = '#/person/' + p.id], ['Change cover photo', () => changeCover(p, () => pagePeople(q))], ['Hide person', async () => { await post('/api/person/hide', { id: p.id, hidden: true }); peopleChanged(); pagePeople(q); }]]);
  };
  pg.onclick = async e => {
    const t = e.target.closest('.ptile'); if (!t) return;
    const id = +t.dataset.id, p = ps.find(x => x.id === id);
    if (hideMode) {
      p.hidden = p.hidden ? 0 : 1; t.classList.toggle('hiddenp', !!p.hidden);
      await post('/api/person/hide', { id, hidden: !!p.hidden }); S.people = null; return;
    }
    if (e.target.classList.contains('acc')) {
      const r = await post('/api/person/accept_suggestion', { id });
      toast(`Named ${p.suggested}` + (r.merged_into ? ' (merged with the existing person)' : ''));
      peopleChanged(); return pagePeople(q);
    }
    location.hash = '#/person/' + id;
  };
}

async function pagePerson(id) {
  const v = view();
  let p;
  try { p = await api('/api/person/' + id); } catch (e) { if (v.isConnected) v.innerHTML = '<div class="empty">This person no longer exists (probably merged into someone else).<br><br><a class="btn" href="#/people">Back to People</a></div>'; return; }
  if (!v.isConnected) return;   // navigated away while loading
  v.innerHTML = `<div class="phead"><button class="icon-btn" onclick="history.length>1?history.back():location.hash='#/people'" title="Back">←</button>
      <img src="${avatar(p)}" id="pAv" title="Change cover photo">
      ${p.name ? `<span class="pname" id="pName" title="Edit name">${esc(p.name)}</span>` : `<span class="pname add" id="pName">Add a name</span>`}
      <div class="grow"></div>
      <button class="icon-btn" id="pMenu" title="More options">⋮</button></div>
    <div class="row" style="margin:0 0 6px 58px" id="pChips">
      <span class="muted">${fmtN(p.nfiles)} photos &amp; videos</span>
      ${!p.name && p.suggested ? `<button class="chip plain" id="pAccept">Is this <b>&nbsp;${esc(p.suggested)}</b>? ✓ Yes</button>` : ''}
      ${p.review ? `<a class="chip plain" href="#/review?person=${p.id}">☺ Review ${fmtN(p.review)} suggestion${p.review > 1 ? 's' : ''}</a>` : ''}
      ${p.hidden ? '<span class="chip plain">Hidden</span>' : ''}
    </div>
    ${p.together && p.together.length ? `<div class="circles" style="margin:10px 0 4px">${p.together.slice(0, 10).map(t => `<div class="circle" data-w="${t.id}"><img loading="lazy" src="${avatar(t)}"><div>${esc(t.name || t.label)}</div><div class="muted small" title="${fmtN(t.n)} photos together">${fmtN(t.n)} together</div></div>`).join('')}</div>` : ''}`;
  $('#pName', v).onclick = () => editName(p);
  $('#pAv', v).onclick = () => changeCover(p);
  const acc = $('#pAccept', v); if (acc) acc.onclick = async () => { const r = await post('/api/person/accept_suggestion', { id: p.id }); peopleChanged(); if (r.merged_into) location.hash = '#/person/' + r.merged_into; else route(); };
  $$('.circle[data-w]', v).forEach(c => c.onclick = () => location.hash = '#/with?' + qs({ ids: p.id + ',' + c.dataset.w }));
  $('#pMenu', v).onclick = e => showMenu(e.currentTarget, [
    ['Change cover photo', () => changeCover(p)],
    ['Edit name label', () => editName(p)],
    ...(p.name ? [['Remove name label', async () => { await post('/api/person/rename', { id: p.id, name: '' }); peopleChanged(); route(); }]] : []),
    ['Remove results', () => toast('Select the photos this person is NOT in, then press “Remove results”.')],
    '-',
    ['Same person as…', () => mergeInto(p)],
    ['Review suggested faces', () => location.hash = '#/review?person=' + p.id],
    ['Manage faces', () => location.hash = '#/person/' + p.id + '/faces'],
    '-',
    [p.hidden ? 'Show person' : 'Hide person', async () => { await post('/api/person/hide', { id: p.id, hidden: !p.hidden }); peopleChanged(); toast(p.hidden ? 'Shown in People' : 'Hidden from People'); route(); }],
  ]);
  const pq = localStorage.fgNoStack ? { person: p.id } : { person: p.id, stack: 1 };
  setupScrubber(new Grid(v, pq, {
    empty: 'No photos left for this person.',
    selActions: (ids, g) => [{
      label: 'Remove results', primary: true, fn: async () => {
        const r = await post('/api/person/remove_files', { id: p.id, files: ids });
        g.removeIds(ids); peopleChanged();
        toast(`Removed ${r.removed} face${r.removed === 1 ? '' : 's'} from ${p.name || 'this person'}`);
      }
    }],
  }), pq);
}

async function editName(p) {
  const head = $('#pName'); if (!head) return;
  const inp = h('input'); inp.value = p.name || p.suggested || ''; inp.placeholder = 'Add a name';
  head.replaceWith(inp); inp.focus(); inp.select();
  let done = false;
  const finish = async save => {
    if (done) return; done = true;
    const name = inp.value.trim();
    if (!save || name === (p.name || '')) return route();
    const ps = await getPeople();
    const other = name && ps.find(x => x.id !== p.id && x.name && x.name.toLowerCase() === name.toLowerCase());
    if (other) {
      const same = await new Promise(res => modal(`<h3>Same or different person?</h3>
        <div class="same"><div style="text-align:center"><img src="${avatar(p)}"><div class="muted">${esc(p.name || 'This person')}</div></div>
        <div style="text-align:center"><img src="${avatar(other)}"><div class="muted">${esc(other.name)} · ${fmtN(other.nfiles)}</div></div></div>
        <div class="muted" style="text-align:center">Another person is already named “${esc(other.name)}”.</div>
        <div class="actions"><button class="btn" data-a="0">Different</button><button class="btn filled" data-a="1">Same person</button></div>`,
        (card, close) => $$('[data-a]', card).forEach(b => b.onclick = () => { close(); res(b.dataset.a === '1'); })));
      if (!same) { toast('Pick a different name (e.g. add a last name or initial).'); return route(); }
    }
    const r = await post('/api/person/rename', { id: p.id, name });
    peopleChanged();
    if (r.merged_into) { toast(`Merged into ${name}`); location.hash = '#/person/' + r.merged_into; } else route();
  };
  inp.onkeydown = e => { if (e.key === 'Enter') finish(true); if (e.key === 'Escape') finish(false); };
  inp.onblur = () => finish(true);
}

async function changeCover(p, after) {
  const r = await api(`/api/person/${p.id}/faces?order=best`);
  modal(`<h3>Choose a cover photo</h3><div class="muted" style="margin:-6px 0 12px">Best-matching faces first. Tip: in any photo, Edit faces › click the face › “Use as cover”.</div><div class="faces">${r.items.slice(0, 120).map(f => `<div class="face" data-f="${f.id}"><img loading="lazy" src="${faceURL(f.id)}"></div>`).join('')}</div>
    <div class="actions"><button class="btn" data-x>Cancel</button></div>`, (card, close) => {
    $('[data-x]', card).onclick = close;
    $('.faces', card).onclick = async e => { const f = e.target.closest('.face'); if (!f) return; await post('/api/person/cover', { id: p.id, face: +f.dataset.f }); close(); peopleChanged(); toast('Cover photo changed'); after ? after() : route(); };
  });
}

async function mergeInto(p) {
  const c = await pickPerson(`Is ${p.name || 'this person'} the same as…`, p.id);
  if (!c) return;
  if (c.name) { await post('/api/person/rename', { id: p.id, name: c.name }); peopleChanged(); return route(); }
  const ok = await confirmDialog('Same person?', `All faces of <b>${esc(p.name || 'this person')}</b> will be moved into <b>${esc(c.label)}</b>.`, 'Merge');
  if (!ok) return;
  const r = await post('/api/person/merge', { src: p.id, dst: c.id });
  peopleChanged(); toast('Merged'); location.hash = '#/person/' + r.id;
}

async function pageFaces(pid) {
  const v = view();
  let p = null;
  if (pid) { try { p = await api('/api/person/' + pid); } catch (e) { if (v.isConnected) v.innerHTML = '<div class="empty">This person no longer exists.</div>'; return; } }
  if (!v.isConnected) return;   // navigated away while loading
  let order = 'sim';
  const sel = new Set(); let last = null, items = [];
  v.innerHTML = `<div class="phead"><button class="icon-btn" onclick="history.back()">←</button>${p ? `<img src="${avatar(p)}">` : ''}<span style="font-size:22px">${p ? 'Faces of ' + esc(p.label) : 'Unnamed faces'}</span></div>
    <div class="muted" style="margin:0 0 10px 58px">${p ? 'Least similar faces come first: those are the likely mistakes. Select faces (shift-click for a range), then choose an action. Double-click opens the photo.' : 'Faces that are not in any group yet. Select some and choose who they are. Double-click opens the photo.'}</div>
    ${p ? `<div class="tabs"><button data-o="sim" class="on">Least similar first</button><button data-o="date">Newest</button><button data-o="best">Most similar</button></div>` : ''}
    <div class="faces" id="fg"></div><div class="more" id="fmore"></div>`;
  const fg = $('#fg');
  const load = async (reset) => {
    if (reset) { items = []; sel.clear(); last = null; }
    const r = await api(p ? `/api/person/${pid}/faces?order=${order}&offset=${items.length}` : `/api/unassigned?offset=${items.length}`);
    if (!v.isConnected) return;
    items.push(...r.items);
    fg.innerHTML = items.map((f, i) => `<div class="face ${sel.has(f.id) ? 'sel' : ''}" data-i="${i}"><img loading="lazy" src="${faceURL(f.id)}">${f.locked ? '<span class="lk">✓ confirmed</span>' : ''}</div>`).join('');
    $('#fmore', v).innerHTML = r.items.length >= 300 ? '<button class="btn">Show more</button>' : (items.length ? '' : '<div class="empty">No faces here.</div>');
    const b = $('#fmore button', v); if (b) b.onclick = () => load(false);
    update();
  };
  const done = async (msg) => { toast(msg); peopleChanged(); await load(true); };
  const update = () => {
    $$('.face', fg).forEach(el => el.classList.toggle('sel', sel.has(items[+el.dataset.i].id)));
    const ids = [...sel];
    const acts = [];
    if (p) acts.push({ label: `Not ${p.label}`, primary: true, fn: async () => { await post('/api/faces/remove', { faces: ids }); done(`Removed ${ids.length} from ${p.label}`); } });
    acts.push({ label: 'Move to…', fn: async () => {
      const c = await pickPerson(`Who ${ids.length > 1 ? 'are these' : 'is this'}?`, pid);
      if (!c) return;
      if (c.id) await post('/api/faces/move', { faces: ids, person: c.id }); else await post('/api/person/new', { name: c.name, faces: ids });
      done(`Moved ${ids.length} to ${c.label || c.name}`);
    } });
    acts.push({ label: 'Ignore', fn: async () => { await post('/api/faces/ignore', { faces: ids }); done(`Ignored ${ids.length} face${ids.length > 1 ? 's' : ''}`); } });
    if (p) acts.push({ label: 'Confirm', fn: async () => { await post('/api/faces/confirm', { faces: ids }); done('Confirmed'); } });
    setSelection(ids.length, acts, () => { sel.clear(); update(); });
  };
  fg.onclick = e => {
    const el = e.target.closest('.face'); if (!el) return;
    const i = +el.dataset.i, id = items[i].id;
    if (e.shiftKey && last != null) { for (let k = Math.min(last, i); k <= Math.max(last, i); k++) sel.add(items[k].id); }
    else sel.has(id) ? sel.delete(id) : sel.add(id);
    last = i; update();
  };
  fg.ondblclick = e => { const el = e.target.closest('.face'); if (el) openFile(items[+el.dataset.i].file_id); };
  $$('.tabs button', v).forEach(b => b.onclick = () => { order = b.dataset.o; $$('.tabs button', v).forEach(x => x.classList.toggle('on', x === b)); load(true); });
  load(true);
}

// review: "Is this the same person?" One kind of question at a time (tabs; it moves on only when that kind runs out),
// always the same three answers where Yes means "the same person", and Back (B) takes the last answer back.
const R = { skip: [], cur: null, person: null, type: '', hist: [] };
const RV_KINDS = [['face', 'One face'], ['pair', 'Two groups'], ['split', 'Mixed groups']];
const RV_NAMES = { face: '“Is this them?”', pair: '“Are these the same person?”', split: '“Is this all one person?”' };
async function pageReview(q) {
  R.person = q.get('person') || ''; R.skip = []; R.hist = [];
  R.type = q.get('type') || localStorage.rvType || '';
  nextQuestion();
}
async function nextQuestion(show) {
  const v = view(), nav0 = S.nav;
  let r = show;
  if (!r) {
    try {
      // first visit: start with the first kind that has questions; after that the kind only changes when you pick a tab
      if (!R.type) {
        const c0 = (await api('/api/review/next?' + qs({ person: R.person, type: 'face' }))).counts || {};
        R.type = RV_KINDS.map(k => k[0]).find(k => c0[k] > 0) || 'face';
      }
      r = await api('/api/review/next?' + qs({ skip: R.skip.join(','), person: R.person, type: R.type }));
    } catch (e) { v.innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
  }
  if (nav0 !== S.nav) return;
  R.cur = r;
  [$('#reviewBadge'), $('#reviewBadge2')].forEach(b => { b.hidden = !r.remaining; b.textContent = r.remaining > 999 ? '999+' : r.remaining; });
  if (!S.route.startsWith('review')) return;
  const cnt = r.counts || {};
  const tabs = `<div class="tabs rv-tabs">${RV_KINDS.map(([k, l]) => `<button data-k="${k}" class="${(R.type || 'face') === k ? 'on' : ''}">${l} <span class="muted">${fmtN(cnt[k] || 0)}</span></button>`).join('')}</div>`;
  const head = `<div class="ptitle"><h1>Is this the same person?</h1><div class="grow"></div><span class="muted">${fmtN(r.remaining)} questions left</span>${R.person ? '<a class="btn" href="#/review">All people</a>' : ''}</div>` + tabs;
  const bindTabs = () => $$('.rv-tabs [data-k]', v).forEach(b => b.onclick = () => { R.type = localStorage.rvType = b.dataset.k; R.skip = []; nextQuestion(); });
  if (r.type === 'done') {
    // this kind is finished: say so, and let you pick the next kind (it never switches by itself)
    const others = RV_KINDS.filter(([k]) => k !== R.type && cnt[k] > 0);
    v.innerHTML = head + `<div class="empty">✓ ${others.length ? `No more ${RV_NAMES[R.type]} questions${R.skip.length ? ' (except the ones you skipped)' : ''}.` : 'All caught up. New questions appear after the next scan or regroup.'}<br><br>
      ${R.hist.length ? '<button class="btn" id="rvBack">← Back</button> ' : ''}${others.map(([k, l]) => `<button class="btn filled" data-k="${k}">Continue with ${l} (${fmtN(cnt[k])})</button> `).join('')}<a class="btn" href="#/people">Go to People</a></div>`;
    $$('.empty [data-k]', v).forEach(b => b.onclick = () => { R.type = localStorage.rvType = b.dataset.k; R.skip = []; nextQuestion(); });
    bindTabs(); if ($('#rvBack')) $('#rvBack').onclick = goBack; return;
  }
  // every kind of question has the same two rows of five faces, so the page doesn't move from one question to the next
  const slots = (ids, more, first) => {
    const cells = ids.slice(0, more ? 4 : 5).map((id, i) => first && i === 0 ? first : `<img src="${faceURL(id)}">`);
    if (more) cells.push(`<div class="rv-more">+${fmtN(more)}</div>`);
    while (cells.length < 5) cells.push('<div class="rv-empty"></div>');
    return cells.join('');
  };
  const row = (lbl, sub, ids, total, first) => `<div class="rvrow"><div class="lbl">${lbl}<div class="muted small">${sub}</div></div>
    <div class="rv-slots">${slots(ids, total > 5 ? total - 4 : 0, first)}</div></div>`;
  const ans = () => `<div class="answers"><button class="btn rv-back" id="rvBack" ${R.hist.length ? '' : 'disabled'} title="Take back your last answer (B)">← Back<span class="kbd">B</span></button><button class="btn filled" data-a="yes">Yes<span class="kbd">Y</span></button><button class="btn" data-a="no">No<span class="kbd">N</span></button><button class="btn" data-a="skip">Not sure<span class="kbd">S</span></button></div>`;
  const page = (qtext, sub, rows, answers, foot) => { v.innerHTML = head + `<div class="review"><div class="q">${qtext}</div><div class="rv-sub muted">${sub}</div>${rows}${answers}<div class="rv-foot muted small">${foot}</div></div>`; };
  if (r.type === 'split') {
    page(`Is this all <b>${esc(r.person.label)}</b>?`, `Both rows are in <a href="#/person/${r.person.id}">${esc(r.person.label)}</a>, but they look like two groups.`,
      row(esc(r.person.label), nItems(r.na, 'face'), r.a, r.na) + row('These too?', nItems(r.nb, 'face'), r.b, r.nb),
      ans(), 'No moves the second row to a new person you can name. Nothing is deleted.');
  } else if (r.type === 'face') {
    page(`Is this <b>${esc(r.person.label)}</b>?`, 'The face on top, and photos of them below. Click the face to open its photo.',
      row('This face', '1 face', [r.face], 1, `<img src="${faceURL(r.face)}" class="rv-this" id="rvFace" title="Open the photo">`) +
      row(`<a href="#/person/${r.person.id}">${esc(r.person.label)}</a>`, nItems(r.person.nfiles, 'photo'), r.person.samples, r.person.samples.length),
      ans(), 'Your answers are saved and used every time faces are regrouped.');
    $('#rvFace').onclick = () => openFile(r.file);
  } else {
    page('Are these the same person?', '&nbsp;',
      row(`<a href="#/person/${r.a.id}">${esc(r.a.label)}</a>`, nItems(r.a.nfiles, 'photo'), r.a.samples, Math.min(5, r.a.samples.length)) +
      row(`<a href="#/person/${r.b.id}">${esc(r.b.label)}</a>`, nItems(r.b.nfiles, 'photo'), r.b.samples, Math.min(5, r.b.samples.length)),
      ans(), 'Yes merges them into one person. Your answers are saved and used every time faces are regrouped.');
  }
  $$('[data-a]', v).forEach(b => b.onclick = () => answer(b.dataset.a));
  $('#rvBack', v).onclick = goBack;
  bindTabs();
}
async function goBack() {
  const h = R.hist.pop(); if (!h || R.busy) return;
  R.busy = true;
  try {
    if (h.a === 'skip') R.skip = R.skip.filter(k => k !== h.q.key);
    else { await post('/api/review/undo', {}); S.people = null; }
    if (h.newPerson) toast('Split taken back');
    R.type = h.type;
    nextQuestion(h.q);
  } catch (e) { toast(e.message); } finally { R.busy = false; }
}
async function answer(a) {
  const r = R.cur; if (!r || r.type === 'done' || R.busy) return;
  R.busy = true;
  try {
    const h = { q: r, a, type: R.type };
    if (a === 'skip') R.skip.push(r.key);
    else if (r.type === 'face') await post('/api/review/answer', { type: 'face', face: r.face, person: r.person.id, answer: a });
    else if (r.type === 'split') {
      // "Is this all one person?": No splits them (the server's question is "split them?")
      const res = await post('/api/review/answer', { type: 'split', person: r.person.id, answer: a === 'yes' ? 'no' : 'yes' });
      if (res && res.new) { h.newPerson = res.new; toast('Split into two people.', 'Name the new person', () => { location.hash = '#/person/' + res.new; }); }
    }
    else await post('/api/review/answer', { type: 'pair', a: r.a.id, b: r.b.id, answer: a });
    R.hist.push(h); if (R.hist.length > 30) R.hist.shift();
    if (a !== 'skip') { S.people = null; }
    await nextQuestion();
  } catch (e) { } finally { R.busy = false; }
}

async function pageExplore() {
  const v = view();
  v.innerHTML = title('Explore');
  const e = await api('/api/explore');
  if (!v.isConnected) return;   // navigated away while loading
  v.insertAdjacentHTML('beforeend', `
    <h2 class="sec">People<a href="#/people">View all</a></h2>
    <div class="circles">${e.people.slice().sort((a, b) => (b.nfiles || 0) - (a.nfiles || 0)).map(p => `<a class="circle" href="#/person/${p.id}" style="color:inherit"><img loading="lazy" src="${avatar(p)}"><div>${esc(p.name || p.label)}</div><div class="muted small" title="${cnt(p)}">${nItems((p.nphotos || 0) + (p.nvideos || 0) || p.nfiles, 'item')}</div></a>`).join('') || '<span class="muted">No people yet</span>'}</div>
    <h2 class="sec">Places<a href="#/places">View all</a></h2>
    <div class="hscroll">${e.places.map(p => `<a class="card" style="color:inherit" href="#/place?${qs({ locality: p.locality, country: p.country, nocountry: p.country ? null : 1, title: p.locality })}"><div class="cv"><img loading="lazy" src="/thumb/${p.cover}"></div><div class="t1">${esc(p.locality)}</div><div class="t2">${esc(p.country || '')} · ${fmtN(p.n)}</div></a>`).join('') || '<span class="muted">No places yet</span>'}</div>
    <div id="tripsSec"></div>
    <h2 class="sec">Categories</h2>
    <div class="cards">
      ${e.videos ? `<a class="card" style="color:inherit" href="#/videos"><div class="cv"><img loading="lazy" src="/thumb/${e.video_cover}"></div><div class="t1">Videos</div><div class="t2">${fmtN(e.videos)}</div></a>` : ''}
      ${e.onthisday ? `<a class="card" style="color:inherit" href="#/photos-of?${qs({ onthisday: 1, title: 'On this day' })}"><div class="cv"><img loading="lazy" src="/thumb/${e.onthisday_cover}"></div><div class="t1">On this day</div><div class="t2">${fmtN(e.onthisday)}</div></a>` : ''}
      <a class="card" style="color:inherit" href="#/favorites"><div class="cv" style="display:flex;align-items:center;justify-content:center;font-size:64px">☆</div><div class="t1">Favorites</div></a>
      <a class="card" style="color:inherit" href="#/folders"><div class="cv" style="display:flex;align-items:center;justify-content:center;font-size:64px">▤</div><div class="t1">Folders</div></a>
    </div>
    ${e.things && e.things.length ? `<h2 class="sec">Things</h2>
    <div class="hscroll">${e.things.map(x => `<a class="card" style="color:inherit" href="#/thing?${qs({ label: x.label })}"><div class="cv"><img loading="lazy" src="/thumb/${x.cover}"></div><div class="t1">${esc(thingName(x.label))}</div><div class="t2">${nItems(x.n)}</div></a>`).join('')}</div>` : ''}
    <h2 class="sec">Years</h2>
    <div class="cards" id="yearsSec">${e.years.filter(y => y.y).map(y => `<a class="card" style="color:inherit" href="#/photos-of?${qs({ year: y.y, title: y.y })}"><div class="cv"><img loading="lazy" src="/thumb/${y.cover}"></div><div class="t1">${y.y}</div><div class="t2">${nItems(y.n)}</div></a>`).join('')}</div>`);
  loadTrips($('#tripsSec', v), 12);
}

function tripCard(t) {
  const d0 = dateOf(t.start), d1 = dateOf(t.end);
  const span = d0.toDateString() === d1.toDateString() ? fmtFull(t.start)
    : d0.toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) + ' – ' + d1.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
  return `<a class="card" style="color:inherit" href="#/photos-of?${qs({ after: Math.floor(t.start), before: Math.ceil(t.end) + 1, asc: 1, title: t.title + ' · ' + span })}"><div class="cv"><img loading="lazy" src="/thumb/${t.cover}"></div><div class="t1">${esc(t.title)}</div><div class="t2">${esc(span)} · ${fmtN(t.n)}</div></a>`;
}
async function loadTrips(box, limit) {
  try {
    const r = await api('/api/trips');
    if (!box.isConnected || !r.trips.length) return;
    box.innerHTML = `<h2 class="sec">Trips<a href="#/trips">View all</a></h2><div class="hscroll">${r.trips.slice(0, limit).map(tripCard).join('')}</div>`;
  } catch (e) { }
}
async function pageTrips() {
  const v = view();
  v.innerHTML = title('Trips');
  const r = await api('/api/trips');
  if (!v.isConnected) return;   // navigated away while loading
  v.insertAdjacentHTML('beforeend', r.trips.length ? `<div class="muted" style="margin:-6px 0 14px">Days spent away from ${esc(r.home.slice(0, 4).join(', ') || 'home')}, found from photo locations.</div><div class="cards">${r.trips.map(tripCard).join('')}</div>`
    : '<div class="empty">No trips found yet (needs photos with locations).</div>');
}

function loadLeaflet() {
  if (window.L) return Promise.resolve(window.L);
  return new Promise((res, rej) => {
    const css = document.createElement('link'); css.rel = 'stylesheet'; css.href = '/web/vendor/leaflet.css'; document.head.appendChild(css);
    const s = document.createElement('script'); s.src = '/web/vendor/leaflet.js';
    s.onload = () => res(window.L); s.onerror = rej; document.head.appendChild(s);
  });
}
// ---- the Places map: styles (plugins/maptiles.py keeps every tile you view, for offline), a built-in world map under them
const MAP_STYLES = [['map', 'Map'], ['satellite', 'Satellite'], ['hybrid', 'Satellite + labels'], ['terrain', 'Terrain'], ['offline', 'Offline map']];
let _world;
function worldData() { return _world || (_world = fetch('/web/vendor/world.json').then(r => r.json())); }
async function worldLayer(L, map) {
  const w = await worldData();
  map.createPane('world'); map.getPane('world').style.zIndex = 150;   // under the tiles: shows wherever there's no saved tile
  const g = L.layerGroup();
  const css = getComputedStyle(document.body);
  const col = (k, d) => css.getPropertyValue(k).trim() || d;
  L.geoJSON(w.countries, { pane: 'world', interactive: false, style: { color: col('--map-border', '#9aa5b1'), weight: 0.8, fillColor: col('--map-land', '#eceae4'), fillOpacity: 1 } }).addTo(g);
  const labels = L.layerGroup().addTo(g);
  const draw = () => {
    labels.clearLayers();
    const z = map.getZoom(), b = map.getBounds().pad(0.2);
    w.countries.features.forEach(f => {
      const p = f.properties;
      if (p.lx == null || (p.r || 9) > z || !b.contains([p.ly, p.lx])) return;
      L.marker([p.ly, p.lx], { pane: 'world', interactive: false, icon: L.divIcon({ className: 'map-lbl country', html: esc(p.n), iconSize: null }) }).addTo(labels);
    });
    if (z >= 4) w.cities.forEach(([n, lat, lon, r]) => {
      if (r > z + 1 || !b.contains([lat, lon])) return;
      L.marker([lat, lon], { pane: 'world', interactive: false, icon: L.divIcon({ className: 'map-lbl city', html: '<i></i>' + esc(n), iconSize: null }) }).addTo(labels);
    });
  };
  map.on('zoomend moveend', draw); draw();
  return g;
}
async function placesMap(L, el, points) {
  if (!el) return;
  const info = await api('/api/maptiles').catch(() => ({ styles: {} }));
  el.insertAdjacentHTML('beforebegin', `<div class="map-bar row">
      <div class="seg" id="mapStyle">${MAP_STYLES.map(([k, t]) => `<button data-s="${k}">${t}</button>`).join('')}</div>
      <div class="grow"></div><span class="muted small" id="mapNote"></span>
      <button class="btn" id="mapSave" title="Keep the map of the area on screen (and a few zoom levels closer) on this Mac">Save this area for offline</button></div>`);
  const map = L.map(el, { worldCopyJump: true }).setView([20, 0], 2);
  (await worldLayer(L, map)).addTo(map);
  let layers = [], fails = 0;
  const note = t => { const n = $('#mapNote'); if (n) n.textContent = t; };
  const tiles = st => {
    const m = info.styles[st] || { max: 19, attribution: '' };
    const t = L.tileLayer(`/tiles/${st}/{z}/{x}/{y}`, { maxNativeZoom: m.max, maxZoom: 19, attribution: m.attribution });
    t.on('tileerror', () => { if (++fails > 3) { el.dataset.offline = 1; note('No internet: showing the parts of the map saved on this Mac, and the built-in world map.'); } });
    t.on('tileload', () => { if (fails) { fails = 0; delete el.dataset.offline; note(''); } });
    return t;
  };
  const setStyle = st => {
    layers.forEach(l => l.remove()); fails = 0; note('');
    layers = st === 'offline' ? [] : st === 'hybrid' ? [tiles('satellite'), tiles('labels')] : [tiles(st)];
    layers.forEach(l => l.addTo(map));
    el.dataset.style = st; savePref('mapStyle', st);
    $$('#mapStyle button').forEach(b => b.classList.toggle('on', b.dataset.s === st));
    $('#mapSave').hidden = st === 'offline';
  };
  $('#mapStyle').onclick = e => { const b = e.target.closest('button'); if (b) setStyle(b.dataset.s); };
  setStyle(MAP_STYLES.some(([k]) => k === localStorage.mapStyle) ? localStorage.mapStyle : 'map');
  $('#mapSave').onclick = async () => {
    const b = map.getBounds();
    const r = await post('/api/maptiles/save', { style: el.dataset.style, south: b.getSouth(), west: b.getWest(), north: b.getNorth(), east: b.getEast(), zoom: map.getZoom() });
    if (r.error) return toast(r.error);
    const tick = async () => {
      const s = (await api('/api/maptiles').catch(() => ({ save: {} }))).save;
      if (!$('#mapNote')) return;
      if (s.running) { note(`Saving for offline… ${fmtN(s.done)} / ${fmtN(s.total)}`); setTimeout(tick, 1000); }
      else { note(''); toast(s.failed && s.failed === s.total ? 'Couldn\'t save the area: no internet' : `Saved ${fmtN(s.total - s.failed)} map pieces: this area now works offline`); }
    };
    tick();
  };
  const bounds = [];
  points.forEach(p => {
    bounds.push([p.lat, p.lon]);
    const ll = `${p.lat},${p.lon}`;
    L.circleMarker([p.lat, p.lon], { radius: Math.min(22, 4 + Math.sqrt(p.n) * 1.4), color: '#0b57d0', weight: 1, fillOpacity: .45 })
      .addTo(map).bindTooltip(`${esc(p.name || '')} · ${p.n}`)
      .bindPopup(`<div class="map-pop"><b>${esc(p.name || 'Place')}</b><div class="muted small">${nItems(p.n)}</div>
        <a class="btn filled" href="#/place?${qs({ place: p.id, title: p.name || 'Place' })}">See photos</a>
        <a class="btn" target="_blank" href="https://maps.apple.com/?ll=${ll}&z=18&t=k&q=${encodeURIComponent(p.name || '')}" title="Opens Apple Maps (Look Around where it's available; needs internet)">Apple Maps</a>
        <a class="btn" target="_blank" href="https://www.google.com/maps/@?api=1&map_action=pano&viewpoint=${ll}" title="Opens Google Street View in your browser (needs internet)">Street View</a></div>`);
  });
  if (bounds.length) map.fitBounds(bounds, { padding: [30, 30], maxZoom: 10 });
  if (window.onPlacesMap) onPlacesMap(map, L, points);
}
async function pagePlaces(q) {
  const v = view();
  // map filters: who, which year, favourites, videos — each a URL parameter, combined freely
  const F = { person: q.get('person'), year: q.get('year'), fav: q.get('fav'), kind: q.get('kind') };
  const setF = (k, val) => { const n = new URLSearchParams(q); if (val == null || val === '') n.delete(k); else n.set(k, val); location.hash = '#/places?' + n.toString(); };
  const people = F.person ? await getPeople() : [];
  const pName = F.person && ((people.find(p => p.id === +F.person) || {}).name || 'Person');
  v.innerHTML = title('Places') + `<div class="fchips">
    <button class="fchip${F.person ? ' on' : ''}" data-menu="person">👤 ${F.person ? esc(pName) : 'Person'} ▾</button>
    <button class="fchip${F.year ? ' on' : ''}" data-menu="year">📅 ${esc(F.year || 'Year')} ▾</button>
    <button class="fchip${F.fav ? ' on' : ''}" data-k="fav" data-v="1">☆ Favorites</button>
    <button class="fchip${F.kind === 'video' ? ' on' : ''}" data-k="kind" data-v="video">▶ Videos</button>
    ${Object.values(F).some(x => x) ? '<button class="fchip clear" data-clear="1">✕ Clear filters</button>' : ''}</div>`;
  $('.fchips', v).onclick = async e => {
    const b = e.target.closest('.fchip'); if (!b) return;
    if (b.dataset.clear) return (location.hash = '#/places');
    if (b.dataset.k) return setF(b.dataset.k, F[b.dataset.k] === b.dataset.v ? null : b.dataset.v);
    if (b.dataset.menu === 'year') { const ys = await api('/api/years'); showMenu(b, [...(F.year ? [['Any year', () => setF('year', null)], '-'] : []), ...ys.filter(y => y.y).map(y => [`${y.y}  (${fmtN(y.n)})`, () => setF('year', y.y)])]); }
    else { if (F.person) return setF('person', null); const p = await pickPerson('Places with…'); if (p && p.id) setF('person', p.id); }
  };
  const d = await api('/api/places?' + qs(Object.fromEntries(Object.entries(F).filter(([, x]) => x))));
  if (!v.isConnected) return;   // navigated away while loading
  if (!d.places.length) { v.insertAdjacentHTML('beforeend', Object.values(F).some(x => x) ? '<div class="empty">No places for these filters.</div>' : '<div class="empty">No places yet. Place names are looked up after the scan (needs internet once).</div>'); return; }
  v.insertAdjacentHTML('beforeend', `<div id="map"></div>
    <div class="muted small" style="margin:-10px 0 16px">${nItems(d.without_location)} ${d.without_location === 1 ? "has" : "have"} no location.${d.estimated ? ` ${nItems(d.estimated)} without their own location ${d.estimated === 1 ? 'is' : 'are'} placed from photos taken nearby in time (estimated; files aren't changed).` : ''}</div>
    <div class="cards">${d.places.map(p => `<a class="card" style="color:inherit" href="#/place?${qs({ locality: p.locality, country: p.country, nocountry: p.country ? null : 1, title: p.locality })}"><div class="cv"><img loading="lazy" src="/thumb/${p.cover}"></div><div class="t1">${esc(p.locality)}</div><div class="t2">${esc([p.region, p.country].filter(Boolean).join(', '))} · ${fmtN(p.n)}</div></a>`).join('')}</div>`);
  loadLeaflet().then(L => placesMap(L, $('#map', v), d.points))
    .catch(() => { const el = $('#map', v); if (el) el.outerHTML = '<div class="muted small" style="margin-bottom:16px">(The map could not be loaded.)</div>'; });
}

async function pageFolders(q) {
  const path = q.get('path') || '';
  const v = view();
  const parts = path ? path.split('/') : [];
  v.innerHTML = title('Folders') + `<div class="crumbs"><a href="#/folders">Photos</a>${parts.map((x, i) => ` › <a href="#/folders?${qs({ path: parts.slice(0, i + 1).join('/') })}">${esc(x)}</a>`).join('')}</div><div class="cards" id="fc"></div>`;
  const d = await api('/api/folders?' + qs({ path }));
  if (!v.isConnected) return;   // navigated away while loading
  $('#fc', v).innerHTML = d.folders.map(f => `<a class="card" style="color:inherit" href="#/folders?${qs({ path: f.path })}"><div class="cv"><img loading="lazy" src="/thumb/${f.cover}"></div><div class="t1">▤ ${esc(f.name)}</div><div class="t2">${nItems(f.n)}</div></a>`).join('');
  if (path || d.direct) { v.insertAdjacentHTML('beforeend', d.folders.length ? '<h2 class="sec">In this folder</h2>' : ''); new Grid(v, { folder: path, direct: 1 }, { empty: d.folders.length ? 'No photos directly in this folder.' : 'Empty folder.' }); }
}

async function pageSearch(q) {
  const t = q.get('q') || '';
  $('#search').value = t;
  const v = view();
  v.innerHTML = title(`Results for “${esc(t)}”`);
  const s = await api('/api/suggest?' + qs({ q: t, explain: 1 })).catch(() => ({ people: [] }));
  if (!v.isConnected) return;   // navigated away while loading
  const ex = (s.explain || []).filter(e => e.fixed || e.means.length);
  if (ex.length) v.insertAdjacentHTML('beforeend', `<div class="explain muted small">${ex.map(e => `<span class="xchip">${e.word ? `<b>${esc(e.word)}</b>` : ''}${e.fixed ? ` → ${esc(e.fixed)}` : ''}${e.means.length ? (e.word ? ' · ' : '') + esc(e.means.join(', ')) : ''}</span>`).join('')}</div>`);
  if (s.people.length) v.insertAdjacentHTML('beforeend', `<div class="circles" style="margin-bottom:12px">${s.people.map(p => `<a class="circle" style="color:inherit" href="#/person/${p.id}"><img src="${avatar(p)}"><div>${esc(p.name || p.label)}</div></a>`).join('')}</div>`);
  new Grid(v, { q: t }, { empty: 'No results. Try a person, place, date, thing (dog, beach, receipt) or words written in a photo.' });
}

async function pageWith(q) {
  const nav0 = S.nav;
  const ids = (q.get('ids') || '').split(',').filter(Boolean);
  const ps = await getPeople();
  if (S.nav !== nav0) return;
  const names = ids.map(id => (ps.find(p => p.id === +id) || { label: 'Person ' + id }).label);
  pageGridPage(names.join(' & '), { with: ids.join(',') }, { empty: 'No photos with all of them together.' });
}

async function startScan(mode) {
  if (mode === 'rescan') {
    const ok = await confirmDialog('Rescan everything?', 'Every photo and video will be analysed again from scratch (useful after photos were rotated or the face detector improved). This takes about an hour or more.<br><br><b>Your names, confirmed faces, hidden people and answers are kept.</b> Your photos are not changed.', 'Rescan everything');
    if (!ok) return;
  }
  const r = await post('/api/scan', { mode });
  if (r.started) S.manualScan = true;   // say "Library updated" when it ends (scans the folder watcher starts end quietly)
  toast(r.started ? ({ all: 'Scanning for new photos…', cluster: 'Regrouping faces…', rescan: 'Rescanning everything…' }[mode]) : 'A scan is already running.');
  pollStatus();
}
/** the Mac app saw new files in the folder: look for them without a toast (the status pill still shows progress) */
async function quietScan() { const r = await post('/api/scan', { mode: 'all' }); if (r.started) pollStatus(); }
async function exportJSON() { toast('Exporting…'); const r = await post('/api/export'); const i = await getInfo(); toast('Saved JSON to ' + (i.export || 'export') + (r.files && r.files.length ? ' (' + r.files.length + ' files)' : '')); }
// ---- running inside the Mac app (its window talks to the app through a message handler)
let _info = null;
async function getInfo() { if (!_info) _info = await api('/api/info').catch(() => ({})); return _info; }
function inApp() { return !!(window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.app); }
function chooseFolder() { if (inApp()) window.webkit.messageHandlers.app.postMessage('chooseFolder'); }

// ------------------------------------------------------------------ search box
(function () {
  const inp = $('#search'), box = $('#suggest');
  let items = [], on = -1;
  const close = () => { box.hidden = true; on = -1; };
  const go = it => { close(); inp.blur(); location.hash = it.href; };
  const draw = s => {
    items = [];
    const sec = (t, arr) => { if (arr.length) { items.push({ h: t }); items.push(...arr); } };
    sec('Photos of', (s.combos || []).map(x => ({ img: avatar(x), round: 1, t: `${x.name} + ${x.rest}`, sub: nItems(x.n, 'photo'), href: '#/search?' + qs({ q: x.q }) })));
    sec(s.fuzzy_people ? 'Did you mean' : 'People', s.people.map(p => ({ img: avatar(p), round: 1, t: p.name || p.label, sub: fmtN(p.nfiles) + ' photos', href: '#/person/' + p.id })));
    sec('Places', s.places.map(p => ({ img: '/thumb/' + p.cover, t: p.locality, sub: [p.country, fmtN(p.n)].filter(Boolean).join(' · '), href: '#/place?' + qs({ locality: p.locality, country: p.country, nocountry: p.country ? null : 1, title: p.locality }) })));
    sec('Dates', s.dates.map(d => ({ ic: '📅', t: d.label, href: '#/photos-of?' + qs({ year: d.year, month: d.month, title: d.label }) })));
    sec('Folders', s.folders.map(f => ({ ic: '▤', t: f.path.split('/').pop(), sub: f.path, href: '#/folders?' + qs({ path: f.path }) })));
    sec('Things', (s.things || []).map(x => ({ img: '/thumb/' + x.cover, t: thingName(x.label), sub: nItems(x.n, 'photo'), href: '#/thing?' + qs({ label: x.label }) })));
    if (s.text_hits) sec('Text in photos', [{ ic: '¶', t: `Photos with the words “${inp.value.trim()}”`, sub: nItems(s.text_hits, 'photo'), href: '#/search?' + qs({ q: inp.value.trim() }) }]);
    items.push({ ic: '⌕', t: `Search for “${inp.value.trim()}”`, href: '#/search?' + qs({ q: inp.value.trim() }) });
    box.innerHTML = items.map((x, i) => x.h ? `<div class="sh">${esc(x.h)}</div>` : `<div class="si" data-i="${i}">${x.img ? `<img src="${x.img}" style="border-radius:${x.round ? '50%' : '8px'}">` : `<span class="ph">${x.ic}</span>`}<div><div>${esc(x.t)}</div>${x.sub ? `<div class="muted small">${esc(x.sub)}</div>` : ''}</div></div>`).join('');
    box.hidden = false; on = -1;
  };
  const fetchS = debounce(async () => {
    const t = inp.value.trim(); if (!t) return close();
    try { const s = await api('/api/suggest?' + qs({ q: t })); if (inp.value.trim() === t && document.activeElement === inp) draw(s); } catch (e) { }
  }, 140);
  inp.addEventListener('input', fetchS);
  inp.addEventListener('focus', () => { if (inp.value.trim()) fetchS(); });
  inp.addEventListener('blur', () => setTimeout(close, 150));
  box.addEventListener('mousedown', e => { const d = e.target.closest('.si'); if (d) { e.preventDefault(); go(items[+d.dataset.i]); } });
  inp.addEventListener('keydown', e => {
    const sel = items.map((x, i) => x.h ? -1 : i).filter(i => i >= 0);
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault(); if (!sel.length) return;
      const k = sel.indexOf(on); on = sel[(k + (e.key === 'ArrowDown' ? 1 : -1) + sel.length + (k < 0 && e.key === 'ArrowUp' ? 1 : 0)) % sel.length];
      $$('.si', box).forEach(d => d.classList.toggle('on', +d.dataset.i === on));
    } else if (e.key === 'Enter') {
      const t = inp.value.trim(); if (!t) return;
      if (on >= 0 && items[on]) go(items[on]); else { close(); inp.blur(); location.hash = '#/search?' + qs({ q: t }); }
    } else if (e.key === 'Escape') { close(); inp.blur(); }
  });
})();

// ------------------------------------------------------------------ status, settings menu
let pollT, wasRunning = false;
async function pollStatus() {
  clearTimeout(pollT);
  let st;
  try { st = await api('/api/status' + (S.seenId != null ? '?since=' + S.seenId : '')); } catch (e) { $('#scanText').textContent = 'App not running'; $('#scanPill').classList.remove('running'); pollT = setTimeout(pollStatus, 5000); return; }
  const pill = $('#scanPill'), txt = $('#scanText');
  pill.classList.toggle('running', !!st.running);
  const bar = $('.pbar', pill), pct = st.running && st.total ? Math.max(0, Math.min(100, 100 * st.done / st.total)) : null;
  bar.hidden = pct == null;
  if (pct != null) $('i', bar).style.width = pct.toFixed(1) + '%';
  if (st.running) {
    const eta = st.eta ? ` · ${st.eta > 3600 ? Math.round(st.eta / 360) / 10 + ' h' : Math.max(1, Math.round(st.eta / 60)) + ' min'} left` : '';
    txt.textContent = `${st.phase || 'Scanning'}${st.total ? ` ${fmtN(st.done)} / ${fmtN(st.total)}` : ''}${eta}`;
  } else txt.textContent = '';
  if (window.onScanStatus) window.onScanStatus(st, pct);   // Settings › Library draws its own bar
  if (S.seenId == null) S.seenId = st.last_id;
  if (!st.running && st.last_id > S.seenId) { S.seenId = st.last_id; if (st.added) newPhotosArrived(st.added); }
  if (wasRunning && !st.running) {
    peopleChanged(); refreshStats();
    if (S.manualScan && !st.added) toast('Library updated', 'Refresh', () => route());
    S.manualScan = false;
  }
  const dn = st.dupe_notice;   // new photos that are copies of ones already in the library (shown once)
  if (dn && dn.at > (+localStorage.fgDupeSeen || 0)) {
    localStorage.fgDupeSeen = dn.at;
    const msg = dn.n === 1 ? '1 new photo is a copy of one you already have' : `${fmtN(dn.n)} new photos are copies of ones you already have`;
    setTimeout(() => toast(msg, 'Review', () => location.hash = '#/cleanup?tab=dupes'), wasRunning ? 4000 : 0);
    if (inApp() && document.hidden !== false) window.webkit.messageHandlers.app.postMessage('notify:' + JSON.stringify({ id: 'dupes-' + Math.round(dn.at), title: 'Duplicate photos imported', body: msg + '. Review them in Clean up.', hash: '#/cleanup?tab=dupes' }));
  }
  wasRunning = !!st.running;
  pollT = setTimeout(pollStatus, st.running ? 3000 : 20000);
}
$('#scanPill').onclick = () => location.hash = '#/settings';
// new photos landed in the folder (the Mac app watches it and scans by itself): show them without a Refresh click.
// At the top of Photos or Recently added, with nothing open or selected, the page simply reloads; anywhere else a toast offers them.
function newPhotosArrived(n) {
  const msg = n === 1 ? '1 new photo added' : `${fmtN(n)} new photos added`;
  refreshStats(); setTimeout(refreshStats, 4000);   // (the server's counts refresh a moment after the scan ends)
  const idle = ['photos', 'recent'].includes(S.route) && scrollY < 200 && $('#viewer').hidden && $('#modal').hidden && !S.grids.some(g => g.sel && g.sel.size);
  if (idle) { route(); toast(msg, 'See all', () => location.hash = '#/recent'); }
  else toast(msg, 'View', () => location.hash = '#/recent');
}
async function refreshStats() {
  try {
    const s = await api('/api/stats'); S.stats = s;
    [$('#reviewBadge'), $('#reviewBadge2')].forEach(b => { b.hidden = !s.review; b.textContent = s.review > 999 ? '999+' : s.review; });
    $('#sideStats').textContent = `${nItems(s.photos, 'photo')} · ${fmtN(s.videos)} videos · ${fmtN(s.people)} people`;
  } catch (e) { }
}
$('#settingsBtn').onclick = e => showMenu(e.currentTarget, [
  ...(inApp() ? [['Change photos folder…', chooseFolder]] : []),
  ['Scan for new photos', () => startScan('all')],
  ['Rescan everything…', () => startScan('rescan')],
  ['Regroup faces', () => startScan('cluster')],
  '-',
  [(autoplayOn() ? '✓ ' : '') + 'Play videos while scrolling', () => { savePref('autoplay', autoplayOn() ? '0' : '1'); S.grids.forEach(g => g.playVisible()); }],
  ['Appearance…', () => window.openAppearance && openAppearance()],
  ['Settings', () => location.hash = '#/settings'],
  ['Show & hide people', () => location.hash = '#/people?edit=1'],
  ['Backups (names, albums, answers…)', () => location.hash = '#/settings?s=bk'],
  ['Save edited photos as a .zip…', backupEdits],
  ['Export JSON', exportJSON],
]);
$('#menuBtn').onclick = () => document.body.classList.toggle(innerWidth <= 900 ? 'navopen' : 'noside');

// ------------------------------------------------------------------ keyboard
document.addEventListener('keydown', e => {
  const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName);
  if (!$('#modal').hidden) { if (e.key === 'Escape') $('#modal')._close(); return; }
  if (!$('#menu').hidden && e.key === 'Escape') { $('#menu').hidden = true; return; }
  // shortcuts are plain keys: Cmd/Ctrl/Alt combinations (Cmd+F, Cmd+N, …) belong to the browser
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;   // works with Caps Lock on too
  if (!$('#viewer').hidden) {
    if (typing) { if (e.key === 'Escape') { document.activeElement.blur(); V.pick = null; drawBoxes(); renderPanel(); } return; }
    if (e.key === 'Escape' && slideT) { slideshow(false); return; }
    if (e.key === 'Escape' && $('.v-media .frame.zoomed')) { setZoom(1); return; }
    if (key === 'z') { setZoom(zNow() > 1 ? 1 : 2.5); return; }
    if (e.key === '+' || e.key === '=' || e.key === '-') { setZoom(zNow() * (e.key === '-' ? 1 / 1.25 : 1.25)); return; }
    if (e.key === ' ' && (V.grid.items[V.idx] || {}).kind === 'video') { const v = $('.v-media video'); if (v) { e.preventDefault(); v.paused ? v.play() : v.pause(); } return; }
    if (e.key === 'Escape') { if (V.pick || V.drawing) { V.pick = null; V.drawing = false; const fr = $('.v-media .frame'); if (fr) fr.classList.remove('drawing'); drawBoxes(); renderPanel(); } else closeViewer(); }
    else if (e.key === 'ArrowLeft') step(-1);
    else if (e.key === 'ArrowRight') step(1);
    else if (key === 'i') $('#vInfo').click();
    else if (key === 'e' && e.shiftKey) $('#vEdit').click();
    else if (key === 'e') $('#vEditPhoto').click();
    else if (key === 'f') $('#vFav').click();
    else if (key === 'l' && V.playLive) V.playLive();
    return;
  }
  if (typing) return;
  if (e.key === '/') { e.preventDefault(); $('#search').focus(); return; }
  if (e.key === '?') { showKeys(); return; }
  if (e.key === 'Escape' && S.selection) { S.selection.onClear(); return; }
  if (S.route.startsWith('review') && R.hist.length && (e.key.toLowerCase() === 'b' || e.key === 'Backspace' || (e.key.toLowerCase() === 'z' && (e.metaKey || e.ctrlKey)))) { e.preventDefault(); goBack(); return; }
  if (S.route.startsWith('review') && R.cur && R.cur.type !== 'done') {
    const k = { y: 'yes', n: 'no', s: 'skip', x: 'ignore' }[e.key.toLowerCase()];
    if (k && (k !== 'ignore' || R.cur.type === 'face')) answer(k);
  }
});

function showKeys() {
  const k = (keys, what) => `<tr><td>${keys.map(x => `<kbd>${x}</kbd>`).join(' ')}</td><td>${what}</td></tr>`;
  modal(`<h3>Keyboard shortcuts</h3><table class="keys">
    ${k(['/'], 'Search')}${k(['?'], 'This list')}${k(['Esc'], 'Close / clear selection')}
    <tr><td colspan="2" class="muted small" style="padding-top:12px">Photo viewer</td></tr>
    ${k(['←', '→'], 'Previous / next')}${k(['I'], 'Info')}${k(['E'], 'Edit photo')}${k(['Shift', 'E'], 'Name faces')}${k(['F'], 'Favorite')}${k(['⌫'], 'Move to Recently deleted')}${k(['Esc'], 'Close the photo')}${k(['Z'], 'Zoom (or double-click)')}${k(['+', '/', '−'], 'Zoom in / out (or scroll)')}${k(['Space'], 'Play / pause video')}${k(['L'], 'Play Live Photo')}
    <tr><td colspan="2" class="muted small" style="padding-top:12px">Is this them?</td></tr>
    ${k(['Y'], 'Yes')}${k(['N'], 'No')}${k(['S'], 'Not sure')}${k(['X'], 'Not a face')}
    <tr><td colspan="2" class="muted small" style="padding-top:12px">Photos</td></tr>
    ${k(['Shift', 'click'], 'Select a range')}${k(['⌘', '+', '/', '−'], 'Bigger / smaller photos (⌘0 resets)')}</table>
    <div class="actions"><button class="btn filled" data-x>Close</button></div>`, (card, close) => $('[data-x]', card).onclick = close);
}

// ------------------------------------------------------------------ router
let navId = 0;
async function route() {
  const nav0 = S.nav = ++navId;   // pages compare against S.nav (or check v.isConnected) after every await
  destroyGrids();
  if (!$('#modal').hidden) $('#modal')._close();
  $('#menu').hidden = true;
  $('#scrubber').hidden = true; document.body.classList.remove('has-scrubber', 'navopen');
  const hash = location.hash.replace(/^#\/?/, '') || 'photos';
  const [path, query] = hash.split('?');
  const q = new URLSearchParams(query || '');
  const seg = path.split('/');
  S.route = path;
  const nav = { trips: 'explore', album: 'albums', person: 'people', place: 'places', 'photos-of': 'explore', with: 'people', unassigned: 'people' }[seg[0]] || seg[0];
  $$('#side a').forEach(a => a.classList.toggle('active', a.dataset.nav === nav));
  if (seg[0] !== 'search') $('#search').value = '';
  const keep = S.restoreScroll;
  if (keep == null) scrollTo(0, 0);
  { const old = view(), fresh = old.cloneNode(false); old.replaceWith(fresh); }   // a fresh page container: a slow page from an earlier route writes into the discarded one
  try {
    switch (seg[0]) {
      case 'photos': return await pagePhotos();
      case 'explore': return await pageExplore();
      case 'people': return await pagePeople(q);
      case 'person': if (!+seg[1]) { location.hash = '#/people'; return; }
        return seg[2] === 'faces' ? await pageFaces(+seg[1]) : await pagePerson(+seg[1]);
      case 'unassigned': return await pageFaces(null);
      case 'review': return await pageReview(q);
      case 'places': return await pagePlaces(q);
      case 'place': return await pageGridPage(q.get('title') || 'Place', { place: q.get('place'), locality: q.get('locality'), country: q.get('country'), nocountry: q.get('nocountry') });
      case 'videos': return await pageGridPage('Videos', { kind: 'video' }, { empty: 'No videos.', scrubber: true });
      case 'albums': return await pageAlbums();
      case 'trips': return await pageTrips();
      case 'album': return await pageAlbum(+seg[1]);
      case 'favorites': return await pageGridPage('Favorites', { fav: 1 }, { scrubber: true, empty: 'No favorites yet. Open a photo and press ☆ (or F), or select photos › Favorite.', selActions: (ids, g) => [{ label: 'Remove from favorites', primary: true, fn: async () => { await post('/api/favorite', { files: ids, on: false }); g.removeIds(ids); toast(`Removed ${ids.length} from Favorites`); } }] });
      case 'folders': return await pageFolders(q);
      case 'trash': return await pageTrash();
      case 'life': return typeof pageLife === 'function' ? await pageLife(q) : null;
      case 'constellation': return typeof pageConstellation === 'function' ? await pageConstellation(q) : null;
      case 'wall': return typeof pageWall === 'function' ? await pageWall(q) : null;
      case 'cleanup': return typeof pageCleanup === 'function' ? await pageCleanup(q) : null;
      case 'search': return await pageSearch(q);
      case 'thing': { const lb = q.get('label') || decodeURIComponent(seg[1] || ''); if (!lb) { location.hash = '#/explore'; return; }
        return await pageGridPage(thingName(lb), lb === 'documents' ? { q: 'documents' } : { label: lb }); }
      case 'with': return await pageWith(q);
      case 'like': return await pageGridPage('Looks like this', { like: q.get('id') }, { flat: true, head: `<div class="muted small" style="margin:-6px 0 12px;display:flex;gap:10px;align-items:center"><img src="/thumb/${+q.get('id')}" style="height:48px;border-radius:6px"> Most similar first: same place, scene, objects or colours.</div>`, empty: 'No similar photos found yet. They appear after the next scan (⚙ › Scan for new photos).' });
      case 'photos-of': {
        const qq = {}; ['year', 'month', 'day', 'onthisday', 'after', 'before', 'asc', 'place'].forEach(k => { if (q.get(k)) qq[k] = q.get(k); });
        return await pageGridPage(q.get('title') || 'Photos', qq);
      }
      case 'about': location.replace('#/settings' + (query ? '?' + query : '')); return;
      default: if (PAGES[seg[0]]) return await PAGES[seg[0]](q, seg); location.hash = '#/photos';
    }
  } catch (e) {
    if (nav0 !== S.nav) return;
    view().innerHTML = `<div class="empty">Could not load this page: ${esc(e.message)}<br><br><button class="btn" onclick="route()">Try again</button></div>`;
  }
}
addEventListener('hashchange', () => { if (typeof ED !== 'undefined' && ED.isOpen()) ED.close();   // asks before discarding unsaved edits
  if (!$('#viewer').hidden) { V.dirty = false; closeViewer(); } route(); });

// first page: after every script (smart.js, files.js, cleanup.js…) has loaded, so their pages exist
if (document.readyState === 'loading') addEventListener('DOMContentLoaded', () => route()); else route();
pollStatus();
refreshStats();
