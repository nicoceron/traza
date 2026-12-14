import type { CompanyCandidate } from "./components/CompanyDiscovery";
import { formatCop, outcomeLabels, type CompanyProcurement } from "./company-procurement";
import type { Lookup } from "./organization";
import { RATE_LIMITED, rateLimitDetail } from "./rate-limit";
import { labels, type WorkSummary } from "./workflows";

/**
 * A company overview built only from supported evidence and explicit gaps.
 * Every section names what is established or the exact missing evidence and
 * one supported next action; nothing is zero-filled and nothing is "clear".
 */
export type CompanyOverviewState = "ambiguous_identity" | "financially_covered" | "procurement_covered" | "directory_only" | "identity_only";
export type NextAction =
  | "consult_procurement" | "retry_procurement" | "change_cohort"
  | "consult_supersociedades" | "retry_supersociedades"
  | "screen_lists" | "start_review" | "reopen_review" | "request_documents" | "retry_reviews"
  | "open_financials" | "open_procurement" | "choose_directory_observation";
export type Tone = "neutral" | "warning" | "info" | "danger";
export type OverviewSection = { id: "identity" | "supersociedades" | "financials" | "procurement" | "lists" | "review"; title: string; status: string; tone: Tone; detail: string; action?: { id: NextAction; label: string } };
/** `detail` is a ready sentence for failures that have one (a rate limit and its delay). */
export type ReadState<T> = { status: "idle" } | { status: "loading" } | { status: "error"; code: string; detail?: string } | { status: "ready"; data: T };
export type ReviewState = { status: "no_session" } | { status: "loading" } | { status: "error"; code: string } | { status: "ready"; items: WorkSummary[] };
export type CompanyOverview = { state: CompanyOverviewState; headline: string; established: string[]; sections: OverviewSection[] };

export const stateLabels: Record<CompanyOverviewState, string> = {
  ambiguous_identity: "Identidad ambigua",
  financially_covered: "Con observaciones financieras",
  procurement_covered: "Con contratación pública vinculada",
  directory_only: "Solo directorio",
  identity_only: "Solo identidad promovida",
};

type QueryView<T> = { isFetching: boolean; isError: boolean; error: unknown; data: T | undefined };
const errorCode = (error: unknown) => error instanceof Error && /^[A-Z][A-Z_0-9]{1,80}$/.test(error.message) ? error.message : "READ_FAILED";

/** An unrequested read is "idle", never an empty result; a failure keeps its safe code. */
export function readState<T>(query: QueryView<T>, requested: boolean): ReadState<T> {
  if (!requested) return { status: "idle" };
  if (query.isFetching) return { status: "loading" };
  if (query.isError) {
    const limited = rateLimitDetail(query.error);
    return limited ? { status: "error", code: RATE_LIMITED, detail: limited } : { status: "error", code: errorCode(query.error) };
  }
  return query.data === undefined ? { status: "loading" } : { status: "ready", data: query.data };
}

export function reviewState(query: QueryView<WorkSummary[]>, connected: boolean): ReviewState {
  const state = readState(query, connected);
  return state.status === "idle" ? { status: "no_session" } : state.status === "ready" ? { status: "ready", items: state.data } : state;
}

export function stateTone(state: CompanyOverviewState): Tone {
  return state === "ambiguous_identity" ? "warning" : state === "financially_covered" || state === "procurement_covered" ? "info" : "neutral";
}

const count = (value: number, one: string, many: string) => `${new Intl.NumberFormat("es-CO").format(value)} ${value === 1 ? one : many}`;

export function procurementAmbiguous(result: CompanyProcurement): boolean {
  return result.identity_resolution === "ambiguous" || result.identity_resolution === "partially_ambiguous";
}

function reviewAction(reviews: ReviewState): NonNullable<OverviewSection["action"]> {
  return reviews.status === "ready" && reviews.items.length ? { id: "reopen_review", label: "Reabrir revisión" } : { id: "start_review", label: "Iniciar revisión" };
}

