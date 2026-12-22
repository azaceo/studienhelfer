"""PDF-Seiten lesen: Text extrahieren oder als Bild für die KI vorbereiten."""

import base64
import re
import unicodedata
from pathlib import Path

import pymupdf

import config


class PDFError(Exception):
    """Eine verständliche Fehlermeldung für PDF-Probleme."""


# LaTeX-PDFs setzen Umlaute oft als freistehendes Trema vor den Vokal
# („Gr¨oße“, „¨Ubung“). Wir setzen sie wieder zu „Größe“, „Übung“ zusammen.
_LOOSE_DIAERESIS = re.compile("¨[ \t]?([AEIOUYaeiouy])")


def fix_latex_umlauts(text):
    if "¨" not in (text or ""):
        return text
    return _LOOSE_DIAERESIS.sub(
        lambda match: unicodedata.normalize("NFC", match.group(1) + "̈"),
        text,
    )


SUPERSCRIPT_MAP = str.maketrans(
    {
        "0": "⁰",
        "1": "¹",
        "2": "²",
        "3": "³",
        "4": "⁴",
        "5": "⁵",
        "6": "⁶",
        "7": "⁷",
        "8": "⁸",
        "9": "⁹",
        "+": "⁺",
        "-": "⁻",
        "=": "⁼",
        "(": "⁽",
        ")": "⁾",
        "a": "ᵃ",
        "b": "ᵇ",
        "c": "ᶜ",
        "d": "ᵈ",
        "e": "ᵉ",
        "f": "ᶠ",
        "g": "ᵍ",
        "h": "ʰ",
        "i": "ⁱ",
        "j": "ʲ",
        "k": "ᵏ",
        "l": "ˡ",
        "m": "ᵐ",
        "n": "ⁿ",
        "o": "ᵒ",
        "p": "ᵖ",
        "r": "ʳ",
        "s": "ˢ",
        "t": "ᵗ",
        "u": "ᵘ",
        "v": "ᵛ",
        "w": "ʷ",
        "x": "ˣ",
        "y": "ʸ",
        "z": "ᶻ",
    }
)
SUBSCRIPT_MAP = str.maketrans(
    {
        "0": "₀",
        "1": "₁",
        "2": "₂",
        "3": "₃",
        "4": "₄",
        "5": "₅",
        "6": "₆",
        "7": "₇",
        "8": "₈",
        "9": "₉",
        "+": "₊",
        "-": "₋",
        "=": "₌",
        "(": "₍",
        ")": "₎",
        "a": "ₐ",
        "e": "ₑ",
        "h": "ₕ",
        "i": "ᵢ",
        "j": "ⱼ",
        "k": "ₖ",
        "l": "ₗ",
        "m": "ₘ",
        "n": "ₙ",
        "o": "ₒ",
        "p": "ₚ",
        "r": "ᵣ",
        "s": "ₛ",
        "t": "ₜ",
        "u": "ᵤ",
        "v": "ᵥ",
        "x": "ₓ",
    }
)


def page_has_graphics(page):
    """Erkennt eingebettete Bilder oder nennenswerte Vektorzeichnungen."""
    try:
        has_images = bool(page.get_images(full=True))
    except Exception:
        has_images = False
    try:
        drawing_count = len(page.get_drawings())
    except Exception:
        drawing_count = 0
    return has_images or drawing_count >= config.PAGE_DRAWING_THRESHOLD


def read_pdf(path: Path, max_pages: int | None = None):
    """Gibt (Gesamtzahl der Seiten, Liste mit Text pro verarbeiteter Seite) zurück."""
    limit = max_pages

    try:
        doc = pymupdf.open(path)
    except Exception as exc:
        raise PDFError(
            "Die PDF-Datei ist beschädigt oder konnte nicht geöffnet werden."
        ) from exc

    if not doc.is_pdf:
        doc.close()
        raise PDFError("Die Datei ist kein PDF.")

    try:
        if doc.needs_pass:
            raise PDFError("Das PDF ist passwortgeschützt und kann nicht gelesen werden.")
        if doc.page_count == 0:
            raise PDFError("Das PDF enthält keine Seiten.")

        page_limit = doc.page_count if limit is None else min(doc.page_count, limit)
        pages = []
        for index in range(page_limit):
            page = doc[index]
            text = fix_latex_umlauts(page.get_text("text", sort=True).strip())
            pages.append(
                {
                    "page": index + 1,
                    "text": text,
                    "has_graphics": page_has_graphics(page),
                }
            )
        return doc.page_count, pages
    except PDFError:
        raise
    except Exception as exc:
        raise PDFError("Die Seiten des PDFs konnten nicht gelesen werden.") from exc
    finally:
        doc.close()


