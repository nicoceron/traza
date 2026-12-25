// Traza works without this file. It makes forms answer in place, searches update as you
// type and long jobs refresh on their own.

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const shell = () => $(".shell") ?? document.body;

/* Loading ---------------------------------------------------------------- */

const busy = (on) => shell().classList.toggle("busy", on);
addEventListener("pageshow", () => busy(false));
addEventListener("click", (event) => {
  const link = event.target.closest("a[href]");
  if (!link || event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey) return;
  if (link.target || link.hasAttribute("download") || link.origin !== location.origin) return;
  if (link.pathname === location.pathname && link.search === location.search && link.hash) return;
  busy(true);
});

/* Forms ------------------------------------------------------------------ */

const alertBox = (text) =>
  Object.assign(document.createElement("p"), { className: "error", role: "alert", textContent: text });

function mark(control, text) {
  const place = control.closest(".field, fieldset") ?? control.parentElement;
  $(".error", place)?.remove();
  const box = alertBox(text);
  box.id = `${control.id || control.name}-error`;
  place.append(box);
  control.setAttribute("aria-describedby", box.id);
  control.setAttribute("aria-invalid", "true");
}

// A field that needs attention may be inside something closed.
function unfold(control) {
  for (let fold = control.closest("details"); fold; fold = fold.parentElement.closest("details")) fold.open = true;
}

function showError(form, error) {
  $$(".error", form).forEach((node) => node.remove());
  const name = error.field?.split(".")[0];
  const input = name && form.elements.namedItem(name);
  const control = input instanceof RadioNodeList ? input[0] : input;
  if (control && control.type !== "hidden") {
    unfold(control);
    mark(control, error.safe_message);
    return control.focus();
  }
  const box = alertBox(error.safe_message);
  form.prepend(box);
  box.scrollIntoView({ block: "nearest" });
}

// The bubbles of the browser follow its language. These follow the page.
function problem({ validity: is, type, tagName, min, max }) {
  const day = (value) => value.split("-").reverse().join("/");
  const limit = (value) => (type === "date" ? day(value) : value);
  if (is.valueMissing && type === "file") return "Elige un archivo.";
  if (is.valueMissing && (type === "radio" || tagName === "SELECT")) return "Elige una opción.";
  if (is.valueMissing && type === "checkbox") return "Marca esta casilla para continuar.";
  if (is.valueMissing) return "Completa este campo.";
  if (is.typeMismatch && type === "email") return "Escribe el correo completo, como nombre@empresa.com.";
  if (is.typeMismatch) return "Escribe la dirección completa, empezando por https://.";
  if (is.badInput) return type === "date" ? "Escribe la fecha completa." : "Escribe un número.";
  if (is.rangeUnderflow) return `Lo mínimo es ${limit(min)}.`;
  if (is.rangeOverflow) return `Lo máximo es ${limit(max)}.`;
  return "Revisa el formato de este campo.";
}
let firstProblem;
addEventListener(
  "invalid",
  (event) => {
    event.preventDefault();
    mark(event.target, problem(event.target));
    if (firstProblem) return;
    firstProblem = event.target;
    unfold(firstProblem);
    firstProblem.focus();
    setTimeout(() => (firstProblem = null));
  },
  true,
);

// Read as attributes: a field named "action" would hide the property of the form.
const address = (form, submitter) =>
  submitter?.getAttribute("formaction") || form.getAttribute("action") || location.href;
const posts = (form) => form.getAttribute("method")?.toLowerCase() === "post";

const offline = { safe_message: "No hay conexión con Traza. Tus datos siguen aquí, intenta de nuevo." };

