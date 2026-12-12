"""Test an entire turn in Tk with a fake audio device. Never access network or launch processes."""

import os
os.environ.setdefault("JARVIS_OFFLINE", "1")
os.environ.setdefault("JARVIS_NO_KEYRING", "1")

import tempfile, tkinter as tk, sys, types
from unittest.mock import patch
from pathlib import Path
import jarvis_app as j
import jarvis, desktop, conversation
from threading import Event

starts = []
spoken = []


class Stream:
    def __init__(self, callback, **kw):
        self.callback = callback

    def start(self):
        starts.append(1)
        if len(starts) == 1:
            for _ in range(30):
                self.callback(b"\x00\x04" * 480, 480, None, None)
            for _ in range(50):
                self.callback(bytes(960), 480, None, None)

    def stop(self):
        pass

    def close(self):
        pass

    def abort(self):
        pass


with tempfile.TemporaryDirectory() as temp, patch.dict(
    sys.modules,
    {
        "sounddevice": types.SimpleNamespace(
            check_input_settings=lambda **kw: True, RawInputStream=Stream
        )
    },
), patch.object(j.messagebox, "askokcancel", return_value=True), patch.object(
    conversation, "offline", return_value="открой браузер"
), patch.object(
    desktop, "launch_browser"
) as browser, patch.object(
    jarvis, "load", return_value={"provider": "Локально"}
):
    jarvis.HOME = Path(temp)
    jarvis.CONFIG = jarvis.HOME / "settings.json"
    root = tk.Tk()
    app = j.JarvisApp(root)
    app.confirm = lambda s: True
    app._speak_pyttsx3 = lambda text: spoken.append(text)
    root.after(20, app.toggle_live)

    def poll():
        if len(starts) > 1:
            app.stop()
            root.after(800, app._on_close)
        else:
            root.after(100, poll)

    root.after(200, poll)
    root.after(8000, root.destroy)
    root.mainloop()
    print("starts", starts, "spoken", spoken)
    assert len(starts) == 2 and spoken and not app.live and not app.is_recording
    browser.assert_called_once()
