"""GUI: ключи и персонализация сохраняются через окно настроек и переживают перезапуск.

Без сети и микрофона. В Windows ключи пишутся в keyring/DPAPI, в Linux — во временный файл.
"""

import os
import tempfile
import tkinter as tk
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("JARVIS_NO_KEYRING", "1")

import jarvis as core
import jarvis_app as j


def walk(w):
    for x in w.winfo_children():
        yield x
        yield from walk(x)


with tempfile.TemporaryDirectory() as tmp:
    core.HOME = Path(tmp)
    core.CONFIG = core.HOME / "settings.json"
    j.messagebox.askyesno = lambda title, *a, **kw: title == "Доверенный сервис?"
    root = tk.Tk()
    app = j.JarvisApp(root)
    root.update()
    app.settings()
    root.update()
    top = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel)][0]
    masked = [x for x in walk(top) if isinstance(x, tk.Entry) and x.cget("show") == "•"]
    assert len(masked) >= 7, len(masked)
    for e in masked:
        e.insert(0, "dummy-key-for-offline-test-1234")
    for e in walk(top):
        if isinstance(e, tk.Entry) and e.get() == core.DEFAULTS["assistant_name"]:
            e.delete(0, "end")
            e.insert(0, "Пятница")
        if isinstance(e, tk.Entry) and e.get() == core.DEFAULTS["user_title"]:
            e.delete(0, "end")
            e.insert(0, "босс")
    save = next(x for x in walk(top) if isinstance(x, tk.Button) and x.cget("text") == "Сохранить")
    save.invoke()
    root.update()
    assert app.vault.get("openai") == "dummy-key-for-offline-test-1234", app.vault
    app.topmost_var.set(True)
    app._on_close()
    text = core.CONFIG.read_text("utf-8")
    assert "dummy" not in text, "ключ попал в settings.json"
    assert "Пятница" in text

    # «Второй экземпляр» со старыми настройками перезаписывает settings.json — ключи остаются.
    stale = core.load()
    stale.pop("assistant_name")
    core.save(stale)

    root = tk.Tk()
    app = j.JarvisApp(root)
    root.update()
    assert app.vault.get("openai") == "dummy-key-for-offline-test-1234", app.vault
    assert app.vault.get("gemini") and app.vault.get("claude") and app.vault.get("reason_api")
    assert app.oa_key == "dummy-key-for-offline-test-1234"
    assert app.topmost_var.get()
    assert app.cfg.get("user_title") == "босс"
    # окно настроек показывает, что ключ сохранён
    app.settings()
    root.update()
    labels = [x.cget("text") for x in walk(root) if isinstance(x, tk.Label)]
    assert any("сохранён ••••1234" in t for t in labels), [t for t in labels if "OpenAI" in t]
    app._on_close()
    print("settings + keys persist OK")
