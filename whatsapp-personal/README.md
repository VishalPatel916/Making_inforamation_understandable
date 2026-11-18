# WhatsApp bot on a personal number

The same Blood Warriors conversation as the Twilio/Meta bot (`backend/whatsapp_bot.py`), but
on an ordinary WhatsApp number. You link the number by scanning a QR code, the same way you
log into WhatsApp Web. You don't need Twilio, a Meta business account, ngrok or templates.

It uses [whatsapp-web.js](https://wwebjs.dev), which is **unofficial** and against WhatsApp's
terms, so there is a small chance the number gets banned. Use a spare number, not your own.
To keep that chance low, the bridge:

- only replies: it never writes to someone who has not messaged it first. This means donor
  and volunteer alerts only reach people who have messaged the bot before.
- can be limited to a few numbers with `WHATSAPP_ALLOWED`. It ignores everyone else.
- shows "typing…" and waits 1–3 seconds before each message.
- ignores groups and status updates.

## How it looks

- Every numbered menu ("1. Yes / 2. No") arrives as a **tap-to-choose poll**, like the
  buttons in the Telegram bot. A tap counts as typing that number, so typing still works.
  Only the newest poll counts, and only its first tap, so an old menu can't answer a later
  question by accident. The poll's wording comes from the bot's own text, in English, Hindi
  or Telugu (`format.js`).
- Text around a menu (a summary, a checklist, "Or type it") comes as a separate message just
  before the poll.
- No emojis: they are removed from everything the bot sends on WhatsApp, including the
  shared action card. The website and Telegram keep them.
- Summaries are clean cards: a bold heading, then `Blood group: *B+*` lines with bold values.
- The first message is a welcome card image (`assets/welcome.png`: the logo, "Blood
  Warriors" and a tagline in English, Hindi and Telugu) with a short welcome as its caption,
  followed by a language poll. To change the card, edit `assets/welcome-card.html` and run
  `node whatsapp-personal/make-welcome.js`.
- Summaries, the action card and new requests for volunteers sit behind WhatsApp's quote
  bar (`> `) with a bold title, so they read as cards. Volunteers see **APPROVE P1** /
  **REJECT P1** in bold.
- When the bot asks where someone is, it sends numbered steps for sharing a location (in
  their language, with the iPhone **+** button mentioned too) and a poll of the cities with
  the most hospitals in `backend/hospitals.csv`. One tap on a city is enough. A pasted
  Google Maps or OpenStreetMap link also counts as a shared location, including short
  `maps.app.goo.gl` links (the bridge follows those to Google to read the coordinates).
- Lists use • bullets, and the bot shows "typing…" before each reply.

For a professional look, set up the bot number's own profile on the phone: name it
**Blood Warriors**, add the logo as the profile photo, and write a short "About". If you
install the free **WhatsApp Business** app on that number instead of WhatsApp, the bot also
gets a business profile (description, address, hours, website), and the bridge works the
same way.

## Setup

1. Add these to `backend/.env`:

   ```text
   WHATSAPP_BRIDGE_URL=http://127.0.0.1:3001
   WHATSAPP_BRIDGE_SECRET=<any random text, 16+ characters>
   WHATSAPP_ALLOWED=919876543210          # optional: only these numbers get answers
   WHATSAPP_VOLUNTEERS=whatsapp:+91XXXXXXXXXX
   ```

   When `WHATSAPP_BRIDGE_URL` and `WHATSAPP_BRIDGE_SECRET` are both set, the bot uses the
   bridge and ignores the `TWILIO_*` and `META_*` settings.

2. Install (once; it also downloads a headless Chrome):

   ```bash
   cd whatsapp-personal && npm install
   ```

3. Start the backend, then the bridge in a second terminal:

   ```bash
   backend/.venv/bin/python -m uvicorn backend.main:app --port 8000
   node whatsapp-personal/bridge.js
   ```

4. The first time, the bridge prints a QR code. On the bot's phone open **WhatsApp →
   Settings → Linked devices → Link a device** and scan it. The login is saved in
   `whatsapp-personal/.wwebjs_auth/` (gitignored), so later starts don't need a scan.
   Keep this folder private: anyone who has it can use that WhatsApp account.

5. From another phone, send the bot's number "hi".

## Notes

- The backend reaches the bridge on `127.0.0.1:3001`, and the bridge reaches the backend on
  `BACKEND_URL` (default `http://127.0.0.1:8000`). Both must run on the same machine unless
  you change those settings.
- The bridge must be running for the bot to work, and the bot's phone needs internet now
  and then to stay linked.
- To log out, remove the device under **Linked devices** on the phone and delete
  `whatsapp-personal/.wwebjs_auth/`.
- People who have messaged the bot are listed in `data/whatsapp_personal_chats.json`
  (gitignored).
- Formatting tests: `cd whatsapp-personal && npm test`.
- If the QR code never appears or messages stop arriving after a WhatsApp update, raise the
  `whatsapp-web.js` version in `package.json` and run `npm install` again.
