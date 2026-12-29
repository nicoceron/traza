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
  // A file marked `data-file` can be refused, and then the browser opens the page that says why.
  if (link.target || link.matches("[download], [data-file]") || link.origin !== location.origin) return;
  if (link.pathname === location.pathname && link.search === location.search && link.hash) return;
  busy(true);
});

/* Forms ------------------------------------------------------------------ */

const alertBox = (text) =>
  Object.assign(document.createElement("p"), { className: "error", role: "alert", textContent: text });

// A box to tick can stand alone, and what is wrong with it goes under its words.
const alone = (control) => (control.closest(".field, fieldset") ? null : control.closest("label"));

function clear(control) {
  control.removeAttribute("aria-invalid");
  const below = alone(control)?.nextElementSibling;
  if (below) return below.matches(".error") && below.remove();
  $(".error", control.closest(".field, fieldset") ?? control.parentElement)?.remove();
}

function mark(control, text) {
  clear(control);
  const box = alertBox(text);
  box.id = `${control.id || control.name}-error`;
  const label = alone(control);
  label ? label.after(box) : (control.closest(".field, fieldset") ?? control.parentElement).append(box);
  control.setAttribute("aria-describedby", box.id);
  control.setAttribute("aria-invalid", "true");
}

// A field that needs attention may be inside something closed.
function unfold(control) {
  for (let fold = control.closest("details"); fold; fold = fold.parentElement.closest("details")) fold.open = true;
}

const calm = (form) => $$(".error", form).forEach((node) => node.remove());
function showError(form, error) {
  calm(form);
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
function problem({ validity: is, type, tagName, min, max, minLength }) {
  const day = (value) => value.split("-").reverse().join("/");
  const limit = (value) => (type === "date" ? day(value) : value);
  if (is.valueMissing && type === "file") return "Elige un archivo.";
  if (is.valueMissing && (type === "radio" || tagName === "SELECT")) return "Elige una opción.";
  if (is.valueMissing && type === "checkbox") return "Marca esta casilla para continuar.";
  if (is.valueMissing) return "Completa este campo.";
  if (is.tooShort) return `Escribe al menos ${minLength} letras.`;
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
  await sending(form);
  try {
    const reply = await fetch(address(form, submitter), {
      method: "POST",
      headers: { "x-traza": "form", accept: "application/json" },
      body: files ? data : new URLSearchParams(data),
    });
    const target = reply.headers.get("x-location");
    if (reply.ok) unsent.delete(form);
    if (target) return go(target);
    if (reply.ok && reply.headers.get("content-type")?.startsWith("text/html")) {
      // A button that skips the checks only changes the form it is in.
      if (form.hasAttribute("data-return") && !submitter?.formNoValidate) leave();
      return show(await reply.text());
    }
    const file = /^attachment;.*filename="([^"]+)"/.exec(reply.headers.get("content-disposition"))?.[1];
    if (reply.ok && !file) return location.reload();
    calm(form);
    if (reply.ok) download(await reply.blob(), file);
    else {
      const { error } = await reply.json().catch(() => ({ error: offline }));
      showError(form, error);
      refused(form, error);
    }
  } catch {
    showError(form, offline);
  }
  button?.removeAttribute("aria-busy");
  busy(false);
}

// An answer that is a file goes to the downloads, and the page stays as it was.
function download(file, name) {
  const link = Object.assign(document.createElement("a"), { href: URL.createObjectURL(file), download: name });
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
}

// A preview answers the form with a page. Leaving or reloading it goes back to the form.
function show(html) {
  const page = new DOMParser().parseFromString(html, "text/html");
  const fresh = document.adoptNode($("main", page));
  $("main").replaceWith(fresh);
  credit(page);
  document.title = page.title;
  busy(false);
  start(fresh);
  // A form that comes back with one more part leaves the person in that part.
  const part = $("[autofocus]", fresh);
  if (part) {
    part.focus({ preventScroll: true });
    return part.scrollIntoView({ block: "nearest" });
  }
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
  if (same && next.hash) {
    history.replaceState(null, "", next);
    // A reload goes back to where the person was. Here the answer says where to look.
    history.scrollRestoration = "manual";
  }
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
    if (!form.dataset.swap) return busy(true), location.assign(target);
    // A list that only helps to choose is not a page to come back to.
    swap(target, form.dataset.swap, !form.hasAttribute("data-keep-address"));
  }
});

