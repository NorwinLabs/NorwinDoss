"""Doss's on-screen presence: a liquid-glass "island" at the top of the screen.

Asleep, it is a small glass notch peeking down from the top edge (hover to
reveal it, click to type). Say "Hey Doss" and it drops down on the monitor
you're using, morphing into a pill with a liquid orb that ripples with your
voice and your words as you speak; it shimmers while thinking and grows into a
card that shows the reply while Doss talks, then glides back up.

Look: the real screen behind it is blurred and bent at the edges like a lens
(Windows lets this window exclude itself from capture so it can read what's
underneath), tinted for legibility, with a specular rim and soft shadow.
Motion: every size and position is a spring, so changes flow and settle.

`render_frame` is pure (numpy + Pillow) and testable; `Island` owns the window.
"""

import math
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

# ---- look --------------------------------------------------------------------------

ACCENTS = {  # orb colours (inner, outer) per mode
    "rest": ((150, 200, 255), (70, 90, 160)),
    "hover": ((170, 220, 255), (80, 110, 200)),
    "listening": ((120, 235, 255), (20, 120, 255)),
    "thinking": ((215, 160, 255), (90, 70, 255)),
    "speaking": ((140, 255, 200), (20, 170, 140)),
    "card": ((170, 220, 255), (70, 110, 220)),
    "typing": ((255, 255, 255), (120, 140, 200)),
}
TITLES = {"listening": "Listening", "thinking": "Thinking", "speaking": "Doss", "card": "Doss",
          "typing": "", "hover": 'Say "Hey Doss" or click to type', "rest": ""}

# Target geometry in device-independent pixels: width, height, top (from screen top).
LAYOUT = {
    "rest": (112, 30, -16),
    "hover": (300, 38, 10),
    "listening": (420, 66, 12),
    "thinking": (340, 66, 12),
    "typing": (480, 58, 12),
}
CARD_W, CARD_LINE, CARD_MAX_LINES = 560, 21, 6
MARGIN = 26  # room around the glass for its shadow (dip)

_fonts: Dict[tuple, ImageFont.FreeTypeFont] = {}


def font(px: int, weight: str = "regular"):
    name = {"regular": "segoeui.ttf", "semibold": "seguisb.ttf", "light": "segoeuisl.ttf"}[weight]
    key = (name, px)
    if key not in _fonts:
        try:
            _fonts[key] = ImageFont.truetype(name, px)
        except OSError:
            _fonts[key] = ImageFont.load_default()
    return _fonts[key]


_wrap_cache: Dict[tuple, List[str]] = {}


def wrap(text: str, f, width: float) -> List[str]:
    """Greedy word wrap by measured pixel width (keeps paragraph breaks). Memoized:
    it is asked the same question every frame."""
    key = (text, id(f), int(width))
    if key not in _wrap_cache:
        if len(_wrap_cache) > 256:
            _wrap_cache.clear()
        _wrap_cache[key] = _wrap(text, f, width)
    return _wrap_cache[key]


def _wrap(text: str, f, width: float) -> List[str]:
    lines: List[str] = []
    for para in text.split("\n"):
        cur = ""
        for word in para.split(" "):
            trial = (cur + " " + word).strip()
            if f.getlength(trial) <= width or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = word
        lines.append(cur)
    while lines and not lines[-1]:
        lines.pop()
    return lines


def card_height(text: str, scale: float = 1.0) -> Tuple[int, int]:
    """(height in dip, visible line count) for a reply card."""
    lines = wrap(text, font(int(15 * scale)), (CARD_W - 48) * scale)
    n = max(1, min(len(lines), CARD_MAX_LINES))
    return 52 + n * CARD_LINE + 16, n


# ---- motion --------------------------------------------------------------------------

class Spring:
    """Damped spring toward a target. damping < 1 overshoots a little: fluid, alive."""

    def __init__(self, value: float, stiffness: float = 260.0, damping: float = 0.8):
        self.value = self.target = float(value)
        self.velocity = 0.0
        self.k = stiffness
        self.c = 2 * damping * math.sqrt(stiffness)

    def step(self, dt: float) -> None:
        n = max(1, int(dt / (1 / 240)))
        h = dt / n
        for _ in range(n):
            a = self.k * (self.target - self.value) - self.c * self.velocity
            self.velocity += a * h
            self.value += self.velocity * h

    @property
    def settled(self) -> bool:
        return abs(self.target - self.value) < 0.05 and abs(self.velocity) < 0.05

    def snap(self, v: float) -> None:
        self.value = self.target = float(v)
        self.velocity = 0.0


# ---- rendering ------------------------------------------------------------------------

