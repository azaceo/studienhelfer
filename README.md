# Studienhelfer

Local study workspace for exam preparation. Organize PDFs and notes by subject
and topic, then turn them into simple-German explanations, original exercises,
practice tests, flashcards, summaries, mindmaps and study songs. Optional AI
tools help solve problems step by step and give structured feedback on written
text.

Everything is stored locally. Only requests to the configured AI provider leave
your machine. There is no account system, cloud sync or paid plan gating.

## Features

- **Subjects and topics**: upload several PDFs at once, add notes, import
  `.txt`/`.md`/`.docx` files, or pull text from web pages and YouTube
  transcripts. Documents can be sorted into topics and moved later.
- **Explanations**: generated in simple German (B1), with short paragraphs,
  explained terms, examples and a vocabulary list per section. Long documents
  are processed in chunks and can be resumed after an error.
- **Original exercises**: detected from the PDF and stored as exact page crops
  with the source text. Scan transcriptions remain marked unverified until
  reviewed.
- **Tests and quiz mode**: practice questions with hidden answers, plus an
  interactive mode for multiple-choice and open questions.
- **Flashcards**: automatic decks per document with spaced-repetition
  scheduling and manual card editing.
- **Summaries and mindmaps**: three summary lengths and interactive mindmaps
  generated from each document.
- **Study tools**: step-by-step problem solving (`Aufgaben lösen`), structured
  writing feedback (`Textfeedback`) and study songs (`Lern-Song`) that can be
  played in the browser.
- **Video search terms**: optional English search terms for chemistry, physics
  and maths open a matching YouTube channel search.
- **Free and offline-friendly**: no feature gates. If no AI key is configured,
  local extraction and existing content still work, and the UI explains which
  features need a provider.

## Stack

Python 3.10+, Flask, SQLite, server-rendered Jinja templates, plain CSS and
vanilla JavaScript. PDF text extraction and page rendering use PyMuPDF. No
build step is required.

The default provider is NVIDIA NIM (OpenAI-compatible API); Claude is supported
as an alternative. Provider details stay behind `ai.py` and the modules in
`providers/`.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Add at least one API key to `.env`:

```dotenv
NVIDIA_API_KEY=nvapi-...
```

For Claude instead:

```dotenv
PROVIDER=claude
ANTHROPIC_API_KEY=...
```

Then start the app:

```bash
python app.py
```

Open <http://127.0.0.1:5000>. The server listens on localhost only.

## Configuration

Defaults live in `config.py`; common overrides are documented in
`.env.example`. The most useful settings are:

- `PROVIDER`: `nim` (default) or `claude`.
- `NIM_MODEL`, `NIM_FALLBACK_MODEL`, `NIM_VISION_MODEL`, `CLAUDE_MODEL`:
  model IDs. Set `NIM_VISION_MODEL=` empty to disable image requests.
- `AI_TIMEOUT_SECONDS`, `AI_MAX_RETRIES`: request timeout and retry limit.
- `MAX_PDF_MB`: upload limit per PDF (default 50 MB).
- `DEFAULT_TEST_QUESTIONS`, `MAX_TEST_QUESTIONS`: question defaults and limits.
- `STUDIENHELFER_DATA_DIR`: optional storage location (default `storage/`).

Model availability depends on your provider account. Check the provider's model
list before changing IDs. The footer shows the active text and vision models.

## Privacy and limits

- Local single-user app: no login, cloud deployment or multi-user access.
- `storage/` holds the SQLite database, uploaded PDFs, generated images and
  logs. `.env`, `.secret_key` and `storage/` are git-ignored.
- POST forms and fetch requests use a session-bound CSRF token.
- Without a vision model, scanned pages are shown as text or page images
  locally; they are not sent to an image model.
- Resume state for interrupted long jobs lives in server memory and resets when
  the process restarts.
- Provider API calls may be billed by the provider. Viewing stored content does
  not trigger new calls.
- This project does not include user accounts, answer grading or automatic
  content moderation. Review generated material before relying on it.

## Tests

The offline test suite mocks all provider calls:

```bash
python -m unittest discover -s tests -v
```

It covers upload validation, PDF and DOCX extraction, scanned pages, LaTeX
umlaut repair, chunking, schema validation, exercise crops, CSRF, tests,
flashcards, summaries, mindmaps, study tools, title parsing and ordering, and
provider fallbacks.

## Project layout

```text
app.py              Flask routes and job handling
db.py               SQLite schema and queries
config.py           settings
pdf_reader.py       text extraction, page rendering and chunking
ai.py               provider-neutral facade
ai_core.py          validation and shared text helpers
sources.py          notes, web page, DOCX and YouTube imports
study.py            flashcards, summaries, mindmaps, songs and writing feedback
titles.py           compact lecture titles and sorting keys
prompts/            prompt builders and response schemas
providers/          NVIDIA NIM and Claude clients
templates/          Jinja templates
static/             CSS, JavaScript, fonts and bundled KaTeX
tests/              offline tests and fixtures
```
