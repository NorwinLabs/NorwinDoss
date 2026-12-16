import math
import tempfile
import unittest
from pathlib import Path

from norwindoss import eyetrack as E
from norwindoss.monitors import Monitor, layout_key, monitor_at, nearest_phys, phys_to_logical
from norwindoss.overlay import fit_text, level_to_unit
from norwindoss.settings import Settings
from norwindoss.voice import heard_wake, strip_wake, wake_grammar


class WakeTests(unittest.TestCase):
    def test_grammar_has_hey_phrases(self):
        g = wake_grammar(["doss"])
        self.assertIn("hey doss", g)
        self.assertIn("doss", g)
        self.assertEqual(g[-1], "[unk]")

    def test_heard_and_strip(self):
        self.assertTrue(heard_wake("hey doss"))
        self.assertFalse(heard_wake("hey there"))
        self.assertEqual(strip_wake("hey doss what time is it"), "what time is it")
        self.assertEqual(strip_wake("Hey, Doss, open notes"), "open notes")
        self.assertEqual(strip_wake("what is a boss fight", ["doss", "boss"]), "what is a boss fight")


# Three 1920x1080 screens side by side: primary at 150% scaling, the others at 125%.
# In the app's (DPI-unaware) coordinates they look like different sizes with a gap.
THREE = [
    Monitor(0, 0, 1280, 720, True, 0, 0, 1920, 1080),
    Monitor(-1536, -397, 1536, 864, False, -1920, -496, 1920, 1080),
    Monitor(1536, -403, 1536, 864, False, 1920, -504, 1920, 1080),
]


class MonitorTests(unittest.TestCase):
    def test_logical_physical_round_trip(self):
        right = THREE[2]
        self.assertEqual(right.to_phys(1536 + 768, -403 + 432), (2880, 36))  # measured on Windows
        for m in THREE:
            x, y = m.to_phys(m.x + 100, m.y + 50)
            lx, ly = m.to_logical(x, y)
            self.assertAlmostEqual(lx, m.x + 100)
            self.assertAlmostEqual(ly, m.y + 50)

    def test_snap_off_screen_points(self):
        self.assertIs(nearest_phys(THREE, 5000, 0), THREE[2])
        x, y = phys_to_logical(THREE, 99999, 99999)  # far bottom-right -> right screen corner
        self.assertTrue(THREE[2].contains(x, y))
        x, y = phys_to_logical(THREE, 1919, 500)     # right edge of the primary
        self.assertTrue(THREE[0].contains(x, y))
        self.assertIs(monitor_at(THREE, 1500, 100), THREE[2])  # logical gap -> nearest
        self.assertIs(monitor_at(THREE, 1300, 100), THREE[0])

    def test_targets_cover_every_monitor(self):
        t = E.desktop_targets(THREE)
        self.assertEqual(len(t), 15)                      # 5 dots each with 3 screens
        self.assertEqual({m for m, _ in t}, set(THREE))
        for m, (x, y) in t:
            self.assertTrue(m.contains(x, y))
        self.assertEqual(t[0][0], THREE[1])               # sweeps left to right
        self.assertEqual(len(E.desktop_targets(THREE[:2])), 18)

    def test_fit_across_monitors(self):
        # Gaze angle grows with physical distance, so a fit in physical pixels works
        # across screens with different scaling.
        feats, goals = [], []
        for m, (x, y) in E.desktop_targets(THREE):
            px, py = m.to_phys(x, y)
            for k in range(5):
                feats.append([px / 5760 + 0.001 * k, py / 1080, px / 9000, py / 4000 - 0.001 * k])
                goals.append((px, py))
        mapper = E.GazeMapper.fit(feats, goals, layout_key(THREE), ridge=1e-4)
        self.assertLess(mapper.error(feats, goals), 40)


class GazeTests(unittest.TestCase):
    def test_features_follow_iris(self):
        pts = [(0.0, 0.0)] * 478

        def face(shift):
            p = list(pts)
            p[E.R_OUT], p[E.R_IN], p[E.R_TOP], p[E.R_BOT] = (100, 100), (140, 100), (120, 95), (120, 105)
            p[E.L_IN], p[E.L_OUT], p[E.L_TOP], p[E.L_BOT] = (160, 100), (200, 100), (180, 95), (180, 105)
            p[E.R_IRIS] = (120 + shift, 100)
            p[E.L_IRIS] = (180 + shift, 100)
            p[E.NOSE] = (150, 130)
            return p

        left, mid, right = (E.gaze_features(face(s))[0] for s in (-8, 0, 8))
        self.assertAlmostEqual(mid, 0.5, places=6)
        self.assertLess(left, mid)
        self.assertGreater(right, mid)

    def test_fit_recovers_mapping(self):
        feats, goals = [], []
        for x, y in E.calibration_targets(1920, 1080):
            for k in range(6):
                h = x / 1920 + 0.002 * k
                v = y / 1080 - 0.001 * k
                feats.append([h, v, 0.1 * h + 0.01 * k, 0.05 * v])
                goals.append((x + 2 * k, y))
        one = layout_key([Monitor(0, 0, 1920, 1080, True)])
        m = E.GazeMapper.fit(feats, goals, one, ridge=1e-4)
        self.assertLess(m.error(feats, goals), 25)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "cal.json"
            m.save(path)
            self.assertIsNotNone(E.GazeMapper.load(one, path))
            self.assertIsNone(E.GazeMapper.load(layout_key(THREE), path))  # monitors changed

    def test_fit_needs_samples(self):
        with self.assertRaises(ValueError):
            E.GazeMapper.fit([[0, 0, 0, 0]] * 3, [(0, 0)] * 3, [[0, 0, 100, 100]])

    def test_one_euro_smooths_noise(self):
        f = E.OneEuro()
        out = [f(500 + (8 if i % 2 else -8), i / 30) for i in range(60)]
        self.assertLess(max(out[30:]) - min(out[30:]), 8)

    def test_blink_click(self):
        b = E.BlinkClicker()
        self.assertFalse(b.update(True, 0.0))
        self.assertFalse(b.update(False, 0.15))  # normal blink
        b.update(True, 1.0)
        self.assertTrue(b.update(False, 1.6))    # deliberate blink
        b.update(True, 2.0)
        self.assertFalse(b.update(False, 5.0))   # eyes shut too long


class OverlayAndSettingsTests(unittest.TestCase):
    def test_overlay_helpers(self):
        self.assertEqual(level_to_unit(0), 0)
        self.assertEqual(level_to_unit(5), 1)
        self.assertTrue(fit_text("x" * 100, 20).startswith("…"))
        self.assertEqual(len(fit_text("x" * 100, 20)), 20)

    def test_settings_flags(self):
        s = Settings(eye_tracking=True, blink_click=True, overlay=False, camera=2,
                     face_model="m.task")
        a = s.to_argv()
        for flag in ("--eye-tracking", "--blink-click", "--no-overlay"):
            self.assertIn(flag, a)
        self.assertEqual(a[a.index("--camera") + 1], "2")
        self.assertEqual(a[a.index("--face-model") + 1], "m.task")
        from norwindoss.cli import build_parser
        build_parser().parse_args(a)  # the agent accepts what settings produce


if __name__ == "__main__":
    unittest.main()
