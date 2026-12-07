# LeiBox 组件在本项目里的使用说明

本项目的界面是 PySide6/Qt，LeiBox（<https://leibox.pantoria.cn>）提供的是
React / Vue / Svelte / Solid / Preact / vanilla 的 DOM 组件包，无法直接挂载
（挂 WebView 或塞一个 Node 运行时都会明显增重，也和商店包的体积、可维护性不合）。
所以这里采取的做法是：**保留同一套视觉语言与运动参数，用 QPainter 原生重画**，
代码集中在 `ui/leibox.py`。

组件目录、参数与源码均取自 LeiBox 站点实时索引
（`/ai/search-index.json` 与 `/ai/components/<slug>.json`），未克隆仓库、
未使用任何 API 密钥。索引里同时列出的其余组件（粒子背景、图集轮播、画廊、
电商、AI 输入框等）以 WebGL / React 场景为主，与本项目界面不匹配，未采用。

## 已移植

| 组件 | slug | 站点分类 | 本项目落点 |
| --- | --- | --- | --- |
| 点阵加载 | `ai-generating` | feedback / dot-matrix | `leibox.DotGridLoader`，手动搜索歌词对话框的「搜索中」等待态 |
| 黑胶唱片书架 | `deadwax-vinyl-shelf` | media / vinyl | `leibox.paint_vinyl_sleeve`，正在播放页舞台封面（无封面时的封套 + 抽出黑胶） |

### ai-generating（点阵加载）

算法取自本站 vanilla 包 `AiImageGenerationEngine` 的计算部分：
20×20 点阵、`cell=18`、`dot=12`、基础缩放 0.333、最大 0.65、作用半径 110、
`intensity = (1 - d / R) ** 1.4 * weight`、两个沿椭圆轨道运动且带呼吸的焦点
（`(90,70,0.7,1.1,…)` 与 `(70,95,-1.2,0.8,…,0.35)`）、`time = ms * 0.0012`。

Qt 侧的差异只有三处，都是适配而不是改设计：
- 焦点坐标原本是 20×20×18 画布的绝对坐标，这里把点挪到控件中心为原点，
  用 `_GRID_CENTER = 180` 补回画布中心；
- 颜色改为从项目正文色派生的两级透明度（暗点 54/255、亮点 205/255），
  深浅两套主题下强度一致，也没有改成主题色热力图；
- 整格按 0.86 缩放，避免最外一圈点被控件边缘切掉半个。

控件只在 `set_active(True)` 时跑 30fps 定时器，隐藏即停，不做后台空转。

### deadwax-vinyl-shelf（黑胶唱片书架）

只移植静态画面语言：纸质封套（纸纤维横纹、斜向受光、书脊暗边、1px 高光描边）
＋ 从封套右侧抽出的黑胶（径向渐变盘体、18 圈音槽、斜向高光、主色低透明度唱片标
＋细环、中心孔）＋ 封套下部的「歌手小写 → 歌名大字 → DESKTOP LYRICS 页脚」排版。

没有搬运 React/GSAP 场景，也没有使用示例封面（示例封面版权归各权利人）。
设计参考：Filatov Design <https://demo.filatov.design/deadwax/>。

比例常量：`SLEEVE_RATIO = 0.60`（封套边长占舞台封面块短边的比例）、
`DISC_RATIO = 0.31`（唱片直径）。舞台封面只画露出封套外的那部分唱片，
和 deadwax 的「抽片到一半」状态一致。

## 参考图

`docs/leibox/` 下的预览图取自站点 `assets/components/<slug>.png`，
仅作设计对照，不参与打包：

- `ai-generating.png`
- `deadwax-vinyl-shelf.png`
- `glass-tab-menu.png`（备选，未采用）


## 第 10 轮：全量移植（16 个组件）

上一版只落了两个组件，用户明确否决了「组件挂不上就不做」的做法：要按
「用得上的都复刻」重做全部页面。本轮的移植面如下 —— 纯绘制在 `ui/leibox.py`，
需要交互/动画/主题的控件在 `ui/leibox_widgets.py`，页面接入在 `lyrics_view.py`
与 `ui/panels/*.py`。

