import { useEffect, useState } from "react";
import { getRouteApi, Link } from "@tanstack/react-router";
import { z } from "zod";
import { draftIdPattern } from "../case-links";
import { draftLabel, readDraft, workKinds, type DraftRecord } from "../drafts";
import type { CreateDraft } from "../workflows";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "../components/PrivateWorkspace";
import { SavedCasesWorkbench } from "../components/SavedCasesWorkbench";
import { WorkflowWorkspace } from "../components/WorkflowWorkspace";
import { EmptyState, ErrorState, LoadingState, PageIntro, Panel } from "../components/ui";

const route = getRouteApi("/drafts/$draftId");
const selectionSchema = z.strictObject({ kind: z.enum(workKinds), candidate_ids: z.array(z.string().regex(/^company-candidate-[a-f0-9]{64}$/)).max(10), opportunity_case_id: z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/).nullable(), market_query: z.string().max(120), market_family: z.string().max(80) });

/** Resume a draft after refresh, expired session or another device; the editor asks before restoring. */
export function DraftScreen() {
  const { draftId } = route.useParams();
  const { session } = usePrivateWorkspace();
  const [record, setRecord] = useState<DraftRecord | null | undefined>(undefined), [error, setError] = useState(""), [attempt, setAttempt] = useState(0);
  const tenant = session?.principal.tenant_id ?? "", actor = session?.principal.principal_id ?? "";
  const valid = draftIdPattern.test(draftId);
  useEffect(() => {
    let active = true; setRecord(undefined); setError("");
    if (session && valid) void readDraft(session.token, { tenant, actor }, draftId).then(value => { if (active) setRecord(value); }).catch(failure => { if (active) setError(failure instanceof Error ? failure.message : "DRAFT_READ_FAILED"); });
    return () => { active = false; };
  }, [draftId, tenant, actor, attempt, valid]); // Reload per draft, actor or retry.
  const intro = <PageIntro eyebrow="Borrador privado" title={record ? draftLabel(record.target) : "Borrador recuperable"} description="Solo tú puedes ver tus borradores. Restaurarlo no modifica ningún caso hasta que guardes." actions={<Link className="button button-secondary" to="/cases">Biblioteca y borradores</Link>} />;
  if (!valid) return <>{intro}<EmptyState title="Identificador no válido" detail="La dirección no corresponde a un borrador." /></>;
  if (!session) return <>{intro}<PrivateWorkspaceAccess /></>;
  if (error) return <>{intro}<ErrorState error={new Error(`No se pudo consultar el borrador (${error}). No significa que se haya perdido.`)} retry={() => setAttempt(value => value + 1)} /></>;
  if (record === undefined) return <>{intro}<LoadingState label="Consultando el borrador…" /></>;
  if (record === null) return <>{intro}<EmptyState title="Borrador no disponible" detail="Se descartó, venció o pertenece a otra persona." /></>;
  if (record.target.kind === "case_revision") return <>{intro}<Panel title="Borrador de un caso guardado" subtitle={`Preparado sobre la revisión ${record.base_revision}.`}><p>Abre el caso para comparar el borrador con la revisión actual y decidir si restaurarlo o descartarlo.</p><Link className="button button-primary" to="/cases/$caseId" params={{ caseId: record.target.case_id! }}>Abrir el caso</Link></Panel></>;
  if (record.target.form === "case_note") return <>{intro}<SavedCasesWorkbench /></>;
  const selection = selectionSchema.safeParse(record.payload.selection);
  if (!selection.success) return <>{intro}<EmptyState title="El borrador no coincide con un formulario vigente" detail="Descártalo desde la biblioteca; no se aplicará parcialmente." /></>;
  const value = selection.data;
  const draft: CreateDraft = { kind: value.kind, ...(value.candidate_ids.length ? { candidateIds: value.candidate_ids } : {}), ...(value.opportunity_case_id ? { opportunityCaseId: value.opportunity_case_id } : {}), marketQuery: value.market_query, marketFamily: value.market_family };
  return <>{intro}<WorkflowWorkspace showAccess={false} draft={draft} /></>;
}