async function send(form, submitter) {
  const button = submitter ?? $("[type=submit], button:not([type=button])", form);
  const data = new FormData(form, submitter ?? undefined);
  const files = [...data.values()].some((value) => value instanceof File);
  button?.setAttribute("aria-busy", "true");
  busy(true);
  try {
    const reply = await fetch(address(form, submitter), {
      method: "POST",
      headers: { "x-traza": "form", accept: "application/json" },
      body: files ? data : new URLSearchParams(data),
    });
    const target = reply.headers.get("x-location");
    if (target) return go(target);
    if (reply.ok && reply.headers.get("content-type")?.startsWith("text/html")) {
      // A button that skips the checks only changes the form it is in.
      if (form.hasAttribute("data-return") && !submitter?.formNoValidate) leave();
      return show(await reply.text());
    }
    if (reply.ok) return location.reload();
    const { error } = await reply.json().catch(() => ({ error: offline }));
    showError(form, error);
  } catch {
    showError(form, offline);
  }
  button?.removeAttribute("aria-busy");
  busy(false);
}

// A preview answers the form with a page. Leaving or reloading it goes back to the form.
function show(html) {
  const page = new DOMParser().parseFromString(html, "text/html");
  const fresh = document.adoptNode($("main", page));
  $("main").replaceWith(fresh);
  document.title = page.title;
  busy(false);
  start(fresh);
  // A form that comes back with one more part leaves the person in that part.
  const part = $("[autofocus]", fresh);
  if (part) return part.focus();
  scrollTo(0, 0);
  $("h2, h1", fresh)?.setAttribute("tabindex", "-1");
  $("h2, h1", fresh)?.focus({ preventScroll: true });
}

// With `data-return` on the form, going back finds it as the person left it.
const left = new Map();
let step = history.state?.step ?? 0;
const number = () => history.replaceState({ step }, "");
function leave() {
  const main = $("main");
  $$("[aria-busy]", main).forEach((node) => node.removeAttribute("aria-busy"));
  left.set(step, [main, document.title]);
  number();
  history.pushState({ step: ++step }, "");
}
addEventListener("popstate", ({ state }) => {
  if (here() !== shown || state?.step === step) return;
  // A link to a part of the page belongs to what is on the page now.
  if (state?.step === undefined) return number();
  left.set(step, [$("main"), document.title]);
  const [main, title] = left.get((step = state.step)) ?? [];
  if (!main) return;
  $("main").replaceWith(main);
  document.title = title;
});

function go(target) {
  const next = new URL(target, location.href);
  const same = next.pathname === location.pathname && next.search === location.search;
  if (same && next.hash) history.replaceState(null, "", next);
  same ? location.reload() : location.assign(next);
}

addEventListener("submit", (event) => {
  const form = event.target;
  if (event.defaultPrevented || form.hasAttribute("data-native")) return;
  if (posts(form)) {
    if ($("[aria-busy=true]", form)) return event.preventDefault();
    event.preventDefault();
    send(form, event.submitter);
  } else if (!form.hasAttribute("method") || form.getAttribute("method") === "get") {
    event.preventDefault();
    const query = new URLSearchParams([...new FormData(form)].filter(([, value]) => value !== ""));
    const target = `${form.getAttribute("action") || location.pathname}${query.size ? `?${query}` : ""}`;
    form.dataset.swap ? swap(target, form.dataset.swap, true) : (busy(true), location.assign(target));
  }
});

addEventListener("input", (event) => {
  const control = event.target;
  if (control.getAttribute?.("aria-invalid")) {
    control.removeAttribute("aria-invalid");
    control.closest(".field, fieldset")?.querySelector(".error")?.remove();
  }
  const live = control.closest?.("form[data-live]");
  if (live && control.type !== "radio" && control.type !== "checkbox") later(live, 260, () => live.requestSubmit());
  const draft = control.closest?.("form[data-autosave]");
  if (draft) later(draft, 900, () => autosave(draft));
});
addEventListener("change", (event) => {
  const live = event.target.closest?.("form[data-live]");
  if (live) later(live, 0, () => live.requestSubmit());
});

const timers = new WeakMap();
function later(owner, delay, work) {
  clearTimeout(timers.get(owner));
  timers.set(owner, setTimeout(work, delay));
}

