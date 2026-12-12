"""Procedural orbital voice indicator with electric arcs. Tk only; reused canvas shapes.

Анимация «тока»: орбитальные траектории + вспышки электрических разрядов
(ломаные молнии между точками на сфере), которые чаще и ярче при речи,
прослушивании и обработке. Отключается в Настройки → Вид.
"""

import math, random, time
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
        # Электрические разряды: каждая молния — основная линия + тонкое свечение.
        self.arcs = [
            (
                self.create_line(0, 0, 0, 0, width=4, capstyle="round", joinstyle="round", state="hidden"),
                self.create_line(0, 0, 0, 0, width=1.6, capstyle="round", joinstyle="round", state="hidden"),
            )
            for _ in range(5)
        ]
        self.arc_life = [0] * len(self.arcs)
        self.rng = random.Random()
        self.title = self.create_text(0, 0, font=(font, 9, "bold"))
        self.label_text = {}
        self.app.root.after(100, self.draw)

    def set_colors(self, colors):
        self.bg, self.accent, self.lilac, self.warm, self.muted = colors
        self.configure(bg=self.bg)

    def _bolt(self, x, y, r, energy):
        """Ломаная молния между двумя точками на окружности (или от ядра к краю)."""
        rng = self.rng
        a1 = rng.uniform(0, math.tau)
        if rng.random() < 0.45:
            x1, y1 = x + r * 0.18 * cos(a1), y + r * 0.18 * sin(a1)
            a2 = a1 + rng.uniform(-0.6, 0.6)
            x2, y2 = x + r * (1.05 + 0.2 * energy) * cos(a2), y + r * (1.05 + 0.2 * energy) * sin(a2)
        else:
            a2 = a1 + rng.uniform(0.6, 1.9)
            rr = r * rng.uniform(0.85, 1.12)
            x1, y1 = x + rr * cos(a1), y + rr * sin(a1)
            x2, y2 = x + rr * cos(a2), y + rr * sin(a2)
        steps = rng.randint(6, 10)
        pts = []
        jitter = r * (0.05 + 0.09 * energy)
        for i in range(steps + 1):
            t = i / steps
            px = x1 + (x2 - x1) * t
            py = y1 + (y2 - y1) * t
            if 0 < i < steps:
                px += rng.uniform(-jitter, jitter)
                py += rng.uniform(-jitter, jitter)
            pts.extend((px, py))
        return pts

    def _electric(self, x, y, r, bright, energy, enabled):
        for i, (glow, core) in enumerate(self.arcs):
            if not enabled:
                self.itemconfig(glow, state="hidden")
                self.itemconfig(core, state="hidden")
                continue
            if self.arc_life[i] <= 0:
                chance = 0.03 + 0.32 * energy
                if self.rng.random() < chance:
                    pts = self._bolt(x, y, r, energy)
                    self.coords(glow, *pts)
                    self.coords(core, *pts)
                    self.arc_life[i] = self.rng.randint(2, 4)
                else:
                    self.itemconfig(glow, state="hidden")
                    self.itemconfig(core, state="hidden")
                    continue
            self.arc_life[i] -= 1
            fade = 0.35 + 0.65 * (self.arc_life[i] / 4)
            self.itemconfig(glow, state="normal", fill=mix(self.bg, bright, round(0.35 * fade, 2)), width=max(2, r * 0.05))
            self.itemconfig(core, state="normal", fill=mix(bright, "#ffffff", round(0.55 * fade, 2)), width=max(1, r * 0.016))

    def draw(self):
        a = self.app
        t = time.monotonic()
        muted = not a.cfg.get("animate", True)
        speed = float(a.cfg.get("orb_speed", 1.0) or 1.0)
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
        else:
            t *= speed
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
        energy = (
            0.95 if mode == "ГОВОРЮ" else
            min(1.0, 0.35 + a._mic_level * 1.5) if a.is_recording else
            0.6 if a.busy or a._tts_pending else
            0.25 if a.live else 0.08
        )
        self._electric(x, y, r, bright, energy, a.cfg.get("electric", True) and not muted)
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
