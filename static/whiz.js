"use strict";

/* Studienhelfer · Interaktionen für die WhizNote-Oberfläche.
   Die bestehenden Upload-, Erklärungs- und Quiz-Formulare bleiben in app.js. */

function whizCsrfToken() {
  const meta = document.querySelector('meta[name="csrf-token"]');
  return meta ? meta.content : "";
}

async function whizJsonRequest(url, payload = {}, method = "POST") {
  const response = await fetch(url, {
    method,
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": whizCsrfToken()
    },
    body: method === "GET" ? undefined : JSON.stringify(payload || {})
  });
  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  if (!response.ok || !data || data.ok === false) {
    const message =
      (data && data.error) ||
      "Das hat nicht geklappt. Bitte lade die Seite neu und versuche es noch einmal.";
    const error = new Error(message);
    error.status = response.status;
    error.data = data;
    throw error;
  }
  return data;
}

function whizConfirm(options) {
  if (typeof window.askConfirm === "function") {
    return window.askConfirm(options);
  }
  return Promise.resolve(window.confirm(options.message || "Fortfahren?"));
}

function setStatus(node, message, kind = "") {
  if (!node) return;
  node.textContent = message || "";
  node.classList.toggle("is-error", kind === "error");
  node.classList.toggle("is-success", kind === "success");
}

function setButtonBusy(button, busy, busyLabel) {
  if (!button) return;
  if (!button.dataset.originalLabel) {
    button.dataset.originalLabel = button.textContent.trim();
  }
  button.disabled = Boolean(busy);
  button.classList.toggle("is-busy", Boolean(busy));
  button.setAttribute("aria-busy", busy ? "true" : "false");
  if (busy) {
    button.textContent = busyLabel || "Bitte warten …";
  } else {
    button.textContent = button.dataset.originalLabel;
  }
}

function whizRenderMath(node) {
  if (!node || typeof window.renderMathInElement !== "function") return;
  window.renderMathInElement(node, {
    delimiters: [
      { left: "$$", right: "$$", display: true },
      { left: "\\[", right: "\\]", display: true },
      { left: "$", right: "$", display: false },
      { left: "\\(", right: "\\)", display: false }
    ],
    throwOnError: false
  });
}

function readJsonScript(id, fallback) {
  const node = document.getElementById(id);
  if (!node) return fallback;
  try {
    return JSON.parse(node.textContent);
  } catch {
    return fallback;
  }
}

function findToolStatus(button) {
  if (!button) return null;
  const host = button.closest(".tool-header, .panel, .empty, .feature");
  if (host) {
    const inside = host.querySelector("[data-tool-status]");
    if (inside) return inside;
  }
  const own = document.querySelector("[data-tool-status]");
  if (own) return own;
  return document.querySelector(".status");
}

/* --- Mobile Navigation --------------------------------------------------- */

function initNav() {
  const toggle = document.querySelector("[data-nav-toggle]");
  const nav = document.getElementById("main-nav");
  if (!toggle || !nav) return;

  const close = () => {
    document.body.classList.remove("nav-open");
    toggle.setAttribute("aria-expanded", "false");
  };

  toggle.addEventListener("click", (event) => {
    event.stopPropagation();
    const open = !document.body.classList.contains("nav-open");
    document.body.classList.toggle("nav-open", open);
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
  });

  document.addEventListener("click", (event) => {
    if (!document.body.classList.contains("nav-open")) return;
    if (nav.contains(event.target) || toggle.contains(event.target)) return;
    close();
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") close();
  });

  window.addEventListener("resize", () => {
    if (window.innerWidth > 1040) close();
  });
}

/* --- Generische KI-Werkzeuge (Flashcards, Summary, Mind Map) ------------- */

function initGenericGenerate() {
  document.querySelectorAll(".js-tool-generate").forEach((button) => {
    button.addEventListener("click", async () => {
      if (button.disabled) return;
      if (button.dataset.confirm) {
        const ok = await whizConfirm({
          title: button.dataset.confirmTitle || "Bitte bestätigen",
          message: button.dataset.confirm,
          confirmLabel: button.dataset.confirmLabel || "Fortfahren",
          danger: button.dataset.confirmDanger === "true"
        });
        if (!ok) return;
      }

      let payload = {};
      try {
        payload = button.dataset.payload ? JSON.parse(button.dataset.payload) : {};
      } catch {
        payload = {};
      }

      const status = findToolStatus(button);
      setStatus(status, "Wird erstellt …");
      setButtonBusy(button, true, "Wird erstellt …");

      try {
        const data = await whizJsonRequest(button.dataset.url, payload);
        if (data.redirect_url && button.dataset.redirect === "url") {
          window.location.href = data.redirect_url;
          return;
        }
        if (data.redirect_url) {
          window.location.href = data.redirect_url;
          return;
        }
        const count = Number(data.count);
        setStatus(
          status,
          Number.isFinite(count) && count > 0
            ? `${count} Karten erstellt – Seite wird neu geladen …`
            : "Fertig – Seite wird neu geladen …",
          "success"
        );
        window.setTimeout(() => window.location.reload(), 450);
      } catch (error) {
        setStatus(status, error.message, "error");
        setButtonBusy(button, false);
      }
    });
  });
}

/* --- Flashcards Review --------------------------------------------------- */

