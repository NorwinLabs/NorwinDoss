"""See what eye tracking sees: the webcam (mirrored, like a mirror) with the face mesh,
eye outlines, irises and gaze arrows drawn on, plus a live map of your monitors with
the spot the tracker thinks you're looking at.

Open it from Doss's menu ("Eye tracking view"), by saying "show my eyes", or
standalone with `python -m norwindoss.eyeview`. The camera runs while it's open.
"""

import math
import tkinter as tk
from collections import deque
from typing import List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .eyetrack import (L_BOT, L_IN, L_IRIS, L_OUT, L_TOP, NOSE, R_BOT, R_IN, R_IRIS, R_OUT,
                       R_TOP)

BG = "#0b0f17"
PANEL = "#111826"
CAM_W, CAM_H = 640, 480
MAP_W, MAP_H = 300, 170

_mesh_cache: dict = {}


def mesh_sets() -> dict:
    """Face-mesh connection lists from MediaPipe, as (start, end) index pairs."""
    if not _mesh_cache:
        try:
            from mediapipe.tasks.python.vision import FaceLandmarksConnections as C
        except ImportError:
            return {}
        for name in ("TESSELATION", "FACE_OVAL", "LEFT_EYE", "RIGHT_EYE", "LEFT_EYEBROW",
                     "RIGHT_EYEBROW", "LIPS", "LEFT_IRIS", "RIGHT_IRIS"):
            conns = getattr(C, "FACE_LANDMARKS_" + name, [])
            _mesh_cache[name] = [(c.start, c.end) for c in conns]
    return _mesh_cache


def _font(px: int, bold: bool = False):
    try:
        return ImageFont.truetype("seguisb.ttf" if bold else "segoeui.ttf", px)
    except OSError:
        return ImageFont.load_default()


def iris_geometry(pts, iris: int, out: int, inn: int, top: int, bot: int
                  ) -> Tuple[Tuple[float, float], float, Tuple[float, float]]:
    """Iris centre, iris radius, and where the iris sits relative to the eye's centre
    (as a fraction of eye width) - the arrow we draw for gaze."""
    cx, cy = pts[iris]
    ring = [pts[i] for i in range(iris + 1, iris + 5)] if len(pts) > iris + 4 else []
    r = sum(math.dist((cx, cy), p) for p in ring) / len(ring) if ring else 4.0
    ex, ey = (pts[out][0] + pts[inn][0]) / 2, (pts[top][1] + pts[bot][1]) / 2
    width = math.dist(pts[out], pts[inn]) or 1.0
    return (cx, cy), r, ((cx - ex) / width, (cy - ey) / width)