addEventListener("input", (event) => {
  const control = event.target;
  // Any option of a group answers for the one that was marked.
  const marked = control.type === "radio" ? $("[aria-invalid]", control.closest("fieldset") ?? control.form) : control;
  if (marked?.getAttribute?.("aria-invalid")) clear(marked);
  const live = control.closest?.("form[data-live]");
  if (live && !option(control)) later(live, 260, () => live.requestSubmit());
  const form = control.closest?.("form[data-autosave], form[data-guard]");
  if (form) changed(form);
});
// Leaving a field only hurries what is still waiting. Asking again for what is already there would
// replace the list under the pointer of whoever is pressing one of its links.
addEventListener("change", (event) => {
  const live = event.target.closest?.("form[data-live]");
  if (live && (option(event.target) || timers.has(live))) later(live, 0, () => live.requestSubmit());
});

const timers = new WeakMap();
function later(owner, delay, work) {
  clearTimeout(timers.get(owner));
  const run = () => (timers.delete(owner), work());
  timers.set(owner, setTimeout(run, delay));
}

/* Text that was not sent -------------------------------------------------- */

// A long form (`data-autosave`) keeps its text on the server while the person writes and
// offers it back when they return. One that cannot (`data-guard`) asks before leaving.

const unsent = new Set(); // forms with something that is only on this screen
const drafts = new WeakMap(); // what the server knows about each long form

const option = (field) => field.type === "radio" || field.type === "checkbox";
const words = (node) => node?.firstChild?.textContent.trim() ?? "";
const controls = (form) =>
  $$("input:not([type=hidden], [type=file], [type=password]), select, textarea", form).filter((field) => field.name);
const pairs = (form) =>
  JSON.stringify(controls(form).flatMap((field) => (option(field) && !field.checked ? [] : [[field.name, field.value]])));

// Codes travel with the words the person saw, so the text can be read without the form.
function described(form) {
  return controls(form).flatMap((field) => {
    const { name, value } = field;
    if (!option(field)) {
      const chosen = field.selectedOptions?.[0]?.textContent ?? "";
      return [{ name, value, label: words(field.labels[0]), shown: value && chosen }];
    }
    if (!field.checked) return [];
    const answer = words($("span", field.labels[0]));
    const question = words($("legend", field.closest("fieldset") ?? field.labels[0]));
    return [{ name, value, label: question || answer, shown: question ? answer : "Sí" }];
  });
}

async function tell(address, body, keepalive = false) {
  try {
    const reply = await fetch(address, {
      method: "POST",
      keepalive,
      headers: { "x-traza": "form", accept: "application/json", "content-type": "application/json" },
      body: JSON.stringify(body),
    });
    return reply.ok ? null : (await reply.json()).error;
  } catch {
    return offline;
  }
}

function say(form, text, aloud = false) {
  const line = $("[data-saved]", form);
  if (aloud && line.textContent !== text) announce(text);
  line.hidden = !text;
  line.textContent = text;
}

function changed(form) {
  unsent.add(form);
  if (drafts.has(form)) later(form, 1200, () => keep(form));
}

