# -*- coding: utf-8 -*-
"""复盘轮 3：商店政策与提审材料审计（离线自检）

不依赖网络、不依赖显示器：强制把 lyrics_overlay 的 STORE_MODE 置为 True，
然后真实实例化浮层与设置面板，走一遍 refresh()，验证：

  P1 商店模式下设置面板不会因为「控件没创建/被隐藏」而崩
  P2 「关于」文案按运行环境如实描述（不带商店版没有的能力）
  P3 提审材料里引用的资产/文案在仓库里真实存在
  P4 隐私政策如实覆盖程序真正的网络行为与本地写入

用法：.buildenv312\\Scripts\\python.exe store\\audit_round3.py
"""
import glob
import json
import os
import re
import sys
import traceback

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# 汇总段要打印 ✗ / ! 等符号：GBK 控制台下这些字符会抛 UnicodeEncodeError，
# 而它偏偏只在「有失败项」时才走到那几行 —— 最需要看结果的时候反而崩掉。
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except OSError:
        pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

FAILS = []
WARNS = []


def check(tag, ok, detail=""):
    print("  %-3s %s%s" % ("PASS" if ok else "FAIL", tag,
                           ("  — " + detail) if detail else ""))
    if not ok:
        FAILS.append(tag)


def warn(tag, detail=""):
    print("  !!! %s%s" % (tag, ("  — " + detail) if detail else ""))
    WARNS.append(tag)


def head(t):
    print("\n" + "=" * 66)
    print(t)
    print("=" * 66)


# ---------------------------------------------------------------- P1/P2
head("P1/P2 商店模式运行时自检（offscreen，真实实例化）")

import lyrics_overlay as ov  # noqa: E402

ov.STORE_MODE = True          # 强制商店模式，模拟 MSIX 运行环境
print("  已强制 STORE_MODE = True (原始 is_msix_packaged=%s)" % ov.is_msix_packaged())

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)
print("  QApplication OK")

# --- P2: 「关于」文案本身 ---
head("P2 「关于」文案如实性")
about_src = open(os.path.join(ROOT, "lyrics_overlay.py"), encoding="utf-8").read()
i = about_src.index("    def _about(self):")
j = about_src.index("    # ---------------- 氛围屏保 ----------------")
ab = about_src[i:j]
check("P2.1 _about 内按 STORE_MODE 分支", ab.count("STORE_MODE") >= 1)
check("P2.2 商店分支文案不含「进程保活」",
      "开机自启（系统「启动」设置里开关）· 全局快捷键" in ab
      and "开机自启 · 进程保活" in ab,
      "非商店分支保留保活字样")
# 商店分支那一行的字面量（v2.0.5 起为 _tr("...") 单调用形态，兼容旧元组形态）
m = re.search(r'if STORE_MODE:\s*\n\s*abilities = _tr\("(.*?)"\)\n', ab, re.S) \
    or re.search(r'if STORE_MODE:\s*\n\s*abilities = \((.*?)\)\n', ab, re.S)
if m:
    seg = m.group(1)
    check("P2.3 商店分支 abilities 字符串不含「保活」", "保活" not in seg, seg.replace("\n", " ")[:70])
else:
    check("P2.3 商店分支 abilities 可解析", False, "正则未命中")

# --- P1: 真实构建托盘 + 设置面板 ---
head("P1 商店模式下构造托盘与设置面板")
try:
    watcher = ov.MediaWatcher()
    overlay = ov.LyricOverlay(watcher)
    print("  LyricOverlay(watcher) OK")
except Exception:
    check("P1.1 LyricOverlay() 构造无异常", False, traceback.format_exc().splitlines()[-1])
    overlay = None
else:
    check("P1.1 LyricOverlay() 构造无异常", True)

if overlay is not None:
    # 托盘菜单（商店模式隐藏保活项、自启改为跳转）
    try:
        overlay._sync_tray_menu()
        check("P1.2 _sync_tray_menu() 无异常", True)
    except Exception as e:
        check("P1.2 _sync_tray_menu() 无异常", False, "%s: %s" % (type(e).__name__, e))

    # 主面板
    try:
        panel = ov.SettingsPanel(overlay)
        print("  SettingsPanel(overlay) OK")
        check("P1.3 SettingsPanel() 构造无异常", True)
    except Exception:
        check("P1.3 SettingsPanel() 构造无异常", False, traceback.format_exc().splitlines()[-1])
        panel = None
    else:
        try:
            panel.refresh()
            check("P1.4 refresh() 无异常（关键：商店版缺控件也不崩）", True)
        except Exception:
            check("P1.4 refresh() 无异常（关键：商店版缺控件也不崩）", False,
                  traceback.format_exc().splitlines()[-1])

        # 商店模式下不该存在的控件
        check("P1.5 设置面板没有任何应用内更新控件",
              not any(hasattr(panel, name) for name in
                      ("update_url_edit", "update_check_btn", "update_auto_check")))
        # 保活/自启开关：存在但隐藏
        check("P1.9 keep_check 存在且已隐藏",
              hasattr(panel, "keep_check") and panel.keep_check.isHidden())
        check("P1.10 auto_check 存在且已隐藏",
              hasattr(panel, "auto_check") and panel.auto_check.isHidden())

        check("P1.6 主程序不再提供 check_update 入口",
              not hasattr(overlay, "check_update"))

    try:
        ov.spawn_supervisor()
        check("P1.13 spawn_supervisor() 商店版短路（不尝试拉包内 exe）", True)
    except Exception as e:
        check("P1.13 spawn_supervisor() 商店版短路", False, str(e))

    check("P1.14 keepalive 被强制关闭", overlay.keepalive is False,
          "keepalive=%r" % overlay.keepalive)

# ---------------------------------------------------------------- P3
head("P3 提审材料引用完整性")

assets_dir = os.path.join(ROOT, "store", "assets")
mf_tpl = open(os.path.join(ROOT, "store", "AppxManifest.template.xml"), encoding="utf-8").read()
referenced = sorted(set(re.findall(r'Assets\\([A-Za-z0-9._\-]+\.png)', mf_tpl)))
print("  清单引用资产 %d 个" % len(referenced))
missing = [a for a in referenced if not os.path.exists(os.path.join(assets_dir, a))]
check("P3.1 清单引用的每个资产都在 store/assets/ 里", not missing,
      "缺: %s" % missing if missing else "")

all_assets = [f for f in os.listdir(assets_dir) if f.lower().endswith(".png")]
check("P3.2 资产总数 ≥ 90（含多倍率与主题变体）", len(all_assets) >= 90,
      "实际 %d" % len(all_assets) if len(all_assets) >= 90 else
      "实际只有 %d 个：多倍率与主题变体是**生成**出来的，不入库（仓库只跟踪 23 个基础图），"
      "所以在克隆出来的干净仓库里跑审计必然是这个结果 —— "
      "先跑 `python store/make_store_assets.py` 生成 91 个资产再审计" % len(all_assets))

# 商店 listing 图标 300x300 需要单独准备吗？（复用 300x300 的方形基础图）
need_listing = ["StoreLogo.png"]  # 300x300 是商店 listing 图标推荐尺寸
check("P3.3 StoreLogo.png 存在（可作商店 listing 图标）",
      os.path.exists(os.path.join(assets_dir, "StoreLogo.png")))

# 隐私政策
priv = os.path.join(ROOT, "site", "privacy.html")
check("P3.4 site/privacy.html 存在", os.path.exists(priv))
check("P3.5 PRIVACY.md 存在", os.path.exists(os.path.join(ROOT, "PRIVACY.md")))

# 截图：商店至少 1 张。
# 注意要**递归**找 —— store/out/shots/ 是 render_shots.py 的产出目录，
# 只扫顶层的旧写法会把已经生成好的截图漏掉，误报成「没有截图」。
# 商店要求最小 1366×768，所以顺带把尺寸也验了（小图会被直接拒）。
shots = []
for d in ("site/assets", "docs", "screenshots", "store"):
    p = os.path.join(ROOT, d)
    if not os.path.isdir(p):
        continue
    for dp, _, fs in os.walk(p):
        for f in fs:
            if f.lower().endswith((".png", ".jpg", ".jpeg")) and any(
                    k in f.lower() for k in ("shot", "screenshot", "预览", "preview", "效果")):
                shots.append(os.path.join(dp, f))

if shots:
    from PySide6.QtGui import QImage as _QI
    big, small, blank = [], [], []
    for sp_ in shots:
        img = _QI(sp_)
        if img.isNull():
            continue
        # 空白检测：角落背景色相同的采样点占比过高 = 抓成纯底色了。
        # （踩过坑：offscreen 下 grab 有时抓到全透明，落盘是一张纯壁纸，
        #   只看文件大小看不出来 —— 95KB 也可能是纯渐变。）
        bg = img.pixelColor(4, 4)
        nz = tot = 0
        for _y in range(0, img.height(), 8):
            for _x in range(0, img.width(), 8):
                tot += 1
                c = img.pixelColor(_x, _y)
                if abs(c.red() - bg.red()) + abs(c.green() - bg.green()) \
                        + abs(c.blue() - bg.blue()) > 30:
                    nz += 1
        ratio = (nz / float(tot)) if tot else 0.0
        tag = "%dx%d %s(内容 %.0f%%)" % (img.width(), img.height(),
                                        os.path.relpath(sp_, ROOT), ratio * 100)
        if ratio < 0.03:
            blank.append(tag)
        elif img.width() >= 1366 and img.height() >= 768:
            big.append(tag)
        else:
            small.append(tag)
    check("P3.6 找到可用作商店截图的图片", bool(big),
          ("达标(≥1366×768) %d 张：%s" % (len(big), "; ".join(big[:3]))) if big
          else "没有同时满足「尺寸达标 + 内容非空」的图")
    if blank:
        check("P3.6a 截图不是空白（真的画出了内容）", False,
              "疑似空图: %s" % "; ".join(blank))
    else:
        check("P3.6a 截图不是空白（真的画出了内容）", True)
    if small:
        warn("P3.6b 有 %d 张截图尺寸不足 1366×768（商店最小要求）" % len(small),
             "; ".join(small[:3]))
else:
    warn("P3.6 仓库里没找到明显的「截图/预览」图（商店至少需 1 张，建议 1366×768+）",
         "需人工用运行中的程序截图后上传 Partner Center")

# ---------------------------------------------------------------- P4
head("P4 隐私政策与真实行为一致性")