async function autosave(form) {
  const status = $("[data-saved]", form);
  const say = (text) => status && (status.textContent = text);
  say("Guardando…");
  try {
    const reply = await fetch(form.dataset.autosave, {
      method: "POST",
      headers: { "x-traza": "form", accept: "application/json" },
      body: new URLSearchParams(new FormData(form)),
    });
    if (reply.ok) {
      const version = reply.headers.get("x-version");
      if (version && form.elements.version) form.elements.version.value = version;
      return say("Borrador guardado");
    }
    const { error } = await reply.json();
    say(error.safe_message);
  } catch {
    say("Sin conexión. El texto sigue aquí.");
  }
}

/* Replacing one region of the page ---------------------------------------- */

let latest = 0;
// The address of what is on the page, without the part that only scrolls.
const here = () => location.pathname + location.search;
let shown = here();
async function swap(target, selector, push) {
  const turn = ++latest;
  const region = $(selector);
  region?.setAttribute("data-swapping", "");
  busy(true);
  try {
    const reply = await fetch(target, { headers: { accept: "text/html" } });
    const page = new DOMParser().parseFromString(await reply.text(), "text/html");
    if (turn !== latest) return;
    const fresh = $(selector, page);
    if (!fresh || !region) return location.assign(target);
    region.replaceWith(document.adoptNode(fresh));
    credit(page);
    if (push) history.pushState({ swap: selector }, "", target);
    shown = here();
    document.title = page.title;
    start(fresh);
  } catch {
    location.assign(target);
  } finally {
    if (turn === latest) busy(false);
  }
}
// The sources at the foot are those of what the page shows now.
function credit(page) {
  const [before, now] = [$("footer.margin"), $("footer.margin", page)];
  if (before && now) before.replaceWith(document.adoptNode(now));
}
// Following a link to a part of the same page also ends up here, and needs nothing.
addEventListener("popstate", () => here() === shown || location.reload());
addEventListener("click", (event) => {
  const link = event.target.closest("a[data-swap]");
  if (!link || event.metaKey || event.ctrlKey || event.shiftKey) return;
  event.preventDefault();
  swap(link.href, link.dataset.swap, true);
});

/* Work in progress: ask again until the server stops marking the region. */
function poll(region) {
  const delay = Number(region.dataset.poll) || 2000;
  setTimeout(async () => {
    if (!region.isConnected) return;
    if (document.hidden) return poll(region);
    try {
      const reply = await fetch(location.href, { headers: { accept: "text/html" } });
      const page = new DOMParser().parseFromString(await reply.text(), "text/html");
      const fresh = page.getElementById(region.id);
      if (!fresh) return location.reload();
      region.replaceWith(document.adoptNode(fresh));
      credit(page);
      start(fresh);
    } catch {
      poll(region);
    }
  }, delay);
}

/* Global search ------------------------------------------------------------ */

function omnibox(box) {
  const input = $("input", box);
  const list = $(".suggest", box);
  let picked = -1;
  let turn = 0;
  const links = () => $$("a", list);
  const pick = (index) => {
    const all = links();
    picked = all.length ? (index + all.length) % all.length : -1;
    all.forEach((link, at) => link.setAttribute("aria-selected", String(at === picked)));
    input.setAttribute("aria-activedescendant", all[picked]?.id ?? "");
    all[picked]?.scrollIntoView({ block: "nearest" });
  };
  const close = () => {
    list.replaceChildren();
    input.setAttribute("aria-expanded", "false");
    picked = -1;
  };
  const ask = async () => {
    const query = input.value.trim();
    if (query.length < 2) return close();
    const mine = ++turn;
    const reply = await fetch(`/sugerencias?q=${encodeURIComponent(query)}`).catch(() => null);
    if (!reply?.ok || mine !== turn) return;
    const page = new DOMParser().parseFromString(await reply.text(), "text/html");
    list.replaceChildren(...document.adoptNode(page.body).childNodes);
    links().forEach((link, at) => (link.id = `${list.id}-${at}`));
    input.setAttribute("aria-expanded", String(list.childElementCount > 0));
    picked = -1;
  };
  input.addEventListener("input", () => later(box, 110, ask));
  input.addEventListener("focus", () => input.value && ask());
  input.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown") (event.preventDefault(), pick(picked + 1));
    else if (event.key === "ArrowUp") (event.preventDefault(), pick(picked - 1));
    else if (event.key === "Escape") close();
    else if (event.key === "Enter" && picked >= 0) (event.preventDefault(), links()[picked].click());
  });
  box.addEventListener("focusout", (event) => box.contains(event.relatedTarget) || close());
}
addEventListener("keydown", (event) => {
  const typing = event.target.matches?.("input, textarea, select, [contenteditable]");
  const wanted = (event.key === "k" && (event.metaKey || event.ctrlKey)) || (event.key === "/" && !typing);
  const input = $(".omni input");
  if (!wanted || !input) return;
  event.preventDefault();
  input.focus();
  input.select();
});

