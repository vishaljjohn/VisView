/* Sensitive photos (plugins/sensitive.py): photos the nudity check flags are hidden automatically. A popup (and a Mac
   notification) says so; the Hidden page lists them under "Needs review", a photo grid like any other (click to open):
   keep hidden, or show them in the library again. */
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

  // "Needs review" on the Hidden page (hidden.js calls this once the page is unlocked): a normal photo grid
  window.sensitiveBox = async host => {
    const p = await api('/api/sensitive/pending');
    const box = document.createElement('div'); box.className = 'sens-box'; host.appendChild(box);
    box.innerHTML = `<label class="sens-auto"><input type="checkbox" ${p.auto ? 'checked' : ''}> Hide photos that may contain nudity automatically (checked on this Mac, nothing is uploaded)</label>
      <div class="sens-rev"><div class="sens-h"><b class="sens-n">Needs review</b><span class="muted small">The app hid these because they may contain nudity. Click one to open it, or select some.</span>
      <span class="grow"></span><button class="btn" data-a="show">Show all in library</button><button class="btn filled" data-a="keep">Keep all hidden</button></div></div>`;
    $('.sens-auto input', box).onchange = async e => { p.auto = e.target.checked; await post('/api/sensitive/settings', { auto: p.auto }); toast(p.auto ? 'Photos that may contain nudity will be hidden automatically' : 'Automatic hiding is off (hidden photos stay hidden)'); };
    const rev = $('.sens-rev', box);
    const answer = async (ids, show) => {
      await post('/api/sensitive/answer', { files: ids, answer: show ? 'show' : 'keep' });
      toast(show ? `${ids.length} back in your library` : `${ids.length} kept in Hidden`);
      if (show && typeof refreshStats === 'function') refreshStats();
      route();   // kept ones move to the Hidden grid below
    };
    const grid = new Grid(rev, { private: 1, review: 1 }, {
      noMonths: true,
      onLoad: g => { rev.hidden = !g.total; $('.sens-n', box).textContent = `Needs review · ${fmtN(g.total || 0)}`; },
      selActions: ids => [{ label: 'Show in library', fn: () => answer(ids, true) }, { label: 'Keep hidden', primary: true, fn: () => answer(ids, false) }],
    });
    rev.querySelectorAll('[data-a]').forEach(b => b.onclick = () => answer(grid.items.map(x => x.id), b.dataset.a === 'show'));
  };
})();
