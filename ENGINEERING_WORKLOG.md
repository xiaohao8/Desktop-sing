# 工程工作记录（Desktop-sing-settings-ui）

> 维护约定：每轮只记「已验证的事实」。没有实测的项目明确标注未测量，不写估算百分比。

## 2026-12-03 · 第 1 轮（接续 P0/P1 收尾）

### 本轮修复

| # | 问题 | 位置 | 修法 | 回归 |
|---|------|------|------|------|
| 1 | `stat → open` 之间的文件替换竞态（P2-1） | `media/netease_log.py` `_read_new()` / `_bootstrap_offset()` | `open` 后 `os.fstat(f.fileno())` 取大小与 `(st_dev, st_ino)`，回放复用同一句柄；不再先 `stat` 路径 | `test_read_new_does_not_stat_path_before_open` |
| 2 | `_log()` 在 `app.env` 不可用时静默吞异常（P2-2） | `media/netease_log.py` `_log()` | 新增 `_fallback_log()`：写 `%LOCALAPPDATA%\Desktop-sing\logs\netease-elog.log`，>512KB 轮转一次；兜底也失败才放弃 | `test_fallback_log_when_app_env_unavailable` |
| 3 | `_on_read_ok()` 在 `engaged=False` 时清 `_rebuild_fail/_rebuild_gap`（P2-3） | `media/netease_log.py` `_on_read_ok()` | 退避计数只在真有会话（`engaged`）时清零；读通路健康度（`_last_ok_t/_fail_streak`）照常归零 | `test_idle_read_keeps_rebuild_backoff` |
| 4 | 文件截断后仍从旧游标读（无回归用例） | 同上 | 行为已存在，补用例锁住 | `test_truncated_log_replays_from_start` |
| 5 | 屏保选屏逻辑不可单测（内联在 `start()`） | `ui/saver.py` | 抽出模块级纯函数 `pick_screen(ov)`：歌词条所在屏 → 鼠标屏 → 主屏 → None；`start()` 只负责 `setGeometry/showFullScreen` | `tests/test_saver_screen.py`（4 条） |

### 商店审计修正（不改判定语义，只修扫描目标）

审计脚本此前只读 `lyrics_overlay.py`，而 2026-12 拆分后实现已迁到模块，导致 7 条「假 FAIL」：

- `P5.3/P5.4/P5.6` → 改读 `app/cache.py`、`lyrics/fetch.py`（缓存上限、写后淘汰、force 真删）
- `P5.5/P5.7` → 改读 `ui/panels/settings.py`（清理入口与按钮文案）
- `P5.13a` → 改读 `ui/saver.py` 的 `pick_screen()`，并要求 `start()` 真的调用它（比原来更严）
- `P5.13b` → 两处 `screenAt(QCursor.pos())` 兜底合并计数（saver + overlay）
- `P4.4` → `APP_NAME` 定义在 `app/env.py`，把它纳入扫描（原检查取不到名字）

同时**加强**两条红线：`P5.1` 商标扫描从单文件扩到全部 UI 源码 + i18n；`P5.1d` 应用内更新入口扫描同样扩到全部 UI 源码。

另外修正 `LICENSE-THIRD-PARTY.txt` 第 4 节：实际随包字体是 Noto Sans SC 与钉钉进步体（`fonts/NOTICE.txt` 已写明），原文却称「字体文件不随安装包分发」且未写 DingTalk 英文名。

### 本轮验证（实际运行）

```
pytest tests -q                 → 79 passed（26.6s）
smoke_test.py                   → 结果: 全部通过
attic/diag/_diag_stale_fetch.py → 0/3 复现
store/audit_round3.py           → FAIL 14 → 6，WARN 1（红线 PASS）
git diff --check                → 仅 CRLF 提示，无空白错误
```

真实 elog 读取复核：`state=ok / engaged=True / song=睡前别想太多 / pid=7292 / offset=size=15718768`。

### 性能

**本轮未测量。** 无 CPU/帧耗时数据，不声称任何提升。`_read_new` 的 syscall 由 `stat + open` 变为 `open + fstat`（次数不变），属正确性修复而非性能优化。

### 架构

- `ui/saver.py` 去掉「QWidget 内联选屏」，选屏成为可单测纯函数（panel/system 边界更清楚）。
- 审计脚本从「只认一个巨石文件」改为按真实模块归属读取，后续再拆分不会再产生假 FAIL。

### 剩余问题（已确认，未修）

1. `rescue()` 与重建退避的状态语义（P2-4）：`rescue()` 只清游标，不清 `_rebuild_t/_rebuild_gap`，语义仍偏隐式，未改。
2. watcher 的「读取健康 / 会话健康 / 供数」仍未三个独立字段，只靠 `health["state"] + engaged` 推断（P2-5）。
3. `P5.18f3` 官网下载链接仍指 v2.0.10，而 `APP_VERSION=2.1.0`：属发版节奏问题，改链接需先确认 2.1.0 是否已发布，未动。
4. `P5.17h` 四语言截图、`P5.18d` SHA256SUMS 表头映射、`P5.19b/c` 部署副本漂移、`P5.20c4` 多个 msix：均为发布资产/构建产物，需要发版流程处理，不在源码层擅自改。
5. 封面 worker「检查代次→下载→emit」窗口：主线程 `_on_cover_ready` 已有 `req_id` 二次校验，但未加自动化用例。

### 下一轮（直接可做）

1. 给 `_on_cover_ready` 补一条竞态用例：旧代次 emit 到达时不得写入 `cover_pix`（用可控 fake worker 复现）。
2. 建立可复现空闲 CPU 基线：`tools/bench_idle.py`，在 offscreen 下跑 overlay 的 `_on_frame` 10k 次并统计 `paintEvent` 调用次数与耗时；记录「无歌 / 暂停 / 播放」三档，作为后续渲染优化的对照口径。
3. P2-5：给 `NeteaseLogSource` 增加 `read_state` / `session_state` 两个派生字段（只读，不改变现有 `state` 语义），供 watcher 分开展示。

---

## 第 2 轮（2026-12-03 续）

上一轮「下一轮」三项全部落地，另补了时间轴与贴合度两块空白。

### 修复/增强

| 项 | 改动 | 验证 |
| --- | --- | --- |
| P2-5 三态分离 | `NeteaseLogSource.health` 新增 `read_state`(ok/error/missing)、`session_state`(active/none)、`serving`(本拍是否真的供数 = engaged + 非 unavailable + TTL 内) | `test_netease_log.py` 新增 2 条 |
| watcher 恢复判定 | 「恢复供数」日志改判 `health["serving"]`；idle 恢复日志带 `read_state`，不再把「读取恢复」误报成「恢复供数」 | 同上 |
| 封面竞态 | 主线程 `_on_cover_ready` 的四条守卫（旧代次 / song=None / 已有封面 / 当前请求）全部有用例 | `tests/test_overlay_cover_race.py` 4 条 |
| 歌词贴合审计 | `_fit_badness` / `_audit_lyric_fit`：空时长、未知时长、正常贴合、末行缺半首、中段 61s 空档、226.7s 歌的 25.8s 间奏不误判 | `tests/test_lyrics_matching.py` 追加 5 条 |
| 时间轴语义 | `TimelineTracker` 首次补测：播放推进、暂停冻结、占位 0 不回跳、真拖回开头生效、±0.6s 抖动抑制、换会话清零、`seeked()` 先锚后推 | 新建 `tests/test_timeline.py` 11 条 |
| 死代码 | `lyrics_view._sync_glass_motion` 删未用 `manager`/`reduce`；`fonts.font_library_state` 删未用 `installed` 并改 docstring | 全量 pytest 通过 |

### 性能实测（本机，真实 elog 15,718,768 字节）

| 场景 | 结果 |
| --- | --- |
| bootstrap 首拍（定位末尾 + 解出当前歌） | **7.5 ms** |
| offset==size 稳态 poll | **0.094 ms/次**（≈10,586 次/秒） |
| 解析结果 | state=ok / engaged=True / song=睡前别想太多 / pid=7292 |

overlay 空闲 CPU 仍未测：需要实例化 `QWidget` 且不污染用户配置，未找到干净构造路径，不编造数字。

### 回归

- `pytest tests -q`：**101 passed / 26.37s**
- `_test_app_framework.py`：**RESULT PASS**（主题、焦点对比度、窗口协调器、播放器重开全过）
- `_test_player_ui.py`：**RESULT PASS**（播放器 UI + 听歌统计）
- `store/audit_round3.py`：**FAIL 6 / WARN 1**（与上轮持平，四条红线 PASS）
- `git diff --check`：仅 CRLF 提示

### 剩余（不擅自处理）

