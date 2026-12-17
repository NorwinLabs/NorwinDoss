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

    def test_save_and_load_roundtrip(self):
        import tempfile
        from pathlib import Path
        a = Assistant(Fake())
        "".join(a.ask("hi"))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "chat.json"
            a.save(p)
            self.assertEqual([f.name for f in Path(d).iterdir()], ["chat.json"])  # no temp left
            b = Assistant(Fake())
            b.load(p)
            self.assertEqual(b.history, a.history)

    def test_load_rejects_files_that_are_not_conversations(self):
        import json
        import tempfile
        from pathlib import Path
        a = Assistant(Fake())
        "".join(a.ask("keep me"))
        before = list(a.history)
        with tempfile.TemporaryDirectory() as d:
            for bad in ({"role": "user"}, [{"role": "user"}], [{"role": "hacker", "content": "x"}],
                        [{"role": "user", "content": 5}], ["text"]):
                p = Path(d) / "bad.json"
                p.write_text(json.dumps(bad), encoding="utf-8")
                with self.assertRaises(ValueError, msg=bad):
                    a.load(p)
                self.assertEqual(a.history, before)  # the current chat is kept
            p.write_text("not json", encoding="utf-8")
            with self.assertRaises(ValueError):
                a.load(p)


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
        self.assertTrue(offline._is_local(("::1", 1, 0, 0)))
        self.assertTrue(offline._is_local(("localhost", 1)))
        self.assertFalse(offline._is_local(("10.0.0.5", 1)))

    def test_blocks_udp_and_dns(self):
        offline.install()
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            with self.assertRaises(offline.OfflineError):
                u.sendto(b"x", ("8.8.8.8", 53))
            with self.assertRaises(offline.OfflineError):
                u.sendto(b"x", 0, ("8.8.8.8", 53))
            if hasattr(u, "sendmsg"):
                with self.assertRaises(offline.OfflineError):
                    u.sendmsg([b"x"], [], 0, ("8.8.8.8", 53))
            # Loopback still works (the local Ollama server, for instance).
            r = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                r.bind(("127.0.0.1", 0))
                u.sendto(b"ping", r.getsockname())
                r.settimeout(2)
                self.assertEqual(r.recv(10), b"ping")
            finally:
                r.close()
        finally:
            u.close()
        for lookup in (lambda: socket.getaddrinfo("example.com", 80),
                       lambda: socket.gethostbyname("example.com"),
                       lambda: socket.gethostbyname_ex("example.com"),
                       lambda: socket.gethostbyaddr("8.8.8.8"),
                       lambda: socket.create_connection(("example.com", 80), timeout=1)):
            with self.assertRaises(offline.OfflineError):
                lookup()
        # Names that never leave the machine still resolve.
        self.assertTrue(socket.getaddrinfo("localhost", 80))
        self.assertTrue(socket.getaddrinfo("127.0.0.1", 80))
        self.assertTrue(socket.getaddrinfo(None, 80))
        self.assertIsInstance(socket.getfqdn("8.8.8.8"), str)  # falls back without DNS


class OllamaTests(unittest.TestCase):
    """The Ollama backend against a fake server on loopback (allowed offline)."""

    def serve(self, status, lines):
        import http.server
        import threading

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send_response(status)
                self.end_headers()
                for line in lines:
                    self.wfile.write(line.encode() + b"\n")

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_address[1]}"

    def test_streams_reply(self):
        from norwindoss.backends import OllamaBackend
        host = self.serve(200, ['{"message": {"content": "Hel"}}',
                                '{"message": {"content": "lo"}, "done": true}'])
        b = OllamaBackend("m", host)
        self.assertEqual("".join(b.stream([{"role": "user", "content": "hi"}], 0.5, 9)), "Hello")

    def test_clear_errors(self):
        from norwindoss.backends import OllamaBackend
        host = self.serve(404, ['{"error": "model \'m\' not found"}'])
        with self.assertRaisesRegex(RuntimeError, "model 'm' not found"):
            list(OllamaBackend("m", host).stream([], 0.5, 9))
        import socket
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()  # nothing listens here now
        with self.assertRaisesRegex(RuntimeError, "Is Ollama running"):
            list(OllamaBackend("m", f"http://127.0.0.1:{port}").stream([], 0.5, 9))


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

    def test_voice_loop_waits_for_typed_question(self):
        """Spoken questions take the same lock as typed ones, so the model and the
        conversation are never used by both at once."""
        import io, contextlib, threading
        from norwindoss.cli import voice_loop

        lock = threading.Lock()
        events = []

        class L:
            script = ["what's up", "quit"]
            def wait_for_wake(self, w): pass
            def listen(self, timeout=None): return self.script.pop(0)

        class Spk:
            def say(self, t): pass

        class B(Backend):
            def stream(self, m, t, n):
                events.append(("answering", lock.locked()))
                yield "Not much."

        lock.acquire()  # a typed question is being answered
        done = threading.Event()

        def run():
            with contextlib.redirect_stdout(io.StringIO()):
                voice_loop(Assistant(B()), L(), Spk(), ["doss"], turn_lock=lock)
            done.set()

        threading.Thread(target=run, daemon=True).start()
        self.assertFalse(done.wait(0.3))   # the spoken question waits its turn
        self.assertEqual(events, [])
        lock.release()
        self.assertTrue(done.wait(5))
        self.assertEqual(events, [("answering", True)])
        self.assertFalse(lock.locked())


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

    def test_damaged_settings_fall_back_to_defaults(self):
        import json
        import tempfile
        from pathlib import Path
        from norwindoss.settings import Settings

        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            p.write_text(json.dumps({"ctx": "8192", "temperature": "hot", "voice": "false",
                                     "model": None, "gpu_layers": 3.5, "camera": True,
                                     "max_tokens": 1e999, "unknown": 1}), encoding="utf-8")
            s = Settings.load(p)
            self.assertEqual(s.ctx, 8192)                    # numbers written as text are fine
            self.assertEqual(s.temperature, Settings().temperature)
            self.assertIs(s.voice, False)
            self.assertEqual(s.model, "")
            self.assertEqual(s.gpu_layers, Settings().gpu_layers)
            self.assertEqual(s.camera, Settings().camera)
            self.assertEqual(s.max_tokens, Settings().max_tokens)
            self.assertIn("--gui", s.to_argv())             # still builds a command line
            for junk in ("[1, 2]", "null", "{", ""):
                p.write_text(junk, encoding="utf-8")
                self.assertEqual(Settings.load(p), Settings())

    def test_save_leaves_no_temp_files(self):
        import tempfile
        from pathlib import Path
        from norwindoss.settings import Settings

        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sub" / "settings.json"
            Settings(ctx=1024).save(p)
            Settings(ctx=2048).save(p)
            self.assertEqual([f.name for f in p.parent.iterdir()], ["settings.json"])
            self.assertEqual(Settings.load(p).ctx, 2048)


if __name__ == "__main__":
    unittest.main()
