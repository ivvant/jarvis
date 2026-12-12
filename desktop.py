"""Local capabilities. No shell, free-form keystrokes or model-specified executables."""

import ctypes as ct
import fnmatch
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import subprocess
import uuid
import webbrowser
from urllib.parse import quote_plus, urlsplit

KNOWN = {
    "Desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "Documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "Downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "Pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "Music": "4BD8D571-6D19-48D3-BE97-422220080E43",
    "Videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
}
APPS = {
    "calc": "Калькулятор",
    "notepad": "Блокнот",
    "mspaint": "Paint",
    "taskmgr": "Диспетчер задач",
    "charmap": "Таблица символов",
    "snippingtool": "Ножницы",
}
MEDIA = {
    "louder": (175, "Громче"),
    "quieter": (174, "Тише"),
    "mute": (173, "Переключить звук"),
    "next": (176, "Следующий трек"),
    "previous": (177, "Предыдущий трек"),
    "play_pause": (179, "Воспроизведение / пауза"),
}
ALIASES = {
    "калькулятор": "calc",
    "блокнот": "notepad",
    "пейнт": "mspaint",
    "paint": "mspaint",
    "ножницы": "snippingtool",
    "диспетчер задач": "taskmgr",
    "загрузки": "Downloads",
    "документы": "Documents",
    "рабочий стол": "Desktop",
    "заметки": "Notes",
    "изображения": "Pictures",
    "ютуб": "https://www.youtube.com/",
    "youtube": "https://www.youtube.com/",
    "гугл": "https://www.google.com/",
    "браузер": "browser",
    "браузер по умолчанию": "browser",
    "интернет": "browser",
    "проводник": "explorer",
    "мой компьютер": "explorer",
    "этот компьютер": "explorer",
    "параметры": "settings",
    "настройки виндовс": "settings",
    "параметры виндовс": "settings",
    "видео": "Videos",
    "музыку": "Music",
    "фотографии": "Pictures",
    "хром": "chrome",
    "google chrome": "chrome",
    "гугл хром": "chrome",
    "эдж": "edge",
    "майкрософт эдж": "edge",
    "фаерфокс": "firefox",
    "яндекс": "https://ya.ru/",
    "яндекс браузер": "yandex",
    "телеграм": "telegram",
    "телеграмм": "telegram",
    "стим": "steam",
    "ворд": "word",
    "эксель": "excel",
    "ютюб": "https://www.youtube.com/",
    "ю туб": "https://www.youtube.com/",
    "блок нот": "notepad",
    "калькулятора": "calc",
    "почту": "https://mail.google.com/",
}
EXTS = set(
    ".txt .md .pdf .png .jpeg .jpg .webp .mp3 .mp4 .wav .ogg .m4a .docx .xlsx .pptx .csv .flac .mov .mkv".split()
)


class StopTask(Exception):
    pass


class Invalid(ValueError):
    pass


def known_folder(name, home):
    if name == "Notes":
        return home / "Notes"
    if name not in KNOWN:
        raise Invalid("Неизвестная папка.")
    if os.name == "nt":
        guid = ct.create_string_buffer(uuid.UUID(KNOWN[name]).bytes_le)
        ptr = ct.c_wchar_p()
        if (
            ct.windll.shell32.SHGetKnownFolderPath(
                ct.byref(guid), 0, None, ct.byref(ptr)
            )
            == 0
        ):
            try:
                return Path(ptr.value)
            finally:
                ct.windll.ole32.CoTaskMemFree(ptr)
    return Path.home() / name


def valid_name(name):
    return bool(
        0 < len(name) <= 150
        and name == name.strip()
        and not name.startswith((".", "$"))
        and not name.endswith(".")
        and not PureWindowsPath(name).is_reserved()
        and not re.search(r'[<>:"/\\|?*]', name)
        and name.isprintable()
        and name.casefold()
        not in (
            "appdata",
            "__pycache__",
            "node_modules",
            "jarvis_config.json",
            "settings.json",
        )
    )


def link(p):
    try:
        s = p.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(s.st_mode) or bool(
        getattr(s, "st_file_attributes", 0) & (0x400 | 2 | 4)
    )