def _script_text(text, role):
    if role == "sup":
        return text.translate(SUPERSCRIPT_MAP)
    if role == "sub":
        return text.translate(SUBSCRIPT_MAP)
    return text


def _span_role(span, normal_size, baseline_y):
    try:
        flags = int(span.get("flags", 0))
    except (TypeError, ValueError):
        flags = 0
    if flags & 1:
        return "sup"

    size = float(span.get("size", normal_size) or normal_size)
    origin = span.get("origin") or (0, baseline_y)
    y = float(origin[1])
    if size < normal_size * 0.85:
        if y < baseline_y - 1.0:
            return "sup"
        if y > baseline_y + 1.0:
            return "sub"
    return "normal"


def _block_from_dict(raw_block):
    """Baut aus einem PyMuPDF-Textblock Text und Span-Metadaten."""
    spans = []
    lines = []

    for line in raw_block.get("lines", []):
        line_spans = line.get("spans", [])
        if not line_spans:
            continue
        normal_span = max(
            line_spans, key=lambda span: float(span.get("size", 0) or 0)
        )
        normal_size = float(normal_span.get("size", 12) or 12)
        origin = normal_span.get("origin") or (0, 0)
        baseline_y = float(origin[1])

        span_infos = []
        for span in line_spans:
            role = _span_role(span, normal_size, baseline_y)
            original = span.get("text", "")
            mapped = _script_text(original, role)
            info = {
                "text": mapped,
                "original": original,
                "role": role,
                "size": round(float(span.get("size", 0) or 0), 2),
                "font": span.get("font", ""),
                "flags": int(span.get("flags", 0) or 0),
                "origin": [
                    round(float(v), 2)
                    for v in (span.get("origin") or (0, 0))
                ],
                "bbox": [
                    round(float(v), 2)
                    for v in (span.get("bbox") or (0, 0, 0, 0))
                ],
            }
            spans.append(info)
            span_infos.append(info)

        line_parts = []
        for index, info in enumerate(span_infos):
            if info["original"].isspace():
                previous = span_infos[index - 1]["role"] if index else "normal"
                following = (
                    span_infos[index + 1]["role"]
                    if index + 1 < len(span_infos)
                    else "normal"
                )
                # PyMuPDF legt vor Hoch-/Tiefstellungen oft einen reinen
                # Layout-Leerraum an. Der gehört nicht zum Aufgabentext.
                if previous in ("sup", "sub") or following in ("sup", "sub"):
                    continue
            line_parts.append(info["text"])

        line_text = fix_latex_umlauts("".join(line_parts).strip())
        if line_text:
            lines.append(line_text)

    text = "\n".join(lines).strip()
    if not text:
        return None

    return {
        "text": text,
        "spans": spans,
    }


def extract_page_blocks(path: Path, max_pages: int | None = None):
    """Extrahiert Textblöcke inklusive BBox, Spans und Hoch-/Tiefstellung."""
    limit = max_pages
    try:
        doc = pymupdf.open(path)
    except Exception as exc:
        raise PDFError(
            "Die PDF-Datei ist beschädigt oder konnte nicht geöffnet werden."
        ) from exc

    if not doc.is_pdf:
        doc.close()
        raise PDFError("Die Datei ist kein PDF.")

    try:
        if doc.needs_pass:
            raise PDFError("Das PDF ist passwortgeschützt und kann nicht gelesen werden.")
        if doc.page_count == 0:
            raise PDFError("Das PDF enthält keine Seiten.")

        page_limit = doc.page_count if limit is None else min(doc.page_count, limit)
        blocks = []
        for page_index in range(page_limit):
            page = doc[page_index]
            page_number = page_index + 1
            block_id = 0
            # sort=False behält die Spaltenreihenfolge bei. sort=True mischt
            # bei zweispaltigen Seiten die Zeilen beider Spalten.
            raw_blocks = page.get_text("dict", sort=False).get("blocks", [])

            for raw_block in raw_blocks:
                block_type = raw_block.get("type")
                bbox = [
                    round(float(v), 2)
                    for v in (raw_block.get("bbox") or (0, 0, 0, 0))
                ]

                if block_type == 1:
                    blocks.append(
                        {
                            "page": page_number,
                            "block_id": block_id,
                            "bbox": bbox,
                            "text": "",
                            "spans": [],
                            "kind": "image",
                        }
                    )
                    block_id += 1
                    continue

                if block_type != 0:
                    continue

                parsed = _block_from_dict(raw_block)
                if parsed is None:
                    continue
                blocks.append(
                    {
                        "page": page_number,
                        "block_id": block_id,
                        "bbox": bbox,
                        "text": parsed["text"],
                        "spans": parsed["spans"],
                        "kind": "text",
                    }
                )
                block_id += 1

        return blocks
    except PDFError:
        raise
    except Exception as exc:
        raise PDFError("Die Textblöcke des PDFs konnten nicht gelesen werden.") from exc
    finally:
        doc.close()


