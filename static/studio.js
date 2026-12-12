"use strict";

const form = document.querySelector("#editor-form");
const importForm = document.querySelector("#import-form");
const importPanel = document.querySelector("#import-panel");
const renderButton = document.querySelector("#render");
const renderLabel = document.querySelector("#render-label");
const renderSingle = document.querySelector("#render-single");
const download = document.querySelector("#download");
const exampleTemplate = document.querySelector("#example-template");
const examples = document.querySelector("#examples");
const slideButtons = [...document.querySelectorAll("[data-slide]")];
const imported = document.querySelector("#imported");
const batchPanel = document.querySelector("#batch-panel");
const retryBatch = document.querySelector("#retry-batch");
const offlineBatch = document.querySelector("#offline-batch");
const batchProgress = document.querySelector("#batch-progress");
const batchFailures = document.querySelector("#batch-failures");
const batchDownload = document.querySelector("#batch-download");
const batchStorage = "arshams-active-batch";
const importStorage = "arshams-imported-vocabulary";
const themeStorage = "arshams-video-theme";
const youtubePrivacy = document.querySelector("#youtube-privacy");
const youtubeAuto = document.querySelector("#youtube-auto");
const youtubeConnect = document.querySelector("#youtube-connect");
const youtubeDisconnect = document.querySelector("#youtube-disconnect");
const uploadButtons = Object.fromEntries(["start", "pause", "resume"].map((action) =>
  [action, document.querySelector(`#youtube-${action}`)]));
const defaultTagline = "German vocabulary • A1";
const sample = {
  article: "der",
  word: "Morgen",
  translation: "morning",
  tagline: defaultTagline,
  examples: [
    { german: "Am Morgen trinke ich Kaffee.", translation: "I drink coffee in the morning." },
    { german: "Der Morgen ist ruhig.", translation: "The morning is quiet." },
    { german: "Jeden Morgen gehe ich spazieren.", translation: "I go for a walk every morning." },
  ],
};

let selectedSlide = 0;
let importedEntries = [];
let downloadUrl;
let batchId = localStorage.getItem(batchStorage);
let batchActive = Boolean(batchId);
let batchTimer;
let displayedBatch;
let youtubeConnected = false;

for (let index = 0; index < 3; index += 1) {
  const part = exampleTemplate.content.cloneNode(true);
  part.querySelector("legend").textContent = `Example ${index + 1}`;
  examples.append(part);
}

function currentEntry() {
  const fields = new FormData(form);
  const voice = fields.get("voice_id");
  return {
    article: fields.get("article"),
    word: fields.get("word").trim(),
    translation: fields.get("translation").trim(),
    tagline: fields.get("tagline").trim(),
    voice: voice !== "silent",
    voice_id: voice === "silent" ? "offline" : voice,
    theme: fields.get("theme"),
    examples: fields.getAll("german").map((german, index) => ({
      german: german.trim(),
      translation: fields.getAll("example-translation")[index].trim(),
    })),
  };
}

function loadEntry(entry) {
  form.elements.article.value = entry.article;
  for (const name of ["word", "translation", "tagline"]) {
    form.elements[name].value = entry[name];
  }
  for (const [index, example] of entry.examples.entries()) {
    form.elements.german[index].value = example.german;
    form.elements["example-translation"][index].value = example.translation;
  }
  showSlide(0);
}

function showImportedEntries(entries) {
  importedEntries = entries;
  imported.replaceChildren(...entries.map((entry, index) =>
    new Option(`${entry.number}. ${[entry.article, entry.word].filter(Boolean).join(" ")}`, index)));
  document.querySelector("#imported-picker").hidden = false;
  batchPanel.hidden = false;
  document.querySelector("#batch-help").hidden = false;
  renderButton.disabled = batchActive;
  renderLabel.textContent = `Generate all ${entries.length} videos`;
  loadEntry(entries[0]);
  download.hidden = true;
  setStatus("#render-status", "");
}

function loadSavedImport() {
  try {
    const entries = JSON.parse(localStorage.getItem(importStorage));
    if (Array.isArray(entries) && entries.length) return entries;
  } catch {
    // The import button remains usable if browser storage is unavailable or invalid.
  }
  return [];
}