def draw_face(img: Image.Image, pts: Optional[Sequence[Tuple[float, float]]], closed: bool,
              features: Optional[List[float]]) -> Image.Image:
    """The mirrored camera frame with the tracker's view of the face drawn over it."""
    w, h = img.size
    base = ImageOps.mirror(img).convert("RGB")
    base = Image.blend(base, Image.new("RGB", base.size, (8, 12, 20)), 0.35)
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    if not pts:
        f = _font(22, True)
        msg = "Looking for your face…"
        d.text(((w - f.getlength(msg)) / 2, h / 2 - 14), msg, font=f, fill=(170, 220, 255, 230))
        return Image.alpha_composite(base.convert("RGBA"), layer).convert("RGB")
    P = [(w - x, y) for x, y in pts]  # mirrored
    sets = mesh_sets()

    def lines(name, colour, width=1):
        for a, b in sets.get(name, ()):
            if a < len(P) and b < len(P):
                d.line((P[a], P[b]), fill=colour, width=width)

    lines("TESSELATION", (90, 160, 255, 34))
    lines("FACE_OVAL", (120, 200, 255, 150), 2)
    for n in ("LEFT_EYEBROW", "RIGHT_EYEBROW"):
        lines(n, (150, 200, 255, 120), 2)
    lines("LIPS", (150, 200, 255, 90), 1)
    eye_col = (255, 190, 90, 255) if closed else (120, 235, 255, 255)
    for n in ("LEFT_EYE", "RIGHT_EYE"):
        lines(n, eye_col, 2)
    if not closed and len(P) >= 478:
        for iris, out, inn, top, bot in ((R_IRIS, R_OUT, R_IN, R_TOP, R_BOT),
                                         (L_IRIS, L_OUT, L_IN, L_TOP, L_BOT)):
            (cx, cy), r, (ox, oy) = iris_geometry(P, iris, out, inn, top, bot)
            for k, a in ((2.4, 40), (1.7, 70)):  # glow
                d.ellipse((cx - r * k, cy - r * k, cx + r * k, cy + r * k), outline=(80, 220, 255, a), width=2)
            d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(120, 240, 255, 255), width=2)
            d.ellipse((cx - 2.5, cy - 2.5, cx + 2.5, cy + 2.5), fill=(255, 255, 255, 255))
            # Gaze arrow: where the iris sits in the eye, exaggerated.
            L = math.dist(P[out], P[inn]) * 9.0
            tx, ty = cx + ox * L, cy + oy * L
            d.line((cx, cy, tx, ty), fill=(255, 220, 120, 230), width=3)
            ang = math.atan2(ty - cy, tx - cx)
            for da in (2.6, -2.6):
                d.line((tx, ty, tx + 9 * math.cos(ang + da), ty + 9 * math.sin(ang + da)),
                       fill=(255, 220, 120, 230), width=3)
    # Head direction: from between the eyes through the nose tip.
    if len(P) > max(NOSE, R_OUT, L_OUT):
        mx, my = (P[R_OUT][0] + P[L_OUT][0]) / 2, (P[R_OUT][1] + P[L_OUT][1]) / 2
        nx, ny = P[NOSE]
        hx, hy = nx + (nx - mx) * 1.5, ny + (ny - my) * 0.6
        d.line((nx, ny, hx, hy), fill=(200, 140, 255, 200), width=2)
        d.ellipse((hx - 4, hy - 4, hx + 4, hy + 4), fill=(200, 140, 255, 230))
    if closed:
        f = _font(18, True)
        ex = (P[R_OUT][0] + P[L_OUT][0]) / 2
        ey = min(P[R_OUT][1], P[L_OUT][1]) - 40
        d.text((ex - f.getlength("blink") / 2, ey), "blink", font=f, fill=(255, 200, 110, 255))
    return Image.alpha_composite(base.convert("RGBA"), layer).convert("RGB")


def draw_map(monitors, gaze, trail, cursor_phys=None) -> Image.Image:
    """Monitors (physical pixels) scaled into a small map, with the gaze dot and trail."""
    img = Image.new("RGB", (MAP_W, MAP_H), (17, 24, 38))
    d = ImageDraw.Draw(img, "RGBA")
    if not monitors:
        return img
    x0 = min(m.px for m in monitors)
    y0 = min(m.py for m in monitors)
    x1 = max(m.px + m.pw for m in monitors)
    y1 = max(m.py + m.ph for m in monitors)
    pad = 10
    k = min((MAP_W - 2 * pad) / max(1, x1 - x0), (MAP_H - 2 * pad) / max(1, y1 - y0))
    ox = (MAP_W - (x1 - x0) * k) / 2
    oy = (MAP_H - (y1 - y0) * k) / 2

    def to_map(x, y):
        return ox + (x - x0) * k, oy + (y - y0) * k

    f = _font(11)
    for i, m in enumerate(monitors):
        a, b = to_map(m.px, m.py)
        c, e = to_map(m.px + m.pw, m.py + m.ph)
        d.rounded_rectangle((a + 1, b + 1, c - 1, e - 1), radius=4, fill=(28, 38, 58),
                            outline=(90, 140, 210) if m.primary else (60, 80, 120), width=2)
        d.text((a + 6, b + 4), str(i + 1), font=f, fill=(120, 150, 200))
    n = len(trail)
    for i, (x, y) in enumerate(trail):
        mx, my = to_map(x, y)
        r = 1.5 + 2.5 * i / max(1, n)
        d.ellipse((mx - r, my - r, mx + r, my + r), fill=(255, 220, 120, int(30 + 120 * i / max(1, n))))
    if cursor_phys:
        cx, cy = to_map(*cursor_phys)
        d.line((cx - 5, cy, cx + 5, cy), fill=(255, 255, 255, 200), width=1)
        d.line((cx, cy - 5, cx, cy + 5), fill=(255, 255, 255, 200), width=1)
    if gaze:
        gx, gy = to_map(*gaze)
        for r, a in ((12, 40), (8, 80)):
            d.ellipse((gx - r, gy - r, gx + r, gy + r), fill=(255, 210, 100, a))
        d.ellipse((gx - 5, gy - 5, gx + 5, gy + 5), fill=(255, 225, 140, 255))
    return img


