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

The user picks a language (English, Hindi, Telugu) and one of three roles.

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
  checked for missing details (`/api/blood-requests/process-text` or `/process-file`) and,
  once complete, **Send request to Blood Warriors** saves it (`/api/blood-requests/save`).
  Donors then see it in the anonymous list; the name and phone stay with volunteers.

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

The volunteer endpoints (`/records`, `/{id}`, and action cards built from a saved ID) show
patient names and phone numbers. They are open for now; set `VOLUNTEER_TOKEN` to require an
access code (the page asks for it). Saving and
accepting are limited per device (`SAVE_LIMIT_PER_HOUR`, `ACCEPT_LIMIT_PER_HOUR`).

Other endpoints: `/api/contact` (helpline; `configured` is false when no number is set),
`/api/knowledge/status` (RAG index status), `/health`.

## Data

New requests and donor replies hold real names and phone numbers, so they are written to
`data/` (git-ignored), never to tracked files:

- `data/patient_requests.csv`: created on first start as a copy of the sample
  `patient_side.csv` (synthetic records, all dated October 2026). Set `BLOOD_REQUESTS_CSV`
  or `DATA_DIR` to use another location.
- `data/request_responses.csv`: donors who accepted a request (`REQUEST_RESPONSES_CSV`).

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
