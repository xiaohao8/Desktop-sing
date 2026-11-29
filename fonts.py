# -*- coding: utf-8 -*-
"""字体子系统：扫描/加载/下载/安全校验（从 lyrics_overlay 抽出）。"""
import os
import time
import traceback
import urllib.request

from PySide6.QtGui import QFont, QFontDatabase

from app.env import APP_DIR, CFG_DIR, BROWSER_UA, log


# 字体（main 里加载 fonts/ 下的 Noto Sans SC / 钉钉进步体，失败时回落）
FONT_CUR = "Noto Sans SC"   # 当前句
FONT_REG = "Noto Sans SC"   # 下一句/次要
FONT_MED = "Noto Sans SC"   # 标题行
CUR_BOLD = True

# 字体回退链：优先只用可打包的免费字体；韩文/日文补字仍交给系统字体
# （只读取系统已有字体，不打包、不随安装包分发）。缺哪个都不影响，
# Qt 会跳过不存在的族名。
FONT_FALLBACKS = (
    "Noto Sans SC",
    "DingTalk JinBuTi",
    "Alibaba PuHuiTi 3.0",
    "LXGW WenKai",
    "Malgun Gothic",
    "Yu Gothic UI",
    "MS UI Gothic",
)

# 字体目录：程序自带的 fonts/（只读）+ 用户下载的 %APPDATA%/Desktop-sing/fonts（可写）
# 打包成 exe 后程序目录可能不可写，下载字体一律放用户目录
BUNDLED_FONT_DIR = os.path.join(APP_DIR, "fonts")
USER_FONT_DIR = os.path.join(CFG_DIR, "fonts")

LOADED_FAMILIES = []      # 由字体文件加载出来的族名（自带 + 已下载）
FONT_LIBRARY_CACHE = None  # 已装字体族 -> 字体库条目 id

