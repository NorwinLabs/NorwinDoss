"""Thin ctypes layer for the glass island: a per-pixel-alpha (layered) window that is
DPI-aware, never steals focus unless asked, and is invisible to screen capture so
it can read the screen behind itself for the glass effect. Windows only."""

import ctypes
from ctypes import wintypes

import numpy as np

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                             wintypes.LPARAM)

WS_POPUP = 0x80000000
WS_EX_LAYERED, WS_EX_TOPMOST, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80000, 0x8, 0x80, 0x08000000
WM_DESTROY, WM_CLOSE, WM_MOUSEMOVE, WM_LBUTTONUP, WM_RBUTTONUP = 0x0002, 0x0010, 0x0200, 0x0202, 0x0205
WM_MOUSELEAVE, WM_CHAR, WM_KEYDOWN, WM_ACTIVATE, WM_MOUSEACTIVATE = 0x02A3, 0x0102, 0x0100, 0x0006, 0x0021
WM_SETCURSOR, WM_KILLFOCUS = 0x0020, 0x0008
MA_NOACTIVATE = 3
SW_SHOWNOACTIVATE = 4
ULW_ALPHA = 2
WDA_EXCLUDEFROMCAPTURE = 0x11
SRCCOPY, CAPTUREBLT = 0x00CC0020, 0x40000000
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
MONITOR_DEFAULTTONEAREST = 2
TME_LEAVE = 2
IDC_HAND, IDC_ARROW = 32649, 32512


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR),
                ("hIconSm", wintypes.HICON)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


class TRACKMOUSEEVENT(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("hwndTrack", wintypes.HWND), ("dwHoverTime", wintypes.DWORD)]


def _sig(fn, res, *args):
    fn.restype, fn.argtypes = res, list(args)


H, P = wintypes.HANDLE, ctypes.c_void_p
_sig(user32.DefWindowProcW, LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
_sig(user32.CreateWindowExW, wintypes.HWND, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
     wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, H,
     wintypes.HINSTANCE, P)
_sig(user32.RegisterClassExW, wintypes.ATOM, ctypes.POINTER(WNDCLASSEXW))
_sig(user32.GetDC, wintypes.HDC, wintypes.HWND)
_sig(user32.ReleaseDC, ctypes.c_int, wintypes.HWND, wintypes.HDC)
_sig(user32.UpdateLayeredWindow, wintypes.BOOL, wintypes.HWND, wintypes.HDC,
     ctypes.POINTER(wintypes.POINT), ctypes.POINTER(wintypes.SIZE), wintypes.HDC,
     ctypes.POINTER(wintypes.POINT), wintypes.COLORREF, ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD)
_sig(user32.SetWindowDisplayAffinity, wintypes.BOOL, wintypes.HWND, wintypes.DWORD)
_sig(user32.SetThreadDpiAwarenessContext, P, P)
_sig(user32.GetDpiForWindow, wintypes.UINT, wintypes.HWND)
_sig(user32.MonitorFromWindow, H, wintypes.HWND, wintypes.DWORD)
_sig(user32.MonitorFromPoint, H, wintypes.POINT, wintypes.DWORD)
_sig(user32.GetMonitorInfoW, wintypes.BOOL, H, ctypes.POINTER(MONITORINFO))
_sig(user32.GetForegroundWindow, wintypes.HWND)
_sig(user32.SetForegroundWindow, wintypes.BOOL, wintypes.HWND)
_sig(user32.PeekMessageW, wintypes.BOOL, ctypes.POINTER(wintypes.MSG), wintypes.HWND,
     wintypes.UINT, wintypes.UINT, wintypes.UINT)
_sig(user32.TranslateMessage, wintypes.BOOL, ctypes.POINTER(wintypes.MSG))
_sig(user32.DispatchMessageW, LRESULT, ctypes.POINTER(wintypes.MSG))
_sig(user32.PostMessageW, wintypes.BOOL, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
_sig(user32.DestroyWindow, wintypes.BOOL, wintypes.HWND)
_sig(user32.ShowWindow, wintypes.BOOL, wintypes.HWND, ctypes.c_int)
_sig(user32.TrackMouseEvent, wintypes.BOOL, ctypes.POINTER(TRACKMOUSEEVENT))
_sig(user32.LoadCursorW, H, wintypes.HINSTANCE, P)
_sig(user32.SetCursor, H, H)
_sig(user32.GetCursorPos, wintypes.BOOL, ctypes.POINTER(wintypes.POINT))
_sig(gdi32.CreateCompatibleDC, wintypes.HDC, wintypes.HDC)
_sig(gdi32.CreateDIBSection, wintypes.HBITMAP, wintypes.HDC, P, wintypes.UINT,
     ctypes.POINTER(P), H, wintypes.DWORD)
_sig(gdi32.SelectObject, H, wintypes.HDC, H)
_sig(gdi32.DeleteObject, wintypes.BOOL, H)
_sig(gdi32.DeleteDC, wintypes.BOOL, wintypes.HDC)
_sig(gdi32.BitBlt, wintypes.BOOL, wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int,
     ctypes.c_int, wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD)
_sig(kernel32.GetModuleHandleW, wintypes.HMODULE, wintypes.LPCWSTR)


def per_monitor_dpi_thread() -> None:
    """Make the calling thread work in real pixels on every monitor."""
    try:
        user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2))
    except (AttributeError, OSError):
        pass


