"""Move the mouse cursor with your eyes, using any webcam. Fully offline.

How it works:
  * MediaPipe Face Landmarker (Apache-2.0) finds 478 face points per frame,
    including both irises. Model file: models/face_landmarker.task
  * From those we take where each iris sits inside its eye, plus where the
    nose points (head pose). Both move when you look somewhere.
  * A calibration (9 dots per monitor, 5 each with 3+ monitors) learns how those
    numbers map to desktop pixels (ridge regression, a few lines of pure Python).
    Works across multiple monitors, including mixed display scaling: gaze is
    learned in physical pixels and snapped onto the nearest real screen.
  * The result is smoothed (One-Euro filter) and held still inside a small
    dead zone so the cursor doesn't shiver while you read.

Optional: a deliberate long blink (about half a second) clicks.
Ctrl+Alt+E turns eye control on and off from anywhere. Moving the real mouse
pauses eye control for a moment so you can always take over.

Webcam gaze tracking is roughly accurate to a button or a link, not a single
pixel; it gets better with steady lighting and a fresh calibration.
"""

import json
import math
import sys
import threading
import time
from typing import List, Optional, Sequence, Tuple

from .monitors import Monitor, layout_key, list_monitors, phys_to_logical
from .settings import settings_dir

CALIB_FILE = settings_dir() / "eye_calibration.json"
MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/face_landmarker/"
             "face_landmarker/float16/1/face_landmarker.task")

# Face-mesh landmark indices (subject's right eye = image left).
R_OUT, R_IN, R_TOP, R_BOT, R_IRIS = 33, 133, 159, 145, 468
L_OUT, L_IN, L_TOP, L_BOT, L_IRIS = 263, 362, 386, 374, 473
NOSE = 1


# ---------------------------------------------------------------------------
# Pure math (no numpy / mediapipe needed; unit tested)
# ---------------------------------------------------------------------------

def _eye_ratio(p, out, inn, top, bot, iris) -> Tuple[float, float]:
    """Iris position inside one eye: (0..1 along the corners, up/down offset)."""
    ax, ay = p[inn][0] - p[out][0], p[inn][1] - p[out][1]
    length2 = ax * ax + ay * ay or 1e-9
    cx, cy = p[iris][0] - p[out][0], p[iris][1] - p[out][1]
    h = (cx * ax + cy * ay) / length2
    mid_y = (p[top][1] + p[bot][1]) / 2
    v = (p[iris][1] - mid_y) / math.sqrt(length2)
    return h, v


def gaze_features(points: Sequence[Tuple[float, float]]) -> List[float]:
    """Four numbers that change with where you look: iris h/v and head yaw/pitch.

    `points` are landmark (x, y) pairs in pixels (so the image aspect is right).
    The left eye's ratio is flipped (its corners run the other way) so both eyes agree.
    """
    rh, rv = _eye_ratio(points, R_OUT, R_IN, R_TOP, R_BOT, R_IRIS)
    lh, lv = _eye_ratio(points, L_OUT, L_IN, L_TOP, L_BOT, L_IRIS)
    h = (rh + (1 - lh)) / 2   # 0 = iris toward image left, 1 = image right
    v = (rv + lv) / 2
    ro, lo, n = points[R_OUT], points[L_OUT], points[NOSE]
    iod = math.hypot(lo[0] - ro[0], lo[1] - ro[1]) or 1e-9
    mx, my = (ro[0] + lo[0]) / 2, (ro[1] + lo[1]) / 2
    return [h, v, (n[0] - mx) / iod, (n[1] - my) / iod]


