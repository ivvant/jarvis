"""ChatGPT через веб-интерфейс chatgpt.com во встроенном окне браузера.

Как это работает
* Используется Playwright с ПОСТОЯННЫМ профилем в %APPDATA%\\JARVIS\\chatgpt_profile.
  Пользователь один раз входит в свою учётную запись ChatGPT в окне, которое
  открывает JARVIS, — сессия сохраняется между запусками (как в обычном браузере).
* Для автоматизации используется управляемый Playwright браузер (отдельный
  профиль JARVIS), а не обычный браузер Windows по умолчанию.
* ``open_in_default_browser`` только открывает URL через обработчик ссылок Windows;
  это отдельное действие. Внешний браузер и профиль JARVIS не связаны, поэтому
  автоматизация не может читать/отправлять сообщения через ту внешнюю сессию.
* Пароли и cookies из других браузеров НЕ читаются. Вход для автоматизации
  выполняется вами в отдельном окне JARVIS.

Все обращения к Playwright идут из одного выделенного потока (требование sync API).
"""

from __future__ import annotations

import ctypes
import os
import queue
import sys
import threading
import time
import webbrowser
from pathlib import Path

DEFAULT_URL = "https://chatgpt.com"
PROMPT = "#prompt-textarea"
ASSISTANT = '[data-message-author-role="assistant"]'
STOP_BTN = '[data-testid="stop-button"]'
SEND_BTN = '[data-testid="send-button"]'
LOGIN_BTN = '[data-testid="login-button"], a[href*="auth/login"], button:has-text("Log in"), button:has-text("Войти")'
PROFILE_MENU = '[data-testid="profile-button"], [data-testid="accounts-profile-button"], nav [data-testid*="profile"]'


class ChatGPTError(Exception):
    pass


class NotLoggedIn(ChatGPTError):
    pass


def normalize_url(url: str) -> str:
    url = (url or "").strip() or DEFAULT_URL
    if not url.startswith(("https://", "http://")):
        url = "https://" + url
    return url.rstrip("/")


def playwright_available() -> bool:
    try:
        import playwright.sync_api  # noqa: F401

        return True
    except Exception:
        return False


def open_in_default_browser(url: str = DEFAULT_URL) -> bool:
    """Ask the OS URL association to open target; never reports launch as login."""
    target = normalize_url(url)
    if sys.platform == "win32":
        # Use ShellExecuteW explicitly. os.startfile returns None even when it
        # fails to launch, so callers cannot distinguish a no-op from success.
        shell = ctypes.windll.shell32.ShellExecuteW
        shell.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
                          ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int]
        shell.restype = ctypes.c_void_p
        result = shell(None, "open", target, None, None, 1)
        code = int(result or 0)
        if code <= 32:
            raise ChatGPTError(
                f"Windows не открыл ссылку (ShellExecuteW код {code}). "
                "Проверьте приложение по умолчанию для HTTP и HTTPS."
            )
        return True
    if not webbrowser.open(target, new=2, autoraise=True):
        raise ChatGPTError("Система не смогла запустить браузер по умолчанию для ссылки.")
    return True


