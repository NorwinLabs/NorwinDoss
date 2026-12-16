"""Where the monitors are, for multi-monitor eye control and the HUD.

Two coordinate spaces matter on Windows:
  * logical  - what this (DPI-unaware) process uses for Tk windows and the cursor.
               With mixed display scaling (say 150% + 125%) the monitors here are
               different sizes and can have fake gaps between them.
  * physical - real pixels, laid out exactly as the screens sit on the desk.
Gaze is learned in physical pixels (true geometry) and converted to logical
only when placing a window or the cursor. Coordinates can be negative when a
monitor sits left of or above the primary.
"""

import sys
from typing import List, NamedTuple, Optional, Sequence, Tuple


class Monitor(NamedTuple):
    x: int            # logical rect
    y: int
    w: int
    h: int
    primary: bool = False
    px: int = None    # physical rect (defaults to the logical one)
    py: int = None
    pw: int = None
    ph: int = None

    @property
    def phys(self) -> Tuple[int, int, int, int]:
        if self.pw is None:
            return self.x, self.y, self.w, self.h
        return self.px, self.py, self.pw, self.ph

    def contains(self, x: float, y: float) -> bool:
        return self.x <= x < self.x + self.w and self.y <= y < self.y + self.h

    def contains_phys(self, x: float, y: float) -> bool:
        px, py, pw, ph = self.phys
        return px <= x < px + pw and py <= y < py + ph

    def clamp_phys(self, x: float, y: float) -> Tuple[float, float]:
        px, py, pw, ph = self.phys
        return min(max(x, px), px + pw - 1), min(max(y, py), py + ph - 1)

    def to_phys(self, x: float, y: float) -> Tuple[float, float]:
        px, py, pw, ph = self.phys
        return px + (x - self.x) * pw / self.w, py + (y - self.y) * ph / self.h

    def to_logical(self, x: float, y: float) -> Tuple[float, float]:
        px, py, pw, ph = self.phys
        return self.x + (x - px) * self.w / pw, self.y + (y - py) * self.h / ph


def list_monitors() -> List[Monitor]:
    """All monitors, primary first, then left to right."""
    mons: List[Monitor] = []
    if sys.platform == "win32":
        try:
            mons = _win_monitors()
        except Exception:
            mons = []
    if not mons:
        import tkinter as tk
        r = tk.Tk()
        r.withdraw()
        mons = [Monitor(0, 0, r.winfo_screenwidth(), r.winfo_screenheight(), True)]
        r.destroy()
    return sorted(mons, key=lambda m: (not m.primary, m.phys[0], m.phys[1]))


def _win_enum():
    import ctypes
    from ctypes import wintypes

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]

    found = {}
    proc = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC,
                              ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def cb(hmon, _hdc, _rect, _data):
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if ctypes.windll.user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r = info.rcMonitor
            found[hmon] = (r.left, r.top, r.right - r.left, r.bottom - r.top,
                           bool(info.dwFlags & 1))
        return 1

    ctypes.windll.user32.EnumDisplayMonitors(None, None, proc(cb), 0)
    return found


def _win_monitors() -> List[Monitor]:
    import ctypes
    logical = _win_enum()
    physical = {}
    u = ctypes.windll.user32
    if hasattr(u, "SetThreadDpiAwarenessContext"):  # Windows 10 1607+
        u.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        u.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        old = u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
        try:
            physical = _win_enum()
        finally:
            u.SetThreadDpiAwarenessContext(ctypes.c_void_p(old))
    mons = []
    for h, (x, y, w, hh, prim) in logical.items():
        p = physical.get(h)
        mons.append(Monitor(x, y, w, hh, prim, *(p[:4] if p else (None,) * 4)))
    return mons


def layout_key(mons: Sequence[Monitor]) -> List[List[int]]:
    """A comparable description of the arrangement (for saved calibrations)."""
    return sorted([*m.phys, m.w, m.h] for m in mons)


def nearest_phys(mons: Sequence[Monitor], x: float, y: float) -> Monitor:
    """The monitor containing a physical point, or the nearest one if it's off-screen."""
    for m in mons:
        if m.contains_phys(x, y):
            return m

    def dist2(m):
        cx, cy = m.clamp_phys(x, y)
        return (cx - x) ** 2 + (cy - y) ** 2
    return min(mons, key=dist2)


def phys_to_logical(mons: Sequence[Monitor], x: float, y: float) -> Tuple[float, float]:
    """Snap a physical point onto the nearest screen and convert it for SetCursorPos."""
    m = nearest_phys(mons, x, y)
    return m.to_logical(*m.clamp_phys(x, y))


def monitor_at(mons: Sequence[Monitor], x: float, y: float) -> Monitor:
    """The monitor containing a logical point (or the nearest one)."""
    for m in mons:
        if m.contains(x, y):
            return m
    return min(mons, key=lambda m: (min(max(x, m.x), m.x + m.w) - x) ** 2
               + (min(max(y, m.y), m.y + m.h) - y) ** 2)


def active_monitor(mons: Optional[Sequence[Monitor]] = None) -> Monitor:
    """The monitor the user is working on: the focused window's, else the cursor's."""
    mons = mons or list_monitors()
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            u = ctypes.windll.user32
            r = wintypes.RECT()
            hwnd = u.GetForegroundWindow()
            if hwnd and u.GetWindowRect(hwnd, ctypes.byref(r)) and r.right > r.left:
                return monitor_at(mons, (r.left + r.right) / 2, (r.top + r.bottom) / 2)
            pt = wintypes.POINT()
            if u.GetCursorPos(ctypes.byref(pt)):
                return monitor_at(mons, pt.x, pt.y)
        except Exception:
            pass
    return next((m for m in mons if m.primary), mons[0])