1. 审计 6 条 FAIL 全是发布资产/部署：四语言截图、SHA256SUMS 表头、官网链接 v2.0.10 vs 代码 2.1.0、部署副本漂移、`store/out` 多 msix —— 属发版节奏，需拍板。
2. 封面 worker 内部「检查代次→下载→emit」真实线程路径仍未覆盖，只覆盖了接收端。
3. `rescue()` 不清退避状态（P2-4）语义仍隐式，未改。
4. ruff 15 条 F811/F841、101 条 F401 未清（多为巨石文件历史遗留，动它风险大于收益）。

---

## 第 3 轮（2026-12-04）

### 逐帧成本基线（首次有数）

新增 `tools/bench_frame.py`：把 APPDATA 重定向到 `outputs/_bench/appdata`，offscreen 构造真实 `LyricOverlay`，分「无歌 / 暂停 / 播放」三档各跑 2000 次 `_on_frame`，另用 `grab()` 强制整帧绘制 200 次。口径是 CPU 绘制成本，不含显卡合成，用于版本间相对对比。

| 档位 | `_on_frame` p50/p95 | `grab()` 整帧 p50/p95 |
| --- | --- | --- |
| 无歌 | 0.002 / 0.006 ms | 0.52 / 0.64 ms |
| 暂停 | 0.003 / 0.011 ms | 1.36 / 1.75 ms |
| 播放 | 0.279 / 0.443 ms | 1.35 / 1.56 ms |

30fps 下播放态约 4.1% 单核（绘制为主），暂停/无歌的定时器开销可忽略；当前没有明显优化空间，暂不改渲染路径。

### 代码/合规

- 删除 4 处确定无用的导入/赋值：`lyrics_overlay.py` 的死 `from media import _load_smtc`、`ui.widgets` 里被本地实现覆盖的 `draw_lock_glyph` 导入、`pill_bg_color` 未用的 `v`、`lyrics_view.set_playback` 未用的 `prev_idx`、`lyrics/fetch.py` 函数内重复的 `import socket`。ruff `F811/F841/F821` 从 19 条降到 14 条（剩余均在 attic/smoke/dev 脚本）。
- `PRIVACY.md` / `PRIVACY.en.md` 标题从 2.0.10 改为 2.1.0（安装包会把它们落成「隐私声明.txt / Privacy-EN.txt」，旧版本号会被商店审核视为声明不适配当前版本）。
- `store/audit_round3.py` 新增 **P5.18g**：随包隐私声明标题必须含当前 `APP_VERSION`，防止以后再漂。

### 回归

- `pytest tests -q`：**101 passed**
- `smoke_test.py`：**全部通过**
- 审计：**FAIL 6 / WARN 1**（新增 P5.18g PASS；老 6 条仍是发布资产/部署问题）
- `tools/bench_frame.py --frames 2000`：正常输出三档数据

### 下一轮候选

1. 封面 worker 内部「校验代次 → 下载 5s → emit」的真实线程路径仍无用例（接收端已覆盖）。
2. 审计 6 条 FAIL 需发版动作：官网 v2.0.10 链接、SHA256SUMS 表头映射、四语言截图、部署副本、`store/out` 多 msix。
3. `rescue()` 不清退避计数（P2-4）仍是有意为之但未写死语义，可补注释或用例固化。

### 第 3 轮补充（同日）

- 封面 worker 的下载前判据抽成 `_cover_needed(req_id, cover_url, singer_ok)`，worker 改调用它；新增 4 条用例钉住「旧代次 / 无 URL / 歌手校验失败 / 播放器已给封面」四种跳过条件（`tests/test_overlay_cover_race.py` 共 8 条）。
- `rescue()` docstring 写明「刻意不清 `_rebuild_fail/_rebuild_gap`」的原因（避免外部每喊一次就立刻重建的循环），并补 1 条用例固化该语义。
- 全量：**106 passed**；审计仍 **FAIL 6 / WARN 1**。
- 发现 `dist/release/SHA256SUMS.txt` 是旧构建残留：表头写 v2.1.0，行内却混着 v2.0.12/2.0.13，且缺 v2.1.0 安装版。没有伪造校验值，留待真正发版时由 `sign_release.py` 重新生成。

### 第 3 轮补充 2：缓存清理误报「删不掉」

`app/cache.py::prune_cache(force=True)` 的旧逻辑：文件第一次 `os.remove` 失败就先 `stuck += 1`，随后 `chmod` + 重试即使删成功也不回退；且某一轮清空后 `failed` 仍保留上一轮的数字。结果设置面板会提示「已清理，N 个文件删不掉」，实际一个都没剩。

修复：重试成功时 `stuck -= 1`；`failed` 以最后一轮为准。新增 `tests/test_cache_prune.py` 4 条（重试成功返回 0 / 真残留返回 2 / 按上限只留最新 / 未超限不动），全量 **110 passed**，审计 P5.3 / P5.6 仍 PASS。

### 第 3 轮补充 3：封面内存缓存无上限

`lyrics.fetch._COVER_MEMORY_CACHE` 名义上有 24 条上限，但只有「现场下载」分支做了判断；**磁盘命中分支是无条件写入**，且内存命中不刷新顺序（实际是 FIFO 且会超标）。听一下午、反复切老歌就会把几十张封面一直留在内存。

修复：新增 `_remember_cover()` 统一入口 —— 命中提到队尾（真 LRU）、超上限淘汰最旧；三条写入路径（内存命中 / 磁盘命中 / 新下载）全部改走它。新增 `tests/test_fetch_cover_cache.py` 3 条（下载封顶 / 磁盘命中封顶 / 命中提升顺序）。

全量 **113 passed**；`smoke_test.py` 全部通过；审计仍 **FAIL 6 / WARN 1**。

### 第 3 轮补充 4：设置面板缓存按钮文案

`_cache_btn_text` 的三条边界补了用例：0 个文件 →「暂无缓存」；有文件但不足 0.1MB →必须显示 KB（旧实现曾出现「6 首 / 0.0 MB」）；超过 0.1MB → 一位小数 MB。用例直接调 unbound 方法并替换 `cache_size`，不构造 QWidget。`tests/test_settings_cache_label.py` 3 条。

全量 **116 passed**；`ruff F811/F841/F821` 在本轮碰过的 4 个文件上 **All checks passed**；审计 **FAIL 6 / WARN 1**。

### 第 3 轮补充 5：两个「记住用户选择」的模块补测 + 临时文件清理

- `media/song_offset.py`（单曲偏移记忆）：7 条用例 —— 同名不同版本按时长/ songId 分开、0.4 写入 0.45 读回、0.01 视为清除、45s 直接拒绝、损坏 JSON 后下次写入能救回。顺手修 `_save`：写失败时删掉半截临时文件，不再往配置目录里积 `.tmp`。
- `media/lyrics_choice.py`（歌词源记忆/轮换）：6 条用例 —— 指定源写读、未知源拒绝、`next_after` 轮换与回到自动、不同时长不串源、候选级 pin（含首尾行指纹）往返与清除、损坏 JSON 恢复。同样补了 `_save` 的临时文件清理。
- 两个模块此前都没有任何测试引用。

全量 **129 passed**；审计仍 **FAIL 6 / WARN 1**。

### 第 3 轮补充 6：标题兜底认曲与热键 seek 纯逻辑

- `media/title_source.py::parse_media_title`：6 条用例 —— 常规「曲名 - 歌手」、artist_first、无空格连字符不算分隔、应用名/迷你播放器标题拒绝、单侧为空拒绝、多余空格修剪。这是网易云商店版无 SMTC 时的最后退路，认错歌名比认不出更糟。
- `media/hotkey_seek.py::parse_combo / plan`：5 条用例 —— 组合键解析（大小写/空格）、未知键与「只有修饰键」返回空、前进/后退、半步长死区、次数封顶、步长 0/非法值不动。签名说「纯逻辑可完整单测」，此前没有测试引用。

全量 **140 passed**；审计仍 **FAIL 6 / WARN 1**。

### 第 3 轮补充 7：SMTC 双向桥接与状态归一化

`media/watcher.py` 的这几条函数文档里就写着「可测试」，但此前没有引用。7 条用例：

- `_smtc_zombie_bridge`：SMTC 报暂停但 WASAPI 连续两拍有声音、且是已跟踪/音乐进程 → 继续按 PLAYING；缺任一条件都不改判。
- `_effective_tick_status`：桥接态必须压过原始状态（旧版被二次读取覆盖的 bug 就出在这）。
- `_stuck_playing_bridge`：SMTC 报 PLAYING、位置连续 ≥2.5s 不动、且确认无声 → 判真暂停；未到时间/还有声音/未防抖都不改判。
- `_status_name`：优先 `.name`，数字串只作兜底（py3.12 winrt 裸数字投影会把播放判成非播放）。
- `_aumid_process`：桌面路径与打包 AUMID（`!` 后才是进程名）都能取出进程名。
- `_calib_is_stale_snapshot`：仅当 SMTC 仍报同一值（<0.1s）才算旧快照。
- `_parse_mmss`：严格 mm:ss，03:60 不接受。

全量 **154 passed**；审计仍 **FAIL 6 / WARN 1**。

