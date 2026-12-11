"use strict";

const form = document.querySelector("#editor-form");
const importForm = document.querySelector("#import-form");
const renderButton = document.querySelector("#render");
const download = document.querySelector("#download");
const exampleTemplate = document.querySelector("#example-template");
const examples = document.querySelector("#examples");
const slideButtons = [...document.querySelectorAll("[data-slide]")];
const imported = document.querySelector("#imported");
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

function updatePreview() {
  const entry = currentEntry();
  const example = entry.examples[selectedSlide - 1];
  const article = document.querySelector("#poster-article");
  const word = document.querySelector("#poster-word");
  const translation = document.querySelector("#poster-translation");
  document.querySelector("#poster").dataset.article = entry.article;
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

slideButtons.forEach((button) => button.addEventListener("click", () => showSlide(Number(button.dataset.slide))));
form.addEventListener("input", updatePreview);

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
    ({ entries: importedEntries } = await response.json());
    imported.replaceChildren(...importedEntries.map((entry, index) =>
      new Option(`${entry.number}. ${[entry.article, entry.word].filter(Boolean).join(" ")}`, index)));
    document.querySelector("#imported-picker").hidden = false;
    loadEntry(importedEntries[0]);
    setStatus("#import-status", `Imported ${importedEntries.length} ${importedEntries.length === 1 ? "word" : "words"}.`);
  } catch (error) {
    setStatus("#import-status", error.message, true);
  } finally {
    button.disabled = false;
  }
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const entry = currentEntry();
  if (!entry.word || entry.examples.some((example) => !example.german)) {
    setStatus("#render-status", "Enter a German word and all three German examples.", true);
    return;
  }
  renderButton.disabled = true;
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
    setStatus("#render-status", "Your export is ready.");
  } catch (error) {
    setStatus("#render-status", error.message, true);
  } finally {
    renderButton.disabled = false;
  }
});

loadEntry(sample);
