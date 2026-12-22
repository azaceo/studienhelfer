"""Studienhelfer – lokale Web-App für Erklärungen und Übungstests."""

import logging
import re
import secrets
import sqlite3
import threading
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

import markdown
import nh3
from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)

import ai
import config
import db
import pdf_reader
import sources
import study
import titles

app = Flask(__name__)
app.config["SECRET_KEY"] = config.SECRET_KEY
# Etwas Puffer für den Multipart-Rahmen; die genaue Dateigröße prüft die Route.
app.config["MAX_CONTENT_LENGTH"] = (config.MAX_PDF_MB + 2) * 1024 * 1024

db.init_db()
app.teardown_appcontext(db.close_db)


def _get_csrf_token():
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


@app.before_request
def _check_csrf():
    if request.method != "POST":
        return None
    token = request.form.get("csrf_token") or request.headers.get(
        "X-CSRF-Token"
    )
    expected = session.get("csrf_token")
    if (
        not expected
        or not token
        or not secrets.compare_digest(str(token), str(expected))
    ):
        abort(
            400,
            description=(
                "Die Sicherheitsprüfung ist fehlgeschlagen. Bitte die Seite "
                "neu laden und erneut versuchen."
            ),
        )
    return None

UPLOAD_LOG = logging.getLogger("studienhelfer.upload")
if not UPLOAD_LOG.handlers:
    UPLOAD_LOG.setLevel(logging.INFO)
    UPLOAD_LOG.propagate = False
    try:
        upload_handler = logging.FileHandler(
            config.DATA_DIR / "upload.log", encoding="utf-8"
        )
        upload_handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        UPLOAD_LOG.addHandler(upload_handler)
    except OSError:
        UPLOAD_LOG.addHandler(logging.NullHandler())


def _log_upload(filename, size, marker_offset, result):
    """Schreibt eine kurze, dauerhafte Upload-Diagnosezeile."""
    UPLOAD_LOG.info(
        "upload filename=%r size=%s marker=%s result=%s",
        filename or "",
        size,
        marker_offset,
        str(result).replace("\n", " "),
    )


_PROGRESS = {}
_PROGRESS_LOCK = threading.Lock()

_JOBS = {}
_JOBS_LOCK = threading.Lock()


def _job_completed(kind, state):
    if kind == "explain":
        return len(state.get("explanations", [])) + (
            1 if state.get("synthesis") else 0
        )
    return len(state.get("chunk_results", []))


def _set_job(document_id, kind, state, error, count=None):
    with _JOBS_LOCK:
        _JOBS[(document_id, kind)] = {
            "state": state,
            "error": str(error),
            "completed": _job_completed(kind, state),
            "total": int(state.get("total", 0)),
            "count": count,
        }


def _get_job(document_id, kind):
    with _JOBS_LOCK:
        job = _JOBS.get((document_id, kind))
        return dict(job) if job else None


def _clear_job(document_id, kind):
    with _JOBS_LOCK:
        _JOBS.pop((document_id, kind), None)


def _clear_jobs(document_id):
    with _JOBS_LOCK:
        for key in [key for key in _JOBS if key[0] == document_id]:
            _JOBS.pop(key, None)


def _set_progress(document_id, current, total, label):
    with _PROGRESS_LOCK:
        _PROGRESS[document_id] = {
            "current": int(current),
            "total": int(total),
            "label": label,
        }


def _clear_progress(document_id):
    with _PROGRESS_LOCK:
        _PROGRESS.pop(document_id, None)


MARKDOWN_TAGS = {
    "a",
    "blockquote",
    "br",
    "code",
    "del",
    "div",
    "em",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "hr",
    "li",
    "math",
    "mrow",
    "mi",
    "mo",
    "mn",
    "mfrac",
    "msub",
    "msup",
    "mtext",
    "ol",
    "p",
    "pre",
    "span",
    "strong",
    "sub",
    "sup",
    "table",
    "tbody",
    "td",
    "th",
    "thead",
    "tr",
    "ul",
}
MARKDOWN_ATTRIBUTES = {
    "a": {"href", "title"},
    "code": {"class"},
    "div": {"class"},
    "span": {"class"},
    "td": {"align"},
    "th": {"align"},
}


# Modelle setzen Listen oft direkt unter einen Satz („Hier bedeutet:\n- …“).
# Python-Markdown erkennt die Liste nur nach einer Leerzeile.
_LIST_AFTER_TEXT = re.compile(
    r"^(?![ \t]*(?:[-*+]|\d+\.)[ \t])([^\n]*\S[^\n]*)\n(?=[ \t]*(?:[-*+]|\d+\.)[ \t])",
    flags=re.MULTILINE,
)


@app.template_filter("markdown")
def markdown_filter(text):
    text = _LIST_AFTER_TEXT.sub(r"\1\n\n", text or "")
    html = markdown.markdown(
        text,
        extensions=[
            "pymdownx.arithmatex",
            "fenced_code",
            "tables",
            "sane_lists",
        ],
        extension_configs={"pymdownx.arithmatex": {"generic": True}},
    )
    return nh3.clean(
        html,
        tags=MARKDOWN_TAGS,
        attributes=MARKDOWN_ATTRIBUTES,
        url_schemes={"http", "https", "mailto"},
        link_rel="noopener noreferrer",
    )


@app.template_filter("datum")
def date_filter(value):
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return value
    return parsed.strftime("%d.%m.%Y um %H:%M")


NAV_BY_ENDPOINT = {
    "index": "sets",
    "subject_detail": "sets",
    "document_detail": "sets",
    "flashcards_overview": "flashcards",
    "document_flashcards": "flashcards",
    "quiz_list": "quiz",
    "quiz_page": "quiz",
    "mindmap_overview": "mindmap",
    "document_mindmap": "mindmap",
    "song_list": "song",
    "document_song": "song",
    "solve_page": "solve",
    "paper_page": "paper",
}


@app.context_processor
def inject_defaults():
    provider = ai.get_provider()
    return {
        "default_questions": config.DEFAULT_TEST_QUESTIONS,
        "max_questions": config.MAX_TEST_QUESTIONS,
        "max_pdf_mb": config.MAX_PDF_MB,
        "has_api_key": provider.has_api_key(),
        "api_key_name": provider.api_key_name,
        "provider_label": provider.label,
        "text_model": provider.model_name,
        "vision_model": provider.vision_model_name,
        "csrf_token": _get_csrf_token(),
        "active_nav": NAV_BY_ENDPOINT.get(request.endpoint, ""),
        "song_styles": study.SONG_STYLES,
        "summary_lengths": study.SUMMARY_LENGTHS,
    }


