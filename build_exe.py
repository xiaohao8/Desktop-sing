# -*- coding: utf-8 -*-
"""把桌面歌词打包成单文件 exe。

Qt6 / PySide6 需要 PyInstaller 5+（本机系统 Python 自带的是 3.6，太旧），
所以请先建一次带 --system-site-packages 的构建虚拟环境（继承系统 PySide6，不污染系统环境）：

    python -m venv .buildenv --system-site-packages
    .buildenv\\Scripts\\python.exe -m pip install -U "pyinstaller>=6"

之后每次发版只需：
    .buildenv\\Scripts\\python.exe build_exe.py            # 精简（默认）
    .buildenv\\Scripts\\python.exe build_exe.py --full     # 带全部内置字体
    .buildenv\\Scripts\\python.exe build_exe.py --no-font  # 不内置字体，体积最小
    .buildenv\\Scripts\\python.exe build_exe.py --dir      # 产出 onedir 目录版（启动更快）

产物：dist/Desktop-sing-v<版本号>.exe

体积优化要点（2.4.4 起，72.8MB → 40.6MB）：
  · winsdk 精准收集：--collect-all winsdk 会把整个 SDK 拉进来，这里只收 5 个子模块；
  · 排除用不到的 Qt 模块：opengl32sw（19.7MB 软件渲染）、QtQml/Quick/Pdf/OpenGL/Svg 等；
  · 排除 Qt 的 OpenSSL 3（libcrypto-3-x64 + libssl-3-x64 + qopensslbackend）：本项目
    HTTP 全走 urllib（用 Python 自带的 OpenSSL 1.1），QtNetwork 只用来做 QLocalServer
    单实例 IPC，用不到 TLS；
  · 排除 setuptools / pkg_resources / pycparser 等被间接拖进来的打包期依赖；
  · 默认内置 Noto Sans SC + 钉钉进步体（均为免费商用字体）。

各项占用（单文件 exe 内部实际压缩后大小，用 _diag_exe_size.py 量的）：
  winsdk/_winrt.pyd 10.6MB | Qt6Gui 3.75 | Noto Sans SC 17.8 + 钉钉 2.1 | Qt6Widgets 2.81 | Qt6Core 2.63
  QtWidgets.pyd 1.82 | python38 1.78 | QtGui.pyd 1.31 | libcrypto-1_1 1.24 | PYZ 1.55

还能不能再小？（2026-09 实测结论，别再走弯路）
  · _winrt.pyd 10.6MB：winsdk 的投影是**单个**大 .pyd，少收子模块也省不掉它。
    换成 winrt-* 细分命名空间包能降到两三 MB，但那些包要求 Python ≥ 3.9，
    本机运行时就 3.8.6 —— 不升级 Python 就没得谈。
  · Noto Sans SC（17.8MB）：可变字体，**不要做子集**，否则生僻字缺字。
    压到 1.65MB，但缺字时 Qt 不会回退到系统字体，而是**一个像素都不画** ——
    歌词里的生僻字（如「龘」）会直接凭空消失，比出豆腐块还糟。
    所以只有两个选项：整个带上（默认），或者 --no-font 整个不带。
  · 保留全部字形、只丢 GPOS/GSUB 等布局表：只省 0.47MB，却会伤到拉丁文的字距
    连字，不划算，未采用。
"""
import os
import re
import shutil
import subprocess
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(BASE, "lyrics_overlay.py")
NAME = "Desktop-sing"

# 只用得到的 Windows SDK 子模块（--collect-all winsdk 会把整个 SDK 40+MB 全拉进来）
WINSDK_NEEDED = [
    "winsdk.windows.media.control",
    "winsdk.windows.storage.streams",
    "winsdk.windows.foundation",
    "winsdk.windows.foundation.collections",
    "winsdk.windows.storage",
]

