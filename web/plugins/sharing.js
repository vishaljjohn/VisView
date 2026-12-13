/* Family sharing (plugins/sharing.py): album ⋯ › "Share with family…" makes a view-only link for your home network,
   with an optional password and expiry. Settings › iPhone lists the links (copy, QR code, stop sharing). */
'use strict';
(function () {
  const when = t => new Date(t * 1000).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });

  function showLink(url, name) {
    modal(`<h3>“${esc(name)}” is shared</h3>
      <div class="muted small">Anyone on your home Wi-Fi with this link can view the album (not change it). Scan the code with a phone's camera, or send the link.</div>
      <div style="display:flex;gap:16px;align-items:center;margin:14px 0;flex-wrap:wrap"><div id="shQr" style="background:#fff;padding:8px;border-radius:8px;line-height:0"></div>
      <input readonly value="${esc(url)}" style="flex:1;min-width:200px" id="shUrl"></div>
      <div class="actions"><button class="btn" data-copy>Copy link</button><button class="btn filled" data-x>Done</button></div>`, (card, close) => {
      if (typeof qrInto === 'function') qrInto($('#shQr', card), url); else $('#shQr', card).remove();
      $('[data-copy]', card).onclick = () => navigator.clipboard.writeText(url).then(() => toast('Link copied'));
      $('[data-x]', card).onclick = close;
    });
  }

  function shareAlbum(a) {
    modal(`<h3>Share “${esc(a.name)}” with family</h3>
      <div class="muted small" style="margin-bottom:10px">A private link that works on your home network: family can open it in any browser to view the photos. Hidden photos are never shown.</div>
      <label class="small">Password (optional)</label><input type="text" id="shPw" placeholder="No password" autocomplete="off" style="width:100%;margin:4px 0 10px">
      <label class="small">Link stops working</label><select id="shDays" style="width:100%;margin:4px 0 10px"><option value="0">Never (until you stop sharing)</option><option value="1">After 1 day</option><option value="7">After 1 week</option><option value="30">After 1 month</option></select>
      <label class="small" style="display:flex;gap:8px;align-items:center"><input type="checkbox" id="shDl" checked> Allow downloading the originals</label>
      <div class="actions"><button class="btn" data-x>Cancel</button><button class="btn filled" data-go>Create link</button></div>`, (card, close) => {
      $('[data-x]', card).onclick = close;
      $('[data-go]', card).onclick = async () => {
        const j = await post('/api/shares/add', { album: a.id, password: $('#shPw', card).value, days: +$('#shDays', card).value, download: $('#shDl', card).checked });
        close();
        if (j.error) return toast(j.error);
        const sh = j.shares.find(s => s.id === j.added);
        if (sh && sh.url) showLink(sh.url, a.name); else toast('Shared, but the Wi-Fi listener is off: turn on phone backup in Settings › iPhone');
      };
    });
  }
  ALBUM_MENU.push(a => [['Share with family…', () => shareAlbum(a)]]);

  // Settings › iPhone: the links
  addEventListener('hashchange', draw); setTimeout(draw, 500);
  async function draw() {
    if (!location.hash.startsWith('#/settings')) return;
    for (let i = 0; i < 40 && !document.querySelector('#stp-phone table, #stp-phone .btn'); i++) await new Promise(r => setTimeout(r, 100));
    const ph = document.querySelector('#stp-phone'); if (!ph) return;
    let box = $('#shBox', ph);
    if (!box) { box = document.createElement('div'); box.id = 'shBox'; ph.appendChild(box); }
    const j = await api('/api/shares').catch(() => null); if (!j || !box.isConnected) return;
    box.innerHTML = `<h3 class="st-h">Family sharing</h3><div class="muted small" style="margin-bottom:8px">View-only links to albums for your home network. Make one from an album's ⋯ menu › Share with family. Phones added above can also browse your whole library (“Browse your photos” on their page).</div>` +
      (j.shares.length ? `<table class="tbl" style="width:100%">${j.shares.map(s => `<tr><td><b>${esc(s.name)}</b><div class="muted small">${[s.password ? '🔑 password' : '', s.expired ? 'expired' : s.expires ? 'until ' + when(s.expires) : '', s.download ? 'downloads on' : 'view only', s.views + (s.views === 1 ? ' visit' : ' visits')].filter(Boolean).join(' · ')}</div></td>
        <td style="text-align:right;white-space:nowrap">${s.url ? `<button class="btn" data-show="${s.id}">Link</button> ` : ''}<button class="btn" data-stop="${s.id}">Stop sharing</button></td></tr>`).join('')}</table>`
        : '<div class="muted small">No shared albums.</div>');
    $$('[data-show]', box).forEach(b => b.onclick = () => { const s = j.shares.find(x => x.id === b.dataset.show); showLink(s.url, s.name); });
    $$('[data-stop]', box).forEach(b => b.onclick = async () => { await post('/api/shares/remove', { id: b.dataset.stop }); toast('Stopped sharing'); draw(); });
  }
})();