def _subject_stats(subject_id, documents=None):
    documents = documents if documents is not None else db.list_documents(subject_id)
    card_total = 0
    due_total = 0
    for document in documents:
        summary = db.document_tool_summary(document["id"])
        card_total += summary["cards"]
        due_total += summary["due"]
    return {
        "documents": len(documents),
        "explained": sum(1 for d in documents if d["has_explanation"]),
        "cards": card_total,
        "due": due_total,
        "tests": sum(int(d["test_count"] or 0) for d in documents),
        "exercises": sum(int(d["exercise_count"] or 0) for d in documents),
    }


@app.get("/")
def index():
    subjects = db.list_subjects()
    deck_rows = db.documents_with_cards()
    subject_decks = {}
    for row in deck_rows:
        current = subject_decks.setdefault(
            row["subject_id"], {"cards": 0, "due": 0, "decks": 0}
        )
        current["cards"] += int(row["card_count"] or 0)
        current["due"] += int(row["due_count"] or 0)
        current["decks"] += 1
    return render_template(
        "index.html",
        subjects=subjects,
        stats=db.dashboard_stats(),
        subject_decks=subject_decks,
    )


@app.post("/subjects")
def create_subject():
    name = request.form.get("name", "").strip()
    if not name:
        flash("Bitte einen Namen für das Fach eingeben.", "error")
        return redirect(url_for("index"))
    if len(name) > 60:
        flash("Der Name des Fachs darf höchstens 60 Zeichen lang sein.", "error")
        return redirect(url_for("index"))

    try:
        db.add_subject(name)
    except sqlite3.IntegrityError:
        flash(f"Das Fach „{name}“ gibt es bereits.", "error")
        return redirect(url_for("index"))

    flash(f"Fach „{name}“ wurde angelegt.", "success")
    return redirect(url_for("index"))


@app.get("/subjects/<int:subject_id>")
def subject_detail(subject_id):
    subject = db.get_subject(subject_id)
    if subject is None:
        abort(404)
    tree = db.subject_tree(subject_id)
    return render_template(
        "subject.html",
        subject=subject,
        tree=tree,
        stats=_subject_stats(subject_id),
        topics=db.list_topics(subject_id),
    )


def _topic_id_for_subject(raw_topic_id, subject_id):
    """Gibt die Themen-ID nur zurück, wenn das Thema zu diesem Fach gehört."""
    try:
        topic = db.get_topic(int(raw_topic_id))
    except (TypeError, ValueError):
        return None
    if topic is None or topic["subject_id"] != subject_id:
        return None
    return topic["id"]


@app.post("/subjects/<int:subject_id>/topics")
def create_topic(subject_id):
    subject = db.get_subject(subject_id)
    if subject is None:
        abort(404)

    name = request.form.get("name", "").strip()
    if not name:
        flash("Bitte einen Namen für das Thema eingeben.", "error")
        return redirect(url_for("subject_detail", subject_id=subject_id))
    if len(name) > 80:
        flash("Der Name des Themas darf höchstens 80 Zeichen lang sein.", "error")
        return redirect(url_for("subject_detail", subject_id=subject_id))

    try:
        topic_id = db.add_topic(subject_id, name)
    except sqlite3.IntegrityError:
        flash(f"Das Thema „{name}“ gibt es schon.", "error")
        return redirect(url_for("subject_detail", subject_id=subject_id))

    flash(f"Thema „{name}“ wurde angelegt.", "success")
    return redirect(
        url_for("subject_detail", subject_id=subject_id, _anchor=f"thema-{topic_id}")
    )


@app.post("/topics/<int:topic_id>/delete")
def delete_topic(topic_id):
    topic = db.get_topic(topic_id)
    if topic is None:
        abort(404)
    db.delete_topic(topic_id)
    flash(f"Thema „{topic['name']}“ wurde gelöscht. Die PDFs sind noch da.", "success")
    return redirect(url_for("subject_detail", subject_id=topic["subject_id"]))


@app.post("/documents/<int:document_id>/topic")
def move_document(document_id):
    document = db.get_document(document_id)
    if document is None:
        abort(404)
    topic_id = _topic_id_for_subject(
        request.form.get("topic_id"), document["subject_id"]
    )
    db.set_document_topic(document_id, topic_id)
    return redirect(url_for("document_detail", document_id=document_id))


def _detect_file_format(data: bytes) -> str | None:
    """Erkennt gängige Dateiformate anhand ihrer Magic Bytes."""
    head = data[:1024].lstrip()
    if head.startswith(b"\xef\xbb\xbf"):
        head = head[3:].lstrip()
    lower = head.lower()

    if lower.startswith(
        (b"<!doctype html", b"<html", b"<head", b"<body", b"<meta", b"<title")
    ):
        return "html"
    if lower.startswith(b"<?xml") and b"<svg" in lower:
        return "svg"
    if data.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        return "office-zip"
    if data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "office-ole"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if data.startswith(b"II*\x00") or data.startswith(b"MM\x00*"):
        return "tiff"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp"
    if data.startswith(b"BM"):
        return "bmp"
    if lower.startswith(b"%!ps"):
        return "postscript"
    if lower.startswith(b"{\\rtf"):
        return "rtf"
    if data.startswith(b"MZ"):
        return "exe"
    return None


def _not_pdf_message(data: bytes) -> str:
    kind = _detect_file_format(data)
    messages = {
        "html": (
            "Das ist kein PDF, sondern eine gespeicherte Webseite "
            "(meist die Moodle-Anmeldeseite). Bitte in Moodle einloggen, "
            "die PDF im Browser öffnen und von dort speichern."
        ),
        "svg": "Die Datei ist kein PDF, sondern eine SVG-Grafik. Bitte als PDF exportieren.",
        "office-zip": (
            "Die Datei ist kein PDF, sondern ein ZIP-/Office-Dokument "
            "(z. B. DOCX oder XLSX). Bitte als PDF exportieren."
        ),
        "office-ole": (
            "Die Datei ist kein PDF, sondern ein Word-/Excel-Dokument (DOC/XLS). "
            "Bitte als PDF exportieren."
        ),
        "jpeg": "Die Datei ist kein PDF, sondern ein JPEG-Bild. Bitte als PDF exportieren.",
        "png": "Die Datei ist kein PDF, sondern ein PNG-Bild. Bitte als PDF exportieren.",
        "gif": "Die Datei ist kein PDF, sondern ein GIF-Bild. Bitte als PDF exportieren.",
        "tiff": "Die Datei ist kein PDF, sondern ein TIFF-Bild/Scan. Bitte als PDF exportieren.",
        "webp": "Die Datei ist kein PDF, sondern ein WebP-Bild. Bitte als PDF exportieren.",
        "bmp": "Die Datei ist kein PDF, sondern ein BMP-Bild. Bitte als PDF exportieren.",
        "postscript": "Die Datei ist kein PDF, sondern eine PostScript-Datei. Bitte als PDF exportieren.",
        "rtf": "Die Datei ist kein PDF, sondern eine RTF-Datei. Bitte als PDF exportieren.",
        "exe": "Die Datei ist kein PDF, sondern eine Windows-Programmdatei.",
    }
    return messages.get(
        kind,
        "Die Datei ist kein PDF: In den ersten 1024 Bytes wurde kein "
        "PDF-Header gefunden. Bitte die Originaldatei als PDF exportieren.",
    )


