import { canonicalJson } from "./opportunities";
import { initialContent, labels, type CreateDraft, type Work, type WorkContent } from "./workflows";

// S46 side-by-side view over one retained shortlist revision. Customer records stay
// declarations; a missing value is "Sin dato", never zero, and incompatible
// quotation bases are never ranked.
type Shortlist = NonNullable<WorkContent["shortlist"]>;
export type Candidate = Shortlist["candidates"][number];
type Quote = NonNullable<Candidate["quote"]>;
export type CellTone = "known" | "declared" | "missing" | "warning";
export type Cell = { text: string; detail?: string; tone: CellTone };
export type ComparisonColumn = { evidenceId: string; name: string; identifier: string; sources: string; years: string; nameConflict: boolean; observedAt: string; candidate: Candidate; selected: boolean };
export type ComparisonRow = { key: string; label: string; cells: Cell[] };
export type Readiness = { comparable: boolean; reasons: string[]; ranking: { evidence_id: string; total: string; unit_price: string }[] } | null;
export type Attribution = { actor: string; revision: number; at: string } | "before_window";

const missing = (detail?: string): Cell => ({ text: "Sin dato", tone: "missing", ...(detail ? { detail } : {}) });
export const reasonLabels: Record<string, string> = { AT_LEAST_TWO_QUOTES_REQUIRED: "se necesitan al menos dos cotizaciones", QUOTE_MISSING: "al menos un candidato no tiene cotización", QUOTE_OUTSIDE_VALIDITY: "hay cotizaciones fuera de vigencia en la fecha de corte", QUOTE_BASES_INCOMPATIBLE: "las bases de moneda, cantidad, unidad, impuestos o entrega difieren" };