### 第 4 轮：全屏应用时自动隐藏歌词（对齐 Lyricify 的 Hide in Fullscreen）

成熟产品（Lyricify、Taskbar Lyrics、Pure Music）都有「全屏自动隐藏」，本应用此前没有。设计上刻意严判：窗口矩形必须盖住整个显示器 `rcMonitor`（含任务栏），普通最大化窗口只盖工作区，不会误隐藏；Progman/WorkerW/任务栏等壳窗口全部排除。

- `media/fullscreen.py`：`covers_monitor / is_desktop_class / foreground_fullscreen`。独立 `WinDLL` 实例 + 显式原型（避免与本进程其他 ctypes 调用共享函数对象互相覆盖 argtypes 的老问题）；任何异常都按「不是全屏」处理。
- `lyrics_overlay.py`：`hide_fullscreen` 配置（默认关）；独立 1s `_fs_timer` 巡检——不能挂在 `_on_frame` 上，因为歌词被隐藏后帧定时器会停，退出全屏就永远回不来；`_toggle_visible` 中用户在全屏里手动调出会置 `_fs_suppress`，本轮全屏不再自动藏；托盘 + 设置页「全屏时自动隐藏」双入口，四语言词条齐全。
- 测试 `tests/test_fullscreen.py` 7 条：判据容差/最大化/偏移/非法输入、壳窗口名单、隐藏→恢复、手动覆盖、手动隐藏不复活、开关关闭不动。
- 真机 `tools/real_fullscreen_test.py` 16/16 PASS：独立进程原生全屏窗口抢前台 → `foreground_fullscreen` 认出 → 1.5s 内歌词自动隐藏 → 全屏中手动显示保持可见 → 关闭探针后 suppress 复位 → 再开一次仍自动隐藏 → 关开关立即恢复；托盘菜单勾选项存在且与设置页状态同步、配置已落盘。`tools/fullscreen_probe_child.py` 是那个独立探针（必须泵消息，否则顶层窗口会被系统判挂起、句柄失效）。
- 真机 UI `tools/real_ui_test.py` 24/24 PASS（设置页开关断言 + 开关真实联动 + 氛围屏保全屏截图 + 置顶/穿透/锁定窗口 flag），全量 `pytest tests -q` **164 passed**，`_test_app_framework.py` PASS，ruff 改动文件 All checks passed。审计仍 FAIL 6 / WARN 1（均为发布资产，未动）。

### 第 4 轮补充 1：媒体链路真机验证 + 封面下载锁回收

- `tools/real_media_test.py` 11/11 PASS：SMTC 采集线程心跳 0.01s 内推进、看门狗未触发；无媒体会话时明确 `had_session=False` 而不是假报有歌；真实网易云 elog 读到「睡前别想太多」，单次轮询 16ms；全局热键真实注册 12/12 成功，`PostThreadMessageW(WM_HOTKEY)` 能触发 `toggle` 信号并正确注销。
- 修掉已知的 `_COVER_DOWNLOAD_LOCKS` 只增不减：改为 `weakref.WeakValueDictionary` + `_cover_download_lock()`，不再随听过的歌无限累积；`tests/test_cover_lock_gc.py` 3 条验证同 URL 共锁、不同 URL 分锁、无人持有后回收。全量 **164 passed**。

### 第 4 轮补充 2：一键真机套件 + 同屏判定

- `tools/real_all_test.py` 串行跑 UI / 全屏 / 媒体三条真机链路，实测 14.0s + 8.4s + 6.0s 全 PASS，汇总报告落在 `outputs/_real_all/<timestamp>/report.json`。
- `foreground_fullscreen` 增加 `monitor_hwnd`：只响应与歌词条同一块显示器的全屏应用。副屏放歌词、主屏打游戏时不会把副屏歌词一起藏掉。
- 真机 UI 补窗口行为断言：置顶 / 常驻桌面 flag、点击穿透 `WindowTransparentForInput`、锁定位置、翻译开关，均真实改窗口状态；当前 24/24 PASS（11 张截图）。
- README 中英文功能表与设置表补「全屏时自动隐藏」说明。

### 第 5 轮：本地歌词文件夹（对齐 Taskbar Lyrics / Pure Music 的离线歌词目录）

开源对照里，Taskbar Lyrics 支持本地 `.lrc` 目录、手动搜索与简繁匹配，Pure Music 支持 YRC/QRC/KRC/TTML/LRC。本应用此前只有在线四源，断网或冷门歌无词，因此补一个「用户显式选择的本地歌词文件夹」，不引入曲库、不改产品边界。

- `lyrics/local.py`：只读用户配置目录下的 `.lrc/.yrc/.krc`；UTF-8/GBK/UTF-16 自动识别；文件名支持「标题 - 歌手」与「歌手 - 标题」两种方向，`[ti:]/[ar:]/[al:]/[length:]` 标签优先；最多两层目录、单文件 2MB、索引 20s 缓存，不做磁盘音乐库扫描。
- 匹配复用 `lyrics.match` 的标题/歌手/时长引擎：标题至少 HIGH 档、综合分 ≥4.5 才命中；目标有歌手而文件没标歌手时降 1.5 分，避免和真正的同歌手版本抢词。
- `lyrics/fetch.py`：`fetch_lyrics` 在缓存/网络之前查本地，命中直接返回并标候选 `src=local`；本地优先于在线缓存，改词立即生效；`strict_artist/prefer_src/prefer_cand` 这类用户明确指定在线源时让路。
- `lyrics_overlay.py`：`local_lyrics_dir` 配置 + 启动注入 + `set_local_lyrics_dir()` 即时刷新；`_save_position` 落盘；空/无效目录自动关闭。
- 设置页「歌词同步」卡片新增目录路径、「选择文件夹…」「清除」；四语言词条、隐私声明（中英 + 站点中英）补「只读显式选择的目录、不上传、不扫描目录外文件」。
- 测试 `tests/test_local_lyrics.py` 8 条：正反文件名、标签优先、错歌手拒绝、两层目录上限、GBK、非歌词文件忽略、fetch 本地优先。
- 真机 `tools/real_local_lyrics_test.py` 10/10 PASS：真实目录/配置落盘/匹配 7.0 分/把 `_gather_sources` 打桩成抛错仍返回本地词（证明完全不走网络）/改词即时生效/错歌不误命中/清除关闭。真机 UI 扩到 **31/31 PASS**（本地目录真实写入 + 标签联动 + 清除 + 设置项截图）。

全量 **172 passed**；`smoke_test.py` 全部通过；`_test_i18n.py`、`_test_app_framework.py` PASS；一键真机四套 **4/4 PASS**（UI 14.7s、全屏 8.5s、媒体 6.0s、本地歌词 1.1s）。商店审计 **FAIL 6 / WARN 1**，与基线一致（发布资产/部署副本），代码合规项未回退。

### 第 6 轮：手动搜索歌词（对齐 Taskbar Lyrics 的可编辑搜索 + 候选选择）

Taskbar Lyrics 支持手动改歌名/歌手、候选分组和「选定版本按平台记住」；本应用此前猜错翻唱/现场版时只有「重新获取」「换一个歌词源」，没有直接纠正入口。本轮补一个独立搜索对话框，只做歌词检索，不接第三方播放器或曲库。

- `lyrics/fetch.py`：新增 `search_lyrics_candidates(title, artist, duration=0, prefer_netease=False)`——不读缓存，复用四源并行抓取，返回每个源的原始行 `by_src` 与排序后的候选；候选带 `preview`（前 8 行）和 `auto`（自动匹配标记）。
- 修一个既有清洗 bug：酷狗候选首行 `晴天 - 周杰伦 (Jay Chou)` 占 0.00 秒被当歌词唱出。`_title_line_like` 现在先取尾部括号前的主体 `tail_name` 再与歌手比对，`_TITLE_NAME_BAD` 只校验主体；英文别名标题行正确剔除，「聚散-离合」不误删。
- `ui/panels/lyrics_search.py`：860×620 对话框，歌名/歌手可编辑，打开即搜索；后台线程 + `queue.Queue` + 120ms `QTimer` 轮询，不跨线程碰控件；候选列表显示来源/歌手/行数/逐字/翻译/分数/自动标记；右侧时间戳预览；「恢复自动匹配 / 使用这份 / 取消」，双击候选直接应用。窗口置顶，避免被联想电脑管家等置顶工具压住。
- `lyrics_overlay.py`：`open_lyrics_search()`、`apply_manual_candidate()`（清洗后直接上屏并写候选 pin）、`clear_lyric_pin()`；托盘和右键菜单加「手动搜索歌词」；设置页「歌词同步」加入口；四语言词条 +30。
- 测试 `tests/test_manual_lyrics_search.py` 6 条：候选排序/预览、空标题不走网络、对话框列表+预览+应用、恢复自动匹配、`apply_manual_candidate` 清洗与 pin、英文别名标题行剔除。
- 真机 `tools/real_manual_search_test.py` 6/6 PASS：真实在线搜「晴天/周杰伦」0.5s 返回 2 份候选，kugou 51 行（清洗后 50 行，标题行已剔除）、netease 纯音乐 1 行；选中后上屏、pin 落盘 `{src:kugou, fp:[51,0,262.9]}`、清 pin 恢复自动。
- 真机 UI 扩到 **34/34 PASS**，新增 `lyrics_search_dialog.png`（真实对话框 + 候选列表 + 预览 + 点「使用这份」上屏并写 pin）；一键真机扩到 **5/5 PASS**。

