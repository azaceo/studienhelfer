"""SQLite-Zugriff und kleine Datenbank-Helfer."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta

from flask import g

import config
import pdf_reader
import titles

SCHEMA = """
CREATE TABLE IF NOT EXISTS subjects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS topics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(subject_id, name)
);

CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    filename TEXT NOT NULL,
    path TEXT NOT NULL,
    page_count INTEGER NOT NULL,
    processed_pages INTEGER NOT NULL,
    pages_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS explanations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL UNIQUE REFERENCES documents(id) ON DELETE CASCADE,
    content TEXT NOT NULL,
    model TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    questions_json TEXT NOT NULL,
    question_count INTEGER NOT NULL,
    model TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS page_blocks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page INTEGER NOT NULL,
    block_id INTEGER NOT NULL,
    bbox_json TEXT NOT NULL,
    text TEXT NOT NULL,
    spans_json TEXT NOT NULL,
    kind TEXT NOT NULL,
    UNIQUE(document_id, page, block_id)
);

CREATE INDEX IF NOT EXISTS idx_page_blocks_document
    ON page_blocks(document_id, page, block_id);

CREATE TABLE IF NOT EXISTS original_exercises (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page INTEGER NOT NULL,
    label TEXT NOT NULL,
    bbox_json TEXT NOT NULL,
    source_text TEXT NOT NULL,
    image_path TEXT NOT NULL,
    source TEXT NOT NULL CHECK(source IN ('text', 'scan_transcribed', 'scan_unverified')),
    verified INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_original_exercises_document
    ON original_exercises(document_id, page, id);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tool_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER REFERENCES documents(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    variant TEXT NOT NULL DEFAULT '',
    input_text TEXT NOT NULL DEFAULT '',
    data_json TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tool_runs_lookup
    ON tool_runs(document_id, kind, variant, id);

CREATE TABLE IF NOT EXISTS flashcards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    front TEXT NOT NULL,
    back TEXT NOT NULL,
    created_at TEXT NOT NULL,
    due_at TEXT NOT NULL,
    interval_days INTEGER NOT NULL DEFAULT 0,
    ease REAL NOT NULL DEFAULT 2.5,
    reviews INTEGER NOT NULL DEFAULT 0,
    streak INTEGER NOT NULL DEFAULT 0,
    last_reviewed TEXT
);

CREATE INDEX IF NOT EXISTS idx_flashcards_document
    ON flashcards(document_id, due_at, id);

CREATE TABLE IF NOT EXISTS quiz_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    test_id INTEGER NOT NULL REFERENCES tests(id) ON DELETE CASCADE,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    score INTEGER NOT NULL,
    total INTEGER NOT NULL,
    answers_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_quiz_attempts_test
    ON quiz_attempts(test_id, id);

CREATE TABLE IF NOT EXISTS activity_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    document_id INTEGER REFERENCES documents(id) ON DELETE SET NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_activity_log_created
    ON activity_log(created_at, id);
"""


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def init_db():
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    config.PDF_DIR.mkdir(parents=True, exist_ok=True)
    config.EXERCISE_CROP_DIR.mkdir(parents=True, exist_ok=True)

    with closing(sqlite3.connect(config.DB_PATH)) as conn:
        with conn:
            conn.executescript(SCHEMA)
            columns = {
                row[1] for row in conn.execute("PRAGMA table_info(documents)")
            }
            if "topic_id" not in columns:
                # Alte Datenbanken: Dokumente bleiben erhalten, nur ohne Thema.
                conn.execute(
                    "ALTER TABLE documents ADD COLUMN topic_id INTEGER "
                    "REFERENCES topics(id) ON DELETE SET NULL"
                )
            if "video_queries" not in columns:
                # Englische Suchbegriffe für Lernvideos (JSON-Liste), lazy erzeugt.
                conn.execute(
                    "ALTER TABLE documents ADD COLUMN video_queries TEXT"
                )
            card_columns = {
                row[1] for row in conn.execute("PRAGMA table_info(flashcards)")
            }
            if card_columns and "last_reviewed" not in card_columns:
                conn.execute("ALTER TABLE flashcards ADD COLUMN last_reviewed TEXT")
            count =conn.execute("SELECT COUNT(*) FROM subjects").fetchone()[0]
            if count == 0:
                conn.executemany(
                    "INSERT INTO subjects (name, created_at) VALUES (?, ?)",
                    [(name, now()) for name in config.DEFAULT_SUBJECTS],
                )
            # Alte Uploads (z. B. „2026 10 26 (Lektion 6) …“) kompakt umbenennen.
            for document_id, title in conn.execute(
                "SELECT id, title FROM documents"
            ).fetchall():
                compact = titles.compact_title(title)
                if compact and compact != title:
                    conn.execute(
                        "UPDATE documents SET title = ? WHERE id = ?",
                        (compact, document_id),
                    )


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(config.DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


# --- Fächer -----------------------------------------------------------------

def list_subjects():
    return get_db().execute(
        """
        SELECT s.*, COUNT(d.id) AS document_count
        FROM subjects s
        LEFT JOIN documents d ON d.subject_id = s.id
        GROUP BY s.id
        ORDER BY s.id
        """
    ).fetchall()


def get_subject(subject_id):
    return get_db().execute(
        "SELECT * FROM subjects WHERE id = ?", (subject_id,)
    ).fetchone()


def add_subject(name):
    db = get_db()
    cursor = db.execute(
        "INSERT INTO subjects (name, created_at) VALUES (?, ?)", (name, now())
    )
    db.commit()
    return cursor.lastrowid


# --- Dokumente --------------------------------------------------------------

def list_documents(subject_id):
    return get_db().execute(
        """
        SELECT d.*,
               EXISTS(
                   SELECT 1 FROM explanations e WHERE e.document_id = d.id
               ) AS has_explanation,
               (SELECT COUNT(*) FROM tests t WHERE t.document_id = d.id) AS test_count,
               (SELECT COUNT(*) FROM original_exercises o
                 WHERE o.document_id = d.id) AS exercise_count
        FROM documents d
        WHERE d.subject_id = ?
        ORDER BY d.id DESC
        """,
        (subject_id,),
    ).fetchall()


def get_document(document_id):
    return get_db().execute(
        "SELECT * FROM documents WHERE id = ?", (document_id,)
    ).fetchone()


def add_document(
    subject_id, title, filename, path, page_count, pages, blocks=None,
    topic_id=None,
):
    db = get_db()
    try:
        cursor = db.execute(
            """
            INSERT INTO documents
                (subject_id, title, filename, path, page_count, processed_pages,
                 pages_json, created_at, topic_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                subject_id,
                title,
                filename,
                path,
                page_count,
                len(pages),
                json.dumps(pages, ensure_ascii=False),
                now(),
                topic_id,
            ),
        )
        document_id = cursor.lastrowid
        if blocks:
            db.executemany(
                """
                INSERT INTO page_blocks
                    (document_id, page, block_id, bbox_json, text, spans_json, kind)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        document_id,
                        block["page"],
                        block["block_id"],
                        json.dumps(block["bbox"], ensure_ascii=False),
                        block.get("text", ""),
                        json.dumps(block.get("spans", []), ensure_ascii=False),
                        block.get("kind", "text"),
                    )
                    for block in blocks
                ],
            )
        db.commit()
        return document_id
    except Exception:
        db.rollback()
        raise


# --- Themen ------------------------------------------------------------------

def list_topics(subject_id):
    return get_db().execute(
        "SELECT * FROM topics WHERE subject_id = ? ORDER BY id",
        (subject_id,),
    ).fetchall()


def get_topic(topic_id):
    return get_db().execute(
        "SELECT * FROM topics WHERE id = ?", (topic_id,)
    ).fetchone()


def add_topic(subject_id, name):
    db = get_db()
    cursor = db.execute(
        "INSERT INTO topics (subject_id, name, created_at) VALUES (?, ?, ?)",
        (subject_id, name, now()),
    )
    db.commit()
    return cursor.lastrowid


def rename_topic(topic_id, name):
    db = get_db()
    db.execute("UPDATE topics SET name = ? WHERE id = ?", (name, topic_id))
    db.commit()


def delete_topic(topic_id):
    """Löscht nur das Thema; die Dokumente landen unter „Ohne Thema“."""
    db = get_db()
    db.execute("UPDATE documents SET topic_id = NULL WHERE topic_id = ?", (topic_id,))
    db.execute("DELETE FROM topics WHERE id = ?", (topic_id,))
    db.commit()


def set_document_topic(document_id, topic_id):
    db = get_db()
    db.execute(
        "UPDATE documents SET topic_id = ? WHERE id = ?", (topic_id, document_id)
    )
    db.commit()


def document_video_queries(document):
    return json.loads(document["video_queries"] or "[]")


def set_video_queries(document_id, queries):
    db = get_db()
    db.execute(
        "UPDATE documents SET video_queries = ? WHERE id = ?",
        (json.dumps(queries, ensure_ascii=False), document_id),
    )
    db.commit()


def document_sort_key(document):
    """Sortierung für Anzeigen: Lektionen numerisch, sonst älteste zuerst."""
    lecture = titles.lecture_key(document["title"]) or titles.lecture_key(
        document["filename"]
    )
    created_at = document["created_at"] or ""
    document_id = int(document["id"])
    if lecture is not None:
        return (0, lecture[0], lecture[1], created_at, document_id)
    return (1, 0, 0, created_at, document_id)


def subject_tree(subject_id):
    """Themen mit ihren Dokumenten (älteste zuerst) plus „Ohne Thema“."""
    documents = sorted(list_documents(subject_id), key=document_sort_key)
    topics = [
        {"topic": topic, "documents": []} for topic in list_topics(subject_id)
    ]
    by_id = {node["topic"]["id"]: node for node in topics}
    loose = []
    for document in documents:
        node = by_id.get(document["topic_id"])
        (node["documents"] if node else loose).append(document)
    return {"topics": topics, "loose": loose, "count": len(documents)}


def delete_document(document_id):
    db = get_db()
    db.execute("DELETE FROM documents WHERE id = ?", (document_id,))
    db.commit()


def document_pages(document):
    pages = json.loads(document["pages_json"])
    # Ältere Uploads wurden noch ohne Umlaut-Reparatur gespeichert.
    for page in pages:
        page["text"] = pdf_reader.fix_latex_umlauts(page.get("text", ""))
    return pages


def document_file(document):
    return config.DATA_DIR / document["path"]


def add_page_blocks(document_id, blocks):
    db = get_db()
    try:
        db.executemany(
            """
            INSERT OR REPLACE INTO page_blocks
                (document_id, page, block_id, bbox_json, text, spans_json, kind)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    document_id,
                    block["page"],
                    block["block_id"],
                    json.dumps(block["bbox"], ensure_ascii=False),
                    block.get("text", ""),
                    json.dumps(block.get("spans", []), ensure_ascii=False),
                    block.get("kind", "text"),
                )
                for block in blocks
            ],
        )
        db.commit()
    except Exception:
        db.rollback()
        raise


