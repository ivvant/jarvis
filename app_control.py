"""Управление установленными приложениями Windows.

* Индекс приложений: ярлыки меню «Пуск» и рабочего стола (.lnk/.url), реестр
  App Paths, приложения Microsoft Store (Get-StartApps). Кэш в apps_index.json.
* Нечёткий поиск по названию, включая русские названия и транслитерацию
  («телеграм» → Telegram, «вскод» → Visual Studio Code).
* Запуск, переключение на окно, свернуть/развернуть/восстановить, корректное
  закрытие (WM_CLOSE) и принудительное завершение процесса (только с подтверждением),
  громкость системы в процентах.
"""

from __future__ import annotations

import ctypes as ct
import difflib
import json
import os
import re
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path

INDEX_TTL = 24 * 3600

# Русские названия популярных программ → английские ключевые слова.
RU_NAMES = {
    "телеграм": "telegram", "телеграмм": "telegram", "дискорд": "discord", "стим": "steam",
    "хром": "chrome", "гугл хром": "chrome", "эдж": "edge", "яндекс браузер": "yandex",
    "яндекс": "yandex", "фаерфокс": "firefox", "файрфокс": "firefox", "опера": "opera",
    "ворд": "word", "эксель": "excel", "поверпоинт": "powerpoint", "пауэрпоинт": "powerpoint",
    "аутлук": "outlook", "блокнот": "notepad", "калькулятор": "calculator", "пейнт": "paint",
    "спотифай": "spotify", "зум": "zoom", "скайп": "skype", "вотсап": "whatsapp", "ватсап": "whatsapp",
    "вайбер": "viber", "обс": "obs", "вскод": "visual studio code", "вс код": "visual studio code",
    "визуал студио код": "visual studio code", "визуал студия": "visual studio", "пайчарм": "pycharm",
    "фотошоп": "photoshop", "премьер": "premiere", "блендер": "blender", "вин рар": "winrar",
    "винрар": "winrar", "семизип": "7-zip", "торрент": "torrent", "уторрент": "utorrent",
    "эпик геймс": "epic games", "эпик": "epic games", "батл нет": "battle.net", "ориджин": "origin",
    "проводник": "explorer", "диспетчер задач": "task manager", "командная строка": "command prompt",
    "терминал": "terminal", "панель управления": "control panel", "параметры": "settings",
    "ножницы": "snipping tool", "камера": "camera", "почта": "mail", "календарь": "calendar",
    "фото": "photos", "кино": "movies", "медиаплеер": "media player", "плеер": "player",
    "вк": "vk", "вконтакте": "vk", "майнкрафт": "minecraft", "нотепад": "notepad++",
    "аним": "anime", "гит": "git", "докер": "docker", "постман": "postman", "слак": "slack",
    "тимс": "teams", "нотион": "notion", "обсидиан": "obsidian", "фигма": "figma",
}

TRANSLIT = str.maketrans({
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z",
    "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r",
    "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
})

# Процессы, которые нельзя закрывать даже по просьбе.
PROTECTED = {
    "system", "system idle process", "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe",
    "lsass.exe", "smss.exe", "svchost.exe", "dwm.exe", "fontdrvhost.exe", "registry",
    "memory compression", "secure system", "lsaiso.exe", "sihost.exe", "ctfmon.exe",
}
NOISE = re.compile(r"\b(uninstall|удалить|удаление|readme|help|справка|documentation|website|license|support|release notes)\b", re.I)


@dataclass
class AppEntry:
    name: str
    kind: str  # lnk | exe | uwp | url
    target: str
    exe: str = ""  # имя exe для поиска окон/процессов

    def to_dict(self):
        return asdict(self)