class Surface:
    """A top-down 32-bit DIB we can fill from numpy and blit to/from the screen."""

    def __init__(self, w: int, h: int):
        self.w, self.h = w, h
        bmi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        self.dc = gdi32.CreateCompatibleDC(None)
        bits = ctypes.c_void_p()
        self.bmp = gdi32.CreateDIBSection(self.dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        self.old = gdi32.SelectObject(self.dc, self.bmp)
        self.array = np.ctypeslib.as_array(
            ctypes.cast(bits, ctypes.POINTER(ctypes.c_ubyte)), shape=(h, w, 4))

    def close(self):
        gdi32.SelectObject(self.dc, self.old)
        gdi32.DeleteObject(self.bmp)
        gdi32.DeleteDC(self.dc)


def grab_screen(surface: Surface, x: int, y: int, w: int, h: int) -> np.ndarray:
    """Copy a screen rectangle (excluding capture-excluded windows) into `surface`; BGRA view."""
    screen = user32.GetDC(None)
    gdi32.BitBlt(surface.dc, 0, 0, w, h, screen, x, y, SRCCOPY | CAPTUREBLT)
    user32.ReleaseDC(None, screen)
    return surface.array[:h, :w]


class LayeredWindow:
    """Create on the thread that will pump its messages."""

    _class_registered = False

    def __init__(self, wndproc, w: int, h: int, exclude_from_capture: bool = True):
        self._proc = WNDPROC(wndproc)  # keep a reference
        hinst = kernel32.GetModuleHandleW(None)
        name = f"NorwinDossIsland{id(self)}"
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(IDC_ARROW))
        wc.lpszClassName = name
        user32.RegisterClassExW(ctypes.byref(wc))
        self.hwnd = user32.CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
            name, "Doss", WS_POPUP, 0, 0, w, h, None, None, hinst, None)
        if not self.hwnd:
            raise OSError(ctypes.get_last_error(), "CreateWindowEx failed")
        self.capture_excluded = bool(exclude_from_capture and
                                     user32.SetWindowDisplayAffinity(self.hwnd, WDA_EXCLUDEFROMCAPTURE))
        self.out = Surface(w, h)
        user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)

    def dpi(self) -> int:
        try:
            return user32.GetDpiForWindow(self.hwnd) or 96
        except (AttributeError, OSError):
            return 96

    def present(self, bgra_premultiplied: np.ndarray, x: int, y: int) -> None:
        h, w = bgra_premultiplied.shape[:2]
        self.out.array[:h, :w] = bgra_premultiplied
        screen = user32.GetDC(None)
        pt, size, src = wintypes.POINT(x, y), wintypes.SIZE(w, h), wintypes.POINT(0, 0)
        blend = BLENDFUNCTION(0, 0, 255, 1)  # AC_SRC_OVER, per-pixel alpha
        user32.UpdateLayeredWindow(self.hwnd, screen, ctypes.byref(pt), ctypes.byref(size),
                                   self.out.dc, ctypes.byref(src), 0, ctypes.byref(blend), ULW_ALPHA)
        user32.ReleaseDC(None, screen)

    def pump(self) -> bool:
        """Handle pending messages; False once the window is gone."""
        msg = wintypes.MSG()
        while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):  # PM_REMOVE
            if msg.message == 0x0012:  # WM_QUIT
                return False
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        return True

    def track_leave(self):
        tme = TRACKMOUSEEVENT(ctypes.sizeof(TRACKMOUSEEVENT), TME_LEAVE, self.hwnd, 0)
        user32.TrackMouseEvent(ctypes.byref(tme))

    def close(self):
        user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)