def enrich_page_metadata(path: Path, pages):
    """Ergänzt bei älteren Dokumenten fehlende Grafik-Metadaten."""
    missing = [entry for entry in pages if "has_graphics" not in entry]
    if not missing:
        return pages

    try:
        doc = pymupdf.open(path)
    except Exception as exc:
        raise PDFError("Das PDF konnte nicht geöffnet werden.") from exc
    try:
        for entry in missing:
            page_number = int(entry["page"])
            if 1 <= page_number <= doc.page_count:
                entry["has_graphics"] = page_has_graphics(doc[page_number - 1])
    finally:
        doc.close()
    return pages


def group_blocks_by_page(blocks):
    grouped = {}
    for block in blocks:
        grouped.setdefault(int(block["page"]), []).append(block)
    for page_blocks in grouped.values():
        page_blocks.sort(key=lambda block: int(block["block_id"]))
    return dict(sorted(grouped.items()))


def source_text_from_blocks(blocks):
    """Exakte Verkettung der extrahierten Textblöcke, ohne Modelltext."""
    return "\n".join(
        block.get("text", "")
        for block in blocks
        if block.get("kind", "text") == "text" and block.get("text")
    )


def union_bbox(blocks, padding=4.0):
    rects = [
        pymupdf.Rect(block["bbox"])
        for block in blocks
        if block.get("bbox") and len(block["bbox"]) == 4
    ]
    if not rects:
        return None
    union = rects[0]
    for rect in rects[1:]:
        union |= rect
    union.x0 -= padding
    union.y0 -= padding
    union.x1 += padding
    union.y1 += padding
    return [round(value, 2) for value in union]


def render_crop(path: Path, page_number: int, bbox, dpi=None):
    """Rendert einen PDF-Ausschnitt als PNG (Quelle für die Originalanzeige)."""
    dpi = dpi or config.EXERCISE_CROP_DPI
    try:
        doc = pymupdf.open(path)
    except Exception as exc:
        raise PDFError("Das PDF konnte für den Crop nicht geöffnet werden.") from exc

    try:
        if not doc.is_pdf or doc.needs_pass:
            raise PDFError("Das PDF kann für den Crop nicht gelesen werden.")
        if page_number < 1 or page_number > doc.page_count:
            raise PDFError("Die Seite für den Crop existiert nicht.")
        page = doc[page_number - 1]
        rect = pymupdf.Rect(bbox)
        rect.intersect(page.rect)
        if rect.is_empty or rect.width <= 1 or rect.height <= 1:
            raise PDFError("Der Bereich für den Crop ist leer.")
        pixmap = page.get_pixmap(
            clip=rect,
            dpi=dpi,
            colorspace=pymupdf.csRGB,
            alpha=False,
        )
        return pixmap.tobytes("png")
    except PDFError:
        raise
    except Exception as exc:
        raise PDFError("Der Originalausschnitt konnte nicht erstellt werden.") from exc
    finally:
        doc.close()


def normalized_bbox_to_points(path: Path, page_number: int, bbox):
    """Wandelt [x0,y0,x1,y1] mit Werten 0..1 in PDF-Punkte um."""
    try:
        doc = pymupdf.open(path)
    except Exception as exc:
        raise PDFError("Das PDF konnte nicht geöffnet werden.") from exc
    try:
        if page_number < 1 or page_number > doc.page_count:
            raise PDFError("Die Seite für den Crop existiert nicht.")
        page = doc[page_number - 1]
        x0, y0, x1, y1 = [float(value) for value in bbox]
        return [
            round(x0 * page.rect.width, 2),
            round(y0 * page.rect.height, 2),
            round(x1 * page.rect.width, 2),
            round(y1 * page.rect.height, 2),
        ]
    finally:
        doc.close()