export function comparisonColumns(work: Work): ComparisonColumn[] {
  const shortlist = work.content.shortlist;
  if (work.kind !== "shortlist" || !shortlist) throw new Error("SHORTLIST_REQUIRED");
  return shortlist.candidates.map(candidate => {
    const source = work.evidence.find(item => item.evidence_id === candidate.evidence_id && item.kind === "directory");
    const payload = source?.payload ?? {};
    const list = (value: unknown) => Array.isArray(value) ? value.map(String).join(", ") : "";
    return { evidenceId: candidate.evidence_id, name: String(payload.name ?? source?.source_identity ?? candidate.evidence_id), identifier: typeof payload.identifier_masked === "string" ? payload.identifier_masked : "", sources: list(payload.source_ids), years: list(payload.source_years), nameConflict: payload.literal_name_conflict === true, observedAt: source?.observed_at ?? "", candidate, selected: shortlist.selected_id === candidate.evidence_id };
  });
}
export function normalizeDecimal(value: string) {
  const match = /^(\d+)(?:\.(\d+))?$/.exec(value.trim());
  if (!match) return value.trim();
  const whole = match[1]!.replace(/^0+(?=\d)/, ""), fraction = (match[2] ?? "").replace(/0+$/, "");
  return fraction ? `${whole}.${fraction}` : whole;
}
/** Exact basis identity, as the server compares it: no FX, unit conversion or inferred freight. */
export function quoteBasis(quote: Quote) {
  return canonicalJson([quote.currency.trim(), normalizeDecimal(quote.quantity), quote.unit.trim(), quote.tax_basis.trim(), quote.delivery_basis.trim(), quote.incoterm.trim()]);
}
export function basisLabels(columns: ComparisonColumn[]) {
  const labels = new Map<string, string>();
  for (const column of columns) if (column.candidate.quote) { const basis = quoteBasis(column.candidate.quote); if (!labels.has(basis)) labels.set(basis, `Base ${String.fromCharCode(65 + labels.size)}`); }
  return labels;
}
/** Newest-first retained revisions; returns who last changed each candidate's assessment. */
export function attributeAssessments(revisions: Work[]): Map<string, Attribution> {
  const result = new Map<string, Attribution>();
  const newest = revisions[0]?.content.shortlist?.candidates ?? [];
  for (const candidate of newest) {
    const find = (work: Work | undefined) => work?.content.shortlist?.candidates.find(item => item.evidence_id === candidate.evidence_id);
    let found: Attribution = "before_window";
    for (let index = 0; index < revisions.length; index++) {
      const work = revisions[index]!, older = revisions[index + 1], current = find(work), prior = find(older);
      if (!older ? work.revision === 1 : !prior || canonicalJson(prior) !== canonicalJson(current)) { found = { actor: work.updated_by, revision: work.revision, at: work.updated_at }; break; }
    }
    result.set(candidate.evidence_id, found);
  }
  return result;
}
function quoteText(quote: Quote) { return `${quote.currency} ${quote.total}`; }
export function comparisonRows(work: Work, columns: ComparisonColumn[], readiness: Readiness, reviewers: Map<string, Attribution> | null): ComparisonRow[] {
  const asOf = work.content.scope.as_of, bases = basisLabels(columns);
  const rank = new Map(readiness?.comparable ? readiness.ranking.map((row, index) => [row.evidence_id, { position: index + 1, ...row }]) : []);
  const row = (key: string, label: string, cell: (column: ComparisonColumn) => Cell): ComparisonRow => ({ key, label, cells: columns.map(cell) });
  return [
    row("identity", "Identidad fuente", ({ candidate, name, identifier, sources, years, nameConflict }) => ({ text: labels[candidate.identity] ?? candidate.identity, tone: candidate.identity === "corroborated" ? "known" : candidate.identity === "disputed" ? "warning" : "declared", detail: [`${name}${identifier ? ` · NIT ${identifier}` : ""}`, sources ? `Fuentes: ${sources}${years ? ` (${years})` : ""}` : "", nameConflict ? "Otra razón social usa el mismo NIT base." : "", candidate.identity_receipt ? `Corroboración: ${candidate.identity_receipt}` : ""].filter(Boolean).join(" · ") })),
    row("legal_status", "Estado legal", ({ candidate }) => candidate.identity_receipt ? { text: "Ver corroboración registrada", detail: candidate.identity_receipt, tone: "declared" } : missing("El directorio fuente no publica un estado legal; no se infiere.")),
    row("site", "Sitio operativo", ({ candidate }) => candidate.operating_site ? { text: candidate.operating_site, tone: "declared" } : missing()),
    row("capability", "Evidencia del producto ofrecido", ({ candidate }) => candidate.capability ? { text: candidate.capability, detail: `Recibo: ${candidate.capability_receipt}`, tone: "declared" } : missing("Registra una tarea para solicitarla; no se genera una capacidad.")),
    row("certificate", "Certificado: alcance y vigencia", ({ candidate }) => candidate.certificate_scope ? { text: candidate.certificate_scope, detail: `Titular: ${candidate.certificate_holder} · vence ${candidate.certificate_expiry ?? "sin fecha"} · recibo: ${candidate.certificate_receipt}`, tone: candidate.certificate_expiry && candidate.certificate_expiry < asOf ? "warning" : "declared" } : missing()),
    row("delivery", "Evidencia de entrega", ({ candidate }) => candidate.delivery_evidence ? { text: candidate.delivery_evidence, tone: "declared" } : missing()),
    row("quote", "Cotización aportada por el cliente", ({ candidate }) => candidate.quote ? { text: quoteText(candidate.quote), detail: `Recibo: ${candidate.quote.receipt}`, tone: "declared" } : { text: "Sin cotización", detail: "La ausencia de precio no equivale a cero.", tone: "missing" }),
    row("basis", "Moneda, impuestos, cantidad y unidad", ({ candidate }) => candidate.quote ? { text: `${candidate.quote.currency} · ${candidate.quote.tax_basis}`, detail: `${candidate.quote.quantity} ${candidate.quote.unit}`, tone: "declared" } : missing()),
    row("delivery_basis", "Base de entrega e Incoterm", ({ candidate }) => candidate.quote ? { text: candidate.quote.delivery_basis, detail: `Incoterm: ${candidate.quote.incoterm}`, tone: "declared" } : missing()),
    row("validity", "Vigencia de la cotización", ({ candidate }) => candidate.quote ? { text: `${candidate.quote.quoted_on} a ${candidate.quote.valid_until}`, tone: candidate.quote.quoted_on <= asOf && asOf <= candidate.quote.valid_until ? "declared" : "warning", ...(candidate.quote.quoted_on <= asOf && asOf <= candidate.quote.valid_until ? {} : { detail: `Fuera de vigencia en la fecha de corte ${asOf}.` }) } : missing()),
    row("comparability", "Comparabilidad", ({ candidate, evidenceId }) => {
      const ranked = rank.get(evidenceId);
      if (ranked) return { text: `Posición ${ranked.position} de ${rank.size} por valor total`, detail: `Por unidad: ${candidate.quote?.currency} ${ranked.unit_price} por ${candidate.quote?.unit}`, tone: "known" };
      const reasons = readiness ? readiness.reasons.map(reason => reasonLabels[reason] ?? reason).join("; ") : "comprobación no disponible";
      return candidate.quote ? { text: `${bases.get(quoteBasis(candidate.quote))} · sin orden`, detail: `No se ordena: ${reasons}.`, tone: "warning" } : { text: "Sin orden", detail: "Sin cotización no hay comparación.", tone: "missing" };
    }),
    row("unknowns", "Información desconocida", ({ candidate }) => candidate.unknowns ? { text: candidate.unknowns, tone: "warning" } : missing("No se registraron desconocidos; eso no prueba que no existan.")),
    row("reviewer", "Evaluación registrada por", ({ evidenceId }) => {
      const value = reviewers?.get(evidenceId);
      if (!reviewers) return missing("Historial de revisiones no consultado.");
      if (!value) return missing();
      return value === "before_window" ? { text: "Antes de las revisiones consultadas", tone: "missing" } : { text: value.actor, detail: `Revisión ${value.revision} · ${new Date(value.at).toLocaleString("es-CO")}`, tone: "known" };
    }),
  ];
}

