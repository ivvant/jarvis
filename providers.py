"""Separate GPT-compatible, Claude Messages and speech adapters. Only explicit HTTPS destinations."""

import json, re
from urllib.parse import urlsplit
import requests
from desktop import StopTask

CLAUDE = "Claude"
CUSTOM = "Свой API"
CHATGPT = "ChatGPT (веб)"
ELEVEN = "ElevenLabs"
TTS = "Свой TTS"
CHAT_URL = "https://openrouter.ai/api/v1"
VOICE_URL = "https://api.openai.com/v1"
MODEL = "openai/gpt-4.1-mini"
CLAUDE_MODEL = "claude-sonnet-4-6"


LOCAL_HTTP = re.compile(r"http://(?:localhost|127\.0\.0\.1)(?::[0-9]{1,5})?(?:/[A-Za-z0-9_.~-]+)*")


def is_local(url):
    """Локальный сервер (Ollama, LM Studio): http://localhost:11434/v1 — ключ не обязателен."""
    return bool(LOCAL_HTTP.fullmatch((url or "").strip().rstrip("/")))


def base(value):
    raw = value.strip().rstrip("/")
    if (
        len(raw) > 380
        or not (
            re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?(?:/[A-Za-z0-9_.~-]+)*", raw)
            or LOCAL_HTTP.fullmatch(raw)
        )
        or any(p in [".", ".."] for p in raw.split("/"))
    ):
        raise ValueError(
            "Укажи базовый HTTPS URL без параметров, ключа и конечного метода."
        )
    u = urlsplit(raw)
    if (
        not u.hostname
        or u.port == 0
        or u.path.endswith(("/audio/speech", "/chat/completions"))
    ):
        raise ValueError("Нужен адрес до /chat/completions или /audio/speech.")
    return raw


def binding(vault, slot, url):
    item = vault.get(slot)
    if isinstance(item, dict) and item.get("base") == base(url):
        return item.get("key", "")
    return ""


def save_binding(vault, slot, url, new):
    endpoint = base(url)
    if new.strip():
        vault[slot] = {"base": endpoint, "key": new.strip()}
    elif not binding(vault, slot, endpoint):
        vault.pop(slot, None)


def post(url, key, body, kind="chat"):
    if not key and is_local(url.rsplit("/", 2)[0]):
        key = "local"
    if not key:
        raise StopTask("Нет ключа для выбранного сервиса. Проверь настройки API.")
    headers = {"Authorization": "Bearer " + key}
    if kind == "claude":
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    if kind == "eleven":
        headers = {"xi-api-key": key, "Accept": "audio/mpeg"}
    try:
        with requests.Session() as client:
            client.trust_env = False
            r = client.post(
                url, headers=headers, json=body, allow_redirects=False, timeout=(8, 75)
            )
            if r.status_code != 200:
                why = {
                    401: "Ключ отклонён.",
                    403: "Нет доступа.",
                    404: "Проверь адрес и модель.",
                    429: "Квота или частота запросов.",
                    400: "Проверь модель и поддержку инструментов.",
                    422: "Проверь формат запроса.",
                }.get(r.status_code, "Проверь адрес и доступность сервиса.")
                raise StopTask(f"API {r.status_code}: {why}")
            if kind in ("speech", "eleven"):
                if len(r.content) < 4 or not (
                    r.content.startswith(b"ID3")
                    or (r.content[0] == 255 and r.content[1] & 224 == 224)
                ):
                    raise StopTask("Озвучка должна вернуть MP3.")
                return r.content
            return r.json()
    except (ValueError, requests.RequestException, UnicodeError) as exc:
        raise StopTask("API недоступен или ответ не соответствует формату.") from exc


def speech(kind, cfg, vault, text):
    if kind == ELEVEN:
        voice = cfg.get("eleven_voice", "")
        if not re.fullmatch(r"[\w-]{1,90}", voice, re.ASCII):
            raise StopTask("Укажи Voice ID ElevenLabs.")
        return post(
            "https://api.elevenlabs.io/v1/text-to-speech/" + voice,
            vault.get("eleven", ""),
            {
                "text": text,
                "model_id": cfg.get("eleven_model", "eleven_multilingual_v2"),
            },
            "eleven",
        )
    url = base(cfg.get("voice_base", VOICE_URL))
    return post(
        url + "/audio/speech",
        binding(vault, "voice_api", url),
        {
            "model": cfg["voice_model"],
            "input": text,
            "voice": cfg["voice_name"],
            "response_format": "mp3",
        },
        "speech",
    )


def claude(key, model, system, user, history, tools, enabled, schemas):
    turns = [*history, user]
    body = {"model": model, "max_tokens": 4096, "system": system, "messages": turns}
    if enabled:
        body["tools"] = [
            {
                "name": f["name"],
                "description": f["description"],
                "input_schema": f["parameters"],
            }
            for f in schemas
        ]
    for _ in range(9):
        tools.check()
        data = post("https://api.anthropic.com/v1/messages", key, body, "claude")
        tools.check()
        blocks = data["content"]
        calls = [b for b in blocks if b["type"] == "tool_use"]
        if not calls:
            answer = "\n".join(b["text"] for b in blocks if b["type"] == "text").strip()
            if not answer or data.get("stop_reason") != "end_turn":
                raise StopTask("Claude не завершил ответ. Проверь журнал.")
            return answer, [user, {"role": "assistant", "content": answer[:10000]}]
        if (
            not enabled
            or data.get("stop_reason") != "tool_use"
            or len(calls) + len(tools.seen) > 8
        ):
            raise StopTask("Недопустимый план Claude.")
        turns.append({"role": "assistant", "content": blocks})
        results = []
        for call in calls:
            output = tools.run(call["name"], call["input"])
            results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": call["id"],
                    "content": json.dumps(output, ensure_ascii=False),
                }
            )
        turns.append({"role": "user", "content": results})
    raise StopTask("Лимит действий.")