| 组件 | slug | 落点 |
| --- | --- | --- |
| 点阵加载 | `ai-generating` | `leibox.DotGridLoader` → 手动搜索歌词「搜索中」 |
| 黑胶唱片书架 | `deadwax-vinyl-shelf` | `leibox.paint_vinyl_sleeve` → 舞台空封面 |
| 玻璃标签栏 | `glass-tab-menu` | `GlassNavButton` + `paint_nav_pill` → 侧栏导航与滑块 |
| 状态点 | `dot-status` | `DotStatus` → 侧栏顶部「正在播放 · 歌词已同步」 |
| 像素开关 | `pixel-toggle` | `paint_pixel_switch` → 全部设置开关 |
| 星空滑块 | `reasoning-effort-slider` | `StarSlider` → 字号/速度/透明/行距等滑杆 |
| 胶囊下拉 | `blister-dropdown` | `BlisterCombo` → 语言、悬浮条样式、屏保风格等 6 处 |
| 光学玻璃卡 | `optical-glass-cards` | `paint_optical_disc` + `GlassCard(disc=True)` → 报告页 hero |
| 齿孔邮票卡 | `perforated-stamp-cards` | `StampCard` → 报告页四张统计卡 |
| 揉皱纸 | `crumpled-paper` | `CrumpledPaper` → 报告空态 |
| 玻璃文件夹 | `glass-folder` | `GlassFolderFrame` → 歌单导入卡 |
| 流光描边 | `border-beam` | `paint_border_beam` → 播放中主键一圈游走光 |
| 宇宙面板 | `cosmic-panels` | `paint_cosmic` → 舞台背景叠层 |
| 人声柔光 | `voice-glow` | `paint_voice_glow` → 当前歌词行 |
| 实体按压键 | `tactile-push-button` | `TactileButton` → 播放条三键（圆形 + 按压内缩） |
| 玻璃波纹引导 | `glass-ripple-onboarding` | `paint_glass_ripples` → 欢迎窗背景 |

评估后未采用的三个（写下来免得下次重复评估）：`stacked-metadata` 需要
「多张卡片沿 Z 轴叠放」的场景，本项目的信息结构里没有；`album-cover-tunnel`
是多封面纵深隧道，会与舞台单封面的构图冲突；`ink-spread-carousel` 是墨晕轮播，
本项目没有轮播容器。三者都在索引里，随时可以按同样方式补。

### 移植踩过并修掉的坑（都会直接出现在画面上）

- **自绘文字变豆腐块**：`new QFont("Noto Sans SC")` 在没装该字族的机器上
  不会回退，Qt 直接画方框。改成 `_font(widget, px, weight)`：取控件字体，
  再用 `setFamilies([主题字族, 控件字族, Microsoft YaHei UI, Noto Sans SC,
  Segoe UI])` 组成回退链。
- **卡片整块变白**：`make_card` 换成 `GlassCard` 后，卡片自身 `_theme=None`，
  令牌落到 `#ffffff` 兜底。新增 `resolve_theme(widget, own)`：控件无主题时
  沿 `parentWidget()` 向上找宿主主题，GlassCard / StampCard / CrumpledPaper /
  GlassFolderFrame / Switch 全部改用它。
- **rgba 令牌被当实色用**：`border_strong` 是 `rgba(255,255,255,.16)` 这类叠加色，
  解析成 QColor 后 `setAlpha(190)` 会得到一条近白实色 —— 像素开关的轨道因此
  整条糊白。轨道改用 `surface_sunken`（实色凹面令牌）。
- **`CompositionMode_Clear` 打不了孔**：控件 backing store 不透明，清成透明
  会露白底，齿孔露白比齿孔本身更刺眼。齿孔改回填页面底色 + 半透明降对比。