function initFlashcardReview() {
  const root = document.getElementById("flashcard-review");
  if (!root) return;

  const dueCards = readJsonScript("fc-due-data", []) || [];
  const allCards = readJsonScript("fc-all-data", []) || [];
  if (!allCards.length) return;

  const heading = root.querySelector("[data-fc-heading]");
  const progressLabel = root.querySelector("[data-fc-progress-label]");
  const progressBar = root.querySelector("[data-fc-progress]");
  const emptyBox = root.querySelector("[data-fc-empty]");
  const stage = root.querySelector("[data-fc-stage]");
  const doneBox = root.querySelector("[data-fc-done]");
  const cardBox = root.querySelector("[data-fc-card]");
  const tag = root.querySelector("[data-fc-tag]");
  const front = root.querySelector("[data-fc-front]");
  const back = root.querySelector("[data-fc-back]");
  const backText = root.querySelector("[data-fc-back-text]");
  const hint = root.querySelector("[data-fc-hint]");
  const revealButton = root.querySelector("[data-fc-reveal]");
  const ratingBox = root.querySelector("[data-fc-rating]");
  const ratingButtons = Array.from(root.querySelectorAll("[data-fc-rate]"));
  const status = root.querySelector("[data-fc-status]");
  const doneCount = root.querySelector("[data-fc-done-count]");
  const doneTitle = root.querySelector("[data-fc-done-title]");
  const doneText = root.querySelector("[data-fc-done-text]");
  const restartButton = root.querySelector("[data-fc-restart]");
  const startAllButton = root.querySelector("[data-fc-start-all]");

  const reviewUrlTemplate = root.dataset.reviewUrl || "";
  const state = {
    queue: [],
    index: 0,
    reviewed: 0,
    revealed: false,
    mode: "due",
    busy: false
  };

  const hide = (node, hidden) => {
    if (node) node.hidden = Boolean(hidden);
  };

  const updateProgress = () => {
    const total = state.queue.length;
    const position = Math.min(state.index + 1, total);
    if (progressLabel) {
      progressLabel.textContent = total ? `Karte ${position} / ${total}` : "0 fällig";
    }
    if (progressBar) {
      progressBar.style.width = `${total ? Math.round((state.reviewed / total) * 100) : 0}%`;
    }
  };

  const renderCard = () => {
    const card = state.queue[state.index];
    if (!card) return;
    state.revealed = false;
    state.busy = false;
    if (tag) tag.textContent = "Vorderseite";
    if (front) front.textContent = card.front || "";
    if (backText) backText.textContent = card.back || "";
    hide(back, true);
    hide(revealButton, false);
    hide(ratingBox, true);
    hide(hint, false);
    if (hint) hint.textContent = "Klicke auf die Karte oder drücke die Leertaste, um die Antwort zu sehen.";
    if (ratingButtons) {
      ratingButtons.forEach((button) => {
        button.disabled = false;
      });
    }
    if (status) status.textContent = "";
    if (cardBox) cardBox.focus({ preventScroll: true });
    updateProgress();
  };

  const reveal = () => {
    if (state.revealed || !state.queue.length) return;
    state.revealed = true;
    if (tag) tag.textContent = "Rückseite";
    hide(back, false);
    hide(revealButton, true);
    hide(ratingBox, false);
    hide(hint, true);
    const firstRating = ratingButtons[0];
    if (firstRating) firstRating.focus({ preventScroll: true });
  };

  const finishRound = () => {
    hide(stage, true);
    hide(doneBox, false);
    if (doneCount) doneCount.textContent = String(state.reviewed);
    if (doneTitle) doneTitle.textContent = "Runde abgeschlossen.";
    if (doneText) {
      doneText.textContent =
        state.mode === "all"
          ? "Du hast alle Karten durchgearbeitet. Die nächsten Termine sind gespeichert."
          : "Deine Bewertungen sind gespeichert. Die nächsten Termine wurden geplant.";
    }
    if (progressLabel) progressLabel.textContent = `${state.reviewed} bewertet`;
    if (progressBar) progressBar.style.width = "100%";
    if (heading) heading.textContent = "Runde abgeschlossen";
    const ring = root.querySelector(".fc-done-ring");
    if (ring) ring.style.setProperty("--p", "100");
  };

  const startRound = (cards, mode) => {
    state.queue = cards.slice();
    state.index = 0;
    state.reviewed = 0;
    state.revealed = false;
    state.busy = false;
    state.mode = mode;
    hide(doneBox, true);
    hide(emptyBox, true);
    hide(stage, false);
    if (heading) {
      heading.textContent =
        mode === "all" ? "Alle Karten üben" : "Heutige Wiederholung";
    }
    renderCard();
    if (cardBox) cardBox.focus({ preventScroll: true });
  };

  const rate = async (rating) => {
    if (!state.revealed || state.busy) return;
    const card = state.queue[state.index];
    if (!card) return;
    state.busy = true;
    ratingButtons.forEach((button) => {
      button.disabled = true;
    });
    setStatus(status, "Bewertung wird gespeichert …");

    const url = reviewUrlTemplate.replace(/\/0\/review$/, `/${card.id}/review`);
    try {
      await whizJsonRequest(url, { rating });
      state.reviewed += 1;
      state.index += 1;
      if (state.index >= state.queue.length) {
        finishRound();
        return;
      }
      renderCard();
    } catch (error) {
      setStatus(status, error.message, "error");
      state.busy = false;
      ratingButtons.forEach((button) => {
        button.disabled = false;
      });
    }
  };

  if (revealButton) revealButton.addEventListener("click", reveal);
  if (cardBox) cardBox.addEventListener("click", reveal);

  ratingButtons.forEach((button) => {
    button.addEventListener("click", () => rate(button.dataset.fcRate));
  });

  if (startAllButton) {
    startAllButton.addEventListener("click", () => startRound(allCards, "all"));
  }

  if (restartButton) {
    restartButton.addEventListener("click", () => {
      if (dueCards.length && state.mode !== "all") {
        startRound(dueCards, "due");
      } else {
        startRound(allCards, "all");
      }
    });
  }

  document.addEventListener("keydown", (event) => {
    if (stage && !stage.hidden) {
      const target = event.target;
      const editing =
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable);
      if (editing || document.querySelector("dialog[open]")) return;

      if (!state.revealed && (event.key === " " || event.key === "Enter")) {
        if (target && ["BUTTON", "A", "SUMMARY"].includes(target.tagName)) {
          return;
        }
        event.preventDefault();
        reveal();
      } else if (state.revealed) {
        if (event.key === "1") rate("again");
        if (event.key === "2") rate("good");
        if (event.key === "3") rate("easy");
      }
    }
  });

  if (dueCards.length) {
    startRound(dueCards, "due");
  } else {
    hide(stage, true);
    hide(doneBox, true);
    hide(emptyBox, false);
    if (heading) heading.textContent = "Heute erledigt";
    if (progressLabel) progressLabel.textContent = "0 fällig";
  }
}

