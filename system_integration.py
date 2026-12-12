"""Интеграция с Windows: автозапуск, глобальная горячая клавиша, один экземпляр."""

from __future__ import annotations

import ctypes as ct
import os
import re
import sys
import threading
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_NAME = "JARVIS Desktop"


# ---------------------------------------------------------------- autostart
def launch_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --autostart'
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    script = Path(__file__).resolve().with_name("jarvis_app.py")
    return f'"{pyw if pyw.exists() else exe}" "{script}" --autostart'


def set_autostart(enabled: bool) -> None:
    if os.name != "nt":
        return
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass


def autostart_enabled() -> bool:
    if os.name != "nt":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, APP_NAME)
            return True
    except OSError:
        return False


# ---------------------------------------------------------------- hotkeys
MODS = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8}
NAMED_VK = {
    **{f"f{i}": 0x6F + i for i in range(1, 25)},
    "space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B,
    "home": 0x24, "end": 0x23, "insert": 0x2D, "delete": 0x2E, "pause": 0x13,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
}


def parse_global(combo: str) -> tuple[int, int]:
    """«ctrl+alt+j» → (модификаторы, VK). ValueError при ошибке."""
    parts = [p.strip().lower() for p in re.split(r"[+\-]", combo or "") if p.strip()]
    if not parts:
        raise ValueError("Пустое сочетание")
    mods = 0
    for p in parts[:-1]:
        if p not in MODS:
            raise ValueError("Неизвестный модификатор: " + p)
        mods |= MODS[p]
    key = parts[-1]
    if key in NAMED_VK:
        vk = NAMED_VK[key]
    elif len(key) == 1 and key.isalnum() and key.isascii():
        vk = ord(key.upper())
    else:
        raise ValueError("Неизвестная клавиша: " + key)
    if not mods and not key.startswith("f"):
        raise ValueError("Добавьте Ctrl, Alt, Shift или Win")
    return mods, vk


class GlobalHotkey:
    """RegisterHotKey в отдельном потоке. callback вызывается из этого потока."""

    def __init__(self, combo: str, callback):
        self.combo = combo
        self.callback = callback
        self._thread_id = None
        self._thread = None
        self.error = ""

    def start(self) -> bool:
        if os.name != "nt":
            self.error = "Только Windows"
            return False
        mods, vk = parse_global(self.combo)
        ready = threading.Event()

        def run():
            from ctypes import wintypes as wt

            user32 = ct.windll.user32
            self._thread_id = ct.windll.kernel32.GetCurrentThreadId()
            if not user32.RegisterHotKey(None, 1, mods | 0x4000, vk):  # MOD_NOREPEAT
                self.error = "Сочетание занято другой программой"
                ready.set()
                return
            ready.set()
            msg = wt.MSG()
            try:
                while user32.GetMessageW(ct.byref(msg), None, 0, 0) > 0:
                    if msg.message == 0x0312:  # WM_HOTKEY
                        try:
                            self.callback()
                        except Exception:
                            pass
            finally:
                user32.UnregisterHotKey(None, 1)

        self._thread = threading.Thread(target=run, daemon=True, name="global-hotkey")
        self._thread.start()
        ready.wait(2)
        return not self.error

    def stop(self) -> None:
        if self._thread_id and os.name == "nt":
            ct.windll.user32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)  # WM_QUIT
        self._thread_id = None


# ---------------------------------------------------------------- single instance
_mutex = None


def single_instance(name: str = "Local\\JARVIS-Desktop-SingleInstance") -> bool:
    """True, если это первый экземпляр. Второй экземпляр мог бы перезаписать настройки."""
    global _mutex
    if os.name != "nt":
        return True
    _mutex = ct.windll.kernel32.CreateMutexW(None, False, name)
    return ct.windll.kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS


def pick_font(root) -> str:
    try:
        from tkinter import font

        families = set(font.families(root))
    except Exception:
        return "Segoe UI"
    for f in ("Segoe UI Variable Text", "Segoe UI", "Inter", "Noto Sans", "DejaVu Sans"):
        if f in families:
            return f
    return "TkDefaultFont"