async function keep(form, leaving = false) {
  clearTimeout(timers.get(form));
  const draft = drafts.get(form);
  if (draft.sending && !leaving) await draft.sending;
  const now = pairs(form);
  if (now === draft.kept) return unsent.delete(form);
  draft.sending = tell("/drafts/guardar", {
    ...JSON.parse(form.dataset.autosave),
    page: location.pathname + location.search,
    revision: form.elements.revision ? Number(form.elements.revision.value) : null,
    key: form.elements._key.value,
    over: draft.over,
    fields: described(form),
  }, leaving);
  draft.problem = await draft.sending;
  draft.sending = null;
  if (draft.problem) {
    if (draft.problem.code === "DRAFT_VERSION_CONFLICT") await compare(form);
    return say(form, draft.problem.safe_message, true);
  }
  draft.kept = now;
  if (now === pairs(form)) unsent.delete(form);
  const time = new Date().toLocaleTimeString("es-CO", { hour: "numeric", minute: "2-digit", timeZone: "America/Bogota" });
  say(form, `Solo tú ves este borrador, guardado a las ${time}`);
}

// Before sending a form, its last words must not arrive after it.
async function sending(form) {
  clearTimeout(timers.get(form));
  await drafts.get(form)?.sending;
}

// The server said no: the text is still only here. When someone else changed the case, the
// way out is to open it again without losing what was written.
async function refused(form, error) {
  if (!drafts.has(form)) return;
  await keep(form);
  if (!error.code?.endsWith("VERSION_CONFLICT") || drafts.get(form).problem) return;
  const again = document.createElement("button");
  Object.assign(again, { type: "button", className: "btn small", textContent: "Abrirlo de nuevo con lo que escribí" });
  again.addEventListener("click", () => {
    history.replaceState(null, "", `#${form.id}`);
    location.reload();
  });
  $(".error", form).after(again);
}

// Another window wrote in the same form after this one was opened. Its text is on the page
// as it would be drawn now.
async function compare(form) {
  if ($("[data-left]", form)) return;
  const reply = await fetch(location.href, { headers: { accept: "text/html" } }).catch(() => null);
  if (!reply?.ok) return;
  const twin = new DOMParser().parseFromString(await reply.text(), "text/html").getElementById(form.id);
  const offer = twin && $("[data-left]", twin);
  if (offer) form.prepend(document.adoptNode(offer));
}

async function forget(form, offer) {
  const { place, name } = JSON.parse(form.dataset.autosave);
  offer.remove();
  const problem = await tell("/drafts/descartar", { place, name, mark: offer.dataset.mark });
  if (problem) return say(form, problem.safe_message, true);
  say(form, "");
  if (unsent.has(form)) keep(form);
}

async function restore(form, offer) {
  const left = JSON.parse(offer.dataset.left);
  for (const add of $$("[data-add]", form)) {
    const list = $(add.dataset.add);
    const { name } = $("[name]", $("template", list).content);
    $$("[data-item]", list).forEach((row) => row.remove());
    left.forEach((pair) => pair[0] === name && addRow(list));
  }
  let lost = false;
  for (const field of controls(form)) {
    const at = left.findIndex(([name, value]) => name === field.name && (!option(field) || value === field.value));
    if (option(field)) field.checked = at >= 0;
    if (at < 0) continue;
    const [[, value]] = left.splice(at, 1);
    if (!option(field)) field.value = value;
    lost ||= field.value !== value;
  }
  lost ||= left.some(([, value]) => value);
  const draft = drafts.get(form);
  draft.over = offer.dataset.mark;
  offer.remove();
  controls(form).find((field) => field.type !== "radio" || field.checked)?.focus();
  await keep(form);
  if (draft.problem) return;
  const text = lost ? "Recuperaste lo que habías escrito, menos una opción que ya no existe." : "Recuperaste lo que habías escrito.";
  say(form, `${text} Todavía falta guardarlo.`, true);
}

function resume(form) {
  drafts.set(form, { kept: pairs(form), over: null, sending: null, problem: null });
  const offer = $("[data-left]", form);
  if (!offer) return;
  // What was left says the same as the form: nothing is missing.
  offer.dataset.left === pairs(form) ? forget(form, offer) : reveal(form);
}

