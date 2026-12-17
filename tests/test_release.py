import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from norwindoss import models, updater
from norwindoss.settings import Settings
from norwindoss.voice import strip_wake

try:  # the settings window needs Tk, which some Linux Pythons leave out
    from norwindoss.launcher import Backoff
except ImportError:  # pragma: no cover
    Backoff = None


def make_release(d: Path, tamper=False):
    z = d / "NorwinDoss-windows.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("NorwinDoss/NorwinDoss.exe", b"MZ fake exe")
        f.writestr("NorwinDoss/_internal/base_library.zip", b"lib")
    digest = hashlib.sha256(z.read_bytes()).hexdigest()
    if tamper:
        digest = "0" * 64
    (d / "NorwinDoss-windows.zip.sha256").write_text(f"{digest}  NorwinDoss-windows.zip\n")
    return updater.Update("9.9.9", "page", z.as_uri(), (d / "NorwinDoss-windows.zip.sha256").as_uri())


class UpdateInstallTests(unittest.TestCase):
    def test_reads_release_assets(self):
        up = updater.release_from_api({"tag_name": "v0.2.0", "html_url": "p", "body": " notes ",
                                       "assets": [
            {"name": "NorwinDoss-windows.zip", "browser_download_url": "z"},
            {"name": "NorwinDoss-windows.zip.sha256", "browser_download_url": "s"}]})
        self.assertEqual(up, updater.Update("0.2.0", "p", "z", "s", "notes"))

    def test_checksum_formats(self):
        h = "ab" * 32
        self.assertEqual(updater.expected_sha(f"{h}  file.zip"), h)
        self.assertEqual(updater.expected_sha(h.upper() + "\r\n"), h)
        with self.assertRaises(ValueError):
            updater.expected_sha("nothing here")

    def test_prepare_downloads_verifies_and_unpacks(self):
        with tempfile.TemporaryDirectory() as d:
            seen = []
            root = updater.prepare(make_release(Path(d)), lambda done, total: seen.append(done))
            self.assertTrue((root / "NorwinDoss.exe").is_file())
            self.assertTrue((root / "_internal" / "base_library.zip").is_file())
            self.assertTrue(seen)

    def test_prepare_rejects_damaged_download(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                updater.prepare(make_release(Path(d), tamper=True))

    def test_prepare_rejects_zip_escape(self):
        with tempfile.TemporaryDirectory() as d:
            z = Path(d) / "evil.zip"
            with zipfile.ZipFile(z, "w") as f:
                f.writestr("../outside.txt", b"x")
                f.writestr("NorwinDoss/NorwinDoss.exe", b"x")
            sha = Path(d) / "evil.zip.sha256"
            sha.write_text(hashlib.sha256(z.read_bytes()).hexdigest())
            with self.assertRaisesRegex(ValueError, "unsafe path"):
                updater.prepare(updater.Update("9", "p", z.as_uri(), sha.as_uri()))

    def test_prepare_refuses_release_without_checksum(self):
        with tempfile.TemporaryDirectory() as d:
            up = make_release(Path(d))._replace(sha256_url="")
            with self.assertRaisesRegex(ValueError, "checksum"):
                updater.prepare(up)

    def test_apply_update_over_install(self):
        import subprocess
        import sys
        import threading
        import time
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            app, new = d / "app", d / "new"
            for p in (app / "_internal" / "pkg", app / "models", new / "_internal" / "pkg"):
                p.mkdir(parents=True)
            (app / updater.EXE_NAME).write_text("old exe")
            (app / "_internal" / "pkg" / "stale.pyd").write_text("old")
            (app / "_internal" / "shared.txt").write_text("old")
            (app / "models" / "mine.gguf").write_text("keep")
            (new / updater.EXE_NAME).write_text("new exe")
            (new / "_internal" / "shared.txt").write_text("new")
            (new / "_internal" / "pkg" / "fresh.pyd").write_text("new")
            # It waits for the old program to exit first.
            old = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1.5)"])
            # Reap it when it exits: on Linux and macOS an unreaped child still looks
            # alive, which made this test wait out the full 60 s timeout.
            threading.Thread(target=old.wait, daemon=True).start()
            t = time.monotonic()
            updater.apply_update(new, app, old.pid)
            self.assertGreater(time.monotonic() - t, 1.0)
            self.assertEqual((app / updater.EXE_NAME).read_text(), "new exe")
            self.assertEqual((app / "_internal" / "shared.txt").read_text(), "new")
            self.assertTrue((app / "_internal" / "pkg" / "fresh.pyd").exists())
            self.assertFalse((app / "_internal" / "pkg" / "stale.pyd").exists())
            self.assertEqual((app / "models" / "mine.gguf").read_text(), "keep")

    def test_apply_update_refuses_other_folders(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "new").mkdir()
            (d / "new" / updater.EXE_NAME).write_text("x")
            (d / "somewhere").mkdir()
            (d / "somewhere" / "file.txt").write_text("precious")
            with self.assertRaises(ValueError):
                updater.apply_update(d / "new", d / "somewhere")
            self.assertTrue((d / "somewhere" / "file.txt").exists())

    def test_only_packaged_exe_self_updates(self):
        self.assertFalse(updater.can_self_update())  # tests run from source