/**
 * Relationship-review handoff: only the selected candidate's source identity and its own
 * customer quotation; other candidates and their private quotations never leave the list.
 */
export function relationshipHandoff(work: Work, actor: string, today: string): CreateDraft & { content: WorkContent } {
  const shortlist = work.content.shortlist;
  if (work.kind !== "shortlist" || !shortlist || shortlist.status !== "selected" || !shortlist.selected_id) throw new Error("SHORTLIST_SELECTION_REQUIRED");
  const selected = shortlist.candidates.find(item => item.evidence_id === shortlist.selected_id);
  const source = work.evidence.find(item => item.evidence_id === shortlist.selected_id && item.kind === "directory");
  if (!selected || !source || !/^company-candidate-[a-f0-9]{64}$/.test(source.source_identity)) throw new Error("SHORTLIST_SELECTION_INVALID");
  const name = String(source.payload.name ?? "el proveedor seleccionado").slice(0, 300), scope = work.content.scope, quote = selected.quote;
  const content = initialContent(actor);
  content.scope = { ...content.scope, question: `Revisar la relación propuesta con ${name}`.slice(0, 1000), jurisdiction: scope.jurisdiction, relationship: "Proveedor seleccionado para suministro", activity: (scope.activity || scope.question).slice(0, 300), geography: scope.geography, as_of: today, offering_kind: scope.offering_kind, specification: scope.specification };
  content.note = [
    `Origen: lista de proveedores «${work.title}» (${work.case_id}, revisión ${work.revision}). Seleccionar el proveedor no aprueba la relación.`,
    quote ? `Cotización aportada por el cliente para este proveedor: ${quote.currency} ${quote.total} por ${quote.quantity} ${quote.unit}; impuestos: ${quote.tax_basis}; entrega: ${quote.delivery_basis}; Incoterm: ${quote.incoterm}; vigencia ${quote.quoted_on} a ${quote.valid_until}; recibo: ${quote.receipt}.` : "Sin cotización registrada para este proveedor.",
  ].join("\n").slice(0, 4000);
  return { kind: "relationship", candidateIds: [source.source_identity], title: `Revisión de relación · ${name}`.slice(0, 200), content };
}
