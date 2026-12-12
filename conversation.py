"""Сегментация фраз, локальное распознавание (Whisper/Vosk) и OpenAI API."""

import audio_io
import providers as net
import ctypes as c
from collections import deque
import io, json, os, wave, inspect, re
from pathlib import Path
from functools import lru_cache
from desktop import StopTask


class Detector:
    """PCM16 mono. Keep 360 ms of pre-roll, reject clicks, end at the selected pause."""

    def __init__(self, rate, threshold=370, pause=1000):
        self.rate = rate
        self.limit = pause
        self.threshold = threshold
        self.pre = deque()
        self.frames = []
        self.elapsed = self.voiced = self.quiet = 0
        self.started = self.done = False

    def feed(self, chunk):
        if self.done:
            return
        ms = len(chunk) * 500 / self.rate
        self.elapsed += ms
        loud = audio_io.rms16(chunk) >= self.threshold
        if not self.started:
            self.pre.append((self.elapsed, chunk))
            while self.pre and self.elapsed - self.pre[0][0] > 360:
                self.pre.popleft()
            self.voiced = self.voiced + ms if loud else max(0, self.voiced - ms * 0.7)
            if self.voiced >= 110:
                self.started = True
                self.frames = [v for _, v in self.pre]
                self.pre.clear()
                self.start = self.elapsed
        else:
            self.frames.append(chunk)
            self.quiet = 0 if loud else self.quiet + ms
            self.done = self.quiet >= self.limit or self.elapsed - self.start >= 30000


@lru_cache(maxsize=1)
def engine():
    root = Path(__file__).resolve().parent
    dll = c.CDLL(str(root / "runtime" / "libvosk.dll"))
    ptr, txt = c.c_void_p, c.c_char_p
    for n, args, result in [
        ("set_log_level", [c.c_int], None),
        ("model_new", [txt], ptr),
        ("recognizer_new", [ptr, c.c_float], ptr),
        ("recognizer_accept_waveform", [ptr, txt, c.c_int], c.c_int),
        ("recognizer_final_result", [ptr], txt),
        ("recognizer_result", [ptr], txt),
        ("recognizer_free", [ptr], None),
    ]:
        f = getattr(dll, "vosk_" + n)
        f.argtypes = args
        f.restype = result
    dll.vosk_set_log_level(-1)
    path = str(root / "ru")
    if os.name == "nt" and not path.isascii():
        dst = c.create_unicode_buffer(32768)
        if c.windll.kernel32.GetShortPathNameW(path, dst, len(dst)):
            path = dst.value
    model = dll.vosk_model_new(os.fsencode(path))
    if not model:
        raise StopTask(
            "Не удалось загрузить русскую модель Vosk. Проверь путь TEMP Windows."
        )
    return dll, model


def offline(wav, cancel, commands=None, cfg=None, home=None, report=None, ext=""):
    """Локальное распознавание любого аудио (WAV/MP3/OGG…) движком Whisper или Vosk."""
    import speech_rec

    cfg = cfg or {}
    if home is None:
        home = Path(os.environ.get("APPDATA") or Path.home() / ".config") / "JARVIS"
    try:
        text, _engine = speech_rec.recognize(wav, cfg, Path(home), cancel, report, ext)
    except speech_rec.SttError as exc:
        raise StopTask(str(exc)) from exc
    if not text and not speech_rec.engines():
        raise StopTask(
            "Нет локального распознавания. Установите faster-whisper или vosk "
            "(pip install -r requirements.txt) либо выберите распознавание «Облако» с ключом OpenAI/Gemini."
        )
    return text


def offline_legacy(wav, cancel, commands=None):
    """Старый движок 2.3: runtime/libvosk.dll + модель ru рядом с программой."""
    try:
        with wave.open(io.BytesIO(wav), "rb") as f:
            if (
                f.getnchannels() != 1
                or f.getsampwidth() != 2
                or not 8000 <= f.getframerate() <= 192000
            ):
                raise ValueError()
            data = f.readframes(f.getnframes())
            data = audio_io.resample_pcm16(data, f.getframerate(), 16000)
        lib, model = engine()
        if commands is not None:
            from desktop import ALIASES

            f = lib.vosk_recognizer_new_grm
            f.argtypes = [c.c_void_p, c.c_float, c.c_char_p]
            f.restype = c.c_void_p
            words = [
                "открой " + name.lower()
                for name in [*ALIASES, *commands]
                if re.fullmatch("[а-яёА-ЯЁ ]+", name)
            ] + [
                "джарвис",
                "пожалуйста",
                "запусти браузер",
                "открой мне",
                "покажи",
                "открыть",
                "и",
                "который час",
                "сколько времени",
                "состояние пк",
                "состояние компьютера",
                "озвучь состояние компьютера",
                "сверни браузер",
                "разверни браузер",
                "сверни блокнот",
                "разверни блокнот",
                "громче",
                "тише",
                "пауза",
                "следующий трек",
                "предыдущий трек",
                "переключи звук",
                "[unk]",
            ]
            dec = f(model, 16000, json.dumps(words, ensure_ascii=False).encode())
        else:
            dec = lib.vosk_recognizer_new(model, 16000)
        if not dec:
            raise ValueError()
        try:
            parts = []
            for i in range(0, len(data), 8000):
                if cancel.is_set():
                    raise StopTask("Остановлено.")
                chunk = data[i : i + 8000]
                status = lib.vosk_recognizer_accept_waveform(dec, chunk, len(chunk))
                if status < 0:
                    raise ValueError()
                if status == 1:
                    parts.append(json.loads(lib.vosk_recognizer_result(dec))["text"])
            parts.append(json.loads(lib.vosk_recognizer_final_result(dec))["text"])
            return " ".join(parts).strip()
        finally:
            lib.vosk_recognizer_free(dec)
    except (ValueError, wave.Error, EOFError, OSError) as exc:
        raise StopTask(
            "Локально нужен WAV PCM 16 бит, моно. Проверь Vosk и формат записи."
        ) from exc


