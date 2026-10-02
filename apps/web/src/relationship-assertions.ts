import { canonicalHash } from "./opportunities";
import { privateCaseRequest } from "./private-cases";
import { readDocument, type ExtractionView } from "./documents";
import { mutateWork, type Work, type WorkActor } from "./workflows";
import { recordRelationshipSchema, relationshipViewSchema, type RelationshipView } from "./relationship-schema";

export const relationLabels = {
  supplies_to: "Suministra a",
  operates_at: "Opera en sede declarada",
  participates_in: "Participa en proyecto declarado",
  uses_brand: "Usa marca declarada",
};
export const relationshipReviewLabels = {
  proposed: "Propuesta", accepted: "Aceptada por revisor", rejected: "Rechazada",
  disputed: "Disputada", withdrawn: "Retirada",
};
export const relationshipStateLabels = {
  current: "Respaldo disponible en el caso actual",
  assertion_changed: "Existe otra revisión de esta afirmación",
  scope_changed: "Cambió el alcance del caso",
  evidence_changed: "Cambió la evidencia o su revisión",
  evidence_unavailable: "Respaldo no disponible",
  withdrawn: "Retirada de uso",
};
export const relationshipDateLabels = {
  within_declared_interval: "Hoy dentro del intervalo declarado",
  outside_declared_interval: "Hoy fuera del intervalo declarado",
  unknown: "Vigencia actual desconocida",
};
function active(current: () => boolean) {
  if (!current()) throw new Error("WORK_SCOPE_CHANGED");
}
export async function readRelationships(token: string, work: Work, current: () => boolean): Promise<RelationshipView> {
  active(current);
  const view = relationshipViewSchema.parse(await privateCaseRequest(token,
    `/v1/workflows/${work.case_id}/relationships?revision=${work.revision}`));
  active(current);
  const saved = work.content.relationship_assertions ?? [];
  if (view.tenant_id !== work.tenant_id || view.case_id !== work.case_id ||
      view.revision !== work.revision || view.work_sha256 !== work.sha256 || view.items.length !== saved.length) {
    throw new Error("RELATIONSHIP_VIEW_INVALID");
  }
  const seen = new Set<string>();
  for (const item of view.items) {
    const record = saved.find(value => value.assertion_id === item.assertion_id);
    if (!record || seen.has(item.assertion_id) || item.assertion_sha256 !== record.sha256) throw new Error("RELATIONSHIP_VIEW_INVALID");
    seen.add(item.assertion_id);
    const { sha256, ...raw } = record;
    if (await canonicalHash(raw) !== sha256) throw new Error("RELATIONSHIP_HASH_INVALID");
    active(current);
    if (item.evidence_state !== "current") {
      if (item.source_label !== null || item.target_label !== null || item.quotes.length) throw new Error("RELATIONSHIP_UNAVAILABLE_TEXT");
      continue;
    }
    if (item.source_label === null || item.target_label === null || item.quotes.length !== record.citations.length) throw new Error("RELATIONSHIP_TEXT_BINDING_INVALID");
    for (const [label, endpoint] of [[item.source_label, record.source], [item.target_label, record.target]] as const) {
      if (await canonicalHash(label) !== endpoint.label_sha256) throw new Error("RELATIONSHIP_TEXT_BINDING_INVALID");
      active(current);
    }
    for (const [index, quote] of item.quotes.entries()) {
      if (await canonicalHash(quote) !== record.citations[index]?.quote_sha256) throw new Error("RELATIONSHIP_TEXT_BINDING_INVALID");
      active(current);
    }
  }
  return view;
}
export async function relationshipDocument(token: string, work: Work, item: ExtractionView, current: () => boolean) {
  active(current);
  const doc = await readDocument(token, work.tenant_id, item.extraction.document_id);
  active(current);
  if (doc.document.case_id !== work.case_id || item.extraction.case_id !== work.case_id ||
      doc.document.object.sha256 !== item.extraction.locator.object_sha256 || !doc.content_available ||
      doc.document.quarantine !== "clean" || item.quote === null || item.value === null ||
      ["rejected", "needs_information"].includes(item.extraction.review)) throw new Error("COMMERCIAL_EVIDENCE_UNAVAILABLE");
  return {
    kind: "document_extraction" as const,
    extraction_id: item.extraction.extraction_id, extraction_revision: item.extraction.revision,
    extraction_sha256: item.extraction.sha256, document_id: doc.document.document_id,
    document_revision: doc.document.revision, document_sha256: doc.document.sha256,
  };
}
export function recordRelationship(token: string, scope: WorkActor, work: Work, input: unknown, current: () => boolean) {
  const body = recordRelationshipSchema.parse(input);
  if (body.expected_revision !== work.revision || body.expected_sha256 !== work.sha256) throw new Error("RELATIONSHIP_WORK_CHANGED");
  return mutateWork(token, scope, `relationship-record:${work.case_id}`, `/v1/workflows/${work.case_id}/relationships`, body, current);
}
export function reviewRelationship(token: string, scope: WorkActor, work: Work, assertionId: string,
  review: "accepted" | "rejected" | "disputed" | "withdrawn", rationale: string, current: () => boolean) {
  const item = work.content.relationship_assertions?.find(value => value.assertion_id === assertionId);
  if (!item || rationale.trim().length < 10) throw new Error("RELATIONSHIP_REVIEW_INVALID");
  const action = review === "withdrawn" ? "withdraw" : "review";
  return mutateWork(token, scope, `relationship-${action}:${work.case_id}:${assertionId}`,
    `/v1/workflows/${work.case_id}/relationships/${assertionId}/${action}`, {
      expected_revision: work.revision, expected_sha256: work.sha256,
      assertion_sha256: item.sha256, rationale: rationale.trim(), ...(review === "withdrawn" ? {} : { review }),
    }, current);
}
