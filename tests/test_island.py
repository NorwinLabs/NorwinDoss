"""The glass island's pure parts (geometry, springs, text fitting, rendering) and the
eye-tracking view's drawing. Needs numpy and Pillow; skipped without them."""

import math
import unittest

try:
    import numpy as np
    from PIL import Image
    HAVE = True
except ImportError:  # pragma: no cover
    HAVE = False

try:  # the eye-tracking view is a Tk window; some Linux Pythons ship without Tk
    import tkinter  # noqa: F401
    HAVE_TK = True
except ImportError:  # pragma: no cover
    HAVE_TK = False


@unittest.skipUnless(HAVE, "needs numpy and Pillow")
class IslandTests(unittest.TestCase):
    def test_spring_settles_on_target_with_a_little_overshoot(self):
        from norwindoss.island import Spring
        s = Spring(0, 260, 0.7)
        s.target = 100
        peak = 0
        for _ in range(240):  # 2 s at 120 fps
            s.step(1 / 120)
            peak = max(peak, s.value)
        self.assertTrue(s.settled)
        self.assertAlmostEqual(s.value, 100, delta=0.1)
        self.assertGreater(peak, 100)        # fluid: overshoots ...
        self.assertLess(peak, 110)           # ... but only slightly

    def test_spring_is_stable_with_big_time_steps(self):
        from norwindoss.island import Spring
        s = Spring(0, 300, 0.74)
        s.target = 50
        for _ in range(20):
            s.step(1 / 20)  # a slow frame must not blow it up
        self.assertAlmostEqual(s.value, 50, delta=1)

    def test_rounded_shape_distance(self):
        from norwindoss.island import _rounded
        cols = np.arange(0, 200)
        sdf, gx, gy = _rounded(100, 50, 160, 60, 30, cols, 100)
        self.assertLess(sdf[50, 100], -25)        # centre is deep inside
        self.assertGreater(sdf[0, 0], 0)          # corner is outside
        self.assertAlmostEqual(float(sdf[50, 20]), 0.5, delta=1)  # left edge is at x=20
        self.assertLess(gx[50, 25], 0)            # gradient points out of the left edge
        self.assertGreater(gy[78, 100], 0)        # ... and out of the bottom edge

    def test_glass_matches_whole_frame_math_in_the_middle(self):
        # glass() computes the straight middle as one repeated column; it must match
        # the end-cap path, which does every pixel.
        from norwindoss.island import glass
        rng = np.random.default_rng(1)
        bg = rng.random((3, 120, 400), dtype=np.float32)
        col, alpha, inside = glass(bg, 200, 20, 340, 70, 35, 1.0)
        self.assertEqual(col.shape, (3, 120, 400))
        self.assertTrue((alpha >= 0).all() and (alpha <= 1.0001).all())
        self.assertTrue((col <= alpha[None] + 1e-5).all())  # premultiplied
        self.assertAlmostEqual(float(inside[55, 200]), 1.0)
        self.assertEqual(float(inside[5, 200]), 0.0)
        self.assertGreater(float(alpha[100, 200]), 0)  # shadow under the glass

    def test_shortcut_is_seamless(self):
        # The repeated middle column must equal the full per-pixel result everywhere,
        # especially where the straight edge turns into the curve.
        from norwindoss.island import _fields, glass
        rng = np.random.default_rng(0)
        for (W, H, w, h, r, s) in ((708, 165, 630, 99, 49.5, 1.5), (918, 231, 840, 190, 39, 1.5),
                                   (300, 80, 200, 30, 15, 1.0), (500, 120, 420, 58, 26, 1.0)):
            bg = rng.random((3, H, W), dtype=np.float32)
            col, alpha, inside = glass(bg, W / 2, 18, w, h, r, s)
            ins, shadow, lift, sy, sx = _fields(np.arange(W), W / 2, 18, w, h, r, s, H, W)
            k = 0.42 + 0.30 * float(bg[:, ::4, ::4].mean())
            ref = np.take(bg.reshape(3, -1), sy * W + sx, axis=1) * (1 - k)
            ref += (np.array([0.05, 0.06, 0.09], np.float32) * k)[:, None, None] + lift[None]
            ref = np.clip(ref, 0, 1) * ins[None]
            self.assertLess(float(np.abs(col - ref).max()), 1e-4, (W, w, h, r))
            self.assertLess(float(np.abs(alpha - (ins + shadow)).max()), 1e-5)

    def test_render_every_mode(self):
        from norwindoss.island import (CARD_W, LAYOUT, MARGIN, TITLES, View, card_height,
                                       render_frame, to_bgra)
        s = 1.5
        for mode in ("rest", "hover", "listening", "thinking", "typing", "speaking", "card"):
            if mode in ("speaking", "card"):
                w, h, top = CARD_W, card_height("Hello there.")[0], 12
            else:
                w, h, top = LAYOUT[mode]
            W, H = int((w + 2 * MARGIN) * s), int((max(top, 0) + h + MARGIN + 6) * s)
            bg = Image.new("RGB", (W, H), (200, 120, 60))
            v = View(mode=mode, cx=W / 2, top=top * s, w=w * s, h=h * s, scale=s, t=1.0,
                     level=0.5, text="Hello there.", title=TITLES.get(mode, ""), badge="◉ Eye control")
            out = to_bgra(render_frame(bg, v))
            self.assertEqual(out.shape, (H, W, 4), mode)
            self.assertTrue((out[..., :3] <= out[..., 3:4].astype(int) + 1).all(), mode)
            self.assertGreater(int(out[..., 3].max()), 200, mode)

    def test_cache_gives_identical_frames(self):
        from norwindoss.island import View, render_frame, to_bgra
        bg = Image.new("RGB", (600, 160), (30, 60, 90))
        v = View(mode="listening", cx=300, top=18, w=520, h=99, scale=1.5, t=2.0, text="hi",
                 title="Listening", bg_key=1)
        cache = {}
        a = to_bgra(render_frame(bg, v, cache))
        b = to_bgra(render_frame(bg, v, cache))
        c = to_bgra(render_frame(bg, v, cache))
        self.assertTrue((a == b).all() and (b == c).all())

    def test_fit_tail_cuts_at_words(self):
        from norwindoss.island import fit_tail, font
        f = font(14)
        text = "what is the weather going to be like tomorrow afternoon"
        out = fit_tail(text, f, 200)
        self.assertTrue(out.startswith("…"))
        self.assertTrue(text.endswith(out[1:]))
        self.assertIn(out[1:].split(" ")[0], text.split(" "))  # whole first word
        self.assertLessEqual(f.getlength(out), 200)
        self.assertEqual(fit_tail("short", f, 200), "short")

    def test_wrap(self):
        from norwindoss.island import font, wrap
        f = font(15)
        lines = wrap("one two three four five six seven eight nine ten " * 3, f, 150)
        self.assertGreater(len(lines), 3)
        self.assertTrue(all(f.getlength(line) <= 150 for line in lines))


