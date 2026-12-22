"""Quellen jenseits des PDF-Uploads: Notizen, Text/DOCX und Web/YouTube."""

import html
import io
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser

import pymupdf

import config
import db
import pdf_reader


class SourceError(Exception):
    """Verständliche Fehlermeldung für eine Quelle."""


def clean_text(text, limit=200_000):
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = "\n".join(line.rstrip() for line in text.splitlines())
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > limit:
        text = text[:limit]
    return text


def _pdf_safe(text):
    return str(text).encode("latin-1", "replace").decode("latin-1")


def text_to_pdf_bytes(title, text):
    """Erzeugt ein einfaches, durchsuchbares PDF aus Notizen."""
    doc = pymupdf.open()
    width, height = pymupdf.paper_size("a4")
    left, top, right, bottom = 56, 58, width - 56, height - 54

    def new_page():
        page = doc.new_page(width=width, height=height)
        return page, top

    def add_line(page, y, line, fontname="helv", fontsize=11):
        page.insert_text((left, y), line, fontname=fontname, fontsize=fontsize)
        return y + fontsize + 4.5

    page, y = new_page()
    heading = _pdf_safe(textwrap.shorten(title or "Notizen", width=70, placeholder="…"))
    y = add_line(page, y + 6, heading, fontname="hebo", fontsize=16)
    y += 8

    paragraphs = clean_text(text).split("\n")
    for raw_line in paragraphs:
        if y > bottom - 16:
            page, y = new_page()
        if not raw_line.strip():
            y += 9
            continue
        wrapped = textwrap.wrap(
            _pdf_safe(raw_line),
            width=92,
            break_long_words=True,
            break_on_hyphens=False,
        ) or [""]
        for line in wrapped:
            if y > bottom - 16:
                page, y = new_page()
            y = add_line(page, y, line)

    data = doc.tobytes(deflate=True)
    doc.close()
    return data


def _slugify(title, fallback="notizen"):
    slug = re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")
    return slug[:60] or fallback


def create_document_from_text(subject_id, title, text, topic_id=None, filename=None):
    """Legt aus eingefügtem Text ein echtes Dokument (PDF + extrahierte Seiten) an."""
    text = clean_text(text)
    if len(text) < 20:
        raise SourceError("Bitte mindestens 20 Zeichen Text eingeben.")
    title = clean_text(title or "Notizen", 200).replace("\n", " ").strip() or "Notizen"
    if len(title) > 160:
        title = title[:160].rstrip()

    pdf_bytes = text_to_pdf_bytes(title, text)
    folder = config.PDF_DIR / f"subject_{subject_id}"
    folder.mkdir(parents=True, exist_ok=True)
    stored_path = folder / f"{uuid.uuid4().hex}.pdf"
    stored_path.write_bytes(pdf_bytes)
    try:
        page_count, pages = pdf_reader.read_pdf(stored_path)
        blocks = pdf_reader.extract_page_blocks(stored_path)
        source_name = filename or f"{_slugify(title)}.pdf"
        return db.add_document(
            subject_id=subject_id,
            title=title,
            filename=source_name,
            path=str(stored_path.relative_to(config.DATA_DIR)),
            page_count=page_count,
            pages=pages,
            blocks=blocks,
            topic_id=topic_id,
        )
    except Exception:
        stored_path.unlink(missing_ok=True)
        raise


