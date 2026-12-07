# attic —— 根目录归档区

根目录曾经堆了 60 多个 `_diag_*` / `_audit_*` / `_add_smoke*` 之类的一次性脚本，
加上测试跑出来的日志与截图。它们都不参与运行，也不进 PyInstaller 的打包集合
（`build_exe.py` 的 `SRC` 是显式写死的 `lyrics_overlay.py`），但会让每次翻根目录
都要先扒开一层噪声。

按「留档不删除」的原则集中到这里，需要复跑旧诊断时把文件挪回根目录即可
（这些脚本基本都写死了 `BASE = os.path.dirname(os.path.abspath(__file__))`，
换目录会算错仓库路径）。

| 目录 | 内容 |
| --- | --- |
| `diag/` | `_diag_*.py`：某一次问题的现场探针（卡顿、字幕对齐、更新链路…） |
| `audit/` | `_audit_*.py` 与审计日志、`_audit/`、`_audit_before/` 快照 |
| `logs/` | `_smoke_*.log`、`_selftest_*.log`、`_test_*_final.log`、`_release_*.log` |
| `preview/` | 抓图产物：`_final_ui_preview/`、`_playlist_visual/`、`_player_playlist_*.png` |
| `dev/` | 一次性代码生成 / 变异脚本：`_add_smoke*`、`_apply_*`、`_mut*`、`_probe_*` |

**根目录必须留着的**（别顺手挪走）：

- `_cfg_sandbox.py`：所有 `_test_*.py` 与 `smoke_test.py` 都 `import` 它来隔离配置。
- `_test_*.py`：`tests/test_legacy_scripts.py` 会按文件名逐个跑，删了 CI 就红。
- `_gh_push.py` / `_gh_release.py` / `_release_1xx.py` / `_font_sha_updater.py`：
  发版与字体哈希维护的实际入口，仍在用。

新增诊断脚本请直接建在 `tools/dev/` 下，别再往根目录放。
