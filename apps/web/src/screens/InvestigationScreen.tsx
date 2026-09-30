import { zodResolver } from "@hookform/resolvers/zod";
import { useQuery } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { ArrowRight, CheckCircle2, FileSearch, GitBranch, Search, ShieldAlert } from "lucide-react";
import { useForm } from "react-hook-form";
import { useState } from "react";
import { z } from "zod";
import { api, publicReadOptions } from "../api";
import { Badge, CoverageNotice, EmptyState, ErrorState, LoadingState, PageIntro, Panel } from "../components/ui";
import type { CatalogResult } from "../models";
import { buildInvestigationPlan, deduplicateCatalogItems } from "../product-model";
import { humanizeStatus, shortId } from "../ui-model";
import { InvestigationWorkbench } from "../components/InvestigationWorkbench";
import { DecisionWorkbench } from "../components/DecisionWorkbench";
import { DecisionMissionWorkbench } from "../components/DecisionMissionWorkbench";
import { OrganizationWorkbench } from "../components/OrganizationWorkbench";
import { SavedCasesWorkbench } from "../components/SavedCasesWorkbench";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "../components/ui/tabs";
import { InvestigationWorkspace } from "../components/InvestigationWorkspace";

const route = getRouteApi("/investigations");
const tabs = ["investigation", "brief", "organization", "cases", "guided", "analysis", "discovery"] as const;
const isTab = (value: string): value is typeof tabs[number] => (tabs as readonly string[]).includes(value);
const questionSchema = z.object({ q: z.string().trim().min(8, "Describe la decisión con un poco más de detalle.").max(500) });
type QuestionValues = z.infer<typeof questionSchema>;

const examples = [
  "¿Está creciendo la demanda pública para servicios de software en Antioquia?",
  "¿Qué información pública existe para evaluar una empresa proveedora del Estado?",
  "¿Qué productos SIPSA muestran cambios importantes y en qué mercados?",
];