def extract_note_file(filename, data):
    """Liest .txt/.md/.docx und gibt (Titel, Text) zurück."""
    if not data:
        raise SourceError("Die Datei ist leer.")
    if len(data) > 8 * 1024 * 1024:
        raise SourceError("Die Datei ist zu groß (max. 8 MB für Notizen).")
    name = filename or "notizen"
    lower = name.lower()
    stem = os.path.splitext(os.path.basename(name))[0] or "Notizen"
    if lower.endswith((".txt", ".md", ".markdown")):
        text = data.decode("utf-8-sig", errors="replace")
    elif lower.endswith(".docx"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                info = archive.getinfo("word/document.xml")
                if info.file_size > 15 * 1024 * 1024:
                    raise SourceError("Das Word-Dokument ist zu groß.")
                xml_data = archive.read(info)
        except KeyError as exc:
            raise SourceError("Das DOCX-Dokument enthält keinen lesbaren Text.") from exc
        except zipfile.BadZipFile as exc:
            raise SourceError("Die DOCX-Datei ist beschädigt.") from exc
        try:
            root = ET.fromstring(xml_data)
        except ET.ParseError as exc:
            raise SourceError("Das DOCX-Dokument konnte nicht gelesen werden.") from exc
        ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        paragraphs = []
        for paragraph in root.iter(f"{ns}p"):
            pieces = [node.text or "" for node in paragraph.iter(f"{ns}t")]
            line = "".join(pieces).strip()
            if line:
                paragraphs.append(line)
        text = "\n".join(paragraphs)
    elif lower.endswith(".pdf"):
        raise SourceError("PDFs bitte über den PDF-Upload in ein Thema hochladen.")
    else:
        raise SourceError("Bitte eine .txt-, .md- oder .docx-Datei wählen.")
    text = clean_text(text)
    if len(text) < 20:
        raise SourceError("In der Datei wurde zu wenig Text gefunden.")
    return stem[:160], text


# --- Webseiten ---------------------------------------------------------------

class _TextExtractor(HTMLParser):
    IGNORE = {
        "script", "style", "noscript", "svg", "canvas", "iframe", "template",
        "nav", "footer", "header", "form", "aside",
    }
    BLOCK = {
        "p", "div", "section", "article", "main", "br", "li", "ul", "ol",
        "h1", "h2", "h3", "h4", "h5", "h6", "tr", "td", "th", "blockquote",
        "pre", "table",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.in_title = False
        self.title_parts = []
        self.h1_parts = []
        self.in_h1 = False
        self.h1_done = False
        self.main_parts = []
        self.has_article = False

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in self.IGNORE:
            self.skip += 1
            return
        if tag == "title":
            self.in_title = True
        elif tag == "article":
            self.has_article = True
        elif tag == "h1" and not self.h1_done:
            self.in_h1 = True
        if tag in self.BLOCK:
            self.main_parts.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in self.IGNORE and self.skip > 0:
            self.skip -= 1
            return
        if tag == "title":
            self.in_title = False
        elif tag == "h1" and self.in_h1:
            self.in_h1 = False
            self.h1_done = True
        if tag in self.BLOCK:
            self.main_parts.append("\n")

    def handle_data(self, data):
        if self.skip:
            return
        if self.in_title:
            self.title_parts.append(data)
        if self.in_h1:
            self.h1_parts.append(data)
        self.main_parts.append(data)

    def text(self):
        raw = "".join(self.main_parts)
        raw = html.unescape(raw)
        lines = []
        seen = set()
        for line in raw.splitlines():
            line = re.sub(r"[ \t\u00a0]+", " ", line).strip()
            if not line:
                continue
            if len(line) < 2 or line.startswith(("Skip to", "Zum Inhalt")):
                continue
            key = line.lower()
            if key in seen:
                continue
            seen.add(key)
            lines.append(line)
        return "\n".join(lines)


def fetch_webpage(url):
    parsed = urllib.parse.urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise SourceError("Bitte eine gültige http(s)-Adresse eingeben.")
    request = urllib.request.Request(
        parsed.geturl(),
        headers={
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
            ),
            "Accept-Language": "de-DE,de;q=0.9,en;q=0.7",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            content_type = response.headers.get_content_type()
            charset = response.headers.get_content_charset() or "utf-8"
            raw = response.read(3_000_000)
    except urllib.error.HTTPError as exc:
        raise SourceError(f"Die Webseite antwortete mit HTTP {exc.code}.") from exc
    except urllib.error.URLError as exc:
        raise SourceError("Die Webseite ist nicht erreichbar.") from exc
    except TimeoutError as exc:
        raise SourceError("Die Webseite hat zu lange gebraucht.") from exc

    if content_type not in ("text/html", "application/xhtml+xml", "text/plain"):
        raise SourceError("Diese Adresse liefert keine lesbare Webseite (HTML/Text).")
    text_raw = raw.decode(charset, errors="replace")
    if content_type == "text/plain":
        title = parsed.netloc
        body = text_raw
    else:
        parser = _TextExtractor()
        try:
            parser.feed(text_raw)
        except Exception:
            pass
        title = " ".join(parser.title_parts).strip() or " ".join(parser.h1_parts).strip()
        title = re.sub(r"\s+", " ", title) or parsed.netloc
        body = parser.text()
        if len(body) < 120:
            raise SourceError(
                "Auf der Webseite wurde zu wenig lesbarer Text gefunden "
                "(vielleicht lädt sie ihren Inhalt per JavaScript)."
            )
    body = clean_text(body, 80_000)
    if len(body) < 80:
        raise SourceError("Auf der Webseite wurde zu wenig Text gefunden.")
    return title[:160], body


# --- YouTube -----------------------------------------------------------------

def is_youtube_url(url):
    host = (urllib.parse.urlparse(url or "").hostname or "").lower()
    return host in {
        "youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be",
        "www.youtu.be", "music.youtube.com",
    }


def _parse_vtt(raw):
    lines = []
    seen = set()
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith(("WEBVTT", "Kind:", "Language:", "NOTE", "STYLE", "REGION")):
            continue
        if "-->" in line or re.fullmatch(r"\d{1,2}:\d{2}(?::\d{2})?\.\d{3}", line):
            continue
        if line.isdigit():
            continue
        line = re.sub(r"<[^>]+>", "", line)
        line = re.sub(r"<[^>]*$", "", line)
        line = html.unescape(re.sub(r"\s+", " ", line)).strip()
        if not line:
            continue
        key = line.lower()
        if key in seen:
            continue
        seen.add(key)
        lines.append(line)
    text = " ".join(lines)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _parse_json3(raw):
    try:
        import json

        data = json.loads(raw)
    except Exception:
        return ""
    pieces = []
    for event in data.get("events", []):
        for segment in event.get("segs", []) or []:
            text = segment.get("utf8", "")
            if text:
                pieces.append(text)
    return re.sub(r"\s+", " ", "".join(pieces)).strip()


def fetch_youtube_transcript(url):
    if not is_youtube_url(url):
        raise SourceError("Das ist keine YouTube-Adresse.")
    binary = shutil.which("yt-dlp") or os.path.expanduser("~/.local/bin/yt-dlp")
    if not os.path.exists(binary):
        raise SourceError("yt-dlp ist nicht installiert; YouTube-Import ist nicht verfügbar.")
    try:
        title_run = subprocess.run(
            [binary, "--no-playlist", "--skip-download", "--no-warnings", "--print", "%(title)s", url],
            capture_output=True,
            text=True,
            timeout=45,
        )
        title = (title_run.stdout or "").strip().splitlines()[0] if title_run.stdout.strip() else "YouTube-Video"
    except (subprocess.TimeoutExpired, OSError):
        title = "YouTube-Video"

    with tempfile.TemporaryDirectory(prefix="studienhelfer-yt-") as folder:
        try:
            result = subprocess.run(
                [
                    binary,
                    "--no-playlist",
                    "--skip-download",
                    "--no-warnings",
                    "--write-subs",
                    "--write-auto-subs",
                    "--sub-langs", "de.*,de,en.*,en",
                    "--sub-format", "vtt/json3",
                    "--output", os.path.join(folder, "sub.%(ext)s"),
                    url,
                ],
                capture_output=True,
                text=True,
                timeout=120,
                cwd=folder,
            )
        except subprocess.TimeoutExpired as exc:
            raise SourceError("Der YouTube-Abruf hat zu lange gedauert.") from exc
        except OSError as exc:
            raise SourceError("yt-dlp konnte nicht gestartet werden.") from exc
        files = sorted(
            name for name in os.listdir(folder) if name.startswith("sub.")
        )
        if not files:
            detail = (result.stderr or "").strip().splitlines()[-1:] or []
            suffix = f" ({detail[0][:160]})" if detail else ""
            raise SourceError(
                "Für dieses Video wurden keine Untertitel gefunden." + suffix
            )
        # Deutsche Untertitel bevorzugen, danach Englisch.
        files.sort(key=lambda name: (0 if ".de" in name else 1, len(name), name))
        text = ""
        for name in files:
            path = os.path.join(folder, name)
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                raw = handle.read()
            if name.endswith(".json3"):
                parsed = _parse_json3(raw)
            else:
                parsed = _parse_vtt(raw)
            if len(parsed) > len(text):
                text = parsed
            if len(text) > 200:
                break
        text = clean_text(text, 80_000)
        if len(text) < 80:
            raise SourceError("Die Untertitel enthielten zu wenig Text.")
    return title[:160] or "YouTube-Video", text


def fetch_url_source(url):
    url = (url or "").strip()
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise SourceError("Bitte eine vollständige http(s)-Adresse eingeben.")
    if is_youtube_url(url):
        return fetch_youtube_transcript(url)
    return fetch_webpage(url)