# 用不到的 Qt 模块（省下 opengl32sw 19.7MB + QtQml/Quick/Pdf/OpenGL/Svg 等约 20MB）
QT_EXCLUDE = [
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtQuickControls2",
    "PySide6.QtPdf", "PySide6.QtPdfWidgets",
    "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets",
    "PySide6.QtSvg", "PySide6.QtSvgWidgets",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.Qt3DInput", "PySide6.Qt3DLogic",
    "PySide6.Qt3DAnimation", "PySide6.Qt3DExtras",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtWebChannel",
    "PySide6.QtWebSockets", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets",
    "PySide6.QtVirtualKeyboard", "PySide6.QtDesigner", "PySide6.QtHelp",
    "PySide6.QtTest", "PySide6.QtUiTools", "PySide6.QtPrintSupport",
    "PySide6.QtSql", "PySide6.QtConcurrent", "PySide6.QtScxml",
    "PySide6.QtStateMachine", "PySide6.QtSpatialAudio", "PySide6.QtTextToSpeech",
    # v2.0.1：单实例信标改用 Win32 命名互斥锁，QtNetwork 全族不再需要
    "PySide6.QtNetwork",
]

# 用不到的 Qt 二进制（按文件名后缀筛）：软件渲染器 opengl32sw 19.7MB 是最大单项；
# Qml/Quick/Pdf/OpenGL/Svg/VirtualKeyboard 都是我们完全不碰的模块。
QT_DROP_DLL = (
    "opengl32sw.dll",
    "Qt6Quick.dll", "Qt6QuickControls2.dll", "Qt6QuickWidgets.dll", "Qt6Quick3D.dll",
    "Qt6Quick3DCore.dll", "Qt6Quick3DRender.dll", "Qt6Quick3DUtils.dll", "Qt6Quick3DAssetImport.dll",
    "Qt6QuickShapes.dll", "Qt6QuickParticles.dll", "Qt6QuickEffects.dll", "Qt6QuickLayouts.dll",
    "Qt6Qml.dll", "Qt6QmlModels.dll", "Qt6QmlCore.dll", "Qt6QmlWorkerScript.dll", "Qt6QmlNetwork.dll",
    "Qt6QmlXmlListModel.dll", "Qt6QmlLocalStorage.dll", "Qt6QmlCompiler.dll", "Qt6QmlMeta.dll",
    "Qt6Pdf.dll", "Qt6PdfWidgets.dll", "Qt6PdfQuick.dll",
    "Qt6OpenGL.dll", "Qt6OpenGLWidgets.dll", "Qt6Svg.dll", "Qt6SvgWidgets.dll",
    "Qt6VirtualKeyboard.dll", "Qt6Charts.dll", "Qt6ChartsQml.dll", "Qt6DataVisualization.dll",
    "Qt6DataVisualizationQml.dll", "Qt6Multimedia.dll", "Qt6MultimediaWidgets.dll",
    "Qt6MultimediaQuick.dll", "Qt6WebEngineCore.dll", "Qt6WebEngineWidgets.dll", "Qt6WebEngineQuick.dll",
    "Qt6WebSockets.dll", "Qt6WebChannel.dll", "Qt63DCore.dll", "Qt63DRender.dll", "Qt63DInput.dll",
    "Qt63DLogic.dll", "Qt63DAnimation.dll", "Qt63DExtras.dll", "Qt63DQuick.dll",
    "Qt6Sql.dll", "Qt6Test.dll", "Qt6Designer.dll", "Qt6Help.dll", "Qt6PrintSupport.dll",
    "Qt6Concurrent.dll", "Qt6Scxml.dll", "Qt6StateMachine.dll", "Qt6SpatialAudio.dll",
    "Qt6TextToSpeech.dll", "Qt6SerialPort.dll", "Qt6ShaderTools.dll", "Qt6DBus.dll",
    "Qt6Nfc.dll", "Qt6Positioning.dll", "Qt6PositioningQuick.dll", "Qt6RemoteObjects.dll",
    "Qt6Sensors.dll", "Qt6Bluetooth.dll", "Qt6Bodymovin.dll", "Qt6 Labs*.dll",
    # Qt 的 OpenSSL 3：本项目 HTTP 走 urllib（Python 自带 OpenSSL 1.1），
    # QtNetwork 只用来起 QLocalServer 做单实例 IPC，不需要 TLS 后端。
    "libcrypto-3-x64.dll", "libssl-3-x64.dll",
    # v2.0.1：QtNetwork 已不再被引用（见 QT_EXCLUDE 注释）
    "Qt6Network.dll", "QtNetwork.pyd",
    # Qt 6.8+ 的 PySide6 wheel 会把 ICU 一起收进来。应用目录里的 icuuc.dll
    # 会遮蔽 Windows 自带的 System32\icuuc.dll，而 Qt 的 ICU 数据文件版本
    # 与系统 ICU 对不上时，QtCore 会在导入阶段直接报「找不到指定的程序」。
    # 本程序只用 Qt 的基础排版，不依赖随包 ICU，统一交给 Windows 系统 ICU。
    "icuuc.dll", "icudt*.dll", "icuin.dll",
)
# 平台插件只留 qwindows（Windows 原生）；图像格式留常用的 jpeg/png/gif/webp；
# imageformats 里其余的、以及全部 Qt 自带翻译（我们不用 QTranslator）都不要。
QT_DROP_PLUGIN = (
    "platforms/qdirect2d.dll", "platforms/qminimal.dll", "platforms/qoffscreen.dll",
    "imageformats/qtiff.dll", "imageformats/qicns.dll", "imageformats/qico.dll",
    "imageformats/qtga.dll", "imageformats/qwbmp.dll", "imageformats/qpdf.dll",
    "imageformats/qsvg.dll", "iconengines/qsvgicon.dll",
    "virtualkeyboard/qtvirtualkeyboardplugin.dll",
    "tls/qopensslbackend.dll",        # 走 urllib，不做 Qt 的 HTTPS
    # v2.0.0 补剔（实测 2.0.0 布局里仍然混进来的）：
    "tls/qcertonlybackend.dll",       # Qt TLS 后端之二：本项目完全不走 Qt TLS
    "tls/qschannelbackend.dll",       # Qt TLS 后端之三：同上（QLocalServer 不需要）
    "networkinformation/qnetworklistmanager.dll",   # QNetworkInformation 插件，未用
    "platforminputcontexts/qtvirtualkeyboardplugin.dll",  # 虚拟键盘输入上下文（与
        # virtualkeyboard/ 那个不同路径，之前漏剔）
    "generic/qtuiotouchplugin.dll",   # TUIo 触摸网关：桌面鼠标场景用不到
)