@unittest.skipUnless(HAVE, "needs numpy and Pillow")
class IslandStateTests(unittest.TestCase):
    def test_what_the_island_shows(self):
        import time
        from norwindoss.island import Island
        heard = [""]
        isl = Island(lambda t: None, transcript_fn=lambda: heard[0])  # not started: no window
        isl.say("Hi, I'm Doss.")
        now = time.monotonic
        self.assertEqual(isl._mode(now()), "card")            # greeting shows
        self.assertEqual(isl._mode(now() + 60), "rest")       # ... then tucks away
        isl.set_state("speaking")                              # woke up, says "Yes?"
        self.assertEqual(isl._mode(now()), "listening")       # not the old greeting
        isl.set_state("listening")
        heard[0] = "what is"
        self.assertEqual(isl._mode(now()), "listening")
        isl.set_state("thinking")
        heard[0] = ""
        self.assertEqual(isl._mode(now()), "thinking")
        isl.set_state("speaking")
        isl.append("Paris.")
        self.assertEqual(isl._mode(now()), "speaking")
        isl.set_state("listening")                             # follow-up window
        self.assertEqual(isl._mode(now()), "card")            # answer stays readable
        heard[0] = "and"
        self.assertEqual(isl._mode(now()), "listening")       # until you talk again
        isl.set_state("sleeping")
        heard[0] = ""
        self.assertEqual(isl._mode(now()), "card")
        isl._hover = True
        self.assertEqual(isl._mode(now() + 60), "card")       # hovering keeps it up
        isl._hover = False
        self.assertEqual(isl._mode(now() + 60), "rest")


@unittest.skipUnless(HAVE and HAVE_TK, "needs numpy, Pillow and tkinter")
class EyeViewDrawingTests(unittest.TestCase):
    def fake_face(self):
        # 478 points: a ring for the face, eyes around (220,200) and (300,200).
        pts = [(320 + 120 * math.cos(i / 478 * 6.283), 240 + 150 * math.sin(i / 478 * 6.283))
               for i in range(478)]
        from norwindoss import eyetrack as E
        for out, inn, top, bot, iris, cx in ((E.R_OUT, E.R_IN, E.R_TOP, E.R_BOT, E.R_IRIS, 220),
                                             (E.L_OUT, E.L_IN, E.L_TOP, E.L_BOT, E.L_IRIS, 300)):
            pts[out], pts[inn] = (cx - 25, 200), (cx + 25, 200)
            pts[top], pts[bot] = (cx, 190), (cx, 210)
            pts[iris] = (cx + 5, 200)
            for k in range(1, 5):
                a = k * 1.57
                pts[iris + k] = (cx + 5 + 8 * math.cos(a), 200 + 8 * math.sin(a))
        pts[E.NOSE] = (260, 250)
        return pts

    def test_iris_geometry(self):
        from norwindoss import eyetrack as E
        from norwindoss.eyeview import iris_geometry
        (cx, cy), r, (ox, oy) = iris_geometry(self.fake_face(), E.R_IRIS, E.R_OUT, E.R_IN,
                                              E.R_TOP, E.R_BOT)
        self.assertEqual((cx, cy), (225, 200))
        self.assertAlmostEqual(r, 8, delta=0.01)
        self.assertAlmostEqual(ox, 0.1)   # 5 px right of centre in a 50 px eye
        self.assertAlmostEqual(oy, 0.0)

    def test_draw_face_map_and_stats(self):
        from norwindoss.eyeview import draw_face, draw_map, draw_stats
        from norwindoss.monitors import Monitor
        cam = Image.new("RGB", (640, 480), (90, 90, 90))
        for pts, closed in ((self.fake_face(), False), (self.fake_face(), True), (None, False)):
            out = draw_face(cam, pts, closed, [0.5, 0.0, 0.0, 0.5])
            self.assertEqual(out.size, (640, 480))
        mons = [Monitor(0, 0, 1280, 720, True, 0, 0, 1920, 1080),
                Monitor(1280, 0, 1920, 1080, False, 1920, 0, 1920, 1080)]
        m = draw_map(mons, (2500, 500), [(2400, 500), (2450, 500)], (100, 100))
        self.assertEqual(m.size, (300, 170))
        self.assertEqual(draw_stats(None).size, draw_stats({"fps": 30, "points": [1], "closed": False,
                                                            "features": [0.5, 0, 0, 0.5],
                                                            "enabled": True, "calibrated": True}).size)


if __name__ == "__main__":
    unittest.main()
