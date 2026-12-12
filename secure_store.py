"""Надёжное хранение API-ключей между запусками.

Порядок хранилищ:
  1. keyring (Windows Credential Manager / macOS Keychain / Secret Service);
  2. Windows DPAPI — зашифрованный файл secrets.dat в папке профиля JARVIS;
  3. (только не-Windows, режим разработки) secrets.json с правами 0600.

Ключи больше НЕ лежат в settings.json, поэтому:
  * автосохранение геометрии окна / второго экземпляра не может «затереть» ключи;
  * повреждение файла настроек не уничтожает ключи и наоборот.

Все записи атомарные (tmp-файл + fsync + os.replace с повтором при блокировке
антивирусом). Ошибка чтения одного хранилища не роняет приложение — пробуем
следующее и сообщаем причину через ``last_error``.
"""

from __future__ import annotations

import base64
import ctypes as ct
import json
import os
import tempfile
import time
from pathlib import Path

SERVICE = "JARVIS-Desktop"
INDEX = "__slots__"


# ---------------------------------------------------------------- atomic I/O
def atomic_write(path: Path, data: bytes, retries: int = 8) -> None:
    """Атомарно записывает файл. Повторяет os.replace, если файл занят (Windows)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    tmp_path = Path(tmp)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(retries):
            try:
                os.replace(tmp_path, path)
                return
            except PermissionError:
                if attempt == retries - 1:
                    raise
                time.sleep(0.05 * (attempt + 1))
    finally:
        try:
            tmp_path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass


# ---------------------------------------------------------------- DPAPI
def dpapi(raw: bytes, decrypt: bool = False) -> bytes:
    """Windows DPAPI (CryptProtectData) — только для текущего пользователя Windows."""
    if os.name != "nt":
        raise RuntimeError("DPAPI доступен только в Windows")
    from ctypes import wintypes as wt

    class Blob(ct.Structure):
        _fields_ = [("cbData", wt.DWORD), ("pbData", ct.POINTER(ct.c_char))]

    crypt32 = ct.windll.crypt32
    kernel32 = ct.windll.kernel32
    fn = crypt32.CryptUnprotectData if decrypt else crypt32.CryptProtectData
    fn.argtypes = [
        ct.POINTER(Blob),
        ct.c_void_p,
        ct.POINTER(Blob),
        ct.c_void_p,
        ct.c_void_p,
        wt.DWORD,
        ct.POINTER(Blob),
    ]
    fn.restype = wt.BOOL
    kernel32.LocalFree.argtypes = [ct.c_void_p]
    kernel32.LocalFree.restype = ct.c_void_p
    buf = ct.create_string_buffer(raw, len(raw))
    src = Blob(len(raw), ct.cast(buf, ct.POINTER(ct.c_char)))
    entropy_raw = b"JARVIS-Desktop-v3"
    ebuf = ct.create_string_buffer(entropy_raw, len(entropy_raw))
    entropy = Blob(len(entropy_raw), ct.cast(ebuf, ct.POINTER(ct.c_char)))
    dst = Blob()
    # CRYPTPROTECT_UI_FORBIDDEN = 0x1
    if not fn(ct.byref(src), None, ct.byref(entropy), None, None, 1, ct.byref(dst)):
        raise ct.WinError()
    try:
        return ct.string_at(dst.pbData, dst.cbData)
    finally:
        kernel32.LocalFree(ct.cast(dst.pbData, ct.c_void_p))


def dpapi_legacy_decrypt(raw: bytes) -> bytes:
    """Расшифровка старого формата (без entropy) из версии 2.3 — для миграции."""
    if os.name != "nt":
        raise RuntimeError("DPAPI доступен только в Windows")
    from ctypes import wintypes as wt

    class Blob(ct.Structure):
        _fields_ = [("cbData", wt.DWORD), ("pbData", ct.POINTER(ct.c_char))]

    fn = ct.windll.crypt32.CryptUnprotectData
    fn.argtypes = [ct.POINTER(Blob), ct.c_void_p, ct.c_void_p, ct.c_void_p, ct.c_void_p, wt.DWORD, ct.POINTER(Blob)]
    fn.restype = wt.BOOL
    ct.windll.kernel32.LocalFree.argtypes = [ct.c_void_p]
    buf = ct.create_string_buffer(raw, len(raw))
    src = Blob(len(raw), ct.cast(buf, ct.POINTER(ct.c_char)))
    dst = Blob()
    if not fn(ct.byref(src), None, None, None, None, 1, ct.byref(dst)):
        raise ct.WinError()
    try:
        return ct.string_at(dst.pbData, dst.cbData)
    finally:
        ct.windll.kernel32.LocalFree(ct.cast(dst.pbData, ct.c_void_p))


# ---------------------------------------------------------------- keyring
def _keyring():
    """Возвращает модуль keyring, если есть настоящий защищённый бэкенд."""
    if os.environ.get("JARVIS_NO_KEYRING"):
        return None
    try:
        import keyring
        from keyring.backends import fail

        kr = keyring.get_keyring()
        name = type(kr).__module__ + "." + type(kr).__name__
        if isinstance(kr, fail.Keyring) or "plaintext" in name.lower() or "null" in name.lower():
            return None
        return keyring
    except Exception:
        return None


def _clean(vault: dict) -> dict:
    out = {}
    for k, v in (vault or {}).items():
        if not isinstance(k, str) or not k:
            continue
        if isinstance(v, str) and v.strip():
            out[k] = v.strip()
        elif isinstance(v, dict) and v.get("key"):
            out[k] = {"base": str(v.get("base", "")), "key": str(v["key"]).strip()}
    return out


class SecretStore:
    """Хранилище ключей. ``home`` — папка профиля JARVIS (обычно %APPDATA%\\JARVIS)."""

    def __init__(self, home: Path, prefer: str = "auto"):
        self.home = Path(home)
        self.prefer = prefer
        self.last_error = ""
        self.backend = ""

    # пути
    @property
    def dpapi_file(self) -> Path:
        return self.home / "secrets.dat"

    @property
    def plain_file(self) -> Path:
        return self.home / "secrets.json"

    def backends(self) -> list[str]:
        order = []
        if self.prefer in ("auto", "keyring") and _keyring() is not None:
            order.append("keyring")
        if os.name == "nt":
            order.append("dpapi")
        else:
            order.append("file")
        if self.prefer == "dpapi" and "dpapi" in order:
            order.remove("dpapi")
            order.insert(0, "dpapi")
        return order

    # ------------------------------------------------------------ load
    def load(self) -> dict:
        """Читает ключи. Никогда не бросает исключение — при сбое пустой словарь + last_error."""
        self.last_error = ""
        errors = []
        merged: dict = {}
        for name in self.backends():
            try:
                data = getattr(self, "_load_" + name)()
            except Exception as exc:  # noqa: BLE001 — сообщаем, но не падаем
                errors.append(f"{name}: {exc}")
                continue
            if data:
                self.backend = self.backend or name
                for k, v in data.items():
                    merged.setdefault(k, v)
        if not self.backend:
            self.backend = (self.backends() or ["file"])[0]
        if errors and not merged:
            self.last_error = "; ".join(errors)
        return _clean(merged)

    def _load_keyring(self) -> dict:
        kr = _keyring()
        raw = kr.get_password(SERVICE, INDEX)
        if not raw:
            return {}
        out = {}
        for slot in json.loads(raw):
            val = kr.get_password(SERVICE, slot)
            if val is None:
                continue
            out[slot] = json.loads(val) if val.startswith("{") else val
        return out

    def _load_dpapi(self) -> dict:
        if not self.dpapi_file.exists():
            return {}
        blob = base64.b64decode(self.dpapi_file.read_bytes())
        return json.loads(dpapi(blob, decrypt=True).decode("utf-8"))

    def _load_file(self) -> dict:
        if not self.plain_file.exists():
            return {}
        raw = base64.b64decode(self.plain_file.read_bytes())
        return json.loads(raw.decode("utf-8"))

    # ------------------------------------------------------------ save
    def save(self, vault: dict) -> str:
        """Сохраняет ключи в первое доступное хранилище. Возвращает имя бэкенда.

        Бросает RuntimeError, только если не удалось записать никуда.
        """
        vault = _clean(vault)
        errors = []
        for name in self.backends():
            try:
                getattr(self, "_save_" + name)(vault)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{name}: {exc}")
                continue
            # проверка чтением: ключи действительно читаются обратно
            try:
                back = _clean(getattr(self, "_load_" + name)())
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{name} (проверка): {exc}")
                continue
            if back != vault:
                errors.append(f"{name}: проверка чтения не совпала")
                continue
            self.backend = name
            self._wipe_others(name)
            self.last_error = ""
            return name
        self.last_error = "; ".join(errors)
        raise RuntimeError("Не удалось сохранить ключи: " + self.last_error)

    def _save_keyring(self, vault: dict) -> None:
        kr = _keyring()
        old_raw = kr.get_password(SERVICE, INDEX)
        old = json.loads(old_raw) if old_raw else []
        for slot, val in vault.items():
            kr.set_password(SERVICE, slot, json.dumps(val) if isinstance(val, dict) else val)
        kr.set_password(SERVICE, INDEX, json.dumps(sorted(vault)))
        for slot in set(old) - set(vault):
            try:
                kr.delete_password(SERVICE, slot)
            except Exception:
                pass

    def _save_dpapi(self, vault: dict) -> None:
        if not vault:
            self.dpapi_file.unlink(missing_ok=True)
            return
        enc = dpapi(json.dumps(vault, ensure_ascii=False).encode("utf-8"))
        atomic_write(self.dpapi_file, base64.b64encode(enc))

    def _save_file(self, vault: dict) -> None:
        if not vault:
            self.plain_file.unlink(missing_ok=True)
            return
        atomic_write(self.plain_file, base64.b64encode(json.dumps(vault, ensure_ascii=False).encode("utf-8")))
        try:
            os.chmod(self.plain_file, 0o600)
        except OSError:
            pass

    def _wipe_others(self, keep: str) -> None:
        """После успешной записи убираем копии из других хранилищ, чтобы не было рассинхрона."""
        for name in ("keyring", "dpapi", "file"):
            if name == keep:
                continue
            try:
                if name == "keyring" and _keyring() is not None:
                    kr = _keyring()
                    raw = kr.get_password(SERVICE, INDEX)
                    if raw:
                        for slot in json.loads(raw):
                            try:
                                kr.delete_password(SERVICE, slot)
                            except Exception:
                                pass
                        kr.delete_password(SERVICE, INDEX)
                elif name == "dpapi":
                    self.dpapi_file.unlink(missing_ok=True)
                elif name == "file":
                    self.plain_file.unlink(missing_ok=True)
            except Exception:
                pass

    # ------------------------------------------------------------ migration
    def migrate_legacy(self, cfg: dict) -> tuple[dict, bool]:
        """Переносит старое поле ``vault`` из settings.json (JARVIS 2.3) в хранилище.

        Возвращает (ключи_из_старого_формата, удалось_ли_расшифровать).
        """
        blob = cfg.get("vault")
        if not blob:
            return {}, True
        try:
            raw = base64.b64decode(blob)
            try:
                data = json.loads(dpapi_legacy_decrypt(raw))
            except Exception:
                data = json.loads(dpapi(raw, decrypt=True))
            return _clean(data), True
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"Старые ключи не расшифрованы: {exc}"
            return {}, False


def mask(value) -> str:
    """Короткая маска для показа в настройках: ••••abcd."""
    if isinstance(value, dict):
        value = value.get("key", "")
    value = str(value or "")
    if not value:
        return ""
    tail = value[-4:] if len(value) >= 8 else ""
    return "••••" + tail