/* Tooltips ------------------------------------------------------------------ */

let tip;
function showTip(target, x, y) {
  tip ??= Object.assign(document.createElement("div"), { className: "tip", role: "status" });
  const [value, ...rest] = target.dataset.tip.split("|");
  const strong = document.createElement("b");
  strong.textContent = value;
  tip.replaceChildren(strong, ...rest.map((line) => Object.assign(document.createElement("div"), { textContent: line })));
  document.body.append(tip);
  const { width, height } = tip.getBoundingClientRect();
  tip.style.left = `${Math.max(8, Math.min(x - width / 2, innerWidth - width - 8))}px`;
  tip.style.top = `${y - height - 14 < 8 ? y + 20 : y - height - 14}px`;
}
addEventListener("pointermove", (event) => {
  const target = event.target.closest?.("[data-tip]");
  target ? showTip(target, event.clientX, event.clientY) : tip?.remove();
});
addEventListener("focusin", (event) => {
  const target = event.target.closest?.("[data-tip]");
  if (!target?.matches(":focus-visible")) return tip?.remove();
  const box = target.getBoundingClientRect();
  showTip(target, box.x + box.width / 2, box.y);
});
addEventListener("scroll", () => tip?.remove(), { capture: true, passive: true });

/* Small behaviours ----------------------------------------------------------- */

addEventListener("click", async (event) => {
  const hit = (selector) => event.target.closest?.(selector);

  const opener = hit("[commandfor]");
  if (opener && !("commandForElement" in HTMLButtonElement.prototype)) {
    const dialog = document.getElementById(opener.getAttribute("commandfor"));
    opener.getAttribute("command") === "close" ? dialog?.close() : dialog?.showModal();
  }
  if (event.target instanceof HTMLDialogElement && !event.target.hasAttribute("data-keep")) event.target.close();

  const copy = hit("[data-copy]");
  if (copy) {
    await navigator.clipboard.writeText(copy.dataset.copy);
    const label = copy.textContent;
    copy.textContent = "Copiado";
    setTimeout(() => (copy.textContent = label), 1600);
  }

  const add = hit("[data-add]");
  if (add) {
    const list = $(add.dataset.add);
    const row = $("template", list).content.cloneNode(true);
    list.append(row);
    $("input, select, textarea", list.lastElementChild)?.focus();
  }
  hit("[data-remove]")?.closest("[data-item]")?.remove();
  hit("[data-dismiss]")?.closest(".flash")?.remove();
  hit("[data-print]") && print();

  for (const menu of $$("details.menu[open]")) if (!menu.contains(event.target)) menu.open = false;
});
addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  for (const menu of $$("details.menu[open]")) {
    menu.open = false;
    $("summary", menu).focus();
  }
});

// Fields that only matter for some answers of the same form.
function fit(form) {
  for (const part of $$("[data-when]", form)) {
    const value = form.elements.namedItem(part.dataset.when)?.value ?? "";
    part.hidden = !part.dataset.is.split("|").includes(value);
  }
}
addEventListener("change", (event) => event.target.form && fit(event.target.form));

function start(root) {
  const all = (selector) => [...(root.matches?.(selector) ? [root] : []), ...$$(selector, root)];
  all("[data-poll]").forEach(poll);
  all(".omni").forEach(omnibox);
  all("[data-open]").forEach((dialog) => dialog.showModal());
  all("form").forEach(fit);
  all(".flash").forEach((flash) => setTimeout(() => flash.remove(), 7000));
}
start(document);