# 整目录剔除（按 TOC 路径前缀）：pywin32 残留。本项目完全不用 pywin32
# （build_exe.py 已排除 win32* 全族模块），这两个文件是 PyInstaller 分析期
# 自己拖进来的（win32wnet 是它构建期的依赖），冻结后没有运行时会用到。
DROP_PREFIX = ("win32/",
               # Windows API Set 桩 DLL（api-ms-win-*，约 39 个 / 1MB）：只是转发到
               # ucrtbase / kernelbase 的重定向层，Win8.1+ 加载器原生解析 apiset 名，
               # 物理文件只有 Win7/8 需要。本程序声明支持 Win10/11（Python 3.12
               # 运行时本身也不支持 Win8.1-），可安全剔除。
               "api-ms-")

# 被 hook 间接拖进来的打包期依赖（运行时用不到）
PKG_EXCLUDE = [
    "setuptools", "pkg_resources", "pycparser", "pydoc_data",
    "doctest", "unittest", "lib2to3", "tkinter",
]


def _disable_upx(txt: str):
    """把 spec 里的 upx=True 全部改成 False（返回新文本，无匹配时原样返回）。

    makespec 生成的 spec 默认 upx=True，命令行的 --noupx 不会写进 spec。
    UPX 加壳后的 PE 是杀软启发式的高风险特征，这里从源头关掉。
    """
    n = len(re.findall(r"^\s*upx=True", txt, re.M))
    if not n:
        return txt
    print("  + spec 已关闭 UPX 加壳（%d 处）" % n)
    return re.sub(r"^(\s*)upx=True", r"\1upx=False", txt, flags=re.M)


