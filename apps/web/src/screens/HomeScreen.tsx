import { Link } from "@tanstack/react-router";
import { ArrowRight, BarChart3, DatabaseZap, Network, SearchCode, ShieldCheck } from "lucide-react";
import { PageIntro, Panel } from "../components/ui";

const workflows = [
  {
    number: "01",
    icon: ShieldCheck,
    title: "Investigar una empresa",
    text: "Resolver identidad, actividad financiera y contratación pública sin convertir una ausencia de datos en un falso visto bueno.",
    to: "/screening" as const,
    action: "Abrir Empresa 360",
    availability: "Supersoc + SECOP disponibles",
  },
  {
    number: "02",
    icon: BarChart3,
    title: "Evaluar un territorio",
    text: "Comparar actividad, población, tejido empresarial, mercado laboral y precios con fuentes DANE versionadas.",
    to: "/markets" as const,
    action: "Abrir inteligencia territorial",
    availability: "33 departamentos disponibles",
  },
  {
    number: "03",
    icon: SearchCode,
    title: "Resolver una decisión",
    text: "Ejecutar una pregunta soportada, comparar territorios y exportar observaciones, evidencia y preguntas todavía sin respuesta.",
    to: "/investigations" as const,
    action: "Preparar informe guiado",
    availability: "Consulta temporal · exportable",
  },
];

export function HomeScreen() {
  return (
    <>
      <PageIntro
        eyebrow="Centro de decisiones"
        title="Tu espacio de inteligencia"
        description="Investiga una organización, compara territorios o ejecuta una pregunta soportada. Obtén un informe con evidencia y límites claros antes de decidir."
        actions={<Link className="button button-secondary" to="/sources" search={{ q: "DANE", asset: undefined }}><DatabaseZap size={16} /> Explorar fuentes</Link>}
      />
      <section className="workflow-grid" aria-label="Flujos de inteligencia">
        {workflows.map((workflow) => (
          <article className="workflow-card" key={workflow.number}>
            <div className="workflow-topline">
              <span>{workflow.number}</span>
              <workflow.icon size={22} aria-hidden="true" />
            </div>
            <div>
              <h2>{workflow.title}</h2>
              <p>{workflow.text}</p>
            </div>
            <div className="workflow-footer">
              <small><span className="status-dot status-ready" /> {workflow.availability}</small>
              {workflow.to === "/screening" ? <Link to="/screening" search={{ q: "DISTRACOM", entity: undefined, tab: "overview" }}>{workflow.action} <ArrowRight size={16} /></Link> : null}
              {workflow.to === "/markets" ? <Link to="/markets" search={{ department: undefined, municipality: undefined }}>{workflow.action} <ArrowRight size={16} /></Link> : null}
              {workflow.to === "/investigations" ? <Link to="/investigations" search={{ q: "" }}>{workflow.action} <ArrowRight size={16} /></Link> : null}
            </div>
          </article>
        ))}
      </section>
      <section className="home-lower-grid">
        <Panel title="Una capa de evidencia, tres productos" subtitle="La misma columna vertebral evita descargar y recalcular lo común para cada cliente.">
          <div className="architecture-flow">
            <div><DatabaseZap size={20} /><strong>Fuentes públicas</strong><span>DANE · SECOP · Supersoc · catálogo nacional</span></div>
            <ArrowRight size={18} aria-hidden="true" />
            <div><Network size={20} /><strong>Identidad y contexto</strong><span>DIVIPOLA · CIIU · entidades · revisiones</span></div>
            <ArrowRight size={18} aria-hidden="true" />
            <div><ShieldCheck size={20} /><strong>Decisión auditable</strong><span>Hallazgos · evidencia · límites · dossier</span></div>
          </div>
        </Panel>
        <Panel title="Regla operacional" subtitle="Barato en la infraestructura; estricto con las conclusiones.">
          <ul className="principle-list">
            <li>Reutilizar indicadores nacionales y territoriales promovidos.</li>
            <li>Recuperar por demanda la empresa, periodo o producto relevante.</li>
            <li>Eliminar cálculo temporal; conservar evidencia y resultados revisados.</li>
            <li>Mostrar explícitamente cualquier familia de fuentes no conectada.</li>
          </ul>
        </Panel>
      </section>
    </>
  );
}