function reveal(node) {
  for (let fold = node.closest("details"); fold; fold = fold.parentElement.closest("details")) fold.open = true;
}

// A link to something folded opens it. One such as `#retomar-decision` also fills the form
// with what was left.
function comeBack() {
  const target = document.getElementById(location.hash.slice(1));
  const resumes = location.hash.startsWith("#retomar-");
  if (!target) return resumes && location.replace("/drafts?sin=formulario");
  reveal(target);
  const dialog = resumes && target.closest("dialog");
  if (dialog && !dialog.open) dialog.showModal();
  target.scrollIntoView();
  if (!resumes) return;
  history.replaceState(history.state, "", location.pathname + location.search);
  const offer = $("[data-left]", target);
  if (offer) restore(target, offer);
}
addEventListener("hashchange", comeBack);

const keepAll = () => unsent.forEach((form) => drafts.has(form) && form.isConnected && keep(form, true));
addEventListener("pagehide", keepAll);
document.addEventListener("visibilitychange", () => document.hidden && keepAll());
addEventListener("online", keepAll);
addEventListener("beforeunload", (event) => {
  const loses = (form) => form.isConnected && (form.hasAttribute("data-guard") || drafts.get(form).problem);
  if ([...unsent].some(loses)) event.preventDefault();
});

/* Replacing one region of the page ---------------------------------------- */

// The newer copy of a region takes its place. Whoever was on a link or a field of it stays
// there, with what they had typed.
function put(fresh, region) {
  const at = region.contains(document.activeElement) ? document.activeElement : null;
  region.replaceWith(document.adoptNode(fresh));
  start(fresh);
  if (!at) return;
  const same = (node) => (at.name ? node.name === at.name : node.textContent === at.textContent);
  const twin = (at.id && document.getElementById(at.id)) || $$(at.localName, fresh).find(same);
  if (!twin) fresh.tabIndex = -1;
  (twin ?? fresh).focus({ preventScroll: true });
  if (!twin || at.selectionStart == null) return;
  twin.value = at.value;
  twin.setSelectionRange(at.selectionStart, at.selectionEnd);
}

const altered = (field) => {
  if (option(field)) return field.checked !== field.defaultChecked;
  if (!field.options) return field.value !== field.defaultValue;
  return field.selectedIndex !== Math.max(0, [...field.options].findIndex((one) => one.defaultSelected));
};
// What somebody is writing in a region is worth more than what is new in it.
const inUse = (region) =>
  $$("input:not([type=hidden]), select, textarea", region).some((field) => field === document.activeElement || altered(field));

// The last request of each region. An earlier one that answers late is ignored.
const waiting = new Map();
// The address of what is on the page, without the part that only scrolls.
const here = () => location.pathname + location.search;
let shown = here();
async function swap(target, selector, push) {
  const turn = {};
  waiting.set(selector, turn);
  const current = () => waiting.get(selector) === turn;
  const region = $(selector);
  region?.setAttribute("data-swapping", "");
  busy(true);
  try {
    const reply = await fetch(target, { headers: { accept: "text/html" } });
    const page = new DOMParser().parseFromString(await reply.text(), "text/html");
    if (!current()) return;
    const fresh = $(selector, page);
    if (!fresh || !region) return location.assign(target);
    if (push) history.pushState({ swap: selector }, "", target);
    shown = here();
    credit(page);
    document.title = page.title;
    put(fresh, region);
    // Whoever does not see the list change hears how it went: a line written for that, the
    // caption of the table or the title of what was not found.
    const news = $("[data-say], caption, .empty h2", fresh);
    if (news) later(speaker, 700, () => announce(news.textContent));
  } catch {
    if (current()) location.assign(target);
  } finally {
    if (current()) {
      waiting.delete(selector);
      busy(waiting.size > 0);
    }
  }
}
// The sources at the foot are those of what the page shows now.
function credit(page) {
  const [before, now] = [$("footer.margin"), $("footer.margin", page)];
  if (before && now) before.replaceWith(document.adoptNode(now));
}
// Following a link to a part of the same page also ends up here, and must not lose a
// half-written form.
addEventListener("popstate", () => here() === shown || location.reload());
addEventListener("click", (event) => {
  const link = event.target.closest("a[data-swap]");
  if (!link || event.metaKey || event.ctrlKey || event.shiftKey) return;
  event.preventDefault();
  swap(link.href, link.dataset.swap, true);
});