code = open(os.path.join(ROOT, "lyrics_overlay.py"), encoding="utf-8").read()
# APP_NAME / CFG_DIR 等落盘目录常量在 app/env.py（2026-12 拆分后不再在巨石里），
# 这条检查要扫「真实定义处」，否则 APP_NAME 取不到会误判成不一致。
code += open(os.path.join(ROOT, "app", "env.py"), encoding="utf-8").read()
priv_txt = open(priv, encoding="utf-8").read()

# 真实歌词源
for src, label in (("QQ音乐", "QQ音乐"), ("网易云", "网易云音乐"),
                   ("酷狗", "酷狗音乐"), ("lrclib", "LRCLIB"), ("LRCLIB", "LRCLIB")):
    if src in code and label not in priv_txt:
        check("P4.%s 隐私政策提到歌词源 %s" % (label, label), False)
check("P4.1 隐私政策覆盖 QQ音乐/网易云/酷狗/LRCLIB 四源",
      all(k in priv_txt for k in ("QQ音乐", "网易云音乐", "酷狗音乐", "LRCLIB")))

check("P4.2 隐私政策声明程序内不检查更新",
      "程序内没有「检查更新」行为" in priv_txt and "后台请求版本清单" in priv_txt)
check("P4.3 隐私政策仍披露字体分发渠道",
      "GitHub" in priv_txt and "jsDelivr" in priv_txt)

# 本地写入目录
dirs = set(re.findall(r'APPDATA[^"\']*', code)) | set(re.findall(r'APP_NAME[^"\']*', code))
app_name_hits = re.findall(r'APP_NAME\s*=\s*["\']([^"\']+)["\']', code)
print("  APP_NAME = %s" % (app_name_hits or "?"))
# 程序内真实使用的中文名 vs 隐私政策里写的路径名
check("P4.4 隐私政策写的 %APPDATA% 目录名与程序一致",
      all(("%%APPDATA%%\\%s" % n) in priv_txt.replace(" ", "") or n in priv_txt
          for n in app_name_hits) if app_name_hits else False,
      "程序内 APP_NAME=%s；政策里出现 Desktop-sing: %s" % (
          app_name_hits[0] if app_name_hits else "?",
          "%APPDATA%\\Desktop-sing" in priv_txt))

# 不采集合规声明
check("P4.5 隐私政策含「不发往外部服务器」类表述",
      ("不上传到任何服务器" in priv_txt) or ("不上传" in priv_txt))
check("P4.6 隐私政策含 SMTC 系统媒体读取说明（PRIVACY.md）",
      "SMTC" in open(os.path.join(ROOT, "PRIVACY.md"), encoding="utf-8").read(),
      "site/privacy.html 里是否也提 SMTC: %s" % ("SMTC" in priv_txt))

# P4.6a 两份隐私声明必须**同时**披露 SMTC。
# 第 3 轮发现：PRIVACY.md 写清了「通过 SMTC 读取歌曲名/歌手/进度」，
# 但 site/privacy.html（**真正填进商店表单的那个 URL**）只字未提。
# 商店审核只读 URL 那份 → 少披露一项系统读取权限，属实质缺失。
check("P4.6a site/privacy.html 也披露了 SMTC 系统媒体读取", "SMTC" in priv_txt,
      "商店表单填的是这个 URL，只写在 PRIVACY.md 里等于没披露")
check("P4.6b 两份隐私声明对「不读取音乐文件」的表述一致",
      ("不读取你的音乐文件" in priv_txt) and
      ("不读取你的音乐文件" in open(os.path.join(ROOT, "PRIVACY.md"),
                                    encoding="utf-8").read()),
      "用户最关心的边界，两份都要写明")

# P4.7 site/privacy.html 的 HTML 结构必须自洽。
# 商店表单填的就是这个 URL，标签不配平在浏览器里会「吃掉」后面的内容 ——
# 审核员打开看到的是一份残缺的隐私政策，直接按 10.5.1 判缺。
# （本沙箱的 WebEngine 渲染不出内容，所以用标准库 HTMLParser 做结构校验。）
def _html_balanced(path):
    from html.parser import HTMLParser
    VOID = {"br", "img", "meta", "link", "hr", "input", "source"}
    st, err = [], []

    class _P(HTMLParser):
        def handle_starttag(self, t, a):
            if t not in VOID:
                st.append(t)

        def handle_endtag(self, t):
            if not st:
                err.append("多余 </%s>" % t)
            elif st.pop() != t:
                err.append("不匹配 </%s>" % t)
    try:
        _P().feed(open(path, encoding="utf-8").read())
    except Exception as e:
        err.append(str(e))
    return st, err


_priv_path = os.path.join(ROOT, "site", "privacy.html")
_unclosed, _errs = _html_balanced(_priv_path)
check("P4.7 site/privacy.html 的 HTML 标签配平",
      not _unclosed and not _errs,
      ("未闭合 %s / 错误 %s" % (_unclosed[:3], _errs[:3])) if (_unclosed or _errs) else
      "结构自洽，浏览器不会吞掉后续段落")

# ---------------------------------------------------------------- P5
# 政策 10.1.1 / 11.2：界面与文案不得使用他人注册商标、不得暗示与第三方存在关联；
# 政策 10.2.7 / 10.5.1：用户对本地数据有完整控制权（要能看见、能清理）。
head("P5 商标风险与本地数据控制权")

# P5.1 界面里不能出现第三方品牌名（内部 key 与代码标识符不算）
# ⚠️ 只扫 lyrics_overlay.py 是不够的：清单 Description、商品页文案也都会
#    被用户看到（2026-09-19 实测清单里藏着一句「如 QQ音乐 / 网易云音乐 / 酷狗音乐」，
#    正是这条检查没覆盖 build_store.py 才漏掉的）。下面把所有「用户可见载体」都过一遍。
TM_PAT = re.compile(r'(Spotify|iOS|Apple Music|Musixmatch|iTunes)')
ui_src = open(os.path.join(ROOT, "lyrics_overlay.py"), encoding="utf-8").read()


def _read(*rel):
    """读一个一等源码文件（2026-12 起 UI/缓存/屏保已从巨石拆到模块）。"""
    with open(os.path.join(ROOT, *rel), encoding="utf-8") as fh:
        return fh.read()


settings_src = _read("ui", "panels", "settings.py")
saver_src = _read("ui", "saver.py")
cache_src = _read("app", "cache.py")
fetch_src = _read("lyrics", "fetch.py")
# 用户可见文案已经分散到各个面板/i18n：商标红线必须扫全部 UI 源码，
# 只扫 lyrics_overlay.py 会漏掉后来新增的面板文案。
_ui_parts = [ui_src, settings_src, saver_src, _read("i18n.py")]
for _dirpath, _dirnames, _files in os.walk(os.path.join(ROOT, "ui")):
    for _f in _files:
        if _f.endswith(".py"):
            with open(os.path.join(_dirpath, _f), encoding="utf-8") as fh:
                _ui_parts.append(fh.read())
ui_all_src = "\n".join(_ui_parts)
build_src = open(os.path.join(ROOT, "store", "build_store.py"), encoding="utf-8").read()

# 只看用户可见的中文字符串常量（"…" 里含中文的）
zh_strings = [s for s in re.findall(r'"([^"\n]*)"', ui_all_src)
              if re.search(r'[\u4e00-\u9fff]', s)]
tm_hits = [s for s in zh_strings if TM_PAT.search(s)]
check("P5.1 界面文案不含第三方注册商标（Spotify / iOS / …）", not tm_hits,
      "命中: %s" % tm_hits[:4] if tm_hits else "样式名一律用外观特征命名")

# P5.1b 清单 Description 同样不得含注册商标（这段会被写进包元数据、商店可见）
desc_m = re.search(r'^DESCRIPTION = \((.*?)\)\s*\n', build_src, re.S | re.M)
desc_txt = "".join(re.findall(r'"([^"]*)"', desc_m.group(1))) if desc_m else ""
desc_tm = TM_PAT.findall(desc_txt)
check("P5.1b 清单 Description 不含第三方注册商标", not desc_tm,
      "命中: %s" % desc_tm if desc_tm else "已改为只描述 SMTC 兼容性")

# P5.1c 清单 Description 不得点名具体播放器品牌（QQ音乐/网易云/酷狗/汽水…）
PLAYER_BRANDS = ("QQ音乐", "QQ 音乐", "网易云", "酷狗", "汽水音乐", "虾米")
desc_brands = [b for b in PLAYER_BRANDS if b in desc_txt]
check("P5.1c 清单 Description 不点名播放器品牌", not desc_brands,
      "命中: %s" % desc_brands if desc_brands else "")

# P5.1d 应用内不得残留任何更新入口或自动检查定时器。
check("P5.1d 主程序无应用内更新入口 / 自动检查",
      not re.search(r'act_check|check_update\s*\(|update_url_edit|'
                    r'update_auto_check|QTimer\.singleShot\(4000', ui_all_src))

# P5.2 不得暗示与音乐平台存在关联
check("P5.2 「关于」窗口声明与音乐平台无从属关系",
      "无从属或合作关系" in ui_src)

# P5.3 缓存必须有上限（否则无限堆积）
check("P5.3 歌词缓存设了上限常量",
      ("CACHE_MAX_FILES" in cache_src) and ("CACHE_MAX_BYTES" in cache_src),
      "上限=%s" % re.findall(r'CACHE_MAX_(?:FILES|BYTES)\s*=\s*([^\n#]+)', cache_src)[:2])

# P5.4 写入缓存后要淘汰（写入点在 lyrics/fetch.py，不在巨石文件里）
check("P5.4 写入缓存后调用 prune_cache()", "prune_cache()" in fetch_src)

# P5.5 设置面板要给出清理入口（不能只写在隐私政策里）
check("P5.5 设置面板提供「歌词缓存」清理入口",
      ("_cache_btn_text" in settings_src) and ("_on_clear_cache" in settings_src)
      and ("清理缓存" in settings_src))

# P5.6 force 清理必须真的删文件
check("P5.6 prune_cache(force=True) 会删除 .json",
      re.search(r'if force:.*?os\.remove', cache_src, re.S) is not None)

# P5.7 歌词缓存清理入口必须保留在设置面板。
check("P5.7 设置面板保留歌词缓存清理入口",
      "cache_btn" in settings_src and "_on_clear_cache" in settings_src)

# P5.8 站点商品页也不得出现注册商标
site_txt = open(os.path.join(ROOT, "site", "index.html"), encoding="utf-8").read()
site_tm = re.findall(r'(Spotify 声波|iOS 音乐卡片|Spotify|Apple Music)', site_txt)
check("P5.8 官网文案不含第三方注册商标", not site_tm,
      "命中: %s" % site_tm[:4] if site_tm else "")