def get_page_blocks(document_id):
    rows = get_db().execute(
        """
        SELECT * FROM page_blocks
        WHERE document_id = ?
        ORDER BY page, block_id
        """,
        (document_id,),
    ).fetchall()
    blocks = []
    for row in rows:
        block = dict(row)
        block["text"] = pdf_reader.fix_latex_umlauts(block.get("text"))
        block["bbox"] = json.loads(row["bbox_json"])
        block["spans"] = json.loads(row["spans_json"])
        blocks.append(block)
    return blocks


# --- Originalaufgaben -------------------------------------------------------

def list_original_exercises(document_id):
    return get_db().execute(
        """
        SELECT * FROM original_exercises
        WHERE document_id = ?
        ORDER BY page, id
        """,
        (document_id,),
    ).fetchall()


def get_original_exercise(document_id, exercise_id):
    return get_db().execute(
        """
        SELECT * FROM original_exercises
        WHERE document_id = ? AND id = ?
        """,
        (document_id, exercise_id),
    ).fetchone()


def set_original_exercise_verified(document_id, exercise_id, verified):
    db = get_db()
    cursor = db.execute(
        """
        UPDATE original_exercises
        SET verified = ?
        WHERE document_id = ? AND id = ?
        """,
        (1 if verified else 0, document_id, exercise_id),
    )
    db.commit()
    return cursor.rowcount


