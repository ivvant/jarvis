"""Procedural orbital voice indicator. Tk only; reused canvas shapes."""

import math, time
from tkinter import Canvas
from functools import lru_cache

sin, cos, tau = math.sin, math.cos, math.tau


@lru_cache(maxsize=512)
def mix(a, b, amount):
    return "#" + "".join(
        f"{round(int(a[i:i+2],16)*(1-amount)+int(b[i:i+2],16)*amount):02x}"
        for i in (1, 3, 5)
    )


class Orb(Canvas):
    def __init__(self, app, colors, font):
        self.app = app
        self.bg, self.accent, self.lilac, self.warm, self.muted = colors
        super().__init__(
            app.root, height=188, highlightthickness=0, bg=self.bg, bd=0, cursor="hand2"
        )
        self.pack(fill="x", padx=8)
        self.bind("<Button-1>", lambda e: app.toggle_live())
        self.glow = [self.create_oval(0, 0, 1, 1, width=0) for _ in range(17)]
        self.traces = [
            self.create_line(
                0, 0, 1, 1, smooth=True, splinesteps=4, width=2 if i == 0 else 1
            )
            for i in range(11)
        ]
        self.bars = [
            self.create_line(0, 0, 1, 1, width=3, capstyle="round") for i in range(17)
        ]
        self.dots = [self.create_oval(0, 0, 1, 1, width=0) for _ in range(3)]
        self.title = self.create_text(0, 0, font=(font, 9, "bold"))
        self.app.root.after(100, self.draw)

    def draw(self):
        a = self.app
        t = time.monotonic()
        muted = not a.cfg.get("animate", True)
        mode = (
            "ГОВОРЮ"
            if getattr(a, "playing", None) == a._tts_gen
            else (
                "СЛУШАЮ"
                if a.is_recording
                else (
                    "ГОТОВЛЮ ГОЛОС"
                    if a._tts_pending
                    else (
                        "ДУМАЮ"
                        if a.busy
                        else "НАЧАТЬ РАЗГОВОР" if not a.live else "РАЗГОВОР"
                    )
                )
            )
        )
        if muted:
            t = 0
        bright = (
            self.lilac if mode == "ГОВОРЮ" else self.warm if a.busy else self.accent
        )
        amp = (
            0.58 + 0.22 * sin(t * 8) + 0.18 * sin(t * 14)
            if mode == "ГОВОРЮ"
            else (
                min(0.95, 0.13 + a._mic_level)
                if a.is_recording
                else 0.12 + 0.05 * sin(t * 2)
            )
        )
        if muted:
            amp = 0.22
        width = self.winfo_width()
        height = self.winfo_height()
        x = width / 2
        y = (height - 22) / 2
        r = y * (0.65 + 0.07 * amp)
        phase = t * (1.5 if a.busy else 0.65)
        for i, item in enumerate(self.glow):
            h = r * (1.4 - i * 0.071)
            self.coords(item, x - h, y - h, x + h, y + h)
            self.itemconfig(
                item,
                fill=mix(
                    self.bg,
                    bright,
                    round(0.018 * i if i < 9 else 0.16 - (i - 9) * 0.014, 3),
                ),
            )
        for i, item in enumerate(self.traces):
            points = []
            for n in range(41):
                ang = tau * n / 40
                radius = r * (
                    0.91
                    + 0.072 * cos(ang * 2 + phase + i * 0.39)
                    + (0.045 + 0.105 * amp) * sin(ang * 3 - phase * 2 + i * 0.52)
                    + 0.035 * sin(ang * 5 + phase + i * 0.71)
                )
                points.extend([x + radius * cos(ang), y + radius * sin(ang)])
            self.coords(item, *points)
            tone = mix(
                bright, self.lilac if bright != self.lilac else self.accent, i / 11
            )
            self.itemconfig(item, fill=mix(self.bg, tone, 1 - i * 0.056))
        for i, item in enumerate(self.bars):
            u = i - 8
            xx = x + u * r * 0.08
            h = r * (
                0.025
                + (0.1 + amp * 0.39)
                * (0.5 + 0.5 * sin(phase * 3 + u * 0.85 + t * 4))
                * (1 - abs(u) / 10)
            )
            self.coords(item, xx, y - h, xx, y + h)
            self.itemconfig(
                item, fill=mix(bright, self.accent, i / 17), width=max(1, r * 0.052)
            )
        for i, item in enumerate(self.dots):
            angle = phase + i * tau / 3
            xx = x + r * 1.23 * cos(angle)
            yy = y + r * 1.23 * sin(angle)
            self.coords(item, xx - 1.6, yy - 1.6, xx + 1.6, yy + 1.6)
            self.itemconfig(item, fill=bright)
        self.coords(self.title, x, height - 13)
        self.itemconfig(
            self.title,
            text=mode,
            fill=(
                bright
                if a.live or a.busy or a.is_recording or a._tts_pending
                else self.muted
            ),
        )
        self.app.root.after(
            (
                240
                if muted or not self.winfo_ismapped()
                else 45 if a.live or a.is_recording or a.busy or a._tts_pending else 92
            ),
            self.draw,
        )
