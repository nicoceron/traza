// Files and quotes. Without this file a person uploads one file at a time and pastes the
// sentence they want to note.

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

/* Sending files, one after another ---------------------------------------- */

const uploader = (form) => $("input[type=file]", form);

// Forms marked "ya" send as soon as a file is chosen, so nobody leaves it behind.
function prepare(form) {
  const alone = form.dataset.archivos === "ya";
  uploader(form).multiple = !alone || Number(form.dataset.cupo) > 1;
  if (alone) $("[type=submit]", form).hidden = true;
}
$$("form[data-archivos]").forEach(prepare);

document.addEventListener("change", (event) => {
  const form = event.target.closest?.("form[data-archivos=ya]");
  if (form && event.target.type === "file" && event.target.files.length) form.requestSubmit();
});

// The button that leads to the form for files also opens the files of the person.
document.addEventListener("click", (event) => {
  if (event.target.closest?.('a[href="#subir"]')) $("#subir input[type=file]").click();
});

const size = (bytes) =>
  bytes < 1e6 ? `${Math.max(1, Math.round(bytes / 1000))} KB` : `${(bytes / 1e6).toLocaleString("es-CO", { maximumFractionDigits: 1 })} MB`;

function row(list, file) {
  const item = document.createElement("li");
  const name = Object.assign(document.createElement("h3"), { textContent: file.name });
  const state = Object.assign(document.createElement("p"), { textContent: `Subiendo ${size(file.size)}` });
  const body = document.createElement("div");
  body.append(name, state);
  item.append(body);
  list.append(item);
  return (text, failed) => {
    state.textContent = text;
    state.classList.toggle("error", failed);
  };
}

// Each file is a request of its own, so one that fails does not hold back the others.
async function send(form, file, key, kept) {
  const data = new FormData(form);
  data.delete(uploader(form).name);
  data.append(uploader(form).name, file);
  data.set("_key", key);
  data.set("van", kept + 1);
  try {
    const reply = await fetch(form.getAttribute("action"), {
      method: "POST",
      headers: { "x-traza": "form", accept: "application/json" },
      body: data,
    });
    if (reply.ok) return { target: reply.headers.get("x-location") };
    const { error } = await reply.json();
    return { problem: error.safe_message };
  } catch {
    return { problem: "Se cortó la conexión. Vuelve a subirlo." };
  }
}

document.addEventListener("submit", async (event) => {
  const form = event.target.closest("form[data-archivos]");
  if (!form) return;
  const input = uploader(form);
  const files = [...input.files];
  if (!files.length) return;
  event.preventDefault();
  const button = $("[type=submit]", form);
  if (button.getAttribute("aria-busy") === "true") return;
  button.setAttribute("aria-busy", "true");
  const list = $("[data-envios]", form);
  list.replaceChildren();
  list.hidden = false;
  list.setAttribute("aria-live", "polite");
  const most = Number(form.dataset.max);
  let kept = 0;
  let failed = 0;
  let last;
  for (const file of files) {
    const say = row(list, file);
    if (file.size > most) {
      say("Pesa más de 10 MB. Sube una versión más liviana.", true);
      failed += 1;
      continue;
    }
    const { target, problem } = await send(form, file, crypto.randomUUID(), kept);
    say(problem ?? "Guardado", Boolean(problem));
    problem ? (failed += 1) : ((last = target), (kept += 1));
  }
  button.removeAttribute("aria-busy");
  input.value = "";
  if (!failed) return leave(last);
  // The page stays, because it explains what failed. What was kept is one step away.
  if (last) {
    const item = document.createElement("li");
    item.append(Object.assign(document.createElement("a"), { href: last, textContent: "Ver los que sí se guardaron" }));
    list.append(item);
  }
  list.scrollIntoView({ block: "nearest" });
});