/* Work in progress: ask again until the server stops marking the region. Another region that
   depends on that work, named in `data-also`, is brought up to date with it. */
function poll(region) {
  const delay = Number(region.dataset.poll) || 2000;
  setTimeout(async () => {
    if (!region.isConnected) return;
    if (document.hidden || inUse(region)) return poll(region);
    try {
      const reply = await fetch(location.href, { headers: { accept: "text/html" } });
      const page = new DOMParser().parseFromString(await reply.text(), "text/html");
      const fresh = page.getElementById(region.id);
      if (!fresh) return location.reload();
      if (!region.isConnected || inUse(region)) return poll(region);
      const [other, newer] = [document, page].map((side) => side.getElementById(region.dataset.also));
      put(fresh, region);
      if (other && newer && !inUse(other)) put(newer, other);
      credit(page);
      const news = !fresh.dataset.poll && $("[data-say]", fresh);
      if (news) announce(news.textContent);
    } catch {
      poll(region);
    }
  }, delay);
}

/* Global search ------------------------------------------------------------ */

// The person keeps writing in the box all the time. Arrows choose a result, Enter opens it, or
// the page with all of them when none is chosen, and Escape only closes the list.
function omnibox(box) {
  const input = $("input", box);
  const list = $(".suggest", box);
  let picked = -1;
  let turn = 0;
  const found = () => $$("[role=option]", list);
  const pick = (index) => {
    const all = found();
    picked = index;
    all.forEach((link, at) => link.setAttribute("aria-selected", String(at === picked)));
    if (!all[picked]) return input.removeAttribute("aria-activedescendant");
    input.setAttribute("aria-activedescendant", all[picked].id);
    all[picked].scrollIntoView({ block: "nearest" });
  };
  const show = (nodes) => {
    list.replaceChildren(...nodes);
    list.scrollTop = 0;
    input.setAttribute("aria-expanded", String(found().length > 0));
    pick(-1);
  };
  const line = (text) => [Object.assign(document.createElement("p"), { textContent: text })];
  const close = () => {
    turn += 1; // whatever is on its way is no longer wanted
    clearTimeout(timers.get(box));
    clearTimeout(timers.get(list));
    show([]);
  };
  const ask = async () => {
    const query = input.value.trim();
    if (query.length < 2) return close();
    const mine = ++turn;
    const slow = setTimeout(() => mine === turn && !list.hasChildNodes() && show(line("Buscando…")), 500);
    const reply = await fetch(`/search/opciones?q=${encodeURIComponent(query)}`, { headers: { "x-traza": "form" } }).catch(() => null);
    const answer = reply?.ok ? await reply.text().catch(() => "") : "";
    const refusal = answer ? null : await reply?.json().catch(() => null);
    clearTimeout(slow);
    if (mine !== turn) return;
    if (answer) show(new DOMParser().parseFromString(answer, "text/html").body.childNodes);
    else show(line(refusal?.error.safe_message ?? "Traza no respondió. Intenta de nuevo."));
    // The first line says how it went. It waits, so that it never talks over the typing.
    later(list, 700, () => announce($("p", list).textContent));
  };
  const step = async (by) => {
    if (!found().length) await ask();
    const count = found().length;
    if (count) pick(picked < 0 && by < 0 ? count - 1 : (picked + by + count) % count);
  };
  input.addEventListener("input", () => (pick(-1), later(box, 110, ask)));
  input.addEventListener("focus", () => input.value && ask());
  input.addEventListener("keydown", (event) => {
    if (event.isComposing) return;
    if (event.key === "ArrowDown") (event.preventDefault(), step(1));
    else if (event.key === "ArrowUp") (event.preventDefault(), step(-1));
    else if (event.key === "Escape" && list.hasChildNodes()) (event.preventDefault(), close());
    else if (event.key === "Enter" && picked >= 0) (event.preventDefault(), found()[picked].click());
  });
  // Pressing a result must not take the focus away, or the list would close before the click.
  list.addEventListener("mousedown", (event) => event.preventDefault());
  box.addEventListener("focusout", (event) => box.contains(event.relatedTarget) || close());
  box.addEventListener("submit", close);
  addEventListener("pagehide", close);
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

// Browsers only offer the clipboard over https and on this same computer.
async function copyText(text, near) {
  if (navigator.clipboard) return navigator.clipboard.writeText(text);
  const box = Object.assign(document.createElement("textarea"), { value: text });
  near.append(box);
  box.select();
  document.execCommand("copy");
  box.remove();
}

// A copied row gets its own ids, or every label would name the field of the first one.
let rows = 0;
function addRow(list) {
  const row = $("template", list).content.cloneNode(true);
  const end = `-${++rows}`;
  const own = new Set($$("[id]", row).map((item) => item.id));
  const rename = (text) => text.split(" ").map((id) => (own.has(id) ? id + end : id)).join(" ");
  for (const name of ["id", "for", "aria-describedby", "aria-labelledby", "list"])
    for (const item of $$(`[${name}]`, row)) item.setAttribute(name, rename(item.getAttribute(name)));
  list.append(row);
  return list.lastElementChild;
}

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
    await copyText(copy.dataset.copy, copy.parentElement);
    const label = copy.textContent;
    copy.textContent = "Copiado";
    setTimeout(() => (copy.textContent = label), 1600);
  }

  const add = hit("[data-add]");
  if (add) $("input, select, textarea", addRow($(add.dataset.add)))?.focus();
  const taken = hit("[data-remove]");
  const edited = (add ?? taken)?.closest("form[data-autosave], form[data-guard]");
  const gone = taken?.closest("[data-item]");
  if (gone) {
    const list = gone.parentElement;
    gone.remove();
    $(`[data-add="#${list.id}"]`)?.focus();
  }
  if (edited) changed(edited);

  const offer = hit("[data-restore], [data-forget]")?.closest("[data-left]");
  if (offer) (hit("[data-restore]") ? restore : forget)(offer.closest("form"), offer);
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

