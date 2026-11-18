"""Telegram front end for the Blood Warriors bot (temporary stand-in for WhatsApp).

Runs the same conversation as backend/whatsapp_bot.py, but messages travel through Telegram's
official Bot API. It polls Telegram, so no ngrok or webhook is needed.

Each person first taps "Share my phone number". Telegram then sends their verified number, and
the bot treats them as "whatsapp:+<number>". Everything that needs a phone number (donor
records, "use this number", WHATSAPP_VOLUNTEERS) therefore works unchanged.

Run from the repository root:
    backend/.venv/bin/python telegram-bot/bot.py
Needs TELEGRAM_BOT_TOKEN in backend/.env (from @BotFather).
"""

import json
import logging
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend import main, whatsapp_bot  # noqa: E402  (main loads backend/.env)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("telegram-bot")
logging.getLogger("uvicorn.error").handlers = logging.getLogger().handlers

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
if not TOKEN:
    sys.exit("Set TELEGRAM_BOT_TOKEN in backend/.env (create a bot with @BotFather on Telegram).")
API = f"https://api.telegram.org/bot{TOKEN}"
FILE_API = f"https://api.telegram.org/file/bot{TOKEN}"
MEDIA_PREFIX = "tg:"
MAX_TELEGRAM_CHARS = 4000  # Telegram's limit is 4096

# Phone number <-> Telegram chat. Gitignored with the rest of data/: it holds real numbers.
USERS_FILE = main.DATA_DIR / "telegram_users.json"
_users_lock = threading.Lock()


def load_users() -> dict:
    try:
        data = json.loads(USERS_FILE.read_text())
    except (OSError, ValueError):
        data = {}
    # menu_of: the one message per chat whose buttons still count (see handle_button)
    return {"chat_of": {}, "phone_of": {}, "menu_of": {}, **data}


users = load_users()


def set_active_menu(chat_id, message_id) -> None:
    with _users_lock:
        users["menu_of"][str(chat_id)] = message_id
        save_users()


def save_users() -> None:
    USERS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = USERS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(users))
    tmp.replace(USERS_FILE)


def telegram(method: str, http_timeout: float = 20, **params) -> dict:
    response = requests.post(f"{API}/{method}", json=params, timeout=http_timeout)
    data = response.json()
    if not data.get("ok"):
        log.warning("Telegram %s failed: %s", method, data.get("description"))
    return data


# ---------------------------------------------------------------------------
# What the bot needs: send and fetch_media
# ---------------------------------------------------------------------------

def send(to: str, text: str) -> None:
    with _users_lock:
        chat_id = users["chat_of"].get(to)
    if chat_id is None:
        # Donors and volunteers only get messages once they have opened the Telegram bot.
        log.info("No Telegram chat for a recipient yet; message not sent")
        return
    parts = whatsapp_bot.split_message(text, MAX_TELEGRAM_CHARS)
    for i, part in enumerate(parts):
        buttons = option_buttons(part) if i == len(parts) - 1 else []
        if buttons:
            markup = {"inline_keyboard": buttons}
        elif part.startswith(LOCATION_PROMPTS):
            markup = LOCATION_KEYBOARD
        else:
            markup = {"remove_keyboard": True}
        sent = telegram("sendMessage", chat_id=chat_id, text=part, reply_markup=markup)
        if buttons and sent.get("ok"):
            set_active_menu(chat_id, sent["result"]["message_id"])


# When the bot asks where someone is, offer Telegram's own "send my location" button
# (phone app only; on desktop people type a city or pincode instead).
LOCATION_PROMPTS = tuple(texts["ask_location"] for texts in whatsapp_bot.TEXT.values())
LOCATION_KEYBOARD = {"keyboard": [[{"text": "📍 Send my location", "request_location": True}]],
                     "resize_keyboard": True, "one_time_keyboard": True}


OPTION_LINE = re.compile(r"^\s*(\d{1,2})[.)]\s+(.+?)\s*$")


def option_buttons(text: str) -> list[list[dict]]:
    """Numbered menu lines ("1. Yes") become tap buttons that send the number back,
    exactly as if the person had typed it."""
    return [[{"text": f"{m.group(1)}. {m.group(2)}"[:60], "callback_data": m.group(1)}]
            for m in map(OPTION_LINE.match, text.splitlines()) if m]


