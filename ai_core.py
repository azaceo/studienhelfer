"""Gemeinsame Validierung und Fassade für aufgabenbezogene Prompts."""

import re

import jsonschema

from prompts.common import (
    DATA_GUARD,
    EXPLANATION_CORRECTION,
    JSON_CORRECTION,
    SYNTHESIS_CORRECTION,
    SYSTEM_PROMPT,
    format_blocks_for_prompt,
    page_label,
)
from prompts.exercise import (
    EXERCISE_SCHEMA,
    SCAN_EXERCISE_SCHEMA,
    exercise_anchor_prompt,
    scan_exercise_prompt,
)
from prompts.explanation import (
    EXPLANATION_HEADINGS,
    SYNTHESIS_HEADINGS,
    chunk_summary,
    explanation_prompt,
    synthesis_prompt,
    validate_explanation,
    validate_synthesis,
)
from prompts.tests import (
    TEST_SCHEMA,
    dedupe_questions,
    plan_question_chunks,
    test_prompt,
)
from prompts.videos import (
    VIDEO_QUERY_SCHEMA,
    validate_video_queries,
    video_query_prompt,
)


class AIError(Exception):
    """Eine verständliche Fehlermeldung für Probleme mit der KI-API."""


class ImageRejected(AIError):
    """Die API hat eine Anfrage mit Seitenbildern abgelehnt (400/422)."""


def messages_have_images(messages):
    """True, wenn mindestens ein Nutzerblock ein Bild enthält."""
    for message in messages:
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if isinstance(part, dict) and part.get("type") in (
                "image",
                "image_url",
            ):
                return True
    return False


REASONING_TAGS = ("thinking", "reasoning", "analysis", "thought", "reflection")