def api(key, route, **kwargs):
    import requests

    if not key:
        raise StopTask("Добавь ключ OpenAI в Настройки → Доступ.")
    try:
        r = requests.post(
            "https://api.openai.com/v1/" + route,
            headers={"Authorization": "Bearer " + key},
            timeout=(8, 60),
            allow_redirects=False,
            **kwargs
        )
        if r.status_code != 200:
            msg = {
                401: "Проверь API-ключ.",
                403: "Нет доступа.",
                429: "Лимит запросов или баланс API.",
                404: "Модель недоступна.",
                400: "Проверь модель и формат запроса.",
            }.get(r.status_code, "Сервис недоступен.")
            raise StopTask("OpenAI " + str(r.status_code) + ": " + msg)
        return r.content if route == "audio/speech" else r.json()
    except (requests.RequestException, ValueError) as exc:
        raise StopTask("Нет ответа OpenAI. Проверь подключение.") from exc


def speak(key, text, voice, speed=1.0):
    return api(
        key,
        "audio/speech",
        json={
            "model": "gpt-4o-mini-tts",
            "voice": voice,
            "input": text,
            "response_format": "mp3",
            **({"speed": max(0.25, min(4.0, float(speed)))} if speed and float(speed) != 1.0 else {}),
            "instructions": "Говори естественно, спокойно и выразительно. На русском языке произноси слова без иностранного акцента.",
        },
    )


def transcribe(key, part, language="ru"):
    ext = {
        "audio/wav": "wav",
        "audio/mpeg": "mp3",
        "audio/ogg": "ogg",
        "audio/mp4": "m4a",
        "audio/webm": "webm",
    }.get(part.mime_type)
    data, mime = part.data, part.mime_type
    if ext is None:
        data, ext, mime = audio_io.to_wav16k(data), "wav", "audio/wav"
    return (
        api(
            key,
            "audio/transcriptions",
            files={"file": ("utterance." + ext, data, mime)},
            data={"model": "gpt-4o-mini-transcribe", "language": (language or "ru")[:2]},
        )
        .get("text", "")
        .strip()
    )


def schema(fn):
    props = {
        k: {"type": "integer" if v.annotation is int else "string"}
        for k, v in inspect.signature(fn).parameters.items()
    }
    return {
        "type": "function",
        "function": {
            "name": fn.__name__,
            "description": fn.__doc__,
            "parameters": {
                "type": "object",
                "properties": props,
                "required": list(props),
                "additionalProperties": False,
            },
        },
    }


def chat(key, model, instruction, payload, history, tools, enabled):
    if isinstance(payload, list):
        if any(getattr(p, "inline_data", None) for p in payload):
            raise StopTask(
                "Изображения и PDF доступны в режиме Gemini. Для этого сервиса выбери текст или DOCX."
            )
        payload = "\n".join(p if isinstance(p, str) else p.text for p in payload)
    user = {"role": "user", "content": payload}
    mode = tools.cfg.get("provider")
    if mode == net.CLAUDE:
        return net.claude(
            key,
            model,
            instruction,
            user,
            history,
            tools,
            enabled,
            [schema(f)["function"] for f in tools.registry.values()],
        )
    messages = [{"role": "system", "content": instruction}, *history, user]
    body = {"model": model, "messages": messages, "store": False}
    if mode == net.CUSTOM:
        body.pop("store")
    if enabled:
        body["tools"] = [schema(fn) for fn in tools.registry.values()]
    for _ in range(9):
        tools.check()
        if mode == net.CUSTOM:
            choice = net.post(
                net.base(tools.cfg["chat_base"]) + "/chat/completions", key, body
            )["choices"][0]
        else:
            choice = api(key, "chat/completions", json=body)["choices"][0]
        tools.check()
        msg = choice["message"]
        calls = msg.get("tool_calls") or []
        if not calls:
            answer = (msg.get("content") or "").strip()
            if not answer or choice["finish_reason"] != "stop":
                raise StopTask("Ответ прерван. Проверь журнал шагов.")
            return answer, [user, {"role": "assistant", "content": answer[:10000]}]
        if (
            not enabled
            or choice["finish_reason"] != "tool_calls"
            or len(calls) + len(tools.seen) > 8
        ):
            raise StopTask("Некорректный или слишком длинный план.")
        messages.append(
            {"role": "assistant", "content": msg.get("content"), "tool_calls": calls}
        )
        for call in calls:
            fn = call["function"]
            try:
                args = json.loads(fn["arguments"])
            except ValueError:
                raise StopTask("Неверные параметры действия.")
            result = tools.run(fn["name"], args)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": json.dumps(result, ensure_ascii=False),
                }
            )
    raise StopTask("Лимит шагов.")
