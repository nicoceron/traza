// The link of a report carries its secret after the `#`, where no server or log sees it. This
// hands it over once, for a session, and leaves the address clean.

const door = document.querySelector("form[data-enlace]");

function enter() {
  const secret = new URLSearchParams(location.hash.slice(1)).get("share");
  if (!secret || !door) return;
  history.replaceState(null, "", location.pathname);
  door.hidden = true;
  document.querySelector(".lead").textContent = "Abriendo el informe…";
  door.elements.link.value = secret;
  door.submit();
}
addEventListener("hashchange", enter);
enter();

// The session goes on while the report is on the screen. When the link ends or someone
// withdraws it, the report leaves the screen too.
const MINUTE = 60_000;
async function check() {
  const reply = await fetch("/v1/shared/session").catch(() => null);
  if (reply?.status === 401) location.reload();
}
if (document.querySelector("form[action='/shared/salida']")) {
  setInterval(check, MINUTE);
  document.addEventListener("visibilitychange", () => document.hidden || check());
}

// Going back shows an old copy of the page, which may be of a report that was closed.
addEventListener("pageshow", (event) => event.persisted && location.reload());
