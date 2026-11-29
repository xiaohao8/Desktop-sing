# 桌面歌词（Desktop-sing）UI 重构方案

> 生成日期：2026-11-29 · 分支：`feat/settings-ui-refresh` · 状态：评审稿
> 依据：AST 结构实测（核心 21,263 行）、`ui_theme.py` 全量阅读、深浅双态截图评估（`outputs/_polish2/`）、`.workbuddy` 工程守则。

---

## 0. 结论（TL;DR）

项目的 UI 底子好：`ui_theme.py` 已是合格的令牌系统，`app/` 包已预留拆分缝隙，视觉完成度高。**重构方向不是推倒重来，也不是迁 QML / 换框架，而是：**

1. **立规矩** —— 渲染三条铁律 + AST 守卫测试锁死；
2. **拆房子** —— 顺着已有 `app/` 缝隙，用绞杀者模式把 14k 行的 `lyrics_overlay.py` 拆开；
3. **制度化** —— 把"封面取色、可读性、深浅双态"从口头约定变成可断言、可回归的流程。

---

## 1. 现状诊断（数据）

### 1.1 文件级结构（AST 实测，2026-11-29）

| 文件 | 行数 | 类/函数/全局 | 核心问题 |
|---|---|---|---|
| lyrics_overlay.py | 14,112 | 19 类 / 178 函数 / 193 全局 | 上帝文件（见 1.2） |
| lyrics_view.py | 4,947 | 25 类 / 58 函数 | 视图混网络：歌单 6 平台 fetch/parse + `http.client` 连接类 ~700 行 |
| ui_theme.py | 837 | 2 类 / 9 函数 | ✅ 合格内核，无问题 |
| ui_glass.py | 425 | 1 类 | GlassButton 349 行 27 方法，偏重但可接受 |
| app/*.py | ~470 | 6 模块 | ✅ 薄缝层已建好，注释明确"渐进拆分、不一次重写" |
| **合计** | **21,263** | 55 类 | — |

### 1.2 lyrics_overlay.py 内部（要拆的对象）

| 成员 | 规模 | 说明 |
|---|---|---|
| `LyricOverlay` | 3,791 行 / 173 方法 | 上帝对象：布局+绘制+状态机+窗口协调 |
| `SettingsPanel` | 1,329 行 / 47 方法 | `_build` 一个方法 434 行；`_apply_qss` 270 行 |
| 媒体探针 | ~1,200 行 | `_QQMusicProbe` 553 + `MediaWatcher` 391 + `_AudioProbe` 251，与 UI 同文件 |
| 歌词网络栈 | ~800 行 | `_gather_sources` 194 行、`fetch_lyrics` 95、`download_font` 115 等 |
| 其余 | — | 托盘（`_build_tray` 217 行）、热键、屏保 554 行、i18n、ctypes 结构、`_selftest` 210 行 |

### 1.3 样式三轨并行（最大隐患）

| 轨道 | 现状 | 判定 |
|---|---|---|
| QSS 令牌（ui_theme） | 两套 scope（main/overlay）+ 占位符校验 | ✅ 正规军 |
| 自绘 paintEvent | 全仓 17 处（LyricsCanvas、StageBackdrop、GlassButton…） | ✅ 合理，但需令牌化取色 |
| 散落字面量 | ui_theme 之外 hex 79 处 + `QColor()` 245 处 | ❌ 主题回退根源 |

截图里已挂账的「浅色主题『沉浸歌词』按钮图标对比度偏低」就是这一类的症状。

### 1.4 好的一面（要保住的资产）

1. `ui_theme.py`：Theme 60+ 语义令牌、3 主题（墨/青瓷/amber 实验）× 深浅、系统外观跟随、reduce-motion、WCAG `luminance/contrast_ratio/readable_on`、QSS 占位符校验。
2. `app/` 薄缝层：bootstrap / context / runtime / shell / media_service / lyrics_service。
3. 守卫测试文化：滚轮守卫、ReDoS 审计、drift 对齐、i18n 残留扫描、PYZ 模块清单校验。
4. 深浅双态截图矩阵已在做（`_polish2/`）。
5. 视觉完成度高：now / report / settings / 迷你条，深浅双态齐全。

---

## 2. 重构提升意见（按优先级）

### P0 — 先立渲染铁律，再动刀（成本最低、收益最大）

1. **hex 禁令**：hex 颜色只允许出现在 `ui_theme.py` 与 `ui_glass.py`；其余 79 处散落 hex 全部换语义令牌。
2. **渲染分工**：chrome（窗口壳/栏/菜单）走 QSS 令牌；画布类（LyricsCanvas、StageBackdrop、迷你条）走 QPainter + theme 令牌；组件内禁止现配 QColor。
3. **视图禁网络**：视图模块禁止 import `http.client` / `urllib`。
4. 三条均用 **AST 守卫测试**锁死（参照 `_test_drift_align.py` 的 AST 提取先例），进 CI。

### P0 — 绞杀者模式拆 lyrics_overlay.py

`lyrics_overlay` 保留为门面（re-export 全部旧名字），子系统逐个搬出，**每步一个 PR + 全量 smoke**。

目标结构：

```text
desktop-sing/
├── app/               # 已有：启动编排、上下文、窗口协调
├── ui/
│   ├── widgets.py     # Segmented / Switch / ThemeSwatches / GlassButton / 焦点环
│   ├── panels/        # SettingsPanel（数据驱动重建）、WelcomeDialog
│   ├── overlay.py     # LyricOverlay 本体（只留布局+绘制+状态机）
│   └── saver.py       # AmbientSaver + SaverPreview
├── media/             # MediaWatcher + SMTC/QQ窗口/WASAPI 探针（~1,200 行）
├── lyrics/            # fetch_lyrics / 缓存 / 匹配评分 / 翻译合并
├── integrations/      # GlobalHotkeys + 托盘
├── playlists/         # 从 lyrics_view.py 搬出的 6 平台 fetch/parse（纯函数化）
├── i18n.py            # _tr + 语言表
└── fonts.py           # _load_fonts / download_font / 字体安全四件套
```

搬迁顺序（按耦合从低到高）：

1. i18n + 字体（叶子依赖）
2. 歌词网络栈 → `lyrics/`
3. 媒体探针 → `media/`
4. 热键 + 托盘 → `integrations/`
5. SettingsPanel 数据驱动重建 → `ui/panels/`
6. 屏保 → `ui/saver.py`

兼容要点：门面模块每步转发导出，保证 `_cfg_sandbox`、smoke_test、PyInstaller 静态分析、CArchive/marshal 校验全部不受影响。

### P1 — lyrics_view.py 瘦身

歌单网络栈拆到 `playlists/` 并纯函数化（已有 `PlaylistFetchThread`，网络逻辑天然可剥离），视图层只剩"拿到数据怎么画"。

### P1 — SettingsPanel 数据驱动重建

434 行的 `_build` 改成声明式行模型（每行 = key + 控件类型 + 标签 + 提示 + 约束），一个通用渲染器生成。副产品：设置页页内搜索、`_audit_settings_panel` 审计更全面、加设置项只写数据不写布局。

### P2 — 收敛自绘控件

`Segmented` / `Switch` / `_FocusRingByKeyboard` / `GlassButton` 进 `ui/widgets.py`，焦点环只留一份实现；GlassButton 与 QSS ghost 按钮明确分工（玻璃材质专用），防止长出第三轨样式。

### P2 — 工程卫生

根目录 ~40 个 `_diag_*` / `_apply_*` / `_add_smoke*` 脚本移进 `tools/dev/`（或删）；`outputs/` 进 `.gitignore`。它们正在污染 PyInstaller 模块扫描面与 codebase 索引。

### 顺手还账

浅色主题「沉浸歌词」按钮图标色改由 `readable_on(accent, bg)` 派生（与卡拉OK当前行同一套逻辑），此类问题以后不再冒。

---

## 3. 设计思路

1. **定位**：播放器是"控制台"（克制、令牌化、信息密度优先）；桌面歌词是"主角"（ios/glass/vinyl/native/spotify 五风格是产品核心竞争力，资源向它倾斜）。
2. **三层令牌模型**：primitive（原始色）→ semantic（surface/text/accent/success/danger…已有）→ component（primary 按钮、nav 项…已用 objectName 实现）。补：把"封面取色"正式纳入 semantic 层，`accent1` 经 `readable_on` 派生做成唯一入口，禁止旁路。
3. **先一致性后扩展**：`fs_*` / `s1-s6` / `r_*` / `m_*` / easing 已在 Theme 里；散落字号（28/30/32px 这类）收进 fs 刻度或 4px 步进倍数；amber 实验主题走"转正流程"（对比度断言全绿 → 进 `RELEASED_THEME_IDS`）。
4. **可读性是可断言量**：补一个单测遍历"所有文本角色 × 所有主题 × 深浅"断言 WCAG ≥ 4.5:1；深浅双态截图进 Definition of Done。
5. **动效纪律**：reduce-motion 已接 ThemeManager；把 `m_fast/m_base/m_slow` 贯彻到所有 QPropertyAnimation（硬编码 duration 全改），动效时长永远从主题取。
6. **信息架构**：设置页按「主题外观 / 歌词 / 桌面 / 屏保 / 快捷键 / 关于」分组（数据驱动后加组只是加数据），随后加页内搜索；播放器侧栏下方空区补「最近播放」入口（HistoryRow 组件已存在）。
7. **明确不做**：不迁 QML/QtQuick（性能没问题，重写成本远超收益）、不引入第三方 UI 库、不做换肤插件系统。

---

## 4. 工具

| 用途 | 工具 | 说明 |
|---|---|---|
| Lint / 格式化 | ruff | 一个工具顶 flake8+isort+pyupgrade，配 pre-commit |
| 类型检查 | mypy | 渐进启用，先覆盖 `app/`、`ui_theme.py` |
| 测试统一 | pytest | 收编 20+ 个 `_test_*.py`，`QT_QPA_PLATFORM=offscreen` 跑 |
| 架构守卫 | AST 守卫测试 | 上述三条铁律 + 文件行数预算（超 5,000 行报警） |
| 截图回归 | `tools/ui_matrix.py`（合并现有矩阵脚本） | 全页面 × 深浅 × 主题一张矩阵 + Pillow 感知 diff |
| 性能 | py-spy、psutil、tracemalloc | 沿用 `_diag_footprint` / `_diag_theme_perf` 思路，固化基线对比 |
| CI | GitHub Actions | offscreen pytest + ruff + 构建冒烟 + **PYZ 模块清单校验**（ctypes.wintypes 教训自动化） |
| i18n 守卫 | 沿用 `_test_205_sweep` 思路 | 扫新增中文文案缺翻译 |
| 真机实测 | computer-use 截真窗口 | 模拟器截图不算数 |

---

## 5. UI 开发路径

| 阶段 | 内容 | 验收 | 预估 |
|---|---|---|---|
| 0 收尾本分支 | 修浅色「沉浸歌词」对比度；跑 smoke + player UI 测试 + 深浅矩阵截图；提交未提交的 3 个文件并同步主仓推送 | 截图矩阵无意外 diff，PR 合并 | 1-2 天 |
| 1 护栏先行 | pytest 收编、ruff、三条 AST 守卫、`tools/ui_matrix.py`、CI 骨架 | 守卫在旧代码上抓出真实违规清单 | ~1 周 |
| 2 拆 lyrics_view | 歌单网络栈 → `playlists/` 纯函数化 | lyrics_view 归零网络 import，行为不变 | ~1 周 |
| 3 拆 lyrics_overlay | 按 P0 六步顺序，每步一个 PR | 每步全量 smoke 通过；文件全部 <5,000 行 | 2-3 周 |
| 4 设计系统硬化 | hex 清零、动效令牌贯穿、对比度单测、amber 转正流程、设置页数据驱动重建 | 对比度断言全绿；加设置项只写数据 | ~2 周 |
| 5 可选演进 | 设置页搜索、侧栏最近播放、主题 playground 合成图 | 按需 | 按需 |

**每阶段必须遵守的既有守则**（源自 `.workbuddy/memory/MEMORY.md`）：

1. 改主文件前先 `cp x.py x.py.bak`；CRLF 文件用 `io.open(newline='')` 处理。
2. `save_config` 类落盘一律原子写（tmp→fsync→os.replace）。
3. 滚动区里的输入控件必须装滚轮守卫（`_WheelToScroll`），改设置页后跑 `_audit_settings_panel.py`。
4. 新增任何 ctypes 子模块/属性式引用后，必须复查 PYZ 模块清单（CArchiveReader 流程）。
5. 主路径不许有装饰性同步 IO；封面走独立 `cover_ready` 信号。
6. 绝不能改回嵌套量词正则（ReDoS 教训）；`_SIDE_BAD` 必须含 `[^\S ]`。

---

## 附录 A：结构数据复测方法

本方案 §1 的数字由 AST 脚本实测生成（统计顶层类/函数/全局、方法数、`setStyleSheet`/`paintEvent`/`QColor()`/hex 字面量计数、跨模块引用数、超长函数清单）。该脚本后续可固化为 `tools/audit_ui_structure.py` 进阶段 1 的守卫体系，当前副本在仓库外的 `Desktop\代码\desktop-lyrics\.cowork-temp\analyze_ui.py`。

## 附录 B：截图基线

深浅双态基线截图：`outputs/_polish2/`（player_dark/light_now、report、settings、mini_long/short）。阶段 1 的 `ui_matrix.py` 应把这组视图固化为标准矩阵，之后每次主题/布局改动生成对照。
