import { createContext, useContext, useState, useRef, useCallback, type ReactNode } from "react";
import { ExternalLink, FileCheck2 } from "lucide-react";
import type { EvidenceRef } from "../models";
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetDescription } from "./ui/sheet";

export type Inspection = { title: string; evidence: EvidenceRef[]; details?: Array<[string, string]>; scopeKey?: string };
type Inspector = { open: (item: Inspection) => void; replace: (scopeKey: string, item: Inspection | null) => void };
const InspectorContext = createContext<Inspector>({ open: () => {}, replace: () => {} });
export const useEvidenceInspector = () => useContext(InspectorContext).open;
export const useEvidenceInspectorControls = () => useContext(InspectorContext);

export function officialUrl(value?: string | null) {
  try { const url = new URL(value ?? ""); return url.protocol === "https:" ? url.href : null; } catch { return null; }
}

export function EvidenceInspectorProvider({ children }: { children: ReactNode }) {
  const [selection, setSelection] = useState<Inspection | null>(null);
  const trigger = useRef<HTMLElement | null>(null);
  const open = useCallback((item: Inspection) => { trigger.current = document.activeElement instanceof HTMLElement ? document.activeElement : null; setSelection(item); }, []);
  // A view can refresh or clear only its own open inspection, never another view's.
  const replace = useCallback((scopeKey: string, item: Inspection | null) => {
    setSelection(current => current?.scopeKey !== scopeKey || JSON.stringify(current) === JSON.stringify(item) ? current : item);
  }, []);
  const unique = [...new Map((selection?.evidence ?? []).map(item => [item.evidence_id, item])).values()];
  return <InspectorContext.Provider value={{ open, replace }}>
    {children}
    <Sheet open={Boolean(selection)} onOpenChange={open => { if (!open) setSelection(null); }}>
      <SheetContent className="evidence-inspector" onCloseAutoFocus={event => { event.preventDefault(); if (trigger.current?.isConnected) trigger.current.focus(); }}>
        <SheetHeader>
          <span className="eyebrow">Inspector de evidencia</span>
          <SheetTitle>{selection?.title ?? "Evidencia"}</SheetTitle>
          <SheetDescription>{unique.length} {unique.length === 1 ? "recibo único" : "recibos únicos"} · no implica aprobación del hallazgo.</SheetDescription>
        </SheetHeader>
        <div className="inspector-body">
          {selection?.details?.length ? <dl className="detail-grid">{selection.details.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl> : null}
          {!unique.length ? <p className="muted">No hay recibos para esta selección. No puede respaldar una conclusión.</p> : null}
          {unique.map(item => <article className="receipt-detail" key={item.evidence_id}>
            <h3><FileCheck2 size={17} />{item.label || "Recibo fuente"}</h3>
            <dl className="detail-grid">
              <div><dt>Recibo</dt><dd><code>{item.evidence_id}</code></dd></div>
              <div><dt>Revisión</dt><dd><code>{item.source_revision_id || "No reportada"}</code></dd></div>
              <div><dt>Tipo / acceso</dt><dd>{item.evidence_type} / {item.access_class}</dd></div>
              <div><dt>Fecha de referencia</dt><dd>{item.as_of || "No reportada"}</dd></div>
            </dl>
            {officialUrl(item.uri) ? <a className="button button-secondary" href={officialUrl(item.uri)!} target="_blank" rel="noreferrer">Abrir fuente <ExternalLink size={14} /></a> : <p className="muted">Sin enlace HTTPS público; se conserva el identificador de procedencia.</p>}
          </article>)}
        </div>
      </SheetContent>
    </Sheet>
  </InspectorContext.Provider>;
}
