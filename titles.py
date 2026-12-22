"""Kompakte Dokumenttitel aus Dateinamen (z. B. „LE 9“ statt Datum + Lektion)."""

import re

# „Lektion 9“, „Lektion 9.1-aktualisiert“, „LE 12.3“, „LE9.2“
_LECTURE_RE = re.compile(
    r"\b(?:lektion|lecture|le)\s*[.:_\-]?\s*(\d+)(?:\s*\.\s*(\d+))?",
    re.IGNORECASE,
)


def lecture_key(text):
    """Liefert (Hauptnummer, Unternummer) für Lektionsnamen, sonst None."""
    match = _LECTURE_RE.search(str(text or ""))
    if not match:
        return None
    major = int(match.group(1))
    minor = int(match.group(2) or 0)
    return (major, minor)


def compact_title(text):
    """Macht aus „2026 10 26 (Lektion 6) Salze“ einfach „LE 6“."""
    raw = str(text or "").strip()
    if not raw:
        return ""
    key = lecture_key(raw)
    if key is not None:
        major, minor = key
        return f"LE {major}" if minor == 0 else f"LE {major}.{minor}"
    # Nicht-Lektionsdateien: nur offensichtliche Leerzeichen normalisieren.
    return re.sub(r"\s+", " ", raw).strip()
