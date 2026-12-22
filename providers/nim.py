"""NVIDIA NIM über die OpenAI-kompatible Chat-Completions-API."""

import base64
import json
import time

import jsonschema
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    NotFoundError,
    OpenAI,
    PermissionDeniedError,
    RateLimitError,
    UnprocessableEntityError,
)

import ai_core
import config
import pdf_reader


class _FormatUnsupported(Exception):
    """Die API unterstützt das angefragte Antwortformat nicht."""


class _ModelUnavailable(ai_core.AIError):
    """Das Modell antwortet nicht oder existiert nicht; Ersatzmodell möglich."""


class NimProvider:
    name = "nim"
    label = "NVIDIA NIM"
    api_key_name = "NVIDIA_API_KEY"

    def __init__(self):
        self.model_name = config.NIM_MODEL
        self.vision_model_name = (
            config.NIM_VISION_MODEL or "nicht konfiguriert"
        )

    def has_api_key(self):
        return bool(config.NVIDIA_API_KEY)

    @property
    def supports_vision(self):
        return bool(config.NIM_VISION_MODEL and config.NVIDIA_API_KEY)

    @staticmethod
    def _model_for_messages(messages, model=None):
        if model:
            return model
        if config.NIM_VISION_MODEL and ai_core.messages_have_images(messages):
            return config.NIM_VISION_MODEL
        return config.NIM_MODEL

    def _client(self):
        if not config.NVIDIA_API_KEY:
            raise ai_core.AIError(
                "Kein API-Schlüssel gefunden. Bitte NVIDIA_API_KEY in der "
                "Datei .env eintragen (Vorlage: .env.example)."
            )
        return OpenAI(
            api_key=config.NVIDIA_API_KEY,
            base_url=config.NIM_BASE_URL,
            timeout=config.AI_TIMEOUT_SECONDS,
            max_retries=0,
        )

    @staticmethod
    def _retry_delay(exc, attempt):
        delay = config.AI_RETRY_BASE_SECONDS * (2**attempt)
        try:
            retry_after = exc.response.headers.get("retry-after")
        except AttributeError:
            retry_after = None
        if retry_after:
            try:
                delay = max(delay, float(retry_after))
            except ValueError:
                pass
        return min(max(delay, 0), 30)

    @staticmethod
    def _format_unsupported(exc):
        text = str(exc).lower()
        return any(
            marker in text
            for marker in (
                "response_format",
                "json_schema",
                "json schema",
                "structured output",
                "json mode",
                "guided",
            )
        )

    def _chat(self, messages, response_format=None, model=None):
        model = self._model_for_messages(messages, model)
        fallback = config.NIM_FALLBACK_MODEL
        if not fallback or fallback == model:
            return self._chat_with(model, messages, response_format)
        try:
            # Mit Ersatzmodell lohnt kein langes Warten auf ein hängendes Modell.
            return self._chat_with(
                model, messages, response_format, timeout_retries=0
            )
        except _ModelUnavailable:
            return self._chat_with(fallback, messages, response_format)

    def _chat_with(
        self, model, messages, response_format, timeout_retries=None
    ):
        if timeout_retries is None:
            timeout_retries = config.AI_MAX_RETRIES
        kwargs = {
            "model": model,
            "messages": messages,
            "max_tokens": config.MAX_OUTPUT_TOKENS,
            "stream": False,
        }
        if response_format:
            kwargs["response_format"] = response_format
        if not config.NIM_THINKING and model in (
            config.NIM_MODEL,
            config.NIM_VISION_MODEL,
        ):
            kwargs["extra_body"] = {
                "chat_template_kwargs": {"enable_thinking": False}
            }

        attempt = 0
        while True:
            try:
                response = self._client().chat.completions.create(**kwargs)
                break
            except ai_core.AIError:
                raise
            except RateLimitError as exc:
                if attempt >= config.AI_MAX_RETRIES:
                    raise ai_core.AIError(
                        "Das NVIDIA-NIM-Kontingent ist nach "
                        f"{config.AI_MAX_RETRIES} Wiederholungen weiterhin "
                        "erreicht. Bitte später erneut versuchen."
                    ) from exc
                time.sleep(self._retry_delay(exc, attempt))
                attempt += 1
            except AuthenticationError as exc:
                raise ai_core.AIError(
                    "Der NVIDIA-API-Schlüssel wurde abgelehnt. Bitte "
                    "NVIDIA_API_KEY in der .env-Datei prüfen."
                ) from exc
            except PermissionDeniedError as exc:
                if ai_core.messages_have_images(messages):
                    # Vision-Modell nicht freigeschaltet: nur mit Text weiter.
                    raise ai_core.ImageRejected(
                        f"Kein Zugriff auf das Vision-Modell „{model}“."
                    ) from exc
                raise ai_core.AIError(
                    "Der NVIDIA-API-Schlüssel hat keinen Zugriff auf dieses "
                    f"Modell ({model}). Bitte den Zugriff im "
                    "NVIDIA-Konto prüfen oder das Modell in config.py ändern."
                ) from exc
            except NotFoundError as exc:
                if ai_core.messages_have_images(messages):
                    # Vision-Modell existiert nicht (mehr): nur mit Text weiter.
                    raise ai_core.ImageRejected(
                        f"Das Vision-Modell „{model}“ ist nicht verfügbar."
                    ) from exc
                raise _ModelUnavailable(
                    f"Das Modell „{model}“ ist nicht verfügbar. "
                    "Bitte die Modell-ID über GET /v1/models prüfen und "
                    "NIM_MODEL in der .env-Datei anpassen."
                ) from exc
            except APITimeoutError as exc:
                if attempt >= timeout_retries:
                    raise _ModelUnavailable(
                        "Die Anfrage an NVIDIA NIM hat nach "
                        f"{attempt} Wiederholungen zu lange "
                        "gedauert. Bitte CHUNK_TOKEN_BUDGET verringern oder "
                        "es später erneut versuchen."
                    ) from exc
                time.sleep(self._retry_delay(exc, attempt))
                attempt += 1
            except (BadRequestError, UnprocessableEntityError) as exc:
                if response_format and self._format_unsupported(exc):
                    raise _FormatUnsupported() from exc
                if (
                    exc.status_code in (400, 422)
                    and ai_core.messages_have_images(messages)
                ):
                    raise ai_core.ImageRejected(
                        "NVIDIA NIM hat die Anfrage mit Seitenbildern abgelehnt."
                    ) from exc
                raise ai_core.AIError(
                    "NVIDIA NIM hat die Anfrage abgelehnt "
                    f"(Status {exc.status_code}). Möglicherweise ist eine "
                    "Seite zu groß oder das Modell unterstützt das Format "
                    "nicht. Bitte mit weniger Seiten erneut versuchen."
                ) from exc
            except APIConnectionError as exc:
                raise ai_core.AIError(
                    "NVIDIA NIM ist nicht erreichbar. Bitte die "
                    "Internetverbindung prüfen."
                ) from exc
            except APIStatusError as exc:
                if exc.status_code >= 500 and attempt < config.AI_MAX_RETRIES:
                    time.sleep(self._retry_delay(exc, attempt))
                    attempt += 1
                    continue
                error_class = (
                    _ModelUnavailable if exc.status_code >= 500 else ai_core.AIError
                )
                raise error_class(
                    "NVIDIA NIM hat einen Serverfehler gemeldet "
                    f"(Status {exc.status_code})"
                    + (
                        f" nach {config.AI_MAX_RETRIES} Wiederholungen."
                        if exc.status_code >= 500
                        else "."
                    )
                ) from exc
            except Exception as exc:
                raise ai_core.AIError(
                    f"Fehler bei der NVIDIA-NIM-Anfrage: {exc}"
                ) from exc

        if not response.choices:
            raise ai_core.AIError(
                "NVIDIA NIM hat keine Antwort geliefert. Bitte erneut versuchen."
            )

        finish_reason = response.choices[0].finish_reason
        if finish_reason == "length":
            raise ai_core.AIError(
                "Die Antwort wurde zu lang und ist abgeschnitten. Bitte "
                "CHUNK_TOKEN_BUDGET in config.py verringern."
            )
        if finish_reason == "content_filter":
            raise ai_core.AIError(
                "NVIDIA NIM hat die Antwort aus Sicherheitsgründen abgebrochen."
            )
        return response

    @staticmethod
    def _response_text(response):
        content = response.choices[0].message.content
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            text = "".join(
                part.text
                for part in content
                if getattr(part, "type", None) == "text"
                and getattr(part, "text", None)
            )
        else:
            text = ""
        # reasoning_content wird bewusst nicht gelesen. Zusätzlich entfernen
        # wir Denk-Tags, falls ein Modell sie in content schreibt.
        return ai_core.strip_reasoning(text)

    def _blocks_for(self, pdf_path, pages, include_images=None):
        if include_images is None:
            include_images = bool(config.NIM_VISION_MODEL)
        try:
            return pdf_reader.openai_content_blocks(
                pdf_path, pages, include_images=include_images
            )
        except pdf_reader.PDFError as exc:
            raise ai_core.AIError(str(exc)) from exc

    def _messages(self, prompt, blocks):
        return [
            {"role": "system", "content": ai_core.SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [{"type": "text", "text": prompt}, *blocks],
            },
        ]

    def _ask_for_explanation(self, messages):
        for _ in range(2):
            response = self._chat(messages)
            text = self._response_text(response)
            try:
                return ai_core.validate_explanation(text)
            except ValueError:
                messages = [
                    *messages,
                    {
                        "role": "assistant",
                        "content": text[:12_000] if text else "(leere Antwort)",
                    },
                    {"role": "user", "content": ai_core.EXPLANATION_CORRECTION},
                ]
        raise ai_core.AIError(
            "Die Erklärung enthielt nicht die geforderten Abschnitte. "
            "Bitte erneut versuchen."
        )

    def _ask_for_synthesis(self, messages):
        for _ in range(2):
            response = self._chat(messages)
            text = self._response_text(response)
            try:
                return ai_core.validate_synthesis(text)
            except ValueError:
                messages = [
                    *messages,
                    {
                        "role": "assistant",
                        "content": text[:12_000] if text else "(leere Antwort)",
                    },
                    {"role": "user", "content": ai_core.SYNTHESIS_CORRECTION},
                ]
        raise ai_core.AIError(
            "Der Gesamtüberblick enthielt nicht die geforderten Abschnitte. "
            "Bitte erneut versuchen."
        )

    def _synthesise(self, subject, title, summaries):
        prompt = ai_core.synthesis_prompt(subject, title, summaries)
        return self._ask_for_synthesis(self._messages(prompt, []))

    def explain_document(
        self, subject, title, pages, pdf_path, progress=None, state=None
    ):
        if not pages:
            raise ai_core.AIError("Das Dokument enthält keine lesbaren Seiten.")

        chunks = pdf_reader.chunk_pages_for_images(
            pages,
            max_images=config.NIM_MAX_IMAGES_PER_REQUEST,
        )
        total = len(chunks) + (1 if len(chunks) > 1 else 0)
        signature = [[int(page["page"]) for page in chunk] for chunk in chunks]
        state = state if state is not None else {}
        if (
            state.get("kind") != "explain"
            or state.get("signature") != signature
        ):
            state.clear()
            state.update(
                kind="explain",
                signature=signature,
                total=total,
                explanations=[],
            )
        explanations = state.setdefault("explanations", [])
        if len(explanations) > len(chunks):
            state["explanations"] = explanations = []
        if progress:
            progress(
                len(explanations) + (1 if state.get("synthesis") else 0),
                total,
            )

        for index, chunk in enumerate(chunks, start=1):
            if index <= len(explanations):
                continue
            blocks = self._blocks_for(pdf_path, chunk)
            prompt = ai_core.explanation_prompt(
                subject, title, ai_core.page_label(chunk)
            )
            try:
                try:
                    explanation = self._ask_for_explanation(
                        self._messages(prompt, blocks)
                    )
                except ai_core.ImageRejected:
                    if not pdf_reader.blocks_have_images(blocks):
                        raise
                    blocks = self._blocks_for(
                        pdf_path, chunk, include_images=False
                    )
                    explanation = self._ask_for_explanation(
                        self._messages(prompt, blocks)
                    )
            except ai_core.AIError as exc:
                raise ai_core.AIError(
                    f"{exc} ({ai_core.page_label(chunk)})"
                ) from exc
            explanations.append((chunk, explanation))
            if progress:
                progress(index, total)

        parts = []
        if len(chunks) > 1:
            if not state.get("synthesis"):
                summaries = "\n\n".join(
                    f"Abschnitt {ai_core.page_label(chunk)}:\n"
                    f"{ai_core.chunk_summary(explanation)}"
                    for chunk, explanation in explanations
                )
                try:
                    state["synthesis"] = self._synthesise(
                        subject, title, summaries
                    )
                except ai_core.AIError as exc:
                    raise ai_core.AIError(
                        f"{exc} (Gesamtdokument)"
                    ) from exc
            parts.append(state["synthesis"])
            if progress:
                progress(total, total)

        for chunk, explanation in explanations:
            if len(chunks) > 1:
                parts.append(
                    f"**{ai_core.page_label(chunk)}**\n\n{explanation}"
                )
            else:
                parts.append(explanation)

        return "\n\n".join(parts)

    @staticmethod
    def _parse_json(text):
        cleaned = text.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.split("\n", 1)[1] if "\n" in cleaned else ""
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3].rstrip()
        cleaned = cleaned.strip()
        if cleaned.startswith("json"):
            cleaned = cleaned[4:].lstrip()

        try:
            return json.loads(cleaned)
        except (json.JSONDecodeError, TypeError):
            start = cleaned.find("{")
            end = cleaned.rfind("}")
            if start == -1 or end <= start:
                return None
            try:
                return json.loads(cleaned[start : end + 1])
            except json.JSONDecodeError:
                return None

    def _ask_for_questions(self, messages, response_format):
        """Fragt nach JSON und wiederholt bei ungültiger Antwort genau einmal."""
        for _ in range(2):
            response = self._chat(messages, response_format=response_format)
            raw = self._response_text(response)
            data = self._parse_json(raw)
            if data is not None:
                try:
                    raw_questions = ai_core.validate_questions(data)
                except jsonschema.ValidationError:
                    pass
                else:
                    questions = ai_core.normalise_questions(raw_questions)
                    if questions:
                        return questions

            messages = [
                *messages,
                {
                    "role": "assistant",
                    "content": raw[:12_000] if raw else "(leere Antwort)",
                },
                {"role": "user", "content": ai_core.JSON_CORRECTION},
            ]

        return None

    def _ask_for_questions_with_image_fallback(
        self, messages, blocks, prompt, pdf_path, chunk, response_format
    ):
        try:
            return self._ask_for_questions(messages, response_format)
        except ai_core.ImageRejected:
            if not pdf_reader.blocks_have_images(blocks):
                raise
            text_blocks = self._blocks_for(
                pdf_path, chunk, include_images=False
            )
            return self._ask_for_questions(
                self._messages(prompt, text_blocks), response_format
            )

    def _ask_for_structured(
        self, messages, response_format, validator, model=None
    ):
        """Fragt strukturiertes JSON ab und wiederholt bei ungültiger Antwort."""
        last_error = "keine gültige JSON-Antwort"
        for _ in range(2):
            response = self._chat(
                messages,
                response_format=response_format,
                model=model,
            )
            raw = self._response_text(response)
            data = self._parse_json(raw)
            if data is not None:
                try:
                    result = validator(data)
                except (ValueError, jsonschema.ValidationError) as exc:
                    last_error = str(exc) or "ungültige Anker"
                else:
                    if result is not None:
                        return result

            messages = [
                *messages,
                {
                    "role": "assistant",
                    "content": raw[:12_000] if raw else "(leere Antwort)",
                },
                {"role": "user", "content": ai_core.JSON_CORRECTION},
            ]

        raise ai_core.AIError(
            "Die Modellantwort war nach einer Wiederholung ungültig: "
            f"{last_error}"
        )

    def video_queries(self, subject, title, channel, material):
        """Englische Suchbegriffe für die Kanalsuche nach Lernvideos."""
        messages = [
            {"role": "system", "content": ai_core.SYSTEM_PROMPT},
            {
                "role": "user",
                "content": ai_core.video_query_prompt(
                    subject, title, channel, material
                ),
            },
        ]
        for response_format in self._response_formats(
            ai_core.VIDEO_QUERY_SCHEMA, "videosuche"
        ):
            try:
                return self._ask_for_structured(
                    messages, response_format, ai_core.validate_video_queries
                )
            except _FormatUnsupported:
                continue
        raise ai_core.AIError(
            "Die Suchbegriffe für Lernvideos konnten nicht erstellt werden."
        )

    def complete_text(self, prompt, system=None):
        """Freie Textantwort für Zusammenfassungen, Aufgaben lösen und Ähnliches."""
        messages = [
            {"role": "system", "content": system or ai_core.SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ]
        response = self._chat(messages)
        text = self._response_text(response)
        if not text:
            raise ai_core.AIError("Die KI hat keine Antwort geliefert. Bitte erneut versuchen.")
        return text

    def complete_json(self, prompt, schema, validator=None, name="antwort"):
        """Strukturierte JSON-Antwort mit Schema, Fallback und einem Retry."""
        schema_text = json.dumps(schema, ensure_ascii=False)
        messages = [
            {"role": "system", "content": ai_core.SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    f"{prompt}\n\nAntworte ausschließlich mit einem JSON-Objekt "
                    "nach diesem Schema, ohne Markdown und ohne Denktext:\n"
                    f"{schema_text}"
                ),
            },
        ]
        check = validator or (lambda data: data)
        for response_format in self._response_formats(schema, name):
            try:
                result = self._ask_for_structured(messages, response_format, check)
            except _FormatUnsupported:
                continue
            if result is not None:
                return result
        raise ai_core.AIError(
            "Die KI hat keine gültige strukturierte Antwort geliefert. "
            "Bitte erneut versuchen."
        )

    def find_exercises(self, subject, title, blocks_by_page):
        """Liefert nur Anker; die Aufgabentexte kommen aus den PDF-Blöcken."""
        anchors = []
        for page, blocks in blocks_by_page.items():
            if not any(
                block.get("kind", "text") == "text" for block in blocks
            ):
                continue

            prompt = ai_core.exercise_anchor_prompt(
                subject, title, {page: blocks}
            )
            prompt += (
                "\n\nAntworte ausschließlich mit einem JSON-Objekt nach diesem "
                "Schema, ohne Markdown und ohne Denktext:\n"
                + json.dumps(ai_core.EXERCISE_SCHEMA, ensure_ascii=False)
            )
            messages = self._messages(prompt, [])
            found = None

            for response_format in self._response_formats(
                ai_core.EXERCISE_SCHEMA, "originalaufgaben"
            ):
                try:
                    found = self._ask_for_structured(
                        messages,
                        response_format,
                        lambda data, p=page, b=blocks: ai_core.validate_exercise_anchors(
                            data, {p: b}
                        ),
                    )
                except _FormatUnsupported:
                    continue
                if found is not None:
                    break

            if found is None:
                raise ai_core.AIError(
                    "Die Originalaufgaben konnten auf Seite "
                    f"{page} nicht zuverlässig erkannt werden. Bitte erneut "
                    "versuchen."
                )
            anchors.extend(found)

        return anchors

    def find_scanned_exercises(
        self, subject, title, page_number, image_bytes, media_type="image/jpeg"
    ):
        if not config.NIM_VISION_MODEL:
            raise ai_core.AIError(
                "Für Scans ist kein bildfähiges NIM-Modell konfiguriert. "
                "Bitte NIM_VISION_MODEL in .env setzen."
            )

        image = base64.b64encode(image_bytes).decode("ascii")
        prompt = ai_core.scan_exercise_prompt(subject, title, page_number)
        prompt += (
            "\n\nAntworte ausschließlich mit einem JSON-Objekt nach diesem "
            "Schema, ohne Markdown und ohne Denktext:\n"
            + json.dumps(ai_core.SCAN_EXERCISE_SCHEMA, ensure_ascii=False)
        )
        messages = [
            {"role": "system", "content": ai_core.SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{media_type};base64,{image}",
                        },
                    },
                ],
            },
        ]

        found = None
        for response_format in self._response_formats(
            ai_core.SCAN_EXERCISE_SCHEMA, "scan_originalaufgaben"
        ):
            try:
                found = self._ask_for_structured(
                    messages,
                    response_format,
                    lambda data: ai_core.normalise_scan_exercises(
                        data, page_number
                    ),
                    model=config.NIM_VISION_MODEL,
                )
            except _FormatUnsupported:
                continue
            if found is not None:
                break

        if found is None:
            raise ai_core.AIError(
                "Die gescannte Seite konnte nicht zuverlässig transkribiert "
                "werden. Bitte NIM_VISION_MODEL prüfen."
            )
        return found

    @staticmethod
    def _response_formats(schema=None, name="uebungstest"):
        schema = schema or ai_core.TEST_SCHEMA
        if not config.NIM_USE_STRUCTURED_OUTPUT:
            return [None]
        return [
            {
                "type": "json_schema",
                "json_schema": {
                    "name": name,
                    "strict": True,
                    "schema": schema,
                },
            },
            {"type": "json_object"},
            None,
        ]

    def _generate_chunk(self, subject, title, chunk, pdf_path, count, mc_budget):
        blocks = self._blocks_for(pdf_path, chunk)
        prompt = ai_core.test_prompt(
            subject, title, ai_core.page_label(chunk), count, mc_budget
        )
        prompt += (
            "\n\nAntworte ausschließlich mit einem JSON-Objekt nach diesem "
            "Schema, ohne Markdown und ohne Denktext:\n"
            + json.dumps(ai_core.TEST_SCHEMA, ensure_ascii=False)
        )
        messages = self._messages(prompt, blocks)

        for response_format in self._response_formats():
            try:
                questions = self._ask_for_questions_with_image_fallback(
                    messages,
                    blocks,
                    prompt,
                    pdf_path,
                    chunk,
                    response_format,
                )
            except _FormatUnsupported:
                continue
            if questions:
                return questions[:count]

        raise ai_core.AIError(
            "Das Modell hat keinen gültigen Test geliefert. Bitte erneut "
            "versuchen."
        )

    def generate_test(
        self, subject, title, pages, pdf_path, count, progress=None, state=None
    ):
        if not pages:
            raise ai_core.AIError("Das Dokument enthält keine lesbaren Seiten.")

        count = max(1, min(int(count), config.MAX_TEST_QUESTIONS))
        chunks = pdf_reader.chunk_pages_for_images(
            pages,
            max_images=config.NIM_MAX_IMAGES_PER_REQUEST,
        )
        plan = ai_core.plan_question_chunks(chunks, count)
        total = len(plan)
        signature = [
            {
                "pages": [int(page["page"]) for page in chunk],
                "count": chunk_count,
            }
            for chunk, chunk_count in plan
        ]
        state = state if state is not None else {}
        if (
            state.get("kind") != "test"
            or state.get("signature") != signature
        ):
            state.clear()
            state.update(
                kind="test",
                signature=signature,
                total=total,
                chunk_results=[],
                mc_remaining=min(3, max(0, count // 5)),
            )
        chunk_results = state.setdefault("chunk_results", [])
        if len(chunk_results) > len(plan):
            state["chunk_results"] = chunk_results = []
        mc_remaining = state.get(
            "mc_remaining", min(3, max(0, count // 5))
        )
        if progress:
            progress(len(chunk_results), total)

        for index, (chunk, chunk_count) in enumerate(plan, start=1):
            if index <= len(chunk_results):
                continue
            chunk_mc = min(mc_remaining, chunk_count)
            try:
                chunk_questions = self._generate_chunk(
                    subject,
                    title,
                    chunk,
                    pdf_path,
                    chunk_count,
                    chunk_mc,
                )
            except ai_core.AIError as exc:
                raise ai_core.AIError(
                    f"{exc} ({ai_core.page_label(chunk)})"
                ) from exc
            chunk_results.append(chunk_questions[:chunk_count])
            mc_remaining = max(0, mc_remaining - chunk_mc)
            state["mc_remaining"] = mc_remaining
            if progress:
                progress(index, total)

        questions = [
            question
            for chunk_questions in chunk_results
            for question in chunk_questions
        ]
        unique = ai_core.dedupe_questions(questions)[:count]
        if not unique:
            raise ai_core.AIError(
                "Das Modell hat keine Fragen geliefert. Bitte erneut versuchen."
            )
        return unique