- **流光画成一坨棉花**：`border-beam` 早期 `seg=26`（圆角矩形周长才一百多像素），
  相邻段互相覆盖成实心弧。改成 `seg=5`、`steps=max(72,total/1.5)`、笔宽 ×0.72。
- **齿孔读成虚线**：先画描边再打孔；孔要咬断边线才算「齿孔」，否则是「卡内虚线」。
- **玻璃文件夹探出顶边**：tab 越界会和外层卡片描边叠成豁口。轮廓完全内收，
  左上留一条 9px 内嵌标签做材质暗示。
- **揉皱纸变放射光海报**：折痕三角面的 alpha 到 24 就成了太阳纹，压到 3~10。
- **voice-glow 读成文字高亮块**：矩形 + 线性渐变会被读成「选中文字底色」，
  现在是单层径向椭圆、中心 alpha 20、边缘归零。

### 参数与行为约定

- 滑块动画 220ms（`m_fast`）、选中块 220ms `OutCubic`；所有动画在
  Reduce Motion 下时长归零。
- `DotStatus` 只在 live 时跑 33ms 呼吸定时器，隐藏即停；`DotGridLoader`
  同理只在 `set_active(True)` 时走 30fps。
- `TactileButton` 按压时底面厚度 2px → 0.6px、内容下移 1px；圆钮用顶部圆弧
  当高光，不画直边高光。
- 舞台恒深色：播放条三键显式给深色底与浅色墨，不跟浅色主题翻白。

---

## 第 11 轮：按实拍像素审计图标与动画

两个新工具，结论都来自像素而不是目测：

- `tools/glyph_probe.py`：把 `draw_media_glyph` 的每个字形画到 60×60 方框里，
  量墨迹高度/宽度占方框的比例。**字形在方框里的占比并不相同**（play 0.63、
  pause 0.57、prev/next 0.53、gear 0.73），所以「传 18px 方框」不等于「画 18px
  图标」——播放条三个键原先实际只画出 7×8px 的墨，在 38px 圆钮里只有 19%。
- `tools/ui_audit.py`：整窗一次 `grab()`，按 `widget.mapTo(win)` 裁出控件区域再
  量墨迹包围盒（控件自己是透明底，单独 `grab()` 会被填白底，包围盒恒等于整块）。
  输出每个图标的偏移与四边边距；`inset` 排除描边/流光，`region` 只量图标那块。
- `tools/anim_audit.py`：同一区域隔 260~320ms 抓两帧差分，用「变化像素占比」
  回答「动画到底有没有在跑」。位置类动画（侧栏滑块）改读中间值更可靠。

### 实测问题与修法

| 现象 | 实测 | 修法 |
| --- | --- | --- |
| 播放键字形过小 | 38px 钮上墨迹 7.4×8.2（19%） | 按字形比例反推方框，目标墨高 = 控件 38% |
| 播放键整体偏上 | 偏移 −1.3px | 内容对齐整块 `r`（原来按去掉 2px 厚度的 `face` 居中） |
| 最小化横线偏低 | dy +3.1px（`center.y()+3`） | 与 max/close 对齐到中心 ±0.5px |
| 沉浸按钮图标像「关闭叉」 | 四角箭头在 15px 下糊成 X | 新增矢量 `expand`（四个框角），18px |
| 侧栏两个导航项没有图标 | 墨迹为空 | `report` 柱状图新字形；`settings` 别名到 `gear` |
| 侧栏选中还有主色竖条 | — | 删掉 3px 左标，选中态只留玻璃薄片（用户否决过主色竖条） |
| 点阵加载有方形边界 | 底色点整块均匀铺满 | 按到中心半径淡出 + 180ms 淡入 |
| 星空滑杆从不漂 | 只在悬停时起定时器，且 value=0 时星点整段不画 | 可见即漂移；星点铺满整条轨道（未走部分给暗星） |
| 页面切换是硬切 | `_animate_page` 直接 return | 内容区盖「反向薄纱」140ms 淡出（不用整页透明度：会离屏渲染发虚 + 幽灵） |
| 下拉展开无反馈 | 无动画 | chevron 旋转 180°，150ms OutCubic |
| 歌单导入只有静态骨架 | 3 个 QFrame，不闪 | `SkeletonList`：三行骨架 + 1.35s 扫光 |
| 状态点呼吸读不出 | 1.8% 像素变化 | live 时 alpha 45→250、半径 1.65→3.2 |