class _UploadError(Exception):
    """Ein hochgeladenes PDF wurde abgelehnt; die Meldung ist für Menschen."""


def _wants_json():
    return request.accept_mimetypes.best == "application/json"


def _save_upload(subject_id, uploaded, topic_id):
    """Prüft und speichert ein hochgeladenes PDF und gibt die Dokument-ID zurück."""
    filename = uploaded.filename
    if not filename.lower().endswith(".pdf"):
        _log_upload(filename, 0, -1, "wrong_extension")
        raise _UploadError("Es werden nur PDF-Dateien unterstützt.")

    data = uploaded.read()
    size = len(data)
    if not data:
        _log_upload(filename, 0, -1, "empty")
        raise _UploadError("Die Datei ist leer. Bitte eine PDF-Datei auswählen.")
    if size > config.MAX_PDF_MB * 1024 * 1024:
        _log_upload(filename, size, -1, "too_large")
        raise _UploadError(f"Die Datei ist zu groß (max. {config.MAX_PDF_MB} MB).")

    # PDFs dürfen laut Spezifikation zusätzliche Bytes vor dem Header haben.
    # Browser-MIME-Typen sind unzuverlässig, deshalb zählt der Inhalt.
    # Nur die ersten 1024 Bytes prüfen: Ein "%PDF-" irgendwo im Binärteil
    # macht aus einer anderen Datei noch kein PDF.
    marker_offset = data[:1024].find(b"%PDF-")
    if marker_offset < 0:
        _log_upload(filename, size, marker_offset, "not_pdf")
        raise _UploadError(_not_pdf_message(data))

    folder = config.PDF_DIR / f"subject_{subject_id}"
    folder.mkdir(parents=True, exist_ok=True)
    stored_path = folder / f"{uuid.uuid4().hex}.pdf"
    stored_path.write_bytes(data)

    try:
        page_count, pages = pdf_reader.read_pdf(stored_path)
        page_blocks = pdf_reader.extract_page_blocks(stored_path)
    except pdf_reader.PDFError as exc:
        stored_path.unlink(missing_ok=True)
        _log_upload(filename, size, marker_offset, f"parse_error:{exc}")
        raise _UploadError(str(exc)) from exc

    title = titles.compact_title(Path(filename).stem) or "Dokument"
    try:
        document_id = db.add_document(
            subject_id=subject_id,
            title=title,
            filename=filename,
            path=str(stored_path.relative_to(config.DATA_DIR)),
            page_count=page_count,
            pages=pages,
            blocks=page_blocks,
            topic_id=topic_id,
        )
    except Exception as exc:
        stored_path.unlink(missing_ok=True)
        _log_upload(filename, size, marker_offset, "db_error")
        app.logger.exception("Fehler beim Speichern des hochgeladenen PDFs")
        raise _UploadError(
            "Das PDF wurde gelesen, konnte aber nicht gespeichert werden. "
            "Bitte erneut versuchen."
        ) from exc

    _log_upload(filename, size, marker_offset, "ok")
    return document_id


@app.post("/subjects/<int:subject_id>/upload")
def upload_pdf(subject_id):
    subject = db.get_subject(subject_id)
    if subject is None:
        abort(404)

    files = [file for file in request.files.getlist("pdf") if file.filename]
    topic_id = _topic_id_for_subject(request.form.get("topic_id"), subject_id)

    # Die Fachseite lädt mehrere PDFs per fetch einzeln hoch und bleibt offen.
    if _wants_json():
        if len(files) != 1:
            _log_upload(None, 0, -1, "no_file")
            return jsonify(ok=False, error="Bitte genau eine PDF-Datei senden."), 400
        try:
            document_id = _save_upload(subject_id, files[0], topic_id)
        except _UploadError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        return jsonify(
            ok=True,
            title=db.get_document(document_id)["title"],
            url=url_for("document_detail", document_id=document_id),
            explain_url=url_for("create_explanation", document_id=document_id),
            progress_url=url_for("document_progress", document_id=document_id),
            explain=ai.has_api_key(),
        )

    back = url_for(
        "subject_detail",
        subject_id=subject_id,
        _anchor=f"thema-{topic_id}" if topic_id else None,
    )
    if not files:
        _log_upload(None, 0, -1, "no_file")
        flash("Bitte eine PDF-Datei auswählen.", "error")
        return redirect(back)

    saved = []
    for uploaded in files:
        try:
            saved.append(_save_upload(subject_id, uploaded, topic_id))
        except _UploadError as exc:
            prefix = f"{uploaded.filename}: " if len(files) > 1 else ""
            flash(f"{prefix}{exc}", "error")

    if len(files) == 1 and saved:
        flash("PDF hochgeladen.", "success")
        # auto=1: Die Detailseite startet die Erklärung sofort.
        return redirect(url_for("document_detail", document_id=saved[0], auto=1))
    if saved:
        flash(
            f"{len(saved)} von {len(files)} PDFs hochgeladen. Die Erklärungen "
            "startest du auf der jeweiligen Dokumentseite.",
            "success",
        )
    return redirect(back)


def _redirect_to_new_document(document_id):
    if ai.has_api_key():
        return redirect(
            url_for("document_detail", document_id=document_id, auto="1")
        )
    return redirect(url_for("document_detail", document_id=document_id))


def _new_source_limits_ok(subject_id):
    return True


@app.post("/subjects/<int:subject_id>/notes")
def create_notes_document(subject_id):
    subject = db.get_subject(subject_id)
    if subject is None:
        abort(404)

    title = request.form.get("title", "").strip() or "Notizen"
    text = request.form.get("text", "")
    topic_id = _topic_id_for_subject(request.form.get("topic_id"), subject_id)
    try:
        document_id = sources.create_document_from_text(
            subject_id, title, text, topic_id=topic_id
        )
    except sources.SourceError as exc:
        flash(str(exc), "error")
        return redirect(url_for("subject_detail", subject_id=subject_id) + "#neue-quelle")
    except Exception:
        app.logger.exception("Fehler beim Speichern eingefügter Notizen")
        flash("Die Notizen konnten nicht gespeichert werden. Bitte erneut versuchen.", "error")
        return redirect(url_for("subject_detail", subject_id=subject_id) + "#neue-quelle")

    db.log_activity("notes", document_id, title)
    flash("Notizen gespeichert und als Dokument angelegt.", "success")
    return _redirect_to_new_document(document_id)


