"""热键相对 seek：给「不接受系统跳转、但支持快进/快退快捷键」的播放器兜底。

为什么需要
----------
QQ 音乐的 SMTC seek 假成功、进度条点击也拿不到可靠坐标（实测被窗口遮挡 /
合成输入被忽略）。但很多播放器在**自己窗口聚焦**时支持「快进 N 秒 / 快退 N 秒」
快捷键。这条路不碰坐标、不读内存，只发按键，风险面小得多。

安全边界
--------
1. **默认关闭**：必须在 config 里显式给出 `hotkey_seek` 配置才会启用。
2. **只发给前台**：发送前确认目标播放器窗口在前台；否则放弃，绝不把按键
   打到用户正在输入的别的窗口里。
3. **有上限**：单次最多按 `max_presses` 下，避免目标算错时疯狂发键。
4. 这是**近似跳转**（按步长离散逼近），不保证精确到 0.1 秒；调用方要据此
   提示用户，不能谎称已精确跳转。

纯逻辑（plan / parse_combo）不依赖任何 Win32，可完整单测。
"""
import ctypes
import ctypes.wintypes as wt

MAX_PRESSES = 120

# 常见按键名 → 虚拟键码
_VK = {
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "space": 0x20, "home": 0x24, "end": 0x23,
    "pgup": 0x21, "pgdn": 0x22,
    "ctrl": 0x11, "shift": 0x10, "alt": 0x12,
}
for _c in "abcdefghijklmnopqrstuvwxyz":
    _VK[_c] = ord(_c.upper())
for _d in range(10):
    _VK[str(_d)] = ord("0") + _d


def parse_combo(text):
    """'ctrl+right' → (修饰键集合, 主键码)。无法识别返回 (None, None)。"""
    if not text:
        return None, None
    parts = [p.strip().lower() for p in str(text).split("+") if p.strip()]
    if not parts:
        return None, None
    mods, main = set(), None
    for p in parts:
        vk = _VK.get(p)
        if vk is None:
            return None, None
        if p in ("ctrl", "shift", "alt"):
            mods.add(p)
        else:
            main = vk
    if main is None:
        return None, None
    return mods, main


def plan(current, target, step, max_presses=MAX_PRESSES):
    """算出该怎么逼近：返回 (direction, presses)。direction ∈ forward/backward/none。"""
    try:
        delta = float(target) - float(current)
        step = float(step)
    except (TypeError, ValueError):
        return "none", 0
    if step <= 0:
        return "none", 0
    if abs(delta) < step / 2.0:
        return "none", 0
    presses = int(round(abs(delta) / step))
    if presses < 1:
        presses = 1
    return ("forward" if delta > 0 else "backward"), min(presses, max_presses)


# --------------------------------------------------------------------------
# 以下需要真实桌面：发按键
# --------------------------------------------------------------------------

def _send_once(mods, main_vk):
    u = ctypes.windll.user32
    _MOD = {"ctrl": 0x0002, "alt": 0x0001, "shift": 0x0004}
    scan = u.MapVirtualKeyW(main_vk, 0)
    extra = 0
    for m in mods:
        extra |= _MOD[m]
    KEYEVENTF_EXTENDEDKEY = 0x0001
    KEYEVENTF_KEYUP = 0x0002
    for m in mods:
        u.keybd_event(_VK[m], u.MapVirtualKeyW(_VK[m], 0), 0, 0)
    u.keybd_event(main_vk, scan, KEYEVENTF_EXTENDEDKEY, 0)
    u.keybd_event(main_vk, scan, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP, 0)
    for m in mods:
        u.keybd_event(_VK[m], u.MapVirtualKeyW(_VK[m], 0), KEYEVENTF_KEYUP, 0)


def hotkey_seek(cfg, current, target, is_foreground):
    """按配置的热键做相对跳转。cfg 形如：
    {"forward": "ctrl+right", "backward": "ctrl+left", "step": 5}
    返回 {ok, reason, presses, direction}。调用方负责传 is_foreground()
    （返回目标播放器是否在前台）——不在前台就绝不发键。
    """
    import time
    if not cfg:
        return {"ok": False, "reason": "no-config"}
    step = cfg.get("step", 5)
    direction, presses = plan(current, target, step)
    if direction == "none":
        return {"ok": True, "reason": "aligned", "presses": 0,
                "direction": "none"}
    combo = cfg.get(direction)
    mods, vk = parse_combo(combo)
    if vk is None:
        return {"ok": False, "reason": "bad-combo", "direction": direction}
    if not is_foreground():
        return {"ok": False, "reason": "not-foreground",
                "direction": direction, "presses": presses}
    for _ in range(presses):
        _send_once(mods, vk)
        time.sleep(0.03)
    return {"ok": True, "reason": "", "presses": presses,
            "direction": direction}
