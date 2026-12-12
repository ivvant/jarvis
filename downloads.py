"""Скачивание моделей с прогрессом, проверкой размера/MD5/SHA256 и докачкой в .part."""

from __future__ import annotations

import hashlib
import os
import threading
import time
import zipfile
from pathlib import Path

import requests

UA = {"User-Agent": "JARVIS-Desktop/3.0 (+https://github.com/ivvant/jarvis)"}


class Cancelled(Exception):
    pass


def download(
    url: str,
    dest: Path,
    progress=None,
    cancel: threading.Event | None = None,
    size: int | None = None,
    md5: str | None = None,
    sha256: str | None = None,
    timeout=(10, 60),
) -> Path:
    """Скачивает url → dest атомарно. progress(done_bytes, total_bytes)."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and (size is None or dest.stat().st_size == size) and not (md5 or sha256):
        return dest
    part = dest.with_name(dest.name + ".part")
    headers = dict(UA)
    done = part.stat().st_size if part.exists() else 0
    if done and size and done >= size:
        part.unlink()
        done = 0
    if done:
        headers["Range"] = f"bytes={done}-"
    with requests.get(url, headers=headers, stream=True, timeout=timeout, allow_redirects=True) as r:
        if r.status_code == 416:
            part.unlink(missing_ok=True)
            return download(url, dest, progress, cancel, size, md5, sha256, timeout)
        r.raise_for_status()
        if done and r.status_code != 206:  # сервер не поддерживает докачку
            done = 0
        total = size or (int(r.headers.get("Content-Length", 0)) + done) or None
        mode = "ab" if done else "wb"
        last = 0.0
        with open(part, mode) as f:
            for chunk in r.iter_content(chunk_size=1 << 16):
                if cancel is not None and cancel.is_set():
                    raise Cancelled("Загрузка отменена")
                if not chunk:
                    continue
                f.write(chunk)
                done += len(chunk)
                now = time.monotonic()
                if progress and now - last > 0.1:
                    last = now
                    progress(done, total)
    if progress:
        progress(done, total or done)
    if size is not None and part.stat().st_size != size:
        part.unlink(missing_ok=True)
        raise IOError(f"Размер файла не совпал ({done} из {size} байт). Повторите загрузку.")
    for algo, expected in (("md5", md5), ("sha256", sha256)):
        if expected:
            h = hashlib.new(algo)
            with open(part, "rb") as f:
                for block in iter(lambda: f.read(1 << 20), b""):
                    h.update(block)
            if h.hexdigest().lower() != expected.lower():
                part.unlink(missing_ok=True)
                raise IOError(f"Контрольная сумма {algo.upper()} не совпала. Файл удалён.")
    os.replace(part, dest)
    return dest


def extract_zip(archive: Path, target_parent: Path) -> None:
    """Безопасная распаковка (без выхода за пределы папки)."""
    target_parent = Path(target_parent).resolve()
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            out = (target_parent / info.filename).resolve()
            if not out.is_relative_to(target_parent):
                raise IOError("Небезопасный путь в архиве")
        zf.extractall(target_parent)
