import { publicJsonRead } from "./public-json";
import { validateBuyerResult, type BuyerResult, type BuyerScope } from "./opportunities";
import { previewBuyers, type BuyerPreview } from "./buyer-preview";

const form = document.querySelector("form")!;
const stage = document.querySelector<HTMLSelectElement>("#stage")!;
const year = document.querySelector<HTMLSelectElement>("#year")!;
const term = document.querySelector<HTMLInputElement>("#term")!;
const interim = document.querySelector<HTMLButtonElement>("#while-queued")!;
const stop = document.querySelector<HTMLButtonElement>("#stop")!;
const submit = document.querySelector<HTMLButtonElement>("#live")!;
const indexed = document.querySelector<HTMLButtonElement>("#indexed")!;
const results = document.querySelector("#results")!;
const message = document.querySelector("#progress")!;
const problem = document.querySelector("#problem")!;
let pending: AbortController | undefined;
const currentYear = Number(
  new Intl.DateTimeFormat("es-CO", { year: "numeric", timeZone: "America/Bogota" }).format(new Date()),
);
for (let n = currentYear; n >= 2022; n--) year.add(new Option(String(n), String(n)));

function enableSearch() {
  submit.disabled = false;
  indexed.disabled = Number(year.value) < currentYear - 1;
}
enableSearch();

