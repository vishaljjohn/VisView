/* Names from Contacts (plugins/contacts.py; the Mac app reads Contacts once you turn it on): every box where you type a
   person's name suggests contact names as you type. The switch lives in Settings (contactsPanel). */
'use strict';
(function () {
  const list = document.createElement('datalist');
  list.id = 'contactNames';
  document.body.appendChild(list);
  let names = [];
  async function load() {
    const r = await api('/api/contacts').catch(() => ({ names: [] }));
    names = r.names || [];
    list.innerHTML = names.map(n => `<option value="${esc(n)}">`).join('');
    return r;
  }
  load();
  // only boxes where you name a PERSON get the suggestions ("Add a name", "Search or type a new name", "Name…" when naming
  // someone); never phone, album, folder, file or pet names (an allowlist, so a new box never shows contacts by accident)
  const PERSON = /^(add a name|search or type a new name|name)\b/i;
  const hook = e => {
    const t = e.target;
    if (t.tagName === 'INPUT' && !t.list && PERSON.test(t.placeholder || '')) t.setAttribute('list', 'contactNames');
  };
  document.addEventListener('focusin', hook);
  document.addEventListener('input', hook, true);   // (a box focused by code while the window is in the background gets no focus event)

  window.onContactsSynced = async (n, err) => {
    const r = await load();
    if (err === 'denied') toast('VisView isn’t allowed to read Contacts. Allow it in System Settings › Privacy & Security › Contacts.');
    else if (err === 'failed') toast('Couldn’t read Contacts');
    else if (err !== 'off') {
      const b = await post('/api/contacts/birthdays', {}).catch(() => ({}));
      toast(`${fmtN(r.names.length)} names from Contacts${b.filled ? ` · ${b.filled} birthday${b.filled > 1 ? 's' : ''} added to named people` : ''}`);
    }
    if (window._contactsBox && window._contactsBox.isConnected) contactsPanel(window._contactsBox);
  };

  /** the Settings panel: on/off, how many names, sync now */
  window.contactsPanel = async function (box) {
    window._contactsBox = box;
    const r = await load();
    const app = typeof inApp === 'function' && inApp();
    box.innerHTML = `<div class="row"><label class="sw"><input type="checkbox" id="ctOn" ${r.on ? 'checked' : ''} ${app ? '' : 'disabled'}> Suggest names from Contacts</label>
      <div class="grow"></div>${r.on ? `<span class="muted small">${fmtN(r.names.length)} names · updated ${esc(fmtFull(r.synced))}</span><button class="btn" id="ctSync">Update now</button>` : ''}</div>
      <div class="muted small" style="margin-top:6px">${app ? 'When you type a name for someone, names from your Contacts are suggested. Only names, nicknames and birthdays are read (birthdays fill in for named people who have none), and they never leave this Mac. Updated each time the app opens.' : 'Available in the Mac app.'}</div>`;
    const msg = m => window.webkit.messageHandlers.app.postMessage(m);
    if (app) $('#ctOn', box).onchange = e => msg(e.target.checked ? 'contacts:on' : 'contacts:off');
    if ($('#ctSync', box)) $('#ctSync', box).onclick = () => msg('contacts:on');
  };
})();