# 免费商用字体库：一键下载，不局限于系统已装字体
#   主 URL：走 jsDelivr / GitHub Release（境外 CDN，访问慢或超时就切换国内镜像）
#   国内镜像：npmmirror(阿里) / ghproxy / 知乎 ghproxy / 思源仓库镜像
#   每个条目 files: [(保存文件名, [主地址, 镜像1, 镜像2...]), ...]；zip: 解压挑字体
FONT_LIBRARY = [
    {"id": "dingtalk", "name": "钉钉进步体", "mb": 2.1,
     "note": "7° 倾斜的标题体，年轻有活力，钉钉官方免费商用",
     "files": [("DingTalkJinBuTi-Regular.ttf",
                ["https://cdn.jsdelivr.net/gh/muzihuaner/txfont@main/DingTalk%20JinBuTi.ttf",
                 "https://ghfast.top/https://github.com/muzihuaner/txfont/raw/main/DingTalk%20JinBuTi.ttf",
                 "https://ghproxy.net/https://github.com/muzihuaner/txfont/raw/main/DingTalk%20JinBuTi.ttf"])]},
    {"id": "misans", "name": "MiSans", "mb": 7.9,
     "note": "仅调用系统已有字体，不打包进安装包",
     "files": [("MiSans-Static.ttf",
                ["https://cdn.jsdelivr.net/gh/adivenxnataly/MiSans@main/MiSans/MiSans-Static.ttf",
                 "https://ghfast.top/https://github.com/adivenxnataly/MiSans/raw/main/MiSans/MiSans-Static.ttf",
                 "https://ghproxy.net/https://github.com/adivenxnataly/MiSans/raw/main/MiSans/MiSans-Static.ttf"])]},
    {"id": "alibaba", "name": "阿里巴巴普惠体 3.0", "mb": 17.0,
     "note": "阿里官方免费商用，中英文兼顾，字重齐全",
     "files": [("AlibabaPuHuiTi-3-55-Regular.ttf",
                # 2026-11-23 实测：两个 GitHub 代理都超时，jsDelivr 可直连。
                ["https://cdn.jsdelivr.net/gh/hongzhi725/AlibabaPuHuiTi@main/font/"
                 "AlibabaPuHuiTi/AlibabaPuHuiTi-3-55-Regular/AlibabaPuHuiTi-3-55-Regular.ttf",
                 "https://ghfast.top/https://github.com/hongzhi725/AlibabaPuHuiTi/raw/main/font/"
                 "AlibabaPuHuiTi/AlibabaPuHuiTi-3-55-Regular/AlibabaPuHuiTi-3-55-Regular.ttf",
                 "https://ghproxy.net/https://github.com/hongzhi725/AlibabaPuHuiTi/raw/main/font/"
                 "AlibabaPuHuiTi/AlibabaPuHuiTi-3-55-Regular/AlibabaPuHuiTi-3-55-Regular.ttf"]),
               ("AlibabaPuHuiTi-3-65-Medium.ttf",
                ["https://cdn.jsdelivr.net/gh/hongzhi725/AlibabaPuHuiTi@main/font/"
                 "AlibabaPuHuiTi/AlibabaPuHuiTi-3-65-Medium/AlibabaPuHuiTi-3-65-Medium.ttf",
                 "https://ghfast.top/https://github.com/hongzhi725/AlibabaPuHuiTi/raw/main/font/"
                 "AlibabaPuHuiTi/AlibabaPuHuiTi-3-65-Medium/AlibabaPuHuiTi-3-65-Medium.ttf",
                 "https://ghproxy.net/https://github.com/hongzhi725/AlibabaPuHuiTi/raw/main/font/"
                 "AlibabaPuHuiTi/AlibabaPuHuiTi-3-65-Medium/AlibabaPuHuiTi-3-65-Medium.ttf"])]},
    {"id": "noto", "name": "思源黑体 / Noto Sans SC", "mb": 17.8,
     "note": "开源 SIL OFL，字形规整，屏幕阅读性极佳",
     "files": [("NotoSansSC-VF.ttf",
                 # 2026-11-23 实测：GitHub 代理超时，jsDelivr 可直连。
                 ["https://cdn.jsdelivr.net/gh/google/fonts@main/ofl/notosanssc/"
                  "NotoSansSC%5Bwght%5D.ttf",
                  "https://ghfast.top/https://raw.githubusercontent.com/google/fonts/main/ofl/"
                  "notosanssc/NotoSansSC%5Bwght%5D.ttf",
                  "https://ghproxy.net/https://raw.githubusercontent.com/google/fonts/main/ofl/"
                  "notosanssc/NotoSansSC%5Bwght%5D.ttf"])]},
    {"id": "wenkai", "name": "霞鹜文楷", "mb": 25.6,
     "note": "开源 SIL OFL，手写楷体气质，适合抒情慢歌",
     "files": [("LXGWWenKai-Regular.ttf",
                # All mirrors must serve the exact same 1.520 file: the pinned
                # SHA256 is part of the download contract. Mixing in a newer
                # release makes otherwise valid mirrors fail hash verification.
                ["https://github.com/lxgw/LxgwWenKai/releases/download/v1.520/"
                 "LXGWWenKai-Regular.ttf",
                 "https://ghfast.top/https://github.com/lxgw/LxgwWenKai/releases/download/"
                 "v1.520/LXGWWenKai-Regular.ttf"])],
     "sha256": "8d6ba638ac9553413354cfaab97637c1cd778444e259441ea1e5f8fb2c697fba"},
    {"id": "smiley", "name": "得意黑", "mb": 5.8,
     "note": "开源 SIL OFL，强对比斜体美术字，很抓眼",
     "files": [("smiley-sans-v2.0.1.zip",
                # GitHub Release 的直链才是 5.8 MB 原 ZIP。ghproxy.net 会把
                # 二进制 Release 改写成 HTML（实测仅 2.5 MB），哈希必然不符；
                # 不要把它放回来，否则用户会先下到假文件再回退。
                ["https://github.com/atelier-anchor/smiley-sans/releases/download/"
                 "v2.0.1/smiley-sans-v2.0.1.zip"])],
     "member": "SmileySans-Oblique.ttf",
     "sha256": "b447d7e781f08bc95c4c9f23ba71ed2b8ebb639aa7184485c71c4ca5afcd25c4"},
]




# 字体下载来源白名单：只信任这些主机，杜绝任意站点拉文件。
# 注意：ghproxy.net / ghfast.top / mirror.ghproxy.com 是 GitHub 代理，
# 它们把 github.com 的真实文件透传出来（URL 形如
# https://ghproxy.net/https://github.com/...），真实目标是 GitHub，故放行。
# 其他任何主机一律拒绝（含裸 http，防降级劫持）。
FONT_HOST_ALLOWLIST = frozenset([
    "cdn.jsdelivr.net",                # jsDelivr（GitHub 官方源镜像）
    "registry.npmmirror.com",          # 阿里 npm 镜像（字体 npm 包的备用源）
    "objects.githubusercontent.com",  # GitHub Release 直链对象存储
    "github.com",                      # 部分 URL 直接走 github.com 原站
    "raw.githubusercontent.com",       # GitHub 原始文件
    "ghproxy.net", "ghfast.top", "mirror.ghproxy.com",  # GitHub 代理
])


