"""Jarvis-style HUD that slides down from the top of the screen while DOSS is awake.

It shows a spinning "arc reactor" orb whose core pulses with your voice, what DOSS
is doing (listening / thinking / speaking), the words heard so far, and a sound
meter. With several monitors it drops down on the one you're working on (the
focused window's, else the mouse's). Click-through, never takes focus. Pure Tkinter.
"""

import math
import sys
import tkinter as tk

from .monitors import active_monitor

KEY = "#010203"  # made see-through on Windows
PANEL, EDGE = "#08111f", "#17405f"
CYAN, CYAN_DK, CYAN_LT = "#38d9ff", "#137a9c", "#b8f1ff"
TEXT, SUBTEXT = "#e8f7ff", "#8fbfdc"
OW, OH = 480, 104
TOP_GAP = 14     # distance from the top of the screen when shown
BARS = 18

LABELS = {"listening": "Listening", "thinking": "Thinking", "speaking": "Speaking"}


def _click_through(win: tk.Misc) -> None:
    """Windows: let clicks pass through, never take focus, hide from the taskbar."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        u = ctypes.windll.user32
        hwnd = u.GetParent(win.winfo_id())
        style = u.GetWindowLongW(hwnd, -20)  # GWL_EXSTYLE
        # LAYERED | TRANSPARENT | TOOLWINDOW | NOACTIVATE
        u.SetWindowLongW(hwnd, -20, style | 0x80000 | 0x20 | 0x80 | 0x08000000)
    except Exception:
        pass


def level_to_unit(level: float) -> float:
    """Map raw mic RMS (speech is roughly 0.01-0.2) to a lively 0..1 value."""
    return max(0.0, min(1.0, (max(level, 0.0) * 10) ** 0.6))


def fit_text(text: str, limit: int = 34) -> str:
    """Keep the end of a long transcript, which is what the user just said."""
    text = " ".join(text.split())
    return text if len(text) <= limit else "…" + text[-(limit - 1):]


class ListeningOverlay(tk.Toplevel):
    """Call show("listening" | "thinking" | "speaking") or show(None) to hide."""

    def __init__(self, master, level=lambda: 0.0, transcript=lambda: ""):
        super().__init__(master)
        self.level_fn, self.text_fn = level, transcript
        self.mode = None
        self.t = 0
        self.vol = 0.0
        self.history = [0.0] * BARS
        self.alpha = 0.0

        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.configure(bg=KEY)
        try:
            self.attributes("-transparentcolor", KEY)
            self.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.x = (self.winfo_screenwidth() - OW) // 2
        self.top = 0             # top edge of the monitor we're showing on
        self.y = float(-OH - 20)
        self.geometry(f"{OW}x{OH}+{self.x}+{int(self.y)}")
        self.c = tk.Canvas(self, width=OW, height=OH, bg=KEY, highlightthickness=0)
        self.c.pack()
        self.update_idletasks()
        _click_through(self)
        self.after(33, self._tick)

    # ---- API (main thread) ---------------------------------------------------
    def show(self, mode):
        mode = mode if mode in LABELS else None
        if mode and self.mode is None and self.alpha < 0.05:
            self._place_on_active_monitor()
        self.mode = mode

    def _place_on_active_monitor(self):
        try:
            m = active_monitor()
        except Exception:
            return
        self.x = m.x + (m.w - OW) // 2
        self.top = m.y
        self.y = float(m.y - OH - 20)

    # ---- animation -------------------------------------------------------------
    def _tick(self):
        self.t += 1
        shown = self.mode is not None
        target_y = self.top + (TOP_GAP if shown else -OH - 20)
        self.y += (target_y - self.y) * 0.22  # ease out
        target_a = 0.96 if shown else 0.0
        a = self.alpha + (target_a - self.alpha) * 0.2
        if abs(a - self.alpha) > 0.01 or (a < 0.02 and self.alpha >= 0.02):
            self.alpha = a if a >= 0.02 else 0.0
            try:
                self.attributes("-alpha", self.alpha)
            except tk.TclError:
                pass
        visible = self.y > self.top - OH - 5
        if visible:
            self.geometry(f"+{self.x}+{int(round(self.y))}")
            self._sample()
            self._draw()
        self.after(33, self._tick)

    def _sample(self):
        if self.mode == "listening":
            raw = level_to_unit(self.level_fn())
        elif self.mode == "speaking":
            raw = 0.35 + 0.35 * abs(math.sin(self.t / 3)) * abs(math.sin(self.t / 7 + 1))
        else:
            raw = 0.08
        self.vol += (raw - self.vol) * (0.5 if raw > self.vol else 0.18)
        self.history = self.history[1:] + [self.vol]

    def _draw(self):
        c, t, mode = self.c, self.t, self.mode or "listening"
        c.delete("all")
        self._pill(6, 6, OW - 6, OH - 6, fill=PANEL, outline=EDGE, width=2)
        # thin glowing accent along the top edge
        sweep = (t * 6) % (OW - 140)
        c.create_line(70 + sweep, 7, 130 + sweep, 7, fill=CYAN, width=2)
        self._orb(OH // 2 + 6, OH // 2, mode)

        tx = OH + 18
        c.create_text(tx, 26, text="D O S S", anchor="w", fill=CYAN,
                      font=("Segoe UI", 8, "bold"))
        dots = "." * (1 + (t // 8) % 3)
        c.create_text(tx, 48, text=LABELS[mode] + dots, anchor="w", fill=TEXT,
                      font=("Segoe UI Semibold", 14))
        heard = self.text_fn() if mode in ("listening", "thinking") else ""
        if heard:
            c.create_text(tx, 74, text="“" + fit_text(heard) + "”", anchor="w",
                          fill=SUBTEXT, font=("Segoe UI", 9, "italic"))
        self._bars(OW - 30 - BARS * 8, OH // 2, mode)

    def _orb(self, cx, cy, mode):
        c, t = self.c, self.t
        speed = {"thinking": 14, "speaking": 6}.get(mode, 4)
        r = 36
        for i in range(3):  # outer segmented ring
            c.create_arc(cx - r, cy - r, cx + r, cy + r, start=t * speed + i * 120, extent=78,
                         style="arc", outline=CYAN, width=3)
        r = 27
        for i in range(4):  # inner counter-rotating ring
            c.create_arc(cx - r, cy - r, cx + r, cy + r, start=-t * speed * 1.6 + i * 90,
                         extent=38, style="arc", outline=CYAN_DK, width=2)
        for i in range(12):  # tick marks
            ang = math.radians(i * 30 + t * 0.5)
            x0, y0 = cx + math.cos(ang) * 41, cy + math.sin(ang) * 41
            x1, y1 = cx + math.cos(ang) * 44, cy + math.sin(ang) * 44
            c.create_line(x0, y0, x1, y1, fill=EDGE, width=2)
        core = 8 + self.vol * 12 + (2 * math.sin(t / 6) if mode == "thinking" else 0)
        c.create_oval(cx - core - 4, cy - core - 4, cx + core + 4, cy + core + 4,
                      outline=CYAN_DK, width=2)
        c.create_oval(cx - core, cy - core, cx + core, cy + core, fill=CYAN, outline="")
        inner = core * 0.45
        c.create_oval(cx - inner, cy - inner, cx + inner, cy + inner, fill=CYAN_LT, outline="")

    def _bars(self, x0, cy, mode):
        c = self.c
        for i, v in enumerate(self.history):
            if mode == "thinking":
                v = 0.12 + 0.1 * (1 + math.sin(self.t / 4 - i * 0.6))
            h = 3 + v * 30
            x = x0 + i * 8
            colour = CYAN if v > 0.25 else CYAN_DK
            c.create_rectangle(x, cy - h, x + 4, cy + h, fill=colour, outline="")

    def _pill(self, x0, y0, x1, y1, **kw):
        r = (y1 - y0) / 2
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1,
               x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        return self.c.create_polygon(pts, smooth=True, **kw)