# P5.9 官网截图资源必须是当前 UI 生成的（防止旧图与新文案对不上）
site_img = os.path.join(ROOT, "site", "assets", "anim-fan.png")
preview_img = os.path.join(ROOT, "preview", "anim_fan_dark.png")
if os.path.exists(site_img) and os.path.exists(preview_img):
    check("P5.9 官网动画截图与最新 preview 一致",
          os.path.getsize(site_img) == os.path.getsize(preview_img),
          "site=%d preview=%d（不一致说明改过 UI 但没重跑 make_assets.py）"
          % (os.path.getsize(site_img), os.path.getsize(preview_img)))
else:
    warn("P5.9 缺少 anim-fan.png / anim_fan_dark.png，无法比对官网截图新鲜度")

# P5.10 认证说明里给审核员的主路径不能是默认关闭的功能
notes = open(os.path.join(ROOT, "store", "build_store.py"), encoding="utf-8").read()
check("P5.10 认证说明用「右键托盘」作打开设置的主路径",
      "右键点击系统托盘图标" in notes,
      "旧版曾让审核员按 Ctrl+Alt+S，而该快捷键默认关闭")

# P5.11 功能数量三处口径必须一致（商品页 / 关于窗口 / 代码真源）
n_style = len(re.findall(r'^\s*"[a-z]+":', re.search(
    r'STYLE_NAMES = \{(.*?)\n\}', ui_src, re.S).group(1), re.M))
n_anim = len(re.findall(r'^\s*"[a-z]+":', re.search(
    r'ANIM_STYLES = \{(.*?)\n\}', ui_src, re.S).group(1), re.M))
n_preset = len(re.findall(r'\(\"', re.search(
    r'POSITION_PRESETS = \((.*?)\n\)', ui_src, re.S).group(1)))
# 屏保风格：只在「菜单构建」那一处按 (key, name) 成对列举，数那个元组。
# 2026-11-14：菜单项被 _tr() 包装后行内 `("` 出现次数翻倍，改为数**去重后的 key**
# （particle / minimal / bars / orbits）。正则的 \(\( 会吃掉首项的 `(`，
# 统计前补回一个，保证首项 key 也被计入。
m_saver = re.search(r'for key, name in \(\(("particle.*?)\)\):\s*\n\s*a = m_saver_style',
                    ui_src, re.S)
n_saver = len(set(re.findall(r'\("([a-z]+)"',
                             "(" + m_saver.group(1)))) if m_saver else -1
print("  代码真源: 样式 %d / 动画 %d / 锚点 %d / 屏保 %d"
      % (n_style, n_anim, n_preset, n_saver))

about_txt = ui_src[ui_src.index('"关于 桌面歌词"'):][:900]
listing_txt = re.search(r'STORE_LISTING_DESCRIPTION = """(.*?)"""', notes, re.S).group(1)

def _claims(txt):
    """抽出文案里「N 种 X」的声明"""
    want = {
        "样式": n_style, "逐字动画": n_anim, "锚点": n_preset, "氛围屏保": n_saver,
    }
    out = {}
    for key, real in want.items():
        m = re.search(r'(\d+)\s*种[^\n·]{0,4}' + key, txt) or \
            re.search(r'(\d+)\s*个' + key, txt)
        if m:
            out[key] = (int(m.group(1)), real)
    return out

for label, txt in (("关于窗口", about_txt), ("商品页描述", listing_txt)):
    claims = _claims(txt)
    bad = {k: v for k, v in claims.items() if v[0] != v[1]}
    check("P5.11 %s 的功能数量与代码一致" % label, not bad,
          "不一致: %s" % bad if bad else "、".join(
              "%s%d" % (k, v[0]) for k, v in sorted(claims.items())))

# P5.12 许可与隐私声明必须随包分发
# Apache-2.0 第 4 条要求向接收者提供 NOTICE；内置字体要求保留许可说明。
# 商店用户只拿到 .msix，看不到 GitHub 仓库 → 文件不进包就是实打实的许可违规。
lp = os.path.join(ROOT, "LICENSE-THIRD-PARTY.txt")
check("P5.12 存在随包许可文件 LICENSE-THIRD-PARTY.txt", os.path.exists(lp))
if os.path.exists(lp):
    lt = open(lp, encoding="utf-8").read()
    check("P5.12a 许可文件含 Apache-2.0 归属声明（Lyricify）",
          "Lyricify-Lyrics-Helper" in lt and "Apache License, Version 2.0" in lt)
    check("P5.12b 许可文件含 Noto/钉钉字体说明",
          "Noto Sans SC" in lt and "DingTalk" in lt)
    check("P5.12c 许可文件含 FluentFlyout 的「未使用源码」声明",
          "FluentFlyout" in lt and "没有使用" in lt)
check("P5.12d 打包脚本把许可文件列入随包清单",
      "LICENSE-THIRD-PARTY.txt" in notes and "BUNDLED_LICENSES" in notes)
# 三条分发渠道都要带许可文件（商店版 / 便携 zip / NSIS 安装包）——
# 用户从哪条渠道拿到程序，就必须在哪条渠道拿到许可声明。
_nsi = open(os.path.join(ROOT, "installer", "installer.nsi"), encoding="utf-8").read()
_pkg = open(os.path.join(ROOT, "pkg_portable.py"), encoding="utf-8").read()
check("P5.12f NSIS 安装包随包许可文件",
      "LICENSE-THIRD-PARTY.txt" in _nsi,
      "安装版用户看不到仓库")
check("P5.12g 便携 zip 随包许可文件",
      "LICENSE-THIRD-PARTY.txt" in _pkg)
# 已打出的包要真的带上（没跑过打包就跳过，不误报）
_BUNDLE = ("LICENSE-THIRD-PARTY.txt", "PRIVACY.md", "使用说明.txt",
           "PRIVACY.en.md", "USAGE.en.txt")
# MSIX 落包把中文「使用说明.txt」改名成 ASCII 的 USAGE-zh.txt（避免 makeappx 百分号编码），
# 故校验包内时用落包名；渠道一致性（P5.12h）仍按各渠道实际文件名检查。
_BUNDLE_MSIX = ("LICENSE-THIRD-PARTY.txt", "PRIVACY.md", "USAGE-zh.txt",
                "PRIVACY.en.md", "USAGE.en.txt")
# 动态取 store/out/ 根目录里最新的 .msix（不递归 dev/），而不是写死版本号——
# 旧版写死 Desktop-sing-1.0.0.0 后，旧包挪到 dev/ 就会让这条检查**静默跳过**，等于没验。
_msisx_files = sorted(glob.glob(os.path.join(ROOT, "store", "out", "*.msix")))
_msix = max(_msisx_files, key=os.path.getmtime) if _msisx_files else None
if _msix:
    import zipfile as _zf
    from urllib.parse import unquote as _unq
    _names = _zf.ZipFile(_msix).namelist()
    _base = {_unq(n).rsplit("/", 1)[-1] for n in _names}
    _miss = [f for f in _BUNDLE_MSIX if f not in _base]
    check("P5.12e 已打包的 MSIX 里含全部随包文档", not _miss,
          "缺: %s（需重新打包）" % _miss if _miss else "共 %d 份：%s"
          % (len(_BUNDLE_MSIX), os.path.basename(_msix)))
else:
    warn("P5.12e store/out/ 里还没有 .msix（先跑 build_store.py）", "")

# P5.12h 三条渠道必须带**同一套**随包文档。
# 早先 MSIX 只带 LICENSE + PRIVACY.md，漏了使用说明 → 商店用户装完找不到任何使用说明，
# 与便携版/安装版不一致。这里改成「一套清单，三处都验」，漏一处立刻 FAIL。
for _chan, _txt in (("build_store.py", notes), ("pkg_portable.py", _pkg),
                    ("installer.nsi", _nsi)):
    _lacking = [f for f in _BUNDLE if f not in _txt]
    check("P5.12h %s 随包全部 %d 份文档" % (_chan, len(_BUNDLE)), not _lacking,
          "缺: %s" % _lacking if _lacking else "")

# P5.12i 英文文档也必须真的存在（渠道清单写了名字但文件不存在 = 静默漏发）
_absent = [f for f in _BUNDLE if not os.path.exists(os.path.join(ROOT, f))]
check("P5.12i 随包清单里的文档在仓库中都存在", not _absent,
      "缺文件: %s" % _absent if _absent else "")

# ---------------------------------------------------------------- P5.13 多显示器
head("P5.13 多显示器 / 高 DPI")
# 悬浮条是「贴着屏幕边」的桌面工具，多显示器是主场景而非边缘场景。
# 第 3 轮实测发现两处写死 primaryScreen() 的 bug：
#   ① _preset_point() 用主屏几何算预设坐标 → 副屏用户点「贴底」窗口跳回主屏；
#   ② AmbientSaver.start() 用主屏中心选屏 → 副屏用户触发屏保，黑的是主屏。
# 两处都已改为「跟随窗口/歌词条所在屏，取不到再退鼠标屏、退主屏」。
# 这条检查锁住这个模式：**定位型 API 不许直接用 primaryScreen 当首选**。
check("P5.13 预设坐标跟随窗口所在屏（不写死主屏）",
      re.search(r'def _preset_point.*?scr = self\.screen\(\)', ui_src, re.S) is not None,
      "旧版 g = QApplication.primaryScreen().availableGeometry()")
check("P5.13a 屏保跟随歌词条所在屏（不写死主屏）",
      re.search(r'def pick_screen\(ov\):.*?ov\.screen\(\)', saver_src, re.S) is not None
      and "pick_screen(self.ov)" in saver_src,
      "旧版用 primaryScreen().geometry().center() 选屏；选屏逻辑已抽成 pick_screen()")
check("P5.13b 取不到窗口屏时有鼠标屏 / 主屏兜底",
      saver_src.count("QApplication.screenAt(QCursor.pos())")
      + ui_src.count("QApplication.screenAt(QCursor.pos())") >= 2,
      "两处（预设坐标 + 屏保）都要有兜底，否则 hide() 状态下会拿到 None")
# 位置往返一致性：套预设后反查必须回到同一个 key，否则「自由位置」判定会失准
check("P5.13c 位置反查仍以同一基准计算（预设与反查共用 _preset_point）",
      ui_src.count("self._preset_point(") >= 2 and
      "def _current_position_key" in ui_src)
# DPI：Qt6 默认已启用高 DPI 缩放，不应再去开 Qt5 时代的废弃开关
_deprecated = [a for a in ("AA_EnableHighDpiScaling", "AA_UseHighDpiPixmaps")
               if a in ui_src]