def _bar(d, x, y, w, label, value, lo, hi, f):
    d.text((x, y), label, font=f, fill=(150, 170, 200))
    by = y + 18
    d.rounded_rectangle((x, by, x + w, by + 6), radius=3, fill=(30, 40, 60))
    if value is None:
        return
    u = max(0.0, min(1.0, (value - lo) / (hi - lo)))
    cx = x + u * w
    d.rounded_rectangle((x + w / 2 - 1, by - 2, x + w / 2 + 1, by + 8), radius=1, fill=(70, 90, 120))
    d.ellipse((cx - 6, by - 3, cx + 6, by + 9), fill=(120, 235, 255))


def draw_stats(snap) -> Image.Image:
    img = Image.new("RGB", (MAP_W, 210), (17, 24, 38))
    d = ImageDraw.Draw(img)
    f, fb = _font(12), _font(13, True)
    feats = snap.get("features") if snap else None
    h = v = hx = hy = None
    if feats:
        h, v, hx, hy = feats[:4]
    _bar(d, 12, 8, MAP_W - 24, "Eyes  left / right", None if h is None else 1 - h, 0.3, 0.7, f)
    _bar(d, 12, 44, MAP_W - 24, "Eyes  up / down", v, -0.12, 0.12, f)
    _bar(d, 12, 80, MAP_W - 24, "Head  turn", None if hx is None else -hx, -0.5, 0.5, f)
    _bar(d, 12, 116, MAP_W - 24, "Head  tilt", hy, 0.2, 0.9, f)
    y = 156
    if snap:
        face = "face found" if snap.get("points") else "no face"
        blink = "  ·  blinking" if snap.get("closed") else ""
        d.text((12, y), f"{snap.get('fps', 0):.0f} fps  ·  {face}{blink}", font=f, fill=(170, 190, 220))
        on = snap.get("enabled")
        cal = snap.get("calibrated")
        d.text((12, y + 22), ("Eye control ON" if on else "Eye control off") +
               ("" if cal else "  ·  not calibrated"), font=fb,
               fill=(120, 235, 255) if on else (150, 160, 180))
    else:
        d.text((12, y), "Starting the camera…", font=f, fill=(170, 190, 220))
    return img