function leave(target) {
  const next = new URL(target ?? location.href, location.href);
  if (next.pathname !== location.pathname) return location.assign(next);
  if (next.hash) history.replaceState(null, "", next);
  location.reload();
}

// A file dropped anywhere on the page lands in the form for files.
const holds = (event) => [...(event.dataTransfer?.types ?? [])].includes("Files");
addEventListener("dragover", (event) => holds(event) && event.preventDefault());
addEventListener("drop", (event) => {
  if (!holds(event)) return;
  event.preventDefault();
  const near = event.target.closest?.("section")?.querySelector("form[data-archivos]");
  const form = near ?? $("form[data-archivos]:not([data-archivos=ya])");
  if (!form) return;
  uploader(form).files = event.dataTransfer.files;
  uploader(form).dispatchEvent(new Event("change", { bubbles: true }));
  form.scrollIntoView({ block: "center" });
});

/* Noting a sentence of the page ------------------------------------------- */

const LONGEST = 2000;
const text = $("[data-texto]");
const note = document.getElementById("anotar");
let bar;
let chosen;

// The selected words that belong to the page, and where they begin in it.
function selected() {
  const selection = getSelection();
  if (!text || !selection.rangeCount || selection.isCollapsed) return null;
  const range = selection.getRangeAt(0);
  if (!range.intersectsNode(text)) return null;
  const inside = range.cloneRange();
  const whole = document.createRange();
  whole.selectNodeContents(text);
  if (inside.compareBoundaryPoints(Range.START_TO_START, whole) < 0) inside.setStart(whole.startContainer, whole.startOffset);
  if (inside.compareBoundaryPoints(Range.END_TO_END, whole) > 0) inside.setEnd(whole.endContainer, whole.endOffset);
  const words = inside.toString();
  const quote = words.trim();
  if (!quote) return null;
  const before = document.createRange();
  before.setStart(whole.startContainer, whole.startOffset);
  before.setEnd(inside.startContainer, inside.startOffset);
  // The server counts characters, not the units that a script counts.
  const lead = words.slice(0, words.indexOf(quote));
  return { quote, start: [...before.toString(), ...lead].length };
}

function offer() {
  chosen = selected();
  if (!chosen) return bar?.remove();
  if (!bar) {
    bar = Object.assign(document.createElement("div"), { className: "flash" });
    const button = Object.assign(document.createElement("button"), { type: "button" });
    // Pressing the button must not lose the selection it is about.
    bar.addEventListener("pointerdown", (event) => event.preventDefault());
    button.addEventListener("click", fill);
    bar.append(document.createElement("span"), button);
  }
  const [words, button] = bar.children;
  const length = [...chosen.quote].length;
  const some = [...chosen.quote].slice(0, 60).join("").replace(/\s+/g, " ");
  words.textContent = length > LONGEST ? "Selecciona una frase más corta" : `«${some}${length > 60 ? "…" : ""}»`;
  button.hidden = length > LONGEST;
  button.textContent = note instanceof HTMLDialogElement ? "Anotar este dato" : "Usar esta frase";
  document.body.append(bar);
}

function fill() {
  const form = $("form", note);
  const { quote, start } = chosen;
  form.elements.quote.value = quote;
  form.elements.start.value = start;
  if (form.elements.manual) form.elements.manual.checked = false;
  if (!form.elements.value.value && quote.length <= 80) form.elements.value.value = quote.replace(/\s+/g, " ");
  bar.remove();
  getSelection().removeAllRanges();
  if (note instanceof HTMLDialogElement) note.showModal();
  else note.scrollIntoView({ block: "start" });
  form.elements.label.focus();
}

if (text && note) {
  let waiting;
  document.addEventListener("selectionchange", () => {
    clearTimeout(waiting);
    waiting = setTimeout(offer, 180);
  });
  // A sentence changed by hand no longer is the one that was selected.
  $("form", note).elements.quote.addEventListener("input", () => ($("form", note).elements.start.value = ""));
}
