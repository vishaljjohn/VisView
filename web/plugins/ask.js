/* Ask questions: "how many photos of Sam in 2024?", "when was I last in Peru?", "who do I take the most photos with?"
   Answered from the index on this Mac (plugins/ask.py) and shown as a card above the search results. */
'use strict';
(function () {
  const isQuestion = t => /^\s*(how many|how much|when|where|who|what|which|did i|have i|show me when)\b/i.test(t);
  const inner = pageSearch;
  pageSearch = async function (q) {
    const t = q.get('q') || '';
    const ask = t && !q.get('img') && isQuestion(t) ? api('/api/ask?' + qs({ q: t })).catch(() => ({})) : null;
    await inner(q);
    if (!ask) return;
    const a = await ask;
    if (!a || !a.answer || (q.get('q') || '') !== ((new URLSearchParams(location.hash.split('?')[1] || '')).get('q') || '')) return;
    const card = h('div', 'ask-card');
    card.innerHTML = `<div class="ask-q muted small">${esc(t)}</div><div class="ask-a">${esc(a.answer)}</div>` +
      (a.detail ? `<div class="ask-d small">${esc(a.detail).replace(/\n/g, '<br>')}</div>` : '') +
      (a.people && a.people.length ? `<div class="circles ask-people">${a.people.slice(0, 8).map(p => `<a class="circle" style="color:inherit" href="#/person/${p.id}"><img src="${avatar(p)}"><div>${esc(p.label)}<br><span class="muted small">${fmtN(p.n)}</span></div></a>`).join('')}</div>` : '') +
      (a.ids && a.ids.length ? `<div class="ask-thumbs">${a.ids.map(id => `<img src="/thumb/${id}" data-id="${id}" loading="lazy" alt="">`).join('')}</div>` : '') +
      (a.link ? `<a class="btn ask-go" href="${esc(a.link)}">See the photos ›</a>` : '');
    card.addEventListener('click', e => { const im = e.target.closest('.ask-thumbs img'); if (im) location.hash = a.link || ''; });
    const v = $('#main') || document.body, tt = $('.ptitle', v);
    if (tt) tt.after(card); else v.prepend(card);
  };
})();
