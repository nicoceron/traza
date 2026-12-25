// The link of a request carries its secret after the `#`, where no server or log sees it. This
// hands it over once, for a session, and leaves the address clean.

const door = document.querySelector("form[data-enlace]");

function enter() {
  const secret = new URLSearchParams(location.hash.slice(1)).get("request");
  if (!secret || !door) return;
  history.replaceState(null, "", location.pathname);
  door.elements.link.value = secret;
  door.submit();
}
addEventListener("hashchange", enter);
enter();

addEventListener("pageshow", (event) => {
  // Going back shows an old copy of the page, whose answers may no longer be the latest.
  if (event.persisted) return location.reload();
  // The address may lead to an answer that needs fixing.
  document.getElementById(location.hash.slice(1))?.querySelector("[aria-invalid]")?.focus();
});

// What is answered keeps itself while it is written, one draft at a time: each one needs the
// version that the previous one left.
function keepAnswers(form) {
  const say = (text) => (form.querySelector("[role=status]").textContent = text);
  let unsaved = false;
  let timer;
  let turn = Promise.resolve();

  const keep = () => {
    clearTimeout(timer);
    return (turn = turn.then(() => unsaved && send()));
  };
  const written = () => {
    unsaved = true;
    clearTimeout(timer);
    timer = setTimeout(keep, 900);
  };

  async function send() {
    const body = new URLSearchParams(new FormData(form));
    unsaved = false;
    say("Guardando…");
    try {
      const reply = await fetch(form.dataset.borrador, {
        method: "POST",
        headers: { "x-traza": "form", accept: "application/json" },
        body,
        // It arrives even if the page closes, which browsers allow up to 64 KB.
        keepalive: document.hidden && body.toString().length < 60_000,
      });
      const version = reply.headers.get("x-version");
      if (version) form.elements.version.value = version;
      say(reply.ok ? "Borrador guardado" : (await reply.json()).error.safe_message);
    } catch {
      unsaved = true;
      say("Sin conexión. El texto sigue aquí.");
    }
  }

  form.addEventListener("input", written);
  document.addEventListener("visibilitychange", () => document.hidden && keep());
  addEventListener("online", keep);

  // Whatever comes next waits for the draft on its way.
  document.addEventListener("click", async (event) => {
    if (event.target.closest("[data-remove]")) return written();
    const link = event.target.closest("a[href]");
    if (!link || event.metaKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault();
    await keep();
    if (!unsaved) location.assign(link.href);
  });
  let ready = false;
  document.addEventListener("submit", async (event) => {
    if (ready) return;
    event.preventDefault();
    await keep();
    say("");
    // Browsers ignore a form that sends itself again before this event ends.
    setTimeout(() => {
      ready = true;
      event.target.requestSubmit(event.submitter);
      ready = false;
    });
  });
}
const answers = document.querySelector("form[data-borrador]");
if (answers) keepAnswers(answers);