def _solve(a: List[List[float]], b: List[float]) -> List[float]:
    """Solve a small linear system by Gaussian elimination with pivoting."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[piv][col]) < 1e-12:
            raise ValueError("calibration data is degenerate")
        m[col], m[piv] = m[piv], m[col]
        for r in range(n):
            if r != col:
                f = m[r][col] / m[col][col]
                for k in range(col, n + 1):
                    m[r][k] -= f * m[col][k]
    return [m[i][n] / m[i][i] for i in range(n)]


class GazeMapper:
    """Maps gaze features to screen pixels; learned from calibration samples."""

    def __init__(self, mean, std, wx, wy, layout):
        self.mean, self.std, self.wx, self.wy = mean, std, wx, wy
        self.layout = [list(r) for r in layout]  # monitor arrangement it was made for

    @staticmethod
    def _expand(z: Sequence[float]) -> List[float]:
        # bias, the four features, and a little curvature for the iris terms
        return [1.0, *z, z[0] * z[0], z[1] * z[1], z[0] * z[1]]

    def _phi(self, f: Sequence[float]) -> List[float]:
        return self._expand([(x - m) / s for x, m, s in zip(f, self.mean, self.std)])

    def predict(self, f: Sequence[float]) -> Tuple[float, float]:
        p = self._phi(f)
        return (sum(a * b for a, b in zip(p, self.wx)),
                sum(a * b for a, b in zip(p, self.wy)))

    @classmethod
    def fit(cls, feats: List[Sequence[float]], targets: List[Tuple[float, float]],
            layout, ridge: float = 0.05) -> "GazeMapper":
        if len(feats) < 12:
            raise ValueError("not enough calibration samples")
        k = len(feats[0])
        mean = [sum(f[i] for f in feats) / len(feats) for i in range(k)]
        std = [math.sqrt(sum((f[i] - mean[i]) ** 2 for f in feats) / len(feats)) or 1.0
               for i in range(k)]
        tmp = cls(mean, std, [], [], layout)
        rows = [tmp._phi(f) for f in feats]
        d = len(rows[0])
        lam = ridge * len(rows)
        ata = [[sum(r[i] * r[j] for r in rows) + (lam if i == j and i > 0 else 0.0)
                for j in range(d)] for i in range(d)]
        wx = _solve(ata, [sum(r[i] * t[0] for r, t in zip(rows, targets)) for i in range(d)])
        wy = _solve(ata, [sum(r[i] * t[1] for r, t in zip(rows, targets)) for i in range(d)])
        return cls(mean, std, wx, wy, layout)

    def error(self, feats, targets) -> float:
        """Mean distance in pixels between predictions and targets."""
        errs = [math.dist(self.predict(f), t) for f, t in zip(feats, targets)]
        return sum(errs) / max(len(errs), 1)

    def to_dict(self) -> dict:
        return {"mean": self.mean, "std": self.std, "wx": self.wx, "wy": self.wy,
                "layout": self.layout}

    @classmethod
    def from_dict(cls, d: dict) -> "GazeMapper":
        return cls(d["mean"], d["std"], d["wx"], d["wy"], d["layout"])

    def save(self, path=CALIB_FILE) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict()), encoding="utf-8")

    @classmethod
    def load(cls, layout, path=CALIB_FILE) -> Optional["GazeMapper"]:
        """Saved calibration, or None if missing or made for another monitor setup."""
        try:
            m = cls.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return m if sorted(m.layout) == sorted(list(r) for r in layout) else None


class OneEuro:
    """One-Euro filter: smooth when still, responsive when moving fast."""

    def __init__(self, min_cutoff=0.6, beta=0.004, d_cutoff=1.0):
        self.min_cutoff, self.beta, self.d_cutoff = min_cutoff, beta, d_cutoff
        self.x = self.dx = self.t = None

    @staticmethod
    def _alpha(cutoff, dt):
        tau = 1.0 / (2 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def __call__(self, x: float, t: float) -> float:
        if self.t is None or t <= self.t:
            self.x, self.dx, self.t = x, 0.0, t
            return x
        dt = t - self.t
        dx = (x - self.x) / dt
        a_d = self._alpha(self.d_cutoff, dt)
        self.dx = a_d * dx + (1 - a_d) * self.dx
        a = self._alpha(self.min_cutoff + self.beta * abs(self.dx), dt)
        self.x = a * x + (1 - a) * self.x
        self.t = t
        return self.x

    def reset(self):
        self.x = self.dx = self.t = None


class BlinkClicker:
    """Reports a click when both eyes close for a deliberate, longer-than-normal blink.

    Natural blinks last about 0.1-0.25 s; a click is `min_s`..`max_s` seconds.
    """

    def __init__(self, min_s=0.4, max_s=1.5):
        self.min_s, self.max_s = min_s, max_s
        self.closed_at = None

    def update(self, closed: bool, t: float) -> bool:
        if closed:
            if self.closed_at is None:
                self.closed_at = t
            return False
        if self.closed_at is None:
            return False
        dur, self.closed_at = t - self.closed_at, None
        return self.min_s <= dur <= self.max_s


def calibration_targets(w: int, h: int, margin: float = 0.08,
                        count: int = 9) -> List[Tuple[int, int]]:
    """Dots within one w x h screen: centre first, then the corners (and edges if 9)."""
    xs = [int(w * margin), w // 2, int(w * (1 - margin))]
    ys = [int(h * margin), h // 2, int(h * (1 - margin))]
    if count == 5:
        order = [(1, 1), (0, 0), (2, 0), (2, 2), (0, 2)]
    else:
        order = [(1, 1), (0, 0), (1, 0), (2, 0), (2, 1), (2, 2), (1, 2), (0, 2), (0, 1)]
    return [(xs[i], ys[j]) for i, j in order]


def desktop_targets(mons: Sequence[Monitor]) -> List[Tuple[Monitor, Tuple[float, float]]]:
    """Calibration dots on every monitor, as (monitor, logical desktop point).

    Monitors are visited left to right so the eyes sweep across the desk.
    """
    count = 9 if len(mons) <= 2 else 5
    out = []
    for m in sorted(mons, key=lambda m: (m.phys[0], m.phys[1])):
        out += [(m, (m.x + x, m.y + y)) for x, y in calibration_targets(m.w, m.h, count=count)]
    return out


# ---------------------------------------------------------------------------
# Windows cursor + hotkey
# ---------------------------------------------------------------------------

def cursor_pos() -> Optional[Tuple[int, int]]:
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes
    pt = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def move_cursor(x: int, y: int) -> None:
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.SetCursorPos(int(x), int(y))


def click() -> None:
    if sys.platform == "win32":
        import ctypes
        u = ctypes.windll.user32
        u.mouse_event(0x0002, 0, 0, 0, 0)  # left down
        u.mouse_event(0x0004, 0, 0, 0, 0)  # left up


def start_hotkey(callback, key: str = "E") -> bool:
    """Windows: call `callback` (from a background thread) on Ctrl+Alt+<key>."""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    def run():
        u = ctypes.windll.user32
        # MOD_ALT | MOD_CONTROL | MOD_NOREPEAT
        if not u.RegisterHotKey(None, 0xD055, 0x0001 | 0x0002 | 0x4000, ord(key.upper())):
            return
        msg = wintypes.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312:  # WM_HOTKEY
                try:
                    callback()
                except Exception:
                    pass

    threading.Thread(target=run, daemon=True, name="doss-hotkey").start()
    return True


# ---------------------------------------------------------------------------
# The tracker
# ---------------------------------------------------------------------------

class EyeTracker:
    """Webcam -> face landmarks -> gaze features -> (optionally) the mouse cursor.

    The camera runs only while eye control is on or a calibration is in progress.
    """

    DEAD_ZONE = 40       # physical px: ignore smaller gaze wobbles
    TAKEOVER_SECS = 1.5  # pause after the user moves the real mouse

    def __init__(self, model_path: str, camera: int = 0, blink_click: bool = False,
                 on_status=lambda msg: None):
        self.model_path, self.camera = model_path, camera
        self.blink_click, self.on_status = blink_click, on_status
        self.monitors = list_monitors()
        self.layout = layout_key(self.monitors)
        self.mapper = GazeMapper.load(self.layout)
        self.enabled = False       # cursor follows your eyes
        self.calibrating = False   # camera on, cursor left alone
        self.features: Optional[List[float]] = None
        self.feature_time = 0.0
        self.eyes_closed = False
        self.viewers = 0           # open eye-tracking views (camera runs for them too)
        self.snapshot: Optional[dict] = None  # latest analysed frame, for the view
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

    # ---- checks -------------------------------------------------------------
    def problem(self) -> Optional[str]:
        """Why eye tracking can't run here, or None if it can."""
        if sys.platform != "win32":
            return "Eye control of the cursor is Windows-only for now."
        try:
            import cv2  # noqa: F401
            import mediapipe  # noqa: F401
        except ImportError:
            return "Eye tracking needs: pip install mediapipe opencv-python"
        from pathlib import Path
        if not Path(self.model_path).is_file():
            return (f"Face model not found: {self.model_path}\n"
                    f"Download face_landmarker.task from {MODEL_URL} into the models folder.")
        return None

    # ---- control ------------------------------------------------------------
    def refresh_monitors(self) -> None:
        """Re-read the monitor setup; drop the calibration if it no longer fits."""
        mons = list_monitors()
        key = layout_key(mons)
        if key != self.layout:
            self.monitors, self.layout = mons, key
            self.mapper = GazeMapper.load(key)
        else:
            self.monitors = mons

    def set_enabled(self, on: bool) -> None:
        self.enabled = bool(on)
        self._update_camera()

    def set_calibrating(self, on: bool) -> None:
        self.calibrating = bool(on)
        self._update_camera()

    def add_viewer(self, delta: int) -> None:
        """An eye-tracking view opened (+1) or closed (-1)."""
        self.viewers = max(0, self.viewers + delta)
        self._update_camera()

    def shutdown(self) -> None:
        self.enabled = self.calibrating = False
        self.viewers = 0
        self._update_camera()

    def _update_camera(self):
        want = self.enabled or self.calibrating or self.viewers > 0
        th = self._thread
        alive = th is not None and th.is_alive()
        if not want:
            if alive:
                self._stop.set()
            return
        if alive and not self._stop.is_set():
            return  # already running
        if alive:  # still shutting down from a moment ago: let it finish first
            th.join(timeout=2)
        stop = self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(stop,), daemon=True,
                                        name="doss-eyes")
        self._thread.start()

    # ---- camera loop --------------------------------------------------------
    def _run(self, stop):
        try:
            self._loop(stop)
        except Exception as e:
            if not stop.is_set():
                self.enabled = self.calibrating = False
                self.on_status(f"Eye tracking stopped: {e}")
        finally:
            self.features = None
            self.snapshot = None

    def _publish(self, rgb, pts, closed, features, gaze, fps):
        """Hand the latest frame and what we found in it to the eye-tracking view."""
        if self.viewers:
            self.snapshot = {"rgb": rgb, "points": pts, "closed": closed, "features": features,
                             "gaze": gaze, "fps": fps, "time": time.monotonic(),
                             "enabled": self.enabled, "calibrated": self.mapper is not None,
                             "monitors": list(self.monitors)}

    def _loop(self, stop):
        import cv2
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision

        backend = cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY
        cap = cv2.VideoCapture(self.camera, backend)
        if not cap.isOpened():
            raise RuntimeError(f"couldn't open webcam {self.camera}")
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        opts = vision.FaceLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=self.model_path),
            running_mode=vision.RunningMode.VIDEO,
            num_faces=1,
            output_face_blendshapes=True,
        )
        fx, fy = OneEuro(), OneEuro()
        blinker = BlinkClicker()
        last_set = None           # where we last put the cursor (logical)
        last_phys = None          # ... and the same spot in physical pixels
        paused_until = 0.0
        last_ts = 0
        fps, frame_at = 0.0, time.monotonic()
        vx, vy = OneEuro(), OneEuro()  # smoothing for the view's gaze dot
        try:
            with vision.FaceLandmarker.create_from_options(opts) as lm:
                while not stop.is_set():
                    ok, frame = cap.read()
                    if not ok:
                        time.sleep(0.02)
                        continue
                    now = time.monotonic()
                    ts = max(int(now * 1000), last_ts + 1)
                    last_ts = ts
                    fps = 0.9 * fps + 0.1 / max(now - frame_at, 1e-3)
                    frame_at = now
                    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    res = lm.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), ts)
                    if not res.face_landmarks:
                        self.features = None
                        self._publish(rgb, None, False, None, None, fps)
                        continue
                    h, w = frame.shape[:2]
                    pts = [(p.x * w, p.y * h) for p in res.face_landmarks[0]]
                    closed = _eyes_closed(res)
                    self.eyes_closed = closed
                    if self.blink_click and self.enabled and blinker.update(closed, now):
                        click()
                    if closed:
                        self._publish(rgb, pts, True, None, None, fps)
                        continue  # iris position is meaningless mid-blink
                    f = gaze_features(pts)
                    self.features, self.feature_time = f, now
                    if self.viewers:
                        gaze = None
                        if self.mapper:
                            px, py = self.mapper.predict(f)
                            gaze = (vx(px, now), vy(py, now))
                        self._publish(rgb, pts, False, f, gaze, fps)
                    if not (self.enabled and self.mapper) or self.calibrating:
                        continue
                    # Gaze is predicted and smoothed in physical pixels (true geometry),
                    # then snapped onto a real screen and converted for the cursor.
                    # The user grabbed the mouse: let them have it for a moment.
                    cur = cursor_pos()
                    if last_set and cur and math.dist(cur, last_set) > 60:
                        paused_until = now + self.TAKEOVER_SECS
                        last_set = last_phys = None
                    if now < paused_until:
                        fx.reset(), fy.reset()
                        continue
                    gx, gy = self.mapper.predict(f)
                    sx, sy = fx(gx, now), fy(gy, now)
                    if last_phys is None or math.dist((sx, sy), last_phys) > self.DEAD_ZONE:
                        x, y = phys_to_logical(self.monitors, sx, sy)
                        move_cursor(x, y)
                        last_set, last_phys = (int(x), int(y)), (sx, sy)
        finally:
            cap.release()


