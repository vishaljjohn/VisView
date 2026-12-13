/* Smart features: search by description and by photo (on-device image model), search history,
   and the "Smart features" settings (turning on search by description and AI editing, which download models). */
'use strict';

const SM = { status: null };
async function smartStatus(force) {
  if (!SM.status || force) SM.status = await api('/api/smart/status').catch(() => null);
  return SM.status;
}

// ------------------------------------------------------------ search history (recent + pinned)
const HIST_KEY = 'fg.searchHistory';
function searchHistory() { try { return JSON.parse(localStorage[HIST_KEY] || '[]'); } catch (e) { return []; } }
function saveHistory(list) { localStorage[HIST_KEY] = JSON.stringify(list.slice(0, 40)); }
function rememberSearch(q) {
  q = (q || '').trim(); if (!q) return;
  const list = searchHistory(), old = list.find(x => x.q === q);
  const rest = list.filter(x => x.q !== q);
  saveHistory([{ q, pin: old ? old.pin : false, t: Date.now() }, ...rest]);
}
function showRecent() {
  const box = $('#searchWrap'), inp = $('#search');
  let pop = $('#recentPop');
  const list = searchHistory();
  if (inp.value.trim() || !list.length) { if (pop) pop.remove(); return; }
  if (!pop) { pop = h('div', 'recent-pop'); pop.id = 'recentPop'; box.appendChild(pop); }
  const pinned = list.filter(x => x.pin), recent = list.filter(x => !x.pin).slice(0, 8);
  const row = x => `<div class="rp-item" data-q="${esc(x.q)}"><span class="rp-ic">${x.pin ? '★' : '↺'}</span><span class="rp-q">${esc(x.q)}</span>
    <button class="rp-pin" title="${x.pin ? 'Unpin' : 'Pin'}">${x.pin ? '★' : '☆'}</button><button class="rp-x" title="Remove">✕</button></div>`;
  pop.innerHTML = (pinned.length ? `<div class="rp-h">Pinned</div>${pinned.map(row).join('')}` : '') +
    (recent.length ? `<div class="rp-h">Recent <button class="rp-clear">Clear</button></div>${recent.map(row).join('')}` : '') +
    `<div class="rp-tip muted small">Tip: drop or paste a photo here to find ones like it</div>`;
  pop.onmousedown = e => e.preventDefault();   // keep focus in the box
  pop.onclick = e => {
    const it = e.target.closest('.rp-item');
    if (e.target.closest('.rp-clear')) { saveHistory(searchHistory().filter(x => x.pin)); return showRecent(); }
    if (!it) return;
    const q = it.dataset.q, all = searchHistory();
    if (e.target.closest('.rp-x')) { saveHistory(all.filter(x => x.q !== q)); return showRecent(); }
    if (e.target.closest('.rp-pin')) { saveHistory(all.map(x => x.q === q ? { ...x, pin: !x.pin } : x)); return showRecent(); }
    pop.remove(); location.hash = '#/search?' + qs({ q });
  };
}

