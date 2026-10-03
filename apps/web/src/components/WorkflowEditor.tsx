import { buyerChannelLabels, buyerIndustryLabel } from "../buyer-intent";
import { checkSchema, labels, qualificationSchema, type DecisionAlternative, type Work, type WorkContent } from "../workflows";
import { TabsContent } from "./ui/tabs";
import { WorkField as Field, WorkSelect as Select } from "./WorkFields";
import { PrivateListEvidence, privateListSummary } from "./PrivateListCheck";
import type { ListUse } from "../private-lists";

type Edit = (change: (next: WorkContent) => void) => void;
/** Bounded options the decision maker weighed; retained legacy text stays read-only. */
export function DecisionAlternatives({ alternatives, edit }: { alternatives: WorkContent["decision"]["alternatives"]; edit: Edit }) {
  const legacy = typeof alternatives === "string" ? alternatives : "";
  const items = typeof alternatives === "string" ? [] : alternatives;
  const change = (update: (list: DecisionAlternative[]) => void) => edit(c => {
    const list = typeof c.decision.alternatives === "string" ? [] : c.decision.alternatives;
    update(list);
    c.decision.alternatives = list;
  });
  return <fieldset className="work-wide work-alternatives">
    <legend>Alternativas consideradas · {items.length} de 10</legend>
    {legacy ? <div className="work-supplier"><p>Texto registrado antes de las alternativas estructuradas. Se conserva sin cambios; si agregas una alternativa, esta revisión la reemplaza y el texto queda en las revisiones anteriores.</p><p className="work-legacy-text">{legacy}</p></div> : null}
    {!items.length && !legacy ? <p>Sin alternativas registradas. Registra cada opción descartada con su razón.</p> : null}
    {items.map((item, index) => <div className="work-form-grid work-supplier" key={index}>
      <Field label={`Opción ${index + 1}`} value={item.option} maxLength={300} required onChange={v => change(list => { list[index]!.option = v; })} />
      <Field label="Por qué se consideró" value={item.rationale} maxLength={1000} required multiline onChange={v => change(list => { list[index]!.rationale = v; })} />
      <Field label="Por qué se descartó" value={item.rejected_reason} maxLength={1000} required multiline onChange={v => change(list => { list[index]!.rejected_reason = v; })} />
      <button type="button" className="button button-secondary" onClick={() => change(list => { list.splice(index, 1); })}>Quitar opción {index + 1}</button>
    </div>)}
    <button type="button" className="button button-secondary" disabled={items.length >= 10} onClick={() => change(list => { list.push({ option: "", rationale: "", rejected_reason: "" }); })}>Añadir alternativa descartada</button>
  </fieldset>;
}

