"use strict";

function csrfToken() {
  const meta = document.querySelector('meta[name="csrf-token"]');
  return meta ? meta.content : "";
}

function jsonHeaders(extra = {}) {
  return {
    Accept: "application/json",
    "X-CSRF-Token": csrfToken(),
    ...extra
  };
}

function askConfirm({
  title = "Bitte bestätigen",
  message,
  confirmLabel = "Bestätigen",
  danger = false
}) {
  const dialog = document.getElementById("confirm-dialog");
  if (!dialog || typeof dialog.showModal !== "function") {
    return Promise.resolve(window.confirm(message));
  }

  const titleNode = document.getElementById("confirm-title");
  const messageNode = document.getElementById("confirm-message");
  const okButton = document.getElementById("confirm-ok");

  titleNode.textContent = title;
  messageNode.textContent = message;
  okButton.textContent = confirmLabel;
  okButton.classList.toggle("btn-danger", danger);
  dialog.returnValue = "";

  return new Promise((resolve) => {
    const onClose = () => {
      dialog.removeEventListener("close", onClose);
      resolve(dialog.returnValue === "confirm");
    };
    dialog.addEventListener("close", onClose);
    dialog.showModal();
  });
}

function startProgress(element, container, label) {
  const url = element?.dataset.progressUrl;
  if (!url || !container) {
    return () => {};
  }

  const bar = container.querySelector(".progress-bar");
  const text = container.querySelector(".progress-text");
  let stopped = false;
  let inFlight = false;

  container.hidden = false;
  if (bar) bar.style.width = "0%";
  if (text) text.textContent = `${label} wird vorbereitet …`;

  const update = async () => {
    if (stopped || inFlight) return;
    inFlight = true;
    try {
      const response = await fetch(url, { headers: { Accept: "application/json" } });
      if (!response.ok) return;
      const data = await response.json();
      if (stopped) return;
      const total = Number(data.total) || 0;
      const current = Number(data.current) || 0;
      if (total > 0) {
        const percent = Math.min(100, Math.round((current / total) * 100));
        if (bar) bar.style.width = `${percent}%`;
        if (text) {
          text.textContent = `${data.label || label}: Abschnitt ${current} von ${total}`;
        }
      } else if (text) {
        text.textContent = `${data.label || label} läuft …`;
      }
    } catch {
      // Ein einzelner fehlgeschlagener Poll ist kein Grund, die Anfrage abzubrechen.
    } finally {
      inFlight = false;
    }
  };

  update();
  const timer = window.setInterval(update, 1000);
  return () => {
    stopped = true;
    window.clearInterval(timer);
    container.hidden = true;
  };
}

function renderMath() {
  if (typeof window.renderMathInElement !== "function") return;
  window.renderMathInElement(document.body, {
    delimiters: [
      { left: "$$", right: "$$", display: true },
      { left: "\\[", right: "\\]", display: true },
      { left: "$", right: "$", display: false },
      { left: "\\(", right: "\\)", display: false }
    ],
    throwOnError: false,
    ignoredTags: ["script", "noscript", "style", "textarea", "pre", "code", "option"]
  });
}

// Upload-Warteschlange der Fachseite: erst alle PDFs hochladen, dann die
// Erklärungen nacheinander erstellen (eine KI-Anfrage nach der anderen).
const uploadQueue = { uploads: [], explains: [], running: false, failed: 0 };

window.addEventListener("beforeunload", (event) => {
  if (!uploadQueue.running) return;
  event.preventDefault();
  event.returnValue = "";
});

function queueList(form) {
  const anchor = form.closest(".tree-topic-actions") || form;
  let list = anchor.nextElementSibling;
  if (!list?.classList.contains("upload-queue")) {
    list = document.createElement("ul");
    list.className = "upload-queue";
    list.setAttribute("aria-live", "polite");
    anchor.after(list);
  }
  return list;
}

function queueRow(list, filename) {
  const row = document.createElement("li");
  row.className = "queue-item";
  row.innerHTML =
    '<span class="queue-name"></span><span class="queue-status"></span>' +
    '<div class="progress" hidden><div class="progress-track">' +
    '<div class="progress-bar"></div></div><span class="progress-text"></span></div>';
  row.querySelector(".queue-name").textContent = filename;
  list.append(row);
  return row;
}

