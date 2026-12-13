// Memories (cards row, slideshow page) + birthdays/ages.  Server: plugins/memories.py
(() => {
  const cardHTML = m => `<div class="mem-card" data-id="${esc(m.id)}"${m.person ? ` data-person="${m.person}"` : ''}><img loading="lazy" src="/thumb/${m.cover}"><div class="mem-t">${esc(m.title)}<small>${esc(m.subtitle || '')}</small></div><button class="mem-x" title="Remove this memory">✕</button></div>`;
  // remove a memory you don't want (✕ on the card); for a memory about someone, also "don't show memories of them"
  async function hideMenu(btn, id, person, after) {
    const ps = person ? await getPeople().catch(() => []) : [];
    const p = ps.find(x => x.id === person);
    const hide = async body => {
      await post('/api/memories2/hide', body); cardsP = null; after();
      toast(body.person ? `Memories of ${p ? p.label : 'them'} won't be shown` : 'Memory removed', 'Undo', async () => { await post('/api/memories2/hide', { ...body, on: false }); cardsP = null; route(); });
    };
    showMenu(btn, [['Remove this memory', () => hide({ id })], ...(p ? [[`Don't show memories of ${p.label}`, () => hide({ person })]] : [])]);
  }
  window.memoryHideMenu = hideMenu;
  const open = e => {
    const x = e.target.closest('.mem-x'), c = e.target.closest('.mem-card');
    if (x && c) { e.stopPropagation(); const box = c.parentElement; return hideMenu(x, c.dataset.id, +c.dataset.person || null, () => { c.remove(); if (box && !box.children.length) box.remove(); }); }
    if (c) location.hash = '#/memories?id=' + encodeURIComponent(c.dataset.id);
  };
  let cardsP = null, cardsDay = '';
  const getCards = () => {
    const d = new Date().toDateString();
    if (!cardsP || cardsDay !== d) { cardsDay = d; cardsP = api('/api/memories2').catch(e => { cardsP = null; throw e; }); }
    return cardsP;
  };

  window.renderMemories = async box => {
    try {
      const ms = await getCards();
      if (!box.isConnected) return;
      if (!ms.length) { box.remove(); return; }
      box.innerHTML = ms.map(cardHTML).join('');
      box.onclick = open;
    } catch (e) { box.remove(); }
  };

  async function slideshow(id) {
    const v = view();
    const m = await api('/api/memories2/' + encodeURIComponent(id));
    if (!v.isConnected) return;   // the user went to another page meanwhile
    if (m.error) { v.innerHTML = '<div class="empty">This memory is not available today.<br><br><a class="btn" href="#/memories">All memories</a></div>'; return; }
    const ids = (m.slideshow && m.slideshow.length ? m.slideshow : m.ids).slice(0, 12);
    v.innerHTML = title(esc(m.title), `<a class="btn" href="#/memories">All memories</a>`) +
      `<div class="mem-show" id="memShow"><div class="mem-bars">${ids.map((_, i) => `<i data-i="${i}"></i>`).join('')}</div>
        <div class="mem-cap"><span>${esc(m.subtitle || '')}</span></div>
        <img id="memA"><img id="memB"><button class="mem-nav l" title="Previous">‹</button><button class="mem-nav r" title="Next">›</button></div>
       <div class="mem-actions"><a class="btn filled" href="${esc(m.link)}">See all photos${m.n ? ' (' + fmtN(m.n) + ')' : ''}</a>
        <button class="btn" id="memPlay">Pause</button><button class="btn" id="memHide" title="Don't show this memory again">Remove memory</button><span class="muted small">Space pauses, arrows move</span></div>
       <div class="mem-thumbs">${m.ids.map(i => `<img loading="lazy" data-f="${i}" src="/thumb/${i}">`).join('')}</div>`;
    $('.mem-thumbs', v).onclick = e => { const t = e.target.closest('img'); if (t) openFile(+t.dataset.f); };
    const show = $('#memShow'), imgs = [$('#memA'), $('#memB')], bars = $$('.mem-bars i', show);
    let idx = -1, front = 0, timer = null, paused = false;
    const alive = () => show.isConnected;
    const preload = i => { const im = new Image(); im.src = '/preview/' + ids[(i + ids.length) % ids.length]; };
    const go = i => {
      if (!alive()) return;
      idx = (i + ids.length) % ids.length;
      const nxt = imgs[1 - front], old = imgs[front];
      const src = '/preview/' + ids[idx];
      const apply = () => {
        nxt.classList.remove('kb', 'on'); void nxt.offsetWidth;
        nxt.classList.add('on', 'kb'); old.classList.remove('on'); front = 1 - front;
      };
      nxt.onload = apply; nxt.onerror = apply; nxt.src = src;
      bars.forEach((b, j) => { b.className = j < idx ? 'done' : j === idx ? 'cur' : ''; if (j === idx) { void b.offsetWidth; } });
      preload(idx + 1);
      schedule();
    };
    const schedule = () => { clearTimeout(timer); if (!paused) timer = setTimeout(() => { if (!alive()) return; if (idx >= ids.length - 1) idx = -1; go(idx + 1); }, 4000); };
    const setPaused = p => {
      paused = p; show.classList.toggle('paused', p); $('#memPlay').textContent = p ? 'Play' : 'Pause';
      imgs.forEach(i => i.style.animationPlayState = p ? 'paused' : '');
      if (p) clearTimeout(timer); else go(idx);
    };
    const key = e => {
      if (!alive()) { removeEventListener('keydown', key); return; }
      if (!$('#viewer').hidden || /INPUT|TEXTAREA/.test(document.activeElement.tagName)) return;
      if (e.key === ' ') { e.preventDefault(); setPaused(!paused); }
      else if (e.key === 'ArrowRight') go(idx + 1);
      else if (e.key === 'ArrowLeft') go(idx - 1);
    };
    addEventListener('keydown', key);
    show.onmouseenter = () => { if (!paused) { show._hp = true; setPaused(true); } };
    show.onmouseleave = () => { if (show._hp) { show._hp = false; setPaused(false); } };
    $('.mem-nav.l', show).onclick = () => go(idx - 1);
    $('.mem-nav.r', show).onclick = () => go(idx + 1);
    bars.forEach(b => b.onclick = () => go(+b.dataset.i));
    $('#memPlay').onclick = () => { show._hp = false; setPaused(!paused); };
    $('#memHide').onclick = e => hideMenu(e.currentTarget, m.id, (m.id.match(/^(?:bday|spot|last|then)-(\d+)/) || [])[1] ? +m.id.match(/^(?:bday|spot|last|then)-(\d+)/)[1] : null, () => { location.hash = '#/memories'; });
    go(0);
  }

  PAGES.memories = async q => {
    const id = q && q.get && q.get('id');
    if (id) return slideshow(id);
    const v0 = view();
    const ms = await getCards();
    if (!v0.isConnected) return;
    v0.innerHTML = title('Memories', `<a class="btn" href="#/birthdays">Birthdays…</a>`) +
      (ms.length ? `<div class="mem-grid">${ms.map(cardHTML).join('')}</div>` : '<div class="empty">No memories yet today.</div>');
    $('.mem-grid') && ($('.mem-grid').onclick = open);
  };

  /** Settings › Memories: what you removed, to show again */
  window.memoriesHiddenPanel = async box => {
    const r = await api('/api/memories2/hidden').catch(() => ({ memories: [], people: [] }));
    if (!r.memories.length && !r.people.length) { box.innerHTML = '<span class="muted">No memories removed. Use ✕ on a memory to remove one you don\'t want.</span>'; return; }
    box.innerHTML = `${r.people.map(p => `<div class="row mh-row"><span>Memories of <b>${esc(p.name)}</b></span><div class="grow"></div><button class="btn" data-p="${p.id}">Show again</button></div>`).join('')}
      ${r.memories.map(m => `<div class="row mh-row">${m.cover ? `<img src="/thumb/${m.cover}">` : ''}<span>${esc(m.title || 'Memory')} <span class="muted small">${esc(m.subtitle || '')}</span></span><div class="grow"></div><button class="btn" data-k="${esc(m.key)}">Show again</button></div>`).join('')}`;
    box.onclick = async e => {
      const b = e.target.closest('button'); if (!b) return;
      await post('/api/memories2/hide', b.dataset.p ? { person: +b.dataset.p, on: false } : { id: b.dataset.k, on: false });
      cardsP = null; memoriesHiddenPanel(box);
    };
  };

  PAGES.birthdays = async () => {
    const v0 = view();
    const [people, bd] = await Promise.all([getPeople(), api('/api/memories2/birthday')]);
    if (!v0.isConnected) return;
    const bs = bd.birthdays || {};
    const named = people.filter(p => p.name && !p.hidden).sort((a, b) => a.name.localeCompare(b.name));
    const v = view();
    v.innerHTML = title('Birthdays', `<a class="btn" href="#/memories">Memories</a>`) +
      `<div class="muted">Set a birthday to get "Happy birthday" memories and see ages in the photo viewer (⋮ › Ages in this photo).</div>
       <div class="mem-bd">${named.map(p => `<div>${esc(p.name)}</div><input type="date" data-p="${p.id}" value="${esc((bs[p.id] || '').replace(/^0000/, ''))}"><button class="btn" data-c="${p.id}">Clear</button>`).join('')}</div>`;
    const save = async (pid, val) => { await post('/api/memories2/birthday', { person_id: pid, birthday: val || null }); toast(val ? 'Birthday saved' : 'Birthday cleared'); };
    $$('input[data-p]', v).forEach(i => i.onchange = () => save(+i.dataset.p, i.value));
    $$('button[data-c]', v).forEach(b => b.onclick = () => { const i = $(`input[data-p="${b.dataset.c}"]`, v); i.value = ''; save(+b.dataset.c, ''); });
  };

  VIEWER_MENU.push(file => [['Ages in this photo', async () => {
    const id = file && file.id;
    let r = { ages: [] };
    try { r = await api('/api/memories2/age?file=' + id); } catch (e) { }
    modal(`<h3>Ages in this photo</h3>` + (r.ages.length
      ? `<ul class="mem-age">${r.ages.map(a => `<li>${esc(a.name)} — ${a.age_years < 1 ? 'under 1 year old' : a.age_years + ' year' + (a.age_years === 1 ? '' : 's') + ' old'}</li>`).join('')}</ul>`
      : `<div class="muted">No birthdays set for the people in this photo.</div>`) +
      `<div class="actions"><a class="btn" href="#/birthdays" data-x>Set birthdays</a><button class="btn filled" data-ok>Close</button></div>`,
      (card, close) => { $('[data-ok]', card).onclick = close; $('[data-x]', card).onclick = close; });
  }]]);
})();