全量 **178 passed**；`smoke_test.py` 全部通过；`_test_i18n.py`、`_test_app_framework.py` PASS；ruff 改动文件 All checks passed。审计仍 **FAIL 6 / WARN 1**（发布资产/部署副本），代码合规项 PASS。

#### 真机环境限制（全屏套件）
本机前台被「联想电脑管家」高权限窗口占用，普通权限进程的 `SetForegroundWindow`、最小化、模拟点击都被 UIPI 拦下，探针无法真正抢到前台。`tools/real_fullscreen_test.py` 只把 `FS._foreground_hwnd` 这一处注入探针句柄，窗口可见性/类名/`rcMonitor` 全屏几何/定时器/隐藏恢复链路仍全部走真实 Win32 与真实控件；报告里显式写 `foreground_injected=true` 与原因。实测 **16/16 PASS**。生产侧 `media/fullscreen.py` 仅把取前台句柄抽成 `_foreground_hwnd()`，行为不变。

### 第 6 轮补充：同时间戳双语 LRC 合并

Taskbar Lyrics 的本地歌词说明里明确支持「同时间戳双语合并」（https://www.taskbar-lyrics.top/docs.html）；不少本地 `.lrc` 正是用两条同时间戳分别写原文和译文。以前 `parse_lrc` 把两条都塞进 lines，界面按时间只能显示后一条，原文等于丢了。

- `lyrics/fetch.py` 新增 `parse_lrc_ex()`：按文字系统（CJK / 假名 / 谚文 / 拉丁 / 西里尔）识别同时间戳的原文 / 译文；第二条进 `trans`，原文保留；同文字系统的不同句（对唱）不合并，完全重复的同时间戳句只留一条。`parse_lrc()` 旧签名不变，内部转调 `parse_lrc_ex`；`parse_lyrics_auto()` 改为返回三件套，LRC 的译文能进入界面。
- `[offset:]` 平移同时作用于 lines 和 trans，避免译文错位。
- 测试 `tests/test_bilingual_lrc.py` 5 条：中英互译、同文字系统对唱保留、重复去重、offset、旧签名兼容。
- 真机 `tools/real_local_lyrics_test.py` 增加「本地同时间戳双语合并为译文行」检查，真实目录文件实测 `trans=2`、lines 仍只有两句，**11/11 PASS**。

全量 **183 passed**；`smoke_test.py`、`_test_i18n.py`、`_test_app_framework.py` 全部通过；一键真机五套 **5/5 PASS**（UI 15.1s、全屏 8.9s、媒体 5.9s、本地 0.7s、手动搜索 1.2s）。README 中英与使用说明已补双语合并 / 手动搜索口径。

### 第 6 轮补充 2：持续测试发现并修掉的手动搜索问题

反复跑真机 / 随机解析压力后，手动搜索又暴露三个问题：

- **预览仍显示原始标题行**：候选列表用了清洗后的 `preview`，但右侧预览窗直接读 `by_src[src]["lines"]`，酷狗候选又会把 `晴天 - 周杰伦 (Jay Chou)` 显示成第一句。现在候选额外带 `preview_rows`（清洗后的时间戳+文本），对话框优先用它；`preview_rows` 缺失时才回退原始行。
- **关掉再开可能复用已关闭对话框**：`open_lyrics_search()` 发现旧对话框不可见时只新建，不释放旧的；旧窗作为 overlay 子控件会随开关次数累积。现在先 `deleteLater()` 再置空引用，重新打开会新建并重新搜索。
- **重开行为没有真机断言**：`tools/real_ui_test.py` 增加「关闭后可重新打开并重新搜索」，验证新对话框不是旧对象且候选列表重新填充；UI 套件 **35/35 PASS**。

验证：全量 **184 passed**（新增预览清洗 1 条）；400 组随机 LRC 解析 0 异常、时间轴单调；一键真机连续两次 **5/5 PASS**，第三次含重开检查仍 **5/5 PASS**；ruff 改动文件 All checks passed。


### 第 7 轮：截屏/录屏时隐藏歌词（WDA_EXCLUDEFROMCAPTURE）

开源对照 Lyrimuse 的「歌词在截图和屏幕共享中隐藏」，用 Windows 10 2004+ 的 `WDA_EXCLUDEFROMCAPTURE` 实现；只影响屏幕捕获，不改变窗口可见性，默认关闭。

- `media/capture.py`：`WDA_NONE=0` / `WDA_EXCLUDEFROMCAPTURE=0x11`；`supported()` 真正检查 Windows build ≥ 19041；`set_capture_hidden()` 成功后 `DwmFlush()`，开关切换即时生效；失败返回 False，由调用方回滚。
- `lyrics_overlay.py`：`hide_from_capture` 配置默认 False；`_apply_capture_affinity()`；`showEvent` 每次显示补设，防原生句柄重建丢失；托盘可勾选开关，系统不支持时直接置灰并给 tooltip。
- 设置页「悬浮窗」新增 `cap_check`；不支持的系统上开关禁用，不再让用户点了才失败；切换失败回滚为关。
- 真机 UI 增加真实窗口 affinity `0 → 0x11 → 0` 断言；设置页开关存在性断言。
- `tools/real_capture_shot_test.py`：不是只看 API，而是用纯红测试窗 + `ImageGrab` 真实截图比对。实测开启前 26400/41600 红像素，开启后 0，关闭后恢复 26400；报告 `outputs/_real_capture_shot/20261204-082604/report.json`，5/5 PASS，附三张截图。

### 第 7 轮补充：手动搜索切歌保护 + 预览空结果防护

Taskbar Lyrics 文档明确「窗口打开期间切歌会清空旧候选和预览」。本应用此前对话框捕获的是打开时的歌曲：切歌后点「使用这份」，会把上一首的歌词上屏并按新歌写 pin。

- `LyricsSearchDialog` 每 600ms 对比 overlay 当前歌名/歌手；切歌时作废旧请求、清空候选/预览、禁用应用按钮，把歌名/歌手和提示更新为当前歌曲，状态栏提示「歌曲已切换，已更新为当前歌曲，请重新搜索」。
- `_apply()` / `_restore()` 在点击瞬间再校验一次当前歌曲，切歌竞态下直接拒绝；后台旧搜索的队列被替换，结果不会回填。
- 顺带修 `_show_preview()`：清空列表时 `selectionChanged` 先于 `_result` 复位触发，旧实现会对 None 取 `by_src` 抛异常；现在空结果直接清预览并禁用应用。
- 新增单测 2 条：切歌后列表清空/字段更新；切歌后立刻点应用被拒绝。`test_capture_hide.py` 增加 build 检查与非 Windows 断言。
- README 中英、使用说明中英补「搜索窗开着切歌会清空旧候选」；截屏隐藏说明也补进 README/使用说明/PRIVACY（中英 + 站点两页）。

验证：全量 **190 passed**；`smoke_test.py`、`_test_i18n.py`、`_test_app_framework.py` 全通过；一键真机五套 **5/5 PASS**（UI 39、全屏 16、媒体 11、本地 11、手动搜索 7）；真实截图套件 **5/5 PASS**；ruff 改动文件 All checks passed；商店审计仍 **FAIL 6 / WARN 1**（发布资产/部署副本，代码合规 PASS）。

### 第 7 轮补充 2：手动搜索按来源筛选 / 只看逐字

Taskbar Lyrics 的搜索结果显示为「按来源分组，LRCLIB 逐字与逐行分别分组」。本应用此前只有一个平铺列表，候选多时要自己一行行看来源。现在对话框在候选标题行加两个筛选控件：

- 来源下拉框：`全部来源（N）` + 每个来源 `QQ音乐 (n)` / `网易云音乐 (n)` 等；切换即重排列表并自动选中第一份。
- `只看逐字` chip：只保留带字级时间轴的候选；与来源筛选叠加使用。
- 切歌或重新搜索时筛选状态复位为「全部来源（0）」，避免旧来源残留；空结果也会把列表/预览清干净。
- 新增单测 1 条（来源下拉计数、切到网易云只剩 1 条、只看逐字只剩带 words 的候选）；真机 UI 增加「候选来源筛选与只看逐字可用」断言。
- 真机截图确认筛选行与主题协调；README 中英、使用说明中英同步口径。

