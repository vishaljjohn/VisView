/* Backups of your names, answers, albums, hidden photos… (backup.py), on the Settings page: back up now, restore,
   show in Finder. Automatic backups happen after scans and every 20 minutes when something changed. */
'use strict';
window.backupPanel = async function (box) {
  const draw = async () => {
    const r = await api('/api/backup/list');
    const it = r.items, last = it[0];
    const ago = t => { const m = Math.round((Date.now() / 1000 - t) / 60); return m < 1 ? 'just now' : m < 60 ? m + ' min ago' : m < 1440 ? Math.round(m / 60) + ' h ago' : fmtFull(t); };
    const why = { auto: 'automatic', scan: 'after a scan', manual: 'you', 'before-restore': 'before a restore', restore: 'before a restore' };
    box.innerHTML = `<div class="muted small" style="margin-bottom:8px">Everything you did in the app — names, fixed faces, answers, hidden people and photos, albums, favourites, edits — is backed up automatically (photos themselves aren't: they stay in your folder). Copies are kept in the index folder${r.dirs.length > 1 ? ' and inside the photos folder (<code>.photoviewer</code>), so the folder brings its names along to another Mac' : ''}.</div>
      <div class="row"><b>${last ? 'Last backup ' + esc(ago(last.at)) : 'No backup yet'}</b><span class="muted small">${it.length} kept</span><div class="grow"></div>
        <button class="btn filled" id="bkNow">Back up now</button><button class="btn" id="bkShow">Show in Finder</button></div>
      <div class="row" style="margin:8px 0"><span>Second copy:</span>
        ${r.extra ? `<b>${esc(r.extra_name)}</b>${r.extra_ok ? '' : ' <span class="warn small">not connected — skipped until it is back</span>'}` : '<span class="muted">none — add one on another drive or iCloud Drive, in case this disk fails</span>'}
        <button class="btn" id="bkExtra">${r.extra ? 'Change…' : 'Add…'}</button></div>
      ${it.length ? `<table class="plain bk-list">${it.slice(0, 12).map(b => `<tr><td>${esc(fmtFull(b.at))} ${esc(fmtTime(b.at))}</td><td class="muted">${esc(why[b.reason] || b.reason)}</td>
        <td class="muted">${fmtN(b.named)} named · ${fmtN(b.faces)} faces · ${fmtN(b.albums)} albums</td><td class="muted">${esc((b.copies || [b.where]).join(' + '))}</td>
        <td><button class="btn" data-restore="${esc(b.file)}">Restore…</button></td></tr>`).join('')}</table>` : ''}`;
    $('#bkNow', box).onclick = async () => { const j = await post('/api/backup/now', {}); toast(j.ok ? 'Backed up' : 'Backup failed'); draw(); };
    $('#bkShow', box).onclick = () => post('/api/backup/reveal', {});
    $('#bkExtra', box).onclick = e => {
      const pick = async path => {
        const j = await post('/api/backup/extra', { path });
        if (j.error) return toast(j.error);
        toast(j.extra ? 'Backups are now also kept there' : 'Second copy turned off'); draw();
      };
      showMenu(e.currentTarget, [
        ...r.choices.map(c => [(c.path === r.extra ? '✓ ' : '') + c.label, () => pick(c.path)]),
        ['Other folder…', async () => { const p = prompt('Folder for a second copy of the backups (full path):', r.extra || ''); if (p) pick(p); }],
        ...(r.extra ? ['-', ['No second copy', () => pick('')]] : []),
      ]);
    };
    box.querySelectorAll('[data-restore]').forEach(b => b.onclick = async () => {
      const f = it.find(x => x.file === b.dataset.restore);
      const ok = await confirmDialog('Restore this backup?', `Names, faces you fixed, answers, albums, favourites and hidden photos go back to how they were on <b>${esc(fmtFull(f.at))} ${esc(fmtTime(f.at))}</b> (${fmtN(f.named)} named people). Photos added since keep their faces.<br><br>Your current state is backed up first, so you can undo this from the same list. Your photo files are not touched.`, 'Restore');
      if (!ok) return;
      toast('Restoring…');
      const j = await post('/api/backup/restore', { file: f.file });
      if (j.error) return toast(j.error);
      toast(`Restored: ${fmtN(j.named)} named people, ${fmtN(j.faces)} faces put back`);
      peopleChanged(); draw();
    });
  };
  try { await draw(); } catch (e) { box.innerHTML = '<span class="muted">Backups are not available.</span>'; }
};
