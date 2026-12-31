import { activity } from "../measurement";
import { zodResolver } from "@hookform/resolvers/zod";
import { OrganizationWorkbench } from "../components/OrganizationWorkbench";
import { promotedCompanySearchParameters } from "../components/CompanyDiscoverySearch";
import { discoverCompanies } from "../components/CompanyDiscovery";
import { CompanyDiscoveryProfile } from "../components/CompanyDiscoveryProfile";
import { CompanyDiscoveryCoverage } from "../components/CompanyDiscoveryCoverage";
import { directoryQuery, selectedCandidate, type ScreeningTab } from "../discovery-links";
import { CompanyOverviewPanel } from "../components/CompanyOverviewPanel";
import { promotedOverview, type NextAction } from "../company-overview";
import { useQuery } from "@tanstack/react-query";
import { getRouteApi } from "@tanstack/react-router";
import { Download, FileText, Network, Printer, Search, ShieldAlert } from "lucide-react";
import { useMemo, useRef, useState, type ReactNode } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { api, publicReadOptions } from "../api";
import { RelationshipWorkspace, useCompanyRelationships } from "../components/RelationshipWorkspace";
import { useEvidenceInspector } from "../components/EvidenceInspector";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "../components/ui/tabs";
import {
  Badge,
  CoverageNotice,
  EmptyState,
  ErrorState,
  EvidenceList,
  LoadingState,
  PageIntro,
  Panel,
  Stat,
} from "../components/ui";
import type { EntityDetail, EntitySummary, EvidenceRef, HealthReady, Page, Relationship } from "../models";
import {
  FINANCIAL_METRICS,
  companyCoverageCards,
  financialYearRows,
  formatNumber,
  humanizeStatus,
  latestFactValue,
  relationshipSummary,
} from "../ui-model";

const route = getRouteApi("/screening");
const searchSchema = z.object({ q: z.string().trim().min(3, "Escribe al menos tres caracteres.").max(120, "Usa como máximo 120 caracteres.") });
type SearchValues = z.infer<typeof searchSchema>;

const tabItems: Array<{ id: ScreeningTab; label: string }> = [
  { id: "overview", label: "Resumen" },
  { id: "financials", label: "Finanzas" },
  { id: "procurement", label: "Contratación" },
  { id: "network", label: "Relaciones" },
  { id: "screening", label: "Verificar listas" },
  { id: "evidence", label: "Fuentes" },
  { id: "dossier", label: "Dossier" },
];

async function loadRelationships(entityId: string): Promise<{ items: Relationship[]; complete: boolean; pages: number }> {
  const items: Relationship[] = [];
  let cursor: string | null = null;
  let pages = 0;
  do {
    const page: Page<Relationship> = await api.entityRelationships<Page<Relationship>>(
      entityId,
      { direction: "both", limit: 100, ...(cursor ? { cursor } : {}) },
      publicReadOptions("public_company_demo"),
    );
    items.push(...page.items);
    cursor = page.next_cursor ?? null;
    pages += 1;
  } while (cursor && pages < 8);
  return { items, complete: cursor === null, pages };
}

