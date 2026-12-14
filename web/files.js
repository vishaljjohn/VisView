/* File manager: delete (to Recently deleted, with Undo), restore, delete permanently, move to a folder, rename.
   Deleted files go to the macOS Trash and wait in Recently deleted; nothing is destroyed without asking. */
'use strict';

async function deleteFiles(ids, after) {
  if (!ids.length) return;
  const r = await post('/api/files/delete', { ids });
  if (r.error) return toast(r.error);
  if (r.errors && r.errors.length) toast('Some files could not be moved: ' + r.errors[0]);
  refreshStats(); updateTrashCount();
  if (after) after(r);
  if (r.count) toast(`${r.count === 1 ? 'Moved' : `Moved ${r.count} items`} to Recently deleted`, 'Undo', async () => {
    const u = await post('/api/deleted/restore', { groups: r.groups });
    toast(u.count ? 'Restored' : 'Could not restore'); refreshStats(); updateTrashCount(); route();
  });
}

// ------------------------------------------------------------ viewer: trash button, ⌫ key, menu items
function deleteCurrent() {
  if (!V.file || $('#viewer').hidden) return;
  const id = V.file.id, g = V.grid;
  deleteFiles([id], () => {
    if (!g) return closeViewer();
    const i = g.items.findIndex(x => x.id === id);
    if (i >= 0) { g.items.splice(i, 1); g.total--; g.layout(); }
    V.dirty = true;
    if (!g.items.length) return closeViewer();
    V.idx = Math.min(i >= 0 ? i : V.idx, g.items.length - 1); V.pick = null; V.drawing = false;
    showItem();
  });
}
$('#vTrash').onclick = deleteCurrent;
addEventListener('keydown', e => {
  if ($('#viewer').hidden || (typeof ED !== 'undefined' && ED.isOpen()) || !$('#modal').hidden || /INPUT|TEXTAREA|SELECT/.test((document.activeElement || {}).tagName)) return;
  if ((e.key === 'Delete' || e.key === 'Backspace') && !e.altKey && !e.ctrlKey && !V.drawing) { e.preventDefault(); deleteCurrent(); }
});
function fileMenuItems() {
  return ['-',
    ['Rename…', renameCurrent],
    ['Move to folder…', () => { if (V.file) moveFiles([V.file.id], () => { V.dirty = true; reloadFile(); }); }],
    ['Move to Recently deleted (⌫)', deleteCurrent]];
}
async function renameCurrent() {
  const f = V.file; if (!f) return;
  const base = f.path.split('/').pop(), stem = base.replace(/\.[^.]+$/, '');
  const name = await promptDialog('Rename', stem, 'New name', 'Rename');
  if (name == null || name.trim() === stem) return;
  const r = await post('/api/files/rename', { id: f.id, name });
  if (r.error) return toast(r.error);
  toast('Renamed'); V.dirty = true; reloadFile();
}

// ------------------------------------------------------------ grid selection
function fileSelActions(ids, grid) {
  return [
    { label: 'Move to…', fn: () => moveFiles(ids, () => { grid.clearSel(); route(); }) },
    { label: '🗑 Delete', fn: () => deleteFiles(ids, () => grid.removeIds(ids)) },
  ];
}

