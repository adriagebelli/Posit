import os
from datetime import datetime
from zoneinfo import ZoneInfo
import requests
from src.config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID

BASE_URL = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}"
OFFSET_FILE = ".telegram_offset"
MADRID_TZ = ZoneInfo("Europe/Madrid")
MAX_TELEGRAM_CHARS = 3900


def _split_message(text: str, limit: int = MAX_TELEGRAM_CHARS) -> list[str]:
    if len(text) <= limit:
        return [text]

    chunks = []
    remaining = text
    while len(remaining) > limit:
        cut = remaining.rfind("\n\n", 0, limit)
        if cut == -1:
            cut = remaining.rfind("\n", 0, limit)
        if cut == -1:
            cut = remaining.rfind(" ", 0, limit)
        if cut <= 0:
            cut = limit

        chunks.append(remaining[:cut].strip())
        remaining = remaining[cut:].strip()

    if remaining:
        chunks.append(remaining)
    return chunks


def send_message(text: str):
    url = f"{BASE_URL}/sendMessage"
    last_response = None
    for part in _split_message(text):
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": part,
        }
        response = requests.post(url, json=payload, timeout=30)
        response.raise_for_status()
        last_response = response.json()
    return last_response


def _get_saved_offset() -> int:
    if os.path.exists(OFFSET_FILE):
        try:
            with open(OFFSET_FILE, "r", encoding="utf-8") as f:
                return int(f.read().strip())
        except ValueError:
            return 0
    return 0


def _save_offset(offset: int):
    with open(OFFSET_FILE, "w", encoding="utf-8") as f:
        f.write(str(offset))


def confirm_updates(next_offset: int):
    """Marca els missatges com a consumits als servidors de Telegram."""
    if not next_offset:
        return
    url = f"{BASE_URL}/getUpdates"
    response = requests.get(
        url,
        params={"offset": next_offset, "timeout": 0},
        timeout=30,
    )
    response.raise_for_status()
    _save_offset(next_offset)


def _fetch_raw_updates(timeout: int = 5) -> list[dict]:
    offset = _get_saved_offset()
    url = f"{BASE_URL}/getUpdates"
    params = {"timeout": timeout}
    if offset > 0:
        params["offset"] = offset
    response = requests.get(url, params=params, timeout=timeout + 25)
    response.raise_for_status()
    return response.json().get("result", [])


def _download_telegram_file(file_id: str, output_filename: str) -> str:
    file_info_url = f"{BASE_URL}/getFile"
    r = requests.get(file_info_url, params={"file_id": file_id}, timeout=30)
    r.raise_for_status()
    file_path_in_telegram = r.json()["result"]["file_path"]

    download_url = f"https://api.telegram.org/file/bot{TELEGRAM_BOT_TOKEN}/{file_path_in_telegram}"
    file_res = requests.get(download_url, timeout=60)
    file_res.raise_for_status()

    with open(output_filename, "wb") as f:
        f.write(file_res.content)

    return output_filename


def get_unprocessed_updates() -> dict | None:
    """
    Recull TOTS els textos i notes de veu pendents de l'usuari en ordre cronològic.
    No confirma l'offset fins que main.py cridi confirm_updates().
    """
    results = _fetch_raw_updates(timeout=5)
    if not results:
        return None

    max_update_id = max(u["update_id"] for u in results)
    items = []
    voice_index = 0

    for update in results:
        message = update.get("message", {})
        chat_id = str(message.get("chat", {}).get("id", ""))
        if chat_id != str(TELEGRAM_CHAT_ID):
            continue

        ts = message.get("date")
        time_str = (
            datetime.fromtimestamp(ts, tz=MADRID_TZ).strftime("%H:%M")
            if ts
            else "Sense hora"
        )

        if "voice" in message:
            file_id = message["voice"]["file_id"]
            file_path = _download_telegram_file(file_id, f"voice_{voice_index}.ogg")
            voice_index += 1
            items.append(
                {
                    "type": "voice",
                    "path": file_path,
                    "timestamp": ts,
                    "time_str": time_str,
                }
            )
        elif "text" in message and message["text"].strip():
            items.append(
                {
                    "type": "text",
                    "content": message["text"].strip(),
                    "timestamp": ts,
                    "time_str": time_str,
                }
            )

    if not items:
        confirm_updates(max_update_id + 1)
        return None

    timestamps = [i["timestamp"] for i in items if i.get("timestamp")]
    return {
        "items": items,
        "last_timestamp": max(timestamps) if timestamps else None,
        "next_offset": max_update_id + 1,
    }


def check_evening_response(since_hour: int = 21, since_minute: int = 50) -> dict:
    """
    Comprova SENSE consumir l'offset si hi ha resposta nocturna avui (després de les 21:50 h)
    i quantes notes diürnes s'han enviat abans.
    """
    results = _fetch_raw_updates(timeout=0)
    now = datetime.now(MADRID_TZ)
    cutoff = now.replace(hour=since_hour, minute=since_minute, second=0, microsecond=0)

    has_evening = False
    day_notes_count = 0

    for update in results:
        message = update.get("message", {})
        chat_id = str(message.get("chat", {}).get("id", ""))
        if chat_id != str(TELEGRAM_CHAT_ID):
            continue
        if "text" not in message and "voice" not in message:
            continue

        ts = message.get("date")
        if not ts:
            continue
        msg_dt = datetime.fromtimestamp(ts, tz=MADRID_TZ)
        if msg_dt.date() == now.date():
            day_notes_count += 1
        if msg_dt >= cutoff:
            has_evening = True

    return {
        "has_evening_response": has_evening,
        "day_notes_count": day_notes_count,
    }