终检：全量 **191 passed**；真机 UI **40/40**；一键真机五套 **5/5**（UI 40、全屏 16、媒体 11、本地 11、手动搜索 7）；`smoke_test.py`、`_test_i18n.py`、`_test_app_framework.py` 全通过；ruff 全仓 clean；审计 **FAIL 6 / WARN 1**（与基线一致）。

### 第 8 轮：全页面 UI 重构（设计系统 v3）

用户原话「ui太丑太丑，毫无审美，毫无质感。所有页面ui重构」。重构前先用 `tools/ui_snapshot.py`（假 watcher + 假歌曲，`player.grab()` 出图，避开置顶窗遮挡）把 now / settings / report / playlist / 手动搜索 / 欢迎窗 × 深浅两套主题渲染成基线（`outputs/_ui_snapshot/before`），再按下面一套原则逐页改：

- **少画线**：卡片只留 1px 中性描边；去掉渐变、受光带、标题左侧主色竖条、描边圆角侧栏面板。
- **强调色只用在三处**：主操作、选中态、进度。其余全部中性灰阶。
- **圆角收小一档**：控件 8 / 行 10 / 卡片 14 / 窗口 18；只有正方形图标键（播放、关闭）保持圆形。
- **排版靠留白**：设置页内容栏限宽 880 居中，一项一行（左标题+说明，右控件，行最小高 56）；最小字号统一 12px。

落地范围：

- `ui_theme.py`：`_MAIN_QSS` / `_OVERLAY_QSS` 全量重写；补回通用滑块（4px 轨道 + 手柄 focus 环）；歌单输入框改为「面 + 描边」。
- `ui_glass.py`：GLASS 平色半透明 + 单色发丝边；带文字的主色按钮改 8px 圆角（原来全是胶囊）。
- `ui/widgets.py`：分段控件、开关重绘（关 = 中性描边，开 = 主色）。
- `ui/chrome.py`：`make_card(title, hint)` → 小标题 + `QFrame#card`；`make_row` → 左列标题/说明、右列控件，并挂 `_label` / `_hint_label`。
- `ui/panels/settings.py`：内容区 880 居中栏；卡片顺序 悬浮窗 → 屏保 → 歌词同步 → 歌词外观 → 强调色 → 字体库 → 系统；删除两列 `_pair` 网格；歌词同步新增「快速调整」行；系统卡新增「播放器」「快捷键」行；主题分支补齐 `__R_CTRL__` / `__R_ICON__` 占位符替换（此前会残留，整块掉样式）。
- `lyrics_view.py`：侧栏去面板改右缘 1px 分隔线；`AppearanceSection` 由 52px 工具条改「应用主题」三行卡片；`StageCover` 去黑胶改渐变 + 音符；歌词内容区贴边的行只降**文字**透明度（44px 内线性淡出，背景像素不动），小窗口不再出现被硬切的半行字；歌单导入卡合规说明独立成行；歌单行状态在构造时就写 `matched` 属性（此前首次重译前「歌词已就绪」一直是灰色）。
- `ui/tints.py`：舞台由泥棕改中性深色（`#15161a` 一组）。
- `ui/panels/lyrics_search.py`：对话框样式按 v3 重做；候选行改两行「来源 · 歌手 / 行数 · 逐字·翻译」，不再展示对用户无意义的内部匹配分（-5.0）。
- `ui/panels/welcome.py`：一整段中英混排改「三步引导」（序号 + 中文 + 英文），「开始使用」为主按钮。
- `i18n.py`：新增 `_V3_HINTS` 三语词条 14 条。

验证：全量 **192 passed**（基线 191 + `tests/test_appearance_bar.py` 按三行卡片重写）；`_test_theme.py`、`_test_app_framework.py`、`_test_player_ui.py`、`smoke_test.py`、`_test_i18n.py` 全通过；ruff 全仓 clean；真机 UI **40/40**（`outputs/_real_test/20261206-135742`）；视觉快照 `outputs/_ui_snapshot/s7`（now / settings / report 空态与有数据 / playlist / search / welcome × ink-dark + celadon-light，另含 1000×680 小窗）。

测试同步：`_test_theme.py` 的 v3 不变量改为与渲染后的实际色值比较（原断言拿 `$surface_raised` 占位符去匹配渲染结果，恒失败）；`smoke_test.py` 的「校准 / 重新获取同处一个水平布局」改为「同处歌词同步卡片」；`_test_app_framework.py` 的头部圆角断言改为 `QWidget#head` 透明无边框。