@app.post("/subjects/<int:subject_id>/note-file")
def upload_note_file(subject_id):
    subject = db.get_subject(subject_id)
    if subject is None:
        abort(404)

    uploaded = request.files.get("file")
    if uploaded is None or not uploaded.filename:
        flash("Bitte eine .txt-, .md- oder .docx-Datei auswählen.", "error")
        return redirect(url_for("subject_detail", subject_id=subject_id) + "#neue-quelle")
    data = uploaded.read()
    try:
        title, text = sources.extract_note_file(uploaded.filename, data)
        override = request.form.get("title", "").strip()
        topic_id = _topic_id_for_subject(request.form.get("topic_id"), subject_id)
        document_id = sources.create_document_from_text(
            subject_id,
            override or titles.compact_title(title),
            text,
            topic_id=topic_id,
            filename=uploaded.filename,
        )
    except sources.SourceError as exc:
        flash(str(exc), "error")
        return redirect(url_for("subject_detail", subject_id=subject_id) + "#neue-quelle")
    except Exception:
        app.logger.exception("Fehler beim Import einer Notizdatei")
        flash("Die Datei konnte nicht importiert werden. Bitte erneut versuchen.", "error")
        return redirect(url_for("subject_detail", subject_id=subject_id) + "#neue-quelle")

    db.log_activity("notes", document_id, uploaded.filename)
    flash("Notizdatei importiert und als Dokument angelegt.", "success")
    return _redirect_to_new_document(document_id)


@app.post("/subjects/<int:subject_id>/url")
def import_url_document(subject_id):
    subject = db.get_subject(subject_id)
    if subject is None:
        abort(404)

    url = request.form.get("url", "").strip()
    if len(url) > 2000:
        flash("Die Adresse ist zu lang.", "error")
        return redirect(url_for("subject_detail", subject_id=subject_id) + "#neue-quelle")
    try:
        fetched_title, text = sources.fetch_url_source(url)
        override = request.form.get("title", "").strip()
        topic_id = _topic_id_for_subject(request.form.get("topic_id"), subject_id)
        document_id = sources.create_document_from_text(
            subject_id,
            override or fetched_title,
            text,
            topic_id=topic_id,
        )
    except sources.SourceError as exc:
        flash(str(exc), "error")
        return redirect(url_for("subject_detail", subject_id=subject_id) + "#neue-quelle")
    except Exception:
        app.logger.exception("Fehler beim Import einer URL")
        flash("Die Quelle konnte nicht importiert werden. Bitte erneut versuchen.", "error")
        return redirect(url_for("subject_detail", subject_id=subject_id) + "#neue-quelle")

    db.log_activity("url", document_id, url[:120])
    flash("Quelle importiert und als Dokument angelegt.", "success")
    return _redirect_to_new_document(document_id)


@app.get("/documents/<int:document_id>")
def document_detail(document_id):
    document = db.get_document(document_id)
    if document is None:
        abort(404)

    subject = db.get_subject(document["subject_id"])
    pages = db.document_pages(document)
    try:
        pdf_reader.enrich_page_metadata(db.document_file(document), pages)
    except pdf_reader.PDFError:
        # Die Detailseite bleibt auch dann nutzbar, wenn die Originaldatei
        # fehlt; spätere KI-Aufrufe melden den Fehler verständlich.
        pass
    request_estimate = pdf_reader.estimate_request_count(pages)
    vision_available = ai.supports_vision()
    has_image_pages = any(pdf_reader.page_needs_image(page) for page in pages)
    return render_template(
        "document.html",
        document=document,
        subject=subject,
        tree=db.subject_tree(subject["id"]),
        topics=db.list_topics(subject["id"]),
        topic=db.get_topic(document["topic_id"]) if document["topic_id"] else None,
        autostart=request.args.get("auto") == "1" and ai.has_api_key(),
        explanation=db.get_explanation(document_id),
        tests=db.list_tests(document_id),
        exercises=db.list_original_exercises(document_id),
        explain_job=_get_job(document_id, "explain"),
        test_job=_get_job(document_id, "test"),
        vision_available=vision_available,
        image_note=(
            config.IMAGE_NOT_ANALYSED_NOTE
            if has_image_pages and not vision_available
            else None
        ),
        estimated_requests=request_estimate["total"],
        large_request_warning=request_estimate["total"]
        >= config.LARGE_REQUEST_WARNING,
        video_channel=_video_channel(subject),
        video_links=_video_links(
            _video_channel(subject), db.document_video_queries(document)
        ),
        tool_stats=db.document_tool_summary(document_id),
        has_summary=bool(db.list_tool_runs(document_id, "summary", limit=1)),
        has_mindmap=bool(db.latest_tool_run(document_id, "mindmap")),
        has_song=bool(db.list_tool_runs(document_id, "song", limit=1)),
    )


def _video_channel(subject):
    """Der YouTube-Kanal für dieses Fach oder None."""
    entry = config.VIDEO_CHANNELS.get(subject["name"])
    if entry is None:
        return None
    label, handle = entry
    return {
        "label": label,
        "handle": handle,
        "url": f"https://www.youtube.com/{handle}/videos",
    }


def _video_links(channel, queries):
    """Ein Link pro Suchbegriff; YouTube sucht dann nur in diesem Kanal."""
    if channel is None:
        return []
    return [
        {
            "query": query,
            "url": f"https://www.youtube.com/{channel['handle']}/search?"
            + urlencode({"query": query}),
        }
        for query in queries
    ]


@app.post("/documents/<int:document_id>/videos")
def document_videos(document_id):
    document = db.get_document(document_id)
    if document is None:
        abort(404)
    subject = db.get_subject(document["subject_id"])
    channel = _video_channel(subject)
    if channel is None:
        abort(404)

    queries = db.document_video_queries(document)
    if not queries:
        try:
            queries = ai.video_queries(
                subject["name"],
                document["title"],
                channel["label"],
                db.document_pages(document),
            )
        except ai.AIError as exc:
            return jsonify(ok=False, error=str(exc), channel_url=channel["url"]), 502
        db.set_video_queries(document_id, queries)
    return jsonify(ok=True, links=_video_links(channel, queries))


@app.get("/documents/<int:document_id>/progress")
def document_progress(document_id):
    document = db.get_document(document_id)
    if document is None:
        abort(404)
    with _PROGRESS_LOCK:
        progress = dict(
            _PROGRESS.get(
                document_id,
                {"current": 0, "total": 0, "label": ""},
            )
        )
    return jsonify(progress)


@app.get("/documents/<int:document_id>/pdf")
def document_pdf(document_id):
    document = db.get_document(document_id)
    if document is None:
        abort(404)

    path = db.document_file(document)
    if not path.exists():
        abort(404)
    return send_file(
        path,
        mimetype="application/pdf",
        download_name=f"{document['title']}.pdf",
        as_attachment=False,
    )