def _font_url_allowed(url):
    """字体下载 URL 是否落在白名单内（强制 HTTPS，代理 URL 取真实主机）。"""
    import urllib.parse
    try:
        p = urllib.parse.urlparse(url)
    except Exception:
        return False
    if p.scheme != "https":            # 裸 http 一律拒绝（防降级劫持）
        return False
    host = (p.netloc or "").lower()
    if host in ("ghproxy.net", "ghfast.top", "mirror.ghproxy.com"):
        inner = p.path.lstrip("/")
        try:
            inner_p = urllib.parse.urlparse(inner)
        except Exception:
            return False
        return inner_p.scheme == "https" and inner_p.netloc.lower() in FONT_HOST_ALLOWLIST
    return host in FONT_HOST_ALLOWLIST


def _sha256_file(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _font_payload_sha256(path, preferred_name=""):
    """Hash the font payload, using a ZIP member when the download is an archive."""
    import hashlib
    import zipfile
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist()
                     if n.lower().endswith((".ttf", ".otf"))]
            if not names:
                raise RuntimeError("压缩包内没有 TTF/OTF 字体")
            exact = [n for n in names
                     if os.path.basename(n.replace("\\", "/")).lower()
                     == (preferred_name or "").lower()]
            member = exact[0] if exact else names[0]
            h = hashlib.sha256()
            with z.open(member) as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    h.update(chunk)
            return h.hexdigest()
    return _sha256_file(path)


# 已加载族名 → 字体库条目的匹配关键词（字体厂商命名差异大，用关键词兜住）
FONT_MATCH = {
    "dingtalk": ("dingtalk", "钉钉"),
    "misans": ("misans", "mi sans"),
    "alibaba": ("alibaba", "puhuiti", "普惠"),
    "noto": ("noto", "source han", "思源"),
    "wenkai": ("lxgw", "wenkai", "文楷"),
    "smiley": ("smiley", "得意"),
}


def _font_family_match(family: str, entry_id: str) -> bool:
    f = (family or "").lower()
    return any(k in f for k in FONT_MATCH.get(entry_id, ()))


def _pick_family(families) -> str:
    """从一组族名里挑最合适的字重：Semibold > Bold > Medium > 其它"""
    fams = [f for f in (families or []) if f]
    for pref in ("semibold", "bold", "medium", "regular"):
        for f in fams:
            if pref in f.lower():
                return f
    return fams[0] if fams else ""


def _font_with_fallback(family: str, px: float = 0) -> QFont:
    """构造「首选族 + 缺字回退链」的 QFont。

    只设置单一族名时，Qt 在字形缺失处画方块（tofu），不会自动去别的字体找；
    setFamilies() 才会按顺序逐字回退。首选族排第一，所以外观仍以用户选择为准，
    回退字体只补缺字。
    """
    fam = (family or "").strip()
    families = ([fam] if fam else []) + [f for f in FONT_FALLBACKS if f != fam]
    f = QFont()
    try:
        f.setFamilies(families)
    except Exception:
        f = QFont(fam or FONT_CUR)
    if px:
        f.setPixelSize(max(8, int(round(px))))
    return f


# 中文版 Windows 的字体注册表经常没有韩文/日文补充字体条目，Qt 的
# QFontDatabase.families() 因此看不到 Malgun Gothic —— 哪怕 malgun.ttf 就在
# C:\Windows\Fonts 里。这里按「文件存在才登记」的方式显式补进来，失败静默跳过。
_SYSTEM_FALLBACK_FILES = (
    ("Malgun Gothic", "malgun.ttf"),
    ("Yu Gothic UI", "YuGothR.ttc"),
    ("MS UI Gothic", "msgothic.ttc"),
)


