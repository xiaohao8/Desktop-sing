# SKILL · Desktop-sing PRISM UI 改造

> 本文件是编码 Agent 的工作契约：改造 Desktop-sing 的 UI 时必须遵守 Token 契约、
> 组件台账与验收清单。PRISM 只提供视觉语言与参数，**不复制上游源码**。

## 何时使用

- 修改 `lyrics_view.py`、`lyrics_overlay.py`、`ui/` 下任意界面与组件时。
- 新增设置项、主题、悬浮样式或屏保时。
- 发布前准入审计与字体合规检查时。

## Token 契约

- 唯一来源：`assets/prism/prism-tokens.json`（由 `TokenStore` 解析为 `Theme`）。
- 三层模型：`primitive` → `semantic` → `component`，component 只能引用 semantic。
- 颜色、圆角、间距、字号、动效时长禁止旁路硬编码；唯一例外是令牌定义处。
- 动效永远开启：`motion` 固定 1.0，不设 Reduce Motion 开关，忽略旧 `reduce_motion` 字段。

## 组件清单

见 `prism.config.json` 的 `components`（22 项，`glass-nav`、`switch-settings`、
`segmented-control`、`star-slider`、`select-sheet`、`dot-loader`、`glass-card`、
`stamp-card`、`crumpled-paper`、`glass-folder`、`tactile-button`、`status-dot`、
`liquid-glass-button`、`vinyl-cover`、`audio-player`、`theme-switch`、`settings-panel`、
`stat-card`、`list-cells`、`sidebar-nav`、`empty-state`、`toast-stack`）。

## 禁止事项

1. 禁止引入 QML / QtQuick / WebView / Electron / Node 运行时。
2. 禁止挂载 React 组件；所有 PRISM 组件以 QPainter 原生复刻。
3. 禁止硬编码颜色、散落时长、裸缓动、固定圆角、`!important`、inline style、魔法 z-index。
4. 禁止打包微软雅黑、Segoe UI、MiSans（含粗体）；字体库仅 Noto Sans SC + 钉钉进步体。
5. 禁止改动核心业务逻辑：歌词匹配、SMTC、播放控制、听歌统计、音源检索、保活。

## 验收清单

- [ ] `python -m pytest tests/test_prism_audit.py tests/test_motion_policy.py tests/test_theme_contrast.py` 通过。
- [ ] `prism_audit` 全量扫描结论 `PASS` 或已处置 `REVIEW`。
- [ ] `FontCompliance.scan_package(fonts)` 返回空列表。
- [ ] 3 主题 × 2 深浅渲染无异常，WCAG ≥ 4.5:1。
- [ ] 换肤 ≤300ms，动画 ≥55 FPS。
- [ ] 5 悬浮样式、14 配色主题、9 逐字动画、4 屏保功能零丢失。
- [ ] 存量配置迁移：`reduce_motion` 忽略不报错，`style` 内部键不改名。

## 溯源

组件来源见 `prism.config.json`；统一标注「参考交互，不复制源码」。