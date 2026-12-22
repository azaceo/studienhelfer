"""Alle Einstellungen an einer Stelle."""

import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

# --- Speicher ---------------------------------------------------------------
DATA_DIR = Path(os.getenv("STUDIENHELFER_DATA_DIR", BASE_DIR / "storage")).expanduser()
PDF_DIR = DATA_DIR / "pdfs"
DB_PATH = DATA_DIR / "app.db"


def _load_secret_key():
    """Liest SECRET_KEY aus der Umgebung oder erzeugt einen lokalen Schlüssel."""
    env_value = os.getenv("SECRET_KEY", "").strip()
    if env_value:
        return env_value

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    secret_path = DATA_DIR / ".secret_key"
    try:
        value = secret_path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        value = secrets.token_hex(32)
        secret_path.write_text(value + "\n", encoding="utf-8")
        secret_path.chmod(0o600)
    else:
        secret_path.chmod(0o600)

    if not value:
        raise RuntimeError(
            "SECRET_KEY ist leer. Bitte SECRET_KEY in .env setzen oder "
            f"{secret_path} löschen, damit ein neuer Schlüssel erzeugt wird."
        )
    return value


SECRET_KEY = _load_secret_key()

# --- Anbieter ---------------------------------------------------------------
# "nim" (Standard) oder "claude".
PROVIDER = os.getenv("PROVIDER", "nim").strip().lower() or "nim"
if PROVIDER not in ("nim", "claude"):
    raise RuntimeError("PROVIDER muss 'nim' oder 'claude' sein.")

# --- NVIDIA NIM -------------------------------------------------------------
NIM_BASE_URL = "https://integrate.api.nvidia.com/v1"
# Textmodell für Erklärungen und Tests. Am 2026-11-05 live geprüft: antwortet
# in Sekunden und liest auch Seitenbilder. deepseek-v4.1-flash antwortete
# damals gar nicht. Bei Zweifeln mit GET /v1/models abgleichen.
DEFAULT_NIM_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
NIM_MODEL = os.getenv("NIM_MODEL", DEFAULT_NIM_MODEL).strip() or DEFAULT_NIM_MODEL
# Bildfähiges Modell für Scans und Diagramme; standardmäßig dasselbe Modell.
# NIM_VISION_MODEL= (leer) in .env schaltet Bildanfragen ganz ab.
NIM_VISION_MODEL = os.getenv("NIM_VISION_MODEL", DEFAULT_NIM_MODEL).strip()
# Ersatzmodell, falls das Hauptmodell nicht antwortet oder nicht verfügbar ist.
# Leer = kein Ersatz.
NIM_FALLBACK_MODEL = os.getenv(
    "NIM_FALLBACK_MODEL", "mistralai/mistral-large-4-1t-a52b"
).strip()
# Nemotron „denkt“ sonst vor jeder Antwort; aus ist etwa 3× schneller.
# Gilt nur für NIM_MODEL/NIM_VISION_MODEL, nicht für das Ersatzmodell.
NIM_THINKING = os.getenv("NIM_THINKING", "off").strip().lower() in (
    "on", "1", "true", "ja",
)
IMAGE_NOT_ANALYSED_NOTE = "Diagramm/Scan nicht analysiert (kein Vision-Modell)"
NVIDIA_API_KEY = os.getenv("NVIDIA_API_KEY", "").strip()
NIM_USE_STRUCTURED_OUTPUT = True
# NIM erlaubt standardmäßig wenige Bilder pro Anfrage; 4 ist konservativ.
NIM_MAX_IMAGES_PER_REQUEST = 4
NIM_PAGE_IMAGE_MAX_EDGE = 1568
NIM_IMAGE_QUALITY = 82

# --- Claude (alternativer Anbieter) -----------------------------------------
ANTHROPIC_BASE_URL = os.getenv("ANTHROPIC_BASE_URL", "https://api.anthropic.com")
CLAUDE_MODEL = (
    os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5").strip()
    or "claude-sonnet-5-5"
)
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()

# --- Gemeinsame API-Einstellungen -------------------------------------------
# Über 20k verlangt das Anthropic-SDK Streaming; 20k reicht für einen Abschnitt
# bzw. einen Test und wird auch bei NIM verwendet.
MAX_OUTPUT_TOKENS = 20_000
AI_TIMEOUT_SECONDS = int(os.getenv("AI_TIMEOUT_SECONDS", "120"))
if AI_TIMEOUT_SECONDS <= 0:
    raise RuntimeError("AI_TIMEOUT_SECONDS muss größer als 0 sein.")
AI_MAX_RETRIES = 2
AI_RETRY_BASE_SECONDS = 2

# --- PDF-Verarbeitung -------------------------------------------------------
MAX_PDF_MB = 50
# Grobe Obergrenze pro KI-Anfrage; alle Seiten werden verarbeitet.
CHUNK_TOKEN_BUDGET = 6000
# Konservative Schätzung für ein Seitenbild in der Anfrage.
CHUNK_IMAGE_TOKEN_ESTIMATE = 1200
# Ab dieser geschätzten Anfragezahl erscheint ein Kosten-/Zeit-Hinweis.
LARGE_REQUEST_WARNING = 8
# Seiten mit weniger Text gelten als gescannt und werden als Bild geschickt.
MIN_TEXT_CHARS = 40
PAGE_IMAGE_MAX_EDGE = 1568
# Ab so vielen Vektorzeichnungen gilt eine Seite als diagrammhaltig.
PAGE_DRAWING_THRESHOLD = 5
# Originalaufgaben-Crops werden unabhängig von der Modellauflösung gerendert.
EXERCISE_CROP_DPI = 200
EXERCISE_CROP_DIR = DATA_DIR / "exercise_crops"

# --- Übungstests ------------------------------------------------------------
DEFAULT_TEST_QUESTIONS = 10
MAX_TEST_QUESTIONS = 30

DEFAULT_SUBJECTS = ["Deutsch", "Mathematik", "Physik", "Chemie", "Informatik"]

# --- Lernvideos ---------------------------------------------------------------
# YouTube-Kanal pro Fach (Fachname wie in der App): (Anzeigename, @Handle).
# Die KI schreibt englische Suchbegriffe; der Link sucht nur in diesem Kanal.
# Fächer ohne Eintrag zeigen keinen Video-Button.
VIDEO_CHANNELS = {
    "Chemie": ("The Organic Chemistry Tutor", "@TheOrganicChemistryTutor"),
    "Physik": ("The Organic Chemistry Tutor", "@TheOrganicChemistryTutor"),
    "Mathematik": ("The Organic Chemistry Tutor", "@TheOrganicChemistryTutor"),
}
# So viele Zeichen vom Anfang des PDFs bekommt die KI für die Suchbegriffe.
VIDEO_QUERY_MATERIAL_CHARS = 4000
