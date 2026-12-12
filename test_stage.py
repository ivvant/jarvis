"""UI status and speech checks with no microphone, no real API calls."""

import os
os.environ.setdefault("JARVIS_OFFLINE", "1")
os.environ.setdefault("JARVIS_NO_KEYRING", "1")

import tempfile, time, tkinter as tk
from pathlib import Path
from unittest.mock import patch
import jarvis as core, jarvis_app as j


def walk(w):
    for x in w.winfo_children():
        yield x
        yield from walk(x)


with tempfile.TemporaryDirectory() as folder, patch.object(
    core, "load", return_value={"provider": "Локально"}
), patch.object(
    core,
    "system_info",
    return_value={"CPU": "20%", "RAM": "35%", "Свободно на диске": "100 из 120 ГБ"},
):
    core.HOME = Path(folder)
    core.CONFIG = core.HOME / "settings.json"
    root = tk.Tk()
    app = j.JarvisApp(root)
    root.update()
    app.settings()
    root.update()
    for b in list(walk(root)):
        if isinstance(b, tk.Button) and b.cget("text") in (
            "Голос",
            "Вид",
            "Ассистент",
            "API модели",
            "API голоса",
            "Разговор",
            "Доступ",
        ):
            b.invoke()
            root.update()
            print(
                b.cget("text"),
                [
                    (x.winfo_height(), x.winfo_reqheight())
                    for x in b.winfo_toplevel().winfo_children()
                    if x.winfo_ismapped()
                ],
            )
    next(
        x for x in walk(root) if isinstance(x, tk.Button) and x.cget("text") == "Отмена"
    ).invoke()
    spoken = []
    modes = set()

    def speak(t):
        spoken.append(t)
        time.sleep(0.7)

    app._speak_pyttsx3 = speak

    def poll():
        modes.add(app.stage.itemcget(app.stage.title, "text"))
        if len(spoken) >= 2 and not app._tts_pending:
            app._on_close()
        else:
            root.after(50, poll)

    def submit():
        app.entry.insert("1.0", "Состояние ПК")
        app.send_text()

    root.after(80, app.pc)
    root.after(1400, submit)
    root.after(50, poll)
    root.after(8000, root.destroy)
    root.mainloop()
    print(spoken, modes)
    assert (
        len(spoken) == 2
        and "ГОВОРЮ" in modes
        and all("20%" in text and "35%" in text for text in spoken)
    )
