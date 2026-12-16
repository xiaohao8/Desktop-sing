<p align="center">
  <img src="docs/readme/home.png" alt="DawnUI home page" width="880">
</p>

<h1 align="center">DawnUI</h1>

<p align="center">
  180 个网页微交互，纯 HTML、CSS 与 JavaScript，无需构建、零依赖。<br>
  180 interface micro-interactions in plain HTML, CSS and JavaScript.
</p>

<p align="center">
  <a href="https://dawnuix.vercel.app/">Live site</a> ·
  <a href="https://dawnuix.vercel.app/components/">Components</a> ·
  <a href="https://dawnuix.vercel.app/works/">Works</a> ·
  <a href="https://dawnuix.vercel.app/author/">Author</a>
</p>

<p align="center">
  <img alt="no build" src="https://img.shields.io/badge/build-none-brightgreen">
  <img alt="zero dependencies" src="https://img.shields.io/badge/dependencies-0-blue">
  <img alt="PolyForm Noncommercial 1.0.0" src="https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-lightgrey">
  <img alt="live" src="https://img.shields.io/badge/live-dawnuix.vercel.app-black">
</p>

<p align="center"><b>中文</b> · <a href="#english">English</a></p>

---

## 中文

**DawnUI** 是一套 **180 个网页微交互**，分成 5 组、每组 36 个，全部用纯 HTML、CSS 和 JavaScript 写成。没有框架、没有打包工具、不需要安装任何东西。点开一个组件、玩一玩，然后把精确的文件——或者一个完整的单文件 HTML——带回你自己的页面。

### 在线地址

- 首页：<https://dawnuix.vercel.app/>
- 全部 180 个组件：<https://dawnuix.vercel.app/components/>
- 作品：<https://dawnuix.vercel.app/works/>
- 作者：<https://dawnuix.vercel.app/author/>

### 内容

| | |
|---|---|
| **180** | 个组件，5 组 × 36 |
| **9** | 种类型：按钮、开关、滑块、输入、菜单、列表、加载、状态、文字 |
| **106 / 74** | 可上手 / 自动播放 |
| **0** | 依赖与构建步骤 |

五组分别是 **弹性 Elastic**（04）、**瞬间 Instant**（05）、**机制 Mechanisms**（06）、**仪器 Instruments**（07）和 **精简 Essentials**（08），站点上显示为 01–05。04/05/06/08 每组一个 JS 文件；07 组是一个组件一个文件，共用一套 kit。

### 截图

| 组件页 | 作品页 |
|---|---|
| <img src="docs/readme/components.png" alt="组件页"> | <img src="docs/readme/works.png" alt="作品页"> |

<img src="docs/readme/detail.png" alt="组件详情与完整单文件复制" width="880">

### 使用单个组件

1. 点开想要的组件。
2. 在详情面板里点 **复制完整文件**。
3. 把复制出来的内容保存成 `.html` 直接打开，或者贴进任何页面。里面已经包含这个组件、它的 CSS 和最小公共运行时；不依赖外部文件、不需要构建、不联网。

07 组本来就是一个组件一个文件；其他组复制出来时只带当前组件的 `def(...)`、共享前置代码和这个组件的 CSS，不会把同组另外 35 个组件一起带上。

### 本地运行

```bash
git clone https://github.com/csuyincs-creator/dawnui.git
cd dawnui
python3 -m http.server 5178
# 打开 http://localhost:5178
```

任何静态文件服务器都可以。没有构建，也没有包管理步骤。

### 目录

```
index.html          首页
components/         全部 180 个组件，实时运行，可按类型/合集/交互方式/关键词筛选
works/              视频与文章，可按平台筛选（?p=douyin|wechat）
author/             作者页
lib/                组件库：core.js、每组一个文件，set-07/ 一组件一文件
site/               站点脚本、样式、目录数据与作品数据
docs/readme/        本 README 使用的截图
```

### 许可

DawnUI 遵循 [PolyForm Noncommercial License 1.0.0](LICENSE.md)，**非商业用途免费**：个人项目、学习、研究、教学和非营利工作。分享副本时，请保留协议和其中的 `Required Notice:` 行。

