"""Voice choice and tuning: catalog, settings round trip, spoken tuning commands."""

import math
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from norwindoss import voices as V
from norwindoss.settings import Settings
from norwindoss.voice import command_key


class VoiceTuningTests(unittest.TestCase):
    def test_speed_and_pitch_math(self):
        self.assertEqual(V.piper_length_scale(1.0, 1.0, 1.0), 1.0)
        self.assertAlmostEqual(V.piper_length_scale(1.0, 2.0, 1.0), 0.5)   # faster = shorter
        # raising pitch by resampling also shortens it: synthesize that much longer
        self.assertAlmostEqual(V.piper_length_scale(1.0, 1.0, 1.2), 1.2)
        self.assertEqual(V.sapi_rate(1.0), 0)
        self.assertEqual(V.sapi_rate(3.0), 10)
        self.assertEqual(V.sapi_rate(1 / 3), -10)
        self.assertEqual(V.sapi_rate(100), 10)
        self.assertEqual(V.clamp(5, V.SPEED), V.SPEED[1])

    def test_resample_pitch(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("numpy")
        a = np.sin(np.linspace(0, 200 * math.pi, 22050)).astype(np.float32)
        up = V.resample_pitch(a, 1.25)
        self.assertEqual(len(up), int(22050 / 1.25))
        self.assertEqual(up.dtype, np.float32)
        self.assertIs(V.resample_pitch(a, 1.0), a)

    def test_catalog_urls_and_files(self):
        ids = [v.id for v in V.CATALOG]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("en_GB-alan-medium", ids)
        spec = next(v for v in V.CATALOG if v.id == "en_GB-alan-medium").model_spec()
        self.assertEqual([n for _, n in spec.files],
                         ["en_GB-alan-medium.onnx", "en_GB-alan-medium.onnx.json"])
        self.assertTrue(spec.files[0][0].endswith(
            "/piper-voices/resolve/main/en/en_GB/alan/medium/en_GB-alan-medium.onnx"))

    def test_options_list_installed_then_downloadable_then_windows(self):
        with tempfile.TemporaryDirectory() as d:
            m = Path(d) / "models"
            m.mkdir()
            (m / "en_GB-alan-medium.onnx").write_bytes(b"x")
            (m / "en_GB-alan-medium.onnx.json").write_text("{}")
            (m / "half-a-voice.onnx").write_bytes(b"x")          # no .json: not a voice
            with mock.patch.object(V, "search_dirs", lambda: [Path(d)]), \
                    mock.patch.object(V, "windows_voices", lambda: ["Microsoft Zira Desktop"]):
                opts = V.options()
                self.assertEqual(opts[0].label, "Alan (British, male) - butler")
                self.assertTrue(opts[0].installed)
                self.assertNotIn("half-a-voice", " ".join(o.label for o in opts))
                self.assertFalse(any(o.spec and o.spec.id == "en_GB-alan-medium" and not o.installed
                                     for o in opts))  # not offered twice
                self.assertEqual(opts[-1].choice, "windows:Microsoft Zira Desktop")
                # a catalog voice chosen by file name resolves to the installed file
                self.assertEqual(V.ensure_installed("en_GB-alan-medium.onnx"),
                                 str(m / "en_GB-alan-medium.onnx"))
        self.assertEqual(V.windows_name("windows:Microsoft David Desktop"), "Microsoft David Desktop")
        self.assertEqual(V.describe("windows:X"), "Windows: X")

    def test_settings_carry_voice_tuning_to_the_agent(self):
        s = Settings(piper_voice="windows:Microsoft Zira Desktop", voice_speed=1.3,
                     voice_pitch=0.9, voice_volume=0.7)
        a = s.to_argv()
        from norwindoss.cli import build_parser
        args = build_parser().parse_args(a)
        self.assertEqual(args.piper_voice, "windows:Microsoft Zira Desktop")
        self.assertEqual((args.voice_speed, args.voice_pitch, args.voice_volume), (1.3, 0.9, 0.7))

    def test_polite_commands(self):
        self.assertEqual(command_key("Could you talk a bit faster, please?"), "talk faster")
        self.assertEqual(command_key("can you please speak a little slower"), "speak slower")
        self.assertEqual(command_key("louder please"), "louder")
        self.assertEqual(command_key("what time is it"), "what time is it")

    def test_spoken_tuning_changes_and_saves(self):
        from norwindoss.app import voice_tuning_commands

        class FakeSpeaker:
            speed = pitch = volume = 1.0

            def tune(self, speed=None, pitch=None, volume=None):
                for k, v in (("speed", speed), ("pitch", pitch), ("volume", volume)):
                    if v is not None:
                        setattr(self, k, V.clamp(v, {"speed": V.SPEED, "pitch": V.PITCH,
                                                     "volume": V.VOLUME}[k]))
        sp = FakeSpeaker()
        saved = {}
        with mock.patch("norwindoss.settings.Settings.save",
                        lambda self: saved.update(speed=self.voice_speed)), \
                mock.patch("norwindoss.settings.Settings.load", classmethod(lambda cls: Settings())):
            cmds = voice_tuning_commands(sp)
            self.assertEqual(cmds["talk faster"](), "Okay, I'll talk faster.")
            self.assertAlmostEqual(sp.speed, 1.15)
            self.assertAlmostEqual(saved["speed"], 1.15)
            for _ in range(20):
                cmds["talk faster"]()
            self.assertEqual(sp.speed, V.SPEED[1])
            self.assertEqual(cmds["talk faster"](), "That's as far as I go.")
            self.assertEqual(cmds["normal speed"](), "Back to normal.")
            self.assertEqual(sp.speed, 1.0)


if __name__ == "__main__":
    unittest.main()