def page_image_bytes(path: Path, page_number: int, max_edge=None, quality=85):
    """Rendert eine ganze Seite als JPEG für die optionale Vision-Transkription."""
    max_edge = max_edge or config.NIM_PAGE_IMAGE_MAX_EDGE
    try:
        doc = pymupdf.open(path)
    except Exception as exc:
        raise PDFError("Das PDF konnte nicht geöffnet werden.") from exc
    try:
        if page_number < 1 or page_number > doc.page_count:
            raise PDFError("Die Seite für das Bild existiert nicht.")
        page = doc[page_number - 1]
        long_edge_inches = max(page.rect.width, page.rect.height) / 72
        dpi = int(max_edge / max(long_edge_inches, 0.1))
        dpi = max(96, min(200, dpi))
        pixmap = page.get_pixmap(
            dpi=dpi,
            colorspace=pymupdf.csRGB,
            alpha=False,
        )
        return pixmap.tobytes("jpeg", jpg_quality=quality)
    except PDFError:
        raise
    except Exception as exc:
        raise PDFError("Das Seitenbild konnte nicht erstellt werden.") from exc
    finally:
        doc.close()


def estimate_tokens(text):
    """Konservative, anbieterunabhängige Token-Schätzung."""
    return max(1, len(text or "") // 4)


def page_needs_image(entry):
    return (
        len(entry.get("text", "").strip()) < config.MIN_TEXT_CHARS
        or bool(entry.get("has_graphics"))
    )


def _page_token_estimate(entry):
    tokens = estimate_tokens(entry.get("text", ""))
    if page_needs_image(entry):
        tokens += config.CHUNK_IMAGE_TOKEN_ESTIMATE
    return tokens


def chunk_pages(pages, token_budget=None):
    """Teilt Seiten nach Token-Budget, nicht nach einer festen Seitenzahl."""
    budget = token_budget or config.CHUNK_TOKEN_BUDGET
    chunks = []
    current = []
    current_tokens = 0

    for entry in pages:
        page_tokens = _page_token_estimate(entry)
        if current and current_tokens + page_tokens > budget:
            chunks.append(current)
            current = []
            current_tokens = 0
        current.append(entry)
        current_tokens += page_tokens

    if current:
        chunks.append(current)
    return chunks


def chunk_pages_for_images(pages, max_images=None, token_budget=None):
    """Teilt nach Token-Budget und begrenzt zusätzlich die Bilder pro Anfrage."""
    max_images = max_images or config.NIM_MAX_IMAGES_PER_REQUEST
    budget = token_budget or config.CHUNK_TOKEN_BUDGET
    chunks = []
    current = []
    current_tokens = 0
    image_count = 0

    for entry in pages:
        page_tokens = _page_token_estimate(entry)
        needs_image = page_needs_image(entry)
        if current and (
            current_tokens + page_tokens > budget
            or (needs_image and image_count >= max_images)
        ):
            chunks.append(current)
            current = []
            current_tokens = 0
            image_count = 0

        current.append(entry)
        current_tokens += page_tokens
        if needs_image:
            image_count += 1

    if current:
        chunks.append(current)
    return chunks


def estimate_request_count(pages, question_count=None):
    """Schätzt Erklärungs- plus Test-Anfragen für den Kostenhinweis."""
    question_count = question_count or config.DEFAULT_TEST_QUESTIONS
    explanation_chunks = chunk_pages_for_images(
        pages, max_images=config.NIM_MAX_IMAGES_PER_REQUEST
    )
    test_chunks = chunk_pages_for_images(
        pages, max_images=config.NIM_MAX_IMAGES_PER_REQUEST
    )
    explanation_requests = len(explanation_chunks) + (
        1 if len(explanation_chunks) > 1 else 0
    )
    if not test_chunks:
        test_requests = 0
    elif question_count < len(test_chunks):
        test_requests = max(1, question_count)
    else:
        test_requests = len(test_chunks)
    return {
        "explanation": explanation_requests,
        "tests": test_requests,
        "total": explanation_requests + test_requests,
    }


def _page_image(page, max_edge=None, quality=85):
    """Rendert eine Seite als JPEG mit begrenzter Kantenlänge."""
    max_edge = max_edge or config.PAGE_IMAGE_MAX_EDGE
    long_edge_inches = max(page.rect.width, page.rect.height) / 72
    dpi = int(max_edge / max(long_edge_inches, 0.1))
    dpi = max(96, min(200, dpi))

    pixmap = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
    jpeg = pixmap.tobytes("jpeg", jpg_quality=quality)
    return base64.b64encode(jpeg).decode("ascii")


def blocks_have_images(blocks):
    return any(
        isinstance(block, dict) and block.get("type") in ("image", "image_url")
        for block in blocks
    )


def content_blocks(pdf_path: Path, pages, include_images=True):
    """Baut Claude-Inhaltsblöcke: Text für Textseiten, Bild für gescannte Seiten."""
    blocks = []
    try:
        doc = pymupdf.open(pdf_path)
    except Exception as exc:
        raise PDFError("Das PDF konnte für die Analyse nicht geöffnet werden.") from exc

    try:
        for entry in pages:
            page_number = entry["page"]
            text = entry.get("text", "").strip()
            page = doc[page_number - 1]
            has_graphics = entry.get("has_graphics")
            if has_graphics is None:
                has_graphics = page_has_graphics(page)

            if len(text) >= config.MIN_TEXT_CHARS:
                blocks.append(
                    {
                        "type": "text",
                        "text": f"--- Seite {page_number} ---\n{text}",
                    }
                )
                if has_graphics:
                    if include_images:
                        blocks.append(
                            {
                                "type": "text",
                                "text": f"--- Seite {page_number} (Bild/Diagramm zusätzlich) ---",
                            }
                        )
                        blocks.append(
                            {
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": "image/jpeg",
                                    "data": _page_image(page),
                                },
                            }
                        )
                    else:
                        blocks.append(
                            {
                                "type": "text",
                                "text": (
                                    f"--- Seite {page_number} (Diagramm) ---\n"
                                    f"{config.IMAGE_NOT_ANALYSED_NOTE}"
                                ),
                            }
                        )
            else:
                if include_images:
                    blocks.append(
                        {
                            "type": "text",
                            "text": f"--- Seite {page_number} (gescannte Seite, als Bild) ---",
                        }
                    )
                    blocks.append(
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/jpeg",
                                "data": _page_image(page),
                            },
                        }
                    )
                else:
                    text_note = (
                        f"--- Seite {page_number} (gescannte Seite) ---\n"
                        f"{config.IMAGE_NOT_ANALYSED_NOTE}"
                    )
                    if text:
                        text_note += f"\n{text}"
                    blocks.append({"type": "text", "text": text_note})
        return blocks
    finally:
        doc.close()