function CompanySearch({ entities, pending, children }: { entities: EntitySummary[]; pending: boolean; children: ReactNode }) {
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const { register, handleSubmit, formState: { errors } } = useForm<SearchValues>({
    resolver: zodResolver(searchSchema),
    values: { q: search.q },
  });
  // A new query drops any carried selection; it is never re-applied by name.
  const submit = ({ q }: SearchValues) => {
    if (q.trim()) activity("screening_submit");
    void navigate({ search: { q, entity: undefined, tab: "overview" } });
  };
  return (
    <Panel title="Buscar organización" subtitle="Busca por razón social o NIT. El directorio y las identidades verificadas se muestran por separado según la cobertura disponible." className="search-panel">
      <form className="search-form" onSubmit={handleSubmit(submit)}>
        <label>
          <span className="sr-only">Empresa o NIT</span>
          <Search size={18} aria-hidden="true" />
          <input {...register("q")} placeholder="Razón social o NIT" autoComplete="off" />
        </label>
        <button className="button button-primary" type="submit">Buscar empresa</button>
      </form>
      {errors.q ? <p className="form-error">{errors.q.message}</p> : null}
      {pending ? <div className="inline-loading">Buscando entidades promovidas…</div> : null}
      {entities.length ? (
        <div className="entity-results" aria-label="Entidades promovidas">
          <h3>Entidades promovidas</h3>
          {entities.map((entity) => (
            <button
              key={entity.entity_id}
              className={`entity-result ${search.entity === entity.entity_id ? "entity-result-active" : ""}`}
              onClick={() => void navigate({ search: { q: search.q, entity: entity.entity_id, tab: "overview" } })}
            >
              <span><strong>{entity.preferred_name}</strong><small>{entity.identifiers.map((item) => `${item.scheme} ${item.value_masked}`).join(" · ") || "Sin identificador visible"}</small></span>
              <Badge tone={entity.status === "active" ? "success" : "neutral"}>{humanizeStatus(entity.status)}</Badge>
            </button>
          ))}
        </div>
      ) : null}
      {children}
    </Panel>
  );
}

function CompanyHeader({ detail, relationships }: { detail: EntityDetail; relationships: Relationship[] }) {
  const years = financialYearRows(detail.facts);
  const summary = relationshipSummary(relationships, detail.entity_id);
  return (
    <section className="subject-hero">
      <div>
        <span className="eyebrow">Organización pública promovida</span>
        <h2>{detail.preferred_name}</h2>
        <p>{detail.identifiers.map((item) => `${item.scheme} ${item.value_masked}${item.verified ? " · identificador verificado en el índice" : ""}`).join(" · ") || "Sin identificador público visible"}</p>
        <div className="tag-row"><Badge tone="success">{humanizeStatus(detail.status)}</Badge><Badge>{humanizeStatus(detail.entity_type)}</Badge><Badge tone="warning">Revisión requerida</Badge></div>
      </div>
      <div className="hero-stat-grid">
        <Stat label="Historia financiera" value={years.length ? `${years.length} ${years.length === 1 ? "año" : "años"}` : "Sin observaciones"} note={years.length ? `${years[0]?.year}–${years.at(-1)?.year} · unidad y escala sin verificar` : "Sin perfil financiero promovido; no es un valor de cero"} />
        <Stat label="Relaciones SECOP" value={summary.total ? formatNumber(summary.total) : "No observadas"} note={summary.total ? `${formatNumber(summary.uniqueCounterparties)} contrapartes en la ventana promovida` : "La ausencia en la ventana no prueba ausencia de contratación"} />
        <Stat label="Domicilio observado" value={String(latestFactValue(detail.facts, "domicile_city") ?? "—")} note={String(latestFactValue(detail.facts, "domicile_department") ?? "Fuente no observada")} />
      </div>
    </section>
  );
}

