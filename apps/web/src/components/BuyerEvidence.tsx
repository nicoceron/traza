import { SavedBuyerSearch } from "./SavedBuyerSearch";
import { buyerChannelLabels, buyerIndustryLabel } from "../buyer-intent";
import { useState } from "react";
import { dateLabels, referenceDateLabels, endDateLabels, stageLabels, opportunityEvidencePacket, type BuyerObservation, type BuyerSnapshot, type OpportunityEvidence } from "../opportunities";
import { Badge, Panel } from "./ui";
import { Sheet, SheetClose, SheetContent, SheetHeader, SheetTitle, SheetDescription } from "./ui/sheet";

export function BuyerInspectionDrawer({ snapshot, row, onClose, returnFocus }: { snapshot: BuyerSnapshot; row: BuyerObservation | null; onClose: () => void; returnFocus: () => void }) {
  return <Sheet open={row !== null} onOpenChange={open => { if (!open) onClose(); }}>
    <SheetContent className="evidence-inspector buyer-inspection-drawer" showCloseButton={false} onCloseAutoFocus={event => { event.preventDefault(); returnFocus(); }}>
      <SheetHeader>
        <SheetTitle>Inspección de evidencia · {row?.record_id ?? "Observación"}</SheetTitle>
        <SheetDescription>Registro publicado y alcance exacto. No acredita encaje comercial ni apertura vigente.</SheetDescription>
        <SheetClose asChild><button type="button" className="button button-secondary button-fit">Cerrar inspección</button></SheetClose>
      </SheetHeader>
      <div className="inspector-body">{row ? <BuyerObservationDetail row={row} snapshot={snapshot} /> : null}</div>
    </SheetContent>
  </Sheet>;
}

