#!/usr/bin/env python3
import asyncio
from tkinter import filedialog, simpledialog
import desktop
import conversation
import providers as net
from orb import Orb
from array import array
import jarvis as core
import ctypes
import datetime
import io
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import time
import threading
import tkinter as tk
from tkinter import messagebox, ttk
import wave
import webbrowser
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from google.genai import types

# Чёткое сглаживание шрифтов (High-DPI) на Windows
if sys.platform == "win32":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

# Палитра Stark HUD
BG_DARK = "#090d14"
BG_PANEL = "#101927"
BG_CARD = "#162030"
BG_INPUT = "#0d131d"
BORDER = "#1f2d42"
CYAN = "#63e6dd"
CYAN_DIM = "#0891b2"
GOLD = "#ffb300"
TEXT_MAIN = "#e6edf3"
TEXT_DIM = "#a4b5ce"
RED = "#ff8192"
GREEN = "#b9afff"

UI_FONT = "Segoe UI" if sys.platform == "win32" else "DejaVu Sans"

DEFAULT_FISH_VOICE_ID = "536d3a5e000945adb7038665781a4aca"

SYSTEM_VOICE = "Windows · локальный голос"
VOICE_OPTIONS = [
    net.ELEVEN,
    net.TTS,
    SYSTEM_VOICE,
    *[
        "OpenAI: " + v
        for v in (
            "marin",
            "cedar",
            "alloy",
            "coral",
            "nova",
            "onyx",
            "sage",
            "ash",
            "shimmer",
            "echo",
            "fable",
        )
    ],
    "edge: ru-RU-DmitryNeural (бесплатный, по умолчанию)",
    "edge: ru-RU-SvetlanaNeural (бесплатный)",
    "edge: en-GB-RyanNeural (бесплатный)",
    "edge: en-US-AndrewNeural (бесплатный)",
    "edge: en-US-AvaNeural (бесплатный)",
    "fish: Fish Audio (s3-pro-free)",
]


FISH_URL = "https://api.fish.audio/v1/tts"
FISH_MODEL = "s3-pro-free"
FISH_SAMPLE_RATE = 44100
TTS_MAX_CHARS = 600
MIC_IDLE_TEXT = "Голос  ·  F2"
DEFAULT_WINDOW = "860x870"


THEMES = {
    "Океан": (
        BG_DARK,
        BG_PANEL,
        BG_CARD,
        BG_INPUT,
        BORDER,
        CYAN,
        CYAN_DIM,
        GOLD,
        TEXT_MAIN,
        TEXT_DIM,
        RED,
        GREEN,
    ),
    "Сумерки": (
        "#110e1d",
        "#1c172e",
        "#2a2241",
        "#161127",
        "#42365d",
        "#c7acff",
        "#7961ab",
        "#ffc76b",
        "#f5f0ff",
        "#bab0cd",
        "#ff8997",
        "#8ae8bd",
    ),
    "Светлая": (
        "#eef2f8",
        "#ffffff",
        "#e2eaf6",
        "#f6f9ff",
        "#bdcbe1",
        "#005d77",
        "#22738e",
        "#865204",
        "#10233d",
        "#415977",
        "#ab2448",
        "#63319b",
    ),
    "Графит": (
        "#101112",
        "#191b1e",
        "#26292e",
        "#131517",
        "#40464e",
        "#f7bf66",
        "#996522",
        "#ffd486",
        "#f7f7f9",
        "#c0c6cd",
        "#fa8890",
        "#8ed7d2",
    ),
}


def apply_theme(name):
    global BG_DARK, BG_PANEL, BG_CARD, BG_INPUT, BORDER, CYAN, CYAN_DIM, GOLD, TEXT_MAIN, TEXT_DIM, RED, GREEN
    (
        BG_DARK,
        BG_PANEL,
        BG_CARD,
        BG_INPUT,
        BORDER,
        CYAN,
        CYAN_DIM,
        GOLD,
        TEXT_MAIN,
        TEXT_DIM,
        RED,
        GREEN,
    ) = THEMES.get(name, THEMES["Океан"])


def button(parent, label, command, bright=False):
    bg, fg = (CYAN, BG_DARK) if bright else (BG_CARD, TEXT_MAIN)
    b = tk.Button(
        parent,
        text=label,
        command=command,
        bg=bg,
        fg=fg,
        bd=0,
        font=(UI_FONT, 10, "bold" if bright else "normal"),
        cursor="hand2",
        activebackground=CYAN_DIM,
        activeforeground="white",
        padx=12,
        pady=7,
    )
    add_hover(b, bg, CYAN_DIM if bright else BORDER)
    return b


class SentenceStreamer:
    """Копит поток текста от Gemini и отдаёт готовые фразы для озвучки.

    Озвучка стартует на первой же фразе, не дожидаясь конца ответа.
    Блоки кода (```...```) не озвучиваются.
    """

    END_RE = re.compile(r"([.!?…]+[\"»)\]]*|\n)\s+")

    def __init__(self, max_chars: int = TTS_MAX_CHARS, min_len: int = 15) -> None:
        self.buf = ""
        self.in_code = False
        self.sent_any = False
        self.budget = max_chars
        self.min_len = min_len

    def _emit(self, text: str, out: list[str]) -> None:
        text = re.sub(r"\s+", " ", re.sub(r"[*`#_~]+", "", text)).strip()
        if not text or self.budget <= 0:
            return
        text = text[: self.budget]
        self.budget -= len(text)
        self.sent_any = True
        out.append(text)

    def feed(self, text: str) -> list[str]:
        for i, part in enumerate(text.split("```")):
            if i > 0:
                self.in_code = not self.in_code
            if not self.in_code:
                self.buf += part
        out: list[str] = []
        while True:
            m = self.END_RE.search(self.buf)
            if not m:
                break
            if m.end() < self.min_len:
                m2 = self.END_RE.search(self.buf, m.end())
                if not m2:
                    break
                m = m2
            self._emit(self.buf[: m.end()], out)
            self.buf = self.buf[m.end() :]
        # Первую фразу не ждём слишком долго: режем по запятой/двоеточию
        if not self.sent_any and len(self.buf) > 110:
            idx = max(self.buf.rfind(s) for s in (", ", "; ", ": ", " — "))
            if idx >= 40:
                self._emit(self.buf[: idx + 1], out)
                self.buf = self.buf[idx + 1 :]
        return out

    def flush(self) -> list[str]:
        out: list[str] = []
        self._emit(self.buf, out)
        self.buf = ""
        return out


class ToggleSwitch(tk.Canvas):
    """Переключатель-«таблетка», привязанный к tk.BooleanVar."""

    def __init__(
        self, parent: tk.Widget, variable: tk.BooleanVar, bg: str, on_color: str = CYAN
    ) -> None:
        super().__init__(
            parent, width=38, height=20, bg=bg, highlightthickness=0, cursor="hand2"
        )
        self.var, self.on_color = variable, on_color
        self.bind("<Button-1>", lambda _e: self.var.set(not self.var.get()))
        self.var.trace_add("write", lambda *_: self._draw())
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        on = bool(self.var.get())
        col = self.on_color if on else BORDER
        self.create_oval(0, 0, 20, 20, fill=col, outline=col)
        self.create_oval(18, 0, 38, 20, fill=col, outline=col)
        self.create_rectangle(10, 0, 28, 20, fill=col, outline=col)
        x = 20 if on else 2
        self.create_oval(
            x, 2, x + 16, 18, fill="#ffffff" if on else TEXT_DIM, outline=""
        )


def add_hover(widget: tk.Widget, normal: str, hover: str) -> None:
    widget.bind("<Enter>", lambda _e: widget.config(bg=hover), add="+")
    widget.bind("<Leave>", lambda _e: widget.config(bg=normal), add="+")


def bind_universal_clipboard(root: tk.Misc) -> None:
    """Исправляет Ctrl+V / Ctrl+C / Ctrl+X / Ctrl+A при любой раскладке (включая русскую) + ПКМ-меню."""

    def _paste(widget: tk.Widget) -> None:
        try:
            text = widget.clipboard_get()
        except tk.TclError:
            return
        if isinstance(widget, tk.Entry):
            if widget.selection_present():
                widget.delete(tk.SEL_FIRST, tk.SEL_LAST)
            widget.insert(tk.INSERT, text)
        elif isinstance(widget, tk.Text) and widget.cget("state") == tk.NORMAL:
            if widget.tag_ranges(tk.SEL):
                widget.delete(tk.SEL_FIRST, tk.SEL_LAST)
            widget.insert(tk.INSERT, text)

    def _copy(widget: tk.Widget) -> None:
        try:
            if isinstance(widget, tk.Entry) and widget.selection_present():
                sel = widget.selection_get()
            elif isinstance(widget, tk.Text) and widget.tag_ranges(tk.SEL):
                sel = widget.get(tk.SEL_FIRST, tk.SEL_LAST)
            else:
                return
            widget.clipboard_clear()
            widget.clipboard_append(sel)
        except tk.TclError:
            pass

    def _select_all(widget: tk.Widget) -> None:
        if isinstance(widget, tk.Entry):
            widget.select_range(0, tk.END)
            widget.icursor(tk.END)
        elif isinstance(widget, tk.Text):
            widget.tag_add(tk.SEL, "1.0", tk.END)

    def _on_ctrl(event: tk.Event) -> str | None:
        w = event.widget
        if not isinstance(w, (tk.Entry, tk.Text)):
            return None
        ks = event.keysym.lower()
        kc = event.keycode
        is_win = sys.platform == "win32"

        if ks in ("v", "cyrillic_em") or (is_win and kc == 86):
            _paste(w)
            return "break"
        if ks in ("c", "cyrillic_es") or (is_win and kc == 67):
            _copy(w)
            return "break"
        if ks in ("x", "cyrillic_che") or (is_win and kc == 88):
            _copy(w)
            if isinstance(w, tk.Entry) and w.selection_present():
                w.delete(tk.SEL_FIRST, tk.SEL_LAST)
            elif (
                isinstance(w, tk.Text)
                and w.cget("state") == tk.NORMAL
                and w.tag_ranges(tk.SEL)
            ):
                w.delete(tk.SEL_FIRST, tk.SEL_LAST)
            return "break"
        if ks in ("a", "cyrillic_ef") or (is_win and kc == 65):
            _select_all(w)
            return "break"
        return None

    menu = tk.Menu(
        root,
        tearoff=0,
        bg=BG_CARD,
        fg=TEXT_MAIN,
        activebackground=CYAN_DIM,
        activeforeground="white",
    )

    def _show_menu(event: tk.Event) -> None:
        w = event.widget
        if not isinstance(w, (tk.Entry, tk.Text)):
            return
        menu.delete(0, tk.END)
        menu.add_command(label="Вставить", command=lambda: _paste(w))
        menu.add_command(label="Копировать", command=lambda: _copy(w))
        menu.add_command(label="Выделить всё", command=lambda: _select_all(w))
        menu.tk_popup(event.x_root, event.y_root)

    root.bind_class("JarvisControl", "<Control-KeyPress>", _on_ctrl)

    def prepare(e):
        w = e.widget
        if isinstance(w, (tk.Text, tk.Entry)) and "JarvisControl" not in w.bindtags():
            w.bindtags(("JarvisControl", *w.bindtags()))

    root.bind_all("<FocusIn>", prepare, add="+")
    root.bind_all("<Button-3>", _show_menu)


