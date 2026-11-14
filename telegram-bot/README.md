# Telegram bot (temporary stand-in for WhatsApp)

The same Blood Warriors conversation as the WhatsApp bot (`backend/whatsapp_bot.py`), over
Telegram's official Bot API. No business account, no webhook, no ngrok.

## Setup

1. In Telegram, open **@BotFather**, send `/newbot`, pick a name and a username ending in `bot`.
   Copy the token it gives you.
2. Add it to `backend/.env`:

   ```text
   TELEGRAM_BOT_TOKEN=123456789:AA...
   ```

3. From the repository root:

   ```bash
   backend/.venv/bin/python telegram-bot/bot.py
   ```

   It prints the bot's link (`https://t.me/<username>`). Open it and press **Start**.

## How it works

- Each person first taps **Share my phone number**. Telegram sends their verified number, and
  the bot uses it exactly like a WhatsApp number, so `WHATSAPP_VOLUNTEERS` in `backend/.env`
  also decides who is a volunteer here.
- Text, photos, documents, voice notes and locations all work. Numbered menus become tap buttons.
- The first time someone picks patient or donor, the bot asks basic and medical details (name, age,
  gender, blood group, health questions) and saves them in the Neon table `bot_profiles`
  (`backend/bot_profiles.py`). Returning people are greeted by name and not asked again. Without
  `DATABASE_URL` in `backend/.env` the details are kept only in `data/telegram_bot.json`.
- Donors and volunteers only receive alerts after they have opened the bot once.
- Conversations are kept in `data/telegram_bot.json`, and the number-to-chat list in
  `data/telegram_users.json` (both gitignored).
- It runs alongside the backend (`uvicorn`) or on its own; approved requests and donor replies
  go to the same `data/` files the website uses.