def norm(text: str) -> str:
    t = (text or "").lower().replace("ё", "е")
    t = re.sub(r"[\"'«»().,:;!?]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def variants(query: str) -> list[str]:
    """Варианты запроса: как есть, словарь русских названий, транслитерация."""
    q = norm(query)
    out = [q]
    if q in RU_NAMES:
        out.append(RU_NAMES[q])
    for ru, en in RU_NAMES.items():
        if ru in q.split() or (" " in ru and ru in q):
            out.append(q.replace(ru, en))
    out.append(q.translate(TRANSLIT))
    seen = []
    for v in out:
        if v and v not in seen:
            seen.append(v)
    return seen


def score(query: str, name: str) -> float:
    """0..1 — насколько name похоже на query (с учётом всех вариантов запроса)."""
    n = norm(name)
    best = 0.0
    for q in variants(query):
        if not q:
            continue
        if q == n:
            return 1.0
        words = n.split()
        if q in words or n.startswith(q + " "):
            best = max(best, 0.93)
        elif re.search(r"\b" + re.escape(q), n):
            best = max(best, 0.86)
        elif q in n:
            best = max(best, 0.75)
        best = max(best, difflib.SequenceMatcher(None, q, n).ratio() * 0.9)
        for w in words:
            best = max(best, difflib.SequenceMatcher(None, q, w).ratio() * 0.82)
    return best


# ---------------------------------------------------------------- index
def _start_menu_dirs() -> list[Path]:
    dirs = []
    for env, sub in (
        ("ProgramData", r"Microsoft\Windows\Start Menu\Programs"),
        ("APPDATA", r"Microsoft\Windows\Start Menu\Programs"),
        ("USERPROFILE", "Desktop"),
        ("PUBLIC", "Desktop"),
    ):
        base = os.environ.get(env)
        if base:
            p = Path(base) / sub
            if p.is_dir():
                dirs.append(p)
    try:
        import desktop

        dirs.append(desktop.known_folder("Desktop", Path.home()))
    except Exception:
        pass
    return dirs


def _shell():
    try:
        import win32com.client  # type: ignore

        return win32com.client.Dispatch("WScript.Shell")
    except Exception:
        return None


def _resolve_lnk(path: Path, shell=None) -> str:
    try:
        shell = shell or _shell()
        return shell.CreateShortCut(str(path)).Targetpath or "" if shell else ""
    except Exception:
        return ""


def _scan_shortcuts() -> list[AppEntry]:
    out = []
    shell = _shell()
    for base in _start_menu_dirs():
        for p in list(base.rglob("*.lnk")) + list(base.rglob("*.url")):
            name = p.stem
            if NOISE.search(name):
                continue
            target = _resolve_lnk(p, shell) if p.suffix.lower() == ".lnk" else ""
            exe = Path(target).name.lower() if target.lower().endswith(".exe") else ""
            out.append(AppEntry(name, "lnk" if p.suffix.lower() == ".lnk" else "url", str(p), exe))
    return out


def _scan_app_paths() -> list[AppEntry]:
    out = []
    try:
        import winreg
    except ImportError:
        return out
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            key = winreg.OpenKey(hive, r"Software\Microsoft\Windows\CurrentVersion\App Paths")
        except OSError:
            continue
        with key:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(key, i)
                except OSError:
                    break
                i += 1
                try:
                    with winreg.OpenKey(key, sub) as k:
                        path = winreg.QueryValue(k, None)
                except OSError:
                    continue
                path = os.path.expandvars((path or "").strip('"'))
                if path.lower().endswith(".exe") and Path(path).is_file():
                    out.append(AppEntry(Path(sub).stem, "exe", path, Path(path).name.lower()))
    return out


def _scan_uwp() -> list[AppEntry]:
    if os.name != "nt":
        return []
    try:
        p = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
            capture_output=True, timeout=25, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        data = json.loads(p.stdout.decode("utf-8", "ignore") or "[]")
    except Exception:
        return []
    if isinstance(data, dict):
        data = [data]
    out = []
    for item in data:
        name, appid = item.get("Name", ""), item.get("AppID", "")
        if name and appid and not NOISE.search(name):
            exe = Path(appid).name.lower() if appid.lower().endswith(".exe") else ""
            out.append(AppEntry(name, "uwp", appid, exe))
    return out


def build_index(home: Path, force: bool = False) -> list[AppEntry]:
    cache = Path(home) / "apps_index.json"
    if not force and cache.exists() and time.time() - cache.stat().st_mtime < INDEX_TTL:
        try:
            return [AppEntry(**x) for x in json.loads(cache.read_text("utf-8"))]
        except Exception:
            pass
    if os.name != "nt":
        return []
    entries = _scan_shortcuts() + _scan_app_paths() + _scan_uwp()
    uniq: dict[str, AppEntry] = {}
    priority = {"lnk": 0, "uwp": 1, "exe": 2, "url": 3}
    for e in entries:
        k = norm(e.name)
        if k not in uniq or priority[e.kind] < priority[uniq[k].kind]:
            uniq[k] = e
    result = sorted(uniq.values(), key=lambda e: norm(e.name))
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_suffix(".tmp")
        tmp.write_text(json.dumps([e.to_dict() for e in result], ensure_ascii=False), "utf-8")
        os.replace(tmp, cache)
    except OSError:
        pass
    return result


def find(query: str, entries: list[AppEntry], limit: int = 5, threshold: float = 0.62) -> list[tuple[float, AppEntry]]:
    scored = [(score(query, e.name), e) for e in entries]
    scored = [x for x in scored if x[0] >= threshold]
    scored.sort(key=lambda x: (-x[0], len(x[1].name)))
    return scored[:limit]


def launch(entry: AppEntry) -> None:
    if os.name != "nt":
        raise OSError("Запуск приложений поддерживается в Windows")
    if entry.kind in ("lnk", "url"):
        os.startfile(entry.target)  # type: ignore[attr-defined]
    elif entry.kind == "uwp":
        subprocess.Popen(
            [str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "explorer.exe"), "shell:AppsFolder\\" + entry.target]
        )
    else:
        subprocess.Popen([entry.target], cwd=str(Path(entry.target).parent))


# ---------------------------------------------------------------- windows
@dataclass
class Window:
    hwnd: int
    pid: int
    title: str
    exe: str


_USER32 = None