type Props = { work: Work | null; content: WorkContent; edit: (change: (next: WorkContent) => void) => void; title: string; setTitle: (value: string) => void; members: string[]; canReview: boolean; listUses?: ListUse[] | null };
export function WorkflowEditor({ work, content, edit, title, setTitle, members, canReview, listUses = null }: Props) {
  const policyPinned = work?.evidence.some(item => item.kind === "policy");
  return <>
    <TabsContent value="scope"><div className="work-form-grid">
      {!work ? <Field label="Título del caso" value={title} onChange={setTitle} required /> : null}
      <Select label="Responsable" value={content.owner} options={members} onChange={v => edit(c => { c.owner = v; })} />
      <Field label="Pregunta o necesidad" value={content.scope.question} onChange={v => edit(c => { c.scope.question = v; })} required multiline />
      <Field label="Geografía y base de ubicación" value={content.scope.geography} onChange={v => edit(c => { c.scope.geography = v; })} required />
      <Field label="Fecha de corte" type="date" value={content.scope.as_of} onChange={v => edit(c => { c.scope.as_of = v; })} required />
      <label>Oferta<select value={content.scope.offering_kind} onChange={e => edit(c => { c.scope.offering_kind = e.target.value as "goods" | "service" | "mixed"; })}><option value="goods">Bienes</option><option value="service">Servicios</option><option value="mixed">Mixta</option></select></label>
      {content.scope.commercial_context ? <p className="work-wide">Canal: {buyerChannelLabels[content.scope.commercial_context.buyer_channel]} · Industria del comprador: {buyerIndustryLabel(content.scope.commercial_context.buyer_industry)}. Contexto declarado; no es un filtro SECOP ni una correspondencia de productos.</p> : null}
      <Field maxLength={5000} label="Especificación privada" value={content.scope.specification} onChange={v => edit(c => { c.scope.specification = v; })} multiline />
      <Field label="Notas del cliente" value={content.note} onChange={v => edit(c => { c.note = v; })} multiline />
    </div></TabsContent>
    <TabsContent value="qualification">{content.qualification ? <div className="work-form-grid"><Select label="Etapa comercial" value={content.qualification.status} options={qualificationSchema.shape.status.options} onChange={v => edit(c => { c.qualification!.status = v as NonNullable<WorkContent["qualification"]>["status"]; })} />
      {([ ["fit_reasons", "Evidencia de ajuste a la especificación"], ["exclusions", "Exclusiones"], ["missing_evidence", "Información faltante"], ["rationale", "Razón de la decisión comercial"], ["next_action", "Próxima acción"], ["win_receipt", "Recibo del cliente que acredita la venta"] ] as const).map(([key, label]) => <Field key={key} label={label} value={content.qualification![key]} onChange={v => edit(c => { c.qualification![key] = v; })} multiline />)}<Field label="Próxima fecha" type="date" value={content.qualification.due_date} onChange={v => edit(c => { c.qualification!.due_date = v || null; })} /></div> : null}</TabsContent>
    <TabsContent value="suppliers">{content.shortlist ? <div className="stack"><div className="work-form-grid"><Select label="Estado de la lista" value={content.shortlist.status} options={["draft", "evidence_requested", "comparable", "selected", "closed"]} onChange={v => edit(c => { c.shortlist!.status = v as NonNullable<WorkContent["shortlist"]>["status"]; })} /><Field label="Razón de selección o cierre" value={content.shortlist.rationale} onChange={v => edit(c => { c.shortlist!.rationale = v; })} multiline /></div>
      <p>La capacidad, cotización y certificados aportados son registros del cliente. Las bases incompatibles se mantienen separadas.</p>
      {content.shortlist.candidates.map((candidate, index) => { const source = work?.evidence.find(e => e.evidence_id === candidate.evidence_id); return <details className="work-supplier" key={candidate.evidence_id}><summary>{String(source?.payload.name ?? source?.source_identity ?? candidate.evidence_id)} · {candidate.quote ? `${candidate.quote.currency} ${candidate.quote.total}` : "Sin cotización"}</summary><div className="work-form-grid">
        <label className="work-check"><input type="radio" name="selected-supplier" checked={content.shortlist!.selected_id === candidate.evidence_id} onChange={() => edit(c => { c.shortlist!.selected_id = candidate.evidence_id; })} />Seleccionar este proveedor</label>
        <Select label="Revisión de identidad" value={candidate.identity} options={["source_observation", "unresolved", "corroborated", "disputed"]} onChange={v => edit(c => { c.shortlist!.candidates[index]!.identity = v as typeof candidate.identity; })} />
        {([ ["identity_receipt", "Evidencia de corroboración"], ["operating_site", "Sitio operativo"], ["capability", "Capacidad declarada"], ["capability_receipt", "Recibo de capacidad"], ["certificate_holder", "Titular del certificado"], ["certificate_scope", "Alcance del certificado"], ["certificate_receipt", "Recibo del certificado"], ["delivery_evidence", "Evidencia de entrega"], ["unknowns", "Información desconocida"] ] as const).map(([key, label]) => <Field key={key} label={label} value={candidate[key]} onChange={v => edit(c => { c.shortlist!.candidates[index]![key] = v; })} />)}
        <Field label="Vencimiento del certificado" type="date" value={candidate.certificate_expiry} onChange={v => edit(c => { c.shortlist!.candidates[index]!.certificate_expiry = v || null; })} />
        {candidate.quote ? <><h4 className="work-wide">Cotización del cliente</h4>{([ ["receipt", "Recibo de cotización"], ["currency", "Moneda ISO, por ejemplo COP"], ["quantity", "Cantidad cotizada"], ["unit", "Unidad"], ["total", "Valor total cotizado"], ["tax_basis", "Base tributaria"], ["delivery_basis", "Base y lugar de entrega"], ["incoterm", "Incoterm o no aplica"] ] as const).map(([key, label]) => <Field key={key} label={label} value={candidate.quote![key]} onChange={v => edit(c => { c.shortlist!.candidates[index]!.quote![key] = v; })} required />)}<Field label="Fecha de cotización" type="date" value={candidate.quote.quoted_on} onChange={v => edit(c => { c.shortlist!.candidates[index]!.quote!.quoted_on = v; })} required /><Field label="Cotización válida hasta" type="date" value={candidate.quote.valid_until} onChange={v => edit(c => { c.shortlist!.candidates[index]!.quote!.valid_until = v; })} required /><button type="button" className="button button-secondary" onClick={() => edit(c => { c.shortlist!.candidates[index]!.quote = null; })}>Quitar cotización del borrador</button></> : <button type="button" className="button button-secondary" onClick={() => edit(c => { c.shortlist!.candidates[index]!.quote = { origin: "customer_record", receipt: "", currency: "", quantity: "", unit: "", total: "", tax_basis: "", delivery_basis: "", incoterm: "", quoted_on: "", valid_until: "" }; })}>Añadir cotización aportada</button>}
      </div></details>; })}
    </div> : null}</TabsContent>
    <TabsContent value="review"><div className="work-form-grid">
      {([ ["jurisdiction", "Jurisdicción"], ["relationship", "Relación propuesta"], ["activity", "Actividad"], ["policy_name", "Política seleccionada por el cliente"], ["policy_version", "Versión de política"] ] as const).filter(([key]) => !policyPinned || !["policy_name", "policy_version", "jurisdiction"].includes(key)).map(([key, label]) => <Field key={key} label={label} value={content.scope[key]} onChange={v => edit(c => { c.scope[key] = v; })} />)}
      {policyPinned ? <p className="work-wide">Política fijada: {content.scope.policy_name} · {content.scope.policy_version}. Cambia la política aplicando otra versión publicada.</p> : null}
      <p className="work-wide">Define las verificaciones de tu política. La falta de evidencia obligatoria impide aprobar. Una inferencia del analista conserva su origen.</p>
      {work ? <PrivateListEvidence work={work} uses={listUses} /> : null}
      {content.checks.map((check, index) => <details key={check.check_id} className="work-supplier work-wide"><summary>{check.label} · {privateListSummary(work, check) ?? labels[check.outcome]} · {labels[check.review]}</summary><div className="work-form-grid">
        <fieldset disabled={policyPinned}><Field label="Verificación" value={check.label} onChange={v => edit(c => { c.checks[index]!.label = v; })} required /><label className="work-check"><input type="checkbox" checked={check.required} onChange={e => edit(c => { c.checks[index]!.required = e.target.checked; })} />Obligatoria según la política</label></fieldset>
        <fieldset disabled={content.tasks.some(task =>
          task.status !== "cancelled" && task.escalation?.superseded_by === null &&
          task.escalation.basis.check_id === check.check_id,
        )}>
          {(["execution", "identity", "outcome", "provenance", "processing", "review"] as const).map(key => (
            <Select
              key={key}
              label={{ execution: "Ejecución", identity: "Identidad", outcome: "Resultado fuente", provenance: "Origen", processing: "Procesamiento", review: "Revisión" }[key]}
              value={check[key]}
              options={key === "review"
                ? checkSchema.shape.review.options.filter(value => value !== "escalated" || check.review === "escalated")
                : checkSchema.shape[key].options}
              onChange={v => edit(c => { (c.checks[index] as Record<string, unknown>)[key] = v; })}
            />
          ))}
          <Field label="Recibo de verificación" value={check.receipt} onChange={v => edit(c => { c.checks[index]!.receipt = v; })} multiline />
          <Field label="Razón de revisión" value={check.rationale} onChange={v => edit(c => { c.checks[index]!.rationale = v; })} multiline />
        </fieldset>
        <Field label="Evidencia válida hasta" type="date" value={check.valid_until} onChange={v => edit(c => { c.checks[index]!.valid_until = v || null; })} />
        <div className="work-wide">Evidencia vinculada{work?.evidence.map(e => <label className="work-check" key={e.evidence_id}><input type="checkbox" checked={check.evidence_ids.includes(e.evidence_id)} onChange={event => edit(c => { const ids = c.checks[index]!.evidence_ids; c.checks[index]!.evidence_ids = event.target.checked ? [...ids, e.evidence_id] : ids.filter(id => id !== e.evidence_id); })} />{e.kind} · {e.source_identity}</label>)}</div>
      </div></details>)}
      <button type="button" className="button button-secondary" onClick={() => edit(c => { c.checks.push({ check_id: crypto.randomUUID(), label: "Nueva verificación", required: true, execution: "not_requested", identity: "unresolved", outcome: "not_checked", provenance: "customer_record", processing: "analyst_inference", review: "unreviewed", evidence_ids: [], receipt: "", rationale: "", valid_until: null }); })}>Añadir verificación de la política</button>
      <h3 className="work-wide">Decisión del caso</h3><Select label="Resultado" value={content.decision.disposition} options={canReview ? ["pending", "needs_information", "conditionally_approved", "approved", "declined", "expired"] : [...new Set(["pending", "needs_information", content.decision.disposition])]} onChange={v => edit(c => { c.decision.disposition = v as WorkContent["decision"]["disposition"]; })} />
      <Field label="Razón de la decisión" value={content.decision.rationale} onChange={v => edit(c => { c.decision.rationale = v; })} multiline />
      <DecisionAlternatives alternatives={content.decision.alternatives} edit={edit} />
      <Field label="Condiciones" value={content.decision.conditions} onChange={v => edit(c => { c.decision.conditions = v; })} multiline />
      <Field label="Decisión válida hasta" type="date" value={content.decision.expires_on} onChange={v => edit(c => { c.decision.expires_on = v || null; })} />
    </div></TabsContent>
    <TabsContent value="tasks">
      <div className="stack">
        {content.tasks.length ? content.tasks.map((task, index) => task.escalation ? (
          <div key={task.task_id} className="work-supplier">
            <h4>{task.title}</h4>
            <p>
              {labels[task.status]} · {task.owner} · {task.due_date}. Usa el panel de revisión
              escalada para resolver, reasignar o cancelar esta tarea conservada.
            </p>
          </div>
        ) : (
          <div className="work-form-grid work-supplier" key={task.task_id}>
            <Field label="Tarea" value={task.title} onChange={v => edit(c => { c.tasks[index]!.title = v; })} required />
            <Select label="Responsable" value={task.owner} options={members} onChange={v => edit(c => { c.tasks[index]!.owner = v; })} />
            <Field label="Fecha límite" type="date" value={task.due_date} onChange={v => edit(c => { c.tasks[index]!.due_date = v || null; })} />
            <Select label="Estado" value={task.status} options={["open", "done", "cancelled"]} onChange={v => edit(c => { c.tasks[index]!.status = v as typeof task.status; })} />
            <Field label="Recibo o razón de cierre" value={task.receipt} onChange={v => edit(c => { c.tasks[index]!.receipt = v; })} multiline />
          </div>
        )) : <p>No hay tareas registradas.</p>}
        <button
          type="button" className="button button-secondary"
          onClick={() => edit(c => {
            c.tasks.push({ task_id: crypto.randomUUID(), title: "", owner: content.owner, due_date: null, status: "open", receipt: "", evidence_ids: [] });
          })}
        >
          Añadir tarea
        </button>
      </div>
    </TabsContent>
  </>;
}