/* --- Quiz-Player --------------------------------------------------------- */

function initQuiz() {
  const app = document.getElementById("quiz-app");
  const payload = readJsonScript("quiz-data", null);
  if (!app || !payload || !Array.isArray(payload.questions)) return;

  const questions = payload.questions;
  const intro = app.querySelector("[data-quiz-intro]");
  const run = app.querySelector("[data-quiz-run]");
  const result = app.querySelector("[data-quiz-result]");
  const beginButton = app.querySelector("[data-quiz-begin]");
  const retryButton = app.querySelector("[data-quiz-retry]");
  const quitButton = app.querySelector("[data-quiz-quit]");
  const counter = app.querySelector("[data-quiz-counter]");
  const scoreLabel = app.querySelector("[data-quiz-score]");
  const progressBar = app.querySelector("[data-quiz-progress]");
  const questionBody = app.querySelector("[data-quiz-question]");
  const feedback = app.querySelector("[data-quiz-feedback]");
  const nextButton = app.querySelector("[data-quiz-next]");
  const resultScore = app.querySelector("[data-quiz-result-score]");
  const resultTotal = app.querySelector("[data-quiz-result-total]");
  const resultTitle = app.querySelector("[data-quiz-result-title]");
  const resultText = app.querySelector("[data-quiz-result-text]");
  const resultRing = app.querySelector("[data-quiz-ring]");
  const attemptUrl = app.dataset.attemptUrl;

  const state = {
    index: 0,
    score: 0,
    answers: [],
    answeredCurrent: false,
    busy: false
  };

  const show = (node, visible) => {
    if (node) node.hidden = !visible;
  };

  const updateScore = () => {
    if (scoreLabel) scoreLabel.textContent = `${state.score} richtig`;
  };

  const updateProgress = () => {
    if (counter) counter.textContent = `Frage ${state.index + 1} von ${questions.length}`;
    if (progressBar) {
      progressBar.style.width = `${Math.round((state.index / questions.length) * 100)}%`;
    }
  };

  const resetNext = () => {
    show(nextButton, false);
    if (nextButton) nextButton.disabled = false;
  };

  const showNextButton = () => {
    if (!nextButton) return;
    nextButton.hidden = false;
    nextButton.disabled = false;
    nextButton.textContent =
      state.index + 1 >= questions.length ? "Auswerten →" : "Weiter →";
    nextButton.focus({ preventScroll: true });
  };

  const showFeedback = (kind, title, answerHtml) => {
    if (!feedback) return;
    feedback.hidden = false;
    feedback.className = `quiz-feedback is-${kind}`;
    feedback.innerHTML = "";
    const head = document.createElement("div");
    head.className = "quiz-feedback-head";
    head.textContent = title;
    feedback.appendChild(head);
    if (answerHtml) {
      const answer = document.createElement("div");
      answer.className = "answer-text prose";
      answer.innerHTML = answerHtml;
      feedback.appendChild(answer);
      whizRenderMath(answer);
    }
  };

  const finish = async () => {
    if (state.busy) return;
    state.busy = true;
    if (nextButton) nextButton.disabled = true;
    if (feedback) {
      feedback.hidden = false;
      feedback.className = "quiz-feedback";
      feedback.textContent = "Ergebnis wird gespeichert …";
    }
    try {
      const data = await whizJsonRequest(attemptUrl, { answers: state.answers });
      state.busy = false;
      show(run, false);
      show(result, true);
      const total = Number(data.total) || questions.length;
      const score = Number(data.score) || 0;
      const percent = Number.isFinite(Number(data.percent))
        ? Math.max(0, Math.min(100, Number(data.percent)))
        : total
          ? Math.round((score / total) * 100)
          : 0;
      if (resultScore) resultScore.textContent = String(score);
      if (resultTotal) resultTotal.textContent = `von ${total}`;
      if (resultRing) resultRing.style.setProperty("--p", String(percent));
      if (resultTitle) {
        resultTitle.textContent =
          percent >= 85
            ? "Sehr gut"
            : percent >= 70
              ? "Gut"
              : percent >= 50
                ? "Ausbaufähig"
                : "Noch nicht erreicht";
      }
      if (resultText) {
        resultText.textContent = `Du hast ${score} von ${total} Fragen richtig beantwortet (${percent}%). Der Versuch wurde gespeichert.`;
      }
      if (progressBar) progressBar.style.width = "100%";
      if (result) result.scrollIntoView({ block: "nearest", behavior: "smooth" });
    } catch (error) {
      state.busy = false;
      showFeedback("wrong", "Speichern fehlgeschlagen", "");
      if (feedback) {
        const p = document.createElement("div");
        p.className = "answer-text";
        p.textContent = error.message;
        feedback.appendChild(p);
      }
      if (nextButton) nextButton.disabled = false;
    }
  };

  const handleAnswer = (index, answer, correct) => {
    if (state.answeredCurrent) return;
    state.answeredCurrent = true;
    state.answers[index] = answer;
    if (correct) state.score += 1;
    updateScore();
    showNextButton();
  };

  const renderQuestion = () => {
    const question = questions[state.index];
    state.answeredCurrent = false;
    if (feedback) {
      feedback.hidden = true;
      feedback.innerHTML = "";
      feedback.className = "quiz-feedback";
    }
    resetNext();
    if (!questionBody) return;
    questionBody.innerHTML = "";
    updateProgress();
    updateScore();

    const title = document.createElement("div");
    title.className = "q-title";
    title.innerHTML = question.frage_html || "";
    questionBody.appendChild(title);
    whizRenderMath(title);

    if (question.typ === "multiple_choice" && Array.isArray(question.optionen)) {
      const options = document.createElement("div");
      options.className = "quiz-options";
      const correctIndex = Number(question.richtige_option);
      question.optionen.forEach((optionText, optionIndex) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "quiz-option";
        const letter = document.createElement("span");
        letter.className = "quiz-option-letter";
        letter.textContent = String.fromCharCode(65 + optionIndex);
        const text = document.createElement("span");
        text.textContent = optionText;
        button.appendChild(letter);
        button.appendChild(text);
        button.addEventListener("click", () => {
          if (state.answeredCurrent) return;
          const isCorrect = optionIndex === correctIndex;
          Array.from(options.querySelectorAll(".quiz-option")).forEach((item, idx) => {
            item.disabled = true;
            if (idx === correctIndex) item.classList.add("is-correct");
          });
          if (!isCorrect) button.classList.add("is-wrong");
          showFeedback(
            isCorrect ? "correct" : "wrong",
            isCorrect ? "Richtig." : "Nicht richtig.",
            question.antwort_html || ""
          );
          handleAnswer(state.index, { selected: optionIndex }, isCorrect);
        });
        options.appendChild(button);
      });
      questionBody.appendChild(options);
      return;
    }

    const open = document.createElement("div");
    open.className = "quiz-open";
    const textarea = document.createElement("textarea");
    textarea.rows = 5;
    textarea.placeholder = "Schreibe deine Antwort in eigenen Worten …";
    textarea.maxLength = 1000;
    const revealAnswer = document.createElement("button");
    revealAnswer.type = "button";
    revealAnswer.className = "btn btn-secondary";
    revealAnswer.textContent = "Musterlösung zeigen";
    open.appendChild(textarea);
    open.appendChild(revealAnswer);
    questionBody.appendChild(open);
    textarea.focus({ preventScroll: true });

    revealAnswer.addEventListener("click", () => {
      if (state.answeredCurrent) return;
      const answerText = textarea.value.trim();
      if (!answerText) {
        textarea.focus();
        showFeedback("wrong", "Bitte zuerst eine Antwort eingeben.", "");
        if (feedback) {
          const p = document.createElement("div");
          p.className = "answer-text";
          p.textContent = "Auch eine kurze Antwort reicht; danach kannst du dich mit der Musterlösung vergleichen.";
          feedback.appendChild(p);
        }
        return;
      }
      textarea.disabled = true;
      revealAnswer.disabled = true;
      showFeedback("correct", "Musterlösung", question.antwort_html || "");
      const selfGrade = document.createElement("div");
      selfGrade.className = "quiz-selfgrade";
      const grade = (correct, button) => {
        if (state.answeredCurrent) return;
        selfGrade.querySelectorAll("button").forEach((item) => {
          item.disabled = true;
        });
        showFeedback(
          correct ? "correct" : "wrong",
          correct ? "Als richtig gewertet" : "Als noch nicht richtig gewertet",
          question.antwort_html || ""
        );
        handleAnswer(state.index, { correct, text: answerText }, correct);
      };
      const right = document.createElement("button");
      right.type = "button";
      right.className = "btn btn-primary btn-small";
      right.textContent = "Das hatte ich richtig";
      right.addEventListener("click", () => grade(true, right));
      const wrong = document.createElement("button");
      wrong.type = "button";
      wrong.className = "btn btn-secondary btn-small";
      wrong.textContent = "Noch nicht ganz";
      wrong.addEventListener("click", () => grade(false, wrong));
      selfGrade.appendChild(right);
      selfGrade.appendChild(wrong);
      if (feedback) feedback.appendChild(selfGrade);
    });
  };

  const start = () => {
    state.index = 0;
    state.score = 0;
    state.answers = [];
    state.answeredCurrent = false;
    state.busy = false;
    show(intro, false);
    show(result, false);
    show(run, true);
    renderQuestion();
  };

  const backToIntro = () => {
    show(run, false);
    show(result, false);
    show(intro, true);
  };

  if (beginButton) beginButton.addEventListener("click", start);
  if (retryButton) retryButton.addEventListener("click", start);
  if (quitButton) {
    quitButton.addEventListener("click", async () => {
      if (!state.answers.length) {
        backToIntro();
        return;
      }
      const ok = await whizConfirm({
        title: "Quiz beenden?",
        message: "Deine bisherigen Antworten werden nicht gespeichert.",
        confirmLabel: "Beenden",
        danger: true
      });
      if (ok) backToIntro();
    });
  }
  if (nextButton) {
    nextButton.addEventListener("click", () => {
      if (state.busy) return;
      if (state.index + 1 >= questions.length) {
        finish();
        return;
      }
      state.index += 1;
      renderQuestion();
    });
  }
}

