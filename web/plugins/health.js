/* Health panel on the Settings page (plugins/health.py): photos drive, last scan, last backup, last test run. */
'use strict';
window.healthPanel = async function (box) {
  const h = await api('/api/health');
  const ago = t => {
    if (!t) return 'never';
    const m = Math.round((h.now - t) / 60);
    return m < 1 ? 'just now' : m < 60 ? m + ' min ago' : m < 1440 ? Math.round(m / 60) + ' h ago' : Math.round(m / 1440) + ' days ago';
  };
  const row = (state, label, text, extra = '') => `<div class="hl-row"><span class="hl-dot ${state}"></span><b>${label}</b><span>${text}</span>${extra}</div>`;
  const d = h.drive, sc = h.scan, bk = h.backup, ts = h.tests;
  const where = d.kind === 'drive' ? `Drive “${esc(d.name)}”` : d.kind === 'cloud' ? esc(d.name) : 'On this Mac';
  const space = d.connected && d.total_gb ? ` · ${fmtN(Math.round(d.free_gb))} GB free of ${fmtN(Math.round(d.total_gb))} GB` : '';
  const low = d.connected && d.total_gb && d.free_gb < Math.max(10, d.total_gb * 0.03);
  let html = row(!d.connected ? 'bad' : low ? 'warn' : 'ok', 'Photos', d.connected ? `${where} connected${space}${low ? ' — almost full' : ''}`
    : `${where} ${d.error === 'not responding' ? 'is not responding' : 'is not connected'} — photos you’ve seen still show from the index; plug it in to open full-size ones`);
  if (sc) {
    const bits = [];
    if (sc.stopped) bits.push('stopped early (the drive went away) — the rest is analysed on the next scan');
    if (sc.errors) bits.push(`${fmtN(sc.errors)} couldn’t be read`);
    if (sc.cloud_only) bits.push(`${fmtN(sc.cloud_only)} online-only files skipped (download them in Finder to include them)`);
    const old = h.now - sc.finished > 14 * 86400;
    html += row(sc.stopped || old ? 'warn' : 'ok', 'Last scan', `${ago(sc.finished)}${sc.files ? ` · ${fmtN(sc.files)} files` : ''}${bits.length ? ' · ' + esc(bits.join(' · ')) : ''}`);
  } else html += row('warn', 'Last scan', 'not yet');
  if (bk && !bk.error) {
    const stale = !bk.last || h.now - bk.last > 3 * 86400;
    const extra = bk.extra ? (bk.extra_ok ? ` · second copy on ${esc(bk.extra)}` : ` · second copy on ${esc(bk.extra)} skipped (not connected)`) : ' · no second copy';
    html += row(!bk.last ? 'bad' : stale || (bk.extra && !bk.extra_ok) ? 'warn' : 'ok', 'Last backup', `${ago(bk.last)}${extra}`,
      `<a href="#" id="hlBk" class="small">Backups</a>`);
  }
  if (ts) html += row(ts.ok ? 'ok' : 'bad', 'Last test run', `${ago(ts.at)} · ${esc(ts.ok ? 'passed' : 'failed')}${ts.summary ? ' · ' + esc(ts.summary) : ''}`);
  else html += row('none', 'Last test run', 'no record (tests run each time the app is rebuilt)');
  if (h.index && h.index.size_mb != null) html += row(h.index.free_gb != null && h.index.free_gb < 5 ? 'warn' : 'ok', 'Index', `${fmtN(h.index.size_mb)} MB${h.index.free_gb != null ? ` · ${fmtN(Math.round(h.index.free_gb))} GB free on that disk` : ''}`);
  const vd = h.video;
  if (vd && !vd.error) {
    const a = vd.addon || {};
    const parts = [];
    if (vd.need) parts.push(`${fmtN(vd.ready)} of ${fmtN(vd.need)} older-format videos (AVI, WMV, 3GP …) have a playable copy${vd.converting ? ' · making more now' : ''}`);
    else parts.push('every video plays as it is');
    if (vd.need_addon) parts.push(`${fmtN(vd.need_addon)} need the video add-on`);
    if (vd.failed) parts.push(`${fmtN(vd.failed)} couldn’t be converted`);
    parts.push(a.installed ? `video add-on (ffmpeg) installed${a.source === 'Homebrew' ? ' from Homebrew' : ''}`
      : a.installing ? `installing the video add-on… ${a.total ? Math.round(100 * a.done / a.total) + '%' : ''}`
      : 'rare formats macOS can’t play need the free video add-on (ffmpeg, about 30 MB)' + (a.error ? ` — last try failed: ${esc(a.error)}` : ''));
    html += row(vd.need_addon || vd.failed ? 'warn' : 'ok', 'Videos', esc(parts.join(' · ')),
      !a.installed && !a.installing ? `<button class="btn small" id="hlFF">Install video add-on</button>` : '');
  }
  box.innerHTML = html;
  const ff = $('#hlFF', box);
  if (ff) ff.onclick = async () => {
    ff.disabled = true; ff.textContent = 'Installing…';
    await post('/api/playable/addon', {}).catch(() => { });
    const poll = async () => {
      const s = await fetch('/api/playable/addon').then(r => r.json()).catch(() => ({}));
      if (s.installing) { ff.textContent = `Installing… ${s.total ? Math.round(100 * s.done / s.total) + '%' : ''}`; setTimeout(poll, 1000); } else window.healthPanel(box);
    };
    poll();
  };
  const b = $('#hlBk', box);
  if (b) b.onclick = e => { e.preventDefault(); const p = $('#st-bk'); if (p) p.scrollIntoView({ block: 'start' }); };
};