// ------------------------------------------------------------ search with a photo (drop, paste, or a cropped part)
async function searchWithImage(blob, label) {
  if (!blob || !/^image\//.test(blob.type || 'image/jpeg')) return;
  const st = await smartStatus();
  if (!st || !st.search.installed) { offerSearchInstall('To find photos that look like this one, turn on search by description first.'); return; }
  toast('Searching with that photo…');
  const r = await fetch('/api/smart/upload', { method: 'POST', headers: { 'Content-Type': blob.type || 'image/jpeg' }, body: blob }).then(x => x.json()).catch(() => ({ error: 'Could not reach the app' }));
  if (r.id) location.hash = '#/search?' + qs({ img: r.id, label: label || '' });
  else toast(r.error || 'Could not use that image');
}
function setupImageDrop() {
  const isFiles = e => e.dataTransfer && [...e.dataTransfer.types].includes('Files');
  let hint = null;
  addEventListener('dragover', e => {
    if (!isFiles(e) || (typeof ED !== 'undefined' && ED.isOpen())) return;
    e.preventDefault();
    if (!hint) { hint = h('div', 'drop-hint', '<div>Drop a photo to find similar ones</div>'); document.body.appendChild(hint); }
  });
  addEventListener('dragleave', e => { if (hint && (e.clientX <= 0 || e.clientY <= 0 || e.clientX >= innerWidth || e.clientY >= innerHeight)) { hint.remove(); hint = null; } });
  const unhint = () => { if (hint) { hint.remove(); hint = null; } };
  addEventListener('dragend', unhint);
  addEventListener('keydown', e => { if (e.key === 'Escape') unhint(); });
  addEventListener('drop', e => {
    if (hint) { hint.remove(); hint = null; }
    if (!isFiles(e) || (typeof ED !== 'undefined' && ED.isOpen())) return;
    const f = [...e.dataTransfer.files].find(x => /^image\//.test(x.type));
    if (!f) return;
    e.preventDefault();
    searchWithImage(f, f.name);
  });
  addEventListener('paste', e => {
    if (typeof ED !== 'undefined' && ED.isOpen()) return;
    const inField = /INPUT|TEXTAREA/.test((document.activeElement || {}).tagName) && document.activeElement.id !== 'search';
    if (inField) return;
    const it = [...(e.clipboardData || {}).items || []].find(x => /^image\//.test(x.type));
    if (!it) return;
    e.preventDefault();
    searchWithImage(it.getAsFile(), 'Pasted image');
  });
}

// ------------------------------------------------------------ results page: best match first, strictness, sort
// eslint-disable-next-line no-global-assign
pageSearch = async function (q) {
  const t = q.get('q') || '', img = q.get('img'), v = view(), nav0 = S.nav;
  const st = await smartStatus();
  if (nav0 !== S.nav) return;
  const smart = st && st.search && st.search.installed;
  $('#search').value = img ? '' : t;
  if (t) rememberSearch(t);
  const strict = q.get('strict') || localStorage.fgStrict || 'balanced', sort = q.get('sort') || 'best';
  const set = (k, v) => { const n = new URLSearchParams(q); n.set(k, v); if (k === 'strict') localStorage.fgStrict = v; location.hash = '#/search?' + n.toString(); };
  const seg = (k, cur, opts) => `<div class="seg" data-k="${k}">${opts.map(([v, l, tip]) => `<button class="${v === cur ? 'on' : ''}" data-v="${v}" title="${esc(tip || '')}">${l}</button>`).join('')}</div>`;
  const head = (img ? `<span class="qimg"><img src="/api/smart/img/${esc(img)}" alt=""></span> Photos like this` : `Results for “${esc(t)}”`) +
    ' <span class="sr-count muted" id="srCount"></span>';
  v.innerHTML = title(head, smart ? seg('sort', sort, [['best', 'Best match'], ['newest', 'Newest'], ['oldest', 'Oldest']]) +
    seg('strict', strict, [['strict', 'Strict', 'Only close matches'], ['balanced', 'Balanced'], ['loose', 'Loose', 'Show more, less exact matches']]) : '');
  $$('.seg', v).forEach(s => s.onclick = e => { const b = e.target.closest('button'); if (b) set(s.dataset.k, b.dataset.v); });
  if (t) {
    const s = await api('/api/suggest?' + qs({ q: t, explain: 1 })).catch(() => ({ people: [] }));
    if (!v.isConnected) return;
    const ex = (s.explain || []).filter(e => e.fixed || e.means.length);
    if (ex.length) v.insertAdjacentHTML('beforeend', `<div class="explain muted small">${ex.map(e => `<span class="xchip">${e.word ? `<b>${esc(e.word)}</b>` : ''}${e.fixed ? ` → ${esc(e.fixed)}` : ''}${e.means.length ? (e.word ? ' · ' : '') + esc(e.means.join(', ')) : ''}</span>`).join('')}</div>`);
    if (s.people && s.people.length) v.insertAdjacentHTML('beforeend', `<div class="circles" style="margin-bottom:12px">${s.people.map(p => `<a class="circle" style="color:inherit" href="#/person/${p.id}"><img src="${avatar(p)}"><div>${esc(p.name || p.label)}</div></a>`).join('')}</div>`);
  }
  // filter chips: combine freely with the words (and with each other); each one is just a URL parameter
  const F = { kind: q.get('kind'), fav: q.get('fav'), faces: q.get('faces'), year: q.get('year'), person: q.get('person') };
  const setF = (k, val) => { const n = new URLSearchParams(q); if (val == null || val === '') n.delete(k); else n.set(k, val); location.hash = '#/search?' + n.toString(); };
  const people = F.person ? await getPeople() : [];
  if (!v.isConnected) return;
  const pName = F.person && ((people.find(p => p.id === +F.person) || {}).name || 'Person');
  const chips = h('div', 'fchips');
  chips.innerHTML = [
    ['kind', 'photo', '🖼 Photos'], ['kind', 'video', '▶ Videos'], ['fav', '1', '☆ Favorites'],
    ['faces', '1', '☺ With people'], ['faces', '0', '⛰ No people'],
  ].map(([k, val, l]) => `<button class="fchip${F[k] === val ? ' on' : ''}" data-k="${k}" data-v="${val}">${l}</button>`).join('') +
    `<button class="fchip${F.year ? ' on' : ''}" data-menu="year">📅 ${esc(F.year) || 'Year'} ▾</button>` +
    `<button class="fchip${F.person ? ' on' : ''}" data-menu="person">👤 ${F.person ? esc(pName) : 'Person'} ▾</button>` +
    (Object.values(F).some(x => x) ? '<button class="fchip clear" data-clear="1">✕ Clear filters</button>' : '');
  v.appendChild(chips);
  chips.onclick = async e => {
    const b = e.target.closest('.fchip'); if (!b) return;
    if (b.dataset.clear) { const n = new URLSearchParams(q); Object.keys(F).forEach(k => n.delete(k)); location.hash = '#/search?' + n.toString(); return; }
    if (b.dataset.k) return setF(b.dataset.k, F[b.dataset.k] === b.dataset.v ? null : b.dataset.v);
    if (b.dataset.menu === 'year') {
      const ys = await api('/api/years');
      showMenu(b, [...(F.year ? [['Any year', () => setF('year', null)], '-'] : []), ...ys.filter(y => y.y).map(y => [`${y.y}  (${fmtN(y.n)})`, () => setF('year', y.y)])]);
    } else {
      if (F.person) return setF('person', null);
      const p = await pickPerson('Only photos with…'); if (p && p.id) setF('person', p.id);
    }
  };
  if (img) {
    const box = h('div', 'facefind'); v.appendChild(box);
    api('/api/smart/faces/' + encodeURIComponent(img)).then(r => drawFoundFaces(box, img, r.faces || [])).catch(() => {});
  }
  const query = smart ? { strict, sort: sort === 'best' ? '' : sort } : {};
  if (t) query.q = t;
  if (img) query.img = img;
  if (smart && sort === 'oldest') query.asc = 1;
  Object.entries(F).forEach(([k, val]) => { if (val) query[k] = val; });
  // how many photos matched, next to the title (filled in once the first page arrives)
  const onLoad = g => { const n = $('#srCount', v); if (n && g.total != null) n.textContent = g.total ? '· ' + fmtN(g.total) + (g.total === 1 ? ' match' : ' matches') : ''; };
  const grid = new Grid(v, query, smart ? { flat: sort === 'best', onLoad, empty: 'No matches. Try <b>Loose</b>, other words, or a person, place or date.' } : { onLoad, empty: 'No results. Try a person, place, date, thing (dog, beach, receipt) or words written in a photo.' });
  if (!smart && st && st.search && !st.search.installed && !localStorage.fgNoSearchOffer) {
    $('.ptitle', v).insertAdjacentHTML('afterend', `<div class="smart-offer"><b>Search by description</b> — find “dog on a beach” or “birthday cake” even when nothing is labelled.
      <button class="btn filled" id="soOn">Turn on</button><button class="btn" id="soNo">Not now</button></div>`);
    $('#soOn', v).onclick = () => { location.hash = '#/settings?s=ai'; };
    $('#soNo', v).onclick = () => { localStorage.fgNoSearchOffer = '1'; $('.smart-offer', v).remove(); };
  }
  return grid;
};

// faces in a dropped photo → the people they look like ("Is this Sam?"), and photos with all of them
function drawFoundFaces(box, img, faces) {
  if (!faces.length) return;
  const crop = f => { const [x, y, w, hh] = f.box, pw = Math.max(w, .01), ph = Math.max(hh, .01);
    return `background-image:url('/api/smart/img/${esc(img)}');background-size:${100 / pw}% ${100 / ph}%;background-position:${pw < 1 ? x / (1 - pw) * 100 : 0}% ${ph < 1 ? y / (1 - ph) * 100 : 0}%`; };
  const sure = [];
  box.innerHTML = `<div class="ff-title">People in this photo</div><div class="ff-row">${faces.map(f => {
    const m = f.matches[0];
    if (m && m.sure) sure.push(m.id);
    return `<div class="ff-face"><span class="ff-crop" style="${crop(f)}"></span>${m
      ? `<span class="ff-arrow">→</span><a class="ff-who" href="#/person/${m.id}"><img src="${avatar(m)}"><span><b>${m.sure ? '' : 'Maybe '}${esc(m.name || m.label)}${m.sure ? '' : '?'}</b><small>${fmtN(m.nfiles)} photos</small></span></a>${(m.sure ? [] : f.matches.slice(1)).map(o => `<a class="ff-alt" href="#/person/${o.id}" title="${esc(o.name || o.label)}"><img src="${avatar(o)}"></a>`).join('')}`
      : '<span class="muted small">Not anyone the app knows yet</span>'}</div>`; }).join('')}</div>`;
  const ids = [...new Set(sure)];
  if (ids.length > 1) box.insertAdjacentHTML('beforeend', `<a class="btn" href="#/with?${qs({ ids: ids.join(',') })}">Photos with all ${ids.length} of them</a>`);
}

// ------------------------------------------------------------ Smart features (in Settings)
function offerSearchInstall(why) {
  confirmDialog('Turn on search by description?', `${why ? esc(why) + '<br><br>' : ''}This downloads Apple's MobileCLIP image model (about 300 MB) once, then the app learns what's in each photo on this Mac (a few minutes). Nothing is uploaded; your photos are only read.`, 'Download & turn on')
    .then(ok => { if (ok) installSearch(); });
}
async function installSearch() {
  await post('/api/smart/search/install', {});
  toast('Downloading the search model…');
  watchSmart();
}
let _smartT = null;
function watchSmart() {
  clearTimeout(_smartT);
  _smartT = setTimeout(async () => {
    const st = await smartStatus(true);
    if (!st) return;
    const el = $('#smartPanel');
    if (el) renderSmartPanel(el, st);
    const s = st.search, e = st.edit;
    const busy = (s.download && s.download.running) || s.indexing || e.installing;
    if (busy) watchSmart();
    else if (s.installed && s.indexed && !SM.toldReady) { SM.toldReady = true; }
  }, 1500);
}
function bar(pct) { return `<div class="sm-bar"><i style="width:${Math.max(2, Math.min(100, pct || 0))}%"></i></div>`; }
function renderSmartPanel(el, st) {
  const s = st.search, e = st.edit, dl = s.download || {};
  const inst = e.install || {};
  let sHtml;
  if (!s.installed) {
    sHtml = dl.running ? `${esc(dl.phase || 'Downloading…')} ${bar(dl.pct)}` :
      `${dl.error ? `<div class="err">${esc(dl.error)}</div>` : ''}<button class="btn filled" id="smSearchOn">Turn on (downloads about ${s.mb || 300} MB)</button>`;
  } else {
    const pct = s.total ? Math.round(s.indexed * 100 / s.total) : 0;
    sHtml = s.indexing || s.indexed < s.total * 0.98 ? `Learning what's in your photos: ${fmtN(s.indexed)} of ${fmtN(s.total)} ${bar(pct)}${!s.indexing ? '<button class="btn" id="smReindex">Continue</button>' : ''}`
      : `<span class="ok">On</span> · ${fmtN(s.indexed)} photos understood. Try “sunset at the beach”, “cake with candles”, <code>beach + sunset - people</code>, or drop a photo on the window.`;
  }
  let eHtml;
  if (st.mac_only) eHtml = '<span class="muted small">Uses Apple\'s frameworks, so it is in the Mac version only.</span>';
  else if (e.ready) eHtml = `<span class="ok">Installed</span> · open a photo › Edit › <b>AI</b>. <button class="btn" id="smAiRemove">Uninstall AI editing${e.size_gb ? ` (frees ${e.size_gb} GB)` : ''}</button>`;
  else if (e.installing) eHtml = `${esc(inst.phase || 'Installing…')} ${bar(inst.pct)} <button class="btn" id="smAiCancel">Cancel</button>`;
  else eHtml = `${inst.error ? `<div class="err">${esc(inst.error)}</div>` : ''}<button class="btn filled" id="smAiOn">Install AI editing</button>
    <span class="muted small">Downloads FLUX.2 Klein 4B: about 16 GB once, about 10 GB kept (needs about 26 GB free while installing). ${e.free_gb != null ? fmtN(e.free_gb) + ' GB free on this Mac.' : ''}</span>`;
  const cut = st.mac_only ? `<div class="sm-row"><div class="sm-t"><b>Text in photos</b><div class="muted small">Find photos by the words in them: signs, screenshots, notes, receipts. PaddleOCR (PP-OCRv5), on this computer.</div></div><div class="sm-c" id="smOcr">…</div></div><div class="sm-row"><div class="sm-t"><b>Search in any language</b><div class="muted small">Describe photos in Spanish, German, Japanese, Hindi and 50+ other languages (“perro en la playa”). A multilingual model that works with the search index you already have, on this computer.</div></div><div class="sm-c" id="smMclip">…</div></div><div class="sm-row"><div class="sm-t"><b>Select subject &amp; people</b><div class="muted small">One click selects the person or thing in a photo in the editor (to cut it out, or brighten just them). Open ISNet and U²-Net models, on this computer.</div></div><div class="sm-c" id="smCut">…</div></div>` : '';
  el.innerHTML = `${cut}
    <div class="sm-row"><div class="sm-t"><b>Search by description</b><div class="muted small">Find photos by what's in them, or by dropping in a photo. ${s.engine ? 'OpenAI CLIP' : 'Apple MobileCLIP'}, on this computer.${s.engine ? '' : ' Type in any language you have added under System Settings › General › Language &amp; Region › Translation Languages: the words are translated on this Mac (macOS 26 or later).'}</div></div><div class="sm-c">${sHtml}</div></div>
    <div class="sm-row"><div class="sm-t"><b>AI editing</b><div class="muted small">Describe a change (“make it sunset”, “remove the people in the back”), restore old photos. Runs on this Mac; slower than the other tools (about 20–60 s per result).</div></div><div class="sm-c">${eHtml}</div></div>`;
  const on = (id, fn) => { const b = $('#' + id, el); if (b) b.onclick = fn; };
  on('smSearchOn', installSearch);
  if (st.mac_only) { drawCut(); drawPack('ocr', '#smOcr', 'Installed · the next scan reads the text in your photos; search finds it.'); drawPack('mclip', '#smMclip', 'Installed · search understands other languages now.'); }
  on('smReindex', async () => { await post('/api/smart/search/reindex', {}); watchSmart(); });
  on('smAiOn', async () => {
    const ok = await confirmDialog('Install AI editing?', 'This downloads about 16 GB (FLUX.2 Klein 4B and its own Python), keeps a compact 10 GB copy, and can take 20+ minutes on a fast connection. You can keep using the app meanwhile. It can be removed again here.', 'Install');
    if (ok) { await post('/api/ai/install', {}); watchSmart(); }
  });
  on('smAiCancel', async () => { await post('/api/ai/install/cancel', {}); watchSmart(); });
  on('smAiRemove', async () => { const st = await smartStatus(true); const gb = st && st.edit && st.edit.size_gb;
    if (await confirmDialog('Uninstall AI editing?', `Frees ${gb ? gb + ' GB' : 'about 10 GB'} by deleting only the AI model and the Python it runs on.<br><br><b>Kept:</b> all your photos and videos, every edited photo (including AI edits — they still open and can be changed), albums, names and search.<br><br>You can install it again any time from here.`, 'Uninstall', true)) { await post('/api/ai/remove', {}); watchSmart(); } });
}
/** Windows/Linux: a model pack's Install button (plugins/facemodels.py) */
function drawPack(pack, sel, doneText) {
  api('/api/' + pack + 'models').then(r => {
    const el = $(sel); if (!el || !r) return;
    const d = r.download || {};
    el.innerHTML = r.installed ? `<span class="ok">Installed</span> · ${esc(doneText)}`
      : `${d.error ? `<div class="err">${esc(d.error)}</div>` : ''}${d.running ? `Downloading… ${bar(d.pct)}` : `<button class="btn filled" data-go="1">Install (about ${r.mb} MB)</button>`}`;
    const b = el.querySelector('[data-go]'); if (b) b.onclick = async () => { await post('/api/' + pack + 'models/install', {}); drawPack(pack, sel, doneText); };
    if (d.running) setTimeout(() => drawPack(pack, sel, doneText), 1000);
  });
}
/** Windows/Linux: the cut-out models' Install button (plugins/facemodels.py) */
function drawCut() {
  api('/api/editmodels').then(r => {
    const el = $('#smCut'); if (!el || !r) return;
    const d = r.download || {};
    el.innerHTML = r.installed ? '<span class="ok">Installed</span> · open a photo › Edit › Select subject.'
      : `${d.error ? `<div class="err">${esc(d.error)}</div>` : ''}${d.running ? `Downloading… ${bar(d.pct)}` : `<button class="btn filled" id="smCutGo">Install (about ${r.mb} MB)</button>`}`;
    const b = $('#smCutGo'); if (b) b.onclick = async () => { await post('/api/editmodels/install', {}); drawCut(); };
    if (d.running) setTimeout(drawCut, 1000);
  });
}
/** Settings › Smart features (search by description, AI editing) */
window.smartSettings = async function (box) {
  box.id = 'smartPanel';
  const st = await smartStatus(true);
  if (st && box.isConnected) renderSmartPanel(box, st);
  watchSmart();
};

// ------------------------------------------------------------ wiring
(function () {
  const inp = $('#search');
  if (inp) {
    inp.addEventListener('focus', showRecent);
    inp.addEventListener('input', showRecent);
    inp.addEventListener('blur', () => setTimeout(() => { const p = $('#recentPop'); if (p) p.remove(); }, 150));
  }
  setupImageDrop();
  smartStatus().then(st => { if (st && ((st.search.download && st.search.download.running) || st.search.indexing || st.edit.installing)) watchSmart(); });
})();

// ------------------------------------------------------------ voice search: macOS Dictation in the app, Web Speech in a browser
(() => {
  const mic = $('#micBtn'), inp = $('#search'); if (!mic) return;
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!inApp() && !SR) return;
  mic.hidden = false;
  const go = () => { const t = inp.value.trim(); if (t) location.hash = '#/search?' + qs({ q: t }); };
  mic.onclick = () => {
    inp.value = ''; inp.focus();
    if (inApp()) {
      window.webkit.messageHandlers.app.postMessage('dictate');
      toast('Speak now — press Return when done');
      return;
    }
    const r = new SR(); r.lang = navigator.language || 'en-US'; r.interimResults = true;
    mic.classList.add('on');
    r.onresult = e => { inp.value = [...e.results].map(x => x[0].transcript).join(''); };
    r.onend = () => { mic.classList.remove('on'); go(); };
    r.onerror = e => { mic.classList.remove('on'); if (e.error !== 'aborted') toast('Voice search didn\'t work: ' + e.error); };
    r.start();
  };
})();
