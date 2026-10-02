import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { z } from "zod";
import { assessmentViewSchema, certificateDimensionSchema, type CommercialCitation, type CommercialAssessment } from "../commercial-assessment-schema";
import { assessmentLabels, conclusionLabels, fitSources, readCommercialAssessments, recordCommercialAssessment, sourceCitation } from "../commercial-assessments";
import { listExtractions, readDocument, type ExtractionView } from "../documents";
import { type Work } from "../workflows";
import { Panel } from "./ui";
import { WorkField } from "./WorkFields";

type Props = { work: Work; token: string; tenant: string; actor: string; disabled?: boolean; onSaved?: ((work: Work) => void) | undefined; onBusyChange?: (value: boolean) => void };
type Dimension = z.infer<typeof certificateDimensionSchema>;
const dimensions = ["holder", "activity", "site", "product"] as const;
const dimensionLabels = { holder: "Titular", activity: "Actividad", site: "Sede", product: "Producto o servicio" };
const coverageLabels = { unknown: "Sin determinar", within_scope: "Dentro del alcance según el analista", outside_scope: "Fuera del alcance según el analista" };
const emptyDimension = (): Dimension => ({ target: "", observed: "", coverage: "unknown", citation_indexes: [] });
const errors: Record<string, string> = {
  VERSION_CONFLICT: "El caso cambió. Abre la revisión actual antes de evaluar otra vez.",
  COMMERCIAL_EVIDENCE_CHANGED: "Cambió la revisión documental. Reabre el caso y selecciona la evidencia vigente.",
  CERTIFICATE_TEXT_SUPPORT_REQUIRED: "Los valores observados, emisor y fechas ISO deben aparecer literalmente en las citas elegidas. Si no pueden sustentarse, registra Sin determinar.",
  WORK_RECONCILE_PENDING_OPERATION: "Hay una operación pendiente. Usa Reconciliar guardado antes de enviar otra evaluación.",
};

export function AssessmentRecord({ record, item }: { record: CommercialAssessment; item: z.infer<typeof assessmentViewSchema>["items"][number] }) {
  return <section className="work-supplier"><h3>{record.requirement}</h3>
    <p>{assessmentLabels[item.status]}</p><p>{conclusionLabels[record.conclusion]} · {record.assessed_by} · {record.assessed_at}</p><p>{record.rationale}</p>
    {record.certificate ? <><p>{record.certificate.document_kind === "issuer_accreditation" ? "Acreditación del emisor; no certifica al proveedor" : "Certificado aportado del proveedor"} · emisor {record.certificate.issuer} · {record.certificate.valid_from ?? "Sin inicio"} — {record.certificate.valid_until ?? "Sin vencimiento"}</p>
      <details><summary>Alcance evaluado en esta revisión</summary><dl>{dimensions.map(key => { const value = record.certificate![key]; return <div key={key}><dt>{dimensionLabels[key]}</dt><dd>Objetivo: {value.target}<br />Declaración literal registrada: {value.observed || "Sin dato"}<br />{coverageLabels[value.coverage]} · citas {value.citation_indexes.length ? value.citation_indexes.map(index => index + 1).join(", ") : "ninguna"}</dd></div>; })}</dl><p>Estas son afirmaciones históricas del analista. La disponibilidad actual de su respaldo se indica por separado.</p></details>
    </> : null}
    {record.citations.map((citation, index) => <details key={index}><summary>Cita {index + 1} · {citation.locator ? `página ${citation.locator.page_number}` : "publicación seleccionada"} · {citation.processing === "analyst_transcription" ? "transcripción del analista" : citation.processing === "original_observation" ? "observación original" : "texto extraído"}</summary>{item.quotes[index] !== undefined ? <blockquote className="buyer-literal">{item.quotes[index]}</blockquote> : <p>Texto no disponible para interpretación actual.</p>}<p>Origen {citation.source_identity} · revisión {citation.source_revision}</p><p className="work-json">Archivo SHA-256 {citation.artifact_sha256}</p></details>)}
  </section>;
}

