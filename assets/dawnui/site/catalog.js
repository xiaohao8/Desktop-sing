/* DawnUI — the catalogue the website filters on.
   The library registers its components by set (lib/core.js, UIM.sets); this file adds what the site needs
   on top: a type for every component, and the per-file layout of set 07 for the embed snippet.
   TYPE lists one type key per component, in each set's own order (1 → 36). */
const CATALOG = (() => {
  const TYPES = [
    { key: 'buttons', en: 'Buttons & actions', zh: '按钮与操作' },
    { key: 'toggles', en: 'Toggles & checks', zh: '开关与勾选' },
    { key: 'sliders', en: 'Sliders & dials', zh: '滑块与旋钮' },
    { key: 'inputs', en: 'Inputs & forms', zh: '输入与表单' },
    { key: 'menus', en: 'Menus & navigation', zh: '菜单与导航' },
    { key: 'lists', en: 'Cards & lists', zh: '卡片与列表' },
    { key: 'loaders', en: 'Loaders & progress', zh: '加载与进度' },
    { key: 'status', en: 'Status & feedback', zh: '状态与反馈' },
    { key: 'text', en: 'Text & numbers', zh: '文字与数字' },
  ];

  const TYPE = {
    // 01 Elastic
    '04': `loaders inputs toggles menus loaders buttons loaders loaders menus toggles loaders toggles
           lists loaders buttons buttons buttons toggles sliders inputs menus lists sliders lists
           menus loaders buttons loaders menus toggles toggles sliders toggles text lists buttons`,
    // 02 Instant
    '05': `loaders buttons loaders status loaders loaders sliders status inputs menus buttons loaders
           menus status status status status text buttons toggles toggles toggles status loaders
           buttons buttons loaders status lists loaders text status lists inputs loaders loaders`,
    // 03 Mechanisms
    '06': `status inputs buttons menus toggles loaders menus lists buttons lists status inputs
           inputs menus status buttons lists inputs inputs toggles lists lists status lists
           sliders inputs buttons toggles buttons sliders buttons buttons buttons buttons status status`,
    // 04 Instruments
    '07': `sliders sliders sliders sliders sliders sliders menus menus buttons toggles toggles lists
           inputs inputs inputs inputs inputs inputs status lists inputs menus menus menus
           sliders inputs toggles inputs toggles toggles menus status lists buttons status menus`,
    // 05 Essentials
    '08': `buttons loaders inputs status menus toggles status loaders buttons loaders inputs status
           loaders toggles status buttons buttons sliders buttons inputs sliders loaders inputs loaders
           status buttons inputs status loaders buttons sliders menus buttons lists buttons inputs`,
  };
  for (const k in TYPE) TYPE[k] = TYPE[k].trim().split(/\s+/);

  /* What each set is, in a line (from the set notes). */
  const ABOUT = {
    '04': ['Springy loops: toggles, tab bars, dials and loaders with a little overshoot.', '带回弹的循环动效：开关、标签栏、旋钮与加载动画。'],
    '05': ['Timed micro-interactions: loaders, reactions, toggles, status and text.', '按节奏循环的微交互：加载、点赞、开关、状态与文字。'],
    '06': ['Operated, not watched: mechanisms borrowed from gears, latches, cameras and records.', '可以亲手操作：从齿轮、卡扣、相机和唱片里借来的机械原理。'],
    '07': ['Atomic web controls done precisely: sliders, pickers, menus, inputs and switches.', '精确的原子级网页控件：滑块、选择器、菜单、输入框与开关。'],
    '08': ['Everyday components real products ship: buttons, badges, sheets, uploads and status.', '真实产品里天天用到的组件：按钮、徽标、面板、上传与状态。'],
  };

  /* Set 07 is one file per component, in this order; the other sets are one file each. */
  const SET07 = `vernier-slider number-scrub push-range log-duration tape-picker ring-range fisheye-list
    safe-triangle-menu split-button tristate-check swipe-check sort-header format-mask ghost-complete
    token-search hotkey-recorder count-ring inline-edit intent-tooltip tree-branch find-bar index-scrubber
    ellipsis-pager sibling-crumbs detent-stepper aspect-lock unit-toggle reset-dot optimistic-switch
    guarded-switch priority-toolbar shortcut-reveal peek-link dismiss-chip spotlight-hint snooze-picker`
    .trim().split(/\s+/).map((n, i) => `set-07/${String(i + 1).padStart(2, '0')}-${n}.js`);

  /* Files a page needs to show one component. */
  const files = (setId, index) => setId === '07'
    ? { css: ['set-07/kit.css'], js: ['core.js', 'set-07/kit.js', SET07[index]] }
    : { css: [`set-${setId}.css`], js: ['core.js', `set-${setId}.js`] };

  return { TYPES, TYPE, ABOUT, files };
})();