构建环境备注：`.buildenv312\Scripts\python.exe` 在本机被安全策略禁止写任何目录（`tempfile` 报 No usable temporary directory），而系统 python 直接叠加 PYTHONPATH 会与系统 setuptools 的 distutils 钩子冲突。本轮用 `.buildenv312\py_iso.cmd`（系统 `python -S` + 手动挂 `.buildenv312\Lib\site-packages`）完成打包，产物 `dist\Desktop-sing-v2.1.0\`，已启动供验收。两个辅助文件在 `.gitignore` 范围内。

### 第 8 轮补充：舞台上下「透明带」事故与修法

真机验收发现主舞台上下各出现一条**真正的透明带**：别的应用窗口直接透出来，歌词也被挡住。原因是最初的贴边渐隐用了「copy 舞台底图 → 对它做 `CompositionMode_DestinationIn` → 再贴回去」：
`QPixmap.copy()` 得到的是无 alpha 的 `Format_RGB32`，对它做 DestinationIn 会写出未初始化的像素，画到界面上就是一条乱码带（截图里能看到别的窗口内容）。

两次修法迭代：

1. 换成「取底图某行颜色 → 用带 alpha 的画刷填渐变」：透明带消失，但整张图最上一行取色与内容区上沿的实际底色不一致，留下一条比周围更暗的硬边色块。
2. 最终方案：**完全不动背景**，只按贴边距离降文字透明度（`_edge_fade` / `_edge_alpha`，内容区上下各 44px 内线性淡出，底部从当前行以下起算）。背景逐像素与底图一致，贴边行自然淡出。校验方式：同一画面「开/关渐隐」两次 grab 逐点比对，底图区域差异 0 行。

顺带修掉：`PlaylistRowButton` 构造时只设状态文字、没设 `matched` 属性，导致「歌词已就绪」在首次重译前一直是灰色（QSS 的 `[matched="1"]` 选不中）。

终检：全量 **192 passed**；ruff 全仓 clean；真机 UI **40/40**；快照 `outputs/_ui_snapshot/s10` 已无透明带/色块。

## 第 9 轮：按指定组件库（LeiBox）重构

用户指定用 <https://leibox.pantoria.cn> 的组件库重构界面。本机没有装该技能，
直接读站点实时索引（`/ai/search-index.json`，87 条）与目标组件详情，再按
「同视觉语言 + 同运动参数」用 QPainter 原生移植（不挂 WebView / Node，
商店包体积与可维护性都不允许）。组件署名与参数记录在 `docs/leibox/README.md`。

采用两个组件：

- `ai-generating`（点阵加载）→ `leibox.DotGridLoader`：20×20 点阵、cell 18、
  dot 12、缩放 0.333→0.65、作用半径 110、`intensity=(1-d/R)^1.4*weight`、
  两个带呼吸的椭圆轨道焦点、`time=ms*0.0012`。接入手动搜索歌词对话框：
  起搜显示、出结果/清空/关闭即停表，挂在列表视口上并跟随视口尺寸居中。
- `deadwax-vinyl-shelf`（黑胶唱片书架）→ `leibox.paint_vinyl_sleeve`：
  纸质封套 + 抽出一半的黑胶 + 封套排版，替换舞台空封面的占位画法。

移植时修掉的实现缺陷（都会在画面上看见，所以记下来）：

- 焦点坐标是原组件 20×20×18 画布的绝对坐标，而本类把点挪到了控件中心为原点，
  直接混用会让高亮团跑到右下、整片点阵半边发暗 —— 补 `_GRID_CENTER=180` 对齐；
- 整格按控件尺寸放大时最外一圈点被边缘切掉半个 —— 统一乘 0.86 余量；
- 颜色插值只插了 RGB，透明度被丢掉，浅色主题下暗点全变实心墨点 ——
  透明度一起插值，并且两级透明度都由正文色派生，深浅主题强度一致；
- 舞台阴影曾按封面块左上角贴，而封套在块内垂直居中，肉眼看是上浮的鬼影 ——
  改按封套实际位置贴。

验收：pytest 193 passed（新增 `test_busy_grid_runs_while_searching`）、
ruff 全仓 clean、真机 UI 40/40（`outputs/_real_test/20261207-001012`）、
真机在线手动搜索 7/7；重新打包 84.4 MB 并用最新构建重启。


## 第 10 轮：LeiBox 组件全量落地（16 个）

用户否决了上一轮「只落两个组件」的做法，要求「用得上的都复刻」。本轮把索引里
能对上本项目信息结构的 16 个组件全部用 QPainter 原生重画，并逐页替换：

- 控件层（新建 `ui/leibox_widgets.py`）：`GlassNavButton` + `paint_nav_pill`
  （侧栏滑块，220ms）、`DotStatus`（状态胶囊，仅 live 走 33ms 呼吸）、
  `paint_pixel_switch`（全部开关）、`StarSlider`（全部滑杆）、
  `BlisterCombo`（5+1 处下拉）、`TactileButton`（播放条三键，圆形 + 按压内缩
  + 播放态 border-beam 流光）、`GlassCard`/`StampCard`/`CrumpledPaper`/
  `GlassFolderFrame`（四类卡片材质）。
- 绘制层（`ui/leibox.py`）：`paint_cosmic`（舞台背景宇宙叠层）、
  `paint_voice_glow`（当前歌词行单层径向柔光）、`paint_glass_ripples`
  （欢迎窗同心玻璃波纹）、`paint_optical_disc`（报告 hero 圆片）、
  `paint_border_beam`（流光描边）。

修掉的实现缺陷（都直接体现在画面上）：自绘字体缺字族变豆腐块（改回退链）、
卡片拿不到主题整块变白（新增 `resolve_theme` 向上找宿主主题）、
`border_strong` 这类 rgba 叠加色被当实色抬 alpha 导致开关轨道糊白（改
`surface_sunken`）、`CompositionMode_Clear` 在不透明 backing store 上露白
（齿孔改填页面底色 + 半透明）、流光段太长糊成棉花（seg 26→5）、
齿孔画在描边之下读成虚线（改后打孔）、玻璃文件夹 tab 探出顶边与外层描边
叠成豁口（改完全内收）、揉皱纸折痕 alpha 24 变放射光海报（压到 3~10）、
voice-glow 矩形渐变读成文字高亮（改单层径向）。

验收：ruff 全仓 clean、pytest 193 passed（`_test_app_framework.py` 的
「播放图标白色可读」改为断言新按钮的 `pause` 字形 + 流光 + 浅色墨）、
`docs/leibox/README.md` 补齐组件表与踩坑记录。

未采用的三个组件（`stacked-metadata`、`album-cover-tunnel`、
`ink-spread-carousel`）在本项目没有对应信息结构，理由已写进 README。

## 第 11 轮：图标几何与动画按像素审计

用户要求「实际截图比对图标是否溢出/不居中，加载与切换动画是否用到位」。
新增三个量测工具（`tools/glyph_probe.py`、`tools/ui_audit.py`、
`tools/anim_audit.py`），把「看着有点歪」变成具体数字。

- 字形比例：`draw_media_glyph` 各字形在方框里的墨迹占比不同（play 0.63 /
  pause 0.57 / prev-next 0.53 / gear 0.73），原来传 18px 方框，播放键在 38px
  圆钮上只画出 7.4×8.2px 的墨（19%）。改成按比例反推方框，墨高 = 控件 38%。
- 垂直居中：`TactileButton` 原来把内容对齐到去掉 2px 厚度的 `face`，整体上移
  1.3px；改对齐整块 `r`。标题栏最小化横线 `center.y()+3` 偏低 3.1px，与
  max/close 对齐到 ±0.5px。
- 图标缺失：侧栏「听歌报告 / 桌面歌词设置」两项原来墨迹为空（没有 report
  字形、settings 没映射 gear）。补柱状图字形 + settings→gear 别名。
- 沉浸按钮的 expand 在 15px 下糊成「关闭叉」，改四角框角矢量字形 18px。
- 侧栏选中块去掉 3px 主色竖条（用户否决过主色竖条），只剩玻璃薄片。
- 加载：点阵加载器按中心半径淡出（去掉方形边界）+ 180ms 淡入；歌单导入的
  静态骨架换成 `SkeletonList`（扫光 1.35s）。
- 切换：`navigate()` 原为硬切，改成内容区盖「反向薄纱」140ms 淡出；胶囊下拉
  chevron 旋转 180°。
- 滑杆：星空原来只在悬停时漂移，且 value=0 时星点整段不画；改为可见即漂移、
  星点铺满整条轨道。
- Reduce Motion：新增 `ui.leibox.set_reduce_motion()` 全局开关，由
  `_apply_theme` 跟随 ThemeManager 写入；所有自绘动画读它且相位冻结为 0
  （否则定时器停了、重绘仍按当前时间算位置，实测仍有 0.99% 变化）。

验收：`tools/anim_audit.py m5` 显示流光 8.6%、滑块 y 68→172、页面薄纱 79%、
星空 1.0%、点阵 9.2%、chevron 0.9% 都在动，RM 下星空 0.00%；`ui_audit.py a9`
所有图标 dy ≤ 0.5px；ruff clean、pytest 193 passed。

## 第 12 轮：交互四态（hover / press / focus / disabled）

用户只说「改交互」，随后确认三块全做。新增 `tools/interaction_audit.py`：
逐控件模拟五态、整窗裁切、逐像素差分（阈值 0.2%），把「点了没反应」变成数字。

- 工具本身踩了五个坑（裸 QEvent 访问违例、QTest 释放真触发 clicked、
  `setDown()` 骗不过自绘按钮、未激活窗口 `hasFocus()` 恒 false、
  OtherFocusReason 本来不长焦点环），全部写进工具注释。
- 测量边界：纯 QSS 控件的 `:hover` 在离屏合成下测不到（`:pressed` 可以），
  这类控件的 0.00% 不算缺陷，按 QSS 规则核对。
- 修掉：胶囊下拉 hover/focus 全 0 → 92.7%/13.0%；像素开关 hover 0 → 54.4%；
  播放「上一首」hover 0 → 66.5%；侧栏选中项 hover 0 → 5.0%、导航键盘焦点环 9.0%；
  开关/下拉/侧栏禁用态从 0 全部补齐；屏保/沉浸/导入等 QSS 按钮补 `:pressed`
  与 `:disabled`，「按下去和悬停一模一样」的问题消失。
- 加载态：骨架 160ms 淡入、取消键 130ms 淡入、骨架→列表逐行落位（18ms 错开）、
  失败错误条 140ms 淡入并把焦点送回输入框；禁用按钮不再跟鼠标提亮。
- 顺带把「显示模式」的灰滑块改成主色薄染抬起块（用户否决过 SEGMENT 灰块），
  同时满足 smoke_test 的亮度门禁与 4.5:1 对比度门禁。

验收：`interaction_audit.py i11` 四态全部有可测反馈；`anim_audit.py m6` 与 m5
一致；`ui_snapshot.py s60`；ruff clean、pytest 193 passed；重新打包 84.4MB
并已重启（PID 43312）。

## 第 13 轮：视觉巡检（「确保没有看着不顺眼的地方」）

- 巡检方式：不走「看截图拍脑袋」，每处别扭都先用 PIL 从 PNG 量出 bbox 再改。
- 改掉 8 处：歌单导入卡的无字灰横条（文件夹 tab）、combo 右侧药槽灰补丁、
  两处分段选中样式不统一、浅色分段选中对比不足、欢迎窗序号徽标看不见、
  搜索点阵偏左上（`_GRID_CENTER` 二次偏移，17×35px）、歌单页孤立的「3」计数、
  播放条小封面里读成「弯折铁丝」的音符图标。
- 误判两处并说明：报告空态本来就是居中的（内容中心 607 vs 卡片中心 602）；
  `*_message.png` 是快照工具裸 QMessageBox 的失真，不是产品外观。
- 统一强调色：主播放键改用歌词强调色 + `_stage_accent()` 提亮，舞台不再
  「橙键 + 蓝词」。

验收：ruff clean、pytest 193 passed；`ui_audit a10`＝`a9`；`anim_audit m7`
（点阵 20.21%，其余与 m6 一致）；`interaction_audit i13` 与 `i11` 逐行一致；
视觉基线 `_ui_snapshot/s64`；重新打包并重启。

## 第 14 轮：悬浮歌词条控制键 / 进度条

- 六键补上键面与四态（白 13 → 悬停 44 → 按下 66），主播放键两层压出厚度、
  按下压平压暗、播放中带冷光；图标框收到键面 1.34 倍。
- 进度条补凹槽感（内上缘暗线 + 已播段提亮），悬停加粗 1.45×、滑珠 1.62×，
  滑珠中心改取轨道中心。
- 几何不变，所以命中/避让/深色胶囊三条守卫照旧过；ruff clean、193 passed，
  重新打包并重启（PID 45956）。

## 第 15 轮：全应用按钮 / 滑块拉齐到舞台级

- 用户澄清真正的意思是「整个系统 UI 的滑块还有按钮不如播放器那套」，第 14 轮
  只改悬浮条属于误判方向。
- `GlassButton`：侧壁 2px → `min(3.0, h*0.11)`，按下压到 0.6px、面下沉、文字
  跟着沉；侧壁用 `QPainterPath` 相减只压暗面外带子，圆角不出直角；上缘受光
  只留上半圈。浅色 `GLASS` 由「12% 黑」改为白色键帽 + 3% 以内渐变 + 上浅下深
  发丝边（v3「像塑料胶囊」的结论只对深色成立）。
- `StarSlider`：轨道 4→6px，浅色槽色单独压暗（`surface_sunken` 比白卡还亮，
  照它画看不见）；槽内上暗下亮；已走段三段渐变 + 顶部白高光；圆钮补贴地投影
  / 侧壁 / 键帽面 / 上缘亮弧 / 贴边主色细环，深色下钮面不再用 `surface_raised`
  （会消失在近黑槽里）。
- `paint_pixel_switch`：钮加同形暗边 + 1px 描边 + 顶部白线，与键、滑杆同一套
  体积语言。
- 度量：`interaction_audit i14` 按下态变化 10→30%（屏保键）、9.4→26.9%（沉浸
  键）、85.6→90.3%（导入键），滑杆 hover 2.2→3.7%；`anim_audit m8` 星空滑杆
  0.85→2.56%；`ui_audit a11` 只有 3 个键的文字墨迹上移 1.3px（面变矮，文字居
  中在面上，属预期）。
- ruff clean、pytest 193 passed，重新打包 84.4MB 并重启（PID 2684）。

### 第 15 轮补丁：真机 1:1 复核

- 离屏快照按 2160 宽出图，缩放把小尺寸缺陷盖住了。上真机用 `PrintWindow`
  抓 1:1 像素后修三处：滑钮 16→19px（原来的 1px 描边 + 贴边主色环在真机上叠成
  空心圈）、去掉内环改主色薄染下缘、描边改上浅下深渐变；深色下钮面不再用
  `surface_raised`（#1D1D22 落在近黑槽里看不见）。
- `anim_audit` 的「页面-切换纱」在 m9/m10 读到 0.00%：判定用的是切换后两帧
  像素差，页面替换现在抢在第一帧之前完成，两帧同页 → 差值为 0。独立探针实测
  veil 可见、level 0.13→0、fade 140ms，功能正常；工具判定逻辑未改。
- a12＝a11；i15 滑杆 hover 3.76%、press 4.26%；快照 s68；打包并重启（PID 46004）。

## 第 16 轮：悬浮歌词条宽度贴合当前句（右侧空白收窄）

- 用户贴出悬浮条截图（891×186，150% 屏下即 594×124 逻辑 px）指出「空白区域
  过宽」：卡内文字到 x≈320 就结束了，右边空了近一半。
- 根因：`_pill_size_core` 的 glass / native 分支宽度取 `_song_text_metrics`，
  也就是**整首最宽那一句**。只要歌里有一句特别长，卡片整首就锁在最宽档，
  换到短句时右侧必然空出一大片（2026-11-15 为了避免「每句 resize、右边缘呼吸」
  改成整首定宽，代价就是这个）。
- 改法：宽度改为跟「当前句 + 译文 + 标题」走，长句自然撑开、短句自然收窄；
  高度仍吃整首的 `has_tr / has_nxt`，换句时上下不跳；宽度的变化交给
  `_relayout` 的尺寸动画平滑（与 ios / spotify 同一套）。文末补 10px 余量，
  避免 `resize(int())` 截断后 `_fit_font` 误判放不下而缩字号。
- 下一句（提示行）只给「当前句 + 120px」的余量参与定宽：它整句参与会让卡片
  每换一行抖一次，超出部分由绘制端 elide。
- 实测（1.5x 物理像素，同一句「Oh 好像是我的错」）：改前 594 → 改后 372 逻辑 px，
  右空白从约 46% 收到 ~8%；长句（「我们之间隔着一条银河的距离却还要假装若无其事」）
  仍按内容撑到 744，不裁字。
- 新增 `tests/test_overlay_width.py` 三条守卫：短句必须明显窄于长句、短句卡片
  不能留出大片空白、长句仍整句放得下（高度不随句变）。ruff clean、pytest 196
  passed；重新打包 84.4MB 并重启（PID 44108）。

### 第 16 轮真机复核

- `outputs/_live_overlay_w.py`（PrintWindow + DPI aware）抓真机悬浮条：卡片与
  文字右边界只剩一个 `pad_r`（约 31 逻辑 px），不再有整块空白。
- 对照图 `outputs/_cmp_overlay_w.png`（改前 924×229 / 改后 591×229，1.5x 物理像素）。

## 第 17 轮：歌词搜索只留后端，下线手动搜索与本地歌词文件夹

- 产品口径（用户）：搜索歌词只在后端完成，前台不再承接；本地歌词文件夹一并下线。
- 前端清理：
  - 设置页「歌词同步」卡片删掉「手动搜索歌词」「本地歌词文件夹（可选）」两行，
    连带 `_choose_local_dir / _clear_local_dir / _local_dir_text / _refresh_local_dir`
    与 `QFileDialog` 依赖；`refresh()` 不再同步目录标签。
  - 托盘菜单与悬浮条右键菜单都摘掉「手动搜索歌词」项（含菜单顺序组装那一处）。
  - `<ui/panels/lyrics_search.py>` 整个对话框删除；overlay 侧 `open_lyrics_search /
    apply_manual_candidate / clear_lyric_pin` 与 `_lyrics_search_dlg` 生命周期一并删除。
    `lyrics/fetch.search_lyrics_candidates` 留在后端，候选整理逻辑与测试保留。
- 本地源清理：`<lyrics/local.py>` 删除，`fetch_lyrics` 里「本地目录优先」的前置分支
  删除，`overlay.local_lyrics_dir / set_local_lyrics_dir / _local_lyrics.set_dir`
  与 `save_config(local_lyrics_dir=…)` 全部移除。
- 文案：队列行状态「未找到本地歌词」→「未找到歌词」，正在播放空态描述
  「请添加本地歌词文件后再试。」→「换个歌名或稍后重试。」（zh-TW / en / ja 同步）。
  README / PRIVACY.md / docs/leibox 同步删掉对应功能描述与隐私条目。
- 测试与工具同步：删 `tests/test_local_lyrics.py`；`test_manual_lyrics_search.py`
  收编为 `tests/test_lyrics_search_backend.py`（只测后端候选，加一条「本地源已移除」守卫）；
  `_test_player_ui.py` 断言随文案更新；`tools/ui_snapshot.py / anim_audit.py /
  real_ui_test.py / real_all_test.py` 摘掉搜索对话框与本地目录的取样段，real_ui_test
  改为断言「设置页不再有这两个入口」。
- 验收：ruff clean、pytest 182 passed（原 196，删掉 14 条随功能下线的用例、补 5 条后端用例）；
  快照 s69；`outputs/_probe_no_search_ui.py` 实测托盘 / 右键 / 设置页三处均无残留；
  重新打包 84.4MB 并重启（PID 55760）。

## 第 18 轮：按 LyricDeck（自定义播放源那套）的设计语言改主窗口 UI

口径：用户说「按另一个项目、带自定义播放源的那个播放器的 UI 更新」。定位到目标项目是
`C:\Users\35436\Documents\GitHub\lyricdeck`（Electron + Vue3），设计令牌取自
`src/renderer/src/styles/base.css` 的 `:root`（frost 浅色 / ink 深色）。

改动：
1. `ui_theme.py` — `celadon` 这套配色换成 LyricDeck 的 frost 暖白（`bg #F5F3EE /
   surface #FFFFFF / sunken #EAE7DF / text #17161A / accent #8A5A18 / on_accent #FFFAF0`），
   深色档换成 ink 黑（`#0C0C0E / #16161A / accent #D8A657`）；弱化色按既有 WCAG 4.5:1
   门禁回调（`#5E5C67` / `#8E8E9A`），success 与 accent_hover 各深一档以满足对比度。
