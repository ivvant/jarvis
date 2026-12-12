"""Диагностика JARVIS на вашем ПК: python diagnose.py [--full]

Проверяет пакеты, хранилище ключей, микрофон и динамики, локальный голос Piper,
локальное распознавание (Whisper/Vosk) и браузер для ChatGPT.
С --full скачивает русский голос Piper (~60 МБ) и делает круговую проверку
«синтез → распознавание» + проигрывает фразу.
"""

import importlib
import os
import platform
import sys
import time

import jarvis as core


def ok(msg):
    print("  [OK]  " + msg)


def warn(msg):
    print("  [!!]  " + msg)


def main():
    full = "--full" in sys.argv
    print(f"JARVIS 3.0 · Python {platform.python_version()} · {platform.platform()}")
    print(f"Папка данных: {core.HOME}")
    print("\n1. Пакеты")
    for name, why in [
        ("numpy", "звук"), ("sounddevice", "микрофон/динамики"), ("miniaudio", "MP3/OGG"),
        ("soundfile", "OGG Opus (голосовые Telegram)"), ("piper_tts", "локальный голос Piper"),
        ("faster_whisper", "распознавание Whisper"), ("vosk", "распознавание Vosk"),
        ("playwright", "ChatGPT (веб)"), ("keyring", "хранилище ключей"), ("edge_tts", "голос Edge"),
        ("pycaw", "громкость в %"), ("psutil", "процессы"), ("win32com", "Office/ярлыки"),
    ]:
        try:
            importlib.import_module(name)
            ok(f"{name} — {why}")
        except Exception as exc:
            warn(f"{name} — {why}: {type(exc).__name__}")

    print("\n2. Ключи")
    store = core.secret_store()
    vault, err = core.load_secrets(core.load())
    ok(f"хранилище: {store.backends()[0]}, сохранено ключей: {len(vault)} ({', '.join(sorted(vault)) or '—'})")
    if err:
        warn("ошибка чтения: " + err)

    print("\n3. Звук")
    try:
        import sounddevice as sd

        ok("микрофон: " + sd.query_devices(kind="input")["name"])
        ok("динамики: " + sd.query_devices(kind="output")["name"])
    except Exception as exc:
        warn(f"sounddevice: {exc}")

    print("\n4. Локальный голос и распознавание")
    import local_voice
    import speech_rec

    have = local_voice.installed(core.HOME)
    ok("скачанные голоса Piper: " + (", ".join(have) or "нет (Настройки → Голос → «Скачать голоса…»)"))
    ok("движки распознавания: " + (", ".join(speech_rec.engines()) or "нет"))
    if full:
        voices = local_voice.fetch_catalog(core.HOME)
        info = local_voice.default_voice_for("ru", voices)
        print(f"  скачиваю {info.key}…")
        path = local_voice.download_voice(info, core.HOME)
        engine = local_voice.PiperEngine(core.HOME)
        t = time.time()
        pcm, sr = engine.synthesize("Проверка связи. Все системы работают в штатном режиме.", path)
        ok(f"Piper: {len(pcm) / sr:.1f} с звука за {time.time() - t:.1f} с")
        import audio_io

        try:
            audio_io.Player().play(pcm, sr)
            ok("воспроизведение завершено (вы должны были услышать фразу)")
        except Exception as exc:
            warn(f"воспроизведение: {exc}")
        text, eng = speech_rec.recognize(audio_io.wav_bytes(pcm, sr), {"stt": "Авто", "language": "ru"}, core.HOME, report=print)
        (ok if text else warn)(f"распознано ({eng or 'нет движка'}): {text!r}")

    print("\n5. ChatGPT (веб)")
    import chatgpt_web

    if chatgpt_web.playwright_available():
        ok("Playwright установлен. Профиль: " + str(core.HOME / "chatgpt_profile"))
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as pw:
                exe = pw.chromium.executable_path
                ok("Playwright Chromium: " + exe)
                if not os.path.isfile(exe):
                    warn("Chromium не найден. Выполните: python -m playwright install chromium")
        except Exception as exc:
            warn(f"Проверка Chromium: {type(exc).__name__}: {exc}")
        print("  Внешний браузер по умолчанию и профиль Playwright — разные сессии.")
        print("  Запуск диагностического окна не выполняется: нажмите «Проверить вход в профиле JARVIS» в настройках.")
    else:
        warn("Playwright не установлен: python -m pip install playwright")
    print("\nГотово.")


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    main()
