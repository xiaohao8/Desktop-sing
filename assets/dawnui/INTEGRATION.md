# DawnUI 接入说明

## 来源与版本

- Repo: https://github.com/csuyincs-creator/dawnui
- Snapshot: 2026-12-13（main 分支压缩包）
- Author: 清晨方白晓
- License: PolyForm Noncommercial 1.0.0

**商用前必须向作者取得商业授权。** 当前四个应用都按“个人/学习/非商业”方式接入，保留 `LICENSE.md` 与 `NOTICE.md`。

## 目录

```
vendor/dawnui/
├─ components/index.html    # 180 个组件的总览页（真正入口）
├─ lib/                     # 全部 set-*.css / set-*.js / core.js
├─ site/                    # 组件页的导航、样式、缩略图
├─ index.html               # 跳转到 components/index.html
├─ LICENSE.md
└─ NOTICE.md
```

没有构建步骤，没有 npm 依赖，没有运行时网络请求。

## 四个应用里的入口

| 应用 | 静态资源位置 | 入口 |
| --- | --- | --- |
| FreeCinema | `src/renderer/public/dawnui/` | 侧栏「实验室 → DawnUI 组件库」，路由 `#/dawnui` |
| Desktop-note | `public/dawnui/` | 设置 → 实验室 → 打开组件库（应用内 iframe 弹层） |
| LyricDeck | `assets/dawnui/`，打包进 `_MEIPASS/dawnui/` | 设置 → 系统 → 界面实验室 → DawnUI 组件库（系统浏览器） |
| 醉里音乐 | `public/dawnui/` | 设置 → DawnUI → 打开组件库（应用内 iframe 弹层） |

## 为什么用 iframe / 系统浏览器

DawnUI 的每个组件都带自己的全局 CSS 变量、`body` 样式和事件监听，直接塞进产品页面会污染现有主题。统一用 iframe 隔离；LyricDeck 是 PySide6，不能直接跑 HTML/JS，所以用系统浏览器打开同一份静态库，再按需要把具体动效移植到 Qt。

## 挑组件进产品时

1. 先在组件库点开目标组件，确认是“可上手”还是“自动播放”。
2. 只搬需要的 CSS 变量和状态机，不要整页复制。
3. 保留 `prefers-reduced-motion` 分支；DawnUI 的弹簧参数偏强，产品里建议把位移和时长压到 60%–80%。
4. 控件颜色必须换成本项目的 token，不要直接使用 DawnUI 的黑白演示色。
