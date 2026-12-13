/* Hidden photos: move private photos out of the library views (Photos, search, people, memories, counts…).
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

  function unlock() {
    return new Promise(res => {
      if (unlocked) return res(true);
      if (!inApp()) return res(true);   // in a browser there is no Touch ID: the page opens directly
      window.onUnlockResult = ok => { window.onUnlockResult = null; unlocked = !!ok; res(!!ok); };
      window.webkit.messageHandlers.app.postMessage('unlock');
    });
  }
  // lock again as soon as you leave the Hidden page, and when the window is hidden for a while
  addEventListener('hashchange', () => { clearTimeout(lockT); if (!onHidden()) unlocked = false; });
  document.addEventListener('visibilitychange', () => { if (document.hidden) { clearTimeout(lockT); lockT = setTimeout(() => { unlocked = false; if (onHidden()) location.hash = '#/photos'; }, 120000); } });

  PAGES.hidden = async () => {
    const v = view();
    v.innerHTML = title('Hidden') + '<div class="empty">🔒 Unlocking…</div>';
    if (!(await unlock())) { if (v.isConnected) v.innerHTML = title('Hidden') + `<div class="empty">🔒 Hidden photos are locked.<br><br><button class="btn filled" id="hidUn">Unlock</button></div>`; const b = $('#hidUn'); if (b) b.onclick = () => route(); return; }
    if (!v.isConnected) return;
    v.innerHTML = title('Hidden', '<button class="btn" id="hidLock">🔒 Lock</button>') +
      `<div class="muted small" style="margin:-6px 0 12px">Hidden photos don't appear anywhere else in the app (search, people, memories, counts). The files stay where they are on your drive${inApp() ? '' : ' — in a browser this page is not locked; in the Mac app it needs Touch ID'}.</div>`;
    $('#hidLock').onclick = () => { unlocked = false; location.hash = '#/photos'; };
    const host = document.createElement('div'); v.appendChild(host);
    const grid = new Grid(v, { private: 1, noreview: 1 }, {   // photos still under "Needs review" stay in their blurred strip
      empty: 'Photos you hide appear here. Select photos anywhere (or right-click one) and choose “🔒 Hide”.',
      selActions: (ids, g) => [{ label: 'Unhide', primary: true, fn: async () => { await post('/api/private/remove', { files: ids }); g.removeIds(ids); toast(`${ids.length} back in your library`); if (typeof refreshStats === 'function') refreshStats(); } }],
    });
    if (typeof sensitiveBox === 'function') { try { const b = await sensitiveBox(v, grid); if (host.isConnected) host.appendChild(b); } catch (e) { } }
  };
  // sidebar entry, under Recently deleted
  const tr = document.querySelector('nav a[data-nav="trash"], a[data-nav="trash"]');
  if (tr && !document.querySelector('a[data-nav="hidden"]')) {
    const a = document.createElement('a'); a.href = '#/hidden'; a.dataset.nav = 'hidden'; a.innerHTML = '<span class="ni">🔒</span>Hidden';
    tr.after(a);
  }
})();
