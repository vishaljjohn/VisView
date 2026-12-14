/* Settings (#/settings; #/about still leads here): everything you can set, in one place.
   Library · Appearance · Automation · People · iPhone · Memories · Map & storage · Backups · Health · Advanced · Help.
   The Mac app's own options (watch the folder, scan when it opens, menu bar, notifications, open at login, port) are
   read and changed through the app (messages "prefs" / "pref:<key>:<0|1>" / "port:<n>"; it answers with onAppPrefs). */
'use strict';
(function () {
  // a QR code for a link (phone backup, family sharing); window.qrInto so feature files can use it too
  const qrInto = window.qrInto = (el, text) => {
    const go = () => { const q = qrcode(0, 'M'); q.addData(text); q.make(); el.innerHTML = q.createSvgTag(4, 0); };
    if (window.qrcode) return go();
    const sc = document.createElement('script'); sc.src = '/web/vendor/qrcode.js'; sc.onload = go; document.head.appendChild(sc);
  };
  // [key, title, icon, what it's for, extra search words]
  const SECTIONS = [
    ['lib', 'Library', '▦', 'Your photos folder, scanning for new photos, and what VisView has found.', 'scan rescan folder export json xmp count'],
    ['look', 'Appearance', '◐', 'Theme, accent colour, photo size, video playback and sidebar order.', 'dark light theme colour color size autoplay sidebar order arrange drag'],
    ['auto', 'Automation', '⟳', 'What VisView does by itself: new photos, login, menu bar, notifications, duplicates, emptying Recently deleted.', 'watch login menu bar notification startup duplicates copies trash empty 30 days'],
    ['people', 'People', '☺', 'How faces are grouped and named, people memory and contacts.', 'faces grouping similarity names contacts hide birthdays'],
    ['phone', 'iPhone', '▯', 'Back up your phone by cable or Wi-Fi, use the Immich app, share with family.', 'phone backup wifi immich tailscale share family link qr'],
    ['ai', 'Smart features', '✦', 'Search by what\'s in photos, text in photos, and other on-device smarts.', 'clip search ocr text ai model'],
    ['mem', 'Memories', '❖', 'Memories you removed, to bring them back.', 'on this day memories'],
    ['store', 'Map & storage', '⌖', 'Disk space used by the index, caches and offline maps.', 'disk space cache map offline optimize'],
    ['bk', 'Backups', '⛁', 'Copies of your names, albums, favourites and answers.', 'backup restore zip'],
    ['health', 'Health', '♡', 'Checks that everything is working.', 'problems check status'],
    ['adv', 'Advanced', '⚙', 'Port, browser access and version.', 'port browser version'],
    ['help', 'Help', '?', 'How-tos and files that could not be read.', 'help keys shortcuts problems errors']];
  const mb = n => n >= 1e9 ? (n / 1e9).toFixed(1) + ' GB' : n >= 1e6 ? Math.round(n / 1e6) + ' MB' : n >= 1e3 ? Math.round(n / 1e3) + ' KB' : n + ' B';
  const sw = (id, on, label, sub, disabled) => `<div class="st-sw"><label><input type="checkbox" id="${id}" ${on ? 'checked' : ''} ${disabled ? 'disabled' : ''}><span>${label}</span></label>${sub ? `<div class="muted small">${sub}</div>` : ''}</div>`;
  const msg = m => inApp() && window.webkit.messageHandlers.app.postMessage(m);

  PAGES.settings = async q => {
    const v = view();
    // like the Mac's System Settings: sections on the left (with a search box), one section at a time on the right
    v.innerHTML = title('Settings') + `<div class="st-wrap"><nav class="st-side"><input type="search" class="st-find" id="stFind" placeholder="Search settings">
        ${SECTIONS.map(([k, t, ic]) => `<a href="javascript:void 0" data-go="${k}"><span class="st-ic">${ic}</span>${t}</a>`).join('')}<div class="muted small st-none" hidden>No settings match.</div></nav>
      <div class="st-body">${SECTIONS.map(([k, t, ic, d]) => `<section class="st-sec" data-k="${k}"><h2 class="sec" id="st-${k}"><span class="st-ic">${ic}</span>${t}</h2><div class="muted st-desc">${d}</div>
        <div class="panel" id="stp-${k}"><span class="muted">Loading…</span></div></section>`).join('')}</div></div>`;
    const secs = $$('.st-sec', v), links = $$('.st-side [data-go]', v);
    const show = k => {
      if (!SECTIONS.some(x => x[0] === k)) k = 'lib';
      $('#stFind').value = ''; v.classList.remove('st-searching');
      secs.forEach(s => s.hidden = s.dataset.k !== k);
      links.forEach(a => { a.classList.toggle('on', a.dataset.go === k); a.hidden = false; });
      $('.st-none', v).hidden = true;
      history.replaceState(null, '', '#/settings?s=' + k); window._stLast = k;
      scrollTo(0, 0);
    };
    window.settingsGo = show;
    $('.st-side', v).onclick = e => { const a = e.target.closest('[data-go]'); if (a) show(a.dataset.go); };
    // search: every section whose title, description or contents match, one after another
    $('#stFind').oninput = e => {
      const t = e.target.value.trim().toLowerCase();
      if (!t) return show(window._stLast || 'lib');
      v.classList.add('st-searching');
      // words that start with what was typed: in a section's name and keywords first, its whole text only if nothing matched
      const re = new RegExp('(^|[^a-z0-9])' + t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'i');
      let hits = SECTIONS.map(([, ti, , d, kw]) => re.test(ti + ' ' + d + ' ' + kw));
      if (!hits.some(Boolean)) hits = secs.map(s => re.test(s.textContent));
      let n = 0;
      secs.forEach((s, i) => { s.hidden = !hits[i]; links[i].hidden = !hits[i]; links[i].classList.remove('on'); n += hits[i]; });
      $('.st-none', v).hidden = n > 0;
    };
    show((q && q.get && q.get('s')) || window._stLast || 'lib');
    const P = k => $('#stp-' + k, v);
    const [s, st, set, info] = await Promise.all([api('/api/stats?problems=1'), api('/api/status'), api('/api/settings').catch(() => ({})), getInfo()]);
    if (!v.isConnected) return;

    // Library
    P('lib').innerHTML = `<div class="st-stats">${[['photos', 'Photos'], ['videos', 'Videos'], ['faces', 'Faces'], ['people', 'People'], ['named', 'Named'], ['places', 'Places'], ['geotagged', 'With location'], ['review', 'Questions to review']].map(([k, l]) => `<div class="stat"><b>${fmtN(s[k])}</b><span class="muted">${l}</span></div>`).join('')}</div>
      <div class="st-group"><div class="st-row"><div><b>Scan</b><div class="muted small">New photos are usually picked up by themselves. Regroup after changing face settings; rescan only if something looks wrong.</div></div></div>
        <div class="row"><button class="btn filled" data-scan="all">Scan for new photos</button><button class="btn" data-scan="cluster">Regroup faces</button><button class="btn" data-scan="rescan">Rescan everything…</button></div>
        <div id="stScan" style="margin-top:10px"></div></div>
      <div class="st-group"><div class="st-row"><div class="grow"><b>Photos folder</b><div><code class="st-path">${esc(info.library || '')}</code></div><div class="muted small">Your photos are only read, never changed.</div></div>
          <div class="row" style="flex:none"><button class="btn" id="stRev">Show in Finder</button>${inApp() ? '<button class="btn" id="stCh">Change…</button>' : ''}</div></div>
        <div class="st-row"><div class="grow"><b>Index &amp; your changes</b><div><code class="st-path">${esc(info.store || '')}</code></div><div class="muted small">Names, albums, favourites and answers. JSON exports go to <code>${esc(info.export || '')}</code>.</div></div>
          <div class="row" style="flex:none"><button class="btn" id="stExp">Export JSON</button></div></div></div>`;
    $$('[data-scan]', P('lib')).forEach(b => b.onclick = () => startScan(b.dataset.scan));
    // the scan's progress, kept up to date by the status poll (app.js pollStatus)
    window.onScanStatus = (q, pct) => {
      const box = $('#stScan'); if (!box || !box.isConnected) { window.onScanStatus = null; return; }
      if (!q.running) { box.innerHTML = '<span class="muted small">No scan running.</span>'; return; }
      const eta = q.eta ? (q.eta > 3600 ? Math.round(q.eta / 360) / 10 + ' h' : Math.max(1, Math.round(q.eta / 60)) + ' min') + ' left' : '';
      box.innerHTML = `<div class="small"><b>${esc(q.phase || 'Scanning')}</b>${q.total ? ` · ${fmtN(q.done)} / ${fmtN(q.total)} · ${Math.floor(pct)}%` : ''}${eta ? ' · ' + eta : ''}</div>` +
        (pct != null ? `<div class="pbar big"><i style="width:${pct.toFixed(1)}%"></i></div>` : '<div class="muted small">Getting ready…</div>') +
        '<div class="muted small">A scan has several steps (new files, faces, places, search…); each fills the bar once.</div>';
    };
    window.onScanStatus(st, st.running && st.total ? 100 * st.done / st.total : null);
    $('#stExp').onclick = exportJSON;
    $('#stRev').onclick = () => post('/api/reveal_library');
    if ($('#stCh')) $('#stCh').onclick = chooseFolder;

    // Appearance
    P('look').innerHTML = appearanceHTML() + sw('stAutoplay', autoplayOn(), 'Play videos silently while scrolling', 'Like Google Photos: the videos near the middle of the screen play in their tiles.') +
      `<div class="st-sw"><div class="st-row" style="margin:0"><div class="grow"><b>Sidebar order</b><div class="muted small">Drag items in the sidebar (and the “Collections” heading) to arrange them the way you like.</div></div>
        <button class="btn" id="stNavReset" ${localStorage.getItem('navOrder') ? '' : 'disabled'}>Reset order</button></div></div>`;
    bindAppearance(P('look'));
    $('#stNavReset').onclick = () => window.resetNavOrder && resetNavOrder();
    $('#stAutoplay').onchange = e => { savePref('autoplay', e.target.checked ? '1' : '0'); };

    // Automation: the Mac app's options, then the library's
    const autoBox = P('auto');
    const drawAuto = p => {
      const app = !!p;
      p = p || {};
      autoBox.innerHTML = (app ? '' : '<div class="muted small" style="margin-bottom:8px">These are options of the Mac app; open VisView to change them.</div>') +
        sw('ap-watchFolder', p.watchFolder !== false, 'Pick up new photos by themselves', 'Watches the folder while the app is open: new photos show up a few seconds after they land, and again after the drive is plugged back in.', !app) +
        sw('ap-scanOnOpen', p.scanOnOpen !== false, 'Look for new photos every time the app opens', 'Catches anything added while the app was closed.', !app) +
        sw('ap-openAtLogin', !!p.openAtLogin, 'Open VisView when you log in', 'Handy with the menu bar icon: new photos are always picked up.', !app) +
        sw('ap-menuBarMode', !!p.menuBarMode, 'Keep running in the menu bar', 'Closing the window keeps VisView in the menu bar (watching for new photos) instead of quitting.', !app) +
        sw('ap-memoryNotify', p.memoryNotify !== false, 'Daily “On this day” notification', 'Once a day, when there are photos from this day in past years.', !app) +
        sw('stAutoname', set.memory_autoname !== false, 'Name faces from your people memory', 'Groups that clearly match someone you named before (in any folder) get their name by themselves. Each shows “Not them?” to undo.') +
        sw('stSameShot', set.dupes_sameshot !== false, 'Find copies saved under the same name', 'Clean up › Duplicates also lists copies of one shot saved again by Google Photos, AirDrop or your phone (IMG_1234.HEIC and IMG_1234 (1).JPG taken at the same moment), not just identical files. Nothing is removed until you choose.') +
        sw('stAutoEmpty', !!set.trash_autoempty, 'Empty Recently deleted after 30 days', 'Like Google Photos and Apple Photos: items that have waited in Recently deleted for 30 days are deleted for good (also from the Mac\'s Trash). Off: they wait until you empty it.') +
        '<div class="muted small" style="margin-top:8px">Always on: backups after every scan and every 20 minutes, Live Photos paired, duplicates noticed on import, playable copies of old videos made, storage compacted after scans.</div>';
      $$('[id^="ap-"]', autoBox).forEach(i => i.onchange = () => msg(`pref:${i.id.slice(3)}:${i.checked ? 1 : 0}`));
      $('#stAutoname').onchange = async e => { await post('/api/settings', { memory_autoname: e.target.checked }); toast(e.target.checked ? 'Faces will be named from your people memory' : 'Turned off'); };
      $('#stSameShot').onchange = async e => { set.dupes_sameshot = e.target.checked; await post('/api/settings', { dupes_sameshot: e.target.checked }); toast(e.target.checked ? 'Clean up will list copies saved under the same name' : 'Turned off'); };
      $('#stAutoEmpty').onchange = async e => {
        if (e.target.checked && !await confirmDialog('Empty Recently deleted after 30 days?', 'Items that have been in Recently deleted for 30 days will be deleted for good, also from the Mac\'s Trash. <b>That can\'t be undone.</b>', 'Turn on')) { e.target.checked = false; return; }
        set.trash_autoempty = e.target.checked; await post('/api/settings', { trash_autoempty: e.target.checked }); toast(e.target.checked ? 'Recently deleted empties itself after 30 days' : 'Turned off');
      };
    };
    drawAuto(null);

    // People
    const sim = set.similarity || 0.80;
    P('people').innerHTML = `<div id="stFm"></div><b>Face grouping</b><div class="row" style="margin:6px 0"><span>Looser</span><input type="range" class="slider" min="0.70" max="0.92" step="0.01" value="${sim}" id="simR"><span>Stricter</span><b id="simV">${sim.toFixed(2)}</b><button class="btn" id="simSave">Save &amp; regroup</button></div>
      <div class="muted small">Stricter makes more, smaller groups (fewer mistakes, more duplicates to merge). Looser merges more. Names, confirmed faces and answers are always kept.</div>
      <div class="row" style="margin-top:10px"><a class="btn" href="#/people?edit=1">Show &amp; hide people</a><a class="btn" href="#/review">Is this them?</a><a class="btn" href="#/quickname">Quick name</a><a class="btn" href="#/birthdays">Birthdays…</a></div>
      <h3 class="st-h">People memory</h3><div id="stPm" class="muted small">…</div><h3 class="st-h">Contacts</h3><div id="stCt"></div>`;
    $('#simR').oninput = e => $('#simV').textContent = (+e.target.value).toFixed(2);
    $('#simSave').onclick = async () => { await post('/api/settings', { similarity: +$('#simR').value }); startScan('cluster'); };
    api('/api/people-memory').then(r => {
      $('#stPm').innerHTML = `${fmtN(r.people)} name${r.people === 1 ? '' : 's'} remembered by face${r.named.length ? `; ${fmtN(r.named.length)} group${r.named.length === 1 ? '' : 's'} here named from it` : ''}. When you open another folder, reorganise your photos or reinstall, clearly matching faces get their names back. Kept in <code>${esc(r.file)}</code>${r.copies.length ? ' and next to your backups' : ''}.
        <div class="row" style="margin-top:6px"><button class="btn" id="stPmNow">Name matching faces now</button></div>`;
      $('#stPmNow').onclick = async () => { const j = await post('/api/people-memory/apply', {}); toast(j.named.length ? `Named ${j.named.length}: ${j.named.map(x => x.name).join(', ')}` : 'No new matches'); peopleChanged(); };
    }).catch(() => { $('#stPm').textContent = 'Not available.'; });
    const drawFm = () => api('/api/facemodels').then(r => {
      const el = $('#stFm'); if (!el || r.native) return;
      const d = r.download || {};
      el.innerHTML = r.installed ? '' : `<div class="card" style="padding:10px;margin-bottom:12px"><b>Face recognition</b>
        <div class="muted small">To find and group faces, VisView needs two small open models (YuNet and SFace from OpenCV, about ${r.mb} MB). They are downloaded once and everything stays on this computer.</div>
        ${d.error ? `<div class="err">${esc(d.error)}</div>` : ''}
        <div class="row" style="margin-top:6px">${d.running ? `Downloading… ${d.pct || 0}%` : '<button class="btn filled" id="stFmGo">Install</button>'}</div></div>`;
      const b = $('#stFmGo'); if (b) b.onclick = async () => { await post('/api/facemodels/install', {}); drawFm(); };
      if (d.running) setTimeout(drawFm, 1000);
    }).catch(() => {});
    drawFm();
    if (window.contactsPanel) contactsPanel($('#stCt')); else $('#stCt').textContent = 'Not available.';

    // iPhone: cable import (the Mac app) and Wi-Fi upload (plugins/phoneimport.py)
    let appP = null;
    const drawPhone = async () => {
      const box = P('phone'); if (!box || !box.isConnected) return;
      const r = await api('/api/phone').catch(() => null);
      if (!r || !box.isConnected) return;
      const w = r.wifi || {};
      const usb = inApp() ? (appP ? sw('stPhUsb', appP.iphoneImport, 'Import automatically when an iPhone is connected by cable',
        'Unlock the iPhone and tap Trust the first time. Only photos and videos not imported before are copied; nothing on the phone is changed.' + (appP.iphoneStatus ? `<br><b>${esc(appP.iphoneStatus)}</b>` : '')) +
        '<div class="row" style="margin:6px 0 12px"><button class="btn" id="stPhNow">Import from iPhone now</button></div>' : '<div class="muted">…</div>')
        : '<div class="muted small" style="margin-bottom:10px">Importing by cable is in the Mac app. Wi-Fi backup works everywhere.</div>';
      const devs = r.devices || [], showQr = window._stPhQr;
      // automatic backup with the Immich phone app, at home or away through Tailscale (plugins/immichapi.py)
      const immichHelp = (d, a) => {
        const code = t => `<code style="user-select:all;word-break:break-all">${esc(t)}</code>`;
        if (!w.on) return '<div class="small muted" style="margin:6px 0 10px">Turn on phone backup above first.</div>';
        return `<div class="small" style="margin:6px 0 12px;line-height:1.6"><b>Automatic backup with the Immich app</b>, and your whole library on the phone (timeline, map, albums, people, search), even when you're away from home:
          <ol style="margin:6px 0 0 1.2em;padding:0">
          <li>On <b>${esc(d.name)}</b>, install the free <b>Immich</b> app (App Store or Google Play).</li>
          <li>Away from home: install <b>Tailscale</b> (free) on this computer and on the phone, and sign in to the same account on both: <a href="https://tailscale.com/download" target="_blank" rel="noopener">tailscale.com/download</a>.
            ${a.tailscale ? `<span style="color:var(--ok,#2e7d32)">✓ Tailscale is connected here.</span>` : a.tailscale_state ? '<b>Tailscale is installed here but not connected: open it and sign in.</b>' : '<span class="muted">Tailscale isn\'t on this computer yet; this page updates once it is.</span>'}</li>
          <li>In Immich, the server URL: ${a.tailscale ? code(a.tailscale) + ' (works at home and away)' + (a.tailscale_ip && a.tailscale_ip !== a.tailscale ? ', or ' + code(a.tailscale_ip) : '') + '<br>Only at home: ' : ''}${code(a.home || '')}</li>
          <li>Email: anything (e.g. ${code('me@visview')}). Password: ${code(d.app_password || '')}</li>
          <li>In Immich › Backup, pick the albums to back up (Recents for everything) and turn on <b>Backup</b> and <b>background backup</b>.</li></ol>
          <div class="muted">Photos go into the same folder as below and are checked against everything in VisView, so nothing is stored twice. This computer must be on and VisView open to receive them. Removing the phone signs the app out.</div></div>`;
      };
      const when = t => t ? new Date(t * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : 'never';
      box.innerHTML = usb + sw('stPhWifi', w.on, 'Phone backup over Wi-Fi',
        'Like Immich\'s phone backup, with no account or app: add a phone once, then open its link and pick photos (even all of them). Ones VisView already has are skipped before sending; nothing is ever stored twice. Works while VisView is open, on your home network only.') +
        `<div style="margin:8px 0 4px"><b>Phones</b></div>` +
        (devs.length ? `<table class="plain" style="width:100%">${devs.map(d => `<tr><td>${esc(d.name)}</td><td class="muted small">${fmtN(d.count)} backed up${d.bytes ? ' · ' + mb(d.bytes) : ''} · last ${when(d.last)}</td>
          <td style="text-align:right;white-space:nowrap"><button class="btn" data-qr="${d.id}">${showQr === d.id ? 'Hide code' : 'Show code'}</button> <button class="btn" data-im="${d.id}">${window._stPhIm === d.id ? 'Hide' : 'Immich app'}</button> <button class="btn" data-rm="${d.id}">Remove</button></td></tr>
          ${window._stPhIm === d.id ? `<tr><td colspan="3">${immichHelp(d, r.immich || {})}</td></tr>` : ''}
          ${showQr === d.id && d.url ? `<tr><td colspan="3"><div class="row" style="gap:16px;align-items:center;margin:6px 0 10px"><div id="stQr" style="background:#fff;padding:8px;border-radius:8px;line-height:0"></div>
          <div class="small">Scan with <b>${esc(d.name)}</b>'s camera, then Share › <b>Add to Home Screen</b>.<br>Or open: <code style="user-select:all;word-break:break-all">${esc(d.url)}</code><div class="muted">This link is only for this phone. If your computer moves to another network, show the code again.</div></div></div></td></tr>` : ''}`).join('')}</table>`
          : '<div class="muted small">No phones yet.</div>') +
        `<div class="row" style="margin:8px 0 12px"><input id="stPhName" placeholder="Phone name, e.g. My iPhone" style="width:14em"><button class="btn filled" id="stPhAdd">Add a phone</button></div>` +
        `<div class="row" style="margin-top:10px"><span>Save into the folder</span><input id="stPhDir" value="${esc(r.folder)}" style="width:14em"><span class="muted small">/ year /</span><button class="btn" id="stPhDirSave">Save</button></div>
        <div class="muted small">Inside your photos folder, so new photos show up like any other. ${fmtN(r.imported)} imported so far${r.last ? ', last ' + when(r.last) : ''}. Nothing on the phone is changed or deleted.</div>`;
      if (showQr && $('#stQr')) qrInto($('#stQr'), devs.find(d => d.id === showQr).url);
      box.querySelectorAll('[data-im]').forEach(b => b.onclick = () => { window._stPhIm = window._stPhIm === b.dataset.im ? null : b.dataset.im; drawPhone(); });
      $('#stPhWifi').onchange = async e => { await post('/api/phone/wifi', { on: e.target.checked }); drawPhone(); };
      $('#stPhAdd').onclick = async () => { const j = await post('/api/phone/devices/add', { name: $('#stPhName').value }); window._stPhQr = j.added; drawPhone(); };
      box.querySelectorAll('[data-qr]').forEach(b => b.onclick = () => { window._stPhQr = window._stPhQr === b.dataset.qr ? null : b.dataset.qr; drawPhone(); });
      box.querySelectorAll('[data-rm]').forEach(b => b.onclick = async () => {
        if (!await confirmDialog('Remove this phone?', 'Its link stops working. Photos it already sent stay in your library.', 'Remove')) return;
        await post('/api/phone/devices/remove', { id: b.dataset.rm }); drawPhone(); });
      $('#stPhDirSave').onclick = async () => { const j = await post('/api/phone/settings', { folder: $('#stPhDir').value }); toast('Imports go to ' + j.folder + '/'); drawPhone(); };
      const u = $('#stPhUsb'); if (u) u.onchange = e => msg('pref:iphoneImport:' + (e.target.checked ? 1 : 0));
      const n = $('#stPhNow'); if (n) n.onclick = () => { msg('iphone:import'); toast('Looking for an iPhone…'); };
    };
    drawPhone();
    window.onPhoneStatus = t => { if (appP) { appP.iphoneStatus = t; drawPhone(); } };

    // Smart features (web/smart.js)
    if (window.smartSettings) smartSettings(P('ai')); else P('ai').textContent = 'Not available.';

    // Memories
    P('mem').innerHTML = `<div class="muted small" style="margin-bottom:8px">Use ✕ on a memory to remove it (or every memory of one person). They're listed here to bring back.</div><div id="stMh"></div>`;
    if (window.memoriesHiddenPanel) memoriesHiddenPanel($('#stMh'));

    // Map & storage
    const drawStore = async () => {
      const r = await api('/api/storage').catch(() => null);
      if (!r || !P('store').isConnected) return;
      P('store').innerHTML = `<table class="plain st-store">${r.items.map(i => `<tr><td>${esc(i.label)}</td><td class="num">${mb(i.bytes)}</td><td>${i.clear ? `<button class="btn" data-clear="${i.clear}">${i.clear === 'old-index' ? 'Remove…' : 'Clear'}</button>` : ''}</td></tr>`).join('')}
        <tr><td><b>Total</b></td><td class="num"><b>${mb(r.total)}</b></td><td></td></tr></table>
        <div class="row" style="margin-top:8px"><button class="btn" id="stOpt" ${r.optimize.running ? 'disabled' : ''}>${r.optimize.running ? 'Compacting…' : 'Optimize storage'}</button>
        <span class="muted small">${r.reclaimable > 5e6 ? `About ${mb(r.reclaimable)} of empty space in the databases can be given back.` : 'The databases are compact.'} Happens by itself after scans.</span></div>
        <div class="muted small" style="margin-top:6px">Caches are made again when needed. The map keeps every area you look at for offline use; “Save this area for offline” on the Places map keeps more.</div>`;
      P('store').onclick = async e => {
        const b = e.target.closest('[data-clear]');
        if (b) {
          if (b.dataset.clear === 'old-index' && !await confirmDialog('Remove the old copy of the index?', 'An upgrade kept a copy of the index from before it changed things. Your current index, names and backups are not affected. This can\'t be undone.', 'Remove')) return;
          const j = await post('/api/storage/clear', { what: b.dataset.clear }); toast(j.error || `Freed ${mb(j.freed || 0)}`); drawStore(); return;
        }
        if (e.target.id === 'stOpt') {
          const j = await post('/api/storage/optimize', { force: true }); if (j.error) return toast(j.error);
          toast('Compacting the databases…'); const tick = async () => { const s2 = await api('/api/storage'); if (s2.optimize.running) return setTimeout(tick, 1500); toast(`Done: ${mb(s2.optimize.freed)} freed`); drawStore(); }; setTimeout(tick, 1500);
        }
      };
    };
    drawStore();

    // Backups, Health
    if (typeof backupPanel === 'function') backupPanel(P('bk')); else P('bk').textContent = 'Not available.';
    if (typeof healthPanel === 'function') healthPanel(P('health')).catch(() => { P('health').textContent = 'Not available.'; }); else P('health').textContent = 'Not available.';

    // Advanced
    const drawAdv = p => {
      const port = (p && p.port) || +location.port || 8766;
      const open = p && window._portOpen > Date.now();   // unlocked with the Mac's password, for 2 minutes
      P('adv').innerHTML = `<div class="row"><b>Port</b><button class="btn" id="stPortLock" title="${open ? 'Unlocked' : 'Locked: click to change (asks for your Mac\'s password)'}" ${p ? '' : 'disabled'} style="min-width:0;padding:6px 10px">${open ? '🔓' : '🔒'}</button><input type="number" id="stPort" min="1024" max="65535" value="${port}" style="width:100px" ${open ? '' : 'disabled'}><button class="btn" id="stPortSave" ${open ? '' : 'disabled'}>Use this port</button>
          <span class="muted small">The viewer runs at <code>${esc(location.origin)}</code> on this Mac only. ${p ? 'Changing it needs your Mac\'s password (🔒).' : 'Change it in the VisView app.'} If another program takes the port, VisView moves to the next free one by itself and keeps it.</span></div>
        <div class="row" style="margin-top:8px"><a class="btn" href="${esc(location.origin)}/" target="_blank">Open in your web browser</a>${p && p.version ? `<span class="muted small">Version ${esc(p.version)}</span>` : ''}</div>`;
      if (p) {
        $('#stPortLock').onclick = () => { if (open) { window._portOpen = 0; drawAdv(p); } else msg('port:unlock'); };
        window.onPortUnlock = ok => { window._portOpen = ok ? Date.now() + 120000 : 0; drawAdv(p); if (ok) { $('#stPort').focus(); setTimeout(() => { if (P('adv').isConnected) drawAdv(p); }, 120500); } };
        $('#stPortSave').onclick = () => { const n = +$('#stPort').value; if (n >= 1024 && n <= 65535 && n !== port) { window._portOpen = 0; msg('port:' + n); } else toast('Choose a number from 1024 to 65535'); };
      }
    };
    drawAdv(null);
    window.onAppPrefs = p => { if (autoBox.isConnected) { appP = p; drawAuto(p); drawAdv(p); drawPhone(); } };
    msg('prefs');

    // Help
    const probs = s.problems || [];
    P('help').innerHTML = `<div style="line-height:1.7">
      <b>Fix a wrong face:</b> open a photo › ☺ (or Shift+E) › click the face › pick the right person, type a name, or ⊖ to remove it.<br>
      <b>Missed face:</b> Edit faces › “Add face” › drag a box around it.<br>
      <b>Name someone:</b> People › the person › “Add a name”. Typing an existing name asks whether they're the same person.<br>
      <b>Wrong photos on a person:</b> select them › Remove results.<br>
      <b>Is this them?</b> and <b>Quick name</b> answer quick questions with Y / N / S keys (Z in Quick name shows the whole photo).<br>
      <b>Keys:</b> press <b>?</b> anywhere for the list.</div>
      <h3 class="st-h">Files that could not be read <span class="muted small">(${fmtN(probs.length)})</span></h3>
      ${probs.length ? `<table class="plain">${probs.slice(0, 200).map(p => `<tr><td>${esc(p.path)}</td><td class="muted">${esc(p.status)}</td><td class="muted">${esc(p.error || '')}</td></tr>`).join('')}</table>${probs.length > 200 ? `<div class="muted small">…and ${probs.length - 200} more</div>` : ''}` : '<span class="muted">None.</span>'}`;

  };
})();
