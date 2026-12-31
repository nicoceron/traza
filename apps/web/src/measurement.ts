// One fixed counter per screen or explicit action. No SDK, ID, cookies, query,
// request body or session storage. Private workspace routes are never eligible.
const paths = new Map([
  ["/", "home_open"], ["/customers", "buyers_open"], ["/suppliers", "suppliers_open"],
  ["/screening", "screening_open"], ["/markets", "markets_open"], ["/geo", "map_open"],
  ["/sources", "sources_open"], ["/suscripcion", "subscription_open"],
] as const);

type Action = "buyer_submit" | "buyer_results" | "buyer_empty" | "buyer_error" | "buyer_export"
  | "supplier_submit" | "screening_submit" | "checkout_redirect";
type Screen = typeof paths extends ReadonlyMap<string, infer T> ? T : never;
const pages: ReadonlyMap<string, Screen> = paths;
let current: string | undefined;

function record(action: Screen | Action) {
  try {
    const local = location.hostname === "127.0.0.1" || location.hostname === "localhost";
    if (!local && (location.origin !== "https://traza.nicocerond.workers.dev" || navigator.webdriver)) return;
    if (document.hidden || navigator.doNotTrack === "1" ||
        ("globalPrivacyControl" in navigator && navigator.globalPrivacyControl === true)) return;
    if (!pages.has(location.pathname) || /(?:token|credential|code|secret|password|auth|invite|session|email)=/i.test(location.search+location.hash)) return;
    void fetch("/api/measure/" + action, {
      method: "POST", mode: "same-origin", credentials: "omit", referrerPolicy: "origin",
      cache: "no-store", keepalive: true, headers: {"X-Traza-Event":"1"},
    }).catch(() => {});
  } catch { /* Measurement is optional. */ }
}

export function screenVisit(pathname: string) {
  if (pathname === current || document.hidden) return;
  current = pathname;
  const screen = pages.get(pathname);
  if (screen) record(screen);
}

export function activity(action: Action) { record(action); }
