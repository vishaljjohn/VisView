/* Star ratings and captions (plugins/ratings.py): ★ 1–5 and a caption in the viewer's Info panel, keys 1–5 / 0 in the
   viewer, "Rate" in the selection bar, the #/rated page, and the "Write XMP sidecar files" switch in Settings › Library. */
'use strict';
(function () {
  const stars = (n, big) => [1, 2, 3, 4, 5].map(i => `<button class="rt-star${i <= (n || 0) ? ' on' : ''}" data-star="${i}" title="${i} star${i > 1 ? 's' : ''}"${big ? ' style="font-size:24px"' : ''}>★</button>`).join('');

  async function rate(ids, n) {
    const j = await post('/api/meta', { files: ids, rating: n });
    if (j.error) return toast(j.error);
    toast(n ? `${ids.length === 1 ? '' : ids.length + ' photos: '}${'★'.repeat(n)}` : 'Rating removed');
    return j;
  }

  INFO_ROWS.push(async (f, box) => {
    if (!f || !f.id) return;
    const m = await api('/api/meta/' + f.id).catch(() => null);
    if (!m || !box.isConnected || V.file !== f) return;
    box.innerHTML = `<div class="rt-row"><span class="rt-stars">${stars(m.rating)}</span>${m.rating ? '<button class="icon-btn rt-clear" title="Remove the rating (0)">✕</button>' : ''}</div>
      <textarea class="rt-cap" rows="1" placeholder="Add a caption" maxlength="2000">${esc(m.caption || '')}</textarea>`;
    const cap = $('.rt-cap', box);
    const fit = () => { cap.style.height = 'auto'; cap.style.height = cap.scrollHeight + 'px'; };
    fit(); cap.oninput = fit;
    cap.onkeydown = e => { e.stopPropagation(); if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); cap.blur(); } if (e.key === 'Escape') { cap.value = m.caption || ''; cap.blur(); } };
    cap.onblur = async () => {
      const v = cap.value.trim();
      if (v === (m.caption || '')) return;
      const j = await post('/api/meta', { files: [f.id], caption: v });
      if (j.error) return toast(j.error);
      m.caption = v; toast(v ? 'Caption saved' + (j.xmp ? ' (and in the XMP file)' : '') : 'Caption removed');
    };
    $$('[data-star]', box).forEach(b => b.onclick = async () => {
      const n = +b.dataset.star === m.rating ? 0 : +b.dataset.star;   // tap the same star again to clear
      if (await rate([f.id], n)) renderPanel();
    });
    const cl = $('.rt-clear', box); if (cl) cl.onclick = async () => { if (await rate([f.id], 0)) renderPanel(); };
  });

  // keys 1–5 rate the open photo, 0 clears (not while typing)
  document.addEventListener('keydown', async e => {
    if (typeof V === 'undefined' || !V.file || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.target.closest && e.target.closest('input, textarea, [contenteditable]')) return;
    if (!/^[0-5]$/.test(e.key) || $('#viewer').hidden || !$('#modal').hidden) return;
    e.preventDefault();
    if (await rate([V.file.id], +e.key) && V.panel === 'info') renderPanel();
  });

  SEL_ACTIONS.push(ids => [{
    label: '★ Rate…', fn: () => modal(`<h3>Rate ${ids.length === 1 ? 'this photo' : ids.length + ' photos'}</h3><div class="rt-stars" style="margin:8px 0">${stars(0, true)}</div>
      <div class="actions"><button class="btn" data-clear>Remove rating</button><button class="btn" data-x>Cancel</button></div>`, (card, close) => {
      $$('[data-star]', card).forEach(b => b.onclick = () => { close(); rate(ids, +b.dataset.star); });
      $('[data-clear]', card).onclick = () => { close(); rate(ids, 0); };
      $('[data-x]', card).onclick = close;
    }),
  }]);

  PAGES.rated = async q => {
    const min = +q.get('min') || 1;
    return pageGridPage('Rated', { rating: min }, {
      scrubber: true,
      right: `<span class="rt-filter">${[1, 2, 3, 4, 5].map(i => `<a class="chip${i === min ? ' on' : ''}" href="#/rated?min=${i}">${'★'.repeat(i)}${i < 5 ? '+' : ''}</a>`).join(' ')}</span>`,
      empty: 'No rated photos yet. Open a photo and press 1–5, or tap the stars in Info.',
    });
  };
  const fav = document.querySelector('a[data-nav="favorites"]');
  if (fav && !document.querySelector('a[data-nav="rated"]')) {
    const a = document.createElement('a'); a.href = '#/rated'; a.dataset.nav = 'rated'; a.innerHTML = '<span class="ni">★</span>Rated';
    fav.after(a);
  }

  // Settings › Library: the XMP switch
  addEventListener('hashchange', addSwitch); setTimeout(addSwitch, 500);
  async function addSwitch() {
    if (!location.hash.startsWith('#/settings')) return;
    for (let i = 0; i < 40 && !(document.querySelector('#stp-lib .stat')); i++) await new Promise(r => setTimeout(r, 100));
    const lib = document.querySelector('#stp-lib'); if (!lib || $('#rtXmp', lib)) return;
    const s = await api('/api/meta/settings').catch(() => ({}));
    lib.insertAdjacentHTML('beforeend', `<div class="st-sw" style="margin-top:12px"><label><input type="checkbox" id="rtXmp" ${s.xmp ? 'checked' : ''}><span>Write XMP sidecar files</span></label>
      <div class="muted small">When you rate, caption, or fix a date or place, also save it in a small <code>.xmp</code> file next to the photo, so Lightroom, digiKam, darktable and Immich see it too. The photo itself is never changed. Ratings and captions in XMP files made by those apps are read in either way.</div></div>`);
    $('#rtXmp', lib).onchange = async e => { await post('/api/meta/settings', { xmp: e.target.checked }); toast(e.target.checked ? 'XMP files on' : 'XMP files off'); };
  }
})();