/* --- Song It: Generieren, Sprachstimme und Beat -------------------------- */

function initSong() {
  const root = document.getElementById("song-app");
  if (!root) return;

  const chips = Array.from(root.querySelectorAll("[data-song-style]"));
  const hint = root.querySelector("[data-song-style-hint]");
  let selectedStyle = "pop";

  const selectStyle = (chip) => {
    chips.forEach((item) => {
      const active = item === chip;
      item.classList.toggle("is-active", active);
      item.setAttribute("aria-pressed", active ? "true" : "false");
    });
    selectedStyle = chip.dataset.songStyle || "pop";
    if (hint) hint.textContent = chip.dataset.styleHint || "";
  };

  if (chips.length) {
    const activeChip =
      chips.find((chip) => chip.classList.contains("is-active")) ||
      chips.find((chip) => chip.dataset.songStyle === "pop") ||
      chips[0];
    selectStyle(activeChip);
  }

  chips.forEach((chip) => {
    chip.addEventListener("click", () => {
      if (chip.disabled) return;
      selectStyle(chip);
    });
  });

  const status = root.querySelector("[data-tool-status]");
  const generateButton = root.querySelector(".js-song-generate");
  if (generateButton) {
    generateButton.addEventListener("click", async () => {
      if (generateButton.disabled) return;
      setStatus(status, "Lern-Song wird erstellt …");
      setButtonBusy(generateButton, true, "Lern-Song wird erstellt …");
      try {
        const data = await whizJsonRequest(generateButton.dataset.url, {
          style: selectedStyle
        });
        if (data.redirect_url) {
          window.location.href = data.redirect_url;
          return;
        }
        window.location.reload();
      } catch (error) {
        setStatus(status, error.message, "error");
        setButtonBusy(generateButton, false);
      }
    });
  }

  const songData = readJsonScript("song-data", null);
  const toggleButton = root.querySelector("[data-song-toggle]");
  const result = root.querySelector("[data-song-result]");
  const lyricNodes = Array.from(root.querySelectorAll("[data-song-lyrics] .lyric-line"));
  if (!songData || !toggleButton || !result || !lyricNodes.length) return;

  const labelNode = toggleButton.querySelector("[data-song-toggle-label]");
  const glyphNode = toggleButton.querySelector(".play-glyph");
  const waveBars = Array.from(root.querySelectorAll("[data-song-wave] i"));
  waveBars.forEach((bar, index) => bar.style.setProperty("--i", String(index % 7)));

  const lines = String(songData.lyrics || "")
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .map((text) => ({
      text,
      isSection: text.startsWith("[") && text.endsWith("]")
    }));

  const STYLE_AUDIO = {
    pop: { rate: 1.02, pitch: 1.06, tempo: 104 },
    lofi: { rate: 0.86, pitch: 0.94, tempo: 76 },
    hiphop: { rate: 1.08, pitch: 0.98, tempo: 92 },
    acoustic: { rate: 0.95, pitch: 1.02, tempo: 84 },
    rock: { rate: 1.04, pitch: 1.04, tempo: 118 },
    kpop: { rate: 1.05, pitch: 1.1, tempo: 112 },
    reggae: { rate: 0.91, pitch: 1.0, tempo: 88 }
  };

  let playing = false;
  let playToken = 0;
  let audioCtx = null;
  let beatTimer = null;
  let beatStep = 0;
  let noiseBuffer = null;

  const currentAudio = () => STYLE_AUDIO[songData.style] || STYLE_AUDIO.pop;

  const clearHighlight = () => {
    lyricNodes.forEach((node) => node.classList.remove("is-speaking"));
  };

  const setPlayingUi = (active) => {
    result.classList.toggle("is-playing", active);
    toggleButton.classList.toggle("is-playing", active);
    toggleButton.setAttribute("aria-pressed", active ? "true" : "false");
    if (labelNode) labelNode.textContent = active ? "Lern-Song stoppen" : "Lern-Song abspielen";
    if (glyphNode) glyphNode.textContent = active ? "■" : "▶";
  };

  const ensureAudio = () => {
    if (audioCtx) return audioCtx;
    const AudioCtor = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtor) return null;
    try {
      audioCtx = new AudioCtor();
      const length = Math.floor(audioCtx.sampleRate * 0.25);
      noiseBuffer = audioCtx.createBuffer(1, length, audioCtx.sampleRate);
      const channel = noiseBuffer.getChannelData(0);
      for (let i = 0; i < length; i += 1) {
        channel[i] = Math.random() * 2 - 1;
      }
    } catch {
      audioCtx = null;
    }
    return audioCtx;
  };

  const playKick = (ctx, when, strong = 1) => {
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(135, when);
    osc.frequency.exponentialRampToValueAtTime(46, when + 0.12);
    gain.gain.setValueAtTime(0.0001, when);
    gain.gain.exponentialRampToValueAtTime(0.14 * strong, when + 0.008);
    gain.gain.exponentialRampToValueAtTime(0.0001, when + 0.17);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(when);
    osc.stop(when + 0.19);
  };

  const playHat = (ctx, when, strong = 1) => {
    if (!noiseBuffer) return;
    const source = ctx.createBufferSource();
    source.buffer = noiseBuffer;
    const filter = ctx.createBiquadFilter();
    filter.type = "highpass";
    filter.frequency.value = 6200;
    const gain = ctx.createGain();
    gain.gain.setValueAtTime(0.0001, when);
    gain.gain.exponentialRampToValueAtTime(0.028 * strong, when + 0.004);
    gain.gain.exponentialRampToValueAtTime(0.0001, when + 0.055);
    source.connect(filter);
    filter.connect(gain);
    gain.connect(ctx.destination);
    source.start(when);
    source.stop(when + 0.07);
  };

  const playSnare = (ctx, when) => {
    if (!noiseBuffer) return;
    const source = ctx.createBufferSource();
    source.buffer = noiseBuffer;
    const filter = ctx.createBiquadFilter();
    filter.type = "bandpass";
    filter.frequency.value = 1800;
    filter.Q.value = 0.9;
    const gain = ctx.createGain();
    gain.gain.setValueAtTime(0.0001, when);
    gain.gain.exponentialRampToValueAtTime(0.06, when + 0.005);
    gain.gain.exponentialRampToValueAtTime(0.0001, when + 0.11);
    source.connect(filter);
    filter.connect(gain);
    gain.connect(ctx.destination);
    source.start(when);
    source.stop(when + 0.13);
  };

  const stopBeat = () => {
    if (beatTimer) {
      window.clearInterval(beatTimer);
      beatTimer = null;
    }
  };

  const startBeat = () => {
    const ctx = ensureAudio();
    if (!ctx) return;
    if (ctx.state === "suspended") {
      ctx.resume().catch(() => {});
    }
    stopBeat();
    beatStep = 0;
    const cfg = currentAudio();
    const interval = 60000 / cfg.tempo / 2;
    const tick = () => {
      if (!playing) return;
      const when = ctx.currentTime + 0.03;
      if (beatStep % 2 === 0) playKick(ctx, when, beatStep % 4 === 0 ? 1 : 0.72);
      if (beatStep % 4 === 2) playSnare(ctx, when);
      playHat(ctx, when, beatStep % 2 === 0 ? 0.65 : 1);
      beatStep = (beatStep + 1) % 16;
    };
    tick();
    beatTimer = window.setInterval(tick, interval);
  };

  const completePlayback = () => {
    if (!playing) return;
    playing = false;
    stopBeat();
    clearHighlight();
    setPlayingUi(false);
  };

  const stopPlayback = () => {
    playing = false;
    playToken += 1;
    stopBeat();
    clearHighlight();
    if ("speechSynthesis" in window) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        // Sprechstimme ist optional.
      }
    }
    setPlayingUi(false);
  };

  const speakWithTimer = (token) => {
    let index = 0;
    const step = () => {
      if (!playing || token !== playToken) return;
      clearHighlight();
      if (index >= lines.length) {
        completePlayback();
        return;
      }
      const line = lines[index];
      const node = lyricNodes[index];
      if (node) node.classList.add("is-speaking");
      const delay = line.isSection
        ? 420
        : Math.max(1500, Math.min(6500, line.text.length * 62));
      index += 1;
      window.setTimeout(step, delay);
    };
    step();
  };

  const speakLines = (token) => {
    if (!("speechSynthesis" in window) || typeof window.SpeechSynthesisUtterance !== "function") {
      speakWithTimer(token);
      return;
    }
    const synth = window.speechSynthesis;
    let availableVoices = [];
    try {
      availableVoices = synth.getVoices ? synth.getVoices() : [];
    } catch {
      availableVoices = [];
    }
    if (!availableVoices.length) {
      // Ohne installierte Stimme bleibt die visuelle Karaoke-Wiedergabe mit Beat nutzbar.
      speakWithTimer(token);
      return;
    }
    const cfg = currentAudio();
    try {
      synth.cancel();
    } catch {
      // ignorieren
    }
    let index = 0;

    const next = () => {
      if (!playing || token !== playToken) return;
      clearHighlight();
      if (index >= lines.length) {
        completePlayback();
        return;
      }
      const line = lines[index];
      const node = lyricNodes[index];
      index += 1;

      if (line.isSection) {
        if (node) node.classList.add("is-speaking");
        window.setTimeout(() => {
          if (playing && token === playToken) next();
        }, 420);
        return;
      }

      if (node) node.classList.add("is-speaking");
      if (typeof window.SpeechSynthesisUtterance !== "function") {
        window.setTimeout(() => {
          if (playing && token === playToken) next();
        }, Math.max(1500, Math.min(6500, line.text.length * 62)));
        return;
      }

      const utterance = new window.SpeechSynthesisUtterance(line.text.replace(/\[.*?\]/g, ""));
      utterance.lang = "de-DE";
      utterance.rate = cfg.rate;
      utterance.pitch = cfg.pitch;
      const germanVoice = availableVoices.find((voice) =>
        String(voice.lang || "").toLowerCase().startsWith("de")
      );
      if (germanVoice) utterance.voice = germanVoice;

      let settled = false;
      let watchdog = null;
      const done = () => {
        if (settled) return;
        settled = true;
        if (watchdog) window.clearTimeout(watchdog);
        if (!playing || token !== playToken) return;
        window.setTimeout(next, 130);
      };
      utterance.onend = done;
      utterance.onerror = done;
      try {
        synth.speak(utterance);
      } catch {
        done();
      }
      watchdog = window.setTimeout(() => {
        if (!settled && playing && token === playToken) {
          try {
            synth.cancel();
          } catch {
            // ignorieren
          }
          done();
        }
      }, Math.max(5500, line.text.length * 105 + 2600));
    };
    next();
  };

  toggleButton.addEventListener("click", () => {
    if (playing) {
      stopPlayback();
      return;
    }
    playing = true;
    playToken += 1;
    const token = playToken;
    clearHighlight();
    setPlayingUi(true);
    startBeat();
    speakLines(token);
  });

  window.addEventListener("beforeunload", stopPlayback);
  window.addEventListener("pagehide", stopPlayback);
}

