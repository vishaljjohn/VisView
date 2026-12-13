/* ⌘K (Ctrl+K) command palette: jump anywhere by typing. "@name" → a person, "/name" → an album, ">" → actions,
   anything else → pages, people, albums and places that match, plus "Search for …" (questions get answered too). */
'use strict';
(function () {
  const PAGES_ = [['Photos', '#/photos', '▦'], ['Explore', '#/explore', '✦'], ['Is this them? (review faces)', '#/review', '☺'], ['People', '#/people', '◉'],
    ['Places', '#/places', '⌖'], ['Videos', '#/videos', '▶'], ['Albums', '#/albums', '▣'], ['Memories', '#/memories', '❖'], ['Life timeline', '#/life', '⌇'],
    ['Pets', '#/pets', '🐾'], ['Favorites', '#/favorites', '☆'], ['Folders', '#/folders', '▤'], ['Clean up', '#/cleanup', '✧'], ['Recently deleted', '#/trash', '🗑'],
    ['Face wall', '#/wall', '▦'], ["Who's with whom", '#/constellation', '◉'], ['Birthdays', '#/birthdays', '🎂'], ['Settings', '#/settings', '⚙']];
  const ACTIONS = () => [
    ['Appearance (theme, accent colour)…', () => typeof openAppearance === 'function' && openAppearance(), '◐'],
    ['Back up my edits…', () => typeof backupEdits === 'function' && backupEdits(), '⤓'],
    ['Look for new photos (quick scan)', () => typeof quietScan === 'function' && quietScan(), '↻'],
    ['Bigger thumbnails', () => typeof gridZoom === 'function' && gridZoom(1), '＋'],
    ['Smaller thumbnails', () => typeof gridZoom === 'function' && gridZoom(-1), '－'],
  ];
  let albums = null, places = null;
  const norm = s => (s || '').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '');
  const score = (text, q) => { const t = norm(text); if (!q) return 1; if (t.startsWith(q)) return 3; if (t.split(/\s+/).some(w => w.startsWith(q))) return 2; return t.includes(q) ? 1 : 0; };
  const S0 = -1e9;   // no match: never shown, whatever the bonus
  const sc = (text, q) => score(text, q) || S0;

  async function items(raw) {
    const mode = raw[0] === '@' ? 'person' : raw[0] === '/' ? 'album' : raw[0] === '>' ? 'action' : 'all';
    const q = norm(mode === 'all' ? raw.trim() : raw.slice(1).trim());
    const out = [];
    const add = (arr) => out.push(...arr.filter(x => x.s > 0));
    if (mode === 'action' || (mode === 'all' && q)) add(ACTIONS().map(([l, fn, i]) => ({ l, i, fn, s: sc(l, q) - (mode === 'all' ? 1 : 0), k: 'Action' })));
    if (mode === 'all') add(PAGES_.map(([l, href, i]) => ({ l, i, href, s: sc(l, q) + 0.5, k: 'Page' })));
    if (mode === 'person' || (mode === 'all' && q)) {
      const ppl = await getPeople().catch(() => []);
      add(ppl.filter(p => !p.hidden && (p.name || mode === 'person')).map(p => ({ l: p.name || p.label || ('Person ' + p.id), img: avatar(p), href: '#/person/' + p.id,
        sub: nItems(p.nfiles || 0), s: sc(p.name || p.label || '', q) + (p.name ? 0.4 : 0) + Math.min(0.3, (p.nfiles || 0) / 3000), k: 'Person' })));
    }
    if (mode === 'album' || (mode === 'all' && q)) {
      albums = albums || (await api('/api/albums').catch(() => ({ albums: [] }))).albums;
      add(albums.map(a => ({ l: a.name, i: '▣', href: '#/album/' + a.id, sub: nItems(a.count || a.n || 0), s: sc(a.name, q) + 0.3, k: 'Album' })));
    }
    if (mode === 'all' && q.length >= 2) {
      places = places || (await api('/api/places').catch(() => ({})));
      add((places.places || []).filter(p => p.locality).map(p => ({ l: p.locality, img: '/thumb/' + p.cover, sub: [p.country, nItems(p.n)].filter(Boolean).join(' · '),
        href: '#/place?' + qs({ locality: p.locality, country: p.country, nocountry: p.country ? null : 1, title: p.locality }), s: sc(p.locality, q) + 0.2, k: 'Place' })));
    }
    out.sort((a, b) => b.s - a.s);
    const top = out.slice(0, 12);
    if (mode === 'all' && raw.trim()) top.splice(Math.min(top.length, top.length && top[0].s >= 3 ? 1 : 0), 0, { l: `Search for “${raw.trim()}”`, i: '⌕', href: '#/search?' + qs({ q: raw.trim() }), k: 'Search' });
    return top;
  }

  function open() {
    if ($('.pal-wrap')) return;
    const wrap = h('div', 'pal-wrap');
    wrap.innerHTML = `<div class="pal"><input class="pal-in" placeholder="Go to…  (@person, /album, > actions)" spellcheck="false" autocomplete="off"><div class="pal-list"></div>
      <div class="pal-foot small muted">↑↓ to choose · ⏎ to open · esc to close</div></div>`;
    document.body.appendChild(wrap);
    const inp = $('.pal-in', wrap), list = $('.pal-list', wrap);
    let cur = [], sel = 0, seq = 0;
    const close = () => wrap.remove();
    const draw = () => {
      list.innerHTML = cur.map((x, n) => `<div class="pal-it${n === sel ? ' on' : ''}" data-n="${n}">${x.img ? `<img src="${x.img}">` : `<span class="pal-i">${x.i || '•'}</span>`}
        <span class="pal-l">${esc(x.l)}</span>${x.sub ? `<span class="pal-sub">${esc(x.sub)}</span>` : ''}<span class="pal-k">${x.k}</span></div>`).join('') || '<div class="pal-empty muted">Nothing found</div>';
      const on = $('.pal-it.on', list); if (on) on.scrollIntoView({ block: 'nearest' });
    };
    const go = x => { if (!x) return; close(); if (x.fn) x.fn(); else location.hash = x.href; };
    const refresh = async () => { const my = ++seq; const r = await items(inp.value); if (my !== seq) return; cur = r; sel = 0; draw(); };
    inp.oninput = refresh;
    inp.onkeydown = e => {
      if (e.key === 'ArrowDown') { sel = Math.min(cur.length - 1, sel + 1); draw(); e.preventDefault(); }
      else if (e.key === 'ArrowUp') { sel = Math.max(0, sel - 1); draw(); e.preventDefault(); }
      else if (e.key === 'Enter') { go(cur[sel]); e.preventDefault(); }
      else if (e.key === 'Escape') { close(); e.preventDefault(); e.stopPropagation(); }
    };
    list.onclick = e => { const it = e.target.closest('.pal-it'); if (it) go(cur[+it.dataset.n]); };
    list.onmousemove = e => { const it = e.target.closest('.pal-it'); if (it && +it.dataset.n !== sel) { sel = +it.dataset.n; draw(); } };
    wrap.onclick = e => { if (e.target === wrap) close(); };
    inp.focus(); refresh();
  }
  window.openPalette = open;
  addEventListener('keydown', e => {
    if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'k') {
      if (window.ED && ED.isOpen && ED.isOpen()) return;
      e.preventDefault(); e.stopPropagation(); $('.pal-wrap') ? $('.pal-wrap').remove() : open();
    }
  }, true);
  window.addEventListener('hashchange', () => { albums = null; });
})();
