"""Локальное распознавание речи: faster-whisper (точнее) → Vosk (быстрее, легче).

Онлайн-фолбэк (OpenAI / Gemini) выполняется в jarvis.Assistant, если локальные
движки недоступны или вернули пустой результат.

Модели скачиваются автоматически в %APPDATA%\\JARVIS\\models при первом использовании.
"""

from __future__ import annotations

import os
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np

import audio_io
import downloads

VOSK_MODELS = {
    "ru": (
        "vosk-model-small-ru-0.22",
        "https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip",
    ),
    "en": (
        "vosk-model-small-en-us-0.15",
        "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip",
    ),
}
WHISPER_SIZES = ["tiny", "base", "small", "medium", "large-v3", "turbo"]


class SttError(Exception):
    pass


def whisper_available() -> bool:
    try:
        import faster_whisper  # noqa: F401

        return True
    except Exception:
        return False


def vosk_available() -> bool:
    try:
        import vosk  # noqa: F401

        return True
    except Exception:
        return (Path(__file__).resolve().parent / "runtime" / "libvosk.dll").exists()


def engines() -> list[str]:
    out = []
    if whisper_available():
        out.append("Whisper")
    if vosk_available():
        out.append("Vosk")
    return out


# ---------------------------------------------------------------- whisper
@lru_cache(maxsize=2)
def _whisper(size: str, root: str):
    from faster_whisper import WhisperModel

    return WhisperModel(size, device="cpu", compute_type="int8", download_root=root)


def transcribe_whisper(samples16k: np.ndarray, lang: str, home: Path, size: str = "small", report=None) -> str:
    root = Path(home) / "models" / "whisper"
    root.mkdir(parents=True, exist_ok=True)
    if report and not any(root.iterdir()):
        report(f"Скачиваю модель Whisper «{size}» (один раз)…")
    model = _whisper(size if size in WHISPER_SIZES else "small", str(root))
    audio = samples16k.astype(np.float32) / 32768.0
    segments, _info = model.transcribe(
        audio,
        language=(lang or "ru")[:2],
        beam_size=1,
        vad_filter=True,
        condition_on_previous_text=False,
    )
    return " ".join(s.text.strip() for s in segments).strip()


# ---------------------------------------------------------------- vosk
def vosk_model_path(lang: str, home: Path, report=None, cancel=None) -> Path:
    lang = (lang or "ru")[:2]
    name, url = VOSK_MODELS.get(lang, VOSK_MODELS["ru"])
    # модель, положенная рядом с программой (как в сборке 2.3)
    bundled = Path(__file__).resolve().parent / lang
    if (bundled / "am").exists() or (bundled / "conf").exists():
        return bundled
    models = Path(home) / "models"
    target = models / name
    if target.exists():
        return target
    archive = models / (name + ".zip")
    if report:
        report(f"Скачиваю модель распознавания Vosk {lang} (~45 МБ, один раз)…")
    downloads.download(url, archive, cancel=cancel)
    downloads.extract_zip(archive, models)
    archive.unlink(missing_ok=True)
    if not target.exists():
        raise SttError("Модель Vosk распакована некорректно")
    return target


@lru_cache(maxsize=2)
def _vosk_model(path: str):
    import vosk

    vosk.SetLogLevel(-1)
    return vosk.Model(path)


def transcribe_vosk(pcm16k: bytes, lang: str, home: Path, cancel=None, grammar=None, report=None) -> str:
    import json

    try:
        import vosk
    except Exception:
        # Старый путь 2.3: runtime/libvosk.dll + папка ru рядом с программой
        import conversation

        return conversation.offline_legacy(audio_io.wav_bytes(np.frombuffer(pcm16k, "<i2"), 16000), cancel, grammar)
    path = vosk_model_path(lang, home, report, cancel)
    model = _vosk_model(str(path))
    rec = vosk.KaldiRecognizer(model, 16000, json.dumps(grammar, ensure_ascii=False)) if grammar else vosk.KaldiRecognizer(model, 16000)
    parts = []
    for i in range(0, len(pcm16k), 8000):
        if cancel is not None and cancel.is_set():
            raise SttError("Остановлено.")
        if rec.AcceptWaveform(pcm16k[i : i + 8000]):
            parts.append(json.loads(rec.Result()).get("text", ""))
    parts.append(json.loads(rec.FinalResult()).get("text", ""))
    return " ".join(p for p in parts if p).strip()


# ---------------------------------------------------------------- facade
def prepare(audio: bytes, ext: str = "") -> tuple[np.ndarray, bytes]:
    """Аудио любого формата → (int16 16 кГц, pcm-байты). Бросает SttError."""
    try:
        samples, rate = audio_io.decode(audio, ext)
    except ValueError as exc:
        raise SttError(str(exc)) from exc
    samples = audio_io.resample(samples, rate, 16000)
    if samples.size < 1600:  # < 0.1 с
        raise SttError("Запись слишком короткая.")
    # нормализация громкости тихого микрофона (до -3 dBFS)
    peak = int(np.abs(samples.astype(np.int32)).max()) if samples.size else 0
    if 0 < peak < 12000:
        samples = np.clip(samples.astype(np.float32) * (23000 / peak), -32768, 32767).astype(np.int16)
    return samples, samples.astype("<i2").tobytes()


def recognize(audio: bytes, cfg: dict, home: Path, cancel: threading.Event | None = None, report=None, ext: str = "", grammar=None) -> tuple[str, str]:
    """Возвращает (текст, движок). Пустая строка — если локальные движки не справились.

    cfg["stt"]: «Авто» | «Whisper» | «Vosk» | «Облако».
    """
    choice = cfg.get("stt", "Авто")
    lang = cfg.get("language", "ru")
    samples, pcm = prepare(audio, ext)
    order = []
    if choice in ("Авто", "Whisper") and whisper_available():
        order.append("Whisper")
    if choice in ("Авто", "Vosk", "Whisper") and vosk_available():
        order.append("Vosk")
    errors = []
    for name in order:
        if cancel is not None and cancel.is_set():
            raise SttError("Остановлено.")
        try:
            if name == "Whisper":
                text = transcribe_whisper(samples, lang, home, cfg.get("whisper_model", "small"), report)
            else:
                text = transcribe_vosk(pcm, lang, home, cancel, grammar, report)
        except SttError:
            raise
        except Exception as exc:  # noqa: BLE001 — пробуем следующий движок
            errors.append(f"{name}: {exc}")
            continue
        if text:
            return text, name
    if errors and report:
        report("Локальное распознавание: " + "; ".join(errors)[:300])
    return "", ""