class AlwaysOnTests(unittest.TestCase):
    @unittest.skipIf(Backoff is None, "needs tkinter")
    def test_backoff_grows_and_resets(self):
        b = Backoff(first=2, limit=10, healthy_after=60)
        self.assertEqual([b.next(1), b.next(1), b.next(1), b.next(1)], [2, 4, 8, 10])
        self.assertEqual(b.next(300), 2)  # a long healthy run resets it

    def test_defaults_are_always_on(self):
        s = Settings()
        self.assertTrue(s.voice and s.start_at_login and s.auto_start_agent)
        self.assertIn("--voice", s.to_argv())

    def test_setup_backend_explains(self):
        from norwindoss.backends import SetupBackend
        text = "".join(SetupBackend("No chat model chosen yet.\nmore").stream([], 0.7, 10))
        self.assertIn("Setup", text)
        self.assertIn("No chat model chosen yet.", text)
        crash = "".join(SetupBackend("[WinError -1073741795]", engine_failed=True).stream([], 0.7, 9))
        self.assertIn("couldn't start", crash)

    def test_strip_wake_as_vosk_hears_it(self):
        self.assertEqual(strip_wake("hay dos what time is it"), "what time is it")
        self.assertEqual(strip_wake("a quick question"), "a quick question")
        self.assertEqual(strip_wake("hey what is up"), "hey what is up")


class ModelSetupTests(unittest.TestCase):
    def test_install_file_and_zip(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            src = d / "src"
            src.mkdir()
            (src / "voice.onnx").write_bytes(b"v")
            with zipfile.ZipFile(src / "speech.zip", "w") as f:
                f.writestr("vosk-model-small/am/final.mdl", b"m")
            store = d / "store"
            single = models.ModelSpec("v", "Voice", "", 1, [((src / "voice.onnx").as_uri(), "voice.onnx")],
                                      "voice.onnx")
            zipped = models.ModelSpec("s", "Speech", "", 1, [((src / "speech.zip").as_uri(), "s.zip")],
                                      "vosk", unzip_to="vosk")
            with mock.patch.object(models, "models_dir", lambda: store), \
                    mock.patch.object(models, "search_dirs", lambda: [d / "nowhere", store.parent]):
                store_root = store
                self.assertEqual(models.install(single), store_root / "voice.onnx")
                path = models.install(zipped)
                self.assertTrue((path / "am" / "final.mdl").is_file())  # top folder flattened
                self.assertFalse((store_root / "s.zip").exists())

    def test_catalog_points_settings_at_real_fields(self):
        names = set(Settings.__dataclass_fields__)
        for spec in models.CATALOG:
            self.assertTrue(spec.setting is None or spec.setting in names, spec.key)


if __name__ == "__main__":
    unittest.main()
