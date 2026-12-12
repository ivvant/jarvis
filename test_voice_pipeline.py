"""Голосовой конвейер в GUI без реального звука:
* запись со «стерео-микрофона 48 кГц» → WAV mono 16 кГц, сохранение голосового и ссылка ▶;
* ответ озвучивается Piper (подменён), проигрывается плеером и сохраняется в WAV со ссылкой ▶.
"""

import os
import sys
import tempfile
import time
import tkinter as tk
import types
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("JARVIS_NO_KEYRING", "1")

import numpy as np

import audio_io
import conversation
import jarvis as core
import jarvis_app as j

recognized = []
played = []


class Stream:
    """Фейковый стерео-микрофон: 0.6 с «речи», затем тишина."""

    def __init__(self, callback, channels=1, samplerate=16000, **kw):
        self.callback, self.channels, self.rate = callback, channels, samplerate

    def start(self):
        block = int(self.rate * 0.03)
        loud = (np.sin(np.arange(block) / 3) * 9000).astype("<i2")
        frame = np.repeat(loud[:, None], self.channels, axis=1).tobytes()
        for _ in range(20):
            self.callback(frame, block, None, None)

    def stop(self):
        pass

    def close(self):
        pass

    def abort(self):
        pass


def check_input(device=None, samplerate=None, channels=None, dtype=None):
    if samplerate != 48000 or channels != 2:
        raise ValueError("only 48k stereo")


fake_sd = types.SimpleNamespace(
    check_input_settings=check_input,
    RawInputStream=Stream,
    query_devices=lambda device=None, kind=None: {"default_samplerate": 48000, "max_input_channels": 2, "name": "Mic"}
    if kind
    else [],
)


def fake_offline(wav, cancel, commands=None, **kw):
    samples, rate = audio_io.read_wav(wav)
    recognized.append((rate, samples.size))
    return "состояние пк"


with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, {"sounddevice": fake_sd}), patch.object(
    conversation, "offline", side_effect=fake_offline
), patch.object(core, "system_info", return_value={"CPU": "5%", "RAM": "20%"}), patch.object(
    j.messagebox, "askokcancel", return_value=True
):
    core.HOME = Path(tmp)
    core.CONFIG = core.HOME / "settings.json"
    core.save({"provider": "Локально", "voice": j.PIPER_AUTO, "speak_pc": True})
    root = tk.Tk()
    app = j.JarvisApp(root)
    app._piper_path = lambda selected: Path("voice.onnx")
    app.piper.synthesize = lambda text, path, rate=1.0, speaker=0, volume=1.0: (
        (np.sin(np.arange(4410) / 5) * 8000).astype(np.int16),
        22050,
    )
    app.player.play = lambda pcm, rate, volume=None: played.append((len(pcm), rate)) or time.sleep(0.05) or True

    def start():
        app._start_recording()
        root.after(200, app._stop_and_send_recording)
        root.after(100, poll)

    deadline = time.time() + 10

    final = {}

    def poll():
        log = app.log.get("1.0", "end")
        final["log"] = log
        if ("прослушать ответ" in log and not app.busy) or time.time() > deadline:
            root.after(300, app._on_close)
        else:
            root.after(100, poll)

    root.after(100, start)
    root.mainloop()
    voice_files = sorted((core.HOME / "voice").glob("*.wav"))
    log = final.get("log", "")
    print("recognized", recognized, "played", played, "files", [f.name[-14:] for f in voice_files])
    assert recognized and recognized[0][0] == 16000, recognized
    assert abs(recognized[0][1] - int(0.6 * 16000)) < 600, recognized
    assert played and played[0][1] == 22050
    assert any(f.name.endswith("-user.wav") for f in voice_files)
    assert any(f.name.endswith("-reply.wav") for f in voice_files)
    assert "▶ прослушать" in log and "прослушать ответ" in log, log
    user_wav = next(f for f in voice_files if f.name.endswith("-user.wav"))
    assert audio_io.read_wav(user_wav.read_bytes())[1] == 16000
    print("voice pipeline OK")
