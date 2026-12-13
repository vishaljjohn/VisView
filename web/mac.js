/* Mac app extras: drag photos out to Finder/Mail, Share, Quick Look. Only active inside the Mac app. */
(function () {
  const mac = s => window.webkit.messageHandlers.app.postMessage(s);
  const cur = () => (typeof V !== 'undefined' && V.grid && V.grid.items[V.idx]) || null;

  window.macMenuItems = function () {
    if (!inApp()) return [];
    const it = cur(); if (!it) return [];
    return ['-', ['Share…', () => mac('share:' + it.path)], ['Quick Look', () => mac('quicklook:' + it.path)]];
  };

  if (!inApp()) return;

  // make tiles draggable only at the moment the mouse goes down (keeps clicks and shift-click selection as they were)
  document.addEventListener('mousedown', e => {
    const t = e.target.closest && e.target.closest('.jgrid .t');
    if (t) t.draggable = true;
  }, true);

  document.addEventListener('dragstart', e => {
    const tile = e.target.closest && e.target.closest('.jgrid .t');
    const big = e.target.closest && e.target.closest('#viewer .v-media img.main, #viewer .v-media video');
    let paths = [];
    if (tile) {
      const grid = (S.grids || []).find(g => g.el.contains(tile));
      const it = grid && grid.items[+tile.dataset.i];
      if (!it) return;
      paths = grid.sel.has(it.id) ? grid.items.filter(x => grid.sel.has(x.id)).map(x => x.path) : [it.path];
    } else if (big) {
      const it = cur(); if (!it) return;
      paths = [it.path];
    } else return;
    e.preventDefault();
    mac('drag:' + JSON.stringify(paths.slice(0, 500)));
  }, true);
})();
