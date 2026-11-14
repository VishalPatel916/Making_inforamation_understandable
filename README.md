# Explain & Act — Blood Warriors

A single-page app (`explain-and-act.html`) served by a FastAPI backend (`backend/main.py`).
There is no separate frontend server or build step.

## Getting Started

Create the backend virtual environment and install dependencies (Linux / macOS):

```bash
python3 -m venv backend/venv
backend/venv/bin/python -m pip install -r backend/requirements.txt
```

On Windows use `backend\venv\Scripts\python` instead of `backend/venv/bin/python`.

PDF and image OCR also need Poppler and Tesseract with the Hindi and Telugu language packs
(Debian/Ubuntu: `sudo apt install poppler-utils tesseract-ocr tesseract-ocr-hin tesseract-ocr-tel`).

Create `backend/.env`:

```text
GEMINI_API_KEY=your_api_key_here

# Neon Postgres for donor/patient accounts (/api/auth). Without it the app still runs,
# but sign-in and the donor inbox are switched off (registry donors are still alerted).
DATABASE_URL=postgresql://user:pass@ep-xxx.neon.tech/neondb?sslmode=require

# The real Blood Warriors helpline. Without it the app shows no number at all:
# call buttons say "not set up yet" and the AI never quotes a number.
CONTACT_PHONE=+91-XXXXXXXXXX
CONTACT_EMAIL=
CONTACT_WEBSITE=

# Optional: protect the volunteer screens (patient names and phone numbers) with an
# access code. Without it they are open to anyone who can reach the server.
# VOLUNTEER_TOKEN=choose-a-long-random-code
```

Start the backend:

```bash
backend/venv/bin/python -m uvicorn backend.main:app --reload --port 8000
```

