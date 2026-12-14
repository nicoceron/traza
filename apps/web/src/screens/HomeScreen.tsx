import { Link } from "@tanstack/react-router";
import { ArrowRight, BarChart3, DatabaseZap, SearchCode, ShieldCheck } from "lucide-react";
import { PageIntro, Panel } from "../components/ui";
import { HomeWork } from "../components/HomeWork";
import { usePrivateWorkspace } from "../components/PrivateWorkspace";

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
    text: "Consulta empresas por razón social o NIT, elige identidades y compáralas lado a lado. El directorio no acredita capacidad ni cotizaciones.",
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
  const { session } = usePrivateWorkspace();
  return (
    <>
      <PageIntro
        eyebrow="Centro de decisiones"
        title="¿Qué necesitas resolver?"
        description={session ? "Tu trabajo asignado, lo que requiere atención y los casos recientes de tu organización. Solo se muestra trabajo guardado real." : "Encuentra clientes, busca proveedores o revisa una relación. Cada resultado conserva fuente y alcance; inicia sesión para continuar tu trabajo privado."}
        actions={session ? <Link className="button button-secondary" to="/cases"><DatabaseZap size={16} /> Biblioteca de casos</Link> : <Link className="button button-primary" to="/suscripcion">Ver plan para equipos <ArrowRight size={16}/></Link>}
      />
      {/* Returning users see actual work first; decision templates follow. */}
      {session?.principal.tenant_id ? <HomeWork key={JSON.stringify([session.principal.tenant_id, session.principal.principal_id, session.token, session.expiresAt])} /> : null}
      <section className="workflow-grid" aria-label="Flujos de decisión soportados">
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
      {session?.principal.tenant_id ? null : <Panel title="Tu trabajo privado" subtitle="Casos, tareas, revisiones y borradores aparecen aquí después de iniciar sesión."><p><Link to="/cases">Inicia sesión para continuar casos guardados.</Link></p></Panel>}
      <Panel title="Contexto y evidencia" subtitle="Abre solo el alcance que necesitas.">
        <ul className="principle-list">
          <li><Link to="/markets" search={{ department: undefined, municipality: undefined }}>Mercados y territorios: contexto, no demanda de productos.</Link></li>
          <li><Link to="/geo" search={{ tab: "map", layer: "census" }}>Geo Analytics: análisis espacial y fuentes pendientes.</Link></li>
          <li><Link to="/investigations" search={{ q: "" }}>Investigaciones y preguntas soportadas.</Link></li>
          <li><Link to="/sources" search={{ q: "", asset: undefined }}>Fuentes, cobertura y límites.</Link></li>
        </ul>
      </Panel>
    </>
  );
}
