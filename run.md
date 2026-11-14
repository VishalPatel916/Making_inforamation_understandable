# Running the project on Windows

The whole project is one FastAPI server (`backend/main.py`), and that server also serves
the web page (`explain-and-act.html`). There is no separate frontend server or build step.

Run every command in **PowerShell** from the project folder.

## 1. One-time setup

### Python packages

Create the virtual environment (skip this if `backend\.venv` already exists):

```powershell
py -3 -m venv backend\.venv
```

Install the packages. `requirements-dev.txt` includes everything in `requirements.txt`
plus pytest:

```powershell
backend\.venv\Scripts\python -m pip install -r backend\requirements-dev.txt
```

### OCR tools

These are only needed to read uploaded PDFs and photos. Everything else works without them.

- **Tesseract:** install it from https://github.com/UB-Mannheim/tesseract/wiki. In the
  installer, tick the **Hindi** and **Telugu** language packs. Then add
  `C:\Program Files\Tesseract-OCR` to your PATH.
- **Poppler:** download it from
  https://github.com/oschwartz10612/poppler-windows/releases, unzip it (for example to
  `C:\poppler`), and add `C:\poppler\Library\bin` to your PATH.

Open a new terminal afterwards. `tesseract --version` and `pdftoppm -v` should both print
a version.

## 2. Create `backend\.env`

```text
GEMINI_API_KEY=your_gemini_key
GEMINI_MODEL=
DATABASE_URL=postgresql://user:pass@ep-xxx.neon.tech/neondb?sslmode=require
CONTACT_PHONE=+91-XXXXXXXXXX
# VOLUNTEER_TOKEN=some-long-code
```

- `DATABASE_URL` is the Neon connection string (from the Neon dashboard). Without it the
  app still starts, but donor sign-in and the donor inbox are switched off ("Login is
  switched off" in the terminal).
- For the WhatsApp bot, also add the `TWILIO_*` and `WHATSAPP_*` settings described in the
  README's *WhatsApp bot (demo)* section. The web app works without them.
- `CONTACT_PHONE` is optional. Without it, the call buttons say "not set up yet".
- `VOLUNTEER_TOKEN` is optional. When set, the volunteer screens (which show patient names
  and phone numbers) ask for this access code.

## 3. Start the server

```powershell
backend\.venv\Scripts\python -m uvicorn backend.main:app --reload --port 8000
```

Then open **http://127.0.0.1:8000/app** in your browser. Press `Ctrl+C` in the terminal to
stop the server.

## 4. Create a volunteer account

Volunteers can't sign up in the app. Blood Warriors creates their accounts with this
script (it asks for the password without showing it):

```powershell
backend\.venv\Scripts\python backend\scripts\seed_volunteer.py --name "Asha Rao" --email asha@bloodwarriors.in --phone 9876543210
```

Running it again for the same email resets that account's password.

## 5. Try the app

The app opens on the **sign-in page**. Use the **EN | हि | తె** switch in the top-right
corner to change the language at any time.

- **Guests** ("Patient information" / "Donor information" at the bottom of the sign-in page)
  can explain notices, ask questions, and use the donor eligibility checker and guides. They
  can't request blood or see blood requests.
- **Create account** asks whether you are a **patient or caregiver** or a **blood donor**.
  The account decides which screens you see.

To try blood requests:

1. **Donor:** create a donor account in a city that has donors in `donor_side.csv`, for
   example A+ in Nagpur.
2. **Patient:** sign out (👤 in the header), create a patient account, open the 🩸
   **Request** tab and describe a matching request (for example A+ blood in Nagpur). The
   confirmation says how many donors were notified.
3. **Donor again:** sign back in; the request appears on Home with **I can donate** and
   **Not this time** buttons.
4. **Volunteer:** sign in with the account from step 4 and open the 📊 **Database** tab
   to see the request's status, donor replies, call and WhatsApp links, and the
   **Mark fulfilled** / **Close** buttons.

Runtime data (requests, notifications, statuses) is written to the `data\` folder, which
git ignores. Delete that folder to start fresh.

## 6. Run the tests (optional)

```powershell
cd backend
.venv\Scripts\python -m pytest tests
```

The tests don't need Gemini, the database or the OCR tools.

## Run with Docker (instead of steps 1 and 3)

Docker skips the Python and OCR setup: Tesseract (with Hindi and Telugu) and Poppler are
already in the image. You need Docker Desktop running and `backend\.env` from step 2.

```powershell
docker compose up --build
```

Then open **http://localhost:8000/app**. Stop it with `Ctrl+C`, or run
`docker compose up -d --build` to keep it running in the background and `docker compose down`
to stop it.

- **Settings** are read from `backend\.env` when the container starts. After editing it, run
  `docker compose up -d` again. The file is never copied into the image.
- **Runtime data** goes to the Docker volume `app-data` instead of the `data\` folder, so it
  survives restarts and rebuilds. `docker compose down -v` deletes it to start fresh.
- **Another port:** `$env:PORT=8001; docker compose up --build`, then open
  `http://localhost:8001/app`.
- **Telegram bot** too (needs `TELEGRAM_BOT_TOKEN` in `backend\.env`):
  `docker compose --profile telegram up --build`.
- **Volunteer account** (step 4) while the app is running:

  ```powershell
  docker compose exec web python backend/scripts/seed_volunteer.py --name "Asha Rao" --email asha@bloodwarriors.in --phone 9876543210
  ```

- **Logs:** `docker compose logs -f web`.

## If something goes wrong

| Error | Fix |
| --- | --- |
| `Login is switched off` / donor sign-in says "not set up" | Add `DATABASE_URL` to `backend\.env` (step 2). |
| `TesseractNotFoundError` or `Unable to get page count` | The OCR tools are not on PATH. Check step 1, then reopen the terminal. |
| Port 8000 already in use | Start with `--port 8001` and open `http://127.0.0.1:8001/app`. |
| `No module named ...` | Run the `pip install` command from step 1 again. |
