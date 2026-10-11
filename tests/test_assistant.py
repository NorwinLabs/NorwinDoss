import socket
import unittest

from norwindoss import offline
from norwindoss.assistant import Assistant
from norwindoss.backends import Backend


class Fake(Backend):
    def __init__(self):
        self.seen = []

    def stream(self, messages, temperature, max_tokens):
        self.seen.append(messages)
        yield "echo: "
        yield messages[-1]["content"]


class Boom(Backend):
    def stream(self, messages, temperature, max_tokens):
        raise RuntimeError("down")
        yield


class AssistantTests(unittest.TestCase):
    def test_streams_and_records(self):
        a = Assistant(Fake())
        self.assertEqual("".join(a.ask("hi")), "echo: hi")
        self.assertEqual([m["role"] for m in a.history], ["user", "assistant"])

    def test_trims_old_turns_but_keeps_system(self):
        f = Fake()
        a = Assistant(f, context_tokens=200, max_tokens=50)
        for i in range(30):
            "".join(a.ask(f"message number {i} " * 3))
        win = f.seen[-1]
        self.assertEqual(win[0]["role"], "system")
        self.assertLess(len(win), 20)
        self.assertEqual(win[1]["role"], "user")

    def test_failed_turn_is_dropped(self):
        a = Assistant(Boom())
        with self.assertRaises(RuntimeError):
            list(a.ask("hi"))
        self.assertEqual(a.history, [])


class OfflineTests(unittest.TestCase):
    def test_blocks_remote_allows_loopback(self):
        offline.install()
        s = socket.socket()
        with self.assertRaises(offline.OfflineError):
            s.connect(("93.184.216.34", 80))
        with self.assertRaises(offline.OfflineError):
            s.connect(("example.com", 80))
        s.close()
        self.assertTrue(offline._is_local(("127.0.0.1", 1)))


if __name__ == "__main__":
    unittest.main()


class VoiceTests(unittest.TestCase):
    def test_split_sentences(self):
        from norwindoss.voice import split_sentences
        out = list(split_sentences(["Hello the", "re. How are", " you? Fine"]))
        self.assertEqual(out, ["Hello there.", "How are you?", "Fine"])

    def test_run_turn_speaks_each_sentence(self):
        import io
        from norwindoss.cli import run_turn

        class B(Backend):
            def stream(self, m, t, n):
                yield from ["One. Tw", "o! Thr", "ee"]

        class Spk:
            said = []
            def say(self, t): self.said.append(t)

        spk, buf = Spk(), io.StringIO()
        run_turn(Assistant(B()), "x", out=buf, speaker=spk)
        self.assertEqual(spk.said, ["One.", "Two!", "Three"])
        self.assertEqual(buf.getvalue(), "One. Two! Three\n")


class WakeTests(unittest.TestCase):
    def test_heard_wake(self):
        from norwindoss.voice import heard_wake
        self.assertTrue(heard_wake("hey Doss what's up"))
        self.assertTrue(heard_wake("doss"))
        self.assertFalse(heard_wake("the dossier is ready"))
        self.assertFalse(heard_wake(""))

    def test_voice_loop_flow(self):
        import io, contextlib
        from norwindoss.cli import voice_loop

        class L:
            def __init__(self): self.script = ["doss tell me a joke", None, "quit"]; self.wakes = 0
            def wait_for_wake(self, w): self.wakes += 1
            def listen(self, timeout=None): return self.script.pop(0)

        class Spk:
            said = []
            def say(self, t): self.said.append(t)

        class B(Backend):
            def stream(self, m, t, n):
                self.q = m[-1]["content"]
                yield "Ha."

        b, spk, l = B(), Spk(), L()
        with contextlib.redirect_stdout(io.StringIO()):
            voice_loop(Assistant(b), l, spk, ["doss"])
        self.assertEqual(b.q, "tell me a joke")   # wake word stripped
        self.assertEqual(l.wakes, 2)              # slept after silence, woke again
        self.assertEqual(spk.said, ["Yes?", "Ha.", "Yes?", "Goodbye."])


class StartupTests(unittest.TestCase):
    def test_build_command_adds_gui_and_quotes(self):
        from norwindoss import winstartup
        cmd = winstartup.build_command(["--voice", "--piper-voice", "C:\\My Voices\\a.onnx"])
        self.assertIn("-m norwindoss", cmd)
        self.assertIn("--gui", cmd)
        self.assertIn('"C:\\My Voices\\a.onnx"', cmd)


class SettingsTests(unittest.TestCase):
    def test_roundtrip_and_argv(self):
        import tempfile
        from pathlib import Path
        from norwindoss.settings import Settings
        from norwindoss.cli import build_parser

        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            s = Settings(model="m.gguf", voice=True, wake_word="doss, hey computer", ctx=2048)
            s.save(p)
            self.assertEqual(Settings.load(p), s)
            args = build_parser().parse_args(s.to_argv())
            self.assertTrue(args.gui and args.voice)
            self.assertEqual(args.wake_word, ["doss", "hey", "computer"])
            self.assertEqual((args.model, args.ctx), ("m.gguf", 2048))
            self.assertEqual(Settings.load(Path(d) / "missing.json"), Settings())