def patch_spec(spec_path: str):
    """在 Analysis 之后插入裁剪逻辑：去掉用不到的 Qt 二进制 / 插件 / 翻译文件"""
    txt = open(spec_path, encoding="utf-8").read()
    # 关 UPX 不依赖裁剪是否已注入：已注入过也要保证 upx=False 落到盘上
    txt = _disable_upx(txt)
    if "_slim_toc" in txt:
        open(spec_path, "w", encoding="utf-8").write(txt)
        return
    inject = (
        "\n"
        "# ---- build_exe.py 注入：裁掉用不到的 Qt 二进制，减小体积 ----\n"
        "import fnmatch\n"
        "_DROP_EXACT = %r\n"
        "_DROP_SUFFIX = %r\n"
        "_DROP_PREFIX = %r\n"
        "\n"
        "\n"
        "def _slim_toc(toc):\n"
        "    out = []\n"
        "    for e in toc:\n"
        "        n = (e[0] or '').replace('\\\\', '/')\n"
        "        low = n.lower()\n"
        "        if low.endswith('.qm'):            # Qt 自带翻译：未主动加载 QTranslator，用不到\n"
        "            continue\n"
        "        if any(low.startswith(p) for p in _DROP_PREFIX):\n"
        "            continue\n"
        "        if any((fnmatch.fnmatch(low, '*' + d.lower()) if '*' in d\n"
        "                else low.endswith(d.lower())) for d in _DROP_EXACT):\n"
        "            continue\n"
        "        if any(d.lower() in low for d in _DROP_SUFFIX):\n"
        "            continue\n"
        "        out.append(e)\n"
        "    return out\n"
        "\n"
        "\n"
        "a.binaries = _slim_toc(a.binaries)\n"
        "a.datas = _slim_toc(a.datas)\n"
        "# ---- 注入结束 ----\n"
        "\n"
    ) % (tuple(QT_DROP_DLL), tuple(QT_DROP_PLUGIN), tuple(DROP_PREFIX))
    if "pyz = PYZ(" not in txt:
        print("  ! spec 结构异常，跳过裁剪")
        return
    txt = txt.replace("pyz = PYZ(", inject + "pyz = PYZ(", 1)
    open(spec_path, "w", encoding="utf-8").write(txt)
    print("  + spec 已注入 Qt 二进制裁剪（%d 条规则）"
          % (len(QT_DROP_DLL) + len(QT_DROP_PLUGIN) + len(DROP_PREFIX)))


def app_version() -> str:
    src = open(SRC, encoding="utf-8").read()
    m = re.search(r'^APP_VERSION\s*=\s*["\']([^"\']+)', src, re.M)
    return m.group(1) if m else "0.0.0"


def has(mod: str) -> bool:
    try:
        __import__(mod)
        return True
    except Exception:
        return False


def slim_build_dir():
    """把上次的 build/<NAME> 改名挪到 build/archive/（代替 --clean）。

    这里只改名、不删除：既避免 --clean / shutil.rmtree 覆盖旧缓存时的竞态，
    也保留历史构建缓存便于回溯。build/archive/ 攒多了可以手动整个删掉，不影响构建。
    """
    import time
    bdir = os.path.join(BASE, "build", NAME)
    if not os.path.isdir(bdir):
        return
    arc = os.path.join(BASE, "build", "archive")
    if not os.path.isdir(arc):
        os.makedirs(arc)
    dst = unique_path(os.path.join(arc, NAME + "_" + time.strftime("%m%d%H%M%S")))
    os.rename(bdir, dst)
    print("  已挪开上次构建缓存 -> build\\archive\\%s" % os.path.basename(dst))


def copy_uninstall_bat(dest_dir: str):
    """把卸载脚本放进程序目录（与 exe 同层），方便免安装用户直接卸载。"""
    bat = os.path.join(BASE, "卸载桌面歌词.bat")
    if os.path.isfile(bat) and os.path.isdir(dest_dir):
        shutil.copy2(bat, os.path.join(dest_dir, os.path.basename(bat)))
        print("  + 附带卸载脚本 卸载桌面歌词.bat")


def copy_watchdog(dest_dir: str):
    """把原生保活守护进程放进程序目录（源码 tools/watchdog.c 编译产物）。

    watchdog.exe 常驻内存 ~1-2MB，替代「再跑一份完整 Qt 应用当监工」的
    Python 版（~55MB）。产物不存在时只警告不失败 —— 主程序会自动回落
    Python 版守护进程，功能不缺、只是内存占用大。
    """
    wd = os.path.join(BASE, "tools", "watchdog.exe")
    if os.path.isfile(wd) and os.path.isdir(dest_dir):
        shutil.copy2(wd, os.path.join(dest_dir, "watchdog.exe"))
        print("  + 附带原生守护进程 watchdog.exe (%.0f KB)"
              % (os.path.getsize(wd) / 1024.0))
    else:
        print("  ! 未找到 tools\\watchdog.exe，保活将回落 Python 版（内存占用大）")


def unique_path(path: str) -> str:
    """给已存在的路径拼一个不冲突的名字（只改名归档、不删除）"""
    import time
    if not os.path.exists(path):
        return path
    return "%s.%s" % (path, time.strftime("%m%d%H%M%S"))