### Reduce Motion

新增 `ui.leibox.set_reduce_motion()/reduce_motion()` 全局开关，由
`MainPlayerWindow._apply_theme` 跟随 `ThemeManager.reduce_motion()` 写入。
所有自绘动画（呼吸、星空、流光、点阵、欢迎波纹、下拉 chevron、页面薄纱、骨架扫光）
都读它；**Reduce Motion 下相位固定为 0**，否则定时器停了、任何一次重绘仍会按
当前时间重新算位置，画面照样会跳（实测 RM 下仍有 0.99% 变化）。

### 当前审计结论（`outputs/_anim_audit/m5`）

流光 8.6% 动、侧栏滑块 y 68→172 动、页面薄纱 79% 动、星空滑杆 1.0% 动、
点阵加载 9.2% 动、下拉 chevron 0.9% 动；状态呼吸 1.9%、欢迎波纹 0.4% 属
「面积小/柔和」的微弱动效；Reduce Motion 下星空滑杆 0.00% 静止。

---

## 第 12 轮：交互四态（normal / hover / press / focus / disabled）

用户只说「改交互」，范围确认后三块全做：歌单导入加载态、过渡手感、全应用四态。
新增 `tools/interaction_audit.py`：逐控件模拟五种状态、整窗裁切、两态逐像素差分，
判定阈值 0.2%（低于即判「无反馈」）。

### 五个让审计本身不可信的坑（已写进工具注释）

| 坑 | 现象 | 正解 |
| --- | --- | --- |
| 裸 `QEvent(MouseButtonPress)` | QWidget::event() 强转成 QMouseEvent → 访问违例 0xC0000005 | 构造真 `QMouseEvent` |
| `QTest.mouseRelease` | 真的触发 clicked，点一次「关闭」窗口就没了，后面全员「不可见」 | 释放点放到控件矩形外（`rect().contains()` 自己会拦住） |
| `QAbstractButton.setDown()` | 只改 Qt 的 down 标志，自绘按钮读不到 → 误报「按下无反馈」 | 一律发真鼠标事件 |
| 未激活窗口 | `hasFocus()` 恒 false，所有 focus 态误报「缺」 | `activateWindow()` + `setActiveWindow()` |
| Tab 之外的焦点理由 | 全应用约定「只有键盘进入才画焦点环」，OtherFocusReason 本来就不该有描边 | `setFocus(Qt.TabFocusReason)` |

另有一条**测量边界**要记住：纯 QSS 控件（`#playlistRow` 这类）在离屏合成下
`:hover` 不上色——Qt 只认真实鼠标进入，`WA_UnderMouse`、`HoverEnter`、
repolish 全试过都没用（同一控件 `:pressed` 却能测到 95%）。所以这类控件的
hover 0.00% 是测量限制，不是缺陷，按 QSS 规则核对即可。

### 实测修掉的问题