def _save_exercise_crop(
    document, page_number, bbox, source_text, label, source, verified, new_files
):
    png = pdf_reader.render_crop(
        db.document_file(document), page_number, bbox
    )
    config.EXERCISE_CROP_DIR.mkdir(parents=True, exist_ok=True)
    crop_path = config.EXERCISE_CROP_DIR / f"{uuid.uuid4().hex}.png"
    crop_path.write_bytes(png)
    new_files.append(crop_path)
    return {
        "page": page_number,
        "label": label,
        "bbox": bbox,
        "source_text": source_text,
        "image_path": str(crop_path.relative_to(config.DATA_DIR)),
        "source": source,
        "verified": verified,
    }


@app.post("/documents/<int:document_id>/exercises")
def create_original_exercises(document_id):
    document = db.get_document(document_id)
    if document is None:
        abort(404)
    subject = db.get_subject(document["subject_id"])
    pdf_path = db.document_file(document)

    blocks = db.get_page_blocks(document_id)
    if not blocks:
        try:
            blocks = pdf_reader.extract_page_blocks(pdf_path)
            db.add_page_blocks(document_id, blocks)
        except pdf_reader.PDFError as exc:
            return jsonify(ok=False, error=str(exc)), 502

    grouped = pdf_reader.group_blocks_by_page(blocks)
    pages_by_number = {
        int(page["page"]): page for page in db.document_pages(document)
    }
    text_pages = {
        page: page_blocks
        for page, page_blocks in grouped.items()
        if any(block.get("kind", "text") == "text" for block in page_blocks)
    }
    scan_pages = [
        page for page in pages_by_number if page not in text_pages
    ]

    old_exercises = db.list_original_exercises(document_id)
    new_files = []
    new_exercises = []
    vision_warning = None

    try:
        anchors = ai.find_exercises(
            subject["name"], document["title"], text_pages
        )
        for anchor in anchors:
            page = anchor["page"]
            page_blocks = grouped[page]
            selected = [
                block
                for block in page_blocks
                if anchor["first_block_id"]
                <= int(block["block_id"])
                <= anchor["last_block_id"]
            ]
            source_text = pdf_reader.source_text_from_blocks(selected)
            bbox = pdf_reader.union_bbox(selected)
            if not source_text or bbox is None:
                continue
            new_exercises.append(
                _save_exercise_crop(
                    document,
                    page,
                    bbox,
                    source_text,
                    anchor["label"],
                    "text",
                    True,
                    new_files,
                )
            )

        vision = ai.supports_vision()
        for page in scan_pages:
            found = []
            if vision:
                try:
                    image_bytes = pdf_reader.page_image_bytes(pdf_path, page)
                    found = ai.find_scanned_exercises(
                        subject["name"], document["title"], page, image_bytes
                    )
                except ai.AIError as exc:
                    vision_warning = str(exc)
                    found = []

            if found:
                for exercise in found:
                    bbox = pdf_reader.normalized_bbox_to_points(
                        pdf_path, page, exercise["bbox"]
                    )
                    new_exercises.append(
                        _save_exercise_crop(
                            document,
                            page,
                            bbox,
                            exercise["transcription"],
                            exercise["label"],
                            "scan_transcribed",
                            False,
                            new_files,
                        )
                    )
            elif not vision or vision_warning:
                # Fallback ohne verifizierte Vision: ganze Seite als Original,
                # vorhandener Text (falls OCR-Text existiert) daneben.
                bbox = pdf_reader.normalized_bbox_to_points(
                    pdf_path, page, [0, 0, 1, 1]
                )
                page_text = pages_by_number.get(page, {}).get("text", "").strip()
                new_exercises.append(
                    _save_exercise_crop(
                        document,
                        page,
                        bbox,
                        page_text,
                        f"Seite {page}",
                        "scan_unverified",
                        False,
                        new_files,
                    )
                )

        db.replace_original_exercises(document_id, new_exercises)
    except ai.AIError as exc:
        for path in new_files:
            path.unlink(missing_ok=True)
        return jsonify(ok=False, error=str(exc)), 502
    except Exception:
        for path in new_files:
            path.unlink(missing_ok=True)
        app.logger.exception("Fehler beim Erkennen der Originalaufgaben")
        return (
            jsonify(
                ok=False,
                error="Die Originalaufgaben konnten nicht erkannt werden. "
                "Bitte erneut versuchen.",
            ),
            500,
        )

    for exercise in old_exercises:
        (config.DATA_DIR / exercise["image_path"]).unlink(missing_ok=True)

    if vision_warning:
        flash(vision_warning, "warning")
    if not new_exercises:
        flash("Es wurden keine Originalaufgaben erkannt.", "warning")
    return jsonify(ok=True, count=len(new_exercises))


@app.get("/documents/<int:document_id>/exercises/<int:exercise_id>/image")
def original_exercise_image(document_id, exercise_id):
    document = db.get_document(document_id)
    if document is None:
        abort(404)
    exercise = db.get_original_exercise(document_id, exercise_id)
    if exercise is None:
        abort(404)
    path = config.DATA_DIR / exercise["image_path"]
    if not path.exists():
        abort(404)
    return send_file(path, mimetype="image/png")


@app.post("/documents/<int:document_id>/exercises/<int:exercise_id>/verify")
def toggle_original_exercise_verified(document_id, exercise_id):
    document = db.get_document(document_id)
    if document is None:
        abort(404)
    exercise = db.get_original_exercise(document_id, exercise_id)
    if exercise is None:
        abort(404)
    if exercise["source"] != "scan_transcribed":
        flash(
            "Nur scan-transkribierte Aufgaben können als geprüft markiert werden.",
            "error",
        )
        return redirect(
            url_for("document_detail", document_id=document_id)
            + "#originalaufgaben"
        )

    verified = not bool(exercise["verified"])
    db.set_original_exercise_verified(document_id, exercise_id, verified)
    flash(
        "Aufgabe als geprüft markiert."
        if verified
        else "Prüfmarkierung entfernt.",
        "success",
    )
    return redirect(
        url_for("document_detail", document_id=document_id) + "#originalaufgaben"
    )


@app.post("/documents/<int:document_id>/explain")
def create_explanation(document_id):
    document = db.get_document(document_id)
    if document is None:
        abort(404)
    subject = db.get_subject(document["subject_id"])
    job = _get_job(document_id, "explain")
    state = job["state"] if job else {}

    def progress(current, total):
        _set_progress(document_id, current, total, "Erklärung")

    _set_progress(document_id, 0, 0, "Erklärung")
    try:
        content = ai.explain_document(
            subject["name"],
            document["title"],
            db.document_pages(document),
            db.document_file(document),
            progress=progress,
            state=state,
        )
        db.save_explanation(document_id, content, ai.model_name())
        _clear_job(document_id, "explain")
    except ai.AIError as exc:
        resumable = _job_completed("explain", state) > 0
        if resumable:
            _set_job(document_id, "explain", state, exc)
        else:
            _clear_job(document_id, "explain")
        return (
            jsonify(
                ok=False,
                error=str(exc),
                resumable=resumable,
                completed=_job_completed("explain", state),
                total=int(state.get("total", 0)),
            ),
            502,
        )
    except Exception:
        app.logger.exception("Fehler beim Erstellen der Erklärung")
        resumable = _job_completed("explain", state) > 0
        error = (
            "Unerwarteter Fehler beim Erstellen der Erklärung. "
            "Bitte erneut versuchen."
        )
        if resumable:
            _set_job(document_id, "explain", state, error)
        else:
            _clear_job(document_id, "explain")
        return (
            jsonify(
                ok=False,
                error=error,
                resumable=resumable,
                completed=_job_completed("explain", state),
                total=int(state.get("total", 0)),
            ),
            500,
        )
    finally:
        _clear_progress(document_id)

    return jsonify(ok=True)


