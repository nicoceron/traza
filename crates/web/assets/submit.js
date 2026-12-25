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

// Going back shows an old copy of the page, whose answers may no longer be the latest.
addEventListener("pageshow", (event) => event.persisted && location.reload());