**商业用途**——客户项目、产品、公司网站——需要先获得作者许可。请联系 **清晨方白晓**：[csuyincs@gmail.com](mailto:csuyincs@gmail.com?subject=DawnUI%20commercial%20license)。

---

## English

**DawnUI** is a collection of **180 interface micro-interactions** in five sets of 36, written in plain HTML, CSS and JavaScript. There is no framework, no bundler and nothing to install. Open a component, play with it, then take the exact files — or one self-contained HTML file — into your own page.

### Live

- Home: <https://dawnuix.vercel.app/>
- All 180 components: <https://dawnuix.vercel.app/components/>
- Works: <https://dawnuix.vercel.app/works/>
- Author: <https://dawnuix.vercel.app/author/>

### What is inside

| | |
|---|---|
| **180** | components, five sets of 36 |
| **9** | types: buttons, toggles, sliders, inputs, menus, lists, loaders, status, text |
| **106 / 74** | hands-on / auto-playing pieces |
| **0** | dependencies and build steps |

The five sets are **Elastic** (04), **Instant** (05), **Mechanisms** (06), **Instruments** (07) and **Essentials** (08); the site shows them as 01–05. Sets 04/05/06/08 ship as one JavaScript file per set; set 07 is one file per component on a shared kit.

### Screenshots

| Components | Works |
|---|---|
| <img src="docs/readme/components.png" alt="Components page"> | <img src="docs/readme/works.png" alt="Works page"> |

<img src="docs/readme/detail.png" alt="Component detail with the standalone file copy" width="880">

### Use one component

1. Open the component you want.
2. In the detail panel, press **Copy full file**.
3. Save the copied text as a `.html` file and open it, or paste it into any page. It contains that component, its CSS and the minimal shared runtime; there are no external files, no build step and no network requests.

Set 07 is already one file per component. For the other sets the copied file carries just the selected component's `def(...)` code, the shared prelude and that component's CSS — not the other 35 components.

### Run locally

```bash
git clone https://github.com/csuyincs-creator/dawnui.git
cd dawnui
python3 -m http.server 5178
# open http://localhost:5178
```

Any static file server works. There is no build and no package manager step.

### Layout

```
index.html          the homepage
components/         all 180, live and filterable (?type=…&set=…&mode=…&q=…)
works/              videos and articles, filterable by platform (?p=douyin|wechat)
author/             the author page
lib/                the component library: core.js, one file per set, set-07/ one file per component
site/               the site's scripts, styles, catalogue and Works data
docs/readme/        the screenshots in this README
```

### License

DawnUI is **free for non-commercial use** under the [PolyForm Noncommercial License 1.0.0](LICENSE.md): personal projects, study, research, teaching and non-profit work. When you share a copy, keep the license and its `Required Notice:` line.

**Commercial use** — client work, a product, a company website — needs the author's permission first. Contact **清晨方白晓** at [csuyincs@gmail.com](mailto:csuyincs@gmail.com?subject=DawnUI%20commercial%20license).

---

<p align="center">
  Made by <b>清晨方白晓</b> · Fang Baixiao in the morning<br>
  <a href="https://github.com/csuyincs-creator/dawnui">GitHub</a> ·
  <a href="https://dawnuix.vercel.app/">Live</a> ·
  <a href="LICENSE.md">License</a>
</p>

<p align="center"><sub>微信支付 · WeChat Pay</sub></p>
<h3 align="center">请我喝杯咖啡 · Buy me a coffee</h3>

<p align="center">如果 DawnUI 帮你省了点时间，可以请我喝杯咖啡。完全随意，都很感谢。<br>
If DawnUI saved you some time, you can treat me to a coffee. Entirely optional, always appreciated.</p>

<p align="center"><img src="site/tip-qr.png" width="220" alt="WeChat Pay code for 清晨方白晓 / 清晨方白晓的微信收款码"></p>

<p align="center"><sub>用微信扫一扫。在手机微信里，长按二维码即可识别。<br>
Scan with WeChat. In WeChat on your phone, long-press the code.</sub></p>