def fetch_media(url: str) -> bytes:
    if not url.startswith(MEDIA_PREFIX):
        raise ValueError("Media did not come from Telegram")
    info = telegram("getFile", file_id=url.removeprefix(MEDIA_PREFIX)).get("result") or {}
    if int(info.get("file_size") or 0) > whatsapp_bot.MAX_MEDIA_BYTES:
        raise ValueError("Media is too large")
    response = requests.get(f"{FILE_API}/{info['file_path']}", timeout=30)
    response.raise_for_status()
    if len(response.content) > whatsapp_bot.MAX_MEDIA_BYTES:
        raise ValueError("Media is too large")
    return response.content


bot = whatsapp_bot.Bot(
    whatsapp_bot.BotServices(
        send=send,
        fetch_media=fetch_media,
        read_document=main.bot_read_document,
        transcribe=main.bot_transcribe,
        extract_fields=main.bot_extract_fields,
        answer=main.bot_answer,
        find_appointments=main.bot_find_appointments,
        record_response=main.bot_record_response,
        forget_responses=main.bot_forget_responses,
        find_account=main.bot_find_account,
        find_profile=main.bot_profiles.find,
        save_profile=main.bot_profiles.save,
        delete_profiles=main.bot_profiles.delete,
        on_saved=main.notify_matching_donors,
        volunteers=tuple(v.strip() for v in os.getenv("WHATSAPP_VOLUNTEERS", "").split(",") if v.strip()),
        helpline=main.BLOOD_WARRIORS_CONTACT["phone"],
    ),
    whatsapp_bot.BotStore(main.DATA_DIR / "telegram_bot.json"),
)


# ---------------------------------------------------------------------------
# Incoming messages
# ---------------------------------------------------------------------------

def ask_for_phone(chat_id: int) -> None:
    telegram(
        "sendMessage", chat_id=chat_id,
        text=("Welcome to Blood Warriors. Please tap the button below to share your phone number, "
              "so volunteers can reach you.\n\n"
              "नमस्ते! कृपया नीचे दिए बटन से अपना फ़ोन नंबर साझा करें।"),
        reply_markup={"keyboard": [[{"text": "📱 Share my phone number", "request_contact": True}]],
                      "resize_keyboard": True, "one_time_keyboard": True},
    )


def handle_button(query: dict) -> None:
    """A tap on a menu button: show the choice in the chat, then treat it as a typed number.

    Only the latest menu counts. A second tap on the same menu, or a tap on an older one,
    would otherwise be read as the answer to whatever question came next."""
    message = query.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id")
    with _users_lock:
        sender = users["phone_of"].get(str(chat_id))
        active = users["menu_of"].get(str(chat_id))
    if not sender:
        ask_for_phone(chat_id)
        return
    if message.get("message_id") != active:
        if (message.get("reply_markup") or {}).get("inline_keyboard"):
            telegram("editMessageReplyMarkup", chat_id=chat_id, message_id=message.get("message_id"),
                     reply_markup={"inline_keyboard": []})
        return
    set_active_menu(chat_id, None)
    choice = query.get("data", "")
    label = next((b["text"] for row in (message.get("reply_markup") or {}).get("inline_keyboard", [])
                  for b in row if b.get("callback_data") == choice), choice)
    # Remove the buttons so an old menu cannot be tapped again, and show what was picked.
    telegram("editMessageText", chat_id=chat_id, message_id=message.get("message_id"),
             text=f"{message.get('text', '')}\n\n➡️ {label}")
    bot.handle_message(sender, choice, message_id=f"tgq:{query['id']}")