// ------------------------------------------------------------ Move to folder (pick an existing folder or make a new one)
async function moveFiles(ids, after) {
  const { folders } = await api('/api/folders/all');
  let card; const close = modal(`<h3>Move ${ids.length === 1 ? 'to a folder' : ids.length + ' items to a folder'}</h3>
    <input type="text" id="mvQ" placeholder="Find a folder, or type a new folder name (use / for subfolders)" autocomplete="off">
    <div class="mv-list" id="mvList"></div>
    <div class="muted small" style="margin:8px 0 2px">Files are moved on disk, inside your photos folder. Faces, names, albums and favourites stay with them.</div>
    <div class="actions"><button class="btn" data-x>Cancel</button><button class="btn filled" id="mvGo" disabled>Move</button></div>`, c => { card = c; });
  $('[data-x]', card).onclick = () => close();
  const q = $('#mvQ', card), list = $('#mvList', card), go = $('#mvGo', card);
  let pick = null;
  const draw = () => {
    const t = q.value.trim().replace(/^\/+|\/+$/g, ''), tl = t.toLowerCase();
    const hits = folders.filter(f => !tl || f.toLowerCase().includes(tl)).slice(0, 200);
    const isNew = t && !folders.some(f => f.toLowerCase() === tl);
    list.innerHTML = (isNew ? `<div class="mv-item new" data-f="${esc(t)}">＋ New folder “${esc(t)}”</div>` : '') +
      hits.map(f => `<div class="mv-item${f === pick ? ' on' : ''}" data-f="${esc(f)}">${esc(f).replace(/\//g, ' <span class="muted">›</span> ')}</div>`).join('');
    go.disabled = !pick;
  };
  list.onclick = e => { const it = e.target.closest('.mv-item'); if (!it) return; pick = it.dataset.f; draw(); go.textContent = 'Move to ' + pick.split('/').pop(); };
  list.ondblclick = () => { if (pick) go.click(); };
  q.oninput = () => { pick = null; go.textContent = 'Move'; draw(); };
  q.onkeydown = e => { if (e.key === 'Enter') { const first = $('.mv-item', list); if (first) { pick = first.dataset.f; go.click(); } } };
  go.onclick = async () => {
    const r = await post('/api/files/move', { ids, folder: pick });
    close();
    if (r.error || (r.errors && r.errors.length)) toast(r.error || r.errors[0]);
    if (r.count) toast(`Moved ${r.count} to ${r.folder || 'the top folder'}`, 'Open folder', () => { location.hash = '#/folders?' + qs({ path: r.folder }); });
    if (after) after(r);
  };
  draw(); q.focus();
}

