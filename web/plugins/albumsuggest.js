/* Smart album suggestions: a "Suggestions" button on an album page shows photos that look like the album's photos;
   tap to pick, then add them. Needs search by description to be turned on. */
'use strict';
(function () {
  async function addButton() {
    const m = location.hash.match(/^#\/album\/(\d+)/); if (!m) return;
    const head = $('#view .phead') || $('#main .phead'); if (!head || $('.as-btn', head)) return;
    const b = h('button', 'btn as-btn', '✨ Suggestions'); b.title = 'Photos that look like the ones in this album';
    head.insertBefore(b, $('#aMenu', head));
    b.onclick = () => open(+m[1]);
  }
  async function open(aid) {
    const close = modal(`<h3>Suggestions for this album</h3><div class="muted small" id="asMsg">Looking for photos like these…</div>
      <div class="as-grid"></div><div class="actions"><button class="btn" data-x>Close</button><button class="btn filled" id="asAdd" disabled>Add</button></div>`, card => {
      $('[data-x]', card).onclick = () => close();
      const picked = new Set(), add = $('#asAdd', card);
      api('/api/albumsuggest/' + aid).then(r => {
        const msg = $('#asMsg', card);
        if (!r.ids.length) { msg.textContent = r.why === 'nosearch' ? 'Turn on “Search by description” (Settings) to get suggestions.' : r.why === 'few' ? 'Add at least 3 photos to this album first.' : 'No more photos like these were found.'; return; }
        msg.textContent = 'Tap the photos to add, then press Add. Double-click to look closer.';
        $('.as-grid', card).innerHTML = r.ids.map(id => `<img src="/thumb/${id}" data-id="${id}" loading="lazy" alt="">`).join('');
      }).catch(e => { $('#asMsg', card).textContent = String(e.message || e); });
      $('.as-grid', card).onclick = e => { const im = e.target.closest('img'); if (!im) return; const id = +im.dataset.id;
        picked.has(id) ? picked.delete(id) : picked.add(id); im.classList.toggle('on', picked.has(id));
        add.disabled = !picked.size; add.textContent = picked.size ? `Add ${picked.size}` : 'Add'; };
      $('.as-grid', card).ondblclick = e => { const im = e.target.closest('img'); if (im) window.open('/preview/' + im.dataset.id, '_blank'); };
      add.onclick = async () => { await post('/api/album/add', { id: aid, files: [...picked] }); close(); toast(`Added ${picked.size} to the album`); route(); };
    });
  }
  window.addEventListener('hashchange', () => setTimeout(addButton, 300));
  // pages are swapped in as new containers: watch the whole main area (cheap: only acts on album pages without the button)
  new MutationObserver(() => { if (location.hash.startsWith('#/album/') && !$('#main .as-btn')) addButton(); }).observe(document.getElementById('main') || document.body, { childList: true, subtree: true });
})();