check("P5.13d 未使用 Qt5 时代的废弃 DPI 开关", not _deprecated,
      "命中: %s（Qt6 里这些已废弃，设置会被告警）" % _deprecated if _deprecated
      else "Qt6 默认启用高 DPI 缩放，无需手动开")

# ---------------------------------------------------------------- P5.14 卸载残留
head("P5.14 卸载残留")
# 卸载不干净是商店审核与用户投诉的双重高发区：
#   ① 自启项留着 → 每次开机弹「找不到文件」；
#   ② %APPDATA% 留着 → 配置/缓存变孤儿，重装后又莫名带着旧设置。
# 第 3 轮实测发现 NSIS 卸载节既没删 Run 键也没碰用户数据目录，已补。
_nsi_txt = open(os.path.join(ROOT, "installer", "installer.nsi"), encoding="utf-8").read()
_un = _nsi_txt.split('Section "Uninstall"')[-1]
check("P5.14 卸载时删除开机自启项（Run 键）",
      re.search(r'DeleteRegValue\s+HKCU\s+"Software\\Microsoft\\Windows\\CurrentVersion\\Run"',
                _un) is not None,
      "留下会在每次开机弹「找不到文件」")
check("P5.14a 卸载时处理用户数据目录（%APPDATA%\\Desktop-sing）",
      "$APPDATA\\${DIR_NAME}" in _un or "$APPDATA\\Desktop-sing" in _un,
      "留下则配置/缓存成孤儿，重装又莫名带旧设置")
check("P5.14b 删用户数据前有明确询问（不静默删）",
      "MB_YESNO" in _un and "IDYES" in _un,
      "默认不问就删会误删用户配置")
check("P5.14c 卸载前先结束进程（否则 $INSTDIR 删不净）",
      "taskkill" in _un)
check("P5.14d 卸载时删快捷方式与开始菜单项",
      "Delete" in _un and "$SMPROGRAMS" in _un)

# ---------------------------------------------------------------- P5.15 中英文档
head("P5.15 中英文档")
# 英文版不是「顺手加一份」——它有两个硬约束：
#   ① **英文版必须存在且与中文版口径一致**（商店是全球分发的，英文用户要能读懂声明）；
#   ② **英文版必须如实说明界面实际支持的语言清单**（当前四语言，未覆盖的回退英文），
#      否则等于夸大或低报语言能力，按政策 10.1.1（准确描述功能与重要限制）是会被判的。
_zh_en = [("README.md", "README.en.md"), ("PRIVACY.md", "PRIVACY.en.md"),
          ("NOTICE.md", "NOTICE.en.md"), ("使用说明.txt", "USAGE.en.txt")]
for _zh, _en in _zh_en:
    check("P5.15 存在英文版 %s（对应 %s）" % (_en, _zh),
          os.path.exists(os.path.join(ROOT, _en)))

_en_readme = os.path.join(ROOT, "README.en.md")
if os.path.exists(_en_readme):
    _ert = open(_en_readme, encoding="utf-8").read()
    check("P5.15a 英文 README 如实说明界面支持的语言",
          "Simplified Chinese" in _ert and "Traditional Chinese" in _ert
          and "Japanese" in _ert and "fall back to English" in _ert,
          "必须列全四语言并说明未覆盖语言回退英文，否则商店按 10.1.1 判「描述不准确」")
    check("P5.15b 英文 README 保留已知限制章节",
          "Known limitations" in _ert)
    check("P5.15c 英文 README 保留许可与致谢章节",
          "Credits and licensing" in _ert)

# P5.15d 英文隐私声明必须同时覆盖本地数据、SMTC 读取、网络请求三块
_en_priv = os.path.join(ROOT, "PRIVACY.en.md")
if os.path.exists(_en_priv):
    _ept = open(_en_priv, encoding="utf-8").read()
    check("P5.15d 英文隐私声明覆盖 SMTC 系统媒体读取", "SMTC" in _ept)
    check("P5.15e 英文隐私声明覆盖本地数据目录",
          "%APPDATA%" in _ept)
    check("P5.15f 英文隐私声明覆盖请求头如实披露",
          "request headers" in _ept.lower(),
          "合规要求，与中文版同源")

# P5.15g 官网英文隐私页 + 中英互链
_site_en = os.path.join(ROOT, "site", "privacy.en.html")
check("P5.15g 存在英文隐私政策页 site/privacy.en.html", os.path.exists(_site_en))
if os.path.exists(_site_en):
    _sp_en = open(_site_en, encoding="utf-8").read()
    _sp_zh = open(os.path.join(ROOT, "site", "privacy.html"), encoding="utf-8").read()
    check("P5.15h 英文隐私页含 SMTC 章节", "SMTC" in _sp_en)
    check("P5.15i 中英隐私页互相链接（语言切换）",
          "privacy.en.html" in _sp_zh and 'href="privacy.html"' in _sp_en,
          "只放一份等于另一语言用户找不到自己的版本")
    check("P5.15j 英文隐私页 lang 属性为 en",
          re.search(r'<html lang="en"', _sp_en) is not None)
    # 结构自洽（与 P4.7 同一套 HTMLParser 校验）
    _u2, _e2 = _html_balanced(_site_en)
    check("P5.15k 英文隐私页 HTML 标签配平", not _u2 and not _e2,
          ("未闭合 %s / 错误 %s" % (_u2[:3], _e2[:3])) if (_u2 or _e2) else "")

# ---------------------------------------------------------------- P5.16 对外文档口径
head("P5.16 对外文档口径（该说的说、不该说的不说）")
# 「面向用户与商店的文档」不等于「开发者文档」。下面这些词属于**不该出现在对外文档**的类别：
#   · 逆向 / 绕过技术措施：3DES、weapi、zlib、具体加密方案
#   · 第三方代理服务点名：ghfast.top / ghproxy.net（脆弱且易被质疑）
#   · 对具体艺人 / 平台版权状况的举例：把「某歌手在某平台无版权」写进对外文档毫无必要
# 注意 NOTICE.md **不在**扫描范围：那里列函数名是 Apache-2.0 归属义务要求的「指明了什么被借用」，
# 属于「该说」；但同样不该出现破解手法描述。
_PUBLIC_DOCS = ["README.md", "README.en.md", "使用说明.txt", "USAGE.en.txt",
                "PRIVACY.md", "PRIVACY.en.md"]
_FORBIDDEN = ("3DES", "weapi", "ghfast.top", "ghproxy.net", "周杰伦",
              "AES-CBC", "RSA 无填充")
_hits = {}
for _f in _PUBLIC_DOCS:
    _p = os.path.join(ROOT, _f)
    if not os.path.exists(_p):
        continue
    _t = open(_p, encoding="utf-8").read()
    _h = [k for k in _FORBIDDEN if k in _t]
    if _h:
        _hits[_f] = _h
check("P5.16 对外文档不含逆向/密评/代理点名等不该公开的内容", not _hits,
      ("命中: %s" % _hits) if _h else "扫描 %d 份对外文档，均干净" % len(_PUBLIC_DOCS))

# 反向：对外文档必须**说到**该说的 —— 已知限制与许可归属不能为了「好看」被删掉
for _f, _need in (("README.md", ("已知限制", "致谢与许可")),
                  ("README.en.md", ("Known limitations", "Credits and licensing"))):
    _p = os.path.join(ROOT, _f)
    if os.path.exists(_p):
        _t = open(_p, encoding="utf-8").read()
        _lack = [s for s in _need if s not in _t]
        check("P5.16a %s 保留「已知限制」与「许可归属」" % _f, not _lack,
              "缺: %s" % _lack if _lack else "")

# P5.16b 中英 README 的**功能数量口径**必须一致（英文版少写/多写数字同样是描述不准确）。
# 用「精确短语」而不是宽泛正则：短语是文档里真实存在的固定说法，改了就会立刻发现，
# 且把数字与**代码真源**（上面的 n_style / n_anim / n_preset / n_saver）绑在一起，
# 改功能数量而忘了改文案时这里会亮。
if os.path.exists(_en_readme):
    _ert2 = open(_en_readme, encoding="utf-8").read()
    _zht = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
    for _key, _n, _zh_need, _en_need in (
            ("悬浮样式", n_style, "5 种悬浮样式", "5 overlay styles"),
            ("逐字动画", n_anim, "9 种逐字动画", "9 word-by-word animations"),
            ("位置锚点", n_preset, "7 个锚点", "7 anchors"),
            ("氛围屏保", n_saver, "4 种氛围屏保", "4 styles")):
        _ok_zh = _zh_need in _zht
        _ok_en = _en_need in _ert2
        # 短语里的数字必须与代码真源一致（防止「文档写 5、代码有 6」）
        _num_ok = ("%d" % _n) in _zh_need
        check("P5.16b 中英 README 都声明「%d 种%s」" % (_n, _key),
              _ok_zh and _ok_en and _num_ok,
              ("中文%s 英文%s 与代码一致%s"
               % ("有" if _ok_zh else "**缺**", "有" if _ok_en else "**缺**",
                  "" if _num_ok else " **数字与代码不符**")) if not (_ok_zh and _ok_en and _num_ok)
              else "")

# P5.16c 界面语言必须如实声明（政策 10.7）
# v2.0.5 起界面四语言（简体中文 / 繁體中文 / English / 日本語）。两处都要对：
#   ① 清单 Resources 声明与 build_store.py 的 SUPPORTED_LANGS **完全一致**
#     （声明了就要有对应语言 UI；多声明/少声明都会误导商店与用户）；
#   ② 商品页描述写明「界面语言：…（设置内可切换，默认跟随系统）」。
_src_bs = open(os.path.join(ROOT, "store", "build_store.py"), encoding="utf-8").read()
_tpl = open(os.path.join(ROOT, "store", "AppxManifest.template.xml"),
            encoding="utf-8").read()
_langs = re.findall(r'<Resource\s+Language="([^"]+)"', _tpl)
_m_sup = re.search(r'SUPPORTED_LANGS\s*=\s*\(([^)]*)\)', _src_bs)
_sup_langs = [x.strip().strip('"\'') for x in _m_sup.group(1).split(",") if x.strip()] \
    if _m_sup else []
check("P5.16c 清单 Resources 与 SUPPORTED_LANGS 一致（v2.0.5 四语言）",
      sorted(_langs) == sorted(_sup_langs) and bool(_langs),
      "清单: %s / 常量: %s" % (_langs or "无", _sup_langs or "无"))
