/* Quick name (#/quickname, plugins/quickname.py): name many faces fast. "Loose faces" = faces in no group, bundled with
   look-alikes, with the person they most likely are; "Small groups" = groups of ≤ 5 faces and who they look like.
   Keys on the top card: Y yes · P pick someone · X not a face (or "different" for groups) · S skip · Z see the whole photo.
   ⌕ on a face (or Z) opens the whole photo with that face outlined, to zoom and pan for context. */
'use strict';
(function () {
  const SKIP = 'qn.skip';
  const skipped = () => new Set(JSON.parse(localStorage.getItem(SKIP) || '[]'));
  const skip = k => { const s = skipped(); s.add(k); localStorage.setItem(SKIP, JSON.stringify([...s].slice(-3000))); };
  let keyHandler = null;

  PAGES.quickname = async q => {
    const v = view(), tab = (q && q.get('tab')) || 'faces';
    const sm = await api('/api/quick/summary');
    v.innerHTML = title('Quick name') + `<p class="muted qn-intro">Faces that aren't in any group yet, and very small groups, with who they most likely are. Answer with the buttons or keys: <b>Y</b> yes · <b>P</b> pick someone · <b>X</b> ${tab === 'faces' ? 'not a face' : 'different person'} · <b>S</b> skip · <b>Z</b> or ⌕ on a face: see the whole photo.</p>
      <div class="cu-tabs"><button class="cu-tab${tab === 'faces' ? ' on' : ''}" data-t="faces">Loose faces (${fmtN(sm.faces || 0)})</button><button class="cu-tab${tab === 'groups' ? ' on' : ''}" data-t="groups">Small groups (${fmtN(sm.groups || 0)})</button></div><div id="qnList"></div><div class="cu-more" id="qnMore"></div>`;
    v.querySelectorAll('[data-t]').forEach(b => b.onclick = () => { location.hash = '#/quickname?tab=' + b.dataset.t; });
    if (keyHandler) removeEventListener('keydown', keyHandler);
    keyHandler = e => {
      if (!location.hash.startsWith('#/quickname') || e.metaKey || e.ctrlKey || /INPUT|TEXTAREA/.test(document.activeElement.tagName) || !$('#modal').hidden) return;
      if ($('#qnZoom')) return;
      const card = $('#qnList .qn-card'); if (!card) return;
      if (e.key.toLowerCase() === 'z') { const f = card.querySelector('.qn-f.sel') || card.querySelector('.qn-f'); if (f) { e.preventDefault(); zoomFace(+f.dataset.f); } return; }
      const b = card.querySelector(`[data-k="${e.key.toLowerCase()}"]`);
      if (b) { e.preventDefault(); b.click(); }
    };
    addEventListener('keydown', keyHandler);
    (tab === 'faces' ? loose : small)($('#qnList'), $('#qnMore'));
  };

  function faceStrip(ids, sel) {
    return `<div class="qn-faces">${ids.slice(0, 48).map(id => `<div class="qn-f${sel.has(id) ? ' sel' : ''}" data-f="${id}"><img loading="lazy" src="${faceURL(id)}"><button class="qn-z" title="See the whole photo (Z)">⌕</button></div>`).join('')}${ids.length > 48 ? `<span class="muted small">+${ids.length - 48} more (included)</span>` : ''}</div>`;
  }
  const who = (p, sim, sure) => p ? `<span class="qn-who"><img src="${avatar(p)}"><span>${sure ? 'Is this' : 'Maybe'} <b>${esc(p.label)}</b>?</span><span class="muted small">${Math.round(sim * 100)}%</span></span>` : '<span class="muted">Who is this?</span>';

  // after answers the server works the suggestions out again (POST /api/quick/refresh); a new version starts the list over
  const answered = () => post('/api/quick/refresh', {}).catch(() => {});

  async function pager(list, more, url, render) {
    let offset = 0, total = 0, ver = null;
    const sk = skipped(), shown = new Set();
    async function load() {
      more.innerHTML = '<span class="muted">Loading…</span>';
      let r = await api(url + '?' + qs({ offset, limit: 20 }));
      if (ver !== null && r.version !== ver && offset) { offset = 0; r = await api(url + '?' + qs({ offset, limit: 20 })); }
      ver = r.version;
      total = r.total; offset += r.items.length;
      const key = it => it.key !== undefined ? 'b' + it.faces[0] : 'g' + it.person;   // a bundle's key changes on refresh; its faces don't
      r.items.filter(it => !sk.has(String(it.key ?? it.person)) && !shown.has(key(it))).forEach(it => { shown.add(key(it)); list.appendChild(render(it, done)); });
      more.innerHTML = '';
      if (!list.children.length && offset < total) return load();
      if (!list.children.length) more.innerHTML = '<div class="empty">Nothing left to name here. New suggestions come after each scan.</div>';
      else if (offset < total) { const b = h('button', 'btn', 'Show more'); b.onclick = load; more.appendChild(b); }
    }
    function done(card, didAnswer) { card.remove(); if (didAnswer) answered(); if (!list.children.length) load(); }
    load();
  }

  function loose(list, more) {
    pager(list, more, '/api/quick/faces', (b, done) => {
      const el = h('div', 'qn-card'); const sel = new Set(b.pre || b.faces);   // only faces that themselves look like the suggestion
      const draw = () => {
        el.innerHTML = `<div class="qn-head">${who(b.who, b.sim, b.sure)}<span class="muted small">${b.faces.length} face${b.faces.length > 1 ? 's' : ''}${sel.size < b.faces.length ? ` · ${sel.size} selected` : ''}</span><div class="grow"></div>
          ${b.who ? `<button class="btn filled" data-k="y">Yes, ${esc(b.who.label)}</button>` : ''}<button class="btn" data-k="p">${b.who ? 'Someone else…' : 'Name…'}</button>
          <button class="btn" data-k="x">Not a face</button><button class="btn" data-k="s">Skip</button></div>${faceStrip(b.faces, sel)}`;
        el.querySelectorAll('.qn-f').forEach(t => t.onclick = () => { const id = +t.dataset.f; sel.has(id) ? sel.delete(id) : sel.add(id); draw(); });
        const ids = () => b.faces.filter(id => sel.has(id));
        const after = msg => { toast(msg); peopleChanged(); if (sel.size === b.faces.length) return done(el, true); answered(); b.faces = b.faces.filter(id => !sel.has(id)); sel.clear(); b.who = null; b.faces.forEach(id => sel.add(id)); draw(); };
        const y = el.querySelector('[data-k="y"]');
        if (y) y.onclick = async () => { if (!sel.size) return; await post('/api/faces/move', { faces: ids(), person: b.who.id }); after(`${sel.size} labeled as ${b.who.label}`); };
        el.querySelector('[data-k="p"]').onclick = async () => {
          if (!sel.size) return;
          const p = await pickPerson('Who is this?');
          if (!p) return;
          if (p.id) await post('/api/faces/move', { faces: ids(), person: p.id }); else await post('/api/person/new', { name: p.name, faces: ids() });
          after(`${sel.size} labeled as ${p.label || p.name}`);
        };
        el.querySelector('[data-k="x"]').onclick = async () => { if (!sel.size) return; const f = ids(); await post('/api/faces/ignore', { faces: f }); toast(`${f.length} removed`, 'Undo', async () => { await post('/api/faces/unignore', { faces: f }); route(); }); if (sel.size === b.faces.length) return done(el, true); b.faces = b.faces.filter(id => !sel.has(id)); sel.clear(); b.faces.forEach(id => sel.add(id)); draw(); };
        el.querySelector('[data-k="s"]').onclick = () => { skip(String(b.key)); done(el); };
      };
      draw();
      return el;
    });
  }

  function small(list, more) {
    pager(list, more, '/api/quick/groups', (g, done) => {
      const el = h('div', 'qn-card qn-g');   // nothing to pick here: faces at full strength
      el.innerHTML = `<div class="qn-head">${g.target ? who(g.target, g.sim, g.sure).replace('Is this', 'Same person as').replace('Maybe', 'Maybe the same as') : '<span class="muted">Who is this?</span>'}<span class="muted small">group of ${g.faces.length}</span><div class="grow"></div>
        ${g.target ? `<button class="btn filled" data-k="y">Yes, merge</button>` : ''}<button class="btn" data-k="p">Name…</button>
        ${g.target ? '<button class="btn" data-k="x">Different person</button>' : ''}<button class="btn" data-k="s">Skip</button></div>
        ${g.target && (g.target_faces || []).length ? `<div class="qn-cmp"><div class="qn-lab muted small">This group</div>${faceStrip(g.faces, new Set())}<div class="qn-lab muted small">${esc(g.target.label)}</div>${faceStrip(g.target_faces, new Set())}</div>` : faceStrip(g.faces, new Set())}`;
      el.querySelectorAll('.qn-f').forEach(t => t.onclick = () => { location.hash = '#/person/' + (g.target_faces && g.target_faces.includes(+t.dataset.f) ? g.target.id : g.person); });
      const y = el.querySelector('[data-k="y"]');
      if (y) y.onclick = async () => { await post('/api/review/answer', { type: 'pair', a: g.person, b: g.target.id, answer: 'yes' }); toast(`Merged into ${g.target.label}`); peopleChanged(); done(el, true); };
      const x = el.querySelector('[data-k="x"]');
      if (x) x.onclick = async () => { await post('/api/review/answer', { type: 'pair', a: g.person, b: g.target.id, answer: 'no' }); toast('Kept apart'); done(el, true); };
      el.querySelector('[data-k="p"]').onclick = async () => {
        const p = await pickPerson('Who is this?', g.person);
        if (!p) return;
        if (p.id) await post('/api/person/merge', { src: g.person, dst: p.id }); else await post('/api/person/rename', { id: g.person, name: p.name });
        toast(p.id ? `Merged into ${p.label}` : `Named ${p.name}`); peopleChanged(); done(el, true);
      };
      el.querySelector('[data-k="s"]').onclick = () => { skip(String(g.person)); done(el); };
      return el;
    });
  }

  // ⌕ on a face: open the zoom view (before the tile's own click, which selects the face)
  document.addEventListener('click', e => {
    const z = e.target.closest('.qn-z'); if (!z) return;
    e.stopPropagation(); e.preventDefault();
    zoomFace(+z.closest('.qn-f').dataset.f);
  }, true);

  /** The whole photo a face is in, the face outlined. Scroll or pinch to zoom (around the pointer), drag to move,
      + / − / Fit / Face buttons, Esc or click outside to close. */
  async function zoomFace(faceId) {
    const w = await api('/api/quick/where/' + faceId).catch(() => null);
    if (!w || w.error) return toast('Couldn’t open this photo');
    const ov = h('div'); ov.id = 'qnZoom';
    const src = w.kind === 'video' ? '/thumb/' + w.file : '/preview/' + w.file;
    ov.innerHTML = `<div class="qz-bar"><span class="muted small">${w.kind === 'video' ? 'A frame of the video' : 'The whole photo'} · scroll or pinch to zoom, drag to move</span><div class="grow"></div>
        <button class="btn" data-z="out" title="Zoom out (−)">−</button><button class="btn" data-z="in" title="Zoom in (+)">+</button>
        <button class="btn" data-z="fit" title="Whole photo (0)">Fit</button><button class="btn" data-z="face" title="Zoom to the face (F)">Face</button>
        <button class="btn" data-z="open" title="Open in the viewer">Open photo</button><button class="btn filled" data-z="close" title="Close (Esc)">Close</button></div>
      <div class="qz-stage"><div class="qz-wrap"><img src="${src}" draggable="false">${w.kind === 'video' ? '' : `<div class="qz-box" style="left:${w.x * 100}%;top:${w.y * 100}%;width:${w.w * 100}%;height:${w.h * 100}%"></div>`}</div></div>`;
    document.body.appendChild(ov);
    const stage = $('.qz-stage', ov), wrap = $('.qz-wrap', ov), img = $('img', ov);
    let sc = 1, tx = 0, ty = 0, base = 1;
    const apply = () => { wrap.style.transform = `translate(${tx}px, ${ty}px) scale(${sc})`; };
    const fit = () => {
      const sw = stage.clientWidth, sh = stage.clientHeight, iw = img.naturalWidth || 1, ih = img.naturalHeight || 1;
      base = Math.min(sw / iw, sh / ih);
      wrap.style.width = iw * base + 'px'; wrap.style.height = ih * base + 'px';
      sc = 1; tx = (sw - iw * base) / 2; ty = (sh - ih * base) / 2; apply();
    };
    const zoomAt = (k, cx, cy) => {   // keep the point under (cx, cy) where it is
      const n = Math.max(1, Math.min(12, sc * k)); k = n / sc;
      tx = cx - (cx - tx) * k; ty = cy - (cy - ty) * k; sc = n; apply();
    };
    const toFace = () => {
      if (w.kind === 'video') return;
      fit();
      const W = parseFloat(wrap.style.width), H = parseFloat(wrap.style.height);
      const n = Math.max(1, Math.min(6, 0.45 * Math.min(stage.clientWidth / (w.w * W), stage.clientHeight / (w.h * H))));
      sc = n; tx = stage.clientWidth / 2 - (w.x + w.w / 2) * W * n; ty = stage.clientHeight / 2 - (w.y + w.h / 2) * H * n; apply();
    };
    img.onload = () => { fit(); if (w.kind !== 'video' && w.w < 0.25) setTimeout(() => { wrap.classList.add('anim'); toFace(); setTimeout(() => wrap.classList.remove('anim'), 400); }, 350); };
    const close = () => { ov.remove(); removeEventListener('keydown', keys, true); };
    const mid = () => [stage.clientWidth / 2, stage.clientHeight / 2];
    const act = a => ({ in: () => zoomAt(1.5, ...mid()), out: () => zoomAt(1 / 1.5, ...mid()), fit, face: toFace, close,
      open: () => { close(); openFile(w.file); } })[a]();
    $('.qz-bar', ov).onclick = e => { const b = e.target.closest('[data-z]'); if (b) act(b.dataset.z); };
    stage.onwheel = e => {
      e.preventDefault();
      const r = stage.getBoundingClientRect();
      zoomAt(Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0025)), e.clientX - r.left, e.clientY - r.top);
    };
    let drag = null;
    stage.onpointerdown = e => { if (e.target === stage && sc === 1) return close(); drag = [e.clientX - tx, e.clientY - ty]; stage.setPointerCapture(e.pointerId); };
    stage.onpointermove = e => { if (drag) { tx = e.clientX - drag[0]; ty = e.clientY - drag[1]; apply(); } };
    stage.onpointerup = () => { drag = null; };
    const keys = e => {
      const k = { Escape: 'close', '+': 'in', '=': 'in', '-': 'out', '0': 'fit', f: 'face', F: 'face' }[e.key];
      if (k) { e.preventDefault(); e.stopPropagation(); act(k); }
    };
    addEventListener('keydown', keys, true);
    addEventListener('resize', () => ov.isConnected && fit(), { once: true });
  }
  window.zoomFace = zoomFace;

  // sidebar entry, under "Is this them?\"
  const rv = document.querySelector('a[data-nav="review"]');
  if (rv && !document.querySelector('a[data-nav="quickname"]')) {
    const a = document.createElement('a'); a.href = '#/quickname'; a.dataset.nav = 'quickname'; a.innerHTML = '<span class="ni">⚡</span>Quick name';
    rv.after(a);
  }
})();
