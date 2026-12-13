// Life timeline, face wall, who's with whom
async function pageLife(q) {
  const v = view();
  v.innerHTML = title('Life timeline', '') + '<div class="muted in-note">Your library, year by year.</div><div class="in-life" id="inLife"><div class="muted" style="padding:30px">Loading…</div></div>';
  const d = await api('/api/life');
  const box = $('#inLife'); box.innerHTML = '';
  if (!d.years.length) { box.innerHTML = '<div class="muted" style="padding:30px">No dated photos yet.</div>'; return; }
  const mnames = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
  for (const y of d.years) {
    const max = Math.max(1, ...y.months);
    const yurl = '#/photos-of?' + qs({ year: y.year, title: y.year });
    const bars = y.months.map((n, i) => {
      const a = Math.floor(new Date(y.year, i, 1).getTime() / 1000), b = Math.floor(new Date(y.year, i + 1, 1).getTime() / 1000);
      const t = new Date(y.year, i, 1).toLocaleDateString(undefined, { month: 'long', year: 'numeric' });
      return `<a class="in-bar" title="${esc(mnames[i])}: ${fmtN(n)}" href="#/photos-of?${qs({ after: a, before: b, asc: 1, title: t })}"><i style="height:${n ? Math.max(6, Math.round(n / max * 100)) : 2}%"${n ? '' : ' class="z"'}></i><span>${mnames[i][0]}</span></a>`;
    }).join('');
    const card = h('div', 'in-year');
    card.innerHTML = `<div class="in-dot"></div><div class="in-card">
      <div class="in-head"><a class="in-yr" href="${yurl}">${y.year}</a>
        <div class="muted">${fmtN(y.photos)} photos${y.videos ? ' · ' + fmtN(y.videos) + ' videos' : ''}</div></div>
      <div class="in-body"><div class="in-spark">${bars}</div>
      <div class="in-covers">${y.covers.map(id => `<a href="${yurl}"><img loading="lazy" src="/thumb/${id}" alt=""></a>`).join('')}</div></div>
      ${y.people.length ? `<div class="in-people">${y.people.map(p => `<a href="#/person/${p.id}" title="${esc(p.label)} · ${fmtN(p.n)}"><img loading="lazy" src="${p.cover_face ? faceURL(p.cover_face) : AVATAR}" alt=""><span>${esc(p.label)}</span></a>`).join('')}</div>` : ''}
      ${y.places.length ? `<div class="in-places">${y.places.map(p => `<a class="in-chip" href="#/place?${qs({ place: p.id, title: p.name })}">${esc(p.name)} <b>${fmtN(p.n)}</b></a>`).join('')}</div>` : ''}
    </div>`;
    box.appendChild(card);
  }
}

async function pageWall(q) {
  const v = view();
  v.innerHTML = title('Face wall', '<input id="inWallQ" class="in-filter" placeholder="Find a person…" autocomplete="off">') +
    '<div class="muted in-note">Everyone in your library at a glance. The more photos someone appears in, the bigger their tile.</div><div class="in-wall" id="inWall"></div>';
  const d = await api('/api/wall');
  const box = $('#inWall');
  const list = d.people;
  box.innerHTML = list.map((p, i) => `<a class="in-tile ${i < 10 ? 'xl' : i < 50 ? 'md' : 'sm'}${p.name ? ' named' : ''}" data-l="${esc(p.label.toLowerCase())}" href="#/person/${p.id}" title="${esc(p.label)} · ${nItems(p.nfiles)}">
    <img loading="lazy" src="${faceURL(p.cover_face)}" alt=""><span>${esc(p.label)}<small>${nItems(p.nfiles)}</small></span></a>`).join('') || '<div class="muted">No people yet.</div>';
  $('#inWallQ').oninput = e => {
    const s = e.target.value.trim().toLowerCase();
    $$('.in-tile', box).forEach(t => t.hidden = !!s && !t.dataset.l.includes(s));
  };
}