// ------------------------------------------------------------ Recently deleted
async function updateTrashCount() {
  const a = $('a[data-nav="trash"]'); if (!a) return;
  const r = await api('/api/deleted').catch(() => null); if (!r) return;
  let b = $('.count', a);
  if (!r.items.length) { if (b) b.remove(); return; }
  if (!b) { b = h('span', 'count'); a.appendChild(b); }
  b.textContent = r.items.length > 999 ? '999+' : r.items.length;
}
async function pageTrash() {
  const v = view();
  const r = await api('/api/deleted');
  const sel = new Set();
  v.innerHTML = title('Recently deleted', r.items.length ? '<button class="btn" id="trRestoreAll">Restore all</button><button class="btn danger" id="trEmpty">Empty…</button>' : '') +
    `<div class="muted small" style="margin:-6px 0 14px">Items you delete wait here and in the Mac's Trash ${r.auto_empty ? `for ${r.auto_empty} days, then are deleted for good (Settings › Automation)` : 'until you delete them permanently'}. ${r.items.length ? `${fmtN(r.items.length)} item${r.items.length > 1 ? 's' : ''} · ${fmtBytes(r.bytes)}` : ''}</div>`;
  if (!r.items.length) { v.insertAdjacentHTML('beforeend', '<div class="empty">Nothing here. Photos and videos you delete (⌫ in the viewer, or select › Delete) appear here so you can bring them back.</div>'); return; }
  const grid = h('div', 'trash-grid');
  const day = ts => { const d = Math.floor((Date.now() / 1000 - ts) / 86400); return d < 1 ? 'Today' : d === 1 ? 'Yesterday' : d + ' days ago'; };
  grid.innerHTML = r.items.map((it, i) => `<div class="tt" data-i="${i}">
      ${it.id ? `<img loading="lazy" src="/thumb/${it.id}?v=${it.v || 0}" alt="">` : '<div class="tt-none">?</div>'}
      ${it.kind === 'video' ? `<span class="tt-dur">▶ ${fmtDur(it.duration)}</span>` : ''}${it.n > 1 ? `<span class="tt-n" title="Includes the Live Photo video or edited copies">+${it.n - 1}</span>` : ''}
      <span class="tt-check">✓</span><div class="tt-cap"><b>${esc(it.path.split('/').pop())}</b><span>${day(it.deleted_at)}</span></div></div>`).join('');
  v.appendChild(grid);
  const sync = () => {
    $$('.tt', grid).forEach(t => t.classList.toggle('sel', sel.has(+t.dataset.i)));
    grid.classList.toggle('selecting', sel.size > 0);
    const groups = [...sel].map(i => r.items[i].grp);
    setSelection(sel.size, [
      { label: 'Restore', primary: true, fn: () => doRestore(groups) },
      { label: 'Delete permanently…', fn: () => doPurge(groups) },
    ], () => { sel.clear(); sync(); });
  };
  let last = null;
  grid.onclick = e => {
    const t = e.target.closest('.tt'); if (!t) return;
    const i = +t.dataset.i;
    if (e.shiftKey && last != null) { for (let k = Math.min(last, i); k <= Math.max(last, i); k++) sel.add(k); }
    else if (sel.size || e.target.closest('.tt-check') || e.metaKey) { sel.has(i) ? sel.delete(i) : sel.add(i); }
    else { previewDeleted(r.items[i]); return; }
    last = i; sync();
  };
  const doRestore = async groups => {
    const x = await post('/api/deleted/restore', { groups });
    toast(x.count ? `Restored ${x.count}` : (x.errors && x.errors[0]) || 'Could not restore'); refreshStats(); updateTrashCount(); setSelection(0); pageTrash();
  };
  const doPurge = async groups => {
    const n = groups.length;
    if (!await confirmDialog(`Delete ${n === 1 ? 'this item' : n + ' items'} permanently?`, `${n === 1 ? 'It is' : 'They are'} removed from the Mac's Trash too. <b>This can't be undone.</b>`, 'Delete permanently', true)) return;
    const x = await post('/api/deleted/purge', { groups });
    toast(x.errors && x.errors.length ? `Deleted ${x.count}; couldn't delete ${x.errors.length}: ${x.errors[0]}` : `Deleted ${x.count} permanently`); updateTrashCount(); setSelection(0); pageTrash();
  };
  $('#trRestoreAll').onclick = () => doRestore(r.items.map(x => x.grp));
  $('#trEmpty').onclick = async () => {
    if (!await confirmDialog('Empty Recently deleted?', `All ${fmtN(r.items.length)} items (${fmtBytes(r.bytes)}) are deleted permanently, including from the Mac's Trash. <b>This can't be undone.</b>`, 'Delete all permanently', true)) return;
    const x = await post('/api/deleted/purge', { all: true });
    toast(x.errors && x.errors.length ? `Deleted ${x.count}; couldn't delete ${x.errors.length}: ${x.errors[0]}` : `Deleted ${x.count} permanently`); updateTrashCount(); pageTrash();
  };
}
function previewDeleted(it) {
  if (!it.id) return;
  let card; const close = modal(`<div class="trash-pv"><img src="/thumb/${it.id}?v=${it.v || 0}">
    <div class="muted small" style="margin:10px 0">${esc(it.path)}${it.taken ? ' · ' + fmtFull(it.taken) : ''}</div>
    <div class="actions"><button class="btn" data-x>Close</button><button class="btn danger" id="pvDel">Delete permanently…</button><button class="btn filled" id="pvRes">Restore</button></div></div>`, c => { card = c; });
  $('[data-x]', card).onclick = () => close();
  $('#pvRes', card).onclick = async () => { close(); await post('/api/deleted/restore', { groups: [it.grp] }); toast('Restored'); refreshStats(); updateTrashCount(); pageTrash(); };
  $('#pvDel', card).onclick = async () => {
    close();
    if (!await confirmDialog('Delete permanently?', 'It is removed from the Mac\'s Trash too. <b>This can\'t be undone.</b>', 'Delete permanently', true)) return;
    await post('/api/deleted/purge', { groups: [it.grp] }); updateTrashCount(); pageTrash();
  };
}
updateTrashCount();