def safe_path(raw, home):
    names = raw.replace("\\", "/").split("/")
    if len(names) > 12 or not all(map(valid_name, names)):
        raise Invalid("Недопустимое имя или путь.")
    root = known_folder(names[0], home)
    if (
        str(root).startswith("\\\\")
        or root.is_symlink()
        or (os.name == "nt" and ct.windll.kernel32.GetDriveTypeW(str(root.anchor)) != 3)
    ):
        raise Invalid("Нужна локальная папка.")
    if names[0] == "Notes" and (link(root) or link(home)):
        raise Invalid("Нужна обычная папка.")
    base = root.resolve()
    p = base
    for name in names[1:]:
        p = p / name
        if link(p) or not p.resolve().is_relative_to(base):
            raise Invalid("Ссылки и скрытые файлы исключены.")
    return p


def custom_apps(cfg):
    items = cfg.get("apps", {})
    return (
        {
            k: v
            for k, v in items.items()
            if re.fullmatch(r"[\w -]{1,35}", k) and isinstance(v, str)
        }
        if isinstance(items, dict)
        else {}
    )


SPECIAL = {
    "browser": "Браузер по умолчанию",
    "explorer": "Проводник",
    "settings": "Параметры Windows",
}
BUILTINS = {
    "chrome": ("Google/Chrome/Application/chrome.exe",),
    "edge": ("Microsoft/Edge/Application/msedge.exe",),
    "firefox": ("Mozilla Firefox/firefox.exe",),
    "yandex": ("Yandex/YandexBrowser/Application/browser.exe",),
    "telegram": ("Telegram Desktop/Telegram.exe",),
    "steam": ("Steam/steam.exe",),
    "word": ("Microsoft Office/root/Office16/WINWORD.EXE",),
    "excel": ("Microsoft Office/root/Office16/EXCEL.EXE",),
}


def find_program(name):
    for base in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA", "APPDATA"):
        if not os.environ.get(base):
            continue
        for suffix in BUILTINS[name]:
            candidate = Path(os.environ[base]) / suffix
            if candidate.is_file():
                return candidate
    raise Invalid(
        "Не нашёл программу в стандартной папке. Добавь её через Настройки → Программы."
    )


def launch_browser():
    # Ask Windows which installed browser is registered for HTTPS; no search request.
    try:
        buf = ct.create_unicode_buffer(32768)
        n = ct.c_ulong(len(buf))
        if (
            ct.windll.shlwapi.AssocQueryStringW(
                0x1000, 2, "https", "open", buf, ct.byref(n)
            )
            == 0
        ):
            app = Path(buf.value)
            if (
                app.is_absolute()
                and app.name.lower()
                in (
                    "chrome.exe",
                    "msedge.exe",
                    "firefox.exe",
                    "browser.exe",
                    "brave.exe",
                    "opera.exe",
                    "vivaldi.exe",
                    "waterfox.exe",
                    "librewolf.exe",
                )
                and app.is_file()
            ):
                subprocess.Popen(
                    [str(app), "about:blank"], cwd=str(app.parent), env=clean_env()
                )
                return
    except OSError:
        pass
    os.startfile(str(Path(__file__).resolve().with_name("start.html")))


def clean_env():
    return {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        not in (
            "OPENAI_API_KEY",
            "GOOGLE_API_KEY",
            "GEMINI_API_KEY",
            "FISH_API_KEY",
            "ANTHROPIC_API_KEY",
        )
    }


_APP_INDEX = {"home": None, "items": None}


def app_index(home=None, force=False):
    """Кэшированный индекс установленных приложений (только Windows)."""
    import app_control

    if home is None:
        home = Path(os.environ.get("APPDATA") or Path.home() / ".config") / "JARVIS"
    if force or _APP_INDEX["items"] is None or _APP_INDEX["home"] != str(home):
        try:
            _APP_INDEX["items"] = app_control.build_index(Path(home), force)
        except Exception:
            _APP_INDEX["items"] = []
        _APP_INDEX["home"] = str(home)
    return _APP_INDEX["items"]


