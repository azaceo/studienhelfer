"""Upload-Tests für echte PDFs, beschädigte Dateien und Fehlermeldungen."""

import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import jsonschema
import pymupdf

TEST_DATA = Path(tempfile.mkdtemp(prefix="studienhelfer-upload-test-"))
os.environ["STUDIENHELFER_DATA_DIR"] = str(TEST_DATA)

import ai_core  # noqa: E402
import app as app_module  # noqa: E402
import config  # noqa: E402
import pdf_reader  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def make_text_pdf(path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(
        pymupdf.Rect(60, 60, 535, 780),
        "Quadratische Funktionen\n\nBeispiel: f(x) = x^2.\n\n"
        "Übungsaufgabe 1: Bestimme f(3).",
        fontsize=12,
        fontname="helv",
    )
    doc.save(path)
    doc.close()


def make_scanned_pdf(path):
    source = pymupdf.open()
    page = source.new_page()
    page.insert_textbox(
        pymupdf.Rect(60, 60, 535, 780),
        "Gescannte Seite\n\nBeispiel: a = Delta v / Delta t.\n\n"
        "Aufgabe 2: Berechne a.",
        fontsize=13,
        fontname="helv",
    )
    png = page.get_pixmap(dpi=120).tobytes("png")
    source.close()

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(page.rect, stream=png)
    doc.save(path)
    doc.close()


def make_script_pdf(path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "x", fontsize=12, fontname="helv")
    page.insert_text((80, 66), "2", fontsize=8, fontname="helv")
    page.insert_text((72, 100), "H", fontsize=12, fontname="helv")
    page.insert_text((80, 106), "2", fontsize=8, fontname="helv")
    page.insert_text((86, 100), "O", fontsize=12, fontname="helv")
    page.insert_text((72, 130), "Aufgabe 1: Test.", fontsize=12, fontname="helv")
    doc.save(path)
    doc.close()


def make_exercise_quality_pdf(path):
    """Erzeugt mehrseitige Aufgaben mit Spalten, Brüchen und Formeln."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox(
        pymupdf.Rect(50, 50, 285, 780),
        "Aufgabe 1: Berechne die Summe.\n\n"
        "a) 1/2 + 1/3\n"
        "b) 2/5 + 1/10",
        fontsize=11,
        fontname="helv",
    )
    page.insert_textbox(
        pymupdf.Rect(310, 50, 545, 780),
        "Aufgabe 2: Bestimme die Masse.\n\n"
        "a) 235U\n"
        "b) 14C",
        fontsize=11,
        fontname="helv",
    )

    page = doc.new_page(width=595, height=842)
    page.insert_textbox(
        pymupdf.Rect(50, 50, 545, 780),
        "Aufgabe 3: Ein Bruch über zwei Seiten.\n\n"
        "Teil 1: 3/4.",
        fontsize=11,
        fontname="helv",
    )

    page = doc.new_page(width=595, height=842)
    page.insert_textbox(
        pymupdf.Rect(50, 50, 545, 780),
        "Aufgabe 3 (Fortsetzung):\n\n"
        "Teil 2: 3/4 + 1/4.",
        fontsize=11,
        fontname="helv",
    )

    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 72), "Aufgabe 4: Isotope.", fontsize=11, fontname="helv")
    page.insert_text((72, 100), "H", fontsize=12, fontname="helv")
    page.insert_text((80, 106), "2", fontsize=8, fontname="helv")
    page.insert_text((86, 100), "O", fontsize=12, fontname="helv")
    page.insert_text((72, 130), "14", fontsize=8, fontname="helv")
    page.insert_text((80, 136), "C", fontsize=12, fontname="helv")
    page.insert_text((72, 160), "235", fontsize=8, fontname="helv")
    page.insert_text((86, 166), "U", fontsize=12, fontname="helv")
    doc.save(path)
    doc.close()


def make_many_pages_pdf(path, count=45):
    doc = pymupdf.open()
    for index in range(count):
        page = doc.new_page()
        page.insert_text(
            (72, 72),
            f"Seite {index + 1}: Testinhalt für die vollständige Verarbeitung.",
            fontsize=11,
            fontname="helv",
        )
    doc.save(path)
    doc.close()


def make_diagram_pdf(path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text(
        (72, 72),
        "Dieser Text ist lang genug, um als Textseite zu gelten. "
        "Zusätzlich gibt es ein Diagramm.",
        fontsize=11,
        fontname="helv",
    )
    for index in range(6):
        y = 150 + index * 15
        page.draw_line((72, y), (300, y + 40), color=(0.2, 0.4, 0.8))
    doc.save(path)
    doc.close()


def make_encrypted_pdf(path):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_textbox(
        pymupdf.Rect(60, 60, 535, 780),
        "Passwortgeschütztes Dokument",
        fontsize=12,
        fontname="helv",
    )
    doc.save(
        path,
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw="owner-secret",
        user_pw="user-secret",
    )
    doc.close()


class UploadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = Path(tempfile.mkdtemp(prefix="studienhelfer-upload-cases-"))
        cls.text_pdf = cls.work / "text.pdf"
        cls.scanned_pdf = cls.work / "scan.pdf"
        cls.encrypted_pdf = cls.work / "encrypted.pdf"
        make_text_pdf(cls.text_pdf)
        make_scanned_pdf(cls.scanned_pdf)
        make_encrypted_pdf(cls.encrypted_pdf)
        cls.text_bytes = cls.text_pdf.read_bytes()
        cls.client = app_module.app.test_client()
        cls.csrf_token = "test-csrf-token"
        with cls.client.session_transaction() as session:
            session["csrf_token"] = cls.csrf_token

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.work, ignore_errors=True)
        shutil.rmtree(TEST_DATA, ignore_errors=True)

    def upload(self, filename, data, mimetype="application/pdf", field="pdf"):
        payload = (
            {field: (io.BytesIO(data), filename, mimetype)} if field else {}
        )
        return self.post(
            "/subjects/2/upload",
            data=payload,
            content_type="multipart/form-data",
            follow_redirects=True,
        )

    def post(self, *args, **kwargs):
        headers = dict(kwargs.pop("headers", {}) or {})
        headers.setdefault("X-CSRF-Token", self.csrf_token)
        return self.client.post(*args, headers=headers, **kwargs)

    def assert_flash(self, response, text):
        self.assertEqual(response.status_code, 200)
        self.assertIn(text, response.get_data(as_text=True))

    def test_post_without_csrf_token_is_rejected(self):
        response = self.client.post("/subjects", data={"name": "Ohne Token"})
        self.assertEqual(response.status_code, 400)
        html = response.get_data(as_text=True)
        self.assertIn("Sicherheitsprüfung", html)
        self.assertNotIn("Traceback", html)

    def test_forms_expose_csrf_token(self):
        index = self.client.get("/")
        self.assertIn('name="csrf-token"', index.get_data(as_text=True))
        self.assertIn('name="csrf_token"', index.get_data(as_text=True))

        subject = self.client.get("/subjects/2")
        self.assertIn('name="csrf_token"', subject.get_data(as_text=True))

    def test_unexpected_error_shows_friendly_page_without_traceback(self):
        with patch.object(
            app_module.db, "list_subjects", side_effect=RuntimeError("kaputt")
        ):
            response = self.client.get("/")
        self.assertEqual(response.status_code, 500)
        html = response.get_data(as_text=True)
        self.assertIn("unerwarteter Fehler", html)
        self.assertNotIn("Traceback", html)

    def test_upload_parse_error_does_not_leak_a_traceback(self):
        with patch.object(
            app_module.pdf_reader,
            "read_pdf",
            side_effect=app_module.pdf_reader.PDFError(
                "Die PDF-Datei konnte nicht gelesen werden."
            ),
        ):
            response = self.upload("broken.pdf", self.text_bytes)
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertIn("konnte nicht gelesen werden", html)
        self.assertNotIn("Traceback", html)

    def test_text_pdf_is_accepted(self):
        response = self.upload("text.pdf", self.text_bytes)
        self.assert_flash(response, "PDF hochgeladen")

    def test_scanned_pdf_is_accepted(self):
        response = self.upload("scan.pdf", self.scanned_pdf.read_bytes())
        self.assert_flash(response, "PDF hochgeladen")

    def test_uppercase_extension_is_accepted(self):
        response = self.upload("TEXT.PDF", self.text_bytes)
        self.assert_flash(response, "PDF hochgeladen")

    def test_spaces_and_umlauts_in_filename_are_accepted(self):
        response = self.upload("Übungsblatt Größenänderung 2026.PDF", self.text_bytes)
        self.assert_flash(response, "PDF hochgeladen")

    def test_extra_bytes_before_header_are_accepted(self):
        # Die PDF-Spezifikation erlaubt den Header innerhalb der ersten 1024 Bytes.
        data = b"Scan-Vorschau\n" * 71  # 1000 Bytes
        data += self.text_bytes
        self.assertLess(data.index(b"%PDF-"), 1024)
        response = self.upload("preview.pdf", data)
        self.assert_flash(response, "PDF hochgeladen")

    def test_wrong_browser_content_type_is_ignored(self):
        response = self.upload(
            "wrong-mime.pdf", self.text_bytes, mimetype="application/octet-stream"
        )
        self.assert_flash(response, "PDF hochgeladen")

    def test_no_file_selected(self):
        response = self.upload("", b"", field=None)
        self.assert_flash(response, "Bitte eine PDF-Datei auswählen")

    def test_wrong_form_field_is_reported_as_no_file(self):
        response = self.upload("text.pdf", self.text_bytes, field="datei")
        self.assert_flash(response, "Bitte eine PDF-Datei auswählen")

    def test_empty_file_is_reported(self):
        response = self.upload("leer.pdf", b"")
        self.assert_flash(response, "Die Datei ist leer")

    def test_wrong_extension_is_reported(self):
        response = self.upload("notizen.txt", self.text_bytes)
        self.assert_flash(response, "Es werden nur PDF-Dateien unterstützt")

    def test_non_pdf_content_is_reported(self):
        response = self.upload("notizen.pdf", b"Das ist nur Text, kein PDF.")
        self.assert_flash(response, "Die Datei ist kein PDF")

    def test_html_page_renamed_pdf_is_reported_as_html(self):
        data = (FIXTURES / "html-page.pdf").read_bytes()
        response = self.upload("moodle-seite.pdf", data)
        self.assert_flash(response, "Moodle-Anmeldeseite")
        self.assertNotIn("kein gültiges PDF", response.get_data(as_text=True))

    def test_word_document_renamed_pdf_is_reported_as_office(self):
        data = (FIXTURES / "word-document.docx").read_bytes()
        response = self.upload("lebenslauf.pdf", data)
        self.assert_flash(response, "ZIP-/Office-Dokument")

    def test_pdf_header_after_1024_bytes_is_reported(self):
        data = b"x" * 1024 + self.text_bytes
        response = self.upload("spaeter-header.pdf", data)
        self.assert_flash(response, "1024 Bytes")

    def test_libreoffice_exported_pdf_is_accepted(self):
        data = (FIXTURES / "libreoffice-realworld.pdf").read_bytes()
        response = self.upload("libreoffice-realworld.pdf", data)
        self.assert_flash(response, "PDF hochgeladen")

    def test_rasterized_scan_pdf_is_accepted(self):
        data = (FIXTURES / "scan-photo.pdf").read_bytes()
        response = self.upload("scan-photo.pdf", data)
        self.assert_flash(response, "PDF hochgeladen")

    def test_pdf_reader_does_not_accept_a_non_pdf_document(self):
        with self.assertRaises(pdf_reader.PDFError) as context:
            pdf_reader.read_pdf(FIXTURES / "html-page.pdf")
        self.assertIn("kein PDF", str(context.exception))

    def test_damaged_pdf_is_reported(self):
        response = self.upload("kaputt.pdf", b"%PDF-1.7\n" + b"kaputt" * 200)
        self.assert_flash(response, "beschädigt")

    def test_password_protected_pdf_is_reported(self):
        response = self.upload("secret.pdf", self.encrypted_pdf.read_bytes())
        self.assert_flash(response, "passwortgeschützt")

    def test_file_too_large_is_reported_by_route(self):
        old_limit = config.MAX_PDF_MB
        config.MAX_PDF_MB = 1
        try:
            response = self.upload(
                "zu-gross.pdf", b"%PDF-1.7\n" + b"0" * (1024 * 1024 + 100)
            )
            self.assert_flash(response, "zu groß")
        finally:
            config.MAX_PDF_MB = old_limit

    def test_file_too_large_is_reported_by_flask(self):
        old_limit = app_module.app.config["MAX_CONTENT_LENGTH"]
        app_module.app.config["MAX_CONTENT_LENGTH"] = 1024
        try:
            response = self.upload("zu-gross.pdf", b"0" * 2048)
            self.assert_flash(response, "zu groß")
        finally:
            app_module.app.config["MAX_CONTENT_LENGTH"] = old_limit

    def test_markdown_output_is_sanitized(self):
        html = app_module.markdown_filter(
            '<script>alert("x")</script>\n\n'
            '<img src="x" onerror="alert(1)">\n\n'
            '[klick](javascript:alert(1))\n\n'
            "**fett** und $x^2 + H_2O$"
        )
        lower = html.lower()
        self.assertNotIn("<script", lower)
        self.assertNotIn("onerror", lower)
        self.assertNotIn("javascript:", lower)
        self.assertIn("<strong>fett</strong>", html)
        self.assertIn("arithmatex", html)
        self.assertIn("x^2 + H_2O", html)

    def test_list_directly_under_a_sentence_becomes_a_list(self):
        # So schreibt das Modell Formelzeichen-Erklärungen.
        html = app_module.markdown_filter(
            "Hier bedeutet:\n- $G$: die Größe\n- $[G]$: die Einheit\n"
            "  - eingerückt\n\n**Merke:** Zahl und Einheit.\n"
            "Schritte:\n1. messen\n2. rechnen"
        )
        self.assertIn("<p>Hier bedeutet:</p>", html)
        self.assertEqual(html.count("<li>"), 5)
        self.assertIn("<strong>Merke:</strong>", html)
        self.assertNotIn("<li>Hier", html)

    def test_invalid_multiple_choice_is_dropped(self):
        questions = ai_core.normalise_questions(
            [
                {
                    "typ": "multiple_choice",
                    "frage": "Kaputte MC",
                    "optionen": ["nur eine"],
                    "richtige_option": 0,
                    "antwort": "A",
                    "source_page": 1,
                    "is_new": True,
                },
                {
                    "typ": "multiple_choice",
                    "frage": "Index außerhalb",
                    "optionen": ["A", "B"],
                    "richtige_option": 9,
                    "antwort": "A",
                    "source_page": 1,
                    "is_new": True,
                },
                {
                    "typ": "offen",
                    "frage": "Gültige offene Frage",
                    "optionen": [],
                    "richtige_option": -1,
                    "antwort": "Antwort",
                    "source_page": 1,
                    "is_new": True,
                },
            ]
        )
        self.assertEqual([q["frage"] for q in questions], ["Gültige offene Frage"])
        self.assertEqual(questions[0]["typ"], "offen")

    def test_claude_test_output_is_schema_validated_and_retried(self):
        from providers.claude import ClaudeProvider

        valid = {
            "questions": [
                {
                    "typ": "offen",
                    "frage": "Neue Frage",
                    "optionen": [],
                    "richtige_option": -1,
                    "antwort": "Neue Antwort",
                    "source_page": 1,
                    "is_new": True,
                }
            ]
        }
        responses = [
            {"questions": [{"typ": "offen", "frage": "Unvollständig"}]},
            valid,
        ]
        calls = []

        class FakeResponse:
            def __init__(self, text):
                self.content = [SimpleNamespace(type="text", text=text)]

        provider = ClaudeProvider()

        def fake_request(messages, output_config=None):
            calls.append((messages, output_config))
            return FakeResponse(json.dumps(responses[len(calls) - 1]))

        provider._request = fake_request
        questions = provider._ask_for_questions(
            [{"role": "user", "content": "Material"}],
            output_config={"format": {"type": "json_schema"}},
        )

        self.assertEqual(len(calls), 2)
        self.assertEqual(questions[0]["frage"], "Neue Frage")
        self.assertEqual(calls[1][0][-1]["role"], "user")

    def test_db_failure_removes_stored_pdf(self):
        before = set((TEST_DATA / "pdfs").rglob("*.pdf"))
        with patch.object(
            app_module.db, "add_document", side_effect=RuntimeError("db down")
        ), patch.object(app_module.app.logger, "exception"):
            response = self.upload("db-fehler.pdf", self.text_bytes)
        self.assert_flash(response, "konnte aber nicht gespeichert werden")
        after = set((TEST_DATA / "pdfs").rglob("*.pdf"))
        self.assertEqual(before, after)

    def test_upload_writes_a_quiet_log_line(self):
        response = self.upload("log-test.pdf", self.text_bytes)
        self.assert_flash(response, "PDF hochgeladen")
        log = (TEST_DATA / "upload.log").read_text(encoding="utf-8")
        self.assertIn("filename='log-test.pdf'", log)
        self.assertIn("result=ok", log)

    def test_secret_key_is_not_the_old_static_default(self):
        self.assertNotEqual(config.SECRET_KEY, "studienhelfer-lokal")
        self.assertGreaterEqual(len(config.SECRET_KEY), 32)

    def test_superscript_and_subscript_are_reconstructed(self):
        path = self.work / "scripts.pdf"
        make_script_pdf(path)
        blocks = pdf_reader.extract_page_blocks(path)
        text = "\n".join(block["text"] for block in blocks)
        self.assertIn("x²", text)
        self.assertIn("H₂O", text)

    def test_original_text_is_exact_block_concatenation(self):
        blocks = pdf_reader.extract_page_blocks(self.text_pdf)
        grouped = pdf_reader.group_blocks_by_page(blocks)
        selected = grouped[1]
        source = pdf_reader.source_text_from_blocks(selected)
        expected = "\n".join(
            block["text"]
            for block in selected
            if block["kind"] == "text" and block["text"]
        )
        self.assertEqual(source, expected)

    def test_multi_column_exercises_keep_reading_order_and_exact_text(self):
        path = self.work / "exercise-quality.pdf"
        make_exercise_quality_pdf(path)
        blocks = pdf_reader.extract_page_blocks(path)
        grouped = pdf_reader.group_blocks_by_page(blocks)

        page_one = [block["text"] for block in grouped[1]]
        self.assertEqual(
            page_one,
            [
                "Aufgabe 1: Berechne die Summe.",
                "a) 1/2 + 1/3\nb) 2/5 + 1/10",
                "Aufgabe 2: Bestimme die Masse.",
                "a) 235U\nb) 14C",
            ],
        )
        self.assertEqual(
            pdf_reader.source_text_from_blocks(grouped[1]),
            "\n".join(page_one),
        )
        self.assertIn("Teil 1: 3/4.", pdf_reader.source_text_from_blocks(grouped[2]))
        self.assertNotIn(
            "Teil 2", pdf_reader.source_text_from_blocks(grouped[2])
        )
        self.assertIn(
            "Teil 2: 3/4 + 1/4.",
            pdf_reader.source_text_from_blocks(grouped[3]),
        )

        chemistry = pdf_reader.source_text_from_blocks(grouped[4])
        self.assertIn("H₂O", chemistry)
        self.assertIn("¹⁴C", chemistry)
        self.assertIn("²³⁵U", chemistry)

        self.upload("exercise-quality.pdf", path.read_bytes())
        with app_module.app.app_context():
            document_id = app_module.db.list_documents(2)[0]["id"]

        anchors = [
            {
                "page": 1,
                "first_block_id": 0,
                "last_block_id": 1,
                "label": "Aufgabe 1",
            },
            {
                "page": 1,
                "first_block_id": 2,
                "last_block_id": 3,
                "label": "Aufgabe 2",
            },
            {
                "page": 2,
                "first_block_id": 0,
                "last_block_id": 1,
                "label": "Aufgabe 3 (Teil 1)",
            },
            {
                "page": 3,
                "first_block_id": 0,
                "last_block_id": 1,
                "label": "Aufgabe 3 (Teil 2)",
            },
            {
                "page": 4,
                "first_block_id": 0,
                "last_block_id": 3,
                "label": "Aufgabe 4",
            },
        ]
        with patch.object(
            app_module.ai, "find_exercises", return_value=anchors
        ), patch.object(app_module.ai, "supports_vision", return_value=False):
            result = self.post(
                f"/documents/{document_id}/exercises",
                headers={"Accept": "application/json"},
            )

        self.assertEqual(result.status_code, 200)
        with app_module.app.app_context():
            exercises = app_module.db.list_original_exercises(document_id)
            stored_blocks = app_module.db.get_page_blocks(document_id)

        self.assertEqual(len(exercises), len(anchors))
        by_page = pdf_reader.group_blocks_by_page(stored_blocks)
        for exercise, anchor in zip(exercises, anchors):
            selected = [
                block
                for block in by_page[anchor["page"]]
                if anchor["first_block_id"]
                <= int(block["block_id"])
                <= anchor["last_block_id"]
            ]
            expected = "\n".join(
                block["text"]
                for block in selected
                if block.get("kind", "text") == "text" and block["text"]
            )
            self.assertEqual(exercise["source_text"], expected)
            crop = pymupdf.Rect(json.loads(exercise["bbox_json"]))
            for block in selected:
                block_rect = pymupdf.Rect(block["bbox"])
                self.assertLessEqual(crop.x0, block_rect.x0)
                self.assertLessEqual(crop.y0, block_rect.y0)
                self.assertGreaterEqual(crop.x1, block_rect.x1)
                self.assertGreaterEqual(crop.y1, block_rect.y1)

    def test_anchor_validation_reports_duplicate_overlap_and_out_of_range(self):
        path = self.work / "anchor-robustness.pdf"
        make_exercise_quality_pdf(path)
        grouped = pdf_reader.group_blocks_by_page(
            pdf_reader.extract_page_blocks(path)
        )
        base = {
            "page": 1,
            "first_block_id": 0,
            "last_block_id": 1,
            "label": "Aufgabe 1",
        }

        with self.assertRaises(ValueError) as context:
            ai_core.validate_exercise_anchors(
                {
                    "exercises": [
                        {
                            **base,
                            "page": 99,
                        }
                    ]
                },
                grouped,
            )
        self.assertIn("Anker 1", str(context.exception))
        self.assertIn("Seite 99", str(context.exception))

        with self.assertRaises(ValueError) as context:
            ai_core.validate_exercise_anchors(
                {
                    "exercises": [
                        base,
                        {**base, "label": "Aufgabe 1 doppelt"},
                    ]
                },
                grouped,
            )
        self.assertIn("überschneidet", str(context.exception))

        with self.assertRaises(ValueError) as context:
            ai_core.validate_exercise_anchors(
                {
                    "exercises": [
                        base,
                        {
                            "page": 1,
                            "first_block_id": 1,
                            "last_block_id": 2,
                            "label": "Aufgabe 1b",
                        },
                    ]
                },
                grouped,
            )
        self.assertIn("überschneidet", str(context.exception))

        with self.assertRaises(ValueError) as context:
            ai_core.validate_exercise_anchors(
                {
                    "exercises": [
                        {
                            "page": 1,
                            "first_block_id": 99,
                            "last_block_id": 99,
                            "label": "Kaputt",
                        }
                    ]
                },
                grouped,
            )
        self.assertIn("Block-ID", str(context.exception))

    def test_anchor_retry_then_reports_the_failed_anchor(self):
        from providers.nim import NimProvider

        path = self.work / "anchor-retry.pdf"
        make_exercise_quality_pdf(path)
        grouped = pdf_reader.group_blocks_by_page(
            pdf_reader.extract_page_blocks(path)
        )
        invalid = {
            "exercises": [
                {
                    "page": 99,
                    "first_block_id": 0,
                    "last_block_id": 1,
                    "label": "Kaputter Anker",
                }
            ]
        }
        valid = {
            "exercises": [
                {
                    "page": 1,
                    "first_block_id": 0,
                    "last_block_id": 1,
                    "label": "Aufgabe 1",
                }
            ]
        }
        responses = [json.dumps(invalid), json.dumps(valid)]
        calls = []

        class FakeResponse:
            def __init__(self, text):
                self.choices = [
                    SimpleNamespace(
                        message=SimpleNamespace(content=text)
                    )
                ]

        provider = NimProvider()

        def fake_chat(messages, response_format=None, model=None):
            calls.append(messages)
            return FakeResponse(responses.pop(0))

        provider._chat = fake_chat
        result = provider._ask_for_structured(
            [{"role": "user", "content": "Anker"}],
            None,
            lambda data: ai_core.validate_exercise_anchors(data, grouped),
        )
        self.assertEqual(result[0]["label"], "Aufgabe 1")
        self.assertEqual(len(calls), 2)

        calls.clear()
        responses.extend([json.dumps(invalid), json.dumps(invalid)])
        provider._chat = fake_chat
        with self.assertRaises(ai_core.AIError) as context:
            provider._ask_for_structured(
                [{"role": "user", "content": "Anker"}],
                None,
                lambda data: ai_core.validate_exercise_anchors(data, grouped),
            )
        self.assertIn("Kaputter Anker", str(context.exception))
        self.assertIn("Seite 99", str(context.exception))
        self.assertEqual(len(calls), 2)

    def test_old_schema_document_can_detect_exercises_twice(self):
        import sqlite3

        path = TEST_DATA / "old-schema.pdf"
        make_text_pdf(path)
        old_db = self.work / "old-schema.db"
        old_schema = """
        CREATE TABLE subjects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL
        );
        CREATE TABLE documents (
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
        CREATE TABLE explanations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            document_id INTEGER NOT NULL UNIQUE REFERENCES documents(id) ON DELETE CASCADE,
            content TEXT NOT NULL,
            model TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE tests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            questions_json TEXT NOT NULL,
            question_count INTEGER NOT NULL,
            model TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
        pages = [
            {
                "page": 1,
                "text": "Alte Aufgabe 1: Bestimme den Wert.",
                "has_graphics": False,
            }
        ]
        with sqlite3.connect(old_db) as conn:
            conn.executescript(old_schema)
            conn.execute(
                "INSERT INTO subjects (name, created_at) VALUES (?, ?)",
                ("Mathematik", "2026-01-01 00:00:00"),
            )
            conn.execute(
                """
                INSERT INTO documents
                    (subject_id, title, filename, path, page_count,
                     processed_pages, pages_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    1,
                    "Altes Dokument",
                    "old-schema.pdf",
                    "old-schema.pdf",
                    1,
                    1,
                    json.dumps(pages, ensure_ascii=False),
                    "2026-01-01 00:00:00",
                ),
            )

        with patch.object(config, "DB_PATH", old_db):
            with app_module.app.app_context():
                app_module.db.init_db()
                document_id = app_module.db.list_documents(1)[0]["id"]

            anchor_block = next(
                block
                for block in pdf_reader.extract_page_blocks(path)
                if "Übungsaufgabe" in block["text"]
            )
            anchor = [
                {
                    "page": 1,
                    "first_block_id": anchor_block["block_id"],
                    "last_block_id": anchor_block["block_id"],
                    "label": "Aufgabe 1",
                }
            ]
            with patch.object(
                app_module.ai, "find_exercises", return_value=anchor
            ), patch.object(
                app_module.ai, "supports_vision", return_value=False
            ):
                first = self.post(
                    f"/documents/{document_id}/exercises",
                    headers={"Accept": "application/json"},
                )
                second = self.post(
                    f"/documents/{document_id}/exercises",
                    headers={"Accept": "application/json"},
                )

            self.assertEqual(first.status_code, 200, first.get_json())
            self.assertEqual(second.status_code, 200)
            with app_module.app.app_context():
                exercises = app_module.db.list_original_exercises(
                    document_id
                )
                blocks = app_module.db.get_page_blocks(document_id)
            self.assertEqual(len(exercises), 1)
            self.assertEqual(exercises[0]["source_text"], anchor_block["text"])
            self.assertTrue(blocks)

    def test_exercise_anchor_validation_rejects_bad_ids(self):
        path = self.work / "anchors.pdf"
        make_script_pdf(path)
        grouped = pdf_reader.group_blocks_by_page(
            pdf_reader.extract_page_blocks(path)
        )
        anchors = ai_core.validate_exercise_anchors(
            {
                "exercises": [
                    {
                        "page": 1,
                        "first_block_id": 0,
                        "last_block_id": 0,
                        "label": "Aufgabe 1",
                    }
                ]
            },
            grouped,
        )
        self.assertEqual(anchors[0]["label"], "Aufgabe 1")

        with self.assertRaises(ValueError):
            ai_core.validate_exercise_anchors(
                {
                    "exercises": [
                        {
                            "page": 1,
                            "first_block_id": 99,
                            "last_block_id": 99,
                            "label": "Kaputt",
                        }
                    ]
                },
                grouped,
            )

    def test_original_exercises_route_stores_exact_crop_and_text(self):
        response = self.upload("original.pdf", self.text_bytes)
        self.assert_flash(response, "Originalaufgaben")
        with app_module.app.app_context():
            document_id = app_module.db.list_documents(2)[0]["id"]

        anchors = [
            {
                "page": 1,
                "first_block_id": 0,
                "last_block_id": 0,
                "label": "Aufgabe 1",
            }
        ]
        with patch.object(
            app_module.ai, "find_exercises", return_value=anchors
        ), patch.object(app_module.ai, "supports_vision", return_value=False):
            result = self.post(
                f"/documents/{document_id}/exercises",
                headers={"Accept": "application/json"},
            )

        self.assertEqual(result.status_code, 200)
        self.assertTrue(result.get_json()["ok"])
        with app_module.app.app_context():
            exercises = app_module.db.list_original_exercises(document_id)
        self.assertEqual(len(exercises), 1)
        self.assertEqual(exercises[0]["source"], "text")
        self.assertEqual(exercises[0]["verified"], 1)
        self.assertTrue(exercises[0]["source_text"])
        self.assertTrue(
            (TEST_DATA / exercises[0]["image_path"]).exists()
        )

    def test_scan_falls_back_to_full_page_crop_without_vision(self):
        self.upload("scan-fallback.pdf", self.scanned_pdf.read_bytes())
        with app_module.app.app_context():
            document_id = app_module.db.list_documents(2)[0]["id"]

        with patch.object(
            app_module.ai, "find_exercises", return_value=[]
        ), patch.object(app_module.ai, "supports_vision", return_value=False):
            result = self.post(
                f"/documents/{document_id}/exercises",
                headers={"Accept": "application/json"},
            )

        self.assertEqual(result.status_code, 200)
        with app_module.app.app_context():
            exercises = app_module.db.list_original_exercises(document_id)
        self.assertEqual(len(exercises), 1)
        self.assertEqual(exercises[0]["source"], "scan_unverified")
        self.assertEqual(exercises[0]["verified"], 0)
        self.assertTrue((TEST_DATA / exercises[0]["image_path"]).exists())

    def test_scan_vision_route_uses_mocked_model_and_marks_unverified(self):
        self.upload("scan-vision.pdf", self.scanned_pdf.read_bytes())
        with app_module.app.app_context():
            document_id = app_module.db.list_documents(2)[0]["id"]

        found = [
            {
                "page": 1,
                "bbox": [0.1, 0.1, 0.9, 0.35],
                "label": "Aufgabe 2",
                "transcription": "Gemockte Transkription",
            }
        ]
        with patch.object(
            app_module.ai, "find_exercises", return_value=[]
        ), patch.object(
            app_module.ai, "supports_vision", return_value=True
        ), patch.object(
            app_module.ai, "find_scanned_exercises", return_value=found
        ):
            result = self.post(
                f"/documents/{document_id}/exercises",
                headers={"Accept": "application/json"},
            )

        self.assertEqual(result.status_code, 200)
        with app_module.app.app_context():
            exercises = app_module.db.list_original_exercises(document_id)
        self.assertEqual(len(exercises), 1)
        self.assertEqual(exercises[0]["source"], "scan_transcribed")
        self.assertEqual(exercises[0]["verified"], 0)
        self.assertEqual(exercises[0]["source_text"], "Gemockte Transkription")
        exercise_id = exercises[0]["id"]

        marked = self.post(
            f"/documents/{document_id}/exercises/{exercise_id}/verify",
            follow_redirects=True,
        )
        self.assertIn("Scan · geprüft", marked.get_data(as_text=True))
        with app_module.app.app_context():
            exercise = app_module.db.get_original_exercise(
                document_id, exercise_id
            )
        self.assertEqual(exercise["verified"], 1)

        unmarked = self.post(
            f"/documents/{document_id}/exercises/{exercise_id}/verify",
            follow_redirects=True,
        )
        self.assertIn(
            "Scan · Transkription unbestätigt",
            unmarked.get_data(as_text=True),
        )
        with app_module.app.app_context():
            exercise = app_module.db.get_original_exercise(
                document_id, exercise_id
            )
        self.assertEqual(exercise["verified"], 0)

    def test_more_than_40_pages_are_fully_processed(self):
        path = self.work / "many.pdf"
        make_many_pages_pdf(path, count=45)

        page_count, pages = pdf_reader.read_pdf(path)
        self.assertEqual(page_count, 45)
        self.assertEqual(len(pages), 45)
        self.assertEqual(pages[-1]["page"], 45)

        blocks = pdf_reader.extract_page_blocks(path)
        self.assertEqual(max(block["page"] for block in blocks), 45)

        response = self.upload("many.pdf", path.read_bytes())
        self.assert_flash(response, "PDF hochgeladen")
        with app_module.app.app_context():
            document = app_module.db.list_documents(2)[0]
        self.assertEqual(document["page_count"], 45)
        self.assertEqual(document["processed_pages"], 45)

    def test_no_vision_blocks_are_text_only_with_visible_note(self):
        path = self.work / "no-vision.pdf"
        make_diagram_pdf(path)
        _, pages = pdf_reader.read_pdf(path)

        blocks = pdf_reader.openai_content_blocks(
            path, pages, include_images=False
        )

        self.assertFalse(pdf_reader.blocks_have_images(blocks))
        self.assertTrue(
            any(
                config.IMAGE_NOT_ANALYSED_NOTE in block.get("text", "")
                for block in blocks
            )
        )

    def test_document_shows_no_vision_note_for_image_pages(self):
        path = self.work / "note-diagram.pdf"
        make_diagram_pdf(path)
        self.upload("note-diagram.pdf", path.read_bytes())
        with app_module.app.app_context():
            document_id = app_module.db.list_documents(2)[0]["id"]

        with patch.object(app_module.ai, "supports_vision", return_value=False):
            response = self.client.get(f"/documents/{document_id}")

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            config.IMAGE_NOT_ANALYSED_NOTE,
            response.get_data(as_text=True),
        )

    def test_nim_selects_vision_model_only_for_image_messages(self):
        from providers.nim import NimProvider

        provider = NimProvider()
        image_messages = [
            {
                "role": "user",
                "content": [{"type": "image_url", "image_url": {"url": "x"}}],
            }
        ]
        text_messages = [{"role": "user", "content": "nur Text"}]
        with patch.object(config, "NIM_VISION_MODEL", "vision-model"):
            self.assertEqual(
                provider._model_for_messages(image_messages), "vision-model"
            )
            self.assertEqual(
                provider._model_for_messages(text_messages), config.NIM_MODEL
            )

    def test_nim_retries_timeout_and_server_error_then_succeeds(self):
        import httpx
        from openai import APITimeoutError, APIStatusError
        from providers.nim import NimProvider

        request = httpx.Request("POST", "https://example.test")
        failures = [
            APITimeoutError(request=request),
            APIStatusError(
                "server error",
                response=httpx.Response(503, request=request),
                body=None,
            ),
        ]
        calls = []

        class FakeCompletions:
            def create(self, **kwargs):
                calls.append(kwargs)
                if failures:
                    raise failures.pop(0)
                return SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            finish_reason="stop",
                            message=SimpleNamespace(content="ok"),
                        )
                    ]
                )

        class FakeClient:
            chat = SimpleNamespace(completions=FakeCompletions())

        provider = NimProvider()
        provider._client = lambda: FakeClient()

        with patch("providers.nim.time.sleep") as sleep, patch.object(
            config, "NIM_FALLBACK_MODEL", ""
        ):
            response = provider._chat(
                [{"role": "user", "content": "Text"}]
            )

        self.assertEqual(response.choices[0].message.content, "ok")
        self.assertEqual(len(calls), 3)
        self.assertEqual(sleep.call_count, 2)

    def test_nim_timeout_switches_to_fallback_model_without_waiting(self):
        import httpx
        from openai import APITimeoutError
        from providers.nim import NimProvider

        request = httpx.Request("POST", "https://example.test")
        failures = [APITimeoutError(request=request)]
        calls = []

        class FakeCompletions:
            def create(self, **kwargs):
                calls.append(kwargs)
                if failures:
                    raise failures.pop(0)
                return SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            finish_reason="stop",
                            message=SimpleNamespace(content="ok"),
                        )
                    ]
                )

        class FakeClient:
            chat = SimpleNamespace(completions=FakeCompletions())

        provider = NimProvider()
        provider._client = lambda: FakeClient()

        with patch("providers.nim.time.sleep") as sleep, patch.object(
            config, "NIM_MODEL", "main-model"
        ), patch.object(config, "NIM_FALLBACK_MODEL", "backup-model"), patch.object(
            config, "NIM_THINKING", False
        ):
            response = provider._chat([{"role": "user", "content": "Text"}])

        self.assertEqual(response.choices[0].message.content, "ok")
        self.assertEqual([call["model"] for call in calls], ["main-model", "backup-model"])
        self.assertEqual(sleep.call_count, 0)
        # „Denken aus“ geht nur an das Hauptmodell; das Ersatzmodell lehnt es ab.
        self.assertIn("extra_body", calls[0])
        self.assertNotIn("extra_body", calls[1])

    def test_nim_missing_model_switches_to_fallback_model(self):
        import httpx
        from openai import NotFoundError
        from providers.nim import NimProvider

        request = httpx.Request("POST", "https://example.test")
        failures = [
            NotFoundError(
                "not found",
                response=httpx.Response(404, request=request),
                body=None,
            )
        ]
        calls = []

        class FakeCompletions:
            def create(self, **kwargs):
                calls.append(kwargs)
                if failures:
                    raise failures.pop(0)
                return SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            finish_reason="stop",
                            message=SimpleNamespace(content="ok"),
                        )
                    ]
                )

        class FakeClient:
            chat = SimpleNamespace(completions=FakeCompletions())

        provider = NimProvider()
        provider._client = lambda: FakeClient()

        with patch.object(config, "NIM_MODEL", "gone-model"), patch.object(
            config, "NIM_FALLBACK_MODEL", "backup-model"
        ):
            provider._chat([{"role": "user", "content": "Text"}])

        self.assertEqual([call["model"] for call in calls], ["gone-model", "backup-model"])

    def test_nim_timeout_error_names_the_page_range(self):
        from providers.nim import NimProvider

        path = self.work / "timeout-range.pdf"
        make_many_pages_pdf(path, count=1)
        _, pages = pdf_reader.read_pdf(path)
        provider = NimProvider()

        def fake_chat(messages, response_format=None, model=None):
            raise ai_core.AIError("Zeitüberschreitung")

        provider._chat = fake_chat
        with self.assertRaises(ai_core.AIError) as context:
            provider.explain_document("Mathematik", "Titel", pages, path)

        self.assertIn("Seite 1", str(context.exception))

    def test_claude_retries_timeout_then_succeeds(self):
        import httpx
        from anthropic import APITimeoutError
        from providers.claude import ClaudeProvider

        request = httpx.Request("POST", "https://example.test")
        failures = [APITimeoutError(request=request)]
        calls = []

        class FakeMessages:
            def create(self, **kwargs):
                calls.append(kwargs)
                if failures:
                    raise failures.pop(0)
                return SimpleNamespace(
                    stop_reason="end_turn",
                    content=[SimpleNamespace(type="text", text="ok")],
                )

        class FakeClient:
            messages = FakeMessages()

        provider = ClaudeProvider()
        provider._client = lambda: FakeClient()

        with patch("providers.claude.time.sleep") as sleep:
            response = provider._request(
                [{"role": "user", "content": "Text"}]
            )

        self.assertEqual(provider._text(response), "ok")
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleep.call_count, 1)

    def test_nim_explanation_falls_back_to_text_when_images_are_rejected(self):
        from providers.nim import NimProvider

        path = self.work / "image-rejected.pdf"
        make_diagram_pdf(path)
        _, pages = pdf_reader.read_pdf(path)
        explanation = (
            "## Überblick\nKurz.\n\n"
            "## Schritt-für-Schritt-Erklärung\nSchritt.\n\n"
            "## Verweise auf Originalaufgaben\nKeine."
        )
        calls = []

        class FakeResponse:
            def __init__(self, text):
                self.choices = [
                    SimpleNamespace(
                        message=SimpleNamespace(content=text)
                    )
                ]

        provider = NimProvider()

        def fake_chat(messages, response_format=None, model=None):
            calls.append(messages)
            if ai_core.messages_have_images(messages):
                raise ai_core.ImageRejected("Bild abgelehnt")
            return FakeResponse(explanation)

        provider._chat = fake_chat
        with patch.object(config, "NIM_VISION_MODEL", "vision-model"):
            result = provider.explain_document(
                "Mathematik", "Titel", pages, path
            )

        self.assertEqual(result, explanation)
        self.assertEqual(len(calls), 2)
        self.assertTrue(ai_core.messages_have_images(calls[0]))
        self.assertFalse(ai_core.messages_have_images(calls[1]))

    def test_claude_explanation_falls_back_to_text_when_images_are_rejected(self):
        from providers.claude import ClaudeProvider

        path = self.work / "claude-image-rejected.pdf"
        make_diagram_pdf(path)
        _, pages = pdf_reader.read_pdf(path)
        explanation = (
            "## Überblick\nKurz.\n\n"
            "## Schritt-für-Schritt-Erklärung\nSchritt.\n\n"
            "## Verweise auf Originalaufgaben\nKeine."
        )
        calls = []

        class FakeResponse:
            def __init__(self, text):
                self.content = [SimpleNamespace(type="text", text=text)]
                self.stop_reason = "end_turn"

        provider = ClaudeProvider()

        def fake_request(messages, output_config=None):
            calls.append(messages)
            if ai_core.messages_have_images(messages):
                raise ai_core.ImageRejected("Bild abgelehnt")
            return FakeResponse(explanation)

        provider._request = fake_request
        result = provider.explain_document(
            "Mathematik", "Titel", pages, path
        )

        self.assertEqual(result, explanation)
        self.assertEqual(len(calls), 2)
        self.assertTrue(ai_core.messages_have_images(calls[0]))
        self.assertFalse(ai_core.messages_have_images(calls[1]))

    def test_nim_test_generation_falls_back_to_text_when_images_are_rejected(self):
        from providers.nim import NimProvider

        path = self.work / "test-image-rejected.pdf"
        make_diagram_pdf(path)
        _, pages = pdf_reader.read_pdf(path)
        calls = []

        class FakeResponse:
            def __init__(self, text):
                self.choices = [
                    SimpleNamespace(
                        message=SimpleNamespace(content=text)
                    )
                ]

        provider = NimProvider()

        def fake_chat(messages, response_format=None, model=None):
            calls.append(messages)
            if ai_core.messages_have_images(messages):
                raise ai_core.ImageRejected("Bild abgelehnt")
            return FakeResponse(
                json.dumps(
                    {
                        "questions": [
                            {
                                "typ": "offen",
                                "frage": "Neue Frage",
                                "optionen": [],
                                "richtige_option": -1,
                                "antwort": "Antwort",
                                "source_page": 1,
                                "is_new": True,
                            }
                        ]
                    }
                )
            )

        provider._chat = fake_chat
        with patch.object(config, "NIM_VISION_MODEL", "vision-model"):
            questions = provider.generate_test(
                "Mathematik", "Titel", pages, path, 1
            )

        self.assertEqual(len(questions), 1)
        self.assertEqual(len(calls), 2)
        self.assertTrue(ai_core.messages_have_images(calls[0]))
        self.assertFalse(ai_core.messages_have_images(calls[1]))

    def test_old_pages_get_missing_graphics_metadata(self):
        path = self.work / "old-diagram.pdf"
        make_diagram_pdf(path)
        _, pages = pdf_reader.read_pdf(path)
        pages[0].pop("has_graphics")

        pdf_reader.enrich_page_metadata(path, pages)

        self.assertTrue(pages[0]["has_graphics"])

    def test_text_page_with_diagram_sends_an_image(self):
        path = self.work / "diagram.pdf"
        make_diagram_pdf(path)
        _, pages = pdf_reader.read_pdf(path)
        self.assertTrue(pages[0]["has_graphics"])

        blocks = pdf_reader.openai_content_blocks(path, pages)
        self.assertTrue(any(block["type"] == "image_url" for block in blocks))
        self.assertTrue(
            any(
                "Bild/Diagramm zusätzlich" in block.get("text", "")
                for block in blocks
            )
        )

    def test_token_chunking_covers_all_pages(self):
        pages = [
            {"page": number, "text": "x" * 1000, "has_graphics": False}
            for number in range(1, 11)
        ]
        chunks = pdf_reader.chunk_pages(pages, token_budget=1000)
        self.assertGreater(len(chunks), 1)
        self.assertEqual(
            [entry["page"] for chunk in chunks for entry in chunk],
            list(range(1, 11)),
        )

    def test_question_chunk_distribution(self):
        chunks = [["a"], ["b"], ["c"]]
        plan = ai_core.plan_question_chunks(chunks, 5)
        self.assertEqual([count for _, count in plan], [2, 2, 1])
        plan = ai_core.plan_question_chunks(chunks, 2)
        self.assertEqual(len(plan), 2)
        self.assertEqual([count for _, count in plan], [1, 1])

    def test_progress_endpoint_returns_json(self):
        self.upload("progress.pdf", self.text_bytes)
        with app_module.app.app_context():
            document_id = app_module.db.list_documents(2)[0]["id"]

        response = self.client.get(
            f"/documents/{document_id}/progress",
            headers={"Accept": "application/json"},
        )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertIn("current", data)
        self.assertIn("total", data)

    def test_test_schema_requires_source_page_and_is_new(self):
        valid = {
            "questions": [
                {
                    "typ": "offen",
                    "frage": "Neue Frage",
                    "optionen": [],
                    "richtige_option": -1,
                    "antwort": "Antwort",
                    "source_page": 2,
                    "is_new": True,
                }
            ]
        }
        questions = ai_core.validate_questions(valid)
        self.assertEqual(questions[0]["source_page"], 2)
        self.assertTrue(questions[0]["is_new"])

        missing_page = json.loads(json.dumps(valid))
        del missing_page["questions"][0]["source_page"]
        with self.assertRaises(jsonschema.ValidationError):
            ai_core.validate_questions(missing_page)

        copied = json.loads(json.dumps(valid))
        copied["questions"][0]["is_new"] = False
        with self.assertRaises(jsonschema.ValidationError):
            ai_core.validate_questions(copied)

    def test_explanation_and_synthesis_headings_are_validated(self):
        explanation = (
            "## Überblick\nKurz.\n\n"
            "## Schritt-für-Schritt-Erklärung\nSchritt.\n\n"
            "## Verweise auf Originalaufgaben\nAufgabe 1, Seite 2."
        )
        self.assertEqual(ai_core.validate_explanation(explanation), explanation)
        with self.assertRaises(ValueError):
            ai_core.validate_explanation("## Überblick\nNur ein Abschnitt.")

        synthesis = (
            "## Gesamtüberblick\nAlles.\n\n"
            "## Einheitliche Begriffe und Schreibweisen\nBegriffe."
        )
        self.assertEqual(ai_core.validate_synthesis(synthesis), synthesis)
        with self.assertRaises(ValueError):
            ai_core.validate_synthesis("## Gesamtüberblick\nNur eins.")

    def test_prompts_mark_material_as_data(self):
        test_prompt = ai_core.test_prompt("Mathematik", "Titel", "Seite 1", 3)
        self.assertIn("is_new", test_prompt)
        self.assertIn("source_page", test_prompt)
        self.assertIn("Daten", test_prompt)

        explanation = ai_core.explanation_prompt("Physik", "Titel", "Seite 1")
        self.assertIn("## Überblick", explanation)
        self.assertIn("Daten", explanation)

        anchors = ai_core.exercise_anchor_prompt(
            "Chemie",
            "Titel",
            {1: [{"block_id": 0, "kind": "text", "text": "Aufgabe 1"}]},
        )
        self.assertIn("<<<MATERIAL", anchors)
        self.assertIn("Daten", anchors)

    def test_latex_loose_umlauts_are_rejoined(self):
        # So liefert PyMuPDF den Text der LaTeX-Physikskripte.
        broken = "Gr¨oße eines K¨orpers, erf¨ullen, ¨Ubungen, L¨osung, ¨ Aquator"
        self.assertEqual(
            pdf_reader.fix_latex_umlauts(broken),
            "Größe eines Körpers, erfüllen, Übungen, Lösung, Äquator",
        )
        self.assertEqual(pdf_reader.fix_latex_umlauts("Größe ¨"), "Größe ¨")
        self.assertEqual(pdf_reader.fix_latex_umlauts(""), "")

        with app_module.app.app_context():
            pages = app_module.db.document_pages(
                {"pages_json": json.dumps([{"page": 1, "text": "K¨orper"}])}
            )
        self.assertEqual(pages[0]["text"], "Körper")

    def test_umlauts_eszett_and_fraction_text_are_preserved(self):
        path = self.work / "texte.pdf"
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_text(
            (72, 72),
            "Größe, Straße, Übung, äöüß. Berechne 1/2 + 1/3.",
            fontsize=11,
            fontname="helv",
        )
        doc.save(path)
        doc.close()

        blocks = pdf_reader.extract_page_blocks(path)
        source = pdf_reader.source_text_from_blocks(blocks)
        self.assertIn("Größe", source)
        self.assertIn("Straße", source)
        self.assertIn("Übung", source)
        self.assertIn("äöüß", source)
        self.assertIn("1/2 + 1/3", source)

        png = pdf_reader.render_crop(path, 1, blocks[0]["bbox"])
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_nim_test_output_is_schema_validated_and_retried(self):
        from providers.nim import NimProvider

        valid = {
            "questions": [
                {
                    "typ": "offen",
                    "frage": "Neue NIM-Frage",
                    "optionen": [],
                    "richtige_option": -1,
                    "antwort": "Antwort",
                    "source_page": 1,
                    "is_new": True,
                }
            ]
        }
        responses = [
            {"questions": [{"typ": "offen", "frage": "Unvollständig"}]},
            valid,
        ]
        calls = []

        class FakeResponse:
            def __init__(self, text):
                self.choices = [
                    SimpleNamespace(
                        message=SimpleNamespace(content=text)
                    )
                ]

        provider = NimProvider()

        def fake_chat(messages, response_format=None, model=None):
            calls.append((messages, response_format, model))
            return FakeResponse(json.dumps(responses[len(calls) - 1]))

        provider._chat = fake_chat
        questions = provider._ask_for_questions(
            [{"role": "user", "content": "Material"}],
            {"type": "json_object"},
        )

        self.assertEqual(len(calls), 2)
        self.assertEqual(questions[0]["frage"], "Neue NIM-Frage")
        self.assertEqual(questions[0]["source_page"], 1)

    def test_nim_explanation_adds_synthesis_for_multiple_chunks(self):
        from providers.nim import NimProvider

        path = self.work / "synthesis.pdf"
        make_many_pages_pdf(path, count=2)
        _, pages = pdf_reader.read_pdf(path)

        explanation = (
            "## Überblick\nKurz.\n\n"
            "## Schritt-für-Schritt-Erklärung\nSchritt.\n\n"
            "## Verweise auf Originalaufgaben\nKeine."
        )
        synthesis = (
            "## Gesamtüberblick\nAlles zusammen.\n\n"
            "## Einheitliche Begriffe und Schreibweisen\nBegriffe."
        )
        calls = []

        class FakeResponse:
            def __init__(self, text):
                self.choices = [
                    SimpleNamespace(
                        message=SimpleNamespace(content=text)
                    )
                ]

        provider = NimProvider()

        def fake_chat(messages, response_format=None, model=None):
            calls.append(messages)
            content = messages[1]["content"]
            prompt = content[0]["text"] if isinstance(content, list) else content
            return FakeResponse(
                synthesis if "Abschnittszusammenfassungen" in prompt else explanation
            )

        provider._chat = fake_chat
        progress = []
        with patch.object(config, "CHUNK_TOKEN_BUDGET", 1):
            result = provider.explain_document(
                "Mathematik",
                "Titel",
                pages,
                path,
                progress=lambda current, total: progress.append((current, total)),
            )

        self.assertEqual(len(calls), 3)
        self.assertIn("## Gesamtüberblick", result)
        self.assertEqual(progress[-1], (3, 3))

    def test_nim_explanation_retries_when_headings_are_missing(self):
        from providers.nim import NimProvider

        valid = (
            "## Überblick\nKurz.\n\n"
            "## Schritt-für-Schritt-Erklärung\nSchritt.\n\n"
            "## Verweise auf Originalaufgaben\nAufgabe 1, Seite 1."
        )
        responses = ["## Überblick\nNur ein Abschnitt.", valid]
        calls = []

        class FakeResponse:
            def __init__(self, text):
                self.choices = [
                    SimpleNamespace(
                        message=SimpleNamespace(content=text)
                    )
                ]

        provider = NimProvider()

        def fake_chat(messages, response_format=None, model=None):
            calls.append((messages, response_format, model))
            return FakeResponse(responses[len(calls) - 1])

        provider._chat = fake_chat
        result = provider._ask_for_explanation(
            [{"role": "user", "content": "Material"}]
        )

        self.assertEqual(len(calls), 2)
        self.assertEqual(result, valid)

    def test_nim_explanation_resumes_after_failed_chunk(self):
        from providers.nim import NimProvider

        path = self.work / "resume-explanation.pdf"
        make_many_pages_pdf(path, count=2)
        _, pages = pdf_reader.read_pdf(path)
        explanation = (
            "## Überblick\nKurz.\n\n"
            "## Schritt-für-Schritt-Erklärung\nSchritt.\n\n"
            "## Verweise auf Originalaufgaben\nKeine."
        )
        synthesis = (
            "## Gesamtüberblick\nAlles.\n\n"
            "## Einheitliche Begriffe und Schreibweisen\nBegriffe."
        )
        calls = []

        class FakeResponse:
            def __init__(self, text):
                self.choices = [
                    SimpleNamespace(
                        message=SimpleNamespace(content=text)
                    )
                ]

        provider = NimProvider()

        def fake_chat(messages, response_format=None, model=None):
            calls.append(messages)
            if len(calls) == 2:
                raise ai_core.AIError("Chunk 2 fehlgeschlagen")
            if len(calls) == 4:
                return FakeResponse(synthesis)
            return FakeResponse(explanation)

        provider._chat = fake_chat
        state = {}
        with patch.object(config, "CHUNK_TOKEN_BUDGET", 1):
            with self.assertRaises(ai_core.AIError):
                provider.explain_document(
                    "Mathematik", "Titel", pages, path, state=state
                )

            self.assertEqual(len(state["explanations"]), 1)
            self.assertEqual(state["total"], 3)
            result = provider.explain_document(
                "Mathematik", "Titel", pages, path, state=state
            )

        self.assertIn(explanation, result)
        self.assertIn(synthesis, result)
        self.assertEqual(len(calls), 4)

    def test_explanation_route_offers_resume_after_partial_failure(self):
        self.upload("resume-route.pdf", self.text_bytes)
        with app_module.app.app_context():
            document_id = app_module.db.list_documents(2)[0]["id"]

        explanation = (
            "## Überblick\nKurz.\n\n"
            "## Schritt-für-Schritt-Erklärung\nSchritt.\n\n"
            "## Verweise auf Originalaufgaben\nKeine."
        )
        attempts = []

        def fake_explain(
            subject, title, pages, pdf_path, progress=None, state=None
        ):
            attempts.append(1)
            if len(attempts) == 1:
                state.update(
                    kind="explain",
                    total=2,
                    explanations=[("Seite 1", "Teilweise")],
                )
                raise ai_core.AIError("Chunk 2 fehlgeschlagen")
            return explanation

        with patch.object(
            app_module.ai, "explain_document", side_effect=fake_explain
        ), patch.object(app_module.ai, "model_name", return_value="test-model"):
            first = self.post(
                f"/documents/{document_id}/explain",
                headers={"Accept": "application/json"},
            )
            page = self.client.get(f"/documents/{document_id}")
            second = self.post(
                f"/documents/{document_id}/explain",
                headers={"Accept": "application/json"},
            )

        self.assertEqual(first.status_code, 502)
        self.assertTrue(first.get_json()["resumable"])
        self.assertIn("Fortsetzen", page.get_data(as_text=True))
        self.assertEqual(second.status_code, 200)
        self.assertTrue(second.get_json()["ok"])
        with app_module.app.app_context():
            saved = app_module.db.get_explanation(document_id)
        self.assertEqual(saved["content"], explanation)
        self.assertIsNone(app_module._get_job(document_id, "explain"))

    def test_test_route_offers_resume_after_partial_failure(self):
        self.upload("resume-test-route.pdf", self.text_bytes)
        with app_module.app.app_context():
            document_id = app_module.db.list_documents(2)[0]["id"]

        question = {
            "typ": "offen",
            "frage": "Neue Frage",
            "optionen": [],
            "richtige_option": -1,
            "antwort": "Antwort",
            "source_page": 1,
            "is_new": True,
        }
        attempts = []

        def fake_generate(
            subject, title, pages, pdf_path, count, progress=None, state=None
        ):
            attempts.append(1)
            if len(attempts) == 1:
                state.update(
                    kind="test",
                    total=2,
                    chunk_results=[[question]],
                )
                raise ai_core.AIError("Chunk 2 fehlgeschlagen")
            return [question]

        with patch.object(
            app_module.ai, "generate_test", side_effect=fake_generate
        ), patch.object(app_module.ai, "model_name", return_value="test-model"):
            first = self.post(
                f"/documents/{document_id}/tests",
                json={"count": 1},
                headers={"Accept": "application/json"},
            )
            page = self.client.get(f"/documents/{document_id}")
            second = self.post(
                f"/documents/{document_id}/tests",
                json={"count": 1},
                headers={"Accept": "application/json"},
            )

        self.assertEqual(first.status_code, 502)
        self.assertTrue(first.get_json()["resumable"])
        self.assertIn("js-resume-test", page.get_data(as_text=True))
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.get_json()["count"], 1)
        with app_module.app.app_context():
            tests = app_module.db.list_tests(document_id)
        self.assertEqual(len(tests), 1)
        self.assertIsNone(app_module._get_job(document_id, "test"))

    def test_footer_shows_active_text_and_vision_models(self):
        with patch.object(config, "PROVIDER", "nim"), patch.object(
            config, "NIM_MODEL", "test-text-model"
        ), patch.object(config, "NIM_VISION_MODEL", "test-vision-model"):
            response = self.client.get("/")

        html = response.get_data(as_text=True)
        self.assertIn("test-text-model", html)
        self.assertIn("test-vision-model", html)

    def test_explanation_route_with_mocked_ai(self):
        self.upload("explain-route.pdf", self.text_bytes)
        with app_module.app.app_context():
            document_id = app_module.db.list_documents(2)[0]["id"]

        explanation = (
            "## Überblick\nKurz.\n\n"
            "## Schritt-für-Schritt-Erklärung\nSchritt.\n\n"
            "## Verweise auf Originalaufgaben\nKeine."
        )
        with patch.object(
            app_module.ai, "explain_document", return_value=explanation
        ), patch.object(app_module.ai, "model_name", return_value="test-model"):
            result = self.post(
                f"/documents/{document_id}/explain",
                headers={"Accept": "application/json"},
            )

        self.assertEqual(result.status_code, 200)
        self.assertTrue(result.get_json()["ok"])
        with app_module.app.app_context():
            saved = app_module.db.get_explanation(document_id)
        self.assertEqual(saved["content"], explanation)

    def test_test_route_with_mocked_ai(self):
        self.upload("test-route.pdf", self.text_bytes)
        with app_module.app.app_context():
            document_id = app_module.db.list_documents(2)[0]["id"]

        questions = [
            {
                "typ": "offen",
                "frage": "Neue Frage",
                "optionen": [],
                "richtige_option": -1,
                "antwort": "Antwort",
                "source_page": 1,
                "is_new": True,
            }
        ]
        with patch.object(
            app_module.ai, "generate_test", return_value=questions
        ), patch.object(app_module.ai, "model_name", return_value="test-model"):
            result = self.post(
                f"/documents/{document_id}/tests",
                json={"count": 1},
                headers={"Accept": "application/json"},
            )

        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.get_json()["count"], 1)
        with app_module.app.app_context():
            tests = app_module.db.list_tests(document_id)
        self.assertEqual(len(tests), 1)

    def test_nim_scan_validation_with_mocked_vision_model(self):
        from providers.nim import NimProvider

        class FakeResponse:
            def __init__(self, text):
                self.choices = [
                    SimpleNamespace(
                        message=SimpleNamespace(content=text)
                    )
                ]

        provider = NimProvider()

        def fake_chat(messages, response_format=None, model=None):
            return FakeResponse(
                json.dumps(
                    {
                        "exercises": [
                            {
                                "bbox": [0.1, 0.2, 0.8, 0.5],
                                "label": "Aufgabe 1",
                                "transcription": "Gemockter Scan-Text",
                            }
                        ]
                    }
                )
            )

        provider._chat = fake_chat
        with patch.object(config, "NIM_VISION_MODEL", "fake-vision-model"):
            found = provider.find_scanned_exercises(
                "Mathematik", "Titel", 1, b"fake-image"
            )

        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["page"], 1)
        self.assertEqual(found[0]["label"], "Aufgabe 1")
        self.assertEqual(found[0]["transcription"], "Gemockter Scan-Text")

    def test_create_subject_and_duplicate(self):
        response = self.post(
            "/subjects", data={"name": "Biologie"}, follow_redirects=True
        )
        self.assert_flash(response, "wurde angelegt")

        response = self.post(
            "/subjects", data={"name": "Biologie"}, follow_redirects=True
        )
        self.assert_flash(response, "gibt es bereits")


class TopicTreeTests(unittest.TestCase):
    """Themenbaum: Thema anlegen, PDF hineinladen, verschieben, löschen."""

    @classmethod
    def setUpClass(cls):
        cls.work = Path(tempfile.mkdtemp(prefix="studienhelfer-topic-cases-"))
        # UploadTests räumt TEST_DATA am Ende weg; Datenbank neu anlegen.
        app_module.db.init_db()
        pdf = cls.work / "text.pdf"
        make_text_pdf(pdf)
        cls.pdf_bytes = pdf.read_bytes()
        cls.client = app_module.app.test_client()
        cls.csrf_token = "test-csrf-token"
        with cls.client.session_transaction() as session:
            session["csrf_token"] = cls.csrf_token

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.work, ignore_errors=True)

    def post(self, *args, **kwargs):
        headers = dict(kwargs.pop("headers", {}) or {})
        headers.setdefault("X-CSRF-Token", self.csrf_token)
        return self.client.post(*args, headers=headers, **kwargs)

    def make_topic(self, subject_id, name):
        response = self.post(f"/subjects/{subject_id}/topics", data={"name": name})
        self.assertEqual(response.status_code, 302)
        with app_module.app.app_context():
            topics = app_module.db.list_topics(subject_id)
            return [t for t in topics if t["name"] == name][0]["id"]

    def upload(self, subject_id, filename, topic_id=None):
        data = {"pdf": (io.BytesIO(self.pdf_bytes), filename, "application/pdf")}
        if topic_id is not None:
            data["topic_id"] = str(topic_id)
        return self.post(
            f"/subjects/{subject_id}/upload",
            data=data,
            content_type="multipart/form-data",
        )

    def document_by_title(self, subject_id, title):
        with app_module.app.app_context():
            return [
                d for d in app_module.db.list_documents(subject_id)
                if d["title"] == title
            ][0]

    def test_upload_into_topic_shows_in_tree_and_autostarts(self):
        topic_id = self.make_topic(3, "Mechanik")
        response = self.upload(3, "Kinematik.pdf", topic_id)
        self.assertEqual(response.status_code, 302)
        self.assertIn("auto=1", response.headers["Location"])
        document = self.document_by_title(3, "Kinematik")
        self.assertEqual(document["topic_id"], topic_id)

        page = self.client.get(f"/subjects/3").get_data(as_text=True)
        self.assertIn("Mechanik", page)
        self.assertIn("Kinematik", page)
        self.assertIn(f'id="thema-{topic_id}"', page)

        with patch.object(app_module.ai, "has_api_key", return_value=True):
            detail = self.client.get(f"/documents/{document['id']}?auto=1")
        html = detail.get_data(as_text=True)
        self.assertIn("data-autostart", html)
        self.assertIn('aria-current="page"', html)
        plain = self.client.get(f"/documents/{document['id']}").get_data(as_text=True)
        self.assertNotIn("data-autostart", plain)

    def test_tree_forms_carry_the_csrf_token(self):
        # Die Formulare stecken in Makros; ohne „with context“ war das Feld leer.
        topic_id = self.make_topic(2, "Funktionen")
        self.upload(2, "Parabeln.pdf", topic_id)
        document = self.document_by_title(2, "Parabeln")
        for url in ("/subjects/2", f"/documents/{document['id']}"):
            html = self.client.get(url).get_data(as_text=True)
            self.assertIn(f'name="csrf_token" value="{self.csrf_token}"', html)
            self.assertNotIn('name="csrf_token" value=""', html)

    def test_several_pdfs_in_one_upload_stay_on_subject_page(self):
        topic_id = self.make_topic(4, "Stöchiometrie")
        page = self.client.get("/subjects/4").get_data(as_text=True)
        self.assertIn('accept="application/pdf,.pdf" multiple', page)

        response = self.post(
            "/subjects/4/upload",
            data={
                "topic_id": str(topic_id),
                "pdf": [
                    (io.BytesIO(self.pdf_bytes), "Molmasse.pdf", "application/pdf"),
                    (io.BytesIO(self.pdf_bytes), "Molvolumen.pdf", "application/pdf"),
                ],
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("auto=1", response.headers["Location"])
        self.assertIn(f"#thema-{topic_id}", response.headers["Location"])
        for title in ("Molmasse", "Molvolumen"):
            self.assertEqual(self.document_by_title(4, title)["topic_id"], topic_id)
        page = self.client.get("/subjects/4").get_data(as_text=True)
        self.assertIn("2 von 2 PDFs hochgeladen", page)

    def test_bad_file_in_a_batch_is_named_and_the_rest_is_kept(self):
        response = self.post(
            "/subjects/4/upload",
            data={
                "pdf": [
                    (io.BytesIO(self.pdf_bytes), "Redox.pdf", "application/pdf"),
                    (io.BytesIO(b"nur Text"), "notizen.txt", "text/plain"),
                ],
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        html = response.get_data(as_text=True)
        self.assertIn("notizen.txt: Es werden nur PDF-Dateien unterstützt.", html)
        self.assertIn("1 von 2 PDFs hochgeladen", html)
        self.assertEqual(self.document_by_title(4, "Redox")["subject_id"], 4)

    def test_json_upload_returns_links_and_leaves_no_flash(self):
        # Meldungen anderer Tests dieser Sitzung zuerst abholen.
        self.client.get("/subjects/4")
        topic_id = self.make_topic(4, "Säuren")
        with patch.object(app_module.ai, "has_api_key", return_value=True):
            response = self.post(
                "/subjects/4/upload",
                data={
                    "topic_id": str(topic_id),
                    "pdf": (io.BytesIO(self.pdf_bytes), "pH-Wert.pdf", "application/pdf"),
                },
                content_type="multipart/form-data",
                headers={"Accept": "application/json"},
            )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        document = self.document_by_title(4, "pH-Wert")
        self.assertEqual(document["topic_id"], topic_id)
        self.assertEqual(
            data,
            {
                "ok": True,
                "title": "pH-Wert",
                "url": f"/documents/{document['id']}",
                "explain_url": f"/documents/{document['id']}/explain",
                "progress_url": f"/documents/{document['id']}/progress",
                "explain": True,
            },
        )

        response = self.post(
            "/subjects/4/upload",
            data={"pdf": (io.BytesIO(b""), "leer.pdf", "application/pdf")},
            content_type="multipart/form-data",
            headers={"Accept": "application/json"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.get_json(),
            {"ok": False, "error": "Die Datei ist leer. Bitte eine PDF-Datei auswählen."},
        )
        page = self.client.get("/subjects/4").get_data(as_text=True)
        self.assertNotIn("Die Datei ist leer", page)
        self.assertNotIn("PDF hochgeladen.", page)

    def test_foreign_topic_id_is_ignored(self):
        other_topic = self.make_topic(5, "Algorithmen")
        self.upload(3, "Fremd.pdf", other_topic)
        self.assertIsNone(self.document_by_title(3, "Fremd")["topic_id"])

    def test_duplicate_and_empty_topic_names_are_rejected(self):
        self.make_topic(1, "Grammatik")
        response = self.post(
            "/subjects/1/topics", data={"name": "Grammatik"}, follow_redirects=True
        )
        self.assertIn("gibt es schon", response.get_data(as_text=True))
        response = self.post(
            "/subjects/1/topics", data={"name": "   "}, follow_redirects=True
        )
        self.assertIn("Bitte einen Namen", response.get_data(as_text=True))

    def test_move_and_delete_topic_keeps_documents(self):
        first = self.make_topic(4, "Atomaufbau")
        second = self.make_topic(4, "PSE")
        self.upload(4, "Lektion 1.pdf", first)
        document = self.document_by_title(4, "LE 1")

        self.post(f"/documents/{document['id']}/topic", data={"topic_id": second})
        self.assertEqual(self.document_by_title(4, "LE 1")["topic_id"], second)

        self.post(f"/topics/{second}/delete")
        moved = self.document_by_title(4, "LE 1")
        self.assertIsNone(moved["topic_id"])
        page = self.client.get("/subjects/4").get_data(as_text=True)
        self.assertIn("Ohne Thema", page)
        self.assertIn("LE 1", page)


class VideoLinkTests(unittest.TestCase):
    """Lernvideos: englische Suchbegriffe und Links in die Kanalsuche."""

    @classmethod
    def setUpClass(cls):
        cls.work = Path(tempfile.mkdtemp(prefix="studienhelfer-video-cases-"))
        app_module.db.init_db()
        pdf = cls.work / "text.pdf"
        make_text_pdf(pdf)
        cls.pdf_bytes = pdf.read_bytes()
        cls.client = app_module.app.test_client()
        cls.csrf_token = "test-csrf-token"
        with cls.client.session_transaction() as session:
            session["csrf_token"] = cls.csrf_token

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.work, ignore_errors=True)

    def post(self, url, **kwargs):
        return self.client.post(
            url,
            headers={"X-CSRF-Token": self.csrf_token, "Accept": "application/json"},
            **kwargs,
        )

    def upload(self, subject_id, filename):
        response = self.post(
            f"/subjects/{subject_id}/upload",
            data={"pdf": (io.BytesIO(self.pdf_bytes), filename, "application/pdf")},
            content_type="multipart/form-data",
        )
        return int(response.get_json()["url"].rsplit("/", 1)[1])

    def test_queries_are_cleaned_deduplicated_and_capped(self):
        self.assertEqual(
            ai_core.validate_video_queries(
                {
                    "queries": [
                        "  Stoichiometry ",
                        "stoichiometry",
                        '"Limiting  Reactant"',
                        "",
                        "a much too long query with far more than six words in it",
                        "molar mass",
                        "percent yield",
                    ]
                }
            ),
            ["stoichiometry", "limiting reactant", "molar mass"],
        )
        with self.assertRaises(ValueError):
            ai_core.validate_video_queries({"queries": ["   "]})
        with self.assertRaises(jsonschema.ValidationError):
            ai_core.validate_video_queries({"queries": "stoichiometry"})

        prompt = ai_core.video_query_prompt(
            "Chemie", "Stöchiometrie", "The Organic Chemistry Tutor", "Molmasse"
        )
        self.assertIn("The Organic Chemistry Tutor", prompt)
        self.assertIn("Daten", prompt)
        self.assertIn("<<<MATERIAL\nMolmasse\nMATERIAL>>>", prompt)

    def test_nim_provider_returns_validated_queries(self):
        from providers.nim import NimProvider

        provider = NimProvider()
        replies = ['{"queries": ["Molar Mass", "molar mass", "mole concept"]}']

        def fake_chat(messages, response_format=None, model=None):
            content = replies.pop(0)
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        finish_reason="stop",
                        message=SimpleNamespace(content=content),
                    )
                ]
            )

        provider._chat = fake_chat
        self.assertEqual(
            provider.video_queries("Chemie", "Mol", "Kanal", "Text"),
            ["molar mass", "mole concept"],
        )

    def test_chemistry_document_gets_channel_search_links_once(self):
        document_id = self.upload(4, "Stöchiometrie.pdf")
        page = self.client.get(f"/documents/{document_id}").get_data(as_text=True)
        self.assertIn("Videos von The Organic Chemistry Tutor", page)
        self.assertIn("data-video-pending", page)

        with patch.object(
            app_module.ai,
            "video_queries",
            return_value=["stoichiometry", "limiting reactant"],
        ) as fake:
            first = self.post(f"/documents/{document_id}/videos").get_json()
            second = self.post(f"/documents/{document_id}/videos").get_json()

        fake.assert_called_once()
        self.assertEqual(fake.call_args.args[:3], ("Chemie", "Stöchiometrie", "The Organic Chemistry Tutor"))
        self.assertEqual(first, second)
        self.assertEqual(
            first["links"],
            [
                {
                    "query": "stoichiometry",
                    "url": "https://www.youtube.com/@TheOrganicChemistryTutor/search?query=stoichiometry",
                },
                {
                    "query": "limiting reactant",
                    "url": "https://www.youtube.com/@TheOrganicChemistryTutor/search?query=limiting+reactant",
                },
            ],
        )

        # Danach kommen die Links gespeichert direkt mit der Seite.
        page = self.client.get(f"/documents/{document_id}").get_data(as_text=True)
        self.assertNotIn("data-video-pending", page)
        self.assertIn("search?query=limiting+reactant", page)
        self.assertIn('target="_blank" rel="noopener"', page)

    def test_german_document_has_no_video_box(self):
        document_id = self.upload(1, "Passivalternativen.pdf")
        page = self.client.get(f"/documents/{document_id}").get_data(as_text=True)
        self.assertNotIn("data-video-url", page)
        with patch.object(app_module.ai, "video_queries") as fake:
            response = self.post(f"/documents/{document_id}/videos")
        self.assertEqual(response.status_code, 404)
        fake.assert_not_called()

    def test_ai_error_offers_the_channel_and_saves_nothing(self):
        document_id = self.upload(3, "Kinematik.pdf")
        with patch.object(
            app_module.ai,
            "video_queries",
            side_effect=ai_core.AIError("NVIDIA NIM ist nicht erreichbar."),
        ):
            response = self.post(f"/documents/{document_id}/videos")
        self.assertEqual(response.status_code, 502)
        self.assertEqual(
            response.get_json(),
            {
                "ok": False,
                "error": "NVIDIA NIM ist nicht erreichbar.",
                "channel_url": "https://www.youtube.com/@TheOrganicChemistryTutor/videos",
            },
        )
        with app_module.app.app_context():
            document = app_module.db.get_document(document_id)
            self.assertEqual(app_module.db.document_video_queries(document), [])


class TopicMigrationTests(unittest.TestCase):
    def test_old_documents_table_gets_topic_column(self):
        import sqlite3
        from contextlib import closing

        folder = Path(tempfile.mkdtemp(prefix="studienhelfer-topic-migration-"))
        db_path = folder / "app.db"
        try:
            with closing(sqlite3.connect(db_path)) as conn:
                conn.executescript(
                    """
                    CREATE TABLE subjects (id INTEGER PRIMARY KEY, name TEXT, created_at TEXT);
                    CREATE TABLE documents (
                        id INTEGER PRIMARY KEY, subject_id INTEGER, title TEXT,
                        filename TEXT, path TEXT, page_count INTEGER,
                        processed_pages INTEGER, pages_json TEXT, created_at TEXT);
                    INSERT INTO subjects VALUES (1, 'Physik', 'x');
                    INSERT INTO documents VALUES (1, 1, 'Alt', 'a.pdf', 'a.pdf', 1, 1, '[]', 'x');
                    """
                )
                conn.commit()
            with patch.object(config, "DB_PATH", db_path), patch.object(
                config, "DATA_DIR", folder
            ), patch.object(config, "PDF_DIR", folder / "pdfs"), patch.object(
                config, "EXERCISE_CROP_DIR", folder / "crops"
            ):
                app_module.db.init_db()
                app_module.db.init_db()
            with closing(sqlite3.connect(db_path)) as conn:
                columns = [r[1] for r in conn.execute("PRAGMA table_info(documents)")]
                row = conn.execute("SELECT title, topic_id FROM documents").fetchone()
            self.assertIn("topic_id", columns)
            self.assertIn("video_queries", columns)
            self.assertEqual(row, ("Alt", None))
        finally:
            shutil.rmtree(folder, ignore_errors=True)


class DocumentNamingTests(unittest.TestCase):
    def test_lecture_titles_are_compact(self):
        import titles

        cases = {
            "2026 10 26 (Lektion 6) Verhältnisformeln und Salznamen": "LE 6",
            "2026 11 09 (Lektion 9.1-aktualisiert) Ergänzung": "LE 9.1",
            "2026 12 07 (Lektion 12.3) Protolyse-Reaktionen": "LE 12.3",
            "LE 9": "LE 9",
            "Lektion 10.1": "LE 10.1",
            "Übungsblatt Säuren und Basen": "Übungsblatt Säuren und Basen",
        }
        for raw, expected in cases.items():
            self.assertEqual(titles.compact_title(raw), expected)

    def test_lecture_documents_sort_numerically_oldest_first(self):
        docs = [
            {"id": 1, "title": "LE 10", "filename": "x.pdf", "created_at": "2026-01-01"},
            {"id": 2, "title": "LE 9.1", "filename": "y.pdf", "created_at": "2026-01-02"},
            {"id": 3, "title": "LE 2", "filename": "z.pdf", "created_at": "2026-01-03"},
            {"id": 4, "title": "Einführung", "filename": "a.pdf", "created_at": "2025-12-01"},
        ]
        ordered = sorted(docs, key=app_module.db.document_sort_key)
        self.assertEqual(
            [doc["title"] for doc in ordered],
            ["LE 2", "LE 9.1", "LE 10", "Einführung"],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
