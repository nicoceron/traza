import { Link } from "@tanstack/react-router";
import { ArrowRight, BarChart3, DatabaseZap, Network, SearchCode, ShieldCheck } from "lucide-react";
import { PageIntro, Panel } from "../components/ui";
import { RecentWork } from "../components/RecentWork";

const workflows = [
  {
    number: "01",
    icon: ShieldCheck,
    title: "Encontrar clientes",
    text: "Busca compradores públicos en planes, procesos o contratos. Inspecciona observaciones y guarda una selección con tu contexto privado.",
    to: "/customers" as const,
    action: "Definir oferta y alcance",
    availability: "Observaciones publicadas · sin totales de demanda",
  },
  {
    number: "02",
    icon: BarChart3,
    title: "Buscar proveedores",
    text: "Consulta empresas por razón social o NIT y elige una identidad para revisar. El directorio no acredita capacidad ni cotizaciones.",
    to: "/suppliers" as const,
    action: "Buscar una empresa",
    availability: "Identidad fuente · capacidad sin verificar",
  },
  {
    number: "03",
    icon: SearchCode,
    title: "Revisar relación",
    text: "Elige una organización e inspecciona la evidencia disponible. Los datos faltantes nunca se convierten en aprobación.",
    to: "/screening" as const,
    action: "Elegir organización",
    availability: "Revisión con evidencia y límites",
  },
];

export function HomeScreen() {
  return (
    <>
      <PageIntro
        eyebrow="Centro de decisiones"
        title="¿Qué necesitas resolver?"
        description="Encuentra clientes, busca proveedores o revisa una relación. Cada resultado conserva fuente y alcance; inicia sesión para continuar tu trabajo privado."
        actions={<Link className="button button-secondary" to="/cases"><DatabaseZap size={16} /> Abrir casos existentes</Link>}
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
              <small>{workflow.availability}</small>
              {workflow.to === "/screening" ? <Link to="/screening" search={{ q: "", entity: undefined, tab: "overview" }}>{workflow.action} <ArrowRight size={16} /></Link> : null}
              {workflow.to === "/customers" ? <Link to="/customers">{workflow.action} <ArrowRight size={16} /></Link> : null}
              {workflow.to === "/suppliers" ? <Link to="/suppliers">{workflow.action} <ArrowRight size={16} /></Link> : null}
            </div>
          </article>
        ))}
      </section>
      <RecentWork />
      <section className="home-lower-grid">
        <Panel title="De la observación a la revisión" subtitle="Sin actividad simulada, empresas predeterminadas ni contadores de demostración.">
          <div className="architecture-flow">
            <div><DatabaseZap size={20} /><strong>Fuentes públicas</strong><span>DANE · SECOP · Supersoc · catálogo nacional</span></div>
            <ArrowRight size={18} aria-hidden="true" />
            <div><Network size={20} /><strong>Identidad y contexto</strong><span>DIVIPOLA · CIIU · entidades · revisiones</span></div>
            <ArrowRight size={18} aria-hidden="true" />
            <div><ShieldCheck size={20} /><strong>Decisión auditable</strong><span>Hallazgos · evidencia · límites · dossier</span></div>
          </div>
        </Panel>
        <Panel title="Contexto y trabajo guardado" subtitle="Abre solo el alcance que necesitas.">
          <ul className="principle-list">
            <li><Link to="/geo" search={{ tab: "map", layer: "census" }}>Geo Analytics: análisis espacial, mapas 3D y fuentes pendientes.</Link></li>
            <li><Link to="/cases">Casos privados y reconciliación de guardados.</Link></li>
            <li><Link to="/markets" search={{ department: undefined, municipality: undefined }}>Mercados y territorios: contexto, no demanda de productos.</Link></li>
            <li><Link to="/investigations" search={{ q: "" }}>Investigaciones y preguntas soportadas.</Link></li>
            <li><Link to="/sources" search={{ q: "", asset: undefined }}>Fuentes, cobertura y límites.</Link></li>
          </ul>
          <p>Guarda listas de proveedores, compara cotizaciones compatibles y registra el avance comercial con responsables y evidencia.</p>
        </Panel>
      </section>
    </>
  );
}
