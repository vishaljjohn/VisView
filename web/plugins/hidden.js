/* Hidden photos — the locked folder: move private photos out of the library views (Photos, search, people, memories, counts…).
   With a PIN (set here), the server itself refuses to show them until the PIN is entered (plugins/locked.py), in the app
   and in a browser; without one, the Mac app asks for Touch ID.
   They stay where they are on the drive; only the app stops showing them. In the Mac app the Hidden page needs
   Touch ID (or your Mac password). Select photos (or right-click) → "Hide", or ⋯ → "Hide" in the viewer. Photos the nudity check flags are hidden too
   and listed under "Needs review" here (plugins/sensitive.py). */
'use strict';
(function () {
  let unlocked = false, lockT;
  const onHidden = () => location.hash.startsWith('#/hidden');
  async function hide(ids, grid) {
    await post('/api/private/add', { files: ids });
    if (grid) grid.removeIds(ids);
    toast(`${ids.length === 1 ? 'Photo' : ids.length + ' photos'} hidden`, 'Undo', async () => { await post('/api/private/remove', { files: ids }); route(); });
    if (typeof refreshStats === 'function') refreshStats();
  }
  // selection bar + right-click menu (app.js Grid.actions), and the viewer's ⋯ / right-click menu
  window.hideAction = (ids, grid) => onHidden() ? [] : [{ label: '🔒 Hide', fn: () => hide(ids, grid) }];
  window.viewerHideItem = file => file && !onHidden() ? [['Hide (move to Hidden)', async () => { const id = file.id; closeViewer(); await hide([id], null); route(); }]] : [];

  function pinDialog(title, text, fields) {   // fields: [[key, label]] → {key: value} | null
    return new Promise(res => {
      modal(`<h3>${esc(title)}</h3>${text ? `<div class="muted small" style="margin-bottom:8px">${text}</div>` : ''}${fields.map(([k, l]) =>
        `<input type="password" inputmode="numeric" autocomplete="off" data-k="${k}" placeholder="${esc(l)}" style="display:block;width:100%;margin:6px 0">`).join('')}
        <div class="err small" id="pinErr"></div><div class="actions"><button class="btn" data-a="0">Cancel</button><button class="btn filled" data-a="1">OK</button></div>`,
        (card, close) => {
          const done = ok => { if (!ok) { close(); return res(null); } const o = {}; $$('[data-k]', card).forEach(i => o[i.dataset.k] = i.value.trim()); close(); res(o); };
          $$('[data-a]', card).forEach(b => b.onclick = () => done(b.dataset.a === '1'));
          $$('[data-k]', card).forEach(i => i.onkeydown = e => { if (e.key === 'Enter') done(true); });
        });
    });
  }
  async function pinUnlock() {
    for (;;) {
      const o = await pinDialog('Unlock Hidden', 'Enter the PIN of your locked folder.', [['pin', 'PIN']]);
      if (!o) return false;
      const j = await post('/api/locked/unlock', { pin: o.pin });
      if (j.ok) return true;
      toast(j.error || 'Wrong PIN');
    }
  }
  async function setPin(has) {
    const o = await pinDialog(has ? 'Change the PIN' : 'Lock Hidden with a PIN', (has ? '' : 'Once set, hidden photos can only be seen after typing the PIN, in the app and in any browser. ') +
      'Use 4 to 12 digits. If you forget it, delete <code>locked.json</code> in the library\'s store folder to remove it.', (has ? [['old', 'Current PIN']] : []).concat([['pin', 'New PIN'], ['pin2', 'New PIN again']]));
    if (!o) return;
    if (o.pin !== o.pin2) return toast('The two PINs are different');
    const j = await post('/api/locked/pin', { pin: o.pin, old: o.old || '' });
    if (j.error) return toast(j.error);
    toast('PIN set: Hidden is now a locked folder'); unlocked = false; route();
  }
  async function removePin() {
    const o = await pinDialog('Remove the PIN', 'Hidden will be opened with Touch ID in the Mac app, and without a lock in a browser.', [['pin', 'Current PIN']]);
    if (!o) return;
    const j = await post('/api/locked/pin/remove', { pin: o.pin });
    toast(j.error || 'PIN removed'); route();
  }
  function unlock() {
    return new Promise(async res => {
      if (unlocked) return res(true);
      const st = await api('/api/locked').catch(() => ({}));
      if (st.pin) { if (st.unlocked) { unlocked = true; return res(true); } unlocked = await pinUnlock(); return res(unlocked); }
      if (!inApp()) return res(true);   // in a browser there is no Touch ID: the page opens directly
      window.onUnlockResult = ok => { window.onUnlockResult = null; unlocked = !!ok; res(!!ok); };
      window.webkit.messageHandlers.app.postMessage('unlock');
    });
  }
  // lock again as soon as you leave the Hidden page, and when the window is hidden for a while
  const relock = () => { unlocked = false; post('/api/locked/lock', {}).catch(() => {}); };
  addEventListener('hashchange', () => { clearTimeout(lockT); if (!onHidden() && unlocked) relock(); });
  document.addEventListener('visibilitychange', () => { if (document.hidden) { clearTimeout(lockT); lockT = setTimeout(() => { relock(); if (onHidden()) location.hash = '#/photos'; }, 120000); } });

  PAGES.hidden = async () => {
    const v = view();
    v.innerHTML = title('Hidden') + '<div class="empty">🔒 Unlocking…</div>';
    if (!(await unlock())) { if (v.isConnected) v.innerHTML = title('Hidden') + `<div class="empty">🔒 Hidden photos are locked.<br><br><button class="btn filled" id="hidUn">Unlock</button></div>`; const b = $('#hidUn'); if (b) b.onclick = () => route(); return; }
    if (!v.isConnected) return;
    const st = await api('/api/locked').catch(() => ({}));
    if (!v.isConnected) return;
    const blurOn = () => localStorage.hiddenBlur !== '0';
    v.innerHTML = title('Hidden', `<label class="hid-blursw" title="Blur the photos on this page (hover one to see it; opened photos are never blurred)"><input type="checkbox" id="hidBlur" ${blurOn() ? 'checked' : ''}> Blur</label> ${st.pin ? '<button class="btn" id="hidPin">Change PIN…</button> <button class="btn" id="hidNoPin">Remove PIN…</button>' : '<button class="btn" id="hidPin">Set a PIN…</button>'} <button class="btn" id="hidLock">🔒 Lock</button>`) +
      `<div class="muted small" style="margin:-6px 0 12px">Your locked folder: hidden photos don't appear anywhere else in the app (search, people, memories, counts, phone and family links). The files stay where they are on your drive. ${st.pin ? 'Locked with a PIN: nothing of them is shown, in the app or a browser, until the PIN is entered; it locks again after 5 minutes unused.' : inApp() ? 'Opens with Touch ID. Set a PIN to lock it in any browser too.' : 'Not locked in a browser yet: set a PIN.'}</div>`;
    v.classList.toggle('hid-blur', blurOn());
    $('#hidBlur').onchange = e => { localStorage.hiddenBlur = e.target.checked ? '1' : '0'; v.classList.toggle('hid-blur', e.target.checked); };
    addEventListener('hashchange', () => v.classList.remove('hid-blur'), { once: true });
    $('#hidLock').onclick = () => { relock(); location.hash = '#/photos'; };
    $('#hidPin').onclick = () => setPin(st.pin);
    const np = $('#hidNoPin'); if (np) np.onclick = removePin;
    const host = document.createElement('div'); v.appendChild(host);
    if (typeof sensitiveBox === 'function') { try { await sensitiveBox(host); } catch (e) { } }
    if (!v.isConnected) return;
    const grid = new Grid(v, { private: 1, noreview: 1 }, {   // photos still under "Needs review" are in their own grid above
      empty: 'Photos you hide appear here. Select photos anywhere (or right-click one) and choose “🔒 Hide”.',
      selActions: (ids, g) => [{ label: 'Unhide', primary: true, fn: async () => { await post('/api/private/remove', { files: ids }); g.removeIds(ids); toast(`${ids.length} back in your library`); if (typeof refreshStats === 'function') refreshStats(); } }],
    });
  };
  // sidebar entry, under Recently deleted
  const tr = document.querySelector('nav a[data-nav="trash"], a[data-nav="trash"]');
  if (tr && !document.querySelector('a[data-nav="hidden"]')) {
    const a = document.createElement('a'); a.href = '#/hidden'; a.dataset.nav = 'hidden'; a.innerHTML = '<span class="ni">🔒</span>Hidden (locked)';
    tr.after(a);
  }
})();
