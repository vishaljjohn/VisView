'use strict';
// Clean up page: similar shots, screenshots, documents & receipts, blurry photos.
const CU_KINDS = [['dupes', 'Duplicates', s => s.dupes.groups], ['similar', 'Similar shots', s => s.similar.groups], ['screenshots', 'Screenshots', s => s.screenshots],
                  ['documents', 'Documents & receipts', s => s.documents], ['blurry', 'Blurry', s => s.blurry]];
let cuPoll = null;

async function pageCleanup(q) {
  clearInterval(cuPoll);
  setSelection(0);
  const v = view();
  let tab = (q && q.get('tab')) || 'similar';
  v.innerHTML = title('Clean up') + '<p class="muted cu-intro">Nothing is deleted unless you choose to. Removed items go to Recently deleted, where you can bring them back.</p><div id="cuBody"></div>';
  const body = $('#cuBody', v);
  const s = await api('/api/cleanup/summary');
  if (!s.ready || s.running) return cuNotReady(body, s, q);
  if (!(q && q.get('tab')) && s.dupes && s.dupes.groups) tab = 'dupes';   // duplicates first when there are any
  const tabs = h('div', 'cu-tabs');
  CU_KINDS.forEach(([k, label, n]) => {
    const b = h('button', 'cu-tab' + (k === tab ? ' on' : ''), esc(`${label} (${fmtN(n(s))})`));
    b.onclick = () => { location.hash = '#/cleanup?tab=' + k; };
    tabs.appendChild(b);
  });
  body.appendChild(tabs);
  const area = h('div', ''); body.appendChild(area);
  if (tab === 'similar') cuSimilar(area, s); else if (tab === 'dupes') cuDupes(area); else cuGrid(area, tab, s);
}

function cuNotReady(body, s, q) {
  body.innerHTML = `<div class="empty"><p>${s.running ? 'Checking…' : 'Your photos haven\'t been checked yet.'}</p>${s.running ? '' : '<button class="btn filled" id="cuGo">Check my photos</button>'}</div>`;
  const wait = () => { cuPoll = setInterval(async () => {
    if (!$('#cuBody')) return clearInterval(cuPoll);
    const n = await api('/api/cleanup/summary');
    if (n.ready && !n.running) { clearInterval(cuPoll); pageCleanup(q); }
  }, 3000); };
  if (s.running) wait();
  const go = $('#cuGo', body);
  if (go) go.onclick = async () => { await post('/api/cleanup/refresh', {}); body.innerHTML = '<div class="empty"><p>Checking…</p></div>'; wait(); };
}

function cuSimilar(area, s) {
  let offset = 0, total = 0, busy = false;
  const list = h('div', ''); const more = h('div', 'cu-more'); area.append(list, more);
  const bye = card => {
    card.remove(); total--; offset = Math.max(0, offset - 1);   // removed groups drop out of the server list
    if (!list.children.length) { if (total > 0) load(); else more.innerHTML = '<div class="empty">All done.</div>'; }
  };
  function card(g) {
    const el = h('div', 'cu-card');
    const sel = new Set(g.items.filter(i => !i.best).map(i => i.id));
    const d = g.items[0].taken ? fmtFull(g.items[0].taken) : '';
    el.innerHTML = `<div class="cu-head"><b>${esc(d)}</b><span class="muted small">${g.items.length} photos</span><div class="grow"></div></div><div class="cu-row"></div>`;
    const head = $('.cu-head', el), row = $('.cu-row', el);
    const keepBtn = h('button', 'btn filled', ''), allBtn = h('button', 'btn', 'Keep all');
    head.append(allBtn, keepBtn);
    const upd = () => { keepBtn.textContent = `Keep best, remove ${sel.size}`; keepBtn.disabled = !sel.size; };
    g.items.forEach(i => {
      const t = h('div', 'cu-item' + (sel.has(i.id) ? ' sel' : ''),
        `<img loading="lazy" src="/thumb/${i.id}?v=${i.v}" alt=""><div class="cu-check"></div>${i.best ? '<div class="cu-best">★ Best</div>' : ''}`);
      t.onclick = () => { sel.has(i.id) ? sel.delete(i.id) : sel.add(i.id); t.classList.toggle('sel', sel.has(i.id)); upd(); };
      t.ondblclick = () => openFile(i.id);
      row.appendChild(t);
    });
    upd();
    keepBtn.onclick = () => deleteFiles([...sel], () => bye(el));
    allBtn.onclick = async () => { await post('/api/cleanup/dismiss', { kind: 'group', keys: [g.key] }); bye(el); };
    return el;
  }
  async function load() {
    if (busy) return; busy = true;
    more.innerHTML = '<span class="muted">Loading…</span>';
    try {
      const r = await api('/api/cleanup/similar?' + qs({ offset, limit: 30 }));
      total = r.total; offset += r.groups.length;
      r.groups.forEach(g => list.appendChild(card(g)));
      more.innerHTML = '';
      if (!r.total) more.innerHTML = '<div class="empty">No similar shots to review.</div>';
      else if (offset < r.total) { const b = h('button', 'btn', 'Show more'); b.onclick = load; more.appendChild(b); }
    } catch (e) { const b = h('button', 'btn', 'Try again'); b.onclick = load; more.innerHTML = ''; more.appendChild(b); }
    busy = false;
    if (!list.children.length && total > 0 && offset < total) load();
  }
  load();
  const io = new IntersectionObserver(es => { if (!more.isConnected) return io.disconnect(); if (es[0].isIntersecting && more.firstChild && more.firstChild.tagName === 'BUTTON') more.firstChild.click(); });
  io.observe(more);
}

