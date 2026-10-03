import { z } from "zod";
import type { EvidenceRef } from "./models";
import type { Work } from "./workflows";

type Check = Work["content"]["checks"][number];
type Evidence = Work["evidence"][number];
type Task = Work["content"]["tasks"][number];

/** A candidate finding is a source observation awaiting human review, never an identity. */
export type Finding = { check: Check; evidence: Evidence[]; escalation: Task | null; pending: boolean };
export type FindingAction = { id: "review" | "escalate" | "resolve" | "approve" | "current"; label: string; available: boolean; reason: string };

// Producer payloads are read defensively: unknown or missing fields are shown as unknown.
const screeningSchema = z.object({
  subject_name: z.string().optional(),
  check: z.object({
    source_id: z.string(),
    status: z.string(),
    candidates: z.array(z.object({ listing_id: z.string(), name: z.string(), matched_name: z.string().optional(), method: z.string().optional() })).max(100),
    not_checked: z.array(z.string()).optional(),
    list_version: z.string().nullable().optional(),
    checked_at: z.string().nullable().optional(),
    evidence: z.array(z.object({ source_url: z.string().optional() })).optional(),
  }),
});
const subjectSchema = z.object({ name: z.string(), identifier_masked: z.string().optional(), identifier_scheme: z.string().optional(), check_digit_status: z.string().optional() });

export function findingsOf(work: Work): Finding[] {
  return work.content.checks.filter(check => check.outcome === "candidate_finding").map(check => ({
    check,
    evidence: work.evidence.filter(item => check.evidence_ids.includes(item.evidence_id)),
    // The one non-cancelled, non-superseded managed task governs this check's review.
    escalation: work.content.tasks.find(task => task.escalation?.basis.check_id === check.check_id && task.status !== "cancelled" && task.escalation.superseded_by === null) ?? null,
    pending: check.review !== "accepted" && check.review !== "rejected_match",
  }));
}

export function selectedFinding(findings: Finding[], checkId: string | undefined) {
  return findings.find(item => item.check.check_id === checkId) ?? findings.find(item => item.pending) ?? findings[0] ?? null;
}

export function screeningDetail(evidence: Evidence) {
  if (evidence.kind !== "screening") return null;
  const parsed = screeningSchema.safeParse(evidence.payload);
  return parsed.success ? parsed.data : null;
}

/** The single explicitly selected directory subject of the case, as retained. */
export function findingSubject(work: Work) {
  const subjects = work.evidence.filter(item => item.kind === "directory");
  if (subjects.length !== 1) return null;
  const parsed = subjectSchema.safeParse(subjects[0]!.payload);
  return parsed.success ? { ...parsed.data, source_identity: subjects[0]!.source_identity, source_revision: subjects[0]!.source_revision } : null;
}

function httpsUrl(value: string | undefined) {
  try { return value && new URL(value).protocol === "https:" ? value : null; } catch { return null; }
}

/** Retained case evidence in the shared inspector contract; all of it is tenant-private. */
export function findingEvidenceRefs(work: Work, finding: Finding): EvidenceRef[] {
  return finding.evidence.map(item => ({
    evidence_id: item.evidence_id,
    evidence_type: item.kind,
    object_id: `${work.case_id}:${work.revision}`,
    source_revision_id: item.source_revision,
    label: `${item.source_identity} · ${item.complete ? "captura completa en su alcance" : "captura acotada"}`,
    access_class: "TENANT_PRIVATE",
    as_of: item.observed_at,
    uri: httpsUrl(screeningDetail(item)?.check.evidence?.[0]?.source_url),
  }));
}

/** Supported next steps with the authority each one actually requires. */
export function findingActions(work: Work, finding: Finding, scope: { actor: string; permissions: string[]; current: boolean }): FindingAction[] {
  const can = (permission: string) => scope.permissions.includes("*") || scope.permissions.includes(permission);
  const policyPinned = work.kind === "relationship" && work.evidence.some(item => item.kind === "policy");
  const open = finding.escalation?.status === "open" ? finding.escalation : null;
  const historical = "Esta es una revisión histórica; abre la revisión actual para actuar.";
  return [
    ...(scope.current ? [] : [{ id: "current" as const, label: "Abrir la revisión actual del caso", available: true, reason: "El hallazgo puede haber cambiado en una revisión posterior." }]),
    { id: "review", label: "Registrar aceptación o descarte de la coincidencia en el caso", available: scope.current && can("case:write") && !open, reason: !scope.current ? historical : !can("case:write") ? "Requiere permiso de escritura en casos." : open ? "Una revisión escalada abierta gobierna esta verificación; se resuelve desde su tarea." : "Se guarda como una nueva revisión del caso con recibo y razón." },
    { id: "escalate", label: "Escalar a un revisor con plazo", available: scope.current && can("case:write") && policyPinned && !finding.escalation, reason: !scope.current ? historical : !policyPinned ? "Solo las verificaciones de una política publicada fijada en una revisión de relación pueden escalarse." : finding.escalation ? "Ya existe una tarea de revisión que gobierna esta verificación." : !can("case:write") ? "Requiere permiso de escritura en casos." : "La tarea conserva la base exacta y aparece en la cola del revisor asignado." },
    ...(open ? [{ id: "resolve" as const, label: "Resolver la revisión escalada", available: scope.current && open.owner === scope.actor && can("case:review"), reason: open.owner !== scope.actor ? `Asignada a ${open.owner}; solo esa persona puede resolverla.` : !can("case:review") ? "Requiere permiso de revisión vigente." : "Registra aceptación, descarte o falta de información con recibo." }] : []),
    { id: "approve", label: "Decidir el caso", available: false, reason: "Un hallazgo no decide el caso. La aprobación exige evidencia obligatoria vigente y un revisor independiente con permiso de revisión, en el editor del caso." },
  ];
}