/* --- Mind Map: SVG-Layout und Knoten-Details ----------------------------- */

function initMindmap() {
  const canvas = document.getElementById("mindmap-canvas");
  const data = readJsonScript("mindmap-data", null);
  if (!canvas || !data || !Array.isArray(data.nodes)) return;

  const rawNodes = data.nodes;
  const byId = new Map();
  rawNodes.forEach((raw, index) => {
    if (!raw || typeof raw !== "object") return;
    let id = String(raw.id || `n${index}`);
    if (byId.has(id)) id = `${id}_${index}`;
    byId.set(id, {
      id,
      label: String(raw.label || "Knoten"),
      detail: String(raw.detail || ""),
      parent: raw.parent == null || raw.parent === "" ? null : String(raw.parent),
      children: []
    });
  });

  if (!byId.size) {
    byId.set("root", {
      id: "root",
      label: String(data.title || "Mindmap"),
      detail: "",
      parent: null,
      children: []
    });
  }

  let roots = Array.from(byId.values()).filter(
    (node) => node.parent === null || !byId.has(node.parent) || node.parent === node.id
  );
  if (!roots.length) roots = [byId.values().next().value];

  let root = roots[0];
  if (roots.length > 1) {
    root = {
      id: "__root",
      label: String(data.title || "Mindmap"),
      detail: "Hauptthema der Mindmap.",
      parent: null,
      children: roots.slice()
    };
    roots.forEach((node) => {
      node._attached = true;
    });
  }

  const rootsInTree = new Set(roots.map((node) => node.id));
  Array.from(byId.values()).forEach((node) => {
    if (rootsInTree.has(node.id)) return;
    const parent = byId.get(node.parent);
    if (parent && parent !== node) {
      parent.children.push(node);
      node._parentRef = parent;
      return;
    }
    root.children.push(node);
    node._parentRef = root;
  });

  const layoutRoot = root;
  layoutRoot._parentRef = null;

  // Zyklen entfernen und Tiefe auf höchstens 2 begrenzen.
  const seen = new Set();
  const clean = (node, depth, parent) => {
    if (!node || seen.has(node.id)) return false;
    seen.add(node.id);
    node.depth = Math.min(depth, 2);
    node._parentRef = parent;
    const kids = depth < 2 ? node.children : [];
    node.children = [];
    kids.forEach((child) => {
      if (clean(child, depth + 1, node)) node.children.push(child);
    });
    return true;
  };
  clean(layoutRoot, 0, null);

  const WIDTH = 1040;
  const ROW = 64;
  const TOP = 46;
  const LEAF_H = 46;
  let row = 0;

  const layout = (node) => {
    const depth = node.depth || 0;
    const kids = depth < 2 ? node.children : [];
    if (!kids.length) {
      node.y = TOP + row * ROW + LEAF_H / 2;
      node.x = depth === 0 ? 30 : depth === 1 ? 330 : 620;
      node.w = depth === 0 ? 250 : depth === 1 ? 250 : 380;
      node.h = depth === 0 ? 64 : depth === 1 ? 48 : LEAF_H;
      row += 1;
      return node.y;
    }
    const ys = kids.map(layout);
    node.y = (Math.min(...ys) + Math.max(...ys)) / 2;
    node.x = depth === 0 ? 30 : depth === 1 ? 330 : 620;
    node.w = depth === 0 ? 250 : depth === 1 ? 250 : 380;
    node.h = depth === 0 ? 64 : depth === 1 ? 48 : LEAF_H;
    return node.y;
  };
  layout(layoutRoot);
  const HEIGHT = Math.max(520, TOP + row * ROW + 54);

  const NS = "http://www.w3.org/2000/svg";
  const make = (name, attrs = {}) => {
    const node = document.createElementNS(NS, name);
    Object.entries(attrs).forEach(([key, value]) => {
      if (value !== null && value !== undefined) node.setAttribute(key, String(value));
    });
    return node;
  };

  const svg = make("svg", {
    viewBox: `0 0 ${WIDTH} ${HEIGHT}`,
    preserveAspectRatio: "xMinYMin meet",
    role: "img",
    "aria-label": `Mindmap zu ${data.title || "Dokument"}`
  });
  svg.style.width = "100%";
  svg.style.height = "auto";
  svg.style.minHeight = "440px";
  svg.style.minWidth = "760px";
  svg.style.display = "block";

  const links = make("g", { class: "mm-links", fill: "none" });
  const nodesLayer = make("g", { class: "mm-nodes" });
  svg.appendChild(links);
  svg.appendChild(nodesLayer);

  const readableMath = (value) =>
    String(value || "")
      .replace(/\\left|\\right/g, "")
      .replace(/\\Leftrightarrow|\\iff/g, "⇔")
      .replace(/\\leftrightarrow/g, "↔")
      .replace(/\\Rightarrow/g, "⇒")
      .replace(/\\rightarrow/g, "→")
      .replace(/\\cdot/g, "·")
      .replace(/\\times/g, "×")
      .replace(/\\approx/g, "≈")
      .replace(/\\neq|\\ne\b/g, "≠")
      .replace(/\\leq|\\le\b/g, "≤")
      .replace(/\\geq|\\ge\b/g, "≥")
      .replace(/\\frac\{([^{}]+)\}\{([^{}]+)\}/g, "$1/$2")
      .replace(/\\sqrt\{([^{}]+)\}/g, "√($1)")
      .replace(/\\(log|ln|sin|cos|tan)/g, "$1")
      .replace(/\\[a-zA-Z]+/g, "")
      .replace(/[{}]/g, "")
      .replace(/\$/g, "")
      .replace(/\s+/g, " ")
      .trim();

  const fit = (text, limit) => {
    const clean = readableMath(text);
    return clean.length > limit ? `${clean.slice(0, limit - 1).trimEnd()}…` : clean;
  };

  const allNodes = [];
  const walk = (node) => {
    allNodes.push(node);
    node.children.forEach(walk);
  };
  walk(layoutRoot);

  allNodes.forEach((node) => {
    node.children.forEach((child) => {
      const x1 = node.x + node.w;
      const y1 = node.y;
      const x2 = child.x;
      const y2 = child.y;
      const mid = Math.max(48, (x2 - x1) * 0.48);
      const path = make("path", {
        d: `M ${x1} ${y1} C ${x1 + mid} ${y1}, ${x2 - mid} ${y2}, ${x2} ${y2}`,
        stroke: child.depth === 1 ? "rgba(125, 207, 255, 0.34)" : "rgba(192, 202, 245, 0.17)",
        "stroke-width": child.depth === 1 ? 1.7 : 1.4,
        "stroke-linecap": "round"
      });
      links.appendChild(path);
    });
  });

  const titleNode = document.querySelector("[data-mm-detail-title]");
  const detailNode = document.querySelector("[data-mm-detail-text]");
  const groups = new Map();

  const describe = (node) => {
    if (node.detail) return node.detail;
    if (node.children.length) {
      return `Hauptast mit ${node.children.length} ${node.children.length === 1 ? "Unterpunkt" : "Unterpunkten"}.`;
    }
    return "Klicke auf einen anderen Knoten, um weitere Details zu sehen.";
  };

  const selectNode = (node) => {
    groups.forEach((group, id) => {
      group.classList.toggle("is-selected", id === node.id);
    });
    if (titleNode) titleNode.textContent = node.label;
    if (detailNode) detailNode.textContent = describe(node);
  };

  allNodes.forEach((node) => {
    const group = make("g", {
      class: "mm-node",
      transform: `translate(${node.x}, ${node.y - node.h / 2})`,
      tabindex: 0,
      role: "button",
      "aria-label": `${node.label}${node.detail ? ": " + node.detail : ""}`
    });
    const isRoot = node.depth === 0;
    const isBranch = node.depth === 1;
    const rect = make("rect", {
      width: node.w,
      height: node.h,
      rx: isRoot ? 16 : 12,
      ry: isRoot ? 16 : 12,
      fill: isRoot ? "#7aa2f7" : isBranch ? "#2f3549" : "#24283b",
      stroke: isRoot
        ? "rgba(255,255,255,0.22)"
        : isBranch
          ? "rgba(125, 207, 255, 0.42)"
          : "rgba(192, 202, 245, 0.16)",
      "stroke-width": 1.2
    });
    const label = make("text", {
      x: 16,
      y: node.h / 2,
      "dominant-baseline": "central",
      "font-size": isRoot ? 17 : isBranch ? 14.5 : 13.5,
      "font-weight": isRoot ? 600 : isBranch ? 550 : 450,
      fill: isRoot ? "#16161e" : isBranch ? "#d7ecff" : "#a9b1d6"
    });
    label.textContent = fit(node.label, isRoot ? 21 : isBranch ? 25 : 43);
    group.appendChild(rect);
    group.appendChild(label);
    group.addEventListener("click", () => selectNode(node));
    group.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        selectNode(node);
      }
    });
    nodesLayer.appendChild(group);
    groups.set(node.id, group);
  });

  canvas.innerHTML = "";
  canvas.appendChild(svg);
  selectNode(layoutRoot);

  let scale = 1;
  const applyZoom = () => {
    svg.style.width = `${Math.round(scale * 100)}%`;
    svg.style.minWidth = `${Math.round(760 * scale)}px`;
  };
  const zoomIn = document.querySelector("[data-mm-zoom-in]");
  const zoomOut = document.querySelector("[data-mm-zoom-out]");
  const zoomReset = document.querySelector("[data-mm-zoom-reset]");
  if (zoomIn) {
    zoomIn.addEventListener("click", () => {
      scale = Math.min(2.2, scale + 0.2);
      applyZoom();
    });
  }
  if (zoomOut) {
    zoomOut.addEventListener("click", () => {
      scale = Math.max(0.8, scale - 0.2);
      applyZoom();
    });
  }
  if (zoomReset) {
    zoomReset.addEventListener("click", () => {
      scale = 1;
      applyZoom();
      canvas.scrollTo({ left: 0, top: 0, behavior: "smooth" });
    });
  }
}