def user32():
    """user32 с корректными argtypes (HWND на x64 не обрезается до 32 бит)."""
    global _USER32
    if _USER32 is None:
        from ctypes import wintypes as wt

        u = ct.WinDLL("user32", use_last_error=True)
        H = wt.HWND
        for name, args, res in [
            ("IsWindowVisible", [H], wt.BOOL),
            ("IsIconic", [H], wt.BOOL),
            ("GetWindow", [H, wt.UINT], H),
            ("GetWindowTextLengthW", [H], ct.c_int),
            ("GetWindowTextW", [H, wt.LPWSTR, ct.c_int], ct.c_int),
            ("GetWindowThreadProcessId", [H, ct.POINTER(wt.DWORD)], wt.DWORD),
            ("ShowWindow", [H, ct.c_int], wt.BOOL),
            ("SetForegroundWindow", [H], wt.BOOL),
            ("BringWindowToTop", [H], wt.BOOL),
            ("PostMessageW", [H, wt.UINT, wt.WPARAM, wt.LPARAM], wt.BOOL),
            ("keybd_event", [wt.BYTE, wt.BYTE, wt.DWORD, ct.c_size_t], None),
        ]:
            f = getattr(u, name)
            f.argtypes, f.restype = args, res
        _USER32 = u
    return _USER32


def windows() -> list[Window]:
    """Видимые окна верхнего уровня с заголовком (порядок Z: сверху вниз)."""
    if os.name != "nt":
        return []
    import psutil
    from ctypes import wintypes as wt

    user32_ = user32()
    found: list[Window] = []
    proc_cache: dict[int, str] = {}
    EnumProc = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def cb(hwnd, _):
        if not user32_.IsWindowVisible(hwnd) or user32_.GetWindow(hwnd, 4):  # GW_OWNER
            return True
        n = user32_.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ct.create_unicode_buffer(n + 1)
        user32_.GetWindowTextW(hwnd, buf, n + 1)
        pid = wt.DWORD()
        user32_.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        if pid.value not in proc_cache:
            try:
                proc_cache[pid.value] = psutil.Process(pid.value).name().lower()
            except Exception:
                proc_cache[pid.value] = ""
        title = buf.value
        if title in ("Program Manager",) or proc_cache[pid.value] == "textinputhost.exe":
            return True
        found.append(Window(int(hwnd), pid.value, title, proc_cache[pid.value]))
        return True

    proc = EnumProc(cb)
    ct.windll.user32.EnumWindows(proc, 0)
    return found


def match_windows(query: str, entry: AppEntry | None = None) -> list[Window]:
    res = []
    exe = (entry.exe if entry else "") or ""
    for w in windows():
        s = max(score(query, Path(w.exe).stem), score(query, w.title) * 0.95)
        if exe and w.exe == exe:
            s = 1.0
        if s >= 0.7:
            res.append((s, w))
    res.sort(key=lambda x: -x[0])
    return [w for _, w in res]


def focus(w: Window) -> None:
    u = user32()
    if u.IsIconic(w.hwnd):
        u.ShowWindow(w.hwnd, 9)  # SW_RESTORE
    # Обход запрета SetForegroundWindow: короткое нажатие Alt
    u.keybd_event(0x12, 0, 0, 0)
    u.keybd_event(0x12, 0, 2, 0)
    u.SetForegroundWindow(w.hwnd)
    u.BringWindowToTop(w.hwnd)


def show(w: Window, op: str) -> None:
    user32().ShowWindow(w.hwnd, {"minimize": 6, "maximize": 3, "restore": 9}[op])


def close_window(w: Window) -> None:
    user32().PostMessageW(w.hwnd, 0x0010, 0, 0)  # WM_CLOSE


def kill(pid: int) -> str:
    import psutil

    p = psutil.Process(pid)
    name = p.name()
    if name.lower() in PROTECTED or pid == os.getpid():
        raise PermissionError("Системный процесс закрывать нельзя: " + name)
    p.terminate()
    try:
        p.wait(3)
    except psutil.TimeoutExpired:
        p.kill()
    return name


def protected(exe: str) -> bool:
    return exe.lower() in PROTECTED


# ---------------------------------------------------------------- volume
def set_volume(percent: int) -> str:
    percent = max(0, min(100, int(percent)))
    try:
        from pycaw.pycaw import AudioUtilities  # type: ignore

        dev = AudioUtilities.GetSpeakers()
        vol = dev.EndpointVolume if hasattr(dev, "EndpointVolume") else None
        if vol is None:
            from comtypes import CLSCTX_ALL  # type: ignore
            from pycaw.pycaw import IAudioEndpointVolume  # type: ignore

            iface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            vol = iface.QueryInterface(IAudioEndpointVolume)
        vol.SetMute(0, None)
        vol.SetMasterVolumeLevelScalar(percent / 100.0, None)
        return f"Громкость {percent}%"
    except Exception:
        pass
    # Запасной вариант: клавиши громкости (шаг 2%)
    u = user32()
    for _ in range(50):
        u.keybd_event(0xAE, 0, 0, 0)
        u.keybd_event(0xAE, 0, 2, 0)
    for _ in range(round(percent / 2)):
        u.keybd_event(0xAF, 0, 0, 0)
        u.keybd_event(0xAF, 0, 2, 0)
    return f"Громкость примерно {percent}%"