function cuGrid(area, kind, s) {
  const items = []; let total = 0, last = null, busy = false;
  const sel = new Set(), nodes = new Map();
  const note = { screenshots: 'Screenshots found in your library.', documents: 'Documents, receipts and tickets.',
                 blurry: 'Photos that look out of focus. Double-click one to take a closer look.' }[kind];
  const bar = h('div', 'cu-head', `<span class="muted cu-note">${esc(note)}</span><div class="grow"></div>`);
  const allBtn = h('button', 'btn', 'Select all'); bar.appendChild(allBtn);
  const grid = h('div', 'cu-grid'); const more = h('div', 'cu-more');
  area.append(bar, grid, more);
  const sync = () => {
    nodes.forEach((n, id) => n.classList.toggle('sel', sel.has(id)));
    allBtn.textContent = sel.size && sel.size === items.length ? 'Select none' : 'Select all';
    if (!sel.size) return setSelection(0);
    setSelection(sel.size, [
      { label: 'Move to Recently deleted', primary: true, fn: () => deleteFiles([...sel], () => { drop([...sel]); }) },
      { label: 'Not junk', fn: async () => { const ids = [...sel]; await post('/api/cleanup/dismiss', { kind: 'junk', keys: ids }); drop(ids); } }], () => { sel.clear(); sync(); });
  };
  const drop = ids => {
    ids.forEach(id => { const n = nodes.get(id); if (n) n.remove(); nodes.delete(id); sel.delete(id); });
    const gone = new Set(ids); for (let i = items.length - 1; i >= 0; i--) if (gone.has(items[i].id)) items.splice(i, 1);
    total -= ids.length; last = null; sync();
    if (!items.length) more.innerHTML = '<div class="empty">Nothing left here.</div>';
  };
  allBtn.onclick = () => { if (sel.size === items.length) sel.clear(); else items.forEach(i => sel.add(i.id)); sync(); };
  function add(i, idx) {
    const t = h('div', 'cu-tile', `<img loading="lazy" src="/thumb/${i.id}?v=${i.v}" alt=""><div class="cu-check"></div>`);
    t.onclick = e => {
      const k = items.findIndex(x => x.id === i.id);
      if (e.shiftKey && last !== null && last < items.length) {
        const [a, b] = [Math.min(last, k), Math.max(last, k)];
        for (let j = a; j <= b; j++) sel.add(items[j].id);
      } else sel.has(i.id) ? sel.delete(i.id) : sel.add(i.id);
      last = k; sync();
    };
    t.ondblclick = () => openFile(i.id);
    nodes.set(i.id, t); grid.appendChild(t);
  }
  async function load() {
    if (busy) return; busy = true;
    more.innerHTML = '<span class="muted">Loading…</span>';
    try {
      const r = await api('/api/cleanup/list?' + qs({ kind, offset: items.length, limit: 200 }));
      total = r.total;
      r.items.forEach(i => { items.push(i); add(i); });
      more.innerHTML = '';
      if (!items.length) more.innerHTML = '<div class="empty">Nothing found here.</div>';
      else if (items.length < total) { const b = h('button', 'btn', 'Show more'); b.onclick = load; more.appendChild(b); }
    } catch (e) { const b = h('button', 'btn', 'Try again'); b.onclick = load; more.innerHTML = ''; more.appendChild(b); }
    busy = false;
  }
  load();
  const io = new IntersectionObserver(es => { if (!more.isConnected) return io.disconnect(); if (es[0].isIntersecting && more.firstChild && more.firstChild.tagName === 'BUTTON') more.firstChild.click(); });
  io.observe(more);
}

