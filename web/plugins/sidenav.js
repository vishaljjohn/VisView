/* Arrange the sidebar: drag any item (or the "Collections" heading) up or down to where you want it. Settings stays at
   the bottom. The order is kept per computer and app-wide (savePref 'navOrder'); Settings › Appearance › Reset order
   puts it back. Items added later by new features keep their own place next to the item they follow. */
'use strict';
(function () {
  const side = document.getElementById('side'); if (!side) return;
  const KEY = 'navOrder';
  const keyOf = el => el.matches('.nav-h') ? 'h:' + el.textContent.trim() : el.getAttribute('href');
  // the items you can move: links and headings above the spacer (not Settings, not the footer)
  const movable = () => { const out = []; for (const el of side.children) { if (el.classList.contains('grow')) break; if (el.matches('a, .nav-h')) out.push(el); } return out; };
  const saved = () => { try { return JSON.parse(localStorage.getItem(KEY) || 'null'); } catch (e) { return null; } };
  let applying = false;
  function apply() {
    const order = saved(); if (!Array.isArray(order) || !order.length) return;
    const items = movable(), byKey = new Map(items.map(el => [keyOf(el), el]));
    const result = order.map(k => byKey.get(k)).filter(Boolean);
    // anything not in the saved order (a new feature) goes right after the item it currently follows
    items.forEach((el, i) => {
      if (result.includes(el)) return;
      const prev = items.slice(0, i).reverse().find(p => result.includes(p));
      result.splice(prev ? result.indexOf(prev) + 1 : 0, 0, el);
    });
    if (result.every((el, i) => el === items[i])) return;
    applying = true;
    const spacer = side.querySelector(':scope > .grow');
    result.forEach(el => side.insertBefore(el, spacer));
    applying = false;
  }
  const save = () => savePref(KEY, JSON.stringify(movable().map(keyOf)));
  window.resetNavOrder = () => { savePref(KEY, null); location.reload(); };

  // dragging
  let dragged = null;
  const line = document.createElement('div'); line.className = 'nav-drop';
  side.addEventListener('dragstart', e => {
    const el = e.target.closest && e.target.closest('#side > a, #side > .nav-h');
    if (!el || !movable().includes(el)) { e.preventDefault(); return; }
    dragged = el; el.classList.add('nav-dragging');
    e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', keyOf(el));
  });
  const target = e => {   // the item the pointer is over and whether to drop before or after it
    const items = movable().filter(el => el !== dragged); if (!items.length) return null;
    for (const el of items) { const r = el.getBoundingClientRect(); if (e.clientY < r.top + r.height / 2) return { el, before: true }; }
    return { el: items[items.length - 1], before: false };
  };
  side.addEventListener('dragover', e => {
    if (!dragged) return;
    e.preventDefault(); e.dataTransfer.dropEffect = 'move';
    const t = target(e); if (!t) return;
    if (t.before) side.insertBefore(line, t.el); else t.el.after(line);
  });
  side.addEventListener('drop', e => {
    if (!dragged) return;
    e.preventDefault();
    if (line.parentNode) { line.replaceWith(dragged); save(); }
  });
  side.addEventListener('dragend', () => { if (dragged) dragged.classList.remove('nav-dragging'); dragged = null; line.remove(); });
  side.addEventListener('dragleave', e => { if (!side.contains(e.relatedTarget)) line.remove(); });

  const mark = () => movable().forEach(el => { el.draggable = true; el.title = el.title || 'Drag to move'; });
  // features add their own items as they load, and the saved order can arrive from the viewer a moment later
  new MutationObserver(() => { if (!applying && !dragged) { apply(); mark(); } }).observe(side, { childList: true });
  apply(); mark();
  setTimeout(() => { apply(); mark(); }, 1500);
})();
