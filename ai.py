"""Kleine Anbieter-Schnittstelle für Erklärungen und Übungstests.

Der Rest der App ruft nur diese Funktionen auf und weiß nicht, ob im
Hintergrund NVIDIA NIM oder Claude läuft.
"""

import config
import pdf_reader
from ai_core import AIError


def get_provider():
    if config.PROVIDER == "nim":
        from providers.nim import NimProvider

        return NimProvider()
    if config.PROVIDER == "claude":
        from providers.claude import ClaudeProvider

        return ClaudeProvider()
    raise AIError(
        f"Unbekannter PROVIDER „{config.PROVIDER}“. Erlaubt sind 'nim' und 'claude'."
    )


def has_api_key():
    return get_provider().has_api_key()


def api_key_name():
    return get_provider().api_key_name


def provider_label():
    return get_provider().label


def model_name():
    return get_provider().model_name


def vision_model_name():
    return get_provider().vision_model_name


def _with_page_metadata(pdf_path, pages):
    try:
        return pdf_reader.enrich_page_metadata(pdf_path, pages)
    except pdf_reader.PDFError:
        # Der Anbieter meldet einen fehlenden/kaputten Dateipfad später
        # mit einer verständlichen AIError-Meldung.
        return pages


def explain_document(subject, title, pages, pdf_path, progress=None, state=None):
    pages = _with_page_metadata(pdf_path, pages)
    return get_provider().explain_document(
        subject, title, pages, pdf_path, progress=progress, state=state
    )


def generate_test(
    subject, title, pages, pdf_path, count, progress=None, state=None
):
    pages = _with_page_metadata(pdf_path, pages)
    return get_provider().generate_test(
        subject, title, pages, pdf_path, count, progress=progress, state=state
    )


def video_queries(subject, title, channel, pages):
    # Anfang des Materials reicht, um die Hauptthemen zu erkennen.
    material = "\n\n".join(page.get("text", "") for page in pages)
    return get_provider().video_queries(
        subject, title, channel, material[: config.VIDEO_QUERY_MATERIAL_CHARS]
    )


def find_exercises(subject, title, blocks_by_page):
    return get_provider().find_exercises(subject, title, blocks_by_page)


def find_scanned_exercises(
    subject, title, page_number, image_bytes, media_type="image/jpeg"
):
    return get_provider().find_scanned_exercises(
        subject, title, page_number, image_bytes, media_type
    )


def supports_vision():
    return bool(get_provider().supports_vision)


def complete_text(prompt, system=None):
    return get_provider().complete_text(prompt, system=system)


def complete_json(prompt, schema, validator=None, name="antwort"):
    return get_provider().complete_json(
        prompt, schema, validator=validator, name=name
    )