export function candidateOverview(input: {
  candidate: CompanyCandidate;
  lookup: ReadState<Lookup>;
  procurement: ReadState<CompanyProcurement>;
  year: number;
  reviews: ReviewState;
}): CompanyOverview {
  const { candidate, lookup, procurement, year, reviews } = input;
  const result = procurement.status === "ready" ? procurement.data : null;
  const ambiguous = candidate.literal_name_conflict || Boolean(result && procurementAmbiguous(result));
  const covered = result?.outcome === "matched_contracts";
  const state: CompanyOverviewState = ambiguous ? "ambiguous_identity" : covered ? "procurement_covered" : "directory_only";
  const established = [`Observación del directorio ${candidate.source_ids.join(" · ")} con NIT ${candidate.identifier_masked} (${candidate.identifier_scheme}); no es una identidad canónica.`];
  if (lookup.status === "ready") established.push(`${count(lookup.data.observations.length, "observación", "observaciones")} de Supersociedades para el NIT validado por el servidor.`);
  if (result?.counts && result.counts.matched_records > 0) established.push(`${count(result.counts.matched_records, "registro de contrato vinculado", "registros de contrato vinculados")} por NIT exacto en ${year}.`);

  const sections: OverviewSection[] = [];
  sections.push(candidate.literal_name_conflict
    ? { id: "identity", title: "Identidad", status: "Ambigua", tone: "warning", detail: "La fuente registra varios nombres para este NIT. Ningún nombre se fusiona; la identidad debe resolverse en una revisión.", action: reviewAction(reviews) }
    : { id: "identity", title: "Identidad", status: "Observación del directorio", tone: "info", detail: `NIT ${candidate.identifier_masked} · ${candidate.observation_count} observaciones · años fuente ${candidate.source_years.join(", ") || "no declarados"}. Un registro de directorio no confirma existencia vigente ni cumplimiento.` });

  sections.push(lookup.status === "ready"
    ? { id: "supersociedades", title: "Observaciones Supersociedades", status: lookup.data.observations.length ? count(lookup.data.observations.length, "observación", "observaciones") : "Sin observaciones en la consulta", tone: lookup.data.observations.length ? "info" : "neutral", detail: lookup.data.observations.length ? "Nombre, año, CIIU y domicilio publicados; no incluyen estados financieros." : "La consulta no devolvió filas. No demuestra inexistencia de la empresa." }
    : lookup.status === "error"
      ? { id: "supersociedades", title: "Observaciones Supersociedades", status: "No disponible en esta consulta", tone: "warning", detail: lookup.detail ?? `La lectura no se validó (${lookup.code}). No equivale a ausencia de registros.`, action: { id: "retry_supersociedades", label: "Reintentar consulta" } }
      : { id: "supersociedades", title: "Observaciones Supersociedades", status: lookup.status === "loading" ? "Consultando…" : "No consultada", tone: "neutral", detail: "Consulta la publicación de Supersociedades por el NIT del candidato; no cambia la identidad seleccionada.", ...(lookup.status === "idle" ? { action: { id: "consult_supersociedades" as const, label: "Consultar Supersociedades" } } : {}) });

  sections.push({
    id: "financials", title: "Finanzas", status: "Sin evidencia financiera", tone: "neutral",
    detail: "Ni el directorio ni la consulta de Supersociedades aportan estados financieros comparables para esta observación. No se muestran cifras; los valores de contratos no son ingresos.",
    action: reviews.status === "ready" && reviews.items.length ? { id: "request_documents", label: "Solicitar estados financieros" } : { id: "start_review", label: "Iniciar revisión para solicitar documentos" },
  });

  if (procurement.status === "ready") {
    const data = procurement.data;
    const value = data.registered_value;
    const matched = data.counts?.matched_records ?? 0;
    const detail = data.outcome === "matched_contracts"
      ? `${count(matched, "registro vinculado", "registros vinculados")} firmados en ${year}. ${value.status === "computed" && value.amount ? `Valor registrado de contratos: ${formatCop(value.amount)} (no son pagos ni ingresos).` : "Valor registrado retenido: la cohorte no es verificable completa."}`
      : data.outcome === "no_matched_contracts_in_cohort"
        ? `Ningún contrato firmado en ${year} se vincula por NIT exacto. No prueba ausencia de relación comercial.`
        : data.outcome === "no_provider_code"
          ? "El registro de proveedores SECOP II no tiene un código para el NIT base exacto; no se intentó unir por nombre."
          : data.outcome === "ambiguous_identity"
            ? "Los códigos de proveedor también figuran con otro identificador; quedan sin resolver y no se suman."
            : "El NIT base tiene más códigos de proveedor que el límite revisado; la unión no se ejecutó.";
    sections.push({
      id: "procurement", title: "Contratación pública (SECOP II)", status: outcomeLabels[data.outcome],
      tone: data.outcome === "matched_contracts" && !procurementAmbiguous(data) ? "info" : data.outcome === "matched_contracts" || data.outcome === "no_matched_contracts_in_cohort" || data.outcome === "no_provider_code" ? "neutral" : "warning",
      detail: procurementAmbiguous(data) && data.outcome === "matched_contracts" ? `${detail} Algunos códigos quedan sin resolver por compartir identificador.` : detail,
      action: ambiguous ? reviewAction(reviews) : { id: "change_cohort", label: "Consultar otro año" },
    });
  } else if (procurement.status === "error") {
    sections.push({ id: "procurement", title: "Contratación pública (SECOP II)", status: "No disponible en esta consulta", tone: "warning", detail: procurement.detail ?? `La lectura no se completó o no se verificó (${procurement.code}). Un error no equivale a cero contratos.`, action: { id: "retry_procurement", label: "Reintentar consulta" } });
  } else {
    sections.push({ id: "procurement", title: "Contratación pública (SECOP II)", status: procurement.status === "loading" ? "Consultando…" : "No consultada", tone: "neutral", detail: "Unión exacta NIT base -> código de proveedor -> contrato, con recibos de partición. Sin consulta no hay conteos.", ...(procurement.status === "idle" ? { action: { id: "consult_procurement" as const, label: `Consultar contratos de ${year}` } } : {}) });
  }

  sections.push({ id: "lists", title: "Listas OFAC y revisión manual de la ONU", status: "No consultadas en este resumen", tone: "neutral", detail: "La verificación de nombres es independiente y no produce una autorización general. PEP, procesos judiciales, disciplinarios y fiscales no están conectados.", action: { id: "screen_lists", label: "Verificar listas" } });

  sections.push(reviews.status === "ready"
    ? reviews.items.length
      ? { id: "review", title: "Revisión de relación", status: count(reviews.items.length, "revisión", "revisiones"), tone: "info", detail: `Última: ${reviews.items[0]!.title} · ${labels[reviews.items[0]!.status] ?? reviews.items[0]!.status} · revisión ${reviews.items[0]!.revision}. Reabrir conserva la decisión anterior en el historial.`, action: { id: "reopen_review", label: "Reabrir revisión" } }
      : { id: "review", title: "Revisión de relación", status: "Sin revisión guardada", tone: "neutral", detail: "Ningún caso del espacio usa esta observación exacta del directorio.", action: { id: "start_review", label: "Iniciar revisión" } }
    : reviews.status === "error"
      ? { id: "review", title: "Revisión de relación", status: "No verificada", tone: "warning", detail: `No se pudieron consultar las revisiones (${reviews.code}).`, action: { id: "retry_reviews", label: "Reintentar" } }
      : { id: "review", title: "Revisión de relación", status: reviews.status === "loading" ? "Consultando…" : "Requiere acceso privado", tone: "neutral", detail: "Las revisiones y solicitudes de documentos viven en el espacio privado del cliente.", action: { id: "start_review", label: "Abrir revisión" } });

  const headline = state === "ambiguous_identity"
    ? "Identidad ambigua: no se fusionan nombres ni se suman contratos sin resolver."
    : state === "procurement_covered"
      ? `Contratación pública vinculada por NIT exacto en ${year}; finanzas y listas siguen sin evidencia en este resumen.`
      : "Solo directorio: identidad de fuente sin dossier financiero ni contratación vinculada.";
  return { state, headline, established, sections };
}