function node<K extends keyof HTMLElementTagNameMap>(tag: K, text: string) {
  const el = document.createElement(tag);
  el.textContent = text;
  return el;
}
function render({ snapshot: s, cache_state }: BuyerResult) {
  const fragment = node("div", "");
  fragment.className = "buyer-results";
  const heading = node(
    "h2",
    s.rows.length
      ? `${s.rows.length} registros para «${s.scope.term}»`
      : "Sin observaciones para este alcance",
  );
  const stamp = new Date(s.observed_at).toLocaleString("es-CO", { timeZone: "America/Bogota" });
  const source = node("a", "Ver fuente oficial");
  source.href = s.source_url;
  fragment.append(
    heading,
    node(
      "p",
      (cache_state === "fetched" ? "Consulta a la fuente" : "Captura reutilizada") +
        " · " +
        stamp +
        " (Colombia)",
    ),
    source,
  );
  for (const text of s.limitations) fragment.append(node("p", text));
  const list = node("ol", "");
  list.className = "buyer-list";
  const selected = new Set<string>();
  const download = node("button", "Descargar CSV · esta página");
  download.onclick = async () => {
    try {
      const { downloadBuyerPage } = await import("./buyer-export");
      await downloadBuyerPage(s, Array.from(selected));
    } catch {
      problem.textContent = "No se pudo verificar el archivo. Usa HTTPS o localhost.";
    }
  };
  if (s.rows.length) fragment.append(download);
  for (const row of s.rows) {
    const item = node("li", "");
    const label = node("label", row.buyer_name);
    const check = node("input", "");
    check.type = "checkbox";
    check.setAttribute("aria-label", "Seleccionar " + row.record_id);
    check.onchange = () => {
      if (check.checked) selected.add(row.observation_id);
      else selected.delete(row.observation_id);
      download.textContent = selected.size
        ? `Descargar CSV · selección (${selected.size})`
        : "Descargar CSV · esta página";
    };
    label.prepend(check);
    item.append(
      label,
      node(
        "small",
        [row.record_id, row.buyer_city, row.reference_date, row.source_status]
          .filter(Boolean)
          .join(" · "),
      ),
      node("p", row.description),
    );
    if (row.source_url) {
      const link = node("a", "Abrir registro oficial");
      link.href = row.source_url;
      item.append(link);
    }
    list.append(item);
  }
  fragment.append(list);
  results.replaceChildren(fragment);
}
function renderPreview(data: BuyerPreview) {
  const section = node("div", "");
  section.className = "buyer-preview";
  const stamp = new Date(data.indexed_at).toLocaleString("es-CO", { timeZone: "America/Bogota" });
  section.append(
    node(
      "h2",
      data.rows.length
        ? `Vista previa · ${data.rows.length} coincidencias`
        : "Sin coincidencias en la vista previa",
    ),
    node("p", `Índice verificado el ${stamp} (Colombia) · Revisión ${data.revision}`),
    node(
      "p",
      "Hasta 10 coincidencias entre los primeros 4096 candidatos por identificador. La búsqueda considera los primeros 12 000 caracteres de cada descripción. La vista previa es orientativa. Para comprobar los registros, consultar más resultados o descargar evidencia, usa «Consultar fuente pública».",
    ),
  );
  const source = node("a", "Abrir conjunto oficial");
  source.href = "https://www.datos.gov.co/d/" + data.dataset;
  section.append(source);
  const list = node("ol", "");
  for (const row of data.rows) {
    const item = node("li", "");
    item.append(
      node("strong", row.buyer),
      node("p", [row.record, row.published].filter(Boolean).join(" · ")),
      node("p", row.description),
    );
    list.append(item);
  }
  section.append(list);
  results.replaceChildren(section);
}
function reset() {
  pending?.abort();
  pending = undefined;
  enableSearch();
  stop.hidden = interim.hidden = true;
  interim.onclick = null;
  results.replaceChildren();
  problem.textContent = message.textContent = "";
}
stop.onclick = reset;
form.oninput = reset;
form.onsubmit = async (event) => {
  event.preventDefault();
  if (pending) return;
  reset();
  const phrase = term.value.trim().replace(/\s+/gu, " ");
  if (phrase.length < 3 || /[\x00-\x1f%_\\;<>=?&]/u.test(phrase) || phrase.includes("://")) {
    problem.textContent = "Usa una frase literal de 3 a 80 caracteres sin enlaces ni comodines.";
    return;
  }
  const useIndex = event.submitter === indexed && !indexed.disabled;
  const job = (pending = new AbortController());
  submit.disabled = indexed.disabled = true;
  stop.hidden = false;
  message.textContent = "Consultando SECOP…";
  const scope: BuyerScope = {
    stage: stage.value as BuyerScope["stage"],
    year: Number(year.value),
    term: phrase,
    department: null,
    limit: 20,
    ...(stage.value === "plans" ? {} : { order: "recent" as const }),
  };
  async function showIndex() {
    const data = await previewBuyers(scope, AbortSignal.any([job.signal, AbortSignal.timeout(60_000)]));
    if (job === pending) renderPreview(data);
  }
  try {
    if (useIndex) {
      message.textContent = "Buscando en el índice…";
      await showIndex();
      return;
    }
    // The same live request keeps its place. A preview cannot replace
    // evidence if the source returns while the preview is in flight.
    let previewRequested = false;
    interim.onclick = async () => {
      previewRequested = true;
      interim.hidden = true;
      results.textContent = "Buscando en el índice…";
      try {
        await showIndex();
      } catch {
        if (job === pending)
          results.textContent = "El índice no está disponible. La consulta en vivo continúa.";
      }
    };
    const data = await publicJsonRead(
      "/v1/buyer-discovery",
      {
        stage: scope.stage,
        year: year.value,
        term: phrase,
        buyer_channel: "public_institutions",
        limit: "20",
        ...(scope.order ? { order: scope.order } : {}),
      },
      AbortSignal.any([job.signal, AbortSignal.timeout(76 * 60_000)]),
      (text) => {
        if (job !== pending) return;
        message.textContent = text;
        if (!previewRequested && scope.year >= currentYear - 1) interim.hidden = false;
      },
    );
    const result = await validateBuyerResult(data, scope);
    if (job === pending) render(result);
  } catch (error) {
    if (job === pending)
      problem.textContent = useIndex
        ? "No hay un índice verificado disponible para esta búsqueda. Usa «Consultar fuente pública»."
        : error instanceof Error && error.message === "BUYER_QUEUE_EXPIRED"
          ? "Tu turno venció. Vuelve a consultar."
          : "No se pudo verificar la consulta. Intenta de nuevo más tarde. Esto no significa que no haya registros.";
  } finally {
    if (job === pending) {
      pending = undefined;
      enableSearch();
      job.abort();
      stop.hidden = interim.hidden = true;
      interim.onclick = null;
      if (results.textContent === "Buscando en el índice…") results.replaceChildren();
      message.textContent = "";
    }
  }
};
