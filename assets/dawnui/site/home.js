/* DawnUI — the homepage: a live window of picked components, then ways into the components page. */
(() => {
  const G = Gallery;

  /* Eight for the hero window, two from each of the four main sets: [set id, English name]. */
  const FEATURED = [
    ['05', 'Heart Burst'], ['06', 'Rubber Stamp'], ['07', 'Vernier Slider'], ['08', 'Follow Button'],
    ['05', 'Day Night'], ['06', 'Vinyl Scrub'], ['07', 'Tape Picker'], ['08', 'Face ID'],
  ];
  const picked = FEATURED.map(([sid, en]) => G.entries.find(e => e.sid === sid && e.it.en === en)).filter(Boolean);
  const heroGrid = document.getElementById('heroGrid');
  picked.forEach(e => heroGrid.append(G.makeItem(e, { compact: true, onOpen: x => G.open(picked, x) })));
  G.fitGrid(heroGrid);

  // ---------- ways in: by type, by set ----------
  const arrow = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M13 6l6 6-6 6"/></svg>';
  document.getElementById('typeLinks').innerHTML = G.types.map(t =>
    `<a class="hp-type" href="components/?type=${t.key}"><b>${T(t.en, t.zh)}</b>`
    + `<span class="hp-type-r"><span>${G.entries.filter(e => e.type === t.key).length}</span>${arrow}</span></a>`).join('');
  document.getElementById('setLinks').innerHTML = G.sets.map(s => {
    const [en, zh] = CATALOG.ABOUT[s.id] || ['', ''];
    return `<a class="hp-set-row" href="components/?set=${s.id}"><span class="hp-pn">${G.setNo(s)}</span>`
      + `<b>${T(s.name.en, s.name.zh)}</b><p>${T(en, zh)}</p><span>${T(`${s.items.length} components`, `${s.items.length} 个组件`)}</span></a>`;
  }).join('');

  // ---------- license ----------
  /* Free for non-commercial use (PolyForm Noncommercial 1.0.0); commercial use needs the author's permission. */
  const { licenseUrl, contact } = G.SITE;
  const link = (href, html) => `<a class="hp-text-link" href="${href}" target="_blank" rel="noopener">${html}</a>`;
  document.getElementById('licenseText').innerHTML =
    T('Yes, for non-commercial use: personal projects, study, research, teaching and non-profit work, under the PolyForm Noncommercial License 1.0.0. When you share a copy, keep the license and its notice line.',
      '可以用于非商业用途：个人项目、学习、研究、教学和非营利工作，遵循 PolyForm Noncommercial 1.0.0 协议。分享副本时，请保留协议及其版权声明。')
    + T(' Anything commercial, such as client work, a product or a company website, needs the author\'s permission first: contact 清晨方白晓 for a commercial license.',
      '任何商业用途，例如客户项目、产品或公司网站，都需要先获得作者许可：请联系清晨方白晓获取商业授权。')
    + `<br><br>${link(licenseUrl, T('Read the license', '阅读协议'))}`
    + (contact ? ` &nbsp; ${link(contact, T('Ask about commercial use', '咨询商业授权'))}` : '');

  // ---------- the code block: one real full file, the same text a component's copy button gives ----------
  const pre = document.querySelector('.hp-code pre');
  const copyBtn = document.getElementById('copyCode');
  const sample = G.entries.find(e => e.sid === '05' && e.it.en === 'Heart Burst');
  G.fullSnippet(sample)
    .then(text => { pre.textContent = text; copyBtn.disabled = false; })
    .catch(err => {
      console.error('homepage full file', err);
      pre.textContent = L('The file could not be built here. Open any component and use its copy button.',
        '这里未能生成文件。请打开任意组件，使用详情里的复制按钮。');
      copyBtn.hidden = true;
    });
  copyBtn.addEventListener('click', () => {
    if (!copyBtn.disabled) G.copy(copyBtn, pre.textContent, T('Copy full file', '复制完整文件'));
  });

  G.boot();
})();
