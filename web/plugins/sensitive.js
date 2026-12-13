/* Sensitive photos (plugins/sensitive.py): photos the nudity check flags are hidden automatically. A popup (and a Mac
   notification) says so; the Hidden page lists them under "Needs review" (blurred until you hover): keep hidden, or show
   them in the library again. */
'use strict';
(function () {
  let busy = false;
  async function check() {
    if (busy) return; busy = true;
    try {
      const p = await api('/api/sensitive/pending');
      if (!p.new) return;
      await post('/api/sensitive/seen', {});
      const what = p.new === 1 ? '1 photo was' : p.new + ' photos were';
      const text = `${what} hidden because ${p.new === 1 ? 'it' : 'they'} may contain nudity. Please review.`;
      if (inApp()) window.webkit.messageHandlers.app.postMessage('notify:' + JSON.stringify({ id: 'sensitive-' + Date.now(), title: 'Photos hidden for review', body: text, hash: '#/hidden' }));
      popup(text);
    } catch (e) { /* server busy: try again later */ } finally { busy = false; }
  }
  function popup(text) {
    let el = document.getElementById('sensPop');
    if (!el) { el = document.createElement('div'); el.id = 'sensPop'; el.className = 'sens-pop'; document.body.appendChild(el); }
    el.innerHTML = `<div class="sp-t">🔒 Hidden for review</div><div class="sp-b">${esc(text)}</div>
      <div class="sp-a"><button class="btn" data-a="later">Later</button><button class="btn filled" data-a="go">Review</button></div>`;
    el.hidden = false;
    el.onclick = e => { const a = e.target.closest('[data-a]'); if (!a) return; el.hidden = true; if (a.dataset.a === 'go') location.hash = '#/hidden'; };
  }
  setTimeout(check, 4000);
  setInterval(check, 60000);   // scans run in the background (new photos are checked after each one)

  // "Needs review" on the Hidden page (hidden.js calls this once the page is unlocked)
  window.sensitiveBox = async (v, grid) => {
    const [p, r] = await Promise.all([api('/api/sensitive/pending'), api('/api/sensitive/review')]);
    const box = document.createElement('div'); box.className = 'sens-box';
    const sel = new Set();
    const draw = () => {
      const items = r.items;
      box.innerHTML = `<label class="sens-auto"><input type="checkbox" ${p.auto ? 'checked' : ''}> Hide photos that may contain nudity automatically (checked on this Mac, nothing is uploaded)</label>` +
        (items.length ? `<div class="sens-h"><b>Needs review · ${items.length}</b><span class="muted small">The app hid these because they may contain nudity. Click photos to pick some, or answer for all.</span></div>
          <div class="sens-btns"><button class="btn" data-a="show">Show ${sel.size ? sel.size + ' selected' : 'all'} in library</button><button class="btn filled" data-a="keep">Keep ${sel.size ? sel.size + ' selected' : 'all'} hidden</button></div>
          <div class="sens-grid">${items.map(it => `<div class="sens-t${sel.has(it.id) ? ' sel' : ''}" data-id="${it.id}" title="${Math.round(it.score * 100)}% sure"><img loading="lazy" src="/thumb/${it.id}">${it.kind === 'video' ? '<span class="sv">▶</span>' : ''}</div>`).join('')}</div>` : '');
      $('.sens-auto input', box).onchange = async e => { p.auto = e.target.checked; await post('/api/sensitive/settings', { auto: p.auto }); toast(p.auto ? 'Photos that may contain nudity will be hidden automatically' : 'Automatic hiding is off (hidden photos stay hidden)'); };
      box.querySelectorAll('.sens-t').forEach(t => {
        t.onclick = () => { const id = +t.dataset.id; sel.has(id) ? sel.delete(id) : sel.add(id); draw(); };
        t.ondblclick = () => open('/preview/' + t.dataset.id, '_blank');
      });
      box.querySelectorAll('[data-a]').forEach(b => b.onclick = async () => {
        const ids = sel.size ? [...sel] : items.map(x => x.id), show = b.dataset.a === 'show';
        await post('/api/sensitive/answer', { files: ids, answer: show ? 'show' : 'keep' });
        r.items = items.filter(x => !ids.includes(x.id)); sel.clear();
        if (show && grid) grid.removeIds(ids);
        toast(show ? `${ids.length} back in your library` : `${ids.length} kept in Hidden`);
        if (show && typeof refreshStats === 'function') refreshStats();
        if (!show && grid) return route();   // kept: they join the Hidden grid below
        draw();
      });
    };
    draw();
    return box;
  };
})();
