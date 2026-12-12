import os
os.environ.setdefault("JARVIS_OFFLINE", "1")
os.environ.setdefault("JARVIS_NO_KEYRING", "1")
import jarvis_app as j
import jarvis as c
import tkinter as tk
from pathlib import Path

c.HOME = Path("test_data")
c.CONFIG = c.HOME / "settings.json"
c.CONFIG.unlink(missing_ok=True)
root = tk.Tk()
app = j.JarvisApp(root)
root.update()
print("start", app.log.get("1.0", "end"), app.log.winfo_height())
app.settings()
root.update()


def walk(w):
    for x in w.winfo_children():
        yield x
        yield from walk(x)


for x in list(walk(root)):
    if isinstance(x, tk.Entry) and x.cget("show") == "•":
        x.insert(0, "dummy-for-offline-test")
    if isinstance(x, tk.Button) and x.cget("text") == "Сохранить":
        b = x
# Avoid any provider setup questions during mock tests.
j.messagebox.askyesno = lambda *a, **kw: a[0] == "Доверенный сервис?"
b.invoke()
root.update()
print("save", bool(app.gemini_keys))
app.topmost_var.set(True)
app.voice_reply_var.set(True)
app._on_close()
assert "dummy" not in c.CONFIG.read_text()
root = tk.Tk()
app = j.JarvisApp(root)
root.update()
assert (
    app.gemini_keys == ["dummy-for-offline-test"]
    and app.topmost_var.get()
    and app.voice_reply_var.get()
)
print("restore OK")
app.voice_reply_var.set(False)
app.assistant.reply = lambda *a: iter(["Ответ", " получен"])
app.entry.insert("1.0", "test")
app.send_text()


def poll():
    if app.busy:
        root.after(100, poll)
    else:
        print("REPLY", app.last)
        app._on_close()


root.after(200, poll)
root.mainloop()
assert app.last == "Ответ получен"
print("pass")