def _register_system_fallback_fonts():
    """把系统里存在、但没进 Qt 字体库的补充字体显式登记进来"""
    try:
        have = set(QFontDatabase.families())
    except Exception:
        return
    win_dir = os.environ.get("WINDIR") or r"C:\Windows"
    for family, filename in _SYSTEM_FALLBACK_FILES:
        if family in have:
            continue
        path = os.path.join(win_dir, "Fonts", filename)
        if not os.path.isfile(path):
            continue
        fams = load_font_file(path)
        if fams:
            have.update(fams)


def _scan_font_files():
    out = []
    for d in (BUNDLED_FONT_DIR, USER_FONT_DIR):
        if not os.path.isdir(d):
            continue
        for root, _dirs, names in os.walk(d):
            for n in names:
                if n.lower().endswith((".ttf", ".otf", ".ttc")):
                    out.append(os.path.join(root, n))
    return sorted(set(out))


_FONT_MAGIC = (b"\x00\x01\x00\x00", b"OTTO", b"ttcf", b"wOFF", b"wOF2")


def _looks_like_font(path: str) -> bool:
    """轻量文件头校验：避免把损坏/伪造的文件喂给 Qt 字体解析器。

    QFontDatabase.addApplicationFont 对坏文件会在 C++ 层直接进程崩溃
    （segfault，Python try 抓不到）。任何落到 fonts/ 目录的坏文件
    （下载截断、zip 解压出错、用户手放）都会让程序一启动就崩。
    只认 TrueType / OpenType(CFF) / TTC / WOFF 的 magic 头即可挡住绝大部分。
    """
    try:
        with open(path, "rb") as f:
            head = f.read(4)
    except OSError:
        return False
    if len(head) < 4:
        return False
    return any(head.startswith(m) for m in _FONT_MAGIC)


def load_font_file(path: str) -> list:
    """加载单个字体文件，返回其中的族名列表

    加载前先校验文件头 magic：坏文件直接跳过，绝不交给 Qt（避免 segfault）。
    """
    if not _looks_like_font(path):
        log("跳过非字体文件（magic 不符）: %s" % os.path.basename(path))
        return []
    try:
        fid = QFontDatabase.addApplicationFont(path)
        if fid < 0:
            return []
        return list(QFontDatabase.applicationFontFamilies(fid))
    except Exception:
        log("字体加载失败 %s:\n%s" % (path, traceback.format_exc()))
        return []


def _load_fonts():
    """扫描字体目录（自带 + 已下载）全部加载；Noto Sans SC 作为默认首选。"""
    global FONT_CUR, FONT_REG, FONT_MED, CUR_BOLD, LOADED_FAMILIES
    _register_system_fallback_fonts()
    loaded = []
    for p in _scan_font_files():
        loaded += load_font_file(p)
    # 去重保序
    seen, fams = set(), []
    for f in loaded:
        if f and f not in seen:
            seen.add(f)
            fams.append(f)
    LOADED_FAMILIES = fams
    if "Noto Sans SC" in fams:
        FONT_CUR, FONT_REG, FONT_MED = "Noto Sans SC", "Noto Sans SC", "Noto Sans SC"
        CUR_BOLD = True
    elif "DingTalk JinBuTi" in fams:
        FONT_CUR, FONT_REG, FONT_MED = ("DingTalk JinBuTi",
                                        "DingTalk JinBuTi",
                                        "DingTalk JinBuTi")
        CUR_BOLD = False
    elif "Alibaba PuHuiTi 3.0" in fams:
        FONT_CUR, FONT_REG, FONT_MED = ("Alibaba PuHuiTi 3.0",
                                        "Alibaba PuHuiTi 3.0",
                                        "Alibaba PuHuiTi 3.0")
        CUR_BOLD = True
    try:
        import lyrics_view
        lyrics_view.reset_ui_font_cache()
    except Exception:
        pass
    return fams


def font_library_state() -> dict:
    """返回 {字体库 id: (是否已下载, 已加载的族名列表)}"""
    installed = set(LOADED_FAMILIES) | set(QFontDatabase.families())
    state = {}
    for ent in FONT_LIBRARY:
        names = [f[0] for f in ent["files"]]
        member = ent.get("member")
        if member:
            names.append(member)
        files = [os.path.join(USER_FONT_DIR, name) for name in names]
        files += [os.path.join(BUNDLED_FONT_DIR, name) for name in names]
        have = any(os.path.exists(p) and os.path.getsize(p) > 1024 for p in files)
        state[ent["id"]] = bool(have)
    return state