// Duplicates: exact copies and the same picture saved again (src/Dupes.swift). The suggested keeper is the copy in an original
// folder (not Google Takeout's "Photos from YYYY"), with the most pixels; every other copy starts selected for removal.
async function cuDupes(area) {
  area.innerHTML = '<p class="muted cu-note">Copies of the same photo or video, also ones saved again by Google Photos or your phone under the same name. ★ marks the one to keep (original folder, most pixels); click to change what\'s removed. Removed copies go to Recently deleted.</p>';
  const r = await api('/api/cleanup/dupes');
  if (!r.groups.length) { area.insertAdjacentHTML('beforeend', '<div class="empty">No duplicates found. New photos are checked after every scan.</div>'); return; }
  const all = h('div', 'cu-head', `<b>${r.groups.length} group${r.groups.length > 1 ? 's' : ''}</b><div class="grow"></div>`);
  const allBtn = h('button', 'btn filled', ''); all.appendChild(allBtn); area.appendChild(all);
  const cards = [];
  r.groups.forEach(g => {
    const el = h('div', 'cu-card');
    // "Different versions" (the same shot cropped or edited): nothing is ticked, you choose
    const sel = new Set(g.kind === 'versions' ? [] : g.items.filter(i => !i.keep).map(i => i.id));
    const what = g.items[0].media === 'video' ? 'Same video' : 'Same picture';
    const title = g.kind === 'exact' ? 'Identical files' : g.kind === 'sameshot' ? `${what}, another copy` : g.kind === 'versions' ? 'Different versions of one shot' : what + ', saved again';
    el.innerHTML = `<div class="cu-head"><b>${title}</b>${g.kind === 'versions' ? '<span class="muted small">Cropped or edited: pick any to remove.</span>' : ''}<span class="muted small">${g.items[0].taken ? esc(fmtFull(g.items[0].taken)) : ''}</span><div class="grow"></div></div><div class="cu-row"></div>`;
    const head = $('.cu-head', el), row = $('.cu-row', el);
    const rm = h('button', 'btn filled', ''), keep = h('button', 'btn', 'Keep all');
    head.append(keep, rm);
    const upd = () => { rm.textContent = `Remove ${sel.size}`; rm.disabled = !sel.size; };
    g.items.forEach(i => {
      const t = h('div', 'cu-item cu-dupe' + (sel.has(i.id) ? ' sel' : ''),
        `<img loading="lazy" src="/thumb/${i.id}?v=${i.v}" alt=""><div class="cu-check"></div>${i.keep ? `<div class="cu-best">★ ${g.kind === 'versions' ? 'Biggest' : 'Keep'}</div>` : ''}
         <div class="cu-path" title="${esc(i.path)}">${esc(i.path)}</div><div class="cu-meta">${i.width}×${i.height} · ${fmtBytes(i.size)}</div>`);
      t.onclick = () => { sel.has(i.id) ? sel.delete(i.id) : sel.add(i.id); t.classList.toggle('sel', sel.has(i.id)); upd(); };
      t.ondblclick = () => openFile(i.id);
      row.appendChild(t);
    });
    upd();
    const bye = () => { el.remove(); cards.splice(cards.indexOf(c), 1); updAll(); if (!cards.length) area.insertAdjacentHTML('beforeend', '<div class="empty">All done.</div>'); };
    rm.onclick = () => deleteFiles([...sel], bye);
    keep.onclick = async () => { await post('/api/cleanup/dismiss', { kind: 'dupe', keys: [String(g.key)] }); bye(); };
    const c = { el, sel }; cards.push(c);
    area.appendChild(el);
  });
  const updAll = () => { const n = cards.reduce((a, c) => a + c.sel.size, 0); allBtn.textContent = `Remove all selected copies (${n})`; allBtn.disabled = !n; all.hidden = !cards.length; };
  allBtn.onclick = () => { const ids = cards.flatMap(c => [...c.sel]); deleteFiles(ids, () => { cards.slice().forEach(c => c.el.remove()); cards.length = 0; updAll(); area.insertAdjacentHTML('beforeend', '<div class="empty">All done.</div>'); }); };
  area.addEventListener('click', () => setTimeout(updAll, 0));
  updAll();
}