function setQueueStatus(row, text, state = "busy") {
  row.dataset.state = state;
  row.querySelector(".queue-status").textContent = text;
}

function enqueueUploads(form, files) {
  form.closest(".tree-topic")?.querySelector(".tree-empty")?.remove();
  const list = queueList(form);
  files.forEach((file) => {
    const row = queueRow(list, file.name);
    setQueueStatus(row, "wartet …", "waiting");
    uploadQueue.uploads.push({ form, file, row });
  });
  runUploadQueue();
}

async function uploadQueuedFile(item) {
  setQueueStatus(item.row, "wird hochgeladen …");
  const body = new FormData(item.form);
  body.delete("pdf");
  body.append("pdf", item.file);
  try {
    const response = await fetch(item.form.action, {
      method: "POST",
      headers: jsonHeaders(),
      body
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) {
      throw new Error(data.error || "Das Hochladen hat nicht geklappt.");
    }
    const link = document.createElement("a");
    link.className = "queue-name";
    link.href = data.url;
    link.target = "_blank";
    link.rel = "noopener";
    link.textContent = data.title;
    item.row.querySelector(".queue-name").replaceWith(link);
    item.document = data;
    if (data.explain) {
      setQueueStatus(item.row, "hochgeladen · Erklärung wartet …", "waiting");
      uploadQueue.explains.push(item);
    } else {
      setQueueStatus(item.row, "hochgeladen", "done");
    }
  } catch (error) {
    uploadQueue.failed += 1;
    setQueueStatus(item.row, error.message, "error");
  }
}

async function explainQueuedFile(item) {
  setQueueStatus(item.row, "Erklärung läuft …");
  const stopProgress = startProgress(
    { dataset: { progressUrl: item.document.progress_url } },
    item.row.querySelector(".progress"),
    "Erklärung"
  );
  try {
    const response = await fetch(item.document.explain_url, {
      method: "POST",
      headers: jsonHeaders()
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) {
      throw new Error(data.error || "Die Erklärung konnte nicht erstellt werden.");
    }
    setQueueStatus(item.row, "Erklärung fertig", "done");
  } catch (error) {
    uploadQueue.failed += 1;
    setQueueStatus(
      item.row,
      `${error.message} Auf der Dokumentseite kannst du es noch einmal versuchen.`,
      "error"
    );
  } finally {
    stopProgress();
  }
}

async function runUploadQueue() {
  if (uploadQueue.running) return;
  uploadQueue.running = true;
  try {
    while (uploadQueue.uploads.length || uploadQueue.explains.length) {
      // Neue Dateien zuerst hochladen, damit nichts auf eine Erklärung wartet.
      if (uploadQueue.uploads.length) {
        await uploadQueuedFile(uploadQueue.uploads.shift());
      } else {
        await explainQueuedFile(uploadQueue.explains.shift());
      }
    }
  } finally {
    uploadQueue.running = false;
  }
  // Ohne Fehler zeigt das Neuladen die neuen PDFs im Themenbaum. Mit Fehlern
  // bleiben die Meldungen stehen, bis man selbst neu lädt.
  if (!uploadQueue.failed) {
    window.location.reload();
    return;
  }
  document.querySelectorAll(".upload-queue").forEach((list) => {
    if (list.querySelector(".queue-done")) return;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn btn-ghost btn-small queue-done";
    button.textContent = "Fertig – Seite neu laden";
    button.addEventListener("click", () => window.location.reload());
    list.append(button);
  });
}

// Lernvideos: Beim ersten Öffnen schreibt die KI englische Suchbegriffe,
// danach kommen sie gespeichert direkt mit der Seite.
async function loadVideoLinks(box) {
  const chips = box.querySelector("[data-video-chips]");
  const note = (text) => {
    const span = document.createElement("span");
    span.className = "video-note";
    span.textContent = text;
    return span;
  };
  try {
    const response = await fetch(box.dataset.videoUrl, {
      method: "POST",
      headers: jsonHeaders()
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) {
      const error = new Error(data.error || "Keine Suchbegriffe erhalten.");
      error.channelUrl = data.channel_url;
      throw error;
    }
    chips.replaceChildren(
      ...data.links.map((link) => {
        const anchor = document.createElement("a");
        anchor.className = "video-chip";
        anchor.href = link.url;
        anchor.target = "_blank";
        anchor.rel = "noopener";
        anchor.textContent = `${link.query} ↗`;
        return anchor;
      })
    );
  } catch (error) {
    chips.replaceChildren(note(`${error.message} `));
    if (error.channelUrl) {
      const anchor = document.createElement("a");
      anchor.className = "video-chip";
      anchor.href = error.channelUrl;
      anchor.target = "_blank";
      anchor.rel = "noopener";
      anchor.textContent = "Kanal öffnen ↗";
      chips.append(anchor);
    }
  }
}

document.addEventListener("DOMContentLoaded", () => {
  renderMath();

  const videoBox = document.querySelector("[data-video-url]");
  if (videoBox?.querySelector("[data-video-pending]")) {
    loadVideoLinks(videoBox);
  }

  // Dateiname neben dem Upload-Feld anzeigen.
  document.querySelectorAll(".file-field input[type='file']").forEach((input) => {
    input.addEventListener("change", () => {
      const label = input.closest(".file-field")?.querySelector(".file-label");
      if (label && input.files.length > 0) {
        label.textContent = input.files[0].name;
      }
    });
  });

  // PDFs wählen lädt sie direkt hoch – auch mehrere, ohne die Seite zu verlassen.
  document.querySelectorAll("input[data-autosubmit]").forEach((input) => {
    input.addEventListener("change", () => {
      const files = [...input.files];
      input.value = "";
      if (files.length) enqueueUploads(input.form, files);
    });
  });

  // Dokumentseite: immer nur einen Bereich zeigen.
  const tabs = document.querySelector(".tabs");
  if (tabs) {
    const links = [...tabs.querySelectorAll("a.tab")];
    const ids = links.map((link) => link.hash.slice(1));
    document.body.classList.add("has-tabs");
    const show = (id) => {
      if (!ids.includes(id)) id = ids[0];
      ids.forEach((other) =>
        document.getElementById(other)?.toggleAttribute("data-active", other === id)
      );
      links.forEach((link) =>
        link.setAttribute("aria-current", link.hash.slice(1) === id ? "page" : "false")
      );
    };
    links.forEach((link) =>
      link.addEventListener("click", (event) => {
        event.preventDefault();
        history.replaceState(null, "", link.hash);
        show(link.hash.slice(1));
      })
    );
    document.querySelectorAll(".is-current [data-tab-link]").forEach((link) =>
      link.addEventListener("click", (event) => {
        event.preventDefault();
        history.replaceState(null, "", `#${link.dataset.tabLink}`);
        show(link.dataset.tabLink);
      })
    );
    show(location.hash.slice(1));
  }

  // Thema wechseln: Auswahl speichert sofort.
  document.querySelectorAll("select[data-autosubmit-select]").forEach((select) => {
    select.addEventListener("change", () => select.form.submit());
  });

  // Fachseite: PDF direkt auf ein Thema ziehen.
  document.querySelectorAll("[data-drop-topic]").forEach((topic) => {
    const input = topic.querySelector("input[data-autosubmit]");
    if (!input) return;
    ["dragenter", "dragover"].forEach((type) =>
      topic.addEventListener(type, (event) => {
        event.preventDefault();
        topic.classList.add("is-over");
      })
    );
    topic.addEventListener("dragleave", (event) => {
      if (!topic.contains(event.relatedTarget)) topic.classList.remove("is-over");
    });
    topic.addEventListener("drop", (event) => {
      event.preventDefault();
      topic.classList.remove("is-over");
      const files = [...(event.dataTransfer?.files || [])];
      if (files.length) enqueueUploads(input.form, files);
    });
  });

  // Upload-Button während des Hochladens sperren.
  document.querySelectorAll(".upload-form").forEach((form) => {
    form.addEventListener("submit", () => {
      const button = form.querySelector("button[type='submit']");
      if (button) {
        button.disabled = true;
        button.classList.add("is-busy");
        button.textContent = "Wird hochgeladen …";
      }
    });
  });

  // Erklärung erstellen bzw. neu erstellen.
  document.querySelectorAll(".js-explain").forEach((button) => {
    button.addEventListener("click", async () => {
      if (button.dataset.confirm) {
        const confirmed = await askConfirm({
          message: button.dataset.confirm,
          confirmLabel: "Fortfahren"
        });
        if (!confirmed) {
          return;
        }
      }

      const status = document.querySelector("[data-explain-status]");
      const originalText = button.textContent.trim();

      button.disabled = true;
      button.classList.add("is-busy");
      button.textContent = button.dataset.busy || "Bitte warten …";

      if (status) {
        status.textContent =
          "Die KI arbeitet. Bei großen Dokumenten kann das einige Minuten dauern.";
        status.classList.remove("is-error");
      }
      const stopProgress = startProgress(
        button,
        document.querySelector("[data-explain-progress]"),
        "Erklärung"
      );

      let resumable = false;
      try {
        const response = await fetch(button.dataset.url, {
          method: "POST",
          headers: jsonHeaders()
        });
        const data = await response.json().catch(() => ({}));
        resumable = Boolean(data.resumable);

        if (!response.ok || !data.ok) {
          throw new Error(
            data.error || "Die Erklärung konnte nicht erstellt werden."
          );
        }

        window.location.hash = "erklaerung";
        window.location.reload();
      } catch (error) {
        if (status) {
          status.textContent = resumable
            ? `${error.message} Die fertigen Abschnitte wurden gespeichert; mit „Fortsetzen“ geht es weiter.`
            : error.message;
          status.classList.add("is-error");
        }
        button.disabled = false;
        button.classList.remove("is-busy");
        button.textContent = resumable ? "Fortsetzen" : originalText;
      } finally {
        stopProgress();
      }
    });
  });

  // Originalaufgaben erkennen.
  document.querySelectorAll(".js-exercises").forEach((button) => {
    button.addEventListener("click", async () => {
      if (button.dataset.confirm) {
        const confirmed = await askConfirm({
          message: button.dataset.confirm,
          confirmLabel: "Fortfahren"
        });
        if (!confirmed) {
          return;
        }
      }

      const status = document.querySelector("[data-exercises-status]");
      const originalText = button.textContent.trim();

      button.disabled = true;
      button.classList.add("is-busy");
      button.textContent = button.dataset.busy || "Bitte warten …";
      if (status) {
        status.textContent =
          "Die Originalaufgaben werden erkannt. Das kann einige Minuten dauern.";
        status.classList.remove("is-error");
      }

      try {
        const response = await fetch(button.dataset.url, {
          method: "POST",
          headers: jsonHeaders()
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok || !data.ok) {
          throw new Error(
            data.error || "Die Originalaufgaben konnten nicht erkannt werden."
          );
        }
        window.location.hash = "originalaufgaben";
        window.location.reload();
      } catch (error) {
        if (status) {
          status.textContent = error.message;
          status.classList.add("is-error");
        }
        button.disabled = false;
        button.classList.remove("is-busy");
        button.textContent = originalText;
      }
    });
  });

  // Löschen und andere Aktionen erst nach Bestätigung im Dialog ausführen.
  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const confirmed = await askConfirm({
        title: form.dataset.confirmTitle || "Bitte bestätigen",
        message: form.dataset.confirm,
        confirmLabel: form.dataset.confirmLabel || "Bestätigen",
        danger: form.dataset.confirmDanger === "true"
      });
      if (confirmed) {
        form.submit();
      }
    });
  });

  // Test erstellen.
  const testForm = document.querySelector("[data-test-form]");
  if (testForm) {
    testForm.addEventListener("submit", async (event) => {
      event.preventDefault();

      const input = testForm.querySelector("[name='count']");
      const button = testForm.querySelector("button[type='submit']");
      const status = document.querySelector("[data-test-status]");
      const count = Number(input.value);
      const minimum = Number(input.min || input.dataset.min || 1);
      const maximum = Number(input.max || input.dataset.max || count);

      if (!Number.isInteger(count) || count < minimum || count > maximum) {
        if (status) {
          status.textContent = `Bitte eine ganze Zahl zwischen ${minimum} und ${maximum} eingeben.`;
          status.classList.add("is-error");
        }
        input.focus();
        return;
      }

      const originalText = button.textContent.trim();
      button.disabled = true;
      button.classList.add("is-busy");
      button.textContent = "Wird erstellt …";
      input.disabled = true;

      if (status) {
        status.textContent =
          "Der Test wird erstellt. Bei großen Dokumenten kann das einige Minuten dauern.";
        status.classList.remove("is-error");
      }
      const stopProgress = startProgress(
        testForm,
        document.querySelector("[data-test-progress]"),
        "Test"
      );

      let resumable = false;
      try {
        const response = await fetch(testForm.dataset.url, {
          method: "POST",
          headers: jsonHeaders({
            "Content-Type": "application/json"
          }),
          body: JSON.stringify({ count })
        });
        const data = await response.json().catch(() => ({}));
        resumable = Boolean(data.resumable);

        if (!response.ok || !data.ok) {
          throw new Error(data.error || "Der Test konnte nicht erstellt werden.");
        }

        window.location.hash = "tests";
        window.location.reload();
      } catch (error) {
        if (status) {
          status.textContent = resumable
            ? `${error.message} Die fertigen Fragen wurden gespeichert; mit „Fortsetzen“ geht es weiter.`
            : error.message;
          status.classList.add("is-error");
        }
        button.disabled = false;
        button.classList.remove("is-busy");
        button.textContent = resumable ? "Fortsetzen" : originalText;
        input.disabled = false;
      } finally {
        stopProgress();
      }
    });
  }

  // Unterbrochenen Test mit den gespeicherten Fragen fortsetzen.
  document.querySelectorAll(".js-resume-test").forEach((button) => {
    button.addEventListener("click", async () => {
      const status = document.querySelector("[data-test-status]");
      const count = Number(button.dataset.count);
      const originalText = button.textContent.trim();
      button.disabled = true;
      button.classList.add("is-busy");
      button.textContent = "Wird fortgesetzt …";

      if (status) {
        status.textContent = "Der Test wird fortgesetzt …";
        status.classList.remove("is-error");
      }
      const stopProgress = startProgress(
        button,
        document.querySelector("[data-test-progress]"),
        "Test"
      );

      let resumable = false;
      try {
        const response = await fetch(button.dataset.url, {
          method: "POST",
          headers: jsonHeaders({
            "Content-Type": "application/json"
          }),
          body: JSON.stringify({ count })
        });
        const data = await response.json().catch(() => ({}));
        resumable = Boolean(data.resumable);

        if (!response.ok || !data.ok) {
          throw new Error(data.error || "Der Test konnte nicht erstellt werden.");
        }

        window.location.hash = "tests";
        window.location.reload();
      } catch (error) {
        if (status) {
          status.textContent = error.message;
          status.classList.add("is-error");
        }
        button.disabled = false;
        button.classList.remove("is-busy");
        button.textContent = resumable ? "Fortsetzen" : originalText;
      } finally {
        stopProgress();
      }
    });
  });
});