export function InvestigationScreen() {
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const [mode, setMode] = useState<string>(search.tab ?? "investigation");
  const plan = search.q ? buildInvestigationPlan(search.q) : null;
  const discovery = useQuery({
    queryKey: ["investigation-discovery", plan?.sourceQueries],
    queryFn: async () => {
      const results = await Promise.all(
        plan!.sourceQueries.map((query) => api.catalogSearch<CatalogResult>({ query, limit: 12 }, publicReadOptions("public_catalog_pilot"))),
      );
      return deduplicateCatalogItems(results.map((result) => result.items));
    },
    enabled: Boolean(plan) && mode === "discovery",
  });
  const { register, handleSubmit, setValue, formState: { errors } } = useForm<QuestionValues>({
    resolver: zodResolver(questionSchema),
    values: { q: search.q },
  });
  const submit = ({ q }: QuestionValues) => void navigate({ search: { q, tab: "discovery" } });
  // Durable deep links: only opaque investigation/run identifiers enter the URL.
  const openInvestigation = (next: { investigation?: string; run?: string }) => void navigate({ search: previous => ({ q: previous.q, ...next }) });
  return (
    <>
      <PageIntro eyebrow="Espacio de investigación" title="Investigaciones" description="Formula una pregunta con alcance explícito, aprueba un plan acotado de capacidades revisadas, ejecútalo de forma durable y adjunta la evidencia retenida a un caso." />
      <Tabs value={mode} onValueChange={value => { setMode(value); if (isTab(value)) void navigate({ search: previous => ({ ...previous, tab: value }) }); }} className="workspace-tabs">
      <TabsList className="workspace-tablist" aria-label="Modo de investigación"><TabsTrigger value="investigation">Investigación durable</TabsTrigger><TabsTrigger value="brief">Informe rápido temporal</TabsTrigger><TabsTrigger value="organization">Empresa y screening</TabsTrigger><TabsTrigger value="cases">Mis casos</TabsTrigger><TabsTrigger value="guided">Consulta temporal de empresa</TabsTrigger><TabsTrigger value="analysis">Análisis individual</TabsTrigger><TabsTrigger value="discovery">Explorar fuentes</TabsTrigger></TabsList>
      <TabsContent value="investigation"><InvestigationWorkspace initialQuestion={search.q} investigationId={search.investigation} runId={search.run} onNavigate={openInvestigation} /></TabsContent>
      <TabsContent value="organization"><OrganizationWorkbench /></TabsContent>
      <TabsContent value="cases"><SavedCasesWorkbench /></TabsContent>
      <TabsContent value="brief"><DecisionMissionWorkbench /></TabsContent>
      <TabsContent value="analysis"><DecisionWorkbench /></TabsContent>
      <TabsContent value="guided"><InvestigationWorkbench /></TabsContent>
      <TabsContent value="discovery">
      <div className="investigation-capability"><Badge tone="info">Planificación y descubrimiento</Badge><span>La ejecución de investigaciones completas todavía está en desarrollo.</span></div>
      <Panel title="¿Qué decisión necesitas tomar?" subtitle="Incluye sujeto, territorio, sector, producto y periodo cuando los conozcas." className="investigation-entry">
        <form onSubmit={handleSubmit(submit)}>
          <label>
            <span className="sr-only">Pregunta de investigación</span>
            <textarea {...register("q")} rows={4} placeholder="Ej. Quiero saber si la demanda de software está creciendo en Antioquia y qué entidades están comprando…" />
          </label>
          {errors.q ? <p className="form-error">{errors.q.message}</p> : null}
          <div className="investigation-submit"><span>Obtendrás un plan y fuentes candidatas.</span><button className="button button-primary" type="submit"><Search size={17} /> Buscar fuentes y preparar plan</button></div>
        </form>
        <div className="example-questions">{examples.map((example) => <button key={example} onClick={() => { setValue("q", example); void navigate({ search: { q: example, tab: "discovery" } }); }}>{example}</button>)}</div>
      </Panel>
      {!plan ? (
        <section className="investigation-empty-grid">
          <article><FileSearch size={23} /><strong>Descubrir</strong><p>Fuentes, activos, periodos y límites relevantes.</p></article>
          <article><GitBranch size={23} /><strong>Conectar</strong><p>Identidades, territorios y relaciones con criterios revisables.</p></article>
          <article><ShieldAlert size={23} /><strong>Concluir</strong><p>Hechos separados de señales y vacíos de cobertura.</p></article>
        </section>
      ) : null}
      {plan ? (
        <div className="stack investigation-workspace">
          <section className="investigation-summary">
            <div><span className="eyebrow">Pregunta activa</span><h2>{search.q}</h2><div className="tag-row">{plan.domains.map((domain) => <Badge key={domain} tone="info">{humanizeStatus(domain)}</Badge>)}</div></div>
            <div className="investigation-status"><span>01</span><strong>Plan y descubrimiento</strong><small>Sin conclusión todavía</small></div>
          </section>
          <CoverageNotice>Este resultado contiene un plan y fuentes candidatas, no la respuesta. «Investigación durable» ejecuta únicamente capacidades aprobadas con alcance explícito; no interpreta esta pregunta libre como SQL, identidad ni filtro de producto.</CoverageNotice>
          <section className="investigation-grid">
            <Panel title="Plan de trabajo" subtitle="Orden sugerido para responder sin saltar de metadatos a conclusiones.">
              <ol className="plan-steps">{plan.steps.map((step, index) => <li key={step}><span>{String(index + 1).padStart(2, "0")}</span><p>{step}</p></li>)}</ol>
            </Panel>
            <Panel title="Próximos flujos" subtitle="Abre una herramienta de decisión cuando el sujeto o territorio ya esté definido.">
              <div className="workflow-links">
                <button className="button button-secondary" onClick={() => setMode("investigation")}>Preparar una investigación durable <ArrowRight size={16} /></button>
                {plan.domains.some((domain) => ["company", "procurement", "compliance"].includes(domain)) ? <Link to="/screening" search={{ q: "", entity: undefined, tab: "overview" }}>Elegir empresa para investigar <ArrowRight size={16} /></Link> : null}
                {plan.domains.some((domain) => ["territory", "labor", "prices", "trade"].includes(domain)) ? <Link to="/markets" search={{ department: undefined, municipality: undefined }}>Abrir Territorio y mercado <ArrowRight size={16} /></Link> : null}
                <Link to="/sources" search={{ q: plan.sourceQueries[0] ?? "DANE", asset: undefined }}>Explorar catálogo completo <ArrowRight size={16} /></Link>
              </div>
              <div className="limitations"><strong>Límites activos</strong>{plan.limitations.map((item) => <p key={item}>{item}</p>)}</div>
            </Panel>
          </section>
          {discovery.isLoading ? <LoadingState label="Buscando activos públicos relevantes…" /> : null}
          {discovery.isError ? <ErrorState error={discovery.error} retry={() => void discovery.refetch()} /> : null}
          {discovery.data ? (
            <Panel title="Fuentes candidatas encontradas" subtitle={`${discovery.data.length} activos únicos recuperados del catálogo normalizado. Aún requieren selección por periodo, geografía y contenido.`} action={<Badge tone="success">Descubrimiento real</Badge>}>
              {discovery.data.length ? <div className="source-candidate-grid">{discovery.data.slice(0, 24).map((item) => <article key={item.asset_id}><span className="source-index">{shortId(item.asset_id, 7)}</span><h3>{item.title}</h3><p>{item.publisher_name ?? "Publicador no reportado"} · {humanizeStatus(item.resource_kind)}</p><div className="tag-row"><Badge tone={item.current_revision_id ? "success" : "warning"}>{item.current_revision_id ? "Revisión fijada" : "Sin revisión"}</Badge><Badge>{humanizeStatus(item.access_class)}</Badge></div><Link to="/sources" search={{ q: search.q.slice(0, 160), asset: item.asset_id }}>Inspeccionar contrato <ArrowRight size={14} /></Link></article>)}</div> : <EmptyState title="Sin activos candidatos" detail="Amplía la pregunta o explora directamente el catálogo. La ausencia de coincidencias no prueba ausencia de datos." />}
            </Panel>
          ) : null}
          <Panel title="Puerta de salida" subtitle="Una investigación termina solamente cuando puede revisarse.">
            <div className="exit-gate"><CheckCircle2 size={24} /><div><strong>Resultado esperado</strong><p>Conclusión, indicadores y relaciones con evidencia, filtros, fecha de recuperación, incertidumbre y fuentes no consultadas.</p></div></div>
          </Panel>
        </div>
      ) : null}
      </TabsContent></Tabs>
    </>
  );
}
