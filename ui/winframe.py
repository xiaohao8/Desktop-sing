"""Windows 系统集成小件：原生窗口语义补齐 + 系统设置页跳转。

Qt.FramelessWindowHint 会把窗口做成 WS_POPUP，且不带 WS_MINIMIZEBOX /
WS_SYSMENU。资源管理器据此认为「这窗口不能最小化、也没有系统菜单」，
于是任务栏按钮点了不缩、右键也没有还原/最小化/关闭 —— 用户看到的就是
「关不掉也打不开」。这里只补样式位，不加 WS_CAPTION / WS_THICKFRAME，
所以自绘标题栏和圆角外观完全不变（实测补位前后截图逐像素一致）。
"""
import sys

GWL_STYLE = -16
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
WS_SYSMENU = 0x00080000
# SWP_NOSIZE|SWP_NOMOVE|SWP_NOZORDER|SWP_NOACTIVATE|SWP_FRAMECHANGED
_SWP_FLAGS = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020


def enable_taskbar_controls(widget) -> bool:
    """给已创建原生句柄的窗口补上最小化/系统菜单能力；非 Windows 直接跳过。

    必须在窗口 show() 之后调用：那时 HWND 才存在。重复调用无副作用。
    """
    if not sys.platform.startswith("win"):
        return False
    try:
        import ctypes
        hwnd = int(widget.winId())
        if not hwnd:
            return False
        user32 = ctypes.windll.user32
        user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        user32.SetWindowLongPtrW.argtypes = (
            ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t)
        style = user32.GetWindowLongPtrW(ctypes.c_void_p(hwnd), GWL_STYLE)
        want = style | WS_MINIMIZEBOX | WS_MAXIMIZEBOX | WS_SYSMENU
        if want == style:
            return True
        user32.SetWindowLongPtrW(ctypes.c_void_p(hwnd), GWL_STYLE, want)
        # 样式改完必须让系统重算非客户区，否则任务栏仍按旧样式判断
        user32.SetWindowPos(ctypes.c_void_p(hwnd), None, 0, 0, 0, 0, _SWP_FLAGS)
        return True
    except Exception:
        return False


def open_startup_settings() -> bool:
    """打开系统「启动应用」页；ms-settings: 未注册时退回设置主页，不静默失败。

    商店版的开机自启开关在系统设置里；精简版 Windows 上 ms-settings:
    协议可能没注册，openUrl 直接返回 False，点了就像没反应。
    """
    if not sys.platform.startswith("win"):
        return False
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    for uri in ("ms-settings:startupapps", "ms-settings:"):
        if QDesktopServices.openUrl(QUrl(uri)):
            return True
    return False
