/* Export: album or selected photos → a website (opens in any browser) or a printable PDF; backup of all edits.
   Files are written to the app's export folder; your photos are only read. */
'use strict';

/** src: {album} or {ids, paths, title}. Main choices: save copies to a folder you pick, or share (Messages, Mail, AirDrop…).
    In a browser (not the Mac app) "Save" becomes a .zip download. Website and PDF are under "More". */
async function exportPhotos(src) {
  if (src.album && !src.paths) {
    let items = [], r;   // the server sends at most 1000 at a time
    do { r = await api('/api/photos?' + qs({ album: src.album, limit: 1000, offset: items.length, asc: 1 })); items = items.concat(r.items); } while (r.items.length && items.length < r.total);
    src = { ...src, ids: items.map(x => x.id), paths: items.map(x => x.path) };
  }
  const n = src.ids.length, app = inApp();
  if (!n) return toast('Nothing to export');
  const close = modal(`<h3>Export ${n === 1 ? '1 item' : fmtN(n) + ' items'}</h3>
    <div class="ex-big">
      <button class="ex-opt" data-a="save"><b>${app ? '⤓ Save copies to…' : '⤓ Download'}</b><span>${app ? 'Pick a folder (Desktop, a USB drive…). Your originals stay where they are.' : 'A .zip of the original files.'}</span></button>
      ${app ? '<button class="ex-opt" data-a="share"><b>⇪ Share…</b><span>Messages, Mail, AirDrop, Notes and other apps.</span></button>' : ''}
    </div>
    ${app ? `<div class="ex-fmt"><span class="small muted">Format</span><div class="seg" id="exF" style="margin:0"><button class="on" data-v="orig">Original</button><button data-v="jpeg">Most compatible (JPEG)</button></div></div>
    <div class="small muted" id="exFH">Exactly as on your drive (iPhone photos stay HEIC).</div>` : ''}
    <details class="ex-more"><summary>More: a web page or a PDF of these photos</summary>
      <div class="ex-big" style="margin-top:8px">
        <button class="ex-opt" data-a="site"><b>Website</b><span>A folder with a page anyone can open in a browser.</span></button>
        <button class="ex-opt" data-a="pdf"><b>PDF to print</b><span>One photo per page, with the date.</span></button>
      </div></details>
    <div class="ex-prog" hidden><div class="sm-bar"><i style="width:0%"></i></div><div class="small muted" id="exSt"></div></div>
    <div class="actions" id="exAct"><button class="btn" data-x>Cancel</button></div>`, card => {
    let jpeg = false;
    $('[data-x]', card).onclick = () => close();
    const f = $('#exF', card);
    if (f) f.onclick = e => { const b = e.target.closest('button'); if (!b) return; jpeg = b.dataset.v === 'jpeg';
      $$('#exF button', card).forEach(x => x.classList.toggle('on', x === b));
      $('#exFH', card).textContent = jpeg ? 'Converted to JPEG so any phone, PC or website can open them (videos are copied as they are).' : 'Exactly as on your drive (iPhone photos stay HEIC).'; };
    card.onclick = async e => {   // not addEventListener: the modal card is reused, listeners would stack
      const b = e.target.closest('.ex-opt'); if (!b) return;
      const a = b.dataset.a;
      if (a === 'save' && app) { close(); window.webkit.messageHandlers.app.postMessage('savefiles:' + JSON.stringify({ paths: src.paths, jpeg })); return; }
      if (a === 'share') { close(); window.webkit.messageHandlers.app.postMessage('sharefiles:' + JSON.stringify({ paths: src.paths, jpeg })); return; }
      const kind = a === 'save' ? 'zip' : a;
      const r = await post('/api/export/' + kind, { ids: src.ids, title: src.title || 'Photos' });
      if (r.error) return toast(r.error);
      $$('.ex-big, .ex-fmt, #exFH, .ex-more', card).forEach(x => { x.hidden = true; });
      $('.ex-prog', card).hidden = false;
      watchExport(r.job, card, close, kind);
    };
  });
}
function watchExport(jid, card, close, kind) {
  card._job = jid;
  const tick = async () => {
    const j = await api('/api/export/job/' + jid).catch(() => null);
    if (!j || card._job !== jid || !$('.ex-prog i', card)) return;   // dialog closed (its card is emptied) or replaced
    $('.ex-prog i', card).style.width = (j.total ? 100 * j.done / j.total : 5) + '%';
    $('#exSt', card).textContent = j.error ? j.error : j.finished ? 'Done.' : `Exporting ${j.done} of ${j.total || '…'}`;
    if (!j.finished) return setTimeout(tick, 700);
    if (j.error) return;
    if (kind === 'zip') { location.href = '/api/export/download/' + jid; $('#exSt', card).textContent = 'Downloading…'; setTimeout(close, 1500); return; }
    $('#exAct', card).innerHTML = '<button class="btn" data-x>Close</button><button class="btn" id="exRev">Show in Finder</button><button class="btn filled" id="exOpen">Open</button>';
    $('[data-x]', card).onclick = () => close();
    $('#exRev', card).onclick = () => post('/api/export/reveal', { job: jid });
    $('#exOpen', card).onclick = () => post('/api/export/open', { job: jid });
  };
  tick();
}
async function backupEdits() {
  let card;
  const close = modal(`<h3>Save edited photos as a .zip</h3><div class="muted small">Saves every edited photo plus the edit recipes (so edits can be re-opened and changed) into one .zip file in the app's export folder.</div>
    <div class="ex-prog"><div class="sm-bar"><i style="width:0%"></i></div><div class="small muted" id="exSt">Starting…</div></div>
    <div class="actions" id="exAct"><button class="btn" data-x>Close</button></div>`, c => { card = c; $('[data-x]', c).onclick = () => close(); });
  const r = await post('/api/export/backup', {});
  if (r.error) { $('#exSt', card).textContent = r.error; return; }
  watchExport(r.job, card, close);
}
