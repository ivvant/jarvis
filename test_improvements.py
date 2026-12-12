"""Офлайн-тесты новых функций 3.0: ключи, настройки, звук, каталог голосов, приложения.

Запуск: python test_improvements.py   (сеть и микрофон не нужны)
"""

import io
import json
import os
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("JARVIS_NO_KEYRING", "1")

import numpy as np

import app_control
import audio_io
import desktop
import jarvis as core
import local_voice
import secure_store
import system_integration as sysint


class TempHome(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for name, value in (("HOME", self.home), ("CONFIG", self.home / "settings.json")):
            p = patch.object(core, name, value)
            p.start()
            self.addCleanup(p.stop)


class SecretsTest(TempHome):
    def test_roundtrip_and_isolation_from_settings(self):
        vault = {"openai": "sk-test-1234567890", "reason_api": {"base": "https://x.ai/v1", "key": "k-abc"}}
        where = core.save_secrets(vault)
        self.assertIn(where, ("keyring", "dpapi", "file"))
        core.save({"provider": "OpenAI", "geometry": "800x800"})
        self.assertNotIn("sk-test", core.CONFIG.read_text("utf-8"))
        loaded, err = core.load_secrets(core.load())
        self.assertEqual(loaded, vault)
        self.assertFalse(err)

    def test_stale_settings_write_cannot_erase_keys(self):
        # Раньше ключи лежали в settings.json → второй экземпляр/автосохранение их затирал.
        core.save_secrets({"gemini": "AIza-test"})
        stale_cfg = {"theme": "Океан"}  # старая копия настроек без ключей
        core.save(stale_cfg)
        self.assertEqual(core.load_secrets(core.load())[0], {"gemini": "AIza-test"})

    def test_empty_values_are_dropped_and_clear_works(self):
        core.save_secrets({"openai": "  ", "fish": "f-1"})
        self.assertEqual(core.load_secrets({})[0], {"fish": "f-1"})
        core.save_secrets({})
        self.assertEqual(core.load_secrets({})[0], {})

    def test_broken_secret_file_does_not_crash(self):
        store = secure_store.SecretStore(self.home)
        target = store.dpapi_file if os.name == "nt" else store.plain_file
        target.write_bytes(b"%%% not base64 %%%")
        vault, err = core.load_secrets({})
        self.assertEqual(vault, {})
        self.assertTrue(err)

    def test_legacy_vault_migrates(self):
        with patch.object(secure_store, "dpapi_legacy_decrypt", lambda raw: json.dumps({"openai": "sk-old"}).encode()):
            cfg = {"vault": "c2VjcmV0", "theme": "Океан"}
            core.save(cfg)
            vault, err = core.load_secrets(cfg)
        self.assertEqual(vault, {"openai": "sk-old"})
        self.assertNotIn("vault", core.load())

    def test_mask(self):
        self.assertEqual(secure_store.mask("sk-1234567890abcd"), "••••abcd")
        self.assertEqual(secure_store.mask({"key": "12345678"}), "••••5678")
        self.assertEqual(secure_store.mask(""), "")


class SettingsTest(TempHome):
    def test_atomic_save_and_backup(self):
        core.save({"a": 1})
        core.save({"a": 2})
        self.assertEqual(core.load(), {"a": 2})
        self.assertEqual(json.loads(core.CONFIG.with_name("settings.json.bak").read_text("utf-8")), {"a": 1})
        self.assertFalse(list(self.home.glob("*.tmp")))

    def test_corrupted_settings_recover_from_backup(self):
        core.save({"theme": "Аврора"})
        core.save({"theme": "Полночь"})
        core.CONFIG.write_text("{ broken json", "utf-8")
        cfg = core.load()
        self.assertEqual(cfg, {"theme": "Аврора"})
        self.assertIn("повреждён", core.LOAD_WARNING)
        self.assertTrue(list(self.home.glob("settings.corrupt-*.json")))

    def test_defaults(self):
        self.assertEqual(core.setting({}, "chatgpt_url"), "https://chatgpt.com")
        hk = core.setting({"hotkeys": {"talk": "<F9>"}}, "hotkeys")
        self.assertEqual(hk["talk"], "<F9>")
        self.assertEqual(hk["record"], "<F2>")


class AudioTest(unittest.TestCase):
    def tone(self, rate=48000, secs=0.5, ch=1):
        t = np.arange(int(rate * secs)) / rate
        a = (np.sin(2 * np.pi * 440 * t) * 12000).astype(np.int16)
        if ch == 2:
            a = np.stack([a, a], axis=1)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(ch)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(a.tobytes())
        return buf.getvalue()

    def test_stereo_48k_to_16k(self):
        data = audio_io.to_wav16k(self.tone(48000, 0.5, 2))
        samples, rate = audio_io.read_wav(data)
        self.assertEqual(rate, 16000)
        self.assertAlmostEqual(samples.size, 8000, delta=2)
        self.assertGreater(audio_io.rms16(samples.tobytes()), 5000)

    def test_rms_matches_definition(self):
        chunk = (np.ones(480, dtype="<i2") * 1000).tobytes()
        self.assertAlmostEqual(audio_io.rms16(chunk), 1000, delta=1)
        self.assertEqual(audio_io.peak16(chunk), 1000)

    def test_sniff(self):
        self.assertEqual(audio_io.sniff(self.tone()), "wav")
        self.assertEqual(audio_io.sniff(b"ID3\x04" + bytes(20)), "mp3")
        self.assertEqual(audio_io.sniff(b"OggS" + bytes(30) + b"OpusHead"), "opus")

    def test_mp3_decode_if_miniaudio(self):
        try:
            import miniaudio  # noqa: F401
        except ImportError:
            self.skipTest("miniaudio не установлен")
        # MP3 нельзя закодировать без внешних кодеков → проверяем, что мусор даёт понятную ошибку
        with self.assertRaises(ValueError):
            audio_io.decode(b"ID3" + bytes(100), "mp3")

    def test_player_stop(self):
        p = audio_io.Player()
        played = []

        class FakeStream:
            latency = 0.01

            def __init__(self, **kw):
                pass

            def start(self):
                pass

            def write(self, data):
                played.append(len(data))
                if len(played) == 3:
                    p.stop()

            def stop(self):
                pass

            def abort(self):
                pass

            def close(self):
                pass

        import types as t

        fake = t.SimpleNamespace(check_output_settings=lambda **k: True, OutputStream=FakeStream)
        with patch.dict("sys.modules", {"sounddevice": fake}):
            ok = p.play(np.zeros(48000, dtype=np.int16), 16000)
        self.assertFalse(ok)
        self.assertEqual(len(played), 3)


CATALOG = {
    "ru_RU-irina-medium": {
        "key": "ru_RU-irina-medium",
        "name": "irina",
        "language": {"code": "ru_RU", "family": "ru", "name_native": "Русский", "name_english": "Russian"},
        "quality": "medium",
        "num_speakers": 1,
        "files": {
            "ru/ru_RU/irina/medium/ru_RU-irina-medium.onnx": {"size_bytes": 63201294, "md5_digest": "a"},
            "ru/ru_RU/irina/medium/ru_RU-irina-medium.onnx.json": {"size_bytes": 4900, "md5_digest": "b"},
            "ru/ru_RU/irina/medium/MODEL_CARD": {"size_bytes": 300, "md5_digest": "c"},
        },
    },
    "en_GB-alan-low": {
        "key": "en_GB-alan-low",
        "name": "alan",
        "language": {"code": "en_GB", "name_native": "English"},
        "quality": "low",
        "files": {
            "en/en_GB/alan/low/en_GB-alan-low.onnx": {"size_bytes": 10, "md5_digest": "x"},
            "en/en_GB/alan/low/en_GB-alan-low.onnx.json": {"size_bytes": 2, "md5_digest": "y"},
        },
    },
    "broken": {"key": "broken", "files": {"a.txt": {}}},
}


class VoiceCatalogTest(TempHome):
    def test_parse_filter_default(self):
        voices = local_voice.parse_catalog(CATALOG)
        self.assertEqual([v.key for v in voices], ["en_GB-alan-low", "ru_RU-irina-medium"])
        ru = local_voice.filter_voices(voices, "ru")
        self.assertEqual(len(ru), 1)
        self.assertEqual(ru[0].onnx, "ru/ru_RU/irina/medium/ru_RU-irina-medium.onnx")
        self.assertNotIn("MODEL_CARD", " ".join(ru[0].files))
        self.assertTrue(ru[0].url(ru[0].onnx).startswith("https://huggingface.co/rhasspy/piper-voices/resolve/main/ru/"))
        self.assertEqual(local_voice.default_voice_for("ru", voices).key, "ru_RU-irina-medium")
        self.assertIn("Русский", ru[0].label)

    def test_catalog_cache_offline(self):
        cache = local_voice.voices_dir(self.home) / "voices.json"
        cache.write_text(json.dumps(CATALOG), "utf-8")
        with patch.object(local_voice.requests, "get", side_effect=OSError("offline")):
            voices = local_voice.fetch_catalog(self.home, force=True)
        self.assertEqual(len(voices), 2)

    def test_download_verifies_md5(self):
        import hashlib

        body = b"onnx-bytes" * 100
        cfg = b'{"audio": {"sample_rate": 22050}}'
        info = local_voice.VoiceInfo(
            "xx_XX-test-low", "test", "xx_XX", "Test", "low", len(body) + len(cfg),
            {"v/test.onnx": {"size_bytes": len(body), "md5_digest": hashlib.md5(body).hexdigest()},
             "v/test.onnx.json": {"size_bytes": len(cfg), "md5_digest": hashlib.md5(cfg).hexdigest()}},
        )

        class Resp:
            def __init__(self, data):
                self.data, self.status_code, self.headers = data, 200, {"Content-Length": str(len(data))}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def raise_for_status(self):
                pass

            def iter_content(self, chunk_size):
                for i in range(0, len(self.data), 64):
                    yield self.data[i : i + 64]

        def fake_get(url, **kw):
            return Resp(cfg if url.endswith(".json") else body)

        seen = []
        with patch("downloads.requests.get", side_effect=fake_get):
            path = local_voice.download_voice(info, self.home, lambda d, t: seen.append((d, t)))
        self.assertTrue(path.exists())
        self.assertIn("xx_XX-test-low", local_voice.installed(self.home))
        self.assertEqual(local_voice.PiperEngine.sample_rate(path), 22050)
        self.assertEqual(seen[-1][0], len(body) + len(cfg))
        # испорченный файл → ошибка контрольной суммы и удаление
        local_voice.remove_voice("xx_XX-test-low", self.home)
        info.files["v/test.onnx"]["md5_digest"] = "0" * 32
        with patch("downloads.requests.get", side_effect=fake_get), self.assertRaises(IOError):
            local_voice.download_voice(info, self.home)


class AppControlTest(unittest.TestCase):
    entries = [
        app_control.AppEntry("Telegram", "lnk", "x.lnk", "telegram.exe"),
        app_control.AppEntry("Visual Studio Code", "lnk", "c.lnk", "code.exe"),
        app_control.AppEntry("Google Chrome", "lnk", "g.lnk", "chrome.exe"),
        app_control.AppEntry("Discord", "lnk", "d.lnk", "discord.exe"),
        app_control.AppEntry("Spotify", "uwp", "SpotifyAB.Spotify!Spotify"),
        app_control.AppEntry("Steam", "lnk", "s.lnk", "steam.exe"),
    ]

    def best(self, q):
        found = app_control.find(q, self.entries, limit=1)
        return found[0][1].name if found else None

    def test_russian_names_and_translit(self):
        self.assertEqual(self.best("телеграм"), "Telegram")
        self.assertEqual(self.best("вскод"), "Visual Studio Code")
        self.assertEqual(self.best("хром"), "Google Chrome")
        self.assertEqual(self.best("дискорд"), "Discord")
        self.assertEqual(self.best("спотифай"), "Spotify")
        self.assertEqual(self.best("стим"), "Steam")
        self.assertIsNone(self.best("фотошоп"))

    def test_plans(self):
        self.assertEqual(desktop.local_plan("Джарвис, закрой телеграм", {}), [("close_app", {"name": "телеграм", "mode": "окно"})])
        self.assertEqual(desktop.local_plan("заверши процесс steam", {}), [("close_app", {"name": "steam", "mode": "процесс"})])
        self.assertEqual(desktop.local_plan("громкость 35%", {}), [("set_volume", {"percent": 35})])
        self.assertEqual(desktop.local_plan("переключись на хром", {}), [("switch_to_app", {"name": "хром"})])
        self.assertEqual(desktop.local_plan("сверни дискорд", {}), [("window_control", {"name": "дискорд", "action": "minimize"})])
        self.assertEqual(desktop.local_plan("громкость 300", {}), [])
        # старые фиксированные команды не сломаны
        self.assertEqual(desktop.local_plan("сверни блокнот", {})[0][1]["value"], "notepad")

    def test_close_requires_confirmation(self):
        tools = desktop.Tools(Path("."), {}, lambda q: False, threading.Event(), lambda m: None, lambda: {}, local=True)
        win = app_control.Window(1, 4242, "Telegram", "telegram.exe")
        with patch.object(desktop.os, "name", "nt"), patch.object(app_control, "match_windows", return_value=[win]), \
                patch.object(desktop, "app_index", return_value=[]), patch.object(app_control, "kill") as kill, \
                patch.object(app_control, "close_window") as close:
            with self.assertRaises(desktop.StopTask):
                tools.run("close_app", {"name": "телеграм", "mode": "процесс"})
            kill.assert_not_called()
            close.assert_not_called()

    def test_protected_processes(self):
        tools = desktop.Tools(Path("."), {}, lambda q: True, threading.Event(), lambda m: None, lambda: {}, local=True)
        win = app_control.Window(1, 600, "x", "csrss.exe")
        with patch.object(desktop.os, "name", "nt"), patch.object(app_control, "match_windows", return_value=[win]), \
                patch.object(desktop, "app_index", return_value=[]), patch.object(app_control, "kill") as kill:
            with self.assertRaises(desktop.StopTask):
                tools.run("close_app", {"name": "csrss", "mode": "процесс"})
            kill.assert_not_called()


class ChatGPTProviderTest(TempHome):
    def test_reply_streams_and_sends_persona_once(self):
        import chatgpt_web
        import providers as net

        sent = []

        class Fake:
            def new_chat(self):
                sent.append("NEW")

            def ask(self, text, on_delta=None, cancel=None):
                sent.append(text)
                for part in ("Добрый ", "вечер."):
                    on_delta(part)
                return "Добрый вечер."

        cfg = {"provider": net.CHATGPT, "assistant_name": "Пятница", "user_title": "босс"}
        self.assertEqual(core.model_keys(cfg, {}, net.CHATGPT), ["web-session"])
        bot = core.Assistant()
        with patch.object(chatgpt_web, "get", return_value=Fake()):
            out1 = "".join(bot.reply("привет", ["web-session"], cfg, lambda q: True, threading.Event()))
            out2 = "".join(bot.reply("как дела", ["web-session"], cfg, lambda q: True, threading.Event()))
        self.assertEqual(out1, "Добрый вечер.")
        self.assertEqual(out2, "Добрый вечер.")
        self.assertEqual(sent[0], "NEW")
        self.assertIn("Пятница", sent[1])
        self.assertIn("босс", sent[1])
        self.assertEqual(sent[2], "как дела")

    def test_not_logged_in_message(self):
        import chatgpt_web
        import providers as net

        class Fake:
            def new_chat(self):
                pass

            def ask(self, *a, **k):
                raise chatgpt_web.NotLoggedIn("Нужно войти в ChatGPT")

        with patch.object(chatgpt_web, "get", return_value=Fake()):
            out = "".join(core.Assistant().reply("привет", ["web-session"], {"provider": net.CHATGPT}, lambda q: True, threading.Event()))
        self.assertIn("войти", out)

    def test_local_commands_still_local(self):
        import chatgpt_web
        import providers as net

        with patch.object(chatgpt_web, "get", side_effect=AssertionError("не должен вызываться")), \
                patch.object(desktop, "launch_browser") as browser:
            list(core.Assistant().reply("открой браузер", ["web-session"], {"provider": net.CHATGPT}, lambda q: True, threading.Event()))
        browser.assert_called_once()


class SystemTest(unittest.TestCase):
    def test_global_hotkey_parse(self):
        self.assertEqual(sysint.parse_global("ctrl+alt+j"), (0x3, ord("J")))
        self.assertEqual(sysint.parse_global("win+shift+space"), (0xC, 0x20))
        self.assertEqual(sysint.parse_global("F9"), (0, 0x78))
        with self.assertRaises(ValueError):
            sysint.parse_global("j")
        with self.assertRaises(ValueError):
            sysint.parse_global("hyper+j")


class SttFallbackTest(TempHome):
    def test_local_then_cloud(self):
        import conversation as voice
        from google.genai import types

        bot = core.Assistant()
        part = types.Part.from_bytes(data=b"fake", mime_type="audio/wav")
        with patch.object(voice, "offline", side_effect=desktop.StopTask("локально не вышло")), \
                patch.object(voice, "transcribe", return_value="который час") as cloud:
            out = list(bot.reply(part, ["k"], {"provider": "OpenAI"}, lambda q: True, threading.Event()))
        cloud.assert_called_once()
        self.assertTrue(out)

    def test_local_only_mode_reports_error(self):
        import conversation as voice
        from google.genai import types

        bot = core.Assistant()
        part = types.Part.from_bytes(data=b"fake", mime_type="audio/wav")
        with patch.object(voice, "offline", side_effect=desktop.StopTask("Нет локального распознавания")):
            out = "".join(bot.reply(part, [], {"provider": "Локально"}, lambda q: True, threading.Event()))
        self.assertIn("Нет локального распознавания", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
