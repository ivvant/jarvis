"""Локальный нейросетевой голос Piper (офлайн, бесплатно) + каталог голосов из интернета.

* Каталог: официальный список rhasspy/piper-voices (voices.json на HuggingFace)
  + поиск сторонних Piper-голосов на HuggingFace (например, «jarvis»).
* Скачивание с прогрессом, проверкой размера и MD5, в %APPDATA%\\JARVIS\\voices.
* Синтез: Python-пакет piper-tts (onnxruntime) или, если его нет, официальный
  piper.exe (скачивается автоматически в Windows).
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import threading
import time
import wave
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import requests

import downloads

HF = "https://huggingface.co"
CATALOG_URL = HF + "/rhasspy/piper-voices/resolve/main/voices.json"
CATALOG_TTL = 7 * 24 * 3600
PIPER_EXE_URL = "https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_windows_amd64.zip"
QUALITY_ORDER = {"x_low": 0, "low": 1, "medium": 2, "high": 3}


@dataclass
class VoiceInfo:
    key: str
    name: str
    lang_code: str
    lang_name: str
    quality: str
    size: int
    files: dict = field(default_factory=dict)  # rel_path -> {"size_bytes", "md5_digest"}
    repo: str = "rhasspy/piper-voices"
    speakers: int = 1
    source: str = "official"

    @property
    def onnx(self) -> str:
        return next(p for p in self.files if p.endswith(".onnx"))

    @property
    def label(self) -> str:
        mb = self.size / 2**20 if self.size else 0
        size = f"{mb:.0f} МБ" if mb else "?"
        extra = f", {self.speakers} голосов" if self.speakers > 1 else ""
        src = "" if self.source == "official" else f" · {self.repo}"
        return f"{self.lang_name} · {self.name} ({self.quality}{extra}, {size}){src}"

    def url(self, rel: str) -> str:
        return f"{HF}/{self.repo}/resolve/main/{rel}"


# ---------------------------------------------------------------- catalog
def voices_dir(home: Path) -> Path:
    d = Path(home) / "voices"
    d.mkdir(parents=True, exist_ok=True)
    return d


def parse_catalog(data: dict) -> list[VoiceInfo]:
    """voices.json → список VoiceInfo. Неполные записи пропускаются."""
    out = []
    for key, v in (data or {}).items():
        try:
            files = {
                p: meta
                for p, meta in v["files"].items()
                if p.endswith(".onnx") or p.endswith(".onnx.json")
            }
            if not any(p.endswith(".onnx") for p in files) or not any(p.endswith(".onnx.json") for p in files):
                continue
            lang = v.get("language", {})
            out.append(
                VoiceInfo(
                    key=v.get("key", key),
                    name=v.get("name", key),
                    lang_code=lang.get("code", key.split("-")[0]),
                    lang_name=lang.get("name_native") or lang.get("name_english") or lang.get("code", ""),
                    quality=v.get("quality", ""),
                    size=sum(int(m.get("size_bytes", 0)) for m in files.values()),
                    files=files,
                    speakers=int(v.get("num_speakers", 1) or 1),
                )
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    out.sort(key=lambda x: (x.lang_code, x.name, -QUALITY_ORDER.get(x.quality, 0)))
    return out


def fetch_catalog(home: Path, force: bool = False, timeout: float = 20) -> list[VoiceInfo]:
    """Загружает каталог с кэшем на 7 дней; без интернета — из кэша."""
    cache = voices_dir(home) / "voices.json"
    fresh = cache.exists() and time.time() - cache.stat().st_mtime < CATALOG_TTL
    if not fresh or force:
        try:
            r = requests.get(CATALOG_URL, timeout=timeout, headers=downloads.UA)
            r.raise_for_status()
            data = r.json()
            if isinstance(data, dict) and data:
                tmp = cache.with_suffix(".tmp")
                tmp.write_text(json.dumps(data), "utf-8")
                os.replace(tmp, cache)
                return parse_catalog(data)
        except Exception:
            if not cache.exists():
                raise
    return parse_catalog(json.loads(cache.read_text("utf-8")))


def search_community(query: str = "", limit: int = 40, timeout: float = 20) -> list[VoiceInfo]:
    """Ищет сторонние Piper-голоса на HuggingFace (.onnx + .onnx.json в репозитории)."""
    q = ("piper " + query).strip()
    r = requests.get(
        HF + "/api/models",
        params={"search": q, "limit": limit, "sort": "downloads"},
        timeout=timeout,
        headers=downloads.UA,
    )
    r.raise_for_status()
    found = []
    for item in r.json():
        repo = item.get("id", "")
        if not repo or repo.startswith("rhasspy/"):
            continue
        try:
            info = requests.get(HF + "/api/models/" + repo, timeout=timeout, headers=downloads.UA).json()
        except Exception:
            continue
        names = [s.get("rfilename", "") for s in info.get("siblings", [])]
        for onnx in [n for n in names if n.endswith(".onnx")]:
            if onnx + ".json" not in names:
                continue
            stem = Path(onnx).stem
            lang = stem.split("-")[0] if "_" in stem.split("-")[0] else "?"
            found.append(
                VoiceInfo(
                    key=(repo.replace("/", "__") + "__" + stem),
                    name=stem,
                    lang_code=lang,
                    lang_name=lang,
                    quality=stem.rsplit("-", 1)[-1] if "-" in stem else "",
                    size=0,
                    files={onnx: {}, onnx + ".json": {}},
                    repo=repo,
                    source="community",
                )
            )
        if len(found) >= limit:
            break
    return found


def filter_voices(voices: list[VoiceInfo], lang: str = "", text: str = "") -> list[VoiceInfo]:
    lang = (lang or "").lower()
    text = (text or "").lower()
    out = []
    for v in voices:
        if lang and not v.lang_code.lower().startswith(lang):
            continue
        if text and text not in (v.key + " " + v.label).lower():
            continue
        out.append(v)
    return out


# ---------------------------------------------------------------- install
def installed(home: Path) -> dict[str, Path]:
    """key → путь к .onnx для скачанных голосов."""
    out = {}
    for onnx in voices_dir(home).glob("*/*.onnx"):
        if Path(str(onnx) + ".json").exists():
            out[onnx.parent.name] = onnx
    return out


def download_voice(info: VoiceInfo, home: Path, progress=None, cancel: threading.Event | None = None) -> Path:
    """Скачивает .onnx и .onnx.json голоса. progress(done, total)."""
    target = voices_dir(home) / info.key
    target.mkdir(parents=True, exist_ok=True)
    total = info.size or None
    base_done = 0
    onnx_path = None
    # сначала маленький json, затем модель
    for rel in sorted(info.files, key=lambda p: not p.endswith(".json")):
        meta = info.files[rel] or {}
        dest = target / Path(rel).name
        size = int(meta.get("size_bytes", 0)) or None

        def cb(done, tot, _base=base_done):
            if progress:
                progress(_base + done, total or ((_base + (tot or 0)) or None))

        downloads.download(info.url(rel), dest, cb, cancel, size=size, md5=meta.get("md5_digest"))
        base_done += dest.stat().st_size
        if rel.endswith(".onnx"):
            onnx_path = dest
    (target / "voice_info.json").write_text(
        json.dumps({"key": info.key, "label": info.label, "repo": info.repo}, ensure_ascii=False), "utf-8"
    )
    return onnx_path


def remove_voice(key: str, home: Path) -> None:
    d = voices_dir(home) / key
    if d.is_dir() and d.parent == voices_dir(home):
        shutil.rmtree(d, ignore_errors=True)


def voice_label(key: str, home: Path) -> str:
    try:
        return json.loads((voices_dir(home) / key / "voice_info.json").read_text("utf-8"))["label"]
    except Exception:
        return key


def default_voice_for(lang: str, voices: list[VoiceInfo]) -> VoiceInfo | None:
    pref = {"ru": ["ru_RU-irina-medium", "ru_RU-dmitri-medium", "ru_RU-denis-medium"], "en": ["en_GB-alan-medium", "en_US-ryan-high"]}
    keys = {v.key: v for v in voices}
    for k in pref.get(lang[:2], []):
        if k in keys:
            return keys[k]
    cands = filter_voices(voices, lang[:2])
    return max(cands, key=lambda v: QUALITY_ORDER.get(v.quality, 0)) if cands else None


# ---------------------------------------------------------------- synthesis
class PiperEngine:
    """Синтез речи Piper. Кэширует загруженную модель."""

    def __init__(self, home: Path):
        self.home = Path(home)
        self._voice = None
        self._voice_path = None
        self._lock = threading.Lock()

    @staticmethod
    def python_available() -> bool:
        try:
            import piper_tts  # noqa: F401

            return True
        except Exception:
            try:
                import piper  # noqa: F401

                return hasattr(piper, "PiperVoice")
            except Exception:
                return False

    def exe_path(self) -> Path:
        return self.home / "piper" / "piper" / "piper.exe"

    def ensure_exe(self, progress=None, cancel=None) -> Path:
        exe = self.exe_path()
        if exe.exists():
            return exe
        if os.name != "nt":
            raise RuntimeError("Установите пакет piper-tts: pip install piper-tts")
        archive = self.home / "piper" / "piper_windows_amd64.zip"
        downloads.download(PIPER_EXE_URL, archive, progress, cancel)
        downloads.extract_zip(archive, self.home / "piper")
        archive.unlink(missing_ok=True)
        if not exe.exists():
            raise RuntimeError("piper.exe не найден после распаковки")
        return exe

    def available(self) -> bool:
        return self.python_available() or self.exe_path().exists() or os.name == "nt"

    @staticmethod
    def sample_rate(onnx: Path) -> int:
        try:
            cfg = json.loads(Path(str(onnx) + ".json").read_text("utf-8"))
            return int(cfg["audio"]["sample_rate"])
        except Exception:
            return 22050

    def synthesize(self, text: str, onnx: Path, rate: float = 1.0, speaker: int = 0, volume: float = 1.0) -> tuple[np.ndarray, int]:
        """Возвращает (int16 mono, частота). rate > 1 — быстрее."""
        onnx = Path(onnx)
        length_scale = 1.0 / max(0.4, min(2.5, float(rate or 1.0)))
        if self.python_available():
            return self._synth_python(text, onnx, length_scale, speaker, volume)
        return self._synth_exe(text, onnx, length_scale, speaker)

    def _load(self, onnx: Path):
        try:
            from piper_tts import PiperVoice
        except Exception:
            from piper import PiperVoice  # type: ignore
        if self._voice is None or self._voice_path != onnx:
            self._voice = PiperVoice.load(str(onnx), config_path=str(onnx) + ".json")
            self._voice_path = onnx
        return self._voice

    def _synth_python(self, text, onnx, length_scale, speaker, volume):
        with self._lock:
            voice = self._load(onnx)
            try:
                from piper_tts import SynthesisConfig
            except Exception:
                from piper import SynthesisConfig  # type: ignore
            multi = getattr(voice.config, "num_speakers", 1) > 1
            syn = SynthesisConfig(
                speaker_id=int(speaker) if multi else None,
                length_scale=length_scale,
                volume=float(volume),
            )
            buf = io.BytesIO()
            with wave.open(buf, "wb") as wf:
                voice.synthesize_wav(text, wf, syn_config=syn)
        buf.seek(0)
        with wave.open(buf, "rb") as wf:
            rate = wf.getframerate()
            data = np.frombuffer(wf.readframes(wf.getnframes()), dtype="<i2").copy()
        return data, rate

    def _synth_exe(self, text, onnx, length_scale, speaker):
        exe = self.ensure_exe()
        cmd = [str(exe), "--model", str(onnx), "--output_raw", "--length_scale", f"{length_scale:.3f}"]
        if speaker:
            cmd += ["--speaker", str(int(speaker))]
        p = subprocess.run(
            cmd,
            input=text.encode("utf-8"),
            capture_output=True,
            timeout=120,
            cwd=str(exe.parent),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if p.returncode != 0 or not p.stdout:
            raise RuntimeError("Piper: " + p.stderr.decode("utf-8", "ignore")[-300:])
        return np.frombuffer(p.stdout, dtype="<i2").copy(), self.sample_rate(onnx)