// Klick auf den Hintergrund schließt den Bestätigungsdialog.
document.addEventListener("click", (event) => {
  const dialog = document.getElementById("confirm-dialog");
  if (dialog && event.target === dialog) {
    dialog.close("cancel");
  }
});

// Lösung ein- und ausblenden.
document.addEventListener("click", (event) => {
  const button = event.target.closest(".answer-toggle");
  if (!button) return;

  const question = button.closest(".question");
  const answer = question?.querySelector(".answer-box");
  if (!answer) return;

  const isOpen = !answer.hasAttribute("hidden");
  if (isOpen) {
    answer.setAttribute("hidden", "");
    question.classList.remove("answered");
    button.textContent = "Antwort anzeigen";
    button.setAttribute("aria-expanded", "false");
  } else {
    answer.removeAttribute("hidden");
    question.classList.add("answered");
    button.textContent = "Antwort verbergen";
    button.setAttribute("aria-expanded", "true");
  }
});

// Nach dem Upload startet die Erklärung automatisch.
document.addEventListener("DOMContentLoaded", () => {
  const url = new URL(window.location.href);
  if (url.searchParams.has("auto")) {
    url.searchParams.delete("auto");
    history.replaceState(null, "", url.pathname + url.search + url.hash);
  }
  const button = document.querySelector(".js-explain[data-autostart]");
  if (button) {
    setTimeout(() => button.click(), 300);
  }
});

// Auf kleinen Bildschirmen ist die Themen-Leiste zuerst zugeklappt.
document.addEventListener("DOMContentLoaded", () => {
  const toggle = document.querySelector(".sidebar-toggle");
  if (toggle && window.matchMedia("(max-width: 1000px)").matches) {
    toggle.open = false;
  }
});