| 控件 | 修前 | 修后 | 修法 |
| --- | --- | --- | --- |
| 设置·胶囊下拉 | hover 0.00% / focus 0.00% | 92.7% / 13.0% | 铝箔换 `surface_hover`、边线转主色、键盘焦点加环 |
| 设置·像素开关 | hover 0.00%（`lighter(118)` 在近黑轨道上抬不动） | 54.4% | 轨道直接换 `surface_hover` 令牌；悬停钮涨 6%、按下压 10% |
| 播放·上一首 | hover 0.00% | 66.5% | 深底圆钮的 hover 从 106% 提到 118%，另补一圈 1px 亮边 |
| 侧栏·选中项 | hover 0.00% | 5.0% | 选中薄片在悬停时 alpha ×1.16，父级跟着重绘 |
| 侧栏·未选中/选中 | focus 0.00% | 9.0% | 新增键盘焦点环，对齐选中块而不是整块按钮 |
| 侧栏·禁用 | disabled 0.00% | 5.4% | 文字压到 alpha 110 |
| 设置·开关/下拉禁用 | disabled 0.00% | 84.7% / 94.1% | 整块 `setOpacity(0.45)`，像素格里单改某个令牌读不出来 |
| 屏保/沉浸/导入等 QSS 按钮 | press == hover（按下去毫无变化） | press 10.0% / 9.4% / 85.6% | 补 `:pressed`（`surface_sunken` / `accent_pressed`）+ `:disabled` |
| 显示模式分段 | 灰滑块（用户已否决的 SEGMENT 灰块） | 主色薄染抬起块 | 先铺 `surface_raised` 再叠 accent alpha 74 + 同色发丝边 |

### 加载态与过渡

- 骨架淡入 160ms（原来是硬 show，一眼看过去像「列表没了」）；
- 取消键 130ms 淡入（原来直接冒出来，布局还跳一下）；
- 骨架 → 列表：行依次落位（每行错 18ms，最多 14 行）；
- 失败：错误条 140ms 淡入，并把焦点送回输入框（改链接或直接回车重试）；
- 禁用按钮不再跟鼠标提亮（`GlassButton.enterEvent` 加 `isEnabled()` 判断），
  否则「加载中变灰的导入按钮」还会跟着亮，读起来像其实能点。

### 门禁教训

`smoke_test.py` 的「选中滑块必须比卡片亮 20」和 `_test_app_framework.py` 的
「选中文字 ≥4.5:1」是真门禁，不是历史包袱：纯主色薄片（alpha 34）比卡片还暗，
两道都会挂。最终走「抬起面 + 主色薄染 + 满亮文字」，视觉上仍是主色系，数字也过。

### 当前审计结论（`outputs/_interaction_audit/i11`）

鼠标悬停/按下/焦点/禁用四态全部有可测反馈（歌单行为前述 QSS 测量限制）；
动画基线 `_anim_audit/m6` 与 `m5` 一致，视觉基线 `_ui_snapshot/s60`。

## 第 13 轮：视觉巡检（「确保没有看着不顺眼的地方」）

逐张过 `_ui_snapshot/s60` 的 10 个页面，按「一眼看着别扭」定位、量出数字再改，
不靠感觉：

| 现象 | 根因 | 修法 |
| --- | --- | --- |
| 歌单导入卡顶部一条 132×9 无字灰横条 | `GlassFolderFrame` 的装饰 tab，浅色下被读成进度条残影 | 删掉 tab，改顶沿 1px 内高光（白/黑 alpha 16） |
| 浅色下 combo 右侧两块灰方补丁 | `BlisterCombo` 的「药槽」alpha 14 压在近白铝箔上 | 药槽整块去掉：胶囊本身已经够清楚 |
| 同一设置页两处分段选中样式不一致 | 深浅模式走 `SEG_GLASS`（薄染），显示模式走 `Segmented`（抬起块） | 统一成「抬起面 + 主色薄染 + 同色发丝边 + 满亮文字」 |
| 浅色设置页两处分段「选中不够明显」 | 上面那套薄染在浅色轨道上差值只有 3% | 发丝边 accent 100→150，选中文字改 `palette["text"]` |
| 欢迎窗 1/2/3 序号几乎看不见 | `accent_soft` 底 + `accent` 字，同色系互压 | 主色实底 + `on_accent` 反白数字 |
| 搜索等待态点阵偏左上、像没对齐 | `_GRID_CENTER` 二次减了画布中心，两团焦点被压到左上象限（实测偏 17×35px） | 焦点按控件中心算；点阵中心改用 `(n-1)/2`，偶数格才对称 |
| 歌单页右上孤零零一个「3」 | 计数被排在「上一首/下一首」之后、贴边 | 移到标题旁，文案改「共 3 首」 |
| 播放条 54px 小封面里一个「弯折铁丝」 | `note` 图标是细符干 + 向上折的一横 + 偏小的符头 | 改成实心符头 + 右侧符干 + 向下弯的符尾 |