/* --- Solve AI ------------------------------------------------------------ */

function initSolve() {
  const form = document.querySelector("[data-solve-form]");
  if (!form) return;
  const textarea = form.querySelector('textarea[name="question"]');
  const select = form.querySelector('select[name="document_id"]');
  const button = form.querySelector("[data-solve-submit]");
  const status = form.querySelector("[data-solve-status]");

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (button && button.disabled) return;
    const question = textarea ? textarea.value.trim() : "";
    if (question.length < 3) {
      setStatus(status, "Bitte gib eine Aufgabe oder Frage ein.", "error");
      if (textarea) textarea.focus();
      return;
    }
    if (question.length > 5000) {
      setStatus(status, "Die Aufgabe ist zu lang (max. 5000 Zeichen).", "error");
      return;
    }
    setStatus(status, "Lösung wird erstellt …");
    setButtonBusy(button, true, "Wird erstellt …");
    try {
      const data = await whizJsonRequest(form.dataset.url, {
        question,
        document_id: select && select.value ? select.value : null
      });
      if (data.redirect_url) {
        window.location.href = data.redirect_url;
        return;
      }
      window.location.reload();
    } catch (error) {
      setStatus(status, error.message, "error");
      setButtonBusy(button, false);
    }
  });
}

/* --- Paper Grader -------------------------------------------------------- */

