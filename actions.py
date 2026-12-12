"""Narrow per-app operations; never type into the current foreground window."""

import ctypes as ct
from ctypes import wintypes as wt
import os, re, subprocess, uuid
from pathlib import Path
import desktop as d

WINDOWS = {
    "browser": {
        "chrome.exe",
        "msedge.exe",
        "firefox.exe",
        "browser.exe",
        "brave.exe",
        "opera.exe",
        "vivaldi.exe",
    },
    "word": {"winword.exe"},
    "excel": {"excel.exe"},
    "notepad": {"notepad.exe"},
    "paint": {"mspaint.exe"},
    "telegram": {"telegram.exe"},
    "explorer": {"explorer.exe"},
}
LABELS = {
    "browser": "браузер",
    "word": "Word",
    "excel": "Excel",
    "notepad": "Блокнот",
    "paint": "Paint",
    "telegram": "Telegram",
    "explorer": "Проводник",
}
VERBS = {
    "minimize": "Свернуть",
    "maximize": "Развернуть",
    "restore": "Восстановить",
    "back": "Назад",
    "forward": "Вперёд",
    "refresh": "Обновить страницу",
}


def window_action(owner, app, op):
    import win32gui as gui, win32process as process, psutil

    def target(handle):
        try:
            pid = process.GetWindowThreadProcessId(handle)[1]
            if app == "explorer" and gui.GetClassName(handle) not in (
                "CabinetWClass",
                "ExploreWClass",
            ):
                return
            if (
                not gui.IsWindowVisible(handle)
                or not gui.GetWindowText(handle)
                or gui.GetWindow(handle, 4)
            ):
                return
            if psutil.Process(pid).name().casefold() in WINDOWS[app]:
                return (pid, gui.GetWindowText(handle))
        except Exception:
            return

    found = []

    def collect(handle, _):
        value = target(handle)
        if value:
            found.append((handle, value))
        return True

    gui.EnumWindows(collect, None)
    if not found:
        raise d.Invalid("Не нашёл открытое окно: " + LABELS[app] + ".")
    handle, identity = found[0]
    label = VERBS[op] + " · " + LABELS[app]
    owner.ask(
        label
        + "?\nВыбрано верхнее окно:\n"
        + identity[1]
        + "\nЗаголовок не передаётся модели."
    )
    if target(handle) != identity:
        raise d.Invalid("Окно изменилось. Повтори команду.")
    if op in ("back", "forward", "refresh"):
        cmd = {"back": 1, "forward": 2, "refresh": 3}[op]
        # Fixed browser media commands, addressed only to the verified HWND.
        send = ct.windll.user32.SendMessageTimeoutW
        send.argtypes = [
            wt.HWND,
            wt.UINT,
            wt.WPARAM,
            wt.LPARAM,
            wt.UINT,
            wt.UINT,
            ct.POINTER(ct.c_size_t),
        ]
        result = ct.c_size_t()
        if (
            not send(handle, 0x0319, handle, cmd << 16, 2, 1500, ct.byref(result))
            or not result.value
        ):
            raise d.Invalid("Браузер не подтвердил команду Windows. Проверь вкладку.")
    else:
        gui.ShowWindow(handle, {"minimize": 6, "maximize": 3, "restore": 9}[op])
    return "Команда окну: " + label


def table(value):
    rows = [line.split("\t") for line in value.splitlines()]
    width = max(map(len, rows), default=0)
    if not width or width > 20 or len(rows) > 100:
        raise d.Invalid("Максимум 100 строк и 20 столбцов.")
    if any(
        cell.lstrip().startswith(("=", "+", "-", "@")) for row in rows for cell in row
    ):
        raise d.Invalid(
            "Для Excel разрешён только текст без формул и управляющих префиксов."
        )
    return tuple(tuple(row + [""] * (width - len(row))) for row in rows)


def new_office(kind, value, rows):
    from win32com.client import DispatchEx

    if kind == "word":
        app = DispatchEx("Word.Application")
        app.Visible = True
        doc = app.Documents.Add()
        doc.Content.Text = value.replace("\n", "\r")
        doc.Activate()
        return "Вставил текст в новый документ Word. Сохрани его вручную."
    app = DispatchEx("Excel.Application")
    app.Visible = True
    book = app.Workbooks.Add()
    sheet = book.Worksheets(1)
    area = sheet.Range(sheet.Cells(1, 1), sheet.Cells(len(rows), len(rows[0])))
    area.NumberFormat = "@"
    area.Value2 = rows
    area.Rows(1).Font.Bold = True
    area.Columns.AutoFit()
    return f"Заполнил новую книгу Excel: {len(rows)} строк. Сохрани её вручную."