def app_plan(s, cfg):
    """Команды управления приложениями: закрыть, переключиться, свернуть, громкость, запуск."""
    m = re.fullmatch(
        r"(?:поставь |сделай |установи )?громкость (?:на )?(\d{1,3})(?: ?%| процент(?:ов|а)?)?", s
    )
    if m and 0 <= int(m[1]) <= 100:
        return [("set_volume", {"percent": int(m[1])})]
    m = re.fullmatch(
        r"(?:принудительно закрой|заверши процесс|убей процесс|убей|сними задачу) (.{2,60})", s
    )
    if m:
        return [("close_app", {"name": m[1], "mode": "процесс"})]
    m = re.fullmatch(r"(?:закрой|закрыть|выйди из) (?:приложение |программу |окно )?(.{2,60})", s)
    if m:
        return [("close_app", {"name": m[1], "mode": "окно"})]
    m = re.fullmatch(
        r"(?:переключись|переключи|перейди|вернись) (?:на|в|во) (?:окно |приложение )?(.{2,60})|покажи окно (.{2,60})",
        s,
    )
    if m:
        return [("switch_to_app", {"name": m[1] or m[2]})]
    m = re.fullmatch(r"(сверни|разверни|восстанови) (?:окно |приложение )?(.{2,60})", s)
    if m:
        op = {"сверни": "minimize", "разверни": "maximize", "восстанови": "restore"}[m[1]]
        return [("window_control", {"name": m[2], "action": op})]
    return []


def local_plan(text, cfg):
    """Exact local intents only. Never run a partially parsed command."""
    if not isinstance(text, str) or not cfg.get("tools", True):
        return []
    s = re.sub(r"^(?:джарвис|jarvis)[ ,:]+", "", text.strip().lower()).rstrip(".!? ")
    import actions

    parsed = actions.parse(text, s)
    if parsed:
        return parsed
    parsed = app_plan(re.sub(r"^(?:пожалуйста[, ]+|можешь )", "", s).strip(), cfg)
    if parsed:
        return parsed
    if s in (
        "состояние компьютера",
        "озвучь состояние компьютера",
        "озвучь состояние пк",
        "покажи состояние пк",
        "как дела у компьютера",
        "загрузка процессора",
        "состояние пк",
        "статус пк",
        "загрузка пк",
        "сколько места на диске",
        "сколько времени",
        "который час",
    ):
        return [("get_system_info", {})]
    m = re.fullmatch(r"(?:создай )?заметк[ау] (.+?):\s*(.+)", text.strip(), re.S | re.I)
    if m:
        return [
            (
                "write_file",
                {
                    "path": "Notes/" + m[1].strip().removesuffix(".txt") + ".txt",
                    "content": m[2],
                },
            )
        ]
    s = re.sub(r"^(?:пожалуйста[, ]+|можешь )", "", s).strip()
    s = re.sub(r"[, ]+пожалуйста$", "", s).strip()
    query = re.fullmatch(
        r"(?:найди|поищи) (?:в гугле |в интернете |на ютубе |на ютюбе )?(.+)", s
    )
    if query and s.startswith(
        (
            "найди в гугле ",
            "поищи в гугле ",
            "найди в интернете ",
            "поищи в интернете ",
            "найди на ютубе ",
            "найди на ютюбе ",
        )
    ):
        return [
            (
                "web_search",
                {"query": query[1], "site": "youtube" if "на ют" in s else "google"},
            )
        ]
    if re.fullmatch(
        r"(?:открой (?:сайт )?)?(?:https://)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,24}/?",
        s,
    ):
        return [
            (
                "open_url_or_app",
                {"target": "https://" + s.split()[-1].removeprefix("https://")},
            )
        ]
    if re.fullmatch(
        r"(?:(?:открой|запусти) (?:сайт )?)?https://[^\s]+", text.strip(), re.I
    ):
        return [("open_url_or_app", {"target": text.strip().split()[-1]})]
    steps = []
    lookup = {
        **{x: x for x in [*APPS, *BUILTINS, *SPECIAL]},
        **ALIASES,
        **{k.casefold(): k for k in custom_apps(cfg)},
    }
    for phrase in re.split(r"\s+и(?: затем)?\s+|,\s*", s):
        target = re.sub(
            r"^(?:открой|открыть|запусти|запустить|покажи|включи) (?:мне )?(?:папку |приложение |сайт )?",
            "",
            phrase,
        )
        if target in lookup:
            steps.append(("open_url_or_app", {"target": lookup[target]}))
        elif target != phrase and os.name == "nt" and installed_match(target):
            steps.append(("launch_app", {"name": target}))
        elif phrase in (
            "громче",
            "тише",
            "пауза",
            "следующий трек",
            "предыдущий трек",
            "переключи звук",
        ):
            steps.append(
                (
                    "media",
                    {
                        "action": {
                            "громче": "louder",
                            "тише": "quieter",
                            "пауза": "play_pause",
                            "следующий трек": "next",
                            "предыдущий трек": "previous",
                            "переключи звук": "mute",
                        }[phrase],
                        "steps": 1,
                    },
                )
            )
        else:
            return []
    return steps if len(steps) <= 8 else []


