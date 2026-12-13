/* People memory (plugins/peoplememory.py): names remembered by face, so they come back in other folders and after a
   reinstall. On a person's page: "Named from your people memory · Not them?". Under Backups: how many are remembered. */
'use strict';
(function () {
  async function personNote() {
    const m = location.hash.match(/^#\/person\/(\d+)$/);
    if (!m) return;
    let chips;
    for (let i = 0; i < 40 && !(chips = $('#pChips')); i++) await new Promise(r => setTimeout(r, 100));
    if (!chips || $('#pmNote', chips)) return;
    const r = await api('/api/people-memory/person/' + m[1]).catch(() => ({}));
    if (!r.named || !chips.isConnected) return;
    const el = document.createElement('span');
    el.id = 'pmNote'; el.className = 'chip plain';
    el.title = 'This face matched someone you named before (in this or another folder)';
    el.innerHTML = `Named from your people memory · <a href="javascript:void 0">Not them?</a>`;
    $('a', el).onclick = async () => {
      await post('/api/people-memory/undo', { id: +m[1] });
      toast('Name removed. This group won\'t be named from memory again.');
      route();
    };
    chips.appendChild(el);
  }
  window.addEventListener('hashchange', personNote);
  personNote();

  // (how many names are remembered, and "Name matching faces now": Settings › People)
})();
