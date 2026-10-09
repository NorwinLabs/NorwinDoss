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