function updatePreview() {
  const entry = currentEntry();
  const example = entry.examples[selectedSlide - 1];
  const article = document.querySelector("#poster-article");
  const word = document.querySelector("#poster-word");
  const translation = document.querySelector("#poster-translation");
  const poster = document.querySelector("#poster");
  poster.dataset.article = entry.article;
  poster.dataset.theme = entry.theme;
  poster.dataset.voice = entry.voice_id;
  document.querySelector("#poster-content").dataset.example = Boolean(example);
  document.querySelector("#poster-tagline").textContent = entry.tagline;
  article.textContent = example ? [entry.article, entry.word].filter(Boolean).join(" ") : entry.article;
  article.hidden = !article.textContent;
  word.textContent = example ? example.german || "Your example" : entry.word || "Your word";
  word.dataset.long = word.textContent.length > 10;
  word.dataset.extraLong = word.textContent.length > (example ? 85 : 24);
  translation.textContent = example ? example.translation : entry.translation;
  translation.hidden = !translation.textContent;
  translation.dataset.long = translation.textContent.length > 50;
}

function showSlide(index) {
  selectedSlide = index;
  slideButtons.forEach((button, position) => button.setAttribute("aria-pressed", position === index));
  updatePreview();
}

function setStatus(id, message, error = false) {
  const status = document.querySelector(id);
  status.textContent = message;
  status.hidden = !message;
  status.dataset.error = error;
}

async function checked(response) {
  if (response.ok) return response;
  const body = await response.json().catch(() => ({}));
  const detail = body.detail;
  const validation = Array.isArray(detail) ? detail[0] : null;
  const message = validation ? `${validation.loc.slice(1).join(".")} · ${validation.msg}` : detail;
  throw new Error(message || `Request failed (${response.status}).`);
}

function showYouTubeBatch(batch) {
  const upload = batch?.youtube;
  document.querySelector("#youtube-auto-label").hidden = !youtubeConnected || !importedEntries.length;
  document.querySelector("#youtube-settings").hidden = !youtubeConnected || !(importedEntries.length || batch?.download_ready);
  uploadButtons.start.hidden = !youtubeConnected || !batch?.download_ready || Boolean(upload);
  uploadButtons.pause.hidden = !upload?.can_pause;
  uploadButtons.resume.hidden = !upload?.can_resume;
  document.querySelector("#youtube-studio").hidden = !upload?.uploaded;
  const message = upload
    ? `${upload.uploaded} of ${batch.status === "complete" ? batch.done : batch.total} uploaded to ${upload.channel} as ${upload.privacy}. ${upload.message || {
      complete: "Uploads complete.", disconnected: "Reconnect the same channel.", paused: "Uploads paused.",
      uploading: "Uploading videos…", waiting: "Waiting to retry.", "waiting for videos": "Waiting for videos to render.",
    }[upload.status]}`
    : "";
  setStatus("#youtube-upload-status", message, upload?.status === "disconnected");
}

function uploadSettings() {
  return {
    privacy: youtubePrivacy.value,
    title: document.querySelector("#youtube-title").value.trim(),
    description: document.querySelector("#youtube-description").value.trim(),
  };
}

async function youtubeRequest(path, body = {}) {
  const response = await checked(await fetch(path, {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  }));
  return response.json();
}

function showYouTubeConnection(status) {
  youtubeConnected = Boolean(status.channel);
  youtubeConnect.textContent = youtubeConnected ? "Reconnect YouTube" : "Connect YouTube";
  youtubeDisconnect.hidden = !youtubeConnected;
  document.querySelector("#youtube-setup").hidden = status.configured;
  const oauth = new URLSearchParams(location.search).get("youtube");
  if (oauth) history.replaceState(null, "", "/");
  const message = oauth === "invalid_client"
    ? "Google rejected your OAuth client. Copy the Client ID and secret from the same Web application into youtube.env, then restart Docker."
    : oauth === "error" ? "Connection failed. Check your Google OAuth settings and try again." : (
    status.channel ? `Connected to ${status.channel}.` : status.configured
      ? "Connect your channel to upload batches."
      : status.setup_error || "Set up a Google OAuth client to connect your channel."
  );
  setStatus("#youtube-status", message, oauth === "error" || oauth === "invalid_client");
  showYouTubeBatch(displayedBatch);
}