function initPaper() {
  const form = document.querySelector("[data-paper-form]");
  if (!form) return;
  const textarea = form.querySelector('textarea[name="text"]');
  const task = form.querySelector('input[name="task"]');
  const rubric = form.querySelector('textarea[name="rubric"]');
  const button = form.querySelector("[data-paper-submit]");
  const status = form.querySelector("[data-paper-status]");

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (button && button.disabled) return;
    const text = textarea ? textarea.value.trim() : "";
    if (text.length < 40) {
      setStatus(status, "Bitte gib mindestens 40 Zeichen Text ein.", "error");
      if (textarea) textarea.focus();
      return;
    }
    if (text.length > 20000) {
      setStatus(status, "Der Text ist zu lang (max. 20.000 Zeichen).", "error");
      return;
    }
    setStatus(status, "Der Text wird bewertet …");
    setButtonBusy(button, true, "Wird bewertet …");
    try {
      const data = await whizJsonRequest(form.dataset.url, {
        text,
        task: task ? task.value.trim() : "",
        rubric: rubric ? rubric.value.trim() : ""
      });
      if (data.redirect_url) {
        window.location.href = data.redirect_url;
        return;
      }
      window.location.reload();
    } catch (error) {
      setStatus(status, error.message, "error");
      setButtonBusy(button, false);
    }
  });
}

/* --- Start --------------------------------------------------------------- */

function initWhiz() {
  initNav();
  initGenericGenerate();
  initFlashcardReview();
  initQuiz();
  initSong();
  initMindmap();
  initSolve();
  initPaper();
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initWhiz);
} else {
  initWhiz();
}