class EyeView(tk.Toplevel):
    """A window that shows the live tracking. Keeps the camera running while open."""

    def __init__(self, master, tracker, on_toggle=None, on_calibrate=None):
        super().__init__(master)
        from PIL import ImageTk  # noqa: F401  (fail early if Tk support is missing)
        self.tracker, self.on_toggle, self.on_calibrate = tracker, on_toggle, on_calibrate
        self.title("Doss — Eye tracking view")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.attributes("-topmost", True)
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda e: self.close())
        self.trail: deque = deque(maxlen=24)
        self._last_t = 0.0
        self._photos = {}

        left = tk.Frame(self, bg=BG)
        left.pack(side="left", padx=(14, 8), pady=14)
        self.cam = tk.Label(left, bg="#000000", bd=0)
        self.cam.pack()
        tk.Label(left, bg=BG, fg="#7f93b5", font=("Segoe UI", 9), anchor="w", justify="left",
                 text="Blue mesh: the 478 points MediaPipe tracks.  Cyan: eyes and irises.  "
                      "Gold arrows: where your\nirises sit in your eyes (gaze).  Purple: head "
                      "direction.  Mirrored like a mirror.").pack(fill="x", pady=(8, 0))
        right = tk.Frame(self, bg=BG)
        right.pack(side="left", padx=(0, 14), pady=14, fill="y")
        tk.Label(right, text="Where you're looking", bg=BG, fg="#dbe7ff",
                 font=("Segoe UI Semibold", 11), anchor="w").pack(fill="x")
        self.map = tk.Label(right, bg=BG, bd=0)
        self.map.pack(pady=(4, 10))
        self.stats = tk.Label(right, bg=BG, bd=0)
        self.stats.pack()
        row = tk.Frame(right, bg=BG)
        row.pack(fill="x", pady=(10, 0))
        style = dict(bg="#1d2a44", fg="#e6efff", activebackground="#2a3c60",
                     activeforeground="#ffffff", relief="flat", font=("Segoe UI", 10), padx=10, pady=4)
        if on_toggle:
            tk.Button(row, text="Eye control on/off", command=on_toggle, **style).pack(side="left")
        if on_calibrate:
            tk.Button(row, text="Calibrate", command=on_calibrate, **style).pack(side="left", padx=6)
        tk.Button(row, text="Close", command=self.close, **style).pack(side="right")

        self.tracker.add_viewer(+1)
        self._closed = False
        self._tick()

    def close(self):
        if not self._closed:
            self._closed = True
            self.tracker.add_viewer(-1)
        self.destroy()

    def _show(self, label, img):
        from PIL import ImageTk
        photo = ImageTk.PhotoImage(img)
        self._photos[label] = photo  # keep a reference or Tk shows nothing
        label.configure(image=photo)

    def _tick(self):
        if self._closed:
            return
        snap = self.tracker.snapshot
        if snap is not None and snap["time"] != self._last_t:
            self._last_t = snap["time"]
            frame = Image.fromarray(snap["rgb"])
            if frame.size != (CAM_W, CAM_H):
                frame = frame.resize((CAM_W, CAM_H), Image.BILINEAR)
                sx, sy = CAM_W / snap["rgb"].shape[1], CAM_H / snap["rgb"].shape[0]
                pts = [(x * sx, y * sy) for x, y in snap["points"]] if snap["points"] else None
            else:
                pts = snap["points"]
            self._show(self.cam, draw_face(frame, pts, snap["closed"], snap["features"]))
            if snap["gaze"]:
                self.trail.append(snap["gaze"])
            self._show(self.map, draw_map(snap["monitors"], snap["gaze"], list(self.trail),
                                          _cursor_phys(snap["monitors"])))
            self._show(self.stats, draw_stats(snap))
        elif snap is None and not self._photos:
            self._show(self.cam, draw_face(Image.new("RGB", (CAM_W, CAM_H), (10, 14, 22)), None,
                                           False, None))
            self._show(self.map, draw_map(self.tracker.monitors, None, []))
            self._show(self.stats, draw_stats(None))
        self.after(30, self._tick)


def _cursor_phys(monitors):
    from .eyetrack import cursor_pos
    from .monitors import monitor_at
    pos = cursor_pos()
    if not pos or not monitors:
        return None
    m = monitor_at(monitors, *pos)
    return m.to_phys(*pos)


def main(argv=None) -> int:
    """Standalone: python -m norwindoss.eyeview [--face-model PATH] [--camera N]"""
    import argparse
    from .cli import find_path
    from .eyetrack import EyeTracker
    ap = argparse.ArgumentParser(prog="norwindoss.eyeview")
    ap.add_argument("--face-model", default="")
    ap.add_argument("--camera", type=int, default=0)
    a = ap.parse_args(argv)
    model = a.face_model or find_path("models/face_landmarker.task")
    tracker = EyeTracker(model, a.camera)
    err = tracker.problem()
    if err:
        print(err)
        return 1
    root = tk.Tk()
    root.withdraw()
    view = EyeView(root, tracker)
    view.protocol("WM_DELETE_WINDOW", lambda: (view.close(), root.destroy()))
    view.bind("<Escape>", lambda e: (view.close(), root.destroy()))
    root.mainloop()
    tracker.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