def replace_original_exercises(document_id, exercises):
    db = get_db()
    try:
        db.execute(
            "DELETE FROM original_exercises WHERE document_id = ?",
            (document_id,),
        )
        db.executemany(
            """
            INSERT INTO original_exercises
                (document_id, page, label, bbox_json, source_text, image_path,
                 source, verified, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    document_id,
                    exercise["page"],
                    exercise["label"],
                    json.dumps(exercise["bbox"], ensure_ascii=False),
                    exercise["source_text"],
                    exercise["image_path"],
                    exercise["source"],
                    1 if exercise["verified"] else 0,
                    now(),
                )
                for exercise in exercises
            ],
        )
        db.commit()
    except Exception:
        db.rollback()
        raise


# --- Erklärungen ------------------------------------------------------------

def get_explanation(document_id):
    return get_db().execute(
        "SELECT * FROM explanations WHERE document_id = ?", (document_id,)
    ).fetchone()


def save_explanation(document_id, content, model):
    db = get_db()
    db.execute(
        """
        INSERT INTO explanations (document_id, content, model, created_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(document_id) DO UPDATE SET
            content = excluded.content,
            model = excluded.model,
            created_at = excluded.created_at
        """,
        (document_id, content, model, now()),
    )
    db.commit()


# --- Tests ------------------------------------------------------------------

def add_test(document_id, questions, model):
    db = get_db()
    cursor = db.execute(
        """
        INSERT INTO tests (document_id, questions_json, question_count, model, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            document_id,
            json.dumps(questions, ensure_ascii=False),
            len(questions),
            model,
            now(),
        ),
    )
    db.commit()
    return cursor.lastrowid


def list_tests(document_id):
    rows = get_db().execute(
        "SELECT * FROM tests WHERE document_id = ? ORDER BY id DESC",
        (document_id,),
    ).fetchall()
    tests = []
    for row in rows:
        test = dict(row)
        test["questions"] = json.loads(row["questions_json"])
        tests.append(test)
    return tests


def get_test(test_id):
    row = get_db().execute(
        """
        SELECT t.*, d.title AS document_title, d.subject_id,
               s.name AS subject_name
        FROM tests t
        JOIN documents d ON d.id = t.document_id
        JOIN subjects s ON s.id = d.subject_id
        WHERE t.id = ?
        """,
        (test_id,),
    ).fetchone()
    if row is None:
        return None
    test = dict(row)
    test["questions"] = json.loads(row["questions_json"])
    return test


def list_all_tests():
    rows = get_db().execute(
        """
        SELECT t.id, t.document_id, t.question_count, t.model, t.created_at,
               d.title AS document_title, d.subject_id, s.name AS subject_name
        FROM tests t
        JOIN documents d ON d.id = t.document_id
        JOIN subjects s ON s.id = d.subject_id
        ORDER BY t.id DESC
        """
    ).fetchall()
    tests = []
    for row in rows:
        test = dict(row)
        test["attempt_count"] = get_db().execute(
            "SELECT COUNT(*) FROM quiz_attempts WHERE test_id = ?", (test["id"],)
        ).fetchone()[0]
        test["last_attempt"] = get_db().execute(
            """
            SELECT score, total, created_at FROM quiz_attempts
            WHERE test_id = ? ORDER BY id DESC LIMIT 1
            """,
            (test["id"],),
        ).fetchone()
        tests.append(test)
    return tests


# --- Einstellungen -----------------------------------------------------------

def get_setting(key, default=None):
    row = get_db().execute(
        "SELECT value FROM settings WHERE key = ?", (key,)
    ).fetchone()
    return row["value"] if row else default


def set_setting(key, value):
    db = get_db()
    db.execute(
        """
        INSERT INTO settings (key, value) VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (key, str(value)),
    )
    db.commit()


# --- Aktivität & Fortschritt -------------------------------------------------

def log_activity(kind, document_id=None, detail=""):
    db = get_db()
    db.execute(
        """
        INSERT INTO activity_log (kind, document_id, detail, created_at)
        VALUES (?, ?, ?, ?)
        """,
        (kind, document_id, detail[:300], now()),
    )
    db.commit()


def activity_streak():
    """Aufeinanderfolgende Tage mit Lernaktivität (heute oder gestern beginnend)."""
    rows = get_db().execute(
        "SELECT DISTINCT substr(created_at, 1, 10) AS day FROM activity_log "
        "ORDER BY day DESC"
    ).fetchall()
    days = {row["day"] for row in rows}
    if not days:
        return 0
    today = datetime.now().date()
    start = today if today.isoformat() in days else today - timedelta(days=1)
    if start.isoformat() not in days:
        return 0
    streak = 0
    cursor = start
    while cursor.isoformat() in days:
        streak += 1
        cursor -= timedelta(days=1)
    return streak


def dashboard_stats():
    db = get_db()
    one = lambda sql, params=(): db.execute(sql, params).fetchone()[0]
    total_cards = one("SELECT COUNT(*) FROM flashcards")
    due_cards = one(
        "SELECT COUNT(*) FROM flashcards WHERE due_at <= ?", (now(),)
    )
    mastered_cards = one(
        "SELECT COUNT(*) FROM flashcards WHERE interval_days >= 5"
    )
    quiz_count = one("SELECT COUNT(*) FROM quiz_attempts")
    avg_row = db.execute(
        "SELECT AVG(score * 1.0 / total) FROM quiz_attempts WHERE total > 0"
    ).fetchone()[0]
    return {
        "documents": one("SELECT COUNT(*) FROM documents"),
        "subjects": one("SELECT COUNT(*) FROM subjects"),
        "explanation_count": one("SELECT COUNT(*) FROM explanations"),
        "total_cards": total_cards,
        "due_cards": due_cards,
        "mastered_cards": mastered_cards,
        "mastery": round(mastered_cards / total_cards * 100) if total_cards else 0,
        "quiz_attempts": quiz_count,
        "quiz_average": round(avg_row * 100) if avg_row is not None else None,
        "streak": activity_streak(),
    }


# --- Werkzeug-Ergebnisse -----------------------------------------------------

def add_tool_run(document_id, kind, variant, data, model, input_text=""):
    db = get_db()
    cursor = db.execute(
        """
        INSERT INTO tool_runs
            (document_id, kind, variant, input_text, data_json, model, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            document_id,
            kind,
            variant or "",
            input_text or "",
            json.dumps(data, ensure_ascii=False),
            model or "",
            now(),
        ),
    )
    db.commit()
    return cursor.lastrowid


def _tool_row(row):
    if row is None:
        return None
    item = dict(row)
    try:
        item["data"] = json.loads(row["data_json"])
    except (TypeError, ValueError):
        item["data"] = {}
    return item


def latest_tool_run(document_id, kind, variant=""):
    row = get_db().execute(
        """
        SELECT * FROM tool_runs
        WHERE document_id IS ? AND kind = ? AND variant = ?
        ORDER BY id DESC LIMIT 1
        """,
        (document_id, kind, variant or ""),
    ).fetchone()
    return _tool_row(row)


def get_tool_run(run_id):
    return _tool_row(
        get_db().execute("SELECT * FROM tool_runs WHERE id = ?", (run_id,)).fetchone()
    )


def list_tool_runs(document_id, kind, variant=None, limit=20):
    if variant is None:
        rows = get_db().execute(
            """
            SELECT * FROM tool_runs
            WHERE document_id IS ? AND kind = ?
            ORDER BY id DESC LIMIT ?
            """,
            (document_id, kind, limit),
        ).fetchall()
    else:
        rows = get_db().execute(
            """
            SELECT * FROM tool_runs
            WHERE document_id IS ? AND kind = ? AND variant = ?
            ORDER BY id DESC LIMIT ?
            """,
            (document_id, kind, variant or "", limit),
        ).fetchall()
    return [_tool_row(row) for row in rows]


def list_recent_runs(kind, limit=12):
    rows = get_db().execute(
        """
        SELECT r.*, d.title AS document_title, s.name AS subject_name
        FROM tool_runs r
        LEFT JOIN documents d ON d.id = r.document_id
        LEFT JOIN subjects s ON s.id = d.subject_id
        WHERE r.kind = ?
        ORDER BY r.id DESC LIMIT ?
        """,
        (kind, limit),
    ).fetchall()
    return [_tool_row(row) for row in rows]


def _overview_sort_key(document):
    return (
        document["subject_name"] or "",
        *document_sort_key(document),
    )


def documents_with_tool(kind, variant=None):
    """Alle Dokumente mit Kennzahlen zu einem Werkzeug (für Übersichtsseiten)."""
    sql = """
        SELECT d.id, d.title, d.filename, d.created_at, d.subject_id,
               s.name AS subject_name,
               (SELECT COUNT(*) FROM tool_runs r
                 WHERE r.document_id = d.id AND r.kind = ?) AS run_count,
               (SELECT MAX(r.created_at) FROM tool_runs r
                 WHERE r.document_id = d.id AND r.kind = ?) AS last_created
        FROM documents d
        JOIN subjects s ON s.id = d.subject_id
    """
    params = [kind, kind]
    if variant is not None:
        sql += (
            " WHERE EXISTS (SELECT 1 FROM tool_runs r "
            "WHERE r.document_id = d.id AND r.kind = ? AND r.variant = ?)"
        )
        params += [kind, variant]
    rows = get_db().execute(sql, params).fetchall()
    return sorted(rows, key=_overview_sort_key)


def documents_with_cards():
    rows = get_db().execute(
        """
        SELECT d.id, d.title, d.filename, d.created_at, d.subject_id,
               s.name AS subject_name,
               COUNT(f.id) AS card_count,
               SUM(CASE WHEN f.due_at <= ? THEN 1 ELSE 0 END) AS due_count,
               SUM(CASE WHEN f.interval_days >= 5 THEN 1 ELSE 0 END) AS mastered_count,
               MAX(f.created_at) AS last_created
        FROM documents d
        JOIN subjects s ON s.id = d.subject_id
        JOIN flashcards f ON f.document_id = d.id
        GROUP BY d.id
        """,
        (now(),),
    ).fetchall()
    return sorted(rows, key=_overview_sort_key)


def get_document_meta(document_id):
    row = get_db().execute(
        """
        SELECT d.id, d.title, d.subject_id, s.name AS subject_name
        FROM documents d JOIN subjects s ON s.id = d.subject_id
        WHERE d.id = ?
        """,
        (document_id,),
    ).fetchone()
    return row


def all_documents_overview():
    rows = get_db().execute(
        """
        SELECT d.id, d.title, d.filename, d.created_at, d.subject_id,
               s.name AS subject_name,
               EXISTS(SELECT 1 FROM explanations e WHERE e.document_id = d.id) AS has_explanation,
               (SELECT COUNT(*) FROM flashcards f WHERE f.document_id = d.id) AS card_count,
               (SELECT COUNT(*) FROM tests t WHERE t.document_id = d.id) AS test_count
        FROM documents d
        JOIN subjects s ON s.id = d.subject_id
        """
    ).fetchall()
    return sorted(rows, key=_overview_sort_key)


# --- Flashcards --------------------------------------------------------------

def replace_flashcards(document_id, cards):
    """Ersetzt das Deck eines Dokuments durch frisch erzeugte Karten."""
    db = get_db()
    timestamp = now()
    try:
        db.execute("DELETE FROM flashcards WHERE document_id = ?", (document_id,))
        db.executemany(
            """
            INSERT INTO flashcards
                (document_id, front, back, created_at, due_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (document_id, card["front"], card["back"], timestamp, timestamp)
                for card in cards
            ],
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return len(cards)


def add_flashcard(document_id, front, back):
    db = get_db()
    timestamp = now()
    cursor = db.execute(
        """
        INSERT INTO flashcards (document_id, front, back, created_at, due_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (document_id, front, back, timestamp, timestamp),
    )
    db.commit()
    return cursor.lastrowid


def list_flashcards(document_id, due_only=False):
    sql = "SELECT * FROM flashcards WHERE document_id = ?"
    params = [document_id]
    if due_only:
        sql += " AND due_at <= ?"
        params.append(now())
    sql += " ORDER BY due_at, id"
    return get_db().execute(sql, params).fetchall()


def get_flashcard(card_id):
    return get_db().execute(
        "SELECT * FROM flashcards WHERE id = ?", (card_id,)
    ).fetchone()


def delete_flashcard(card_id):
    db = get_db()
    db.execute("DELETE FROM flashcards WHERE id = ?", (card_id,))
    db.commit()


def review_flashcard(card_id, rating):
    """Spaced repetition: again (sofort), good (Tage), easy (länger)."""
    card = get_flashcard(card_id)
    if card is None:
        return None
    rating = (rating or "good").lower()
    interval = int(card["interval_days"] or 0)
    ease = float(card["ease"] or 2.5)
    reviews = int(card["reviews"] or 0)
    streak = int(card["streak"] or 0)
    now_dt = datetime.now()

    if rating == "again":
        interval = 0
        due = now_dt + timedelta(minutes=10)
        ease = max(1.3, ease - 0.2)
        streak = 0
    elif rating == "easy":
        interval = max(2, round((interval or 1) * max(ease, 2.0) * 1.3))
        due = now_dt + timedelta(days=interval)
        ease = min(3.5, ease + 0.15)
        streak += 1
    else:
        rating = "good"
        if reviews == 0 or interval <= 0:
            interval = 1
        else:
            interval = min(120, max(1, round(interval * ease)))
        due = now_dt + timedelta(days=interval)
        streak += 1

    db = get_db()
    db.execute(
        """
        UPDATE flashcards
        SET interval_days = ?, ease = ?, reviews = ?, streak = ?,
            due_at = ?, last_reviewed = ?
        WHERE id = ?
        """,
        (
            interval,
            ease,
            reviews + 1,
            streak,
            due.strftime("%Y-%m-%d %H:%M:%S"),
            now_dt.strftime("%Y-%m-%d %H:%M:%S"),
            card_id,
        ),
    )
    db.commit()
    return get_flashcard(card_id)


def document_tool_summary(document_id):
    """Kleine Kennzahlen für die Dokumentseite."""
    db = get_db()
    one = lambda sql, params=(): db.execute(sql, params).fetchone()[0]
    total = one("SELECT COUNT(*) FROM flashcards WHERE document_id = ?", (document_id,))
    due = one(
        "SELECT COUNT(*) FROM flashcards WHERE document_id = ? AND due_at <= ?",
        (document_id, now()),
    )
    mastered = one(
        "SELECT COUNT(*) FROM flashcards WHERE document_id = ? AND interval_days >= 5",
        (document_id,),
    )
    return {
        "cards": total,
        "due": due,
        "mastered": mastered,
        "mastery": round(mastered / total * 100) if total else 0,
    }


# --- Quiz-Versuche -----------------------------------------------------------

def add_quiz_attempt(test_id, document_id, score, total, answers):
    db = get_db()
    cursor = db.execute(
        """
        INSERT INTO quiz_attempts
            (test_id, document_id, score, total, answers_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            test_id,
            document_id,
            int(score),
            int(total),
            json.dumps(answers, ensure_ascii=False),
            now(),
        ),
    )
    db.commit()
    return cursor.lastrowid


def list_quiz_attempts(test_id, limit=10):
    rows = get_db().execute(
        "SELECT * FROM quiz_attempts WHERE test_id = ? ORDER BY id DESC LIMIT ?",
        (test_id, limit),
    ).fetchall()
    attempts = []
    for row in rows:
        attempt = dict(row)
        try:
            attempt["answers"] = json.loads(row["answers_json"])
        except (TypeError, ValueError):
            attempt["answers"] = []
        attempts.append(attempt)
    return attempts


def latest_quiz_attempt(test_id):
    attempts = list_quiz_attempts(test_id, limit=1)
    return attempts[0] if attempts else None