def strip_reasoning(text):
    """Entfernt Denk-/Reasoning-Blöcke, die manche Modelle mitschicken."""
    if not text:
        return ""

    for tag in REASONING_TAGS:
        text = re.sub(
            rf"<{tag}\b[^>]*>.*?</{tag}>",
            "",
            text,
            flags=re.IGNORECASE | re.DOTALL,
        )
        text = re.sub(
            rf"<\|?{tag}\|?>.*?<\|?/{tag}\|?>",
            "",
            text,
            flags=re.IGNORECASE | re.DOTALL,
        )

    text = re.sub(
        r"<\|?begin_of_thought\|?>.*?<\|?end_of_thought\|?>",
        "",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    return text.strip()


def validate_questions(data):
    """Prüft die JSON-Antwort gegen das Testschema."""
    jsonschema.validate(data, TEST_SCHEMA)
    return data["questions"]


def normalise_questions(raw_questions):
    questions = []
    for raw in raw_questions:
        if not isinstance(raw, dict):
            continue

        question = str(raw.get("frage", "")).strip()
        answer = str(raw.get("antwort", "")).strip()
        if not question or not answer:
            continue

        source_page = raw.get("source_page")
        is_new = raw.get("is_new") is True
        if (
            not is_new
            or not isinstance(source_page, int)
            or isinstance(source_page, bool)
            or source_page < 1
        ):
            continue

        raw_type = raw.get("typ")
        if raw_type not in ("offen", "multiple_choice"):
            continue

        raw_options = raw.get("optionen", [])
        if not isinstance(raw_options, list):
            raw_options = []
        options = [
            str(option).strip()
            for option in raw_options
            if str(option).strip()
        ]
        correct = raw.get("richtige_option", -1)

        if raw_type == "multiple_choice":
            if not (
                len(options) >= 2
                and isinstance(correct, int)
                and not isinstance(correct, bool)
                and 0 <= correct < len(options)
            ):
                # Eine kaputte MC-Frage wird nicht stillschweigend zu einer
                # offenen Frage umgebaut. Lieber weniger Fragen melden.
                continue
            questions.append(
                {
                    "typ": "multiple_choice",
                    "frage": question,
                    "optionen": options,
                    "richtige_option": correct,
                    "antwort": answer,
                    "source_page": source_page,
                    "is_new": True,
                }
            )
        else:
            questions.append(
                {
                    "typ": "offen",
                    "frage": question,
                    "optionen": [],
                    "richtige_option": -1,
                    "antwort": answer,
                    "source_page": source_page,
                    "is_new": True,
                }
            )
    return questions


def validate_exercise_anchors(data, blocks_by_page):
    """Prüft Anker gegen die tatsächlich extrahierten Blöcke.

    Sammelt alle Fehler, damit die Meldung benennt, welche Anker abgelehnt
    wurden. Doppelte oder überlappende Anker werden ebenfalls abgelehnt.
    """
    if not isinstance(data, dict) or not isinstance(data.get("exercises"), list):
        raise ValueError("Die Antwort enthält keine gültige Aufgabenliste.")

    anchors = []
    errors = []
    for index, raw in enumerate(data["exercises"], start=1):
        if not isinstance(raw, dict):
            errors.append(f"Anker {index}: kein gültiges Objekt.")
            continue
        try:
            page = int(raw["page"])
            first = int(raw["first_block_id"])
            last = int(raw["last_block_id"])
        except (KeyError, TypeError, ValueError):
            errors.append(f"Anker {index}: keine gültigen IDs.")
            continue

        label = str(raw.get("label", "")).strip()
        if not label:
            errors.append(f"Anker {index}: keine Bezeichnung.")
            continue
        if page not in blocks_by_page:
            errors.append(
                f"Anker {index} ({label}): Seite {page} hat keine "
                "extrahierten Blöcke."
            )
            continue

        page_blocks = blocks_by_page[page]
        ids = [int(block["block_id"]) for block in page_blocks]
        if first not in ids or last not in ids:
            errors.append(
                f"Anker {index} ({label}): Block-ID auf Seite {page} "
                "existiert nicht."
            )
            continue
        if first > last:
            errors.append(
                f"Anker {index} ({label}): first_block_id liegt nach "
                "last_block_id."
            )
            continue

        selected = [
            block
            for block in page_blocks
            if first <= int(block["block_id"]) <= last
        ]
        if not any(block.get("kind", "text") == "text" for block in selected):
            errors.append(
                f"Anker {index} ({label}): enthält keinen Textblock."
            )
            continue

        anchors.append(
            {
                "page": page,
                "first_block_id": first,
                "last_block_id": last,
                "label": label,
            }
        )

    anchors.sort(key=lambda anchor: (anchor["page"], anchor["first_block_id"]))
    for previous, current in zip(anchors, anchors[1:]):
        if previous["page"] != current["page"]:
            continue
        if current["first_block_id"] <= previous["last_block_id"]:
            errors.append(
                f"Anker „{current['label']}“ (Seite {current['page']}, "
                f"Blöcke {current['first_block_id']}-"
                f"{current['last_block_id']}) überschneidet sich mit "
                f"„{previous['label']}“ (Blöcke "
                f"{previous['first_block_id']}-{previous['last_block_id']})."
            )

    if errors:
        raise ValueError("; ".join(errors))
    return anchors


def normalise_scan_exercises(data, page_number):
    """Validiert normierte BBoxen und Transkriptionen aus einem Scan-Bild."""
    if not isinstance(data, dict) or not isinstance(data.get("exercises"), list):
        raise ValueError("Die Antwort enthält keine gültige Aufgabenliste.")

    exercises = []
    for raw in data["exercises"]:
        if not isinstance(raw, dict):
            raise ValueError("Ungültige Scan-Aufgabe.")
        bbox = raw.get("bbox")
        if not isinstance(bbox, list) or len(bbox) != 4:
            raise ValueError("Scan-Aufgabe hat keine gültige BBox.")
        try:
            x0, y0, x1, y1 = [float(value) for value in bbox]
        except (TypeError, ValueError) as exc:
            raise ValueError("Scan-BBox enthält keine Zahlen.") from exc
        if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
            raise ValueError("Scan-BBox liegt außerhalb der Seite.")
        label = str(raw.get("label", "")).strip()
        transcription = str(raw.get("transcription", "")).strip()
        if not label:
            raise ValueError("Scan-Aufgabe hat keine Bezeichnung.")
        exercises.append(
            {
                "page": page_number,
                "bbox": [x0, y0, x1, y1],
                "label": label,
                "transcription": transcription,
            }
        )
    return exercises