/** Keyed by full session and work revision at every caller; private quotes stay in memory. */
export function CommercialAssessmentPanel(props: Props) {
  const { work, token, tenant, actor, disabled = false, onSaved, onBusyChange } = props;
  const [view, setView] = useState<z.infer<typeof assessmentViewSchema> | null>(null);
  const [error, setError] = useState(""); const [readError, setReadError] = useState(false);
  const [attempt, setAttempt] = useState(0); const epoch = useRef(0); const locked = useRef(false);
  const [busy, setBusy] = useState(false);
  const [assessmentId, setAssessmentId] = useState<string>(() => crypto.randomUUID());
  const [requirement, setRequirement] = useState(""); const [rationale, setRationale] = useState("");
  const [conclusion, setConclusion] = useState<"supported" | "contradicted" | "unknown">("unknown");
  const [citations, setCitations] = useState<{ citation: CommercialCitation; quote: string }[]>([]);
  const [observation, setObservation] = useState(""); const [start, setStart] = useState("0"); const [end, setEnd] = useState("");
  const [extractions, setExtractions] = useState<ExtractionView[] | null>(null);
  const [candidateId, setCandidateId] = useState(""); const [issuer, setIssuer] = useState("");
  const [documentKind, setDocumentKind] = useState<"supplier_certificate" | "issuer_accreditation">("supplier_certificate");
  const [validFrom, setValidFrom] = useState(""); const [validUntil, setValidUntil] = useState("");
  const [dimension, setDimension] = useState<Record<typeof dimensions[number], Dimension>>({ holder: emptyDimension(), activity: emptyDimension(), site: emptyDimension(), product: emptyDimension() });
  const isFit = work.kind === "opportunity";
  useLayoutEffect(() => () => { epoch.current += 1; locked.current = false; }, []);
  useEffect(() => {
    let active = true; setView(null); setReadError(false); setError("");
    void readCommercialAssessments(token, work).then(value => { if (active) setView(value); }).catch(() => { if (active) { setReadError(true); setCitations([]); setExtractions(null); } });
    return () => { active = false; };
  }, [token, work, attempt]);
  const operate = async (action: (current: () => boolean) => Promise<void>) => {
    if (locked.current || disabled) return;
    const generation = epoch.current; const current = () => generation === epoch.current;
    locked.current = true; setBusy(true); onBusyChange?.(true); setError("");
    try { await action(current); } catch (failure) { if (current()) { const code = failure instanceof Error ? failure.message : "COMMERCIAL_OPERATION_FAILED"; setError(errors[code] ?? (/^[A-Z_0-9]+$/.test(code) ? code : "Revisa los campos y las citas seleccionadas.")); if (/UNAUTHORIZED|FORBIDDEN|PERMISSION|CREDENTIAL|AUTHENTICATION|VERSION_CONFLICT|COMMERCIAL_EVIDENCE_|DOCUMENT_|EXTRACTION_|CAPABILITY_|CERTIFICATE_NOT_CURRENT/.test(code)) { setView(null); setReadError(true); setCitations([]); setExtractions(null); } } }
    finally { if (current()) { locked.current = false; setBusy(false); onBusyChange?.(false); } }
  };
  const candidate = work.content.shortlist?.candidates.find(item => item.evidence_id === candidateId);
  const targets = { holder: String(work.evidence.find(item => item.evidence_id === candidateId)?.payload.name ?? ""), activity: work.content.scope.activity, site: candidate?.operating_site ?? "", product: work.content.scope.specification };
  const sources = isFit ? fitSources(work) : [];
  const source = sources.find(item => item.row.observation_id === observation);
  const quotePreview = source && Number.isInteger(Number(start)) && Number.isInteger(Number(end)) ? Array.from(source.row.description).slice(Number(start), Number(end)).join("") : "";
  const addDocument = (item: ExtractionView) => operate(async current => {
    const doc = await readDocument(token, tenant, item.extraction.document_id);
    if (!current()) return;
    if (doc.document.case_id !== work.case_id || doc.document.object.sha256 !== item.extraction.locator.object_sha256 || !doc.content_available || doc.document.quarantine !== "clean" || item.quote === null || ["rejected", "needs_information"].includes(item.extraction.review)) throw new Error("COMMERCIAL_EVIDENCE_UNAVAILABLE");
    const citation: CommercialCitation = { kind: "document_extraction", extraction_id: item.extraction.extraction_id, extraction_revision: item.extraction.revision, extraction_sha256: item.extraction.sha256, document_id: doc.document.document_id, document_revision: doc.document.revision, document_sha256: doc.document.sha256 };
    setCitations(prior => prior.length < 4 && !prior.some(value => JSON.stringify(value.citation) === JSON.stringify(citation)) ? [...prior, { citation, quote: item.quote! }] : prior);
  });
  return <Panel title={isFit ? "Ajuste con evidencia citada" : "Alcance de certificados por proveedor"} subtitle="Evaluación humana privada. Una cita respalda lo que se leyó; no autentica el documento ni aprueba capacidad, contratación o cumplimiento.">
    {readError ? <><p role="alert">No se pudo verificar el acceso y la evidencia actual. Se ocultan las interpretaciones y citas.</p><button type="button" className="button button-secondary" onClick={() => setAttempt(value => value + 1)}>Volver a verificar evaluaciones</button></> : !view ? <p role="status">Verificando revisiones y disponibilidad actual…</p> : <>
      {!view.items.length ? <p>No hay evaluaciones con citas en esta revisión. Las notas anteriores siguen siendo declaraciones sin vínculo verificable.</p> : view.items.map(item => <AssessmentRecord key={item.assessment_id} record={work.content.commercial_assessments!.find(value => value.assessment_id === item.assessment_id)!} item={item} />)}
      {onSaved ? <details><summary>Registrar evaluación con referencias exactas</summary><p>La evaluación conserva su autor, alcance y referencias en una nueva revisión y reabre la decisión. Si la oportunidad ya estaba calificada o en gestión, vuelve a Requiere información para revisar su calificación. Para reemplazar una evaluación elige su identificador; las revisiones anteriores no se alteran.</p>
        <form onSubmit={event => { event.preventDefault(); void operate(async current => { const saved = await recordCommercialAssessment(token, { tenant, actor }, work, { expected_revision: work.revision, assessment_id: assessmentId, kind: isFit ? "specification_fit" : "certificate_scope", candidate_evidence_id: isFit ? null : candidateId, requirement, conclusion, rationale, citations: citations.map(item => item.citation), certificate: isFit ? null : { document_kind: documentKind, issuer, valid_from: validFrom || null, valid_until: validUntil || null, ...Object.fromEntries(dimensions.map(key => [key, { ...dimension[key], target: targets[key] || "Sin dato en el alcance" }])) } }, current); if (current()) { onBusyChange?.(false); onSaved(saved); } }); }}><fieldset className="work-fieldset" disabled={disabled || busy}>
          <label className="work-field">Evaluación<select value={(work.content.commercial_assessments ?? []).some(item => item.assessment_id === assessmentId) ? assessmentId : "new"} onChange={event => setAssessmentId(event.target.value === "new" ? crypto.randomUUID() : event.target.value)}><option value="new">Nueva evaluación</option>{(work.content.commercial_assessments ?? []).map(item => <option key={item.assessment_id} value={item.assessment_id}>{item.requirement} · reemplazar</option>)}</select></label>
          <WorkField label="Requisito evaluado" value={requirement} onChange={setRequirement} required maxLength={1000} />
          {!isFit ? <><label className="work-field">Proveedor explícito<select required value={candidateId} onChange={event => setCandidateId(event.target.value)}><option value="">Elige un proveedor</option>{work.content.shortlist?.candidates.map(item => <option key={item.evidence_id} value={item.evidence_id}>{String(work.evidence.find(e => e.evidence_id === item.evidence_id)?.payload.name ?? item.evidence_id)}</option>)}</select></label><label className="work-field">Tipo de documento<select value={documentKind} onChange={event => setDocumentKind(event.target.value as typeof documentKind)}><option value="supplier_certificate">Certificado del proveedor</option><option value="issuer_accreditation">Acreditación del emisor</option></select></label><WorkField label="Emisor literal" value={issuer} onChange={setIssuer} required /><WorkField label="Vigente desde" type="date" value={validFrom} onChange={setValidFrom} /><WorkField label="Vigente hasta" type="date" value={validUntil} onChange={setValidUntil} /></> : null}
          {isFit ? <><label className="work-field">Publicación seleccionada<select value={observation} onChange={event => { setObservation(event.target.value); setStart("0"); setEnd(""); }}><option value="">Elige una observación</option>{sources.map(item => <option key={item.row.observation_id} value={item.row.observation_id}>{item.row.record_id} · {item.row.buyer_name}</option>)}</select></label>{source ? <><p className="buyer-literal">{source.row.description}</p><WorkField label="Inicio de la cita (desde 0)" type="number" value={start} onChange={setStart} /><WorkField label="Fin exclusivo de la cita" type="number" value={end} onChange={setEnd} /><p>Máximo 2000 caracteres Unicode; revisa el texto seleccionado.</p><blockquote className="buyer-literal">{quotePreview}</blockquote><button type="button" className="button button-secondary" disabled={citations.length >= 4 || !end} onClick={() => void operate(async current => { const selected = await sourceCitation(work, observation, Number(start), Number(end)); if (current()) setCitations(prior => prior.length < 4 && !prior.some(value => JSON.stringify(value.citation) === JSON.stringify(selected.citation)) ? [...prior, selected] : prior); })}>Añadir cita publicada</button></> : null}</> : null}
          <button type="button" className="button button-secondary" onClick={() => void operate(async current => { setExtractions(null); const items = await listExtractions(token, tenant, work.case_id); if (current()) setExtractions(items); })}>Consultar extractos documentales del caso</button>
          {extractions ? <div><p>Hasta 50 extractos actuales. Registra citas y revisa documentos desde la pestaña Documentos; no se aplica OCR ni validación automática del emisor.</p>{extractions.length ? extractions.map(item => <button key={item.extraction.extraction_id} type="button" className="work-list-item" disabled={citations.length >= 4 || item.quote === null || ["rejected", "needs_information"].includes(item.extraction.review)} onClick={() => void addDocument(item)}>{item.extraction.label} · página {item.extraction.locator.page_number} · revisión {item.extraction.revision}</button>) : <p>No hay extractos documentales visibles.</p>}</div> : null}
          {citations.map((item, index) => <div key={index} className="work-supplier"><strong>Cita {index + 1}</strong><blockquote className="buyer-literal">{item.quote}</blockquote><button type="button" className="button button-secondary" onClick={() => { setCitations(prior => prior.filter((_, i) => i !== index)); setDimension(prior => { const next = { ...prior }; for (const key of dimensions) next[key] = { ...prior[key], citation_indexes: [] }; return next; }); }}>Quitar cita y revisar referencias de alcance</button></div>)}
          {!isFit ? <><p>Para «Sustentado», titular, actividad, sede y producto deben cubrir el alcance exacto. Los valores observados, emisor y fechas AAAA-MM-DD deben figurar literalmente en las citas. Otra fecha o una identidad diferente requieren «Sin determinar» y revisión adicional.</p>{dimensions.map(key => <section className="work-supplier" key={key}><h4>{dimensionLabels[key]}</h4><p>Objetivo del caso: {targets[key] || "Sin dato; no permite sustentar el alcance"}</p><WorkField label={`${dimensionLabels[key]} literal observado`} value={dimension[key].observed} onChange={value => setDimension(prior => ({ ...prior, [key]: { ...prior[key], observed: value } }))} /><label className="work-field">Cobertura de {dimensionLabels[key].toLowerCase()}<select value={dimension[key].coverage} onChange={event => setDimension(prior => ({ ...prior, [key]: { ...prior[key], coverage: event.target.value as Dimension["coverage"] } }))}>{Object.entries(coverageLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>{citations.map((_, index) => <label key={index}><input type="checkbox" checked={dimension[key].citation_indexes.includes(index)} onChange={event => setDimension(prior => ({ ...prior, [key]: { ...prior[key], citation_indexes: event.target.checked ? [...prior[key].citation_indexes, index] : prior[key].citation_indexes.filter(value => value !== index) } }))} /> Cita {index + 1} respalda {dimensionLabels[key].toLowerCase()}</label>)}</section>)}</> : null}
          <label className="work-field">Conclusión humana<select value={conclusion} onChange={event => setConclusion(event.target.value as typeof conclusion)}>{Object.entries(conclusionLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
          <WorkField label="Razón y límites de la evaluación (mínimo 10 caracteres)" value={rationale} onChange={setRationale} multiline required maxLength={2000} /><button type="submit" className="button button-primary">Guardar evaluación y verificar revisión</button>
        </fieldset></form>
      </details> : null}
    </>}{busy ? <p role="status">Verificando la operación…</p> : null}{error ? <p role="alert">{error}</p> : null}
  </Panel>;
}
