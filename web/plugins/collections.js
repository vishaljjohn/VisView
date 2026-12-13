/* Sidebar collections like Google Photos: Recently added, Screenshots & recordings, Archive (Documents is #/thing/documents).
   Archive (plugins/collections.py): archived photos leave the Photos timeline but stay in albums, search, people, places
   and folders; files are never moved. Select photos → "Archive", ⋯ in the viewer → "Archive", or Shift+A in the viewer. */
'use strict';
(function () {
  const onArchive = () => location.hash.startsWith('#/archive');
  async function archive(ids, on, grid) {
    await post('/api/archive', { files: ids, on });
    const what = ids.length === 1 ? 'Photo' : ids.length + ' photos';
    if (grid && (on ? !onArchive() : onArchive())) grid.removeIds(ids);
    toast(on ? `${what} archived` : `${what} back in Photos`, 'Undo', async () => { await post('/api/archive', { files: ids, on: !on }); route(); });
  }
  SEL_ACTIONS.push((ids, grid) => [onArchive()
    ? { label: '⊟ Unarchive', fn: () => { archive(ids, false, grid); grid.clearSel(); } }
    : { label: '⊟ Archive', fn: () => { archive(ids, true, grid); grid.clearSel(); } }]);
  const toggleViewer = async file => {
    const id = file.id, on = !file.archived;
    file.archived = on;
    await archive([id], on, V.grid);
    if (on && !onArchive() || !on && onArchive()) { if (V.grid && V.grid.items.length) closeViewer(); }
  };
  VIEWER_MENU.push(file => file ? [[file.archived ? 'Unarchive (back to Photos)  (⇧A)' : 'Archive (leave the Photos timeline)  (⇧A)', () => toggleViewer(file)]] : []);
  document.addEventListener('keydown', e => {
    if (e.key !== 'A' || !e.shiftKey || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.target.closest && e.target.closest('input, textarea, [contenteditable]')) return;
    const vw = $('#viewer');
    if (!vw || vw.hidden || !V.file) return;
    e.preventDefault(); toggleViewer(V.file);
  });

  PAGES.recent = () => pageGridPage('Recently added', { order: 'added' }, {
    flat: true, head: '<div class="muted small" style="margin:-6px 0 12px">Newest first, in the order the app found them in your folder.</div>',
    empty: 'Nothing here yet.' });
  PAGES.screenshots = () => pageGridPage('Screenshots & recordings', { collection: 'screenshots' }, {
    scrubber: true, empty: 'No screenshots or screen recordings found.' });
  PAGES.archive = () => pageGridPage('Archive', { collection: 'archive' }, {
    head: '<div class="muted small" style="margin:-6px 0 12px">Archived photos are left out of the Photos timeline but still show in albums, search, people, places and folders. Your files stay where they are.</div>',
    empty: 'Nothing archived. Select photos and choose <b>Archive</b> to tidy the Photos timeline (receipts, screenshots, duplicates you want to keep…).' });
})();