check("P5.16c 商品页描述写明界面语言与切换入口",
      ("界面语言" in _src_bs and "默认跟随系统" in _src_bs),
      "不写＝用户按描述预期一个不存在的界面语言")

# ---------------------------------------------------------------- P5.17 商店截图素材
head("P5.17 商店截图素材（生成器 + 产物）")


def _img_detail_hits(img, step=3, gap=4, thresh=25):
    """粗略统计「高频边缘」像素数，用来识破「抓成纯背景」的空白图。

    为什么不能用透明度判空白：这几张截图是「合成壁纸 + 控件」的合成图，
    整张 alpha 都是 255，空白图的 alpha 也是 255，判不出来。
    改用相邻像素亮度突变（文字笔画、卡片边界会产生大量突变，
    平滑渐变背景几乎为 0）。
    """
    hits = 0
    for _y in range(0, img.height() - gap, step):
        for _x in range(0, img.width() - gap, step):
            if abs(img.pixelColor(_x, _y).lightness()
                   - img.pixelColor(_x + gap, _y).lightness()) > thresh:
                hits += 1
    return hits


# 阈值实测标定（step=3 / gap=4 / thresh=25 这组参数下）：
#   纯壁纸（空白基线）= 46   idle = 179   hero = 468   settings = 3870
# 取 120 作分界：空白图 46 远低于它，最「素」的 idle 图也有 179。
_BLANK_HITS_MIN = 120


_shots_py = os.path.join(ROOT, "store", "render_player_shots.py")
_shots_dir = os.path.join(ROOT, "store", "out", "shots")
_SHOT_NAMES = ("player-1-main.png", "player-2-report.png",
               "player-3-history.png", "player-4-immersive.png",
               "player-5-mini.png")
_SHOT_LANGS = ("zh-TW", "en", "ja")

check("P5.17a 截图生成脚本存在", os.path.isfile(_shots_py))
_src_shots = open(_shots_py, encoding="utf-8").read() if os.path.isfile(_shots_py) else ""

# 截图会进商品页 —— 属**对外发布物**，不能嵌真实歌曲的歌名与歌词。
# （上一版 hero 图用的是真实歌曲及其歌词，属不必要的版权暴露。）
_REAL_SONG_WORDS = ("起风了", "买辣椒也用券")
_hit_words = [w for w in _REAL_SONG_WORDS if w in _src_shots]
check("P5.17b 截图用自写占位歌词（无真实歌曲歌名/歌词）", not _hit_words,
      "命中: %s" % _hit_words if _hit_words else "")

# 产品边界：这是歌词载体，不是音乐服务。商店素材生成器不能悄悄引入音乐库、
# 推荐流、第三方账号登录或第三方播放器截图。
_BOUNDARY_WORDS = ("QQ音乐登录", "网易云登录", "音乐库接口",
                   "推荐流接口", "account_login", "music_library")
_boundary_hits = [w for w in _BOUNDARY_WORDS if w in _src_shots]
check("P5.17b2 截图生成器不提供音乐库/推荐/账号服务", not _boundary_hits,
      "命中: %s" % _boundary_hits if _boundary_hits else "")

# offscreen 回填守卫：下面四处漏掉任何一处，都会「静默」抓到空白或缺行的图
# （不抛异常、文件也在，只有肉眼看才发现 —— 曾经的 hero / settings 就是这样）。
for _tag, _needle, _why in (
        ("P5.17c 抓图前设置播放锚点（anchor_ts）", "anchor_ts = time.monotonic()",
         "初值 0.0 + status=PLAYING → 时间轴飞到天外，行号全乱"),
        ("P5.17d 刷新后重新设置演示进度（update_progress）",
         "player.now.update_progress(", "refresh_all() 会把播放条重置成 0:00"),
        ("P5.17e 刷新后重新高亮当前歌词（set_playback）",
         "player.now.canvas.set_playback(", "否则截图只有静态歌词、没有当前行"),
        ("P5.17f 迷你截图合成商店尺寸（_save_mini）", "_save_mini(",
         "原始迷你条不足 1366×768，不能直接上传")):
    check(_tag, _needle in _src_shots, "" if _needle in _src_shots else _why)

check("P5.17g 抓图后有「全透明图」自证", "_has_content(" in _src_shots,
      "grab() 的全透明结果 isNull() 判不出来，必须自证")

if os.path.isdir(_shots_dir):
    from PySide6.QtGui import QImage  # noqa: E402
    _bad, _hits = [], []
    _names = list(_SHOT_NAMES)
    for _lang in _SHOT_LANGS:
        _names.extend(n[:-4] + "-%s.png" % _lang for n in _SHOT_NAMES)
    for _n in _names:
        _p = os.path.join(_shots_dir, _n)
        if not os.path.isfile(_p):
            _bad.append("%s 缺失" % _n)
            continue
        _img = QImage(_p)
        if _img.width() < 1366 or _img.height() < 768:
            _bad.append("%s 尺寸 %dx%d 不足 1366x768" % (_n, _img.width(), _img.height()))
            continue
        _h = _img_detail_hits(_img)
        _hits.append("%s=%d" % (_n.split("-")[-1].replace(".png", ""), _h))
        if _h < _BLANK_HITS_MIN:
            _bad.append("%s 疑似空白图（细节像素仅 %d，空白基线约 46）" % (_n, _h))
    check("P5.17h 四语言各 5 张截图尺寸达标且非空白", not _bad,
          "; ".join(_bad) if _bad else "细节像素 " + ", ".join(_hits))
else:
    warn("P5.17h 截图还没生成（store/out/ 按 .gitignore 不进仓库）",
         "跑 .buildenv312\\Scripts\\python.exe store\\render_player_shots.py（四语言各一次）")

# 提审材料不能再声称「没有现成截图 / 需人工截图」——那是旧状态，会让人白跑一趟
_stale = []
for _f in ("store/README-STORE.md", "store/build_store.py"):
    _t = open(os.path.join(ROOT, _f), encoding="utf-8").read()
    for _c in ("需人工截图", "仓库里没有现成"):
        if _c in _t:
            _stale.append("%s 里的「%s」" % (_f, _c))
check("P5.17i 提审材料不再声称「没有现成截图」", not _stale, "; ".join(_stale))

# ---------------------------------------------------------------- P5.18 发布物料自洽性
head("P5.18 发布物料（下载指引 + 校验清单自洽）")

_sums = os.path.join(ROOT, "dist", "release", "SHA256SUMS.txt")
_rel_dir = os.path.join(ROOT, "dist", "release")
_src_sr = open(os.path.join(ROOT, "sign_release.py"), encoding="utf-8").read()

# 已发布的校验清单里，每一行引用的文件都必须真实存在于 dist/release/。
# 踩过：sign_release 把 onedir 的 dist\Desktop-sing-v<v>\Desktop-sing.exe 也写进清单，
# 只用 basename → 多出一行「用户永远找不到对应文件」的清单项，而脚本自己毫无察觉。
if os.path.isfile(_sums):
    _missing = []
    for _line in open(_sums, encoding="utf-8"):
        _line = _line.strip()
        if not _line or _line.startswith("#"):
            continue                      # '#' 是说明行，sha256sum -c 会忽略
        _parts = _line.split(None, 1)
        if len(_parts) != 2:
            _missing.append("格式不对: %s" % _line[:40])
            continue
        if not os.path.isfile(os.path.join(_rel_dir, _parts[1].strip())):
            _missing.append(_parts[1].strip())
    check("P5.18a 已发布的 SHA256SUMS 每行都指向真实存在的发布物", not _missing,
          "清单里有找不到的文件: %s" % _missing if _missing else
          "共 %d 项" % sum(1 for ln in open(_sums, encoding="utf-8")
                           if ln.strip() and not ln.startswith("#")))
else:
    warn("P5.18a 还没生成 SHA256SUMS.txt",
         "跑 sign_release.py（发版时必须刷新并随 Release 发布）")

# 生成逻辑本身要保证「只收录 dist/release/ 内的文件」，否则下次还会复发
check("P5.18b 校验清单只收录 dist/release/ 内的发布物",
      "in_rel" in _src_sr and "pub_rows" in _src_sr and "if r[5]" in _src_sr,
      "应排除 onedir 里的 Desktop-sing.exe（已含在免安装 zip 内）")

# 发布页的文件名是 ASCII（GitHub 会剥掉非 ASCII asset 名），
# 清单里必须给出「asset 名 ← 本地中文名」的映射，否则用户对不上号
check("P5.18c 校验清单带 ASCII asset 名映射", "_ASSET_ALIASES" in _src_sr and
      "setup.exe" in _src_sr and "portable.zip" in _src_sr,
      "用户下载到的是 ASCII 名，清单里却是中文名，不写映射无法对照")
if os.path.isfile(_sums):
    _head = open(_sums, encoding="utf-8").read().splitlines()[:8]
    _has_map = any("←" in line and ".exe" in line for line in _head)
    check("P5.18d 清单表头真的写出了映射行", _has_map,
          "" if _has_map else "表头没有「asset 名 ← 本地名」这一行")

# 仓库首页必须让人知道去哪下载（README.md 是仓库门面）
for _f, _name in (("README.md", "中文"), ("README.en.md", "英文")):
    _txt = open(os.path.join(ROOT, _f), encoding="utf-8").read()
    _ok = ("releases/latest" in _txt) and ("setup.exe" in _txt)
    check("P5.18e %s README 有下载指引（指向 Releases + 说明 asset 名）" % _name, _ok,
          "" if _ok else "仓库首页没有下载入口，访客找不到安装包")

# ---------------------------------------------------------------- P5.18f 发版口径一致性
# 发版最怕「代码是 1.0.2、清单还是 1.0.1、官网按钮又指去旧包」。
# 这里把版本号、更新清单、下载链接和商店入口绑在一起查，任何一处漂移都直接 FAIL。
head("P5.18f 发版口径一致性（APP_VERSION / update.json / 官网 / 商店入口）")

_rel_ver = str(ov.APP_VERSION).strip().lstrip("vV")
_upd_path = os.path.join(ROOT, "update.json")
_upd = {}
try:
    with open(_upd_path, encoding="utf-8") as _f:
        _upd = json.load(_f)
    _upd_ok = isinstance(_upd, dict) and bool(str(_upd.get("version") or "").strip())
    check("P5.18f update.json 可解析且含版本号", _upd_ok,
          "version=%s" % _upd.get("version") if _upd_ok else "缺 version 字段")
except Exception as _e:
    check("P5.18f update.json 可解析且含版本号", False, repr(_e))

