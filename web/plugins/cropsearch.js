/* Search this area: in the photo viewer, drag a box around something (a dog, a building, a face, a logo) and find
   other photos with it. ⋮ → "Search this area", or press S. Uses search by description. */
'use strict';
(function () {
  function start(file) {
    if (!file || file.kind !== 'photo') return toast('Works on photos');
    const media = $('#viewer .v-media'); const img = media && $('img', media);
    if (!img) return toast('Wait for the photo to load');
    const r = img.getBoundingClientRect();
    const ov = h('div', 'cs-ov'); Object.assign(ov.style, { left: r.left + 'px', top: r.top + 'px', width: r.width + 'px', height: r.height + 'px' });
    ov.innerHTML = '<div class="cs-hint">Drag a box around what you want to find · Esc to cancel</div><div class="cs-box" hidden></div>';
    document.body.appendChild(ov);
    const box = $('.cs-box', ov); let x0, y0, sel = null;
    const done = () => { ov.remove(); removeEventListener('keydown', key, true); };
    const key = e => { if (e.key === 'Escape') { e.stopPropagation(); e.preventDefault(); done(); } };
    addEventListener('keydown', key, true);
    ov.onpointerdown = e => { ov.setPointerCapture(e.pointerId); x0 = e.offsetX; y0 = e.offsetY; sel = null; box.hidden = false; set(x0, y0, x0, y0); };
    ov.onpointermove = e => { if (x0 == null) return; set(x0, y0, Math.max(0, Math.min(r.width, e.offsetX)), Math.max(0, Math.min(r.height, e.offsetY))); };
    ov.onpointerup = async () => {
      if (x0 == null) return; x0 = null;
      if (!sel || sel.w < 12 || sel.h < 12) { box.hidden = true; return; }
      $('.cs-hint', ov).textContent = 'Searching…';
      try {
        const big = new Image(); big.src = '/preview/' + file.id; await big.decode();
        const sx = big.naturalWidth / r.width, sy = big.naturalHeight / r.height;
        const cw = Math.max(32, Math.round(sel.w * sx)), ch = Math.max(32, Math.round(sel.h * sy));
        const cv = document.createElement('canvas'); cv.width = cw; cv.height = ch;
        cv.getContext('2d').drawImage(big, sel.x * sx, sel.y * sy, sel.w * sx, sel.h * sy, 0, 0, cw, ch);
        const blob = await new Promise(res => cv.toBlob(res, 'image/jpeg', 0.92));
        done(); closeViewer();
        searchWithImage(blob, 'Part of a photo');
      } catch (e) { done(); toast('Could not read that photo'); }
    };
    function set(a, b, c, d) {
      sel = { x: Math.min(a, c), y: Math.min(b, d), w: Math.abs(c - a), h: Math.abs(d - b) };
      Object.assign(box.style, { left: sel.x + 'px', top: sel.y + 'px', width: sel.w + 'px', height: sel.h + 'px' });
    }
  }
  VIEWER_MENU.push((file, item) => item && item.kind === 'photo' ? [['Search this area…  (S)', () => start(V.file)]] : []);
  addEventListener('keydown', e => {
    if (e.key !== 's' || e.metaKey || e.ctrlKey || e.altKey || /INPUT|TEXTAREA/.test(document.activeElement.tagName)) return;
    if ($('#viewer').hidden || (window.ED && ED.isOpen && ED.isOpen()) || $('.cs-ov')) return;
    e.preventDefault(); start(V.file);
  });
})();