def archive_old_dist(keep_ver: str):
    """把 dist 里的历史产物挪进 dist/archive/，只留当前版本。

    单文件 exe 一个就几十 MB，来回打包几次 dist 就上 GB 了；这里不删文件，
    只是移进归档子目录，需要旧版本还能找回来。
    """
    dist = os.path.join(BASE, "dist")
    if not os.path.isdir(dist):
        return
    arc = os.path.join(dist, "archive")
    moved = []
    for f in sorted(os.listdir(dist)):
        fp = os.path.join(dist, f)
        if not os.path.isfile(fp):
            continue
        low = f.lower()
        is_ver = low.startswith(NAME.lower() + "-v") and low.endswith(".exe")
        if is_ver and ("-v%s" % keep_ver).lower() in low:
            continue                       # 当前版本留着
        if is_ver or low.startswith(NAME.lower() + ".old"):
            if not os.path.isdir(arc):
                os.makedirs(arc)
            dst = unique_path(os.path.join(arc, f))
            os.rename(fp, dst)
            moved.append((f, os.path.getsize(dst) / 1048576.0))
    if moved:
        print("  + 已归档 %d 个历史产物 -> dist\\archive\\ (%.1f MB)"
              % (len(moved), sum(m for _, m in moved)))


def _version_file(ver: str):
    """按 APP_VERSION 动态生成 PyInstaller 版本资源文件，返回其路径。

    version_info.txt 模板里的 filevers/prodvers/FileVersion/ProductVersion
    原来写死 2.0.0.0——升版本后 exe「属性」里永远是旧号，与商店包名、
    update.json 三处口径不一致。改为构建时替换；顺带让每次构建的 exe
    哈希随版本变化（防报毒：AV 对哈希/模糊哈希命中的家族版本会失效一次）。
    模板缺失或替换失败时返回 None（不传 --version-file，构建继续）。
    """
    tpl_path = os.path.join(BASE, "version_info.txt")
    if not os.path.isfile(tpl_path):
        print("  ! 缺少 version_info.txt 模板，exe 将没有版本信息资源（更易被误报）")
        return None
    parts = ver.split(".")
    while len(parts) < 4:
        parts.append("0")
    nums = ", ".join(parts[:4])
    ver_full = ".".join(parts[:4])
    try:
        with open(tpl_path, encoding="utf-8") as f:
            txt = f.read()
        # 用正则按字段名替换，不依赖模板里的具体旧值：旧写法只匹配字面量
        # "(2, 0, 0, 0)" / "'2.0.0.0'"，模板一旦被人手改过（2.0.1 就改过），
        # 替换会静默失配，产物版本资源永远停在模板旧值上。
        txt = re.sub(r"filevers=\([\d,\s]*\)", "filevers=(%s)" % nums, txt)
        txt = re.sub(r"prodvers=\([\d,\s]*\)", "prodvers=(%s)" % nums, txt)
        txt = re.sub(r"('FileVersion',\s*)'\d[\d.]*'", r"\g<1>'%s'" % ver_full, txt)
        txt = re.sub(r"('ProductVersion',\s*)'\d[\d.]*'", r"\g<1>'%s'" % ver_full, txt)
        out = os.path.join(BASE, "build", "version_info.gen.txt")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            f.write(txt)
        print("  + 版本资源已按 APP_VERSION 生成: %s" % ver_full)
        return out
    except OSError as ex:
        print("  ! 版本资源生成失败（%s），退回静态模板" % ex)
        return tpl_path if os.path.isfile(tpl_path) else None


def run_com_audit():
    """构建前先跑 COM/WinRT 隔离静态审计（2026-11-13 商店版挂死事故的门禁）。"""
    import subprocess
    audit_py = os.path.join(BASE, "tools", "audit_com_isolation.py")
    r = subprocess.run([sys.executable, "-I", audit_py],
                       capture_output=True, encoding="utf-8", errors="ignore")
    for line in ((r.stdout or "") + (r.stderr or "")).strip().splitlines():
        # GBK 控制台遇到审计输出里的特殊符号会抛 UnicodeEncodeError，构建
        # 还没开始就被日志编码打断。替换不可编码字符，审计结果本身不受影响。
        safe = line.encode(sys.stdout.encoding or "utf-8",
                           errors="replace").decode(sys.stdout.encoding or "utf-8")
        print("  [审计] " + safe)
    if r.returncode != 0:
        raise SystemExit("COM 隔离审计未通过：禁止打包（详见 tools/audit_com_isolation.py）")