_upd_ver = str(_upd.get("version") or "").strip().lstrip("vV") if _upd else ""
check("P5.18f1 APP_VERSION 与 update.json.version 一致",
      bool(_rel_ver) and _upd_ver == _rel_ver,
      "APP_VERSION=%r ｜ update.json=%r" % (_rel_ver, _upd_ver))

_upd_url = str(_upd.get("url") or "").strip() if _upd else ""
_url_ver_ok = bool(_rel_ver and _upd_url) and (
    ("v%s" % _rel_ver).lower() in _upd_url.lower()
    or re.search(r"(?:^|[/_-])%s(?:$|[/_.-])" % re.escape(_rel_ver), _upd_url))
check("P5.18f2 update.json.url 指向当前版本",
      bool(_url_ver_ok), _upd_url or "url 为空")

_site_html = open(os.path.join(ROOT, "site", "index.html"), encoding="utf-8").read()
_dl_cards = []
for _m_card in re.finditer(
        r'<a\b([^>]*\bclass="[^"]*\bdl\b[^"]*"[^>]*)>(.*?)</a>', _site_html, re.S):
    _attrs, _body = _m_card.group(1), _m_card.group(2)
    _m_cls = re.search(r'\bclass="([^"]*)"', _attrs)
    _m_href = re.search(r'\bhref="([^"]*)"', _attrs)
    _m_tag = re.search(r'\bdata-dl="([^"]*)"', _attrs)
    _dl_cards.append({
        "class": _m_cls.group(1) if _m_cls else "",
        "href": _m_href.group(1) if _m_href else "",
        "data": _m_tag.group(1) if _m_tag else "",
        "body": _body,
    })

_cards_by_tag = {c["data"]: c for c in _dl_cards if c["data"]}
_version_bad = []
for _tag, _label in (("github-setup", "GitHub 安装版"),
                     ("github-portable", "GitHub 便携版")):
    _card = _cards_by_tag.get(_tag)
    if not _card:
        _version_bad.append("缺 %s 卡" % _label)
    elif ("v%s" % _rel_ver).lower() not in _card["href"].lower():
        _version_bad.append("%s 链接=%s" % (_label, _card["href"]))
check("P5.18f3 官网安装版 / 便携版链接均指向当前版本",
      not _version_bad, "；".join(_version_bad) if _version_bad
      else "两个 GitHub 下载卡均为 v%s" % _rel_ver)

# 隐私声明会随安装包落地成「隐私声明.txt」，标题若还写着旧版本号，
# 用户第一眼就会怀疑这份声明不适配当前版本 —— 属于商店审核会看的细节。
_priv_bad = []
for _pf, _plabel in (("PRIVACY.md", "中文"), ("PRIVACY.en.md", "英文")):
    try:
        _first = open(os.path.join(ROOT, _pf), encoding="utf-8").readline()
    except Exception as _e:
        _priv_bad.append("%s 读取失败: %r" % (_plabel, _e))
        continue
    if _rel_ver and _rel_ver not in _first:
        _priv_bad.append("%s 标题=%r" % (_plabel, _first.strip()[:60]))
check("P5.18g 随包隐私声明标题版本与 APP_VERSION 一致",
      not _priv_bad, "；".join(_priv_bad) if _priv_bad
      else "中英文标题均含 v%s" % _rel_ver)

# 商店必须是下载区第一入口，并链到 Product ID 的真实详情页。
_ident_release = {}
_ident_release_path = os.path.join(ROOT, "store", "identity.local.json")
if os.path.isfile(_ident_release_path):
    try:
        with open(_ident_release_path, encoding="utf-8") as _f:
            _ident_release = json.load(_f)
    except Exception:
        _ident_release = {}
_store_pid = str(_ident_release.get("store_product_id") or "").strip()
_store_card = _cards_by_tag.get("microsoft-store")
_store_href = _store_card["href"] if _store_card else ""
_store_is_first = bool(_dl_cards and _dl_cards[0].get("data") == "microsoft-store")
_store_link_ok = (
    _store_href.startswith("https://apps.microsoft.com/detail/")
    and bool(_store_pid)
    and _store_pid.lower() in _store_href.lower()
)
check("P5.18f4 官网下载区以 Microsoft Store 为首选入口",
      _store_is_first and _store_link_ok,
      "首卡=%s ｜ 商店链接=%s ｜ Product ID=%s" % (
          _dl_cards[0].get("data", "?") if _dl_cards else "(无)",
          _store_href or "(无)", _store_pid or "(未填)"))

# 便携包是 onedir：准确说法是「完整解压整个文件夹后运行 exe」，不是单文件。
check("P5.18f5 官网不再把便携包描述成单文件 exe",
      "单文件" not in _site_html,
      "把「单文件 exe / 双击即用」改成「完整解压文件夹后运行 Desktop-sing.exe」")

# update.json 仍作为发布元数据保留，但应用内已不读取；只检查版本口径一致。
_lz_has_current = bool(ov.LANZOU_MIRRORS.get(_rel_ver))
_lz_status = str(_upd.get("lanzou_status") or "").strip().lower() if _upd else ""
_lz_note = str(_upd.get("lanzou_note") or "").strip() if _upd else ""
_lz_explicit_absent = _lz_status in (
    "pending", "not_available", "unavailable", "none", "disabled") and bool(_lz_note)
check("P5.18f6 蓝奏云镜像状态与 update.json 一致",
      _lz_has_current or _lz_explicit_absent,
      "内置表=%s ｜ lanzou_status=%s ｜ note=%s" % (
          "有 v%s" % _rel_ver if _lz_has_current else "无 v%s" % _rel_ver,
          _lz_status or "(空)", _lz_note or "(空)"))

if not _lz_has_current:
    _packed_usage = os.path.join(ROOT, "使用说明.txt")
    if os.path.isfile(_packed_usage):
        _usage_txt = open(_packed_usage, encoding="utf-8").read()
        if "同时给出蓝奏云与 GitHub 两个下载入口" in _usage_txt:
            warn("P5.18f7 已打包的使用说明仍承诺蓝奏云与 GitHub 双入口",
                 "v1.0.2 产物不重打包，避免改变哈希；1.0.3 构建时修正该文档")

_checklist_path = os.path.join(ROOT, "store", "RELEASE-CHECKLIST.md")
_checklist_txt = (open(_checklist_path, encoding="utf-8").read()
                  if os.path.isfile(_checklist_path) else "")
_checklist_need = ("--selftest", "selftest.txt", "RESULT PASS",
                   "UPX0", "watchdog.exe", "Package Flight")
check("P5.18f8 发版检查清单覆盖冻结 exe 自检与商店灰度",
      all(x in _checklist_txt for x in _checklist_need),
      "缺: %s" % [x for x in _checklist_need if x not in _checklist_txt])

# ---------------------------------------------------------------- P5.19 站点部署副本
# 商店表单里填的隐私政策 URL 指向**独立仓库**（xiaohao8/music → Netlify）而不是主仓库。
# 于是"改了主仓库 site/ 却没同步过去"就会变成：商店里挂着一份过期的隐私政策。
# 这里复用 sync_site.py 的一致性规则（归一化换行后逐字节比），避免两套标准打架。
head("P5.19 站点独立仓库（Netlify 部署副本）一致性")

_sync_py = os.path.join(ROOT, "sync_site.py")
check("P5.19a 存在站点同步脚本 sync_site.py（文档承诺的同步方式）",
      os.path.isfile(_sync_py),
      "README 写了「跑 sync_site.py 同步」，脚本却不存在 = 承诺落空、改站必漂移")

_site_pages = ("index.html", "privacy.html", "privacy.en.html")
try:
    import sync_site as _ss  # noqa: E402
except Exception as _e:                                        # pragma: no cover
    check("P5.19b 可导入 sync_site 复用其一致性规则", False, repr(_e))
    _ss = None

if _ss is not None:
    _dst = _ss.DEFAULT_DST
    if not os.path.isdir(_dst):
        warn("P5.19b 站点部署仓库工作副本不在本机，跳过一致性校验", _dst)
    else:
        _s, _d, _todo, _same, _extra = _ss.collect(_ss.SRC_DIR, _dst)
        check("P5.19b 部署副本与主仓库 site/ 归一化后逐字节一致",
              not _todo,
              ("有漂移: %s" % [t[0] for t in _todo]) if _todo
              else "%d 个文件一致" % len(_same))
        check("P5.19c 部署副本没有 site/ 之外的杂物",
              not _extra, "多余文件: %s" % _extra)

        _nt = os.path.join(_dst, "netlify.toml")
        if os.path.isfile(_nt):
            _ntt = open(_nt, encoding="utf-8").read()
            _m = re.search(r'^\s*publish\s*=\s*"([^"]*)"', _ntt, re.M)
            _pub_ok = bool(_m) and _m.group(1).strip() in (".", "./")
            _no_cmd = not re.search(r'^\s*command\s*=', _ntt, re.M)
            check("P5.19d netlify.toml 发布目录=仓库根、且没有构建命令",
                  _pub_ok and _no_cmd,
                  "纯静态站点：有构建命令或发布目录写错，Netlify 会部署出空站")
        else:
            check("P5.19d 部署副本里有 netlify.toml", False,
                  "没有部署配置，Netlify 只能猜发布目录")

        _miss = [p for p in _site_pages if not os.path.isfile(os.path.join(_dst, p))]
        check("P5.19e 部署副本根目录有首页与中英文隐私政策三个页面",
              not _miss, "缺: %s" % _miss if _miss else "、".join(_site_pages))

# ---------------------------------------------------------------- P5.20 提审前置
# 「上传了一个占位标识包」是提审里最致命也最容易犯的低级错误：包名对不上直接被拒，
# 而这一步常常是借来的机器/换了台电脑就忘。这里把「Partner Center 那两串标识填了没」
# 和「out/ 里的包是不是占位包」摆到台面上 —— 缺了只 WARN，不挡本地出包，
# 但**上传前必须是 0**（见 store/提审上线手册.md §2 通过判据）。
head("P5.20 提审前置（包标识 + 隐私政策地址 + 包内标识一致性）")

_ident_p = os.path.join(ROOT, "store", "identity.local.json")
_ident = {}
if os.path.isfile(_ident_p):
    try:
        with open(_ident_p, encoding="utf-8") as _f:
            _ident = json.load(_f)
    except Exception as _ex:
        warn("P5.20a identity.local.json 解析失败",
             "%s —— 修好后重出包，否则发出去的是占位包" % _ex)
        _ident = {}

