// Media tools: lossless video trim + spatial (parallax) photo. Server side: plugins/mediatools.py
(function () {
  // ------------------------------------------------------------ trim video
  const fmtT = s => { s = Math.max(0, s); const m = Math.floor(s / 60), r = s - m * 60; return m + ':' + (r < 10 ? '0' : '') + r.toFixed(1); };

  function openTrim(file) {
    const id = file.id;
    modal(`<div class="mt-trim"><h3>Trim video</h3>
      <video class="mt-vid" src="/original/${id}" playsinline preload="auto" controls></video>
      <div class="mt-range"><div class="mt-track"><div class="mt-sel"></div><div class="mt-h mt-hs" tabindex="0"></div><div class="mt-h mt-he" tabindex="0"></div><div class="mt-play"></div></div></div>
      <div class="mt-times"><span>Start <b class="mt-ts">0:00.0</b></span><span class="muted">Length <b class="mt-tl">0:00.0</b></span><span>End <b class="mt-te">0:00.0</b></span></div>
      <div class="mt-note muted">Saves a new copy without re-encoding, so quality is unchanged. The cut snaps to the nearest keyframe. The original is not touched.</div>
      <div class="actions"><button class="btn mt-prev">Preview</button><button class="btn" data-a="0">Cancel</button><button class="btn filled mt-save">Save as new video</button></div></div>`,
      (card, close) => {
        const v = $('.mt-vid', card), track = $('.mt-track', card), sel = $('.mt-sel', card);
        const hs = $('.mt-hs', card), he = $('.mt-he', card), pl = $('.mt-play', card);
        let dur = 0, a = 0, b = 0, previewing = false, busy = false;
        const draw = () => {
          if (!dur) return;
          hs.style.left = (a / dur * 100) + '%'; he.style.left = (b / dur * 100) + '%';
          sel.style.left = (a / dur * 100) + '%'; sel.style.width = ((b - a) / dur * 100) + '%';
          $('.mt-ts', card).textContent = fmtT(a); $('.mt-te', card).textContent = fmtT(b); $('.mt-tl', card).textContent = fmtT(b - a);
        };
        v.onloadedmetadata = () => { dur = v.duration || file.duration || 0; a = 0; b = dur; draw(); };
        v.onerror = () => toast("This video can't be previewed here, so it can't be trimmed in the viewer");
        v.ontimeupdate = () => {
          if (dur) pl.style.left = (v.currentTime / dur * 100) + '%';
          if (previewing && v.currentTime >= b) { v.pause(); previewing = false; v.currentTime = a; }
        };
        v.onpause = () => { if (!previewing) return; };
        const drag = (el, which) => {
          el.onpointerdown = e => {
            e.preventDefault(); el.setPointerCapture(e.pointerId);
            el.onpointermove = ev => {
              const r = track.getBoundingClientRect(), t = Math.min(1, Math.max(0, (ev.clientX - r.left) / r.width)) * dur;
              if (which === 0) a = Math.min(t, b - 0.2); else b = Math.max(t, a + 0.2);
              v.currentTime = which === 0 ? a : Math.max(a, b - 0.05); draw();
            };
            el.onpointerup = () => { el.onpointermove = null; el.onpointerup = null; };
          };
          el.onkeydown = e => {
            const d = (e.key === 'ArrowLeft' ? -0.1 : e.key === 'ArrowRight' ? 0.1 : 0) * (e.shiftKey ? 10 : 1);
            if (!d) return; e.preventDefault();
            if (which === 0) a = Math.min(Math.max(0, a + d), b - 0.2); else b = Math.max(Math.min(dur, b + d), a + 0.2);
            draw();
          };
        };
        drag(hs, 0); drag(he, 1);
        track.onpointerdown = e => { if (e.target !== track && e.target !== sel) return; const r = track.getBoundingClientRect(); v.currentTime = (e.clientX - r.left) / r.width * dur; };
        $('.mt-prev', card).onclick = () => { v.currentTime = a; previewing = true; v.play(); };
        $('[data-a]', card).onclick = () => { v.pause(); close(); };
        $('.mt-save', card).onclick = async e => {
          if (busy || !dur) return; busy = true; v.pause(); previewing = false;
          const btn = e.currentTarget; btn.disabled = true; btn.textContent = 'Saving…';
          $('.mt-note', card).innerHTML = '<span class="mt-spin"></span> Trimming…';
          try {
            const r = await post('/api/mediatools/trim', { file_id: id, start: a, end: b });
            if (r.error) throw new Error(r.error);
            let j;
            for (;;) {
              await new Promise(res => setTimeout(res, 800));
              j = await api('/api/mediatools/job/' + r.job);
              $('.mt-note', card).innerHTML = '<span class="mt-spin"></span> ' + (j.state === 'adding' ? 'Adding to your library…' : 'Trimming…');
              if (j.state === 'done' || j.state === 'error') break;
            }
            if (j.state === 'error') throw new Error(j.error);
            close();
            toast('Saved a trimmed copy', j.new_id ? 'Open' : null, () => openFile(j.new_id));
          } catch (err) {
            busy = false; btn.disabled = false; btn.textContent = 'Save as new video';
            $('.mt-note', card).textContent = 'Could not trim: ' + err.message;
          }
        };
      });
  }
  VIEWER_MENU.push((file, item) => item && item.kind === 'video' ? [['Trim video…', () => openTrim(file)]] : []);

  // ------------------------------------------------------------ spatial photo
  const loadImg = src => new Promise((res, rej) => { const im = new Image(); im.onload = () => res(im); im.onerror = rej; im.src = src; });
  const cv = (w, h) => { const c = document.createElement('canvas'); c.width = w; c.height = h; return c; };

  async function openSpatial(file) {
    const id = file.id, root = h('div', 'mt-spatial', '<div class="mt-sp-msg"><span class="mt-spin"></span> Finding the subject…</div><button class="mt-sp-x" title="Close (Esc)">&times;</button>');
    document.body.appendChild(root);
    let raf = 0, closed = false;
    const onKey = e => { if (e.key === 'Escape') { e.stopImmediatePropagation(); e.preventDefault(); close(); } };
    const close = () => { closed = true; cancelAnimationFrame(raf); window.removeEventListener('keydown', onKey, true); root.remove(); };
    window.addEventListener('keydown', onKey, true);
    $('.mt-sp-x', root).onclick = close;
    try {
      const info = await api('/api/edit/masks/' + id);
      if (closed) return;
      if (!info || !info.subject) { close(); toast('No clear subject in this photo'); return; }
      const [img, mimg] = await Promise.all([loadImg('/preview/' + id), loadImg(`/editmask/${id}/subject.png`)]);
      if (closed) return;
      const k = Math.min(1, 1600 / Math.max(img.naturalWidth, img.naturalHeight));
      const W = Math.max(2, Math.round(img.naturalWidth * k)), H = Math.max(2, Math.round(img.naturalHeight * k));
      // soft subject mask (alpha) at photo size
      const m = cv(W, H), mx = m.getContext('2d', { willReadFrequently: true });
      mx.drawImage(mimg, 0, 0, W, H);
      const md = mx.getImageData(0, 0, W, H), d = md.data; let cover = 0;
      for (let i = 0; i < W * H; i++) { const v = d[i * 4]; d[i * 4 + 3] = v; d[i * 4] = d[i * 4 + 1] = d[i * 4 + 2] = 255; if (v > 128) cover++; }
      if (cover < W * H * 0.003 || cover > W * H * 0.97) { close(); toast('No clear subject in this photo'); return; }
      mx.putImageData(md, 0, 0);
      // dilated copy of the mask (blur then threshold) = the area to fill in behind the subject
      const dil = cv(W, H), dx = dil.getContext('2d', { willReadFrequently: true });
      dx.filter = `blur(${Math.round(Math.max(W, H) / 60)}px)`; dx.drawImage(m, 0, 0); dx.drawImage(m, 0, 0); dx.filter = 'none';
      const dd = dx.getImageData(0, 0, W, H), q = dd.data;
      for (let i = 0; i < W * H; i++) q[i * 4 + 3] = Math.min(255, q[i * 4 + 3] * 6);
      dx.putImageData(dd, 0, 0);
      // inpaint: the photo with the dilated subject cut out, blurred hard (transparent holes get filled by the surroundings)
      const sw = Math.max(8, Math.round(W / 8)), sh = Math.max(8, Math.round(H / 8));
      let small = cv(sw, sh), sx = small.getContext('2d');
      sx.drawImage(img, 0, 0, sw, sh); sx.globalCompositeOperation = 'destination-out'; sx.drawImage(dil, 0, 0, sw, sh);
      const fill = cv(W, H), fx = fill.getContext('2d');
      for (let pass = 0; pass < 3; pass++) {
        const t = cv(sw, sh), tx = t.getContext('2d'); tx.filter = `blur(${Math.round(sw / 10 * (pass + 1))}px)`; tx.drawImage(small, 0, 0); tx.filter = 'none';
        tx.globalCompositeOperation = 'destination-over'; tx.drawImage(small, 0, 0);   // keep the true pixels where they exist
        if (pass < 2) { tx.globalCompositeOperation = 'source-over'; }
        small = t; sx = tx;
      }
      fx.imageSmoothingQuality = 'high'; fx.drawImage(small, 0, 0, W, H);
      fx.globalCompositeOperation = 'destination-over'; fx.fillStyle = '#777'; fx.fillRect(0, 0, W, H);
      fx.globalCompositeOperation = 'destination-in'; fx.drawImage(dil, 0, 0);
      const bg = cv(W, H), bx = bg.getContext('2d'); bx.drawImage(img, 0, 0, W, H); bx.drawImage(fill, 0, 0);
      const fg = cv(W, H), gx = fg.getContext('2d'); gx.drawImage(img, 0, 0, W, H);
      gx.globalCompositeOperation = 'destination-in'; gx.drawImage(m, 0, 0);
      root.innerHTML = '<div class="mt-sp-stage"></div><button class="mt-sp-x" title="Close (Esc)">&times;</button><div class="mt-sp-hint">Move the pointer to look around · Esc to close</div>';
      $('.mt-sp-x', root).onclick = close;
      const stage = $('.mt-sp-stage', root); bg.className = 'mt-l'; fg.className = 'mt-l';
      stage.append(bg, fg);
      const fit = () => { const s = Math.min(innerWidth / W, innerHeight / H) * 0.96; stage.style.width = W * s + 'px'; stage.style.height = H * s + 'px'; };
      fit(); window.addEventListener('resize', fit);
      let tx = 0, ty = 0, cx = 0, cy = 0, last = 0;
      root.addEventListener('pointermove', e => { tx = (e.clientX / innerWidth - 0.5) * 2; ty = (e.clientY / innerHeight - 0.5) * 2; last = performance.now(); });
      const tick = t => {
        if (closed) { window.removeEventListener('resize', fit); return; }
        let ax = tx, ay = ty;
        if (t - last > 2500) { ax = Math.sin(t / 1800) * 0.8; ay = Math.cos(t / 2300) * 0.5; }   // gentle auto-motion when idle
        cx += (ax - cx) * 0.07; cy += (ay - cy) * 0.07;
        const mag = Math.min(1, Math.hypot(cx, cy));
        const sB = 1.10 + mag * 0.02, sF = 1.03 + mag * 0.05;
        bg.style.transform = `translate(${(-cx * 2.2).toFixed(2)}%, ${(-cy * 1.6).toFixed(2)}%) scale(${sB.toFixed(4)})`;
        fg.style.transform = `translate(${(cx * 2.6).toFixed(2)}%, ${(cy * 1.9).toFixed(2)}%) scale(${sF.toFixed(4)})`;
        raf = requestAnimationFrame(tick);
      };
      raf = requestAnimationFrame(tick);
    } catch (e) { console.warn('spatial', e); close(); toast('Could not make a spatial photo'); }
  }
  VIEWER_MENU.push((file, item) => item && item.kind === 'photo' ? [['Spatial photo', () => openSpatial(file)]] : []);
})();
