"""Windows interactive flow with temporary data, no network."""

import os
os.environ.setdefault("JARVIS_OFFLINE", "1")
os.environ.setdefault("JARVIS_NO_KEYRING", "1")

import tempfile, tkinter as tk
from pathlib import Path
import jarvis as core
import jarvis_app as gui


def children(w):
    for child in w.winfo_children():
        yield child
        yield from children(child)


with tempfile.TemporaryDirectory() as tmp:
    core.HOME = Path(tmp)
    core.CONFIG = core.HOME / "settings.json"
    root = tk.Tk()
    app = gui.JarvisApp(root)
    app.gemini_keys = []
    done = []

    def begin():
        app.entry.insert("1.0", "Заметка Тест: пример")
        app.send_text()
        root.after(50, poll)

    def poll():
        for button in list(children(root)):
            if (
                isinstance(button, tk.Button)
                and button.cget("text") == "Разрешить один раз"
            ):
                button.invoke()
                done.append(1)
                break
        if app.busy:
            root.after(60, poll)
        else:
            app._on_close()

    root.after(30, begin)
    root.after(12000, root.destroy)
    root.mainloop()
    assert (
        done == [1] and (core.HOME / "Notes" / "Тест.txt").read_text("utf8") == "пример"
    ), (done, app.last)
    print("GUI local note OK:", app.last)