@app.post("/documents/<int:document_id>/tests")
def create_test(document_id):
    document = db.get_document(document_id)
    if document is None:
        abort(404)

    payload = request.get_json(silent=True) or {}
    try:
        count = int(payload.get("count", config.DEFAULT_TEST_QUESTIONS))
    except (TypeError, ValueError):
        count = 0

    if not 1 <= count <= config.MAX_TEST_QUESTIONS:
        return (
            jsonify(
                ok=False,
                error=f"Die Anzahl der Fragen muss zwischen 1 und "
                f"{config.MAX_TEST_QUESTIONS} liegen.",
            ),
            400,
        )

    subject = db.get_subject(document["subject_id"])
    job = _get_job(document_id, "test")
    state = job["state"] if job else {}

    def progress(current, total):
        _set_progress(document_id, current, total, "Test")

    _set_progress(document_id, 0, 0, "Test")
    try:
        questions = ai.generate_test(
            subject["name"],
            document["title"],
            db.document_pages(document),
            db.document_file(document),
            count,
            progress=progress,
            state=state,
        )
        db.add_test(document_id, questions, ai.model_name())
        _clear_job(document_id, "test")
    except ai.AIError as exc:
        resumable = _job_completed("test", state) > 0
        if resumable:
            _set_job(document_id, "test", state, exc, count=count)
        else:
            _clear_job(document_id, "test")
        return (
            jsonify(
                ok=False,
                error=str(exc),
                resumable=resumable,
                completed=_job_completed("test", state),
                total=int(state.get("total", 0)),
                count=count,
            ),
            502,
        )
    except Exception:
        app.logger.exception("Fehler beim Erstellen des Tests")
        resumable = _job_completed("test", state) > 0
        error = (
            "Unerwarteter Fehler beim Erstellen des Tests. "
            "Bitte erneut versuchen."
        )
        if resumable:
            _set_job(document_id, "test", state, error, count=count)
        else:
            _clear_job(document_id, "test")
        return (
            jsonify(
                ok=False,
                error=error,
                resumable=resumable,
                completed=_job_completed("test", state),
                total=int(state.get("total", 0)),
                count=count,
            ),
            500,
        )
    finally:
        _clear_progress(document_id)

    if len(questions) < count:
        flash(
            f"Es wurden nur {len(questions)} von {count} Fragen erzeugt. "
            "Bitte bei Bedarf erneut versuchen.",
            "warning",
        )
    return jsonify(ok=True, count=len(questions), requested=count)


@app.post("/documents/<int:document_id>/delete")
def delete_document(document_id):
    document = db.get_document(document_id)
    if document is None:
        abort(404)

    path = db.document_file(document)
    subject_id = document["subject_id"]
    exercises = db.list_original_exercises(document_id)
    db.delete_document(document_id)
    _clear_jobs(document_id)
    path.unlink(missing_ok=True)
    for exercise in exercises:
        (config.DATA_DIR / exercise["image_path"]).unlink(missing_ok=True)

    flash(f"„{document['title']}“ wurde gelöscht.", "success")
    return redirect(url_for("subject_detail", subject_id=subject_id))


def _document_and_subject(document_id):
    document = db.get_document(document_id)
    if document is None:
        abort(404)
    subject = db.get_subject(document["subject_id"])
    if subject is None:
        abort(404)
    return document, subject


def _context_for(document, subject):
    return study.build_context(
        subject["name"],
        document["title"],
        db.document_pages(document),
        db.get_explanation(document["id"]),
    )


# --- Flashcards --------------------------------------------------------------

@app.get("/flashcards")
def flashcards_overview():
    decks = [dict(row) for row in db.documents_with_cards()]
    documents = db.all_documents_overview()
    return render_template(
        "flashcards_overview.html",
        decks=decks,
        documents=documents,
        stats=db.dashboard_stats(),
    )


@app.get("/documents/<int:document_id>/flashcards")
def document_flashcards(document_id):
    document, subject = _document_and_subject(document_id)
    cards = [dict(card) for card in db.list_flashcards(document_id)]
    timestamp = db.now()
    due_cards = [card for card in cards if card["due_at"] <= timestamp]
    due_ids = {card["id"] for card in due_cards}
    return render_template(
        "flashcards.html",
        document=document,
        subject=subject,
        cards=cards,
        due_cards=due_cards,
        due_ids=due_ids,
        stats=db.document_tool_summary(document_id),
        now_text=timestamp,
    )


@app.post("/documents/<int:document_id>/flashcards/generate")
def generate_flashcards_route(document_id):
    document, subject = _document_and_subject(document_id)
    payload = request.get_json(silent=True) or {}
    try:
        count = int(payload.get("count", 12))
    except (TypeError, ValueError):
        count = 12
    try:
        cards, model = study.generate_flashcards(
            subject["name"], document["title"], _context_for(document, subject), count
        )
    except ai.AIError as exc:
        return jsonify(ok=False, error=str(exc)), 502
    except Exception:
        app.logger.exception("Fehler beim Erzeugen von Flashcards")
        return (
            jsonify(
                ok=False,
                error="Die Flashcards konnten nicht erstellt werden. Bitte erneut versuchen.",
            ),
            500,
        )
    try:
        count_saved = db.replace_flashcards(document_id, cards)
    except Exception:
        app.logger.exception("Fehler beim Speichern von Flashcards")
        return jsonify(ok=False, error="Die Flashcards konnten nicht gespeichert werden."), 500
    db.log_activity("flashcards", document_id, f"{count_saved} Karten")
    return jsonify(
        ok=True,
        count=count_saved,
        model=model,
        local=model == study.LOCAL_MODEL,
    )


@app.post("/documents/<int:document_id>/flashcards/add")
def add_flashcard_route(document_id):
    _document_and_subject(document_id)
    front = request.form.get("front", "").strip()
    back = request.form.get("back", "").strip()
    if len(front) < 4 or len(back) < 2:
        flash("Bitte Vorder- und Rückseite der Karte ausfüllen.", "error")
    elif len(front) > 600 or len(back) > 2000:
        flash("Die Karte ist zu lang (vorne max. 600, hinten max. 2000 Zeichen).", "error")
    else:
        db.add_flashcard(document_id, front, back)
        db.log_activity("flashcards", document_id, "Karte hinzugefügt")
        flash("Karte hinzugefügt.", "success")
    return redirect(url_for("document_flashcards", document_id=document_id))