function Overview({ detail, relationships, onAction }: { detail: EntityDetail; relationships: Relationship[]; onAction: (action: NextAction) => void }) {
  const coverage = companyCoverageCards(detail.source_asset_ids, detail.facts, relationships);
  const summary = relationshipSummary(relationships, detail.entity_id);
  const overview = promotedOverview({
    verifiedIdentifier: detail.identifiers.some((item) => item.verified),
    financialYears: financialYearRows(detail.facts).map((row) => row.year),
    relationships: summary.total,
    counterparties: summary.uniqueCounterparties,
  });
  return (
    <div className="stack">
      <CompanyOverviewPanel overview={overview} onAction={onAction} />
      <section className="summary-grid">
        <Panel title="Lectura rápida" subtitle="Señales descriptivas calculadas únicamente sobre observaciones promovidas.">
          <div className="stat-grid">
            <Stat label="Ingresos · observación numérica" value={String(latestFactValue(detail.facts, "operating_revenue") ?? "—")} note="Moneda y escala sin validar para esta publicación; no es un monto COP." />
            <Stat label="Cambio financiero comparable" value="Pendiente" note="Requiere moneda, escala y continuidad comparables entre periodos." />
            <Stat label="Contrapartes públicas" value={summary.total ? formatNumber(summary.uniqueCounterparties) : "No observadas"} note={summary.total ? `${formatNumber(summary.total)} relaciones` : "Sin relaciones en la ventana promovida"} />
            <Stat label="Macrosector" value={String(latestFactValue(detail.facts, "macrosector") ?? "—")} note="Clasificación fuente" />
          </div>
        </Panel>
        <Panel title="Estado de cobertura" subtitle="Presencia de evidencia, no resultado de cumplimiento.">
          <div className="coverage-grid">
            {coverage.map((item) => (
              <article key={item.title}>
                <div><strong>{item.title}</strong><Badge tone={item.tone}>{item.status}</Badge></div>
                <p>{item.description}</p>
              </article>
            ))}
          </div>
        </Panel>
      </section>
      <Panel title="Hallazgos para revisión" subtitle="La plataforma distingue observación, señal e inferencia.">
        <div className="finding-grid">
          <article><span className="finding-index">01</span><div><strong>Identidad promovida</strong><p>{detail.identifiers.some((item) => item.verified) ? "Existe al menos un identificador verificado en el índice; esto no valida automáticamente un enlace entre fuentes." : "No se recibió un identificador verificado; no se debe unir por nombre automáticamente."}</p></div></article>
          <article><span className="finding-index">02</span><div><strong>Actividad contractual observada</strong><p>{relationships.length ? `La ventana promovida contiene ${formatNumber(relationships.length)} relaciones con ${formatNumber(summary.uniqueCounterparties)} contrapartes.` : "No se observaron relaciones en la ventana materializada. Esto no prueba ausencia de contratación."}</p></div></article>
          <article><span className="finding-index">03</span><div><strong>Verificación independiente</strong><p>«Verificar listas» consulta nombres de organizaciones en OFAC y revisión manual de la ONU. Este resumen no contiene ese resultado. PEP, procesos judiciales, disciplinarios y fiscales siguen fuera del alcance.</p></div></article>
        </div>
      </Panel>
    </div>
  );
}

function PromotedProcurementNotice({ onChoose }: { onChoose: () => void }) {
  return (
    <Panel title="Relaciones promovidas y recibos de unión" subtitle="Grafo Company 360 por NIT exacto y código de proveedor SECOP II; sin unión por nombre.">
      <p>Cada relación une un código de proveedor del registro SECOP II al NIT exacto y conserva sus recibos fuente. Los registros sin vincular, la cardinalidad, la prueba de partición y el valor registrado de contratos se calculan en la unión con recibos de una observación del directorio aceptado.</p>
      <p>Las relaciones no son pagos ni ingresos, y un proveedor sin vínculo respaldado no aparece en el gráfico.</p>
      <button type="button" className="button button-secondary" onClick={onChoose}>Elegir observación del directorio</button>
    </Panel>
  );
}

