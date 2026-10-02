import { canonicalHash, opportunityEvidenceSchema } from "./opportunities";
import { privateCaseRequest } from "./private-cases";
import { mutateWork, type Work, type WorkActor } from "./workflows";
import { assessmentViewSchema, recordCommercialSchema, type CommercialCitation } from "./commercial-assessment-schema";
export { recordCommercialSchema } from "./commercial-assessment-schema";
export const assessmentLabels = { current_human_assessment: "Evaluación humana vinculada al alcance vigente", scope_changed: "Cambió el alcance; requiere nueva evaluación", evidence_changed: "Cambió la evidencia o su revisión", evidence_unavailable: "Evidencia no disponible para interpretación actual", expired: "Certificado vencido", not_yet_valid: "Vigencia futura", issuer_only: "Acreditación del emisor; no certifica al proveedor", unknown: "Falta información", contradicted: "Evidencia contraria registrada" };
export const conclusionLabels = { supported: "Sustentado según el analista", contradicted: "Contradicho según el analista", unknown: "Sin determinar" };
export async function readCommercialAssessments(token: string, work: Work) {
  const value = assessmentViewSchema.parse(await privateCaseRequest(token, `/v1/workflows/${work.case_id}/commercial-assessments?revision=${work.revision}`));
  const saved = work.content.commercial_assessments ?? [];
  if (value.tenant_id !== work.tenant_id || value.case_id !== work.case_id || value.revision !== work.revision || value.work_sha256 !== work.sha256 || value.items.length !== saved.length) throw new Error("COMMERCIAL_VIEW_SCOPE_INVALID");
  const ids = new Set<string>();
  for (const item of value.items) {
    const record = saved.find(s => s.assessment_id === item.assessment_id);
    if (!record || ids.has(item.assessment_id) || record.sha256 !== item.assessment_sha256) throw new Error("COMMERCIAL_VIEW_SCOPE_INVALID");
    ids.add(item.assessment_id);
    const { sha256, ...raw } = record;
    if (await canonicalHash(raw) !== sha256) throw new Error("COMMERCIAL_ASSESSMENT_HASH_INVALID");
    if (["scope_changed", "evidence_changed", "evidence_unavailable"].includes(item.status)) { if (item.quotes.length) throw new Error("COMMERCIAL_UNAVAILABLE_TEXT"); }
    else if (item.quotes.length !== record.citations.length) throw new Error("COMMERCIAL_QUOTE_BINDING_INVALID");
    for (const [index, quote] of item.quotes.entries()) if (await canonicalHash(quote) !== record.citations[index]?.quote_sha256) throw new Error("COMMERCIAL_QUOTE_BINDING_INVALID");
  }
  return value;
}
export function fitSources(work: Work) {
  return work.evidence.filter(e => e.kind === "procurement").flatMap(evidence => {
    const parsed = opportunityEvidenceSchema.safeParse(evidence.payload);
    if (!parsed.success) return [];
    const packet = parsed.data;
    return packet.snapshot.rows.filter(row => packet.intent.observation_ids.includes(row.observation_id)).map(row => ({ evidence, row }));
  });
}
export async function sourceCitation(work: Work, observation: string, start: number, end: number): Promise<{ citation: CommercialCitation; quote: string }> {
  const found = fitSources(work).find(item => item.row.observation_id === observation);
  if (!found || !Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end <= start || end - start > 2000 || end > Array.from(found.row.description).length) throw new Error("COMMERCIAL_CITATION_SPAN_INVALID");
  const quote = Array.from(found.row.description).slice(start, end).join("");
  return { citation: { kind: "source_text", evidence_id: found.evidence.evidence_id, evidence_sha256: found.evidence.sha256, observation_id: observation, field: "description", start, end, quote_sha256: await canonicalHash(quote) }, quote };
}
export async function recordCommercialAssessment(token: string, scope: WorkActor, work: Work, input: unknown, current: () => boolean) {
  const body = recordCommercialSchema.parse(input);
  if (body.expected_revision !== work.revision) throw new Error("COMMERCIAL_VIEW_SCOPE_INVALID");
  return mutateWork(token, scope, `commercial-assessment:${work.case_id}`, `/v1/workflows/${work.case_id}/commercial-assessments`, body, current);
}
