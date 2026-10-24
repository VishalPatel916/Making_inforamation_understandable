# Platform knowledge (RAG)

This folder is the trusted source material for the "Information on the Platform" flow
(FR-22, FR-27). Answers are built only from passages retrieved from here, and every
platform fact is cited with its source (FR-27d).

## Folders

| Folder | What goes in it | Who writes it |
|---|---|---|
| `uploads/` | PDF, DOCX or TXT files to add to the platform. Optional details per file in `uploads/metadata.json`. | The team |
| `documents/` | Markdown converted from `uploads/` (OCR is used for scanned pages). **Generated — don't edit**; edit the upload or its metadata instead. | `rag.ingest` |
| `thalassemicsindia/` | Pages crawled from https://www.thalassemicsindia.org (see `backend/scripts/`). | Crawler |
| `platform-basics/` | Short team-written summaries (patient & donor basics). | The team |
| `.index/` | The search index (passages + embeddings). **Generated.** | `rag.ingest` |

Any `.md` file anywhere here (except `README.md`) is indexed. Front matter:

```yaml
---
title: "Thalassemia: Types, Treatment & Management"
source_name: "Thalassemics India"
source_url: https://www.thalassemicsindia.org/understanding.php
roles: [patient]          # informational only: every role can search every document
area: healthcare          # healthcare | government-services | blood-donation | organisation | news
note: "optional caveat shown to the AI, e.g. OCR quality"
---
```

## Add or update information (no code change — FR-27)

1. Put the file in `uploads/` (or write a `.md` file in a folder here).
2. Optionally add an entry to `uploads/metadata.json` (title, source, link, roles, area).
3. Rebuild the index from `backend/`:

   ```bash
   ./venv/bin/python -m rag.ingest              # convert new uploads, chunk, embed
   ./venv/bin/python -m rag.ingest --force      # re-convert everything (re-runs OCR)
   ./venv/bin/python -m rag.ingest --no-embed   # keyword search only, no API calls
   ```

The running server notices the new index and reloads it — no restart needed.
Check it with `GET http://127.0.0.1:8000/api/knowledge/status`.

Deleting a file from `uploads/` removes its converted document on the next ingest.

## How answering works

1. **Convert** — PDFs go through `pdftotext`; any page with almost no text is OCR'd with
   Tesseract (`eng+hin` by default; set `ocr_lang` per file, e.g. `eng+hin+tel`).
2. **Chunk** — documents are split into ~220–360-word passages that remember their page
   and heading. OCR noise and number-only tables are dropped.
3. **Embed** — each passage is embedded with Gemini `gemini-embedding-001` (768 dims).
   Embeddings are cached in `.index/`, so a rebuild only pays for new or changed passages.
4. **Search** — for each question: BM25 keyword search + embedding search (multilingual,
   so Hindi/Telugu questions find English passages), fused with Reciprocal Rank Fusion,
   over all documents (patients and donors see the same knowledge), max 2 passages per
   document, top 6 passages.
5. **Answer** — Gemini gets the numbered passages and must cite them as `[1]`, `[2]`…;
   the app shows the cited sources with links and page numbers. Follow-up chat questions
   search again.

If embeddings are unavailable (no key, API down), search falls back to keywords only.

## Current content

- `thalassemicsindia/` — 19 web pages (about, understanding thalassemia, projects,
  get involved, news, blogs, contact).
- `uploads/` → `documents/` — TIF TDT guidelines 2025, IAP-PHO guidelines 2023, NHM
  hemoglobinopathy guidelines, PM-JAY process, railway concession form, DoPT transfer
  exemption, NBTC 2022 blood processing charges (OCR), Gazette 2024 disability
  assessment guidelines (partly OCR).
- `platform-basics/` — 8 team summaries (healthcare, schemes, medical documents, patient
  support; blood donation, eligibility, preparation, process).

Caveats:
- `platform-basics/` is team-written, not an official source — verify eligibility rules
  against the NBTC donor-selection guidelines before relying on them.
- OCR'd text (NBTC 2022, parts of the gazette) can contain recognition errors.
- The clinical guideline books are written for doctors and are copyrighted (TIF, IAP).
  They are used only to answer users' questions in this non-commercial NGO prototype.
