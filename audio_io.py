"""Звук без сюрпризов: декодирование, ресэмплинг, WAV и прерываемое воспроизведение.

* Не зависит от модуля audioop (его убрали в Python 3.13).
* Декодирует WAV (любая разрядность/каналы), MP3/FLAC/OGG Vorbis (miniaudio),
  OGG Opus — голосовые из Telegram/WhatsApp (soundfile или ffmpeg, если установлен).
* Воспроизведение через sounddevice с мгновенной остановкой; запасной вариант —
  winsound (WAV) в Windows.
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile
import threading
import time
import wave
from pathlib import Path

import numpy as np


# ---------------------------------------------------------------- basics
def rms16(chunk: bytes) -> float:
    """Среднеквадратичная амплитуда PCM16 (как audioop.rms(chunk, 2))."""
    if len(chunk) < 2:
        return 0.0
    a = np.frombuffer(chunk[: len(chunk) // 2 * 2], dtype="<i2").astype(np.float64)
    return float(np.sqrt(np.mean(a * a))) if a.size else 0.0


def peak16(chunk: bytes) -> int:
    if len(chunk) < 2:
        return 0
    a = np.frombuffer(chunk[: len(chunk) // 2 * 2], dtype="<i2")
    return int(np.abs(a.astype(np.int32)).max()) if a.size else 0


def resample(samples: np.ndarray, src: int, dst: int) -> np.ndarray:
    """Ресэмплинг моно-сигнала int16/float. Для понижения частоты — простой
    антиалиасинговый фильтр (скользящее среднее), затем линейная интерполяция."""
    if src == dst or samples.size == 0:
        return samples
    x = samples.astype(np.float32)
    if dst < src:
        k = int(round(src / dst))
        if k > 1:
            kernel = np.ones(k, dtype=np.float32) / k
            x = np.convolve(x, kernel, mode="same")
    n = int(round(x.size * dst / src))
    if n <= 0:
        return np.zeros(0, dtype=samples.dtype)
    pos = np.linspace(0, x.size - 1, n, dtype=np.float64)
    y = np.interp(pos, np.arange(x.size), x)
    if samples.dtype == np.int16:
        return np.clip(np.round(y), -32768, 32767).astype(np.int16)
    return y.astype(samples.dtype)


def resample_pcm16(data: bytes, src: int, dst: int) -> bytes:
    a = np.frombuffer(data[: len(data) // 2 * 2], dtype="<i2")
    return resample(a, src, dst).astype("<i2").tobytes()


def to_mono_int16(arr: np.ndarray) -> np.ndarray:
    if arr.ndim == 2:
        arr = arr.mean(axis=1)
    if arr.dtype.kind == "f":
        return np.clip(np.round(arr * 32767), -32768, 32767).astype(np.int16)
    if arr.dtype == np.int16:
        return arr
    if arr.dtype == np.int32:
        return (arr >> 16).astype(np.int16)
    if arr.dtype == np.uint8:
        return ((arr.astype(np.int16) - 128) << 8).astype(np.int16)
    return arr.astype(np.int16)


def wav_bytes(samples: np.ndarray, rate: int) -> bytes:
    samples = to_mono_int16(np.asarray(samples))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(rate))
        wf.writeframes(samples.astype("<i2").tobytes())
    return buf.getvalue()


def read_wav(data: bytes) -> tuple[np.ndarray, int]:
    with wave.open(io.BytesIO(data), "rb") as f:
        ch, width, rate = f.getnchannels(), f.getsampwidth(), f.getframerate()
        raw = f.readframes(f.getnframes())
    if width == 1:
        a = np.frombuffer(raw, dtype=np.uint8)
    elif width == 2:
        a = np.frombuffer(raw, dtype="<i2")
    elif width == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        a = (b[:, 0].astype(np.int32) << 8 | b[:, 1].astype(np.int32) << 16 | b[:, 2].astype(np.int32) << 24)
        a = a.astype(np.int32)
    elif width == 4:
        a = np.frombuffer(raw, dtype="<i4")
    else:
        raise ValueError("Неподдерживаемая разрядность WAV")
    if ch > 1:
        a = a[: a.size // ch * ch].reshape(-1, ch)
    return to_mono_int16(a), rate


def sniff(data: bytes) -> str:
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "wav"
    if data[:3] == b"ID3" or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
        return "mp3"
    if data[:4] == b"OggS":
        return "opus" if b"OpusHead" in data[:200] else "ogg"
    if data[:4] == b"fLaC":
        return "flac"
    if data[4:8] == b"ftyp":
        return "m4a"
    if data[:4] == b"\x1aE\xdf\xa3":
        return "webm"
    return ""


def _ffmpeg() -> str | None:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def decode(data: bytes, ext: str = "") -> tuple[np.ndarray, int]:
    """Любой поддерживаемый формат → (int16 mono, частота). Бросает ValueError."""
    kind = sniff(data) or ext.lower().lstrip(".")
    errors = []
    if kind == "wav":
        try:
            return read_wav(data)
        except Exception as exc:
            errors.append(f"wav: {exc}")
    if kind in ("mp3", "flac", "ogg", "wav", ""):
        try:
            import miniaudio  # type: ignore

            d = miniaudio.decode(data, output_format=miniaudio.SampleFormat.SIGNED16)
            a = np.frombuffer(d.samples, dtype=np.int16)
            if d.nchannels > 1:
                a = a.reshape(-1, d.nchannels)
            return to_mono_int16(a), d.sample_rate
        except Exception as exc:
            errors.append(f"miniaudio: {exc}")
    try:
        import soundfile as sf  # type: ignore

        a, rate = sf.read(io.BytesIO(data), dtype="int16", always_2d=False)
        return to_mono_int16(np.asarray(a)), rate
    except Exception as exc:
        errors.append(f"soundfile: {exc}")
    exe = _ffmpeg()
    if exe:
        try:
            p = subprocess.run(
                [exe, "-v", "error", "-i", "pipe:0", "-f", "s16le", "-ac", "1", "-ar", "16000", "pipe:1"],
                input=data,
                capture_output=True,
                timeout=120,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if p.returncode == 0 and p.stdout:
                return np.frombuffer(p.stdout, dtype="<i2").copy(), 16000
            errors.append("ffmpeg: " + p.stderr.decode(errors="ignore")[:200])
        except Exception as exc:
            errors.append(f"ffmpeg: {exc}")
    raise ValueError(
        "Не удалось декодировать аудио ("
        + (kind or "неизвестный формат")
        + "). Для OGG/Opus, M4A и WEBM установите soundfile или ffmpeg. "
        + "; ".join(errors)[:400]
    )


def to_wav16k(data: bytes, ext: str = "") -> bytes:
    """Любое аудио → WAV PCM16 mono 16 кГц (формат для Vosk/Whisper/облака)."""
    samples, rate = decode(data, ext)
    return wav_bytes(resample(samples, rate, 16000), 16000)


def duration(samples: np.ndarray, rate: int) -> float:
    return float(samples.size) / float(rate or 1)


# ---------------------------------------------------------------- playback
class Player:
    """Последовательное воспроизведение с мгновенной остановкой из любого потока."""

    def __init__(self):
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._stream = None
        self._winsound = False
        self.volume = 1.0

    def stop(self) -> None:
        self._stop.set()
        s = self._stream
        if s is not None:
            try:
                s.abort()
            except Exception:
                pass
        if self._winsound:
            try:
                import winsound

                winsound.PlaySound(None, winsound.SND_PURGE)
            except Exception:
                pass

    def play(self, samples: np.ndarray, rate: int, volume: float | None = None) -> bool:
        """Блокирующее воспроизведение. Возвращает False, если прервано."""
        self._stop.clear()
        vol = self.volume if volume is None else volume
        samples = to_mono_int16(np.asarray(samples))
        if vol != 1.0:
            samples = np.clip(samples.astype(np.float32) * vol, -32768, 32767).astype(np.int16)
        with self._lock:
            try:
                return self._play_sd(samples, rate)
            except Exception as sd_error:
                if os.name == "nt":
                    return self._play_winsound(samples, rate)
                raise RuntimeError(f"Нет устройства вывода звука: {sd_error}") from sd_error

    def _play_sd(self, samples: np.ndarray, rate: int) -> bool:
        import sounddevice as sd  # type: ignore

        out_rate = int(rate)
        try:
            sd.check_output_settings(samplerate=out_rate, channels=1, dtype="int16")
        except Exception:
            out_rate = int(sd.query_devices(kind="output")["default_samplerate"])
            samples = resample(samples, rate, out_rate)
        stream = sd.OutputStream(samplerate=out_rate, channels=1, dtype="int16")
        self._stream = stream
        stream.start()
        try:
            block = max(256, out_rate // 20)
            data = samples.reshape(-1, 1)
            for i in range(0, data.shape[0], block):
                if self._stop.is_set():
                    stream.abort()
                    return False
                stream.write(np.ascontiguousarray(data[i : i + block]))
            if not self._stop.is_set():
                # дождаться конца буфера, чтобы не обрезать хвост фразы
                time.sleep(min(0.25, stream.latency if isinstance(stream.latency, float) else 0.1))
                stream.stop()
            return not self._stop.is_set()
        finally:
            try:
                stream.close()
            except Exception:
                pass
            self._stream = None

    def _play_winsound(self, samples: np.ndarray, rate: int) -> bool:
        import winsound

        fd, name = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        path = Path(name)
        try:
            path.write_bytes(wav_bytes(samples, rate))
            self._winsound = True
            winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
            end = time.monotonic() + duration(samples, rate) + 0.2
            while time.monotonic() < end:
                if self._stop.wait(0.05):
                    winsound.PlaySound(None, winsound.SND_PURGE)
                    return False
            return True
        finally:
            self._winsound = False
            path.unlink(missing_ok=True)

    def play_bytes(self, data: bytes, ext: str = "", volume: float | None = None) -> bool:
        samples, rate = decode(data, ext)
        return self.play(samples, rate, volume)

    def play_file(self, path, volume: float | None = None) -> bool:
        p = Path(path)
        return self.play_bytes(p.read_bytes(), p.suffix, volume)