def _eyes_closed(res, threshold: float = 0.5) -> bool:
    try:
        scores = {c.category_name: c.score for c in res.face_blendshapes[0]}
    except (IndexError, AttributeError, TypeError):
        return False
    return (scores.get("eyeBlinkLeft", 0) > threshold
            and scores.get("eyeBlinkRight", 0) > threshold)


# ---------------------------------------------------------------------------
# Calibration screen
# ---------------------------------------------------------------------------

def run_calibration(master, tracker: EyeTracker, on_done=lambda ok, msg: None):
    """Full-screen dots on every monitor; look at each one. Runs on the Tk main thread."""
    import tkinter as tk

    SETTLE_MS, COLLECT_MS, STEP_MS = 900, 1100, 33
    BG = "#05080f"
    tracker.refresh_monitors()
    mons = tracker.monitors
    # One window per monitor: a single window spanning screens with different
    # display scaling would be stretched and put the dots in the wrong places.
    wins, canvases = {}, {}
    for m in mons:
        win = tk.Toplevel(master)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.geometry(f"{m.w}x{m.h}+{m.x}+{m.y}")
        win.configure(bg=BG)
        try:
            win.attributes("-alpha", 0.94)
        except tk.TclError:
            pass
        c = tk.Canvas(win, width=m.w, height=m.h, bg=BG, highlightthickness=0)
        c.pack()
        wins[m], canvases[m] = win, c
    primary = next((m for m in mons if m.primary), mons[0])
    wins[primary].focus_force()

    targets = desktop_targets(mons)
    feats, goals = [], []
    state = {"i": 0, "phase": "intro", "t0": time.monotonic(), "got": 0, "done": False}
    tracker.set_calibrating(True)

    def finish(ok, msg):
        if state["done"]:
            return
        state["done"] = True
        tracker.set_calibrating(False)
        for w in wins.values():
            w.destroy()
        on_done(ok, msg)

    for w in wins.values():
        w.bind("<Escape>", lambda e: finish(False, "Calibration cancelled."))

    def draw_dot(c, x, y, r, colour, ring):
        c.create_oval(x - ring, y - ring, x + ring, y + ring, outline="#137a9c", width=2)
        c.create_oval(x - r, y - r, x + r, y + r, fill=colour, outline="")
        c.create_oval(x - 3, y - 3, x + 3, y + 3, fill="#ffffff", outline="")

    def tick():
        if state["done"]:
            return
        for c in canvases.values():
            c.delete("all")
        now = time.monotonic()
        el = (now - state["t0"]) * 1000
        if state["phase"] == "intro":
            for m, c in canvases.items():
                c.create_text(m.w // 2, m.h // 2 - 40, text="Eye calibration", fill="#38d9ff",
                              font=("Segoe UI Semibold", 28))
                more = f"  The dot visits all {len(mons)} screens." if len(mons) > 1 else ""
                c.create_text(m.w // 2, m.h // 2 + 14, fill="#e8f7ff", font=("Segoe UI", 14),
                              text="Sit as you normally do and follow each dot with your eyes."
                                   + more + "\nKeep your head fairly still.   Esc cancels.",
                              justify="center", width=m.w - 80)
            if tracker.features is None and el > 6000:
                return finish(False, "I can't see your face. Check the webcam and lighting.")
            if el > 3000 and tracker.features is not None:
                state.update(phase="settle", t0=now)
        else:
            m, (gx, gy) = targets[state["i"]]
            c = canvases[m]
            x, y = gx - m.x, gy - m.y  # window-local
            c.create_text(m.w // 2, m.h - 40, fill="#8fbfdc", font=("Segoe UI", 11),
                          text=f"Look at the dot  ({state['i'] + 1} / {len(targets)})")
            if state["phase"] == "settle":
                k = max(0.0, min(el / SETTLE_MS, 1.0))
                draw_dot(c, x, y, 22 - 12 * k, "#38d9ff", 40 - 18 * k)
                if el >= SETTLE_MS:
                    state.update(phase="collect", t0=now, got=0, last=0.0)
            else:  # collect
                draw_dot(c, x, y, 10, "#b8f1ff", 22 + 4 * math.sin(el / 80))
                f, ft = tracker.features, tracker.feature_time
                if f is not None and ft != state.get("last"):
                    state["last"] = ft
                    feats.append(list(f))
                    goals.append(m.to_phys(gx, gy))  # learn in real pixels
                    state["got"] += 1
                if el >= COLLECT_MS:
                    if state["got"] < 5:
                        if el > COLLECT_MS + 3000:
                            return finish(False, "Lost sight of your eyes. Try better lighting.")
                    else:
                        state["i"] += 1
                        if state["i"] >= len(targets):
                            return fit()
                        nxt = targets[state["i"]][0]
                        # a longer settle when the dot jumps to another screen
                        state.update(phase="settle", t0=now + (0.4 if nxt != m else 0.0))
        canvases[primary].after(STEP_MS, tick)

    def fit():
        try:
            mapper = GazeMapper.fit(feats, goals, tracker.layout)
        except ValueError as e:
            return finish(False, f"Calibration failed: {e}")
        mapper.save()
        tracker.mapper = mapper
        err = mapper.error(feats, goals)
        finish(True, f"Eye control calibrated across {len(mons)} screen"
                     f"{'s' if len(mons) > 1 else ''} (about {int(err)} px accuracy).")

    tick()
    return wins