@app.post("/flashcards/<int:card_id>/delete")
def delete_flashcard_route(card_id):
    card = db.get_flashcard(card_id)
    if card is None:
        abort(404)
    document_id = card["document_id"]
    db.delete_flashcard(card_id)
    flash("Karte gelöscht.", "success")
    return redirect(url_for("document_flashcards", document_id=document_id))


@app.post("/flashcards/<int:card_id>/review")
def review_flashcard_route(card_id):
    if db.get_flashcard(card_id) is None:
        return jsonify(ok=False, error="Karte nicht gefunden."), 404
    payload = request.get_json(silent=True) or {}
    rating = str(payload.get("rating", "good")).lower()
    if rating not in ("again", "good", "easy"):
        return jsonify(ok=False, error="Ungültige Bewertung."), 400
    updated = db.review_flashcard(card_id, rating)
    db.log_activity("review", updated["document_id"], rating)
    return jsonify(
        ok=True,
        interval_days=updated["interval_days"],
        ease=updated["ease"],
        reviews=updated["reviews"],
        streak=updated["streak"],
        due_at=updated["due_at"],
        stats=db.document_tool_summary(updated["document_id"]),
    )


# --- Quiz --------------------------------------------------------------------

@app.get("/quiz")
def quiz_list():
    return render_template(
        "quiz_list.html",
        tests=db.list_all_tests(),
        documents=db.all_documents_overview(),
    )


def _quiz_payload(test):
    questions = []
    for question in test["questions"]:
        questions.append(
            {
                "typ": question.get("typ", "offen"),
                "frage_html": markdown_filter(question.get("frage", "")),
                "antwort_html": markdown_filter(question.get("antwort", "")),
                "optionen": list(question.get("optionen", [])),
                "richtige_option": int(question.get("richtige_option", -1)),
            }
        )
    return {
        "id": test["id"],
        "title": test["document_title"],
        "questions": questions,
    }


@app.get("/quiz/<int:test_id>")
def quiz_page(test_id):
    test = db.get_test(test_id)
    if test is None:
        abort(404)
    return render_template(
        "quiz.html",
        test=test,
        payload=_quiz_payload(test),
        attempts=db.list_quiz_attempts(test_id, 8),
    )


@app.post("/quiz/<int:test_id>/attempt")
def quiz_attempt(test_id):
    test = db.get_test(test_id)
    if test is None:
        abort(404)
    payload = request.get_json(silent=True) or {}
    answers = payload.get("answers")
    questions = test["questions"]
    if not isinstance(answers, list) or len(answers) != len(questions):
        return jsonify(ok=False, error="Die Antworten passen nicht zum Quiz."), 400

    clean_answers = []
    score = 0
    for index, (question, raw) in enumerate(zip(questions, answers)):
        raw = raw if isinstance(raw, dict) else {}
        if question.get("typ") == "multiple_choice":
            selected = raw.get("selected")
            correct = (
                isinstance(selected, int)
                and not isinstance(selected, bool)
                and selected == question.get("richtige_option")
            )
            text = ""
        else:
            correct = bool(raw.get("correct"))
            selected = None
            text = str(raw.get("text", ""))[:1000]
        if correct:
            score += 1
        clean_answers.append(
            {
                "index": index,
                "correct": bool(correct),
                "selected": selected,
                "text": text,
            }
        )

    total = len(questions)
    attempt_id = db.add_quiz_attempt(
        test_id, test["document_id"], score, total, clean_answers
    )
    db.log_activity("quiz", test["document_id"], f"{score}/{total}")
    return jsonify(
        ok=True,
        attempt_id=attempt_id,
        score=score,
        total=total,
        percent=round(score / total * 100) if total else 0,
    )


# --- Zusammenfassungen -------------------------------------------------------

@app.get("/documents/<int:document_id>/summary")
def document_summary(document_id):
    document, subject = _document_and_subject(document_id)
    runs = {
        key: db.latest_tool_run(document_id, "summary", key)
        for key in study.SUMMARY_LENGTHS
    }
    active = request.args.get("length", "medium")
    if active not in study.SUMMARY_LENGTHS:
        active = "medium"
    return render_template(
        "summary.html",
        document=document,
        subject=subject,
        runs=runs,
        active_length=active,
    )


@app.post("/documents/<int:document_id>/summary")
def generate_summary_route(document_id):
    document, subject = _document_and_subject(document_id)
    payload = request.get_json(silent=True) or {}
    length = str(payload.get("length", "medium"))
    if length not in study.SUMMARY_LENGTHS:
        return jsonify(ok=False, error="Unbekannte Länge."), 400
    try:
        text, model = study.generate_summary(
            subject["name"], document["title"], _context_for(document, subject), length
        )
    except ai.AIError as exc:
        return jsonify(ok=False, error=str(exc)), 502
    except Exception:
        app.logger.exception("Fehler beim Erstellen der Zusammenfassung")
        return jsonify(ok=False, error="Die Zusammenfassung konnte nicht erstellt werden."), 500
    db.add_tool_run(document_id, "summary", length, {"text": text}, model)
    db.log_activity("summary", document_id, length)
    return jsonify(
        ok=True,
        length=length,
        text=text,
        model=model,
        local=model == study.LOCAL_MODEL,
        created_at=db.now(),
        redirect_url=url_for(
            "document_summary", document_id=document_id, length=length
        ),
    )


# --- Mind Map ----------------------------------------------------------------

@app.get("/mindmap")
def mindmap_overview():
    documents = [dict(row) for row in db.documents_with_tool("mindmap")]
    return render_template("mindmap_overview.html", documents=documents)


@app.get("/documents/<int:document_id>/mindmap")
def document_mindmap(document_id):
    document, subject = _document_and_subject(document_id)
    latest = db.latest_tool_run(document_id, "mindmap", "")
    return render_template(
        "mindmap.html",
        document=document,
        subject=subject,
        latest=latest,
        map_data=latest["data"] if latest else None,
    )


@app.post("/documents/<int:document_id>/mindmap")
def generate_mindmap_route(document_id):
    document, subject = _document_and_subject(document_id)
    try:
        data, model = study.generate_mindmap(
            subject["name"], document["title"], _context_for(document, subject)
        )
    except ai.AIError as exc:
        return jsonify(ok=False, error=str(exc)), 502
    except Exception:
        app.logger.exception("Fehler beim Erstellen der Mindmap")
        return jsonify(ok=False, error="Die Mindmap konnte nicht erstellt werden."), 500
    db.add_tool_run(document_id, "mindmap", "", data, model)
    db.log_activity("mindmap", document_id, data.get("title", ""))
    return jsonify(
        ok=True,
        model=model,
        local=model == study.LOCAL_MODEL,
        redirect_url=url_for("document_mindmap", document_id=document_id),
    )