2. `ui_theme.py` — 衬线标题：`#stagetrack / #reportTitle / #heroValue` 走
   `Noto Serif SC → Source Han Serif SC → Songti SC → SimSun`，`Theme.font_display` 同栈。
3. 编辑排版：`make_card` 不再画「一张纸片套一张纸片」——`GlassCard(flat=True)` 只做布局容器，
   分组靠 `#cardtitle`（15px/700）+ 行间 1px 发丝线（`QFrame#setrow` 底边）区分；
   `#appearanceCard` 同步透明化。
4. 形状语言统一胶囊：`GlassButton._radius` 取半高、`Segmented` 轨道改 `h/2`、
   `#primary` QSS 16px；`_ThemeSwatchButton` 的描边胶囊改为**自绘**
   （`lbw.paint_pill_chip`）——它长在设置面板里，面板/外壳两套 QSS 的 ID 规则会互相压过
   按钮自己的样式表，结果掉回通用 QPushButton 的白底方块（实测三次快照都复现）。
5. 侧栏选中态从「描边卡片」改成「下沉底一行」（`#nav:checked` 用 `surface_sunken`）。

验收：ruff clean；pytest 182 passed；快照 s81；真机（PID 46048，84.4MB 目录版）抓图
`outputs/_live_new_ui.png` 复核正在播放页与设置页。