/**
 * The promoted P15 entity: financial facts and graph edges come from the
 * Company 360 lane. Reviews and the receipt-backed join bind to an accepted
 * directory observation instead, so those sections point there explicitly.
 */
export function promotedOverview(input: { verifiedIdentifier: boolean; financialYears: number[]; relationships: number; counterparties: number }): CompanyOverview {
  const { verifiedIdentifier, financialYears, relationships, counterparties } = input;
  const state: CompanyOverviewState = !verifiedIdentifier ? "ambiguous_identity" : financialYears.length ? "financially_covered" : relationships ? "procurement_covered" : "identity_only";
  const established = [verifiedIdentifier ? "Entidad promovida con un identificador verificado en el índice; no valida por sí sola un enlace entre fuentes." : "Entidad promovida sin identificador verificado; no se une por nombre."];
  if (financialYears.length) established.push(`Observaciones financieras de Supersociedades para ${financialYears.length === 1 ? "el año" : "los años"} ${financialYears.join(", ")} (unidad y escala sin verificar).`);
  if (relationships) established.push(`${count(relationships, "relación", "relaciones")} de contratación con ${count(counterparties, "contraparte", "contrapartes")} en la ventana promovida.`);
  const sections: OverviewSection[] = [
    verifiedIdentifier
      ? { id: "identity", title: "Identidad", status: "Identificador verificado en el índice", tone: "info", detail: "La revisión y la unión con recibos se vinculan a una observación del directorio aceptado con el mismo NIT." }
      : { id: "identity", title: "Identidad", status: "Sin identificador verificado", tone: "warning", detail: "No se debe unir por nombre. Elige la observación exacta del directorio para revisar la identidad.", action: { id: "choose_directory_observation", label: "Elegir observación del directorio" } },
    financialYears.length
      ? { id: "financials", title: "Finanzas", status: count(financialYears.length, "año observado", "años observados"), tone: "info", detail: "Valores numéricos retenidos con su recibo; no se presentan como pesos ni se calcula un cambio comparable.", action: { id: "open_financials", label: "Ver finanzas" } }
      : { id: "financials", title: "Finanzas", status: "Sin perfil financiero promovido", tone: "neutral", detail: "No se recibió un perfil de Supersociedades; no prueba que no exista un registro oficial. No se muestran cifras.", action: { id: "choose_directory_observation", label: "Solicitar documentos desde una revisión" } },
    relationships
      ? { id: "procurement", title: "Contratación pública (SECOP II)", status: count(relationships, "relación promovida", "relaciones promovidas"), tone: "info", detail: "Aristas del grafo promovido por NIT exacto y código de proveedor. El valor registrado y los recibos de no vinculados se consultan en la observación del directorio.", action: { id: "open_procurement", label: "Ver contratación" } }
      : { id: "procurement", title: "Contratación pública (SECOP II)", status: "No observada en la ventana promovida", tone: "neutral", detail: "La ausencia en la ventana materializada no prueba ausencia de contratación. Consulta la unión con recibos desde la observación del directorio.", action: { id: "choose_directory_observation", label: "Elegir observación del directorio" } },
    { id: "lists", title: "Listas OFAC y revisión manual de la ONU", status: "No consultadas en este resumen", tone: "neutral", detail: "La verificación de nombres es independiente y no produce una autorización general.", action: { id: "screen_lists", label: "Verificar listas" } },
    { id: "review", title: "Revisión de relación", status: "Requiere la observación del directorio", tone: "neutral", detail: "Una revisión se guarda sobre una observación exacta del directorio para poder reabrirla y solicitar documentos.", action: { id: "choose_directory_observation", label: "Iniciar o reabrir desde el directorio" } },
  ];
  const headline = state === "ambiguous_identity"
    ? "Identidad promovida sin identificador verificado: no se fusionan nombres."
    : state === "financially_covered"
      ? "Con observaciones financieras promovidas; sin moneda ni escala verificadas, no es un dossier financiero comparable."
      : state === "procurement_covered"
        ? "Con relaciones de contratación promovidas; sin perfil financiero promovido."
        : "Solo identidad promovida: sin finanzas ni relaciones observadas en la ventana.";
  return { state, headline, established, sections };
}