youtubeConnect.addEventListener("click", async () => {
  youtubeConnect.disabled = true;
  try {
    const data = await youtubeRequest("/api/youtube/connect");
    location.assign(data.url);
  } catch (error) {
    setStatus("#youtube-status", error.message, true);
  } finally {
    youtubeConnect.disabled = false;
  }
});

youtubeDisconnect.addEventListener("click", async () => {
  try {
    showYouTubeConnection(await youtubeRequest("/api/youtube/disconnect"));
    if (batchId) pollBatch();
  } catch (error) {
    setStatus("#youtube-status", error.message, true);
  }
});

for (const [action, button] of Object.entries(uploadButtons)) {
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      await youtubeRequest(`/api/batches/${batchId}/youtube/${action}`, action === "start" ? uploadSettings() : {});
      await pollBatch();
    } catch (error) {
      setStatus("#youtube-upload-status", error.message, true);
    } finally {
      button.disabled = false;
    }
  });
}

function showBatch(batch) {
  clearTimeout(batchTimer);
  batchId = batch.id;
  displayedBatch = batch;
  batchActive = ["queued", "rendering", "packaging"].includes(batch.status);
  localStorage.setItem(batchStorage, batchId);
  batchPanel.hidden = false;
  if (importedEntries.length) renderButton.disabled = batchActive;
  retryBatch.disabled = false;
  retryBatch.hidden = !batch.can_retry;
  retryBatch.textContent = batch.status === "paused" ? "Resume batch" : "Retry failed videos";
  offlineBatch.disabled = false;
  offlineBatch.hidden = !batch.can_use_offline;
  batchProgress.hidden = false;
  batchProgress.max = batch.total;
  batchProgress.value = batch.done + batch.failures.length;
  batchFailures.hidden = !batch.failures.length;
  if (batch.failures.length) {
    const names = batch.failures.slice(0, 6).map(({position, word}) => `#${position} ${word}`);
    const more = batch.failures.length - names.length;
    batchFailures.textContent = `${batch.failures.length} failed: ${names.join(", ")}${more ? ` and ${more} more` : ""}`;
  }
  batchDownload.hidden = !batch.download_ready;
  batchDownload.href = `/api/batches/${batchId}/download`;
  const rendering = batch.active_count > 1 ? `Rendering ${batch.active_count} videos in parallel…` : (
    batch.current ? `Rendering ${batch.current}…` : "Rendering…"
  );
  const detail = batch.message || ({
    queued: "Waiting to render…", rendering, packaging: "Packaging the ZIP…",
    complete: "Batch finished.", paused: "Batch paused.",
  }[batch.status]);
  setStatus("#batch-status", `${batch.done} of ${batch.total} videos ready. ${detail}`, batch.status === "paused");
  showYouTubeBatch(batch);
  if (batchActive || batch.youtube?.status === "uploading") {
    batchTimer = setTimeout(pollBatch, 2000);
  } else if (batch.youtube?.status === "waiting") {
    batchTimer = setTimeout(pollBatch, 15000);
  }
}

async function pollBatch() {
  const id = batchId;
  if (!id) return;
  try {
    const response = await fetch(`/api/batches/${id}`, { cache: "no-store" });
    if (batchId !== id) return;
    if (response.status === 404) {
      localStorage.removeItem(batchStorage);
      batchId = null;
      batchActive = false;
      if (importedEntries.length) renderButton.disabled = false;
      setStatus("#batch-status", "The previous batch is unavailable.", true);
      return;
    }
    await checked(response);
    showBatch(await response.json());
  } catch {
    if (batchId !== id) return;
    setStatus("#batch-status", "Reconnecting to the batch…", true);
    batchTimer = setTimeout(pollBatch, 4000);
  }
}