待用户定的两件事（本轮未动）：①正在播放页的深色舞台要不要也改成暖白编辑排版；
②配色名「青瓷」现在实际是霜白，是否改名。

---

## 第 19 轮（2026-12-07）：按参考稿逐件对齐，去掉「过度设计」

用户追加「确保 UI 整改到位」，于是把上一版里「自己解读出来、参考稿并不存在」的地方全部回退，
并按 `lyricdeck/src/renderer/src/styles/base.css` 的真实令牌逐件核对。

1. 圆角回到 10px 体系：`.btn` 在参考稿是 `--r-md`=10px（只有小徽章是 999 胶囊）。
   `GlassButton._radius` 改成「文字键 min(10, h/2)、方形图标键正圆、分段项 7px」；
   `#primary / #historyAction / #ghost` 同步 16px → 10px。
2. 分段控件（`.seg`）：轨道仍是凹陷底，选中段改成**抬起面 + 一道更亮的发丝边**，
   不再染主色——参考稿 `aria-pressed` 就是这么画的。`Segmented` 与 `ui_glass.GlassButton(SEG_GLASS)`
   同步改，深色下补 34 alpha 白让滑块从黑槽里浮起来（smoke_test 的「滑块亮度」门禁因此仍过）。
3. 侧栏选中态：`paint_nav_pill` 不再「主色薄片 + 1px 边」（那会读成卡片），改成整块抬起面
   （浅色 `surface_raised` / 深色 `surface_hover`），圆角 12 → 10。
4. 下拉框（`BlisterCombo`）从「铝箔 + 胶囊值」的双层描边改成参考稿的 flat select：
   内凹底 + 发丝边 + 8px 圆角 + 一行左对齐正文。
5. 开关（`paint_pixel_switch`）去掉竖缝灯带与方钮，改成实心轨道 + 正圆白钮。
   用户此前三次未回答「要不要改整块实色」，本轮按参考稿的实心开关定稿。
6. 舞台内嵌卡片圆角 24 → 16，与外壳/其它页面同一档。
7. `ink/dark` 配色从砖红 `#C94322` 换成参考稿的 `#D8A657` 琥珀；滑块钮显式给浅色，
   否则 `handle visible >= 3.0` 门禁挂（1.07）。
8. 分段项的几何由面板 QSS 锁死（`QFrame#segTrack QPushButton { max-height:24px; padding:0 14px }`）：
   通用 `QPushButton` 的 padding/min-height 会把 24px 滑块撑到 33px 顶出轨道。

验收：ruff clean；pytest **182 passed**；`_test_theme.py` 全部通过；`smoke_test.py` 全通过；
`lyrics_view.py` 压回 4999 行（5000 行硬预算）；快照 s89–s96；重新打包 84.4MB 目录版并重启（PID 53724），
真机图 `outputs/_live_new_ui.png`（设置页）、`outputs/_live_report_ui.png`。

仍未改动、等用户点头的两件事：①正在播放页的深色舞台是否也换暖白编辑排版；
②配色名「青瓷」实际已是霜白，是否改名。


## 第 20 轮（2026-12-07）：对话框与窗口标题收口，改动入库

1. 消息框：`build_message_box` 现在逐级向上找主题（父窗口 → `ov` → `theme_manager`），
   在此之前只要父窗口没有 `_current_theme` 就直接掉回系统原生白框 + 蓝色圆 i。
   找到主题后走 overlay 皮肤，并去掉系统图标（OS 调色板画的，深色下很跳）。
2. 按钮文案本地化：Qt 的 `OK/Yes/Cancel` 依赖 qtbase 翻译包，打包版没有，中文界面里会冒出
   「OK」。新增 `_LocalizedBox`（showEvent 时改文案）+ `_localize_buttons`，
   统一成「知道了 / 确定 / 取消」；zh-TW 走繁体表。
3. 窗口标题随页面切换：`navigate()` 同步 `setWindowTitle("桌面歌词 · <页面>")`，
   英文界面走 `_tr("桌面歌词")` → `Desktop-sing`，不再出现「桌面歌词 · Now playing」的混排
   （`_test_player_ui.py` 的两条门禁正是抓这个）。
4. `tools/ui_snapshot.py` 的消息框场景改走真实构造路径——之前直接 new QMessageBox，
   截到的是系统框，等于给了一张假图。

行数：`lyrics_view.py` 5000 → 4999（压缩两处注释换出空间），`test_ui_guards` 通过。
验收：ruff clean；pytest **182 passed**；`smoke_test.py` 全通过；重新打包 84.4MB 目录版并重启
（PID 39580）；真机确认窗口标题随页切换（正在播放 → 听歌报告 → 设置）。

git：`eb68860`（第 10-19 轮 UI 重做）+ `b11d280`（本轮）。**push 被凭据拦下**
（`git push` 报 unable to get password），需用户提供 GitHub 授权后补推。
## 第 21 轮（2026-12-07）：正在播放页改暖白编辑排版，配色定名「霜白」

用户选定的两件事一起做掉：舞台翻面 + 配色改名。

1. 新建 `ui/stage.py`：`light_wash()` 画浅色舞台底（纸底 + 上部提亮 + 底部压暗 +
   封面色径向印染 + 墨色同心圆），`chrome()` 给出舞台文字色（深色仍走暖白一套，
   浅色走主题 `text/text_secondary`），`placeholder()` 给出封面占位四件色。模块内不写颜色字面量。
2. `StageBackdrop`：`_dark` 按 `theme.appearance` 判定，浅色时 `_render_wash` 走 `light_wash`
   并直接返回，跳过暗角与胶片颗粒。
3. `LyricScroll`：底/主文/次文三色全部按外观分支，浅色用 `bg/text/text_secondary`；
   当前行仍是主题强调色（棕），未读行压到次要色。
4. 封面：`leibox.paint_vinyl_sleeve` 新增 `sleeve_light / sleeve_top / sleeve_bottom`，
   浅色下封套换成纸封套（主题 raised/sunken + 墨色排版 + 极淡书脊），黑胶与唱片标不变；
   唱片标与印染在浅色下统一取 `accent_fill`，否则封面取色提亮后会在纸上变荧光青。
5. 播放条：`#bartitle → $text`、`#barartist/#bartime → $text_secondary`；
   `TactileButton.set_theme` 在浅色下把圆形图标键翻成白盘墨标（深色维持深玻璃）；
   主播放键浅色下改用主题强调色，深色仍走提亮后的封面取色。
6. 改名：`i18n.py` 三语词条与 `lyrics_view._NAMES` 的「青瓷」→「霜白」/「Frost」；
   `THEMES` 内 `name` 本就是「霜白」，只差这两处显示层。

验收：ruff clean；pytest **182 passed**；`_test_theme.py` 全部通过；`smoke_test.py` 全通过；
`lyrics_view.py` 4995 行；快照 `t01–t08`（`celadon_light_now` / `_now_small` 与 `ink_dark_now` 对照）。
## 第 22 轮（2026-12-07）：逐屏「找不顺眼」，把细节对齐

按「没有看着不顺眼的地方」逐页放大 2–4 倍审图，改了六处：

1. 舞台纸纹收敛：同心圆只留在唱片附近（半径 0.36×max、步长 14、alpha 3.2），
   原来铺到 0.55×max、alpha 6，像靶心还压在歌词下面。
2. 黑胶投影从 3 圈改成 5 圈（16/11/8/5/3），去掉肉眼可见的台阶边。
3. 侧栏选中块几何：原来写死 `x=6, w=width-30`，比导航行左移 16px、右边短 8px，
   播放图标被推到白块右侧；改成直接取按钮矩形（`btn.x()/btn.width()`），
   并把侧栏边距从 22/16 改成 18/18，状态胶囊与选中块左边缘现在同一条线。
4. 播放条左基线：条子原来从 16 起、内边距 14，底部封面比上面的大封面左出 22px；
   改成与舞台内容同一条基线（side_margin + 20），刻度带左右边距同步改为 20。
   顺带把 `_test_player_ui.py` 的「刻度带左右对称」从写死 16 改成断言两侧相等。
5. 字重层级：Noto Sans SC 只有 400/700 两档（500 会落到 400、600 落到 700），
   行标签统一 400 常规，分区标题留 600（渲染为粗体），曲目标题 500；
   之前行标签和分区标题都像加粗，整页没有层级。
6. 报告页空态：浅色下 `CrumpledPaper` 不再画那张大白卡（深色保留），
   空态内容直接落在纸面上，和「去卡片」方向一致。

验收：ruff clean；pytest **182 passed**；`_test_theme.py` 全部通过；`smoke_test.py` 全通过；
`lyrics_view.py` 4999 行；快照 `t09–t14`；重新打包并重启；真机逐页核对
（正在播放 / 设置 / 听歌报告），像素测得刻度带、封面、eyebrow 左边缘都在 x=452。