Then open [http://127.0.0.1:8000/app](http://127.0.0.1:8000/app). The page talks to
the API on the same origin, so no CORS setup is needed.

## What the app does

The app opens on a sign-in page; the account decides the role. **Create account** asks
whether the person is a patient/caregiver or a blood donor. Volunteer accounts are only
created by Blood Warriors (`backend/scripts/seed_volunteer.py`) and are the only accounts
that can open the volunteer screens. Guests ("Patient information" / "Donor information")
get information only: explain, ask, eligibility and guides, but not requesting blood or the
blood request list (those endpoints return 401 without an account). English is the default;
the **EN | हि | తె** switch in the top-right corner changes the language in one click. When
login is switched off (no `DATABASE_URL`), the blood request system is open, for local
development only.

The 👤 button opens **My profile** (`PUT /api/auth/me`): name, phone, blood group, city and
address can be changed, and the password too (the current password is required). Email
and account type stay fixed. Sign out is in the same panel.

### Patient / caregiver

- **Explain this**: `/api/explain-structured` returns a summary, key points with
  calendar reminders, a checklist and an urgent banner, each linked to the sentence it came from.
  Underneath, **Full explanation** loads a longer write-up from `/api/explain` (simple
  explanation, key points, next steps, warning signs) only when the user taps it.
- **Ask a question**: `/api/platform-ask` (role `patient`) answers from the Blood Warriors
  knowledge base, with sources. If a document is attached, it is sent as `document_text`
  and the answer combines it with platform information.
- **Scan or upload**: `/api/extract-text` reads PDF, DOCX, TXT, JPG and PNG files. The text is
  kept as an attached document. **Delete document** removes it, ends the backend session
  (`DELETE /api/session/{id}`) and clears any answer built from it.
- **Follow-up questions**: `/api/chat`.
- **Request blood** (🩸 Request tab): the triage screen in patient wording. The request is
  checked for missing details (`/api/blood-requests/process-text` or `/process-file`).
  Missing or unclear details (blood group, units, hospital, city, a 10-digit mobile number,
  a date from today on) come back as a **form with one required box per field**; it is
  checked in the browser and again on the server (`/api/blood-requests/check`, no AI call,
  nothing saved). Only once every box is valid can **Send request to Blood Warriors** save
  it (`/api/blood-requests/save`, which rejects incomplete requests too).
  Donors then see it in the anonymous list; the name and phone stay with volunteers.
  Saving also **alerts every registered donor with the same blood group in the same city**
  and the Blood Warriors team (see *Blood request alerts* below); the confirmation says how
  many donors were alerted.

### Blood donor

- Eligibility checker, next-donation date calculator and a before/during/after guide.
- **Ask & Explain**: the same screens as the patient flow (sample notice, scan/upload, voice
  input, Explain this with its full explanation / Ask a question, sources, follow-up chat) with
  donor wording, a donation-camp sample notice and donor quick questions. Ask sends role
  `donor` with an optional topic (Blood Donation, Donor Eligibility, Donation Preparation,
  Blood Donation Process). Donor questions skip the patient medicine/symptom safety redirect.
- **Requests**: `/api/blood-requests`, an anonymous list (no patient names or phone numbers)
  with how many donors have accepted each one. **✋ I can donate** asks for name, phone and
  blood group (with a red-cell match check and consent) and calls
  `POST /api/blood-requests/{id}/accept`, which appends to `data/request_responses.csv`.
  Requests whose date has passed are hidden unless the donor taps **Show past requests**,
  and can't be accepted.
- **Blood requests for you** (Home): donors sign in or create an account
  (`/api/auth/register` with blood group and city, `/api/auth/login`). The inbox
  (`GET /api/donor/notifications`) lists requests for their group in their city with the
  hospital and need (never the patient's name or phone). **I can donate** / **Not this time**
  call `POST /api/donor/notifications/{id}/respond`; accepting also adds them to
  `request_responses.csv`, so the public count and volunteer list include them. A donor who
  declined can still accept later. The Home tab shows a badge with unanswered requests.
- Eligibility rules follow the NBTC Guidelines for Blood Donor Selection (2017): 18-65 years,
  at least 45 kg, hemoglobin at least 12.5 g/dL, 90 / 120 days between donations (men / women),
  12 months after a tattoo or piercing. The blood bank doctor makes the final decision.

### Voice assistant (all roles)

The 🎙 button opens a side panel. Tap the mic, speak (English, Hindi or Telugu), tap again;
or type. `/api/voice-agent` sends the recording (16 kHz WAV) and what is on screen to Gemini,
which returns a reply plus app actions: open a screen, switch language or role, explain,
ask the knowledge base, follow-up questions, calendar reminder, donor eligibility and
next-donation date, request filters, and (volunteers) triage analysis and database filters.
It can never save, send, broadcast or call: the server drops any action outside a fixed
list per role. Replies are only read aloud when the user taps **Listen** on a reply or turns
on **Read replies aloud** (off by default). Recordings are not stored.

### Blood Warriors volunteer (coordinator)

- **Triage**: paste a WhatsApp message or upload a prescription or screenshot.
  `/api/blood-requests/process-text` or `/process-file` extracts the request fields,
  flags missing details with follow-up questions, and builds an action card with a
  WhatsApp broadcast in English, Hindi or Telugu. The card shows `PREVIEW` as its ID until
  the request is saved. **Save** (`/api/blood-requests/save`) only accepts complete requests
  (blood group, units, hospital, contact and a real date) and assigns the next `REQ-` ID.
- **Database**: `/api/blood-requests/records` lists full records (filter by blood group,
  urgency and city), each with the donors who accepted it (name, group, phone). **Action
  Card** opens a card for any record in any of the three languages
  (`/api/blood-requests/action-card`).
- **Donate** (🚨): the request list, so volunteers can accept a request as a donor too.
- **Request tracking** (Database screen): each request shows its status (`New`, `Donors
  notified`, `No donors found`, `Donor accepted`, `Fulfilled`, `Closed`), a 🔔 New badge for
  the first 24 hours, and the donors alerted with their reply, plus 📞 call and 💬 WhatsApp
  links (a prefilled message without the patient's contact). **Mark fulfilled** / **Close** /
  **Reopen** call `POST /api/blood-requests/{id}/status`; **Alert matching donors**
  (`POST /api/blood-requests/{id}/notify`) alerts donors who were not alerted yet (older
  requests, or donors who signed up later). The screen refreshes every 30 seconds.

### Blood request alerts

When a complete request is saved, `backend/notifications.py` matches donors by **exact blood
group** and **city** (case-insensitive, with aliases such as Bangalore/Bengaluru and
New/South/North Delhi → Delhi) from two sources:

- the donor registry `data/donors.csv` (seeded from `donor_side.csv`; only donors with
  `Data_Sharing_Consent = Yes`), and
- donor accounts in Neon (`users.city`, added automatically to existing databases).

The same person (same phone or email) is alerted once. A registry donor who later signs up
with the same phone or email sees their alerts in the app. If the database is unreachable,
registry donors are still alerted and the request is still saved. Fulfilled or closed
requests disappear from the donor list and can no longer be accepted.

The volunteer endpoints (`/records`, `/{id}`, and action cards built from a saved ID) show
patient names and phone numbers. They are open for now; set `VOLUNTEER_TOKEN` to require an
access code (the page asks for it). Saving and
accepting are limited per device (`SAVE_LIMIT_PER_HOUR`, `ACCEPT_LIMIT_PER_HOUR`).

Other endpoints: `/api/contact` (helpline; `configured` is false when no number is set),
`/api/knowledge/status` (RAG index status), `/health`.

## Data

With `DATABASE_URL` set, everything is stored in the shared **Neon database**, so every
server (each teammate's laptop, a deployed server, the WhatsApp bot) sees the same data
(`backend/db.py`):

| Table | Holds |
| --- | --- |
| `users` | accounts (patients, donors, volunteers) |
| `blood_requests` | every blood request; `REQ-` numbers are assigned by the database |
| `donor_notifications` | one row per donor alerted for a request, with their reply |
| `request_responses` | donors who said "I can donate" |
| `request_status` | every status change per request (audit trail) |

The first time a server finds `blood_requests` empty, it copies in the CSV data from
`data/` (or the sample `patient_side.csv`). To copy a laptop's local requests into the
shared database later, run `backend\.venv\Scripts\python backend\scripts\import_csv_to_db.py`
(rows already in the database are skipped).

Still files: `data/donors.csv` (the donor registry, a copy of the sample `donor_side.csv`)
and `data/whatsapp_bot.json` (the bot's conversations).

**Without `DATABASE_URL`** (local testing only) the same data goes to CSV files in `data/`
(git-ignored): `patient_requests.csv`, `request_responses.csv`, `donor_notifications.csv`,
`request_status.csv`. `BLOOD_DATA_STORE=csv` or `=db` forces one or the other. The tests use
CSV by default; `TEST_STORE=db` runs them all against an in-memory SQL database instead.

Dates are stored as `YYYY-MM-DD` ("tomorrow", "Friday" and "24/10" are converted when a
request is read). Malformed rows are skipped and logged instead of breaking the lists.

## Knowledge base

See `backend/knowledge/README.md`. Rebuild the search index after changing documents:

```bash
cd backend && ./venv/bin/python -m rag.ingest
./venv/bin/python -m rag.evaluate     # retrieval check, exits 1 if a case fails
```

Passages less similar than `RAG_MIN_SIMILARITY` (default 0.58) to a question are not used,
so unrelated questions get "the platform has no information on this" instead of random
passages.

## Tests

Offline tests (no Gemini calls, temporary data only):

```bash
cd backend
./venv/bin/python -m pip install -r requirements-dev.txt
./venv/bin/python -m pytest tests
```

`backend/scripts/ocr_demo.py image.jpg` runs the OCR on an image by hand (it calls Gemini).

## WhatsApp bot (demo)

Patients, donors and volunteers can use Blood Warriors from WhatsApp, in English, Hindi or
Telugu, by text, photo, PDF or voice note. The demo uses the free Twilio WhatsApp Sandbox, so
no business account is needed. The code is in `backend/whatsapp_bot.py`.

Setup:

1. In the Twilio console open **Messaging → Try it out → Send a WhatsApp message**. From each
   demo phone, send the `join <code>` message shown there to the sandbox number.
2. Add these to `backend/.env`:

   ```text
   TWILIO_ACCOUNT_SID=...
   TWILIO_AUTH_TOKEN=...
   TWILIO_WHATSAPP_FROM=whatsapp:+<sandbox number>
   WHATSAPP_VOLUNTEERS=whatsapp:+91XXXXXXXXXX
   WHATSAPP_WEBHOOK_URL=https://<your-ngrok-url>/whatsapp
   ```

   `WHATSAPP_VOLUNTEERS` is a comma-separated list. Those numbers receive requests to approve.
3. Start the backend and a tunnel:

   ```bash
   backend/.venv/bin/python -m uvicorn backend.main:app --port 8000
   ngrok http 8000
   ```

4. In the sandbox settings set **When a message comes in** to the same `/whatsapp` URL, method
   **POST**. Restart the backend whenever the ngrok URL changes.

New Twilio trial accounts cannot reply from the sandbox (error 21654, "ContentSid Required").
In that case use Meta's WhatsApp Cloud API instead. It is free, needs no card, and its test
number can chat with up to 5 phone numbers. When the `META_*` settings below are set, the bot
sends and receives through Meta and ignores the Twilio ones.

1. On developers.facebook.com create an app of type **Business** and add **WhatsApp**.
2. In **WhatsApp → API Setup**, add each demo phone under **To** and confirm it with the code
   WhatsApp sends.
3. Add these to `backend/.env`:

   ```text
   META_WHATSAPP_TOKEN=...      # API Setup: access token (the temporary one lasts 24 hours)
   META_PHONE_NUMBER_ID=...     # API Setup: Phone number ID, not the phone number
   META_APP_SECRET=...          # App settings → Basic → App secret
   META_VERIFY_TOKEN=...        # any random text, typed again in step 4
   WHATSAPP_VOLUNTEERS=whatsapp:+91XXXXXXXXXX
   ```

4. In **WhatsApp → Configuration → Webhook** set the callback URL to
   `https://<your-ngrok-url>/whatsapp/meta` and the verify token to `META_VERIFY_TOKEN`, then
   subscribe to the **messages** field.
5. From each demo phone, message the test number first. Meta only allows replies within 24 hours
   of someone's last message, so donors and volunteers who never wrote get no alerts.

The bot's first question is whether someone is a patient or a donor. It then asks for their
location, either shared from WhatsApp or as a typed city or pincode, and names the nearest
hospital from `backend/hospitals.csv`. Patients can pick that hospital for their request and
can have a report explained. Donors get alerts for hospitals within 50 km.

`backend/hospitals.csv` is a **placeholder**: it holds the hospitals named in the sample
`patient_side.csv`, with coordinates from OpenStreetMap (`Location_Precision` is `city` where
only the city centre was usable). Replace it with Blood Warriors' real partner hospitals
before showing it to anyone as "our network".

Volunteers reply to the bot with:

| Message | What it does |
| --- | --- |
| `APPROVE P1` | Saves the request, sends the family an action card, alerts matching donors |
| `REJECT P1` | Tells the family the request could not be confirmed |
| `DONATED 9876543210` | Records a donation and starts that donor's waiting period |
| `CLOSE REQ-10101` | Closes a request and stops alerts |

Donor alerts go out in up to 3 waves, 15 minutes apart, to 3 donors per unit needed: same blood
group first, then the closest. They stop once enough donors say yes. If nobody approves a request
within 30 minutes, volunteers get a reminder and the family gets the helpline (`CONTACT_PHONE`).

Anyone can type `menu`, `help`, `language`, `status`, `done` (blood arranged), `stop` or
`delete` (removes their details from the bot). Conversations and donors are stored in
`data/whatsapp_bot.json`, which is gitignored because it holds real phone numbers.

Demo limits: sandbox testers re-join after about 72 hours, the sandbox can only message someone
within 24 hours of their last message (so ask demo donors to message the bot first), and replies
are text only. Messages pass through Twilio, ngrok and Gemini, so use invented patient details.