def openai_content_blocks(pdf_path: Path, pages, include_images=True):
    """Baut OpenAI/NIM-Inhaltsblöcke mit image_url und Base64-JPEG."""
    blocks = []
    try:
        doc = pymupdf.open(pdf_path)
    except Exception as exc:
        raise PDFError("Das PDF konnte für die Analyse nicht geöffnet werden.") from exc

    try:
        for entry in pages:
            page_number = entry["page"]
            text = entry.get("text", "").strip()
            page = doc[page_number - 1]
            has_graphics = entry.get("has_graphics")
            if has_graphics is None:
                has_graphics = page_has_graphics(page)

            if len(text) >= config.MIN_TEXT_CHARS:
                blocks.append(
                    {
                        "type": "text",
                        "text": f"--- Seite {page_number} ---\n{text}",
                    }
                )
                if has_graphics:
                    if include_images:
                        image = _page_image(
                            page,
                            max_edge=config.NIM_PAGE_IMAGE_MAX_EDGE,
                            quality=config.NIM_IMAGE_QUALITY,
                        )
                        blocks.append(
                            {
                                "type": "text",
                                "text": f"--- Seite {page_number} (Bild/Diagramm zusätzlich) ---",
                            }
                        )
                        blocks.append(
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:image/jpeg;base64,{image}",
                                },
                            }
                        )
                    else:
                        blocks.append(
                            {
                                "type": "text",
                                "text": (
                                    f"--- Seite {page_number} (Diagramm) ---\n"
                                    f"{config.IMAGE_NOT_ANALYSED_NOTE}"
                                ),
                            }
                        )
            else:
                if include_images:
                    image = _page_image(
                        page,
                        max_edge=config.NIM_PAGE_IMAGE_MAX_EDGE,
                        quality=config.NIM_IMAGE_QUALITY,
                    )
                    blocks.append(
                        {
                            "type": "text",
                            "text": f"--- Seite {page_number} (gescannte Seite, als Bild) ---",
                        }
                    )
                    blocks.append(
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/jpeg;base64,{image}",
                            },
                        }
                    )
                else:
                    text_note = (
                        f"--- Seite {page_number} (gescannte Seite) ---\n"
                        f"{config.IMAGE_NOT_ANALYSED_NOTE}"
                    )
                    if text:
                        text_note += f"\n{text}"
                    blocks.append({"type": "text", "text": text_note})
        return blocks
    finally:
        doc.close()