def monitor_rect_of(hwnd=None, point=None):
    """(x, y, w, h) in real pixels of the monitor holding a window or point."""
    if point is not None:
        hmon = user32.MonitorFromPoint(wintypes.POINT(*point), MONITOR_DEFAULTTONEAREST)
    else:
        hmon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
    r = mi.rcMonitor
    return r.left, r.top, r.right - r.left, r.bottom - r.top


# ---- extras: monitor DPI, focus for typing, clipboard, timer resolution ---------------

try:
    shcore = ctypes.WinDLL("shcore")
    _sig(shcore.GetDpiForMonitor, ctypes.c_long, H, ctypes.c_int, ctypes.POINTER(wintypes.UINT),
         ctypes.POINTER(wintypes.UINT))
except OSError:
    shcore = None
_sig(user32.GetWindowLongPtrW, ctypes.c_ssize_t, wintypes.HWND, ctypes.c_int)
_sig(user32.SetWindowLongPtrW, ctypes.c_ssize_t, wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t)
_sig(user32.SetFocus, wintypes.HWND, wintypes.HWND)
_sig(user32.OpenClipboard, wintypes.BOOL, wintypes.HWND)
_sig(user32.CloseClipboard, wintypes.BOOL)
_sig(user32.GetClipboardData, H, wintypes.UINT)
_sig(kernel32.GlobalLock, P, H)
_sig(kernel32.GlobalUnlock, wintypes.BOOL, H)
_sig(user32.PostQuitMessage, None, ctypes.c_int)
try:
    winmm = ctypes.WinDLL("winmm")
except OSError:
    winmm = None


def monitor_of(hwnd=None, point=None):
    """(x, y, w, h, dpi) in real pixels for the monitor holding a window or a point."""
    if point is not None:
        hmon = user32.MonitorFromPoint(wintypes.POINT(*map(int, point)), MONITOR_DEFAULTTONEAREST)
    else:
        hmon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
    r = mi.rcMonitor
    dpi = 96
    if shcore is not None:
        dx, dy = wintypes.UINT(), wintypes.UINT()
        if shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0:
            dpi = dx.value or 96
    return r.left, r.top, r.right - r.left, r.bottom - r.top, dpi


def active_monitor():
    """The monitor the user is working on (focused window's), in real pixels, with DPI."""
    fg = user32.GetForegroundWindow()
    if fg:
        return monitor_of(hwnd=fg)
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return monitor_of(point=(pt.x, pt.y))


def set_activatable(hwnd, on: bool) -> None:
    """Allow the window to take keyboard focus (for typing), or go back to never."""
    style = user32.GetWindowLongPtrW(hwnd, -20)
    style = style & ~WS_EX_NOACTIVATE if on else style | WS_EX_NOACTIVATE
    user32.SetWindowLongPtrW(hwnd, -20, style)
    if on:
        user32.SetForegroundWindow(hwnd)
        user32.SetFocus(hwnd)


def clipboard_text() -> str:
    if not user32.OpenClipboard(None):
        return ""
    try:
        h = user32.GetClipboardData(13)  # CF_UNICODETEXT
        if not h:
            return ""
        p = kernel32.GlobalLock(h)
        try:
            return ctypes.wstring_at(p) if p else ""
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


def fine_timer(on: bool) -> None:
    """1 ms sleep resolution while animating (smooth 60 fps), normal otherwise."""
    if winmm is not None:
        (winmm.timeBeginPeriod if on else winmm.timeEndPeriod)(1)