def main() -> int:
    run_com_audit()
    full_fonts = "--full" in sys.argv
    no_font = "--no-font" in sys.argv
    onedir = "--dir" in sys.argv
    ver = app_version()
    # 变体加后缀，免得「默认档」与「最小档」互相覆盖同名产物（都是 v2.4.15 会撞车）
    tag = "-lite" if no_font else ("-full" if full_fonts else "")
    print("== 桌面歌词打包 ==\n版本: %s" % ver)
    print("打包器: %s" % sys.executable)
    print("模式: %s / 字体: %s\n" % ("onedir" if onedir else "onefile",
                                  "不内置" if no_font else
                                  ("全字重" if full_fonts else "仅 Regular")))

    cmd = [sys.executable, "-m", "PyInstaller",
           "--noconfirm", "--clean",
           "--onedir" if onedir else "--onefile",
           "--noconsole",
           "--name", NAME,
           "--paths", BASE,
           # 不加壳：UPX 压缩过的 PE 是杀软启发式的高风险特征，省下的那点体积
           # 远不如「不被误报」值钱。本机 PATH 里没有 upx 时它本来也不会生效，
           # 但换机器/装了 upx 后就会静默开启，所以显式关掉。
           "--noupx"]

    # 防报毒基础三件套：真实图标 + 完整版本信息资源（详见 version_info.txt）。
    # 杀软启发式对「无图标、无版本信息」的 PyInstaller 产物最敏感。
    # 版本号不再用写死的模板值，按 APP_VERSION 动态生成（见 _version_file）。
    ico = os.path.join(BASE, "icon.ico")
    vinfo = _version_file(ver)
    if os.path.isfile(ico):
        cmd += ["--icon", ico]
    if vinfo:
        cmd += ["--version-file", vinfo]

    # 应用图标 PNG（托盘/窗口图标与 exe 图标同源；make_app_icon 运行时加载）
    icon_png = os.path.join(BASE, "icon.png")
    if os.path.isfile(icon_png):
        cmd += ["--add-data", icon_png + os.pathsep + "."]
        print("  + 内置应用图标 icon.png")

    # DawnUI 全量组件库（设置页「界面实验室」用系统浏览器打开）
    dawnui = os.path.join(BASE, "assets", "dawnui")
    if os.path.isdir(dawnui):
        cmd += ["--add-data", dawnui + os.pathsep + "dawnui"]
        print("  + 内置 DawnUI 组件库 assets/dawnui")

    # 新应用层：lyrics_overlay 在 main() 内延迟导入 app.bootstrap，
    # 显式收集整个 app 包，避免冻结包启动时报 ModuleNotFoundError。
    cmd += ["--collect-submodules", "app"]
    print("  + 收集应用框架 app/")

    # 内置字体目录（打包后作兜底，用户下载的字体在 %APPDATA% 下）
    fonts = os.path.join(BASE, "fonts")
    # 构建期字体合规：命中微软雅黑 / Segoe UI / MiSans 直接中止构建。
    from font_compliance import FontCompliance
    _bad_fonts = FontCompliance.scan_package(fonts) if os.path.isdir(fonts) else []
    if _bad_fonts:
        raise SystemExit("构建中止：fonts/ 含受限字体：\n" + "\n".join(_bad_fonts))
    if no_font:
        # 体积最小档：不内置字体，默认使用系统已有的 Noto 字体；不打包任何
        # 版权有争议的字体。需要离线字体请用默认档（内置 Noto + 钉钉）。
        print("  + 不内置字体：仅使用系统已有字体")
    elif os.path.isdir(fonts):
        if full_fonts:
            cmd += ["--add-data", fonts + os.pathsep + "fonts"]
        else:
            # fonts/ 目录只保留可打包的免费字体（Noto Sans SC / 钉钉进步体）；
            # Noto 是可变字体，文件名不含 Regular，必须整目录收录。
            keep = [f for f in sorted(os.listdir(fonts))
                    if f.lower().endswith((".ttf", ".otf", ".ttc", ".txt"))]
            # 用系统临时目录：每次都是干净的新目录，免去 rmtree
            import tempfile
            tmp = tempfile.mkdtemp(prefix="dl_fonts_")
            for f in keep:
                shutil.copy2(os.path.join(fonts, f), os.path.join(tmp, f))
            src_dir = tmp if keep else fonts
            cmd += ["--add-data", src_dir + os.pathsep + "fonts"]
            print("  + 内置字体(%s): %s" % ("精简" if keep else "回退全量",
                                       ", ".join(keep) if keep else "全目录"))

    # 本项目完全不用 pywin32；本机 pywin32 装残了（缺 pywintypes38.dll），
    # PyInstaller 的 pythoncom hook 会因此直接崩，故整族排除。
    for mod in ("win32com", "pythoncom", "pywintypes", "win32api", "win32con",
                "win32gui", "win32event", "win32file", "win32process",
                "win32security", "win32service", "adodbapi", "isapi"):
        cmd += ["--exclude-module", mod]

    for mod in QT_EXCLUDE + PKG_EXCLUDE:
        cmd += ["--exclude-module", mod]

    # SMTC 媒体监听后端：Python<3.12 用 winsdk，>=3.12 用 winrt
    if has("winsdk"):
        for sub in WINSDK_NEEDED:
            cmd += ["--collect-submodules", sub]
    elif has("winrt"):
        # winrt-* 的投影模块会**延迟导入**依赖命名空间（foundation / foundation.collections /
        # storage），PyInstaller 静态分析看不见，必须显式收集齐——少一个就在运行时报
        # ModuleNotFoundError（2.0.1 实测：只收 control + streams 时缺 winrt.windows.foundation）。
        cmd += ["--collect-submodules", "winrt.windows.media.control",
                "--collect-submodules", "winrt.windows.storage.streams",
                "--collect-submodules", "winrt.windows.foundation",
                "--collect-submodules", "winrt.windows.foundation.collections",
                "--collect-submodules", "winrt.windows.storage"]
        print("  + 精准收集 winrt（5 个命名空间）")

    if has("Crypto"):
        cmd += ["--hidden-import", "Crypto"]   # pycryptodome，网易云歌词接口用
        print("  + 收集 Crypto")

    # ctypes.wintypes 必须显式声明：源码里是 `ctypes.wintypes.MSG()` 这种**属性访问**，
    # PyInstaller 静态分析只认 `import ctypes.wintypes`，扫不到就在冻结包里彻底缺失。
    # 后果（2026-11-14 真机实测）：GlobalHotkeys 的线程建 MSG 时抛 AttributeError
    # 立即退出，线程级热键被系统释放 → 打包版全局快捷键**全部失效**，且源码跑正常、
    # 打包后才坏，极难定位。这里不用 has() 兜底：它属于标准库，缺了就是构建环境坏了。
    cmd += ["--hidden-import", "ctypes.wintypes"]
    print("  + 收集 ctypes.wintypes（全局快捷键必需）")

    cmd.append(SRC)

    # PyInstaller 覆盖旧产物时会对 dist/Desktop-sing.exe（onefile）做 os.remove、
    # 对 dist/Desktop-sing/（onedir 的 COLLECT）做 shutil.rmtree。若旧产物正被占用
    # 或删除被拦截，构建会直接失败（报 "Some operations were aborted"）。
    # 统一先把旧产物改名挪开，绕开删除。（onedir 只在第二次打包时才会踩到，容易漏。）
    if onedir:
        ddir = os.path.join(BASE, "dist", NAME)
        if os.path.isdir(ddir):
            arc = os.path.join(BASE, "dist", "archive")
            if not os.path.isdir(arc):
                os.makedirs(arc)
            trash = unique_path(os.path.join(arc, NAME + ".prev"))
            os.rename(ddir, trash)
            print("  已挪开旧目录产物 -> %s" % trash)
    else:
        old = os.path.join(BASE, "dist", NAME + ".exe")
        if os.path.isfile(old):
            arc = os.path.join(BASE, "dist", "archive")
            if not os.path.isdir(arc):
                os.makedirs(arc)
            trash = unique_path(os.path.join(arc, NAME + ".prev.exe"))
            os.rename(old, trash)
            print("  已挪开旧产物 -> %s" % trash)

    # ---------------------------------------------------------------
    # --exclude-module 只能去掉 PySide6 的 .pyd 绑定，Qt 的 DLL 是 hook
    # 按目录整包收进来的（opengl32sw 19.7MB、QtQml/Quick/Pdf 等）。所以先
    # 生成 spec，再在 Analysis 之后把用不到的二进制/插件筛掉，最后按 spec 构建。
    # ---------------------------------------------------------------
    spec_path = os.path.join(BASE, NAME + ".spec")
    # 注意：PyInstaller 的 console-script 包装器（pyi-makespec.exe）在部分环境下会
    # **静默失败** —— 退出码 1、没有任何输出。一旦中招，整条「生成 spec → 注入 Qt
    # 裁剪 → 按 spec 构建」的链路会被跳过，退回不带裁剪的直接打包，产出的 exe 会
    # 大出十几 MB（Qml/Quick/Pdf/opengl32sw 全都在）。所以优先用模块方式调用。
    spec_args = [a for a in cmd[3:] if a not in ("--noconfirm", "--clean", "-y")]
    makers = (
        [sys.executable, "-m", "PyInstaller.utils.cliutils.makespec"],
        [os.path.join(os.path.dirname(sys.executable), "pyi-makespec.exe")],
    )
    made = False
    for tool in makers:
        r = subprocess.run(tool + ["--specpath", BASE] + spec_args, cwd=BASE)
        if r.returncode == 0 and os.path.isfile(spec_path):
            made = True
            break
        print("  ! %s 生成 spec 失败（exit=%d），换下一种调用方式"
              % (tool[-1] if isinstance(tool[-1], str) else tool[1], r.returncode))
    if made:
        patch_spec(spec_path)
        # 不用 --clean（会删除整棵 build 目录），改用「改名挪开 build 目录」达到同样效果
        slim_build_dir()
        r = subprocess.run([sys.executable, "-m", "PyInstaller",
                            "--noconfirm", spec_path], cwd=BASE)
    else:
        print("\n[失败] 生成 spec 失败，退回直接打包（不裁剪 Qt DLL，产物会大十几 MB！）")
        r = subprocess.run(cmd, cwd=BASE)
    if r.returncode != 0:
        print("\n[失败] PyInstaller 返回 %d" % r.returncode)
        return r.returncode

    # onedir 的产物在 dist/<NAME>/<NAME>.exe，不是 dist/<NAME>.exe（这里以前只认 onefile 的路径，
    # 导致 --dir 明明构建成功却被判为「未找到产物」）
    exe = (os.path.join(BASE, "dist", NAME, NAME + ".exe") if onedir
           else os.path.join(BASE, "dist", NAME + ".exe"))
    if not os.path.isfile(exe):
        # 区分「构建本身没产出」与「产出后被杀软实时防护删除」：
        # onedir 下 _internal 完整而主 exe 消失，是 Defender 秒删未签名
        # PyInstaller exe 的典型现场（2026-10-03 实测：云端判定升级后
        # 新哈希落盘即删，旧哈希因判定缓存幸存）。
        internal = os.path.join(BASE, "dist", NAME, "_internal")
        if onedir and os.path.isdir(internal) and os.listdir(internal):
            print(
                "\n[失败] PyInstaller 已产出主 exe，但落盘后被杀软实时防护删除"
                "（_internal 完整而 %s 消失）。\n"
                "  处理：按 store/fp-submission/README-误报申诉.md 给本项目目录加"
                " Defender 排除（管理员 PowerShell），然后重跑本脚本。\n"
                "  示例：Add-MpPreference -ExclusionPath '%s'" % (exe, BASE)
            )
        else:
            print("\n[失败] 未找到产物 %s" % exe)
        return 1

    if onedir:
        out = os.path.join(BASE, "dist", "%s-v%s%s" % (NAME, ver, tag))
        if os.path.isdir(out):
            # 同名目标已存在：只改名挪进 archive，不直接删除
            arc = os.path.join(BASE, "dist", "archive")
            if not os.path.isdir(arc):
                os.makedirs(arc)
            os.rename(out, unique_path(os.path.join(arc, os.path.basename(out) + ".prev")))
        os.rename(os.path.join(BASE, "dist", NAME), out)
        copy_uninstall_bat(out)
        copy_watchdog(out)
        total = sum(os.path.getsize(os.path.join(dp, f))
                    for dp, _, fs in os.walk(out) for f in fs)
        print("\n[完成] %s\\  (%.1f MB)" % (out, total / 1048576.0))
        return 0

    out = os.path.join(BASE, "dist", "%s-v%s%s.exe" % (NAME, ver, tag))
    shutil.copy2(exe, out)
    copy_uninstall_bat(os.path.dirname(out))   # 单文件版：把卸载脚本放同目录
    archive_old_dist(ver)
    print("\n[完成] %s  (%.1f MB)" % (out, os.path.getsize(out) / 1048576.0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