async function generateBatch() {
  if (!importedEntries.length) {
    importPanel.open = true;
    importForm.elements.words.focus();
    return;
  }
  if (batchActive) return;
  const {voice, voice_id, tagline, theme} = currentEntry();
  renderButton.disabled = true;
  retryBatch.disabled = true;
  offlineBatch.disabled = true;
  download.hidden = true;
  setStatus("#render-status", "");
  setStatus("#batch-status", "Starting batch…");
  try {
    const entries = importedEntries.map((entry) => ({...entry, voice, voice_id, tagline, theme}));
    const upload_to_youtube = youtubeConnected && youtubeAuto.checked;
    const response = await checked(await fetch("/api/batches", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        entries, upload_to_youtube,
        ...(upload_to_youtube ? {youtube_settings: uploadSettings()} : {}),
      }),
    }));
    youtubeAuto.checked = false;
    showBatch(await response.json());
  } catch (error) {
    renderButton.disabled = false;
    retryBatch.disabled = false;
    offlineBatch.disabled = false;
    setStatus("#batch-status", error.message, true);
  }
}

async function resumeBatch(offline) {
  retryBatch.disabled = true;
  offlineBatch.disabled = true;
  if (importedEntries.length) renderButton.disabled = true;
  try {
    const response = await checked(await fetch(`/api/batches/${batchId}/retry`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({offline}),
    }));
    showBatch(await response.json());
  } catch (error) {
    retryBatch.disabled = false;
    offlineBatch.disabled = false;
    if (importedEntries.length) renderButton.disabled = batchActive;
    setStatus("#batch-status", error.message, true);
  }
}

retryBatch.addEventListener("click", () => resumeBatch(false));
offlineBatch.addEventListener("click", () => resumeBatch(true));

slideButtons.forEach((button) => button.addEventListener("click", () => showSlide(Number(button.dataset.slide))));
form.addEventListener("input", updatePreview);
form.elements.theme.addEventListener("change", () => localStorage.setItem(themeStorage, form.elements.theme.value));

document.querySelector("#sample").addEventListener("click", () => {
  imported.selectedIndex = -1;
  loadEntry(sample);
});

imported.addEventListener("change", () => loadEntry(importedEntries[Number(imported.value)]));

importForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = importForm.querySelector("button");
  button.disabled = true;
  setStatus("#import-status", "Reading sentence packs…");
  try {
    const response = await checked(await fetch("/api/import", { method: "POST", body: new FormData(importForm) }));
    const {entries} = await response.json();
    showImportedEntries(entries);
    showYouTubeBatch(displayedBatch);
    let message = `Imported ${entries.length} ${entries.length === 1 ? "word" : "words"}.`;
    try {
      localStorage.setItem(importStorage, JSON.stringify(entries));
    } catch {
      message += " Keep this tab open to retain this import.";
    }
    setStatus("#import-status", message);
    if (!batchActive) renderButton.focus();
  } catch (error) {
    setStatus("#import-status", error.message, true);
  } finally {
    button.disabled = false;
  }
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (event.submitter !== renderSingle) {
    await generateBatch();
    return;
  }
  const entry = currentEntry();
  if (!form.reportValidity() || !entry.word || entry.examples.some((example) => !example.german)) {
    setStatus("#render-status", "Enter a German word and all three German examples.", true);
    return;
  }
  renderSingle.disabled = true;
  download.hidden = true;
  if (downloadUrl) URL.revokeObjectURL(downloadUrl);
  setStatus("#render-status", "Rendering the video and thumbnail…");
  try {
    const response = await checked(await fetch("/api/render", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(entry),
    }));
    downloadUrl = URL.createObjectURL(await response.blob());
    const filename = entry.word.replace(/[^\p{L}\p{N}-]+/gu, "-") || "vocabulary";
    download.href = downloadUrl;
    download.download = `${filename}.zip`;
    download.hidden = false;
    setStatus("#render-status", "One video is ready.");
  } catch (error) {
    setStatus("#render-status", error.message, true);
  } finally {
    renderSingle.disabled = false;
  }
});

const savedTheme = localStorage.getItem(themeStorage);
if (["notebook", "editorial"].includes(savedTheme)) form.elements.theme.value = savedTheme;
const savedEntries = loadSavedImport();
if (savedEntries.length) {
  showImportedEntries(savedEntries);
} else {
  loadEntry(sample);
}
if (batchId) {
  batchPanel.hidden = false;
  setStatus("#batch-status", "Checking the previous batch…");
  pollBatch();
}
fetch("/api/youtube", {cache: "no-store"})
  .then(checked).then((response) => response.json()).then(showYouTubeConnection)
  .catch(() => setStatus("#youtube-status", "Could not check the YouTube connection.", true));
