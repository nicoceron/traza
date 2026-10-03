import { stateLabels, stateTone, type CompanyOverview, type NextAction } from "../company-overview";
import { Badge, CoverageNotice, Panel } from "./ui";

/** Overview states with exact gaps; each absent section offers one supported next action. */
export function CompanyOverviewPanel({ overview, onAction, disabled = false }: { overview: CompanyOverview; onAction: (action: NextAction) => void; disabled?: boolean }) {
  return <div className="stack">
    <CoverageNotice>Este resumen no es un certificado de cumplimiento ni una recomendación crediticia. Las secciones sin evidencia muestran lo que falta y la siguiente acción disponible; no se completan con ceros.</CoverageNotice>
    <Panel title="Estado de la empresa" subtitle={overview.headline} action={<Badge tone={stateTone(overview.state)}>{stateLabels[overview.state]}</Badge>}>
      <section aria-label="Lo que se puede establecer"><h3>Lo que se puede establecer</h3><ul>{overview.established.map(item => <li key={item}>{item}</li>)}</ul></section>
      <div className="coverage-grid" aria-label="Cobertura y siguientes acciones">
        {overview.sections.map(section => <article key={section.id} aria-labelledby={`company-section-${section.id}`}>
          <div><strong id={`company-section-${section.id}`}>{section.title}</strong><Badge tone={section.tone}>{section.status}</Badge></div>
          <p>{section.detail}</p>
          {section.action ? <button type="button" className="button button-secondary" disabled={disabled} onClick={() => onAction(section.action!.id)}>{section.action.label}</button> : null}
        </article>)}
      </div>
    </Panel>
  </div>;
}