function Financials({ detail }: { detail: EntityDetail }) {
  const inspect = useEvidenceInspector();
  const rows = financialYearRows(detail.facts);
  if (!rows.length) return <EmptyState title="Sin historia financiera promovida" detail="No se recibió una revisión financiera respaldada para esta entidad." />;
  return (
    <div className="stack">
      <CoverageNotice>Se conservan las observaciones numéricas y sus recibos. La publicación 6cat-2gcs aún no tiene una moneda y escala verificadas por campo y revisión: no se presentan como pesos, no se agregan y no se calcula crecimiento financiero comparable.</CoverageNotice>
      <Panel title="Observaciones por periodo" subtitle="Cada celda conserva su hecho fuente y puede auditarse en la sección Fuentes.">
        <div className="table-scroll">
          <table className="data-table">
            <thead><tr><th>Año</th>{FINANCIAL_METRICS.map((metric) => <th key={metric.key}>{metric.label}</th>)}</tr></thead>
            <tbody>{rows.map((row) => <tr key={row.year}><td><strong>{row.year}</strong></td>{FINANCIAL_METRICS.map((metric) => <td key={metric.key}><button className="table-action" onClick={() => { const facts = detail.facts.filter(fact => fact.fact_type === metric.key && fact.valid_from?.startsWith(String(row.year))); inspect({ title: `${metric.label} · ${row.year}`, evidence: facts.flatMap(fact => fact.evidence), details: [["Valor numérico retenido", row.values[metric.key] == null ? "Sin observación" : String(row.values[metric.key])], ["Unidad y escala", "No verificadas para esta publicación"]] }); }}>{row.values[metric.key] == null ? "—" : String(row.values[metric.key])}</button></td>)}</tr>)}</tbody>
          </table>
        </div>
      </Panel>
    </div>
  );
}

function SourceCoverage({ detail, relationships }: { detail: EntityDetail; relationships: Relationship[] }) {
  const coverage = companyCoverageCards(detail.source_asset_ids, detail.facts, relationships);
  const evidence = collectEvidence(detail, relationships);
  return (
    <div className="stack">
      <Panel title="Matriz de cobertura" subtitle="“No conectado” y “no observado” son estados distintos; ninguno equivale a un resultado negativo.">
        <div className="coverage-grid coverage-grid-wide">
          {coverage.map((item) => <article key={item.title}><div><strong>{item.title}</strong><Badge tone={item.tone}>{item.status}</Badge></div><p>{item.description}</p></article>)}
          {[
            ["Procesos judiciales", "no conectado"], ["Antecedentes disciplinarios", "no conectado"], ["Responsabilidad fiscal", "no conectado"], ["PEP y beneficiarios finales", "no conectado"], ["Medios adversos", "no conectado"],
          ].map(([title, status]) => <article key={title}><div><strong>{title}</strong><Badge tone="warning">{status}</Badge></div><p>Esta familia todavía no participa en el release y no puede respaldar una conclusión.</p></article>)}
        </div>
      </Panel>
      <EvidenceList evidence={evidence} title="Recibos de la organización" limit={40} />
    </div>
  );
}

function collectEvidence(detail: EntityDetail, relationships: Relationship[]): EvidenceRef[] {
  return [
    ...detail.evidence,
    ...detail.identifiers.flatMap((item) => item.evidence),
    ...detail.facts.flatMap((item) => item.evidence),
    ...relationships.flatMap((item) => item.evidence),
  ];
}

