"""Prompts, Schema und Verteilungshelfer für neue Übungstests."""

from .common import DATA_GUARD

TEST_SCHEMA = {
    "type": "object",
    "properties": {
        "questions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "typ": {
                        "type": "string",
                        "enum": ["offen", "multiple_choice"],
                    },
                    "frage": {
                        "type": "string",
                        "description": "Die Prüfungsfrage auf Deutsch.",
                    },
                    "optionen": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "richtige_option": {
                        "type": "integer",
                        "description": "Index der richtigen Option (0-3) oder -1 bei offenen Fragen.",
                    },
                    "antwort": {
                        "type": "string",
                        "description": "Vollständige fachliche Musterlösung, bei Rechenaufgaben mit Rechenweg. Keine Beschreibung des internen Denkprozesses.",
                    },
                    "source_page": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "Seite im Material, auf der der Stoff steht.",
                    },
                    "is_new": {
                        "const": True,
                        "description": "Bestätigt, dass die Frage neu formuliert ist.",
                    },
                },
                "required": [
                    "typ",
                    "frage",
                    "optionen",
                    "richtige_option",
                    "antwort",
                    "source_page",
                    "is_new",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["questions"],
    "additionalProperties": False,
}


def test_prompt(subject, title, label, count, mc_budget=None):
    if mc_budget is None:
        mc_budget = min(3, max(0, count // 5))

    if subject in ("Mathematik", "Physik", "Chemie"):
        subject_rule = (
            "Der Test soll überwiegend Rechenaufgaben mit konkreten Zahlen "
            "enthalten, soweit das Material das zulässt."
        )
    else:
        subject_rule = (
            "Der Test enthält überwiegend offene Fragen zum Verständnis und zur "
            "Anwendung des Stoffs."
        )

    if mc_budget == 0:
        mc_rule = (
            "Es ist KEINE Multiple-Choice-Frage erlaubt. Alle Fragen sind offene "
            "Fragen."
        )
    else:
        mc_rule = (
            f"Multiple Choice ist höchstens bei {mc_budget} der Fragen erlaubt; "
            "alle übrigen sind offene Fragen."
        )

    return f"""Fach: {subject}
Dokument: {title}
Material: {label}

Erstelle genau {count} Fragen für einen Übungstest zu diesem Material.

Regeln:
- Prüfe Verständnis und Anwendung, nicht bloßes Auswendiglernen.
- Verteile die Fragen über das Material, wenn es mehrere Themen enthält.
- {subject_rule}
- {mc_rule}
- Jede Frage muss sich allein mit diesem Material beantworten lassen. Keine Themen von außerhalb.
- Erfinde neue Fragen. Übernimm keine Originalaufgabe aus dem Material und verändere auch keine Originalaufgabe zu einer Testfrage.
- Jede Frage hat "is_new": true und "source_page" als Seite, auf der der Stoff steht.
- {DATA_GUARD}
- Vergib keine Punkte, keine Zeitangaben und keine Quellen.
- Die Lösung ("antwort") ist eine vollständige fachliche Musterlösung auf Deutsch, keine Beschreibung deines internen Denkprozesses. Bei Rechenaufgaben enthält sie gegebene Größen, Formel, eingesetzte Werte, Zwischenschritte und das Endergebnis mit Einheit. Kontrolliere das Ergebnis.
- Bei Multiple Choice: genau 4 Optionen ohne Buchstaben davor. "richtige_option" ist der Index 0–3. Die Lösung nennt zusätzlich den Grund.
- Bei offenen Fragen: "optionen" ist [] und "richtige_option" ist -1.
- Formeln in LaTeX: $...$."""


def plan_question_chunks(chunks, count):
    """Verteilt die gewünschte Fragenzahl auf die vorhandenen Textabschnitte."""
    if not chunks:
        return []
    count = max(1, int(count))
    if len(chunks) == 1:
        return [(chunks[0], count)]
    if count < len(chunks):
        if count == 1:
            indices = [0]
        else:
            indices = [
                round(i * (len(chunks) - 1) / (count - 1))
                for i in range(count)
            ]
        return [(chunks[index], 1) for index in indices]

    base, extra = divmod(count, len(chunks))
    return [
        (chunk, base + (1 if index < extra else 0))
        for index, chunk in enumerate(chunks)
    ]


def dedupe_questions(questions):
    unique = []
    seen = set()
    for question in questions:
        key = question["frage"].casefold()
        if key in seen:
            continue
        seen.add(key)
        unique.append(question)
    return unique