def download_font(entry: dict, on_progress=None) -> list:
    """下载并安装字体库条目，返回加载到的族名。on_progress(done, total, name)

    每个文件按「主 CDN → 国内镜像」顺序逐个尝试，主站/镜像整体失败才换下一个镜像；
    已在本地且大小正常的文件直接跳过，不会重复下载。
    """
    import zipfile
    os.makedirs(USER_FONT_DIR, exist_ok=True)
    families = []
    for fname, urls in entry["files"]:
        if isinstance(urls, str):        # 兼容老格式（单地址）
            urls = [urls]
        dst = os.path.join(USER_FONT_DIR, fname)
        expect_sha = entry.get("sha256")
        preferred_member = entry.get("member", "")
        if not (os.path.exists(dst) and os.path.getsize(dst) > 1024):
            tmp = dst + ".part"
            fetched = False
            exc_hint = ""
            for url in urls:
                if not _font_url_allowed(url):
                    exc_hint = "来源不在白名单，已拒绝: %s" % url
                    log("字体来源拒绝 %s (%s)" % (fname, url))
                    continue
                for attempt in range(2):
                    try:
                        req = urllib.request.Request(
                            url, headers={"User-Agent": BROWSER_UA})
                        with urllib.request.urlopen(req, timeout=90) as r:
                            total = int(r.headers.get("Content-Length") or 0)
                            done = 0
                            with open(tmp, "wb") as f:
                                while True:
                                    chunk = r.read(65536)
                                    if not chunk:
                                        break
                                    f.write(chunk)
                                    done += len(chunk)
                                    if on_progress:
                                        on_progress(done, total, entry["name"])
                        payload_sha = _font_payload_sha256(tmp, preferred_member)
                        if expect_sha and payload_sha != expect_sha:
                            raise RuntimeError("sha256 不符")
                        os.replace(tmp, dst)
                        fetched = True
                        break
                    except Exception as ex:
                        exc_hint = "%s: %s" % (url, ex)
                        log("字体镜像失败 %s (%s, attempt %d)" %
                            (fname, url, attempt + 1))
                        try:
                            os.remove(tmp)
                        except OSError:
                            pass
                        if attempt == 0:
                            time.sleep(0.8)
                if fetched:
                    break
            if not fetched:
                raise RuntimeError("字体下载失败：%s" % exc_hint)
        elif expect_sha and _font_payload_sha256(dst, preferred_member) != expect_sha:
            log("已存在的字体 sha256 不符，删除后重下: %s" % fname)
            try:
                os.remove(dst)
            except OSError:
                pass
            return download_font(entry, on_progress=on_progress)
        if fname.lower().endswith(".zip"):    # 压缩包：挑出字体文件解压
            try:
                with zipfile.ZipFile(dst) as z:
                    for zf in z.namelist():
                        if zf.lower().endswith((".ttf", ".otf")):
                            # 路径穿越防护：只取文件名，绝不照抄压缩包内的相对/绝对路径
                            base = os.path.basename(zf.replace("\\", "/"))
                            if not base or base in (".", ".."):
                                continue
                            out = os.path.join(USER_FONT_DIR, base)
                            # Extract to a .part file first. If the archive is
                            # truncated or the write is interrupted, a partial
                            # TTF must never become the final file: the next
                            # click would see size > 1 KB and skip re-download.
                            tmp_out = out + ".part"
                            if os.path.exists(out):
                                families += load_font_file(out)
                                continue
                            with z.open(zf) as src, open(tmp_out, "wb") as fp:
                                written = 0
                                # 解压大小上限：防 zip 炸弹（50 MB 字体足够）
                                while written < 50 * 1024 * 1024:
                                    chunk = src.read(65536)
                                    if not chunk:
                                        break
                                    fp.write(chunk)
                                    written += len(chunk)
                                if written >= 50 * 1024 * 1024:
                                    log("字体解压超上限，丢弃: %s" % zf)
                                    try:
                                        os.remove(tmp_out)
                                    except OSError:
                                        pass
                                    continue
                            if not _looks_like_font(tmp_out):
                                log("解压结果不是有效字体，丢弃: %s" % zf)
                                try:
                                    os.remove(tmp_out)
                                except OSError:
                                    pass
                                continue
                            os.replace(tmp_out, out)
                            families += load_font_file(out)
            except Exception:
                log("字体解压失败:\n" + traceback.format_exc())
        else:
            families += load_font_file(dst)
    return families