function Dossier({ detail, relationships, complete }: { detail: EntityDetail; relationships: Relationship[]; complete: boolean }) {
  const coverage = companyCoverageCards(detail.source_asset_ids, detail.facts, relationships);
  const summary = relationshipSummary(relationships, detail.entity_id);
  const evidence = collectEvidence(detail, relationships);
  const download = () => {
    const payload = {
      contract: "cpdi-company-dossier-v1",
      generated_at: new Date().toISOString(),
      subject: { entity_id: detail.entity_id, preferred_name: detail.preferred_name, identifiers: detail.identifiers },
      observed: { facts: detail.facts, relationship_summary: summary, relationships_complete: complete },
      coverage,
      evidence,
      conclusion: "review_required",
      warnings: ["No es un certificado de cumplimiento.", "Las familias no conectadas no fueron consultadas."],
    };
    const url = URL.createObjectURL(new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" }));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `cpdi-${detail.entity_id}-dossier.json`;
    anchor.click();
    URL.revokeObjectURL(url);
  };
  return (
    <div className="stack dossier" id="company-dossier">
      <Panel
        title="Dossier de revisión"
        subtitle="Resumen exportable de hechos observados, cobertura y límites del release."
        action={<div className="action-row"><button className="button button-secondary" onClick={() => window.print()}><Printer size={16} /> Imprimir</button><button className="button button-primary" onClick={download}><Download size={16} /> Evidencia JSON</button></div>}
      >
        <div className="dossier-header"><ShieldAlert size={30} /><div><span className="eyebrow">Conclusión actual</span><strong>Revisión requerida</strong><p>La información conectada permite describir identidad, finanzas y actividad contractual. No permite emitir un clearance de cumplimiento.</p></div></div>
        <div className="stat-grid">
          <Stat label="Sujeto" value={detail.preferred_name} note={detail.identifiers.map((item) => `${item.scheme} ${item.value_masked}`).join(" · ")} />
          <Stat label="Relaciones observadas" value={formatNumber(summary.total)} note={`${formatNumber(summary.uniqueCounterparties)} contrapartes`} />
          <Stat label="Recibos únicos" value={formatNumber(new Set(evidence.map((item) => item.evidence_id)).size)} note="Entidad, hechos y relaciones" />
          <Stat label="Cobertura de relación" value={complete ? "Completa" : "Acotada"} note="Máximo de ocho páginas" />
        </div>
        <div className="dossier-sections">
          <section><h3>Información observada</h3><ul><li>Perfil financiero: {coverage[0]?.status}</li><li>Identidad SECOP: {coverage[1]?.status}</li><li>Contratación SECOP: {coverage[2]?.status}</li></ul></section>
          <section><h3>Información no consultada</h3><ul><li>Listas restrictivas y sanciones</li><li>Procesos judiciales, disciplinarios y fiscales</li><li>PEP, beneficiarios finales y medios adversos</li></ul></section>
          <section><h3>Decisiones prohibidas</h3><ul><li>No declarar inocencia o culpabilidad.</li><li>No fusionar identidades por nombre.</li><li>No usar ausencia de registros como prueba de ausencia.</li></ul></section>
        </div>
      </Panel>
      <EvidenceList evidence={evidence} title="Anexo de evidencia" limit={50} />
    </div>
  );
}

const noRelationships: Relationship[] = [];

export function ScreeningScreen() {
  const search = route.useSearch();
  const navigate = route.useNavigate();
  const [manualOpen, setManualOpen] = useState(false);
  const health = useQuery({
    queryKey: ["health", "ready"],
    queryFn: () => api.healthReady<HealthReady>(publicReadOptions("public_health")),
    staleTime: 60_000,
    retry: false,
  });
  const indexDisabled = health.data?.degraded_features.includes("entities");
  const entities = useQuery({
    queryKey: ["entities", search.q],
    queryFn: () => api.entitySearch<Page<EntitySummary>>(promotedCompanySearchParameters(search.q), publicReadOptions("public_company_demo")),
    enabled: search.q.trim().length >= 2 && !health.isPending && !indexDisabled,
    retry: false,
  });
  const directoryQueryValid = directoryQuery(search.q) !== null;
  const directory = useQuery({
    queryKey: ["company-directory", search.q],
    queryFn: ({ signal }) => discoverCompanies(search.q.trim(), AbortSignal.any([signal, AbortSignal.timeout(30_000)])),
    enabled: directoryQueryValid,
    retry: false,
    refetchOnWindowFocus: false,
    staleTime: 60_000,
  });
  // The URL carries the selected observation; it resolves only within this query's result.
  const directoryResult = directory.data && !directory.isFetching && !directory.isError ? directory.data : undefined;
  const candidate = search.entity ? null : selectedCandidate(directoryResult, search.candidate);
  const selected = candidate || !search.entity ? undefined : entities.data?.items.find((item) => item.entity_id === search.entity);
  const detail = useQuery({
    queryKey: ["entity", selected?.entity_id],
    queryFn: () => api.entityGet<EntityDetail>(selected!.entity_id, publicReadOptions("public_company_demo")),
    enabled: Boolean(selected),
  });
  const relationships = useQuery({
    queryKey: ["entity", selected?.entity_id, "relationships"],
    queryFn: () => loadRelationships(selected!.entity_id),
    enabled: Boolean(selected),
  });
  const relationshipView = useCompanyRelationships(selected?.entity_id ?? "", relationships.isError ? noRelationships : relationships.data?.items ?? noRelationships);
  const ready = selected && detail.data && relationships.data && !detail.isError && !relationships.isError;
  const directoryHeading = useRef<HTMLHeadingElement>(null);
  const act = (action: NextAction) => {
    const tabs: Partial<Record<NextAction, ScreeningTab>> = { open_financials: "financials", open_procurement: "procurement", screen_lists: "screening" };
    const tab = tabs[action];
    if (tab && detail.data) void navigate({ search: { ...search, entity: detail.data.entity_id, tab } });
    else if (action === "choose_directory_observation") {
      // Reviews and the receipt-backed join bind to an exact directory observation.
      directoryHeading.current?.scrollIntoView({ block: "start" });
      directoryHeading.current?.focus();
    }
  };
  return (
    <>
      <PageIntro eyebrow="Debida diligencia · fuentes públicas" title="Revisar relación · Empresa 360" description="Elige explícitamente una identidad y revisa sus observaciones. Los vacíos no se convierten en un visto bueno; no se presupone capacidad de suministro." />
      {search.candidate && directoryResult && !candidate ? <CoverageNotice>La observación seleccionada ya no aparece entre los candidatos de esta búsqueda. Elige de nuevo la observación exacta; no se seleccionará un resultado por nombre automáticamente.</CoverageNotice> : null}
      <CompanySearch entities={entities.isError ? [] : entities.data?.items ?? []} pending={entities.isFetching}>
        <h3 ref={directoryHeading} tabIndex={-1}>Candidatos del directorio fuente</h3>
        {!directoryQueryValid ? <p>El directorio admite entre 3 y 120 caracteres. Ajusta la búsqueda para consultar esta fuente.</p> : null}
        {directory.isFetching ? <LoadingState label="Consultando directorio compartido…" /> : null}
        {directory.isError ? <ErrorState error={new Error("El directorio no devolvió una lectura validada. Las entidades promovidas se consultan por separado.")} retry={() => void directory.refetch()} /> : null}
        {directory.data && !directory.isFetching && !directory.isError ? <>
          <CompanyDiscoveryCoverage result={directory.data} />
          {directory.data.suggestions?.length ? <section aria-label="Sugerencias de escritura"><h4>¿Otra escritura del nombre?</h4><p>Coincidencias aproximadas para revisar, no una identidad confirmada. Seleccionar una sugerencia busca de nuevo su nombre publicado.</p><div className="action-row">{directory.data.suggestions.map(item => <button type="button" className="button button-secondary" key={item.candidate_id} onClick={() => void navigate({ search: { q: item.name, entity: undefined, tab: "overview" } })}>{item.name}</button>)}</div></section> : null}
          {directory.data.ambiguous ? <CoverageNotice>Hay varias posibilidades o nombres fuente en conflicto. Selecciona y revisa una observación; no se fusionan por nombre ni identificador.</CoverageNotice> : null}
          {directory.data.candidates.length ? <div className="entity-results" aria-label="Candidatos no canónicos">{directory.data.candidates.map(item => <button type="button" key={item.candidate_id} className={`entity-result ${candidate?.candidate_id === item.candidate_id ? "entity-result-active" : ""}`} aria-pressed={candidate?.candidate_id === item.candidate_id} onClick={() => void navigate({ search: { q: search.q, candidate: item.candidate_id, entity: undefined, tab: "overview" } })}><span><strong>{item.name}</strong><small>{item.identifier_scheme} {item.identifier_masked} · {item.source_years.join(", ") || "Año no declarado"}</small></span><Badge tone="warning">Observación · no promovida</Badge></button>)}</div> : <EmptyState title="Sin candidatos en este directorio" detail="No demuestra inexistencia de la empresa. No incluye todas las sociedades ni alias comerciales inferidos." />}
        </> : null}
      </CompanySearch>
      {!candidate && search.tab !== "screening" ? <details className="panel" onToggle={event => setManualOpen(event.currentTarget.open)}><summary>Consulta manual independiente · OFAC y revisión manual de la ONU · guardar un caso</summary>{manualOpen ? <OrganizationWorkbench /> : null}</details> : null}
      {entities.isError ? <ErrorState error={entities.error} retry={() => void entities.refetch()} /> : null}
      {indexDisabled && search.q ? <CoverageNotice>El índice de identidades verificadas no está habilitado. Puedes revisar las empresas del directorio directamente.</CoverageNotice> : null}
      {entities.isSuccess && !entities.data.items.length ? <EmptyState title="Sin organizaciones promovidas" detail="No encontramos una entidad en el índice público acotado. Revisa también los candidatos del directorio; no necesitan una identidad promovida." /> : null}
      {entities.data?.next_cursor ? <CoverageNotice>La búsqueda promovida muestra una página acotada. Precisa el nombre o NIT para localizar otros resultados.</CoverageNotice> : null}
      {candidate ? <CompanyDiscoveryProfile key={candidate.candidate_id} candidate={candidate} /> : null}
      {selected && (detail.isLoading || relationships.isLoading) ? <LoadingState label="Armando identidad, finanzas, contratación y evidencia…" /> : null}
      {detail.isError ? <ErrorState error={detail.error} retry={() => void detail.refetch()} /> : null}
      {relationships.isError ? <ErrorState error={relationships.error} retry={() => void relationships.refetch()} /> : null}
      {ready ? (
        <div className="company-workspace">
          <CompanyHeader detail={detail.data} relationships={relationships.data.items} />
          {!relationships.data.complete ? <CoverageNotice>La lectura se detuvo en el límite operativo de {relationships.data.pages} páginas. Los conteos de relaciones son mínimos observados.</CoverageNotice> : null}
          <Tabs className="workspace-tabs" value={search.tab} onValueChange={tab => void navigate({ search: { q: search.q, entity: detail.data.entity_id, tab: tab as ScreeningTab } })}>
            <TabsList className="workspace-tablist" aria-label="Secciones de Empresa 360">{tabItems.map(item => <TabsTrigger key={item.id} value={item.id}>{item.label}</TabsTrigger>)}</TabsList>
            <TabsContent value="overview"><Overview detail={detail.data} relationships={relationships.data.items} onAction={act} /></TabsContent>
            <TabsContent value="financials"><Financials detail={detail.data} /></TabsContent>
            <TabsContent value="procurement"><div className="stack"><PromotedProcurementNotice onChoose={() => act("choose_directory_observation")} /><RelationshipWorkspace view={relationshipView} subjectId={detail.data.entity_id} subjectName={detail.data.preferred_name} mode="table" /></div></TabsContent>
            <TabsContent value="network"><RelationshipWorkspace view={relationshipView} subjectId={detail.data.entity_id} subjectName={detail.data.preferred_name} mode="network" /></TabsContent>
            <TabsContent value="screening"><OrganizationWorkbench key={detail.data.entity_id} initialName={detail.data.preferred_name} /></TabsContent>
            <TabsContent value="evidence"><SourceCoverage detail={detail.data} relationships={relationships.data.items} /></TabsContent>
            <TabsContent value="dossier"><Dossier detail={detail.data} relationships={relationships.data.items} complete={relationships.data.complete} /></TabsContent>
          </Tabs>
        </div>
      ) : null}
    </>
  );
}