def _rounded(cx, cy, w, h, r, cols: np.ndarray, H: int):
    """Signed distance (negative inside) to a rounded rectangle at pixel columns `cols`
    and rows 0..H-1, plus its unit gradient. Separable, so the 2D work is a few
    outer operations."""
    xs = cols.astype(np.float32) + 0.5 - cx
    ys = np.arange(H, dtype=np.float32) + 0.5 - cy
    qx = np.abs(xs) - (w / 2 - r)
    qy = np.abs(ys) - (h / 2 - r)
    ox, oy = np.maximum(qx, 0), np.maximum(qy, 0)
    L = np.sqrt(oy[:, None] ** 2 + ox[None, :] ** 2)
    sdf = L + np.minimum(np.maximum(qy[:, None], qx[None, :]), 0) - r
    Ls = np.maximum(L, 1e-4)
    out = L > 0
    gx = np.where(out, ox[None, :] / Ls, qx[None, :] > qy[:, None]) * np.sign(xs)[None, :]
    gy = np.where(out, oy[:, None] / Ls, qy[:, None] >= qx[None, :]) * np.sign(ys)[:, None]
    return sdf, gx.astype(np.float32), gy.astype(np.float32)


def _fields(cols, cx, top, w, h, r, s, H, W):
    """Per-pixel glass fields for some columns: coverage, shadow, light, lens sample."""
    sdf, gx, gy = _rounded(cx, top + h / 2, w, h, r, cols, H)
    inside = np.clip(0.5 - sdf, 0, 1)
    # Lens: near the rim, sample the background from further out, like thick glass.
    depth = np.clip(sdf * (-1 / (18 * s)), 0, 1)
    bend = (1 - depth) ** 2 * (12 * s) * (inside > 0)
    ys = np.arange(H, dtype=np.float32)[:, None]
    sy = np.clip(np.rint(ys + gy * bend), 0, H - 1).astype(np.intp)
    sx = np.clip(np.rint(cols.astype(np.float32)[None, :] + gx * bend), 0, W - 1).astype(np.intp)
    # Sheen across the top and a specular rim lit from above.
    sheen = np.clip(1 - (ys - top) / (h * 0.6), 0, 1) ** 2 * 0.07
    t = sdf * (1 / (1.15 * s))
    rim = np.exp(-(t * t)) * inside
    light = np.clip(gx * -0.30 - gy * 0.95, 0, 1)
    t = sdf * (1 / (3.5 * s))
    lift = rim * (0.16 + 0.60 * light) - np.exp(-(t * t)) * inside * np.clip(gy, 0, 1) * 0.10 + sheen
    # Soft shadow below: the same shape, 5 dip lower.
    off = int(round(5 * s))
    sh = np.full_like(sdf, 1e3)
    sh[off:] = sdf[:H - off] if off else sdf
    t = np.maximum(sh, 0) * (1 / (10 * s))
    shadow = 0.34 * np.exp(-(t * t)) * (1 - inside)
    shadow[shadow < 0.012] = 0
    return inside, shadow, lift, sy, sx