# --- Song It -----------------------------------------------------------------

@app.get("/song")
def song_list():
    recent = db.list_recent_runs("song", 12)
    documents = db.all_documents_overview()
    return render_template(
        "song_list.html", recent=recent, documents=documents
    )


@app.get("/documents/<int:document_id>/song")
def document_song(document_id):
    document, subject = _document_and_subject(document_id)
    history = db.list_tool_runs(document_id, "song", None, 12)
    latest = history[0] if history else None
    run_id = request.args.get("run", type=int)
    if run_id:
        candidate = db.get_tool_run(run_id)
        if (
            candidate
            and candidate["document_id"] == document_id
            and candidate["kind"] == "song"
        ):
            latest = candidate
    return render_template(
        "song.html",
        document=document,
        subject=subject,
        latest=latest,
        history=history,
    )


@app.post("/documents/<int:document_id>/song")
def generate_song_route(document_id):
    document, subject = _document_and_subject(document_id)
    payload = request.get_json(silent=True) or {}
    style = str(payload.get("style", "pop")).lower()
    if style not in study.SONG_STYLES:
        style = "pop"
    try:
        song, model = study.generate_song(
            subject["name"], document["title"], _context_for(document, subject), style
        )
    except ai.AIError as exc:
        return jsonify(ok=False, error=str(exc)), 502
    except Exception:
        app.logger.exception("Fehler beim Erstellen des Songs")
        return jsonify(ok=False, error="Der Song konnte nicht erstellt werden."), 500
    db.add_tool_run(document_id, "song", style, song, model)
    db.log_activity("song", document_id, song.get("title", style))
    return jsonify(
        ok=True,
        model=model,
        local=model == study.LOCAL_MODEL,
        redirect_url=url_for("document_song", document_id=document_id),
    )


# --- Solve AI ----------------------------------------------------------------

@app.get("/solve")
def solve_page():
    run = None
    run_id = request.args.get("run", type=int)
    if run_id:
        candidate = db.get_tool_run(run_id)
        if candidate and candidate["kind"] == "solve":
            run = candidate
    selected_document_id = request.args.get("document_id", type=int)
    return render_template(
        "solve.html",
        documents=db.all_documents_overview(),
        run=run,
        history=db.list_recent_runs("solve", 8),
        selected_document_id=selected_document_id,
    )


@app.post("/solve")
def solve_submit():
    payload = request.get_json(silent=True) or {}
    question = str(payload.get("question", "")).strip()
    if len(question) < 3:
        return jsonify(ok=False, error="Bitte eine Aufgabe oder Frage eingeben."), 400
    if len(question) > 5000:
        return jsonify(ok=False, error="Die Aufgabe ist zu lang (max. 5000 Zeichen)."), 400

    document_id = payload.get("document_id")
    try:
        document_id = int(document_id) if document_id not in (None, "", "0") else None
    except (TypeError, ValueError):
        document_id = None
    context = ""
    document = None
    subject = None
    if document_id:
        document = db.get_document(document_id)
        if document is None:
            document_id = None
        else:
            subject = db.get_subject(document["subject_id"])
            context = _context_for(document, subject)

    try:
        answer, model = study.solve_problem(question, context)
    except ai.AIError as exc:
        return jsonify(ok=False, error=str(exc)), 502
    except Exception:
        app.logger.exception("Fehler beim Lösen der Aufgabe")
        return jsonify(ok=False, error="Die Aufgabe konnte nicht gelöst werden."), 500

    data = {
        "question": question,
        "answer": answer,
        "document_title": document["title"] if document else None,
        "subject_name": subject["name"] if subject else None,
    }
    run_id = db.add_tool_run(document_id, "solve", "", data, model, input_text=question)
    db.log_activity("solve", document_id, question[:100])
    return jsonify(
        ok=True,
        run_id=run_id,
        answer_html=markdown_filter(answer),
        answer=answer,
        model=model,
        redirect_url=url_for(
            "solve_page", run=run_id, document_id=document_id
        ),
    )


# --- Paper Grader ------------------------------------------------------------

@app.get("/paper")
def paper_page():
    run = None
    run_id = request.args.get("run", type=int)
    if run_id:
        candidate = db.get_tool_run(run_id)
        if candidate and candidate["kind"] == "paper":
            run = candidate
    return render_template(
        "paper.html",
        run=run,
        history=db.list_recent_runs("paper", 6),
    )


@app.post("/paper")
def paper_submit():
    payload = request.get_json(silent=True) or {}
    text = str(payload.get("text", "")).strip()
    task = str(payload.get("task", "")).strip()
    rubric = str(payload.get("rubric", "")).strip()
    if len(text) < 40:
        return jsonify(ok=False, error="Bitte mindestens 40 Zeichen Text eingeben."), 400
    if len(text) > 20000:
        return jsonify(ok=False, error="Der Text ist zu lang (max. 20.000 Zeichen)."), 400
    try:
        result, model = study.grade_paper(text, task, rubric)
    except ai.AIError as exc:
        return jsonify(ok=False, error=str(exc)), 502
    except Exception:
        app.logger.exception("Fehler beim Erstellen des Textfeedbacks")
        return jsonify(ok=False, error="Der Text konnte nicht bewertet werden."), 500

    data = {
        "result": result,
        "task": task,
        "rubric": rubric,
        "text_excerpt": text[:1200],
    }
    run_id = db.add_tool_run(None, "paper", "", data, model, input_text=text[:2000])
    db.log_activity("paper", None, f"{result['overall']}/100")
    return jsonify(
        ok=True,
        run_id=run_id,
        redirect_url=url_for("paper_page", run=run_id),
    )


@app.errorhandler(400)
def bad_request(_error):
    return (
        render_template(
            "error.html",
            message=(
                "Die Sicherheitsprüfung ist fehlgeschlagen. Bitte die Seite "
                "neu laden und erneut versuchen."
            ),
        ),
        400,
    )


@app.errorhandler(404)
def not_found(_error):
    return render_template("error.html", message="Diese Seite wurde nicht gefunden."), 404


@app.errorhandler(500)
def internal_error(_error):
    return (
        render_template(
            "error.html",
            message=(
                "Es ist ein unerwarteter Fehler aufgetreten. Bitte die Seite "
                "neu laden oder die App neu starten."
            ),
        ),
        500,
    )


@app.errorhandler(413)
def too_large(_error):
    message = f"Die Datei ist zu groß (max. {config.MAX_PDF_MB} MB)."
    if _wants_json():
        return jsonify(ok=False, error=message), 413
    flash(message, "error")
    return redirect(url_for("index"))


if __name__ == "__main__":
    print("Studienhelfer läuft unter http://127.0.0.1:5000")
    app.run(host="127.0.0.1", port=5000, debug=False)