_name = str(_ident.get("name") or "").strip()
_pub = str(_ident.get("publisher") or "").strip()
_pub_dn = str(_ident.get("publisher_display_name") or "").strip()
_site = str(_ident.get("site_url") or "").strip()
_ident_is_placeholder = (not _name) or (not _pub) or ("PLACEHOLDER" in _name + _pub)

if _ident_is_placeholder:
    warn("P5.20a 还没填包标识（store/identity.local.json）",
         "不填只能出占位包、上传必被拒；Partner Center → 产品管理 → 产品标识，"
         "抄 Package/Identity/Name 与 Publisher 两行，见 store/提审上线手册.md §1.3")
else:
    check("P5.20a 包标识已填（非占位）", True, "name=%s" % _name)

# PublisherDisplayName 同样被 Partner Center 逐字符校验，漏填/填成产品名都会报
# 「清单中的 PublisherDisplayName 元素 … 与发布者显示名称不匹配」。
if not _pub_dn:
    warn("P5.20a2 还没填 publisher_display_name",
         "必须是 Partner Center「产品标识」里的 Package/Properties/PublisherDisplayName"
         "（个人账号通常是真实姓名，别写产品名），见 store/提审上线手册.md §1.3")
else:
    check("P5.20a2 发布者显示名已填", True, "publisher_display_name=%s" % _pub_dn)

if not _site:
    warn("P5.20b 还没配 site_url（隐私政策页的站点根地址）",
         "商店表单必填隐私政策 URL，缺了直接拒审（政策 10.5.1）；"
         "把官网地址写进 identity.local.json 的 site_url 后重跑 --listing")
else:
    check("P5.20b 站点根地址已配", _site.startswith("https://"),
          "site_url=%s（中英 listing 各取 /privacy.html 与 /privacy.en.html）" % _site)

# out/ 里的包必须与本地标识「档位一致」：本地没填→包应当是占位包；本地填了→包不该还是占位包。
# 后者正是「填完没重出包就上传」的现场，必须 FAIL。
_msixes = sorted(glob.glob(os.path.join(ROOT, "store", "out", "*.msix")))
if not _msixes:
    warn("P5.20c store/out/ 里还没有 .msix",
         "跑 .buildenv\\Scripts\\python.exe store\\build_store.py --fresh")
else:
    _newest = max(_msixes, key=os.path.getmtime)
    _pkg_name = ""
    try:
        import zipfile
        with zipfile.ZipFile(_newest) as _z:
            _mf = _z.read("AppxManifest.xml").decode("utf-8", "replace")
        _m = re.search(r'<Identity[^>]*\bName="([^"]*)"', _mf)
        _pkg_name = _m.group(1) if _m else ""
        _m_pub = re.search(r'<Identity[^>]*\bPublisher="([^"]*)"', _mf)
        _pkg_pub = _m_pub.group(1) if _m_pub else ""
        _m_pdn = re.search(r"<PublisherDisplayName>([^<]*)</PublisherDisplayName>", _mf)
        _pkg_pub_dn = _m_pdn.group(1) if _m_pdn else ""
        _pkg_is_placeholder = (not _pkg_name) or ("PLACEHOLDER" in _pkg_name)
        check("P5.20c out/ 里最新的包与 identity.local.json 档位一致",
              _pkg_is_placeholder == _ident_is_placeholder,
              "包内 Identity=%s ｜ 本地=%s%s" % (
                  _pkg_name or "(读不到)", _name or "(未填)",
                  "  ← 填了标识但包还是旧的，**重出包再传**"
                  if (_ident_is_placeholder is False and _pkg_is_placeholder) else ""))

        # 本地填了真标识，就逐字段核对 —— 三项都被 Partner Center 逐字符校验，
        # 光比"档位"不够：手抄错一个字符同样是拒审。
        if not _ident_is_placeholder:
            _d = []
            if _pkg_name != _name:
                _d.append("Name 包内=%r 本地=%r" % (_pkg_name, _name))
            if _pkg_pub != _pub:
                _d.append("Publisher 包内=%r 本地=%r" % (_pkg_pub, _pub))
            if _pub_dn and _pkg_pub_dn != _pub_dn:
                _d.append("PublisherDisplayName 包内=%r 本地=%r" % (_pkg_pub_dn, _pub_dn))
            check("P5.20c2 包内三项标识与 Partner Center 值逐字段一致", not _d,
                  "；".join(_d) if _d else
                  "Name / Publisher / PublisherDisplayName 三项均一致")

            # P5.20c3 反推 publisher 哈希，独立验证 CN=… 那串没抄错一个字符。
            # Partner Center 的「Package Family Name」= <IdentityName>_<publisher_hash>，
            # 哈希算法（WinRT/PFN，未公开但可复现）：
            #   h = sha256(Publisher.encode("utf-16-le")) 取前 8 字节（低 64 位）
            #   按「每字符 5 bit、最高位在前」切成 13 个字符
            #   字母表 "0123456789abcdefghjkmnpqrstvwxyz"（去掉易混的 i/l/o/u）
            #   64 位不够 13×5=65 位 → 末位补 0（整体左移 1 位）再切；少这一位会对不上最后一字符。
            # 意义：抄错一个字符 → 哈希完全不同，本项当场 FAIL，省一次拒审。
            _pfn = str(_ident.get("package_family_name") or "").strip()
            if _pfn:
                import hashlib as _hl
                _alpha = "0123456789abcdefghjkmnpqrstvwxyz"
                _big = int.from_bytes(
                    _hl.sha256(_pub.encode("utf-16-le")).digest()[:8], "big") << 1
                _calc = "".join(
                    _alpha[(_big >> (5 * (12 - _i))) & 31] for _i in range(13))
                _pfn_have = _pfn.rsplit("_", 1)[-1]
                _pfn_ok = (_pfn_have == _calc)
                check("P5.20c3 由 Publisher 反推的 PFN 哈希与 Partner Center 一致", _pfn_ok,
                      "算出 %s ｜ Partner Center %s%s" % (
                          _calc, _pfn_have,
                          "" if _pfn_ok else
                          "  ← **Publisher 那串 CN=… 抄错了**（改 identity.local.json 后重出包）"))
            else:
                check("P5.20c3 PFN 反推校验（已跳过）", True,
                      "identity.local.json 未提供 package_family_name；"
                      "补上 Partner Center 的 Package Family Name 即可自动校验 CN=… 有无抄错")
    except Exception as _ex:
        check("P5.20c 能读出 out/ 里最新包的清单", False, repr(_ex))

    # P5.20c4 `store/out/` **根目录**只应有一个 .msix —— 当前这次要上传的那个。
    # 现场：`dev-signed.msix`（早期自签的本地安装测试包，标识是
    # `Desktop-sing-PLACEHOLDER`）和真正的提审包并排躺在同一个文件夹里 ——
    # 上传时只要选错一个文件就是一次白白浪费的拒审。
    # 自签/历史版本请放 `store/out/dev/`（`*.msix` 这个 glob 不递归，不会再被扫到）。
    # ⚠️ 判据**不能**写成「与最新包标识不同」：最新是按 mtime 判的，刚放进去的测试包
    # 会变成"最新"，于是真正的交付包反被点名为多余 —— 反向验证时踩过这个坑。
    # 就按"根目录里有几个 .msix"数，最稳。
    check("P5.20c4 store/out/ 根目录只留一个 .msix（当前交付包）", len(_msixes) == 1,
          "发现 %d 个：%s%s" % (
              len(_msixes), "、".join(os.path.basename(p) for p in _msixes),
              "  ← 除当前版本外（含自签测试包）都移到 store/out/dev/，别在上传时选错"
              if len(_msixes) > 1 else ""))

    # P5.20f 包内必须带 SMTC 绑定 _winrt.pyd（winrt 投影的唯一二进制，歌词链路硬依赖）。
    # 没有它，watcher 启动即退、浮层永远停在待机卡 —— 这正是 10.1.2.10
    # 「loads indefinitely at launch」拒审报告的技术形态。
    # 教训（2026-09-22 排查）：--collect-submodules 只收 .py 不收 .pyd，
    # winrt 收集失败时包照样能出、浮层照样能画，故障在打包机上完全隐形
    # （源码运行用系统 Python 的 winrt，一切正常），只有干净机器才暴露。
    # ⚠️ 历史包用 winsdk 投影（路径 winsdk/_winrt.pyd），2.0.1 起改用 winrt
    #    投影（路径 winrt/_winrt.pyd）。两种都认，避免升级后误报。
    # ⚠️ 文件名带不带 ABI 段取决于打包用的 Python 版本：3.8 出 `_winrt.pyd`，
    #    3.12 出 `_winrt.cp312-win_amd64.pyd`。按精确路径判会漏，改成按目录+前缀匹配。
    try:
        import zipfile as _zf2
        with _zf2.ZipFile(_newest) as _z2:
            _names2 = set(_z2.namelist())
        def _find_binding(_prefix):
            for _n in sorted(_names2):
                if _n.startswith(_prefix) and "_winrt" in os.path.basename(_n) \
                        and _n.lower().endswith(".pyd"):
                    return _n
            return ""
        _which = (_find_binding("Desktop-sing/_internal/winrt/")
                  or _find_binding("Desktop-sing/_internal/winsdk/"))
        _have = bool(_which)
        check("P5.20f 包内含 SMTC 绑定 _winrt.pyd（歌词链路硬依赖）",
              _have,
              ("就位：%s" % _which) if _have else
              "**缺失** winrt/_winrt*.pyd —— 检查 build_exe.py 的 winrt 收集逻辑后 --fresh 重出包")
    except Exception as _ex3:
        check("P5.20f 能枚举包内文件清单", False, repr(_ex3))

# P5.20d 清单 `<Properties><DisplayName>` 必须**逐字符**等于 Partner Center 里预留过的名字之一，
# 否则上传直接被拒：「The name found in the package is not one of your reserved app names」。
# 全角 ｜ 与半角 |、大小写、首尾空格都会导致不匹配 —— 这里顺带把这些「看着一样其实不一样」
# 的字符点出来，省得白跑一次提审。
_bs_src = open(os.path.join(ROOT, "store", "build_store.py"), encoding="utf-8").read()
_m_dn = re.search(r'^DISPLAY_NAME\s*=\s*"([^"]*)"', _bs_src, re.M)
_const_dn = _m_dn.group(1) if _m_dn else ""
_local_dn = str(_ident.get("display_name") or "").strip() or _const_dn
_dn_note = ""
if "|" in _local_dn or "｜" in _local_dn:
    _dn_note = "（含分隔符：请核对 Partner Center 页面用的是半角 | 还是全角 ｜）"