# ---------------------------------------------------------------------------
# Standalone: python -m norwindoss.eyetrack [--calibrate] [--blink-click]
# ---------------------------------------------------------------------------

def main(argv=None) -> int:
    """Try eye control on its own, without the chat model or the companion."""
    import argparse
    import tkinter as tk

    from .cli import find_path

    ap = argparse.ArgumentParser(prog="python -m norwindoss.eyetrack",
                                 description="Move the cursor with your eyes.")
    ap.add_argument("--face-model", default=find_path("models/face_landmarker.task"))
    ap.add_argument("--camera", type=int, default=0)
    ap.add_argument("--blink-click", action="store_true")
    ap.add_argument("--calibrate", action="store_true", help="recalibrate even if saved")
    args = ap.parse_args(argv)

    root = tk.Tk()
    root.withdraw()
    tracker = EyeTracker(args.face_model, args.camera, args.blink_click, on_status=print)
    err = tracker.problem()
    if err:
        print(err)
        return 1
    print(f"{len(tracker.monitors)} monitor(s). Ctrl+Alt+E toggles eye control; "
          "Ctrl+C here (or close this window) quits.")

    def toggle():
        tracker.set_enabled(not tracker.enabled)
        print("Eye control", "ON" if tracker.enabled else "OFF")

    def done(ok, msg):
        print(msg)
        if ok:
            tracker.set_enabled(True)
            print("Eye control ON")

    start_hotkey(lambda: root.after(0, toggle))
    if args.calibrate or tracker.mapper is None:
        run_calibration(root, tracker, done)
    else:
        done(True, "Using saved calibration (run with --calibrate to redo it).")

    def keepalive():  # lets Ctrl+C reach Python while Tk is waiting
        root.after(200, keepalive)
    keepalive()
    try:
        root.mainloop()
    except KeyboardInterrupt:
        pass
    finally:
        tracker.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