**结论：没有改的三项**

- 报告空态「偏上」是误判：量出内容块中心 y≈607、卡片中心 y≈602，本来就在中间；
- 舞台强调色与歌词不一致：已统一，主播放键改跟歌词强调色，并做 `_stage_accent()`
  提亮（深色封面上取到的近黑强调色会把按键变成黑块）；
- 快照里的 `*_message.png` 是 `ui_snapshot.py` 自己 new 的裸 `QMessageBox`，
  产品内那份带 overlay QSS，属工具失真，不动代码。

验收：ruff clean、pytest **193 passed**（`_test_i18n.py` 因新增「共 N 首」缺 en/ja
译文失败过一次，已补）；`ui_audit a10` 与 `a9` 一致；`anim_audit m7`
（点阵 20.21%，焦点扫过中心后变化量自然变大，其余不变）；
`interaction_audit i13` 与 `i11` 逐行一致（`i12` 那次是窗口没激活的假失败）。

## 第 14 轮：悬浮歌词条的控制键与进度条

用户反馈「（悬浮歌词条上的）按钮和滑块，没有新版本播放器做得好」。

- 六个控制键原来是「一个大字形排在胶囊里」，没有任何键面、没有 hover、
  按下也不动 —— 看着像贴纸。改成：每格一枚浅色键面（静默白 13），指针压上
  浮到白 44、按下 66；主播放键是主色实心圆（上下两层做 2px 厚度，按下压到
  0.6px 并压暗 122），播放中加一圈同色冷光。
- 图标框从「整格 34×36」收到「键面 ×1.34」：字形不再顶着胶囊边。
- 进度条：轨道加内上缘暗线（读成凹槽而不是贴纸），已播段上缘加一道白 52
  提亮；指针悬停时轨道 1.45×、滑珠 1.62×，和播放器刻度带同一个「可以针对」
  的信号。滑珠中心改成取轨道中心（悬停加粗时原来会低半档）。
- 几何完全没动（cell 34×36、胶囊 212×36），`smoke_test` 的命中/避让/深色
  胶囊断言全部照旧通过。

验收：ruff clean、pytest 193 passed；重新打包并重启（PID 45956）。

## 第 15 轮：整个系统 UI 的按钮与滑块拉齐到舞台级

用户澄清：「我说的是整个系统 UI 的滑块还有按钮，不如那个播放器。」——舞台
那套实体键/滑杆是好的，要推广到全应用，而不是只修悬浮条。

**按钮（`ui_glass.GlassButton`）**

- 「实体」的唯一证据是侧壁厚度。原来固定 2px，在白卡上几乎不可见；改为
  `min(3.0, 高度 × 0.11)`（小键自动收薄），按下压到 0.6px，面顺势往下长，
  文字跟着下沉 —— 不再是「色块换个透明度」。
- 用 `QPainterPath` 相减只压暗面之外那条带子，圆角跟着走，四角不会露出直角。
- 上缘受光只留上半圈（整圈白描边在浅色键帽上等于没有，还会读成描框）。
- 浅色 `GLASS` 从「12% 黑铺在白卡上」改成白色键帽 + 上亮下暗的胶囊渐变 +
  上缘浅、下缘深的发丝边。v3 当初删渐变的理由是「深色底上像塑料胶囊」，
  那条只对深色成立；深色继续走薄材质，渐变压到 3% 以内。
- `ACCENT` 侧壁用更深的 58/86（黑 alpha），主键落地感明显。

**滑块（`ui.leibox_widgets.StarSlider`）**

