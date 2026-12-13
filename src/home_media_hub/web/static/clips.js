// Dialog boxes on the Clips page: "Import new clips" and the repo "Change".
//
// Beginner notes
// --------------
// * <dialog> is the browser's own pop-up window; showModal() opens it and
//   greys out the page behind it. Esc closes it.
// * fetch() sends a request to our own server without leaving the page.
//   The server answers with JSON such as {"found": 12, "new": 3}.
// * While an import runs, the dialog asks the server for its progress
//   every half second ("polling") and moves the progress bar.
// * This file is loaded from our own server, which the page's security
//   policy allows; inline scripts in the HTML would be blocked.
"use strict";

(function () {
  const POLL_MS = 500;

  // Send JSON to the server and return [ok, data].
  async function postJson(url, body) {
    try {
      const response = await fetch(url, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(body),
      });
      return [response.ok, await response.json()];
    } catch (error) {
      return [false, {error: "The home media hub isn't answering. Is hmh web still running?"}];
    }
  }

  function plural(count, word) {
    return `${count.toLocaleString()} ${word}${count === 1 ? "" : "s"}`;
  }

  function show(element, visible) {
    element.hidden = !visible;
  }

  // Any button with data-open="<dialog id>" opens that dialog.
  document.querySelectorAll("[data-open]").forEach((button) => {
    button.addEventListener("click", () => {
      const dialog = document.getElementById(button.dataset.open);
      dialog.dispatchEvent(new Event("opening"));
      dialog.showModal();
    });
  });
  document.querySelectorAll("dialog [data-close]").forEach((button) => {
    button.addEventListener("click", () => button.closest("dialog").close());
  });

  // --- Browse buttons -------------------------------------------------------
  // data-browse="<input id>": ask the hub to open the Windows folder window
  // (it runs on this PC), then put the chosen folder in that input. The
  // request waits until the window is closed.
  document.querySelectorAll("[data-browse]").forEach((button) => {
    button.addEventListener("click", async () => {
      const input = document.getElementById(button.dataset.browse);
      const note = button.closest("dialog")
        .querySelector(`[data-role="${button.dataset.message}"]`);
      button.disabled = true;
      note.classList.remove("error");
      note.textContent = "A folder window has opened. If you can't see it, " +
                         "look behind this browser window.";
      const [ok, data] = await postJson(button.dataset.browseUrl,
                                        {initial: input.value, purpose: button.dataset.purpose});
      button.disabled = false;
      note.textContent = "";
      if (!ok) {
        note.textContent = data.error;
        note.classList.add("error");
        return;
      }
      if (data.folder) {
        input.value = data.folder;
        // Tell the dialog the folder changed (clears an old scan result).
        input.dispatchEvent(new Event("input"));
      }
      input.focus();
    });
  });

  // --- Import dialog --------------------------------------------------------
  const importDialog = document.getElementById("import-dialog");
  if (importDialog) {
    const q = (selector) => importDialog.querySelector(selector);
    const folder = q("#import-folder");
    const scanButton = q('[data-action="scan"]');
    const startButton = q('[data-action="start"]');
    const finishButton = q('[data-action="finish"]');
    const scanMessage = q('[data-role="scan-message"]');
    const progressText = q('[data-role="progress-text"]');
    const progressBar = q('[data-role="progress-bar"]');
    const progressCurrent = q('[data-role="progress-current"]');
    const progressNote = q('[data-role="progress-note"]');
    const failures = q('[data-role="failures"]');
    let pollTimer = null;
    let finished = false;

    function showStep(name) {
      importDialog.querySelectorAll("[data-step]").forEach((step) => {
        show(step, step.dataset.step === name);
      });
    }

    function message(text, isError) {
      scanMessage.textContent = text;
      scanMessage.classList.toggle("error", Boolean(isError));
    }

    // Typing a different folder means the old scan result no longer applies.
    folder.addEventListener("input", () => {
      show(startButton, false);
      message("");
    });
    folder.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        scanButton.click();
      }
    });

    scanButton.addEventListener("click", async () => {
      show(startButton, false);
      scanButton.disabled = true;
      message("Scanning the folder…");
      const [ok, data] = await postJson(importDialog.dataset.scanUrl, {folder: folder.value});
      scanButton.disabled = false;
      if (!ok) {
        message(data.error, true);
        return;
      }
      folder.value = data.folder;
      if (data.found === 0) {
        message("No videos found in this folder or its sub-folders.", true);
      } else if (data.new === 0) {
        message(`Found ${plural(data.found, "video")}. All of them are already in the repo.`);
      } else {
        message(`Found ${plural(data.found, "video")}: ${data.new.toLocaleString()} new, ` +
                `${data.already.toLocaleString()} already in the repo.`);
        startButton.textContent = `Import ${plural(data.new, "clip")}`;
        show(startButton, true);
        startButton.focus();
      }
    });

    startButton.addEventListener("click", async () => {
      startButton.disabled = true;
      const [ok, data] = await postJson(importDialog.dataset.startUrl, {folder: folder.value});
      startButton.disabled = false;
      if (!ok) {
        message(data.error, true);
        return;
      }
      showProgress(data);
      poll();
    });

    function showProgress(status) {
      showStep("progress");
      const total = status.total || 0;
      const done = status.done || 0;
      progressBar.max = Math.max(total, 1);
      progressBar.value = status.state === "done" ? progressBar.max : done;
      failures.replaceChildren();

      if (status.state === "running") {
        progressText.textContent = `Copying ${done.toLocaleString()} of ` +
                                   `${plural(total, "clip")}…`;
        progressCurrent.textContent = status.current || "";
        show(finishButton, false);
        show(progressNote, true);
        return;
      }
      // Finished.
      finished = true;
      progressCurrent.textContent = "";
      show(progressNote, false);
      show(finishButton, true);
      finishButton.focus();
      if (status.error) {
        progressText.textContent = `Import stopped: ${status.error}`;
        progressText.classList.add("error");
        return;
      }
      progressText.classList.toggle("error", status.failed_count > 0);
      let text = `Done. Copied ${plural(status.copied, "new clip")} to the repo.`;
      if (status.failed_count > 0) {
        text += ` ${plural(status.failed_count, "clip")} could not be copied:`;
      }
      progressText.textContent = text;
      for (const failure of status.failed) {
        const item = document.createElement("li");
        item.textContent = `${failure.name}: ${failure.error}`;
        failures.append(item);
      }
      if (status.failed_count > status.failed.length) {
        const item = document.createElement("li");
        item.textContent = `…and ${status.failed_count - status.failed.length} more.`;
        failures.append(item);
      }
    }

    async function poll() {
      clearTimeout(pollTimer);
      try {
        const response = await fetch(importDialog.dataset.statusUrl);
        const status = await response.json();
        showProgress(status);
        if (status.state === "running") {
          pollTimer = setTimeout(poll, POLL_MS);
        }
      } catch (error) {
        progressText.textContent = "Lost contact with the home media hub. Retrying…";
        pollTimer = setTimeout(poll, POLL_MS * 4);
      }
    }

    // When the dialog opens: if an import is already running (started
    // earlier, or in another tab), show its progress; otherwise start fresh.
    importDialog.addEventListener("opening", async () => {
      finished = false;
      progressText.classList.remove("error");
      const response = await fetch(importDialog.dataset.statusUrl);
      const status = await response.json();
      if (status.state === "running") {
        showProgress(status);
        poll();
      } else {
        showStep("choose");
        show(startButton, false);
        message("");
        folder.focus();
        folder.select();
      }
    });

    importDialog.addEventListener("close", () => clearTimeout(pollTimer));
    // After an import, reload so the clip counts and search results update.
    finishButton.addEventListener("click", () => window.location.reload());
    importDialog.addEventListener("close", () => {
      if (finished) {
        window.location.reload();
      }
    });
  }

  // --- Repo dialog ----------------------------------------------------------
  const repoDialog = document.getElementById("repo-dialog");
  if (repoDialog) {
    const input = repoDialog.querySelector("#repo-folder");
    const saveButton = repoDialog.querySelector('[data-action="save-repo"]');
    const repoMessage = repoDialog.querySelector('[data-role="repo-message"]');

    repoDialog.addEventListener("opening", () => {
      repoMessage.textContent = "";
      input.focus();
      input.select();
    });
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        saveButton.click();
      }
    });
    saveButton.addEventListener("click", async () => {
      saveButton.disabled = true;
      repoMessage.classList.remove("error");
      repoMessage.textContent = "Saving…";
      const [ok, data] = await postJson(repoDialog.dataset.saveUrl, {folder: input.value});
      saveButton.disabled = false;
      if (!ok) {
        repoMessage.textContent = data.error;
        repoMessage.classList.add("error");
        return;
      }
      // Reload without any search or playing clip: they belonged to the old repo.
      window.location.href = window.location.pathname;
    });
  }
})();