def handle_update(update: dict) -> None:
    if update.get("callback_query"):
        handle_button(update["callback_query"])
        return
    message = update.get("message") or {}
    chat = message.get("chat") or {}
    if chat.get("type") != "private":
        return  # groups and channels: the bot only talks one to one
    chat_id = chat["id"]
    from_id = (message.get("from") or {}).get("id")

    contact = message.get("contact")
    if contact:
        if contact.get("user_id") != from_id:
            telegram("sendMessage", chat_id=chat_id, text="Please share your own number with the button.")
            ask_for_phone(chat_id)
            return
        digits = "".join(ch for ch in contact.get("phone_number", "") if ch.isdigit())
        sender = f"whatsapp:+{digits}"
        with _users_lock:
            users["chat_of"][sender] = chat_id
            users["phone_of"][str(chat_id)] = sender
            save_users()
        bot.handle_message(sender, "", message_id=f"tg:{chat_id}:{message.get('message_id')}")
        return

    with _users_lock:
        sender = users["phone_of"].get(str(chat_id))
    if not sender:
        ask_for_phone(chat_id)
        return

    text = message.get("text") or message.get("caption") or ""
    if text.startswith("/start"):
        text = "menu"
    media_url = media_type = latitude = longitude = ""
    if message.get("photo"):
        media_url = MEDIA_PREFIX + message["photo"][-1]["file_id"]  # last one is the largest
        media_type = "image/jpeg"
    elif message.get("document"):
        media_url = MEDIA_PREFIX + message["document"]["file_id"]
        media_type = message["document"].get("mime_type", "")
    elif message.get("voice") or message.get("audio"):
        audio = message.get("voice") or message.get("audio")
        media_url = MEDIA_PREFIX + audio["file_id"]
        media_type = audio.get("mime_type", "audio/ogg")
    elif message.get("location"):
        latitude = str(message["location"]["latitude"])
        longitude = str(message["location"]["longitude"])
    elif not text:
        return  # stickers and the like: nothing the bot can act on

    set_active_menu(chat_id, None)  # they typed their answer: the menu on screen is now old
    bot.handle_message(sender, text, media_url, media_type, latitude, longitude,
                       f"tg:{chat_id}:{message.get('message_id')}")


def run_timers() -> None:
    while True:
        time.sleep(60)
        try:
            bot.tick()
        except Exception:
            log.exception("Timed follow-ups failed")


def safe_handle(update: dict) -> None:
    kind = "button" if update.get("callback_query") else next(
        (k for k in ("contact", "location", "photo", "document", "voice", "audio", "text")
         if k in (update.get("message") or {})), "other")
    log.info("Received %s", kind)  # the kind only, never the content
    try:
        handle_update(update)
    except Exception:
        log.exception("Could not handle a Telegram update")  # never log the message: it can hold patient details


def acknowledge(update: dict, chat_id: int) -> None:
    """Straight away, before the (possibly slow) reply: stop the button's spinner and show
    "typing…", so people do not tap again thinking nothing happened."""
    try:
        query = update.get("callback_query")
        if query:
            with _users_lock:
                active = users["menu_of"].get(str(chat_id))
            if (query.get("message") or {}).get("message_id") != active:
                # handle_button will ignore it too; say why instead of doing nothing
                telegram("answerCallbackQuery", callback_query_id=query["id"],
                         text="This menu is old. Please answer the latest message below.", show_alert=True)
                return
            telegram("answerCallbackQuery", callback_query_id=query["id"])
        if chat_id:
            telegram("sendChatAction", chat_id=chat_id, action="typing")
    except Exception:
        log.warning("Could not acknowledge a Telegram update")


def main_loop() -> None:
    me = telegram("getMe").get("result") or {}
    if not me:
        sys.exit("Telegram rejected TELEGRAM_BOT_TOKEN.")
    telegram("deleteWebhook")  # polling and webhooks cannot both be on
    log.info("Telegram bot @%s is running. Open https://t.me/%s and press Start.", me["username"], me["username"])
    threading.Thread(target=run_timers, daemon=True).start()

    # OCR and Gemini calls are slow, so different people are served at the same time, while
    # each chat has its own one-at-a-time queue so a person's messages stay in order.
    queues: dict[int, ThreadPoolExecutor] = {}
    acks = ThreadPoolExecutor(max_workers=4)
    offset = 0
    while True:
        try:
            updates = telegram("getUpdates", http_timeout=50, timeout=40, offset=offset,
                               allowed_updates=["message", "callback_query"]).get("result") or []
        except (requests.RequestException, ValueError):
            log.warning("Could not reach Telegram; retrying")
            time.sleep(5)
            continue
        for update in updates:
            offset = update["update_id"] + 1
            message = update.get("message") or (update.get("callback_query") or {}).get("message") or {}
            chat_id = (message.get("chat") or {}).get("id", 0)
            acks.submit(acknowledge, update, chat_id)
            if chat_id not in queues:
                queues[chat_id] = ThreadPoolExecutor(max_workers=1)
            queues[chat_id].submit(safe_handle, update)


if __name__ == "__main__":
    main_loop()