def installed_match(name, home=None, threshold=0.8):
    """Лучшее совпадение среди установленных приложений или None."""
    import app_control

    found = app_control.find(name, app_index(home), limit=1, threshold=threshold)
    return found[0][1] if found else None


class Tools:
    def __init__(self, home, cfg, confirm, cancel, report, info, local=False):
        (
            self.home,
            self.cfg,
            self.confirm,
            self.cancel,
            self.report,
            self.info,
            self.local,
        ) = (home, cfg, confirm, cancel, report, info, local)
        self.seen = set()
        self.registry = {
            fn.__name__: fn
            for fn in [
                self.get_system_info,
                self.open_url_or_app,
                self.web_search,
                self.media,
                self.search_files,
                self.make_folder,
                self.write_file,
                self.transfer,
                self.read_text,
                self.app_action,
                self.launch_app,
                self.switch_to_app,
                self.window_control,
                self.close_app,
                self.list_running_apps,
                self.set_volume,
            ]
        }

    def path(self, raw):
        return safe_path(raw, self.home)

    def check(self):
        if self.cancel.is_set():
            raise StopTask("Остановлено.")

    def ask(self, question):
        self.check()
        self.label = question.split("\n")[0]
        if not self.local:
            question = (
                "Сервис: "
                + self.cfg.get("provider", "Gemini")
                + " · результат шага получит ИИ.\n\n"
                + question
            )
        if not self.confirm(question):
            raise StopTask("Действие отклонено. Остальные шаги отменены.")
        self.check()

    def run(self, name, args):
        self.check()
        key = json.dumps([name, args], sort_keys=True, ensure_ascii=False)
        if key in self.seen:
            raise StopTask("Повтор шага остановлен.")
        if len(self.seen) >= 8:
            raise StopTask("Лимит: 8 действий. Уточни продолжение.")
        self.seen.add(key)
        self.label = "Проверка параметров"
        try:
            if (
                name not in self.registry
                or not isinstance(args, dict)
                or not all(
                    type(v) is str
                    or ((name, k) in (("media", "steps"), ("set_volume", "percent")) and type(v) is int)
                    for k, v in args.items()
                )
            ):
                raise Invalid("Неизвестная команда или формат.")
            result = self.registry[name](**args)
        except StopTask:
            raise
        except Exception as e:
            msg = (
                str(e)
                if isinstance(e, Invalid)
                else (
                    "Файл или папка уже существует."
                    if isinstance(e, FileExistsError)
                    else "Проверь путь, права, формат и доступность программы."
                )
            )
            self.report("Шаг не выполнен: " + msg)
            raise StopTask(msg) from e
        self.report(f'✓ {len(self.seen)}  ·  {result["result"]}')
        return result

    def get_system_info(self) -> dict:
        """Время, ОС, загрузка процессора, RAM и свободное место."""
        if not self.local:
            self.ask(
                "Передать выбранному ИИ время, ОС, загрузку CPU, RAM и место на диске?"
            )
        return {"result": "Состояние ПК получено", "data": self.info()}

    def open_url_or_app(self, target: str) -> dict:
        """Запусти разрешённую программу по точному имени, открой папку по относительному пути или HTTPS-сайт. Не передавай аргументы."""
        if not target or len(target) > 1000 or not target.isprintable():
            raise Invalid("Недопустимая цель.")
        apps = custom_apps(self.cfg)
        if target in SPECIAL and target not in apps:
            self.ask("Открыть: " + SPECIAL[target] + "?")
            if target == "browser":
                launch_browser()
            elif target == "settings":
                os.startfile("ms-settings:")
            else:
                subprocess.Popen(
                    [str(Path(os.environ["SystemRoot"]) / "explorer.exe")],
                    env=clean_env(),
                )
            return {"result": "Запрошен запуск: " + SPECIAL[target]}
        if target in APPS or target in apps or target in BUILTINS:
            if os.name != "nt":
                raise Invalid("Нужна Windows.")
            path = (
                Path(os.environ["SystemRoot"]) / "System32" / (target + ".exe")
                if target in APPS
                else Path(apps[target]) if target in apps else find_program(target)
            )
            if (
                not path.is_absolute()
                or str(path).startswith("\\\\")
                or path.suffix.lower() != ".exe"
                or not path.is_file()
            ):
                raise Invalid("Программа не найдена. Проверь настройки.")
            title = APPS.get(target, target)
            self.ask("Запустить программу «" + title + "»?\n" + str(path))
            env = clean_env()
            subprocess.Popen([str(path)], cwd=str(path.parent), env=env)
            return {"result": "Запрошен запуск: " + title}
        if target.startswith("https://"):
            url = urlsplit(target)
            if (
                not url.hostname
                or not re.fullmatch(r"[a-zA-Z0-9.-]+(?::443)?", url.netloc)
                or any(c.isspace() or c in '\\"<>' for c in target)
            ):
                raise Invalid("Нужна обычная HTTPS-ссылка без логина.")
            self.ask("Открыть в браузере?\n" + target)
            if not webbrowser.open(target):
                raise Invalid("Браузер не принял ссылку.")
            return {"result": "Ссылка передана браузеру: " + url.hostname}
        p = self.path(target)
        self.ask("Открыть папку в Проводнике?\n" + str(p))
        if target == "Notes":
            p.mkdir(parents=True, exist_ok=True)
        if not p.is_dir() or self.path(target) != p:
            raise Invalid("Папка не найдена.")
        os.startfile(str(p))
        return {"result": "Открытие папки: " + target}

    def web_search(self, query: str, site: str) -> dict:
        """Открыть результаты запроса query на сайте site: google или youtube. Не читает страницу."""
        prefix = {
            "google": "https://www.google.com/search?q=",
            "youtube": "https://www.youtube.com/results?search_query=",
        }[site]
        if not query.strip() or not query.isprintable() or len(query) > 130:
            raise Invalid("Уточни поисковый запрос.")
        self.ask(f"Открыть поиск {site}?\n{query}")
        if not webbrowser.open(prefix + quote_plus(query)):
            raise Invalid("Браузер не принял запрос.")
        return {"result": "Запрос передан браузеру: " + query}

    def media(self, action: str, steps: int) -> dict:
        """Windows: louder, quieter (steps 1–10), mute (переключатель), play_pause, next, previous (steps 1)."""
        code, title = MEDIA[action]
        if not 1 <= steps <= (10 if action in ("louder", "quieter") else 1):
            raise Invalid("Недопустимое число нажатий.")
        self.ask(f"Мультимедиа: {title} × {steps}?")
        for _ in range(steps):
            self.check()
            ct.windll.user32.keybd_event(code, 0, 0, 0)
            ct.windll.user32.keybd_event(code, 0, 2, 0)
        return {"result": f"Передана команда: {title} × {steps}"}

    def search_files(self, folder: str, pattern: str) -> dict:
        """Поиск по имени/маске (например *.pdf или *чек*) в folder и подпапках. До 40 относительных путей, без чтения."""
        base = self.path(folder)
        if not 0 < len(pattern) <= 100 or not pattern.isprintable():
            raise Invalid("Уточни маску поиска.")
        self.ask(
            f"Найти «{pattern}» и отправить выбранному ИИ до 40 путей и размеров?\n{base}"
        )
        if not base.is_dir():
            raise Invalid("Папка недоступна.")
        matches = []
        for i, (d, dirs, files) in enumerate(os.walk(base)):
            self.check()
            dirs[:] = [x for x in dirs if valid_name(x) and not link(Path(d) / x)]
            for name in files:
                if not valid_name(name) or not fnmatch.fnmatchcase(
                    name.casefold(), pattern.casefold()
                ):
                    continue
                p = Path(d) / name
                try:
                    if not link(p) and p.is_file():
                        matches.append(
                            {
                                "path": folder + "/" + p.relative_to(base).as_posix(),
                                "bytes": p.stat().st_size,
                            }
                        )
                except OSError:
                    continue
                if len(matches) >= 40:
                    break
            if len(matches) >= 40 or i >= 1499:
                return {
                    "result": f"Частичный поиск: {len(matches)}",
                    "files": matches,
                    "partial": True,
                }
        return {
            "result": f"Найдено файлов: {len(matches)}",
            "files": matches,
            "partial": False,
        }

    def make_folder(self, path: str) -> dict:
        """Создать одну новую папку в существующей, например Desktop/Проект."""
        p = self.path(path)
        if "/" not in path.replace("\\", "/"):
            raise Invalid("Нужно имя новой папки.")
        self.ask("Создать папку?\n" + str(p))
        if self.path(path) != p:
            raise Invalid("Путь изменился.")
        p.mkdir()
        return {"result": "Создана папка: " + path}

    def write_file(self, path: str, content: str) -> dict:
        """Создать новый UTF-8 файл .txt или .md, до 30000 символов, без замены. Для заметок Notes/Имя.txt."""
        p = self.path(path)
        if (
            p.suffix.lower() not in (".txt", ".md")
            or not 0 < len(content) <= 30000
            or "\0" in content
        ):
            raise Invalid("Нужен текст .txt или .md до 30 000 знаков.")
        self.ask("Создать текстовый файл?\n" + str(p) + "\n\n" + content)
        if self.path(path) != p:
            raise Invalid("Путь изменился.")
        if p.parent == self.path("Notes"):
            p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("x", encoding="utf-8") as f:
            f.write(content)
        return {"result": "Сохранено: " + path}

    def transfer(self, operation: str, source: str, destination: str) -> dict:
        """Скопировать (copy) или переместить/переименовать (move) один документ, фото, аудио, видео. Оба пути с именем и одинаковым расширением. Без замены."""
        a, b = self.path(source), self.path(destination)
        if (
            a.suffix.lower() not in EXTS
            or a.suffix.lower() != b.suffix.lower()
            or not a.is_file()
            or a.stat().st_size > 100 * 1024**2
            or b.exists()
        ):
            raise Invalid(
                "Нужен документ или медиaфайл до 100 МБ, свободное имя и то же расширение."
            )
        label = {"copy": "Копировать", "move": "Переместить (оригинал сменит путь)"}[
            operation
        ]
        self.ask(label + "?\nИз: " + str(a) + "\nВ: " + str(b))
        if self.path(source) != a or self.path(destination) != b:
            raise Invalid("Путь изменился.")
        if operation == "move":
            if os.name != "nt":
                raise Invalid("Перенос только в Windows.")
            os.rename(a, b)  # Windows refuses an existing destination
        else:
            with a.open("rb") as src, b.open("xb") as dest:
                shutil.copyfileobj(src, dest)
        return {
            "result": ("Копия: " if operation == "copy" else "Перенесено: ")
            + destination
        }

    def read_text(self, path: str) -> dict:
        """Прочитать начало выбранного TXT или MD, UTF-8, до 12000 знаков. Требуется подтверждение отправки в выбранный сервис."""
        p = self.path(path)
        if (
            p.suffix.lower() not in (".txt", ".md")
            or not p.is_file()
            or re.search(
                "password|secret|token|парол|ключ|credential|api.key", p.stem, re.I
            )
        ):
            raise Invalid("Выбери обычный TXT или MD без секретов.")
        self.ask("Прочитать локально для предпросмотра?\n" + str(p))
        if self.path(path) != p:
            raise Invalid("Путь изменился.")
        with p.open(encoding="utf-8-sig") as f:
            data = f.read(12001)
        self.ask(
            "Отправить этот фрагмент выбранному ИИ? Проверь, нет ли секретов.\n"
            + str(p)
            + "\n\n"
            + data[:12000]
        )
        return {
            "result": "Разрешено чтение: " + path,
            "data": data[:12000],
            "partial": len(data) > 12000,
        }

    def app_action(self, action: str, value: str) -> dict:
        """Действия в Windows. action: notepad (создать и открыть TXT), word (новый документ) — value текст. excel — новая таблица, value TSV с заголовками, без формул. select — выделить в Проводнике, value относительный путь файла. minimize, maximize, restore — value browser, explorer, notepad, word, excel, paint, telegram. back, forward, refresh — value browser, верхнее окно."""
        import actions

        return {"result": actions.execute(self, action, value)}

    # ------------------------------------------------------------ приложения
    def _app(self, name):
        import app_control

        if not name or len(name) > 80 or not name.isprintable():
            raise Invalid("Укажи название приложения.")
        if os.name != "nt":
            raise Invalid("Управление приложениями работает в Windows.")
        found = app_control.find(name, app_index(self.home), limit=3)
        return found[0][1] if found else None

    def launch_app(self, name: str) -> dict:
        """Запустить любое установленное приложение по названию (меню Пуск, ярлыки, реестр, Microsoft Store): например Telegram, Spotify, Visual Studio Code, Discord."""
        import app_control

        entry = self._app(name)
        if entry is None:
            app_index(self.home, force=True)
            entry = self._app(name)
        if entry is None:
            raise Invalid(f"Не нашёл приложение «{name}». Обнови список в Настройки → Программы.")
        self.ask(f"Запустить приложение «{entry.name}»?\n{entry.target}")
        app_control.launch(entry)
        return {"result": "Запущено: " + entry.name}

    def switch_to_app(self, name: str) -> dict:
        """Переключиться на окно уже запущенного приложения (вывести на передний план)."""
        import app_control

        wins = app_control.match_windows(name, self._app(name))
        if not wins:
            raise Invalid(f"Окно «{name}» не найдено. Скажи «открой {name}».")
        w = wins[0]
        self.ask(f"Переключиться на окно?\n{w.title}  ({w.exe})")
        app_control.focus(w)
        return {"result": "Переключено на: " + (w.exe or name)}

    def window_control(self, name: str, action: str) -> dict:
        """Свернуть (minimize), развернуть (maximize) или восстановить (restore) окно приложения по названию."""
        import app_control

        if action not in ("minimize", "maximize", "restore"):
            raise Invalid("Действие: minimize, maximize или restore.")
        wins = app_control.match_windows(name, self._app(name))
        if not wins:
            raise Invalid(f"Окно «{name}» не найдено.")
        w = wins[0]
        label = {"minimize": "Свернуть", "maximize": "Развернуть", "restore": "Восстановить"}[action]
        self.ask(f"{label} окно?\n{w.title}  ({w.exe})")
        app_control.show(w, action)
        return {"result": f"{label}: {w.exe or name}"}

    def close_app(self, name: str, mode: str) -> dict:
        """Закрыть приложение. mode: «окно» — корректно, как крестиком (можно сохранить данные); «процесс» — принудительно завершить процесс (несохранённые данные пропадут). Всегда требует подтверждения."""
        import app_control

        wins = app_control.match_windows(name, self._app(name))
        if not wins:
            raise Invalid(f"Не нашёл запущенное приложение «{name}».")
        exe = wins[0].exe
        if app_control.protected(exe) or exe in ("explorer.exe",) and mode != "окно":
            raise Invalid("Системные процессы закрывать нельзя.")
        same = [w for w in wins if w.exe == exe]
        titles = "\n".join("• " + w.title for w in same[:6])
        if mode == "процесс":
            pids = sorted({w.pid for w in same})
            self.ask(
                f"⚠ ПРИНУДИТЕЛЬНО завершить процесс {exe} (PID {', '.join(map(str, pids))})?\n"
                f"Несохранённые данные будут потеряны.\n{titles}"
            )
            for pid in pids:
                app_control.kill(pid)
            return {"result": "Процесс завершён: " + exe}
        self.ask(f"Закрыть приложение {exe}? Программа может спросить о сохранении.\n{titles}")
        for w in same:
            app_control.close_window(w)
        return {"result": "Отправлена команда закрытия: " + exe}

    def list_running_apps(self) -> dict:
        """Список открытых окон приложений (название программы и заголовок окна)."""
        import app_control

        if os.name != "nt":
            raise Invalid("Нужна Windows.")
        if not self.local:
            self.ask("Передать выбранному ИИ список заголовков открытых окон?")
        items = [{"app": w.exe, "title": w.title[:120]} for w in app_control.windows()[:40]]
        return {"result": f"Открытых окон: {len(items)}", "data": items}

    def set_volume(self, percent: int) -> dict:
        """Установить общую громкость Windows в процентах (0–100)."""
        import app_control

        if not 0 <= percent <= 100:
            raise Invalid("Громкость от 0 до 100.")
        if os.name != "nt":
            raise Invalid("Нужна Windows.")
        self.ask(f"Установить громкость {percent}%?")
        return {"result": app_control.set_volume(percent)}
