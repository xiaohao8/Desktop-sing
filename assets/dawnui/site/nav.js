/* DawnUI — the nav every page shares: language, theme, and the source and license links.
   The theme switch is the library's own Day Night (02 Instant · 20). Its build() renders the switch and
   starts a demo loop that flips it every 1.8 s; the site keeps the rendered markup (a copy) and drives
   its .night class from the theme instead, so the loop is left flipping the unused original.
   Load order: lib/core.js, lib/set-05.js (or every set), this file, then the page's own script. */
const Nav = (() => {
  // ---------- the site's identity; the star count is refreshed from GitHub at load ----------
  const SITE = {
    repo: 'https://github.com/csuyincs-creator/dawnui',     // the repository (the source link and star count)
    stars: 0,     // shown until GitHub answers, or when the request fails
    license: 'PolyForm Noncommercial 1.0.0',
    licenseUrl: 'https://polyformproject.org/licenses/noncommercial/1.0.0',
    contact: 'mailto:csuyincs@gmail.com?subject=DawnUI%20commercial%20license',  // where to ask about commercial use
  };

  const sysDark = matchMedia('(prefers-color-scheme: dark)');
  const dark = () => (document.documentElement.dataset.theme || (sysDark.matches ? 'dark' : 'light')) === 'dark';
  const themeBtn = document.getElementById('themeBtn');
  const set05 = UIM.sets.find(s => s.id === '05');
  const dayNight = set05 && set05.items.find(it => it.en === 'Day Night');
  let dn = null;
  if (themeBtn && dayNight) {
    const tmp = document.createElement('div');
    dayNight.build(tmp);
    dn = tmp.firstElementChild.cloneNode(true);
    dn.classList.toggle('night', dark()); // set before it's on the page, so it doesn't animate on load
    themeBtn.replaceChildren(dn);
  }
  const syncTheme = () => {
    dn?.classList.toggle('night', dark());
    themeBtn?.setAttribute('aria-checked', dark());
  };
  themeBtn?.addEventListener('click', () => {
    const next = dark() ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    localStorage.setItem('dawnui-theme', next);
    syncTheme();
  });
  sysDark.addEventListener('change', syncTheme); // following the system until a choice is saved
  syncTheme();

  document.querySelectorAll('#langSeg button').forEach(b => b.addEventListener('click', () => applyLang(b.dataset.lang)));

  /* The GitHub links: the repository, and its star count read from GitHub. The last answer is kept for
     five minutes (the public API allows 60 requests an hour per visitor), so the number stays current
     without a rebuild; a failed request just leaves the number that was already showing. */
  document.querySelectorAll('[data-repo]').forEach(a => { a.href = SITE.repo || 'https://github.com/'; a.target = '_blank'; a.rel = 'noopener'; });
  const showStars = n => {
    SITE.stars = n;
    document.querySelectorAll('[data-stars]').forEach(b => { b.textContent = n; });
    document.querySelectorAll('.hp-gh[data-repo]').forEach(a => { a.setAttribute('aria-label', `DawnUI on GitHub, ${n} stars`); });
  };
  showStars(SITE.stars);
  const STARS_KEY = 'dawnui-stars';
  try {
    const saved = JSON.parse(localStorage.getItem(STARS_KEY) || 'null');
    if (saved && Number.isFinite(saved.n)) showStars(saved.n);
    if (!saved || Date.now() - saved.t > 5 * 60 * 1000) {
      fetch(SITE.repo.replace('github.com', 'api.github.com/repos'), { headers: { Accept: 'application/vnd.github+json' } })
        .then(r => (r.ok ? r.json() : Promise.reject(new Error(r.status))))
        .then(d => {
          if (Number.isFinite(d.stargazers_count)) {
            showStars(d.stargazers_count);
            localStorage.setItem(STARS_KEY, JSON.stringify({ n: d.stargazers_count, t: Date.now() }));
          }
        })
        .catch(() => {}); // offline, or the API said no: keep what is on screen
    }
  } catch { /* storage blocked: still try the request */ }
  document.querySelectorAll('[data-license]').forEach(a => { a.href = SITE.licenseUrl; a.target = '_blank'; a.rel = 'noopener'; });

  /* The page the nav is on: its link is marked as current. */
  const here = document.body.dataset.page;
  document.querySelectorAll('.hp-links a[data-page]').forEach(a => { if (a.dataset.page === here) a.setAttribute('aria-current', 'page'); });

  return { SITE };
})();
