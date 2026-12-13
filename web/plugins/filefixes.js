/* Edit date & time / Edit location (plugins/filefixes.py): in the viewer's Info panel (✎ next to the date and the place,
   "Add a location" when there's none), the viewer's ⋯ menu, and for selected photos. Only the index changes. */
'use strict';
(function () {
  const pad = n => String(n).padStart(2, '0');
  const localInput = t => { const d = new Date(t * 1000); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`; };
  async function done(msg) {
    toast(msg);
    if (typeof V !== 'undefined' && V.file && !$('#viewer').hidden) await reloadFile();   // the grid catches up when the photo is closed
    else route();   // dates move photos in the grid, so draw it again
  }

  window.editDate = async function (ids, first) {
    const many = ids.length > 1;
    const t0 = first && first.taken ? first.taken : Date.now() / 1000;
    modal(`<h3>Edit date &amp; time${many ? ` of ${ids.length} items` : ''}</h3>
      <div class="ap-row"><input type="datetime-local" id="fdWhen" value="${localInput(t0)}" style="font-size:16px;padding:6px"></div>
      ${many ? `<label class="ap-chk"><input type="radio" name="fdMode" value="shift" checked> Shift them all by the same amount (the first one ${first && first.taken ? `was ${esc(fmtFull(first.taken))} ${esc(fmtTime(first.taken))}` : 'has no date'}), keeping their order</label>
        <label class="ap-chk"><input type="radio" name="fdMode" value="set"> Give them all this exact date &amp; time</label>` : ''}
      <div class="muted small" style="margin-top:8px">Only VisView's index changes; the files keep their own dates. Undo any time from the Info panel.</div>
      <div class="actions"><button class="btn" data-x>Cancel</button><button class="btn filled" id="fdSave">Save</button></div>`, (card, close) => {
      $('[data-x]', card).onclick = close;
      $('#fdSave', card).onclick = async () => {
        const v = $('#fdWhen', card).value; if (!v) return toast('Choose a date');
        const t = new Date(v).getTime() / 1000;
        const shift = many && $('input[name=fdMode]:checked', card).value === 'shift';
        if (shift && !(first && first.taken)) return toast('The first one has no date: choose “this exact date”');
        const j = await post('/api/fix', shift ? { ids, shift: t - first.taken } : { ids, taken: t });
        close(); if (j.error) return toast(j.error);
        done(`Date changed for ${nItems(j.n)}`);
      };
    });
  };

  window.editLocation = async function (ids, first) {
    const many = ids.length > 1;
    let pick = first && first.lat != null ? { lat: first.lat, lon: first.lon } : null;
    modal(`<h3>Edit location${many ? ` of ${ids.length} items` : ''}</h3>
      <input id="flQ" placeholder="Search a place: a place in your photos or a city" autocomplete="off" style="width:100%;font-size:15px;padding:7px">
      <div id="flRes" class="fl-res"></div>
      <div id="flMap" class="fl-map"></div>
      <div class="muted small" id="flAt">${pick ? `${pick.lat.toFixed(4)}, ${pick.lon.toFixed(4)}` : 'Or click on the map.'}</div>
      <div class="muted small" style="margin-top:6px">Only VisView's index changes; the files are not touched.</div>
      <div class="actions"><button class="btn" data-x>Cancel</button><button class="btn filled" id="flSave">Save</button></div>`, async (card, close) => {
      $('[data-x]', card).onclick = close;
      let L, map, mk;
      const setPick = (lat, lon, zoom) => {
        pick = { lat, lon }; $('#flAt', card).textContent = `${lat.toFixed(4)}, ${lon.toFixed(4)}`;
        if (!map) return;
        if (mk) mk.setLatLng([lat, lon]); else mk = L.marker([lat, lon]).addTo(map);
        if (zoom) map.setView([lat, lon], zoom);
      };
      try {
        L = await loadLeaflet();
        map = L.map($('#flMap', card), { worldCopyJump: true }).setView(pick ? [pick.lat, pick.lon] : [20, 0], pick ? 12 : 2);
        const st = localStorage.mapStyle === 'satellite' ? 'satellite' : 'map';
        L.tileLayer(`/tiles/${st}/{z}/{x}/{y}`, { maxZoom: 19, attribution: st === 'satellite' ? 'Esri' : '© OpenStreetMap' }).addTo(map);
        if (typeof worldLayer === 'function') worldLayer(L, map);
        if (pick) setPick(pick.lat, pick.lon);
        map.on('click', e => setPick(e.latlng.lat, ((e.latlng.lng + 540) % 360) - 180));
        setTimeout(() => map.invalidateSize(), 50);
      } catch { $('#flMap', card).hidden = true; }
      let tm;
      $('#flQ', card).oninput = e => {
        clearTimeout(tm);
        tm = setTimeout(async () => {
          const r = await api('/api/fix/places?' + qs({ q: e.target.value }));
          $('#flRes', card).innerHTML = r.places.map((p, i) => `<button data-i="${i}"><b>${esc(p.label)}</b> <span class="muted small">${esc(p.from)}</span></button>`).join('');
          $('#flRes', card).onclick = ev => { const b = ev.target.closest('[data-i]'); if (!b) return; const p = r.places[+b.dataset.i]; setPick(p.lat, p.lon, 12); $('#flRes', card).innerHTML = ''; $('#flQ', card).value = p.label; };
        }, 150);
      };
      $('#flQ', card).focus();
      $('#flSave', card).onclick = async () => {
        if (!pick) return toast('Choose a place or click on the map');
        const j = await post('/api/fix', { ids, lat: pick.lat, lon: pick.lon });
        close(); if (j.error) return toast(j.error);
        done(`Location set for ${nItems(j.n)}. The place name appears in a moment.`);
      };
    });
  };

  async function undo(ids, what) {
    const j = await post('/api/fix', { ids, clear: what });
    if (j.error) return toast(j.error);
    done(what === 'date' ? 'Back to the date the photo says' : 'Back to the photo’s own location');
  }

  // Info panel: ✎ on the date and the place, and "Set by you · Undo"
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-fix]'); if (!b || typeof V === 'undefined' || !V.file) return;
    e.preventDefault();
    const f = V.file, k = b.dataset.fix;
    if (k === 'date') editDate([f.id], f);
    else if (k === 'loc') editLocation([f.id], f);
    else undo([f.id], k === 'undo-date' ? 'date' : 'location');
  });

  // viewer ⋯ menu and the selection bar / right-click menu
  VIEWER_MENU.push(f => f ? [['Edit date & time…', () => editDate([f.id], f)], ['Edit location…', () => editLocation([f.id], f)]] : []);
  SEL_ACTIONS.push((ids, g) => {
    const first = g.items.filter(x => ids.includes(x.id)).sort((a, b) => (a.taken || 0) - (b.taken || 0))[0];
    return [{ label: 'Edit date & time…', fn: () => editDate(ids, first) }, { label: 'Edit location…', fn: () => editLocation(ids, first) }];
  });
})();