def execute(owner, action, value):
    if (
        len(value) > 12000
        or not value.strip()
        or any(not c.isprintable() and c not in "\n\t" for c in value)
    ):
        raise d.Invalid("Нужен обычный текст до 12 000 символов.")
    if (
        action in ("minimize", "maximize", "restore")
        and value in WINDOWS
        or action in ("back", "forward", "refresh")
        and value == "browser"
    ):
        return window_action(owner, value, action)
    if action == "select":
        p = owner.path(value)
        if not p.is_file():
            raise d.Invalid("Нужен существующий файл.")
        owner.ask("Выделить файл в Проводнике?\n" + str(p))
        if owner.path(value) != p:
            raise d.Invalid("Путь изменился.")
        subprocess.Popen(
            [str(Path(os.environ["SystemRoot"]) / "explorer.exe"), "/select,", str(p)],
            env=d.clean_env(),
        )
        return "Запросил выделение в Проводнике: " + value
    if action == "notepad":
        rel = "Notes/Черновик-" + uuid.uuid4().hex[:12] + ".txt"
        p = owner.path(rel)
        owner.ask(
            "Создать черновик и открыть его в Блокноте?\n" + str(p) + "\n\n" + value
        )
        if owner.path(rel) != p:
            raise d.Invalid("Путь изменился.")
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("x", encoding="utf-8-sig") as f:
            f.write(value)
        try:
            subprocess.Popen(
                [
                    str(Path(os.environ["SystemRoot"]) / "System32" / "notepad.exe"),
                    str(p),
                ],
                env=d.clean_env(),
            )
        except OSError:
            raise d.Invalid("Черновик сохранён, но Блокнот не открылся: " + rel)
        return "Сохранил черновик и запросил открытие в Блокноте: " + rel
    if action in ("word", "excel"):
        rows = table(value) if action == "excel" else None
        owner.ask(
            "Заполнить новый документ "
            + LABELS[action]
            + "? Без автосохранения.\n\n"
            + value
        )
        import pythoncom

        pythoncom.CoInitialize()
        try:
            return new_office(action, value, rows)
        except Exception:
            raise d.Invalid(
                "Не удалось завершить операцию. Проверь настольный Microsoft Office и открытые окна."
            )
        finally:
            pythoncom.CoUninitialize()
    raise d.Invalid("Эта операция в приложении не поддерживается.")


def parse(text, s):
    def step(op, val):
        return [("app_action", {"action": op, "value": val})]

    m = re.fullmatch(
        r"(?:джарвис[, ]+)?(?:напиши|запиши|вставь)(?: текст)? в (блокнот(?:е)?|ворд|word|excel|эксель)\s*[:,-]?\s+(.+)",
        text.strip(),
        re.S | re.I,
    )
    if m:
        op = (
            "notepad"
            if m[1].lower().startswith("блокнот")
            else "word" if m[1].lower() in ("ворд", "word") else "excel"
        )
        return step(op, m[2].replace(";", "\t") if op == "excel" else m[2])
    for prefix, op in [
        ("сверни ", "minimize"),
        ("разверни ", "maximize"),
        ("восстанови ", "restore"),
    ]:
        if s.startswith(prefix):
            for k, v in LABELS.items():
                if s[len(prefix) :] in (
                    k,
                    v.lower(),
                    {
                        "word": "ворд",
                        "excel": "эксель",
                        "telegram": "телеграм",
                        "paint": "пейнт",
                    }.get(k, "---"),
                ):
                    return step(op, k)
    for phrase, verb in [
        ("обнови страницу", "refresh"),
        ("обнови вкладку", "refresh"),
        ("назад в браузере", "back"),
        ("вперёд в браузере", "forward"),
        ("вперед в браузере", "forward"),
    ]:
        if s == phrase:
            return step(verb, "browser")
    m = re.fullmatch(r"выдели (?:в проводнике )?(.+)", text.strip(), re.I)
    if m:
        return step("select", m[1])
    return []
