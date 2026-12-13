// Pets: cats and dogs grouped into individual pets (server plugin: plugins/pets.py).
(() => {
  const cap = s => s.charAt(0).toUpperCase() + s.slice(1);
  const label = p => p.name || ('Unnamed ' + p.species);
  // A round/square crop of the animal cut from the grid thumbnail (no crop files needed).
  function cropEl(box, cls) {
    const d = h('div', 'pets-crop ' + (cls || ''));
    if (!box || box.file == null) return d;
    const img = new Image();
    img.decoding = 'async';
    img.onload = () => {
      const W = img.naturalWidth, H = img.naturalHeight;
      if (!W || !H) return;
      const S = d.clientWidth || 132;
      const bw = box.w * W, bh = box.h * H;
      const side = Math.min(Math.min(W, H), Math.max(bw, bh) * 1.2);
      const x0 = Math.max(0, Math.min(W - side, (box.x + box.w / 2) * W - side / 2));
      const y0 = Math.max(0, Math.min(H - side, (box.y + box.h / 2) * H - side / 2));
      const k = S / side;
      img.style.width = (W * k) + 'px'; img.style.height = (H * k) + 'px';
      img.style.left = (-x0 * k) + 'px'; img.style.top = (-y0 * k) + 'px';
    };
    img.src = '/thumb/' + box.file;
    d.appendChild(img);
    return d;
  }

  async function empty(v, st) {
    const running = st && st.running;
    v.innerHTML = `<div class="pets-empty"><h2>${running ? 'Looking for pets…' : 'No pets found yet'}</h2>
      <div class="pets-sub">${running ? (st.waiting ? 'Waiting for the photo search index to finish first…' : 'This only reads thumbnails, so it is quick.') : 'Cats and dogs in your photos will be grouped here, one tile per pet.'}</div>
      ${running ? '<div class="pets-bar"><i id="petsBar"></i></div><div class="pets-sub" id="petsMsg"></div>' : '<br><button class="btn filled" id="petsGo">Look for pets</button>'}</div>`;
    const go = $('#petsGo');
    if (go) go.onclick = async () => { await post('/api/pets/scan', {}); pagePets(); };
    if (running) pollEmpty();
  }
  let pollT = null;
  function pollEmpty() {
    clearTimeout(pollT);
    pollT = setTimeout(async () => {
      if (S.route !== 'pets') return;
      const r = await api('/api/pets');
      if (!r.status.running) return pagePets();
      const pr = r.status.progress;
      if (pr && $('#petsBar')) {
        $('#petsBar').style.width = (pr.total ? Math.round(100 * pr.done / pr.total) : 0) + '%';
        $('#petsMsg').textContent = `${pr.phase || ''} ${pr.total ? fmtN(pr.done) + ' of ' + fmtN(pr.total) + ' photos' : ''}${pr.faces ? ' · ' + pr.faces + ' animals so far' : ''}`;
      }
      pollEmpty();
    }, 1500);
  }

  async function pagePets(q) {
    const v = view();
    const r = await api('/api/pets');
    if (!r.pets.length) return empty(v, r.status);
    const total = r.pets.length;
    v.innerHTML = title('Pets', `<span class="muted">${nItems(total, 'pet')}</span><button class="btn" id="petsRescan" title="Look at photos added since last time">Look for new pets</button>`) + '<div class="pets-grid" id="petsG"></div>';
    $('#petsRescan').onclick = async () => { await post('/api/pets/scan', {}); toast('Looking for pets in the background'); };
    const g = $('#petsG');
    for (const p of r.pets) {
      const t = h('div', 'pets-tile');
      t.title = nItems(p.nfiles, 'photo');
      t.appendChild(cropEl(p.box));
      t.appendChild(h('div', 'pets-nm' + (p.name ? '' : ' un'), esc(label(p))));
      t.appendChild(h('div', 'pets-ct', nItems(p.nfiles, 'photo')));
      t.onclick = () => location.hash = '#/pets?id=' + p.id;
      g.appendChild(t);
    }
  }

  async function petPage(id) {
    const v = view();
    const r = await api('/api/pets/' + id);
    if (r.error) { location.hash = '#/pets'; return; }
    v.innerHTML = `<div class="pets-head"><a class="btn" href="#/pets">‹ Pets</a><div id="petsAv"></div><div><h1 id="petsName" class="${r.name ? '' : 'un'}" title="Click to rename">${esc(label(r))}</h1>
      <div class="muted">${nItems(r.files.length, 'photo')}</div></div><div class="grow" style="flex:1"></div>
      ${r.others.length ? '<button class="btn" id="petsMerge">Merge with…</button>' : ''}</div><div class="pets-photos" id="petsP"></div>`;
    $('#petsAv').appendChild(cropEl(r.box));
    $('#petsName').onclick = async () => {
      const n = await promptDialog('Name this ' + r.species, r.name || '', cap(r.species) + "'s name", 'Save');
      if (n === null) return;
      await post('/api/pets/rename', { id, name: n });
      petPage(id);
    };
    const mb = $('#petsMerge');
    if (mb) mb.onclick = () => modal(`<h3>Merge with…</h3><div class="muted">Pick the pet that is the same animal. All photos move into one pet.</div><div class="pets-pick" id="petsPick"></div><div class="actions"><button class="btn" data-a="0">Cancel</button></div>`, (card, close) => {
      $('[data-a]', card).onclick = close;
      const pk = $('#petsPick', card);
      for (const o of r.others) {
        const t = h('div', 'pets-tile');
        t.appendChild(cropEl(o.box)); t.appendChild(h('div', 'pets-nm' + (o.name ? '' : ' un'), esc(label(o))));
        t.onclick = async () => { close(); await post('/api/pets/merge', { into: o.name || !r.name ? o.id : id, from: o.name || !r.name ? id : o.id }); const keep = o.name || !r.name ? o.id : id; location.hash = '#/pets?id=' + keep; toast('Merged'); };
        pk.appendChild(t);
      }
    });
    const P = $('#petsP');
    for (const f of r.files) {
      const d = h('div', 'pets-ph');
      d.innerHTML = `<img loading="lazy" src="/thumb/${f.id}"><button class="pets-x" title="This is not ${esc(label(r))}">Not this pet</button>`;
      d.onclick = e => { if (e.target.closest('.pets-x')) return; openFile(f.id); };
      $('.pets-x', d).onclick = async () => { await post('/api/pets/remove', { seen_id: f.seen }); d.remove(); toast('Removed from this pet'); };
      P.appendChild(d);
    }
  }

  PAGES.pets = async (q) => { const id = q && q.get('id'); return id ? petPage(+id) : pagePets(q); };
})();