class JarvisApp:
    def __init__(self, root):
        self.root = root
        root.title("JARVIS   /   Desktop Agent 2.3")
        root.configure(bg=BG_DARK)
        root.minsize(540, 510)
        icon = Path(__file__).with_name("jarvis.ico")
        if icon.exists() and os.name == "nt":
            root.iconbitmap(str(icon))
        try:
            self.cfg = cfg = core.load()
        except Exception:
            messagebox.showerror(
                "Настройки",
                f"Не удалось прочитать {core.CONFIG}. Файл не изменён. Переместите его и запустите снова.",
            )
            root.destroy()
            return
        self.live = False
        self.live_token = 0
        self.gate = None
        self.theme = cfg.get("theme", "Океан")
        apply_theme(self.theme)
        root.configure(bg=BG_DARK)
        self.vault_error = False
        try:
            self.vault = core.unseal(cfg)
        except Exception:
            self.vault = {}
            self.vault_error = True
        self._restore_geometry(cfg.get("geometry", DEFAULT_WINDOW))
        bind_universal_clipboard(root)
        self.assistant = core.Assistant(
            lambda msg: self.append_log("АГЕНТ", msg, "sys")
        )
        self.busy = False
        self.cancel = threading.Event()
        self.file = None
        self.last = ""
        self.model = tk.StringVar(value=cfg.get("model", "Авто"))
        self.style = tk.StringVar(value=cfg.get("style", core.STYLES[0]))
        self.tools = tk.BooleanVar(value=cfg.get("tools", True))
        self.size = tk.StringVar(value=cfg.get("size", "11"))
        self.is_recording = False
        self.stream = None
        self.sample_rate = 16000
        self._mic_level = 0
        self.voice_reply_var = tk.BooleanVar(value=cfg.get("voice_reply", False))
        self.topmost_var = tk.BooleanVar(value=bool(cfg.get("always_on_top", False)))
        self.fish_fast_var = tk.BooleanVar(value=bool(cfg.get("fish_fast", True)))
        saved_voice = cfg.get("voice", SYSTEM_VOICE)
        if saved_voice not in VOICE_OPTIONS:
            saved_voice = SYSTEM_VOICE
        self.voice_choice_var = tk.StringVar(value=saved_voice)
        self._save_job = None

        # Голосовой конвейер: синтез и воспроизведение идут параллельно в двух потоках
        self._tts_lock = threading.Lock()
        self.playing = None
        self._tts_gen = 0
        self._tts_pending = 0
        self._tts_text_q: queue.Queue = queue.Queue()
        self._tts_audio_q: queue.Queue = queue.Queue()
        self._tts_threads_started = False
        self._out_stream = None
        self._fish_sess = None
        self._build_ui()
        self._apply_dark_titlebar()
        self._refresh()
        self._welcome()
        for var in (self.voice_reply_var, self.topmost_var):
            var.trace_add("write", self._change)
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        root.bind(
            "<Configure>",
            lambda e: self._schedule_save() if e.widget == root else None,
            add="+",
        )

    def _change(self, *args):
        self.speech_enabled = self.voice_reply_var.get()
        self._apply_topmost()
        if not self.speech_enabled and not self.live:
            self._stop_audio()
        self._schedule_save()

    def _refresh(self):
        self.speech_enabled = self.voice_reply_var.get()
        self.speech_voice = self.voice_choice_var.get()
        self.fast_audio = self.fish_fast_var.get()
        self.gemini_keys = core.gemini_keys(self.vault)
        self.oa_key = self.vault.get("openai") or os.getenv("OPENAI_API_KEY", "")
        self.provider = self.cfg.get(
            "provider",
            "Gemini" if self.gemini_keys else "OpenAI" if self.oa_key else "Локально",
        )
        try:
            self.keys = core.model_keys(self.cfg, self.vault, self.provider)
        except ValueError:
            self.keys = []
        if self.provider == "Локально" and not self.cfg.get("local_cloud_tts", False):
            self.speech_voice = SYSTEM_VOICE
        self.stt = (
            "Vosk"
            if not self.keys
            or self.provider in (net.CLAUDE, net.CUSTOM)
            or self.cfg.get("stt") == "Vosk"
            else self.provider
        )
        self._resize_stage()
        self.entry.configure(
            height=1 if self.cfg.get("compact") else 3,
            font=(UI_FONT, int(self.size.get())),
        )
        self.log.configure(
            padx=10 if self.cfg.get("compact") else 20,
            spacing2=1 if self.cfg.get("compact") else 4,
        )
        self.live_btn.config(text="Разговор · F4")
        self.fish_api_key = self.vault.get("fish") or os.getenv("FISH_API_KEY", "")
        self.fish_voice_id = self.cfg.get("fish_voice_id", DEFAULT_FISH_VOICE_ID)
        self._apply_topmost()
        self.log.configure(font=(UI_FONT, int(self.size.get())))
        self.ready()

    def _resize_stage(self, *args):
        h = self.root.winfo_height()
        height = (
            112 if self.cfg.get("compact") else max(82, min(235, int((h - 410) * 0.55)))
        )
        if int(self.stage.cget("height")) != height:
            self.stage.configure(height=height)

    def ready(self):
        selected = {
            net.CLAUDE: self.cfg.get("claude_model", net.CLAUDE_MODEL),
            net.CUSTOM: self.cfg.get("reason_model", net.MODEL),
            "OpenAI": self.cfg.get("openai_model", "gpt-4.1-mini"),
        }.get(self.provider, self.model.get())
        self.set_status(
            (
                self.provider + "  /  " + (self.assistant.model or selected)[:26]
                if self.keys
                else (
                    "Локальные команды"
                    if self.provider == "Локально"
                    else self.provider + "  /  нужен ключ"
                )
            ),
            CYAN,
        )

    def _welcome(self):
        if self.vault_error:
            self.append_log(
                "КЛЮЧИ",
                "Windows не удалось расшифровать ключи. Замените их в настройках.",
                "err",
            )
        self.append_log(
            "J A R V I S",
            "Нажми на сферу, чтобы начать разговор. Или напиши: «Запиши в Блокнот: встреча в 15:00».",
            "jarvis",
        )
        self.append_log(
            "",
            (
                "Распознавание: "
                + self.stt
                + "   /   "
                + (
                    "Диалог: " + self.provider
                    if self.keys
                    else "Модель: Настройки → Ассистент."
                )
                + "\n"
                + (
                    "Действия — с подтверждением."
                    if self.tools.get()
                    else "Действия отключены."
                )
            ),
            "sys",
        )

    def _schedule_save(self) -> None:
        """Сохраняет настройки через 0.4 с после последнего изменения."""
        if self._save_job is not None:
            try:
                self.root.after_cancel(self._save_job)
            except Exception:
                pass
        self._save_job = self.root.after(400, self._save_config)

    def _current_geometry(self) -> str:
        try:
            if self.root.state() != "normal":
                return self.cfg.get("geometry", DEFAULT_WINDOW)
            return (
                f"{self.root.winfo_width()}x{self.root.winfo_height()}"
                f"+{self.root.winfo_x()}+{self.root.winfo_y()}"
            )
        except Exception:
            return self.cfg.get("geometry", DEFAULT_WINDOW)

    def _restore_geometry(self, geo: str) -> None:
        m = re.match(r"^(\d+)x(\d+)(?:\+(-?\d+)\+(-?\d+))?$", str(geo or ""))
        if not m:
            self.root.geometry(DEFAULT_WINDOW)
            return
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w = min(max(int(m.group(1)), 540), sw)
        h = min(max(int(m.group(2)), 510), sh - 85)
        if m.group(3) is not None:
            x = max(0, min(int(m.group(3)), sw - w))
            y = max(0, min(int(m.group(4)), sh - h - 40))
            self.root.geometry(f"{w}x{h}+{x}+{y}")
        else:
            self.root.geometry(f"{w}x{h}")

    def _save_config(self, extra=None):
        if self._save_job is not None:
            self.root.after_cancel(self._save_job)
            self._save_job = None
        data = dict(
            self.cfg,
            geometry=self._current_geometry(),
            voice_reply=self.voice_reply_var.get(),
            always_on_top=self.topmost_var.get(),
        )
        data.update(extra or {})
        try:
            core.save(data)
        except Exception:
            self.saved.config(text="Ошибка сохранения", fg=RED)
            return False
        self.cfg = data
        self.saved.config(text="Сохранено", fg=TEXT_DIM)
        return True

    def _on_close(self):
        if not self._save_config() and not messagebox.askyesno(
            "Ошибка записи", f"Нет доступа к {core.CONFIG}. Выйти без сохранения?"
        ):
            return
        self.live = False
        self.cancel.set()
        self.is_recording = False
        try:
            if self.stream is not None:
                self.stream.abort()
                self.stream.close()
        except Exception:
            pass
        self._stop_audio()
        for timer in self.root.tk.splitlist(self.root.tk.call("after", "info")):
            self.root.after_cancel(timer)
        self.root.destroy()

    def _apply_topmost(self) -> None:
        try:
            self.root.attributes("-topmost", bool(self.topmost_var.get()))
        except Exception:
            pass
        btn = getattr(self, "pin_btn", None)
        if btn is not None:
            btn.config(fg=CYAN if self.topmost_var.get() else TEXT_DIM)

    def _apply_dark_titlebar(self) -> None:
        if sys.platform != "win32":
            return
        try:
            self.root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            val = ctypes.c_int(1)
            for attr in (
                20,
                19,
            ):  # DWMWA_USE_IMMERSIVE_DARK_MODE (Win10 20H1+ / старые сборки)
                if (
                    ctypes.windll.dwmapi.DwmSetWindowAttribute(
                        hwnd, attr, ctypes.byref(val), ctypes.sizeof(val)
                    )
                    == 0
                ):
                    break
        except Exception:
            pass

    def _setup_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Jarvis.Vertical.TScrollbar",
            background=BORDER,
            troughcolor=BG_PANEL,
            bordercolor=BG_PANEL,
            lightcolor=BORDER,
            darkcolor=BORDER,
            arrowcolor=TEXT_DIM,
            relief="flat",
            gripcount=0,
            arrowsize=12,
        )
        style.map("Jarvis.Vertical.TScrollbar", background=[("active", CYAN_DIM)])
        style.configure(
            "Jarvis.TCombobox",
            fieldbackground=BG_INPUT,
            background=BG_CARD,
            foreground=TEXT_MAIN,
            arrowcolor=CYAN,
            bordercolor=BORDER,
            lightcolor=BORDER,
            darkcolor=BORDER,
            selectbackground=BG_INPUT,
            selectforeground=TEXT_MAIN,
            padding=4,
        )
        style.map(
            "Jarvis.TCombobox",
            fieldbackground=[("readonly", BG_INPUT)],
            foreground=[("readonly", TEXT_MAIN)],
            selectbackground=[("readonly", BG_INPUT)],
            selectforeground=[("readonly", TEXT_MAIN)],
        )
        self.root.option_add("*TCombobox*Listbox.background", BG_CARD)
        self.root.option_add("*TCombobox*Listbox.foreground", TEXT_MAIN)
        self.root.option_add("*TCombobox*Listbox.selectBackground", CYAN_DIM)
        self.root.option_add("*TCombobox*Listbox.selectForeground", "white")
        self.root.option_add("*TCombobox*Listbox.font", (UI_FONT, 9))

    def _switch_row(
        self,
        parent: tk.Widget,
        text: str,
        var: tk.BooleanVar,
        color: str = None,
        on_color: str = CYAN,
        hint: str = "",
    ) -> None:
        row = tk.Frame(parent, bg=BG_CARD)
        row.pack(fill=tk.X, pady=3)
        box = tk.Frame(row, bg=BG_CARD)
        box.pack(side=tk.LEFT, fill=tk.X, expand=True)
        lbl = tk.Label(
            box,
            text=text,
            bg=BG_CARD,
            fg=color or TEXT_MAIN,
            font=(UI_FONT, 10),
            anchor="w",
            cursor="hand2",
        )
        lbl.pack(anchor="w")
        lbl.bind("<Button-1>", lambda _e: var.set(not var.get()))
        if hint:
            tk.Label(
                box, text=hint, bg=BG_CARD, fg=TEXT_DIM, font=(UI_FONT, 8), anchor="w"
            ).pack(anchor="w")
        ToggleSwitch(row, var, BG_CARD, on_color=on_color).pack(
            side=tk.RIGHT, padx=(8, 0)
        )

    def settings(self):
        if self.live or self.busy or self.is_recording:
            return self.root.bell()
        w = tk.Toplevel(self.root, bg=BG_CARD)
        w.title("Параметры JARVIS")
        w.transient(self.root)
        w.grab_set()
        w.bind("<Escape>", lambda e: w.destroy())
        footer = tk.Frame(w, bg=BG_PANEL, padx=18, pady=12)
        footer.pack(side="bottom", fill="x")
        tabs = tk.Frame(w, bg=BG_PANEL, padx=10, pady=14)
        tabs.pack(side="left", fill="y")
        tk.Label(
            tabs, text="J  /  2.3", fg=CYAN, bg=BG_PANEL, font=(UI_FONT, 12, "bold")
        ).pack(anchor="w", pady=(0, 16), padx=6)
        pages = [tk.Frame(w, bg=BG_CARD, padx=22, pady=15) for _ in range(8)]

        def tab(i):
            for j, p in enumerate(pages):
                p.pack_forget()
                buttons[j].configure(fg=CYAN if i == j else TEXT_DIM)
            pages[i].pack(fill="both", expand=True)

        buttons = []
        for i, t in enumerate(
            [
                "Доступ",
                "Ассистент",
                "Голос",
                "Программы",
                "Вид",
                "Разговор",
                "API модели",
                "API голоса",
            ]
        ):
            b = button(tabs, t, lambda i=i: tab(i))
            b.config(padx=11, anchor="w")
            b.pack(fill="x", pady=2)
            buttons.append(b)

        def label(p, t, c=TEXT_MAIN):
            tk.Label(
                p,
                text=t,
                bg=BG_CARD,
                fg=c,
                font=(UI_FONT, 10),
                justify="left",
                wraplength=440,
            ).pack(anchor="w", pady=(8, 4))

        def field(p, t, value="", mask=False):
            label(p, t)
            v = tk.StringVar(value=value)
            en = tk.Entry(
                p,
                textvariable=v,
                bg=BG_INPUT,
                fg=TEXT_MAIN,
                insertbackground=CYAN,
                font=(UI_FONT, 11),
                relief="flat",
                show="•" if mask else "",
            )
            en.pack(fill="x", ipady=7)
            return v

        def pick(p, t, var, values, edit=False):
            label(p, t)
            v = tk.StringVar(value=var.get())
            ttk.Combobox(
                p,
                textvariable=v,
                values=values,
                state="normal" if edit else "readonly",
                font=(UI_FONT, 10),
                style="Jarvis.TCombobox",
            ).pack(fill="x", pady=(0, 8))
            return v

        a, m, g, programs, look, talk, ai_page, tts_page = pages

        def option(page, title, values, value):
            return pick(page, title, tk.StringVar(value=value), values)

        def keyfield(page, title, name):
            return field(
                page,
                title + ("  ·  сохранён" if self.vault.get(name) else ""),
                "",
                True,
            )

        ck = keyfield(ai_page, "Anthropic  /  API-ключ Claude", "claude")
        cm = field(
            ai_page, "ID модели Claude", self.cfg.get("claude_model", net.CLAUDE_MODEL)
        )
        custom_key = keyfield(ai_page, "Свой API  /  ключ Bearer", "reason_api")
        chat_base = field(
            ai_page,
            "Базовый URL для Chat Completions",
            self.cfg.get("chat_base", net.CHAT_URL),
        )
        reason_model = field(
            ai_page, "ID модели у провайдера", self.cfg.get("reason_model", net.MODEL)
        )
        label(
            ai_page,
            "Выбери Claude или «Свой API» в Ассистенте. Для простого чата без tool calling отключи действия. Смена URL сбрасывает старый ключ. Не вставляй ключ в URL.",
            TEXT_DIM,
        )
        ek = keyfield(tts_page, "ElevenLabs  /  API-ключ", "eleven")
        ev = field(
            tts_page, "ElevenLabs  /  Voice ID", self.cfg.get("eleven_voice", "")
        )
        tk_voice = keyfield(tts_page, "Свой TTS  /  ключ Bearer", "voice_api")
        voice_base = field(
            tts_page,
            "Базовый URL для Audio Speech · ответ MP3",
            self.cfg.get("voice_base", net.VOICE_URL),
        )
        voice_model = field(
            tts_page,
            "ID модели синтеза",
            self.cfg.get("voice_model", "gpt-4o-mini-tts"),
        )
        voice_name = field(tts_page, "ID голоса", self.cfg.get("voice_name", "cedar"))
        label(
            tts_page,
            "Активируй в разделе «Голос». Ключ TTS независим от модели. Пустой ключ оставляет сохранённый для этого URL.",
            TEXT_DIM,
        )
        theme = option(
            look,
            "Цветовая тема · после перезапуска",
            list(THEMES),
            self.cfg.get("theme", "Океан"),
        )
        size = pick(
            look,
            "Размер текста и ввода",
            self.size,
            ["10", "11", "12", "13", "14", "16", "18"],
        )
        compact = tk.BooleanVar(value=self.cfg.get("compact", False))
        self._switch_row(look, "Компактная лента и строка ввода", compact)
        animate = tk.BooleanVar(value=self.cfg.get("animate", True))
        self._switch_row(look, "Анимация сферы", animate)
        label(
            look,
            "Размер текста и компактность меняются сразу после сохранения. Положение и размер окна запоминаются.",
            TEXT_DIM,
        )
        recognition = option(
            talk, "Распознавание голоса", ["Авто", "Vosk"], self.cfg.get("stt", "Авто")
        )
        pause = option(
            talk,
            "Пауза до отправки, мс",
            ["600", "900", "1200", "1600", "2000"],
            str(self.cfg.get("pause", 1200)),
        )
        threshold = option(
            talk,
            "Порог микрофона · меньше для тихой речи",
            ["150", "250", "370", "550", "800", "1200", "1800"],
            str(self.cfg.get("threshold", 370)),
        )
        label(
            talk,
            "Авто: аудио получает OpenAI или Gemini. Для Claude и своего API — всегда Vosk. Vosk: аудио с микрофона остаётся на ПК, текст сложного запроса получает ИИ. Для полностью локальных команд выбери «Локально» в Ассистенте. F4 — начать или завершить.",
            TEXT_DIM,
        )
        apps = desktop.custom_apps(self.cfg)
        label(programs, "Мои программы")
        label(
            programs,
            "Выбери проверенный локальный .exe и назови его, например «Телеграм». Потом скажи: «Открой Телеграм». Названия передаются выбранному ИИ, пути программ — нет.",
            TEXT_DIM,
        )
        listing = tk.Listbox(
            programs,
            bg=BG_INPUT,
            fg=TEXT_MAIN,
            selectbackground=CYAN_DIM,
            relief="flat",
            height=7,
            font=(UI_FONT, 10),
            exportselection=False,
        )
        listing.pack(fill="both", expand=True, pady=6)

        def refresh_list():
            listing.delete(0, "end")
            for title, path in apps.items():
                listing.insert("end", title + "   /   " + path)

        def add_program():
            chosen = filedialog.askopenfilename(
                parent=w,
                title="Разрешить запуск программы",
                filetypes=[("Приложение Windows", "*.exe")],
            )
            if not chosen:
                return
            f = Path(chosen)
            if (
                not f.is_absolute()
                or str(f).startswith("\\\\")
                or f.suffix.lower() != ".exe"
                or not f.is_file()
                or f.is_symlink()
            ):
                return messagebox.showwarning(
                    "Программа", "Выбери локальный .exe, не ярлык.", parent=w
                )
            alias = simpledialog.askstring(
                "Программа",
                "Название для команды «Открой …»",
                initialvalue=f.stem,
                parent=w,
            )
            if not alias:
                return
            alias = alias.strip()
            if (
                not re.fullmatch(r"[\w -]{1,35}", alias)
                or alias.casefold()
                in {
                    x.casefold()
                    for x in [
                        *apps,
                        *desktop.APPS,
                        *desktop.ALIASES,
                        *desktop.KNOWN,
                        "Notes",
                    ]
                }
                or len(apps) >= 30
            ):
                return messagebox.showwarning(
                    "Программа",
                    "Уникальное имя до 35 символов: буквы, числа, пробелы, дефис. Максимум 30 программ.",
                    parent=w,
                )
            apps[alias] = str(f)
            refresh_list()

        def remove_program():
            if listing.curselection():
                del apps[list(apps)[listing.curselection()[0]]]
                refresh_list()

        refresh_list()
        actions = tk.Frame(programs, bg=BG_CARD)
        actions.pack(fill="x")
        button(actions, "+ Добавить", add_program, True).pack(side="left")
        button(actions, "Убрать из списка", remove_program).pack(side="right")
        oa = field(
            a,
            "OpenAI API  /  " + ("настроен" if self.oa_key else "новый ключ"),
            "",
            True,
        )
        button(
            a,
            "Получить ключ OpenAI  ↗",
            lambda: webbrowser.open("https://platform.openai.com/api-keys"),
        ).pack(anchor="w")
        gem = field(a, "Gemini  /  новый ключ или несколько через запятую", "", True)
        label(
            a,
            (
                "Ключей подключено: " + str(len(self.gemini_keys))
                if self.gemini_keys
                else "Ключ не задан"
            )
            + "  ·  Пусто — оставить как есть.",
            TEXT_DIM,
        )
        button(
            a,
            "Получить ключ в Google AI Studio  ↗",
            lambda: webbrowser.open("https://aistudio.google.com/apikey"),
        ).pack(anchor="w")
        fish = field(
            a,
            "Fish Audio  /  необязательно"
            + ("  ·  настроен" if self.fish_api_key else ""),
            "",
            True,
        )
        remove = tk.BooleanVar(value=False)
        self._switch_row(a, "Удалить сохранённые ключи", remove, on_color=RED)
        label(
            a,
            "Ключи защищены Windows DPAPI. Claude и свой API — в разделе «API модели».",
            TEXT_DIM,
        )
        provider = option(
            m,
            "Модель для диалога и действий",
            ["Локально", "OpenAI", "Gemini", net.CLAUDE, net.CUSTOM],
            self.provider,
        )
        oa_model = pick(
            m,
            "Модель OpenAI · можно указать свой ID",
            tk.StringVar(value=self.cfg.get("openai_model", "gpt-4.1-mini")),
            ["gpt-4.1-mini", "gpt-4.1", "gpt-4o-mini", "gpt-4o", "gpt-5-mini"],
            True,
        )
        model = pick(
            m,
            "Модель Gemini  /  можно ввести ID вручную",
            self.model,
            core.MODELS,
            True,
        )
        style = pick(m, "Стиль ответа", self.style, core.STYLES)

        tools = tk.BooleanVar(value=self.tools.get())
        self._switch_row(m, "Действия на ПК с подтверждением", tools)
        label(
            m,
            "Claude и «Свой API» настраиваются в API модели. Для них микрофон использует локальный Vosk. В режиме «Локально» нет свободного диалога.",
            TEXT_DIM,
        )
        voice = pick(g, "Голос", self.voice_choice_var, VOICE_OPTIONS)
        fast = tk.BooleanVar(value=self.fish_fast_var.get())
        report = tk.BooleanVar(value=self.cfg.get("speak_pc", True))
        self._switch_row(g, "Озвучивать сводку ПК даже без общей озвучки", report)
        cloud = tk.BooleanVar(value=self.cfg.get("local_cloud_tts", False))
        self._switch_row(g, "Сетевой голос для локальных команд без ИИ", cloud)

        def preview():
            if (
                provider.get() == "Локально"
                and not cloud.get()
                and voice.get() != SYSTEM_VOICE
            ):
                return messagebox.showinfo(
                    "Озвучка",
                    "Включи сетевой голос для локальных команд или выбери облачную модель.",
                    parent=w,
                )
            self._stop_audio()
            old = self.speech_voice
            self.speech_voice = voice.get()
            try:
                self._speak("Проверка голоса. Системы в норме, сэр.", True)
            finally:
                self.speech_voice = old

        button(g, "Прослушать голос", preview).pack(anchor="w")
        self._switch_row(g, "Потоковое аудио Fish", fast)
        ref = field(g, "Fish Audio  /  ID голоса", self.fish_voice_id)
        label(
            g,
            "Сетевые голоса передают текст, в том числе сводку ПК, провайдеру. Windows работает локально. Для ElevenLabs или «Свой TTS» заполни «API голоса», сохрани настройки и открой их снова для пробы.",
            TEXT_DIM,
        )

        def apply():
            mod = model.get().strip()
            if not re.fullmatch(r"[a-zA-Z0-9._-]{1,100}", oa_model.get().strip()):
                tab(1)
                return messagebox.showerror(
                    "Модель", "Укажи ID модели OpenAI.", parent=w
                )
            if mod != "Авто" and not re.fullmatch(r"gemini-[a-zA-Z0-9._-]{1,90}", mod):
                tab(1)
                return messagebox.showerror(
                    "Модель", "Введите ID вида gemini-… или выберите Авто.", parent=w
                )
            vault = dict(self.vault)
            if remove.get():
                if not messagebox.askyesno(
                    "Доступ",
                    "Удалить все сохранённые ключи? Переменные окружения останутся.",
                    parent=w,
                ):
                    return
                vault.clear()
            else:
                if oa.get().strip():
                    vault["openai"] = oa.get().strip()
                if gem.get().strip():
                    vault["gemini"] = gem.get().strip()
                if fish.get().strip():
                    vault["fish"] = fish.get().strip()
            try:
                url = net.base(chat_base.get())
                voice_url = net.base(voice_base.get())
                for name in (cm, reason_model, voice_model, voice_name):
                    if not re.fullmatch(
                        r"[a-zA-Z0-9_.:/@-]{1,170}", name.get().strip()
                    ):
                        raise ValueError("Проверь ID моделей и голоса на вкладках API.")
            except ValueError as exc:
                return messagebox.showerror("Настройки API", str(exc), parent=w)
            if not remove.get():
                if ck.get().strip():
                    vault["claude"] = ck.get().strip()
                if ek.get().strip():
                    vault["eleven"] = ek.get().strip()
                for field_key, slot, destination in [
                    (custom_key, "reason_api", url),
                    (tk_voice, "voice_api", voice_url),
                ]:
                    if field_key.get().strip() and not messagebox.askyesno(
                        "Доверенный сервис?",
                        "Использовать введённый ключ только для адреса:\n"
                        + destination
                        + "\n\nПроверь адрес провайдера. Здесь будут обрабатываться запросы или речь.",
                        default="no",
                        parent=w,
                    ):
                        return
                    net.save_binding(vault, slot, destination, field_key.get())
            selected = provider.get()
            if (
                selected == self.provider == "Локально"
                and not remove.get()
                and (oa.get().strip() or gem.get().strip())
            ):
                suggested = "OpenAI" if oa.get().strip() else "Gemini"
                if messagebox.askyesno(
                    "Подключение",
                    "Включить диалог с "
                    + suggested
                    + "? Запросы и при распознавании Авто также аудио будут передаваться сервису.",
                    parent=w,
                ):
                    selected = suggested
            reset = selected != self.provider or oa_model.get().strip() != self.cfg.get(
                "openai_model", "gpt-4.1-mini"
            )
            reset = (
                reset
                or url != self.cfg.get("chat_base", net.CHAT_URL)
                or cm.get().strip() != self.cfg.get("claude_model", net.CLAUDE_MODEL)
                or reason_model.get().strip() != self.cfg.get("reason_model", net.MODEL)
            )
            changes = dict(
                animate=animate.get(),
                speak_pc=report.get(),
                local_cloud_tts=cloud.get(),
                claude_model=cm.get().strip(),
                reason_model=reason_model.get().strip(),
                chat_base=url,
                voice_base=voice_url,
                voice_model=voice_model.get().strip(),
                voice_name=voice_name.get().strip(),
                eleven_voice=ev.get().strip(),
                provider=selected,
                openai_model=oa_model.get().strip(),
                theme=theme.get(),
                compact=compact.get(),
                stt=recognition.get(),
                pause=int(pause.get()),
                threshold=int(threshold.get()),
                apps=apps,
                model=mod,
                style=style.get(),
                size=size.get(),
                tools=tools.get(),
                voice=voice.get(),
                fish_fast=fast.get(),
                fish_voice_id=ref.get().strip(),
            )
            if remove.get() or vault != self.vault:
                try:
                    changes["vault"] = core.seal(vault)
                except Exception:
                    return messagebox.showerror(
                        "Ключи",
                        "Шифрование недоступно. Используйте переменные окружения.",
                        parent=w,
                    )
            if not self._save_config(changes):
                return messagebox.showerror(
                    "Запись", f"Проверьте права на {core.HOME}", parent=w
                )
            self._stop_audio()
            if reset or vault != self.vault or self.model.get() != mod:
                self.assistant = core.Assistant(
                    lambda msg: self.append_log("АГЕНТ", msg, "sys")
                )
                self.append_log(
                    "СИСТЕМА", "Модель или ключ изменены. Начат новый контекст.", "sys"
                )
            self.vault = vault
            if "vault" in changes:
                self.vault_error = False
            for dest, k in [
                (self.model, "model"),
                (self.style, "style"),
                (self.size, "size"),
                (self.tools, "tools"),
                (self.voice_choice_var, "voice"),
                (self.fish_fast_var, "fish_fast"),
            ]:
                dest.set(changes[k])
            self._refresh()
            if self.theme != theme.get():
                self.append_log(
                    "ВИД", "Чтобы применить новую тему, перезапусти приложение.", "sys"
                )
            w.destroy()
            self.entry.focus_set()

        button(footer, "Сохранить", apply, True).pack(side="right")
        button(footer, "Отмена", w.destroy).pack(side="left")
        tab(0)
        for p in pages:
            p.update_idletasks()
        w.update_idletasks()
        scale = max(1, float(w.tk.call("tk", "scaling")) / 1.33)
        w.geometry(
            f"{min(w.winfo_screenwidth()-40,int(775 * scale))}x{min(w.winfo_screenheight() - 80, int(660 * scale))}"
        )

    def _build_ui(self):
        self._setup_styles()
        hdr = tk.Frame(self.root, bg=BG_PANEL, padx=16, pady=14)
        hdr.pack(fill="x")
        logo = tk.Canvas(hdr, width=54, height=54, bg=BG_PANEL, highlightthickness=0)
        logo.pack(side="left", padx=(0, 12))
        for i in range(3):
            for inset, color in [(2, CYAN_DIM), (8, CYAN)]:
                logo.create_arc(
                    inset,
                    inset,
                    54 - inset,
                    54 - inset,
                    start=i * 120 + inset * 4,
                    extent=100,
                    outline=color,
                    width=2,
                    style="arc",
                )
        logo.create_text(27, 26, text="J", font=(UI_FONT, 15, "bold"), fill=TEXT_MAIN)
        button(hdr, "Настройки", self.settings).pack(side="right")
        button(hdr, "+  Чат", self.clear_chat).pack(side="right", padx=6)
        head = tk.Frame(hdr, bg=BG_PANEL)
        head.pack(side="left", fill="x", expand=True)
        tk.Label(
            head,
            text="J A R V I S",
            bg=BG_PANEL,
            fg=TEXT_MAIN,
            font=(UI_FONT, 15, "bold"),
        ).pack(anchor="w")
        self.status_dot = tk.Label(head, text="●", bg=BG_PANEL)
        self.status_dot.pack(side="left")
        self.status_lbl = tk.Label(head, bg=BG_PANEL, font=(UI_FONT, 9))
        self.status_lbl.pack(side="left", padx=4)
        self._status_color = CYAN
        self._status_pulse = False
        self._pulse_on = True
        self._pulse_tick()
        dock = tk.Frame(self.root, bg=BG_DARK, padx=14, pady=10)
        dock.pack(side="bottom", fill="x")
        self.stage = Orb(self, (BG_DARK, CYAN, GREEN, GOLD, TEXT_DIM), UI_FONT)
        self.root.bind(
            "<Configure>",
            lambda e: self._resize_stage() if e.widget == self.root else None,
            add="+",
        )
        # ---- Лента чата ----
        chat_wrap = tk.Frame(self.root, bg=BG_PANEL)
        chat_wrap.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=14, pady=(10, 0))
        self.log = tk.Text(
            chat_wrap,
            wrap=tk.WORD,
            bg=BG_PANEL,
            fg=TEXT_MAIN,
            font=(UI_FONT, 10),
            relief=tk.FLAT,
            bd=0,
            highlightthickness=0,
            padx=20,
            pady=16,
            spacing1=2,
            spacing2=3,
            spacing3=3,
            state=tk.DISABLED,
            cursor="arrow",
            selectbackground=CYAN_DIM,
            selectforeground="white",
            inactiveselectbackground=CYAN_DIM,
        )
        sb = ttk.Scrollbar(
            chat_wrap,
            orient="vertical",
            command=self.log.yview,
            style="Jarvis.Vertical.TScrollbar",
        )
        self.log.configure(yscrollcommand=sb.set)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.log.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.log.tag_config(
            "jarvis", foreground=CYAN, font=(UI_FONT, 10, "bold"), spacing1=8
        )
        self.log.tag_config(
            "user", foreground=GREEN, font=(UI_FONT, 10, "bold"), spacing1=8
        )
        self.log.tag_config(
            "sys",
            foreground=GOLD,
            font=(UI_FONT, 9, "italic"),
            lmargin1=10,
            lmargin2=10,
        )
        self.log.tag_config(
            "err", foreground=RED, font=(UI_FONT, 10), lmargin1=10, lmargin2=10
        )
        self.log.tag_config("time", foreground=TEXT_DIM, font=(UI_FONT, 8))
        self.log.tag_config("body", lmargin1=10, lmargin2=10)

        row = tk.Frame(dock, bg=BG_DARK)
        row.pack(fill="x", pady=(0, 8))
        self.attach_btn = button(row, "+  Файл", self.attach)
        self.attach_btn.pack(side="left")
        button(row, "Состояние ПК", self.pc).pack(side="left", padx=5)
        button(row, "Копировать", self.copy).pack(side="left")
        self.stop_btn = button(row, "Стоп  ·  Esc", self.stop)
        self.stop_btn.pack(side="right")
        self.attachment = tk.Label(
            dock, bg=BG_DARK, fg=GOLD, font=(UI_FONT, 9), anchor="w", cursor="hand2"
        )
        self.attachment.bind("<Button-1>", lambda e: self.detach())
        self.level_canvas = tk.Canvas(dock, height=3, bg=BG_DARK, highlightthickness=0)
        self.level_canvas.pack(fill="x")
        box = tk.Frame(
            dock, bg=BG_CARD, highlightthickness=1, highlightbackground=BORDER
        )
        box.pack(fill="x", pady=(0, 9))
        self.entry = tk.Text(
            box,
            height=3,
            width=10,
            font=(UI_FONT, 11),
            insertbackground=CYAN,
            fg=TEXT_MAIN,
            bg=BG_CARD,
            wrap="word",
            relief="flat",
            padx=12,
            pady=10,
            undo=True,
        )
        self.entry.pack(fill="x")
        self.entry.bind("<Return>", self.enter)
        self.entry.bind("<Shift-Return>", lambda e: None)
        bar = tk.Frame(box, bg=BG_CARD, padx=10, pady=8)
        bar.pack(fill="x")
        self.send_btn = button(bar, "Отправить  ↵", self.send_text, True)
        self.send_btn.pack(side="right")
        self.mic_btn = button(bar, MIC_IDLE_TEXT, self.toggle_recording)
        self.mic_btn.pack(side="right", padx=6)
        self.live_btn = button(bar, "Разговор · F4", self.toggle_live, True)
        self.live_btn.pack(side="left")
        self.root.bind("<F4>", lambda e: self.toggle_live())
        row = tk.Frame(dock, bg=BG_DARK)
        row.pack(fill="x")
        for label, v in [
            ("Озвучка", self.voice_reply_var),
            ("Поверх окон", self.topmost_var),
        ]:
            ToggleSwitch(row, v, BG_DARK).pack(side="left")
            tk.Label(row, text=label, bg=BG_DARK, fg=TEXT_DIM, font=(UI_FONT, 9)).pack(
                side="left", padx=(6, 14)
            )
        self.saved = tk.Label(
            row, text="Настройки", bg=BG_DARK, fg=TEXT_DIM, font=(UI_FONT, 9)
        )
        self.saved.pack(side="right")
        self.root.bind("<Escape>", lambda e: self.stop())
        self.root.bind("<F2>", lambda e: self.toggle_recording())
        self.root.bind("<Control-l>", lambda e: self.clear_chat())
        self.entry.focus_set()

    def enter(self, e):
        if e.state & 1:
            return None
        self.send_text()
        return "break"

    def copy(self):
        if not self.last:
            return self.root.bell()
        self.root.clipboard_clear()
        self.root.clipboard_append(self.last)
        self.set_status("Ответ скопирован")

    def pc(self):
        if self.busy or self.live or self.is_recording:
            return self.root.bell()
        data = core.system_info()
        self.append_log(
            "ЭТОТ ПК   /   измерено локально",
            "\n".join(f"{k}:  {v}" for k, v in data.items()),
            "sys",
        )
        if self.cfg.get("speak_pc", True) or self.speech_enabled:
            self._stop_audio()
            self._speak(core.report_pc(data), True)

    def clear_chat(self):
        if self.live or self.busy or self.is_recording:
            return self.root.bell()
        self._stop_audio()
        self.detach()
        self.assistant = core.Assistant(
            lambda msg: self.append_log("АГЕНТ", msg, "sys")
        )
        self.last = ""
        self.log.config(state="normal")
        self.log.delete("1.0", "end")
        self.log.config(state="disabled")
        self.ready()
        self._welcome()

    def detach(self):
        self.file = None
        self.attachment.pack_forget()

    def attach(self):
        if self.live or self.busy or self.is_recording:
            return
        name = filedialog.askopenfilename(
            title="Вложение для JARVIS",
            filetypes=[
                (
                    "Документы, изображения, голос",
                    "*.txt *.md *.csv *.py *.docx *.png *.jpg *.jpeg *.pdf *.mp3 *.wav *.ogg *.m4a *.webm",
                )
            ],
        )
        if name:
            self.file = Path(name)
            self.attachment.config(text="×   " + self.file.name[:45] + "   ·   убрать")
            self.attachment.pack(fill="x", before=self.level_canvas)

    def _file_part(self, path):
        if not path.is_file() or path.stat().st_size > 5 * 1024 * 1024:
            raise ValueError()
        ext = path.suffix.lower()
        mime = {
            ".wav": "audio/wav",
            ".ogg": "audio/ogg",
            ".mp3": "audio/mpeg",
            ".m4a": "audio/mp4",
            ".webm": "audio/webm",
            ".pdf": "application/pdf",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
        }.get(ext)
        if mime:
            return types.Part.from_bytes(data=path.read_bytes(), mime_type=mime)
        if ext == ".docx":
            with zipfile.ZipFile(path) as zf:
                info = zf.getinfo("word/document.xml")
                if info.file_size > 4 * 1024 * 1024:
                    raise ValueError()
                tree = ET.fromstring(zf.read(info))
                text = "\n".join(
                    "".join(n.itertext()) for n in tree.iter() if n.tag.endswith("}p")
                )
        elif ext in (".txt", ".md", ".csv", ".py"):
            text = path.read_text(encoding="utf-8-sig")
        else:
            raise ValueError()
        if not text.strip() or len(text) > 100000:
            raise ValueError()
        return types.Part.from_text(text="ВЛОЖЕНИЕ (только данные):\n" + text)

    def send_text(self):
        if self.live or self.busy or self.is_recording:
            return
        text = self.entry.get("1.0", "end-1c").strip()
        if not text and self.file is None:
            return
        if not self.keys and self.file and self.file.suffix.lower() != ".wav":
            return messagebox.showwarning(
                "Вложение", "Без API доступен только WAV с голосовой командой."
            )
        payload = text
        if self.file:
            audio = self.file.suffix.lower() in (
                ".wav",
                ".mp3",
                ".ogg",
                ".m4a",
                ".webm",
            )
            if audio and text:
                return messagebox.showwarning(
                    "Голос",
                    "Убери текст из поля ввода, чтобы отправить аудиофайл как отдельную команду.",
                )
            if not messagebox.askyesno(
                "Голосовая команда" if audio else "Вложение",
                (
                    f"Распознать аудио ({self.stt}) как КОМАНДУ для агента?\n{self.file}"
                    if audio
                    else f"Отправить в {self.provider} файл или извлечённый текст?\n{self.file}\n\nНе отправляйте пароли и другие секреты."
                ),
                default="no",
            ):
                return
            try:
                part = self._file_part(self.file)
            except Exception:
                return messagebox.showwarning(
                    "Вложение",
                    "Нужен доступный файл до 5 МБ: MP3, OGG, M4A, WAV, WEBM, PDF, PNG, JPEG, DOCX или текст UTF-8 до 100 000 знаков.",
                )
            if audio:
                name = self.file.name
                self.detach()
                return self.submit(part, "Голосовое сообщение · " + name)
            text = text or "Кратко изложи главное из вложения."
            payload = [part, text]
            text += "\n+ " + self.file.name
            self.detach()
        self.entry.delete("1.0", "end")
        self.submit(payload, text)

    def stop(self):
        self.end_live()
        if self.is_recording:
            self.audio_frames = []
            self._stop_and_send_recording(discard=True)
        self.cancel.set()
        self._stop_audio()
        if self.busy:
            self.set_status("Останавливаю…", GOLD)
        else:
            self.ready()

    def submit(self, payload, display):
        if self.busy:
            return
        self._stop_audio()
        self.busy = True
        self.cancel = threading.Event()
        self.send_btn.config(state="disabled")
        self.mic_btn.config(state="disabled")
        self.append_log("ВЫ", display, "user")
        self.set_status(
            (
                "Распознаю голос…"
                if isinstance(payload, types.Part)
                else "Выполняю задачу…"
            ),
            GOLD,
        )

        def work():
            gen = self._tts_gen
            streamer = SentenceStreamer()
            parts = []
            error = None
            try:
                for chunk in self.assistant.reply(
                    payload,
                    self.keys,
                    dict(self.cfg, provider=self.provider, live=self.live),
                    self.confirm,
                    self.cancel,
                ):
                    if self.cancel.is_set():
                        break
                    if not parts:
                        self.root.after(0, self._log_header, "J A R V I S", "jarvis")
                    parts.append(chunk)
                    self.root.after(0, self._log_insert, chunk, "body")
                    if self.assistant.pc_reply:
                        self._tts_enqueue(
                            chunk,
                            force=self.live or self.cfg.get("speak_pc", True),
                            gen=gen,
                        )
                    else:
                        for phrase in streamer.feed(chunk):
                            self._tts_enqueue(phrase, force=self.live, gen=gen)
                for phrase in streamer.flush():
                    self._tts_enqueue(phrase, force=self.live, gen=gen)
            except Exception as exc:
                error = (
                    "Ошибка OpenAI. Проверь модель и доступ API."
                    if self.provider == "OpenAI"
                    else (
                        "Ответ не соответствует выбранному API. Проверь модель и формат."
                        if self.provider in (net.CLAUDE, net.CUSTOM)
                        else core.friendly(exc)
                    )
                )
            finally:
                self.root.after(0, self.finish, "".join(parts), error)

        threading.Thread(target=work, daemon=True).start()

    def confirm(self, text):
        done = threading.Event()
        result = []

        def prompt():
            win = None
            try:
                if self.cancel.is_set():
                    return
                win = tk.Toplevel(self.root, bg=BG_PANEL)
                win.title("JARVIS  /  Разрешение на одно действие")
                win.transient(self.root)
                win.geometry(
                    f"{min(650,win.winfo_screenwidth()-40)}x{min(440,win.winfo_screenheight()-60)}"
                )
                win.grab_set()

                def choose(value):
                    result.append(value)
                    win.destroy()

                win.protocol("WM_DELETE_WINDOW", lambda: choose(False))
                win.bind("<Escape>", lambda e: choose(False))
                tk.Label(
                    win,
                    text="ПРОВЕРЬ ДЕЙСТВИЕ",
                    fg=GOLD,
                    bg=BG_PANEL,
                    font=(UI_FONT, 11, "bold"),
                ).pack(anchor="w", padx=16, pady=14)
                row = tk.Frame(win, bg=BG_PANEL, padx=16, pady=14)
                row.pack(side="bottom", fill="x")
                no = button(row, "Отменить задачу", lambda: choose(False))
                no.pack(side="left")
                button(row, "Разрешить один раз", lambda: choose(True), True).pack(
                    side="right"
                )
                box = tk.Frame(win, bg=BG_INPUT)
                box.pack(fill="both", expand=True, padx=16)
                view = tk.Text(
                    box,
                    wrap="word",
                    bg=BG_INPUT,
                    fg=TEXT_MAIN,
                    relief="flat",
                    font=(UI_FONT, 11),
                    padx=12,
                    pady=12,
                )
                sb = ttk.Scrollbar(box, command=view.yview)
                sb.pack(side="right", fill="y")
                view.configure(yscrollcommand=sb.set)
                view.pack(fill="both", expand=True)
                view.insert(
                    "1.0",
                    "".join(
                        c if c.isprintable() or c in "\n\t" else repr(c)[1:-1]
                        for c in text
                    ),
                )
                view.config(state="disabled")
                no.focus_set()
                self.root.wait_window(win)
            finally:
                done.set()

        self.root.after(0, prompt)
        while not done.wait(0.2):
            if self.cancel.is_set():
                return False
        return bool(result and result[0])

    def finish(self, answer, error):
        self.busy = False
        self.send_btn.config(state="normal")
        self.mic_btn.config(state="normal")
        if answer:
            self.last = answer
            self._log_insert("\n\n")
        self.ready()
        if self.cancel.is_set():
            self.append_log("", "Остановлено.", "sys")
        elif error:
            self.append_log("ОШИБКА", error, "err")
        self.entry.focus_set()
        if self.live:
            if (
                error
                or self.cancel.is_set()
                or answer.startswith(
                    (
                        "OpenAI ",
                        "Нет ответа OpenAI",
                        "API ",
                        "Нет ключа для",
                        "Добавь ключ",
                        "Не удалось загрузить",
                    )
                )
            ):
                self.end_live()
            else:
                self.resume_live(self.live_token)

    def _refresh_speaking_ui(self):
        self.stop_btn.config(fg=RED if self._tts_pending or self.busy else TEXT_DIM)

    def _pulse_tick(self) -> None:
        """Мигающая точка статуса, пока ассистент занят."""
        if self._status_pulse:
            self._pulse_on = not self._pulse_on
            self.status_dot.config(
                fg=self._status_color if self._pulse_on else BG_PANEL
            )
        else:
            self.status_dot.config(fg=self._status_color)
        self.root.after(550, self._pulse_tick)

    def _log_insert(self, text: str, *tags: str) -> None:
        """Добавляет текст в ленту; прокручивает вниз, только если пользователь и так был внизу."""
        at_bottom = self.log.yview()[1] >= 0.97
        self.log.configure(state=tk.NORMAL)
        self.log.insert(tk.END, text, tags)
        self.log.configure(state=tk.DISABLED)
        if at_bottom:
            self.log.see(tk.END)

    def _log_header(self, prefix: str, tag: str) -> None:
        self._log_insert(prefix, tag)
        self._log_insert("   " + datetime.datetime.now().strftime("%H:%M"), "time")
        self._log_insert("\n")

    def append_log(self, prefix: str, text: str, tag: str = "") -> None:
        def _do() -> None:
            if prefix:
                self._log_header(prefix, tag)
            body_tag = tag if tag in ("err", "sys") else "body"
            self._log_insert(text + "\n\n", body_tag)

        self.root.after(0, _do)

    def set_status(self, text: str, color: str = None) -> None:
        color = color or CYAN

        def _do() -> None:
            clean = text.lstrip("● ").strip()
            self._status_color = color
            self._status_pulse = color == GOLD or "Запис" in clean
            self.status_dot.config(fg=color)
            self.status_lbl.config(text=clean, fg=color)

        self.root.after(0, _do)

    def _stop_audio(self) -> None:
        """Мгновенно останавливает речь и сбрасывает всю очередь озвучки."""
        with self._tts_lock:
            self._tts_gen += 1
            self._tts_pending = 0
        for q in (self._tts_text_q, self._tts_audio_q):
            try:
                while True:
                    q.get_nowait()
            except queue.Empty:
                pass
        out = self._out_stream
        if out is not None:
            try:
                out.abort()
            except Exception:
                pass
        if getattr(self, "_mp3_playing", False):
            ctypes.windll.winmm.mciSendStringW("close jvoice", None, 0, None)
        try:
            self.root.after(0, self._refresh_speaking_ui)
        except Exception:
            pass

    def _play_mp3_file(self, file_path):
        if sys.platform == "win32":
            mci = ctypes.windll.winmm.mciSendStringW
            self._mp3_playing = True
            try:
                if mci(
                    f'open "{file_path}" type mpegvideo alias jvoice', None, 0, None
                ):
                    raise RuntimeError("MP3 недоступен")
                mci("play jvoice wait", None, 0, None)
            finally:
                mci("close jvoice", None, 0, None)
                self._mp3_playing = False
            return

        if sys.platform == "darwin":
            subprocess.run(["afplay", str(file_path)], check=False)
        else:
            for player in (
                ["mpg123", "-q"],
                ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet"],
            ):
                if shutil.which(player[0]):
                    subprocess.run(player + [str(file_path)], check=False)
                    break

    def _play_audio_bytes(self, data):
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as f:
            p = Path(f.name)
            f.write(data)
        try:
            self._play_mp3_file(p)
        finally:
            p.unlink(missing_ok=True)

    def _fish_session(self):
        import requests  # type: ignore

        s = self._fish_sess
        if s is None:
            s = requests.Session()
            s.mount(
                "https://",
                requests.adapters.HTTPAdapter(pool_connections=2, pool_maxsize=4),
            )
            self._fish_sess = s
        return s

    def _fish_headers(self) -> dict:
        return {"Authorization": f"Bearer {self.fish_api_key}", "model": FISH_MODEL}

    def _fish_body(self, text: str, fmt: str) -> dict:
        body: dict = {
            "text": text,
            "format": fmt,
            "latency": "balanced",
            "chunk_length": 100,
        }
        if fmt == "pcm":
            body["sample_rate"] = FISH_SAMPLE_RATE
        if self.fish_voice_id:
            body["reference_id"] = self.fish_voice_id
        return body

    def _fish_post(self, body: dict, stream: bool):
        import requests  # type: ignore

        for attempt in (0, 1):
            try:
                return self._fish_session().post(
                    FISH_URL,
                    headers=self._fish_headers(),
                    json=body,
                    stream=stream,
                    timeout=(6, 25),
                )
            except (
                requests.exceptions.ConnectionError,
                requests.exceptions.ChunkedEncodingError,
            ):
                self._fish_sess = None  # соединение протухло — открываем новое
                if attempt:
                    raise

    def _synth_fish_audio(self, text: str) -> bytes | None:
        """Обычный (не потоковый) режим: целый mp3 одним куском."""
        resp = self._fish_post(self._fish_body(text, "mp3"), stream=False)
        if not resp.ok:
            raise RuntimeError(f"HTTP {resp.status_code}: ошибка сервиса")
        return resp.content

    def _synth_fish_stream(self, gen: int, text: str, state: dict) -> None:
        """Потоковый режим: PCM-чанки уходят в плеер по мере поступления из сети."""
        resp = self._fish_post(self._fish_body(text, "pcm"), stream=True)
        try:
            if not resp.ok:
                raise RuntimeError(f"HTTP {resp.status_code}: ошибка сервиса")
            leftover = b""
            for chunk in resp.iter_content(chunk_size=2048):
                if gen != self._tts_gen:
                    return
                if not chunk:
                    continue
                data = leftover + chunk
                cut = len(data) - (
                    len(data) % 2
                )  # 16-бит сэмплы должны быть чётной длины
                leftover = data[cut:]
                if cut:
                    state["bytes"] += cut
                    self._tts_audio_q.put((gen, "pcm", data[:cut]))
            if state["bytes"] == 0 and gen == self._tts_gen:
                raise RuntimeError("Fish Audio вернул пустой ответ")
        finally:
            resp.close()

    # ---- Конвейер озвучки: очередь фраз -> синтез -> воспроизведение ----
    def _ensure_tts_threads(self) -> None:
        with self._tts_lock:
            if self._tts_threads_started:
                return
            self._tts_threads_started = True
        threading.Thread(target=self._tts_synth_loop, daemon=True).start()
        threading.Thread(target=self._tts_play_loop, daemon=True).start()

    def _tts_enqueue(
        self, text: str, force: bool = False, gen: int | None = None
    ) -> None:
        """Ставит фразу в очередь озвучки. gen — «поколение» ответа: после остановки старые фразы отбрасываются."""
        if not force and not self.speech_enabled:
            return
        clean = re.sub(r"\s+", " ", re.sub(r"[*`#_~]+", "", text)).strip()[
            :TTS_MAX_CHARS
        ]
        if not clean:
            return
        self._ensure_tts_threads()
        with self._tts_lock:
            if gen is not None and gen != self._tts_gen:
                return
            cur = self._tts_gen
            self._tts_pending += 1
        self._tts_text_q.put((cur, clean, self.speech_voice))
        self.root.after(0, self._refresh_speaking_ui)

    def _tts_finish_one(self, gen: int) -> None:
        with self._tts_lock:
            if gen != self._tts_gen:
                return
            self._tts_pending = max(0, self._tts_pending - 1)
        self.root.after(0, self._refresh_speaking_ui)

    def _voice_error(self, label: str, msg: str) -> None:
        """Пишет ошибку голоса в чат, но не чаще раза в 20 секунд (без спама)."""
        now = time.time()
        if now - getattr(self, "_voice_err_ts", 0) > 20:
            self._voice_err_ts = now
            self.append_log(label, msg, "sys")

    def _tts_synth_loop(self) -> None:
        while True:
            gen, text, selected = self._tts_text_q.get()
            if gen != self._tts_gen:
                continue
            try:
                self._synth_sentence(gen, text, selected)
            except Exception as e:
                if gen == self._tts_gen:
                    self._voice_error("ГОЛОС", f"Ошибка: {e}")
            finally:
                self._tts_audio_q.put((gen, "end", None))

    def _synth_sentence(self, gen: int, text: str, selected: str) -> None:
        aq = self._tts_audio_q
        if selected in (net.TTS, net.ELEVEN):
            try:
                aq.put((gen, "mp3", net.speech(selected, self.cfg, self.vault, text)))
            except Exception as exc:
                self._voice_error(
                    "ОЗВУЧКА",
                    (
                        str(exc)
                        if isinstance(exc, desktop.StopTask)
                        else "Проверь API голоса."
                    )
                    + " Использую Windows.",
                )
                aq.put((gen, "sapi", text))
            return
        if selected == SYSTEM_VOICE:
            aq.put((gen, "sapi", text))
            return
        if selected.startswith("OpenAI:"):
            try:
                aq.put(
                    (
                        gen,
                        "mp3",
                        conversation.speak(self.oa_key, text, selected.split()[1]),
                    )
                )
            except Exception as exc:
                self._voice_error(
                    "Озвучка",
                    (
                        str(exc)
                        if isinstance(exc, desktop.StopTask)
                        else "Не удалось получить звук OpenAI."
                    )
                    + " Использую Windows.",
                )
                aq.put((gen, "sapi", text))
            return

        # 1. Fish Audio (если явно выбран в настройках)
        if selected.startswith("fish:") and not self.fish_api_key:
            self._voice_error(
                "ГОЛОС", "Нужен ключ Fish Audio. Использую системный голос."
            )
            aq.put((gen, "sapi", text))
            return
        if selected.startswith("fish:") and self.fish_api_key:
            state = {"bytes": 0}
            try:
                if self.fast_audio:
                    self._synth_fish_stream(gen, text, state)
                    return
                audio = self._synth_fish_audio(text)
                if audio:
                    aq.put((gen, "mp3", audio))
                    return
            except Exception as e:
                if gen != self._tts_gen:
                    return
                self._voice_error(
                    "ГОЛОС (Fish Audio)",
                    f"Ошибка: {e}. Переключаюсь на системный голос.",
                )
                if state["bytes"] == 0:
                    aq.put((gen, "sapi", text))
                return

        # 2. Нейросетевой голос Edge TTS (бесплатный, без ключей)
        try:
            import edge_tts  # type: ignore

            edge_voice = "ru-RU-DmitryNeural"
            if selected.startswith("edge:"):
                edge_voice = selected.split()[1]

            async def _synth() -> bytes:
                comm = edge_tts.Communicate(text, edge_voice, rate="+12%")
                chunks = []
                async for chunk in comm.stream():
                    if chunk["type"] == "audio":
                        chunks.append(chunk["data"])
                return b"".join(chunks)

            audio_bytes = asyncio.run(_synth())
            if audio_bytes:
                aq.put((gen, "mp3", audio_bytes))
                return
        except Exception as e:
            if gen == self._tts_gen:
                self._voice_error("ГОЛОС (Edge TTS)", f"Ошибка: {e}")

        # 3. Системный голос (pyttsx3) — проиграет плеер по порядку
        aq.put((gen, "sapi", text))

    def _open_out_stream(self):
        import sounddevice as sd

        try:
            s = sd.RawOutputStream(
                samplerate=FISH_SAMPLE_RATE, channels=1, dtype="int16", latency="low"
            )
        except Exception:
            s = sd.RawOutputStream(
                samplerate=FISH_SAMPLE_RATE, channels=1, dtype="int16"
            )
        s.start()
        self._out_stream = s
        return s

    def _speak_pyttsx3(self, text: str) -> None:
        try:
            import pyttsx3  # type: ignore

            engine = pyttsx3.init()
            for v in engine.getProperty("voices"):
                if any(
                    x in str((v.name, v.id, v.languages)).lower()
                    for x in ["russian", "ru-ru", "ru_ru", "irina", "pavel", "ruru"]
                ):
                    engine.setProperty("voice", v.id)
                    break
            engine.setProperty("rate", 185)
            engine.say(text)
            engine.runAndWait()
            engine.stop()
        except Exception:
            self._voice_error(
                "Windows",
                "Нет голосового пакета. Установи русский голос Windows или выбери сетевую озвучку.",
            )

    def _tts_play_loop(self) -> None:
        out = None
        prebuf = bytearray()
        primed = False
        prebuf_bytes = int(
            FISH_SAMPLE_RATE * 2 * 0.15
        )  # ~150 мс запаса, чтобы звук не «рвался»
        cur_gen = self._tts_gen

        def close_out(abort: bool) -> None:
            nonlocal out
            if out is not None:
                try:
                    out.abort() if abort else out.stop()
                except Exception:
                    pass
                try:
                    out.close()
                except Exception:
                    pass
                out = None
                self._out_stream = None

        while True:
            try:
                gen, kind, payload = self._tts_audio_q.get(timeout=60)
            except queue.Empty:
                close_out(abort=False)  # долгая тишина — освобождаем аудиоустройство
                continue
            if gen != self._tts_gen:
                continue
            if (
                gen != cur_gen
            ):  # была остановка речи: сбрасываем состояние и пересоздаём поток
                cur_gen = gen
                prebuf.clear()
                primed = False
                close_out(abort=True)
            try:
                if kind in ("mp3", "pcm", "sapi"):
                    self.playing = gen
                if kind == "warm":
                    if out is None:
                        out = self._open_out_stream()
                elif kind == "pcm":
                    if out is None:
                        out = self._open_out_stream()
                    if primed:
                        out.write(payload)
                    else:
                        prebuf += payload
                        if len(prebuf) >= prebuf_bytes:
                            out.write(bytes(prebuf))
                            prebuf.clear()
                            primed = True
                elif kind == "mp3":
                    self._play_audio_bytes(payload)
                elif kind == "sapi":
                    self._speak_pyttsx3(payload)
                elif kind == "end":
                    if prebuf and out is not None:
                        out.write(bytes(prebuf))
                    prebuf.clear()
                    primed = False
            except Exception as e:
                close_out(abort=True)
                prebuf.clear()
                primed = False
                if gen == self._tts_gen:
                    self._voice_error("ГОЛОС", f"Ошибка воспроизведения: {e}")
            finally:
                if kind == "end":
                    self.playing = None
                    self._tts_finish_one(gen)

    def _speak(self, text: str, force: bool = False) -> None:
        self._tts_enqueue(text, force)

    def end_live(self):
        self.live = False
        self.live_token += 1
        self.live_btn.config(text="Разговор · F4")
        self.gate = None

    def toggle_live(self):
        if self.live:
            return self.stop()
        if self.is_recording or self.busy or self.file:
            return self.root.bell()
        if self.provider != "Локально" and not self.keys:
            messagebox.showinfo(
                "Доступ", "Добавь ключ или выбери «Локально» в Ассистенте."
            )
            return self.settings()
        if (
            self.speech_voice == net.TTS
            and not net.binding(
                self.vault, "voice_api", self.cfg.get("voice_base", net.VOICE_URL)
            )
        ) or (
            self.speech_voice == net.ELEVEN
            and not (self.vault.get("eleven") and self.cfg.get("eleven_voice"))
        ):
            messagebox.showwarning(
                "Озвучка", "Заполни настройки API голоса или выбери Windows."
            )
            return self.settings()
        if self.speech_voice.startswith("OpenAI:") and not self.oa_key:
            messagebox.showinfo(
                "Озвучка", "Нужен ключ OpenAI. Или выбери голос Windows."
            )
            return self.settings()
        info = (
            "Речь: "
            + self.stt
            + "\nДиалог: "
            + self.provider
            + "\nОзвучка: "
            + self.speech_voice
            + ("\nИИ: " + self.cfg["chat_base"] if self.provider == net.CUSTOM else "")
            + (
                "\nTTS: " + self.cfg["voice_base"]
                if self.speech_voice == net.TTS
                else ""
            )
        )
        if not messagebox.askokcancel(
            "Начать голосовой чат?",
            info
            + "\n\nПосле паузы отправляю фразу и снова слушаю после ответа. Vosk и Windows работают на ПК. Остальные сервисы получают аудио или текст; API может быть платным. Синтетический голос.\n\nEsc или F4 — выйти. Автостоп через 60 с тишины, 15 мин или 30 реплик.",
            default="cancel",
            parent=self.root,
        ):
            return
        self.live_token += 1
        self.live = True
        self.deadline = time.monotonic() + 900
        self.turns = 0
        self.live_btn.config(text="Завершить · F4")
        self._start_recording()

    def resume_live(self, token):
        if token != self.live_token or not self.live:
            return
        if self.turns >= 30 or time.monotonic() >= self.deadline:
            self.end_live()
            self.ready()
            return
        if self._tts_pending or self.busy:
            self.set_status("Отвечаю · микрофон выключен", CYAN)
            self.root.after(150, self.resume_live, token)
        else:
            self.set_status("Включаю микрофон…", GOLD)
            self.root.after(550, self.restart_mic, token)

    def restart_mic(self, token):
        if (
            self.live
            and token == self.live_token
            and not self.busy
            and not self.is_recording
        ):
            self._start_recording()

    def toggle_recording(self):
        if self.live or self.busy:
            return
        if self.file:
            return messagebox.showwarning(
                "Голос", "Сначала отправь или убери вложение."
            )
        if self.is_recording:
            self._stop_and_send_recording()
        elif messagebox.askokcancel(
            "Голосовой ввод",
            f"Записать до 60 секунд? F2 — распознать ({self.stt}). Режим: {self.provider}. Esc — отменить.",
        ):
            self._start_recording()

    def _start_recording(self) -> None:
        try:
            self._stop_audio()  # не перебиваем пользователя и не пишем голос ассистента в микрофон
            self.audio_frames = []
            self.is_recording = True
            self.mic_btn.config(
                text="Авто" if self.live else "Отправить голос",
                bg=RED,
                activebackground=RED,
            )
            self.set_status(
                "Слушаю · " + self.stt if self.live else "● Запись с микрофона...", RED
            )

            def callback(indata, _frames, _time, _status) -> None:
                if self.is_recording:
                    gate = self.gate
                    if gate is not None:
                        gate.feed(bytes(indata))
                    elif not self.live:
                        self.audio_frames.append(bytes(indata))
                    self._mic_level = (
                        max(map(abs, array("h", bytes(indata))), default=0) / 12000
                    )

            import sounddevice as sd

            try:
                sd.check_input_settings(samplerate=16000, channels=1, dtype="int16")
                self.sample_rate = 16000
            except Exception:
                self.sample_rate = int(
                    sd.query_devices(kind="input")["default_samplerate"]
                )
            self.gate = (
                conversation.Detector(
                    self.sample_rate,
                    self.cfg.get("threshold", 370),
                    self.cfg.get("pause", 1200),
                )
                if self.live
                else None
            )
            self.stream = sd.RawInputStream(
                blocksize=int(self.sample_rate * 0.03),
                samplerate=self.sample_rate,
                channels=1,
                dtype="int16",
                callback=callback,
            )
            self.stream.start()
            self.timer = self.root.after(60000, self.record_limit)
            self._poll_mic_level()
        except Exception as e:
            self.end_live()
            self.is_recording = False
            self.mic_btn.config(
                text=MIC_IDLE_TEXT, bg=CYAN_DIM, activebackground=CYAN_DIM
            )
            self.ready()
            if self.stream is not None:
                try:
                    self.stream.close()
                except Exception:
                    pass
                self.stream = None
            self.append_log(
                "МИКРОФОН", "Проверь микрофон и разрешения Windows. " + str(e), "err"
            )

    def record_limit(self):
        if self.live:
            if self.gate and self.gate.started:
                return self.send_utterance()
            self.stop()
            self.append_log("", "Завершил разговор после минуты тишины.", "sys")
            return
        self.is_recording = False
        ok = messagebox.askyesno(
            "Лимит 60 секунд",
            f"Распознать запись ({self.stt})?",
            default="no",
            parent=self.root,
        )
        self._stop_and_send_recording(discard=not ok)

    def send_utterance(self):
        self.turns += 1
        self.audio_frames = list(self.gate.frames)
        self._stop_and_send_recording()
        self.gate = None

    def _poll_mic_level(self) -> None:
        c = self.level_canvas
        c.delete("all")
        if not self.is_recording:
            return
        if self.live and self.gate:
            if time.monotonic() >= self.deadline:
                return self.stop()
            if self.gate.done:
                return self.send_utterance()
            if self.gate.started:
                self.status_lbl.config(text="Слышу речь · жду паузу")
        level = min(1.0, self._mic_level)
        w = c.winfo_width()
        c.create_rectangle(
            0, 0, int(w * level), 4, fill=RED if level > 0.85 else CYAN, outline=""
        )
        self._mic_level *= 0.8  # плавный спад между блоками звука
        self.mic_job = self.root.after(50, self._poll_mic_level)

    def _stop_and_send_recording(self, discard=False) -> None:
        self.root.after_cancel(self.timer)
        if getattr(self, "mic_job", None):
            self.root.after_cancel(self.mic_job)
        self.level_canvas.delete("all")
        self.is_recording = False
        try:
            if self.stream is not None:
                self.stream.stop()
                self.stream.close()
                self.stream = None
        except Exception:
            pass

        self.mic_btn.config(text=MIC_IDLE_TEXT, bg=CYAN_DIM, activebackground=CYAN_DIM)

        if discard or not self.audio_frames:
            self.audio_frames = []
            self.ready()
            return

        audio = b"".join(self.audio_frames)
        self.audio_frames = []
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            wf.writeframes(audio)
        self.submit(
            types.Part.from_bytes(data=buf.getvalue(), mime_type="audio/wav"),
            "Голосовое сообщение",
        )


def main():
    root = tk.Tk()
    JarvisApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