export function BuyerReceipt({ snapshot }: { snapshot: BuyerSnapshot }) {
  return <details className="buyer-receipt"><summary>Alcance, hashes y límites de la captura</summary>
    <p>{stageLabels[snapshot.scope.stage]} · {snapshot.scope.year} · {dateLabels[snapshot.date_basis]}. {snapshot.geography_basis === "national_only" ? "Solo alcance nacional." : "Geografía del registro del comprador; no del lugar de entrega."}</p>
    <p>Término público literal: {snapshot.scope.term} · Departamento: {snapshot.scope.department ?? "Nacional"} · Límite solicitado: {snapshot.scope.limit}.</p>
    <p>Página {snapshot.scope.page ?? 1} · {snapshot.scope.order === "upcoming" ? `90 días desde ${snapshot.scope.window_start}, por fecha de recepción o fin` : snapshot.scope.order === "recent" ? "Más recientes primero" : "Orden por identificador de fila"}.</p>
    <p>{snapshot.returned_count} filas devueltas · {snapshot.truncated ? "Hay más coincidencias fuera de esta página." : "Sin señal de truncación en esta consulta."} No es un total nacional ni un conteo de compradores únicos.</p>
    <p>Capturada: {snapshot.observed_at} · Fuente: <a href={snapshot.source_url} target="_blank" rel="noreferrer">{snapshot.dataset_id}</a> · Revisión: {snapshot.source_revision}</p>
    <dl><dt>Captura</dt><dd><code>{snapshot.snapshot_id}</code></dd><dt>Consulta SHA-256</dt><dd><code>{snapshot.query_sha256}</code></dd><dt>Esquema SHA-256</dt><dd><code>{snapshot.schema_sha256}</code></dd><dt>Proyección SHA-256</dt><dd><code>{snapshot.projection_sha256}</code></dd></dl>
    <p>Hashes declarados por el servicio; no prueban por sí solos autenticidad del productor. La verificación criptográfica local requiere HTTPS o localhost.</p>
    <ul>{snapshot.limitations.map((item, index) => <li key={index}>{item}</li>)}</ul>
  </details>;
}
export function BuyerObservationDetail({ row, snapshot }: { row: BuyerObservation; snapshot: BuyerSnapshot }) {
  return <Panel title="Inspección de observación" subtitle="Texto publicado, no validación de encaje ni de apertura actual.">
    <h3>{row.buyer_name}</h3><p>Identificador comprador literal: {row.buyer_identifier ?? "No publicado"} · {row.buyer_department ?? "Departamento no publicado"} · {row.buyer_city ?? "Municipio no publicado"}</p>
    <dl><dt>Registro</dt><dd>{row.record_id}</dd><dt>Fila fuente</dt><dd>{row.source_row_id}</dd><dt>Observación</dt><dd><code>{row.observation_id}</code></dd><dt>Descripción publicada</dt><dd className="buyer-literal">{row.description}</dd><dt>Clasificación publicada</dt><dd>{row.classification ?? "No publicada"}</dd><dt>Estado fuente</dt><dd>{row.source_status ?? "No publicado"}</dd><dt>{referenceDateLabels[snapshot.scope.stage]}</dt><dd>{row.reference_date ?? "No publicada"}</dd><dt>{endDateLabels[snapshot.scope.stage]}</dt><dd>{row.end_date ?? "No publicada; no se infiere fecha"}</dd></dl>
    <p>Selección por texto literal «{snapshot.scope.term}». La especificación completa no fue contrastada; no implica demanda futura ni oportunidad abierta.</p>
    {row.source_url ? <a className="button button-secondary" href={row.source_url} target="_blank" rel="noreferrer">Inspeccionar registro oficial</a> : <p>La fuente no aportó un enlace oficial utilizable.</p>}
    <BuyerReceipt snapshot={snapshot} />
  </Panel>;
}
export function OpportunityEvidenceView({ evidence }: { evidence: OpportunityEvidence }) {
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState("");
  const download = async () => {
    setExporting(true); setExportError("");
    try {
      const packet = await opportunityEvidencePacket(evidence);
      const url = URL.createObjectURL(new Blob([packet.text], { type: packet.contentType }));
      const anchor = document.createElement("a"); anchor.href = url; anchor.download = packet.filename; anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch { setExportError("No se pudo verificar y descargar la evidencia. No se generó un informe emitido."); }
    finally { setExporting(false); }
  };
  const chosen = evidence.snapshot.rows.filter(row => evidence.intent.observation_ids.includes(row.observation_id));
  return <Panel title={evidence.intent.title} subtitle="Evidencia privada reabierta y vinculación exacta verificada.">
    <Badge tone="info">Lectura posterior verificada · no decisión de cumplimiento</Badge>
    <SavedBuyerSearch key={evidence.evidence_sha256} original={evidence.snapshot} />
    <p>Caso {evidence.case_id} · versión {evidence.case_version} · guardado {evidence.saved_at}</p>
    <p>Oferta declarada: {({ goods: "Bienes", service: "Servicio", mixed: "Mixta" })[evidence.intent.offering_kind]}</p>
    {evidence.intent.commercial_context ? <p>Canal: {buyerChannelLabels[evidence.intent.commercial_context.buyer_channel]} · Industria: {buyerIndustryLabel(evidence.intent.commercial_context.buyer_industry)}. El código no acredita una clasificación fuente ni activa un cruce sectorial.</p> : <p>Captura anterior: el canal de esta fuente es público; no se registró una declaración separada de industria.</p>}
    <details><summary>Especificación y nota privadas del cliente</summary><h4>Especificación declarada</h4><p className="buyer-literal">{evidence.intent.specification || "No aportada"}</p><h4>Nota del analista</h4><p className="buyer-literal">{evidence.intent.note || "No aportada"}</p></details>
    <p>{chosen.length} observaciones seleccionadas; no fusionan compradores ni prueban encaje comercial.</p>
    {chosen.map(row => <details key={row.observation_id}><summary>{row.buyer_name} · {row.record_id}</summary><BuyerObservationDetail row={row} snapshot={evidence.snapshot} /></details>)}
    <p>Vinculación SHA-256: <code className="buyer-digest">{evidence.evidence_sha256}</code></p>
    <p>La descarga local incluye la especificación y nota PRIVADAS del cliente. No sube datos a otro servicio ni incluye credenciales. Es un paquete de evidencia, no un informe de cumplimiento emitido.</p>
    <button type="button" className="button button-secondary" disabled={exporting} onClick={() => void download()}>Descargar evidencia verificada JSON · incluye texto privado</button>
    {exportError ? <p role="alert">{exportError}</p> : null}
    <p>La calificación, las tareas y el informe se gestionan en el flujo privado del caso; esta captura conserva la evidencia original.</p>
  </Panel>;
}