// On a phone the row of tabs scrolls, and the open one can be out of sight.
function showOpen(tabs) {
  const open = $("[aria-current]", tabs);
  if (!open) return;
  const [row, tab] = [tabs, open].map((node) => node.getBoundingClientRect());
  tabs.scrollLeft += tab.left - row.left - (row.width - tab.width) / 2;
}

// Changes that are seen but not focused are also said.
const speaker = Object.assign(document.createElement("p"), { className: "sr", role: "status" });
document.body.append(speaker);
function announce(text) {
  speaker.textContent = "";
  setTimeout(() => (speaker.textContent = text), 50);
}

function start(root) {
  const all = (selector) => [...(root.matches?.(selector) ? [root] : []), ...$$(selector, root)];
  all("[data-poll]").forEach(poll);
  all(".omni").forEach(omnibox);
  all("form[data-autosave]").forEach(resume);
  all("[data-open]").forEach((dialog) => dialog.showModal());
  // Another program of the computer is waiting for this answer.
  all("a[data-go]").forEach((link) => location.assign(link.href));
  all(".tabs").forEach(showOpen);
  all("form").forEach(fit);
  all(".flash").forEach((flash) => setTimeout(() => flash.remove(), 7000));
}
start(document);
comeBack();
// By then the browser has already left the page where `go` asked.
addEventListener("load", () => setTimeout(() => (history.scrollRestoration = "auto")));