class ChatGPTWeb:
    """Однопоточный исполнитель Playwright. Методы безопасно вызывать из любого потока."""

    def __init__(self, home: Path, url: str = DEFAULT_URL, browser: str = "auto", show: bool = False):
        self.home = Path(home)
        self.url = normalize_url(url)
        self.browser = browser
        self.show = show
        self.profile = self.home / "chatgpt_profile"
        self._jobs: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._pw = None
        self._ctx = None
        self._page = None
        self._headed_visible = None
        self.logged_in = None
        self.new_chat_pending = True

    # ------------------------------------------------------------ thread plumbing
    def _ensure_thread(self):
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._loop, name="chatgpt-web", daemon=True)
            self._thread.start()

    def _loop(self):
        while True:
            fn, args, done = self._jobs.get()
            if fn is None:
                self._close_impl()
                done.put((True, None))
                return
            try:
                done.put((True, fn(*args)))
            except BaseException as exc:  # noqa: BLE001
                done.put((False, exc))

    def _call(self, fn, *args, timeout: float = 600):
        self._ensure_thread()
        done: queue.Queue = queue.Queue()
        self._jobs.put((fn, args, done))
        try:
            ok, value = done.get(timeout=timeout)
        except queue.Empty:
            raise ChatGPTError("ChatGPT не ответил вовремя")
        if not ok:
            raise value
        return value

    # ------------------------------------------------------------ browser
    def _channels(self):
        # Prefer Playwright's isolated Chromium in auto mode: it avoids profile,
        # extension and version conflicts with everyday Chrome. If the user chose
        # a specific channel, try it first but still recover through other channels.
        order = ["chromium", "msedge", "chrome"]
        if self.browser in ("msedge", "chrome", "chromium"):
            return [self.browser] + [channel for channel in order if channel != self.browser]
        return order

    def _open(self, visible: bool):
        # A persistent context can outlive its page reference in our object. This
        # happens when the user closes the ChatGPT window, Chromium crashes, or
        # the browser is disconnected externally. Reusing that stale page causes
        # Playwright's "Target page, context or browser has been closed" error.
        if self._ctx is not None and self._headed_visible == visible:
            try:
                if self._page is not None and not self._page.is_closed():
                    # is_closed() is local state; checking pages also catches a
                    # disconnected/closed persistent context before reuse.
                    if self._page in self._ctx.pages:
                        return
            except Exception:
                pass
        self._close_impl()
        if not playwright_available():
            raise ChatGPTError("Не установлен Playwright: pip install playwright")
        from playwright.sync_api import sync_playwright

        self.profile.mkdir(parents=True, exist_ok=True)
        self._pw = sync_playwright().start()
        args = ["--disable-blink-features=AutomationControlled", "--no-first-run", "--no-default-browser-check"]
        if not visible:
            # Окно за пределами экрана: Cloudflare хуже относится к headless-режиму.
            args += ["--window-position=-32000,-32000", "--window-size=1100,900"]
        else:
            args += ["--window-size=1100,900"]
        errors = []
        for channel in self._channels():
            try:
                kw = dict(
                    user_data_dir=str(self.profile),
                    headless=False,
                    args=args + ["--disable-extensions", "--disable-background-networking"],
                    ignore_default_args=["--enable-automation"],
                    viewport=None,
                    locale="ru-RU",
                    timeout=15000,
                )
                if channel != "chromium":
                    kw["channel"] = channel
                self._ctx = self._pw.chromium.launch_persistent_context(**kw)
                break
            except Exception as exc:  # noqa: BLE001
                # Preserve the diagnostic tail: TargetClosedError alone is only a
                # symptom; browser logs often name the actual missing executable,
                # locked profile, missing display/runtime, or permission failure.
                lines = [line.strip() for line in str(exc).splitlines() if line.strip()]
                useful = [line for line in lines if any(token in line.lower() for token in
                          ("error", "failed", "missing", "lock", "denied", "browser logs", "looks like", "executable"))]
                details = " | ".join((useful or lines)[-4:])[:700]
                errors.append(f"{channel}: {details or type(exc).__name__}")
        if self._ctx is None:
            self._close_impl()
            raise ChatGPTError(
                "Не удалось запустить браузер для ChatGPT. Установите Edge/Chrome или выполните "
                "«python -m playwright install chromium». " + " | ".join(errors)
            )
        self._headed_visible = visible
        self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        self._page.set_default_timeout(30000)

    def _close_impl(self):
        for obj, meth in ((self._ctx, "close"), (self._pw, "stop")):
            if obj is not None:
                try:
                    getattr(obj, meth)()
                except Exception:
                    pass
        self._ctx = self._pw = self._page = None
        self._headed_visible = None

    def _goto(self, url=None):
        page = self._page
        page.goto(url or self.url, wait_until="domcontentloaded", timeout=25000)
        try:
            page.wait_for_selector(PROMPT + ", " + LOGIN_BTN, timeout=8000)
        except Exception:
            pass

    def _check_login(self) -> bool:
        page = self._page
        try:
            if page.locator(LOGIN_BTN).first.is_visible(timeout=1500):
                return False
        except Exception:
            pass
        try:
            if page.locator(PROFILE_MENU).first.count() or page.locator(PROMPT).first.is_visible(timeout=3000):
                # Аноним видит поле ввода, но и кнопку «Войти» — она проверена выше.
                return "auth" not in page.url
        except Exception:
            pass
        return False

    # ------------------------------------------------------------ public API
    def login(self, wait_seconds: int = 600, on_status=None) -> bool:
        """Открывает видимое окно ChatGPT для входа. Ждёт входа или закрытия окна."""

        def job():
            self._open(visible=True)
            self._goto()
            if on_status:
                on_status("Войдите в учётную запись ChatGPT в открывшемся окне…")
            end = time.monotonic() + wait_seconds
            while time.monotonic() < end:
                try:
                    if self._page.is_closed():
                        break
                    if self._check_login():
                        self.logged_in = True
                        if on_status:
                            on_status("Вход в ChatGPT выполнен. Сессия сохранена.")
                        time.sleep(1.5)
                        break
                except Exception:
                    break
                time.sleep(1.0)
            ok = bool(self.logged_in)
            if not self.show:
                self._close_impl()  # дальше работаем в скрытом окне
            return ok

        return self._call(job, timeout=wait_seconds + 120)

    def status(self, visible: bool | None = None) -> bool:
        """Check the JARVIS profile; visible=True opens it for the user to inspect/login."""
        def job():
            self._open(visible=self.show if visible is None else visible)
            self._goto()
            self.logged_in = self._check_login()
            return self.logged_in

        # Browser launch + navigation has an explicit upper bound; return promptly
        # instead of leaving the settings UI waiting indefinitely.
        return self._call(job, timeout=50)

    def new_chat(self):
        self.new_chat_pending = True

    def ask(self, text: str, on_delta=None, cancel: threading.Event | None = None, timeout: float = 240) -> str:
        """Отправляет сообщение и возвращает полный ответ. on_delta(str) — потоковые фрагменты."""

        def job():
            self._open(visible=self.show)
            page = self._page
            if self.new_chat_pending or not page.url.startswith(self.url):
                self._goto()
                self.new_chat_pending = False
            if not self._check_login():
                self.logged_in = False
                raise NotLoggedIn("Нужно войти в ChatGPT: Настройки → ChatGPT → «Войти в ChatGPT».")
            self.logged_in = True
            before = page.locator(ASSISTANT).count()
            box = page.locator(PROMPT).first
            box.click()
            page.keyboard.insert_text(text)
            time.sleep(0.2)
            try:
                page.locator(SEND_BTN).first.click(timeout=5000)
            except Exception:
                page.keyboard.press("Enter")
            # ждём появления нового ответа
            end = time.monotonic() + timeout
            while page.locator(ASSISTANT).count() <= before:
                if cancel is not None and cancel.is_set():
                    self._stop_generation()
                    return ""
                if time.monotonic() > end:
                    raise ChatGPTError("ChatGPT не начал отвечать. Проверьте окно и лимиты аккаунта.")
                time.sleep(0.25)
            last = page.locator(ASSISTANT).last
            sent = ""
            stable_since = time.monotonic()
            while True:
                if cancel is not None and cancel.is_set():
                    self._stop_generation()
                    break
                try:
                    current = last.inner_text(timeout=5000).strip()
                except Exception:
                    current = sent
                if current != sent and current.startswith(sent):
                    if on_delta:
                        on_delta(current[len(sent):])
                    sent = current
                    stable_since = time.monotonic()
                elif current != sent:  # текст перестроился (markdown) — отдаём разницу целиком
                    sent = current
                    stable_since = time.monotonic()
                generating = False
                try:
                    generating = page.locator(STOP_BTN).first.is_visible(timeout=300)
                except Exception:
                    pass
                if not generating and sent and time.monotonic() - stable_since > 1.2:
                    break
                if time.monotonic() > end:
                    break
                time.sleep(0.3)
            return sent

        return self._call(job, timeout=timeout + 90)

    def _stop_generation(self):
        try:
            self._page.locator(STOP_BTN).first.click(timeout=1000)
        except Exception:
            pass

    def close(self):
        if self._thread is not None and self._thread.is_alive():
            done: queue.Queue = queue.Queue()
            self._jobs.put((None, (), done))
            try:
                done.get(timeout=10)
            except queue.Empty:
                pass


_instance: ChatGPTWeb | None = None
_lock = threading.Lock()


def get(home: Path, cfg: dict) -> ChatGPTWeb:
    """Общий экземпляр с актуальными настройками."""
    global _instance
    with _lock:
        url = normalize_url(cfg.get("chatgpt_url", DEFAULT_URL))
        browser = cfg.get("chatgpt_browser", "auto")
        show = bool(cfg.get("chatgpt_show_window", False))
        if _instance is None or (_instance.url, _instance.browser, _instance.show) != (url, browser, show):
            if _instance is not None:
                _instance.close()
            _instance = ChatGPTWeb(home, url, browser, show)
        return _instance


def shutdown():
    global _instance
    with _lock:
        if _instance is not None:
            _instance.close()
            _instance = None
