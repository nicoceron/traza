import type { ReactNode } from "react";
import { AlertTriangle, ArrowUpRight, Database, FileCheck2 } from "lucide-react";
import { CpdiApiError, CpdiTransportError } from "../../../web-contract/client/index.js";
import type { EvidenceRef } from "../models";
import { RATE_LIMITED, rateLimitDetail } from "../rate-limit";
import { humanizeStatus, shortId } from "../ui-model";
import { useEvidenceInspector } from "./EvidenceInspector";

export function Badge({ children, tone = "neutral" }: { children: ReactNode; tone?: "neutral" | "success" | "warning" | "danger" | "info" }) {
  return <span className={`badge badge-${tone}`}>{children}</span>;
}

export function Panel({
  title,
  subtitle,
  action,
  children,
  className = "",
}: {
  title?: string;
  subtitle?: string;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`panel ${className}`.trim()}>
      {title ? (
        <header className="panel-heading">
          <div>
            <h2>{title}</h2>
            {subtitle ? <p>{subtitle}</p> : null}
          </div>
          {action}
        </header>
      ) : null}
      {children}
    </section>
  );
}

export function Stat({ label, value, note }: { label: string; value: ReactNode; note?: ReactNode }) {
  return (
    <div className="stat">
      <span>{label}</span>
      <strong>{value}</strong>
      {note ? <small>{note}</small> : null}
    </div>
  );
}

export function LoadingState({ label = "Consultando evidencia promovida…" }: { label?: string }) {
  return (
    <div className="loading-state" role="status" aria-live="polite">
      <span className="loading-orbit" aria-hidden="true" />
      <div>
        <strong>{label}</strong>
        <small>La consulta conserva filtros, alcance y procedencia.</small>
      </div>
    </div>
  );
}

export function EmptyState({ title, detail }: { title: string; detail: string }) {
  return (
    <div className="empty-state" role="status">
      <Database size={20} aria-hidden="true" />
      <strong>{title}</strong>
      <span>{detail}</span>
    </div>
  );
}

export function ErrorState({ error, retry }: { error: unknown; retry?: () => void }) {
  let title = "No fue posible completar la consulta";
  let detail = "El servicio no devolvió una respuesta utilizable.";
  let code = "UNKNOWN";
  const limited = rateLimitDetail(error);
  if (limited) {
    title = "Demasiadas solicitudes";
    detail = limited;
    code = RATE_LIMITED;
  } else if (error instanceof CpdiApiError) {
    code = error.envelope?.error.code ?? `HTTP_${error.status}`;
    detail = error.envelope?.error.safe_message ?? error.message;
    if ([429, 502, 503, 504].includes(error.status)) title = "La fuente o el servicio está temporalmente degradado";
  } else if (error instanceof CpdiTransportError) {
    title = "No hay conexión con el servicio local";
    detail = "El navegador no pudo alcanzar el API de CPDI.";
    code = error.code;
  } else if (error instanceof Error) {
    detail = error.message;
  }
  return (
    <div className="error-state" role="alert">
      <AlertTriangle size={22} aria-hidden="true" />
      <div>
        <strong>{title}</strong>
        <p>{detail}</p>
        <code>{code}</code>
      </div>
      {retry ? <button className="button button-secondary" onClick={retry}>Reintentar</button> : null}
    </div>
  );
}

function safeOfficialUrl(value: string | null | undefined): string | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    return url.protocol === "https:" ? url.toString() : null;
  } catch {
    return null;
  }
}

export function EvidenceList({ evidence, title = "Evidencia y procedencia", limit = 30 }: { evidence: EvidenceRef[]; title?: string; limit?: number }) {
  const inspect = useEvidenceInspector();
  const unique = [...new Map(evidence.map((item) => [item.evidence_id, item])).values()];
  return (
    <Panel
      title={title}
      subtitle="Cada elemento conserva la revisión o el recibo que permite auditarlo."
      action={<button className="button button-secondary" onClick={() => inspect({ title, evidence: unique })}>Inspeccionar {unique.length} {unique.length === 1 ? "recibo" : "recibos"}</button>}
      className="evidence-panel"
    >
      {unique.length ? (
        <div className="evidence-list">
          {unique.slice(0, limit).map((item) => {
            const url = safeOfficialUrl(item.uri);
            return (
              <article className="evidence-row" key={item.evidence_id}>
                <FileCheck2 size={18} aria-hidden="true" />
                <div>
                  <button className="evidence-link" onClick={() => inspect({ title: item.label || "Recibo fuente", evidence: [item] })}>{item.label || shortId(item.evidence_id)}</button>
                  <small>{humanizeStatus(item.evidence_type)} · {humanizeStatus(item.access_class)}</small>
                  <code>{item.source_revision_id ? shortId(item.source_revision_id, 10) : shortId(item.evidence_id, 10)}</code>
                </div>
                {url ? (
                  <a href={url} target="_blank" rel="noreferrer" aria-label={`Abrir fuente oficial de ${item.label}`}>
                    Fuente <ArrowUpRight size={14} />
                  </a>
                ) : null}
              </article>
            );
          })}
          {unique.length > limit ? <p className="muted">{unique.length - limit} recibos adicionales permanecen retenidos.</p> : null}
        </div>
      ) : <EmptyState title="Sin recibos públicos" detail="Esta respuesta no incluyó evidencia utilizable; no debe respaldar una conclusión." />}
    </Panel>
  );
}

export function CoverageNotice({ children }: { children: ReactNode }) {
  return (
    <div className="coverage-notice">
      <AlertTriangle size={18} aria-hidden="true" />
      <span>{children}</span>
    </div>
  );
}

export function PageIntro({ eyebrow, title, description, actions }: { eyebrow: string; title: string; description: string; actions?: ReactNode }) {
  return (
    <header className="page-intro">
      <div>
        <span className="eyebrow">{eyebrow}</span>
        <h1>{title}</h1>
        <p>{description}</p>
      </div>
      {actions ? <div className="page-actions">{actions}</div> : null}
    </header>
  );
}