def glass(bg: np.ndarray, cx, top, w, h, r, s) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Liquid glass over `bg` (3,H,W planar float 0..1). Returns premultiplied planar
    rgb (3,H,W), alpha (H,W) and coverage (H,W). Depends only on shape and
    background, so the caller can cache it while the island holds still.

    Away from the rounded ends every column of the glass is the same profile, so the
    2D work happens only in the two end caps and the middle is one column, repeated."""
    _, H, W = bg.shape
    k = 0.42 + 0.30 * float(bg[:, ::4, ::4].mean())  # darker over bright backgrounds
    tint = (np.array([0.05, 0.06, 0.09], np.float32) * k)[:, None, None]
    col = np.empty((3, H, W), np.float32)
    inside = np.empty((H, W), np.float32)
    alpha = np.empty((H, W), np.float32)
    bg = np.ascontiguousarray(bg)
    flat = bg.reshape(3, -1)

    def finish(c, lift, ins):
        c *= (1 - k)
        c += tint
        c += lift[None]
        np.clip(c, 0, 1, out=c)
        c *= ins[None]
        return c

    # Columns are identical only on the straight part (before the curve starts) and
    # only where the lens/rim band of the end caps can't reach.
    edge = w / 2 - max(r, 18 * s) - 2
    if edge > 1:
        xl = int(min(max(math.ceil(cx - edge - 0.5), 0), W))
        xr = int(min(max(math.floor(cx + edge - 0.5) + 1, xl), W))
    else:
        xl = xr = int(min(max(round(cx), 0), W))
    for x0, x1 in ((0, xl), (xr, W)):
        if x1 > x0:
            ins, shadow, lift, sy, sx = _fields(np.arange(x0, x1), cx, top, w, h, r, s, H, W)
            col[:, :, x0:x1] = finish(np.take(flat, sy * W + sx, axis=1), lift, ins)
            inside[:, x0:x1] = ins
            alpha[:, x0:x1] = ins + shadow
    if xr > xl:
        ins, shadow, lift, sy, _ = _fields(np.array([int(cx)]), cx, top, w, h, r, s, H, W)
        mid = np.take(bg[:, :, xl:xr], sy[:, 0], axis=1)
        col[:, :, xl:xr] = finish(mid, lift, ins)
        inside[:, xl:xr] = ins
        alpha[:, xl:xr] = ins + shadow
    return col, alpha, inside


def add_glow(col, inside, accent, xy, glow, s) -> None:
    """Accent light spilling from the orb into the glass (in place, only near it)."""
    if glow <= 0:
        return
    _, H, W = col.shape
    R = 38 * s
    x0, x1 = max(0, int(xy[0] - 3 * R)), min(W, int(xy[0] + 3 * R))
    y0, y1 = max(0, int(xy[1] - 3 * R)), min(H, int(xy[1] + 3 * R))
    if x1 <= x0 or y1 <= y0:
        return
    gxs = np.exp(-((np.arange(x0, x1, dtype=np.float32) - xy[0]) ** 2) / (2 * R * R))
    gys = np.exp(-((np.arange(y0, y1, dtype=np.float32) - xy[1]) ** 2) / (2 * R * R))
    g2 = gys[:, None] * gxs[None, :] * (0.32 * glow) * inside[y0:y1, x0:x1]
    sub = col[:, y0:y1, x0:x1]
    sub += (np.asarray(accent, np.float32) / 255)[:, None, None] * g2[None]
    np.minimum(sub, inside[y0:y1, x0:x1][None], out=sub)


_orb_cache: Dict[int, tuple] = {}


def _orb(size: int, t: float, level: float, accent, energy: float, swirl: float) -> Image.Image:
    """A liquid blob: wobbling outline, radial gradient, swirl, specular highlight."""
    S = max(8, size * 2)
    c = S / 2
    R = S * 0.42
    if S not in _orb_cache:
        if len(_orb_cache) > 32:
            _orb_cache.clear()
        yy, xx = np.mgrid[0:S, 0:S].astype(np.float32)
        dist = np.sqrt((xx - c * 0.85) ** 2 + (yy - c * 0.8) ** 2) / S * 1.6
        ang2 = np.arctan2(yy - c, xx - c) * 2
        hl = Image.new("L", (S, S), 0)
        ImageDraw.Draw(hl).ellipse((c - R * 0.55, c - R * 0.78, c + R * 0.05, c - R * 0.28), fill=140)
        hl = hl.filter(ImageFilter.GaussianBlur(S / 30))
        white = Image.new("RGBA", (S, S), (255, 255, 255, 0))
        white.putalpha(hl)
        _orb_cache[S] = (dist, ang2, white)
    dist, ang2, white = _orb_cache[S]
    mix = np.clip(dist + swirl * 0.35 * np.sin(ang2 + t * 3.2), 0, 1)
    inner, outer = (np.asarray(a, np.float32) for a in accent)
    planes = [Image.fromarray((i + (o - i) * mix).astype(np.uint8)) for i, o in zip(inner, outer)]
    mask = Image.new("L", (S, S), 0)
    amp = 0.035 + 0.16 * level + 0.05 * energy
    pts = []
    for i in range(72):
        th = i / 72 * 2 * math.pi
        wob = 0.6 * math.sin(3 * th + 2.1 * t) + 0.4 * math.sin(5 * th - 1.7 * t + 1.3)
        rr = R * (1 + amp * wob)
        pts.append((c + rr * math.cos(th), c + rr * math.sin(th)))
    ImageDraw.Draw(mask).polygon(pts, fill=255)
    img = Image.merge("RGBA", planes + [mask])
    img = Image.alpha_composite(img, white)
    return img.resize((size, size), Image.BILINEAR, reducing_gap=None)


def _shimmer(layer: Image.Image, x0: int, w: int, t: float) -> Image.Image:
    a = np.asarray(layer.getchannel("A"), np.float32)
    xs = np.arange(a.shape[1], dtype=np.float32)
    band = 0.72 + 0.28 * np.exp(-(((xs - x0) - ((t * 260) % (w + 200) - 100)) / 60.0) ** 2)
    layer.putalpha(Image.fromarray((a * band[None, :]).astype(np.uint8)))
    return layer


def fit_tail(text: str, f, width: float) -> str:
    """The end of `text` that fits in `width`, cut at a word with a leading ellipsis."""
    if f.getlength(text) <= width:
        return text
    words = text.split(" ")
    while len(words) > 1:
        words.pop(0)
        cand = "\u2026" + " ".join(words)
        if f.getlength(cand) <= width:
            return cand
    while text and f.getlength("\u2026" + text) > width:
        text = text[1:]
    return "\u2026" + text


_text_cache: Dict[tuple, Image.Image] = {}


def _text(layer: Image.Image, xy, text: str, f, fill) -> None:
    """Draw text via a cache of rendered strings (same lines get drawn every frame)."""
    if not text:
        return
    key = (text, id(f), fill)
    img = _text_cache.get(key)
    if img is None:
        if len(_text_cache) > 400:
            _text_cache.clear()
        l, t, r, b = f.getbbox(text)
        img = Image.new("RGBA", (max(1, r + 2), max(1, b + 2)), (0, 0, 0, 0))
        ImageDraw.Draw(img).text((0, 0), text, font=f, fill=fill)
        _text_cache[key] = img
    layer.alpha_composite(img, (int(round(xy[0])), int(round(xy[1]))))


class View:
    """Everything needed to draw one frame (all positions in real pixels)."""

    def __init__(self, **kw):
        self.mode = "rest"
        self.cx = self.top = 0.0
        self.w = self.h = 10.0
        self.scale = 1.0
        self.t = 0.0
        self.level = 0.0
        self.content = 1.0      # content opacity (cross-fades between modes)
        self.title = ""
        self.text = ""          # transcript / typed text / reply
        self.badge = ""
        self.caret = False
        self.history: List[float] = []
        self.bg_key = None      # same key = same background: lets render_frame reuse work
        self.__dict__.update(kw)


def render_frame(bg, v: View, cache: Optional[dict] = None):
    """Draw the island over `bg` (PIL image, (H,W,3) uint8 or planar float).
    Returns (premultiplied planar rgb (3,H,W), alpha (H,W)). Pass the same `cache`
    dict every frame (with v.bg_key set) to skip work while nothing has moved."""
    cache = cache if (cache is not None and v.bg_key is not None) else {}
    if cache.get("bg_key") != v.bg_key or "bg" not in cache:
        cache.clear()
        cache["bg_key"], cache["bg"] = v.bg_key, planar(bg)
    bg = cache["bg"]
    _, H, W = bg.shape
    s = v.scale
    r = min(v.h / 2, 26 * s)
    accent = ACCENTS.get(v.mode, ACCENTS["rest"])
    orb_d = int(min(v.h - 16 * s, 44 * s)) if v.mode not in ("card", "speaking") else int(26 * s)
    pad = (v.h - orb_d) / 2 if v.mode not in ("card", "speaking") else 14 * s
    ox = v.cx - v.w / 2 + max(pad, 10 * s)
    oy = v.top + pad
    glow = {"listening": 0.6 + 0.8 * v.level, "thinking": 0.7, "speaking": 0.6}.get(v.mode, 0.25)
    gkey = tuple(round(float(x), 2) for x in (v.cx, v.top, v.w, v.h, r, s))
    if cache.get("gkey") != gkey:
        cache["gkey"], cache["glass"] = gkey, glass(bg, v.cx, v.top, v.w, v.h, r, s)
    rgb, alpha, inside = cache["glass"]
    rgb = rgb.copy()  # the cached glass is reused next frame: never draw on it
    add_glow(rgb, inside, accent[0], (ox + orb_d / 2, oy + orb_d / 2), glow * v.content, s)

    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if v.content > 0.02 and v.h > 22 * s:
        d = ImageDraw.Draw(layer)
        show_orb = v.mode not in ("rest", "typing")
        tx = ox + (orb_d + 14 * s if show_orb else 4 * s)
        if show_orb:
            energy = {"thinking": 0.8, "speaking": 0.5}.get(v.mode, 0.0)
            swirl = 1.0 if v.mode == "thinking" else 0.25
            orb = _orb(orb_d, v.t, v.level, accent, energy, swirl)
            layer.alpha_composite(orb, (int(ox), int(oy)))
        white = (255, 255, 255, 255)
        dim = (205, 215, 235, 235)
        if v.mode in ("listening", "thinking"):
            title = v.title + "." * (1 + int(v.t * 2.5) % 3)
            heard = v.text.strip()
            ty = v.top + v.h / 2 - (19 * s if heard else 10 * s)
            tl = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            ImageDraw.Draw(tl).text((tx, ty), title, font=font(int(15 * s), "semibold"), fill=white)
            if v.mode == "thinking":
                tl = _shimmer(tl, int(tx), int(v.w), v.t)
            layer.alpha_composite(tl)
            if heard:
                f = font(int(13 * s))
                room = (v.cx + v.w / 2 - (90 if v.mode == "listening" else 24) * s) - tx
                heard = fit_tail("“" + heard + "”", f, room)
                _text(layer, (tx, ty + 21 * s), heard, f, dim)
            if v.mode == "listening":
                n = 5
                bx = v.cx + v.w / 2 - 20 * s - n * 9 * s
                hist = (v.history or [0.0])[-n:]
                for i in range(n):
                    lv = hist[i] if i < len(hist) else 0.0
                    bh = (5 + 26 * lv * (0.65 + 0.35 * math.sin(v.t * 9 + i * 1.7))) * s
                    x = bx + i * 9 * s
                    d.rounded_rectangle((x, v.top + v.h / 2 - bh / 2, x + 4.5 * s, v.top + v.h / 2 + bh / 2),
                                        radius=2.25 * s, fill=(200, 240, 255, 230))
        elif v.mode == "typing":
            f = font(int(16 * s))
            ty = v.top + v.h / 2 - 11 * s
            room = v.w - 40 * s
            if v.text:
                shown = v.text
                while shown and f.getlength(shown) > room:
                    shown = shown[1:]
                _text(layer, (tx + 8 * s, ty), shown, f, white)
                cx_ = tx + 8 * s + f.getlength(shown)
            else:
                d.text((tx + 8 * s, ty), "Ask Doss anything…", font=f, fill=(190, 200, 220, 170))
                cx_ = tx + 8 * s
            if v.caret:
                d.rounded_rectangle((cx_ + 1 * s, ty + 2 * s, cx_ + 3 * s, ty + 21 * s), radius=1 * s,
                                    fill=(140, 220, 255, 255))
        elif v.mode in ("speaking", "card"):
            _text(layer, (tx, v.top + 16 * s), v.title, font(int(14 * s), "semibold"), white)
            f = font(int(15 * s))
            lines = wrap(v.text.strip(), f, (CARD_W - 48) * s)  # final width: no reflow mid-morph
            body = lines[-CARD_MAX_LINES:]
            y = v.top + 48 * s
            for i, line in enumerate(body):
                fade = 0.55 if (i == 0 and len(lines) > CARD_MAX_LINES) else 1.0
                _text(layer, (v.cx - v.w / 2 + 24 * s, y), line, f, (240, 244, 252, int(250 * fade)))
                y += CARD_LINE * s
        elif v.mode == "hover":
            f = font(int(13 * s))
            label = v.title
            d.text((v.cx - f.getlength(label) / 2, v.top + v.h / 2 - 10 * s), label, font=f, fill=dim)
        if v.badge:
            f = font(int(11 * s), "semibold")
            bw = f.getlength(v.badge)
            d.text((v.cx + v.w / 2 - bw - 16 * s, v.top + 6 * s), v.badge, font=f, fill=(120, 230, 255, 230))
    if v.mode == "rest" and v.badge:  # tiny glowing dot on the notch: eye control is on
        d = ImageDraw.Draw(layer)
        cy = v.top + v.h - 8 * s
        d.ellipse((v.cx - 3 * s, cy - 3 * s, v.cx + 3 * s, cy + 3 * s), fill=(110, 225, 255, 255))

    box = layer.getbbox()
    if not box:
        return rgb, alpha
    x0, y0, x1, y1 = box
    c = np.asarray(layer.crop(box))
    ca = c[..., 3].astype(np.float32) * (v.content / 255)
    ca *= np.clip(alpha[y0:y1, x0:x1], 0, 1)  # content lives inside the glass
    lc = c[..., :3].transpose(2, 0, 1).astype(np.float32) * (1 / 255)
    sub = rgb[:, y0:y1, x0:x1]
    sub *= (1 - ca)[None]
    sub += lc * ca[None]
    alpha = alpha.copy()
    alpha[y0:y1, x0:x1] = ca + alpha[y0:y1, x0:x1] * (1 - ca)
    return rgb, alpha


def planar(img) -> np.ndarray:
    """(3,H,W) float32 0..1 from a PIL image, an (H,W,3) uint8 array, or pass-through."""
    if isinstance(img, np.ndarray) and img.ndim == 3 and img.shape[0] == 3 and img.dtype == np.float32:
        return img
    if isinstance(img, Image.Image):
        img = img.convert("RGB")
    a = np.asarray(img, np.uint8)[..., :3]
    return a.transpose(2, 0, 1).astype(np.float32) * (1 / 255)


def to_bgra(frame, out: Optional[np.ndarray] = None) -> np.ndarray:
    """Premultiplied BGRA uint8 (what a layered window wants) from render_frame output.
    Values are already within 0..1, so this is a scale and an interleave."""
    rgb, a = frame
    H, W = a.shape
    if out is None:
        out = np.empty((H, W, 4), np.uint8)
    for i, ch in enumerate((rgb[2], rgb[1], rgb[0], a)):
        np.multiply(ch, 255.0, out=_scratch(ch.shape))
        out[..., i] = _scratch(ch.shape)
    return out


_scratch_buf: Dict[tuple, np.ndarray] = {}


def _scratch(shape) -> np.ndarray:
    if shape not in _scratch_buf:
        _scratch_buf.clear()
        _scratch_buf[shape] = np.empty(shape, np.float32)
    return _scratch_buf[shape]


def over(bg, frame) -> Image.Image:
    """The frame composited over its background, as an image (for previews/tests)."""
    rgb, a = frame
    res = planar(bg) * (1 - np.clip(a, 0, 1))[None] + rgb
    return Image.fromarray((np.clip(res, 0, 1) * 255 + 0.5).astype(np.uint8).transpose(1, 2, 0))


# ---- the live window ----------------------------------------------------------------------

class Backdrop(threading.Thread):
    """Reads the screen behind the island on its own thread (a screen read waits on the
    compositor for ~15 ms, too long for the 60 fps animation thread) and keeps a blurred,
    full-size copy ready. `latest()` never blocks."""

    def __init__(self):
        super().__init__(daemon=True, name="doss-backdrop")
        self._want: Optional[tuple] = None
        self._interval = 0.5
        self._value: Optional[tuple] = None  # (env, planar image, serial)
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self.stopped = False

    def request(self, env: tuple, interval: float) -> None:
        with self._lock:
            changed = env != self._want
            self._want, self._interval = env, interval
        if changed:
            self._wake.set()

    def latest(self):
        with self._lock:
            return self._value

    def run(self):
        from . import win32layer as W
        W.per_monitor_dpi_thread()
        surface = None
        serial, last = 0, 0.0
        while not self.stopped:
            with self._lock:
                env, interval = self._want, self._interval
            fresh = self._value is not None and self._value[0] == env
            if env is None or (fresh and time.monotonic() - last < interval):
                self._wake.wait(0.03)
                self._wake.clear()
                continue
            x, y, w, h = env
            if surface is None or surface.w < w or surface.h < h:
                if surface is not None:
                    surface.close()
                surface = W.Surface(max(w, 64), max(h, 64))
            a = W.grab_screen(surface, x, y, w, h)
            img = Image.fromarray(a[..., [2, 1, 0]].copy())
            small = img.reduce(4).filter(ImageFilter.GaussianBlur(3.5))
            serial += 1
            value = (env, planar(small.resize((w, h), Image.BILINEAR)), serial)
            with self._lock:
                self._value = value
            last = time.monotonic()


class Island(threading.Thread):
    """Runs the glass window on its own thread. All public methods are thread-safe."""

    def __init__(self, on_submit: Callable[[str], None], on_menu: Callable[[], None] = lambda: None,
                 level_fn: Callable[[], float] = lambda: 0.0,
                 transcript_fn: Callable[[], str] = lambda: ""):
        super().__init__(daemon=True, name="doss-island")
        self.on_submit, self.on_menu = on_submit, on_menu
        self.level_fn, self.transcript_fn = level_fn, transcript_fn
        self._lock = threading.Lock()
        self._app_state = "sleeping"
        self._reply = ""
        self._reply_at = 0.0
        self._question = ""
        self._badge = ""
        self._typing = False
        self._typed = ""
        self._want_typing = False
        self._hover = False
        self._dismissed = False
        self.ready = threading.Event()
        self.error: Optional[BaseException] = None
        self.snapshot_path: Optional[str] = None   # debug: save the next composited frame
        self.frame_log: List[Tuple[str, float, float]] = []  # debug: (mode, dt, work ms)
        self.log_frames = False
        # Debug: NORWINDOSS_ISLAND_SNAPSHOTS=<folder> saves what the island shows in each
        # state (it is invisible to screenshots, so this is how to see it in a test run).
        import os
        self.snapshot_dir = os.environ.get("NORWINDOSS_ISLAND_SNAPSHOTS", "")
        self._snap_n = 0

    # ---- API --------------------------------------------------------------------------
    def set_state(self, state: str) -> None:
        with self._lock:
            prev, self._app_state = self._app_state, state
            if prev in ("sleeping", "idle") and state in ("listening", "speaking"):
                self._dismissed = True   # woken up: the old message is history
                self._question = ""
            if state == "thinking":
                self._reply = ""         # a new answer is on its way
            if prev == "speaking" and state != "speaking":
                self._reply_at = time.monotonic()  # reading time starts when it stops talking

    def say(self, text: str) -> None:
        with self._lock:
            self._reply, self._reply_at, self._dismissed = text, time.monotonic(), False

    def set_question(self, text: str) -> None:
        """What was asked (typed questions have no live transcript to show)."""
        with self._lock:
            self._question = text

    def append(self, text: str) -> None:
        with self._lock:
            self._reply += text
            self._reply_at = time.monotonic()
            self._dismissed = False

    def set_badge(self, text: str) -> None:
        with self._lock:
            self._badge = text

    def start_typing(self) -> None:
        with self._lock:
            self._want_typing = True

    def close(self) -> None:
        win = getattr(self, "_win", None)
        if win is not None:
            win.close()

    # ---- thread -------------------------------------------------------------------------
    def run(self):
        try:
            self._run()
        except BaseException as e:  # surfaced to the app, which falls back to plain Tk
            self.error = e
            self.ready.set()

    def _mode(self, now: float) -> str:
        with self._lock:
            st, reply, at = self._app_state, self._reply, self._reply_at
            typing, hover, dismissed = self._typing, self._hover, self._dismissed
        showing = bool(reply.strip()) and not dismissed
        if typing:
            return "typing"
        if st == "thinking":
            return st
        if st == "speaking":  # the answer, or just "Yes?" after waking (no card for that)
            return "speaking" if showing else "listening"
        if st == "listening":
            # Listening for a follow-up: keep the answer up until you start talking.
            return "card" if showing and not self.transcript_fn().strip() else "listening"
        if showing:
            dwell = min(14.0, max(4.0, 2.5 + len(reply.split()) * 0.28))
            if hover or now - at < dwell:
                return "card"
        return "hover" if hover else "rest"

    def _run(self):
        from . import win32layer as W
        W.per_monitor_dpi_thread()
        self._win = win = W.LayeredWindow(self._wndproc, 1600, 600)
        self.capture_excluded = win.capture_excluded
        mon = W.active_monitor()
        backdrop = None
        if win.capture_excluded:  # else we'd read ourselves back: feedback
            backdrop = Backdrop()
            backdrop.start()
        sw, sh, st, sc = Spring(112, 300, 0.74), Spring(30, 300, 0.74), Spring(-16, 190, 0.6), Spring(1, 320, 1.0)
        shown_mode, mode = "rest", "rest"
        level_s, history = 0.0, []
        cache: dict = {}
        hist_at = 0.0
        snap_mode, snap_at = None, 0.0
        mon_check = 0.0
        last = time.perf_counter()
        fine = False
        self.ready.set()
        frame_dt = 1 / 60
        while True:
            if not win.pump():
                break
            now = time.perf_counter()
            dt = min(now - last, 1 / 20)
            last = now
            t = time.monotonic()
            with self._lock:
                if self._want_typing:
                    self._want_typing = False
                    self._begin_typing()
            new_mode = self._mode(t)
            # Waking up on another monitor: jump there while hidden, then drop in.
            if new_mode != mode and mode in ("rest", "hover") and new_mode not in ("rest", "hover"):
                m2 = W.active_monitor()
                if m2[:4] != mon[:4]:
                    mon = m2
                    st.snap(-80)
            if mode in ("rest",) and new_mode == "rest" and t > mon_check:
                mon_check = t + 0.7
                m2 = W.active_monitor()
                if m2[:4] != mon[:4]:
                    mon = m2
                    st.snap(-60)
            mode = new_mode
            s = mon[4] / 96
            # Targets.
            with self._lock:
                reply, badge, typed = self._reply, self._badge, self._typed
            if mode in ("speaking", "card"):
                ch, _ = card_height(reply or " ", 1.0)
                tw, th, tt = CARD_W, ch, 12
            else:
                tw, th, tt = LAYOUT[mode]
            sw.target, sh.target, st.target = tw * s, th * s, tt * s
            # Cross-fade content when the mode changes.
            if mode != shown_mode:
                sc.target = 0.0
                if sc.value < 0.08:
                    shown_mode = mode
            else:
                sc.target = 1.0
            for sp in (sw, sh, st, sc):
                sp.step(dt)
            raw = self.level_fn() if shown_mode == "listening" else 0.0
            lvl = max(0.0, min(1.0, (max(raw, 0.0) * 10) ** 0.6))
            level_s += (lvl - level_s) * (0.5 if lvl > level_s else 0.15)
            if t - hist_at > 0.07:
                history, hist_at = (history + [level_s])[-5:], t
            # Where to draw (only the part on this monitor).
            mx, my, mw, mh = mon[:4]
            M = MARGIN * s
            cx_abs = mx + mw / 2
            top_abs = my + st.value
            x0 = int(cx_abs - sw.value / 2 - M)
            x1 = int(cx_abs + sw.value / 2 + M)
            y0 = int(max(my, top_abs - M))
            y1 = int(min(my + mh, top_abs + sh.value + M + 6 * s))
            bw, bh = max(1, x1 - x0), max(1, y1 - y0)
            animating = not all(sp.settled for sp in (sw, sh, st, sc)) or shown_mode in (
                "listening", "thinking", "speaking", "typing")
            if y1 <= y0 + 1:
                win.present(np.zeros((1, 1, 4), np.uint8), mx, my)
            else:
                # Background: the screen behind us, read on another thread. Sliced per frame.
                env = (int(cx_abs - 330 * s), my, int(660 * s), int(270 * s))
                bd = None
                if backdrop is not None:
                    backdrop.request(env, 0.12 if animating else 0.8)
                    bd = backdrop.latest()
                    if bd is None or bd[0] != env:  # new spot: wait briefly for the first read
                        for _ in range(20):
                            time.sleep(0.005)
                            bd = backdrop.latest()
                            if bd is not None and bd[0] == env:
                                break
                if bd is None:  # no capture (old Windows): plain dark frost
                    bd = (env, np.full((3, env[3], env[2]), 0.10, np.float32), 0)
                (ex, ey, ew, eh), image, serial = bd
                bx0, by0 = x0 - ex, y0 - ey
                if bx0 >= 0 and by0 >= 0 and bx0 + bw <= ew and by0 + bh <= eh:
                    bg = image[:, by0:by0 + bh, bx0:bx0 + bw]
                else:  # partly outside what was read: pad
                    bg = np.full((3, bh, bw), 0.12, np.float32)
                    sx0, sy0 = max(0, bx0), max(0, by0)
                    sx1, sy1 = min(ew, bx0 + bw), min(eh, by0 + bh)
                    if sx1 > sx0 and sy1 > sy0:
                        bg[:, sy0 - by0:sy1 - by0, sx0 - bx0:sx1 - bx0] = image[:, sy0:sy1, sx0:sx1]
                v = View(mode=shown_mode, cx=cx_abs - x0, top=top_abs - y0, w=sw.value, h=sh.value,
                         scale=s, t=t, level=level_s, content=sc.value, badge=badge,
                         history=history, caret=(int(t * 2) % 2 == 0),
                         bg_key=(serial, x0, y0, bw, bh))
                v.title = TITLES.get(shown_mode, "")
                with self._lock:
                    question = self._question
                v.text = {"listening": self.transcript_fn(),
                          "thinking": question or self.transcript_fn(),
                          "typing": typed}.get(shown_mode, reply)
                if self.snapshot_dir and shown_mode != snap_mode and sc.value > 0.97 and \
                        all(sp.settled for sp in (sw, sh, st)):
                    if t - snap_at > 0.25:
                        import os
                        self._snap_n += 1
                        self.snapshot_path = os.path.join(
                            self.snapshot_dir, f"island-{self._snap_n:02d}-{shown_mode}.png")
                        snap_mode = shown_mode
                    snap_at = t
                frame = render_frame(bg, v, cache)
                win.present(to_bgra(frame), x0, y0)
                if self.snapshot_path:
                    path, self.snapshot_path = self.snapshot_path, None
                    over(bg, frame).save(path)
            if animating != fine:
                W.fine_timer(animating)
                fine = animating
            if self.log_frames:
                self.frame_log.append((shown_mode, dt, (time.perf_counter() - now) * 1000))
            frame_dt = 1 / 60 if animating else 1 / 12
            spare = frame_dt - (time.perf_counter() - now)
            if spare > 0:
                time.sleep(spare)
        if fine:
            W.fine_timer(False)
        if backdrop is not None:
            backdrop.stopped = True

    # ---- input ---------------------------------------------------------------------------
    def _begin_typing(self):  # lock held
        from . import win32layer as W
        self._typing, self._typed = True, ""
        W.set_activatable(self._win.hwnd, True)

    def _end_typing(self, submit: bool):
        from . import win32layer as W
        with self._lock:
            text, self._typing, self._typed = self._typed.strip(), False, ""
        W.set_activatable(self._win.hwnd, False)
        if submit and text:
            self.on_submit(text)

    def _wndproc(self, hwnd, msg, wp, lp):
        from . import win32layer as W
        try:
            if msg == W.WM_MOUSEMOVE:
                if not self._hover:
                    self._hover = True
                    self._win.track_leave()
                return 0
            if msg == W.WM_MOUSELEAVE:
                self._hover = False
                return 0
            if msg == W.WM_SETCURSOR:
                W.user32.SetCursor(W.user32.LoadCursorW(None, ctypes_hand()))
                return 1
            if msg == W.WM_MOUSEACTIVATE:
                return W.MA_NOACTIVATE if not self._typing else 1
            if msg == W.WM_LBUTTONUP:
                with self._lock:
                    if self._typing:
                        return 0
                    if self._reply.strip() and not self._dismissed and self._app_state not in (
                            "listening", "thinking", "speaking"):
                        self._dismissed = True  # click a reply card to put it away
                        return 0
                    self._begin_typing()
                return 0
            if msg == W.WM_RBUTTONUP:
                self.on_menu()
                return 0
            if msg == W.WM_CHAR and self._typing:
                ch = chr(wp)
                if ch == "\r":
                    self._end_typing(True)
                elif ch == "\x1b":
                    self._end_typing(False)
                elif ch == "\b":
                    with self._lock:
                        self._typed = self._typed[:-1]
                elif ch == "\x16":  # Ctrl+V
                    paste = " ".join(W.clipboard_text().split())
                    with self._lock:
                        self._typed += paste
                elif ch == "\x7f":  # Ctrl+Backspace: delete a word
                    with self._lock:
                        self._typed = self._typed.rstrip().rpartition(" ")[0]
                elif ch.isprintable():
                    with self._lock:
                        self._typed += ch
                return 0
            if msg == W.WM_ACTIVATE and (wp & 0xFFFF) == 0 and self._typing:
                self._end_typing(False)  # clicked elsewhere
                return 0
            if msg == W.WM_DESTROY:
                W.user32.PostQuitMessage(0)
                return 0
        except Exception:
            pass
        return W.user32.DefWindowProcW(hwnd, msg, wp, lp)


def ctypes_hand():
    import ctypes
    return ctypes.c_void_p(32649)  # IDC_HAND
