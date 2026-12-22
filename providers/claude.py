"""Claude als alternativer Anbieter."""

import base64
import json
import time

import jsonschema
from anthropic import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    Anthropic,
    AuthenticationError,
    RateLimitError,
)

import ai_core
import config
import pdf_reader


class ClaudeProvider:
    name = "claude"
    label = "Claude"
    api_key_name = "ANTHROPIC_API_KEY"

    def __init__(self):
        self.model_name = config.CLAUDE_MODEL
        self.vision_model_name = config.CLAUDE_MODEL

    def has_api_key(self):
        return bool(config.ANTHROPIC_API_KEY)

    @property
    def supports_vision(self):
        # Claude wird hier als bildfähig behandelt; die App hat dafür keinen
        # separaten Vision-Modellnamen.
        return True

    def _client(self):
        if not config.ANTHROPIC_API_KEY:
            raise ai_core.AIError(
                "Kein API-Schlüssel gefunden. Bitte ANTHROPIC_API_KEY in der "
                "Datei .env eintragen (Vorlage: .env.example)."
            )
        return Anthropic(
            api_key=config.ANTHROPIC_API_KEY,
            base_url=config.ANTHROPIC_BASE_URL,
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

    def _request(self, messages, output_config=None, system=None):
        kwargs = {
            "model": config.CLAUDE_MODEL,
            "max_tokens": config.MAX_OUTPUT_TOKENS,
            "system": system or ai_core.SYSTEM_PROMPT,
            "messages": messages,
        }
        if output_config:
            kwargs["output_config"] = output_config

        attempt = 0
        while True:
            try:
                response = self._client().messages.create(**kwargs)
                break
            except ai_core.AIError:
                raise
            except AuthenticationError as exc:
                raise ai_core.AIError(
                    "Der Claude-API-Schlüssel wurde abgelehnt. Bitte "
                    "ANTHROPIC_API_KEY in der .env-Datei prüfen."
                ) from exc
            except RateLimitError as exc:
                if attempt >= config.AI_MAX_RETRIES:
                    raise ai_core.AIError(
                        "Das Claude-API-Limit ist nach "
                        f"{config.AI_MAX_RETRIES} Wiederholungen weiterhin "
                        "erreicht. Bitte später erneut versuchen."
                    ) from exc
                time.sleep(self._retry_delay(exc, attempt))
                attempt += 1
            except APITimeoutError as exc:
                if attempt >= config.AI_MAX_RETRIES:
                    raise ai_core.AIError(
                        "Die Claude-Anfrage hat nach "
                        f"{config.AI_MAX_RETRIES} Wiederholungen zu lange "
                        "gedauert. Bitte CHUNK_TOKEN_BUDGET verringern oder "
                        "es später erneut versuchen."
                    ) from exc
                time.sleep(self._retry_delay(exc, attempt))
                attempt += 1
            except APIConnectionError as exc:
                raise ai_core.AIError(
                    "Die Claude-API ist nicht erreichbar. Bitte die "
                    "Internetverbindung prüfen."
                ) from exc
            except APIStatusError as exc:
                if exc.status_code >= 500 and attempt < config.AI_MAX_RETRIES:
                    time.sleep(self._retry_delay(exc, attempt))
                    attempt += 1
                    continue
                if (
                    exc.status_code in (400, 422)
                    and ai_core.messages_have_images(messages)
                ):
                    raise ai_core.ImageRejected(
                        "Claude hat die Anfrage mit Seitenbildern abgelehnt."
                    ) from exc
                raise ai_core.AIError(
                    "Die Claude-API hat einen Serverfehler gemeldet "
                    f"(Status {exc.status_code})"
                    + (
                        f" nach {config.AI_MAX_RETRIES} Wiederholungen."
                        if exc.status_code >= 500
                        else "."
                    )
                ) from exc
            except Exception as exc:
                raise ai_core.AIError(
                    f"Fehler bei der Claude-Anfrage: {exc}"
                ) from exc

        if response.stop_reason == "max_tokens":
            raise ai_core.AIError(
                "Die Antwort wurde zu lang und ist abgeschnitten. Bitte "
                "CHUNK_TOKEN_BUDGET in config.py verringern."
            )
        if response.stop_reason == "refusal":
            raise ai_core.AIError("Claude konnte diese Anfrage nicht beantworten.")
        return response

    @staticmethod
    def _text(response):
        return "".join(
            block.text for block in response.content if block.type == "text"
        ).strip()

    @staticmethod
    def _parse_json(text):
        cleaned = (text or "").strip()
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

    def _ask_for_questions(self, messages, output_config):
        """Validiert die Testantwort und wiederholt bei Fehlern genau einmal."""
        for _ in range(2):
            response = self._request(messages, output_config=output_config)
            raw = self._text(response)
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
        self, messages, blocks, prompt, pdf_path, chunk, output_config
    ):
        try:
            return self._ask_for_questions(messages, output_config)
        except ai_core.ImageRejected:
            if not pdf_reader.blocks_have_images(blocks):
                raise
            text_blocks = self._blocks_for(
                pdf_path, chunk, include_images=False
            )
            text_blocks.append({"type": "text", "text": prompt})
            return self._ask_for_questions(
                [{"role": "user", "content": text_blocks}], output_config
            )

    def _ask_for_structured(self, messages, output_config, validator):
        last_error = "keine gültige JSON-Antwort"
        for _ in range(2):
            response = self._request(messages, output_config=output_config)
            raw = self._text(response)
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
        return self._ask_for_structured(
            [
                {
                    "role": "user",
                    "content": ai_core.video_query_prompt(
                        subject, title, channel, material
                    ),
                }
            ],
            output_config={
                "format": {
                    "type": "json_schema",
                    "schema": ai_core.VIDEO_QUERY_SCHEMA,
                }
            },
            validator=ai_core.validate_video_queries,
        )

    def complete_text(self, prompt, system=None):
        response = self._request(
            [{"role": "user", "content": prompt}], system=system
        )
        text = self._text(response)
        if not text:
            raise ai_core.AIError("Die KI hat keine Antwort geliefert. Bitte erneut versuchen.")
        return text

    def complete_json(self, prompt, schema, validator=None, name="antwort"):
        schema_text = json.dumps(schema, ensure_ascii=False)
        messages = [
            {
                "role": "user",
                "content": (
                    f"{prompt}\n\nAntworte ausschließlich mit einem JSON-Objekt "
                    "nach diesem Schema, ohne Markdown und ohne Denktext:\n"
                    f"{schema_text}"
                ),
            }
        ]
        check = validator or (lambda data: data)
        result = self._ask_for_structured(
            messages,
            output_config={
                "format": {
                    "type": "json_schema",
                    "schema": schema,
                }
            },
            validator=check,
        )
        if result is None:
            raise ai_core.AIError(
                "Die KI hat keine gültige strukturierte Antwort geliefert. "
                "Bitte erneut versuchen."
            )
        return result

    def find_exercises(self, subject, title, blocks_by_page):
        anchors = []
        for page, blocks in blocks_by_page.items():
            if not any(
                block.get("kind", "text") == "text" for block in blocks
            ):
                continue

            prompt = ai_core.exercise_anchor_prompt(
                subject, title, {page: blocks}
            )
            found = self._ask_for_structured(
                [{"role": "user", "content": prompt}],
                output_config={
                    "format": {
                        "type": "json_schema",
                        "schema": ai_core.EXERCISE_SCHEMA,
                    }
                },
                validator=lambda data, p=page, b=blocks: ai_core.validate_exercise_anchors(
                    data, {p: b}
                ),
            )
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
        prompt = ai_core.scan_exercise_prompt(subject, title, page_number)
        prompt += (
            "\n\nAntworte ausschließlich mit einem JSON-Objekt nach diesem "
            "Schema, ohne Markdown und ohne Denktext:\n"
            + json.dumps(ai_core.SCAN_EXERCISE_SCHEMA, ensure_ascii=False)
        )
        image = base64.b64encode(image_bytes).decode("ascii")
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": media_type,
                            "data": image,
                        },
                    },
                ],
            }
        ]
        found = self._ask_for_structured(
            messages,
            output_config={
                "format": {
                    "type": "json_schema",
                    "schema": ai_core.SCAN_EXERCISE_SCHEMA,
                }
            },
            validator=lambda data: ai_core.normalise_scan_exercises(
                data, page_number
            ),
        )
        if found is None:
            raise ai_core.AIError(
                "Die gescannte Seite konnte nicht zuverlässig transkribiert "
                "werden. Bitte erneut versuchen."
            )
        return found

    def _blocks_for(self, pdf_path, pages, include_images=True):
        try:
            return pdf_reader.content_blocks(
                pdf_path, pages, include_images=include_images
            )
        except pdf_reader.PDFError as exc:
            raise ai_core.AIError(str(exc)) from exc

    def _ask_for_explanation(self, messages):
        for _ in range(2):
            response = self._request(messages)
            text = self._text(response)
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
            response = self._request(messages)
            text = self._text(response)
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
        return self._ask_for_synthesis([{"role": "user", "content": prompt}])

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
            blocks.append({"type": "text", "text": prompt})
            try:
                try:
                    explanation = self._ask_for_explanation(
                        [{"role": "user", "content": blocks}]
                    )
                except ai_core.ImageRejected:
                    if not pdf_reader.blocks_have_images(blocks):
                        raise
                    blocks = self._blocks_for(
                        pdf_path, chunk, include_images=False
                    )
                    blocks.append({"type": "text", "text": prompt})
                    explanation = self._ask_for_explanation(
                        [{"role": "user", "content": blocks}]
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
            blocks = self._blocks_for(pdf_path, chunk)
            prompt = ai_core.test_prompt(
                subject, title, ai_core.page_label(chunk), chunk_count
            )
            blocks.append({"type": "text", "text": prompt})
            try:
                chunk_questions = self._ask_for_questions_with_image_fallback(
                    [{"role": "user", "content": blocks}],
                    blocks,
                    prompt,
                    pdf_path,
                    chunk,
                    output_config={
                        "format": {
                            "type": "json_schema",
                            "schema": ai_core.TEST_SCHEMA,
                        }
                    },
                )
            except ai_core.AIError as exc:
                raise ai_core.AIError(
                    f"{exc} ({ai_core.page_label(chunk)})"
                ) from exc
            if not chunk_questions:
                raise ai_core.AIError(
                    "Claude hat keinen gültigen Test geliefert. Bitte erneut "
                    "versuchen."
                )
            chunk_results.append(chunk_questions[:chunk_count])
            mc_remaining = max(0, mc_remaining - min(mc_remaining, chunk_count))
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
                "Claude hat keinen gültigen Test geliefert. Bitte erneut versuchen."
            )
        return unique