- 轨道 4px → 6px，并且必须比它所在的面更深才叫槽：浅色主题的
  `surface_sunken`(#F3F3F3) 比白卡还亮，照它画等于没画，浅色单独压到
  `white→black 12%`。槽内上缘收暗、下缘接光，读成一道刻进去的槽。
- 已走段改竖向三段渐变（亮顶 + 主色 + 压暗底）+ 顶部 1px 白高光，
  是「嵌在槽里的实体条」，不是一根平色条。
- 圆钮补三层厚度：贴地投影 → 侧壁 → 抬起来的面（白→微灰渐变），加一段
  上缘亮弧和贴着边缘的主色细环（环是身份，不是轮廓）。原来只有白圆 + 描边。
- 深色下钮面不能再套 `surface_raised`（#1D1D22 落在近黑槽里等于消失），
  两种主题都走「亮键帽」。

**开关（`paint_pixel_switch`）**

- 钮在贴地投影之上再压一层同形暗边 + 1px 描边 + 顶部白线，开关和键、
  滑杆变成同一套体积语言。

**随之变化的度量**

- `interaction_audit i14`：屏保键 press 10.00% → 30.08%、舞台沉浸键
  9.43% → 26.87%、导入按钮 85.57% → 90.26%（侧壁塌陷本来就是按下态的主要
  信号）；滑杆 hover 2.16% → 3.71%、press 2.68% → 4.23%。
- `anim_audit m8`：星空滑杆 0.85% → 2.56%（轨道变粗，星点可见面积变大），
  其余在噪声内。
- `ui_audit a11`：仅标题栏 屏保/迷你 与舞台沉浸键的文字墨迹上移 1.3px
  —— 3px 侧壁让「面」变矮，文字居中在面上是实体键的正确行为，重新记基线。

验收：ruff clean、pytest 193 passed；`ui_audit a11`、`anim_audit m8`、
`interaction_audit i14`；视觉基线 `_ui_snapshot/s67`；重新打包并重启（PID 2684）。

### 第 15 轮补丁：真机 1:1 复核（离屏快照看不出的问题）

离屏快照按 2160 宽渲染，缩放掩盖了小尺寸问题。上真机用 `PrintWindow`
逐帧抓 1:1 像素后改成三处：

- **滑钮是空心圈**。16px 的钮 + 1px 描边 + 贴着边缘的 1.2px 主色环，在真实
  像素上叠成一圈灰绿色描边、中心只剩一点白 —— 读起来像「画了个圈」。改为
  19px 键帽、去掉内环、主色身份改为键帽下缘 10% 的薄染；描边换成上浅下深的
  渐变（同按钮），配贴地投影。
- **滑钮在深色主题下消失**：`surface_raised` 在 ink 主题是 #1D1D22，压在近黑
  的槽里等于没有钮；两种主题统一走亮键帽（深色用白 238→196 的薄白玻璃）。
- 槽色复核：浅色 `surface_sunken`(#F3F3F3) 比白卡还亮，照它画等于没画，浅色
  单独压到 12% 黑 —— 这条在真机上验证有效，未走段现在读得出是凹槽。

**一处度量要说明**：`anim_audit m9/m10` 的「页面-切换纱 0.00%」是测量时序问题，
不是旋转门坏了。该项靠「切换后立刻抓帧、70ms 后再抓帧」的像素差判定；现在页面
替换在第一帧之前就完成了，两帧都是新页面，差值归零。独立探针实测 `_veil`
可见、level 0.13 → 0、`_page_fade_ms` = 140ms，功能正常（同一探针在
设置→报告 的切换上仍读到 79% 差值）。工具本身沿用旧基线，未改判定逻辑。

验收：ruff clean、pytest 193 passed；`ui_audit a12`＝`a11`；`interaction_audit
i15`（滑杆 hover 3.76%、press 4.26%）；视觉基线 `_ui_snapshot/s68`；重新打包
84.4MB 并重启（PID 46004）。真机图：`outputs/_live_slider_hi.png`、
`outputs/_cmp_knob_real.png`。