async function pageConstellation(q) {
  const v = view();
  let N = +(q && q.get('n')) || 40;
  v.innerHTML = title('Who\'s with whom', `<label class="muted small">People <select id="inN" class="in-filter" style="width:auto;padding:0 8px">${[20, 40, 80].map(n => `<option${n === N ? ' selected' : ''}>${n}</option>`).join('')}</select></label>`) +
    '<div class="muted in-note">People who appear in the same photos are pulled together. Hover for details, drag to rearrange, click a person or a line to open it.</div>' +
    '<div class="in-graph" id="inGraph"><canvas></canvas><div class="in-tip" hidden></div></div>';
  const wrap = $('#inGraph'), cv = $('canvas', wrap), tip = $('.in-tip', wrap), ctx = cv.getContext('2d');
  const route = S.route;
  let nodes = [], edges = [], W = 0, H = 0, dpr = 1, hover = null, hoverE = null, drag = null, raf = 0, alpha = 1, dead = false, moved = false;
  const imgs = {};
  const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim() || '#888';
  const R = n => Math.min(46, 12 + Math.sqrt(n.nfiles) * 1.4);

  function resize() {
    const r = wrap.getBoundingClientRect(); dpr = window.devicePixelRatio || 1;
    W = Math.max(300, r.width); H = Math.max(360, Math.min(innerHeight - r.top - 24, 900)); wrap.style.height = H + 'px';
    cv.width = W * dpr; cv.height = H * dpr; cv.style.width = W + 'px'; cv.style.height = H + 'px';
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0); alpha = Math.max(alpha, .3); kick();
  }
  function build(d) {
    nodes = d.nodes.map((n, i) => { const a = i * 2.4; const rr = 20 + 25 * Math.sqrt(i); return { ...n, x: W / 2 + Math.cos(a) * rr, y: H / 2 + Math.sin(a) * rr, vx: 0, vy: 0, r: R(n), deg: 0, nb: [] }; });
    const idx = {}; nodes.forEach(n => idx[n.id] = n);
    edges = d.edges.filter(e => idx[e.a] && idx[e.b]).map(e => ({ a: idx[e.a], b: idx[e.b], n: e.n }));
    edges.forEach(e => { e.a.deg++; e.b.deg++; e.a.nb.push([e.b, e.n]); e.b.nb.push([e.a, e.n]); });
    nodes.forEach(n => { n.nb.sort((x, y) => y[1] - x[1]); const im = new Image(); im.onload = () => { n.img = im; kick(); }; im.src = faceURL(n.cover_face); });
    // faces share at most ~28% of the canvas, so there is room for the lines between them
    const area = nodes.reduce((t, n) => t + Math.PI * n.r * n.r, 0), sc = Math.min(1, Math.sqrt(.28 * W * H / area));
    nodes.forEach(n => { n.r = Math.max(9, n.r * sc); });
    alpha = 1; for (let i = 0; i < 300; i++) step();  // pre-settle, then keep animating gently
    alpha = .35; kick();
  }
  function step() {
    const maxn = Math.max(1, ...edges.map(e => e.n));
    for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) {
      const a = nodes[i], b = nodes[j]; let dx = b.x - a.x, dy = b.y - a.y, d2 = dx * dx + dy * dy;
      if (d2 < 1) { dx = Math.random() - .5; dy = Math.random() - .5; d2 = 1; }
      const d = Math.sqrt(d2), minD = a.r + b.r + 8, f = 2600 / d2;
      dx /= d; dy /= d; a.vx -= dx * f * alpha; a.vy -= dy * f * alpha; b.vx += dx * f * alpha; b.vy += dy * f * alpha;
      if (d < minD) { const push = (minD - d) / 2; if (a !== drag) { a.x -= dx * push; a.y -= dy * push; } if (b !== drag) { b.x += dx * push; b.y += dy * push; } }   // faces never overlap
    }
    for (const e of edges) {
      const dx = e.b.x - e.a.x, dy = e.b.y - e.a.y, d = Math.sqrt(dx * dx + dy * dy) || 1;
      const rest = 70 + 140 * (1 - Math.sqrt(e.n / maxn)) + e.a.r + e.b.r, k = .012 + .05 * Math.sqrt(e.n / maxn);
      const f = (d - rest) * k * alpha; e.a.vx += dx / d * f; e.a.vy += dy / d * f; e.b.vx -= dx / d * f; e.b.vy -= dy / d * f;
    }
    for (const n of nodes) {
      n.vx += (W / 2 - n.x) * .004 * alpha * (n.deg ? 1 : 2.5); n.vy += (H / 2 - n.y) * .006 * alpha * (n.deg ? 1 : 2.5);
      if (n === drag) { n.vx = n.vy = 0; continue; }
      n.vx *= .82; n.vy *= .82; n.x += n.vx; n.y += n.vy;
      n.x = Math.max(n.r + 4, Math.min(W - n.r - 4, n.x)); n.y = Math.max(n.r + 4, Math.min(H - n.r - 4, n.y));
    }
  }
  function draw() {
    ctx.clearRect(0, 0, W, H);
    const line = css('--muted'), text = css('--text'), bg = css('--bg'), acc = css('--accent');
    const maxn = Math.max(1, ...edges.map(e => e.n));
    const act = hover ? new Set([hover, ...hover.nb.map(x => x[0])]) : null;
    for (const e of edges) {
      const on = hoverE === e || (hover && (e.a === hover || e.b === hover));
      ctx.globalAlpha = on ? .95 : hover ? .07 : .18 + .45 * (e.n / maxn);
      ctx.strokeStyle = on ? acc : line; ctx.lineWidth = (on ? 1.5 : 0.8) + 4 * Math.sqrt(e.n / maxn);
      ctx.beginPath(); ctx.moveTo(e.a.x, e.a.y); ctx.lineTo(e.b.x, e.b.y); ctx.stroke();
    }
    for (const n of nodes) {
      ctx.globalAlpha = act && !act.has(n) ? .25 : 1;
      ctx.save(); ctx.beginPath(); ctx.arc(n.x, n.y, n.r, 0, 7); ctx.closePath(); ctx.fillStyle = css('--chip'); ctx.fill(); ctx.clip();
      if (n.img) ctx.drawImage(n.img, n.x - n.r, n.y - n.r, n.r * 2, n.r * 2); ctx.restore();
      ctx.beginPath(); ctx.arc(n.x, n.y, n.r, 0, 7); ctx.lineWidth = n === hover ? 3 : 2; ctx.strokeStyle = n === hover ? acc : bg; ctx.stroke();
      if ((n.r > 17 && !/^Person \d/.test(n.label)) || n === hover) { ctx.fillStyle = text; ctx.font = '12px sans-serif'; ctx.textAlign = 'center'; ctx.lineWidth = 3; ctx.strokeStyle = bg; const t = n.label.split(' ')[0]; ctx.strokeText(t, n.x, n.y + n.r + 13); ctx.fillText(t, n.x, n.y + n.r + 13); }
    }
    ctx.globalAlpha = 1;
  }
  function loop() {
    raf = 0; if (dead || S.route !== route || !cv.isConnected) return;
    step(); draw(); alpha *= .985;
    if (alpha > .02 || drag) raf = requestAnimationFrame(loop);
  }
  function kick() { if (!raf && !dead) raf = requestAnimationFrame(loop); }
  function pos(e) { const r = cv.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; }
  function pick(x, y) {
    for (let i = nodes.length - 1; i >= 0; i--) { const n = nodes[i]; if ((n.x - x) ** 2 + (n.y - y) ** 2 <= n.r * n.r) return [n, null]; }
    let best = null, bd = 7;
    for (const e of edges) {
      const dx = e.b.x - e.a.x, dy = e.b.y - e.a.y, l2 = dx * dx + dy * dy || 1; let t = ((x - e.a.x) * dx + (y - e.a.y) * dy) / l2; t = Math.max(0, Math.min(1, t));
      const d = Math.hypot(x - (e.a.x + t * dx), y - (e.a.y + t * dy)); if (d < bd) { bd = d; best = e; }
    }
    return [null, best];
  }
  function showTip(x, y) {
    let html = '';
    if (hover) html = `<b>${esc(hover.label)}</b><div class="muted">${nItems(hover.nfiles)}</div>` + (hover.nb.length ? '<div class="in-tl">Most often with</div>' + hover.nb.slice(0, 5).map(([o, n]) => `<div>${esc(o.label)} <span class="muted">${n}</span></div>`).join('') : '<div class="muted">No strong links</div>');
    else if (hoverE) html = `<b>${esc(hoverE.a.label)} + ${esc(hoverE.b.label)}</b><div class="muted">${nItems(hoverE.n)} together</div>`;
    tip.hidden = !html; if (!html) return; tip.innerHTML = html;
    tip.style.left = Math.min(W - tip.offsetWidth - 8, x + 16) + 'px'; tip.style.top = Math.min(H - tip.offsetHeight - 8, y + 16) + 'px';
  }
  cv.onpointermove = e => {
    const [x, y] = pos(e);
    if (drag) { drag.x = x; drag.y = y; moved = true; alpha = Math.max(alpha, .25); kick(); }
    else { const [n, ed] = pick(x, y); if (n !== hover || ed !== hoverE) { hover = n; hoverE = ed; kick(); draw(); } cv.style.cursor = n || ed ? 'pointer' : 'default'; }
    showTip(x, y);
  };
  cv.onpointerdown = e => { const [x, y] = pos(e), [n] = pick(x, y); moved = false; if (n) { drag = n; cv.setPointerCapture(e.pointerId); } };
  cv.onpointerup = e => {
    const [x, y] = pos(e), was = drag; drag = null;
    if (!moved) { const [n, ed] = pick(x, y); if (n) location.hash = '#/person/' + n.id; else if (ed) location.hash = '#/with?ids=' + ed.a.id + ',' + ed.b.id; }
    else if (was) { alpha = Math.max(alpha, .2); kick(); }
  };
  cv.onpointerleave = () => { if (!drag) { hover = hoverE = null; tip.hidden = true; draw(); } };
  const ro = new ResizeObserver(() => { if (!cv.isConnected) { ro.disconnect(); dead = true; return; } resize(); });
  ro.observe(wrap);
  window.addEventListener('hashchange', () => { dead = true; ro.disconnect(); }, { once: true });
  const mq = matchMedia('(prefers-color-scheme: dark)'), onScheme = () => draw();
  mq.addEventListener('change', onScheme);
  window.addEventListener('hashchange', () => mq.removeEventListener('change', onScheme), { once: true });
  async function load() {
    const d = await api('/api/constellation?n=' + N);
    if (!d.nodes.length) { wrap.innerHTML = '<div class="muted" style="padding:30px">No people yet.</div>'; return; }
    resize(); build(d);
  }
  $('#inN').onchange = e => { N = +e.target.value; nodes = []; edges = []; hover = hoverE = null; load(); };
  await load();
}