if not _local_dn:
    check("P5.20d 清单应用名（DisplayName）非空", False,
          "预留名必须写进清单，空名上传必被拒")
else:
    check("P5.20d 清单应用名已配", True,
          "DisplayName=%r%s" % (_local_dn, _dn_note))

if _msixes and _local_dn:
    try:
        import zipfile as _zf
        with _zf.ZipFile(_newest) as _z:
            _mf2 = _z.read("AppxManifest.xml").decode("utf-8", "replace")
        _m2 = re.search(r"<DisplayName>([^<]*)</DisplayName>", _mf2)
        _pkg_dn = _m2.group(1) if _m2 else ""
        check("P5.20d out/ 包内 DisplayName 与本地配置一致",
              _pkg_dn == _local_dn,
              "包内=%r ｜ 本地=%r%s" % (
                  _pkg_dn or "(读不到)", _local_dn,
                  "  ← 改名后没重出包，**重出包再传**"
                  if (_pkg_dn and _pkg_dn != _local_dn) else ""))
    except Exception as _ex2:
        check("P5.20d 能读出 out/ 包内的 DisplayName", False, repr(_ex2))

# P5.20e 官网品牌名必须与产品名（＝商店预留名）一致。
# 「程序与商店叫 A、官网叫 B」会让用户以为是两个产品；改名时最容易漏掉的就是官网 ——
# 图标那次就是这么漏的（主程序与 MSIX 换了新品牌图，官网还在自己重画旧图标）。
# 同一个「产品名」在三处出现：顶栏品牌、页脚品牌、<title>；一页里所有品牌标记必须一致。
for _rel in ("site/index.html", "site/privacy.html", "site/privacy.en.html"):
    _pp = os.path.join(ROOT, *_rel.split("/"))
    if not os.path.isfile(_pp):
        check("P5.20e %s 存在" % _rel, False, "缺文件")
        continue
    _html = open(_pp, encoding="utf-8").read()
    _brands = [b.strip() for b in re.findall(
        r'<a class="brand"[^>]*>\s*<img[^>]*>\s*<span>([^<]*)</span>', _html)]
    _t = re.search(r"<title>([^<]*)</title>", _html)
    _title = (_t.group(1) if _t else "").strip()
    _bad = [b for b in _brands if b != _local_dn]
    _ok = bool(_brands) and not _bad and (_local_dn in _title)
    _why = []
    if not _brands:
        _why.append("读不到品牌标记")
    if _bad:
        _why.append("品牌名=%r（应为 %r）" % (_bad[0], _local_dn))
    if _local_dn not in _title:
        _why.append("<title> 里没有产品名：%r" % _title)
    check("P5.20e %s 品牌名与产品名一致" % _rel, _ok,
          "；".join(_why) if _why else "%d 处品牌标记 + <title> 均为 %r"
          % (len(_brands), _local_dn))

# P5.21 页面里的 assets 引用必须带内容版本戳 ?v=…
# 部署侧 netlify.toml 给 /assets/* 设了 7 天强缓存，而图标/截图**文件名是固定的**：
# 不带版本戳就换不动 —— 2026-09-19 换完品牌图，线上连着 7 天仍是旧图标就是这么来的
# （服务器上的文件其实早就是新的，纯粹被浏览器/边缘缓存挡住了）。
head("P5.21 资源引用带内容版本戳（穿透 /assets/* 的 7 天强缓存）")

_site_assets = os.path.join(ROOT, "site", "assets")


def _assets_fingerprint(outdir):
    """与 site/tools/make_assets.py 的 assets_fingerprint() 同一算法（按名排序喂名字+内容）。"""
    import hashlib
    h = hashlib.sha256()
    for name in sorted(os.listdir(outdir)):
        p = os.path.join(outdir, name)
        if os.path.isfile(p):
            h.update(name.encode("utf-8"))
            with open(p, "rb") as f:
                h.update(f.read())
    return h.hexdigest()[:10]


_reported = []
for _rel in ("site/index.html", "site/privacy.html", "site/privacy.en.html"):
    _pp = os.path.join(ROOT, *_rel.split("/"))
    if not os.path.isfile(_pp):
        continue
    _html = open(_pp, encoding="utf-8").read()
    _refs = re.findall(r'(?:href|src)="(assets/[^"]+)"', _html)
    _un = [r for r in _refs if "?v=" not in r]
    if _un:
        _reported.append("%s: %s" % (_rel.split("/")[-1], _un[:3]))
check("P5.21a 三页所有 assets 引用都带 ?v=", not _reported,
      "；".join(_reported) if _reported
      else "未打戳引用 0 处（跑 site/tools/make_assets.py 可自动补）")

if os.path.isdir(_site_assets):
    _fp_now = _assets_fingerprint(_site_assets)
    _m_stamp = re.search(r'assets/[^"?]+\?v=([0-9a-f]+)', open(
        os.path.join(ROOT, "site", "index.html"), encoding="utf-8").read())
    _fp_html = _m_stamp.group(1) if _m_stamp else ""
    check("P5.21b ?v= 与 assets/ 实际内容一致", _fp_html == _fp_now,
          "页面=%s ｜ 实测=%s%s" % (_fp_html or "(无)", _fp_now,
                                    "  ← 改过 assets 但没重跑 make_assets.py"
                                    if _fp_html != _fp_now else ""))
else:
    check("P5.21b 找到 site/assets/", False, "缺目录")

# P5.21c og:image / og:url 必须是绝对地址。
# 微信、QQ、微博、Twitter 的抓取器**不解析相对路径**：写 assets/hero.png 它们会当作
# 抓不到图，分享卡片退化成纯文字（而 og:image 恰好是唯一"必须绝对地址"的一类引用，
# 所以它不在 P5.21a 的 ?v= 打戳范围内）。
_og_rel = []
_idx_html = open(os.path.join(ROOT, "site", "index.html"), encoding="utf-8").read()
for _prop in ("og:image", "og:url"):
    _m_og = re.search(r'property="%s"[^>]*content="([^"]*)"' % _prop, _idx_html)
    _val = _m_og.group(1) if _m_og else ""
    if not _val:
        _og_rel.append("%s 缺失" % _prop)
    elif not _val.startswith(("http://", "https://")):
        _og_rel.append("%s 是相对地址(%s)" % (_prop, _val))
check("P5.21c og:image / og:url 为绝对地址（社交分享卡片可渲染）", not _og_rel,
      "；".join(_og_rel) if _og_rel
      else "index.html 的 og:image 与 og:url 均为 https 绝对地址")

# ---------------------------------------------------------------- P5.22 补充商店截图
# 商店 listing 的主上传素材 = 播放器窗口截图（P5.17，四语言 1600×900）。
# 旧版真机浮层图（store/shots/real-*.png）只补充悬浮样式 / 屏保 / 设置面板。
# Partner Center 现行硬性要求：
# PNG、桌面图 ≥1366×768、单文件 <50MB、最多 10 张（建议 4 张）。
head("P5.22 旧版真机截图（store/shots/real-*.png，补充素材）")

_real_py = os.path.join(ROOT, "store", "make_real_shots.py")
_real_dir = os.path.join(ROOT, "store", "shots")

check("P5.22a 旧版真机截图合成脚本存在（make_real_shots.py）", os.path.isfile(_real_py))

_real_src = os.path.join(_real_dir, "src")
_src_n = (len([_f for _f in os.listdir(_real_src) if _f.lower().endswith(".png")])
          if os.path.isdir(_real_src) else 0)
check("P5.22b 旧版真机原图已留档（store/shots/src/）", _src_n >= 1,
      ("原图 %d 张 —— 换机器后无法从成品反推，合成脚本会空转" % _src_n)
      if _src_n < 1 else "原图 %d 张留档，real-*.png 可随时重合成" % _src_n)

_real_bad, _real_ok = [], 0
if os.path.isdir(_real_dir):
    from PySide6.QtGui import QImage  # noqa: E402
    import glob as _glob
    _real_pngs = sorted(_glob.glob(os.path.join(_real_dir, "real-*.png")))
    if not _real_pngs:
        _real_bad.append("没有 real-*.png（跑 .buildenv\\Scripts\\python.exe store\\make_real_shots.py）")
    for _rp in _real_pngs:
        _rn = os.path.basename(_rp)
        _ri = QImage(_rp)
        if _ri.isNull():
            _real_bad.append("%s 不是可读 PNG" % _rn)
        elif _ri.width() < 1366 or _ri.height() < 768:
            _real_bad.append("%s 尺寸 %dx%d 不足 1366x768" % (_rn, _ri.width(), _ri.height()))
        elif os.path.getsize(_rp) >= 50 * 1024 * 1024:
            _real_bad.append("%s %dMB ≥ Partner Center 单文件 50MB 上限"
                             % (_rn, os.path.getsize(_rp) // (1024 * 1024)))
        else:
            _real_ok += 1
    check("P5.22c 旧版真机成品达标（PNG、≥1366x768、<50MB、1~10 张）",
          not _real_bad and 1 <= _real_ok <= 10,
          "；".join(_real_bad) if _real_bad
          else "%d 张 1920x1080，可作功能补充素材" % _real_ok)
else:
    check("P5.22c 旧版真机成品达标", False, "缺 store/shots/ 目录")

# 口径守卫：文档必须把播放器图写成主素材，同时保留真机图作为补充素材
# （改口径时最容易漏文档 —— P5.17i 同款思路，盯的是另一处旧话）。
_stale_real = []
for _f in ("store/README-STORE.md", "store/提审上线手册.md"):
    _t = open(os.path.join(ROOT, _f), encoding="utf-8").read()
    if "render_player_shots.py" not in _t or "player-" not in _t:
        _stale_real.append("%s 没把播放器截图写成主素材" % _f)
    if "store/shots/real-" not in _t and "store\\shots\\real-" not in _t:
        _stale_real.append("%s 没保留旧版真机补充素材说明" % _f)
    if "补 1 张真机" in _t:
        _stale_real.append("%s 还留着「补 1 张真机」旧待办" % _f)
check("P5.22d 文档口径已切换（播放器图为主、真机图为补充）", not _stale_real, "；".join(_stale_real))

# ---------------------------------------------------------------- 汇总
head("汇总")
print("  FAIL: %d   WARN: %d" % (len(FAILS), len(WARNS)))
for f in FAILS:
    print("    ✗ %s" % f)
for w in WARNS:
    print("    ! %s" % w)
print("\n%s" % ("全部关键项通过" if not FAILS else "存在未通过项，见上"))
sys.exit(1 if FAILS else 0)
